---
name: megabooker-setup
description: Guided setup of megabooker (personal Megabox auto-booker) for a non-technical user, from clone and install on Windows/macOS/Linux through config, Kakao login, alarm test, doctor, dry run and arming. Use when the user wants to book Megabox tickets automatically, install or configure megabooker, "set up megabooker", "book Megabox tickets automatically", "auto-book a Dolby/IMAX showing", or says "메가박스 예매 자동", "메가박스 자동 예매", "메가박스 티켓팅 도와줘", "megabooker 설치", "예매 매크로 설정".
---

# megabooker setup (guided, for a non-technical user)

You are helping a person who may never have used a terminal. Go one step at a time, say what
each step does in one plain sentence, show the exact command for **their** OS, and wait for the
result before moving on. Prefer the web UI (`megabooker gui`) over editing files.

Background reading (only if needed): `docs/GUIDE.md` (the user-facing picture guide; you can
show its screenshots), `docs/TESTING.md` (acceptance test), `docs/REFERENCE.md` (every option).

## Safety rules (non-negotiable)

1. **Never arm with `payment.mode = "joongangpay"` without the user's explicit "yes" to paying
   automatically.** Explain: it will spend money without asking. Default to `stop` (hold and ask).
2. **The human approves the Kakao login and types every PIN.** Never ask the user to paste a PIN,
   password, Pushover key or login link into the chat. PINs go into the GUI's write-only Secrets
   box or `megabooker rescue pin` (hidden prompt) on the user's own keyboard.
3. **Do not read, print, upload or commit `state/` or `config.toml`** beyond what a step needs
   (e.g. `megabooker doctor` output is fine; `cat state/auth.json` is not).
4. **Live tests only on quiet shows**, and always release holds (`--test-release` does this).
5. **One booking, one account, max 8 tickets.** Do not offer workarounds (multi-account, loops,
   resale). Mention once that Megabox's terms forbid automated booking and use is at the
   user's own risk (see `docs/REFERENCE.md#disclaimer`).

## Commands per OS

| OS | prefix | Python |
|---|---|---|
| Windows (PowerShell) | `.venv\Scripts\megabooker` | `python` (python.org installer, tick "Add python.exe to PATH") |
| macOS | `.venv/bin/megabooker` | `python3` (python.org, 3.11+) |
| Linux | `.venv/bin/megabooker` | `python3` (3.11+) |

Below, `megabooker` means that prefix. Always run from inside the `megabox-booker` folder.
`--config FILE` / `--state DIR` are global options and go **before** the command.

## Flow

### 1. Install
```
git clone https://github.com/mahi97/megabox-booker.git
cd megabox-booker
python install.py        # macOS/Linux: python3 install.py
```
Done when it prints `done. Next:`. It downloads ~600 MB (Chromium). Linux missing libraries:
`.venv/bin/python -m playwright install-deps chromium` (needs sudo; ask first).
Optional sanity check: `.venv/bin/python -m pytest -q` (offline, all pass).

### 2. Prerequisites to confirm with the user
- Megabox account linked to Kakao: 나의 메가박스 > 개인정보 수정 > 간편로그인 연동.
- KakaoTalk on their phone; a phone alarm app: **Pushover** (rings on silent, 30-day trial) or
  **ntfy** (free).
- Optional JoongAng PAY card registered in Megabox (only for automatic payment).

### 3. Configure: `megabooker gui` (preferred) or `megabooker setup`
The GUI opens `http://127.0.0.1:8765`. Walk the user through the **Setup** page and explain each
choice in plain words:
- **Theater**: search and pick the exact one (an ambiguous name is refused later).
- **Movie**: pick from the list (now showing + coming soon). This "pins" `movie_no`; works before
  showtimes exist.
- **Dates**: one or more; ● marks days that already have showtimes.
- **Hall**: `dolby`, `imax`, `4dx`, `comfort`, `any`, or a hall name from the list. Required.
- **Tickets**: adult/youth/senior, total 1..8.
- **Showtime rules**: earliest/latest start (after midnight is `25:00`), preferred start.
  Without them, any time is allowed (a dry run may pick a 1 AM show).
- **Payment**: `stop` (hold, then the user pays via rescue) vs `joongangpay` (pays automatically
  for seats in their top list). **Recommend `stop` for the first run.**
- **Alerts**: pushover / ntfy / none. Keys go into **Secrets** (write-only), typed by the user.
- Press **Validate and save** → "saved".
The terminal wizard `megabooker setup` asks the same questions as a numbered list.

### 4. Kakao login (the user approves)
`megabooker login`, or GUI **Login** → "Start Kakao QR login". It writes `state/login_qr.png`
and `state/login_qr.txt`. Tell the user:
- second screen: KakaoTalk > 더보기 > QR 스캔, scan the QR on the computer;
- **phone only (나와의 채팅 trick)**: copy the link (GUI "copy"), send it to themselves in
  KakaoTalk's **나와의 채팅** chat, and **tap it inside KakaoTalk** (not another browser), then
  approve. The QR expires after ~5 minutes and refreshes by itself.
Success: `LOGIN OK - storage state saved` / GUI "saved session: yes". You may show the user the
QR image path, but do not paste the link into chat logs you keep.

### 5. Alarm test
`megabooker alert-test` (emergency; rings until acknowledged) and `megabooker alert-test --normal`.
Ask the user to confirm their phone rang.

### 6. Doctor
`megabooker doctor`. Every line `ok`; `WARN` = hint, `FAIL` = must fix. Read back to the user
which halls match their filter on each date and confirm that is what they meant.

### 7. Dry run (practice; nothing held, no login used)
`megabooker dry-run`. Find the `SELECTED [...] H10-H11 ... value=...` line and the JSON line with
`"dry_run": true`. Explain in plain words: which date/time, which seats, why (best value under
their showtime rules). If the time is odd, adjust Showtime rules and repeat.
Optional preview: `megabooker rank` writes `ranking.html` (or GUI **Ranking** → Show).

### 8. Arm (only after the user confirms the payment mode)
Ask: "Payment mode is `<mode>`. With `stop` it holds seats and calls you; with `joongangpay` it
pays by itself. Arm now?" Only on a clear yes: GUI **Dashboard → Arm**, or `megabooker arm`
(keep the terminal open). Autostart options: `docs/REFERENCE.md#autostart-optional`.

### 9. Verify it is running
- `megabooker status` → `"running": true`, `supervisor.state` `armed`, a recent `last_poll`,
  `health` without problems, no unexpected `markers`.
- GUI **Dashboard** shows the same plus the log tail.
- Tell the user: keep the computer on, sleep off, online; `megabooker disarm` (or Disarm) stops it.
- If they need help on release day, use the **megabooker-rescue** skill.

## Checklist
- [ ] Installed; `done. Next:` printed (and optionally pytest green)
- [ ] Megabox linked to Kakao; alarm app installed
- [ ] Config saved via GUI/wizard; hall filter and dates confirmed with the user
- [ ] Payment mode chosen by the user (`stop` recommended first)
- [ ] Login OK (user approved in KakaoTalk)
- [ ] `alert-test` rang on the phone
- [ ] `doctor` has no FAIL
- [ ] `dry-run` SELECTED line explained to the user
- [ ] User said yes → armed; `status` shows running
- [ ] Nothing from `state/` or `config.toml` was printed, uploaded or committed
