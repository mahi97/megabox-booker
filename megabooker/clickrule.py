"""Megabox's seat-click rules, reproduced from the seat page JS (fn_reSeatProc, fn_seatGroupSplit,
fn_setConnSeat, fn_nextObject, fn_seatDeadCheck) and verified live for the pair rule (122 clicks).

Runs: within one block (row + seatChoiGrpNm, in on-screen order) the buttons are split into runs
of consecutive seats that are neither sold ('finish') nor already chosen ('choice').

Pair rule (>= 2 tickets still unselected, "activeCount > 1"):
    in a run of length L, position p (1-based from the left) pairs with p+1 if p is odd and p < L,
    else with p-1. A run of length 1 selects only that seat. Seats of connExcp classes
    (wheelchair) never pull a partner.

Single-seat rule (exactly 1 ticket unselected, "activeCount == 1", fn_seatDeadCheck):
    dirc = seatChoiDircVal of the seat
      dirc == 0: selectable iff p is odd
      dirc != 0: L even -> p even;  L odd -> p odd
    then: L <= 2 -> selectable; else p in (2, L-1) -> not selectable; p in (1, L) -> selectable.
    deadExcp classes (wheelchair) are always selectable.
"""
from __future__ import annotations

from .hall import Hall


def run_of(hall: Hall, key, free: set):
    """(block keys, lo index, hi index) of the free run containing `key` (key must be free)."""
    b, i = hall.where[key]
    ks = hall.blocks[b]
    lo = i
    while lo - 1 >= 0 and ks[lo - 1] in free:
        lo -= 1
    hi = i
    while hi + 1 < len(ks) and ks[hi + 1] in free:
        hi += 1
    return ks, lo, hi


def pair_partner(hall: Hall, key, free: set):
    """Seat the site auto-selects together with `key` while >= 2 tickets remain, or None (lone)."""
    if hall.seats[key].cls in hall.conn_excp:
        return None
    ks, lo, hi = run_of(hall, key, free)
    L = hi - lo + 1
    if L <= 1:
        return None
    p = hall.where[key][1] - lo + 1
    if p % 2 == 1 and p < L:
        return ks[hall.where[key][1] + 1]
    return ks[hall.where[key][1] - 1]


def single_selectable(hall: Hall, key, free: set) -> bool:
    """Can `key` be clicked when exactly one ticket remains unselected?"""
    st = hall.seats[key]
    if st.cls in hall.dead_excp:
        return True
    ks, lo, hi = run_of(hall, key, free)
    L = hi - lo + 1
    p = hall.where[key][1] - lo + 1
    if st.dirc == 0:
        ok = p % 2 == 1
    elif L % 2 == 0:
        ok = p % 2 == 0
    else:
        ok = p % 2 == 1
    if L <= 2:
        ok = True
    else:
        if p == 2 or p == L - 1:
            ok = False
        if p == 1 or p == L:
            ok = True
    return ok


def click_effect(hall: Hall, key, free: set, remaining: int):
    """Seats selected by clicking `key` with `remaining` tickets unselected, or None if the click
    is refused. `free` = site-free seats not yet chosen."""
    if key not in free or remaining <= 0:
        return None
    if remaining >= 2:
        p = pair_partner(hall, key, free)
        return {key} if p is None else {key, p}
    return {key} if single_selectable(hall, key, free) else None


def click_plan(hall: Hall, target, site_free: set):
    """Ordered list of clicks selecting exactly `target` (|target| = ticket count), or None.
    site_free = every seat the site shows as free (including ones we would never pick)."""
    target = frozenset(map(tuple, target))
    if not target <= site_free:
        return None
    n = len(target)
    memo = {}

    def go(chosen):
        if chosen == target:
            return []
        if chosen in memo:
            return memo[chosen]
        memo[chosen] = None
        free = site_free - chosen
        remaining = n - len(chosen)
        for c in sorted(target - chosen):
            eff = click_effect(hall, c, free, remaining)
            if eff is None or not eff <= target:
                continue
            rest = go(chosen | eff)
            if rest is not None:
                memo[chosen] = [c] + rest
                return memo[chosen]
        return None

    return go(frozenset())


def expected_after(hall: Hall, clicks, site_free: set, n: int):
    """Simulate a click sequence; returns the list of chosen sets after each click."""
    chosen, out = set(), []
    for c in clicks:
        eff = click_effect(hall, tuple(c), site_free - chosen, n - len(chosen)) or set()
        chosen |= eff
        out.append(set(chosen))
    return out
