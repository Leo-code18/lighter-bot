# XMR premium trade: backtest of short dYdX XMR / long Lighter (or Hyperliquid) XMR (27 Oct 2026)

Research only: public, unauthenticated endpoints; no accounts, keys or orders. Code: `tools\xmr_data.py` (fetchers), `tools\xmr_backtest.py` (simulation, subcommands `check coverage hold grid walk stress impact report selftest all`, plain Python). Candles and order-book samples are in `data\cache\xmr\` (git-ignored); this folder holds the three funding CSVs and the result tables.

**Tags.** (M) = measured directly from fetched data (funding, prices, basis, books, coverage). (E) = estimate: anything that depends on the modelled costs, fills, margin behaviour or transfer timing, i.e. every simulated P&L, liquidation and expected $/month.

**The trade.** Short XMR on dYdX v4 (its funding has no interest floor and is set by a thin book), long XMR on a hedge venue (Lighter mainnet market 77: 0 fee; or Hyperliquid: 4.5 bps taker), equal notional, taker entries and exits, held for weeks. Net carry = qty x price x (dYdX rate - hedge rate) each hour.

## 0. How it is simulated

| Item | Setting |
|---|---|
| Timeline | Hourly ticks. A decision at tick i uses only data stamped <= i; the order fills at the close of the 1-minute bar starting at tick i; funding is credited from tick i+1; an exit at tick j still receives tick j's funding |
| Funding | Per-hour fraction, positive = longs pay shorts, on all three venues. dYdX `rate` per hour (verified on-chain by the recheck); Lighter `rate` is percent per hour with direction long/short (short = negative); Hyperliquid fraction per hour. Missing hours are forward-filled (counts in section 1) |
| Capital | $1,000 (also $1,500) notional per leg; leverage 1.5x / 2x / 3x per venue; collateral per venue = notional / leverage x 1.15 |
| Margin | dYdX IMF 20% / MMF 10%; Lighter IMF 10% / MMF 6%; Hyperliquid max 5x, MMF about 10% (E). Each venue is marked every minute at the adverse extreme of its leg (high for the dYdX short, low for the long). The hourly high/low screens the hour; only flagged hours are replayed minute by minute (exact, just faster) |
| Top-up | When a leg's margin cushion (equity - maintenance, at the adverse extreme) falls below 40% of its initial cushion ratio x current notional, funds move from the other venue to equalise cushion / notional across the two venues, capped so the donor keeps at least 50% of its own initial cushion ratio, and skipped if smaller than max($5, 20% of the need). The transfer arrives after 45 minutes (12 h in a stress) and costs $1; one transfer per recipient in flight. A first version that restored the recipient to 100% and let the donor fall to its own trigger ping-ponged (up to 37 transfers in 90 days, $1 each) and was replaced |
| Liquidation | Equity under maintenance at the adverse extreme = that leg is liquidated (realised at the extreme, plus a 1% of notional liquidation fee); the other leg is closed on the same minute at taker cost + 5 bps |
| Auto-deleverage (ADL) variant | When either leg's liquidation distance falls below 3 x the trailing 1 h range (floor 1.5%), both legs are trimmed by the factor that restores 1.25 x that threshold, at taker cost. Not re-added afterwards |
| Costs, one way | dYdX 5.0 bps taker + 25 bps half-spread; Lighter 0 fee + 2.6 bps slippage; Hyperliquid 4.5 + 0.8 bps; plus 2 bps basis per round trip. "Slippage x2 / x4" multiplies the spread and slippage parts, not the fees. Round trip dYdX+Lighter 67.2 bps, dYdX+HL 72.6 bps (E; the recheck saw dYdX XMR spreads of 6-127 bps) |
| Level rule | Enter when the trailing-W mean of (dYdX - hedge funding), annualised, exceeds round-trip cost x 8760 / H + M (H = 336 h, so the cost level is 17.5 %APR for Lighter, 18.9 for HL); exit when the trailing mean has stayed below the cost level for N consecutive hours; 12 h cooldown. Grid W in {72, 168, 336} h, M in {0, 10, 20} %APR, N in {12, 24, 48, 96} h. The rule uses the nominal cost, never retuned for a stress |
| Walk-forward | Train 90 days, pick the (W, M, N) with the best train net $ (flat if none made money), apply to the next 30 days, step 30 days; the position carries across windows and the exit rule switches to the new parameters. Stitched out-of-sample P&L |

**Price reference (deviation from the brief, on purpose).** Hyperliquid keeps only the latest 5,000 candles per interval (1m = 3.5 days, 5m = 17 days, 15m = 52 days, 1h = 208 days), so it cannot mark a 330-day history at one minute. The wick and liquidation tests use **Binance XMRUSDT perpetual 1-minute bars** (public klines, true 1-minute bars for the whole overlap history from 5 Sep 2025). Hyperliquid candles at 1m/5m/15m/1h and dYdX candles at 1h/1m are used to check that the reference does not understate venue wicks (wick reference check in section 2). dYdX's own liquidations use its oracle, not its book. The two legs share one reference price, so price P&L of the pair cancels except when a leg is liquidated or trimmed; the dYdX-vs-reference basis is carried as the 2 bps allowance and measured separately in sections 2 and 3.

## 1. Data coverage (M)

| series | first hour (UTC) | last hour (UTC) | rows | expected | missing |
|---|---|---|---|---|---|
| dydx funding (M) | 2024-07-04 07:00 | 2026-10-27 06:00 | 20276 | 20280 | 4 |
| lighter funding (M) | 2025-09-08 14:00 | 2026-10-27 06:00 | 9929 | 9929 | 0 |
| hl funding (M) | 2026-01-15 09:00 | 2026-10-27 06:00 | 6838 | 6838 | 0 |
| Binance XMRUSDT 1m (M) | 2025-09-05 00:00 | 2026-10-27 06:16 | 600857 | 600857 | 0 |
| dYdX candles 1h (M) | 2024-07-05 15:00 | 2026-10-27 06:00 | 20245 | 20248 | 3 |
| dYdX candles 1m (M) | 2026-10-23 05:39 | 2026-10-27 06:18 | 5800 | 5800 | 0 |
| HL candles 1h (M) | 2026-04-01 22:00 | 2026-10-27 06:00 | 5001 | 5001 | 0 |
| HL candles 15m (M) | 2026-09-05 03:15 | 2026-10-27 06:15 | 5005 | 5005 | 0 |
| HL candles 5m (M) | 2026-10-09 20:30 | 2026-10-27 06:15 | 5014 | 5014 | 0 |
| HL candles 1m (M) | 2026-10-23 17:46 | 2026-10-27 06:19 | 5074 | 5074 | 0 |

Funding rows are hourly, `rate_1h` = fraction per hour, positive = longs pay. Missing hours inside a venue's range are forward-filled in the simulation (count above). Fetched series equal the cached research series on the overlap:

| venue | research rows (XMR) | fetched rows | common hours | differing (>1e-9) | max abs diff | research first | research last |
|---|---|---|---|---|---|---|---|
| dydx | 4442 | 20276 | 4442 | 0 | 0.00e+00 | 2026-04-24 16:00 | 2026-10-26 17:00 |
| lighter | 4434 | 9929 | 4434 | 0 | 0.00e+00 | 2026-04-24 17:00 | 2026-10-26 16:00 |
| hl | 4442 | 6838 | 4442 | 0 | 0.00e+00 | 2026-04-24 16:00 | 2026-10-26 17:00 |

## 2. Premium by month, %APR (M)

Mean / median of the hourly funding annualised (hourly x 8760). Spread = dYdX minus the hedge venue, same hours. dYdX has the longest history; Lighter (market 77) starts 8 Sep 2025; Hyperliquid 15 Jan 2026; dYdX 4 Jul 2024.

| month | dYdX hours | dYdX mean | dYdX median | Lighter mean | Lighter median | HL mean | HL median | spread vs Lighter | spread vs HL | % hrs dYdX > Lighter | % hrs dYdX = 0 | dYdX p90 |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 2024-07 | 665 | -4.50 | 0.00 |  |  |  |  |  |  |  | 49.92 | 0.00 |
| 2024-08 | 744 | 4.49 | 0.00 |  |  |  |  |  |  |  | 67.34 | 21.80 |
| 2024-09 | 720 | 1.17 | 0.00 |  |  |  |  |  |  |  | 93.61 | 0.00 |
| 2024-10 | 744 | 44.71 | 0.00 |  |  |  |  |  |  |  | 81.32 | 119.58 |
| 2024-11 | 720 | 185.44 | 0.00 |  |  |  |  |  |  |  | 55.97 | 696.28 |
| 2024-12 | 744 | 146.19 | 0.00 |  |  |  |  |  |  |  | 76.34 | 657.88 |
| 2025-01 | 744 | 11.72 | 0.00 |  |  |  |  |  |  |  | 94.62 | 0.00 |
| 2025-02 | 672 | 16.62 | 0.00 |  |  |  |  |  |  |  | 93.01 | 0.00 |
| 2025-03 | 744 | 10.78 | 10.95 |  |  |  |  |  |  |  | 6.59 | 10.95 |
| 2025-04 | 720 | 10.26 | 10.95 |  |  |  |  |  |  |  | 0.00 | 10.95 |
| 2025-05 | 744 | 10.77 | 10.95 |  |  |  |  |  |  |  | 0.00 | 10.95 |
| 2025-06 | 720 | 10.48 | 10.95 |  |  |  |  |  |  |  | 0.00 | 10.95 |
| 2025-07 | 744 | 10.73 | 10.95 |  |  |  |  |  |  |  | 0.00 | 10.95 |
| 2025-08 | 744 | 14.88 | 10.95 |  |  |  |  |  |  |  | 0.00 | 11.17 |
| 2025-09 | 720 | 9.31 | 10.95 | 20.37 | 10.51 |  |  | -11.61 |  | 73.79 | 0.00 | 10.95 |
| 2025-10 | 740 | 241.68 | 10.95 | 27.45 | 10.51 |  |  | 214.01 |  | 71.35 | 0.00 | 773.28 |
| 2025-11 | 720 | 119.40 | 30.55 | 56.24 | 10.51 |  |  | 63.16 |  | 61.81 | 22.64 | 336.95 |
| 2025-12 | 744 | 127.92 | 0.00 | 23.45 | 10.51 |  |  | 104.47 |  | 32.80 | 66.40 | 559.23 |
| 2026-01 | 744 | 63.02 | 0.00 | 34.25 | 10.51 | 25.88 | 10.95 | 28.76 | 22.34 | 31.05 | 58.60 | 152.00 |
| 2026-02 | 672 | 39.23 | 0.00 | 15.98 | 10.51 | 13.76 | 10.95 | 23.25 | 25.47 | 20.39 | 76.64 | 167.28 |
| 2026-03 | 744 | 118.49 | 15.71 | 12.46 | 10.51 | 13.98 | 10.95 | 106.03 | 104.51 | 56.72 | 33.47 | 344.84 |
| 2026-04 | 720 | 31.59 | 0.00 | 31.93 | 10.51 | 29.00 | 10.95 | -0.34 | 2.60 | 15.83 | 66.67 | 85.20 |
| 2026-05 | 744 | 7.39 | 0.00 | 39.26 | 10.51 | 37.61 | 10.95 | -31.87 | -30.23 | 5.91 | 67.74 | 13.95 |
| 2026-06 | 720 | 100.58 | 6.08 | 21.12 | 10.51 | 31.10 | 10.95 | 79.45 | 69.48 | 47.50 | 38.89 | 357.91 |
| 2026-07 | 744 | 67.69 | 12.76 | 15.59 | 10.51 | 20.04 | 10.95 | 52.11 | 47.65 | 50.27 | 29.03 | 214.51 |
| 2026-08 | 744 | 96.31 | 37.78 | 36.90 | 10.51 | 48.04 | 10.95 | 59.41 | 48.27 | 58.33 | 22.58 | 261.96 |
| 2026-09 | 720 | 87.85 | 19.82 | 34.49 | 10.51 | 34.60 | 10.95 | 53.36 | 53.25 | 47.22 | 27.64 | 255.69 |
| 2026-10 | 631 | 83.64 | 61.76 | 8.57 | 10.51 | 18.29 | 10.95 | 75.06 | 65.35 | 74.17 | 19.02 | 203.01 |

Basis, dYdX order-book mid at the hour close minus Binance XMRUSDT at the same instant, and Hyperliquid 1h close minus Binance (bps, M):

| month | dYdX hrs | dYdX mean bps | dYdX sd bps | mean when dYdX funding > 1e-4/h | mean when <= 1e-4/h | HL hrs | HL mean bps | HL sd bps |
|---|---|---|---|---|---|---|---|---|
| 2025-09 | 624 | -6.7 | 21.3 |  | -6.7 | 0 |  |  |
| 2025-10 | 741 | 57.8 | 119.9 | 143.0 | 5.8 | 0 |  |  |
| 2025-11 | 719 | 61.5 | 57.4 | 84.5 | 46.9 | 0 |  |  |
| 2025-12 | 744 | 146.9 | 156.7 | 262.3 | 107.8 | 0 |  |  |
| 2026-01 | 744 | 77.5 | 182.7 | 191.6 | 56.6 | 0 |  |  |
| 2026-02 | 672 | 61.1 | 236.6 | 214.0 | 35.9 | 0 |  |  |
| 2026-03 | 744 | 195.5 | 170.2 | 282.4 | 166.1 | 0 |  |  |
| 2026-04 | 720 | 246.8 | 167.9 | 350.1 | 235.6 | 698 | 2.2 | 5.8 |
| 2026-05 | 744 | 23.6 | 131.2 | 92.7 | 21.3 | 744 | 4.1 | 5.8 |
| 2026-06 | 720 | 171.2 | 299.3 | 321.9 | 95.8 | 720 | 5.3 | 6.6 |
| 2026-07 | 744 | 124.7 | 114.6 | 164.4 | 110.2 | 744 | 3.8 | 6.3 |
| 2026-08 | 744 | 58.5 | 105.8 | 95.3 | 37.4 | 744 | 3.2 | 5.6 |
| 2026-09 | 720 | 38.3 | 70.7 | 74.8 | 20.4 | 720 | -2.9 | 5.4 |
| 2026-10 | 630 | 34.2 | 40.5 | 50.7 | 23.5 | 630 | 1.2 | 4.8 |

How concentrated the carry is (spread = dYdX - hedge, hourly, whole overlap; %APR; M):

| hedge | hours | mean spread | median spread | top 5% of hours = % of carry | top 10% hours | top 25% hours | last 90 d mean | last 90 d median | last 30 d mean | last 30 d median | % hours negative, last 90 d |
|---|---|---|---|---|---|---|---|---|---|---|---|
| lighter | 9925 | 59.8 | -9.2 | 64 | 91 | 125 | 60.8 | 22.8 | 77.6 | 56.4 | 41 |
| hl | 6838 | 41.6 | -10.9 | 69 | 98 | 139 | 54.6 | 20.2 | 69.6 | 53.2 | 41 |

Wick reference check: venue candle extremes versus the Binance XMRUSDT reference over the same bars, bps (M). Positive high diff = the venue printed a higher high than Binance; negative low diff = a lower low:

| comparison | bars | mean high diff | p95 abs high diff | max high diff | mean low diff | p95 abs low diff | min low diff | mean close diff | sd close diff |
|---|---|---|---|---|---|---|---|---|---|
| HL 1h vs Binance | 5000 | 0.6 | 14.6 | 106.1 | 4.8 | 18.7 | -141.3 | 2.4 | 6.3 |
| HL 15m vs Binance | 5004 | -2.8 | 13.6 | 48.5 | 1.1 | 13.9 | -141.3 | -0.8 | 5.3 |
| HL 5m vs Binance | 5013 | -1.1 | 11.5 | 51.2 | 3.4 | 13.7 | -167.9 | 1.2 | 5.1 |
| HL 1m vs Binance | 5071 | -0.1 | 8.2 | 60.6 | 2.8 | 9.9 | -139.5 | 1.6 | 4.0 |
| dYdX 1h (candles with trades) vs Binance | 4403 | 23.6 | 428.9 | 1958.4 | 73.0 | 341.1 | -1935.7 | 42.2 | 166.2 |
| dYdX 1m (candles with trades) vs Binance | 342 | -0.6 | 41.6 | 556.8 | 14.2 | 63.8 | -324.7 | 5.7 | 22.4 |

## 3. Parameter-free hold: open at every daily start, hold 30/60/90 days, one round trip, taker fills (E)

Net $ after funding, modelled costs (dYdX 5 bps + 25 bps half-spread; Lighter 2.6 bps; HL 4.5 + 0.8 bps; 2 bps basis), top-ups and liquidations. Starts overlap, so % positive is over overlapping windows (effective independent samples = days of history / hold). Capital = 2 x notional / leverage x 1.15.

| hedge | $/leg | lev | hold d | starts | p10 $ | p50 $ | p90 $ | % pos | p50 $/mo | p50 %/mo on collateral | p50 gross carry $ (M) | p50 cost $ | liq starts | liq starts + ADL | top-ups mean / max | p50 net with ADL $ |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| lighter | 1000.0 | 1.5 | 30 | 384 | -17.7 | 39.9 | 102.7 | 82 | 40.5 | 2.64 | 48.1 | 7.0 | 0 | 0 | 0.6 / 8 | 38.1 |
| lighter | 1000.0 | 1.5 | 60 | 354 | 12.1 | 99.5 | 211.0 | 92 | 50.5 | 3.29 | 108.3 | 7.2 | 0 | 0 | 1.8 / 19 | 88.8 |
| lighter | 1000.0 | 1.5 | 90 | 324 | 33.3 | 132.5 | 257.2 | 100 | 44.8 | 2.92 | 145.0 | 6.9 | 0 | 0 | 3.5 / 20 | 120.5 |
| lighter | 1500.0 | 1.5 | 30 | 384 | -26.6 | 60.2 | 154.1 | 82 | 61.0 | 2.65 | 72.1 | 10.5 | 0 | 0 | 0.6 / 8 | 57.1 |
| lighter | 1500.0 | 1.5 | 60 | 354 | 20.7 | 149.9 | 317.0 | 92 | 76.0 | 3.31 | 162.4 | 10.8 | 0 | 0 | 1.8 / 18 | 133.7 |
| lighter | 1500.0 | 1.5 | 90 | 324 | 50.0 | 202.1 | 386.3 | 100 | 68.3 | 2.97 | 217.4 | 10.3 | 0 | 0 | 3.5 / 19 | 182.6 |
| lighter | 1000.0 | 2.0 | 30 | 384 | -18.0 | 39.9 | 102.4 | 82 | 40.5 | 3.52 | 48.1 | 7.0 | 0 | 0 | 1.2 / 17 | 31.4 |
| lighter | 1000.0 | 2.0 | 60 | 354 | 6.7 | 97.6 | 210.4 | 91 | 49.5 | 4.31 | 108.3 | 7.2 | 0 | 0 | 3.2 / 26 | 73.7 |
| lighter | 1000.0 | 2.0 | 90 | 324 | 30.8 | 129.3 | 255.1 | 100 | 43.7 | 3.80 | 145.0 | 6.9 | 0 | 0 | 6.5 / 33 | 91.7 |
| lighter | 1500.0 | 2.0 | 30 | 384 | -26.9 | 60.2 | 153.8 | 82 | 61.0 | 3.54 | 72.1 | 10.5 | 0 | 0 | 1.2 / 17 | 47.2 |
| lighter | 1500.0 | 2.0 | 60 | 354 | 16.2 | 148.6 | 316.4 | 92 | 75.4 | 4.37 | 162.4 | 10.8 | 0 | 0 | 3.2 / 33 | 111.1 |
| lighter | 1500.0 | 2.0 | 90 | 324 | 47.5 | 198.2 | 384.2 | 100 | 67.0 | 3.89 | 217.4 | 10.3 | 0 | 0 | 6.4 / 35 | 138.1 |
| lighter | 1000.0 | 3.0 | 30 | 384 | -24.0 | 37.5 | 101.7 | 80 | 38.0 | 4.96 | 48.1 | 7.0 | 3 | 0 | 3.6 / 56 | 21.5 |
| lighter | 1000.0 | 3.0 | 60 | 354 | -17.8 | 88.1 | 164.7 | 87 | 44.7 | 5.83 | 107.2 | 7.2 | 5 | 0 | 9.1 / 58 | 45.4 |
| lighter | 1000.0 | 3.0 | 90 | 324 | 25.9 | 109.0 | 247.2 | 98 | 36.9 | 4.81 | 138.7 | 6.8 | 6 | 0 | 16.3 / 71 | 58.6 |
| lighter | 1500.0 | 3.0 | 30 | 384 | -34.5 | 57.7 | 153.1 | 81 | 58.6 | 5.09 | 72.1 | 10.5 | 3 | 0 | 3.6 / 57 | 32.2 |
| lighter | 1500.0 | 3.0 | 60 | 354 | -6.3 | 138.2 | 252.7 | 89 | 70.1 | 6.09 | 160.9 | 10.8 | 3 | 0 | 9.1 / 63 | 68.1 |
| lighter | 1500.0 | 3.0 | 90 | 324 | 40.8 | 181.7 | 374.4 | 99 | 61.5 | 5.34 | 210.5 | 10.3 | 3 | 0 | 16.0 / 71 | 87.9 |
| hl | 1000.0 | 1.5 | 30 | 255 | -23.5 | 29.4 | 64.0 | 78 | 29.8 | 1.95 | 37.1 | 7.5 | 0 | 0 | 0.2 / 2 | 28.5 |
| hl | 1000.0 | 1.5 | 60 | 225 | -26.3 | 78.4 | 103.2 | 87 | 39.8 | 2.59 | 86.4 | 7.7 | 0 | 0 | 0.7 / 7 | 74.8 |
| hl | 1000.0 | 1.5 | 90 | 195 | 22.1 | 73.3 | 169.0 | 100 | 24.8 | 1.62 | 79.9 | 7.5 | 0 | 0 | 1.5 / 13 | 73.3 |
| hl | 1500.0 | 1.5 | 30 | 255 | -35.2 | 44.6 | 96.2 | 78 | 45.3 | 1.97 | 55.7 | 11.2 | 0 | 0 | 0.2 / 2 | 42.7 |
| hl | 1500.0 | 1.5 | 60 | 225 | -39.5 | 117.7 | 155.3 | 87 | 59.7 | 2.59 | 129.5 | 11.5 | 0 | 0 | 0.7 / 7 | 112.4 |
| hl | 1500.0 | 1.5 | 90 | 195 | 33.9 | 109.9 | 255.3 | 100 | 37.2 | 1.62 | 119.8 | 11.2 | 0 | 0 | 1.5 / 13 | 109.9 |
| hl | 1000.0 | 2.0 | 30 | 255 | -24.1 | 29.4 | 63.9 | 78 | 29.8 | 2.59 | 37.1 | 7.5 | 0 | 0 | 0.5 / 3 | 24.5 |
| hl | 1000.0 | 2.0 | 60 | 225 | -26.7 | 77.6 | 102.0 | 87 | 39.4 | 3.42 | 86.4 | 7.7 | 0 | 0 | 1.7 / 12 | 52.1 |
| hl | 1000.0 | 2.0 | 90 | 195 | 19.8 | 72.3 | 164.9 | 100 | 24.4 | 2.13 | 79.9 | 7.5 | 0 | 0 | 3.7 / 31 | 64.2 |
| hl | 1500.0 | 2.0 | 30 | 255 | -35.9 | 44.6 | 95.8 | 78 | 45.3 | 2.62 | 55.7 | 11.2 | 0 | 0 | 0.5 / 3 | 36.7 |
| hl | 1500.0 | 2.0 | 60 | 225 | -39.9 | 117.6 | 154.7 | 87 | 59.7 | 3.46 | 129.5 | 11.5 | 0 | 0 | 1.8 / 12 | 78.1 |
| hl | 1500.0 | 2.0 | 90 | 195 | 31.7 | 108.9 | 250.7 | 100 | 36.8 | 2.14 | 119.8 | 11.2 | 0 | 0 | 3.7 / 27 | 96.8 |
| hl | 1000.0 | 3.0 | 30 | 255 | -24.5 | 28.0 | 61.4 | 78 | 28.4 | 3.71 | 37.1 | 7.5 | 0 | 0 | 1.8 / 14 | 15.1 |
| hl | 1000.0 | 3.0 | 60 | 225 | -29.3 | 73.0 | 95.1 | 86 | 37.0 | 4.83 | 86.4 | 7.7 | 0 | 0 | 6.7 / 54 | 30.9 |
| hl | 1000.0 | 3.0 | 90 | 195 | 14.1 | 66.1 | 139.7 | 98 | 22.4 | 2.92 | 79.9 | 7.5 | 2 | 0 | 13.7 / 76 | 47.2 |
| hl | 1500.0 | 3.0 | 30 | 255 | -36.2 | 42.8 | 93.1 | 78 | 43.4 | 3.77 | 55.7 | 11.2 | 0 | 0 | 1.8 / 14 | 22.6 |
| hl | 1500.0 | 3.0 | 60 | 225 | -42.0 | 112.4 | 146.7 | 86 | 57.0 | 4.96 | 129.5 | 11.5 | 0 | 0 | 6.5 / 49 | 46.4 |
| hl | 1500.0 | 3.0 | 90 | 195 | 25.9 | 108.9 | 223.8 | 100 | 36.8 | 3.20 | 119.8 | 11.2 | 0 | 0 | 13.1 / 89 | 70.7 |

Hold P&L by start month (2x, $1,000/leg; regime dependence; E):

| hedge | hold d | start month | starts | p50 net $ | min $ | max $ | % pos |
|---|---|---|---|---|---|---|---|
| lighter | 30 | 2025-09 | 22 | 125.5 | -23.2 | 172.2 | 73 |
| lighter | 30 | 2025-10 | 31 | 138.0 | 57.2 | 216.2 | 100 |
| lighter | 30 | 2025-11 | 30 | 34.5 | 3.6 | 76.1 | 100 |
| lighter | 30 | 2025-12 | 31 | 85.6 | 14.2 | 113.8 | 100 |
| lighter | 30 | 2026-01 | 31 | 5.0 | -17.1 | 16.7 | 68 |
| lighter | 30 | 2026-02 | 28 | 33.5 | 6.9 | 96.4 | 100 |
| lighter | 30 | 2026-03 | 31 | 50.9 | -18.2 | 87.7 | 68 |
| lighter | 30 | 2026-04 | 30 | -24.3 | -40.2 | -6.8 | 0 |
| lighter | 30 | 2026-05 | 31 | 9.4 | -36.2 | 51.4 | 52 |
| lighter | 30 | 2026-06 | 30 | 44.2 | 13.2 | 73.7 | 100 |
| lighter | 30 | 2026-07 | 31 | 59.2 | 40.4 | 70.9 | 100 |
| lighter | 30 | 2026-08 | 31 | 31.1 | 26.9 | 46.9 | 100 |
| lighter | 30 | 2026-09 | 27 | 48.3 | 35.9 | 64.6 | 100 |
| lighter | 90 | 2025-09 | 22 | 277.4 | 238.0 | 351.2 | 100 |
| lighter | 90 | 2025-10 | 31 | 286.3 | 191.0 | 419.1 | 100 |
| lighter | 90 | 2025-11 | 30 | 139.8 | 122.5 | 172.5 | 100 |
| lighter | 90 | 2025-12 | 31 | 133.4 | 99.0 | 166.4 | 100 |
| lighter | 90 | 2026-01 | 31 | 69.6 | 52.1 | 93.6 | 100 |
| lighter | 90 | 2026-02 | 28 | 63.1 | 53.8 | 109.0 | 100 |
| lighter | 90 | 2026-03 | 31 | 27.9 | 4.6 | 55.1 | 100 |
| lighter | 90 | 2026-04 | 30 | 32.4 | 21.6 | 62.7 | 100 |
| lighter | 90 | 2026-05 | 31 | 108.3 | 61.4 | 141.7 | 100 |
| lighter | 90 | 2026-06 | 30 | 152.4 | 132.8 | 196.8 | 100 |
| lighter | 90 | 2026-07 | 29 | 187.9 | 162.6 | 216.6 | 100 |
| hl | 30 | 2026-01 | 16 | 7.4 | 4.7 | 16.8 | 100 |
| hl | 30 | 2026-02 | 28 | 30.7 | 6.9 | 93.9 | 100 |
| hl | 30 | 2026-03 | 31 | 48.4 | -17.3 | 85.8 | 65 |
| hl | 30 | 2026-04 | 30 | -24.6 | -38.9 | -4.6 | 0 |
| hl | 30 | 2026-05 | 31 | 10.0 | -37.1 | 43.8 | 52 |
| hl | 30 | 2026-06 | 30 | 37.1 | 6.8 | 66.9 | 100 |
| hl | 30 | 2026-07 | 31 | 56.7 | 33.4 | 66.6 | 100 |
| hl | 30 | 2026-08 | 31 | 24.8 | 18.0 | 36.8 | 100 |
| hl | 30 | 2026-09 | 27 | 43.2 | 33.8 | 58.5 | 100 |
| hl | 90 | 2026-01 | 16 | 63.1 | 52.3 | 77.2 | 100 |
| hl | 90 | 2026-02 | 28 | 60.0 | 54.3 | 106.8 | 100 |
| hl | 90 | 2026-03 | 31 | 26.7 | 0.4 | 57.6 | 100 |
| hl | 90 | 2026-04 | 30 | 24.1 | 17.8 | 52.9 | 100 |
| hl | 90 | 2026-05 | 31 | 96.7 | 51.2 | 122.5 | 100 |
| hl | 90 | 2026-06 | 30 | 130.3 | 111.0 | 167.8 | 100 |
| hl | 90 | 2026-07 | 29 | 166.8 | 129.0 | 195.2 | 100 |

Realised dYdX basis P&L over the same holds if fills were at the book mid ($, 2x, $1,000; replaces the 2 bps allowance; M for the basis path, E as P&L):

| hedge | hold d | starts | p10 | p50 | p90 | mean | sd |
|---|---|---|---|---|---|---|---|
| lighter | 30 | 384 | -29.4 | -0.2 | 27.1 | -0.3 | 29.0 |
| lighter | 60 | 354 | -32.9 | 0.9 | 32.7 | -0.6 | 29.4 |
| lighter | 90 | 324 | -34.0 | -0.7 | 29.5 | -0.7 | 29.3 |
| hl | 30 | 255 | -31.0 | 1.8 | 28.1 | 0.7 | 28.6 |
| hl | 60 | 225 | -31.6 | 3.2 | 36.8 | 1.5 | 29.0 |
| hl | 90 | 195 | -27.2 | 3.4 | 34.2 | 4.0 | 28.2 |

## 4a. Level-rule grid, hedge = Lighter, full history, 2x, $1,000/leg (E)

Enter when the trailing-W mean spread (dYdX - hedge, annualised) > round-trip cost x 8760/336 + M; exit when it has stayed below the cost level for N hours; 12 h cooldown. Net $/month over the whole valid history; max drawdown on the hourly cumulative P&L.

| W h | M %APR | N h | net $/mo (2x) | trades | max DD $ | liq 2x | liq 3x | net $/mo (3x) | top-3 trades $ | win % | avg hold h |
|---|---|---|---|---|---|---|---|---|---|---|---|
| 72 | 0 | 12 | 35.70 | 31 | 49.8 | 0 | 0 | 35.41 | 320.2 | 48 | 181 |
| 72 | 0 | 24 | 40.22 | 23 | 43.7 | 0 | 0 | 39.64 | 317.9 | 61 | 259 |
| 72 | 0 | 48 | 43.78 | 19 | 43.5 | 0 | 0 | 42.68 | 332.1 | 63 | 338 |
| 72 | 0 | 96 | 47.54 | 14 | 47.4 | 0 | 0 | 46.29 | 423.4 | 64 | 516 |
| 72 | 10 | 12 | 36.62 | 27 | 26.7 | 0 | 0 | 36.40 | 315.9 | 56 | 199 |
| 72 | 10 | 24 | 40.84 | 20 | 19.0 | 0 | 0 | 40.33 | 313.4 | 70 | 288 |
| 72 | 10 | 48 | 44.57 | 16 | 19.7 | 0 | 0 | 43.54 | 329.0 | 75 | 386 |
| 72 | 10 | 96 | 48.44 | 11 | 19.3 | 0 | 0 | 47.27 | 419.6 | 82 | 622 |
| 72 | 20 | 12 | 36.27 | 25 | 27.8 | 0 | 0 | 36.12 | 314.5 | 60 | 206 |
| 72 | 20 | 24 | 40.19 | 19 | 22.1 | 0 | 0 | 39.82 | 311.9 | 74 | 292 |
| 72 | 20 | 48 | 43.85 | 15 | 20.9 | 0 | 0 | 43.04 | 325.1 | 80 | 396 |
| 72 | 20 | 96 | 47.92 | 10 | 21.2 | 0 | 0 | 47.11 | 414.8 | 90 | 659 |
| 168 | 0 | 12 | 45.64 | 12 | 19.6 | 0 | 0 | 44.61 | 389.8 | 75 | 497 |
| 168 | 0 | 24 | 45.93 | 11 | 20.0 | 0 | 0 | 44.90 | 386.7 | 82 | 554 |
| 168 | 0 | 48 | 46.21 | 10 | 22.4 | 0 | 0 | 45.18 | 400.7 | 80 | 632 |
| 168 | 0 | 96 | 45.84 | 10 | 27.6 | 0 | 0 | 44.22 | 398.1 | 80 | 675 |
| 168 | 10 | 12 | 43.13 | 12 | 20.8 | 0 | 0 | 42.39 | 379.6 | 75 | 478 |
| 168 | 10 | 24 | 43.61 | 11 | 21.2 | 0 | 0 | 42.80 | 376.4 | 82 | 535 |
| 168 | 10 | 48 | 44.09 | 10 | 23.7 | 0 | 0 | 43.21 | 388.1 | 80 | 614 |
| 168 | 10 | 96 | 43.81 | 10 | 27.8 | 0 | 0 | 42.49 | 385.9 | 80 | 658 |
| 168 | 20 | 12 | 41.12 | 12 | 23.8 | 0 | 0 | 40.75 | 374.8 | 75 | 453 |
| 168 | 20 | 24 | 41.70 | 11 | 24.2 | 0 | 0 | 41.26 | 371.7 | 82 | 509 |
| 168 | 20 | 48 | 42.61 | 10 | 25.7 | 0 | 0 | 42.10 | 385.3 | 80 | 599 |
| 168 | 20 | 96 | 42.24 | 10 | 29.5 | 0 | 0 | 41.58 | 382.8 | 80 | 642 |
| 336 | 0 | 12 | 45.41 | 9 | 32.5 | 0 | 0 | 44.15 | 513.1 | 67 | 725 |
| 336 | 0 | 24 | 46.19 | 8 | 32.7 | 0 | 0 | 44.94 | 522.0 | 75 | 828 |
| 336 | 0 | 48 | 46.30 | 8 | 29.7 | 0 | 0 | 44.90 | 521.4 | 75 | 848 |
| 336 | 0 | 96 | 47.71 | 7 | 17.9 | 0 | 0 | 46.31 | 521.0 | 86 | 1012 |
| 336 | 10 | 12 | 44.52 | 8 | 33.5 | 0 | 0 | 43.34 | 501.7 | 62 | 790 |
| 336 | 10 | 24 | 45.29 | 7 | 33.7 | 0 | 0 | 44.11 | 510.6 | 71 | 915 |
| 336 | 10 | 48 | 45.45 | 7 | 30.9 | 0 | 0 | 44.20 | 510.1 | 71 | 935 |
| 336 | 10 | 96 | 46.43 | 7 | 19.7 | 0 | 0 | 45.10 | 514.7 | 71 | 1000 |
| 336 | 20 | 12 | 43.18 | 8 | 37.1 | 0 | 0 | 42.08 | 497.7 | 62 | 769 |
| 336 | 20 | 24 | 44.37 | 7 | 36.4 | 0 | 0 | 43.26 | 506.8 | 71 | 897 |
| 336 | 20 | 48 | 44.53 | 7 | 33.5 | 0 | 0 | 43.35 | 506.3 | 71 | 918 |
| 336 | 20 | 96 | 45.51 | 7 | 22.2 | 0 | 0 | 44.34 | 508.4 | 71 | 982 |

## 4b. Level-rule grid, hedge = Hyperliquid, full history, 2x, $1,000/leg (E)

Enter when the trailing-W mean spread (dYdX - hedge, annualised) > round-trip cost x 8760/336 + M; exit when it has stayed below the cost level for N hours; 12 h cooldown. Net $/month over the whole valid history; max drawdown on the hourly cumulative P&L.

| W h | M %APR | N h | net $/mo (2x) | trades | max DD $ | liq 2x | liq 3x | net $/mo (3x) | top-3 trades $ | win % | avg hold h |
|---|---|---|---|---|---|---|---|---|---|---|---|
| 72 | 0 | 12 | 21.00 | 21 | 26.0 | 0 | 0 | 20.25 | 182.3 | 48 | 185 |
| 72 | 0 | 24 | 21.87 | 19 | 26.1 | 0 | 0 | 21.13 | 185.0 | 53 | 217 |
| 72 | 0 | 48 | 25.03 | 15 | 33.3 | 0 | 0 | 24.18 | 198.2 | 47 | 300 |
| 72 | 0 | 96 | 29.21 | 11 | 34.6 | 0 | 0 | 28.36 | 212.2 | 55 | 461 |
| 72 | 10 | 12 | 21.48 | 19 | 21.9 | 0 | 0 | 20.84 | 178.6 | 53 | 197 |
| 72 | 10 | 24 | 22.69 | 17 | 23.2 | 0 | 0 | 21.84 | 183.2 | 59 | 233 |
| 72 | 10 | 48 | 24.73 | 14 | 25.6 | 0 | 0 | 23.77 | 193.9 | 50 | 311 |
| 72 | 10 | 96 | 29.08 | 10 | 26.3 | 0 | 0 | 28.01 | 205.5 | 60 | 491 |
| 72 | 20 | 12 | 20.79 | 18 | 25.1 | 0 | 0 | 20.15 | 175.7 | 50 | 196 |
| 72 | 20 | 24 | 22.34 | 16 | 24.2 | 0 | 0 | 21.59 | 180.3 | 56 | 236 |
| 72 | 20 | 48 | 24.62 | 13 | 26.4 | 0 | 0 | 23.76 | 190.1 | 46 | 320 |
| 72 | 20 | 96 | 28.53 | 9 | 19.3 | 0 | 0 | 27.57 | 199.7 | 67 | 525 |
| 168 | 0 | 12 | 24.98 | 12 | 25.8 | 0 | 0 | 23.92 | 197.7 | 50 | 314 |
| 168 | 0 | 24 | 24.79 | 12 | 26.1 | 0 | 0 | 23.72 | 197.4 | 50 | 326 |
| 168 | 0 | 48 | 26.05 | 10 | 20.4 | 0 | 0 | 24.87 | 197.3 | 60 | 416 |
| 168 | 0 | 96 | 27.23 | 9 | 23.1 | 0 | 0 | 25.73 | 197.3 | 67 | 507 |
| 168 | 10 | 12 | 25.24 | 9 | 22.4 | 0 | 0 | 24.82 | 186.1 | 67 | 394 |
| 168 | 10 | 24 | 25.16 | 9 | 22.2 | 0 | 0 | 24.73 | 185.8 | 67 | 405 |
| 168 | 10 | 48 | 24.97 | 9 | 21.7 | 0 | 0 | 24.54 | 185.8 | 67 | 426 |
| 168 | 10 | 96 | 25.24 | 9 | 24.9 | 0 | 0 | 24.49 | 187.5 | 67 | 469 |
| 168 | 20 | 12 | 22.75 | 9 | 22.2 | 0 | 0 | 22.64 | 178.1 | 67 | 371 |
| 168 | 20 | 24 | 22.67 | 9 | 22.0 | 0 | 0 | 22.56 | 177.6 | 67 | 382 |
| 168 | 20 | 48 | 22.47 | 9 | 21.5 | 0 | 0 | 22.36 | 177.1 | 67 | 403 |
| 168 | 20 | 96 | 22.59 | 9 | 24.0 | 0 | 0 | 22.38 | 178.2 | 67 | 446 |
| 336 | 0 | 12 | 25.30 | 7 | 13.5 | 0 | 0 | 24.76 | 173.1 | 86 | 572 |
| 336 | 0 | 24 | 28.01 | 6 | 12.7 | 0 | 0 | 27.26 | 219.4 | 83 | 679 |
| 336 | 0 | 48 | 28.13 | 6 | 12.4 | 0 | 0 | 27.39 | 220.5 | 83 | 699 |
| 336 | 0 | 96 | 29.03 | 6 | 11.9 | 0 | 0 | 28.17 | 224.8 | 83 | 739 |
| 336 | 10 | 12 | 23.79 | 6 | 13.1 | 0 | 0 | 23.26 | 164.2 | 100 | 644 |
| 336 | 10 | 24 | 26.33 | 5 | 12.7 | 0 | 0 | 25.69 | 204.7 | 100 | 786 |
| 336 | 10 | 48 | 26.43 | 5 | 12.5 | 0 | 0 | 25.79 | 205.8 | 100 | 805 |
| 336 | 10 | 96 | 27.11 | 5 | 11.7 | 0 | 0 | 26.47 | 210.1 | 80 | 843 |
| 336 | 20 | 12 | 21.23 | 6 | 13.4 | 0 | 0 | 20.70 | 155.0 | 83 | 633 |
| 336 | 20 | 24 | 24.24 | 5 | 14.5 | 0 | 0 | 23.60 | 195.9 | 80 | 774 |
| 336 | 20 | 48 | 24.35 | 5 | 14.4 | 0 | 0 | 23.70 | 197.1 | 80 | 794 |
| 336 | 20 | 96 | 25.02 | 5 | 12.4 | 0 | 0 | 24.38 | 201.3 | 80 | 832 |

## 5. Walk-forward, stitched out-of-sample (train 90 d, choose W/M/N on net $, apply to next 30 d, step 30 d; flat if no combination made money in train) (E)

| hedge | $/leg | lev | OOS start | windows | flat | trades | OOS net $ | $/mo | max DD $ | liq | top-ups | top-3 $ | net w/o top-3 $ | pos windows |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| lighter | 1000.0 | 2.0 | 2025-12-07 14:00 | 11 | 0 | 14 | 365.0 | 34.33 | 19.6 | 0 | 1 | 228.3 | 136.7 | 7 |
| lighter | 1000.0 | 1.5 | 2025-12-07 14:00 | 11 | 0 | 14 | 365.0 | 34.33 | 19.6 | 0 | 1 | 228.3 | 136.7 | 7 |
| lighter | 1000.0 | 3.0 | 2025-12-07 14:00 | 11 | 0 | 14 | 358.0 | 33.67 | 19.6 | 0 | 8 | 227.3 | 130.7 | 7 |
| lighter | 1500.0 | 2.0 | 2025-12-07 14:00 | 11 | 0 | 14 | 547.9 | 51.54 | 29.5 | 0 | 1 | 342.5 | 205.5 | 7 |
| hl | 1000.0 | 2.0 | 2026-04-15 09:00 | 7 | 0 | 9 | 165.7 | 25.90 | 27.6 | 0 | 5 | 183.9 | -18.2 | 4 |
| hl | 1000.0 | 1.5 | 2026-04-15 09:00 | 7 | 0 | 9 | 169.7 | 26.52 | 27.6 | 0 | 1 | 186.9 | -17.2 | 4 |
| hl | 1000.0 | 3.0 | 2026-04-15 09:00 | 7 | 0 | 9 | 159.7 | 24.96 | 29.4 | 0 | 11 | 179.9 | -20.2 | 4 |
| hl | 1500.0 | 2.0 | 2026-04-15 09:00 | 7 | 0 | 9 | 251.1 | 39.24 | 41.4 | 0 | 5 | 277.9 | -26.8 | 4 |

Per-window detail at 2x, $1,000/leg:

| hedge | test start | test end | chosen W/M/N | train net $ | OOS window net $ |
|---|---|---|---|---|---|
| lighter | 2025-12-07 14:00 | 2026-01-06 13:00 | W72/M0/N96 | 258.3 | -6.3 |
| lighter | 2026-01-06 14:00 | 2026-02-05 13:00 | W72/M0/N96 | 348.0 | 89.1 |
| lighter | 2026-02-05 14:00 | 2026-03-07 13:00 | W72/M20/N96 | 126.8 | 2.7 |
| lighter | 2026-03-07 14:00 | 2026-04-06 13:00 | W72/M20/N12 | 108.6 | 72.0 |
| lighter | 2026-04-06 14:00 | 2026-05-06 13:00 | W72/M20/N48 | 85.3 | -5.5 |
| lighter | 2026-05-06 14:00 | 2026-06-05 13:00 | W72/M10/N48 | 85.8 | 0.0 |
| lighter | 2026-06-05 14:00 | 2026-07-05 13:00 | W336/M0/N96 | 64.1 | 0.0 |
| lighter | 2026-07-05 14:00 | 2026-08-04 13:00 | W72/M10/N48 | 61.6 | 40.6 |
| lighter | 2026-08-04 14:00 | 2026-09-03 13:00 | W72/M10/N96 | 122.6 | 62.8 |
| lighter | 2026-09-03 14:00 | 2026-10-03 13:00 | W72/M0/N96 | 157.2 | 28.0 |
| lighter | 2026-10-03 14:00 | 2026-10-27 04:00 | W336/M0/N96 | 140.0 | 81.5 |
| hl | 2026-04-15 09:00 | 2026-05-15 08:00 | W72/M10/N96 | 86.6 | -8.4 |
| hl | 2026-05-15 09:00 | 2026-06-14 08:00 | W72/M10/N48 | 65.4 | -12.1 |
| hl | 2026-06-14 09:00 | 2026-07-14 08:00 | W72/M20/N12 | 67.9 | 48.4 |
| hl | 2026-07-14 09:00 | 2026-08-13 08:00 | W72/M20/N24 | 48.7 | 47.3 |
| hl | 2026-08-13 09:00 | 2026-09-12 08:00 | W72/M20/N96 | 110.2 | 0.0 |
| hl | 2026-09-12 09:00 | 2026-10-12 08:00 | W72/M0/N96 | 104.0 | 19.1 |
| hl | 2026-10-12 09:00 | 2026-10-27 04:00 | W336/M0/N96 | 118.0 | 71.4 |

## 6. Stress (walk-forward rule and 90-day hold; 2x, $1,000/leg unless stated) (E)

| variant | lighter: WF OOS net $ | lighter: WF $/month | lighter: WF net w/o top-3 $ | lighter: WF trades | lighter: WF liq | lighter: hold-90 p50 $ | lighter: hold-90 p10 $ | lighter: hold-90 %pos | lighter: hold-90 liq starts | hl: WF OOS net $ | hl: WF $/month | hl: WF net w/o top-3 $ | hl: WF trades | hl: WF liq | hl: hold-90 p50 $ | hl: hold-90 p10 $ | hl: hold-90 %pos | hl: hold-90 liq starts |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| base (2x, $1,000, slippage x1, 45-min transfer) | 365 | 34.3 | 137 | 14 | 0 | 129 | 31 | 100 | 0 | 166 | 25.9 | -18 | 9 | 0 | 72 | 20 | 100 | 0 |
| slippage x2 | 286 | 26.9 | 76 | 14 | 0 | 124 | 26 | 100 | 0 | 145 | 22.7 | -50 | 7 | 0 | 68 | 15 | 99 | 0 |
| slippage x4 | 146 | 13.7 | -30 | 13 | 0 | 110 | 15 | 97 | 0 | 125 | 19.5 | -24 | 4 | 0 | 58 | 5 | 95 | 0 |
| entry delayed 1 h | 363 | 34.1 | 135 | 14 | 0 | 129 | 31 | 100 | 0 | 165 | 25.7 | -19 | 9 | 0 | 72 | 20 | 100 | 0 |
| entry delayed 6 h | 344 | 32.3 | 131 | 13 | 0 | 129 | 31 | 100 | 0 | 161 | 25.1 | -19 | 9 | 0 | 73 | 20 | 100 | 0 |
| entry delayed 24 h | 292 | 27.5 | 84 | 15 | 0 | 129 | 31 | 100 | 0 | 139 | 21.8 | -26 | 10 | 0 | 72 | 20 | 100 | 0 |
| transfer delay 12 h (wick marking) | 365 | 34.3 | 137 | 14 | 0 | 124 | 28 | 99 | 17 | 168 | 26.2 | -18 | 9 | 0 | 72 | 20 | 99 | 1 |
| no top-ups at all | 366 | 34.4 | 138 | 14 | 0 | 75 | 18 | 94 | 154 | 171 | 26.7 | -17 | 9 | 0 | 61 | 22 | 98 | 57 |
| leverage 1.5x | 365 | 34.3 | 137 | 14 | 0 | 133 | 33 | 100 | 0 | 170 | 26.5 | -17 | 9 | 0 | 73 | 22 | 100 | 0 |
| leverage 3x | 358 | 33.7 | 131 | 14 | 0 | 109 | 26 | 98 | 6 | 160 | 25.0 | -20 | 9 | 0 | 66 | 14 | 98 | 2 |
| auto-deleverage on | 325 | 30.6 | 56 | 11 | 0 | 92 | 12 | 94 | 0 | 115 | 17.9 | -13 | 8 | 0 | 64 | -3 | 87 | 0 |
| venue wick add-on 1.5% on both legs | 364 | 34.2 | 137 | 14 | 0 | 125 | 31 | 100 | 0 | 166 | 25.9 | -18 | 9 | 0 | 72 | 20 | 99 | 0 |
| venue wick add-on 3% on both legs | 364 | 34.2 | 137 | 14 | 0 | 121 | 31 | 100 | 0 | 166 | 25.9 | -18 | 9 | 0 | 72 | 19 | 99 | 0 |
| dYdX funding = rolling 30-day median | 0 | 0.0 | 0 | 0 | 0 | -66 | -98 | 0 | 11 | 0 | 0.0 | 0 | 0 | 0 | -74 | -95 | 0 | 0 |
| notional $1,500 per leg | 548 | 51.5 | 205 | 14 | 0 | 198 | 47 | 100 | 0 | 251 | 39.2 | -27 | 9 | 0 | 109 | 32 | 100 | 0 |

## 6b. Exit timing (follow-up, 27 Oct 2026; later section numbers unchanged) (E)

Follow-up to the audit finding that the slow exit lags by days. Entry is fixed at W = 168 h, M = 10 %APR (entry when the trailing-168 h mean spread exceeds the cost level of 17.5 %APR + 10), Lighter hedge, $1,000 per leg, 2x and 1.5x. Everything is (E) except the hour counts, which are measured on the injected series.

**Variants.** 1 = base (exit when the trailing-168 h mean has been below the cost level for N = 48 h). 2 = time-weighted EMA, tau 84 h, for entry and exit (alpha = 1 - exp(-1/84), seeded with the SMA of the first 168 h). 3a / 3b = entry unchanged, exit mean is the trailing 24 h / 72 h, N = 48. 4 = shortfall budget added: exit as soon as the sum, over the current run of hours below the level, of (level - exit mean) in % of notional per hour reaches B; B1 = level x 48 h = 0.096 %, B2 = 0.192 %; 4a/4b on variant 1, 4c/4d on variant 3a (24 h). The sum counts from entry and resets when the exit mean is back above the level. When the spread is exactly zero the shortfall per hour equals the level, so B1 is the same as N = 48 there; it only speeds up exits when the spread is negative. Variant 1 reproduces the grid cell W168/M10/N48 of section 4a ($44.09/month, 10 trades, drawdown $23.7).

**Columns.** Full history = 8 Sep 2025 - 27 Oct 2026 (13.6 months), N = 48 everywhere. WF = the 11 windows of section 5 (OOS from 7 Dec 2025), train 90 days, re-choosing only N from {12, 24, 48, 96} (chosen N per window in `exit_variants.csv`). "OOS period, N = 48 fixed" = one continuous run over the same OOS period with nothing chosen. Ex-top-3 = full-history net without its three best trades, per month.

**Synthetic collapse.** 20 hours drawn at random (seed 20261027) from the times the base rule was holding (at least 24 h after entry and 24 h before exit; 23 Oct 2025 to 24 Sep 2026, 12 of them in Oct 2025 - Jan 2026), a position is forced open at that hour on $1,000/leg at 2x, and the dYdX funding is overwritten for the next 240 h: (a) equal to Lighter's (spread 0), (b) -0.01 %/h, (c) -0.03 %/h. Each variant then runs its own exit (and re-entry) rule for 30 days. "Paid" = funding bleed between injection and the exit of the held position. "Forgone + fees" = the rest of the 30-day cost versus the same variant on the unmodified history: carry the collapse removes (no rule can avoid that), exit and re-entry costs and re-entry lag. Total = paid + forgone + fees.

**Findings.**
- The EMA is not a different rule in kind. It adds $7/month in-sample (+16%) and $8/month on the walk-forward, but its ex-top-3 result is lower ($10.5 vs $15.5/month), it holds longer (734 h vs 614 h), it exits later when the spread falls to zero after a spike (222 h mean vs 165 h; 4 of 20 were still held after 10 days, one until the end of the 30-day window) and a little earlier when the spread turns negative (83 h vs 96 h at -0.01 %/h; 67 h vs 76 h at -0.03 %/h). Its edge comes from the biggest trades, not from timing.
- The base exit lags by 4 days after a real negative collapse (96 h at -0.01 %/h, 76 h at -0.03 %/h) and 7 days when the spread merely goes to zero (165 h; nothing is bled then, only carry is forgone). It pays $13.7 (b) and $26.4 (c) per $1,000 leg before it gets out.
- The shortfall budget on the base rule (4a, B = 0.096 %) is free in normal history (+$0.3/month, same 10 trades) and cuts the lag to 85 h (b) and 56 h (c), $1.6 and $7.1 less paid per event. B = 0.192 % (4b) barely changes anything. It does nothing for a zero spread.
- A faster exit mean buys speed at a price in normal times. The 72 h mean (3b) costs about $4/month and gets out in 72 h / 61 h; the 24 h mean (3a) costs about $4/month, doubles the trades (19 vs 10) and gets out in 55 h / 52 h; 24 h plus budget (4c) gets out in 20 h / 14 h and pays only $2.7 / $4.7 per event, but costs $11/month in normal history (-25%; $33.2 vs $44.1, 30 trades, average hold 179 h) and $8.6/month on the walk-forward. It saves $11 (b) to $22 (c) of bleed per event, so it breaks even only if a collapse of that size happens about once a month.
- Out of sample the exit mean matters less than N: with N re-chosen per window, 3a (24 h) scores $37.7/month against $32.3 for the base (it mostly picks N = 96), but with N = 48 fixed it scores $30.4 against $32.9; 3b is $31.9 / $29.7. The walk-forward differences between exit means (about +-$5/month on 11 windows) are inside its noise; only the collapse tests and the in-sample trade counts separate them.
- 1.5x and 2x give the same results within $0.6/month on every variant; no liquidations in any run.

**Recommendation:** keep entry at W168 / M10 and the base exit but add the shortfall budget B = 0.096 % (variant 4a): free in normal times, 11-20 h faster in a real collapse; do not switch to the EMA or to a 24 h exit mean, which trade $7-11/month of normal carry for exits that are only worth it if collapses are frequent.


Exit variants, entry W168 / M10, Lighter hedge, $1,000/leg:

| variant | lev | full-history net $/mo | WF OOS $/mo (N re-chosen) | OOS period $/mo (N=48 fixed) | full-history ex-top-3 $/mo | trades | max DD $ | avg hold h | liq |
|---|---|---|---|---|---|---|---|---|---|
| 1 base: SMA168 entry + exit, N=48 | 2.0 | 44.09 | 32.33 | 32.87 | 15.53 | 10 | 23.7 | 614 | 0 |
| 2 EMA tau 84 h entry + exit, N=48 | 2.0 | 51.29 | 40.36 | 40.96 | 10.49 | 9 | 21.0 | 734 | 0 |
| 3a entry SMA168, exit SMA24, N=48 | 2.0 | 40.49 | 37.66 | 30.40 | 17.16 | 19 | 21.0 | 304 | 0 |
| 3b entry SMA168, exit SMA72, N=48 | 2.0 | 40.08 | 31.95 | 29.72 | 17.29 | 17 | 22.2 | 335 | 0 |
| 4a variant 1 + shortfall budget B=0.096% | 2.0 | 44.42 | 32.76 | 33.29 | 15.53 | 10 | 22.8 | 612 | 0 |
| 4b variant 1 + shortfall budget B=0.192% | 2.0 | 44.16 | 32.42 | 32.96 | 15.53 | 10 | 22.8 | 614 | 0 |
| 4c variant 3a (24 h) + budget B=0.096% | 2.0 | 33.23 | 23.72 | 23.72 | 11.01 | 30 | 25.0 | 179 | 0 |
| 4d variant 3a (24 h) + budget B=0.192% | 2.0 | 35.90 | 27.11 | 27.19 | 13.71 | 24 | 24.9 | 236 | 0 |
| 1 base: SMA168 entry + exit, N=48 | 1.5 | 44.09 | 32.33 | 32.87 | 15.53 | 10 | 23.7 | 614 | 0 |
| 2 EMA tau 84 h entry + exit, N=48 | 1.5 | 51.87 | 40.93 | 41.53 | 10.63 | 9 | 20.8 | 734 | 0 |
| 3a entry SMA168, exit SMA24, N=48 | 1.5 | 40.71 | 38.04 | 30.49 | 17.23 | 19 | 21.0 | 304 | 0 |
| 3b entry SMA168, exit SMA72, N=48 | 1.5 | 40.23 | 31.95 | 29.72 | 17.44 | 17 | 22.2 | 335 | 0 |
| 4a variant 1 + shortfall budget B=0.096% | 1.5 | 44.42 | 32.76 | 33.29 | 15.53 | 10 | 22.8 | 612 | 0 |
| 4b variant 1 + shortfall budget B=0.192% | 1.5 | 44.23 | 32.52 | 33.05 | 15.53 | 10 | 22.8 | 614 | 0 |
| 4c variant 3a (24 h) + budget B=0.096% | 1.5 | 33.37 | 23.91 | 23.91 | 11.15 | 30 | 25.0 | 179 | 0 |
| 4d variant 3a (24 h) + budget B=0.192% | 1.5 | 36.05 | 27.30 | 27.38 | 13.86 | 24 | 24.9 | 236 | 0 |

Synthetic collapse injected at 20 random held dates, 2x, $1,000/leg (hours from injection to exit; $ per $1,000 leg, mean of 20; E):

| collapse | variant | hours to exit mean / median / max | exited within 10 d | paid (bleed) $ | forgone + fees $ | total cost $ (mean / max) |
|---|---|---|---|---|---|---|
| a: dYdX funding = Lighter's, 10 d | 1 base: SMA168 entry + exit, N=48 | 165 / 180 / 209 | 20 | 0.00 | 20.18 | 20.18 / 53.79 |
| a: dYdX funding = Lighter's, 10 d | 2 EMA tau 84 h entry + exit, N=48 | 222 / 172 / 719 | 16 | 0.16 | 19.48 | 19.64 / 50.96 |
| a: dYdX funding = Lighter's, 10 d | 3a entry SMA168, exit SMA24, N=48 | 60 / 66 / 70 | 20 | 0.00 | 26.20 | 26.20 / 60.71 |
| a: dYdX funding = Lighter's, 10 d | 3b entry SMA168, exit SMA72, N=48 | 91 / 98 / 116 | 20 | 0.00 | 19.84 | 19.84 / 53.12 |
| a: dYdX funding = Lighter's, 10 d | 4a variant 1 + shortfall budget B=0.096% | 164 / 180 / 209 | 20 | 0.00 | 20.71 | 20.71 / 53.83 |
| a: dYdX funding = Lighter's, 10 d | 4b variant 1 + shortfall budget B=0.192% | 165 / 180 / 209 | 20 | 0.00 | 20.37 | 20.37 / 53.79 |
| a: dYdX funding = Lighter's, 10 d | 4c variant 3a (24 h) + budget B=0.096% | 58 / 66 / 70 | 20 | 0.00 | 19.39 | 19.39 / 50.35 |
| a: dYdX funding = Lighter's, 10 d | 4d variant 3a (24 h) + budget B=0.192% | 60 / 66 / 70 | 20 | 0.00 | 22.62 | 22.62 / 58.84 |
| b: dYdX funding -0.01 %/h, 10 d | 1 base: SMA168 entry + exit, N=48 | 96 / 92 / 161 | 20 | 13.66 | 21.64 | 35.30 / 76.88 |
| b: dYdX funding -0.01 %/h, 10 d | 2 EMA tau 84 h entry + exit, N=48 | 83 / 78 / 144 | 20 | 12.20 | 22.48 | 34.68 / 77.68 |
| b: dYdX funding -0.01 %/h, 10 d | 3a entry SMA168, exit SMA24, N=48 | 55 / 50 / 65 | 20 | 7.97 | 23.78 | 31.75 / 77.97 |
| b: dYdX funding -0.01 %/h, 10 d | 3b entry SMA168, exit SMA72, N=48 | 72 / 72 / 100 | 20 | 10.43 | 19.31 | 29.74 / 78.92 |
| b: dYdX funding -0.01 %/h, 10 d | 4a variant 1 + shortfall budget B=0.096% | 85 / 80 / 136 | 20 | 12.05 | 22.23 | 34.28 / 73.47 |
| b: dYdX funding -0.01 %/h, 10 d | 4b variant 1 + shortfall budget B=0.192% | 91 / 91 / 145 | 20 | 13.03 | 21.85 | 34.89 / 74.64 |
| b: dYdX funding -0.01 %/h, 10 d | 4c variant 3a (24 h) + budget B=0.096% | 20 / 20 / 27 | 20 | 2.74 | 22.47 | 25.21 / 72.44 |
| b: dYdX funding -0.01 %/h, 10 d | 4d variant 3a (24 h) + budget B=0.192% | 26 / 27 / 34 | 20 | 3.71 | 22.90 | 26.60 / 83.01 |
| c: dYdX funding -0.03 %/h, 10 d | 1 base: SMA168 entry + exit, N=48 | 76 / 71 / 122 | 20 | 26.44 | 22.08 | 48.52 / 95.79 |
| c: dYdX funding -0.03 %/h, 10 d | 2 EMA tau 84 h entry + exit, N=48 | 67 / 61 / 110 | 20 | 23.33 | 24.81 | 48.14 / 97.55 |
| c: dYdX funding -0.03 %/h, 10 d | 3a entry SMA168, exit SMA24, N=48 | 52 / 49 / 61 | 20 | 18.10 | 22.54 | 40.64 / 83.29 |
| c: dYdX funding -0.03 %/h, 10 d | 3b entry SMA168, exit SMA72, N=48 | 61 / 58 / 88 | 20 | 21.02 | 18.36 | 39.38 / 87.76 |
| c: dYdX funding -0.03 %/h, 10 d | 4a variant 1 + shortfall budget B=0.096% | 56 / 49 / 101 | 20 | 19.31 | 22.61 | 41.91 / 87.74 |
| c: dYdX funding -0.03 %/h, 10 d | 4b variant 1 + shortfall budget B=0.192% | 66 / 60 / 110 | 20 | 23.03 | 22.28 | 45.30 / 90.98 |
| c: dYdX funding -0.03 %/h, 10 d | 4c variant 3a (24 h) + budget B=0.096% | 14 / 12 / 21 | 20 | 4.71 | 19.29 | 24.01 / 67.06 |
| c: dYdX funding -0.03 %/h, 10 d | 4d variant 3a (24 h) + budget B=0.192% | 18 / 16 / 24 | 20 | 6.06 | 21.88 | 27.94 / 78.28 |

## 6c. Entry timing, `dn.entry.basis_k` (follow-up, 30 Oct 2026) (M on the mid, E for the rule's trades)

Question (Jenson, 30 Oct): does the bot's timed taker order (wait until the dYdX/hedge basis is k std of its 1 h EMA in
the order's favour, at most 60 min; entries and voluntary exits alike) beat filling at once? `tools/xmr_basis_timing.py`.

- `basis_timing.md`: the rule's 9 round trips and 300 random hours over the full history, basis = dYdX 1-minute
  order-book mid / Binance close - 1; the paper bot's own 30 s dYdX/Lighter basis. Measured at the mid, k = 1 gains
  about +20-24 bps on random entries and exits (+$3.34 a month for the rule's trades at $1,000 a leg).
- `basis_timing_touch.md`: both books recorded once a second for 4 h (`tools/xmr_touch_record.py`, 30 Oct 17:46-21:46
  SGT, 32,101 rows, `touch-20261030-0946.csv` in this folder), the same rule triggered on the mid and scored at the walked prices of a
  0.42 XMR taker slice. k = 1: entry +9.5 +-7.9 bps (+6.6 +-3.0 when both fills wait for the 60 bps spread guard),
  exit -2.6 +-3.1, against +20.4 / +27.7 at the mid.

Why the mid misleads: the dYdX XMR book is thin (spread median 11 bps, p90 73), and the trigger fires mostly when a
quote is pulled. The book was 54 bps wide at a timed entry fill and 94 bps at a timed exit fill, 34 at the immediate
one; on exits the bid fell 58 bps while the ask moved 2 bps against. Verdict: about 4 bps a round trip as built, about
$0.26 a month at $1,000 a leg (9 round trips in 13.6 months), from one evening with overlapping decisions. Not adopted; the band stays at 500 bps.

## 7. Liquidations on the 90-day and shorter holds, with and without auto-deleverage (E)

| hedge | $/leg | lev | hold d | starts | liq, no ADL | liq, with ADL | starts needing a top-up | median net of liquidated $ |
|---|---|---|---|---|---|---|---|---|
| lighter | 1000.0 | 1.5 | 30 | 384 | 0 | 0 | 109 | - |
| lighter | 1000.0 | 1.5 | 60 | 354 | 0 | 0 | 204 | - |
| lighter | 1000.0 | 1.5 | 90 | 324 | 0 | 0 | 194 | - |
| lighter | 1500.0 | 1.5 | 30 | 384 | 0 | 0 | 109 | - |
| lighter | 1500.0 | 1.5 | 60 | 354 | 0 | 0 | 204 | - |
| lighter | 1500.0 | 1.5 | 90 | 324 | 0 | 0 | 194 | - |
| lighter | 1000.0 | 2.0 | 30 | 384 | 0 | 0 | 179 | - |
| lighter | 1000.0 | 2.0 | 60 | 354 | 0 | 0 | 252 | - |
| lighter | 1000.0 | 2.0 | 90 | 324 | 0 | 0 | 242 | - |
| lighter | 1500.0 | 2.0 | 30 | 384 | 0 | 0 | 179 | - |
| lighter | 1500.0 | 2.0 | 60 | 354 | 0 | 0 | 252 | - |
| lighter | 1500.0 | 2.0 | 90 | 324 | 0 | 0 | 242 | - |
| lighter | 1000.0 | 3.0 | 30 | 384 | 3 | 0 | 295 | -76 |
| lighter | 1000.0 | 3.0 | 60 | 354 | 5 | 0 | 323 | -58 |
| lighter | 1000.0 | 3.0 | 90 | 324 | 6 | 0 | 321 | -43 |
| lighter | 1500.0 | 3.0 | 30 | 384 | 3 | 0 | 295 | -112 |
| lighter | 1500.0 | 3.0 | 60 | 354 | 3 | 0 | 323 | -112 |
| lighter | 1500.0 | 3.0 | 90 | 324 | 3 | 0 | 321 | -112 |
| hl | 1000.0 | 1.5 | 30 | 255 | 0 | 0 | 42 | - |
| hl | 1000.0 | 1.5 | 60 | 225 | 0 | 0 | 84 | - |
| hl | 1000.0 | 1.5 | 90 | 195 | 0 | 0 | 72 | - |
| hl | 1500.0 | 1.5 | 30 | 255 | 0 | 0 | 42 | - |
| hl | 1500.0 | 1.5 | 60 | 225 | 0 | 0 | 84 | - |
| hl | 1500.0 | 1.5 | 90 | 195 | 0 | 0 | 72 | - |
| hl | 1000.0 | 2.0 | 30 | 255 | 0 | 0 | 98 | - |
| hl | 1000.0 | 2.0 | 60 | 225 | 0 | 0 | 128 | - |
| hl | 1000.0 | 2.0 | 90 | 195 | 0 | 0 | 117 | - |
| hl | 1500.0 | 2.0 | 30 | 255 | 0 | 0 | 98 | - |
| hl | 1500.0 | 2.0 | 60 | 225 | 0 | 0 | 128 | - |
| hl | 1500.0 | 2.0 | 90 | 195 | 0 | 0 | 117 | - |
| hl | 1000.0 | 3.0 | 30 | 255 | 0 | 0 | 187 | - |
| hl | 1000.0 | 3.0 | 60 | 225 | 0 | 0 | 195 | - |
| hl | 1000.0 | 3.0 | 90 | 195 | 2 | 0 | 192 | 36 |
| hl | 1500.0 | 3.0 | 30 | 255 | 0 | 0 | 187 | - |
| hl | 1500.0 | 3.0 | 60 | 225 | 0 | 0 | 195 | - |
| hl | 1500.0 | 3.0 | 90 | 195 | 0 | 0 | 192 | - |

## 8. Own-order impact on the dYdX impact-price premium (M)

Impact notional = 500 / IMF = $2,500; premium = (max(0, impact bid - oracle) - max(0, oracle - impact ask)) / oracle, funding = premium / 8 per hour. Our short market sell consumes the top bids.

| UTC | oracle | best bid vs oracle bps | best ask vs oracle bps | top bid level $ | bid $ within 50 bps | ask $ within 50 bps | premium %APR now | after -$1,000 bids | % removed | after -$1,500 bids | % removed | dYdX nextFundingRate %APR |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 2026-10-27T05:18:24 | 602.48 | 9.8 | 16.3 | 3015 | 4333 | 798020 | 107.7 | 62.2 | 42 | 15.3 | 86 | 122.7 |
| 2026-10-27T05:28:26 | 598.81 | 8.0 | 51.1 | 1001 | 1324 | 0 | 0.0 | 0.0 | n/a | 0.0 | n/a | 118.9 |
| 2026-10-27T05:38:32 | 599.38 | 19.9 | 25.9 | 3003 | 4321 | 3005 | 218.0 | 165.2 | 24 | 112.2 | 49 | 118.8 |
| 2026-10-27T05:48:38 | 600.68 | 11.1 | 45.4 | 3007 | 4322 | 779228 | 121.2 | 108.9 | 10 | 96.5 | 20 | 119.9 |
| 2026-10-27T05:58:44 | 600.00 | 13.6 | 18.7 | 3004 | 4324 | 795393 | 148.5 | 132.2 | 11 | 115.7 | 22 | 112.2 |
| 2026-10-27T06:08:54 | 600.56 | 13.5 | 20.5 | 3007 | 4326 | 476639 | 148.0 | 97.7 | 34 | 46.6 | 69 | 84.0 |
| mean of samples |  |  |  |  |  |  | 123.9 | 94.4 | 24 | 64.4 | 48 | 112.8 |

## 9. Conclusions (plain language; (M) measured, (E) estimate)

1. **The premium is real but spiky and regime-dependent.** dYdX minus Lighter averages 59.8 %APR over 9,925 overlap hours (M), but the median hour is -9.2 %APR and the top 10% of hours carry 91% of the total (M). It was above the 17.5 %APR cost level in 11 of 14 months, and about zero or negative in Sep 2025 (-12), Apr 2026 (-0.3) and May 2026 (-32) (M). dYdX XMR funding sat at the 10.95 %APR floor or at zero for Jan-Aug 2025 after a Nov-Dec 2024 burst (M), so it has vanished for 8 months before. Last 30 days: mean 77.6, median 56.4 %APR (M).
2. **Hedge on Lighter, not Hyperliquid.** Parameter-free holds at 2x, $1,000/leg: Lighter median +$40 / +$98 / +$129 for 30 / 60 / 90 days (82% / 91% / 100% positive); Hyperliquid +$29 / +$78 / +$72 (E). Walk-forward out-of-sample: Lighter +$34/month over 10.6 months (7 of 11 windows positive, max drawdown $20), Hyperliquid +$26/month over 6.4 months, and Hyperliquid is -$18 without its top 3 trades (E). Lighter has 0 fee and cheaper slippage; Hyperliquid's own funding floor (10.95 %APR) and 4.5 bps taker eat into the same spread.
3. **Edge needs the spikes, and the spikes need you to be in the position.** With dYdX funding replaced by its trailing 30-day median the strategy never enters (walk-forward $0) and a 90-day hold loses $66 (E). Do not try to time entries on a trailing day; the level rule (trailing 72-336 h mean) works because it just stays in.
4. **Without the best trades it is thin.** Walk-forward on Lighter: the top 3 trades are 62% of the profit; without them $137 over 10.6 months = $13/month (E). At 4x slippage (dYdX half-spread 100 bps) walk-forward falls to +$14/month and -$30 without the top 3; at 2x +$27/month (E). A 24 h entry delay costs about $7/month; 1 h and 6 h cost about $2 or less (E).
5. **Leverage: use 1.5x, accept 2x, avoid 3x.** With 45-minute top-ups there is no liquidation at 1.5x or 2x in any of the 1,000+ overlapping holds per hedge, including the +135% XMR run from 335 to about 790 (Nov 2025 - 14 Jan 2026) (E). At 3x, 3-6 of 324-384 Lighter starts and 2 of 195 Hyperliquid starts are liquidated, by three events: the 10 Oct 2025 crash (largest 1-hour high-low range in the data, 20.8%, M; Binance-specific wick, may overstate), a +20% day on 9 Nov 2025, and the 14 Jan 2026 rally (Hyperliquid: +86% to +100% over Jul-Sep 2026) (E). Top-ups are essential: with none, 154 of 324 (48%) 90-day starts at 2x are liquidated by price drift alone; with a 12-hour transfer delay 17 of 324 (E). Top-ups per 90 days: mean 3.5 (max 20) at 1.5x, 6.5 (max 33) at 2x (E), $1 each. Auto-deleverage removes every liquidation (0 at 3x) but costs about $38 of a $129 90-day median at 2x (E).
6. **Own order matters on dYdX.** The current premium comes from one resting bid of about $3,000, about 10 bps above the oracle, with only about $4.3k of bids within 50 bps (M, 6 snapshots over 50 minutes; one snapshot had $1.3k and premium 0). Removing $1,000 of bids cuts the mean impact premium from 124 to 94 %APR (-24%), removing $1,500 cuts it to 64 %APR (-48%) (M, instantaneous; refill speed unknown, E). So $1,000 per leg is about the right size; $1,500 buys +50% nominal profit but halves the premium you are being paid for the first hours.
7. **Execution noise is as big as one month of carry.** dYdX book mid minus Binance has a monthly mean of -7 to +247 bps and sd 21-299 bps (M). Realised on the holds, basis P&L has mean about $0 but sd about $29 per $1,000 leg per round trip (M basis path, E as P&L), against a 30-day median net of $40 and a round-trip cost of $6.7 (E). Expect single-trade results of -$30 to +$100 around the expected value.
8. **Recommendation and expected $/month.** Hedge Lighter; rule W = 168 h, M = 10 %APR, N = 48 h (the middle of a flat plateau: every one of 36 Lighter grid cells earns $35-48/month in-sample, so the choice barely matters; the walk-forward mostly picked W 72); 1.5x per venue; $1,000 per leg (collateral about $767 per venue, $1,533 in all); one position, taker in and out, top-up routine that lands within 45 minutes. **Expected +$30/month (about 2% of the posted collateral), range -$10 to +$60 (E).** That blends walk-forward $34 (ex-top-3 $13, 2x slippage $27) with the current regime (mean spread 60-78 %APR is $50-65 gross per $1,000 leg) and the Apr-May 2026 type of month (about $0 to -$6). **It is invalidated by:** (a) the trailing 72-168 h mean spread staying under 17.5 %APR for more than about 2 weeks (the rule will already be flat; do not force it); (b) the resting bid or its market maker disappearing, or the dYdX XMR spread staying wider than about 100 bps (4x slippage = +$14/month, negative ex-top-3); (c) top-ups that cannot land within 45 minutes (liquidation risk, section 7) or Lighter/dYdX transfers failing; (d) a governance change to dYdX's funding formula, clamp or interest default; (e) own-order impact above what a $1,000 order shows today.

**Not modelled (U / E):** partial fills and queue position (all fills taker at the modelled half-spread), dYdX reduce-only behaviour when equity falls under IMF, dYdX oracle composition versus the Binance reference (venue wicks beyond the reference are in the wick add-on stress, which changed nothing at 2x), Lighter / dYdX withdrawal downtime, tax, and venue eligibility. Data ends 27 Oct 2026 06:00 UTC; 13.6 months of Lighter history is one regime sample, not many.

**Reproduce:** `python -B tools\xmr_backtest.py fetch` then `check coverage hold grid walk stress impact report` (about 25 minutes, under 300 MB; one process at a time).

