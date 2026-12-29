"""Teach a small open model our jobs: `python train.py BASE_DIR data.jsonl OUT_DIR`.

Starts from Qwen3-0.6B (Apache 2.0). Only the upper layers are trained, which is enough for one narrow
job and lets this finish on an ordinary processor.
"""

import argparse
import ctypes
import json
import math
import os
import random
import time

import torch
from transformers import AutoModelForCausalLM, AutoTokenizer

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("base")
parser.add_argument("data")
parser.add_argument("out")
parser.add_argument("--train-layers", type=int, default=14)
parser.add_argument("--batch", type=int, default=32)
parser.add_argument("--rate", type=float, default=1e-4)
parser.add_argument("--epochs", type=float, default=1.0)
parser.add_argument("--held", help="examples to score at the end, never trained on")
parser.add_argument(
    "--steps", type=int, default=0, help="stop after this many, to compare runs fairly"
)
parser.add_argument("--minutes", type=float, default=0, help="stop cleanly after this long")
parser.add_argument(
    "--room", type=int, default=2_000, help="most tokens to work on at once, to limit memory"
)
parser.add_argument(
    "--save-every", type=int, default=150, help="steps between saves; rerun to carry on"
)
args = parser.parse_args()

random.seed(0)
torch.manual_seed(0)
tokenizer = AutoTokenizer.from_pretrained(args.base)
model = AutoModelForCausalLM.from_pretrained(args.base, dtype=torch.float32)
end = tokenizer.convert_tokens_to_ids("<|im_end|>")


def load(path):
    parts = {}
    for line in open(path):
        row = json.loads(line)
        ask = tokenizer(row["prompt"], add_special_tokens=False)["input_ids"]
        answer = [*tokenizer(row["answer"], add_special_tokens=False)["input_ids"], end]
        parts.setdefault(row.get("from", "all"), []).append((ask, answer))
    return parts


rows = [r for part in load(args.data).values() for r in part]
held = load(args.held) if args.held else {}

# Sentences of similar length go together, so little work is spent on padding.
order = sorted(range(len(rows)), key=lambda i: len(rows[i][0]) + random.random() * 6)
batches = [order[i : i + args.batch] for i in range(0, len(order), args.batch)]

for weight in model.parameters():
    weight.requires_grad_(False)
trained = [*model.model.layers[-args.train_layers :], model.model.norm]
model.to(torch.bfloat16)  # The frozen part never needs more precision.
for layer in trained:
    layer.float()
weights = [w for layer in trained for w in layer.parameters()]
for weight in weights:
    weight.requires_grad_(True)
optimizer = torch.optim.AdamW(weights, lr=args.rate, weight_decay=0.01)
total = args.steps or int(len(batches) * args.epochs)


def loss_of(batch):
    width = max(len(a) + len(c) for a, c in batch)
    tokens = torch.full((len(batch), width), end)
    labels = torch.full((len(batch), width), -100)
    mask = torch.zeros((len(batch), width), dtype=torch.long)
    for i, (ask, code) in enumerate(batch):
        whole = ask + code
        tokens[i, : len(whole)] = torch.tensor(whole)
        labels[i, len(ask) : len(whole)] = torch.tensor(code)
        mask[i, : len(whole)] = 1
    with torch.autocast("cpu", dtype=torch.bfloat16):
        hidden = model.model(
            input_ids=tokens, attention_mask=mask, use_cache=False
        ).last_hidden_state
        # Only the answer positions need scores over the whole vocabulary.
        targets = labels[:, 1:]
        wanted = targets != -100
        scores = model.lm_head(hidden[:, :-1][wanted])
    return torch.nn.functional.cross_entropy(scores.float(), targets[wanted])


def learn(batch):
    """Add up the gradient of one batch in parts that fit in memory. The result is the same."""
    width = max(len(a) + len(c) for a, c in batch)
    size = max(1, args.room // width)
    answers = sum(len(c) for _, c in batch)
    whole = 0.0
    for i in range(0, len(batch), size):
        part = batch[i : i + size]
        loss = loss_of(part) * (sum(len(c) for _, c in part) / answers)
        loss.backward()
        whole += loss.item()
    return whole


def give_back():
    """Return freed memory to the system. Batches of many widths otherwise leave gaps that add up."""
    try:
        ctypes.CDLL("libc.so.6").malloc_trim(0)
    except (OSError, AttributeError):
        pass  # Not Linux with glibc.


saved = f"{args.out}.partial.pt"


began, start, recent = time.time(), 0, []
if os.path.exists(saved):
    state = torch.load(saved, mmap=True)
    if state["total"] != total:
        raise SystemExit(f"{saved} is from a different run. Delete it to start again.")
    with torch.no_grad():
        for weight, kept in zip(weights, state["weights"], strict=True):
            weight.copy_(kept)
    optimizer.load_state_dict(state["optimizer"])
    start = state["step"]
    began -= state["minutes"] * 60
    del state
    print(f"carrying on from step {start}", flush=True)

for step in range(total):
    if step % len(batches) == 0:
        random.shuffle(batches)
    if step < start:
        continue
    spent = (time.time() - began) / 60
    done = max(step / total, spent / args.minutes if args.minutes else 0)
    if done >= 1:
        break
    rate = args.rate * min(1, (step + 1) / 30) * (0.05 + 0.95 * (1 + math.cos(math.pi * done)) / 2)
    for group in optimizer.param_groups:
        group["lr"] = rate
    recent.append(learn([rows[i] for i in batches[step % len(batches)]]))
    torch.nn.utils.clip_grad_norm_(weights, 1.0)
    optimizer.step()
    optimizer.zero_grad(set_to_none=True)
    if (step + 1) % 10 == 0:
        print(
            f"step {step + 1}/{total} loss {sum(recent) / len(recent):.4f} {spent:.1f} min",
            flush=True,
        )
        recent = []
        give_back()
    if (step + 1) % args.save_every == 0:
        state = {"step": step + 1, "total": total, "minutes": (time.time() - began) / 60}
        torch.save(
            {**state, "weights": weights, "optimizer": optimizer.state_dict()}, f"{saved}.new"
        )
        os.replace(f"{saved}.new", saved)

model.eval()
with torch.no_grad():
    for name, part in held.items():
        part.sort(key=lambda r: len(r[0]))
        checks = [loss_of(part[i : i + 25]).item() for i in range(0, len(part), 25)]
        print(f"held-out {name}: loss {sum(checks) / len(checks):.4f}")
model.to(torch.bfloat16).save_pretrained(args.out)
tokenizer.save_pretrained(args.out)
if os.path.exists(saved):
    os.remove(saved)
