# Real-cash readiness audit, 6 Nov 2026

**Verdict: no bot is ready for real money, none is worth it today, and no pilot is justified.**

Not financial advice: Claude is not a licensed advisor. This is a technical read of this repo's code and paper data
against running costs. Any money decision is Jenson's.

How it was done:
- 28 agents: 6 bot dossiers, each checked by a numbers verifier and a risk red team; ops, rewards and eligibility
  lanes; a synthesis, a completeness critic, 4 follow-up lanes (benchmark costs, dYdX adapter scope, host cost,
  Lighter account model) and a final synthesis.
- Read-only throughout: no orders, no process, STOP or `.env` changes. Workflow run `wf_2d9c3619-f14`.
- Evidence: [research/audit-2026-11-06/](../research/audit-2026-11-06/) holds the verifier scripts and outputs.
  `result.json` there is every lane's full return.

| Bot | Ready | Worth | Measured | Net $/month (1) | Top blocker |
|---|---|---|---|---|---|
| XMR pair (dYdX short, Lighter long) | No | Marginal | Paper +$10 over 7.9 awake days. Continuous-hold equivalent about $1.22/day. Backtest +$30/month | -$22 (Windows host) to +$10 (Linux host, after a port). Negative without the backtest's top 3 trades | No dYdX order code (1,500-3,000 lines, 2-4 audits). Needs an always-on host |
| LIT/USDC spot MM | No | Marginal; decided 7 Nov 23:15 SGT | Best of 5 variants +$1.76/day since 28 Oct, 95% CI -$2.7 to +$6.6. The planned w3 and w5 lose | +$7 to +$39 at the point estimate. Negative at the CI's lower bound on any host | No live spot code. Edge not established |
| Carry by hand (Lighter ETH) | Pilot-only | No | Funding 5-7%/yr vs Aave USDC 3.8-4.4% | -$2 to +$1 over Aave | Earns about what a stable deposit pays. ADL tail risk |
| Trend (BTC/ETH/SOL) | No | No | Backtest Sharpe CI includes 0; -1%/month over the last 13 months. Paper dead since 29 Oct | $0-15 before a host, which it cannot pay for | No live code, no edge |
| RH perp MM | No | No | Every sample at or below 0 (-$3 to -$16/day) | -$90 to $0 before a host | No edge. Flatten bug. Never on testnet |
| DN points pair (TxFlow + Lighter-RH) | No | No | 0 of 10 configs positive before points | -$8 to -$29 per $500, plus speculative points | Loses before points. Points value unpublished |
| TxFlow MM | No | No | -2.17 bps per fill after the fee (CI below 0) | -$20 to -$185 before a host | Negative edge |

(1) After an always-on host where the bot needs one, and after the Aave USDC benchmark where the audit priced it.
Tax is not included.

## Headline

No bot is ready for real cash, and no pilot is justified today. Only three things run in paper now: the XMR pair, the LIT/USDC spot MM, and the carry monitor (the trend paper run died on 29 Oct 23:32 SGT). None of them has live order code. The best evidence is the XMR premium pair, at about +$1.22/day live-equivalent (paper position size, settled venue funding, modelled exit), roughly $37/month, against a backtest of +$30/month on $1,534. That clears a 3.8-4.4% Aave benchmark (about $5/month). But it needs a dYdX order adapter that does not exist, plus an always-on host costing $12/month (Linux, after a code port) to $44/month (Windows). The host takes the central net to about -$22 to +$10/month. The hand-placed Lighter ETH carry, the earlier pilot candidate, earns about what Aave pays at current funding: a 4-week $500 test is about -$2 against Aave. That makes it a mechanics test, not an edge. LIT spot's +$53/month paper estimate has a confidence interval that spans zero, and it gets decided when that run ends (7 Nov 23:15 SGT). The RH perp MM, the TxFlow MM and the TxFlow + Lighter-RH points pair lose money in every sample.

## Ranking

1. xmr-premium. Its measured edge is the strongest of any candidate and clears the stable-yield benchmark: paper funding matches settled venue funding; about +$1.22/day live-equivalent (~$37/month); backtest +$30/month; daily funding CI $1.00-2.48. But it cannot trade: there is no dYdX adapter (1,500-3,000 lines, 2-4 audits). After an always-on host and the Aave benchmark, the central net is about -$22 (Windows) to +$10 (Linux, after a port) per month. Edge is FRAGILE: about +$13/month without the top 3 trades, and own-order impact is unmeasured. Strategy marginal; build deferred.

2. carry (Lighter ETH spot + short perp, by hand). Closest to deployable: no code to build, tiny trading cost (3.8 bps round trip), real positive funding. But at current funding its excess over Aave is about -$2 to +$1/month, and the tail (ADL, Stage 0 parameter change, venue failure) dwarfs that. It is close to deployable, not to deserving money. Extended BTC clears the benchmark by about $4-8/month on $2k but is blocked by unread terms.

3. lighter-mm LIT/USDC spot. Positive paper point estimate (+$1.76/day after 28 Oct, about $53/month), but the CI includes 0. The variant was picked from 5, and w3/w5 (no guards) are negative. It is latency-sensitive, carries about $400 of unhedged LIT, and has no live spot path. The run ending 7 Nov 23:15 SGT decides whether it moves up or drops out.

4. trend. The 58-month backtest is positive but statistically indistinguishable from zero. It is negative over the last 13 months and trails always-long. It cannot pay for a host, there is no live code, and the paper run is dead.

5. lighter-mm RH perps. Live code exists, but every sample is at or below zero, the kill path is defective, and it has never touched testnet.

6. dn-points-pair. 0 of 10 configs were positive before points. Its value depends on unpublished points and token terms on venues whose restricted lists name Singapore.

7. txflow-mm. Negative after the 1.5 bps maker fee (pooled -2.17 bps/fill, CI below 0, small and correlated sample on an older fill model). Never on testnet; no written bot permission; Terms 1.3 name Singapore.

## Per bot

### xmr-premium (short XMR perp dYdX v4 / long XMR Lighter mainnet; config.dn-xmr.yaml)

**Ready:** not-ready · **Worth:** marginal · **Confidence:** medium

**Measured edge**

PAPER, runs 3-6, 27 Oct 21:27 to 6 Nov 16:45 SGT. 190.2 awake h (7.93 d) of 235.3 h wall clock, 4 entries, 36 fills (not 46). Source: logs/dn-paper-xmr/dn-*.jsonl.
- Equity, marked to market: +$8.85 at 16:45, +$9.50 at 17:00, about +$10.75 at 17:40 (logs/dn-paper-xmr/summary.md shows run-6 epoch +$0.02). The MTM moves $1-2 an hour.
- Funding: +$17.37 (dYdX +24.08, Lighter -6.71), booked at polled rates. This matches settled venue funding to within $0.06.
- Entry costs: $10.67, of which $9.26 came from forced re-entries after sleeps. That part is a paper artifact: live keeps a state file and adopts open positions (lbot/dn_app.py:280-281, 556-575).
- After a modelled $3.46 exit: +$0.68 per awake day.
- Live-equivalent for a continuous hold: +$1.22/day, about $37/month. This is a verifier computation, not a README figure: settled dYdX + Lighter funding on 1.68 XMR over 236 h = +$18.11, minus mean paper entry $2.67, minus exit $3.46 (research/audit-2026-11-06/verify-numbers-xmr-premium/fundcmp.py). It is a hybrid of market data and paper.
- Daily settled net carry, n=9 days: mean $1.74/day, 95% t-CI $1.00-2.48 (gross funding only).
- BACKTEST (backtest-data/xmr-premium-2026-10-27/README.md s.6 and s.9; walkforward_summary.csv): +$30/month centre (range -$10 to +$60). Walk-forward OOS +$34.3/month on 14 trades. +$12.8/month without the top 3 trades, which carry 62.5% of profit.
- Own-order impact: up to -$0.73/day, from 6 dYdX book snapshots over 50 min (impact_own_order.csv). Refill speed has never been measured. This alone could erase the after-exit paper margin.
- Excluded from the totals above: runs 1-2 (pre-audit-9 code), -$0.94.

**Expected $/month**

Planned size: $1,000 a leg at 1.5x, $1,534 collateral (config.dn-xmr.yaml).
Gross, before running costs:
- +$30 (backtest centre)
- +$37 (paper/market-data live-equivalent)
- +$13 (backtest, without the top 3 trades)
Running costs:
- Stable-yield opportunity cost on $1,534: $4.89-5.58/month (Aave v3 USDC Ethereum 3.82% now, 4.37% 30-day mean; live market data, DefiLlama 6 Nov).
- Transfers (assumed, mid scenario): about $3/month.
- Mandatory always-on host: $12/month Linux 2 GB (needs a supervisor port) or $44/month Windows 4 GB.
Net:
- Backtest centre: about +$10 on Linux, about -$22 on Windows.
- Paper figure: about +$17 on Linux, about -$15 on Windows.
- Without the top 3 trades: negative on every host.
Not counted: own-order impact ($0 to -$22/month), tax (uncosted), and the dYdX 50% fee rebate (+$0.25-1.50/month; from a WebFetch summary).

**Capital at risk**

$1,534 collateral: $767 on dYdX plus $767 on Lighter mainnet, for $1,000 notional per leg.

**Worst case**

- Liquidation or wick, then reversal: -$150 to -$350 (research/recheck-top-setups.md:82, 114).
- The dYdX short liquidates at about +60.6% with no top-up.
- The rally-side collateral alert cannot fire by construction (lbot/strategies/delta_neutral.py:2342-2380; dn_config.py:186-188).
- Auto-deleverage runs only while the machine is awake, and it needs a dYdX order path that does not exist.
- The backtest's 0/324 liquidations at 1.5x assume automatic top-ups landing within 45 min. Published routes put a Lighter-to-dYdX top-up at about 38-48 min (28 min secure withdrawal plus 10-20 min Skip Go). The dYdX-to-Lighter time is unknown. A 1.5x hold with no top-up, or with a 40 h delay, was never simulated.
- Premium collapse under the exit rule actually configured (84 h EMA plus budget, never backtested), using the nearest tested variant 2: mean/max $34.68/$77.68 at -0.01 %/h and $48.14/$97.55 at -0.03 %/h. At zero spread, mean 222 h to exit (exit_collapse.csv).
- Venue or chain failure: up to $1,534.

**Top blocker**

- No dYdX order, signing or position-read code exists in any commit (lbot/dydx.py:1-4; `git log -S MsgPlaceOrder` is empty).
- The gate refuses even testnet for a dYdX leg (lbot/strategies/dn_config.py:454-456). The live eligibility check at :458-461 is dead code, and the branch returns before core.check_live_gate.
- The Lighter-mainnet hedge has no live gate rule; :476-480 admits only Lighter-RH.
- XMR cannot be testnet-checked on Lighter (its testnet has 5 markets; docs/lighter-brief.md:167).
- Build estimate (adapter-scope lane, an estimate): 1,500-3,000 lines including tests, 2-4 audit rounds. Jenson would also need to set up a dYdX account, bridge, authenticator key and make his eligibility call.
- Needs an always-on host.
- No XMR/dYdX go-live checklist exists.

### carry (same-venue long spot + short perp, placed by hand; read-only tools/carry_monitor.py)

**Ready:** pilot-only · **Worth:** not-worth · **Confidence:** medium

**Measured edge**

No position has ever existed, in paper or live. What follows is LIVE MARKET DATA on venue funding, not P&L.
- Short-perp funding since 27 Oct 05:56 UTC (243 h): Lighter ETH +6.86 %/yr, Extended BTC +11.06, Extended ETH +6.98.
- 30-day: 5.04 / 9.43 / 7.86 (logs/carry/status.json; an independent refetch matches to 3 decimals).
- BACKTEST, 6 months to 26 Oct: 6.36 / 7.92 / 6.95. Positive in every month. Every leg had negative rolling 7-day windows (worst -5.37 %/yr, Extended BTC; research/audit-2026-11-06/verify-numbers-carry/bt.py).
- Round trip, from one 26 Oct book snapshot per spot leg: 3.8 / 20.4 / 15.6 bps.
- Upside is capped near the ~10.5-11.4 %/yr baseline: only 0-0.2% of 6-month hours paid more.
- Benchmark: Aave v3 USDC 3.82% now, 4.37% 30-day mean (live market data, DefiLlama, 6 Nov). Whether that pool is the canonical market is unconfirmed.
- Break-even benchmark APY for Lighter ETH, 12-month hold on $2k: 4.45% at the 30-day carry, 5.64% at the 6-month mean (research/audit-2026-11-06/benchmark-costs/calc_out.txt; assumes $2 of transfers).

**Expected $/month**

Excess over Aave. These are expected values; $2 deposit + withdrawal assumed; tax uncosted (benchmark-costs calc_out.txt).
Lighter ETH, the planned pilot leg (docs/carry-setup.md:74):
- 4-week $500 pilot: -$1.4 to -$2.1 in total. With free transfers it is still about -$0.1 to +$0.1.
- 12-month hold, $500: about $0/month at the 30-day carry; +$0.40-0.63/month at the 6-month mean.
- 12-month hold, $2,000: +$0.13 to +$1.04/month at the 30-day carry; +$2.12 to +$3.03/month at the 6-month mean.
- Before the benchmark: $1.90 (30-day) or $2.39 (6-month) per month on $500, ceiling about $4.
Extended BTC on $2,000 (my arithmetic from verified inputs): $13.98/month before the benchmark at 9.43%, about $4-8/month over Aave, before unknown Arc deposit and withdrawal costs. It is blocked by unread Extended ToU/Spot ToU and cirBTC terms.
Needs no host.

**Capital at risk**

$500 pilot (Lighter ETH, about $455 hedged notional) up to $2,000.

**Worst case**

- Funding: the worst observed week costs about $1-1.9 on $1,818 notional.
- Price liquidation is not the realistic path: it needs ETH up about 880% at LTV 0.80 / threshold 0.90. The real loss paths are three.
- (1) ADL of the profitable short (Lighter precedent 25 Feb 2026; docs/lighter-brief.md:142) leaves the spot leg unhedged. Nothing watches the position, so with a daily UI check that can last up to about 24 h. ETH -15% then costs about -$68 at $500 or -$273 at $2k, about 36 months of expected carry.
- (2) An instant LTV or threshold change on a Stage 0 rollup with no upgrade delay.
- (3) Venue or token failure: up to 100% of capital on that venue.
- Break-even annual probability of total venue loss, against the stable yield: about 1.8%/yr. Nothing in the repo estimates Lighter's actual failure probability.

**Top blocker**

There is no income case: at current funding it earns about the stable-yield rate.
Before even a mechanics test:
- Jenson must decide which strategy gets his single Lighter mainnet account. A shared account breaks every lbot risk cap (whole-account equity, account-wide CancelAll, netted positions), and sub-account/UTA isolation is unconfirmed.
- UTA mechanics (spot as margin, negative-USDC interest, PnL settlement, liquidation_factor 0.95) have never been exercised.
- The monitor has shown ALERT since 29 Oct 15:05 UTC: 142 of the 144 rows since then, 0 OK, still ALERT at 09:05 UTC 6 Nov. It has no push notification and does not watch the position.

### lighter-mm LIT/USDC spot (Premium fees; paper-only by code)

**Ready:** not-ready · **Worth:** marginal · **Confidence:** low

**Measured edge**

PAPER, marked to mid, 300 ms latency model. The 12-day run is still live and ends 7 Nov 23:15:45 SGT.
- From logs/paper-mainnet-litspot12dlat/summary.md (212.48 active h, read 6 Nov ~17:40): w5_all_g1 +$39.11 (+$4.42/day); w5_all_g1_vg +$34.80; w8_all_g1 +$0.51; w5 -$28.87; w3 -$84.54. The brief's named variants, w3 and w5, are both negative.
- w5_all_g1 is front-loaded: +$26.9 of it came on 26-27 Oct UTC.
- After 28 Oct 13:59 SGT: +$12.7 over 173.4 h = +$1.76/day. 12 h block-bootstrap 95% CI about -$2.7 to +$6.6/day (research/audit-2026-11-06/verify-numbers-lighter-mm/out-w5g1.json).
- After that split, w5 without guards is -$6.12/day (CI -11.4 to -1.2).
- w5_all_g1 is the best of 5 variants on one tape, so winner's-curse risk applies.
- Latency sensitivity: going from 100 ms to 300 ms cut w5_all_g1 by 18% and w5 by 59%.
- Laptop-to-Lighter REST read: median 9.6 ms (5 GETs to a CloudFront edge). The order-submission path is unmeasured.
- 5 s mark-out: +2.78 bps.
- The top counterparty is 17.5% of fills; its P&L share has not been analysed.
- Excludes LPP and the price P&L of the LIT holding.

**Expected $/month**

+$53/month. This is w5_all_g1's post-28-Oct paper rate ($1.76/day x 30) on the planned $500 plus about 64 LIT (~$200) held to sell (docs/report.md s.8a; docs/lit.md s.3).
- 12 h block CI: about -$80 to +$200/month.
- Needs an always-on host: net about +$9 on a $44 Windows VPS, about +$41 on a $12 Linux VPS (after a port). At the CI lower bound it is negative on any host.
- Aave benchmark on about $700: about -$2/month.
- LPP (paper-modelled, speculative): about $6 / $9 / $35 per month at k = 0.02 / 0.05 / 0.2.
- All figures are before an unknown live latency or queue haircut and before LIT price P&L on the holding.

**Capital at risk**

$500 USDC plus about $200 of LIT. Unhedged LIT exposure up to about $400 (the holding plus the $200 inventory cap).

**Worst case**

- About -$72 on an -18% LIT day (the worst day in 6 months; docs/lit.md s.3), up to about $400 if LIT collapses.
- The 27 Dec 2026 unlock cliff adds about 3.2M LIT/week (research/setup-incentives.md s.5).
- The flatten veto (see the RH row) applies above $150.
- The process stalled 2.0-4.6 min 9 times on 6 Nov under RAM pressure, leaving quotes unmanaged; the 15-min order expiry is the only backstop.
- Venue loss on the deposit.

**Top blocker**

There is no live code path. Spot is refused outside paper (lbot/app.py:111; lbot/marketdata.py:109-111) because the adapter cannot see spot balances. The edge is also not statistically established: the CI includes 0.

### trend (long-flat vol-targeted BTC/ETH/SOL on Lighter, 1d + 4h)

**Ready:** not-ready · **Worth:** not-worth · **Confidence:** medium

**Measured edge**

BACKTEST of the exact port: fee 0, funding included (backtest-data/trend/expected-bands.json; an independent rerun matches).
- Binance, Jan 2022 to Oct 2026: 1d +1.02%/month mean (+0.75% geometric, Sharpe 0.51, MDD -27.8%); 4h +1.53% (+1.18%, 0.72, -30.6%).
- Last 24 months: +0.59% (1d) / +1.05% (4h) per month.
- Last 13 months: Binance 1d -0.92%/month, Lighter 1d -1.09%/month. About 92% of the gap to the long sample is the window, not the venue.
- Research: every Sharpe CI includes 0; deflated Sharpe 0.06-0.49 against the 0.95 needed. The author's subjective chance it is positive going forward is about 30% (research/setup-systematic.md:19, 329).
- It made less than an equally sized always-long (+0.8 vs +1.2%/month; setup-systematic.md:110-111).
- PAPER: 57.6 h, 15 fills, +$23.26 (1d) / +$0.30 (4h) marked to market. All of it is beta. The run has been dead since 29 Oct 23:32 SGT.

**Expected $/month**

On $2,000:
- 2022-26: +$15-20/month (1d, geometric to mean) and +$24-31 (4h).
- Last 24 months: +$8-12 / +$16-21.
- Last 13 months: -$18 to -$22 (1d).
Central estimate about $0-15/month; the sign is uncertain. It cannot pay for a $12-44 always-on host; whether daily bars even need one is untested. Funding is already charged in the backtest, and today's 10.5%/yr long rate adds only $1-3/month.

**Capital at risk**

$2,000, one book. The paper run used $2,000 per book on each of 1d and 4h.

**Worst case**

- Backtest MDD -27.8% / -30.6%, i.e. -$556 / -$612 on $2k.
- Worst month -10.4%. Worst day -7.85% on 10 Oct 2025, the same day as a 4.5 h Lighter outage.
- On 26 Oct 2026 the backtest book was still 14-21% below its Aug 2025 peak.
- From the last paper marks (29 Oct) to 6 Nov, BTC is -6.4%, ETH -4.5%, SOL -11.7% (one public GET).
- The code has no stop or kill rule.
- Lighter venue loss is unquantified.

**Top blocker**

There is no live order code at all (lbot/trend_paper.py:1-2), and no edge is distinguishable from zero. It is a drawdown-reduced long, not alpha. The only paper run died silently with no supervisor (run_trend.py has no respawn) and went unnoticed for 7+ days.

### lighter-mm RH perps (BTC/ETH/SOL on Lighter-RH, Standard 0/0; the original live target)

**Ready:** not-ready · **Worth:** not-worth · **Confidence:** high

**Measured edge**

PAPER, marked to mid, 3.00 h on 25 Oct. Chosen variant w5_all_g1: -$2.94/day on 29 fills (logs/paper/summary.md:137-144; docs/report.md:36-48). w3: -$16.23/day.
BACKTEST replay:
- w2 baseline about -$9/day over 160.1 h on 15,252 fills (research/orderflow-skew-final.md).
- w5_all_g1 +$0.01/day on 22 fills over 12.58 h (research/orderflow-tables.md:146).
The paper's 0.3 s latency is probably optimistic: RH Standard adds a 300 ms cancel delay and a 200 ms maker delay at the venue (docs/lighter-brief.md:89, 93). Every sample is at or below zero, and the samples are tiny.

**Expected $/month**

About -$90 to $0/month on the planned $500 pilot (docs/report.md s.8a). Any host cost makes it worse. RH points: no formula is published, so $0 is assumed.

**Capital at risk**

$500 USDG deposit on Lighter-RH. Caps: $200 per market, $400 gross, 2x leverage (lbot/config.py:78-81).

**Worst case**

The $15 daily stop fails above a $150 position:
- The full flatten is a single IOC (lbot/engine.py:401-439, 553-569), and max_order_usd $150 vetoes it (lbot/risk.py:347-348 on the current tree, grep 6 Nov; earlier citations of 340-342 are line drift).
- In paper this hit w3 three times: 29 Oct 18:49 SGT, 5 Nov 18:20 UTC, and 6 Nov 12:50 SGT (still halted at about -$152 at 17:11).
- The summary.md veto counter is cumulative (over 5,300 now). Per-day grep counts are repeated status lines, not separate events.
- w3 lost $24.37 in one UTC day while halted. Part of the 30-31 Oct freeze was a separate paper-only missing-mark defect (lbot/paper.py:117-124; positions.py:62-68).
- Code reading only, untested: the same path blocks ctl flatten and the 52002 reduce-only exit.
- A live halt clears at 00:00 UTC, so exposure is up to $200 per market times the move until then, and it can repeat daily. A 10% gap on $400 gross is about -$40.
- Venue loss up to $500.

**Top blocker**

There is no positive edge in any sample. On top of that:
- The kill path is defective; the only test flattens a $100 position (tests/test_engine.py:184-197).
- The live path has never touched testnet; checklist 8a steps 1-10 are all open.
- The RH points terms s.6 list Singapore. That is Jenson's call.

### dn-points-pair (TxFlow maker + Lighter-RH hedge, points farming)

**Ready:** not-ready · **Worth:** not-worth · **Confidence:** high

**Measured edge**

PAPER: 10 configs x about 71 h (backtest-data/dn-pair-2026-10-30/matrix-72h.md). Only about 3-4 independent entry episodes, and only one run completed a round trip.
- 0 of 10 configs were net-positive before points.
- Equity: -$0.035 to -$0.585/day per $500.
- Realized, including a modelled exit for the 9 runs still open at the cut: -$0.26 to -$0.96/day (research/audit-2026-11-06/verify-numbers-dn-points-pair/exit.py).
- Realized one-way cost was 3.7-8.2 bps against the 2.65 bps model, so go-live check C3 fails (docs/delta-neutral-golive.md:35).
- Under the honest 5 bps bar (0.00139 %/h), no major qualified in 72 h, so the bot would rarely enter or earn points.
- About 12.7 h x 4 runs did use post-3e19810 code. The measured-cost config has never run.

**Expected $/month**

Before points: -$8 to -$29/month per $500 (paper realized plus modelled exit). The pilot config's $2.50/week cost budget (config.dn.example.yaml:27) caps routine spend near $11/month.
Points (SPECULATIVE): TxFlow leg -$5.6/week at a $2k base (research/results/incentives-ev.json). That is optimistic: it assumes 50 points/week where the carry-gated paper implies about 10. It reaches +$9.9/week only with an assumed, unpublished 2% LIT allocation to RH points.
An always-on host is required on top.

**Capital at risk**

$500 pilot ($250 TxFlow USDC + $250 Lighter-RH USDG; docs/delta-neutral-golive.md). Full plan $2,000.

**Worst case**

Losses are bounded by venue collateral ($250 per venue in the pilot), not by the $10/day stop:
- The stop goes blind when a venue is down or a book is stale (lbot/strategies/delta_neutral.py:1516-1531).
- After 60 min of outage the bot flattens the reachable leg and leaves the other naked (:2465-2479).
- Backtest: in 7.8% of unattended 40 h SOL windows over the last 24 months, price moved at least 12%, the 10x liquidation distance.
- All fees can be lost to retroactive points clawback (TxFlow points terms 3.2-3.4; Lighter-RH terms).

**Top blocker**

It loses money before points. Points value is unpublished, and both venues' anti-farming clauses target exactly this activity. Both venues' restricted lists name Singapore (Jenson's call). Neither leg has touched testnet. No TxFlow written bot permission is in the repo.

### txflow-mm (lbot perp MM on TxFlow)

**Ready:** not-ready · **Worth:** not-worth · **Confidence:** medium

**Measured edge**

PAPER, marked to mid: one 2.50 h run on 25 Oct, 66 fills across 5 variants. It ran on uncommitted code that predates the ab0ef71 taker-size cap, and the current shared core has never run on TxFlow.
- Pooled 5 s mark-out: -0.674 bps (n=62) before the 1.5 bps VIP0 maker fee, so -2.17 bps per fill after the fee. Block-bootstrap CI about [-2.72, -1.76] (research/audit-2026-11-06/verify-numbers-txflow-mm/ci.txt). The n overstates independence: 19 of 66 fills are shared across variants.
- w3: -$4.77/day on 34-36 fills.
- w5: -$4.65 to -$5.13/day on only 11 fills. Its own after-fee CI, [-2.63, +1.22] bps, includes zero.

**Expected $/month**

Trading: about -$20 to -$185/month on $500 (per-fill economics x paper volume, extrapolated x288 from 2.5 h).
With SPECULATIVE base-case Season 1 points ($146.5 per $1M of own volume = 1,142 pts x $0.285 x 0.6 x 0.75): w3 about -$19/month, w5 about -$99/month. Low case about -$139/month.
The high case turns positive only on a token that does not exist. It is not an expectation. Host cost comes on top.

**Capital at risk**

$500 (lbot/config.py:28); $200 per market, $400 gross.

**Worst case**

- TxFlow has no order expiry and no dead-man switch (lbot/txflow_exchange.py:19). Up to 6 x $80 quotes rest unmanaged through a sleep and can build up to $240 of one-sided inventory (about a $10-30 loss).
- 3-5 stop days in a month at $15 each: $45-75.
- The flatten veto applies above $150.
- Venue or bridge failure: up to the full $500.
- Points can be cut even retroactively (points terms 3.4).

**Top blocker**

The edge after fees is negative.
- TxFlow Terms 1.3 name Singapore (residence, location and citizenship all count, and the Terms allow no exceptions).
- Terms 3.1(l) require written bot permission. No written reply is in the repo; both points are Jenson's call.
- No signature has ever been accepted by a TxFlow node.
- The selftest cannot settle F3, F5 or whether modify keeps queue position.

## Pilot

No pilot is justified yet. The rule needs positive measured edge after costs AND a path to readiness. Once the costs of actually running a candidate are counted, none has both.
- XMR pair: it has positive paper edge and clears the ~$5/month stable-yield benchmark. But live operation needs an always-on host ($12-44/month), which takes the central net to about -$22 to +$10/month. Unmeasured own-order impact (0 to -$22/month) could remove the rest. The order path does not exist.
- Lighter ETH carry: excess over Aave is about -$2 to +$1/month at current funding, so there is no edge to pilot.
- LIT spot: its CI includes 0, and there is no live code.

Optional, and not an income pilot: if Jenson wants to learn the Lighter UTA mechanics before any bot work, the cheapest test is a hand-placed Lighter mainnet ETH spot long plus an ETH perp short, 1:1, at most $500, for 4 weeks. Expected cost against Aave is about $2 in total, plus tail risk. Jenson creates the account and places both legs; Claude places no orders. Preconditions:
- (1) Jenson reads the Lighter mainnet ToS and makes his own call (rule text in the Eligibility section). No VPN.
- (2) First decide which strategy his single Lighter mainnet account will host. Using it for the carry makes it unusable for any later lbot strategy without code changes (lbot/lighter_exchange.py:151-163, 451-456, 502-524; lbot/engine.py:552-558). The alternative is to get Lighter's written answer on sub-accounts and whether UTA can be set per sub-account. That is unconfirmed, and the repo's own policy is no sub-accounts (docs/design.md:111).
- (3) Run tools/carry_monitor.py --accept lighter so the stale 29 Oct ALERT clears.
- (4) In the UI, with no position open, check: spot ETH counts as margin at LTV 0.80; how negative USDC is charged; how perp PnL settles; what liquidation_factor 0.95 means; 0/0 fees on the account tier. The UTA can now also be enabled through the API, per the 6 Nov docs; carry-setup.md still says web only.
- (5) Write the stop rules down first: close both legs if either leg is reduced or missing; if the 30-day carry is under about 2%/yr while the 7-day is negative; on any LTV or threshold cut; or if cumulative costs pass $10.
- (6) Check both legs in the UI daily, accepting that an ADL'd leg can sit unhedged for up to about 24 h.

What would justify a real pilot:
- XMR pair:
  - (a) Stop the current run by hand at 12 Nov 16:00 SGT (its deadline was reset to about 20 Nov 15:55). Score the 6 Nov 15:55 to 12 Nov 16:00 segment including exit cost and an own-order-impact haircut; realized funding minus costs should be at least about $1/day.
  - (b) Repeated dYdX XMR book snapshots show the ~$3k bid refilling within minutes.
  - (c) The running exit rule (84 h EMA plus budget) is backtested, or the bot switches to variant 4a.
  - (d) docs.dydx.xyz /node-client/authenticators confirms a key limited to placing and cancelling orders.
  - (e) Jenson picks an always-on host and its location (a Singapore-region host keeps the IP location the venues see) and accepts its cost.
  - (f) The adapter is built and audited; a dYdX testnet XMR-USD selftest runs (clobPairId 64, funding 0, mechanics only); restart reconciliation works; a Lighter-mainnet live gate rule exists; plus a single-leg collateral alert, a wall-clock vs monotonic suspend detector, push alerts, and a timed top-up drill.
  - (g) Jenson makes his own dYdX and Lighter eligibility call.
  Then the smallest sensible pilot is the backtested $1,000 a leg at 1.5x ($1,534 collateral) for 4 weeks. Smaller sizes shrink the edge while the host cost stays fixed. Stop if:
  - the carry EMA stays under 0.0021 %/h for 48 h;
  - the dYdX spread stays over 100 bps for days;
  - the ~$3k bid disappears;
  - either leg's liquidation distance falls under 25%;
  - any dYdX funding-formula governance change happens.
- LIT spot: on the finished run, the post-28-Oct block-bootstrap lower bound is above $0/day with the top counterparties excluded. Also needed: order-path latency measured, a live spot path built and audited, the flatten bug fixed, and LIT exposure hedged or capped.
- RH perps, TxFlow MM, DN pair: a multi-day positive paper run after costs. No sample so far comes close.

## Cross-cutting blockers

- No live order has ever been placed on any venue, testnet or mainnet. There is no .env (checked 6 Nov), and every config with the flag has 'live: false'. There is no lbot or pair testnet selftest; logs/bot-dn-testnet-selftest.log is pytest fake-venue output (account 0x1111...). None of the three strategies running in paper has live order code: dYdX has no adapter (lbot/dydx.py:1-4), live spot is refused (lbot/marketdata.py:109-111), and trend is paper-only (lbot/trend_paper.py:1-2). The offline suite passed 549/549 (ops lane, research/audit-2026-11-06/ops/pytest-out.txt), but only against fakes. MOVING.md step 4's old test count is now corrected to about 550.
- The host is unfit and a replacement is priced. About 44.95 h of about 235.5 h wall clock since 27 Oct 21:27 was spent asleep, about 19% (gaps of 0.74 h, 4.46 h, 39.69 h and 0.06 h). The bots block only idle sleep. Prices read via WebSearch summaries on 6 Nov: Linux VPS $12/month (2 GB) or $24/month (4 GB) on Akamai/Linode; Windows $22/month (2 GB) or $44/month (4 GB) on AWS Lightsail. The supervisors do not run on Linux unmodified: run_bot.py:31 hard-codes python.exe; run_bot.py:108-109 and run_dn.py:62-63 pass CREATE_NO_WINDOW creationflags, which raise ValueError on POSIX; lbot/singleton.py:36-37 and :53-54 silently disable the two-instance guard off Windows. Whether lighter-sdk 1.1.8's signer loads on Linux is untested. A $44 Windows host exceeds every candidate's central edge except LIT spot's. Moving to the other laptop (MOVING.md) does not create an always-on host.
- Nothing pushes an alert to Jenson. There is no push, e-mail, Telegram or webhook code in lbot/, tools/ or the supervisors. logs/carry/status.txt still read ALERT at 09:05 UTC 6 Nov, unaccepted since 29 Oct. The planned hourly monitor is unscheduled and would run on the same sleeping laptop (docs/delta-neutral-monitor.md).
- MM kill-path defect. The daily-loss flatten, ctl flatten and the 52002 reduce-only exit all send one full-size IOC (lbot/engine.py:401-439, 553-569). max_order_usd $150 vetoes it whenever |position| > $150 (lbot/risk.py:347-348, current tree). It happened 3 times in w3 paper. The only test uses a $100 position (tests/test_engine.py:184-197). That ctl flatten and 52002 are also blocked is from code reading, untested. A second defect: missing marks at the 00:00 UTC roll drop unrealized P&L and fire false halts (lbot/paper.py:117-124; lbot/positions.py:62-68). The live equity path also drops its mark adjustment when the mid is missing (lighter_exchange.py:162-172). This affects RH perps, the TxFlow MM and LIT spot.
- Pair-bot sleep detection is a race between timers, not a sleep detector. delta_neutral.tick compares main-loop vs safety-loop heartbeats on time.monotonic (lbot/strategies/delta_neutral.py:709, 1468-1481). It fired after the 0.74 h, 4.46 h and 0.06 h sleeps and missed the 39.7 h one. Nothing compares wall-clock with monotonic time. The supervisor's quiet-log kill never fired; every restart was the bot's own FATAL. After the 40 h sleep, a single funding poll was also applied across the whole gap and jumped the carry EMA.
- Lighter mainnet account model. One .env means one LIGHTER_ACCOUNT_INDEX (lbot/config.py:241-279). Equity reads the whole account's total_asset_value (lbot/lighter_exchange.py:151-163, 451-456). Halts send an account-wide CancelAll (lbot/engine.py:552-558; signer_port.py:103-109). Startup cancels hand-placed orders on the bot's markets (lighter_exchange.py:502-524). Reconcile sends cid-0 cancels every 60 s (:560-589). Positions net per market. The MM checks the pair's mutex only for TxFlow (lbot/app.py:100). So the carry UTA, the XMR hedge, LIT spot and trend cannot share one account. Sub-accounts have their own API keys (Lighter docs, 6 Nov), but UTA-per-sub-account, the mainnet multi-account rule, and whether the rate limit is per wallet or per sub-account are all unknown. The repo's 'multiple accounts banned' claim (docs/lighter-brief.md:20; carry-setup.md:107) rests on the Lighter-RH points terms, not on mainnet text.
- Eligibility is unresolved for every venue, and the written support replies are claimed but not filed. docs/design.md:114 asserts Lighter's 23 Oct reply and docs/HANDOFF-delta-neutral.md:10 asserts TxFlow's OK; neither is in the repo, and their scope is unknown. TxFlow and Lighter-RH clauses name Singapore. Extended's restricted list moved into unread ToU/Spot ToU after 27 Oct. dYdX operator and front-end restrictions are unknown. A host outside Singapore changes the IP location the venues see. All of this is Jenson's call.
- Venue concentration on Lighter, a Stage 0 rollup with no upgrade delay. The XMR hedge, LIT spot, trend and carry all sit on Lighter mainnet; RH perps and the DN hedge on Lighter-RH. Incidents on record: a 4.5 h outage on 10 Oct 2025, withdrawals blocked 4+ h on 30 Dec 2025, a 2 h pause on 17 Oct 2026, and ADL of profitable shorts on 25 Feb 2026 (docs/lighter-brief.md:136-146).
- Laptop move. Windows named mutexes do not span machines (lbot/singleton.py:12-15). At start the Lighter adapter clears all orphan orders on the account (lighter_exchange.py:109-130), and the pair bot adopts venue positions, so two live instances on one key would fight each other. Only procedure prevents it (MOVING.md). Sequencing: let LIT spot finish (7 Nov 23:15:45 SGT); stop the XMR pair by hand at 12 Nov 16:00 SGT, because its deadline is now about 20 Nov 15:55; the carry monitor can move at any time; trend is unaffected (dead).

## Eligibility: rule text paraphrased, no ruling

Jenson's facts:
- Indonesian passport and KTP.
- Studies in Singapore on a student pass, and is physically there now.

Which clause covers him, and where he "resides" for each venue, is his call. `docs/lighter-brief.md:4` writes
"Resident: Singapore". That is the doc's assumption, not a fact.

| Venue (text read) | Who is restricted (paraphrased) | Singapore named | Indonesia named | Other rules | Used by |
|---|---|---|---|---|---|
| Lighter mainnet ToS (29 Dec 2025; 6 Nov fetch was a summary) | People who reside in, are located in or are incorporated in: US, CA, UK, CN, KP, RU, UA, CU, IR, VE, SD, BY, MM, SY | No | No | No KYC. IP addresses may be logged to enforce the restrictions. Nothing found on multiple accounts or sub-accounts | XMR hedge, LIT spot, trend, carry |
| Lighter LPP | Needs an active Premium/Advanced account. No geography rule published | No rule | No rule | Payout geography unpublished | LIT spot rewards |
| Lighter on Robinhood Chain points terms s.6 (not re-read 6 Nov) | Restricted regions for both the points and the perps include Singapore. The text does not say whether residence, location or citizenship counts | Yes | No | Bans running multiple accounts to earn more points | RH perp MM, DN pair hedge |
| TxFlow Terms (27 Oct; the 6 Nov re-fetch failed) | 1.3: residence, location and citizenship all count, Singapore is listed, and the Terms allow no exceptions | Yes | No | 1.4 bans VPNs and proxies. 3.1(l) needs written permission for bots | TxFlow MM, DN pair |
| dYdX v4 software terms (12 Mar 2026; 6 Nov summary) | Perps: people who reside in, are located in or operate from the US, Canada or the UK. All software: sanctioned territories (Iran, Cuba, North Korea, Crimea, Donetsk, Luhansk; Syria and Myanmar in the annex) | No | No | Using a VPN to get around the restrictions is banned. Front-end and node-operator rules unknown | XMR short leg |
| Extended | The 27 Oct list named neither country. By 6 Nov the page deferred to the Terms of Use and Spot Terms of Use, which are unread | Unknown now | Unknown now | VPN circumvention banned | Carry (Extended BTC) |

Host location:
- A server outside Singapore changes the IP location the venues see. That bears on every "located in" clause, on
  Lighter's IP logging and on the VPN/proxy bans.
- Jenson's own rule bans location masking. A Singapore-region host keeps the location the venues see unchanged.

Live gates stay locked until Jenson confirms in writing:
- `dydx.eligibility_confirmed: false` (config.dn-xmr.yaml:10).
- TxFlow `bot_permission_confirmed: false` (config.dn.example.yaml:15-16).

The written support replies (Lighter 23 Oct, TxFlow) are cited in the docs but not filed in the repo. Their scope
(mainnet or RH, points or LPP, bots, residence or location) is unknown.

## Rewards

No reward program reachable by a running bot changes any verdict. Figures labelled speculative are model outputs, not measurements.
- Lighter LPP on LIT/USDC, for the paper spot MM only (PAPER-MODELLED, SPECULATIVE): 11,284 lpp_snap records over about 212 h; pool assumed at 814.81 LIT/week (the Nov 2-9 sheet was not read); LIT $3.303. w5_all_g1 would earn about $6 / $9 / $35 per month at decay k = 0.02 / 0.05 / 0.2. Across variants that is $3-50 per $1M of maker volume, against MM P&L of -$130 to +$125 per $1M. The decay constant, per-side caps, Premium cost and payout geography are unpublished. The pool fell 27% in LIT from Aug to Oct. The 27 Dec 2026 unlock cliff (~3.2M LIT/week) threatens every LIT-paid reward. Excluded from all P&L.
- Lighter mainnet (Core) points: no season found. $0 confirmed.
- dYdX: a 50% fee rebate paid in DYDX (from a 6 Nov WebFetch summary, not verbatim). Worth about $0.25-1.50/month per $1,000 XMR leg. The paper omits it, so the paper is conservative by cents.
- TxFlow Season 1 (SPECULATIVE; no token; ends no later than Q1 2027): $ per point 0.036 / 0.285 / 2.85. Risked value per $1M of own volume is about $2 / $147 / $4,434, on the trader-pool basis of $325 gross per $1M. Measured paper cost per point is $0.37-1.10, or about $1.31 at 10x including exit, against a base value of $0.285 and a break-even of about $0.53. Points can be withheld even retroactively.
- Lighter-RH points (SPECULATIVE; no published pool, end date or conversion): about $0.20 / $12.7 / $162 per $1,000 of OI per month on assumed allocations. No running bot trades on RH.
- Extended points: ended 6 Oct 2026. $0.

## Where the lanes disagreed, and how it was settled

- Carry worth. The dossier and both verifiers said marginal. The benchmark lane measured Aave v3 USDC at 3.82% now and 4.37% over 30 days. Against that, Lighter ETH's excess is about $0-1/month on $2k at the 30-day carry, and a 4-week $500 pilot comes out about -$2. Resolved: not-worth for the planned Lighter ETH config. Extended BTC (about $4-8/month over Aave on $2k, my arithmetic) is the only carry leg that clears the benchmark materially, and it is blocked by unread terms.
- Carry pilot. The first synthesis recommended a $500 Lighter ETH mechanics pilot. Resolved: it fails the pilot rule, because there is no edge over the benchmark. It is kept only as an optional learning exercise, gated on the account-allocation decision.
- Pilot step 5 contradiction (keep the carry separate from the XMR hedge vs 'one account only'). The account-model lane confirmed a shared account breaks lbot's risk caps, and that sub-account and UTA isolation is unconfirmed. Resolved: Jenson must choose which strategy gets the Lighter mainnet account, or get Lighter's written answer on sub-accounts, before opening one. The repo's 'banned' claim cites the RH points terms, not the mainnet terms.
- XMR worth. The dossier and verifiers said marginal; the adapter-scope lane said not-worth now (defer). Resolved: the strategy stays marginal because its edge clears the stable-yield benchmark. Building the adapter is deferred, because after host cost the central net is -$22 to +$10/month against a 1,500-3,000-line build.
- XMR '+$37/month' traceability. The benchmark lane could not find it in the README. Resolved: it is the numbers verifier's computation (settled funding +$18.11 over 236 h, mean entry $2.67, exit $3.46 = $1.22/day; research/audit-2026-11-06/verify-numbers-xmr-premium/fundcmp.py). It is a market-data/paper hybrid, not a backtest figure. The 5 Nov report's +$1.60/day (about $48/month) is overstated. Its '+$3.30 realized minus costs' (about $14.5/month) includes $9.30 of paper-only re-entry cost.
- LIT '+$53/month' traceability. Resolved: w5_all_g1's post-28-Oct rate of $1.76/day x 30. The test's named variants w3 and w5 are negative (-$84.54 and -$28.87 over 212.48 h, summary.md, 6 Nov).
- The headline claimed trend runs in paper. Corrected: trend has been dead since 29 Oct 23:32 SGT. What runs now is the XMR pair, LIT spot and the carry monitor.
- XMR end date. Planned 12 Nov 16:00 (MOVING.md), but the 6 Nov 15:55 restart reset --hours 336, putting the deadline at about 20 Nov 15:55 SGT. The current run cannot be an uninterrupted 14 days. Resolved: stop it by hand on 12 Nov and score the 6.0-day segment from 6 Nov 15:55 as interim evidence.
- Flatten veto line. Earlier citations gave risk.py:340-341, 341-342 and 346-348; the current tree has the check at lbot/risk.py:347-348 (grep, 6 Nov). The ops lane's per-day '842 / 3,948 vetoes' are repeated cumulative status lines, not events. Use 3 halt occurrences plus the cumulative counter (over 5,300).
- TxFlow-mm confidence. The dossier said medium, the first synthesis said high. Resolved: medium. Not-ready is certain, but not-worth rests on 2.5 h and 62 correlated mark-outs from an older fill model. Base-case points bring w3 to about -$19/month. The +$2,200/month high case (x288 extrapolation times $2.85 per point) is dropped from the expectations.
- Latency. The claim 'never measured' is corrected. Laptop-to-edge REST is a median 9.6 ms for Lighter and 24 ms for dYdX (5 GETs each, host-cost lane). The order-submission path to Lighter's sequencer and to dYdX validators is still unmeasured. A Singapore VPS would add uptime, not meaningful latency gain.
- XMR opportunity cost. The assumed 4% ($5/month) is replaced by a measured Aave 3.82-4.37%, i.e. $4.89-5.58/month on $1,534.
- XMR 'about +$5/month without the top 3 with auto-deleverage on' applied the 2x stress row to the 1.5x config. It is dropped as unsupported for 1.5x.
- dYdX Restricted Territory list. The host-cost and adapter lanes said it is not quoted in the repo; the eligibility lane read it via WebFetch summary on 6 Nov. Both are true. It names neither Singapore nor Indonesia (summary, not verbatim).
- Carry 6-month means. The risk verifier's full-file means (6.15/7.70/6.51) differ from 6.356/7.918/6.952, which the numbers verifier re-derived on the 29 Apr-26 Oct window. Resolved: the difference is the window; use the windowed figures.
- Carry UTA. carry-setup.md says it can be enabled on the web only; the 6 Nov Lighter docs say web or API. The repo doc is stale.
- Retained from the first synthesis:
  - Trend: not-worth (verifier risk view over dossier marginal); funding drag only $1-3/month incremental; the gap to Binance is 92% window, not venue.
  - XMR live-equivalent: about $1.22-1.28/day.
  - XMR collapse costs: use EMA variant 2, not 4a.
  - XMR premium: spiky, not a measured decay.
  - XMR at 4x slippage: still +$13.7/month walk-forward.
  - XMR restart cost: a paper artifact.
  - MM flatten: 3 occurrences.
  - LIT CI: widened to the 12 h block bootstrap.
  - TxFlow points base: $325 per $1M.
  - DN pair worst day: not bounded by the $10 stop.
  - DN post-3e19810 code: ran about 12.7 h x 4.
  - Carry: Lighter ETH $0.34/day, not $0.38; '$8.12 at 5.4%' double-counted costs.
  - Ops: the supervisor's quiet-log kill never fired.
  - Trend: minimum free RAM was 219 MB.
- Coverage check (account-model lane): lbot/hyperliquid_exchange.py (live refused, audit-4 H1/M1b; dn_config.py:468-470); config.dn-carry*.yaml, dn-active, dn-daily and dn-ab-* (TxFlow-gated, 1-2.6 h paper on 25 Oct, all flat or negative); and logs/dn-paper-xmr-2x (silent since 27 Oct 15:37). Confirmed: none is a live candidate.

## Evidence gaps

- No venue has ever accepted an order or signature from this repo. Live fill quality, order-path latency, rate-limit behaviour (Lighter batch counting, error 52002) and adapter correctness are unmeasured for every bot.
- LIT spot. The 12-day run ends 7 Nov 23:15:45 SGT. Not yet run on it: the regime split, the counterparty exclusion (top counterparty 17.5% of fills) and the tools/lit_report.py analysis. Election night fell inside the 39.7 h sleep. The memory footprint of a single live variant is unknown; 775 MB is for 5 paper variants.
- XMR:
  - Refill speed of the ~$3k dYdX bid (own-order impact anywhere from $0 to -$0.73/day).
  - dYdX-to-Lighter transfer time and dYdX withdrawal time.
  - Whether a dYdX authenticator can be limited to place/cancel only, and whether the Python client supports authenticators (/node-client/authenticators not read).
  - How short-term IOC fills are confirmed (indexer vs node) and how far the indexer lags.
  - Mainnet clobPairId for XMR-USD.
  - dYdX oracle composition for XMR.
  - A backtest of the exit rule actually running (84 h EMA plus budget).
  - 1.5x with no top-up or a 40 h delay, never simulated.
  - No uninterrupted 14-day paper run.
- Benchmark and hosting:
  - Whether DefiLlama pool aa70268e (TVL $139M) is the canonical Aave v3 USDC Ethereum market.
  - Singapore T-bill and exchange USDC earn rates not fetched.
  - VPS prices came from WebSearch summaries, not page fetches; Singapore-specific Lightsail pricing not retrieved.
  - Whether lighter-sdk 1.1.8's native signer loads on Linux.
  - Websocket bandwidth of the LIT bot.
- Lighter money movement: the fast-withdraw fee, transfer fee, deposit time and L1 gas are unpublished. Lighter-to-dYdX costs Ethereum L1 gas at the next hop, amount unknown.
- Lighter account model:
  - Whether UTA (account_trading_mode) can be set per sub-account.
  - Whether sub-accounts count as 'multiple accounts' under the mainnet ToS.
  - Whether the 60 req/min limit is per wallet or per account index.
  - Whether total_asset_value applies the LTV haircut to UTA spot.
  - How the venue treats a Cancel for client_order_index 0.
- Carry:
  - UTA mechanics: negative-USDC interest, PnL settlement, the meaning of liquidation_factor 0.95.
  - Spot slippage rests on a single 26 Oct snapshot per leg.
  - Whether the 3.8 bps round trip already includes the 2.6 bps spot conversion.
  - Extended's current ToU and Spot ToU lists, and the Arc deposit/withdraw costs.
  - cirBTC and wETH-on-Arc redemption terms.
  - No estimate anywhere of Lighter's annual venue-failure probability; the break-even is about 1.8%/yr against the stable yield.
- The written support replies (Lighter 23 Oct; TxFlow) are not in the repo. Their scope is unknown: mainnet vs RH, points vs LPP, bots, residence vs location.
- LPP: the decay constant, per-side caps, Premium account cost and payout geography are unpublished. The Nov 2-9 pool and weights are unread.
- Trend: 1d open-to-fill drift is unmeasured (all 11 near-open fills come from 5-6 distinct 4h bars). The cause of the 29 Oct process death is unknown.
- TxFlow: the current shared core has never run there, even in paper. F3, F5 and modify-keeps-queue cannot be settled by the planned selftest.
- DN pair: only about 3-4 independent entry episodes, so no CI is possible. The measured-cost config has never run.
- Causes unknown: the 100 ms LIT twin's silent death (28 Oct); the LIT bot's 2-4.6 min stalls (paging vs event-loop blocking); the CIM cumulative-CPU counters disagreeing with 30 s samples.
- Tax on hourly funding and on LIT/DYDX reward tokens is uncosted for every bot.

## Next checks

1. After 7 Nov 23:15:45 SGT, and before any laptop move: run tools/lit_report.py on logs/paper-mainnet-litspot12dlat with the regime split, a 12 h block bootstrap and the top counterparties excluded. Promote LIT spot only if the post-28-Oct lower bound is above $0/day. Otherwise move it to not-worth.
2. 12 Nov 16:00 SGT: stop the XMR paper run by hand (its deadline was reset to about 20 Nov). Score the 6 Nov 15:55 to 12 Nov 16:00 segment including exit cost and an own-order-impact haircut. Meanwhile, snapshot the dYdX XMR book repeatedly to measure bid refill, and backtest the running 84 h EMA plus budget exit or switch to variant 4a.
3. Jenson's decisions, none of which Claude can make:
   - His residence call per venue, against the quoted rule text.
   - File the Lighter (23 Oct) and TxFlow written replies in the repo (docs/report.md:189, 200).
   - Whether to pay for an always-on host ($12 Linux after a port vs $44 Windows) and where it is located.
   - Which strategy gets his single Lighter mainnet account.
   - Optionally, ask Lighter in writing about sub-accounts and UTA per sub-account.
4. Before any dYdX adapter work: read docs.dydx.xyz /node-client/authenticators (a trade-only key, withdrawals refused, Python client support), plus the fill-confirmation and indexer-lag docs. Only build if the 12 Nov scoring holds near $1/day and a host is chosen.
5. Fix the MM flatten: slice it into orders of at most max_order_usd, or exempt full reduce-only flattens. Add a regression test with a position above $150. Fix the missing-mark equity path, the cid-0 reconcile cancels (lighter_exchange.py:584-589) and the TxFlow-only mutex check (app.py:100). Re-audit the kill paths before any MM testnet run.
6. Ops: add a wall-clock vs monotonic suspend detector to delta_neutral.tick, plus a push alert path and a single-leg collateral alert. Port the supervisors and the singleton lock to POSIX if a Linux host is chosen.
7. If carry is still wanted as a learning exercise: Jenson runs tools/carry_monitor.py --accept lighter, checks the UTA terms in the UI with no position, and writes the stop rules first. Fetch a Singapore T-bill or exchange USDC earn rate to confirm the benchmark. Read Extended's current ToU and Spot ToU and the Arc transfer costs before considering Extended BTC.
8. Retire or park the TxFlow MM and the DN pair unless TxFlow publishes token terms implying at least about $0.53-2.4 per point after haircuts. Park trend. If it is kept, restart its paper run only under a supervisor.
9. Re-read the TxFlow terms (the 6 Nov fetch failed), the Lighter-RH points terms, and the Nov 2-9 LPP sheet before relying on 27 Oct text.
