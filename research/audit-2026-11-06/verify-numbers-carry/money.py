import csv
D='C:/Users/JensonRadjawali/Downloads/lighter-bot/research/data/books/'
sp={(r['venue'],r['coin']):r for r in csv.DictReader(open(D+'slippage_spot.csv'))}
pp={}
for r in csv.DictReader(open(D+'slippage.csv')):
    if (r['venue'],r['coin']) in (('lighter','ETH'),('extended','BTC'),('extended','ETH')): pp[(r['venue'],r['coin'])]=r
fee={'lighter':0.0,'extended':2.5}
rt={}
for k in pp:
    s=float(sp[k]['slip_2000']); p=float(pp[k]['slip_2000'])
    for m in (1,4):
        rt[(k,m)]=2*m*(s+p)+4*fee[k[0]]
    print(k,'spot slip',s,'perp slip',p,'RT 1x %.2f 4x %.2f'%(rt[(k,1)],rt[(k,4)]),'spot depth10',sp[k]['depth10_usd'],'perp n_pass',pp[k]['n_pass'])
def mon(cap,apr,bps,hold): N=cap/1.1; return N*apr/100/12-N*bps/1e4/hold
for cap in (500,2000):
    for k,aprs in ((('lighter','ETH'),(5.044,6.35,2.35)),(('extended','ETH'),(7.858,6.93)),(('extended','BTC'),(9.433,7.91,3.91))):
        print(cap,k,[(a,round(mon(cap,a,rt[(k,1)],12),2),round(mon(cap,a,rt[(k,4)],3),2)) for a in aprs])
# liquidation headroom: adjusted equity per S at move x, LTV .8, all capital in spot
for x in (-0.9,-0.1,0.1,0.5,1.0,4.0): print('x',x,'adj eq/S',round(0.8*(1+x)-x,3))
print('worst week $ on 1818 at -2.81%/yr', round(1818*0.0281*7/365,2))
print('liq fee 2% of N', round(0.02*500/1.1,2), round(0.02*2000/1.1,2))
