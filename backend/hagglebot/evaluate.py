"""Measure the engine on random deals: `python -m hagglebot.evaluate`.

The baseline follows the strategy of PACT's deterministic demo agents: the buyer steps down from
the asking price by a fixed amount but offers its full budget once that is lower, and the seller
takes any price at or above its floor. Both strategies see the same deals.
"""

import argparse
import json
import random
from statistics import mean

from .domain import Issue, Listing, Mandate, Move, Option, Terms, packages, shared_options
from .engine import MAX_TURNS, Agent, mediate
from .guard import check_move


def scenario(rng: random.Random) -> tuple[Listing, Mandate, Mandate]:
    asking = rng.randrange(5_000, 200_000, 500)
    names = {"day": ("later", "tonight"), "handoff": ("collect", "deliver")}
    issues = [
        Issue(id=i, label=i, options=[Option(id=o, label=o, phrase=o) for o in options])
        for i, options in names.items()
    ]

    def values() -> dict[str, dict[str, int]]:
        return {i: {o: rng.randrange(0, asking // 8 + 1) for o in names[i]} for i in names}

    return (
        Listing(title="Item", asking_minor=asking, issues=issues),
        Mandate(role="buyer", limit_minor=int(asking * rng.uniform(0.7, 1.1)), values=values()),
        Mandate(role="seller", limit_minor=int(asking * rng.uniform(0.55, 0.9)), values=values()),
    )


def haggle(listing: Listing, buyer: Mandate, seller: Mandate, seed: int):
    shared = shared_options(listing, buyer, seller)
    mandates = {"buyer": buyer, "seller": seller}
    agents = {role: Agent(listing, m, seed * 2 + i) for i, (role, m) in enumerate(mandates.items())}
    history: list[Move] = []
    for turn in range(MAX_TURNS):
        role = "seller" if turn % 2 == 0 else "buyer"
        move = check_move(
            agents[role].decide(history, shared), mandates[role], listing, shared, history
        )
        history.append(move)
        if move.action != "offer":
            return history, move.terms if move.action == "accept" else None, False
    return history, mediate(listing, buyer, seller, shared, seed), True


def pact_style(listing: Listing, buyer: Mandate, seller: Mandate) -> Terms | None:
    package = {i.id: i.options[0].id for i in listing.issues}
    budget, floor = buyer.reservation(package), seller.reservation(package)
    price = listing.asking_minor
    for _ in range(3):
        offer = min(budget, max(100, price - 6_000))
        if offer >= floor:
            return Terms(price_minor=offer, options=package)
        price = max(floor, offer)
        if price <= budget:
            return Terms(price_minor=price, options=package)
    return None


def evaluate(deals: int = 2_000, seed: int = 7) -> dict:
    rng = random.Random(seed)
    rows = {"hagglebot": [], "pact_style": []}
    possible = impossible = false_deals = mediated = 0
    offers = []
    for index in range(deals):
        listing, buyer, seller = scenario(rng)
        best = max(
            buyer.reservation(p) - seller.reservation(p)
            for p in packages(shared_options(listing, buyer, seller))
        )
        history, terms, by_host = haggle(listing, buyer, seller, index)
        if best < 0:
            impossible += 1
            false_deals += terms is not None
            continue
        possible += 1
        mediated += by_host and terms is not None
        offers.append(sum(m.action == "offer" for m in history))
        for name, result in (
            ("hagglebot", terms),
            ("pact_style", pact_style(listing, buyer, seller)),
        ):
            gains = (buyer.surplus(result), seller.surplus(result)) if result else (0, 0)
            rows[name].append((result is not None, *gains, best))

    def summary(data):
        total = sum(b for *_, b in data)
        return {
            "agreement_rate": round(mean(d[0] for d in data), 3),
            "value_captured": round(sum(d[1] + d[2] for d in data) / total, 3),
            "buyer_share_of_value": round(
                sum(d[1] for d in data) / max(1, sum(d[1] + d[2] for d in data)), 3
            ),
        }

    return {
        "deals": deals,
        "seed": seed,
        "possible": possible,
        "impossible": impossible,
        "deals_made_when_impossible": false_deals,
        "closed_by_mediator": round(mediated / possible, 3),
        "average_offers": round(mean(offers), 2),
        **{name: summary(data) for name, data in rows.items()},
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--deals", type=int, default=2_000)
    parser.add_argument("--seed", type=int, default=7)
    args = parser.parse_args()
    print(json.dumps(evaluate(args.deals, args.seed), indent=2))
