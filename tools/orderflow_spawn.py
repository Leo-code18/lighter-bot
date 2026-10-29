"""Run one command hidden and detached, output appended to a log.

  explorer.exe <shortcut to .venv\\Scripts\\pythonw.exe tools\\orderflow_spawn.py <log> <command ...>>

The process then has explorer as its ancestor, not a Claude session, so an app restart does not take it along.
PUBLIC DATA ONLY: used to run the replay of recorded files.
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
NO_WINDOW = 0x08000000


def main() -> None:
    log, cmd = sys.argv[1], sys.argv[2:]
    with open(log, "ab") as f:
        p = subprocess.Popen(cmd, cwd=str(ROOT), stdout=f, stderr=subprocess.STDOUT, creationflags=NO_WINDOW)
        p.wait()


if __name__ == "__main__":
    main()
