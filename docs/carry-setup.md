# Same-venue spot + perp carry: manual setup and monitor

This is a guide for setting the trade up **by hand**. Nothing in this repo opens it, holds keys for it, or trades it.
`tools/carry_monitor.py` only reads public data.

## 1. The trade and what to expect

You hold spot ETH (or BTC), short the same amount of the same asset's perp on the **same venue**, and collect funding.
The spot leg is the perp's margin, and the position is delta-neutral.

`research/recheck-top-setups.md` (Claim B) rates it **CONFIRMED, small**:

- About 5.4%/yr on capital, which is **about $9 a month on $2k**, with a range of $3 to $13.
- Funding was positive in every month and every 30-day window from 29 Apr to 26 Oct.
- That sample is six months of one market regime, with no bear market in it.

| leg | funding %APR, 6 months | worst 30 days | round trip (1x / 4x slippage) | net %/yr, 12-month hold, capital factor 1.1 |
|---|---|---|---|---|
| Lighter ETH | 6.35 | 3.3 | 3.8 / 15.4 bps | 5.74 |
| Extended BTC | 7.91 | 5.2 | 20.4 / 51.4 bps | 7.01 |
| Extended ETH | 6.93 | 4.2 | 15.6 / 32.4 bps | 6.16 |

First monitor reading, 27 Oct 05:56 UTC (`logs/carry/status.txt`), carry of the short perp in %/yr:

| leg | 7 days | 30 days |
|---|---|---|
| Lighter ETH | +7.6 | +5.6 |
| Extended BTC (spot leg cirBTC) | +7.4 | +7.4 |
| Extended ETH (spot leg wETH) | +9.5 | +8.5 |
| Lighter BTC (no spot BTC on Lighter: information only) | +9.4 | +6.9 |

## 2. What the venues' docs say (read 27 Oct 2026)

**Lighter**

| topic | quote | source |
|---|---|---|
| spot as perp margin | "Multi-Asset Margin enables users to use non-USDC assets as margin for trading." | [multi-asset-margin](https://docs.lighter.xyz/trading/multi-asset-margin.md) |
| the carry itself | "A user deposits ETH as margin and opens a short ETH perpetual position." / "The spot ETH and the short perp offset each other, creating a delta-neutral position that earns funding." | same |
| needs a UTA | "Multi-Asset Margin is available exclusively to accounts with Unified Trading Accounts enabled." | same |
| where to enable it | "Available to be enabled only on web for now." | [unified-trading-accounts](https://docs.lighter.xyz/trading/unified-trading-accounts.md) |
| LTV | "Loan-to-Value ratio. Determines how much of the asset's value counts toward Total Account Value." | multi-asset-margin |
| liquidation threshold | "Determines how much of the asset's value counts toward Total Account Liquidation Threshold." | same |
| liquidation fee | "Maximum fee paid when spot collateral is seized during liquidation." | same |
| ETH parameters (table, transcribed) | LTV 80%, liquidation threshold 90%, liquidation factor 95%, fee 2%, user cap 2,000 ETH, global cap 10,000 ETH. The live API (`assetDetails`) returned the same values on 27 Oct | same |
| live values | "Current live values are always available from the `assetDetails` API endpoint" | same |
| funding | "Funding payments occur at each hour mark." / "When the funding rate is positive, users with long positions pay a funding fee to users with short positions." | [funding](https://docs.lighter.xyz/trading/funding.md) |
| not documented | borrowing or interest on a negative USDC balance under a UTA; enabling a UTA through the API (the account endpoint only reports `account_trading_mode`, "Classic=0 and Unified=1"); a BTC spot market (BTC is not in `assetDetails`, so **no BTC carry on Lighter**) | |

**Extended**

| topic | quote | source |
|---|---|---|
| spot as margin | "Each asset contributes to account equity and available balance at a defined contribution factor." | [unified-margin-and-balances](https://docs.extended.exchange/extended-resources/trading/unified-margin-and-balances.md) |
| factors (table) | USDC 100%, wBTC 90%, ETH 90%, USDT 95% | same |
| factors can change | "Contribution factors may be reviewed and adjusted over time." | same |
| no leveraged spot | "By subtracting Spot Equity in the formula, users are prevented from engaging in leveraged spot trading." | same |
| borrowing | if USDC goes negative, "the user is considered to be borrowing USDC and pays interest on that amount." "Interest on negative USDC balances is charged approximately every 15 minutes." | same |
| borrow rate | "A (rate at 0% utilisation): C / 250 = 3.6%", "B (rate at target utilisation): C / 120 = 7.5%" | [money-market](https://docs.extended.exchange/extended-resources/money-market.md) |
| liquidation order | XVS first, then "Liquidate perpetual positions (first partial and then full)", then "Liquidate spot (first partial and then full)"; "a 1% liquidation fee is paid to the Extended Vault" | [liquidation-logic](https://docs.extended.exchange/extended-resources/trading/liquidation-logic.md) |
| funding | "At Extended, funding payments are charged every hour and are applied to all users with open positions at that time." / "If the funding rate is positive, long positions pay to short positions." | [funding-payments](https://docs.extended.exchange/extended-resources/trading/funding-payments.md) |
| which BTC | the Arc migration page asks users to "authorise Extended to convert your USDT to USDC and your wBTC to cirBTC, the Bitcoin-backed token issued by Circle." ETH "will be held there as wETH" | [migration-from-starknet-to-arc](https://docs.extended.exchange/about-extended/migration-from-starknet-to-arc.md) |

The Extended collateral table still lists wBTC and has no cirBTC or wETH rows. The migration started 22 Oct 2026.
The live API (`/api/v1/info/assets`) is the current source. On 27 Oct it showed:

- `BTCSPOT` is "cirBTC" and `ETHSPOT` is "wETH", both `canBeUsedAsCollateral: true`.
- Both have a risk factor (haircut) of 0.1 and an available-for-trade (contribution) factor of 0.9.

The monitor tracks exactly these fields.

## 3. Setup, step by step (Jenson, by hand)

Capital rule: **$500 for the first pilot**, inside the $2,000 total. One venue, one asset. Lighter ETH is the simplest
choice: it has the cheapest round trip, and ETH/USDC spot (market 2048) and the ETH perp both show a 0 fee on Standard
in `orderBookDetails`.

**Lighter ETH**

1. On the Lighter **web app**, enable the Unified Trading Account on your own account. This is web only: the docs list
   no API route.
2. Deposit USDC. Buy spot ETH on ETH/USDC for about 90% of the pilot, for example 0.19 ETH ≈ $440 at $2,315. Keep the
   rest as USDC.
3. Open a short on the ETH perp of the **same size in ETH**: 0.19 ETH, market or post-only. This is 1x against the spot
   leg. Do not add leverage.
4. Check the account page:
   - Margin usage should be small. With an 80% LTV, the spot counts as about $350 of account value against a $440
     short.
   - The research's stress numbers for a 1:1 position with all capital in spot ETH: adjusted equity stays at 0.60 S or
     more even at ETH +100%. The worst 45-minute ETH move in the data was +10.5%.
5. Leave it. Funding is credited hourly.
6. Exit: close the short and sell the spot in that order, or the reverse within a minute. The round trip costs about
   3.8 bps.

**Extended BTC or ETH**

The steps are the same, with these differences:

- You buy `BTCSPOT` (cirBTC) or `ETHSPOT` (wETH). Spot buys must be fully paid in cash.
- You short `BTC-USD` or `ETH-USD`. The contribution factor is 90%.
- Keep the USDC balance at or above zero: below zero it is a USDC borrow at 3.6%/yr or more, charged every 15 minutes.
- The round trip is 15–20 bps: about 2.5 bps taker fee plus spot slippage.

**Do not:**

- Withdraw unrealised perp profit. On Extended that can push USDC negative and start a borrow.
- Add a second account. Lighter's points terms disqualify multiple accounts.
- Run either leg from a bot in this repo. The live gates are not built for spot balances: `load_specs` refuses spot
  markets outside paper.

## 4. The monitor

```
.venv\Scripts\python.exe tools\carry_monitor.py            one pass, prints the status
explorer.exe lbot-carry-monitor.lnk                         hourly at HH:05 UTC (running since 27 Oct)
.venv\Scripts\python.exe tools\carry_monitor.py --accept [lighter|extended]   accept changed collateral parameters
```

**Output.** Line 1 of `logs/carry/status.txt` is the alert line:

- **ALERT** when a tradable leg's 7-day carry is negative (Lighter ETH, Extended BTC, Extended ETH).
- **ALERT** when a collateral parameter differs from `logs/carry/baseline.json`:
  - Lighter: margin mode, LTV, liquidation threshold, factor or fee, supply caps for ETH and USDC.
  - Extended: collateral flag, active flag, risk factor and contribution factor for BTCSPOT, ETHSPOT and USD.
  - The alert stays until you run `--accept`.
- **WARN** when a venue did not answer, its last funding record is older than 3 h, or it is missing more than 5% of
  the week's hourly records.
- **WARN** when a pass was skipped (free memory under 700 MB) or failed. The line names the reason and ends with the
  last good line. The last table stays below it.
- **OK** otherwise. When a venue's baseline is first set, for example after it was down at the first pass, the OK
  line says so.

`status.json` has the same content. `history.jsonl` keeps one row per hour.

**Suggested actions** (not automated):

- A negative 7-day carry on your leg: look at the 30-day figure. If it is also under about 2%/yr, close the position;
  the spread over a plain stable yield is gone.
- A haircut or LTV change: re-check margin usage the same day.
- A Lighter or Extended outage (WARN for hours): do nothing. The position is hedged and funding is small. Check that
  both legs are still there once the venue is back.

## 5. Risks

- **Venue and parameter risk** is the largest. Both venues are young. Collateral weights and caps are adjustable, and
  UTA is web only. Lighter paused on 17 Oct and lagged on 20 Oct. The spread over a stable yield is only about 2 pp.
- **Funding can turn negative** in a bear market. The six-month sample does not contain one.
- **Costs the headline does not carry:**
  - the 2% (Lighter) or 1% (Extended) collateral liquidation fee, which applies only in a liquidation;
  - the conversion trade;
  - withdrawal fees;
  - tax on every funding payment.
