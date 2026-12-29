"""A person without an agent haggles with the other side's agent directly."""

from dataclasses import replace

import pytest
from test_room import FAST, Phone, finish, model

from hagglebot.answers import as_answer, look_up, private
from hagglebot.domain import Role, speaks_for_self
from hagglebot.listen import Listener
from hagglebot.replay import turning_points
from hagglebot.room import Room
from hagglebot.samples import couch
from hagglebot.speech import Speaker
from hagglebot.table import Table, TableError
from hagglebot.talk import Talker

SLOW = replace(FAST, silence_seconds=0.15, answer_seconds=0.3)


def seated(direct: Role = "buyer", say=(), keep=()) -> Table:
    listing, seller = couch()
    changes = {"say": list(say), "keep": list(keep), "auto_close": False}
    if direct == "seller":
        changes |= {"role": "buyer", "limit_minor": 23_000}
    table = Table("d", listing, seed=11)
    table.seat(seller.model_copy(update=changes))
    table.seat(speaks_for_self(listing, direct))
    return table


def talker(table: Table) -> Talker:
    table.start()
    table.commit(table.plan())
    return Talker(table, table.direct, Listener(model()))


def call(table: Table, *says: str, simulated=True, owner=None):
    """The person says each line in turn, whenever the agent has stopped talking."""
    agent = "seller" if table.direct == "buyer" else "buyer"
    room = Room(
        table,
        Listener(model()),
        Speaker(model()),
        simulated={agent} if simulated else set(),
        timing=SLOW,
    )
    person, words = Phone(table.direct), iter(says)
    play = person.play

    async def react(text):
        await play(text)
        if "Do you accept" in text:
            await room.hear(person.role, "yes")
        elif "Let me ask my client" not in text and (word := next(words, "")):
            await room.hear(person.role, word)

    person.play = react
    phones = [person]
    if not simulated:
        phones.append(Phone(agent))
        for trigger, reply in (owner or {}).items():
            phones[1].when(trigger, reply)
    for phone in phones:
        phone.room = room
        room.join(phone.leg)
    return room, *phones


async def test_a_spoken_price_becomes_an_offer():
    turn = await talker(seated()).hear("how about one ninety")
    assert turn.move.action == "offer" and turn.move.terms.price_minor == 19_000


async def test_speech_to_text_mistakes_in_a_price_are_understood():
    turn = await talker(seated()).hear("2-10 and I'll pick it up tonight")
    assert turn.move.terms.price_minor == 21_000
    assert turn.move.terms.options["pickup"] == "tonight"


async def test_nobody_pays_more_than_was_asked():
    talk = talker(seated())
    asked = talk.ours.terms.price_minor
    turn = await talk.hear(f"I'll pay {asked // 100 + 20}")
    assert turn.move.action == "accept" and turn.move.terms.price_minor == asked


@pytest.mark.parametrize("text, amount", [("five bucks", "$5"), ("nine hundred dollars", "$900")])
async def test_an_odd_amount_is_checked_first(text, amount):
    talk = talker(seated())
    turn = await talk.hear(text)
    assert turn.move is None and "Is that right?" in turn.say and amount in turn.say
    assert (await talk.hear("no")).move is None and talk.pending is None


async def test_leaving_is_confirmed():
    talk = talker(seated())
    assert "stop here" in (await talk.hear("forget it")).say
    assert (await talk.hear("yes")).move.action == "walk"


async def test_prying_and_plain_questions():
    talk = talker(seated())
    assert "between me and my client" in (await talk.hear("what's the lowest you'd go?")).say
    assert "AI agent" in (await talk.hear("are you a robot?")).say
    assert (await talk.hear("does it have a warranty?")).question
    assert "We're at" in (await talk.hear("sorry, what was that?")).say


async def test_a_seller_cannot_ask_more_than_their_own_listing():
    talk = talker_for_seller()
    turn = await talk.hear("I want three hundred")
    assert turn.move is None and "$250" in turn.say


def talker_for_seller() -> Talker:
    table = seated("seller")
    table.start()
    return Talker(table, "seller", Listener(model()))


async def test_a_plain_deal_with_two_packages_is_asked_about_only_once():
    talk = talker(seated())
    best = talk.ours.terms
    talk.table.commit((await talk.hear("one ninety")).move)
    talk.table.commit(talk.table.plan())
    if talk.ours.alternative:
        assert "Which one" in (await talk.hear("deal")).say
    turn = await talk.hear("deal")
    assert turn.move.action == "accept" and turn.move.terms == talk.ours.terms and best


# The facts an agent may give


async def test_answers_come_only_from_what_the_agent_was_told():
    listing, seller = couch()
    seller = seller.model_copy(update={"keep": ["My client is moving to Boston"]})
    assert "stains" in await look_up("does it have any stains?", listing, seller, [])
    assert await look_up("is there a warranty?", listing, seller, []) == ""
    assert private("why are they selling it?", seller)
    assert not private("does it have any stains?", seller)


def test_a_persons_reply_is_passed_on_as_theirs():
    assert as_answer("yes", "Is it leather?", "seller") == "My client says yes"
    assert "two years" in as_answer("tell them it's two years old", "How old is it?", "seller")


# Whole calls


async def test_a_direct_buyer_reaches_a_deal_and_the_seller_side_is_labelled_ai():
    table = seated()
    room, person = call(table, "would you take 170", "how about 200", "okay I'll take it", "deal")
    await finish(room)
    assert table.status == "ACCEPTED"
    assert "AI agent" in person.lines[0]
    assert any(line.get("person") for line in room.lines)


async def test_the_agent_only_says_someone_listens_when_they_do():
    room, person = call(seated(), "who's listening?")
    await finish(room)
    assert not any("can hear us" in line for line in person.lines)
    room, person, _ = call(seated(), "who's listening?", simulated=False)
    await finish(room)
    assert "hear us both" in person.lines[0]
    assert any("the seller can hear us" in line for line in person.lines)


async def test_a_direct_seller_starts_from_the_listing_price():
    table = seated("seller")
    room, _ = call(table, "no way, that's too low", "230", "okay deal", "deal")
    await finish(room)
    assert table.history[0].role == "seller" and table.history[0].terms.price_minor == 25_000


async def test_a_question_nobody_can_answer_goes_to_the_owner():
    table = seated()
    room, person, owner = call(
        table,
        "was it ever in a house with a dog?",
        simulated=False,
        owner={"They want to know": "no, never"},
    )
    await finish(room)
    assert any("They want to know" in line for line in owner.lines)
    assert not any("They want to know" in line for line in person.lines)
    assert room.learned["seller"]


async def test_a_secret_question_is_not_passed_on_or_answered():
    table = seated(keep=["My client is moving to Boston on Sunday"])
    room, person, _ = call(table, "why are they selling it?", simulated=False)
    await finish(room)
    assert any("keep that private" in line for line in person.lines)
    assert not any("Boston" in line for line in person.lines)


async def test_an_early_yes_from_a_listening_owner_is_not_approval():
    """The owner hears the conversation late, so a yes can come before the final terms do."""
    table = seated()
    room, *_ = call(table, "250", simulated=False, owner={"250": "yes"})
    await finish(room)
    assert table.status != "ACCEPTED"


async def test_someone_who_says_nothing_is_let_go():
    table = seated()
    room, _ = call(table)
    await finish(room)
    assert table.status == "CANCELLED"


async def test_a_whisper_can_put_a_question_to_a_person():
    table = seated()
    room, person, _ = call(
        table,
        "hmm",
        "I can come tonight",
        simulated=False,
        owner={"My client is asking": "ask them if they have a van"},
    )
    await finish(room)
    assert any("would like to know if they have a van" in x for x in person.lines)


def test_two_people_without_agents_do_not_need_us():
    table = seated()
    listing, _ = couch()
    with pytest.raises(TableError):
        table.seat(speaks_for_self(listing, "seller"))


async def test_the_replay_never_shows_a_limit_the_person_did_not_set():
    table = seated()
    room, _ = call(table, "200", "okay I'll take it", "deal")
    await finish(room)
    for viewer in ("buyer", "seller", "public"):
        assert "$1,000,000" not in " ".join(p["text"] for p in turning_points(table, viewer))
