"""`megabooker doctor`: check the installation, config, login state and alert setup."""
from __future__ import annotations

import importlib
import stat
import sys
from pathlib import Path

from .common import IS_WINDOWS, P


def doctor(config_path: Path, online=True) -> int:
    bad = 0

    def ok(msg):
        print(f"  ok   {msg}")

    def warn(msg):
        print(f"  WARN {msg}")

    def err(msg):
        nonlocal bad
        bad += 1
        print(f"  FAIL {msg}")

    print("environment")
    (ok if sys.version_info >= (3, 11) else err)(f"python {sys.version.split()[0]} (need >= 3.11)")
    for mod in ("playwright", "cv2", "numpy"):
        try:
            m = importlib.import_module(mod)
            ok(f"{mod} {getattr(m, '__version__', '')}")
        except Exception as e:  # noqa: BLE001
            err(f"{mod} missing ({e}); run: python install.py")
    try:
        from playwright.sync_api import sync_playwright
        with sync_playwright() as p:
            exe = Path(p.chromium.executable_path)
            (ok if exe.exists() else err)(f"chromium at {exe}" if exe.exists()
                                          else "chromium not installed: python -m playwright install chromium")
    except Exception as e:  # noqa: BLE001
        err(f"playwright check failed: {e}")

    print("config")
    from .config import ConfigError, load, total_tickets
    cfg = None
    try:
        cfg = load(config_path)
        ok(f"{config_path} valid ({total_tickets(cfg)} tickets, dates {cfg['show']['dates']}, "
           f"payment {cfg['payment']['mode']}, alerts {cfg['alerts']['service']})")
    except ConfigError as e:
        err(str(e))
    if cfg and online:
        from .preflight import PreflightError, preflight
        try:
            pf = preflight(cfg)
            ok(f"theater resolves to {pf['name']} ({pf['brch_no']})")
            for d, hs in pf["halls"].items():
                (ok if hs else warn)(f"{d}: halls matching {cfg['hall']['filter']!r}: {', '.join(hs) or 'none (yet)'}")
            for w in pf["warnings"]:
                warn(w)
        except PreflightError as e:
            err(str(e))
        except Exception as e:  # noqa: BLE001
            warn(f"preflight could not finish: {e}")

    print("state")
    sd = P.state_dir
    if sd.exists():
        if not IS_WINDOWS and sd.stat().st_mode & (stat.S_IRWXG | stat.S_IRWXO):
            warn(f"{sd} is readable by others (chmod 700 it)")
        else:
            ok(f"state dir {sd}")
    else:
        warn(f"state dir {sd} does not exist yet")
    if P.auth.exists():
        ok("auth.json present" + (" (keepalive saw LOGGED_OUT)" if P.logged_out.exists() else ""))
        if online:
            try:
                from .login import check_session
                st = check_session()
                (ok if st == "Y" else err)(f"session loginYn={st}")
            except Exception as e:  # noqa: BLE001
                warn(f"session check failed: {e}")
    else:
        warn("not logged in yet: megabooker login")
    if P.pin.exists() and not (P.pin.read_text().strip().isdigit() and len(P.pin.read_text().strip()) == 6):
        err("state/japay_pin must contain exactly 6 digits")
    if cfg and cfg["seats"]["include_wheelchair"]:
        warn("seats.include_wheelchair = true: wheelchair seats need a 우대 ticket on Megabox (untested)")
    for f, what in ((P.pin, "PIN file"), (P.pushover, "Pushover keys")):
        if f.exists():
            if not IS_WINDOWS and f.stat().st_mode & (stat.S_IRWXG | stat.S_IRWXO):
                err(f"{what} {f} must be chmod 600")
            else:
                ok(f"{what} present (600)")
    if cfg:
        if cfg["payment"]["mode"] == "joongangpay" and not P.pin.exists():
            warn("payment.mode = joongangpay but no state/japay_pin: the booker will stop at the PIN popup")
        if cfg["alerts"]["service"] == "pushover" and not P.pushover.exists():
            err("alerts.service = pushover but state/pushover.json is missing")
        if cfg["alerts"]["service"] == "none":
            warn("alerts.service = none: you will not be woken up")
    for m in (P.done, P.paying, P.stopped):
        if m.exists():
            warn(f"marker {m.name} present: the supervisor will not book ({m.read_text(encoding='utf-8').strip()[:100]})")
    print("result:", "OK" if not bad else f"{bad} problem(s)")
    return 0 if not bad else 1
