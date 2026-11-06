"""Stream LIT/USDC paper logs; per-snapshot LPP share (same method as tools/lit_report.py lpp_shares). Read-only."""
import json, math, sys, glob, os, statistics, datetime
KS=(0.02,0.05,0.1,0.2)
root=sys.argv[1]; engs=sys.argv[2].split(',')
for eng in engs:
    files=sorted(glob.glob(os.path.join(root,f"{eng}-2026*.jsonl")))
    n=0; up=[0,0]; sh={k:[0.0,0.0] for k in KS}; dist=[]; t0=t1=None; mids=[]
    for fp in files:
        with open(fp,encoding='utf-8') as f:
            for line in f:
                if '"lpp_snap"' not in line: continue
                s=json.loads(line)
                if s.get('kind')!='lpp_snap' or not s['bids'] or not s['asks']: continue
                n+=1; t0=t0 or s['t']; t1=s['t']
                if n%200==0: mids.append((s['bids'][0][0]+s['asks'][0][0])/2)
                for levels,is_ask in ((s['bids'],False),(s['asks'],True)):
                    ours=[(p,q) for a,p,q in s['ours'] if a==is_ask]
                    touch=levels[0][0]
                    if ours:
                        touch=min([touch]+[p for p,_ in ours]) if is_ask else max([touch]+[p for p,_ in ours])
                        up[1 if is_ask else 0]+=1
                        if len(dist)<200000: dist+=[abs(p-touch)/touch*1e4 for p,_ in ours]
                    for k in KS:
                        w=lambda p,q: p*q*math.exp(-k*abs(p-touch)/touch*1e4)
                        wo=sum(w(p,q) for p,q in ours); wb=sum(w(p,q) for p,q in levels)
                        sh[k][1 if is_ask else 0]+= wo/(wo+wb) if wo+wb>0 else 0
    N=max(1,n)
    out={"eng":eng,"files":len(files),"snaps":n,
         "first_utc":datetime.datetime.fromtimestamp(t0,datetime.UTC).isoformat() if t0 else None,
         "last_utc":datetime.datetime.fromtimestamp(t1,datetime.UTC).isoformat() if t1 else None,
         "up_bid":up[0]/N,"up_ask":up[1]/N,"dist_med_bps":statistics.median(dist) if dist else None,
         "share":{str(k):[(b/N),(a/N)] for k,(b,a) in sh.items()},
         "lit_week_at_pool_814.81":{str(k):814.81*0.5*(b/N+a/N) for k,(b,a) in sh.items()},
         "mid_first_last":[mids[0],mids[-1]] if mids else None}
    print(json.dumps(out)); sys.stdout.flush()
