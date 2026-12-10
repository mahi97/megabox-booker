# megabooker reference

A personal-use auto-booker for **Megabox** (메가박스, Korea). It waits for a release, picks the
best seats for your group in any hall, holds them and (optionally) pays with JoongAng Pay,
typing the PIN on the randomised keypad. If anything is unusual it keeps the hold alive and asks you.

The complete reference: how it works, every command, the config, ranking, safety design, exit
codes and known limitations. New users should start with the [illustrated guide](GUIDE.md)
([web version](guide.html)); the short overview is the [README](../README.md).

## Contents

- [What it does](#what-it-does)
- [Install (Linux, macOS, Windows)](#install-linux-macos-windows)
- [Login (including phone-only users)](#login-including-phone-only-users)
- [Choosing a movie before tickets open](#choosing-a-movie-before-tickets-open)
- [Config reference](#config-reference)
- [How ranking works](#how-ranking-works)
- [Running it](#running-it)
- [Web UI](#web-ui)
- [Autostart (optional)](#autostart-optional)
- [Safety design](#safety-design)
- [Exit codes](#exit-codes)
- [Limitations](#limitations)
- [Disclaimer](#disclaimer)

## What it does

1. **Watches** the schedule API (anonymous, jittered polling) for your theater / movie / hall / dates.
2. **Plans** across every eligible showtime: fetches all seat maps in parallel (hedged requests),
   ranks the arrangements for each, and applies your showtime rules.
3. **Selects** seats in a headless Chromium with your saved login, through the site's own
   NetFunnel waiting room, clicking exactly the way Megabox's pair-click logic requires.
4. **Holds** (선점) the seats, checks the payment page (amount, ticket rows, seats), and either pays
   (JoongAng Pay + PIN keypad) or enters **rescue mode** and alerts your phone.

Everything is driven by one config file, through the CLI or a small local web UI.

## Install (Linux, macOS, Windows)

Testing on a new machine? Follow [TESTING.md](TESTING.md): a step-by-step acceptance test written so an AI agent or a person can run it.

Python 3.11+ is required.

```bash
git clone <this repo> megabox-booker && cd megabox-booker
python install.py            # creates .venv, installs deps (playwright==1.49.1), downloads Chromium
```

Then use `.venv/bin/megabooker` (Windows: `.venv\Scripts\megabooker`). Below it is written as `megabooker`.

```bash
megabooker setup             # config wizard (or: megabooker gui -> Setup page)
megabooker login             # Kakao QR login -> state/auth.json
megabooker doctor            # checks install, config, login, alerts
megabooker rank              # ranking + ranking.html for your hall
megabooker dry-run           # full run up to the seat selection; no login used, hold blocked
megabooker arm               # supervisor: booker + keepalive + health checks, until done
```

Chromium runs headless by default; no display is needed. All console and log output is UTF-8
(child processes run with `PYTHONUTF8=1`), so Korean text never crashes a Windows console.

## Login (including phone-only users)

Your Megabox account must first be linked to Kakao (or Naver) on the Megabox site:
나의 메가박스 > 개인정보 수정 > 간편로그인 연동.

`megabooker login` (or the web UI's Login page) opens Megabox's "카카오톡으로 로그인" popup in the
headless browser and switches to **QR코드 로그인**. It writes:

- `state/login_qr.png` - the QR code; scan it with KakaoTalk > 더보기 > QR 스캔;
- `state/login_qr.txt` - the link inside the QR (the web UI shows it as a clickable link).

**Phone only?** Open the web UI on your phone (see `--lan` below) or copy the link, send it to
yourself in KakaoTalk (나와의 채팅) and open it **inside KakaoTalk**; confirm the login there. The
QR expires after about 5 minutes and is refreshed automatically.

Technical note: after Kakao, the popup has lost `window.opener`, so Megabox's
`SimpleLoginCallBack.do` page cannot finish the login by itself. megabooker captures that page and
hands its `paramMap` to `fn_LoginWithCallBack` on the main page. "로그인 상태 유지" is ticked.

Other methods: `--method naver-qr`, `--method naver-otp` (being retired by Naver), and
`--method password` (reads `~/.megabox_creds` = `{"id": "...", "pw": "..."}`, chmod 600, or prompts).

`megabooker keepalive` (started by `arm`) refreshes the session every 10 minutes and alerts you if
it is lost.

## Choosing a movie before tickets open

The usual case is arming **before** a film's showtimes are published. You don't have to guess
names or numbers:

- `megabooker setup` (terminal) and the web UI's Setup page list movies from the site's own
  movie pages: **now showing** (박스오피스, bookable) and **coming soon** (상영예정작, including
  pre-sales and titles without any showtimes yet), with release date and rating, and a search box.
- Picking a movie pins `movie.movie_no` to its base number from that list. Schedule rows carry a
  format-specific `movieNo` (e.g. `26078720` for a Dolby showing) plus the base number as
  `rpstMovieNo` (`26078700`); the booker matches `movie_no` against `rpstMovieNo` first (so one
  pin covers 2D, Dolby, Infinity Vision, dubbed/subtitled versions) and `movieNo` as a fallback
  (pin a format-specific number to book only that format).
- Dates: any day from today to +60 days; days that already have showtimes at your theater are
  marked. The configured date does not need to be on sale yet.
- Hall filter: the presets plus every hall name seen at your theater in the next few days (one
  click makes an exact-name filter); `regex:` stays available.
- Everything can still be typed by hand. A typed title keyword must be at least 2 characters and
  must match only one movie once showtimes appear, otherwise the booker stops and lists the
  candidates.

## Config reference

See [`config.example.toml`](../config.example.toml); every key is commented. Summary:

| section | keys | notes |
|---|---|---|
| (top level) | `provider` | booking site, default `"megabox"` (the only one today; see [EXTENDING.md](EXTENDING.md)) |
| `[theater]` | `name`, `brch_no` | name is fuzzy-matched against the live theater list (suggestions on a miss); `brch_no` wins |
| `[movie]` | `title`, `movie_no` | title keyword (>= 2 characters, Korean or English), may be a movie not on sale yet. If it matches more than one movie (different `rpstMovieNo`), the booker refuses to start (exit 11) and lists the candidates; set `movie_no`. The wizard and web UI pin `movie_no` when you pick a movie. |
| `[hall]` | `filter` | **required, no default**: `any`, `dolby` (`DOLBY\s*CINEMA` or kind `DBC`), `imax`, `4dx`, `comfort` or `regex:<pattern>` over hall name + kind code (e.g. `regex:RCL` for 르 리클라이너). `megabooker doctor` lists the matching halls per date. |
| `[show]` | `dates`, `earliest`, `latest`, `preferred_after`, `early_penalty`, `later_step`, `date_step`, `early_wait_s` | after-midnight shows are 24:00+ (e.g. `latest = "26:00"`) |
| `[tickets]` | `adult`, `youth`, `senior` | total 1..8 |
| `[seats]` | `group_penalty`, `spread_weight`, `gap_weight`, `allowed_group_sizes`, `max_singles`, `include_wheelchair`, `score_csv`, geometry keys | see "How ranking works" |
| `[booking]` | `auto_buy_top`, `top_k`, `poll_interval`, `poll_max`, `max_attempts`, `queue_timeout` | `auto_buy_top = 0` means always ask |
| `[payment]` | `mode` (`stop` / `joongangpay`), `auto_pin` | `auto_pin = false`: never type the saved PIN automatically; stop at the PIN popup and ask you (rescue) |
| `[alerts]` | `service` (`none` / `pushover` / `ntfy`), `ntfy_server`, `ntfy_topic` | |

Validation errors name the key and say what is expected. Secrets never go in the config:

| file (in `state/`) | content |
|---|---|
| `auth.json` | Playwright session (written by `login`) |
| `japay_pin` | JoongAng Pay PIN, exactly 6 digits (only if you want auto-pay or `retry-pin`) |
| `pushover.json` | `{"user": "...", "token": "..."}` |
| `ntfy.json` | optional `{"token": "..."}` for a protected ntfy server |

The web UI and the wizard can write these; they are never shown again. On POSIX they are
chmod 600 and `state/` is chmod 700. **On Windows chmod is a no-op**: rely on your user profile's
NTFS permissions (keep the repo inside your own user folder).

## How ranking works

**Seat scores (any hall).** The seat map API returns each seat's grid position
(`horzCoorVal`, `vertCoorVal`), its aisle-separated block (`seatChoiGrpNm`) and class. Each seat
gets a score from its distance to an ideal point (default: horizontal centre, 2/3 of the way back);
rows in front of that point count more than rows behind it, horizontal distance counts less than
rows, plus a small aisle bonus; normalised to 0..100. If you prefer your own ratings, put a CSV
(`row,seat,score`) in `seats.score_csv` - an example for the Daejeon Shinsegae Dolby Cinema is in
`megabooker/data/halls/0028_07_dolby_example.csv` (hand ratings).

Sanity check: on that Dolby hall the geometry scores correlate with the hand ratings at
Pearson r = 0.97, Spearman 0.96 (geometry puts I12..I15 first; the hand ratings put H13/H14 first, then row I). Note the default weights were
chosen with this hall in view; with untuned weights (x 1.0, front 1.6, exponent 1.3) r was 0.86.

**Arrangements.** One number per arrangement, higher is better:

```
value = mean seat score
        - group_penalty * (groups - 1)
        - spread_weight * max(0, spread - most compact possible spread)
        - gap_weight    * seats trapped inside a group's row span
```

An arrangement is any set of N seats made of consecutive free seats inside blocks, using the
allowed group sizes (default 2..N, plus at most one single seat for odd N; list `1` explicitly to
allow singles for any N), that Megabox actually lets you click. Impossible size settings are
rejected when the config is loaded. Seats are picked only from single-person classes that the
site treats as normal according to the seat map's own policy table (`connExcpVal = N`,
`choiExcpVal = N`, `seatPcntCnt = 1`): `GERN_CLS`, `RECLINE_CLS` (르 리클라이너), `TILTING_CLS`; all
seats of one booking share one choice group. Sofa, couple, balcony, kids, table and wheelchair
classes are never picked (wheelchair: see `include_wheelchair`, which needs a 우대 ticket). No row is forced. The search is a branch and bound whose upper bound is the raw
seat-score sum (all penalties are >= 0), so the returned top-k is exact ("certified"), not a
heuristic; tests compare it against brute force for every count 1..8.

**Megabox's click rules** (reproduced from the seat page JS; the pair rule was verified live with
122 clicks):

- While 2+ tickets are unselected, a click selects a *pair*: pairs are counted two by two from the
  left end of each run of free seats inside a block; sold/already-chosen seats split runs; the last
  seat of an odd run pairs backwards. So H10+H11 works in an empty Dolby hall, H11+H12 does not.
- With exactly 1 ticket left, only some seats are clickable (`fn_seatDeadCheck`): it depends on the
  seat's position in its run, the run length and the block's direction flag.

Each candidate carries its **click plan**; the booker verifies the selection after every click
(the first click after the map loads is sometimes ignored, so it retries once).

**Precompute and auto-buy.** At startup each matching hall is ranked for the empty hall: the top
`auto_buy_top` clickable arrangements form the *ranking page* (`megabooker rank`), plus a deeper
value-ordered cache that the live search walks in milliseconds. At release time, an arrangement
on the ranking page is paid automatically (if `payment.mode = joongangpay`); anything worse is held
and you are asked.

**Showtimes.** Eligible starts are `earliest <= start < latest`; the first show at/after
`preferred_after` has penalty 0, each later one `+later_step`, earlier eligible shows
`early_penalty`, each later date `+date_step`. The show with the highest best-value minus penalty wins.

## Running it

- `megabooker arm` - the supervisor (pure Python, all OSes). Before arming it resolves the theater
  strictly (an ambiguous name such as "대전" when "대전신세계…" also exists is refused: set `brch_no`),
  rejects dates in the past and ambiguous movie keywords, and prints the matching halls. Then: one
  instance (OS file lock), restarts the booker per its exit code, restarts keepalive, runs health
  checks every 15 min (alerts on new problems), writes `state/supervisor.json`. If a booker process
  is already running (it holds `state/booker.run.lock`) it says so with its pid instead of starting
  another one.
- **Stopping:** `megabooker disarm`, Ctrl-C, SIGTERM (or Ctrl-Break / closing the console on
  Windows). If no payment and no rescue is in progress, the booker is terminated (killed after 10 s
  if it does not exit). If a payment (`booker.paying`) or a rescue hold is in progress, the booker
  is **left running** on purpose (killing it could lose a paid booking or the hold); the supervisor
  prints and alerts how to finish it (`megabooker rescue ...`), and the booker exits by itself
  when the rescue ends.
- `megabooker status` - JSON with supervisor state, markers, health, last poll, rescue state.
- `megabooker watch` - independent on-sale alarm (no login, no browser).
- `megabooker run --poll` - the booker alone, waiting for the release.

**Rescue mode.** After a hold that is not paid automatically (payment.mode = stop, beyond the
top N, page mismatch, unverifiable price, PIN problem, unknown result), the booker keeps the
browser and hold alive for up to 20 minutes, accepts the site's "5분 연장" prompt once, writes
`state/rescue_status.json` every 2 s, and executes one command at a time:

```bash
megabooker rescue status | extend | retry-pin | pin | pay | pay force | release | quit
```

- `pay` verifies the payment page (amount, ticket rows, seats) and clicks pay; `pay force` skips
  the check. Neither types a PIN. In `payment.mode = stop` the final payment request is blocked at
  the network layer for the whole session; an explicit `pay` lifts that block (logged and alerted),
  and the flow then continues exactly as in joongangpay mode: the JoongAng Pay popup opens and
  waits for the PIN.
- `retry-pin` types the saved PIN (`state/japay_pin`); `pin` prompts for the 6 digits without
  echo (recommended; `pin 123456` also works but lands in your shell history).
- The web UI's Rescue tab has the same buttons plus a write-only PIN field (`pay force` is hidden
  and refused in `--lan` mode).

## Web UI

```bash
megabooker gui               # http://127.0.0.1:8765, opens your browser
megabooker gui --lan         # all interfaces, prints a random access token once
```

Pages: Setup (live theater search, movies/dates/halls from the live schedule, all settings,
write-only PIN / Pushover fields), Login (QR + clickable link + status), Ranking preview, Dashboard
(arm / disarm, status, health, log tail, test alarm) and Rescue (appears while a hold waits for you).

Security: localhost-only by default with a Host-header check; every POST needs a custom header
(blocks cross-site requests); secrets are write-only; `/rank.html?top=` is capped at 200.
`--token` additionally requires a random token on localhost (useful on a shared machine).

**`--lan` warning.** It listens on all interfaces and prints a random token once. Open
`http://<computer-ip>:8765/?token=...` once: the server swaps the token for an HttpOnly,
SameSite=Strict cookie and redirects to a URL without it; after that the token is only accepted
from the cookie or an `X-Token` header. Remaining risks: the connection is plain HTTP, so anyone
who can sniff your Wi-Fi can steal the cookie; anyone holding the token or cookie can arm/disarm
the booker, save a PIN, and send rescue commands including `pay` (only `pay force` is disabled).
Use it only on a network you trust, never on public Wi-Fi, and stop the UI when you are done.

## Autostart (optional)

The supervisor never books twice (it refuses to start after `booker.done`, `booker.paying` or
`booker.stopped`), so restarting it is safe.

- **Linux (systemd user unit):** `extras/systemd/megabooker-arm.service` (instructions inside;
  `loginctl enable-linger $USER` to keep it running after logout). `extras/tmux.sh` is a tmux helper.
- **macOS (launchd):** `extras/launchd/com.example.megabooker.plist` -> `~/Library/LaunchAgents/`,
  then `launchctl load ...`.
- **Windows (Task Scheduler):** `powershell -ExecutionPolicy Bypass -File extras\windows\register-task.ps1`
  registers a logon task.

## Safety design

- **One booking per run.** The supervisor writes `booker.done` after success, a hold expiry in
  rescue, or an operator `quit`, and then never starts the booker again. Delete the marker yourself
  to book again.
- **Paying marker.** `booker.paying` is written and fsync'd *before* the pay click. If the booker
  dies afterwards for any reason, the supervisor alerts "PAYMENT MAY HAVE HAPPENED" and stops.
- **Payment check.** Before paying, the payment page total must equal the sum of the ticket prices
  from the seat map's price table (by seat class, or by seat zone for classes with zone pricing),
  the ticket rows must match your counts, and any shown seat list must match the selection. If the
  price cannot be determined confidently (unknown column, a 0 price, seats with different prices),
  the reason is "cannot verify price" and the booker goes to rescue instead of paying.
- **PIN.** Exactly 6 digits. One automatic attempt only (wrong PINs count toward lockout), and only
  with `auto_pin = true`; nothing is typed unless all 10 digits are recognised confidently.
- **Network guard.** The final payment request is blocked at the network layer unless
  `payment.mode = joongangpay` or you send rescue `pay`; `dry-run` blocks every state-changing
  request (never lifted) and uses no login.
- **Config problems stop early.** Ambiguous theater or movie, dates in the past, impossible group
  sizes and a missing hall filter are reported before arming; the booker exits 11 (no emergency
  alarm). Dates in the past and "showtimes on sale but none inside your window for 30 min" send
  one normal-priority alert.
- **Hall cache check.** The hall geometry cached at startup is compared with every live seat map
  (seat set and block order); on any difference it is rebuilt before ranking.
- **Gentle polling.** Minimum 1 s, jittered; backs off to 10 s on repeated errors.
- **CAPTCHA.** If no reCAPTCHA verification request goes out within 30 s of 다음, the booker
  stops and alerts you (a challenge needs a human).

## Exit codes

Exit codes of the booker (`megabooker run` / `dry-run`, and the booker process started by `arm`):

0 ok, 1 crash, 2 no showtime yet, 3 not logged in, 4 no candidate worked, 5 seat map never
loaded, 6 reCAPTCHA suspected, 7 nothing bookable, 8 hold expired in rescue, 9 rescue quit,
10 refused (marker or another booker running), 11 config problem (ambiguous movie/theater, past dates).

## Limitations

- Verified live: login (Kakao QR), hold, JoongAng Pay payment with the keypad, rescue, cancel and
  release flows (with the original single-hall version), and the seat selection for adult and
  adult+youth tickets in one Dolby hall (dry runs). The pair rule was verified with 122 clicks;
  the odd-ticket single-seat rule is ported from the site's JS and was exercised live in one case.
- **Youth / senior tickets**: selected with the same '+' buttons by their Korean names
  (청소년 / 경로); youth worked in a dry run, senior is untested (the 경로 type exists in the price
  table). The payment check uses the seat map's price table for each type.
- **Payment**: only JoongAng Pay (registered card + 6-digit PIN keypad) is automated. Other methods:
  use `payment.mode = stop` and pay yourself via rescue `pay` + `pin`, or on the site.
- **Halls**: the geometry scoring and click rules are generic. Layouts seen: Dolby Cinema
  (live dry runs) and a 르 리클라이너 (RECLINE_CLS) hall's seat map (anonymous read only: classes and
  prices confirmed, no clicks tested); Comfort halls were seen only in schedules. IMAX/4DX/MX4D
  filters are name regexes and those layouts are unverified. Sofa/couple/balcony/kids/table seat
  classes are excluded (they have their own click rules); wheelchair seats require a 우대 ticket,
  which megabooker cannot select.
- **Zone pricing** (`zoneAdoptAt = Y`) is implemented from the price table's fields but no hall
  using it has been seen; if prices differ by zone within one selection the booker asks you.
- The keypad reader ships templates from one keypad style (440x900 popup). If KICC changes the
  font, add a verified screenshot with `keypad.add_reference()`.
- Megabox can change its site at any time; selectors and JS hooks may break.

## Disclaimer

> **Disclaimer - read this first.** Megabox's terms of service prohibit automated booking and
> macro programs. This project exists for personal, educational use only. You are solely
> responsible for how you use it and for any consequence (cancelled bookings, account
> suspension, charges). Never use it to resell tickets or to book for others commercially.
> It comes with no warranty (MIT licence). It does **one booking per run, for one account, max 8
> tickets**; multi-booking loops and multi-account support are intentionally not implemented and
> will not be added.
