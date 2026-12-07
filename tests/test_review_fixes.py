"""Regression tests for the review findings (H1-H5, M1-M9, LOW)."""
import io
import json
import os
import signal
import sys
import threading
import time
from pathlib import Path

import pytest

from megabooker import booker as B
from megabooker import config as C
from megabooker import net
from megabooker import supervisor as S
from megabooker.common import P, child_env, log, read_json, write_json_atomic, write_status
from megabooker.hall import Hall

from conftest import DATA

STUB = str(Path(__file__).resolve().parent / "stub_booker.py")


def cfg(**over):
    raw = {"theater": {"name": "x", "brch_no": "0028"}, "movie": {"title": "듄:"}, "hall": {"filter": "dolby"},
           "show": {"dates": ["2099-12-20"]}, "tickets": {"adult": 8}}
    for k, v in over.items():
        raw[k] = {**raw.get(k, {}), **v}
    return C.from_dict(raw)


# ------------------------------------------------------------------ fakes --
class FakeFrame:
    url = "https://www.megabox.co.kr/on/oh/ohz/PayBooking/completeSeat.do"

    def __init__(self, ctx, st):
        self.ctx, self.st = ctx, st

    def evaluate(self, js, *a):
        if "joongang-display" in js:
            return "ok"
        if js is B.JS_PAYINFO:
            return {"total": f"{self.st['total']:,}", "tickets": ["성인 8"], "seat_line": None}
        if "completeYn" in js:
            return self.st["done"]
        return None

    def locator(self, sel):
        frame = self

        class L:
            def click(self, timeout=None):
                frame.ctx.pages.append(FakePopup())
        return L()


class FakePopup:
    url = "https://pg.example/auth"

    def wait_for_load_state(self, *a, **k):
        pass

    def screenshot(self, **k):
        pass

    def inner_text(self, sel):
        return "간편결제 비밀번호를 입력해 주세요"

    def is_closed(self):
        return False

    def set_viewport_size(self, size):
        pass

    def wait_for_timeout(self, ms):
        pass


class FakePage:
    url = "https://www.megabox.co.kr/booking"

    def __init__(self, frames):
        self.frames = frames

    def evaluate(self, js, *a):
        return [] if "__mbMsgs" in js else None

    def screenshot(self, **k):
        pass

    def inner_text(self, sel):
        return "예매완료 예매번호 1234-5678-9012"


class FakeCtx:
    def __init__(self):
        self.pages = []
        self.routes = []
        self.unrouted = []

    def route(self, matcher, handler):
        self.routes.append((matcher, handler))

    def unroute(self, matcher, handler):
        self.unrouted.append((matcher, handler))
        self.routes.remove((matcher, handler))


def armed_booker(monkeypatch, dolby, auto_pin):
    b = B.Booker(cfg(payment={"mode": "joongangpay", "auto_pin": auto_pin}))
    ctx = FakeCtx()
    st = {"done": False, "total": 8 * 19000}
    pf = FakeFrame(ctx, st)
    b.page, b.ctx = FakePage([pf]), ctx
    ctx.pages.append(b.page)
    payload = {"seatTicketAmtList": [{"ticketKindCd": "TKA", "ticketTypeName": "성인", "clsGernAmt": 19000}],
               "seatPolicyList": {"SeatPolicyList": [{"seatClassCd": "GERN_CLS", "pcNm": "clsGernAmt"}]}}
    b.payload = payload
    b.codes, b.tinfo, _ = B.ticket_plan(payload, b.counts)
    seats = [(r, n) for r in "HI" for n in range(12, 16)]
    sel = {"seats": seats, "_hall": dolby, "label": "x", "shape": "4+4", "clicks": []}
    calls = []

    def fake_enter(page, pin, prefix, log=None, press_ok=True):
        calls.append(pin)
        st["done"] = True
    monkeypatch.setattr("megabooker.keypad.enter_pin", fake_enter)
    monkeypatch.setattr(time, "sleep", lambda s: None)
    return b, sel, calls


# ------------------------------------------------------------------- H1 --
@pytest.mark.parametrize("auto_pin", [False, True])
def test_h1_auto_pin_setting_is_honoured(state, monkeypatch, dolby, auto_pin):
    P.pin.write_text("123456")
    b, sel, calls = armed_booker(monkeypatch, dolby, auto_pin)
    status, detail = b.pay_now(sel)
    if auto_pin:
        assert status == "paid" and calls == ["123456"]
    else:
        assert status == "pin_required" and calls == []


# ------------------------------------------------------------------- H2 --
def test_h2_stop_mode_blocks_payment_until_rescue_pay(state, monkeypatch):
    monkeypatch.setattr("megabooker.alerts.Alerter.safe", lambda self, *a, **k: True)
    b = B.Booker(cfg(payment={"mode": "stop"}))
    b.ctx = ctx = FakeCtx()
    b.install_guards(ctx)
    assert len(ctx.routes) == 1
    matcher, handler = ctx.routes[0]
    assert matcher("https://www.megabox.co.kr/on/oh/ohz/PayBooking/execBookingPayment.do")
    assert not matcher("https://www.megabox.co.kr/on/oh/ohz/PayBooking/preCompleteSeat.do")   # hold allowed
    assert b.lift_payment_block("rescue command 'pay'")
    assert ctx.unrouted == [(matcher, handler)] and ctx.routes == []
    assert b.lift_payment_block("again")            # idempotent, no second unroute
    assert len(ctx.unrouted) == 1


def test_h2_dry_run_never_lifts(state):
    b = B.Booker(cfg(), dry_run=True)
    b.ctx = ctx = FakeCtx()
    b.install_guards(ctx)
    m, _ = ctx.routes[0]
    assert m("https://x/PayBooking/preCompleteSeat.do") and m("https://x/rcptV2")
    assert not b.lift_payment_block("x") and ctx.unrouted == []


def test_h2_joongangpay_blocks_nothing(state):
    b = B.Booker(cfg(payment={"mode": "joongangpay"}))
    b.ctx = ctx = FakeCtx()
    b.install_guards(ctx)
    assert ctx.routes == []


# ------------------------------------------------------------------- H3 --
class FakeAlerter:
    def __init__(self):
        self.sent = []

    def safe(self, title, msg, emergency=True, **kw):
        self.sent.append(title)
        return True


def make_sup(state, codes):
    (state / "codes.txt").write_text("\n".join(codes))
    al = FakeAlerter()
    return S.Supervisor("c.toml", booker_cmd=[sys.executable, STUB, str(state)], keepalive=False,
                        health_interval=0, sleep=lambda s: None, alerter=al), al


@pytest.mark.skipif(os.name == "nt", reason="POSIX signal delivery")
def test_h3_sigterm_stops_booker(state):
    s, _ = make_sup(state, ["0 sleep"])
    threading.Timer(1.5, lambda: os.kill(os.getpid(), signal.SIGTERM)).start()
    t0 = time.time()
    rc = s.run()                                    # main thread: real handlers installed
    assert rc == 0 and time.time() - t0 < 20
    assert s.booker.poll() is not None              # booker terminated
    assert not P.done.exists()
    assert "stopped (SIGTERM)" in read_json(P.supervisor)["state"]


def test_h3_stop_during_rescue_leaves_booker_running(state):
    write_json_atomic(P.rescue_status, {"state": "waiting for command"})
    s, al = make_sup(state, ["8 sleep"])
    th = threading.Thread(target=lambda: setattr(s, "rc", s.run()))
    th.start()
    time.sleep(1.5)
    s.request_stop("SIGINT")
    th.join(20)
    try:
        assert not th.is_alive() and s.rc == 0
        assert s.booker.poll() is None              # still alive: the hold must not be dropped
        assert any("left running" in t for t in al.sent)
    finally:
        s.booker.kill()
        s.booker.wait()


def test_h3_running_booker_is_reported(state):
    lk = S.FileLock(P.run_lock)
    assert lk.acquire()
    try:
        assert S.booker_running() == os.getpid()
        assert S.status()["booker_running"] == os.getpid()
        s, _ = make_sup(state, ["0"])
        assert s.run() == 1
        assert "already running (pid" in read_json(P.supervisor)["state"]
        assert not (state / "calls.txt").exists()
    finally:
        lk.release()
    assert S.booker_running() is None


# ------------------------------------------------------------------- H4 --
def test_h4_log_never_raises_on_narrow_console(monkeypatch):
    raw = io.BytesIO()
    stream = io.TextIOWrapper(raw, encoding="cp1252", errors="strict")
    monkeypatch.setattr(sys, "stdout", stream)
    log("대전신세계 🎬 좌석 H12")
    stream.flush()
    assert b"?" in raw.getvalue() and b"H12" in raw.getvalue()
    monkeypatch.setattr(sys, "stdout", None)
    log("no stdout at all")


def test_h4_child_env_is_utf8():
    env = child_env()
    assert env["PYTHONUTF8"] == "1" and env["PYTHONIOENCODING"] == "utf-8"


# ------------------------------------------------------------------- H5 --
SHOWS = [{"movieNm": "듄: 파트2", "movieNo": "1", "rpstMovieNo": "100", "theabExpoNm": "DOLBY CINEMA", "theabKindCd": "DBC"},
         {"movieNm": "듄: 파트2 (더빙)", "movieNo": "2", "rpstMovieNo": "100", "theabExpoNm": "DOLBY CINEMA", "theabKindCd": "DBC"},
         {"movieNm": "듄: 메시아", "movieNo": "3", "rpstMovieNo": "300", "theabExpoNm": "DOLBY CINEMA", "theabKindCd": "DBC"}]


def test_h5_ambiguous_keyword_refused():
    c = cfg()
    with pytest.raises(net.AmbiguousMovie) as e:
        net.check_movie_unique(c, SHOWS)
    assert 'movie_no = "100"' in str(e.value) and 'movie_no = "300"' in str(e.value)
    net.check_movie_unique(c, SHOWS[:2])                       # versions of one movie: fine
    net.check_movie_unique(cfg(movie={"movie_no": "300"}), SHOWS)
    assert len(net.filter_shows(SHOWS, "", "100", None)) == 2  # rpstMovieNo pins all versions


def test_h5_booker_exits_with_config_code_and_no_alert(state, monkeypatch):
    sent = []
    monkeypatch.setattr("megabooker.alerts.Alerter.safe", lambda self, *a, **k: sent.append(a) or True)
    monkeypatch.setattr(net, "fetch_schedule_raw", lambda b, d: {"movieFormList": SHOWS})
    b = B.Booker(cfg(), poll=True)
    b.brch_no = "0028"
    with pytest.raises(B.Exit) as e:
        b.wait_for_shows()
    assert e.value.code == B.RC_CONFIG and sent == []


def test_h5_title_min_length():
    errs = C.validate_with_dir(C.merge_defaults({**_good(), "movie": {"title": "A"}}), ".")
    assert any("at least 2" in x for x in errs)


def _good():
    return {"theater": {"name": "코엑스"}, "movie": {"title": "아바타"}, "hall": {"filter": "any"},
            "show": {"dates": ["2026-12-20"]}, "tickets": {"adult": 2}}


# ------------------------------------------------------------------- M1 --
def test_m1_atomic_write_retries_and_cleans(tmp_path, monkeypatch):
    real = os.replace
    n = {"i": 0}

    def flaky(a, b):
        n["i"] += 1
        if n["i"] <= 2:
            raise PermissionError("locked")
        return real(a, b)
    monkeypatch.setattr(os, "replace", flaky)
    write_json_atomic(tmp_path / "s.json", {"a": 1})
    assert read_json(tmp_path / "s.json") == {"a": 1}
    monkeypatch.setattr(os, "replace", lambda a, b: (_ for _ in ()).throw(PermissionError("always")))
    with pytest.raises(PermissionError):
        write_json_atomic(tmp_path / "t.json", {"a": 1})
    assert not write_status(tmp_path / "t.json", {"a": 1})     # never raises
    assert [p.name for p in tmp_path.iterdir() if p.suffix == ".tmp"] == []


# ------------------------------------------------------------------- M2 --
@pytest.mark.parametrize("tickets,seats,ok", [
    (3, {"allowed_group_sizes": [2]}, False),          # 3 = 2+1 would need size 1, which is not listed
    (4, {"allowed_group_sizes": [3]}, False),
    (4, {"allowed_group_sizes": [1, 3]}, True),        # explicit 1 -> singles allowed
    (4, {"allowed_group_sizes": [1, 3], "max_singles": 0}, False),
    (5, {}, True),
    (8, {"allowed_group_sizes": [2, 3, 4, 8]}, True),
])
def test_m2_partitions_checked_at_load(tickets, seats, ok):
    d = {**_good(), "tickets": {"adult": tickets}, "seats": seats}
    errs = C.validate_with_dir(C.merge_defaults(d), ".")
    assert (not any("cannot be split" in e for e in errs)) == ok, errs


def test_m2_explicit_single_in_ranker():
    from megabooker.ranking import Prefs
    assert Prefs(count=4, sizes=[1, 3]).max_singles == 4
    assert Prefs(count=4).max_singles == 0


# ------------------------------------------------------------------- M3 --
def test_m3_usable_classes_from_policy():
    h = Hall.load(DATA / "hall_1351_08_recliner.json")
    assert {"GERN_CLS", "RECLINE_CLS", "TILTING_CLS"} <= h.normal_classes
    assert not {"2P_CLS", "COUPLE_CLS", "BALCONY_CLS", "DISABLED_CLS", "ROYAL_CLS"} & h.normal_classes
    assert len(h.usable()) == 130 and all(h.seats[k].cls == "RECLINE_CLS" for k in h.usable())
    assert len(h.usable(include_wheelchair=True)) == 134


def test_m3_mixed_choice_groups_never_combined():
    from megabooker.ranking import Prefs, Ranker
    pol = [{"seatClassCd": "GERN_CLS", "connExcpVal": "N", "choiExcpVal": "N", "seatPcntCnt": 1, "choiGrpVal": "A0"},
           {"seatClassCd": "RECLINE_CLS", "connExcpVal": "N", "choiExcpVal": "N", "seatPcntCnt": 1, "choiGrpVal": "B0"}]
    sl = [{"rowNm": "A", "seatNo": n, "horzCoorVal": n, "vertCoorVal": 1, "seatChoiGrpNm": "A1",
           "seatClassCd": "GERN_CLS" if n <= 2 else "RECLINE_CLS", "seatStatCd": "GERN_SELL"} for n in range(1, 5)]
    h = Hall(sl, pol)
    r = Ranker(h, {k: 50.0 for k in h.seats}, Prefs(count=4))
    assert r.search(set(h.seats), set(h.seats), 5) == []


# ------------------------------------------------------------------- M4 --
def test_m4_recliner_class_price():
    g = json.loads((DATA / "hall_1351_08_recliner.json").read_text(encoding="utf-8"))
    h = Hall.from_payload(g)
    codes, info, probs = B.ticket_plan(g, {"adult": 2, "youth": 1, "senior": 1})
    assert not probs
    seats = sorted(h.usable())[:4]
    total, why = B.expected_total(g, codes, info, seats, h)
    assert total == 2 * 16000 + 14000 + 9000 and why is None


def _zone_payload(adopt="Y", econ=12000):
    pol = [{"seatClassCd": "GERN_CLS", "pcNm": "clsGernAmt", "zoneAdoptAt": adopt}]
    sl = [{"rowNm": "A", "seatNo": n, "horzCoorVal": n, "vertCoorVal": 1, "seatChoiGrpNm": "A1", "seatClassCd": "GERN_CLS",
           "seatZoneCd": "ECON_ZONE" if n <= 2 else "PRIM_ZONE", "seatStatCd": "GERN_SELL"} for n in range(1, 5)]
    amt = [{"ticketKindCd": "TKA", "ticketTypeName": "성인", "clsGernAmt": 15000, "zoneEconAmt": econ, "zonePrimAmt": 18000}]
    return {"seatPolicyList": {"SeatPolicyList": pol}, "seatListSD01": sl, "seatTicketAmtList": amt}


def test_m4_zone_pricing():
    p = _zone_payload()
    h = Hall.from_payload(p)
    codes, info, _ = B.ticket_plan(p, {"adult": 2})
    assert B.expected_total(p, codes, info, [("A", 1), ("A", 2)], h) == (24000, None)
    assert B.expected_total(p, codes, info, [("A", 3), ("A", 4)], h) == (36000, None)
    total, why = B.expected_total(p, codes, info, [("A", 2), ("A", 3)], h)       # econ + prime seats
    assert total is None and "depending on the seat" in why      # which ticket sits where is unknown
    p2 = _zone_payload(adopt="N")
    assert B.expected_total(p2, codes, info, [("A", 1), ("A", 2)], Hall.from_payload(p2)) == (30000, None)


def test_m4_unverifiable_price_goes_to_rescue():
    p = _zone_payload(econ=0)
    h = Hall.from_payload(p)
    codes, info, _ = B.ticket_plan(p, {"adult": 2})
    total, why = B.expected_total(p, codes, info, [("A", 1), ("A", 2)], h)
    assert total is None and why.startswith("cannot verify price")


# ------------------------------------------------------------------- M5 --
def test_m5_block_order_follows_payload():
    sl = [{"rowNm": "A", "seatNo": n, "horzCoorVal": x, "vertCoorVal": 1, "seatChoiGrpNm": "A1",
           "seatClassCd": "GERN_CLS", "seatStatCd": "GERN_SELL"} for n, x in ((3, 3), (1, 1), (2, 2))]
    h = Hall(sl)
    assert h.blocks[("A", "A1")] == [("A", 3), ("A", 1), ("A", 2)]


def test_m5_cached_geometry_rebuilt_on_mismatch(state, dolby):
    g = json.loads((DATA / "hall_0028_07.json").read_text(encoding="utf-8"))
    hb = B.HallBook(cfg(booking={"auto_buy_top": 3}), 2)
    r1 = hb.ranker("0028", "07", g)
    assert hb.ranker("0028", "07", g) is r1                 # same geometry: reused
    g2 = json.loads(json.dumps(g))
    g2["seatListSD01"] = [s for s in g2["seatListSD01"] if not (s["rowNm"] == "A" and s["seatNo"] == 6)]
    r2 = hb.ranker("0028", "07", g2)
    assert r2 is not r1 and ("A", 6) not in r2.hall.seats


# ------------------------------------------------------------------- M6 --
def test_m6_hall_filter_mandatory_and_dolby_tight():
    d = {**_good(), "hall": {"filter": ""}}
    assert any("hall.filter is required" in e for e in C.validate_with_dir(C.merge_defaults(d), "."))
    d = {k: v for k, v in _good().items() if k != "hall"}
    assert any("hall.filter is required" in e for e in C.validate_with_dir(C.merge_defaults(d), "."))
    rx = C.hall_regex(C.merge_defaults({"hall": {"filter": "dolby"}}))
    assert rx.search("DOLBY CINEMA [Laser] DBC") and not rx.search("컴포트 3관 Dolby Atmos CFT")


# ------------------------------------------------------------------- M7 --
THEATERS = [{"brch_no": "0001", "name": "대전"}, {"brch_no": "0028", "name": "대전신세계아트앤사이언스"},
            {"brch_no": "1351", "name": "코엑스"}]


def test_m7_strict_theater_resolution():
    from megabooker.preflight import PreflightError, preflight
    c = cfg(theater={"name": "대전", "brch_no": ""})
    with pytest.raises(PreflightError, match="brch_no"):
        preflight(c, THEATERS, check_schedule=False)
    c = cfg(theater={"name": "코엑스", "brch_no": ""})
    assert preflight(c, THEATERS, check_schedule=False)["brch_no"] == "1351"
    assert c["theater"]["brch_no"] == "1351"
    assert net.match_theater("대전", THEATERS)[0]["brch_no"] == "0001"     # non-strict (search box) still finds it


def test_m7_past_dates_and_hall_listing(monkeypatch):
    from megabooker.preflight import PreflightError, preflight
    with pytest.raises(PreflightError, match="past"):
        preflight(cfg(show={"dates": ["2001-01-01"]}), THEATERS, check_schedule=False)
    monkeypatch.setattr(net, "fetch_schedule_raw", lambda b, d: {"movieFormList": SHOWS[:1] + [
        {"movieNm": "x", "movieNo": "9", "theabExpoNm": "컴포트 1관", "theabKindCd": "CFT"}]})
    r = preflight(cfg(), THEATERS)
    assert r["halls"] == {"20991220": ["DOLBY CINEMA DBC"]}
    monkeypatch.setattr(net, "fetch_schedule_raw", lambda b, d: {"movieFormList": SHOWS})
    with pytest.raises(PreflightError, match="different movies"):
        preflight(cfg(), THEATERS)


# ------------------------------------------------------------------- M8 --
def test_m8_per_hall_locks_allow_parallel_builds(state, dolby):
    g = json.loads((DATA / "hall_0028_07.json").read_text(encoding="utf-8"))
    hb = B.HallBook(cfg(booking={"auto_buy_top": 2}), 2)
    hb._hall_locks[("0028", "99")] = lk = threading.Lock()
    lk.acquire()                                          # hall 99 is "being built"
    try:
        out = {}
        t = threading.Thread(target=lambda: out.setdefault("r", hb.ranker("0028", "07", g)))
        t.start()
        t.join(30)
        assert out.get("r") is not None                   # another hall was not blocked
    finally:
        lk.release()


# ------------------------------------------------------------------- LOW --
def test_low_toml_escapes_and_control_chars(tmp_path):
    assert C._toml_value('a"b\\c\nd\x01') == '"a\\"b\\\\c\\nd\\u0001"'
    d = {**_good(), "movie": {"title": "듄\nx"}}
    assert any("control character" in e for e in C.validate_with_dir(C.merge_defaults(d), "."))
    with pytest.raises(C.ConfigError):
        C.save(d, tmp_path / "c.toml")


def test_low_login_n_only_after_last_ok(state):
    s, _ = make_sup(state, [])
    P.booker_log.write_text("2026 login status: N\n2026 login status: Y\n")
    assert "booker saw login N" not in s.health_check(check_net=False)
    P.booker_log.write_text("2026 login status: Y\n2026 login status: N\n")
    assert "booker saw login N" in s.health_check(check_net=False)


def test_low_pin_must_be_six_digits(state, tmp_path):
    from megabooker.gui.server import App
    app = App(tmp_path / "c.toml")
    assert not app.save_secrets({"pin": "1234"})["ok"]
    assert not app.save_secrets({"pin": "1234567"})["ok"]
    assert app.save_secrets({"pin": "123456"})["ok"]
    write_json_atomic(P.rescue_status, {"state": "waiting"})
    assert not app.rescue_cmd({"cmd": "pin", "pin": "12345"})["ok"]
    assert app.rescue_cmd({"cmd": "pin", "pin": "654321"})["ok"]
    assert P.rescue_cmd.read_text().strip() == "pin 654321"


def test_low_markers_checked_after_run_lock(state, monkeypatch):
    P.auth.write_text("{}")
    P.done.write_text("x")
    b = B.Booker(cfg(payment={"mode": "stop"}))
    with pytest.raises(B.Exit) as e:
        b._run()
    assert e.value.code == B.RC_REFUSED and "booker.done" in str(e.value)
    assert S.booker_running() == os.getpid()             # lock was taken first
    b._run_lock.release()


def test_alert_none_is_not_reported_as_sent(capsys, monkeypatch):
    """service=none: safe() succeeds (nothing to deliver) but never logs 'alert sent'."""
    from megabooker import alerts
    lines = []
    monkeypatch.setattr(alerts, "log", lambda m: lines.append(m))
    a = alerts.Alerter({"alerts": {"service": "none"}})
    assert a.safe("t", "m") is True
    assert not any(l.startswith("alert sent") for l in lines)
    assert any("not sent" in l for l in lines)

