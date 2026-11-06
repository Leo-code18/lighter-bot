import json, urllib.request, urllib.parse, sys, time, datetime as dt
OUT = sys.argv[1]
H = {"User-Agent": "audit-readonly/1"}
def get(url):
    req = urllib.request.Request(url, headers=H)
    with urllib.request.urlopen(req, timeout=30) as r: return json.loads(r.read())
rows = []; before = None
since = 1793086608 - 3600
for _ in range(4):
    p = {"limit": 100}
    if before: p["effectiveBeforeOrAt"] = before
    d = get("https://indexer.dydx.trade/v4/historicalFunding/XMR-USD?" + urllib.parse.urlencode(p))
    r = d.get("historicalFunding") or []
    if not r: break
    rows += r
    ts = [dt.datetime.fromisoformat(x["effectiveAt"].replace("Z","+00:00")).timestamp() for x in r]
    if min(ts) <= since: break
    before = dt.datetime.fromtimestamp(min(ts)-0.001, dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3]+"Z"
json.dump(rows, open(OUT+"/dydx_funding.json","w"))
now = int(time.time())
q = {"market_id": 77, "resolution": "1h", "start_timestamp": since, "end_timestamp": now, "count_back": 300}
d = get("https://mainnet.zklighter.elliot.ai/api/v1/fundings?" + urllib.parse.urlencode(q))
json.dump(d, open(OUT+"/lighter_funding.json","w"))
print(len(rows), len(d.get("fundings") or []))
