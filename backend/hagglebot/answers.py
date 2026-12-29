"""Answers a question from the other side with what this side's agent was told, and nothing else.

First the listing and the person's own points are searched. If nothing there answers it, the room asks the person
privately and passes on what they say. An agent never guesses, and it says so when nobody knows.
"""

import re
from collections.abc import Sequence
from typing import TYPE_CHECKING

from .domain import Listing, Mandate, Role
from .points import content, problem, shared, tidy

if TYPE_CHECKING:
    from .local_model import LocalModel

# Words that people use for the same thing, so that the written rules can find a fact too.
ALIKE = [
    "old age year bought new long owned had when",
    "stain mark scratch scuff dent damage wrong condition shape chip crack wear worn flaw spill clean",
    "smoke smoking smoker smell cigarette odor odour",
    "pet dog cat animal allergy allergic hair",
    "why sell selling rid moving reason leaving",
    "work working function test serviced problem fixed repair",
    "big size wide width long tall deep dimension fit measure inches metres feet seat",
    "heavy weigh weight lift carry people pounds",
    "leather wood oak steel fabric material made cotton wool metal",
    "warranty guarantee receipt return",
    "brand make model maker made",
    "colour color shade grey gray blue black",
    "include included come comes box charger case accessories parts",
    "cash pay paid card transfer check",
    "pick collect van truck soon tonight come",
]
SENTENCES = re.compile(r"(?<=[.!?])\s+")
GROUPS = [{w[:5].rstrip("s") for w in row.split()} for row in ALIKE]
DUNNO = re.compile(
    r"\b(?:don't know|not sure|no idea|dunno|skip (?:it|that)|don't (?:answer|say|tell)|rather not|none of their|"
    r"no comment|pass|ignore (?:it|that|them))\b",
    re.IGNORECASE,
)
YES = re.compile(
    r"^\W*(?:yes|yeah|yep|yup|it (?:does|is|has|did)|sure|of course|correct)\W*$", re.IGNORECASE
)
NO = re.compile(
    r"^\W*(?:no|nope|nah|it (?:doesn't|isn't|hasn't|didn't)|not really)\W*$", re.IGNORECASE
)


def topics(text: str) -> set[int]:
    words = content(text)
    return {i for i, group in enumerate(GROUPS) if words & group}


def known(listing: Listing, mandate: Mandate, learned: list[str]) -> list[str]:
    """Everything this agent may say about the deal, without repeats."""
    listing = discreet(listing, mandate.keep)
    said = [s.strip() for s in SENTENCES.split(listing.description) if s.strip()]
    found: list[str] = []
    for fact in [*learned, *mandate.say, *listing.facts, *said]:
        if not problem(fact, mandate.limit_minor) and not any(shared(fact, f) > 0.8 for f in found):
            found.append(fact)
    return found


def by_words(question: str, facts: list[str], enough: int = 1) -> int | None:
    """The fact that shares the most with the question, or None if two fit equally well or none does."""
    about, words = topics(question), content(question)
    scores = [2 * len(words & content(f)) + len(about & topics(f)) for f in facts]
    best = max(scores, default=0)
    return scores.index(best) if best >= enough and scores.count(best) == 1 else None


def private(question: str, mandate: Mandate) -> bool:
    """True if a true answer would touch something the person asked their agent to keep quiet."""
    return touches(question, mandate.keep)


def touches(text: str, keep: Sequence[str]) -> bool:
    about = topics(text)
    return any(about & topics(k) or shared(text, k) >= 0.5 for k in keep)


def discreet(listing: Listing, keep: Sequence[str]) -> Listing:
    """The listing without what this side would rather not bring up, though anyone can read it there."""
    if not keep:
        return listing
    about = [s for s in SENTENCES.split(listing.description) if s and not touches(s, keep)]
    facts = [f for f in listing.facts if not touches(f, keep)]
    return listing.model_copy(update={"description": " ".join(about), "facts": facts})


async def look_up(
    question: str,
    listing: Listing,
    mandate: Mandate,
    learned: list[str],
    local: "LocalModel | None" = None,
) -> str:
    """The fact that answers the question, or an empty string."""
    facts = known(listing, mandate, learned)
    found = None
    if local and local.ready:
        found = await local.answer(listing.title, facts, question)
    if found is None and facts:
        found = by_words(question, facts, 2 if local and local.ready else 1)
    return facts[found] if found is not None else ""


def as_answer(reply: str, question: str, role: Role) -> str:
    """What a person told their agent to answer, as the agent will say it."""
    if YES.match(reply):
        return "My client says yes"
    if NO.match(reply):
        return "My client says no"
    reply = re.sub(
        r"^\W*(?:(?:just )?(?:tell|let) (?:them|him|her)(?: know)?(?: that)?|say(?: that)?)\s+",
        "",
        reply,
        flags=re.IGNORECASE,
    )
    return tidy(reply)


def spoken_question(ask: str, role: Role) -> str:
    """ "If it has stains" becomes a line that the agent can say to the other side."""
    return f"My client would like to know {ask}."


VERBS = "is|are|do|does|did|was|were|can|could|would|will|has|have"
TOLD_AS = re.compile(
    rf"^(?:if|whether|how|what|when|where|why|which|who)\b(?! (?:{VERBS})\b)", re.IGNORECASE
)


def passed_on(question: str) -> str:
    """The other side's question, as an agent repeats it to its own person."""
    question = question.strip(" .?!")
    if not TOLD_AS.match(question):
        return f"They want to know: {question}?"
    for word, mine in (("they're", "you're"), ("they", "you"), ("their", "your"), ("them", "you")):
        question = re.sub(rf"\b{word}\b", mine, question, flags=re.IGNORECASE)
    return f"They want to know {question[:1].lower() + question[1:]}."
