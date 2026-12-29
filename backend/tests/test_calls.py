"""Phone calls that don't go to plan, and the calls that we place."""

import asyncio
from urllib.parse import parse_qs

import httpx
import pytest
from fastapi.testclient import TestClient
from test_app import AUTH, BUYER, QUICK, SID, auth, new_pair, settings
from twilio.request_validator import RequestValidator

from hagglebot.call import MAX_CODE_TRIES, WELCOME, Call, spoken_code
from hagglebot.deals import Deals
from hagglebot.domain import Mandate, Terms
from hagglebot.main import create_app
from hagglebot.phone import TICKET_SECONDS, CallError, Phone
from hagglebot.table import TableError


class Line:
    """One caller. Their end reports each sentence as played, as Twilio does."""

    def __init__(self, deals, browser=False):
        self.said, self.ended = [], False
        self.call = Call(deals, self.receive, browser=browser)

    async def receive(self, message):
        if message["type"] == "end":
            self.ended = True
            return
        self.said.append(message["token"])
        for value in ("on", "off"):
            self.call.leg.on_info({"name": "agentSpeaking", "value": value})

    async def send(self, **message):
        await self.call.on_message(message)

    async def until(self, words=None):
        """Wait for a sentence, or for the call to end."""
        async with asyncio.timeout(5):
            while not (self.ended if words is None else any(words in s for s in self.said)):
                await asyncio.sleep(0.002)


@pytest.fixture
async def deals(tmp_path):
    made = Deals(settings(tmp_path), timing=QUICK)
    yield made
    await made.close()


def test_codes_are_read_from_speech():
    assert spoken_code("Four two seven, one 9 oh") == "427190"
    assert spoken_code("it's a couch") == ""


async def test_too_many_wrong_codes_end_the_call(deals):
    line = Line(deals)
    await line.send(type="setup")
    await line.until(WELCOME)
    for _ in range(MAX_CODE_TRIES):
        await line.send(type="prompt", voicePrompt="one two three four five six")
    await line.until()
    assert "couldn't find that deal" in line.said[-1] and not deals.deals


async def test_keypad_digits_make_a_code_and_other_keys_are_ignored(deals):
    deal = deals.create_practice()
    line = Line(deals)
    await line.send(type="setup")
    await line.until(WELCOME)
    for key in "*" + deal.people["buyer"].code + "#":
        await line.send(type="dtmf", digit=key)
    await line.until("the most you'd pay")
    await line.send(type="dtmf", digit="5")
    assert line.call.deal is deal and line.call.digits == ""


async def test_the_bike_can_be_asked_for_by_name(deals):
    line = Line(deals)
    await line.send(type="setup")
    await line.send(type="prompt", voicePrompt="can I try the bike")
    await line.until("You're buying a")
    assert "bike" in line.call.deal.table.listing.title.lower()


async def test_a_finished_deal_says_so(deals):
    deal = deals.create_practice()
    deal.table.cancel("test")
    line = Line(deals, browser=True)
    await line.send(type="setup", customParameters={"ticket": deal.people["buyer"].token})
    await line.until()
    assert line.said == ["That deal is already finished. Thanks for calling."]


async def test_half_heard_and_unknown_messages_are_harmless(deals):
    deal = deals.create_practice()
    line = Line(deals)
    await line.send(type="setup", customParameters={"ticket": deal.people["buyer"].token})
    await line.until("the most you'd pay")
    await line.send(type="prompt", voicePrompt="two", last=False)
    await line.send(type="prompt", voicePrompt="   ")
    await line.send(type="interrupt")
    await line.send(type="error", description="a hiccup")
    await line.send(type="something new")
    for _ in range(8):
        await line.send(type="info", name="agentSpeaking", value="off")
    assert line.call.inbox.empty() and len(line.said) == 1
    await line.send(type="prompt", voicePrompt="two thirty")
    await line.until("friendly, charming or tough")


async def test_a_brief_the_table_refuses_is_asked_again(deals):
    pair = deals.create_practice()
    refused = [True]
    seat = deals.seat

    async def seat_once(deal, mandate):
        if refused:
            refused.clear()
            raise TableError("That can't be right.")
        await seat(deal, mandate)

    deals.seat = seat_once
    line = Line(deals)
    await line.send(type="setup", customParameters={"ticket": pair.people["buyer"].token})
    await line.until("the most you'd pay")
    await line.send(type="prompt", voicePrompt="two thirty")
    await line.until("friendly, charming or tough")
    await line.send(type="prompt", voicePrompt="friendly")
    await line.until("Is that right?")
    await line.send(type="prompt", voicePrompt="yes")
    await line.until("That can't be right.")
    assert "the most you'd pay" in line.said[-1] and "buyer" not in pair.table.mandates


async def test_a_brief_finished_on_the_page_moves_the_call_on(deals):
    deal = deals.create_practice()
    line = Line(deals)
    await line.send(type="setup", customParameters={"ticket": deal.people["buyer"].token})
    await line.until("the most you'd pay")
    await deals.seat(deal, Mandate(role="buyer", **{**BUYER, "limit_minor": 21_000}))
    await line.send(type="prompt", voicePrompt="hello?")
    await line.until("You'll hear both agents")
    assert deal.table.mandates["buyer"].limit_minor == 21_000


async def test_a_crash_or_a_very_long_call_ends_politely(tmp_path):
    deals = Deals(settings(tmp_path, max_call_seconds=0), timing=QUICK)
    line = Line(deals)
    await line.send(type="setup")
    await line.until()
    assert "out of time" in line.said[-1]

    deals = Deals(settings(tmp_path), timing=QUICK)
    deals.by_token = lambda token: 1 / 0
    line = Line(deals)
    await line.send(type="setup", customParameters={"ticket": "x"})
    await line.until()
    assert "something went wrong" in line.said[-1]


async def test_hanging_up_early_leaves_nothing_running(deals):
    line = Line(deals)
    await line.call.closed()
    line = Line(deals)
    await line.send(type="setup")
    await line.until(WELCOME)
    worker = line.call.worker
    await line.call.closed()
    await asyncio.wait({worker}, timeout=2)
    assert worker.cancelled() and not line.call.leg.open


# Calls that we place


def ringing(tmp_path, answer=None, **changes):
    placed = []

    def twilio(request):
        placed.append({k: v[0] for k, v in parse_qs(request.content.decode()).items()})
        return answer or httpx.Response(201, json={})

    config = settings(tmp_path, outbound_calls=True, **changes)
    deals = Deals(config, timing=QUICK)
    phone = Phone(config, deals, httpx.MockTransport(twilio))
    deal = deals.create_practice()
    deal.people["buyer"].phone = "+14155550123"
    return phone, deal, placed


async def test_a_ticket_opens_one_deal_until_it_expires(tmp_path, monkeypatch):
    phone, deal, placed = ringing(tmp_path)
    await phone.ring(deal, "buyer")
    assert placed[0]["To"] == "+14155550123" and int(placed[0]["TimeLimit"]) > 60
    ticket = placed[0]["Url"].partition("ticket=")[2]
    assert phone.redeem(ticket) == (deal, "buyer") and phone.redeem("made-up") is None
    late = phone.tickets[ticket][0] + 1
    monkeypatch.setattr("hagglebot.phone.time.time", lambda: late)
    assert phone.redeem(ticket) is None and TICKET_SECONDS <= 600


async def test_a_refused_call_and_the_daily_cap_say_dial_in(tmp_path):
    phone, deal, _ = ringing(tmp_path, httpx.Response(400, json={}))
    with pytest.raises(CallError, match="didn't go through"):
        await phone.ring(deal, "buyer")
    await phone.ring_with_result(deal, "buyer")  # Only logged, because nobody is waiting.
    phone, deal, placed = ringing(tmp_path, outbound_daily_cap=0)
    with pytest.raises(CallError, match="limit"):
        await phone.ring(deal, "buyer")
    assert not placed


async def test_the_result_call_tells_only_the_outcome(tmp_path):
    phone, deal, _ = ringing(tmp_path)
    assert "couldn't agree" in phone.result_text(deal)
    deal.table.terms = Terms(
        price_minor=21_000, options={"pickup": "tonight", "handoff": "collect"}
    )
    deal.table.status = "ACCEPTED"
    assert "at $210 with pickup tonight" in phone.result_text(deal)


def test_twilio_gets_the_right_instructions_for_a_ticket(tmp_path):
    config = settings(tmp_path, outbound_calls=True)
    app = create_app(config, Deals(config, timing=QUICK))
    with TestClient(app) as client:
        pair = new_pair(client)
        deal, _ = app.state.deals.by_token(pair["buyer_token"])
        app.state.phone.tickets["good"] = (2e10, deal.id, "buyer")

        def post(path):
            signed = RequestValidator(AUTH).compute_signature(f"https://haggle.test{path}", {})
            return client.post(path, headers={"x-twilio-signature": signed})

        live = post("/voice/live?ticket=good")
        assert live.status_code == 200 and pair["buyer_token"] in live.text
        assert "agree on a deal" in post("/voice/result?ticket=good").text
        assert post("/voice/live?ticket=bad").status_code == 404
        assert post("/voice/result?ticket=bad").status_code == 404
        assert client.post("/voice/live?ticket=good").status_code == 403
        assert SID not in live.text


def test_call_me_needs_consent_and_a_real_number(tmp_path):
    config = settings(tmp_path, outbound_calls=True)
    app = create_app(config, Deals(config, timing=QUICK))
    with TestClient(app) as client:
        placed = []
        app.state.phone.client = httpx.AsyncClient(
            transport=httpx.MockTransport(lambda r: placed.append(r) or httpx.Response(201))
        )
        me = auth(client.post("/api/practice", json={}).json()["token"])
        number = {"phone": "+14155550123"}
        assert client.post("/api/me/call", json=number, headers=me).status_code == 422
        bad = {"phone": "+19005550123x", "consent": True}
        assert client.post("/api/me/call", json=bad, headers=me).status_code == 409
        assert not placed
        good = client.post("/api/me/call", json={**number, "consent": True}, headers=me)
        assert good.json() == {"calling": True} and len(placed) == 1
