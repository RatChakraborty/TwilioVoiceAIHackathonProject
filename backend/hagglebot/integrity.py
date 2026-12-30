"""Version-bound terms and a tamper-evident audit log.

The digest covers only public terms. Hashing a private limit would let anyone guess it, because
there are only a few thousand plausible prices.
"""

import hashlib
import json
from datetime import UTC, datetime
from typing import Any

from .domain import Listing, Terms


def canonical(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def digest(deal_id: str, version: int, listing: Listing, terms: Terms) -> str:
    material = {
        "deal_id": deal_id,
        "version": version,
        "title": listing.title,
        "description": listing.description,
        "amount_minor": terms.price_minor,
        "currency": listing.currency,
        "options": terms.options,
    }
    if listing.kind == "service":
        # Both sides approve the order and the cancellation rule along with the price.
        material |= {"job": listing.job, "cancel_hours": listing.cancel_hours}
    return hashlib.sha256(canonical(material).encode()).hexdigest()


class AuditLog:
    """Append-only events, each linked to the hash of the one before it."""

    def __init__(self, events: list[dict] | None = None):
        self.events = events or []

    def add(self, action: str, actor: str, visible_to: str = "public", **details) -> dict:
        body = {
            "seq": len(self.events) + 1,
            "at": datetime.now(UTC).isoformat(),
            "action": action,
            "actor": actor,
            "visible_to": visible_to,
            "details": details,
            "previous": self.events[-1]["hash"] if self.events else "",
        }
        event = {**body, "hash": hashlib.sha256(canonical(body).encode()).hexdigest()}
        self.events.append(event)
        return event

    def verify(self) -> bool:
        previous = ""
        for event in self.events:
            body = {k: v for k, v in event.items() if k != "hash"}
            if body["previous"] != previous:
                return False
            if hashlib.sha256(canonical(body).encode()).hexdigest() != event["hash"]:
                return False
            previous = event["hash"]
        return True

    def visible(self, viewer: str) -> list[dict]:
        """Events one viewer may see. Host-only events are never returned."""
        return [
            {k: e[k] for k in ("seq", "at", "action", "actor", "visible_to", "details")}
            for e in self.events
            if e["visible_to"] in ("public", viewer)
        ]
