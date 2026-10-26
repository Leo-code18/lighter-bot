# Order-flow edge on Lighter-RH and TxFlow

26 Oct 2026. Research and paper only: no orders, no accounts, no keys. Data: 4.2 h of raw public Lighter-RH books and trades
(BTC, ETH, SOL, LIT), Binance USDT-perp and TxFlow (BTC, ETH, SOL), one local clock, Mon 26 Oct 15:26 to 19:38 SGT, no gaps.

## Verdict

| Use | Verdict | Why, in one line |
|---|---|---|
| Directional taker on Lighter-RH (0 fee, 300 ms delay) | **No edge.** | Signals are real but worth 0.2 to 0.6 bps per trade after the delay; crossing the spread costs 0.8 to 3.2. Of 1,448 tested configs x folds, 1 to 4% are positive and none has a CI above 0. |
| Directional taker on TxFlow (4.5 bps a side) | **No edge, by a wide margin.** | Best gross move 2.2 bps against a 9 bps round-trip fee. |
| Quote skew / pull on Lighter-RH quotes (maker, 0 fee) | **Small, plausible gain; not proven; does not make the MM profitable.** | Replay: 5 s mark-out +0.2 to +0.3 bps better on 2 bps quotes (CI above 0), P&L +$3 to +8/day on $500 (CI includes 0), baseline still loses. An independent re-check agrees in sign but its CI includes 0. |
| TxFlow quote skew | **Not tested.** | `/ws` slots are all in use by the other bots, so TxFlow is only 1 Hz polled here; its paper fills (66) are too few. |

**Short answer:** the order-flow model for directional trading exists statistically (IC 0.1 to 0.3 at 0.5 to 5 s) but is smaller than the cost of acting on it at these venues. Its only usable form is defensive: lean or pull maker quotes, as the bot already does with Binance moves.

## What was measured, and a correction

The brief assumed the journals in `backtest-data/` hold books and trades. They do not: they hold the bot's own events (quotes, fills, mark-outs). So I recorded raw data with `tools/orderflow_record.py` (public feeds only) and ran everything on that. TxFlow's `/ws` allows 10 connections per IP and the other bots on this machine hold all 10, so TxFlow was polled over public REST (books 1 Hz, trades every 2 s, server timestamps; the poll arrives about 1 s after the snapshot's own time). The journals were still used, for the fill-conditional check in section 6.

Decisions every 0.5 s (the 60 requests/min budget allows no more). Forward returns on the mid at 0.5, 1, 5, 30, 60 s. IC = Spearman; CIs from a block bootstrap (2-min blocks for IC, 5-min for trade means). `*` = CI excludes 0.

## 1. Predictive power (Lighter-RH forward mid return)

| Signal (positive = expects a rise) | IC 1 s: BTC / ETH / SOL / LIT | IC 5 s: BTC / ETH / SOL / LIT |
|---|---|---|
| Top-of-book imbalance (Lighter) | +.221* / +.091* / +.069* / +.116* | +.136* / +.046* / +.042* / +.056* |
| 5-level imbalance | +.235* / +.084* / +.082* / +.056* | +.146* / +.051* / +.072* / +.018 |
| 25-level imbalance | +.055* / +.134* / +.024* / +.104* | +.019 / +.069* / +.020 / +.049* |
| Microprice minus mid | +.166* / +.045* / +.027* / +.088* | +.106* / +.013 / +.010 / +.034* |
| Trade-flow imbalance 5 s | +.018 / +.025* / +.030* / +.056* | +.003 / +.017 / +.012 / +.033* |
| CVD 30 s | -.009 / -.012 / +.019 / +.025* | -.031* / -.023 / +.021 / +.007 |
| Own 1 s momentum | +.128* / +.072* / +.130* / +.215* | +.092* / +.066* / +.116* / +.131* |
| Binance top imbalance | +.154* / +.095* / +.150* / +.173* | +.119* / +.077* / +.168* / +.131* |
| Binance flow imbalance 5 s | +.094* / +.089* / +.098* / +.125* | +.070* / +.049* / +.092* / +.083* |
| Binance 0.3 s return | **+.234* / +.182* / +.192* / +.289*** | +.141* / +.101* / +.112* / +.150* |
| Binance basis-adjusted premium | +.062* / +.080* / +.067* / +.274* | +.021 / +.021* / +.026* / +.143* |
| TxFlow 5 s return (server time) | +.062* / +.045* / +.088* / - | +.049* / +.009 / +.072* / - |

- Hit rate (direction of non-zero moves) for the Binance 0.3 s return at 1 s: 75% BTC, 65% ETH, 76% SOL, 71% LIT. Book imbalance: 59% BTC, 52 to 55% elsewhere.
- Everything decays: by 30 s every IC is at most +.06, by 60 s at most +.05, and only own momentum and the Binance returns are still significant.
- Trade-flow imbalance and CVD (the classic "order flow") add almost nothing on Lighter-RH; the book and the Binance lead carry it.
- Incremental value: with the Binance 0.3 / 1 / 5 s returns and premium regressed out of the forward return, Lighter's own imbalance still has IC +.164 (BTC, 1 s imb1), +.183 (5-level), +.122 (microprice); ETH +.05 to +.08; SOL and LIT about 0 (trade flow stays at 0). So the book adds information on BTC and a little on ETH.
- Combined score (ridge on 8 signals, fitted on one half, scored on the other, both directions), IC at 1 s / 5 s / 30 s: BTC +.30 / +.20 / +.03, ETH +.20 / +.12 / +.01, SOL +.23 / +.22 / +.05, LIT +.34 / +.21 / +.04. The 30 s ICs have CIs through 0.

## 2. Size against cost, and lead-lag

Half of (top decile minus bottom decile) forward return, before any cost, for the best single signal (Binance 0.3 s return), next to what a taker pays:

| | BTC | ETH | SOL | LIT |
|---|---|---|---|---|
| Edge at 1 s / 5 s / 30 s (bps) | .21 / .28 / .41 | .31 / .39 / .58 | .23 / .34 / .61 | .83 / 1.21 / 1.20 |
| Median Lighter-RH spread (bps) | 0.84 | 1.33 | 1.68 | 3.24 |
| Touch size, median (USD) | 402 | 4,999 | 5,573 | 784 |

A taker round trip pays about one spread (random-direction trades net exactly minus the spread, checked twice). TxFlow spreads are 0.01 bps (BTC), 0.04 (ETH), 0.99 (SOL): its cost is the fee.

| Pair | Result |
|---|---|
| Binance leads Lighter-RH | by about 0.1 s (return correlation peaks at +0.1 s: .24 BTC, .30 ETH, .29 SOL, .33 LIT; 0.5 s grid, BTC: .30 at +0.5 s vs .23 at -0.5 s). Same as the bot's design note (100 to 300 ms). The 300 ms taker delay is longer than the lead. |
| Lighter-RH leads TxFlow | by about 1 s on the venues' own timestamps: 1 s-return correlation .41 / .36 / .33 at lag -1 s against .10 / .05 / .14 at +1 s (BTC / ETH / SOL). TxFlow's own move says little about Lighter (IC .05 to .09). Lighter or Binance 1 s return predicts TxFlow's next 1 s: IC +.31 / +.22 / +.23 (BTC / ETH / SOL), edge 0.3 bps, 0.5 bps at 30 s. |
| Caveat on the TxFlow lag | the polled book is about 1 s stale on arrival, so the lag is only measurable on its server timestamps. These line up with the trade prints (mean gap to the nearest snapshot smallest at shift 0; `research/results/txcheck.json`), and the offset between clocks is uncertain by about 0.3 s. |

## 3. Taker on Lighter-RH (0 fee, orders land 300 ms later)

Signal at t; entry takes the touch at t+0.3 s; exit sent at t+hold, lands 0.3 s later. Holds 1, 5, 30 s. Top 5% or 1% of |signal|, threshold from the other half of the data. 18 to 22 signals, both signs. One position at a time. Net bps, no fee.

| Market | Configs x folds | Positive | Median net | Best config picked on one half, scored on the other (net bps, 95% CI, n) |
|---|---|---|---|---|
| BTC | 364 | 4% | -0.82 | `bn_imb1` 30 s: -0.58 [-0.98, -0.17] n=86; `rh_mret1.0` 30 s: -0.13 [-0.65, +0.27] n=190 |
| ETH | 407 | 1% | -1.37 | `rh_cvd5` (contrarian) 30 s: -0.68 [-1.40, -0.07] n=40; same config other half +0.51 [-0.64, +1.62] n=60 |
| SOL | 373 | 1% | -1.61 | `rh_micro` 30 s: -2.44 [-3.36, -1.59]; `bn_prem` 30 s: -0.90 [-1.81, +0.03] n=182 |
| LIT | 304 | 1% | -3.41 | `rh_imb1` 30 s: -1.82 [-4.36, +1.03]; `rh_cvd5` 30 s: -5.19 [-9.71, -1.66] |

No config has a test-fold CI above 0. The closest to break-even (BTC, Binance 0.3 s return, 30 s hold) earns +0.6 bps gross against a 0.84 bps spread: -0.2 bps net in both halves, and -0.17 in the independent re-check. The only signs of life are 30 s holds on a handful of single signals, and they flip sign between halves.

## 4. Taker on TxFlow (4.5 bps a side)

Signals from Lighter and Binance, entry 0.3 s after the signal on TxFlow's own price path (server time, the best case), 84 configs per market.

| Market | Best net (bps/trade) | Its gross move (bps) | Hurdle |
|---|---|---|---|
| BTC | -6.86 (Binance 1 s return, 60 s, top 1%, n=71) | +2.22 | 9.0 + spread |
| ETH | -7.78 (Binance 1 s return, 30 s, top 5%, n=290) | +1.32 | 9.0 + spread |
| SOL | -8.43 (Binance 1 s return, 30 s, top 1%, n=103) | +1.57 | 9.0 + spread |

TxFlow's own book imbalance predicts its own next 1 to 30 s (IC +.17 BTC at 1 s, edge 0.16 to 0.3 bps; ETH 0.3 to 0.9 bps at 30 s): below 9 bps by a factor of 10 or more.

## 5. Quote skew and pull (maker, 0 fee), replayed through the bot's own Engine

`tools/orderflow_mmsim.py` drives `lbot.engine.Engine` and `PaperExchange` (unchanged) from the recording on a virtual clock; the only change is a wrapper on `compute_quotes` that reads an order-flow alpha (expected 5 s move, bps) from the 8 signals above. Variants: `shift` (fair moves by k x alpha), `widen`, `pull` (stop quoting the side the move runs into when |alpha| is in the top 5% or 10%). Alpha is fitted on one half and the variants quote through the other (two folds). Settings as the live runs: `all` = fast pull + tape guard + post-fill widening, 1 s batches, 60 requests/min.

Fidelity of the replay baseline against the live paper runs of 25 Oct (different day):

| Base | Live: fills/h, volume/day, P&L/day, 5 s mark-out | Replay: same |
|---|---|---|
| w2_all_g1 | 121, $252k, -$16.9, -0.63 | 125, $261k, -$17.4, -0.55 |
| w3_all_g1 | 47, $96k, -$9.0, -0.59 | 63, $133k, -$2.7, -0.26 |
| w5_all_g1 | 9.7, $20k, -$2.9, +0.50 | 5, $11k, +$0.0, -0.35 |

4.2 h scored. P&L on the $500 account; delta CIs are paired block bootstraps (10-min blocks).

| Variant | Fills | Volume $/day | P&L $/day | 5 s mark-out (bps) | Delta P&L vs base [95% CI] | Delta 5 s mark-out [95% CI] |
|---|---|---|---|---|---|---|
| **w2 base** | 525 | 261k | -17.4 | -0.55 | | |
| w2 + shift1 | 474 | 235k | -13.4 | -0.28 | +3.4 [-7.6, +15.1] | **+0.27 [+0.08, +0.45]** |
| w2 + pull95 | 414 | 205k | -11.7 | -0.30 | +5.0 [-8.4, +17.3] | **+0.23 [+0.02, +0.45]** |
| w2 + shift1 + pull95 | 361 | 180k | -9.0 | -0.21 | +7.9 [-2.7, +17.2] | **+0.32 [+0.17, +0.48]** |
| **w3 base** | 266 | 133k | -2.7 | -0.26 | | |
| w3 + shift1 | 236 | 119k | -6.9 | -0.34 | -4.3 [-12.9, +3.2] | +0.20 [-0.19, +0.76] |
| w3 + pull95 | 146 | 74k | -1.0 | -0.11 | +1.7 [-6.0, +10.4] | +0.36 [-0.02, +0.83] |
| w3 + shift1 + pull95 | 128 | 63k | -6.4 | -0.23 | -3.6 [-13.0, +4.4] | +0.14 [-0.26, +0.51] |
| **w5 base** (22 fills) | 22 | 11k | +0.0 | -0.35 | | all variants within noise (12 to 32 fills) |
| **LIT w3 base** | 124 | 61k | -15.1 | -2.37 | | |
| LIT w3 + shift1 | 130 | 64k | -4.6 | -1.74 | +9.5 [-3.5, +22.4] | +0.28 [-0.56, +1.44] |
| LIT w3 + shift1 + pull95 | 123 | 60k | -5.0 | -1.63 | +9.9 [+0.15, +19.9] | +0.62 [-0.22, +1.75] |

Fill-level view (baseline fills only, 798 fills from the three bases, alpha taken from the tick before each fill): IC(side x alpha, 5 s mark-out) = +0.110 [+0.054, +0.168]; the worst 20% of fills by alpha mark out at -0.78 bps (5 s) and -0.95 (30 s) against -0.36 and -0.44 for the rest.

Read: the alpha does tell some toxic fills from good ones, and leaning or pulling on it improves mark-outs by about 0.2 to 0.3 bps on tight quotes at the cost of 10 to 30% of volume. That is worth a few dollars a day on $500 and leaves every variant with a negative P&L. On the 5 bps quotes (the bot's chosen width) there are too few fills to measure anything. LIT quotes are strongly toxic (-2.4 bps at 5 s) and the same alpha helps more there, but the P&L gain is within noise except for one variant.

## 6. Independent re-check (two Sonnet subagents, own code from the raw files, not shown my numbers)

| Claim | Mine | Independent | Match |
|---|---|---|---|
| BTC, Binance 0.3 s return, 30 s hold, top 5%, taker | -0.20 [-0.73, +0.25] n=189 and -0.32 [-0.93, +0.23] n=58 per half | -0.17 +/- 0.24 (n=261), gross +0.64 | yes |
| ETH, 5 s CVD contrarian, 30 s hold, top 5% | +0.51 [-0.64, +1.62] n=60 and -0.68 [-1.40, -0.07] n=40 per half | -0.04 +/- 0.47 (n=103) | yes (zero, halves disagree) |
| BTC, top-of-book imbalance, 5 s hold, top 5% | -0.77 (n=177) and -0.75 (n=77) per half | -0.77 +/- 0.10 (n=242) | yes |
| Random-direction trades net about minus the spread | yes | -0.80 BTC, -1.29 ETH (spread 0.83, 1.33) | yes |
| Pre-fill alpha vs 5 s mark-out of passive fills, pooled | IC +0.110 [+0.054, +0.168], n=798 | IC +0.083 [-0.033, +0.174], n=520 (simple 20 s static-quote fill model) | sign and size agree, CI includes 0 |
| Worst 20% of fills by alpha, 5 s mark-out | -0.78 vs -0.36 | -0.95 vs -0.49 (diff -0.46 [-1.11, +0.18]) | same direction, not significant |

The independent fill test also found the effect in one fold direction only (IC +0.12 scoring the first half, about 0 scoring the second, 148 fills). So the taker result stands; the skew/pull gain should be treated as small and unproven.

## 7. Journals: what the fills already say

Across 1,593 RH fills of 25 Oct (BTC, ETH, SOL; 11 variants) the signals logged at fill time line up with the mark-out: IC with the 1 s mark-out +0.21 [+0.13, +0.28] for top-3 imbalance, +0.13 for the Binance 250 ms move; the worst 10% by imbalance mark out at -1.33 bps (30 s) against -0.24. These fills are already filtered by the bot's guards and the signals are logged just after the fill trade, so this is a hint, not the test in section 5. TxFlow's 66 fills: Binance 1 s move IC +0.29 [+0.05, +0.48], imbalance about 0. LIT fills (RH, 515): flow and Binance move IC at 1 s -0.30 and +0.42, imbalance +0.19.

## Limits

- 4.2 h on one afternoon (Asia to Europe open), no US session. The recorder stopped writing at 19:38 for a reason I did not find; the data before it has no gaps (Binance's socket reconnected 4 times early on, handled as gaps).
- Fill model is the paper model: queue position unknown, no reaction of other participants. The replay baseline reproduces the live paper numbers for w2 and is within a factor of two for w3 and w5.
- 1,448 taker config x fold cells and about 700 signal x market x horizon ICs: expect some false positives; that is why the headline numbers are out-of-sample selections and the share of positive cells, and why IC magnitudes (not stars) carry the argument.
- TxFlow is 1 Hz polled with a clock offset known to about 0.3 s; sub-second TxFlow lead-lag and TxFlow quoting were not testable.
- LIT only has this window; the LIT paper runs in `backtest-data/lit-2026-10-26` (other session) run for days and are the better LIT evidence.

## Next

1. If anyone wants the skew in the bot: it is one wrapper on `compute_quotes` (`tools/orderflow_mmsim.py`, `install_wrapper`). Run it as a paper variant for 24 h or more on w2 and w3 before believing any P&L figure; the mark-out gain is the thing to watch.
2. Record a US-session window with `tools/orderflow_record.py` and repeat sections 5 and 6 on it.
3. Premium accounts remove the 300 ms delay but charge 0.4 / 2.8 bps, so they do not rescue the taker case either (edge 0.2 to 0.6 bps).

## Reproduce

```
.venv\Scripts\python.exe tools\orderflow_record.py --hours 6          # raw recording (gitignored, ~80 MB)
.venv\Scripts\python.exe tools\orderflow_study.py <rec-dir> study.json # grid, ICs, lead-lag, taker tests
.venv\Scripts\python.exe tools\orderflow_mmsim.py <rec-dir> mm.json --base w2_all_g1 --folds A   # and B, w3_all_g1, w5_all_g1, --markets LIT
.venv\Scripts\python.exe tools\orderflow_report.py --study study.json --mm mm-*.json --out tables.md
.venv\Scripts\python.exe tools\orderflow_journal.py j.json "label=backtest-data\..."   # fill-conditional check
.venv\Scripts\python.exe tools\orderflow_txcheck.py <rec-dir> txcheck.json            # TxFlow timestamp check
```

Results in `research/results/`; generated tables in `research/orderflow-tables.md`; the interim 3.4 h run in `research/orderflow-interim-3.4h-tables.md` (same conclusions).
