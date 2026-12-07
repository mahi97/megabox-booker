"""Stub 'booker' for supervisor tests: pops the next exit code from <state>/codes.txt.
A line like '1 paying' also creates booker.paying before exiting (simulates a crash after the pay click)."""
import sys
from pathlib import Path

state = Path(sys.argv[1])
codes = state / "codes.txt"
lines = codes.read_text().split("\n")
first, rest = lines[0].strip(), lines[1:]
codes.write_text("\n".join(rest))
with open(state / "calls.txt", "a") as f:
    f.write(first + "\n")
parts = first.split()
if "paying" in parts:
    (state / "booker.paying").write_text("pay click\n")
if "sleep" in parts:
    import time
    time.sleep(30)
sys.exit(int(parts[0]))
