import json
d=json.load(open("C:/Users/JensonRadjawali/Downloads/lighter-bot/backtest-data/trend/expected-bands.json"))
for k,v in d.items():
    if not isinstance(v,dict): print(k,v); continue
    b=v.get("book",{}); print(k,{x:round(b[x],2) for x in ("ret_month_mean_pct","ret_month_geo_pct","usd_month_on_2k","sharpe","mdd_pct","worst_month_pct","total_ret_pct","months") if x in b}, "turn",round(v.get("turnover_x_per_month",0),2))
    if "last24" in v: l=v["last24"]; print("  last24",{x:round(l[x],2) for x in ("ret_month_mean_pct","ret_month_geo_pct","usd_month_on_2k","sharpe","mdd_pct")})
    if "bands" in v and "12" in v["bands"]: print("  b12",v["bands"]["12"])
