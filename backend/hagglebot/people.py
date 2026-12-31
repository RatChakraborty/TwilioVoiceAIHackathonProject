"""The people on each side of a deal or a marketplace profile."""

import secrets
import time
from dataclasses import asdict, dataclass, field
from typing import Literal

from .services import Request, Service


def new_token() -> str:
    return secrets.token_urlsafe(24)


def new_code() -> str:
    return f"{secrets.randbelow(900_000) + 100_000}"


@dataclass
class Person:
    name: str = ""
    email: str = ""
    # A number that this person called from or asked to be called on. We may ring it.
    phone: str = ""
    # They said our AI may call that number. Calling us once doesn't count as a yes.
    may_call: bool = False
    # Opens this person's private page.
    token: str = field(default_factory=new_token)
    # Keyed in on the phone. Short, so guesses are limited per call and codes die with the deal.
    code: str = field(default_factory=new_code)
    simulated: bool = False
    # Someone else made this link and still knows it, so the person swaps it for their own.
    invited: bool = False
    calls: int = 0
    # The seller's payout account at the payment provider.
    account_id: str = ""
    account_ready: bool = False
    # How the other side of a service order can reach them. Shown only once the deal is agreed.
    contact: str = ""


@dataclass
class Profile:
    """One customer or provider in the marketplace."""

    id: str
    kind: Literal["customer", "provider"]
    person: Person
    service: Service | None = None
    request: Request | None = None
    deals: list[str] = field(default_factory=list)
    # Who this customer has already haggled with for the current request.
    tried: list[str] = field(default_factory=list)
    # The same, but never cleared, so that repeated haggles can't feel out someone's lowest price.
    tries: dict[str, int] = field(default_factory=dict)
    created_at: float = field(default_factory=time.time)

    @property
    def simulated(self) -> bool:
        return self.person.simulated

    def dump(self) -> dict:
        return {
            **asdict(self),
            "service": self.service.model_dump() if self.service else None,
            "request": self.request.model_dump() if self.request else None,
        }

    @classmethod
    def load(cls, data: dict) -> "Profile":
        return cls(
            **{
                **data,
                "person": Person(**data["person"]),
                "service": Service(**data["service"]) if data["service"] else None,
                "request": Request(**data["request"]) if data["request"] else None,
            }
        )
