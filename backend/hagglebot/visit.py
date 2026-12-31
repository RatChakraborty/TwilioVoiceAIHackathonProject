"""A call to the marketplace: sign up, search, hear results, haggle, move on, and look after orders."""

import logging
import re
from typing import TYPE_CHECKING

from .browse import Browse
from .custom import TermError
from .deals import FINISHED, Deal
from .desk import (
    AGAIN,
    BEST,
    CHEAPEST,
    NEXT,
    STOP,
    Form,
    ProviderForm,
    chosen,
    describe,
    describe_request,
    spell,
    yes_or_no,
)
from .domain import Role, describe_package, dollars
from .handoff import HandoffError
from .listen import HANDS_OFF
from .outside import OutsideError
from .payments import PaymentError
from .people import Person, Profile
from .services import money_in
from .table import TableError

if TYPE_CHECKING:
    from .call import Call

log = logging.getLogger(__name__)
CANCEL = re.compile(
    r"\b(?:cancel|call (?:it|this) off|refund|back out|can't make it)\b", re.IGNORECASE
)
DONE = re.compile(r"\b(?:done|finished|complete[d]?|over)\b", re.IGNORECASE)
SEARCH = re.compile(
    r"\b(?:search|find|look|again|start|providers?|customers?|who)\b", re.IGNORECASE
)
ORDERS = re.compile(r"\b(?:orders?|bookings?|jobs?|cancel|done|finished)\b", re.IGNORECASE)
PAUSE = re.compile(r"\b(?:pause|stop|take a break|away|off)\b", re.IGNORECASE)
RESUME = re.compile(r"\b(?:resume|unpause|back|open|on)\b", re.IGNORECASE)
GO = re.compile(r"\b(?:haggle|them|that one|this one|go for it|try)\b", re.IGNORECASE)
BYE = "Thanks for calling Hagglebot. Goodbye."
MOST_MISSES = 4


class Visit:
    BYE = BYE

    def __init__(self, call: "Call"):
        self.call = call
        self.deals = call.deals
        self.market = call.deals.market
        self.leg = call.leg
        self.browse = Browse(self)

    async def ask(self, text: str) -> str:
        await self.leg.say(text)
        return (await self.call.inbox.get())[0]

    async def choice(self, text: str) -> bool:
        """A yes or no. Silence on the point counts as no after two tries."""
        for _ in range(2):
            if (answer := yes_or_no(await self.ask(text))) is not None:
                return answer
            text = "Sorry, is that a yes or a no?"
        return False

    # Signing up

    async def sign_up(self, form: Form, wanted: str = "") -> None:
        """Fill in a profile. `wanted` is a provider the caller has already picked."""
        form.shares_number = bool(self.call.number)
        text = form.question()
        misses = 0
        while not form.confirmed:
            step = form.step
            text = form.hear(await self.ask(text))
            misses = misses + 1 if form.step == step else 0
            if misses >= MOST_MISSES:
                await self.leg.tell(f"I'm having trouble with that. {self._online()}")
                return
        try:
            wants = form.build()
            person = Person(name=form.name, phone=self.call.number, contact=self.call.number)
            profile = self.market.join(person, wants)
        except (TermError, TableError, ValueError) as error:
            log.info("a spoken profile was refused: %s", type(error).__name__)
            reason = str(error) if isinstance(error, TermError | TableError) else ""
            await self.leg.tell(f"Sorry, I couldn't save that. {reason} {self._online()}")
            return
        await self.call.show_page(profile)
        if isinstance(form, ProviderForm):
            await self.leg.tell(
                f"You're in the marketplace. Your code is {spell(profile.person.code)}. "
                f"Key it in any time to hear your orders. Again, that's {spell(profile.person.code)}."
            )
            if form.known["alone"] is False:
                await self._may_we_call(profile, "a customer picks you")
            await self.customers(profile)
        elif wanted and any(p.id == wanted for p, _ in self.market.ranked(profile.request)):
            await self._haggle_with(profile, wanted)
        else:
            await self.providers(profile)

    async def _may_we_call(self, profile: Profile, when: str) -> None:
        """Having called us doesn't mean that our AI may call back, so ask."""
        person = profile.person
        if not person.phone or person.may_call:
            return
        person.may_call = await self.choice(
            f"May I call this number, with this AI voice, when {when}? You can stop it any time."
        )
        self.market.save(profile)

    def _online(self) -> str:
        return "You can also fill it in on our website."

    # A customer looking for a provider

    async def providers(self, profile: Profile) -> None:
        found = self.market.search(profile.request, profile)
        cards = [c for c in found["in_budget"] + found["close"] if not c["tried"]]
        if not cards:
            await self._nobody(profile, found["too_dear"])
            return
        if profile.request.hands_off:
            await self._down_the_list(profile)
            return
        inside, close = len([c for c in cards if not c["over_minor"]]), 0
        close = len(cards) - inside
        lead = f"I found {inside} in your budget" if inside else "Nobody is inside your budget"
        lead += f" and {close} just over it. " if inside and close else ""
        lead += f", but {close} just over it. " if not inside else "" if close else ". "
        place, misses = 0, 0
        text = lead + describe(cards[0]) + " Shall I haggle with them, or do you want the next one?"
        while misses < MOST_MISSES:
            heard = await self.ask(text)
            picked = chosen(heard, len(cards))
            if HANDS_OFF.search(heard) or BEST.search(heard):
                profile.request.hands_off = True
                self.market.save(profile)
                await self._down_the_list(profile)
                return
            if CHEAPEST.search(heard):
                picked = min(range(len(cards)), key=lambda i: cards[i]["total_minor"])
            if picked is None and STOP.search(heard):
                await self._goodbye(profile)
                return
            if picked is None and AGAIN.search(heard):
                text = describe(cards[place]) + " Shall I haggle with them?"
                continue
            if picked is None and (NEXT.search(heard) or yes_or_no(heard) is False):
                if place + 1 == len(cards):
                    text = (
                        "That was the last one. Say a number to go back, or best to let me choose."
                    )
                    misses += 1
                    continue
                place += 1
                text = f"Number {place + 1}: {describe(cards[place])} Them, or the next one?"
                continue
            if picked is None and (yes_or_no(heard) or GO.search(heard)):
                picked = place
            if picked is None:
                misses += 1
                text = (
                    "Say yes to haggle with them, next to hear another, or best to let me choose."
                )
                continue
            await self._haggle_with(profile, cards[picked]["id"])
            return
        await self._goodbye(profile)

    async def _down_the_list(self, profile: Profile) -> None:
        up = self.market.next_up(profile)
        if not up:
            await self._nobody(profile, 0)
            return
        await self._may_we_call(profile, "it's settled, in case you hang up")
        name = up[0].person.name or up[0].service.title
        await self.leg.tell(f"I'll start with {name}, and work down the list until one fits.")
        await self._haggle_with(profile, up[0].id)

    async def _haggle_with(self, profile: Profile, provider_id: str) -> None:
        try:
            deal = await self.market.connect(profile, provider_id, start=False)
        except TableError as error:
            await self.leg.tell(f"That didn't work. {error}")
            await self.after(profile, None)
            return
        await self.call.live(deal, "buyer")
        await self.after(profile, deal)

    async def after(self, profile: Profile, deal: Deal | None) -> None:
        """What comes after a haggle: the order's code, the next provider, or goodbye."""
        self.call.drain()
        if deal and deal.handoff:
            code = deal.people["buyer"].code
            contact = deal.people["seller"].contact
            line = f"Reach them at {contact}. " if contact and not deal.practice else ""
            await self.leg.tell(
                f"{line}Your order code is {spell(code)}. Call back and key it in to cancel, or to say "
                f"that the job's done. Again, that's {spell(code)}. Goodbye."
            )
            return
        if deal and deal.table.status == "CANCELLED":
            await self._goodbye(profile)
            return
        up = self.market.next_up(profile)
        if not up:
            await self._nobody(profile, 0)
            return
        card = self.market.service_card(up[0], profile.request, up[1])
        self.call.more_time()
        if profile.request.hands_off:
            await self.leg.tell(f"Moving on to the next one. {describe(card)}")
        elif not await self.choice(f"Next on the list is {describe(card)} Shall I try them?"):
            await self._goodbye(profile)
            return
        await self._haggle_with(profile, up[0].id)

    async def _nobody(self, profile: Profile, too_dear: int) -> None:
        if await self._local_instead(profile, too_dear):
            return
        tried = bool(profile.tried)
        line = (
            "That was everyone who fits, and nobody could meet you. "
            if tried
            else "Nobody fits yet. "
        )
        if too_dear:
            line += f"{too_dear} cost{'s' if too_dear == 1 else ''} well over your budget. "
        if not profile.request.open:
            if await self.choice(
                line
                + "I can let providers find you instead. They'd see the job but never your budget. "
                "Shall I?"
            ):
                profile.request.open = True
                self.market.save(profile)
                await self._may_we_call(profile, "a provider wants the job")
                line = "Your request is open. "
            else:
                line = ""
        await self._goodbye(profile, line)

    async def _local_instead(self, profile: Profile, too_dear: int) -> bool:
        """With nobody left on Hagglebot, offer businesses from Google Maps. True if the caller took them."""
        request = profile.request
        if request.where == ["remote"] or not self.deals.outside.has_places:
            return False
        try:
            places = await self.deals.outside.places(request.need, request.trade, request.area)
        except OutsideError:
            return False
        if not places:
            return False
        await self.call.show({"places": places})
        dear = f"{too_dear} on Hagglebot cost well over your budget. " if too_dear else ""
        some = "Nobody else" if profile.tried else "Nobody"
        if not await self.choice(
            f"{some} on Hagglebot fits. {dear}Google Maps lists {len(places)} local businesses. Want to hear them?"
        ):
            return False
        if again := await self.browse.local(places):
            await self.browse.start(again)
        return True

    async def _goodbye(self, profile: Profile, line: str = "") -> None:
        code = spell(profile.person.code)
        await self.leg.tell(f"{line}Your code is {code}, so you can pick this up any time. {BYE}")

    # A provider looking for customers

    async def customers(self, profile: Profile) -> None:
        cards = [c for c in self.market.find_customers(profile) if not c["tried"]]
        if not cards:
            line = "No open requests fit right now, but customers can already find you. "
            await self.leg.tell(line + BYE)
            return
        text = f"{len(cards)} open request{'s' if len(cards) > 1 else ''} could fit. "
        for place, card in enumerate(cards):
            text += describe_request(card)
            text += f" Your usual price for that is {dollars(card['your_price_minor'])}. Shall I haggle for it?"
            heard = await self.ask(text)
            if STOP.search(heard):
                break
            if yes_or_no(heard) and not NEXT.search(heard) or GO.search(heard):
                await self._haggle_for(profile, card)
                return
            text = "" if place + 1 < len(cards) else text
        await self.leg.tell(BYE)

    async def _haggle_for(self, profile: Profile, card: dict) -> None:
        try:
            deal = await self.market.connect(profile, card["id"], start=False)
        except TableError as error:
            await self.leg.tell(f"That didn't work. {error} {BYE}")
            return
        if deal.table.mandates["buyer"].auto_close:
            await self.call.live(deal, "seller")
            self.call.drain()
        if deal.handoff:
            code = spell(deal.people["seller"].code)
            await self.leg.tell(f"Your code for this order is {code}. Goodbye.")
        elif deal.table.status in FINISHED:
            await self.leg.tell(f"There may be others soon. {BYE}")
        else:
            await self.leg.tell(f"I've asked them to join. You'll hear when they do. {BYE}")

    # Coming back with a code

    async def back(self, profile: Profile) -> None:
        """Someone keyed in their own code."""
        hello = f"Welcome back{', ' + profile.person.name if profile.person.name else ''}. "
        await self.call.show_page(profile)
        provider = profile.kind == "provider"
        menu = (
            "Say customers to hear who's looking, orders, price to change your price, or pause."
            if provider
            else "Say search to look again, orders, or tell me a new budget."
        )
        text = hello + menu
        for _ in range(6):
            heard = await self.ask(text)
            money = money_in(heard)
            if ORDERS.search(heard):
                await self.orders(profile)
                return
            if money:
                text = f"{self._new_price(profile, money[-1])} {menu}"
            elif provider and re.search(r"\bprice\b", heard, re.IGNORECASE):
                text = "What's your new usual price?"
            elif provider and (PAUSE.search(heard) or RESUME.search(heard)):
                profile.service.paused = bool(PAUSE.search(heard))
                self.market.save(profile)
                state = (
                    "You're hidden from search now."
                    if profile.service.paused
                    else "You're back in search."
                )
                text = f"{state} {menu}"
            elif SEARCH.search(heard):
                if provider:
                    await self.customers(profile)
                else:
                    profile.tried = []
                    await self.providers(profile)
                return
            elif STOP.search(heard):
                break
            else:
                text = f"Sorry, I didn't catch that. {menu}"
        await self.leg.tell(BYE)

    def _new_price(self, profile: Profile, minor: int) -> str:
        try:
            if profile.kind == "customer":
                values = profile.request.model_dump() | {"budget_minor": minor}
                self.market.change(profile, type(profile.request)(**values))
                return f"Your budget is {dollars(minor)} now, just between us."
            values = profile.service.model_dump() | {"price_minor": minor}
            self.market.change(profile, type(profile.service)(**values))
            return f"Your usual price is {dollars(minor)} now."
        except (TermError, TableError) as error:
            return str(error)
        except ValueError:
            return f"I heard {dollars(minor)}, which seems off."

    async def orders(self, profile: Profile) -> None:
        role: Role = "buyer" if profile.kind == "customer" else "seller"
        open_now = [d for d in self.market.orders(profile) if d.handoff and d.handoff.open]
        if not open_now:
            await self.leg.tell(f"You have no open orders. {BYE}")
            return
        for place, deal in enumerate(open_now):
            last = place + 1 == len(open_now)
            if last or await self.choice(f"{self._summary(deal)} Is it about this one?"):
                await self.order(deal, role)
                return

    # One agreed order

    @staticmethod
    def _summary(deal: Deal) -> str:
        table = deal.table
        package = describe_package(table.listing, table.terms.options)
        with_what = f" with {package}" if package else ""
        return f"{table.listing.title}, {dollars(table.terms.price_minor)}{with_what}."

    async def order(self, deal: Deal, role: Role) -> None:
        handoff, service = deal.handoff, deal.table.listing.kind == "service"
        paid = deal.table.status == "PAID"
        text = f"Here's your order. {self._summary(deal)} "
        if handoff.cancel_asked and role == "seller":
            why = f" They said: {handoff.cancel_reason}." if handoff.cancel_reason else ""
            agreed = await self.choice(f"{text}The customer asked to cancel.{why} Do you agree?")
            await self._try(self.deals.answer_cancel(deal, agreed))
            line = (
                "It's cancelled, and their money is on its way back."
                if agreed
                else "The order stands."
            )
            await self.leg.tell(f"{line} {BYE}")
            return
        text += "Say cancel to call it off, or done once " + (
            "the job's finished." if service else "it's handed over."
        )
        for _ in range(MOST_MISSES):
            heard = await self.ask(text)
            if CANCEL.search(heard):
                await self._cancel(deal, role, paid)
                return
            if DONE.search(heard):
                await self._finish(deal, role, paid)
                return
            if STOP.search(heard):
                break
            text = "Say cancel, or done. You can also just hang up."
        await self.leg.tell(BYE)

    async def _cancel(self, deal: Deal, role: Role, paid: bool) -> None:
        price = dollars(deal.table.terms.price_minor)
        free = deal.handoff.free_to_cancel(role, paid, deal.table.listing.cancel_hours)
        if not free:
            question = "It's past the free cancellation time, so the other side has to agree. Shall I ask them?"
        elif not paid:
            question = "Nobody has been charged. Shall I cancel it?"
        elif role == "buyer":
            question = f"You'd get {price} back. Shall I cancel it?"
        else:
            question = f"The customer gets {price} back. Shall I cancel it?"
        if not await self.choice(question):
            await self.leg.tell(f"Okay, the order stands. {BYE}")
            return
        if await self._try(self.deals.cancel_order(deal, role, "")):
            line = "I've asked them, and the order stands until they agree."
            if not deal.handoff.cancel_asked:
                line = "It's cancelled" + (f", and {price} is on its way back." if paid else ".")
            await self.leg.tell(f"{line} {BYE}")

    async def _finish(self, deal: Deal, role: Role, paid: bool) -> None:
        if role == "seller":
            digits = "".join(
                re.findall(
                    r"\d",
                    await self.call.digits_from(
                        "Key in the 4-digit code the customer gave you.", 4
                    ),
                )
            )
            if await self._try(self.deals.confirm_handoff(deal, "seller", digits)):
                await self.leg.tell(f"That's right, so it's complete. {BYE}")
            return
        question = "Is everything done? " + (
            "This releases the payment." if paid else "This closes the order."
        )
        if not await self.choice(question):
            await self.leg.tell(f"Okay, I'll leave it open. {BYE}")
        elif await self._try(self.deals.confirm_handoff(deal, "buyer")):
            await self.leg.tell(f"All done. {BYE}")

    async def _try(self, work) -> bool:
        try:
            await work
            return True
        except (HandoffError, TableError, PaymentError) as error:
            await self.leg.tell(f"{error} {BYE}")
            return False
