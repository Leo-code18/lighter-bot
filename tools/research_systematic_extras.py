"""Supplementary tables for the trend study (research/setup-systematic.md): per-year returns, always-long benchmark with identical sizing,
fee x slippage grid, leverage and liquidation counts. Uses the same menu and engine as research_systematic_trend.py.

    python tools/research_systematic_extras.py
"""
from __future__ import annotations

import warnings

warnings.filterwarnings("ignore")

import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
import research_systematic_trend as T  # noqa: E402
from research_systematic_lib import bn_panel, daily_returns, metrics, per_year, resample_panel, save_json, simulate  # noqa: E402


def menu_runs(P, grid, bpy, span, k, fee, slip_scale=1.0):
    rets, liq, tr = {}, 0, []
    for kind, p in grid:
        sg = T.raw_signal(P, kind, p)
        for lo in (False, True):
            nm = f"{kind}({p})|{'LF' if lo else 'LS'}"
            W = T.weights(P, sg, lo, k, bpy, span)
            r = simulate(P, W, fee, slip_scale=slip_scale, bars_per_year=bpy)
            rets[nm] = r["ret"]
            liq += r["liquidations"]
            tr.append(metrics(r, start="2022-01-01").get("turnover_x_per_month", np.nan))
    return rets, liq, float(np.mean(tr))


def main():
    out = {}
    Pc = bn_panel(T.CORE)
    Pb = bn_panel(T.BASKET)
    P4 = resample_panel(bn_panel(T.CORE, kind="1h"), "4h")
    sets = {"core_1d": (Pc, T.GRID_D, 365, 40), "basket_1d": (Pb, T.GRID_D, 365, 40), "core_4h": (P4, T.GRID_4H, 2190, 240)}
    for key, (P, grid, bpy, span) in sets.items():
        # per-year: menu average vs always-long (same sizing), k=1, fee 4.5
        rets, liq, to = menu_runs(P, grid, bpy, span, 1, 4.5)
        avg = pd.concat(list(rets.values()), axis=1).mean(axis=1)
        ones = pd.DataFrame(1.0, index=P["C"].index, columns=P["C"].columns).where(P["C"].notna())
        bh = simulate(P, T.weights(P, ones, False, 1, bpy, span), 4.5, bars_per_year=bpy)["ret"]
        out[key] = {"per_year_menu": per_year(avg[avg.index >= "2020-01-01"]), "per_year_always_long": per_year(bh[bh.index >= "2020-01-01"]),
                    "turnover_menu_x_per_month_2022on": to}
        # fee x slippage grid on the menu average, OOS window
        grid_out = {}
        for fee in (0.0, 1.5, 4.5, 9.0):
            for ss in (1.0, 2.0):
                rr, _, _ = menu_runs(P, grid, bpy, span, 1, fee, ss)
                a = pd.concat(list(rr.values()), axis=1).mean(axis=1)
                m = metrics(a, start="2022-01-01")
                grid_out[f"fee{fee}|slip x{ss}"] = {k: m[k] for k in ("ret_month_mean_pct", "sharpe", "mdd_pct")}
        out[key]["fee_slip_grid_menu_k1_2022on"] = grid_out
        # leverage, full sample + 2022on, with liquidation counts over the whole run (sum over the 18/12 variants)
        lev = {}
        for k in (1, 2, 3):
            rr, liq, to = menu_runs(P, grid, bpy, span, k, 4.5)
            a = pd.concat(list(rr.values()), axis=1).mean(axis=1)
            m = metrics(a, start="2022-01-01")
            lev[k] = {"ret_month_mean_pct": m["ret_month_mean_pct"], "sharpe": m["sharpe"], "mdd_pct": m["mdd_pct"], "worst_month_pct": m["worst_month_pct"],
                      "liquidations_sum_over_variants_full_sample": liq, "n_variants": len(rr), "turnover": to}
        out[key]["leverage_menu_fee4.5_2022on"] = lev
        print(key, "done", flush=True)
    save_json("systematic-trend-extras.json", out)
    for key, v in out.items():
        print("\n==", key)
        print("per-year menu     ", v["per_year_menu"])
        print("per-year always-long", v["per_year_always_long"])
        print("turnover", v["turnover_menu_x_per_month_2022on"])
        for g, m in v["fee_slip_grid_menu_k1_2022on"].items():
            print("  ", g, {a: round(b, 2) for a, b in m.items()})
        for k, m in v["leverage_menu_fee4.5_2022on"].items():
            print("  k", k, {a: round(b, 2) if isinstance(b, float) else b for a, b in m.items()})


if __name__ == "__main__":
    main()
