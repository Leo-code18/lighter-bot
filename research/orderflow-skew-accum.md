# Quote-skew out-of-sample accumulation

Days analysed: 5 (5 full, at least 18 h); hours replayed: 105.7; confidence level used for the decision: 99% (interim look).

Hours = time actually replayed (recorder outages excluded; span incl. gaps in the day file is larger).

| day (UTC) | hours | gaps | w2 base fills | w2 base P&L $/day | primary: change in P&L $/day | alpha OOS IC 5 s (BTC / ETH / SOL) |
|---|---|---|---|---|---|---|
| 2026-10-27 | 18.4 | 3 | 2058 | -11.2 | +5.1 | +0.20 / +0.10 / +0.18 |
| 2026-10-28 | 20.6 | 4 | 2502 | -11.0 | -1.5 | +0.22 / +0.11 / +0.20 |
| 2026-10-29 | 23.2 | 4 | 2378 | -23.8 | +17.8 | +0.16 / +0.11 / +0.17 |
| 2026-10-30 | 19.5 | 5 | 2353 | -10.9 | +0.8 | +0.15 / +0.11 / +0.14 |
| 2026-10-31 | 24.0 | 0 | 1357 | -1.5 | -0.7 | +0.16 / +0.14 / +0.23 |

| variant vs w2_all_g1 | change in P&L $/day [CI] | change in 5 s mark-out bps [CI] | fills | volume $/day |
|---|---|---|---|---|
| w2_all_g1+shift1_pull95 (PRIMARY) | +4.46 [-1.48, +10.77] | +0.07 [-0.02, +0.16] | 8949 vs 10648 | 130,315 |
| w2_all_g1+pull95 | +3.44 [-1.52, +8.28] | +0.05 [-0.04, +0.13] | 9503 vs 10648 | 137,857 |
| w2_all_g1+shift1 | +3.63 [-1.68, +9.28] | -0.00 [-0.08, +0.07] | 10575 vs 10648 | 148,413 |

Days with a positive primary change: 3 of 5.

Fill-level check on the baseline fills (alpha taken before each fill):

IC(side x alpha, 5 s mark-out) = +0.211 [+0.187, +0.231], n = 10646 fills over 604 ten-minute blocks
IC(side x alpha, 30 s mark-out) = +0.101 [+0.080, +0.122], n = 10625 fills over 604 ten-minute blocks

| worst share of fills cut (by side x alpha) | fills cut | 5 s mark-out cut / kept (bps) | 30 s mark-out cut / kept (bps) | P&L of the cut fills ($/day, 30 s) [95% CI] | volume cut |
|---|---|---|---|---|---|
| 5% | 535 of 10625 | -2.57 / -0.60 | -3.25 / -0.81 | -1.55 [-2.09, -1.08] | 4% |
| 10% | 1065 of 10625 | -1.97 / -0.55 | -2.42 / -0.76 | -2.41 [-3.00, -1.84] | 9% |
| 20% | 2133 of 10625 | -1.48 / -0.50 | -1.83 / -0.70 | -3.70 [-4.42, -3.02] | 18% |
| 30% | 3191 of 10625 | -1.29 / -0.44 | -1.59 / -0.64 | -4.95 [-5.85, -4.04] | 28% |

**Decision status: CONTINUE.** the primary CI still includes 0; keep collecting until day 7.
