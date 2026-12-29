import json

import httpx
import pytest

from hagglebot.advisor import Briefing, Coach
from hagglebot.config import Settings
from hagglebot.domain import Move, Terms
from hagglebot.engine import Directive
from hagglebot.guard import check_speech
from hagglebot.listen import Listener, by_rule
from hagglebot.llm import Model
from hagglebot.samples import SAMPLES, couch
from hagglebot.speech import Speaker, public_text, template
from hagglebot.table import Table

LISTING, SELLER = couch()
SATURDAY = {"pickup": "saturday", "handoff": "collect"}
TONIGHT = {"pickup": "tonight", "handoff": "collect"}


def offline():
    return Model(Settings(llm_base_url="", llm_api_key="", llm_model=""))


def fake_model(*replies, seen=None):
    """A model that answers with the given strings in order."""
    queue = list(replies)

    def handler(request):
        if seen is not None:
            seen.append(request.content.decode())
        return httpx.Response(200, json={"choices": [{"message": {"content": queue.pop(0)}}]})

    settings = Settings(llm_base_url="https://model.test/v1", llm_api_key="k", llm_model="m")
    return Model(settings, httpx.MockTransport(handler))


def offer(price, options=SATURDAY, alternative=None, role="buyer", remark=""):
    return Move(
        role=role,
        action="offer",
        terms=Terms(price_minor=price, options=options),
        alternative=alternative,
        remark=remark,
    )


# What agents may say


@pytest.mark.parametrize(
    "line, problem",
    [
        ("How about $190 on Saturday?", None),
        ("How about $190 and I'll throw in $20?", "wrong amount"),
        ("My client would love it on Saturday.", "missing amount"),
        ("$190, and we have another buyer waiting.", "invented claim"),
        ("$190, my client also has two other offers.", "invented claim"),
        ("$190 is the most we can do.", "private language"),
        ("$190, that's my client's whole budget.", "private language"),
        ("$190, and it's 9 years old anyway.", "unsupported number"),
        ("$190, though we could stretch to two hundred.", "spelled number"),
    ],
)
def test_speech_guard(line, problem):
    assert check_speech(line, offer(19_000), public_text(LISTING, offer(19_000))) == problem


def test_templates_always_pass_the_guard():
    for make in SAMPLES.values():
        listing, _ = make()
        first = {i.id: i.options[0].id for i in listing.issues}
        second = {i.id: i.options[-1].id for i in listing.issues}
        for style in ("friendly", "tough", "charming"):
            for seed in range(12):
                history = []
                for role in ("seller", "buyer", "seller", "buyer"):
                    move = Move(
                        role=role,
                        action="offer",
                        terms=Terms(price_minor=19_050 + len(history), options=first),
                        alternative=Terms(price_minor=18_000, options=second) if history else None,
                    )
                    line = template(listing, move, style, history, seed)
                    assert check_speech(line, move, public_text(listing, move)) is None, line
                    history.append(move)


async def test_unsafe_model_lines_are_replaced():
    model = fake_model(
        "I'd go to $230 but there's another buyer.",
        "How does $190 sound, on Saturday, if we haul it?",
    )
    speaker = Speaker(model)
    first = await speaker.say(LISTING, offer(19_000), "friendly", [], "")
    second = await speaker.say(LISTING, offer(19_000), "friendly", [], "")
    assert "$190" in first and "another buyer" not in first
    assert second == "How does $190 sound, on Saturday, if we haul it?"
    assert speaker.rejected == 1


async def test_the_speaking_model_never_receives_a_limit():
    seen = []
    table = Table("d", LISTING, seed=3)
    buyer = SELLER.model_copy(
        update={
            "role": "buyer",
            "limit_minor": 23_117,
            "values": {"pickup": {"saturday": 0, "tonight": 0}, "handoff": {"collect": 0}},
        }
    )
    table.seat(buyer)
    table.seat(SELLER.model_copy(update={"limit_minor": 18_733}))
    table.start()
    speaker = Speaker(fake_model(*["no amounts here"] * 8, seen=seen))
    while table.status == "NEGOTIATING":
        move = table.plan()
        await speaker.say(LISTING, move, "friendly", table.history, "")
        table.commit(move)
    assert len(seen) >= 4
    for secret in ("231", "187.33", "18733", "limit_minor", "values"):
        assert not any(secret in body for body in seen)


async def test_remark_with_private_words_is_dropped():
    move = offer(19_000, remark="Their budget is tight")
    line = await Speaker(offline()).say(LISTING, move, "friendly", [], "")
    assert "budget" not in line and "$190" in line


# What people say


@pytest.mark.parametrize(
    "text, expected",
    [
        ("take it", {"accept": True}),
        ("don't take it", {"accept": False}),
        ("I can't accept that", {"accept": False}),
        ("I won't take that", {"accept": False}),
        ("I'd never accept that", {"accept": False}),
        ("don\u2019t take it", {"accept": False}),
        ("I can't go any higher", {"hold": True, "nudge": None}),
        ("don't offer more", {"hold": True, "nudge": None}),
        ("offer two hundred", {"counter_minor": 20_000}),
        ("you can go up to two forty", {"limit_minor": 24_000}),
        ("hold firm", {"hold": True, "style": None}),
        ("stay at 200", {"hold": True, "counter_minor": None}),
        ("forget it, walk away", {"walk": True}),
        ("be tougher", {"style": "tough"}),
        ("tell them I have a truck", {"remark": "My client has a truck"}),
        ("tell them my limit is 230", {"remark": ""}),
    ],
)
def test_whisper_rules(text, expected):
    heard = by_rule(text, LISTING, "buyer")
    assert {k: getattr(heard, k) for k in expected} == expected


@pytest.mark.parametrize(
    "text, acceptable, preferred",
    [
        ("tonight", {"tonight"}, set()),
        ("only Saturday", {"saturday"}, set()),
        ("Saturday, I can't do tonight", {"saturday"}, set()),
        ("either is fine", {"saturday", "tonight"}, set()),
        ("either works but I'd prefer tonight", {"tonight"}, {"tonight"}),
    ],
)
def test_option_answers(text, acceptable, preferred):
    wishes = [w for w in by_rule(text, LISTING, "buyer", "pickup").wishes if w.issue == "pickup"]
    assert {w.option for w in wishes if w.acceptable} == acceptable
    assert {w.option for w in wishes if w.preferred} == preferred


@pytest.mark.parametrize(
    "text",
    [
        "don't tell them I'm in a hurry",
        "Please do not let them know I'm moving on Friday",
        "never tell the seller I love it",
        "you can't tell him that I already sold my old one",
    ],
)
async def test_a_secret_is_not_passed_on(text):
    assert by_rule(text, LISTING, "buyer").remark == ""
    model = fake_model(json.dumps({"remark": "My client is in a hurry"}))
    assert (await Listener(model).hear(text, LISTING, "buyer")).remark == ""


def test_a_refusal_in_another_clause_does_not_block_a_remark():
    heard = by_rule("I can't do Saturday, but tell them I have a truck", LISTING, "buyer")
    assert heard.remark == "My client has a truck"


async def test_model_cannot_invent_an_amount():
    model = fake_model(json.dumps({"limit_minor": 99_900, "counter_minor": 21_000}))
    heard = await Listener(model).hear("offer 210", LISTING, "buyer")
    assert heard.counter_minor == 21_000 and heard.limit_minor is None


@pytest.mark.parametrize(
    "role, text, limit, counter",
    [
        ("buyer", "don't go over 230", 23_000, None),
        ("buyer", "never pay more than two thirty", 23_000, None),
        ("buyer", "don't offer more than 230", 23_000, None),
        ("seller", "don't go below 200", 20_000, None),
        ("seller", "I won't take less than 200", 20_000, None),
        ("buyer", "don't offer 200", None, None),
        ("buyer", "I can't do 240", None, None),
        ("buyer", "don't offer 200, offer 190", None, 19_000),
        ("buyer", "offer 210", None, 21_000),
    ],
)
def test_a_refused_amount_is_never_the_next_offer(role, text, limit, counter):
    heard = by_rule(text, LISTING, role)
    assert (heard.limit_minor, heard.counter_minor) == (limit, counter)


async def test_broken_model_replies_fall_back_to_rules():
    for reply in ("not json", json.dumps({"wishes": "??"}), ""):
        heard = await Listener(fake_model(reply)).hear("offer 210", LISTING, "buyer")
        assert heard.counter_minor == 21_000


@pytest.mark.parametrize(
    "text, answer",
    [
        ("yes, no problem", "yes"),
        ("sure, why not", "yes"),
        ("yeah, is that with delivery?", "yes"),
        ("no, is that the best you can do?", "no"),
        ("no thanks", "no"),
        ("I don't want it", "no"),
        ("is that the right price?", None),
        ("what was the deal again", None),
        ("is that okay with the seller?", None),
        ("should I take it?", None),
        ("I'm not sure", None),
        ("I don't know", None),
        ("hold on a second", None),
    ],
)
def test_only_a_clear_answer_counts(text, answer):
    heard = by_rule(text, LISTING, "buyer", "confirm")
    assert heard.answer == answer and not heard.accept


def test_asking_the_agent_to_take_it_still_works():
    assert by_rule("can you take it?", LISTING, "buyer").accept


async def brief(*lines, role="buyer", quick=False):
    briefing = Briefing(LISTING, role, Listener(offline()), quick)
    replies = [await briefing.hear(line) for line in lines]
    return briefing, replies


async def test_full_brief():
    briefing, replies = await brief(
        "two thirty",
        "either, but tonight would be better",
        "I can haul it myself",
        "charming, and just close it for me",
        "yes",
    )
    mandate = briefing.mandate()
    assert mandate.limit_minor == 23_000 and mandate.style == "charming" and mandate.auto_close
    assert mandate.values["pickup"] == {"saturday": 0, "tonight": 1_500}
    assert mandate.values["handoff"] == {"collect": 0}
    assert "without asking you again" in replies[3]


async def test_brief_corrections_are_read_back():
    briefing, replies = await brief("230", "friendly", "no", "make it 215", "yes", quick=True)
    assert "What should I change?" in replies[2]
    assert "$215" in replies[3]
    assert briefing.mandate().limit_minor == 21_500


async def test_brief_questions_wrong_amounts():
    _, replies = await brief("300", role="seller")
    assert "more than your asking price" in replies[0]
    _, replies = await brief("23000 dollars")
    assert "seems off" in replies[0]


# Coaching


def running_table(limit=23_000):
    table = Table("d", LISTING, seed=3)
    values = {"pickup": {"saturday": 0}, "handoff": {"collect": 0, "deliver": 0}}
    table.seat(SELLER.model_copy(update={"role": "buyer", "limit_minor": limit, "values": values}))
    table.seat(SELLER)
    table.start()
    table.commit(table.plan())
    return table


async def test_raising_a_limit_needs_a_yes():
    table = running_table()
    coach = Coach(table, "buyer", Listener(offline()))
    reply = await coach.hear("you can go up to two forty")
    assert not reply.resume and table.mandates["buyer"].limit_minor == 23_000
    assert (await coach.hear("yes")).resume
    assert table.mandates["buyer"].limit_minor == 24_000


async def test_lowering_a_limit_is_immediate():
    table = running_table()
    assert (await Coach(table, "buyer", Listener(offline())).hear("my max is 220")).resume
    assert table.mandates["buyer"].limit_minor == 22_000


async def test_a_spoken_ceiling_is_not_offered_to_the_seller():
    table = running_table(limit=24_000)
    await Coach(table, "buyer", Listener(offline())).hear("don't go over 230")
    assert table.mandates["buyer"].limit_minor == 23_000
    assert table.plan().terms.price_minor < 23_000


async def test_limit_cannot_pass_the_card_hold():
    table = running_table()
    reply = await Coach(table, "buyer", Listener(offline()), 23_000).hear("go up to 240")
    assert "card hold" in reply.text and table.mandates["buyer"].limit_minor == 23_000


@pytest.mark.parametrize(
    "said", ["tell them I'm at my limit", "tell them another buyer is coming tomorrow"]
)
async def test_a_remark_the_guard_blocks_never_reaches_the_other_side(said):
    table = running_table()
    reply = await Coach(table, "buyer", Listener(offline())).hear(said)
    assert "can't pass that on" in reply.text
    table.commit(table.plan())
    assert table.history[-1].remark == ""
    assert "their limit" not in str(table.view("seller")) + str(table.view("public"))


async def test_a_safe_remark_is_passed_on():
    table = running_table()
    reply = await Coach(table, "buyer", Listener(offline())).hear("tell them I have a truck")
    assert "pass that on" in reply.text
    table.commit(table.plan())
    assert table.history[-1].remark == "My client has a truck"


async def test_new_option_reaches_the_table():
    table = running_table()
    reply = await Coach(table, "buyer", Listener(offline())).hear("I could get it tonight")
    assert "pickup tonight" in reply.text
    assert table.plan().terms.options["pickup"] == "tonight"


async def test_take_it_above_the_limit_asks_first():
    table = running_table(limit=20_000)
    coach = Coach(table, "buyer", Listener(offline()))
    reply = await coach.hear("just take it")
    assert "$250" in reply.text and not reply.resume
    assert "no change" in (await coach.hear("no")).text
    assert table.plan().action == "offer"
    await coach.hear("just take it")
    await coach.hear("yes")
    assert table.plan().action == "accept"


async def test_a_pickup_time_is_not_an_offer():
    table = running_table()
    await Coach(table, "buyer", Listener(offline())).hear("tell them I can come at 7:30")
    move = table.plan()
    assert move.remark == "My client can come at 7:30"
    assert move.terms.price_minor > 10_000


async def test_cannot_go_back_on_a_live_offer():
    table = running_table()
    table.instruct("buyer", Directive(price_minor=20_000))
    table.commit(table.plan())
    reply = await Coach(table, "buyer", Listener(offline())).hear("actually my max is 150")
    assert "can't take back" in reply.text
    assert table.mandates["buyer"].limit_minor == 23_000


@pytest.mark.parametrize(
    ("said", "nudge"),
    [
        ("go a bit lower", "lower"),
        ("try a little less", "lower"),
        ("that's too much", "lower"),
        ("go higher", "higher"),
        ("sweeten the deal", "higher"),
        ("meet them in the middle", "middle"),
        ("don't go any higher", None),
        ("go up to two forty", None),
    ],
)
def test_vague_instructions_are_understood_without_a_model(said, nudge):
    listing, _ = couch()
    assert by_rule(said, listing, "buyer").nudge == nudge
