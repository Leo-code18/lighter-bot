import json,glob,collections,datetime as dt
def sgt(t): return (dt.datetime.utcfromtimestamp(t)+dt.timedelta(hours=8)).strftime('%m-%d %H:%M:%S')
kinds=collections.Counter(); rows=[]
for f in sorted(glob.glob('logs/trend-paper/trend-*.jsonl')):
    for line in open(f):
        r=json.loads(line); rows.append(r); kinds[r['kind']]+=1
print(kinds)
print('first',sgt(rows[0]['t']),'last',sgt(rows[-1]['t']), rows[-1]['kind'])
for r in rows:
    if r['kind'] in ('start','stop','error','missed_bars','stale_bar','candle_revised','report'): print(sgt(r['t']),r)
print('--- fills')
for r in rows:
    if r['kind']=='fill': print(sgt(r['t']),r['menu'],r['sym'],r['side'],round(r['usd'],2),'slip_mid',r['slip_mid_bps'],'slip_open',r['slip_open_bps'],'delay',r['delay_s'],'lv',r['levels'],'below',r['below_min'],r['bar'])
print('--- rebal')
for r in rows:
    if r['kind']=='rebalance': print(sgt(r['t']),r['menu'],r['bar'],r['equity'],r['n_fills'],r['delay_s'],{k:round(v,3) for k,v in r['net_weight'].items()})
print('--- mem pauses')
mp=[r for r in rows if r['kind']=='mem_resume']; print(len(mp), sum(r['paused_s'] for r in mp))
big=[(sgt(r['t']),r['paused_s']) for r in mp if r['paused_s']>60]; print(big)
eq=[r for r in rows if r['kind']=='equity']
print('equity rows',len(eq)); print(sgt(eq[0]['t']),eq[0]['books']); print(sgt(eq[-1]['t']),eq[-1]['books'])
# gaps between consecutive rows > 20 min
prev=None
for r in rows:
    if prev and r['t']-prev['t']>1500: print('gap',sgt(prev['t']),'->',sgt(r['t']),round((r['t']-prev['t'])/3600,2),'h',prev['kind'],r['kind'])
    prev=r
fund=collections.defaultdict(float)
for r in rows:
    if r['kind']=='funding': fund[r['menu']]+=r['paid']
print('funding paid',dict(fund))
