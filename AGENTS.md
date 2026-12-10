# AGENTS.md: instructions for coding agents (Codex, Claude Code, Cursor, …)

**megabooker** is a personal-use auto-booker for Megabox (메가박스, Korea), Python 3.11+. It polls
the public schedule, ranks seat arrangements for any hall, selects and holds seats in headless
Chromium (Playwright), checks the payment page and either pays with JoongAng Pay (PIN keypad) or
keeps the hold in *rescue mode* and alerts the user's phone. One booking, one account, max 8
tickets, by design. Overview: [README.md](README.md); every detail: [docs/REFERENCE.md](docs/REFERENCE.md).

## Two kinds of tasks

| Task | Use |
|---|---|
| **A. Help a user book tickets** (install, configure, log in, arm, release day) | skill `megabooker-setup` ([skills/megabooker-setup/SKILL.md](skills/megabooker-setup/SKILL.md)), then `megabooker-rescue` ([SKILL.md](skills/megabooker-rescue/SKILL.md)) for alarms, holds, errors, cancelling. User-facing docs: [docs/GUIDE.md](docs/GUIDE.md), acceptance test: [docs/TESTING.md](docs/TESTING.md) |
| **B. Change or extend the code** | skill `megabooker-contribute` ([SKILL.md](skills/megabooker-contribute/SKILL.md)), [CONTRIBUTING.md](CONTRIBUTING.md); a new cinema/site: [docs/EXTENDING.md](docs/EXTENDING.md) |

## HARD SAFETY RULES

1. **Never pay, `rescue pay`, `retry-pin`, or arm with `payment.mode = "joongangpay"` without the
   user's explicit yes for that specific action.** Default to `stop` (hold and ask).
2. **The human approves the Kakao login and types every PIN** (GUI write-only box or
   `megabooker rescue pin`, a hidden getpass prompt). Never ask the user to paste a PIN,
   password, alert key or login link into the chat; never put a PIN on a command line.
3. **Never read, print, upload or commit `state/` or `config.toml`** beyond what a step strictly
   needs (`doctor`/`status` output is fine; `cat state/auth.json` is not). `.gitignore` covers
   them; never force-add. Run `python scripts/secret_scan.py --untracked` before committing.
4. **Live tests only on quiet shows** (regular hall, days ahead, nearly empty) with the owner
   present, and **always release holds** (`run --test-release`, or `rescue release`).
5. **Respect the one-booking / max-8 design**: no multi-account, loops, resale, CAPTCHA or queue
   circumvention. Do not delete `booker.done` / `booker.paying` markers unless the user wants a
   new booking and no payment is in flight.
6. Don't change the money path (`booker.py` hold/pay/rescue, `clickrule.py`, `keypad.py`,
   supervisor markers) without live-test evidence (see CONTRIBUTING.md).

## Commands per OS

| | Windows (PowerShell) | macOS / Linux |
|---|---|---|
| install | `python install.py` | `python3 install.py` |
| run | `.venv\Scripts\megabooker <cmd>` | `.venv/bin/megabooker <cmd>` |
| python | `.venv\Scripts\python` | `.venv/bin/python` |
| no Chromium (dev/CI) | `python install.py --no-browser` | same |

Main commands: `setup` / `gui` (config), `login`, `doctor`, `alert-test`, `rank`, `dry-run`,
`arm` / `disarm`, `status`, `rescue <status|extend|pay|pin|retry-pin|release|quit>`,
`cancel <seat> <yyyy.mm.dd>`. `--config FILE` and `--state DIR` go **before** the command.

## Tests and checks

```
.venv/bin/python -m pytest -q              # offline: no network, no Chromium, no account
python scripts/secret_scan.py --untracked  # privacy / secret scan
python scripts/check_links.py              # relative links in the docs resolve
claude plugin validate .                   # plugin + marketplace manifests (if claude CLI exists)
```
The test suite blocks non-loopback network access (`tests/conftest.py`; set
`MEGABOOKER_ALLOW_NETWORK=1` to disable). CI: `.github/workflows/ci.yml` (Linux/macOS/Windows).

## Repo layout

```
megabooker/            the package
  cli.py               argparse entry point (`megabooker ...`)
  config.py            TOML load/validate/save (`provider`, [theater] [movie] [hall] ...)
  net.py               anonymous Megabox API: theaters, movies, schedule, seat maps (hedged)
  hall.py ranking.py   seat map -> Hall, seat scores, exact top-k arrangements
  clickrule.py         Megabox pair/single click rules -> click plans
  showtime.py          eligible showtimes and penalties
  booker.py            poll -> plan -> select -> HOLD -> verify -> pay / RESCUE  (money path)
  keypad.py            JoongAng Pay keypad reader (OpenCV templates)
  supervisor.py        arm/disarm, restarts, markers, health checks
  login.py keepalive.py browser.py tools.py alerts.py preflight.py doctor.py watcher.py
  gui/                 local web UI (server.py + single index.html)
  providers/           provider interface (base.py) + Megabox adapter (megabox.py)
tests/                 offline pytest suite + fixtures in tests/data/
skills/                agent skills (SKILL.md); .agents/skills -> skills (Codex)
.claude-plugin/        Claude Code plugin.json + marketplace.json
scripts/               secret_scan.py, check_links.py, install_codex_skills.py
docs/                  GUIDE.md, guide.html, TESTING.md, REFERENCE.md, EXTENDING.md, images/
extras/                systemd / launchd / Windows Task Scheduler / tmux helpers
examples/              sample config, ranking page and outputs
```

## Skills for each agent

- **Claude Code**: `/plugin marketplace add mahi97/megabox-booker`, then
  `/plugin install megabooker@megabooker` (skills appear as `megabooker:megabooker-setup`, …).
  Working inside this repo, `claude --plugin-dir .` also loads them. See [CLAUDE.md](CLAUDE.md).
- **Codex**: inside this checkout nothing to do: `.agents/skills` is a symlink to `skills/`
  (verified with Codex CLI 0.125 via `codex debug prompt-input`). Elsewhere run
  `python scripts/install_codex_skills.py` (copies to `$CODEX_HOME/skills`, default
  `~/.codex/skills`, also verified). On Windows without git symlinks, use that script.
- **Others** (Cursor, …): read this file and the SKILL.md files directly; they are plain Markdown.

## Contribution policy (summary)

Welcome: bug fixes, Megabox site changes, new hall types, new providers (other cinemas or
reservation sites) via `megabooker/providers/`, translations, docs, accessibility, OS support.
Rejected: multi-account, CAPTCHA/anti-bot circumvention, queue jumping, resale/scalping,
removing the one-booking or max-tickets limits, secrets in the repo, money-path changes without
live-test evidence. Every PR: offline tests green, secret scan clean, docs updated, the PR
template filled in. Full policy: [CONTRIBUTING.md](CONTRIBUTING.md); security: [SECURITY.md](SECURITY.md).
