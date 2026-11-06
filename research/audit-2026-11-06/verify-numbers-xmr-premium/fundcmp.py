import json, glob, datetime as dt, sys
S = sys.argv[1]; D = "C:/Users/JensonRadjawali/Downloads/lighter-bot/logs/dn-paper-xmr/"
dy = {}
for x in json.load(open(S+"/dydx_funding.json")):
    t = dt.datetime.fromisoformat(x["effectiveAt"].replace("Z","+00:00")).timestamp()
    dy[int(round(t/3600))] = (float(x["rate"])*100, float(x["price"]))
li = {}
for x in json.load(open(S+"/lighter_funding.json"))["fundings"]:
    li[int(round(int(x["timestamp"])/3600))] = (1 if x["direction"]=="long" else -1)*float(x["rate"])
paper = {}  # hour -> {leg: (units, rate, usd)}
starts=[]
for f in sorted(glob.glob(D+"dn-*.jsonl")):
    for line in open(f, encoding="utf-8"):
        e = json.loads(line)
        if e["kind"]=="start": starts.append(e["t"])
        if e["kind"]=="funding" and e["t"] >= 1793107657:
            h = int(round(e["t"]/3600))
            paper.setdefault(h, {})[e["leg"]] = (e["units"], e["rate_pct_h"], e["usd"])
# paper vs settled on same hours
pt = ps = ht = hs = 0.0; n=0; miss=0; diffs=[]
for h, legs in sorted(paper.items()):
    if "txflow" in legs:
        u, r, usd = legs["txflow"]
        if h in dy:
            sr, px = dy[h]; s_usd = -u*px*sr/100
            pt += usd; ps += s_usd; n += 1; diffs.append(usd - s_usd)
        else: miss += 1
    if "hedge" in legs:
        u, r, usd = legs["hedge"]
        if h in li and h in dy:
            s_usd = -u*dy[h][1]*li[h]/100
            ht += usd; hs += s_usd
print(f"dYdX paper-booked {pt:+.3f} vs settled-rate {ps:+.3f} on {n} common hours (missing {miss}); Lighter paper {ht:+.3f} vs settled {hs:+.3f}")
# live-equivalent continuous hold from run3 start to last data hour, 1.68 units
h0 = int(1793107657//3600)+1; h1 = max(dy)
units = 1.68
tx = sum(units*dy[h][1]*dy[h][0]/100 for h in range(h0, h1+1) if h in dy)
hl = sum(-units*dy[h][1]*li[h]/100 for h in range(h0, h1+1) if h in li and h in dy)
nh = sum(1 for h in range(h0,h1+1) if h in dy)
print(f"continuous hold {h1-h0+1} h ({nh} with dYdX rows): dYdX {tx:+.2f} Lighter {hl:+.2f} net {tx+hl:+.2f}")
# funding missed during non-paper hours
miss_h = [h for h in range(h0,h1+1) if h not in paper]
mtx = sum(units*dy[h][1]*dy[h][0]/100 for h in miss_h if h in dy)
mhl = sum(-units*dy[h][1]*li[h]/100 for h in miss_h if h in li and h in dy)
print(f"hours with no paper funding: {len(miss_h)}; settled funding those hours net {mtx+mhl:+.2f} (dYdX {mtx:+.2f}, Lighter {mhl:+.2f})")
# sleep window 3 Nov 20:48 -> 5 Nov 12:29 SGT
a = int(dt.datetime(2026,11,3,12,48,tzinfo=dt.timezone.utc).timestamp()//3600)+1; b=int(dt.datetime(2026,11,5,4,29,tzinfo=dt.timezone.utc).timestamp()//3600)
stx = sum(units*dy[h][1]*dy[h][0]/100 for h in range(a,b+1) if h in dy); shl = sum(-units*dy[h][1]*li[h]/100 for h in range(a,b+1) if h in li and h in dy)
print(f"40h sleep window {b-a+1} h: net {stx+shl:+.2f}")
# recent carry: last 7 days and last 3 days settled spread %/h and APR
for days in (3,7,10):
    hs_ = [h for h in range(h1-24*days+1, h1+1) if h in dy and h in li]
    c = sum(dy[h][0]-li[h] for h in hs_)/len(hs_)
    print(f"last {days}d mean (dYdX - Lighter) {c:.5f} %/h = {c*8760:.1f}% APR, n={len(hs_)}")
print("last dydx hour", dt.datetime.fromtimestamp(h1*3600, dt.timezone.utc))
