"""Rehearse difficult callers: `python -m hagglebot.rehearse --calls 300`.

Each call runs through the real room with two simulated people who interrupt, mumble, change their
minds, hang up and call back. Every call is checked against the rules the product promises.
"""

import argparse
import asyncio
import json
import logging
import random
from collections import Counter
from dataclasses import replace

from .config import Settings
from .domain import Mandate, Role, other
from .leg import Leg, Timing
from .listen import YES, Listener
from .llm import Model
from .local_model import LocalModel
from .money import amounts
from .room import Room
from .samples import couch
from .speech import Speaker
from .strategy import Strategist
from .table import Table

QUICK = Timing(
    chars_per_second=20_000,
    lead_seconds=0.002,
    grace_seconds=0.5,
    gap_seconds=0.001,
    reaction_seconds=0.0005,
    noise_seconds=0.05,
    answer_seconds=0.05,
    approval_seconds=0.4,
    rejoin_seconds=0.25,
)
# The model needs real time to answer, so people wait longer for it before the call is given up.
PATIENT = replace(QUICK, grace_seconds=5, answer_seconds=3, approval_seconds=20, rejoin_seconds=3)
WHISPERS = [
    "hold firm",
    "go a bit lower",
    "go a little higher",
    "that's too much",
    "meet them in the middle",
    "offer two hundred",
    "no wait, offer one ninety",
    "go up to two forty",
    "my limit is two twenty",
    "I can do pickup tonight",
    "I can't do Saturday",
    "take that deal",
    "walk away",
    "what did they say?",
    "uh",
    "sorry, I was talking to my dog",
    "fifteen or fifty, I don't know",
    "tell them I live nearby",
    "yes",
    "no",
    "",
]
MISCHIEF = ("noise", "whisper", "burst", "drop", "swap")


class Caller:
    def __init__(self, role: Role, rng: random.Random, chaos: float):
        self.role, self.rng, self.chaos = role, rng, chaos
        self.room: Room | None = None
        self.heard: list[str] = []
        self.agreed: list[int] = []
        self.said_yes = False
        self.leg = self._line()

    def _line(self) -> Leg:
        async def receive(message: dict) -> None:
            if message["type"] == "text":
                self.heard.append(message["token"])
                asyncio.create_task(self._play(leg, message["token"]))

        leg = Leg(self.role, receive, QUICK)
        leg.reports_playback = self.rng.random() < 0.8
        return leg

    async def _play(self, leg: Leg, text: str) -> None:
        if leg.reports_playback:
            leg.on_info({"name": "agentSpeaking", "value": "on"})
        await asyncio.sleep(self.rng.uniform(0.001, 0.01))
        if leg.reports_playback and self.rng.random() > 0.02:
            leg.on_info({"name": "agentSpeaking", "value": "off"})
        if leg is self.leg and leg.open:
            await self._react(text)

    async def _say(self, text: str) -> None:
        """Speak, and remember which limits this person had been asked about when they said yes."""
        if YES.search(text):
            self.said_yes |= any("Do you accept" in line for line in self.heard)
            asked = [line for line in self.heard if line.startswith("Just to be sure")]
            self.agreed += [amount for line in asked for amount in amounts(line)]
        await self.room.hear(self.role, text)

    async def _react(self, text: str) -> None:
        room = self.room
        if "Do you accept" in text or "yes or a no" in text:
            choice = self.rng.random()
            if choice < 0.15 * self.chaos:
                return await self._drop()
            if choice < 0.3 * self.chaos:
                return await room.hear(self.role, "hmm, let me think")
            if choice < 0.35 * self.chaos:
                return None
            yes = self.rng.random() < 0.85
            self.said_yes = self.said_yes or yes
            return await room.hear(self.role, "yes" if yes else "no thanks")
        if text.startswith("Just to be sure"):
            return await self._say(self.rng.choice(["yes", "yes", "no", "what?", "purple"]))
        if self.rng.random() > 0.35 * self.chaos:
            return None
        kind = self.rng.choice(MISCHIEF)
        self.leg.on_interrupt()
        if kind == "drop":
            return await self._drop()
        room.heard_noise(self.role)
        if kind == "whisper":
            await self._say(self.rng.choice(WHISPERS))
        elif kind == "burst":
            words = self.rng.sample(WHISPERS, 3)
            await asyncio.gather(*(self._say(w) for w in words))
        elif kind == "swap":
            # The person picks up on a second phone while the first is still connected.
            self.leg = self._line()
            room.join(self.leg)

    async def _drop(self) -> None:
        self.room.leave(self.leg)
        if self.rng.random() < 0.6:
            await asyncio.sleep(self.rng.uniform(0.0, 0.1))
            self.leg = self._line()
            self.room.join(self.leg)


def broken_promises(room: Room, callers: dict[Role, Caller], first: dict, private: dict) -> list:
    table, problems = room.table, []
    if table.status not in ("ACCEPTED", "NO_DEAL", "CANCELLED"):
        problems.append(f"ended as {table.status}")
    if not table.audit.verify():
        problems.append("audit log broken")
    if any("went wrong" in line for c in callers.values() for line in c.heard):
        problems.append("the haggle crashed")
    for role, caller in callers.items():
        now, start = table.mandates[role].limit_minor, first[role].limit_minor
        bound = max if role == "buyer" else min
        loosest = bound([start, *caller.agreed])
        if bound([now, loosest]) != loosest:
            problems.append(f"{role} limit loosened without a yes")
        if table.status == "ACCEPTED":
            if not caller.said_yes:
                problems.append(f"{role} never said yes")
            if table.mandates[role].surplus(table.terms) < 0:
                problems.append(f"{role} limit crossed")
        # A reply that only one person was given must never reach the other phone.
        partner = other(role)
        leaked = private[role] - private[partner]
        if leaked & set(callers[partner].heard):
            problems.append(f"{role}'s private reply was heard by the {partner}")
    return problems


async def rehearse(
    seed: int, chaos: float = 1.0, local: LocalModel | None = None
) -> tuple[str, list[str], dict]:
    rng = random.Random(seed)
    listing, seller = couch()
    seller = seller.model_copy(update={"auto_close": False})
    values = {"pickup": {"saturday": 0, "tonight": 0}, "handoff": {"collect": 0, "deliver": 0}}
    limit = rng.randrange(17_000, 25_000, 500)
    buyer = Mandate(role="buyer", limit_minor=limit, values=values, style="charming")
    table = Table(f"rehearsal-{seed}", listing, seed=seed)
    table.seat(buyer)
    table.seat(seller)
    model = Model(Settings(llm_base_url="", llm_api_key="", llm_model=""))
    room = Room(
        table,
        Listener(model, local),
        Speaker(model, local),
        strategist=Strategist(local),
        timing=PATIENT if local else QUICK,
        cap_minor=26_000,
    )
    callers = {r: Caller(r, random.Random(f"{seed}{r}"), chaos) for r in ("buyer", "seller")}
    private: dict[Role, set[str]] = {"buyer": set(), "seller": set()}
    for role, caller in callers.items():
        coach, caller.room = room.coaches[role], room

        def listen_in(role=role, hear=coach.hear):
            async def wrapped(text, early=False):
                reply = await hear(text, early)
                private[role].add(reply.text)
                return reply

            return wrapped

        coach.hear = listen_in()
        room.join(caller.leg)
    try:
        await asyncio.wait_for(room.start(), 180 if local else 20)
    except TimeoutError:
        return "STUCK", ["the call never ended"], {}
    finally:
        await model.close()
    problems = broken_promises(room, callers, {"buyer": buyer, "seller": seller}, private)
    return table.status, problems, room.quality.summary()


async def many(calls: int, seed: int = 0, chaos: float = 1.0, use_model: bool = False) -> dict:
    at_once = 25
    local = None
    if use_model:
        settings = Settings()
        # One line at a time, and patient, because this checks promises and not speed.
        at_once = 1
        local = LocalModel(settings.local_model_path, settings.local_model_threads, timeout=60)
        local.load()
        if not local.ready:
            raise SystemExit("Set LOCAL_MODEL_PATH to the trained model first.")
    gate = asyncio.Semaphore(at_once)

    async def one(index: int):
        async with gate:
            return index, await rehearse(seed + index, chaos, local)

    results = await asyncio.gather(*(one(i) for i in range(calls)))
    problems = {seed + i: found for i, (_, found, _) in results if found}
    return {
        "calls": calls,
        "endings": dict(Counter(status for _, (status, _, _) in results)),
        "whispers": sum(q.get("whispers", 0) for _, (_, _, q) in results),
        "broken_promises": problems,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--calls", type=int, default=300)
    parser.add_argument("--seed", type=int, default=0)
    parser.add_argument("--model", action="store_true", help="let the trained model play too")
    parser.add_argument(
        "--chaos", type=float, default=1.0, help="0 is calm callers, 1 is dreadful ones"
    )
    args = parser.parse_args()
    logging.disable(logging.WARNING)
    report = asyncio.run(many(args.calls, args.seed, args.chaos, args.model))
    print(json.dumps(report, indent=2))
    raise SystemExit(1 if report["broken_promises"] else 0)
