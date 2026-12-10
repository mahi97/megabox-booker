import ipaddress
import os
import socket
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from megabooker.common import P  # noqa: E402
from megabooker.hall import Hall  # noqa: E402

DATA = Path(__file__).resolve().parent / "data"


# ---------------------------------------------------------------- offline --
# The suite must never touch the network (or Megabox): every connection to a non-loopback
# address fails loudly. The GUI tests use a local HTTP server on 127.0.0.1, which stays allowed.
# Set MEGABOOKER_ALLOW_NETWORK=1 to switch the guard off (e.g. for a manual experiment).
class NetworkBlocked(RuntimeError):
    pass


def _is_loopback(host) -> bool:
    if host in ("localhost", "", None):
        return True
    try:
        return ipaddress.ip_address(str(host).split("%")[0]).is_loopback
    except ValueError:
        return False


if os.environ.get("MEGABOOKER_ALLOW_NETWORK") != "1":
    _real_connect, _real_connect_ex = socket.socket.connect, socket.socket.connect_ex
    _real_getaddrinfo = socket.getaddrinfo

    def _check(address):
        if isinstance(address, tuple) and not _is_loopback(address[0]):
            raise NetworkBlocked(f"tests must not use the network (tried {address[0]!r})")

    def _connect(self, address):
        _check(address)
        return _real_connect(self, address)

    def _connect_ex(self, address):
        _check(address)
        return _real_connect_ex(self, address)

    def _getaddrinfo(host, *a, **k):
        if not _is_loopback(host):
            raise NetworkBlocked(f"tests must not resolve {host!r}")
        return _real_getaddrinfo(host, *a, **k)

    socket.socket.connect, socket.socket.connect_ex = _connect, _connect_ex
    socket.getaddrinfo = _getaddrinfo


@pytest.fixture
def state(tmp_path):
    """Point the state directory at a temp dir for the test."""
    old_home, old_state = P.home, P.state
    P.set_home(tmp_path, tmp_path / "state")
    (tmp_path / "state").mkdir()
    yield tmp_path / "state"
    P.home, P.state = old_home, old_state


@pytest.fixture(scope="session")
def dolby():
    """Daejeon Shinsegae DOLBY CINEMA geometry (public seat-map data, all seats free)."""
    return Hall.load(DATA / "hall_0028_07.json")


def make_hall(blocks, dirc=None, classes=None):
    """blocks: list of (row, [seat numbers]) in screen order; a new block starts a new seatChoiGrpNm.
    x positions leave a 1-seat aisle between blocks of the same row."""
    seat_list, xpos, rows = [], {}, []
    for bi, (row, nums) in enumerate(blocks):
        if row not in rows:
            rows.append(row)
        x = xpos.get(row, 1)
        for n in nums:
            seat_list.append({"rowNm": row, "seatNo": n, "horzCoorVal": x, "vertCoorVal": rows.index(row) + 1,
                              "seatChoiGrpNm": f"{row}{bi}", "seatClassCd": (classes or {}).get((row, n), "GERN_CLS"),
                              "seatChoiDircVal": str((dirc or {}).get(bi, 0)), "seatStatCd": "GERN_SELL"})
            x += 1
        xpos[row] = x + 1
    return Hall(seat_list)
