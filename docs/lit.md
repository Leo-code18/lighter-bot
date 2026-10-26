# LIT backtest (paper, public data, 26 Oct 2026 13:44-19:44 SGT)

**Bottom line.**
- **LIT perps:** the market maker loses on both, like BTC/ETH. Lighter mainnet market 120 and Lighter-RH market 5 both show negative 5 s mark-outs (−1 to −2.5 bps). The few positive rows at 8-20 bps have 3-40 fills, which is noise.
- **LIT/USDC spot** (mainnet market 2049, Premium fees 0.4/2.8 bps) was **net positive in every variant except the 20 bps one: +$21 to +$70/day on $500**, with positive mark-outs (+2 to +4 bps).
- **LPP rewards add only $0.3-0.8/day** at our $80 quotes: the book is deep ($17k in the top 10 levels).
- **Do not trust the spot result yet.** It is one calm 6-hour window, LIT moved only +0.5%, and the paper fill model is generous inside a 7.8 bps spread. Identical settings run side by side differ by up to about $6/day. The spot run also needs a ~$200 LIT holding whose price risk sits outside these P&L numbers. Next step: a 3-7 day spot paper run, then testnet.

All runs: $500 capital, $80 quotes, caps of $200 per market and $400 gross, fills only from real trades through our price. "_vg" variants have the volatility guard on (events + live filter at LIT's 99.9th percentile: 207 bps 1-min range, 143 bps 1-min move).

## 1. Results, next to the earlier BTC/ETH run

| Run | Variant | Fills | $ volume/day | Fees $/day | P&L/day before LPP | LPP $/day (k = 0.05) | P&L/day after LPP | Max inventory $ | Worst drawdown $ | Mark-out 5 s bps |
|---|---|---|---|---|---|---|---|---|---|---|
| **LIT/USDC spot** (Premium) | w3 | 957 | 329,807 | 16.23 | +63.59 | 0.82 | **+64.42** | 200 | 3.06 | +2.13 |
| LIT/USDC spot | w5 | 687 | 236,954 | 11.83 | +69.30 | 0.74 | **+70.05** | 200 | 1.74 | +3.16 |
| LIT/USDC spot | w5_all_g1 | 532 | 185,624 | 9.30 | +48.97 | 0.58 | **+49.55** | 200 | 1.64 | +3.18 |
| LIT/USDC spot | w5_all_g1_vg | 515 | 179,113 | 8.74 | +55.39 | 0.59 | **+55.97** | 200 | 1.63 | +3.37 |
| LIT/USDC spot | w8_all_g1 | 130 | 44,767 | 2.50 | +21.29 | 0.50 | **+21.79** | 198 | 0.90 | +4.03 |
| LIT/USDC spot | w12_all_g1 | 20 | 5,850 | 0.32 | +9.70 | 0.40 | +10.10 | 191 | 1.51 | +4.10 |
| LIT/USDC spot | w20_all_g1 | 1 | 320 | 0.01 | +0.98 | 0.27 | +1.25 | 80 | 1.22 | (1 fill) |
| LIT perp, Lighter mainnet (Standard 0/0) | w3 | 835 | 273,766 | 0 | −38.84 | - | −38.84 | 200 | 9.78 | −1.15 |
| LIT perp, mainnet | w5 | 395 | 130,016 | 0 | −14.11 | - | −14.11 | 176 | 4.43 | −1.18 |
| LIT perp, mainnet | w5_all_g1 / _vg | 196 / 197 | 63,292 / 64,892 | 0 | −23.45 / −21.78 | - | same | 193 / 153 | 6.37 / 6.03 | −1.06 / −1.96 |
| LIT perp, mainnet | w8_all_g1 / _vg | 54 / 54 | 17,964 / 17,794 | 0 | −14.71 / −14.42 | - | same | 178 / 183 | 4.79 / 3.86 | −2.45 / −2.37 |
| LIT perp, mainnet | w12 / w20 | 16 / 4 | 5,564 / 1,409 | 0 | +3.62 / +5.96 | - | same | 180 / 80 | 2.33 / 1.72 | noise |
| LIT perp, Lighter-RH (Standard) | w3 | 281 | 98,191 | 0 | −26.58 | - | −26.58 | 200 | 7.17 | −2.16 |
| LIT perp, RH | w5_all_g1 / _vg | 83 / 86 | 29,024 / 30,410 | 0 | −8.51 / −10.99 | - | same | 166 / 200 | 3.45 / 2.87 | −2.69 / −2.81 |
| LIT perp, RH | w8_all_g1 / _vg | 35 / 40 | 12,223 / 13,272 | 0 | +5.44 / −2.33 | - | same | 168 / 160 | 1.09 / 2.70 | −3.36 / −2.22 |
| BTC/ETH/SOL, Lighter-RH (25 Oct, 3 h) | w3 | 188 | 129,595 | 0 | −16.23 | - | −16.23 | 163 | 2.10 | −0.20 |
| BTC/ETH/SOL, RH | w5_all_g1 | 29 | 20,097 | 0 | −2.94 | - | −2.94 | 174 | 1.19 | +0.50 |

All 42 rows are in `backtest-data/lit-2026-10-26/` and come out of `tools/lit_report.py`.

**Why spot and perp differ.**
- Our fair price follows Binance's LIT perp, which leads Lighter's LIT/USDC spot. On spot, the takers who hit us were, on average, behind the next move (+2 to +4 bps at 5 s).
- On the perps, as on BTC/ETH, takers were ahead of us (−1 to −2.5 bps).
- The spot spread is wider (median 7.8 bps against 0.3-2 bps on the perp), so a 3-5 bps half-spread sits inside it, often alone at its price.

## 2. LPP estimate for LIT/USDC

**Inputs.** Lighter's docs give only the shape of the reward: liquidity × exponential distance multiplier × volatility multiplier, at random ~1-minute snapshots, half to bids and half to asks. They give no decay constant, distance unit or caps, and the sheet doesn't either. So the share is computed for four decay constants k (multiplier = exp(−k × distance from the touch in bps)), at 357 real book snapshots with our paper orders added. Every real resting order is counted as a competing participant, so this is conservative. The pool is 814.81 LIT a week for LIT/USDC (weight 20 of 540, 22,000 LIT); it may change at each Monday update.

| Variant | Bid / ask up % | Median distance from touch, bps | Share k = 0.02 / 0.05 / 0.1 / 0.2 | LIT/week | $/day |
|---|---|---|---|---|---|
| w3 | 82 / 81 | 0.6 | 0.15 / 0.23 / 0.42 / 1.12% | 1.2 / 1.9 / 3.4 / 9.1 | 0.54 / 0.82 / 1.52 / 4.03 |
| w5 | 83 / 81 | 2.3 | 0.14 / 0.21 / 0.34 / 0.74% | 1.2 / 1.7 / 2.8 / 6.0 | 0.52 / 0.74 / 1.24 / 2.66 |
| w5_all_g1 | 63 / 65 | 2.3 | 0.11 / 0.16 / 0.27 / 0.55% | 0.9 / 1.3 / 2.2 / 4.5 | 0.41 / 0.58 / 0.96 / 1.98 |
| w8_all_g1 | 65 / 64 | 5.1 | 0.11 / 0.14 / 0.19 / 0.30% | 0.9 / 1.1 / 1.6 / 2.4 | 0.39 / 0.50 / 0.70 / 1.07 |
| w12_all_g1 | 66 / 65 | 9.7 | 0.10 / 0.11 / 0.13 / 0.14% | 0.8 / 0.9 / 1.1 / 1.2 | 0.35 / 0.40 / 0.47 / 0.51 |

Book context: median spread 7.8 bps, median touch size $240, median top-10 bid depth $17k. Last week 15 wallets shared 919.5 LIT, an average of 61 LIT each. Our $80 quotes would earn 1-9 LIT a week, so LPP only matters at much larger size. Singapore eligibility for LPP payouts is still unconfirmed (brief).

## 3. Spot inventory and Premium limits

| Item | Value |
|---|---|
| Spot cannot go short | The run must start holding the LIT it may sell: about 65 LIT (about $200) for the 3-5 bps variants |
| That holding's price risk | Not in the P&L above. Over this window +$1 (LIT +0.5%). On a −18% day (LIT's worst in 6 months) −$36. Hedging it with a LIT perp short is the delta-neutral pair's job |
| Premium volume quota | Uses 19-30k tx/day (creates + modifies; single cancels are free) and earns 28-171k/day (1 per $2 volume + 1 per 15 s): inside the quota |
| Premium fees in the P&L | 0.4 bps maker, 2.8 bps taker: $0.3-17/day at these volumes |

## 4. Volatility guard on/off

LIT's 99.9th-percentile thresholds were never crossed in the 6 hours: 0 trips in every `_vg` variant, and no event in the window. So each on/off pair is the same setting run twice. Its spread is the noise floor of these paper runs: up to about $6/day on spot (+49.0 vs +55.4) and $8/day on the RH perp (+5.4 vs −2.3). The guard's value on LIT cannot be judged from this window. The 3-10 Nov A/B (docs/volatility.md) covers it on BTC/ETH; a LIT spot run over the same week would cover LIT.

## 5. Delta-neutral pair on LIT (the delta-neutral session's runs)

TxFlow lists LIT (LIT-USDC, index 150). The pair runs TxFlow LIT against Lighter-RH LIT (market 5), with $250 + $250, in paper for 72 h from 26 Oct 13:44 SGT. Data: `backtest-data/dn-pair-2026-10-26/`. Its 183-day auto-deleverage backtest on LIT (`levbt-lit.md`):

| Leverage | Worst distance to liquidation | Liquidations in 183 days | Trims/day | Deleverage + regrow cost |
|---|---|---|---|---|
| 2x | 6.0-13.3% | 0 | 0.1-0.3 | about 0.01-0.03% of collateral per 30 days |
| 3x | 4.8-5.2% | 0 | 0.7-0.9 | 0.02-0.25% per 30 days |
| 5x | −0.22% | **1** | 3.0-3.1 | 0.10-1.13% per 30 days |

The P&L of the 72-hour LIT pair runs is reported by that session when they end (29 Oct).

## 6. Verdict and next step

| Question | Answer |
|---|---|
| Any LIT config net positive? | **On paper, LIT/USDC spot: yes**, +$21 to +$70/day for the 3-8 bps variants, after Premium fees. **No** on both LIT perps (except noise-sized samples at 8-20 bps) |
| Does LPP change the picture? | No: +$0.3-0.8/day at $80 quotes (up to about $4/day if the distance decay is steep) |
| Why not believe it yet | One calm 6 h window; a fill model that is generous inside a wide spread; a $200 LIT holding with LIT's price risk (−18% worst day); paper noise of ±$6/day |
| Next | Paper LIT/USDC spot for 3-7 days, including a volatile day (the 3-10 Nov events). If it holds, run on testnet (the brief's testnet lists LIT/USDC), and only then Premium live at $500, after Lighter confirms LPP eligibility for Singapore |

Reproduce with `tools/lit_report.py` (it prints §1-3 from `backtest-data/lit-2026-10-26/`):

```bash
.venv\Scripts\python.exe tools\lit_report.py
```
