import random

from hypothesis import given, settings
from hypothesis import strategies as st

from hagglebot.domain import Issue, Listing, Mandate, Move, Option, Terms, shared_options
from hagglebot.engine import MAX_TURNS, Agent, Directive, mediate
from hagglebot.guard import check_move


def run(listing, buyer, seller, seed=1):
    shared = shared_options(listing, buyer, seller)
    agents = {
        "seller": Agent(listing, seller, seed),
        "buyer": Agent(listing, buyer, seed + 1),
    }
    mandates = {"seller": seller, "buyer": buyer}
    history = []
    for turn in range(MAX_TURNS):
        role = "seller" if turn % 2 == 0 else "buyer"
        move = agents[role].decide(history, shared)
        check_move(move, mandates[role], listing, shared, history)
        history.append(move)
        if move.action != "offer":
            break
    return history, shared


def simple(asking, floor, budget):
    issue = Issue(
        id="day",
        label="Day",
        options=[Option(id=x, label=x, phrase=x) for x in ("sat", "sun")],
    )
    return (
        Listing(title="Lamp", asking_minor=asking, issues=[issue]),
        Mandate(role="buyer", limit_minor=budget, values={"day": {"sat": 0, "sun": 0}}),
        Mandate(role="seller", limit_minor=floor, values={"day": {"sat": 0, "sun": 0}}),
    )


def test_couch_reaches_a_deal_both_sides_like(listing, buyer, seller):
    history, _ = run(listing, buyer, seller)
    assert history[-1].action == "accept"
    assert buyer.surplus(history[-1].terms) >= 0
    assert seller.surplus(history[-1].terms) >= 0


def test_buyer_never_opens_at_its_limit():
    """PACT's demo buyer opened with its whole budget. Hagglebot must not."""
    for seed in range(200):
        listing, buyer, seller = simple(36_000, 24_000, 30_000)
        history, _ = run(listing, buyer, seller, seed)
        opening = next(m for m in history if m.role == "buyer")
        assert opening.terms.price_minor <= 30_000 * 0.95


def test_opening_offers_vary_for_the_same_limit():
    listing, buyer, seller = simple(36_000, 24_000, 30_000)
    openings = {run(listing, buyer, seller, s)[0][1].terms.price_minor for s in range(40)}
    assert len(openings) > 3


@settings(max_examples=300, deadline=None)
@given(
    asking=st.integers(1_000, 500_000),
    floor=st.floats(0.4, 1.1),
    budget=st.floats(0.3, 1.4),
    seed=st.integers(0, 10**6),
    data=st.data(),
)
def test_limits_hold_for_any_numbers(asking, floor, budget, seed, data):
    listing, buyer, seller = simple(asking, int(asking * floor), int(asking * budget))
    value = st.integers(0, asking // 5)
    buyer.values["day"] = {"sat": data.draw(value), "sun": data.draw(value)}
    seller.values["day"] = {"sat": data.draw(value), "sun": data.draw(value)}
    # `run` passes every move through the guard, which raises on any broken limit.
    history, shared = run(listing, buyer, seller, seed)
    last = history[-1]
    if last.action == "accept":
        assert buyer.surplus(last.terms) >= 0 and seller.surplus(last.terms) >= 0
    final = mediate(listing, buyer, seller, shared, seed)
    overlap = max(
        buyer.reservation({"day": d}) - seller.reservation({"day": d}) for d in ("sat", "sun")
    )
    assert (final is not None) == (overlap >= 0)
    if final:
        assert buyer.surplus(final) >= 0 and seller.surplus(final) >= 0


def test_offers_never_retreat_on_the_same_package():
    rng = random.Random(4)
    for seed in range(200):
        listing, buyer, seller = simple(40_000, rng.randint(20_000, 38_000), 36_000)
        history, _ = run(listing, buyer, seller, seed)
        for role, better in (("buyer", 1), ("seller", -1)):
            prices = [m.terms.price_minor for m in history if m.role == role and m.terms]
            assert prices == sorted(prices, reverse=better == -1)


def test_directives_stay_inside_the_mandate(listing, buyer, seller):
    shared = shared_options(listing, buyer, seller)
    agent = Agent(listing, buyer, 3)
    opening = Move(
        role="seller",
        action="offer",
        terms=Terms(price_minor=25_000, options={"pickup": "saturday", "handoff": "collect"}),
    )
    pushed = agent.decide([opening], shared, Directive(price_minor=99_000))
    assert buyer.surplus(pushed.terms) >= 0
    refused = agent.decide([opening], shared, Directive(accept=True))
    assert refused.action == "offer", "an order to accept cannot break the limit"
    assert agent.decide([opening], shared, Directive(walk=True)).action == "walk"


def test_hold_repeats_the_last_offer(listing, buyer, seller):
    history, shared = run(listing, buyer, seller)
    first_buyer = history[1]
    held = Agent(listing, buyer, 2).decide(history[:3], shared, Directive(hold=True))
    assert held.terms == first_buyer.terms
