### Basis, TxFlow vs hedge (bps), 1 log(s); rolling window 60 min; round trip 5.3 bps

| Market | Hours | Samples | Mean | Std | Rolling std | AR(1) phi (30 s) | Half-life (min) | Time beyond the round trip from its rolling mean | Such episodes / day |
|---|---|---|---|---|---|---|---|---|---|
| LIT | 72.0 | 8477 | -24.58 | 5.02 | 2.86 | 0.834 | 1.9 | 7.0% | 116.3 |

### Backtest per $1,000 a leg: one way 2.65 bps, min hold 4 h, re-entry cooldown 12 h

| Market | Rule | Entries | Entries / week | Time in market | Avg hold (h) | Edge at entry/exit (bps) | Basis $/day | Carry $/day | Cost $/day | **Net $/day** | Points/week (E) | $ per point (E) |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| LIT | carry (current) | 1 | 2.3 | 11% | 8.1 | +1.55 | +0.253 | +0.003 | 0.177 | **+0.080** | 3.9 | free |
| LIT | k = 0, exit on reversion | 5 | 11.7 | 28% | 4.0 | +1.01 | +0.797 | +0.019 | 0.883 | **-0.067** | 18.0 | 0.026 |
| LIT | k = 0.5, exit on reversion | 5 | 11.7 | 28% | 4.0 | +2.09 | +0.733 | +0.018 | 0.883 | **-0.132** | 18.0 | 0.051 |
| LIT | k = 1, exit on reversion | 5 | 11.7 | 28% | 4.0 | +2.91 | +0.927 | +0.019 | 0.883 | **+0.062** | 18.0 | free |
| LIT | k = 1.5, exit on reversion | 5 | 11.7 | 28% | 4.1 | +3.29 | +1.003 | +0.019 | 0.883 | **+0.139** | 18.1 | free |
| LIT | k = 2, exit on reversion | 5 | 11.7 | 26% | 3.7 | +4.86 | +1.367 | +0.016 | 0.883 | **+0.499** | 17.9 | free |
| LIT | carry, timed k = 0.5 | 1 | 2.3 | 11% | 8.2 | +2.03 | +0.283 | +0.003 | 0.177 | **+0.109** | 3.9 | free |
| LIT | carry, timed k = 1 | 1 | 2.3 | 11% | 8.2 | +2.60 | +0.323 | +0.003 | 0.177 | **+0.149** | 3.9 | free |
| LIT | carry, timed k = 1.5 | 1 | 2.3 | 10% | 7.3 | +1.18 | +0.200 | -0.000 | 0.177 | **+0.023** | 3.8 | free |
| LIT | carry, timed k = 2 | 1 | 2.3 | 10% | 7.3 | +2.29 | +0.277 | -0.000 | 0.177 | **+0.100** | 3.8 | free |
