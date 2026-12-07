from pathlib import Path

import pytest

from megabooker import config as C

ROOT = Path(__file__).resolve().parents[1]


def good():
    return {"theater": {"name": "코엑스"}, "movie": {"title": "아바타"}, "hall": {"filter": "any"},
            "show": {"dates": ["2026-12-20"]}, "tickets": {"adult": 2}}


def errs(d):
    return C.validate_with_dir(C.merge_defaults(d), ".")


def test_example_files_are_valid():
    cfg = C.load(ROOT / "config.example.toml")
    assert C.total_tickets(cfg) == 8 and cfg["show"]["dates"] == ["20261220"]
    cfg = C.load(ROOT / "examples" / "daejeon-dolby.toml")
    assert cfg["theater"]["brch_no"] == "0028"


def test_minimal_valid():
    assert errs(good()) == []


@pytest.mark.parametrize("patch,needle", [
    ({"tickets": {"adult": 9}}, "1..8"),
    ({"tickets": {"adult": 0}}, "1..8"),
    ({"tickets": {"adult": 4, "youth": 5}}, "1..8"),
    ({"tickets": {"adult": -1}}, "integer >= 0"),
    ({"theater": {"name": ""}}, "theater"),
    ({"theater": {"name": "", "brch_no": "28"}}, "4 digits"),
    ({"movie": {"title": ""}}, "movie"),
    ({"movie": {"title": "x"}}, "at least 2"),
    ({"hall": {"filter": ""}}, "hall.filter is required"),
    ({"hall": {"filter": "imaxx"}}, "hall.filter"),
    ({"hall": {"filter": "regex:("}}, "regex invalid"),
    ({"show": {"dates": []}}, "non-empty"),
    ({"show": {"dates": ["2026-13-01"]}}, "show.dates"),
    ({"show": {"dates": ["2026-12-20"], "earliest": "25:99"}}, "show.earliest"),
    ({"show": {"dates": ["2026-12-20"], "earliest": "20:00", "latest": "19:00"}}, "before"),
    ({"seats": {"allowed_group_sizes": [3]}}, "cannot be split"),
    ({"seats": {"allowed_group_sizes": [9]}}, "1..8"),
    ({"seats": {"ideal_y": 2}}, "between 0 and 1"),
    ({"payment": {"mode": "card"}}, "payment.mode"),
    ({"alerts": {"service": "ntfy"}}, "ntfy_topic"),
    ({"booking": {"poll_interval": 0.2}}, "below 1 s"),
    ({"bogus": {}}, "unknown section"),
    ({"seats": {"colour": 1}}, "unknown key"),
    ({"seats": {"score_csv": "nope.csv"}}, "not found"),
])
def test_errors_are_clear(patch, needle):
    d = good()
    for k, v in patch.items():
        d[k] = {**d.get(k, {}), **v}
    e = errs(d)
    assert any(needle in x for x in e), e


def test_save_load_roundtrip(tmp_path):
    p = tmp_path / "c.toml"
    d = good()
    d["show"]["latest"] = "25:30"
    d["seats"] = {"allowed_group_sizes": [2]}
    C.save(d, p)
    cfg = C.load(p)
    assert cfg["show"]["latest"] == "25:30" and cfg["seats"]["allowed_group_sizes"] == [2]


def test_save_refuses_invalid(tmp_path):
    p = tmp_path / "c.toml"
    with pytest.raises(C.ConfigError):
        C.save({"tickets": {"adult": 20}}, p)
    assert not p.exists()


def test_toml_syntax_error(tmp_path):
    p = tmp_path / "c.toml"
    p.write_text("[theater\nname=1")
    with pytest.raises(C.ConfigError, match="syntax"):
        C.load(p)


def test_hall_regex():
    cfg = C.merge_defaults({"hall": {"filter": "dolby"}})
    assert C.hall_regex(cfg).search("DOLBY CINEMA [Laser] DBC")
    cfg = C.merge_defaults({"hall": {"filter": "comfort"}})
    assert C.hall_regex(cfg).search("컴포트 1관 [Laser]_Screen1 CFT")
    assert not C.hall_regex(cfg).search("DOLBY CINEMA DBC")
