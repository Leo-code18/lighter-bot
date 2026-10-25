# Pair bot report: TxFlow + Lighter-RH, $250 + $250

Status 25 Oct 2026, 23:59 SGT. Sections 1-3 are final; section 4 is filled in when the 72 h paper matrix ends
(about 00:55 SGT on 29 Oct). Tags: **C** = measured or read today; **E** = estimate.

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

## 4. Paper matrix, 72 h on live data (to fill in after 29 Oct ~00:55 SGT)

Runs: `dn-paper-rh-5x`, `-10x`, `-20x` (defaults, carry first, no floor) and `-10x-floor`. Same live feeds,
$250 a venue, restarted 00:54 SGT 26 Oct on 2ff3dc4 (audit-5 and audit-6 fixes; earlier starts were flat when stopped).

| Run | Notional per leg (max / avg) | OI per $ (TxFlow / Lighter) | Volume per leg | Funding net | Fees + legging | Trims (taker) | Trim cost | Worst liquidation distance (tx / hl) | Hours held | Activity-floor trades / shortfalls |
|---|---|---|---|---|---|---|---|---|---|---|
| 5x | | | | | | | | | | |
| 10x | | | | | | | | | | |
| 20x | | | | | | | | | | |
| 10x + floor | | | | | | | | | | |

Commands: `python -m lbot.dn report logs\dn-paper-rh-10x`, `tools\dn_carry.py logs\bot-dn-paper-rh-10x.log
--config config.dn-rh-10x.yaml`, `tools\dn_points.py logs\dn-paper-rh-10x`.
