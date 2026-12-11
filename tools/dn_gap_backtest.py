r"""Backtest of the DIRECTION rule for Lighter's hourly Hedge boost (lbot/strategies/dn_gap.py), on the settled
funding of both Lighter exchanges. Public data only: nothing here trades or reads an account.

    .venv\Scripts\python.exe tools\dn_gap_backtest.py fetch                 history of every market on both exchanges
    .venv\Scripts\python.exe tools\dn_gap_backtest.py                       the rules compared, then market by market
    .venv\Scripts\python.exe tools\dn_gap_backtest.py --markets BTC,SOL,XRP --window 48 --lead 6 --weekly

From 11 Dec 2026 the boosted direction of each hour is the one that closes the funding gap between Robinhood Chain
and Core when the hour ends. gap = RH funding - Core funding (%/h, + = longs pay): gap > 0 boosts SHORT RH / long
Core, gap < 0 the reverse, gap = 0 nothing (counted apart as "no gap"). The boosted direction also earns the gap.

What is compared, each on $1,000 a side, an hour's direction always decided before the hour:
  short RH / long RH    one direction, never changed
  last sign             the boosted direction of the last hour that had a gap
  majority W h +L       the bot's rule (dn.boost.auto): over the last W settled hours, hours with a positive gap minus
                        hours with a negative one; the direction changes when the other one leads by MORE than L
  hindsight             each hour's own boosted direction: not available to anyone, the upper bound on boosted hours
  --planner             the bot's planner on top of the majority rule: an entry needs the carry average (24 h) in the
                        direction at dn.boost.min_carry_pct_h or better, a position is held at least 4 h, and one whose
                        carry stays under the exit level for 6 h is left (dn_config defaults of config.dn-lighter-hedge)

Columns: share of hours boosted / in the wrong direction / with no gap / flat; turns a week; USD a week per $1,000 a
side: funding carry earned, the turns' cost, and what is left.

ASSUMPTIONS: a turn (close and open, both legs) costs --turn-bps of the position, 7 by default: the paper runs of
29 Nov - 11 Dec measured 3.4 bps one way ($3,959 traded). A turn takes no time. The position is the same $1,000
all the time, fully hedged. Points themselves are not modelled: nobody outside Lighter knows what an hour with no
gap earns, so the boosted share is a floor for such hours, not a forecast.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import math
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from lbot.strategies import dn_gap  # noqa: E402

CACHE = ROOT / "data" / "cache" / "lighter-fundings.json"
ENVS = ("rh", "mainnet")              # the primary leg's exchange (points), the hedge leg's
TAU_H, MIN_HOLD_H, CONFIRM_H, COOL_H = 24.0, 4, 6, 1      # carry.tau_h, turnover daily, flip_confirm_h, reentry_cooldown_h
ONE_WAY_PCT = 0.035                   # the planner's one-way cost of config.dn-lighter-hedge (3.5 bps), in percent
EXIT_HORIZON_H = 24.0                 # carry.exit_horizon_h


# ---------------------------------------------------------------------------------------------- data

async def fetch(pages: int) -> None:
    """Every perp listed on BOTH exchanges: market details and `pages` x 750 hours of settled funding."""
    from lbot.envs import get_env
    from lbot.marketdata import Rest

    async def get(rest, path, params=None):
        for i in range(4):
            try:
                return await rest.get(path, params)
            except Exception as e:  # noqa: BLE001 - public endpoint: wait and try again
                if i == 3:
                    raise
                print(f"  retry {path}: {e!r:.80}", flush=True)
                await asyncio.sleep(3.0 * (i + 1))

    now = int(time.time())
    rests, markets, fund = {}, {}, {}
    for env in ENVS:
        rests[env] = Rest(get_env(env).rest)
        await rests[env].__aenter__()
        d = await get(rests[env], "/api/v1/orderBookDetails")
        markets[env] = {x["symbol"]: {k: x.get(k) for k in ("market_id", "daily_quote_token_volume",
                                                             "min_initial_margin_fraction", "open_interest")}
                        for x in d.get("order_book_details", []) if x.get("market_type", "perp") == "perp"}
        fund[env] = {}
    both = sorted(set(markets["rh"]) & set(markets["mainnet"]))
    print(f"Robinhood Chain {len(markets['rh'])} perps, Core {len(markets['mainnet'])}, on both {len(both)}", flush=True)
    try:
        for n, s in enumerate(both, start=1):
            for env in ENVS:
                rows, end = {}, now
                for _ in range(pages):
                    r = await get(rests[env], "/api/v1/fundings",
                                  {"market_id": markets[env][s]["market_id"], "resolution": "1h",
                                   "start_timestamp": end - 760 * 3600, "end_timestamp": end, "count_back": 750})
                    got = r.get("fundings") or []
                    for x in got:
                        sign = 1.0 if x.get("direction") == "long" else -1.0
                        rows[int(round(int(x["timestamp"]) / 3600.0)) * 3600] = [sign * float(x["rate"]),
                                                                                 sign * float(x.get("value") or 0.0)]
                    await asyncio.sleep(1.05)
                    if len(got) < 700:
                        break
                    end = min(int(x["timestamp"]) for x in got) - 1
                fund[env][s] = sorted([t, *v] for t, v in rows.items())
            print(f"{n}/{len(both)} {s}: {len(fund['rh'][s])} h and {len(fund['mainnet'][s])} h", flush=True)
    finally:
        for r in rests.values():
            await r.close()
    CACHE.parent.mkdir(parents=True, exist_ok=True)
    CACHE.write_text(json.dumps({"at": now, "markets": markets, "fundings": fund}), encoding="utf-8")
    print(f"saved {CACHE}")


def load(path: Path | None = None) -> dict:
    path = path or CACHE
    if not path.exists():
        raise SystemExit(f"no funding history at {path}: run  tools\\dn_gap_backtest.py fetch  first")
    return json.loads(path.read_text(encoding="utf-8"))


def gaps_of(data: dict, sym: str) -> tuple[list[int], list[float]]:
    """(hours, gap per hour) of one market over the hours BOTH exchanges settled: gap = RH - Core, %/h."""
    a = {int(t): float(r) for t, r, *_ in data["fundings"]["rh"].get(sym, [])}
    b = {int(t): float(r) for t, r, *_ in data["fundings"]["mainnet"].get(sym, [])}
    ts = sorted(set(a) & set(b))
    return ts, [round(a[t] - b[t], 6) for t in ts]


def volume(data: dict, sym: str) -> float:
    return float(data["markets"]["rh"].get(sym, {}).get("daily_quote_token_volume") or 0.0)


def max_leverage(data: dict, sym: str) -> float:
    f = max(int(data["markets"][e].get(sym, {}).get("min_initial_margin_fraction") or 10_000) for e in ENVS)
    return 10_000.0 / f


# ---------------------------------------------------------------------------------------------- rules

def before(out: list[int], start: int) -> list[int]:
    """A rule's direction AFTER each hour -> the direction held DURING each hour (decided before it)."""
    return [start] + out[:-1]


def rule_fixed(gaps, d: int) -> list[int]:
    return [d] * len(gaps)


def rule_last_sign(gaps, start: int = -1) -> list[int]:
    out, d = [], start
    for g in gaps:
        d = dn_gap.boosted_dir(g) or d
        out.append(d)
    return before(out, start)


def rule_majority(gaps, window: int, lead: int, start: int = -1) -> list[int]:
    return before(dn_gap.replay(gaps, start, window, lead), start)


def rule_hindsight(gaps, start: int = -1) -> list[int]:
    out, d = [], start
    for g in gaps:
        d = dn_gap.boosted_dir(g) or d
        out.append(d)
    return out


def rule_planner(gaps, window: int, lead: int, min_carry: float = 0.0, start: int = -1) -> list[int]:
    """The bot's planner (Planner._decide_boost), hour by hour, on top of the majority rule: what is held when each
    hour ends. tests/test_dn_gap_backtest.py runs the bot's own Planner against it."""
    want_after = dn_gap.replay(gaps, start, window, lead)
    a = 1.0 - math.exp(-1.0 / TAU_H)
    level = min(min_carry, 0.0) - ONE_WAY_PCT / EXIT_HORIZON_H   # Planner.boost_exit_level
    ema, pos, held_h, below_since, cool, out = None, 0, 0, None, 0, []
    for t, g in enumerate(gaps):
        want = start if t == 0 else want_after[t - 1]            # decided on the hours settled before this one
        ok = ema is not None and ema * want >= min_carry         # carry = hedge - primary funding = -gap
        if pos and ema is not None and ema * pos < level:
            below_since = t if below_since is None else below_since
        else:
            below_since = None
        if pos == 0:
            if want and ok and cool <= 0:
                pos, held_h = want, 0
        elif want != pos:
            if held_h >= MIN_HOLD_H:                             # turned: out, and back in the other way if it pays
                pos, held_h, below_since = (want if (want and ok) else 0), 0, None
        elif below_since is not None and t - below_since >= CONFIRM_H and held_h >= MIN_HOLD_H:
            pos, held_h, below_since, cool = 0, 0, None, COOL_H          # holding cost more than leaving
        cool -= 1
        out.append(pos)
        held_h += 1
        ema = -g if ema is None else ema + a * (-g - ema)
    return out


def evaluate(gaps: list[float], dirs: list[int], hours: int, turn_bps: float) -> dict:
    """The last `hours` of one market: shares of hours and USD a week per $1,000 a side."""
    r = dn_gap.score(gaps[-hours:], dirs[-hours:], flip_bps=turn_bps)
    # 12 Dec audit, tools-1: score() counts a change only inside the slice it gets, so a turn into the window's
    # first hour went uncharged although that hour's carry is booked in the new direction. Charge it here (score's
    # own convention is used elsewhere and stays); the same cost formula as score, at its default $1,000 a side.
    if 0 < hours < len(dirs) and dirs[-hours] != dirs[-hours - 1]:
        c = turn_bps / 1e4 * 1000.0 * (abs(dirs[-hours] - dirs[-hours - 1]) / 2.0)
        r["flips"] += 1
        r["cost_usd"] += c
        r["net_usd"] -= c
    n, wk = max(r["hours"], 1), max(r["hours"], 1) / 168.0
    return {"boosted": r["boosted"] / n, "wrong": r["wrong"] / n, "nogap": r["nogap"] / n, "flat": r["flat"] / n,
            "turns": r["flips"] / wk, "carry": r["carry_usd"] / wk, "cost": r["cost_usd"] / wk, "net": r["net_usd"] / wk}


def mean(rows: list[dict]) -> dict:
    return {k: sum(r[k] for r in rows) / len(rows) for k in rows[0]} if rows else {}


def line(label: str, r: dict) -> str:
    return (f"{label:<24} {r['boosted']:>7.1%} {r['wrong']:>7.1%} {r['nogap']:>7.1%} {r['flat']:>6.1%} "
            f"{r['turns']:>6.1f} {r['carry']:>+7.2f} {r['cost']:>6.2f} {r['net']:>+7.2f}")


HEAD = f"{'':<24} {'boosted':>7} {'wrong':>7} {'no gap':>7} {'flat':>6} {'turns':>6} {'carry':>7} {'cost':>6} {'net':>7}"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("cmd", nargs="?", default="run", choices=("run", "fetch"))
    ap.add_argument("--pages", type=int, default=2, help="fetch: x 750 hours of history per market")
    ap.add_argument("--markets", default="", help="comma list; default: every market with --min-volume on RH")
    ap.add_argument("--min-volume", type=float, default=100_000.0, help="24 h USD volume on Robinhood Chain")
    ap.add_argument("--weeks", type=float, default=4.0, help="test window: the last N weeks")
    ap.add_argument("--window", type=int, default=48)
    ap.add_argument("--lead", type=int, default=6)
    ap.add_argument("--turn-bps", type=float, default=7.0)
    ap.add_argument("--min-carry", type=float, default=0.0, help="--planner: dn.boost.min_carry_pct_h")
    ap.add_argument("--planner", action="store_true", help="market table: the bot's planner on top of the rule")
    ap.add_argument("--weekly", action="store_true", help="market table: boosted / wrong share week by week")
    a = ap.parse_args(argv)
    if a.cmd == "fetch":
        asyncio.run(fetch(a.pages))
        return 0
    data = load()
    hours = int(a.weeks * 168)
    syms = [s for s in a.markets.upper().split(",") if s] or \
        sorted((s for s in data["fundings"]["rh"] if volume(data, s) >= a.min_volume), key=lambda s: -volume(data, s))
    G = {}
    for s in syms:
        ts, g = gaps_of(data, s)
        if len(g) >= hours + a.window + 24:
            G[s] = (ts, g)
    if not G:
        print("no market has enough history on both exchanges")
        return 1
    first = min(ts[-hours] for ts, _ in G.values())
    last = max(ts[-1] for ts, _ in G.values())
    day = lambda t: time.strftime("%d %b %Y %H:%M", time.gmtime(t))        # noqa: E731
    print(f"{len(G)} markets, test window {day(first)} - {day(last)} UTC ({a.weeks:g} weeks), a turn costs "
          f"{a.turn_bps:g} bps; USD are per week and per $1,000 a side\n")
    rules = [("short RH, never changed", lambda g: rule_fixed(g, -1)), ("long RH, never changed", lambda g: rule_fixed(g, 1)),
             ("last sign", rule_last_sign)]
    for w, l in ((12, 2), (24, 3), (24, 6), (48, 6), (48, 9), (72, 8), (168, 12)):
        rules.append((f"majority {w} h +{l}", lambda g, w=w, l=l: rule_majority(g, w, l)))
    if (a.window, a.lead) not in ((12, 2), (24, 3), (24, 6), (48, 6), (48, 9), (72, 8), (168, 12)):
        rules.append((f"majority {a.window} h +{a.lead}", lambda g: rule_majority(g, a.window, a.lead)))
    rules.append(("hindsight (not possible)", rule_hindsight))
    print("mean over the markets\n" + HEAD)
    for name, fn in rules:
        print(line(name, mean([evaluate(g, fn(g), hours, a.turn_bps) for _, g in G.values()])))
    how = f"planner on majority {a.window} h +{a.lead}, entry bar {a.min_carry:+.4f} %/h" if a.planner \
        else f"majority {a.window} h +{a.lead}"
    print(f"\nmarket by market: {how}\n" + HEAD + f" {'max lev':>8} {'RH 24h $k':>10}")
    for s, (ts, g) in G.items():
        dirs = rule_planner(g, a.window, a.lead, a.min_carry) if a.planner else rule_majority(g, a.window, a.lead)
        print(line(s, evaluate(g, dirs, hours, a.turn_bps)) + f" {max_leverage(data, s):>7.0f}x {volume(data, s) / 1e3:>10,.0f}")
        if a.weekly:
            cells = []
            for k in range(int(len(g) // 168) - 1, -1, -1):
                lo, hi = len(g) - (k + 1) * 168, len(g) - k * 168
                if lo < a.window:
                    continue
                r = dn_gap.score(g[lo:hi], dirs[lo:hi])
                cells.append(f"{r['boosted'] / 168:.0%}/{r['wrong'] / 168:.0%}")
            print(f"{'':<24} week by week, oldest first (boosted/wrong): " + "  ".join(cells))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
