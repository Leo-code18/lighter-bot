import json,sys
from datetime import datetime,timezone
rows=[json.loads(l) for l in open(sys.argv[1],encoding='utf-8')]
f=lambda t: datetime.fromtimestamp(t,timezone.utc).strftime('%m-%d %H:%M')
print('rows',len(rows),'first',f(rows[0]['t']),'last',f(rows[-1]['t']))
# gaps
prev=None
for r in rows:
    if prev and r['t']-prev>2*3600: print('gap',f(prev),'->',f(r['t']),round((r['t']-prev)/3600,1),'h')
    prev=r['t']
# alert/warn transitions
last=None
for r in rows:
    k=r['line'][:5]; msg=r['line'][:200]
    key=(k, r['line'].split(': ',1)[1][:80] if k!='OK 20' else '')
    if k!='OK 20' and key!=last: print(f(r['t']),msg)
    if k=='OK 20' and last and last[0]!='OK 20': print(f(r['t']),'-> OK')
    last=key
legs=['lighter BTC','lighter ETH','extended BTC','extended ETH']
for L in legs:
    v7=[(r['carry'][L]['7d'],r['t']) for r in rows if 'carry' in r and L in r['carry'] and r['carry'][L]['7d'] is not None]
    v30=[(r['carry'][L]['30d'],r['t']) for r in rows if 'carry' in r and L in r['carry'] and r['carry'][L]['30d'] is not None]
    print(L,'n',len(v7),'7d min %.2f@%s max %.2f@%s first %.2f last %.2f'%(min(v7)[0],f(min(v7)[1]),max(v7)[0],f(max(v7)[1]),v7[0][0],v7[-1][0]),
      '| 30d min %.2f max %.2f first %.2f last %.2f'%(min(v30)[0],max(v30)[0],v30[0][0],v30[-1][0]), 'neg7d passes',sum(1 for x,_ in v7 if x<0))
