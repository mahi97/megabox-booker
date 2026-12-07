"""Movie list (now showing + coming soon), movie_no pinning across formats, GUI pickers, wizard."""
import json
import re

import pytest

from megabooker import config as C
from megabooker import net

from conftest import DATA

NOW = json.loads((DATA / "movielist_ticketing.json").read_text(encoding="utf-8"))
SOON = json.loads((DATA / "movielist_comingsoon.json").read_text(encoding="utf-8"))


def test_parse_movie_list():
    r = net.parse_movie_list(NOW)
    m = {x["movie_no"]: x for x in r["movies"]}
    assert r["total"] == NOW["totCnt"]
    d = m["26078700"]
    assert d["title"] == "어벤져스: 둠스데이" and d["release"] == "2026-12-16" and d["bookable"]
    assert d["rating"] == "12세이상관람가"
    soon = net.parse_movie_list(SOON)["movies"]
    assert any(not x["bookable"] and x["status"] == "상영예정" and not x["has_schedule"] for x in soon)


def test_movie_list_request(monkeypatch):
    sent = []
    monkeypatch.setattr(net, "post_json", lambda path, body, referer=None, **k: sent.append((path, body, referer)) or SOON)
    r = net.movie_list("soon", "마우스", page=2)
    path, body, ref = sent[0]
    assert path == "/on/oh/oha/Movie/selectMovieList.do" and ref.endswith("/movie")
    assert body["pageType"] == "rfilmDe" and body["onairYn"] == "MSC02" and body["currentPage"] == "2"
    assert body["ibxMovieNmSearch"] == "마우스" and r["page"] == 2
    net.movie_list("now")
    assert sent[1][1]["pageType"] == "ticketing" and sent[1][1]["onairYn"] == "N"


def test_merge_dedupes_and_sorts():
    a = net.parse_movie_list(NOW)["movies"]
    b = net.parse_movie_list(SOON)["movies"]
    m = net.merge_movies(a, b)
    nos = [x["movie_no"] for x in m]
    assert len(nos) == len(set(nos)) and "26078700" in nos
    assert [x["release"] for x in m] == sorted(x["release"] for x in m)


ROWS = [  # schedule rows: format-specific movieNo, shared rpstMovieNo (as seen live: 26078720 -> 26078700)
    {"movieNm": "어벤져스: 둠스데이", "movieNo": "26078720", "rpstMovieNo": "26078700", "playKindNm": "2D Dolby(자막)"},
    {"movieNm": "어벤져스: 둠스데이", "movieNo": "26078701", "rpstMovieNo": "26078700", "playKindNm": "2D(자막)"},
    {"movieNm": "어벤져스: 둠스데이", "movieNo": "26078730", "rpstMovieNo": "26078700", "playKindNm": "2D Infinity Vision"},
    {"movieNm": "듄", "movieNo": "21058504", "rpstMovieNo": "21058500", "playKindNm": "2D Dolby(자막)"},
]


def test_base_movie_no_matches_every_format():
    assert len(net.filter_shows(ROWS, "", "26078700", None)) == 3
    assert len(net.filter_shows(ROWS, "", "26078720", None)) == 1         # format-specific pin: fallback
    list_nos = {m["movie_no"] for m in net.parse_movie_list(NOW)["movies"]}
    assert "21058500" in list_nos                                      # list number == schedule rpstMovieNo
    assert net.filter_shows(ROWS, "", "21058500", None)[0]["movieNo"] == "21058504"
    cfg = C.merge_defaults({"movie": {"title": "x", "movie_no": "26078700"}})
    net.check_movie_unique(cfg, net.filter_shows(ROWS, "", "26078700", None))


# ------------------------------------------------------------------ GUI --
@pytest.fixture
def app(state, monkeypatch, tmp_path):
    from megabooker.gui.server import App
    calls = []
    monkeypatch.setattr(net, "movie_list", lambda kind, q="", page=1: calls.append((kind, q)) or
                        {**net.parse_movie_list(NOW if kind == "now" else SOON), "page": page})
    from datetime import date, timedelta
    d1 = (date.today() + timedelta(days=1)).strftime("%Y%m%d")
    sched = {"movieFormDeList": [{"playDe": d1, "formAt": "Y"}],
             "movieFormList": [{"theabExpoNm": "DOLBY CINEMA [Laser]", "theabKindCd": "DBC"},
                               {"theabExpoNm": "르 리클라이너 8관&#40;마이어사운드&#41;", "theabKindCd": "RCL"}]}
    monkeypatch.setattr(net, "fetch_schedule_raw", lambda b, d: sched)
    a = App(tmp_path / "c.toml")
    a.calls, a.d1 = calls, d1
    return a


def test_gui_movies(app):
    j = app.movies("어벤")
    assert {"now", "soon"} == set(j["total"]) and app.calls == [("now", "어벤"), ("soon", "어벤")]
    assert any(m["movie_no"] == "26078700" for m in j["movies"])
    app.movies("어벤")
    assert len(app.calls) == 2                                          # cached


def test_gui_dates_and_halls(app):
    d = app.dates("0028")["dates"]
    assert len(d) == 61 and [x for x in d if x["has_shows"]][0]["date"].replace("-", "") == app.d1
    h = app.halls("0028")
    assert "dolby" in h["presets"]
    names = {x["name"]: x["filter"] for x in h["seen"]}
    assert "르 리클라이너 8관(마이어사운드)" in names
    flt = names["르 리클라이너 8관(마이어사운드)"]
    cfg = C.merge_defaults({"hall": {"filter": flt}})
    assert C.validate(cfg) == [] or all("hall.filter" not in e for e in C.validate(cfg))
    rx = C.hall_regex(cfg)
    assert rx.search(net.hall_text({"theabExpoNm": "르 리클라이너 8관&#40;마이어사운드&#41;", "theabKindCd": "RCL"}))
    assert not rx.search(net.hall_text({"theabExpoNm": "르 리클라이너 10관", "theabKindCd": "RCL"}))


# --------------------------------------------------------------- wizard --
def test_wizard_numbered_flow(state, monkeypatch, tmp_path):
    from megabooker import setup_wizard as W
    monkeypatch.setattr(net, "fetch_theaters", lambda: [{"brch_no": "0028", "name": "대전신세계아트앤사이언스"},
                                                        {"brch_no": "1351", "name": "코엑스"}])
    monkeypatch.setattr(net, "movie_list", lambda kind, q="", page=1: net.parse_movie_list(NOW if kind == "now" else SOON))
    monkeypatch.setattr(net, "fetch_schedule_raw", lambda b, d: {
        "movieFormDeList": [], "movieFormList": [{"theabExpoNm": "DOLBY CINEMA [Laser]", "theabKindCd": "DBC"}]})
    movies = net.merge_movies(net.parse_movie_list(NOW)["movies"], net.parse_movie_list(SOON)["movies"])
    idx = [m["movie_no"] for m in movies].index("26078700") + 1
    hall_idx = len(C.HALL_FILTERS) + 1                                  # first seen hall
    answers = iter(["대전신세계", "", str(idx), "2099-12-20", "done", str(hall_idx), "8,0,0",
                    "16:00", "23:00", "17:00", "1", "1"])
    monkeypatch.setattr("builtins.input", lambda prompt="": next(answers))
    p = tmp_path / "config.toml"
    assert W.wizard(p) == 0
    cfg = C.load(p)
    assert cfg["theater"]["brch_no"] == "0028" and cfg["movie"]["movie_no"] == "26078700"
    assert cfg["show"]["dates"] == ["20991220"] and cfg["tickets"]["adult"] == 8
    assert re.search(cfg["hall"]["filter"][6:], "DOLBY CINEMA [Laser] DBC")
    assert cfg["payment"]["mode"] == "stop" and cfg["alerts"]["service"] == "none"
