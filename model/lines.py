"""Agents debate how to say each move, and our model learns from the winners.

    python lines.py TEACHER_DIR out.jsonl --minutes 60

A larger open model (Qwen3-4B, Apache 2.0) plays everyone. For each move in a simulated haggle:
1. Two writers with different tastes each draft a line, against two put together from `phrases.py`.
2. Each line has to pass the same checks as on a live call. Lines that fail are thrown away.
3. Three critics with different priorities see the drafts and vote. The majority wins.
The winning line becomes the thing the other agent heard, and the haggle goes on. This is the draft and
vote pattern from research on multi-agent debate, used here on the only topic our model needs.
"""

import argparse
import json
import random
import re
import sys
import time
from collections import Counter
from pathlib import Path

import torch
from transformers import AutoModelForCausalLM, AutoTokenizer, DynamicCache

sys.path.insert(0, str(Path(__file__).parent.parent / "backend"))
sys.path.insert(0, str(Path(__file__).parent))

from phrases import compose
from scenes import haggles

from hagglebot.speech import MARKS, TONE, check_line, fill, local_prompt

WRITERS = {
    "quick": "Be quick-witted. React to something specific that the other agent just said.",
    "warm": "Sound like you enjoy this. Use one fact about the item if it helps your side.",
}
OWN = 2  # Drafts from phrases.py.
STIFF = re.compile(r"\bask for (?:PRICE|OTHER)|\bopen(?:ing)? at\b|that price\b|\bthe tone\b", re.I)
CRITICS = {
    "listener": "sounds most like a real person talking on the phone",
    "haggler": "is most persuasive for the person it speaks for, without making anything up",
    "director": "is the most fun to listen to and best fits the tone",
}
RULES = """You write one spoken line for an AI agent that haggles for a person on a live phone call.
Rules:
- One or two short sentences, 8 to 32 words. Plain speech, no emoji, no stage directions.
- React briefly to what was heard, then make the move.
- Write PRICE where the amount goes, exactly once. If the move has a second offer, write OTHER once for its amount.
- Never write a number, a dollar sign or an amount in words.
- Name every option in the move, such as the day or delivery, in the same words.
- The buyer wants to pay less. The seller wants to get more. Speak for your side only.
- Use only the facts given. Never invent other buyers, other offers, defects or deadlines.
- Never mention a budget, limit, maximum, minimum, final offer or how far your client could go.
- Say "my client" or "we" for the person you represent. Never guess anyone's gender.
- If there is something to pass on, include it in your own words.

Example. for: buyer, tone: tough, heard: "We're at that price, and it's spotless.", move: offer PRICE with pickup tonight
Spotless is nice, but it still has to leave your house. PRICE, with pickup tonight.
Example. for: seller, tone: friendly, heard: "How about that price?", move: offer PRICE
I appreciate you coming up. We could do PRICE and call it a good day.
Example. for: seller, tone: charming, heard: "That's as fair as it gets.", move: accept PRICE with delivery included
You drive a lovely bargain. PRICE with delivery included, and we have a deal."""


class Teacher:
    """Runs many short conversations that start with the same long instructions."""

    def __init__(self, path: str):
        self.words = AutoTokenizer.from_pretrained(path)
        self.model = AutoModelForCausalLM.from_pretrained(path, dtype=torch.bfloat16).eval()
        self.end = self.words.convert_tokens_to_ids("<|im_end|>")
        self.starts: dict[str, tuple] = {}

    def ids(self, text: str) -> list[int]:
        return self.words(text, add_special_tokens=False)["input_ids"]

    def start(self, rules: str) -> tuple:
        """The shared instructions only have to be read once."""
        if rules not in self.starts:
            ids = torch.tensor([self.ids(f"<|im_start|>system\n{rules}<|im_end|>\n<|im_start|>user\n")])
            cache = self.model(ids, use_cache=True, logits_to_keep=1).past_key_values
            self.starts[rules] = (ids.shape[1], [(layer.keys, layer.values) for layer in cache.layers])
        return self.starts[rules]

    @torch.inference_mode()
    def ask(self, rules: str, scenes: list[str], endings: list[str], longest: int, choices: list[int] | None = None):
        """One reply for each scene with each ending: sampled words, or the likeliest of `choices`.

        Everyone who looks at a scene shares one reading of it, which is most of the work.
        """
        ahead, saved = self.start(rules)
        heads = [self.ids(f"{scene}\n\n") for scene in scenes]
        size, wide = len(heads), max(map(len, heads))
        cache = DynamicCache()
        for index, (keys, values) in enumerate(saved):
            cache.update(keys.expand(size, -1, -1, -1), values.expand(size, -1, -1, -1), index)
        tokens = torch.tensor([[self.end] * (wide - len(h)) + h for h in heads])
        mask = torch.tensor([[1] * ahead + [0] * (wide - len(h)) + [1] * len(h) for h in heads])
        places = mask.cumsum(-1)[:, ahead:] - 1
        self.model(tokens, attention_mask=mask, position_ids=places, past_key_values=cache, use_cache=True, logits_to_keep=1)
        close = "<|im_end|>\n<|im_start|>assistant\n<think>\n\n</think>\n\n"
        tails = [self.ids(ending + close) for ending in endings]
        short = max(map(len, tails))
        cache.batch_repeat_interleave(len(tails))
        size *= len(tails)
        tokens = torch.tensor([[self.end] * (short - len(t)) + t for t in tails]).repeat(len(heads), 1)
        more = torch.tensor([[0] * (short - len(t)) + [1] * len(t) for t in tails]).repeat(len(heads), 1)
        mask = torch.cat([mask.repeat_interleave(len(tails), 0), more], -1)
        places = mask.cumsum(-1)[:, -short:] - 1
        out = self.model(tokens, attention_mask=mask, position_ids=places, past_key_values=cache, use_cache=True, logits_to_keep=1)
        scores = out.logits[:, -1].float()
        if choices:
            return [int(i) for i in scores[:, choices].argmax(-1)]
        place, going = places[:, -1:], torch.ones(size, dtype=torch.bool)
        written: list[list[int]] = [[] for _ in range(size)]
        for _ in range(longest):
            best, which = (scores / 0.85).softmax(-1).topk(40)
            best = best * ((best.cumsum(-1) - best) < 0.92)
            token = which.gather(-1, torch.multinomial(best, 1))
            for i in range(size):
                if going[i] and token[i, 0] != self.end:
                    written[i].append(int(token[i, 0]))
                else:
                    going[i] = False
            if not going.any():
                break
            mask = torch.cat([mask, torch.ones(size, 1, dtype=mask.dtype)], -1)
            place = place + 1
            out = self.model(token, attention_mask=mask, position_ids=place, past_key_values=cache, use_cache=True)
            scores = out.logits[:, -1].float()
        return [self.words.decode(w).strip() for w in written]


def runs(text: str) -> set[tuple[str, ...]]:
    """Every run of five words, to catch a draft that only repeats what it heard."""
    words = [w for w in re.findall(r"[a-z']+", text.lower())]
    return {tuple(words[i : i + 5]) for i in range(len(words) - 4)}


def question(prompt: str) -> str:
    return prompt.split("task: speak\n")[1].split("<|im_end|>")[0]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("teacher")
    parser.add_argument("out", type=Path)
    parser.add_argument("--minutes", type=float, default=60)
    parser.add_argument("--at-once", type=int, default=8)
    parser.add_argument("--seed", type=int, default=1)
    args = parser.parse_args()
    torch.manual_seed(args.seed)
    teacher = Teacher(args.teacher)
    rng, began = random.Random(args.seed), time.time()
    letters = [teacher.ids(c)[0] for c in "ABCDEF"]
    counts: Counter = Counter()
    with args.out.open("a") as file:
        while (time.time() - began) / 60 < args.minutes:
            games = [haggles(rng) for _ in range(args.at_once)]
            heard = [""] * len(games)
            for turn in range(max(len(g.history) for g in games)):
                live = [i for i, g in enumerate(games) if turn < len(g.history)]
                asks = {}
                for i in live:
                    g, move = games[i], games[i].history[turn]
                    asks[i] = local_prompt(g.listing, move, g.styles[move.role], g.history[:turn], heard[i])
                scenes = []
                for i in live:
                    tone = games[i].styles[games[i].history[turn].role]
                    scenes.append(question(asks[i]).replace(f"tone: {tone}", f"tone: {TONE[tone]}"))
                tastes = [f"{taste} Reply with the line only." for taste in WRITERS.values()]
                drafts = teacher.ask(RULES, scenes, tastes, longest=46)
                good: dict[int, list[tuple[str, str]]] = {}
                pool = [(live[n // len(WRITERS)], list(WRITERS)[n % len(WRITERS)], d) for n, d in enumerate(drafts)]
                for i in live:
                    g, move = games[i], games[i].history[turn]
                    tone, past = g.styles[move.role], g.history[:turn]
                    pool += [(i, "phrases", compose(rng, g.listing, move, tone, past)) for _ in range(OWN)]
                rng.shuffle(pool)  # The first letter must not always be the same writer.
                for i, writer, draft in pool:
                    draft = " ".join(draft.replace("\u2014", ", ").replace("\u2019", "'").replace(" ,", ",").strip().strip('"').split())
                    g, move = games[i], games[i].history[turn]
                    needed = MARKS[: 1 + bool(move.alternative)] if move.action != "walk" else ()
                    problem = check_line(fill(draft, move), g.listing, move, g.history[:turn])
                    if any(draft.count(m) != (m in needed) for m in MARKS):
                        problem = problem or "wrong places"
                    draft_runs, heard_runs = runs(draft), runs(heard[i])
                    if STIFF.search(draft) or re.search(r"[.!?]\S", draft) or draft_runs & heard_runs:
                        problem = problem or "stiff or copied"
                    if not 4 <= len(draft.split()) <= 40:
                        problem = problem or "length"
                    counts[f"{writer}: {problem or 'ok'}"] += 1
                    if not problem and draft not in [d for _, d in good.get(i, [])]:
                        good.setdefault(i, []).append((writer, draft))
                vote = [i for i in good if len(good[i]) > 1]
                votes = []
                if vote:
                    shown = [
                        f"{question(asks[i])}\n\n"
                        + "\n".join(f"{'ABCD'[k]}: {d}" for k, (_, d) in enumerate(good[i]))
                        for i in vote
                    ]
                    aims = [f"Which draft {aim}? Reply with its letter." for aim in CRITICS.values()]
                    judge = "You judge drafts of one spoken line in a phone haggle. Reply with one letter only."
                    votes = teacher.ask(judge, shown, aims, 1, letters[:4])
                for i in live:
                    if i not in good:
                        heard[i] = ""
                        counts["no usable draft"] += 1
                        continue
                    tally: list[int] = []
                    if i in vote:
                        at = vote.index(i) * len(CRITICS)
                        tally = [v for v in votes[at : at + len(CRITICS)] if v < len(good[i])]
                    best = Counter(tally).most_common(1)[0][0] if tally else 0
                    writer, line = good[i][best]
                    counts[f"won: {writer}"] += 1
                    heard[i] = fill(line, games[i].history[turn])
                    row = {
                        "prompt": asks[i],
                        "answer": line,
                        "from": "debate over lines",
                        "drafts": [d for _, d in good[i]],
                        "votes": tally,
                    }
                    file.write(json.dumps(row) + "\n")
                    counts["lines"] += 1
                file.flush()
                print(f"{(time.time() - began) / 60:.1f} min {dict(counts)}", flush=True)


if __name__ == "__main__":
    main()
