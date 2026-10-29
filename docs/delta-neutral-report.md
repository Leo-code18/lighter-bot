# Pair bot report: TxFlow + Lighter-RH, $250 + $250

Status 30 Oct 2026, 03:30 SGT. Final. Section 4 has the matrix at 24 h (two paper bugs, fixed in 29e1ef1), the
clean 24 h and the 72 h on 29e1ef1: no configuration is net-positive before points, the entry bar's cost model is
about half the realized cost, and IOC hedges cost the same as maker-first on Lighter-RH. Tags: **C** = measured or read today; **E** = estimate.

## 1. Is anything net-positive before points?

Carry first (design note section 0): a market is held only while Lighter funding - TxFlow funding pays for a maker
round trip (2 x 2.65 bps) within 72 h, so its carry must be at least **0.00074 %/h**.

| Market | Carry %/h, 22:30 SGT 25 Oct (C) | Net $/day before points at $712 | Qualifies |
|---|---|---|---|
| BTC | 0.00012 | -$0.10 | no |
| ETH | 0.00003 | -$0.12 | no |
| SOL | 0.00078 (long TxFlow, short Lighter) | +$0.01 | yes, barely |

Before points this is break-even at best. Funding carry pays only cents a day at pilot size, so the point is to hold
positions that cost nothing, not to earn on them. TxFlow publishes no funding history; the paper runs record how
often each market qualifies (`tools/dn_carry.py`).

## 2. Leverage: 183-day backtest of the auto-deleverage rule (C, `tools/dn_lev_backtest.py`)

Binance 1-minute prices, 25 Apr to 25 Oct 2026, one market at a time, both orientations (the worse one shown).
"daily" = Jenson moves collateral once a day to even out the venues (as the collateral alert asks); "never" = no
transfers. Funding and basis ignored. Costs = trims + daily re-grows.

| Leverage | Transfers | Open interest per $ collateral | Trims/day, 3 markets (maker/taker) | Cost $/day, 3 markets | Cost % of collateral / 30 days | Worst liquidation distance | Liquidations |
|---|---|---|---|---|---|---|---|
| 5x | daily | 2.40 | 0.25 / 0.02 | $0.04 | 0.08% | 8.0% | 0 |
| 5x | never | 1.08 | 0.27 / 0.00 | $0.01 | 0.02% | 5.0% | 0 |
| 10x | daily | **4.24** | 2.44 / 0.05 | **$0.54** | 1.1% | **1.9%** (SOL) | 0 |
| 10x | never | 0.84 | 1.69 / 0.03 | $0.05 | 0.11% | 3.2% | 0 |
| 20x | daily | 5.32 | 9.06 / 0.22 | $2.71 | 5.4% | **0.98%** (ETH) | 0 |
| 20x | never | 0.92 | 6.83 / 0.09 | $0.31 | 0.62% | 1.1% | 0 |

| Reading | |
|---|---|
| 5x | The rule barely fires (trims on 3-18 of 184 days per market). Nearly free, 2.4x open interest per $ |
| 10x | 77% more open interest than 5x for about $0.54 a day; trims most days on SOL. The pilot's sweet spot if Jenson moves collateral when the alert asks |
| 20x | 25% more open interest than 10x for 5x the cost; trims on 142-178 of 184 days; ETH got within 0.98% of liquidation, under the rule's own 1.5% floor. Not worth it |
| Transfers matter more than leverage | Without them, price drift strands equity on the winning venue and the pair shrinks to fit the losing one: about 1 $ of open interest per $ at ANY leverage. The collateral alert is what makes higher leverage pay |
| Biases | No latency (fills at the bar extreme) and no crash in the window: real tail risk is higher than shown. Taker share slightly overstated. One market at a time (the bot spreads over up to three, cross-margined per venue) |

## 3. Activity floor: what a weekly floor would cost (E)

TxFlow wants "a minimum amount of genuine trading in an epoch" (threshold unpublished). In the pair, every $ of
TxFlow volume is matched by $1 of Lighter-RH volume (the hedge), so both venues get the same volume. Cost per $ of
that volume, one way, both legs: TxFlow maker 1.5 bps + 30% IOC hedges x 0.5 bps + legging 1.0 bps = **2.65 bps**
(Lighter fees 0). The floor uses carry-backed rotations only, so its trades also earn or pay the carry.

| Floor per week (each venue) | Pair, maker rotations | Within the $2.50/week budget? |
|---|---|---|
| $5,000 | $1.33 / week | yes |
| $20,000 | $5.30 / week | no: raise the budget, or the floor stops at hold-only |
| $50,000 | $13.25 / week | no |

| Venue | Cheapest way to add volume (E, from the two builds' paper data) |
|---|---|
| Lighter-RH | The market maker's passive quoting on Lighter-RH: about $20k a day at about -$2.9 a day (w5_all_g1, docs/report.md), so about 1.5 bps per $ and cheaper than the pair's 2.65 bps. It is a separate bot on the same account, so it cannot run next to the pair live (one bot per account: the pair refuses to start while it runs) |
| TxFlow | The pair's maker rotations (2.65 bps per $, and the hedge's Lighter volume comes with it). The market maker's TxFlow quoting got 3-6x less volume than on Lighter and about -$5 a day after fees in a 2.4 h sample of 3-36 fills (docs/report.md): too small to price per $, but not obviously cheaper |

Whether any paced floor is "genuine trading" under TxFlow's terms and not "activity primarily intended to farm
points" under Lighter's is Jenson's call (design note section 3). The paper run `dn-paper-rh-10x-floor` ($20k a
week, no budget) measures the real cost.

## 4. Paper matrix on live data (12.6 h, 24 h, clean 24 h, 72 h)

Runs: `dn-paper-rh-5x`, `-10x`, `-20x` (defaults: carry first, no floor), `-10x-floor` ($20k/week floor, no
budget), all from 00:54 SGT 26 Oct on 2ff3dc4; `-10x-taker` (IOC hedges at once) from 13:30 SGT. $250 a venue.
Table: `tools\dn_matrix.py logs\dn-paper-rh-5x logs\dn-paper-rh-10x ...` (ledgers summed over the points epochs
a run crossed; averages and per-day rates include the first ~6 h before any entry).

| Run | Avg notional per leg | OI per $ collateral | TxFlow volume | Funding $/day | Fees + legging $/day | Net P&L | Trims | Worst liq % (tx / hl) | Hedge delay med / max s | Floor trades / shortfalls | TxFlow points/week (E) |
|---|---|---|---|---|---|---|---|---|---|---|---|
| 5x | $350 | 0.70 | $710 | +0.03 | 0.59 | -$0.38 | 0 | 32.9 / 32.5 | 16.0 / 16.1 | - | 8 |
| 10x | $686 | 1.37 | $1,419 | +0.07 | 1.13 | -$0.73 | 0 | 15.3 / 14.7 | 7.0 / 16.0 | - | 17 |
| 20x | $1,351 | 2.70 | $2,838 | +0.14 | 2.63 | -$1.65 | 0 | 6.3 / 5.9 | 4.9 / 16.1 | - | 34 |
| 10x + floor | $499 | 1.00 | $796 | +0.06 | 0.60 | -$0.39 | 0 | 29.0 / 28.9 | 16.1 / 16.2 | 4 / 1 | 10 |

What happened: about 6 h after start (the 6 h entry confirmation) every run entered SOL, long TxFlow / short
Lighter, at its full single-market size ($712 / $1,425 / $2,850; 60% of the pair notional), and has held it since.
SOL's carry was 0.00063-0.00078 %/h; BTC and ETH never qualified. No trims: at 20x SOL sits 5.9% from liquidation on
Lighter (2.4% maintenance) against T of about 2-3%.

| Finding (12.6 h, 8-14 hedges per run: small) | |
|---|---|
| Maker-first hedging on Lighter-RH does not pay | 58-75% of hedge notional ended as IOCs after the 15 s wait, and legging cost 2.5-3.4 bps of volume against 1.0 assumed. With Lighter's 0 taker fee the wait saves at most half a spread (0.35-0.55 bps) and costs drift. Realised one-way cost about 4.4 bps (1.5 TxFlow maker + ~2.9 legging) vs the 2.65 modelled, so the entry bar is too low by about 60%. The A/B `-10x-taker` (IOC hedges at once) answers it |
| The entry cost dominates early | Fees + legging per day here are the one-off entry spread over 12.6 h; carry so far +$0.03-0.14/day. A held position pays back its entry only if the carry persists (SOL: about 3-4 days at today's 0.0006-0.0008 %/h) |
| Net P&L includes the basis mark | The pair is long TxFlow at a ~12 bps discount; equity moves with the basis around its average (a mark, not a cost) |
| Points per $ | TxFlow points scale with held notional (OI is the main input at these volumes): 20x earns about 4x the 5x estimate for the same collateral, at about 4x the entry cost and 5.9% vs 32.5% distance to liquidation |

### 24 h (26 Oct 00:54 to 27 Oct 01:31 SGT; LIT from 13:44, 11.8 h) - two bugs found, both fixed in 29e1ef1

`tools\dn_matrix.py` on `backtest-data\dn-pair-2026-10-26\paper-*-24h` (journals, summaries and configs committed).

| Run | Hours | Avg notional per leg | OI per $ | TxFlow volume | Funding $/day | Fees + legging $/day | Net P&L | Max inventory | Worst drawdown | Worst liq % (tx / hl) | TxFlow points/week (E) | $ per point (E) |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 5x | 24.7 | $526 | 1.05 | $710 | +0.03 | 0.30 | -$0.43 | $709 | -$2.08 | 32.9 / 31.0 | 5 | $0.36 |
| 10x | 24.7 | $916 | 1.83 | $2,857 | +0.06 | 1.24 | -$2.08 * | $1,422 | -$4.12 | 15.3 / 13.5 | 19 | $0.43 |
| 20x | 24.7 | $1,368 | 2.74 | $5,672 | +0.10 | 10.21 * | -$12.80 * | $2,840 | -$12.80 | 6.3 / 5.8 | 36 | $1.96 * |
| 10x + floor | 24.7 | $659 | 1.32 | $1,407 | +0.04 | 0.63 | -$0.80 | $1,409 | -$1.50 | 16.4 / 14.7 | 9 | $0.47 |
| 10x, IOC hedges | 12.1 | $0 | 0 | $0 | 0 | 0 | $0 | $0 | $0 | - | 0 | - |
| LIT 2x, guard off | 11.8 | $230 | 0.46 | $492 | +0.00 | 0.40 | **+$0.08** | $473 | -$0.47 | 47.7 / 39.8 | 5 | - |
| LIT 3x, guard off | 11.8 | $136 | 0.27 | $1,413 | +0.00 | 1.57 * | -$0.77 * | $712 | -$1.18 | 33.1 / 21.8 | 16 | $0.69 * |
| LIT 5x, guard off | 11.8 | $197 | 0.39 | $2,356 | +0.00 | 2.76 * | -$1.47 * | $1,185 | -$1.47 | 19.1 / 8.1 | 26 | $0.74 * |
| LIT 3x / 5x, guard on | 11.8 | $11 ** | 0.02 | $22 | 0 | 0.03 | $0.00 | $22 | -$0.03 | - | 0 | - |

\* includes a FALSE daily-loss halt and its taker flatten. \** blocked by the second bug. No auto-deleverage trim
fired in any run.

| What happened | |
|---|---|
| Bug 1: false loss halts (4 runs) | 10x at 23:21, 20x at 19:25, LIT 3x at 22:02 and LIT 5x at 21:50 halted on "daily loss -$10 to -21" in the very minute TxFlow's market-data feed reconnected: with TxFlow's book gone, the paper venue dropped that leg's unrealized P&L while the hedge leg kept its (opposite) one, and the hedged pair read as a loss. The halt flattened both legs with IOCs (20x: about $9 of fees and slippage) and kept them flat. Fix (29e1ef1): the loss check uses equity only while every held market has a fresh book on both legs, and a loss must hold 20 s (`dn.loss_confirm_s`) before halting. The same rule protects live, where a glitching mark must never flatten a hedged pair |
| Bug 2: guard-on LIT runs barely entered | Their first fill was 7 LIT ($22); the paper venue reports a position that small as 100% from liquidation, the entry projection inferred an impossible maintenance from it and refused every further entry (`liq-headroom`). The guard itself never fired (0 trips). So there is no guard on/off comparison yet. Fix (29e1ef1): a venue distance of 50% or more is not used to infer maintenance |
| BTC/ETH/SOL | Every run entered SOL only (long TxFlow / short Lighter) at 06:55 SGT, after the 6 h confirmation. Carry since then 0.0003-0.0006 %/h: +$0.03-0.10 a day against a one-off entry of $0.6-1.2 per $1,000 (taker share 58-75%, legging 2.5-3.4 bps). Net negative before points at every leverage; it would take about 10-20 days of holding at that carry to pay back an entry |
| IOC-hedge A/B | Started 13:30 SGT, after which no market's carry cleared the entry bar: no data yet |
| Activity floor ($20k/week, 10x) | 4 carry-backed moves (grew SOL), 3 shortfalls (nothing else paid): the floor cannot be met with carry-backed trades when only one market pays |
| LIT | Entered short TxFlow / long Lighter at 19:44-19:47 on the carry EMA. Lighter's LIT funding had already turned from -0.0031 to +0.0012 %/h, so the carry actually paid since entry is about +0.00005 %/h; the 12 h EMA (slow on purpose, audit 4) still read -0.0019. LIT 2x's +$0.08 is the basis mark, not carry. LIT funding swings far more than the majors': a carry signal on it needs the realized hourly funding, not one snapshot |
| Net positive before points? | No configuration, on the evidence so far (LIT 2x's +$0.08 is a mark) |
| Cost per TxFlow point (E) | $0.36-0.47 on the clean BTC/ETH/SOL runs (5x, 10x-floor; 10x before its halt), dominated by the one-off entry; it falls with every day a position is held at a carry that covers its fees |

### Clean 24 h on 29e1ef1 (27 Oct 01:41 to 28 Oct 02:31 SGT, 24.8 h)

`tools\dn_matrix.py backtest-data\dn-pair-2026-10-27\paper-*-24h` (journals, summaries and configs committed;
platform $139M TxFlow volume a day, $90M OI). Same ten runs, all restarted on 29e1ef1 at 01:41-01:45 SGT 27 Oct.

| Run | Entered | Avg notional per leg | TxFlow volume | Net carry (funding) $/day | Fees + legging $/day | Net P&L | Trims | Forced flattens | Worst liq % (tx / hl) | TxFlow points/week (E) | $ per point (E) |
|---|---|---|---|---|---|---|---|---|---|---|---|
| 5x | no | $0 | $0 | 0 | 0 | $0.00 | 0 | 0 | - | 0 | - |
| 10x | no | $0 | $0 | 0 | 0 | $0.00 | 0 | 0 | - | 0 | - |
| 20x | no | $0 | $0 | 0 | 0 | $0.00 | 0 | 0 | - | 0 | - |
| 10x + floor | SOL, by the floor | $122 | $1,027 | +0.02 | 1.00 | **-$0.88** | 0 | 1 | 23.3 / 21.5 | 5 | $1.37 |
| 10x, IOC hedges | no | $0 | $0 | 0 | 0 | $0.00 | 0 | 0 | - | 0 | - |
| LIT 2x / 3x / 5x, guard off | no | $0 | $0 | 0 | 0 | $0.00 | 0 | 0 | - | 0 | - |
| LIT 3x / 5x, guard on | no | $0 | $0 | 0 | 0 | $0.00 | 0 | 0 | - | 0 | - |

Why nothing entered on carry: the entry bar is a maker round trip over 72 h, 2 x 2.65 bps / 72 h =
**0.00074 %/h** (IOC-hedge run: 2 x 3.0 bps, 0.00083), held for the 6 h confirmation. No market got there.

| Market | Carry EMA min / median / max, %/h (30 s status lines) | Hours at or above the bar |
|---|---|---|
| BTC | -0.00005 / -0.00003 / +0.00011 | 0 |
| ETH | -0.00005 / +0.00005 / +0.00020 | 0 |
| SOL | -0.00005 / +0.00032 / +0.00060 (23:08 SGT) | 0 (the first 24 h entered at 0.00063-0.00078) |
| LIT | -0.00005, flat all 24.8 h | 0: both venues sat at their baseline rate every hour (TxFlow +0.00125 %/h, Lighter +0.0012 %/h; checked against Lighter's settled hourly fundings), so there is no premium in either direction |

| Finding (24.8 h) | |
|---|---|
| Bug 1 fix holds | 0 loss halts in 10 runs through 11-28 venue-down episodes each: TxFlow's market-data socket dropped about 20 times a day ("no close frame"), plus HTTP 429 refusals at 14:45 SGT that kept TxFlow down 36-190 s (TxFlow allows about 10 market-data sockets per IP and the matrix uses 10, so every reconnect wave risks this). Before 29e1ef1 each such drop could fake a loss and flatten a hedged pair |
| Bug 2 fix | Not yet tested: no LIT run entered. The guard tripped once in each guard-on run (`vol:jump`, 151 bps, 01:43 SGT 28 Oct) with nothing to act on |
| IOC-hedge A/B | Still no data: no carry entry since it started (13:30 SGT 26 Oct) |
| Floor run (10x, $20k/week) | 4 shortfalls (nothing paid), then one relaxed $200 SOL move at 13:09 SGT (net carry -0.0005 %/h). Its maker bid filled in a real 27 bps SOL drop (Binance 100.04 to 99.77 in that minute): the legging guard tripped at 23.6 bps and the IOC hedge followed in 1.2 s, $0.46 of legging. 71% of hedge notional escalated to an IOC after the 15 s maker wait (first 24 h: 58-75%); legging 8.6 bps of volume ($0.88), 5.1 bps without that one fill (first 24 h: 2.5-3.4; modelled: 1.0) |
| Resize-up without the entry test | At 01:42 SGT 28 Oct the daily rebalance grew that $200 SOL position to a $1,410 target ($1,044 filled by 02:31) while SOL's carry (0.00051 %/h) was under the bar: a held market is resized up to its full weight without the entry rule. Paying a new entry for carry that does not cover it is what the bar exists to stop. Fixed in the commit after this table: a resize up needs the entry bar (test `test_a_held_market_is_resized_up_only_while_its_carry_clears_the_entry_bar`). The running matrix stays on 29e1ef1 until 30 Oct, so its 72 h floor row still includes this |
| Net carry vs costs | +$0.02 a day of funding against $1.00 a day of fees and legging, on the only run that traded |
| Cost per TxFlow point by leverage (E) | Not measurable in this window (no carry-backed entry at any leverage). The estimate stays the first 24 h's clean rows: 5x $0.36, 10x $0.43 (before its false halt), 10x + floor $0.47. This window's floor row, $1.37, is one forced trade plus a flatten |
| Net positive before points? | No. 9 of 10 runs flat at $0.00; the floor run -$0.88 |

### 72 h on 29e1ef1 (27 Oct 01:41 to 30 Oct 01:45 SGT, 71.2 h): the final matrix

`tools\dn_matrix.py backtest-data\dn-pair-2026-10-30\paper-*-72h --until 2026-10-30T01:45:10+08:00` (journals,
summaries and configs committed; platform $208M TxFlow volume a day, $97M OI). The laptop slept 12:16-13:01 SGT
29 Oct (44 min): every bot froze, and four (IOC hedges, LIT 2x, LIT 3x on and off) stopped on the safety watchdog
when it woke ("safety loop silent 2648 s") and restarted from flat (paper keeps no state). Their rows sum both parts
("2 runs"; the tool now chains restarted runs instead of keeping only the last); they were stopped at the 72 h mark.

| Run | Held | Avg notional per leg | TxFlow volume | Net carry (funding) | Fees + legging | Cost per $ traded | Net P&L | Trims | Forced flattens | Worst liq % (tx / hl) | TxFlow points/week (E) | $ per point (E) |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 5x | SOL long TxFlow, from 13:02 29 Oct (12.4 h) | $122 | $714 | +$0.03 | $0.45 | 6.3 bps | -$0.42 | 0 | 0 | 33.2 / 29.1 | 1 | $0.79 |
| 10x | the same | $239 | $1,427 | +$0.06 | $0.72 | 5.0 bps | -$0.65 | 0 | 0 | 15.6 / 12.0 | 2 | **$0.63** |
| 20x | the same | $380 | $3,388 | +$0.10 | $1.93 (trim $0.54) | 5.7 bps | -$1.74 | 1 | 0 | 8.0 / 5.2 | 5 | $0.79 |
| 10x + floor | SOL from 27 Oct 13:09 (59.7 h; grown by the resize gap) | $954 | $1,396 | +$0.27 | $1.14 | 8.2 bps | -$0.86 | 0 | 1 | 15.4 / 12.0 | 5 | $0.37 |
| 10x, IOC hedges (2 runs) | ETH short + SOL long from 19:03 29 Oct (6.6 h) | $199 | $2,514 | -$0.00 | $1.29 | 5.1 bps | -$1.57 | 0 | 0 | 15.5 / 13.0 | 3 | $0.90 |
| LIT 2x, guard off (2 runs) | LIT long 07:32-13:02, short from 19:03 29 Oct | $67 | $1,095 | -$0.04 | $0.52 | 4.8 bps | -$0.23 | 0 | 0 | 42.2 / 39.6 | 1 | $0.96 |
| LIT 3x, guard off (2 runs) | the same | $94 | $1,705 | -$0.06 | $0.64 | 3.8 bps | -$0.10 | 0 | 2 | 26.8 / 21.8 | 2 | $0.79 |
| LIT 3x, guard on (2 runs) | the same | $93 | $1,735 | -$0.06 | $0.64 | 3.7 bps | -$0.21 | 0 | 1 | 27.3 / 22.0 | 2 | $0.77 |
| LIT 5x, guard off | LIT long 07:31-16:01 29 Oct | $98 | $2,540 | -$0.20 | $1.19 | 4.7 bps | -$0.92 | 0 | 1 | 16.7 / 9.3 | 3 | $1.10 |
| LIT 5x, guard on | LIT long 07:31-17:07 29 Oct | $114 | $2,526 | -$0.21 | $1.20 | 4.7 bps | -$0.99 | 0 | 1 | 16.7 / 9.2 | 3 | $1.09 |

Cost per $ traded = (fees + legging) / TxFlow volume, both legs, mostly one-way entries. Points are estimates
(TxFlow publishes no formula) and small because every run held a position for 7-17 of its 71 h.

| Finding (72 h) | |
|---|---|
| Net positive before points? | **No.** All ten runs lost $0.10-1.74 in 71 h. Carry paid +$0.03-0.27 where it was positive; one entry cost $0.45-1.93 |
| The cost model is too low | Realized one-way cost 3.7-6.3 bps per $ (8.2 on the floor run) against the 2.65 the entry bar assumes: legging 2.2-4.8 bps measured vs 1.0 modelled, and 65-86% of maker-first hedges ended as IOCs (30% modelled). At about 5 bps one way the bar is about 0.0014 %/h, not 0.00074: the bot enters on carry that cannot repay the entry within its 72 h horizon. `dn.costs_bps.legging` 3.0 and `hedge_taker_share` 0.8 would encode what was measured (a config default, not changed here) |
| Leverage | Points scale with held notional, cost with traded notional, so the cost per point is flat: 5x $0.79, 10x $0.63, 20x $0.79 on the same SOL entry. 20x is the only run that needed auto-deleverage: at 22:36 SGT 29 Oct, in a BTC/SOL jump, its Lighter SOL leg reached 5.47% from liquidation (trigger 5.5%) and one taker trim of 15% cost $0.54. 10x is the most points per $ of cost here; one entry is a small sample |
| IOC hedges vs maker-first | Same cost (5.1 vs 5.0 bps per $; legging 3.6 vs 3.5), hedged in 0.5 s instead of 11-16 s. Waiting 15 s for a maker fill on Lighter (0 taker fee) saves nothing and leaves the leg naked longer: **`dn.hedge.mode: taker` for Lighter-RH** is the recommendation (a config default, not changed here) |
| LIT carry | All five LIT runs entered long LIT at 07:31 on 29 Oct when the 12 h EMA reached the bar (0.00074 %/h); Lighter's LIT funding turned within hours (spot carry -0.0011 %/h by 13:02, the EMA -0.0012 by 16:00, when the 5x runs exited), and all five paid funding (-$0.04 to -$0.21). As at 24 h: LIT's funding moves faster than a 12 h EMA can follow |
| LIT volatility guard on vs off | No measurable difference: 3x -$0.21 on vs -$0.10 off, 5x -$0.99 vs -$0.92, forced flattens 1 vs 2 and 1 vs 1. Each guard-on run tripped 8 times in 72 h, 7 of them between 18:33 SGT 29 Oct and 00:36 SGT 30 Oct (LIT jumps of 142-180 bps), without changing an entry or exit. Bug 2's fix holds: the guard-on runs entered at full size ($712, $1,188) |
| Legging guard | 6 forced flattens, all real moves: LIT 16-26 bps against the open leg within 0.25-3.3 s of a fill (5 in LIT runs), SOL 24 bps on 27 Oct (floor run) |
| Resize up under the bar, twice more | LIT 5x off grew back to $961 at carry 0.00024 %/h (11:32) and LIT 5x on to $982 at -0.00054 (13:07); the floor run's SOL grew to $1,410 on 28 Oct. All three are the gap fixed in 3e19810 (these runs predate it) |
| Exit dust | LIT 5x on exited to 3 LIT a leg, under Lighter's 5-LIT minimum order: $9, hedged, held to the end (it inflates that run's hours in market). Low; the exit could round the TxFlow leg to the hedge venue's minimum |
| Machine sleep | A 44-min sleep froze all bots. In paper four restarted flat; live, positions stay on the venues and a restart re-reads them, but nothing hedges, trims or alerts while the laptop sleeps. The bot blocks idle sleep, not lid-close or manual sleep: the live pilot needs a machine that stays awake (a power setting, Jenson's) |
| Basis timing (section 6) | Timed carry at k = 1 improved the one SOL and one LIT entry by 1-2 bps; k = 1 stays the recommended setting (still off) |

## 5. LIT (Jenson's ask, 26 Oct): TxFlow LIT-USDC vs Lighter-RH LIT

| Item (C, 26 Oct) | TxFlow | Lighter-RH |
|---|---|---|
| Market | LIT-USDC, index 150, max 50x, step 1 LIT | LIT, market 5, max 5x (min IMF 20%), **maintenance 12%**, min 5 LIT |
| 24 h volume | $0.65M | $2.5M |
| Funding | +0.00125 %/h | -0.0031 %/h (shorts pay longs) |
| Carry | short TxFlow / long Lighter earns about **0.004 %/h**: 5x the BTC/ETH entry bar (about $1 a day per $1,000 held) | |

Liquidation distance is the binding number: at full size a Lighter LIT leg sits 38% (2x), 21% (3x), 8% (5x) from
liquidation, and LIT's daily moves over 183 days ranged from -19.7% to +23.8% (1 h range: median 1.9%, max 20.7%).

183-day backtest of the auto-deleverage rule (`levbt-lit.md`; LIT went from $0.93 to $3.07 in the window):

| Leverage | Transfers | Open interest per $ | Trims/day | Cost $/day | Worst liquidation distance | Liquidations |
|---|---|---|---|---|---|---|
| 2x | daily | 1.03 | 0.11 | $0.01 | 13.3% | 0 |
| 3x | daily | 1.35 | 0.76 | $0.04 | 4.8% | 0 |
| 5x | daily | 1.68 | 3.12 | $0.19 | **-0.2% (liquidated)** | **1** |
| 2x / 3x / 5x | never | 0.17 / 0.20 / 0.26 | | | 6.0 / 5.2 / -0.2% | 0 / 0 / 1 |

Reading: 5x LIT is not safe even with auto-deleverage (one liquidation in 183 days); 3x is the most this pair
should run on LIT, and only with collateral moved back daily (LIT's 3.3x rally stranded equity on the long venue:
without transfers the pair shrinks to 0.2 $ of open interest per $). Paper on live data (2x guard off, 3x and 5x
guard on/off, from 13:44 SGT 26 Oct, 72 h) measures fills, volume, fees, P&L, inventory, drawdown and liquidation
distance; tables at 24 h and 72 h.

## 6. Basis timing: is the venue gap an arbitrage? (interim 15.6 h, re-run at 24 h and 72 h)

`tools\dn_basis.py logs\archive\dn-paper-rh-10x-3025daf\bot-dn-paper-rh-10x.log
logs\archive\dn-paper-rh-10x-1c67afa\bot-dn-paper-rh-10x.log logs\bot-dn-paper-rh-10x.log` reads the bots' 30 s
status lines (basis = TxFlow mid / Lighter-RH mid - 1).

| Market | Hours | Mean (bps) | Std | Rolling std (60 min) | Half-life of reversion | Time beyond the 5.3 bps round trip from its mean |
|---|---|---|---|---|---|---|
| BTC | 15.6 | -11.3 | 1.06 | 0.82 | 1.2 min | 0.0% |
| ETH | 15.6 | -10.9 | 1.34 | 1.23 | 0.3 min | 0.2% (about 5 short episodes a day) |
| SOL | 15.6 | -12.5 | 1.00 | 0.81 | 0.5 min | 0.0% |
| LIT | 1.3 | -19.2 | 1.98 | 1.85 | 0.5 min | 5.1% (short sample) |

**Reading.** The gap is a steady level (TxFlow ~11-12 bps under Lighter-RH on the majors, ~19 on LIT) plus noise of
about 1 bp that reverts within a minute. It is not a tradeable arbitrage on its own: a deviation worth more than a
round trip (5.3 bps, both legs) almost never happens on BTC/ETH/SOL, and when the gap does move it snaps back long
before the 4 h minimum hold. What it can do is shave the entry and exit price: waiting for k std in the order's
favour gains about k bps per entry or exit.

Backtest per $1,000 a leg (one way 2.65 bps, min hold 4 h, re-entry cooldown 12 h; SOL, the only market whose carry
paid in the window; BTC and ETH similar or flat):

| Rule | Entries | Time in market | Edge at entry/exit | Net $/day | TxFlow points/week (E) |
|---|---|---|---|---|---|
| carry (current: band 4 bps) | 1 | 94% | -0.34 bps | -1.03 | 19.9 |
| carry, timed k = 1 | 1 | 93% | +0.67 bps | -0.88 | 19.9 |
| carry, timed k = 2 | 1 | 88% | +1.26 bps | -0.80 | 19.7 |
| k = 1, exit on reversion | 1 | 26% | +0.43 bps | -0.57 | 16.6 |
| k = 2, exit on reversion | 1 | 26% | +0.89 bps | -0.42 | 16.6 |

One trade per row: too little to choose by. "Exit on reversion" looks cheaper only because it holds a quarter of the
time (and with 0.3-1.2 min half-lives it exits as soon as the min hold allows); over a week it means a round trip
every 4-16 h, i.e. more cost and fewer points (open interest is the main points input). Built in the bot
(26 Oct, off until the 72 h data picks k): `dn.entry.basis_k` (timed entries and voluntary exits, at most
`basis_max_wait_min` of waiting, then the band rule) and `dn.entry.basis_exit_on_revert` (the reversion exit). The
expected choice is timed carry with k = 1-1.5 and no reversion exit.

**Re-run at 24 h** (29e1ef1, 27 Oct 01:41 to 28 Oct 02:31 SGT; `tools\dn_basis.py` on
`backtest-data\dn-pair-2026-10-27\basis-logs\*.log`, output in `basis-24h-majors.md` and `basis-24h-lit.md` there):

| Market | Hours | Mean (bps) | Std | Rolling std (60 min) | Half-life of reversion | Time beyond the 5.3 bps round trip from its mean |
|---|---|---|---|---|---|---|
| BTC | 24.8 | -13.2 | 1.41 | 0.82 | 1.9 min | 0.0% |
| ETH | 24.8 | -12.3 | 1.53 | 1.08 | 0.9 min | 0.1% (about 2 short episodes a day) |
| SOL | 24.8 | -15.2 | 1.37 | 0.91 | 1.6 min | 0.0% |
| LIT | 24.8 | -28.6 | 2.46 | 2.20 | 0.6 min | 3.3% (about 63 short episodes a day) |

| Rule, per $1,000 a leg | BTC $/day | ETH $/day | SOL $/day | LIT $/day |
|---|---|---|---|---|
| carry (current) and carry timed k = 0.5-2 | 0 (no entry: carry under the bar) | 0 | 0 | 0 |
| k = 0-2, exit on reversion (2 trades each) | -0.54 to -0.29 | -0.21 to -0.02 | -0.63 to -0.07 | -0.35 to +0.34 (k = 2) |

Reading: the gap widened (BTC -11.3 to -13.2, SOL -12.5 to -15.2, LIT -19.2 to -28.6 bps) and is still a level plus
1-2 bps of noise that reverts within 2 minutes. Trading the basis alone loses on the majors; LIT k = 2's +$0.34 a
day is two trades. The timed-carry rows had nothing to time, so the k choice waits for the 72 h data.

**Re-run at 72 h** (29e1ef1, 27 Oct 01:41 to 30 Oct 01:42 SGT; the rh-10x and LIT 5x-off logs, which ran the 72 h
without a restart; `backtest-data\dn-pair-2026-10-30\basis-72h-*.md`):

| Market | Hours | Mean (bps) | Std | Rolling std (60 min) | Half-life of reversion | Time beyond the 5.3 bps round trip from its mean |
|---|---|---|---|---|---|---|
| BTC | 72.0 | -11.0 | 2.31 | 0.84 | 5.1 min | 0.1% |
| ETH | 72.0 | -10.2 | 2.39 | 1.16 | 1.9 min | 0.2% |
| SOL | 72.0 | -13.2 | 2.21 | 1.04 | 2.3 min | 0.1% |
| LIT | 72.0 | -24.6 | 5.02 | 2.86 | 1.9 min | 7.0% (about 116 short episodes a day) |

| Rule, per $1,000 a leg | SOL entries / edge / net $/day | LIT entries / edge / net $/day |
|---|---|---|
| carry (current) | 1 / +0.64 bps / -0.15 | 1 / +1.55 bps / +0.08 |
| carry, timed k = 1 | 1 / +2.72 bps / -0.08 | 1 / +2.60 bps / +0.15 |
| k = 2, exit on reversion | 5 / +1.67 bps / -0.38 | 5 / +4.86 bps / +0.50 |

Reading: on the majors the gap is a level (TxFlow 10-13 bps under Lighter-RH) plus noise of about 1 bp that reverts in
2-5 minutes; trading it alone loses. Timing the carry entry 1 rolling std in our favour gained 1-2 bps on the one
SOL and one LIT entry: **k = 1, no reversion exit** stays the recommendation (`dn.entry.basis_k`, off by default).
LIT's wider gap (std 5 bps, 7% of the time past a round trip) made the reversion rule positive at k = 2 (+$0.50 a day
per $1,000 on 5 trades): a lead for a LIT-only basis test, not a result.
