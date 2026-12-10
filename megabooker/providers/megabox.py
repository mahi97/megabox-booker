"""Megabox (메가박스, Korea): the reference provider.

A thin adapter: every method delegates to the existing, live-tested modules (net, hall,
clickrule, booker, tools, login). Nothing here changes how a Megabox booking runs; the
hold -> verify -> pay -> rescue path stays in ``megabooker.booker.Booker``.
"""
from __future__ import annotations

import html
from typing import Any

from .. import net
from ..hall import Hall
from .base import Provider


class MegaboxProvider(Provider):
    name = "megabox"
    title = "Megabox (메가박스)"
    base_url = net.BASE

    # ------------------------------------------------------------ discovery --
    def resolve_venue(self, cfg: dict) -> dict:
        brch_no, name = net.resolve_brch_no(cfg)
        return {"id": brch_no, "name": name}

    def list_events(self, kind: str = "now", query: str = "") -> list[dict]:
        return [{"id": m["movie_no"], **m} for m in net.movie_list(kind, query)["movies"]]

    def list_sessions(self, cfg: dict, venue_id: str, date: str) -> list[dict]:
        return [self.normalize_session(x, venue_id) for x in net.fetch_shows(cfg, venue_id, date)]

    @staticmethod
    def normalize_session(show: dict, venue_id: str = "") -> dict:
        return {"id": show["playSchdlNo"], "venue_id": show.get("brchNo") or venue_id,
                "event_id": show.get("rpstMovieNo") or show.get("movieNo") or "",
                "date": show.get("playDe") or "", "start": show.get("playStartTime") or "",
                "hall": html.unescape(show.get("theabExpoNm") or ""), "raw": show}

    def fetch_seat_map(self, session: dict) -> tuple[Hall, dict]:
        payload = net.fetch_seats(session["id"], session["venue_id"])
        return Hall.from_payload(payload), payload

    # ------------------------------------------------------------ selection --
    def click_plan(self, hall: Hall, target, site_free: set) -> list | None:
        from ..clickrule import click_plan
        return click_plan(hall, target, site_free)

    # -------------------------------------------------------------- booking --
    def session_check(self) -> str:
        from ..login import check_session
        return f"loginYn={check_session()}"

    def _booker(self, cfg: dict, **opts: Any):
        from ..booker import Booker
        return Booker(cfg, **opts)

    def book(self, cfg: dict, **opts: Any) -> int:
        return self._booker(cfg, **opts).run()

    def hold(self, cfg: dict, session_id: str, *, release: bool = True, **opts: Any) -> int:
        # == megabooker run --play-schdl-no <id> --test-release
        return self._booker(cfg, play_schdl_no=session_id, test_release=release, **opts).run()

    def verify_payment(self, run: Any, selection: dict) -> tuple[bool, str]:
        pf = run.pay_frame()
        if not pf:
            return False, "payment frame not found"
        return run.verify_payment(pf, selection)

    def pay(self, run: Any, selection: dict, *, auto_pin: bool = True) -> tuple[str, str]:
        return run.auto_pay(selection, auto_pin=auto_pin)

    def release(self, hold_ref: str) -> str:
        from ..tools import release_hold
        return release_hold(hold_ref)

    def cancel(self, seat: str, date: str, *, yes: bool = False) -> int:
        from ..tools import cancel_booking
        return cancel_booking(seat, date, yes=yes)
