import sys, math
sys.path.insert(0, r'C:/Users/JensonRadjawali/Downloads/lighter-bot')
sys.path.insert(0, r'C:/Users/JensonRadjawali/Downloads/lighter-bot/tools')
import trend_backtest as B
from lbot import trend as T
LW0='2025-09-24'; LW1='2026-10-27'
def m(res, start, end=None):
    idx=res['index']; br=T.bar_returns(res['book'],res['E0'])
    return B.metrics_from_returns(B.window(idx,br,start,end))
def fund_slip(res, start, end=None):
    lo=B.ms(start); hi=B.ms(end) if end else 1<<62
    n=len(res['per']); F=S=0.0
    for r in res['per'].values():
        for t,f,s in zip(res['index'],r['funding'],r['slip']):
            if lo<=t<hi: F+=f; S+=s
    return F/n, S/n
def loss12(res, start, end=None):
    deq=B.daily_equity(res['index'],res['book'],start)
    if end: deq=[x for x in deq if x[0]<end]
    e=[v for _,v in deq]; n=84
    rets=[e[s+n]/e[s]-1 for s in range(len(e)-n)]
    return len(rets), sum(r<0 for r in rets)/len(rets), sum(rets)/len(rets)
out=[]
for tag,(menu,pf) in {'bn1d':('1d',lambda:B.binance_panel('1d')),'bn4h':('4h',lambda:B.binance_panel('4h')),'lt1d':('1d',B.lighter_panel)}.items():
    idx,panel,fund=pf()
    res=B.run_menu(menu,idx,panel,fund)
    for wname,(s,e) in {'2022+':('2022-01-01',None),'last24':('2024-10-26',None),'lighterwin':(LW0,LW1)}.items():
        if tag=='lt1d' and wname!='lighterwin': continue
        mm=m(res,s,e); F,S=fund_slip(res,s,e); n,ls,mr=loss12(res,s,e)
        months=mm['n_days']/30.4
        print(tag,wname,{k:(round(v,3) if isinstance(v,float) else v) for k,v in mm.items()},
              'funding$',round(F,2),'per_mo',round(F/months,2),'slip$',round(S,2),'per_mo',round(S/months,2),
              '12wk n',n,'loss_share',round(ls,3),'mean12',round(100*mr,2), flush=True)
    # close-to-close in lighter window
    for a in T.ASSETS:
        c=[(t,v) for t,v in zip(idx,panel[a]['c']) if B.ms(LW0)<=t<B.ms(LW1) and v==v]
        if tag!='bn4h': print(tag,a,'c2c%',round(100*(c[-1][1]/c[0][1]-1),2),B.day_of(c[0][0]),B.day_of(c[-1][0]))
    del res, panel
