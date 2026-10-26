# DN auto-deleverage backtest (bars: 263522 = 183.0 days per market, c = $250 per venue)

Funding and basis ignored. Per row = worse of the two orientations, taken per metric (max trims/cost/liq/days, min OI and distance). OI/$ = avg notional per leg / $500 total collateral. Cost = deleverage-trim cost per day; regrow cost shown separately. Trims/day shown maker/taker.

## 2x per market

| rebal | mkt | OI/$ | trims/day mk/tk | trimmed $/day | delev cost $/day | regrow cost $/day | worst D % | liqs | days w/ trim |
|---|---|---|---|---|---|---|---|---|---|
| daily | LIT | 1.03 | 0.11/0.00 | 11 | 0.003 | 0.002 | 13.30 | 0 | 14/184 |
| never | LIT | 0.17 | 0.33/0.01 | 5 | 0.001 | 0.000 | 6.04 | 0 | 29/184 |

## 3x per market

| rebal | mkt | OI/$ | trims/day mk/tk | trimmed $/day | delev cost $/day | regrow cost $/day | worst D % | liqs | days w/ trim |
|---|---|---|---|---|---|---|---|---|---|
| daily | LIT | 1.35 | 0.74/0.02 | 84 | 0.023 | 0.019 | 4.78 | 0 | 69/184 |
| never | LIT | 0.20 | 0.91/0.01 | 10 | 0.003 | 0.001 | 5.22 | 0 | 72/184 |

## 5x per market

| rebal | mkt | OI/$ | trims/day mk/tk | trimmed $/day | delev cost $/day | regrow cost $/day | worst D % | liqs | days w/ trim |
|---|---|---|---|---|---|---|---|---|---|
| daily | LIT | 1.68 | 3.10/0.02 | 372 | 0.097 | 0.092 | -0.22 | 1 | 158/184 |
| never | LIT | 0.26 | 3.01/0.02 | 34 | 0.009 | 0.007 | -0.22 | 1 | 151/184 |

## Summary per leverage (sum / mean / min-max over the markets run)

| lev | rebal | mean OI/$ | trims/day mk/tk (sum) | trimmed $/day (sum) | delev cost $/day (sum) | regrow $/day (sum) | total cost (delev+regrow) % of collateral / 30d | total cost bps of avg notional / day | worst D % min..max | liqs (sum) |
|---|---|---|---|---|---|---|---|---|---|---|
| 2x | daily | 1.03 | 0.11/0.00 | 11 | 0.003 | 0.002 | 0.03% | 0.09 | 13.30..13.30 | 0 |
| 2x | never | 0.17 | 0.33/0.01 | 5 | 0.001 | 0.000 | 0.01% | 0.17 | 6.04..6.04 | 0 |
| 3x | daily | 1.35 | 0.74/0.02 | 84 | 0.023 | 0.019 | 0.25% | 0.63 | 4.78..4.78 | 0 |
| 3x | never | 0.20 | 0.91/0.01 | 10 | 0.003 | 0.001 | 0.02% | 0.38 | 5.22..5.22 | 0 |
| 5x | daily | 1.68 | 3.10/0.02 | 372 | 0.097 | 0.092 | 1.13% | 2.23 | -0.22..-0.22 | 1 |
| 5x | never | 0.26 | 3.01/0.02 | 34 | 0.009 | 0.007 | 0.10% | 1.26 | -0.22..-0.22 | 1 |

## Orientation detail (delev cost $/day | trims/day mk+tk | worst D %)

| lev | rebal | mkt | long-A/short-B | short-A/long-B |
|---|---|---|---|---|
| 2x | daily | LIT | 0.003 \| 0.11 \| 13.30 | 0.002 \| 0.06 \| 19.91 |
| 2x | never | LIT | 0.001 \| 0.34 \| 6.04 | 0.001 \| 0.22 \| 12.04 |
| 3x | daily | LIT | 0.023 \| 0.76 \| 4.78 | 0.013 \| 0.38 \| 10.52 |
| 3x | never | LIT | 0.003 \| 0.92 \| 5.22 | 0.002 \| 0.42 \| 6.38 |
| 5x | daily | LIT | 0.097 \| 3.13 \| -0.22 | 0.087 \| 2.31 \| 5.12 |
| 5x | never | LIT | 0.009 \| 3.03 \| -0.22 | 0.009 \| 1.20 \| 3.44 |
