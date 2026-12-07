r"""Backtest of the pair's SIZE rules for the fixed-direction (hedge-boost) pair: how much position each leverage
setting keeps, with and without hand transfers between the two accounts. Nothing here trades or reads an account.

    .venv\Scripts\python.exe tools\fetch_klines.py --symbols BTC --days 182
    .venv\Scripts\python.exe tools\dn_size_backtest.py --levs 1.5,2,3,5 --transfers never,weekly,daily
    .venv\Scripts\python.exe tools\dn_size_backtest.py --levs 3 --transfers never --dir -1 --trace
        --start 2026-12-03T09:16 --events 2026-12-03T21:19=exit,2026-12-03T22:19=enter      (replay of a paper run)

Two accounts with c = $250 each, one market, opposite positions of the same size; margin does not net across them.
dir -1 = the primary account short / the hedge account long (Lighter's W16-W17 crypto row: short Robinhood Chain,
long Core), +1 the reverse. The rules are the bot's own (lbot/strategies/delta_neutral.py; defaults in
lbot/strategies/dn_config.py), with L = dn.leverage of both legs:

  SIZE      total = min(0.95*L*c, 0.95*L*eqA, 0.95*L*eqB)   (PairController.total_target_usd; eq = live equity)
  ENTER     plan = total at the current price                (Planner.plan, "enter")
  CUT       every plan tick (60 s = one bar, at its close): plan $ > 1.05 x total -> plan and units x total / plan
            ("scaled to cap"). The plan's $ stay at the price the plan was written at: the bot's default
            (dn.alloc.mark_to_market false). --mark-to-market is the bot with that option on
  REGROW    at most once per 24 h (turnover daily) and 4 h after the last plan change: total - plan >= $50 ->
            plan = total, units = total / price ("resize"). An increase waits while a leg's projected liquidation
            distance is under T x 1.5, or the bot is hold-only
  T RULE    auto-deleverage: a leg's liquidation distance D = (eq - mmr*n) / n under T = clamp(3 x 1 h range, 1.5,
            25) % -> both legs x r, r = min over legs of eq / (n * (1.25*T + mmr)), at most 0.95; tested at the
            bar's adverse extreme (low for the long leg, high for the short leg)
  HOLD-ONLY weekly cost > $2.50 (until Monday 00:00 UTC) or taker hedges > $2,000 in a UTC day (until the next
            day): no entries or increases
  TRANSFER  never | weekly (Friday 00:00 UTC, the start of a points week) | daily (00:00 UTC) | alert:H (H hours
            after the bot's own COLLATERAL alert came on: one leg's free margin (eq - n/L) / eq under 10% while the
            other's is over 30%, cleared 2 points past those bars): both accounts are set to half the pair's
            equity. Free and instant here; a real one costs fees and time, and only the owner can make it (the
            bot never moves funds)
  --flip-weekly: the given direction changes every Friday 00:00 UTC (exit, re-entry an hour later at the new
            price). Lighter's table can change weekly; its history is not known here, so the default (never) and
            this flag are the two ends
  --mark-to-market (or --remark): the bot with dn.alloc.mark_to_market on. CUT and REGROW compare the plan's units
            at the CURRENT price with total. Without it (the bot's default) they compare the plan's $ at the price
            the plan was written at, so after a fall a position counts as bigger than it is and after a rise as
            smaller. tests/test_dn_size_backtest.py runs the bot's own Planner against both

ASSUMPTIONS: a cut or regrow fills at the bar's close and a T-rule trim at the adverse extreme, each costing
LEG_BPS of its notional (the config's planning figure; the 72 h paper run of 3-6 Dec 2026 measured 2.7 bps); fees
0 (Standard accounts); funding, the basis between the two exchanges, the carry rule, the volatility guard, order
minimums and the time a maker order waits are ignored; the direction never flips; one price series (Binance
USDT-margined 1-minute candles) stands for both exchanges. A liquidated leg closes both legs at that price and the
pair stays flat until the next 00:00 UTC.
"""
from __future__ import annotations

import argparse
import bisect
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from dn_lev_backtest import load, threshold  # noqa: E402  (the same candle cache and the same T series)

C0 = 250.0                      # collateral per account
MMR = 0.012                     # dn.mmr
BAND = 1.05                     # Planner.plan: plans are scaled down once they exceed the cap by 5%
REBAL_S, HOLD_S, REBAL_MIN = 24 * 3600.0, 4 * 3600.0, 50.0     # turnover daily; alloc.rebalance_min_usd
TARGET_HEADROOM, ENTRY_HEADROOM = 1.25, 1.5                    # dn.deleverage
LEG_BPS = 3.0                   # costs_bps.legging of config.dn-lighter-hedge
WEEK_BUDGET, TAKER_DAY_CAP = 2.5, 2000.0                       # dn.budget.weekly_cost_usd, dn.hedge.taker_cap_usd_day
DAY_MS, WEEK_MS = 86_400_000, 7 * 86_400_000
MON, FRI = 4, 1                 # day number (since 1970-01-01, a Thursday) mod 7 of a Monday / a Friday


def simulate(data, T, L: float, transfer: str, direction: int, i0: int = 0, i1: int | None = None,
             events: list[tuple[int, str]] | None = None, trace: list | None = None, c0: float = C0,
             leg_bps: float = LEG_BPS, remark: bool = False) -> dict:
    """One run over bars [i0, i1). Account A holds the primary leg, account B the hedge leg; direction -1 makes A
    the short leg. Returns the totals; `trace` (a list) collects every change of the position."""
    ts, o, h, l, c = data
    i1 = len(ts) if i1 is None else i1
    cap = 0.95 * L * c0
    eq = {"S": c0, "L": c0}                 # equity of the account holding the short leg / the long leg
    u = 0.0                                 # units on each leg
    plan_usd = plan_u = 0.0
    want = True                             # the given direction is on (events switch it)
    pm = o[i0]                              # last mark price
    last_reb = ts[i0] / 1000.0              # the first plan call counts as a rebalance, as in the bot
    changed_at = -1e18
    hold_until = flat_until = 0.0
    week_cost = day_taker = 0.0
    alert_delay = float(transfer.split(":")[1]) * 3600.0 if transfer.startswith("alert:") else None
    alert_since = None                      # when the collateral alert came on
    last_day = ts[i0] // DAY_MS
    ev = sorted(events or [])
    ei = 0
    st = {"notional": 0.0, "bars": 0, "flat_bars": 0, "cut": 0, "regrow": 0, "enter": 0, "delev": 0, "liq": 0,
          "traded": 0.0, "cost": 0.0, "minD": 1e9, "min_pos": 1e18, "min_eq": c0, "hold_bars": 0,
          "blocked_bars": 0, "alert_bars": 0, "moves": [], "weeks": {}}

    def note(t_ms: int, kind: str, px: float) -> None:
        if trace is not None:
            a, b = (eq["S"], eq["L"]) if direction < 0 else (eq["L"], eq["S"])
            trace.append((t_ms, kind, u, px, a, b, plan_usd))

    def trade(units: float, px: float) -> None:
        nonlocal week_cost, day_taker
        usd = abs(units) * px
        cost = usd * leg_bps / 1e4
        eq["S"] -= cost / 2.0
        eq["L"] -= cost / 2.0
        week_cost += cost
        day_taker += usd
        st["traded"] += usd
        st["cost"] += cost

    def mark(px: float) -> None:
        nonlocal pm
        if u:
            eq["L"] += u * (px - pm)
            eq["S"] -= u * (px - pm)
        pm = px

    for i in range(i0, i1):
        t_ms = ts[i]
        now = t_ms / 1000.0 + 60.0          # the plan tick is at the bar's close
        day = t_ms // DAY_MS
        if day != last_day:                 # 00:00 UTC (or the first bar after it)
            last_day = day
            day_taker = 0.0
            if day % 7 == MON:
                week_cost = 0.0
            if transfer == "daily" or (transfer == "weekly" and day % 7 == FRI):
                mark(o[i])
                half = (eq["S"] + eq["L"]) / 2.0
                st["moves"].append(abs(eq["S"] - half))
                eq["S"] = eq["L"] = half
        while ei < len(ev) and ev[ei][0] <= t_ms:
            kind = ev[ei][1]
            ei += 1
            if kind == "exit":
                mark(o[i])
                if u:
                    trade(u, o[i])
                u = plan_usd = plan_u = 0.0
                want = False
                changed_at = now
                note(t_ms, "exit", o[i])
            elif kind == "enter":
                want = True
        if u > 0:
            hi, lo = h[i], l[i]
            n_l, n_s = u * lo, u * hi
            d_l = (eq["L"] + u * (lo - pm) - MMR * n_l) / n_l * 100.0
            d_s = (eq["S"] - u * (hi - pm) - MMR * n_s) / n_s * 100.0
            d = min(d_l, d_s)
            if d < st["minD"]:
                st["minD"] = d
            if d <= 0.0 or d < T[i]:
                px = lo if d_l <= d_s else hi
                mark(px)
                if d <= 0.0:                 # liquidation: both legs closed there, flat until the next UTC day
                    eq["S"], eq["L"] = max(eq["S"], 0.0), max(eq["L"], 0.0)
                    u = plan_usd = plan_u = 0.0
                    st["liq"] += 1
                    flat_until = (day + 1) * DAY_MS / 1000.0
                    note(t_ms, "LIQUIDATED", px)
                else:
                    n = u * px
                    tp = TARGET_HEADROOM * T[i] / 100.0
                    r = max(0.0, min(0.95, eq["L"] / (n * (tp + MMR)), eq["S"] / (n * (tp + MMR))))
                    trade(u * (1.0 - r), px)
                    u *= r
                    plan_u, plan_usd, changed_at = u, u * px, now
                    st["delev"] += 1
                    note(t_ms, f"T-rule x{r:.3f}", px)
        mark(c[i])
        px = pm
        if alert_delay is not None:         # PairController._collateral_guard, then the owner's transfer
            lo_eq, hi_eq = min(eq["S"], eq["L"]), max(eq["S"], eq["L"])
            band = 2.0 if alert_since is not None else 0.0
            im = u * px / L
            if u > 0 and lo_eq > 0 and (lo_eq - im) / lo_eq * 100.0 < 10.0 + band \
                    and (hi_eq - im) / hi_eq * 100.0 > 30.0 - band:
                alert_since = now if alert_since is None else alert_since
                st["alert_bars"] += 1
                if now - alert_since >= alert_delay:
                    half = (eq["S"] + eq["L"]) / 2.0
                    st["moves"].append(abs(eq["S"] - half))
                    eq["S"] = eq["L"] = half
                    alert_since = None
            else:
                alert_since = None
        if week_cost > WEEK_BUDGET:
            hold_until = max(hold_until, ((day - MON) // 7 + 1) * 7 * 86400.0 + MON * 86400.0)
        if day_taker > TAKER_DAY_CAP:
            hold_until = max(hold_until, (day + 1) * 86400.0)
        hold = now < hold_until
        total = max(0.0, min(cap, 0.95 * L * eq["S"], 0.95 * L * eq["L"]))
        if want and now >= flat_until:
            held = plan_u * px if remark else plan_usd      # the bot: the plan's $ at the price it was written at
            if plan_usd <= 0.0:
                if not hold and total >= REBAL_MIN:
                    plan_usd, plan_u, changed_at = total, total / px, now
                    st["enter"] += 1
            elif held > BAND * total:
                plan_u *= total / held
                plan_usd = total
                st["cut"] += 1
            elif now - last_reb >= REBAL_S and now - changed_at >= HOLD_S and not hold \
                    and total - held >= REBAL_MIN:
                plan_usd, plan_u, changed_at, last_reb = total, total / px, now, now
                st["regrow"] += 1
        if u > plan_u + 1e-12:
            trade(u - plan_u, px)
            u = plan_u
            note(t_ms, "cut", px)
        elif u < plan_u - 1e-12:
            n_new = plan_u * px
            worst = min(eq["S"], eq["L"])
            if not hold and n_new <= L * worst + 1e-9 \
                    and (worst - MMR * n_new) / n_new * 100.0 >= ENTRY_HEADROOM * T[i]:
                trade(plan_u - u, px)
                u = plan_u
                note(t_ms, "grow", px)
            else:
                st["blocked_bars"] += 1
        n_now = u * px
        st["notional"] += n_now
        st["bars"] += 1
        if u <= 0.0:
            st["flat_bars"] += 1
        elif n_now < st["min_pos"]:
            st["min_pos"] = n_now
        if hold:
            st["hold_bars"] += 1
        low = min(eq["S"], eq["L"])
        if low < st["min_eq"]:
            st["min_eq"] = low
        wk = (day - FRI) // 7               # points weeks run Friday to Thursday
        w = st["weeks"].get(wk)
        if w is None:
            st["weeks"][wk] = [n_now, 1]
        else:
            w[0] += n_now
            w[1] += 1
    st["end_units"], st["end_px"] = u, pm
    st["end_eq"] = (eq["S"], eq["L"]) if direction < 0 else (eq["L"], eq["S"])   # (account A, account B)
    return st


def fin(st: dict) -> dict:
    """Per-run figures: averages per leg in $, counts per week."""
    nb = st["bars"]
    wks = nb / 10080.0
    full = [v[0] / v[1] for v in st["weeks"].values() if v[1] == 10080]
    moves = [m for m in st["moves"] if m >= 5.0]         # the bot's alert never names less than $5
    return {"avg": st["notional"] / nb, "worst_week": min(full) if full else float("nan"),
            "best_week": max(full) if full else float("nan"), "min_pos": st["min_pos"],
            "cuts_w": st["cut"] / wks, "regrow_w": st["regrow"] / wks, "traded_w": st["traded"] / wks,
            "cost_w": st["cost"] / wks, "minD": st["minD"], "liq": st["liq"], "delev": st["delev"],
            "hold_days": st["hold_bars"] / 1440.0, "flat_days": st["flat_bars"] / 1440.0, "min_eq": st["min_eq"],
            "moves": len(moves), "move_avg": sum(moves) / len(moves) if moves else 0.0,
            "move_max": max(moves) if moves else 0.0, "end_pos": st["end_units"] * st["end_px"],
            "end_eq": st["end_eq"], "weeks": wks}


def utc_ms(s: str) -> int:
    return int(datetime.fromisoformat(s).replace(tzinfo=timezone.utc).timestamp() * 1000)


def hhmm(t_ms: int) -> str:
    return datetime.fromtimestamp(t_ms / 1000, timezone.utc).strftime("%m-%d %H:%M")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--market", default="BTC")
    ap.add_argument("--levs", default="1.5,2,3,5")
    ap.add_argument("--transfers", default="never,weekly,daily")
    ap.add_argument("--dir", type=int, default=-1, choices=(-1, 1),
                    help="-1 = primary short / hedge long, 1 = the reverse. Only names the two accounts in the "
                         "output: with equal accounts and rules the sizes are the same either way")
    ap.add_argument("--days", type=float, default=0, help="use only the LAST N days of the cache (default: all)")
    ap.add_argument("--start", default=None, help="UTC, e.g. 2026-12-03T09:16 (default: the first candle)")
    ap.add_argument("--end", default=None, help="UTC (default: the last candle)")
    ap.add_argument("--events", default="", help="replay: UTC=exit|enter, comma separated")
    ap.add_argument("--flip-weekly", action="store_true",
                    help="the direction changes every Friday 00:00 UTC: exit, re-entry an hour later")
    ap.add_argument("--mark-to-market", "--remark", dest="remark", action="store_true",
                    help="the bot with dn.alloc.mark_to_market on: cuts and regrows price the plan at the current "
                         "price (default: the bot without it, the plan's dollars at the price it was written at)")
    ap.add_argument("--trace", action="store_true", help="print every change of the position")
    ap.add_argument("--out", default=None, help="also write the tables to this file")
    a = ap.parse_args(argv)
    data = load(a.market.upper(), a.days)
    ts = data[0]
    T = threshold(data[2], data[3])
    i0 = bisect.bisect_left(ts, utc_ms(a.start)) if a.start else 0
    i1 = bisect.bisect_right(ts, utc_ms(a.end)) if a.end else len(ts)
    if not 0 <= i0 < i1:
        raise SystemExit("no candles in that window: run tools/fetch_klines.py first")
    events = [(utc_ms(x.split("=")[0]), x.split("=")[1]) for x in a.events.split(",") if x]
    if a.flip_weekly:
        first = (ts[i0] // DAY_MS + 1) * DAY_MS
        for t in range(first, ts[i1 - 1], DAY_MS):
            if (t // DAY_MS) % 7 == FRI:
                events += [(t, "exit"), (t + 3_600_000, "enter")]
    levs = [float(x) for x in a.levs.split(",")]
    transfers = a.transfers.split(",")
    gaps = sum(1 for j in range(i0 + 1, i1) if ts[j] - ts[j - 1] != 60_000)
    out = [f"# Pair size backtest: {a.market.upper()}, {hhmm(ts[i0])} to {hhmm(ts[i1 - 1])} UTC "
           f"({(i1 - i0) / 1440:.1f} days, {gaps} gaps in the candles), ${C0:.0f} per account, price "
           f"{data[1][i0]:,.0f} -> {data[4][i1 - 1]:,.0f} (low {min(data[3][i0:i1]):,.0f}, high "
           f"{max(data[2][i0:i1]):,.0f})\n",
           "Position figures are $ per leg. A = the primary account, B = the hedge account "
           f"(dir {a.dir:+d}: A is the {'short' if a.dir < 0 else 'long'} leg)."
           f"{' The direction flips every Friday 00:00 UTC.' if a.flip_weekly else ''}"
           f"{' The plan is priced at the current price (dn.alloc.mark_to_market).' if a.remark else ''}\n",
           "| leverage | transfers | start $ | average $ | worst full week $ | best full week $ | lowest $ | end $ "
           "| end equity A / B $ | poorer account's low $ | cuts / week | regrows / week | traded $ / week "
           "| cost $ / week | closest to liquidation % | liquidations | T-rule trims | hold-only days "
           "| transfers >= $5: n, average $, largest $ |",
           "|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|"]
    traces = []
    for L in levs:
        for tr in transfers:
            trace = [] if a.trace else None
            r = fin(simulate(data, T, L, tr, a.dir, i0, i1, events, trace, remark=a.remark))
            out.append(f"| {L:g}x | {tr} | {0.95 * L * C0:.0f} | {r['avg']:.0f} | {r['worst_week']:.0f} "
                       f"| {r['best_week']:.0f} | {r['min_pos']:.0f} | {r['end_pos']:.0f} "
                       f"| {r['end_eq'][0]:.2f} / {r['end_eq'][1]:.2f} | {r['min_eq']:.0f} | {r['cuts_w']:.1f} "
                       f"| {r['regrow_w']:.1f} | {r['traded_w']:,.0f} | {r['cost_w']:.2f} | {r['minD']:.1f} "
                       f"| {r['liq']} | {r['delev']} | {r['hold_days']:.1f} "
                       f"| {r['moves']}, {r['move_avg']:.0f}, {r['move_max']:.0f} |")
            if trace is not None:
                traces += ["", f"## Trace: {L:g}x, transfers {tr}\n"]
                traces += [f"    {hhmm(t)} {k:<14} units {u:.5f} @ {px:,.1f}  A {ea:.2f}  B {eb:.2f}  plan ${pu:.2f}"
                           for t, k, u, px, ea, eb, pu in trace]
    txt = "\n".join(out + traces)
    print(txt)
    if a.out:
        Path(a.out).parent.mkdir(parents=True, exist_ok=True)
        Path(a.out).write_text(txt + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
