import json, sys, glob, os
from collections import defaultdict
BASE = "C:/Users/JensonRadjawali/Downloads/lighter-bot/backtest-data/dn-pair-2026-10-30"
CUT = 1793295910.0
runs = ["rh-5x","rh-10x","rh-20x","rh-10x-floor","rh-10x-taker","lit-2x-vgoff","lit-3x-vgoff","lit-3x-vgon","lit-5x-vgoff","lit-5x-vgon"]
rows=[]
for r in runs:
    fo = f"{BASE}/paper-{r}-72h"
    segs=[]; cur=None
    for f in sorted(glob.glob(fo+"/dn-*.jsonl")):
        with open(f,encoding="utf-8",errors="replace") as fh:
            for line in fh:
                try: d=json.loads(line)
                except ValueError: continue
                if float(d.get("t") or 0)>CUT: continue
                k=d.get("kind")
                if k=="start":
                    cur={"start":d,"led":{}, "fills":[], "fund":[], "hedged":[], "hedge_orders":[], "lastpos":{}, "short":0}
                    segs.append(cur); continue
                if cur is None: continue
                if k=="ledger": cur["led"][d["epoch"]]=d
                elif k=="fill": cur["fills"].append(d)
                elif k=="funding": cur["fund"].append(d)
                elif k=="hedged": cur["hedged"].append(d["after_s"])
                elif k=="hedge": cur["hedge_orders"].append(d)
                elif k=="activity_short": cur["short"]+=1
    tot=defaultdict(float); fx=defaultdict(float); eqchg=0.0; delays=[]; nseg=0; openpos={}
    for s in segs:
        if not s["led"] and not s["fills"]: continue
        nseg+=1
        for ep,l in s["led"].items():
            for key in ("tx_volume","hl_volume","tx_fees","hl_fees","funding_tx","funding_hl","legging_cost","hours","hours_in_market","forced_flattens","maker_hedge_usd","taker_hedge_usd","delever_events","delever_taker_events","delever_cost_usd","tx_fills","hl_fills","oi_usd_h","activity_trades"):
                tot[key]+=float(l.get(key) or 0)
            eqchg += float(l.get("pnl_usd") or 0)   # pnl vs epoch start equity
            tot["start_eq_"+str(ep)] = l.get("start_equity")
        # independent from fill/funding records
        pos=defaultdict(float); cash=0.0
        for f in s["fills"]:
            n=f["px"]*f["sz"]
            if f["leg"]=="txflow":
                fx["tx_vol"]+=n; fx["tx_fee"]+=f["fee"]; fx["tx_n"]+=1
                fx["tx_maker"]+= n if f["maker"] else 0
            else:
                fx["hl_vol"]+=n; fx["hl_fee"]+=f["fee"]; fx["hl_n"]+=1
                fx["hl_taker"]+= 0 if f["maker"] else n
            sg = -1 if f["side"]=="sell" else 1
            pos[(f["leg"],f["sym"])] += sg*f["sz"]
            cash += -sg*n - f["fee"]
        for fu in s["fund"]:
            fx["fund_"+fu["leg"]]+=fu["usd"]; fx["fund_n"]+=1
            if fu.get("estimate"): fx["fund_est"]+=1
        fx["cash_flow"]+=cash
        delays+=s["hedged"]
        openpos={"/".join(k):round(v,6) for k,v in pos.items() if abs(v)>1e-9}
    real = tot["funding_tx"]+tot["funding_hl"]-tot["tx_fees"]-tot["hl_fees"]-tot["legging_cost"]
    h=tot["hours"]; tv=tot["tx_volume"]
    costs = tot["tx_fees"]+tot["hl_fees"]+tot["legging_cost"]
    hedge_tot = tot["maker_hedge_usd"]+tot["taker_hedge_usd"]
    delays.sort()
    rows.append(dict(run=r, segs=nseg, hours=round(h,2), held=round(tot["hours_in_market"],2), fills=int(tot["tx_fills"]+tot["hl_fills"]),
        fills_rec=int(fx["tx_n"]+fx["hl_n"]),
        tx_vol=round(tv,2), tx_vol_rec=round(fx["tx_vol"],2), hl_vol=round(tot["hl_volume"],2),
        tx_fees=round(tot["tx_fees"],4), tx_fee_rec=round(fx["tx_fee"],4), hl_fees=round(tot["hl_fees"],4),
        f_tx=round(tot["funding_tx"],4), f_hl=round(tot["funding_hl"],4), f_rec_tx=round(fx["fund_txflow"],4), f_rec_hl=round(fx["fund_hedge"],4), fund_est=int(fx["fund_est"]),
        legging=round(tot["legging_cost"],4), pnl_eq=round(eqchg,3), realized=round(real,3), mark=round(eqchg-real,3),
        pnl_day=round(eqchg/h*24,4), real_day=round(real/h*24,4),
        cost_bps=round(costs/tv*1e4,2) if tv else None, leg_bps=round(tot["legging_cost"]/tv*1e4,2) if tv else None,
        net_bps=round((costs-tot["funding_tx"]-tot["funding_hl"])/tv*1e4,2) if tv else None,
        taker_share=round(tot["taker_hedge_usd"]/hedge_tot,3) if hedge_tot else None,
        delever=int(tot["delever_events"]), delever_cost=round(tot["delever_cost_usd"],3), flattens=int(tot["forced_flattens"]),
        floor_trades=int(tot["activity_trades"]), shortfalls=sum(s["short"] for s in segs),
        hedge_med=delays[len(delays)//2] if delays else None, hedge_max=delays[-1] if delays else None,
        openpos=openpos, avg_oi=round(tot["oi_usd_h"]/h,1) if h else 0,
        month_eq=round(eqchg/h*24*30.4,2), month_real=round(real/h*24*30.4,2)))
for x in rows: print(json.dumps(x))
