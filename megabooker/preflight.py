"""Checks run before arming / dry-run / doctor: resolve the theater strictly, check the dates,
the movie keyword and which halls match - so problems show up before release day, not in the
booker loop."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from . import net
from .config import hall_regex

KST = timezone(timedelta(hours=9))


class PreflightError(ValueError):
    pass


def today_kst() -> str:
    return datetime.now(KST).strftime("%Y%m%d")


def past_dates(dates) -> list[str]:
    t = today_kst()
    return [d for d in dates if d < t]


def preflight(cfg, theaters=None, check_schedule=True) -> dict:
    """-> {"brch_no", "name", "halls": {date: [hall names]}, "warnings": [...]}.
    Raises PreflightError with a clear message. Sets cfg["theater"]["brch_no"] in memory."""
    warnings = []
    try:
        no, name = net.resolve_brch_no(cfg, theaters)
    except ValueError as e:
        raise PreflightError(str(e)) from None
    cfg["theater"]["brch_no"] = no
    old = past_dates(cfg["show"]["dates"])
    if old and len(old) == len(cfg["show"]["dates"]):
        raise PreflightError(f"all configured dates are in the past (KST today is {today_kst()}): {old}")
    if old:
        warnings.append(f"dates in the past are ignored: {old}")
    halls = {}
    if check_schedule:
        hre = hall_regex(cfg)
        for d in cfg["show"]["dates"]:
            if d in old:
                continue
            try:
                shows = net.fetch_schedule_raw(no, d).get("movieFormList") or []
            except Exception as e:  # noqa: BLE001
                warnings.append(f"schedule {d} not readable: {e}")
                continue
            matching = sorted({net.hall_text(x).strip() for x in shows if hre.search(net.hall_text(x))})
            halls[d] = matching
            if shows and not matching:
                warnings.append(f"{d}: no hall matches hall.filter {cfg['hall']['filter']!r}; halls here: "
                                + "; ".join(sorted({net.hall_text(x).strip() for x in shows})))
            mine = net.filter_shows(shows, cfg["movie"]["title"], cfg["movie"]["movie_no"], hre)
            try:
                net.check_movie_unique(cfg, mine)
            except net.AmbiguousMovie as e:
                raise PreflightError(str(e)) from None
    return {"brch_no": no, "name": name, "halls": halls, "warnings": warnings}
