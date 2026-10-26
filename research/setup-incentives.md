# Incentive-driven setups at US$2,000: points, maker rebates, liquidity rewards

Research only, 27 Oct 2026. No account, key or order: public docs, public APIs, one public Google Sheet. Nothing committed.
Scripts: `tools/research_incentives_{data,airdrops,lpp,polymarket,ev}.py` (section 7). Raw outputs: `research/results/incentives-*.json`.

Evidence tags: **C** primary page or my own API read today; **M** secondary source; **E** my estimate or model; **U** unknown.
Eligibility is Jenson's call. I quote clauses and say whether the word "Singapore" appears in them; I do not rule on him. The brief says he holds written OKs from Lighter and TxFlow support; I have seen none and none exist for the other venues.

---

## 0. Verdict

**No setup here is a dependable yield at $2k. The only positive base cases are small (single-digit to low-double-digit $ a week) and rest on a token value nobody has published. The big numbers are tails.**

| Setup (weekly, $2,000, risked) | Low | Base | High | What drives the sign |
|---|---|---|---|---|
| A. TxFlow points, hedged pair held at 10x ($1k per venue), TxFlow leg only | -33 | **-6** | +307 | $ per point vs about $0.53 break-even; no token exists |
| A+B. same pair, plus Lighter-RH points | -33 | **+10** | +571 | RH has no published pool or token terms; base assumes 2% of LIT supply |
| C. Lighter LPP quoting (LIT/USDC spot or SOL perp) | -14 | **+2** | +45 | about 100 wallets share $70k a week; median wallet 11-17 LIT; market-making bleed |
| D. Polymarket maker rebate + liquidity rewards | -5 | **+17** | +70 | rebate 0.23% of fills vs adverse selection; one day of data; clause names Singapore (close-only) |
| E. Hyperliquid / dYdX / Extended maker rebates | 0 | 0 | 0 | thresholds are 0.5% of platform maker volume or $100M a month: out of reach |

Low and high stack every bad or good assumption at once; they are stress cases, not bounds. Base is the middle of each assumption (section 3).

1. **Historical airdrops paid far more per dollar of volume than they do now.** Value per $1M of platform volume at TGE: dYdX 2021 $71k, Hyperliquid about $5k, Aster $5-12k, edgeX $2.2k, Paradex $597, **Lighter S1+S2 $521**. Farming a $1M of volume costs roughly $265-600 (TxFlow pair paper, Lighter+Hyperliquid taker hedge). So the latest programs (Lighter, Paradex) paid about what farming cost at TGE and less at +30 days. This is an average over all participants, with wash volume in the denominator, before any retention haircut.
2. **Survivorship is large.** Of the 9 airdrop tokens I could price, 6 were above their day-0 close 30 days later, but 6 are below it today and 6 are down more than 50% (Aevo, dYdX, Drift, Vertex, Paradex, edgeX). Drift's TVL is now $0.64M and Vertex shut down. The table only contains programs that paid.
3. **The cheapest points today are not the best ones.** Paradex XP costs about $0.006-0.012 per XP (its pool is 16,400 XP per $1M of volume, because volume fell about 99% while the 4M XP weekly pool did not), but the conversion of Season 3 XP is unpublished. TxFlow costs about $0.23-0.39 per point; its token terms say only "may be one of the factors".
4. **Correction to `docs/lighter-brief.md` section 5 and 5a:** it prints Season 1 value as "about $0.8 per $1M of volume". The same inputs (8.65M points x $50 over $550B) give **$786 per $1M**, i.e. $0.8 per $1,000. "450-1,000x below cost" should read "about 1.3-1.5x the taker-hedge cost of $510-600". The Singapore/eligibility reasoning in that brief is unaffected. I did not edit the brief.
5. **Most likely best use of the $2k is not to run any of these as a yield.** D has the best base case but sits on a venue with no OK and a clause that names Singapore. On the venues where he reportedly holds written OKs (Lighter, TxFlow; I have not seen their scope), the hold-only pair (A+B) is a call option on a token, with a base case of about +$10 a week and a bad case of -$33; LPP (C) is about break-even. Section 3 gives the break-evens.

Confidence: low. About 35% that A+B beats its costs, about 55% that D's base sign is positive, about 60% that C is within $15 of zero either way.

---

## 1. Historical airdrop value (task 1)

Prices: DefiLlama coins chart (daily close). d0 = first daily close at or after TGE (HYPE's first spot candle on Hyperliquid opened at $2.00 and closed at $6.25, DefiLlama has $6.51; so d0 values depend heavily on when you sold). "+30d" = close 30 days later. Value = tokens airdropped x price. Script: `tools/research_incentives_airdrops.py`.

| Program (TGE) | Tokens airdropped | Price d0 / +30d / now | $ per point d0 / +30d | $ per $1M volume d0 / +30d | Volume basis | Airdrop $ per $ of OI | Mean $ per wallet d0 |
|---|---|---|---|---|---|---|---|
| Hyperliquid HYPE (29 Nov 2024) | 310M (31%) M | 6.51 / 29.01 / 76.25 | **45.7 / 203** (7.0 HYPE per point, derived) | **5,045 / 22,483** (4.0-6.7k on the range) | about $0.4T (0.3-0.5T) **E**: Block monthly figures $26B (May 24) to $75B (Nov 24) | 1.27 (OI $1.59B, 24 Dec 24) | $21.5k (94k wallets M) |
| dYdX DYDX (8 Sep 2021, epoch 0) | 55.3M C (50.31M retro + 3.84M trading + 1.15M LP) | 12.61 / 21.96 / 0.107 | no points (retro by past usage, unlocked by volume milestone) | **71,135 / 123,917** (gross volume: 50.5k) | $9.8B net of 80 wash addresses; $13.8B gross C | 2.72 (OI $256M) | $23.0k (30,292 claimers) |
| **Lighter LIT (30 Dec 2025)** | 250M (25%) C/M | 2.73 / 1.61 / 3.17 | **54.6 / 32.2** (1 point = 20 LIT, 12.5M points) | **521 / 307** | $1.31T cumulative to 29 Dec, Lighter's own `exchangeMetrics` C (wash included) | 0.98 (OI $699M) | not found |
| Aster ASTER (17 Sep 2025) | 704M unlocked at TGE M (8.8%; stage 1 alone may be 320M) | 0.631 / 1.16 / 0.701 | not published | 11,782 / 21,661 (5,355 with 320M) | $37.7B, stage 1, 20 weeks, 527,224 wallets M (sponsored press release) | 0.72 (OI $620M a week after TGE; DefiLlama does not report before) | $842 |
| Paradex DIME (5 Mar 2026) | 250M (25%) M | 0.0722 / 0.0267 / 0.0353 | **0.054 / 0.020** per XP (0.74 DIME per XP; about 336M XP C) | 597 / 220 | $30.25B all-time (Apr 2026 roundup) **E** | 0.09 (OI $207M) | $257 (70.3k users, peak) |
| edgeX EDGE (31 Mar 2026) | 300M (25% genesis + 5% pre-TGE) C | 0.657 / 1.146 / 0.318 | n/a | 2,165 / 3,779 | $91B cumulative, Mar 2026 roundup **E** | n/a | n/a |
| Drift DRIFT (16 May 2024) | 120M + 20M bonus M | 0.277 / 0.448 / 0.013 | n/a | n/a | not found | n/a | $221 (150k wallets) |
| Vertex VRTX (22 Nov 2023) | 10% of supply M | 0.231 / 0.360 / 0.0001 | n/a | n/a | not found | n/a | n/a. Token sunset Jul 2025 at 1 VRTX = 0.018 INK |
| Aevo AEVO (14 Mar 2024) | allocation not verified | 3.23 / 1.92 / 0.021 | n/a | n/a | n/a | n/a | n/a |

Sources: HL points rules [docs](https://hyperliquid.gitbook.io/hyperliquid-docs/points.md) (1M points a week for 26 weeks to 1 May 2024, then 0.7M a week from 29 May 2024 to Nov 2024; about 44.2M points, my sum); dYdX [epoch 0 post](https://web.archive.org/web/2022/https://dydx.foundation/blog/epoch-0); Lighter [exchangeMetrics](https://docs.lighter.xyz/api/info/exchangemetrics.md), [CoinDesk](https://www.coindesk.com/markets/2025/12/30/lighter-dex-launches-lit-token-with-25-airdrop); Aster [The Block (sponsored)](https://www.theblock.co/post/369813/asters-next-era-begins-airdrop-points-stage-2-live-tge-countdown-begins); Paradex [XP page](https://docs.paradex.trade/docs/xp-referrals/xp.md) and [Decrypt](https://decrypt.co/356482/paradex-confirms-dime-tge-timeline-and-expands-airdrop-allocation-following-xp-season-2-conclusion); edgeX [EDGE page](https://edgex-1.gitbook.io/edgex-documentation/community/edge.md); Drift [The Block](https://www.theblock.co/post/294825/solana-dex-drift-token-launch-airdrop-bonus); Vertex [The Block](https://www.theblock.co/post/361570/vertex-to-sunset-vrtx-token-move-perp-dex-onto-kraken-backed-ink-layer-2).

**What the table says**

| Finding | Number |
|---|---|
| Value per $1M of volume at TGE, early programs (HL, Aster, dYdX) | $5k-71k |
| Value per $1M, newest programs (Lighter, Paradex) | $521-597 at TGE, $220-307 at +30d |
| Cost to farm $1M of volume | $265-440 (TxFlow pair paper), $510-600 (Lighter + Hyperliquid taker hedge, `docs/lighter-brief.md`) |
| Volume needed per point, and the cost at $265-600 per $1M | HL $9.1k of volume per point = $2.4-5.4 vs value $45.7 (8-19x). Lighter $105k per point = $28-63 vs $54.6 at d0 (0.9-2.0x) and $32 at +30d (0.5-1.2x). Paradex $90 per XP = $0.024-0.054 vs $0.054 (1.0-2.2x) and $0.020 at +30d (0.4-0.8x) |
| Airdrop value per $ OI per program week (cents, OI at TGE so a lower bound) | HL 2.3, Lighter 2.0, Aster 3.6, Paradex 0.08, dYdX 63 |
| Mean airdrop per wallet | HL and dYdX about $21-23k; Aster $842; Paradex $257; Drift $221 |
| Day-0 vs +30d | 6 of 9 up at +30d (HYPE x4.5, Aster x1.8, dYdX x1.7); Lighter -41%, Paradex -63%, Aevo -41% |
| Today vs day 0 | 6 of 9 below day 0 and more than 50% down: dYdX -99%, Aevo -99%, Vertex -100%, Drift -95%, edgeX -52%, Paradex -51% |

**Survivorship and bias, plainly**

- Every row is a program that did pay. Programs that never converted, shut down first, or paid NFTs (edgeX's first season gave NFTs, not tokens, per a [Yahoo Finance](https://finance.yahoo.com/news/hyperliquid-competitor-attracts-100m-deposits-210435821.html) report, M) are invisible here. A list of 26 perp-DEX points programs from Oct 2024 ([Derive](https://insights.derive.xyz/perpetual-dex-airdrop-and-points-program-list/)) shows how many existed per cycle; I could not verify outcomes for most.
- Platform volume includes wash volume, so these $ per $1M figures understate what genuine volume earned; but they are means over whales and bots and carry no retention haircut, so they overstate what a retail account got.
- Volume bases for HL, Paradex and edgeX are low-confidence (monthly figures and roundups, not cumulative series). Lighter's and dYdX's are primary.
- All tokens above were fully unlocked at TGE, so selling on day 0 was possible. The d0 close is the only daily price I use; intraday ranges were wide (HYPE traded $2.00-$6.61 on day 0), so a real seller got somewhere inside them.
- Aster's 704M tokens may include stage-2 allocation; the range 5.4k-11.8k per $1M covers it.

---

## 2. Live programs today (task 2)

Inputs are public snapshots taken 27 Oct 2026 (`tools/research_incentives_data.py`). "Cost per point" uses the cost per $1M of volume shown, divided by points per $1M of volume (volume basis; if points are mostly OI-driven the number is a rough guide).

### 2a. Points programs

| Program | Pool | Platform size | Points per $1M volume | Cost per $1M volume | Cost per point | Token |
|---|---|---|---|---|---|---|
| **TxFlow Season 1** (started 12 Oct; epochs Mon-Mon UTC, credited Tuesday; ends "no later than Q1 2027") | **1,250,000 trader points a week** (+ referral cap 152,000 a week + growth reserve 488,000 a month) | $1.09B volume a week, OI $86M (DefiLlama shows $45M), fees $341k a week = 3.1 bps | 1,142 | $265 modelled, $440 realised (pair) | **$0.23-0.39**; paper 24.5 h: **$0.36 (5x), $0.42 (10x), $1.94 (20x)** | none; terms 6.1 "may be one of the factors" |
| **Lighter on Robinhood Chain points** (live and weekly drops since 10 Aug) | not published ("fine-tuned depending on the week's activity") | $4.6B volume a week (was $0.09B before points), OI $218M, 13,069 active accounts a day | unknown | fee 0 on Standard; slippage about $10-50 | unknown | none stated; LIT supply has 25% "reserved for future points, seasons, partnerships and growth" |
| Paradex XP Season 3 (from 1 Feb 2026, no end date) | 4,000,000 XP a week | $0.24B a week (perps $18M a day + options/spot $17M a day), OI $10M | 16,400 | retail fee 0; 1-2 bps spread assumed | **$0.006-0.012 per XP** | DIME already trades; S3 conversion unpublished; S2 was 0.85 DIME per XP |
| Pacifica points | 10,000,000 a week | $5.5B a week, OI $120M | 1,804 | maker 1.5 bps, taker 4.0 bps (fees only) | $0.08-0.22 | none yet |
| Extended points | **ended**: "Weekly points distributions have ended. As of 06.10.2026, 69,235,805 points out of 70 million total points have been distributed" | | | | | "No particular allocation methodology, conversion ratio ... has been confirmed" |
| Aster Trade & Earn (USDF/asBNB as margin) | yield program, not points: weekly USDF reward, needs "minimum weekly volume of 50,000 USD", 2 trading days a week | | | | rate not published | n/a |

`Lighter mainnet` has no points season (docs list none; re-checked today). Not evaluated (time and search budget): GRVT (pre-TGE, "telegraphed early Q4 2026", secondary), edgeX post-TGE programs, Variational, RabbitX, PERPTools, Kalshi LIP.

### 2b. Liquidity-reward programs

| Program | Pool | Who is in it | What a $2k account would be | Cost |
|---|---|---|---|---|
| **Lighter LPP** (mainnet, weekly LIT, Monday) | 22,000 LIT a week (about $70k at $3.17), 33 assets, 540 weight points = 40.7 LIT each. BTC/ETH not rewarded. Needs an active Premium/Advanced account | 105 wallets paid last week (23,112 LIT). Top 1 / 5 / 10 = 48% / 75% / 88%. Median 11.3 LIT ($36), 52 wallets under 10 LIT, smallest 1.06. Last four weeks: median 14.6, p25 2.8. One weight-20 asset (SOL, HYPE, ZEC): 37-43 wallets share about 915-990 LIT, median 3.5-7.2 LIT; LIT/USDC: 13-15 wallets, median 5-15 LIT | p25-median wallet: **3-15 LIT a week = $9-46** | Premium maker fee 0.4 bps; market-making bleed -$67 to -$146 per $1M filled (`docs/report.md`); volume quota of 1,000 tx plus 1 per $2 traded |
| **Polymarket liquidity rewards** (prediction markets, daily, min payout $1) | per-market daily pool: the top 500 markets by reward rate total $125k a day ($66k of it in three esports pools at $22k each); median $58 a day per market | public: any maker with resting orders inside the max spread; Q-score formula quoted in appendix | on 16 of 60 sampled high-volume markets a pool existed; for $1,000 bid on each token 1c off mid: **p25 $0.81, p50 $2.52, p75 $5.78 a day per market** (14 pools; the top four were $22, $34, $92 and $402 a day. All sampled pools carry a start date of 25-26 Oct, so these may be fresh boosts that competitors have not priced yet; the two $22k esports pools show a 99% share and I do not trust them) | adverse selection (below) |
| **Polymarket maker rebates** | funded by taker fees; **20-25% of taker fee** (`feeSchedule.rebateRate` per market 0.15-0.25; docs table crypto 20%, sports 15%, politics 25%) | any maker whose resting order is filled; fee-curve weighted, "$1 pUSD" minimum | **0.23% of filled notional** share-weighted over 60 markets (0.09 c a share on average) | measured maker mark-out: 5 min about 0.0c, 30 min -0.13c a share overall; sports (rate 0.05, rebate 15%) -0.29c at 30 min (about -0.6%), long-dated outrights (rate 0.03, 25%) +0.11c; tails to -8c |
| Polymarket Perps liquidity rewards | $75,000 a day | needs "at least 1% of trailing seven-day maker volume" | not reachable | n/a |
| Hyperliquid / dYdX / Extended maker rebates | -0.001% needs >0.5% of 14-day weighted maker volume (about $12.9M of maker volume a day); dYdX -0.7 bps needs $100M a month; Extended -0.002% needs >=0.5% share and pays only if the daily accrual is >= $10 | | not reachable | |
| Everyone else | Lighter Standard 0/0; Paradex retail 0/0 (Pro maker +0.3 bps); Aster maker 0; TxFlow VIP0 maker +1.5 bps (0 at $500M per 14 days); Pacifica maker +1.5 bps | | no negative maker fee | |

Polymarket is the **only** retail-reachable negative-maker-fee product I found. Its 5-minute maker mark-out is about zero, so the rebate is roughly net edge on slow markets and negative on in-play sports; one day of data, 60 markets (`tools/research_incentives_polymarket.py`).

---

## 3. EV model at $2,000 (task 3)

`tools/research_incentives_ev.py`. EV per week = gross reward x P(token or payout) x retention x sale-price factor - cost. Costs are real-world measured where I have them (paper matrix, MM paper, public fees), rewards are scenarios.

### Assumptions (low / base / high)

| Input | Low | Base | High | Reason |
|---|---|---|---|---|
| **A. TxFlow** FDV / platform OI at TGE | 0.3x | 1.0x | 4.0x | Paradex 0.3x, Lighter 3.9x, HYPE 4.1x, Aster 8.1x, dYdX 49x. TxFlow OI is $86M |
| Share of supply paid to season-1 points | 5% | 10% | 20% | first full programs paid 25-31% |
| Season length (weeks) | 24 | 20 | 16 | "no later than Q1 2027" |
| $ per TxFlow point | **0.036** | **0.285** | **2.85** | = alloc x FDV / (weeks x 1.51M points). Base = **$395 per $1M of platform volume**, in line with Lighter and Paradex ($521-597) |
| Points a week, pair at 10x, $1k per venue (notional $3,688 a leg) | 22 | 50 | 80 | blend of volume, OI and fee shares / OI-only 53 / first-day paper matrix x4 |
| P(season-1 points convert) | 0.3 | 0.6 | 0.85 | terms say only "may be one of the factors" |
| Retention after farming review | 0.4 | 0.75 | 1.0 | terms 3.4: reduced or withheld "including retroactively"; a two-venue hedge pair is the textbook "opportunistic" shape |
| Sale price vs d0 close | 0.4 | 1.0 | 1.6 | d30/d0 over the 9 programs: median 1.62, lower quartile 0.59 |
| Cost a week | 33 | 12 | 4 | paper 10x pair $1.19 a day in the first 24.5 h at $250 a venue (x4 = $33 a week, churning); base = hold + weekly rebalance + $5-9 activity floor; high = pure hold |
| **B. Lighter-RH** share of LIT supply spent on RH points | 0.5% | 2% | 5% | 250M LIT (25%) is reserved; base value per $1M of RH volume = $353 vs Lighter S1+S2 $521 |
| Weeks it is spread over | 52 | 39 | 26 | no end date |
| Our share (RH leg $3,688 / OI $218M) | 1.7e-5 | 1.7e-5 | 1.7e-5 | OI-proportional |
| Hedge boost (2.5x on weekly points only) | 1.0 | 1.5 | 2.0 | partial |
| P(convert) / retention | 0.2 / 0.4 | 0.5 / 0.75 | 0.8 / 1.0 | RH terms never mention a token |
| **C. LPP** weekly LIT | 1.6 LIT | 2.8 (p25) | 14.6 (median) | last four paid weeks |
| Fill volume a week at $2k | $100k | $35k | $10k | quoting at the touch fills more |
| Cost per $1M filled | $186 | $186 | $107 | MM bleed $146 / $146 / $67 + 0.4 bps fee |
| **D. Polymarket** fills a week | $2k | $6k | $15k | |
| Maker mark-out, % of notional | -0.6% | -0.1% | +0.1% | sampled mark-outs, sports vs outright |
| Reward $ a day, one market, $2k two-sided, after 50% haircut for competition | p25 $0.81 | p50 $2.52 | p75 $5.78 | one-snapshot Q shares are optimistic |

### Output

| Setup | Points or LIT a week | $ per unit | Gross $ a week | Risked $ a week | Cost $ a week | **EV $ a week** |
|---|---|---|---|---|---|---|
| A low | 22 | 0.036 | 0.8 | 0.04 | 33 | **-33.0** |
| A base | 50 | 0.285 | 14.3 | 6.4 | 12 | **-5.6** |
| A high | 80 | 2.85 | 228 | 311 | 4 | **+306.6** |
| B (RH leg) low / base / high | | | 2.1 / 41 / 330 | 0.2 / 15.5 / 264 | 0 incremental | +0.2 / +15.5 / +264 |
| A+B low / base / high | | | | | | **-32.8 / +9.9 / +570.8** |
| C low / base / high | 1.6 / 2.8 / 14.6 LIT | $3.17 | 5 / 9 / 46 | | 18.6 / 6.5 / 1.1 | **-13.6 / +2.4 / +45.1** |
| D low / base / high | | | rebate 4.7 / 14.0 / 35.0; rewards 2.8 / 8.8 / 20.2 | | adverse -12 / -6 / +15 | **-4.5 / +16.8 / +70.2** |

As % of $2,000 a year, base: A -15%, A+B +26%, C +6%, D +44%. The pair's high case is carried by two assumptions (a 20% season-1 allocation at 4x OI, plus a 5% RH allocation) at once.

### What has to be true for each to be profitable

| Setup | Break-even |
|---|---|
| A (TxFlow leg) | **$0.53 a point** at base probabilities and cost = FDV about $160M at a 10% allocation and 20 weeks (FDV/OI 1.9x; Lighter and HYPE were about 4x, Paradex 0.3x). Or cost under $6 a week |
| A+B | the RH leg must add at least $5.6 a week at base probabilities = **RH allocation of 0.7% of LIT supply or more**, and Lighter must actually pay it to RH points |
| C | 2-6 LIT a week: $6.5 of bleed at $35k of fills a week needs 2.1 LIT, $18.6 at $100k of fills needs 5.9 LIT. The p25 wallet (2.8 LIT) only just covers it at base fills; the smallest paid wallet (1.1 LIT) does not |
| D | maker mark-out better than about -0.2% of notional on what fills (rebate only) or -0.4% (with a live reward pool); the sports 30-minute sample was -0.6% |
| All points setups | the program must (1) end in a token for these points, (2) not cut them retroactively, (3) not be diluted by the next wave of farmers, (4) leave the pair unliquidated, (5) have the token not drop before it is sold |

Fixed overhead: the brief put VPS plus attention at about $10 a week. Only D clears that bar at base, and D rests on a day of data.

Leverage: 5x / 10x / 20x give 12 / 22 / 33 points a week (blend) or 30 / 53 / 80 (OI-only) per $1k a venue; 20x cost $10.2 a day vs $1.19 at 10x in the paper run (trims) and sat 5.9% from liquidation. 5-10x.

---

## 4. Venue clauses, verbatim (task 4)

Quoted in appendix A with the URL. "Singapore named" means the word appears in the quoted restricted list or definition; it is not a finding about anyone.

| Venue | Singapore named in the restricted clause | KYC / access requirement | Page |
|---|---|---|---|
| TxFlow | **Yes**, section 1.3 (also "have the citizenship of"); preamble "WE DO NOT MAKE EXCEPTIONS"; VPN banned | no KYC stated for trading. Mainnet needs an access code ("Request one in our Discord") and is "open only to whitelisted accounts"; bots need "written and express permission" (3.1(l)) | [terms](https://txflow.com/terms), [start trading](https://docs.txflow.com/getting-started/start-trading.md), [exchange API](https://docs.txflow.com/api/exchange.md) |
| Lighter on Robinhood Chain | **Yes**, "Singapore (SG)" in the restricted list "for both the Points Program and perpetual futures trading" | none stated | [points terms](https://docs.lighter.xyz/programs/lighter-on-robinhood-chain-points.md) |
| Lighter mainnet (LPP) | No (US, Canada, UK, China, North Korea, Russia, Ukraine, Cuba, Iran, Venezuela, Sudan, Belarus, Myanmar, Syria). LPP payout geography not stated | none stated; "We may log your IP address ... to enforce access restrictions" | [ToS](https://lighter.xyz/terms), [LPP](https://docs.lighter.xyz/programs/liquidity-partner-program.md) |
| Paradex | Only as a sanctions authority ("the United Kingdom or Singapore"); the [restricted list](https://www.paradex.trade/restricted-persons) names US, Canada, Cuba, Iran, North Korea, Syria, Crimea/Donetsk/Luhansk/Sevastopol and US territories | none stated; XP page says linking socials "helps us better distinguish legitimate users from Sybils" | [ToS, 15 Feb 2026](https://www.paradex.trade/terms-of-service) |
| Polymarket | **Yes**, "Singapore SG" under "Regulatory-Restricted Jurisdictions (Close-Only on Frontend and API)" | none for trading; "KYC/KYB form" only for co-location | [geographic restrictions](https://docs.polymarket.com/api-reference/geoblock.md) |
| Extended | No (Afghanistan, Canada, China (Hong Kong), Cuba, Iran, Iraq, Yemen, North Korea, Russia, Syria, Seychelles, Ukraine regions, UK, US) | KYT risk assessment; third-party on-ramp collects KYC | [restricted countries](https://docs.extended.exchange/extended-resources/legal/restricted-countries.md), [ToS](https://docs.extended.exchange/extended-resources/legal/terms-of-use.md) |
| edgeX | No (Blocked Persons: US, Canada; Restricted Territories: Iran, Cuba, North Korea, Syria, Myanmar, Crimea, Donetsk, Luhansk) | none stated | [terms](https://edgex-1.gitbook.io/edgex-documentation/about/terms-of-use.md) |
| dYdX | No (US, Canada; sanctioned list) | none stated; client geo-blocking via `/v4/geo` | [compliance](https://docs.dydx.xyz/interaction/integration/integration-compliance) |
| Aster | No (US, Canada, UK, China, North Korea, Russia, Ukraine, Cuba, Iran, Venezuela, Syria); bots need "express permission" (6.2(e)) | none stated | [T&C, 25 Feb 2026](https://docs.asterdex.com/resources/terms-and-conditions.md) |
| Hyperliquid | **not retrieved**: the terms page is a script-rendered app page; docs' only list (Delegation Program) is not the trading terms | unknown | [app terms](https://app.hyperliquid.xyz/terms) |
| Pacifica | **not retrieved**: no terms link on the site or docs | unknown | [docs](https://docs.pacifica.fi) |
| Kalshi | **not retrieved** (HTTP 429) | unknown | [docs](https://docs.kalshi.com) |

---

## 5. Risks and assumptions

| Risk | Evidence | Effect |
|---|---|---|
| **Point devaluation by dilution** | Lighter-RH weekly volume went from $0.09B to $1.96B the week points started and to $4.6B now; Paradex's XP per $1M of volume is 16,400 because volume collapsed, TxFlow's pool is fixed at 1.25M a week | more farmers = fewer points each; the pool does not grow |
| **Retroactive cuts** | TxFlow 3.4 "including retroactively"; Lighter RH "Reverse previously awarded points ... after the conclusion of the Program"; Hyperliquid "reserves the right to modify previous point distributions"; Extended "withheld, reduced, cancelled or adjusted"; Lighter said in Dec 2025 it was removing sybil, self-trading and wash-trading points (M, Cointelegraph via the brief) | retention 0.4-1.0 in the model |
| **A hedge pair looks like farming** | TxFlow 3.2 "Having another trading purpose alongside farming does not change the assessment"; Lighter RH "Activity primarily intended to farm points"; but Lighter RH also rewards a "Hedge boost" | real, unquantifiable; the pair's volume must be small and held, not cycled |
| **Token unlocks** | Lighter: 500M LIT (team 260M, investor 240M) cliff ends **27 Dec 2026**, then about 3.2M LIT a week (about $10M a week at $3.17); buyback-burn about 0.6M LIT a week; Tokenomist: net supply about +136M LIT a year | LIT-paid rewards (LPP) and any RH conversion lose value after the cliff |
| **Regime** | Lighter volume down 87% from its Oct-Nov 2025 peak; Paradex perps $18M a day vs $2.1B; Drift TVL $0.64M; Vertex shut down | new programs have a smaller base to pay per dollar |
| **Platform risk** | Lighter: Stage 0 rollup, 4 h proof gap on 20 Oct, 2 h pause 17 Oct, Feb 2026 ARC squeeze (`docs/lighter-brief.md`); TxFlow: OpenZeppelin audited only the bridge, and its audits page is headed '"Resolved" in the report ≠ patched on Mainnet': the mainnet bridge "is not upgradeable" ([audits](https://docs.txflow.com/resources/audits.md)); mainnet writes are whitelisted | size as money you can lose |
| **Liquidation and ADL** | pair at 10x sits about 14% from liquidation on both venues (13.5-15.3% in the paper run); LIT at 5x liquidated once in the 183-day backtest | cap leverage, move collateral on alert |
| **Bot clauses** | TxFlow 3.1(l) and Aster 6.2(e) need written permission for automated use; check that the OKs cover bots, not only residence | |
| **Polymarket tails** | single-market mark-outs to -8c a share; binary resolution; Singapore close-only clause | D's base is small against a tail of a few hundred dollars |
| **No tax or legal advice**; MAS investor-alert listings (Bybit, Hyperliquid, Bitget) in the brief | | |

Assumptions that move the answer most: $ per point (80x range), P(convert), retention, the RH allocation, TxFlow's real weights between volume, OI and fees (unpublished), and Polymarket's competition for rewards.

---

## 6. What I could not verify

- TxFlow and RH point weights, and how TxFlow's "minimum amount of genuine trading" is set (unpublished).
- RH's points total and conversion; the top-10 leaderboard (`api.rh.lighter.xyz/api/v1/leaderboard?type=all`) shows 52,876 points for the leader and gives no total. The `weekly` list was empty today.
- Cumulative volumes for HL (E), Paradex, edgeX (roundup figures), Aevo, Vertex, Drift (none). Aevo's airdrop size.
- Hyperliquid, Pacifica and Kalshi terms (not retrievable here).
- Polymarket reward shares and mark-outs are from one day and one snapshot of the books; the YES book mirrors the NO book so competing Q is a one-book estimate; orders under the minimum size cannot be told apart from level totals. The two $22k-a-day esports pools return a 99% share, which I do not believe; I excluded them.
- The paper pair has 24.5 h of data; the 72 h matrix finishes about 00:55 SGT on 29 Oct. Costs per week above are from that day-one run.
- LPP minimum quoting sizes and spreads are in the sheet's weekly tab but not published in the rows I read.

---

## 7. Reproduce

All use `C:\Users\JensonRadjawali\AppData\Local\Programs\Python\Python312\python.exe`, stdlib only, public reads only.

| Script | Does | Output |
|---|---|---|
| `tools/research_incentives_data.py` | DefiLlama prices/OI/fees, CoinGecko Lighter volume, TxFlow/Pacifica/Paradex/Hyperliquid/Lighter snapshots, Lighter `exchangeMetrics` | `research/results/incentives-data.json` |
| `tools/research_incentives_airdrops.py` | section 1 table (FACTS dict carries every source and confidence tag) | `incentives-airdrops.json` |
| `tools/research_incentives_lpp.py` | LPP weekly pools and payout concentration from Lighter's public sheet (aggregates only, no addresses) | `incentives-lpp.json` |
| `tools/research_incentives_polymarket.py --n 60` | rebate, mark-out and reward-share sample | `incentives-polymarket.json` |
| `tools/research_incentives_ev.py` | section 3 | `incentives-ev.json` |

---

## Appendix A. Verbatim clauses

**TxFlow** ([Terms of Use](https://txflow.com/terms))
> NO SERVICES ARE OFFERED TO PERSONS OR ENTITIES WHO RESIDE IN, ARE CITIZENS OF, ARE LOCATED IN, ARE INCORPORATED IN, OR HAVE A REGISTERED OFFICE IN ANY RESTRICTED TERRITORY (AS DEFINED BELOW, AND ANY SUCH PERSON OR ENTITY FROM A RESTRICTED TERRITORY, A "RESTRICTED PERSON"). WE DO NOT MAKE EXCEPTIONS; THEREFORE, IF YOU ARE A RESTRICTED PERSON, DO NOT ATTEMPT TO USE ANY OF THE SERVICES. USE OF A VIRTUAL PRIVATE NETWORK ("VPN") TO CIRCUMVENT THE RESTRICTIONS SET FORTH HEREIN IS PROHIBITED.

> 1.3 The Services may not be accessed or used by a Restricted Person ( "Restricted Person" ). Restricted Person includes individuals and/or legal entities (a) who reside in, are located in, have the citizenship of, are incorporated in, have a registered office in or are operated or controlled from (i) the United States, People's Republic of China, Singapore, Canada, United Kingdom or (ii) a country or territory subject to economic sanctions imposed by the United Nations, the European Union, the United States of America (e.g., OFAC Specially Designated Nationals list), or (b) are subject to economic sanctions imposed by the United Nations, the European Union, or the United States of America (collectively referred to as "Restricted Territory" ).

> 1.4 You must not use VPNs, proxies, or other tools to circumvent geographic or jurisdictional restrictions.
> 3.1 You are not allowed to: ... (l) To use any automated means, including but not limited to bots, scrapers, or spider to access or use TxFlow without our written and express permission;

> After you connect, you'll be asked for an **access code**. Request one in our Discord to get started. ([start trading](https://docs.txflow.com/getting-started/start-trading.md))
> On mainnet, `POST /exchange` is open only to whitelisted accounts. Apply for access at [txflow.com/apply](https://txflow.com/apply). ([exchange API](https://docs.txflow.com/api/exchange.md))

TxFlow points rules ([how points work](https://docs.txflow.com/points/how-points-work.md), [terms](https://docs.txflow.com/terms/points-program-terms.md)):
> **1,250,000** trader Points are distributed every week among eligible traders. Your share reflects the overall quality of your trading across multiple factors, with volume as one part of the picture.
> Points are based on the overall quality of your trading, including: Trading volume; Open interest (holding real positions); Trading activity over time; Fees paid; TVL contribution (capital you keep on the platform); Referrals ... You need a minimum amount of genuine trading in an epoch to qualify.
> Activity that earns no Points: Spot trading and Prediction Markets (Season 1); Orders that are placed but canceled before filling; Depositing, withdrawing or holding a position on its own.
> 3.1 ... Wash trading or self-matching: trading with yourself or with accounts you control to inflate trading metrics. Sybil farming ... Artificial volume: cycling trades with no genuine market intent to inflate volume. ... Getting around integrity checks or risk controls, or trying to reverse-engineer the scoring methodology.
> 3.2 ... Having another trading purpose alongside farming does not change the assessment.
> 3.4 ... the Points linked to it ... may be reduced, withheld or deducted, including retroactively.
> 6.1 Points may be one of the factors considered for any future token distribution.

**Lighter on Robinhood Chain** ([points terms, effective 10 Aug 2026](https://docs.lighter.xyz/programs/lighter-on-robinhood-chain-points.md))
> 6. Restricted Regions: For both the Points Program and perpetual futures trading on Lighter on Robinhood Chain, the following countries and regions are restricted: Belarus (BY); Canada (CA); China (CN); Cuba (CU); Iran (IR); Myanmar (MM); North Korea (KP); Russia (RU); Singapore (SG); South Sudan (SS); Sudan (SD); Switzerland (CH); Syria (SY); Ukraine (UA); United Arab Emirates (AE); United Kingdom (GB); United States (US); Venezuela (VE)
> Anti-farming: Wash trading. Self-trading or trading between commonly controlled accounts. Artificially inflating trading volume or liquidity. ... Operating or controlling multiple accounts to earn additional points. ... Activity primarily intended to farm points rather than participate in markets. Using bots, scripts, or automated systems to manipulate Program metrics. ...
> These reviews may occur at any time during the Program or after it has concluded. The fact that points have been awarded or remain visible in an account does not mean they have been permanently approved ... Lighter may ... Reverse previously awarded points.
> Hedge boost: ... A partial hedge also counts: if your position on Lighter RH is $100, but you're only hedged for $50 on Lighter Core, you will get a 1.75x boost. ... The hedge boost only applies to weekly points and can be updated weekly.

**Lighter mainnet** ([ToS, last updated 29 Dec 2025](https://lighter.xyz/terms); the page carries two copies, one also names Sudan, Belarus and Myanmar)
> OUR SERVICES WERE NOT DEVELOPED FOR, AND ARE NOT AVAILABLE TO PERSONS OR ENTITIES WHO RESIDE IN, ARE LOCATED IN, ARE INCORPORATED IN, OR HAVE A REGISTERED OFFICE OR PRINCIPAL PLACE OF BUSINESS IN THE UNITED STATES OF AMERICA, CANADA, THE UNITED KINGDOM, CHINA, NORTH KOREA, RUSSIA, UKRAINE, CUBA, IRAN, VENEZUELA, SUDAN, BELARUS, MYANMAR OR SYRIA.
> We may log your IP address through the Interface in order to enforce access restrictions. We do not collect any other personal data through the Interface ...
> you are not eligible to participate in the Airdrop if you are a Prohibited Person or if you breach any provision of these Terms
LPP ([docs](https://docs.lighter.xyz/programs/liquidity-partner-program.md)): "Participants must maintain an active Premium/Advanced account. Only resting orders present on the order book at the time of each snapshot are eligible." "Order book snapshots are taken at randomized intervals, approximately every minute." "Reward results are released weekly, on Monday, with payouts distributed in LIT."

**Paradex** ([ToS, last updated 15 Feb 2026](https://www.paradex.trade/terms-of-service))
> PARADEX DOES NOT PROVIDE THE SERVICES TO, AND NO PART OF THE SERVICES MAY BE ACCESSED OR USED BY, ANY PERSON OR ENTITY THAT IS: A "US PERSON" ... A "CANADIAN PERSON" ... THE SUBJECT OF ECONOMIC SANCTIONS OR OTHER TRADE OR EXPORT RESTRICTIONS IMPOSED OR ADMINISTERED BY THE UNITED STATES, THE EUROPEAN UNION OR ANY OF ITS MEMBER STATES, THE UNITED KINGDOM OR SINGAPORE ... A CITIZEN, RESIDENT, ORGANIZED OR HAS A BRANCH IN A JURISDICTION OR TERRITORY THAT IS THE SUBJECT OF COMPREHENSIVE COUNTRY-WIDE, TERRITORY-WIDE, OR REGIONAL ECONOMIC SANCTIONS BY THE UNITED STATES, THE EUROPEAN UNION OR ANY OF ITS MEMBER STATES, THE UNITED KINGDOM OR SINGAPORE (INCLUDING AS LISTED ON PARADEX'S WEBSITE AT: (https://www.paradex.trade/restricted-persons) ... PARADEX DOES NOT MAKE EXCEPTIONS.
> ([restricted persons](https://www.paradex.trade/restricted-persons)) Crimea, Donetsk, Luhansk, and Sevastopol regions of Ukraine; Cuba; Iran; North Korea; Syria; Canada; United States; Micronesia, Guam, Marshall Islands, Northern Mariana Islands, Puerto Rico, Palau, US Minor Outlying Islands, US Virgin Islands (US associated territories).
XP ([page](https://docs.paradex.trade/docs/xp-referrals/xp.md)): "Season 3 is LIVE! Earn your share of 4,000,000 XP distributed weekly every Wednesday." "Season 3 will introduce a brand new earnings mechanic for XP." "Linking your social media accounts (e.g., X and Discord) helps us better distinguish legitimate users from Sybils."
Order classes ([docs](https://docs.paradex.trade/trading/trader-profiles.md)): "By default, API orders are classified as Pro Orders." Retail orders via API need an interactive JWT and are limited to "1,000 orders / 24 hrs"; "If an account exceeds Retail rate limits, the account automatically switches to Pro Order behavior".

**Polymarket** ([geographic restrictions](https://docs.polymarket.com/api-reference/geoblock.md))
> Block completely means no new orders and no closing of existing positions. Close-only means users can close existing positions but cannot open new ones.
> Regulatory-Restricted Jurisdictions (Close-Only on Frontend and API): Users can close existing positions but cannot open new ones, on both the frontend and the API. ... Russia | RU; Singapore | SG; Somalia | SO ...
> Users who complete the KYC/KYB form can get access to co-locate directly in eu-west-2 ...
Programs ([liquidity rewards](https://docs.polymarket.com/programs/liquidity-rewards.md), [maker rebates](https://docs.polymarket.com/programs/maker-rebates.md)): "The minimum reward payout is $1". "Maker Rebates are funded by taker fees collected in eligible markets." "Place orders that add liquidity to the book and get filled." Perps rewards: "An account must represent at least 1% of trailing seven-day maker volume to qualify."

**Extended** ([restricted countries](https://docs.extended.exchange/extended-resources/legal/restricted-countries.md))
> "Restricted Persons" includes any individual or entity residing in, located in, incorporated in, or with a registered office in any jurisdiction in which access to or use of the Extended Protocol is restricted, including without limitation: (A) Afghanistan, Canada, China (Hong Kong), Cuba, Iran, Iraq, Yemen, North Korea, Russia, Syria, Seychelles, Ukraine (Crimea, Donetsk, Kherson, Luhansk and Zaporizhzhia), the United Kingdom and the United States of America; and (B) any other individual or entity whose access to or use of the Extended Protocol, website, API, and services would be contrary to any applicable law or regulatory requirement.
> Any information you provide to the third-party On-and-Off Ramp Services provider, including payment or KYC details, will not be shared with Extended. ([ToS](https://docs.extended.exchange/extended-resources/legal/terms-of-use.md))
> Points: "Weekly points distributions have ended." "Users should not trade, deposit, refer others or increase their activity solely for the purpose of obtaining Points."

**edgeX** ([terms](https://edgex-1.gitbook.io/edgex-documentation/about/terms-of-use.md))
> THE edgeX INTERFACE ... IS NOT AVAILABLE TO PERSONS OR ENTITIES WHO RESIDE IN, ARE LOCATED IN, ARE INCORPORATED IN, OR HAVE A REGISTERED OFFICE IN THE UNITED STATES OF AMERICA OR CANADA (COLLECTIVELY, "BLOCKED PERSONS"). MOREOVER, NO SERVICES ... ARE OFFERED TO PERSONS OR ENTITIES WHO RESIDE IN, ARE CITIZENS OF, ARE LOCATED IN, ARE INCORPORATED IN, OR HAVE A REGISTERED OFFICE IN ANY RESTRICTED TERRITORY ...
> "Restricted Territories": Iran, Cuba, North Korea, Syria, Myanmar (Burma), the regions of Crimea, Donetsk or Luhansk, or any other country or region that is the subject of comprehensive country-wide or region-wide economic sanctions by the United States.

**dYdX** ([compliance](https://docs.dydx.xyz/interaction/integration/integration-compliance))
> Persons or entities who reside in, are located in, are incorporated in, have a registered office in, or are operated or controlled from the United States or Canada; Persons or entities who reside in, are citizens of, are located in, are incorporated in, have a registered office in, or are operated or controlled from Iran, Cuba, North Korea, Syria, Myanmar (Burma), the regions of Crimea, Donetsk or Luhansk, or any other country or region that is the subject of comprehensive country-wide or region-wide economic sanctions by the United States ...

**Aster** ([T&C, last updated 25 Feb 2026](https://docs.asterdex.com/resources/terms-and-conditions.md))
> The Services are not available to, and you are expressly prohibited from using them if you reside in, are located in, are incorporated in, or have a registered office or principal place of business in any of the following jurisdictions (each a "Prohibited Jurisdiction"): the United States of America, Canada, the United Kingdom, China, North Korea, Russia, Ukraine, Cuba, Iran, Venezuela, or Syria. ...
> 6.2(e) To use any automated means, including bots, scrapers, or spiders, to access or use the Services without our express permission.
Trade & Earn ([docs](https://docs.asterdex.com/program-and-rewards/trade-and-earn.md)): "Wash trading, market manipulation, and bulk account creation for bonus farming will result in disqualification."

**Pacifica points** ([docs](https://docs.pacifica.fi/programs/points-program.md)): "Weekly allocation: 10,000,000 points distributed weekly among eligible Pacifica users." "Self-trading, sybil or any other manipulative activities will not earn points." "The formula is dynamic and opaque by design, updated weekly as usage evolves."

**Hyperliquid** ([points](https://hyperliquid.gitbook.io/hyperliquid-docs/points.md)): "Hyperliquid reserves the right to modify previous point distributions under its sole discretion." Maker rebate ([fees](https://hyperliquid.gitbook.io/hyperliquid-docs/trading/fees.md)): tiers 1-3 pay -0.001%, -0.002%, -0.003% for ">0.5%", ">1.5%", ">3.0%" of "14d weighted maker volume".

**dYdX fees** ([docs](https://docs.dydx.xyz/concepts/trading/rewards)): "Staking discounts do not apply to maker rebates (negative fees)"; tier 6 (>= $100M 30-day volume) maker -0.7 bps, tier 7 (>= $200M) -1.1 bps.

**Polymarket scoring** ([methodology](https://docs.polymarket.com/programs/liquidity-rewards.md)): S(v,s) = ((v-s)/v)^2 x b; Qmin = max(min(Q_one, Q_two), max(Q_one/c, Q_two/c)) with c = 3.0 if the midpoint is in [0.10, 0.90], otherwise min(Q_one, Q_two); the book is sampled once a minute at a random offset, 1,440 samples a day.
