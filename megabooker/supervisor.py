"""`megabooker arm`: one pure-Python supervisor for booker + keepalive + health checks.

* single instance: an OS file lock on state/booker.lock (fcntl on POSIX, msvcrt on Windows);
* refuses to start if state/booker.done, booker.paying or booker.stopped exists;
* runs `megabooker run --poll` in a restart loop and maps its exit codes:
    0 / 8 / 9            -> write booker.done, stop (one booking per run)
    any rc + booker.paying -> alert "PAYMENT MAY HAVE HAPPENED", write booker.done, stop (never re-book)
    2 (not on sale yet)  -> re-arm after 1 s
    3 (not logged in)    -> alert once, retry every 60 s
    7 (nothing bookable) -> re-arm every 3 s for at most rc7_limit s, then alert + booker.stopped
    10 (refused: marker) -> stop
    other                -> alert + retry, at most `retry_budget` times per `budget_window` s,
                            then booker.stopped
* keepalive child restarted if it dies; health check every `health_interval` s (alerts only on a
  NEW set of problems); state written to state/supervisor.json for `megabooker status` / the GUI;
* `megabooker disarm` (or the GUI) writes state/disarm.request: the supervisor stops the children
  and exits - unless a hold/payment is in progress (rescue active or booker.paying), then it waits.
"""
from __future__ import annotations

import hashlib
import os
import signal
import subprocess
import sys
import threading
import time
import urllib.request
from datetime import datetime
from pathlib import Path

from .alerts import Alerter
from .common import IS_WINDOWS, P, child_env, ensure_state_dir, log, read_json, tail, write_json_atomic


# ------------------------------------------------------------------- locking --
# Windows byte-range locks block reads of the locked bytes, so lock one byte far past the
# pid text (locking beyond EOF is allowed) to keep the pid readable for `status`/the GUI.
WIN_LOCK_OFFSET = 1 << 20


class FileLock:
    """Non-blocking exclusive lock held for the life of the process."""

    def __init__(self, path: Path):
        self.path = Path(path)
        self.fh = None

    def acquire(self) -> bool:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.fh = open(self.path, "a+")
        try:
            if IS_WINDOWS:
                import msvcrt
                self.fh.seek(WIN_LOCK_OFFSET)
                msvcrt.locking(self.fh.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(self.fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            self.fh.close()
            self.fh = None
            return False
        self.fh.seek(0)
        self.fh.truncate()
        self.fh.write(f"{os.getpid()}\n")
        self.fh.flush()
        return True

    def release(self):
        if not self.fh:
            return
        try:
            if IS_WINDOWS:
                import msvcrt
                self.fh.seek(WIN_LOCK_OFFSET)
                msvcrt.locking(self.fh.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl
                fcntl.flock(self.fh.fileno(), fcntl.LOCK_UN)
        except OSError:
            pass
        self.fh.close()
        self.fh = None


def is_locked(path: Path) -> bool:
    lk = FileLock(path)
    if lk.acquire():
        lk.release()
        return False
    return True


def lock_pid(path: Path):
    try:
        t = Path(path).read_text(encoding="utf-8").strip()
        return int(t) if t.isdigit() else None
    except OSError:
        return None


def booker_running():
    """-> pid (or True) if a booker process holds state/booker.run.lock, else None."""
    if is_locked(P.run_lock):
        return lock_pid(P.run_lock) or True
    return None


def blocking_marker():
    for m in (P.done, P.paying, P.stopped):
        if m.exists():
            return m
    return None


def rescue_active() -> bool:
    st = read_json(P.rescue_status)
    return bool(st) and not st.get("finished")


def popen_kw():
    if IS_WINDOWS:
        return {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP}
    return {"start_new_session": True}


# --------------------------------------------------------------- supervisor --
class Supervisor:
    def __init__(self, config_path, cfg=None, booker_cmd=None, keepalive_cmd=None, keepalive=True,
                 health_interval=900.0, sleep=time.sleep, retry_budget=8, budget_window=1800.0,
                 rc7_limit=900.0, alerter=None, brch_no=None):
        self.config_path = str(config_path)
        base = [sys.executable, "-u", "-m", "megabooker", "--config", self.config_path, "--state", str(P.state_dir)]
        self.booker_cmd = booker_cmd or base + ["run", "--poll"] + (["--brch-no", brch_no] if brch_no else [])
        self.keepalive_cmd = keepalive_cmd or base + ["keepalive"]
        self.use_keepalive = keepalive
        self.health_interval = health_interval
        self.sleep = sleep
        self.retry_budget, self.budget_window, self.rc7_limit = retry_budget, budget_window, rc7_limit
        self.alerter = alerter or Alerter(cfg)
        self.booker = None
        self.keepalive = None
        self.stop_evt = threading.Event()
        self.stop_signal = None
        self.st = {"state": "starting", "pid": os.getpid(), "started": _now(), "history": [],
                   "booker_pid": None, "keepalive_pid": None, "problems": [], "updated": None}

    # ------------------------------------------------------------ helpers --
    def save(self, **kw):
        self.st.update(kw)
        self.st["updated"] = _now()
        try:
            write_json_atomic(P.supervisor, self.st, private=False)
        except OSError:
            pass

    def walert(self, title, msg, emergency=True):
        self.alerter.safe(title, msg, emergency=emergency, tries=5, pause=3 if self.sleep is time.sleep else 0)

    def mark(self, path, text):
        path.write_text(f"{text} {_now()}\n", encoding="utf-8")
        log(f"wrote {path.name}: {text}")

    def _spawn(self, cmd, logfile):
        fh = open(logfile, "a", encoding="utf-8")
        p = subprocess.Popen(cmd, stdout=fh, stderr=subprocess.STDOUT, env=child_env(), **popen_kw())
        p._mb_log = fh
        return p

    def disarm_requested(self) -> bool:
        return P.disarm.exists() or self.stop_signal is not None

    # ------------------------------------------------------------ signals --
    def request_stop(self, why="signal"):
        """Ctrl-C / SIGTERM / console close: stop like a disarm (see _wait_booker)."""
        if self.stop_signal is None:
            log(f"stop requested ({why})")
        self.stop_signal = why

    def _install_signals(self):
        if threading.current_thread() is not threading.main_thread():
            return {}
        old = {}
        sigs = [signal.SIGINT, signal.SIGTERM] + ([signal.SIGBREAK] if hasattr(signal, "SIGBREAK") else [])
        for sg in sigs:
            try:
                old[sg] = signal.signal(sg, lambda n, f: self.request_stop(signal.Signals(n).name))
            except (ValueError, OSError):
                pass
        if IS_WINDOWS:      # console window closed / logoff: same path
            try:
                import ctypes
                handler_t = ctypes.WINFUNCTYPE(ctypes.c_int, ctypes.c_uint)
                self._console_handler = handler_t(lambda ev: (self.request_stop(f"console event {ev}"), 1)[1]
                                                  if ev in (2, 5, 6) else 0)
                ctypes.windll.kernel32.SetConsoleCtrlHandler(self._console_handler, True)
            except Exception:  # noqa: BLE001
                pass
        return old

    def _leave_running(self, why):
        msg = (f"NOT stopping the booker (pid {self.booker.pid}): {why}. It keeps the hold alive. Finish it "
               "with 'megabooker rescue status | pay | pin | release | quit' (or the web UI's Rescue tab); "
               "it exits on its own when done.")
        log("!!! " + msg)
        print("!!! " + msg, file=sys.stderr, flush=True)
        self.walert("Megabox: booker left running", msg, emergency=True)

    # ---------------------------------------------------------- keepalive --
    def _keepalive_loop(self):
        while not self.stop_evt.is_set():
            if self.keepalive is None or self.keepalive.poll() is not None:
                if self.keepalive is not None:
                    log(f"keepalive exited rc={self.keepalive.returncode}; restarting in 10 s")
                    if self.stop_evt.wait(10):
                        break
                self.keepalive = self._spawn(self.keepalive_cmd, P.keepalive_log)
                self.save(keepalive_pid=self.keepalive.pid)
            self.stop_evt.wait(2)

    # ------------------------------------------------------------- health --
    def health_check(self, check_net=True):
        now = time.time()
        problems = []

        def age(p):
            try:
                return now - Path(p).stat().st_mtime
            except OSError:
                return 1e9
        if self.booker is None or self.booker.poll() is not None:
            if not blocking_marker():
                problems.append("booker process not running")
        elif age(P.booker_log) > 2400:
            problems.append(f"booker log silent for {int(age(P.booker_log) // 60)} min")
        lines = tail(P.booker_log, 200)
        last_ok = max([i for i, ln in enumerate(lines) if "login status: Y" in ln or "LOGIN OK" in ln], default=-1)
        if any("login status: N" in ln for ln in lines[last_ok + 1:]):
            problems.append("booker saw login N")
        if self.use_keepalive:
            if self.keepalive is None or self.keepalive.poll() is not None:
                problems.append("keepalive not running")
            if age(P.keepalive_log) > 1500:
                problems.append(f"keepalive silent for {int(age(P.keepalive_log) // 60)} min")
            last = (tail(P.keepalive_log, 1) or [""])[-1]
            if last and "loginYn=Y" not in last:
                problems.append(f"last keepalive not OK: {last[:80]}")
        if check_net:
            try:
                with urllib.request.urlopen("https://www.megabox.co.kr/", timeout=10) as r:
                    if r.status != 200:
                        problems.append(f"megabox.co.kr HTTP {r.status}")
            except Exception as e:  # noqa: BLE001
                problems.append(f"megabox.co.kr unreachable: {type(e).__name__}")
        write_json_atomic(P.health, {"checked": _now(), "problems": problems}, private=False)
        sig = hashlib.md5("|".join(problems).encode()).hexdigest()[:8] if problems else None
        if problems and sig != self.st.get("health_sig"):
            self.walert("Megabox booker: check needed", "\n".join(problems), emergency=False)
        self.save(problems=problems, health_sig=sig, last_health=_now())
        return problems

    def _health_loop(self):
        while not self.stop_evt.wait(self.health_interval):
            try:
                self.health_check()
            except Exception as e:  # noqa: BLE001
                log(f"health check error: {e}")

    # --------------------------------------------------------------- main --
    def run(self) -> int:
        ensure_state_dir()
        lock = FileLock(P.lock)
        if not lock.acquire():
            log(f"another supervisor holds {P.lock} - exiting")
            return 1
        old_handlers = self._install_signals()
        try:
            m = blocking_marker()
            if m:
                log(f"refusing to start: {m.name} exists ({m.read_text(encoding='utf-8')[:200].strip()})")
                self.save(state=f"refused: {m.name}")
                return 0
            pid = booker_running()
            if pid:
                log(f"a booker is already running (pid {pid}) - not starting another one")
                self.save(state=f"a booker is already running (pid {pid})")
                return 1
            P.disarm.unlink(missing_ok=True)
            threads = []
            if self.use_keepalive:
                threads.append(threading.Thread(target=self._keepalive_loop, daemon=True))
            if self.health_interval:
                threads.append(threading.Thread(target=self._health_loop, daemon=True))
            for t in threads:
                t.start()
            rc = self._loop()
            return rc
        finally:
            self.stop_evt.set()
            for p in (self.keepalive,):
                if p and p.poll() is None:
                    _terminate(p)
            P.disarm.unlink(missing_ok=True)
            self.save(state=self.st["state"] if self.st["state"] != "armed" else "stopped", booker_pid=None)
            lock.release()
            for sg, h in old_handlers.items():
                try:
                    signal.signal(sg, h)
                except (ValueError, OSError):
                    pass

    def _wait_booker(self):
        """Wait for the booker; honour a disarm request unless a hold/payment is in progress."""
        deferred = False
        while True:
            rc = self.booker.poll()
            if rc is not None:
                return rc
            if self.disarm_requested():
                busy = P.paying.exists() or rescue_active()
                if busy and self.stop_signal is not None:
                    self._leave_running("a payment is in progress" if P.paying.exists() else "a rescue (hold) is active")
                    return "left"
                if busy:
                    if not deferred:
                        log("disarm requested but a hold/payment is in progress - not killing the booker "
                            "(use the rescue commands: release / quit)")
                        deferred = True
                else:
                    log("disarm requested - stopping the booker")
                    _terminate(self.booker)
                    return None
            time.sleep(0.5)

    def _loop(self) -> int:
        retries: list[float] = []
        rc3_alerted, first_rc7 = False, None
        while True:
            m = blocking_marker()
            if m:
                log(f"{m.name} exists - not booking again")
                self.save(state=f"done: {m.name}")
                return 0
            if self.disarm_requested():
                self.save(state="disarmed" if self.stop_signal is None else f"stopped ({self.stop_signal})")
                log("disarmed")
                return 0
            log("--- booker armed ---")
            self.booker = self._spawn(self.booker_cmd, P.booker_log)
            self.save(state="armed", booker_pid=self.booker.pid)
            rc = self._wait_booker()
            self.booker._mb_log.close()
            if rc == "left":
                self.save(state="stopped (booker left running: hold/payment in progress)")
                return 0
            if rc is None:
                self.save(state="disarmed" if self.stop_signal is None else f"stopped ({self.stop_signal})",
                          booker_pid=None)
                return 0
            self.st["history"] = (self.st["history"] + [{"rc": rc, "at": _now()}])[-50:]
            self.save(booker_pid=None)
            log(f"booker exited rc={rc}")
            if rc != 3:
                rc3_alerted = False
            if rc in (0, 8, 9):
                why = {0: "rc=0 success", 8: "rc=8 hold expired in rescue", 9: "rc=9 operator quit"}[rc]
                self.mark(P.done, why)
                self.save(state=f"done: {why}")
                return 0
            if P.paying.exists():
                self.walert("Megabox: PAYMENT MAY HAVE HAPPENED",
                            f"PAYMENT MAY HAVE HAPPENED - check 예매내역. Booker exited rc={rc} after the pay "
                            "click; it will NOT retry.")
                self.mark(P.done, f"rc={rc} after pay click")
                self.save(state="done: paying marker")
                return 0
            if rc == 10:
                pid = booker_running()
                why = f"a booker is already running (pid {pid})" if pid else "refused (marker)"
                log(why)
                self.save(state=why)
                return 0
            if rc == 11:
                self.walert("Megabox booker: config problem", " | ".join(tail(P.booker_log, 3)), emergency=False)
                self.save(state="stopped: config problem (see booker.log)")
                return 11
            if rc == 2:
                self.sleep(1)
            elif rc == 3:
                if not rc3_alerted:
                    self.walert("Megabox booker: NOT LOGGED IN",
                                "Booker exit 3 (session lost). Log in again; retrying every 60 s.", emergency=False)
                    rc3_alerted = True
                self.sleep(60)
            elif rc == 7:
                now = time.time()
                first_rc7 = first_rc7 or now
                if now - first_rc7 >= self.rc7_limit:
                    self.walert("Megabox: sold out / nothing bookable",
                                f"Nothing bookable for {int(self.rc7_limit // 60)} min. Booker stopped "
                                f"(delete {P.stopped.name} to re-arm).")
                    self.mark(P.stopped, "rc=7 nothing bookable")
                    self.save(state="stopped: nothing bookable")
                    return 7
                self.sleep(3)
            else:
                now = time.time()
                retries = [t for t in retries if now - t < self.budget_window]
                if len(retries) >= self.retry_budget:
                    self.walert("Megabox booker STOPPED",
                                f"rc={rc}; {self.retry_budget} retries used up. Stopped (delete "
                                f"{P.stopped.name} to re-arm). Last log: " + " | ".join(tail(P.booker_log, 5)))
                    self.mark(P.stopped, f"rc={rc} retry budget exhausted")
                    self.save(state="stopped: retry budget")
                    return rc
                retries.append(now)
                self.walert(f"Megabox booker FAILED rc={rc} (retrying)", " | ".join(tail(P.booker_log, 5)))
                self.sleep(5)


def _terminate(p):
    try:
        p.terminate()
        p.wait(timeout=10)
    except Exception:
        try:
            p.kill()
        except Exception:
            pass


def _now():
    return datetime.now().isoformat(timespec="seconds")


def request_disarm():
    P.disarm.parent.mkdir(parents=True, exist_ok=True)
    P.disarm.write_text(_now() + "\n", encoding="utf-8")


def spawn_detached(config_path) -> int:
    """Start `megabooker arm` in the background (used by the GUI). Returns its pid."""
    ensure_state_dir()
    cmd = [sys.executable, "-u", "-m", "megabooker", "--config", str(config_path), "--state", str(P.state_dir), "arm"]
    fh = open(P.supervisor_log, "a", encoding="utf-8")
    kw = popen_kw()
    kw["env"] = child_env()
    if IS_WINDOWS:
        kw["creationflags"] |= getattr(subprocess, "DETACHED_PROCESS", 0)
    p = subprocess.Popen(cmd, stdout=fh, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, **kw)
    return p.pid


def status() -> dict:
    sup = read_json(P.supervisor, {}) or {}
    return {
        "supervisor": sup,
        "running": is_locked(P.lock),
        "booker_running": booker_running(),
        "markers": {m.name: m.read_text(encoding="utf-8").strip()[:200] for m in (P.done, P.paying, P.stopped)
                    if m.exists()},
        "health": read_json(P.health),
        "last_poll": read_json(P.last_poll),
        "logged_out": P.logged_out.exists(),
        "rescue": read_json(P.rescue_status),
    }
