"""Pair-bot reports: a live summary.md every minute, and `python -m lbot.dn report <folder>` over the journals.

Every table answers one question: what did the pair trade (points inputs), what did it cost, and did the
safety rules hold (naked time, forced flattens, vetoes)."""
from __future__ import annotations

import json
import statistics
import time
from collections import defaultdict
from pathlib import Path


def _fmt(v, nd=2):
    return "-" if v is None else (f"{v:,.{nd}f}" if isinstance(v, float) else str(v))


def write_summary(app) -> Path:
    c = app.ctl
    out = Path(app.root) / "logs" / app.channel / "summary.md"
    L = c.ledger.as_dict()
    rows = [f"# Pair bot summary ({app.mode}, {time.strftime('%Y-%m-%d %H:%M:%S')})", "",
            f"`{c.status_line()}`", "", "| Market | TxFlow units | Hedge units | Net units | Naked $ | Target |",
            "|---|---|---|---|---|---|"]
    for s in c.markets:
        t, h = c.tx.exchange.pos_units(s), c.hl.exchange.pos_units(s)
        p = c.plans[s]
        rows.append(f"| {s} | {t:+.5f} | {h:+.5f} | {t + h:+.5f} | {c.naked_usd(s):.2f} | "
                    f"{'long' if p.dir > 0 else 'short' if p.dir < 0 else '-'} ${p.usd:,.0f} |")
    rows += ["", "| Epoch input / cost | Value |", "|---|---|"]
    for k in ("tx_volume", "tx_maker_volume", "tx_fees", "tx_fills", "hl_volume", "hl_fees", "hl_fills",
              "funding_tx", "funding_hl", "legging_cost", "cost_usd", "avg_oi_usd", "hours", "hours_in_market",
              "forced_flattens", "days_traded"):
        rows.append(f"| {k} | {_fmt(L.get(k))} |")
    if getattr(c, "settle_on", False):                   # Lighter's hourly Hedge boost: hours per market
        for k in ("boosted_h", "wrong_h", "nogap_h", "flat_h", "underhedged_h", "boosted_share"):
            rows.append(f"| {k} | {_fmt(L.get(k))} |")
    eq = c.pair_equity()
    rows += ["", f"Pair equity {_fmt(eq)}; day P&L {_fmt(c.pair_risk.day_pnl(eq))}; "
             f"vetoes txflow {c.tx.risk.vetoes} hedge {c.hl.risk.vetoes}"]
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_suffix(".tmp")
    tmp.write_text("\n".join(rows) + "\n", encoding="utf-8")
    tmp.replace(out)
    return out


def load(folder: Path) -> list[dict]:
    recs = []
    for f in sorted(folder.glob("dn-*.jsonl")):
        for line in f.read_text(encoding="utf-8", errors="replace").splitlines():
            try:
                recs.append(json.loads(line))
            except ValueError:
                pass
    return recs


def boost_hours(gaps: list[dict]) -> dict:
    """Lighter's hourly Hedge boost, from the journal's `gap` records (one per market and settled hour): hours
    held in the direction that closed the funding gap, in the other one, with no gap, and flat. A market-hour
    journalled twice (a restart) counts once. `strict` is boosted / all hours; `lenient` also counts the no-gap
    hours as boosted: how Lighter treats those is not published, so the truth lies between the two.
    `cover_units` / `cover_usd`: the hedge as a share of the position in the least-covered held hour, in units and
    in dollars at each exchange's own price (Lighter's example pays a half-hedged position 1.75x instead of 2.5x,
    so a hedge a hair short loses a hair, if the scale is the straight line its two numbers suggest)."""
    seen = {}
    for r in gaps:
        seen[(r.get("sym"), r.get("hour"))] = r
    out = {"hours": 0, "boosted": 0, "wrong": 0, "nogap": 0, "flat": 0, "unknown": 0, "underhedged": 0,
           "short_usd": 0, "by_market": {}}
    units, usd = [], []
    for (sym, _), r in seen.items():
        res = r.get("result")
        if res not in ("boosted", "wrong", "nogap", "flat", "unknown"):
            continue
        m = out["by_market"].setdefault(sym, {"hours": 0, "boosted": 0, "wrong": 0, "nogap": 0, "flat": 0,
                                              "unknown": 0})
        for d in (out, m):
            d["hours"] += 1
            d[res] += 1
        if r.get("held") and not r.get("covered"):
            out["underhedged"] += 1
        elif r.get("held") and r.get("covered_usd") is False:
            out["short_usd"] += 1                        # as many units, worth less at its own exchange's price
        if r.get("held"):
            if r.get("hedge_ratio") is not None:
                units.append(max(0.0, float(r["hedge_ratio"])))
            if r.get("usd") and r.get("hedge_usd") is not None:
                usd.append(float(r["hedge_usd"]) / float(r["usd"]))
    out["cover_units"] = min(units) if units else None
    out["cover_usd"] = min(usd) if usd else None
    n = out["hours"] - out["unknown"]
    out["strict"] = out["boosted"] / n if n else None
    out["lenient"] = (out["boosted"] + out["nogap"]) / n if n else None
    return out


def analyse(recs: list[dict]) -> dict:
    by = defaultdict(list)
    for r in recs:
        by[r.get("kind")].append(r)
    fills = by["fill"]
    tx = [f for f in fills if f["leg"] == "txflow"]
    hl = [f for f in fills if f["leg"] == "hedge"]
    # hedge delay: each TxFlow fill to the first later hedge fill on the same market
    delays = []
    for f in tx:
        nxt = next((h for h in hl if h["sym"] == f["sym"] and h["t"] >= f["t"]), None)
        if nxt is not None:
            delays.append(nxt["t"] - f["t"])
    naked = [r["after_s"] for r in by["hedged"]]
    holds = []
    plans = by["plan"]
    for a, b in zip(plans, plans[1:]):
        holds.append((b["t"] - a["t"]) / 3600)
    ledgers = by["ledger"] + by["epoch"]
    last = ledgers[-1] if ledgers else {}
    t0 = recs[0]["t"] if recs else None
    t1 = recs[-1]["t"] if recs else None
    # 12 Dec audit, funding-1: a restart inside the 2 s before a state save books and journals a settled hour a
    # second time (the ledger rolls back with the state, the journal does not). Each leg books each hour at most
    # once, so records that carry an `hour` count once per (leg, sym, hour), the last one kept, as boost_hours does
    # for `gap`. Records of the legacy hourly path carry no `hour` and are all summed, as before.
    fund_hour, fund_legacy = {}, []
    for r in by["funding"]:
        if r.get("hour") is None:
            fund_legacy.append(r)
        else:
            fund_hour[(r.get("leg"), r.get("sym"), r.get("hour"))] = r
    return {
        "boost": boost_hours(by["gap"]), "turns": sum(1 for r in by["boost"] if r.get("why") == "gap"),
        "hours": (t1 - t0) / 3600 if recs else 0.0,
        "tx_fills": len(tx), "hl_fills": len(hl),
        "tx_volume": sum(f["px"] * f["sz"] for f in tx), "hl_volume": sum(f["px"] * f["sz"] for f in hl),
        "tx_fees": sum(f["fee"] for f in tx), "hl_fees": sum(f["fee"] for f in hl),
        "tx_maker_share": (sum(1 for f in tx if f["maker"]) / len(tx)) if tx else None,
        "hedge_delay_med_s": statistics.median(delays) if delays else None,
        "hedge_delay_max_s": max(delays) if delays else None,
        "naked_episodes": len(naked), "naked_max_s": max(naked) if naked else None,
        "forced_flattens": len(by["leg_flatten"]), "liq_warnings": len(by["liq_warn"]),
        "vetoes": len(by["veto"]), "venue_down": len(by["venue_down"]),
        "funding_usd": sum(r["usd"] for r in fund_legacy) + sum(r["usd"] for r in fund_hour.values()),
        "plans": len(plans), "last_ledger": last,
    }


def report_cli(folder: str) -> int:
    p = Path(folder)
    recs = load(p)
    if not recs:
        print(f"no dn-*.jsonl journals in {p}")
        return 1
    a = analyse(recs)
    L = a["last_ledger"]
    print(f"## Pair run {p} ({a['hours']:.1f} h)\n")
    print("| Item | Value |\n|---|---|")
    for k in ("tx_fills", "hl_fills", "tx_volume", "hl_volume", "tx_fees", "hl_fees", "tx_maker_share",
              "funding_usd", "hedge_delay_med_s", "hedge_delay_max_s", "naked_episodes", "naked_max_s",
              "forced_flattens", "liq_warnings", "vetoes", "venue_down", "plans"):
        print(f"| {k} | {_fmt(a[k], 3) if isinstance(a[k], float) else a[k]} |")
    if L:
        print(f"| legging_cost (ledger) | {_fmt(L.get('legging_cost'), 3)} |")
        print(f"| avg_oi_usd (ledger) | {_fmt(L.get('avg_oi_usd'))} |")
        print(f"| cost_usd (ledger: fees + legging - funding) | {_fmt(L.get('cost_usd'), 3)} |")
    b = a["boost"]
    if b["hours"]:
        pct = lambda x: "-" if x is None else f"{100 * x:.1f}%"                # noqa: E731
        print("\n## Lighter's hourly Hedge boost (per market and settled hour)\n")
        print("| Market | Hours | Boosted | Wrong direction | No gap | Flat | No settled funding |\n|---|---|---|---|---|---|---|")
        for sym, m in sorted(b["by_market"].items()) + [("all", b)]:
            print(f"| {sym} | {m['hours']} | {m['boosted']} | {m['wrong']} | {m['nogap']} | {m['flat']} | {m['unknown']} |")
        print(f"\nBoosted share: {pct(b['strict'])} if an hour with no gap earns no boost, {pct(b['lenient'])} if it "
              f"does (Lighter has not said). Direction changes by the hourly rule: {a['turns']}. Held hours with a "
              f"hedge smaller than the position: {b['underhedged']} in units, and {b['short_usd']} more in dollars "
              f"only (the same units, the hedge exchange's price the lower one).")
        if b["cover_units"] is not None:
            cov = lambda x: "-" if x is None else f"{100 * x:.3f}%"            # noqa: E731
            print(f"In the least-covered held hour the hedge was {cov(b['cover_units'])} of the position in units and "
                  f"{cov(b['cover_usd'])} in dollars. Lighter's example pays a half-hedged position 1.75x instead of "
                  f"2.5x; what a hedge a hair short loses is not published.")
    return 0
