import json, sys, datetime as dt
base = "C:/Users/JensonRadjawali/Downloads/lighter-bot/logs/paper-mainnet-litspot12dlat/"
PRINTV=False
def ts(t): return dt.datetime.fromtimestamp(t, dt.timezone.utc).strftime("%m-%d %H:%M:%S")
for d in sys.argv[2].split(","):
    fn=f"{base}{sys.argv[1]}-{d}.jsonl"
    prev=None; buf=[]; shown=0; n=0
    with open(fn) as f:
        for line in f:
            r=json.loads(line); n+=1
            if r.get("kind") in ("op","veto","volguard") and d!="20261029" and (r.get("kind")!="veto" or n<60000) and PRINTV:
                print(" ", ts(r["t"]), r.get("kind"), {k:r.get(k) for k in ("what","px","size","side","detail","reason","state","why") if k in r})
            if r.get("kind")!="status": continue
            if prev is not None and bool(prev.get("halted"))!=bool(r.get("halted")) and shown<3:
                shown+=1
                for s in buf[-4:]+[r]:
                    print(d, ts(s["t"]), "halt", (s.get("halted") or "")[:30], "eq",s.get("equity"),"day",s.get("day_pnl"),"inv",s.get("inv_usd"),"g",s.get("guards"))
            if prev is not None and r["t"]-prev["t"]>120:
                print(d, "GAP", ts(prev["t"]), "->", ts(r["t"]), round((r["t"]-prev["t"])/3600,2),"h eq",prev.get("equity"),"->",r.get("equity"))
            buf.append(r); buf=buf[-5:]; prev=r
