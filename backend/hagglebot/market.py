"""The marketplace: who offers what, who needs what, and moving from one provider to the next.

A customer picks a provider, or lets their agent work down the ranked list. Each try is a normal deal, with the same
table, guard, approvals, payment and email as any other. When a haggle ends without a deal, the next provider on the
list is tried, until one works out or the list ends.
"""

import asyncio
import hmac
import logging
import secrets
from typing import TYPE_CHECKING

from .domain import MAX_MINOR, Role
from .mailer import notice
from .people import Person, Profile, new_code
from .samples import CUSTOMERS, PROVIDERS
from .search import Match, Record, fits, interest, match
from .services import (
    TRADES,
    Request,
    Service,
    customer_mandate,
    listing_for,
    provider_mandate,
    total,
    understand,
)
from .table import TableError

if TYPE_CHECKING:
    from .deals import Deal, Deals

log = logging.getLogger(__name__)
MAX_PROFILES = 5_000
# How often the same two people may haggle. More would let someone feel out a private limit.
TRIES_PER_PAIR = 3
# How many providers an agent tries by itself before it comes back to its person.
MOST_IN_A_ROW = 6
SHOWN = 20
FINISHED = ("ACCEPTED", "PAID", "NO_DEAL", "CANCELLED")


class Marketplace:
    def __init__(self, deals: "Deals"):
        self.deals = deals
        self.profiles: dict[str, Profile] = {}
        for index, (name, service) in enumerate(PROVIDERS):
            person = Person(name=name, simulated=True)
            key = f"sample-provider-{index}"
            self.profiles[key] = Profile(key, "provider", person, service=service)
        for index, (name, request) in enumerate(CUSTOMERS):
            person = Person(name=name, simulated=True)
            key = f"sample-customer-{index}"
            self.profiles[key] = Profile(key, "customer", person, request=request)

    def restore(self) -> None:
        for data in self.deals.store.profiles():
            try:
                profile = Profile.load(data)
            except (ValueError, KeyError, TypeError):
                log.exception("skipping an unreadable profile")
                continue
            self.profiles[profile.id] = profile

    # Profiles

    def join(self, person: Person, wants: Service | Request) -> Profile:
        if len(self.profiles) >= MAX_PROFILES:
            raise TableError("The marketplace is full right now. Please try again tomorrow.")
        while person.code in self.deals.codes():
            person.code = new_code()
        profile = Profile(secrets.token_urlsafe(9), "customer", person)
        self._fill(profile, wants)
        self.profiles[profile.id] = profile
        self.save(profile)
        return profile

    @staticmethod
    def _fill(profile: Profile, wants: Service | Request) -> None:
        if isinstance(wants, Service):
            profile.kind, profile.service = "provider", wants
        else:
            profile.kind, profile.request = "customer", wants

    def change(self, profile: Profile, wants: Service | Request) -> None:
        """New wishes mean a new search, so providers who fell through may be tried again."""
        if isinstance(wants, Service) != (profile.kind == "provider"):
            raise TableError("This profile is for the other side. Please make a new one.")
        if self.current(profile):
            raise TableError("Your agent is haggling right now. Please wait until it's done.")
        self._fill(profile, wants)
        profile.tried = []
        self.save(profile)

    def leave(self, profile: Profile) -> None:
        """Take a profile down. Orders that were agreed stay on their own pages."""
        if self.current(profile):
            raise TableError("Your agent is haggling right now. Please wait until it's done.")
        self.profiles.pop(profile.id, None)
        self.deals.store.forget(profile.id)

    def save(self, profile: Profile) -> None:
        if not profile.simulated:
            self.deals.store.save_profile(profile.id, profile.dump())

    def _find(self, attribute: str, value: str) -> Profile | None:
        for profile in self.profiles.values():
            known = getattr(profile.person, attribute)
            if not profile.simulated and hmac.compare_digest(known.encode(), value.encode()):
                return profile
        return None

    def by_token(self, token: str) -> Profile | None:
        return self._find("token", token)

    def by_code(self, code: str) -> Profile | None:
        return self._find("code", code)

    # Their deals

    def orders(self, profile: Profile) -> list["Deal"]:
        """Newest first."""
        found = [self.deals.deals[d] for d in profile.deals if d in self.deals.deals]
        return sorted(found, key=lambda d: d.created_at, reverse=True)

    def current(self, profile: Profile) -> "Deal | None":
        """The haggle this person is in or has been asked to join."""
        return next((d for d in self.orders(profile) if d.table.status not in FINISHED), None)

    def record(self, provider: Profile) -> Record:
        done = [d.handoff for d in self.orders(provider) if d.handoff and not d.practice]
        return Record(
            finished=sum(h.state == "COMPLETE" for h in done),
            cancelled=sum(h.cancelled_by == "seller" for h in done),
        )

    # Searching

    def ranked(self, request: Request) -> list[tuple[Profile, Match]]:
        """Best first: inside the budget, then just outside, with real people before samples."""
        found = []
        for profile in self.profiles.values():
            if not profile.service or profile.service.paused:
                continue
            if hit := match(profile.service, request, self.record(profile)):
                found.append((profile, hit))
        found.sort(
            key=lambda f: (f[1].over_minor > 0, f[0].simulated, -f[1].score, f[1].price_minor)
        )
        return found

    def _too_dear(self, request: Request) -> int:
        anything = request.model_copy(update={"budget_minor": MAX_MINOR})
        return len(self.ranked(anything)) - len(self.ranked(request))

    def search(self, request: Request, profile: Profile | None = None) -> dict:
        cards = [
            self.service_card(provider, request, hit)
            | {"tried": bool(profile and provider.id in profile.tried)}
            for provider, hit in self.ranked(request)[:SHOWN]
        ]
        return {
            "in_budget": [c for c in cards if c["over_minor"] == 0],
            "close": [c for c in cards if c["over_minor"] > 0],
            # Only how many. Their prices would be of no use.
            "too_dear": self._too_dear(request),
        }

    def browse(self, text: str, area: str = "") -> dict:
        """A search in plain words, with no profile. Tells the page what it understood."""
        heard = understand(text)
        if area:
            heard["area"] = area
        fields = {k: v for k, v in heard.items() if k != "budget_minor"}
        fields["need"] = heard.get("need", "") if len(heard.get("need", "")) > 2 else text[:160]
        request = Request(
            **fields, budget_minor=min(MAX_MINOR, heard.get("budget_minor", MAX_MINOR))
        )
        return {"heard": heard, **self.search(request)}

    def find_customers(self, provider: Profile) -> list[dict]:
        """Open requests that this provider could do. The budget plays no part and isn't shown."""
        service = provider.service
        found = []
        for profile in self.profiles.values():
            request = profile.request
            if not request or not request.open or not fits(service, request):
                continue
            if self.current(profile) and not profile.simulated:
                continue
            score = interest(service, request)
            found.append((profile.simulated, -score, profile, score))
        found.sort(key=lambda f: f[:2])
        return [
            self.request_card(p, score)
            | {
                "your_price_minor": total(service, service.price_minor, p.request),
                "tried": p.id in provider.tried,
            }
            for _, _, p, score in found[:SHOWN]
        ]

    # What the other side may see

    def service_card(self, profile: Profile, request: Request, hit: Match) -> dict:
        service, record = profile.service, self.record(profile)
        return {
            "id": profile.id,
            "name": profile.person.name,
            "simulated": profile.simulated,
            "title": service.title,
            "about": service.about,
            "trade": TRADES[service.trade][0] if service.trade else "",
            "price_minor": service.price_minor,
            "unit": service.unit,
            "total_minor": hit.price_minor,
            "over_minor": hit.over_minor,
            "score": hit.score,
            "why": hit.why,
            "unsure": hit.unsure,
            "when": list(service.when),
            "where": list(service.where),
            "areas": service.areas,
            "cancel_hours": service.cancel_hours,
            "ask_first": service.ask_first,
            "finished": record.finished,
        }

    @staticmethod
    def request_card(profile: Profile, score: int) -> dict:
        request = profile.request
        shown = request.model_dump(include={"need", "hours", "when", "where", "area", "must"})
        trade = TRADES[request.trade][0] if request.trade else ""
        return {
            "id": profile.id,
            "simulated": profile.simulated,
            "trade": trade,
            "score": score,
            "answers_now": request.hands_off,
            **shown,
        }

    # Haggling

    def pair(self, profile: Profile, other_id: str) -> tuple[Profile, Profile]:
        """The customer and the provider, whichever of them is asking."""
        other = self.profiles.get(other_id)
        if other is None or other.kind == profile.kind or (other.simulated and profile.simulated):
            raise TableError("They're not in the marketplace any more.")
        return (profile, other) if profile.kind == "customer" else (other, profile)

    async def connect(self, profile: Profile, other_id: str, *, start: bool = True) -> "Deal":
        """Open a haggle between two profiles. `start` is off when a caller should join it first."""
        customer, provider = self.pair(profile, other_id)
        request, service = customer.request, provider.service
        if any(p is not None and self.current(p) for p in (customer,) if not p.simulated):
            mine = profile is customer
            raise TableError(
                "Your agent is already haggling with someone."
                if mine
                else "They're haggling with someone else right now."
            )
        if (
            service.paused
            or (profile is provider and not request.open)
            or not fits(service, request)
        ):
            raise TableError("This one isn't a match any more.")
        if customer.tries.get(provider.id, 0) >= TRIES_PER_PAIR and not provider.simulated:
            raise TableError("You two have haggled enough times. Please pick someone else.")

        listing = listing_for(service, request)
        people = {
            "buyer": self._party(customer),
            "seller": self._party(provider),
        }
        practice = customer.simulated or provider.simulated
        deal = self.deals.create(listing, people, practice=practice)
        deal.customer_id, deal.provider_id = customer.id, provider.id
        for one, two in ((customer, provider), (provider, customer)):
            if not one.simulated:
                one.deals.append(deal.id)
                one.tried = [t for t in one.tried if t != two.id] + [two.id]
                one.tries[two.id] = one.tries.get(two.id, 0) + 1
                self.save(one)
        try:
            await self.deals.seat(deal, provider_mandate(service, request, listing))
            buyer = customer_mandate(request, listing)
            if start:
                await self.deals.seat(deal, buyer)
            else:
                await self.deals.seat_only(deal, buyer)
        except TableError:
            deal.table.cancel("the terms don't meet")
            self.deals.changed(deal)
            raise
        await self._ask_to_join(deal, profile, customer, provider)
        return deal

    @staticmethod
    def _party(profile: Profile) -> Person:
        one = profile.person
        return Person(
            name=one.name,
            email=one.email,
            phone=one.phone,
            may_call=one.may_call,
            contact=one.contact or one.phone,
            simulated=one.simulated,
            account_id=one.account_id,
            account_ready=one.account_ready,
        )

    async def _ask_to_join(
        self, deal, asking: Profile, customer: Profile, provider: Profile
    ) -> None:
        """Someone who wants a say in every deal gets a link to the haggle."""
        for role, one in (("buyer", customer), ("seller", provider)):
            if one is asking or one.simulated or deal.table.mandates[role].auto_close:
                continue
            what = deal.table.listing
            words = notice(
                f"Someone wants to haggle: {what.title}",
                "A provider would like to do your job."
                if role == "buyer"
                else "A customer picked you.",
                [
                    ("Job", ". ".join(what.job)),
                    ("Join by phone", f"Call and key in {deal.people[role].code}."),
                    ("Join online", self.deals.page_of(deal, role)),
                ],
            )
            if one.person.email:
                await self.deals.mailer.send(one.person.email, *words)
            if one.person.may_call and one.person.phone and self.deals.call_to_join:
                self.deals.keep(asyncio.create_task(self.deals.call_to_join(deal, role)))

    def next_up(self, customer: Profile) -> tuple[Profile, Match] | None:
        """The best provider this customer hasn't tried. One who has to be called over is only tried by choice."""
        for provider, hit in self.ranked(customer.request):
            if provider.id not in customer.tried and not provider.service.ask_first:
                return provider, hit
        return None

    async def move_on(self, customer: Profile, *, start: bool = True) -> "Deal | None":
        """Haggle with the next provider on the list, or return None when the search is over."""
        if self.current(customer):
            return self.current(customer)
        for _ in range(MOST_IN_A_ROW):
            if not (up := self.next_up(customer)):
                return None
            try:
                return await self.connect(customer, up[0].id, start=start)
            except TableError as error:
                log.info("skipping a provider: %s", error)
                if up[0].id not in customer.tried:
                    customer.tried.append(up[0].id)
        return None

    async def finished(self, deal: "Deal") -> None:
        """A haggle ended. Without a deal, a hands-off customer's agent carries on by itself."""
        customer = self.profiles.get(deal.customer_id)
        if deal.table.status != "NO_DEAL" or not customer or not customer.request.hands_off:
            return
        leg = deal.room.legs.get("buyer") if deal.room else None
        if customer.simulated or (leg and leg.open):
            return  # They're on the phone, and the call moves on with them.
        if len(customer.tried) % MOST_IN_A_ROW and await self.move_on(customer):
            return
        if customer.person.email:
            words = notice(
                f"No match yet: {customer.request.need}",
                "Your agent tried everyone it could, and nobody could meet you yet. Nobody was charged.",
                [
                    ("Tried", str(len(customer.tried))),
                    ("What helps", "A higher budget, more days, or letting providers find you."),
                    ("Your page", self.page_of(customer)),
                ],
            )
            await self.deals.mailer.send(customer.person.email, *words)

    def page_of(self, profile: Profile) -> str:
        return f"{self.deals.settings.public_url}/#/services/{profile.person.token}"

    def link(self, deal: "Deal", role: Role) -> str | None:
        """The token of this person's own profile, if the deal came from there and it still exists."""
        owner = self.profiles.get(deal.customer_id if role == "buyer" else deal.provider_id)
        return owner.person.token if owner and not owner.simulated else None

    # A person's own page

    def view(self, profile: Profile) -> dict:
        role = "buyer" if profile.kind == "customer" else "seller"
        orders = []
        for deal in self.orders(profile):
            terms, them = deal.table.terms, deal.people["seller" if role == "buyer" else "buyer"]
            agreed = deal.table.status in ("ACCEPTED", "PAID")
            orders.append(
                {
                    "token": deal.people[role].token,
                    "title": deal.table.listing.title,
                    "job": deal.table.listing.job,
                    "with": them.name,
                    "simulated": them.simulated,
                    "status": deal.table.status,
                    "state": deal.handoff.state if deal.handoff else None,
                    "price_minor": terms.price_minor if terms and agreed else None,
                }
            )
        shown = {
            "kind": profile.kind,
            "name": profile.person.name,
            "email": profile.person.email,
            "contact": profile.person.contact,
            "code": profile.person.code,
            "service": profile.service.model_dump() if profile.service else None,
            "request": profile.request.model_dump() if profile.request else None,
            "orders": orders,
        }
        if profile.kind == "provider":
            return shown | {"customers": self.find_customers(profile)}
        up = self.next_up(profile)
        return shown | {
            "found": self.search(profile.request, profile),
            "next": up[0].id if up else None,
        }
