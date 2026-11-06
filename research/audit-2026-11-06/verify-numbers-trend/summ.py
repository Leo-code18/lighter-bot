import json, glob, collections, statistics as st
from datetime import datetime, timezone, timedelta
SGT=timezone(timedelta(hours=8))
rows=[]
for f in sorted(glob.glob('C:/Users/JensonRadjawali/Downloads/lighter-bot/logs/trend-paper/trend-*.jsonl')):
    for l in open(f):
        rows.append(json.loads(l))
def t(x): return datetime.fromtimestamp(x,SGT).strftime('%m-%d %H:%M:%S')
c=collections.Counter(r['kind'] for r in rows); print(c)
print('first',t(rows[0]['t']),'last',t(rows[-1]['t']),rows[-1]['kind'],'hours',(rows[-1]['t']-rows[0]['t'])/3600)
starts=[(t(r['t']),r.get('pid')) for r in rows if r['kind']=='start']; print('starts',starts)
fills=[r for r in rows if r['kind']=='fill']
for r in fills:
    print(r['menu'],r['bar'],r['sym'],r['side'],round(r['usd'],2),'mid',r['slip_mid_bps'],'open',r['slip_open_bps'],'delay',r['delay_s'],'lv',r['levels'],r.get('below_min'),r.get('depth_short'),'cross',round(r.get('crossed_qty',0),6))
for m in ('1d','4h'):
    fm=[r for r in fills if r['menu']==m]
    print(m,'n',len(fm),'usd',sum(r['usd'] for r in fm),'slipUSD',sum(r['usd']*r['slip_mid_bps']/1e4 for r in fm))
near=[r for r in fills if r['delay_s']<300]
so=[r['slip_open_bps'] for r in near]
print('near n',len(near),'delays',min(r['delay_s'] for r in near),max(r['delay_s'] for r in near),'menus',collections.Counter(r['menu'] for r in near))
print('slip_open min/max/median/mean',min(so),max(so),st.median(so),st.mean(so),'usdw',sum(r['slip_open_bps']*r['usd'] for r in near)/sum(r['usd'] for r in near))
print('slip_mid range',min(r['slip_mid_bps'] for r in fills),max(r['slip_mid_bps'] for r in fills))
print('usd range',min(r['usd'] for r in fills),max(r['usd'] for r in fills))
far=[(r['menu'],r['bar'],r['delay_s']) for r in fills if r['delay_s']>=300]; print('far',far)
crosses=[r for r in rows if r['kind']=='cross']; print('crosses',len(crosses))
fund=[r for r in rows if r['kind']=='funding']
rates=collections.Counter(round(r['rate'],9) for r in fund); print('rates',rates)
for m in ('1d','4h'):
    print('fund',m,sum(r['paid'] for r in fund if r['menu']==m), 'hours',len({r['ts'] for r in fund if r['menu']==m}))
print('fund ts span',t(min(r['ts'] for r in fund)),t(max(r['ts'] for r in fund)),'distinct ts',len({r['ts'] for r in fund}))
eqs=[r for r in rows if r['kind']=='equity']
for r in eqs[:2]+eqs[-2:]: print(r['hour'],t(r['t']),json.dumps(r['books'])[:400],r['mids'])
for m in ('1d','4h'):
    e=[r['books'][m]['equity'] for r in eqs if m in r['books']]
    pk=-1;mdd=0
    for x in e:
        pk=max(pk,x); mdd=min(mdd,x/pk-1)
    print(m,'n',len(e),'last',e[-1],'max',max(e),'min',min(e),'mdd hourly',mdd)
rb=[r for r in rows if r['kind']=='rebalance']
for r in rb: print('reb',r['menu'],r['bar'],t(r['t']),round(r['equity'],2),{k:round(v,3) for k,v in r['net_weight'].items()},r['n_fills'],r['delay_s'])
mp=[r for r in rows if r['kind']=='mem_resume']; ps=[r['paused_s'] for r in mp]
print('pauses',len(ps),sum(ps),max(ps), t([r for r in mp if r['paused_s']==max(ps)][0]['t']))
mpa=[r['avail_mb'] for r in rows if r['kind']=='mem_pause']; print('min avail at pause',min(mpa))
print('error rows',[r for r in rows if r['kind'] in ('error','stop','candle_revised','missed_bars','stale_bar','report')])
