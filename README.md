<p align="center"><img src="docs/images/logo.svg" width="120" alt="megabooker logo"></p>
<h1 align="center">megabooker</h1>
<p align="center">Get the best seats for your group the moment Megabox tickets open. Personal use, one booking.</p>

<p align="center">
  <a href="https://github.com/mahi97/megabox-booker/actions/workflows/ci.yml"><img alt="tests" src="https://github.com/mahi97/megabox-booker/actions/workflows/ci.yml/badge.svg"></a>
  <img alt="Python 3.11+" src="https://img.shields.io/badge/python-3.11%2B-blue">
  <a href="LICENSE"><img alt="License: MIT" src="https://img.shields.io/badge/license-MIT-green"></a>
</p>

![How megabooker works, in 7 steps](docs/images/how-it-works.png)

## What it does

- **Waits** for a Megabox (메가박스, Korea) release: your theater, movie, hall type and dates.
- **Picks and holds** the best seats for up to 8 people in about 2 seconds, in any hall.
- **Pays** with JoongAng Pay, or keeps the hold and rings your phone so you decide.

## Start here

| I want to… | Go to |
|---|---|
| book tickets | the illustrated [guide](docs/GUIDE.md) (or open [docs/guide.html](docs/guide.html) in a browser) |
| use an AI agent (Claude Code / Codex) | `/plugin marketplace add mahi97/megabox-booker` then `/plugin install megabooker@megabooker`; agents read [AGENTS.md](AGENTS.md) |
| test it on a new PC | [docs/TESTING.md](docs/TESTING.md) |
| add a cinema or another booking site | [docs/EXTENDING.md](docs/EXTENDING.md) |
| contribute | [CONTRIBUTING.md](CONTRIBUTING.md) |
| read every detail | [docs/REFERENCE.md](docs/REFERENCE.md) |

<p align="center"><img src="docs/images/gui-02-pick-theater.gif" width="640" alt="Picking a cinema in the local web UI"></p>

## Quick start

```bash
git clone https://github.com/mahi97/megabox-booker.git && cd megabox-booker
python install.py                 # Python 3.11+; creates .venv and downloads Chromium
.venv/bin/megabooker gui          # Windows: .venv\Scripts\megabooker gui  (Setup, Login, Arm)
.venv/bin/megabooker doctor       # then: dry-run (practice), arm (wait and book)
```

## Safe by design

- **One booking per run**, one account, max 8 tickets. It never books twice by itself.
- **No surprise payments**: pays only in `joongangpay` mode and only for seats in your top list; otherwise it holds and asks.
- **Checks the payment page** (amount, ticket rows, seats) before paying, and tries a PIN once at most.
- **Secrets stay on your computer** in `state/` (never in the config, never shown again).
- **Gentle polling** (≥ 1 s, jittered); a CAPTCHA stops it and calls you.

Details: [Safety design](docs/REFERENCE.md#safety-design).

## Disclaimer

Megabox's terms of service prohibit automated booking. This is for personal, educational use only;
you are responsible for any consequence. Never use it to resell tickets.
Full text: [docs/REFERENCE.md](docs/REFERENCE.md#disclaimer). MIT licence, no warranty.
