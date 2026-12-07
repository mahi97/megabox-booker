"""Hall geometry from a live seat-map payload (selectSeatList.do -> seatListSD01), and seat scores.

A seat is keyed by (rowNm, seatNo). Each seat belongs to a *block* = (rowNm, seatChoiGrpNm), the
aisle-separated run of buttons the site's pair-click logic works on. Inside a block, seats keep the
order of the payload list: the site renders one button per list entry, and its JS
(fn_seatGroupSplit, fn_nextObject) walks the buttons in that DOM order. (In every map seen so far
that is also left-to-right.)

Usable seat classes come from seatPolicyList: single-person classes the site treats as normal
(connExcpVal = N, choiExcpVal = N, seatPcntCnt = 1), e.g. GERN_CLS, RECLINE_CLS, TILTING_CLS.
Sofa / couple / balcony / kids / table classes have their own click rules and are never picked.
"""
from __future__ import annotations

import csv
import json
import math
from dataclasses import dataclass
from pathlib import Path

FREE_STATUS = "GERN_SELL"
WHEELCHAIR_CLASS = "DISABLED_CLS"
NORMAL_CLASS = "GERN_CLS"


@dataclass(frozen=True)
class Seat:
    row: str
    no: int
    x: float          # horizontal position in seat widths (aisles are gaps)
    y: float          # vertical position in rows (0 = front row, nearest the screen)
    block: tuple      # (rowNm, seatChoiGrpNm)
    cls: str          # seatClassCd
    dirc: int         # seatChoiDircVal (used by the odd-ticket single-seat rule)
    zone: str = "GERN_ZONE"   # seatZoneCd (zone pricing)
    crs: str = "A0"           # choiGrpVal of the class: seats of one booking must share it

    @property
    def key(self):
        return (self.row, self.no)


def label(key) -> str:
    return f"{key[0]}{key[1]}"


class Hall:
    def __init__(self, seat_list: list[dict], policy: list[dict] | None = None, name: str = "",
                 brch_no: str = "", theab_no: str = ""):
        self.name, self.brch_no, self.theab_no = name, brch_no, theab_no
        ys = sorted({float(s.get("vertCoorVal", s.get("rowNo", 0))) for s in seat_list})
        yrank = {v: i for i, v in enumerate(ys)}
        pol = {p.get("seatClassCd"): p for p in (policy or [])}
        self.seats: dict[tuple, Seat] = {}
        self.blocks: dict[tuple, list[tuple]] = {}
        for s in seat_list:
            x = float(s.get("horzCoorVal", s.get("colNo", 0))) + float(s.get("horzPosiRt") or 0)
            y = yrank[float(s.get("vertCoorVal", s.get("rowNo", 0)))]
            try:
                dirc = int(s.get("seatChoiDircVal") or 0)
            except ValueError:
                dirc = 0
            cls_ = s.get("seatClassCd") or NORMAL_CLASS
            st = Seat(s["rowNm"], int(s["seatNo"]), x, float(y),
                      (s["rowNm"], s.get("seatChoiGrpNm") or s["rowNm"]), cls_, dirc,
                      s.get("seatZoneCd") or "GERN_ZONE", (pol.get(cls_) or {}).get("choiGrpVal") or "A0")
            if st.key in self.seats:
                continue
            self.seats[st.key] = st
            self.blocks.setdefault(st.block, []).append(st.key)      # payload (= DOM) order
        self.where = {k: (b, i) for b, ks in self.blocks.items() for i, k in enumerate(ks)}
        self.rows = sorted({st.row for st in self.seats.values()},
                           key=lambda r: min(s.y for s in self.seats.values() if s.row == r))
        self.row_xs = {r: sorted(s.x for s in self.seats.values() if s.row == r) for r in self.rows}
        self.order = sorted(self.seats, key=lambda k: (self.seats[k].y, self.seats[k].x))
        self.index = {k: i for i, k in enumerate(self.order)}
        self.conn_excp = {c for c, p in pol.items() if p.get("connExcpVal") == "Y"} or {WHEELCHAIR_CLASS}
        self.dead_excp = {c for c, p in pol.items() if p.get("choiExcpVal") == "Y"} or {WHEELCHAIR_CLASS}
        self.policy = policy or []
        self.pol = pol
        self.normal_classes = {c for c, p in pol.items() if p.get("connExcpVal") == "N" and p.get("choiExcpVal") == "N"
                               and str(p.get("seatPcntCnt", 1)) == "1"} or {NORMAL_CLASS}

    def signature(self):
        """Seat set + block membership/order: two halls with equal signatures click identically."""
        return tuple(sorted((b, tuple(ks)) for b, ks in self.blocks.items()))

    # ---------------------------------------------------------- construction --
    @classmethod
    def from_payload(cls, payload: dict, **kw):
        pol = ((payload.get("seatPolicyList") or {}).get("SeatPolicyList")) or []
        info = payload.get("movieDtlInfo") or {}
        kw.setdefault("name", info.get("theabExpoNm") or "")
        kw.setdefault("brch_no", info.get("brchNo") or "")
        kw.setdefault("theab_no", info.get("theabNo") or "")
        return cls(payload.get("seatListSD01") or [], pol, **kw)

    GEOM_FIELDS = ("rowNm", "seatNo", "rowNo", "colNo", "horzCoorVal", "vertCoorVal", "horzPosiRt",
                   "seatChoiGrpNm", "seatClassCd", "seatChoiDircVal", "seatZoneCd")
    POLICY_FIELDS = ("seatClassCd", "connExcpVal", "choiExcpVal", "choiGrpVal", "pcNm", "seatPcntCnt", "zoneAdoptAt")

    @staticmethod
    def geometry_payload(payload: dict) -> dict:
        info = payload.get("movieDtlInfo") or {}
        pol = ((payload.get("seatPolicyList") or {}).get("SeatPolicyList")) or []
        return {
            "movieDtlInfo": {k: info.get(k) for k in ("brchNo", "brchNm", "theabNo", "theabExpoNm", "theabKindCd")},
            "seatPolicyList": {"SeatPolicyList": [{k: p.get(k) for k in Hall.POLICY_FIELDS} for p in pol]},
            "seatListSD01": [{**{k: s.get(k) for k in Hall.GEOM_FIELDS}, "seatStatCd": FREE_STATUS}
                             for s in payload.get("seatListSD01") or []],
        }

    @classmethod
    def load(cls, path):
        return cls.from_payload(json.loads(Path(path).read_text(encoding="utf-8")))

    # --------------------------------------------------------------- queries --
    def site_free(self, seat_list) -> set:
        """Seats the site shows as clickable-free (any class). Used for run/pair computation."""
        return {(s["rowNm"], int(s["seatNo"])) for s in seat_list
                if s.get("seatStatCd") == FREE_STATUS and (s["rowNm"], int(s["seatNo"])) in self.seats}

    def usable(self, include_wheelchair=False) -> set:
        """Seats we may pick: normal single-person classes from the policy (+ wheelchair seats if
        asked; those need a 우대 ticket on Megabox)."""
        ok = set(self.normal_classes) | ({WHEELCHAIR_CLASS} if include_wheelchair else set())
        return {k for k, s in self.seats.items() if s.cls in ok}

    def neighbours(self, key):
        b, i = self.where[key]
        ks = self.blocks[b]
        return (ks[i - 1] if i > 0 else None), (ks[i + 1] if i + 1 < len(ks) else None)

    def aisle_adjacent(self, key) -> bool:
        """True if the seat has an empty gap (aisle) or a block boundary right beside it."""
        st = self.seats[key]
        xs = self.row_xs[st.row]
        i = xs.index(st.x)
        left_gap = i > 0 and st.x - xs[i - 1] > 1.5
        right_gap = i + 1 < len(xs) and xs[i + 1] - st.x > 1.5
        return left_gap or right_gap

    def describe(self, seat_set):
        """('H10-H17 + I12-I15', '8' / '4+4'): runs in block order."""
        ss = set(map(tuple, seat_set))
        runs = []
        for b, ks in self.blocks.items():
            cur = []
            for k in ks:
                if k in ss:
                    cur.append(k)
                elif cur:
                    runs.append(cur)
                    cur = []
            if cur:
                runs.append(cur)
        runs.sort(key=lambda r: (self.seats[r[0]].y, self.seats[r[0]].x))
        lab = " + ".join(f"{label(r[0])}-{label(r[-1])}" if len(r) > 1 else label(r[0]) for r in runs)
        shape = "+".join(str(len(r)) for r in sorted(runs, key=len, reverse=True))
        return lab, shape


# -------------------------------------------------------------------- scores --
def geometry_scores(hall: Hall, ideal_x=0.5, ideal_y=0.67, x_weight=0.5, front_weight=1.3,
                    back_weight=1.0, aisle_bonus=0.5, distance_exponent=1.6, include=None) -> dict:
    """Score every seat 0..100 from the live geometry.

    Distance to an ideal point (default: horizontal centre, 2/3 of the way back), measured in seat
    widths / rows; rows in FRONT of the ideal point count front_weight per row (craning your neck is
    worse than sitting a bit far back), rows behind count back_weight. Raw = -(distance ** distance_exponent)
    + aisle_bonus for seats right beside an aisle. Linearly normalised so best = 100, worst = 0."""
    keys = list(include) if include is not None else list(hall.seats)
    xs = [hall.seats[k].x for k in hall.seats]
    ys = [hall.seats[k].y for k in hall.seats]
    x0 = min(xs) + ideal_x * (max(xs) - min(xs))
    y0 = min(ys) + ideal_y * (max(ys) - min(ys))
    raw = {}
    for k in keys:
        s = hall.seats[k]
        dx = (s.x - x0) * x_weight
        dy = (s.y - y0) * (front_weight if s.y < y0 else back_weight)
        d = math.hypot(dx, dy)
        raw[k] = -(d ** distance_exponent) + (aisle_bonus if hall.aisle_adjacent(k) else 0.0)
    lo, hi = min(raw.values()), max(raw.values())
    span = (hi - lo) or 1.0
    return {k: round(100.0 * (v - lo) / span, 2) for k, v in raw.items()}


def load_score_csv(path) -> dict:
    """CSV with header row,seat,score (one seat per line). Returns {(row, seat): score}."""
    out = {}
    with open(path, newline="", encoding="utf-8") as f:
        for i, r in enumerate(csv.DictReader(f), 2):
            try:
                out[(r["row"].strip(), int(r["seat"]))] = float(r["score"])
            except (KeyError, ValueError) as e:
                raise ValueError(f"{path}:{i}: need columns row,seat,score ({e})") from None
    return out


def save_score_csv(path, scores: dict):
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["row", "seat", "score"])
        for (r, n), v in sorted(scores.items()):
            w.writerow([r, n, v])


def seat_scores(hall: Hall, seat_cfg: dict, csv_path=None) -> tuple[dict, str]:
    """-> (scores, source). Custom CSV wins if given; seats missing from it score 0."""
    if csv_path:
        sc = load_score_csv(csv_path)
        return {k: float(sc.get(k, 0.0)) for k in hall.seats}, f"csv:{Path(csv_path).name}"
    kw = {k: seat_cfg[k] for k in ("ideal_x", "ideal_y", "x_weight", "front_weight", "back_weight", "distance_exponent",
                                 "aisle_bonus")
          if k in seat_cfg}
    return geometry_scores(hall, **kw), "geometry"


def pearson(a, b):
    n = len(a)
    ma, mb = sum(a) / n, sum(b) / n
    cov = sum((x - ma) * (y - mb) for x, y in zip(a, b))
    va = math.sqrt(sum((x - ma) ** 2 for x in a))
    vb = math.sqrt(sum((y - mb) ** 2 for y in b))
    return cov / (va * vb) if va and vb else 0.0


def spearman(a, b):
    def ranks(v):
        order = sorted(range(len(v)), key=lambda i: v[i])
        r = [0.0] * len(v)
        i = 0
        while i < len(v):
            j = i
            while j + 1 < len(v) and v[order[j + 1]] == v[order[i]]:
                j += 1
            for t in range(i, j + 1):
                r[order[t]] = (i + j) / 2
            i = j + 1
        return r
    return pearson(ranks(a), ranks(b))
