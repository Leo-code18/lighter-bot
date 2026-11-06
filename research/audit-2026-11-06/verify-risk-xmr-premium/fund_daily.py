import json, glob, datetime as dt, collections
ROOT="C:/Users/JensonRadjawali/Downloads/lighter-bot/logs/dn-paper-xmr/"
SGT=dt.timezone(dt.timedelta(hours=8))
by=collections.defaultdict(lambda: {"tx":[], "hl":[], "usd":0.0})
seen=set()
worst_tx=1e9; worst_hl=1e9; ca=0; delev=0; ff=0; halts=[]
for f in sorted(glob.glob(ROOT+"dn-*.jsonl")):
    for line in open(f,encoding="utf-8"):
        try: d=json.loads(line)
        except ValueError: continue
        k=d.get("kind")
        if k=="funding":
            key=(round(d["t"]/3600), d["leg"])
            day=dt.datetime.fromtimestamp(d["t"],SGT).strftime("%m-%d")
            by[day]["tx" if d["leg"]=="txflow" else "hl"].append(d["rate_pct_h"])
            by[day]["usd"]+=d["usd"]
        elif k=="ledger":
            if d.get("worst_liq_tx") is not None: worst_tx=min(worst_tx,d["worst_liq_tx"])
            if d.get("worst_liq_hl") is not None: worst_hl=min(worst_hl,d["worst_liq_hl"])
            delev=max(delev,d.get("delever_events",0)); ff=max(ff,d.get("forced_flattens",0))
        elif k=="collateral_alert": ca+=1
        elif k in ("halt","loss_halt","fatal","outage"): halts.append((k,d["t"]))
for day,v in sorted(by.items()):
    tx=sum(v["tx"])/len(v["tx"]) if v["tx"] else 0; hl=sum(v["hl"])/len(v["hl"]) if v["hl"] else 0
    print(f"{day} n={len(v['tx']):3d} dydx_mean {tx:+.5f}%/h lighter_mean {hl:+.5f}%/h gap(short earns) {tx-hl:+.5f}%/h = {(tx-hl)*8760:+.1f}%APR funding_usd {v['usd']:+.2f}")
print("worst_liq_tx",worst_tx,"worst_liq_hl",worst_hl,"collateral_alerts",ca,"max delever_events/epoch",delev,"max forced_flattens/epoch",ff,"halts",len(halts))
