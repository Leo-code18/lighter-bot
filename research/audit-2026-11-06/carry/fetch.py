import json,urllib.request,urllib.parse,time,sys
out=sys.argv[1]
now=int(time.time()); start=now-31*86400
def get(base,path,p):
    u=base+path+"?"+urllib.parse.urlencode(p)
    with urllib.request.urlopen(urllib.request.Request(u,headers={"User-Agent":"lbot-public"}),timeout=20) as r: return json.loads(r.read().decode())
L="https://mainnet.zklighter.elliot.ai"; E="https://api.starknet.extended.exchange"
res={"fetched":now}
for a,m in (("ETH",0),("BTC",1)):
    r=get(L,"/api/v1/fundings",{"market_id":m,"resolution":"1h","start_timestamp":start,"end_timestamp":now,"count_back":750})
    res[f"lighter {a}"]=sorted({int(x["timestamp"]):(1.0 if x.get("direction")=="long" else -1.0)*float(x["rate"])/100 for x in r.get("fundings") or []}.items())
for a,m in (("ETH","ETH-USD"),("BTC","BTC-USD")):
    r=get(E,f"/api/v1/info/{m}/funding",{"startTime":start*1000,"endTime":now*1000,"limit":1000})
    res[f"extended {a}"]=sorted({(int(x["T"])//1000//3600)*3600:float(x["f"]) for x in r.get("data") or []}.items())
json.dump(res,open(out,"w"))
for k,v in res.items():
    if k!="fetched": print(k,len(v),v[0][0] if v else None,v[-1][0] if v else None)
