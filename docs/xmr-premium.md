# XMR premium: short dYdX v4, long Lighter (design note)

Date: 27 Oct 2026. Status: **PAPER ONLY** (no dYdX order adapter). Code: the pair bot with dYdX as its primary leg
(`lbot/dydx.py`, `dn.primary_env: dydx`), config `config.dn-xmr.example.yaml`. Evidence:
`research\setup-funding-arb.md`, `research\recheck-top-setups.md` (Claim A), backtest
`backtest-data\xmr-premium-2026-10-27\README.md`.

## 1. The trade

| Item | |
|---|---|
| What | SHORT XMR-USD on dYdX v4, LONG XMR on Lighter mainnet (market 77), equal size, held for weeks |
| Why it pays | dYdX funding has no interest floor and is set from the premium of its own thin book (impact notional $2,500, one wide quote per side), and it has paid shorts 75-100% APR on XMR for months while other venues paid 10-40% (re-check, M). The hedge leg pays the usual ~11% baseline |
| Live read 27 Oct 13:22 SGT (C) | dYdX nextFundingRate 0.0133 %/h; carry vs Lighter -0.0127 %/h (= short dYdX earns about 111% APR on the gap); dYdX mid 3.5-7.5 bps above Lighter at 13:22, 60-80 bps at 14:2x (audit 8), +9 to +21 bps at 14:53: the basis is unhedged P&L |
| What survived the re-check | XMR only: a parameter-free 90-day hold at $1,500 a leg netted +$157 to +$245 from every start date since April (re-check 1.4, M). ONDO/ENA/SEI were one September rally event |
| What can kill it | A market maker tightening the dYdX quote (the spread went 47 -> 7 bps in 70 minutes), a governance change to dYdX funding, our own order (the premium is set by $1-7k of resting quotes; ours is the same size), a rally that liquidates the short (3x was liquidated in the re-check; 2x was not), 4x slippage on dYdX (taker profit gone) |

## 2. Rules as built (pair bot, `config.dn-xmr.example.yaml`)

| Rule | Setting |
|---|---|
| Direction | `carry.directions: [-1]`: only short dYdX / long the hedge. Carry = hedge funding - dYdX funding, %/h, 84 h EMA (about a 168 h trailing mean; backtested: +$40 a month out of sample vs +$32 for the 168 h mean), started from 336 h of settled hourly funding on both venues (`carry.seed_h`), not from the first poll |
| Entry | The premium must pay a round trip (2 x 34.6 bps: dYdX taker 5 + half a spread 25, Lighter slippage 2.6, legging 2) within 336 h, plus a 10% APR margin: carry at least 0.0032 %/h (28% APR), its sign held 6 h |
| Execution | TAKER on dYdX (maker fills are unsupported: 61-76% of hours have no dYdX trades): IOCs at most 40 bps through the touch, each at most HALF the size quoted within 5 bps of the touch (the ~$3k bid that makes the premium; our order must not eat it), at most $250, slices at least 10 s apart; one IOC in flight; no entry while the dYdX book is wider than 60 bps, crossed or stale (an exit: not while crossed or stale). The Lighter hedge follows each fill with an IOC (0 fees) |
| Exit | When the premium (the 84 h EMA) has stayed under the round-trip-equivalent level (0.0021 %/h = 18% APR) for 48 h, or sooner once the carry given up under that level, summed over the hours, reaches 0.096% (`exit_shortfall_pct`, summed on the 84 h EMA as backtested: when dYdX charges the short 0.03 %/h, out after about 2 days instead of 3); past the 8 h min hold; or the usual carry flip. Taker exits, same sizing |
| Size and leverage | $1,000 a leg, 1.5x on each venue ($767 collateral each, the backtest's sizing: 1.5x and 2x earn the same, 3x was liquidated); config refuses leverage that leaves under 2.25% to liquidation; start refuses more than the venue's max (dYdX XMR 5x, IMF 20% / MMF 10%; Lighter XMR 10x, MMF 6%). Paper marks the dYdX short's liquidation distance at the higher of mid and oracle |
| Risk | The pair bot's: auto-deleverage of both legs (trim at 3 x the 1 h move), collateral-imbalance alert (transfers stay manual), legging cap, daily loss stop $30 on trusted marks held 20 s, STOP, outage flatten |
| Gate | Paper only. Testnet and live are refused for a dYdX leg; live will also need `dydx.eligibility_confirmed: true` + `dydx.eligibility_reference`, set by Jenson after reading dYdX's restricted-region clause (quoted verbatim in setup-funding-arb.md section 6). The bot never judges eligibility |

## 3. Backtest (full history, `backtest-data\xmr-premium-2026-10-27\README.md`)

Data: dYdX funding from 4 Jul 2024, Lighter m77 from 8 Sep 2025, Binance 1-minute prices for margin (M). Costs, fills,
margin and transfers are modelled (E). $1,000 a leg, 2x unless noted, top-ups landing 45 min after they are needed.

| Item | Result |
|---|---|
| Premium, dYdX minus Lighter (M) | mean 59.8% APR over 9,925 h, median hour -9.2%; the top 10% of hours carry 91% of the carry; above the 17.5% cost level in 11 of 14 months (about zero or negative Sep 2025, Apr and May 2026) |
| 90-day holds, no timing (E) | p10 +$31, p50 +$129, p90 +$255, 100% positive (Hyperliquid hedge: p50 +$72) |
| Level-rule grid, 36 cells (E) | +$35 to +$48 a month in every cell; W168 / M10 / N48: +$44 a month, 10 trades, max drawdown $24 |
| Walk-forward, out of sample from 7 Dec 2025 (E) | +$365 = **+$34 a month**, 14 trades, 7 of 11 windows positive, max drawdown $20; without the best 3 trades +$137 (+$13 a month) |
| Stress (E) | slippage x2: +$27 a month; x4: +$14 (-$30 without the top 3); entry 24 h late: +$28; 12 h transfers: 17 of 324 holds liquidated; no top-ups: 154 of 324; dYdX funding smoothed to its 30-day median: never enters |
| Liquidations, 90-day holds (E) | 1.5x and 2x: 0 of 324; 3x: 6 (0 with auto-deleverage) |
| Own order (M, 6 book samples) | removing $1,000 of bids cuts the impact-price premium 124 -> 94% APR (-24%); $1,500: -48%. The premium sits on one ~$3k bid about 10 bps over the oracle |
| Expected (E) | **about +$30 a month, range -$10 to +$60**, at $1,000 a leg, 1.5x; dead if the trailing spread stays under 17.5% APR for 2+ weeks, the $3k bid leaves, top-ups take over ~45 min, or dYdX changes its funding formula |

Exit timing (README section 6b; audit 8 M4). Entry W168 / M10, 2x; a 10-day collapse injected at 20 held hours:

| Exit rule | Full history $/mo | Out of sample $/mo | Collapse to 0 spread: hours to exit | dYdX -0.01 %/h: hours, $ paid | -0.03 %/h: hours, $ paid |
|---|---|---|---|---|---|
| 168 h mean below the level 48 h (base) | 44.1 | 32.3 | 165 | 96 h, $13.7 | 76 h, $26.4 |
| 84 h EMA (the bot) | 51.3 | 40.4 | 222 | 83 h, $12.2 | 67 h, $23.3 |
| base + shortfall budget 0.096% (**config**) | 44.4 | 32.8 | 164 | 85 h, $12.1 | 56 h, $19.3 |
| exit on a 24 h mean | 40.5 | 37.7 | 60 | 55 h, $8.0 | 52 h, $18.1 |
| 24 h mean + budget 0.096% | 33.2 | 23.7 | 58 | 20 h, $2.7 | 14 h, $4.7 |

The budget costs nothing in normal times and gets out 11-20 h sooner when dYdX starts charging the short; the fastest
rule (24 h mean + budget) costs $11 a month, worth it only if such a collapse came about monthly. A collapse costs
$19-26 in forgone carry and fees under every rule.

Entry timing, `dn.entry.basis_k` (30 Oct; README section 6c, `tools/xmr_basis_timing.py`). The bot's rule: hold the
taker order until the dYdX/hedge basis is k std (1 h EMA) in its favour, at most 60 min. It applies to entries and to
voluntary exits. Gain = timed fill minus immediate fill, bps of one leg:

| Test, k = 1 | Prices | Entry (sell dYdX) | Exit (buy it back) |
|---|---|---|---|
| 300 random hours, 13.6 months, dYdX mid / Binance (M) | mid | +23.7 +-11.3 | +22.3 +-10.5 |
| The rule's 9 round trips (E) | mid | +52.8 +-33.9 | -2.4 +-62.9 |
| Paper bot's own basis, 27-30 Oct, 353 decisions (M) | mid | +20.6 +-2.8 | +23.2 +-2.7 |
| 4 h book capture, 30 Oct 17:46-21:46 SGT, 120 decisions, 0.42 XMR walked (M) | mid | +20.4 | +27.7 |
| same capture | **executable** | **+9.5 +-7.9; +6.6 +-3.0 under the 60 bps entry guard** | **-2.6 +-3.1** |

The mid gains are mostly dYdX quotes being pulled: at a k = 1 fill the dYdX book was 54 bps wide (entries) and 94 bps
(exits) against 34 at the immediate fill; on exits the bid fell 58 bps while the ask we buy at moved 2 bps the wrong
way. **Not adopted**: at executable prices timing gains about 4 bps a round trip as built (entry +6.6, exit -2.6),
about $0.26 a month at $1,000 a leg (9 round trips in 13.6 months), inside the noise of one evening (decisions a minute apart share fills, so the CIs
shown are too narrow). The config keeps the 500 bps band (no timing).

## 4. Plan

| Step | State |
|---|---|
| dYdX public feed (books, trades, funding) and paper fills | built (`lbot/dydx.py`, tests `tests/test_dn_dydx.py`) |
| Full-history backtest + walk-forward + stress + exit timing | done (section 3; `tools/xmr_backtest.py`) |
| Live paper run, at least 14 days | `dn-paper-xmr.lnk` (1.5x) on 9cb2960 from ~21:27 SGT 27 Oct to ~21:27 SGT 10 Nov; entered 1.68 XMR ($997 a leg) for $1.41. Earlier starts (2x at 13:29, 1.5x at 15:36 and 15:55) were stopped for fixes. **Restarted 13:02 SGT 29 Oct** after a 44-min laptop sleep (safety watchdog, by design; paper keeps no state, so it began flat): the 14 days now run to ~13:02 SGT 12 Nov. The re-entry cost about $4.1 (fees $0.49, legging $3.65): it sold dYdX at ~588 and bought Lighter at ~590.2 while the venue gap sat about 20 bps under its mean (+3 bps; std 14.7, range -129 to +110 over 2.5 days). The config's basis band is 500 bps, i.e. no entry timing. A timed entry (`dn.entry.basis_k` 1) was tested on 30 Oct (section 3): about 4 bps a round trip at executable prices, not adopted; the paper run is unchanged |
| dYdX testnet order adapter (signing) | not built: keys from Jenson only, after the paper verdict |
| Independent audit | audit 8 FAIL (4 MED) and audit 9 FAIL (1 MED: stale-book limit) fixed; **audit 10 PASS** (45c3701; `docs/delta-neutral-audit.md`) |
