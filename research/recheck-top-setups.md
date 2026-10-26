# Independent re-check of the two top setups (27 Oct 2026)

Reviewer: second pass, written to break the claims, not to confirm them. Read-only: public endpoints and docs, no accounts, keys or orders, no git.
Own code: `C:\Users\JENSON~1\AppData\Local\Temp\claude\C--Users-JensonRadjawali-Downloads\44a29265-4280-456b-b6c6-cd059c29cc9f\scratchpad\` (`rk.py`, `bt.py`, `suite.py`, `liq.py`, `s*.py`, `b*.py`); it reads only the cached CSV/NPZ under `research\data\` and does not import `tools\research_funding_*.py`. I read their backtest engine only for look-ahead and conventions.
Tags: **C** = read today from a venue API or doc; **M** = measured by my code from the cached data; **E** = my estimate; **U** = not verified.
Windows: IS = 29 Apr - 28 Jul 2026, OOS = 28 Jul - 26 Oct 2026 (data end 26 Oct 17:00 UTC). Money is on $2,000 capital, $1,500 notional per leg unless stated, 3x leverage, taker fills.

## 0. Verdicts

| Claim | Verdict | One-line reason | Expected on $2k | Range |
|---|---|---|---|---|
| A: short dYdX / long elsewhere on the "dYdX-premium family", +2 to +6 %/mo OOS | **FRAGILE** | Arithmetic reproduces (my OOS +4.5 to +5.8 %/mo), but the profit is one Sep-Oct rally event plus one coin (XMR). Without the event it is +1.8 to +2.6 %/mo, and it breaks at 4x slippage and at 3x leverage | **about +$25 a month (+1.2 %)** | -$40 to +$70 |
| B: same-venue spot + perp carry on BTC/ETH, net 5-7 %/yr | **CONFIRMED (small)** | Every number re-derives; funding was positive in all six months and every 30-day window; spot collateral is documented on both venues. It is a 5-6 % yield with venue risk, not an edge | **about +$9 a month (5.4 %/yr)** | +$3 to +$13 |

## 1. Claim A

### 1.1 Convention checks (items you asked for)

| Check | Result | Evidence |
|---|---|---|
| Funding sign per venue | Consistent. Daily-mean funding correlates positively with Hyperliquid on BTC/ETH/SOL for Lighter (0.50-0.61), Extended (0.22-0.54), Backpack (0.25-0.60), dYdX (0.18-0.38). No flipped venue. dYdX docs: "When the price is too high, longs pay shorts" | M, C docs.dydx.xyz/concepts/trading/funding |
| 1 h vs 8 h normalisation | All five venues used are `interval_h = 1` in the CSVs. The 0.01 %/8 h baseline shows up as 1.25e-5 per hour on 54 % (HL), 67 % (Extended), 68 % (Backpack), 43 % (Lighter) of BTC hours, so those venues are per-hour. dYdX is also per hour (docs: "Funding Rate = (Premium Component / 8) + Interest Rate Component", paid every hour). **Direct payment test (C, live):** across the 20:00 UTC tick the on-chain `funding_index` rose by 437 (XMR), 44 (ONDO), 48 (SEI), 32 (ALGO), 104 (BTC), 3 (ENA); the indexer's rate for that hour times the oracle price in quantums gives 438, 44.0, 48.6, 32.6, 104.8, 3.1, ratio 0.96-1.00. So the CSV's dYdX `rate_1h` is exactly what a position pays or receives per hour, with no further 1/8 and no 8x error. The 46-minute `nextFundingRate` path also fits rate = mean premium / 8 (book-implied premium sum 1.2-1.7x the implied one; a no-/8 reading is 5-7x off). | M, C |
| dYdX has no baseline | Live API `defaultFundingRate1H = 0` for XMR, BTC; chain `default_funding_ppm = 0` for XMR (cross market). Docs: interest component 0 % for cross markets. So dYdX BTC funding sits near 0 (median 0, 23 % of hours exactly 0) while the others sit at 10.95 %/yr baseline. That gap is structural | C |
| Fees | dYdX tier 1 maker 1.0 / taker 5.0 bps confirmed on chain (`feetiers` 100 / 500 ppm). Lighter 0, Extended 2.5 taker, HL 4.5, Backpack 5.0 as in the report | C |
| Slippage vs recorded books | The cost model uses one snapshot. dYdX alt spreads at that snapshot (ONDO 64, ENA 79, SEI 55, ALGO 41 bps) match my live reads at 19:42 UTC (ONDO 51, ENA 98, SEI 58, ALGO 64 bps), so alts are stable. XMR is not: 47 bps (17:36), 6.8 (18:47), 6.4 (19:08), **127 bps** (19:42). One-way cost on XMR therefore ranges 3-63 bps | M, C |
| Look-ahead | None found. Engine: signal at hour i uses stamps <= i, funding is credited from i+1, prices at the hour close. My rebuild with entry +1 h, +6 h, +24 h changes the result by 0.03-0.4 pp/month. Coin lists were chosen on the first 90 days (XMR, ONDO, ENA, TRUMP, ... and ALGO for the HL pair); **SEI was never IS-selected**, so "family = XMR, ONDO, ENA, ALGO, SEI" is a hindsight label | M, code read |
| Survivorship | All 72 dYdX markets have the full 4,4xx hourly rows; the five family coins have 99.9-100 % coverage on every partner venue that lists them (ALGO has no Lighter or Backpack market). Delisted markets (HL 56, Lighter 20) are absent from the data; none of the family is delisted, but the universe-wide rule tests cannot see coins that died | M |

### 1.2 My replication vs the report (own simulator: level rule on the trailing mean of dYdX minus partner, 3 positions, 1,500 USD/leg, fees + measured slippage + 2 bps basis, funding credited at the real settlement hours)

| Configuration | My IS %/mo | My OOS %/mo (USD, 90 d) | Report OOS %/mo |
|---|---|---|---|
| dYdX+HL, report's IS-selected coins, 168 h / 20 % | 2.91 | 4.54 (271) | 3.69 (218) |
| dYdX+Extended, report's coins | 3.62 | 5.77 (344) | 5.98 (354) |
| dYdX+Lighter, report's coins (report used 336 h / 40 %) | 3.50 | 4.85 (289) | 2.64 (156) |
| Family fixed in hindsight (5 coins), dYdX+HL | 2.32 | 5.79 (346) | n/a |
| **XMR only**, dYdX+Lighter | 1.97 | 2.35 (140) | n/a |
| **XMR only**, dYdX+HL | 1.54 | 1.56 (93) | n/a |
| Maker on dYdX, no fill risk (upper bound, family) | n/a | 7.23 (dYdX+HL), 7.97 (dYdX+Lighter) | 7.81, 6.27 |

The headline numbers reproduce within about 1 pp. Rule parameters: windows of 168 h or more are positive in both halves for 168/10 through 720/20 (IS +0.5 to +2.9, OOS +3.4 to +5.6 %/mo); a 72 h window loses in IS (-0.6). Chasing short bursts fails, as the report says.

### 1.3 Stress tests (OOS %/month on $2k; taker, measured costs)

| Stress | dYdX+HL (report coins) | dYdX+Lighter | dYdX+Extended | XMR only, dYdX+Lighter |
|---|---|---|---|---|
| Base | 4.54 | 4.85 | 5.77 | 2.35 |
| Slippage x2 | 3.05 | 2.84 | 4.10 | 1.40 |
| **Slippage x4** | **0.07** | **-1.18** | 0.76 | **-0.49** |
| Enter +1 h | 4.51 | 4.78 | 5.71 | 2.31 |
| Enter +6 h / +24 h (family fixed, dYdX+HL) | 5.63 / 5.38 | | | |
| Basis allowance +15 / +30 bps per round trip (family, dYdX+HL) | 5.47 / 5.09 | | | |
| Leverage 2x instead of 3x (fewer parallel positions) | 3.45 | 3.20 | 4.01 | |
| **Without the top 3 trades** (USD per 90 d, in %/mo) | 50 (0.84) | 57 (0.96) | 55 (0.93) | -14 (-0.24) |
| **Without the 18 Sep - 21 Oct event** (57 d left) | **2.61** | **2.02** | **1.76** | **1.36** |
| The event window alone (34 d, USD) | 162 | 214 | 272 | |
| IS (first 90 d) | 2.91 | 3.50 | 3.62 | 1.97 |
| Rolling 90-day windows, every 15 days, family (n = 7, overlapping) | 1.8 to 5.9, all positive | 2.2 to 6.6, all positive | | |

Reading: positive at 1x and 2x slippage and with a delayed entry; dead at 4x (a bad dYdX book day, which XMR showed at 19:42 today: 127 bps). All columns are taker on both legs, no maker fills. The top-3 test is almost uninformative for a carry with 7-16 trades and 3 long holds, so I rely on the next two rows.

### 1.4 Where the profit really comes from

| Fact | Number |
|---|---|
| The 18 Sep - 9 Oct dYdX funding spike (weekly mean %APR, weeks of 18 Sep / 25 Sep / 2 Oct) | ENA 167 / 317 / 21, SEI 165 / 321 / 62, ONDO 290 / 224 / 55, ALGO 149 / 109 / 15, XMR 80 / 130 / 86. Outside it SEI sits near 0 for six months and ENA near 0 except early May |
| What the market did in that window (17 Sep to the high) | SEI +100 %, ENA +97 %, ONDO +74 %, ALGO +61 %, XMR +27 %, BTC +15 %: a violent alt rally. The carry was paid to shorts **while the short leg was losing 60-100 %** |
| Single trades overlapping 18 Sep - 21 Oct, my sim, net USD | SEI 166, ONDO 146, ENA 111, XMR 89, ALGO 127 (20 Aug - 6 Oct, partly before the event). One correlated event, not independent samples |
| Spread dYdX minus Lighter, last 1 d / 7 d / 30 d / 90 d (%APR) | XMR 110 / 66 / 80 / 60; ONDO 25 / 8 / 66 / 66; ENA -6 / -9 / 62 / 31; SEI 19 / 19 / 105 / 48. **Today only XMR still carries a premium; ONDO, ENA, SEI are back near zero** |
| Parameter-free test: hold short dYdX / long partner for 90 days, $1,500 a leg, one round trip, every start date (10th to 90th percentile of net) | XMR/Lighter +$157 to +$245 (median 201, 100 % of start dates positive, = $68 a month); ALGO/HL +$55 to +$171 (100 %); ONDO +$16 to +$229 (100 %); **ENA -$42 to +$103 (42 % positive), SEI -$38 to +$159 (36 %)** |
| 30-day blocks of dYdX minus median of the four others (%APR) | XMR -22, 65, 24, 85, 34, 75; ONDO 79, 4, -1, 10, 61, 119; ENA 45, -7, -9, -5, 5, 100; SEI 1, 9, -8, -1, 18, 135 |

So there are two different things in the claim: **XMR (and to a lesser degree ALGO and ONDO) is a persistent, positive carry** in every 90-day window since April; **ENA and SEI are only the September event**. The "+2 to +6 %/mo" headline is an average over both.

### 1.5 Liquidation and wicks (1-minute adverse extremes, 45-minute collateral transfer, $1 fee, donor = the other leg's surplus)

| Test | Result |
|---|---|
| Worst move inside any 45 minutes, from window-start close (up / down, %) | XMR 9.7 / 12.9, ONDO 23.7 / 29.9, ENA 13.1 / 17.2, ALGO 11.5 / 14.1, SEI 11.3 / 13.2 (BTC 7.7 / 5.4, ETH 10.5 / 6.6). dYdX margin on these five: IMF 20 %, MMF 10 % (C live API) |
| Rule trades, 180 d (19 trades dYdX+Lighter, 28 dYdX+HL), liquidations with top-ups arriving after 45 min | **2x: 0**, **3x: 2 in each set**, 5x: 6-8. Both 3x hits are the short dYdX leg in a rally: ONDO +73 % over 3 weeks (22 May) and SEI +34 % in 3 days and +9.5 % in 45 minutes (21 Sep). With no top-ups at all, 3-4 trades die from price drift alone at 2x and 6-7 at 3x |
| Naive 90-day holds, 12 start dates, N = 1,500 | XMR: 1.5x 0 of 12, 2x 1, 3x 6. ONDO: 0, 0, 7. ALGO: 0, 0, 2 |
| Cost of a liquidation (E) | The short is closed at the squeeze top and the long keeps its gain only if the price stays up; if the wick reverses you lose 15-25 % of one leg (-$200 to -$350). The report's own worst trade was -$320. Expected drag at 3x: about 2 events per 6 months x $100-200 = -$30 to -$65 a quarter |

Caveat: the reference is Binance/Aster, SEI and part of XMR are 5-minute bars expanded to minutes, and dYdX liquidates on its own oracle (a median of exchanges), so a single-exchange wick may not reach it. The hedge across venues needs top-ups in minutes; Lighter withdrawals are about 28 minutes (C, per the 23 Oct brief), dYdX deposits are not instant. **Run 1.5x-2x per venue, not 3x.**

### 1.6 Practical checks

| Question | Answer |
|---|---|
| Does dYdX's formula explain the premium? | Yes, mechanically. Premium = (max(0, impact bid - index) - max(0, index - impact ask)) / index, impact notional = 500 USDC / IMF = **$2,500** for all five coins (IMF 0.2), sampled each minute (median of validator votes), averaged hourly, rate = premium / 8, interest 0. Hyperliquid documents `F = average premium + clamp(interest - premium, -0.0005, 0.0005)` (C, 8 h rate paid at 1/8 per hour), which flattens funding to the 0.01 %/8 h baseline unless the premium is large; Lighter, Extended and Backpack behave the same in the data (baseline on 43-68 % of BTC hours; formula not read, **E**). Last 24 h on XMR, mean per hour: HL 2.6e-5, Lighter 1.2e-5, dYdX 1.4e-4 (range 0.02-3.8e-4). dYdX has no dead zone, so every bp the book sits above the index is paid in full, and one resting quote above the index sets it (thin books, 40-130 bps wide) |
| Is there a cap that matters? | No. Chain params: `funding_rate_clamp_factor_ppm` 6,000,000, `premium_vote_clamp_factor_ppm` 60,000,000, `min_num_votes_per_sample` 15. Cap = 600 % x (IMF - MMF) = 60 % per 8 h; the highest hourly rate seen is 0.27 % (XMR) |
| Could it change? | Yes. Clamp factors, the interest default, liquidity tiers and the sampling parameters are governance-adjustable (docs: default settings "will be subject to adjustments by the applicable Governance Community"; vote 220 already set the isolated-market interest). A single market maker tightening a quote removes the premium within the hour: XMR went from 47 to 6.8 bps wide in 70 minutes |
| Is the premium endogenous to our size? | Probably. Live check at 19:42 on ONDO: bid 12.4 bps above the oracle with only $1,242 at the top, premium 1.4 bps. Removing $1,500 of bids (our short) takes the impact premium to 0. Other coins: top bid levels $98-$5.8k. The report's size-scaling row (+5.9 %/mo at $3,000 a leg) assumes no such effect |
| Depth for $1-1.5k per leg | Partner venues: yes (Lighter XMR $17k within 10 bps, 2.6 bps slippage at $2k; HL $26k; Extended $50k). dYdX: top quote $1-7k per side at 40-130 bps wide, so $1.5k fits in one level at about half the spread (21-40 bps) but is 20-100 % of the top level |
| dYdX size of the market | Open interest XMR $172k, ONDO $154k, ENA $136k, ALGO $131k, SEI $80k; 24 h volume $16-111k (C live). Last 180 d: 61-76 % of hours have **zero** trades, average trade $31-92, average volume $290-830 an hour (candles). $1.5k is 1-2 % of OI and 6-17 % of a day's volume |
| Is the maker mode credible? | Not as a base case. A resting $1.5k order needs 6-17 % of a day's volume on the right side; expect hours to fill, partial fills with leg risk on the hedge, and adverse selection. The +2 to +4 pp it adds is an upper bound (the report says so) |
| Basis, which the single-price engine cannot show | dYdX order-book mid vs Binance/Aster close (hourly candle `orderbookMidPriceClose`): mean +22 to +79 bps, standard deviation 56-163 bps; **+66 to +137 bps when dYdX funding is above 1e-4**, +12 to +44 when it is 0. On the rule's own trades the realised basis P&L (entry minus exit, 5-hour median) was positive: +$288 IS, +$98 OOS for the family, +$264 over 180 d for XMR alone, standard deviation $12-42 a trade. So the 2 bps allowance is not hiding a loss in sample, but it is mean-reverting noise worth roughly +-$80 a quarter, and part of the positive sign is XMR's book decaying from +100 bps in June to +15-30 bps now (not repeatable) |

### 1.7 Verdict A: FRAGILE

What survives: XMR carry (short dYdX / long Lighter or HL) earned +$31 to +$47 a month in the rule backtest and about $50-68 a month in a parameter-free 90-day hold in both halves, and every start date since April was positive over 90 days. ALGO is the same at about half the size. Spreads and costs reproduce; no look-ahead; fee and unit conventions check.

What does not: (1) +2 to +6 %/mo OOS is an average of XMR plus one rally event that gave ONDO, ENA, SEI, ALGO their month, and that event is already over (ONDO, ENA, SEI spreads are about zero this week); (2) taker profit is gone at 4x slippage, and dYdX XMR showed a 127 bps spread today; (3) at 3x leverage two of the biggest trades are liquidated by the same rally that produced the funding; (4) maker numbers have no fill model on books that trade 1 hour in 3; (5) the premium is set by $1-7k of resting quotes and your own order is the same size.

My number for $2k, one XMR position of about $1,500 per leg at 1.5-2x, small ALGO/ONDO option when their spread is above 40 %APR:

| Component (E) | Weight | $/month |
|---|---|---|
| XMR premium keeps its 6-month average (about 60 %APR spread: $75 gross minus about $7 trading cost) | 45 % | +60 |
| Premium halves | 30 % | +30 |
| Premium disappears, exit costs only | 25 % | -8 |
| Probability-weighted carry | | +34 |
| One more rally event (it happened once in six months; weight 20 %) | | +10 |
| Wick or liquidation at 2x about once a year at -$150, plus transfers and operations | | -15 |
| Dearer books than the snapshot (XMR spread 6-127 bps) and own-order impact on the premium | | -5 |
| **Expected** | | **about +$25 (+1.2 %/mo)**, range -$40 to +$70 |

Single biggest risk: the premium is a thin-book artefact of one venue's formula and one or two market makers (and it paid out most during rallies that stress the short leg); a quote change, a governance change or your own order can switch it off, and a rally at 3x can liquidate the short before the top-up lands.

## 2. Claim B: same-venue spot + perp carry on BTC/ETH

### 2.1 Re-derivation (own code, 29 Apr - 26 Oct, short perp, long spot, funding received)

| Leg | Mean funding %APR (report) | First 90 d / last 90 d | Last 30 d | Worst rolling 30 d / 10th pct | Worst rolling 90 d | Hours with negative funding | Max drawdown of cumulative funding |
|---|---|---|---|---|---|---|---|
| Lighter ETH | 6.35 (6.36) | 5.6 / 7.1 | 5.6 | 3.3 / 4.2 | 5.6 | 14 % | 0.07 % of notional |
| Extended BTC | 7.91 (7.91) | 7.7 / 8.1 | 7.3 | 5.2 / 6.7 | 7.7 | 12 % | 0.10 % |
| Extended ETH | 6.93 (6.93) | 6.6 / 7.3 | 8.5 | 4.2 / 5.1 | 5.5 | 16 % | 0.10 % |

Monthly means (%APR) Lighter ETH 3.3, 4.4, 9.2, 7.6, 8.0, 5.6; Extended BTC 5.2, 8.9, 9.1, 6.9, 10.1, 7.3. Positive in every month and in every rolling 30-day window. Units and sign are consistent with the other venues (section 1.1). Gap: 0.0-0.1 % of hours missing.

Net on capital (spot + perp costs from the recorded spot and perp books; $2k):

| Leg | Round trip bps (1x / 4x slippage) | Net %/yr on capital, 12-month hold, capital factor 1.0 / 1.1 / 1.25 | $/month on $2k | Same, 3-month hold at 4x slippage, factor 1.1 |
|---|---|---|---|---|
| Lighter ETH | 3.8 / 15.4 | 6.31 / 5.74 / 5.05 | 10.5 / 9.6 / 8.4 | 5.21 % |
| Extended BTC | 20.4 / 51.4 | 7.71 / 7.01 / 6.16 | 12.8 / 11.7 / 10.3 | 5.32 % |
| Extended ETH | 15.6 / 32.4 | 6.78 / 6.16 / 5.42 | 11.3 / 10.3 / 9.0 | 5.13 % |

The report's 5.7-6.8 %/yr reproduces. Slippage and fees are irrelevant at this holding period (4x slippage costs 0.1-0.5 pp), entry timing and "no maker" do not apply (no turnover), and there is no 45-minute-transfer liquidation path: with all capital in spot ETH at an 80 % collateral weight and a 1:1 short, adjusted equity is 0.78 S at ETH +10 %, 0.70 S at +50 %, 0.60 S at +100 %, and 0.82-0.98 S on the way down, against a maintenance requirement of a few percent. The worst 45-minute ETH moves in the data are +10.5 % and -6.6 %.

Funding-regime stress: funding 2 pp lower gives 4.0 / 5.4 / 4.5 %/yr = $6.6 / 9.0 / 7.5 a month (Lighter ETH / Extended BTC / Extended ETH, factor 1.1); 4 pp lower gives 2.1 / 3.6 / 2.7 %/yr = $3.6 / 5.9 / 4.4. The sample is only six months of one market regime; no month averaged below 3.3 %, but I have no bear-market data (**U**).

### 2.2 Is spot really usable as perp collateral today? (docs read 27 Oct)

| Venue | Quote | Numbers | Open points |
|---|---|---|---|
| Lighter | "Multi-Asset Margin lets users trade perpetual futures and spot markets using their existing holdings without first converting to USDC." Example: "A user deposits ETH as margin and opens a short ETH perpetual position... The spot ETH and the short perp offset each other, creating a delta-neutral position that earns funding." "Multi-Asset Margin is available exclusively to accounts with Unified Trading Accounts enabled." UTA: "Available to be enabled only on web for now." | ETH LTV 80 %, liquidation threshold 90 %, liquidation fee 2 %, user cap 2,000 ETH, global cap 10,000 ETH. Lighter spot lists ETH among the majors and no BTC (recorded spot books, `slippage_spot.csv`) | Borrow or interest on negative USDC: **not stated** on either page. Whether the API can run it is not stated. Params come from the `assetDetails` API and can change |
| Extended | "Each asset contributes to account equity and available balance at a defined contribution factor." wBTC 90 %, ETH 90 %, USDC 100 %. "Contribution factors may be reviewed and adjusted over time." Spot buys reserve full cash: "users are prevented from engaging in leveraged spot trading" | Money market: USDC borrow floor 3.6 %/yr (A), target 7.5 %, 900 % at 100 % utilisation, charged about every 15 min on any negative USDC balance backed by ETH/wBTC. Liquidation: perps first, then spot through the book, 1 % liquidation fee, ADL if spot cannot be sold within 5 % of bankruptcy | The docs list **wBTC, not BTC**, as collateral; the recorded market is `BTCSPOT-USD`. Whether it is wBTC (and the wrap/unwrap or depeg cost) is **U**. If BTC does not count, BTC needs separate margin (capital factor 1.33, 5.9 %/yr) |

Costs that the report's 5.7-6.8 % does not carry: the 20 % haircut (only matters for capital factor, which I show above), the 2 % collateral liquidation fee (only in a liquidation), a 3.6 %/yr USDC borrow floor on Extended **only if** the USDC balance goes negative (it should not: you pay cash for spot and receive funding; but withdrawing unrealised profit or a large realised perp loss can do it), USDC-to-spot conversion (one taker trade, 2.6 bps on Lighter ETH spot, 5-10 bps on Extended spot), withdrawal fees, and tax on every funding payment.

### 2.3 Verdict B: CONFIRMED (small)

The yield re-derives, is stable across halves and months, and survives 4x slippage and a 2 pp funding drop. It is a delta-neutral 5-6 %/yr, roughly what the report called a money-market yield plus venue risk. Expected **$9 a month** (5.4 %/yr: about 6.3 % funding minus a 1 pp regime allowance), range **$3 to $13**.

Single biggest risk: venue and parameter risk on a young perp DEX (UTA is web-only, collateral weights and caps are adjustable, Lighter paused or lagged on 17 and 20 Oct per the report's failure-mode table) for a spread of only about 2 pp over a plain stable yield (which I did not fetch); the second is funding turning negative in a bear market, which this six-month sample cannot show.

## 3. What I could not check

- Real dYdX/Lighter/Extended execution: all costs come from one or two order-book snapshots; no live order was placed.
- The dYdX oracle composition, Lighter and Extended liquidation prices, and withdrawal/bridge times other than those already in the brief.
- Lighter UTA borrow terms and whether the UTA works through the API; Extended `BTCSPOT-USD` = wBTC or BTC.
- Tax, jurisdiction and venue eligibility: not assessed here (the report's section 6 holds the quoted terms).
- The risk-free alternative yield (not fetched).

## 4. Summary (10 lines)

1. A is FRAGILE: my own simulator reproduces +4.5 to +5.8 %/mo OOS taker (report +3.7 to +6.0), conventions, units, signs and look-ahead check out.
2. The profit is one event: 18 Sep - 21 Oct alt rally (SEI +100 %, ENA +97 %, ONDO +74 %) paid dYdX shorts 150-320 %APR; without it OOS is +1.8 to +2.6 %/mo, and ENA/SEI spreads are about 0 today.
3. XMR is the real, persistent premium (all 90-day windows positive, about $31-68 a month at $1,500 a leg); it needs one dYdX book that currently swings 6-127 bps wide.
4. Stress: slippage x2 still positive (+1.4 to +4.1 %/mo), x4 dead (-1.2 to +0.8); entry delay irrelevant; maker mode unproven (61-76 % of hours have no trade on dYdX).
5. 3x leverage with a 45-minute transfer liquidates the SEI and ONDO shorts (the same rallies that paid the funding); 2x or less showed 0 liquidations.
6. Expected for A: about +$25 a month on $2k (+1.2 %), range -$40 to +$70. Biggest risk: the premium is a thin-book artefact of dYdX's formula and one or two quotes that a quote, a vote or your own order can switch off.
7. B is CONFIRMED (small): funding positive in all 6 months and all 30-day windows; Lighter ETH 6.35 %, Extended BTC 7.91 %, ETH 6.93 % re-derive exactly.
8. Spot as collateral is documented: Lighter UTA (web-only) ETH LTV 80 %; Extended ETH and wBTC 90 %; borrow terms on Lighter and BTC-vs-wBTC on Extended are unverified.
9. Expected for B: about +$9 a month (5.4 %/yr), range $3 to $13. Biggest risk: venue and parameter risk on a young DEX for about 2 pp over a plain stable yield, then a negative-funding bear regime the sample does not contain.
10. Ranking: B is the dull, believable one; A is worth a small XMR-only position at 1.5-2x with a monitored top-up routine, not a $2k all-in "family" strategy.
