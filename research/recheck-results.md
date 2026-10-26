# Independent re-check results (two Sonnet subagents, 26 Oct 2026)

Each got `research/recheck-brief-common.md` plus one task, wrote its own code from the raw recording (no access to my tools or
results), and reported back. Condensed here; the comparison with the main analysis is in `orderflow-report.md` section 6.

## A. Taker round trips on Lighter-RH (fee 0, 300 ms delay), threshold from the other half

| Spec | Half | n | Mean net (bps) | SE | Win | Mean gross (bps) |
|---|---|---|---|---|---|---|
| S1 BTC, Binance 0.3 s return, 30 s hold | 1 | 194 | -0.075 | 0.306 | 49% | +0.733 |
| | 2 | 67 | -0.431 | 0.253 | 37% | +0.358 |
| | all | 261 | -0.167 | 0.237 | 46% | +0.637 |
| S2 ETH, 5 s signed flow contrarian, 30 s hold | 1 | 59 | +0.524 | 0.740 | 46% | +1.893 |
| | 2 | 44 | -0.794 | 0.456 | 41% | +0.542 |
| | all | 103 | -0.039 | 0.469 | 44% | +1.316 |
| S3 BTC, top-of-book imbalance, 5 s hold | 1 | 174 | -0.735 | 0.134 | 25% | +0.087 |
| | 2 | 68 | -0.842 | 0.093 | 10% | -0.028 |
| | all | 242 | -0.765 | 0.100 | 21% | +0.055 |

Median spread over the file: BTC 0.835 bps, ETH 1.330 bps. Random-direction trades with the same holds net minus the mean
spread (BTC 30 s -0.800, ETH 30 s -1.291, BTC 5 s -0.803). Skip-rule variants moved the means by at most 0.1 bps for S1 and S2
(S3 -0.77 to -0.50 without the $100 touch filter). Caveats it found: the Binance 0.3 s return is exactly 0 at 88.7% of
decisions (sparse book-ticker updates), so thresholds differ between the halves; S3's top-5% imbalance trigger fires mostly on
dust touches (75% fail the size check); trade messages sometimes arrive seconds after their exchange timestamp.

## B. Does an order-flow score computed before a passive fill predict its mark-out? (static +/-3 bps quotes, 20 s windows)

OLS on 5 features, fitted on one half and scored on the other, both directions. 520 fills (BTC 181, ETH 339).

| | n | Spearman vs 5 s mark-out [95% CI] | vs 30 s [95% CI] |
|---|---|---|---|
| BTC | 181 | +0.063 [-0.129, +0.228] | +0.115 [-0.057, +0.283] |
| ETH | 339 | +0.111 [-0.016, +0.221] | +0.071 [-0.073, +0.201] |
| Pooled | 520 | +0.083 [-0.033, +0.174] | +0.085 [-0.042, +0.178] |

Worst 20% of fills by side x alpha vs the rest: 5 s mark-out -0.945 vs -0.489 (diff -0.456 [-1.11, +0.18]); 30 s -1.436 vs
-0.735 (diff -0.701 [-2.22, +0.45]). By scored half: first half IC +0.121 / +0.161 (n=372), second half -0.002 / -0.102
(n=148). Out-of-sample R-squared of the score: 2.2 to 2.3% BTC, 0.9% ETH.
