"""`megabooker setup`: interactive config wizard (terminal). The web UI has the same form."""
from __future__ import annotations

import getpass
import json
import subprocess
import sys
from pathlib import Path

from . import config as C
from . import net
from .common import P, ensure_state_dir, write_private


def ask(prompt, default=""):
    v = input(f"{prompt}{f' [{default}]' if default != '' else ''}: ").strip()
    return v or str(default)


def pick(prompt, options, show=lambda o: str(o)):
    for i, o in enumerate(options, 1):
        print(f"  {i:2d}. {show(o)}")
    while True:
        v = input(f"{prompt} (1-{len(options)}): ").strip()
        if v.isdigit() and 1 <= int(v) <= len(options):
            return options[int(v) - 1]


def install_chromium():
    print("installing Playwright Chromium ...")
    return subprocess.call([sys.executable, "-m", "playwright", "install", "chromium"])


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
    print("\n-- theater --")
    theaters = net.fetch_theaters()
    while True:
        q = ask("theater name (Korean, part of it is fine) or 4-digit brchNo", cfg["theater"]["name"])
        hit, sugg = net.match_theater(q, theaters, n=8)
        if hit:
            break
        if sugg:
            hit = pick("which one?", sugg, lambda t: f"{t['name']} ({t['brch_no']})")
            break
        print("no match, try again")
    cfg["theater"] = {"name": hit["name"], "brch_no": hit["brch_no"]}
    m = net.fetch_schedule_raw(hit["brch_no"], net.datetime.now().strftime("%Y%m%d"))
    days = [d["playDe"] for d in m.get("movieFormDeList") or [] if d.get("formAt") == "Y"]
    print(f"on-sale dates now: {', '.join(days) or 'none'} (you may enter a later date that is not on sale yet)")
    print("\n-- movie --")
    shows = []
    for d in days[:3]:
        shows += net.fetch_schedule_raw(hit["brch_no"], d).get("movieFormList") or []
    movies = sorted({(net.html.unescape(x["movieNm"]), x.get("rpstMovieNo") or x["movieNo"]) for x in shows})
    for i, (nm, no) in enumerate(movies, 1):
        print(f"  {i:2d}. {nm} ({no})")
    v = ask("pick a number, or type a title keyword for a movie not on sale yet", cfg["movie"]["title"])
    if v.isdigit() and 1 <= int(v) <= len(movies):
        cfg["movie"]["title"], cfg["movie"]["movie_no"] = movies[int(v) - 1]      # pinned: no ambiguity
    else:
        cfg["movie"]["title"] = v
        cfg["movie"]["movie_no"] = ask("movieNo if you know it (blank = keyword; must match one movie only)",
                                       cfg["movie"]["movie_no"])
    print("\n-- hall --")
    halls = sorted({net.hall_text(x) for x in shows})
    print("halls here: " + "; ".join(halls))
    cfg["hall"]["filter"] = ask("hall filter (required): any / dolby / imax / 4dx / comfort / regex:<pattern>",
                                cfg["hall"]["filter"])
    print("\n-- dates and showtimes --")
    cfg["show"]["dates"] = [d.strip() for d in ask("date(s), comma-separated, YYYY-MM-DD",
                                                   ",".join(cfg["show"]["dates"])).split(",") if d.strip()]
    for k, lab in (("earliest", "earliest start"), ("latest", "latest start (exclusive, 24:00+ ok)"),
                   ("preferred_after", "preferred: earliest show starting at/after")):
        cfg["show"][k] = ask(lab, cfg["show"][k])
    print("\n-- tickets (max 8 total) --")
    for k in C.TICKET_TYPES:
        cfg["tickets"][k] = int(ask(f"{k}", cfg["tickets"].get(k, 0)))
    print("\n-- payment --")
    cfg["payment"]["mode"] = ask("payment mode: stop (hold, then ask you) / joongangpay (pay automatically)",
                                 cfg["payment"]["mode"])
    ensure_state_dir()
    if cfg["payment"]["mode"] == "joongangpay" and ask("store the JoongAng Pay PIN in state/japay_pin now? (y/n)", "n") == "y":
        pin = getpass.getpass("PIN (not echoed): ").strip()
        if pin.isdigit() and len(pin) == 6:
            write_private(P.pin, pin)
            print(f"saved to {P.pin} (chmod 600)")
        else:
            print("not saved: the PIN must be exactly 6 digits")
    print("\n-- alerts --")
    cfg["alerts"]["service"] = ask("alert service: none / pushover / ntfy", cfg["alerts"]["service"])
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
