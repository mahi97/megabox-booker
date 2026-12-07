#!/usr/bin/env python3
"""Cross-platform installer (Linux, macOS, Windows):

    python install.py            # creates .venv, installs megabooker + deps, downloads Chromium
    python install.py --no-browser

Afterwards run megabooker from the venv:
    Linux/macOS:  .venv/bin/megabooker setup
    Windows:      .venv\\Scripts\\megabooker setup
"""
import argparse
import os
import subprocess
import sys
import venv
from pathlib import Path

ROOT = Path(__file__).resolve().parent
VENV = ROOT / ".venv"


def vpy():
    return VENV / ("Scripts/python.exe" if os.name == "nt" else "bin/python")


def run(*cmd):
    print("+", " ".join(map(str, cmd)), flush=True)
    env = dict(os.environ, PYTHONUTF8="1", PYTHONIOENCODING="utf-8")
    subprocess.check_call([str(c) for c in cmd], env=env)


def main():
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    ap = argparse.ArgumentParser()
    ap.add_argument("--no-browser", action="store_true")
    a = ap.parse_args()
    if sys.version_info < (3, 11):
        sys.exit(f"Python >= 3.11 required, this is {sys.version.split()[0]}")
    if not vpy().exists():
        print(f"creating {VENV}")
        venv.EnvBuilder(with_pip=True).create(VENV)
    run(vpy(), "-m", "pip", "install", "-q", "--upgrade", "pip")
    run(vpy(), "-m", "pip", "install", "-q", "-e", f"{ROOT}[test]")
    if not a.no_browser:
        run(vpy(), "-m", "playwright", "install", "chromium")
    exe = VENV / ("Scripts/megabooker.exe" if os.name == "nt" else "bin/megabooker")
    print(f"\ndone. Next:\n  {exe} setup\n  {exe} login\n  {exe} doctor\n  {exe} gui")


if __name__ == "__main__":
    main()
