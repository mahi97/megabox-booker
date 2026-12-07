import sys
import threading
import time
from pathlib import Path

from megabooker import supervisor as S
from megabooker.common import P, read_json

STUB = str(Path(__file__).resolve().parent / "stub_booker.py")


class FakeAlerter:
    def __init__(self):
        self.sent = []

    def safe(self, title, msg, emergency=True, **kw):
        self.sent.append((title, emergency))
        return True


def sup(state, codes, **kw):
    (state / "codes.txt").write_text("\n".join(codes))
    al = FakeAlerter()
    s = S.Supervisor("cfg.toml", booker_cmd=[sys.executable, STUB, str(state)], keepalive=False,
                     health_interval=0, sleep=lambda s: None, alerter=al, **kw)
    return s, al


def calls(state):
    p = state / "calls.txt"
    return p.read_text().split() if p.exists() else []


def test_success_writes_done_and_never_rebooks(state):
    s, al = sup(state, ["2", "2", "0", "0"])
    assert s.run() == 0
    assert calls(state) == ["2", "2", "0"]
    assert P.done.exists()
    s2, _ = sup(state, ["0"])
    assert s2.run() == 0 and calls(state) == ["2", "2", "0"]          # refused: done marker


def test_paying_marker_stops_after_crash(state):
    s, al = sup(state, ["1 paying", "0"])
    assert s.run() == 0
    assert calls(state) == ["1", "paying"]
    assert P.done.exists() and P.paying.exists()
    assert any("PAYMENT MAY HAVE HAPPENED" in t for t, _ in al.sent)


def test_refuses_with_paying_marker(state):
    P.paying.write_text("x")
    s, _ = sup(state, ["0"])
    assert s.run() == 0 and calls(state) == []


def test_rescue_outcomes_are_final(state):
    for rc in ("8", "9"):
        P.done.unlink(missing_ok=True)
        (state / "calls.txt").unlink(missing_ok=True)
        s, _ = sup(state, [rc, "0"])
        assert s.run() == 0 and calls(state) == [rc] and P.done.exists()


def test_retry_budget(state):
    s, al = sup(state, ["1"] * 10, retry_budget=3)
    assert s.run() == 1
    assert calls(state) == ["1"] * 4
    assert P.stopped.exists() and not P.done.exists()
    assert sum("FAILED" in t for t, _ in al.sent) == 3


def test_nothing_bookable_limit(state):
    s, al = sup(state, ["7"] * 5, rc7_limit=0)
    assert s.run() == 7 and P.stopped.exists()


def test_not_logged_in_alerts_once(state):
    s, al = sup(state, ["3", "3", "3", "0"])
    assert s.run() == 0
    assert sum("NOT LOGGED IN" in t for t, _ in al.sent) == 1


def test_refused_rc10_stops(state):
    s, _ = sup(state, ["10", "0"])
    assert s.run() == 0 and calls(state) == ["10"]


def test_single_instance_lock(state):
    lk = S.FileLock(P.lock)
    assert lk.acquire()
    try:
        assert S.is_locked(P.lock)
        s, _ = sup(state, ["0"])
        assert s.run() == 1 and calls(state) == []
    finally:
        lk.release()
    assert not S.is_locked(P.lock)


def test_disarm_stops_running_booker(state):
    s, _ = sup(state, ["0 sleep"])
    t = threading.Thread(target=lambda: setattr(s, "rc", s.run()))
    t.start()
    time.sleep(1.5)
    S.request_disarm()
    t.join(20)
    assert not t.is_alive() and s.rc == 0
    assert not P.done.exists()                                       # killed, not a success
    assert read_json(P.supervisor)["state"] == "disarmed"


def test_disarm_deferred_during_rescue(state):
    from megabooker.common import write_json_atomic
    write_json_atomic(P.rescue_status, {"state": "waiting for command"})
    s, _ = sup(state, ["8 sleep"])
    t = threading.Thread(target=lambda: setattr(s, "rc", s.run()))
    t.start()
    time.sleep(1.5)
    S.request_disarm()
    time.sleep(1.5)
    assert t.is_alive()                                               # not killed during a hold
    write_json_atomic(P.rescue_status, {"state": "x", "finished": True})
    t.join(20)
    assert not t.is_alive()


def test_health_check_reports(state):
    s, al = sup(state, [])
    probs = s.health_check(check_net=False)
    assert "booker process not running" in probs
    assert read_json(P.health)["problems"] == probs
    s.health_check(check_net=False)
    assert len([t for t, _ in al.sent if "check needed" in t]) == 1  # same problems: alerted once
