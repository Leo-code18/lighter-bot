# Quote-skew out-of-sample accumulation

Days analysed: 1 (1 full, at least 18 h); hours replayed: 18.5; confidence level used for the decision: 99% (interim look).

| day (UTC) | hours | gaps | w2 base fills | w2 base P&L $/day | primary: change in P&L $/day | alpha OOS IC 5 s (BTC / ETH / SOL) |
|---|---|---|---|---|---|---|
| 2026-10-27 | 18.5 | 3 | 2058 | -11.2 | +5.1 | +0.20 / +0.10 / +0.18 |

| variant vs w2_all_g1 | change in P&L $/day [CI] | change in 5 s mark-out bps [CI] | fills | volume $/day |
|---|---|---|---|---|
| w2_all_g1+shift1_pull95 (PRIMARY) | +5.02 [-0.72, +11.57] | +0.14 [-0.00, +0.29] | 1607 vs 2058 | 137,140 |
| w2_all_g1+pull95 | +2.89 [-2.34, +8.41] | +0.14 [+0.00, +0.28] | 1764 vs 2058 | 149,504 |
| w2_all_g1+shift1 | +3.29 [-2.31, +9.94] | +0.11 [-0.03, +0.25] | 1872 vs 2058 | 153,420 |

Days with a positive primary change: 1 of 1.

Fill-level check on the baseline fills (alpha taken before each fill):

IC(side x alpha, 5 s mark-out) = +0.254 [+0.209, +0.299], n = 2058 fills over 111 ten-minute blocks
IC(side x alpha, 30 s mark-out) = +0.132 [+0.082, +0.185], n = 2055 fills over 111 ten-minute blocks

| worst share of fills cut (by side x alpha) | fills cut | 5 s mark-out cut / kept (bps) | 30 s mark-out cut / kept (bps) | P&L of the cut fills ($/day, 30 s) [95% CI] | volume cut |
|---|---|---|---|---|---|
| 5% | 104 of 2055 | -1.81 / -0.55 | -2.35 / -0.64 | -0.93 [-1.60, -0.30] | 4% |
| 10% | 206 of 2055 | -1.66 / -0.50 | -2.28 / -0.55 | -2.26 [-3.60, -1.23] | 8% |
| 20% | 414 of 2055 | -1.41 / -0.42 | -1.63 / -0.49 | -3.44 [-4.97, -2.16] | 17% |
| 30% | 617 of 2055 | -1.26 / -0.34 | -1.49 / -0.39 | -4.82 [-6.72, -3.28] | 27% |

**Decision status: CONTINUE.** fewer than 3 full days yet (2 more needed).
