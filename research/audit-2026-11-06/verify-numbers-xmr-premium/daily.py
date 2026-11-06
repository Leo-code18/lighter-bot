import json, sys, datetime as dt, statistics as st, math, random
S=sys.argv[1]
dy={}; li={}
for x in json.load(open(S+"/dydx_funding.json")):
    t=dt.datetime.fromisoformat(x["effectiveAt"].replace("Z","+00:00")).timestamp(); dy[int(round(t/3600))]=(float(x["rate"])*100,float(x["price"]))
for x in json.load(open(S+"/lighter_funding.json"))["fundings"]:
    li[int(round(int(x["timestamp"])/3600))]=(1 if x["direction"]=="long" else -1)*float(x["rate"])
h0=int(1793107657//3600)+1; h1=max(dy)
net=[(h, 1000*(dy[h][0]-li[h])/100) for h in range(h0,h1+1) if h in dy and h in li]  # $ per hour on $1000 notional
print("hours",len(net),"total $",round(sum(v for _,v in net),2),"mean $/day",round(24*st.mean(v for _,v in net),3))
days={}
for h,v in net: days.setdefault((h-h0)//24,[]).append(v)
ds=[sum(v) for k,v in sorted(days.items()) if len(v)==24]
print("full days",len(ds),[round(d,2) for d in ds])
m=st.mean(ds); sd=st.stdev(ds); n=len(ds)
print(f"daily mean {m:.2f} sd {sd:.2f} 95% t-CI [{m-2.262*sd/math.sqrt(n):.2f}, {m+2.262*sd/math.sqrt(n):.2f}] (t9=2.262 for n=10)" if n==10 else f"n={n} mean {m:.2f} sd {sd:.2f} se {sd/math.sqrt(n):.2f}")
# negative hours share
print("share of hours with net carry < 0:", round(sum(1 for _,v in net if v<0)/len(net),3))
