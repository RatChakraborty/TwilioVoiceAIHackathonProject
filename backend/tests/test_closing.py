"""Money and handoff when something fails, and what survives a restart."""

import httpx
import pytest
from test_app import BUYER, QUICK, SELLER, auth, client, new_pair, paid_pair, post, settings  # noqa: F401
from test_money_moves import FakeStripe, stripe

from hagglebot.config import Settings
from hagglebot.deals import MAX_DEALS_PER_DAY, Deals, Person
from hagglebot.domain import Mandate, Terms
from hagglebot.handoff import MAX_CODE_TRIES, Handoff, HandoffError
from hagglebot.mailer import PER_ADDRESS_PER_DAY, Mailer
from hagglebot.payments import Hold, PaymentError, SimulatedPayments, webhook_is_genuine
from hagglebot.samples import couch
from hagglebot.store import Store
from hagglebot.table import TableError

PACKAGE = {"pickup": "saturday", "handoff": "collect"}


def agreed(deals, price=21_000, practice=False):
    """A deal both sides said yes to, ready to be settled."""
    listing, seller = couch()
    deal = deals.create(listing, {"seller": Person(), "buyer": Person()}, practice)
    values = {"pickup": {"saturday": 0, "tonight": 0}, "handoff": {"collect": 0, "deliver": 0}}
    deal.table.seat(Mandate(role="buyer", limit_minor=23_000, values=values))
    deal.table.seat(seller)
    deal.table.start()
    deal.table._propose(Terms(price_minor=price, options=PACKAGE))
    for role in ("buyer", "seller"):
        if deal.table.status == "PROPOSED":
            deal.table.approve(role, deal.table.terms_digest)
    return deal


def make(tmp_path, payments=None, **changes):
    return Deals(settings(tmp_path, **changes), payments=payments, timing=QUICK)


async def test_a_failed_charge_can_be_paid_again_without_a_second_charge(tmp_path):
    fake = FakeStripe()
    deals = make(tmp_path, stripe(fake))
    deal = agreed(deals)
    deal.hold = await deals.payments.demo_hold(deal.id, 23_000)
    fake.intents[deal.hold.id]["status"] = "canceled"  # The bank dropped the hold.
    assert "didn't go through" in await deals.settle(deal)
    assert deal.payment_problem and deal.table.status == "ACCEPTED"
    await deals.pay_now(deal, "test_card", "https://site.test")
    assert deal.table.status == "PAID" and not deal.payment_problem and fake.captures == 1
    with pytest.raises(TableError):
        await deals.pay_now(deal, "test_card", "https://site.test")
    assert await deals.settle(deal) == "" and fake.captures == 1


async def test_a_card_page_finished_after_the_haggle_is_charged_once(tmp_path):
    fake = FakeStripe()
    deals = make(tmp_path, stripe(fake))
    deal = agreed(deals)
    await deals.settle(deal)
    await deals.pay_now(deal, "card", "https://site.test")
    assert deal.hold.status == "PENDING" and deal.hold.url and deal.table.status == "ACCEPTED"
    assert deals.by_payment("cs_1") is deal and deals.by_payment("cs_2") is None
    intent = fake.intent(21_000)
    fake.sessions["cs_1"].update(status="complete", payment_intent=intent["id"])
    for _ in range(2):  # Stripe's message and the buyer's return can both arrive.
        await deals.refresh_hold(deal)
    assert deal.table.status == "PAID" and fake.captures == 1


async def test_an_abandoned_card_page_charges_nothing(tmp_path):
    fake = FakeStripe()
    payments = stripe(fake)
    hold = await payments.hold("d", 23_000, "Couch", "https://site.test")
    fake.sessions["cs_1"]["status"] = "expired"
    assert (await payments.refresh(hold)).status == "RELEASED"
    with pytest.raises(PaymentError):
        await payments.capture(hold, 100, "k")


async def test_a_capture_sent_twice_charges_once():
    fake = FakeStripe()
    payments = stripe(fake)
    hold = await payments.demo_hold("d", 23_000)
    for _ in range(2):
        hold = await payments.capture(hold, 21_000, "same")
    assert fake.captures == 1 and hold.captured_minor == 21_000
    assert (await payments.release(hold)).status == "CAPTURED", "a charge can't be released"
    simulated = SimulatedPayments()
    hold = await simulated.capture(await simulated.demo_hold("d", 500), 400, "k")
    assert (await simulated.capture(hold, 400, "k")).captured_minor == 400
    with pytest.raises(PaymentError):
        await simulated.capture(hold, 300, "k")


@pytest.mark.parametrize(
    "reply",
    [
        httpx.Response(402, json={"error": {"code": "card_declined"}}),
        httpx.Response(200, text="<html>not json</html>"),
        httpx.Response(200, json={"id": "pi_1", "status": "requires_capture", "livemode": True}),
        httpx.ConnectError("down"),
    ],
)
async def test_any_strange_answer_from_stripe_is_a_payment_error(reply):
    def answer(request):
        if isinstance(reply, Exception):
            raise reply
        return reply

    with pytest.raises(PaymentError):
        await stripe(answer).demo_hold("d", 100)


async def test_no_payout_before_a_charge_settles_or_when_the_fee_eats_it():
    fake = FakeStripe()
    payments = stripe(fake)
    hold = await payments.demo_hold("d", 23_000)
    with pytest.raises(PaymentError):
        await payments.pay_out(hold, "acct_1", "p")
    with pytest.raises(PaymentError):
        await payments.refund(hold, "r")
    tiny = await payments.capture(await payments.demo_hold("d", 100), 20, "k")
    with pytest.raises(PaymentError, match="fee"):
        await payments.pay_out(tiny, "acct_1", "p")
    assert not fake.transfers
    with pytest.raises(PaymentError):
        await SimulatedPayments().pay_out(Hold("simulated", "x", 100, "HELD"), "a", "k")


async def test_a_refund_sent_twice_refunds_once():
    fake = FakeStripe()
    payments = stripe(fake)
    hold = await payments.capture(await payments.demo_hold("d", 23_000), 21_000, "k")
    first = await payments.refund(hold, "r")
    fake.intents.clear()  # A second request would now fail.
    assert (await payments.refund(first, "r")).status == "REFUNDED"


async def test_a_payout_that_fails_is_offered_again(tmp_path):
    fake = FakeStripe()
    deals = make(tmp_path, stripe(fake))
    deal = agreed(deals)
    deal.hold = await deals.payments.demo_hold(deal.id, 23_000)
    await deals.settle(deal)
    seller = deal.people["seller"]
    seller.account_id, seller.account_ready = "acct_1", True
    pay_out = deals.payments.pay_out

    async def refuse(*_):
        raise PaymentError("not settled yet")

    deals.payments.pay_out = refuse
    await deals.confirm_handoff(deal, "buyer")
    assert deal.handoff.state == "COMPLETE" and not deal.handoff.payout_id
    deals.payments.pay_out, fake.accounts["acct_1"] = pay_out, "active"
    for _ in range(2):
        await deals.payout_account(deal, "https://site.test")
    assert len(fake.transfers) == 1 and deal.handoff.payout_minor < 21_000


async def test_practice_never_uses_a_live_payment_account(tmp_path):
    class Live(SimulatedPayments):
        live = True

    deals = make(tmp_path, Live())
    practice, real = agreed(deals, practice=True), agreed(deals)
    assert deals.provider(practice) is deals.simulated
    assert deals.provider(real) is deals.payments


async def test_a_hold_that_fails_stops_a_real_deal_but_not_practice(tmp_path):
    deals = make(tmp_path)

    async def down(*_):
        raise PaymentError("Stripe is unreachable")

    deals.payments.demo_hold = down
    buyer = Mandate(role="buyer", **BUYER)
    practice = deals.create_practice()
    await deals.seat(practice, buyer)
    assert practice.hold is None and "buyer" in practice.table.mandates
    listing, _ = couch()
    real = deals.create(listing, {"seller": Person(), "buyer": Person()})
    with pytest.raises(PaymentError):
        await deals.seat(real, buyer, "test_card")
    assert "buyer" not in real.table.mandates
    await deals.close()


async def test_a_card_hold_covers_the_limit_or_the_brief_is_refused(tmp_path):
    deals = make(tmp_path)
    listing, _ = couch()
    deal = deals.create(listing, {"seller": Person(), "buyer": Person()})
    await deals.seat(deal, Mandate(role="buyer", **BUYER), "test_card")
    first = deal.hold
    await deals.seat(deal, Mandate(role="buyer", **{**BUYER, "limit_minor": 20_000}), "test_card")
    assert deal.hold is first
    with pytest.raises(TableError, match="hold covers"):
        await deals.seat(
            deal, Mandate(role="buyer", **{**BUYER, "limit_minor": 23_500}), "test_card"
        )
    with pytest.raises(TableError, match="asking price"):
        await deals.seat(deal, Mandate(role="seller", **{**SELLER, "limit_minor": 99_000}))


async def test_a_restart_finishes_what_was_agreed_and_skips_damaged_deals(tmp_path):
    path = str(tmp_path / "deals.db")
    deals = Deals(settings(tmp_path), store=Store(path), timing=QUICK)
    deal, damaged = agreed(deals), agreed(deals)
    deal.hold = await deals.payments.demo_hold(deal.id, 23_000)
    deals.save(deal)
    data = damaged.dump()
    data["table"]["events"][0]["details"] = {"auto_close": True}
    deals.store.save(damaged.id, data)

    again = Deals(settings(tmp_path), store=Store(path), timing=QUICK)
    await again.restore()
    assert list(again.deals) == [deal.id]
    assert again.deals[deal.id].table.status == "PAID"
    third = Deals(settings(tmp_path), store=Store(path), timing=QUICK)
    await third.restore()
    assert third.deals[deal.id].dump() == again.deals[deal.id].dump(), "nothing happens twice"


async def test_the_daily_limit_on_new_deals_holds(tmp_path):
    deals = make(tmp_path)
    first = deals.create_practice()
    deals.deals |= {str(n): first for n in range(MAX_DEALS_PER_DAY)}
    with pytest.raises(TableError, match="too many"):
        deals.create_practice()


async def test_one_market_deal_can_be_taken_once(tmp_path):
    deals = make(tmp_path)
    with pytest.raises(TableError, match="expired"):
        await deals.take_from_market("gone", "x")
    values = {"pickup": {"saturday": 0, "tonight": 0}, "handoff": {"collect": 0, "deliver": 0}}
    market = deals.open_market(Mandate(role="buyer", limit_minor=24_000, values=values), "", "")
    with pytest.raises(TableError, match="isn't available"):
        await deals.take_from_market(market.id, "nobody")
    deal = await deals.take_from_market(market.id, market.view()["best"])
    assert deal.table.status == "PAID" and deal.practice, "simulated sellers are practice"
    with pytest.raises(TableError, match="isn't available"):
        await deals.take_from_market(market.id, market.view()["best"])
    assert [t.status for t in market.tables].count("PAID") == 1
    assert not [t for t in market.tables if t.status in ("PROPOSED", "NEGOTIATING")]


# The handoff


def test_guessing_the_handoff_code_locks_it():
    handoff = Handoff(code="4321")
    for _ in range(MAX_CODE_TRIES):
        with pytest.raises(HandoffError, match="doesn't match"):
            handoff.confirm("seller", "1234")
    with pytest.raises(HandoffError, match="Too many"):
        handoff.confirm("seller", "4321")
    handoff.confirm("buyer")
    assert handoff.state == "COMPLETE"
    for late in (lambda: handoff.report("late"), handoff.check_refund):
        with pytest.raises(HandoffError):
            late()


def test_only_the_buyer_sees_the_handoff_code():
    handoff = Handoff(code="4321", note="Wobbly")
    assert handoff.view("buyer")["code"] == "4321"
    assert "4321" not in str(handoff.view("seller")) + str(handoff.view("public"))
    assert "Wobbly" not in str(handoff.view("public"))


def test_closing_steps_need_a_deal(client):  # noqa: F811
    pair = new_pair(client)
    assert post(client, pair["buyer_token"], "received").status_code == 409
    assert post(client, pair["buyer_token"], "problem", {"note": "Broken"}).status_code == 409
    assert post(client, pair["token"], "refund").status_code == 409
    assert client.get("/api/me/record", headers=auth(pair["token"])).status_code == 409


def test_an_unpaid_deal_has_nothing_to_refund(client):  # noqa: F811
    pair, _ = paid_pair(client, "none")
    reply = post(client, pair["token"], "refund")
    assert reply.status_code == 409 and "Nothing was charged" in reply.json()["detail"]


def test_a_problem_in_practice_is_refunded_at_once(client):  # noqa: F811
    deals = client.app.state.deals

    async def close_a_practice_deal():
        deal = agreed(deals, practice=True)
        deal.people["seller"].simulated = True
        deal.hold = await deals.simulated.demo_hold(deal.id, 23_000)
        await deals.settle(deal)
        return deal

    deal = client.portal.call(close_a_practice_deal)
    view = post(client, deal.people["buyer"].token, "problem", {"note": "Broken leg"}).json()
    assert view["handoff"]["state"] == view["payment"]["status"] == "REFUNDED"


# Email and Stripe's messages


async def test_mail_limits_and_failures(tmp_path):
    sent = []

    def sendgrid(request):
        sent.append(request)
        return httpx.Response(500 if len(sent) == 1 else 202)

    config = settings(tmp_path, sendgrid_api_key="k", mail_from="a@example.com")
    mailer = Mailer(config, httpx.MockTransport(sendgrid))
    assert await mailer.send("not an address", "s", "t", "h") == "failed" and not sent
    results = [await mailer.send("b@example.com", "s", "t", "h") for _ in range(20)]
    assert results[:2] == ["failed", "sent"]
    assert len(sent) == PER_ADDRESS_PER_DAY and set(results[len(sent) :]) == {"failed"}


@pytest.mark.parametrize("header", ["", "t=1", "v1=abc", "t=abc,v1=x", "t=1,v1=é", "nonsense"])
def test_malformed_webhook_headers_are_refused(header):
    assert not webhook_is_genuine(b"{}", header, "whsec", now=2)
    assert not webhook_is_genuine(b"{}", header, "")


def test_a_key_that_is_not_from_stripe_is_refused():
    with pytest.raises(ValueError):
        Settings(stripe_secret_key="pk_test_x")
