# Paper summary (final)

### tn_w3

| metric | value |
|---|---|
| run length (h) | 4.27 |
| fills (buys / sells) | 89 (47 / 42) |
| fills per hour | 20.83 |
| filled volume (USD) | 7,412.84 |
| estimated volume per day (USD) | 41,636 |
| net P&L (USD, marked to mid) | 2.624 |
| P&L per day (USD, extrapolated) | 14.74 |
| max drawdown (USD) | 0.092 |
| P&L per $1M volume (USD) | 354 |
| mean edge vs fair at fill (bps) | 3.49 |
| mean mark-out 1s (bps, n=89) | 3.60 |
| mean mark-out 5s (bps, n=89) | 3.59 |
| mean mark-out 30s (bps, n=89) | 3.70 |

| market | fills | buys | sells | volume USD | inv min | inv max | mean abs inv | quoted both sides % |
|---|---|---|---|---|---|---|---|---|
| BTC | 47 | 24 | 23 | 3,877.57 | -188.1 | 152.1 | 92.1 | 31.3 |
| ETH | 42 | 23 | 19 | 3,535.28 | -164.7 | 168.4 | 88.9 | 35.2 |
| SOL | 0 | 0 | 0 | 0 | 0.0 | 0.0 | - | 91.6 |

ops sent: {'place': 107, 'modify': 485, 'cancel': 13, 'batches': 338}, vetoes: {}, budget-deferred rounds: 797

### tn_w3_all

| metric | value |
|---|---|
| run length (h) | 4.27 |
| fills (buys / sells) | 81 (40 / 41) |
| fills per hour | 18.96 |
| filled volume (USD) | 7,051.91 |
| estimated volume per day (USD) | 39,607 |
| net P&L (USD, marked to mid) | 2.344 |
| P&L per day (USD, extrapolated) | 13.17 |
| max drawdown (USD) | 0.010 |
| P&L per $1M volume (USD) | 332 |
| mean edge vs fair at fill (bps) | 2.89 |
| mean mark-out 1s (bps, n=74) | 3.47 |
| mean mark-out 5s (bps, n=74) | 3.55 |
| mean mark-out 30s (bps, n=73) | 3.67 |

| market | fills | buys | sells | volume USD | inv min | inv max | mean abs inv | quoted both sides % |
|---|---|---|---|---|---|---|---|---|
| BTC | 41 | 20 | 21 | 3,547.31 | -79.4 | 56.4 | 34.9 | 44.5 |
| ETH | 40 | 20 | 20 | 3,504.60 | -87.9 | 116.0 | 52.4 | 33.2 |
| SOL | 0 | 0 | 0 | 0 | 0.0 | 0.0 | - | 71.7 |

ops sent: {'place': 146, 'modify': 300, 'cancel': 64, 'batches': 287}, vetoes: {}, budget-deferred rounds: 498
