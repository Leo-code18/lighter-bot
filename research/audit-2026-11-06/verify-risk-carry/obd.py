import json, urllib.request, time
u="https://mainnet.zklighter.elliot.ai/api/v1/orderBookDetails"
d=json.load(urllib.request.urlopen(urllib.request.Request(u,headers={"User-Agent":"Mozilla/5.0"}),timeout=20))
out={"t":time.time()}
for k in ("order_book_details","spot_order_book_details"):
    for x in d.get(k) or []:
        if x.get("symbol") in ("ETH","ETH/USDC","WETH/USDC") or x.get("market_id") in (0,2048):
            out[k+":"+str(x.get("market_id"))]={kk:x.get(kk) for kk in ("symbol","market_id","status","last_trade_price","taker_fee","maker_fee","min_initial_margin_fraction","maintenance_margin_fraction","closeout_margin_fraction","default_initial_margin_fraction","open_interest","daily_quote_token_volume","market_type")}
json.dump(out,open(__file__.replace("obd.py","obd.json"),"w"),indent=1)
print(json.dumps(out,indent=1))
