# DN auto-deleverage backtest (bars: 263520 = 183.0 days per market, c = $250 per venue)

Funding and basis ignored. Per row = worse of the two orientations, taken per metric (max trims/cost/liq/days, min OI and distance). OI/$ = avg notional per leg / $500 total collateral. Cost = deleverage-trim cost per day; regrow cost shown separately. Trims/day shown maker/taker.

## 5x per market

| rebal | mkt | OI/$ | trims/day mk/tk | trimmed $/day | delev cost $/day | regrow cost $/day | worst D % | liqs | days w/ trim |
|---|---|---|---|---|---|---|---|---|---|
| daily | BTC | 2.45 | 0.02/0.01 | 9 | 0.004 | 0.002 | 8.49 | 0 | 3/184 |
| daily | ETH | 2.38 | 0.09/0.01 | 24 | 0.008 | 0.006 | 9.26 | 0 | 8/184 |
| daily | SOL | 2.36 | 0.14/0.01 | 36 | 0.011 | 0.009 | 8.03 | 0 | 18/184 |
| never | BTC | 0.94 | 0.06/0.00 | 5 | 0.001 | 0.001 | 5.00 | 0 | 5/184 |
| never | ETH | 0.80 | 0.10/0.00 | 8 | 0.002 | 0.001 | 7.44 | 0 | 10/184 |
| never | SOL | 1.48 | 0.11/0.00 | 16 | 0.004 | 0.004 | 5.45 | 0 | 13/184 |

## 10x per market

| rebal | mkt | OI/$ | trims/day mk/tk | trimmed $/day | delev cost $/day | regrow cost $/day | worst D % | liqs | days w/ trim |
|---|---|---|---|---|---|---|---|---|---|
| daily | BTC | 4.54 | 0.31/0.02 | 146 | 0.041 | 0.036 | 4.41 | 0 | 32/184 |
| daily | ETH | 4.23 | 0.86/0.02 | 366 | 0.099 | 0.092 | 3.51 | 0 | 68/184 |
| daily | SOL | 3.95 | 1.27/0.02 | 517 | 0.141 | 0.129 | 1.94 | 0 | 103/184 |
| never | BTC | 1.08 | 0.26/0.00 | 25 | 0.006 | 0.003 | 3.53 | 0 | 27/184 |
| never | ETH | 0.67 | 0.54/0.02 | 31 | 0.011 | 0.005 | 3.20 | 0 | 53/184 |
| never | SOL | 0.77 | 0.89/0.01 | 61 | 0.016 | 0.012 | 3.57 | 0 | 80/184 |

## 20x per market

| rebal | mkt | OI/$ | trims/day mk/tk | trimmed $/day | delev cost $/day | regrow cost $/day | worst D % | liqs | days w/ trim |
|---|---|---|---|---|---|---|---|---|---|
| daily | BTC | 6.47 | 2.15/0.04 | 1,428 | 0.378 | 0.356 | 1.71 | 0 | 142/184 |
| daily | ETH | 5.13 | 2.94/0.13 | 1,839 | 0.537 | 0.457 | 0.98 | 0 | 163/184 |
| daily | SOL | 4.37 | 3.97/0.05 | 1,916 | 0.511 | 0.475 | 1.19 | 0 | 178/184 |
| never | BTC | 1.04 | 1.50/0.01 | 154 | 0.039 | 0.032 | 1.75 | 0 | 110/184 |
| never | ETH | 0.86 | 2.16/0.04 | 210 | 0.056 | 0.046 | 1.39 | 0 | 142/184 |
| never | SOL | 0.87 | 3.16/0.03 | 275 | 0.074 | 0.063 | 1.11 | 0 | 161/184 |

## Summary per leverage (sum / mean / min-max over the markets run)

| lev | rebal | mean OI/$ | trims/day mk/tk (sum) | trimmed $/day (sum) | delev cost $/day (sum) | regrow $/day (sum) | total cost (delev+regrow) % of collateral / 30d | total cost bps of avg notional / day | worst D % min..max | liqs (sum) |
|---|---|---|---|---|---|---|---|---|---|---|
| 5x | daily | 2.40 | 0.25/0.02 | 70 | 0.022 | 0.017 | 0.08% | 0.11 | 8.03..9.26 | 0 |
| 5x | never | 1.08 | 0.27/0.00 | 28 | 0.007 | 0.005 | 0.02% | 0.08 | 5.00..7.44 | 0 |
| 10x | daily | 4.24 | 2.44/0.05 | 1,030 | 0.281 | 0.257 | 1.08% | 0.85 | 1.94..4.41 | 0 |
| 10x | never | 0.84 | 1.69/0.03 | 116 | 0.033 | 0.021 | 0.11% | 0.42 | 3.20..3.57 | 0 |
| 20x | daily | 5.32 | 9.06/0.22 | 5,184 | 1.426 | 1.288 | 5.43% | 3.40 | 0.98..1.71 | 0 |
| 20x | never | 0.92 | 6.83/0.09 | 640 | 0.169 | 0.141 | 0.62% | 2.24 | 1.11..1.75 | 0 |

## Orientation detail (delev cost $/day | trims/day mk+tk | worst D %)

| lev | rebal | mkt | long-A/short-B | short-A/long-B |
|---|---|---|---|---|
| 5x | daily | BTC | 0.004 \| 0.03 \| 8.49 | 0.004 \| 0.03 \| 8.49 |
| 5x | daily | ETH | 0.008 \| 0.10 \| 9.26 | 0.008 \| 0.10 \| 9.26 |
| 5x | daily | SOL | 0.011 \| 0.14 \| 8.03 | 0.009 \| 0.14 \| 8.89 |
| 5x | never | BTC | 0.001 \| 0.06 \| 5.00 | 0.001 \| 0.06 \| 5.00 |
| 5x | never | ETH | 0.002 \| 0.10 \| 7.44 | 0.002 \| 0.10 \| 7.45 |
| 5x | never | SOL | 0.004 \| 0.10 \| 5.75 | 0.004 \| 0.11 \| 5.45 |
| 10x | daily | BTC | 0.041 \| 0.33 \| 4.41 | 0.041 \| 0.33 \| 4.41 |
| 10x | daily | ETH | 0.099 \| 0.86 \| 3.51 | 0.098 \| 0.87 \| 4.32 |
| 10x | daily | SOL | 0.131 \| 1.27 \| 2.28 | 0.141 \| 1.30 \| 1.94 |
| 10x | never | BTC | 0.006 \| 0.26 \| 3.53 | 0.006 \| 0.26 \| 3.53 |
| 10x | never | ETH | 0.011 \| 0.55 \| 3.20 | 0.011 \| 0.55 \| 3.21 |
| 10x | never | SOL | 0.016 \| 0.70 \| 3.95 | 0.015 \| 0.90 \| 3.57 |
| 20x | daily | BTC | 0.378 \| 2.19 \| 1.71 | 0.378 \| 2.18 \| 1.71 |
| 20x | daily | ETH | 0.537 \| 3.06 \| 0.98 | 0.537 \| 3.05 \| 0.99 |
| 20x | daily | SOL | 0.505 \| 4.02 \| 1.35 | 0.511 \| 4.03 \| 1.19 |
| 20x | never | BTC | 0.038 \| 1.51 \| 1.76 | 0.039 \| 1.51 \| 1.75 |
| 20x | never | ETH | 0.054 \| 2.21 \| 1.39 | 0.056 \| 2.17 \| 1.40 |
| 20x | never | SOL | 0.071 \| 2.69 \| 1.13 | 0.074 \| 3.20 \| 1.11 |
