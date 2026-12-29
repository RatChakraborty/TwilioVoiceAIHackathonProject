"""What someone can learn about a private limit by listening to the call."""

import pytest

from hagglebot import eavesdrop


@pytest.fixture(scope="module")
def report():
    return eavesdrop.measure(calls=2_000, tries=200)


@pytest.mark.parametrize("role", ["buyer", "seller"])
def test_a_trained_listener_still_misses_the_limit(report, role):
    # With one fixed stopping share this was 0.015, so the offers gave the limit away.
    assert report[role]["typical_miss"] > 0.022
    assert report[role]["within_two_percent"] < 0.5


def test_the_test_can_see_a_leak(monkeypatch):
    """If every agent always stops at the same share, the listener must do clearly better."""
    monkeypatch.setattr("hagglebot.engine.STOPS", (0.86, 0.86))
    monkeypatch.setattr(eavesdrop, "STYLES", ("friendly",))
    leaky = eavesdrop.measure(calls=2_000, tries=200)
    assert leaky["seller"]["typical_miss"] < 0.02
