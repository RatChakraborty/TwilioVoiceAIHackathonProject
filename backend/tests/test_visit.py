"""Marketplace calls from hello to goodbye."""

import asyncio
import time

import pytest
from test_app import QUICK, settings
from test_calls import Line
from test_market import add, booked, ended, request, service

from hagglebot.call import MARKET
from hagglebot.deals import Deals
from hagglebot.desk import CustomerForm, ProviderForm, chosen, side_of, spell


@pytest.fixture
async def deals(tmp_path):
    made = Deals(settings(tmp_path), timing=QUICK)
    made.market.profiles.clear()
    yield made
    await made.close()


async def ring(deals, *turns, ticket="", browser=False):
    """Play a caller. Each turn is a phrase to wait for and what to say then."""
    line = Line(deals, browser=browser)
    line.pages = []
    send = line.receive

    async def receive(message):
        if message["type"] == "page":
            line.pages.append(message["token"])
        else:
            await send(message)

    line.call.leg._send = receive
    setup = {"customParameters": {"ticket": ticket}} if ticket else {"from": "+14125550123"}
    await line.send(type="setup", **setup)
    seen = 0
    for cue, reply in turns:
        try:
            async with asyncio.timeout(5):
                while not any(cue in s for s in line.said[seen:]):
                    assert not line.ended, line.said
                    await asyncio.sleep(0.002)
        except TimeoutError:
            pytest.fail(f"never heard {cue!r}: {line.said}")
        seen = len(line.said)
        if "accept" in cue:
            await asyncio.sleep(0.02)  # A yes sooner than anyone could react doesn't count.
        await line.send(type="prompt", voicePrompt=reply)
    return line


# The forms


@pytest.mark.parametrize(
    "text, side",
    [
        ("I need a plumber", "customer"),
        ("someone to walk my dog", "customer"),
        ("find me a provider for house cleaning", "customer"),
        ("I'm a student and I need a math tutor", "customer"),
        ("I'm a plumber", "provider"),
        ("I offer guitar lessons", "provider"),
        ("offer", "provider"),
        ("sign me up", "provider"),
        ("find me customers", "provider"),
        ("practice", ""),
        ("I'll take you on", ""),
    ],
)
def test_the_desk_knows_who_is_calling(text, side):
    assert side_of(text) == side


def test_a_form_asks_only_for_what_is_missing():
    form = CustomerForm("I need a deep clean on Saturday in Pittsburgh for under 150")
    assert "must include" in form.question()
    assert CustomerForm("a plumber for 200").question().startswith("Do weekdays")
    assert "least you'd take" in ProviderForm("I'm a plumber, 120 a job").question()


def test_secrets_never_end_up_in_what_others_can_read():
    form = CustomerForm("I need a deep clean on Saturday in Pittsburgh for under 150")
    form.hear("it must include the oven, but don't tell them my lease ends Sunday")
    form.hear("Kim")
    made = form.build()
    assert made.must == ["The oven"] and "lease" in made.keep[0]
    form = ProviderForm(
        "I offer deep cleaning in Pittsburgh, any day, 150 usually, 110 at the lowest"
    )
    form.hear("supplies are included, but don't tell them I'm short on work")
    assert "short on work" in form.keep[0]
    form.hear("yes")
    form.hear("Pat")
    made = form.build()
    assert made.about == "Supplies are included" and "short on work" in made.keep[0]
    assert (made.price_minor, made.floor_minor) == (15_000, 11_000)


def test_corrections_and_silly_amounts_are_caught():
    form = ProviderForm("I'm a plumber in Boston, any day, 120 a job")
    assert "more than your usual price" in form.hear("200")
    assert "What should customers know" in form.hear("90")
    for answer in ("no", "yes", "Pat"):
        reply = form.hear(answer)
    assert "$90" in reply and not form.confirmed
    assert form.hear("no") == "What should I change?"
    assert "$95" in form.hear("the least I'd take is 95")
    assert form.hear("yes") == "" and form.confirmed


def test_results_can_be_picked_by_number():
    assert chosen("the second one", 3) == 1 and chosen("number three", 3) == 2
    assert chosen("the third", 2) is None and chosen("two hours", 3) is None
    assert chosen("one", 3) == chosen("number one please", 3) == chosen("the first one", 3) == 0


@pytest.mark.parametrize(
    "words", ["the next one", "next one please", "that one", "no, the other one", "not this one"]
)
def test_one_is_not_always_a_number(words):
    """We ask "them, or the next one?", so people say those very words back."""
    assert chosen(words, 3) is None


async def test_the_next_one_is_not_the_first_one(deals):
    add(deals, service(price_minor=12_000, floor_minor=9_000), "Good")
    add(deals, service(price_minor=14_000), "Dear")
    customer = add(deals, request(hands_off=False))
    line = await ring(
        deals,
        ("Hagglebot", customer.person.code),
        ("Welcome back", "search"),
        ("Shall I haggle with them", "the next one"),
        ("Number 2", "that one"),
        ("Do you accept", "yes"),
    )
    await line.until("order code")
    assert [d.people["seller"].name for d in deals.market.orders(customer)] == ["Dear"]


# Whole calls


async def test_a_customer_finds_picks_and_books_by_voice(deals):
    add(deals, service(price_minor=14_000), "Dear")
    add(deals, service(price_minor=12_000, floor_minor=9_000), "Good", contact="555-0100")
    line = await ring(
        deals,
        ("Hagglebot", "I need a deep clean on a weekday for under 150"),
        ("What city", "Pittsburgh"),
        ("must include", "I can pay cash that day"),
        ("what name", "Kim"),
        ("Right?", "yes"),
        ("Shall I haggle with them", "yes"),
        ("Do you accept", "yes"),
    )
    await line.until("Goodbye")
    customer = next(p for p in deals.market.profiles.values() if p.kind == "customer")
    assert customer.person.phone == "+14125550123" and customer.person.name == "Kim"
    deal = deals.market.orders(customer)[0]
    assert deal.table.status == "ACCEPTED"
    said = " ".join(line.said)
    assert "2 in your budget" in said and "Good, deep home cleaning, usually $120" in said
    assert "Reach them at 555-0100" in said and spell(deal.people["buyer"].code) in said


async def test_the_call_moves_on_to_the_next_provider(deals):
    add(deals, service(price_minor=14_200, floor_minor=14_100), "Stubborn")
    add(deals, service(price_minor=16_000, floor_minor=11_000), "Willing")
    customer = add(deals, request(hands_off=False))
    line = await ring(
        deals,
        ("Hagglebot", " ".join(customer.person.code)),
        ("Welcome back, Sam", "search"),
        ("Shall I haggle with them", "yes"),
        ("Shall I try them", "sure"),
        ("Do you accept", "yes"),
    )
    await line.until("order code")
    names = [d.people["seller"].name for d in deals.market.orders(customer)]
    assert names == ["Willing", "Stubborn"]


async def test_hands_off_works_down_the_list_without_asking(deals):
    add(deals, service(price_minor=14_200, floor_minor=14_100), "Stubborn")
    add(deals, service(price_minor=16_000, floor_minor=11_000), "Willing")
    customer = add(deals, request(hands_off=False))
    line = await ring(
        deals,
        ("Hagglebot", customer.person.code),
        ("Welcome back", "search again"),
        ("Shall I haggle with them", "you choose"),
    )
    await line.until("order code")
    assert any("Moving on" in s for s in line.said)
    assert [d.table.status for d in deals.market.orders(customer)] == ["ACCEPTED", "NO_DEAL"]


async def test_when_nobody_fits_the_request_can_be_opened_to_providers(deals):
    line = await ring(
        deals,
        ("Hagglebot", "find me a plumber for a leaking sink, any time, under 200, 15213"),
        ("must include", "no"),
        ("what name", "Lee"),
        ("Right?", "yes"),
        ("let providers find you", "yes"),
        ("May I call this number", "yes"),
    )
    await line.until("Goodbye")
    assert all(p.person.may_call for p in deals.market.profiles.values())
    provider = add(deals, service(title="Plumbing repairs", about=""))
    assert [c["need"] for c in deals.market.find_customers(provider)] == [
        "Plumber for a leaking sink"
    ]


async def test_a_provider_signs_up_and_takes_an_open_request(deals):
    add(deals, request(open=True), "Kim")
    line = await ring(
        deals,
        ("Hagglebot", "I offer house cleaning, 150 a job and 100 at the least"),
        ("weekdays, evenings", "all of them"),
        ("do you cover", "anywhere"),
        ("customers know", "supplies are included"),
        ("without checking with you", "yes"),
        ("what name", "Sparkle"),
        ("Right?", "yes"),
        ("Shall I haggle for it", "yes"),
    )
    await line.until()
    provider = next(p for p in deals.market.profiles.values() if p.kind == "provider")
    assert provider.service.title == "House cleaning" and provider.service.floor_minor == 10_000
    assert deals.market.orders(provider)[0].table.status == "ACCEPTED"
    assert "your budget" not in " ".join(line.said)


async def test_a_provider_changes_price_and_pauses_by_voice(deals):
    provider = add(deals, service(), "Pat")
    line = await ring(
        deals,
        ("Hagglebot", provider.person.code),
        ("Welcome back, Pat", "my price is 170 now"),
        ("usual price is $170", "pause"),
        ("hidden from search", "that's all"),
    )
    await line.until("Goodbye")
    assert provider.service.price_minor == 17_000 and provider.service.paused


async def test_an_order_is_cancelled_by_voice_and_refunded(deals):
    deal = await booked(deals, pay=True)
    line = await ring(
        deals,
        ("Hagglebot", deal.people["buyer"].code),
        ("Here's your order", "I need to cancel"),
        ("Shall I cancel it", "yes"),
    )
    await line.until("on its way back")
    assert deal.handoff.state == "REFUNDED"
    again = await ring(deals, ("Hagglebot", deal.people["buyer"].code))
    await again.until("didn't find that")


async def test_a_late_cancellation_is_asked_and_answered_by_voice(deals):
    deal = await booked(deals, pay=True)
    deal.handoff.agreed_at = time.time() - 48 * 3600
    line = await ring(
        deals,
        ("Hagglebot", deal.people["buyer"].code),
        ("Here's your order", "cancel"),
        ("the other side has to agree", "yes"),
    )
    await line.until("stands until they agree")
    line = await ring(
        deals, ("Hagglebot", deal.people["seller"].code), ("Do you agree", "yes, that's fine")
    )
    await line.until("on its way back")
    assert deal.handoff.state == "REFUNDED" and deal.handoff.cancelled_by == "buyer"


async def test_the_provider_closes_a_job_with_the_customers_code(deals):
    deal = await booked(deals, pay=True)
    line = await ring(
        deals, ("Hagglebot", deal.people["seller"].code), ("Here's your order", "it's done")
    )
    await line.until("4-digit code")
    for key in deal.handoff.code:
        await line.send(type="dtmf", digit=key)
    await line.until("complete")
    assert deal.handoff.state == "COMPLETE"


async def test_a_profile_code_leads_to_its_open_order(deals):
    deal = await booked(deals)
    customer = deals.market.profiles[deal.customer_id]
    line = await ring(
        deals,
        ("Hagglebot", customer.person.code),
        ("Welcome back, Kim", "my orders"),
        ("Here's your order", "it's finished"),
        ("everything done", "yes"),
    )
    await line.until("All done")
    assert deal.handoff.state == "COMPLETE"


async def test_the_browser_gets_a_link_to_the_new_profile(deals):
    add(deals, service())
    line = await ring(
        deals,
        ("What service do you need", "deep clean, any day, under 150, Pittsburgh"),
        ("must include", "no"),
        ("what name", "Kim"),
        ("Right?", "yes"),
        ("Shall I haggle", "no thanks"),
        ticket=MARKET,
        browser=True,
    )
    await line.until("Goodbye")
    assert deals.market.by_token(line.pages[0]).request.budget_minor == 15_000


async def test_hanging_up_mid_haggle_leaves_nothing_agreed(deals):
    provider = add(deals, service(price_minor=12_000, floor_minor=9_000))
    customer = add(deals, request(hands_off=False))
    line = await ring(
        deals,
        ("Hagglebot", customer.person.code),
        ("Welcome back", "search"),
        ("Shall I haggle with them", "yes"),
    )
    await line.until("Do you accept")
    await line.call.closed()
    deal = await ended(deals, deals.market.orders(customer)[0])
    assert deal.table.status == "CANCELLED" and not deals.market.orders(provider)[0].handoff
