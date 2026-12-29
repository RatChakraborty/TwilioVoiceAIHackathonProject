"""How much of a private limit can someone work out just by listening? `python -m hagglebot.eavesdrop`

The listener here is stronger than a real one. They have heard thousands of haggles between these same
agents, were told the true limit in each, and look for the ones most like the call they are hearing.
The answer is the typical distance between their guess and the truth, as a share of the asking price.
"""

import argparse
import json
import random
from statistics import median

from .domain import Role
from .evaluate import haggle, scenario

NEIGHBOURS = 9
STYLES = ("friendly", "charming", "tough")


def heard(calls: int, seed: int) -> dict[Role, list[tuple[list[float], float]]]:
    """For each side, what a listener hears in each call and the limit they would like to know."""
    rng = random.Random(seed)
    rows: dict[Role, list] = {"buyer": [], "seller": []}
    for index in range(calls):
        listing, buyer, seller = scenario(rng)
        buyer = buyer.model_copy(update={"style": rng.choice(STYLES)})
        seller = seller.model_copy(update={"style": rng.choice(STYLES)})
        history, terms, by_host = haggle(listing, buyer, seller, seed * 100_000 + index)
        if terms is None:
            continue
        asking = listing.asking_minor
        spoken = {
            role: [
                m.terms.price_minor / asking
                for m in history
                if m.role == role and m.action == "offer"
            ][:4]
            for role in rows
        }
        for mandate in (buyer, seller):
            # A short call is filled up with its last offer, so that every call has the same shape.
            sound = [
                price
                for role in (mandate.role, "seller" if mandate.role == "buyer" else "buyer")
                for price in (spoken[role] + (spoken[role][-1:] or [1.0]) * 4)[:4]
            ]
            sound += [terms.price_minor / asking, 0.2 * by_host]
            sound += [0.2 * STYLES.index(mandate.style)]
            rows[mandate.role].append((sound, mandate.reservation(terms.options) / asking))
    return rows


def guess(known: list[tuple[list[float], float]], sound: list[float]) -> float:
    closest = sorted(
        (sum((a - b) ** 2 for a, b in zip(other, sound, strict=True)), limit)
        for other, limit in known
    )[:NEIGHBOURS]
    return median(limit for _, limit in closest)


def measure(calls: int = 6_000, tries: int = 300, seed: int = 3) -> dict:
    report = {}
    for role, rows in heard(calls, seed).items():
        known, unknown = rows[tries:], rows[:tries]
        blind = median(limit for _, limit in known)
        misses = sorted(abs(guess(known, sound) - limit) for sound, limit in unknown)
        report[role] = {
            "typical_miss": round(median(misses), 4),
            "typical_miss_without_listening": round(
                median(abs(blind - limit) for _, limit in unknown), 4
            ),
            "within_two_percent": round(sum(m < 0.02 for m in misses) / len(misses), 3),
        }
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--calls", type=int, default=6_000)
    print(json.dumps(measure(parser.parse_args().calls), indent=2))
