# Independent audit 1 (fresh-context Sonnet, read-only, commit 4597f10, finished 25 Oct 2026)

Verbatim severity and substance, condensed. The "Fix" column is filled in by the build session; audit 2
re-verifies.

| # | Sev | Finding (auditor's words, condensed) | Fix |
|---|---|---|---|
| 1 | HIGH | Bot cannot start while orphan orders exist: `ex.approver` is wired after `ex.start()`, so `_clear_orphans` raises; every restart dies, orders sit until expiry | Risk gate wired before `start()`; test through `App._build_exchange` with an orphan |
| 2 | HIGH | STOP fallback fails when native cancel-all is *rejected*: `_unmark` restores `open`, `stuck_cancels` only sees `cancelling`; bot retries CancelAll forever | A failed cancel never reverts to `open`; it stays `cancelling` with an expired timer, so per-order cancels go out on the next tick |
| 3 | HIGH | Daily-loss halt not persisted: a restart after a partial recovery (-16 then -14) clears it | Halt persisted with the date; corrupt state file fails closed (pause); `rebase` only when paused, flat and with no orders; state file keyed by account |
| 4 | MED | A hung sendTx (SDK default timeout 300 s) blocks the tick, STOP included | `wait_for(send, 10 s)`, treated as unknown outcome |
| 5 | MED | HTTP 5xx / status 0 treated as definite rejection (ghost orders); nonce errors recognised by code only | 5xx/0 = unknown outcome (keep pending, nonce dirty); nonce errors also by message text; any non-rate rejection marks the nonce dirty |
| 6 | MED | Approvals not re-checked at send time; approvals in one batch cannot see each other | `Approved` carries its time; the adapter drops non-cancel ops that are > 2 s old or arrive while halted; `approve()` counts earlier ops of the same batch (caps and self-cross) |
| 7 | MED | Non-OSError exceptions from send left bad local state | Already fixed in 533d3f7 |
| 8 | MED | Two live bots possible: `Local\` mutex is per logon session; acquire fails open | `Global\` names; testnet/live fail closed (access denied = held) |
| 9 | LOW | Secret filter misses tracebacks and auth tokens; SDK construction errors unscrubbed; `print()` unscrubbed | Filter scrubs `exc_text`; auth tokens registered; SDK errors wrapped and scrubbed; CLI/selftest prints scrubbed |
| 10 | LOW | Live gate only in `App.build`; leverage tx ignores STOP; shutdown race; shared bot.log/console between modes; `requests_per_min` unvalidated; `limiter_free` ignores failure; console kill bypasses limiter; dead code | Adapter refuses real-money envs unless built by the live path; leverage skipped while halted; shutdown pauses first and re-cancels; per-mode log and console files; validation; budget failure skips the send; console kill/flatten act through the engine; dead code removed |
| P1 | PLAUS | Batch quota: if each tx in a sendTxBatch counts toward 60/min, the bot under-counts | Limiter now counts every transaction (conservative default, `limits.count: tx`); testnet item to check |
| P2 | PLAUS | Local price/size desync after async modify rejection | Reconcile overwrites price/size of open orders from REST |
| P3 | PLAUS | Adapter only run against the fake venue | Unchanged: `selftest` on testnet is the check (go-live checklist) |
| P4 | PLAUS | Equity between polls ignores fills since the poll | Fills since the last poll are marked to market too |

Invariants the auditor considered verified (with the caveats above): no order without `approve()`; no self-cross;
live gate; STOP; daily loss; secrets (private key never exported or logged).
