"""Custom terms and the replay."""

import pytest

from hagglebot.custom import TermError, TermInput, build_issues, check_public
from hagglebot.domain import Listing, Mandate
from hagglebot.engine import Directive
from hagglebot.listen import by_rule
from hagglebot.replay import turning_points
from hagglebot.speech import public_text, template
from hagglebot.table import Table

CHAIR = TermInput(label="Chair", options=["Chair included", "No chair"])


def desk(seed=3):
    issues = build_issues(["pickup"], [CHAIR])
    listing = Listing(title="Oak desk", asking_minor=25_000, issues=issues)
    pickup = {"saturday": 0, "tonight": 0}
    table = Table("desk", listing, seed=seed)
    chair = {"chair_included": 3_000, "no_chair": 0}
    table.seat(
        Mandate(role="buyer", limit_minor=24_123, values={"pickup": pickup, "own_chair": chair})
    )
    chair = {"chair_included": 0, "no_chair": 1_500}
    table.seat(
        Mandate(role="seller", limit_minor=17_321, values={"pickup": pickup, "own_chair": chair})
    )
    table.start()
    return table


def test_own_terms_are_haggled_and_spoken():
    from hagglebot.guard import check_speech

    table = desk()
    lines = []
    while table.status == "NEGOTIATING":
        move = table.plan()
        line = template(table.listing, move, "friendly", table.history, 1)
        assert check_speech(line, move, public_text(table.listing, move)) is None
        lines.append(line)
        table.commit(move)
    assert table.status == "PROPOSED"
    assert any("chair" in line for line in lines)
    # The chair is worth more to the buyer than it costs the seller, so it changes hands.
    assert table.terms.options["own_chair"] == "chair_included"


@pytest.mark.parametrize(
    ("said", "included", "bare"),
    [("I'd love the chair", True, None), ("I can't include the chair", False, None)],
)
def test_own_terms_are_heard(said, included, bare):
    wishes = {w.option: w.acceptable for w in by_rule(said, desk().listing, "buyer").wishes}
    assert wishes.get("chair_included") is included


@pytest.mark.parametrize(
    "options",
    [
        ["Chair", "chair"],
        ["$20 off", "none"],
        ["my limit", "none"],
        ["??", "!!"],
        ["2 chairs", "one"],
    ],
)
def test_confusing_terms_are_refused(options):
    with pytest.raises(TermError):
        build_issues([], [TermInput(label="Chair", options=options)])


def test_facts_cannot_smuggle_in_rival_buyers():
    with pytest.raises(TermError):
        check_public("Two other buyers are coming tonight")
    assert check_public("It has two drawers.")


def test_replay_explains_the_deal_without_the_other_sides_secrets():
    table = desk()
    table.commit(table.plan())
    table.instruct("buyer", Directive(price_minor=19_000))
    while table.status == "NEGOTIATING":
        table.commit(table.plan())
    for role in ("buyer", "seller"):
        table.approve(role, table.terms_digest)
    texts = {
        v: " ".join(p["text"] for p in turning_points(table, v))
        for v in ("buyer", "seller", "public")
    }
    assert "You named a price, and your agent offered $190." in texts["buyer"]
    assert "named a price" not in texts["seller"] + texts["public"]
    assert "inside your limit" in texts["buyer"] and "limit" not in texts["public"]
    left = table.mandates["seller"].surplus(table.terms)
    assert f"${left / 100:.2f}" not in texts["buyer"] + texts["public"]


def test_replay_of_an_empty_haggle_is_empty():
    assert turning_points(desk(), "public") == []
