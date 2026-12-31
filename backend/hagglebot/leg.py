"""One person's phone line, speaking Twilio Conversation Relay's message format.

The browser phone and the tests use the same messages, so they exercise the same code as a call.
"""

import asyncio
import logging
import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from .domain import Role

log = logging.getLogger(__name__)

# US and Canadian numbers only, which rules out most toll fraud.
NUMBER = re.compile(r"\+1[2-9]\d{2}[2-9]\d{6}")

# Each agent gets its own voice by using a different English locale, set up in the TwiML.
VOICE_LANG: dict[Role, str] = {"buyer": "en-US", "seller": "en-GB"}


class CallError(Exception):
    """Why a call can't be made. Safe to show to the person."""


Send = Callable[[dict], Awaitable[None]]


@dataclass(frozen=True)
class Timing:
    chars_per_second: float = 14.0
    lead_seconds: float = 0.8
    # Extra time allowed for a playback report before moving on without it.
    grace_seconds: float = 4.0
    gap_seconds: float = 0.25
    noise_seconds: float = 4.0
    answer_seconds: float = 15.0
    # Nobody can answer a question sooner than this after it starts.
    reaction_seconds: float = 0.7
    approval_seconds: float = 45.0
    rejoin_seconds: float = 45.0
    # How long someone who does their own talking may think before the agent speaks again.
    silence_seconds: float = 14.0
    # How long callers wait for a free table before we ask them to call back.
    queue_seconds: float = 90.0


class Leg:
    def __init__(self, role: Role, send: Send, timing: Timing | None = None):
        self.role = role
        self._send = send
        self.timing = timing or Timing()
        self.open = True
        self.reports_playback = False
        self._started = False
        self._played = asyncio.Event()
        self._played.set()
        self._sent_at = 0.0
        self._length = 0.0
        self.cut_short = False
        self.unreported = 0

    async def send(self, message: dict) -> None:
        if not self.open:
            return
        try:
            await self._send(message)
        except Exception as error:  # noqa: BLE001 - any transport failure means the call is gone
            log.info("leg %s closed while sending: %s", self.role, type(error).__name__)
            self.close()

    async def say(self, text: str, voice: Role | None = None) -> None:
        """Start speaking. Await `finished` to know when the person has heard it."""
        self._played.clear()
        self._started = False
        self.cut_short = False
        self._sent_at = asyncio.get_running_loop().time()
        self._length = self.timing.lead_seconds + len(text) / self.timing.chars_per_second
        await self.send(
            {
                "type": "text",
                "token": text,
                "last": True,
                "lang": VOICE_LANG[voice or self.role],
                "interruptible": True,
                "preemptible": False,
            }
        )

    async def finished(self) -> None:
        """Wait until the line has played, was talked over, or should have ended by now."""
        if not self.open:
            return
        grace = self.timing.grace_seconds if self.reports_playback else 0.0
        elapsed = asyncio.get_running_loop().time() - self._sent_at
        remaining = max(0.0, self._length + grace - elapsed)
        try:
            await asyncio.wait_for(self._played.wait(), remaining)
        except TimeoutError:
            if self.reports_playback:
                self.unreported += 1
                log.warning("no playback report from the %s leg, moving on", self.role)

    async def tell(self, text: str, voice: Role | None = None) -> None:
        await self.say(text, voice)
        await self.finished()

    def on_info(self, message: dict) -> None:
        """Playback reports. Twilio does not document this frame fully, so read it loosely."""
        if str(message.get("name", "")).lower() != "agentspeaking":
            return
        self.reports_playback = True
        if str(message.get("value", "")).lower() in ("on", "true", "1"):
            self._started = True
        elif self._started:
            self._played.set()

    def on_interrupt(self) -> None:
        self.cut_short = not self._played.is_set()
        self._played.set()

    def close(self) -> None:
        self.open = False
        self._played.set()

    async def hang_up(self, handoff: str = "") -> None:
        """End our part of the call. Twilio hands `handoff` back to us and asks what to do next."""
        await self.send({"type": "end"} | ({"handoffData": handoff} if handoff else {}))
        self.close()
