"""Paths, logging and small file helpers shared by every module.

All runtime files live in one *state directory* (default: ``<config dir>/state``, override with
the ``MEGABOOKER_STATE`` environment variable or ``--state``).  Nothing in it is ever committed.
"""
from __future__ import annotations

import json
import os
import random
import sys
import time
from datetime import datetime
from pathlib import Path

IS_WINDOWS = os.name == "nt"
PKG_DIR = Path(__file__).resolve().parent
DATA_DIR = PKG_DIR / "data"


class _Paths:
    def __init__(self):
        self.home = Path.cwd()
        self.state = Path(os.environ["MEGABOOKER_STATE"]) if os.environ.get("MEGABOOKER_STATE") else None

    def set_home(self, home: Path, state: Path | None = None):
        self.home = Path(home).resolve()
        if state is not None:
            self.state = Path(state).resolve()

    @property
    def state_dir(self) -> Path:
        return self.state if self.state is not None else self.home / "state"

    def __getattr__(self, name):          # P.auth_json -> state/auth.json etc.
        files = {
            "auth": "auth.json", "qr_png": "login_qr.png", "qr_link": "login_qr.txt",
            "login_status": "login_status.json", "otp": "otp.txt", "logged_out": "LOGGED_OUT",
            "pin": "japay_pin", "pushover": "pushover.json", "ntfy": "ntfy.json",
            "lock": "booker.lock", "run_lock": "booker.run.lock", "done": "booker.done", "paying": "booker.paying",
            "stopped": "booker.stopped", "disarm": "disarm.request",
            "supervisor": "supervisor.json", "health": "health.json",
            "rescue_status": "rescue_status.json", "rescue_cmd": "rescue_cmd",
            "booker_log": "booker.log", "keepalive_log": "keepalive.log", "supervisor_log": "supervisor.log",
            "last_poll": "last_poll.json", "halls": "halls",
        }
        if name in files:
            return self.state_dir / files[name]
        raise AttributeError(name)


P = _Paths()


def setup_stdio():
    """UTF-8 stdout/stderr on every platform (Windows consoles default to cp1252/cp949)."""
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError, OSError):
            pass


def child_env(extra=None) -> dict:
    """Environment for every child process: unbuffered UTF-8 I/O."""
    env = dict(os.environ, PYTHONUNBUFFERED="1", PYTHONUTF8="1", PYTHONIOENCODING="utf-8")
    env.update(extra or {})
    return env


def log(*a):
    """Timestamped line on stdout. Never raises (unencodable text is replaced)."""
    try:
        msg = " ".join(str(x) for x in (datetime.now().strftime("%Y-%m-%d %H:%M:%S"),) + a)
    except Exception:  # noqa: BLE001
        return
    out = sys.stdout
    if out is None:
        return
    try:
        out.write(msg + "\n")
        out.flush()
    except UnicodeError:
        try:
            enc = getattr(out, "encoding", None) or "ascii"
            out.write(msg.encode(enc, "replace").decode(enc, "replace") + "\n")
            out.flush()
        except Exception:  # noqa: BLE001
            pass
    except Exception:  # noqa: BLE001
        pass


def die(code: int, msg: str):
    log(msg)
    sys.exit(code)


def chmod_private(path: Path, mode: int = 0o600):
    """chmod 600/700. No-op on Windows (NTFS ACLs: files in your user profile are already private
    to your account; see docs/REFERENCE.md)."""
    if IS_WINDOWS:
        return
    try:
        os.chmod(path, mode)
    except OSError:
        pass


def ensure_state_dir() -> Path:
    d = P.state_dir
    d.mkdir(parents=True, exist_ok=True)
    chmod_private(d, 0o700)
    return d


def write_private(path: Path, data: str):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC
    fd = os.open(path, flags, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(data)
    chmod_private(path)


def write_json_atomic(path: Path, obj, private=True):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.{os.getpid()}.{random.randrange(1 << 30):08x}.tmp")
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(obj, f, ensure_ascii=False, indent=1)
            f.flush()
            os.fsync(f.fileno())
        if private:
            chmod_private(tmp)
        for i in range(6):          # Windows: the target may be open in a reader for a moment
            try:
                os.replace(tmp, path)
                return
            except PermissionError:
                if i == 5:
                    raise
                time.sleep(0.05 * (i + 1))
    finally:
        try:
            tmp.unlink()
        except OSError:
            pass


def write_status(path: Path, obj, private=False) -> bool:
    """Non-critical status write (poll heartbeat etc.): one retry, never raises."""
    for _ in range(2):
        try:
            write_json_atomic(path, obj, private=private)
            return True
        except OSError:
            time.sleep(0.05)
    return False


def read_json(path: Path, default=None):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def write_marker_durable(path: Path, text: str):
    """Write + fsync a marker file (and its directory on POSIX). Used for the 'paying' marker,
    which must survive a crash right after the pay click."""
    path = Path(path)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        os.write(fd, text.encode())
        os.fsync(fd)
    finally:
        os.close(fd)
    if not IS_WINDOWS:
        dfd = os.open(path.parent, os.O_RDONLY)
        try:
            os.fsync(dfd)
        finally:
            os.close(dfd)


def tail(path: Path, n: int = 40) -> list[str]:
    try:
        with open(path, "rb") as f:
            f.seek(0, 2)
            size = f.tell()
            f.seek(max(0, size - 64 * 1024))
            return f.read().decode("utf-8", "replace").splitlines()[-n:]
    except OSError:
        return []


def hhmm_to_min(t: str) -> int:
    """'17:00' / '1700' / '25:35' -> minutes after midnight of the show date (Megabox writes
    after-midnight shows as 24:00+)."""
    s = str(t).strip().replace(":", "")
    if not s.isdigit() or len(s) not in (3, 4):
        raise ValueError(f"bad time {t!r} (want HH:MM, 24:00+ allowed)")
    s = s.zfill(4)
    h, m = int(s[:2]), int(s[2:])
    if m >= 60 or h >= 48:
        raise ValueError(f"bad time {t!r}")
    return h * 60 + m


def min_to_hhmm(m: int) -> str:
    return f"{m // 60:02d}:{m % 60:02d}"
