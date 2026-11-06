import json, sys, glob, os, datetime as dt
UNTIL = dt.datetime(2026,10,30,1,45,10,tzinfo=dt.timezone(dt.timedelta(hours=8))).timestamp()
base = sys.argv[1]
F = ("tx_volume","hl_volume","tx_fees","hl_fees","funding_tx","funding_hl","legging_cost","maker_hedge_usd","taker_hedge_usd","delever_cost_usd","hours","hours_in_market","forced_flattens","tx_fills","hl_fills","pnl_usd","cost_usd","oi_usd_h")
print("run | segs | " + " | ".join(F) + " | mark=pnl-(fund-fees-leg)")
for d in sorted(glob.glob(os.path.join(base, "*"))):
    if not os.path.isdir(d) or "basis" in d: continue
    segs=[{}]; started=False
    for f in sorted(glob.glob(os.path.join(d,"dn-*.jsonl"))):
        for line in open(f,encoding="utf-8",errors="replace"):
            try: r=json.loads(line)
            except ValueError: continue
            if float(r.get("t") or 0)>UNTIL: continue
            k=r.get("kind")
            if k=="start":
                if started and segs[-1]: segs.append({})
                started=True
            elif k in ("ledger","epoch") and r.get("epoch") is not None:
                segs[-1][r["epoch"]]=r
    tot={x:0.0 for x in F}
    for s in segs:
        for e,r in s.items():
            for x in F: tot[x]+=float(r.get(x) or 0)
    fund=tot["funding_tx"]+tot["funding_hl"]; fees=tot["tx_fees"]+tot["hl_fees"]; leg=tot["legging_cost"]
    mark=tot["pnl_usd"]-(fund-fees-leg)
    print(os.path.basename(d), len(segs), " ".join(f"{x}={tot[x]:.4f}" for x in F), f"fund={fund:.4f} fees={fees:.4f} mark={mark:.4f} bps_cost={(fees+leg)/tot['tx_volume']*1e4 if tot['tx_volume'] else 0:.2f} leg_bps={leg/tot['tx_volume']*1e4 if tot['tx_volume'] else 0:.2f} taker_share={tot['taker_hedge_usd']/max(1e-9,tot['taker_hedge_usd']+tot['maker_hedge_usd']):.2f}", sep=" | ")
