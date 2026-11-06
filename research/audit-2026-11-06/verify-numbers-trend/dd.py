import sys
sys.path.insert(0, r'C:/Users/JensonRadjawali/Downloads/lighter-bot'); sys.path.insert(0, r'C:/Users/JensonRadjawali/Downloads/lighter-bot/tools')
import trend_backtest as B
for tag,(menu,pf) in {'bn1d':('1d',lambda:B.binance_panel('1d')),'bn4h':('4h',lambda:B.binance_panel('4h')),'lt1d':('1d',B.lighter_panel)}.items():
    idx,panel,fund=pf(); res=B.run_menu(menu,idx,panel,fund)
    deq=B.daily_equity(idx,res['book'],'2022-01-01')
    pk=-1;pkd=None;tr=0;trd=None
    for d,e in deq:
        if e>pk: pk,pkd=e,d
        if e/pk-1<tr: tr,trd=e/pk-1,d
    print(tag,'peak',pkd,'mdd',round(100*tr,2),'at',trd,'current dd',round(100*(deq[-1][1]/pk-1),2),'last',deq[-1][0],flush=True)
