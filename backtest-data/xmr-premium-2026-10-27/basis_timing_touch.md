
## Replay at executable prices: touch-20261030-0946.csv

32101 one-second rows, 4.0 h; dYdX spread median 11.3 bps, p90 72.9; mid basis mean -0.3 bps. A decision every 60 s after 1 h of warm-up.

| Side | k | n | Gain at the mid (bps) | Gain at executable prices (bps) | 95% CI (exec) | Better / worse (exec) | Exec under the 60 bps entry guard (bps) | dYdX spread at the fill, immediate / timed (bps) | Mean wait (min) |
|---|---|---|---|---|---|---|---|---|---|
| entry (sell dYdX, buy Lighter) | 0.5 | 120 | +12.98 | +9.40 | +-6.79 | 57% / 27% | +4.81 +-2.95 | 33.8 / 40.6 | 0.3 |
| entry (sell dYdX, buy Lighter) | 1 | 120 | +20.40 | +9.50 | +-7.90 | 56% / 40% | +6.61 +-2.95 | 33.8 / 54.1 | 1.5 |
| entry (sell dYdX, buy Lighter) | 1.5 | 120 | +30.80 | +9.95 | +-9.00 | 53% / 44% | +6.34 +-3.04 | 33.8 / 74.1 | 3.7 |
| entry (sell dYdX, buy Lighter) | 2 | 120 | +34.40 | -2.78 | +-12.70 | 65% / 34% | +13.85 +-3.40 | 33.8 / 102.2 | 14.5 |
| exit (buy dYdX, sell Lighter) | 0.5 | 120 | +16.09 | -0.73 | +-2.46 | 40% / 42% | n/a (exits are not guarded) | 33.8 / 67.5 | 0.3 |
| exit (buy dYdX, sell Lighter) | 1 | 120 | +27.70 | -2.58 | +-3.12 | 32% / 56% | n/a (exits are not guarded) | 33.8 / 94.1 | 1.4 |
| exit (buy dYdX, sell Lighter) | 1.5 | 120 | +40.49 | -1.29 | +-4.02 | 38% / 55% | n/a (exits are not guarded) | 33.8 / 117.7 | 2.5 |
| exit (buy dYdX, sell Lighter) | 2 | 120 | +47.90 | -6.18 | +-4.68 | 24% / 68% | n/a (exits are not guarded) | 33.8 / 142.0 | 3.6 |
