"""Poll until showtimes for the configured movie/hall/dates appear; alert and exit 0.

Independent of the booker (no login, no browser): a second line of defence that rings your
phone the moment tickets go on sale.
"""
from __future__ import annotations

import random
import time

from .alerts import Alerter
from .common import log
from .net import BASE, fetch_shows, resolve_brch_no


def run(cfg, interval=15.0, alert=True, max_s=None):
    brch_no, brch_name = resolve_brch_no(cfg)
    dates = cfg["show"]["dates"]
    log(f"watching {brch_name} ({brch_no}) {cfg['movie']['title'] or cfg['movie']['movie_no']} "
        f"hall={cfg['hall']['filter']} dates={dates} every ~{interval}s")
    alerter = Alerter(cfg)
    t0 = time.time()
    while True:
        try:
            found = []
            for d in dates:
                found += fetch_shows(cfg, brch_no, d)
            if found:
                lines = [f"{x['playDe']} {x['playStartTime']} {x.get('theabExpoNm', '')} "
                         f"({x.get('restSeatCnt')}/{x.get('totSeatCnt')} left)" for x in found]
                log("OPEN! " + "; ".join(lines))
                if alert:
                    for _ in range(720):                       # keep trying for ~1 hour
                        if alerter.safe("Megabox ON SALE", f"{brch_name}: " + ", ".join(lines),
                                        emergency=True, url=BASE + "/booking", tries=1):
                            return 0
                        time.sleep(5)
                    log("ALERT NEVER SENT")
                    return 1
                return 0
        except Exception as e:  # noqa: BLE001  network blips: keep watching
            log(f"error: {e}")
        if max_s and time.time() - t0 > max_s:
            return 2
        time.sleep(interval * random.uniform(0.8, 1.25))
