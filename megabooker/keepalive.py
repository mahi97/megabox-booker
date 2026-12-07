"""Keep the Megabox session in state/auth.json alive.

Every `interval` minutes: load storage state -> POST /sessionChk.do (any authenticated request
refreshes the server's idle timer) -> save the refreshed state. On logout: write state/LOGGED_OUT,
alert once (normal priority), and optionally try a re-login (password if ~/.megabox_creds exists,
else the configured method; a Kakao QR re-login completes silently only while Kakao's own
"stay signed in" session is still valid).
"""
from __future__ import annotations

import time

from . import login
from .alerts import Alerter
from .common import P, log, write_private


def run(cfg=None, interval_min=10.0, relogin="none", relogin_timeout=120, once=False):
    alerter = Alerter(cfg)
    alerted = False
    while True:
        try:
            st = login.check_session()
        except Exception as e:  # noqa: BLE001
            log(f"check error: {type(e).__name__}: {e}")
            st = "ERR"
        if st == "Y":
            log("session OK (loginYn=Y), state refreshed")
            alerted = False
            P.logged_out.unlink(missing_ok=True)
        elif st == "N":
            log("LOGGED OUT (loginYn=N)")
            write_private(P.logged_out, time.strftime("%Y-%m-%d %H:%M:%S\n"))
            if not alerted:
                alerter.safe("Megabox session lost", "keepalive: logged out. Run 'megabooker login' "
                             "(or use the web UI's Login page).", emergency=False)
                alerted = True
            method = "password" if login.load_creds() else relogin
            if method != "none":
                log(f"re-login via {method}")
                try:
                    rc = login.do_login(method, timeout=relogin_timeout, force=True)
                except Exception as e:  # noqa: BLE001
                    rc = 1
                    log(f"re-login error: {type(e).__name__}: {e}")
                log("re-login OK" if rc == 0 else f"re-login failed rc={rc}")
                if rc == 0:
                    alerted = False
        if once:
            return 0 if st == "Y" else 1
        time.sleep(interval_min * 60)
