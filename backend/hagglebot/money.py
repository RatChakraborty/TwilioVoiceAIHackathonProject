"""Read amounts of money out of transcribed speech, without a language model.

Speech recognition writes the same amount many ways: "$230", "230 dollars", "two thirty",
"two hundred and thirty bucks", "1.2k".
"""

import re

UNITS = {
    w: i
    for i, w in enumerate(
        [
            "zero",
            "one",
            "two",
            "three",
            "four",
            "five",
            "six",
            "seven",
            "eight",
            "nine",
            "ten",
            "eleven",
            "twelve",
            "thirteen",
            "fourteen",
            "fifteen",
            "sixteen",
            "seventeen",
            "eighteen",
            "nineteen",
        ]
    )
}
TENS = {
    w: (i + 2) * 10
    for i, w in enumerate(
        ["twenty", "thirty", "forty", "fifty", "sixty", "seventy", "eighty", "ninety"]
    )
}
SCALES = {"hundred": 100, "thousand": 1000, "grand": 1000}
WORDS = {*UNITS, *TENS, *SCALES}

DIGITS = re.compile(
    r"(?P<sign>\$)?\s*(?P<n>\d{1,3}(?:,\d{3})+(?:\.\d{1,2})?|\d+(?:\.\d{1,2})?)"
    r"\s*(?P<scale>k\b|grand\b|thousand\b|hundred\b)?\s*(?P<unit>dollars?|bucks|usd)?",
    re.IGNORECASE,
)
NOT_MONEY = re.compile(
    r"^\s*(?:am\b|pm\b|a\.m|p\.m|o'?clock|:|%|percent|st\b|nd\b|rd\b|th\b|days?\b|weeks?\b|"
    r"months?\b|years?\b|hours?\b|minutes?\b|miles?\b|inch|feet|foot|times\b)",
    re.IGNORECASE,
)

HOUR = r"(?:(?:1[0-2]|[1-9])(?![\d.,]\d)|" + "|".join(list(UNITS)[1:13]) + ")"
DAY = r"(?:mon|tues|wednes|thurs|fri|satur|sun)day"
# "7:30", and hours that a time of day follows, such as "after six tonight".
CLOCK = re.compile(
    r"(?<![$\d:])\d{1,2}:[0-5]\d\b"
    rf"|\b(?:at|by|after|before|around|until|till)\s+{HOUR}(?:\s+(?:fifteen|thirty|forty[\s-]five))?"
    r"(?=\s+(?:tonight|today|tomorrow|(?:in the|this) (?:morning|afternoon|evening)|"
    rf"(?:on )?{DAY})\b)",
    re.IGNORECASE,
)


def words_to_number(tokens: list[str]) -> int | None:
    """Convert number words. "two thirty" and "two fifty" are read as 230 and 250."""
    if not tokens or tokens[0] in ("hundred", "thousand", "grand"):
        tokens = ["one", *tokens]
    total, current = 0, 0
    for index, token in enumerate(tokens):
        if token in UNITS:
            current += UNITS[token]
        elif token in TENS:
            spoken_short = 0 < current < 10 and not any(t in SCALES for t in tokens[:index])
            current = current * 100 + TENS[token] if spoken_short else current + TENS[token]
        elif token == "hundred":
            current = max(1, current) * 100
        else:
            total += max(1, current) * 1000
            current = 0
    return total + current


def amounts(text: str) -> list[int]:
    """Every amount in the text, in cents, in spoken order."""
    text = CLOCK.sub(lambda time: " " * len(time.group()), text)
    found: list[tuple[int, int]] = []
    for match in DIGITS.finditer(text):
        if not match["sign"] and not match["unit"] and NOT_MONEY.match(text[match.end() :]):
            continue
        value = float(match["n"].replace(",", ""))
        scale = (match["scale"] or "").lower()
        value *= {"k": 1000, "grand": 1000, "thousand": 1000, "hundred": 100}.get(scale, 1)
        found.append((match.start(), round(value * 100)))

    tokens = [(m.group().lower(), m.start(), m.end()) for m in re.finditer(r"[A-Za-z]+", text)]
    run: list[tuple[str, int, int]] = []
    for token in [*tokens, ("", len(text), len(text))]:
        joined = run and token[0] == "and" and any(r[0] in SCALES for r in run)
        if (token[0] in WORDS and token[0] not in ("zero",)) or joined:
            if run or not _follows_digit(text, token[1]):
                run.append(token)
            continue
        if run:
            words = [r[0] for r in run if r[0] != "and"]
            value = words_to_number(words)
            # A lone small word such as "one" is almost never a price.
            big_enough = value >= 20 or token[0] in ("dollar", "dollars", "bucks")
            if big_enough and not NOT_MONEY.match(text[run[-1][2] :]):
                found.append((run[0][1], value * 100))
            run = []
    return [cents for _, cents in sorted(found)]


def _follows_digit(text: str, start: int) -> bool:
    return bool(re.search(r"\d\s*$", text[:start]))
