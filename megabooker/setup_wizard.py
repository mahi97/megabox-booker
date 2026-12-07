"""`megabooker setup`: interactive config wizard (terminal), numbered choices everywhere, manual
entry always possible. Flow: theater -> movie (now showing + coming soon) -> date(s) -> hall
filter (presets + halls seen at the theater) -> tickets -> showtime rules -> payment -> alerts.
The web UI's Setup page offers the same choices."""
from __future__ import annotations

import getpass
import json
import re
import subprocess
import sys
from datetime import date, timedelta
from pathlib import Path

from . import config as C
from . import net
from .common import P, ensure_state_dir, write_private

TICKET_PRESETS = [(1, 0, 0), (2, 0, 0), (3, 0, 0), (4, 0, 0), (2, 1, 0), (2, 2, 0), (1, 1, 0), (2, 0, 2), (8, 0, 0)]


def ask(prompt, default=""):
    v = input(f"{prompt}{f' [{default}]' if default != '' else ''}: ").strip()
    return v or str(default)


def choose(prompt, options, show=str, manual=None, default=None):
    """Numbered menu. Returns the chosen option, or the typed text if `manual` (a hint) is given
    and the answer is not a number."""
    for i, o in enumerate(options, 1):
        print(f"  {i:2d}. {show(o)}")
    hint = f" or type {manual}" if manual else ""
    while True:
        v = input(f"{prompt} (1-{len(options)}{hint}){f' [{default}]' if default else ''}: ").strip()
        if not v and default:
            return default
        if v.isdigit() and 1 <= int(v) <= len(options):
            return options[int(v) - 1]
        if manual and v:
            return v


def install_chromium():
    print("installing Playwright Chromium ...")
    return subprocess.call([sys.executable, "-m", "playwright", "install", "chromium"])


def pick_theater(cfg):
    theaters = net.fetch_theaters()
    while True:
        q = ask("theater name (Korean, part of it is fine) or 4-digit brchNo", cfg["theater"]["name"])
        hit, sugg = net.match_theater(q, theaters, n=10, strict=True)
        if hit:
            return hit
        if sugg:
            r = choose("which one?", sugg, lambda t: f"{t['name']} ({t['brch_no']})", manual="a new search")
            if isinstance(r, dict):
                return r
            cfg["theater"]["name"] = r
            continue
        print("no match, try again")


def pick_movie(cfg):
    q = ask("search movies (blank = list now showing + coming soon)", "")
    movies = net.merge_movies(net.movie_list("now", q)["movies"], net.movie_list("soon", q)["movies"])
    if movies:
        r = choose("movie", movies, lambda m: f"{m['title']}  ·  {m['release']}  ·  {m['rating']}  ·  "
                   f"{'bookable' if m['bookable'] else 'coming soon'}", manual="a title keyword")
        if isinstance(r, dict):
            cfg["movie"]["title"], cfg["movie"]["movie_no"] = r["title"], r["movie_no"]     # pinned
            print(f"  pinned movie_no {r['movie_no']} (matches every format of this film)")
            return
        cfg["movie"]["title"] = r
    else:
        print("no movie found in the lists; enter it by hand")
        cfg["movie"]["title"] = ask("title keyword (>= 2 characters)", cfg["movie"]["title"])
    cfg["movie"]["movie_no"] = ask("movie_no if you know it (blank = keyword; must match one movie only)",
                                   cfg["movie"]["movie_no"])


def pick_dates(cfg, on_sale):
    today = date.today()
    days = [(today + timedelta(days=i)).isoformat() for i in range(61)]
    print("dates marked * already have showtimes at this theater")
    chosen = []
    while True:
        r = choose("add a date", days[:31], lambda d: d + (" *" if d.replace("-", "") in on_sale else ""),
                   manual="YYYY-MM-DD (up to +60 days), or 'done'", default="done" if chosen else None)
        if r == "done":
            break
        try:
            d = C.norm_date(r)
        except ValueError as e:
            print(e)
            continue
        d = f"{d[:4]}-{d[4:6]}-{d[6:]}"
        if d not in chosen:
            chosen.append(d)
        print(f"  dates so far (preference order): {', '.join(chosen)}")
    cfg["show"]["dates"] = chosen or cfg["show"]["dates"]


def seen_halls(brch_no, days):
    seen = {}
    for d in days[:3]:
        for x in net.fetch_schedule_raw(brch_no, d).get("movieFormList") or []:
            seen[net.html.unescape(x.get("theabExpoNm") or "").strip()] = x.get("theabKindCd") or ""
    return seen


def pick_hall(cfg, seen):
    opts = [("preset", p) for p in C.HALL_FILTERS] + [("hall", n) for n in sorted(seen)]
    r = choose("hall filter", opts, lambda o: f"preset: {o[1]}" if o[0] == "preset" else f"hall: {o[1]} ({seen[o[1]]})",
               manual="regex:<pattern>")
    if isinstance(r, tuple):
        cfg["hall"]["filter"] = r[1] if r[0] == "preset" else "regex:^" + re.escape(r[1]) + r"(\s|$)"
    else:
        cfg["hall"]["filter"] = r


def wizard(path: Path, install_browser=False):
    if install_browser:
        install_chromium()
    cfg = C.merge_defaults({})
    if path.exists():
        try:
            cfg = C.load(path)
            print(f"editing existing {path}")
        except C.ConfigError as e:
            print(f"existing config invalid, starting fresh:\n{e}")
    print("\n-- 1. theater --")
    hit = pick_theater(cfg)
    cfg["theater"] = {"name": hit["name"], "brch_no": hit["brch_no"]}
    m = net.fetch_schedule_raw(hit["brch_no"], date.today().strftime("%Y%m%d"))
    on_sale = [d["playDe"] for d in m.get("movieFormDeList") or [] if d.get("formAt") == "Y"]
    print("\n-- 2. movie (now showing + coming soon, including titles without showtimes yet) --")
    pick_movie(cfg)
    print("\n-- 3. date(s) --")
    pick_dates(cfg, set(on_sale))
    print("\n-- 4. hall --")
    pick_hall(cfg, seen_halls(hit["brch_no"], on_sale or [date.today().strftime("%Y%m%d")]))
    print("\n-- 5. tickets (max 8; adult / youth / senior) --")
    r = choose("tickets", TICKET_PRESETS, lambda t: f"adult {t[0]}, youth {t[1]}, senior {t[2]}", manual="'a,y,s'")
    if isinstance(r, str):
        r = tuple(int(x) for x in r.split(","))
    cfg["tickets"] = dict(zip(("adult", "youth", "senior"), r))
    print("\n-- 6. showtime rules --")
    for k, lab in (("earliest", "earliest start"), ("latest", "latest start (exclusive, 24:00+ ok)"),
                   ("preferred_after", "preferred: earliest show starting at/after")):
        cfg["show"][k] = ask(lab, cfg["show"][k])
    print("\n-- 7. payment --")
    cfg["payment"]["mode"] = choose("payment", list(C.PAYMENT_MODES),
                                    lambda x: {"stop": "stop: hold the seats and ask me",
                                               "joongangpay": "joongangpay: pay automatically + PIN keypad"}[x])
    ensure_state_dir()
    if cfg["payment"]["mode"] == "joongangpay" and ask("store the JoongAng Pay PIN in state/japay_pin now? (y/n)", "n") == "y":
        pin = getpass.getpass("PIN (6 digits, not echoed): ").strip()
        if pin.isdigit() and len(pin) == 6:
            write_private(P.pin, pin)
            print(f"saved to {P.pin} (chmod 600)")
        else:
            print("not saved: the PIN must be exactly 6 digits")
    print("\n-- 8. alerts --")
    cfg["alerts"]["service"] = choose("alerts", list(C.ALERT_SERVICES))
    if cfg["alerts"]["service"] == "pushover" and ask("enter Pushover keys now? (y/n)", "y") == "y":
        u = getpass.getpass("Pushover user key: ").strip()
        t = getpass.getpass("Pushover app token: ").strip()
        write_private(P.pushover, json.dumps({"user": u, "token": t}))
    if cfg["alerts"]["service"] == "ntfy":
        cfg["alerts"]["ntfy_topic"] = ask("ntfy topic (long and random)", cfg["alerts"]["ntfy_topic"])
    try:
        C.save(cfg, path)
    except C.ConfigError as e:
        print(e)
        return 2
    print(f"\nwrote {path}. Next: 'megabooker login', then 'megabooker doctor' and 'megabooker dry-run'.")
    return 0
