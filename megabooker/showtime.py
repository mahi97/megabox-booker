"""Which showtime to book, given the best arrangement each one offers.

Rules (all configurable in [show]):
  * eligible starts: earliest <= start < latest (Megabox writes after-midnight shows as 24:00+;
    they compare correctly, e.g. latest = "25:00" allows a 24:30 show);
  * time penalty, in seat-value points:
      earliest eligible show starting >= preferred_after      0
      each later show starting >= preferred_after          +later_step per position
      eligible shows starting before preferred_after       early_penalty
      each later date in show.dates                         +date_step per position
  * across shows the higher (best value - penalty) wins; ties -> earlier date, earlier start.
"""
from __future__ import annotations

from dataclasses import dataclass

from .common import hhmm_to_min


@dataclass
class Policy:
    earliest: int = 0
    latest: int = 30 * 60
    preferred_after: int = 0
    early_penalty: float = 3.0
    later_step: float = 1.5
    date_step: float = 5.0
    early_wait_s: float = 120.0

    @classmethod
    def from_config(cls, cfg):
        s = cfg["show"]
        return cls(hhmm_to_min(s["earliest"]), hhmm_to_min(s["latest"]), hhmm_to_min(s["preferred_after"]),
                   float(s["early_penalty"]), float(s["later_step"]), float(s["date_step"]), float(s["early_wait_s"]))

    def eligible(self, start: str) -> bool:
        try:
            m = hhmm_to_min(start)
        except ValueError:
            return False
        return self.earliest <= m < self.latest

    def preferred(self, start: str) -> bool:
        return self.eligible(start) and hhmm_to_min(start) >= self.preferred_after

    def penalties(self, starts: list[str]) -> dict[str, float]:
        """Penalty per start time of ONE date; ineligible starts are absent."""
        pref = sorted({s for s in starts if self.preferred(s)}, key=hhmm_to_min)
        out = {s: i * self.later_step for i, s in enumerate(pref)}
        for s in starts:
            if self.eligible(s) and not self.preferred(s):
                out[s] = self.early_penalty
        return out

    def show_penalties(self, shows: list[dict], dates: list[str]) -> dict[str, float]:
        """{playSchdlNo: penalty} over shows of several dates (each show has playDe, playStartTime)."""
        out = {}
        for di, d in enumerate(dates):
            day = [x for x in shows if x.get("playDe") == d]
            pen = self.penalties([x["playStartTime"] for x in day])
            for x in day:
                if x["playStartTime"] in pen:
                    out[x["playSchdlNo"]] = pen[x["playStartTime"]] + di * self.date_step
        return out

    def ready(self, shows: list[dict], first_early_seen: float | None, now: float, polling: bool):
        """Is the schedule 'ready' to book? -> (ready, first_early_seen).
        Ready = some eligible show at/after preferred_after. If only earlier eligible shows exist,
        wait early_wait_s after first seeing them (more may still be loading) when polling."""
        elig = [x for x in shows if self.eligible(x["playStartTime"])]
        if any(self.preferred(x["playStartTime"]) for x in elig):
            return True, first_early_seen
        if elig:
            if not polling:
                return True, first_early_seen
            if first_early_seen is None:
                first_early_seen = now
            return now - first_early_seen >= self.early_wait_s, first_early_seen
        return False, first_early_seen


def order_attempts(attempts: list[dict]) -> list[dict]:
    """attempts: {"show", "adjusted", "candidates", ...}; best first."""
    attempts = [a for a in attempts if a and a.get("candidates")]
    attempts.sort(key=lambda a: (-a["adjusted"], a["show"].get("playDe", ""), hhmm_to_min(a["show"]["playStartTime"])))
    return attempts
