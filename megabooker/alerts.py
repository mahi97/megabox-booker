"""Phone alerts: Pushover (emergency priority rings through silent mode) or ntfy.

Secrets never go in the config file:
  Pushover: state/pushover.json = {"user": "<user key>", "token": "<app token>"}  (chmod 600)
  ntfy:     topic in [alerts] ntfy_topic (treat it like a password: long and random);
            optional state/ntfy.json = {"token": "<access token>"} for protected servers.
"""
from __future__ import annotations

import json
import time
import urllib.parse
import urllib.request

from .common import P, log, read_json

RETRY, EXPIRE = 30, 3600


def send_pushover(title, message, emergency=True, url=None):
    k = read_json(P.pushover)
    if not k or not k.get("user") or not k.get("token"):
        raise RuntimeError(f"missing {P.pushover} with user/token")
    data = {"token": k["token"], "user": k["user"], "title": title[:250], "message": message[:1024],
            "priority": 2 if emergency else 1, "sound": "persistent" if emergency else "siren"}
    if emergency:
        data.update(retry=RETRY, expire=EXPIRE)
    if url:
        data["url"] = url
    req = urllib.request.Request("https://api.pushover.net/1/messages.json",
                                 data=urllib.parse.urlencode(data).encode())
    with urllib.request.urlopen(req, timeout=15) as r:
        return json.load(r)


def send_ntfy(server, topic, title, message, emergency=True, url=None):
    if not topic:
        raise RuntimeError("alerts.ntfy_topic not set")
    headers = {"Title": title[:250].encode("utf-8").decode("latin-1", "replace"),
               "Priority": "urgent" if emergency else "high", "Tags": "rotating_light" if emergency else "bell"}
    if url:
        headers["Click"] = url
    tok = (read_json(P.ntfy) or {}).get("token")
    if tok:
        headers["Authorization"] = f"Bearer {tok}"
    req = urllib.request.Request(server.rstrip("/") + "/" + urllib.parse.quote(topic),
                                 data=f"{title}\n{message}"[:4000].encode(), headers=headers, method="POST")
    with urllib.request.urlopen(req, timeout=15) as r:
        return r.status


class Alerter:
    def __init__(self, cfg=None, muted=False):
        a = (cfg or {}).get("alerts", {"service": "none"})
        self.service = a.get("service", "none")
        self.server = a.get("ntfy_server", "https://ntfy.sh")
        self.topic = a.get("ntfy_topic", "")
        self.muted = muted

    def send(self, title, message, emergency=True, url=None):
        if self.muted or self.service == "none":
            log(f"(alert not sent: service={self.service}{' muted' if self.muted else ''}) {title}: {message[:200]}")
            return None
        if self.service == "pushover":
            return send_pushover(title, message, emergency, url)
        return send_ntfy(self.server, self.topic, title, message, emergency, url)

    def safe(self, title, message, emergency=True, url=None, tries=5, pause=3.0) -> bool:
        """Never raises; retries so one network blip does not lose the alert."""
        for i in range(1, tries + 1):
            try:
                if self.send(title, message, emergency=emergency, url=url) is None:
                    return True           # service none / muted: nothing to deliver (send() logged it)
                log(f"alert sent: {title}")
                return True
            except Exception as e:  # noqa: BLE001
                log(f"alert failed, try {i}/{tries} ({type(e).__name__}: {e})")
                if i < tries:
                    time.sleep(pause)
        return False
