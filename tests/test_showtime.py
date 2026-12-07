from megabooker.common import hhmm_to_min
from megabooker.showtime import Policy, order_attempts


def pol(**kw):
    base = dict(earliest=hhmm_to_min("16:00"), latest=hhmm_to_min("23:00"), preferred_after=hhmm_to_min("17:00"),
                early_penalty=3.0, later_step=1.5, date_step=5.0, early_wait_s=120)
    base.update(kw)
    return Policy(**base)


def test_time_parsing_after_midnight():
    assert hhmm_to_min("25:35") == 25 * 60 + 35
    assert hhmm_to_min("2535") == hhmm_to_min("25:35")
    assert hhmm_to_min("07:00") == 420


def test_penalties_like_original():
    p = pol()
    pen = p.penalties(["07:00", "13:15", "16:20", "19:25", "22:30", "25:35"])
    assert pen == {"16:20": 3.0, "19:25": 0.0, "22:30": 1.5}


def test_late_window_includes_24plus():
    p = pol(latest=hhmm_to_min("26:00"), preferred_after=hhmm_to_min("22:00"))
    pen = p.penalties(["19:25", "22:30", "25:35"])
    assert pen == {"19:25": 3.0, "22:30": 0.0, "25:35": 1.5}
    assert not pol().eligible("25:35")


def test_multi_date_penalties():
    p = pol()
    shows = [{"playSchdlNo": "a", "playDe": "20261220", "playStartTime": "19:00"},
             {"playSchdlNo": "b", "playDe": "20261221", "playStartTime": "19:00"}]
    assert p.show_penalties(shows, ["20261220", "20261221"]) == {"a": 0.0, "b": 5.0}


def test_ready_rules():
    p = pol()
    s17 = [{"playStartTime": "17:30"}]
    s16 = [{"playStartTime": "16:10"}]
    assert p.ready(s17, None, 0, True)[0]
    r, first = p.ready(s16, None, 100.0, True)
    assert not r and first == 100.0
    assert p.ready(s16, first, 221.0, True)[0]
    assert p.ready(s16, None, 0, False)[0]                    # one-shot: no waiting
    assert not p.ready([{"playStartTime": "09:00"}], None, 0, True)[0]


def test_order_attempts():
    a = {"show": {"playDe": "1", "playStartTime": "19:00"}, "adjusted": 90, "candidates": [1]}
    b = {"show": {"playDe": "1", "playStartTime": "17:00"}, "adjusted": 90, "candidates": [1]}
    c = {"show": {"playDe": "1", "playStartTime": "18:00"}, "adjusted": 95, "candidates": [1]}
    assert order_attempts([a, b, c, None]) == [c, b, a]
