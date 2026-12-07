from megabooker.common import DATA_DIR
from megabooker.hall import geometry_scores, load_score_csv, pearson, save_score_csv, seat_scores, spearman

from conftest import make_hall


def test_geometry_basic_properties():
    h = make_hall([(r, list(range(1, 11))) for r in "ABCDEFGHIJ"])
    s = geometry_scores(h, aisle_bonus=0)
    assert max(s.values()) == 100 and min(s.values()) == 0
    assert s[("G", 5)] == s[("G", 6)]                           # mirror symmetry
    assert s[("G", 5)] > s[("G", 1)]                            # centre beats edge
    best_row = max("ABCDEFGHIJ", key=lambda r: s[(r, 5)])
    assert best_row in "GH"                                     # about 2/3 back
    assert s[("A", 5)] < s[("J", 5)]                            # front rows penalised harder


def test_ideal_point_moves():
    h = make_hall([(r, list(range(1, 11))) for r in "ABCDEFGHIJ"])
    s = geometry_scores(h, ideal_y=0.0, aisle_bonus=0)
    assert max(s, key=s.get)[0] == "A"


def test_dolby_correlation_with_hand_ratings(dolby):
    hand = load_score_csv(DATA_DIR / "halls" / "0028_07_dolby_example.csv")
    g = geometry_scores(dolby)
    ks = sorted(hand)
    assert pearson([g[k] for k in ks], [hand[k] for k in ks]) > 0.95
    assert spearman([g[k] for k in ks], [hand[k] for k in ks]) > 0.95
    top = sorted(g, key=g.get, reverse=True)[:4]
    assert all(k[0] in "HI" and 12 <= k[1] <= 15 for k in top)


def test_csv_overrides_geometry(dolby, tmp_path):
    p = tmp_path / "s.csv"
    save_score_csv(p, {("A", 6): 99.0})
    sc, src = seat_scores(dolby, {}, p)
    assert src.startswith("csv") and sc[("A", 6)] == 99.0 and sc[("H", 13)] == 0.0
