---
name: megabooker-contribute
description: How to change, extend or contribute to megabooker (the Megabox auto-booker repo) - fork, branch, offline tests, privacy/secret scan, docs, pull request; what gets accepted (fixes, Megabox site changes, new hall types, new providers for other cinemas or reservation sites, translations, docs, accessibility, OS support) and what gets rejected. Use when asked to fix a megabooker bug, add a feature, "add CGV / Lotte Cinema support", "add a provider", "open a PR to megabox-booker", "contribute to megabooker", or "메가박스 예매 코드 수정", "megabooker 기여", "다른 영화관 추가", "CGV 지원 추가".
---

# Contributing to megabooker

Read `AGENTS.md` first (layout, commands, safety rules), then `CONTRIBUTING.md` (the policy this
skill follows) and, for a new site, `docs/EXTENDING.md`.

## Workflow

1. **Fork and branch** (use `gh` if available):
   ```
   gh repo fork mahi97/megabox-booker --clone && cd megabox-booker
   git checkout -b fix/short-description
   python install.py --no-browser      # Chromium only needed for live runs
   ```
2. **Change** the smallest thing that solves the problem. Do not touch the money path
   (`booker.py` hold/pay/rescue, `clickrule.py`, `keypad.py`, supervisor markers) unless that is
   the task, and then see "Live-test evidence".
3. **Offline tests** (no network, no Chromium; non-loopback connections fail by design):
   ```
   .venv/bin/python -m pytest -q        # Windows: .venv\Scripts\python -m pytest -q
   ```
   Add tests next to the change (fixtures in `tests/data/`; fake schedules/seat maps, never live).
4. **Privacy / secret scan**, before every commit:
   ```
   python scripts/secret_scan.py --untracked
   ```
   It flags `state/` files, `auth.json`, `japay_pin`, Pushover/ntfy keys, tokens, emails,
   absolute home paths, logs and images outside `docs/images/`. Fix, don't silence (the
   `secret-scan: ignore` marker is only for obvious fakes in tests).
5. **Docs**: user-visible behaviour → `docs/REFERENCE.md` (and `docs/GUIDE.md` if a beginner
   sees it); new config keys → `config.example.toml` with a comment; agent-facing changes →
   `AGENTS.md` / skills.
6. **Pull request** with the template (`.github/pull_request_template.md`):
   ```
   gh pr create --fill --base main     # then complete every checklist item in the body
   ```

## What makes a good contribution

- General bug fixes, clearer errors, better tests.
- **Megabox site changes** (selectors, JS hooks, API fields) with a log excerpt showing the break.
- **New hall types / seat classes** with an anonymous seat-map fixture (`tests/data/`).
- **New providers** (other cinemas or reservation sites) through `megabooker/providers/`
  (see `docs/EXTENDING.md`): offline fixtures, a dry run, hold+release logs, one refunded purchase.
- Translations (Korean docs/UI), documentation, accessibility of the GUI, OS support
  (Windows/macOS/Linux quirks, autostart).

## What gets rejected

- Multi-account support, booking loops, multiple bookings per run.
- CAPTCHA / anti-bot circumvention, fingerprint evasion beyond what exists, queue jumping
  (skipping NetFunnel or similar waiting rooms).
- Resale / scalping features, booking for others commercially.
- Removing or raising the one-booking or max-8-tickets limits.
- Secrets, sessions, logs, personal configs or personal screenshots in the repo.
- Money-path changes (hold, pay, PIN, rescue, markers) **without live-test evidence**.

## Live-test evidence (money path only)

Run on a **quiet show** (regular hall, days ahead, nearly empty), with the account owner present:
1. `megabooker dry-run` → paste the `SELECTED ...` line and the `"dry_run": true` JSON.
2. `megabooker run --play-schdl-no <id> --test-release` → paste the hold line
   (`preCompleteSeat ... transNo`), `payment page check: ok ...` and the release reply
   (`statCd":"0"`).
3. For payment changes only, with the owner's explicit yes: one real purchase, then
   `megabooker cancel <seat> <date>` immediately; paste `refund check: {'cancelAt': 'Y' ...}`.

Redact before pasting: transNo / booking numbers (keep the last 3 digits), names, phone,
card digits, cookies, absolute paths. Never attach `state/` or unredacted screenshots.
Always release holds you create.
