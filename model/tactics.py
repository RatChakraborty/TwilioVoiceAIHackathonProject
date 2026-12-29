"""Learn which tactic pays off by playing haggles against ourselves: `python tactics.py out.jsonl`.

Each round plays thousands of simulated haggles, stops at a random point, tries every open tactic from
there and records how good the ending was. The next round plays on with what the last one learned. The
model is then trained on the winning tactic for each situation, and is only ever shown what
`strategy.prompt` contains.
"""

import argparse
import json
import random
import sys
from multiprocessing import Pool
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent / "backend"))

from hagglebot.domain import shared_options
from hagglebot.engine import Agent
from hagglebot.evaluate import scenario
from hagglebot.strategy import choose, learn, play, prompt, situation

STYLES = ("friendly", "charming", "tough")


def one_part(job: tuple) -> dict:
    haggles, seed, before = job
    return learn(scenario, haggles, seed, before, totals_only=True)


def one_round(pool: Pool, haggles: int, seed: int, before: dict, parts: int) -> dict:
    sums: dict = {}
    jobs = [(haggles // parts, seed * 100 + part, before) for part in range(parts)]
    for found in pool.imap_unordered(one_part, jobs):
        for where, cells in found.items():
            for name, (total, count) in cells.items():
                cell = sums.setdefault(where, {}).setdefault(name, [0.0, 0])
                cell[0] += total
                cell[1] += count
    return {w: {n: t / c for n, (t, c) in cells.items() if c >= 25} for w, cells in sums.items()}


def examples(policy: dict, count: int, seed: int) -> list[dict]:
    rng, rows = random.Random(seed), []
    while len(rows) < count:
        listing, buyer, seller = scenario(rng)
        mandates = {m.role: m.model_copy(update={"style": rng.choice(STYLES)}) for m in (buyer, seller)}

        def wander(mandate, history, menu, listing=listing):
            if rng.random() < 0.35:
                return rng.choice(list(menu))
            return choose(policy, situation(mandate, history, listing), list(menu))

        game = rng.randrange(10**6)
        _, history, _ = play(listing, mandates, game, {"buyer": wander, "seller": wander})
        shared = shared_options(listing, *mandates.values())
        for cut in rng.sample(range(len(history)), min(2, len(history))):
            role = "seller" if cut % 2 == 0 else "buyer"
            before = history[:cut]
            names = list(Agent(listing, mandates[role], game * 2 + (role == "seller")).menu(before, shared))
            if len(names) < 2:
                continue
            best = choose(policy, situation(mandates[role], before, listing), names)
            asked = prompt(mandates[role], before, listing, names)
            rows.append({"prompt": asked, "answer": best, "from": "self-play"})
    return rows[:count]


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    parser.add_argument("--haggles", type=int, default=30_000, help="for each round")
    parser.add_argument("--rounds", type=int, default=3)
    parser.add_argument("--examples", type=int, default=6_000)
    parser.add_argument("--workers", type=int, default=4)
    args = parser.parse_args()
    policy: dict = {}
    with Pool(args.workers) as pool:
        for number in range(1, args.rounds + 1):
            policy = one_round(pool, args.haggles, number, policy, args.workers * 2)
            print(f"round {number}: {len(policy)} situations", flush=True)
    args.out.write_text("".join(json.dumps(r) + "\n" for r in examples(policy, args.examples, 5)))
    table = [[list(where), values] for where, values in sorted(policy.items())]
    args.out.with_suffix(".policy.json").write_text(json.dumps(table))
