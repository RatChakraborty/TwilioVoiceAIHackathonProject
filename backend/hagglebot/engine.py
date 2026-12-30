"""The haggling brain. It picks numbers and packages, and never writes a word of speech.

Each agent sees only its own mandate, the public listing, the options both sides accept, and the
moves made so far.
"""

import math
import random

from pydantic import BaseModel, ConfigDict

from .domain import Listing, Mandate, Move, Package, Terms, other, packages
from .opponent import OpponentModel

MAX_TURNS = 8
# How late each style gives ground. Higher means it holds out for longer.
PATIENCE = {"friendly": 1.15, "charming": 1.5, "tough": 2.3}
# How far from its opening toward the real limit an agent will go, as a share. Each haggle draws its own,
# because a fixed share would let a listener work back from the offers to the limit.
STOPS = (0.30, 0.90)
# Share of a private preference that is passed on as a price change in a paired offer.
PASS_THROUGH = 0.7


class Directive(BaseModel):
    """A one-off instruction from the person this agent works for."""

    model_config = ConfigDict(extra="forbid")

    price_minor: int | None = None
    options: Package | None = None
    hold: bool = False
    accept: bool = False
    walk: bool = False
    remark: str = ""


def step_size(asking_minor: int) -> int:
    """People haggle in round numbers that suit the size of the item."""
    for ceiling, step in ((2_000, 50), (10_000, 100), (100_000, 500), (1_000_000, 2_500)):
        if asking_minor < ceiling:
            return step
    return 10_000


class Agent:
    def __init__(self, listing: Listing, mandate: Mandate, seed: int, max_turns: int = MAX_TURNS):
        self.listing = listing
        self.mandate = mandate
        self.role = mandate.role
        self.max_turns = max_turns
        self.own_turns = (max_turns + (1 if self.role == "seller" else 0)) // 2
        # Private randomness stops the other side from working backwards from the opening offer.
        rng = random.Random(seed)
        self.anchor = rng.uniform(0.70, 0.86)
        self.caution = rng.uniform(0.72, 0.95)
        self.stop = rng.uniform(*STOPS)
        self.pace = PATIENCE[mandate.style] * rng.uniform(0.9, 1.12)
        self.step = step_size(listing.asking_minor)

    # Pricing

    def _round(self, price: float) -> int:
        """Round in this person's favour."""
        units = price / self.step
        whole = math.floor(units) if self.role == "buyer" else math.ceil(units)
        return max(self.step, int(whole * self.step))

    def _clamp(self, price: float, package: Package) -> int:
        """Never cross the limit, even when rounding or an estimate says otherwise."""
        reserve = self.mandate.reservation(package)
        rounded = self._round(price)
        return min(rounded, reserve) if self.role == "buyer" else max(rounded, reserve)

    def _opening(self, package: Package) -> float:
        reserve = self.mandate.reservation(package)
        if self.role == "seller":
            return max(self.listing.asking_minor, reserve)
        return min(self.listing.asking_minor * self.anchor, reserve * self.caution)

    def _target(self, turn_index: int, package: Package, model: OpponentModel) -> float:
        opening = self._opening(package)
        reserve = self.mandate.reservation(package)
        progress = min(1.0, turn_index / max(1, self.own_turns - 1))
        price = opening + (reserve - opening) * self.stop * progress**self.pace
        if len(model.prices) >= 2:
            # Do not pay past the point where the other side probably already says yes.
            mean, spread = model.reservation()
            sign = 1 if self.role == "buyer" else -1
            likely = mean + sign * (0.6 + progress) * spread
            shift = model.value(package) - model.value(model.base or package)
            likely -= sign * shift
            price = min(price, likely) if self.role == "buyer" else max(price, likely)
        return price

    # Choosing what to talk about

    def _best_package(self, choices: list[Package], model: OpponentModel) -> Package:
        """The package with the most total value, given what each side seems to care about."""
        return max(
            choices,
            key=lambda p: (model.value(p) - self.mandate.shortfall(p), -choices.index(p)),
        )

    def _pair(self, main: Terms, choices: list[Package]) -> Terms | None:
        """Offer a second package that is about as good for us, at a price that shows why."""
        best, best_gap = None, 0
        for package in choices:
            if sum(package[i] != main.options[i] for i in package) != 1:
                continue
            gap = self.mandate.shortfall(main.options) - self.mandate.shortfall(package)
            if abs(gap) > abs(best_gap):
                best, best_gap = package, gap
        if best is None:
            return None
        sign = 1 if self.role == "buyer" else -1
        price = self._clamp(main.price_minor + sign * PASS_THROUGH * best_gap, best)
        if abs(price - main.price_minor) < self.step:
            return None
        return Terms(price_minor=price, options=best)

    # Deciding

    def decide(
        self,
        history: list[Move],
        shared: dict[str, list[str]],
        directive: Directive | None = None,
    ) -> Move:
        directive = directive or Directive()
        remark = directive.remark
        if directive.walk:
            return Move(role=self.role, action="walk", remark=remark)

        choices = [p for p in packages(shared) if self.mandate.allows(p)]
        if not choices:
            return Move(role=self.role, action="walk", remark=remark)

        model = OpponentModel(other(self.role), self.listing.asking_minor, self.own_turns)
        for move in history:
            if move.role != self.role:
                model.observe(move)
        mine = [m for m in history if m.role == self.role and m.action == "offer"]
        theirs = [m for m in history if m.role != self.role and m.action == "offer"]
        on_table = self._best_offer(theirs[-1] if theirs else None, shared)

        if directive.accept and on_table and self.mandate.surplus(on_table) >= 0:
            return Move(role=self.role, action="accept", terms=on_table, remark=remark)

        plan = self._plan(mine, choices, model, directive)
        if on_table and not directive.hold and directive.price_minor is None:
            surplus = self.mandate.surplus(on_table)
            last_turn = len(mine) >= self.own_turns - 1
            if surplus >= 0 and (surplus >= self.mandate.surplus(plan) or last_turn):
                return Move(role=self.role, action="accept", terms=on_table, remark=remark)
        if on_table and self._crosses(plan, on_table):
            return Move(role=self.role, action="accept", terms=on_table, remark=remark)

        alternative = None
        paired_before = any(m.alternative for m in mine)
        free_choice = not directive.hold and directive.price_minor is None and not directive.options
        if mine and not paired_before and free_choice:
            # Start from what they asked for, then show what a different package would be worth.
            asked = theirs[-1].terms.options if theirs else plan.options
            main = self._priced(mine, asked, model) if asked in choices else plan
            alternative = self._pair(main, choices)
            plan = main if alternative else plan
        return Move(
            role=self.role, action="offer", terms=plan, alternative=alternative, remark=remark
        )

    def menu(self, history: list[Move], shared: dict[str, list[str]]) -> dict[str, Move]:
        """Every tactic that is open right now, each already turned into a move inside the limits.

        A strategist, such as a language model, may only pick a name from this list. "steady" is
        what this engine would do on its own.
        """
        steady = self.decide(history, shared)
        found = {"steady": steady}
        mine = [m for m in history if m.role == self.role and m.action == "offer"]
        theirs = [m for m in history if m.role != self.role and m.action == "offer"]
        on_table = self._best_offer(theirs[-1] if theirs else None, shared)
        if on_table and self.mandate.surplus(on_table) >= 0:
            found["take"] = Move(role=self.role, action="accept", terms=on_table)
        if steady.action == "walk":
            return found
        if steady.action == "accept":
            # The engine is content, but asking once more may still pay off.
            if self._may_hold(mine, shared):
                found["hold"] = Move(role=self.role, action="offer", terms=mine[-1].terms)
            return found

        plan = steady.terms
        if mine:
            last = mine[-1].terms
            if self._may_hold(mine, shared):
                found["hold"] = Move(role=self.role, action="offer", terms=last)
            start = last.price_minor if last.options == plan.options else None
        else:
            # Before the first offer, a smaller step means opening further away.
            start = plan.price_minor * (0.88 if self.role == "buyer" else 1)
        if start is not None:
            for name, share in (("small", 0.4), ("big", 1.8)):
                price = self._clamp(start + (plan.price_minor - start) * share, plan.options)
                if mine:
                    price = self._no_retreat(price, plan.options, mine[-1].terms)
                terms = Terms(price_minor=price, options=plan.options)
                if on_table and self._crosses(terms, on_table):
                    continue  # "take" already covers it.
                if terms != plan and terms not in [m.terms for m in found.values()]:
                    found[name] = Move(role=self.role, action="offer", terms=terms)
        return found

    def _may_hold(self, mine: list[Move], shared: dict[str, list[str]]) -> bool:
        """Repeating an offer once is pressure. Repeating it again is a dull call."""
        if not mine or not self._stands(mine[-1].terms, shared):
            return False
        return len(mine) < 2 or mine[-1].terms != mine[-2].terms

    def _stands(self, terms: Terms, shared: dict[str, list[str]]) -> bool:
        """True if an earlier offer of ours could still be made today."""
        allowed = all(o in shared.get(i, []) for i, o in terms.options.items())
        return allowed and self.mandate.allows(terms.options) and self.mandate.surplus(terms) >= 0

    def _plan(
        self, mine: list[Move], choices: list[Package], model: OpponentModel, directive: Directive
    ) -> Terms:
        package = directive.options if directive.options in choices else None
        if package is None:
            package = self._best_package(choices, model) if mine or model.base else choices[0]
        if directive.price_minor is not None:
            reserve = self.mandate.reservation(package)
            pick = min if self.role == "buyer" else max
            return Terms(price_minor=pick(directive.price_minor, reserve), options=package)
        if directive.hold and mine and directive.options is None:
            # Options and limits can change mid-haggle, so check that the last offer still stands.
            last = mine[-1].terms
            if last.options in choices and self.mandate.surplus(last) >= 0:
                return last
        return self._priced(mine, package, model)

    def _priced(self, mine: list[Move], package: Package, model: OpponentModel) -> Terms:
        price = self._clamp(self._target(len(mine), package, model), package)
        if mine:
            price = self._no_retreat(price, package, mine[-1].terms)
        return Terms(price_minor=price, options=package)

    def _no_retreat(self, price: int, package: Package, last: Terms) -> int:
        """Never go backwards. A different package may cost more or less, but only by what the change is
        worth to our own person, so nobody hears an offer get worse for no reason."""
        if not self.mandate.allows(last.options):
            return price  # They have since ruled that package out.
        change = self.mandate.reservation(package) - self.mandate.reservation(last.options)
        bound = last.price_minor + change
        if package != last.options:
            # Round towards them, so that the step to a round number isn't a step back.
            units = bound / self.step
            bound = (math.ceil(units) if self.role == "buyer" else math.floor(units)) * self.step
        keep = max if self.role == "buyer" else min
        return self._limit(max(self.step, keep(price, bound)), package)

    def _limit(self, price: int, package: Package) -> int:
        reserve = self.mandate.reservation(package)
        return min(price, reserve) if self.role == "buyer" else max(price, reserve)

    def _best_offer(self, move: Move | None, shared: dict[str, list[str]]) -> Terms | None:
        """The better half of their latest offer, if we could take it at all."""
        if move is None:
            return None
        usable = [
            t
            for t in (move.terms, move.alternative)
            if t
            and self.mandate.allows(t.options)
            and all(o in shared.get(i, []) for i, o in t.options.items())
        ]
        return max(usable, key=self.mandate.surplus, default=None)

    def _crosses(self, plan: Terms, on_table: Terms) -> bool:
        """True when our own offer would be no better for us than what they already offered."""
        if plan.options != on_table.options or self.mandate.surplus(on_table) < 0:
            return False
        if self.role == "buyer":
            return plan.price_minor >= on_table.price_minor
        return plan.price_minor <= on_table.price_minor


def mediate(
    listing: Listing, buyer: Mandate, seller: Mandate, shared: dict[str, list[str]], seed: int
) -> Terms | None:
    """A neutral last proposal from the host when the agents run out of turns.

    Only the host can see both mandates. It proposes a price inside the overlap, or nothing. The
    price is drawn from the middle half of the overlap, so neither side can solve for the other's
    limit from it.
    """
    choices = [p for p in packages(shared) if buyer.allows(p) and seller.allows(p)]
    if not choices:
        return None
    best = max(choices, key=lambda p: buyer.reservation(p) - seller.reservation(p))
    low, high = seller.reservation(best), buyer.reservation(best)
    if low > high:
        return None
    high = ceiling(low, high, listing.asking_minor)
    return Terms(price_minor=fair_price(low, high, listing.asking_minor, seed), options=best)


def ceiling(low: int, high: int, asking_minor: int) -> int:
    """The top of a fair range. Being able to pay more than the asking price is no reason to."""
    return max(low, min(high, asking_minor))


def fair_price(low: int, high: int, asking_minor: int, seed: int) -> int:
    price = low + (high - low) * random.Random(seed).uniform(0.25, 0.75)
    step = step_size(asking_minor)
    return int(min(max(round(price / step) * step, low), high))
