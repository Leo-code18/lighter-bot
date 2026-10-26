"""Rules-based cross-venue funding-arb backtest with per-leg margin, leverage, 1-minute liquidation checks,
collateral transfers (fee + delay) and round-trip costs from public order-book depth.

    python tools/research_funding_backtest.py --venues hl,dydx --coins BTC,ETH,SOL --lev 3 --days 180
    (see research_funding_run.py for the grids used in the report)

Model (all assumptions are explicit and printed in the report):
  * Capital is split equally across the venues in --venues ($1,000 each for a pair). Each venue is one cross-margin
    account; positions are delta-neutral pairs (short the higher-funding venue, long the lower).
  * Signal uses only information up to the decision hour: trailing-24h mean spread x 168h >= k_in x round-trip cost
    (and the 3h mean agrees in sign). Exit when the trailing-12h mean spread in position direction x 168h < k_out x cost.
  * Funding is credited/debited at each venue's real settlement timestamps (8h venues pay lumps).
  * Fills: taker on both legs at the 1-minute reference close; cost = fee + measured depth slippage at the trade size
    (+ extra_bps per round trip for inter-venue price misalignment).
  * Margin: initial margin 1/lev of notional per leg; maintenance = 0.5 / maxlev(coin) (HL meta). Each minute the venue
    equity is evaluated at each leg's adverse extreme (low for longs, high for shorts) from 1-minute bars. When the
    equity cushion falls to trig_frac of its initial level the engine moves collateral from the venue with a surplus
    (fee + delay, funds in flight) or, under policy 'close', exits. Liquidation = equity < maintenance: the liquidated
    legs lose their equity + 1% fee, the surviving legs are closed at once with taker cost + 5 bps stress.
"""
from __future__ import annotations

import argparse
import itertools
import json
import math
import sys
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from research_funding_analyze import trailing_mean  # noqa: E402
from research_funding_common import DATA, HOUR_MS  # noqa: E402
from research_funding_lib import FEES, load_grid, load_slippage, slip_bps  # noqa: E402
from research_funding_prices import load_prices  # noqa: E402

MIN = 60_000
LIQ_FEE = 0.01
STRESS_BPS = 5.0


@dataclass
class Cfg:
    venues: tuple = ("hl", "lighter")
    coins: tuple = ()
    lev: float = 3.0
    equity0: float = 1000.0          # per venue
    k_in: float = 1.0
    k_out: float = 0.25
    href: int = 168                 # payback horizon (h): enter when mean spread x href >= k_in x round-trip cost
    w: int = 24                     # trailing window (h) of the entry signal; exit uses w//2, sign check uses w//8
    mode: str = 'cost'               # 'cost': threshold = k x cost / href ; 'level': threshold = T_apr (annualised mean spread)
    T_apr: float = 40.0
    exit_frac: float = 0.5
    max_pos: int = 3
    max_pos_usd: float = 1500.0
    min_pos_usd: float = 100.0
    buf: float = 0.15
    min_hold: int = 6
    cooldown: int = 12
    trig_frac: float = 0.4
    policy: str = "transfer"          # 'transfer' | 'close'
    xfer_delay_min: int = 45
    xfer_fee: float = 1.0
    extra_bps_rt: float = 2.0
    slip_mult: float = 1.0
    maker_wide: bool = False         # post a maker order on the WIDER-spread venue (fee = maker fee, no slippage), taker on the other
    maker_spread_min: float = 6.0    # bps: only treat a venue as 'wide' above this measured spread
    i_start: int = 24
    i_end: int | None = None
    name: str = ""
    fee_override: dict = field(default_factory=dict)  # venue -> (taker_bps, maker_bps)


@dataclass
class Pos:
    a: str
    b: str
    c: str
    d: int          # +1: short a / long b
    N: float
    P0: float
    lev: float
    e: int
    cost_in: float
    funding: float = 0.0
    price_pnl: float = 0.0

    def dirs(self, v: str) -> int:
        return -self.d if v == self.a else self.d


def mmr_for(c: str, maxlev: dict) -> float:
    ml = maxlev.get(c)
    return min(0.25, 0.5 / ml) if ml else 0.04


def fee_of(cfg: Cfg, v: str, maker: bool = False) -> float:
    return cfg.fee_override.get(v, FEES[v])[1 if maker else 0]


def run(cfg: Cfg, H, acc, pay, slip, maxlev, verbose: bool = False):
    V = list(cfg.venues)
    prices = {}
    coins = []
    for c in cfg.coins:
        pz = load_prices(c)
        if pz is None:
            continue
        if all((v, c) in acc for v in V[:1]):
            prices[c] = pz
            coins.append(c)
    def spread_of(v, c):
        d = slip.get((v, c)) if slip else None
        return (d or {}).get("spread") or 0.0

    def maker_leg(a, b, c):
        if not cfg.maker_wide:
            return None
        sa, sb = spread_of(a, c), spread_of(b, c)
        w_, sp = (a, sa) if sa >= sb else (b, sb)
        return w_ if sp >= cfg.maker_spread_min else None

    pairs = [(a, b) for a, b in itertools.combinations(sorted(V), 2)]
    N_ref = min(cfg.max_pos_usd, 1500.0)
    sig = {}
    for a, b in pairs:
        for c in coins:
            if (a, c) in acc and (b, c) in acc:
                s = acc[(a, c)] - acc[(b, c)]
                sa, sb = slip_bps(slip, a, c, N_ref), slip_bps(slip, b, c, N_ref)
                if sa is None or sb is None:
                    if slip:  # a measured book exists but is too thin at this size, or is missing: skip the coin
                        continue
                    sa = sb = 2.0
                mk = maker_leg(a, b, c)
                fa, fb = fee_of(cfg, a, mk == a), fee_of(cfg, b, mk == b)
                if mk == a:
                    sa = 0.0
                elif mk == b:
                    sb = 0.0
                cost_bps = 2 * (fa + fb + cfg.slip_mult * (sa + sb)) + cfg.extra_bps_rt
                cost = cost_bps / 1e4
                w, wo, ws = cfg.w, max(12, cfg.w // 2), max(3, cfg.w // 8)
                sig[(a, b, c)] = dict(m24=trailing_mean(s, w, int(0.75 * w)), m12=trailing_mean(s, wo, int(0.75 * wo)),
                                      m3=trailing_mean(s, ws, max(2, int(0.66 * ws))), cost=cost)
    n = len(H)
    i_end = cfg.i_end if cfg.i_end is not None else n - 2
    cash = {v: cfg.equity0 for v in V}
    inflight: list[list] = []  # [arrive_minute_abs, venue, amount]
    pos: list[Pos] = []
    trades: list[dict] = []
    eq_curve = np.full(n, np.nan)
    stats = dict(n_liq=0, n_trig=0, n_xfer=0, xfer_fees=0.0, n_defensive=0, n_recenter=0, near_liq_min_cushion=1.0)
    last_exit = {}
    blocked_until_i = -1

    def idx(c, t_ms):
        return (t_ms - prices[c][0]) // MIN

    def price_at(c, i):  # price at time H[i]: close of the bar that ended at H[i]
        k = idx(c, int(H[i])) - 1
        cl = prices[c][1]
        return float(cl[max(0, min(k, len(cl) - 1))])

    def slip_for(v, c, N):
        s = slip_bps(slip, v, c, N)
        return 2.0 if (s is None and not slip) else s

    def leg_cost(v, c, N, extra=0.0, other=None):
        mk = maker_leg(v, other, c) if other is not None and extra == 0.0 else None
        if mk == v:
            return N * (fee_of(cfg, v, True) + cfg.extra_bps_rt / 4.0) / 1e4
        s = slip_for(v, c, N)
        s = 2.0 if s is None else s
        return N * (fee_of(cfg, v) + cfg.slip_mult * s + cfg.extra_bps_rt / 4.0 + extra) / 1e4

    def im_used(v):
        return sum(p.N / p.lev for p in pos if v in (p.a, p.b))

    def eq_now(v, i):
        e = cash[v]
        for p in pos:
            if v in (p.a, p.b):
                e += p.dirs(v) * p.N * (price_at(p.c, i) / p.P0 - 1.0)
        return e

    def close_pos(p: Pos, i_price: float, reason: str, t_idx: int, liq_v: str | None = None, worst: float | None = None):
        """Realise p at price i_price (reference); if liq_v, that venue's leg is liquidated at `worst` + fee."""
        Nc = p.N * i_price / p.P0
        total_cost = p.cost_in
        pnl_legs = 0.0
        for v in (p.a, p.b):
            dv = p.dirs(v)
            if liq_v == v:
                px = worst if worst is not None else i_price
                leg = dv * p.N * (px / p.P0 - 1.0)
                cash[v] += leg - LIQ_FEE * Nc
                total_cost += LIQ_FEE * Nc
            else:
                leg = dv * p.N * (i_price / p.P0 - 1.0)
                c_exit = leg_cost(v, p.c, Nc, STRESS_BPS if liq_v else 0.0, p.b if v == p.a else p.a)
                cash[v] += leg - c_exit
                total_cost += c_exit
            pnl_legs += leg
        p.price_pnl = pnl_legs
        trades.append(dict(c=p.c, a=p.a, b=p.b, d=p.d, N=round(p.N, 1), e=p.e, x=t_idx, hours=t_idx - p.e,
                           funding=p.funding, price_pnl=pnl_legs, cost=total_cost,
                           net=p.funding + pnl_legs - total_cost, reason=reason))
        pos.remove(p)
        last_exit[(p.c)] = t_idx

    for i in range(cfg.i_start, i_end):
        t = int(H[i])
        # --- in-flight arrivals up to now handled in minute scan; here handle any that arrive on the hour boundary
        # 1) funding settlement at hour i for positions opened before i
        for p in pos:
            if p.e < i:
                Nc = p.N * price_at(p.c, i) / p.P0
                for v in (p.a, p.b):
                    q = pay[(v, p.c)][i]
                    if q == q:
                        amt = -p.dirs(v) * q * Nc
                        cash[v] += amt
                        p.funding += amt
        # 2) exits
        for p in list(pos):
            if i - p.e < cfg.min_hold:
                continue
            sg = sig[(p.a, p.b, p.c)]
            thr_out = (cfg.exit_frac * cfg.T_apr / 100 / 8760) if cfg.mode == "level" else cfg.k_out * sg["cost"] / cfg.href
            m12 = sg["m12"][i]
            if not (p.d * m12 >= thr_out):
                close_pos(p, price_at(p.c, i), "decayed", i)
        # 3) entries
        if i >= blocked_until_i and len(pos) < cfg.max_pos:
            cands = []
            held = {p.c for p in pos}
            for (a, b, c), sg in sig.items():
                if c in held or i - last_exit.get(c, -99) < cfg.cooldown:
                    continue
                m24 = sg["m24"][i]
                if not m24 == m24:
                    continue
                thr = (cfg.T_apr / 100 / 8760) if cfg.mode == "level" else cfg.k_in * sg["cost"] / cfg.href
                thr_x = (cfg.exit_frac * cfg.T_apr / 100 / 8760) if cfg.mode == "level" else cfg.k_out * sg["cost"] / cfg.href
                m_x = sg["m12"][i]
                # hysteresis: the exit-window mean must already clear the exit threshold, otherwise we would exit at once
                if abs(m24) >= thr and np.sign(sg["m3"][i]) == np.sign(m24) and m_x == m_x and np.sign(m_x) == np.sign(m24) and abs(m_x) >= thr_x:
                    cands.append((abs(m24) / thr, a, b, c, 1 if m24 > 0 else -1))
            cands.sort(reverse=True)
            for _score, a, b, c, d in cands:
                if len(pos) >= cfg.max_pos:
                    break
                lev = min(cfg.lev, 0.8 * (maxlev.get(c) or 5.0))
                if lev < 1.0:
                    continue
                cap = []
                for v in (a, b):
                    free = eq_now(v, i) - im_used(v)
                    cap.append(max(0.0, free) * lev * (1 - cfg.buf))
                N = min(cfg.max_pos_usd, cap[0], cap[1])
                if N < cfg.min_pos_usd:
                    continue
                if slip and (slip_bps(slip, a, c, N) is None or slip_bps(slip, b, c, N) is None):
                    continue  # book too thin at this size
                P0 = price_at(c, i)
                if not P0 == P0 or P0 <= 0:
                    continue
                ca, cb = leg_cost(a, c, N, 0.0, b), leg_cost(b, c, N, 0.0, a)
                cost_in = ca + cb
                cash[a] -= ca
                cash[b] -= cb
                pos.append(Pos(a, b, c, d, N, P0, lev, i, cost_in))
        # 4) minute scan of hour i -> i+1 (margin triggers, liquidations, in-flight arrivals)
        base_min = int(t // MIN)
        k = 0
        guard = 0
        while k < 60 and guard < 300:
            guard += 1
            for f in list(inflight):  # deliver transfers that have arrived by this minute
                if f[0] <= base_min + k:
                    cash[f[1]] += f[2]
                    inflight.remove(f)
            nxt_arr = min((f[0] - base_min for f in inflight if f[0] - base_min < 60), default=None)
            if not pos:
                if nxt_arr is None:
                    break
                k = max(nxt_arr, k + 1)
                continue
            vset = sorted({v for p in pos for v in (p.a, p.b)})
            ks = np.arange(k, 60)
            eq_w = {v: np.full(len(ks), cash[v]) for v in vset}
            eq_c = {v: np.full(len(ks), cash[v]) for v in vset}
            maint = {v: np.zeros(len(ks)) for v in vset}
            imv = {v: 0.0 for v in vset}
            for p in pos:
                z = prices[p.c]
                base = np.clip(idx(p.c, t) + ks, 0, len(z[1]) - 1)
                pc, ph, pl = z[1][base].astype(float), z[2][base].astype(float), z[3][base].astype(float)
                mm = mmr_for(p.c, maxlev)
                for v in (p.a, p.b):
                    dv = p.dirs(v)
                    adv = pl if dv > 0 else ph
                    eq_w[v] += dv * p.N * (adv / p.P0 - 1.0)
                    eq_c[v] += dv * p.N * (pc / p.P0 - 1.0)
                    maint[v] += p.N * pc / p.P0 * mm
                    imv[v] += p.N / p.lev
            ev = None  # (offset, priority, kind, venue); priority 0 = liquidation beats a trigger on the same minute
            for v in vset:
                cush = (eq_w[v] - maint[v]) / np.maximum(imv[v] - maint[v], 1e-9)
                stats["near_liq_min_cushion"] = min(stats["near_liq_min_cushion"], float(cush.min()))
                liq = np.flatnonzero(eq_w[v] < maint[v])
                trg = np.flatnonzero(eq_w[v] < maint[v] + cfg.trig_frac * np.maximum(imv[v] - maint[v], 0.0))
                for kind, pr_, arr_ in (("liq", 0, liq), ("trig", 1, trg)):
                    if len(arr_):
                        cand = (int(arr_[0]), pr_, kind, v)
                        if ev is None or cand[:2] < ev[:2]:
                            ev = cand
            if nxt_arr is not None and nxt_arr > k and (ev is None or nxt_arr - k < ev[0]):
                k = nxt_arr  # an arrival comes before the next event: advance to it and recompute
                continue
            if ev is None:
                break
            off, _pr, kind, v = ev
            kk = k + off

            def px_c(c, kk=kk):
                z = prices[c]
                return float(z[1][min(max(idx(c, t) + kk, 0), len(z[1]) - 1)])

            if kind == "liq":
                stats["n_liq"] += 1
                for p in [p for p in pos if v in (p.a, p.b)]:
                    z = prices[p.c]
                    j = min(max(idx(p.c, t) + kk, 0), len(z[1]) - 1)
                    worst = float(z[3][j] if p.dirs(v) > 0 else z[2][j])
                    close_pos(p, px_c(p.c), "LIQUIDATED", i, liq_v=v, worst=worst)
                k = kk + 1
                continue
            stats["n_trig"] += 1
            if cfg.policy == "close":
                for p in [p for p in pos if v in (p.a, p.b)]:
                    close_pos(p, px_c(p.c), "defensive", i)
                    stats["n_defensive"] += 1
                k = kk + 1
                continue
            if any(f[1] == v for f in inflight):  # a transfer to v is already on its way
                k = kk + 1
                continue
            need = max(0.0, imv[v] - float(eq_c[v][off]))
            best_w, best_s = None, 0.0
            for w in V:
                if w == v:
                    continue
                if w in vset:
                    sur = float(eq_c[w][off]) - imv[w] * 1.25
                else:
                    sur = cash[w]
                if sur > best_s:
                    best_w, best_s = w, sur
            amt = min(need * 1.15, best_s)
            if best_w is None or amt < 0.5 * need or amt <= cfg.xfer_fee * 2:
                for p in [p for p in pos if v in (p.a, p.b)]:
                    close_pos(p, px_c(p.c), "defensive-nodonor", i)
                    stats["n_defensive"] += 1
                k = kk + 1
                continue
            cash[best_w] -= amt
            inflight.append([base_min + kk + cfg.xfer_delay_min, v, amt - cfg.xfer_fee])
            stats["n_xfer"] += 1
            stats["xfer_fees"] += cfg.xfer_fee
            k = kk + 1
        # deliver arrivals due by the end of the hour
        for f in list(inflight):
            if f[0] <= int(t // MIN) + 60:
                cash[f[1]] += f[2]
                inflight.remove(f)
        # 5) re-centre cash when flat and unbalanced
        if not pos and not inflight:
            tot = sum(cash.values())
            tgt = tot / len(V)
            if max(abs(cash[v] - tgt) for v in V) > 0.10 * tot / len(V) + 1e-9:
                moved = sum(max(0.0, cash[v] - tgt) for v in V)
                cash = {v: tgt for v in V}
                cash[V[0]] -= cfg.xfer_fee
                stats["n_recenter"] += 1
                stats["xfer_fees"] += cfg.xfer_fee
                blocked_until_i = i + max(1, math.ceil(cfg.xfer_delay_min / 60))
        eq_curve[i + 1] = sum(cash.values()) + sum(f[2] for f in inflight) + sum(
            p.dirs(v) * p.N * (price_at(p.c, i + 1) / p.P0 - 1.0) for p in pos for v in (p.a, p.b))
    # close remaining at the end
    for p in list(pos):
        close_pos(p, price_at(p.c, i_end), "end", i_end)
    for f in inflight:
        cash[f[1]] += f[2]
    final = sum(cash.values())
    return summarize(cfg, H, trades, eq_curve, final, stats)


def summarize(cfg: Cfg, H, trades, eq_curve, final, stats):
    cap = cfg.equity0 * len(cfg.venues)
    i0, i1 = cfg.i_start, (cfg.i_end if cfg.i_end is not None else len(H) - 2)
    days = (i1 - i0) / 24.0
    ec = eq_curve.copy()
    ec[i0] = cap
    ok = np.isfinite(ec)
    # fill gaps forward
    last = cap
    for j in range(len(ec)):
        if np.isfinite(ec[j]):
            last = ec[j]
        elif j >= i0:
            ec[j] = last
    seg = ec[i0:i1 + 1]
    peak = np.maximum.accumulate(seg)
    mdd = float(np.max(peak - seg))
    wk = [seg[j + 168] - seg[j] for j in range(0, len(seg) - 168, 24)] if len(seg) > 168 else [0.0]
    pnl = final - cap
    nets = sorted((t["net"] for t in trades), reverse=True)
    gross_f = sum(t["funding"] for t in trades)
    costs = sum(t["cost"] for t in trades)
    top3 = sum(nets[:3]) if nets else 0.0
    out = dict(name=cfg.name, venues="+".join(cfg.venues), lev=cfg.lev, mode=cfg.mode, w=cfg.w, T_apr=cfg.T_apr, href=cfg.href, k_in=cfg.k_in, policy=cfg.policy,
               days=round(days, 1), pnl=round(pnl, 2), ret_pct=round(100 * pnl / cap, 2),
               ret_pct_per_month=round(100 * pnl / cap / (days / 30.4), 2),
               mdd=round(mdd, 2), mdd_pct=round(100 * mdd / cap, 2), worst_week=round(min(wk), 2),
               trades=len(trades), win=round(sum(1 for t in trades if t["net"] > 0) / max(1, len(trades)), 2),
               avg_hold_h=round(float(np.mean([t["hours"] for t in trades])), 1) if trades else 0,
               funding=round(gross_f, 2), costs=round(costs, 2), price_pnl=round(sum(t["price_pnl"] for t in trades), 2),
               xfer_fees=round(stats["xfer_fees"], 2), n_xfer=stats["n_xfer"], n_liq=stats["n_liq"],
               n_trig=stats["n_trig"], n_defensive=stats["n_defensive"],
               min_cushion=round(stats["near_liq_min_cushion"], 3),
               check=round(pnl - (sum(t['net'] for t in trades) - stats['xfer_fees']), 4),
               top3_net=round(top3, 2), pnl_ex_top3=round(pnl - top3, 2), top1_share=round(nets[0] / pnl, 2) if nets and pnl > 1e-9 else None)
    return out, trades, ec


def load_maxlev() -> dict:
    p = DATA / "funding" / "maxlev.json"
    if p.exists():
        return json.load(open(p))
    return {}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--venues", default="hl,lighter")
    ap.add_argument("--coins", default="BTC,ETH,SOL")
    ap.add_argument("--lev", type=float, default=3.0)
    ap.add_argument("--days", type=int, default=180)
    ap.add_argument("--k-in", type=float, default=1.0)
    ap.add_argument("--policy", default="transfer")
    ap.add_argument("--max-pos", type=int, default=3)
    ap.add_argument("--max-pos-usd", type=float, default=1500.0)
    ap.add_argument("--delay", type=int, default=45)
    ap.add_argument("--trades", action="store_true")
    a = ap.parse_args()
    V = tuple(a.venues.split(","))
    coins = tuple(a.coins.split(","))
    H, acc, pay, _iv = load_grid(list(V), a.days, coins=set(coins))
    slip = load_slippage()
    cfg = Cfg(venues=V, coins=coins, lev=a.lev, k_in=a.k_in, policy=a.policy, max_pos=a.max_pos,
              max_pos_usd=a.max_pos_usd, xfer_delay_min=a.delay)
    out, trades, _ = run(cfg, H, acc, pay, slip, load_maxlev())
    print(json.dumps(out, indent=1))
    if a.trades:
        for t in trades:
            print({k: (round(v, 3) if isinstance(v, float) else v) for k, v in t.items()})


if __name__ == "__main__":
    main()
