import sys
sys.path.insert(0, r'C:/Users/JensonRadjawali/Downloads/lighter-bot'); sys.path.insert(0, r'C:/Users/JensonRadjawali/Downloads/lighter-bot/tools')
import trend_backtest as B
from lbot import trend as T
LW0='2025-09-24'; LW1='2026-10-27'
def norm(res, start, end=None):
    lo=B.ms(start); hi=B.ms(end) if end else 1<<62
    per=list(res['per'].values()); idx=res['index']
    fr=sr=0.0; gross=0.0; nb=0; days=set(); netlong=0.0
    for i,t in enumerate(idx):
        if not (lo<=t<hi): continue
        Ep=sum((r['equity'][i-1] if i>0 else res['E0']) for r in per)
        if Ep<=0: continue
        fr+=sum(r['funding'][i] for r in per)/Ep; sr+=sum(r['slip'][i] for r in per)/Ep
        gross+=sum(r['gross'][i] for r in per)/Ep; nb+=1; days.add(B.day_of(t))
    mo=len(days)/30.4
    return round(2000*fr/mo,2), round(2000*sr/mo,2), round(gross/nb,3), round(mo,1), round(sum(res['book'][i] for i,t in enumerate(idx) if B.day_of(t)==start)/max(1,sum(1 for t in idx if B.day_of(t)==start)),1)
for tag,(menu,pf) in {'bn1d':('1d',lambda:B.binance_panel('1d')),'bn4h':('4h',lambda:B.binance_panel('4h')),'lt1d':('1d',B.lighter_panel)}.items():
    idx,panel,fund=pf(); res=B.run_menu(menu,idx,panel,fund)
    print(tag,'first bar',B.day_of(idx[0]))
    for wname,(s,e) in {'2022+':('2022-01-01',None),'last24':('2024-10-26',None),'lighterwin':(LW0,LW1)}.items():
        if tag=='lt1d' and wname!='lighterwin': continue
        f,sl,g,mo,eq=norm(res,s,e)
        print(tag,wname,'funding $/mo on 2k',f,'slip $/mo on 2k',sl,'avg gross/equity',g,'months',mo,'book equity at start',eq,flush=True)
