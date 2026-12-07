"""The booker: poll -> plan -> enter seat map -> select -> hold -> (pay) -> rescue.

Flow (verified on the live site with the original single-hall version):
  schedule API (anonymous, polled with jitter) -> plan over every eligible show (seat maps fetched
  in parallel, hedged) -> /booking in headless Chromium with the saved login
  -> top.fn_setSmapParam(<fake schedule button>)  (runs the site's own NetFunnel waiting room)
  -> seat frame: ticket counts via the '+' buttons
  -> for each candidate: click its click plan, verify the selection after every click
     (the first click after the map loads is sometimes ignored: retried once)
  -> 다음 (a#pageNext): [invisible reCAPTCHA] -> /rcptV2 -> selectOccupSeat -> preCompleteSeat (= HOLD,
     transNo) -> prepareBooking -> payment page
  -> payment.mode = joongangpay and the arrangement is in the empty-hall top N: verify amount /
     ticket rows / seats on the payment page, write the 'paying' marker, pay, type the PIN on the
     keypad (one attempt). Anything else -> RESCUE MODE (hold kept alive, command file).

dry-run: no login, no saved state, every state-changing request (browser.HOLD_PATHS) aborted at
the network layer, never clicks 다음; stops after the seat selection.

Exit codes: 0 ok (held+paid / dry-run selected / rescue paid or released), 1 crash, 2 no showtime,
3 not logged in, 4 no candidate worked, 5 seat map never loaded, 6 reCAPTCHA suspected,
7 nothing bookable, 8 hold expired in rescue, 9 operator quit in rescue, 10 refused (done/paying marker
or another booker running), 11 config problem (ambiguous movie, dates in the past ...).
"""
from __future__ import annotations

import json
import random
import re
import threading
import time
import traceback
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime

from . import browser as br
from . import net
from .alerts import Alerter
from .clickrule import click_effect
from .common import P, ensure_state_dir, log, read_json, write_json_atomic, write_marker_durable, write_status
from .config import TICKET_TYPES, resolve_path, ticket_counts
from .hall import Hall, label, seat_scores
from .ranking import Prefs, Ranker
from .showtime import Policy, order_attempts

RC_OK, RC_CRASH, RC_NO_SHOW, RC_LOGIN, RC_NO_CAND, RC_SEATMAP, RC_CAPTCHA = 0, 1, 2, 3, 4, 5, 6
RC_NOTHING_BOOKABLE, RC_HOLD_EXPIRED, RC_RESCUE_QUIT, RC_REFUSED, RC_CONFIG = 7, 8, 9, 10, 11
RESCUE_MAX_S = 20 * 60
RESCUE_COMMANDS = ["status", "retry-pin", "pin <6 digits>", "pay", "pay force", "extend", "release", "quit"]
PIN_RE = r"\d{6}"
SELFTEST_COMMANDS = ["status", "quit"]
UNKNOWN_REASON = "PAYMENT STATUS UNKNOWN - check 예매내역 before doing anything"


def _matcher(paths):
    def m(url):
        return any(x in url for x in paths)
    return m


class Exit(Exception):
    def __init__(self, code, msg=""):
        super().__init__(msg)
        self.code = code


def timing(phase, t0, t1=None):
    log(f"TIMING {phase} {int(round(((t1 if t1 is not None else time.time()) - t0) * 1000))}")


# ===================================================================== halls --
class HallBook:
    """Hall geometry + precomputed Ranker per (brchNo, theabNo)."""

    def __init__(self, cfg, count):
        self.cfg, self.count = cfg, count
        self.rankers: dict = {}
        self._lock = threading.Lock()          # guards only the per-hall lock table
        self._hall_locks: dict = {}

    def _csv(self):
        p = self.cfg["seats"]["score_csv"]
        return resolve_path(self.cfg, p) if p else None

    def ranker(self, brch_no, theab_no, payload=None):
        """Precomputed ranker for a hall. Per-hall locks: different halls are built in parallel.
        With a live payload, a cached hall whose seats/blocks differ is rebuilt."""
        key = (brch_no, theab_no)
        with self._lock:
            lk = self._hall_locks.setdefault(key, threading.Lock())
        with lk:
            return self._ranker(brch_no, theab_no, payload)

    def _ranker(self, brch_no, theab_no, payload=None):
        key = (brch_no, theab_no)
        if key in self.rankers:
            r = self.rankers[key]
            if payload is None or Hall.from_payload(payload).signature() == r.hall.signature():
                return r
            log(f"hall {brch_no}/{theab_no}: live seat map differs from the cached geometry - rebuilding")
            del self.rankers[key]
        geo_path = P.halls / f"{brch_no}_{theab_no}.json"
        if payload is None and geo_path.exists():
            geo = read_json(geo_path)
        elif payload is not None:
            geo = Hall.geometry_payload(payload)
            try:
                write_json_atomic(geo_path, geo, private=False)
            except OSError:
                pass
        else:
            geo = None
        if geo is None:
            return None
        hall = Hall.from_payload(geo, brch_no=brch_no, theab_no=theab_no)
        scores, src = seat_scores(hall, self.cfg["seats"], self._csv())
        r = Ranker(hall, scores, Prefs.from_config(self.cfg, self.count))
        t = time.time()
        n_top, n_cache = r.precompute(self.cfg["booking"]["auto_buy_top"])
        log(f"hall {brch_no}/{theab_no} {hall.name!r}: {len(hall.seats)} seats, scores={src}, "
            f"top {n_top} + cache {n_cache} ranked in {(time.time() - t) * 1000:.0f} ms")
        r.score_source = src
        self.rankers[key] = r
        return r

    def warm(self, brch_no, dates):
        """Precompute every matching hall we can find a seat map for, so release-time work is only
        the live walk. Looks at the target dates first; only if none of them lists a matching hall
        yet (typical before the release) does it look at the branch's other on-sale dates."""
        from .config import hall_regex
        hre = hall_regex(self.cfg)
        seen = set()

        def scan(d):
            try:
                m = net.fetch_schedule_raw(brch_no, d)
            except Exception as e:  # noqa: BLE001
                log(f"warm-up schedule {d} failed: {e}")
                return {}
            for x in m.get("movieFormList") or []:
                k = x.get("theabNo")
                if k in seen or not hre.search(net.hall_text(x)):
                    continue
                seen.add(k)
                if (brch_no, k) in self.rankers:
                    continue
                try:
                    if (P.halls / f"{brch_no}_{k}.json").exists():
                        self.ranker(brch_no, k)
                    else:
                        self.ranker(brch_no, k, net.fetch_seats(x["playSchdlNo"], brch_no))
                except Exception as e:  # noqa: BLE001
                    log(f"warm-up seat map {x['playSchdlNo']} failed: {e}")
            return m

        first = {}
        for i, d in enumerate(dates):
            m = scan(d)
            first = first or m
        if not seen:
            for d in [x["playDe"] for x in first.get("movieFormDeList") or [] if x.get("formAt") == "Y"][:7]:
                if d not in dates:
                    scan(d)
                if seen:
                    break
        return len(self.rankers)


def plan_shows(halls: HallBook, policy: Policy, shows, dates, top_k, brch_no, cur=None, cur_payload=None,
               tried=frozenset(), fetch=None):
    """Best-first attempts over all eligible shows: [{show, value, adjusted, penalty, candidates}]."""
    fetch = fetch or (lambda no: net.fetch_seats(no, brch_no))
    pen = policy.show_penalties(shows, dates)
    elig = [x for x in shows if x["playSchdlNo"] in pen]

    def one(show, payload):
        r = halls.ranker(brch_no, show.get("theabNo") or (payload.get("movieDtlInfo") or {}).get("theabNo"), payload)
        free = r.hall.site_free(payload.get("seatListSD01") or [])
        cands = [c for c in r.best(free, top_k)
                 if (show["playSchdlNo"], frozenset(c["seats"])) not in tried]
        if not cands:
            return None
        v = cands[0]["value"]
        return {"show": show, "value": v, "penalty": pen[show["playSchdlNo"]],
                "adjusted": round(v - pen[show["playSchdlNo"]], 4), "candidates": cands, "ranker": r,
                "site_free": free, "payload": payload}

    out = []
    others = [x for x in elig if not cur or x["playSchdlNo"] != cur["playSchdlNo"]]
    with ThreadPoolExecutor(max_workers=8) as ex:
        futs = {ex.submit(fetch, x["playSchdlNo"]): x for x in others}
        if cur and cur["playSchdlNo"] in pen:
            out.append(one(cur, cur_payload))
        for f in as_completed(futs):
            try:
                out.append(one(futs[f], f.result()))
            except Exception as e:  # noqa: BLE001
                log(f"seat map {futs[f]['playSchdlNo']} failed: {e}")
    return order_attempts(out)


# ============================================================== page helpers --
JS_DISMISS = r"""(confirm) => {
  let n = 0;
  document.querySelectorAll('.alert-popup').forEach(p => {
    if (p.offsetParent === null && getComputedStyle(p).display === 'none') return;
    let b = confirm ? p.querySelector('.btn-group a.confirm, .btn-group .confirm, .confirm')
                    : (p.querySelector('.btn-group a.cancel, .btn-group .cancel') ||
                       p.querySelector('.btn-group a.confirm, .btn-group a, .confirm'));
    b = b || p.querySelector('.btn-layer-close');
    if (b) { $(b).trigger('click'); n++; }
  });
  document.querySelectorAll('section.modal-layer.on').forEach(l => {
    if (/login/i.test(l.id)) return;
    if (l.id === 'layer_time_delay') return;
    const b = l.querySelector('button.close-layer, .btn-modal-close');
    if (b) { $(b).trigger('click'); n++; }
  });
  return n;
}"""

JS_NETFUNNEL_PRESENT = r"""() => {
  const vis = e => { const cs = getComputedStyle(e);
                     return e.getClientRects().length > 0 && cs.display !== 'none' && cs.visibility !== 'hidden'; };
  let shown = false;
  try { shown = ((window.NetFunnel && NetFunnel.gPopup) || []).some(p => p && p._mIsShown); } catch (e) {}
  return shown || [...document.querySelectorAll('[id^=NetFunnel], #mpopup_bg, #pop_iframe')].some(vis);
}"""

JS_SET_COUNTS = r"""(want) => {
  const out = {};
  for (const [code, n] of Object.entries(want)) {
    const now = [...document.querySelectorAll('div.number > button.now')]
                  .find(b => b.getAttribute('ticketGrpCd') === code);
    if (!now) { out[code] = 'missing'; continue; }
    const up = $(now).closest('div.count').children('button.up');
    for (let i = 0; i < 12 && parseInt(now.textContent) < n; i++) up.trigger('click');
    out[code] = now.textContent.trim();
  }
  return out;
}"""

JS_SEAT_STATES = r"""(lst) => lst.map(([r, n]) => {
  const b = document.querySelector(`button.seat-condition[rowNm="${r}"][seatNo="${n}"]`);
  if (!b) return 'missing';
  if (b.classList.contains('finish')) return 'finish';
  if (b.classList.contains('impossible')) return 'impossible';
  if (b.classList.contains('choice')) return 'choice';
  return 'free';
})"""

JS_EXTEND_LAYER = r"""(click) => {
  const l = document.querySelector('#layer_time_delay');
  const b = document.querySelector('#delayFiveMin');
  if (!l || !b) return 'absent';
  const cs = getComputedStyle(l);
  const shown = l.classList.contains('on') ||
                (l.getClientRects().length > 0 && cs.display !== 'none' && cs.visibility !== 'hidden');
  if (!shown) return 'hidden';
  if (click) $(b).trigger('click');
  return 'clicked';
}"""

SEAT_LINE_RE = r"좌석\s*[:：]?\s*((?:[A-Z]\d{1,2}\s*[,·\s]\s*)*[A-Z]\d{1,2})(?![0-9])"
JS_SEAT_LINE = "(re) => ((document.body.innerText || '').match(new RegExp(re)) || [])[1] || null"
JS_PAYINFO = r"""(re) => {
  const q = s => document.querySelector(s);
  const g = [...document.querySelectorAll('.receipt .innerBox > .grayArea')][0];
  const tickets = g ? [...g.querySelectorAll('.row.data .lt')].map(e => e.innerText.trim()) : [];
  const m = (document.body.innerText || '').match(new RegExp(re));
  return {total: q('.receipt .row.total .rt span') ? q('.receipt .row.total .rt span').innerText : null,
          tickets, seat_line: m ? m[1] : null, transNo: (q('#transNo') || {}).value || null};
}"""

JS_RELEASE = """async (t) => {
    const r = await fetch('/on/oh/ohz/PayBooking/initOccupSeat.do', {method: 'POST',
        headers: {'Content-Type': 'application/json;charset=UTF-8', 'X-Requested-With': 'XMLHttpRequest'},
        body: JSON.stringify({transNo: t})});
    return [r.status, (await r.text()).slice(0, 300)];
}"""


def ticket_plan(payload: dict, counts: dict) -> tuple[dict, dict, list]:
    """-> ({ticketKindCd: n}, {ticketKindCd: (name, amounts row)}, problems). Ticket types are
    looked up by their Korean name in seatTicketAmtList (성인 / 청소년 / 경로)."""
    rows = {r.get("ticketTypeName"): r for r in payload.get("seatTicketAmtList") or []}
    codes, info, problems = {}, {}, []
    for k, n in counts.items():
        nm = TICKET_TYPES[k]
        r = rows.get(nm)
        if not r:
            problems.append(f"ticket type {k} ({nm}) not sold for this show; offered: {list(rows)}")
            continue
        codes[r["ticketKindCd"]] = n
        info[r["ticketKindCd"]] = (nm, r)
    return codes, info, problems


ZONE_FIELDS = {"GERN_ZONE": "zoneGernAmt", "ECON_ZONE": "zoneEconAmt", "PRIM_ZONE": "zonePrimAmt"}


def price_field(seat, pol: dict):
    """Price column of seatTicketAmtList for one seat, or None if unknown. Classes with
    zoneAdoptAt = Y are priced by the seat's zone, others by the class's pcNm column."""
    p = pol.get(seat.cls) or {}
    if p.get("zoneAdoptAt") == "Y":
        return ZONE_FIELDS.get(seat.zone)
    return p.get("pcNm") or ("clsGernAmt" if seat.cls == "GERN_CLS" else None)


def expected_total(payload, codes, info, seats, hall: Hall):
    """-> (total, None) or (None, reason) when the price cannot be determined confidently
    (unknown column, a 0 price, or seats with different prices and no way to know which ticket
    type sits where). The booker never pays an unverified price."""
    pol = {p.get("seatClassCd"): p for p in ((payload.get("seatPolicyList") or {}).get("SeatPolicyList") or [])}
    fields = set()
    for s_ in seats:
        f = price_field(hall.seats[tuple(s_)], pol)
        if not f:
            return None, f"cannot verify price: unknown price column for seat {label(tuple(s_))}"
        fields.add(f)
    per_type = {}
    for c in codes:
        amts = {int(info[c][1].get(f) or 0) for f in fields}
        if 0 in amts:
            return None, f"cannot verify price: {info[c][0]} has no price for {sorted(fields)}"
        if len(amts) != 1:
            return None, f"cannot verify price: {info[c][0]} costs {sorted(amts)} depending on the seat"
        per_type[c] = amts.pop()
    return sum(n * per_type[c] for c, n in codes.items()), None


# ==================================================================== booker --
class Booker:
    def __init__(self, cfg, dry_run=False, test_release=False, headed=False, poll=False, play_schdl_no=None,
                 times=None, keep_open=0.0):
        self.cfg = cfg
        self.dry, self.test_release, self.headed, self.poll = dry_run, test_release, headed, poll
        self.fixed_no, self.times, self.keep_open = play_schdl_no, times or [], keep_open
        self.counts = ticket_counts(cfg)
        self.n = sum(self.counts.values())
        self.policy = Policy.from_config(cfg)
        self.dates = cfg["show"]["dates"]
        self.alerter = Alerter(cfg, muted=dry_run)
        self.pay_mode = "stop" if (dry_run or test_release) else cfg["payment"]["mode"]
        self.bk = cfg["booking"]
        self.halls = HallBook(cfg, self.n)
        self.T = {"detect": None, "first": None}
        self.hold_phase = False
        self.tick = None

    # ------------------------------------------------------------- alerts --
    def alert(self, title, msg, emergency=True):
        self.alerter.safe(title, msg, emergency=emergency, url=net.BASE + "/booking")

    def alert_once(self, key, title, msg):
        """Normal-priority alert sent at most once per key (remembered in state/alerts_sent.json)."""
        sent = read_json(P.state_dir / "alerts_sent.json", {}) or {}
        if key in sent:
            return
        self.alert(title, msg, emergency=False)
        sent[key] = datetime.now().isoformat(timespec="seconds")
        write_status(P.state_dir / "alerts_sent.json", sent)

    def fail(self, code, msg):
        self.alert("Megabox booker FAILED", msg, not self.test_release)
        raise Exit(code, msg)

    # ------------------------------------------------------------ page ops --
    def msgs(self):
        try:
            return self.page.evaluate("window.__mbMsgs || []")
        except Exception:
            return []

    def dismiss(self, confirm=True):
        n = 0
        for f in self.page.frames:
            if not f.url.startswith(net.BASE):
                continue
            try:
                n += f.evaluate(JS_DISMISS, confirm)
            except Exception:
                pass
        return n

    def seat_frame(self):
        for f in self.page.frames:
            if "PcntSeatChoi/selectPcntSeatChoi.do" in f.url:
                return f
        return None

    def pay_frame(self):
        for f in self.page.frames:
            if "PayBooking/completeSeat.do" in f.url:
                return f
        return None

    def chosen(self, sf):
        return {(r, int(n)) for r, n in sf.evaluate(
            "() => [...document.querySelectorAll('button.seat-condition.choice')]"
            ".map(b => [b.getAttribute('rowNm'), b.getAttribute('seatNo')])")}

    def click_seat(self, sf, s):
        sf.evaluate("""([r, n]) => $(`button.seat-condition[rowNm="${r}"][seatNo="${n}"]`).trigger('click')""",
                    [s[0], str(s[1])])

    def reset_selection(self, sf):
        sf.evaluate("() => fn_display_init()")
        self.dismiss()
        got = sf.evaluate(JS_SET_COUNTS, self.codes)
        self.dismiss()
        return all(str(got.get(c)) == str(n) for c, n in self.codes.items()), got

    def try_select(self, sf, cand, site_free):
        """Click the candidate's click plan, verifying the selection after each click."""
        target = set(map(tuple, cand["seats"]))
        order = sorted(target)
        for s, st in zip(order, sf.evaluate(JS_SEAT_STATES, [[x[0], str(x[1])] for x in order])):
            if st != "free":
                return False, f"{label(s)} is {st}"
        expected = set()
        for c in map(tuple, cand["clicks"]):
            eff = click_effect(cand["_hall"], c, site_free - expected, self.n - len(expected)) or set()
            before = set(expected)
            expected |= eff
            self.click_seat(sf, c)
            self.dismiss()
            got = self.chosen(sf)
            if got == before:
                # verified live: the FIRST click after the map loads is sometimes ignored -> retry once
                time.sleep(0.4)
                self.click_seat(sf, c)
                self.dismiss()
                got = self.chosen(sf)
            if got != expected:
                return False, (f"after click {label(c)} expected {sorted(map(label, expected))} "
                               f"got {sorted(map(label, got))}")
        if self.chosen(sf) != target:
            return False, "final selection mismatch"
        return True, ""

    def click_extend_layer(self, click=True):
        for f in self.page.frames:
            if not f.url.startswith(net.BASE):
                continue
            try:
                if f.evaluate(JS_EXTEND_LAYER, click) == "clicked":
                    return True
            except Exception:
                pass
        return False

    # ------------------------------------------------------------- payment --
    def verify_payment(self, pf, sel):
        info = pf.evaluate(JS_PAYINFO, SEAT_LINE_RE)
        problems = []
        digits = re.sub(r"[^0-9]", "", info.get("total") or "")
        want, why_not = expected_total(self.payload, self.codes, self.tinfo, sel["seats"], sel["_hall"])
        if want is None:
            problems.append(why_not)
        elif not digits or int(digits) != want:
            problems.append(f"최종결제금액 {info.get('total')!r} != {want:,}")
        for code, n in self.codes.items():
            nm = self.tinfo[code][0]
            got = [int(m.group(1)) for t in info.get("tickets") or [] for m in [re.search(rf"{nm}\s*(\d+)", t)] if m]
            if sum(got) != n:
                problems.append(f"{nm} count {got or 'not shown'} != {n} (rows {info.get('tickets')})")
        want_seats = {label(tuple(x)) for x in sel["seats"]}
        lines = [info.get("seat_line")]
        try:
            lines.append(self.page.evaluate(JS_SEAT_LINE, SEAT_LINE_RE))
        except Exception:
            pass
        for line in filter(None, lines):
            shown = set(re.findall(r"[A-Z]\d{1,2}", line))
            if shown != want_seats:
                problems.append(f"seats shown {sorted(shown)} != selected {sorted(want_seats)}")
        detail = "; ".join(problems) if problems else (
            f"ok: total {info.get('total')}, tickets {info.get('tickets')}, seats line {lines}")
        return not problems, detail

    def select_card(self, pf):
        return pf.evaluate(r"""() => {
          const box = document.querySelector('#paySelect div[data-type="joongang-display"]');
          if (!box || box.classList.contains('display-none')) return 'no-joongangpay';
          const list = document.querySelector('#joongAngPayList');
          if (!list || list.classList.contains('nullAdd')) return 'no-registered-card';
          const card = list.querySelector('.swiper-slide.card:not(.none)');
          if (!card) return 'card-element-not-found';
          $(card).trigger('click');
          if ($('#lastPayMethod').val() !== 'joongangpay') return 'lastPayMethod=' + $('#lastPayMethod').val();
          $('#agree').prop('checked', true);
          if ($('#refundTerms').css('display') !== 'none') $('#refundAgree').prop('checked', true);
          return 'ok';
        }""")

    def type_pin(self, pop, pin, shots):
        from . import keypad
        pop.set_viewport_size({"width": 440, "height": 900})
        pop.wait_for_timeout(500)
        keypad.enter_pin(pop, pin, shots, log=log)

    def _sleep_tick(self, s):
        time.sleep(s)
        if self.tick:
            try:
                self.tick()
            except Exception:
                pass

    def auto_pay(self, sel, auto_pin=True, verify=True):
        """-> (status, detail): paid | pin_required | error | mismatch | unknown."""
        page, ctx = self.page, self.ctx
        pf = self.pay_frame()
        if not pf:
            return "error", "payment frame not found"
        shots = str(P.state_dir / f"pay_{datetime.now():%Y%m%d_%H%M%S}")
        r = self.select_card(pf)
        if r != "ok":
            page.screenshot(path=shots + "_select.png", full_page=True)
            return "error", f"card selection: {r} ({shots}_select.png)"
        if verify:
            ok, why = self.verify_payment(pf, sel)
            log(f"payment page check: {why}")
            if not ok:
                page.screenshot(path=shots + "_mismatch.png", full_page=True)
                return "mismatch", f"payment page mismatch: {why} ({shots}_mismatch.png)"
        pages_before = set(ctx.pages)
        mark = len(self.msgs())
        if not self.test_release:
            write_marker_durable(P.paying, f"{datetime.now():%Y-%m-%d %H:%M:%S} pay click, count={self.n}\n")
            log(f"wrote {P.paying}")
        pf.locator("#btn_booking_pay").click(timeout=5000)
        t0 = time.time()
        while time.time() - t0 < 90:
            self._sleep_tick(0.5)
            for m in self.msgs()[mark:]:
                log(f"pay msg[{m['kind']}] {m['msg'][:200]}")
                if m["kind"].startswith("gfn_confirm") and "동의" in m["msg"]:
                    self.dismiss(confirm=True)
            mark = len(self.msgs())
            new_pages = [p for p in ctx.pages if p not in pages_before]
            if new_pages:
                pop = new_pages[0]
                try:
                    pop.wait_for_load_state("networkidle", timeout=15000)
                except Exception:
                    pass
                self._sleep_tick(2)
                try:
                    pop.screenshot(path=shots + "_popup.png", full_page=True)
                    txt = pop.inner_text("body")[:600]
                except Exception as e:
                    txt = f"(could not read popup: {e})"
                log(f"payment popup {pop.url.split('?')[0]}: {txt[:300]!r}")
                if not auto_pin:
                    return "pin_required", f"payment popup open ({shots}_popup.png); PIN not auto-typed"
                if "비밀번호" not in txt or not P.pin.exists():
                    return "pin_required", f"payment popup at {pop.url.split('?')[0]} ({shots}_popup.png): {txt[:150]}"
                try:     # ONE attempt only: a wrong PIN counts toward the lockout limit
                    self.type_pin(pop, P.pin.read_text().strip(), shots)
                except Exception as e:
                    return "pin_required", f"keypad unreadable / PIN not typed ({e}); see {shots}_keypad.png"
                log("PIN typed, waiting for payment result")
                t1 = time.time()
                while time.time() - t1 < 90:
                    self._sleep_tick(0.5)
                    for m in self.msgs()[mark:]:
                        log(f"pay msg[{m['kind']}] {m['msg'][:200]}")
                    mark = len(self.msgs())
                    if not pop.is_closed():
                        try:
                            ptxt = pop.inner_text("body")
                            if re.search(r"일치하지|틀렸|오류|실패|잠금", ptxt):
                                pop.screenshot(path=shots + "_pinerr.png")
                                return "error", f"payment popup error: {ptxt[:200]} ({shots}_pinerr.png)"
                        except Exception:
                            pass
                    if self.payment_done(strict=False):
                        time.sleep(1.5)
                        page.screenshot(path=shots + "_done.png", full_page=True)
                        num = re.search(r"예매번호\s*([0-9-]{8,})", page.inner_text("body"))
                        return "paid", f"booking no {num.group(1) if num else '?'} ({shots}_done.png)"
                page.screenshot(path=shots + "_afterpin.png", full_page=True)
                return "unknown", f"no completion within 90 s after PIN ({shots}_afterpin.png)"
            if self.payment_done(strict=False):
                page.screenshot(path=shots + "_done.png", full_page=True)
                return "paid", shots + "_done.png"
        page.screenshot(path=shots + "_timeout.png", full_page=True)
        return "error", f"no payment popup / completion within 90 s after the pay click ({shots}_timeout.png)"

    def pay_now(self, selected):
        """Automatic payment after a hold (payment.mode = joongangpay)."""
        return self.auto_pay(selected, auto_pin=bool(self.cfg["payment"]["auto_pin"]))

    # ------------------------------------------------- payment network guard --
    def install_guards(self, ctx):
        """dry-run: abort every state-changing request (never lifted).
        stop mode: abort the final payment request until an explicit rescue 'pay' lifts it.
        joongangpay: nothing blocked."""
        def guard(route):
            log(f"BLOCKED {route.request.method} {route.request.url}")
            route.abort()
        self._guard = guard
        self._pay_guard_on = False
        if self.dry:
            ctx.route(_matcher(br.HOLD_PATHS), guard)
        elif self.pay_mode != "joongangpay":
            self._pay_matcher = _matcher(br.PAYMENT_PATHS)
            ctx.route(self._pay_matcher, guard)
            self._pay_guard_on = True

    def lift_payment_block(self, why):
        """Remove the payment block - only for an explicit operator 'pay' in rescue mode."""
        if self.dry:
            return False
        if self._pay_guard_on:
            self.ctx.unroute(self._pay_matcher, self._guard)
            self._pay_guard_on = False
            log(f"PAYMENT BLOCK LIFTED: {why}")
            self.alert("Megabox: payment unblocked", f"Payment requests are now allowed ({why}).", False)
        return True

    def payment_done(self, strict=True):
        pf = self.pay_frame()
        try:
            if pf and pf.evaluate("() => typeof $ !== 'undefined' && $('#completeYn').val() === 'Y'"):
                return True
        except Exception:
            pass
        try:
            if "successcomplete" in self.page.url:
                return True
            body = self.page.inner_text("body")
            hit = "예매완료" in body or "예매가 완료" in body
            return hit and ("예매번호" in body if strict else True)
        except Exception:
            return False

    # -------------------------------------------------------------- rescue --
    def rescue(self, reason, info, selftest=False):
        """Keep the browser + hold alive; execute one-line commands from state/rescue_cmd.
        Never types a PIN on its own (only 'retry-pin' / 'pin <digits>')."""
        page, ctx = self.page, self.ctx
        quiet = self.test_release or selftest
        hold_started = info.get("hold_started") or time.time()
        accepts = SELFTEST_COMMANDS if selftest else RESCUE_COMMANDS
        st = {"state": "waiting for command", "reason": reason, "seats": info.get("seats"),
              "show_time": info.get("time"), "transNo": info.get("transNo"),
              "hold_started": datetime.fromtimestamp(hold_started).isoformat(timespec="seconds"),
              "seconds_left_estimate": None, "last_screenshot": None, "popup_open": False,
              "popup_text": None, "last_messages": [], "accepts": accepts,
              "how": f"write ONE command line to {P.rescue_cmd}", "last_result": None,
              "auto_extended": False, "selftest": selftest, "updated": None}

        def others():
            return [p for p in ctx.pages if p is not page and not p.is_closed()]

        def shoot(tag="status"):
            base = str(P.state_dir / f"rescue_{datetime.now():%Y%m%d_%H%M%S}_{tag}")
            out = []
            try:
                page.screenshot(path=base + "_page.png", full_page=True)
                out.append(base + "_page.png")
            except Exception as e:
                out.append(f"(page screenshot failed: {e})")
            for i, p in enumerate(others()):
                try:
                    p.screenshot(path=f"{base}_popup{i}.png", full_page=True)
                    out.append(f"{base}_popup{i}.png")
                except Exception as e:
                    out.append(f"(popup screenshot failed: {e})")
            st["last_screenshot"] = out[0]
            return out

        def write_status():
            pops = others()
            st["popup_open"] = bool(pops)
            if pops:
                try:
                    st["popup_text"] = pops[-1].inner_text("body")[:300]
                except Exception:
                    pass
            st["seconds_left_estimate"] = max(0, int(hold_started + RESCUE_MAX_S - time.time()))
            st["updated"] = datetime.now().isoformat(timespec="seconds")
            try:
                write_json_atomic(P.rescue_status, st)
            except Exception as e:
                log(f"rescue status write failed: {e}")

        def finish(code, state, title, text):
            st["state"] = state
            st["finished"] = True
            write_status()
            log(f"RESCUE END rc={code}: {state}")
            if selftest:
                log(f"selftest: final alert suppressed ({title}: {text})")
            else:
                self.alert(title, text, not quiet)
            self.tick = None
            return code

        def do_pin(pin, tag):
            pops = others()
            if not pops:
                return "no payment popup open - send 'pay' first"
            if not re.fullmatch(PIN_RE, pin or ""):
                return "PIN must be exactly 6 digits"
            shots = str(P.state_dir / f"rescue_{datetime.now():%Y%m%d_%H%M%S}_{tag}")
            try:
                self.type_pin(pops[-1], pin, shots)
            except Exception as e:
                return f"PIN NOT typed: {e} (see {shots}_keypad.png)"
            return f"PIN typed ({shots}_typed.png); watching for completion - send 'status' to check"

        def trans_no():
            pf = self.pay_frame()
            tn = pf.evaluate("() => (document.querySelector('#transNo') || {}).value || null") if pf else None
            return pf, tn or info.get("transNo")

        def do_extend():
            if self.click_extend_layer():
                return "clicked the site's 5분연장하기 button"
            pf, tn = trans_no()
            if not pf or not tn:
                return "no payment frame / transNo - cannot extend"
            r = pf.evaluate("""async (t) => {
                const r = await fetch('/on/oh/ohz/PayBooking/appendPayBookingTime.do', {method: 'POST',
                    headers: {'Content-Type': 'application/json;charset=UTF-8', 'X-Requested-With': 'XMLHttpRequest'},
                    body: JSON.stringify({transNo: t})});
                return r.status + ' ' + (await r.text()).slice(0, 200);
            }""", tn)
            return f"appendPayBookingTime.do -> {r}"

        def do_release():
            pf, tn = trans_no()
            if not tn:
                return False, "no transNo in page context - not released"
            status, body = (pf or page).evaluate(JS_RELEASE, tn)
            try:
                j = json.loads(body)
            except Exception:
                j = {}
            ok = status == 200 and str(j.get("statCd", "0")) == "0"
            return ok, f"initOccupSeat.do transNo={tn} -> {status} {body[:200]}"

        log(f"RESCUE MODE: {reason}")
        shoot("start")
        write_status()
        head = f"NEEDS YOU: {reason} - seats {info.get('seats')} {info.get('time')} held."
        if selftest:
            log(f"selftest: alert suppressed: {head}")
        else:
            self.alert("Megabox NEEDS YOU", head, not quiet)
        mark = len(self.msgs())
        last_write = 0.0
        while True:
            try:
                now = time.time()
                new = self.msgs()[mark:]
                mark += len(new)
                for m in new:
                    log(f"rescue msg[{m['kind']}] {m['msg'][:200]}")
                st["last_messages"] = (st["last_messages"] + [m["msg"][:200] for m in new])[-10:]
                if not selftest and self.payment_done(strict=True):
                    shoot("paid")
                    return finish(0, "PAID", "Megabox PAID", f"PAID during rescue: {info.get('time')} seats {info.get('seats')}")
                if any(re.search(r"결제가능\s*시간이\s*초과|overPayTime|시간이\s*초과", m["msg"]) for m in new) \
                        or now - hold_started > RESCUE_MAX_S:
                    shoot("expired")
                    return finish(RC_HOLD_EXPIRED, "hold expired", "Megabox hold EXPIRED",
                                  f"Hold expired ({info.get('time')} seats {info.get('seats')}). Check 예매내역.")
                if not selftest and not st["auto_extended"] and self.click_extend_layer():
                    st["auto_extended"] = True
                    st["last_result"] = {"cmd": "(auto)", "at": datetime.now().isoformat(timespec="seconds"),
                                         "result": "accepted the site's 1분 남았습니다 extension"}
                    last_write = 0
                cmd = None
                if P.rescue_cmd.exists():
                    try:
                        lines = P.rescue_cmd.read_text(encoding="utf-8").strip().splitlines()
                        cmd = lines[0].strip() if lines else ""
                    finally:
                        P.rescue_cmd.unlink(missing_ok=True)
                if cmd:
                    log(f"rescue command: {cmd if not cmd.lower().startswith('pin') else 'pin ******'}")
                    verb, _, arg = cmd.partition(" ")
                    verb = verb.lower()
                    exit_code, res = None, None
                    if selftest and verb not in SELFTEST_COMMANDS:
                        res = f"'{verb}' not accepted in selftest (accepts {SELFTEST_COMMANDS})"
                    elif verb == "status":
                        res = {"screenshots": shoot("status"), "url": page.url,
                               "popups": [p.url.split("?")[0] for p in others()]}
                    elif verb == "retry-pin":
                        res = do_pin(P.pin.read_text().strip(), "retrypin") if P.pin.exists() else "no saved PIN"
                    elif verb == "pin":
                        res = do_pin(arg.strip(), "pin")
                    elif verb == "pay":
                        if not self.lift_payment_block(f"rescue command '{cmd}'"):
                            res = "payment is never allowed in this mode"
                            st["last_result"] = {"cmd": cmd, "result": res}
                            continue
                        self.tick = write_status
                        try:
                            ps, pd = self.auto_pay(info["sel"], auto_pin=False, verify=arg.strip() != "force")
                        finally:
                            self.tick = None
                        res = f"{ps}: {pd}"
                        if ps == "paid":
                            st["last_result"] = {"cmd": cmd, "result": res}
                            return finish(0, "PAID", "Megabox PAID", f"PAID via rescue 'pay': {pd}")
                    elif verb == "extend":
                        res = do_extend()
                    elif verb == "release":
                        ok, res = do_release()
                        if ok:
                            st["last_result"] = {"cmd": cmd, "result": res}
                            return finish(0, "released", "Megabox hold RELEASED", f"Released by command. {res}")
                    elif verb == "quit":
                        exit_code, res = RC_RESCUE_QUIT, "quitting without releasing"
                    else:
                        res = f"unknown command {cmd!r}; accepts {accepts}"
                    st["last_result"] = {"cmd": cmd if verb != "pin" else "pin ******",
                                         "at": datetime.now().isoformat(timespec="seconds"), "result": res}
                    log(f"rescue result: {res}")
                    if exit_code is not None:
                        return finish(exit_code, "quit by command", "Megabox rescue: quit",
                                      "Rescue quit by command (hold NOT released)")
                    last_write = 0
                if now - last_write >= 2:
                    write_status()
                    last_write = now
            except Exception as e:  # keep the hold alive whatever happens in one iteration
                log(f"rescue loop error: {type(e).__name__}: {e}")
            time.sleep(0.5)

    # ---------------------------------------------------------------- main --
    def run(self) -> int:
        try:
            return self._run()
        except Exit as e:
            if e.args and e.args[0]:
                log(e.args[0])
            return e.code
        except KeyboardInterrupt:
            raise
        except Exception as e:  # noqa: BLE001
            log("UNCAUGHT EXCEPTION:\n" + traceback.format_exc())
            self.alert("Megabox booker CRASHED", f"{type(e).__name__}: {e}"[:900], not self.test_release)
            return RC_CRASH

    def rescue_selftest(self):
        from playwright.sync_api import sync_playwright
        ensure_state_dir()
        with sync_playwright() as p:
            browser, self.ctx = br.new_context(p, headless=not self.headed, use_state=False)
            self.ctx.add_init_script(br.ALERT_HOOK)
            self.page = self.ctx.new_page()
            self.page.goto("about:blank")
            rc = self.rescue("SELFTEST fake reason (no hold exists)",
                             {"seats": "H12, H13 (fake)", "time": "00:00", "transNo": None,
                              "hold_started": time.time(), "sel": None}, selftest=True)
            browser.close()
            return rc

    def _run(self):
        from playwright.sync_api import sync_playwright
        ensure_state_dir()
        if not self.dry:
            if not P.auth.exists():
                raise Exit(RC_LOGIN, f"no {P.auth}; run 'megabooker login' first")
            from .supervisor import FileLock
            self._run_lock = FileLock(P.run_lock)
            if not self._run_lock.acquire():
                raise Exit(RC_REFUSED, "another booker is already running (state/booker.run.lock)")
            for m in (P.done, P.paying):          # checked AFTER taking the lock: no race with another booker
                if m.exists():
                    raise Exit(RC_REFUSED, f"refusing to book: {m} exists ({m.read_text()[:200].strip()}). "
                                           "One booking per run; remove the marker yourself only if you are sure.")
            for f in (P.rescue_status, P.rescue_cmd):      # stale files from an earlier run
                f.unlink(missing_ok=True)
        from .preflight import PreflightError, past_dates, preflight
        try:
            pf = preflight(self.cfg, check_schedule=False)
        except PreflightError as e:
            if "in the past" in str(e):
                self.alert_once(f"past:{','.join(self.dates)}", "Megabox booker: dates in the past", str(e))
            raise Exit(RC_CONFIG, f"CONFIG PROBLEM: {e}") from None
        self.dates = [d for d in self.dates if d not in past_dates(self.dates)]
        brch_no, brch_name = pf["brch_no"], pf["name"]
        self.brch_no = brch_no
        log(f"theater {brch_name} ({brch_no}); movie {self.cfg['movie']['title'] or self.cfg['movie']['movie_no']}; "
            f"hall {self.cfg['hall']['filter']}; dates {self.dates}; tickets {self.counts}; "
            f"mode {'DRY-RUN' if self.dry else self.pay_mode}")
        t_w = time.time()
        self.halls.warm(brch_no, self.dates)
        log(f"warm-up done in {(time.time() - t_w):.1f}s ({len(self.halls.rankers)} hall(s))")

        with sync_playwright() as p:
            browser, ctx = br.new_context(p, headless=not self.headed, use_state=not self.dry)
            self.ctx, self.browser = ctx, browser
            ctx.add_init_script(br.ALERT_HOOK)
            self.install_guards(ctx)
            seat_lists, hold_resp, hold_req = [], [], []
            self.seat_lists = seat_lists

            def on_resp(r):
                u = r.url
                try:
                    if "PcntSeatChoi/selectSeatList.do" in u:
                        seat_lists.append(r.json())
                    elif any(x in u for x in ("PayBooking/preCompleteSeat.do", "/rcptV2", "BokdMain/selectOccupSeat.do",
                                              "PayBooking/prepareBooking.do")):
                        body = r.text()
                        hold_resp.append((u, r.status, body))
                        log(f"RESP {r.status} {u.split('.kr')[-1]} {body[:300]}")
                except Exception:
                    pass
            ctx.on("response", on_resp)

            def on_req(r):
                u = r.url
                if any(x in u for x in ("/rcptV2", "PayBooking/preCompleteSeat.do", "BokdMain/selectOccupSeat.do",
                                        "PayBooking/prepareBooking.do")):
                    hold_req.append((u, time.time()))
                    log(f"REQ {r.method} {u.split('.kr')[-1]}")
            ctx.on("request", on_req)

            def on_dialog(d):
                accept = d.type == "confirm" and self.hold_phase
                log(f"dialog[{d.type}] {'ACCEPT' if accept else 'dismiss'}: {d.message}")
                try:
                    d.accept() if accept else d.dismiss()
                except Exception as e:
                    log(f"dialog handling failed: {e}")
            ctx.on("page", lambda pg: pg.on("dialog", on_dialog))
            page = self.page = ctx.new_page()

            status = br.session_status(ctx)
            log(f"login status: {status}")
            if status != "Y" and not self.dry:
                self.fail(RC_LOGIN, "not logged in (sessionChk loginYn=N) - run 'megabooker login'")

            def open_booking():
                page.goto(net.BASE + "/booking", wait_until="domcontentloaded", timeout=60000)
                page.wait_for_function(
                    "() => typeof fn_setSmapParam === 'function' && (() => { try {"
                    " const w = document.querySelector('#frameBokdMSeat').contentWindow;"
                    " return typeof w.fn_search === 'function' && typeof w.fn_display_init === 'function'; }"
                    " catch (e) { return false; } })()", timeout=120000, polling=250)
                try:
                    page.wait_for_load_state("networkidle", timeout=15000)
                except Exception:
                    pass
                log("booking page ready")
            open_booking()

            shows, pre_plan = self.wait_for_shows()
            by_no = {x["playSchdlNo"]: x for x in shows}
            state = {"show": None, "entered": 0}

            def enter(show):
                t_enter = time.time()
                if state["entered"]:
                    open_booking()
                seat_lists.clear()
                state["entered"] += 1
                log(f"entering {show.get('playDe')} {show['playStartTime']} playSchdlNo={show['playSchdlNo']} "
                    f"netfnlAdoptAt={show.get('netfnlAdoptAt')} restSeatCnt={show.get('restSeatCnt')}")
                arg = {"play-schdl-no": show["playSchdlNo"], "brch-no": show.get("brchNo", brch_no),
                       "netfnl-adopt-at": show.get("netfnlAdoptAt") or "Y"}
                t0, last_call = time.time(), 0
                while True:
                    if time.time() - t0 > self.bk["queue_timeout"]:
                        page.screenshot(path=str(P.state_dir / "seatmap_timeout.png"))
                        self.fail(RC_SEATMAP, "seat map did not load (NetFunnel queue / error)")
                    in_queue = None
                    try:
                        in_queue = page.evaluate(JS_NETFUNNEL_PRESENT)
                    except Exception:
                        pass
                    if in_queue is not False:
                        last_call = time.time()      # never re-invoke while queued
                    if not seat_lists and in_queue is False and time.time() - last_call > 8:
                        if last_call:
                            log("no seat list yet - re-invoking fn_setSmapParam")
                        page.evaluate("""(a) => fn_setSmapParam($('<button>').attr(a))""", arg)
                        last_call = time.time()
                    sf = self.seat_frame()
                    try:
                        if seat_lists and sf and sf.evaluate(
                                "() => document.querySelectorAll('button.seat-condition').length > 0 &&"
                                " document.querySelectorAll('div.number > button.now').length > 0"):
                            break
                    except Exception:
                        pass
                    time.sleep(0.1)
                log(f"seat map loaded in {time.time() - t0:.1f}s")
                timing("enter-seatmap", t_enter)
                self.dismiss()
                state["show"] = show
                return sf

            def refresh_seatmap():
                self.dismiss()
                n_lists = len(seat_lists)
                page.evaluate("""() => { try { $('#bokdMPayBooking').hide(); $('#bokdMSeat').show(); } catch (e) {} }""")
                self.seat_frame().evaluate("() => { fn_display_init(); fn_search('N'); }")
                t1 = time.time()
                while len(seat_lists) == n_lists and time.time() - t1 < 15:
                    time.sleep(0.1)
                self.dismiss()

            tried = set()
            attempts = 0
            sf = None
            while True:
                t_plan = self.T.get("detect") or time.time()
                self.T["detect"] = None
                cur = state["show"]
                if pre_plan is not None and not cur:
                    planned, pre_plan = pre_plan, None
                else:
                    planned = plan_shows(self.halls, self.policy, shows, self.dates, self.bk["top_k"], brch_no,
                                         cur=cur, cur_payload=seat_lists[-1] if cur else None, tried=frozenset(tried))
                timing("plan", t_plan)
                if not planned:
                    raise Exit(RC_NOTHING_BOOKABLE, "NOTHING BOOKABLE: no remaining candidate in any eligible showtime")
                log("plan: " + "; ".join(f"{a['show'].get('playDe')} {a['show']['playStartTime']} best={a['value']} "
                                         f"pen={a['penalty']} adj={a['adjusted']} n={len(a['candidates'])}"
                                         for a in planned[:5]))
                att = planned[0]
                show = by_no.get(att["show"]["playSchdlNo"], att["show"])
                if not cur or show["playSchdlNo"] != cur["playSchdlNo"]:
                    sf = enter(show)
                payload = seat_lists[-1]
                self.payload = payload
                r = att["ranker"]
                site_free = r.hall.site_free(payload.get("seatListSD01") or [])
                cands = [c for c in att["candidates"] if set(c["seats"]) <= site_free
                         and (show["playSchdlNo"], frozenset(c["seats"])) not in tried]
                if not cands or site_free != att["site_free"]:       # map changed since planning: re-rank live
                    cands = [c for c in r.best(site_free, self.bk["top_k"])
                             if (show["playSchdlNo"], frozenset(c["seats"])) not in tried]
                cands = r.order_for_user(cands)
                for c in cands:
                    c["_hall"] = r.hall
                self.codes, self.tinfo, problems = ticket_plan(payload, self.counts)
                if problems:
                    self.fail(RC_NO_CAND, "; ".join(problems))
                adopt = sf.evaluate("() => typeof adoptAt !== 'undefined' ? adoptAt : null")
                log(f"{show.get('playDe')} {show['playStartTime']}: free={len(site_free)} candidates={len(cands)} "
                    f"captchaAdoptAt={adopt}")
                t_select = time.time()
                ok, got = self.reset_selection(sf)
                if not ok:
                    self.fail(RC_NO_CAND, f"could not set ticket counts {self.codes} (got {got!r}); msgs={self.msgs()[-3:]}")
                selected = None
                for c in cands:
                    tried.add((show["playSchdlNo"], frozenset(c["seats"])))
                    ok, why = self.try_select(sf, c, site_free)
                    if ok:
                        selected = c
                        break
                    log(f"skip {c['label']}: {why}")
                    if not self.reset_selection(sf)[0]:
                        self.fail(RC_NO_CAND, "could not reset ticket counts")
                if not selected:
                    if self.fixed_no:
                        self.fail(RC_NO_CAND, f"no candidate could be selected for {show['playStartTime']}")
                    log("no candidate selectable here - refreshing seat map and re-planning")
                    refresh_seatmap()
                    continue
                timing("select", t_select)
                if self.T.get("first"):
                    timing("detect-to-selected", self.T["first"])
                rank_no = r.top_rank(selected)
                clicks = [label(tuple(s)) for s in selected["clicks"]]
                log(f"SELECTED [{selected['shape']}] {selected['label']} value={selected['value']} "
                    f"page-rank={rank_no} clicks={' '.join(clicks)}")
                shot = str(P.state_dir / f"selected_{datetime.now():%Y%m%d_%H%M%S}.png")
                page.screenshot(path=shot, full_page=True)
                if self.dry:
                    print(json.dumps({"dry_run": True, "playSchdlNo": show["playSchdlNo"], "date": show.get("playDe"),
                                      "time": show["playStartTime"], "hall": r.hall.name, "shape": selected["shape"],
                                      "label": selected["label"], "value": selected["value"],
                                      "score": selected["score"], "ranking_page_rank": rank_no,
                                      "clicks": clicks, "screenshot": shot}, ensure_ascii=False), flush=True)
                    browser.close()
                    return 0

                # ---------------------------------------------------- HOLD --
                attempts += 1
                mark, hmark, reqmark = len(self.msgs()), len(hold_resp), len(hold_req)
                self.dismiss()
                self.hold_phase = True
                sf.evaluate("() => $('a#pageNext').trigger('click')")
                t0 = time.time()
                hold_req_logged = False
                result, reason, trans_no = None, "", None
                while True:
                    rcpt_sent = [t for u, t in hold_req[reqmark:] if "/rcptV2" in u]
                    if rcpt_sent and time.time() - rcpt_sent[0] > 90:
                        break
                    if not hold_req_logged:
                        pre = [t for u, t in hold_req[reqmark:] if "PayBooking/preCompleteSeat.do" in u]
                        if pre:
                            timing("hold-request", t0, pre[0])
                            hold_req_logged = True
                    time.sleep(0.15)
                    new = self.msgs()[mark:]
                    for m in new:
                        log(f"msg[{m['kind']}] {m['msg'][:200]}")
                    mark += len(new)
                    if any("로그인" in m["msg"] and "필요" in m["msg"] for m in new):
                        self.fail(RC_LOGIN, "site asked for login during hold")
                    if new and not any(x[0].endswith("preCompleteSeat.do") for x in hold_resp[hmark:]):
                        if all(m["kind"].startswith("gfn_confirm") for m in new):
                            self.dismiss(confirm=True)
                            continue
                        result, reason = False, new[-1]["msg"]
                        break
                    for u, stc, body in hold_resp[hmark:]:
                        if u.endswith("preCompleteSeat.do"):
                            try:
                                j = json.loads(body)
                            except Exception:
                                j = {}
                            if stc == 200 and str(j.get("statCd", "0")) == "0" and j.get("transNo"):
                                result, trans_no = True, j.get("transNo")
                            else:
                                result, reason = False, j.get("msg") or body[:200]
                    if result is not None:
                        break
                    if time.time() - t0 > 30 and not rcpt_sent:
                        page.screenshot(path=str(P.state_dir / "captcha_suspect.png"), full_page=True)
                        self.fail(RC_CAPTCHA, "no /rcptV2 request 30s after 다음 - reCAPTCHA challenge? "
                                              "see state/captcha_suspect.png")
                if result:
                    return self.after_hold(show, selected, trans_no, rank_no, t0)
                log(f"hold failed: {reason or 'timeout'}")
                self.hold_phase = False
                if attempts >= self.bk["max_attempts"]:
                    self.fail(RC_NO_CAND, "max attempts reached")
                refresh_seatmap()

    def after_hold(self, show, selected, trans_no, rank_no, t0):
        page = self.page
        hold_started = time.time()
        timing("hold-confirmed", t0, hold_started)
        try:
            page.wait_for_function(
                "() => getComputedStyle(document.querySelector('#bokdMPayBooking')).display !== 'none'", timeout=15000)
        except Exception:
            pass
        time.sleep(1.5)
        self.dismiss()
        shot = str(P.state_dir / f"held_{datetime.now():%Y%m%d_%H%M%S}.png")
        page.screenshot(path=shot, full_page=True)
        seat_txt = ", ".join(label(tuple(x)) for x in selected["seats"])
        when = f"{show.get('playDe')} {show['playStartTime']}"
        info = {"seats": seat_txt, "time": when, "transNo": trans_no, "hold_started": hold_started, "sel": selected}
        if self.test_release:
            pf = self.pay_frame()
            # run the same payment-page check auto-pay uses, so a test shows whether it would pass
            try:
                ok, detail = self.verify_payment(pf, selected) if pf else (False, "no payment frame")
            except Exception as e:
                ok, detail = False, f"check crashed: {type(e).__name__}: {e}"
            log(f"payment page check: {'ok' if ok else 'MISMATCH'}: {detail}")
            res = pf.evaluate(JS_RELEASE, trans_no) if pf and trans_no else "no payment frame / transNo"
            print(json.dumps({"held": True, "test_release": True, "time": when, "label": selected["label"],
                              "payment_check_ok": ok, "payment_check": detail,
                              "release_call": res, "screenshot": shot}, ensure_ascii=False), flush=True)
            self.browser.close()
            return 0
        top_n = self.cfg["booking"]["auto_buy_top"]
        if self.pay_mode != "joongangpay":
            rc = self.rescue(f"HELD (payment.mode = stop). Seats {selected['label']} [{selected['shape']}]"
                             f"{', ranking #' + str(rank_no) if rank_no else ''}. Reply 'pay' to pay or 'release'", info)
            self.browser.close()
            return rc
        if rank_no is None:
            rc = self.rescue(f"BEYOND YOUR TOP {top_n} - best seats left are {selected['label']} "
                             f"[{selected['shape']}], value {selected['value']}. Reply 'pay' or 'release'", info)
            self.browser.close()
            return rc
        try:
            pay_status, pay_detail = self.pay_now(selected)
        except Exception as e:  # keep the hold: rescue instead of crashing
            log("auto-pay exception:\n" + traceback.format_exc())
            pay_status = "unknown" if P.paying.exists() else "error"
            pay_detail = f"auto-pay crashed: {type(e).__name__}: {e}"
        log(f"auto-pay: {pay_status} {pay_detail}")
        print(json.dumps({"held": True, "time": when, "label": selected["label"], "seats": seat_txt,
                          "shape": selected["shape"], "screenshot": shot, "payment": pay_status,
                          "payment_detail": pay_detail}, ensure_ascii=False), flush=True)
        if pay_status != "paid":
            why = {"unknown": f"{UNKNOWN_REASON} ({pay_detail})",
                   "mismatch": f"payment page mismatch - {pay_detail}"}.get(pay_status, pay_detail)
            rc = self.rescue(why, info)
            self.browser.close()
            return rc
        self.alert("Megabox PAID", f"{when}: {seat_txt} [{selected['shape']}] - your option #{rank_no}\n{pay_detail}")
        if self.keep_open > 0:
            time.sleep(self.keep_open)
        self.browser.close()
        return 0

    # ------------------------------------------------------------- polling --
    def wait_for_shows(self):
        """Poll the schedule (jittered) until the shows are 'ready'. Returns (shows, early plan or None).
        On first sighting the plan starts at once while the schedule is re-read in parallel (settle);
        re-planned only if the eligible set changed."""
        brch_no = self.brch_no
        if self.fixed_no:
            for d in self.dates:
                for x in net.fetch_shows(self.cfg, brch_no, d):
                    if x["playSchdlNo"] == self.fixed_no:
                        return [x], None
            raise Exit(RC_NO_SHOW, f"playSchdlNo {self.fixed_no} not found for the configured movie/hall/dates")

        def read_all():
            out = []
            for d in self.dates:
                out += net.fetch_shows(self.cfg, brch_no, d)
            if self.times:
                want = {t.replace(":", "").zfill(4) for t in self.times}
                out = [x for x in out if x["playStartTime"].replace(":", "").zfill(4) in want]
            return out

        def elig_key(sc):
            return {(x["playSchdlNo"], x["playStartTime"]) for x in sc if self.policy.eligible(x["playStartTime"])}

        poll_iv, poll_max = float(self.bk["poll_interval"]), float(self.bk["poll_max"])
        t0, first_early, err_since, err_streak, err_alerted = time.time(), None, None, 0, False
        last_sess, appeared, inelig_since = time.time(), False, None
        bg = ThreadPoolExecutor(max_workers=2, thread_name_prefix="early")
        while True:
            try:
                t_fetch = time.time()
                shows = read_all()
                t_fetched = time.time()
                err_since, err_streak, err_alerted = None, 0, False
            except net.AmbiguousMovie as e:
                raise Exit(RC_CONFIG, f"CONFIG PROBLEM: {e}") from None
            except Exception as e:  # noqa: BLE001
                log(f"schedule fetch error: {e}")
                shows = []
                if not self.poll:
                    raise
                err_streak += 1
                err_since = err_since or time.time()
                if time.time() - err_since >= 300 and not err_alerted:
                    self.alert("Megabox schedule unreachable", f"schedule fetch failing for "
                               f"{time.time() - err_since:.0f}s: {e}", False)
                    err_alerted = True
            write_status(P.last_poll, {"at": datetime.now().isoformat(timespec="seconds"), "shows": len(shows)})
            if shows and not any(self.policy.eligible(x["playStartTime"]) for x in shows):
                inelig_since = inelig_since or time.time()
                if time.time() - inelig_since >= 1800:
                    self.alert_once(f"inelig:{','.join(self.dates)}", "Megabox: no eligible showtime",
                                    "Showtimes are on sale but none is inside your window: "
                                    + ", ".join(sorted({x['playStartTime'] for x in shows})))
            else:
                inelig_since = None
            ready, first_early = self.policy.ready(shows, first_early, time.time(), self.poll)
            if shows and not appeared:
                appeared = True
                log(f"SHOWTIMES APPEARED: {[(x['playDe'], x['playStartTime']) for x in shows]}")
                if not self.dry:
                    self._check_session("showtimes appeared")
            elif self.poll and time.time() - last_sess >= 300 and not self.dry:
                self._check_session("5-min poll check")
                last_sess = time.time()
            if ready:
                self.T["detect"] = self.T["first"] = t_fetched
                timing("detect", t_fetch, t_fetched)
                plan_f = bg.submit(plan_shows, self.halls, self.policy, shows, self.dates, self.bk["top_k"], brch_no)
                if self.poll:
                    re_f = bg.submit(read_all)
                    try:
                        shows2 = re_f.result(timeout=max(0.0, t_fetched + 1.5 - time.time()))
                    except Exception as e:  # noqa: BLE001
                        shows2 = None
                        log(f"schedule re-read: no answer ({type(e).__name__}); keeping first read")
                    if shows2 and elig_key(shows2) != elig_key(shows):
                        log("eligible showtimes changed on re-read; re-planning")
                        shows = shows2
                        plan_f = bg.submit(plan_shows, self.halls, self.policy, shows, self.dates,
                                           self.bk["top_k"], brch_no)
                    elif shows2:
                        shows = shows2
                plan = plan_f.result()
                bg.shutdown(wait=False)
                return shows, plan
            if not self.poll or time.time() - t0 > poll_max:
                bg.shutdown(wait=False)
                have = ", ".join(f"{x['playDe']} {x['playStartTime']}" for x in shows) or "none"
                raise Exit(RC_NO_SHOW, f"no ready showtimes yet; have: {have}")
            time.sleep(10 if err_streak >= 2 else poll_iv * random.uniform(0.75, 1.5))

    def _check_session(self, why):
        try:
            st = br.session_status(self.ctx)
        except Exception as e:  # noqa: BLE001
            log(f"session check ({why}) error: {e}")
            return
        log(f"session check ({why}): loginYn={st}")
        if st != "Y":
            self.fail(RC_LOGIN, f"not logged in ({why})")
