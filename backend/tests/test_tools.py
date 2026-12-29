"""The commands we run ourselves: measuring, rehearsing, playing in a terminal, and training data."""

import asyncio
import json
import random
import sys
from pathlib import Path

import pytest

from hagglebot import play, rehearse
from hagglebot.edge_cases import CASES
from hagglebot.edge_cases_final import FINAL_CASES
from hagglebot.evaluate import evaluate
from hagglebot.guard import check_options
from hagglebot.samples import SAMPLES
from hagglebot.shorthand import read
from hagglebot.speech import check_line, fill

MODEL = Path(__file__).parents[2] / "model"
sys.path.insert(0, str(MODEL))

import make_data
import mix
import outside
import tactics
from more_words import MORE
from phrases import compose
from scenes import haggles


def test_the_numbers_in_the_readme_still_hold():
    report = evaluate(deals=300)
    ours, theirs = report["hagglebot"], report["pact_style"]
    assert report["deals_made_when_impossible"] == 0
    assert ours["agreement_rate"] == 1 and ours["value_captured"] > 0.96
    assert ours["value_captured"] > theirs["value_captured"]
    assert 0.45 < ours["buyer_share_of_value"] < 0.62, "neither side is favoured"
    assert evaluate(deals=40) == evaluate(deals=40)


async def test_calm_callers_reach_deals():
    report = await rehearse.many(40, seed=900, chaos=0)
    assert not report["broken_promises"] and "CANCELLED" not in report["endings"]
    assert report["endings"]["ACCEPTED"] >= 15


def test_a_model_rehearsal_needs_a_model(monkeypatch):
    monkeypatch.setenv("LOCAL_MODEL_PATH", "")
    with pytest.raises(SystemExit):
        asyncio.run(rehearse.many(1, use_model=True))


@pytest.mark.parametrize(
    "sample, last, ending", [("couch", "yes", "ACCEPTED"), ("bike", "no", "NO_DEAL")]
)
async def test_playing_in_the_terminal(monkeypatch, capsys, sample, last, ending):
    listing, _ = SAMPLES[sample]()
    limit = str(listing.asking_minor // 100)
    answers = iter([limit, *(["either is fine"] * len(listing.issues)), "nothing else", "yes"])

    async def ask(prompt):
        if "Deal?" in prompt:
            return last
        return next(answers, "") if "you >" in prompt else ""

    for name in ("LOCAL_MODEL_PATH", "LLM_BASE_URL"):
        monkeypatch.setenv(name, "")
    monkeypatch.setattr(play, "ask", ask)
    # Pick what the terminal shows, so that the brief is always answered in the order it is asked.
    await play.play(sample)
    shown = capsys.readouterr().out
    assert f"Result: {ending}" in shown and "SELLER:" in shown and "BUYER:" in shown


# Training data


def test_listening_examples_are_true_and_never_from_an_exam():
    exam = {" ".join(sorted(make_data.words(c.text))) for c in [*CASES, *FINAL_CASES]}
    rows = make_data.make(400, seed=5)
    assert len({(r["prompt"], r["answer"]) for r in rows}) == 400
    for row in rows:
        assert " ".join(sorted(make_data.words(row["said"]))) not in exam
        assert row["prompt"].endswith("<|im_start|>assistant\n") and row["answer"]


def test_every_listening_answer_can_be_read_back():
    rng, checked = random.Random(3), 0
    while checked < 300:
        scene = make_data.Scene(rng)
        said, meant = scene.price()
        if not (row := make_data.finish(scene, said, meant, "nothing")):
            continue
        heard, _ = read(row["answer"], row["said"], scene.listing)
        assert heard.counter_minor == round(meant["counter"] * 100), row
        checked += 1


def test_no_phrase_means_two_things():
    """The same words may differ by side. "I'd feel robbed" is lower for a buyer, higher to sell."""
    seen = {}
    for name, lines in MORE.items():
        seller = name.startswith("seller")
        sides = ["seller"] if seller else ["buyer"]
        if not seller and f"seller_{name}" not in MORE and " " not in name:
            sides.append("seller")
        for line in lines:
            for side in sides:
                meaning = seen.setdefault((line.lower(), side), name)
                assert meaning == name, f"{line!r} is under {meaning} and {name}"


def test_spoken_examples_pass_our_own_checks():
    rng, lines = random.Random(8), 0
    for _ in range(40):
        game = haggles(rng)
        for turn, move in enumerate(game.history):
            line = compose(rng, game.listing, move, game.styles[move.role], game.history[:turn])
            assert "$" not in line, "amounts are left for code to fill in"
            spoken = fill(line, move)
            before = [m for m in game.history[:turn] if m.role == move.role and m.terms]
            assert before or check_options(spoken, move, game.listing, None) != "wrong option"
            lines += check_line(spoken, game.listing, move, game.history[:turn]) is None
    assert lines > 150


def test_tactic_examples_offer_a_real_choice_and_hide_limits():
    for row in tactics.examples({}, 60, seed=2):
        choices = row["prompt"].partition("choices: ")[2].partition("<|im_end|>")[0].split()
        assert row["answer"] in choices and len(choices) > 1
        assert "limit" not in row["prompt"]


def test_mixing_keeps_held_back_rows_out_of_training(tmp_path, monkeypatch):
    def rows(name, count, **more):
        text = "".join(
            json.dumps({"prompt": f"{name} {i}", "answer": "x", **more}) + "\n"
            for i in range(count)
        )
        (tmp_path / f"{name}.jsonl").write_text(text)

    rows("hear", 300)
    rows("tactics", 200)
    rows("lines", 80, votes=[1, 2])
    rows("outside", 40, **{"from": "casino"})
    monkeypatch.setattr(mix, "composed", lambda count, seed: [{"prompt": "p", "answer": "a"}] * 16)
    monkeypatch.setattr(sys, "argv", ["mix.py", str(tmp_path)])
    mix.main()

    def load(name):
        return [json.loads(line) for line in (tmp_path / f"{name}.jsonl").read_text().splitlines()]

    mixed, held = load("mixed"), load("held")
    made_up = {"p"}  # Stands in for composed lines, which are all alike here.
    assert not ({r["prompt"] for r in mixed} & {r["prompt"] for r in held}) - made_up
    assert sum(r["prompt"].startswith("lines") for r in mixed) == 70 * 4
    assert not any(r["prompt"].startswith("outside") for r in mixed)
    assert not any("votes" in r for r in mixed)


def test_public_conversations_leave_out_health_and_labels(tmp_path):
    def say(who, text):
        return {"id": who, "text": text}

    talk = [
        say("a", "Hello there, what would you like to have?"),
        say("b", "I would like two of the firewood please 🙂"),
        say("a", "I need extra water because of my medical condition today"),
        say("b", "Okay"),
        say("a", "Submit-Deal"),
    ]
    (tmp_path / "casino_train.json").write_text(json.dumps([{"chat_logs": talk}]))
    found = outside.casino(tmp_path)
    assert [r["answer"] for r in found] == ["I would like two of the firewood please"]


def test_the_training_scripts_are_valid():
    for path in MODEL.glob("*.py"):
        compile(path.read_text(), str(path), "exec")
