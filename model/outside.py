"""Public conversations, turned into practice for our model: `python outside.py FOLDER out.jsonl`.

Two sources, both read from files that `get_data.sh` downloads:
- CaSiNo (CC BY 4.0, Chawla et al. 2021): 1,030 negotiations between people. We use the turns to teach
  how a person answers an offer, in one or two spoken sentences.
- DEBATE (Apache 2.0, Becker et al. 2025, the MALLM paper): language models debating in groups. We use
  who agreed with whom to teach the difference between "yes", "no" and "yes, but".
"""

import json
import random
import re
import sys
from pathlib import Path

START, MIDDLE = "<|im_start|>user\n", "<|im_end|>\n<|im_start|>assistant\n"
MEDICAL = re.compile(r"\b(?:chemo|cancer|sick|ill|doctor|medic\w+|diabet\w+|condition|pregnan\w+|disease)\b", re.I)


def clean(text: str) -> str:
    text = text.encode("ascii", "ignore").decode()
    return " ".join(re.sub(r"[<>|*#`]", " ", text).split())


def casino(folder: Path) -> list[dict]:
    rows = []
    for talk in json.loads((folder / "casino_train.json").read_text()):
        turns = [m for m in talk["chat_logs"] if m["text"] and not m["text"].endswith("-Deal")]
        for before, now in zip(turns, turns[1:]):
            heard, said = clean(before["text"]), clean(now["text"])
            # Health stories are common in this set and have no place in our calls.
            if MEDICAL.search(heard + said) or before["id"] == now["id"]:
                continue
            if not 5 <= len(said.split()) <= 38 or len(heard) > 260 or not said.isprintable():
                continue
            prompt = f"{START}task: reply\nabout: sharing food, water and firewood\nheard: {heard}{MIDDLE}"
            rows.append({"prompt": prompt, "answer": said, "from": "casino"})
    return rows


def debate(folder: Path) -> list[dict]:
    """The files are gigabytes long, so we only have the start of a few. Take whole records."""
    rows = []
    for path in sorted(folder.glob("debate_*.json")):
        text, reader, at = path.read_text(errors="ignore"), json.JSONDecoder(), 1
        while True:
            at = re.compile(r"[\s,]*").match(text, at).end()
            try:
                record, at = reader.raw_decode(text, at)
            except ValueError:
                break
            for message in record["globalMemory"]:
                stated = re.search(r"\[(AGREE|DISAGREE)\]", message["message"])
                if not stated:
                    continue
                # Take the label itself out, or there would be nothing to learn.
                plain = clean(message["message"].replace(stated[0], " "))
                said = " ".join(re.split(r"(?<=[.!?])\s+", plain)[:3])[:330]
                prompt = f"{START}task: stance\nheard: {said}{MIDDLE}"
                answer = "agrees" if stated[1] == "AGREE" else "disagrees"
                rows.append({"prompt": prompt, "answer": answer, "from": "debate"})
    return rows


if __name__ == "__main__":
    folder, out = Path(sys.argv[1]), Path(sys.argv[2])
    talks, debates = casino(folder), debate(folder)
    rng = random.Random(2)
    rng.shuffle(debates)
    # Keep the two stances even, so that always guessing one of them doesn't pay.
    sides = {side: [r for r in debates if r["answer"] == side] for side in ("agrees", "disagrees")}
    size = min(1_000, *map(len, sides.values()))
    rows = talks + [r for side in sides.values() for r in side[:size]]
    rng.shuffle(rows)
    out.write_text("".join(json.dumps(r) + "\n" for r in rows))
    print(f"{len(talks)} from people, {2 * size} from debates (of {len(debates)} usable)")
