import json,collections,sys,datetime
D='C:/Users/JensonRadjawali/Downloads/lighter-bot/logs/paper-txflow/'
allmo={1:[],5:[],30:[]}
for v in ['tx_w3','tx_w5','tx_w3_all_g1','tx_w5_all_g1','tx_w8_all_g1']:
    fills=[];mo=collections.defaultdict(list);start=stop=None;last=None;first_active=None
    pos=collections.Counter();cash=0;fees=0;vol=0
    for l in open(D+f'{v}-20261025.jsonl',encoding='utf8'):
        d=json.loads(l);k=d['kind']
        if k=='start':start=d
        elif k=='stop':stop=d
        elif k=='status':last=d
        elif k=='fill':
            fills.append(d);s=1 if d['side']=='buy' else -1
            pos[d['sym']]+=s*d['size'];cash-=s*d['px']*d['size'];fees+=d['fee'];vol+=d['usd']
        elif k=='markout':mo[d['h']].append(d['bps'])
    T=stop['t']-start['t'];h=T/3600
    invsum=sum(stop['inv_usd'].values())
    pnl_recon=cash-fees+invsum
    print(f"== {v}: start {datetime.datetime.utcfromtimestamp(start['t'])} stop {datetime.datetime.utcfromtimestamp(stop['t'])} UTC  h={h:.4f} uptime_s={stop['uptime_s']}")
    print(f"  fills={len(fills)} buys={sum(f['side']=='buy' for f in fills)} vol={vol:.2f} fees={fees:.4f} (={fees/vol*1e4 if vol else 0:.3f} bps) maker_all={all(f['maker'] for f in fills)}")
    print(f"  stop: pnl_net={stop.get('pnl_net')} realized={stop.get('realized')} fees={stop.get('fees')} inv_usd={stop['inv_usd']} pos={dict(pos)}")
    print(f"  recon pnl (cash-fees+inv_usd at stop)={pnl_recon:.4f}; gross before fees={pnl_recon+fees:.4f}")
    pnl=stop['pnl_net']
    print(f"  per day net={pnl*24/h:.3f} gross={(pnl+fees)*24/h:.3f} fees/day={fees*24/h:.3f} vol/day={vol*24/h:.0f} per month(30d) net={pnl*24/h*30:.1f}")
    if fills: print(f"  mean edge_bps={sum(f['edge_bps'] for f in fills)/len(fills):.3f}")
    for hh in (1,5,30):
        x=mo[hh]; allmo[hh]+= [(v,b) for b in x]
        if x: print(f"  markout {hh}s n={len(x)} mean={sum(x)/len(x):.3f}")
    print(f"  ops={stop['sent']} modifies/min={stop['sent']['modify']/(T/60):.1f} up_pct={stop['up_pct']}")
    print("  fills by sym",collections.Counter(f['sym'] for f in fills))
for hh in (1,5,30):
    x=[b for _,b in allmo[hh]]
    import statistics as st
    m=sum(x)/len(x);sd=st.stdev(x);se=sd/len(x)**.5
    print(f"POOLED {hh}s n={len(x)} mean={m:.3f} sd={sd:.3f} se={se:.3f} 95%CI=[{m-1.96*se:.2f},{m+1.96*se:.2f}]")
