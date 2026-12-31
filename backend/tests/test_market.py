"""Profiles, search in both directions, moving on, and calling an order off."""

import asyncio
import random
import time

import pytest
from test_app import QUICK, auth, client, post, settings  # noqa: F401

from hagglebot.custom import TermError
from hagglebot.deals import Deals
from hagglebot.domain import Move, Terms, shared_options
from hagglebot.engine import mediate, packages
from hagglebot.handoff import HandoffError
from hagglebot.payments import PaymentError
from hagglebot.people import Person
from hagglebot.search import REACH, Record, fits, interest, match, serves
from hagglebot.services import (
    Request,
    Service,
    customer_mandate,
    listing_for,
    provider_mandate,
    trade_of,
    understand,
)
from hagglebot.speech import borrows, check_line
from hagglebot.store import Store
from hagglebot.table import Table, TableError


def service(**changes):
    values = {
        "title": "Deep home cleaning",
        "about": "Kitchen and bathrooms. Supplies included.",
        "price_minor": 15_000,
        "floor_minor": 11_000,
        "when": {"weekday": 0, "weekend": 1_000},
        "where": {"visit": 0},
    }
    return Service(**{**values, **changes})


def request(**changes):
    values = {"need": "Deep clean of an apartment", "budget_minor": 14_000, "hands_off": True}
    return Request(**{**values, **changes})


@pytest.fixture
async def deals(tmp_path):
    made = Deals(settings(tmp_path), timing=QUICK)
    made.market.profiles.clear()  # Only the people that each test adds.
    yield made
    await made.close()


def add(deals, wants, name="Sam", **person):
    return deals.market.join(Person(name=name, **person), wants)


async def ended(deals, deal):
    """Wait until this haggle, and any that it leads to, are over."""
    async with asyncio.timeout(10):
        while deals._tasks:
            await asyncio.sleep(0.002)
    return deal


# Understanding


@pytest.mark.parametrize(
    "text, expected",
    [
        (
            "I need a deep clean of a two bedroom apartment on Saturday in Pittsburgh for under 150",
            {
                "need": "Deep clean of a two bedroom apartment",
                "trade": "cleaning",
                "budget_minor": 15_000,
                "when": ["weekend"],
                "area": "Pittsburgh",
            },
        ),
        (
            "find me a plumber for a leaking sink, up to two hundred dollars, any evening",
            {
                "need": "Plumber for a leaking sink",
                "trade": "plumbing",
                "budget_minor": 20_000,
                "when": ["evening"],
            },
        ),
        (
            "I'm looking for a math tutor for three hours online, my budget is 40",
            {
                "need": "Math tutor",
                "trade": "tutoring",
                "budget_minor": 4_000,
                "where": ["remote"],
                "hours": 3,
            },
        ),
        (
            "I need my laptop screen fixed 15213",
            {"need": "My laptop screen fixed", "trade": "repair", "area": "15213"},
        ),
    ],
)
def test_one_sentence_fills_in_a_request(text, expected):
    assert understand(text) == expected


def test_trades_are_told_apart():
    assert trade_of("someone to fix a leaky tap") == "plumbing"
    assert trade_of("guitar lessons for my son") == "music"
    assert trade_of("practice with the couch") == ""


def test_profiles_refuse_what_an_agent_could_not_say():
    with pytest.raises(TermError, match="can't be more than your usual price"):
        service(floor_minor=16_000)
    with pytest.raises(TermError, match="reword"):
        service(about="Another customer wants this slot")
    with pytest.raises(TermError, match="can't say"):
        request(say=["I'll pay up to 140"])


# Ranking


def test_only_what_cannot_be_haggled_rules_a_provider_out():
    assert fits(service(), request())
    assert not fits(service(title="Dog walking", about=""), request())
    assert not fits(service(), request(when=["evening"]))
    assert not fits(service(), request(where=["remote"]))
    assert not fits(service(areas=["Boston"]), request(area="Pittsburgh"))
    assert fits(service(areas=["Boston"], where={"remote": 0}), request(area="Pittsburgh"))
    assert serves(["Pittsburgh, PA"], "pittsburgh") and serves([], "Rome")


def test_prices_just_outside_the_budget_are_kept_apart():
    inside = match(service(price_minor=14_000), request())
    outside = match(service(price_minor=round(14_000 * REACH)), request())
    assert inside.group == "in_budget" and inside.over_minor == 0
    assert outside.group == "close" and outside.over_minor == 4_200
    assert match(service(price_minor=round(14_000 * REACH) + 100), request()) is None


def test_hourly_prices_are_compared_for_the_whole_job():
    hourly = service(price_minor=4_000, floor_minor=3_000, unit="hour")
    assert match(hourly, request(hours=3)).price_minor == 12_000
    assert match(hourly, request(hours=5)) is None


def test_a_better_fit_a_lower_price_and_a_good_record_each_help():
    plain = match(service(), request(must=["Supplies included"]))
    assert not plain.unsure
    vague = match(service(about=""), request(must=["Supplies included"]))
    assert vague.score < plain.score and vague.unsure == ["Supplies included"]
    assert match(service(price_minor=12_000), request()).score > match(service(), request()).score
    good, bad = Record(finished=5), Record(finished=1, cancelled=4)
    assert (
        match(service(), request(), good).score
        > match(service(), request()).score
        > match(service(), request(), bad).score
    )


def test_the_order_never_depends_on_a_private_number():
    asks = request()
    for floor in (5_000, 11_000, 14_900):
        assert match(service(floor_minor=floor), asks) == match(service(), asks)
        assert interest(service(floor_minor=floor), asks) == interest(service(), asks)
    for budget in (100, 14_000, 900_000):
        assert interest(service(), request(budget_minor=budget)) == interest(service(), asks)


async def test_what_the_other_side_sees_holds_no_limits(deals):
    provider = add(
        deals, service(floor_minor=11_100, keep=["I need the work"], say=["Ten years in"])
    )
    customer = add(deals, request(budget_minor=14_300, open=True, keep=["My lease ends soon"]))
    shown = str(deals.market.search(customer.request, customer))
    assert "11100" not in shown and "need the work" not in shown and "floor" not in shown
    seen = str(deals.market.find_customers(provider))
    assert "14300" not in seen and "budget" not in seen and "lease" not in seen
    before = deals.market.find_customers(provider)
    customer.request.budget_minor = 2_000
    assert deals.market.find_customers(provider) == before, "or a provider could feel it out"


async def test_real_people_come_before_samples_and_paused_ones_are_left_out(deals):
    sample = add(deals, service(price_minor=10_000, floor_minor=9_000), simulated=True)
    real, _ = add(deals, service()), add(deals, service(paused=True))
    customer = add(deals, request(budget_minor=16_000))
    assert [p.id for p, _ in deals.market.ranked(customer.request)] == [real.id, sample.id]


# Haggling and moving on


async def test_the_agent_moves_on_until_a_provider_can_meet_the_budget(deals):
    stubborn = add(deals, service(price_minor=14_200, floor_minor=14_100), "Stubborn")
    willing = add(deals, service(price_minor=16_000, floor_minor=11_000), "Willing")
    customer = add(deals, request(), email="sam@example.com")
    first = await deals.market.move_on(customer)
    await ended(deals, first)
    second, first_again = deals.market.orders(customer)
    assert first_again is first and first.table.status == "NO_DEAL"
    assert first.provider_id == stubborn.id and second.provider_id == willing.id
    assert second.table.status == "ACCEPTED" and second.table.terms.price_minor <= 14_000
    assert deals.market.orders(willing) == [second]
    assert deals.market.view(customer)["orders"][0]["with"] == "Willing"


async def test_a_search_with_no_match_ends_and_says_so(deals, tmp_path):
    for n in range(2):
        add(deals, service(price_minor=15_000 + n * 100, floor_minor=14_500))
    customer = add(deals, request(), email="sam@example.com")
    await ended(deals, await deals.market.move_on(customer))
    assert [d.table.status for d in deals.market.orders(customer)] == ["NO_DEAL"] * 2
    assert await deals.market.move_on(customer) is None
    assert any("No match yet" in p.read_text() for p in tmp_path.glob("*.json"))
    deals.market.change(customer, request(budget_minor=16_000))
    assert await deals.market.move_on(customer), "new wishes start the search again"


async def test_a_provider_can_pick_an_open_request(deals, tmp_path):
    provider = add(deals, service())
    shy = add(deals, request())
    keen = add(deals, request(open=True, hands_off=False), email="kim@example.com")
    assert [c["id"] for c in deals.market.find_customers(provider)] == [keen.id]
    with pytest.raises(TableError, match="isn't a match"):
        await deals.market.connect(provider, shy.id)
    deal = await deals.market.connect(provider, keen.id)
    assert deal.table.status == "DRAFT", "it waits for the customer"
    mail = "".join(p.read_text() for p in tmp_path.glob("*.json"))
    assert deal.people["buyer"].token in mail and "14000" not in mail
    with pytest.raises(TableError, match="haggling with someone else"):
        await deals.market.connect(provider, keen.id)


async def test_the_same_pair_cannot_haggle_forever(deals):
    provider = add(deals, service(floor_minor=14_900))
    customer = add(deals, request())
    for _ in range(3):
        await ended(deals, await deals.market.connect(customer, provider.id))
    with pytest.raises(TableError, match="enough times"):
        await deals.market.connect(customer, provider.id)


async def test_a_provider_who_wants_a_say_is_never_picked_automatically(deals):
    provider = add(deals, service(ask_first=True))
    customer = add(deals, request())
    assert await deals.market.move_on(customer) is None
    deal = await deals.market.connect(customer, provider.id)
    assert deal.table.status == "DRAFT" and not deal.table.mandates["seller"].auto_close


def test_the_final_price_leaves_both_sides_something():
    """Neither side gets less than about a quarter of what there was to gain."""
    rng = random.Random(4)
    shares = []
    for seed in range(300):
        price = rng.randrange(60, 400) * 100
        offer = service(price_minor=price, floor_minor=int(price * rng.uniform(0.6, 0.9)))
        wish = request(budget_minor=int(price * rng.uniform(0.8, 2)))
        listing = listing_for(offer, wish)
        table = Table(f"t{seed}", listing, seed=seed)
        table.seat(customer_mandate(wish, listing))
        table.seat(provider_mandate(offer, wish, listing))
        table.start()
        while table.status == "NEGOTIATING":
            table.commit(table.plan())
        if table.terms is None:
            continue
        buyer, seller = table.mandates["buyer"], table.mandates["seller"]
        assert table.terms.price_minor <= max(price, seller.reservation(table.terms.options))
        # A big budget is no reason to pay more than the usual price, so it isn't counted as a gain.
        spare = max(0, buyer.reservation(table.terms.options) - price)
        gains = buyer.surplus(table.terms) - spare, seller.surplus(table.terms)
        assert min(gains) >= 0
        if sum(gains) > 2_000:
            shares.append(min(gains) / sum(gains))
    assert len(shares) > 150 and min(shares) > 0.15


# Orders


async def booked(deals, pay=False, **changes):
    provider = add(
        deals, service(**changes), "Pat", email="pat@example.com", contact="412-555-0100"
    )
    customer = add(deals, request(), "Kim", email="kim@example.com", contact="kim at 5 Oak St")
    deal = await ended(deals, await deals.market.connect(customer, provider.id))
    assert deal.table.status == "ACCEPTED"
    if pay:
        await deals.pay_now(deal, "test_card", "https://site.test")
        assert deal.table.status == "PAID"
    return deal


async def test_both_sides_get_the_order_with_its_specs(deals, tmp_path):
    deal = await booked(deals)
    mails = [p.read_text() for p in sorted(tmp_path.glob("*.json"))]
    assert len(mails) == 2
    for mail in mails:
        assert "Order confirmed" in mail and "Deep clean of an apartment" in mail
        assert "14000" not in mail and "$110" not in mail, "no private limits"
    assert "412-555-0100" in "".join(mails) and "5 Oak St" in "".join(mails)
    assert deals.view(deal, "buyer")["contact"] == "412-555-0100"
    assert "contact" not in deals.view(deal)


async def test_the_order_and_the_rule_for_cancelling_are_part_of_what_is_approved(deals):
    deal = await booked(deals)
    before = deal.table.terms_digest
    deal.table.listing.job.append("And the windows")
    assert deal.table.terms_digest != before


@pytest.mark.parametrize("role", ["buyer", "seller"])
async def test_either_side_can_cancel_an_unpaid_order(deals, role):
    deal = await booked(deals)
    assert await deals.cancel_order(deal, role, "Something came up") == "cancelled"
    assert deal.handoff.state == "CANCELLED" and deal.handoff.cancelled_by == role
    with pytest.raises(HandoffError):
        await deals.cancel_order(deal, role)
    with pytest.raises(TableError):
        await deals.pay_now(deal, "test_card", "")
    with pytest.raises(HandoffError):
        await deals.confirm_handoff(deal, "buyer")


async def test_a_paid_order_is_refunded_once(deals):
    deal = await booked(deals, pay=True)
    assert await deals.cancel_order(deal, "buyer") == "cancelled"
    assert deal.handoff.state == "REFUNDED" and deal.hold.status == "REFUNDED"
    actions = [e["action"] for e in deal.table.audit.events]
    assert actions.count("refunded") == 1 and "paid_out" not in actions


async def test_after_the_free_period_it_takes_the_providers_yes(deals, tmp_path):
    deal = await booked(deals, pay=True)
    deal.handoff.agreed_at = time.time() - 25 * 3600
    assert await deals.cancel_order(deal, "buyer", "Changed my mind") == "asked"
    assert deal.table.status == "PAID" and deal.handoff.state == "WAITING"
    assert any("Changed my mind" in p.read_text() for p in tmp_path.glob("*.json"))
    with pytest.raises(HandoffError, match="already asked"):
        await deals.cancel_order(deal, "buyer")
    await deals.answer_cancel(deal, False)
    assert deal.handoff.cancel_refused and deal.handoff.state == "WAITING"
    with pytest.raises(HandoffError):
        await deals.answer_cancel(deal, True)
    assert await deals.cancel_order(deal, "seller") == "cancelled"
    assert deal.handoff.state == "REFUNDED"


async def test_a_refund_that_fails_changes_nothing(deals, monkeypatch):
    deal = await booked(deals, pay=True)

    async def broken(hold, key):
        raise PaymentError("The bank is closed.")

    with monkeypatch.context() as patch:
        patch.setattr(deals.simulated, "refund", broken)
        with pytest.raises(PaymentError):
            await deals.cancel_order(deal, "seller")
    assert deal.handoff.state == "WAITING" and not deal.handoff.cancelled_by
    assert await deals.cancel_order(deal, "seller") == "cancelled"


async def test_a_provider_who_cancels_drops_in_the_ranking(deals):
    deal = await booked(deals)
    provider = deals.market.profiles[deal.provider_id]
    before = deals.market.ranked(request())[0][1].score
    await deals.cancel_order(deal, "seller")
    assert deals.market.record(provider) == Record(cancelled=1)
    assert deals.market.ranked(request())[0][1].score < before


async def test_profiles_and_orders_survive_a_restart(tmp_path):
    config = settings(tmp_path, database_path=str(tmp_path / "h.db"))
    deals = Deals(config, timing=QUICK)
    deals.market.profiles.clear()
    deal = await booked(deals)
    token = deals.market.profiles[deal.customer_id].person.token
    gone = add(deals, request())
    deals.market.leave(gone)
    await deals.close()
    again = Deals(config, timing=QUICK, store=Store(config.database_path))
    await again.restore()
    customer = again.market.by_token(token)
    assert again.market.orders(customer)[0].id == deal.id
    assert again.market.by_token(gone.person.token) is None
    assert await again.cancel_order(again.deals[deal.id], "seller") == "cancelled"
    await again.close()


def test_the_host_never_goes_over_the_asking_price():
    offer, wish = service(price_minor=7_600, floor_minor=6_500), request(budget_minor=30_000)
    listing = listing_for(offer, wish)
    mandates = customer_mandate(wish, listing), provider_mandate(offer, wish, listing)
    shared = shared_options(listing, *mandates)
    for seed in range(40):
        assert mediate(listing, *mandates, shared, seed).price_minor <= 7_600


def test_a_service_is_not_talked_about_as_a_thing():
    listing = listing_for(service(), request())
    done = {"when": "weekday", "where": "visit"}
    move = Move(role="seller", action="offer", terms=Terms(price_minor=15_000, options=done))
    assert check_line(
        "It can be yours for $150 with weekday service and a home visit.", listing, move, []
    )
    assert not check_line(
        "We'd do it for $150 with weekday service and a home visit.", listing, move, []
    )


def test_agreed_terms_in_the_middle_are_left_alone():
    offer, wish = service(price_minor=20_000, floor_minor=10_000), request(budget_minor=20_000)
    listing = listing_for(offer, wish)
    table = Table("t", listing, seed=3)
    table.seat(customer_mandate(wish, listing))
    table.seat(provider_mandate(offer, wish, listing))
    package = packages(shared_options(listing, *table.mandates.values()))[0]
    fair = Terms(price_minor=15_000, options=package)
    assert table._even_out(fair) == fair and not table.evened
    moved = table._even_out(Terms(price_minor=10_500, options=package))
    assert moved.price_minor >= 12_000 and table.evened


# Over HTTP


def test_the_web_api_from_search_to_refund(client):  # noqa: F811
    found = client.post("/api/market/search", json={"text": "deep clean for 150"}).json()
    assert found["heard"]["budget_minor"] == 15_000 and found["in_budget"]
    assert all(c["simulated"] for c in found["in_budget"] + found["close"])
    body = {
        "name": "Kim",
        "email": "kim@example.com",
        "request": {"need": "Deep clean", "budget_minor": 15_000, "hands_off": True},
    }
    token = client.post("/api/market/profiles", json=body).json()["token"]
    view = client.get("/api/market/me", headers=auth(token)).json()
    assert view["next"] and view["request"]["budget_minor"] == 15_000
    deal = client.post("/api/market/me/next", json={}, headers=auth(token)).json()
    for _ in range(200):
        orders = client.get("/api/market/me", headers=auth(token)).json()["orders"]
        if orders[0]["status"] == "PAID":
            break
        time.sleep(0.02)
    assert orders[0]["status"] == "PAID" and orders[0]["simulated"]
    assert deal["token"]
    after = post(client, orders[0]["token"], "cancel", {"reason": "Found a mop"}).json()
    assert after["handoff"]["state"] == "REFUNDED"
    assert client.get("/api/market/me", headers=auth("nope")).status_code == 401
    assert client.post("/api/market/me/delete", json={}, headers=auth(token)).json()["deleted"]
    assert client.get("/api/market/me", headers=auth(token)).status_code == 401


def test_bad_profiles_are_refused_with_a_reason(client):  # noqa: F811
    path = "/api/market/profiles"
    assert client.post(path, json={"name": "Kim"}).status_code == 422
    dear = service().model_dump() | {"floor_minor": 20_000}
    refused = client.post(path, json={"service": dear})
    assert refused.status_code == 409 and "usual price" in refused.json()["detail"]


async def test_someone_who_wants_a_say_is_called_if_they_said_we_may(deals):
    rung = []

    async def ring(deal, role):
        rung.append((deal.id, role))

    deals.call_to_join = ring
    asker = add(deals, service(ask_first=True), "Pat", phone="+14125550123", may_call=True)
    # A number typed on the web is only passed on after a deal, and never rung.
    typed = add(deals, service(ask_first=True), "Lee", contact="+14125550124")
    first = await deals.market.connect(add(deals, request()), asker.id)
    await deals.market.connect(add(deals, request()), typed.id)
    await asyncio.sleep(0.01)
    assert rung == [(first.id, "seller")]


async def test_a_provider_can_finish_a_job_for_a_simulated_customer(deals):
    """Nobody is there to read out the code, and with a real customer it is still needed."""
    deal = await booked(deals, pay=True)
    assert not deals.view(deal, "seller")["with_sample"]
    with pytest.raises(HandoffError):
        await deals.confirm_handoff(deal, "seller")
    deal.people["buyer"].simulated = True
    assert deals.view(deal, "seller")["with_sample"]
    await deals.confirm_handoff(deal, "seller")
    assert deal.handoff.state == "COMPLETE"


def test_a_customers_agent_does_not_argue_the_providers_case():
    listing = listing_for(service(about="Two people come, so it goes quickly."), request())
    move = Move(role="buyer", action="offer", terms=Terms(price_minor=9_000, options={}))
    heard = "Two people come, so it's done quickly. We're asking $140."
    assert borrows("And two people come, so it's $90.", move, listing, "")
    assert borrows("Two people come and it goes quickly. We'd pay $90.", move, listing, heard)
    assert not borrows(
        "It goes quickly with two people, but $90 is our price.", move, listing, heard
    )
    assert not borrows("We'd pay $90.", move, listing, heard)
