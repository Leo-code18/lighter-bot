import json, glob, datetime as dt, collections
D = "C:/Users/JensonRadjawali/Downloads/lighter-bot/logs/dn-paper-xmr/"
SGT = dt.timezone(dt.timedelta(hours=8))
def ts(t): return dt.datetime.fromtimestamp(t, SGT).strftime("%m-%d %H:%M:%S")
runs = []
cur = None
for f in sorted(glob.glob(D + "dn-*.jsonl")):
    for line in open(f, encoding="utf-8"):
        try: e = json.loads(line)
        except Exception: print("BAD", f); continue
        k = e["kind"]
        if k == "start":
            cur = dict(start=e["t"], epochs=[], last=None, fund=collections.Counter(), nfund=collections.Counter(),
                       fills=[], skip=[], flat=[], first_fund=None, last_fund=None, fund_hours=set(), vetoes=collections.Counter(), alerts=0, venue_down=0)
            runs.append(cur); continue
        if cur is None: continue
        if k == "ledger": cur["last"] = e
        elif k == "epoch": cur["epochs"].append(e)
        elif k == "funding":
            cur["fund"][e["leg"]] += e["usd"]; cur["nfund"][e["leg"]] += 1
            cur["fund_hours"].add(int(e["t"]//3600))
            cur["first_fund"] = cur["first_fund"] or e["t"]; cur["last_fund"] = e["t"]
        elif k == "fill": cur["fills"].append(e)
        elif k == "funding-skip": cur["skip"].append(e)
        elif k == "leg_flatten": cur["flat"].append(e)
        elif k == "veto": cur["vetoes"][e["reason"]] += 1
        elif k == "collateral_alert": cur["alerts"] += 1
        elif k == "venue_down": cur["venue_down"] += 1
tot = collections.Counter()
for i, r in enumerate(runs, 1):
    L = r["last"]; segs = r["epochs"] + [L]
    pnl = sum(s["pnl_usd"] for s in segs)
    # chained: last start_equity + pnl - 1534
    chained = L["start_equity"] + L["pnl_usd"] - 1534.0
    hours = sum(s["hours"] for s in segs); him = sum(s["hours_in_market"] for s in segs)
    ftx = sum(s["funding_tx"] for s in segs); fhl = sum(s["funding_hl"] for s in segs)
    fees = sum(s["tx_fees"] + s["hl_fees"] for s in segs); leg = sum(s["legging_cost"] for s in segs)
    fills_fee = sum(f["fee"] for f in r["fills"])
    vol_tx = sum(f["px"]*f["sz"] for f in r["fills"] if f["leg"]=="txflow")
    vol_hl = sum(f["px"]*f["sz"] for f in r["fills"] if f["leg"]!="txflow")
    resid = chained - (ftx + fhl) + fees + leg
    print(f"run{i} start {ts(r['start'])} lastledger {ts(L['t'])} wall {(L['t']-r['start'])/3600:.2f}h ledger_h {hours:.3f} in_mkt {him:.3f}")
    print(f"   pnl_sum {pnl:+.4f} chained {chained:+.4f} funding tx {ftx:+.4f} hl {fhl:+.4f} (events tx {r['fund']['txflow']:+.4f} n{r['nfund']['txflow']} hl {r['fund']['hedge']:+.4f} n{r['nfund']['hedge']}) fund_hours {len(r['fund_hours'])}")
    print(f"   fees {fees:.4f} (fills sum {fills_fee:.4f}, nfills {len(r['fills'])}) legging {leg:+.4f} entrycost {fees+leg:.4f} resid {resid:+.4f} voltx {vol_tx:.1f} volhl {vol_hl:.1f}")
    print(f"   skips {len(r['skip'])} flat {[(round(x['adverse_bps'],1)) for x in r['flat']]} vetoes {dict(r['vetoes'])} alerts {r['alerts']} venue_down {r['venue_down']} worstliq_tx {[s['worst_liq_tx'] for s in segs]}")
    for k,v in dict(pnl=chained, hours=hours, ftx=ftx, fhl=fhl, fees=fees, leg=leg, nfills=len(r['fills']), nfund=r['nfund']['txflow']+r['nfund']['hedge'], fh=len(r['fund_hours'])).items():
        tot[k] += v
        if i >= 3: tot["d_"+k] += v
print("ALL", {k: round(v,4) for k,v in tot.items()})
