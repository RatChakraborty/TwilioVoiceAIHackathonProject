"""What a person tells their agent to argue with, and when the agent uses it.

People give their agent reasons in their own words: "I can pay cash tonight", "the leg is wobbly", "don't tell
them I'm moving". Code sorts each into something to say or something to keep. A point is said at most once, at
the moment it helps most. Points give the people listening a reason to agree. They never move the price
that the agent may offer, which depends only on the limit.
"""

import re
from dataclasses import dataclass, field

from .domain import Mandate, Move, Role
from .guard import INVENTED, PRIVATE
from .listen import (
    COUNTER,
    HANDS_OFF,
    HANDS_ON,
    LIMIT,
    PAST,
    SECRET,
    TELL,
    UNSURE,
    third_person,
)
from .money import amounts

MOST = 4  # As many as there are turns to say them in.
LONGEST = 160

# What each kind of point is about, checked in this order.
KINDS: dict[str, re.Pattern] = {
    "price": re.compile(
        r"\b(?:new ones?|brand new (?:is|are|costs?)|online|in (?:the )?(?:shops?|stores?)|retails?|cheaper|"
        r"similar|same (?:one|thing|model)|(?:sell|go|going|listed|goes|sells) for|costs?|paid|receipts?|compared?)\b",
        re.IGNORECASE,
    ),
    "ease": re.compile(
        r"\b(?:cash|pay (?:today|now|right away|tonight|on the spot|up ?front)|tonight|today|this evening|right (?:now|away)|"
        r"pick ?up|picks? it up|truck|van|trailer|haul|carry|move it|flexible|any ?time|nearby|close by|around the corner|"
        r"(?:the )?same day|quick(?:ly)?|easy|help load|deliver\w*|drop it off|hassle)\b",
        re.IGNORECASE,
    ),
    "trouble": re.compile(
        r"\b(?:scratch\w*|scuff\w*|dent\w*|chip\w*|crack\w*|rust\w*|worn|wear|tear|torn|rip\w*|stain\w*|fad\w+|wobbl\w+|"
        r"squeak\w*|broken|damaged|missing|loose|old|older|repairs?|fix(?:ed|ing)?|needs? (?:a |an |some |new )?\w+|"
        r"doesn't (?:work|come)|out of date|heavy)\b",
        re.IGNORECASE,
    ),
    "quality": re.compile(
        r"\b(?:works?|working|serviced|cleaned|clean|barely|hardly|(?:only )?used|like new|solid|sturdy|original|rare|"
        r"warranty|new|spotless|smoke[- ]free|looked after|well kept|good (?:shape|condition)|leather|oak|quality|lasts?)\b",
        re.IGNORECASE,
    ),
    "story": re.compile(
        r"\b(?:it's for|for my|i'm an?|my (?:first|daughter|son|kids?|family|wife|husband|partner|mother|father|"
        r"parents|mom|dad|friend)|student|school|teacher|charity|apartment|good home|take (?:good )?care|loved|gift|"
        r"birthday|collect)\b",
        re.IGNORECASE,
    ),
}
# These tell the other side that waiting would pay off, so they stay private unless the person insists.
WEAKENS = re.compile(
    r"\b(?:desperate(?:ly)?|urgent(?:ly)?|in a (?:hurry|rush)|rushed|asap|need (?:it|the (?:money|space|cash)|to (?:sell|buy)|this|one)|"
    r"(?:have|has|got) to (?:sell|go|be gone|move|buy|get rid)|must (?:sell|go|have)|get rid of|moving (?:to|out|away|house|soon|on|this|next|in)|"
    r"(?:only|last) (?:one|option|chance|offer)|no (?:other|one else|offers|interest|luck)|nobody|really (?:want|need|like|love)|"
    r"(?:love|fell in love|obsessed|dying)|been (?:looking|trying|searching|sitting)|for (?:months|weeks|ages)|"
    r"(?:my|the) (?:old|last) one (?:broke|died)|divorce|laid off|lost my job|behind on)\b",
    re.IGNORECASE,
)
# An amount in one of these is an offer, not a reason. "Paid" is in the past, so it's fine.
COMMITS = re.compile(
    r"\b(?:i(?:'d| would| can| could|'ll| will)?|we(?:'d| can| could|'ll)?|my client(?: would| can| could| will)?|only) "
    r"(?:only |even |just )?(?:pay|pays|spend|spends|afford|affords|accept|accepts|take|takes|go|goes|offer|offers|"
    r"have|has|got|sell|sells|want|wants|need|needs|do|does|settle|let)\b",
    re.IGNORECASE,
)
BROKE = re.compile(
    r"\b(?:can(?:'t|not) (?:really )?afford|all (?:i|we)(?:'ve)? (?:have|got)|only (?:have|got))\b",
    re.IGNORECASE,
)
KEEP = re.compile(
    r"\b(?:(?:please )?(?:don't|do not|never|not to|without)\s+(?:you\s+)?(?:mention(?:ing)?|say(?:ing)?|bring(?:ing)? up|"
    r"reveal(?:ing)?|let on|let slip|give away|share)(?:\s+(?:to them|it to them))?(?:\s+(?:that|how|about))?|"
    r"(?:keep|leave)\s+(?:it|this|that)\s+(?:quiet|private|secret|out|to yourself|between us)(?:\s*,?\s*(?:that|but))?|"
    r"(?:just )?between (?:us|you and me)|off the record|privately)\b[,:]?\s*",
    re.IGNORECASE,
)
SAY = re.compile(
    r"^\W*(?:(?:and|also|oh|then|so|please|yeah|yes|well|okay|ok|um|uh|maybe|you (?:can|could|should|might)|feel free to|be sure to|"
    r"make sure (?:to|you)|just)\W+)*"
    r"(?:mention|say|bring up|point out|remind them|use|let them know|explain|emphasi[sz]e|stress)"
    r"(?:\s+(?:to them|them))?(?:\s+(?:that|how|the fact(?: that)?))?\s+",
    re.IGNORECASE,
)
START = re.compile(
    r"^\W*(?:(?:and|also|oh|then|so|but|plus|because|yeah|yes|yep|well|okay|ok|sure|um|uh|hmm|no(?=\s*,)|like|maybe|just|"
    r"i guess|i think|i mean|you know|let's see|actually|honestly|the thing is)\b\W*)+",
    re.IGNORECASE,
)
NOTHING = re.compile(
    r"^\W*(?:(?:no|nope|nah|not really|nothing(?: else| really)?|none|that's (?:it|all|everything)|i'm good|all good|"
    r"i don't (?:think|know)(?: so)?|can't think of (?:anything|any)|thanks?|thank you|skip|go ahead|just (?:that|the price)|"
    r"you decide|up to you|whatever you think|um|uh|okay|ok|for now|sir)\W*)+$",
    re.IGNORECASE,
)
SPLIT = re.compile(
    r"[.;!?]+\s+|,?\s+(?:and|but|also|plus|so)\s+(?=(?:also |then |please )?(?:i|i'm|i've|i'd|i'll|it|it's|its|there|there's|"
    r"new|my|we|we're|we've|you|don't|do not|never|tell|mention|say|keep|the|they|they're|that|not|up to|just)\b)"
    r"|,\s+(?=(?:i|i'm|i've|i can|we|we're|it's|there's|don't|do not|tell|mention|but|keep|new|the)\b)",
    re.IGNORECASE,
)


@dataclass
class Told:
    """What one answer added, and what was left of it for the rest of the brief."""

    say: list[str] = field(default_factory=list)
    keep: list[str] = field(default_factory=list)
    # (what they said, why the agent can't say it)
    refused: list[tuple[str, str]] = field(default_factory=list)
    rest: str = ""

    @property
    def any(self) -> bool:
        return bool(self.say or self.keep or self.refused)


def kind(text: str) -> str:
    return next((name for name, pattern in KINDS.items() if pattern.search(text)), "story")


def problem(text: str, limit_minor: int | None = None) -> str:
    """Why an agent can't say this out loud, or an empty string."""
    if INVENTED.search(text):
        return "I can't back up claims about other buyers, other offers or market value"
    money = amounts(text)
    if PRIVATE.search(text) or BROKE.search(text) or (money and COMMITS.search(text)):
        return "it would give away your limit"
    if limit_minor is not None and limit_minor in money:
        return "it has the same amount as your limit"
    return ""


def tidy(text: str) -> str:
    """One point as the agent would say it. Safe to use on text that is already tidy."""
    text = START.sub("", " ".join(text.replace("\u2019", "'").split())).strip(" ,.;:!?-")
    if not re.search(r"\bmy client\b", text, re.IGNORECASE):
        text = third_person(text)
    return text[:LONGEST].rstrip()


def to_client(point: str) -> str:
    """The same point, said back to the person who made it."""
    text = point[:1].lower() + point[1:] if not point[:2].isupper() else point
    text = re.sub(r"\bmy client's\b", "your", text, flags=re.IGNORECASE)
    text = re.sub(r"\btheir\b", "your", text, flags=re.IGNORECASE)
    text = re.sub(r"\bmy client is\b", "you're", text, flags=re.IGNORECASE)
    text = re.sub(r"\bmy client has\b", "you have", text, flags=re.IGNORECASE)
    text = re.sub(
        r"\bmy client ((?:really |just )?)(\w+?)(ches|dies|s)\b",
        lambda m: f"you {m[1]}{m[2]}{ {'ches': 'ch', 'dies': 'dy', 's': ''}[m[3].lower()] }",
        text,
        flags=re.IGNORECASE,
    )
    return re.sub(r"\bmy client\b", "you", text, flags=re.IGNORECASE)


def listen(text: str, role: Role, *, asked: bool, limit_minor: int | None = None) -> Told:
    """Find the points in one spoken answer. `asked` means the agent had just asked for them."""
    told, rest = Told(), []
    text = " ".join(text.replace("\u2019", "'").split())
    if NOTHING.match(text):
        return Told(rest=text)
    secret = False
    for clause in (c.strip(" ,") for c in SPLIT.split(text)):
        if not clause:
            continue
        lead = KEEP.search(clause)
        tell = TELL.search(clause)
        hushed = bool(lead) or bool(tell and SECRET.search(clause[: tell.start()]))
        wanted = bool(SAY.match(clause) or tell) and not hushed
        if hushed:
            told_part = (
                tell["remark"] if tell else (clause[: lead.start()] + " " + clause[lead.end() :])
            )
            words = tidy(told_part)
            if len(words.split()) < 3:
                # "Keep that between us" is about what they just said, or about what comes next.
                if told.say:
                    told.keep.append(told.say.pop())
                else:
                    secret = True
                continue
            told.keep.append(words)
            continue
        money = amounts(clause)
        limit = money and (
            LIMIT.search(clause) or PAST[role].search(clause) or COMMITS.search(clause)
        )
        if INVENTED.search(clause) and (wanted or asked):
            words = tidy(tell["remark"] if tell else SAY.sub("", clause))
            told.refused.append((words, problem(words)))
            continue
        command = COUNTER.match(clause) and money
        if (limit and not wanted and kind_of_reason(clause) != "price") or command:
            rest.append(clause)
            continue
        body = tell["remark"] if tell else SAY.sub("", clause)
        words = tidy(body)
        reason = any(p.search(clause) for p in KINDS.values())
        weak = bool(WEAKENS.search(clause))
        enough = len(words.split()) >= (2 if wanted else 3)
        chatter = (
            NOTHING.match(clause)
            or UNSURE.search(clause)
            or HANDS_OFF.search(clause)
            or HANDS_ON.search(clause)
        )
        if not enough or (chatter and not wanted) or not (wanted or asked or reason or weak):
            rest.append(clause)
            continue
        if money and not reason and not wanted:
            rest.append(clause)  # A bare amount answers the question about the limit.
            continue
        if secret or (weak and not wanted):
            told.keep.append(words)
            secret = False
        elif why := problem(words, limit_minor):
            told.refused.append((words, why))
        else:
            told.say.append(words)
        if not money:
            rest.append(clause)  # "I can pick it up tonight" is also an answer about pickup.
    told.rest = ". ".join(rest)
    return told


def kind_of_reason(text: str) -> str:
    return next((name for name, pattern in KINDS.items() if pattern.search(text)), "")


def merge(old: list[str], new: list[str]) -> list[str]:
    """Add points without saying the same thing twice. The newest ones win if there are too many."""
    found = list(old)
    for point in new:
        if not any(shared(point, other) > 0.7 for other in found):
            found.append(point)
    return found[-MOST:]


# When each kind of point does the most good, best first.
OPENING: dict[Role, tuple[str, ...]] = {
    "buyer": ("price", "trouble", "ease", "story", "quality"),
    "seller": ("quality", "price", "ease", "story", "trouble"),
}
STANDING: dict[Role, tuple[str, ...]] = {
    "buyer": ("trouble", "price", "story", "ease", "quality"),
    "seller": ("price", "quality", "story", "ease", "trouble"),
}
GIVING = ("ease", "story", "quality", "price", "trouble")
# A good reply to a point is a point about the same thing.
REPLY = {
    "trouble": "quality",
    "quality": "trouble",
    "price": "price",
    "ease": "ease",
    "story": "story",
}


def next_point(mandate: Mandate, move: Move, history: list[Move], used: set[str]) -> str:
    """The point to make with this move, or an empty string. Each one is made once."""
    open_points = [p for p in mandate.say if p not in used and not problem(p, mandate.limit_minor)]
    if move.action != "offer" or move.remark or not open_points:
        return ""
    mine = [m for m in history if m.role == mandate.role and m.terms]
    theirs = [m for m in history if m.role != mandate.role]
    if not mine:
        order = OPENING[mandate.role]
    else:
        order = STANDING[mandate.role] if mine[-1].terms == move.terms else GIVING
    if theirs and theirs[-1].remark:
        answer = REPLY[kind(theirs[-1].remark)]
        order = (answer, *(k for k in order if k != answer))
    return min(open_points, key=lambda p: (order.index(kind(p)), mandate.say.index(p)))


COMMON_WORDS = """about after also and any are been before being can client could does doing for from get got had
has have her here him his how into its just like more much not only other our out over really same she some that
the their them then there these they they'd thing this those too very want was were what when where which who
will with would you your you're it's can't don't"""
COMMON = set(COMMON_WORDS.split())


def content(text: str) -> set[str]:
    """The words that carry the meaning, cut short so that "picks" and "pick" match."""
    words = re.findall(r"[a-z']{3,}|\d+", text.lower())
    return {w[:5].rstrip("s") for w in words if w not in COMMON}


def shared(one: str, two: str) -> float:
    """How much of the shorter text's meaning the other one has too."""
    a, b = content(one), content(two)
    return len(a & b) / min(len(a), len(b)) if a and b else 0.0


def carried(point: str, line: str) -> float:
    """How much of a point made it into a line."""
    needed = content(point)
    return len(needed & content(line)) / len(needed) if needed else 1.0
