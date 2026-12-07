"""Manual tools: cancel a booking, release a hold by transNo."""
from __future__ import annotations

import json
import re
import time
import urllib.request

from . import browser as br
from .common import P, log
from .net import BASE, UA


def release_hold(trans_no: str) -> str:
    """POST initOccupSeat.do with the saved session cookies (what the site's 'back' button does)."""
    st = json.loads(P.auth.read_text(encoding="utf-8"))
    cookie = "; ".join(f"{c['name']}={c['value']}" for c in st["cookies"] if "megabox" in c["domain"])
    req = urllib.request.Request(BASE + "/on/oh/ohz/PayBooking/initOccupSeat.do",
                                 data=json.dumps({"transNo": trans_no}).encode(),
                                 headers={"Content-Type": "application/json;charset=UTF-8", "Cookie": cookie,
                                          "User-Agent": UA, "Referer": BASE + "/booking",
                                          "X-Requested-With": "XMLHttpRequest"})
    with urllib.request.urlopen(req, timeout=15) as r:
        return r.read().decode("utf-8", "replace")[:300]


def cancel_booking(seat: str, date: str, yes=False) -> int:
    """Cancel the booking in 나의 메가박스 > 예매내역 whose row shows BOTH `seat` (e.g. F19) and `date`
    (yyyy.mm.dd). Only if the site says it is free to cancel. Returns 0 cancelled, 2 no match,
    3 not free to cancel, 4 not confirmed."""
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        b, ctx = br.new_context(p, use_state=True)
        page = ctx.new_page()
        page.on("dialog", lambda d: (log(f"dialog: {d.message}"), d.accept()))
        page.goto(BASE + "/mypage/bookinglist", wait_until="networkidle", timeout=60000)
        page.wait_for_timeout(2000)
        btns = page.locator("a[name=btnCancelBokd]")
        target = None
        for i in range(btns.count()):
            box = btns.nth(i).locator("xpath=ancestor::*[contains(., '관람좌석')][1]")
            txt = box.inner_text() if box.count() else ""
            if re.search(rf"관람좌석\s*{re.escape(seat)}\b", txt) and date in txt:
                target = btns.nth(i)
                log("match: " + " ".join(txt.split())[:200])
                break
        if not target:
            log("no matching booking")
            b.close()
            return 2
        if not yes:
            try:
                ans = input("Cancel this booking? type 'yes': ").strip()
            except EOFError:      # no terminal attached (script / GUI): never cancel without consent
                log("no confirmation possible without a terminal - rerun with --yes to cancel")
                ans = ""
            if ans != "yes":
                b.close()
                return 4
        fee = {}

        def on_resp(r):
            if "selectMyBokdRfndFee.do" in r.url:
                try:
                    fee.update(r.json().get("info", {}))
                except Exception:
                    pass
        page.on("response", on_resp)
        target.evaluate("el => $(el).trigger('click')")
        for _ in range(30):
            page.wait_for_timeout(300)
            if fee:
                break
        log(f"refund check: { {k: fee.get(k) for k in ('cancelAt', 'refundAmt', 'rtnMsg')} }")
        if fee.get("cancelAt") != "Y":
            log("NOT free to cancel here - stopping")
            b.close()
            return 3
        page.wait_for_timeout(800)
        clicked = page.evaluate(r"""() => {
            const all = [...document.querySelectorAll('body *')].filter(e => e.offsetParent !== null
                          && /예매취소 하시겠습니까/.test(e.innerText) && e.querySelector('button, a'));
            if (!all.length) return 'no confirm box';
            all.sort((a, b) => a.innerText.length - b.innerText.length);
            const b = [...all[0].querySelectorAll('button, a')].find(x => /^\s*확인\s*$/.test(x.innerText));
            if (!b) return 'no 확인 button';
            $(b).trigger('click'); b.click(); return 'confirmed';
        }""")
        log(f"confirm: {clicked}")
        for _ in range(20):
            page.wait_for_timeout(500)
            msg = page.evaluate("""() => [...document.querySelectorAll('.alert-popup')].filter(e => e.offsetParent !== null)
                                      .map(e => e.innerText.trim()).join(' | ')""")
            if "취소되었습니다" in msg or (msg and "확인" in msg and "하시겠습니까" not in msg):
                log("result: " + " ".join(msg.split())[:200])
                break
        time.sleep(2.5)
        page.goto(BASE + "/mypage/bookinglist", wait_until="networkidle")
        page.wait_for_timeout(2000)
        page.screenshot(path=str(P.state_dir / "after_cancel.png"), full_page=True)
        b.close()
        return 0
