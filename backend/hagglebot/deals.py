"""Ties a table, its people, payment, email and live room together."""

import asyncio
import hmac
import logging
import secrets
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from typing import Literal

from .advisor import Briefing
from .config import Settings
from .domain import Listing, Mandate, Role, dollars
from .leg import Timing
from .listen import Listener
from .llm import Model
from .mailer import ADDRESS, Mailer, compose
from .payments import Hold, PaymentError, Payments, SimulatedPayments, StripePayments
from .replay import turning_points
from .room import Room
from .samples import SAMPLES
from .speech import Speaker
from .store import Store
from .table import Table, TableError

log = logging.getLogger(__name__)
FINISHED = ("ACCEPTED", "PAID", "NO_DEAL", "CANCELLED")
MAX_DEALS_PER_DAY = 500
Payment = Literal["none", "test_card", "card"]


@dataclass
class Person:
    name: str = ""
    email: str = ""
    phone: str = ""
    # Opens this person's private page.
    token: str = field(default_factory=lambda: secrets.token_urlsafe(24))
    # Keyed in on the phone. Short, so guesses are limited per call and codes die with the deal.
    code: str = field(default_factory=lambda: f"{secrets.randbelow(900_000) + 100_000}")
    simulated: bool = False
    calls: int = 0


@dataclass
class Deal:
    id: str
    table: Table
    people: dict[Role, Person]
    practice: bool = False
    hold: Hold | None = None
    mail: dict[Role, str] = field(default_factory=dict)
    payment_problem: bool = False
    settled: bool = False
    created_at: float = field(default_factory=time.time)
    room: Room | None = None
    briefings: dict[Role, Briefing] = field(default_factory=dict)
    lines: list[dict] = field(default_factory=list)
    # One change at a time, so a double click cannot place two holds.
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)

    def dump(self) -> dict:
        return {
            "id": self.id,
            "table": self.table.dump(),
            "people": {r: asdict(p) for r, p in self.people.items()},
            "practice": self.practice,
            "hold": self.hold.dump() if self.hold else None,
            "mail": self.mail,
            "payment_problem": self.payment_problem,
            "settled": self.settled,
            "created_at": self.created_at,
            "lines": self.room.lines if self.room else self.lines,
        }

    @classmethod
    def load(cls, data: dict) -> "Deal":
        return cls(
            **{
                **data,
                "table": Table.load(data["table"]),
                "people": {r: Person(**p) for r, p in data["people"].items()},
                "hold": Hold(**data["hold"]) if data["hold"] else None,
            }
        )


class Deals:
    def __init__(
        self,
        settings: Settings,
        *,
        model: Model | None = None,
        payments: Payments | None = None,
        mailer: Mailer | None = None,
        store: Store | None = None,
        timing: Timing | None = None,
    ):
        self.settings = settings
        self.model = model or Model(settings)
        self.listener, self.speaker = Listener(self.model), Speaker(self.model)
        self.payments = payments or (
            StripePayments(settings.stripe_secret_key)
            if settings.stripe_secret_key
            else SimulatedPayments()
        )
        self.mailer = mailer or Mailer(settings)
        self.store = store or Store(settings.database_path)
        self.timing = timing or Timing()
        self.deals: dict[str, Deal] = {}
        self.watchers: dict[str, set[Callable[[], None]]] = {}
        # Set by the phone layer. Called when a hands-off person should hear the result.
        self.call_with_result: Callable | None = None
        self._tasks: set[asyncio.Task] = set()

    async def restore(self) -> None:
        """Reload deals after a restart. A haggle that was cut off is cancelled, not resumed."""
        for data in self.store.all():
            try:
                deal = Deal.load(data)
            except (TableError, ValueError, KeyError, TypeError):
                log.exception("skipping an unreadable deal")
                continue
            self.deals[deal.id] = deal
            if deal.table.status in ("NEGOTIATING", "PROPOSED"):
                deal.table.cancel("server restarted")
            if deal.table.status in FINISHED and not deal.settled:
                await self.settle(deal)

    # Creating and finding deals

    def create(self, listing: Listing, people: dict[Role, Person], practice=False) -> Deal:
        day_ago = time.time() - 86_400
        if sum(d.created_at > day_ago for d in self.deals.values()) >= MAX_DEALS_PER_DAY:
            raise TableError("too many deals today, please try again tomorrow")
        used = {p.code for d in self.deals.values() for p in d.people.values()}
        for person in people.values():
            while person.code in used:
                person.code = Person().code
            used.add(person.code)
        deal_id = secrets.token_urlsafe(9)
        deal = Deal(deal_id, Table(deal_id, listing), people, practice)
        self.deals[deal_id] = deal
        self.save(deal)
        return deal

    def create_practice(self, sample: str = "couch", name: str = "", email: str = "") -> Deal:
        listing, seller = SAMPLES[sample]()
        people: dict[Role, Person] = {
            "buyer": Person(name=name, email=email),
            "seller": Person(name="Simulated seller", simulated=True),
        }
        deal = self.create(listing, people, practice=True)
        deal.table.seat(seller)
        self.save(deal)
        return deal

    def by_token(self, token: str) -> tuple[Deal, Role] | None:
        return self._find("token", token)

    def by_code(self, code: str) -> tuple[Deal, Role] | None:
        found = self._find("code", code)
        return None if found and found[0].table.status in FINISHED else found

    def _find(self, attribute: str, value: str) -> tuple[Deal, Role] | None:
        for deal in self.deals.values():
            for role, person in deal.people.items():
                if not person.simulated and hmac.compare_digest(
                    getattr(person, attribute).encode(), value.encode()
                ):
                    return deal, role
        return None

    # Preparing

    async def seat(
        self,
        deal: Deal,
        mandate: Mandate,
        payment: Payment = "none",
        return_url: str = "",
    ) -> None:
        """Confirm one side's mandate. A buyer's hold is placed first, so a haggle that starts at
        once is already covered."""
        async with deal.lock:
            await self._seat(deal, mandate, payment, return_url)
        self.maybe_start(deal)

    async def _seat(self, deal: Deal, mandate: Mandate, payment: Payment, url: str) -> None:
        role = mandate.role
        mandate = mandate.model_copy(update={"name": deal.people[role].name})
        if role == "seller" and mandate.limit_minor > deal.table.listing.asking_minor:
            raise TableError("The least you'd accept can't be more than the asking price.")
        deal.table.check_seat(mandate)
        if role == "buyer":
            if deal.practice:
                payment = "test_card"
            await self._cover(deal, mandate.limit_minor, payment, url)
        deal.table.seat(mandate)
        self.changed(deal)

    async def _cover(self, deal: Deal, limit_minor: int, payment: Payment, url: str) -> None:
        """Make sure any card hold is large enough for the limit."""
        if deal.hold and deal.hold.status in ("HELD", "PENDING"):
            if limit_minor <= deal.hold.amount_minor:
                return
            raise TableError(
                f"Your card hold covers {dollars(deal.hold.amount_minor)}, "
                "so your limit can't be higher."
            )
        try:
            if payment == "test_card":
                deal.hold = await self.payments.demo_hold(deal.id, limit_minor)
            elif payment == "card":
                title = deal.table.listing.title
                deal.hold = await self.payments.hold(deal.id, limit_minor, title, url)
        except PaymentError:
            if not deal.practice:
                raise
            log.warning("practice deal %s goes ahead without a hold", deal.id)

    async def refresh_hold(self, deal: Deal) -> None:
        async with deal.lock:
            if deal.hold is None or deal.hold.status != "PENDING":
                return
            before = deal.hold.status
            deal.hold = await self.payments.refresh(deal.hold)
            if deal.hold.status != before:
                self.changed(deal)
        self.maybe_start(deal)

    def briefing(self, deal: Deal, role: Role) -> Briefing:
        if role not in deal.briefings:
            deal.briefings[role] = Briefing(
                deal.table.listing, role, self.listener, quick=deal.practice
            )
        return deal.briefings[role]

    # The live haggle

    def room(self, deal: Deal) -> Room:
        if deal.room is None:
            deal.room = Room(
                deal.table,
                self.listener,
                self.speaker,
                simulated={r for r, p in deal.people.items() if p.simulated},
                on_change=lambda event: self.changed(deal),
                settle=lambda: self.settle(deal),
                timing=self.timing,
            )
        return deal.room

    def maybe_start(self, deal: Deal) -> bool:
        """Start once both sides are briefed and everyone who must be on the line is there."""
        room = self.room(deal)
        waiting_for_card = deal.hold is not None and deal.hold.status == "PENDING"
        if deal.table.status != "DRAFT" or room.missing() or waiting_for_card:
            return room.task is not None
        if deal.hold:
            room.coaches["buyer"].cap = deal.hold.amount_minor
        task = room.start()
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return True

    # Closing

    async def settle(self, deal: Deal) -> str:
        """Charge or release the hold, then send the final email. Safe to call twice."""
        if deal.settled:
            return ""
        deal.settled = True
        table, note = deal.table, ""
        if table.status == "ACCEPTED":
            note = await self._charge(deal)
            await self._send_mail(deal)
            if "sent" in deal.mail.values():
                note += " The details are on their way by email."
            self._notify_by_phone(deal)
        elif deal.hold and deal.hold.status in ("HELD", "PENDING"):
            try:
                deal.hold = await self.payments.release(deal.hold)
            except PaymentError as error:
                # Stripe drops an unused hold by itself after about a week.
                log.warning("hold for %s was not released: %s", deal.id, error)
        self.changed(deal)
        return note.strip()

    async def _charge(self, deal: Deal) -> str:
        if deal.hold is None:
            return "Pay when you hand it over."
        table = deal.table
        price = table.terms.price_minor
        try:
            deal.hold = await self.payments.capture(
                deal.hold, price, f"capture-{deal.id}-{table.version}"
            )
            table.mark_paid(
                {
                    "provider": deal.hold.provider,
                    "receipt": deal.hold.id,
                    "amount_minor": deal.hold.captured_minor,
                }
            )
        except (PaymentError, TableError) as error:
            log.warning("charge for %s failed: %s", deal.id, error)
            deal.payment_problem = True
            return "The charge didn't go through, so please arrange payment directly."
        return "The payment went through in test mode, so no real money moved."

    async def _send_mail(self, deal: Deal) -> None:
        table = deal.table
        approvals = {r: a.method for r, a in table.approvals.items()}
        names = {r: p.name for r, p in deal.people.items()}
        for role, person in deal.people.items():
            if not person.email:
                continue
            message = compose(
                role,
                table.listing,
                table.terms,
                names,
                deal.hold,
                table.terms_digest,
                approvals,
                deal.payment_problem,
            )
            deal.mail[role] = await self.mailer.send(person.email, *message)

    def _notify_by_phone(self, deal: Deal) -> None:
        if self.call_with_result is None:
            return
        for role, person in deal.people.items():
            leg = deal.room.legs.get(role) if deal.room else None
            if person.phone and deal.table.mandates[role].auto_close and not (leg and leg.open):
                task = asyncio.create_task(self.call_with_result(deal, role))
                self._tasks.add(task)
                task.add_done_callback(self._tasks.discard)

    # Watching

    def save(self, deal: Deal) -> None:
        self.store.save(deal.id, deal.dump())

    def changed(self, deal: Deal) -> None:
        self.save(deal)
        for notify in list(self.watchers.get(deal.id, ())):
            notify()

    def view(self, deal: Deal, viewer: str = "public") -> dict:
        """What one viewer may see. The hold amount equals the buyer's limit, so only they see it."""
        table = deal.table
        room = deal.room
        connected = {
            r: bool(room and r in room.legs and room.legs[r].open) for r in ("buyer", "seller")
        }
        hold = deal.hold
        payment = {"status": hold.status, "provider": hold.provider} if hold else None
        if hold and viewer == "buyer":
            payment = hold.dump()
        view = {
            **table.view(viewer),
            "practice": deal.practice,
            "names": {r: p.name for r, p in deal.people.items()},
            "connected": connected,
            "paused": bool(room and room.whispering),
            "asking": bool(room and room.asking and table.status == "PROPOSED"),
            "lines": room.lines if room else deal.lines,
            "payment": payment,
            "mail": deal.mail.get(viewer),
            "replay": turning_points(table, viewer) if table.status in FINISHED else [],
            "reveal": self._reveal(deal) if viewer == "buyer" else None,
        }
        if viewer in deal.people:
            person = deal.people[viewer]
            view["me"] = {"name": person.name, "email": person.email, "code": person.code}
        return view

    @staticmethod
    def _reveal(deal: Deal) -> dict | None:
        """After practice, show the buyer both limits. Only a simulated seller is exposed."""
        table = deal.table
        if not deal.practice or table.status not in FINISHED or len(table.mandates) < 2:
            return None
        reveal = {r: m.limit_minor for r, m in table.mandates.items()}
        if table.terms:
            reveal |= {f"{r}_kept": m.surplus(table.terms) for r, m in table.mandates.items()}
        return reveal

    async def close(self) -> None:
        for task in list(self._tasks):
            task.cancel()
        await asyncio.gather(*self._tasks, return_exceptions=True)
        await self.model.close()
        self.store.close()


def valid_email(value: str) -> bool:
    return bool(ADDRESS.fullmatch(value))
