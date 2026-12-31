"""Web app: private pages for each person, a public live view, and Twilio's endpoints."""

import asyncio
import json
import logging
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated, Literal

from fastapi import Depends, FastAPI, Header, HTTPException, WebSocket, WebSocketDisconnect
from fastapi import Request as HttpRequest
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field

from .call import Call
from .config import Settings
from .custom import TermError, TermInput, build_issues, check_claims, check_public
from .deals import Deal, Deals, Payment, valid_email
from .domain import MAX_MINOR, Listing, Mandate, Role, Style
from .handoff import HandoffError
from .outside import OutsideError
from .payments import PaymentError, webhook_is_genuine
from .people import Person, Profile
from .phone import CallError, Phone, router
from .points import tidy
from .samples import SAMPLES
from .services import TRADES, Request, Service, understand
from .table import TableError

logging.basicConfig(level=logging.INFO)
# It logs full addresses, which hold search words and account numbers.
logging.getLogger("httpx").setLevel(logging.WARNING)
FRONTEND = Path(__file__).resolve().parents[2] / "frontend" / "dist"


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid")


class PracticeInput(Input):
    # Haggle with the simulated seller's agent yourself, instead of sending your own.
    direct: bool = False
    sample: Literal["couch", "bike"] = "couch"
    name: str = Field(default="", max_length=60)
    email: str = Field(default="", max_length=200)


class ListingInput(Input):
    title: str = Field(min_length=2, max_length=80)
    description: str = Field(default="", max_length=600)
    asking_minor: int = Field(ge=100, le=MAX_MINOR)
    facts: list[Annotated[str, Field(max_length=200)]] = Field(default_factory=list, max_length=8)
    # Ready-made terms to include, and up to two of the seller's own.
    standard: list[Literal["pickup", "handoff"]] = Field(
        default=["pickup", "handoff"], max_length=2
    )
    terms: list[TermInput] = Field(default_factory=list, max_length=2)
    name: str = Field(default="", max_length=60)
    email: str = Field(default="", max_length=200)


class MandateInput(Input):
    limit_minor: int = Field(ge=100, le=MAX_MINOR)
    values: dict[str, dict[str, Annotated[int, Field(ge=0, le=MAX_MINOR)]]]
    style: Style = "friendly"
    auto_close: bool = False
    # What the agent may bring up, and what it must keep quiet, in the person's own words.
    say: list[Annotated[str, Field(max_length=160)]] = Field(default_factory=list, max_length=4)
    keep: list[Annotated[str, Field(max_length=160)]] = Field(default_factory=list, max_length=4)
    # "card" opens Stripe's card page. "test_card" skips it.
    payment: Payment = "none"


class ProfileInput(Input):
    """One side of the marketplace. Exactly one of `service` and `request` is filled in."""

    name: str = Field(default="", max_length=60)
    email: str = Field(default="", max_length=200)
    # Shown to the other side once a deal is agreed. We never call it.
    contact: str = Field(default="", max_length=100)
    service: Service | None = None
    request: Request | None = None


class SearchInput(Input):
    text: str = Field(min_length=3, max_length=300)


class LookInput(SearchInput):
    area: str = Field(default="", max_length=60)


class PlaceInput(Input):
    id: str = Field(max_length=300)


class PickInput(Input):
    id: str = Field(max_length=40)


class CancelInput(Input):
    reason: str = Field(default="", max_length=300)


class AnswerInput(Input):
    agree: bool


class ContactInput(Input):
    name: str | None = Field(default=None, max_length=60)
    email: str | None = Field(default=None, max_length=200)


class PayInput(Input):
    payment: Literal["card", "test_card"]


class CodeInput(Input):
    code: str = Field(default="", max_length=10)


class ProblemInput(Input):
    note: str = Field(min_length=3, max_length=300)


class CallInput(Input):
    phone: str = Field(max_length=20)
    # The person must ask for the call themselves.
    consent: Literal[True]


def create_app(settings: Settings | None = None, deals: Deals | None = None) -> FastAPI:
    settings = settings or Settings()
    deals = deals or Deals(settings)
    phone = Phone(settings, deals)
    if phone.can_call:
        deals.call_with_result = phone.ring_with_result
        deals.call_to_join = phone.ring_to_join
        deals.connect_to = phone.connect_to

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        await asyncio.to_thread(deals.local.load)
        await deals.restore()
        yield
        await deals.close()

    app = FastAPI(title="Hagglebot", lifespan=lifespan, docs_url=None, redoc_url=None)
    app.state.deals = deals
    app.state.phone = phone
    app.include_router(router(phone))

    @app.exception_handler(TermError)
    @app.exception_handler(TableError)
    @app.exception_handler(PaymentError)
    @app.exception_handler(HandoffError)
    @app.exception_handler(CallError)
    @app.exception_handler(OutsideError)
    async def refused(request: HttpRequest, error: Exception):
        return JSONResponse({"detail": str(error)}, status_code=409)

    @app.middleware("http")
    async def headers(request: HttpRequest, call_next):
        if int(request.headers.get("content-length") or 0) > 20_000:
            return JSONResponse({"detail": "request is too large"}, status_code=413)
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["X-Frame-Options"] = "DENY"
        if request.url.path.startswith("/api/"):
            response.headers["Cache-Control"] = "no-store"
        return response

    def me(authorization: Annotated[str, Header()] = "") -> tuple[Deal, Role]:
        found = deals.by_token(authorization.removeprefix("Bearer ").strip())
        if not found:
            raise HTTPException(401, "this link is not valid")
        return found

    Me = Annotated[tuple[Deal, Role], Depends(me)]

    def checked_email(value: str) -> str:
        value = value.strip()
        if value and not valid_email(value):
            raise HTTPException(422, "that email address doesn't look right")
        return value

    @app.get("/api/config")
    async def config():
        return {
            "phone_number": settings.twilio_number if settings.twilio_ready else None,
            "outbound_calls": phone.can_call,
            "browser_phone": settings.browser_phone,
            "payments": deals.payments.name,
            "email": settings.mail_ready,
            "model": settings.llm_ready,
            "private_whispers": deals.local.ready,
            "places": deals.outside.has_places,
            "items": deals.outside.has_items,
            "items_are_tests": settings.ebay_sandbox,
            "samples": {k: make()[0].model_dump() for k, make in SAMPLES.items()},
            "trades": {k: name for k, (name, _) in TRADES.items()},
        }

    @app.post("/api/practice", status_code=201)
    async def practice(data: PracticeInput):
        deal = deals.create_practice(data.sample, data.name.strip(), checked_email(data.email))
        if data.direct:
            await deals.seat_direct(deal, "buyer")
        return {"deal_id": deal.id, "token": deal.people["buyer"].token}

    # The marketplace

    market = deals.market

    def member(authorization: Annotated[str, Header()] = "") -> Profile:
        profile = market.by_token(authorization.removeprefix("Bearer ").strip())
        if not profile:
            raise HTTPException(401, "this link is not valid")
        return profile

    Member = Annotated[Profile, Depends(member)]

    def wishes(data: ProfileInput) -> Service | Request:
        if (data.service is None) == (data.request is None):
            raise HTTPException(422, "Tell us what you need, or what you offer.")
        return data.service or data.request

    @app.post("/api/market/search")
    async def search(data: SearchInput):
        """Look around in plain words, without a profile."""
        return market.browse(data.text)

    # Beyond the marketplace. Separate from our own search, so a slow answer holds nothing up.

    @app.post("/api/outside/places")
    async def places(data: LookInput):
        heard = understand(data.text)
        area = data.area.strip() or heard.get("area", "")
        if heard.get("where") == ["remote"]:
            return {"places": [], "needs_area": False}
        found = await deals.outside.places(heard.get("need", ""), heard.get("trade", ""), area)
        return {"places": found, "needs_area": not area}

    @app.post("/api/outside/places/number")
    async def place_number(data: PlaceInput):
        return {"number": await deals.outside.number(data.id)}

    @app.post("/api/outside/items")
    async def items(data: SearchInput):
        return {"items": await deals.outside.listings(data.text)}

    @app.post("/api/market/profiles", status_code=201)
    async def join(data: ProfileInput):
        person = Person(
            name=data.name.strip(),
            email=checked_email(data.email),
            contact=data.contact.strip(),
        )
        return {"token": market.join(person, wishes(data)).person.token}

    @app.get("/api/market/me")
    async def my_profile(profile: Member):
        return market.view(profile)

    @app.post("/api/market/me")
    async def change_profile(data: ProfileInput, profile: Member):
        wants, email = wishes(data), checked_email(data.email)
        market.change(profile, wants)
        person = profile.person
        person.name, person.email = data.name.strip(), email
        person.contact = data.contact.strip()
        market.save(profile)
        return market.view(profile)

    @app.post("/api/market/me/delete")
    async def delete_profile(profile: Member):
        market.leave(profile)
        return {"deleted": True}

    def my_side(deal: Deal, profile: Profile) -> dict:
        role = "buyer" if profile.kind == "customer" else "seller"
        return {"deal_id": deal.id, "token": deal.people[role].token}

    @app.post("/api/market/me/haggle", status_code=201)
    async def haggle(data: PickInput, profile: Member):
        """Pick a provider, or a customer, and open the haggle."""
        return my_side(await market.connect(profile, data.id), profile)

    @app.post("/api/market/me/next", status_code=201)
    async def next_provider(profile: Member):
        """Move on to the next provider on the list."""
        if profile.kind != "customer":
            raise HTTPException(403, "only a customer can do this")
        if not (deal := await market.move_on(profile)):
            raise TableError("That was everyone who fits. A higher budget or more days may help.")
        return my_side(deal, profile)

    @app.post("/api/deals", status_code=201)
    async def create(data: ListingInput):
        listing = Listing(
            title=check_claims(" ".join(data.title.split())),
            description=check_claims(data.description.strip()),
            asking_minor=data.asking_minor,
            issues=build_issues(data.standard, data.terms),
            facts=[check_public(f.strip()) for f in data.facts if f.strip()],
        )
        people = {
            "seller": Person(name=data.name.strip(), email=checked_email(data.email)),
            "buyer": Person(invited=True),
        }
        deal = deals.create(listing, people)
        return {
            "deal_id": deal.id,
            "token": deal.people["seller"].token,
            "buyer_token": deal.people["buyer"].token,
        }

    @app.get("/api/me")
    async def mine(who: Me):
        return deals.view(*who)

    @app.get("/api/deals/{deal_id}")
    async def public(deal_id: str):
        if deal_id not in deals.deals:
            raise HTTPException(404, "no such deal")
        return deals.view(deals.deals[deal_id])

    @app.post("/api/me/claim")
    async def claim(who: Me):
        """The buyer trades the link the seller sent for one the seller never sees."""
        return {"token": deals.claim(*who)}

    @app.post("/api/me/contact")
    async def contact(data: ContactInput, who: Me):
        deal, role = who
        if data.name is not None:
            deal.people[role].name = data.name.strip()
        if data.email is not None:
            deal.people[role].email = checked_email(data.email)
        deals.changed(deal)
        return deals.view(deal, role)

    @app.post("/api/me/mandate")
    async def mandate(data: MandateInput, who: Me):
        deal, role = who
        back = deals.page_of(deal, role)
        words = {
            name: [t for p in getattr(data, name) if (t := tidy(p))] for name in ("say", "keep")
        }
        chosen = Mandate(role=role, **{**data.model_dump(exclude={"payment"}), **words})
        await deals.seat(deal, chosen, data.payment, back)
        return deals.view(deal, role)

    @app.post("/api/me/talk")
    async def talk(who: Me):
        """This person will haggle with the other side's agent themselves."""
        await deals.seat_direct(*who)
        return deals.view(*who)

    @app.post("/api/me/hold/refresh")
    async def refresh(who: Me):
        await deals.refresh_hold(who[0])
        return deals.view(*who)

    def only(role: Role, who: tuple[Deal, Role]) -> Deal:
        if who[1] != role:
            raise HTTPException(403, f"only the {role} can do this")
        return who[0]

    @app.post("/api/me/pay")
    async def pay(data: PayInput, who: Me):
        deal = only("buyer", who)
        await deals.pay_now(deal, data.payment, deals.page_of(deal, "buyer"))
        return deals.view(*who)

    @app.post("/api/me/received")
    async def received(who: Me):
        """The buyer has the item."""
        await deals.confirm_handoff(only("buyer", who), "buyer")
        return deals.view(*who)

    @app.post("/api/me/handoff-code")
    async def handoff_code(data: CodeInput, who: Me):
        """The seller proves the handoff with the code the buyer gave them."""
        await deals.confirm_handoff(only("seller", who), "seller", data.code)
        return deals.view(*who)

    @app.post("/api/me/problem")
    async def problem(data: ProblemInput, who: Me):
        await deals.report_problem(only("buyer", who), data.note.strip())
        return deals.view(*who)

    @app.post("/api/me/refund")
    async def refund(who: Me):
        await deals.refund(only("seller", who))
        return deals.view(*who)

    @app.post("/api/me/cancel")
    async def cancel(data: CancelInput, who: Me):
        """Call off an agreed deal. A buyer may need the seller's yes once it's paid."""
        await deals.cancel_order(*who, data.reason.strip())
        return deals.view(*who)

    @app.post("/api/me/cancel/answer")
    async def answer_cancel(data: AnswerInput, who: Me):
        await deals.answer_cancel(only("seller", who), data.agree)
        return deals.view(*who)

    @app.post("/api/me/payout-account")
    async def payout_account(who: Me):
        deal = only("seller", who)
        return {"url": await deals.payout_account(deal, deals.page_of(deal, "seller"))}

    @app.post("/stripe/webhook")
    async def stripe_webhook(request: HttpRequest):
        """A nudge to look again. The state always comes from asking Stripe, not from this body."""
        payload = await request.body()
        signature = request.headers.get("stripe-signature", "")
        if not webhook_is_genuine(payload, signature, settings.stripe_webhook_secret):
            raise HTTPException(400, "not a Stripe message")
        event = json.loads(payload)
        payment_id = str(event.get("data", {}).get("object", {}).get("id", ""))
        if deal := deals.by_payment(payment_id):
            await deals.refresh_hold(deal)
        return {"received": True}

    @app.post("/api/me/call")
    async def call_me(data: CallInput, who: Me):
        deal, role = who
        deal.people[role].phone = data.phone.strip()
        deal.people[role].may_call = True
        await phone.ring(deal, role)
        return {"calling": True}

    @app.get("/api/me/record")
    async def record(who: Me):
        return who[0].table.record()

    @app.websocket("/watch")
    async def watch(socket: WebSocket):
        """Pushes a fresh view after every change. The token arrives in a message, not the URL."""
        await socket.accept()
        changed = asyncio.Event()
        changed.set()
        deal = None
        try:
            hello = await asyncio.wait_for(socket.receive_json(), 10)
            viewer = "public"
            if token := str(hello.get("token", "")):
                deal, viewer = deals.by_token(token) or (None, "")
            else:
                deal = deals.deals.get(str(hello.get("deal_id", "")))
            if deal is None:
                await socket.close(4404)
                return
            deals.watchers.setdefault(deal.id, set()).add(changed.set)
            gone = asyncio.create_task(socket.receive_text())
            while not gone.done():
                changed.clear()
                if token and deals.by_token(token) != (deal, viewer):
                    gone.cancel()
                    await socket.close(4404)  # The person has claimed a new link since.
                    return
                await socket.send_json(deals.view(deal, viewer))
                waiter = asyncio.create_task(changed.wait())
                await asyncio.wait({waiter, gone}, return_when=asyncio.FIRST_COMPLETED)
                waiter.cancel()
            gone.exception()
        except (WebSocketDisconnect, TimeoutError, ValueError, RuntimeError, AttributeError):
            pass
        finally:
            if deal is not None:
                deals.watchers.get(deal.id, set()).discard(changed.set)

    @app.websocket("/relay")
    async def relay(socket: WebSocket):
        """Conversation Relay. Twilio signs its connection. The browser phone needs a deal link."""
        genuine = settings.twilio_ready and phone.socket_is_genuine(socket)
        if not genuine and not settings.browser_phone:
            await socket.close(4403)
            return
        await socket.accept()
        call = Call(deals, socket.send_json, browser=not genuine)
        try:
            while True:
                message = await socket.receive_json()
                if isinstance(message, dict):
                    await call.on_message(message)
        except (WebSocketDisconnect, ValueError, RuntimeError):
            pass
        finally:
            await call.closed()

    if FRONTEND.is_dir():
        app.mount("/assets", StaticFiles(directory=FRONTEND / "assets"), name="assets")

        @app.get("/{path:path}")
        async def page(path: str):
            return FileResponse(FRONTEND / "index.html")

    return app


app = create_app()
