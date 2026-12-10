"""Provider registry, the default provider, config validation of `provider`, and the contract
that the Megabox adapter implements every Provider method by delegating (no network)."""
import inspect
import tomllib
from pathlib import Path

import pytest

from megabooker import config as C
from megabooker import net, providers
from megabooker.hall import Hall
from megabooker.providers.base import REQUIRED_METHODS, Provider
from megabooker.providers.megabox import MegaboxProvider

from conftest import DATA

ROOT = Path(__file__).resolve().parents[1]
GOOD = {"theater": {"name": "코엑스"}, "movie": {"title": "아바타"}, "hall": {"filter": "any"},
        "show": {"dates": ["2026-12-20"]}, "tickets": {"adult": 2}}


# ---------------------------------------------------------------- registry --
def test_registry_lists_megabox_and_default():
    assert "megabox" in providers.available()
    assert providers.DEFAULT_PROVIDER == "megabox"
    assert isinstance(providers.get(), MegaboxProvider)
    assert isinstance(providers.get("megabox"), MegaboxProvider)
    assert isinstance(providers.for_config({}), MegaboxProvider)


def test_registry_unknown_and_register(monkeypatch):
    monkeypatch.setattr(providers, "REGISTRY", dict(providers.REGISTRY))
    with pytest.raises(KeyError, match="unknown provider"):
        providers.get("cgv")
    with pytest.raises(ValueError):
        providers.register("Bad Name", "x:Y")
    with pytest.raises(ValueError):
        providers.register("cgv", "no_colon")
    providers.register("demo", "megabooker.providers.megabox:MegaboxProvider")
    assert "demo" in providers.available() and providers.provider_class("demo") is MegaboxProvider


def test_every_registered_provider_is_complete():
    for name in providers.available():
        cls = providers.provider_class(name)
        assert issubclass(cls, Provider) and not inspect.isabstract(cls), name
        assert cls.name == name


# ------------------------------------------------------------------ config --
def test_config_provider_defaults_to_megabox():
    cfg = C.from_dict(GOOD)
    assert cfg["provider"] == "megabox"
    assert C.dumps(cfg).splitlines()[2] == 'provider = "megabox"'
    assert tomllib.loads(C.dumps(cfg))["provider"] == "megabox"


def test_config_provider_validated():
    assert C.from_dict({"provider": "megabox", **GOOD})["provider"] == "megabox"
    for bad in ("cgv", "", 3, {"x": 1}):
        with pytest.raises(C.ConfigError, match="provider must be one of"):
            C.from_dict({"provider": bad, **GOOD})


def test_config_save_roundtrip(tmp_path):
    p = tmp_path / "config.toml"
    C.save({"provider": "megabox", **GOOD}, p)
    assert C.load(p)["provider"] == "megabox"
    with pytest.raises(C.ConfigError):
        C.save({"provider": "nope", **GOOD}, tmp_path / "bad.toml")
    assert not (tmp_path / "bad.toml").exists()


def test_example_config_names_the_provider():
    raw = tomllib.loads((ROOT / "config.example.toml").read_text(encoding="utf-8"))
    assert raw["provider"] == "megabox"


# ---------------------------------------------------------------- contract --
def test_megabox_adapter_implements_every_method():
    assert set(REQUIRED_METHODS) >= {"resolve_venue", "list_events", "list_sessions", "fetch_seat_map",
                                     "click_plan", "session_check", "book", "hold", "verify_payment",
                                     "pay", "release", "cancel"}
    for m in REQUIRED_METHODS:
        impl = getattr(MegaboxProvider, m)
        assert impl is not getattr(Provider, m), f"MegaboxProvider.{m} not implemented"
        assert inspect.signature(impl).parameters.keys() == inspect.signature(getattr(Provider, m)).parameters.keys(), m
    MegaboxProvider()          # instantiable: nothing abstract left


def test_megabox_discovery_delegates(monkeypatch):
    prov = MegaboxProvider()
    payload = __import__("json").loads((DATA / "hall_0028_07.json").read_text(encoding="utf-8"))
    show = {"playSchdlNo": "2612070028003", "brchNo": "0028", "rpstMovieNo": "26078700", "movieNo": "26078720",
            "playDe": "20261207", "playStartTime": "25:10", "theabExpoNm": "DOLBY CINEMA &#91;Laser&#93;"}
    monkeypatch.setattr(net, "resolve_brch_no", lambda cfg, theaters=None: ("0028", "대전신세계아트앤사이언스"))
    monkeypatch.setattr(net, "movie_list", lambda kind, q="", page=1: {"movies": [{"movie_no": "1", "title": "듄"}]})
    monkeypatch.setattr(net, "fetch_shows", lambda cfg, b, d: [show])
    seen = []
    monkeypatch.setattr(net, "fetch_seats", lambda no, b, **kw: seen.append((no, b)) or payload)
    assert prov.resolve_venue({}) == {"id": "0028", "name": "대전신세계아트앤사이언스"}
    assert prov.list_events("now", "듄") == [{"id": "1", "movie_no": "1", "title": "듄"}]
    (s,) = prov.list_sessions({}, "0028", "20261207")
    assert (s["id"], s["venue_id"], s["event_id"], s["date"], s["start"], s["hall"]) == (
        "2612070028003", "0028", "26078700", "20261207", "25:10", "DOLBY CINEMA [Laser]")
    hall, raw = prov.fetch_seat_map(s)
    assert isinstance(hall, Hall) and raw is payload and seen == [("2612070028003", "0028")]


def test_megabox_click_plan_is_the_clickrule(dolby):
    from megabooker.clickrule import click_plan
    prov = MegaboxProvider()
    free = set(dolby.seats)
    for target in ({("H", 10), ("H", 11)}, {("H", 11), ("H", 12)}):
        assert prov.click_plan(dolby, target, free) == click_plan(dolby, target, free)


def test_megabox_booking_methods_delegate(monkeypatch):
    import megabooker.booker as B
    import megabooker.login as L
    import megabooker.tools as T
    prov = MegaboxProvider()
    made = []

    class FakeBooker:
        def __init__(self, cfg, **kw):
            made.append(kw)

        def run(self):
            return 7
    monkeypatch.setattr(B, "Booker", FakeBooker)
    assert prov.book({"x": 1}, dry_run=True) == 7 and made[-1] == {"dry_run": True}
    assert prov.hold({"x": 1}, "123") == 7 and made[-1] == {"play_schdl_no": "123", "test_release": True}
    monkeypatch.setattr(T, "release_hold", lambda t: f"released {t}")
    monkeypatch.setattr(T, "cancel_booking", lambda seat, date, yes=False: 0 if yes else 4)
    monkeypatch.setattr(L, "check_session", lambda: "Y")
    assert prov.release("T1") == "released T1"
    assert prov.cancel("F19", "2026.12.20") == 4 and prov.cancel("F19", "2026.12.20", yes=True) == 0
    assert prov.session_check() == "loginYn=Y"

    class Run:
        def __init__(self, pf):
            self.pf = pf

        def pay_frame(self):
            return self.pf

        def verify_payment(self, pf, sel):
            return True, f"ok {sel['label']}"

        def auto_pay(self, sel, auto_pin=True):
            return ("paid" if auto_pin else "pin_required"), ""
    sel = {"label": "H10-H11"}
    assert prov.verify_payment(Run(object()), sel) == (True, "ok H10-H11")
    assert prov.verify_payment(Run(None), sel) == (False, "payment frame not found")
    assert prov.pay(Run(object()), sel, auto_pin=False)[0] == "pin_required"


def test_network_guard_blocks_outside_hosts():
    import os
    import socket
    if os.environ.get("MEGABOOKER_ALLOW_NETWORK") == "1":
        pytest.skip("network guard disabled")
    from conftest import NetworkBlocked
    with pytest.raises(NetworkBlocked):
        socket.create_connection(("www.megabox.co.kr", 443), timeout=1)
    with pytest.raises(NetworkBlocked):
        net.fetch_schedule_raw("0028", "20261220")
