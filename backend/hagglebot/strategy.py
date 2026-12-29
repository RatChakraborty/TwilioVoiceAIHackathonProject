"""What the model is shown when it picks a tactic, and what simulated haggles say works best.

The model sees the public offers, the style and one word for how much room is left. It never sees the
limit itself. It answers with the name of a tactic from `Agent.menu`, and code has already turned each
of those into a legal price.
"""

import random
from collections import defaultdict
from collections.abc import Callable
from typing import TYPE_CHECKING

from .domain import Listing, Mandate, Move, Role, Terms, other, shared_options
from .engine import MAX_TURNS, Agent, mediate

if TYPE_CHECKING:
    from .local_model import LocalModel
    from .table import Table

TACTICS = ("steady", "small", "big", "hold", "take")
# A deal the host had to propose counts for less, or both agents learn to stall and wait for it.
HOSTED = 0.25
# How much each style cares about the other side's gain, next to its own.
CARE = {"friendly": 0.5, "charming": 0.3, "tough": 0.1}


def room(mandate: Mandate, history: list[Move], asking: int) -> str:
    """How their latest offer compares with the private limit, as a single word."""
    theirs = [m.terms for m in history if m.role != mandate.role and m.action == "offer"]
    if not theirs or not mandate.allows(theirs[-1].options):
        return "unknown"
    share = mandate.surplus(theirs[-1]) / asking
    if share < -0.15:
        return "far"
    if share < 0:
        return "near"
    return "good" if share < 0.1 else "great"


def pace(history: list[Move], role: Role, asking: int) -> str:
    """How far the other side moved last time."""
    prices = [m.terms.price_minor for m in history if m.role != role and m.action == "offer"]
    if len(prices) < 2:
        return "new"
    moved = abs(prices[-1] - prices[-2]) / asking
    return "still" if moved < 0.01 else "slow" if moved < 0.06 else "fast"


def situation(mandate: Mandate, history: list[Move], listing: Listing) -> tuple[str, ...]:
    """The few facts that a tactic depends on."""
    role, asking = mandate.role, listing.asking_minor
    turns_left = max(1, (MAX_TURNS - len(history) + 1) // 2)
    return (
        role,
        mandate.style,
        str(turns_left),
        room(mandate, history, asking),
        pace(history, role, asking),
    )


def prompt(mandate: Mandate, history: list[Move], listing: Listing, names: list[str]) -> str:
    role, style, left, space, speed = situation(mandate, history, listing)
    offers = " ".join(
        f"{'you' if m.role == role else 'them'} {m.terms.price_minor // 100}"
        for m in history
        if m.terms
    )
    return (
        "<|im_start|>user\n"
        f"task: tactic\nfor: {role}\nstyle: {style}\nasking: {listing.asking_minor // 100}\n"
        f"offers: {offers or 'none'}\nturns left: {left}\nroom: {space}\nthey are: {speed}\n"
        f"choices: {' '.join(names)}<|im_end|>\n<|im_start|>assistant\n"
    )


Policy = dict[tuple[str, ...], dict[str, float]]


def choose(policy: Policy, where: tuple[str, ...], names: list[str], rng=None) -> str:
    """The best tactic seen in this kind of situation. "steady" when there is no evidence."""
    if rng:
        return rng.choice(names)
    values = policy.get(where, {})
    return max(names, key=lambda n: (values.get(n, float("-inf")), n == "steady"))


def play(
    listing: Listing,
    mandates: dict[Role, Mandate],
    seed: int,
    pickers: dict[Role, Callable],
    history: list[Move] | None = None,
) -> tuple[Terms | None, list[Move], bool]:
    """Finish a haggle. A picker gets (mandate, history, menu) and returns a tactic's name."""
    shared = shared_options(listing, *mandates.values())
    agents = {
        role: Agent(listing, mandates[role], seed * 2 + i)
        for i, role in enumerate(("buyer", "seller"))
    }
    history = list(history or [])
    while len(history) < MAX_TURNS:
        role: Role = "seller" if len(history) % 2 == 0 else "buyer"
        if picker := pickers.get(role):
            menu = agents[role].menu(history, shared)
            move = menu[picker(mandates[role], history, menu)]
        else:
            move = agents[role].decide(history, shared)
        history.append(move)
        if move.action != "offer":
            return (move.terms if move.action == "accept" else None), history, False
    return mediate(listing, mandates["buyer"], mandates["seller"], shared, seed), history, True


def worth(mandate: Mandate, partner: Mandate, terms: Terms | None, asking: int) -> float:
    if terms is None:
        return 0.0
    own, theirs = mandate.surplus(terms) / asking, partner.surplus(terms) / asking
    return own + CARE[mandate.style] * theirs


def learn(
    scenario, haggles: int, seed: int, before: Policy | None = None, totals_only: bool = False
) -> dict:
    """Try every open tactic at a random point of many haggles and average how each turned out."""
    rng = random.Random(seed)
    totals: dict = defaultdict(lambda: defaultdict(lambda: [0.0, 0]))

    def by_policy(mandate, history, menu):
        return choose(before or {}, situation(mandate, history, listing), list(menu))

    def by_chance(mandate, history, menu):
        return rng.choice(list(menu)) if rng.random() < 0.3 else by_policy(mandate, history, menu)

    for index in range(haggles):
        listing, buyer, seller = scenario(rng)
        styles = ("friendly", "charming", "tough")
        mandates = {
            "buyer": buyer.model_copy(update={"style": rng.choice(styles)}),
            "seller": seller.model_copy(update={"style": rng.choice(styles)}),
        }
        both = {"buyer": by_policy, "seller": by_policy}
        _, history, _ = play(listing, mandates, index, {"buyer": by_chance, "seller": by_chance})
        cut = rng.randrange(len(history))
        history = history[:cut]
        role: Role = "seller" if cut % 2 == 0 else "buyer"
        shared = shared_options(listing, *mandates.values())
        agent = Agent(listing, mandates[role], index * 2 + (role == "seller"))
        menu = agent.menu(history, shared)
        if len(menu) < 2:
            continue
        where = situation(mandates[role], history, listing)
        for name, move in menu.items():
            hosted = False
            if move.action == "offer":
                terms, _, hosted = play(listing, mandates, index, both, [*history, move])
            else:
                terms = move.terms if move.action == "accept" else None
            value = worth(mandates[role], mandates[other(role)], terms, listing.asking_minor)
            value *= HOSTED if hosted else 1
            cell = totals[where][name]
            cell[0] += value
            cell[1] += 1
    if totals_only:  # To be added up with other parts of the same round.
        return {where: dict(cells) for where, cells in totals.items()}
    return {
        where: {n: total / count for n, (total, count) in cells.items() if count >= 15}
        for where, cells in totals.items()
    }


class Strategist:
    """Lets the local model choose among the tactics that code has already priced."""

    def __init__(self, local: "LocalModel | None" = None):
        self.local = local
        # How often the model chose, and how often it went against the engine's own plan.
        self.asked = self.differed = 0

    async def next_move(self, table: "Table") -> Move:
        """The move to make now. Without a model it is the engine's own."""
        if not self.local or not self.local.ready:
            return table.argue(table.plan())
        menu = table.menu()
        names = list(menu)
        if len(names) < 2:
            return table.argue(menu["steady"])
        mandate = table.mandates[table.turn]
        name = await self.local.pick(prompt(mandate, table.history, table.listing, names), names)
        self.asked += 1
        self.differed += name != "steady"
        return table.argue(menu[name])
