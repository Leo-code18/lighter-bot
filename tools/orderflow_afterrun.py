"""Wait for a replay job to end, then promote the model it fitted: copy <next-model> over <latest> if the job left its
result file and wrote a newer model. Used when a day is re-run by hand, because the supervisor only promotes models for
the jobs it started itself.

  pythonw.exe tools\\orderflow_afterrun.py <pid> <result.json> <next-model.json> <latest.json> [<log>]

PUBLIC DATA ONLY: moves files, sends nothing.
"""
from __future__ import annotations

import shutil
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path


def alive(pid: int) -> bool:
    out = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/NH"], capture_output=True, text=True,
                         creationflags=0x08000000).stdout
    return str(pid) in out


def main() -> None:
    pid, result, nxt, latest = int(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3]), Path(sys.argv[4])
    log = open(sys.argv[5], "a", buffering=1) if len(sys.argv) > 5 else sys.stdout
    t0 = nxt.stat().st_mtime if nxt.exists() else 0.0
    while alive(pid):
        time.sleep(30)
    if result.exists() and nxt.exists() and nxt.stat().st_mtime > t0:
        shutil.copy(nxt, latest)
        print(f"{datetime.now():%Y-%m-%d %H:%M:%S} promoted {nxt.name} -> {latest.name}", file=log, flush=True)
    else:
        print(f"{datetime.now():%Y-%m-%d %H:%M:%S} job {pid} ended without a fresh result/model; latest.json left as it was",
              file=log, flush=True)


if __name__ == "__main__":
    main()
