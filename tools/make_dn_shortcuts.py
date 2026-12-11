r"""Create the Explorer shortcuts that start the pair bot's supervisor windowless:

    dn-paper.lnk            pythonw run_dn.py --mode paper [--hours N]
    dn-paper-<stem>.lnk     the same with --config <file>   (--paper-config; variants run side by side)
    dn-testnet.lnk          pythonw run_dn.py --mode testnet
    dn-live.lnk             pythonw run_dn.py --mode live   (harmless until config.dn.yaml has `live: true`
                                                             AND TxFlow's written bot permission)

Usage:  .venv\Scripts\python.exe tools\make_dn_shortcuts.py [--paper-hours 24] [--paper-config FILE]
Then:   explorer.exe dn-paper.lnk      (or double-click). Nothing is started by this script.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from make_shortcuts import ROOT, make  # noqa: E402  (same WScript.Shell recipe as the market maker's)

sys.path.insert(0, str(ROOT))
from lbot.strategies import dn_config as dncfg  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--paper-hours", type=float, default=None)
    ap.add_argument("--paper-config", default=None)
    a = ap.parse_args()
    run = str(ROOT / "run_dn.py")
    paper = f'"{run}" --mode paper' + (f" --hours {a.paper_hours}" if a.paper_hours else "")
    if a.paper_config:
        # 12 Dec audit, config-3 (review): the shortcut is named by the bot's own channel (log, journal, state,
        # mutex), so the two cannot drift apart again; for config.dn-<name>.yaml it is dn-paper-<name> as before
        name = dncfg.channel("paper", {"_path": a.paper_config})
        jobs = [(name, paper + f' --config "{a.paper_config}"')]
    else:
        jobs = [("dn-paper", paper), ("dn-testnet", f'"{run}" --mode testnet'), ("dn-live", f'"{run}" --mode live')]
    for name, args in jobs:
        print("created", make(name, args))
    return 0


if __name__ == "__main__":
    sys.exit(main())
