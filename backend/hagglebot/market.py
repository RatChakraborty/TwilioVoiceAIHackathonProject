"""One buyer's agent haggling with several sellers at once. The sellers are simulated.

All tables move together. When one seller agrees, the agent has to beat that deal everywhere else,
so its limit at the other tables tightens by what it already gained. It never mentions the other
sellers. Nothing is bought until the person picks one deal, and only one can be taken.
"""

import secrets
import time
from dataclasses import dataclass, field

from .domain import Listing, Mandate
from .samples import HANDOFF, PICKUP
from .speech import template
from .table import Table, TableError

SELLERS = [
    {
        "title": "Grey three-seat couch",
        "description": "Two years old, no stains.",
        "asking": 25_000,
        "limit": 18_500,
        "style": "charming",
        "tonight": 2_500,
        "collect": 3_000,
    },
    {
        "title": "Green velvet couch",
        "description": "One owner, small mark on the left arm.",
        "asking": 23_500,
        "limit": 19_500,
        "style": "friendly",
        "tonight": 0,
        "collect": 1_500,
    },
    {
        "title": "Brown leather couch",
        "description": "Five years old, soft and worn in.",
        "asking": 28_000,
        "limit": 17_500,
        "style": "tough",
        "tonight": 4_000,
        "collect": 2_000,
    },
]
KEEP_SECONDS = 3_600


def _seat(index: int, buyer: Mandate) -> Table:
    seller = SELLERS[index]
    listing = Listing(
        title=seller["title"],
        description=seller["description"],
        asking_minor=seller["asking"],
        issues=[PICKUP, HANDOFF],
    )
    table = Table(secrets.token_urlsafe(9), listing, seed=index)
    table.seat(buyer)
    table.seat(
        Mandate(
            role="seller",
            name="Simulated seller",
            limit_minor=seller["limit"],
            values={
                "pickup": {"saturday": 0, "tonight": seller["tonight"]},
                "handoff": {"collect": seller["collect"], "deliver": 0},
            },
            style=seller["style"],
            auto_close=True,
        )
    )
    table.start()
    return table


@dataclass
class Market:
    buyer: Mandate
    name: str = ""
    email: str = ""
    id: str = field(default_factory=lambda: secrets.token_urlsafe(18))
    created_at: float = field(default_factory=time.time)
    tables: list[Table] = field(default_factory=list)
    steps: list[dict] = field(default_factory=list)
    taken: bool = False

    def run(self) -> "Market":
        # The person has not chosen yet, so no table may close by itself.
        self.buyer = self.buyer.model_copy(update={"auto_close": False})
        self.tables = [_seat(i, self.buyer) for i in range(len(SELLERS))]
        gained = 0
        while running := [t for t in self.tables if t.status == "NEGOTIATING"]:
            for table in running:
                if gained:
                    self._tighten(table, gained)
                move = table.plan()
                style = table.mandates[move.role].style
                line = template(table.listing, move, style, table.history, table.seed)
                table.commit(move)
                self.steps.append(
                    {
                        "seller": table.deal_id,
                        "role": move.role,
                        "price_minor": move.terms.price_minor if move.terms else None,
                        "text": line,
                    }
                )
                if table.status == "PROPOSED":
                    gained = max(gained, self.buyer.surplus(table.terms))
        return self

    def _tighten(self, table: Table, gained: int) -> None:
        limit = max(100, self.buyer.limit_minor - gained)
        if limit >= table.mandates["buyer"].limit_minor:
            return
        try:
            table.revise(self.buyer.model_copy(update={"limit_minor": limit}))
        except TableError:
            pass  # Our last offer there still stands, so keep to it for one more turn.

    @property
    def best(self) -> Table | None:
        agreed = [t for t in self.tables if t.status == "PROPOSED"]
        return max(agreed, key=lambda t: self.buyer.surplus(t.terms), default=None)

    def take(self, table_id: str) -> Table:
        """The one deal the person chose, with their own limit put back."""
        table = next((t for t in self.tables if t.deal_id == table_id), None)
        if self.taken or table is None or table.status != "PROPOSED":
            raise TableError("That deal isn't available any more.")
        self.taken = True
        table.restore_mandate(self.buyer)
        return table

    def finish(self, table: Table) -> None:
        """Turn the other sellers down once the chosen deal is safely closed."""
        for other in self.tables:
            if other is not table and other.status == "PROPOSED":
                other.decline("buyer")

    def view(self) -> dict:
        return {
            "id": self.id,
            "best": self.best.deal_id if self.best else None,
            "steps": self.steps,
            "sellers": [
                {
                    "id": t.deal_id,
                    "simulated": True,
                    "title": t.listing.title,
                    "description": t.listing.description,
                    "asking_minor": t.listing.asking_minor,
                    "terms": t.terms.model_dump() if t.terms else None,
                    "package": self._package(t),
                }
                for t in self.tables
            ],
        }

    @staticmethod
    def _package(table: Table) -> str:
        if not table.terms:
            return ""
        return ", ".join(i.option(table.terms.options[i.id]).phrase for i in table.listing.issues)
