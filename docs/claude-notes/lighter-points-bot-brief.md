---
name: lighter-points-bot-brief
description: "Lighter/TxFlow points-farming + trading bots (23-30 Oct 2026): both supports told Jenson he's eligible; all paper in Downloads\\lighter-bot; DN pair not profitable before points; XMR premium paper verdict ~12 Nov"
metadata:
  node_type: memory
  type: project
  originSessionId: 4de0d257-a586-4c3d-9df2-ebeba192a0db
  modified: 2026-11-06T09:54:53.807Z
---

Jenson asked for a Lighter perp-DEX points-farming bot (real money, ~US$2k capital). Research brief written 23 Oct 2026 at `C:\Users\JensonRadjawali\Downloads\lighter-bot\docs\lighter-brief.md`; no code built.

**Verdict: OPEN, pending Lighter's written answer (23 Oct).** Jenson holds a KTP (an Indonesian resident) but studies in Singapore. The Robinhood Chain points terms restrict 'Singapore' without saying whether they mean residence or location. The mainnet ToS ('reside in, are located in') lists neither SG nor ID and has no KYC, only IP logging. Next step: he asks Discord #support with the drafted question. If yes: testnet build, then a capped pilot. If location-based: run only while he is physically in Indonesia. Never build VPN/VPS location masking.
**Why:** hard lines are no wash trading, no multi-account, no misstating residence, so the Singapore exclusion is a stop.

**How to apply:** don't build a live Lighter bot unless Lighter confirms in Discord #support that Singapore residents get LPP payouts or a mainnet season names no Singapore exclusion; even then testnet first, live pilot $500 cap. Reuse map for pcbot is in the brief (singleton, run_live supervisor, ctl/console file channel, ratelimit, Journal, config carry over; strategy/executor/api/realtime/state rewrite). Related: [[predictions-cup-bot]].

**Update 23-27 Oct 2026:**
- Lighter and TxFlow support both told Jenson he's eligible.
- Bots live in Downloads\lighter-bot (GitHub jensonrajawali10/lighter-bot, private). They are lbot (market maker), lbot.dn (TxFlow+Lighter-RH delta-neutral pair, paper) and order-flow research. Paper only; Jenson holds all keys.
- Research verdicts (research/*.md, independent re-check in recheck-top-setups.md):
  - Market maker: loses $3-17/day.
  - Directional order flow: no edge after costs (Binance leads Lighter by ~0.3 s).
  - DN pair: break-even before points, ~$0.36/TxFlow point at 5x.
  - Funding arb: majors no. The dYdX XMR premium is FRAGILE: ~+$25/mo on $2k, and needs leverage <= 2x.
  - Same-venue spot+perp carry: CONFIRMED but small, ~$9/mo.
  - Trend following: plausible, ~+$15-28/mo, 22-38% drawdown.
  - Incentives: past airdrop value per $1M of volume fell to about the cost of farming.
  - TxFlow's own audits page lists an unpatched bridge issue.
- 27 Oct lanes:
  - the DN session is building the XMR pair (dYdX adapter) in paper;
  - the mm session is building a trend paper bot (8-12 weeks) and a carry monitor;
  - order-flow is recording 5-7 days to prove or kill the quote skew.
- RAM is tight (~1.1 GB free). Every lane is capped at 3 processes and pauses below 700 MB available.
- 27 Oct results (all paper, pushed):
  - XMR pair: audit 8 (4 MED) and audit 9 (1, the stale-book limit) fixed; **audit 10 PASS 27 Oct 22:23 (45c3701, docs 807f97f, 533 tests)**. The paper verdict is due ~10 Nov. Out-of-sample backtest at $1k/leg: +$34/mo, but +$13/mo without the 3 best trades and +$14/mo at 4x slippage. Expected ~+$30/mo (−$10 to +$60). Config 1.5x, $767/venue. 14-day paper run from 15:55 SGT 27 Oct. dYdX live stays locked until Jenson reads dYdX's region clause and sets the flag himself.
  - Trend paper: 12 weeks, two $2k books, to 19 Jan 2027, weekly report Mondays 00:30 UTC (logs/trend-paper/report-latest.md). Backtest 2022-26: 1d +1.02%/mo (−28% DD), 4h +1.53%/mo (−31% DD). On Lighter's own 13 months of prices, 1d made −1.09%/mo; the median 12-week outcome is negative.
  - Carry monitor (hourly, read-only, Lighter + Extended): 7-day carry was ETH +7.7%/yr on Lighter, BTC +7.4% and ETH +9.5% on Extended. Manual $500 pilot steps are in docs/carry-setup.md.
  - The LIT 12-day spot runs end 7 Nov 23:15 SGT, then get analysed.
- 28 Oct, DN matrix clean 24 h (5d33d52; planner fix 3e19810, 534 tests; all pushed):
  - 9 of 10 runs never entered. A round trip needs 0.00074 %/h of carry and no market reached it (SOL peak 0.00060, ETH 0.00020, BTC 0.00011, LIT flat). Leverage doesn't move that bar.
  - Only the $20k/week activity-floor run traded: −$0.88/day, ~$1.37 per point (tiny sample).
  - Trading the TxFlow–Lighter price gap alone loses on BTC/ETH/SOL. Net positive before points: no.
  - The running matrix stays on 29e1ef1, so its 72 h floor row still shows a sub-bar position growing (the bug 3e19810 fixes). The 72 h table is due after 01:45 SGT 30 Oct.
- 30 Oct, DN matrix FINAL 72 h (e8f1a22, 535 tests, pushed): all 10 runs net negative (−$0.10 to −$1.74 in 71 h).
  - Realized one-way cost 3.7–6.3 bps vs 2.65 modelled → the entry bar should be ~0.0014 %/h. Suggested defaults (not changed, need a decision): costs_bps.legging 3.0, hedge_taker_share 0.8, hedge.mode taker (IOC = same cost as maker-first, hedged in 0.5 s vs 11–16 s).
  - Cost per point (E): 5x $0.79, 10x $0.63, 20x $0.79; only 20x needed an auto-deleverage trim ($0.54). LIT volatility guard on/off: no difference.
  - A 44-min laptop sleep (12:16 SGT 29 Oct) made the safety watchdog restart 4 matrix bots + the XMR paper bot. The XMR 14-day paper run now ends ~13:02 SGT 12 Nov; its re-entry paid ~$4 of venue gap (XMR config has no entry timing) → test basis_k 1 on the backtest. Live needs a machine that does not sleep.

## Moving to another laptop (5 Nov 2026)
- Everything goes through GitHub (private `jensonrajawali10/lighter-bot`; TxFlow + DN pair bot are in the same repo). Steps in `MOVING.md`. Paper runs + git-ignored run configs travel as a gz snapshot in tracked `paper-runs/` via `tools/paper_runs.py snapshot|restore|hours-until` (first snapshot 05f3387: 453 files, 788 MB raw → 70 MB; restore checked byte-identical).
- Jenson's call (5 Nov): "UPLOAD THE PAPER RUNS TO GITHUB", replacing the zip idea. Order-flow raw capture (2.6 GB) stays local; results are in research/.
- Stop filter for the old laptop: python processes whose command line matches `lighter-bot|-m lbot` (catches the venv child processes, which lack the path; leaves pcbot alone). Re-snapshot + push at switch time; leave STOP on the old laptop.

## Real-cash readiness audit (6 Nov 2026): NO bot ready, none worth real cash, no pilot justified
- Full doc `docs/readiness-2026-11-06.md`, evidence `research/audit-2026-11-06/` (commit 15880a3, pushed). Ultracode workflow wf_2d9c3619-f14, 28 agents, read-only.
- XMR pair is the best: paper ~$1.22/day continuous-hold equivalent (~$37/mo gross), backtest +$30/mo. But no dYdX order code exists (1.5-3k lines + 2-4 audits). An always-on host is required ($12 Linux after a port, $44 Windows), which makes the net −$22 to +$10/mo. Gates are in the doc's Pilot section.
- LIT spot: best variant +$1.76/day, CI spans 0, no live spot path. Decide after the run ends 7 Nov 23:15 SGT; promote only if the post-28-Oct block-bootstrap lower bound is > $0/day.
- Carry: −$2 to +$1/mo over Aave USDC (3.8-4.4%), so it's a mechanics test only.
- Not worth it: trend (dead since 29 Oct), RH MM, DN points pair, TxFlow MM.
- Bugs found:
  - run_dn.py re-passes `--hours` on every respawn, so the XMR run (restarted 6 Nov 15:55) now ends ~20 Nov. Stop it by hand 12 Nov 16:00 and score from 6 Nov 15:55.
  - The MM daily-loss flatten is one IOC vetoed by max_order_usd $150 (risk.py:347-348); this hit 3× in paper.
  - Pair sleep detection is not wall-clock based; it missed the 40 h sleep.
  - No push alerts.
  - The carry ALERT since 29 Oct is just Lighter raising ETH supply caps; needs `--accept lighter`.
- Lighter mainnet: one account can host only one lbot strategy (account-wide equity, CancelAll and netted positions).
- The support replies (Lighter 23 Oct, TxFlow) are not filed in the repo.

## Former MEMORY.md index line (moved here 9 Nov 2026, verbatim)
both supports OK'd Jenson; paper bots in Downloads\lighter-bot (GitHub; **5 Nov: MOVING.md + paper-runs/ snapshot on GitHub via tools/paper_runs.py**; **6 Nov READINESS AUDIT: no bot ready or worth real cash, no pilot (docs/readiness-2026-11-06.md, 15880a3); best = XMR pair, needs a dYdX adapter + always-on host → net −$22..+$10/mo; LIT decided after 7 Nov 23:15; stop XMR by hand 12 Nov 16:00 (respawn resets --hours)**); research: no strong edge at $2k (XMR dYdX premium fragile ~$25/mo, spot+perp carry ~$9/mo, trend ~$15-28/mo); 27 Oct: XMR pair built + audited (OOS ~+$30/mo on $1k/leg, 14-d paper from 27 Oct), trend paper 12 wk + carry monitor live; **30 Oct DN 72 h FINAL: all 10 runs net negative; cost model ~half realized (bar should be ~0.0014 %/h); IOC hedges = maker cost; XMR paper restarted by a laptop sleep, now to 12 Nov**; never location masking

## Mainnet-readiness pass + GitHub upload (9-10 Nov 2026)
- Session "Lighter + TxFlow bots: get them mainnet-ready" (local_a6ce4312) worked on branch `mainnet-ready`, using worktrees `Downloads\lighter-bot-mainnet`, `lb-wt-*` (build lanes) and `lb-aud-*` (audits).
  - Audits found 11 HIGH, 19 MED and 13 LOW issues. The dYdX lane is fixed and re-audited.
  - The MM, pair and ops fix rounds were unfinished when the session hit its 5-hour usage limit on 9 Nov. Its uncommitted work stays local: `lb-wt-mm` (10 files) and `lb-wt-pair` (`tests/audit_pair/`).
  - Verdict: NOT mainnet-ready.
  - Economics: XMR pair about +$15/month [−2, +32] (−$7 if our orders move dYdX's book); the market makers lose money; LIT spot dropped.
- 10 Nov, Jenson's ask "upload all the trading bots to a github repo except the susquehanna one":
  - Every non-SIG bot is already in the private repo `jensonrajawali10/lighter-bot`.
  - Added `AGENTS.md`, a brief for agents that audit or run the bots, to `master` (348ef5e) and `mainnet-ready`.
  - Committed the readiness and go-live-checklist drafts with DRAFT banners (2e605e2).
  - Pushed `master`, `mainnet-ready`, `wp-*` and `aud-*`.
  - `wp-recon` was rejected: it adds `.github/workflows/ci.yml` and the token lacks the `workflow` scope. Its work is already merged into `mainnet-ready`.
  - 786 tests pass on `mainnet-ready`. The secret scan of the pushed commits found only dummy test keys.
