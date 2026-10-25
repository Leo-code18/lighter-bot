"""Create the Explorer shortcuts that start the supervisor windowless:

    lbot-paper.lnk     pythonw run_bot.py --mode paper [--hours N]
    lbot-testnet.lnk   pythonw run_bot.py --mode testnet
    lbot-live.lnk      pythonw run_bot.py --mode live        (harmless until config.yaml says `live: true`)

Usage:  .venv\\Scripts\\python.exe tools\\make_shortcuts.py [--paper-hours 2.5]
Then start one through Explorer:  explorer.exe lbot-paper.lnk   (or double-click it).
The shortcut is created with the Windows Script Host COM object through plain PowerShell (no
-ExecutionPolicy Bypass). Nothing is started by this script.
"""
from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PYW = Path(sys.executable).with_name("pythonw.exe")


def make(name: str, args: str) -> Path:
    lnk = ROOT / f"{name}.lnk"
    ps = ("$s=(New-Object -ComObject WScript.Shell).CreateShortcut('%s');"
          "$s.TargetPath='%s';$s.Arguments='%s';$s.WorkingDirectory='%s';$s.WindowStyle=7;$s.Save()"
          % (lnk, PYW, args.replace("'", "''"), ROOT))
    r = subprocess.run(["powershell.exe", "-NoProfile", "-Command", ps], capture_output=True, text=True)
    if r.returncode != 0:
        raise SystemExit(f"could not create {lnk}: {r.stderr.strip()}")
    return lnk


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--paper-hours", type=float, default=None)
    ap.add_argument("--paper-config", default=None, help="extra paper shortcut lbot-paper-<stem>.lnk for this config")
    ap.add_argument("--testnet-config", default=None,
                    help="extra testnet shortcut lbot-testnet-<stem>.lnk for this config (e.g. TxFlow testnet)")
    a = ap.parse_args()
    run = str(ROOT / "run_bot.py")
    paper = f'"{run}" --mode paper' + (f" --hours {a.paper_hours}" if a.paper_hours else "")
    jobs = [("lbot-paper", paper), ("lbot-testnet", f'"{run}" --mode testnet'), ("lbot-live", f'"{run}" --mode live')]
    if a.paper_config:
        jobs = [(f"lbot-paper-{Path(a.paper_config).stem}", paper + f' --config "{a.paper_config}"')]
    if a.testnet_config:
        jobs = [(f"lbot-testnet-{Path(a.testnet_config).stem}",
                 f'"{run}" --mode testnet --config "{a.testnet_config}"')]
    for name, args in jobs:
        print("created", make(name, args))
    return 0


if __name__ == "__main__":
    sys.exit(main())
