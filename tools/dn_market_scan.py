r"""Which markets to run the Lighter Hedge boost pair on. Every perp listed on BOTH Lighter exchanges, ranked on
the settled funding of both. Public data only: nothing here trades or reads an account.

    .venv\Scripts\python.exe tools\dn_gap_backtest.py fetch --pages 5       the history (the cache both tools use)
    .venv\Scripts\python.exe tools\dn_market_scan.py                        the ranking, and config lines for the top
    .venv\Scripts\python.exe tools\dn_market_scan.py --walk                 did a ranking predict the next week?
    .venv\Scripts\python.exe tools\dn_market_scan.py --books SOL,XRP,NVDA   spread, depth and trades right now (live)

Lighter's rule since 11 Dec 2026: in each hour the boosted direction is the one that closes the funding gap between
Robinhood Chain and Core when the hour ends (lbot/strategies/dn_gap.py). The pair holds one direction per market
and turns it on a clear lead (dn.boost.auto). What a market gives under that rule, per hour:

    boosted   it held the direction that closed the gap
    wrong     it held the other one
    no gap    both exchanges settled the same funding: what Lighter gives for such an hour is not published

So a market is scored two ways, and the truth lies between them:

    floor     boosted                 (an hour without a gap earns no boost)
    ceiling   boosted + no gap        (it earns the boost)
    balance   boosted - wrong         the order of the ranking: the middle of the two, hours spent flat aside

Weeks are Lighter's points weeks: Friday 00:00 UTC to the next. A week counts for a market when both exchanges
settled at least 160 of its 168 hours. The direction rule is replayed with the bot's planner on top
(tools/dn_gap_backtest.py, rule_planner), started in the direction the market's first two weeks favoured.

NOT in the ranking: points themselves, market boosts (earnings weeks, pre-IPO and new listings), the cost of
getting in and out (--books samples the spread, depth and trade flow of both books), and what a market does when
its underlying is closed. Volume and leverage are today's, also for past weeks.
"""
from __future__ import annotations

import argparse
import asyncio
import math
import statistics
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import dn_gap_backtest as bt  # noqa: E402
from lbot.strategies import dn_gap  # noqa: E402

WEEK_S = 168 * 3600
FRIDAY0 = 86400                       # 2 Jan 1970 00:00 UTC was a Friday
WARM_H = 336                          # the first two weeks of a market: they pick its starting direction
FULL_H = 160                          # hours a week needs to count
KEYS = ("boosted", "wrong", "nogap", "flat")


# ---------------------------------------------------------------------------------------------- pure

def points_week(hour_end: int) -> int:
    """The points week (Friday 00:00 UTC to Friday 00:00 UTC) of the hour that ENDS at `hour_end`: the hour ending
    on a Friday at 00:00 is the last one of the week before."""
    return (int(hour_end) - FRIDAY0 - 1) // WEEK_S


def week_start(week: int) -> int:
    return FRIDAY0 + week * WEEK_S


def start_dir(gaps: list[float]) -> int:
    """The direction a market's opening hours favoured: short the primary (-1) unless negative gaps lead."""
    return 1 if dn_gap.lead_of(dn_gap.gap_sign(g) for g in gaps) < 0 else -1


def held_dirs(gaps: list[float], window: int, lead: int, min_carry: float = 0.0, warm: int = WARM_H) -> list[int]:
    """What the pair holds in each hour: the bot's rule and planner, started the way `warm` hours favoured."""
    return bt.rule_planner(gaps, window, lead, min_carry, start=start_dir(gaps[:warm]))


def weekly(ts: list[int], gaps: list[float], dirs: list[int], warm: int = WARM_H) -> dict[int, dict]:
    """Per points week after the first `warm` hours: hours boosted / wrong / nogap / flat, USD of funding earned
    per $1,000 a side, and changes of position. Weeks with fewer than FULL_H settled hours are left out."""
    out: dict[int, dict] = {}
    for i in range(warm, len(ts)):
        c = out.setdefault(points_week(ts[i]), {"h": 0, "boosted": 0, "wrong": 0, "nogap": 0, "flat": 0,
                                                "unknown": 0, "carry": 0.0, "turns": 0})
        c["h"] += 1
        c[dn_gap.classify(dirs[i], gaps[i])] += 1
        c["carry"] += -dirs[i] * gaps[i] / 100.0 * 1000.0
        if dirs[i] != dirs[i - 1]:
            c["turns"] += 1
    return {w: c for w, c in out.items() if c["h"] >= FULL_H}


def share(c: dict, key: str) -> float:
    return c[key] / c["h"] if c["h"] else 0.0


def value(c: dict, p: float) -> float:
    """Share of a week's hours that count when a no-gap hour is worth `p` of a boosted one (0 floor, 1 ceiling)."""
    return (c["boosted"] + p * c["nogap"]) / c["h"] if c["h"] else 0.0


def total(weeks: list[dict]) -> dict:
    """Several weeks of one market as one row."""
    t = {k: sum(c[k] for c in weeks) for k in ("h", *KEYS, "unknown", "turns")}
    n = max(len(weeks), 1)
    t["carry"] = sum(c["carry"] for c in weeks) / n          # USD a week per $1,000 a side
    t["turns"] = t["turns"] / n
    return t


def spearman(xs: list[float], ys: list[float]) -> float:
    """Rank correlation, ties sharing their mean rank. nan when one side does not vary."""
    def rank(v):
        order = sorted(range(len(v)), key=lambda i: v[i])
        r, i = [0.0] * len(v), 0
        while i < len(order):
            j = i
            while j + 1 < len(order) and v[order[j + 1]] == v[order[i]]:
                j += 1
            for k in range(i, j + 1):
                r[order[k]] = (i + j) / 2.0
            i = j + 1
        return r
    if len(xs) != len(ys) or len(xs) < 2:
        return float("nan")
    rx, ry = rank(xs), rank(ys)
    mx, my = sum(rx) / len(rx), sum(ry) / len(ry)
    den = math.sqrt(sum((a - mx) ** 2 for a in rx) * sum((b - my) ** 2 for b in ry))
    return sum((a - mx) * (b - my) for a, b in zip(rx, ry)) / den if den else float("nan")


def persistence(W: dict[str, dict[int, dict]], fn, min_markets: int = 10) -> list[tuple[int, float, int]]:
    """(week, rank correlation of fn(week) with fn(next week) across markets, markets) for each pair of weeks."""
    weeks = sorted({w for d in W.values() for w in d})
    out = []
    for a, b in zip(weeks, weeks[1:]):
        if b != a + 1:
            continue
        ss = [s for s in W if a in W[s] and b in W[s]]
        if len(ss) >= min_markets:
            out.append((b, spearman([fn(W[s][a]) for s in ss], [fn(W[s][b]) for s in ss]), len(ss)))
    return out


def walk_forward(W: dict[str, dict[int, dict]], p: float, train: int, k: int, fixed: dict[str, list[str]]) -> list[dict]:
    """Week by week: the K markets whose last `train` weeks were worth most (value at `p`), then what they gave
    in the week itself, next to the mean of all markets, the best K of that week (not knowable) and each `fixed`
    list of markets held all along. Only markets with every one of those weeks complete are candidates."""
    weeks = sorted({w for d in W.values() for w in d})
    rows = []
    for w in weeks:
        prev = [w - i for i in range(train, 0, -1)]
        cand = [(sum(value(W[s][x], p) for x in prev) / train, s) for s in sorted(W)
                if w in W[s] and all(x in W[s] for x in prev)]
        if len(cand) < max(2 * k, k + 3):
            continue
        cand.sort(key=lambda c: (-c[0], c[1]))
        chosen = [s for _, s in cand[:k]]
        now = {s: value(W[s][w], p) for _, s in cand}
        row = {"week": w, "chosen": chosen, "picked": sum(now[s] for s in chosen) / k,
               "mean": sum(now.values()) / len(now), "best": sum(sorted(now.values(), reverse=True)[:k]) / k,
               "floor": sum(share(W[s][w], "boosted") for s in chosen) / k,
               "wrong": sum(share(W[s][w], "wrong") for s in chosen) / k,
               "carry": sum(W[s][w]["carry"] for s in chosen) / k, "markets": len(cand)}
        for name, syms in fixed.items():
            have = [s for s in syms if s in W and w in W[s]]
            row[name] = sum(value(W[s][w], p) for s in have) / len(have) if len(have) == len(syms) else None
        rows.append(row)
    return rows


def rank_rows(W: dict[str, dict[int, dict]], weeks: int) -> list[dict]:
    """One row per market over its last `weeks` complete points weeks (markets with fewer are left out),
    best balance first."""
    rows = []
    for s, d in W.items():
        last = sorted(d)[-weeks:]
        if len(last) < weeks:
            continue
        t = total([d[w] for w in last])
        t.update(sym=s, weeks=len(last), floor=share(t, "boosted"), ceiling=value(t, 1.0),
                 balance=share(t, "boosted") - share(t, "wrong"),
                 worst=min(share(d[w], "boosted") - share(d[w], "wrong") for w in last))
        rows.append(t)
    rows.sort(key=lambda r: (-r["balance"], r["sym"]))
    return rows


# ---------------------------------------------------------------------------------------------- data

def build(data: dict, window: int, lead: int, min_volume: float, min_carry: float = 0.0) -> tuple[dict, dict]:
    """({market: {week: counts}}, {market: direction the rule holds after the last settled hour})."""
    W, now = {}, {}
    for s in sorted(data["fundings"]["rh"]):
        if bt.volume(data, s) < min_volume:
            continue
        ts, g = bt.gaps_of(data, s)
        if len(g) < WARM_H + FULL_H:
            continue
        dirs = held_dirs(g, window, lead, min_carry)
        w = weekly(ts, g, dirs)
        if w:
            W[s] = w
            now[s] = dn_gap.replay(g, start_dir(g[:WARM_H]), window, lead)[-1]
    return W, now


def day(week: int) -> str:
    return time.strftime("%d %b", time.gmtime(week_start(week)))


# ---------------------------------------------------------------------------------------------- live books

def _levels(rows) -> list[tuple[float, float]]:
    return [(float(r.get("price")), float(r.get("remaining_base_amount") or r.get("size") or 0.0)) for r in rows or []]


def walk_book(side: list[tuple[float, float]], usd: float) -> float | None:
    """Average price of trading `usd` against this side of a book (best level first), None when it holds less."""
    left, cost, units = usd, 0.0, 0.0
    for px, sz in side:
        take = min(left, px * sz)
        cost += take
        units += take / px
        left -= take
        if left <= 1e-9:
            return cost / units
    return None


async def books(syms: list[str], samples: int, gap_s: float, sizes=(200.0, 400.0, 1000.0)) -> None:
    from lbot.envs import get_env
    from lbot.marketdata import Rest

    rests, ids, step = {}, {}, {}
    try:
        for env in bt.ENVS:
            rests[env] = Rest(get_env(env).rest)
            await rests[env].__aenter__()
            d = await rests[env].get("/api/v1/orderBookDetails")
            perps = [x for x in d.get("order_book_details", []) if x.get("market_type", "perp") == "perp"]
            ids[env] = {x["symbol"]: x["market_id"] for x in perps}
            step[env] = {x["symbol"]: 10.0 ** -int(x["size_decimals"]) for x in perps}
        syms = [s for s in syms if all(s in ids[e] for e in bt.ENVS)]
        acc = {(e, s): {"spread": [], "touch": [], **{u: [] for u in sizes}} for e in bt.ENVS for s in syms}
        basis = {s: [] for s in syms}
        for i in range(samples):
            for s in syms:
                mids = {}
                for env in bt.ENVS:
                    r = await rests[env].get("/api/v1/orderBookOrders", {"market_id": ids[env][s], "limit": 50})
                    bids = sorted(_levels(r.get("bids")), key=lambda x: -x[0])
                    asks = sorted(_levels(r.get("asks")), key=lambda x: x[0])
                    await asyncio.sleep(0.35)
                    if not bids or not asks:
                        # 12 Dec audit, tools-2 (review): an empty side cannot fill any size either; counted as an
                        # unfillable sample like the walk_book() case below, not dropped
                        for u in sizes:
                            acc[(env, s)][u].append(math.inf)
                        continue
                    mid = mids[env] = (bids[0][0] + asks[0][0]) / 2
                    a = acc[(env, s)]
                    a["spread"].append((asks[0][0] - bids[0][0]) / mid * 1e4)
                    a["touch"].append(min(bids[0][0] * bids[0][1], asks[0][0] * asks[0][1]))
                    for u in sizes:
                        up, down = walk_book(asks, u), walk_book(bids, u)
                        if up and down:
                            a[u].append(((up - mid) + (mid - down)) / 2 / mid * 1e4)
                        else:
                            # 12 Dec audit, tools-2: a sample the book could not fill (in its 50 levels) used to be
                            # dropped, so a mostly thin book printed the cost of its rare deep samples. It counts as
                            # infinitely expensive now: the median turns n/a once half the samples could not fill.
                            a[u].append(math.inf)
                if len(mids) == 2:
                    basis[s].append((mids["rh"] / mids["mainnet"] - 1) * 1e4)
            if i < samples - 1:
                await asyncio.sleep(gap_s)
        tape = {}
        for s in syms:                                   # the primary's trade flow: a resting order needs trades
            r = await rests["rh"].get("/api/v1/recentTrades", {"market_id": ids["rh"][s], "limit": 100})
            tr = r.get("trades") or []
            await asyncio.sleep(0.35)
            if len(tr) >= 2:
                t = sorted(int(x["timestamp"]) for x in tr)
                span = (t[-1] - t[0]) / (1000.0 if t[-1] > 1e11 else 1.0)
                tape[s] = (len(tr) / span * 60.0 if span > 0 else None,
                           statistics.median(float(x.get("usd_amount") or 0.0) for x in tr))
    finally:
        for r in rests.values():
            await r.close()
    med = lambda v: statistics.median(v) if v else float("nan")      # noqa: E731

    def taker(v: list[float]) -> str:
        """One taker cell, 13 wide: n/a when half the samples or more could not fill the size (or none were
        taken), a trailing * when some could not (12 Dec audit, tools-2)."""
        m = med(v)
        if not math.isfinite(m):
            return f"{'n/a':>13}"
        return f"{m:>12.2f}*" if math.inf in v else f"{m:>13.2f}"

    print(f"{time.strftime('%H:%M:%S')}  {samples} samples, {gap_s:g} s apart. bps of the mid; taker = one-way cost of "
          f"crossing the book for that size (median; * = some samples could not fill it, n/a = half or more could "
          f"not); trades = the last 100 on Robinhood Chain")
    print(f"{'':<14}{'spread':>7}{'touch $':>10}" + "".join(f"{f'taker ${u:.0f}':>13}" for u in sizes)
          + f"{'RH-Core':>9}{'size step':>11}{'trades/min':>12}{'median $':>10}")
    for s in syms:
        for env in bt.ENVS:
            a = acc[(env, s)]
            row = f"{s:<8}{('RH' if env == 'rh' else 'Core'):<6}{med(a['spread']):>7.2f}{med(a['touch']):>10,.0f}" \
                + "".join(taker(a[u]) for u in sizes)
            if env == "rh":
                tp = tape.get(s)
                row += f"{med(basis[s]):>+9.2f}{step[env][s]:>11g}" + (f"{tp[0]:>12.1f}{tp[1]:>10,.0f}" if tp and tp[0] else "")
            else:
                row += f"{'':>9}{step[env][s]:>11g}"
            print(row)


# ---------------------------------------------------------------------------------------------- cli

def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--weeks", type=int, default=4, help="ranking: the last N complete points weeks of each market")
    ap.add_argument("--min-volume", type=float, default=250_000.0, help="24 h USD volume on Robinhood Chain, today")
    ap.add_argument("--window", type=int, default=48)
    ap.add_argument("--lead", type=int, default=6)
    ap.add_argument("--top", type=int, default=2, help="markets in the config lines, and K of --walk")
    ap.add_argument("--walk", action="store_true", help="persistence and the walk-forward test")
    ap.add_argument("--fixed", default="BTC;SOL,XRP", help="--walk: lists held all along, ';' between lists")
    ap.add_argument("--books", default="", help="comma list: sample both books now (live, public)")
    ap.add_argument("--samples", type=int, default=5)
    ap.add_argument("--every", type=float, default=10.0, help="--books: seconds between samples")
    a = ap.parse_args(argv)
    if a.books:
        asyncio.run(books([s for s in a.books.upper().split(",") if s], a.samples, a.every))
        return 0
    data = bt.load()
    W, now = build(data, a.window, a.lead, a.min_volume)
    if not W:
        print("no market has enough history on both exchanges: run  tools\\dn_gap_backtest.py fetch --pages 5")
        return 1
    weeks = sorted({w for d in W.values() for w in d})
    print(f"{len(W)} markets on both exchanges with ${a.min_volume:,.0f}+ a day on Robinhood Chain; complete points weeks "
          f"{day(weeks[0])} - {day(weeks[-1])} ({len(weeks)}); history fetched "
          f"{time.strftime('%d %b %H:%M', time.gmtime(data['at']))} UTC; rule {a.window} h +{a.lead}\n")
    if a.walk:
        print("Does a market's week say anything about its next week? Rank correlation across markets, week to week:")
        for label, fn in (("floor (boosted)", lambda c: share(c, "boosted")),
                          ("hours with a gap", lambda c: 1.0 - share(c, "nogap")),
                          ("balance (boosted - wrong)", lambda c: share(c, "boosted") - share(c, "wrong")),
                          ("ceiling (boosted + no gap)", lambda c: value(c, 1.0)),
                          ("funding earned", lambda c: c["carry"])):
            ps = [c for _, c, _ in persistence(W, fn) if c == c]
            if ps:
                print(f"  {label:<28} mean {sum(ps) / len(ps):+.2f}   lowest {min(ps):+.2f}   highest {max(ps):+.2f}   "
                      f"({len(ps)} pairs of weeks)")
        fixed = {x: x.split(",") for x in a.fixed.upper().split(";") if x}
        print(f"\nWalk-forward: each week the top {a.top} of the weeks before it, against lists held all along. Share of "
              f"hours that count; USD a week per $1,000 a side.")
        head = f"  {'no-gap hour worth':<18}{'trained on':>11}{'picked':>9}{'all mkts':>10}" \
            + "".join(f"{n:>10}" for n in fixed) + f"{'best K':>9}{'floor':>8}{'wrong':>8}{'funding':>9}{'swaps/wk':>10}{'weeks':>7}"
        print(head)
        for p in (0.0, 0.5, 1.0):
            for train in (1, 2, 4):
                rows = walk_forward(W, p, train, a.top, fixed)
                if not rows:
                    continue
                m = lambda key: statistics.fmean(r[key] for r in rows if r[key] is not None) \
                    if any(r[key] is not None for r in rows) else float("nan")      # noqa: E731
                swaps = statistics.fmean(len(set(y["chosen"]) - set(x["chosen"])) for x, y in zip(rows, rows[1:])) \
                    if len(rows) > 1 else 0.0
                print(f"  {p:<18g}{f'{train} wk':>11}{m('picked'):>9.1%}{m('mean'):>10.1%}"
                      + "".join(f"{m(n):>10.1%}" for n in fixed)
                      + f"{m('best'):>9.1%}{m('floor'):>8.1%}{m('wrong'):>8.1%}{m('carry'):>+9.2f}{swaps:>10.2f}{len(rows):>7}")
        rows = walk_forward(W, 0.5, 2, a.top, fixed)
        if rows:
            print(f"\n  the picks, no-gap hour worth 0.5, trained on 2 weeks, top {a.top}:")
            for r in rows:
                print(f"    {day(r['week'])}  {', '.join(r['chosen']):<16} floor {r['floor']:>6.1%}  wrong {r['wrong']:>6.1%}  "
                      f"| all markets {r['mean']:>6.1%}  best {a.top}: {r['best']:>6.1%}")
        return 0
    rows = rank_rows(W, a.weeks)
    if not rows:
        print(f"no market has {a.weeks} complete points weeks: try --weeks 2, or fetch more history")
        return 1
    print(f"The last {a.weeks} complete points weeks of each market, best balance first (boosted - wrong)")
    print(f"{'':<10}{'floor':>7}{'wrong':>7}{'no gap':>8}{'flat':>6}{'ceiling':>9}{'balance':>9}{'worst wk':>10}{'turns/wk':>10}"
          f"{'funding':>9}{'max lev':>9}{'RH 24h $k':>11}{'holds now':>11}")
    name = {-1: "short RH", 1: "long RH", 0: "nothing"}
    for r in rows:
        s = r["sym"]
        print(f"{s:<10}{r['floor']:>7.1%}{share(r, 'wrong'):>7.1%}{share(r, 'nogap'):>8.1%}{share(r, 'flat'):>6.1%}"
              f"{r['ceiling']:>9.1%}{r['balance']:>+9.1%}{r['worst']:>+10.1%}{r['turns']:>10.1f}{r['carry']:>+9.2f}"
              f"{bt.max_leverage(data, s):>8.0f}x{bt.volume(data, s) / 1e3:>11,.0f}{name[now[s]]:>11}")
    top = [r["sym"] for r in rows if now[r["sym"]]][:a.top]
    print(f"\nFor the config (dn.boost.auto keeps the directions current from there):\n"
          f"  markets: [{', '.join(top)}]\n"
          f"  directions: {{{', '.join(f'{s}: {now[s]}' for s in top)}}}")
    print("\nfunding = USD a week per $1,000 a side in the held direction, before the cost of turns (about $0.70 each). "
          "worst wk = the lowest weekly balance. Check the books of a candidate with --books before using it.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
