"""Put the parts together: `python mix.py FOLDER`.

Reads the files that the other scripts wrote and leaves `mixed.jsonl` (listening, tactics, lines),
`mixed_calls.jsonl` (the same jobs plus people who talk to the agent, questions and phone-line speech), `mixed_outside.jsonl` (the same with
public conversations added) and `held.jsonl`, which training never sees.
"""

import json
import random
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent / "backend"))
sys.path.insert(0, str(Path(__file__).parent))

from make_data import words
from phrases import compose
from scenes import haggles

from hagglebot.edge_cases_talk import ANSWERS, FINAL_TALK, TALK
from hagglebot.speech import check_line, fill, local_prompt


def composed(count: int, seed: int, talkative: float = 0.15) -> list[dict]:
    """Lines made only of our own phrases, which cover every kind of move evenly."""
    rng, rows = random.Random(seed), []
    while len(rows) < count:
        game, heard = haggles(rng, talkative=talkative), ""
        for turn, move in enumerate(game.history):
            past, tone = game.history[:turn], game.styles[move.role]
            line = compose(rng, game.listing, move, tone, past)
            if check_line(fill(line, move), game.listing, move, past):
                continue
            asked = local_prompt(game.listing, move, tone, past, heard)
            rows.append({"prompt": asked, "answer": line, "from": "phrases"})
            heard = fill(line, move)
    return rows[:count]


def not_in_an_exam(row: dict) -> bool:
    """False for a sentence that matches or nearly matches one that we test with."""
    said = words(row["said"])
    return all(len(said & w) / max(1, len(said | w)) < 0.75 for w in EXAM)


EXAM = [words(case[0]) for case in [*TALK, *FINAL_TALK, *ANSWERS]]


def for_calls(load, held: list[dict]) -> list[dict]:
    """The second course, for a model that already knows the four jobs. Phone-line speech is the largest part."""
    parts = {
        "phone": load("phone.jsonl"),
        "talk": [r for r in load("talk.jsonl") if r["from"] == "talk"][:5_000],
        "facts": [r for r in load("talk.jsonl") if r["from"] == "facts"][:3_000],
        "hear": load("hear.jsonl")[:5_000],
        "tactics": load("tactics.jsonl")[:1_500],
        "phrases": composed(1_800, 4, talkative=0.6),
        "debate": load("lines.jsonl"),
    }
    mixed = []
    for name, rows in parts.items():
        rows = [{**r, "from": name} for r in rows if "said" not in r or not_in_an_exam(r)]
        size = min(120, len(rows) // 8)
        held += rows[:size]
        mixed += rows[size:]
    return mixed


def main() -> None:
    folder, rng = Path(sys.argv[1]), random.Random(9)

    def load(name: str) -> list[dict]:
        rows = [json.loads(line) for line in (folder / name).read_text().splitlines()]
        rng.shuffle(rows)
        return rows

    def save(name: str, rows: list[dict]) -> None:
        rng.shuffle(rows)
        keep = [{k: r[k] for k in ("prompt", "answer", "from") if k in r} for r in rows]
        (folder / f"{name}.jsonl").write_text("".join(json.dumps(r) + "\n" for r in keep))
        print(name, len(rows))

    if "--calls" in sys.argv:
        held: list[dict] = []
        save("mixed_calls", for_calls(load, held))
        save("held_calls", held)
        return
    parts = {
        "hear": load("hear.jsonl")[:18_000],
        "tactics": load("tactics.jsonl")[:4_000],
        "phrases": composed(2_400, 3),
        "debate": load("lines.jsonl"),
    }
    outside = load("outside.jsonl")
    held = []
    for name, rows in [*parts.items(), ("outside", outside)]:
        size = min(150, len(rows) // 8)
        held += [{**r, "from": name} for r in rows[:size]]
        del rows[:size]
    # The debate's winners are the best lines we have, so they are seen four times.
    mixed = [r for name, rows in parts.items() for r in rows * (4 if name == "debate" else 1)]
    people = [r for r in outside if r.get("from") == "casino"][:1_600]
    votes = [r for r in outside if r.get("from") == "debate"][:900]
    save("mixed", mixed)
    save("mixed_outside", [*mixed, *people, *votes])
    save("held", held)


if __name__ == "__main__":
    main()
