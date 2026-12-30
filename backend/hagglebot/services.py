"""What people look for and what providers offer in the marketplace, and how both turn into a haggle.

A budget and a provider's lowest price are private. Everything else here can be shown to the other side.
"""

import re
from collections.abc import Sequence
from typing import Annotated, Literal

from pydantic import Field, model_validator

from .advisor import apply_wishes
from .custom import TermError, TermInput, build_issues, check_claims, check_public
from .domain import MAX_MINOR, Issue, Listing, Mandate, Option, Strict, Style
from .listen import wishes_by_rule
from .money import UNITS, WORDS, amounts
from .points import COMMON, problem, tidy

When = Literal["weekday", "evening", "weekend"]
Where = Literal["visit", "shop", "remote"]
Line = Annotated[str, Field(min_length=2, max_length=160)]
MOST_HOURS = 40

WHEN = Issue(
    id="when",
    label="When",
    options=[
        Option(
            id="weekday",
            label="weekday",
            phrase="weekday service",
            keywords=["monday", "tuesday", "wednesday", "thursday", "friday", "daytime"],
        ),
        Option(
            id="evening",
            label="evening",
            phrase="evening service",
            keywords=["tonight", "after work", "night", "late"],
        ),
        Option(
            id="weekend",
            label="weekend",
            phrase="weekend service",
            keywords=["saturday", "sunday"],
        ),
    ],
)
WHERE = Issue(
    id="where",
    label="Where",
    options=[
        Option(
            id="visit",
            label="home visit",
            phrase="a home visit",
            keywords=["my place", "my house", "my home", "come over", "come to me", "on site"],
        ),
        Option(
            id="shop",
            label="at the shop",
            phrase="a visit to the shop",
            keywords=["shop", "studio", "your place", "drop it off", "come to you"],
        ),
        Option(
            id="remote",
            label="online",
            phrase="everything online",
            keywords=["remote", "remotely", "zoom", "video call", "over the phone"],
        ),
    ],
)

# Each trade with the words people use for it.
TRADES: dict[str, tuple[str, str]] = {
    "cleaning": ("Cleaning", "clean cleaner cleaning maid housekeeper tidy scrub mop vacuum windows carpet"),
    "plumbing": ("Plumbing", "plumber plumbing pipe leak leaking toilet faucet tap drain sink boiler clogged"),
    "electrical": ("Electrical", "electrician electrical wiring outlet socket breaker lighting fuse"),
    "handyman": ("Handyman", "handyman assemble assembly furniture mount shelf shelves drywall door hang ikea"),
    "moving": ("Moving", "mover movers moving move haul hauling truck van boxes junk"),
    "garden": ("Garden", "lawn mow mowing garden gardener gardening yard hedge weeds tree landscaping leaves snow"),
    "painting": ("Painting", "painter paint painting walls ceiling decorate decorator wallpaper"),
    "tutoring": ("Tutoring", "tutor tutoring teach teacher math algebra calculus homework exam sat essay spanish english"),
    "music": ("Music lessons", "guitar piano violin drums singing voice music lesson lessons"),
    "photo": ("Photography", "photographer photography photo photos portrait headshot headshots video videographer"),
    "pets": ("Pet care", "dog cat pet walker walking sitter grooming groomer puppy"),
    "beauty": ("Hair and beauty", "hair haircut barber stylist braid braids nails manicure makeup lashes"),
    "food": ("Catering", "cater catering chef cook cooking cake baker bake meal meals bartender"),
    "design": ("Design and web", "website web logo design designer graphic developer app branding"),
    "repair": ("Phone and computer repair", "laptop phone computer screen repair virus printer wifi battery iphone"),
    "car": ("Car repair", "car mechanic brakes oil tires tire engine detailing auto bumper"),
    "fitness": ("Fitness", "trainer training fitness yoga workout gym coach pilates"),
    "events": ("Events", "dj party wedding event planner balloon entertainer magician clown"),
}  # fmt: skip


def stems(text: str) -> set[str]:
    """Words cut down so that "cleaner" and "cleaning" meet."""
    found = set()
    for word in re.findall(r"[a-z]{3,}", text.lower()):
        for ending in ("ings", "ing", "ers", "er", "es", "ed", "s"):
            if word.endswith(ending) and len(word) - len(ending) >= 3:
                word = word[: -len(ending)]
                break
        found.add(word.rstrip("e"))
    return found


TRADE_STEMS = {trade: stems(words) for trade, (_, words) in TRADES.items()}
# "A voice lesson" and "a car" are weaker signs than "photographer", so a trade's own name counts double.
OWN_NAME = {trade: stems(f"{trade} {words.split()[0]}") for trade, (_, words) in TRADES.items()}


def trade_of(text: str) -> str:
    """The trade a sentence is about, or an empty string."""
    said = stems(text)
    scores = {t: len(said & s) + len(said & OWN_NAME[t]) for t, s in TRADE_STEMS.items()}
    best = max(scores, key=scores.get)
    return best if scores[best] else ""


def useful_words(text: str) -> set[str]:
    words = re.findall(r"[a-z]+", text.lower())
    kept = " ".join(w for w in words if w not in COMMON)
    return stems(kept) - stems("need want job service help someone please")


class Service(Strict):
    """What one provider offers."""

    title: str = Field(min_length=3, max_length=80)
    about: str = Field(default="", max_length=600)
    trade: str = Field(default="", max_length=20)
    price_minor: int = Field(ge=100, le=MAX_MINOR)
    unit: Literal["job", "hour"] = "job"
    # Private: the least they'd take, and how much more each choice costs them.
    floor_minor: int = Field(ge=100, le=MAX_MINOR)
    when: dict[When, Annotated[int, Field(ge=0, le=MAX_MINOR)]] = Field(min_length=1)
    where: dict[Where, Annotated[int, Field(ge=0, le=MAX_MINOR)]] = Field(min_length=1)
    # Cities or ZIP codes. Empty means anywhere.
    areas: list[Annotated[str, Field(min_length=2, max_length=60)]] = Field(
        default_factory=list, max_length=8
    )
    terms: list[TermInput] = Field(default_factory=list, max_length=2)
    say: list[Line] = Field(default_factory=list, max_length=4)
    keep: list[Line] = Field(default_factory=list, max_length=4)
    style: Style = "friendly"
    # Free cancellation for this long after both sides agree. Later it takes the provider's yes.
    cancel_hours: Literal[0, 24, 72] = 24
    # Off lets the agent close inside the range while the provider is busy.
    ask_first: bool = False
    paused: bool = False

    @model_validator(mode="after")
    def check(self):
        if self.floor_minor > self.price_minor:
            raise TermError("The least you'd take can't be more than your usual price.")
        self.title = check_claims(" ".join(self.title.split()))
        self.about = check_claims(self.about.strip())
        self.trade = self.trade if self.trade in TRADES else trade_of(f"{self.title} {self.about}")
        self.areas = [" ".join(a.split()) for a in self.areas if a.strip()]
        self.say, self.keep = points(self.say, self.floor_minor), points(self.keep)
        build_issues([], self.terms)  # Refuses a term that agents couldn't say.
        return self


class Request(Strict):
    """What one customer is looking for."""

    need: str = Field(min_length=3, max_length=160)
    trade: str = Field(default="", max_length=20)
    budget_minor: int = Field(ge=100, le=MAX_MINOR)
    # Only matters for services priced by the hour.
    hours: int = Field(default=2, ge=1, le=MOST_HOURS)
    # What works for them. Empty means anything does.
    when: list[When] = Field(default_factory=list, max_length=3)
    where: list[Where] = Field(default_factory=list, max_length=3)
    area: str = Field(default="", max_length=60)
    must: list[Line] = Field(default_factory=list, max_length=6)
    say: list[Line] = Field(default_factory=list, max_length=4)
    keep: list[Line] = Field(default_factory=list, max_length=4)
    style: Style = "friendly"
    # Close inside the budget without asking, and move on to the next provider alone.
    hands_off: bool = False
    # Let providers find this request. They never see the budget.
    open: bool = False

    @model_validator(mode="after")
    def check(self):
        self.need = check_public(" ".join(self.need.split()))
        self.must = [check_public(m.strip()) for m in self.must if m.strip()]
        self.trade = self.trade if self.trade in TRADES else trade_of(self.need)
        self.area = " ".join(self.area.split())
        self.say, self.keep = points(self.say, self.budget_minor), points(self.keep)
        return self


def points(given: Sequence[str], limit_minor: int | None = None) -> list[str]:
    """Reasons worded the way an agent says them. One that would give a limit away is refused."""
    worded = [t for p in given if (t := tidy(p))]
    for point in worded if limit_minor else ():
        if why := problem(point, limit_minor):
            raise TermError(f'I can\'t say "{point}", because {why}.')
    return worded


def total(service: Service, minor: int, request: Request | None) -> int:
    hours = request.hours if request and service.unit == "hour" else 1
    return min(MAX_MINOR, minor * hours)


def _offered(issue: Issue, options: dict[str, int]) -> Issue:
    return issue.model_copy(update={"options": [o for o in issue.options if o.id in options]})


def job_of(service: Service, request: Request) -> list[str]:
    """The order in words. It's part of what both sides approve."""
    hours = f"{request.hours} hour{'s' if request.hours > 1 else ''}"
    job = [request.need, *request.must]
    job += [hours] if service.unit == "hour" else []
    return job + ([f"Area: {request.area}"] if request.area else [])


def listing_for(service: Service, request: Request) -> Listing:
    issues = [_offered(WHEN, service.when), _offered(WHERE, service.where)]
    return Listing(
        kind="service",
        title=service.title,
        description=service.about,
        asking_minor=total(service, service.price_minor, request),
        issues=issues + build_issues([], service.terms),
        job=job_of(service, request),
        cancel_hours=service.cancel_hours,
    )


def provider_mandate(service: Service, request: Request, listing: Listing) -> Mandate:
    def worth(extra: dict[str, int]) -> dict[str, int]:
        """The cheapest choice for them is worth the most."""
        return {o: max(extra.values()) - cost for o, cost in extra.items()}

    values = {i.id: {o.id: 0 for o in i.options} for i in listing.issues}
    values |= {"when": worth(service.when), "where": worth(service.where)}
    return Mandate(
        role="seller",
        limit_minor=total(service, service.floor_minor, request),
        values=values,
        style=service.style,
        auto_close=not service.ask_first,
        say=service.say,
        keep=service.keep,
    )


def customer_mandate(request: Request, listing: Listing) -> Mandate:
    values = {i.id: {o.id: 0 for o in i.options} for i in listing.issues}
    for name, wanted in (("when", request.when), ("where", request.where)):
        values[name] = {o: 0 for o in values[name] if not wanted or o in wanted}
    own = [i for i in listing.issues if i.id not in ("when", "where")]
    if own:
        # "Bring your own supplies" also settles a term that this provider trades.
        wishes = wishes_by_rule(". ".join([request.need, *request.must]), listing)
        wishes = [w for w in wishes if w.issue in {i.id for i in own}]
        values |= {
            k: v
            for k, v in apply_wishes(values, wishes, listing).items()
            if k not in ("when", "where")
        }
    return Mandate(
        role="buyer",
        limit_minor=request.budget_minor,
        values=values,
        style=request.style,
        auto_close=request.hands_off,
        say=request.say,
        keep=request.keep,
    )


# Understanding one sentence, such as "I need a deep clean on Saturday in Pittsburgh for under 150"

ZIP = re.compile(r"\b\d{5}\b")
# Numbers that count something other than money.
COUNTS = re.compile(
    r"(?<![$\d])\b\d+[\s-]+(?:people|persons?|guests|kids|children|year|month|week|bed\w*|bath\w*|rooms?|square|sq|"
    r"windows?|boxes|items?|pages?|photos?|miles?|minutes?|dogs?|cats?|songs?|shelves|pieces?|stairs|floors?|x)\b",
    re.IGNORECASE,
)
HOURS = re.compile(
    rf"\b(\d{{1,2}}|{'|'.join(list(UNITS)[1:13])}|(?<=for )an) hours?\b", re.IGNORECASE
)
NUMBER = rf"(?:\$?\d[\d,.]*|(?:{'|'.join(sorted(WORDS, key=len, reverse=True))}|a)\b(?:[\s-]+(?:and\s+)?(?:{'|'.join(sorted(WORDS, key=len, reverse=True))})\b)*)"
PRICE = re.compile(
    r"[,.;]?\s*(?:and |but )*(?:my (?:budget|max|maximum|limit)(?: is)?|(?:i can|i'd|i could|i'll|i want to) (?:pay|spend|do|go)|"
    r"for|under|up to|at most|max(?:imum)?(?: of)?|around|about|less than|no more than|below|i have|with|budget of|"
    r"i(?:'m| am) looking to spend|usually|normally|charge|charging|it's|at)*\s*(?:(?:up to|under|around|about|at most|less than|no more than|only)\s+)*"
    + NUMBER
    + r"(?:\s*(?:k\b|dollars?|bucks))?(?:\s+(?:max(?:imum)?|tops|or less|at (?:the )?(?:most|least|lowest|minimum)|"
    r"(?:an?|per|each|for the) (?:job|hour|visit|session|time)))?",
    re.IGNORECASE,
)
DAYS = [
    ("weekend", r"weekends?|saturdays?|sundays?"),
    ("evening", r"evenings?|tonight|after work|at night|nights"),
    (
        "weekday",
        r"weekdays?|mondays?|tuesdays?|wednesdays?|thursdays?|fridays?|during the week|daytime",
    ),
]
ANY_DAY = re.compile(r"\b(?:any ?time|any day|whenever|every day|seven days)\b", re.IGNORECASE)
DAY = re.compile(
    rf",?\s*(?:\b(?:on|this|next|for|a|an|the|in|any|every|some)\s+)*\b(?:{'|'.join(p for _, p in DAYS)})\b(?:\s+(?:morning|afternoon|or|and)\b)?",
    re.IGNORECASE,
)
PLACES = [
    ("remote", r"online|remote(?:ly)?|zoom|video calls?|over the phone"),
    (
        "shop",
        r"(?:come|go|drop (?:it|them) off) (?:to|at) (?:me|you|the shop|your (?:shop|studio|place)|my (?:shop|studio|place))|(?:at|in) (?:the|my|your|a) (?:shop|studio|salon)|they come|customers? comes?",
    ),
    (
        "visit",
        r"(?:at|to) (?:my|their|your) (?:place|home|house|apartment)|home visits?|come over|i (?:go|travel|drive|come)|go to (?:them|customers?)|on site",
    ),
]
IN_AREA = re.compile(r"\b(?:in|around|near|at)\s+((?:[A-Z][\w.'-]*)(?:\s+[A-Z][\w.'-]*){0,3})")
MONTHS = {
    "January",
    "February",
    "March",
    "April",
    "May",
    "June",
    "July",
    "August",
    "September",
    "October",
    "November",
    "December",
}
LAST = re.compile(r",\s*([A-Z][a-z]+(?: [A-Z][a-z]+){0,2})\W*$")
LEAD = re.compile(
    r"^(?:(?:hi|hello|hey|um|uh|so|yeah|yes|okay|ok|well|please)[,.\s]+)*(?:(?:i(?:'m| am)?|we(?:'re| are)?|can (?:you|some(?:one|body)|anyone)|could you|help me|let's)\s+)?"
    r"(?:(?:really\s+)?(?:need|want|would like|'d like|looking for|look for|find|hire|get|book|search for|searching for|after)\s+)*"
    r"(?:me\s+)?(?:to\s+(?:find|hire|book|get)\s+)?(?:an?\s+(?:service\s+)?(?:provider|service)\s+(?:for|to|that does)\s+)?(?:(?:some(?:one|body)|a person|a service)\s+(?:to|who can|that can)\s+)?(?:(?:an?|some)\s+)?",
    re.IGNORECASE,
)  # fmt: skip


def days_in(text: str) -> list[str]:
    return [
        name
        for name, words in reversed(DAYS)
        if re.search(rf"\b(?:{words})\b", text, re.IGNORECASE)
    ]


def places_in(text: str) -> list[str]:
    return [name for name, words in PLACES if re.search(rf"\b(?:{words})\b", text, re.IGNORECASE)]


def hours_in(text: str) -> int | None:
    found = HOURS.search(text)
    if not found:
        return None
    word = found[1].lower()
    number = int(word) if word.isdigit() else UNITS.get(word, 1)
    return number if 0 < number <= MOST_HOURS else None


def area_in(text: str, asked: bool = False) -> str:
    """A city or ZIP code. When it was just asked for, a bare answer counts too."""
    if found := ZIP.search(text):
        return found[0]
    for found in [*IN_AREA.finditer(text), *LAST.finditer(text)]:
        if not days_in(found[1]) and found[1].split()[0] not in MONTHS:
            return found[1].rstrip(".")
    if not asked or re.fullmatch(r"\W*(?:no|nope|yes|yeah|none|not sure)\W*", text, re.IGNORECASE):
        return ""
    bare = re.sub(
        r"^\W*(?:(?:it's|i'm|i am|we're|that's|just|the|in|around|near|from|live)\s+)*",
        "",
        text,
        flags=re.IGNORECASE,
    )
    bare = re.split(r"[.,;?!]", bare)[0].strip()
    return bare[:60] if 1 < len(bare) and len(bare.split()) <= 5 else ""


def money_in(text: str) -> list[int]:
    return amounts(COUNTS.sub(" ", HOURS.sub(" ", ZIP.sub(" ", text))))


def need_in(text: str) -> str:
    """What they want done, without the price, the day and the place, which are kept apart."""
    area = area_in(text)
    budget = max(money_in(text), default=None)

    def drop(match: re.Match) -> str:
        """Leave out what they'd pay, but keep a number that's part of the job."""
        money = money_in(match[0])
        return " " if money and (money[0] == budget or "$" in match[0]) else match[0]

    text = PRICE.sub(drop, ZIP.sub(" ", text))
    text = HOURS.sub(" ", DAY.sub("", ANY_DAY.sub("", text)))
    for _, words in PLACES:
        text = re.sub(rf",?\s*\b(?:{words})\b", "", text, flags=re.IGNORECASE)
    if area:
        text = re.sub(rf"\s*(?:,|\b(?:in|around|near|at))\s+{re.escape(area)}\b", "", text)
    text = LEAD.sub("", " ".join(text.split()).strip(" ,.;?!"), count=1)
    text = re.sub(
        r"(?:[\s,.;]+(?:for|on|in|and|at|under|please|or|to|but|the|this))+$",
        "",
        text.strip(" ,.;?!"),
    )
    text = re.sub(r"\s+([,.;])", r"\1", " ".join(text.split()))
    return (text[:1].upper() + text[1:])[:160]


def understand(text: str) -> dict:
    """Everything one sentence says about a request. Missing parts are left out."""
    found = {"need": need_in(text), "trade": trade_of(text)}
    money = money_in(text)
    more = {
        "budget_minor": max(money) if money else None,
        "when": days_in(text),
        "where": places_in(text),
        "area": area_in(text),
        "hours": hours_in(text),
    }
    return {k: v for k, v in (found | more).items() if v}
