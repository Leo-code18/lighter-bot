import json, sys, glob, datetime as dt, os
base = "C:/Users/JensonRadjawali/Downloads/lighter-bot/logs/paper-mainnet-litspot12dlat/"
def ts(t): return dt.datetime.fromtimestamp(t, dt.timezone.utc).strftime("%m-%d %H:%M")
for eng in sys.argv[1].split(","):
    files = sorted(glob.glob(base+eng+"-2026*.jsonl"))
    prev=None; at_split=None; ioc_n=0; ioc_usd=0; fees_maker=0; fills=0; maxeq=-1e9; mdd=0; halts=0
    print("==",eng)
    for fn in files:
        last=None
        with open(fn) as f:
            for line in f:
                if '"status"' not in line and '"fill"' not in line: continue
                r=json.loads(line)
                if r.get("kind")=="fill":
                    fills+=1
                    if r.get("tag") in ("unwind","flatten") or r.get("taker"):
                        ioc_n+=1; ioc_usd+=abs(r.get("px",0)*r.get("size",0))
                    continue
                if r.get("kind")!="status": continue
                p=r.get("pnl_net")
                if p is None: continue
                if at_split is None and r["t"]>=1793167175: at_split=(ts(r["t"]),p)
                maxeq=max(maxeq,p); mdd=max(mdd,maxeq-p)
                last=r
        print(os.path.basename(fn), ts(last["t"]), "pnl_net",last.get("pnl_net"),"realized",last.get("realized"),"fees",last.get("fees"),"inv",last.get("inv_usd"),"fills",last.get("fills"))
    print(" at 28Oct05:59Z",at_split," mdd",round(mdd,3)," ioc fills",ioc_n, round(ioc_usd,1), "fills",fills)
