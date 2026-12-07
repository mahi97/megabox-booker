from megabooker.clickrule import click_plan, pair_partner, single_selectable

from conftest import make_hall


def S(row, a, b=None):
    return {(row, n) for n in range(a, (b or a) + 1)}


def all_free(h):
    return set(h.seats)


# ---- live-verified cases (Daejeon Dolby, empty hall; centre block = seats 8..19) ----
def test_live_pair_cases(dolby):
    free = all_free(dolby)
    assert click_plan(dolby, S("H", 10, 11), free) is not None          # H10+H11 ok
    assert click_plan(dolby, S("H", 11, 12), free) is None              # H11+H12 not ok
    assert click_plan(dolby, S("H", 10, 17), free) is not None          # H10-17 ok
    assert click_plan(dolby, S("H", 11, 18), free) is None              # H11-18 not ok
    assert click_plan(dolby, S("H", 12, 15) | S("I", 12, 15), free) is not None   # 4+4 ok


def test_pair_partner_counting(dolby):
    free = all_free(dolby)
    assert pair_partner(dolby, ("H", 8), free) == ("H", 9)      # p1 -> p2
    assert pair_partner(dolby, ("H", 9), free) == ("H", 8)      # p2 -> p1
    assert pair_partner(dolby, ("H", 19), free) == ("H", 18)    # p12 (even, last)
    # sold seat H12 splits the run: H13 becomes p1 of 13..19
    f2 = free - {("H", 12)}
    assert pair_partner(dolby, ("H", 13), f2) == ("H", 14)
    # odd-length run 13..15 (H16 sold): last seat pairs backwards
    f3 = f2 - {("H", 16)}
    assert pair_partner(dolby, ("H", 15), f3) == ("H", 14)
    # run of one: lone seat
    f4 = f3 - {("H", 14)}
    assert pair_partner(dolby, ("H", 13), f4) is None


def test_sold_seat_makes_h11_18_possible(dolby):
    free = all_free(dolby) - {("H", 10)}
    plan = click_plan(dolby, S("H", 11, 18), free)
    assert plan == [("H", 11), ("H", 13), ("H", 15), ("H", 17)]


def test_aisle_blocks_never_pair(dolby):
    free = all_free(dolby)
    assert pair_partner(dolby, ("H", 7), free) == ("H", 6)      # left block 1..7 (L=7): p7 pairs back
    assert click_plan(dolby, {("H", 7), ("H", 8)}, free) is None


# ---- odd counts: fn_seatDeadCheck (activeCount == 1) ----
def test_single_rule_dirc0_full_centre_run(dolby):
    free = all_free(dolby)                        # centre block dirc 0, L = 12
    ok = {n for n in range(8, 20) if single_selectable(dolby, ("H", n), free)}
    # odd positions p1,3,5,7,9 (seats 8,10,12,14,16), p11 (L-1) excluded, p12 (=L) included
    assert ok == {8, 10, 12, 14, 16, 19}


def test_single_rule_dirc1_left_block(dolby):
    free = all_free(dolby)                        # left block seats 1..7, seatChoiDircVal 1, L = 7 (odd)
    ok = {n for n in range(1, 8) if single_selectable(dolby, ("H", n), free)}
    assert ok == {1, 3, 5, 7}                     # p6 = L-1 excluded, p2 excluded
    free2 = free - {("H", 7)}                     # L = 6 (even): even positions, minus p2 / p5, plus ends
    ok2 = {n for n in range(1, 7) if single_selectable(dolby, ("H", n), free2)}
    assert ok2 == {1, 4, 6}


def test_single_rule_short_runs():
    h = make_hall([("A", [1, 2])])
    assert single_selectable(h, ("A", 1), set(h.seats)) and single_selectable(h, ("A", 2), set(h.seats))


def test_wheelchair_dead_and_conn_exceptions():
    h = make_hall([("A", [1, 2, 3, 4])], classes={("A", 1): "DISABLED_CLS"})
    free = set(h.seats)
    assert pair_partner(h, ("A", 1), free) is None              # connExcp: no partner
    assert single_selectable(h, ("A", 1), free)                 # deadExcp: always selectable
    assert pair_partner(h, ("A", 2), free) == ("A", 1)          # but a normal seat may pull it in


def test_odd_count_plans(dolby):
    free = all_free(dolby)
    plan = click_plan(dolby, S("H", 12, 14), free)              # pair H12+H13, then single H14 (p1 of 14..19)
    assert plan is not None and len(plan) == 2
    assert click_plan(dolby, {("H", 13)}, free) is None         # count 1: H13 is p6 -> refused
    assert click_plan(dolby, {("H", 14)}, free) == [("H", 14)]
    five = S("H", 10, 14)
    assert click_plan(dolby, five, free) is not None
