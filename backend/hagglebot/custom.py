"""Terms that a seller makes up, such as "chair included" or "no chair"."""

import re

from pydantic import BaseModel, ConfigDict, Field

from .domain import Issue, Option
from .guard import INVENTED, PRIVATE
from .samples import HANDOFF, PICKUP

STANDARD = {"pickup": PICKUP, "handoff": HANDOFF}
NEGATIVE = re.compile(r"\b(?:no|not|without|just|only)\b", re.IGNORECASE)
FILLER = {"with", "without", "included", "include", "includes", "just", "only", "your", "their"}


class TermError(Exception):
    """The seller has to word something differently."""


class TermInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    label: str = Field(min_length=2, max_length=40)
    options: list[str] = Field(min_length=2, max_length=3)


def check_public(text: str) -> str:
    """Agents repeat this text, so it can't carry claims that the speech guard would block."""
    if INVENTED.search(text) or PRIVATE.search(text):
        raise TermError(
            f'Please reword "{text[:60]}". Agents can\'t talk about other buyers, limits or budgets.'
        )
    return text


def check_claims(text: str) -> str:
    """Titles and descriptions may say "Pro Max", so only claims about rivals or value are refused."""
    if found := INVENTED.search(text):
        raise TermError(
            f'Please reword "{found[0]}". Agents can\'t talk about other buyers or market value.'
        )
    return text


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", text.lower()).strip("_")[:40]


def _option(text: str, others: list[str]) -> Option:
    text = " ".join(text.split()).strip(" .")
    if not 2 <= len(text) <= 50:
        raise TermError("Each choice needs between 2 and 50 letters.")
    if re.search(r"[\d$]", text):
        # A stray number in a spoken line could be heard as an offer.
        raise TermError(f'Please leave numbers and prices out of "{text}".')
    check_public(text)
    words = [w for w in re.findall(r"[a-z]+", text.lower()) if len(w) > 3 and w not in FILLER]
    unique = [w for w in words if not any(w in o.lower() for o in others)]
    # "Chair included" against "no chair" shares its only useful word, so give it to the first.
    keywords = unique or ([] if NEGATIVE.search(text) else words)
    slug = _slug(text)
    if not slug:
        raise TermError(f'Please use letters in "{text}".')
    phrase = text if text[:2].isupper() else text[:1].lower() + text[1:]
    return Option(id=slug, label=phrase, phrase=phrase, keywords=keywords[:8])


def build_issues(standard: list[str], terms: list[TermInput]) -> list[Issue]:
    issues = [STANDARD[name] for name in dict.fromkeys(standard)]
    for term in terms:
        label = check_public(" ".join(term.label.split()))
        options = [
            _option(text, term.options[:i] + term.options[i + 1 :])
            for i, text in enumerate(term.options)
        ]
        issue_id = f"own_{_slug(label)}"[:40]
        if len({o.id for o in options}) != len(options):
            raise TermError(f"The choices for {label} need to differ.")
        if any(i.id == issue_id for i in issues):
            raise TermError(f"There are two terms called {label}.")
        issues.append(Issue(id=issue_id, label=label, options=options))
    return issues
