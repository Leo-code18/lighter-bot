import sys
sys.dont_write_bytecode = True
ROOT = r"C:/Users/JensonRadjawali/Downloads/lighter-bot"
sys.path.insert(0, ROOT); sys.path.insert(0, ROOT + "/tools")
import trend_backtest as B
from lbot import trend as T

def frac_neg(deq, weeks):
    e = [v for _, v in deq]; n = 7 * weeks
    r = [e[s+n]/e[s]-1 for s in range(0, len(e)-n)]
    return len(r), sum(1 for x in r if x < 0)/len(r) if r else float('nan'), sum(r)/len(r) if r else float('nan')

def comp(res, start, end=None):
    idx = res["index"]; lo = B.ms(start); hi = B.ms(end) if end else 1<<62
    pr = fu = sl = 0.0
    for v in res["per"].values():
        for i,t in enumerate(idx):
            if lo <= t < hi:
                pr += v["price"][i]; fu += v["funding"][i]; sl += v["slip"][i]
    n = len(res["per"])
    return {"price_usd": pr/n, "funding_usd": fu/n, "slip_usd": sl/n}

LT_START, LT_END = "2025-09-24", "2026-10-27"
out = {}
for menu in ("1d", "4h"):
    idx, panel, fund = B.binance_panel(menu)
    r = B.run_menu(menu, idx, panel, fund)
    br = T.bar_returns(r["book"], r["E0"])
    for tag, st, en in (("2022on", "2022-01-01", None), ("last24", B.day_of(idx[-1]-730*B.DAY), None), ("lighter_window", LT_START, LT_END)):
        m = B.metrics_from_returns(B.window(idx, br, st, en))
        deq = [(d, e) for d, e in B.daily_equity(idx, r["book"], st) if (en is None or d < en)]
        n12, fn12, mean12 = frac_neg(deq, 12)
        print(f"binance {menu} {tag}: {m.get('first_day')}..{m.get('last_day')} months {m.get('months')} mean%/mo {m.get('ret_month_mean_pct'):.3f} geo {m.get('ret_month_geo_pct'):.3f} sharpe {m.get('sharpe'):.2f} mdd {m.get('mdd_pct'):.1f} | 12w windows {n12} P(neg) {fn12:.3f} mean12w {100*mean12:.2f}%")
        if tag == "lighter_window": print("   components $ (per $2k book, summed)", {k: round(v,2) for k,v in comp(r, st, en).items()})
    del r, idx, panel, fund
idx, panel, fund = B.lighter_panel()
r = B.run_menu("1d", idx, panel, fund)
lt_start = B.day_of(idx[0] + 250 * B.DAY)
br = T.bar_returns(r["book"], r["E0"])
m = B.metrics_from_returns(B.window(idx, br, lt_start))
deq = B.daily_equity(idx, r["book"], lt_start)
n12, fn12, mean12 = frac_neg(deq, 12)
print(f"lighter 1d from {lt_start}: {m.get('first_day')}..{m.get('last_day')} months {m.get('months')} mean%/mo {m.get('ret_month_mean_pct'):.3f} geo {m.get('ret_month_geo_pct'):.3f} sharpe {m.get('sharpe'):.2f} mdd {m.get('mdd_pct'):.1f} | 12w {n12} P(neg) {fn12:.3f} mean12w {100*mean12:.2f}%")
print("   components $", {k: round(v,2) for k,v in comp(r, lt_start).items()})
print("   lighter first bar", B.day_of(idx[0]), "n bars", len(idx))
# buy and hold price returns per asset over window, lighter vs binance
import math
bidx, bpanel, _ = B.binance_panel("1d")
for a in T.ASSETS:
    def ret(ix, pn):
        cs = [(t, c) for t, c in zip(ix, pn[a]["c"]) if B.ms(lt_start) <= t < B.ms(LT_END) and not math.isnan(c)]
        return cs[-1][1]/cs[0][1]-1, cs[0][0], cs[-1][0]
    rl = ret(idx, panel); rb = ret(bidx, bpanel)
    print(f"   {a} close-to-close lighter {100*rl[0]:.2f}% binance {100*rb[0]:.2f}% ({B.day_of(rl[1])}..{B.day_of(rl[2])} / {B.day_of(rb[1])}..{B.day_of(rb[2])})")
