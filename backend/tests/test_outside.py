"""Google Maps and eBay: what we send, what we show, what we keep, and browsing it all by voice."""

import asyncio
import json
import logging

import httpx
import pytest
from fastapi.testclient import TestClient
from test_app import AUTH, QUICK, SID, settings
from test_market import add, request, service
from test_visit import ring
from twilio.request_validator import RequestValidator

from hagglebot.deals import Deals
from hagglebot.main import create_app
from hagglebot.outside import Outside, OutsideError, cents, item_words, job_words, link, wants_item
from hagglebot.phone import CallError, Phone
from hagglebot.services import understand

KEYS = {
    "google_maps_api_key": "maps-key",
    "ebay_client_id": "id",
    "ebay_client_secret": "secret",
    "ebay_sandbox": False,
}


def business(n, **changes):
    return {
        "id": f"ChIJplace{n:04}",
        "displayName": {"text": f"Pipe Pros {n}"},
        "formattedAddress": f"{n} Main St, Pittsburgh, PA 15213, USA",
        "primaryTypeDisplayName": {"text": "Plumber"},
        "businessStatus": "OPERATIONAL",
        "googleMapsUri": f"https://maps.google.com/?cid={n}",
        **changes,
    }


def item(n, price="180.00", **changes):
    return {
        "title": f"Road bike {n}",
        "price": {"value": price, "currency": "USD"},
        "condition": "Used",
        "legacyItemId": f"11000000000{n}",
        "itemWebUrl": f"https://www.ebay.com/itm/11000000000{n}",
        "shippingOptions": [{"shippingCost": {"value": "20.00", "currency": "USD"}}],
        **changes,
    }


class World:
    """Google, eBay and Twilio, as far as we need them."""

    def __init__(self):
        self.asked: list[httpx.Request] = []
        self.places = [business(1), business(2)]
        self.items = [item(1), item(2, "150.00"), item(3, "290.00")]
        self.phone = "+1 412-555-0142"
        self.down = False

    def __call__(self, asked: httpx.Request) -> httpx.Response:
        self.asked.append(asked)
        if self.down:
            return httpx.Response(503)
        path = asked.url.path
        if path.endswith("places:searchText"):
            return httpx.Response(200, json={"places": self.places})
        if "/v1/places/" in path:
            return httpx.Response(200, json={"internationalPhoneNumber": self.phone})
        if path.endswith("/token"):
            return httpx.Response(200, json={"access_token": "t", "expires_in": 7200})
        return httpx.Response(200, json={"itemSummaries": self.items})

    def sent(self) -> str:
        """Everything that left our server, apart from the keys."""
        return " ".join(f"{a.url} {a.content.decode()}" for a in self.asked).lower()


@pytest.fixture
def world():
    return World()


def outside(tmp_path, world, **changes):
    return Outside(settings(tmp_path, **{**KEYS, **changes}), httpx.MockTransport(world))


@pytest.fixture
async def deals(tmp_path, world):
    made = Deals(settings(tmp_path, **KEYS), timing=QUICK, outside=outside(tmp_path, world))
    made.market.profiles.clear()
    yield made
    await made.close()


# What leaves this server


@pytest.mark.parametrize(
    "said, words",
    [
        ("I need a plumber for a leaking toilet, my landlord John is awful", "plumber leaking toilet Plumbing"),
        ("piano lessons in Boston", "piano lessons Music lessons"),
        ("a locksmith in Denver tonight for 90 dollars", "locksmith"),
    ],
)  # fmt: skip
def test_only_the_kind_of_job_is_sent(said, words):
    heard = understand(said)
    assert job_words(heard["need"], heard.get("trade", "")) == words


def test_buying_a_thing_is_told_apart_from_hiring():
    assert wants_item("I want to buy a used road bike") and wants_item("find a couch on ebay")
    assert not wants_item("I need someone to buy my groceries")
    assert not wants_item("I used to have a cleaner")
    assert item_words("To buy a red KitchenAid mixer") == "red kitchenaid mixer"


async def test_a_budget_never_reaches_google_or_ebay(tmp_path, world):
    made = outside(tmp_path, world)
    heard = understand("a plumber in Pittsburgh for under 173")
    await made.places(heard["need"], heard["trade"], heard["area"])
    found = await made.listings("buy a road bike under 200")
    assert "173" not in world.sent() and "200" not in world.sent()
    assert "pittsburgh" in world.sent() and "road+bike" in world.sent()
    # The budget still counts, with the shipping, once the answer is here.
    assert [i["title"] for i in found] == ["Road bike 1", "Road bike 2"]


async def test_google_is_asked_only_for_what_we_show(tmp_path, world):
    await outside(tmp_path, world).places("Plumber", "plumbing", "Pittsburgh")
    fields = world.asked[0].headers["x-goog-fieldmask"]
    assert "phone" not in fields.lower() and "*" not in fields and "review" not in fields


async def test_without_a_place_or_a_key_nothing_is_sent(tmp_path, world):
    assert await outside(tmp_path, world).places("Plumber", "plumbing", "") == []
    without = outside(tmp_path, world, google_maps_api_key="", ebay_client_id="")
    assert await without.places("Plumber", "plumbing", "Pittsburgh") == []
    assert await without.listings("buy a bike") == []
    assert world.asked == []


# What comes back


async def test_closed_businesses_and_odd_links_are_left_out(tmp_path, world):
    world.places = [
        business(1, businessStatus="CLOSED_PERMANENTLY"),
        business(2, googleMapsUri="https://google.com.evil.test/x"),
        business(3, id="../../secrets"),
        business(4),
    ]
    found = await outside(tmp_path, world).places("Plumber", "plumbing", "Pittsburgh")
    assert [p["name"] for p in found] == ["Pipe Pros 4"]
    assert link("javascript:alert(1)", "ebay.com") == ""
    assert link("http://www.ebay.com/itm/1", "ebay.com") == ""


async def test_prices_are_whole_cents_in_dollars(tmp_path, world):
    assert (cents("249.99"), cents("0.1"), cents("1.005"), cents("NaN"), cents(None)) == (
        24_999, 10, None, None, None,
    )  # fmt: skip
    world.items = [
        item(1, "99.95", shippingOptions=[{"shippingCostType": "CALCULATED"}]),
        item(2, price={"value": "80.00", "currency": "GBP"}),
    ]
    found = await outside(tmp_path, world).listings("buy a road bike")
    assert [(i["price_minor"], i["shipping_minor"]) for i in found] == [(9_995, None)]


async def test_a_number_that_costs_the_caller_is_never_offered(tmp_path, world):
    made = outside(tmp_path, world)
    assert await made.number("ChIJplace0001") == "+14125550142"
    for bad in ("+1 900-555-0142", "+44 20 7946 0000", ""):
        world.phone = bad
        assert await made.number("ChIJplace0001") == ""
    with pytest.raises(OutsideError):
        await made.number("../places:searchText")


async def test_daily_limits_hold(tmp_path, world):
    made = outside(tmp_path, world, places_daily_cap=1, places_phone_daily_cap=0, ebay_daily_cap=0)
    await made.places("Plumber", "plumbing", "Pittsburgh")
    for ask in (
        lambda: made.places("Plumber", "plumbing", "Pittsburgh"),
        lambda: made.number("ChIJplace0001"),
        lambda: made.listings("buy a bike"),
    ):
        with pytest.raises(OutsideError, match="limit"):
            await ask()
    assert len(world.asked) == 1


async def test_the_test_site_and_one_sign_in(tmp_path, world):
    made = outside(tmp_path, world, ebay_sandbox=True)
    await asyncio.gather(made.listings("buy a bike"), made.listings("buy a lamp"))
    assert {a.url.host for a in world.asked} == {"api.sandbox.ebay.com"}
    assert sum(a.url.path.endswith("/token") for a in world.asked) == 1


async def test_nothing_from_outside_is_kept_or_logged(deals, world, caplog):
    caplog.set_level(logging.DEBUG, logger="hagglebot")
    line = await ring(
        deals, ("say browse", "browse plumbers in Pittsburgh"), ("Want their number", "stop")
    )
    await line.until()
    world.down = True
    with pytest.raises(OutsideError):
        await deals.outside.places("Plumber", "plumbing", "Pittsburgh")
    dump = "".join(deals.store.db.iterdump())
    for text in (caplog.text, dump):
        assert "Pipe Pros" not in text and "ChIJ" not in text and "maps-key" not in text


# The web


@pytest.fixture
def client(tmp_path, world):
    config = settings(tmp_path, **KEYS)
    deals = Deals(config, timing=QUICK, outside=outside(tmp_path, world))
    with TestClient(create_app(config, deals)) as made:
        yield made


def test_the_web_api_for_places_and_items(client, world):
    shown = client.get("/api/config").json()
    assert shown["places"] and shown["items"] and "maps-key" not in json.dumps(shown)
    ask = {"text": "a plumber for under 200"}
    assert client.post("/api/outside/places", json=ask).json() == {"places": [], "needs_area": True}
    found = client.post("/api/outside/places", json=ask | {"area": "Pittsburgh"})
    assert len(found.json()["places"]) == 2 and found.headers["cache-control"] == "no-store"
    online = client.post("/api/outside/places", json={"text": "a math tutor online"}).json()
    assert online == {"places": [], "needs_area": False}
    number = client.post("/api/outside/places/number", json={"id": "ChIJplace0001"}).json()
    assert number == {"number": "+14125550142"}
    items = client.post("/api/outside/items", json={"text": "buy a road bike under 200"}).json()
    assert len(items["items"]) == 2
    # Our own results never mix with anyone else's.
    ours = client.post("/api/market/search", json=ask).json()
    assert "Pipe Pros" not in json.dumps(ours)
    world.down = True
    assert client.post("/api/outside/items", json={"text": "buy a lamp"}).status_code == 409


# By voice


async def test_browsing_goes_from_our_providers_to_local_businesses(deals):
    add(deals, service(), "Ann")
    line = await ring(
        deals,
        ("say browse", "browse deep cleaning in Pittsburgh"),
        ("skip to local", "local businesses please"),
        ("aren't on Hagglebot", "next"),
        ("Number 2: Pipe Pros 2", "yes, the number"),
        ("4 1 2, 5 5 5, 0 1 4 2", "that's all, bye"),
    )
    await line.until()
    said = " ".join(line.said)
    assert "Ann" in said and "2 local businesses on Google Maps" in said
    assert "put you through" not in said, "outbound calls are off"
    assert not deals.deals


async def test_picking_one_of_ours_while_browsing_leads_to_a_haggle(deals):
    add(deals, service(), "Ann")
    line = await ring(
        deals,
        ("say browse", "browse deep cleaning on a weekday in Pittsburgh"),
        ("Ann", "yes, haggle with them"),
        ("most you'd pay", "170"),
        ("must include", "no"),
        ("what name", "Kim"),
        ("They get this phone number once you both agree", "yes"),
    )
    await line.until("Do you accept")
    assert [d.people["seller"].name for d in deals.deals.values()] == ["Ann"]
    assert [d.table.listing.job[0] for d in deals.deals.values()] == ["Deep cleaning"]
    await line.call.closed()


async def test_a_new_search_can_start_at_any_point(deals, world):
    line = await ring(
        deals,
        ("say browse", "just looking around"),
        ("What kind of help", "a plumber"),
        ("What city or ZIP", "Pittsburgh"),
        ("aren't on Hagglebot", "look for a used road bike under 200"),
        ("These are on eBay", "what's the cheapest"),
        ("Road bike 2, $150 plus $20 shipping", "yes"),
        ("1 1 0 0 0 0 0 0 0 0 0 2", "no thanks"),
    )
    await line.until()


async def test_the_caller_is_put_through_and_our_ai_leaves(tmp_path, deals):
    config = settings(tmp_path, outbound_calls=True)
    phone = Phone(config, deals)
    deals.connect_to = phone.connect_to
    line = await ring(
        deals,
        ("say browse", "find me local plumbers in Pittsburgh"),
        ("Want their number", "yes"),
        ("Shall I put you through", "yes please"),
    )
    ends = []
    send = line.call.leg._send

    async def watch(message):
        if message["type"] == "end":
            ends.append(message)
        await send(message)

    line.call.leg._send = watch
    await line.until()
    twiml = phone.after(ends[0]["handoffData"])
    assert ">+14125550142</Number>" in twiml and 'timeLimit="900"' in twiml
    assert "+14125550142" not in ends[0]["handoffData"]
    # The ticket works once, and an ordinary goodbye just hangs up.
    assert "Dial" not in phone.after(ends[0]["handoffData"]) and "Dial" not in phone.after("")


def test_putting_through_has_the_same_limits_as_other_calls(tmp_path):
    config = settings(tmp_path, outbound_calls=True, outbound_daily_cap=1)
    phone = Phone(config, Deals(config))
    phone.connect_to("+14125550142")
    with pytest.raises(CallError, match="limit"):
        phone.connect_to("+14125550142")
    off = Phone(settings(tmp_path), Deals(config))
    with pytest.raises(CallError):
        off.connect_to("+14125550142")


def test_only_twilio_can_ask_what_comes_next(client):
    url, form = "https://haggle.test/voice/after", {"HandoffData": "made-up"}
    assert client.post("/voice/after", data=form).status_code == 403
    signed = {"X-Twilio-Signature": RequestValidator(AUTH).compute_signature(url, form)}
    answer = client.post("/voice/after", data=form, headers=signed)
    assert answer.status_code == 200 and "Dial" not in answer.text and SID not in answer.text


async def test_when_nobody_on_hagglebot_fits_local_businesses_are_offered(deals):
    line = await ring(
        deals,
        ("say browse", "I need a plumber on a weekday in Pittsburgh for 150"),
        ("must include", "no"),
        ("what name", "Kim"),
        ("Right?", "yes"),
        ("Want to hear them?", "no"),
        ("let providers find you", "no"),
    )
    await line.until()


async def test_the_browser_shows_results_while_they_are_read(deals):
    line = await ring(deals)
    shown = []

    async def receive(message):
        if message["type"] == "found":
            shown.append(message)
        else:
            await line.receive(message)

    from test_calls import Line

    line = Line(deals, browser=True)
    line.call.leg._send = receive
    await line.send(type="setup", customParameters={"ticket": "market"})
    await line.until("look around")
    await line.send(type="prompt", voicePrompt="buy a road bike")
    await line.until("These are on eBay")
    assert len(shown[0]["items"]) == 3
    await line.call.closed()


# Who our AI may call


async def test_calling_us_is_not_permission_to_call_back(deals):
    rung = []

    async def call(deal, role):
        rung.append(role)

    deals.call_to_join = call
    turns = [
        ("say browse", "I offer deep cleaning in Pittsburgh, any day, 150 usually, 110 at the lowest"),
        ("customers know", "no"),
        ("without checking with you", "no"),
        ("what name", "Pat"),
        ("Right?", "yes"),
        ("May I call this number, with this AI voice", "no"),
    ]  # fmt: skip
    line = await ring(deals, *turns)
    await line.until()
    pat = next(p for p in deals.market.profiles.values() if p.person.name == "Pat")
    assert not pat.person.may_call
    kim = add(deals, request(), "Kim")
    await deals.market.connect(kim, pat.id)
    await asyncio.sleep(0.01)
    assert rung == []

    pat.person.may_call = True
    lee = add(deals, request(), "Lee")
    deals.deals.clear()
    await deals.market.connect(lee, pat.id)
    await asyncio.sleep(0.01)
    assert rung == ["seller"]
    line = await ring(deals, ("say browse", "stop calling me"))
    await line.until()
    assert "won't call" in line.said[-1] and not pat.person.may_call


def test_a_call_from_us_says_it_is_an_ai_and_how_to_stop(deals):
    deal = deals.create_practice("couch")
    said = Phone.result_text(deal)
    assert "an AI" in said and "automated" in said and "stop calling me" in said
    assert 'name="called"' in Phone(deals.settings, deals).answer("t", called=True)


async def test_who_is_calling_is_the_first_thing_said(deals):
    deal = deals.create_practice("couch")
    from test_calls import Line

    line = Line(deals)
    parameters = {"ticket": deal.people["buyer"].token, "called": "yes"}
    await line.send(type="setup", customParameters=parameters)
    await line.until("an AI that haggles")
    assert "an AI that haggles" in line.said[0]
    await line.call.closed()


# More of what callers do, one row per way through a browse


BROWSES = {
    "hearing them all, again, and picking by place": [
        ("say browse", "browse deep cleaning in Pittsburgh"),
        ("Shall I haggle with them, go on", "say that again"),
        ("Shall I haggle with them, go on", "hmm"),
        ("Say yes to haggle", "the next one"),
        ("Number 2: Ann", "next"),
        ("aren't on Hagglebot", "sorry, say that again"),
        ("Pipe Pros 1", "hmm"),
        ("Say yes for the number of Pipe Pros 1", "the second one"),
        ("The number for Pipe Pros 2", "goodbye"),
    ],
    "the cheapest of ours": [
        ("say browse", "browse deep cleaning in Pittsburgh"),
        ("Shall I haggle with them, go on", "next"),
        ("Number 2: Ann", "the cheapest one"),
        ("so I can haggle with Bob", ""),
    ],
    "changing the search while hearing ours": [
        ("say browse", "browse deep cleaning in Pittsburgh"),
        ("Shall I haggle with them, go on", "look for a plumber in Pittsburgh"),
        ("aren't on Hagglebot", "not now"),
    ],
    "from help to buying": [
        ("say browse", "browse"),
        ("What kind of help", "I want to buy a lamp"),
        ("These are on eBay", "that's all"),
    ],
    "to the end of the eBay list": [
        ("say browse", "I want to buy a road bike"),
        ("These are on eBay", "say that again"),
        ("Road bike 1", "hmm"),
        ("Say yes for the item number", "next"),
        ("Number 2: Road bike 2", "the next one"),
        ("Number 3: Road bike 3", "next"),
        ("That was the last one", "no"),
    ],
    "to the end of the local list": [
        ("say browse", "local plumbers in Pittsburgh"),
        ("aren't on Hagglebot", "the next one"),
        ("Number 2: Pipe Pros 2", "no"),
        ("That was the last one", "find me a road bike to buy"),
        ("These are on eBay", "bye"),
    ],
}  # fmt: skip


@pytest.mark.parametrize("turns", BROWSES.values(), ids=BROWSES)
async def test_ways_through_a_browse(deals, turns):
    add(deals, service(price_minor=13_000), "Ann")
    add(
        deals, service(price_minor=12_000, about="", where={"visit": 0}, when={"evening": 0}), "Bob"
    )
    goes_on = not turns[-1][1]
    line = await ring(deals, *(turns[:-1] if goes_on else turns))
    await line.until(turns[-1][0] if goes_on else None)
    await line.call.closed()


@pytest.mark.parametrize(
    "turns",
    [
        [("say browse", "local plumbers in Pittsburgh"), ("Google Maps isn't answering", "bye")],
        [("say browse", "buy a road bike"), ("eBay isn't answering", "bye")],
    ],
)
async def test_an_outage_is_explained_on_the_call(deals, world, turns):
    world.down = True
    line = await ring(deals, *turns)
    await line.until()


async def test_an_outage_leaves_our_own_providers_working(deals, world):
    world.down = True
    add(deals, service(), "Ann")
    turns = [("say browse", "browse deep cleaning in Pittsburgh"), ("Ann", "bye")]
    line = await ring(deals, *turns)
    await line.until()
    assert "Google" not in " ".join(line.said)


async def test_missing_numbers_and_empty_searches_are_explained(deals, world):
    world.phone, world.items = "", []
    line = await ring(
        deals,
        ("say browse", "local plumbers in Pittsburgh"),
        ("Want their number", "yes"),
        ("no number for Pipe Pros 1", "look for a used road bike under 50"),
        ("couldn't find that on eBay", "bye"),
    )
    await line.until()


async def test_a_caller_can_say_no_to_being_put_through(tmp_path, deals):
    phone = Phone(settings(tmp_path, outbound_calls=True), deals)
    deals.connect_to = phone.connect_to
    line = await ring(
        deals,
        ("say browse", "local plumbers in Pittsburgh"),
        ("Want their number", "yes"),
        ("Shall I put you through", "no thanks"),
        ("Tell me what else", "bye"),
    )
    await line.until()
    assert not phone.connections and not phone.placed


async def test_without_keys_a_caller_never_hears_of_google_or_ebay(tmp_path):
    made = Deals(settings(tmp_path), timing=QUICK)
    made.market.profiles.clear()
    turns = [
        ("say browse", "browse plumbers in Pittsburgh"),
        ("couldn't find anyone", "I want to buy a lamp"),
        ("What city", "Pittsburgh"),
        ("couldn't find anyone", "bye"),
    ]
    line = await ring(made, *turns)
    await line.until()
    assert not any(word in " ".join(line.said) for word in ("Google", "eBay"))
    await made.close()


# Rules that the rest of the code must keep


async def test_neither_model_ever_sees_what_came_from_outside(deals, monkeypatch):
    seen, watched = [], []

    async def watch(*args, **more):
        seen.append(repr((args, more)))

    for model in (deals.model, deals.local):
        for name in ("text", "json", "say", "answer", "pick", "hear"):
            if hasattr(model, name):
                monkeypatch.setattr(model, name, watch)
                watched.append(name)
    turns = [
        ("say browse", "local plumbers in Pittsburgh"),
        ("Want their number", "yes"),
        ("Tell me what else", "I want to buy a road bike"),
        ("These are on eBay", "bye"),
    ]
    line = await ring(deals, *turns)
    await line.until()
    assert seen == [] and len(watched) == 6


@pytest.mark.parametrize("answer", [[], "no", {"places": None}, {"places": [{}]}])
async def test_an_answer_in_the_wrong_shape_is_no_results(tmp_path, answer):
    made = Outside(
        settings(tmp_path, **KEYS), httpx.MockTransport(lambda _: httpx.Response(200, json=answer))
    )
    assert await made.places("Plumber", "plumbing", "Pittsburgh") == []
    assert await made.listings("buy a lamp") == []


def test_search_words_stay_out_of_the_web_librarys_log(client):
    assert not logging.getLogger("httpx").isEnabledFor(logging.INFO)


def test_twilio_listens_for_our_words_and_reports_back(tmp_path):
    config = settings(tmp_path)
    twiml = Phone(config, Deals(config)).answer()
    assert 'hints="' in twiml and "Plumbing" in twiml and "browse" in twiml
    assert 'action="https://haggle.test/voice/after"' in twiml and 'name="called"' not in twiml


def test_a_signed_ticket_puts_the_caller_through_once(tmp_path, world):
    config = settings(tmp_path, outbound_calls=True, **KEYS)
    made = create_app(config, Deals(config, timing=QUICK, outside=outside(tmp_path, world)))
    url = "https://haggle.test/voice/after"
    form = {"HandoffData": made.state.deals.connect_to("+14125550142")}
    signed = {"X-Twilio-Signature": RequestValidator(AUTH).compute_signature(url, form)}
    with TestClient(made) as web:
        assert "+14125550142" in web.post("/voice/after", data=form, headers=signed).text
        assert "Dial" not in web.post("/voice/after", data=form, headers=signed).text


async def test_permission_to_call_lasts_through_a_restart(tmp_path):
    config = settings(tmp_path, database_path=str(tmp_path / "deals.db"))
    first = Deals(config, timing=QUICK)
    pat = add(first, service(), "Pat", phone="+14125550123", may_call=True)
    await first.close()
    second = Deals(config, timing=QUICK)
    await second.restore()
    again = second.market.profiles[pat.id]
    assert again.person.may_call
    second.stop_calls("+14125550123")
    await second.close()
    third = Deals(config, timing=QUICK)
    await third.restore()
    assert not third.market.profiles[pat.id].person.may_call
    await third.close()


async def test_no_result_call_without_permission(tmp_path):
    sent = []

    def twilio(asked):
        sent.append(asked)
        return httpx.Response(201, json={})

    config = settings(tmp_path, outbound_calls=True)
    made = Deals(config, timing=QUICK)
    phone = Phone(config, made, httpx.MockTransport(twilio))
    deal = made.create_practice("couch")
    deal.people["buyer"].phone = "+14125550123"
    await phone.ring_with_result(deal, "buyer")
    await phone.ring_to_join(deal, "buyer")
    assert sent == []
    deal.people["buyer"].may_call = True
    await phone.ring_with_result(deal, "buyer")
    assert len(sent) == 1
    await made.close()
