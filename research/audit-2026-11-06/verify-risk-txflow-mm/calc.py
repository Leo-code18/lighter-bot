# inputs from logs/paper-txflow/summary.md (after-fee P&L per $1M, vol/day, 5s markouts) and research/setup-incentives.md:84,119
mo=[(-0.70,33),(0.80,10),(-1.54,16),(-0.69,3)]
print("pooled 5s markout bps", round(sum(a*n for a,n in mo)/sum(n for _,n in mo),3), "n", sum(n for _,n in mo))
pts_per_m=1142
sc={"low":(0.036,0.3,0.4),"base":(0.285,0.6,0.75),"high":(2.85,0.85,1.0)}
var={"tx_w3":(-169,28206),"tx_w5":(-503,9247),"tx_w3_all_g1":(132,12198),"tx_w5_all_g1":(1985,2455)}
for k,(p,f,r) in sc.items():
    ev=pts_per_m*p*f*r
    print(k,"points EV $/1M", round(ev,1), "breakeven gross $/pt w3", round(169/pts_per_m,3), "w5", round(503/pts_per_m,3))
    for v,(pl,vol) in var.items():
        m=vol*30/1e6
        print("  ",v,"net $/1M",round(pl+ev,1),"$/month",round((pl+ev)*m,1))
