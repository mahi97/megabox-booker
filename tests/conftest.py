import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from megabooker.common import P  # noqa: E402
from megabooker.hall import Hall  # noqa: E402

DATA = Path(__file__).resolve().parent / "data"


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
