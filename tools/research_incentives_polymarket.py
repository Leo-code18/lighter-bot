r"""Polymarket maker economics from PUBLIC data: maker rebate vs adverse selection, and liquidity-reward share.

Research only. Reads public, unauthenticated endpoints (gamma-api, data-api, clob book / prices-history / rewards).
No account, no key, no order. Not a statement about anyone's eligibility to use Polymarket.

    C:\Users\JensonRadjawali\AppData\Local\Programs\Python\Python312\python.exe tools\research_incentives_polymarket.py [--n 40]

Per sampled market (top 24h volume among fee-enabled markets with a rewards config):
  rebate/share   rebateRate x feeRate x (p(1-p))^exponent   (docs.polymarket.com/programs/maker-rebates; per-market
                 parameters come from gamma `feeSchedule`)
  markout        what the MAKER side of each recent taker trade was worth 1 / 5 / 30 / 120 minutes later, in cents per
                 share, measured on the YES price series (taker BUY No is treated as taker SELL Yes). Negative = the maker
                 was run over (adverse selection). Gross: no fee, no rebate, no reward.
  reward share   Q-score share of a hypothetical $1,000 bid on YES + $1,000 bid on NO, each 1c from the midpoint,
                 against the current book (docs.polymarket.com/programs/liquidity-rewards methodology). The competing
                 total is approximated from the aggregate book, so it is an order-of-magnitude figure.
Writes research/results/incentives-polymarket.json and prints markdown.
"""
from __future__ import annotations

import argparse
import json
import statistics
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "research" / "results" / "incentives-polymarket.json"
UA = {"User-Agent": "lbot-incentives-research/1"}
HORIZONS = (60, 300, 1800, 7200)  # seconds


def get(url: str, tries: int = 3):
    for i in range(tries):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=40) as r:
                return json.load(r)
        except urllib.error.HTTPError as e:
            if e.code in (429, 503) and i < tries - 1:
                time.sleep(4 * (i + 1))
                continue
            raise
        except (urllib.error.URLError, TimeoutError):
            if i == tries - 1:
                raise
            time.sleep(2)


def parse(x):
    if isinstance(x, str):
        try:
            return json.loads(x)
        except ValueError:
            return x
    return x


def markets(n: int):
    out, offset = [], 0
    while len(out) < n * 3 and offset < 600:
        page = get("https://gamma-api.polymarket.com/markets?active=true&closed=false&order=volume24hr&ascending=false"
                   f"&limit=100&offset={offset}")
        if not page:
            break
        for m in page:
            fs = parse(m.get("feeSchedule")) or {}
            if m.get("acceptingOrders") and float(m.get("rewardsMinSize") or 0) > 0 and fs.get("rate", 0) > 0 and fs.get("rebateRate", 0) > 0:
                out.append(m)
        offset += 100
        time.sleep(0.2)
    return out[:n]


def yes_series(token: str, now: int):
    h = get(f"https://clob.polymarket.com/prices-history?market={token}&startTs={now - 86400}&endTs={now}&fidelity=1")
    return [(x["t"], x["p"]) for x in h.get("history", [])]


def price_at(series, ts):
    lo, hi = 0, len(series)
    while lo < hi:
        mid = (lo + hi) // 2
        if series[mid][0] < ts:
            lo = mid + 1
        else:
            hi = mid
    return series[lo][1] if lo < len(series) else None


def q_total(book_yes, book_no, mid, v_cents):
    """Aggregate competing Q from the YES book alone. A NO bid at x appears in the YES book as a YES ask at 1-x (the
    two books mirror each other), so Q_one = bids of the YES book and Q_two = asks of the YES book; adding the NO book
    would count every order twice."""
    v = v_cents / 100.0

    def score(dist):
        return ((v - dist) / v) ** 2 if 0 <= dist < v else 0.0
    q1 = q2 = 0.0
    for lvl in book_yes.get("bids", []):
        q1 += score(mid - float(lvl["price"])) * float(lvl["size"])
    for lvl in book_yes.get("asks", []):
        q2 += score(float(lvl["price"]) - mid) * float(lvl["size"])
    return q1, q2


def qmin(q1, q2, mid, c=3.0):
    if 0.10 <= mid <= 0.90:
        return max(min(q1, q2), max(q1, q2) / c)
    return min(q1, q2)


def one_market(m, now):
    cid = m["conditionId"]
    toks = parse(m["clobTokenIds"])
    fs = parse(m["feeSchedule"])
    rate, exp, reb = float(fs["rate"]), float(fs.get("exponent", 1)), float(fs["rebateRate"])
    ys = yes_series(toks[0], now)
    trades = get(f"https://data-api.polymarket.com/trades?market={cid}&limit=500&takerOnly=true")
    res = {"question": m["question"][:70].encode("ascii", "replace").decode(), "fee_type": m.get("feeType"), "rate": rate, "rebateRate": reb, "vol24": float(m.get("volume24hr") or 0),
           "spread": float(m.get("spread") or 0), "mid": (float(m.get("bestBid") or 0) + float(m.get("bestAsk") or 0)) / 2}
    mo = {h: [0.0, 0.0] for h in HORIZONS}  # [sum maker pnl $, sum shares]
    reb_sum = shares = notional = 0.0
    for t in trades:
        ts, p, sz, side = t["timestamp"], float(t["price"]), float(t["size"]), t["side"]
        if t.get("outcomeIndex") not in (0, 1):
            continue  # combo / odd rows
        is_yes = t["outcomeIndex"] == 0  # outcome 0 = the token we call "YES" (first of clobTokenIds)
        p_yes = p if is_yes else 1 - p
        taker_long_yes = (side == "BUY") == is_yes
        sign = 1 if taker_long_yes else -1
        fee_eq = rate * (p * (1 - p)) ** exp
        reb_sum += sz * fee_eq * reb
        shares += sz
        notional += sz * p
        for h in HORIZONS:
            if ts + h > now:
                continue
            later = price_at(ys, ts + h)
            if later is None:
                continue
            maker_pnl = -sign * (later - p_yes) * sz
            mo[h][0] += maker_pnl
            mo[h][1] += sz
    res["trades"], res["shares"], res["notional"] = len(trades), shares, notional
    res["rebate_per_share_c"] = 100 * reb_sum / shares if shares else None
    res["rebate_pct_notional"] = 100 * reb_sum / notional if notional else None
    for h in HORIZONS:
        res[f"markout_{h}s_c"] = 100 * mo[h][0] / mo[h][1] if mo[h][1] else None
        res[f"markout_{h}s_shares"] = mo[h][1]
    rew = m.get("clobRewards") or []
    rew = parse(rew) if isinstance(rew, str) else rew
    rpd = sum(float(r.get("rewardsDailyRate") or 0) for r in rew) if isinstance(rew, list) else 0.0
    res["reward_per_day"] = rpd
    v_c = float(m.get("rewardsMaxSpread") or 0)
    res["reward_max_spread_c"], res["reward_min_size"] = v_c, float(m.get("rewardsMinSize") or 0)
    if rpd > 0 and v_c > 0 and 0.03 < res["mid"] < 0.97:
        by, bn = get(f"https://clob.polymarket.com/book?token_id={toks[0]}"), {}
        mid = res["mid"]
        q1, q2 = q_total(by, bn, mid, v_c)
        comp = qmin(q1, q2, mid)
        s = 0.01
        S = ((v_c / 100 - s) / (v_c / 100)) ** 2
        n_y, n_n = 1000 / max(mid - s, 0.01), 1000 / max((1 - mid) - s, 0.01)
        me = qmin(S * n_y, S * n_n, mid)
        share = me / (me + comp) if me + comp else 0
        res.update(book_q_comp=comp, my_q=me, reward_share=share, est_reward_day_2k=share * rpd)
    return res


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=40)
    a = ap.parse_args()
    now = int(time.time())
    ms = markets(a.n)
    rows = []
    for m in ms:
        try:
            rows.append(one_market(m, now))
        except Exception as e:  # noqa: BLE001 - one market failing must not stop the sample
            print("skip", m.get("question", "")[:40].encode("ascii", "replace").decode(), e, file=sys.stderr)
        time.sleep(0.25)
    OUT.write_text(json.dumps({"t": now, "rows": rows}, indent=1), encoding="utf-8")

    def wavg(key, wkey):
        num = sum((r[key] or 0) * r[wkey] for r in rows if r.get(key) is not None)
        den = sum(r[wkey] for r in rows if r.get(key) is not None)
        return num / den if den else float("nan")
    print(f"markets sampled: {len(rows)}; trades: {sum(r['trades'] for r in rows)}")
    print("\n| Market | 24h vol $ | fee rate / rebate | rebate c/share | markout 1m / 5m / 30m / 2h (maker, c/share) | reward $/day | est. share of $2k | est. $/day |")
    print("|---|---|---|---|---|---|---|---|")
    for r in rows:
        mk = " / ".join("n/a" if r.get(f"markout_{h}s_c") is None else f"{r[f'markout_{h}s_c']:+.2f}" for h in HORIZONS)
        print(f"| {r['question']} | {r['vol24']:,.0f} | {r['rate']:.3f} / {r['rebateRate']:.0%} | "
              f"{(r['rebate_per_share_c'] or 0):.2f} | {mk} | {r['reward_per_day']:,.0f} | "
              f"{r.get('reward_share', 0):.1%} | {r.get('est_reward_day_2k', 0):,.1f} |")
    print("\nshare-weighted aggregate (all sampled trades):")
    print(f"  rebate: {wavg('rebate_per_share_c', 'shares'):.2f} c/share")
    for h in HORIZONS:
        print(f"  maker markout {h // 60:>3} min: {wavg(f'markout_{h}s_c', f'markout_{h}s_shares'):+.2f} c/share")
    est = [r["est_reward_day_2k"] for r in rows if r.get("est_reward_day_2k") is not None]
    if est:
        print(f"  est. liquidity-reward $/day for $2k two-sided: median {statistics.median(est):.2f}, mean {statistics.mean(est):.2f}, "
              f"max {max(est):.2f} over {len(est)} markets (gross, before adverse selection, one market at a time)")
    print("wrote", OUT)
    return 0


if __name__ == "__main__":
    sys.exit(main())
