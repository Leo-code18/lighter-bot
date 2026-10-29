# Quote-skew out-of-sample accumulation

Days analysed: 2 (2 full, at least 18 h); hours replayed: 39.1; confidence level used for the decision: 99% (interim look).

Hours = time actually replayed (recorder outages excluded; span incl. gaps in the day file is larger).

| day (UTC) | hours | gaps | w2 base fills | w2 base P&L $/day | primary: change in P&L $/day | alpha OOS IC 5 s (BTC / ETH / SOL) |
|---|---|---|---|---|---|---|
| 2026-10-27 | 18.4 | 3 | 2058 | -11.2 | +5.1 | +0.20 / +0.10 / +0.18 |
| 2026-10-28 | 20.6 | 4 | 2502 | -11.0 | -1.5 | +0.22 / +0.11 / +0.20 |

| variant vs w2_all_g1 | change in P&L $/day [CI] | change in 5 s mark-out bps [CI] | fills | volume $/day |
|---|---|---|---|---|
| w2_all_g1+shift1_pull95 (PRIMARY) | +1.61 [-4.82, +7.75] | +0.04 [-0.14, +0.17] | 3348 vs 4560 | 132,818 |
| w2_all_g1+pull95 | +3.29 [-1.73, +8.68] | +0.04 [-0.13, +0.17] | 3650 vs 4560 | 142,806 |
| w2_all_g1+shift1 | +0.42 [-7.71, +6.36] | -0.00 [-0.11, +0.12] | 4084 vs 4560 | 153,909 |

Days with a positive primary change: 1 of 2.

Fill-level check on the baseline fills (alpha taken before each fill):

IC(side x alpha, 5 s mark-out) = +0.223 [+0.188, +0.262], n = 4559 fills over 236 ten-minute blocks
IC(side x alpha, 30 s mark-out) = +0.099 [+0.062, +0.133], n = 4552 fills over 236 ten-minute blocks

| worst share of fills cut (by side x alpha) | fills cut | 5 s mark-out cut / kept (bps) | 30 s mark-out cut / kept (bps) | P&L of the cut fills ($/day, 30 s) [95% CI] | volume cut |
|---|---|---|---|---|---|
| 5% | 228 of 4552 | -2.59 / -0.58 | -3.26 / -0.77 | -1.76 [-2.52, -1.12] | 4% |
| 10% | 460 of 4552 | -1.85 / -0.54 | -2.20 / -0.75 | -2.56 [-3.49, -1.74] | 9% |
| 20% | 912 of 4552 | -1.41 / -0.49 | -1.61 / -0.71 | -3.55 [-4.78, -2.49] | 18% |
| 30% | 1367 of 4552 | -1.24 / -0.44 | -1.40 / -0.67 | -4.79 [-6.24, -3.46] | 27% |

**Decision status: CONTINUE.** fewer than 3 full days yet (1 more needed).
