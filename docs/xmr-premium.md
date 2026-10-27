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
| Live read 27 Oct 13:22 SGT (C) | dYdX nextFundingRate 0.0133 %/h; carry vs Lighter -0.0127 %/h (= short dYdX earns about 111% APR on the gap); dYdX mid 3.5-7.5 bps above Lighter |
| What survived the re-check | XMR only: a parameter-free 90-day hold at $1,500 a leg netted +$157 to +$245 from every start date since April (re-check 1.4, M). ONDO/ENA/SEI were one September rally event |
| What can kill it | A market maker tightening the dYdX quote (the spread went 47 -> 7 bps in 70 minutes), a governance change to dYdX funding, our own order (the premium is set by $1-7k of resting quotes; ours is the same size), a rally that liquidates the short (3x was liquidated in the re-check; 2x was not), 4x slippage on dYdX (taker profit gone) |

## 2. Rules as built (pair bot, `config.dn-xmr.example.yaml`)

| Rule | Setting |
|---|---|
| Direction | `carry.directions: [-1]`: only short dYdX / long the hedge. Carry = hedge funding - dYdX funding, %/h, 84 h EMA (about a 168 h trailing mean) |
| Entry | The premium must pay a round trip (2 x 34.6 bps: dYdX taker 5 + half a spread 25, Lighter slippage 2.6, legging 2) within 336 h, plus a 10% APR margin: carry at least 0.0032 %/h (28% APR), its sign held 6 h |
| Execution | TAKER on dYdX (maker fills are unsupported: 61-76% of hours have no dYdX trades): IOCs at most 40 bps through the touch, each at most HALF the book's depth within that limit (our order must not eat the quote that makes the premium), $250 slices; no new order while the dYdX book is wider than 60 bps. The Lighter hedge follows each fill with an IOC (0 fees, deep book) |
| Exit | When the premium has stayed under the round-trip-equivalent level (0.0021 %/h = 18% APR) for 48 h, past the 8 h min hold; or the usual carry flip. Taker exits, same sizing |
| Size and leverage | $1,000 a leg, 2x on each venue ($600 collateral each); config refuses leverage that leaves under 2.25% to liquidation; start refuses more than the venue's max (dYdX XMR 5x, IMF 20% / MMF 10%; Lighter XMR 10x, MMF 6%) |
| Risk | The pair bot's: auto-deleverage of both legs (trim at 3 x the 1 h move), collateral-imbalance alert (transfers stay manual), legging cap, daily loss stop $30 on trusted marks held 20 s, STOP, outage flatten |
| Gate | Paper only. Testnet and live are refused for a dYdX leg; live will also need `dydx.eligibility_confirmed: true` + `dydx.eligibility_reference`, set by Jenson after reading dYdX's restricted-region clause (quoted verbatim in setup-funding-arb.md section 6). The bot never judges eligibility |

## 3. Plan

| Step | State |
|---|---|
| dYdX public feed (books, trades, funding) and paper fills | built (`lbot/dydx.py`, tests `tests/test_dn_dydx.py`) |
| Full-history backtest + walk-forward + stress | running (`tools/xmr_backtest.py`) |
| Live paper run, at least 14 days | `dn-paper-xmr-2x.lnk` |
| dYdX testnet order adapter (signing) | not built: keys from Jenson only, after the paper verdict |
| Independent audit | after the paper run starts |
