**Verdict: no bot is ready for real money, none is worth it today, and no pilot is justified.**

Not financial advice: Claude is not a licensed advisor. This is a technical read of this repo's code and paper data
against running costs. Any money decision is Jenson's.

How it was done:
- 28 agents: 6 bot dossiers, each checked by a numbers verifier and a risk red team; ops, rewards and eligibility
  lanes; a synthesis, a completeness critic, 4 follow-up lanes (benchmark costs, dYdX adapter scope, host cost,
  Lighter account model) and a final synthesis.
- Read-only throughout: no orders, no process, STOP or `.env` changes. Workflow run `wf_2d9c3619-f14`.
- Evidence: [research/audit-2026-11-06/](../research/audit-2026-11-06/) holds the verifier scripts and outputs.
  `result.json` there is every lane's full return.

| Bot | Ready | Worth | Measured | Net $/month (1) | Top blocker |
|---|---|---|---|---|---|
| XMR pair (dYdX short, Lighter long) | No | Marginal | Paper +$10 over 7.9 awake days. Continuous-hold equivalent about $1.22/day. Backtest +$30/month | -$22 (Windows host) to +$10 (Linux host, after a port). Negative without the backtest's top 3 trades | No dYdX order code (1,500-3,000 lines, 2-4 audits). Needs an always-on host |
| LIT/USDC spot MM | No | Marginal; decided 7 Nov 23:15 SGT | Best of 5 variants +$1.76/day since 28 Oct, 95% CI -$2.7 to +$6.6. The planned w3 and w5 lose | +$7 to +$39 at the point estimate. Negative at the CI's lower bound on any host | No live spot code. Edge not established |
| Carry by hand (Lighter ETH) | Pilot-only | No | Funding 5-7%/yr vs Aave USDC 3.8-4.4% | -$2 to +$1 over Aave | Earns about what a stable deposit pays. ADL tail risk |
| Trend (BTC/ETH/SOL) | No | No | Backtest Sharpe CI includes 0; -1%/month over the last 13 months. Paper dead since 29 Oct | $0-15 before a host, which it cannot pay for | No live code, no edge |
| RH perp MM | No | No | Every sample at or below 0 (-$3 to -$16/day) | -$90 to $0 before a host | No edge. Flatten bug. Never on testnet |
| DN points pair (TxFlow + Lighter-RH) | No | No | 0 of 10 configs positive before points | -$8 to -$29 per $500, plus speculative points | Loses before points. Points value unpublished |
| TxFlow MM | No | No | -2.17 bps per fill after the fee (CI below 0) | -$20 to -$185 before a host | Negative edge |

(1) After an always-on host where the bot needs one, and after the Aave USDC benchmark where the audit priced it.
Tax is not included.
