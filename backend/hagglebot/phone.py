"""Twilio: request checks, TwiML, and optional outbound calls."""

import logging
import secrets
import time

import httpx
from fastapi import APIRouter, HTTPException, Request, Response, WebSocket
from twilio.request_validator import RequestValidator
from twilio.twiml.voice_response import Connect, VoiceResponse

from .config import Settings
from .deals import Deal, Deals
from .domain import Role, describe_package, dollars
from .leg import NUMBER, VOICE_LANG, CallError
from .services import TRADES

log = logging.getLogger(__name__)
# Chosen to be easy to tell apart on a phone line.
LIMIT = "That's the limit for calls right now. Please dial in instead."
DEFAULT_VOICES = ("Amazon", {"buyer": "Joanna-Neural", "seller": "Brian-Neural"})
CALLS_PER_PERSON = 3
TICKET_SECONDS = 600
HELLO = "Hi, this is Hagglebot, an AI, with an automated call."
STOP_LINE = "To stop these calls, call this number and say stop calling me."
CONNECT_SECONDS = 900
# Words that callers are likely to say, so speech recognition listens for them.
HINTS = ",".join(
    [*(name for name, _ in TRADES.values()), "Hagglebot", "haggle", "browse", "Google Maps", "eBay"]
    + ["ZIP code", "plumber", "electrician", "handyman", "deep clean", "next one", "hands off"]
)


class Phone:
    def __init__(
        self, settings: Settings, deals: Deals, transport: httpx.AsyncBaseTransport | None = None
    ):
        self.settings = settings
        self.deals = deals
        self.validator = RequestValidator(settings.twilio_auth_token or secrets.token_hex(16))
        self.client = httpx.AsyncClient(timeout=10, transport=transport)
        self.tickets: dict[str, tuple[float, str, Role]] = {}
        self.placed: list[float] = []
        # Businesses that a caller asked to be put through to.
        self.connections: dict[str, tuple[float, str]] = {}

    def genuine(self, url: str, form: dict, signature: str) -> bool:
        return bool(signature) and self.validator.validate(url, form, signature)

    def socket_is_genuine(self, socket: WebSocket) -> bool:
        url = self.settings.public_url.replace("http", "ws", 1) + "/relay"
        signature = socket.headers.get("x-twilio-signature", "")
        return any(self.genuine(u, {}, signature) for u in (url, url + "/"))

    def answer(self, ticket: str = "", *, called: bool = False) -> str:
        """TwiML that connects a call to the haggle. Each agent's voice is one English locale."""
        s = self.settings
        provider = s.twilio_tts_provider
        voices = {"buyer": s.voice_buyer, "seller": s.voice_seller}
        if not provider and not any(voices.values()):
            provider, voices = DEFAULT_VOICES
        response = VoiceResponse()
        connect = Connect(action=f"{s.public_url}/voice/after")
        relay = connect.conversation_relay(
            url=s.public_url.replace("http", "ws", 1) + "/relay",
            language="en-US",
            interruptible="any",
            dtmf_detection=True,
            report_input_during_agent_speech="any",
            events="speaker-events",
            ignoreBackchannel=True,
            hints=HINTS,
            tts_provider=provider or None,
        )
        for role, code in VOICE_LANG.items():
            relay.language(code=code, voice=voices[role] or None, tts_provider=provider or None)
        if ticket:
            relay.parameter(name="ticket", value=ticket)
        if called:
            relay.parameter(name="called", value="yes")
        response.append(connect)
        return str(response)

    # Outbound calls

    @property
    def can_call(self) -> bool:
        return self.settings.twilio_ready and self.settings.outbound_calls

    def _count_call(self) -> float:
        now = time.time()
        self.placed = [t for t in self.placed if t > now - 86_400]
        if len(self.placed) >= self.settings.outbound_daily_cap:
            raise CallError(LIMIT)
        self.placed.append(now)
        return now

    def connect_to(self, number: str) -> str:
        """A ticket that puts a caller through to a business. The caller does the talking, never our AI."""
        if not self.can_call or not NUMBER.fullmatch(number):
            raise CallError("I can't put calls through right now. Please dial the number yourself.")
        now = self._count_call()
        ticket = secrets.token_urlsafe(16)
        self.connections = {k: v for k, v in self.connections.items() if v[0] > now}
        self.connections[ticket] = (now + 60, number)
        return ticket

    def after(self, ticket: str) -> str:
        """TwiML for when our part of a call is over: put the caller through once, or hang up."""
        response = VoiceResponse()
        expires, number = self.connections.pop(ticket, (0, ""))
        if expires > time.time():
            dial = response.dial(
                caller_id=self.settings.twilio_number,
                time_limit=CONNECT_SECONDS,
                answer_on_bridge=True,
            )
            dial.number(number)
        return str(response)

    async def ring(self, deal: Deal, role: Role, purpose: str = "live") -> None:
        """Call someone who typed in their own number and asked for it."""
        if not self.can_call:
            raise CallError("Outbound calls are turned off. Please dial in instead.")
        person = deal.people[role]
        if not NUMBER.fullmatch(person.phone):
            raise CallError("Please use a US or Canadian number, such as +14155550123.")
        if person.calls >= CALLS_PER_PERSON:
            raise CallError(LIMIT)
        now = self._count_call()
        person.calls += 1
        ticket = secrets.token_urlsafe(16)
        self.tickets = {k: v for k, v in self.tickets.items() if v[0] > now}
        self.tickets[ticket] = (now + TICKET_SECONDS, deal.id, role)
        s = self.settings
        try:
            response = await self.client.post(
                f"https://api.twilio.com/2010-04-01/Accounts/{s.twilio_account_sid}/Calls.json",
                auth=(s.twilio_account_sid, s.twilio_auth_token),
                data={
                    "To": person.phone,
                    "From": s.twilio_number,
                    "Url": f"{s.public_url}/voice/{purpose}?ticket={ticket}",
                    "TimeLimit": s.max_call_seconds + 60,
                },
            )
            response.raise_for_status()
        except httpx.HTTPError as error:
            status = getattr(getattr(error, "response", None), "status_code", "")
            log.warning("outbound call failed: %s %s", type(error).__name__, status)
            raise CallError("The call didn't go through. Please dial in instead.") from None

    async def ring_with_result(self, deal: Deal, role: Role) -> None:
        await self._try(deal, role, "result")

    async def ring_to_join(self, deal: Deal, role: Role) -> None:
        await self._try(deal, role, "live")

    async def _try(self, deal: Deal, role: Role, purpose: str) -> None:
        if not deal.people[role].may_call:
            return  # Nobody gets a call from an AI without having said yes to it.
        try:
            await self.ring(deal, role, purpose)
        except CallError as error:
            log.info("no %s call: %s", purpose, error)

    def redeem(self, ticket: str) -> tuple[Deal, Role] | None:
        expires, deal_id, role = self.tickets.get(ticket, (0, "", "buyer"))
        deal = self.deals.deals.get(deal_id)
        return (deal, role) if deal and expires > time.time() else None

    @staticmethod
    def result_text(deal: Deal) -> str:
        table = deal.table
        if table.terms is None or table.status not in ("ACCEPTED", "PAID"):
            return f"{HELLO} We couldn't agree on a deal this time. Nobody was charged. {STOP_LINE}"
        package = describe_package(table.listing, table.terms.options)
        price = dollars(table.terms.price_minor)
        terms = f"{price} with {package}" if package else price
        return f"{HELLO} I closed your deal for the {table.listing.title} at {terms}. {STOP_LINE}"


def router(phone: Phone) -> APIRouter:
    routes = APIRouter()

    async def check(request: Request) -> None:
        form = dict(await request.form())
        query = f"?{request.url.query}" if request.url.query else ""
        url = f"{phone.settings.public_url}{request.url.path}{query}"
        if not phone.genuine(url, form, request.headers.get("x-twilio-signature", "")):
            raise HTTPException(403, "not a Twilio request")

    def xml(body: str) -> Response:
        return Response(body, media_type="application/xml")

    @routes.post("/voice/incoming")
    async def incoming(request: Request):
        await check(request)
        return xml(phone.answer())

    @routes.post("/voice/live")
    async def live(request: Request, ticket: str = ""):
        await check(request)
        if not (found := phone.redeem(ticket)):
            raise HTTPException(404, "ticket expired")
        deal, role = found
        return xml(phone.answer(deal.people[role].token, called=True))

    @routes.post("/voice/result")
    async def result(request: Request, ticket: str = ""):
        await check(request)
        if not (found := phone.redeem(ticket)):
            raise HTTPException(404, "ticket expired")
        response = VoiceResponse()
        response.say(phone.result_text(found[0]))
        return xml(str(response))

    @routes.post("/voice/after")
    async def after(request: Request):
        """Twilio asks this when Conversation Relay ends."""
        await check(request)
        return xml(phone.after(str((await request.form()).get("HandoffData", ""))))

    return routes
