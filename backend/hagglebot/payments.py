"""Card holds, charges, refunds and seller payouts.

A hold for the buyer's maximum is placed first, then only the deal price is charged. The card
enforces the budget a second time, because a provider cannot capture more than it authorized. The
charge stays with the platform until the buyer has the item, and is then passed to the seller.

Settings refuse a live Stripe key unless the owner turned live payments on.
"""

import asyncio
import hashlib
import hmac
import secrets
import time
from dataclasses import asdict, dataclass
from typing import Protocol

import httpx

STRIPE = "https://api.stripe.com/v1"
RETRY_SECONDS = 1.0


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


@dataclass
class SellerAccount:
    id: str
    ready: bool
    # Where the seller enters bank details. Stripe collects them, never this server.
    url: str | None = None


@dataclass
class Payout:
    id: str
    amount_minor: int
    fee_minor: int = 0


class Payments(Protocol):
    name: str
    live: bool

    async def hold(self, deal_id: str, amount_minor: int, title: str, return_url: str) -> Hold: ...
    async def demo_hold(self, deal_id: str, amount_minor: int) -> Hold: ...
    async def refresh(self, hold: Hold) -> Hold: ...
    async def capture(self, hold: Hold, amount_minor: int, key: str) -> Hold: ...
    async def release(self, hold: Hold) -> Hold: ...
    async def refund(self, hold: Hold, key: str) -> Hold: ...
    async def seller_account(self, account_id: str, return_url: str, key: str) -> SellerAccount: ...
    async def pay_out(self, hold: Hold, account_id: str, key: str) -> Payout: ...


def _check_capture(hold: Hold, amount_minor: int) -> None:
    if hold.status != "HELD":
        raise PaymentError("there is no active hold")
    if not 0 < amount_minor <= hold.amount_minor:
        raise PaymentError("the charge is larger than the hold")


class SimulatedPayments:
    """Used when no Stripe test key is set. Receipts say that they are simulated."""

    name = "simulated"
    live = False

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

    async def refund(self, hold: Hold, key: str) -> Hold:
        if hold.status == "CAPTURED":
            hold.status = "REFUNDED"
        return hold

    async def seller_account(self, account_id: str, return_url: str, key: str) -> SellerAccount:
        return SellerAccount(account_id or f"sim_seller_{secrets.token_hex(4)}", ready=True)

    async def pay_out(self, hold: Hold, account_id: str, key: str) -> Payout:
        if hold.status != "CAPTURED":
            raise PaymentError("there is no charge to pay out")
        return Payout(f"sim_payout_{secrets.token_hex(6)}", hold.captured_minor)


class StripePayments:
    def __init__(
        self,
        secret_key: str,
        transport: httpx.AsyncBaseTransport | None = None,
        allow_live: bool = False,
    ):
        self.live = secret_key.startswith(("sk_live_", "rk_live_"))
        if self.live and not allow_live:
            raise ValueError("live payments are turned off")
        if not self.live and not secret_key.startswith(("sk_test_", "rk_test_")):
            raise ValueError("this is not a Stripe secret key")
        self.name = "stripe" if self.live else "stripe_test"
        self.client = httpx.AsyncClient(auth=(secret_key, ""), timeout=15, transport=transport)

    async def _send(self, method: str, path: str, data: dict | None, headers: dict):
        """Ask once more when the answer got lost, since Stripe may have done it already.

        The same idempotency key makes that safe. A POST without a key is sent only once.
        """
        repeatable = method == "GET" or bool(headers)
        for attempt in range(2):
            last = attempt == 1 or not repeatable
            try:
                response = await self.client.request(
                    method, f"{STRIPE}{path}", data=data, headers=headers
                )
                # 409 means the first request with this key is still running.
                if last or response.status_code != 409:
                    return response
            except httpx.TransportError:
                if last:
                    raise
            await asyncio.sleep(RETRY_SECONDS)

    async def _call(self, method: str, path: str, data: dict | None = None, key: str = "") -> dict:
        headers = {"Idempotency-Key": key} if key else {}
        try:
            response = await self._send(method, path, data, headers)
            body = response.json()
        except (httpx.HTTPError, ValueError) as error:
            raise PaymentError(f"Stripe is unreachable ({type(error).__name__})") from None
        if response.status_code >= 400:
            code = body.get("error", {}).get("code") or response.status_code
            raise PaymentError(f"Stripe refused the request ({code})")
        if body.get("livemode", self.live) != self.live:
            raise PaymentError("Stripe answered in the wrong mode")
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
        if self.live:
            raise PaymentError("Test cards don't work with live payments")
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

    async def refund(self, hold: Hold, key: str) -> Hold:
        if hold.status == "REFUNDED":
            return hold
        if hold.status != "CAPTURED":
            raise PaymentError("there is no charge to refund")
        refund = await self._call("POST", "/refunds", {"payment_intent": hold.id}, key)
        if refund.get("status") not in ("succeeded", "pending"):
            raise PaymentError("Stripe did not accept the refund")
        hold.status = "REFUNDED"
        return hold

    async def seller_account(self, account_id: str, return_url: str, key: str) -> SellerAccount:
        """Create or check the seller's payout account. Stripe verifies who they are."""
        if not account_id:
            form = {
                "type": "express",
                "country": "US",
                "capabilities[transfers][requested]": "true",
            }
            account_id = (await self._call("POST", "/accounts", form, key))["id"]
        account = await self._call("GET", f"/accounts/{account_id}")
        if account.get("capabilities", {}).get("transfers") == "active":
            return SellerAccount(account_id, ready=True)
        link = await self._call(
            "POST",
            "/account_links",
            {
                "account": account_id,
                "type": "account_onboarding",
                "refresh_url": return_url,
                "return_url": return_url,
            },
        )
        return SellerAccount(account_id, ready=False, url=link["url"])

    async def pay_out(self, hold: Hold, account_id: str, key: str) -> Payout:
        """Send the seller what was charged, less the fee that Stripe really took."""
        intent = await self._call(
            "GET", f"/payment_intents/{hold.id}?expand[]=latest_charge.balance_transaction"
        )
        charge = intent.get("latest_charge") or {}
        books = charge.get("balance_transaction") if isinstance(charge, dict) else None
        if intent["status"] != "succeeded" or not isinstance(books, dict):
            raise PaymentError("the charge has not settled yet")
        if charge.get("refunded") or charge.get("disputed"):
            raise PaymentError("the charge was refunded or disputed")
        fee = books["fee"]
        amount = hold.captured_minor - fee
        if amount <= 0:
            raise PaymentError("the fee is larger than the charge")
        transfer = await self._call(
            "POST",
            "/transfers",
            {
                "amount": amount,
                "currency": "usd",
                "destination": account_id,
                "source_transaction": charge["id"],
            },
            key,
        )
        return Payout(transfer["id"], amount, fee)


def webhook_is_genuine(payload: bytes, header: str, secret: str, now: float | None = None) -> bool:
    """Check Stripe's signature and reject messages older than five minutes."""
    parts = [p.partition("=") for p in header.split(",")]
    sent = next((v for k, _, v in parts if k.strip() == "t"), "")
    if not secret or not sent.isdigit() or abs((now or time.time()) - int(sent)) > 300:
        return False
    expected = hmac.new(secret.encode(), sent.encode() + b"." + payload, hashlib.sha256).hexdigest()
    return any(
        hmac.compare_digest(expected.encode(), v.encode()) for k, _, v in parts if k.strip() == "v1"
    )
