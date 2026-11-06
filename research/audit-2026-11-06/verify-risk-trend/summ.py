import json, glob, collections, datetime as dt, statistics as st
D="C:/Users/JensonRadjawali/Downloads/lighter-bot/logs/trend-paper/"
rows=[]
for f in sorted(glob.glob(D+"trend-*.jsonl")):
    for line in open(f):
        rows.append(json.loads(line))
sgt=lambda t: dt.datetime.utcfromtimestamp(t+8*3600).strftime("%m-%d %H:%M:%S")
print("rows",len(rows),"first",sgt(rows[0]["t"]),"last",sgt(rows[-1]["t"]), "hours",(rows[-1]["t"]-rows[0]["t"])/3600)
print(collections.Counter(r["kind"] for r in rows))
fills=[r for r in rows if r["kind"]=="fill"]
for r in fills:
    print(sgt(r["t"]),r["menu"],r["sym"],r["side"],r["usd"],"mid",r["slip_mid_bps"],"open",r["slip_open_bps"],"delay",r["delay_s"],"lv",r["levels"],"bm",r["below_min"],"short",r["depth_short"])
for m in ("1d","4h"):
    fm=[r for r in fills if r["menu"]==m]
    print(m,"n",len(fm),"usd",sum(r["usd"] for r in fm))
near=[r for r in fills if r["delay_s"]<600]
so=[r["slip_open_bps"] for r in near]
print("near-open n",len(near),"median",st.median(so),"mean",st.mean(so),"usdw",sum(r["slip_open_bps"]*r["usd"] for r in near)/sum(r["usd"] for r in near))
fund=[r for r in rows if r["kind"]=="funding"]
rates=collections.Counter(round(r["rate"],8) for r in fund)
print("funding rates",rates.most_common(8))
for m in ("1d","4h"): print(m,"funding paid",sum(r["paid"] for r in fund if r["menu"]==m))
eqs=[r for r in rows if r["kind"]=="equity"]
print("last equity",sgt(eqs[-1]["t"]),json.dumps(eqs[-1]["books"]))
mx={"1d":0,"4h":0}
for r in eqs:
    for m,b in r["books"].items():
        g=sum(abs(v) for v in b["net_weight"].values()); mx[m]=max(mx[m],g)
print("max gross net weight",mx)
mr=[r for r in rows if r["kind"]=="mem_resume"]
print("mem resumes",len(mr),"sum s",sum(r["paused_s"] for r in mr),"max",max(r["paused_s"] for r in mr))
mp=[r for r in rows if r["kind"]=="mem_pause"]; print("min avail at pause",min(r["avail_mb"] for r in mp))
for r in rows:
    if r["kind"] in("start","stop","error","missed_bars","stale_bar","candle_revised","report"): print(sgt(r["t"]),r)
rb=[r for r in rows if r["kind"]=="rebalance"]
for r in rb: print("RB",sgt(r["t"]),r["menu"],r["bar"],r["equity"],{a:round(v,3) for a,v in r["net_weight"].items()},r["delay_s"])
s=json.load(open(D+"state.json"))
for m,b in s["books"].items():
    print(m,{k:b[k] for k in ("capital0","last_bar","peak","mdd","funding_paid","slip_paid_mid","traded_usd","fills","below_min","missed_bars","stale_bars")})
print("state",{k:s[k] for k in ("started","last_snapshot_h","last_report_week","mem_pause_s")}, sgt(s["started"]))
print("mids",s["mids"])
