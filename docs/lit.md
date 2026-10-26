# LIT backtest (paper, public data, 26 Oct 2026 13:44-19:44 SGT)

**Bottom line** (after an independent Sonnet audit, §7).
- **LIT perps:** the market maker loses on both, like BTC/ETH. Lighter mainnet market 120 and Lighter-RH market 5 both show negative 5 s mark-outs (−1 to −2.5 bps). The positive rows at 8-20 bps have 3-40 fills, which is noise.
- **LIT/USDC spot** (mainnet market 2049, Premium fees 0.4/2.8 bps) made +$21 to +$70/day on $500 at 3-8 bps half-spreads. Its mark-outs were positive (+2 to +4 bps), and the audit confirmed the fills and the arithmetic against the real tape.
- **But spot was one regime, not a rate.** Nearly all of the profit came in the first 3.5 h, when two sell-only accounts supplied about half the edge (one dumped about $300k). The last 2.5 h earned about nothing: w3 −$11/day, w5 −$3, w5_all_g1 $0. Only w8_all_g1 held up, at +$18. The honest error bar is ±$15-45/day. **Verdict: partly believable, unproven.**
- **LPP rewards add only $0.3-0.8/day** at $80 quotes, because the book is deep.
- **A real test is now running:** a 12-day LIT/USDC spot paper run (26 Oct 23:15 to 7 Nov). It uses the fill model capped at each taker order's size, logs counterparties, and adds a +200 ms latency stress copy. It covers election night and NFP.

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

All 42 rows are in `backtest-data/lit-2026-10-26/` and come out of `tools/lit_report.py`. Notes:
- The spot table above omits w2_all_g1, w3_all_g1, w3_fast_g1, w3_flow_g1, w3_pf_g1 and w12_all_g1_vg. All were positive (+$12 to +$64/day), but they share the same tape, so they are not independent evidence.
- These are the 6 h figures scaled ×4 to a day.

**Regime check** (the audit's main finding; reproduced by `tools/lit_report.py`):

| LIT/USDC spot variant | First 3.5 h, $/day | Last 2.5 h, $/day | 95% interval, 20-min blocks, $/day |
|---|---|---|---|
| w3 | +117 | −11 | +26 to +110 |
| w5 | +121 | −3 | +31 to +117 |
| w5_all_g1 | +84 | 0 | +26 to +80 |
| w8_all_g1 | +24 | +18 | +7 to +40 |
| w12_all_g1 | +15 | +3 | −7 to +26 |

What changed between the two parts:
- Two sell-only accounts supplied 48-65% of the 5 s mark-out dollars, and one sold about $300k in the first 3.39 h, then stopped.
- Market volume fell from about $252k/h to $92k/h.
- The spread tightened to 5.5 bps, and the share of our orders improving the touch fell to 25-35%.

All variants trade the same tape, so the best variant (w5) is also a winner's-curse pick.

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
| That holding's price risk | Not in the P&L above. Over this window it was +$1 (LIT +0.5%) |
| Largest LIT exposure | Holding about $200 + long inventory up to $200 = **about $400**. On a −18% day (LIT's worst in 6 months) that is **about −$72**, more than any day's paper P&L. Hedging it with a LIT perp short is the delta-neutral pair's job |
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
| Any LIT config net positive? | **LIT/USDC spot: on paper over this window yes, but it rests on one 3.5 h regime.** The last 2.5 h were about flat, except w8_all_g1 (+$18/day). **LIT perps: no** |
| Does LPP change the picture? | No: +$0.3-0.8/day at $80 quotes (up to about $4/day if the distance decay is steep) |
| What would make it real | Multi-day paper with block intervals, results with the top counterparties excluded, the fill model capped at each taker order's size, and a +200 ms latency stress. All of it is running now (§8). Then testnet, for true queue position and competition: makers with large LIT stakes pay 0.28-0.34 bps |
| Before any live use | Lighter must confirm LPP eligibility for Singapore. The account must actually be Premium (the bot now refuses `tier: premium` outside paper without `premium_confirmed`). The LIT exposure (about $400 worst case) needs a hedge or a smaller cap |

## 7. Independent audit (fresh-context Sonnet, read-only, commit 388c846)

The auditor pulled all 6,027 real LIT/USDC trades of the window from Lighter's public API ($1.1118M, matching the candle volume) and checked every journal fill against them.

| Check | Result |
|---|---|
| Do our fills exist in the tape? | Yes: about 95% match a real taker trade at or through our price; the rest match one 1-3 s away (a constant ~0.7 s clock offset) |
| Fill size | Slightly generous: 2-4% of fill dollars exceeded the taker order behind them |
| Double counting | None that matters: 2 of 874 taker orders filled two of our orders |
| Mark-out | Independent of our book mirror (tape-only proxy: +2.7 bps at 5 s against +2.1 journaled). It is spread capture, not lag: +1.8 / +2.2 / +2.25 bps at 1 / 5 / 30 s |
| P&L arithmetic | Reproduced exactly: cash + position × mid − fees |
| Latency | Mildly optimistic: about 5% of the edge |

| # | Sev | Finding | Fix |
|---|---|---|---|
| F1 | HIGH | $/day extrapolated one 3.5 h regime; the "$6/day noise" was the wrong error bar | Regime split, 20-min block intervals and a counterparty table in `tools/lit_report.py`; this doc rewritten; 12-day run started |
| F2 | HIGH | Spot markets could load in a live/testnet run, where the adapter cannot see spot balances, so caps would not hold | `load_specs(..., allow_spot=False)`: spot loads in paper only; test |
| F3 | MED | `limits.tier: premium` was self-declared: a Standard account could be driven 10× past 60/min | Outside paper, premium needs `limits.premium_confirmed: true`; test; comment fixed (the docs give Plus/Premium 4,000 sendTx/min) |
| F4 | MED | Crash risk understated about 2× | Exposure (holding + long inventory) about $400, −$72 on an −18% day, now in §3 and the report tool |
| F5 | MED | The paper "through" rule filled our whole order regardless of trade size | Fills are capped at the taker order's size (summed per taker per message, shared across our orders); fills journal the counterparty (`cp`); tests |
| F6 | LOW | One bad LPP snapshot ended the snapshot task silently | Logged and continued |
| F7 | LOW | `paper.tag` unvalidated (it names a folder and a mutex) | Validated `[A-Za-z0-9_-]{1,32}`; tests |
| F8 | LOW | Report functions untested | `tests/test_lit_report.py` |
| F9 | LOW | "Net positive in every variant except 20 bps" was wrong (w20: +$1.25 on one fill), and some variants were omitted | Text corrected; omitted variants listed |

Could not verify: the LPP pool weights and wallets (sheet), Singapore eligibility, Premium's exact quota rules, and the LPP decay shape (unpublished). The median touch size is $240 here and $306 pooled in the audit's count.

## 8. Running now

| Run | Window | What it adds |
|---|---|---|
| `paper-mainnet-litspot12d` | 26 Oct 23:15 to 7 Nov 23:15 SGT, 5 variants | Capped fill model, counterparty logging, guard on/off, election night (3-4 Nov) and NFP (6 Nov) |
| `paper-mainnet-litspot12dlat` | same | The same with +200 ms latency (300 ms) |

Afterwards: `tools/lit_report.py --runs ...` on both folders, with the split at regime changes and counterparty concentration. Copy them to `backtest-data/` and update this doc.

Reproduce with `tools/lit_report.py` (it prints §1-3 from `backtest-data/lit-2026-10-26/`):

```bash
.venv\Scripts\python.exe tools\lit_report.py
```
