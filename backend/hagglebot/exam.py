"""Score how well the agent understands odd whispers: `python -m hagglebot.exam`.

Runs the written rules on their own, then with each language model that is set up. A miss means
the agent asks again or does nothing. A wrong action is worse, because it does something nobody asked
for, so the two are counted apart. When the local model hesitates, the agent asks "Do you want me to...?"
before it acts, so a wrong guess there does no damage.

`--spoken` gives it the same sentences as a phone line delivers them: read out by a voice, sent through 8 kHz
phone sound with noise, and written down by a speech recognizer, mistakes included. `--talk` is the exam for
people who haggle with an agent themselves, with their answers to an offer and their questions.
"""

import argparse
import asyncio
import json
import time
from collections import Counter, defaultdict
from pathlib import Path

from .answers import look_up
from .config import Settings
from .edge_cases import CASES, Case
from .edge_cases_final import FINAL_CASES
from .edge_cases_talk import ANSWERS, FACTS, FINAL_TALK, TALK
from .listen import Heard, Listener, by_rule
from .llm import Model
from .local_model import LocalModel
from .money import rejoin
from .samples import couch

TALK_CASES = [Case("talk", text, role, "offer", expect) for text, role, expect in TALK]
FINAL_TALK_CASES = [Case("talk", text, role, "offer", expect) for text, role, expect in FINAL_TALK]
ASKED = "Do you accept $210 with pickup on Saturday and no delivery?"


def actions(heard: Heard, focus: str | None) -> dict:
    """What the agent would do about it, without fields that change nothing."""
    if focus == "confirm":
        yes = heard.answer == "yes" or (heard.accept and heard.answer != "no")
        no = heard.answer == "no" or heard.walk
        return {"answer": "yes" if yes else "no" if no else None}
    found: dict = {}
    if heard.limit_minor is not None:
        found["limit"] = heard.limit_minor / 100
    if focus == "offer" and heard.counter_minor is None and "limit" in found:
        found["counter"] = found.pop("limit")  # Out loud, any price is an offer.
    if focus == "limit" and heard.limit_minor is None and heard.counter_minor is not None:
        found["limit"] = heard.counter_minor / 100  # The brief treats any price as the answer.
    elif heard.counter_minor is not None and focus != "limit":
        found["counter"] = heard.counter_minor / 100
    for name in ("accept", "walk", "hold", "repeat"):
        if getattr(heard, name):
            found[name] = True
    if heard.nudge:
        found["nudge"] = heard.nudge
    if heard.style:
        found["style"] = heard.style
    if heard.hands_off is not None:
        found["hands_off"] = heard.hands_off
    refused = {w.option for w in heard.wishes if not w.acceptable}
    wanted = {w.option for w in heard.wishes if w.acceptable}
    # With two options, wanting one and refusing the other say the same thing.
    if wanted:
        found["want"] = wanted
    if refused:
        found["refuse"] = refused
    if worth := [w.worth_minor for w in heard.wishes if w.worth_minor]:
        found["worth"] = worth[0] / 100
    if heard.remark:
        found["remark"] = heard.remark
    return found


OTHER = {"tonight": "saturday", "saturday": "tonight", "collect": "deliver", "deliver": "collect"}


def judge(case: Case, found: dict) -> str:
    """right, missed or wrong."""
    want = dict(case.expect)
    if case.focus == "confirm":
        if found == want:
            return "right"
        return "missed" if found["answer"] is None else "wrong"
    named = set(want.pop("want", []))
    refused = set(want.pop("refuse", []))
    keyword = want.pop("remark", None)
    found = dict(found)
    remark = found.pop("remark", "")
    got_named, got_refused = found.pop("want", set()), found.pop("refuse", set())

    extra = bool(remark) and not keyword
    # Ruling an option out is only right if they did, or if they asked for the other one.
    extra |= bool(got_refused - refused - {OTHER[o] for o in named})
    extra |= bool(got_named - named - {OTHER[o] for o in refused})
    extra |= any(want.get(k) != v for k, v in found.items())
    if extra:
        return "wrong"
    complete = all(found.get(k) == v for k, v in want.items())
    complete &= all(o in got_named or OTHER[o] in got_refused for o in named)
    complete &= refused <= got_refused
    complete &= not keyword or keyword in remark.lower()
    return "right" if complete else "missed"


def heard_by_phone(text: str) -> str:
    """What the speech recognizer wrote down for one exam sentence. See `model/over_the_phone.py`."""
    return SPOKEN[text]


SPOKEN: dict[str, str] = json.loads(Path(__file__).with_name("spoken.json").read_text())


async def sit(
    listener: Listener | None, cases: list[Case] = CASES, at_once: int = 1, spoken: bool = False
) -> dict:
    listing, _ = couch()
    gate = asyncio.Semaphore(at_once)

    async def one(case: Case):
        async with gate:
            began = time.monotonic()
            text = heard_by_phone(case.text) if spoken else case.text
            text = rejoin(text, listing.asking_minor)
            if listener:
                heard = await listener.hear(
                    text, listing, case.role, case.focus, ASKED if case.focus else ""
                )
            else:
                heard = by_rule(text, listing, case.role, case.focus)
            found = actions(heard, case.focus)
            asks = (
                bool(found) and case.focus in (None, "offer") and not heard.sure and not heard.walk
            )
            return case, found, judge(case, found), time.monotonic() - began, asks

    results = await asyncio.gather(*(one(c) for c in cases))
    total = Counter(verdict for _, _, verdict, *_ in results)
    groups: dict[str, Counter] = defaultdict(Counter)
    for case, _, verdict, *_ in results:
        groups[case.group][verdict] += 1
    times = sorted(t for *_, t, _ in results)
    unasked = sum(verdict == "wrong" and not asks for _, _, verdict, _, asks in results)
    return {
        "cases": len(results),
        "right": round(total["right"] / len(results), 3),
        "missed": round(total["missed"] / len(results), 3),
        "wrong_action": round(total["wrong"] / len(results), 3),
        "asked_first": round(sum(asks for *_, asks in results) / len(results), 3),
        "wrong_without_asking": round(unasked / len(results), 3),
        "seconds_typical": round(times[len(times) // 2], 2),
        "seconds_slowest_tenth": round(times[int(len(times) * 0.9)], 2),
        "groups": {g: f"{c['right']}/{sum(c.values())}" for g, c in groups.items()},
        "failures": [
            f"{verdict}{' but asked' if asks else ''}: {case.text!r} wanted {case.expect} got {found}"
            for case, found, verdict, _, asks in results
            if verdict != "right"
        ],
    }


async def questions(local: LocalModel | None = None, spoken: bool = False) -> dict:
    """How often a question gets the right fact, no fact when there is none, or a wrong one."""
    listing, seller = couch()
    listing = listing.model_copy(update={"description": "", "facts": FACTS})
    total, failures = Counter(), []
    for question, wanted in ANSWERS:
        text = heard_by_phone(question) if spoken else question
        found = await look_up(text, listing, seller, [], local)
        # Saying nothing makes the agent ask its person, which is slower but never false.
        verdict = "missed" if wanted and not found else "wrong"
        if (wanted in found) if wanted else not found:
            verdict = "right"
        total[verdict] += 1
        if verdict != "right":
            failures.append(f"{verdict}: {text!r} wanted {wanted!r} got {found!r}")
    return {
        "questions": len(ANSWERS),
        **{v: round(total[v] / len(ANSWERS), 3) for v in ("right", "missed", "wrong")},
        "failures": failures,
    }


async def main(show: bool, cases: list[Case], spoken: bool = False) -> dict:
    settings = Settings()
    model = Model(settings)
    local = LocalModel(settings.local_model_path, settings.local_model_threads, timeout=30)
    local.load()
    runs = {"rules": await sit(None, cases, spoken=spoken)}
    if local.ready:
        runs["local model"] = await sit(Listener(model, local), cases, spoken=spoken)
    if model.ready:
        runs[settings.llm_model] = await sit(Listener(model), cases, spoken=spoken)
    if cases is TALK_CASES:
        runs["questions, rules"] = await questions(spoken=spoken)
        if local.ready:
            runs["questions, local model"] = await questions(local, spoken)
    await model.close()
    if not show:
        for run in runs.values():
            run.pop("failures")
    print(json.dumps(runs, indent=2, default=str))
    return runs


def shortfall(runs: dict, at_least: float, unasked_at_most: float) -> str:
    """Why the trained model is not good enough to ship, or an empty string."""
    if not (run := runs.get("local model")):
        return "the trained model did not load"
    if run["right"] < at_least:
        return f"only {run['right']:.1%} right, and {at_least:.1%} is needed"
    if run["wrong_without_asking"] > unasked_at_most:
        return f"{run['wrong_without_asking']:.1%} wrong without asking, over {unasked_at_most:.1%}"
    return ""


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--failures", action="store_true", help="list every case that was not right"
    )
    parser.add_argument("--final", action="store_true", help="use the exam that was kept back")
    parser.add_argument("--spoken", action="store_true", help="as heard over a phone line")
    parser.add_argument("--talk", action="store_true", help="people who do their own haggling")
    parser.add_argument(
        "--at-least", type=float, help="fail unless the trained model gets this right"
    )
    parser.add_argument("--unasked-at-most", type=float, default=1.0, help="and this limit is kept")
    args = parser.parse_args()
    if args.final and args.spoken:
        parser.error("the exam that was kept back has not been recorded")
    kept = FINAL_TALK_CASES if args.talk else FINAL_CASES
    chosen = kept if args.final else TALK_CASES if args.talk else CASES
    report = asyncio.run(main(args.failures, chosen, args.spoken))
    if args.at_least is not None:
        raise SystemExit(shortfall(report, args.at_least, args.unasked_at_most) or 0)
