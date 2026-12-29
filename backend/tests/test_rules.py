"""The ten rules in CLAUDE.md that can be broken by a wrong call, a forged move or a changed limit."""

import pytest

from hagglebot.advisor import Briefing, Coach
from hagglebot.config import Settings
from hagglebot.domain import Issue, Listing, Move, Terms
from hagglebot.engine import Directive
from hagglebot.guard import Blocked, check_move, check_speech, check_terms
from hagglebot.listen import Listener
from hagglebot.llm import Model
from hagglebot.replay import turning_points
from hagglebot.table import Table, TableError

PACKAGE = {"pickup": "saturday", "handoff": "collect"}
BOTH = {"pickup": ["saturday", "tonight"], "handoff": ["collect", "deliver"]}


@pytest.fixture
def running(listing, buyer, seller):
    table = Table("deal-1", listing, seed=5)
    table.seat(buyer)
    table.seat(seller)
    table.start()
    return table


def offer(price, role="seller", action="offer", **more):
    return Move(role=role, action=action, terms=Terms(price_minor=price, options=PACKAGE), **more)


def to_the_end(table):
    while table.status == "NEGOTIATING":
        table.commit(table.plan())
    return table


# Moves


@pytest.mark.parametrize(
    "move, history, reason",
    [
        (offer(24_000, "buyer"), [], "does not belong"),
        (offer(23_000), [offer(24_000)], "other side's turn"),
        (offer(23_000), [offer(20_000, "buyer", "accept")], "already over"),
        (offer(19_999), [], "limit exceeded"),
        (offer(23_000, action="accept"), [], "does not match"),
        (offer(23_000, action="accept"), [offer(22_000, "buyer")], "does not match"),
        (
            offer(24_000, alternative=Terms(price_minor=1_000, options=PACKAGE)),
            [],
            "limit exceeded",
        ),
    ],
)
def test_forged_moves_are_stopped(listing, seller, move, history, reason):
    with pytest.raises(Blocked, match=reason):
        check_move(move, seller, listing, BOTH, history)


def test_terms_must_settle_everything_with_shared_options(listing, seller):
    with pytest.raises(Blocked, match="every issue"):
        check_terms(
            Terms(price_minor=24_000, options={"pickup": "saturday"}), seller, listing, BOTH
        )
    with pytest.raises(Blocked, match="both sides"):
        check_terms(
            Terms(price_minor=24_000, options=PACKAGE),
            seller,
            listing,
            {**BOTH, "pickup": ["tonight"]},
        )


def test_a_move_the_engine_gets_wrong_is_never_stored(running):
    running.agents["seller"].decide = lambda *_: offer(100)
    with pytest.raises(Blocked):
        running.plan()
    with pytest.raises(Blocked):
        running.commit(offer(100))
    assert not running.history and running.audit.events[-1]["action"] == "move_blocked"
    assert "move_blocked" not in str(running.audit.visible("buyer"))


@pytest.mark.parametrize(
    "line, problem",
    [
        ("", "length"),
        ("word " * 80 + "$230", "length"),
        ("Two hundred thirty, so $230.", "spelled number"),
        ("It has 14 cushions, so $230.", "unsupported number"),
        ("$230, and it's flawless.", "invented condition"),
        ("$230, like new.", "invented condition"),
        ("It has no stains, so $230.", None),
    ],
)
def test_more_lines_that_must_not_be_spoken(line, problem):
    assert check_speech(line, offer(23_000), "Two years old, no stains.") == problem


# The table


def test_steps_out_of_order_are_refused(listing, buyer, seller):
    table = Table("deal-1", listing)
    for early in (
        table.start,
        table.plan,
        lambda: table.commit(offer(24_000)),
        lambda: table.instruct("buyer", Directive(hold=True)),
        lambda: table.revise(buyer),
        lambda: table.approve("buyer", "x"),
        lambda: table.decline("buyer"),
        lambda: table.mark_paid({"amount_minor": 1}),
        table.record,
    ):
        with pytest.raises(TableError):
            early()
    table.seat(buyer)
    table.seat(seller)
    table.start()
    with pytest.raises(TableError):
        table.seat(buyer)
    table.cancel("test")
    with pytest.raises(TableError):
        table.cancel("again")


def test_a_brief_must_answer_exactly_the_open_questions(listing, buyer):
    table = Table("deal-1", listing)
    for values in (
        {"pickup": {"saturday": 0}},
        {**buyer.values, "pickup": {"next_year": 0}},
        {**buyer.values, "colour": {"red": 0}},
    ):
        with pytest.raises(TableError):
            table.seat(buyer.model_copy(update={"values": values}))


def test_a_yes_to_old_terms_does_not_count(running):
    to_the_end(running)
    with pytest.raises(TableError, match="out of date"):
        running.approve("buyer", "an older digest")
    old = running.terms_digest
    running._propose(running.terms)
    assert running.terms_digest != old and not running.approvals
    with pytest.raises(TableError):
        running.approve("buyer", old)


def test_a_no_ends_it_and_a_limit_can_only_return_if_it_covers_the_deal(running, buyer):
    to_the_end(running)
    with pytest.raises(TableError):
        running.restore_mandate(buyer.model_copy(update={"limit_minor": 100}))
    running.restore_mandate(buyer)
    running.decline("buyer")
    assert running.status == "NO_DEAL"
    with pytest.raises(TableError):
        running.approve("seller", running.terms_digest)


def test_a_saved_table_comes_back_the_same_and_an_edited_one_does_not(running):
    to_the_end(running)
    saved = running.dump()
    assert Table.load(saved).dump() == saved
    saved["events"][-1]["actor"] = "seller"
    with pytest.raises(TableError, match="altered"):
        Table.load(saved)


def test_listings_cannot_repeat_themselves(listing):
    issue = listing.issues[0]
    with pytest.raises(ValueError):
        Listing(title="Item", asking_minor=1_000, issues=[issue, issue])
    with pytest.raises(ValueError):
        Issue(id="x", label="X", options=[issue.options[0]] * 2)
    with pytest.raises(ValueError):
        Listing(title="Item", asking_minor=10.5)


# Private words


def coach(table, role="buyer", **more):
    offline = Model(Settings(llm_base_url="", llm_api_key="", llm_model=""))
    return Coach(table, role, Listener(offline), **more)


async def test_walking_away_is_always_asked_about(running):
    running.commit(running.plan())
    mine = coach(running)
    assert not (await mine.hear("walk away")).resume
    assert not running.directives
    assert (await mine.hear("no")).text == "Okay, no change."
    await mine.hear("walk away")
    await mine.hear("yes")
    assert running.plan().action == "walk"


async def test_a_mumble_after_a_question_repeats_it_and_a_new_order_replaces_it(running):
    running.commit(running.plan())
    mine = coach(running)
    question = await mine.hear("go up to two forty nine")
    again = await mine.hear("uh")
    assert question.text in again.text and not again.resume
    assert running.mandates["buyer"].limit_minor == 24_500
    await mine.hear("no, hold firm")
    assert mine.pending is None and running.mandates["buyer"].limit_minor == 24_500


async def test_a_limit_is_never_loosened_without_a_yes(running):
    running.commit(running.plan())
    for text in ("my limit is three hundred", "take it", "offer two ninety", "go higher"):
        await coach(running).hear(text)
        assert running.mandates["buyer"].limit_minor == 24_500, text
    seller = coach(running, "seller")
    await seller.hear("my limit is one fifty")
    assert running.mandates["seller"].limit_minor == 20_000
    assert (await seller.hear("yes")).text == "Done. $150 it is."
    assert running.mandates["seller"].limit_minor == 15_000


async def test_silly_amounts_and_early_yeses_change_nothing(running):
    mine = coach(running)
    assert "no offer to take" in (await mine.hear("take it")).text
    assert "seems off" in (await mine.hear("my limit is nine thousand")).text
    assert (await mine.hear("where are we?")).text.startswith("We're just getting started")
    assert running.mandates["buyer"].limit_minor == 24_500


async def test_middle_lands_between_the_two_offers(running):
    running.commit(running.plan())
    running.commit(running.plan())
    theirs, ours = (m.terms.price_minor for m in running.history)
    running.commit(running.plan())
    await coach(running).hear("meet them in the middle")
    price = running.directives["buyer"].price_minor
    assert ours < price < theirs


async def test_a_brief_reads_back_corrections_and_asks_twice_when_unclear(listing):
    offline = Model(Settings(llm_base_url="", llm_api_key="", llm_model=""))
    brief = Briefing(listing, "seller", Listener(offline))
    with pytest.raises(TableError):
        brief.mandate()
    assert "more than your asking price" in await brief.hear("three hundred")
    assert "didn't catch that" in await brief.hear("hmm")
    await brief.hear("two hundred")
    while brief.step != "confirm":
        await brief.hear("either is fine" if brief.step.startswith("issue") else "tough")
    assert "What should I change?" in await brief.hear("no")
    assert "$210" in await brief.hear("make it two ten")
    assert await brief.hear("yes") == "Great."
    assert brief.mandate().limit_minor == 21_000 and brief.mandate().style == "tough"


# The replay


async def test_the_replay_credits_whispers_to_the_right_person(running, buyer):
    running.commit(running.plan())
    running.commit(running.plan())
    running.commit(running.plan())
    await coach(running).hear("hold firm")
    to_the_end(running)
    mine = [p["text"] for p in turning_points(running, "buyer")]
    theirs = [p["text"] for p in turning_points(running, "seller")]
    public = [p["text"] for p in turning_points(running, "public")]
    assert any("hold firm" in t for t in mine)
    assert not any("hold firm" in t or "Your agent" in t for t in public)
    assert not any("hold firm" in t for t in theirs)
    assert "$245" not in " ".join(theirs + public)
