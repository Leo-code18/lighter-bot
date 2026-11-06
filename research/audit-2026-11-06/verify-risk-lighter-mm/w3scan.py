import json, sys, collections, datetime as dt
base = "C:/Users/JensonRadjawali/Downloads/lighter-bot/logs/paper-mainnet-litspot12dlat/"
for eng in sys.argv[1].split(","):
  for d in sys.argv[2].split(","):
    fn = f"{base}{eng}-{d}.jsonl"
    kinds = collections.Counter(); first=last=None; halts=collections.Counter(); veto_first=None; veto_last=None
    stat_samples=[]; ops=collections.Counter(); fills=0; guards=collections.Counter(); unwind_ops=collections.Counter()
    with open(fn) as f:
        for line in f:
            try: r=json.loads(line)
            except: continue
            k=r.get("kind"); kinds[k]+=1
            if k=="fill": fills+=1
            if k=="op":
                ops[(r.get("what"), r.get("detail")[:30] if r.get("detail") else None)]+=1
            if k=="guard":
                for g in r.get("reasons",[]): guards[g]+=1
            if k=="status":
                if first is None: first=r
                last=r
                if r.get("halted"): halts[r["halted"][:40]]+=1
                if len(stat_samples)<1 or r["t"]-stat_samples[-1]["t"]>3*3600:
                    stat_samples.append(r)
    print("=== ",eng,d,"kinds",dict(kinds))
    print(" ops",dict(ops.most_common(12)))
    print(" guards",dict(guards))
    print(" halts",dict(halts))
    for s in stat_samples+[last]:
        print("  ", dt.datetime.utcfromtimestamp(s["t"]).strftime("%m-%d %H:%M"), "halt",s.get("halted"), "inv",s.get("inv_usd"),"fills",s.get("fills"),"pnl",s.get("pnl_net"),"day",s.get("day_pnl"),"vet",s.get("vetoes"),"g",s.get("guards"))
