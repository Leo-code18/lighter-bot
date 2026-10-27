"""Trend paper run (lbot/trend_paper.py): one windowless process at below-normal priority that resumes its books from
<folder>/state.json after any restart. Public Lighter data only: no account, no keys, no orders.

    explorer.exe lbot-trend-paper.lnk                   (tools/make_shortcuts.py --trend-weeks 12 creates it)
    .venv\\Scripts\\python.exe run_trend.py --weeks 12   (a console run, for a look)

Start it through Explorer so it is not a child of a Claude process (the Claude app kills those when it restarts).
It stops --weeks after the books' first start, or within 15 s of a STOP file appearing in <folder>.
"""
from __future__ import annotations

import argparse
import logging
import sys
import time
from pathlib import Path

from lbot import awake, singleton
from lbot.envs import ENVS
from lbot.hostguard import Http, set_below_normal
from lbot.trend_paper import TrendPaper

ROOT = Path(__file__).resolve().parent
MUTEX = "Global\\lbot-trend-paper"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--weeks", type=float, default=12.0)
    ap.add_argument("--folder", default=str(ROOT / "logs" / "trend-paper"))
    ap.add_argument("--capital", type=float, default=2000.0, help="per book (1d and 4h)")
    ap.add_argument("--menus", default="1d,4h")
    a = ap.parse_args()
    folder = Path(a.folder)
    folder.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(filename=folder / "run.log", level=logging.INFO,
                        format="%(asctime)s %(levelname)s %(name)s %(message)s")
    log = logging.getLogger("lbot.trend")
    low = set_below_normal()
    if not singleton.acquire(MUTEX):
        log.warning("another trend paper run holds %s: exiting", MUTEX)
        return 2
    awake.hold()
    try:
        tp = TrendPaper(folder, Http(ENVS["mainnet"].rest), capital=a.capital, menus=tuple(a.menus.split(",")))
        until = tp.state["started"] + a.weeks * 7 * 86400
        log.info("trend paper run: below-normal priority %s, until %s", low, time.strftime("%Y-%m-%d %H:%M", time.gmtime(until)))
        tp.run(until, stop_file=folder / "STOP")
    finally:
        awake.release()
    return 0


if __name__ == "__main__":
    sys.exit(main())
