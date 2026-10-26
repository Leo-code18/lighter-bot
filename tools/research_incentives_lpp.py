r"""Lighter Liquidity Partner Program (LPP): weekly pool and payout concentration, from Lighter's own public sheet.

Research only: reads the public Google Sheet linked from docs.lighter.xyz/programs/liquidity-partner-program
(no login, no account). Wallet addresses are NOT stored: only aggregates are written.

    C:\Users\JensonRadjawali\AppData\Local\Programs\Python\Python312\python.exe tools\research_incentives_lpp.py

Output: research/results/incentives-lpp.json and a markdown table on stdout.
The sheet has, per week, a weights tab ("Oct 12th - Oct 19th": symbol, weight, type, LIT reward) and a payouts tab
("Rewards Oct 12th - Oct 19th": one row per paid wallet, one column per market).
"""
from __future__ import annotations

import csv
import io
import json
import re
import statistics
import sys
import time
import urllib.request
from pathlib import Path

SHEET = "1_Jr4C94Q-F2DsVar_Tmc15SBGLc-lSVCjwgkQ6f_3po"
ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "research" / "results" / "incentives-lpp.json"
DATA = ROOT / "research" / "results" / "incentives-data.json"
UA = {"User-Agent": "Mozilla/5.0 (lbot-incentives-research)"}


def fetch(url: str) -> str:
    with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=60) as r:
        return r.read().decode("utf-8", errors="replace")


def tabs() -> list[tuple[str, str]]:
    html = fetch(f"https://docs.google.com/spreadsheets/d/{SHEET}/htmlview")
    out = []
    for m in re.finditer(r'items\.push\(\{name: "([^"]+)", pageUrl: "[^"]*?gid=(\d+)', html.replace("\\/", "/")):
        out.append((m.group(1), m.group(2)))
    return out


def csv_rows(gid: str) -> list[list[str]]:
    txt = fetch(f"https://docs.google.com/spreadsheets/d/{SHEET}/export?format=csv&gid={gid}")
    return list(csv.reader(io.StringIO(txt)))


def num(s: str) -> float:
    s = (s or "").replace(",", "").strip()
    try:
        return float(s)
    except ValueError:
        return 0.0


def lit_price_near(prices: list[list[float]], label_end: str) -> float | None:
    """LIT USD close on the last day of the week label (e.g. 'Oct 19th')."""
    import datetime as dt
    months = {m: i + 1 for i, m in enumerate("Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split())}
    m = re.match(r"([A-Za-z]{3}) (\d+)", label_end)
    if not m:
        return None
    day = dt.date(2026, months[m.group(1)], int(m.group(2)))
    best = None
    for ts, p in prices:
        d = dt.datetime.fromtimestamp(ts, dt.UTC).date()
        if d <= day:
            best = p
    return best


def main() -> int:
    lit_px = []
    if DATA.exists():
        lit_px = json.loads(DATA.read_text(encoding="utf-8")).get("prices", {}).get("LIT", [])
    weeks: dict[str, dict] = {}
    for name, gid in tabs():
        paid = name.startswith("Rewards ")
        label = name.replace("Rewards ", "")
        rows = csv_rows(gid)
        time.sleep(0.4)
        w = weeks.setdefault(label, {"week": label})
        if not paid:
            hdr, body = rows[0], rows[1:]
            pool = 0.0
            weights = 0.0
            assets = {}
            for r in body:
                if r and r[0]:
                    assets[r[0]] = {"weight": num(r[1]), "type": r[2], "lit": num(r[3])}
                elif len(r) >= 4 and (r[1] or r[3]):
                    weights, pool = num(r[1]), num(r[3])
            w.update({"pool_lit": pool, "weight_points": weights, "n_assets": len(assets),
                      "lit_per_weight": pool / weights if weights else None})
            w["assets"] = assets
        else:
            hdr, body = rows[0], [r for r in rows[1:] if r and r[0]]
            vals = sorted((num(r[1]) for r in body), reverse=True)
            tot = sum(vals)
            col = {h: i for i, h in enumerate(hdr)}
            per_asset = {}
            for a in ("SOL", "HYPE", "ZEC", "LIT_USDC"):
                if a in col:
                    xs = [num(r[col[a]]) for r in body if len(r) > col[a] and num(r[col[a]]) > 0]
                    per_asset[a] = {"wallets": len(xs), "total": round(sum(xs), 1),
                                    "median": round(statistics.median(xs), 2) if xs else 0}
            w["paid"] = {
                "wallets": len(vals), "total_lit": round(tot, 1), "top1": vals[0], "top1_share": vals[0] / tot,
                "top5_share": sum(vals[:5]) / tot, "top10_share": sum(vals[:10]) / tot,
                "median": statistics.median(vals), "mean": tot / len(vals), "p25": vals[int(len(vals) * 0.75)],
                "min": vals[-1], "n_under_10": sum(1 for v in vals if v < 10),
                "n_over_100": sum(1 for v in vals if v >= 100), "per_asset": per_asset,
            }
    for label, w in weeks.items():
        end = label.split(" - ")[-1]
        px = lit_price_near(lit_px, end)
        w["lit_usd_at_week_end"] = px
        if "pool_lit" in w and px:
            w["pool_usd"] = w["pool_lit"] * px
        if "paid" in w and px:
            w["paid"]["median_usd"] = w["paid"]["median"] * px
            w["paid"]["mean_usd"] = w["paid"]["mean"] * px
    OUT.write_text(json.dumps(list(weeks.values()), indent=1), encoding="utf-8")
    print("| Week | LIT in pool | Pool $ | Wallets paid | Top1 / Top5 / Top10 share | Median LIT ($) | Mean LIT | <10 LIT wallets |")
    print("|---|---|---|---|---|---|---|---|")
    for label, w in weeks.items():
        p = w.get("paid")
        print(f"| {label} | {w.get('pool_lit', 0):,.0f} | {w.get('pool_usd', 0):,.0f} | "
              + (f"{p['wallets']} | {p['top1_share']:.0%} / {p['top5_share']:.0%} / {p['top10_share']:.0%} | "
                 f"{p['median']:.1f} ({p.get('median_usd', 0):.0f}) | {p['mean']:.1f} | {p['n_under_10']} |" if p
                 else "- | - | - | - | - |"))
    print("wrote", OUT)
    return 0


if __name__ == "__main__":
    sys.exit(main())
