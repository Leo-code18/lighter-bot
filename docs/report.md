# lbot report (25 Oct 2026): paper results, TxFlow vs Lighter-RH, audits, risks, go-live checklist

Nothing in this build has ever sent a live order. Paper runs read public data only.

## 0. Bottom line

| Question | Answer |
|---|---|
| Does the bot make money on paper? | **No.** Every width from 2 to 5 bps lost money on Lighter-RH over 3 h. Chosen setting: about **-$3/day** at $500, $20k volume/day. 3 bps: -$9 to -$17/day, $85-130k volume/day. 8 bps barely trades. |
| Where does the money go? | Inventory drift and adverse selection. The spread captured at fill (1.6-4 bps) is given back within seconds (5 s mark-outs about 0 to -0.6 bps), plus inventory marked to market. |
| TxFlow vs Lighter-RH, same 2.4 h window | TxFlow fills 3-6x less: thinner flow, and SOL got no fills at all. Its 1.5 bps maker fee costs **$1.5-4/day** at our sizes; that fee figure is a points input. P&L after fees: TxFlow -$5/day vs Lighter -$6 to -$17/day at the same widths. Samples are small (3-36 fills per variant). |
| Is it safe to run? | As far as four independent audits found, yes. The Lighter adapter passed two audits. The TxFlow adapter had 17 findings (1 HIGH), all fixed. A re-verification found 11 more (none HIGH), also fixed. Every fix has a regression test. Real exchange behaviour is still unproven until testnet. |
| What next | Testnet with Jenson's keys (both venues), then the go-live checklist (§8). Live only on Jenson's decision. TxFlow live also needs TxFlow's written permission and eligibility confirmation. |

## 1. What was built

| Piece | State | Where |
|---|---|---|
| Core: engine, quoting, risk gate, paper venue, reports | Done; 363 offline tests | `lbot/` |
| Lighter adapter (testnet / RH / mainnet) | Done; audits 1 and 2 fixed and re-verified | `lbot/lighter_exchange.py`, `signer_port.py` |
| TxFlow second venue, behind the same core | Paper, signer (docs' test vectors), order adapter, selftest | `lbot/txflow_*.py` |
| Live gates | Lighter: `live: true` AND `--live`. TxFlow also needs `txflow.bot_permission_confirmed` AND `permission_reference`. Each is checked in config, App and the adapter | `config.check_live_gate`, adapters |
| Ops reused from predictions-cup-bot (copied) | Global mutex, Explorer supervisor, STOP file, console + ctl, rate limiter, journal, keep-awake | `run_bot.py`, `lbot/singleton.py` ... |
| Setup docs | Lighter testnet; TxFlow (Terms flags, two wallets, approve the agent from MetaMask) | `docs/testnet-setup.md`, `docs/txflow-setup.md`, `tools/txflow_setup.py` |

## 2. Lighter-RH paper results (RH mainnet public data, 25 Oct 16:16-19:16 SGT, 3.00 h, no gaps)

$500 capital, $80 quotes, caps of $200 per market and $400 gross, Lighter Standard fees (0/0). Fills come only from real trades through our price (design §11).

**Variant names.**
- `wN` = half-spread N bps.
- `all` = fast pull + tape-flow guard + post-fill widening.
- `g1` = routine batches every 1 s.
- `req` = a batch counts as one request, not one per transaction.

| variant | fills (per h) | $ volume/day | P&L/day $ | P&L per $1M volume $ | edge at fill bps | mark-out 1 s / 5 s / 30 s bps | max \|inventory\| $ | both sides quoted % | batches/min |
|---|---|---|---|---|---|---|---|---|---|
| w2_all_g1 | 364 (121) | 252,171 | -16.94 | -67 | 1.02 | -0.37 / -0.63 / -0.55 | 159 | 78 | 25.1 |
| w3 | 188 (63) | 129,595 | -16.23 | -125 | 1.66 | -0.23 / -0.20 / -0.19 | 163 | 95 | 16.5 |
| w3_all | 151 (50) | 107,389 | -14.38 | -134 | 1.58 | -0.36 / -0.60 / -0.39 | 160 | 80 | 21.2 |
| w3_all_g1 | 140 (47) | 96,283 | -8.97 | -93 | 2.12 | -0.21 / -0.59 / -0.34 | 176 | 80 | 22.8 |
| w3_fast_g1 | 154 (51) | 106,265 | -13.54 | -127 | 1.83 | -0.17 / -0.24 / -0.58 | 161 | 90 | 18.0 |
| w3_flow_g1 | 183 (61) | 127,676 | -9.42 | -74 | 1.95 | -0.13 / -0.27 / -0.44 | 164 | 83 | 22.7 |
| w3_pf_g1 | 192 (64) | 131,851 | -11.70 | -89 | 1.86 | -0.10 / -0.05 / -0.29 | 172 | 96 | 17.7 |
| w3_req | 152 (51) | 105,554 | -10.61 | -101 | 1.83 | -0.10 / -0.14 / -0.37 | 174 | 82 | 23.6 |
| w5 | 44 (15) | 29,631 | -3.65 | -123 | 3.69 | -0.08 / -0.08 / -0.45 | 159 | 98 | 6.3 |
| **w5_all_g1 (chosen)** | 29 (10) | 20,097 | **-2.94** | -146 | 4.31 | +0.55 / +0.50 / +0.49 | 174 | 87 | 16.3 |
| w8_all_g1 | 3 (1) | 2,043 | +4.01 | n/a (3 fills) | 8.12 | -2.49 / +0.03 / -0.80 | 80 | 87 | 14.5 |

**Inventory swings (USD, min / max over the run).**

| variant | BTC | ETH | SOL |
|---|---|---|---|
| w3 | -132 / +136 | -134 / +163 | -135 / +128 |
| w3_all_g1 | -123 / +84 | -176 / +119 | -154 / +171 |
| w5 | -63 / +159 | -100 / +128 | -106 / +80 |
| w5_all_g1 | -27 / +79 | -66 / +174 | -130 / +146 |

**Budget counting (Lighter Standard: 60 requests/min for everything).**

| | w3_all_g1 (each transaction counts) | w3_req (a batch counts once) |
|---|---|---|
| Rounds deferred for budget | 3,469 | 2,336 |
| Fills / P&L per day | 140 / -$8.97 | 152 / -$10.61 |

Counting per batch buys about a third fewer deferrals, and no better P&L. The bot keeps the conservative per-transaction count until Lighter confirms how batches count.

**Other runs.**
- Testnet-data run (16:16-18:28, 2 variants): it never quoted. The testnet books were stale and wider than 25 bps, and testnet prices did not match Binance, so the guards pulled every quote, as designed. Testnet flow is synthetic either way; it says nothing about live.
- Friday's run 1: lost 1.5-4 bps per fill (with a risk-gate bug, since fixed).
- Run 2b: ruined by the laptop sleeping.

Both are archived under `logs/archive/`.

## 3. TxFlow vs Lighter-RH (BTC, ETH, SOL; the same 2.39 h, 25 Oct 16:53-19:16 SGT)

TxFlow paper charges TxFlow's VIP0 fees: maker 1.5 bps, taker 4.5 bps. The engine raises TxFlow's minimum edge to maker fee + 0.5 bps. Lighter Standard is 0/0. Same variants and the same $500 limits. Table from `tools/venue_compare.py`.

| variant | venue | fills | $ volume/day | fees $/day (points input) | P&L after fees $/day | P&L before fees $/day | modifies/min |
|---|---|---|---|---|---|---|---|
| w3 | Lighter-RH | 136 | 117,141 | 0.00 | -16.77 | -16.77 | 20 |
| w3 | TxFlow | 34 | 27,965 | 4.19 | -4.77 | -0.58 | 89 |
| w5 | Lighter-RH | 32 | 26,655 | 0.00 | -6.10 | -6.10 | 7 |
| w5 | TxFlow | 11 | 9,748 | 1.46 | -5.13 | -3.67 | 19 |
| w3_all_g1 | Lighter-RH | 100 | 85,414 | 0.00 | -10.62 | -10.62 | 14 |
| w3_all_g1 | TxFlow | 16 | 12,859 | 1.93 | +1.94 | +3.87 | 55 |
| w5_all_g1 | Lighter-RH | 18 | 15,533 | 0.00 | -0.11 | -0.11 | 4 |
| w5_all_g1 | TxFlow | 3 | 2,589 | 0.39 | +5.43 | +5.82 | 7 |
| w8_all_g1 | Lighter-RH | 2 | 1,772 | 0.00 | +4.64 | +4.64 | 1 |
| w8_all_g1 | TxFlow | 0 | 0 | 0.00 | 0.00 | 0.00 | 1 |

**Per market, w3 (the variant with the most fills).**

| market | venue | fills | $ volume/day | fees $/day | P&L after fees $/day |
|---|---|---|---|---|---|
| BTC | Lighter-RH | 48 | 40,461 | 0.00 | -2.07 |
| BTC | TxFlow | 9 | 7,622 | 1.14 | -1.22 |
| ETH | Lighter-RH | 64 | 55,015 | 0.00 | -7.89 |
| ETH | TxFlow | 25 | 20,343 | 3.05 | -3.57 |
| SOL | Lighter-RH | 24 | 21,665 | 0.00 | -6.73 |
| SOL | TxFlow | 0 | 0 | 0.00 | 0.00 |

**Reading.**
- TxFlow gives 4-6x less volume at the same width. SOL did not fill once in 2.4 h, though it was quoted on both sides about 98% of the time.
- Results with fewer than about 30 fills are noise; the positive TxFlow rows have 3 and 16 fills.
- TxFlow's modify traffic is high at 3 bps (89/min). The 2 bps minimum edge leaves little room, so quotes are repriced often. Use 5 bps on TxFlow, about 19/min.
- Points input: at these sizes TxFlow fees are about $0.4-4/day. Scaling size scales fees and risk together.

## 4. Independent audits (fresh-context Sonnet, read-only)

| Audit | Scope | Findings | State |
|---|---|---|---|
| [audit-1](audit-1.md) | Core and Lighter adapter (4597f10) | 3 HIGH, 6 MED, 1 LOW group, 4 plausible | Fixed (82ee24c); confirmed by audit 2 |
| [audit-2](audit-2.md) | Re-check of audit 1, plus new findings (82ee24c) | 1 HIGH (rebase could clear the loss halt), 8 more | Fixed (62dfebe); repro scripts re-run on the current code on 25 Oct |
| [audit-txflow](audit-txflow.md) | TxFlow adapter, signer, feed, selftest (7d1b6fc) | 1 HIGH (429 handling blocked the kill path), 9 MED (3 need testnet), 7 LOW | Fixed (1f7abd6, 2ecbdcd), one regression test each. Mutation check: 14 of 14 mutants caught. Re-verification: 14 FIXED, 3 PARTIAL, 11 new (2 MED, 9 LOW; none HIGH); all fixed with tests; invariants confirmed |

The six required invariants, as the audits verified them:
- **No order without risk checks:** only `RiskManager` mints `Approved`, and adapters check the mint token.
- **No self-cross:** the gate counts pending, cancelling and unconfirmed-modify prices.
- **No live orders without both flags:** the gate sits in config, App and the adapter. TxFlow live also needs the written-permission flag and its reference.
- **STOP halts and cancels:** Lighter uses native cancel-all, then per-order cancels. TxFlow uses a cancel list, per-order fallback, a re-read every 5 s while halted, and a final venue sweep.
- **Daily loss limit enforced:** the halt is persisted; `resume` and `rebase` cannot clear it; quotes are pulled if equity goes stale.
- **Secrets never logged:** keys stay in signer objects, the log, journal and console filter covers both letter cases, and a static test checks it.

## 4b. Volatility guard (added 25 Oct, details in [volatility.md](volatility.md))

| Mode | History (6 months, Binance 1m) | Replay of these paper runs | Default |
|---|---|---|---|
| Event blackouts (FOMC -30/+90, CPI and NFP ±30, election night) | Vol 1.4-2.5x; largest 1-min moves 40-95 bps; 1.4-1.8% of volume | No event in the runs | OFF until the 3-10 Nov A/B (rule fixed in advance) |
| US-open / US-data windows | 1.4-1.9x vol, 7-12% of volume | Not in the runs | OFF |
| Live 1-min filter (p99.9 per coin) | - | At p99: no evidence either way (interval spans 0); at p99.9: never fired | OFF, shadow ON (trips journaled) |
| Pair advice (lower leverage, tighter ADL before events) | - | Costs no volume | ON, applied by the pair bot |

## 4c. LIT (added 26 Oct, details in [lit.md](lit.md))

| Market | Best paper P&L/day ($500) | Verdict |
|---|---|---|
| Lighter LIT/USDC spot, Premium fees | +$21 to +$70 (3-8 bps) over 6 h, but nearly all in one 3.5 h regime with two sell-only counterparties; the last 2.5 h about flat | Partly believable, unproven (audited); about $400 LIT exposure; 12-day paper run with a capped fill model running to 7 Nov |
| Lighter LIT perp (mainnet, RH) | negative except noise-sized samples | No |
| LPP rewards on LIT/USDC | +$0.3-0.8/day at $80 quotes | Too small to matter at this size |

## 5. Risks

| # | Risk | Size | Mitigation in the bot | What is left |
|---|---|---|---|---|
| R1 | Adverse selection: fills are followed by moves against us | Paper: about 0 to -4 bps per fill on Lighter-RH, depending on width and controls | Binance-led fair, fast pull, tape-flow guard, post-fill widening, asymmetric repricing | Paper P&L is near zero or negative after it. Expect small losses, not income |
| R2 | Inventory gap move | $400 gross worst case; a 3% move is $12 | Caps of $200 per market and $400 gross; skew; reduce-only IOC at 90% of cap | A gap above about 4% on full inventory costs more than the $15 daily stop (the stop acts after the fact) |
| R3 | Paper fill model is optimistic or pessimistic | Unknown until testnet and live | Queue position, latency, trade-through rule (design §11) | The testnet book is synthetic; the first live week is the real measurement |
| R4 | Lighter Standard-tier limits | 60 req/min shared; error 52002 (undocumented "Standard trading limit") | Per-transaction budget, a reserve for cancels, 52002 is fatal (reduce-only allowed) | Ask Lighter what triggers 52002 |
| R5 | TxFlow eligibility | Terms 1.3 list Singapore; "no exceptions" | Bot refuses live without the permission flag and reference | Needs TxFlow's written confirmation for Jenson's residence, and written bot permission (3.1(l)) |
| R6 | TxFlow has no order expiry and no dead-man switch on perps | Quotes stay up if the bot or PC dies (up to $80 a side per market) | Supervisor restarts; startup cancels every orphan; STOP cancels | A dead PC leaves orders until Jenson cancels them in the app |
| R7 | TxFlow acknowledges actions at consensus, not execution | A place can still be rejected (post-only cross) | Orders stay `pending` until orderUpdates; reconcile drops ghosts after 30 s | One side may be unquoted for up to 30 s if orderUpdates is lost |
| R8 | Two bots on one TxFlow account | They would cancel each other's orders and adopt positions | Startup and reconcile cancel orphans | Rule: one bot per TxFlow account (the delta-neutral bot needs its own) |
| R9 | Key leak | Lighter API key can trade and withdraw to Jenson's own address; TxFlow agent can only trade | Keys only in `.env`, masked reprs, log filter, static test | Rotate keys after any doubt; TxFlow: Revoke on the setup page |
| R10 | Points disqualification | Loss of points, not money | One account, post-only, one order per side, no volume target, no self-trades | Modify rate on TxFlow is high at 3 bps width (about 100/min); prefer 5 bps |

## 6. Skipped (on purpose or for lack of access)

| Item | Why | Who/when |
|---|---|---|
| Any live order (Lighter-RH or TxFlow) | Not allowed for this build | Jenson, after the checklist |
| Testnet runs with real keys (Lighter and TxFlow) | Needs Jenson's accounts and keys | Jenson: docs/testnet-setup.md, docs/txflow-setup.md |
| Hedging on Hyperliquid | Costs more than the paper edge (design §6) | Revisit if paper or live edge > 2 bps per fill |
| Volume-tier fee optimisation | Not a goal (points terms) | - |
| Multi-level quoting | One level per side keeps the terms simple | - |
| Funding in paper P&L | Small at these holding times; not modelled | Live P&L includes it |

## 7. Weak spots

| Item | Why it is weak | Check |
|---|---|---|
| Fill model | Queue position and other traders' reactions are guessed | Compare live fill rate with paper in week 1 |
| TxFlow paper volume | TxFlow books were thin in this window (few fills); sample is small | Longer paper run before choosing TxFlow widths |
| TxFlow behaviour never seen live | orderUpdates/trades/clearinghouseState formats are from the docs only | `selftest` on TxFlow testnet, then 1 h testnet run |
| Lighter batch counting | Unknown whether a 12-tx batch counts as 1 or 12 requests | Testnet: watch for 429s at `limits.count: request` |
| Reference = Binance | A Binance outage pulls quotes (Hyperliquid takes over only when Binance is silent) | Accepted |
| Single machine | Laptop sleep, network loss, Windows updates | Keep-awake; supervisor; on TxFlow check the app after any outage |

## 8. Go-live checklist (Jenson does every step; the bot never goes live by itself)

### 8a. Lighter on Robinhood (`env: rh`), $500 pilot

| # | Step | Done when |
|---|---|---|
| 1 | Testnet account and API key per docs/testnet-setup.md; `.env` with `LIGHTER_ENV=testnet` | `python -m lbot check` shows env testnet |
| 2 | `python -m lbot selftest` on testnet | All required checks PASS (post-only rests, modify price, modify size is total, cancel, crossing post-only refused, cancel-all) |
| 3 | 24 h testnet run via `lbot-testnet.lnk` | No halts except intended; STOP test cancels everything within 5 s; `ctl kill` / `resume` / `flatten` work |
| 4 | Ask Lighter support: what triggers error 52002; does a sendTxBatch of N count as 1 or N requests | Answers saved; set `limits.count` accordingly |
| 5 | Keep Lighter support's written eligibility reply (23 Oct 2026) | File saved |
| 6 | RH account: deposit **$500 USDG**; new API key (index 5) for RH; `.env`: `LIGHTER_ENV=rh` and the RH key | `python -m lbot check` with the live config shows env rh |
| 7 | Live config: `env: rh`, `mode: live`, `live: true`, `capital_usd: 500`, the quote settings of `config.example.yaml` (w5_all_g1, §2), risk limits as design §7 | Reviewed line by line |
| 8 | Start `lbot-live.lnk` (passes `--live`) through Explorer; watch the first hour | Quotes both sides; `ctl status` equity matches the app |
| 9 | Day 1 to 7: daily check of P&L, fills, fees, mark-outs vs paper | Stop (STOP file) if 3 consecutive losing days or a single day at the $15 stop |
| 10 | Scale beyond $500 only after a positive week and a written review | - |

### 8b. TxFlow (`env: txflow`), only after 8a runs cleanly

| # | Step | Done when |
|---|---|---|
| 1 | Written confirmation from TxFlow that Jenson is eligible from his residence (Terms 1.3 lists Singapore) | Email saved |
| 2 | Written permission to run this market-making bot (Terms 3.1(l)) | Email saved; its sender, date and subject go into `txflow.permission_reference` |
| 3 | Access code (Discord) and `/exchange` whitelisting (txflow.com/apply) | `accountStatus` eligible on mainnet |
| 4 | Testnet per docs/txflow-setup.md: main and agent wallets, faucet, approve agent | Setup page: `agentOwner` = main account |
| 5 | `python -m lbot --config config.txflow-testnet.yaml selftest` | All 6 checks PASS |
| 6 | 24 h TxFlow testnet run (`lbot-testnet-config.txflow-testnet.lnk`) | No unknown-outcome storms, no ghost orders, STOP clears the book |
| 7 | Mainnet: new main and agent pair (never reuse testnet keys), deposit $500 USDC, approve agent with the setup tool (REAL MONEY banner) | `agentOwner` = main account |
| 8 | Live config: `env: txflow`, `mode: live`, `live: true`, `txflow.bot_permission_confirmed: true`, `txflow.permission_reference: "<email ref>"`, `capital_usd: 500`, half-spread 5 bps class, `limits.requests_per_min: 300` | The bot starts; journal `start` line shows the permission reference |
| 9 | Not at the same time as another bot on the same TxFlow account | Delta-neutral bot uses a different account or is stopped |
| 10 | After any crash or PC sleep: open the TxFlow app and check for resting orders (no order expiry on TxFlow) | Habit |
