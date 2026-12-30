"""What happens after the yes: handing the item over, paying the seller, or giving money back.

    WAITING ──► COMPLETE      the buyer confirms, or the seller enters the buyer's handoff code
       │  ▲
       ▼  │
    PROBLEM ──► REFUNDED      the seller gives the money back

    WAITING or PROBLEM ──► REFUNDED or CANCELLED      either side calls it off, paid or not

The seller can always call it off. The buyer can too while nothing is paid, or within the free period that both
agreed to. After that the buyer can ask, and it takes the seller's yes.

Money leaves the platform only in COMPLETE or REFUNDED, and never in both.
"""

import hmac
import secrets
import time
from dataclasses import dataclass, field
from typing import Literal

from .domain import Role

State = Literal["WAITING", "PROBLEM", "COMPLETE", "REFUNDED", "CANCELLED"]
CLOSED = ("COMPLETE", "REFUNDED", "CANCELLED")
MAX_CODE_TRIES = 5


class HandoffError(Exception):
    pass


@dataclass
class Handoff:
    state: State = "WAITING"
    # The buyer hands this over with the item in their hands, like a parcel pickup code.
    code: str = field(default_factory=lambda: f"{secrets.randbelow(9_000) + 1_000}")
    tries: int = 0
    note: str = ""
    confirmed_by: str = ""
    payout_id: str = ""
    payout_minor: int = 0
    fee_minor: int = 0
    agreed_at: float = field(default_factory=time.time)
    cancel_asked: bool = False
    cancel_refused: bool = False
    cancel_reason: str = ""
    cancelled_by: str = ""

    def confirm(self, role: Role, code: str = "") -> None:
        if self.state in CLOSED:
            raise HandoffError("This deal is already closed.")
        if role == "seller":
            if self.state == "PROBLEM":
                raise HandoffError("The buyer reported a problem, so only they can confirm this.")
            if self.tries >= MAX_CODE_TRIES:
                raise HandoffError("Too many wrong codes. Ask the buyer to confirm on their page.")
            if not hmac.compare_digest(code.strip().encode(), self.code.encode()):
                self.tries += 1
                raise HandoffError("That code doesn't match. Ask the buyer to read it again.")
        self.state, self.confirmed_by = "COMPLETE", role
        self.cancel_asked = False

    def report(self, note: str) -> None:
        if self.state != "WAITING":
            raise HandoffError("There is nothing to report on this deal.")
        self.state, self.note = "PROBLEM", note

    def check_refund(self) -> None:
        if self.state not in ("WAITING", "PROBLEM"):
            raise HandoffError("This deal is already closed.")

    def free_to_cancel(self, role: Role, paid: bool, hours: int) -> bool:
        return role == "seller" or not paid or time.time() < self.agreed_at + hours * 3600

    def ask_to_cancel(self, reason: str) -> None:
        if self.cancel_asked:
            raise HandoffError("You've already asked. The provider hasn't answered yet.")
        if self.cancel_refused:
            raise HandoffError("The provider said no. You can still report a problem.")
        self.cancel_asked, self.cancel_reason = True, reason

    def cancel(self, role: Role, reason: str, refunded: bool) -> None:
        self.state = "REFUNDED" if refunded else "CANCELLED"
        self.cancel_asked, self.cancel_reason, self.cancelled_by = False, reason, role

    @property
    def open(self) -> bool:
        return self.state not in CLOSED

    @property
    def outcome(self) -> str:
        return "asked" if self.cancel_asked else "cancelled"

    def view(self, viewer: str) -> dict:
        shown = {"state": self.state}
        if viewer in ("buyer", "seller"):
            shown |= {
                "note": self.note,
                "cancel_asked": self.cancel_asked,
                "cancel_refused": self.cancel_refused,
                "cancel_reason": self.cancel_reason,
                "cancelled_by": self.cancelled_by,
            }
        if viewer == "buyer" and self.state in ("WAITING", "PROBLEM"):
            shown["code"] = self.code
        if viewer == "seller":
            shown["payout_minor"] = self.payout_minor
            shown["fee_minor"] = self.fee_minor
            shown["payout_id"] = self.payout_id
        return shown
