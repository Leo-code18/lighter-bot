# Quote-skew out-of-sample accumulation

Days analysed: 3 (3 full, at least 18 h); hours replayed: 62.2; confidence level used for the decision: 99% (interim look).

Hours = time actually replayed (recorder outages excluded; span incl. gaps in the day file is larger).

| day (UTC) | hours | gaps | w2 base fills | w2 base P&L $/day | primary: change in P&L $/day | alpha OOS IC 5 s (BTC / ETH / SOL) |
|---|---|---|---|---|---|---|
| 2026-10-27 | 18.4 | 3 | 2058 | -11.2 | +5.1 | +0.20 / +0.10 / +0.18 |
| 2026-10-28 | 20.6 | 4 | 2502 | -11.0 | -1.5 | +0.22 / +0.11 / +0.20 |
| 2026-10-29 | 23.2 | 4 | 2378 | -23.8 | +17.8 | +0.16 / +0.11 / +0.17 |

| variant vs w2_all_g1 | change in P&L $/day [CI] | change in 5 s mark-out bps [CI] | fills | volume $/day |
|---|---|---|---|---|
| w2_all_g1+shift1_pull95 (PRIMARY) | +7.57 [-1.55, +17.86] | +0.11 [-0.02, +0.23] | 5898 vs 6938 | 144,541 |
| w2_all_g1+pull95 | +5.11 [-2.30, +12.08] | +0.09 [-0.04, +0.20] | 6283 vs 6938 | 152,912 |
| w2_all_g1+shift1 | +3.77 [-4.74, +11.67] | +0.01 [-0.08, +0.11] | 7185 vs 6938 | 167,833 |

Days with a positive primary change: 2 of 3.

Fill-level check on the baseline fills (alpha taken before each fill):

IC(side x alpha, 5 s mark-out) = +0.212 [+0.183, +0.240], n = 6937 fills over 344 ten-minute blocks
IC(side x alpha, 30 s mark-out) = +0.104 [+0.076, +0.132], n = 6929 fills over 344 ten-minute blocks

| worst share of fills cut (by side x alpha) | fills cut | 5 s mark-out cut / kept (bps) | 30 s mark-out cut / kept (bps) | P&L of the cut fills ($/day, 30 s) [95% CI] | volume cut |
|---|---|---|---|---|---|
| 5% | 347 of 6929 | -2.56 / -0.64 | -3.09 / -0.85 | -1.63 [-2.47, -0.98] | 4% |
| 10% | 696 of 6929 | -1.96 / -0.60 | -2.46 / -0.79 | -2.69 [-3.65, -1.83] | 8% |
| 20% | 1388 of 6929 | -1.50 / -0.54 | -1.79 / -0.75 | -3.90 [-5.02, -2.93] | 17% |
| 30% | 2083 of 6929 | -1.31 / -0.49 | -1.56 / -0.70 | -5.37 [-6.68, -4.16] | 27% |

**Decision status: CONTINUE.** the primary CI still includes 0; keep collecting until day 7.
