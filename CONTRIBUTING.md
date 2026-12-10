# Contributing to megabooker

Thanks for helping. megabooker is a **personal-use** tool: it books one Megabox booking for one
person and their group. Contributions keep it that way. AI agents: the same policy is in the
[`megabooker-contribute` skill](skills/megabooker-contribute/SKILL.md); also read [AGENTS.md](AGENTS.md).

## How to contribute

1. **Fork and branch**: `gh repo fork mahi97/megabox-booker --clone`, then
   `git checkout -b fix/short-description`.
2. **Install** for development: `python install.py --no-browser` (Chromium is only needed for
   live runs).
3. **Make the change**, small and focused. Add or update tests in `tests/` (fixtures in
   `tests/data/`, never live requests).
4. **Run the offline tests**: `.venv/bin/python -m pytest -q` (Windows:
   `.venv\Scripts\python -m pytest -q`). They need no network, no Chromium and no account;
   non-loopback connections fail on purpose.
5. **Run the privacy / secret scan**: `python scripts/secret_scan.py --untracked`. It must report
   0 findings. It catches `state/` files, `auth.json`, PINs, Pushover/ntfy keys, tokens, emails,
   absolute home paths, logs and images outside `docs/images/`.
6. **Update the docs**: [docs/REFERENCE.md](docs/REFERENCE.md) for behaviour and options,
   [docs/GUIDE.md](docs/GUIDE.md) if beginners see the change, `config.example.toml` for new keys,
   [AGENTS.md](AGENTS.md) / `skills/` for agent-facing changes. Check links with
   `python scripts/check_links.py`.
7. **Open a pull request** with the template (`gh pr create --fill`) and complete its checklist.

## Good contributions

- General bug fixes, clearer error messages, more tests.
- **Megabox site changes** (selectors, JS hooks, API fields), with the log lines that show the break.
- **New hall types or seat classes**, with an anonymous seat-map fixture.
- **New providers** for other cinemas or reservation sites through the provider interface:
  see [docs/EXTENDING.md](docs/EXTENDING.md).
- Translations (Korean docs and UI), documentation, accessibility of the web UI.
- OS support: Windows, macOS and Linux quirks, autostart.

## What gets rejected

- Multi-account support, booking loops, more than one booking per run.
- CAPTCHA or anti-bot circumvention; queue jumping (bypassing NetFunnel or similar waiting rooms).
- Resale or scalping features, booking for others commercially.
- Removing or raising the one-booking or max-tickets (8) limits.
- Secrets, sessions, logs, personal configs or personal screenshots in the repo.
- Changes to the money path (hold, payment, PIN keypad, rescue, supervisor markers) without
  live-test evidence.

## Live-test evidence (money-path changes)

Test on a **quiet show** (regular hall, a few days ahead, nearly empty), with the account owner
present, and release every hold:

1. `megabooker dry-run`: the `SELECTED …` line and the `"dry_run": true` JSON line.
2. `megabooker run --play-schdl-no <id> --test-release`: the hold line, `payment page check: ok …`
   and the release reply (`statCd":"0"`).
3. Payment changes only, with the owner's explicit yes: one real purchase, cancelled at once with
   `megabooker cancel <seat> <yyyy.mm.dd>`; the `refund check: {'cancelAt': 'Y' …}` line.

Redact before posting: transaction and booking numbers (keep the last 3 digits), names, phone and
card digits, cookies, absolute paths. Never attach the `state/` folder or unredacted screenshots.
[docs/TESTING.md](docs/TESTING.md) has the full step list.

## Security

Report vulnerabilities privately: see [SECURITY.md](SECURITY.md).
