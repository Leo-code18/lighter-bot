# Quote-skew out-of-sample accumulation

Days analysed: 4 (4 full, at least 18 h); hours replayed: 81.7; confidence level used for the decision: 99% (interim look).

Hours = time actually replayed (recorder outages excluded; span incl. gaps in the day file is larger).

| day (UTC) | hours | gaps | w2 base fills | w2 base P&L $/day | primary: change in P&L $/day | alpha OOS IC 5 s (BTC / ETH / SOL) |
|---|---|---|---|---|---|---|
| 2026-10-27 | 18.4 | 3 | 2058 | -11.2 | +5.1 | +0.20 / +0.10 / +0.18 |
| 2026-10-28 | 20.6 | 4 | 2502 | -11.0 | -1.5 | +0.22 / +0.11 / +0.20 |
| 2026-10-29 | 23.2 | 4 | 2378 | -23.8 | +17.8 | +0.16 / +0.11 / +0.17 |
| 2026-10-30 | 19.5 | 5 | 2353 | -10.9 | +0.8 | +0.15 / +0.11 / +0.14 |

| variant vs w2_all_g1 | change in P&L $/day [CI] | change in 5 s mark-out bps [CI] | fills | volume $/day |
|---|---|---|---|---|
| w2_all_g1+shift1_pull95 (PRIMARY) | +5.95 [-2.22, +14.39] | +0.09 [-0.03, +0.20] | 7813 vs 9291 | 145,817 |
| w2_all_g1+pull95 | +4.57 [-1.74, +10.47] | +0.07 [-0.03, +0.18] | 8294 vs 9291 | 154,214 |
| w2_all_g1+shift1 | +4.91 [-1.94, +11.72] | +0.01 [-0.09, +0.09] | 9418 vs 9291 | 169,271 |

Days with a positive primary change: 3 of 4.

Fill-level check on the baseline fills (alpha taken before each fill):

IC(side x alpha, 5 s mark-out) = +0.211 [+0.186, +0.235], n = 9289 fills over 462 ten-minute blocks
IC(side x alpha, 30 s mark-out) = +0.098 [+0.073, +0.124], n = 9270 fills over 462 ten-minute blocks

| worst share of fills cut (by side x alpha) | fills cut | 5 s mark-out cut / kept (bps) | 30 s mark-out cut / kept (bps) | P&L of the cut fills ($/day, 30 s) [95% CI] | volume cut |
|---|---|---|---|---|---|
| 5% | 468 of 9270 | -2.69 / -0.65 | -3.46 / -0.89 | -1.82 [-2.59, -1.25] | 4% |
| 10% | 936 of 9270 | -2.09 / -0.60 | -2.63 / -0.84 | -2.88 [-3.73, -2.19] | 8% |
| 20% | 1863 of 9270 | -1.58 / -0.55 | -1.96 / -0.78 | -4.32 [-5.26, -3.49] | 18% |
| 30% | 2788 of 9270 | -1.38 / -0.49 | -1.71 / -0.72 | -5.90 [-7.01, -4.92] | 27% |

**Decision status: CONTINUE.** the primary CI still includes 0; keep collecting until day 7.
