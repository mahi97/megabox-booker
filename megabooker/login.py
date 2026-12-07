"""Headless Megabox login -> state/auth.json (Playwright storage state, chmod 600).

Methods:
  kakao-qr   Megabox "카카오톡으로 로그인" popup -> Kakao "QR코드 로그인". The QR is saved to
             state/login_qr.png and the link it encodes to state/login_qr.txt (refreshed when Kakao
             renews it). Scan it with KakaoTalk > 더보기 > QR scan, or - if you only have a phone -
             send yourself the link and open it *inside KakaoTalk*. "로그인 상태 유지" is ticked.
             After Kakao, the popup has lost window.opener, so we capture Megabox's
             SimpleLoginCallBack.do page and hand its paramMap to fn_LoginWithCallBack ourselves.
  naver-qr   Megabox "네이버로 로그인" -> Naver QR; prints the 2-digit number to pick in the app.
  naver-otp  Naver one-time number (polls state/otp.txt). Naver is retiring this mode.
  password   Megabox ID/PW from ~/.megabox_creds ({"id","pw"}, chmod 600) or an interactive prompt.

Social logins need the Megabox account to be linked to that Kakao/Naver account first.
Exit: 0 logged in, 1 timeout/failure, 4 Megabox Turnstile captcha (needs a human browser).
"""
from __future__ import annotations

import getpass
import json
import os
import re
import stat
import sys
import time
from datetime import datetime
from pathlib import Path
from urllib.parse import urlparse

from . import browser as br
from .common import IS_WINDOWS, P, chmod_private, ensure_state_dir, log, write_json_atomic, write_private
from .net import BASE

CREDS_FILE = Path.home() / ".megabox_creds"
METHODS = ("kakao-qr", "naver-qr", "naver-otp", "password")


def status(state, **kw):
    try:
        write_json_atomic(P.login_status, {"state": state, "updated": datetime.now().isoformat(timespec="seconds"),
                                           "pid": os.getpid(), **kw})
    except OSError:
        pass


def load_creds():
    if not CREDS_FILE.exists():
        return None
    if not IS_WINDOWS and CREDS_FILE.stat().st_mode & (stat.S_IRWXG | stat.S_IRWXO):
        log(f"refusing {CREDS_FILE}: permissions must be 600")
        return None
    d = json.loads(CREDS_FILE.read_text(encoding="utf-8"))
    return d.get("id"), d.get("pw")


def decode_qr(png) -> str | None:
    try:
        import cv2
        img = cv2.imread(str(png))
        if img is None:
            return None
        txt, _, _ = cv2.QRCodeDetector().detectAndDecode(img)
        if not txt:   # small QR: upscale and retry
            img = cv2.resize(img, None, fx=3, fy=3, interpolation=cv2.INTER_NEAREST)
            txt, _, _ = cv2.QRCodeDetector().detectAndDecode(img)
        return txt or None
    except Exception:
        return None


def open_megabox(ctx):
    page = ctx.new_page()
    page.on("dialog", lambda d: (log(f"dialog: {d.message}"), d.dismiss()))
    page.goto(BASE + "/main", wait_until="domcontentloaded", timeout=60000)
    page.wait_for_function("() => typeof simpleLoginWith === 'function'", timeout=60000)
    log("megabox page ready")
    return page


def host(pop):
    try:
        return "" if pop.is_closed() else urlparse(pop.url).hostname or ""
    except Exception:
        return ""


def back_on_megabox(pop):
    return pop.is_closed() or (host(pop).endswith("megabox.co.kr") and "CallBack" in pop.url)


CALLBACK = {"html": None, "done": False}


def _capture_callback(resp):
    try:
        u = urlparse(resp.url)
        if (u.hostname or "").endswith("megabox.co.kr") and u.path.endswith("SimpleLoginCallBack.do") \
                and resp.request.resource_type == "document" and 200 <= resp.status < 300:
            CALLBACK["html"] = resp.text()
            m = re.search(r'if\s*\(\s*"([^"]*)"\s*==\s*"0"', CALLBACK["html"])
            log(f"megabox callback received (result code {m.group(1) if m else '?'})")
    except Exception as e:
        log(f"callback capture failed: {e}")


def finish_from_callback(page):
    """Hand the Kakao result to the main page: fn_LoginWithCallBack(paramMap)."""
    html = CALLBACK["html"]
    if not html or CALLBACK["done"]:
        return
    CALLBACK["done"] = True
    m = re.search(r'if\s*\(\s*"([^"]*)"\s*==\s*"0"\s*\)\s*\{\s*var paramMap\s*=\s*(\{.*?\});', html, re.S)
    if not m:
        log("callback page format not recognised")
        CALLBACK["done"] = False
        CALLBACK["html"] = None
        return
    code, obj = m.group(1), m.group(2)
    if code != "0":
        log(f"Megabox callback says the social login failed (code {code})")
        return
    log("handing Kakao result to Megabox main page (fn_LoginWithCallBack)")
    try:
        page.evaluate("(src) => { const paramMap = (new Function('return ' + src))();"
                      " fn_LoginWithCallBack(paramMap); }", obj)
    except Exception as e:
        log(f"handing result to Megabox failed: {e}")


def open_sns_popup(ctx, page, ty):
    ctx.on("response", _capture_callback)
    with ctx.expect_page(timeout=20000) as pi:
        page.evaluate(f"simpleLoginWith('{ty}')")
    pop = pi.value
    pop.wait_for_load_state("domcontentloaded")
    t0 = time.time()
    while time.time() - t0 < 20 and not pop.is_closed() and host(pop).endswith("megabox.co.kr") \
            and "CallBack" not in pop.url:
        time.sleep(0.3)
    try:
        pop.wait_for_load_state("networkidle", timeout=15000)
    except Exception:
        pass
    log(f"{ty} popup at {host(pop) or 'closed'}")
    return pop


def megabox_messages(page):
    try:
        return page.evaluate("window.__mbMsgs || []")
    except Exception:
        return []


def handle_post_login_prompts(page):
    for f in page.frames:
        try:
            f.evaluate("""() => document.querySelectorAll('.alert-popup .btn-group a, .alert-popup button')
                .forEach(b => { if (/다음에 하기/.test(b.textContent)) $(b).trigger('click'); })""")
        except Exception:
            pass


def wait_logged_in(ctx, page, timeout, tick=None):
    t0 = time.time()
    seen = 0
    while time.time() - t0 < timeout:
        if tick:
            tick()
        finish_from_callback(page)
        handle_post_login_prompts(page)
        msgs = megabox_messages(page)
        for m in msgs[seen:]:
            log(f"megabox says: {m['msg'][:200]}")
            if "캡차" in m["msg"] or "비정상적인 접근" in m["msg"]:
                page.screenshot(path=str(P.state_dir / "login_captcha.png"))
                log("Megabox requires a Turnstile captcha (state/login_captcha.png); needs a human browser")
                return 4
            if "연동된 메가박스 계정이 없습니다" in m["msg"] or "맞지 않습니다" in m["msg"]:
                return 1
        seen = len(msgs)
        if br.session_status(ctx) == "Y":
            return 0
        time.sleep(2)
    return 1


def _save_qr(pop, clip=None, note=""):
    pop.screenshot(path=str(P.qr_png), clip=clip)
    chmod_private(P.qr_png)
    link = decode_qr(P.qr_png)
    if link:
        write_private(P.qr_link, link + "\n")
    status("qr_ready", qr=str(P.qr_png), link=link, note=note)
    return link


def kakao_qr(ctx, page, timeout):
    pop = open_sns_popup(ctx, page, "KAKAO")
    pop.wait_for_load_state("networkidle")
    if back_on_megabox(pop):
        log("Kakao session still valid - no QR needed")
        return wait_logged_in(ctx, page, 60)
    log("Kakao login page open -> QR코드 로그인")
    pop.get_by_text("QR코드 로그인").first.click()
    pop.wait_for_selector("canvas[title*='QR']", timeout=20000)
    try:
        if not pop.is_checked("input[name=staySignedIn]"):
            pop.click("label[for^=staySignedIn]")
    except Exception:
        pass
    last = {"sig": None}

    def tick():
        if pop.is_closed() or not host(pop).endswith("kakao.com"):
            return
        try:
            body = pop.inner_text("body")
            m = re.search(r"남은 시간\s*(\d\d:\d\d)", body)
            if m and m.group(1) == "00:00" or "만료" in body:
                pop.get_by_text("QR코드 새로고침").first.click()
                time.sleep(1)
            for txt in ("동의하고 계속하기", "계속하기"):
                loc = pop.get_by_role("button", name=txt)
                if loc.count():
                    log(f"clicking Kakao '{txt}'")
                    loc.first.click()
            cv = pop.locator("canvas[title*='QR']")
            if cv.count():
                sig = pop.evaluate("() => document.querySelector(\"canvas[title*='QR']\").toDataURL().slice(-200)")
                if sig != last["sig"]:
                    bb = cv.first.bounding_box()
                    pad = 24
                    link = _save_qr(pop, {"x": max(bb["x"] - pad, 0), "y": max(bb["y"] - pad, 0),
                                          "width": bb["width"] + 2 * pad, "height": bb["height"] + 2 * pad},
                                    note=f"remaining {m.group(1) if m else '?'}")
                    last["sig"] = sig
                    log(f"QR ready: {P.qr_png} (KakaoTalk > 더보기 > QR scan); link: {link or '(not decoded)'}")
        except Exception:
            pass
    tick()
    return wait_logged_in(ctx, page, timeout, tick)


def naver_qr(ctx, page, timeout):
    pop = open_sns_popup(ctx, page, "NAVER")
    pop.wait_for_load_state("networkidle")
    if back_on_megabox(pop):
        return wait_logged_in(ctx, page, 60)
    pop.click("#qrcode_login")
    pop.wait_for_load_state("networkidle")
    last = {"t": 0}

    def tick():
        if pop.is_closed() or not host(pop).endswith("naver.com"):
            return
        try:
            btn = pop.get_by_role("button", name="QR 코드 만들기")
            if btn.count() and btn.first.is_visible():
                btn.first.click()
                time.sleep(2)
                last["t"] = 0
            if time.time() - last["t"] > 20 and pop.locator("#qrImage").count():
                num = re.search(r"QR Code\s*(\d{1,3})", pop.inner_text("body"))
                _save_qr(pop, note=f"pick number {num.group(1) if num else '?'} in the Naver app")
                log(f"QR ready: {P.qr_png}; pick number {num.group(1) if num else '?'} in the Naver app")
                last["t"] = time.time()
        except Exception:
            pass
    tick()
    return wait_logged_in(ctx, page, timeout, tick)


def naver_otp(ctx, page, timeout):
    pop = open_sns_popup(ctx, page, "NAVER")
    pop.wait_for_load_state("networkidle")
    if back_on_megabox(pop):
        return wait_logged_in(ctx, page, 60)
    pop.click("#qrcode_login")
    pop.wait_for_load_state("networkidle")
    pop.goto(pop.url.replace("mode=qrcode", "mode=number"), wait_until="networkidle")
    pop.wait_for_selector("#OnetimeCode", timeout=15000)
    P.otp.unlink(missing_ok=True)
    log(f"Naver one-time-number screen ready. Write the number to {P.otp}")
    status("otp_wait", otp_file=str(P.otp))
    t0 = time.time()
    while time.time() - t0 < timeout:
        if P.otp.exists():
            code = re.sub(r"\D", "", P.otp.read_text())
            P.otp.unlink(missing_ok=True)
            if code:
                pop.fill("#OnetimeCode", code)
                pop.click("[id='otnlog.login']")
                log("OTP submitted")
                return wait_logged_in(ctx, page, 60)
        time.sleep(1)
    return 1


def password(ctx, page, timeout, save=False):
    creds = load_creds()
    if creds and all(creds):
        uid, pw = creds
    else:
        if not sys.stdin.isatty():
            log(f"no TTY and no {CREDS_FILE}")
            return 1
        uid = input("Megabox ID: ").strip()
        pw = getpass.getpass("Megabox password: ")
        if save:
            write_private(CREDS_FILE, json.dumps({"id": uid, "pw": pw}))
            log(f"saved credentials to {CREDS_FILE} (600)")
    page.evaluate("() => fn_viewLoginPopup('default', 'pc')")
    page.wait_for_selector("#ibxLoginId", state="visible", timeout=15000)
    page.fill("#ibxLoginId", uid)
    page.fill("#ibxLoginPwd", pw)
    page.evaluate("() => $('#btnLogin').attr('disabled', false)")
    page.click("#btnLogin")
    del pw
    return wait_logged_in(ctx, page, timeout)


def do_login(method="kakao-qr", timeout=300, force=False, save=False, headed=False):
    from playwright.sync_api import sync_playwright
    ensure_state_dir()
    CALLBACK.update(html=None, done=False)
    status("starting", method=method)
    with sync_playwright() as p:
        browser, ctx = br.new_context(p, headless=not headed, use_state=True)
        ctx.add_init_script(br.ALERT_HOOK)
        try:
            if not force and br.session_status(ctx) == "Y":
                log("already logged in")
                br.save_state(ctx)
                status("logged_in", method=method)
                return 0
            page = open_megabox(ctx)
            fn = {"kakao-qr": kakao_qr, "naver-qr": naver_qr, "naver-otp": naver_otp}.get(method)
            rc = fn(ctx, page, timeout) if fn else password(ctx, page, timeout, save)
            for f in (P.qr_png, P.qr_link):
                f.unlink(missing_ok=True)
            if rc == 0:
                time.sleep(2)
                br.save_state(ctx)
                P.logged_out.unlink(missing_ok=True)
                log(f"LOGIN OK - storage state saved to {P.auth}")
                status("logged_in", method=method)
            else:
                log(f"login failed (rc={rc})")
                status("failed", method=method, rc=rc)
            return rc
        finally:
            browser.close()


def check_session() -> str:
    """'Y' / 'N' for the saved storage state (refreshes it when 'Y')."""
    from playwright.sync_api import sync_playwright
    if not P.auth.exists():
        return "N"
    with sync_playwright() as p:
        browser, ctx = br.new_context(p, use_state=True)
        try:
            st = br.session_status(ctx)
            if st == "Y":
                br.save_state(ctx)
            return st
        finally:
            browser.close()
