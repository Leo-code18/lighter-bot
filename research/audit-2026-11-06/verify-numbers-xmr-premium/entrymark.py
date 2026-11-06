import json, glob, datetime as dt
D="C:/Users/JensonRadjawali/Downloads/lighter-bot/logs/dn-paper-xmr/"
T=dt.timezone(dt.timedelta(hours=8))
runs=[]; cur=None
for f in sorted(glob.glob(D+"dn-*.jsonl")):
    for l in open(f,encoding="utf-8"):
        e=json.loads(l)
        if e["kind"]=="start": cur={"fills":[],"ledgers":[]}; runs.append(cur)
        elif cur is not None and e["kind"]=="fill": cur["fills"].append(e)
        elif cur is not None and e["kind"]=="ledger": cur["ledgers"].append(e)
for i,r in enumerate(runs,1):
    if not r["fills"]: continue
    tl=r["fills"][-1]["t"] if i!=1 else r["fills"][-1]["t"]
    after=[L for L in r["ledgers"] if L["t"]>tl]
    if not after: print(i,"no ledger after fills"); continue
    L=after[0]
    tx=[f for f in r["fills"] if f["leg"]=="txflow"]; hl=[f for f in r["fills"] if f["leg"]!="txflow"]
    vw=lambda fs: sum(f["px"]*f["sz"] for f in fs)/sum(f["sz"] for f in fs)
    print(f"run{i} last fill {dt.datetime.fromtimestamp(tl,T):%m-%d %H:%M:%S} ledger +{(L['t']-tl)/60:.1f} min: pnl {L['pnl_usd']:+.3f} funding {L['funding_usd']:+.3f} mark-cost {L['pnl_usd']-L['funding_usd']:+.3f}  booked fees+legging {L['tx_fees']+L['legging_cost']:.3f}  vwap tx {vw(tx):.3f} hl {vw(hl):.3f} gap {(vw(hl)-vw(tx))/vw(tx)*1e4:+.1f} bps")
