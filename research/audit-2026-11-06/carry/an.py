import json,sys
from datetime import datetime,timezone
d=json.load(open(sys.argv[1])); now=d["fetched"]
f=lambda t: datetime.fromtimestamp(t,timezone.utc).strftime('%m-%d %H:%M')
T0=1793080568  # monitor first pass 27 Oct 05:56 UTC
last=1793952000
def stats(xs):
    if not xs: return None
    n=len(xs); return dict(n=n, apr=100*8760*sum(xs)/n, neg=100*sum(x<0 for x in xs)/n, cum_pct=100*sum(xs))
for k in ("lighter ETH","extended BTC","extended ETH","lighter BTC"):
    rows=d[k]
    win={ "since27Oct":[r for t,r in rows if t>T0 and t<=last],
          "7d":[r for t,r in rows if t>last-7*86400],
          "30d":[r for t,r in rows if t>last-30*86400]}
    print(k, {w:{a:round(b,3) for a,b in stats(v).items()} for w,v in win.items()})
    xs=[(t,r) for t,r in rows if t>last-30*86400]
    # longest negative run (hours) and its cost
    best=(0,0,0,0);cur=[];
    for t,r in xs:
        if r<0: cur.append((t,r))
        else:
            if len(cur)>best[0]: best=(len(cur),cur[0][0],cur[-1][0],sum(x for _,x in cur))
            cur=[]
    if len(cur)>best[0]: best=(len(cur),cur[0][0],cur[-1][0],sum(x for _,x in cur))
    print('  longest neg run 30d: %d h %s..%s sum %.4f%% of notional'%(best[0],f(best[1]) if best[1] else '-',f(best[2]) if best[2] else '-',100*best[3]))
    # daily (UTC) sums
    days={}
    for t,r in xs: days.setdefault(t//86400,[]).append(r)
    dd=[(k2,sum(v),len(v)) for k2,v in sorted(days.items())]
    negd=[(datetime.fromtimestamp(k2*86400,timezone.utc).strftime('%m-%d'),round(100*8760*s/n,1)) for k2,s,n in dd if s<0]
    print('  days(UTC) in 30d:',len(dd),'negative days:',len(negd),negd)
    # rolling 24h and 72h min APR
    rs=[r for _,r in xs]
    for w in (24,72,168):
        m=min((sum(rs[i:i+w])/w*8760*100,i) for i in range(len(rs)-w+1))
        print(f'  worst rolling {w}h APR {m[0]:.2f}% ending {f(xs[m[1]+w-1][0])}; windows<0: {sum(1 for i in range(len(rs)-w+1) if sum(rs[i:i+w])<0)} of {len(rs)-w+1}')
    # max drawdown of cum funding (fraction of notional)
    c=0;pk=0;mdd=0
    for r in rs:
        c+=r;pk=max(pk,c);mdd=max(mdd,pk-c)
    print('  max drawdown cum funding 30d: %.4f%% of notional'%(100*mdd))
