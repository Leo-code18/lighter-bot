import json,sys
from datetime import datetime,timezone
p=sys.argv[1]
rows=[json.loads(l) for l in open(p,encoding='utf-8')]
f=lambda t: datetime.fromtimestamp(t,timezone.utc).strftime('%Y-%m-%d %H:%M')
print('rows',len(rows),'first',f(rows[0]['t']),'last',f(rows[-1]['t']),rows[-1]['t'])
from collections import Counter
c=Counter(r['line'].split()[0] for r in rows); print(c)
first_alert=next(r for r in rows if r['line'].startswith('ALERT')); print('first ALERT',f(first_alert['t']),first_alert['line'][:200])
# alerts after first
idx=rows.index(first_alert); print('rows from first alert',len(rows)-idx, Counter(r['line'].split()[0] for r in rows[idx:]))
print('OK after first alert', sum(1 for r in rows[idx:] if r['line'].startswith('OK')))
for r in rows:
    if r['line'].startswith('WARN'): print('WARN',f(r['t']),r['line'][:160])
# any alert that's not the collateral alert
other=[r for r in rows if r['line'].startswith('ALERT') and ('carry' in r['line'] and 'negative' in r['line'])]
print('neg-carry alerts',len(other))
others=set()
for r in rows:
    if r['line'].startswith('ALERT'):
        others.add(r['line'].split(': ',1)[1][:300])
print('distinct alert bodies',len(others)); [print(' ',o) for o in others]
# gaps
ts=[r['t'] for r in rows]
for a,b in zip(ts,ts[1:]):
    if b-a>2*3600: print('gap',f(a),'->',f(b),round((b-a)/3600,1),'h')
# ranges
legs={}
for r in rows:
    for n,v in (r.get('carry') or {}).items():
        for k in ('7d','30d'):
            if v.get(k) is not None: legs.setdefault((n,k),[]).append(v[k])
for (n,k),xs in sorted(legs.items()):
    print(n,k,'n',len(xs),'min',min(xs),'max',max(xs),'neg',sum(1 for x in xs if x<0))
print('first carry row', [ (f(r['t']),r['carry']) for r in rows if r.get('carry')][0])
