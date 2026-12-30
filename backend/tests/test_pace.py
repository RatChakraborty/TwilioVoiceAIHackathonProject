"""How long a caller waits for the haggling to begin."""

import pytest
from test_app import QUICK, settings
from test_calls import Line

from hagglebot.deals import Deals
from hagglebot.leg import Timing

PACE = Timing()


def seconds(line: str) -> float:
    return PACE.lead_seconds + len(line) / PACE.chars_per_second


@pytest.mark.parametrize(
    "words, answers, most",
    [
        ("practice", ["two thirty, and I can pay cash", "yes"], 30),
        ("challenge", [], 15),
    ],
)
async def test_the_first_offer_comes_quickly(tmp_path, words, answers, most):
    """Counts only what we make them listen to, at the speed our voices talk."""
    deals = Deals(settings(tmp_path), timing=QUICK)
    line = Line(deals)
    await line.send(type="setup")
    await line.until("key in your code")
    await line.send(type="prompt", voicePrompt=words)
    for cue, reply in zip(["the most you'd pay", "Right?"], answers, strict=False):
        await line.until(cue)
        await line.send(type="prompt", voicePrompt=reply)
    await line.until("My client")
    first = next(i for i, said in enumerate(line.said) if "My client" in said)
    waited = sum(map(seconds, line.said[:first]))
    await deals.close()
    assert waited < most, line.said[: first + 1]
