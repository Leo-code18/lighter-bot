import json,time,urllib.request,urllib.parse,sys
out=sys.argv[1]
now=int(time.time())
def get(base,path,q):
    u=base+path+'?'+urllib.parse.urlencode(q)
    req=urllib.request.Request(u,headers={'User-Agent':'Mozilla/5.0','Accept':'application/json'})
    with urllib.request.urlopen(req,timeout=30) as r: return json.loads(r.read())
L='https://mainnet.zklighter.elliot.ai'; E='https://api.starknet.extended.exchange'
start=now-32*86400
res={'now':now}
r=get(L,'/api/v1/fundings',{'market_id':0,'resolution':'1h','start_timestamp':start,'end_timestamp':now,'count_back':800})
res['lighter_ETH']=r.get('fundings')
for m in ('BTC-USD','ETH-USD'):
    rows=[];end=now*1000
    for _ in range(2):
        rr=get(E,f'/api/v1/info/{m}/funding',{'startTime':start*1000,'endTime':end,'limit':1000}).get('data') or []
        rows+=rr
        if not rr: break
        first=min(int(x['T']) for x in rr)
        if first<=start*1000: break
        end=first-1
    res['extended_'+m]=rows
json.dump(res,open(out,'w'))
print({k:(len(v) if isinstance(v,list) else v) for k,v in res.items()})
print(res['lighter_ETH'][:2], res['extended_BTC-USD'][:2])
