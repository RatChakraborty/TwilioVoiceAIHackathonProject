"""What an agent can infer about the other side from the offers alone.

Two things are learned. A Bayesian grid tracks where the other side probably stops, assuming they
concede from their opening offer toward an unknown walk-away price at an unknown pace. Paired
offers reveal how much each option is worth to them, because both halves of a pair are priced to
be roughly equal for the side making it.
"""

import math

from .domain import Move, Package, Role

GRID = 60
PACES = (0.7, 1.0, 1.7, 2.8)
NOISE = 0.035


class OpponentModel:
    def __init__(self, role: Role, asking_minor: int, turns: int):
        """`role` is the side being modelled and `turns` is how many offers it can make."""
        self.role = role
        self.asking = asking_minor
        self.turns = max(2, turns)
        low, high = (0.3, 1.0) if role == "seller" else (0.4, 1.15)
        self.grid = [asking_minor * (low + (high - low) * i / (GRID - 1)) for i in range(GRID)]
        self.weights = {(r, p): 1.0 for r in self.grid for p in PACES}
        self.prices: list[float] = []
        # Estimated extra value to them of an option relative to the alternatives seen.
        self.values: dict[tuple[str, str], float] = {}
        self.base: Package | None = None

    def value(self, package: Package) -> float:
        return sum(self.values.get(item, 0.0) for item in package.items())

    def observe(self, move: Move) -> None:
        if move.action != "offer" or move.terms is None:
            return
        if move.alternative:
            self._learn_tradeoff(move)
        if self.base is None:
            self.base = dict(move.terms.options)
        # Remove the part of the price that is explained by the package.
        sign = 1 if self.role == "seller" else -1
        shift = self.value(move.terms.options) - self.value(self.base)
        self._update(move.terms.price_minor + sign * shift)

    def _learn_tradeoff(self, move: Move) -> None:
        a, b = move.terms, move.alternative
        changed = [i for i in a.options if a.options[i] != b.options.get(i)]
        if not changed:
            return
        # A seller who drops the price for package b likes b more. A buyer who raises it does too.
        gain = a.price_minor - b.price_minor
        if self.role == "buyer":
            gain = -gain
        for issue in changed:
            base = self.values.get((issue, a.options[issue]), 0.0)
            self.values[(issue, b.options[issue])] = base + gain / len(changed)

    def _update(self, price: float) -> None:
        self.prices.append(price)
        step = len(self.prices) - 1
        if step == 0:
            return
        opening = self.prices[0]
        progress = min(1.0, step / (self.turns - 1))
        spread = NOISE * self.asking
        for (reserve, pace), weight in self.weights.items():
            expected = opening + (reserve - opening) * progress**pace
            error = (price - expected) / spread
            # The floor keeps one odd offer from ruling a hypothesis out for good.
            self.weights[(reserve, pace)] = weight * (math.exp(-0.5 * error * error) + 1e-4)
        total = sum(self.weights.values())
        self.weights = {k: w / total for k, w in self.weights.items()}

    def reservation(self) -> tuple[float, float]:
        """Mean and standard deviation of their walk-away price for their opening package."""
        total = sum(self.weights.values())
        mean = sum(r * w for (r, _), w in self.weights.items()) / total
        variance = sum((r - mean) ** 2 * w for (r, _), w in self.weights.items()) / total
        return mean, math.sqrt(variance)
