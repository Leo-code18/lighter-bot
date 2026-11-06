import json, glob, sys, datetime as dt
ROOT = "C:/Users/JensonRadjawali/Downloads/lighter-bot/logs/dn-paper-xmr/"
SGT = dt.timezone(dt.timedelta(hours=8))
def ts(t): return dt.datetime.fromtimestamp(t, SGT).strftime("%m-%d %H:%M:%S")
runs = []; cur = None
for f in sorted(glob.glob(ROOT + "dn-*.jsonl")):
    for line in open(f, encoding="utf-8"):
        try: d = json.loads(line)
        except ValueError: continue
        k = d.get("kind")
        if k == "start":
            cur = {"start": d["t"], "epochs": {}, "fund": {"txflow": 0.0, "hedge": 0.0}, "fund_n": 0, "fills": [], "last_t": d["t"], "skips": 0, "maxgap": (0, None)}
            runs.append(cur); continue
        if cur is None: continue
        gap = d["t"] - cur["last_t"]
        if gap > cur["maxgap"][0]: cur["maxgap"] = (gap, cur["last_t"])
        cur["last_t"] = d["t"]
        if k == "ledger":
            cur["epochs"][d["epoch"]] = d
        elif k == "epoch":
            cur["epochs"][d["epoch"]] = d   # final of that epoch
        elif k == "funding":
            cur["fund"][d["leg"]] += d["usd"]; cur["fund_n"] += 1
        elif k == "funding-skip":
            cur["skips"] += 1
        elif k == "fill":
            cur["fills"].append(d)
tot = {"pnl":0,"fund":0,"fees":0,"leg":0,"hours":0,"inmkt":0}
for i, r in enumerate(runs):
    eps = sorted(r["epochs"].items())
    pnl = sum(e["pnl_usd"] for _, e in eps)
    fund = sum(e["funding_tx"] + e["funding_hl"] for _, e in eps)
    fees = sum(e["tx_fees"] + e["hl_fees"] for _, e in eps)
    leg = sum(e["legging_cost"] for _, e in eps)
    hours = sum(e["hours"] for _, e in eps); inm = sum(e["hours_in_market"] for _, e in eps)
    mtm = pnl - fund + fees
    entry_fills = [f for f in r["fills"]]
    vol = sum(f["px"]*f["sz"] for f in entry_fills)
    print(f"run{i} start {ts(r['start'])} last {ts(r['last_t'])} wall_h {(r['last_t']-r['start'])/3600:.2f} ledger_h {hours:.2f} inmkt_h {inm:.2f} epochs {len(eps)} "
          f"pnl {pnl:+.2f} funding {fund:+.2f} (events tx {r['fund']['txflow']:+.2f} hl {r['fund']['hedge']:+.2f} n {r['fund_n']}) fees {fees:.2f} legging {leg:+.2f} mtm_resid {mtm:+.2f} fills {len(entry_fills)} vol {vol:.0f} skips {r['skips']} maxgap_h {r['maxgap'][0]/3600:.2f} at {ts(r['maxgap'][1]) if r['maxgap'][1] else '-'}")
    for e_, e in eps:
        print(f"    epoch {ts(e_)} pnl {e['pnl_usd']:+.3f} start_eq {e.get('start_equity')} fund_tx {e['funding_tx']:+.3f} fund_hl {e['funding_hl']:+.3f} fees {e['tx_fees']+e['hl_fees']:.3f} leg {e['legging_cost']:+.3f} hours {e['hours']:.2f} at {ts(e['t'])} kind {e['kind']}")
    if i >= 2:
        for k,v in (("pnl",pnl),("fund",fund),("fees",fees),("leg",leg),("hours",hours),("inmkt",inm)): tot[k]+=v
print("TOTAL runs 2..:", {k: round(v,3) for k,v in tot.items()})
