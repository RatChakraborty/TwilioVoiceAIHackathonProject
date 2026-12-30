"""Rules enforced outside both the engine and the language model."""

import re

from .domain import Issue, Listing, Mandate, Move, Terms, mentions, option_words


class Blocked(Exception):
    """A move broke a rule and must not be spoken or stored. The reason is host-only."""


def check_terms(terms: Terms, mandate: Mandate, listing: Listing, shared: dict[str, list[str]]):
    if terms.price_minor <= 0:
        raise Blocked("price must be positive")
    if set(terms.options) != {i.id for i in listing.issues}:
        raise Blocked("terms must settle every issue exactly once")
    if any(option not in shared.get(issue, []) for issue, option in terms.options.items()):
        raise Blocked("option is not acceptable to both sides")
    if mandate.surplus(terms) < 0:
        raise Blocked(f"{mandate.role} limit exceeded")


def check_move(
    move: Move,
    mandate: Mandate,
    listing: Listing,
    shared: dict[str, list[str]],
    history: list[Move],
) -> Move:
    if move.role != mandate.role:
        raise Blocked("move does not belong to this mandate")
    if history and history[-1].role == move.role:
        raise Blocked("it is the other side's turn")
    if history and history[-1].action != "offer":
        raise Blocked("the haggle is already over")
    if move.action == "walk":
        return move
    check_terms(move.terms, mandate, listing, shared)
    if move.alternative:
        check_terms(move.alternative, mandate, listing, shared)
    if move.action == "accept":
        latest = history[-1] if history else None
        if latest is None or move.terms not in (latest.terms, latest.alternative):
            raise Blocked("acceptance does not match an offer on the table")
    return move


# Claims an agent has no evidence for. Bluffing about facts is not haggling.
INVENTED = re.compile(
    r"\b(?:(?:an?)?other|different|second|several|multiple|lots of|plenty of|more)\s+"
    r"(?:\w+\s+)?(?:buyers?|sellers?|offers?|people|bids?|bidders?|inquiries|customers?|clients?|providers?|quotes?)\b"
    r"|\b(?:someone|somebody|anyone|people) else\b|\bcompeting\b|\b(?:higher|lower|cheaper) (?:offer|quote)\b"
    r"|\bgoing fast\b|\bmarket (?:value|price|rate)\b|\bworth (?:at least|over|more)\b",
    re.IGNORECASE,
)
# Phrases that point at a private limit, whatever number follows.
PRIVATE = re.compile(
    r"\b(?:budget|floor|reserv(?:e|ation)|bottom line|maximum|minimum|max|"
    r"at most|at least|limit|walk[- ]away|(?:highest|lowest|most|least|best) (?:i|we|she|he|they)"
    r"(?:'ll| will| can| could)?|can(?:'t|not) go (?:any )?(?:higher|lower|above|below|over|under))\b",
    re.IGNORECASE,
)
MONEY = re.compile(r"\$\s*(\d[\d,]*(?:\.\d{1,2})?)")
NUMBER = re.compile(r"(?<![\w$.,])(\d[\d,]*(?:\.\d+)?)(?![\w%])")
SPELLED = re.compile(
    r"\b(?:twenty|thirty|forty|fifty|sixty|seventy|eighty|ninety|hundred|thousand|grand)\b",
    re.IGNORECASE,
)

# Words that only fit the other side of the sale, such as a seller who offers to pay.
US = r"\b(?:my client|we|i)(?:'d|'ll|'re|'m| is| are| would| will| can| could)?(?: \w+){0,3}?"
WRONG_SIDE = {
    "seller": re.compile(rf"{US} pay(?:ing)? \$|\bgo up to \$|\boffer to pay\b", re.IGNORECASE),
    "buyer": re.compile(
        rf"{US} (?:asking|sell(?:ing)?)(?: for)? |\blet it go for\b|\bcome down to \$"
        r"|\bit can be yours\b",
        re.IGNORECASE,
    ),
}

# What state the item is in. The listing has to say the same thing first.
CONDITION = [
    re.compile(rf"\b(?:{words})\b", re.IGNORECASE)
    for words in (
        r"worn|wear and tear",
        r"scratch\w*|scuff\w*",
        r"dent(?:s|ed)?",
        r"rust\w*",
        r"crack(?:s|ed)",
        r"broken|damaged|faulty",
        r"torn|ripped|rips?",
        r"stain\w*",
        r"faded|fading",
        r"wobbl\w+|squeak\w*",
        r"sturdy",
        r"(?:like|as good as|brand) new|(?:mint|perfect|great|excellent|good) condition|flawless",
    )
]
# An agent that is leaving must not sound as if it accepts.
TAKES_IT = re.compile(r"\b(?:take|accept|go with)\b[^.!?]*\b(?:price|offer|deal)\b", re.IGNORECASE)


DENIED = re.compile(
    r"\b(?:no|not|never|without|free of|zero|isn't|aren't|doesn't|don't|any|hasn't)\b(?:\W+\w+){0,3}\W*$",
    re.IGNORECASE,
)


def _claims(condition: re.Pattern, text: str) -> set[bool]:
    """Whether a text says the item has this, says that it doesn't, or both."""
    return {not DENIED.search(text[: found.start()]) for found in condition.finditer(text)}


# A small model sometimes calls the couch a desk.
THINGS = re.compile(
    r"\b(?:couch|couche|sofa|loveseat|desk|armchair|bookshelf|dresser|wardrobe|mattress|bunk bed|dining table|"
    r"bike|bicycle|e-bike|scooter|skateboard|snowboard|kayak|treadmill|stroller|lawn mower|guitar|piano|drum kit|"
    r"camera|laptop|tablet|monitor|television|console|fridge|freezer|washing machine|dryer|barbecue|"
    r"record player|espresso machine|sewing machine|tent|rug|dress|coat)s?\b",
    re.IGNORECASE,
)
SAME_THING = {
    "sofa": "couch",
    "loveseat": "couch",
    "couche": "couch",
    "bicycle": "bike",
    "e-bike": "bike",
}


def _misstates(condition: re.Pattern, text: str, public_text: str) -> bool:
    """True if a line says something about the item's state that nobody has said, or the opposite of it."""
    return not _claims(condition, text) <= _claims(condition, public_text)


def _cents(text: str) -> int:
    return round(float(text.replace(",", "")) * 100)


def _named(text: str, issue: Issue) -> set[str]:
    """The options of one issue that a line mentions."""
    text, named = text.lower(), set()
    # Whole phrases go first, so that "no delivery" is not read as "delivery".
    whole = sorted(
        ((p.lower(), o.id) for o in issue.options for p in (o.phrase, o.label)),
        key=lambda pair: -len(pair[0]),
    )
    for phrase, option in whole:
        if re.search(rf"\b{re.escape(phrase)}\b", text):
            named.add(option)
            text = re.sub(rf"\b{re.escape(phrase)}\b", " ", text)
    named |= {o.id for o in issue.options if mentions(text, option_words(o, issue))}
    return named


def _thing(word: str) -> str:
    word = word.lower().removesuffix("s")
    return SAME_THING.get(word, word)


def contradicts(point: str, move: Move, listing: Listing) -> bool:
    """True if a reason talks about a day or a delivery that this move doesn't offer."""
    offered = [t.options for t in (move.terms, move.alternative) if t]
    return any(
        _named(point, issue) - {o[issue.id] for o in offered}
        for issue in listing.issues
        if offered and len(issue.options) > 1
    )


def check_options(text: str, move: Move, listing: Listing, before: Terms | None) -> str | None:
    """Return why a line describes the wrong package, or None.

    It may not name an option that is not in the move, and must name each one that is new.
    """
    offered = [t.options for t in (move.terms, move.alternative) if t]
    if move.action == "walk" or not offered:
        return None
    # "My client's first apartment" has nothing to do with "cleaned first".
    text = re.sub(re.escape(move.remark.rstrip(".")), "", text, flags=re.IGNORECASE)
    for issue in listing.issues:
        if len(issue.options) < 2:
            continue
        chosen = {o[issue.id] for o in offered}
        named = _named(text, issue)
        if named - chosen:
            return "wrong option"
        old = before.options.get(issue.id) if before else None
        new = {c for c in chosen if c != old}
        if new - named and (move.alternative or before is None or old not in chosen):
            return "missing option"
    return None


def check_speech(text: str, move: Move, public_text: str, max_chars: int = 320) -> str | None:
    """Return why a generated line is unusable, or None when it is safe to say.

    Every amount must belong to this move, and every main amount must actually be said. Other
    figures are allowed only if the public listing contains them.
    """
    if not text.strip() or len(text) > max_chars:
        return "length"
    if INVENTED.search(text) and not INVENTED.search(public_text):
        return "invented claim"
    if PRIVATE.search(text):
        return "private language"
    if {_thing(m) for m in THINGS.findall(text)} - {_thing(m) for m in THINGS.findall(public_text)}:
        return "another item"
    if any(_misstates(condition, text, public_text) for condition in CONDITION):
        return "invented condition"
    if move.action == "walk" and TAKES_IT.search(text):
        return "unclear walk"
    if WRONG_SIDE[move.role].search(text):
        return "wrong side"
    allowed = {t.price_minor for t in (move.terms, move.alternative) if t}
    said = {_cents(m) for m in MONEY.findall(text)}
    # A person may have asked their agent to mention another price, such as what a new one costs.
    if not said <= allowed | {_cents(m) for m in MONEY.findall(move.remark)}:
        return "wrong amount"
    if move.action != "walk" and not allowed <= said:
        return "missing amount"
    public_numbers = set(NUMBER.findall(public_text))
    bare = NUMBER.findall(MONEY.sub(" ", text))
    if any(n not in public_numbers and _cents(n) not in allowed for n in bare):
        return "unsupported number"
    if SPELLED.search(text) and not SPELLED.search(public_text):
        return "spelled number"
    return None
