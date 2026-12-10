# Testing megabooker on a new PC

A step-by-step acceptance test for a fresh machine (Windows, macOS or Linux). It is written so
that an AI coding agent or a person can follow it exactly. Each step lists what to run, what you
should see, and what to do if it fails.

> **Rules for whoever runs this (agent or human)**
> 1. **Never pay without the owner's explicit "yes" for that specific step.** Only step 8 can
>    spend money, it is optional, and it is refunded at once.
> 2. **Kakao login and PIN entry need the owner.** Ask them to tap the login link and to type
>    secrets themselves. Never print, log or commit the PIN, `state/auth.json` or alert keys.
> 3. **Never commit or push anything in `state/` or `config*.toml`.** `.gitignore` already covers
>    them; do not override it.
> 4. **Use a quiet show for live tests:** a regular hall, a few days ahead, nearly empty. Release
>    every hold you make. If a step fails, stop, collect the logs listed and report. Don't improvise
>    fixes against the live site.
> 5. Keep live traffic small: the steps below make a few dozen requests in total.

Background: [REFERENCE.md](REFERENCE.md) (every command, config key, exit code); agents also
read [AGENTS.md](../AGENTS.md) and can use the `megabooker-setup` / `megabooker-rescue` skills.

Commands are written as `megabooker …`. Use the venv's copy:

| OS | Command prefix |
|---|---|
| Windows (PowerShell) | `.venv\Scripts\megabooker` |
| macOS / Linux | `.venv/bin/megabooker` |

---

## 0. Prerequisites

- Python **3.11 or newer** (`python --version`; on Windows the installer from python.org, with
  "Add to PATH" ticked). Git.
- About 600 MB free disk space (Chromium).
- The owner's phone with **KakaoTalk** (for login) and, for alarms, the **Pushover** app
  (free 30-day trial) or **ntfy** app.

## 1. Install

```bash
git clone https://github.com/mahi97/megabox-booker.git
cd megabox-booker
python install.py
```

**Expected:** it ends with an "installed" message, `.venv/` exists, and Chromium is downloaded.

**If it fails:** on Linux, missing system libraries for Chromium can be installed with
`.venv/bin/python -m playwright install-deps chromium` (needs sudo). On Windows, run PowerShell
normally (not as admin) and make sure `python` is 3.11+.

## 2. Offline test suite (no network, no account)

```bash
.venv/bin/python -m pytest -q          # Windows: .venv\Scripts\python -m pytest -q
```

**Expected:** `140 passed` (or more). **Any failure: stop and report the full output.**
On Windows, pay special attention to `test_supervisor.py` and `test_review_fixes.py`, which cover
locks, signals and UTF-8 logging.

## 3. Korean text on this console (Windows especially)

```bash
megabooker --help
megabooker --config examples/daejeon-dolby.toml rank --out ranking-test.html
```

(`--config` and `--state` are global options and go **before** the command. Without them,
`./config.toml` and `./state/` are used.)

**Expected:** no `UnicodeEncodeError`. The rank command prints a ranked list. Korean hall and movie
names show correctly (or as `?` on very old consoles, but it must not crash), and
`ranking-test.html` opens in a browser showing a seat map.

## 4. Configure (no login needed yet)

Either the web UI:

```bash
megabooker gui
```

A browser tab opens at `http://127.0.0.1:…`. On the **Setup** page:
1. Theater: type part of the name (e.g. `대전`), pick the exact theater.
2. Movie: search the list (now showing + coming soon) and pick one, which pins `movie_no`.
3. Date: for testing, pick a date **3–5 days ahead** that is marked as having showtimes.
4. Hall: pick **comfort** (a regular hall) for testing.
5. Tickets: 1 adult. Payment: **stop**. Alerts: pushover or ntfy (step 6).
6. Save. **Expected:** "saved" stays visible, and `config.toml` appears in the repo folder.

Or the terminal wizard: `megabooker setup` (same choices, numbered).

Then:

```bash
megabooker doctor
```

**Expected:** every line `ok`, except login (not done yet) and alerts if not set up.
It also lists which halls match your hall filter on your dates. Check that list is what you meant.

## 5. Dry run (no login, nothing held)

Find a quiet show: in the GUI **Ranking** page, or pick any time from `doctor`'s output. Then:

```bash
megabooker dry-run
```

**Expected:** it opens the booking page headlessly, picks a showtime by your rules, clicks seats,
and prints `SELECTED … clicks=…` and a JSON line with `"dry_run": true`. **Nothing is held**:
holds are blocked at the network level in dry-run mode.

## 6. Alarm test

Put the alert keys in via GUI **Setup → Secrets** (Pushover: user key + API token; or set an ntfy
topic in the config), then:

```bash
megabooker alert-test            # emergency: rings until acknowledged
megabooker alert-test --normal   # ordinary notification
```

**Expected:** the owner's phone rings, even on silent for Pushover emergency with Critical
Alerts enabled on iPhone. Ask the owner to confirm.

## 7. Login (owner needed)

```bash
megabooker login
```

It saves a QR image and prints a **link**: `state/login_qr.png` and `state/login_qr.txt`. The GUI
**Login** page shows both.
- **Owner with a second screen:** scan the QR with KakaoTalk.
- **Phone-only owner:** paste the link into KakaoTalk's **나와의 채팅** (chat with yourself), tap
  it *inside KakaoTalk*, and approve. A normal browser won't work.
- The link expires after about 5 minutes; just run `login` again.
- If Megabox says no Megabox account is linked to this Kakao account: in the Megabox app,
  나의 메가박스 → 개인정보수정 → 간편로그인 계정연동 → link Kakao, then retry.

**Expected:** `LOGIN OK - storage state saved`. Then `megabooker doctor` shows `session loginYn=Y`.

## 8. Live hold tests (owner present; holds are released, nothing paid)

Use a **quiet show** (regular hall, few days ahead, mostly empty). Get its exact id from the GUI
Ranking page, or from `doctor`. Then:

```bash
megabooker run --play-schdl-no <id> --test-release
```

**Expected:** `SELECTED …`, a hold confirmed (`preCompleteSeat … transNo`), then
`payment page check: ok: total …, tickets [...]`, and a JSON line with `"payment_check_ok": true`
and a release reply `200 … statCd":"0"`. The seat is free again a few seconds later.

Repeat with these ticket settings in `config.toml` (one at a time):

| Test | `[tickets]` | What it proves |
|---|---|---|
| 8a | `adult = 1` | basic hold, price check |
| 8b | `adult = 1` + `youth = 1` | mixed ticket types and prices |
| 8c | `adult = 3` | odd count: pair click + single-seat rule |
| 8d | `adult = 8`, hall filter for a big hall | full 8-seat hold |

## 9. Rescue mode (owner present; released, nothing paid)

With `payment.mode = "stop"` and alerts on:

```bash
megabooker run --play-schdl-no <id>          # leave it running
```

It holds the seats, the phone rings "NEEDS YOU", and it waits. In a **second terminal**:

```bash
megabooker rescue status      # shows reason, seats, time left
megabooker rescue extend      # Megabox should reply "예매 가능시간이 5분 연장되었습니다"
megabooker rescue release     # frees the seats; the first terminal ends with "released"
```

The GUI **Rescue** tab offers the same buttons and should show the hold while it is active.

## 10. Supervisor and Ctrl-C (Windows especially; no money involved)

**10a. Ctrl-C while waiting.** Set `[show] dates` to a day **~40 days ahead** (no showtimes yet),
then:

```bash
megabooker arm
```

Wait about 30 s (status: polling), then press **Ctrl-C**. **Expected:** it says it stopped the
booker. `megabooker status` shows nothing running, and no stray `python`/`chrome` processes remain
(Task Manager / `ps`).

**10b. Ctrl-C during rescue must NOT kill the hold.** Put the date back to the quiet show's date,
keep `payment.mode = "stop"`, run `megabooker arm`, and wait for "NEEDS YOU". Press **Ctrl-C**.
**Expected:** it refuses to kill the booker and explains how to finish. Then run
`megabooker rescue release` and confirm it exits.

**10c. No double booking.** Look in `state/`: after 10b there is a `booker.done` (or `.paying`)
marker. Run `megabooker arm` again. **Expected:** it refuses to start and names the marker. Delete
the marker only when you intentionally start a new booking.

## 11. Optional: one real purchase and refund (needs the owner's explicit yes)

Only if the owner wants to prove payment on this PC. Needs a JoongAng PAY card registered in the
Megabox account, and the 6-digit JoongAng PAY PIN, which the owner types in GUI **Setup → Secrets**
themselves.

1. `config.toml`: 1 adult, quiet show, `payment.mode = "joongangpay"`, `auto_pin = true`.
2. `megabooker run --play-schdl-no <id>`. **Expected:** `payment page check: ok`, the keypad is read
   (`keypad layout read: … 1.0 …`), `PIN typed`, `auto-pay: paid`, and the phone rings "PAID".
3. Cancel at once (free until 20 min before the show):
   `megabooker cancel <seat> <yyyy.mm.dd> --yes`, e.g. `cancel H6 2026.12.10 --yes`.
   **Expected:** `refund check: {'cancelAt': 'Y' …}` and `confirm: confirmed`. Verify in the Megabox
   app under 예매내역 → 예매취소내역.
4. Delete `state/booker.paying` / `state/booker.done` from this test before any real use.

## 12. Clean up after testing

- Release any hold still shown in `megabooker rescue status`.
- Remove test markers: `state/booker.done`, `state/booker.paying`, `state/booker.stopped`.
- Keep `state/auth.json` only if the owner will use the tool soon. Otherwise delete it and the PIN
  (`state/japay_pin`).
- `git status` must show **no** files from `state/` or your `config.toml`.

---

## Report template

Copy this, fill it in, and send it back with any failing step's logs (`state/*.log`; remove
anything personal first).

```
OS / version:                Python:            Locale/console:
1 install ................ ok / fail (details)
2 pytest ................. N passed / failures:
3 Korean output .......... ok / fail
4 config + doctor ........ ok / fail (halls listed:)
5 dry-run ................ ok / fail (selected:)
6 alarm .................. rang / didn't
7 login .................. ok / fail (method: QR / link)
8a-8d holds .............. a: b: c: d:   (payment_check_ok values)
9 rescue status/extend/release ...
10a Ctrl-C idle .......... stopped cleanly? stray processes?
10b Ctrl-C in rescue ..... refused + released?
10c double-booking guard . refused?
11 real buy + refund ..... skipped / paid + refunded
Notes / anything surprising:
```
