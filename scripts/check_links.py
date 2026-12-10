#!/usr/bin/env python3
"""Check that relative links in the docs resolve (files and #anchors).

    python scripts/check_links.py            # every tracked *.md, *.html and llms.txt
    python scripts/check_links.py FILE ...

Markdown links/images, HTML href/src. External (http, mailto) links are not fetched.
Anchors are checked for Markdown targets using GitHub's heading slugs. Exit 1 on broken links.
"""
from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MD_LINK = re.compile(r"!?\[[^\]]*\]\(\s*<?([^)\s>]+)>?(?:\s+\"[^\"]*\")?\s*\)")
HTML_LINK = re.compile(r"""(?:href|src)\s*=\s*["']([^"']+)["']""", re.I)
FENCE = re.compile(r"^\s*(```|~~~)")


def slug(heading: str) -> str:
    h = re.sub(r"<[^>]+>", "", heading).strip().lower()
    h = re.sub(r"[^\w\- ]", "", h)
    return h.replace(" ", "-")


def anchors(path: Path) -> set[str]:
    out, seen, fenced = set(), {}, False
    for line in path.read_text(encoding="utf-8").splitlines():
        if FENCE.match(line):
            fenced = not fenced
            continue
        m = re.match(r"^#{1,6}\s+(.*?)\s*#*\s*$", line)
        if m and not fenced:
            s = slug(m.group(1))
            n = seen.get(s, 0)
            out.add(s if n == 0 else f"{s}-{n}")
            seen[s] = n + 1
    out.update(re.findall(r"""(?:id|name)\s*=\s*["']([^"']+)["']""", path.read_text(encoding="utf-8")))
    return out


def links(path: Path):
    text = path.read_text(encoding="utf-8")
    if path.suffix == ".html":
        yield from ((text[:m.start()].count("\n") + 1, m.group(1)) for m in HTML_LINK.finditer(text))
        return
    fenced = False
    for no, line in enumerate(text.splitlines(), 1):
        if FENCE.match(line):
            fenced = not fenced
            continue
        if fenced:
            continue
        line = re.sub(r"`[^`]*`", "", line)
        for m in MD_LINK.finditer(line):
            yield no, m.group(1)
        for m in HTML_LINK.finditer(line):
            yield no, m.group(1)


def check(path: Path) -> list[str]:
    bad = []
    for no, url in links(path):
        if re.match(r"^[a-z][a-z0-9+.-]*:", url, re.I) or url.startswith("//"):
            continue                                   # http(s), mailto, data: ...
        target, _, frag = url.partition("#")
        dest = (path.parent / target).resolve() if target else path
        rel = path.relative_to(ROOT)
        if not dest.exists():
            bad.append(f"{rel}:{no}: missing {url}")
            continue
        if frag and dest.suffix == ".md" and frag not in anchors(dest):
            bad.append(f"{rel}:{no}: no anchor #{frag} in {dest.relative_to(ROOT)}")
    return bad


def default_files() -> list[Path]:
    out = subprocess.run(["git", "-C", str(ROOT), "ls-files", "--cached", "--others", "--exclude-standard"],
                         capture_output=True, text=True, check=True).stdout.split()
    keep = [f for f in out if f.endswith((".md", ".html")) or f == "llms.txt"]
    return [ROOT / f for f in sorted(set(keep)) if (ROOT / f).is_file()
            and not f.startswith(("megabooker/", "examples/"))]


def main(argv=None) -> int:
    files = [Path(a).resolve() for a in (argv if argv is not None else sys.argv[1:])] or default_files()
    bad, n = [], 0
    for f in files:
        n += sum(1 for _ in links(f))
        bad += check(f)
    for b in bad:
        print(f"BROKEN: {b}")
    print(f"link check: {len(files)} files, {n} links, {len(bad)} broken")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
