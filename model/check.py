"""Score a finished model on the lines it speaks and the tactics it picks: `python check.py MODEL.gguf HELD.jsonl`.

The lines are about the app's own samples, which no speaking example in training mentions. `hagglebot.exam` covers
the listening half.
"""

import argparse
import asyncio
import json
import random
import sys
import time
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent / "backend"))
sys.path.insert(0, str(Path(__file__).parent))

from scenes import haggles

from hagglebot import samples
from hagglebot.local_model import LocalModel
from hagglebot.speech import check_line, fill, local_prompt


def opening(line: str) -> str:
    """The first remark, without the words that carry the offer."""
    return line.split("PRICE")[0].rsplit(". ", 1)[0].strip().lower()


async def lines(model: LocalModel, count: int, show: int, known: set[str]) -> dict:
    rng = random.Random(4321)
    items = [make()[0] for make in samples.SAMPLES.values()]
    outcomes, spoken, waits, second = Counter(), Counter(), [], 0
    done = 0
    while done < count:
        game, heard = haggles(rng, rng.choice(items)), ""
        for turn, move in enumerate(game.history):
            past, tone = game.history[:turn], game.styles[move.role]
            asked = local_prompt(game.listing, move, tone, past, heard)
            began, problem = time.monotonic(), None
            for attempt, heat in enumerate((0.7, 0.9)):
                raw = await model.say(asked, heat)
                line = fill(raw, move)
                problem = "nothing" if not line else check_line(line, game.listing, move, past)
                if not problem:
                    second += attempt
                    break
                outcomes[f"refused: {problem}"] += 1
                if done < show:
                    print(f"   refused ({problem}): {raw}")
            waits.append(time.monotonic() - began)
            outcomes["backup" if problem else "spoken"] += 1
            done += 1
            if not problem:
                spoken[raw] += 1
                heard = line
            if done <= show:
                print(f"{move.role:6} {tone:8} {move.action:6} | {line if not problem else '(backup)'}")
    waits.sort()
    own = sum(n for raw, n in spoken.items() if opening(raw) not in known)
    return {
        "lines": done,
        "opening_not_in_training": round(own / max(1, sum(spoken.values())), 3) if known else None,
        "spoken": round(outcomes["spoken"] / done, 3),
        "needed_a_second_try": round(second / done, 3),
        "different_lines": round(len(spoken) / max(1, sum(spoken.values())), 3),
        "seconds_typical": round(waits[len(waits) // 2], 2),
        "seconds_slowest_tenth": round(waits[int(len(waits) * 0.9)], 2),
        "refusals": dict(outcomes.most_common()),
    }


async def tactics(model: LocalModel, held: Path) -> dict:
    rows = [r for r in map(json.loads, held.read_text().splitlines()) if r["from"] == "tactics"]
    right = steady = legal = 0
    for row in rows:
        names = row["prompt"].split("choices: ")[1].split("<|")[0].split()
        reply, _ = await model._ask(row["prompt"], longest=4)
        legal += reply in names
        right += reply == row["answer"]
        steady += row["answer"] == "steady"
    share = {"legal": legal, "same_as_self_play": right, "always_steady_would_score": steady}
    return {"cases": len(rows), **{k: round(v / len(rows), 3) for k, v in share.items()}}


async def unseen(model: LocalModel, path: Path) -> dict:
    """Instructions in wording that was kept out of training."""
    rows = [json.loads(line) for line in path.read_text().splitlines()]
    right = sum([(await model._ask(r["prompt"], longest=40))[0] == r["answer"] for r in rows])
    return {"cases": len(rows), "right": round(right / len(rows), 3)}


async def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("model")
    parser.add_argument("held", type=Path)
    parser.add_argument("--trained", type=Path, help="training file, to see how much is original")
    parser.add_argument("--unseen", type=Path, help="the .unseen.jsonl file from make_data.py")
    parser.add_argument("--lines", type=int, default=250)
    parser.add_argument("--show", type=int, default=0, help="print this many lines")
    args = parser.parse_args()
    model = LocalModel(args.model, threads=4)
    model.load()
    if not model.ready:
        sys.exit("The model did not load.")
    known = set()
    if args.trained:
        rows = map(json.loads, args.trained.read_text().splitlines())
        known = {opening(r["answer"]) for r in rows if "task: speak" in r["prompt"]}
    spoken = await lines(model, args.lines, args.show, known)
    scores = {"lines": spoken, "tactics": await tactics(model, args.held)}
    if args.unseen:
        scores["unseen_wording"] = await unseen(model, args.unseen)
    print(json.dumps(scores, indent=2))


if __name__ == "__main__":
    asyncio.run(main())
