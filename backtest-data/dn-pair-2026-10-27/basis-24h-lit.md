### Basis, TxFlow vs hedge (bps), 1 log(s); rolling window 60 min; round trip 5.3 bps

| Market | Hours | Samples | Mean | Std | Rolling std | AR(1) phi (30 s) | Half-life (min) | Time beyond the round trip from its rolling mean | Such episodes / day |
|---|---|---|---|---|---|---|---|---|---|
| LIT | 24.8 | 2947 | -28.60 | 2.46 | 2.20 | 0.583 | 0.6 | 3.3% | 63.0 |

### Backtest per $1,000 a leg: one way 2.65 bps, min hold 4 h, re-entry cooldown 12 h

| Market | Rule | Entries | Entries / week | Time in market | Avg hold (h) | Edge at entry/exit (bps) | Basis $/day | Carry $/day | Cost $/day | **Net $/day** | Points/week (E) | $ per point (E) |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| LIT | carry (current) | 0 | 0.0 | 0% | 0.0 | +0.00 | +0.000 | +0.000 | 0.000 | **+0.000** | 0.0 | free |
| LIT | k = 0, exit on reversion | 2 | 13.6 | 33% | 4.0 | +1.31 | +0.678 | +0.004 | 1.027 | **-0.345** | 21.0 | 0.115 |
| LIT | k = 0.5, exit on reversion | 2 | 13.6 | 33% | 4.0 | +1.31 | +0.678 | +0.004 | 1.027 | **-0.345** | 21.0 | 0.115 |
| LIT | k = 1, exit on reversion | 2 | 13.6 | 32% | 4.0 | +1.96 | +0.853 | +0.004 | 1.027 | **-0.171** | 21.0 | 0.057 |
| LIT | k = 1.5, exit on reversion | 2 | 13.6 | 32% | 4.0 | +2.52 | +1.066 | +0.004 | 1.027 | **+0.043** | 21.0 | free |
| LIT | k = 2, exit on reversion | 2 | 13.6 | 32% | 4.0 | +3.31 | +1.367 | +0.004 | 1.027 | **+0.343** | 21.0 | free |
| LIT | carry, timed k = 0.5 | 0 | 0.0 | 0% | 0.0 | +0.00 | +0.000 | +0.000 | 0.000 | **+0.000** | 0.0 | free |
| LIT | carry, timed k = 1 | 0 | 0.0 | 0% | 0.0 | +0.00 | +0.000 | +0.000 | 0.000 | **+0.000** | 0.0 | free |
| LIT | carry, timed k = 1.5 | 0 | 0.0 | 0% | 0.0 | +0.00 | +0.000 | +0.000 | 0.000 | **+0.000** | 0.0 | free |
| LIT | carry, timed k = 2 | 0 | 0.0 | 0% | 0.0 | +0.00 | +0.000 | +0.000 | 0.000 | **+0.000** | 0.0 | free |
