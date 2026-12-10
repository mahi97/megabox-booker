---
name: megabooker-rescue
description: Release-day help and troubleshooting for megabooker (Megabox auto-booker). Use when a megabooker alarm fired ("Megabox NEEDS YOU", "PAYMENT MAY HAVE HAPPENED", "NOT LOGGED IN", "FAILED rc=", "session lost"), when seats are held and waiting, to read `megabooker status` / rescue status, extend / pay / release a hold, re-enter a PIN, read logs, fix errors and exit codes, log in again, or cancel a booking. Trigger phrases include "megabooker rescue", "my phone says NEEDS YOU", "booker failed", "release the hold", "cancel my megabox booking", "메가박스 예매 실패", "좌석 선점 해제", "예매 취소", "결제 PIN 다시", "megabooker 오류".
---

# megabooker rescue and troubleshooting

Calm, short, factual. **The user decides every money action.** You read state, explain options
and run the command the user chose. Full reference: `docs/REFERENCE.md` (Running it, Safety
design, [Exit codes](../../docs/REFERENCE.md#exit-codes), Limitations).

## Safety rules (non-negotiable)

1. **Never run `rescue pay`, `pay force`, `retry-pin` or arm with joongangpay without the user's
   explicit yes for that action** (state seats, time and price first).
2. **PINs are typed by the user**, never through you: `megabooker rescue pin` (hidden getpass
   prompt in the user's own terminal) or the GUI Rescue tab's write-only PIN box. Never ask for
   the PIN in chat; never use `rescue pin 123456` with real digits on the command line.
   Wrong PINs count toward the card's lockout: one attempt, then ask the user.
3. Don't print or upload `state/` contents beyond the status JSON and log lines needed here;
   `transNo`, cookies and screenshots stay local.
4. If a payment may have happened, **do nothing that could pay again**: check 예매내역 first.
5. Never delete `booker.done` / `booker.paying` / `booker.stopped` unless the user explicitly
   wants a *new* booking and you confirmed no payment is in flight.

## 1. Read the state

```
megabooker status            # Windows: .venv\Scripts\megabooker status
megabooker rescue status     # only while a hold waits
```
`status` JSON: `running` (supervisor alive), `booker_running` (pid), `supervisor.state`
(`armed`, `done: ...`, `stopped: ...`, `disarmed`), `markers` (`booker.done`, `booker.paying`,
`booker.stopped`), `health`, `last_poll`, `logged_out`, `rescue`.
`rescue` (= `state/rescue_status.json`): `state`, `reason`, `seats`, `show_time`,
`seconds_left_estimate`, `accepts` (allowed commands), `last_result`, `finished`.
A hold lasts ~10 min on the site plus one automatic 5-minute extension; the booker keeps the
rescue open at most 20 minutes.

## 2. What each alarm means

| Alarm title | Meaning | What to do |
|---|---|---|
| Megabox ON SALE | `watch` saw the showtimes go on sale | nothing if armed |
| **Megabox NEEDS YOU** | seats are **held**, not paid (stop mode, beyond top N, payment-page mismatch, unverifiable price, PIN problem, unknown result) | read `reason`; user picks pay / extend / release |
| Megabox PAID | paid; ticket in 예매내역 | done; offer cancel info |
| Megabox hold RELEASED / hold EXPIRED / rescue: quit | rescue ended without payment | `booker.done` written; no retry |
| **Megabox: PAYMENT MAY HAVE HAPPENED** | booker died after the pay click | check 예매내역 on the site/app **before anything else**; never re-arm blindly |
| Megabox booker: NOT LOGGED IN / Megabox session lost | session expired | re-login (§5); supervisor retries every 60 s |
| Megabox booker FAILED rc=N (retrying) | booker crashed / failed, supervisor retries | read `state/booker.log` tail |
| Megabox booker STOPPED | retry budget used up | fix the cause; delete `booker.stopped` only to re-arm |
| Megabox: sold out / nothing bookable | nothing bookable for a long time | `booker.stopped` written |
| Megabox booker: config problem | exit 11 (ambiguous theater/movie, past dates) | fix config (GUI Setup), `doctor`, re-arm |
| Megabox: no eligible showtime / dates in the past | on sale but nothing inside the showtime window | widen Showtime rules or dates |
| Megabox schedule unreachable | network / site trouble | check the connection; it keeps trying |
| Megabox booker: check needed | health check found problems | read the message (disk, login, alerts) |
| Megabox: booker left running | Ctrl-C/disarm during a hold or payment | finish with `rescue ...` |
| Megabox: payment unblocked | the user's `pay` lifted the stop-mode block | expected after `pay` |

## 3. Rescue commands (one at a time; the user chooses)

```
megabooker rescue status
megabooker rescue extend       # ask the site for 5 more minutes
megabooker rescue pay          # verify amount/tickets/seats, then click pay (types no PIN)
megabooker rescue pin          # user types the 6-digit JoongAng Pay PIN, hidden prompt
megabooker rescue retry-pin    # types the saved PIN (state/japay_pin) once - user's yes needed
megabooker rescue pay force    # skips the page check - only if the user insists; disabled in --lan GUI
megabooker rescue release      # free the seats, nothing paid
megabooker rescue quit         # stop the booker (hold lapses)
```
GUI: the red **Rescue!** tab has the same buttons, a screenshot of the held page and a
write-only PIN box. Typical paths: *stop mode* → `pay` → popup → `pin`. *Mismatch* → show the
user the `reason`, they decide `pay` (after checking) or `release`.

## 4. Logs

All in `state/` (UTF-8): `booker.log`, `supervisor.log`, `keepalive.log`; screenshots
`held_*.png`, `rescue_*.png`, `pay_*`, `captcha_suspect.png`. Read the **tail** only (GUI
Dashboard shows it too). Before sharing logs with anyone: remove seat/transNo/personal lines,
never attach the `state/` folder or screenshots with personal data.

## 5. Common problems

- **Exit codes** (`booker exited rc=N`): 0 ok, 1 crash, 2 no showtime yet, 3 not logged in,
  4 no candidate worked, 5 seat map never loaded, 6 reCAPTCHA suspected (needs a human; it
  stops), 7 nothing bookable, 8 hold expired, 9 rescue quit, 10 refused (marker or another
  booker running), 11 config problem. Details: `docs/REFERENCE.md#exit-codes`.
- **Session expired**: `megabooker login --force` (user approves in KakaoTalk; 나와의 채팅 link
  trick works), then `megabooker doctor` shows `session loginYn=Y`. The armed supervisor picks it
  up within 60 s.
- **"refuses to start: booker.done exists"**: by design (one booking). Only for a deliberate new
  booking: confirm nothing is paying, then delete that marker.
- **Ambiguous theater/movie (rc 11)**: pick it in the GUI (pins `brch_no` / `movie_no`).
- **Keypad not recognised / PIN problem**: never retry automatically; user types via `rescue pin`
  or pays on the site.
- **Site changed** (selectors, seat map): collect the log tail and open an issue (bug template).

## 6. Cancel after booking

Free until 20 minutes before the show. In the Megabox app/site: 나의 메가박스 > 예매내역, or
`megabooker cancel <seat> <yyyy.mm.dd>` (e.g. `cancel F19 2026.12.20`): it shows the matching
booking and asks the user to type `yes` (`--yes` skips that; only with the user's explicit ok).
Expected: `refund check: {'cancelAt': 'Y' ...}` then `confirm: confirmed`.
A manual hold release by number: `megabooker release <transNo>`.
