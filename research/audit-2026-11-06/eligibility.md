## Eligibility: rule text paraphrased, no ruling

Jenson's facts:
- Indonesian passport and KTP.
- Studies in Singapore on a student pass, and is physically there now.

Which clause covers him, and where he "resides" for each venue, is his call. `docs/lighter-brief.md:4` writes
"Resident: Singapore". That is the doc's assumption, not a fact.

| Venue (text read) | Who is restricted (paraphrased) | Singapore named | Indonesia named | Other rules | Used by |
|---|---|---|---|---|---|
| Lighter mainnet ToS (29 Dec 2025; 6 Nov fetch was a summary) | People who reside in, are located in or are incorporated in: US, CA, UK, CN, KP, RU, UA, CU, IR, VE, SD, BY, MM, SY | No | No | No KYC. IP addresses may be logged to enforce the restrictions. Nothing found on multiple accounts or sub-accounts | XMR hedge, LIT spot, trend, carry |
| Lighter LPP | Needs an active Premium/Advanced account. No geography rule published | No rule | No rule | Payout geography unpublished | LIT spot rewards |
| Lighter on Robinhood Chain points terms s.6 (not re-read 6 Nov) | Restricted regions for both the points and the perps include Singapore. The text does not say whether residence, location or citizenship counts | Yes | No | Bans running multiple accounts to earn more points | RH perp MM, DN pair hedge |
| TxFlow Terms (27 Oct; the 6 Nov re-fetch failed) | 1.3: residence, location and citizenship all count, Singapore is listed, and the Terms allow no exceptions | Yes | No | 1.4 bans VPNs and proxies. 3.1(l) needs written permission for bots | TxFlow MM, DN pair |
| dYdX v4 software terms (12 Mar 2026; 6 Nov summary) | Perps: people who reside in, are located in or operate from the US, Canada or the UK. All software: sanctioned territories (Iran, Cuba, North Korea, Crimea, Donetsk, Luhansk; Syria and Myanmar in the annex) | No | No | Using a VPN to get around the restrictions is banned. Front-end and node-operator rules unknown | XMR short leg |
| Extended | The 27 Oct list named neither country. By 6 Nov the page deferred to the Terms of Use and Spot Terms of Use, which are unread | Unknown now | Unknown now | VPN circumvention banned | Carry (Extended BTC) |

Host location:
- A server outside Singapore changes the IP location the venues see. That bears on every "located in" clause, on
  Lighter's IP logging and on the VPN/proxy bans.
- Jenson's own rule bans location masking. A Singapore-region host keeps the location the venues see unchanged.

Live gates stay locked until Jenson confirms in writing:
- `dydx.eligibility_confirmed: false` (config.dn-xmr.yaml:10).
- TxFlow `bot_permission_confirmed: false` (config.dn.example.yaml:15-16).

The written support replies (Lighter 23 Oct, TxFlow) are cited in the docs but not filed in the repo. Their scope
(mainnet or RH, points or LPP, bots, residence or location) is unknown.
