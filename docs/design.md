# lbot design (short)

A genuine two-sided market maker for Lighter perps. It rests post-only quotes that anyone can hit, carries
real inventory risk, prices off an external reference, and earns (or loses) the spread. Points on
Lighter-on-Robinhood are incidental: nothing in the bot targets volume or a points metric.

## 1. Venue and markets

| Item | Choice | Why |
|---|---|---|
| Live venue | **Lighter on Robinhood Chain** (`env: rh`, chain 466324, USDG) | The only live points program is there. It is a separate exchange from Lighter mainnet: own accounts, keys, market ids |
| Test venues | `testnet` (chain 300) first; `rh_testnet` if its funds exist | Same code path; market ids differ, read from `orderBookDetails` at start |
| Markets | BTC, ETH, SOL perps | Deepest books on RH (BTC $77M/day, ETH $47M, SOL $5.6M on 23 Oct). LIT is too thin (brief s.6) |
| Account tier | **Standard** (0 / 0 fees) | One budget of **60 REST requests/min** for everything, incl. sendTx. RH Standard has a 200 ms maker delay, 200 ms cancel, 300 ms taker |
| Env guard | URL, chain id and sentinel market ids travel together (`envs.py`); `LIGHTER_ENV` in `.env` must equal `env:` | RH testnet and testnet share chain id 300: the market ids tell them apart |

## 2. Reference price ("fair")

* **Binance USDT-perp bookTicker** is the price; **Hyperliquid bbo** only cross-checks it (and takes over if Binance goes silent).
* `fair = binance_mid x basis`, where `basis` is an EMA (tau 120 s) of `lighter_mid / binance_mid`. A flat market gives
  fair = Lighter mid; a fast Binance move moves fair before Lighter's book catches up.
* Lead-lag study (15 min, 100 ms grid, 23 Oct 22:17-22:32): Binance leads Lighter-RH by about 100-300 ms
  (corr of 100 ms returns: 0.48 at lag 0, 0.31 at +100 ms, 0.21 at +200 ms, vs 0.19/0.10 the other way). After a
  >2 bps 1-second Binance move, Lighter moves 0.18x (BTC) / 0.22x (ETH) of it in the next second. Hyperliquid's bbo
  stream is too slow at this scale (best lag -0.6 to -0.9 s), so it is not used to price. The lead is about the size
  of our own cancel latency: it helps, it does not make us fast.

## 3. Quotes

| Parameter | Default | Note |
|---|---|---|
| Levels | 1 bid + 1 ask per market | Size = what we are willing to trade; no layering |
| Order type | Post-only (ALO), expiry 15 min | Expiry is the dead-man switch if the bot dies; never takes liquidity to open risk |
| Half-spread | see section 10 (chosen from paper run 2) | Scaled x1.0 BTC, x1.1 ETH, x1.4 SOL |
| Size | $80 per side | Min order ~$16 (BTC 0.0002) |
| Repricing | Asymmetric: follow fair at once when it moves 0.4 half-spreads (>= 0.8 bps) TOWARD the quote; only after a full half-spread (>= 3 bps) AWAY | Saves the request budget for moves that cost money |
| Min rest | 2 s between modifies of one order (except an order that fair has run into) | No churn |
| Batching | All markets' changes in one `sendTxBatch`, routine batches at most every 2 s | Every transaction in a batch spends one unit of the 60/min budget (`limits.count: tx`, conservative until testnet shows a batch counts once); 12 units held back for cancels |

## 4. Inventory and skew

* Reservation price moves against the position by up to `skew_bps` (5 bps) at the per-market cap, so the reducing
  side fills sooner. The adding side shrinks above 50% of the cap and stops at the cap; an adding order is never larger
  than the room left under the per-market cap and the gross cap (worst case: every resting order filled).
* Above 90% of the cap a **reduce-only IOC** cuts the position to 50%. Our own quotes on the side it would hit are
  cancelled first and the IOC waits until none is left (so it can never trade with us).

## 5. Adverse-selection controls (paper run 1 showed this is where the money goes)

| Control | Trigger | Action |
|---|---|---|
| Slow pull | Binance moved >= 4 bps in 1 s | Pull the threatened side for 3 s |
| Fast pull (`fast_move_bps`) | Binance moved >= 1 bp in 0.3 s | Pull the threatened side for 1.5 s |
| Tape-flow guard (`flow_k`) | Signed Lighter taker flow in 1 s >= 3x its recent typical size (and >= $1.5k) | Pull the side the flow runs into for 2 s |
| Post-fill widening (`post_fill_bps`) | A fill on one side | That side 3 bps wider for 5 s (fills come in runs) |

## 6. Hedge: no

| | No hedge (chosen) | Hedge on Hyperliquid |
|---|---|---|
| Cost per $1M of Lighter volume | 0 extra | Taker hedge 4.5 bps = **$450**; maker hedge 1.5 bps = $150 plus leg risk (brief s.5) |
| Edge available to pay for it | Paper: the spread captured after adverse selection is about 0 or negative (section 9) | Same edge; the hedge cost comes on top |
| Capital | All $500 on Lighter | Split across two venues: half the inventory capacity each |
| Other | | Second account and fund transfers; Hyperliquid is on MAS's investor alert list |

Inventory risk is bounded instead: $200 per market, $400 gross. A 3% move against the full $400 is $12, inside the
$15 daily stop.

## 7. Risk limits (pilot: $500)

| Limit | Value | Where |
|---|---|---|
| Leverage | 2x set on the exchange; config refuses > 3x | `risk.leverage_cap`, `config.validate` |
| Gross exposure (worst case, all resting orders filled) | $400 (0.8x of $500) | `risk.max_gross_usd` |
| Per-market net position | $200 | `risk.max_inventory_usd` |
| Per order | $150 | `risk.max_order_usd` |
| Daily loss | $15 (3%), from the first equity seen that UTC day incl. open P&L; start equity AND the halt are persisted per account across restarts | `risk.daily_loss_usd` |
| Liquidation distance | >= 20% or no new risk | `risk.min_liq_distance_pct` |
| Price sanity | Post-only order >= 60 bps from fair is refused; IOC limit <= 10 bps through the mark | `risk.max_dev_bps`, `unwind.max_slippage_bps` |

Every create/modify must pass `RiskManager.approve()`; exchanges accept only the `Approved` objects it mints. An order
that does not raise worst-case exposure (a reducing quote) is always allowed, so an over-cap account can still quote its
way down.

## 8. Kill conditions

| Condition | Response |
|---|---|
| `STOP` file present | Hard stop: cancel everything (native cancel-all; per-order cancels at once if it is rejected, or 4 s later for anything still alive), place nothing, not even exits |
| Approval older than 2 s at send time, or a halt that began after approval | The create/modify is dropped at the adapter's last check (cancels always go) |
| Day-state file unreadable | Pause until a human checks P&L and types `resume` |
| Console `kill` | Same as STOP until `resume` |
| Daily loss reached | Halt, cancel, flatten with reduce-only IOC; `resume` and restarts do not clear it; clears at 00:00 UTC |
| Reference stale (> 3 s) / sources disagree (> 12 bps) / reference vs Lighter mid > 30 bps / basis not warm | Pull that market's quotes; resume 3 s after it clears |
| Lighter book stale (> 5 s), crossed, or spread > 25 bps | Pull that market |
| Liquidation distance < 20% | No new risk on that market |
| 3 rate-limit answers (429/405/23000) in 10 min | Halt until `resume`; every 429 backs off 60 s |
| Error 52002 (Standard trading limit) | Halt new quotes; reduce-only exits allowed |
| Account WebSocket down (no answer to a ping within 60 s) or REST reconcile > 2 min old | Pull all quotes |
| A send with no answer in 10 s, or HTTP 5xx | Outcome unknown: the order stays pending, the nonce is re-read, reconcile settles it |
| Clock > 20 s off the exchange's | Refuse to start (order expiries would be wrong) |
| 5 consecutive engine errors | Pause |
| Volatility guard (`lbot/volguard.py`, docs/volatility.md): FOMC/CPI/NFP/election blackouts, US-open windows, 1-minute range/move filter | Pull that market's quotes and refuse new risk, keeping one post-only reduce-only order on the reducing side; never closes a position. All three modes are OFF by default (no measured gain; the live filter journals shadow trips); a paper A/B over 3-10 Nov decides |

## 9. Points terms: how the bot stays inside them

| Term (Lighter-on-Robinhood points, 10 Aug 2026) | How |
|---|---|
| Wash trading, self-trading | One account. Gate refuses any order that could cross our own resting order (incl. cancelling ones); IOC unwinds wait until no own opposite order exists; self-trade mode "expire taker" as a second net |
| "Artificially inflating volume or liquidity" | No volume target anywhere. Quotes are real size at real prices and are only moved when fair moves; no timer churn |
| Multiple accounts | One account, one API key, one process (named mutex). No sub-accounts |
| Spoofing / layering | One order per side, sized to be filled; pulls only on measured risk (reference move, tape flow) |
| "Bots ... to manipulate Program metrics" / "primarily intended to farm points" | The bot does not read or optimise points. It would run the same with no points program. Evidence of intent: P&L-driven parameters, documented here |
| Eligibility | Lighter's points terms list Singapore as restricted; Jenson holds Lighter support's written reply (23 Oct 2026) saying he is eligible. Keep that reply; never use a VPN |

## 10. Paper results and chosen defaults

Paper run 2 (25 Oct, 3.00 h, RH mainnet public data, 11 variants side by side; full tables in docs/report.md §2):

| Width / controls | Fills per h | $ volume/day | P&L/day ($500) | Verdict |
|---|---|---|---|---|
| 2-3 bps, any controls | 47-121 | 85k-252k | -9 to -17 | Adverse selection plus inventory drift: too expensive |
| 5 bps, no controls | 15 | 30k | -3.7 | Close |
| **5 bps, fast pull + flow guard + post-fill widening, 1 s batches** | 10 | 20k | **-2.9** | **Chosen**: least loss with real volume; positive mark-outs (+0.5 bps) |
| 8 bps | 1 | 2k | noise | Barely trades |

Chosen defaults are in `config.example.yaml`:
- `half_spread_bps: 5.0`, `fast_move_bps: 1.0`, `flow_k: 3.0`, `post_fill_bps: 3.0` for `post_fill_s: 5.0`;
- `min_batch_gap_s: 1.0`;
- $80 quotes;
- risk limits as in §7.

None of the settings was profitable on paper. Expect a small loss per day, and treat any points as the return. Re-tune only on live data.

## 11. Paper fill model (and how it can be wrong)

Fills come only from real trades on the live RH tape. An order rests `maker delay + 100 ms` after sending, is cancelled
`cancel delay + 100 ms` after the cancel (trades in between still fill it), joins the back of the queue at its price
(queue only shrinks with real trades or a shrinking level), and is filled completely by any trade through its price.
Biases: queue position is unknown (pessimistic for joins, optimistic when others cancel ahead); our own orders would
change other participants' behaviour (ignored); WS receive time is used for both trades and our latency; no funding.

## 12. TxFlow (second venue, same core)

| Item | TxFlow | Lighter |
|---|---|---|
| Orders | Post-only `Alo`, `Ioc` for reduce-only exits; margin `cross` sent explicitly | Post-only / IOC via the SDK signer |
| Signing | EIP-712 + MessagePack agent key (`txflow_signer.py`, checked against the docs' vectors); nonces are ms timestamps | Lighter SDK signer, sequential nonces |
| Order expiry | **None on perps** (no dead-man switch). Startup cancels orphans; a halt re-reads the venue every 5 s; `stop()` sweeps the venue | 15 min expiry |
| Cancel-all | One cancel action listing every order, by oid when known; per-order fallback | Native immediate cancel-all |
| Acknowledgement | "Accepted by consensus", not executed. Orders stay pending until `orderUpdates`, and the old price is counted until a modify is confirmed | Sequencer answer plus account WebSocket |
| Modify | `modify2` keeps queue priority and takes the TOTAL size. A modify that would land at the touch is sent as a cancel (post-only re-check undocumented) | modify by client index |
| Fees (VIP0) | Maker 1.5 bps, taker 4.5 bps. Minimum edge is raised to maker fee + 0.5 bps | Standard 0/0 |
| Rate limit | 10 /exchange per second per IP (we keep to 8/s); a 429 means retry after `Retry-After` | 60 requests/min (Standard), 60 s ban on 429 |
| Live gate | `live: true` + `--live` + `txflow.bot_permission_confirmed` + `txflow.permission_reference` (Terms 3.1(l)) | `live: true` + `--live` |
| One account | Refuses to start while the delta-neutral bot (also TxFlow) runs; orphan sweeps would fight | - |
