# Quote-skew out-of-sample accumulation

Days analysed: 6 (6 full, at least 18 h); hours replayed: 129.7; confidence level used for the decision: 99% (interim look).

Hours = time actually replayed (recorder outages excluded; span incl. gaps in the day file is larger).

| day (UTC) | hours | gaps | w2 base fills | w2 base P&L $/day | primary: change in P&L $/day | alpha OOS IC 5 s (BTC / ETH / SOL) |
|---|---|---|---|---|---|---|
| 2026-10-27 | 18.4 | 3 | 2058 | -11.2 | +5.1 | +0.20 / +0.10 / +0.18 |
| 2026-10-28 | 20.6 | 4 | 2502 | -11.0 | -1.5 | +0.22 / +0.11 / +0.20 |
| 2026-10-29 | 23.2 | 4 | 2378 | -23.8 | +17.8 | +0.16 / +0.11 / +0.17 |
| 2026-10-30 | 19.5 | 5 | 2353 | -10.9 | +0.8 | +0.15 / +0.11 / +0.14 |
| 2026-10-31 | 24.0 | 0 | 1357 | -1.5 | -0.7 | +0.16 / +0.14 / +0.23 |
| 2026-11-01 | 24.0 | 1 | 1385 | -3.0 | +0.7 | +0.19 / +0.20 / +0.26 |

| variant vs w2_all_g1 | change in P&L $/day [CI] | change in 5 s mark-out bps [CI] | fills | volume $/day |
|---|---|---|---|---|
| w2_all_g1+shift1_pull95 (PRIMARY) | +3.77 [-0.87, +8.72] | +0.09 [+0.01, +0.17] | 9909 vs 12033 | 117,630 |
| w2_all_g1+pull95 | +2.95 [-1.05, +6.89] | +0.08 [+0.00, +0.15] | 10454 vs 12033 | 123,951 |
| w2_all_g1+shift1 | +2.88 [-1.83, +7.43] | +0.00 [-0.06, +0.07] | 11854 vs 12033 | 135,513 |

Days with a positive primary change: 4 of 6.

Fill-level check on the baseline fills (alpha taken before each fill):

IC(side x alpha, 5 s mark-out) = +0.217 [+0.192, +0.235], n = 12031 fills over 747 ten-minute blocks
IC(side x alpha, 30 s mark-out) = +0.105 [+0.085, +0.126], n = 12008 fills over 747 ten-minute blocks

| worst share of fills cut (by side x alpha) | fills cut | 5 s mark-out cut / kept (bps) | 30 s mark-out cut / kept (bps) | P&L of the cut fills ($/day, 30 s) [95% CI] | volume cut |
|---|---|---|---|---|---|
| 5% | 604 of 12008 | -2.46 / -0.57 | -3.05 / -0.77 | -1.44 [-1.88, -1.03] | 4% |
| 10% | 1204 of 12008 | -1.93 / -0.52 | -2.38 / -0.72 | -2.30 [-2.85, -1.82] | 9% |
| 20% | 2404 of 12008 | -1.45 / -0.47 | -1.75 / -0.67 | -3.37 [-4.02, -2.73] | 18% |
| 30% | 3620 of 12008 | -1.26 / -0.41 | -1.53 / -0.61 | -4.53 [-5.31, -3.72] | 28% |

**Decision status: CONTINUE.** the primary CI still includes 0; keep collecting until day 7.
