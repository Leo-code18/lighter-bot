# Benchmark-cost recompute, lane benchmark-costs. All inputs labelled in the report.
BENCH = {"aave_now_3.82": 3.82387, "aave_30d_4.37": 4.36753}
def case_a():
    print("CASE A  Lighter ETH carry  (N = C/1.1)")
    for C in (500, 2000):
        N = C/1.1
        for horizon, days in (("4-week pilot", 28), ("12-month hold", 365)):
            T = days/365
            for rname, r in (("30d 5.04", 5.04), ("30d now 5.086", 5.086), ("6m 6.35", 6.35)):
                for rt_bps in (3.8, 15.4):
                    for xfer_name, xfer in (("xfer $2", 2.0), ("xfer $10", 10.0), ("xfer $0", 0.0)):
                        if rt_bps == 15.4 and xfer_name != "xfer $2": continue
                        if rname == "30d now 5.086" and (rt_bps != 3.8 or xfer_name != "xfer $2"): continue
                        fund = N*r/100*T
                        rt = N*rt_bps/1e4
                        net = fund - rt - xfer
                        be = net/(C*T)*100
                        row = [f"C={C}", horizon, rname, f"rt={rt_bps}", xfer_name,
                               f"N={N:.2f}", f"fund={fund:.2f}", f"rtcost={rt:.2f}", f"net_before_bench={net:.2f}"]
                        for bn, b in BENCH.items():
                            bench = C*b/100*T
                            ex = net - bench
                            row.append(f"{bn}: bench={bench:.2f} excess={ex:.2f} ({ex/(days/30.4375):.2f}/mo)")
                        row.append(f"breakeven_bench_APY={be:.2f}%")
                        print(" | ".join(row))
def case_b():
    print("\nCASE B  XMR pair  collateral 1534")
    C = 1534
    topups_per_month = 3.5/90*30.4375   # README s9.5, 1.5x
    for months, label in ((1, "1-month"), (12, "12-month")):
        for ename, E in (("bt 30", 30), ("paper-le 37", 37), ("ex-top3 13", 13)):
            # backtest E already nets $1/top-up and taker round trips.
            for sc, (dep, wd, topup_extra) in {
                "low": (2*0.0 + 2*0.0, 0.1 + 0.0, 0.0),        # deposits gas 0; dydx wd 0.1, lighter wd 0; top-ups as modelled ($1)
                "mid": (2*1.0, 2*2.0, 2.0),                     # assumption: $1 per deposit, $2 per withdrawal, top-up $3 total (+$2 over modelled)
                "high": (2*3.0, 7.0 + 3.0, 7.0),                # dydx wd $7 (doc max) + lighter wd/gas $3; top-up $8 (+$7)
            }.items():
                gross = E*months
                fixed = dep + wd
                tu = topups_per_month*months*topup_extra
                net = gross - fixed - tu
                be = net/(C*months/12)*100
                row = [label, ename, sc, f"E_total={gross:.2f}", f"deposits+withdrawals={fixed:.2f}", f"topups={topups_per_month*months:.2f} extra={tu:.2f}", f"net_before_bench={net:.2f}"]
                for bn, b in BENCH.items():
                    bench = C*b/100*months/12
                    row.append(f"{bn}: bench={bench:.2f} excess={net-bench:.2f} ({(net-bench)/months:.2f}/mo)")
                row.append(f"breakeven_bench_APY={be:.2f}%")
                print(" | ".join(row))
    print(f"topups/month={topups_per_month:.3f}")
case_a(); case_b()
