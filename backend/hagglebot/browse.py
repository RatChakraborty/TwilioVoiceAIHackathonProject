"""Looking around by voice: our own providers first, then local businesses on Google Maps, or things on eBay.

Nothing here needs a profile. Only our own providers can be haggled with. For a local business the caller gets the number,
or is put through to talk to them in person. Our AI never calls someone who hasn't joined.
"""

import re
from typing import TYPE_CHECKING

from .desk import (
    AGAIN,
    CHEAPEST,
    NEXT,
    STOP,
    CustomerForm,
    chosen,
    describe,
    side_of,
    spell,
    yes_or_no,
)
from .domain import dollars
from .leg import CallError
from .outside import OutsideError, job_words, wants_item
from .services import area_in, understand

if TYPE_CHECKING:
    from .visit import Visit

LOOK = re.compile(
    r"\b(?:brows(?:e|ing)|look(?:ing)? around|just looking|what(?:'s| is) (?:available|out there|around)|who(?:'s| is) (?:available|out there|around)|"
    r"(?:local|nearby) (?:business(?:es)?|compan(?:y|ies)|shops?|places?|pros?|\w+(?:ers|ors|ists|ians|men|people))|google(?: maps)?)\b",
    re.IGNORECASE,
)
# What is left without these is the job itself.
ONLY_LOOKING = re.compile(
    r"\b(?:brows(?:e|ing)|look(?:ing)? around|just looking|local|nearby|business(?:es)?|compan(?:y|ies)|shops?|places?|pros|"
    r"what(?:'s| is)|who(?:'s| is)|available|out there|around|on|from|google(?: maps)?)\b",
    re.IGNORECASE,
)
SEARCH_FOR = re.compile(
    r"\b(?:search(?:ing)? for|look(?:ing)? for|find me|show me|what about|how about)\s+(?!(?:an?other|the next|more|others?)\b)\w",
    re.IGNORECASE,
)
DETAILS = re.compile(
    r"\b(?:number|phone|call|contact|connect|put me through|that one|this one|them|it)\b",
    re.IGNORECASE,
)
LOCAL = re.compile(r"\b(?:local|nearby|google|business(?:es)?)\b", re.IGNORECASE)
MOST_MISSES = 3
ANYTHING_ELSE = "Tell me what else to look for, or just hang up."


class Browse:
    def __init__(self, visit: "Visit"):
        self.visit = visit
        self.call = visit.call
        self.leg = visit.leg
        self.market = visit.market
        self.outside = visit.deals.outside

    def suits(self, text: str) -> bool:
        """Whether someone wants to look around, instead of having an agent work on a job."""
        if side_of(text) == "provider":
            return False
        return bool(LOOK.search(text)) or (self.outside.has_items and wants_item(text))

    async def start(self, text: str) -> None:
        """Search, and search again for as long as the caller asks for something new."""
        for _ in range(8):
            if self.outside.has_items and wants_item(text):
                again = await self._items(text)
            else:
                again = await self._services(text)
            if not again:
                return
            text = again
            self.call.more_time()

    # Services

    async def _services(self, text: str) -> str | None:
        text = ONLY_LOOKING.sub(" ", text)
        heard = understand(text)
        if not job_words(heard.get("need", ""), heard.get("trade", "")):
            what = "What kind of help are you looking for"
            what += ", or what do you want to buy?" if self.outside.has_items else "?"
            text = await self.visit.ask(what)
            if STOP.search(text) or self.outside.has_items and wants_item(text):
                return None if STOP.search(text) else text
            heard = understand(text)
        area = heard.get("area", "")
        if not area and heard.get("where") != ["remote"]:
            said = await self.visit.ask("What city or ZIP code should I look in?")
            area = area_in(said, asked=True)
        found = self.market.browse(text, area)
        ours = found["in_budget"] + found["close"]
        places, trouble = await self._places(heard, area)
        await self.call.show({"found": found, "places": places})
        if not ours and not places:
            return await self._more(trouble or "I couldn't find anyone for that.")
        if not ours:
            return await self.local(places)
        lead = f"I found {len(ours)} on Hagglebot who I can haggle with"
        lead += f", and {len(places)} local businesses on Google Maps. " if places else ". "
        choices = "Shall I haggle with them, or do you want the next one?"
        if places:
            choices = "Shall I haggle with them, go on to the next, or skip to local businesses?"
        question, place = lead + describe(ours[0]) + " " + choices, 0
        for _ in range(MOST_MISSES + len(ours)):
            answer = await self.visit.ask(question)
            if places and LOCAL.search(answer):
                return await self.local(places)
            if SEARCH_FOR.search(answer):
                return answer
            picked = chosen(answer, len(ours))
            if CHEAPEST.search(answer):
                picked = min(range(len(ours)), key=lambda i: ours[i]["total_minor"])
            if picked is None and STOP.search(answer):
                break
            if picked is None and AGAIN.search(answer):
                question = f"{describe(ours[place])} {choices}"
                continue
            if picked is None and (NEXT.search(answer) or yes_or_no(answer) is False):
                if place + 1 == len(ours):
                    if places:
                        return await self.local(places)
                    return await self._more("That was the last one.")
                place += 1
                question = f"Number {place + 1}: {describe(ours[place])} Them, or the next one?"
                continue
            if picked is None and not (
                yes_or_no(answer)
                or re.search(r"\b(?:haggle|them|that one|this one)\b", answer, re.IGNORECASE)
            ):
                question = "Say yes to haggle with them, or next to hear another."
                continue
            wanted = ours[place if picked is None else picked]
            form = CustomerForm(text)
            form.known.setdefault("area", area)
            await self.leg.tell(
                f"Good. A few questions first, so I can haggle with {wanted['name']}."
            )
            await self.visit.sign_up(form, wanted["id"])
            return None
        await self.leg.tell(self.visit.BYE)
        return None

    async def _places(self, heard: dict, area: str) -> tuple[list[dict], str]:
        try:
            need, trade = heard.get("need", ""), heard.get("trade", "")
            return await self.outside.places(need, trade, area), ""
        except OutsideError as error:
            return [], str(error)

    async def local(self, places: list[dict]) -> str | None:
        """Businesses that haven't joined. The caller can take a number or be put through."""
        lead = (
            f"Google Maps lists {len(places)} nearby. They aren't on Hagglebot, so you'd deal with them "
            "yourself. "
        )
        end = "Want their number, or the next one?"
        place = 0
        question = f"{lead}First, {self._place(places[0])} {end}"
        for _ in range(MOST_MISSES + len(places)):
            answer = await self.visit.ask(question)
            if SEARCH_FOR.search(answer):
                return answer
            picked = chosen(answer, len(places))
            if picked is None and STOP.search(answer):
                break
            if picked is None and AGAIN.search(answer):
                question = f"{self._place(places[place])} {end}"
            elif picked is None and (NEXT.search(answer) or yes_or_no(answer) is False):
                if place + 1 == len(places):
                    return await self._more("That was the last one.")
                place += 1
                question = f"Number {place + 1}: {self._place(places[place])} {end}"
            elif picked is None and not (yes_or_no(answer) or DETAILS.search(answer)):
                question = f"Say yes for the number of {places[place]['name']}, or next."
            else:
                return await self._reach(places[place if picked is None else picked])
        await self.leg.tell(self.visit.BYE)
        return None

    @staticmethod
    def _place(card: dict) -> str:
        kind = f", {card['kind'].lower()}" if card["kind"] else ""
        street = card["address"].split(",")[0]
        return f"{card['name']}{kind}" + (f", at {street}." if street else ".")

    async def _reach(self, card: dict) -> str | None:
        try:
            number = await self.outside.number(card["id"])
        except OutsideError as error:
            return await self._more(str(error))
        if not number:
            return await self._more(f"Google Maps has no number for {card['name']}.")
        local = number[2:]
        digits = f"{spell(local[:3])}, {spell(local[3:6])}, {spell(local[6:])}"
        line = f"The number for {card['name']} is {digits}. Again, {digits}. "
        if not self.call.can_connect:
            return await self._more(line)
        if not await self.visit.choice(
            line + "Shall I put you through? You'd talk to them yourself."
        ):
            return await self._more("Okay.")
        try:
            ticket = self.visit.deals.connect_to(number)
        except CallError as error:
            return await self._more(str(error))
        await self.leg.tell("Connecting you now. I'll drop off, so it's just you and them.")
        await self.leg.hang_up(ticket)
        return None

    # Things for sale

    async def _items(self, text: str) -> str | None:
        try:
            items = await self.outside.listings(text)
        except OutsideError as error:
            return await self._more(str(error))
        await self.call.show({"items": items})
        if not items:
            return await self._more("I couldn't find that on eBay in your price range.")
        end = "Want the item number, or the next one?"
        place = 0
        question = (
            f"These are on eBay, so you'd buy there and I can't haggle over them. First, "
            f"{self._item(items[0])} {end}"
        )
        for _ in range(MOST_MISSES + len(items)):
            answer = await self.visit.ask(question)
            if SEARCH_FOR.search(answer):
                return answer
            picked = chosen(answer, len(items))
            if CHEAPEST.search(answer):
                place = min(
                    range(len(items)),
                    key=lambda i: items[i]["price_minor"] + (items[i]["shipping_minor"] or 0),
                )
                question = f"The cheapest of these is {self._item(items[place])} {end}"
            elif picked is None and STOP.search(answer):
                break
            elif picked is None and AGAIN.search(answer):
                question = f"{self._item(items[place])} {end}"
            elif picked is None and (NEXT.search(answer) or yes_or_no(answer) is False):
                if place + 1 == len(items):
                    return await self._more("That was the last one.")
                place += 1
                question = f"Number {place + 1}: {self._item(items[place])} {end}"
            elif picked is None and not (yes_or_no(answer) or DETAILS.search(answer)):
                question = "Say yes for the item number, or next to hear another."
            else:
                item = items[place if picked is None else picked]
                if not item["number"]:
                    return await self._more("Search for that title on eBay to find it.")
                said = spell(item["number"])
                return await self._more(
                    f"Search eBay for item number {said}. Again, that's {said}."
                )
        await self.leg.tell(self.visit.BYE)
        return None

    @staticmethod
    def _item(card: dict) -> str:
        line = f"{card['title']}, {dollars(card['price_minor'])}"
        if card["shipping_minor"]:
            line += f" plus {dollars(card['shipping_minor'])} shipping"
        elif card["shipping_minor"] == 0:
            line += " with free shipping"
        return line + (f", {card['condition'].lower()}." if card["condition"] else ".")

    async def _more(self, line: str) -> str | None:
        answer = await self.visit.ask(f"{line} {ANYTHING_ELSE}")
        if STOP.search(answer) or yes_or_no(answer) is False:
            await self.leg.tell(self.visit.BYE)
            return None
        return answer
