"""megabooker command line.

  megabooker [--config FILE] [--state DIR] <command> ...

  setup        interactive config wizard (theater / movie / date / tickets ...)
  login        log in (Kakao QR by default) -> state/auth.json
  doctor       check the installation, config, login and alert setup
  watch        alert when the configured showtimes go on sale (no login)
  run          the booker (one booking; add --poll to wait for the release)
  dry-run      run up to the seat selection only: no login, hold/pay requests blocked
  rank         print the ranking and write an HTML ranking page for the hall
  arm/disarm   start/stop the supervisor (booker + keepalive + health checks)
  status       supervisor / markers / health / rescue state
  rescue CMD   send a command to a booker in rescue mode
  keepalive    keep the saved session alive
  cancel       cancel a booking (by seat + date)
  release      release a seat hold by transNo
  gui          local web UI (127.0.0.1 by default)
  alert-test   send a test alert
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

from .common import P, ensure_state_dir, log, read_json, setup_stdio


def _load_cfg(a, required=True):
    from .config import ConfigError, load
    try:
        return load(a.config)
    except ConfigError as e:
        if required:
            print(f"config error: {e}", file=sys.stderr)
            sys.exit(2)
        return None


def _hall_for(cfg, date=None, play_schdl_no=None):
    """-> (payload, show) for a show matching the config (any on-sale date if the configured ones
    are not on sale yet)."""
    from . import net
    brch_no, _ = net.resolve_brch_no(cfg)
    dates = [date] if date else list(cfg["show"]["dates"])
    m = net.fetch_schedule_raw(brch_no, dates[0])
    dates += [d["playDe"] for d in m.get("movieFormDeList") or [] if d.get("formAt") == "Y" and d["playDe"] not in dates]
    from .config import hall_regex
    hre = hall_regex(cfg)
    fallback = None
    for d in dates:
        shows = net.fetch_schedule_raw(brch_no, d).get("movieFormList") or []
        for x in shows:
            if play_schdl_no and x["playSchdlNo"] != play_schdl_no:
                continue
            if not hre.search(net.hall_text(x)):
                continue
            if net.movie_matches(x, cfg["movie"]["title"], cfg["movie"]["movie_no"]):
                return net.fetch_seats(x["playSchdlNo"], brch_no), x
            fallback = fallback or x
        if fallback and not play_schdl_no:
            break
    if fallback:
        log(f"movie not on sale yet; using the same hall from another movie ({fallback['playDe']})")
        return net.fetch_seats(fallback["playSchdlNo"], brch_no), fallback
    raise SystemExit("no show found in a matching hall (check theater / hall filter)")


def cmd_rank(a):
    from .config import resolve_path, total_tickets
    from .hall import Hall, seat_scores
    from .rankpage import build_data, render_html
    from .ranking import Prefs, Ranker
    cfg = _load_cfg(a)
    if a.hall_json:
        payload, show = json.loads(Path(a.hall_json).read_text(encoding="utf-8")), {}
    else:
        payload, show = _hall_for(cfg, a.date, a.play_schdl_no)
    hall = Hall.from_payload(payload)
    csvp = resolve_path(cfg, cfg["seats"]["score_csv"]) if cfg["seats"]["score_csv"] else None
    scores, src = seat_scores(hall, cfg["seats"], csvp)
    n = a.count or total_tickets(cfg)
    r = Ranker(hall, scores, Prefs.from_config(cfg, n))
    r.score_source = src
    t = time.time()
    if a.live:
        free = hall.site_free(payload.get("seatListSD01") or [])
        items = r.search(free & r.usable, free, a.top, click=True)
        r.auto_list = items
    else:
        r.precompute(a.top, cache_depth=0) if a.top else None
        items = r.auto_list
    log(f"ranked in {(time.time() - t) * 1000:.0f} ms ({src}, {n} tickets, {'live' if a.live else 'empty hall'})")
    for c in items[: a.show]:
        print(f"{items.index(c) + 1:3d}. value {c['value']:6.2f}  score {c['score']:6.2f}  [{c['shape']:7s}] "
              f"{c['label']:28s} clicks {' '.join(f'{k[0]}{k[1]}' for k in c['clicks'])}")
    if a.out:
        sub = f"{show.get('brchNm', '')} · {show.get('theabExpoNm', hall.name)}".strip(" ·")
        data = build_data(r, a.top, subtitle=sub + (" · live availability" if a.live else " · empty hall"))
        Path(a.out).write_text(render_html(data), encoding="utf-8")
        log(f"wrote {a.out}")
    return 0


def _preflight(cfg, check_schedule=True):
    from .preflight import PreflightError, preflight
    try:
        r = preflight(cfg, check_schedule=check_schedule)
    except PreflightError as e:
        print(f"cannot start: {e}", file=sys.stderr)
        sys.exit(2)
    except OSError as e:
        print(f"cannot start: network error while checking the config: {e}", file=sys.stderr)
        sys.exit(2)
    for w in r["warnings"]:
        print(f"WARNING: {w}", file=sys.stderr)
    return r


def cmd_run(a, dry=False):
    from .booker import Booker
    cfg = _load_cfg(a)
    if getattr(a, "brch_no", None):
        cfg["theater"]["brch_no"] = a.brch_no            # resolved by 'arm' already
    elif not a.rescue_selftest:
        _preflight(cfg, check_schedule=dry)
    if a.rescue_selftest:
        return Booker(cfg, headed=a.headed).rescue_selftest()
    times = [t for x in (a.time or []) for t in x.split(",") if t.strip()]
    b = Booker(cfg, dry_run=dry, test_release=getattr(a, "test_release", False), headed=a.headed,
               poll=a.poll, play_schdl_no=a.play_schdl_no, times=times, keep_open=getattr(a, "keep_open", 0))
    return b.run()


def cmd_login(a):
    from .login import do_login
    return do_login(a.method, a.timeout, a.force, a.save, a.headed)


def cmd_keepalive(a):
    from .keepalive import run
    cfg = _load_cfg(a, required=False)
    return run(cfg, a.interval, a.relogin, a.relogin_timeout, a.once)


def cmd_watch(a):
    from .watcher import run
    return run(_load_cfg(a), a.interval, not a.no_alert)


def cmd_arm(a):
    from .supervisor import Supervisor
    cfg = _load_cfg(a)
    pf = _preflight(cfg)
    log(f"theater {pf['name']} ({pf['brch_no']}); matching halls: {pf['halls'] or 'schedule not on sale yet'}")
    return Supervisor(Path(a.config).resolve(), cfg, keepalive=not a.no_keepalive,
                      health_interval=a.health_interval, brch_no=pf["brch_no"]).run()


def cmd_disarm(a):
    from .supervisor import request_disarm
    request_disarm()
    print("disarm requested (the supervisor stops within a second unless a hold/payment is in progress)")
    return 0


def cmd_status(a):
    from .supervisor import status
    print(json.dumps(status(), ensure_ascii=False, indent=1))
    return 0


def cmd_rescue(a):
    from .common import write_private
    cmd = " ".join(a.cmd).strip()
    if cmd.lower() == "pin":                 # recommended: prompt, so the PIN never hits shell history
        import getpass
        pin = getpass.getpass("PIN (6 digits, not echoed): ").strip()
        if not (pin.isdigit() and len(pin) == 6):
            print("PIN must be exactly 6 digits")
            return 1
        cmd = f"pin {pin}"
    st0 = read_json(P.rescue_status)
    if not st0 or st0.get("finished"):
        print("no booker in rescue mode (state/rescue_status.json missing or finished)")
        return 1
    before = (st0.get("last_result") or {}).get("at")
    write_private(P.rescue_cmd, cmd + "\n")
    for _ in range(60):
        time.sleep(0.5)
        st = read_json(P.rescue_status) or {}
        lr = st.get("last_result") or {}
        if lr.get("at") != before or st.get("finished"):
            print(json.dumps(st, ensure_ascii=False, indent=1))
            return 0
    print("command written; no answer yet (check 'megabooker status')")
    return 0


def cmd_cancel(a):
    from .tools import cancel_booking
    return cancel_booking(a.seat, a.date, yes=a.yes)


def cmd_release(a):
    from .tools import release_hold
    print(release_hold(a.trans_no))
    return 0


def cmd_alert_test(a):
    from .alerts import Alerter
    cfg = _load_cfg(a)
    ok = Alerter(cfg).safe("megabooker test", "Test alert from megabooker.", emergency=not a.normal, tries=1)
    return 0 if ok else 1


def cmd_gui(a):
    from .gui.server import serve
    return serve(Path(a.config).resolve(), port=a.port, lan=a.lan, open_browser=not a.no_browser,
                 local_token=a.token)


def cmd_setup(a):
    from .setup_wizard import wizard
    return wizard(Path(a.config), install_browser=a.install_browser)


def cmd_doctor(a):
    from .doctor import doctor
    return doctor(Path(a.config), online=not a.offline)


def build_parser():
    ap = argparse.ArgumentParser(prog="megabooker", description=__doc__.split("\n\n")[0])
    ap.add_argument("--config", default="config.toml", help="config file (default ./config.toml)")
    ap.add_argument("--state", help="state directory (default <config dir>/state)")
    sub = ap.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("setup", help="config wizard")
    s.add_argument("--install-browser", action="store_true", help="also run 'playwright install chromium'")
    s.set_defaults(fn=cmd_setup)
    s = sub.add_parser("login", help="log in -> state/auth.json")
    s.add_argument("--method", default="kakao-qr", choices=["kakao-qr", "naver-qr", "naver-otp", "password"])
    s.add_argument("--timeout", type=float, default=300)
    s.add_argument("--force", action="store_true")
    s.add_argument("--save", action="store_true", help="password mode: store creds in ~/.megabox_creds")
    s.add_argument("--headed", action="store_true")
    s.set_defaults(fn=cmd_login)
    s = sub.add_parser("doctor", help="check everything")
    s.add_argument("--offline", action="store_true")
    s.set_defaults(fn=cmd_doctor)
    s = sub.add_parser("watch", help="alert when on sale")
    s.add_argument("--interval", type=float, default=15)
    s.add_argument("--no-alert", action="store_true")
    s.set_defaults(fn=cmd_watch)
    for name, dry in (("run", False), ("dry-run", True)):
        s = sub.add_parser(name, help="book" if not dry else "select seats only (no login, no hold)")
        s.add_argument("--poll", action="store_true", help="wait for the release (poll the schedule)")
        s.add_argument("--headed", action="store_true")
        s.add_argument("--play-schdl-no", help="book this exact show")
        s.add_argument("--time", action="append", help="only these start times (HH:MM, comma-separated)")
        s.add_argument("--rescue-selftest", action="store_true", help="rescue loop on about:blank (no hold)")
        s.add_argument("--brch-no", help=argparse.SUPPRESS)
        if not dry:
            s.add_argument("--test-release", action="store_true", help="hold, inspect payment page, release (never pays)")
            s.add_argument("--keep-open", type=float, default=0)
        s.set_defaults(fn=lambda a, d=dry: cmd_run(a, d))
    s = sub.add_parser("rank", help="ranking + HTML page")
    s.add_argument("--top", type=int, default=60)
    s.add_argument("--show", type=int, default=15, help="lines to print")
    s.add_argument("--count", type=int, help="override ticket count")
    s.add_argument("--out", default="ranking.html")
    s.add_argument("--date")
    s.add_argument("--play-schdl-no")
    s.add_argument("--live", action="store_true", help="rank the current availability instead of the empty hall")
    s.add_argument("--hall-json", help="offline: a saved seat-map payload / hall geometry JSON")
    s.set_defaults(fn=cmd_rank)
    s = sub.add_parser("arm", help="supervisor: booker + keepalive + health")
    s.add_argument("--no-keepalive", action="store_true")
    s.add_argument("--health-interval", type=float, default=900)
    s.set_defaults(fn=cmd_arm)
    sub.add_parser("disarm").set_defaults(fn=cmd_disarm)
    sub.add_parser("status").set_defaults(fn=cmd_status)
    s = sub.add_parser("rescue", help="status | retry-pin | pin <digits> | pay | pay force | extend | release | quit")
    s.add_argument("cmd", nargs="+")
    s.set_defaults(fn=cmd_rescue)
    s = sub.add_parser("keepalive")
    s.add_argument("--interval", type=float, default=10, help="minutes")
    s.add_argument("--relogin", default="none", choices=["none", "kakao-qr", "naver-qr"])
    s.add_argument("--relogin-timeout", type=float, default=120)
    s.add_argument("--once", action="store_true")
    s.set_defaults(fn=cmd_keepalive)
    s = sub.add_parser("cancel", help="cancel a booking: cancel F19 2026.12.19")
    s.add_argument("seat")
    s.add_argument("date")
    s.add_argument("--yes", action="store_true")
    s.set_defaults(fn=cmd_cancel)
    s = sub.add_parser("release", help="release a hold by transNo")
    s.add_argument("trans_no")
    s.set_defaults(fn=cmd_release)
    s = sub.add_parser("gui", help="local web UI")
    s.add_argument("--port", type=int, default=8765)
    s.add_argument("--lan", action="store_true", help="listen on all interfaces (token required)")
    s.add_argument("--token", action="store_true", help="require a random token on localhost too")
    s.add_argument("--no-browser", action="store_true")
    s.set_defaults(fn=cmd_gui)
    s = sub.add_parser("alert-test")
    s.add_argument("--normal", action="store_true")
    s.set_defaults(fn=cmd_alert_test)
    return ap


def main(argv=None):
    setup_stdio()
    a = build_parser().parse_args(argv)
    cfg_path = Path(a.config).resolve()
    P.set_home(cfg_path.parent, Path(a.state) if a.state else None)
    if a.cmd not in ("status", "doctor"):
        ensure_state_dir()
    return a.fn(a) or 0
