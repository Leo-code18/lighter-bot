r"""Estimated TxFlow points and cost per point for a pair run, from its ACTUAL ledger (journal) and live
platform totals. Same points model as tools/dn_costmodel.py (shares of volume, OI and fees; blend = average).

    .venv\Scripts\python.exe tools\dn_points.py logs\dn-paper-daily [--platform-vol 114e6 --platform-oi 85e6]

Scales the run to a week (by the hours it actually ran) so the numbers compare with the weekly pool.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

POOL = 1_250_000


def last_ledger(folder: Path) -> dict | None:
    """The newest week's last ledger record. Not simply the last record in the file: after Monday 00:00 UTC the bot
    writes a corrected `epoch` record for the week that just ended a few seconds after the new week's first ledger
    (12 Dec audit 2, clock-4, as in dn_report.last_ledger), and that finished week must not be read as the current
    one."""
    last, key = None, None
    for f in sorted(folder.glob("dn-*.jsonl")):
        for line in f.read_text(encoding="utf-8", errors="replace").splitlines():
            try:
                r = json.loads(line)
            except ValueError:
                continue
            if r.get("kind") in ("ledger", "epoch"):
                k = (float(r.get("epoch") or 0.0), float(r.get("t") or 0.0))
                if key is None or k >= key:
                    last, key = r, k
    return last


def platform() -> tuple[float, float]:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from dn_costmodel import snapshot
    s = snapshot()
    return s["tx_vol_24h"], s["tx_oi"]


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("folder")
    ap.add_argument("--platform-vol", type=float, default=None, help="TxFlow 24h perp volume, USD")
    ap.add_argument("--platform-oi", type=float, default=None, help="TxFlow open interest, USD")
    ap.add_argument("--platform-fee-bps", type=float, default=3.0)
    a = ap.parse_args(argv)
    L = last_ledger(Path(a.folder))
    if not L or not L.get("hours"):
        print("no ledger record yet (the bot writes one every 5 minutes)")
        return 1
    vol24, oi = (a.platform_vol, a.platform_oi) if a.platform_vol and a.platform_oi else platform()
    if L["hours"] < 24:
        print(f"note: only {L['hours']:.1f} h of data; the one-off opening trades dominate. Read after >= 24 h.\n")
    k = 168.0 / L["hours"]                                  # scale the run to a week
    wk_vol, wk_fees = L["tx_volume"] * k, L["tx_fees"] * k
    plat_vol = vol24 * 7
    pts = {"volume": POOL * wk_vol / plat_vol, "OI": POOL * L["avg_oi_usd"] / oi,
           "fees": POOL * wk_fees / (plat_vol * a.platform_fee_bps / 1e4)}
    pts["blend"] = sum(pts.values()) / 3
    cost_wk = L["cost_usd"] * k
    print(f"| Run | {a.folder} ({L['hours']:.1f} h, scaled x{k:.1f} to a week) |\n|---|---|")
    for key, v in (("TxFlow volume / week", f"${wk_vol:,.0f}"), ("Average OI", f"${L['avg_oi_usd']:,.0f}"),
                   ("TxFlow fees / week", f"${wk_fees:.2f}"), ("Hyperliquid fees / week", f"${L['hl_fees'] * k:.2f}"),
                   ("Legging / week", f"${L['legging_cost'] * k:.2f}"),
                   ("Funding / week (+ = received)", f"${(L['funding_tx'] + L['funding_hl']) * k:+.2f}"),
                   ("Net cost / week", f"${cost_wk:.2f}"),
                   ("Points / week: volume / OI / fees / blend",
                    f"{pts['volume']:.0f} / {pts['OI']:.0f} / {pts['fees']:.0f} / {pts['blend']:.0f}"),
                   ("$ per point (blend)", f"${cost_wk / pts['blend']:.2f}" if pts["blend"] else "-"),
                   ("Platform used", f"${vol24 / 1e6:.0f}M/24h volume, ${oi / 1e6:.0f}M OI")):
        print(f"| {key} | {v} |")
    return 0


if __name__ == "__main__":
    sys.exit(main())
