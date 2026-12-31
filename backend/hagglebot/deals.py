"""Ties a table, its people, payment, email and live room together."""

import asyncio
import contextlib
import hmac
import logging
import secrets
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from typing import Literal

from .advisor import Briefing
from .config import Settings
from .domain import Listing, Mandate, Role, dollars, other, speaks_for_self
from .handoff import Handoff, HandoffError
from .leg import Timing
from .listen import Listener
from .llm import Model
from .local_model import LocalModel
from .mailer import ADDRESS, Mailer, compose, compose_closing, notice
from .market import Marketplace
from .outside import Outside
from .payments import Hold, PaymentError, Payments, SimulatedPayments, StripePayments
from .people import Person, new_code
from .points import problem
from .replay import turning_points
from .room import Room
from .samples import SAMPLES
from .speech import Speaker
from .store import Store
from .strategy import Strategist
from .table import Table, TableError

log = logging.getLogger(__name__)
FINISHED = ("ACCEPTED", "PAID", "NO_DEAL", "CANCELLED")
MAX_DEALS_PER_DAY = 500
Payment = Literal["none", "test_card", "card"]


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
    handoff: Handoff | None = None
    created_at: float = field(default_factory=time.time)
    room: Room | None = None
    briefings: dict[Role, Briefing] = field(default_factory=dict)
    lines: list[dict] = field(default_factory=list)
    # The two marketplace profiles behind this deal, if it came from there.
    customer_id: str = ""
    provider_id: str = ""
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
            "handoff": asdict(self.handoff) if self.handoff else None,
            "created_at": self.created_at,
            "lines": self.room.lines if self.room else self.lines,
            "customer_id": self.customer_id,
            "provider_id": self.provider_id,
        }

    @classmethod
    def load(cls, data: dict) -> "Deal":
        return cls(
            **{
                **data,
                "table": Table.load(data["table"]),
                "people": {r: Person(**p) for r, p in data["people"].items()},
                "hold": Hold(**data["hold"]) if data["hold"] else None,
                "handoff": Handoff(**data["handoff"]) if data.get("handoff") else None,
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
        outside: Outside | None = None,
    ):
        self.settings = settings
        self.model = model or Model(settings)
        self.local = LocalModel(settings.local_model_path, settings.local_model_threads)
        self.listener = Listener(self.model, self.local)
        self.speaker = Speaker(self.model, self.local)
        self.strategist = Strategist(self.local)
        self.payments = payments or (
            StripePayments(settings.stripe_secret_key, allow_live=settings.live_payments)
            if settings.stripe_secret_key
            else SimulatedPayments()
        )
        self.simulated = SimulatedPayments()
        self.mailer = mailer or Mailer(settings)
        self.store = store or Store(settings.database_path)
        self.timing = timing or Timing()
        self.deals: dict[str, Deal] = {}
        self.watchers: dict[str, set[Callable[[], None]]] = {}
        # Set by the phone layer. Called when a hands-off person should hear the result.
        self.call_with_result: Callable | None = None
        # The same, for someone who wants to be on the line when a marketplace match comes in.
        self.call_to_join: Callable | None = None
        # Set by the phone layer too. Gives a one-time ticket for putting a caller through to a business.
        self.connect_to: Callable | None = None
        self.outside = outside or Outside(settings)
        self._tasks: set[asyncio.Task] = set()
        # Haggles that are running, and the ones that are ready and wait for a free table.
        self.live: set[str] = set()
        self.queue: list[Deal] = []
        self._waits: dict[str, asyncio.Task] = {}
        self.market = Marketplace(self)

    async def restore(self) -> None:
        """Reload deals after a restart. A haggle that was cut off is cancelled, not resumed."""
        self.market.restore()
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
        for person in people.values():
            self._new_code(person, {p.code for p in people.values() if p is not person})
        deal_id = secrets.token_urlsafe(9)
        deal = Deal(deal_id, Table(deal_id, listing), people, practice)
        self.deals[deal_id] = deal
        self.save(deal)
        return deal

    def _new_code(self, person: Person, taken: set[str]) -> None:
        used = taken | self.codes(person)
        while person.code in used:
            person.code = new_code()

    def codes(self, person: Person | None = None) -> set[str]:
        """Every call code in use, apart from this person's own."""
        people = [p for d in self.deals.values() for p in d.people.values()]
        people += [p.person for p in self.market.profiles.values()]
        return {p.code for p in people if p is not person}

    def claim(self, deal: Deal, role: Role) -> str:
        """Swap an invitation for a link and a call code that only this person knows."""
        person = deal.people[role]
        if not person.invited:
            raise TableError("This link is already yours alone.")
        fresh = Person()
        person.token, person.code, person.invited = fresh.token, fresh.code, False
        self._new_code(person, set())
        self.changed(deal)
        return person.token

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
        """A deal that can still be haggled over, or an agreed order that isn't done yet."""
        found = self._find("code", code)
        over = found and found[0].table.status in FINISHED and not self._open(found[0])
        return None if over else found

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
        await self.seat_only(deal, mandate, payment, return_url)
        self.maybe_start(deal)

    async def seat_only(
        self, deal: Deal, mandate: Mandate, payment: Payment = "none", return_url: str = ""
    ) -> None:
        """The same, for a caller who should be on the line before the haggle starts."""
        async with deal.lock:
            await self._seat(deal, mandate, payment, return_url)

    async def _seat(self, deal: Deal, mandate: Mandate, payment: Payment, url: str) -> None:
        role = mandate.role
        mandate = mandate.model_copy(update={"name": deal.people[role].name})
        for point in mandate.say:
            if why := problem(point, mandate.limit_minor):
                raise TableError(f'I can\'t say "{point}", because {why}.')
        if role == "seller" and mandate.limit_minor > deal.table.listing.asking_minor:
            raise TableError("The least you'd accept can't be more than the asking price.")
        deal.table.check_seat(mandate)
        if role == "buyer":
            if deal.practice:
                payment = "test_card"
            await self._cover(deal, mandate.limit_minor, payment, url)
        deal.table.seat(mandate)
        self.changed(deal)

    async def seat_direct(self, deal: Deal, role: Role) -> None:
        """This person does the talking and has no agent, so there's no limit or card hold to set up."""
        async with deal.lock:
            deal.table.seat(speaks_for_self(deal.table.listing, role, deal.people[role].name))
            self.changed(deal)
        self.maybe_start(deal)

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
                deal.hold = await self.provider(deal).demo_hold(deal.id, limit_minor)
            elif payment == "card":
                deal.hold = None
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
            deal.hold = await self.provider(deal).refresh(deal.hold)
            if deal.hold.status != before:
                self.changed(deal)
            if deal.table.status == "ACCEPTED":
                await self._finish_late_payment(deal)
        self.maybe_start(deal)

    def provider(self, deal: Deal) -> Payments:
        """Practice never touches real money, and a hold stays with whoever placed it."""
        if deal.hold:
            return self.simulated if deal.hold.provider == "simulated" else self.payments
        return self.simulated if deal.practice and self.payments.live else self.payments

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
                # After a marketplace haggle the call goes on, to the next provider or the order's code.
                keep_on_line={"buyer"} if deal.customer_id else set(),
                on_change=lambda event: self.changed(deal),
                settle=lambda: self.settle(deal),
                timing=self.timing,
                strategist=self.strategist,
            )
        return deal.room

    def maybe_start(self, deal: Deal) -> bool:
        """Start once both sides are briefed and everyone who must be on the line is there.

        When every table is taken the haggle queues, and the callers hear where they stand. Returns True if
        it's running or queued.
        """
        room = self.room(deal)
        waiting_for_card = deal.hold is not None and deal.hold.status == "PENDING"
        if deal.table.status != "DRAFT" or room.missing() or waiting_for_card:
            return room.task is not None
        if deal not in self.queue:
            if len(self.live) < self.settings.tables and not self.queue:
                self._start(deal)
                return True
            self.queue.append(deal)
            self.changed(deal)
        if room.open_legs:
            # Someone who joins a haggle that's already waiting hears where it stands too.
            if waiting := self._waits.get(deal.id):
                waiting.cancel()
            self._waits[deal.id] = asyncio.create_task(self._wait_for_table(deal))
            self.keep(self._waits[deal.id])
        return True

    def keep(self, task: asyncio.Task) -> None:
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    def _start(self, deal: Deal) -> None:
        room = self.room(deal)
        if deal.hold:
            room.coaches["buyer"].cap = deal.hold.amount_minor
        self.live.add(deal.id)
        task = room.start()
        self.keep(task)

        def finished(_: asyncio.Task) -> None:
            self.live.discard(deal.id)
            self._next()
            if deal.customer_id:
                self.keep(asyncio.create_task(self.market.finished(deal)))

        task.add_done_callback(finished)

    def _next(self) -> None:
        """Give free tables to whoever has waited longest and is still there."""
        while self.queue and len(self.live) < self.settings.tables:
            deal = self.queue.pop(0)
            if deal.table.status == "DRAFT" and not self.room(deal).missing():
                self._start(deal)
        for deal in self.queue:
            self.changed(deal)

    def place(self, deal: Deal) -> int | None:
        """1 for the haggle that starts next, or None if it isn't waiting."""
        return self.queue.index(deal) + 1 if deal in self.queue else None

    @property
    def full(self) -> bool:
        """True when a new caller would wait too long to be worth letting in."""
        return len(self.queue) >= 2 * self.settings.tables

    async def _wait_for_table(self, deal: Deal) -> None:
        """Tell queued callers where they stand, and let them go kindly if it takes too long."""
        room = self.room(deal)

        async def tell(text: str) -> None:
            await asyncio.gather(*(leg.tell(text) for leg in room.open_legs))

        checks = 3
        for _ in range(checks):
            place = self.place(deal)
            if place is None or not room.open_legs:
                return  # It started, or nobody is holding a phone.
            ahead = "1 haggle is" if place == 2 else f"{(place or 1) - 1} haggles are"
            await tell(
                "Every table is busy right now. Stay on the line, and you're next."
                if place == 1
                else f"Every table is busy right now. Stay on the line. {ahead} ahead of yours."
            )
            await asyncio.sleep(self.timing.queue_seconds / checks)
        if self.place(deal) is None:
            return
        self.queue.remove(deal)
        self.changed(deal)
        await tell(
            "Sorry, it's still busy. I've kept your brief, so call back in a few minutes and we'll "
            "start right away."
        )
        for leg in room.open_legs:
            await leg.hang_up()

    # Closing

    async def settle(self, deal: Deal) -> str:
        """Charge or release the hold, then send the final email. Safe to call twice."""
        if deal.settled:
            return ""
        deal.settled = True
        table, note = deal.table, ""
        if table.status == "ACCEPTED":
            deal.handoff = Handoff(agreed_at=time.time())
            note = await self._charge(deal)
            await self._send_mail(deal)
            if "sent" in deal.mail.values():
                note += " The details are on their way by email."
            self._notify_by_phone(deal)
        elif deal.hold and deal.hold.status in ("HELD", "PENDING"):
            try:
                deal.hold = await self.provider(deal).release(deal.hold)
            except PaymentError as error:
                # Stripe drops an unused hold by itself after about a week.
                log.warning("hold for %s was not released: %s", deal.id, error)
        self.changed(deal)
        return note.strip()

    async def _charge(self, deal: Deal) -> str:
        table = deal.table
        price = table.terms.price_minor
        if deal.hold is None and deal.practice and table.direct == "buyer":
            with contextlib.suppress(PaymentError):
                deal.hold = await self.simulated.demo_hold(deal.id, price)
        if deal.hold is None:
            service = table.listing.kind == "service"
            return (
                "Pay on your page or when the job's done."
                if service
                else "Pay when you hand it over."
            )
        try:
            deal.hold = await self.provider(deal).capture(
                deal.hold, price, f"capture-{deal.hold.id}-{table.version}"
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
        deal.payment_problem = False
        if deal.hold.provider == "stripe":
            return "The payment went through."
        return "The payment went through in test mode, so no real money moved."

    async def _send_mail(self, deal: Deal) -> None:
        table = deal.table
        approvals = {r: a.method for r, a in table.approvals.items()}
        names = {r: p.name for r, p in deal.people.items()}
        service = table.listing.kind == "service"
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
                deal.handoff.code if deal.handoff else "",
                contact=deal.people[other(role)].contact if service else "",
                order_code=person.code,
                page=self.page_of(deal, role),
            )
            deal.mail[role] = await self.mailer.send(person.email, *message)

    # After the deal

    async def pay_now(self, deal: Deal, payment: Payment, return_url: str) -> None:
        """Pay for an agreed deal that was never charged, or whose charge failed."""
        async with deal.lock:
            if deal.table.status != "ACCEPTED" or not self._open(deal):
                raise TableError("There is nothing to pay on this deal.")
            if deal.hold and deal.hold.status == "PENDING" and deal.settled:
                deal.hold = await self.provider(deal).refresh(deal.hold)
            if not (deal.hold and deal.hold.status in ("HELD", "PENDING")):
                deal.hold = None
                price, title = deal.table.terms.price_minor, deal.table.listing.title
                # A new attempt needs its own key, or the provider repeats the failed one.
                attempt = f"{deal.id}-{secrets.token_hex(3)}"
                payments = self.provider(deal)
                deal.hold = (
                    await payments.demo_hold(attempt, price)
                    if payment == "test_card"
                    else await payments.hold(attempt, price, title, return_url)
                )
            await self._finish_late_payment(deal)
        self.changed(deal)

    async def _finish_late_payment(self, deal: Deal) -> None:
        if deal.hold and deal.hold.status == "HELD" and self._open(deal):
            await self._charge(deal)
            if deal.table.status == "PAID":
                await self._send_mail(deal)
            self.changed(deal)

    @staticmethod
    def _open(deal: Deal) -> bool:
        return bool(deal.handoff and deal.handoff.open)

    def _after_deal(self, deal: Deal) -> Handoff:
        if deal.handoff is None:
            raise HandoffError("There is no agreed deal yet.")
        return deal.handoff

    async def confirm_handoff(self, deal: Deal, role: Role, code: str = "") -> None:
        async with deal.lock:
            try:
                handoff = self._after_deal(deal)
                if role == "seller" and deal.people["buyer"].simulated:
                    code = handoff.code  # Nobody is there to read it out.
                handoff.confirm(role, code)
            finally:
                self.save(deal)
            deal.table.audit.add("handed_over", role)
            await self._pay_out(deal)
            await self._send_closing_mail(deal)
        self.changed(deal)

    async def report_problem(self, deal: Deal, note: str) -> None:
        async with deal.lock:
            self._after_deal(deal).report(note)
            deal.table.audit.add("problem_reported", "buyer")
        if deal.people["seller"].simulated and deal.table.status == "PAID":
            await self.refund(deal)  # Nobody is there to answer, so the money goes straight back.
        self.changed(deal)

    async def refund(self, deal: Deal) -> None:
        """The seller gives the money back, which also ends the deal."""
        if deal.table.status != "PAID":
            self._after_deal(deal)
            raise HandoffError("Nothing was charged, so there is nothing to refund.")
        await self.cancel_order(deal, "seller")

    async def cancel_order(self, deal: Deal, role: Role, reason: str = "") -> str:
        """Either side calls off an agreed deal. Returns "cancelled", or "asked" if the other side
        has to agree first."""
        async with deal.lock:
            handoff = self._after_deal(deal)
            handoff.check_refund()
            paid = deal.table.status == "PAID"
            asks = not handoff.free_to_cancel(role, paid, deal.table.listing.cancel_hours)
            if asks and not deal.people["seller"].simulated:
                handoff.ask_to_cancel(reason)
                deal.table.audit.add("cancel_asked", role)
                await self._tell_seller_of_ask(deal, reason)
            else:
                await self._undo(deal, role, reason)
        self.changed(deal)
        return handoff.outcome

    async def answer_cancel(self, deal: Deal, agree: bool) -> None:
        """The seller's answer to a buyer who asked to cancel after the free period."""
        async with deal.lock:
            handoff = self._after_deal(deal)
            handoff.check_refund()
            if not handoff.cancel_asked:
                raise HandoffError("Nobody has asked to cancel this.")
            if agree:
                await self._undo(deal, "buyer", handoff.cancel_reason)
            else:
                handoff.cancel_asked, handoff.cancel_refused = False, True
                deal.table.audit.add("cancel_refused", "seller")
                buyer = deal.people["buyer"]
                if buyer.email:
                    title = deal.table.listing.title
                    rows = [("Your page", self.page_of(deal, "buyer"))]
                    words = notice(f"Not cancelled: {title}", "The order still stands.", rows)
                    await self.mailer.send(buyer.email, *words)
        self.changed(deal)

    async def _undo(self, deal: Deal, role: Role, reason: str) -> None:
        """Give back whatever was taken, once. If that fails nothing changes and it can be tried again."""
        payments, hold = self.provider(deal), deal.hold
        if hold and hold.status in ("HELD", "PENDING"):
            # A charge that looked like it failed may have gone through, so ask first.
            hold = await payments.refresh(hold)
        if hold and hold.status in ("HELD", "PENDING"):
            hold = await payments.release(hold)
        refunded = bool(hold and hold.status == "CAPTURED")
        if refunded:
            hold = await payments.refund(hold, f"refund-{deal.id}")
            deal.table.audit.add("refunded", role, amount_minor=hold.captured_minor)
        deal.hold = hold
        deal.handoff.cancel(role, reason, refunded)
        deal.table.audit.add("order_cancelled", role)
        await self._send_closing_mail(deal)

    async def _tell_seller_of_ask(self, deal: Deal, reason: str) -> None:
        seller = deal.people["seller"]
        if seller.email:
            rows = [("Reason", reason)] if reason else []
            rows += [("Answer here", self.page_of(deal, "seller"))]
            rows += [("Or call", f"Key in {seller.code}.")]
            title = deal.table.listing.title
            intro = "The customer asked to cancel. It's refunded only if you agree."
            await self.mailer.send(seller.email, *notice(f"Cancel {title}?", intro, rows))

    def page_of(self, deal: Deal, role: Role) -> str:
        return f"{self.settings.public_url}/#/me/{deal.people[role].token}"

    async def payout_account(self, deal: Deal, return_url: str) -> str | None:
        """Set up or check the seller's payout account. Returns a page to visit, if needed."""
        async with deal.lock:
            seller = deal.people["seller"]
            account = await self.provider(deal).seller_account(
                seller.account_id, return_url, f"account-{deal.id}"
            )
            seller.account_id, seller.account_ready = account.id, account.ready
            if account.ready and deal.handoff and deal.handoff.state == "COMPLETE":
                await self._pay_out(deal)
        self.changed(deal)
        return account.url

    async def _pay_out(self, deal: Deal) -> None:
        """Pay the seller once. If it can't happen yet, the seller's page offers to try again."""
        handoff, seller = deal.handoff, deal.people["seller"]
        ready = seller.account_ready and not seller.simulated
        if handoff.payout_id or not ready or deal.table.status != "PAID":
            return
        try:
            payout = await self.provider(deal).pay_out(
                deal.hold, seller.account_id, f"payout-{deal.id}"
            )
        except PaymentError as error:
            log.warning("payout for %s did not go through: %s", deal.id, error)
            return
        handoff.payout_id, handoff.payout_minor = payout.id, payout.amount_minor
        handoff.fee_minor = payout.fee_minor
        deal.table.audit.add("paid_out", "host", "seller", amount_minor=payout.amount_minor)

    async def _send_closing_mail(self, deal: Deal) -> None:
        for role, person in deal.people.items():
            if person.email:
                message = compose_closing(
                    role,
                    deal.table.listing,
                    deal.table.terms,
                    deal.hold,
                    deal.handoff,
                )
                await self.mailer.send(person.email, *message)

    def by_payment(self, payment_id: str) -> Deal | None:
        return next((d for d in self.deals.values() if d.hold and d.hold.id == payment_id), None)

    def _notify_by_phone(self, deal: Deal) -> None:
        if self.call_with_result is None:
            return
        for role, person in deal.people.items():
            leg = deal.room.legs.get(role) if deal.room else None
            if (
                person.may_call
                and person.phone
                and deal.table.mandates[role].auto_close
                and not (leg and leg.open)
            ):
                task = asyncio.create_task(self.call_with_result(deal, role))
                self._tasks.add(task)
                task.add_done_callback(self._tasks.discard)

    def stop_calls(self, number: str) -> None:
        """Someone asked us not to call them. This covers every deal and profile with that number."""
        for deal in self.deals.values():
            for person in deal.people.values():
                if person.phone == number and person.may_call:
                    person.may_call = False
                    self.save(deal)
        for profile in self.market.profiles.values():
            if profile.person.phone == number and profile.person.may_call:
                profile.person.may_call = False
                self.market.save(profile)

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
            "queue": self.place(deal),
            "names": {r: p.name for r, p in deal.people.items()},
            "connected": connected,
            "paused": bool(room and room.whispering),
            "asking": bool(room and room.asking and table.status == "PROPOSED"),
            "lines": room.lines if room else deal.lines,
            "payment": payment,
            "mail": deal.mail.get(viewer),
            "handoff": deal.handoff.view(viewer) if deal.handoff else None,
            "replay": turning_points(table, viewer) if table.status in FINISHED else [],
            "reveal": self._reveal(deal) if viewer == "buyer" else None,
            "market": bool(deal.customer_id),
            "with_sample": viewer in deal.people and deal.people[other(viewer)].simulated,
        }
        if viewer in deal.people and deal.handoff and table.listing.kind == "service":
            view["contact"] = deal.people[other(viewer)].contact
        if viewer in deal.people:
            person = deal.people[viewer]
            view["can_cancel"] = bool(self._open(deal)) and (
                "now"
                if deal.handoff.free_to_cancel(
                    viewer, table.status == "PAID", table.listing.cancel_hours
                )
                else "ask"
            )
            view["me"] = {
                "name": person.name,
                "email": person.email,
                "code": person.code,
                "invited": person.invited,
                "payout_ready": person.account_ready,
                # Their own marketplace page, to go back to the search.
                "profile": self.market.link(deal, viewer),
            }
        return view

    @staticmethod
    def _reveal(deal: Deal) -> dict | None:
        """After practice, show the buyer both limits. Only a simulated seller is exposed."""
        table = deal.table
        if not deal.practice or table.status not in FINISHED or len(table.mandates) < 2:
            return None
        # Someone who did their own talking never set a limit.
        limits = {r: m for r, m in table.mandates.items() if not m.direct}
        reveal = {r: m.limit_minor for r, m in limits.items()}
        if table.terms:
            reveal |= {f"{r}_kept": m.surplus(table.terms) for r, m in limits.items()}
        return reveal

    async def close(self) -> None:
        self.queue.clear()
        for task in list(self._tasks):
            task.cancel()
        await asyncio.gather(*self._tasks, return_exceptions=True)
        await self.model.close()
        await self.outside.close()
        self.store.close()


def valid_email(value: str) -> bool:
    return bool(ADDRESS.fullmatch(value))
