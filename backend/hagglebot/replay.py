"""The turning points of a finished haggle, in plain words.

Uses only what the viewer may already see: public moves for everyone, plus that person's own limit
and private instructions.
"""

from .domain import Role, describe_package, dollars, other
from .table import Table

DONE = ("ACCEPTED", "PAID")


def _steps(table: Table, role: Role) -> list[tuple[int, int]]:
    """(turn, how far they came) for each time a side improved its price for the same package."""
    found, last = [], None
    for turn, move in enumerate(table.history, 1):
        if move.role != role or move.action != "offer":
            continue
        if last and last.options == move.terms.options:
            gave = last.price_minor - move.terms.price_minor
            found.append((turn, gave if role == "seller" else -gave))
        last = move.terms
    return [(turn, gave) for turn, gave in found if gave > 0]


def _swaps(table: Table, side: dict[Role, str]) -> list[dict]:
    points = []
    for turn, move in enumerate(table.history, 1):
        if not move.alternative:
            continue
        gap = move.alternative.price_minor - move.terms.price_minor
        swap = describe_package(table.listing, move.alternative.options, move.terms.options)
        if gap:
            points.append(
                {
                    "turn": turn,
                    "text": f"{side[move.role]} put a price on a trade. Switching to {swap} moved "
                    f"the offer {'up' if gap > 0 else 'down'} by {dollars(abs(gap))}.",
                }
            )
    return points


def _whispers(table: Table, role: Role) -> list[dict]:
    """What each private instruction led to."""
    points, turn = [], 0
    pending = None
    for event in table.audit.visible(role):
        if event["action"] == "private_instruction" and event["actor"] == role:
            pending = event["details"]
        elif event["action"] == "move":
            turn += 1
            if event["actor"] != role or not pending:
                continue
            move, details, pending = table.history[turn - 1], pending, None
            if move.action == "accept":
                text = "You told your agent to take the offer, and it did."
            elif details.get("price_minor"):
                text = (
                    f"You named a price, and your agent offered {dollars(move.terms.price_minor)}."
                )
            elif details.get("hold"):
                text = "You told your agent to hold firm."
            elif details.get("options"):
                text = f"You suggested {describe_package(table.listing, details['options'])}."
            else:
                continue
            reply = table.history[turn] if turn < len(table.history) else None
            if reply and reply.action == "accept":
                text += " They took it."
            elif reply and reply.terms:
                before = next(
                    (m for m in reversed(table.history[: turn - 1]) if m.role == other(role)), None
                )
                if before and before.terms and before.terms.options == reply.terms.options:
                    moved = abs(before.terms.price_minor - reply.terms.price_minor)
                    text += f" They came back {dollars(moved)} closer." if moved else ""
            points.append({"turn": turn, "text": text})
    return points


def turning_points(table: Table, viewer: str) -> list[dict]:
    history = table.history
    offers = {
        r: next((m for m in history if m.role == r and m.terms), None) for r in ("buyer", "seller")
    }
    if not offers["buyer"] or not offers["seller"]:
        return []
    mine = viewer if viewer in table.mandates else None
    side: dict[Role, str] = {"buyer": "The buyer's agent", "seller": "The seller's agent"}
    if mine:
        side = {mine: "Your agent", other(mine): "Their agent"}
    if table.direct:
        side[table.direct] = "You" if mine == table.direct else f"The {table.direct}"

    gap = offers["seller"].terms.price_minor - offers["buyer"].terms.price_minor
    points = []
    if gap > 0:
        points.append({"turn": 2, "text": f"The first two offers were {dollars(gap)} apart."})
    for role in (other(mine),) if mine else ("seller", "buyer"):
        if steps := _steps(table, role):
            turn, gave = max(steps, key=lambda step: step[1])
            points.append(
                {"turn": turn, "text": f"{side[role]}'s biggest single move was {dollars(gave)}."}
            )
    points += _swaps(table, side)
    if mine:
        points += _whispers(table, mine)
    points.sort(key=lambda p: p["turn"])

    if table.status in DONE:
        end = len(history)
        if table.mediated:
            text = "The agents ran out of turns, and you both took the neutral suggestion."
            points.append({"turn": end, "text": text})
        if mine and not table.mandates[mine].direct:
            left = table.mandates[mine].surplus(table.terms)
            text = (
                f"You closed {dollars(left)} inside your limit."
                if left
                else "You closed right at your limit."
            )
            points.append({"turn": end, "text": text})
    return points
