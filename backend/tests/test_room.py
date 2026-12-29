import asyncio

import pytest

from hagglebot.call import Call
from hagglebot.config import Settings
from hagglebot.deals import Deals
from hagglebot.leg import Leg, Timing
from hagglebot.listen import Listener
from hagglebot.llm import Model
from hagglebot.rehearse import many
from hagglebot.room import Room
from hagglebot.samples import couch
from hagglebot.speech import Speaker
from hagglebot.table import Table

FAST = Timing(
    chars_per_second=20_000,
    lead_seconds=0.002,
    grace_seconds=0.5,
    gap_seconds=0.001,
    reaction_seconds=0.0005,
    noise_seconds=0.1,
    answer_seconds=0.1,
    approval_seconds=0.5,
    rejoin_seconds=0.15,
)


class Phone:
    """A person on a call. Plays each line for `seconds`, then reports that it ended."""

    def __init__(self, role, seconds=0.004, reports=True):
        self.role, self.seconds, self.reports = role, seconds, reports
        self.heard = []
        self.log = []
        self.leg = Leg(role, self.receive, FAST)
        self.leg.reports_playback = reports
        self.room = None
        self.script = []

    async def receive(self, message):
        if message["type"] != "text":
            self.log.append((message["type"], None))
            return
        self.heard.append(message)
        self.log.append(("start", message["token"]))
        asyncio.create_task(self.play(message["token"]))

    async def play(self, text):
        if self.reports:
            self.leg.on_info({"type": "info", "name": "agentSpeaking", "value": "on"})
        await asyncio.sleep(self.seconds)
        self.log.append(("end", text))
        if self.reports:
            self.leg.on_info({"type": "info", "name": "agentSpeaking", "value": "off"})
        for trigger, action in list(self.script):
            if trigger in text:
                self.script.remove((trigger, action))
                await action()

    def when(self, trigger, *words):
        async def speak():
            for word in words:
                await self.speak(word)

        self.script.append((trigger, speak))

    async def speak(self, text):
        self.leg.on_interrupt()
        self.room.heard_noise(self.role)
        await self.room.hear(self.role, text)

    @property
    def lines(self):
        return [m["token"] for m in self.heard]


def model():
    return Model(Settings(llm_base_url="", llm_api_key="", llm_model=""))


def build(*phones, buyer_limit=23_000, hands_off=(), simulated=(), **options):
    listing, seller = couch()
    seller = seller.model_copy(update={"auto_close": "seller" in hands_off})
    values = {"pickup": {"saturday": 500, "tonight": 0}, "handoff": {"collect": 0, "deliver": 0}}
    buyer = seller.model_copy(
        update={
            "role": "buyer",
            "limit_minor": buyer_limit,
            "values": values,
            "auto_close": "buyer" in hands_off,
        }
    )
    table = Table("deal-1", listing, seed=11)
    table.seat(buyer)
    table.seat(seller)
    room = Room(
        table, Listener(model()), Speaker(model()), simulated=set(simulated), timing=FAST, **options
    )
    for phone in phones:
        phone.room = room
        room.join(phone.leg)
    return room


async def finish(room):
    await asyncio.wait_for(room.start(), 8)
    return room.table


async def test_both_lines_hear_the_same_haggle_in_step():
    slow, fast = Phone("buyer", 0.03), Phone("seller", 0.002)
    slow.when("Do you accept", "yes")
    fast.when("Do you accept", "yes please")
    room = build(slow, fast)
    table = await finish(room)
    assert table.status == "ACCEPTED"
    said = [line["text"] for line in room.lines]
    for phone in (slow, fast):
        assert [t for t in phone.lines if t in said] == said
        assert phone.log[-1][0] == "end" and phone.leg.open is False
    # The slow line always finished before the next one started.
    spoken = [entry for entry in slow.log if entry[1] in said]
    assert [kind for kind, _ in spoken] == ["start", "end"] * len(said)


async def test_each_agent_has_its_own_voice():
    phone = Phone("buyer")
    phone.when("Do you accept", "yes")
    room = build(phone, simulated=["seller"])
    await finish(room)
    voices = {m["token"]: m["lang"] for m in phone.heard}
    assert {voices[line["text"]] for line in room.lines if line["role"] == "buyer"} == {"en-US"}
    assert {voices[line["text"]] for line in room.lines if line["role"] == "seller"} == {"en-GB"}


async def test_whispers_stay_private_and_change_the_haggle():
    buyer, seller = Phone("buyer", 0.03), Phone("seller", 0.002)
    buyer.when("My client is asking", "offer two hundred")
    buyer.when("Do you accept", "yes")
    seller.when("Do you accept", "yes")
    events = []
    room = build(buyer, seller, on_change=events.append)
    table = await finish(room)
    assert table.history[1].terms.price_minor == 20_000
    assert any("I'll say $200" in line for line in buyer.lines)
    assert not any("I'll say $200" in line for line in seller.lines)
    assert any("checking with my client" in line for line in seller.lines)
    assert not any("checking with my client" in line for line in buyer.lines)
    assert "two hundred" not in str(events)


async def test_no_agent_speaks_during_a_whisper():
    buyer, seller = Phone("buyer"), Phone("seller")
    room = build(buyer, seller)
    during = []

    async def raise_limit():
        buyer.leg.on_interrupt()
        room.heard_noise("buyer")
        await room.hear("buyer", "go up to two forty")
        before = len(room.lines)
        await asyncio.sleep(0.05)
        during.append(len(room.lines) - before)
        await room.hear("buyer", "yes")

    buyer.script.append(("My client is asking", raise_limit))
    buyer.when("Do you accept", "yes")
    seller.when("Do you accept", "yes")
    table = await finish(room)
    assert during == [0]
    assert table.mandates["buyer"].limit_minor == 24_000


async def test_noise_without_words_resumes_by_itself():
    buyer = Phone("buyer")
    room = build(buyer, simulated=["seller"])

    async def cough():
        buyer.leg.on_interrupt()
        room.heard_noise("buyer")

    buyer.script.append(("My client is asking", cough))
    buyer.when("Do you accept", "yes")
    assert (await finish(room)).status == "ACCEPTED"


async def test_a_no_ends_without_a_deal():
    buyer, seller = Phone("buyer"), Phone("seller")
    buyer.when("Do you accept", "yes")
    seller.when("Do you accept", "no thanks")
    settled = []

    async def settle():
        settled.append(True)
        return ""

    table = await finish(build(buyer, seller, settle=settle))
    assert table.status == "NO_DEAL" and settled == [True]
    assert "nobody was charged" in buyer.lines[-1]


async def test_a_refusal_at_the_final_question_is_not_a_yes():
    buyer = Phone("buyer")
    buyer.when("Do you accept", "I can't accept that")
    room = build(buyer, simulated=["seller"])
    assert (await finish(room)).status != "ACCEPTED"


async def test_an_early_yes_does_not_count():
    buyer = Phone("buyer", 0.02)
    room = build(buyer, simulated=["seller"])

    def eager(event):
        if event["kind"] == "line" and room.table.status == "PROPOSED":
            asyncio.get_running_loop().create_task(room.hear("buyer", "yes"))

    room.on_change = eager
    assert (await finish(room)).status == "CANCELLED"
    assert any("Do you accept" in line for line in buyer.lines)


@pytest.mark.parametrize("unclear", ["is that the right price?", "should I take it?", "not sure"])
async def test_an_unclear_answer_is_asked_again(unclear):
    buyer = Phone("buyer")
    buyer.when("Do you accept", unclear)
    buyer.when("yes or a no", "yes")
    table = await finish(build(buyer, simulated=["seller"]))
    assert table.status == "ACCEPTED"
    assert any("Is that a yes or a no" in line for line in buyer.lines)


async def test_a_yes_that_comes_too_fast_gets_a_reply():
    buyer = Phone("buyer")
    room = build(buyer, simulated=["seller"])

    def rush(event):
        if event["kind"] == "proposed":
            asyncio.get_running_loop().create_task(room.hear("buyer", "yes"))

    room.on_change = rush
    buyer.when("Just checking, do you accept", "yes")
    assert (await finish(room)).status == "ACCEPTED"


async def test_silence_at_the_end_is_not_a_yes():
    assert (await finish(build(Phone("buyer"), simulated=["seller"]))).status == "CANCELLED"


async def test_hands_off_on_both_sides_needs_no_phone():
    table = await finish(build(hands_off=["buyer", "seller"]))
    assert table.status == "ACCEPTED"
    assert {a.method for a in table.approvals.values()} == {"standing"}


async def test_dropped_caller_can_return():
    buyer, seller = Phone("buyer"), Phone("seller")
    seller.when("Do you accept", "yes")
    room = build(buyer, seller)
    again = Phone("buyer")
    again.room = room
    again.when("Do you accept", "yes")

    async def drop():
        room.leave(buyer.leg)
        asyncio.get_running_loop().call_later(0.05, room.join, again.leg)

    buyer.script.append(("My client is asking", drop))
    assert (await finish(room)).status == "ACCEPTED"
    assert any("lost the other line" in line for line in seller.lines)


async def test_words_from_a_replaced_phone_are_ignored():
    config = Settings(database_path=":memory:", llm_base_url="", stripe_secret_key="")
    deals = Deals(config, timing=FAST)
    deal = deals.create_practice()
    buyer = deal.table.mandates["seller"].model_copy(
        update={"role": "buyer", "limit_minor": 23_000, "auto_close": False}
    )
    await deals.seat(deal, buyer)
    sent = {"old": [], "new": []}
    calls = {}
    for name, messages in sent.items():

        async def send(message, messages=messages):
            messages.append(message)

        calls[name] = Call(deals, send)
        setup = {"type": "setup", "customParameters": {"ticket": deal.people["buyer"].token}}
        await calls[name].on_message(setup)
        await asyncio.sleep(0.005)
    heard = []

    async def hear(role, text, said_at):
        heard.append(text)

    deal.room.hear = hear
    for name, words in (("old", "walk away"), ("new", "hold firm")):
        await calls[name].on_message({"type": "prompt", "voicePrompt": words, "last": True})
    await asyncio.sleep(0.01)
    assert heard == ["hold firm"]
    assert sent["old"][-1] == {"type": "end"}
    for call in calls.values():
        await call.closed()
    await deals.close()


async def test_dropped_caller_who_stays_away_cancels():
    buyer, seller = Phone("buyer"), Phone("seller")
    room = build(buyer, seller)

    async def drop():
        room.leave(buyer.leg)

    buyer.script.append(("My client is asking", drop))
    assert (await finish(room)).status == "CANCELLED"


@pytest.mark.parametrize("reports", [True, False])
async def test_works_with_or_without_playback_reports(reports):
    buyer = Phone("buyer", reports=reports)
    buyer.when("Do you accept", "yes")
    assert (await finish(build(buyer, simulated=["seller"]))).status == "ACCEPTED"


async def drop_and_return(comes_back):
    buyer, seller = Phone("buyer"), Phone("seller")
    seller.when("Do you accept", "yes")
    room = build(buyer, seller)
    again = Phone("buyer")
    again.room = room
    again.when("Do you accept", "yes")

    async def drop():
        room.leave(buyer.leg)
        if comes_back:
            asyncio.get_running_loop().call_later(0.05, room.join, again.leg)

    buyer.script.append(("Do you accept", drop))
    return await finish(room), seller


async def test_caller_who_drops_at_the_final_question_can_return():
    table, seller = await drop_and_return(comes_back=True)
    assert table.status == "ACCEPTED"
    assert any("offer stays open" in line for line in seller.lines)


async def test_caller_who_drops_at_the_final_question_and_stays_away():
    table, _ = await drop_and_return(comes_back=False)
    assert table.status == "CANCELLED"


async def test_a_yes_said_before_the_question_cannot_raise_a_limit():
    buyer = Phone("buyer")
    room = build(buyer, simulated=["seller"])

    async def rush():
        now = asyncio.get_running_loop().time()
        await asyncio.gather(
            room.hear("buyer", "go up to two forty", now), room.hear("buyer", "yes", now)
        )

    buyer.script.append(("My client is asking", rush))
    buyer.when("Do you accept", "yes")
    assert (await finish(room)).mandates["buyer"].limit_minor == 23_000


async def test_call_quality_is_measured():
    buyer, seller = Phone("buyer"), Phone("seller", 0.03)
    for phone in (buyer, seller):
        phone.when("Do you accept", "yes")
    room = build(buyer, seller)
    await finish(room)
    numbers = room.quality.summary()
    assert 0.01 < numbers["phones_apart_seconds"] < 0.2
    assert 0 < numbers["silence_seconds"] < 0.2


async def test_difficult_callers_never_break_a_promise():
    result = await many(120, seed=5_000)
    assert result["broken_promises"] == {}
    assert result["endings"]["ACCEPTED"] > 5


async def test_a_crash_mid_haggle_ends_without_a_deal():
    buyer, seller = Phone("buyer"), Phone("seller")
    room = build(buyer, seller)

    async def broken(*_, **__):
        raise RuntimeError("boom")

    room.speaker.say = broken
    table = await finish(room)
    assert table.status == "CANCELLED"
    for phone in (buyer, seller):
        assert "Nothing was agreed" in phone.lines[-1] and phone.log[-1][0] == "end"


async def test_an_unclear_answer_to_the_terms_is_asked_again():
    buyer, seller = Phone("buyer"), Phone("seller")
    room = build(buyer, seller)
    # The room ignores an answer that comes sooner than a person could give one.
    buyer.seconds = seller.seconds = 0.02
    buyer.when("Do you accept", "hmm, what a day")
    buyer.when("yes or a no", "yes")
    seller.when("Do you accept", "yes")
    table = await finish(room)
    assert table.status == "ACCEPTED" and any("yes or a no" in line for line in buyer.lines)


async def test_a_broken_line_does_not_stop_the_other_person():
    async def dead(_):
        raise ConnectionError

    seller = Phone("seller")
    room = build(seller, hands_off=("buyer",))
    room.join(Leg("buyer", dead, FAST))
    seller.when("Do you accept", "yes")
    table = await finish(room)
    assert table.status == "ACCEPTED" and not room.legs["buyer"].open


async def test_one_agent_can_ask_the_other_a_question():
    """Between two agents, the other side's agent answers from what it knows or asks its own person."""
    buyer, seller = Phone("buyer"), Phone("seller")
    buyer.when("My client is asking", "ask them if it has any stains")
    room = build(buyer, seller)
    await finish(room)
    assert any("would like to know if it has any stains" in line for line in seller.lines)
    asked = next(i for i, line in enumerate(room.lines) if "would like to know" in line["text"])
    assert room.lines[asked]["role"] == "buyer"
    assert "stains" in room.lines[asked + 1]["text"] and room.lines[asked + 1]["role"] == "seller"


async def test_a_person_is_asked_in_private_when_their_agent_does_not_know():
    buyer, seller = Phone("buyer"), Phone("seller")
    buyer.when("My client is asking", "ask them if they have a dog")
    seller.when("What should I tell them", "no, never had one")
    room = build(buyer, seller)
    await finish(room)
    assert not any("What should I tell them" in line for line in buyer.lines)
    assert "They want to know if you have a dog. What should I tell them?" in seller.lines
    assert any("Never had one" in line for line in buyer.lines)


async def test_whispering_before_the_first_offer_is_fine():
    buyer, seller = Phone("buyer"), Phone("seller")
    buyer.when("Here we go", "hold firm", "go a bit lower")
    for phone in (buyer, seller):
        phone.when("Do you accept", "yes")
    room = build(buyer, seller)
    assert (await finish(room)).status == "ACCEPTED"
