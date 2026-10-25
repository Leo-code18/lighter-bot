# Independent audit 2 (fresh-context Sonnet, read-only, commit 82ee24c, 25 Oct 2026)

Audit 2 had two jobs:
- re-check every audit-1 fix (all ten confirmed, with the four new problems below folded in);
- hunt for new problems.

It wrote repro scripts against a fake venue. The fixes landed in 62dfebe, with one regression test per finding in `tests/test_audit2_fixes.py`.

N1's severity is the auditor's. The auditor's full report file was not kept, so the N2 to N9 severities are the build session's reading of each finding.

| # | Sev | Finding (condensed) | Fix | Re-verified on current code |
|---|---|---|---|---|
| N1 | HIGH | Kill, then `rebase`, then `resume` cleared a daily-loss halt: the loss limit could be bypassed the same day | `rebase <USD>` only moves the day start by a deposit or withdrawal amount, only when paused, and never while loss-halted. The halt survives `resume` and restarts. | Repro r1: rebase "refused: the daily-loss halt is on"; halted after resume and after restart |
| N2 | MED | Kill path could block about 60 s: nextNonce waited for the request budget inside the send lock | The nonce read waits at most 2 s, then gives up (`Rest.NoBudget`). The cancel is retried on the next tick. | Test `test_nonce_read_does_not_block_when_the_budget_is_gone` (gives up in under 4 s) |
| N3 | MED | A corrupt day-state file paused the bot, but a restart forgot the pause | The pause is persisted; the bad file is kept as `.corrupt-<ts>`; NaN, non-dict or unwritable state counts as corrupt and pauses | Repro r1 (R2): still paused after restart; tests N3 |
| N4 | MED | After a modify with unknown outcome, the gate saw only the new price: self-cross possible against the old one | `LiveOrder.alt` keeps the old price and size; the gate counts both until the venue confirms | Repro r8: "vetoed: self-cross" |
| N5 | LOW | Stuck cancels retried every 4 s forever, burning the 60/min budget | Per-order backoff: 4, 8, 16, 32, then 60 s | Test N5: 3 to 7 sends in 2 minutes |
| N6 | MED | Ghost orders after a WebSocket snapshot; fills during a socket outage were lost | The snapshot prunes orders it does not list; trades newer than the last processed fill still count | Tests N6 |
| N7 | LOW | Auth tokens were added to the secret filter without limit (about 2,900 a day) | Only the newest 16 tokens are kept | Test N7 |
| N8 | LOW | A hand-placed orphan (no client index) could not be cancelled | Cancel by order index | Test N8 |
| N9 | LOW | `dataclasses.replace(approved, op=...)` could forge an `Approved` | The mint token is not an init field and minting uses a registry: `replace` and direct construction raise | Test N9 |

Kill paths re-run on the current code (repro r3, fake venue, 6 resting orders):
- STOP: orders 6 to 0;
- daily-loss flatten: orders 6 to 0, then 1 IOC;
- console flatten: orders 6 to 0, then 1 IOC;
- console kill: orders 6 to 0.

Secrets (repro r9):
- the key and auth tokens are absent from the log and the journal;
- the `Creds` repr is masked.

The repro-r9 count of 2,880 "secrets" comes from the script calling the old `register()` directly. Production uses `register_token()`, which keeps 16 (test N7).

The TxFlow adapter is audited separately: `docs/audit-txflow.md`.
