import hashlib
import hmac
import json
from urllib.parse import parse_qs

import httpx
import pytest

from hagglebot.config import Settings
from hagglebot.domain import Terms
from hagglebot.mailer import Mailer, compose
from hagglebot.payments import (
    Hold,
    PaymentError,
    SimulatedPayments,
    StripePayments,
    webhook_is_genuine,
)
from hagglebot.samples import couch


class FakeStripe:
    """Behaves like Stripe's documented manual capture flow."""

    def __init__(self, livemode=False):
        self.intents = {}
        self.sessions = {}
        self.livemode = livemode
        self.captures = 0
        self.accounts = {}
        self.transfers = []

    def __call__(self, request):
        path = request.url.path.removeprefix("/v1")
        form = {k: v[0] for k, v in parse_qs(request.content.decode()).items()}
        if path == "/checkout/sessions":
            session = {"id": "cs_1", "url": "https://checkout.test/cs_1", "status": "open"}
            self.sessions["cs_1"] = {**session, "form": form}
            return self.reply(session)
        if path == "/payment_intents":
            return self.reply(self.intent(int(form["amount"])))
        if path == "/accounts":
            self.accounts["acct_1"] = "inactive"
            return httpx.Response(200, json={"id": "acct_1"})
        if path == "/account_links":
            return httpx.Response(200, json={"url": "https://connect.test/acct_1"})
        if path == "/transfers":
            self.transfers.append((form["destination"], int(form["amount"])))
            return self.reply({"id": "tr_1"})
        if path == "/refunds":
            self.intents[form["payment_intent"]]["refunded"] = True
            return self.reply({"id": "re_1", "status": "succeeded"})
        _, kind, key, *action = path.split("/")
        if kind == "accounts":
            state = self.accounts[key]
            return httpx.Response(200, json={"id": key, "capabilities": {"transfers": state}})
        if kind == "checkout":
            session = self.sessions[action[0]]
            if action[1:] == ["expire"]:
                session["status"] = "expired"
            return self.reply({k: v for k, v in session.items() if k != "form"})
        intent = self.intents[key]
        if action == ["capture"]:
            self.captures += 1
            amount = int(form["amount_to_capture"])
            if amount > intent["amount_capturable"]:
                return httpx.Response(400, json={"error": {"code": "amount_too_large"}})
            intent.update(status="succeeded", amount_received=amount, amount_capturable=0)
        elif action == ["cancel"]:
            intent.update(status="canceled", amount_capturable=0)
        elif intent["amount_received"] and "expand" in str(request.url):
            fee = 30 + round(intent["amount_received"] * 0.029)
            charge = {"id": "ch_1", "refunded": intent.get("refunded", False)}
            charge["balance_transaction"] = {"fee": fee}
            return self.reply({**intent, "latest_charge": charge})
        return self.reply(intent)

    def intent(self, amount):
        intent = {
            "id": f"pi_{len(self.intents) + 1}",
            "status": "requires_capture",
            "amount_capturable": amount,
            "amount_received": 0,
        }
        self.intents[intent["id"]] = intent
        return intent

    def reply(self, body):
        return httpx.Response(200, json={**body, "livemode": self.livemode})


def stripe(fake):
    return StripePayments("sk_test_x", httpx.MockTransport(fake))


async def test_hold_then_charge_only_the_deal_price():
    fake = FakeStripe()
    payments = stripe(fake)
    hold = await payments.demo_hold("d", 23_000)
    assert hold.status == "HELD"
    hold = await payments.capture(hold, 21_500, "k")
    assert (hold.status, hold.captured_minor, hold.amount_minor) == ("CAPTURED", 21_500, 23_000)
    await payments.capture(hold, 21_500, "k")
    assert fake.captures == 1, "asking twice must not charge twice"


@pytest.fixture
def quick_retry(monkeypatch):
    monkeypatch.setattr("hagglebot.payments.RETRY_SECONDS", 0)


async def test_a_charge_whose_answer_got_lost_is_confirmed(quick_retry):
    fake, keys = FakeStripe(), []

    def flaky(request):
        if not request.url.path.endswith("/capture"):
            return fake(request)
        keys.append(request.headers["idempotency-key"])
        if len(keys) == 1:
            fake(request)  # Stripe charges the card, then the connection drops.
            raise httpx.ReadTimeout("lost", request=request)
        # A repeated key gets the first answer again, as Stripe documents.
        return fake.reply(fake.intents["pi_1"])

    payments = stripe(flaky)
    hold = await payments.capture(await payments.demo_hold("d", 23_000), 21_500, "k")
    assert (hold.status, hold.captured_minor) == ("CAPTURED", 21_500)
    assert keys == ["k", "k"] and fake.captures == 1


async def test_retries_stop_after_one_and_need_a_key(quick_retry):
    tries = []

    def down(request):
        tries.append(request.url.path)
        raise httpx.ConnectError("down", request=request)

    payments = stripe(down)
    with pytest.raises(PaymentError):
        await payments.demo_hold("d", 23_000)
    assert len(tries) == 2
    with pytest.raises(PaymentError):
        await payments.release(Hold("stripe_test", "pi_1", 23_000, "HELD"))
    assert len(tries) == 3, "a POST without a key is not repeated"


async def test_card_page_is_confirmed_with_stripe_not_the_browser():
    fake = FakeStripe()
    payments = stripe(fake)
    hold = await payments.hold("d", 23_000, "Couch", "https://site.test")
    assert hold.status == "PENDING" and hold.url
    assert fake.sessions["cs_1"]["form"]["payment_intent_data[capture_method]"] == "manual"
    assert (await payments.refresh(hold)).status == "PENDING"
    fake.sessions["cs_1"].update(status="complete", payment_intent=fake.intent(23_000)["id"])
    assert (await payments.refresh(hold)).status == "HELD"


@pytest.mark.parametrize("make", [SimulatedPayments, lambda: stripe(FakeStripe())])
async def test_cannot_charge_past_the_hold(make):
    payments = make()
    hold = await payments.demo_hold("d", 23_000)
    with pytest.raises(PaymentError):
        await payments.capture(hold, 23_001, "k")
    released = await payments.release(hold)
    assert released.status == "RELEASED"
    with pytest.raises(PaymentError):
        await payments.capture(released, 100, "k")


async def test_open_card_page_is_closed_on_release():
    fake = FakeStripe()
    payments = stripe(fake)
    hold = await payments.hold("d", 23_000, "Couch", "https://site.test")
    assert (await payments.release(hold)).status == "RELEASED"
    assert fake.sessions["cs_1"]["status"] == "expired"


async def test_live_money_is_refused():
    with pytest.raises(ValueError):
        StripePayments("sk_live_x")
    with pytest.raises(ValueError):
        Settings(stripe_secret_key="sk_live_x")
    with pytest.raises(PaymentError):
        await stripe(FakeStripe(livemode=True)).demo_hold("d", 100)


def email(role="buyer", hold=None, title=None):
    listing, _ = couch()
    if title:
        listing = listing.model_copy(update={"title": title})
    terms = Terms(price_minor=21_500, options={"pickup": "tonight", "handoff": "collect"})
    approvals = {"buyer": "voice", "seller": "standing"}
    return compose(role, listing, terms, {"buyer": "Sam"}, hold, "ab" * 32, approvals)


def test_email_has_terms_receipt_and_release():
    hold = Hold("stripe_test", "pi_1", 23_000, "CAPTURED", captured_minor=21_500)
    subject, text, _ = email(hold=hold)
    assert "$215" in subject
    for part in ("pickup tonight", "pi_1", "test mode", "Released from your hold: $15"):
        assert part in text
    # The hold equals the buyer's limit, so the seller must not see it.
    seller = "".join(email("seller", hold))
    assert "$15" not in seller and "$230" not in seller


def test_email_escapes_listing_text():
    _, _, html = email(title="<img src=x onerror=alert(1)>")
    assert "<img" not in html
    assert "\n" not in email(title="Couch\nBcc: x@y.zz")[0]


async def test_mail_is_saved_without_an_account_and_sent_with_one(tmp_path):
    offline = Mailer(Settings(outbox_path=str(tmp_path), sendgrid_api_key="", mail_from=""))
    assert await offline.send("sam@example.com", "s", "t", "<p>t</p>") == "saved"
    assert json.loads(next(tmp_path.iterdir()).read_text())["to"] == "sam@example.com"
    assert await offline.send("not an address", "s", "t", "h") == "failed"

    seen = []

    def handler(request):
        seen.append(json.loads(request.content))
        return httpx.Response(202)

    settings = Settings(sendgrid_api_key="k", mail_from="deals@example.com")
    online = Mailer(settings, httpx.MockTransport(handler))
    assert await online.send("sam@example.com", "s", "t", "h") == "sent"
    assert seen[0]["personalizations"][0]["to"][0]["email"] == "sam@example.com"
    for _ in range(6):
        last = await online.send("Sam@example.com", "s", "t", "h")
    assert last == "failed" and len(seen) == 5


NOW = 1_800_000_000


def test_webhook_signature():
    body = b'{"id": "evt"}'
    mac = hmac.new(b"whsec", f"{NOW}.".encode() + body, hashlib.sha256).hexdigest()
    good = f"t={NOW},v1={mac}"
    assert webhook_is_genuine(body, good, "whsec", NOW)
    assert not webhook_is_genuine(body + b" ", good, "whsec", NOW)
    assert not webhook_is_genuine(body, good, "whsec", NOW + 400)
    assert not webhook_is_genuine(body, good, "", NOW)
    assert not webhook_is_genuine(body, "nonsense", "whsec", NOW)


def test_live_money_needs_two_switches():
    live = {"stripe_secret_key": "sk_live_x", "stripe_webhook_secret": "whsec"}
    with pytest.raises(ValueError):
        Settings(**live)
    with pytest.raises(ValueError):
        Settings(stripe_secret_key="sk_live_x", live_payments=True)
    assert Settings(**live, live_payments=True).live_payments


async def test_live_mode_refuses_test_cards_and_test_answers():
    fake = FakeStripe(livemode=False)
    payments = StripePayments("sk_live_x", httpx.MockTransport(fake), allow_live=True)
    with pytest.raises(PaymentError):
        await payments.demo_hold("d", 100)
    with pytest.raises(PaymentError):
        await payments.hold("d", 100, "Couch", "https://site.test")


async def test_seller_is_paid_the_charge_less_the_real_fee():
    fake = FakeStripe()
    payments = stripe(fake)
    account = await payments.seller_account("", "https://site.test", "a")
    assert not account.ready and account.url
    fake.accounts[account.id] = "active"
    assert (await payments.seller_account(account.id, "https://site.test", "a")).ready
    hold = await payments.capture(await payments.demo_hold("d", 23_000), 21_500, "k")
    payout = await payments.pay_out(hold, account.id, "p")
    assert (payout.amount_minor, payout.fee_minor) == (21_500 - 654, 654)
    assert fake.transfers == [(account.id, 21_500 - 654)]


async def test_a_refunded_charge_is_not_paid_out():
    fake = FakeStripe()
    payments = stripe(fake)
    hold = await payments.capture(await payments.demo_hold("d", 23_000), 21_500, "k")
    assert (await payments.refund(hold, "r")).status == "REFUNDED"
    with pytest.raises(PaymentError):
        await payments.pay_out(hold, "acct_1", "p")
    assert fake.transfers == []
