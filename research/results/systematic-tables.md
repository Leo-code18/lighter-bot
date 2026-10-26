### T1 trend: walk-forward OOS 2022-01 to 2026-10 (best in-sample Sharpe picked every 6 months), fee 4.5 bps/side
| Universe / bars | k | net %/mo | $/mo on $2k | Sharpe [90% CI] | MDD | worst month | P(mean<=0) |
|---|---|---|---|---|---|---|---|
| BTC/ETH/SOL, 1d | 1 | 1.40 | 28 | 0.62 [-0.24, 1.47] | -33% | -18% | 0.17 |
| BTC/ETH/SOL, 1d | 2 | 3.00 | 60 | 0.61 [-0.25, 1.47] | -57% | -35% | 0.24 |
| BTC/ETH/SOL, 1d | 3 | 4.68 | 94 | 0.58 [-0.28, 1.45] | -76% | -51% | 0.35 |
| 10 majors, 1d | 1 | 0.40 | 8 | 0.18 [-0.66, 0.96] | -36% | -11% | 0.47 |
| 10 majors, 1d | 2 | 2.05 | 41 | 0.47 [-0.36, 1.29] | -55% | -23% | 0.32 |
| 10 majors, 1d | 3 | 3.81 | 76 | 0.59 [-0.31, 1.42] | -70% | -32% | 0.31 |
| BTC/ETH/SOL, 4h | 1 | 1.16 | 23 | 0.46 [-0.42, 1.31] | -38% | -20% | 0.28 |
| BTC/ETH/SOL, 4h | 2 | 2.88 | 58 | 0.50 [-0.36, 1.35] | -63% | -38% | 0.34 |
| BTC/ETH/SOL, 4h | 3 | 5.01 | 100 | 0.52 [-0.33, 1.38] | -79% | -52% | 0.41 |

### T2 trend: no-selection average of the whole menu (equal weight), same window, k=1
| Universe / bars | fee 0: net %/mo, Sharpe | fee 4.5: net %/mo, Sharpe [CI] | MDD (4.5) | worst month | turnover x equity/mo | break-even fee bps/side | slippage x2 at fee 4.5 |
|---|---|---|---|---|---|---|---|
| BTC/ETH/SOL, 1d | 0.81, 0.45 | 0.77, 0.43 [-0.36, 1.23] | -24% | -10% | 1.0 | 90 | 0.76 |
| 10 majors, 1d | 0.76, 0.49 | 0.72, 0.46 [-0.36, 1.29] | -22% | -11% | 0.8 | 92 | 0.71 |
| BTC/ETH/SOL, 4h | 1.58, 0.83 | 1.37, 0.71 [-0.15, 1.54] | -23% | -8% | 4.6 | 34 | 1.32 |

### T3 trend: calendar-year return, menu average vs always-long with identical sizing (k=1, fee 4.5)
| Year | Core 1d trend | Core 1d always-long | Basket 1d trend | Core 4h trend | Core 4h always-long |
|---|---|---|---|---|---|
| 2020 | 70.7% | 89.2% | 37.0% | 84.5% | 99.4% |
| 2021 | 73.7% | 102.1% | 59.4% | 67.8% | 92.4% |
| 2022 | -2.2% | -49.7% | -3.8% | -8.7% | -51.7% |
| 2023 | 19.5% | 120.4% | 14.8% | 57.2% | 138.7% |
| 2024 | 26.1% | 52.5% | 29.0% | 28.8% | 53.2% |
| 2025 | -2.8% | -6.9% | -3.1% | -4.8% | -2.1% |
| 2026 (to 26 Oct) | -3.4% | -14.9% | -0.6% | 6.7% | -13.3% |

### T4 trend: last 24 months on each venue's own prices + funding (equal-weight menu, 18 daily variants)
| Venue (window) | k | fee | months | net %/mo | Sharpe | MDD | funding drag %/mo |
|---|---|---|---|---|---|---|---|
| Binance prices+funding | 1 | 0.0 | 24 | 0.37 | 0.23 | -17% | -0.15 |
| Binance prices+funding | 2 | 0.0 | 24 | 0.41 | 0.15 | -37% | -0.29 |
| Binance prices+funding | 1 | 4.5 | 24 | 0.33 | 0.21 | -17% | -0.15 |
| Binance prices+funding | 2 | 4.5 | 24 | 0.31 | 0.12 | -38% | -0.29 |
| Hyperliquid prices+funding | 1 | 0.0 | 24 | 0.06 | 0.06 | -20% | -0.33 |
| Hyperliquid prices+funding | 2 | 0.0 | 24 | -0.26 | -0.04 | -44% | -0.66 |
| Hyperliquid prices+funding | 1 | 4.5 | 24 | 0.02 | 0.03 | -20% | -0.33 |
| Hyperliquid prices+funding | 2 | 4.5 | 24 | -0.36 | -0.07 | -45% | -0.66 |
| Lighter prices+funding | 1 | 0.0 | 13 | -0.67 | -0.41 | -16% | -0.06 |
| Lighter prices+funding | 2 | 0.0 | 13 | -1.78 | -0.51 | -32% | -0.13 |
| Lighter prices+funding | 1 | 4.5 | 13 | -0.71 | -0.44 | -16% | -0.06 |
| Lighter prices+funding | 2 | 4.5 | 13 | -1.89 | -0.54 | -33% | -0.13 |

### T5 trend: leverage (menu average, fee 4.5, 2022-26)
| Universe | k | net %/mo | Sharpe | MDD | worst month | liquidations in 18 (12) variants, 2019-26 |
|---|---|---|---|---|---|---|
| core 1d | 1 | 0.77 | 0.43 | -24% | -10% | 0 |
| core 1d | 2 | 1.43 | 0.36 | -45% | -21% | 0 |
| core 1d | 3 | 2.20 | 0.35 | -66% | -30% | 0 |
| core 4h | 1 | 1.37 | 0.71 | -23% | -8% | 0 |
| core 4h | 2 | 2.79 | 0.68 | -42% | -16% | 0 |
| core 4h | 3 | 4.35 | 0.66 | -59% | -23% | 0 |

### T6 trend: canonical pre-registered variants, OOS 2022-26, k=1, fee 4.5 (core / basket)
| Variant | core net %/mo | core Sharpe | core MDD | basket net %/mo | basket Sharpe | basket MDD |
|---|---|---|---|---|---|---|
| ma(20, 100) LS | 0.19 | 0.04 | -53% | 0.57 | 0.25 | -44% |
| dc(55) LS | -0.41 | -0.12 | -54% | 0.75 | 0.36 | -32% |

### X1 cross-sectional: walk-forward OOS 2022-01 to 2026-10, Binance prices + funding, point-in-time top-20 by volume
| G | fee | net %/mo | $/mo | Sharpe [90% CI] | MDD | worst month | P(mean<=0) |
|---|---|---|---|---|---|---|---|
| 1 | 0.0 | 2.91 | 58 | 0.70 [-0.01, 1.35] | -53% | -18% | 0.14 |
| 2 | 0.0 | 1.91 | 38 | 0.26 [-0.44, 0.96] | -100% | -100% | 0.82 |
| 3 | 0.0 | 2.01 | 40 | 0.31 [-0.40, 1.03] | -100% | -100% | 0.89 |
| 1 | 4.5 | 3.21 | 64 | 0.81 [0.14, 1.47] | -50% | -24% | 0.08 |
| 2 | 4.5 | 3.90 | 78 | 0.58 [-0.13, 1.23] | -89% | -43% | 0.40 |
| 3 | 4.5 | 1.45 | 29 | 0.26 [-0.45, 0.98] | -100% | -100% | 0.90 |

### X2 cross-sectional: robustness of the no-selection menu average (G=1, fee 4.5, OOS window unless noted)
| Test | net %/mo | Sharpe | MDD |
|---|---|---|---|
| Baseline (Binance, top-20, 5 legs) | 2.46 | 0.87 | -27% |
| Sub-period 2020-06-01..2022-01-01 | 5.41 | 2.53 | -15% |
| Sub-period 2022-01-01..2024-01-01 | 0.29 | 0.13 | -27% |
| Sub-period 2024-01-01..2025-01-01 | 1.36 | 0.84 | -15% |
| Sub-period 2025-01-01..2026-01-01 | 5.08 | 1.07 | -12% |
| Sub-period 2026-01-01..2026-11-01 | 5.85 | 1.80 | -14% |
| Sub-period 2024-10-27..2026-11-01 | 5.32 | 1.40 | -14% |
| Universe top10/legs3 | 1.89 | 0.82 | -24% |
| Universe top20/legs5 | 2.46 | 0.87 | -27% |
| Universe top40/legs10 | 1.51 | 0.83 | -18% |
| slip x1.0 (base 2.5 to 5 bps per side) | 2.46 | 0.87 | -27% |
| slip x2.0 (base 2.5 to 5 bps per side) | 2.15 | 0.76 | -30% |
| slip x4.0 (base 2.5 to 5 bps per side) | 1.53 | 0.55 | -37% |
| fee 0.0 bps/side | 2.85 | 1.00 | -25% |
| fee 1.5 bps/side | 2.72 | 0.96 | -26% |
| fee 4.5 bps/side | 2.46 | 0.87 | -27% |
| fee 9.0 bps/side | 2.07 | 0.73 | -31% |
| Only coins Lighter lists today (99 coins) | 0.88 | 0.69 | -17% |
| drop top-3 contributors | 0.57 | 0.34 | -27% |
| drop top-10 contributors | -0.88 | -0.51 | -46% |

Concentration: top-5 coins = 78% of the summed P&L; top 10 (summed daily % of equity): ALPACA 51, SIREN 36, PIPPIN 19, TRB 17, LAB 15, RIVER 12, REEF 11, SUI 10, NEIRO 8, BLZ 8.
Tails: worst day -7.7% of equity, best day +53%; short-leg names with high/open above +50% on 30 of 17978 short-days, above +100% on 5, max +315%.

### X3 cross-sectional on Lighter's own data (19 months, 16-variant average, top-15, 4 legs)
| G | fee | slippage | net %/mo | $/mo | Sharpe | MDD | price %/mo | funding %/mo |
|---|---|---|---|---|---|---|---|---|
| 1 | 0.0 | x1.0 | -0.87 | -17 | -0.76 | -19% | -0.81 | 0.25 |
| 1 | 0.0 | x2.0 | -1.17 | -23 | -1.03 | -24% | -0.81 | 0.25 |
| 1 | 4.5 | x1.0 | -1.25 | -25 | -1.11 | -25% | -0.81 | 0.25 |
| 1 | 4.5 | x2.0 | -1.54 | -31 | -1.38 | -29% | -0.82 | 0.25 |
| 2 | 0.0 | x1.0 | -1.86 | -37 | -0.78 | -37% | -1.63 | 0.50 |
| 2 | 0.0 | x2.0 | -2.45 | -49 | -1.06 | -44% | -1.65 | 0.50 |
| 2 | 4.5 | x1.0 | -2.61 | -52 | -1.14 | -46% | -1.65 | 0.50 |
| 2 | 4.5 | x2.0 | -3.20 | -64 | -1.41 | -52% | -1.67 | 0.50 |

Headline (G=1, fee 0): Sharpe 90% CI [-1.80, 0.23], P(mean<=0) = 0.92.

### X4 same signals, different P&L data (Lighter-listed coins ranked by Binance volume, top-15, 4 legs, G=1, fee 0, 2025-03 to 2026-10)
| P&L computed on | net %/mo | Sharpe | price %/mo | funding %/mo |
|---|---|---|---|---|
| Binance prices + Binance funding | 2.55 | 1.54 | 1.20 | 1.73 |
| Lighter prices + Lighter funding | 0.50 | 0.37 | 0.23 | 0.59 |
| Lighter prices + Binance funding | 0.75 | 0.55 | 0.22 | 0.87 |
| Binance prices + Lighter funding | 1.34 | 0.87 | 1.17 | 0.59 |

### F1 funding extremes: forward return by funding-percentile bucket (3-day mean funding, rolling 365d percentile), pooled over assets, bps (SE)
| Bucket | BTC/ETH/SOL 1d | 3d | 7d | 10 majors 1d | 3d | 7d |
|---|---|---|---|---|---|---|
| <=10% | 16 (18) | 57 (46) | 153 (109) | 10 (11) | 37 (28) | 125 (66) |
| 10-30% | 11 (11) | 13 (31) | 5 (68) | 6 (6) | 13 (19) | 12 (44) |
| 30-70% | 16 (8) | 63 (24) | 153 (61) | 14 (7) | 39 (19) | 101 (42) |
| 70-90% | 20 (11) | 48 (35) | 162 (91) | 32 (8) | 112 (25) | 286 (82) |
| >=90% | 51 (17) | 143 (52) | 303 (125) | 56 (13) | 143 (45) | 316 (125) |

### F2 funding tilts: walk-forward OOS 2022-26, k=1
| Universe | fee | net %/mo | Sharpe [CI] | MDD | worst month | menu average net %/mo |
|---|---|---|---|---|---|---|
| BTC/ETH/SOL | 0.0 | -0.50 | -0.28 [-0.98, 0.43] | -49% | -19% | -0.50 |
| BTC/ETH/SOL | 4.5 | -0.52 | -0.29 [-0.99, 0.41] | -49% | -19% | -0.52 |
| 10 majors | 0.0 | -0.27 | -0.20 [-0.89, 0.52] | -40% | -16% | -0.38 |
| 10 majors | 4.5 | -0.29 | -0.21 [-0.90, 0.50] | -40% | -16% | -0.39 |

Family means, core, k=1, fee 0, OOS (%/mo): contrarian A price -0.66 / funding +0.19; short-only As -1.05 / +0.15; collect-funding B -0.25 / +0.09.

| Year | BTC funding APR % | ETH | SOL |
|---|---|---|---|
| 2019 | 7.4 | 8.9 | n/a |
| 2020 | 17.2 | 27.4 | -12.4 |
| 2021 | 30.6 | 37.5 | 28.6 |
| 2022 | 4.2 | 0.8 | -38.1 |
| 2023 | 7.9 | 8.3 | 1.4 |
| 2024 | 11.9 | 12.9 | 13.6 |
| 2025 | 5.1 | 4.9 | 0.4 |
| 2026 | 3.0 | 2.1 | -0.7 |

Venue check (equal-weight 12-variant menu, k=1; windows start where each venue has 200 days of funding):
- Binance, fee 0.0: from 2024-10-27, 24 months, net 0.06 %/mo, Sharpe 0.11, MDD -7%
- Binance, fee 4.5: from 2024-10-27, 24 months, net 0.05 %/mo, Sharpe 0.09, MDD -7%
- Hyperliquid, fee 0.0: from 2025-03-05, 20 months, net 0.20 %/mo, Sharpe 0.32, MDD -9%
- Hyperliquid, fee 4.5: from 2025-03-05, 20 months, net 0.19 %/mo, Sharpe 0.30, MDD -9%
- Lighter, fee 0.0: from 2025-08-05, 15 months, net -0.48 %/mo, Sharpe -0.68, MDD -11%
- Lighter, fee 4.5: from 2025-08-05, 15 months, net -0.49 %/mo, Sharpe -0.71, MDD -11%

### N1 new listings: price path from the day-1 open (short-side view), share of listings that fell
| Venue | n | mean 7d | median 7d | down 7d | mean 14d | median 14d | median 30d | funding APR days 0-2, median |
|---|---|---|---|---|---|---|---|---|
| Binance/crypto | 579 | -2.2% | -12.1% | 68% | -0.7% | -14.9% | -21.7% | 9% |
| HL/crypto | 140 | -1.1% | -11.4% | 62% | 1.0% | -9.7% | -15.2% | 21% |
| Lighter/crypto | 108 | -1.8% | -6.2% | 69% | -5.2% | -7.1% | -15.5% | 7% |
| Lighter/other | 85 | 1.4% | 0.7% | 41% | 0.7% | -0.3% | -1.7% | 6% |

### N2 new listings: canonical rule = short at day-1 open, cover after 7 days, unfiltered (net per trade; fee 4.5 + slippage 30 bps/side)
| Venue | half | n | mean net | median net | win % | worst decile | squeeze > +30% | squeeze > +50% | t |
|---|---|---|---|---|---|---|---|---|---|
| Binance/crypto | all | 579 | 0.27% | 10.5% | 67 | -41% | 34% | 19% | 0.13 |
| Binance/crypto | 1st half | 288 | 0.46% | 8.3% | 65 | -34% | 29% | 15% | 0.20 |
| Binance/crypto | 2nd half | 291 | 0.08% | 13.6% | 68 | -56% | 39% | 23% | 0.03 |
| HL/crypto | all | 140 | 0.57% | 11.6% | 61 | -56% | 39% | 24% | 0.18 |
| HL/crypto | 1st half | 70 | -8.63% | 3.1% | 51 | -61% | 39% | 27% | -1.93 |
| HL/crypto | 2nd half | 70 | 9.78% | 17.1% | 71 | -39% | 40% | 21% | 2.36 |
| Lighter/crypto | all | 108 | 1.06% | 5.6% | 69 | -26% | 21% | 17% | 0.31 |
| Lighter/crypto | 1st half | 54 | 6.42% | 5.8% | 76 | -8% | 11% | 6% | 3.00 |
| Lighter/crypto | 2nd half | 54 | -4.30% | 4.5% | 61 | -43% | 31% | 28% | -0.66 |

### N3 new listings: variant picked on the first half of pooled crypto events, scored on the second half
| Cost scenario | cut | picked variant (entry day, hold, filter, hedged) | train mean net | test mean net | test n | test win % | test t |
|---|---|---|---|---|---|---|---|
| fee 0.0, slippage 10.0 bps | 2025-02-15 | [1, 3, 'fund_hi', False] | 5.97% (n=91) | -3.09% | 94 | 64 | -0.64 |
| fee 0.0, slippage 30.0 bps | 2025-02-15 | [1, 3, 'fund_hi', False] | 5.57% (n=91) | -3.49% | 94 | 64 | -0.73 |
| fee 4.5, slippage 10.0 bps | 2025-02-15 | [1, 3, 'fund_hi', False] | 5.88% (n=91) | -3.18% | 94 | 64 | -0.66 |
| fee 4.5, slippage 30.0 bps | 2025-02-15 | [1, 3, 'fund_hi', False] | 5.48% (n=91) | -3.58% | 94 | 64 | -0.74 |

### T-D time of day / weekend: walk-forward by year 2021-26 (1x, net %/mo; Sharpe) at fee 0 and 4.5; buy-and-hold for reference
| Asset | Buy&hold | H3-LF fee0 | H3-LF fee4.5 | H3-LS fee0 | WK-flat fee0 | WK-only fee0 | WK-only fee4.5 |
|---|---|---|---|---|---|---|---|
| BTC | 1.86; 0.40 | 0.30; 0.17 | -5.55; -3.34 | -1.51; -0.65 | 1.35; 0.31 | 0.38; 0.23 | -0.02; -0.00 |
| ETH | 2.95; 0.49 | -2.00; -0.79 | -8.92; -3.81 | -4.03; -1.19 | 1.44; 0.27 | 1.45; 0.53 | 1.06; 0.38 |
| SOL | 13.62; 1.16 | -1.54; -0.47 | -8.81; -2.77 | -4.68; -0.98 | 7.80; 0.75 | 4.78; 1.05 | 4.37; 0.95 |

### Z trials
Trials: {"trend": {"trend-core-1d": 18, "trend-basket-1d": 18, "trend-core-4h": 12}, "funding": {"funding-core": 12, "funding-basket": 12}, "newlist": {"newlist": 18}, "tod": {"tod": 18}, "xs": {"xs-binance": 16}}
