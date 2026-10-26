# Independent re-check: raw recording format and ground rules

You are re-measuring a claim from raw data with YOUR OWN code. Do not read or import anything under
`tools/orderflow_*.py` and do not read anything else in `research/` (this brief excepted): those hold the original analysis, and the point
is an independent number. Write your scripts under the scratchpad / a temp folder, NOT in the repo. Pure Python only
(no numpy / pandas installed; do not install anything). Do not place orders, do not touch any account, key or `.env`:
this is offline analysis of files. Use the venv's Python for speed if you like: `.venv\Scripts\python.exe`.

## Data

Folder: `C:\Users\JensonRadjawali\Downloads\lighter-bot\logs\orderflow-final\` (4.2 h, 26 Oct 2026 15:26 to 19:38 SGT,
continuous; read-only, do not modify). Local receive time on ONE clock is the only time axis; use it for every venue.

- `meta.json`: market ids and decimals. `rh` = Lighter on Robinhood: BTC, ETH, SOL, LIT (symbol -> market_id, price_dec,
  size_dec). `binance` = list of symbols; index `i` in the Binance file is the position in that list.
- `rh.jsonl.gz`: one JSON object per line, `{"t": recv_time_seconds, "m": <raw Lighter websocket message>}`.
  - `m["type"] == "subscribed/order_book"`: full snapshot. `m["channel"]` is `"order_book:<market_id>"`;
    `m["order_book"]` has `asks` / `bids` = lists of `{"price": "123.4", "size": "0.5"}` and a `nonce`.
  - `m["type"] == "update/order_book"`: DELTA. Same shape with only changed levels (size `"0"` or 0 = level removed),
    plus `begin_nonce` and `nonce`. A delta is valid only if its `begin_nonce` equals the previous message's `nonce`
    for that market; otherwise the book is broken: mark it invalid and ignore deltas until the next
    `subscribed/order_book` snapshot for that market (the recorder resubscribes, the snapshot is in the file).
  - `m["type"] == "update/trade"`: `m["channel"] == "trade:<market_id>"`, `m["trades"]` = list of
    `{"price", "size", "trade_id", "timestamp"(ms), "is_maker_ask"(bool), ...}`. `is_maker_ask == true` means the
    resting order was an ask, so the AGGRESSOR BOUGHT. Ignore `subscribed/trade` (history). De-duplicate by `trade_id`.
- `bn.jsonl.gz`: Binance USDT-perp, one JSON ARRAY per line: `[t, "b", i, bid, bid_size, ask, ask_size, T_ms]` for a
  book-ticker update, `[t, "a", i, price, qty, buyer_is_maker(0/1), T_ms]` for a trade (`buyer_is_maker == 1` means the
  aggressor SOLD). `t` is the local receive time.
- `tx.jsonl.gz`, `conn.jsonl`: not needed.

A snapshot/update of one market can be several thousand levels deep on one side: keep a dict price -> size per side and
find the best level with `max`/`min` over the keys only when you sample (not on every message), or maintain it smartly.
Sampling the book on a fixed grid (e.g. every 0.1 s, state as of that instant, no look-ahead) is fine and faster.

## Costs and venue rules to use

- Lighter-RH Standard account: fee 0 on both sides. A taker order sent at time T reaches the book at T + 0.3 s (300 ms
  speed bump) and fills against the book AS OF T + 0.3 s. Cancels also take 0.3 s.
- Treat the touch as sufficient liquidity (orders of about $100 notional).

## Report

Give plain numbers: the exact definitions you used (any choice you had to make that the brief does not fix), sample
sizes, and the results as small tables. State clearly anything you could not reproduce or any bug/ambiguity you hit in
the recording itself. Do not editorialise about whether the result "should" be positive or negative.
