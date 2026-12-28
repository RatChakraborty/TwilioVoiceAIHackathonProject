"""How a live call felt, in numbers. Holds times and counts only, never words or prices."""

import json
import logging
import time
from dataclasses import dataclass, field

log = logging.getLogger(__name__)


def _worst(values: list[float]) -> float:
    """The 90th percentile, so one odd line does not hide how the rest went."""
    ordered = sorted(values)
    return round(ordered[int(0.9 * (len(ordered) - 1))], 3) if ordered else 0.0


@dataclass
class Quality:
    # Silence between one line ending and the next one starting.
    gaps: list[float] = field(default_factory=list)
    # How far apart the two phones finished the same line.
    drift: list[float] = field(default_factory=list)
    writing: list[float] = field(default_factory=list)
    whispers: list[float] = field(default_factory=list)
    unreported: int = 0
    _ended: float | None = None

    def line_started(self) -> None:
        if self._ended is not None:
            self.gaps.append(time.monotonic() - self._ended)

    def line_ended(self, ends: list[float], disturbed: bool) -> None:
        """A pause for a whisper is not a slow line, so it does not count as a gap."""
        self._ended = None if disturbed else time.monotonic()
        if len(ends) == 2 and not disturbed:
            self.drift.append(abs(ends[0] - ends[1]))

    def summary(self) -> dict:
        return {
            "silence_seconds": _worst(self.gaps),
            "phones_apart_seconds": _worst(self.drift),
            "writing_seconds": _worst(self.writing),
            "whisper_seconds": _worst(self.whispers),
            "whispers": len(self.whispers),
            "missing_playback_reports": self.unreported,
        }

    def log(self, deal_id: str, status: str) -> None:
        log.info("call quality %s %s %s", deal_id, status, json.dumps(self.summary()))
