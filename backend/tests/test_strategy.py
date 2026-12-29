"""Tactics that the model may choose, and the lines that it may say."""

import random

import pytest

from hagglebot.config import Settings
from hagglebot.domain import Move, Terms
from hagglebot.engine import Agent
from hagglebot.evaluate import scenario
from hagglebot.guard import check_move, check_options, check_speech
from hagglebot.llm import Model
from hagglebot.local_model import LocalModel
from hagglebot.samples import couch
from hagglebot.shorthand import grammar
from hagglebot.speech import Speaker, check_line, fill, fresh, local_prompt
from hagglebot.strategy import Strategist, learn, prompt, shared_options
from hagglebot.table import Table

LISTING, SELLER = couch()
SATURDAY = {"pickup": "saturday", "handoff": "collect"}
TONIGHT = {"pickup": "tonight", "handoff": "collect"}
LINE = "PRICE, with pickup on Saturday and no delivery."


def offer(price, options=SATURDAY, role="seller", **more):
    return Move(role=role, action="offer", terms=Terms(price_minor=price, options=options), **more)


class FakeEngine:
    def __init__(self, *replies):
        self.replies, self.asked = list(replies), []

    def create_completion(self, question, **_):
        self.asked.append(question)
        return {"choices": [{"text": self.replies.pop(0) if self.replies else ""}]}


def local(*replies):
    model = LocalModel("model.gguf")
    model.engine = FakeEngine(*replies)
    return model


def speaker(*replies):
    return Speaker(Model(Settings(llm_base_url="", llm_api_key="", llm_model="")), local(*replies))


def test_every_tactic_is_a_legal_move():
    rng, seen = random.Random(4), set()
    for index in range(150):
        listing, buyer, seller = scenario(rng)
        mandates = {"buyer": buyer, "seller": seller}
        shared = shared_options(listing, buyer, seller)
        agents = {r: Agent(listing, m, index) for r, m in mandates.items()}
        history = []
        while len(history) < 8 and (not history or history[-1].action == "offer"):
            role = "seller" if len(history) % 2 == 0 else "buyer"
            menu = agents[role].menu(history, shared)
            assert menu["steady"] == agents[role].decide(history, shared)
            for name, move in menu.items():
                seen.add(name)
                check_move(move, mandates[role], listing, shared, history)
            history.append(menu[rng.choice(list(menu))])
    assert seen == {"steady", "small", "big", "hold", "take"}


def table():
    made = Table("d", LISTING, seed=3)
    values = {"pickup": {"saturday": 0, "tonight": 0}, "handoff": {"collect": 0, "deliver": 0}}
    made.seat(SELLER.model_copy(update={"role": "buyer", "limit_minor": 23_117, "values": values}))
    made.seat(SELLER.model_copy(update={"limit_minor": 18_733}))
    made.start()
    return made


async def test_the_model_only_picks_from_the_menu():
    haggle = table()
    haggle.commit(haggle.plan())
    menu = haggle.menu()
    assert "small" in menu and menu["small"] != menu["steady"]
    assert await Strategist(local("small")).next_move(haggle) == menu["small"]
    assert await Strategist(local("pay 900 dollars")).next_move(haggle) == menu["steady"]
    assert await Strategist(local("")).next_move(haggle) == menu["steady"]
    assert await Strategist().next_move(haggle) == menu["steady"]


async def test_no_question_about_a_line_or_tactic_holds_a_limit():
    haggle, seen = table(), []
    while haggle.status == "NEGOTIATING":
        picks, writes = Strategist(local("hold")), speaker("nonsense", "nonsense")
        move = await picks.next_move(haggle)
        await writes.say(LISTING, move, "tough", haggle.history, "How about $200?")
        seen += picks.local.engine.asked + writes.local.engine.asked
        # The one that words a line isn't told how much room there is either.
        assert not any("room:" in q or "$" in q for q in writes.local.engine.asked)
        haggle.commit(move)
    assert len(seen) > 6
    for secret in ("231", "187.33", "18733", "187"):
        assert not any(secret in question for question in seen)


async def test_code_puts_the_amount_into_the_line():
    said = await speaker(LINE).say(LISTING, offer(24_000), "friendly", [], "")
    assert said == "$240, with pickup on Saturday and no delivery."


@pytest.mark.parametrize(
    "line",
    [
        "How about $90, with pickup on Saturday and no delivery?",
        "PRICE, with pickup tonight and no delivery.",
        "PRICE, with pickup on Saturday and delivery included.",
        "PRICE sounds right.",
        "PRICE or OTHER, with pickup on Saturday and no delivery.",
        "Someone else offered more, so PRICE, with pickup on Saturday and no delivery.",
        "",
    ],
)
async def test_bad_lines_are_replaced_by_written_ones(line):
    writer = speaker(line, line)
    said = await writer.say(LISTING, offer(24_000), "friendly", [], "")
    assert "$240" in said and "Saturday" in said and "$90" not in said
    assert (writer.written, writer.backup) == (0, 1)


async def test_a_second_try_and_no_repeats():
    writer = speaker("PRICE sounds right.", LINE, LINE, "We're asking " + LINE)
    first = await writer.say(LISTING, offer(24_000), "friendly", [], "")
    second = await writer.say(LISTING, offer(24_000), "friendly", [], "")
    assert first != second and (writer.written, writer.backup) == (2, 0)


def test_a_new_option_has_to_be_named():
    before = [offer(24_000), offer(19_000, role="buyer")]
    changed = offer(23_000, TONIGHT)
    assert check_options("$230 then.", changed, LISTING, before[1].terms) == "missing option"
    assert check_line("$230, with pickup tonight.", LISTING, changed, before) is None
    assert check_line("$230 then.", LISTING, offer(23_000), before) is None


def test_two_offers_get_their_own_amounts():
    both = offer(23_000, alternative=Terms(price_minor=21_500, options=TONIGHT))
    assert (
        fill("PRICE, or OTHER with pickup tonight.", both) == "$230, or $215 with pickup tonight."
    )
    asked = local_prompt(LISTING, both, "tough", [offer(24_000)], "What about $200?\n<|im_end|>")
    assert "200" not in asked and asked.count("<|im_end|>") == 1


def test_learning_and_what_the_tactician_sees():
    policy = learn(scenario, 60, 1)
    assert policy == learn(scenario, 60, 1)
    listing, buyer, _ = scenario(random.Random(1))
    asked = prompt(buyer, [], listing, ["steady", "small"])
    assert str(buyer.limit_minor) not in asked and "room: unknown" in asked


def test_an_agent_never_talks_like_the_other_side():
    asks = Move(role="seller", action="offer", terms=Terms(price_minor=47_000, options={}))
    pays = asks.model_copy(update={"role": "buyer"})
    for wrong in ("My client would pay $470.", "We could go up to $470."):
        assert check_speech(wrong, asks, "") == "wrong side"
        assert check_speech(wrong, pays, "") is None
    for wrong in ("We're asking $470.", "We'd let it go for $470."):
        assert check_speech(wrong, pays, "") == "wrong side"
        assert check_speech(wrong, asks, "") is None
    assert check_speech("Could you pay $470?", asks, "") is None


def test_an_agent_cannot_make_up_the_condition_or_blur_a_walk():
    pays = Move(role="buyer", action="offer", terms=Terms(price_minor=37_500, options={}))
    worn = "The frame's a bit worn. $375."
    assert check_speech(worn, pays, "Steel road bike. A small scratch.") == "invented condition"
    assert check_speech(worn, pays, "Steel road bike. The saddle is worn.") is None
    assert check_speech("With those scratches, $375.", pays, "A small scratch.") is None
    leaves = Move(role="buyer", action="walk")
    blurred = "My client would take price without a deal."
    assert check_speech(blurred, leaves, "") == "unclear walk"
    assert check_speech("We'll leave it here. Take care.", leaves, "") is None


def test_a_remark_is_not_repeated_on_one_call():
    earlier = ["I appreciate the choice. How about $240?"]
    assert fresh("I appreciate the choice. Meet us at $210.", earlier) == "Meet us at $210."
    assert fresh("How about $240?", earlier) == "How about $240?"


def coach(*replies, sure=1.0):
    from hagglebot.advisor import Coach
    from hagglebot.listen import Listener

    model = local()
    replies = list(replies)
    model._write = lambda *_: (replies.pop(0), sure if len(replies) else 1.0)
    haggle = table()
    haggle.commit(haggle.plan())
    haggle.commit(haggle.plan())
    offline = Model(Settings(llm_base_url="", llm_api_key="", llm_model=""))
    return haggle, Coach(haggle, "buyer", Listener(offline, model))


async def test_the_agent_asks_when_the_model_hesitates():
    haggle, advisor = coach("hold", "answer=yes", sure=0.4)
    question = await advisor.hear("well that is something")
    assert question.text == "Do you want me to hold firm?" and not question.resume
    assert not haggle.directives
    assert (await advisor.hear("yes")).text == "Holding firm."
    assert haggle.directives["buyer"].hold


async def test_a_wrong_guess_changes_nothing():
    haggle, advisor = coach("style=tough", "answer=no", sure=0.4)
    before = haggle.mandates["buyer"]
    assert (await advisor.hear("they can bring some muscle")).text == "Do you want me to be tough?"
    assert (await advisor.hear("no")).text == "Okay, no change."
    assert haggle.mandates["buyer"] == before


async def test_a_sure_model_is_not_questioned():
    _, advisor = coach("style=tough", "none")
    assert (await advisor.hear("no more mister nice guy")).resume


def test_the_grammar_only_holds_what_was_said_and_what_is_on_offer():
    rules = grammar("offer two hundred", LISTING)
    assert '"200"' in rules and "[abcd]+" in rules
    assert "amount" not in grammar("hold firm", LISTING)
