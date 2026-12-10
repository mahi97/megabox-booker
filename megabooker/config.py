"""Config file (TOML): load, validate with clear errors, save.

The schema is two levels deep (``[section] key = value``); see config.example.toml for every key
with comments. ``load()`` returns a plain nested dict with defaults filled in.
"""
from __future__ import annotations

import copy
import re
import tomllib
from datetime import datetime
from pathlib import Path

from .common import hhmm_to_min, write_private

HALL_FILTERS = {            # name -> regex over theabExpoNm + ' ' + theabKindCd
    "any": r".",
    "dolby": r"DOLBY\s*CINEMA|\bDBC\b",
    "imax": r"IMAX",
    "4dx": r"4DX|MX4D|\b4D\b",
    "comfort": r"컴포트|COMFORT|\bCFT\b",
}
PAYMENT_MODES = ("stop", "joongangpay")
ALERT_SERVICES = ("none", "pushover", "ntfy")
TICKET_TYPES = {"adult": "성인", "youth": "청소년", "senior": "경로"}   # key -> Megabox ticketTypeName
MAX_TICKETS = 8
# top-level keys (before any [section]); provider = which booking site (see docs/EXTENDING.md)
TOP_LEVEL = {"provider": "megabox"}

DEFAULTS = {
    "theater": {"name": "", "brch_no": ""},
    "movie": {"title": "", "movie_no": ""},
    "hall": {"filter": ""},             # mandatory: no default
    "show": {"dates": [], "earliest": "00:00", "latest": "30:00", "preferred_after": "00:00",
             "early_penalty": 3.0, "later_step": 1.5, "date_step": 5.0, "early_wait_s": 120},
    "tickets": {"adult": 2, "youth": 0, "senior": 0},
    "seats": {"group_penalty": 0.5, "spread_weight": 1.0, "gap_weight": 1.5,
              "allowed_group_sizes": [], "max_singles": -1, "include_wheelchair": False,
              "score_csv": "", "ideal_x": 0.5, "ideal_y": 0.67, "x_weight": 0.5,
              "front_weight": 1.3, "back_weight": 1.0, "distance_exponent": 1.6, "aisle_bonus": 0.5},
    "booking": {"auto_buy_top": 60, "top_k": 50, "poll_interval": 2.0, "poll_max": 1800,
                "max_attempts": 30, "queue_timeout": 3600},
    "payment": {"mode": "stop", "auto_pin": True},
    "alerts": {"service": "none", "ntfy_server": "https://ntfy.sh", "ntfy_topic": ""},
}


class ConfigError(ValueError):
    pass


def _num(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def norm_date(d) -> str:
    s = str(d).strip().replace("-", "").replace(".", "").replace("/", "")
    if not re.fullmatch(r"\d{8}", s):
        raise ValueError(f"bad date {d!r} (want YYYY-MM-DD)")
    datetime.strptime(s, "%Y%m%d")
    return s


def merge_defaults(raw: dict) -> dict:
    cfg = copy.deepcopy(DEFAULTS)
    cfg.update(copy.deepcopy(TOP_LEVEL))
    for sec, vals in (raw or {}).items():
        if sec in TOP_LEVEL or sec not in cfg:
            cfg[sec] = vals
            continue
        if isinstance(vals, dict):
            cfg[sec].update(vals)
        else:
            cfg[sec] = vals
    return cfg


def validate(cfg: dict) -> list[str]:
    """Return a list of human-readable problems (empty = valid)."""
    errs = []
    for sec in cfg:
        if sec in TOP_LEVEL:
            continue
        if sec not in DEFAULTS:
            errs.append(f"unknown section [{sec}] (known: {', '.join(DEFAULTS)})")
            continue
        if not isinstance(cfg[sec], dict):
            errs.append(f"[{sec}] must be a table")
            continue
        for k in cfg[sec]:
            if k not in DEFAULTS[sec]:
                errs.append(f"unknown key {sec}.{k} (known: {', '.join(DEFAULTS[sec])})")
    errs += validate_provider(cfg.get("provider", TOP_LEVEL["provider"]))
    if errs:
        return errs
    th, mv, hl, sh, tk, st, bk, pm, al = (cfg[s] for s in DEFAULTS)
    if not str(th["name"]).strip() and not str(th["brch_no"]).strip():
        errs.append("theater: set theater.name (e.g. \"대전신세계\") or theater.brch_no (e.g. \"0028\")")
    if str(th["brch_no"]).strip() and not re.fullmatch(r"\d{4}", str(th["brch_no"]).strip()):
        errs.append(f"theater.brch_no must be 4 digits, got {th['brch_no']!r}")
    if not str(mv["title"]).strip() and not str(mv["movie_no"]).strip():
        errs.append("movie: set movie.title (a keyword of the title) or movie.movie_no")
    elif not str(mv["movie_no"]).strip() and len(str(mv["title"]).strip()) < 2:
        errs.append("movie.title must be at least 2 characters (or set movie.movie_no)")
    for sec, vals in cfg.items():
        if sec in TOP_LEVEL:
            continue
        for k, v in vals.items():
            for item in (v if isinstance(v, list) else [v]):
                if isinstance(item, str) and re.search(r"[\x00-\x1f\x7f]", item):
                    errs.append(f"{sec}.{k} contains a newline or control character")
    f = str(hl["filter"]).strip()
    if not f:
        errs.append(f"hall.filter is required: one of {', '.join(HALL_FILTERS)} or 'regex:<pattern>' "
                    "(use \"any\" only if every hall of the theater is fine)")
    elif f.lower() not in HALL_FILTERS:
        if f.startswith("regex:"):
            try:
                re.compile(f[6:])
            except re.error as e:
                errs.append(f"hall.filter regex invalid: {e}")
        else:
            errs.append(f"hall.filter must be one of {', '.join(HALL_FILTERS)} or 'regex:<pattern>', got {f!r}")
    if not isinstance(sh["dates"], list) or not sh["dates"]:
        errs.append("show.dates must be a non-empty list, e.g. [\"2026-12-20\"]")
    else:
        for d in sh["dates"]:
            try:
                norm_date(d)
            except ValueError as e:
                errs.append(f"show.dates: {e}")
    for k in ("earliest", "latest", "preferred_after"):
        try:
            hhmm_to_min(sh[k])
        except ValueError as e:
            errs.append(f"show.{k}: {e}")
    if not errs and hhmm_to_min(sh["earliest"]) >= hhmm_to_min(sh["latest"]):
        errs.append("show.earliest must be before show.latest")
    for k in ("early_penalty", "later_step", "date_step", "early_wait_s"):
        if not _num(sh[k]) or sh[k] < 0:
            errs.append(f"show.{k} must be a number >= 0")
    counts = {}
    for k in TICKET_TYPES:
        v = tk.get(k, 0)
        if not isinstance(v, int) or isinstance(v, bool) or v < 0:
            errs.append(f"tickets.{k} must be an integer >= 0")
        else:
            counts[k] = v
    total = sum(counts.values())
    if counts and not 1 <= total <= MAX_TICKETS:
        errs.append(f"tickets: total must be 1..{MAX_TICKETS} (Megabox allows max 8 per booking), got {total}")
    for k in ("group_penalty", "spread_weight", "gap_weight", "x_weight", "front_weight", "back_weight"):
        if not _num(st[k]) or st[k] < 0:
            errs.append(f"seats.{k} must be a number >= 0")
    if not _num(st["distance_exponent"]) or not 0.5 <= st["distance_exponent"] <= 4:
        errs.append("seats.distance_exponent must be between 0.5 and 4")
    if not _num(st["aisle_bonus"]):
        errs.append("seats.aisle_bonus must be a number")
    for k in ("ideal_x", "ideal_y"):
        if not _num(st[k]) or not 0 <= st[k] <= 1:
            errs.append(f"seats.{k} must be between 0 and 1")
    gs = st["allowed_group_sizes"]
    if not isinstance(gs, list) or any(not isinstance(x, int) or not 1 <= x <= MAX_TICKETS for x in gs):
        errs.append("seats.allowed_group_sizes must be a list of integers 1..8 (empty = automatic)")
    elif not isinstance(st["max_singles"], int) or isinstance(st["max_singles"], bool) or st["max_singles"] < -1:
        errs.append("seats.max_singles must be -1 (auto) or an integer >= 0")
    elif total and 1 <= total <= MAX_TICKETS:
        from .ranking import auto_max_singles, default_sizes, partitions
        sizes = list(gs) or default_sizes(total)
        ms = st["max_singles"] if st["max_singles"] >= 0 else auto_max_singles(total, sizes, bool(gs))
        if not partitions(total, sizes, ms):
            errs.append(f"seats: {total} tickets cannot be split into groups of {sorted(set(sizes))} with at most "
                        f"{ms} single seat(s); add sizes (list 1 explicitly to allow singles) or raise max_singles")
    if not isinstance(st["include_wheelchair"], bool):
        errs.append("seats.include_wheelchair must be true/false")
    for k, lo in (("auto_buy_top", 0), ("top_k", 1), ("max_attempts", 1)):
        if not isinstance(bk[k], int) or bk[k] < lo:
            errs.append(f"booking.{k} must be an integer >= {lo}")
    for k in ("poll_interval", "poll_max", "queue_timeout"):
        if not _num(bk[k]) or bk[k] <= 0:
            errs.append(f"booking.{k} must be a number > 0")
    if _num(bk["poll_interval"]) and 0 < bk["poll_interval"] < 1:
        errs.append("booking.poll_interval below 1 s is not allowed (be gentle with the server)")
    if pm["mode"] not in PAYMENT_MODES:
        errs.append(f"payment.mode must be one of {PAYMENT_MODES}")
    if not isinstance(pm["auto_pin"], bool):
        errs.append("payment.auto_pin must be true/false")
    if al["service"] not in ALERT_SERVICES:
        errs.append(f"alerts.service must be one of {ALERT_SERVICES}")
    if al["service"] == "ntfy" and not str(al["ntfy_topic"]).strip():
        errs.append("alerts.ntfy_topic is required for ntfy (pick a long random topic name)")
    return errs


def validate_provider(name) -> list[str]:
    from .providers import available
    if not isinstance(name, str) or name not in available():
        return [f"provider must be one of {', '.join(available())}, got {name!r}"]
    return []


def ticket_counts(cfg) -> dict[str, int]:
    return {k: int(cfg["tickets"].get(k, 0)) for k in TICKET_TYPES if int(cfg["tickets"].get(k, 0)) > 0}


def total_tickets(cfg) -> int:
    return sum(ticket_counts(cfg).values())


def load(path) -> dict:
    path = Path(path)
    if not path.exists():
        raise ConfigError(f"config file {path} not found (copy config.example.toml or run 'megabooker setup')")
    try:
        raw = tomllib.loads(path.read_text(encoding="utf-8"))
    except tomllib.TOMLDecodeError as e:
        raise ConfigError(f"{path}: TOML syntax error: {e}") from None
    return from_dict(raw, base_dir=path.parent)


def from_dict(raw: dict, base_dir=".") -> dict:
    cfg = merge_defaults(raw)
    errs = validate_with_dir(cfg, base_dir)
    if errs:
        raise ConfigError("invalid config:\n  - " + "\n  - ".join(errs))
    cfg["show"]["dates"] = [norm_date(d) for d in cfg["show"]["dates"]]
    cfg["_dir"] = str(Path(base_dir).resolve())
    return cfg


def validate_with_dir(cfg, base_dir):
    c = {k: v for k, v in cfg.items() if k != "_dir"}
    errs = validate(c)
    st = c.get("seats", {})
    if isinstance(st, dict) and st.get("score_csv"):
        p = Path(str(st["score_csv"])).expanduser()
        if not p.is_absolute():
            p = Path(base_dir) / p
        errs = [e for e in errs if not e.startswith("seats.score_csv")]
        if not p.exists():
            errs.append(f"seats.score_csv file not found: {p}")
    return errs


def _toml_value(v):
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, (int, float)):
        return repr(v)
    if isinstance(v, list):
        return "[" + ", ".join(_toml_value(x) for x in v) + "]"
    s = str(v)
    out = []
    for ch in s:
        if ch == "\\":
            out.append("\\\\")
        elif ch == '"':
            out.append('\\"')
        elif ch == "\n":
            out.append("\\n")
        elif ch == "\t":
            out.append("\\t")
        elif ord(ch) < 0x20 or ord(ch) == 0x7f:
            out.append(f"\\u{ord(ch):04x}")
        else:
            out.append(ch)
    return '"' + "".join(out) + '"'


def dumps(cfg: dict) -> str:
    out = ["# megabooker config (written by megabooker). See config.example.toml for comments.", ""]
    for k, default in TOP_LEVEL.items():
        out.append(f"{k} = {_toml_value(cfg.get(k, default))}")
    out.append("")
    for sec in DEFAULTS:
        out.append(f"[{sec}]")
        for k in DEFAULTS[sec]:
            if k in cfg.get(sec, {}):
                out.append(f"{k} = {_toml_value(cfg[sec][k])}")
        out.append("")
    return "\n".join(out)


def save(cfg: dict, path) -> None:
    """Validate, then write. Raises ConfigError (nothing written) if invalid."""
    clean = {k: v for k, v in cfg.items() if not k.startswith("_")}
    merged = merge_defaults(clean)
    errs = validate_with_dir(merged, Path(path).parent)
    if errs:
        raise ConfigError("invalid config:\n  - " + "\n  - ".join(errs))
    write_private(Path(path), dumps(merged))


def hall_regex(cfg) -> re.Pattern:
    f = str(cfg["hall"]["filter"]).strip()
    if f.startswith("regex:"):
        return re.compile(f[6:], re.I)
    return re.compile(HALL_FILTERS[f.lower()], re.I)


def resolve_path(cfg, p) -> Path:
    p = Path(str(p)).expanduser()
    return p if p.is_absolute() else Path(cfg.get("_dir", ".")) / p
