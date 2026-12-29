"""What a person tells their agent to argue with, and what they tell it to keep quiet."""

import pytest
from test_room import model

from hagglebot.advisor import Briefing
from hagglebot.answers import discreet, known, private
from hagglebot.domain import Move, Terms
from hagglebot.engine import Agent
from hagglebot.listen import Listener
from hagglebot.points import MOST, carried, listen, merge, next_point, problem, to_client
from hagglebot.rehearse import rehearse
from hagglebot.samples import couch
from hagglebot.speech import Speaker, local_prompt, weave
from hagglebot.table import Table

LISTING, SELLER = couch()
OPENING = Terms(price_minor=25_000, options={"pickup": "saturday", "handoff": "collect"})


@pytest.mark.parametrize(
    "point",
    [
        "I'd go up to 230",
        "my limit is 200",
        "someone else offered me 300",
        "I have another buyer coming at six",
    ],
)
def test_limits_and_invented_buyers_cannot_be_points(point):
    assert problem(point, 23_000)


def test_an_ordinary_reason_is_fine():
    assert not problem("I can pay cash tonight", 23_000)


def test_reasons_are_sorted_into_say_and_keep():
    told = listen(
        "tell them I can pay cash tonight, but don't mention that I'm moving on Sunday",
        "buyer",
        asked=False,
    )
    assert any("cash" in p for p in told.say)
    assert any("moving" in p for p in told.keep)
    assert not any("moving" in p for p in told.say)


def test_a_weakness_is_private_unless_they_say_otherwise():
    told = listen("I need it gone by Sunday", "seller", asked=True)
    assert told.keep and not told.say


def test_points_are_retold_from_the_agents_side():
    assert to_client("My client can pay cash") == "you can pay cash"


def test_only_a_few_points_are_kept():
    assert len(merge([], [f"It has feature number {w}" for w in "abcdefgh"])) <= MOST


def test_each_point_is_used_once():
    mandate = SELLER.model_copy(
        update={"say": ["It is really comfortable", "It was cleaned in May"]}
    )
    move = Move(role="seller", action="offer", terms=Terms(price_minor=25_000, options={}))
    used: set[str] = set()
    for _ in range(4):
        point = next_point(mandate, move, [], used)
        if point:
            assert point not in used
            used.add(point)
    assert used and used <= set(mandate.say)


def test_a_point_never_changes_a_number():
    """Points persuade people. Only the limits and the packages set prices."""
    plain = Agent(LISTING, SELLER, seed=4, max_turns=8)
    armed = SELLER.model_copy(update={"say": ["It is really comfortable"], "keep": ["I am moving"]})
    shared = {i.id: [o.id for o in i.options] for i in LISTING.issues}
    first, second = (
        Agent(LISTING, m, seed=4, max_turns=8).decide([], shared, None) for m in (SELLER, armed)
    )
    assert first.terms == second.terms and plain


def test_a_point_about_tonight_waits_for_an_offer_that_includes_tonight():
    table = Table("d", LISTING, seed=2)
    table.seat(SELLER)
    table.seat(
        SELLER.model_copy(
            update={"role": "buyer", "limit_minor": 23_000, "say": ["My client can come tonight"]}
        )
    )
    table.start()
    for day, wanted in (("saturday", ""), ("tonight", "My client can come tonight")):
        terms = Terms(price_minor=20_000, options={"pickup": day, "handoff": "collect"})
        assert table.argue(Move(role="buyer", action="offer", terms=terms)).remark == wanted


async def test_the_point_is_spoken_and_the_secret_is_not():
    speaker = Speaker(model())
    move = Move(
        role="seller",
        action="offer",
        terms=Terms(price_minor=25_000, options={"pickup": "saturday", "handoff": "collect"}),
        remark="It is really comfortable",
    )
    line = await speaker.say(LISTING, move, "friendly", [], "")
    assert "comfortable" in line and "$250" in line


def test_a_missing_point_goes_right_before_the_price():
    line = "Well, hello. How about $250?"
    assert weave(line, "It is clean") == "Well, hello. It is clean. How about $250?"
    assert carried("It is really comfortable", "So comfortable, and $250.") > 0.6


async def test_one_answer_gives_the_limit_the_points_and_the_secrets():
    brief = Briefing(LISTING, "buyer", Listener(model()), quick=True)
    assert "$250" in brief.question()
    back = await brief.hear("up to two thirty, tell them I can pay cash tonight")
    assert "$230, just between us" in back and "you can pay cash tonight" in back
    back = await brief.hear("don't mention that")
    assert "keep quiet that you can pay cash" in back
    assert await brief.hear("yes") == ""
    mandate = brief.mandate()
    assert mandate.limit_minor == 23_000 and not mandate.say and "cash" in mandate.keep[0]


async def test_a_refused_point_is_explained():
    brief = Briefing(LISTING, "buyer", Listener(model()), quick=True)
    back = await brief.hear("two thirty, and tell them someone else is selling me one for 100")
    assert "$230" in back and "I can't say" in back and not brief.say


async def test_the_full_brief_asks_what_to_argue_with():
    brief = Briefing(LISTING, "seller", Listener(model()))
    assert "points" in brief.steps
    await brief.hear("two hundred")
    while brief.step.startswith("issue"):
        await brief.hear("either is fine")
    assert "argue your case" in brief.question()
    back = await brief.hear("it was cleaned last month, and keep quiet that I'm moving")
    assert "cleaned last month" in back and "keep quiet" in back


async def test_a_rehearsal_with_a_person_who_talks_keeps_every_promise():
    for seed in range(40):
        _, problems, _ = await rehearse(seed, direct=True)
        assert not problems, (seed, problems)


def test_an_agent_does_not_bring_up_what_it_keeps_quiet_even_if_it_is_in_the_listing():
    move = Move(role="seller", action="offer", terms=OPENING)
    assert "moving" not in local_prompt(LISTING, move, "friendly", [], ""), "a hurry helps nobody"
    seller = SELLER.model_copy(update={"keep": ["There is a stain under the left cushion"]})
    assert not any("stain" in fact for fact in known(LISTING, seller, []))
    assert "stain" not in " ".join(discreet(LISTING, seller.keep).facts)
    assert private("Does it have any stains?", seller)


class Blurts:
    """A model that says whatever it likes."""

    ready = True

    def __init__(self, *lines):
        self.lines = list(lines)

    async def say(self, question, heat):
        return self.lines.pop(0) if self.lines else ""


@pytest.mark.parametrize(
    "blurted",
    [
        "The seller is moving on Sunday, you know. We're asking PRICE with pickup on Saturday and no delivery.",
        "That's a stretch for a desk. We're asking PRICE with pickup on Saturday and no delivery.",
    ],
)
async def test_a_line_that_gives_a_secret_away_or_names_another_item_is_written_again(blurted):
    good = "It's a comfy sofa. We're asking PRICE with pickup on Saturday and no delivery."
    speaker = Speaker(model(), Blurts(blurted, good))
    move = Move(role="seller", action="offer", terms=OPENING)
    keep = ["My client is moving to Boston"]
    line = await speaker.say(LISTING, move, "friendly", [], "", quiet=keep)
    assert line == good.replace("PRICE", "$250") and speaker.rejected == 1
