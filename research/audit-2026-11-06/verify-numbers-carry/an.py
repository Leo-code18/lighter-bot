import json,sys
from datetime import datetime,timezone
d=json.load(open(sys.argv[1]))
f=lambda t: datetime.fromtimestamp(t,timezone.utc).strftime('%Y-%m-%d %H:%M')
ser={}
ser['lighter ETH']=sorted({int(x['timestamp']):(1 if x['direction']=='long' else -1)*float(x['rate'])/100 for x in d['lighter_ETH']}.items())
for m,n in (('BTC-USD','extended BTC'),('ETH-USD','extended ETH')):
    ser[n]=sorted({(int(x['T'])//1000//3600)*3600:float(x['f']) for x in d['extended_'+m]}.items())
MON=1793952313; START=1793080568
print('baseline since',f(START),'monitor last',f(MON))
T_END=int(datetime(2026,11,6,8,0,tzinfo=timezone.utc).timestamp())
for n,rows in ser.items():
    print('==',n,'n',len(rows),f(rows[0][0]),'->',f(rows[-1][0]))
    # monitor reproduce
    for days in (7,30,1):
        xs=[r for t,r in rows if MON-days*86400<t<=MON]
        print(f'  monitor {days}d: apr {100*8760*sum(xs)/len(xs):.3f} n {len(xs)} neg% {100*sum(1 for x in xs if x<0)/len(xs):.2f}')
    xs=[r for t,r in rows if START<t<=T_END]
    print(f'  since 27Oct: n {len(xs)} apr {100*8760*sum(xs)/len(xs):.3f} neg% {100*sum(1 for x in xs if x<0)/len(xs):.1f} cum% {100*sum(xs):.4f}  $/day on 1818: {1818*sum(xs)/(len(xs)/24):.3f}  on 455: {455*sum(xs)/(len(xs)/24):.3f}')
    # last 30d window = 720 h ending T_END
    w=[(t,r) for t,r in rows if T_END-720*3600<t<=T_END]
    vals=[r for _,r in w]
    print('  30d window',f(w[0][0]),'->',f(w[-1][0]),'n',len(w))
    day={}
    for t,r in w: day.setdefault(f(t)[:10],[]).append(r)
    print('  neg days',[k for k,v in day.items() if sum(v)<0], {k:len(v) for k,v in day.items() if sum(v)<0})
    # longest neg run
    best=(0,0,None);cur=0;cs=0;st=None
    for t,r in w:
        if r<0:
            if cur==0: st=t;cs=0
            cur+=1;cs+=r
            if cur>best[0]: best=(cur,cs,st)
        else: cur=0
    print(f'  longest neg run {best[0]} h start {f(best[2]) if best[2] else None} cost {100*best[1]:.4f}% notional')
    def roll(k):
        out=[];s=sum(vals[:k])
        for i in range(k,len(vals)+1):
            out.append((s/k*8760*100,w[i-1][0]))
            if i<len(vals): s+=vals[i]-vals[i-k]
        return out
    for k in (24,72,168):
        r=roll(k); mn=min(r)
        print(f'  roll {k}h: worst {mn[0]:.2f} ending {f(mn[1])}, neg windows {sum(1 for a,_ in r if a<0)} of {len(r)}')
    c=pk=dd=0
    for x in vals:
        c+=x;pk=max(pk,c);dd=max(dd,pk-c)
    print(f'  maxDD cum {100*dd:.4f}% notional = ${1818*dd:.2f} on 1818; 30d apr {100*8760*sum(vals)/len(vals):.3f}')
