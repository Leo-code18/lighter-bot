import sys
sys.path.insert(0,"C:/Users/JensonRadjawali/Downloads/lighter-bot/tools")
sys.path.insert(0,"C:/Users/JensonRadjawali/Downloads/lighter-bot")
import trend_backtest as B
from lbot import trend as T
DAY=B.DAY
def run(menu,idx,panel,fund,start,label):
    r=B.run_menu(menu,idx,panel,fund)
    lo=B.ms(start)
    n=len(r["per"])
    ii=[i for i,t in enumerate(idx) if t>=lo]
    fsum=sum(sum(v["funding"][i] for v in r["per"].values())/n for i in ii)
    psum=sum(sum(v["price"][i] for v in r["per"].values())/n for i in ii)
    ssum=sum(sum(v["slip"][i] for v in r["per"].values())/n for i in ii)
    gross=[sum(v["gross"][i] for v in r["per"].values())/n for i in ii]
    eq=[r["book"][i] for i in ii]
    avg_e=sum(eq)/len(eq)
    months=len(ii)*(idx[1]-idx[0])/DAY/30.4
    m=B.metrics_from_returns(B.window(idx,T.bar_returns(r["book"],r["E0"]),start))
    # worst single day of book
    dr=B.daily_from_returns(B.window(idx,T.bar_returns(r["book"],r["E0"]),start))
    worst=min(dr,key=lambda x:x[1])
    print(f"{label} {start}: months {months:.1f} mean%/mo {m['ret_month_mean_pct']:.2f} $/mo {m['usd_month_on_2k']:.1f} | funding $/mo {fsum/months:+.2f} price $/mo {psum/months:+.2f} slip $/mo {-ssum/months:+.2f} | avg gross/eq {sum(gross)/len(gross)/avg_e:.3f} max gross/eq {max(g/e for g,e in zip(gross,eq) if e>0):.3f} | worst day {worst[0]} {100*worst[1]:.2f}% worst month {m['worst_month_pct']:.1f} mdd {m['mdd_pct']:.1f}")
    return r,ii,gross,eq,months
def avg_rate(fund,idx,start,bar_ms):
    lo=B.ms(start); out={}
    for a,f in fund.items():
        v=[x for t,x in zip(idx,f) if t>=lo and x==x]
        yrs=sum(1 for t in idx if t>=lo)*bar_ms/DAY/365
        out[a]=round(100*sum(v)/yrs,2)
    return out
for menu in ("1d","4h"):
    idx,panel,fund=B.binance_panel(menu)
    bar=idx[1]-idx[0]
    end=idx[-1]
    for start in ("2022-01-01",B.day_of(end-730*DAY),"2025-09-24"):
        print("  binance avg funding %/yr", menu, start, avg_rate(fund,idx,start,bar))
        r,ii,gross,eq,months=run(menu,idx,panel,fund,start,f"binance_{menu}")
    # counterfactual: constant 10.5%/yr (0.0012%/h) funding
    cf={a:[1.2e-5*bar/3600000]*len(idx) for a in fund}
    for start in ("2022-01-01",B.day_of(end-730*DAY)):
        run(menu,idx,panel,cf,start,f"binance_{menu}_CONST10.5")
    zf={a:[0.0]*len(idx) for a in fund}
    run(menu,idx,panel,zf,"2022-01-01",f"binance_{menu}_ZEROFUND")
idx,panel,fund=B.lighter_panel()
st=B.day_of(idx[0]+250*DAY)
print("  lighter avg funding %/yr", st, avg_rate(fund,idx,st,DAY))
run("1d",idx,panel,fund,st,"lighter_1d")
