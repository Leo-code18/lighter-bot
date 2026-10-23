# Lighter points-farming bot: decision brief

Date: 2026-10-23. Scope: read-only research (docs, public API reads, public sheets). No accounts, no keys, no trades.
Working capital: **US$2,000** (Jenson, via orchestrator). Resident: Singapore. Money: real.

Evidence tags: **C** = confirmed on an official page or by my own direct API read today; **R** = reported by a third party; **E** = my estimate or model (assumptions stated); **U** = unknown.

---

## 0. Verdict

**NO-GO on "farm Lighter points from Singapore". Do not build the live bot.**

| Hard gate | Result | Tag |
|---|---|---|
| Singapore eligible for the points program? | **No.** The only live points program (Lighter on Robinhood Chain Points, terms effective 10 Aug 2026) lists **Singapore (SG)** as restricted "for both the Points Program and perpetual futures trading" | C |
| Is there a points season on Lighter mainnet (app.lighter.xyz) today? | **No.** The docs list no mainnet points program. Seasons 1+2 ended with the LIT airdrop on 30 Dec 2025. A mainnet "Season 3" is unannounced | C (docs), R (airdrop date) |
| Singapore blocked on mainnet trading? | Not named in the mainnet Terms of Service (last updated 29 Dec 2025). IP logged "to enforce access restrictions". KYC not mentioned | C (absence) |
| Wash trading / self-trading | Banned in the points terms and the ToS. Self-trade prevention is built into the matching engine. The strategies below never cross our own orders | C |
| Multiple accounts | Banned as Sybil activity. One account only. Sub-accounts of one L1 address are a single owner but we do not use them to split activity | C |
| Volume cycling to farm points | Even where eligible, the points terms call "activity primarily intended to farm points rather than participate in markets" ineligible. Pure volume churn is the exact target | C |

What is left that is real: the **Liquidity Partner Program (LPP)** on mainnet pays weekly LIT to market makers (section 2). At $2k the expected payout is single or low double-digit dollars a week, before adverse selection, and Singapore eligibility for LPP payouts is not stated anywhere I could find (**U**). Not worth a live build at this size.

### What Jenson must decide

| Decision | My recommendation |
|---|---|
| Drop Lighter points farming for a Singapore resident? | Yes. Nothing to farm that Singapore may legally earn |
| If he wants to keep a toe in: LPP market making on **LIT/USDC spot** or SOL perp | Only as a **testnet-only** build first. Live pilot cap **$500**, only after Lighter confirms in Discord #support that Singapore residents are eligible for LPP payouts |
| Capital | $2k is below any size where a points-style program pays for itself after costs. Keep it out of this unless the eligibility answer is yes |
| Risk limits if he goes ahead | Leverage cap 2x on Lighter, 3x on a hedge leg, daily loss stop $40 (2% of capital), kill on any Sunday maintenance window, no overnight inventory beyond $500 notional |
| Strategy | Passive quoting only (post-only), no delta-neutral volume cycling (cost, section 5) |

---

## 1. Points program now

| Item | Finding | Tag | Source (fetched 2026-10-23 unless dated) |
|---|---|---|---|
| Mainnet points season | None listed in the docs. Programs page lists four items: Lighter on Robinhood Chain Points, Referral, Liquidity Partner Program, Partner Attribution | C | [docs index](https://docs.lighter.xyz/llms.txt), [programs](https://docs.lighter.xyz/programs/readme.md) |
| Mainnet app check (23 Oct, built-in browser, not connected) | `app.lighter.xyz/points` returns 404. Menu: Trade, Portfolio, Public Pools, Staking, Binary Options, Referrals, Leaderboard (a PnL ranking, "ranked by profit"), plus tools. No points or rewards page | C | https://app.lighter.xyz/leaderboard |
| LIT token / airdrop | LIT launched 30 Dec 2025; 25% of supply (250M LIT) went to Season 1+2 participants; a further 25% is reserved for "future points, seasons, partnerships and growth incentives" | R | [CoinDesk 2025-12-30](https://www.coindesk.com/markets/2025/12/30/lighter-dex-launches-lit-token-with-25-airdrop), [Cointelegraph](https://cointelegraph.com/news/lighter-lit-tokenomics-split-community-reaction) |
| Mainnet "Season 3" | No announcement found. Talk is third-party speculation from Dec 2025 | R | [DataWallet 2026-10-15](https://www.datawallet.com/crypto/lighter-explained) |
| Robinhood Chain points | A separate exchange ("Lighter RH", chain ID 466324, own accounts, balances, API keys). Real-time points plus a weekly drop each Friday (first 21 Aug 2026). No end date. No formula: "may change over time" | C | [points terms](https://docs.lighter.xyz/programs/lighter-on-robinhood-chain-points.md), [RH overview](https://docs.lighter.xyz/developers/robinhood-chain/overview.md) |
| What earns points | Not published. Reports: 2x via Robinhood Wallet, 1x via the web app, referral boost, weekly category/hedge bonuses (one author, unverified) | R | [airdrops.io longread 2026-09-14](https://api.fxtwitter.com/airdrops_io/status/2099447351978983529) |
| Points per $ volume / $ per point | No official data for the live program. One author's speculation: $26-75 per point, farming cost $3-5 per point. Season 1/2: about 12.5M points converted at "1 point = 20 LIT" (roughly $44-50 per point at $2.2-2.5 per LIT, my arithmetic on reported figures). Treat all as noise | R | same; [Tokenomist](https://tokenomist.ai/research/lighter-lit-tokenomics-robinhood-hype-a-real-burn-and-the-december-2026-cliff-2) |
| Season 2 structure (closed) | 250k points a week: 200k retail, 50k market making, market making limited to Premium accounts | R | [ALEA Research, Dec 2025](https://alearesearch.substack.com/p/lighterxyz) |
| Referral (fees, not points) | Bronze 10% kickback, Silver 20%, referee 10% fee rebate; applies to paid account types only | C | [referral program](https://docs.lighter.xyz/programs/referral-program.md) |

### Rules and detection (Robinhood points terms, effective 10 Aug 2026)

Ineligible and subject to "point adjustments, disqualification, or removal": wash trading; self-trading "or trading between commonly controlled accounts"; "artificially inflating trading volume or liquidity"; spoofing/layering; operating "multiple accounts to earn additional points"; "Activity primarily intended to farm points rather than participate in markets"; "Using bots, scripts, or automated systems to manipulate Program metrics". Lighter "may... Reverse previously awarded points", checks "may occur at any time during the Program or after it has concluded", and visible points are "not... permanently approved". (C, [points terms](https://docs.lighter.xyz/programs/lighter-on-robinhood-chain-points.md))

Bots as such are not banned: the API is public, Premium is documented as "Suitable for HFT". The mainnet ToS lets the company suspend access for "Price manipulation or market interference" and "Any other activity deemed suspicious". (C, [ToS](https://lighter.xyz/terms)) In Dec 2025 Lighter said it was "running data science to remove Sybil, self-trading, and wash-trading points" (R, [Cointelegraph 2025-12-23](https://cointelegraph.com/news/polymarket-odds-lighter-airdrop-surge-hyperliquid-lit-usdc)).

### Liquidity Partner Program (the one live mainnet incentive)

Source: [LPP docs](https://docs.lighter.xyz/programs/liquidity-partner-program.md) and the public [LPP v2 sheet](https://docs.google.com/spreadsheets/d/1_Jr4C94Q-F2DsVar_Tmc15SBGLc-lSVCjwgkQ6f_3po/htmlview), read 2026-10-23. All C unless noted.

- Needs an active Premium/Advanced account. Only resting orders at randomized snapshots (about every minute) count. Reward per snapshot = eligible liquidity x exponential distance-from-touch multiplier x volatility multiplier. Half the reward goes to bids, half to asks. Weekly payout in LIT every Monday.
- Pool this week (19-26 Oct): **22,000 LIT** (about $74k at $3.36) across 540 weight points; 1 weight point = 40.7 LIT. **BTC and ETH perps are not rewarded.** Rewarded crypto: SOL, HYPE, ZEC (weight 20 each = 814.8 LIT), LIT/USDC spot (weight 20, "Short Term"), plus RWA/index/stock perps (US100, US500, WTI at 25; many stocks at 10).
- Who got paid last week (12-19 Oct): **105 wallets, 23,112 LIT**. Top wallet 11,122 LIT (48%); top 5 = 75%; top 10 = 87.5%. Median 11.3 LIT (about $38); 52 wallets under 10 LIT; smallest 1.06 LIT. SOL: 43 wallets split 915 LIT. HYPE: 41 wallets, 923 LIT. LIT/USDC: 15 wallets, 919.5 LIT.
- Minimum book sizes and spread ranges per asset are said to be in the sheet, but the weekly tab shows only symbol, weight, type and reward (**U**).
- Geo eligibility for LPP payouts: not stated (**U**).

---

## 2. Eligibility

| Instrument | Clause | Singapore | Source |
|---|---|---|---|
| Robinhood points terms, section 6 "Restricted Regions" | "For both the Points Program and perpetual futures trading on Lighter on Robinhood Chain, the following countries and regions are restricted:" Belarus, Canada, China, Cuba, Iran, Myanmar, North Korea, Russia, **Singapore (SG)**, South Sudan, Sudan, Switzerland, Syria, Ukraine, United Arab Emirates, United Kingdom, United States, Venezuela | **RESTRICTED** | [points terms](https://docs.lighter.xyz/programs/lighter-on-robinhood-chain-points.md) (C) |
| Mainnet ToS, preamble (last updated 29 Dec 2025) | "OUR SERVICES WERE NOT DEVELOPED FOR, AND ARE NOT AVAILABLE TO PERSONS OR ENTITIES WHO RESIDE IN, ARE LOCATED IN, ARE INCORPORATED IN, OR HAVE A REGISTERED OFFICE OR PRINCIPAL PLACE OF BUSINESS IN THE UNITED STATES OF AMERICA, CANADA, THE UNITED KINGDOM, CHINA, NORTH KOREA, RUSSIA, UKRAINE, CUBA, IRAN, VENEZUELA, SUDAN, BELARUS, MYANMAR OR SYRIA." | Not named | [ToS](https://lighter.xyz/terms) (C) |
| Mainnet ToS, airdrop clause | "you are not eligible to participate in the Airdrop if you are a Prohibited Person"; Lighter decides eligibility "in our sole discretion" | n/a | same |
| Mainnet ToS, data | "We may log your IP address through the Interface in order to enforce access restrictions." No KYC, VPN or proxy wording | n/a | same (C, absence) |

Reading: the Robinhood list adds four places beyond the mainnet ToS list (Singapore, South Sudan, Switzerland, UAE). Mainnet could add Singapore to a future program's terms at any time ("sole discretion"). A Singapore resident using a VPN would still be a resident under both documents, so that is out. The brief assumes no VPN and no misstating of residence.

Residual doubt: the ToS page says "last updated 29 Dec 2025" but one fetch showed page metadata of 20 Aug 2026. I could not confirm whether the text changed (**U**). The app also did not block my pane's page load (no wallet connect attempted), which proves nothing about Singapore.

---

## 3. Costs

### Fees (mainnet)

| Tier | Maker | Taker | Taker delay | Cancel/modify delay | Post-only delay | REST / sendTx per min | Sub-accts |
|---|---|---|---|---|---|---|---|
| Standard (default) | 0 | 0 | 300 ms | 300 ms | 0 ms | 60 / 60 | 4 |
| Plus | 0.5 bps | 0.5 bps | 300 ms | 300 ms | 0 ms | 24,000 weighted / 4,000 | 16 |
| Premium/Advanced, 0 LIT staked | 0.40 bps | 2.80 bps | 140 ms | 0 ms | 0 ms | 24,000 weighted / 4,000 | 64 |
| Premium at 500k LIT staked | 0.28 bps | 1.96 bps | 140 ms | 0 ms | 0 ms | 24,000 / 72,000 | 64 |

C. Sources: [trading fees](https://docs.lighter.xyz/trading/trading-fees.md), [account types](https://docs.lighter.xyz/developers/reference/account-types.md), [rate limits](https://docs.lighter.xyz/developers/reference/rate-limits.md). Extras: TWAP orders on Standard charge 1 bp; liquidations take up to 1% (to the insurance fund). A Standard account in the Robinhood exchange has a 200 ms maker delay; mainnet Standard maker delay is 0 ms.

Volume quota (Plus and Premium only): start 1,000 tx; each create, modify or cancel-all uses 1; cancels of single orders are free; +1 per $2 of volume; plus one free tx every 15 s. At zero quota behaviour is undocumented (**U**). That caps a Premium quoter that re-quotes a lot but trades little: 2,000 re-quotes need $4,000 of volume.

Money movement: deposit minimum $5 (Ethereum), $3 on EVM chains/Solana for existing accounts, $10 Bitcoin; no deposit fee stated. Secure withdrawal minimum 1 USDC, to your own L1 address only, live delay about 28 minutes (`/withdrawalDelay` returned 1,693 s). Fast withdrawal USDC only, minimum 4 USDC, 10/hour. Transfer and fast-withdraw fee amounts and L1 gas are not published (**U**). (C, [deposits/withdrawals](https://docs.lighter.xyz/developers/integration-guides/deposits-transfers-and-withdrawals.md))

### Funding

C. [funding docs](https://docs.lighter.xyz/trading/funding.md): hourly, paid at each hour mark, peer-to-peer, no exchange cut. Rate = Binance-style: premium index (sampled once a minute, impact price at 500 USDC / IMR) pulled toward the 0.01% interest rate by up to +-0.05%, capped at +-4% per 8 h (0.5%/h), divided by 8. Paid on index price. Baseline when the book is calm: 0.00125%/h.

| Market | Live funding (1h, 23 Oct) | Baseline-equivalent | Last 30 days (BTC/ETH, agent read via `/fundings`) |
|---|---|---|---|
| BTC | +0.0012%/h (UI/API), longs pay | about 0.029%/day, 11% APR | max 0.0019%/h short; about 87 short hours of 720 |
| ETH | 0.0002-0.0012%/h | same | max 0.0036%/h short; about 111 short hours of 720 |
| LIT | +0.0012%/h (UI, 1hr funding) | same | not pulled |

Funding is not a meaningful cost at $2k: baseline on $3,000 of notional is under $1 a day.

### Spread and depth (my direct reads of `GET /api/v1/orderBookOrders?limit=250`, 23 Oct 12:13-12:22 UTC, three snapshots)

| Market | Spread (bps) | Depth within 10 bps (bid / ask) | Depth within 25 bps | Taker slippage vs mid ($1k / $3k / $10k) | 24h volume | Max lev |
|---|---|---|---|---|---|---|
| BTC | 0.01-0.6 (touch is dust; 1 tick = 0.01 bps) | $7.9-9.6M / $10.6-11.4M | $14-15M / $16M | about 0.0-0.7 bps, noisy | $744M | 50x |
| ETH | 0.3-0.7 | $5.5-6.4M / $5.5-6.9M | $10.6-11.1M / $11.9-12.4M | 0.2-0.35 bps | $476M | 50x |
| SOL | 0.2-0.7 | $1.4-1.8M / $1.6-2.3M | $3.6-3.8M / $5.2-5.3M | 0.1-0.5 bps | $59M | 25x |
| **LIT perp** | **0.3-2.1** | **$20-22k / $24-42k** | **$99-139k / $108-132k** | **$1k: 0.7-3.4; $3k: 1.5-4.6; $10k: 3.5-7.0 bps** | **$16.0M** | **5x** |
| LIT/USDC spot | 5.3 | $3k / $14k | $41k / $37k | not measured | $3.9M | spot |

Slippage includes half the spread. BTC numbers are noisy because the best bid/ask are a few dollars of size, which skews the mid. The research agent's earlier BTC/ETH/SOL reads (via a summarizer, so lower confidence) agree within about 2x.

### Margin and liquidation (C, [contract specs](https://docs.lighter.xyz/trading/contract-specifications.md) as of 2026-10-14)

| Market | Max leverage | IMR / MMR / close-out | Liquidation distance at 2x / 3x / 5x (1/L minus MMR, before fees) |
|---|---|---|---|
| BTC, ETH | 50x | 2% / 1.2% / 0.8% | 48.8% / 32.1% / 18.8% |
| SOL | 25x | 4% / 2.4% / 1.6% | 47.6% / 30.9% / 17.6% |
| LIT perp | 5x | 20% / 12% / 8% | 38.0% / 21.3% / 8.0% |

Partial liquidation starts below maintenance margin: open orders are cancelled, positions are closed with IoC orders at a "zero price", up to 1% liquidation fee. Below close-out the LLP takes over or the position is auto-deleveraged. ([liquidations](https://docs.lighter.xyz/trading/liquidations-and-llp-insurance-fund.md))

### Platform risk (R unless marked)

| Date | Event |
|---|---|
| 2026-10-17 | Pause guardian halted the system for 2 hours (looked like a test) [C, L2BEAT] |
| 2026-10-20 | 4 h 14 m gap in proof submission; 12 gaps in 30 days [C, L2BEAT] |
| 2026-08-09 to 10-18 | Eight Sunday "Network Upgrade" windows of 15-20 min [C, status.lighter.xyz] |
| 2026-02-25 | ARC squeeze: about $8.2M trader loss, LLP lost $75k, profitable shorts partly auto-deleveraged; $40M OI cap added [Cointelegraph] |
| 2025-12-30 | Prover lag blocked withdrawals 4+ hours [Bitget/Odaily] |
| 2025-10-10 | 4.5 h outage; compensation in stablecoins plus points [AMBCrypto] |

Structural (C, [L2BEAT](https://l2beat.com/scaling/projects/lighter)): Stage 0 rollup, "no delay on code upgrades", Stork oracle signatures not verified on-chain, forced-exit only after 14 days of operator failure. Implication for a real-money bot: size it as money you can lose to platform events, keep withdrawals small and frequent, and halt on any Sunday window.

---

## 4. API

| Item | Finding | Tag |
|---|---|---|
| Python SDK | `pip install lighter-sdk`, PyPI 1.1.8 (19 Oct 2026; 1.1.7 same day, 1.1.6 on 30 Sep). One `py3-none-any` wheel (35 MB) that bundles native Go signers via `ctypes`: `windows-amd64.dll`, linux amd64/arm64, macOS. No Windows ARM64. REST client and order calls are async; `WsClient` has no reconnect or own pings | C ([PyPI](https://pypi.org/pypi/lighter-sdk/json), [signer_client.py](https://raw.githubusercontent.com/elliottech/lighter-python/main/lighter/signer_client.py)) |
| Windows | Native DLL since Oct 2025; heap-corruption fix merged 19 Mar 2026; open issue #127 "Could not find C standard library" on Win11. Runtime on this machine is **untested** | C (repo), U (runtime) |
| Breaking changes 2026 | 1.1.7: market index widened int16 to int64 (signers rebuilt); 1.1.4: cancel-all index bug; pin SDK and signer together | C ([releases](https://api.github.com/repos/elliottech/lighter-python/releases?per_page=10)) |
| Other SDKs | Go `lighter-go` v1.0.12 (reference signer), TypeScript WASM signer, Rust/Java/C++ via the shared library | C ([SDK page](https://docs.lighter.xyz/developers/getting-started/sdks.md)) |
| Auth model | API keys, separate from the wallet key. Index 4-254 per account (0-3 reserved for the apps). Registering a key (`ChangePubKey`) needs one L1 wallet signature; trading afterwards never touches the wallet key | C ([API keys](https://docs.lighter.xyz/developers/integration-guides/api-keys.md)) |
| Trade-only / no-withdraw key? | **Not fully.** An API key can trade, cancel, change leverage, and **withdraw, but only to the account owner's own L1 address**. Sending to a third address and fast withdrawals need an L1 signature. So a leaked key cannot send funds to an attacker (withdrawal limit 2/min, 3 per 2 h). The only restricted key type is **maker-only** (Premium only): post-only orders, modify and cancels | C |
| Read-only access | `ro:` tokens (1 day to 10 years), cannot trade or withdraw; create once (cost 23,000 weight) | C |
| Mainnet | REST `https://mainnet.zklighter.elliot.ai/api/v1/`, WS `wss://mainnet.zklighter.elliot.ai/stream`, chain ID 304 | C ([environments](https://docs.lighter.xyz/developers/getting-started/environments.md)) |
| Key REST | `orderBooks`, `orderBookDetails`, `orderBookOrders` (limit 250), `account`, `accountLimits`, `accountActiveOrders` (auth), `trades`, `funding-rates`, `fundings`, `sendTx`, `sendTxBatch` (max 50, about 15 safe), `tx`, `nextNonce` | C |
| WebSocket | Channels `order_book/{id}` (delta every 50 ms, check `begin_nonce`), `trade`, `market_stats`, `account_all`, `account_orders` (auth), `account_tx`. Orders can be sent over WS (`jsonapi/sendtx`). Ping at least every 2 min. Per IP: 255 connections, 500 subscriptions per connection, 200 client messages/min | C ([rate limits](https://docs.lighter.xyz/developers/reference/rate-limits.md)) |
| Rate limits | Standard: **60 requests/min for everything**, 50 pending and 250 active orders (30 per market). Plus/Premium: 4,000 sendTx/min (up to 72,000 with 500k LIT). 429/405 on breach; firewall cooldown 60 s. Authenticated calls count against the wallet, not the IP | C |
| Order types | Limit, market, SL/TP (+limit), TWAP, post-only (TIF 2), IOC, reduce-only, OTO/OCO groups, self-trade modes. `clientOrderIndex` unique across markets. **Scheduled cancel-all** with minimum 5 minutes (no tight dead-man's switch). L1 contract `cancelAllOrders` as last resort | C |
| Nonces | Per API key, strictly increasing; one key per workload; a failed tx can block later ones | C |
| Testnet | **Yes.** `https://testnet.zklighter.elliot.ai`, WS `wss://testnet.zklighter.elliot.ai/stream`, chain ID 300, app `testnet.app.lighter.xyz`. Live on 23 Oct. Only 5 markets (BTC, ETH, SOL perps; ETH/USDC, LIT/USDC spot), zero fees, **different market IDs**. Faucet: not documented (**U**) | C |
| Paper mode | None official. `elliottech/lighter-agent-kit` has a client-side taker-only paper simulator against live books | C |
| Community results | No credible published PnL for any Lighter market-making or farming bot. Hummingbot ships a `lighter_perpetual` connector (v2.15.0, 17 Jun 2026) | C/R |
| Docs conflicts | WS batch size 15 vs 50; whether `account_all` is public or auth-gated; error 52002 "Standard trading limit reached" has no explanation | U |

---

## 5. Strategy cost table (US$2,000)

Assumptions (all E unless stated): capital split $1,000 per venue for (a); everything on Lighter for (b); orders at or above the $10 minimum notional; hedge leg = Hyperliquid at its base tier, 1.5 bps maker / 4.5 bps taker (section 5a); no points value (Singapore excluded) so points per day is **0**. The research found no published points-per-dollar data for any live program. A "round trip" = open plus close on both venues, so $3k notional per leg = $6k of volume per venue.

| | (a) Delta-neutral: Lighter + hedge venue | (b) Passive MM on Lighter, BTC/ETH | (c) LIT perp, either strategy |
|---|---|---|---|
| Leverage I would allow | 3x per leg (notional $3k per leg) | 2x (net inventory cap about $1k notional) | 2x |
| Liquidation distance | Lighter BTC/ETH 32%; hedge leg similar | BTC/ETH 49% | **38%** at 2x (21% at 3x, 8% at 5x): LIT moved -8.4% in the last 24 h |
| Safe daily volume | $12-60k per side (2-10 round trips of $3k, 300 ms taker delay) | $10-50k (fills limited by queue; Standard 60 req/min cap) | $5-20k (depth: $20-40k within 10 bps) |
| Cost per $1M of Lighter volume (the hedge venue trades $1M too) | **$510-600** with Standard + Hyperliquid taker (fee $450 + slippage both legs $60-150). $360-450 at Hyperliquid tier 3 (needs $100M 14-day volume, out of reach). $790-880 if the Lighter leg is Premium taker. About $150 plus slippage if both legs rest as makers, but then leg risk replaces the cost. Funding/basis about $0-10 | **-$50 to -$200 expected**: spread capture is at most 0.05-0.35 bps ($5-35); adverse selection assumed 0.5-2 bps at 300 ms cancel delay; on Premium add 0.4 bps ($40) maker fee | **$150-460** on the Lighter leg alone (1.5-4.6 bps measured at $3k), plus $450+ on a Hyperliquid taker leg |
| Estimated daily cost | **$6-7** at 2 round trips/day ($12k per venue); **$31-36** at 10 round trips/day ($60k per venue) = 1.5-1.8% of capital per day | $0.5-10 expected loss; variance several times that | $1-9 |
| Points per day | 0 (excluded) | 0 (excluded). LPP instead: BTC/ETH not rewarded | 0. LIT perp not in LPP; LIT/USDC spot is |
| Verdict | Burns about 20-50% of capital a month for nothing. Reported Season 1 value was about $0.8 per $1M of volume (section 5a), 450-1,000x below cost | Negative EV on BTC/ETH: Premium fee 0.4 bps is about the whole half-spread; Standard has the 300 ms cancel delay and a 60 request/min cap (about one re-quote per second across all markets), so serious quoting needs Premium | Costs 5-15x more per dollar of volume than BTC/ETH |

### (b2) The only quoting niche with a visible reward: LPP on LIT/USDC spot or SOL perp

| | LIT/USDC spot (market 2049) | SOL perp |
|---|---|---|
| Weekly pool (this week) | 814.8 LIT, about $2.7k, "Short Term" so it can vanish | 814.8 LIT, "Long Term" |
| Wallets paid last week | 15 sharing 919.5 LIT (avg 61 LIT) | 43 sharing 915 LIT (avg 21 LIT) |
| Book near touch | $3k bid / $14k ask within 10 bps; $37-41k within 25 bps | $1.4-2.3M within 10 bps |
| $1k bid + $1k ask at the touch, rough share | about 2-5% of eligible depth (E) | about 0.05% (E) |
| Gross LIT per week at that share | 15-40 LIT, about $50-130 | about 0.4-1.5 LIT, about $1.5-5 |
| Costs / risks | Spot inventory in a token that fell 8.4% today; Premium account needed (0.4 bps maker fee on fills); volume quota 1,000 tx | Adverse selection on fills; same account needs |

Rough. The share arithmetic assumes the weighted share equals your fraction of visible depth, which treats all depth as LPP-eligible and ignores the volatility multiplier and the exponential distance weighting. It is an order-of-magnitude guide, not a forecast. The LIT/USDC line is the only one where $2k could plausibly earn more than a few dollars a week, and it is exposed to the loudest unknown: whether Singapore residents may receive LPP payouts.

### Minimum capital

| Cost type | Amount | Effect |
|---|---|---|
| Fixed costs (deposit minimum, withdrawal minimum, any L1 gas) | Deposit $3-10, withdrawal min 1-4 USDC; gas unpublished (U) | Negligible. Fee, gas and withdrawal costs are not what sets a floor here. The per-dollar costs above do |
| Reward vs variable cost | Points: nothing to earn from Singapore. LPP: roughly proportional to quoted size | If net reward must beat about $10 a week (VPS plus attention), BTC/ETH never qualifies and SOL needs roughly $4-13k of quoted liquidity (E, from the $1.5-5/week at $2k quoted above). LIT/USDC could qualify at $2k if eligible, until the program rotates it out |
| Floor for an honest answer | Not derivable from published data | Run a $500 live pilot only after the Singapore question is answered, and measure the actual LPP payout against the quoted size |

### 5a. Hedge venue for a Singapore resident (only matters if strategy (a) were ever worth running)

MAS context: the Digital Token Service Provider regime (30 Jun 2025) targets Singapore-based firms serving only overseas customers; it is provider-side and does not address an individual using an offshore venue (C, [MAS](https://www.mas.gov.sg/news/media-releases/2025/mas-clarifies-regulatory-regime-for-digital-token-service-providers)). MAS has put Bybit (17 Jun 2026), Hyperliquid (26 Jun 2026) and Bitget on its Investor Alert List: unlicensed, not banned (R, [Fintech News SG](https://fintechnews.sg/133385/crypto/bybit-mas-investor-alert/), [Forklog](https://forklog.com/en/news/singapore-regulator-adds-hyperliquid-to-list-of-risky-platforms)).

| Venue | Singapore status | Base maker / taker | Tag |
|---|---|---|---|
| **Hyperliquid** (best) | Terms exclude US, Ontario and sanctioned places; Singapore allowed per a 2 Oct 2026 summary. I could not open the primary terms (403). No KYC | 1.5 / 4.5 bps; tier 3 (over $100M 14-day) 0.4 / 3.0 | R (status), C (fees: [fees page](https://hyperliquid.gitbook.io/hyperliquid-docs/trading/fees)) |
| **OKX** (fallback) | Singapore users get perps (50x) after a suitability quiz, served by "OKX Financial", which "is not licensed in any jurisdiction". Real KYC. Terms updated 22 Oct 2026 | not read | C ([OKX](https://www.okx.com/en-sg/learn/trade-crypto-spot-perps-expiry-futures-options-in-singapore-on-okx)) |
| Paradex | Terms not retrievable. Retail fees 0 / 0 if allowed | 0 / 0 retail | U (status), C (fees: [Paradex](https://docs.paradex.trade/trading/trading-fees)) |
| dYdX, Backpack, Aster, edgeX | Singapore not named in their published restrictions (Aster, edgeX terms undated or 2026; Backpack perps rules unknown) | dYdX 1.0 / 5.0; Backpack 2 / 5; Aster 0 / 4 | C (absence only) |
| Bybit | Excludes Singapore: "does not offer services to users in Singapore" (18 Jun 2026) | n/a | R |
| Bitget | "Singapore is a restricted jurisdiction" (21 Jul 2026) | n/a | C |
| Gate | Restricted locations include Singapore | n/a | C |
| Binance, Coinbase International, Deribit, Kraken, KuCoin | Not established / report of exclusion | n/a | U/R |

Recommendation: **Hyperliquid** is the best hedge on cost and API, with two caveats (MAS alert listing; primary terms unread). **OKX** is the only major CEX I found that explicitly accepts Singapore perps, through an unlicensed entity. No legal opinion on Singapore law for individuals.

Lessons from earlier farms (R, from the research agent): weights were secret and favoured fees, maker contribution and position time over raw volume; sybil, self-trade and wash points were stripped on Hyperliquid, Aster and Lighter Season 2; Aster's CEO called hedged farmers "opportunistic API traders". Implied Season 1 value, from search-snippet figures (about 8.65M points over about $550B of volume at about $50 per point): **about $0.8 per $1M of volume**. A rough bound only, since the volume included wash volume.

---

## 6. The LIT market (app.lighter.xyz/trade/LIT)

| Question | Answer | Tag |
|---|---|---|
| What is it? | **LIT = Lighter Infrastructure Token**, Lighter's own native token. The page is a **perpetual** (market 120, "LIT" 5x), mark about $3.36, USDC-margined, hourly funding. A spot **LIT/USDC** market also exists (market 2049) | C |
| Price and move | Mark $3.3583, index $3.3586 (12:12 UTC). 24h change -8.5%, 24h range $3.35-3.71 | C (my API read) |
| Volume and OI | 24h volume $16.0M (91,158 trades); open interest $72.5M. OI is 4.5x daily volume, so positioning is heavy relative to flow | C |
| Spread and depth | Spread 0.3-2.1 bps; within 10 bps $20-42k per side; within 25 bps $99-139k; within 50 bps $220-380k | C |
| Fees / funding | 0 / 0 on Standard. Funding +0.0012%/h (baseline) | C |
| Max leverage | 5x (IMR 20%, MMR 12%). Min order $10 notional | C |
| Does LIT earn extra points? | **No points exist for it on mainnet, extra or fewer.** LIT perp is not in this week's LPP list; **LIT/USDC spot is** (weight 20) | C |
| Sensible farming market? | **No.** 5-15x the slippage of BTC/ETH per dollar, 1,000x thinner at 5 bps, a token that fell 8.5% today, 8% liquidation distance at its own 5x cap, and rewards it cannot earn from Singapore. It is the only place where an LPP reward could be large relative to a small book, but that is a different question from points farming | E |

Hedging LIT on another venue is theoretically possible: Binance, Bybit and Hyperliquid list LIT funding on Lighter's cross-venue `funding-rates` endpoint. Those books are likely thin too (**U**). Hyperliquid is the best candidate hedge venue for a Singapore resident (5a), but its LIT book depth was not measured.

---

## 7. Reuse map: predictions-cup-bot to a Lighter bot

Source reviewed: README and docstrings of `pcbot/` (about 12.5k lines, 702 collected tests). The new bot must live in `C:\Users\JensonRadjawali\Downloads\lighter-bot`; nothing in `predictions-cup-bot` is touched.

| Module | Verdict | Notes |
|---|---|---|
| `singleton.py` (named mutex, one live bot) | **Carry over unchanged** | Rename the mutex |
| `run_live.py` (pythonw supervisor, restart on silence, STOP-aware, Explorer launch) | **Carry over, edit constants** | Remove the cutoff date; keep the Explorer-launch rule because Claude restarts kill child processes |
| `ctl.py`, `console.py` file channel (`logs/console-in.txt`, heartbeat) | **Carry over, swap the command set** | Commands become `status`, `pos`, `kill`, `resume`, `quote on/off <market>`; drop `call`, `fv`, `agent` |
| `ratelimit.py` (SlidingWindow) | **Carry over** | Use for Standard 60/min and the volume-quota budget; add a quota counter |
| `risk.py` (halt, kill file, drawdown with two-read confirmation) | **Rewrite the sizing, keep the shell** | `halted()`, kill-file, drawdown pause and veto counters stay. `size()` is prediction-market specific (YES/NO, race caps, ROC); replace with notional caps, net-inventory cap, leverage cap, liquidation-distance guard |
| `executor.py` `Journal` (daily JSONL) | **Carry over** | Event kinds change |
| `executor.py` `Executor` (REST batch writer, idempotency keys, multi-leg arb) | **Rewrite** | Lighter signs locally, uses nonces per API key, `sendTxBatch` max 15 safe, and has no idempotency key; need nonce handling and tx-status checks, not retry-with-same-key |
| `api.py` (REST client, retry rules) | **Rewrite**, reuse retry/backoff ideas | Replace with `lighter-sdk` `ApiClient` and `SignerClient`; retry rules differ (429/405, nonce-aware) |
| `realtime.py` (Supabase Phoenix WS) | **Rewrite**, keep reconnect/backoff skeleton | Lighter WS: JSON, subscribe messages, ping every 2 min, `begin_nonce` continuity check; the Python SDK client lacks reconnect |
| `book.py`, `state.py` | **Rewrite** | YES-normalised books and tournament positions become perp books (integer price/size by decimals), account positions, collateral, margin, liquidation price |
| `model.py` (YES-price convention) | **Rewrite** | |
| `config.py` (.env secrets plus yaml, deep-merge) | **Carry over the mechanism**, new keys | `.env` holds `API_PRIVATE_KEY`, `ACCOUNT_INDEX`, `API_KEY_INDEX` only. Never the wallet key; Jenson registers the API key himself |
| `strategy.py`, `fair.py`, `roc.py`, `election.py`, `steering.py`, `signals/*`, `agent/*` | **Drop** | Prediction-market logic; a quoting strategy is a new module |
| `history/backtest.py`, `tests/replay_sim.py`, `election_replay.py`, `mock_exchange.py` (in-process fake exchange + virtual clock) | **Reuse the patterns** | New fake Lighter (REST + WS + local signing stub) and a book-replay harness. Lighter's testnet is live but has different markets and no faucet documented. Third-party history exists (0xArchive, Tardis since 2026-04-17) |
| Independent audit pipeline | **Carry over as process** | Required for any real-money build |

Effort if it went ahead: about a third of the code (supervisor, singleton, ctl, console channel, rate-limit, journal, config) is reusable; the exchange adapter, state, risk sizing and strategy are new.

---

## 8. Open questions Lighter must answer (Discord `#support`)

1. Are Singapore residents eligible for LPP payouts on mainnet? Is a mainnet points season planned, and would Singapore be excluded?
2. What does a Premium account do when volume quota hits zero?
3. What are the LPP per-asset quoting requirements (minimum book size, maximum spread)?

---

## 9. Caveats

- Sub-agents read most pages through a summarizing fetch tool; wherever a number matters, I re-read it myself (fee tables, ToS clauses, LPP sheet, order books, contract specs). The 12-19 Oct payout figures come from my parse of the public sheet.
- The $-values for LPP use LIT at about $3.36. LIT fell 8.5% on the day; every LPP figure moves with it.
- (a) and (b) costs are modelled, not observed. No Lighter-specific adverse-selection or market-making PnL exists in public sources.
- Nothing here constitutes investment advice; it is an engineering and eligibility assessment.

## 10. Sources

Official: [docs index](https://docs.lighter.xyz/llms.txt); [Robinhood points terms](https://docs.lighter.xyz/programs/lighter-on-robinhood-chain-points.md); [Robinhood Chain overview](https://docs.lighter.xyz/developers/robinhood-chain/overview.md); [LPP](https://docs.lighter.xyz/programs/liquidity-partner-program.md) and its [sheet](https://docs.google.com/spreadsheets/d/1_Jr4C94Q-F2DsVar_Tmc15SBGLc-lSVCjwgkQ6f_3po/htmlview); [referral](https://docs.lighter.xyz/programs/referral-program.md); [LIT utility](https://docs.lighter.xyz/about-lighter/lit-utility.md); [trading fees](https://docs.lighter.xyz/trading/trading-fees.md); [LIT fee credits](https://docs.lighter.xyz/trading/trading-fees/lit-fee-credits.md); [account types](https://docs.lighter.xyz/developers/reference/account-types.md); [volume quota](https://docs.lighter.xyz/developers/reference/volume-quota.md); [rate limits](https://docs.lighter.xyz/developers/reference/rate-limits.md); [API keys](https://docs.lighter.xyz/developers/integration-guides/api-keys.md); [environments](https://docs.lighter.xyz/developers/getting-started/environments.md); [SDKs](https://docs.lighter.xyz/developers/getting-started/sdks.md); [production checklist](https://docs.lighter.xyz/developers/going-to-production/production-checklist.md); [funding](https://docs.lighter.xyz/trading/funding.md); [contract specs](https://docs.lighter.xyz/trading/contract-specifications.md); [liquidations](https://docs.lighter.xyz/trading/liquidations-and-llp-insurance-fund.md); [self-trade prevention](https://docs.lighter.xyz/trading/self-trade-prevention.md); [order types](https://docs.lighter.xyz/trading/order-types-and-matching.md); [ToS](https://lighter.xyz/terms); live trade page https://app.lighter.xyz/trade/LIT; live API reads at `mainnet.zklighter.elliot.ai/api/v1/` (`orderBookDetails`, `orderBookOrders`, `funding-rates`).
Code: [lighter-python](https://github.com/elliottech/lighter-python), [PyPI lighter-sdk](https://pypi.org/project/lighter-sdk/), [lighter-go](https://github.com/elliottech/lighter-go).
Third party: [L2BEAT](https://l2beat.com/scaling/projects/lighter), [status.lighter.xyz](https://status.lighter.xyz), [CoinDesk](https://www.coindesk.com/markets/2025/12/30/lighter-dex-launches-lit-token-with-25-airdrop), [Cointelegraph](https://cointelegraph.com/news/lighter-lit-tokenomics-split-community-reaction), [Cointelegraph ARC](https://cointelegraph.com/news/whale-loses-8-2m-arc-squeeze-lighter-perps-liquidation), [AMBCrypto](https://ambcrypto.com/lighter-dex-to-repay-users-in-stablecoins-after-major-outage-details/), [DataWallet](https://www.datawallet.com/crypto/lighter-explained), [airdrops.io longread](https://api.fxtwitter.com/airdrops_io/status/2099447351978983529), [Hummingbot Lighter](https://hummingbot.org/exchanges/lighter/).
