# Funding-rate arbitrage for a $2,000 retail trader: data study and backtest

Date 27 Oct 2026 (data ends 26 Oct 2026 17:00 UTC). Research only: public endpoints and docs, no accounts, keys or orders.
Tags: **C** = read on the venue's own page or API today; **R** = third-party report; **E** = my estimate or model; **U** = unknown.
Folder: `research\data\funding\` (CSV), `research\data\results\` (all result tables), `tools\research_funding_*.py` (code, run order in section 9).

## 0. Verdict

| Setup | Verdict | Evidence (net of fees, measured slippage, transfer frictions; $2k, 3x) |
|---|---|---|
| Cross-venue arb on majors (BTC ETH SOL XRP DOGE BNB AVAX LINK HYPE SUI) | **No** | All 28 venue pairs, 180 days: mean +0.06 to +0.35 %/month (about $1-7), best pair +0.8 to +1.1 %/month, 46-86% of pairs positive. Median round trip costs 19-21 bps against a median pair spread of about 2% APR. Same result as the TxFlow + Lighter-RH pair (BTC/ETH carry about 0) |
| Cross-venue arb on mid/small caps, the dYdX-premium family (XMR, ONDO, ENA, ALGO, SEI) | **Plausible, not proven** | Walk-forward OOS (last 90 days): +2 to +6 %/month with taker fills, +5 to +8 with maker entries. **But 66-102% of the profit is the 3 best trades**; without them the family is about 0 (taker) to +0.9..+1.8 %/month (maker). The IS half (first 90 days) is also positive, +0.7 to +4 %/month. One venue's thin books and two coins carry the result |
| Cross-venue arb between Hyperliquid and Lighter (his existing venues) | **No** | OOS -1.7 %/month taker (one liquidation), -0.2 %/month maker-assisted. Majors only on this pair, 180 days: +0.02 %/month (about $0.4) |
| Same-venue spot + perp (cash-and-carry) | **Net-positive but small** | BTC/ETH net 5-7 %/yr on capital, about $9-12 a month; best alts 10-15 %/yr but thinner and selected in-sample. Roughly a money-market yield with venue risk added |
| TxFlow legs | **Cannot be tested** | TxFlow publishes no funding history (checked; same as the pair report) |

Best setup: a long-lived delta-neutral position, **short dYdX** on the coins where dYdX funding runs far above the other venues (XMR, ONDO; 75-100% APR there against 10-40% elsewhere), long the same coin on Hyperliquid, Lighter, Extended or Backpack, $1-1.5k a leg, held for weeks, maker entries on dYdX. Expected net **about +1 %/month ($20), plausible range -2 to +4 %/month, confidence low** (section 4). Verdict: plausible, not net-positive with evidence.

## 1. Data pulled (task 1)

5.46 million funding rows, 14 venues, 185 days (24 Apr to 26 Oct 2026), all from public unauthenticated endpoints. Per-venue CSVs: `research\data\funding\<venue>.csv` with `coin, sym, ts_ms, interval_h, rate_period, rate_1h` (rate_1h = per-hour fraction, positive = longs pay).

| Venue | Markets | Rows | Native interval | Endpoint (all C) |
|---|---|---|---|---|
| Hyperliquid | 275 (incl. 115 HIP-3 equity/commodity perps) | 1,071,344 | 1h | POST api.hyperliquid.xyz/info `fundingHistory`, 500/page |
| Lighter | 202 | 776,341 | 1h | GET mainnet.zklighter.elliot.ai/api/v1/fundings, `rate` is percent per hour, direction=short means negative |
| dYdX v4 | 72 | 319,785 | 1h | indexer.dydx.trade/v4/historicalFunding |
| Aster | 365 | 708,103 | 1h/4h/8h | fapi.asterdex.com/fapi/v1/fundingRate |
| Backpack | 78 | 327,803 | 1h | api.backpack.exchange/api/v1/fundingRates |
| Extended | 252 | 711,456 | 1h | api.starknet.extended.exchange/api/v1/info/{m}/funding |
| GRVT | 179 | 116,606 | 1/4/8h | market-data.grvt.io/full/v1/funding |
| Orderly | 141 | 84,924 | 8h | api.orderly.org/v1/public/funding_rate_history |
| Pacifica | 76 | 309,124 | 1h | api.pacifica.fi/api/v1/funding_rate/history |
| Aevo | 100 | 358,751 | 1h | api.aevo.xyz/funding-history (500/page, newest first) |
| Paradex | 65 | 29,294 | sampled | /v1/funding/data is a 5-second stream: I **sample** the 8h rate every 6 h from 28 Jun (limited fidelity; not used in the backtests) |
| Binance, Bybit, OKX | 254, 359, 304 | 246k, 274k, 123k | 1/4/8h | reference only (OKX keeps about 3 months) |

Not obtained: **TxFlow** (no public funding history), **Drift** (host unreachable from this machine, HTTP 000), **edgeX** (returns an HTML bot-wall page), **Variational** (public stats only, no history). Aevo books are 29-88 bps wide even on BTC/ETH/SOL and Orderly has no public book, so both are excluded from trading tests; Paradex alt books are empty on the public feed.

Units check: BTC mean funding is 3.7-8.6 %/yr on every venue except dYdX (-2.5%, no interest floor, section 3.1), so no 8x unit slip. Lighter publishes `rate` at 0.0001 % resolution (1e-6 per hour). Survivorship: delisted markets (HL 56, Lighter 20 inactive) are not in the data.

## 2. Costs used (task 2 inputs)

| Venue | Perp taker / maker (bps, base tier) | Spot taker / maker | Tag | Notes |
|---|---|---|---|---|
| Hyperliquid | 4.5 / 1.5 | 7.0 / 4.0 | C | hyperliquid.gitbook.io/hyperliquid-docs/trading/fees; tier 0 |
| Lighter (Standard) | 0 / 0 | 0 / 0 | C | docs.lighter.xyz/trading/trading-fees; 300 ms taker delay; TWAP/RFQ 1 bp |
| dYdX v4 | 5.0 / 1.0 | n/a | R | docs.dydx.exchange/introduction-trading_fees as quoted by search; tier 1 |
| Extended | 2.5 / 0 (RWA 1.0) | 2.5 / 0 | C | docs.extended.exchange trading-fees-and-rebates |
| Aster | 4.0 / 0 (Group B 10, RWA 1.25) | 4.0 / 0.5 | C | docs.asterdex.com fees, spot-fee-structure |
| Backpack | 5.0 / 2.0 | 10.0 / 8.0 | C | support.backpack.exchange/exchange/trading/trading-fees.md, tier 1 |
| Pacifica | 4.0 / 1.5 | 4.0 / 1.5 | C | docs.pacifica.fi trading-fees |
| GRVT | 4.5 / 0 | n/a | R | third-party only |
| Paradex | 0 / 0 retail orders | 0 / 0 | C | docs.paradex.trade: retail = UI or interactive-JWT API, 30 orders/min, 300 ms speed bump; Pro takers 4.5 bps |

Round trip = open and close on both legs. Slippage = measured from public order books at the trade size (half spread plus depth walk), 1 snapshot per coin and venue, 17:05-18:03 UTC on 26 Oct (`research\data\books\slippage.csv`, 1,466 coin-venue rows). Plus 2 bps per round trip for price misalignment between venues (basis; sensitivity to 15 bps in 4.4).

| One-way slippage at $2k (bps) | BTC | ETH | SOL | XMR | ONDO | ENA |
|---|---|---|---|---|---|---|
| Hyperliquid | 0.2 | 0.3 | 0.5 | 0.8 | 1.5 | 2.4 |
| Lighter | 0.2 | 0.3 | 0.1 | 2.6 | 3.2 | 2.1 |
| Extended | 0.1 | 0.2 | 0.5 | 2.7 | 5.8 | 2.5 |
| dYdX | 2.0 | 0.9 | 2.2 | **25.7** | **31.8** | **39.5** |

dYdX alt books are one wide quote per side (roughly $3-5k deep, 20-80 bps apart), so the slippage there is mostly half a spread (ONDO, ENA, SEI flat to $5k; XMR steps from 24 to 44 bps by $5k). It moves: XMR on dYdX was 46.9 bps wide in the first snapshot and 6.8 bps 45 minutes later (ONDO, ENA, ALGO, SEI stayed 41-82 bps). Treat every slippage as +-2x.

Transfer frictions (modelled: $1 per transfer, 45 min in flight, sensitivity $0.5-5 and 15-720 min): Extended USDC deposit about 1 min, withdrawal about 5 min (C); Pacifica $1 withdrawal gas (C); Lighter secure withdrawal about 28 min (C, 23 Oct brief); HL $1 withdrawal and dYdX bridge times are **E**, not re-read.

## 3. Spread study (task 2)

### 3.1 The structure: one venue has no interest floor

| Venue | BTC | ETH | SOL | Mean of 8 majors | % hours BTC funding < 0 |
|---|---|---|---|---|---|
| Hyperliquid | 7.2 | 7.8 | 4.9 | 7.1 | 13 |
| Lighter | 5.3 | 6.4 | 3.3 | 5.7 | 18 |
| Extended | 7.9 | 6.9 | 5.0 | 7.2 | 12 |
| Backpack | 8.0 | 8.2 | 6.4 | 6.7 | 11 |
| Pacifica / GRVT / Aster | 6.7 / 7.2 / 4.8 | 6.0 / 6.2 / 4.8 | 3.5 / 5.4 / 2.6 | 7.7 / 6.7 / 5.7 | 17 / 12 / 13 |
| **dYdX** | **-2.5** | **-4.0** | **-6.5** | **0.7** | 40 |
| Binance / Bybit / OKX (ref) | 4.8 / 3.7 / 5.5 | 3.7 / 3.3 / 4.4 | 1.6 / 1.5 / 3.3 | 3.5 / 3.0 / 5.2 | 13 / 19 / 5 |

Mean funding, %/yr, 180 days. dYdX median BTC funding is 0 while the others' median sits at the 0.01% per 8h baseline (C, from the data); that dYdX has no interest component is my inference (E). Either way a 7-10 %/yr gap on the majors is structural. Against a 20 bps round trip: the best BTC pair spread (dYdX-Extended, 10.4% APR) pays back in about 7 days, but the median pair spread of about 2% APR takes about 5 weeks to pay it back, if its sign even holds that long.

### 3.2 How often and how long a spread beats costs

2,604 coin-pairs with measured books on both venues and at least 60 days of overlap (8 tradable venues, 390 coins on 2+ venues). Cost = round-trip fees + measured slippage; "beats cost" = trailing 24 h mean spread x 168 h is at least the round-trip cost (payback in a week).

| Statistic (median over pair-coins unless stated) | Value |
|---|---|
| Share of hours a spread beats cost | 17% (p75 30%, p90 44%); only 6% of pair-coins beat it more than half the time |
| Same, BTC/ETH/SOL pairs | 24% |
| Same, pairs that include dYdX / not | 3.8% / 20% (dYdX alts cost 70+ bps round trip) |
| Length of a beats-cost run | median 20 h (p75 24 h); longest run median 107 h, p90 252 h |
| Half-life of deviations from the pair's mean spread (AR(1)) | 2.5 h (p25 1.3, p75 3.9); only 0.3% above 24 h |
| Persistence: next-72 h mean spread over trailing-24 h spread, when hot | 0.43 (p25 0.30, p75 0.55) |

Reading: short bursts decay within hours and only 43% of a hot reading survives three days, so a rule that chases the trailing day churns. What lasts is the **level** of a spread (XMR, ONDO, section 4.3).

### 3.3 Ranking (in-sample rank on the first 90 days, taker costs, level rule 168 h / 20% APR; OOS = last 90 days)

| # | Coin | Best pair | Mean spread %APR | Cost bps (taker / maker-assisted) | % hours beats cost | Half-life h | IS net %/mo | OOS net %/mo taker | OOS maker |
|---|---|---|---|---|---|---|---|---|---|
| 1 | H | Aster-GRVT | -35.9 | 74.7 / 34.9 | 32.5 | 0.8 | 4.06 | -0.44 | -0.17 |
| 2 | **XMR** | dYdX-Lighter | 46.4 | 68.6 / 9.2 | 56.1 | 2.1 | 3.04 | **3.38** | 3.98 |
| 3 | WTI | dYdX-Lighter | 23.8 | 48.9 / 5.0 | 35.3 | 2.8 | 3.03 | -0.58 | 0.02 |
| 4 | S | Backpack-Lighter | -38.2 | 65.9 / 33.5 | 51.9 | 1.7 | 2.77 | -0.15 | 0.50 |
| 5 | SOXL | GRVT-Lighter | -16.2 | 20.9 / 4.9 | 47.9 | 2.5 | 2.47 | 0.00 | 0.00 |
| 6 | BONK | Backpack-Extended | -17.8 | 42.5 / 24.4 | 46.0 | 3.9 | 2.11 | 0.13 | 0.37 |
| 7 | **ONDO** | Backpack-dYdX | -48.2 | 89.9 / 18.4 | 33.7 | 4.4 | 2.10 | **3.80** | 4.52 |
| 8 | CHIP | HL-Pacifica | -14.1 | 74.6 / 28.1 | 19.6 | 1.5 | 2.06 | -0.20 | -0.04 |
| 9 | LINEA | Backpack-HL | -16.0 | 52.6 / 52.6 | 37.9 | 1.4 | 2.02 | -0.41 | -0.41 |
| 10 | SKR | Backpack-Lighter | 15.3 | 57.2 / 57.2 | 64.4 | 1.9 | 1.99 | 3.29 | 3.29 |
| 11 | LA | Aster-GRVT | -46.3 | 55.1 / 28.0 | 46.7 | 1.0 | 1.93 | 3.51 | 3.70 |
| 12 | JTO | Aster-Backpack | -6.4 | 49.4 / 15.8 | 54.3 | 2.4 | 1.82 | 0.90 | 1.24 |
| 13 | 2Z | Aster-Backpack | -3.2 | 61.3 / 24.1 | 56.3 | 3.5 | 1.82 | 0.49 | 1.12 |
| 14 | TRUMP | Aster-Backpack | 16.0 | 34.2 / 14.6 | 51.3 | 2.9 | 1.70 | 0.03 | 0.23 |
| 15 | OP | Aster-Backpack | 28.5 | 73.3 / 16.6 | 37.5 | 2.3 | 1.47 | 1.48 | 1.86 |

Spread = first venue minus second venue; positive means the first venue pays more to shorts, so the trade is short the first, long the second (XMR and ONDO: short dYdX). Net %/month is per $ of one leg's notional while the rule trades (spread-only simulation, no price path). Full table: `research\data\results\pair_coin_ranking.csv` (2,740 pair-coins, capacity at 5 and 15 bps, run lengths, persistence).
Majors: BTC best pair dYdX-Extended, mean spread 10.4% APR, 51% of hours beats cost, OOS 0.00 %/month; ETH Backpack-dYdX 12.2% APR, -0.12; SOL dYdX-Pacifica 10.0% APR, -0.05; XRP/DOGE/LINK beat cost under 4% of hours.

### 3.4 Does the ranking survive out of sample?

| Test (first 90 days -> last 90 days, 2,195 pair-coins) | Result |
|---|---|
| Payback rule (enter when trailing mean x 168 h >= cost), top 100 pair-coins by IS | IS +1.43, **OOS -0.43 %/month**, only 23% positive; rank correlation 0.19 |
| Sign of a large IS spread (absolute IS mean above 20% APR, 127 pairs) kept in OOS | 80% (100% above 40% APR); OOS mean spread in the IS direction +12.9% APR |
| Level rules, pair-coins selected on IS net > 0.2%/mo (spread-only, taker): 168 h/20% APR, 336 h/40%, 336 h/80% | OOS +0.19, +0.36, +0.54 %/month per pair-coin; the unselected rest -0.05 to +0.02 |

Chasing short bursts loses; holding a persistent level earns a little. That is why section 4 uses level rules.

## 4. Backtest (task 3)

### 4.1 What is simulated (all E)

| Item | Setting |
|---|---|
| Capital | $2,000 split equally across the pair's two venues (pool test: 3 venues), cross margin per venue |
| Positions | delta-neutral pairs, up to 3 at once, at most $1,500 a leg, 15% margin buffer at sizing; leverage 3x (2x, 5x, 10x tested) |
| Signal (no look-ahead, hourly) | **level rule**: enter when the trailing-w mean spread >= T (annualised), the exit-window mean agrees; exit when it falls below T/2; 12 h cooldown. w/T = 168 h/20%, 336 h/40%, 336 h/80%. Cost rule (payback horizon 720 h) also run. Parameters and coin lists chosen on the first 90 days only |
| Funding | credited at each venue's real settlement time (8h venues pay lumps), on the current notional |
| Costs | fees + measured slippage at trade size + 2 bps per round trip. Mode A taker/taker. Mode B posts a maker order on the wider-spread venue (maker fee, no slippage, **fill risk not modelled**) |
| Margin and liquidation | initial 1/lev, maintenance 0.5/maxLeverage (HL meta, 4% default). Every minute each venue is marked at the adverse extreme of its legs (low for longs, high for shorts). Cushion below 40% of initial: pull collateral from the other venue ($1, 45 min in flight) or close. Equity under maintenance = liquidation: legs there lose equity + 1% fee, the surviving legs close at once at taker cost + 5 bps |
| Prices | Binance/Aster 1-minute bars for 118 coins (all majors, 180 days; the rest 95 days), 5-minute bars expanded to minutes for 68 long-tail coins (extremes applied to every minute: conservative), HL 1-hour bars for 3 (APEX, BRENTOIL, COPPER). One reference price for both legs, so price P&L is zero by construction and basis risk is only the 2 bps (sensitivity below) |
| Windows | IS 29 Apr - 28 Jul, **OOS 28 Jul - 26 Oct 2026** (the honest numbers). 95-day price files cover OOS only: IS margin/liquidation checks are incomplete for those coins, IS funding and costs are fine |
| Integrity | P&L = sum of trade nets - transfer fees, checked to 4 decimals in every run; one trade re-derived from raw CSVs (funding $46 on constant notional vs $50 engine, the gap is the +8% price drift) |

### 4.2 Results on $2,000, last 90 days (28 Jul - 26 Oct), 3x

| Pair : rule | Mode | IS %/mo | **OOS %/mo** | OOS $ | OOS $ without top-3 trades | Max drawdown $ (%) | Worst week $ | Trades | Win | Avg hold h | Liq | Transfers |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| dYdX+HL : 168/20 | taker | 3.03 | 3.69 | 218 | **-5** | 32 (1.6) | -23 | 19 | 0.53 | 247 | 0 | 2 |
| dYdX+HL : 168/20 | maker | 2.35 | 7.81 | 462 | 99 | 8 (0.4) | -2 | 25 | 0.60 | 227 | 0 | 3 |
| dYdX+HL : 336/40 | taker | 1.88 | 3.92 | 232 | 15 | 17 (0.8) | -10 | 5 | 1.00 | 519 | 0 | 0 |
| dYdX+Lighter : 336/40 | taker | 0.69 | 2.64 | 156 | -3 | 17 (0.8) | -10 | 4 | 0.75 | 446 | 0 | 0 |
| dYdX+Lighter : 336/40 | maker | 2.58 | 6.27 | 371 | 72 | 6 (0.3) | -2 | 7 | 1.00 | 460 | 0 | 1 |
| dYdX+Extended : 168/20 | taker | 1.62 | 5.98 | 354 | 33 | 38 (1.9) | -24 | 19 | 0.53 | 231 | 0 | 1 |
| Aster+dYdX : 168/20 | taker | 2.51 | 5.64 | 334 | 82 | 40 (2.0) | -32 | 16 | 0.56 | 276 | 0 | 1 |
| Backpack+dYdX : 168/20 | maker | 4.19 | 6.14 | 363 | 109 | 4 (0.2) | +4 | 28 | 0.71 | 230 | 0 | 1 |
| Aster+Backpack : 168/20 (no dYdX) | taker | 2.31 | 1.27 | 75 | -4 | 19 (1.0) | -14 | 35 | 0.49 | 180 | 0 | 1 |
| Aster+Backpack : 168/20 | maker | 2.55 | 2.12 | 126 | 56 | 10 (0.5) | -6 | 38 | 0.68 | 170 | 0 | 1 |
| **HL+Lighter : 168/20** | taker | 0.96 | **-1.70** | -101 | -110 | 105 (5.2) | -83 | 11 | 0.18 | 126 | **1** | 4 |
| HL+Lighter : 168/20 | maker | 2.54 | -0.22 | -13 | -32 | 22 (1.1) | -13 | 39 | 0.41 | 110 | 0 | 0 |

All 28 pairs x 4 rules, OOS, not cherry-picked (n = 99 taker, 102 maker runs):

| Group | Mean %/mo | Median %/mo | Mean without top-3 trades | Share positive | Runs with a liquidation |
|---|---|---|---|---|---|
| All, taker | +0.90 | +0.24 | **-0.28** | 60% | 10 |
| All, maker-assisted | +1.55 | +0.69 | +0.13 | 70% | 9 |
| Pairs with dYdX, taker / maker | +2.50 / +3.99 | +2.35 / +4.14 | -0.01 / +0.68 | 93% / 100% | 1 / 2 |
| Pairs without dYdX, taker / maker | +0.27 / +0.63 | 0.00 / +0.17 | -0.38 / -0.08 | 46% / 58% | 9 / 7 |
| IS-positive pairs only (walk-forward), taker | +0.98 | +0.31 | -0.28 | 64% | 9 |

Capacity: dYdX alt quotes are about $3-5k deep at 25-40 bps one way, other venues are deeper. Size scaling on dYdX+HL taker: $750 a leg +2.7 %/mo (worst week -$15), $1,500 +3.7 (-$23), $3,000 +5.9 (-$44). Roughly $3-5k a leg per coin and $10-20k across the family before slippage eats the carry; $2k is well inside it.

### 4.3 How much is a few outliers

| Fact | Number |
|---|---|
| Top-3 trades as a share of OOS profit, dYdX family | 66% to 102% (taker 75-102%, maker 66-81%) |
| Coins behind it (mean net per run, taker, OOS) | XMR $66, ONDO $62, ENA $14 per run; IS: XMR $35, ONDO $30 |
| XMR episodes (dYdX short, long elsewhere) | 12 Jun-2 Jul (IS), 28 Jul-16 Aug, 20 Aug-16 Sep, 22 Sep-26 Oct |
| ONDO episodes | 4-30 May (IS), 20 Sep-19 Oct |
| XMR dYdX funding by month vs Lighter (%APR) | 5 / 99 / 74 / 82 / 90 / 88 vs 41 / 21 / 17 / 28 / 43 / 8 |
| ONDO dYdX funding by month vs Lighter | 75 / 9 / 11 / 44 / 102 / 76 vs about 10 |
| Median over coins of the absolute dYdX-minus-other spread, by month | 13-18% APR in every month (no drift in the typical coin) |

So the dYdX premium recurs over six months, but it is two coins on one venue. Why (E, a hypothesis): dYdX computes funding from the premium of its own thin, wide book, so a skewed resting quote reads as a large premium while the price stays near the oracle; the payer is whoever is long there.

### 4.4 Sensitivities (OOS, %/month on $2k; base = 3x, 45 min, $1 transfer, 2 bps basis, size $1,500; rule 168 h/20% except dYdX+Lighter 336 h/40%)

| Variant | dYdX+HL taker | dYdX+HL maker | dYdX+Lighter taker | Aster+Backpack taker | HL+Lighter taker |
|---|---|---|---|---|---|
| Base | 3.69 | 7.81 | 2.64 | 1.27 | -1.70 |
| Leverage 2x / 5x / 10x | 3.39 / 3.28 / 3.71 | 4.32 / 8.25 / 8.47 | 2.64 / 2.64 / 2.64 | 0.49 / 0.73 / 1.18 | -1.74 / -1.87 / -2.03 |
| Transfer delay 15 / 180 / 720 min | 3.69 / 3.69 / 3.60 | 7.81 / 7.81 / 7.66 | same | 1.27 / 1.27 / 1.27 | -1.70 |
| Transfer fee $0.5 / $5 | 3.73 / 3.33 | 7.84 / 7.58 | 2.66 / 2.51 | 1.28 / 1.20 | -1.64 / -2.17 |
| Basis allowance 0 / 6 / 15 bps | 3.75 / 3.56 / 3.29 | 7.89 / 7.65 / 7.28 | 2.66 / 2.60 / 2.50 | 1.36 / 1.09 / 0.67 | -1.66 / -1.79 / -1.99 |
| Slippage x0.5 / x2 / **x4** | 4.32 / 2.25 / **-0.36** | 7.95 / 7.51 / 6.93 | 2.95 / 2.03 / 0.80 | 1.83 / 0.26 / **-2.54** | -1.27 / -2.57 / -4.25 |
| Close instead of transfer | 4.38 | 7.28 | 2.64 | 0.32 | -0.76 |
| 1 / 5 positions at a time | 2.98 / 3.17 | 3.33 / 6.31 | 2.64 / 2.64 | -0.70 / 1.10 | -1.71 |
| Position size $750 / $3,000 | 2.68 / 5.92 | 5.43 / 8.96 | 1.33 / 4.07 | 0.88 / 1.16 | -0.07 / -1.82 |

Taker results die at 4x measured slippage (a bad day for dYdX books). Delay, transfer fee, leverage and basis hardly matter at this size. Minimum margin cushion (share of initial cushion left) fell to 0.06-0.14 with 12 h transfers: no liquidation, but one fast move from it.

### 4.5 Other tests

| Test | Result |
|---|---|
| Majors only, coins fixed ex ante, level rule 336 h, thresholds 5/10/20% APR, all 28 pairs, 180 days | taker mean +0.09 / +0.16 / +0.06 %/mo (median 0.07 / 0.08 / 0.00), maker +0.31 / +0.35 / +0.18. Best pairs dYdX+GRVT +0.8 (taker) and dYdX+X about +1.0 (maker). First half +0.21 to +0.27, second half -0.14 to -0.02 (taker). No liquidations |
| 3 venues, capital pooled (dYdX+HL+Lighter), OOS | taker +3.8 to +4.0 %/mo, maker +4.3 to +6.3; $ without top-3: -11 to +112 |
| Liquidations | 67 liquidated trades in 28 of the grid runs (42 OOS, 25 IS), 61 of them in non-dYdX pairs; exits cluster on market-wide wicks (1 and 8 Jun, 27 Jul, 22 Aug, 30-31 Aug, 24 Sep); worst single trade -$320 (16% of capital, IS, maker mode) on Aster+GRVT in H, a thin small cap |
| Transfers | 0-5 per 90 days in the best configs, $1-7 in fees; delay barely changes the P&L but it is when a liquidation would happen |

## 5. Same-venue spot + perp (task 4)

| Venue | Spot and perp for the same asset | Does spot count as perp collateral? | Tag |
|---|---|---|---|
| Lighter | ETH, LINK, UNI, AAVE, LDO, SKY, LIT (+ XAUT/XAU) | **Yes with Unified Trading Account** (web only) + Multi-Asset Margin: ETH LTV 80%, weETH 70%, XAUT 70%. Docs name the basis trade as a use case. Fees 0/0 | C docs.lighter.xyz/trading/multi-asset-margin.md, unified-trading-accounts.md |
| Extended | BTC, ETH (`BTCSPOT-USD`, `ETHSPOT-USD`) | Yes: wBTC and ETH count at 90% of equity | C docs.extended.exchange unified-margin-and-balances |
| Pacifica | SOL spot | Yes, SOL only, LTV 0.8, hedge bonus, $10k per-asset cap | C docs.pacifica.fi spot-collateral, /api/v1/spot_assets |
| Backpack | 60+ alts, BTC, ETH, SOL | Yes, haircut function per asset (borrow-lend) | C /api/v1/collateral |
| Hyperliquid | UBTC, UETH, USOL, HYPE, PUMP, ENA, XPL, ZEC, AVAX ... | Unified account shares **USDC** only; HYPE/BTC collateral needs portfolio margin (account value > $10k or $5M volume) | C docs account-abstraction-modes, portfolio-margin |
| Paradex | ETH | **No**: non-USDC balances do not count as free collateral; ETH spot book empty | C docs.paradex.trade non-usdc-balances-collateral |
| Aster | BTC, ETH, BNB, many | not verified | U |

Capital model: unified margin = spot x 1.10; separate margin = spot x (1 + 1/3). Costs: spot + perp taker fees and measured depth slippage on both books, entry and exit. Funding is the short perp's; no staking yield on the spot. "Always on" = hold the 180 days through negative stretches. Table: `research\data\results\spotperp.csv` (88 venue-coin rows).

| Venue : asset | Mean funding %APR (last 30 d) | Round trip bps | Margin | Net %/yr on capital | $/month on $2k |
|---|---|---|---|---|---|
| Lighter : ETH | 6.4 (5.6) | 3.8 | unified | 5.7 | 9.5 |
| Extended : BTC / ETH | 7.9 (7.3) / 6.9 (8.5) | 20.4 / 15.6 | unified | 6.8 / 6.0 | 11.4 / 10.0 |
| Backpack : BTC / ETH | 8.0 (10.4) / 8.2 (9.9) | 30.1 / 30.1 | unified | 6.7 / 6.9 | 11.2 / 11.5 |
| Hyperliquid : BTC / ETH / HYPE | 7.2 / 7.8 / 10.0 | 23.4 / 24.5 / 23.9 | separate | 5.1 / 5.5 / 7.2 | 8.4 / 9.1 / 11.9 |
| Aster : BTC | 4.8 | 16.4 | separate | 3.4 | 5.6 |
| Binance : BTC (ref) | 4.8 | 34.0 | separate | 3.1 | 5.1 |
| Lighter : LIT | 13.9 (6.2) | 16.4 | separate | 10.2 | 17.0 |
| Backpack : XPL / NEAR / PEPE (alts, selected in-sample) | 14.3 / 18.4 / 13.6 | 45 / 114 / 67 | unified | 12.1 / 14.6 / 11.2 | 20 / 24 / 19 |

Reading: majors give 5-7 %/yr net, which is $9-12 a month and close to a money-market yield (I did not fetch a current rate). Entering only when funding is positive did worse than staying on (dynamic rule, same table). The alts pay more but their spot books are thin (Backpack NEAR 114 bps round trip, Lighter LINK spot 30 bps one way) and the best ones were picked looking backwards. The 6-9 %/yr gap to Binance (3-5%) is the same interest-floor effect as in 3.1.

## 6. Venue eligibility: verbatim text, no judgement

Fetched 27 Oct 2026 by direct page reads. "Residence / location / citizenship" is as worded in each quote. I did not judge Jenson's position under any of them.

| Venue | Restricted-region clause (verbatim) | KYC wording (verbatim) | URL |
|---|---|---|---|
| **Hyperliquid** | **Not retrieved**: hyperliquid.xyz/terms returns HTTP 403 / S3 AccessDenied, app.hyperliquid.xyz/terms renders no text, a web search found no copy. Nothing quoted | not retrieved | https://hyperliquid.xyz/terms , https://app.hyperliquid.xyz/terms |
| **Lighter** (mainnet ToS, "Last updated DECEMBER 29, 2025") | "OUR SERVICES WERE NOT DEVELOPED FOR, AND ARE NOT AVAILABLE TO PERSONS OR ENTITIES WHO RESIDE IN, ARE LOCATED IN, ARE INCORPORATED IN, OR HAVE A REGISTERED OFFICE OR PRINCIPAL PLACE OF BUSINESS IN THE UNITED STATES OF AMERICA, CANADA, THE UNITED KINGDOM, CHINA, NORTH KOREA, RUSSIA, UKRAINE, CUBA, IRAN, VENEZUELA, SUDAN, BELARUS, MYANMAR OR SYRIA." The same page carries a second copy of this sentence ending "...IRAN, VENEZUELA, OR SYRIA." | none stated. "We may log your IP address through the Interface in order to enforce access restrictions. We do not collect any other personal data through the Interface, and your interaction with the Protocol will solely be through your public digital wallet address." | https://lighter.xyz/terms |
| Lighter on Robinhood Chain (points terms, section 6) | "For both the Points Program and perpetual futures trading on Lighter on Robinhood Chain, the following countries and regions are restricted:" Belarus (BY), Canada (CA), China (CN), Cuba (CU), Iran (IR), Myanmar (MM), North Korea (KP), Russia (RU), Singapore (SG), South Sudan (SS), Sudan (SD), Switzerland (CH), Syria (SY), Ukraine (UA), United Arab Emirates (AE), United Kingdom (GB), United States (US), Venezuela (VE) | none stated in that section | https://docs.lighter.xyz/programs/lighter-on-robinhood-chain-points.md |
| **dYdX v4** (software terms, "Last updated March 12, 2026") | "(A) With respect to the dYdX Perpetuals Trading Software: Persons or entities who reside in, are located in, are incorporated in, have a registered office or principal place of business in, or are operated or controlled from, the United States, Canada or the United Kingdom; and (B) With respect to all dYdX Software: (i) Persons or entities who reside in, are citizens of, are located in, are incorporated in, have a registered office in or principal place of business in, or are operated or controlled from any Restricted Territory." Also: "USE OF ANY TECHNOLOGY OR MECHANISM, SUCH AS A VIRTUAL PRIVATE NETWORK ("VPN") TO CIRCUMVENT THE RESTRICTIONS SET FORTH HEREIN IS PROHIBITED." Integration docs: "The client application should block the user from certain countries (see the list of countries currently blocked)." (front ends can add countries) | none stated in these terms | https://dydx.exchange/terms , https://docs.dydx.xyz/interaction/integration/integration-compliance |
| **Extended** | "'Restricted Persons' includes any individual or entity residing in, located in, incorporated in, or with a registered office in any jurisdiction in which access to or use of the Extended Protocol is restricted, including without limitation: (A) Afghanistan, Canada, China (Hong Kong), Cuba, Iran, Iraq, Yemen, North Korea, Russia, Syria, Seychelles, Ukraine (Crimea, Donetsk, Kherson, Luhansk and Zaporizhzhia), the United Kingdom and the United States of America" | none stated. ToU: "We reserve the right, at our sole discretion, to deny access to the Services if a Know Your Transaction (KYT) risk assessment indicates that an engagement poses a risk beyond our company's risk tolerance or violates our internal policies and procedures." | https://docs.extended.exchange/extended-resources/legal/restricted-countries.md , .../legal/terms-of-use.md |
| **Aster** (T&C, "Last updated: February 25, 2026") | "The Services are not available to, and you are expressly prohibited from using them if you reside in, are located in, are incorporated in, or have a registered office or principal place of business in any of the following jurisdictions (each a "Prohibited Jurisdiction"): the United States of America, Canada, the United Kingdom, China, North Korea, Russia, Ukraine, Cuba, Iran, Venezuela, or Syria." Also: "You represent and warrant that your stated location is accurate and that you will not use any means to circumvent location restrictions." | "We may implement limited identity verification procedures to comply with applicable regulations." and "We reserve the right to refuse or limit Services to any User who does not comply with our identity verification requests." | https://docs.asterdex.com/resources/terms-and-conditions.md |
| **Backpack** | "We currently do not serve residents of the following countries and regions: North Korea, Iran, Cuba, Crimea Region of Ukraine, Sevastopol Region of Ukraine, Luhansk Region of Ukraine, Donetsk Region of Ukraine ... Residents from these areas will not have access to the services provided by Backpack Exchange." and "If you reside in any of the countries or regions listed below, we are not currently able to serve you, but we are working towards being able to do so in the future: Canada, Japan, New Zealand". The User Agreement (/legal/general-legal/user-agreement) was not extractable | "KYC (Know Your Customer) is a standard process required by global financial regulations." (page "Why KYC is Required?"; the support site also lists "Identity Verification" under account setup) | https://support.backpack.exchange/exchange/exchange-account/identity-verification/supported-regions.md , .../why-kyc-is-required.md |
| **Pacifica** | "Access to Trading on Pacifica is strictly prohibited for individuals or entities residing in, incorporated in, or operating from, but not limited to, the United States of America, Cuba, the Crimean Peninsula (including Sevastopol), Iran, Afghanistan, Syria, and North Korea (collectively, the "Restricted Jurisdictions"). Access to trading functionality from IP addresses from any Restricted Jurisdiction is programmatically restricted." | none found in the pages read | https://docs.pacifica.fi/trading-on-pacifica/overview.md |
| GRVT, Paradex, Orderly | **Not retrieved** (GRVT terms HTTP 403; Paradex and Orderly terms URLs not found). Nothing quoted | not retrieved | https://grvt.io/terms-of-use |

Note for Jenson: the Lighter mainnet page itself carries two different country lists (with and without Sudan, Belarus, Myanmar); the 23 Oct brief quoted the longer one. Neither names Singapore; the Robinhood-chain terms above do.

## 7. Failure modes

| Risk | What happens | In the numbers |
|---|---|---|
| Regime and concentration | The dYdX premium is two coins; if dYdX changes its funding formula, listings or books, the edge goes | 66-102% of OOS profit from the 3 best trades |
| Execution | Taker costs on dYdX alts are 60-90 bps a round trip; maker entries need fills in books with 40-80 bps spreads, adverse selection and leg risk | taker vs maker: 3.7 vs 7.8 %/mo on dYdX+HL; taker goes negative at 4x slippage |
| Liquidity | One resting quote about $5k deep; spreads move 7x within an hour (XMR) | capacity about $3-5k a leg per coin |
| Gap risk on thin small caps | A 30-40% wick on a coin with 3x per venue and 45 min transfers: unhedged venue liquidates | 6 market-wide wick days, worst single trade -$320 (16%), 61 of 67 liquidated trades are in non-dYdX pairs |
| Basis | Per-venue mark prices diverge in stress, so a "hedged" pair liquidates one side early | modelled as 2-15 bps cost only; the single-reference-price engine cannot show it |
| Venue and chain | Lighter paused or lagged (17 and 20 Oct per the 23 Oct brief), dYdX chain halts, HL outages, ADL, delistings, funding caps, bridge delays | not in any number |
| Collateral stranding | Price drift moves equity to the winning venue; transfers cost time and fees; Lighter standard API is 60 requests a minute | 0-5 transfers per 90 days |
| Operations | 24/7 monitoring, nonce and rate-limit handling, taxes on every funding payment | not costed |
| Selection and multiple testing | 28 pairs x 4 rules x 2 modes; walk-forward limits but does not remove it; one 90-day OOS window | rank correlation IS to OOS only 0.19 on the payback rule |
| Eligibility and terms | Section 6; accounts can be restricted on location evidence ("log your IP address", "programmatically restricted") | not costed |

## 8. Assumptions and gaps

- One order-book snapshot per coin and venue (plus a repeat for 11 coins); depth and spread change by the hour. Funding is realised, not the predicted rate a live bot would see.
- Maker mode (B) has no fill-probability or adverse-selection model: treat it as an upper bound, mode A as the base.
- The coin universe is the 390 coins on 2+ tradable venues with a measured book at the snapshot; delisted markets are missing; IS-selected coin lists, capped at 25 per pair and rule.
- 68 long-tail coins are tested on 5-minute extremes expanded to minutes and 3 on 1-hour bars; 118 coins (all majors included) are on 1-minute bars. One reference price per coin (Binance or Aster).
- Equity and commodity perps (HIP-3, Lighter, Extended RWA) are in the data and the selection; their off-hours behaviour is not modelled.
- Paradex is a 6-hour sample, GRVT fees are third-party, dYdX fees come from a search summary of the docs page, HL withdrawal and dYdX bridge times are estimates.
- No view on Singapore or Indonesian rules, taxes, or whether using these venues is permitted for Jenson.

## 9. Reproduce (`tools\`, Python 3.12, numpy and requests only)

| Step | Command |
|---|---|
| Funding history | `research_funding_fetch.py --venues hl,lighter,dydx,aster,backpack,extended,grvt,orderly,pacifica,aevo,binance,bybit,okx --universe-file research\data\funding\universe.json`; `--venues paradex --days 120 --paradex-step-h 6` |
| Margin metadata | `research_funding_meta.py` |
| Books | `research_funding_books.py --coins-file ... --venues ... --passes 2`; spot: `research_funding_spotperp.py books` |
| Prices | `research_funding_prices.py --coins-file ... --days 180` (`--interval 5m` for the long tail, `--hl-fallback`) |
| Study | `research_funding_inventory.py`; `research_funding_analyze.py`; `research_funding_run.py persist / select / rank / grid / sens / pool`; `research_funding_majors.py`; `research_funding_spotperp.py analyze` |
| Engine | `research_funding_backtest.py` (shared model in `research_funding_lib.py`, `research_funding_common.py`) |

Result files: `grid_taker.csv`, `grid_mw.csv` (+ `.trades.json`), `sens.csv`, `pool.csv`, `majors.csv`, `persistence.json`, `pair_coin_ranking.csv`, `pair_stats.csv`, `spotperp.csv`, `is_selected_coins*.json`.
