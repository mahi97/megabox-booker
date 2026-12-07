import itertools
import math
import random

import pytest

from megabooker.clickrule import click_plan
from megabooker.ranking import Prefs, Ranker, compact_spread, default_sizes, partitions

from conftest import make_hall


def min_singles(L, sizes):
    best = [0] + [math.inf] * L
    for i in range(1, L + 1):
        for s in sizes:
            if s <= i and best[i - s] + (s == 1) < best[i]:
                best[i] = best[i - s] + (s == 1)
    return best[L]


def runs(h, ss):
    out = []
    for ks in h.blocks.values():
        cur = 0
        for k in ks:
            if k in ss:
                cur += 1
            elif cur:
                out.append(cur)
                cur = 0
        if cur:
            out.append(cur)
    return out


def brute(r, avail, site_free, k):
    h, p = r.hall, r.prefs
    res = []
    for comb in itertools.combinations(sorted(avail & r.usable), r.n):
        ss = frozenset(comb)
        ms = sum(min_singles(L, p.sizes) for L in runs(h, ss))
        if ms > p.max_singles:
            continue
        if click_plan(h, ss, site_free) is None:
            continue
        res.append(r.evaluate(ss)["value"])
    res.sort(reverse=True)
    return res[:k]


def small_hall(rng):
    blocks = [("A", [1, 2, 3]), ("A", [4, 5, 6, 7, 8]), ("B", [1, 2, 3, 4]), ("B", [5, 6, 7])]
    dirc = {i: rng.choice([0, 1]) for i in range(len(blocks))}
    return make_hall(blocks, dirc=dirc, classes={("B", 7): "DISABLED_CLS"})


@pytest.mark.parametrize("n", range(1, 9))
def test_certified_matches_brute_force(n):
    rng = random.Random(1000 + n)
    for trial in range(6):
        h = small_hall(rng)
        scores = {k: float(rng.randint(30, 100)) for k in h.seats}
        free = {k for k in h.seats if rng.random() < 0.85}
        sizes = rng.choice([[], [2, 3, 4], [1, 2, 3, 4, 5, 6, 7, 8], [2, 4]])
        if sizes and not partitions(n, sizes, Prefs(count=n, sizes=sizes).max_singles):
            sizes = []
        prefs = Prefs(count=n, sizes=sizes, group_penalty=rng.choice([0, 0.5, 2]),
                      spread_weight=rng.choice([0, 1, 3]), gap_weight=rng.choice([0, 1.5]))
        r = Ranker(h, scores, prefs)
        k = rng.choice([1, 3, 10])
        got = [c["value"] for c in r.search(free, free, k)]
        want = brute(r, free, free, k)
        assert got == want, (n, trial, sizes, got, want)
        for c in r.search(free, free, k):
            assert len(c["seats"]) == n and set(c["seats"]) <= free
            assert ("B", 7) not in c["seats"]                       # wheelchair excluded by default
            assert click_plan(h, c["seats"], free) == c["clicks"]


def test_live_walk_equals_full_search(dolby):
    from megabooker.hall import geometry_scores
    rng = random.Random(7)
    r = Ranker(dolby, geometry_scores(dolby), Prefs(count=4))
    r.precompute(20, cache_depth=300)
    for _ in range(5):
        free = {k for k in dolby.seats if rng.random() < 0.5}
        a = [c["value"] for c in r.best(free, 10)]
        b = [c["value"] for c in r.search(free & r.usable, free, 10)]
        assert a == b


def test_partitions_and_defaults():
    assert sorted(partitions(8, [2, 3, 4, 8], 0)) == sorted([(8,), (4, 4), (4, 2, 2), (3, 3, 2), (2, 2, 2, 2)])
    assert default_sizes(1) == [1]
    assert 1 in default_sizes(5) and 1 not in default_sizes(6)
    assert Prefs(count=5).max_singles == 1 and Prefs(count=6).max_singles == 0
    assert compact_spread(2) == 1.0 and abs(compact_spread(4) - 1.138) < 0.001
    assert compact_spread(8) < 1.71                              # 3+3+2 stacked beats 4+4


def test_dolby_top_choice_with_user_csv(dolby):
    from megabooker.common import DATA_DIR
    from megabooker.hall import load_score_csv
    sc = load_score_csv(DATA_DIR / "halls" / "0028_07_dolby_example.csv")
    r = Ranker(dolby, sc, Prefs(count=8, sizes=[2, 3, 4, 8]))
    r.precompute(10, cache_depth=0)
    assert r.auto_list[0]["label"] == "H12-H15 + I12-I15"
    assert r.top_rank({"seats": r.auto_list[0]["seats"]}) == 1
