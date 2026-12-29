"""One phone call from hello to goodbye: find the deal, take the brief, join the live room."""

import asyncio
import logging
import re

from .deals import FINISHED, Deal, Deals
from .domain import Role
from .leg import Leg, Send
from .money import UNITS
from .table import TableError

log = logging.getLogger(__name__)

WELCOME = (
    "Hi, I'm Hagglebot, an AI that haggles. Key in your code, say practice to send me after a couch, "
    "or say challenge to take me on."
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

    async def on_message(self, message: dict) -> None:
        """Handle one Conversation Relay message. Never blocks, so playback reports keep flowing."""
        kind = message.get("type")
        if kind == "setup":
            if self.worker is None:
                ticket = str((message.get("customParameters") or {}).get("ticket", ""))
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
        if len(self.digits) == 6:
            self._receive(" ".join(self.digits))
            self.digits = ""

    def _receive(self, text: str) -> None:
        self.inbox.put_nowait((text, asyncio.get_running_loop().time()))

    async def _work(self, ticket: str) -> None:
        try:
            limit = self.deals.settings.max_call_seconds
            async with asyncio.timeout(limit):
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

    async def _conversation(self, ticket: str) -> None:
        if ticket:
            found = self.deals.by_token(ticket)
        elif self.browser:
            found = None
        elif self.deals.full:
            await self.leg.tell(BUSY)
            await self.leg.hang_up()
            return
        else:
            found = await self._lobby()
        if found is None:
            await self.leg.tell("I couldn't find that deal. Please check the link and try again.")
            await self.leg.hang_up()
            return
        self.deal, self.role = found
        self.leg.role = self.role
        if self.deal.table.status in FINISHED:
            await self.leg.tell("That deal is already finished. Thanks for calling.")
            await self.leg.hang_up()
            return
        if self.role not in self.deal.table.mandates and not await self._choose():
            await self._brief()
        await self._live()

    async def _lobby(self) -> tuple[Deal, Role] | None:
        await self.leg.say(WELCOME)
        while self.tries < MAX_CODE_TRIES:
            text, _ = await self.inbox.get()
            code = spoken_code(text)
            if len(code) == 6 and (found := self.deals.by_code(code)):
                return found
            alone = CHALLENGE.search(text)
            if alone or BIKE.search(text) or (PRACTICE.search(text) and len(code) < 4):
                sample = "bike" if BIKE.search(text) else "couch"
                deal = self.deals.create_practice(sample)
                if alone:
                    await self.deals.seat_direct(deal, "buyer")
                return deal, "buyer"
            self.tries += 1
            await self.leg.say("I didn't find that code. Try it again, or say practice.")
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
        while not room.done.is_set():
            text, said_at = await self.inbox.get()
            if not self._in_room:
                return  # The person picked up on another phone, and that one speaks for them.
            await room.hear(self.role, text, said_at)

    async def closed(self) -> None:
        """The line dropped or the person hung up."""
        if self.worker:
            self.worker.cancel()
        self.leg.close()
        if self.deal and self.deal.room:
            self.deal.room.leave(self.leg)
