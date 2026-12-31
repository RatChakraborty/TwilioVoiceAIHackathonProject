"""One phone call from hello to goodbye: find the deal, take the brief, join the live room."""

import asyncio
import logging
import re

from .deals import FINISHED, Deal, Deals
from .desk import SEEKS, CustomerForm, ProviderForm, side_of
from .domain import Role
from .leg import NUMBER, Leg, Send
from .money import UNITS
from .people import Profile
from .table import TableError
from .visit import Visit

log = logging.getLogger(__name__)

STOP_CALLS = re.compile(
    r"\b(?:stop|quit|don't|do not|never) (?:calling|call|phoning|ringing)(?: me)?\b", re.IGNORECASE
)
CALLED = "Hi, this is Hagglebot, an AI that haggles, with the call you asked for."
WELCOME = (
    "Hi, I'm Hagglebot, an AI that haggles. Say what you need or offer, key in a code, "
    "or say browse, practice or challenge."
)
BUSY = "Hi, this is Hagglebot. Every table is busy right now. Please call back in a few minutes."
WHO_TALKS = (
    "I can haggle for you and keep your limit to myself, or you can talk to the other side's agent "
    "yourself. Which would you like?"
)
CHALLENGE = re.compile(
    r"\b(?:challenge|take you on|against you|with you|myself|on my own|i'll (?:do it|haggle|talk))\b",
    re.IGNORECASE,
)
TALKS = re.compile(
    r"\b(?:myself|i(?:'ll| will| want to| can|'d like to| would like to) (?:do|talk|haggle|speak|handle|do the talking)|"
    r"on my own|(?:their|the other) (?:agent|side)|directly|the second)\b",
    re.IGNORECASE,
)
PRACTICE = re.compile(
    r"\b(?:practice|practise|couch|demo|try|start|haggle|no code)\b", re.IGNORECASE
)
BIKE = re.compile(r"\bbike|bicycle\b", re.IGNORECASE)
MAX_CODE_TRIES = 4
# The ticket that the browser phone uses to reach the marketplace.
MARKET = "market"


def spoken_code(text: str) -> str:
    """Read digits from speech, such as "four two seven, one 9 0"."""
    words = re.findall(r"\d|[a-z]+", text.lower())
    small = {w: str(n) for w, n in UNITS.items() if n < 10} | {"oh": "0"}
    return "".join(w if w.isdigit() else small.get(w, "") for w in words)


class Call:
    def __init__(self, deals: Deals, send: Send, *, browser: bool = False):
        self.deals = deals
        self.browser = browser
        self.leg = Leg("buyer", send, deals.timing)
        self.deal: Deal | None = None
        self.role: Role = "buyer"
        self.digits = ""
        self.tries = 0
        self.reports = 0
        self.inbox: asyncio.Queue[tuple[str, float]] = asyncio.Queue()
        self.worker: asyncio.Task | None = None
        # The number they called from. The browser phone has none.
        self.number = ""
        # We called them, so they need to hear who this is.
        self.called = False
        self.wanted_digits = 6
        self.clock: asyncio.Timeout | None = None
        self.extra_time = 3

    async def on_message(self, message: dict) -> None:
        """Handle one Conversation Relay message. Never blocks, so playback reports keep flowing."""
        kind = message.get("type")
        if kind == "setup":
            if self.worker is None:
                if not self.browser and NUMBER.fullmatch(str(message.get("from", ""))):
                    self.number = message["from"]
                ticket = str((message.get("customParameters") or {}).get("ticket", ""))
                self.called = bool((message.get("customParameters") or {}).get("called"))
                self.worker = asyncio.create_task(self._work(ticket))
        elif kind == "prompt":
            text = str(message.get("voicePrompt", "")).strip()
            if text and message.get("last", True):
                self._receive(text[:1000])
        elif kind == "interrupt":
            self.leg.on_interrupt()
            if self.deal and self.deal.room and self._in_room:
                self.deal.room.heard_noise(self.role)
        elif kind == "dtmf":
            self._on_digit(str(message.get("digit", "")))
        elif kind == "info":
            if self.reports < 6 and not self.browser:
                # Twilio does not document this frame, so show its shape at the start of a call.
                self.reports += 1
                log.info("relay info %s=%s", message.get("name"), str(message.get("value"))[:80])
            self.leg.on_info(message)
        elif kind == "error":
            log.warning("relay error: %s", str(message.get("description", ""))[:200])

    @property
    def _in_room(self) -> bool:
        room = self.deal.room if self.deal else None
        return bool(room and room.legs.get(self.role) is self.leg)

    def _on_digit(self, digit: str) -> None:
        if self.deal or not digit.isdigit():
            return
        self.digits += digit
        if len(self.digits) == self.wanted_digits:
            self._receive(" ".join(self.digits))
            self.digits = ""

    def _receive(self, text: str) -> None:
        self.inbox.put_nowait((text, asyncio.get_running_loop().time()))

    async def _work(self, ticket: str) -> None:
        try:
            limit = self.deals.settings.max_call_seconds
            async with asyncio.timeout(limit) as self.clock:
                await self._conversation(ticket)
        except TimeoutError:
            await self.leg.tell("We're out of time for this call. Thanks for trying Hagglebot.")
            await self.leg.hang_up()
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("call failed")
            await self.leg.tell("Sorry, something went wrong on our side. Please call again.")
            await self.leg.hang_up()

    def more_time(self) -> None:
        """Moving on to another provider starts the clock again, a few times at most."""
        if self.clock and self.extra_time:
            self.extra_time -= 1
            limit = self.deals.settings.max_call_seconds
            self.clock.reschedule(asyncio.get_running_loop().time() + limit)

    @property
    def can_connect(self) -> bool:
        """Whether this caller can be put through to a business."""
        return not self.browser and self.deals.connect_to is not None

    async def show(self, results: dict) -> None:
        """Put search results on the browser phone's page while they're read out."""
        if self.browser:
            await self.leg.send({"type": "found", **results})

    async def show_page(self, profile: Profile) -> None:
        """Hand the browser phone a link to the page for what was just said."""
        if self.browser:
            await self.leg.send({"type": "page", "token": profile.person.token})

    async def digits_from(self, question: str, count: int) -> str:
        """Ask for a number, keyed in or spoken."""
        self.wanted_digits = count
        await self.leg.say(question)
        text, _ = await self.inbox.get()
        self.wanted_digits = 6
        return spoken_code(text)

    def drain(self) -> None:
        """Forget what was said during a haggle, so it can't answer the next question."""
        self.deal = None
        while not self.inbox.empty():
            self.inbox.get_nowait()

    async def live(self, deal: Deal, role: Role) -> None:
        self.deal, self.role, self.leg.role = deal, role, role
        await self._live()

    async def _conversation(self, ticket: str) -> None:
        visit = Visit(self)
        if ticket == MARKET or (member := ticket and self.deals.market.by_token(ticket)):
            await (self._marketplace(visit) if ticket == MARKET else visit.back(member))
            await self.leg.hang_up()
            return
        if ticket:
            found = self.deals.by_token(ticket)
        elif self.browser:
            found = None
        elif self.deals.full:
            await self.leg.tell(BUSY)
            await self.leg.hang_up()
            return
        else:
            found = await self._lobby(visit)
            if isinstance(found, str):
                await self.leg.hang_up()
                return
        if self.called:
            await self.leg.tell(CALLED)
        if found is None:
            await self.leg.tell("I couldn't find that deal. Please check the link and try again.")
            await self.leg.hang_up()
            return
        self.deal, self.role = found
        self.leg.role = self.role
        if self.deal.handoff and self.deal.handoff.open:
            deal, self.deal = self.deal, None
            await visit.order(deal, self.role)
            await self.leg.hang_up()
            return
        if self.deal.table.status in FINISHED:
            await self.leg.tell("That deal is already finished. Thanks for calling.")
            await self.leg.hang_up()
            return
        if self.role not in self.deal.table.mandates and not await self._choose():
            await self._brief()
        deal = self.deal
        await self._live()
        if deal.customer_id and self.role == "buyer" and self.leg.open:
            if customer := self.deals.market.profiles.get(deal.customer_id):
                await visit.after(customer, deal)
            await self.leg.hang_up()

    async def _marketplace(self, visit: Visit) -> None:
        """The browser's way in, with no deal and no code."""
        await self.leg.say(
            "Hi, I'm Hagglebot. What service do you need, or what do you offer? Say browse to look around."
        )
        text, _ = await self.inbox.get()
        if visit.browse.suits(text):
            await visit.browse.start(text)
            return
        await visit.sign_up(
            ProviderForm(text) if side_of(text) == "provider" else CustomerForm(text)
        )

    async def _lobby(self, visit: Visit) -> tuple[Deal, Role] | str | None:
        """Find out what they called for. Returns their deal, or "served" after a marketplace call."""
        await self.leg.say(WELCOME)
        while self.tries < MAX_CODE_TRIES:
            text, _ = await self.inbox.get()
            code = spoken_code(text)
            if len(code) == 6 and (found := self.deals.by_code(code)):
                return found
            if len(code) == 6 and (member := self.deals.market.by_code(code)):
                await visit.back(member)
                return "served"
            if STOP_CALLS.search(text):
                self.deals.stop_calls(self.number)
                await self.leg.tell("Okay, I won't call this number again. Goodbye.")
                return "served"
            if visit.browse.suits(text):
                await visit.browse.start(text)
                return "served"
            if side := side_of(text):
                await visit.sign_up(
                    ProviderForm(text) if side == "provider" else CustomerForm(text)
                )
                return "served"
            alone = CHALLENGE.search(text)
            if alone or BIKE.search(text) or (PRACTICE.search(text) and len(code) < 4):
                sample = "bike" if BIKE.search(text) else "couch"
                deal = self.deals.create_practice(sample)
                if alone:
                    await self.deals.seat_direct(deal, "buyer")
                return deal, "buyer"
            if len(code) < 4 and SEEKS.search(text):
                await visit.sign_up(CustomerForm())
                return "served"
            self.tries += 1
            await self.leg.say(
                "I didn't find that. Key in your code, tell me what service you need, or say practice."
            )
        return None

    async def _choose(self) -> bool:
        """Someone new to a deal may do the talking themselves. Returns True if they will."""
        table = self.deal.table
        if self.deal.practice or table.direct or self.role in self.deal.briefings:
            return False
        await self.leg.say(WHO_TALKS)
        text, _ = await self.inbox.get()
        if self.role in table.mandates or not TALKS.search(text):
            return False
        try:
            await self.deals.seat_direct(self.deal, self.role)
            return True
        except TableError:
            return False

    async def _brief(self) -> None:
        briefing = self.deals.briefing(self.deal, self.role)
        await self.leg.say(briefing.question())
        while True:
            text, _ = await self.inbox.get()
            if self.role in self.deal.table.mandates:
                return  # The person finished the brief on the web page meanwhile.
            if reply := await briefing.hear(text):
                await self.leg.say(reply)
            if not briefing.confirmed:
                continue
            await self.leg.finished()
            try:
                # Seat only. The haggle starts when this leg joins the room.
                await self.deals.seat(self.deal, briefing.mandate())
                return
            except TableError as error:
                self.deal.briefings.pop(self.role, None)
                briefing = self.deals.briefing(self.deal, self.role)
                await self.leg.say(f"{error} {briefing.question()}")

    async def _live(self) -> None:
        room = self.deals.room(self.deal)
        room.join(self.leg)
        if not self.deals.maybe_start(self.deal):
            mandate = self.deal.table.mandates[self.role]
            await self.leg.say(
                "You're all set. Stay on the line, and you'll talk to their agent as soon as it's ready."
                if mandate.direct
                else "You're all set. I'll haggle as soon as the other side is ready, "
                "so you can hang up if you like."
                if mandate.auto_close
                else "You're all set. Stay on the line and we'll start when the other side is ready."
            )
        over = asyncio.create_task(room.done.wait())
        try:
            while not room.done.is_set():
                heard = asyncio.create_task(self.inbox.get())
                await asyncio.wait({heard, over}, return_when=asyncio.FIRST_COMPLETED)
                if not heard.done():
                    heard.cancel()
                    return
                text, said_at = heard.result()
                if not self._in_room:
                    return  # The person picked up on another phone, and that one speaks for them.
                await room.hear(self.role, text, said_at)
        finally:
            over.cancel()

    async def closed(self) -> None:
        """The line dropped or the person hung up."""
        if self.worker:
            self.worker.cancel()
        self.leg.close()
        if self.deal and self.deal.room:
            self.deal.room.leave(self.leg)
