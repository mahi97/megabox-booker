"""Playwright helpers: headless Chromium context, login check, storage-state save, alert hook."""
from __future__ import annotations

import os
import random

from .common import P, chmod_private, ensure_state_dir, log
from .net import BASE, UA

# Requests that change server-side booking state (verified from the site's JS):
#   /rcptV2                                   reCAPTCHA verification + seat payload
#   /BokdMain/selectOccupSeat.do              "already occupied?" check
#   /PayBooking/preCompleteSeat.do            THE HOLD -> returns transNo
#   /PayBooking/prepareBooking.do             payment preparation
#   /PayBooking/appendPayBookingTime.do       hold extension
#   /PayBooking/execBookingPayment.do         final payment
# dry-run aborts all of them; normal runs abort the payment one unless payment.mode = joongangpay.
HOLD_PATHS = ("/rcptV2", "/BokdMain/selectOccupSeat.do", "/PayBooking/preCompleteSeat.do",
              "/PayBooking/prepareBooking.do", "/PayBooking/appendPayBookingTime.do",
              "/PayBooking/execBookingPayment.do")
PAYMENT_PATHS = ("/PayBooking/execBookingPayment.do",)


def new_context(p, headless=True, use_state=True):
    browser = p.chromium.launch(headless=headless, args=["--disable-blink-features=AutomationControlled"])
    kw = dict(locale="ko-KR", timezone_id="Asia/Seoul", user_agent=UA, viewport={"width": 1400, "height": 1000})
    if use_state and P.auth.exists():
        kw["storage_state"] = str(P.auth)
    ctx = browser.new_context(**kw)
    ctx.add_init_script("Object.defineProperty(navigator,'webdriver',{get:()=>undefined});")
    return browser, ctx


def save_state(ctx, path=None) -> bool:
    """Atomically write the storage state; never raises."""
    path = path or P.auth
    tmp = path.with_name(f"{path.name}.{os.getpid()}.{random.randrange(1 << 30):08x}.tmp")
    try:
        ensure_state_dir()
        ctx.storage_state(path=str(tmp))
        chmod_private(tmp)
        os.replace(tmp, path)
        return True
    except Exception as e:  # noqa: BLE001
        log(f"save_state failed ({type(e).__name__}: {e})")
        try:
            tmp.unlink()
        except OSError:
            pass
        return False


def session_status(ctx) -> str:
    """'Y' / 'N' via POST /sessionChk.do."""
    r = ctx.request.post(BASE + "/sessionChk.do", headers={
        "X-Requested-With": "XMLHttpRequest", "Referer": BASE + "/main",
        "Content-Type": "application/json;charset=UTF-8"}, data="{}")
    try:
        return r.json().get("loginYn", "N")
    except Exception:
        return "N"


# Installed in every frame: records Megabox modal messages into window.top.__mbMsgs.
ALERT_HOOK = r"""
(() => {
  const rec = (kind, a) => {
    try {
      let m = a && a[0];
      if (m && typeof m === 'object') m = m.msg;
      const top = window.top; top.__mbMsgs = top.__mbMsgs || [];
      top.__mbMsgs.push({kind, msg: String(m || ''), t: Date.now(), href: location.pathname});
    } catch (e) {}
  };
  for (const name of ['gfn_alertMsgBox', 'gfn_confirmMsgBox', 'gfn_alertMsgBoxSize', 'gfn_confirmMsgBoxSize']) {
    let orig;
    try {
      Object.defineProperty(window, name, {
        configurable: true,
        get() { return orig && function () { rec(name, arguments); return orig.apply(this, arguments); }; },
        set(v) { orig = v; },
      });
    } catch (e) {}
  }
  window.alert = function (m) { rec('alert', [m]); };
})();
"""
