# Extending megabooker to other cinemas and reservation sites

megabooker was built for Megabox, but most of it does not care which site it talks to. This page
explains the **provider interface**, what is reusable as-is, and what a new provider must
implement **and prove** before it is accepted.

> **Personal, single-booking use only.** Every provider keeps megabooker's limits: one booking
> per run, one account, the site's own ticket maximum (never more than 8), a human in the loop for
> money and PINs. Each site's terms of service apply to you; many forbid automation. Providers
> that circumvent CAPTCHAs, waiting rooms or purchase limits are rejected (see
> [CONTRIBUTING.md](../CONTRIBUTING.md)).

## The interface

[`megabooker/providers/base.py`](../megabooker/providers/base.py) defines `Provider`, an
abstract class. [`megabooker/providers/megabox.py`](../megabooker/providers/megabox.py) is the
reference implementation: a thin adapter that only delegates to the existing modules, so the
live-tested Megabox code paths are unchanged.

| Group | Method | Megabox delegates to |
|---|---|---|
| discovery | `resolve_venue(cfg)` -> `{"id", "name"}`; strict, refuses ambiguous names | `net.resolve_brch_no` |
| | `list_events(kind, query)` (titles; `now` / `soon`) | `net.movie_list` |
| | `list_sessions(cfg, venue_id, date)` -> normalized sessions | `net.fetch_shows` |
| | `fetch_seat_map(session)` -> `(Hall, raw payload)` | `net.fetch_seats` + `Hall.from_payload` |
| selection | `click_plan(hall, target, site_free)` (the site's click rule) | `clickrule.click_plan` |
| booking | `session_check()` | `login.check_session` |
| | `book(cfg, **opts)` one full run (poll -> plan -> select -> hold -> verify -> pay / rescue) | `booker.Booker(...).run()` |
| | `hold(cfg, session_id, release=True)` hold, check payment page, release | `Booker(play_schdl_no=..., test_release=True).run()` |
| | `verify_payment(run, selection)` -> `(ok, detail)` | `Booker.verify_payment` |
| | `pay(run, selection, auto_pin=...)` -> `(status, detail)` | `Booker.auto_pay` |
| | `release(hold_ref)` | `tools.release_hold` |
| | `cancel(seat, date, yes=...)` | `tools.cancel_booking` |

Normalized shapes are documented in the module docstring (sessions are plain dicts with `id`,
`venue_id`, `event_id`, `date`, `start` (24:00+ after midnight), `hall`, `raw`).

### Registry and config

```toml
provider = "megabox"     # top level, before any [section]; default "megabox"
```
`megabooker/providers/__init__.py` maps names to `"module:Class"` strings (no import until
used). `config.py` rejects unknown names. To add one:

```python
# megabooker/providers/__init__.py
REGISTRY = {
    "megabox": "megabooker.providers.megabox:MegaboxProvider",
    "mycinema": "megabooker.providers.mycinema:MyCinemaProvider",
}
```

Today the CLI, GUI and supervisor still drive the Megabox `Booker` directly; the registry and
`provider` key are the seam where a second provider plugs in. Wiring `cli.py` (`run`, `arm`,
`dry-run`, `rank`) to `providers.for_config(cfg)` is part of the first new-provider PR.

## What is reusable as-is

| Part | Module | Notes |
|---|---|---|
| Seat ranking | `hall.py`, `ranking.py` | any seat map that gives seats a grid position and an aisle-separated block; exact top-k with your weights |
| Showtime policy | `showtime.py` | earliest / latest / preferred start, date and lateness penalties |
| Supervisor + markers | `supervisor.py`, `common.py` | arm/disarm, restarts by exit code, `booker.paying` / `booker.done` / `booker.stopped`, one instance, health checks |
| Alerts | `alerts.py` | Pushover / ntfy |
| GUI | `gui/` | Setup / Login / Ranking / Dashboard / Rescue pages (the Setup pickers call Megabox endpoints today) |
| Rescue protocol | `booker.Booker.rescue` | `state/rescue_status.json` + one-line command file; your booker should write the same files so `megabooker rescue` and the GUI work unchanged |
| Keypad reader | `keypad.py` | only for TouchEn/KICC-style randomized number keypads; add templates with `keypad.add_reference()` |
| Secret scan, tests harness | `scripts/secret_scan.py`, `tests/conftest.py` | offline guard, fixtures |

## What a new provider must implement

1. A `Provider` subclass with every abstract method (the contract test in
   `tests/test_providers.py` fails otherwise) and a registry entry.
2. A seat-map converter to `Hall` (seat list with `rowNm`, `seatNo`, `horzCoorVal`,
   `vertCoorVal`, `seatChoiGrpNm`, `seatClassCd`; see `hall.py`), and which seat classes are
   single, normal seats.
3. The site's click rule (or `sorted(target)` if a click selects exactly one seat).
4. A booker that follows the shared protocol: exit codes ([REFERENCE](REFERENCE.md#exit-codes)),
   `booker.paying` written and fsync'd **before** the pay click, payment-page verification that
   refuses to pay when the price cannot be confirmed, rescue mode with the same status/command
   files, a network-level block of the payment request unless payment is enabled, and
   `dry-run` blocking every state-changing request.

## What a new provider must prove

Attach these to the PR (redacted; see the contribute skill):

1. **Offline fixtures and tests**: saved anonymous schedule and seat-map responses in
   `tests/data/`, tests for parsing, `Hall` conversion, ranking on that hall and the click rule.
   The suite must stay offline.
2. **A dry run** on the live site: the selected session and seats, with nothing held.
3. **Hold and release** on a quiet session: the hold confirmation, the payment-page check result
   and the release response.
4. **One refunded purchase** (only with the account owner's explicit yes): paid, then cancelled
   at once; the refund confirmation.

## Plausible targets

- **Korean cinemas**: CGV, Lotte Cinema (롯데시네마), CineQ (씨네Q), and smaller chains. Similar
  shapes: branch -> date -> movie -> showtime -> seat map -> hold -> pay.
- **Non-cinema seat reservations**: concerts, theatre, sports. **Stricter laws apply.** In Korea
  the Performance Act (공연법) and the National Sports Promotion Act (국민체육진흥법) were amended
  (in force from 2024) to punish buying tickets with macro programs for resale, and sites in
  these markets use aggressive anti-bot measures. Check the current law where you live. A
  provider for these markets is only acceptable for personal, single-booking use, with no
  queue jumping and no circumvention, and may still be declined.
- Restaurant or other reservation systems with seat or table maps can reuse the ranking idea,
  but most need only `sorted(target)` as their click rule.

Only personal, single-booking use is supported, for any provider.
