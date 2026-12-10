## What and why

<!-- What does this change, and why? Link the issue (Fixes #123). -->

## Type

- [ ] Bug fix
- [ ] Megabox site change (selectors / API)
- [ ] New hall type / seat class
- [ ] New provider (see docs/EXTENDING.md)
- [ ] Docs / translation / accessibility / OS support
- [ ] Money path (hold, payment, PIN keypad, rescue, supervisor markers)

## Checklist

- [ ] `python -m pytest -q` passes offline (no network, no Chromium)
- [ ] New or changed behaviour has tests (fixtures in `tests/data/`, no live requests)
- [ ] `python scripts/secret_scan.py --untracked` reports 0 findings
- [ ] Docs updated (REFERENCE.md / GUIDE.md / config.example.toml / AGENTS.md / skills) or not needed
- [ ] No files from `state/`, no `config.toml`, no logs, no personal screenshots

## Live-test evidence (required for money-path changes and new providers)

<!-- Redacted log lines: dry run SELECTED line; hold + payment page check + release reply;
     for payment changes, one refunded purchase. Quiet show, holds released. Never attach state/. -->

## Policy

- [ ] This keeps megabooker personal-use: one booking per run, one account, max 8 tickets; no
      multi-account, CAPTCHA/anti-bot circumvention, queue jumping or resale features
      ([CONTRIBUTING.md](../CONTRIBUTING.md)).
