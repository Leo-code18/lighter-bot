# Trend following, paper only: long-flat, vol-targeted BTC/ETH/SOL on Lighter

Status 27 Oct 2026: the paper run started 05:53 UTC and runs 12 weeks, to 19 Jan 2027. It uses public Lighter
mainnet data only: no account, no keys, no orders.

## 1. What is ported

This is the one slow strategy that came out "plausible, not proven" in `research/setup-systematic.md` (recommendation #1):
"trend, long-flat, 1x nominal, 4h or 1d, BTC/ETH/SOL, on Lighter Standard (0 fee)". The research's own estimate is about
30% that it is positive going forward.

The port is `lbot/trend.py`. It follows `tools/research_systematic_trend.py` and `research_systematic_lib.py` line for
line, with no re-tuning:

| piece | rule |
|---|---|
| 1d menu (9) | MA 10/50, 20/100, 50/200; Donchian 20, 55, 100; sign of the 30/90/180-day return |
| 4h menu (6) | MA 6/30, 30/150; Donchian 60, 180; sign of the 60/360-bar return |
| long-flat | `max(signal, 0)` |
| sizing | `w = s × k × min(1.5, 40% / EWMA vol) / N_active`, with k = 1 |
| EWMA vol | std of log returns. 1d: span 40, ×√365. 4h: span 240, ×√2190. Min periods max(10, span // 3). Same as pandas `ewm(...).std()` |
| timing | signal at the close of bar t−1, trade at the open of bar t (bars in UTC, labelled by their open) |
| band | trade an asset only if \|Δ\| > 5% of equity, or on a flip or a close-out |
| portfolio | one sub-book per variant at capital / N, left to drift. The research's no-selection "menu average" averaged the variants' returns instead, which rebalances between variants every bar. On Binance 1d since 2022 the two give +1.02 and +0.97 %/mo; the backtest prints both |
| costs | fee 0 (Lighter Standard); funding paid or received hourly |

"1x nominal" means k = 1. Gross exposure still reaches 1.5× when all three assets are long and their volatility is
below 40%/yr: the cap of 1.5 is per asset, and the result is divided by 3.

**Parity:** `python tools/trend_backtest.py --parity` runs the pandas original and the port on the same Binance data
and compares them. The worst relative equity difference over all 15 long-flat variants is 2.2e-15. The 1d runs cover
2,604 daily bars and the 4h runs 15,627 four-hour bars. The weights are compared on every bar and every asset, and
they are identical. The independent audit also checked NaN holes (leading NaNs, a 3-bar gap, a close-only NaN, an
all-asset gap): weights and equity came out bit-identical to pandas. It checked the runner's truncated history too
(500 / 1,500 bars): 1d weights are identical, and 4h weights differ by under 5e-6 (the EWMA warm start).

## 2. What to expect (backtest of the port, $2,000 per book, k = 1, fee 0, the research's slippage)

| data | window | net %/mo (mean) | $/mo on $2k | Sharpe | max DD | worst month | turnover ×/mo |
|---|---|---|---|---|---|---|---|
| Binance 1d | Jan 2022 to Oct 2026 | +1.02 | +20 | 0.51 | −27.8% | −10.4% | 0.7 |
| Binance 4h | Jan 2022 to Oct 2026 | +1.53 | +31 | 0.72 | −30.6% | −9.6% | 3.3 |
| Binance 1d, last 24 months | | +0.59 | +12 | 0.31 | −27.8% | | |
| Binance 4h, last 24 months | | +1.05 | +21 | 0.52 | −30.6% | | |
| Lighter 1d (own prices and funding) | Sep 2025 to Oct 2026 | −1.09 | −22 | −0.73 | −27.3% | −8.8% | 0.7 |

**Expected band.** This is what the weekly report checks the paper books against. It comes from Binance data since
January 2022 and is stored in `backtest-data/trend/expected-bands.json`.

| weeks | 1d return p5 / p50 / p95 | 1d drawdown in window p50 / p5 | 4h return p5 / p50 / p95 | 4h drawdown p50 / p5 |
|---|---|---|---|---|
| 1 | −4.6 / 0.0 / +6.6% | −1.4 / −5.6% | −4.1 / −0.4 / +7.1% | −1.6 / −5.1% |
| 4 | −8.0 / −0.5 / +15.6% | −4.6 / −9.5% | −6.9 / −1.3 / +22.5% | −4.8 / −8.9% |
| 8 | −10.0 / −1.2 / +29.0% | −7.5 / −13.1% | −9.6 / −1.8 / +30.3% | −7.3 / −12.4% |
| 12 | −11.7 / −2.6 / +33.5% | −8.7 / −15.4% | −10.7 / −2.5 / +32.0% | −9.6 / −14.3% |

The median 12-week return is negative even though the mean month is positive. The strategy loses a little most of the
time and makes its money in a few long trends. **8–12 weeks of paper cannot confirm an edge.** All they can show is
whether live behaviour (fills, funding, drawdown) stays inside this band and whether the research's costs hold.

## 3. The paper run

| item | value |
|---|---|
| process | `run_trend.py`, started from Explorer through `lbot-trend-paper.lnk` (`tools/make_shortcuts.py --trend-weeks 12`). One interpreter of about 30 MB at below-normal priority, behind a 6 MB venv launcher |
| books | `1d` ($2,000, 9 sub-books) and `4h` ($2,000, 6 sub-books) |
| signals | Lighter mainnet candles (`/api/v1/candles`, resolutions 1d and 4h). The runner keeps 500 / 1,500 bars, enough for the 240-span EWMA to forget its start (residual weight below 1e-5) |
| fills | the runner waits until 60 s after the bar open. Before trading it checks three things: Lighter already shows a candle for the new bar (so its clock has passed the boundary), the previous bar is in the record, and every bar used was fetched after it closed. Then it computes each sub-book's trade and nets it per asset. Trades between sub-books in opposite directions cross inside the book at the mid. The net is filled by walking the live order book (`orderBookOrders`, 250 orders a side, about $10-15M deep); the sub-books on the net side pay that VWAP for their share. Recorded per fill: slippage against the mid and the bar's open, the levels used, the crossed quantity, and a flag when the net is below the venue minimum ($10). If a close used at one bar has changed by the next bar, a `candle_revised` row is logged (finality check) |
| funding | Lighter's hourly record (`fundings`), with `value` = rate × mark per base unit and `direction` long = longs pay. Each hour's payment is charged on the position held at that time |
| equity | marked hourly at the book mid. Peak and max drawdown are kept in `state.json` |
| weekly report | Monday 00:30 UTC → `logs/trend-paper/report-<date>.md` and `report-latest.md`. On demand: `python tools/trend_report.py` |
| resources | the loop pauses while free memory is below 700 MB and logs the pause. The report shows total pause minutes |
| restart | state is saved after every change. Run the shortcut again to resume the same books. `logs/trend-paper/STOP` ends the run within 15 s |
| files | `logs/trend-paper/state.json`, `trend-YYYYMMDD.jsonl` (fill, rebalance, funding, equity, mem_pause, error rows), `run.log` |

First fills on 27 Oct, live book, opening the books 5.9 h (1d) and 1.9 h (4h) after the bar open:

| book | asset | size | slippage vs mid | research estimate |
|---|---|---|---|---|
| 1d | BTC | $678 | 0.21 bps | 1.0 bps |
| 1d | ETH | $535 | 0.26 bps | 1.0 bps |
| 1d | SOL | $457 | 0.05 bps | 1.5 bps |
| 4h | BTC | $440 | 0.24 bps | 1.0 bps |

The 1d book opened 7 of 9 variants long on each asset, at net weights of 34 / 27 / 23%. The 4h book is 3 of 6 long on
BTC only (22%). These four fills paid 0.05-0.26 bps against the research's 1.0-1.5 bps, which is 4 to 30 times less.
Four fills made 2-6 h after the bar open are not a sample, though; the estimate may simply be conservative. The weekly
reports will show whether that holds at real bar opens.

## 4. Known differences from the backtest

- **Netting.** Sub-books on the same asset are netted before the book is walked, as one account would trade.
  Quantity that crosses between sub-books is priced at the mid. The research charged each variant's gross trade. The
  report shows both net and gross dollars.
- **Fractional sizes.** Paper fills are not rounded to the venue's size step. A net trade under $10 or under the
  minimum base size is still filled but flagged (`below_min`), and the report counts these. A live account would have
  to skip them or round them up.
- **Price source.** Signals use Lighter's own candles. The research's 4h run used Binance 1h bars resampled to 4h, and
  its Lighter 1d check made −0.7%/mo over 13 months, against −1.1% here for long-flat only.
- **Late fills.** A fill made after a memory pause or a restart is late. Its delay is logged, and "slippage vs bar
  open" in the report counts only fills within 10 minutes of the open.
- **Drawdown.** The report's verdict uses the drawdown of daily closes, the same sampling as the band. The drawdown
  of hourly marks is shown next to it and is usually a little deeper.

## 5. Independent audit (Sonnet, 27 Oct)

The audit found no HIGH defects. It verified by running:

- parity, and an extra NaN-hole differential test;
- the history truncation;
- book-level accounting under forced opposite-sign netting;
- the live API fields and units;
- the doc numbers.

Fixed in the follow-up commit:

| # | severity | finding | fix |
|---|---|---|---|
| 1 | MED | A cached in-progress candle could pass for the closed bar if the refetch came back empty, or if the local clock ran ahead of Lighter's | Every candle carries its fetch time, and a bar counts only if it was fetched after it closed. The new bar must already exist on Lighter, an empty candle answer is an error, and the settle time went from 20 to 60 s. Tested |
| 2 | MED | One failing stage, such as the funding call, aborted the rest of the tick, including the rebalance | Rebalance, funding, snapshot and report each run under their own try/except. A failing funding asset is retried in 2 min and the other assets go on. Tested |
| 3 | LOW | Sub-book trades that netted to exactly 0 were skipped | Applied, crossing at the mid (`cross` row). Tested |
| 4 | LOW | Sorting duplicate funding timestamps could raise | Sort by timestamp only |
| 5 | LOW | Opposite-way sub-books also paid the net VWAP | The crossed quantity is priced at the mid (`fill_prices`). Tested |
| 6 | LOW | Lighter treats `count_back` as a floor, so every request pulled 500 rows | Requests are sized to the window (candles and funding). The test fake now behaves like the API |
| 7 | LOW | `os.replace` on Windows can hit a locked `state.json` | Retried for up to 3 s |
| 8 | LOW | The report compared an hourly-mark drawdown with a daily-close band, and printed "-0.00" | Uses the daily-close drawdown (hourly shown alongside); no "-0.00" |
| 9 | LOW | Doc wording: "250 levels", "about 3x", "menu average", weights checked only every 7th bar | Reworded. Parity now checks the weights on every bar |
| 10 | LOW | Finality of a closed candle 60 s after the boundary was unverified | `candle_revised` rows log any later change to a close we traded on |
| 11 | LOW | Carry monitor baseline edge cases | A baseline first set after an outage is named in the OK line. `--accept lighter|extended` warns when the venue is down. A skipped or failed pass keeps the last table under a WARN line |
