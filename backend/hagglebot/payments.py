"""Card holds. A hold for the buyer's maximum is placed first, then only the deal price is charged.

The card enforces the budget a second time: a provider cannot capture more than it authorized. All
of this runs in test mode. Settings refuse a live Stripe key.
"""

import secrets
from dataclasses import asdict, dataclass
from typing import Protocol

import httpx

STRIPE = "https://api.stripe.com/v1"


class PaymentError(Exception):
    pass


@dataclass
class Hold:
    provider: str
    id: str
    amount_minor: int
    # PENDING means the buyer still has to enter a card.
    status: str
    url: str | None = None
    captured_minor: int = 0

    def dump(self) -> dict:
        return asdict(self)


class Payments(Protocol):
    name: str

    async def hold(self, deal_id: str, amount_minor: int, title: str, return_url: str) -> Hold: ...
    async def demo_hold(self, deal_id: str, amount_minor: int) -> Hold: ...
    async def refresh(self, hold: Hold) -> Hold: ...
    async def capture(self, hold: Hold, amount_minor: int, key: str) -> Hold: ...
    async def release(self, hold: Hold) -> Hold: ...


def _check_capture(hold: Hold, amount_minor: int) -> None:
    if hold.status != "HELD":
        raise PaymentError("there is no active hold")
    if not 0 < amount_minor <= hold.amount_minor:
        raise PaymentError("the charge is larger than the hold")


class SimulatedPayments:
    """Used when no Stripe test key is set. Receipts say that they are simulated."""

    name = "simulated"

    async def hold(self, deal_id, amount_minor, title, return_url) -> Hold:
        return await self.demo_hold(deal_id, amount_minor)

    async def demo_hold(self, deal_id, amount_minor) -> Hold:
        return Hold(self.name, f"sim_{secrets.token_hex(8)}", amount_minor, "HELD")

    async def refresh(self, hold: Hold) -> Hold:
        return hold

    async def capture(self, hold: Hold, amount_minor: int, key: str) -> Hold:
        if hold.status == "CAPTURED" and hold.captured_minor == amount_minor:
            return hold
        _check_capture(hold, amount_minor)
        hold.status, hold.captured_minor = "CAPTURED", amount_minor
        return hold

    async def release(self, hold: Hold) -> Hold:
        if hold.status in ("HELD", "PENDING"):
            hold.status = "RELEASED"
        return hold


class StripePayments:
    name = "stripe_test"

    def __init__(self, secret_key: str, transport: httpx.AsyncBaseTransport | None = None):
        if not secret_key.startswith(("sk_test_", "rk_test_")):
            raise ValueError("Hagglebot only runs with Stripe test keys")
        self.client = httpx.AsyncClient(auth=(secret_key, ""), timeout=15, transport=transport)

    async def _call(self, method: str, path: str, data: dict | None = None, key: str = "") -> dict:
        headers = {"Idempotency-Key": key} if key else {}
        try:
            response = await self.client.request(
                method, f"{STRIPE}{path}", data=data, headers=headers
            )
            body = response.json()
        except (httpx.HTTPError, ValueError) as error:
            raise PaymentError(f"Stripe is unreachable ({type(error).__name__})") from None
        if response.status_code >= 400:
            code = body.get("error", {}).get("code") or response.status_code
            raise PaymentError(f"Stripe refused the request ({code})")
        if body.get("livemode"):
            raise PaymentError("Stripe answered in live mode, which is not allowed")
        return body

    async def hold(self, deal_id, amount_minor, title, return_url) -> Hold:
        """Send the buyer to Stripe's own page, so card numbers never reach this server."""
        session = await self._call(
            "POST",
            "/checkout/sessions",
            {
                "mode": "payment",
                "line_items[0][quantity]": 1,
                "line_items[0][price_data][currency]": "usd",
                "line_items[0][price_data][unit_amount]": amount_minor,
                "line_items[0][price_data][product_data][name]": f"Hold for {title}"[:120],
                "payment_intent_data[capture_method]": "manual",
                "payment_intent_data[metadata][deal_id]": deal_id,
                "success_url": return_url,
                "cancel_url": return_url,
            },
            f"hold-{deal_id}-{amount_minor}",
        )
        return Hold(self.name, session["id"], amount_minor, "PENDING", session["url"])

    async def demo_hold(self, deal_id, amount_minor) -> Hold:
        """Place a hold on Stripe's own test card, for judges who skip the card form."""
        intent = await self._call(
            "POST",
            "/payment_intents",
            {
                "amount": amount_minor,
                "currency": "usd",
                "capture_method": "manual",
                "payment_method": "pm_card_visa",
                "payment_method_types[]": "card",
                "confirm": "true",
                "metadata[deal_id]": deal_id,
            },
            f"demo-{deal_id}-{amount_minor}",
        )
        return self._from_intent(Hold(self.name, intent["id"], amount_minor, "PENDING"), intent)

    @staticmethod
    def _from_intent(hold: Hold, intent: dict) -> Hold:
        status = {"requires_capture": "HELD", "succeeded": "CAPTURED", "canceled": "RELEASED"}
        hold.id = intent["id"]
        hold.status = status.get(intent["status"], "PENDING")
        hold.captured_minor = intent.get("amount_received") or 0
        if hold.status == "HELD":
            hold.amount_minor = intent.get("amount_capturable") or 0
            hold.url = None
        return hold

    async def refresh(self, hold: Hold) -> Hold:
        """Read the state back from Stripe instead of trusting the browser's return."""
        if hold.id.startswith("cs_"):
            session = await self._call("GET", f"/checkout/sessions/{hold.id}")
            if session.get("status") == "expired":
                hold.status = "RELEASED"
            if session.get("status") != "complete" or not session.get("payment_intent"):
                return hold
            hold.id = session["payment_intent"]
        return self._from_intent(hold, await self._call("GET", f"/payment_intents/{hold.id}"))

    async def capture(self, hold: Hold, amount_minor: int, key: str) -> Hold:
        hold = await self.refresh(hold)
        if hold.status == "CAPTURED" and hold.captured_minor == amount_minor:
            return hold
        _check_capture(hold, amount_minor)
        intent = await self._call(
            "POST",
            f"/payment_intents/{hold.id}/capture",
            {"amount_to_capture": amount_minor},
            key,
        )
        hold = self._from_intent(hold, intent)
        if hold.status != "CAPTURED" or hold.captured_minor != amount_minor:
            raise PaymentError("Stripe did not confirm the expected charge")
        return hold

    async def release(self, hold: Hold) -> Hold:
        if hold.id.startswith("cs_"):
            hold = await self.refresh(hold)
        if hold.id.startswith("cs_"):
            await self._call("POST", f"/checkout/sessions/{hold.id}/expire")
            hold.status = "RELEASED"
            return hold
        if hold.status in ("RELEASED", "CAPTURED"):
            return hold
        intent = await self._call("POST", f"/payment_intents/{hold.id}/cancel")
        return self._from_intent(hold, intent)
