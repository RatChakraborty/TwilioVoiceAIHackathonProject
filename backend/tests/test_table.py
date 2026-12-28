import pytest

from hagglebot.domain import Move, Terms
from hagglebot.engine import Directive
from hagglebot.guard import Blocked
from hagglebot.table import Table, TableError


def make(listing, *mandates, **kwargs):
    table = Table("deal-1", listing, seed=5, **kwargs)
    for mandate in mandates:
        table.seat(mandate)
    table.start()
    return table


def finish(table):
    while table.status == "NEGOTIATING":
        table.commit(table.plan())
    return table


def test_both_people_must_approve_the_same_terms(listing, buyer, seller):
    table = finish(make(listing, buyer, seller))
    assert table.status == "PROPOSED"
    with pytest.raises(TableError):
        table.approve("buyer", "0" * 64)
    table.approve("buyer", table.terms_digest)
    assert table.status == "PROPOSED"
    table.approve("seller", table.terms_digest)
    assert table.status == "ACCEPTED"
    assert table.audit.verify()


def test_hands_off_mode_uses_standing_permission(listing, buyer, seller):
    buyer.auto_close = seller.auto_close = True
    table = finish(make(listing, buyer, seller))
    assert table.status == "ACCEPTED"
    assert {a.method for a in table.approvals.values()} == {"standing"}


def test_standing_permission_cannot_be_borrowed(listing, buyer, seller):
    table = finish(make(listing, buyer, seller))
    with pytest.raises(TableError):
        table.approve("buyer", table.terms_digest, "standing")


def test_no_overlap_ends_without_blaming_a_side(listing, buyer, seller):
    buyer.limit_minor = 9_000
    table = finish(make(listing, buyer, seller))
    assert table.status == "NO_DEAL"
    public = str(table.view("public"))
    assert "no_overlap" not in public and "9000" not in public


def test_views_never_show_the_other_limit(listing, buyer, seller):
    buyer.limit_minor, seller.limit_minor = 24_417, 20_083
    table = make(listing, buyer, seller)
    table.revise(buyer.model_copy(update={"limit_minor": 24_519}))
    table.instruct("seller", Directive(hold=True))
    finish(table)
    for viewer, secrets in {
        "public": ("24417", "24519", "20083", "private_instruction", "mandate_changed"),
        "buyer": ("20083", "private_instruction"),
        "seller": ("24417", "24519", "mandate_changed"),
    }.items():
        shown = str(table.view(viewer))
        for secret in secrets:
            assert secret not in shown, f"{viewer} can see {secret}"


def test_a_planned_move_can_be_replaced_before_it_is_made(listing, buyer, seller):
    table = make(listing, buyer, seller)
    table.commit(table.plan())
    planned = table.plan()
    table.instruct("buyer", Directive(price_minor=20_000))
    changed = table.plan()
    assert planned != changed and changed.terms.price_minor == 20_000
    table.commit(changed)
    assert not table.directives


def test_forged_moves_are_blocked(listing, buyer, seller):
    table = make(listing, buyer, seller)
    options = {"pickup": "saturday", "handoff": "collect"}
    too_low = Move(role="seller", action="offer", terms=Terms(price_minor=100, options=options))
    with pytest.raises(Blocked):
        table.commit(too_low)
    table.commit(table.plan())
    fake = Move(role="buyer", action="accept", terms=Terms(price_minor=15_000, options=options))
    with pytest.raises(Blocked):
        table.commit(fake)


def test_paid_requires_the_exact_captured_amount(listing, buyer, seller):
    buyer.auto_close = seller.auto_close = True
    table = finish(make(listing, buyer, seller))
    with pytest.raises(TableError):
        table.mark_paid({"amount_minor": table.terms.price_minor + 1})
    table.mark_paid({"amount_minor": table.terms.price_minor})
    assert table.record()["status"] == "PAID"


def test_audit_log_detects_edits(listing, buyer, seller):
    table = finish(make(listing, buyer, seller))
    table.audit.events[2]["details"]["terms"] = {"price_minor": 1}
    assert not table.audit.verify()
