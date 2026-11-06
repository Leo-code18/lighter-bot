legs={"lighter ETH":dict(rt=(3.8,15.4),apr={"30d realized":5.044,"since 27 Oct":6.857,"6-mo mean (research)":6.35,"research expected":5.4,"-4pp stress":6.35-4}),
      "extended BTC":dict(rt=(20.4,51.4),apr={"30d realized":9.433,"since 27 Oct":11.06,"6-mo mean (research)":7.91,"-4pp stress":7.91-4}),
      "extended ETH":dict(rt=(15.6,32.4),apr={"30d realized":7.858,"since 27 Oct":6.979,"6-mo mean (research)":6.93,"-4pp stress":6.93-4})}
for C in (500,2000):
    N=C/1.1
    for L,v in legs.items():
        for k,a in v["apr"].items():
            g=N*a/100/12
            n12=g-N*v["rt"][0]/1e4/12
            n3=g-N*v["rt"][1]/1e4/3
            print(f"C={C} N={N:.0f} {L:13s} {k:22s} apr {a:6.2f} gross ${g:6.2f}/mo  net12m@1x ${n12:6.2f}  net3m@4x ${n3:6.2f}")
