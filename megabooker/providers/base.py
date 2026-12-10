"""The provider interface: what a cinema / reservation site must supply to megabooker.

A *provider* adapts one booking site to megabooker's generic parts (seat ranking, showtime
policy, supervisor + markers, alerts, GUI, rescue protocol). The Megabox adapter
(``providers/megabox.py``) is the reference implementation; it only delegates to the existing,
live-tested modules.

The methods fall into three groups:

* **Discovery** (anonymous, read-only): venues, titles/events, sessions (showtimes), seat maps.
* **Selection**: the site's click rule, i.e. how a target seat set must be clicked.
* **Booking** (logged in, changes server state): session check, hold, payment-page check, pay,
  release, cancel, and ``book()`` = one full booking run that follows the shared protocol
  (exit codes, ``booker.paying`` / ``booker.done`` markers, ``rescue_status.json``).

Normalized shapes (plain dicts, so they serialize to JSON for the GUI and logs):

* venue:   ``{"id": str, "name": str}``
* event:   ``{"id": str, "title": str, ...provider extras}``
* session: ``{"id": str, "venue_id": str, "event_id": str, "date": "YYYYMMDD", "start": "HH:MM"``
  (24:00+ for after midnight), ``"hall": str, "raw": dict}``
* seat map: a :class:`megabooker.hall.Hall` plus the raw payload (the payload is what
  ``Hall.site_free`` and the price check read).

See docs/EXTENDING.md for what a new provider must implement *and prove* before it is accepted.
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any

from ..hall import Hall


class Provider(ABC):
    """Abstract base class for a booking site. Subclass it and register it in ``providers``."""

    #: registry key, also the value of ``provider = "..."`` in config.toml
    name: str = ""
    #: human-readable site name
    title: str = ""
    #: base URL of the site (used for alert links)
    base_url: str = ""

    # ------------------------------------------------------------ discovery --
    @abstractmethod
    def resolve_venue(self, cfg: dict) -> dict:
        """Resolve the configured venue strictly -> ``{"id", "name"}``.
        Must refuse ambiguous names (raise ``ValueError`` with suggestions)."""

    @abstractmethod
    def list_events(self, kind: str = "now", query: str = "") -> list[dict]:
        """Titles / events the user can pick (``kind``: "now" on sale, "soon" announced)."""

    @abstractmethod
    def list_sessions(self, cfg: dict, venue_id: str, date: str) -> list[dict]:
        """Sessions (showtimes) of the configured title at ``venue_id`` on ``date`` (YYYYMMDD),
        normalized as documented above. Anonymous; called by the poller, so it must be cheap."""

    @abstractmethod
    def fetch_seat_map(self, session: dict) -> tuple[Hall, dict]:
        """-> (Hall, raw payload) for one session. The Hall is what the ranker scores."""

    # ------------------------------------------------------------ selection --
    @abstractmethod
    def click_plan(self, hall: Hall, target, site_free: set) -> list | None:
        """The ordered seat clicks that select exactly ``target`` on this site, or None if the
        site's selection rule cannot produce that set. Sites without special rules can return
        ``sorted(target)``."""

    # -------------------------------------------------------------- booking --
    @abstractmethod
    def session_check(self) -> str:
        """Is the saved login still valid? Returns a short status string (e.g. ``"loginYn=Y"``)."""

    @abstractmethod
    def book(self, cfg: dict, **opts: Any) -> int:
        """One full booking run (poll -> plan -> select -> hold -> verify -> pay or rescue).
        Must follow the shared protocol: exit codes (docs/REFERENCE.md), the ``booker.paying``
        marker written and fsync'd before any pay click, ``rescue_status.json`` + the rescue
        command file while a hold waits for the user, and never more than one booking."""

    @abstractmethod
    def hold(self, cfg: dict, session_id: str, *, release: bool = True, **opts: Any) -> int:
        """Hold seats for one specific session, run the payment-page check, and (``release=True``)
        release the hold again without paying. This is the live acceptance test every provider
        must pass. Returns an exit code."""

    @abstractmethod
    def verify_payment(self, run: Any, selection: dict) -> tuple[bool, str]:
        """On the payment page of a live run: does the amount, ticket rows and seat list match
        the selection? -> (ok, detail). If the price cannot be verified, return False."""

    @abstractmethod
    def pay(self, run: Any, selection: dict, *, auto_pin: bool = True) -> tuple[str, str]:
        """Pay a verified hold -> (status, detail), status one of
        ``paid | pin_required | error | mismatch | unknown``."""

    @abstractmethod
    def release(self, hold_ref: str) -> str:
        """Release a hold by the site's hold reference (e.g. a transaction number)."""

    @abstractmethod
    def cancel(self, seat: str, date: str, *, yes: bool = False) -> int:
        """Cancel a finished booking (only when the site says it is free to cancel)."""


#: every abstract method a provider must implement (used by the contract tests)
REQUIRED_METHODS = tuple(sorted(Provider.__abstractmethods__))
