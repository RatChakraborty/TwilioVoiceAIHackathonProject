"""The exams that came with phone speech and with people who do their own haggling."""

import asyncio
import json

import pytest

from hagglebot import exam
from hagglebot.edge_cases import CASES
from hagglebot.edge_cases_talk import ANSWERS, FACTS, FINAL_TALK, TALK
from hagglebot.exam import FINAL_TALK_CASES, SPOKEN, TALK_CASES, questions, sit
from hagglebot.money import rejoin


def test_every_exam_sentence_has_a_recording():
    texts = [c.text for c in CASES] + [c[0] for c in TALK] + [c[0] for c in ANSWERS]
    assert set(texts) == set(SPOKEN)
    changed = sum(exam.heard_by_phone(t).lower().strip(".") != t.lower().strip(".") for t in texts)
    assert changed > len(texts) // 10, "a phone line always loses something"


def test_the_kept_back_exam_shares_nothing_with_the_practice_one():
    assert not {t for t, *_ in FINAL_TALK} & {t for t, *_ in TALK}
    assert not {t for t, *_ in FINAL_TALK} & set(SPOKEN)


def test_every_answer_is_in_the_facts():
    assert all(sum(wanted in f for f in FACTS) == 1 for _, wanted in ANSWERS if wanted)


async def test_the_written_rules_hold_up_on_a_phone_line():
    """These floors only stop the fallback from getting worse. The trained model has its own in CI."""
    typed, spoken = await sit(None, TALK_CASES), await sit(None, TALK_CASES, spoken=True)
    assert typed["right"] >= 0.9 and spoken["right"] >= 0.8
    assert (await questions())["wrong"] == 0
    assert (await questions(spoken=True))["wrong"] <= 0.06
    assert len(FINAL_TALK_CASES) == 40


@pytest.mark.parametrize(
    "heard, meant",
    [
        ("$2.25 and it's yours", "$225"),
        ("2-10, and I'll be there tonight", "$210"),
        ("see you at 7-15", "7-15"),
        ("I'd pay 230", "230"),
    ],
)
def test_split_amounts_are_put_back_together(heard, meant):
    assert meant in rejoin(heard, 25_000)


def test_the_exam_prints_a_report(monkeypatch, capsys):
    monkeypatch.setenv("LOCAL_MODEL_PATH", "")
    monkeypatch.setenv("LLM_BASE_URL", "")
    asyncio.run(exam.main(False, TALK_CASES, spoken=True))
    shown = json.loads(capsys.readouterr().out)
    assert shown["rules"]["cases"] == len(TALK) and "questions, rules" in shown
