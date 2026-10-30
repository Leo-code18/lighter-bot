# XMR basis timing (dn.entry.basis_k) on the full history

9 trades of the bot's rule over 13.6 months (1.5x, $1,000 a leg); 300 random hours; 2 event(s) skipped for missing minutes. Gain = timed fill vs immediate fill, bps of one leg (positive = timing helped), after the carry a full wait costs.

| Events | k | n | Mean gain (bps) | 95% CI | Median | Better / worse | Mean wait (min) | Waited the full 60 min |
|---|---|---|---|---|---|---|---|---|
| rule entry | 0.5 | 9 | +23.01 | +-21.10 | +23.10 | 56% / 11% | 13.8 | 11% |
| rule entry | 1 | 9 | +52.81 | +-33.88 | +57.37 | 89% / 11% | 19.4 | 11% |
| rule entry | 1.5 | 9 | +55.96 | +-47.62 | +62.37 | 78% / 22% | 29.6 | 22% |
| rule entry | 2 | 9 | +51.65 | +-45.55 | +65.25 | 67% / 33% | 37.3 | 44% |
| rule exit | 0.5 | 9 | +27.21 | +-37.80 | -0.00 | 44% / 11% | 22.9 | 22% |
| rule exit | 1 | 9 | -2.41 | +-62.92 | +2.19 | 56% / 33% | 33.1 | 44% |
| rule exit | 1.5 | 9 | -0.48 | +-74.32 | -0.00 | 44% / 44% | 43.9 | 56% |
| rule exit | 2 | 9 | -6.31 | +-74.65 | -0.00 | 44% / 44% | 50.3 | 78% |
| random entry | 0.5 | 299 | +18.74 | +-8.85 | +12.42 | 64% / 10% | 13.9 | 11% |
| random entry | 1 | 299 | +23.66 | +-11.26 | +17.44 | 71% / 17% | 23.9 | 23% |
| random entry | 1.5 | 299 | +23.32 | +-12.04 | +21.13 | 68% / 27% | 34.6 | 41% |
| random entry | 2 | 299 | +20.28 | +-12.90 | +13.99 | 60% / 37% | 43.9 | 59% |
| random exit | 0.5 | 299 | +21.60 | +-7.89 | +9.36 | 61% / 9% | 14.7 | 10% |
| random exit | 1 | 299 | +22.25 | +-10.52 | +14.78 | 65% / 18% | 25.8 | 26% |
| random exit | 1.5 | 299 | +21.08 | +-10.64 | +15.68 | 65% / 27% | 36.7 | 42% |
| random exit | 2 | 299 | +13.42 | +-10.90 | +10.50 | 62% / 36% | 46.3 | 65% |

k = 0.5: the rule's 18 entries and exits together gain $+45.20 over 13.6 months = $+3.33 a month at $1,000 a leg

k = 1: the rule's 18 entries and exits together gain $+45.36 over 13.6 months = $+3.34 a month at $1,000 a leg

k = 1.5: the rule's 18 entries and exits together gain $+49.93 over 13.6 months = $+3.67 a month at $1,000 a leg

k = 2: the rule's 18 entries and exits together gain $+40.81 over 13.6 months = $+3.00 a month at $1,000 a leg

## The same rule on the paper bot's own basis (dYdX mid / Lighter mid, 30 s status lines)

8251 samples in 3 segment(s), 27 Oct 15:36 to 30 Oct 17:56 SGT; a decision every 10 min after 3 h of warm-up, as an entry and as an exit (no carry adjustment).

| Side | k | n | Mean gain (bps) | 95% CI | Better / worse | Mean wait (min) |
|---|---|---|---|---|---|---|
| entry (sell dYdX) | 0.5 | 353 | +14.52 | +-2.09 | 78% / 0% | 4.8 |
| entry (sell dYdX) | 1 | 353 | +20.61 | +-2.78 | 88% / 5% | 13.9 |
| entry (sell dYdX) | 1.5 | 353 | +23.66 | +-3.56 | 86% / 9% | 23.6 |
| entry (sell dYdX) | 2 | 353 | +23.47 | +-3.96 | 82% / 16% | 33.5 |
| exit (buy dYdX) | 0.5 | 353 | +16.37 | +-2.20 | 76% / 1% | 5.0 |
| exit (buy dYdX) | 1 | 353 | +23.19 | +-2.70 | 89% / 3% | 12.7 |
| exit (buy dYdX) | 1.5 | 353 | +30.44 | +-3.27 | 90% / 5% | 19.2 |
| exit (buy dYdX) | 2 | 353 | +32.92 | +-3.57 | 87% / 9% | 26.5 |
