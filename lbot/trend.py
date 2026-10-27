"""Slow trend following, long-flat, volatility-targeted: a pure-Python port of the research rules
(tools/research_systematic_trend.py + tools/research_systematic_lib.py; research/setup-systematic.md, strategy 1).

Nothing here is re-tuned. The menu, sizing, band, volatility estimator and timing are the research's, line for
line; tools/trend_backtest.py --parity checks this port against the pandas original on the same data.

What the paper runner trades (the research's recommendation #1): the equal-weight average of the LONG-FLAT variants
of the menu, BTC/ETH/SOL, k = 1 (1x nominal), 0 fee (Lighter Standard).
  1d menu:  MA 10/50, 20/100, 50/200; Donchian 20, 55, 100; trailing-return sign 30, 90, 180     (9 variants)
  4h menu:  MA 6/30, 30/150; Donchian 60, 180; trailing-return sign 60, 360                       (6 variants)
  weight per asset  w = max(signal, 0) * k * min(1.5, 40% / EWMA vol) / N_active
  EWMA vol: std of log returns, span 40 (1d) / 240 (4h), min periods max(10, span // 3), annualised by 365 / 2190 bars
The research's "menu average" averages the RETURNS of one simulation per variant; the port keeps one sub-book per
variant (capital / N each) so every sub-book trades exactly as the research simulator would.

Conventions (as in the research): bars are UTC, labelled by their open. A signal uses data up to the CLOSE of bar t-1;
the position it asks for is traded at the OPEN of bar t. A sub-book trades an asset only when the trade is larger than
5% of its equity, or flips the sign, or closes the position. Funding: a long pays notional * rate when rate > 0.
"""
from __future__ import annotations

import math

NAN = float("nan")
SIGMA0 = 0.40
SCALE_CAP = 1.5
BAND = 0.05
MM = 0.03
ASSETS = ("BTC", "ETH", "SOL")
# research_systematic_lib.TIER1: half-spread + impact for $0.5k-3k market orders (bps/side). The paper fills replace it.
RESEARCH_SLIP_BPS = {"BTC": 1.0, "ETH": 1.0, "SOL": 1.5}

MENUS = {
    "1d": {"bar_s": 86_400, "bars_per_year": 365, "span": 40,
           "grid": [("ma", (10, 50)), ("ma", (20, 100)), ("ma", (50, 200)), ("dc", 20), ("dc", 55), ("dc", 100),
                    ("mom", 30), ("mom", 90), ("mom", 180)]},
    "4h": {"bar_s": 14_400, "bars_per_year": 2190, "span": 240,
           "grid": [("ma", (6, 30)), ("ma", (30, 150)), ("dc", 60), ("dc", 180), ("mom", 60), ("mom", 360)]},
}


def variant_name(kind: str, p) -> str:
    """The research's label, long-flat suffix: 'ma(20, 100)|LF', 'dc(55)|LF', 'mom(90)|LF'."""
    return f"{kind}({', '.join(map(str, p)) if isinstance(p, tuple) else p})|LF"


def isnan(x: float) -> bool:
    return x != x


# ---- rolling windows (pandas rolling(n) with min_periods = n: any NaN in the window gives NaN) -----------------------------
def _rolling(x: list[float], n: int, fn) -> list[float]:
    out = [NAN] * len(x)
    nans = [0]  # running count of NaNs, so "any NaN in the window" is one subtraction
    for v in x:
        nans.append(nans[-1] + (v != v))
    for i in range(n - 1, len(x)):
        if nans[i + 1] == nans[i + 1 - n]:
            out[i] = fn(x[i - n + 1:i + 1])
    return out


def rolling_mean(x: list[float], n: int) -> list[float]:
    return _rolling(x, n, lambda w: math.fsum(w) / n)


def rolling_max(x: list[float], n: int) -> list[float]:
    return _rolling(x, n, max)


def rolling_min(x: list[float], n: int) -> list[float]:
    return _rolling(x, n, min)


def shift(x: list[float], k: int) -> list[float]:
    return [NAN] * k + x[:len(x) - k] if k > 0 else list(x)


def sign(v: float) -> float:
    if isnan(v):
        return NAN
    return 1.0 if v > 0 else (-1.0 if v < 0 else 0.0)


# ---- EWMA volatility: pandas Series.ewm(span, min_periods).std() (adjust=True, bias=False, ignore_na=False) --------------
def ewm_std(x: list[float], span: int, min_periods: int) -> list[float]:
    """Line-for-line port of pandas' ewmcov (x with itself) followed by a square root."""
    n = len(x)
    out = [NAN] * n
    if n == 0:
        return out
    alpha = 2.0 / (span + 1.0)
    old_wt_factor = 1.0 - alpha
    new_wt = 1.0
    minp = max(min_periods, 1)
    mean = x[0]
    nobs = 0 if isnan(mean) else 1
    if nobs == 0:
        mean = NAN
    cov = 0.0
    sum_wt = sum_wt2 = old_wt = 1.0
    out[0] = NAN  # bias=False: one observation has no variance
    for i in range(1, n):
        cur = x[i]
        obs = not isnan(cur)
        nobs += obs
        if not isnan(mean):
            sum_wt *= old_wt_factor
            sum_wt2 *= old_wt_factor * old_wt_factor
            old_wt *= old_wt_factor
            if obs:
                old_mean = mean
                if mean != cur:
                    mean = (old_wt * old_mean + new_wt * cur) / (old_wt + new_wt)
                cov = (old_wt * (cov + (old_mean - mean) * (old_mean - mean))
                       + new_wt * (cur - mean) * (cur - mean)) / (old_wt + new_wt)
                sum_wt += new_wt
                sum_wt2 += new_wt * new_wt
                old_wt += new_wt
        elif obs:
            mean = cur
        if nobs >= minp:
            num = sum_wt * sum_wt
            den = num - sum_wt2
            out[i] = math.sqrt(max(num / den * cov, 0.0)) if den > 0 else NAN
    return out


def ewma_vol(close: list[float], span: int, bars_per_year: int) -> list[float]:
    lr = [NAN] + [math.log(close[i]) - math.log(close[i - 1]) if not (isnan(close[i]) or isnan(close[i - 1])) else NAN
                  for i in range(1, len(close))]
    ann = math.sqrt(bars_per_year)
    return [v * ann if not isnan(v) else NAN for v in ewm_std(lr, span, max(10, span // 3))]


# ---- signals ---------------------------------------------------------------------------------------------------------------
def raw_signal(kind: str, p, high: list[float], low: list[float], close: list[float]) -> list[float]:
    """+1 / 0 / -1 per bar (NaN while warming up), from data up to and including that bar's close."""
    n = len(close)
    if kind == "ma":
        a, b = p
        ma_a, ma_b = rolling_mean(close, a), rolling_mean(close, b)
        return [NAN if isnan(ma_b[i]) else sign(ma_a[i] - ma_b[i]) for i in range(n)]
    if kind == "mom":
        prev = shift(close, p)
        return [sign(close[i] / prev[i] - 1.0) if not (isnan(close[i]) or isnan(prev[i])) else NAN for i in range(n)]
    if kind == "dc":
        hh, ll = shift(rolling_max(high, p), 1), shift(rolling_min(low, p), 1)
        out, st = [NAN] * n, 0.0
        for i in range(n):
            if isnan(hh[i]):
                continue
            if close[i] > hh[i]:
                st = 1.0
            elif close[i] < ll[i]:
                st = -1.0
            out[i] = st
        return out
    raise ValueError(f"unknown signal kind {kind!r}")


def weights(panel: dict[str, dict[str, list[float]]], kind: str, p, k: float, bars_per_year: int, span: int,
            long_only: bool = True) -> dict[str, list[float]]:
    """Weight (fraction of the sub-book's equity) to HOLD during each bar, already lagged one bar.

    panel: {asset: {"h": [...], "l": [...], "c": [...]}} on one shared bar index (NaN where an asset has no bar)."""
    assets = list(panel)
    n = len(next(iter(panel.values()))["c"])
    sig = {a: raw_signal(kind, p, panel[a]["h"], panel[a]["l"], panel[a]["c"]) for a in assets}
    vol = {a: ewma_vol(panel[a]["c"], span, bars_per_year) for a in assets}
    w = {a: [0.0] * n for a in assets}
    for i in range(n):
        n_act = max(sum(1 for a in assets if not isnan(sig[a][i])), 1)
        for a in assets:
            s, v = sig[a][i], vol[a][i]
            if isnan(s) or isnan(v):
                continue
            scale = min(SIGMA0 / v, SCALE_CAP) if v > 0 else SCALE_CAP
            w[a][i] = (max(s, 0.0) if long_only else s) * scale * k / n_act
    return {a: [0.0] + w[a][:-1] for a in assets}  # decided at close t-1, held through bar t


def target_weights(panel: dict[str, dict[str, list[float]]], menu: str, k: float = 1.0) -> dict[str, dict[str, float]]:
    """Live use: the weights to hold during the NEXT bar (after the last closed bar of `panel`), per long-flat variant."""
    m = MENUS[menu]
    ext = {a: {key: v + [NAN] for key, v in d.items()} for a, d in panel.items()}  # one empty bar to lag into
    out = {}
    for kind, p in m["grid"]:
        w = weights(ext, kind, p, k, m["bars_per_year"], m["span"])
        out[variant_name(kind, p)] = {a: w[a][-1] for a in w}
    return out


def rebalance(pos_usd: dict[str, float], target_w: dict[str, float], equity: float, band: float = BAND) -> dict[str, float]:
    """USD trade per asset for one sub-book (research simulate(): band, flip and close-out rule)."""
    out = {}
    for a, w in target_w.items():
        tgt = w * equity
        cur = pos_usd.get(a, 0.0)
        d = tgt - cur
        flip = (tgt > 0 > cur) or (tgt < 0 < cur)
        close_out = tgt == 0 and cur != 0
        if abs(d) > band * equity or flip or close_out:
            out[a] = d
    return out


# ---- the research simulator, pure Python (for the parity check, the expected band and tests) ---------------------------
def simulate(panel: dict[str, dict[str, list[float]]], W: dict[str, list[float]], fee_bps: float = 0.0,
             slip_bps: dict[str, float] | None = None, band: float = BAND, mm: float = MM, E0: float = 2000.0,
             funding: dict[str, list[float]] | None = None) -> dict:
    """research_systematic_lib.simulate(), same order of operations. panel[a] needs o/h/l/c; funding[a] is the summed
    rate per bar (NaN = unknown = 0). Returns equity per bar and the cost/turnover series."""
    assets = list(W)
    T = len(W[assets[0]])
    slip = slip_bps if slip_bps is not None else RESEARCH_SLIP_BPS
    fee = fee_bps * 1e-4
    E = E0
    pos = {a: 0.0 for a in assets}
    eq, traded, gross, fees, slips, fund, price = [], [], [], [], [], [], []
    liq, dead = 0, False
    for t in range(T):
        if dead or E <= 0:
            eq.append(0.0)
            traded.append(0.0), gross.append(0.0), fees.append(0.0), slips.append(0.0), fund.append(0.0), price.append(0.0)
            dead = True
            continue
        O, H, L, C, F, Wt = {}, {}, {}, {}, {}, {}
        for a in assets:
            o, h, lo, c = (panel[a][key][t] for key in ("o", "h", "l", "c"))
            ok = not (isnan(o) or isnan(h) or isnan(lo) or isnan(c))
            O[a], H[a], L[a], C[a] = (o, h, lo, c) if ok else (1.0, 1.0, 1.0, 1.0)
            Wt[a] = (0.0 if isnan(W[a][t]) else W[a][t]) if ok else 0.0
            f = funding[a][t] if funding else NAN
            F[a] = 0.0 if isnan(f) else f
        d = {}
        for a in assets:
            tgt = Wt[a] * E
            dd = tgt - pos[a]
            flip = (tgt > 0 > pos[a]) or (tgt < 0 < pos[a])
            close_out = tgt == 0 and pos[a] != 0
            d[a] = dd if (abs(dd) > band * E or flip or close_out) else 0.0
        cf = fee * sum(abs(v) for v in d.values())
        cs = sum(slip.get(a, 5.0) * 1e-4 * abs(d[a]) for a in assets)
        for a in assets:
            pos[a] += d[a]
        ret = {a: C[a] / O[a] - 1.0 for a in assets}
        pr = sum(pos[a] * ret[a] for a in assets)
        fp = -sum(pos[a] * F[a] for a in assets)
        worst = sum(pos[a] * ((L[a] / O[a] - 1.0) if pos[a] > 0 else (H[a] / O[a] - 1.0)) for a in assets) + fp - cf - cs
        g = sum(abs(v) for v in pos.values())
        tr = sum(abs(v) for v in d.values())
        if g > 0 and E + worst < mm * g:
            liq += 1
            E = max(E + worst - 0.01 * g, 0.0)
            pos = {a: 0.0 for a in assets}
            eq.append(E), traded.append(tr), gross.append(g), fees.append(cf), slips.append(cs), fund.append(0.0), price.append(0.0)
            dead = E <= 0
            continue
        E = E + pr + fp - cf - cs
        for a in assets:
            pos[a] *= 1.0 + ret[a]
        eq.append(E), traded.append(tr), gross.append(g), fees.append(cf), slips.append(cs), fund.append(fp), price.append(pr)
        dead = E <= 0
    return {"equity": eq, "E0": E0, "liquidations": liq, "traded": traded, "gross": gross, "fee": fees, "slip": slips,
            "funding": fund, "price": price}


def bar_returns(equity: list[float], E0: float) -> list[float]:
    out, prev = [], E0
    for e in equity:
        out.append(e / prev - 1.0 if prev > 0 else 0.0)
        prev = e
    return out


def max_drawdown(equity: list[float]) -> float:
    peak, mdd = -math.inf, 0.0
    for e in equity:
        peak = max(peak, e)
        if peak > 0:
            mdd = min(mdd, e / peak - 1.0)
    return mdd
