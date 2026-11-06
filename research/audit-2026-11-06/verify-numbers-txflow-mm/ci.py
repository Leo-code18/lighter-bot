import json,statistics as st,random
D='C:/Users/JensonRadjawali/Downloads/lighter-bot/logs/paper-txflow/'
V=['tx_w3','tx_w5','tx_w3_all_g1','tx_w5_all_g1']
fills={};mo={}
for v in V:
    fills[v]=[];mo[v]=[]
    for l in open(D+f'{v}-20261025.jsonl',encoding='utf8'):
        d=json.loads(l)
        if d['kind']=='fill':fills[v].append((d['t'],d['sym'],d['side']))
        if d['kind']=='markout' and d['h']==5:mo[v].append((d['t'],d['sym'],d['bps']))
for v in V:
    x=[b for *_,b in mo[v]]
    if len(x)>2:
        m=st.mean(x);se=st.stdev(x)/len(x)**.5
        print(v,'5s n',len(x),'mean %.2f se %.2f CI [%.2f,%.2f] after fee [%.2f,%.2f]'%(m,se,m-1.96*se,m+1.96*se,m-1.96*se-1.5,m+1.96*se-1.5))
# overlap: fills in other variants within 2 s same sym & side
allf=[(t,s,sd,v) for v in V for t,s,sd in fills[v]]
shared=0
for t,s,sd,v in allf:
    if any(abs(t-t2)<2 and s==s2 and sd==sd2 and v!=v2 for t2,s2,sd2,v2 in allf): shared+=1
print('fills with a same-sym same-side fill in another variant within 2 s:',shared,'of',len(allf))
# cluster bootstrap by 10-min block, pooled
x=[(t,b) for v in V for t,_,b in mo[v]]
blocks={}
for t,b in x: blocks.setdefault(int(t//600),[]).append(b)
keys=list(blocks);random.seed(1);res=[]
for _ in range(5000):
    s=[];
    for k in random.choices(keys,k=len(keys)): s+=blocks[k]
    res.append(st.mean(s))
res.sort();print('pooled 5s n',len(x),'blocks',len(keys),'mean %.3f block-bootstrap 95%% [%.2f,%.2f]'%(st.mean(b for _,b in x),res[125],res[4875]))
