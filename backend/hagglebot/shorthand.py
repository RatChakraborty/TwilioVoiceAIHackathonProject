"""The short code that the local model writes instead of JSON.

A small model on a normal processor writes about twenty words a second. "counter=210 want=b" is ready
long before the same thing in JSON, and leaves less room for made-up fields. The prompt holds the
sentence, what can be traded and the amounts that code already found in it. It never holds a limit.
"""

import re

from .domain import Listing, Role
from .listen import Heard, OptionWish
from .money import amounts

LETTERS = "abcdefghijklmnopqrstuvwx"
FLAGS = ("accept", "walk", "hold", "repeat", "tell")
CHOICES = {
    "answer": ("yes", "no"),
    "nudge": ("lower", "higher", "middle"),
    "style": ("friendly", "tough", "charming"),
    "auto": ("yes", "no"),
}


def money_text(minor: int) -> str:
    return str(minor // 100) if minor % 100 == 0 else f"{minor / 100:.2f}"


def prompt(text: str, listing: Listing, role: Role, asked: str) -> str:
    """`asked` is what the agent just asked about: "yes or no", "limit", "style", the name of an
    issue, or "nothing"."""
    letters = iter(LETTERS)
    trades = "; ".join(
        f"{i.label}: " + ", ".join(f"{next(letters)} {o.label}" for o in i.options)
        for i in listing.issues
    )
    found = " ".join(dict.fromkeys(money_text(m) for m in amounts(text))) or "none"
    # Chat markers in the sentence could end the prompt early.
    said = re.sub(r"[<>|\n]", " ", text).strip()
    return (
        "<|im_start|>user\n"
        f"for: {role}\ntrades: {trades or 'none'}\nasked: {asked}\namounts: {found}\n"
        f"said: {said}<|im_end|>\n<|im_start|>assistant\n"
    )


def write(fields: dict) -> str:
    """The code for one training example, always in the same order."""
    parts = []
    for name in ("answer", "limit", "counter"):
        if fields.get(name) is not None:
            parts.append(f"{name}={fields[name]}")
    parts += [flag for flag in FLAGS if fields.get(flag)]
    for name in ("nudge", "style", "auto"):
        if fields.get(name):
            parts.append(f"{name}={fields[name]}")
    for name in ("want", "refuse", "prefer"):
        if fields.get(name):
            parts.append(f"{name}={''.join(sorted(fields[name]))}")
    if fields.get("worth"):
        parts.append(f"worth={fields['worth']}")
    return " ".join(parts) or "none"


def grammar(text: str, listing: Listing) -> str:
    """Every code that makes sense for this sentence, in the notation that llama.cpp uses.

    The model can't write an amount that nobody said or an option that isn't there.
    """
    spoken = list(dict.fromkeys(money_text(m) for m in amounts(text)))
    letters = LETTERS[: sum(len(i.options) for i in listing.issues)]
    parts = [f'"{flag}"' for flag in FLAGS]
    parts += [f'"{name}={value}"' for name, values in CHOICES.items() for value in values]
    if spoken:
        parts += [f'"{name}=" amount' for name in ("limit", "counter", "worth")]
    if letters:
        parts += [f'"{name}=" [{letters}]+' for name in ("want", "refuse", "prefer")]
    rules = f'root ::= "none" | part (" " part)*\npart ::= {" | ".join(parts)}\n'
    return rules + ("amount ::= " + " | ".join(f'"{s}"' for s in spoken) if spoken else "")


def read(code: str, text: str, listing: Listing) -> tuple[Heard, bool]:
    """Turn the code back into fields, keeping only what checks out. The flag is `tell`.

    An amount has to be one that the money parser heard, and a letter has to be a real option.
    """
    spoken = {money_text(m): m for m in amounts(text)}
    letters = dict(
        zip(LETTERS, ((i.id, o.id) for i in listing.issues for o in i.options), strict=False)
    )
    heard, tell, worth, preferred = Heard(), False, None, set()
    wishes: dict[tuple[str, str], bool] = {}
    for part in code.split():
        name, _, value = part.partition("=")
        if name == "tell":
            tell = True
        elif name in FLAGS:
            setattr(heard, name, True)
        elif value in CHOICES.get(name, ()):
            if name == "auto":
                heard.hands_off = value == "yes"
            else:
                setattr(heard, name, value)
        elif name in ("limit", "counter") and value in spoken:
            setattr(heard, f"{name}_minor", spoken[value])
        elif name == "worth" and value in spoken:
            worth = spoken[value]
        elif name == "prefer":
            preferred = {letters[c] for c in value if c in letters}
            wishes.update({pair: True for pair in preferred})
        elif name in ("want", "refuse"):
            wishes.update({letters[c]: name == "want" for c in value if c in letters})
    heard.wishes = [
        OptionWish(
            issue=issue,
            option=option,
            acceptable=wanted,
            preferred=wanted and ((issue, option) in preferred or worth is not None),
            worth_minor=worth
            if wanted and (not preferred or (issue, option) in preferred)
            else None,
        )
        for (issue, option), wanted in wishes.items()
    ]
    return heard, tell


def answer_prompt(title: str, facts: list[str], question: str) -> str:
    """Which of these public facts answers the question? Nothing private is ever in the list."""
    listed = "; ".join(
        f"{c} {re.sub(r'[<>|;]', ' ', f)}" for c, f in zip(LETTERS, facts, strict=False)
    )
    asked = re.sub(r"[<>|\n]", " ", question).strip()
    return (
        "<|im_start|>user\n"
        f"task: answer\nitem: {title}\nfacts: {listed or 'none'}\n"
        f"question: {asked[:200]}<|im_end|>\n<|im_start|>assistant\n"
    )


def answer_grammar(facts: list[str]) -> str:
    return f'root ::= "none" | [{LETTERS[: len(facts)]}]' if facts else 'root ::= "none"'
