"""Local web UI: stdlib http.server + JSON endpoints + one static HTML page (no build step).

Security model:
  * binds 127.0.0.1 by default; the Host header must be localhost/127.0.0.1 (DNS-rebinding guard);
  * --lan binds 0.0.0.0 and requires a random token (printed once). The token is accepted in the URL
    only on the first page load, which sets an HttpOnly SameSite=Strict cookie and redirects to a
    clean URL; afterwards only the cookie (or an X-Token header) is accepted. 'pay force' is refused
    in LAN mode. --token does the same on localhost;
  * every POST needs the header 'X-Megabooker: 1' (a custom header forces a CORS preflight, which
    this server never answers, so other web pages cannot drive it);
  * secrets (PIN, Pushover keys) are write-only: they can be saved, never read back.
"""
from __future__ import annotations

import base64
import json
import re
import secrets
import subprocess
import sys
import threading
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from .. import config as C
from .. import net, supervisor
from ..common import P, child_env, ensure_state_dir, log, read_json, tail, write_private

HERE = Path(__file__).resolve().parent
RESCUE_VERBS = {"status", "extend", "retry-pin", "pay", "pay force", "release", "quit"}
MAX_TOP = 200


class App:
    """All endpoint logic, independent of HTTP (easy to test)."""

    def __init__(self, config_path: Path, lan=False):
        self.config_path = Path(config_path)
        self.lan = lan
        self._theaters = (0.0, None)
        self._cache = {}
        self._rank_cache = {}

    # ------------------------------------------------------------- spawning --
    def spawn(self, args, logfile):
        """Run `python -m megabooker <args>` detached (overridden in tests)."""
        fh = open(logfile, "a", encoding="utf-8")
        cmd = [sys.executable, "-u", "-m", "megabooker", "--config", str(self.config_path),
               "--state", str(P.state_dir)] + args
        return subprocess.Popen(cmd, stdout=fh, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                                env=child_env(), **supervisor.popen_kw()).pid

    def spawn_arm(self):
        return supervisor.spawn_detached(self.config_path)

    # ---------------------------------------------------------------- config --
    def get_config(self):
        errors = []
        if self.config_path.exists():
            try:
                cfg = C.load(self.config_path)
            except C.ConfigError as e:
                import tomllib
                try:
                    cfg = C.merge_defaults(tomllib.loads(self.config_path.read_text(encoding="utf-8")))
                except Exception:
                    cfg = C.merge_defaults({})
                errors = str(e).splitlines()[1:]
        else:
            cfg = C.merge_defaults({})
            errors = ["no config file yet"]
        cfg = {k: v for k, v in cfg.items() if not k.startswith("_")}
        return {"config": cfg, "errors": [e.strip(" -") for e in errors], "path": str(self.config_path),
                "secrets": {"pin_saved": P.pin.exists(), "pushover_saved": P.pushover.exists(),
                            "ntfy_token_saved": P.ntfy.exists()},
                "hall_filters": list(C.HALL_FILTERS), "payment_modes": list(C.PAYMENT_MODES),
                "alert_services": list(C.ALERT_SERVICES)}

    def save_config(self, body):
        cfg = body.get("config") or {}
        try:
            C.save(cfg, self.config_path)
        except C.ConfigError as e:
            return {"ok": False, "errors": [x.strip(" -") for x in str(e).splitlines()[1:]]}
        return {"ok": True, "errors": []}

    def save_secrets(self, body):
        ensure_state_dir()
        saved = []
        pin = str(body.get("pin") or "").strip()
        if pin:
            if not re.fullmatch(r"\d{6}", pin):
                return {"ok": False, "error": "PIN must be exactly 6 digits"}
            write_private(P.pin, pin)
            saved.append("pin")
        if body.get("pushover_user") and body.get("pushover_token"):
            write_private(P.pushover, json.dumps({"user": body["pushover_user"].strip(),
                                                  "token": body["pushover_token"].strip()}))
            saved.append("pushover")
        if body.get("ntfy_token"):
            write_private(P.ntfy, json.dumps({"token": body["ntfy_token"].strip()}))
            saved.append("ntfy")
        if body.get("delete_pin"):
            P.pin.unlink(missing_ok=True)
            saved.append("pin deleted")
        return {"ok": True, "saved": saved}

    # ------------------------------------------------------------- live data --
    def theaters(self, q=""):
        t, lst = self._theaters
        if lst is None or time.time() - t > 3600:
            lst = net.fetch_theaters()
            self._theaters = (time.time(), lst)
        if not q:
            return {"theaters": lst}
        hit, sugg = net.match_theater(q, lst, n=10)
        return {"match": hit, "theaters": ([hit] if hit else []) + [s for s in sugg if s != hit]}

    def schedule(self, brch_no, date=""):
        if not re.fullmatch(r"\d{4}", brch_no or ""):
            return {"error": "brch_no must be 4 digits"}
        date = C.norm_date(date) if date else time.strftime("%Y%m%d")
        m = net.fetch_schedule_raw(brch_no, date)
        shows = m.get("movieFormList") or []
        return {
            "date": date,
            "dates": [d["playDe"] for d in m.get("movieFormDeList") or [] if d.get("formAt") == "Y"],
            "movies": sorted({(x.get("movieNm"), x.get("rpstMovieNo") or x.get("movieNo")) for x in shows}),
            "halls": sorted({net.hall_text(x) for x in shows}),
            "shows": [{k: x.get(k) for k in ("playSchdlNo", "movieNm", "theabExpoNm", "playStartTime",
                                             "restSeatCnt", "totSeatCnt")} for x in shows],
        }

    def _cached(self, key, ttl, fn):
        t, v = self._cache.get(key, (0.0, None))
        if v is None or time.time() - t > ttl:
            v = fn()
            self._cache[key] = (time.time(), v)
        return v

    def movies(self, q="", kind="all", page=1):
        """Now showing + coming soon (incl. titles whose showtimes are not published yet)."""
        q = q.strip()[:40]
        kinds = ["now", "soon"] if kind == "all" else [kind]
        lists = [self._cached(("movies", k, q, page), 600, lambda k=k: net.movie_list(k, q, page)) for k in kinds]
        return {"movies": net.merge_movies(*[x["movies"] for x in lists]),
                "total": {k: x["total"] for k, x in zip(kinds, lists)}, "page": page}

    def dates(self, brch_no=""):
        """Every date from today to +60 days; those already showing at the theater are marked."""
        from datetime import date, timedelta
        today = date.today()
        on_sale = set()
        if re.fullmatch(r"\d{4}", brch_no or ""):
            m = self._cached(("sched", brch_no, today.strftime("%Y%m%d")), 300,
                             lambda: net.fetch_schedule_raw(brch_no, today.strftime("%Y%m%d")))
            on_sale = {d["playDe"] for d in m.get("movieFormDeList") or [] if d.get("formAt") == "Y"}
        out = []
        for i in range(61):
            d = (today + timedelta(days=i)).strftime("%Y%m%d")
            out.append({"date": f"{d[:4]}-{d[4:6]}-{d[6:]}", "has_shows": d in on_sale})
        return {"dates": out}

    def halls(self, brch_no):
        """Hall-filter presets plus the hall names seen at this theater in the next few days."""
        if not re.fullmatch(r"\d{4}", brch_no or ""):
            return {"error": "brch_no must be 4 digits"}
        today = time.strftime("%Y%m%d")
        m = self._cached(("sched", brch_no, today), 300, lambda: net.fetch_schedule_raw(brch_no, today))
        days = [d["playDe"] for d in m.get("movieFormDeList") or [] if d.get("formAt") == "Y"][:3] or [today]
        seen = {}
        for d in days:
            mm = m if d == today else self._cached(("sched", brch_no, d), 300, lambda d=d: net.fetch_schedule_raw(brch_no, d))
            for x in mm.get("movieFormList") or []:
                name = net.html.unescape(x.get("theabExpoNm") or "").strip()
                if name:
                    seen[name] = x.get("theabKindCd") or ""
        return {"presets": list(C.HALL_FILTERS),
                "seen": [{"name": n, "kind": k, "filter": hall_name_filter(n)} for n, k in sorted(seen.items())]}

    def rank_html(self, top=60, live=False):
        top = max(1, min(int(top), MAX_TOP))
        from ..cli import _hall_for
        from ..config import resolve_path, total_tickets
        from ..hall import Hall, seat_scores
        from ..rankpage import build_data, render_html
        from ..ranking import Prefs, Ranker
        cfg = C.load(self.config_path)
        key = (self.config_path.stat().st_mtime, top, live)
        if key in self._rank_cache:
            return self._rank_cache[key]
        payload, show = _hall_for(cfg)
        hall = Hall.from_payload(payload)
        csvp = resolve_path(cfg, cfg["seats"]["score_csv"]) if cfg["seats"]["score_csv"] else None
        scores, src = seat_scores(hall, cfg["seats"], csvp)
        r = Ranker(hall, scores, Prefs.from_config(cfg, total_tickets(cfg)))
        r.score_source = src
        if live:
            free = hall.site_free(payload.get("seatListSD01") or [])
            r.auto_list = r.search(free & r.usable, free, top)
        else:
            r.precompute(top, cache_depth=0)
        sub = f"{show.get('brchNm', '')} · {show.get('theabExpoNm', hall.name)} · " + ("live" if live else "empty hall")
        out = render_html(build_data(r, top, subtitle=sub))
        self._rank_cache = {key: out}
        return out

    # ----------------------------------------------------------------- login --
    def login_start(self, body):
        method = body.get("method", "kakao-qr")
        if method not in ("kakao-qr", "naver-qr"):
            return {"ok": False, "error": "the web UI supports kakao-qr and naver-qr; use the CLI for others"}
        st = read_json(P.login_status) or {}
        if st.get("state") in ("starting", "qr_ready") and time.time() - _mtime(P.login_status) < 330:
            return {"ok": False, "error": "a login is already in progress"}
        ensure_state_dir()
        pid = self.spawn(["login", "--method", method, "--force"], P.state_dir / "login.log")
        return {"ok": True, "pid": pid}

    def login_status(self):
        st = read_json(P.login_status) or {}
        out = {"status": st, "auth_present": P.auth.exists(), "logged_out_flag": P.logged_out.exists(),
               "qr": None, "link": None, "log": tail(P.state_dir / "login.log", 8)}
        if P.qr_png.exists() and st.get("state") == "qr_ready":
            out["qr"] = "data:image/png;base64," + base64.b64encode(P.qr_png.read_bytes()).decode()
            out["link"] = (P.qr_link.read_text(encoding="utf-8").strip() if P.qr_link.exists() else None)
        return out

    # ------------------------------------------------------------- dashboard --
    def status(self):
        s = supervisor.status()
        s["logs"] = {"booker": tail(P.booker_log, 30), "keepalive": tail(P.keepalive_log, 5),
                     "supervisor": tail(P.supervisor_log, 10)}
        s["rescue_active"] = bool(s.get("rescue")) and not s["rescue"].get("finished")
        s.pop("rescue", None)                                  # contains transNo: use /api/rescue
        s["lan"] = self.lan
        return s

    def arm(self):
        if supervisor.is_locked(P.lock):
            return {"ok": False, "error": "already armed"}
        pid = supervisor.booker_running()
        if pid:
            return {"ok": False, "error": f"a booker is already running (pid {pid})"}
        m = supervisor.blocking_marker()
        if m:
            return {"ok": False, "error": f"{m.name} exists - delete it yourself if you really want to book again"}
        try:
            C.load(self.config_path)
        except C.ConfigError as e:
            return {"ok": False, "error": str(e)}
        return {"ok": True, "pid": self.spawn_arm()}

    def disarm(self):
        supervisor.request_disarm()
        return {"ok": True}

    def test_alarm(self):
        from ..alerts import Alerter
        cfg = C.load(self.config_path)
        ok = Alerter(cfg).safe("megabooker test", "Test alarm from the web UI.", emergency=False, tries=1)
        return {"ok": ok}

    # ---------------------------------------------------------------- rescue --
    def rescue(self):
        st = read_json(P.rescue_status)
        if not st:
            return {"active": False}
        shot = None
        p = Path(st.get("last_screenshot") or "")
        if p.suffix == ".png" and p.exists() and P.state_dir in p.resolve().parents:
            shot = "data:image/png;base64," + base64.b64encode(p.read_bytes()).decode()
        safe = {k: st.get(k) for k in ("state", "reason", "seats", "show_time", "seconds_left_estimate",
                                       "popup_open", "popup_text", "last_messages", "last_result", "updated",
                                       "finished", "accepts")}
        return {"active": not st.get("finished"), "status": safe, "screenshot": shot}

    def rescue_cmd(self, body):
        cmd = str(body.get("cmd") or "").strip()
        pin = str(body.get("pin") or "").strip()
        if cmd == "pin":
            if not re.fullmatch(r"\d{6}", pin):
                return {"ok": False, "error": "PIN must be exactly 6 digits"}
            cmd_line = f"pin {pin}"
        elif cmd not in RESCUE_VERBS:
            return {"ok": False, "error": f"allowed: {sorted(RESCUE_VERBS | {'pin'})}"}
        elif cmd == "pay force" and self.lan:
            return {"ok": False, "error": "'pay force' is disabled in --lan mode (use the CLI on the machine)"}
        else:
            cmd_line = cmd
        st = read_json(P.rescue_status)
        if not st or st.get("finished"):
            return {"ok": False, "error": "no booker in rescue mode"}
        write_private(P.rescue_cmd, cmd_line + "\n")
        return {"ok": True}


def hall_name_filter(name: str) -> str:
    """hall.filter matching exactly one hall name (the filter sees '<name> <kind code>')."""
    return "regex:^" + re.escape(name) + r"(\s|$)"


def _int(v, default):
    try:
        return int(v)
    except (TypeError, ValueError):
        return default


def _mtime(p):
    try:
        return p.stat().st_mtime
    except OSError:
        return 0


def make_handler(app: App, token: str | None):
    class H(BaseHTTPRequestHandler):
        server_version = "megabooker"

        def log_message(self, fmt, *args):
            pass

        def _send(self, code, body, ctype="application/json; charset=utf-8"):
            data = body if isinstance(body, bytes) else (
                body.encode() if isinstance(body, str) else json.dumps(body, ensure_ascii=False).encode())
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("X-Frame-Options", "SAMEORIGIN")
            self.send_header("Referrer-Policy", "no-referrer")
            self.end_headers()
            self.wfile.write(data)

        def _host_ok(self):
            port = self.server.server_address[1]
            return self.headers.get("Host", "") in {f"127.0.0.1:{port}", f"localhost:{port}"}

        def _authorized(self, q):
            if not app.lan and not self._host_ok():
                return False
            if token is None:
                return True
            got = self.headers.get("X-Token") or ""
            m = re.search(r"mbtoken=([A-Za-z0-9_\-]+)", self.headers.get("Cookie", ""))
            return secrets.compare_digest(got or (m.group(1) if m else ""), token)

        def _route(self, method):
            u = urlparse(self.path)
            q = parse_qs(u.query)
            if token and method == "GET" and u.path == "/" and "token" in q:
                # first exchange: URL token -> cookie, then redirect to a URL without it
                if (app.lan or self._host_ok()) and secrets.compare_digest(q["token"][0], token):
                    self.send_response(303)
                    self.send_header("Set-Cookie", f"mbtoken={token}; HttpOnly; SameSite=Strict; Path=/")
                    self.send_header("Location", "/")
                    self.send_header("Cache-Control", "no-store")
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                return self._send(403, {"error": "bad token"})
            if not self._authorized(q):
                return self._send(403, {"error": "forbidden (token required / bad Host header)"})
            body = {}
            if method == "POST":
                if self.headers.get("X-Megabooker") != "1":
                    return self._send(403, {"error": "missing X-Megabooker header"})
                n = int(self.headers.get("Content-Length") or 0)
                if n > 64 * 1024:
                    return self._send(413, {"error": "too large"})
                try:
                    body = json.loads(self.rfile.read(n) or b"{}")
                except ValueError:
                    return self._send(400, {"error": "bad json"})
            g = lambda k, d="": (q.get(k) or [d])[0]  # noqa: E731
            routes = {
                ("GET", "/"): lambda: (200, (HERE / "index.html").read_text(encoding="utf-8"), "text/html; charset=utf-8"),
                ("GET", "/api/config"): app.get_config,
                ("POST", "/api/config"): lambda: app.save_config(body),
                ("POST", "/api/secrets"): lambda: app.save_secrets(body),
                ("GET", "/api/theaters"): lambda: app.theaters(g("q")),
                ("GET", "/api/schedule"): lambda: app.schedule(g("brch_no"), g("date")),
                ("GET", "/api/movies"): lambda: app.movies(g("q"), g("kind", "all") if g("kind", "all") in ("all", "now", "soon") else "all",
                                                           max(1, min(_int(g("page", "1"), 1), 50))),
                ("GET", "/api/dates"): lambda: app.dates(g("brch_no")),
                ("GET", "/api/halls"): lambda: app.halls(g("brch_no")),
                ("GET", "/rank.html"): lambda: (200, app.rank_html(_int(g("top", "60"), 60), g("live") == "1"),
                                                "text/html; charset=utf-8"),
                ("POST", "/api/login"): lambda: app.login_start(body),
                ("GET", "/api/login"): app.login_status,
                ("GET", "/api/status"): app.status,
                ("POST", "/api/arm"): app.arm,
                ("POST", "/api/disarm"): app.disarm,
                ("POST", "/api/test-alarm"): app.test_alarm,
                ("GET", "/api/rescue"): app.rescue,
                ("POST", "/api/rescue"): lambda: app.rescue_cmd(body),
            }
            fn = routes.get((method, u.path))
            if not fn:
                return self._send(404, {"error": "not found"})
            try:
                res = fn()
            except C.ConfigError as e:
                return self._send(400, {"error": str(e)})
            except Exception as e:  # noqa: BLE001
                return self._send(500, {"error": f"{type(e).__name__}: {e}"})
            if isinstance(res, tuple):
                code, payload, ctype = res
                return self._send(code, payload, ctype)
            return self._send(200, res)

        def do_GET(self):
            self._route("GET")

        def do_POST(self):
            self._route("POST")

    return H


def make_server(config_path, port=8765, lan=False, app=None, local_token=False):
    token = secrets.token_urlsafe(18) if (lan or local_token) else None
    app = app or App(config_path, lan=lan)
    app.lan = lan
    srv = ThreadingHTTPServer(("0.0.0.0" if lan else "127.0.0.1", port), make_handler(app, token))
    srv.daemon_threads = True
    return srv, token


def serve(config_path, port=8765, lan=False, open_browser=True, local_token=False):
    ensure_state_dir()
    srv, token = make_server(config_path, port, lan, local_token=local_token)
    url = f"http://127.0.0.1:{port}/" + (f"?token={token}" if token else "")
    if lan:
        print("LAN MODE: anyone on your network with this token can control the booker.")
        print(f"access token (shown once): {token}")
        print(f"open http://<this-computer's-LAN-IP>:{port}/?token={token}")
    log(f"web UI at {url} (Ctrl+C to stop)")
    if open_browser:
        threading.Timer(0.5, lambda: webbrowser.open(url)).start()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        srv.server_close()
    return 0
