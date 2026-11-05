# Quote-skew out-of-sample accumulation

Days analysed: 8 (7 full, at least 18 h); hours replayed: 160.1; confidence level used for the decision: 95% (final look).

Hours = time actually replayed (recorder outages excluded; span incl. gaps in the day file is larger).

| day (UTC) | hours | gaps | w2 base fills | w2 base P&L $/day | primary: change in P&L $/day | alpha OOS IC 5 s (BTC / ETH / SOL) |
|---|---|---|---|---|---|---|
| 2026-10-27 | 18.4 | 3 | 2058 | -11.2 | +5.1 | +0.20 / +0.10 / +0.18 |
| 2026-10-28 | 20.6 | 4 | 2502 | -11.0 | -1.5 | +0.22 / +0.11 / +0.20 |
| 2026-10-29 | 23.2 | 4 | 2378 | -23.8 | +17.8 | +0.16 / +0.11 / +0.17 |
| 2026-10-30 | 19.5 | 5 | 2353 | -10.9 | +0.8 | +0.15 / +0.11 / +0.14 |
| 2026-10-31 | 24.0 | 0 | 1357 | -1.5 | -0.7 | +0.16 / +0.14 / +0.23 |
| 2026-11-01 | 24.0 | 1 | 1385 | -3.0 | +0.7 | +0.19 / +0.20 / +0.26 |
| 2026-11-02 | 24.0 | 0 | 2566 | -6.8 | -0.3 | +0.17 / +0.14 / +0.19 |
| 2026-11-03 | 6.4 | 0 | 653 | -5.8 | +1.5 | +0.17 / +0.16 / +0.21 |

| variant vs w2_all_g1 | change in P&L $/day [CI] | change in 5 s mark-out bps [CI] | fills | volume $/day |
|---|---|---|---|---|
| w2_all_g1+shift1_pull95 (PRIMARY) | +3.07 [+0.01, +6.23] | +0.08 [+0.02, +0.13] | 12176 vs 15252 | 116,794 |
| w2_all_g1+pull95 | +2.52 [+0.00, +4.95] | +0.09 [+0.04, +0.14] | 12737 vs 15252 | 122,372 |
| w2_all_g1+shift1 | +2.17 [-0.73, +5.10] | -0.00 [-0.05, +0.04] | 15001 vs 15252 | 138,331 |

Days with a positive primary change: 5 of 8.

Fill-level check on the baseline fills (alpha taken before each fill):

IC(side x alpha, 5 s mark-out) = +0.221 [+0.201, +0.238], n = 15250 fills over 930 ten-minute blocks
IC(side x alpha, 30 s mark-out) = +0.107 [+0.088, +0.123], n = 15226 fills over 930 ten-minute blocks

| worst share of fills cut (by side x alpha) | fills cut | 5 s mark-out cut / kept (bps) | 30 s mark-out cut / kept (bps) | P&L of the cut fills ($/day, 30 s) [95% CI] | volume cut |
|---|---|---|---|---|---|
| 5% | 762 of 15226 | -2.55 / -0.54 | -2.86 / -0.69 | -1.38 [-1.77, -0.99] | 4% |
| 10% | 1525 of 15226 | -1.95 / -0.49 | -2.14 / -0.65 | -2.08 [-2.54, -1.62] | 9% |
| 20% | 3047 of 15226 | -1.44 / -0.44 | -1.64 / -0.59 | -3.30 [-3.87, -2.72] | 18% |
| 30% | 4578 of 15226 | -1.24 / -0.38 | -1.44 / -0.52 | -4.43 [-5.11, -3.70] | 28% |

**Decision status: PROVED.** primary P&L change and 5 s mark-out change both have CI lower bounds above 0.
