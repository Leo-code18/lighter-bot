r"""How often each market's carry pays for a round trip, from a pair bot's 30 s status lines.

TxFlow publishes no funding history, so the running paper bots are the only record. This reads the carry (the
planner's EMA, hedge funding - TxFlow funding, %/h) from a bot log and prints, per market and per holding
horizon, the share of the time it cleared the entry bar (2 x one-way cost / horizon) and what that carry earns
vs costs per day at one market's notional.

    .venv\Scripts\python.exe tools\dn_carry.py logs\bot-dn-paper-carry.log [--config config.dn-carry.yaml]
"""
from __future__ import annotations

import argparse
import re
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

LINE = re.compile(r"^(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}),\d+ INFO lbot\.dn: .*?\| (.*?) \| eq ")
MKT = re.compile(r"(\w+) tx [^|]*?carry ([+-]?\d+\.\d+)%/h")


def samples(log: Path) -> list[tuple[datetime, dict[str, float]]]:
    out = []
    for line in log.read_text(encoding="utf-8", errors="replace").splitlines():
        m = LINE.match(line)
        if m:
            out.append((datetime.strptime(m.group(1), "%Y-%m-%d %H:%M:%S"),
                        {s: float(c) for s, c in MKT.findall(m.group(2))}))
    return out


def main(argv=None) -> int:
    from lbot.strategies.dn_config import load_dn_config
    from lbot.strategies.delta_neutral import one_way_cost_bps
    ap = argparse.ArgumentParser()
    ap.add_argument("log")
    ap.add_argument("--config", default=None, help="the run's config (default: config.dn.yaml or the defaults)")
    ap.add_argument("--horizons", default="24,72,168", help="holding horizons (h) to test the entry bar at")
    a = ap.parse_args(argv)
    cfg = load_dn_config(a.config)
    d = cfg["dn"]
    one_way = one_way_cost_bps(d) / 100                         # percent
    total = min(d["notional_usd"], cfg["capital_usd"] * cfg["risk"]["leverage_cap"] * 0.95)
    per_mkt = total * d["alloc"]["max_weight"]
    rows = samples(Path(a.log))
    if len(rows) < 2:
        print("not enough status lines yet")
        return 1
    span_h = (rows[-1][0] - rows[0][0]).total_seconds() / 3600
    step_h = span_h / (len(rows) - 1)
    horizons = [float(h) for h in a.horizons.split(",")]
    print(f"### Carry record {rows[0][0]:%d %b %H:%M} - {rows[-1][0]:%d %b %H:%M} (local), {span_h:.1f} h, "
          f"{len(rows)} samples; one way {one_way * 100:.2f} bps, ${per_mkt:,.0f} per market\n")
    print("| Market | Mean carry %/h | Range | Sign flips | Carry $/day (mean) | "
          + " | ".join(f"Bar @{h:g} h (%/h) | Time above, longest run" for h in horizons) + " |")
    print("|---|---|---|---|---|" + "---|---|" * len(horizons))
    for sym in rows[-1][1]:
        cs = [r[1][sym] for r in rows if sym in r[1]]
        flips = sum(1 for x, y in zip(cs, cs[1:]) if x * y < 0)
        mean = sum(cs) / len(cs)
        cells = []
        for h in horizons:
            need = 2 * one_way / h
            above = [abs(c) >= need for c in cs]
            run = best = 0
            for i, ok in enumerate(above):
                run = run + 1 if ok and (i == 0 or cs[i] * cs[i - 1] > 0) else (1 if ok else 0)
                best = max(best, run)
            cells.append(f"{need:.5f} | {sum(above) / len(above):.0%}, {best * step_h:.1f} h")
        print(f"| {sym} | {mean:+.5f} | {min(cs):+.5f} to {max(cs):+.5f} | {flips} | "
              f"${per_mkt * abs(mean) / 100 * 24:.2f} | " + " | ".join(cells) + " |")
    print(f"\nRound trip per market: ${per_mkt * 2 * one_way / 100:.2f}. A market pays before points only if its carry "
          "stays above the bar for the whole horizon, in one direction.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
