"""Pair-bot reports: a live summary.md every minute, and `python -m lbot.dn report <folder>` over the journals.

Every table answers one question: what did the pair trade (points inputs), what did it cost, and did the
safety rules hold (naked time, forced flattens, vetoes)."""
from __future__ import annotations

import json
import statistics
import time
from collections import defaultdict
from decimal import Decimal, InvalidOperation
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


def _fresh(r: dict) -> bool:
    return r.get("kind") == "start" and r.get("resumed") is False


def split_runs(recs: list[dict]) -> list[list[dict]]:
    """12 Dec audit 2, journal-1 / journal-2: a channel folder keeps every run it ever had. A new run begins at a
    `start` record with `resumed: false`; a restart that resumed the saved run (`resumed: true`) stays inside its
    run. Journals older than that field carry no marker: everything before the first fresh start stays one block."""
    runs, cur = [], []
    for r in recs:
        if _fresh(r) and cur:
            runs.append(cur)
            cur = []
        cur.append(r)
    if cur:
        runs.append(cur)
    return runs


_LEDGER_SUM = ("tx_volume", "tx_maker_volume", "tx_fees", "tx_fills", "hl_volume", "hl_fees", "hl_fills",
               "funding_tx", "funding_hl", "legging_cost", "cost_usd", "hours", "hours_in_market",
               "forced_flattens", "boosted_h", "wrong_h", "nogap_h", "flat_h", "underhedged_h")


def _week_ledgers(run: list[dict]) -> list[dict]:
    """The final ledger of each points epoch in one run: the `epoch` record journalled at the roll, or, for the
    current week, its newest 5-minute `ledger` record (12 Dec audit 2, clock-4: never chosen by kind).

    12 Dec audit 2, review E: the record with the most `hours`, the newest on a tie, not simply the newest. A ledger
    is cumulative within its week (a resumed restart rolls it back by at most the 2 s between state saves), so the
    full record wins, while clock-3's empty duplicate `epoch` record, journalled later after a clock step back over
    Monday 00:00, cannot replace it."""
    per = {}
    key = lambda r: ((r.get("hours") or 0), (r.get("t") or 0))            # noqa: E731
    for r in run:
        if r.get("kind") in ("ledger", "epoch"):
            k = r.get("epoch") or 0
            if k not in per or key(r) >= key(per[k]):
                per[k] = r
    return [per[k] for k in sorted(per)]


def _processes(run: list[dict]) -> list[list[dict]]:
    """review E: one run cut at EVERY `start` record, resumed or not: each piece is one process's lifetime, so the
    time between two pieces is downtime. Older records with no run marker still have their `start` records."""
    out, cur = [], []
    for r in run:
        if r.get("kind") == "start" and cur:
            out.append(cur)
            cur = []
        cur.append(r)
    if cur:
        out.append(cur)
    return out


def _sum_ledgers(weeks: list[dict]) -> dict:
    """Weekly ledgers added up, so the '(ledger)' rows span what the journal rows span. avg_oi_usd is
    hours-weighted; a single week is returned as it is."""
    if len(weeks) <= 1:
        return dict(weeks[0]) if weeks else {}
    out = {k: sum(w.get(k) or 0 for w in weeks) for k in _LEDGER_SUM}
    h = sum(w.get("hours") or 0 for w in weeks)
    out["avg_oi_usd"] = round(sum((w.get("avg_oi_usd") or 0) * (w.get("hours") or 0) for w in weeks) / h, 2) if h else None
    out["epoch"] = weeks[-1].get("epoch")
    out["weeks"] = len(weeks)
    return out


def _hedge_steps(run: list[dict]) -> dict:
    """13 Dec audit 6, report-1: the hedge venue's size step per market, as the run's `hedge` records show it (the
    journal does not carry the step). _hedge floors every hedge order to that step, so each `sz` is a whole number of
    steps: the finest decimal place any of them uses is the step, or a coarser bound while every size happens to be
    round. Never coarser than one unit; a market with no `hedge` record has none (no residue rule)."""
    dec: dict = {}
    for r in run:
        if r.get("kind") != "hedge":
            continue
        try:
            d = Decimal(repr(float(r.get("sz")))).normalize()
        except (TypeError, ValueError, InvalidOperation):
            continue
        if d.is_finite() and d > 0:
            dec[r.get("sym")] = max(dec.get(r.get("sym"), 0), -d.as_tuple().exponent)
    return {s: 10.0 ** -n for s, n in dec.items()}


def _resume_sync(q: dict, rest: dict, units) -> None:
    """13 Dec audit 6, report-3: a `resume` record holds the units the restart restored per leg and market. Paper
    saves within 2 s of a fill and the journal line is written at once, so a crash in between brings the run back
    without fills the journal keeps; their lots would wait in the queue until an unrelated hedge fill, hours later.
    Per market, the newest primary lots are cut until the queue plus the net it no longer holds (`rest`: lots dropped
    at `hedged` records, the dust a hedge was never sent for) equals the restored net. Never a lot added or turned:
    a naked fill the restart kept still waits through the downtime. Then `rest` is set from the restored net, so a
    rolled-back hedge fill does not skew the next restart's check. A record without units changes nothing."""
    if not isinstance(units, dict):
        return
    legs = [v for v in units.values() if isinstance(v, dict)]
    for sym in {s for v in legs for s in v}:
        vals = [v.get(sym) for v in legs]
        if not all(isinstance(x, (int, float)) and not isinstance(x, bool) for x in vals):
            continue                                      # a leg without this market: the net is not known
        net = float(sum(vals))
        lots = q.get(sym, [])
        held = sum(lot[1] for lot in lots)
        if abs(held) > 1e-12:
            sg = 1.0 if held > 0 else -1.0
            cut = abs(held) - min(abs(held), max(0.0, (net - rest.get(sym, 0.0)) * sg))
            for lot in reversed(lots):                    # the newest first: what the restart lost came last
                if cut <= 1e-9:
                    break
                if lot[2]:
                    c = min(cut, abs(lot[1]))
                    lot[1] -= sg * c
                    cut -= c
            lots[:] = [lot for lot in lots if abs(lot[1]) > 1e-12]
            held = sum(lot[1] for lot in lots)
        rest[sym] = net - held


def _hedge_delays(run: list[dict]) -> list[float]:
    """13 Dec audit, jrnl-2: how long each TxFlow fill of one run waited for the hedge that covered it. Pairing each
    fill with the first later hedge fill paired a whole burst with the hedge of its first fills, while the later ones
    waited for the next hedge (12 Dec GOOGL entry: a 1.65 s wait reported as 0.61 s). Per market, the unhedged size is
    a first-in, first-out queue of lots: a fill against the queue's side uses up lots in time order (a hedge fill
    records each primary lot's wait once the lot is fully covered; a primary fill against its own lots, a legging
    cut, records none), and what is left over opens lots on its own side. A `hedged` record (the net back within
    legging.tolerance_usd) ends the episode: a partly covered lot (the venues' size steps differ) waited until the
    last hedge fill that covered part of it, and an untouched one is dust that no hedge was ever sent for.

    13 Dec audit 6, report-1: a primary lot that a hedge fill leaves with less than one hedge size step (_hedge_steps)
    was hedged at that fill: the hedge was floored to the step, so no hedge is ever sent for that residue. Its wait is
    booked there and the lot stops counting, but its residue stays in the queue (it is still in the net, and the next
    hedge fill takes it first). Booked at the `hedged` record instead, the wait of a burst's first fill ran to the
    burst's last hedge fill (12 Dec NVDA turn: 0.47 s reported as 1.76 s). A sliced hedge's remainder is a whole
    slice, more than one step, so it still waits for its own slice. report-3: a `resume` record drops the lots of
    fills the restart rolled back (_resume_sync)."""
    out: list[float] = []
    q: dict[str, list[list]] = defaultdict(list)    # sym -> lots [t, size left, primary not yet booked?, last covered]
    rest: dict[str, float] = {}                     # sym -> the net the queue no longer holds (report-3)
    step = _hedge_steps(run)
    for r in run:
        k, sym = r.get("kind"), r.get("sym")
        if k == "hedged":
            lots = q.pop(sym, [])
            rest[sym] = rest.get(sym, 0.0) + sum(lot[1] for lot in lots)
            out += [lot[3] - lot[0] for lot in lots if lot[2] and lot[3] is not None]
            continue
        if k == "resume":
            _resume_sync(q, rest, r.get("units"))
            continue
        if k != "fill" or r.get("leg") not in ("txflow", "hedge"):
            continue
        prim, t = r["leg"] == "txflow", r["t"]
        side = r.get("side")
        if side not in ("buy", "sell"):                   # a record without its side: the hedge is the other side
            side = "buy" if prim else "sell"
        f = float(r.get("sz") or 0.0) * (1 if side == "buy" else -1)
        lots = q[sym]
        while lots and abs(f) > 1e-12 and (lots[0][1] > 0) != (f > 0):
            lot = lots[0]
            take = min(abs(f), abs(lot[1]))
            lot[1] += take if lot[1] < 0 else -take
            f += take if f < 0 else -take
            if lot[2] and not prim:
                lot[3] = t
            if abs(lot[1]) <= 1e-12:
                lots.pop(0)
                if lot[2] and not prim:
                    out.append(t - lot[0])
            elif lot[2] and not prim and abs(lot[1]) < step.get(sym, 0.0) * (1 - 1e-6):
                lot[2] = False                            # report-1: hedged but for a residue under one step
                out.append(t - lot[0])
        if abs(f) > 1e-12:
            lots.append([t, f, prim, None])
    return out


def analyse(recs: list[dict], all_runs: bool = False, run: int = -1) -> dict:
    # 12 Dec audit 2, journal-1: by default only the LAST run in the list (from its last fresh `start`), so the
    # summed journal rows and the '(ledger)' rows describe the same trades and `hours` is that run's own.
    # all_runs=True is the old whole-folder view. review E: `run` picks one run by its index in split_runs()
    # (negative from the end), so an earlier run stays readable after a newer one started in the same folder.
    runs = split_runs(recs)
    runs_total = len(runs)
    unmarked = bool(runs) and not _fresh(runs[0][0])       # a leading block with no run marker (older journals)
    sel = None
    if not all_runs and runs:
        if not -runs_total <= run < runs_total:
            raise ValueError(f"no run {run}: the folder holds runs 0 to {runs_total - 1}")
        sel = run % runs_total
        runs = [runs[sel]]
    recs = [r for run in runs for r in run]
    by = defaultdict(list)
    for r in recs:
        by[r.get("kind")].append(r)
    fills = by["fill"]
    tx = [f for f in fills if f["leg"] == "txflow"]
    hl = [f for f in fills if f["leg"] == "hedge"]
    # hedge delay: each TxFlow fill to the hedge fill that covered it (13 Dec audit, jrnl-2: first in, first out; see
    # _hedge_delays). 12 Dec audit 2, journal-2: within its own run only (a dust fill left unhedged when a run ended
    # is not hedged by the next run's fill); restarts that resumed the run are inside it, so a restart between a fill
    # and its hedge still counts.
    delays = [x for run in runs for x in _hedge_delays(run)]
    naked = [r["after_s"] for r in by["hedged"]]
    plans = by["plan"]
    # 12 Dec audit 2, clock-4: the newest ledger, by epoch then time. `ledger + epoch` lists put every finished
    # week's `epoch` record after the current week's ledgers, so the report showed a stale week as current.
    ledgers = by["ledger"] + by["epoch"]
    last = max(ledgers, key=lambda r: (r.get("epoch") or 0, r.get("t") or 0)) if ledgers else {}
    weeks = [w for run in runs for w in _week_ledgers(run)]
    ledger_runs = sum(1 for run in runs if any(r.get("kind") in ("ledger", "epoch") for r in run))
    # hours: each run's own span, added up (the gaps between runs are not run time). review E: for the unmarked block,
    # each process's own span, so the downtime between its old runs does not count. 13 Dec audit 6, report-2: a
    # marked run's `hours` is its running time, in both views: its span less the downtime its resumed `start` records
    # journalled (down_s, none counts 0; never more than the gap before that start). --all took each process's first
    # to last record, which dropped up to 5 minutes before each stop. `span_h` keeps the span, downtime included.
    span_unmarked = unmarked and (all_runs or sel == 0)
    hours = span_h = 0.0
    for run in runs:
        if not _fresh(run[0]):
            h = sum((seg[-1]["t"] - seg[0]["t"]) / 3600 for seg in _processes(run))
            hours, span_h = hours + h, span_h + h
            continue
        down = sum(max(0.0, min(float(r.get("down_s") or 0), r["t"] - run[i - 1]["t"]))
                   for i, r in enumerate(run) if i and r.get("kind") == "start" and r.get("resumed") is True)
        span = run[-1]["t"] - run[0]["t"]
        hours, span_h = hours + max(0.0, span - down) / 3600, span_h + span / 3600
    # 12 Dec audit, funding-1: a restart inside the 2 s before a state save books and journals a settled hour a
    # second time (the ledger rolls back with the state, the journal does not). Each leg books each hour at most
    # once, so records that carry an `hour` count once per (leg, sym, hour), the last one kept, as boost_hours does
    # for `gap`. Records of the legacy hourly path carry no `hour` and are all summed, as before. (12 Dec audit 2,
    # journal-1: and per run, since two runs are two paper accounts.)
    fund_hour, fund_legacy = {}, []
    for i, run in enumerate(runs):
        for r in run:
            if r.get("kind") != "funding":
                continue
            if r.get("hour") is None:
                fund_legacy.append(r)
            else:
                fund_hour[(i, r.get("leg"), r.get("sym"), r.get("hour"))] = r
    first = runs[-1][0] if runs else {}
    return {
        "runs": len(runs), "runs_total": runs_total, "all_runs": all_runs, "run_index": sel,
        "unmarked": span_unmarked,                             # the span holds records with no run marker
        "run_start": (first.get("run_started") or first.get("t")) if _fresh(first) else None,
        "restarts": sum(1 for r in by["start"] if r.get("resumed") is True),
        "ledger": _sum_ledgers(weeks), "ledger_weeks": weeks, "ledger_runs": ledger_runs,
        "boost": boost_hours(by["gap"]), "turns": sum(1 for r in by["boost"] if r.get("why") == "gap"),
        "hours": hours, "span_h": span_h,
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


def _utc(t) -> str:
    return "-" if not t else time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime(float(t)))


def _run_list(recs: list[dict]) -> str:
    """review E: one line naming each run in the folder (its index for --run, fresh start, last record, TxFlow
    fills), so an earlier run can be picked after a newer one started."""
    parts = []
    for i, run in enumerate(split_runs(recs)):
        st = (run[0].get("run_started") or run[0].get("t")) if _fresh(run[0]) else None
        n = sum(1 for r in run if r.get("kind") == "fill" and r.get("leg") == "txflow")
        parts.append(f"{i}: {'fresh ' + _utc(st) if st else 'no run marker, from ' + _utc(run[0].get('t'))} to "
                     f"{_utc(run[-1].get('t'))}, {n} TxFlow fills")
    return "Runs in this folder (--run N shows one, negative counts from the end): " + "; ".join(parts) + "."


def report_cli(folder: str, all_runs: bool = False, run: int = -1) -> int:
    p = Path(folder)
    recs = load(p)
    if not recs:
        print(f"no dn-*.jsonl journals in {p}")
        return 1
    try:
        a = analyse(recs, all_runs=all_runs, run=run)
    except ValueError as e:
        print(f"{e}\n{_run_list(recs)}")
        return 1
    # 12 Dec audit 2, journal-1: the header says which run(s) the table covers; the '(ledger)' rows are the
    # covered runs' weekly ledgers added up (clock-4: never a stale week's record shown as current).
    L = a["ledger"]
    last = a["run_index"] == a["runs_total"] - 1
    # 13 Dec audit 6, report-2: the hours running (the downtime the restarts journalled left out) next to the span
    if all_runs:
        marked = a["runs_total"] - (1 if a["unmarked"] else 0)
        print(f"## Pair runs {p}: every run in the folder, added up ({marked} with a fresh-start record"
              + (", plus earlier records with no run marker" if a["unmarked"] else "")
              + f"; {a['hours']:.1f} h running: each run's span less the downtime its restarts journalled"
              + (", and each process's own span for the records with no run marker" if a["unmarked"] else "")
              + f"; {a['span_h']:.1f} h with that downtime)\n")
    elif a["run_start"]:
        # older journals carry no run marker, so the number of earlier runs is not known: say only that they exist
        more = ""
        if a["runs_total"] > 1:
            more = ("; the folder holds earlier runs too, --all adds them up" if last
                    else f"; run {a['run_index']} of the {a['runs_total']} in the folder, not the newest")
        print(f"## Pair run {p}: the run that started fresh {_utc(a['run_start'])} ({a['span_h']:.1f} h from its "
              f"start to its last record, {a['hours']:.1f} h of them running: the downtime of its {a['restarts']} "
              f"resumed restart(s) left out" + more + ")\n")
    elif a["runs_total"] > 1:
        print(f"## Pair run {p}: the records before the first fresh-start record ({a['hours']:.1f} h, each process's "
              f"own span; they carry no run marker, so the runs among them count as one)\n")
    else:
        print(f"## Pair run {p} ({a['hours']:.1f} h, each process's own span; no fresh-start record, so every record "
              f"in the folder)\n")
    if a["runs_total"] > 1:
        print(_run_list(recs) + "\n")
    print("| Item | Value |\n|---|---|")
    for k in ("tx_fills", "hl_fills", "tx_volume", "hl_volume", "tx_fees", "hl_fees", "tx_maker_share",
              "funding_usd", "hedge_delay_med_s", "hedge_delay_max_s", "naked_episodes", "naked_max_s",
              "forced_flattens", "liq_warnings", "vetoes", "venue_down", "plans"):
        print(f"| {k} | {_fmt(a[k], 3) if isinstance(a[k], float) else a[k]} |")
    if L:
        weeks = a["ledger_weeks"]
        # review E: in --all two runs can share a calendar week; each run's week is then its own row and ledger
        n_ep = len({w.get("epoch") for w in weeks})
        tag = ("ledger" if len(weeks) == 1 else f"ledger, {len(weeks)} weeks added up" if n_ep == len(weeks)
               else f"ledger, {len(weeks)} run-weeks over {n_ep} calendar week{'s' if n_ep != 1 else ''} added up")
        print(f"| legging_cost ({tag}) | {_fmt(L.get('legging_cost'), 3)} |")
        print(f"| avg_oi_usd ({tag}) | {_fmt(L.get('avg_oi_usd'))} |")
        print(f"| cost_usd ({tag}: fees + legging - funding) | {_fmt(L.get('cost_usd'), 3)} |")
        f_l = (L.get("funding_tx") or 0) + (L.get("funding_hl") or 0)
        print(f"\nThe ledger over the same span (journalled every 5 minutes, so it may trail the rows above by that "
              f"much): tx_fills {L.get('tx_fills', '-')}, tx_volume {_fmt(L.get('tx_volume'))}, funding {f_l:.3f}.")
        if a["ledger_runs"] < a["runs"]:
            print(f"Only {a['ledger_runs']} of the {a['runs']} runs journalled a ledger: the ledger rows cover "
                  f"those, the journal rows all of them.")
        if a["unmarked"]:
            print("Records before the first fresh-start record carry no run marker: the runs among them count as one, "
                  "so their ledger rows show only the last ledger of each week.")
        if len(weeks) > 1:
            if n_ep < len(weeks):
                print("One row per run and week: a week that two runs shared has a row for each.")
            print("\n| Week from | Ledger at | Hours | TxFlow fills | TxFlow volume | Funding | Legging | cost_usd "
                  "| avg OI |\n|---|---|---|---|---|---|---|---|---|")
            for w in weeks:
                fw = (w.get("funding_tx") or 0) + (w.get("funding_hl") or 0)
                print(f"| {_utc(w.get('epoch'))} | {_utc(w.get('t'))} | {_fmt(w.get('hours'))} | "
                      f"{w.get('tx_fills', '-')} | {_fmt(w.get('tx_volume'))} | {fw:.3f} | "
                      f"{_fmt(w.get('legging_cost'), 3)} | {_fmt(w.get('cost_usd'), 3)} | {_fmt(w.get('avg_oi_usd'))} |")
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
