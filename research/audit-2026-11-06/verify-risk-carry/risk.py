import json,sys
from collections import Counter
H="C:/Users/JensonRadjawali/Downloads/lighter-bot/logs/carry/history.jsonl"
rows=[json.loads(l) for l in open(H,encoding="utf-8")]
c=Counter(r["line"].split()[0] for r in rows); print("rows",len(rows),c)
first_alert=next(r for r in rows if r["line"].startswith("ALERT")); print("first ALERT",first_alert["t"],first_alert["line"][:160])
ok_after=[r for r in rows if r["t"]>first_alert["t"] and r["line"].startswith("OK")]; print("OK rows after first alert",len(ok_after))
legs=("lighter ETH","extended BTC","extended ETH")
for k in legs:
    v7=[r["carry"][k]["7d"] for r in rows if "carry" in r and k in r["carry"] and r["carry"][k]["7d"] is not None]
    v30=[r["carry"][k]["30d"] for r in rows if "carry" in r and k in r["carry"] and r["carry"][k]["30d"] is not None]
    print(k,"n",len(v7),"7d min/max",min(v7),max(v7),"neg",sum(x<0 for x in v7),"30d min/max",min(v30),max(v30),"30d<2",sum(x<2 for x in v30))
gaps=[(rows[i-1]["t"],rows[i]["t"],(rows[i]["t"]-rows[i-1]["t"])/3600) for i in range(1,len(rows)) if rows[i]["t"]-rows[i-1]["t"]>2*3600]
print("gaps>2h",[(a,b,round(h,1)) for a,b,h in gaps])
# funding data (dossier lane) - 30d stop-rule check and tail framing
F="C:/Users/JENSON~1/AppData/Local/Temp/claude/092ba7ceefda1d81/44a29265-4280-456b-b6c6-cd059c29cc9f/scratchpad/audit/carry/funding.json"
d=json.load(open(F))
for k in legs:
    rs=[r for t,r in d[k]]
    print(k,"n",len(rs),"max hourly",max(rs),"min hourly",min(rs),"share at baseline 1.2e-5..1.3e-5",round(sum(1 for r in rs if 1.1e-5<=r<=1.3e-5)/len(rs),3),"apr if every hour = max", round(max(rs)*8760*100,2))
# money at risk framing
for cap,apr,rt in ((500,5.04,3.8),(2000,5.04,3.8),(2000,9.43,20.4),(500,9.43,20.4)):
    N=cap/1.1; m=N*apr/100/12-N*rt/1e4/12; yr=12*m
    print(f"cap {cap} apr {apr}: $/mo {m:.2f} $/yr {yr:.1f}; break-even annual P(total loss) {100*yr/cap:.2f}%; months of profit lost to ETH -15% unhedged ({0.15*N:.0f}$): {0.15*N/m:.0f}; to 2% liq fee on N ({0.02*N:.1f}$): {0.02*N/m:.1f}")
