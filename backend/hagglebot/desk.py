"""The front desk on a call: what do you need, or what do you offer? Asks only for what is still missing.

Each form takes answers in any order. "I need a cleaner on Saturday for under 150" fills in three things at once.
The answers hold private limits, so they are read by rules on this server and never sent to an outside model.
"""

import re

from .advisor import join
from .custom import TermError
from .domain import MAX_MINOR, dollars
from .listen import FRIENDLY_NO, HANDS_OFF, HANDS_ON, NO, YES
from .money import UNITS
from .points import KEEP, merge, to_client
from .points import listen as listen_for_points
from .services import (
    ANY_DAY,
    TRADES,
    Request,
    Service,
    area_in,
    days_in,
    hours_in,
    money_in,
    need_in,
    places_in,
    trade_of,
    understand,
)

SEEKS = re.compile(
    r"\b(?:need|looking for|look for|find|search|hire|book|want|get me|help me)\b",
    re.IGNORECASE,
)
OFFERS = re.compile(
    r"\b(?:(?:i|we) (?:want to |would like to |'d like to )?(?:offer|provide|sell my)|offer(?:ing)?|"
    r"(?:i'm|i am|as) an? (?:service )?provider|sign me up|list my|my (?:service|business)|"
    r"(?:find|need|want|looking for) (?:me )?(?:customers?|clients?|work|jobs?))\b",
    re.IGNORECASE,
)
# "I'm a plumber" offers something unless "I need" is in there too.
WORKS_AS = re.compile(
    r"\b(?:(?:i|we) (?:do|run|fix|clean|teach)|i'm an?|i am an?|we(?:'re| are))\b", re.IGNORECASE
)
ANY = re.compile(
    r"\b(?:any ?(?:time|day|where|thing|one)?|either|whenever|wherever|whatever|flexible|doesn't matter|don't (?:mind|care)|"
    r"all of (?:them|those)|every day|no preference|both|all three)\b",
    re.IGNORECASE,
)
NOTHING = re.compile(
    r"^\W*(?:no|nope|nah|nothing|none|that's (?:it|all)|not really|i'm good|skip)\b", re.IGNORECASE
)
MUST = re.compile(r"\b(?:must|has to|have to|needs? to|should|include|with|bring)\b", re.IGNORECASE)
HOURLY = re.compile(r"\b(?:an|per|every|each|by the) hour\b|\bhourly\b", re.IGNORECASE)
# Where a must-have ends and something private or a point to make begins.
ASIDE = re.compile(
    r"[.;]\s+|,?\s+(?:and|but|also|so)\s+(?=(?:i|i'\w+|we|my|don't|do not|never|please|tell|say|mention|keep)\b)|"
    r",\s+(?=(?:i|i'\w+|we|my|don't|do not|never|please|tell|say|mention|keep)\b)",
    re.IGNORECASE,
)
LEAST = re.compile(
    r"\b(?:lowest|least|minimum|as low as|down to|no less than|not (?:go )?(?:below|under)|floor)\b",
    re.IGNORECASE,
)
DAY_NAMES = {"weekday": "weekdays", "evening": "evenings", "weekend": "weekends"}
PLACE_NAMES = {"visit": "at the customer's place", "shop": "at your shop", "remote": "online"}


def yes_or_no(text: str) -> bool | None:
    if NO.search(text) and not FRIENDLY_NO.search(text):
        return False
    return True if YES.search(text) else None


def side_of(text: str) -> str:
    """Whether someone needs a service or offers one, or an empty string."""
    if OFFERS.search(text):
        return "provider"
    if trade := trade_of(text):
        return (
            "provider" if trade and WORKS_AS.search(text) and not SEEKS.search(text) else "customer"
        )
    return ""


def spell(code: str) -> str:
    """A code read out one digit at a time."""
    return " ".join(code)


class Form:
    """Shared by both sides: ask for each missing thing, read it all back, and take corrections."""

    # What to ask for, in order.
    order: tuple[str, ...] = ()

    def __init__(self) -> None:
        self.known: dict = {}
        self.say: list[str] = []
        self.keep: list[str] = []
        self.name = ""
        self.confirmed = False
        self.trouble = ""
        # On a real call, the number they called from is how the other side reaches them.
        self.shares_number = False

    @property
    def step(self) -> str:
        return next((s for s in self.order if s not in self.known), "confirm")

    def prompt(self, step: str) -> str:
        raise NotImplementedError

    def absorb(self, text: str, step: str) -> None:
        raise NotImplementedError

    def read_back(self) -> str:
        raise NotImplementedError

    def build(self) -> Request | Service:
        raise NotImplementedError

    def question(self) -> str:
        return self.read_back() if self.step == "confirm" else self.prompt(self.step)

    def hear(self, text: str) -> str:
        """Take one answer and return what to say next. An empty reply means it's confirmed."""
        step, before = self.step, repr(self.__dict__)
        self.trouble = ""
        self.absorb(text, step)
        if self.trouble:
            return self.trouble
        if step == "confirm":
            if before == repr(self.__dict__):
                answer = yes_or_no(text)
                if answer is None:
                    return "Sorry, is that right? Say yes, or tell me what to change."
                if answer is False:
                    return "What should I change?"
                self.confirmed = True
                return ""
            return self.question()
        if self.step == step:
            return "Sorry, I didn't catch that. " + self.prompt(step)
        if self.step == "confirm":
            try:
                self.build()
            except (TermError, ValueError) as error:
                self.known.pop("extra", None)
                self.say = []
                reason = str(error) if isinstance(error, TermError) else "That didn't work."
                return f"{reason} {self.prompt('extra')}"
        return self.question()

    def _points(self, text: str, role: str, limit: int | None) -> None:
        told = listen_for_points(text, role, asked=True, limit_minor=limit)
        self.say = [p for p in merge(self.say, told.say) if p not in told.keep]
        self.keep = merge(self.keep, told.keep)

    def _take_name(self, text: str) -> None:
        bare = re.sub(
            r"^\W*(?:(?:it's|i'm|i am|my name is|my name's|this is|call me|we're|just|put|the name is|name's)\s+)*",
            "",
            text,
            flags=re.IGNORECASE,
        ).strip(" .,!?")
        self.name = bare[:60]

    def _said_points(self) -> str:
        line = ""
        if self.say:
            line += f" I'll bring up that {join([to_client(p) for p in self.say], 'and that')}."
        if self.keep:
            line += f" I'll keep quiet that {join([to_client(p) for p in self.keep], 'and that')}."
        if self.shares_number:
            line += " They get this phone number once you both agree."
        return line


class CustomerForm(Form):
    order = ("need", "budget_minor", "when", "area", "extra", "name")

    def __init__(self, text: str = "") -> None:
        super().__init__()
        self.hours: int | None = None
        self.where: list[str] = []
        self.must: list[str] = []
        self.hands_off = False
        if text:
            self.absorb(text, "start")

    def prompt(self, step: str) -> str:
        return {
            "need": "What do you need done?",
            "budget_minor": "What's the most you'd pay? This stays between us.",
            "when": "Do weekdays, evenings or weekends work, or is any time fine?",
            "area": "What city or ZIP code is it in? Or say online.",
            "extra": "Anything it must include, or anything I should bring up for you?",
            "name": "And what name should I give them?",
        }[step]

    def absorb(self, text: str, step: str) -> None:
        if HANDS_OFF.search(text):
            self.hands_off = True
        elif HANDS_ON.search(text):
            self.hands_off = False
        if step == "name":
            self._take_name(text)
            self.known["name"] = self.name
            return
        if step == "extra":
            self.known["extra"] = True
            if not NOTHING.match(text):
                self._extra(text)
            return
        heard = understand(text)
        if step == "start" and heard.get("trade"):
            self.known |= {"need": heard["need"], "trade": heard["trade"]}
        elif step == "need":
            need = need_in(text)
            if len(need) > 2:
                self.known |= {"need": need, "trade": heard.get("trade", "")}
        if budget := heard.get("budget_minor"):
            if not 100 <= budget <= MAX_MINOR:
                self.trouble = (
                    f"I heard {dollars(budget)}, which seems off. What's the right amount?"
                )
                return
            self.known["budget_minor"] = budget
        if hours := heard.get("hours"):
            self.hours = hours
        if days := heard.get("when"):
            self.known["when"] = days
        elif ANY_DAY.search(text) or (step == "when" and (ANY.search(text) or yes_or_no(text))):
            self.known["when"] = []
        if places := heard.get("where"):
            self.where = places
            if places == ["remote"]:
                self.known.setdefault("area", "")
        if area := area_in(text, asked=step == "area" and not places):
            self.known["area"] = area
        if step == "area" and ANY.search(text):
            self.known["area"] = ""

    def _extra(self, text: str) -> None:
        """ "It must include the oven" is a must-have. "I'm a regular customer" is a point to make."""
        rest = []
        for part in re.split(ASIDE, text):
            if re.match(
                r"\W*(?:it |they |she |he )?(?:must|has to|have to|needs? to|should)\b",
                part,
                re.IGNORECASE,
            ):
                want = re.sub(
                    r"^\W*(?:it |they |she |he )?(?:must|has to|have to|needs? to|should)\s+(?:be |have |include |also |do )*",
                    "",
                    part,
                    flags=re.IGNORECASE,
                ).strip(" .")
                if KEEP.search(part):
                    rest.append(part)  # When in doubt, it's private.
                elif len(want) > 1:
                    self.must.append((want[:1].upper() + want[1:])[:160])
            else:
                rest.append(part)
        if rest:
            self._points(". ".join(rest), "buyer", self.known["budget_minor"])

    def read_back(self) -> str:
        k = self.known
        need = k["need"][:1].lower() + k["need"][1:]
        line = f"You need this: {need}. Up to {dollars(k['budget_minor'])}, just between us."
        if self.hours:
            line += f" About {self.hours} hour{'s' if self.hours > 1 else ''}."
        line += (
            f" {join([DAY_NAMES[d] for d in k['when']]).capitalize()}" if k["when"] else " Any day"
        )
        line += f", {'in ' + k['area'] if k['area'] else 'online' if 'remote' in self.where else 'anywhere'}."
        if self.must:
            line += f" It must include {join([m[:1].lower() + m[1:] for m in self.must])}."
        return line + self._said_points() + " Right?"

    def build(self) -> Request:
        k = self.known
        more = {"hours": self.hours} if self.hours else {}
        return Request(
            need=k["need"],
            trade=k.get("trade", ""),
            budget_minor=k["budget_minor"],
            when=k["when"],
            where=self.where,
            area=k["area"],
            must=self.must[:6],
            say=self.say,
            keep=self.keep,
            hands_off=self.hands_off,
            **more,
        )


class ProviderForm(Form):
    order = ("title", "price_minor", "floor_minor", "when", "area", "extra", "alone", "name")

    def __init__(self, text: str = "") -> None:
        super().__init__()
        self.unit = "job"
        self.where: list[str] = []
        self.about = ""
        if text:
            self.absorb(text, "start")

    def prompt(self, step: str) -> str:
        return {
            "title": "What service do you offer?",
            "price_minor": "What do you usually charge, and is that for the job or by the hour?",
            "floor_minor": "What's the least you'd take? This stays between us.",
            "when": "Do you work weekdays, evenings, weekends, or all of them?",
            "area": "What city or ZIP code do you cover? Or say anywhere.",
            "extra": "What should customers know, such as what's included?",
            "alone": "Can I close deals in that range without checking with you?",
            "name": "And what name should customers see?",
        }[step]

    @staticmethod
    def _title(text: str) -> str:
        text = OFFERS.sub("", text.split(",")[0], count=1)
        text = re.sub(r"^\W*(?:i|we)\s+(?=(?:fix|clean|teach)\b)", "", text, flags=re.IGNORECASE)
        text = re.sub(
            r"^\W*(?:is|are|it's|called)\s+",
            "",
            WORKS_AS.sub("", text, count=1),
            flags=re.IGNORECASE,
        )
        return need_in(text)

    def absorb(self, text: str, step: str) -> None:
        if step == "name":
            self._take_name(text)
            self.known["name"] = self.name
            return
        if step == "extra":
            self.known["extra"] = True
            if not NOTHING.match(text):
                self._points(text, "seller", self.known["floor_minor"])
                # Only what may be said out loud can go in public search results.
                public = [p for p in self.say if "my client" not in p.lower()]
                self.about = ". ".join(p[:1].upper() + p[1:] for p in public)
            return
        if step == "alone":
            answer = yes_or_no(text)
            if HANDS_OFF.search(text):
                answer = True
            if answer is not None:
                self.known["alone"] = answer
            return
        if (step == "start" and trade_of(text)) or step == "title":
            title = self._title(text)
            if len(title) > 2:
                self.known |= {"title": title[:80], "trade": trade_of(text)}
        self._money(text, step)
        if self.trouble:
            return
        if ANY_DAY.search(text) or (ANY.search(text) and step == "when"):
            self.known["when"] = list(DAY_NAMES)
        elif days := days_in(text):
            self.known["when"] = days
        places = places_in(text)
        if places:
            self.where = places
        if ANY.search(text) and step == "area" or places == ["remote"]:
            self.known["area"] = ""
        elif area := area_in(text, asked=step == "area"):
            self.known["area"] = area

    def _money(self, text: str, step: str) -> None:
        money = money_in(text)
        if HOURLY.search(text) and money:
            self.unit = "hour"
        elif step == "price_minor" and money and not hours_in(text):
            self.unit = "job"
        if not money:
            return
        if len(money) > 1:
            price, floor = max(money), min(money)
        elif step == "floor_minor" or LEAST.search(text):
            price, floor = self.known.get("price_minor"), money[0]
        else:
            price, floor = money[0], self.known.get("floor_minor")
        if any(m is not None and not 100 <= m <= MAX_MINOR for m in (price, floor)):
            self.trouble = f"I heard {dollars(money[0])}, which seems off. What's the right amount?"
            return
        if price and floor and floor > price:
            self.trouble = (
                f"{dollars(floor)} is more than your usual price of {dollars(price)}. "
                "What's the least you'd take?"
            )
            return
        if price:
            self.known["price_minor"] = price
        if floor:
            self.known["floor_minor"] = floor

    def read_back(self) -> str:
        k = self.known
        per = "an hour" if self.unit == "hour" else "a job"
        title = k["title"][:1].lower() + k["title"][1:]
        line = f"Your service is {title}, usually {dollars(k['price_minor'])} {per}."
        line += f" No less than {dollars(k['floor_minor'])}, just between us."
        line += f" {join([DAY_NAMES[d] for d in k['when']], 'and').capitalize()}, "
        line += f"in {k['area']}." if k["area"] else "anywhere."
        line += self._said_points()
        line += (
            " I can close deals in that range by myself."
            if k["alone"]
            else " I'll only haggle when you're on the line."
        )
        return line + " Right?"

    def build(self) -> Service:
        k = self.known
        return Service(
            title=k["title"],
            about=self.about,
            trade=k.get("trade", ""),
            price_minor=k["price_minor"],
            unit=self.unit,
            floor_minor=k["floor_minor"],
            when=dict.fromkeys(k["when"], 0),
            where=dict.fromkeys(self.where or ["visit"], 0),
            areas=[k["area"]] if k["area"] else [],
            say=self.say,
            keep=self.keep,
            ask_first=not k["alone"],
        )


ORDINALS = ("first", "second", "third", "fourth", "fifth")
PICK = re.compile(
    rf"\b(?:the |number |option )*(?P<which>{'|'.join(ORDINALS)}|one|two|three|1|2|3)\b(?! (?:hour|day|week))",
    re.IGNORECASE,
)
# In "the next one" and "that one", one isn't a number.
NOT_A_NUMBER = re.compile(
    r"(?<!number )(?<!option )(?<!^)\bone\b|^\W*one (?:after|more|of)\b", re.IGNORECASE
)
NEXT = re.compile(
    r"\b(?:next|another|more|else|others?|skip|keep (?:going|looking)|go on)\b", re.IGNORECASE
)
AGAIN = re.compile(r"\b(?:again|repeat|say that|what was)\b", re.IGNORECASE)
CHEAPEST = re.compile(r"\b(?:cheapest|lowest|least expensive)\b", re.IGNORECASE)
BEST = re.compile(r"\b(?:best|you (?:pick|choose|decide)|any of them|whoever)\b", re.IGNORECASE)
STOP = re.compile(
    r"\b(?:stop|bye|goodbye|never ?mind|that's all|hang up|not now|no thanks?|i'm done)\b",
    re.IGNORECASE,
)


def chosen(text: str, shown: int) -> int | None:
    """The place on the list that someone picked out loud, starting at 0."""
    found = PICK.search(NOT_A_NUMBER.sub(" ", text.strip()))
    if not found:
        return None
    word = found["which"].lower()
    if word in ORDINALS:
        place = ORDINALS.index(word)
    else:
        place = (int(word) if word.isdigit() else UNITS[word]) - 1
    return place if place < shown else None


def describe(card: dict) -> str:
    """One search result, short enough to follow by ear."""
    who = card["name"] or card["title"]
    line = f"{who}, {card['title'][:1].lower() + card['title'][1:]}, usually {dollars(card['total_minor'])}"
    if card["over_minor"]:
        line += f". That's {dollars(card['over_minor'])} over your budget, but I can haggle"
    if card["simulated"]:
        line += ". They're simulated, for practice"
    return line + "."


def describe_request(card: dict) -> str:
    line = card["need"]
    if card["when"]:
        line += f", {join([DAY_NAMES[d] for d in card['when']])}"
    if card["area"]:
        line += f", in {card['area']}"
    if card["simulated"]:
        line += ". They're simulated, for practice"
    return line + "."


def trade_name(trade: str) -> str:
    return TRADES[trade][0].lower() if trade in TRADES else "that"
