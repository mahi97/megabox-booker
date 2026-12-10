#!/usr/bin/env python3
"""Privacy / secret scan for megabooker: run before every commit and in CI.

    python scripts/secret_scan.py               # tracked files (git ls-files)
    python scripts/secret_scan.py --untracked   # + untracked files that are not ignored
    python scripts/secret_scan.py PATH ...      # only these files

Flags files that must never be in the repo (state/, auth.json, japay_pin, alert keys, personal
config, screenshots outside docs/images) and text that looks like a secret or personal data
(API tokens, Pushover/ntfy keys, private keys, a saved browser session, a 6-digit PIN, real email
addresses, absolute home-directory paths). Exit code 0 = clean, 1 = findings.

A line can opt out with the marker  secret-scan: ignore  (use it only for obvious fakes).
"""
from __future__ import annotations

import argparse
import re
import subprocess
import sys
from pathlib import Path, PurePosixPath

ROOT = Path(__file__).resolve().parents[1]
IGNORE_MARK = "secret-scan: ignore"
SELF = "scripts/secret_scan.py"

# ------------------------------------------------------------ path rules --
FORBIDDEN_NAMES = {"auth.json", "japay_pin", "pushover.json", "ntfy.json", ".megabox_creds",
                   "config.toml", "rescue_status.json", "rescue_cmd", "supervisor.json",
                   "login_qr.png", "login_qr.txt"}
IMAGE_EXT = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp"}
IMAGE_DIRS = ("docs/images/",)


def path_problems(rel: str) -> list[str]:
    p = PurePosixPath(rel)
    out = []
    if "state" in p.parts[:-1] or rel.startswith("state/"):
        out.append("file inside a state/ folder (login session, PIN, alert keys, logs)")
    if p.name in FORBIDDEN_NAMES:
        out.append(f"{p.name} must never be committed")
    if p.name.endswith(".local.toml"):
        out.append("personal *.local.toml config")
    if p.suffix.lower() == ".log":
        out.append("log file (may contain seats, transNo, session data)")
    if p.suffix.lower() in IMAGE_EXT and not rel.startswith(IMAGE_DIRS):
        out.append("image outside docs/images/ (screenshots can show personal data)")
    return out


# --------------------------------------------------------- content rules --
ALLOWED_EMAIL = re.compile(r"(noreply@anthropic\.com|@users\.noreply\.github\.com|@example\.(com|org|net)"
                           r"|^git@github\.com|@localhost)$", re.I)
FAKE_PINS = {"000000", "111111", "123456", "654321", "999999"}
HOME_OK = {"you", "user", "username", "me", "name", "runner", "<user>", "your-name", "yourname", "..."}

CONTENT_RULES = [
    ("private key", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")),
    ("GitHub token", re.compile(r"\b(gh[pousr]_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{40,})\b")),
    ("AWS access key", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("Slack token", re.compile(r"\bxox[abprs]-[A-Za-z0-9-]{10,}")),
    ("API key (sk-...)", re.compile(r"\bsk-(ant-)?[A-Za-z0-9_-]{24,}")),
    ("Google API key", re.compile(r"\bAIza[0-9A-Za-z_-]{35}\b")),
    ("ntfy access token", re.compile(r"\btk_[a-z0-9]{29}\b")),
    ("Pushover key", re.compile(r"(?i)[\"']?(pushover[_ -]?)?(user|token|app[_ -]?token|user[_ -]?key)[\"']?\s*[:=]\s*"
                                r"[\"']?[a-z0-9]{30}\b")),
    ("saved browser session (Playwright storage state)", re.compile(r"\"cookies\"\s*:\s*\[\s*\{\s*\"name\"")),
    ("Megabox / Kakao session cookie", re.compile(r"(?i)\b(JSESSIONID|_kawlt|_kahai|_karmt|SESSION)\s*[=:]\s*\"?[A-Za-z0-9._-]{16,}")),
    ("password assignment", re.compile(r"(?i)[\"']?(pw|passwd|password)[\"']?\s*[:=]\s*[\"'][^\"'\s<>{}$]{6,}[\"']")),
]
PIN_RE = re.compile(r"(?i)\b(japay_pin|pin)[\"']?\s*[:=]\s*[\"']?(\d{6})\b")
EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
HOME_RE = re.compile(r"(?:/home/|/Users/|[A-Za-z]:\\\\?Users\\\\?)([^/\\\s\"'`<>)]+)")


def content_problems(text: str) -> list[tuple[int, str]]:
    out = []
    for no, line in enumerate(text.splitlines(), 1):
        if IGNORE_MARK in line:
            continue
        for what, rx in CONTENT_RULES:
            if rx.search(line):
                out.append((no, what))
        for m in PIN_RE.finditer(line):
            if m.group(2) not in FAKE_PINS:
                out.append((no, "6-digit PIN"))
        for m in EMAIL_RE.finditer(line):
            if not ALLOWED_EMAIL.search(m.group(0)):
                out.append((no, f"email address {m.group(0)}"))
        for m in HOME_RE.finditer(line):
            if m.group(1).lower() not in HOME_OK and not m.group(1).startswith(("$", "%", "<", "{")):
                out.append((no, "absolute home-directory path (use a relative path or ~)"))
    return out


# ---------------------------------------------------------------- driver --
def git_files(untracked: bool) -> list[str]:
    cmd = ["git", "-C", str(ROOT), "ls-files", "-z"]
    files = subprocess.run(cmd, capture_output=True, check=True).stdout.decode().split("\0")
    if untracked:
        files += subprocess.run(cmd + ["--others", "--exclude-standard"], capture_output=True,
                                check=True).stdout.decode().split("\0")
    return sorted({f for f in files if f and (ROOT / f).is_file()})


def scan(paths: list[str]) -> list[str]:
    findings = []
    for rel in paths:
        rel = Path(rel).resolve().relative_to(ROOT).as_posix() if Path(rel).is_absolute() else rel.replace("\\", "/")
        for why in path_problems(rel):
            findings.append(f"{rel}: {why}")
        if rel == SELF:
            continue
        data = (ROOT / rel).read_bytes()
        if b"\0" in data[:4096]:
            continue                                   # binary: covered by the path rules
        text = data.decode("utf-8", "replace")
        for no, why in content_problems(text):
            findings.append(f"{rel}:{no}: {why}")
    return findings


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("paths", nargs="*", help="files to scan (default: every tracked file)")
    ap.add_argument("--untracked", action="store_true", help="also scan untracked, non-ignored files")
    a = ap.parse_args(argv)
    paths = a.paths or git_files(a.untracked)
    findings = scan(paths)
    for f in findings:
        print(f"SECRET-SCAN: {f}")
    print(f"secret scan: {len(paths)} files, {len(findings)} finding(s)")
    return 1 if findings else 0


if __name__ == "__main__":
    sys.exit(main())
