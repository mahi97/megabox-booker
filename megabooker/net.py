"""Anonymous, read-only Megabox JSON APIs over a small keep-alive connection pool.

http.client never stores or sends cookies, so everything here stays anonymous (no login).
Used for: theater list, schedule, seat map. Hedged requests (a duplicate fired if the first has
not answered after HEDGE_AFTER s) are only used for the read-only seat map.
"""
from __future__ import annotations

import difflib
import html
import http.client
import json
import re
import socket
import ssl
import threading
import unicodedata
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from concurrent.futures import TimeoutError as FuturesTimeout
from datetime import datetime

from .common import log

BASE = "https://www.megabox.co.kr"
HOST = "www.megabox.co.kr"
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")
CONNECT_TIMEOUT = 1.5
READ_TIMEOUT = 4.0
HEDGE_AFTER = 0.4
_POOL_MAX = 16

SCHEDULE_PATH = "/on/oh/ohc/Brch/schedulePage.do"
SEATS_PATH = "/on/oh/ohz/PcntSeatChoi/selectSeatList.do"
THEATER_LIST_PATH = "/theater/list"


class HTTPStatusError(Exception):
    def __init__(self, status, path, body=b""):
        super().__init__(f"HTTP {status} for {path}: {body[:200]!r}")
        self.status = status


class _Conn(http.client.HTTPSConnection):
    def connect(self):
        sock = socket.create_connection((self.host, self.port), CONNECT_TIMEOUT)
        sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        try:
            sock.settimeout(CONNECT_TIMEOUT)
            self.sock = self._context.wrap_socket(sock, server_hostname=self.host)
        except BaseException:
            sock.close()
            raise
        self.sock.settimeout(READ_TIMEOUT)


_SSL_CTX = ssl.create_default_context()
_pool: list = []
_pool_lock = threading.Lock()
_hedge_pool = ThreadPoolExecutor(max_workers=24, thread_name_prefix="mbhttp")


def _get_conn():
    with _pool_lock:
        if _pool:
            return _pool.pop(), True
    return _Conn(HOST, 443, timeout=READ_TIMEOUT, context=_SSL_CTX), False


def _put_conn(c):
    with _pool_lock:
        if len(_pool) < _POOL_MAX:
            _pool.append(c)
            return
    c.close()


def _request_once(method, path, data, headers):
    c, reused = _get_conn()
    try:
        c.request(method, path, data, headers)
        r = c.getresponse()
        body = r.read()
    except Exception as e:
        c.close()
        e.mb_reused = reused
        raise
    if r.will_close:
        c.close()
    else:
        _put_conn(c)
    if r.status != 200:
        raise HTTPStatusError(r.status, path, body)
    return body


def _request(method, path, data=None, referer=BASE + "/booking", json_body=True):
    """One logical request: a stale pooled connection is replaced for free, a network
    error/timeout gets ONE retry on a fresh connection, HTTP status errors are raised."""
    headers = {"User-Agent": UA, "Referer": referer, "Accept-Encoding": "identity"}
    if json_body:
        headers.update({"Content-Type": "application/json;charset=UTF-8", "X-Requested-With": "XMLHttpRequest"})
    retries, stale_ok = 1, True
    while True:
        try:
            return _request_once(method, path, data, headers)
        except HTTPStatusError:
            raise
        except (OSError, http.client.HTTPException) as e:
            stale = getattr(e, "mb_reused", False) and isinstance(
                e, (http.client.RemoteDisconnected, BrokenPipeError, ConnectionResetError, http.client.BadStatusLine))
            if stale and stale_ok:
                stale_ok = False
                continue
            if retries <= 0:
                raise
            retries -= 1
            log(f"http retry {path.rsplit('/', 1)[-1]} after {type(e).__name__}: {e}")


def _post_raw(path, body, referer):
    return json.loads(_request("POST", path, json.dumps(body).encode(), referer))


def post_json(path, body, referer=BASE + "/booking", hedge_after=None):
    if not hedge_after:
        return _post_raw(path, body, referer)
    first = _hedge_pool.submit(_post_raw, path, body, referer)
    try:
        return first.result(timeout=hedge_after)
    except FuturesTimeout:
        pass
    pending = {first, _hedge_pool.submit(_post_raw, path, body, referer)}
    err = None
    while pending:
        done, pending = wait(pending, return_when=FIRST_COMPLETED)
        for f in done:
            if f.exception() is None:
                return f.result()
            err = f.exception()
    raise err


# ---------------------------------------------------------------- schedule --
def fetch_schedule_raw(brch_no: str, play_de: str) -> dict:
    """megaMap of schedulePage.do: movieFormList (all shows that day) + movieFormDeList (dates)."""
    d = post_json(SCHEDULE_PATH, {
        "masterType": "brch", "detailType": "area", "brchNo": brch_no, "firstAt": "N",
        "brchNo1": brch_no, "crtDe": datetime.now().strftime("%Y%m%d"), "playDe": play_de})
    return d.get("megaMap") or {}


# ------------------------------------------------------------------ movies --
MOVIE_LIST_PATH = "/on/oh/oha/Movie/selectMovieList.do"
# kind -> (pageType, onairYn), as the site's /movie (박스오피스) and /movie/comingsoon (상영예정작) tabs send them
MOVIE_KINDS = {"now": ("ticketing", "N"), "soon": ("rfilmDe", "MSC02")}


def parse_movie_list(d: dict) -> dict:
    out = []
    for m in d.get("movieList") or []:
        rd = str(m.get("rfilmDeReal") or "").strip()
        out.append({
            "movie_no": m.get("rpstMovieNo") or m.get("movieNo"),     # base number: matches every format
            "title": html.unescape(m.get("movieNm") or ""),
            "release": f"{rd[:4]}-{rd[4:6]}-{rd[6:8]}" if len(rd) == 8 else (m.get("rfilmDe") or "").replace(".", "-"),
            "rating": m.get("admisClassNm") or "",
            "bookable": (m.get("bokdAbleYn") or m.get("bokdAbleAt")) == "Y",
            "status": m.get("movieStatNm") or ("상영예정" if m.get("movieStatCd") == "MSC02" else "상영중"),
            "has_schedule": m.get("schdlYn") == "Y",
        })
    total = int(d.get("totCnt") or ((d.get("movieList") or [{}])[0].get("totCnt") or len(out)))
    return {"total": total, "movies": out}


def movie_list(kind: str = "now", query: str = "", page: int = 1, per_page: int = 60) -> dict:
    """Movies from the site's own movie pages. kind: 'now' (box office, bookable) or 'soon'
    (coming soon: pre-sales and not-yet-bookable titles). Returns {"total", "page", "movies": [
    {"movie_no" (base/rpst number), "title", "release" YYYY-MM-DD, "rating", "bookable", "status",
    "has_schedule"}]}."""
    page_type, onair = MOVIE_KINDS[kind]
    d = post_json(MOVIE_LIST_PATH, {"currentPage": str(page), "recordCountPerPage": str(per_page),
                                    "pageType": page_type, "ibxMovieNmSearch": query, "onairYn": onair,
                                    "specialType": "", "specialYn": "N"}, referer=BASE + "/movie")
    r = parse_movie_list(d)
    r["page"] = page
    return r


def merge_movies(*lists) -> list[dict]:
    """Merge 'now' and 'soon' lists, one entry per movie_no, sorted by release date."""
    seen = {}
    for lst in lists:
        for m in lst:
            seen.setdefault(m["movie_no"], m)
    return sorted(seen.values(), key=lambda m: (m["release"] or "9999", m["title"]))


def movie_matches(show: dict, title: str = "", movie_no: str = "") -> bool:
    """movie_no matches the schedule row's rpstMovieNo (base number from the movie list: every
    format - 2D, Dolby, Infinity Vision, dubbed ...) or, as a fallback, its format-specific movieNo."""
    if movie_no:
        return show.get("rpstMovieNo") == movie_no or show.get("movieNo") == movie_no
    t = norm_text(title)
    return bool(t) and (t in norm_text(show.get("movieNm") or "") or t in norm_text(show.get("movieEngNm") or ""))


def hall_text(show: dict) -> str:
    return f"{html.unescape(show.get('theabExpoNm') or '')} {show.get('theabKindCd') or ''}"


def filter_shows(shows, title="", movie_no="", hall_re=None):
    out = []
    for x in shows:
        if not movie_matches(x, title, movie_no):
            continue
        if hall_re is not None and not hall_re.search(hall_text(x)):
            continue
        out.append(x)
    return out


class AmbiguousMovie(ValueError):
    pass


def movie_key(show: dict) -> str:
    return show.get("rpstMovieNo") or show.get("movieNo") or ""


def check_movie_unique(cfg, shows):
    """Refuse a title keyword that matches more than one movie (different rpstMovieNo) unless
    movie.movie_no pins one. Raises AmbiguousMovie listing the candidates."""
    if str(cfg["movie"].get("movie_no") or "").strip():
        return
    groups = {}
    for x in shows:
        groups.setdefault(movie_key(x), set()).add(html.unescape(x.get("movieNm") or ""))
    if len(groups) > 1:
        cands = "; ".join(f"{' / '.join(sorted(v))} (movie_no = \"{k}\")" for k, v in sorted(groups.items()))
        raise AmbiguousMovie(f"movie.title {cfg['movie']['title']!r} matches {len(groups)} different movies: "
                             f"{cands}. Set movie.movie_no to one of them.")


def fetch_shows(cfg, brch_no: str, play_de: str):
    from .config import hall_regex
    m = fetch_schedule_raw(brch_no, play_de)
    shows = filter_shows(m.get("movieFormList") or [], cfg["movie"]["title"], cfg["movie"]["movie_no"],
                         hall_regex(cfg))
    for x in shows:
        x.setdefault("playDe", play_de)
    check_movie_unique(cfg, shows)
    return shows


# ---------------------------------------------------------------- seat map --
def fetch_seats(play_schdl_no: str, brch_no: str, hedge_after=HEDGE_AFTER) -> dict:
    return post_json(SEATS_PATH, {"playSchdlNo": play_schdl_no, "brchNo": brch_no}, hedge_after=hedge_after)


# ---------------------------------------------------------------- theaters --
_THEATER_RE = re.compile(r'brchNo=(\d{4})"[^>]*>([^<]+)<')


def parse_theater_list(page_html: str) -> list[dict]:
    seen, out = set(), []
    for no, name in _THEATER_RE.findall(page_html):
        name = html.unescape(name).strip()
        if no not in seen:
            seen.add(no)
            out.append({"brch_no": no, "name": name})
    return out


def fetch_theaters() -> list[dict]:
    body = _request("GET", THEATER_LIST_PATH, None, referer=BASE + "/", json_body=False)
    return parse_theater_list(body.decode("utf-8", "replace"))


def norm_text(s: str) -> str:
    s = unicodedata.normalize("NFC", html.unescape(s or "")).lower()
    return re.sub(r"[\s\-_()&#;:·.,'\"]+", "", s)


def match_theater(query: str, theaters: list[dict], n=5, strict=False):
    """-> (exact match or None, suggestions). Exact = unique normalised substring/equality hit.
    strict=True (used before booking): an equality hit does not count if other theater names also
    contain the query (e.g. "대전" vs "대전신세계아트앤사이언스") - set theater.brch_no instead."""
    q = norm_text(query)
    if not q:
        return None, []
    if re.fullmatch(r"\d{4}", query.strip()):
        hit = [t for t in theaters if t["brch_no"] == query.strip()]
        return (hit[0] if hit else None), hit
    names = {t["brch_no"]: norm_text(t["name"]) for t in theaters}
    eq = [t for t in theaters if names[t["brch_no"]] == q]
    sub = [t for t in theaters if q in names[t["brch_no"]]]
    if len(eq) == 1 and (not strict or len(sub) == 1):
        return eq[0], eq
    if len(eq) == 1:
        return None, eq + [t for t in sub if t not in eq][: n - 1]
    if len(sub) == 1:
        return sub[0], sub
    scored = sorted(theaters, key=lambda t: -difflib.SequenceMatcher(None, q, names[t["brch_no"]]).ratio())
    sugg = (sub or []) + [t for t in scored if t not in sub]
    return None, sugg[:n]


def resolve_brch_no(cfg, theaters=None) -> tuple[str, str]:
    """-> (brch_no, display name). Raises ValueError with suggestions if ambiguous/unknown."""
    no = str(cfg["theater"].get("brch_no") or "").strip()
    name = str(cfg["theater"].get("name") or "").strip()
    if no:
        return no, name or no
    theaters = theaters if theaters is not None else fetch_theaters()
    hit, sugg = match_theater(name, theaters, strict=True)
    if hit:
        return hit["brch_no"], hit["name"]
    s = ", ".join(f"{t['name']} ({t['brch_no']})" for t in sugg) or "none"
    raise ValueError(f"theater {name!r} is not found or ambiguous; candidates: {s}. "
                     f"Set theater.brch_no (4 digits) to pick one.")
