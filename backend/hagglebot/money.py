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
SCALES = {"hundred": 100, "hundo": 100, "thousand": 1000, "grand": 1000}
# "Two and a quarter" is 225.
PARTS = {"quarter": 25, "half": 50}
COUPLE = re.compile(r"\bcouple(?:\s+of)?\s+$", re.IGNORECASE)
WORDS = {*UNITS, *TENS, *SCALES}

DIGITS = re.compile(
    r"(?P<sign>\$)?\s*(?P<n>\d{1,3}(?:,\d{3})+(?:\.\d{1,2})?|\d+(?:\.\d{1,2})?)"
    r"\s*(?P<scale>k\b|grand\b|thousand\b|hundred\b)?\s*(?P<unit>dollars?|bucks|usd)?",
    re.IGNORECASE,
)
SMALL = {w for w, n in UNITS.items() if 0 < n < 10}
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
    """Convert number words. "two thirty" is 230, "twelve fifty" 1250 and "two oh five" 205."""
    if not tokens or tokens[0] in SCALES:
        tokens = ["one", *tokens]
    total, current = 0, 0
    for index, token in enumerate(tokens):
        if token == "oh":
            current *= 100  # "two oh five"
        elif token in PARTS:
            current = current * 100 + PARTS[token]
        elif token in UNITS or token in TENS:
            value = UNITS.get(token) or TENS.get(token, 0)
            # A small number right before a two-digit one stands for hundreds.
            before = UNITS.get(tokens[index - 1], 0) if index else 0
            spoken_short = 0 < before < 20 and value >= 10 and not (before >= 10 and token in UNITS)
            current = current * 100 + value if spoken_short else current + value
        elif token in ("hundred", "hundo"):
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
    for index, token in enumerate([*tokens, ("", len(text), len(text))]):
        after = tokens[index + 1][0] if index + 1 < len(tokens) else ""
        # "two hundred, two ten" is two amounts, and "one thousand, two hundred" is one.
        if run and run[-1][0] != "thousand" and re.search(r"[,.;?!]", text[run[-1][2] : token[1]]):
            _close(text, run, token[0], found)
            run = []
        joined = run and token[0] == "and" and any(r[0] in SCALES for r in run)
        if len(run) == 1 and run[0][0] in SMALL:
            joined = joined or (token[0] == "oh" and after in SMALL)
            joined = joined or re.match(r"and a (?:quarter|half)\b", text[token[1] :].lower())
        elif len(run) == 2 and run[1][0] == "and" and run[0][0] in SMALL:
            joined = token[0] == "a"
        elif len(run) == 3 and run[2][0] == "a":
            joined = token[0] in PARTS
        if (token[0] in WORDS and token[0] not in ("zero",)) or joined:
            if run or not _follows_digit(text, token[1]):
                run.append(token)
            continue
        _close(text, run, token[0], found)
        run = []
    return [cents for _, cents in sorted(found)]


def _close(text: str, run: list, following: str, found: list[tuple[int, int]]) -> None:
    """Add the amount that a finished run of number words stands for."""
    words = [r[0] for r in run if r[0] not in ("and", "a")]
    if not words:
        return
    value = words_to_number(words)
    if words[0] in SCALES and COUPLE.search(text[: run[0][1]]):
        value *= 2
    # A lone small word such as "one" is almost never a price.
    big_enough = value >= 20 or following in ("dollar", "dollars", "bucks")
    if big_enough and not NOT_MONEY.match(text[run[-1][2] :]):
        found.append((run[0][1], value * 100))


def _follows_digit(text: str, start: int) -> bool:
    return bool(re.search(r"\d\s*$", text[:start]))


# How speech recognition writes "two twenty five": as "$2.25", "2-25" or "2:25".
SPLIT_UP = re.compile(
    r"(?<![\d.,:-])\$?\s?([1-9]\d?)[.:-](\d\d)(?![\d.,:-]*\d)(?!\s*(?:am|pm|a\.m|p\.m|o'clock|%|miles|inch))",
    re.IGNORECASE,
)
AT_TIME = re.compile(r"\b(?:at|by|around|after|before|until|till|from)\s*$", re.IGNORECASE)


def rejoin(text: str, asking_minor: int) -> str:
    """Put a price back together that speech recognition split. "$2.25" for a $250 couch means $225.

    Only when the amount as written would be silly for this item and the joined one would not.
    """

    def fix(match: re.Match) -> str:
        whole = int(match[1] + match[2])
        silly = int(match[1]) * 100 < asking_minor * 0.15
        sensible = asking_minor * 0.2 <= whole * 100 <= asking_minor * 3
        timed = (
            AT_TIME.search(text[: match.start()]) and "$" not in match[0] and "." not in match[0]
        )
        lead = " " if match[0][0].isspace() else ""
        return f"{lead}${whole}" if silly and sensible and not timed else match[0]

    return SPLIT_UP.sub(fix, text)
