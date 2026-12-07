"""GUI smoke test: real HTTP server on a free port, every JSON endpoint, network/spawn mocked."""
import json
import threading
import urllib.error
import urllib.request

import pytest

from megabooker import net
from megabooker.common import P, write_json_atomic
from megabooker.gui import server as G

from conftest import DATA

THEATERS = [{"brch_no": "0028", "name": "대전신세계아트앤사이언스"}, {"brch_no": "1351", "name": "코엑스"}]
SCHED = {"movieFormDeList": [{"playDe": "20261207", "formAt": "Y"}],
         "movieFormList": [{"playSchdlNo": "2612070028003", "movieNm": "듄", "movieNo": "1", "theabNo": "07",
                            "theabExpoNm": "DOLBY CINEMA [Laser]", "theabKindCd": "DBC", "playStartTime": "17:20",
                            "restSeatCnt": 300, "totSeatCnt": 313, "brchNm": "대전신세계아트앤사이언스"}]}


@pytest.fixture
def gui(state, monkeypatch, tmp_path):
    cfgp = tmp_path / "config.toml"
    hall = json.loads((DATA / "hall_0028_07.json").read_text(encoding="utf-8"))
    monkeypatch.setattr(net, "fetch_theaters", lambda: THEATERS)
    monkeypatch.setattr(net, "fetch_schedule_raw", lambda b, d: SCHED)
    monkeypatch.setattr(net, "fetch_seats", lambda no, b, **kw: hall)
    monkeypatch.setattr("megabooker.alerts.Alerter.safe", lambda self, *a, **k: True)
    app = G.App(cfgp)
    spawned = []
    app.spawn = lambda args, logfile: spawned.append(args) or 4242
    app.spawn_arm = lambda: spawned.append(["arm"]) or 4243
    srv, token = G.make_server(cfgp, port=0, app=app)
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()
    base = f"http://127.0.0.1:{srv.server_address[1]}"
    yield base, app, spawned, cfgp
    srv.shutdown()
    srv.server_close()


def call(base, path, body=None, headers=None):
    h = {"X-Megabooker": "1", **(headers or {})}
    data = None
    if body is not None:
        data = json.dumps(body).encode()
        h["Content-Type"] = "application/json"
    req = urllib.request.Request(base + path, data=data, headers=h, method="POST" if body is not None else "GET")
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            raw = r.read()
            return r.status, (json.loads(raw) if "json" in r.headers.get("Content-Type", "") else raw.decode())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read() or b"{}")


CFG = {"theater": {"name": "대전신세계아트앤사이언스", "brch_no": "0028"}, "movie": {"title": "듄", "movie_no": "1"},
       "hall": {"filter": "dolby"}, "show": {"dates": ["2026-12-07"]}, "tickets": {"adult": 4, "youth": 0, "senior": 0},
       "payment": {"mode": "stop", "auto_pin": True}}


def test_endpoints(gui):
    base, app, spawned, cfgp = gui
    st, html = call(base, "/")
    assert st == 200 and "Megabooker" in html
    st, j = call(base, "/api/config")
    assert st == 200 and j["errors"] and j["secrets"] == {"pin_saved": False, "pushover_saved": False,
                                                          "ntfy_token_saved": False}
    st, j = call(base, "/api/config", {"config": {**CFG, "tickets": {"adult": 12}}})
    assert not j["ok"] and any("1..8" in e for e in j["errors"]) and not cfgp.exists()
    st, j = call(base, "/api/config", {"config": CFG})
    assert j["ok"] and cfgp.exists()
    assert call(base, "/api/config")[1]["config"]["tickets"]["adult"] == 4
    st, j = call(base, "/api/theaters?q=" + urllib.request.quote("대전신세계"))
    assert j["match"]["brch_no"] == "0028"
    st, j = call(base, "/api/schedule?brch_no=0028&date=2026-12-07")
    assert j["dates"] == ["20261207"] and j["movies"] == [["듄", "1"]]
    st, html = call(base, "/rank.html?top=100000")
    assert st == 200 and '"rank": 200' not in html or html.count('"rank":') <= 200
    st, html = call(base, "/rank.html?top=5")
    assert st == 200 and "Top arrangements" in html and '"rank": 5' in html
    # secrets: write-only
    st, j = call(base, "/api/secrets", {"pin": "12ab"})
    assert not j["ok"]
    st, j = call(base, "/api/secrets", {"pin": "123456", "pushover_user": "u", "pushover_token": "t"})
    assert j["ok"] and P.pin.read_text() == "123456"
    st, j = call(base, "/api/config")
    assert j["secrets"]["pin_saved"] and "123456" not in json.dumps(j)
    # login
    st, j = call(base, "/api/login", {"method": "kakao-qr"})
    assert j["ok"] and spawned[-1][:3] == ["login", "--method", "kakao-qr"]
    write_json_atomic(P.login_status, {"state": "qr_ready", "note": "x"})
    P.qr_png.write_bytes(b"\x89PNG\r\n")
    P.qr_link.write_text("https://qr.kakao.com/example\n")
    st, j = call(base, "/api/login")
    assert j["qr"].startswith("data:image/png") and j["link"] == "https://qr.kakao.com/example"
    # dashboard
    st, j = call(base, "/api/status")
    assert st == 200 and j["running"] is False and "logs" in j
    st, j = call(base, "/api/arm", {})
    assert j["ok"] and spawned[-1] == ["arm"]
    st, j = call(base, "/api/disarm", {})
    assert j["ok"] and P.disarm.exists()
    st, j = call(base, "/api/test-alarm", {})
    assert j["ok"]
    # rescue
    st, j = call(base, "/api/rescue")
    assert j == {"active": False}
    st, j = call(base, "/api/rescue", {"cmd": "status"})
    assert not j["ok"]
    write_json_atomic(P.rescue_status, {"state": "waiting for command", "reason": "test", "seats": "H1",
                                        "transNo": "SECRET", "last_screenshot": str(P.state_dir / "x.png")})
    (P.state_dir / "x.png").write_bytes(b"\x89PNG\r\n")
    st, j = call(base, "/api/rescue")
    assert j["active"] and j["screenshot"].startswith("data:image/png") and "SECRET" not in json.dumps(j)
    st, j = call(base, "/api/rescue", {"cmd": "rm -rf /"})
    assert not j["ok"]
    st, j = call(base, "/api/rescue", {"cmd": "extend"})
    assert j["ok"] and P.rescue_cmd.read_text().strip() == "extend"
    P.done.write_text("x")
    st, j = call(base, "/api/arm", {})
    assert not j["ok"] and "booker.done" in j["error"]


def test_security(gui):
    base = gui[0]
    st, j = call(base, "/api/config", {"config": CFG}, headers={"X-Megabooker": ""})
    assert st == 403
    st, j = call(base, "/api/status", headers={"Host": "evil.example:80"})
    assert st == 403
    assert call(base, "/nope")[0] == 404


def _serve(app, tmp_path, **kw):
    srv, token = G.make_server(tmp_path / "c.toml", port=0, app=app, **kw)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, token, f"http://127.0.0.1:{srv.server_address[1]}"


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):
        return None


def test_lan_token_cookie_flow(state, tmp_path):
    app = G.App(tmp_path / "c.toml")
    srv, token, base = _serve(app, tmp_path, lan=True)
    try:
        assert app.lan and token and len(token) >= 20
        assert call(base, "/api/status")[0] == 403
        assert call(base, "/api/status", headers={"X-Token": "wrong"})[0] == 403
        assert call(base, f"/api/status?token={token}")[0] == 403          # never in the URL for the API
        opener = urllib.request.build_opener(NoRedirect)
        try:
            opener.open(base + f"/?token={token}")
            raise AssertionError("expected a redirect")
        except urllib.error.HTTPError as e:
            assert e.code == 303 and e.headers["Location"] == "/"
            ck = e.headers["Set-Cookie"]
            assert "HttpOnly" in ck and "SameSite=Strict" in ck
        cookie = ck.split(";")[0]
        assert call(base, "/api/status", headers={"Cookie": cookie})[0] == 200
        assert call(base, "/api/status", headers={"X-Token": token})[0] == 200
        st, j = call(base, "/api/status", headers={"Cookie": cookie})
        assert j["lan"] is True and "rescue" not in j
        write_json_atomic(P.rescue_status, {"state": "waiting"})
        st, j = call(base, "/api/rescue", {"cmd": "pay force"}, headers={"Cookie": cookie})
        assert not j["ok"] and "disabled" in j["error"]
        st, j = call(base, "/api/rescue", {"cmd": "pay"}, headers={"Cookie": cookie})
        assert j["ok"]
    finally:
        srv.shutdown()
        srv.server_close()


def test_local_token_mode(state, tmp_path):
    app = G.App(tmp_path / "c.toml")
    srv, token, base = _serve(app, tmp_path, local_token=True)
    try:
        assert token and not app.lan
        assert call(base, "/api/status")[0] == 403
        assert call(base, "/api/status", headers={"X-Token": token})[0] == 200
        assert call(base, "/api/status", headers={"X-Token": token, "Host": "evil:1"})[0] == 403
    finally:
        srv.shutdown()
        srv.server_close()
