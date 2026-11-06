import csv,sys
from datetime import datetime,timezone
D='C:/Users/JensonRadjawali/Downloads/lighter-bot/research/data/funding/'
want={('lighter','ETH'),('extended','BTC'),('extended','ETH')}
ser={}
for v in ('lighter','extended'):
    with open(D+v+'.csv',newline='') as fh:
        for r in csv.DictReader(fh):
            if (v,r['coin']) in want and r['interval_h']=='1':
                ser.setdefault((v,r['coin']),{})[int(r['ts_ms'])//1000]=float(r['rate_1h'])
f=lambda t: datetime.fromtimestamp(t,timezone.utc).strftime('%Y-%m-%d %H:%M')
start=int(datetime(2026,4,29,tzinfo=timezone.utc).timestamp())
for k,d in ser.items():
    ts=sorted(d); xs=[(t,d[t]) for t in ts if t>=start]
    print(k,'all n',len(ts),f(ts[0]),f(ts[-1]),'| window n',len(xs),f(xs[0][0]),f(xs[-1][0]))
    vals=[x for _,x in xs]; n=len(vals)
    mean=sum(vals)/n*8760*100
    neg=sum(1 for x in vals if x<0)/n*100
    # rolling 30d (720h) by index
    roll=[]; s=sum(vals[:720])
    for i in range(720,n+1):
        roll.append(s/720*8760*100)
        if i<n: s+=vals[i]-vals[i-720]
    # monthly (calendar)
    mon={}
    for t,x in xs: mon.setdefault(f(t)[:7],[]).append(x)
    # max dd of cum
    c=0;pk=0;dd=0
    for x in vals:
        c+=x; pk=max(pk,c); dd=max(dd,pk-c)
    print('  mean %APR',round(mean,3),'neg hours %',round(neg,1),'worst roll30',round(min(roll),2),'n windows',len(roll),'neg windows',sum(1 for r in roll if r<0),'maxDD cum % notional',round(dd*100,4))
    print('  monthly',{m:(round(sum(v)/len(v)*8760*100,2),len(v)) for m,v in mon.items()})
    # 7d rolling
    r7=[];s=sum(vals[:168])
    for i in range(168,n+1):
        r7.append(s/168*8760*100)
        if i<n: s+=vals[i]-vals[i-168]
    print('  worst 7d',round(min(r7),2),'neg 7d windows',sum(1 for r in r7 if r<0),'of',len(r7))
