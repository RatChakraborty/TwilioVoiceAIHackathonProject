"""Finding a match, in both directions.

A provider is left out when anything that can't be haggled doesn't fit: the trade, the area, the days or the
place. Everyone who is left gets a score out of 100:

    35  the job       how much of what they asked for the service mentions
    35  the price     full marks up to 20% under the budget, then falling to none at the top of the reach
    15  the choices   how many of the days and places they like the provider can do
    15  the record    finished orders against ones the provider cancelled, starting from an even guess

Results come in two groups: inside the budget, and just outside it. "Just outside" is a usual price up to 30% over
the budget, which is about as far as haggling closes. Dearer ones are only counted.

A provider's lowest price never plays a part, since the order would give it away. Providers who look for
customers never see a budget, and nothing they see changes with it.
"""

import re
from dataclasses import dataclass

from .services import TRADES, Request, Service, stems, total, useful_words

REACH = 1.3  # The usual price may be this much over the budget.
COMFORT = 0.8  # Below this share of the budget, cheaper is not better.


@dataclass(frozen=True)
class Record:
    finished: int = 0
    cancelled: int = 0

    @property
    def score(self) -> float:
        return (self.finished + 1) / (self.finished + 2 * self.cancelled + 2)


@dataclass(frozen=True)
class Match:
    score: int
    price_minor: int
    # How far the usual price is over the budget. Only the customer is told.
    over_minor: int
    why: list[str]
    # Must-haves that the service doesn't mention, so nobody assumes them.
    unsure: list[str]

    @property
    def group(self) -> str:
        return "close" if self.over_minor else "in_budget"


def _place(text: str) -> str:
    return re.sub(r"[^a-z0-9 ]", "", text.lower()).strip()


def serves(areas: list[str], area: str) -> bool:
    """Anyone can serve anywhere until they or the customer name a place."""
    wanted = _place(area)
    named = [_place(a) for a in areas]
    return not wanted or not named or any(a in wanted or wanted in a for a in named if a)


def _about(service: Service) -> set[str]:
    terms = [t for term in service.terms for t in (term.label, *term.options)]
    return stems(" ".join([service.title, service.about, *service.say, *terms]))


def fits(service: Service, request: Request) -> bool:
    """Whether the job itself is possible. Money plays no part here."""
    same_trade = service.trade == request.trade and service.trade
    shared_words = useful_words(request.need) & stems(service.title)
    if not (same_trade or (shared_words and not (service.trade and request.trade))):
        return False
    if request.when and not set(request.when) & set(service.when):
        return False
    places = set(service.where) & set(request.where or service.where)
    if not places:
        return False
    return "remote" in places or serves(service.areas, request.area)


def match(service: Service, request: Request, record: Record | None = None) -> Match | None:
    """How well a service fits a request, or None if it doesn't fit or is far too dear."""
    if not fits(service, request):
        return None
    record = record or Record()
    price, budget = total(service, service.price_minor, request), request.budget_minor
    if price > budget * REACH:
        return None
    asked = useful_words(" ".join([request.need, *request.must]))
    mentioned = asked & _about(service)
    job = 0.5 + 0.5 * len(mentioned) / len(asked) if asked else 1.0
    money = min(1.0, (REACH - price / budget) / (REACH - COMFORT))
    liked = [(request.when, service.when), (request.where, service.where)]
    choice = sum(len(set(w or o) & set(o)) / len(w or o) for w, o in liked) / 2
    score = 35 * job + 35 * money + 15 * choice + 15 * record.score

    unsure = [m for m in request.must if not useful_words(m) <= _about(service)]
    why = []
    if service.trade:
        why.append(TRADES[service.trade][0])
    if request.must and not unsure:
        why.append("Mentions everything you need")
    if record.finished:
        why.append(f"{record.finished} finished order{'s' if record.finished > 1 else ''}")
    return Match(round(score), price, max(0, price - budget), why, unsure)


def interest(service: Service, request: Request) -> int:
    """How well a customer's request suits a provider. The budget must not play a part."""
    asked = useful_words(" ".join([request.need, *request.must]))
    share = len(asked & _about(service)) / len(asked) if asked else 1.0
    days = len(set(request.when or service.when) & set(service.when)) / len(service.when)
    return round(70 * share + 30 * days)
