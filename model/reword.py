"""Ask a larger open model for more ways to say each instruction: `python reword.py TEACHER_DIR out.json`.

Our own word banks all sound like the people who wrote them. Here Qwen3-4B (Apache 2.0) writes short
sentences for each meaning in several manners of speaking. Then it reads each sentence again without being
told what it was written for, and picks a meaning from a list. It does so twice, with the list in opposite
orders, and only sentences that come back with the right meaning both times are kept. `make_data.py` mixes them with ours and drops any that are close to an exam case.
"""

import argparse
import json
import re
import sys
import time
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent / "backend"))
sys.path.insert(0, str(Path(__file__).parent))

from lines import Teacher

from hagglebot.money import amounts

MANNERS = [
    "short and slangy, two to six words",
    "indirect: they describe their situation or feeling, and the instruction has to be worked out",
    "chatty and a little rambling, like someone thinking out loud",
    "blunt and impatient",
    "using an everyday idiom",
    "polite and hesitant",
]
# Names match the word banks in make_data.py. "buyer" and "seller" say who is speaking.
EITHER = {
    "accept": "accept the other side's latest offer right now",
    "walk": "leave the haggle for good, with no deal",
    "hold": "keep our offer exactly where it is and don't move",
    "middle": "meet halfway between the two offers",
    "repeat": "tell me again what the other side said or what the offer is now",
    "friendly": "be kinder and warmer to the other side",
    "tough": "be firmer and harder with the other side",
    "charming": "be more funny, playful or flattering with the other side",
    "auto_yes": "finish the deal without asking me for approval",
    "auto_no": "never close a deal before asking me",
    "nothing": "nothing at all: the speaker is talking to someone in the room or about something unrelated",
}
BUYER = {
    "lower": "offer less money, or push the price down",
    "higher": "offer a bit more money, with no amount given",
    "want saturday": "the pickup should be on Saturday, or Saturday suits me",
    "refuse saturday": "I can't do Saturday",
    "want tonight": "the pickup should be tonight, or tonight suits me",
    "refuse tonight": "I can't do tonight",
    "want collect": "I will collect it and carry it myself",
    "want deliver": "the seller should deliver it to me, because I can't collect it",
}
SELLER = {
    "seller_higher": "ask for more money, because the offer is too low",
    "seller_lower": "drop our price a bit, with no amount given",
    "want saturday": "the pickup should be on Saturday, or Saturday suits me",
    "refuse saturday": "I can't do Saturday",
    "want tonight": "the pickup should be tonight, or tonight suits me",
    "refuse tonight": "I can't do tonight",
    "want collect": "the buyer has to come and carry it away, because I can't deliver it",
    "want deliver": "I can deliver it to the buyer myself",
}
LETTERS = "ABCDEFGHIJKLMNOPQRSTUVWX"
WRITE = """People are on a phone call while their AI agent haggles for them over a second-hand item. They can speak
privately to their own agent at any time. You write realistic examples of what one person says to the agent.
Rules:
- Write ten different sentences, one per line, without numbering, quotes or notes.
- Each one is spoken by the person to their own agent, not to the other side.
- Each one clearly carries the meaning asked for, and nothing else.
- Vary the words a lot. Don't reuse the words in which the meaning is described.
- Never use a number, an amount of money or a name.

Example. Meaning: speak more slowly. Manner: indirect.
Whoa, I only caught about half of that.
Example. Meaning: speak more slowly. Manner: chatty.
Sorry, you're losing me a bit here, could we ease off the gas while I catch up."""


def sort_rules(role: str, meanings: dict[str, str]) -> str:
    listed = "\n".join(f"{LETTERS[i]}: {m}" for i, m in enumerate(meanings.values()))
    return (
        f"The {role} of a second-hand item is on a phone call where an AI agent haggles for them. They say something "
        f"privately to their agent. Decide what they mean.\n{listed}\nReply with one letter only."
    )


def tidy(line: str) -> str:
    line = re.sub(r"^\s*(?:\d+[.)]|[-*•])\s*", "", line).replace("\u2019", "'").replace("\u2014", ", ")
    return " ".join(line.strip().strip('"').split())


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("teacher")
    parser.add_argument("out", type=Path)
    parser.add_argument("--minutes", type=float, default=45)
    parser.add_argument("--at-once", type=int, default=12)
    args = parser.parse_args()
    teacher, began = Teacher(args.teacher), time.time()
    letters = [teacher.ids(c)[0] for c in LETTERS]
    kept: dict[str, list[str]] = {}
    counts: Counter = Counter()
    sides = {"buyer": {**EITHER, **BUYER}, "seller": {**EITHER, **SELLER}}
    jobs = [
        (role, name, meaning, manner)
        for manner in MANNERS
        for role, meanings in sides.items()
        for name, meaning in meanings.items()
    ]
    start = 0
    while (time.time() - began) / 60 < args.minutes:
        batch = [jobs[(start + i) % len(jobs)] for i in range(args.at_once)]
        start += args.at_once
        asked = [f"The speaker is the {r}.\nMeaning: {m}\nManner: {how}" for r, _, m, how in batch]
        replies = teacher.ask(WRITE, asked, ["Write the ten sentences."], longest=130)
        for role, meanings in sides.items():
            written = [
                (name, line)
                for (side, name, _, _), reply in zip(batch, replies, strict=True)
                if side == role
                # The last line may have been cut off, so it is only used if it ends properly.
                for line in map(tidy, reply.splitlines()[:-1] + [x for x in reply.splitlines()[-1:] if x[-1:] in ".!?"])
                if 1 < len(line.split()) <= 24 and not amounts(line) and "PRICE" not in line
            ]
            if not written:
                continue
            readings = []
            for order in (list(meanings.items()), list(meanings.items())[::-1]):
                rules, guesses = sort_rules(role, dict(order)), []
                for at in range(0, len(written), 24):
                    said = [f"The {role} says: {line}" for _, line in written[at : at + 24]]
                    guesses += teacher.ask(rules, said, ["Which letter?"], 1, letters[: len(order)])
                readings.append([order[guess][0] for guess in guesses])
            for (name, line), *read in zip(written, *readings, strict=True):
                same = read == [name, name]
                counts["kept" if same else "meaning changed"] += 1
                # Pickup and delivery sound different from each side, so those banks are kept apart.
                bank = kept.setdefault(f"{role} {name}" if " " in name else name, [])
                if same and line not in bank:
                    bank.append(line)
        args.out.write_text(json.dumps(kept, indent=1))
        print(f"{(time.time() - began) / 60:.1f} min, asked {start} of {len(jobs)}, {dict(counts)}", flush=True)


if __name__ == "__main__":
    main()
