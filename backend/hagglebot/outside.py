"""Looking beyond the marketplace: local businesses on Google Maps and things for sale on eBay.

Nobody found here has agreed to haggle, so our agents never contact them and results only lead back to where they
came from. What we send out is a few public words about the job or the item, and the place. A budget is applied here, after
the answer comes back, so neither company sees it.

Their rules shape this file. Results are shown once, with their source named, and are never stored, logged, ranked
together with our own providers, given to a model or used to set a price.
"""

import asyncio
import base64
import logging
import re
import time
from decimal import Decimal, InvalidOperation
from urllib.parse import urlsplit

import httpx

from .config import Settings
from .leg import NUMBER
from .points import COMMON
from .services import TRADES, understand

log = logging.getLogger(__name__)
SHOWN = 6
WORDS_SENT = 8
PLACE_ID = re.compile(r"[A-Za-z0-9_-]{10,300}")
# Only what a result needs. Google bills by the dearest field asked for, and a phone number is one of those.
PLACE_FIELDS = ",".join(
    f"places.{f}"
    for f in (
        "id",
        "displayName",
        "formattedAddress",
        "primaryTypeDisplayName",
        "businessStatus",
        "googleMapsUri",
    )
)
GOOGLE = "https://places.googleapis.com/v1"
BUY = re.compile(
    r"\b(?:buy|buying|purchase|shopping for|for sale|second[- ]?hand|used(?! to\b)|ebay)\b",
    re.IGNORECASE,
)
FOR_ME = re.compile(
    r"\b(?:some(?:one|body)|a (?:person|helper|provider)) (?:to|who)\b", re.IGNORECASE
)
FILLER = {
    *["buy", "buying", "purchase", "shop", "shopping", "sale", "ebay", "find", "search", "look", "looking", "show", "browse", "want", "need", "get", "under", "over", "around", "about", "less", "than", "more", "most", "max", "maximum", "budget", "dollars", "dollar", "bucks", "cheap", "please", "a", "an", "i", "is", "am", "at", "by", "of", "on", "or", "in", "to", "my", "me", "we", "us", "it", "so", "for", "something", "someone", "anything", "some", "any", "one", "near", "nearby", "local", "item", "items", "thing", "things"],
}  # fmt: skip


class OutsideError(Exception):
    """Safe to show to the person."""


class Quota:
    """A daily limit, so a busy day or a prank can't run up a bill."""

    def __init__(self, a_day: int):
        self.a_day = a_day
        self.used: list[float] = []

    def take(self) -> None:
        now = time.time()
        self.used = [t for t in self.used if t > now - 86_400]
        if len(self.used) >= self.a_day:
            raise OutsideError("That's the limit for outside searches today. Please try tomorrow.")
        self.used.append(now)


def plain(value: object, most: int = 120) -> str:
    """Text from another company, cut to one short line."""
    return " ".join(str(value or "").split())[:most]


def link(value: object, *hosts: str) -> str:
    """A web address, only if it really leads to one of these sites."""
    parts = urlsplit(str(value or ""))
    host = parts.hostname or ""
    fine = parts.scheme == "https" and any(host == h or host.endswith(f".{h}") for h in hosts)
    return str(value) if fine else ""


def wants_item(text: str) -> bool:
    """Whether someone wants to buy a thing rather than have something done."""
    return bool(BUY.search(text)) and not FOR_ME.search(text)


def job_words(need: str, trade: str) -> str:
    """The kind of job and nothing else. The rest of what someone said stays here."""
    words = re.findall(r"[a-z]+", need.lower())
    if trade in TRADES:
        listed = [w for w in words if w in TRADES[trade][1].split()]
        return " ".join([*dict.fromkeys(listed), TRADES[trade][0]][:WORDS_SENT])
    return " ".join([w for w in words if w not in COMMON and w not in FILLER][:WORDS_SENT])


def item_words(need: str) -> str:
    words = re.findall(r"[a-z0-9][a-z0-9.'-]*", need.lower())
    return " ".join([w for w in words if w not in COMMON and w not in FILLER][:WORDS_SENT])


def cents(value: object) -> int | None:
    """Money arrives as text such as "249.99". It never passes through a float."""
    try:
        minor = Decimal(str(value)) * 100
        return int(minor) if minor == minor.to_integral_value() and minor >= 0 else None
    except (InvalidOperation, ValueError, OverflowError):
        return None


class Outside:
    def __init__(self, settings: Settings, transport: httpx.AsyncBaseTransport | None = None):
        self.settings = settings
        self.client = httpx.AsyncClient(timeout=6, transport=transport)
        self.searches = Quota(settings.places_daily_cap)
        self.numbers = Quota(settings.places_phone_daily_cap)
        self.items = Quota(settings.ebay_daily_cap)
        self.ebay = f"https://api.{'sandbox.' if settings.ebay_sandbox else ''}ebay.com"
        self._token, self._token_until = "", 0.0
        self._signing_in = asyncio.Lock()

    async def close(self) -> None:
        await self.client.aclose()

    @property
    def has_places(self) -> bool:
        return self.settings.places_ready

    @property
    def has_items(self) -> bool:
        return self.settings.ebay_ready

    async def _ask(self, who: str, method: str, url: str, **more) -> dict:
        try:
            response = await self.client.request(method, url, **more)
            response.raise_for_status()
            found = response.json()
            return found if isinstance(found, dict) else {}
        except (httpx.HTTPError, ValueError) as error:
            # Neither the search words nor the answer goes in the log.
            status = getattr(getattr(error, "response", None), "status_code", "")
            log.warning("%s search failed: %s %s", who, type(error).__name__, status)
            raise OutsideError(
                f"{who} isn't answering right now. Please try again later."
            ) from None

    # Google Maps

    async def places(self, need: str, trade: str, area: str) -> list[dict]:
        """Businesses near a place. The person has to name the place, so nobody gets results from our server's city."""
        words = job_words(need, trade)
        if not self.has_places or not words or not area:
            return []
        self.searches.take()
        found = await self._ask(
            "Google Maps",
            "POST",
            f"{GOOGLE}/places:searchText",
            headers={
                "X-Goog-Api-Key": self.settings.google_maps_api_key,
                "X-Goog-FieldMask": PLACE_FIELDS,
            },
            json={"textQuery": f"{words} in {plain(area, 60)}", "pageSize": 10, "regionCode": "US"},
        )
        cards = []
        for place in found.get("places") or []:
            card = {
                "id": str(place.get("id", "")),
                "name": plain((place.get("displayName") or {}).get("text"), 80),
                "kind": plain((place.get("primaryTypeDisplayName") or {}).get("text"), 40),
                "address": plain(place.get("formattedAddress")),
                "url": link(place.get("googleMapsUri"), "google.com", "goo.gl"),
            }
            open_now = place.get("businessStatus", "OPERATIONAL") == "OPERATIONAL"
            if open_now and card["name"] and card["url"] and PLACE_ID.fullmatch(card["id"]):
                cards.append(card)
        return cards[:SHOWN]

    async def number(self, place_id: str) -> str:
        """One business's phone number, asked for only when somebody wants it."""
        if not self.has_places or not PLACE_ID.fullmatch(place_id):
            raise OutsideError("I couldn't find that business.")
        self.numbers.take()
        found = await self._ask(
            "Google Maps",
            "GET",
            f"{GOOGLE}/places/{place_id}",
            headers={
                "X-Goog-Api-Key": self.settings.google_maps_api_key,
                "X-Goog-FieldMask": "internationalPhoneNumber",
            },
        )
        number = "+" + re.sub(r"\D", "", str(found.get("internationalPhoneNumber", "")))
        # Numbers that start 900 charge the caller.
        return number if NUMBER.fullmatch(number) and number[2:5] != "900" else ""

    # eBay

    async def _sign_in(self) -> str:
        async with self._signing_in:
            if self._token and time.time() < self._token_until:
                return self._token
            s = self.settings
            pair = base64.b64encode(f"{s.ebay_client_id}:{s.ebay_client_secret}".encode()).decode()
            found = await self._ask(
                "eBay",
                "POST",
                f"{self.ebay}/identity/v1/oauth2/token",
                headers={"Authorization": f"Basic {pair}"},
                data={
                    "grant_type": "client_credentials",
                    "scope": "https://api.ebay.com/oauth/api_scope",
                },
            )
            self._token = str(found.get("access_token", ""))
            self._token_until = time.time() + int(found.get("expires_in") or 0) - 120
            return self._token

    async def listings(self, text: str) -> list[dict]:
        """Things for sale now, in eBay's own order, within what the person would pay."""
        heard = understand(text)
        words = item_words(heard.get("need", "") or text)
        if not self.has_items or not words:
            return []
        self.items.take()
        found = await self._ask(
            "eBay",
            "GET",
            f"{self.ebay}/buy/browse/v1/item_summary/search",
            headers={
                "Authorization": f"Bearer {await self._sign_in()}",
                "X-EBAY-C-MARKETPLACE-ID": "EBAY_US",
            },
            # Enough to choose from, since the budget is applied here.
            params={"q": words, "limit": 100},
        )
        most, cards = heard.get("budget_minor"), []
        for item in found.get("itemSummaries") or []:
            price = item.get("price") or {}
            shipping = ((item.get("shippingOptions") or [{}])[0].get("shippingCost") or {}).get(
                "value"
            )
            card = {
                "title": plain(item.get("title"), 90),
                "price_minor": cents(price.get("value")),
                # None when eBay works it out from the address.
                "shipping_minor": None if shipping is None else cents(shipping),
                "condition": plain(item.get("condition"), 40),
                "number": plain(item.get("legacyItemId"), 20),
                "url": link(item.get("itemWebUrl"), "ebay.com"),
            }
            if price.get("currency") != "USD" or not (
                card["price_minor"] and card["title"] and card["url"]
            ):
                continue
            if not most or card["price_minor"] + (card["shipping_minor"] or 0) <= most:
                cards.append(card)
        return cards[:SHOWN]
