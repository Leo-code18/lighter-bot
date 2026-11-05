# Quote-skew test: final look (written 5 Nov 2026)

Data: 27 Oct - 3 Nov 2026 UTC, 7 full days + a 6.4 h partial day (3 Nov, supervisor deadline), 160.1 h replayed, public data, paper replay only.
Pre-registration: `research/orderflow-skew-preregistration.md`. Pooled numbers: `research/orderflow-skew-accum.md`.

## What the pre-registered tool says

`tools/orderflow_accum.py` (95% final look, all 8 day files, bootstrap seed 3, 2,000 resamples):

| | change vs base, primary `w2_all_g1+shift1_pull95` | 95% CI |
|---|---|---|
| P&L, $/day | +3.07 | [+0.01, +6.23] |
| 5 s mark-out, bps | +0.08 | [+0.02, +0.13] |

Both lower bounds are above 0, so the rule as coded returns **PROVED**.

## Why that is not a clean pass

The P&L lower bound is +0.014 $/day: it sits on zero. The tool's bootstrap seed (3) is hard-coded, and the pre-registration fixes the number of resamples (2,000) but not the seed. Re-running the same data:

| bootstrap setting | P&L lower bound $/day | verdict |
|---|---|---|
| all 8 files, seed 3, 2,000 resamples (the tool) | +0.01 | PROVED |
| all 8 files, 15 other seed/resample combinations (seeds 1-8, 2,000 and 10,000 resamples) | -0.04 to -0.36 (typically -0.2) | not proved |
| 7 full days only, seed 3, 2,000 resamples | -0.06 | KILLED by the final-look rule |
| 7 full days only, 15 other combinations | -0.09 to -0.34 | not proved |

- The 5 s mark-out condition is robust: lower bound +0.02 to +0.03 bps in every one of the 32 runs.
- The P&L point estimate is stable: +3.07 $/day (8 files) and +3.14 (7 days).
- Honest reading: the skew very probably helps a little (point +$3/day, bound about -0.2 to 0, upper about +6.4), but the pre-registered confidence bar is met by one seed in 16 on the full data and by none on the 7 full days.

## Context that matters for the decision

- The baseline market maker loses money in this replay: about -$9/day pooled on a $500 account (days range from -$24 to -$1.5). With the skew it still loses about -$6/day. The skew cuts the loss; it does not make the bot profitable.
- Fill-level evidence for the mechanism is strong and independent of the bootstrap: the alpha ranks toxic fills with IC +0.221 [+0.201, +0.238] at 5 s over 15,250 fills. The worst 20% of fills by side x alpha lose -1.44 bps at 5 s against -0.44 bps for the rest.
- 5 of 8 days had a positive primary change; day 3 (29 Oct, base hit the -$15 loss halt) contributes +17.8. Without day 3 the pooled gain is about +$0.7/day.

## Decision recorded

No change to the rule and no re-tuning. Mechanical result: PROVED. Evidence quality: marginal (see table). No lbot file has been touched; the optional default-off lbot feature is not built. A forward paper A/B in lbot is the next real test if it is built.
