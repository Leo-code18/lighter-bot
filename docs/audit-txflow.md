# Independent audit of the TxFlow adapter (fresh-context Sonnet, read-only, commit 7d1b6fc, 25 Oct 2026)

**Scope.**
- Files: `lbot/txflow_exchange.py`, `txflow_signer.py`, `txflow_marketdata.py`, `txflow_selftest.py`, and the wiring in `app.py`/`config.py`.
- Method: the TxFlow docs, plus repro scripts against a fake venue.
- Severity and substance are the auditor's, condensed.
- "Unverified" means the result depends on venue behaviour the docs do not state; it needs a testnet check.

Fixes and one regression test per finding are in `tests/test_txflow_audit_fixes.py`.

| # | Sev | Finding (condensed) | Fix |
|---|---|---|---|
| F1 | HIGH | A TxFlow 429 (per-second bucket, nothing executed) triggered Lighter's 60 s ban. That blocked even STOP cancels (116 s in the repro), counted toward the rate halt, and used up the stuck-cancel back-off without sending | Cancels that meet a 429 are retried inside the adapter after Retry-After (max 2 s, 3 tries, fresh nonce). Other 429s report `retry_after`, and the engine backs off that long, not 60 s (Lighter keeps 60 s). `stuck_cancels()` is pure: the timer moves only when a cancel is sent. A local 8 req/s bucket sits in front of /exchange |
| F2 | MED (unverified) | modify2 total = `origSz - sz + wanted` trusts what `origSz` means after a modify2. If it stays at the placement size, a shrunk order could be re-grown to 2.5x | `origSz` is no longer read. Filled = total we last sent minus the venue's remainder, corrected from `filledAmount` at every reconcile. The selftest prints `origSz`/`filledAmount` after a shrink |
| F3 | MED (unverified) | The docs do not say whether modify2 re-checks post-only. An amend into the spread might take liquidity | A modify that would land within 0.5 bps of the opposite best goes out as a cancel. The engine then re-places post-only (Alo), which the venue rejects if it crosses |
| F4 | MED | `alt` (old price kept for the gate) was set only on unknown outcomes. "Accepted" is not "executed", so the gate could under-count a modify that later failed | Every sent modify keeps the old price counted until an orderUpdate shows the new price (or reconcile settles it) |
| F5 | MED (unverified) | One bad entry might void a whole cancel batch (the kill path) | A refused multi-order cancel falls back to one cancel per order at once. Orders the venue has named are cancelled by oid |
| F6 | MED | STOP, kill and shutdown only cancelled orders the adapter knew. Orders only the venue knew could survive, and TxFlow orders never expire | Reconcile every 5 s while halted, and within 10 s when an order stays unconfirmed. `stop()` reads the venue and cancels everything still resting on our markets (`sweep`) |
| F7 | MED | An empty or unparseable `accountValue` kept the bot "healthy" on a stale equity. A 50% move did not trigger the loss halt in the repro | Equity and its mark baseline move only on a usable value. `healthy()` goes False (quotes pulled) when equity is over 2 min old |
| F8 | MED | The fill-gap start was detection time, not the last frame. The refill was one-shot, ignored `hasMore`, and closed the gap too early | The gap starts at the last frame received. The refill pages through `hasMore` and repeats until two refills at least 15 s after the reconnect. Silent-socket deadline cut from 30 s to 20 s |
| F9 | MED | /ws has no subscribe ack, and a dropped frame (RISK_RATE_LIMITED) can silently lose a subscription | An error frame restarts the socket and re-subscribes. An order unconfirmed for more than 8 s triggers a reconcile |
| F10 | MED | The fill-history cutoff used the local clock; there was no skew check | Start refuses more than 20 s of skew against `clearinghouseState.time`; the cutoff uses venue time |
| F11 | LOW | The position "venue wins" rule counted pushes, not time, so a fill could be counted twice | The venue wins only after a disagreement lasts 3 s with no fill of that market in between |
| F12 | LOW | A null or empty `frontendOpenOrders` answer dropped every order as a ghost; no paging | A null answer is an error. An order must be missing from two consecutive reads before it is dropped. Paging (200 per page) |
| F13 | LOW | Orphan cloid `lb007` mapped onto our `lb7`; trigger/TP-SL rows were registered and blocked the flatten | Only canonical cloids are ours; known orders are cancelled by oid. Trigger/TP-SL rows are left alone with a warning |
| F14 | LOW | The market maker did not refuse to start while the delta-neutral bot (also TxFlow) ran | Testnet/live TxFlow start is refused while the DN bot's mutex is held: one bot per TxFlow account |
| F15 | LOW | One malformed push killed the account stream; `instrumentId: null` dropped a fill silently | Per-message error handling; instrument names (`BTC-USDC`) resolve when the id is missing |
| F16 | LOW | A 10 s send timeout inside the tick could stall STOP for up to 30 s | 4 s, and 12 s only for startup actions that wait for execution |
| F17 | LOW | The secret filter was case-sensitive; the key object's repr is the hex key | Lower-case and upper-case forms are registered; the key object is wrapped with a hidden repr |
| INFO | - | `require_approved` checked the type only (forgeable via `__new__`) | It now also checks the mint token |
| INFO | - | Selftest never exercised a fill | Step 7: a joined post-only bid that fills (PASS or SKIP), userFills tid/side cross-check, reduce-only IOC close |
| INFO | - | The feed's stale `last_msg` after a reconnect | Reset on connect |

**Invariants the auditor checked and could not break:**
- Approved-only, including internal cancels;
- self-cross (pending, cancelling and alt prices counted);
- the live gate (all bypass attempts refused, written-permission flag included);
- secrets;
- signing bytes, low-S, nonces.

The kill path and the daily loss were not fully met before F1, F5, F6 and F7. Those fixes are above, and the re-verification audit is in the next section.

## Re-verification (fresh-context Sonnet, read-only, commits 1f7abd6 and 2ecbdcd, 25 Oct 2026)

The re-verification audit checked every fix again: 14 fully fixed, 3 partly (F4, F6, F8, F11 and F15 had gaps). It also found 11 new problems, none HIGH. All six invariants were confirmed, and the Lighter path is unchanged (60 s back-off when no Retry-After is given). The follow-up fixes have regression tests at the end of `tests/test_txflow_audit_fixes.py`.

| # | Sev | Finding (condensed) | Fix |
|---|---|---|---|
| N1 | MED | `alt` was set after the HTTP answer, so an orderUpdate that arrived earlier could not clear it. The gate also SUMMED old and new notional, so inventory-side modifies drew vetoes (378 in 180 s in a repro) | `alt` is set before the send. The caps count the larger of the two versions of one order, not both; the self-cross check still sees both prices |
| N2 | MED | The final sweep ignored its own result: under 429s or a rejection, orders stayed resting silently | The sweep re-reads and re-cancels until the venue lists none, for 12 s. It then logs an ERROR with the number left, and also logs when no gate is wired |
| N3 | LOW-MED | A lost Filled/Canceled update left a ghost for about 2 reconciles; that side's quote was dead, with 105 "Order not found" sends | An "Order not found" answer counts as a miss and triggers a reconcile at once |
| N4 | LOW | A rate-limited cancel used up its back-off (8/16/32/60 s) | A 429 does not count as a try |
| N5 | LOW | Retry-After was uncapped (1e9 would block cancels forever) | Capped at 5 s |
| N6 | LOW | The gap refill used local time while up to 20 s of skew is allowed | The skew is measured at start and the refill window is in venue time |
| N7 | LOW | With steady fills, a real position mismatch could last forever | The venue wins after 60 s of disagreement whatever the fills |
| N8 | LOW | Reconcile ran every second for 15 s after each reconnect, and the WS back-off reset at every connect | One immediate refill, then every 15 s. The back-off resets only after a connection holds for 30 s |
| N9 | LOW | A non-JSON frame dropped the socket | Skipped with one warning |
| N10 | LOW | `held_elsewhere` said "free" when an elevated process held the mutex | Access denied counts as held, as in `acquire` |
| N11 | LOW | `alt` kept only the last old price in a modify chain | A modify while one is unconfirmed goes out as a cancel, so there is never a chain |
| - | - | Found while fixing N1: orphans were registered with tag "quote", so the engine could have tried to modify them | Orphans are tagged "orphan"; the engine only manages its own quotes |

**Still open: TxFlow testnet checks.** No fake venue can settle these:
- F2: what `origSz` means after modify2;
- F3: does modify2 re-check post-only;
- F5: is a cancel batch with one bad entry refused as a whole;
- do orderUpdates report modifications?
