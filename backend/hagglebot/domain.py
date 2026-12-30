"""Core types. Money is always integer minor units (cents).

A person's preferences are quasi-linear: every option on an issue has a private money value, and
the limit is the price for that person's favourite package. Worse packages tighten the price a
person accepts, and nothing ever loosens the limit. A buyer with a $230 limit can never pay $231.
"""

import re
from itertools import product
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

Role = Literal["buyer", "seller"]
Style = Literal["friendly", "tough", "charming"]
Action = Literal["offer", "accept", "walk"]
Package = dict[str, str]

MAX_MINOR = 100_000_000


def other(role: Role) -> Role:
    return "seller" if role == "buyer" else "buyer"


def dollars(minor: int) -> str:
    """Format cents the way a person would say or write them."""
    whole, cents = divmod(abs(minor), 100)
    sign = "-" if minor < 0 else ""
    return f"{sign}${whole:,}.{cents:02d}" if cents else f"{sign}${whole:,}"


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Option(Strict):
    id: str = Field(pattern=r"^[a-z0-9_]{1,40}$")
    label: str = Field(min_length=1, max_length=60)
    # Reads naturally after a price, such as "with pickup tonight".
    phrase: str = Field(min_length=1, max_length=80)
    # Extra words a person might use for this option on the phone.
    keywords: list[str] = Field(default_factory=list, max_length=8)


class Issue(Strict):
    id: str = Field(pattern=r"^[a-z0-9_]{1,40}$")
    label: str = Field(min_length=1, max_length=60)
    options: list[Option] = Field(min_length=1, max_length=6)
    # How an agent asks its own person about this issue.
    ask: dict[Role, str] = Field(default_factory=dict)

    @model_validator(mode="after")
    def unique_options(self):
        if len({o.id for o in self.options}) != len(self.options):
            raise ValueError("option ids must be unique")
        return self

    def option(self, option_id: str) -> Option:
        return next(o for o in self.options if o.id == option_id)


class Listing(Strict):
    """Everything here is public to both sides."""

    title: str = Field(min_length=2, max_length=80)
    description: str = Field(default="", max_length=600)
    asking_minor: int = Field(ge=100, le=MAX_MINOR, strict=True)
    currency: Literal["USD"] = "USD"
    issues: list[Issue] = Field(default_factory=list, max_length=4)
    facts: list[str] = Field(default_factory=list, max_length=8)
    kind: Literal["item", "service"] = "item"
    # For a service: what the customer ordered, and how long they may cancel for free.
    job: list[str] = Field(default_factory=list, max_length=12)
    cancel_hours: int = 0

    @model_validator(mode="after")
    def unique_issues(self):
        if len({i.id for i in self.issues}) != len(self.issues):
            raise ValueError("issue ids must be unique")
        return self

    def issue(self, issue_id: str) -> Issue:
        return next(i for i in self.issues if i.id == issue_id)


class Mandate(Strict):
    """One person's private instructions. Never sent to the other side or to the speaking model."""

    role: Role
    name: str = Field(default="", max_length=60)
    limit_minor: int = Field(ge=100, le=MAX_MINOR, strict=True)
    # issue -> option -> private value in cents. A missing option is unacceptable.
    values: dict[str, dict[str, int]] = Field(default_factory=dict)
    style: Style = "friendly"
    # Standing permission to close any deal inside this mandate without another yes.
    auto_close: bool = False
    # Reasons the agent may give out loud, already worded the way it would say them.
    say: list[Annotated[str, Field(max_length=200)]] = Field(default_factory=list, max_length=4)
    # Things it must never bring up. Used only to know what to stay quiet about.
    keep: list[Annotated[str, Field(max_length=200)]] = Field(default_factory=list, max_length=4)
    # This person has no agent and does the talking. They have no limit here, only what they say.
    direct: bool = False

    def allows(self, package: Package) -> bool:
        return set(package) == set(self.values) and all(
            option in self.values[issue] for issue, option in package.items()
        )

    def shortfall(self, package: Package) -> int:
        """How much worse this package is than the favourite one, in cents. Never negative."""
        return sum(
            max(self.values[issue].values()) - self.values[issue][option]
            for issue, option in package.items()
        )

    def reservation(self, package: Package) -> int:
        """The worst acceptable price for this package."""
        gap = self.shortfall(package)
        return self.limit_minor - gap if self.role == "buyer" else self.limit_minor + gap

    def surplus(self, terms: "Terms") -> int:
        """Money left on this person's side of the table. Negative means unacceptable."""
        reserve = self.reservation(terms.options)
        return reserve - terms.price_minor if self.role == "buyer" else terms.price_minor - reserve


class Terms(Strict):
    price_minor: int = Field(ge=0, le=MAX_MINOR, strict=True)
    options: Package = Field(default_factory=dict)


class Move(Strict):
    """One turn at the table. `alternative` is a second price for a different package."""

    role: Role
    action: Action
    terms: Terms | None = None
    alternative: Terms | None = None
    # Public remarks a person asked their agent to pass on.
    remark: str = Field(default="", max_length=240)

    @model_validator(mode="after")
    def terms_match_action(self):
        if (self.action == "walk") != (self.terms is None):
            raise ValueError("offers and acceptances need terms, walking away has none")
        if self.alternative and self.action != "offer":
            raise ValueError("only an offer can carry an alternative")
        return self


def speaks_for_self(listing: Listing, role: Role, name: str = "") -> Mandate:
    """A seat for someone without an agent. Any price is theirs to name, and any option is open."""
    return Mandate(
        role=role,
        name=name,
        limit_minor=MAX_MINOR if role == "buyer" else 100,
        values={i.id: {o.id: 0 for o in i.options} for i in listing.issues},
        direct=True,
    )


def shared_options(listing: Listing, *mandates: Mandate) -> dict[str, list[str]]:
    """Options every side accepts. An empty list means the sides cannot agree on that issue."""
    return {
        issue.id: [
            o.id for o in issue.options if all(o.id in m.values.get(issue.id, {}) for m in mandates)
        ]
        for issue in listing.issues
    }


def packages(shared: dict[str, list[str]]) -> list[Package]:
    return [dict(zip(shared, combo, strict=True)) for combo in product(*shared.values())]


def describe_package(listing: Listing, package: Package, against: Package | None = None) -> str:
    """Speakable package text. With `against`, only the differences are mentioned."""
    parts = [
        listing.issue(issue).option(option).phrase
        for issue, option in package.items()
        if against is None or against.get(issue) != option
    ]
    if len(parts) < 2:
        return "".join(parts)
    return ", ".join(parts[:-1]) + " and " + parts[-1]


def option_words(option: Option, issue: Issue) -> list[str]:
    """Words that point at one option. Words shared with the other options tell us nothing."""
    others = " ".join(o.label.lower() for o in issue.options if o.id != option.id)
    label = [
        w for w in re.findall(r"[a-z]+", option.label.lower()) if len(w) > 3 and w not in others
    ]
    ignore = {
        "buyer",
        "seller",
        "with",
        "pickup",
        "included",
        "this",
        "that",
        "next",
        "just",
        "item",
    }
    return [option.id.replace("_", " "), *option.keywords, *(w for w in label if w not in ignore)]


def mentions(text: str, words: list[str]) -> re.Match | None:
    for word in words:
        match = re.search(rf"\b{re.escape(word.lower())}(?:s|ed|ing|y)?\b", text.lower())
        if match:
            return match
    return None
