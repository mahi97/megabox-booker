"""Rank seat arrangements for N tickets (1..8) in any hall.

One number per arrangement (higher is better):

    value = mean seat score
            - group_penalty * (groups - 1)                  # each extra separate group
            - spread_weight * max(0, spread - min_spread)   # avg pairwise distance above the most compact shape
            - gap_weight * trapped                          # unchosen seats trapped inside a group's row span

An arrangement is any union of disjoint *segments* (consecutive free seats inside one block)
whose sizes come from the allowed group sizes, with at most `max_singles` single seats, that the
site lets you click (clickrule.click_plan). No row is forced.

Search: branch and bound over the allowed partitions, segments sorted by score sum. Every penalty
is >= 0, so value <= mean seat score, and the raw score sum of the remaining segments is a valid
upper bound. A branch is cut once its bound cannot beat the current k-th best value, so the
returned top-k is *certified* (exact up to ties), not a heuristic.
"""
from __future__ import annotations

import heapq
import itertools
import math
import threading
from dataclasses import dataclass, field

from .clickrule import click_plan
from .hall import Hall, label


@dataclass
class Prefs:
    count: int
    group_penalty: float = 0.5
    spread_weight: float = 1.0
    gap_weight: float = 1.5
    sizes: list = field(default_factory=list)      # allowed group sizes ([] = automatic)
    max_singles: int = -1                           # -1 = automatic (1 for odd counts, else 0)
    include_wheelchair: bool = False

    def __post_init__(self):
        if not 1 <= self.count <= 8:
            raise ValueError("count must be 1..8")
        self.explicit_sizes = bool(self.sizes)
        if not self.sizes:
            self.sizes = default_sizes(self.count)
        if self.max_singles < 0:
            self.max_singles = auto_max_singles(self.count, self.sizes, self.explicit_sizes)

    @classmethod
    def from_config(cls, cfg, count):
        s = cfg["seats"]
        return cls(count=count, group_penalty=float(s["group_penalty"]), spread_weight=float(s["spread_weight"]),
                   gap_weight=float(s["gap_weight"]), sizes=list(s["allowed_group_sizes"] or []),
                   max_singles=int(s["max_singles"]), include_wheelchair=bool(s["include_wheelchair"]))


def default_sizes(n: int) -> list:
    if n == 1:
        return [1]
    return list(range(2, n + 1)) + ([1] if n % 2 else [])


def auto_max_singles(n: int, sizes, explicit: bool) -> int:
    """Singles allowed: all of them if the user listed 1 explicitly, else 1 for odd counts."""
    if n == 1 or (explicit and 1 in sizes):
        return n
    return 1 if n % 2 else 0


def partitions(n: int, sizes, max_singles: int) -> list[tuple]:
    """All multisets of allowed sizes summing to n (each sorted descending)."""
    sizes = sorted(set(sizes), reverse=True)
    out = []

    def go(rem, start, cur):
        if rem == 0:
            if cur.count(1) <= max_singles:
                out.append(tuple(cur))
            return
        for i in range(start, len(sizes)):
            s = sizes[i]
            if s <= rem:
                go(rem - s, i, cur + [s])
    go(n, 0, [])
    return out


def compact_spread(n: int) -> float:
    """Mean pairwise distance of the most compact block of n seats (rows of near-equal width)."""
    if n < 2:
        return 0.0
    best = math.inf
    for r in range(1, n + 1):
        w = math.ceil(n / r)
        pts, left = [], n
        for row in range(r):
            k = min(w, left)
            left -= k
            off = (w - k) / 2
            pts += [(off + i, row) for i in range(k)]
            if left == 0:
                break
        if left:
            continue
        d = sum(math.dist(a, b) for a, b in itertools.combinations(pts, 2)) / (n * (n - 1) / 2)
        best = min(best, d)
    return best


class Ranker:
    def __init__(self, hall: Hall, scores: dict, prefs: Prefs):
        self.hall, self.scores, self.prefs = hall, scores, prefs
        self.n = prefs.count
        self.usable = hall.usable(prefs.include_wheelchair)
        self.min_spread = compact_spread(self.n)
        self.parts = partitions(self.n, prefs.sizes, prefs.max_singles)
        self.auto_index: dict = {}
        self.cache: list = []
        self.cache_complete = False
        self._lock = threading.RLock()

    # ------------------------------------------------------------- evaluate --
    def evaluate(self, seat_set) -> dict:
        h, ss = self.hall, frozenset(map(tuple, seat_set))
        n = len(ss)
        sc = [self.scores.get(k, 0.0) for k in ss]
        mean = sum(sc) / n
        groups = 0
        for k in ss:
            b, i = h.where[k]
            if i == 0 or h.blocks[b][i - 1] not in ss:
                groups += 1
        pts = [(h.seats[k].x, h.seats[k].y) for k in ss]
        spread = (sum(math.dist(a, b) for a, b in itertools.combinations(pts, 2)) / (n * (n - 1) / 2)) if n > 1 else 0.0
        trapped = 0
        rows = {}
        for k in ss:
            rows.setdefault(h.seats[k].row, []).append(h.seats[k].x)
        for r, xs in rows.items():
            lo, hi = min(xs), max(xs)
            trapped += sum(1 for x in h.row_xs[r] if lo < x < hi) - (len(xs) - 2 if len(xs) >= 2 else 0)
        p = self.prefs
        score = mean - p.group_penalty * (groups - 1)
        value = score - p.spread_weight * max(0.0, spread - self.min_spread) - p.gap_weight * trapped
        lab, shape = h.describe(ss)
        return {"seats": sorted(ss, key=lambda k: (h.seats[k].y, h.seats[k].x)), "label": lab, "shape": shape,
                "value": round(value, 4), "score": round(score, 4), "mean": round(mean, 4), "min": min(sc),
                "groups": groups, "spread": round(spread, 3), "trapped": trapped}

    # --------------------------------------------------------------- search --
    def _segments(self, avail):
        segs = {}
        need = {s for p in self.parts for s in p}
        for ks in self.hall.blocks.values():
            for s in need:
                for i in range(len(ks) - s + 1):
                    w = ks[i:i + s]
                    if all(k in avail for k in w) and len({self.hall.seats[k].crs for k in w}) == 1:
                        mask = 0
                        for k in w:
                            mask |= 1 << self.hall.index[k]
                        segs.setdefault(s, []).append((sum(self.scores.get(k, 0.0) for k in w), mask, tuple(w)))
        for s in segs:
            segs[s].sort(key=lambda t: (-t[0], t[2]))
        return segs

    def search(self, available, site_free, k: int, click: bool = True) -> list[dict]:
        """Certified top-k arrangements by value from `available` (seats we may pick); the click
        rule is evaluated against `site_free` (all seats the site shows free)."""
        avail = set(available) & self.usable
        site_free = set(site_free)
        if k <= 0 or len(avail) < self.n:
            return []
        segs = self._segments(avail)
        pre = {s: list(itertools.accumulate((t[0] for t in lst), initial=0.0)) for s, lst in segs.items()}
        heap: list = []            # (value, -seq, frozenset, cand)
        inheap, rejected = set(), set()
        seq = itertools.count()
        n, eps = self.n, 1e-9

        def kth():
            return heap[0][0] if len(heap) >= k else -math.inf

        def leaf(keys):
            fs = frozenset(keys)
            if fs in inheap or fs in rejected:
                return
            if len({self.hall.seats[k].crs for k in fs}) != 1:     # site: one choiGrpVal per booking
                rejected.add(fs)
                return
            cand = self.evaluate(fs)
            if len(heap) >= k and cand["value"] <= heap[0][0]:
                return
            if click:
                plan = click_plan(self.hall, fs, site_free)
                if plan is None:
                    rejected.add(fs)
                    return
                cand["clicks"] = plan
            item = (cand["value"], -next(seq), fs, cand)
            if len(heap) < k:
                heapq.heappush(heap, item)
            else:
                old = heapq.heapreplace(heap, item)
                inheap.discard(old[2])
            inheap.add(fs)

        for part in self.parts:
            if any(len(segs.get(s, [])) < part.count(s) for s in set(part)):
                continue
            sizes = list(part)
            D = len(sizes)
            same_after = [sum(1 for t in sizes[d + 1:] if t == sizes[d]) for d in range(D)]
            other_best = []
            for d in range(D):
                later = [t for t in sizes[d + 1:] if t != sizes[d]]
                other_best.append(sum(pre[t][later.count(t)] for t in set(later)))

            def dfs(d, used, total, keys, start):
                s = sizes[d]
                lst, pr = segs[s], pre[s]
                r = same_after[d]
                i0 = start if d > 0 and sizes[d - 1] == s else 0
                for i in range(i0, len(lst) - r):
                    ssum, mask, w = lst[i]
                    rest = pr[i + 1 + r] - pr[i + 1] + other_best[d]
                    if total + ssum + rest < n * kth() - eps:
                        break
                    if used & mask:
                        continue
                    if d + 1 == D:
                        leaf(keys + w)
                    else:
                        dfs(d + 1, used | mask, total + ssum, keys + w, i + 1)
            dfs(0, 0, 0.0, (), 0)

        out = [it[3] for it in heap]
        out.sort(key=self.sort_key)
        return out

    @staticmethod
    def sort_key(c):
        return (-c["value"], -c["score"], -c["min"], c["label"])

    # ------------------------------------------------------ empty-hall cache --
    def precompute(self, auto_buy_top: int = 60, cache_depth: int = 2000):
        """Empty-hall work done once at startup, off the critical path:
        * auto_index: the top `auto_buy_top` clickable arrangements (= the ranking page);
        * cache: top `cache_depth` by value ignoring the click rule (the live search walks it)."""
        with self._lock:
            everything = set(self.hall.seats)
            top = self.search(self.usable, everything, auto_buy_top, click=True) if auto_buy_top else []
            self.auto_index = {frozenset(c["seats"]): i + 1 for i, c in enumerate(top)}
            self.auto_list = top
            self.cache = self.search(self.usable, everything, cache_depth, click=False)
            self.cache_complete = len(self.cache) < cache_depth
            return len(top), len(self.cache)

    def best(self, site_free, k: int) -> list[dict]:
        """Live top-k for the current seat map: walk the empty-hall cache (value order); fall back
        to a full search if the cache cannot certify k results."""
        site_free = set(site_free)
        avail = site_free & self.usable
        out = []
        for c in self.cache:
            fs = frozenset(c["seats"])
            if fs <= avail:
                plan = click_plan(self.hall, fs, site_free)
                if plan is not None:
                    out.append({**c, "clicks": plan})
                    if len(out) >= k:
                        return out
        if self.cache_complete and self.cache:
            return out
        return self.search(avail, site_free, k, click=True)

    def top_rank(self, cand):
        return self.auto_index.get(frozenset(map(tuple, cand["seats"])))

    def order_for_user(self, cands):
        """Arrangements on the ranking page (top N) first in page order, then the rest."""
        keyed = [(self.top_rank(c), i, c) for i, c in enumerate(cands)]
        keyed.sort(key=lambda t: (t[0] is None, t[0] or 0, t[1]))
        return [c for _, _, c in keyed]


def labels(seats) -> str:
    return " ".join(label(tuple(s)) for s in seats)
