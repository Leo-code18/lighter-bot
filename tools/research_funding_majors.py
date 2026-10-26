"""Majors-only cross-venue carry (BTC ETH SOL XRP DOGE BNB AVAX LINK HYPE SUI): coins fixed ex ante, so there is no
coin-selection bias. Every venue pair, level rule (w=336 h) at three thresholds, taker costs; full 180-day window and the
two 90-day halves.

    python tools/research_funding_majors.py --workers 8
Output: research/data/results/majors.csv
"""
from __future__ import annotations

import argparse
import csv
import itertools
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from research_funding_backtest import Cfg, load_maxlev, run  # noqa: E402
from research_funding_common import DATA  # noqa: E402
from research_funding_lib import load_grid, load_slippage  # noqa: E402

MAJORS = ("BTC", "ETH", "SOL", "XRP", "DOGE", "BNB", "AVAX", "LINK", "HYPE", "SUI")
VEN = ["hl", "lighter", "dydx", "extended", "aster", "backpack", "pacifica", "grvt"]
_G = {}


def _init():
    H, acc, pay, _ = load_grid(VEN, 180, coins=set(MAJORS))
    _G.update(H=H, acc=acc, pay=pay, slip=load_slippage(), maxlev=load_maxlev())


def _task(spec):
    spec = dict(spec)
    lab, i0, i1 = spec.pop("lab"), spec.pop("i0"), spec.pop("i1")
    cfg = Cfg(**spec)
    cfg.i_start, cfg.i_end = i0, i1
    out, _t, _e = run(cfg, _G["H"], _G["acc"], _G["pay"], _G["slip"], _G["maxlev"])
    out["lab"] = lab
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--workers", type=int, default=8)
    a = ap.parse_args()
    N = 180 * 24 + 1
    specs = []
    for x, y in itertools.combinations(VEN, 2):
        for T in (5.0, 10.0, 20.0):
            for mw in (False, True):
                for lab, i0, i1 in (("FULL", 24, N - 2), ("H1", 24, 2160), ("H2", 2160, N - 2)):
                    specs.append(dict(venues=(x, y), coins=MAJORS, lev=3.0, mode="level", w=336, T_apr=T, exit_frac=0.5, maker_wide=mw,
                                      name=f"{x}+{y}", lab=f"{lab}|T{T:g}|mw{int(mw)}", i0=i0, i1=i1))
    print(len(specs), "runs", flush=True)
    with ProcessPoolExecutor(max_workers=a.workers, initializer=_init) as ex:
        outs = list(ex.map(_task, specs, chunksize=2))
    path = DATA / "results" / "majors.csv"
    keys = [k for k in outs[0]]
    with path.open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=keys, extrasaction="ignore")
        w.writeheader()
        w.writerows(outs)
    print("saved", path)


if __name__ == "__main__":
    main()
