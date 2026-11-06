import sys, os, datetime as dt, collections, statistics as st
S = os.path.dirname(os.path.abspath(__file__))
UTC = dt.timezone.utc
def day(t): return dt.datetime.fromtimestamp(t, UTC).strftime('%m-%d')
def sgt(t): return dt.datetime.fromtimestamp(t, dt.timezone(dt.timedelta(hours=8))).strftime('%d %b %H:%M SGT')

for v in ['w3', 'w5', 'w5_all_g1', 'w8_all_g1', 'w5_all_g1_vg']:
    rows = []
    for line in open(os.path.join(S, f'status-{v}.txt')):
        p = line.split()
        if len(p) != 6: continue
        t, inv, vol, pnl, real, fees = map(float, p)
        rows.append((t, inv, vol, pnl, real, fees))
    rows.sort()
    # active time and gap jumps
    active = 0.0; gapjump = 0.0; gaps = []
    per_day = collections.OrderedDict()
    for a, b in zip(rows, rows[1:]):
        dtt = b[0] - a[0]
        d = day(a[0])
        e = per_day.setdefault(d, [0.0, 0.0, 0.0, 0.0])  # pnl_active, hours, gap_pnl, vol
        if dtt <= 120:
            active += dtt
            e[0] += b[3] - a[3]; e[1] += dtt / 3600; e[3] += b[2] - a[2]
        else:
            gapjump += b[3] - a[3]
            e[2] += b[3] - a[3]
            gaps.append((sgt(a[0]), round(dtt / 3600, 2), round(b[3] - a[3], 2), a[1]))
    peak = -1e9; mdd = 0; mdd_at = None
    for r in rows:
        if r[3] > peak: peak = r[3]; pk_t = r[0]
        if peak - r[3] > mdd: mdd = peak - r[3]; mdd_at = (sgt(pk_t), sgt(r[0]))
    last = rows[-1]
    H = active / 3600
    print(f'=== {v}: start {sgt(rows[0][0])} last {sgt(last[0])}, active h {H:.2f}, wall h {(last[0]-rows[0][0])/3600:.2f}')
    print(f'  pnl_net {last[3]:.3f} realized(before fees) {last[4]:.3f} fees {last[5]:.3f} unrealized(MTM) {last[3]-last[4]+last[5]:.3f} inv_usd {last[1]}')
    print(f'  per active day {last[3]/H*24:.2f}; excl gap jumps {(last[3]-gapjump)/H*24:.2f}; gap jumps total {gapjump:.2f}')
    print(f'  max drawdown {mdd:.2f} from {mdd_at}')
    print('  gaps (start, h, pnl jump, inv_usd at start):', [g for g in gaps if g[1] > 0.1])
    print('  UTC day | active h | pnl active | pnl over gaps | $/active-day | volume')
    worst = None
    for d, (pa, h, gp, vol) in per_day.items():
        rate = pa / h * 24 if h > 0.5 else float('nan')
        print(f'   {d} | {h:5.2f} | {pa:+7.2f} | {gp:+7.2f} | {rate:+7.2f} | {vol:,.0f}')
        tot = pa + gp
        if worst is None or tot < worst[1]: worst = (d, tot)
    print('  worst UTC day (incl gap jumps):', worst)
    # halves by active time
    acc = 0; half_pnl = None
    for a, b in zip(rows, rows[1:]):
        if b[0] - a[0] <= 120:
            acc += b[0] - a[0]
        if acc >= active / 2 and half_pnl is None:
            half_pnl = b[3]; half_t = b[0]
    print(f'  first half (to {sgt(half_t)}): {half_pnl:+.2f} -> {half_pnl/(H/2)*24:+.2f}/day; second half: {last[3]-half_pnl:+.2f} -> {(last[3]-half_pnl)/(H/2)*24:+.2f}/day')

# fills of w5_all_g1: price path, taker fills, counterparties
f = []
for line in open(os.path.join(S, 'fills-w5_all_g1.txt')):
    p = line.split()
    if len(p) != 8: continue
    f.append((float(p[0]), p[1], float(p[2]), float(p[3]), float(p[4]), float(p[5]), p[6], p[7]))
print('\n=== w5_all_g1 fills', len(f))
print(f'  LIT px first fill {f[0][2]} ({sgt(f[0][0])}), last fill {f[-1][2]} ({sgt(f[-1][0])}), change {(f[-1][2]/f[0][2]-1)*100:+.2f}%')
pxs = [x[2] for x in f]
print(f'  LIT px min {min(pxs)} max {max(pxs)}')
# daily close px
dc = collections.OrderedDict()
for x in f: dc[day(x[0])] = x[2]
print('  daily last fill px:', dict(dc))
taker = [x for x in f if x[6] == 'null']
print(f'  taker (IOC) fills: n={len(taker)}, usd={sum(x[4] for x in taker):,.0f}, fees={sum(x[5] for x in taker):.2f}; maker fees={sum(x[5] for x in f if x[6] != "null"):.2f}')
cps = collections.Counter()
for x in f:
    if x[6] != 'null': cps[x[7]] += x[4]
tot = sum(cps.values())
print('  top counterparties by maker fill $:', [(c, round(u), round(u / tot * 100, 1)) for c, u in cps.most_common(5)], 'total', round(tot))
