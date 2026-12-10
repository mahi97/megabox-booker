#!/usr/bin/env python3
"""Copy megabooker's agent skills (skills/*/SKILL.md) to where OpenAI Codex discovers them.

    python scripts/install_codex_skills.py           # -> $CODEX_HOME/skills (default ~/.codex/skills)
    python scripts/install_codex_skills.py --dest DIR

Inside this checkout no install is needed: `.agents/skills` is a symlink to `skills/`, which Codex
discovers (checked with Codex CLI 0.125). This script is for using the skills in *other* folders,
and for Windows checkouts where git did not create the symlink. It copies (works everywhere);
re-run after `git pull`. Claude Code users install the plugin instead (see AGENTS.md).
"""
from __future__ import annotations

import argparse
import os
import shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--dest", help="install into this skills directory")
    a = ap.parse_args(argv)
    if a.dest:
        dest = Path(a.dest).expanduser()
    else:
        dest = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex") / "skills"
    if dest.resolve() == (ROOT / "skills").resolve():
        print(f"{dest} is this repo's skills/ folder (e.g. via the .agents/skills symlink): nothing to do")
        return 0
    dest.mkdir(parents=True, exist_ok=True)
    for src in sorted((ROOT / "skills").glob("*/SKILL.md")):
        target = dest / src.parent.name
        if target.is_symlink() or target.is_file():
            target.unlink()
        elif target.exists():
            shutil.rmtree(target)
        shutil.copytree(src.parent, target)
        print(f"installed {src.parent.name} -> {target}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
