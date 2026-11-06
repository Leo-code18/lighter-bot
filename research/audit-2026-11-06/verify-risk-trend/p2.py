import json,glob,datetime as dt
D="C:/Users/JensonRadjawali/Downloads/lighter-bot/logs/trend-paper/"
rows=[json.loads(l) for f in sorted(glob.glob(D+"trend-*.jsonl")) for l in open(f)]
s=lambda t: dt.datetime.fromtimestamp(t,dt.timezone(dt.timedelta(hours=8))).strftime("%m-%d %H:%M:%S")
mp=[r for r in rows if r["kind"]=="mem_pause"]; mr=[r for r in rows if r["kind"]=="mem_resume"]
a=min(mp,key=lambda r:r["avail_mb"]); print("min pause avail",a["avail_mb"],s(a["t"]))
b=max(mr,key=lambda r:r["paused_s"]); print("longest",b["paused_s"],"resumed",s(b["t"]),"began",s(b["t"]-b["paused_s"]))
print("min resume avail",min(r["avail_mb"] for r in mr))
print("last 5", [(s(r["t"]),r["kind"]) for r in rows[-5:]])
