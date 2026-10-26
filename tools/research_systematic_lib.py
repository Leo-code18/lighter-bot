"""Shared pieces for the slow-systematic study (research/setup-systematic.md): data panels, a bar-by-bar perp
portfolio simulator with fees / slippage / funding / liquidation, metrics, walk-forward selection and a trial counter.

Conventions (kept identical in every strategy script so the numbers are comparable):
  * Bars are UTC, labelled by their open time. A signal uses data up to the CLOSE of bar t-1; the position it asks for is
    traded at the OPEN of bar t (open ~= previous close on a 24/7 market) and held to the close of bar t.
  * Weights are fractions of current equity (signed). Cost = (fee + slippage) bps on every traded dollar.
  * Funding: a position of signed notional N pays N * rate for every funding event in (bar open, bar close]; positive rate =
    longs pay shorts (so a short RECEIVES positive funding).
  * Liquidation: if the intrabar worst case (every position at its adverse extreme at once) takes equity below
    MM x gross notional the account is liquidated (positions closed, 1% of notional lost, equity floored at 0).
"""
from __future__ import annotations

import json
import math
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
D = ROOT / "research" / "data" / "candles"
RES = ROOT / "research" / "results"
DAY = 86_400_000
EPOCH = pd.Timestamp("1970-01-01")

# ---- slippage assumption: half-spread + impact for ~$0.5k-$3k market orders, bps per side --------------------------------
# From the Lighter-RH recording (docs/orderflow-report.md): median spreads BTC 0.84, ETH 1.33, SOL 1.68, LIT 3.24 bps; BTC touch
# only ~$400. Half-spread plus a walk of a few levels for a $1-3k order gives roughly the numbers below. Tier lists are my estimates.
TIER1 = {"BTC": 1.0, "ETH": 1.0, "SOL": 1.5}
TIER2 = {c: 2.5 for c in ["BNB", "XRP", "DOGE", "ADA", "AVAX", "LINK", "LTC", "TRX", "DOT", "BCH", "SUI", "HYPE", "TON", "AAVE", "NEAR", "APT", "ARB", "OP", "UNI", "ATOM", "ETC", "FIL", "INJ"]}
DEFAULT_SLIP = 5.0


def slip_bps(base: str, scale: float = 1.0) -> float:
    return scale * TIER1.get(base, TIER2.get(base, DEFAULT_SLIP))


# ---- trial counter (no parameter fishing: every variant evaluated is counted and reported) --------------------------------
TRIALS: dict[str, int] = {}


def count_trial(family: str, n: int = 1):
    TRIALS[family] = TRIALS.get(family, 0) + n


# ---- time helpers -----------------------------------------------------------------------------------------------------------
def to_ms(idx: pd.DatetimeIndex) -> np.ndarray:
    return np.asarray((idx - EPOCH) // pd.Timedelta("1ms"), dtype="int64")


def from_ms(ms) -> pd.DatetimeIndex:
    return pd.DatetimeIndex(pd.to_datetime(np.asarray(ms, dtype="int64"), unit="ms")).as_unit("ns")


# ---- data -----------------------------------------------------------------------------------------------------------------
def load_ohlc(path: Path, vcol: str | None = None) -> pd.DataFrame:
    df = pd.read_csv(path)
    df.index = from_ms(df["t"].values)
    cols = ["o", "h", "l", "c"] + ([vcol] if vcol else [])
    return df[cols].astype(float)


def load_funding(path: Path, bar_ms: int, index: pd.DatetimeIndex) -> pd.Series:
    """Sum of funding rates (fractions) of events in (bar open, bar close], per bar of `index`. Missing -> NaN (not 0)."""
    if not path.exists():
        return pd.Series(np.nan, index=index)
    f = pd.read_csv(path)
    ft = f["t"].values.astype("int64")
    bs = ((ft - 1) // bar_ms) * bar_ms
    s = pd.Series(f["rate"].astype(float).values).groupby(bs).sum()
    s.index = from_ms(s.index.values)
    s = s.reindex(index)
    first, last = f["t"].min(), f["t"].max()
    ims = to_ms(index)
    s[(ims + bar_ms < first) | (ims > last)] = np.nan  # outside the funding record: unknown, not zero
    return s


def bn_universe() -> pd.DataFrame:
    u = pd.DataFrame(json.loads((D / "binance" / "universe.json").read_text()))
    u["onboard"] = pd.to_datetime(u["onboard"], unit="ms")
    return u.set_index("symbol")


def bn_panel(bases: list[str], kind: str = "1d", fund_dir: str = "funding") -> dict:
    """Panel dict {O,H,L,C,QV,F} of DataFrames (index = bar open, columns = base asset). F in fraction of notional per bar."""
    bar_ms = {"1d": DAY, "4h": DAY // 6, "1h": DAY // 24}[kind]
    series = {k: {} for k in "OHLCQ"}
    fund = {}
    for b in bases:
        p = D / "binance" / kind / f"{b}USDT.csv"
        if not p.exists():
            continue
        df = load_ohlc(p, "qvol" if kind == "1d" else "qvol")
        for k, c in zip("OHLCQ", ["o", "h", "l", "c", "qvol"]):
            series[k][b] = df[c]
    P = {k: pd.DataFrame(v).sort_index() for k, v in series.items()}
    idx = P["C"].index
    for b in P["C"].columns:
        fp = D / "binance" / fund_dir / f"{b}USDT.csv"
        if not fp.exists():
            fp = D / "binance" / "funding_new" / f"{b}USDT.csv"
        fund[b] = load_funding(fp, bar_ms, idx)
    P["F"] = pd.DataFrame(fund).reindex(idx)
    return P


def resample_panel(P: dict, rule: str) -> dict:
    """Aggregate an intraday panel to a coarser bar (e.g. 1h -> 4h). F is summed."""
    out = {}
    out["O"] = P["O"].resample(rule).first()
    out["H"] = P["H"].resample(rule).max()
    out["L"] = P["L"].resample(rule).min()
    out["C"] = P["C"].resample(rule).last()
    out["Q"] = P["Q"].resample(rule).sum()
    out["F"] = P["F"].resample(rule).sum(min_count=1)
    return out


def hl_panel(bases: list[str], with_funding: bool = True) -> dict:
    series = {k: {} for k in "OHLCQ"}
    for b in bases:
        p = D / "hl" / "1d" / f"{b}.csv"
        if not p.exists():
            continue
        df = pd.read_csv(p)
        df = df[df["n"] > 0]
        df.index = from_ms(df["t"].values)
        for k, c in zip("OHLC", ["o", "h", "l", "c"]):
            series[k][b] = df[c].astype(float)
        series["Q"][b] = (df["v"].astype(float) * df["c"].astype(float))
    P = {k: pd.DataFrame(v).sort_index() for k, v in series.items()}
    idx = P["C"].index
    P["F"] = pd.DataFrame({b: load_funding(D / "hl" / "funding" / f"{b}.csv", DAY, idx) for b in P["C"].columns}).reindex(idx)
    return P


def lt_panel(bases: list[str]) -> dict:
    series = {k: {} for k in "OHLCQ"}
    for b in bases:
        p = D / "lighter" / "1d" / f"{b}.csv"
        if not p.exists():
            continue
        df = pd.read_csv(p)
        df.index = from_ms(df["t"].values)
        for k, c in zip("OHLCQ", ["o", "h", "l", "c", "qv"]):
            series[k][b] = df[c].astype(float)
    P = {k: pd.DataFrame(v).sort_index() for k, v in series.items()}
    idx = P["C"].index
    P["F"] = pd.DataFrame({b: load_funding(D / "lighter" / "funding" / f"{b}.csv", DAY, idx) for b in P["C"].columns}).reindex(idx)
    return P


# ---- simulator ------------------------------------------------------------------------------------------------------------
def simulate(P: dict, W: pd.DataFrame, fee_bps: float, slip_scale: float = 1.0, band: float = 0.05, mm: float = 0.03,
             E0: float = 2000.0, funding_missing: str = "zero", bars_per_year: int = 365) -> dict:
    """W: target weights (fractions of equity) to HOLD during each bar (already lagged by the caller). Returns a result dict.

    funding_missing: 'zero' treats unknown funding as 0 (documented in the report), 'skip' is not offered: unknown stays 0.
    """
    cols = list(W.columns)
    O = P["O"][cols].reindex(W.index).values
    H = P["H"][cols].reindex(W.index).values
    L = P["L"][cols].reindex(W.index).values
    C = P["C"][cols].reindex(W.index).values
    F = P["F"][cols].reindex(W.index).values
    F = np.where(np.isnan(F), 0.0, F)
    Wv = np.nan_to_num(W.values.astype(float), nan=0.0)
    ok = ~(np.isnan(O) | np.isnan(C) | np.isnan(H) | np.isnan(L))
    Wv = np.where(ok, Wv, 0.0)
    O, H, L, C = [np.where(ok, a, 1.0) for a in (O, H, L, C)]
    slip = np.array([slip_bps(c, slip_scale) for c in cols]) * 1e-4
    fee = fee_bps * 1e-4
    T, N = Wv.shape
    E = E0
    pos = np.zeros(N)
    eq = np.empty(T)
    fee_paid = np.zeros(T)
    slip_paid = np.zeros(T)
    fund_pnl = np.zeros(T)
    price_pnl = np.zeros(T)
    traded = np.zeros(T)
    gross = np.zeros(T)
    liq = 0
    dead = False
    for t in range(T):
        if dead or E <= 0:
            eq[t] = 0.0
            dead = True
            continue
        tgt = Wv[t] * E
        d = tgt - pos
        flip = (np.sign(tgt) * np.sign(pos) < 0)
        close_out = (tgt == 0) & (pos != 0)
        mask = (np.abs(d) > band * E) | flip | close_out
        d = np.where(mask, d, 0.0)
        # assets that vanish (not ok) are closed at no extra cost beyond the above (they carry weight 0)
        a = np.abs(d)
        cf, cs = fee * a.sum(), (slip * a).sum()
        pos = pos + d
        ret = C[t] / O[t] - 1.0
        pr = (pos * ret).sum()
        fp = -(pos * F[t]).sum()
        adv = np.where(pos > 0, L[t] / O[t] - 1.0, H[t] / O[t] - 1.0)
        worst = (pos * adv).sum() + fp - cf - cs
        g = np.abs(pos).sum()
        if g > 0 and E + worst < mm * g:
            liq += 1
            E = max(E + worst - 0.01 * g, 0.0)
            pos = np.zeros(N)
            fee_paid[t], slip_paid[t], traded[t], gross[t] = cf, cs, a.sum(), g
            eq[t] = E
            if E <= 0:
                dead = True
            continue
        E = E + pr + fp - cf - cs
        pos = pos * (1.0 + ret)
        eq[t], fee_paid[t], slip_paid[t], fund_pnl[t], price_pnl[t], traded[t], gross[t] = E, cf, cs, fp, pr, a.sum(), g
        if E <= 0:
            dead = True
    idx = W.index
    eqs = pd.Series(eq, index=idx)
    # bar returns on starting-equity-of-bar basis
    prev = eqs.shift(1).fillna(E0)
    ret_bar = (eqs / prev - 1.0).where(prev > 0, 0.0)
    return {"equity": eqs, "ret": ret_bar, "E0": E0, "bars_per_year": bars_per_year, "liquidations": liq,
            "fee": pd.Series(fee_paid, idx), "slip": pd.Series(slip_paid, idx), "funding": pd.Series(fund_pnl, idx),
            "price": pd.Series(price_pnl, idx), "traded": pd.Series(traded, idx), "gross": pd.Series(gross, idx)}


# ---- metrics --------------------------------------------------------------------------------------------------------------
def daily_returns(ret: pd.Series) -> pd.Series:
    """Compound bar returns into UTC-day returns."""
    return (1.0 + ret).groupby(ret.index.floor("D")).prod() - 1.0


def monthly_returns(ret: pd.Series) -> pd.Series:
    return (1.0 + ret).groupby(ret.index.to_period("M")).prod() - 1.0


def mdd(ret: pd.Series) -> float:
    e = (1.0 + ret).cumprod()
    return float((e / e.cummax() - 1.0).min()) if len(e) else float("nan")


def metrics(res_or_ret, start=None, end=None, E0: float = 2000.0, extra: dict | None = None) -> dict:
    """Net return per month (arithmetic mean of calendar months and geometric), Sharpe (daily, 365d), max drawdown (bar closes),
    worst month, turnover (traded notional / equity per month), in $ on E0."""
    if isinstance(res_or_ret, dict):
        res = res_or_ret
        ret = res["ret"]
    else:
        res, ret = None, res_or_ret
    if start is not None:
        ret = ret[ret.index >= pd.Timestamp(start)]
    if end is not None:
        ret = ret[ret.index < pd.Timestamp(end)]
    if len(ret) < 30:
        return {"n_days": 0}
    dr = daily_returns(ret)
    mr = monthly_returns(ret)
    nd = len(dr)
    sd = dr.std(ddof=1)
    sharpe = float(dr.mean() / sd * math.sqrt(365)) if sd > 0 else float("nan")
    tot = float((1.0 + dr).prod())
    out = {"n_days": nd, "months": round(nd / 30.4, 1), "ret_month_geo_pct": 100 * (tot ** (30.4 / nd) - 1.0),
           "ret_month_mean_pct": 100 * float(mr.mean()), "usd_month_on_2k": E0 * float(mr.mean()),
           "sharpe": sharpe, "mdd_pct": 100 * mdd(dr), "worst_month_pct": 100 * float(mr.min()),
           "best_month_pct": 100 * float(mr.max()), "pos_months_pct": 100 * float((mr > 0).mean()), "total_ret_pct": 100 * (tot - 1.0),
           "vol_ann_pct": 100 * float(sd * math.sqrt(365))}
    if res is not None:
        sel = (res["ret"].index >= ret.index[0]) & (res["ret"].index <= ret.index[-1])
        eq_prev = res["equity"].shift(1).fillna(res["E0"]).where(lambda x: x > 0, np.nan)[sel]
        out["turnover_x_per_month"] = float((res["traded"][sel] / eq_prev).sum() / (nd / 30.4))
        out["avg_gross"] = float((res["gross"][sel] / eq_prev).mean())
        n_m = nd / 30.4
        for k in ("fee", "slip", "funding", "price"):
            out[f"{k}_pct_month"] = 100 * float((res[k][sel] / eq_prev).sum() / n_m)
        out["liquidations"] = res["liquidations"]
    if extra:
        out.update(extra)
    return out


def boot_ci(ret: pd.Series, n: int = 1500, block: int = 10, seed: int = 7) -> dict:
    """Stationary block bootstrap of daily returns: 90% CI of annualised Sharpe and of the mean monthly return, P(mean <= 0)."""
    dr = daily_returns(ret).values
    if len(dr) < 60:
        return {}
    rng = np.random.default_rng(seed)
    T = len(dr)
    p = 1.0 / block
    J = rng.random((n, T)) < p
    J[:, 0] = True
    S = rng.integers(T, size=(n, T))
    ar = np.arange(T)
    lastj = np.maximum.accumulate(np.where(J, ar, 0), axis=1)
    idx = (np.take_along_axis(S, lastj, axis=1) + (ar - lastj)) % T
    X = dr[idx]
    sd = X.std(axis=1, ddof=1)
    sh = np.where(sd > 0, X.mean(axis=1) / np.where(sd > 0, sd, 1.0) * math.sqrt(365), 0.0)
    mo = 100 * ((1 + X).prod(axis=1) ** (30.4 / T) - 1.0)
    return {"sharpe_ci90": [float(np.percentile(sh, 5)), float(np.percentile(sh, 95))],
            "month_geo_ci90": [float(np.percentile(mo, 5)), float(np.percentile(mo, 95))],
            "p_mean_le_0": float((mo <= 0).mean())}


def deflated_sharpe(sr_ann: float, n_days: int, n_trials: int, skew: float = 0.0, kurt: float = 3.0, sr_var_trials: float | None = None) -> float:
    """Bailey / Lopez de Prado deflated Sharpe: P(true Sharpe > 0) after selecting the best of n_trials. Uses daily Sharpe units."""
    from math import erf, sqrt
    def cdf(x): return 0.5 * (1 + erf(x / sqrt(2)))
    def ppf(p):  # Acklam-free: bisection on cdf
        lo, hi = -10.0, 10.0
        for _ in range(80):
            mid = (lo + hi) / 2
            lo, hi = (mid, hi) if cdf(mid) < p else (lo, mid)
        return (lo + hi) / 2
    sr = sr_ann / math.sqrt(365)
    v = sr_var_trials if sr_var_trials is not None else 1.0 / n_days
    g = 0.5772156649
    emax = math.sqrt(v) * ((1 - g) * ppf(1 - 1.0 / max(n_trials, 2)) + g * ppf(1 - 1.0 / (max(n_trials, 2) * math.e)))
    denom = math.sqrt(max(1e-12, 1 - skew * sr + (kurt - 1) / 4 * sr * sr))
    return cdf((sr - emax) * math.sqrt(n_days - 1) / denom)


# ---- walk-forward ---------------------------------------------------------------------------------------------------------
def walk_forward(rets: dict[str, pd.Series], first_test: str, step_months: int = 6, end: str | None = None, min_train_days: int = 365,
                 metric: str = "sharpe") -> dict:
    """Expanding-window walk-forward over a fixed menu of variants. `rets` maps variant name -> bar returns of the FULL run
    (variants are parameter-fixed, so slicing a full run is identical to re-running on the window). At each step the variant with
    the best in-sample Sharpe (all data before the test window) is applied to the next `step_months` months."""
    names = list(rets)
    idx = rets[names[0]].index
    t0 = pd.Timestamp(first_test)
    t_end = pd.Timestamp(end) if end else idx[-1] + pd.Timedelta(days=1)
    segs, picks = [], []
    cur = t0
    while cur < t_end:
        nxt = min(cur + pd.DateOffset(months=step_months), t_end)
        best, best_s = None, -1e9
        for n in names:
            tr = rets[n][rets[n].index < cur]
            dr = daily_returns(tr)
            dr = dr[dr.index >= dr.index[0]] if len(dr) else dr
            if len(dr) < min_train_days:
                continue
            # drop leading all-zero (not yet trading) days
            nz = dr.ne(0).values.nonzero()[0]
            if len(nz) < min_train_days // 2:
                continue
            dr = dr.iloc[nz[0]:]
            s = dr.mean() / dr.std(ddof=1) if dr.std(ddof=1) > 0 else -1e9
            if s > best_s:
                best, best_s = n, s
        if best is None:
            cur = nxt
            continue
        seg = rets[best][(rets[best].index >= cur) & (rets[best].index < nxt)]
        segs.append(seg)
        picks.append({"from": str(cur.date()), "to": str(nxt.date()), "pick": best, "train_sharpe": round(best_s * math.sqrt(365), 2),
                      "test_ret_pct": round(100 * float((1 + seg).prod() - 1), 1)})
        cur = nxt
    oos = pd.concat(segs) if segs else pd.Series(dtype=float)
    return {"oos": oos, "picks": picks}


def per_year(ret: pd.Series) -> dict:
    out = {}
    for y, r in ret.groupby(ret.index.year):
        dr = daily_returns(r)
        out[int(y)] = {"ret_pct": round(100 * float((1 + dr).prod() - 1), 1), "sharpe": round(float(dr.mean() / dr.std(ddof=1) * math.sqrt(365)), 2) if dr.std(ddof=1) > 0 else 0.0,
                       "mdd_pct": round(100 * mdd(dr), 1)}
    return out


# ---- signal helpers -------------------------------------------------------------------------------------------------------
def ewma_vol(C: pd.DataFrame, span: int = 40, bars_per_year: int = 365) -> pd.DataFrame:
    r = np.log(C).diff()
    return r.ewm(span=span, min_periods=max(10, span // 3)).std() * math.sqrt(bars_per_year)


def fmt(x, nd=1, pct=False):
    if x is None or (isinstance(x, float) and (math.isnan(x) or math.isinf(x))):
        return "n/a"
    return f"{x:.{nd}f}{'%' if pct else ''}"


def save_json(name: str, obj):
    RES.mkdir(parents=True, exist_ok=True)
    (RES / name).write_text(json.dumps(obj, indent=1, default=str))
