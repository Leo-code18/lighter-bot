r"""Historical airdrop value per point / per $1M volume / per $ open interest, at TGE and 30 days later.

Inputs: research/results/incentives-data.json (tools/research_incentives_data.py) + the FACTS table below.
Every FACTS number carries a source and a confidence tag; nothing here is a forecast.

    C:\Users\JensonRadjawali\AppData\Local\Programs\Python\Python312\python.exe tools\research_incentives_airdrops.py

Definitions
  d0   first DefiLlama daily close on or after TGE (a close, not the open: HYPE opened near $3.5 and closed d0 at $6.51)
  d30  close 30 days after d0
  value = tokens airdropped x price
  $/1M volume = value / program-period volume x 1e6.   Platform volume includes wash volume, so this UNDERSTATES what
                genuine volume earned and is an average over all participants, not what a retail account got.
  $/$ OI = value / platform open interest at TGE (one-sided, DefiLlama)
Survivorship: every row is a program that DID pay a token. Programs that never converted, or shut down first, are not
in this table (see the note printed at the end).
"""
from __future__ import annotations

import datetime as dt
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "research" / "results" / "incentives-data.json"
OUT = ROOT / "research" / "results" / "incentives-airdrops.json"

D = lambda ts: dt.datetime.fromtimestamp(ts, dt.UTC).date()  # noqa: E731

# tokens in millions; volume in $B; OI in $M (None = not available). conf: H = primary/official, M = secondary, L = estimate
FACTS = {
    "HYPE (Hyperliquid, 29 Nov 2024)": dict(
        sym="HYPE", supply_m=1000, tokens_m=310, conf_tokens="M (31% of supply, ~94k wallets; secondary sources)",
        points_m=44.2, conf_points="M: docs say 1.0M/wk x 26 wk (1 Nov 2023-1 May 2024) + 0.7M/wk x ~26 wk (29 May-Nov 2024); closed-alpha points excluded",
        volume_b=400.0, volume_range=(300, 500), conf_volume="L: monthly volume $26B (May 2024) -> $75B (Nov 2024), summed by me; no cumulative figure found",
        oi_slug="hyperliquid-perps", wallets=94000, weeks=56,
        src="docs: hyperliquid.gitbook.io/hyperliquid-docs/points ; theblock.co/post/320943 ; Block/Messari monthly volumes"),
    "DYDX (dYdX, 8 Sep 2021, epoch 0)": dict(
        sym="DYDX_ETH", supply_m=1000, tokens_m=55.3, conf_tokens="H (foundation: 50.31M retro earned + 3.84M trading + 1.15M LP)",
        points_m=None, conf_points="no points: retro allocation by past usage, unlocked by a trading-volume milestone",
        volume_b=9.8, volume_range=(9.8, 13.8), conf_volume="H: epoch 0 (1-31 Aug 2021) net of 80 wash addresses $9.8B, gross $13.8B",
        oi_m=256.0, wallets=30292, weeks=4.3, src="dydx.foundation/blog/epoch-0 (via web.archive.org)"),
    "LIT (Lighter S1+S2, 30 Dec 2025)": dict(
        sym="LIT", supply_m=1000, tokens_m=250, conf_tokens="H/M (25% of supply, 12.5M points x 20 LIT)",
        points_m=12.5, conf_points="M: 1 point = 20 LIT",
        volume_b="lighter", volume_range=None, conf_volume="H: Lighter's own exchangeMetrics, cumulative from 17 Jan 2025 to 29 Dec 2025 (wash volume included)",
        oi_slug="lighter-perps", weeks=49, src="docs.lighter.xyz/api/info/exchangemetrics ; CoinDesk 2025-12-30"),
    "ASTER (Aster stage 1, 17 Sep 2025)": dict(
        sym="ASTER", supply_m=8000, tokens_m=704, conf_tokens="M: 8.8% unlocked at TGE for eligible participants (sponsored press release); stage-1 share alone may be 4% = 320M",
        points_m=None, conf_points="points total not published",
        volume_b=37.7, volume_range=(37.7, 37.7), conf_volume="M: stage 1, 20 weeks, 527,224 wallets (same press release)",
        oi_m=620.0, oi_note="first full DefiLlama value (24 Sep 2025, 7 days after TGE); the series reads $2-4M before that, i.e. not reporting",
        tokens_low_m=320, wallets=527224, weeks=20, src="theblock.co/post/369813 (sponsored)"),
    "DIME (Paradex XP S1+S2, 5 Mar 2026)": dict(
        sym="DIME", supply_m=1000, tokens_m=250, conf_tokens="M: 25% of supply = 5% pre-season+S1 + 20% S2 (Chainwire/Decrypt)",
        points_m=336.0, conf_points="H: docs.paradex.trade XP page: ~100M XP (pre+S1) + ~236M XP (S2)",
        volume_b=30.25, volume_range=(30.25, 30.25), conf_volume="L: all-time $30.25B as of Apr 2026 per a roundup; includes post-snapshot volume",
        oi_slug="paradex-perps", wallets=70300, weeks=104, src="docs.paradex.trade/docs/xp-referrals/xp ; decrypt.co/356482"),
    "EDGE (edgeX, 31 Mar 2026)": dict(
        sym="EDGE", supply_m=1000, tokens_m=300, conf_tokens="H: edgeX docs 25% genesis + 5% pre-TGE season",
        points_m=None, conf_points="not found",
        volume_b=91.0, volume_range=(91, 91), conf_volume="L: $91B cumulative as of Mar 2026 per a roundup",
        src="edgex-1.gitbook.io/edgex-documentation/community/edge"),
    "DRIFT (Drift, 16 May 2024)": dict(
        sym="DRIFT", supply_m=1000, tokens_m=120, conf_tokens="M: 120M (12%) + 20M bonus for waiting (The Block)",
        points_m=None, conf_points="activity-weighted retro airdrop (~150k wallets); FUEL points came later",
        volume_b=None, volume_range=None, conf_volume="not found on free data", wallets=150000, src="theblock.co/post/294825"),
    "VRTX (Vertex, 22 Nov 2023)": dict(
        sym="VRTX", supply_m=1000, tokens_m=100, conf_tokens="M: 10% of supply to Apr-Nov 2023 traders (airdrops.io)",
        points_m=None, conf_points="not found", volume_b=None, volume_range=None, conf_volume="not found on free data",
        src="airdrops.io/vertex-2 ; theblock.co/post/361570 (token sunset Jul 2025: 1 VRTX = 0.018 INK)"),
    "AEVO (Aevo, 14 Mar 2024)": dict(
        sym="AEVO", supply_m=1000, tokens_m=None, conf_tokens="allocation not verified (docs say up to 16% of treasury for incentives)",
        points_m=None, conf_points="n/a", volume_b=None, volume_range=None, conf_volume="n/a", src="coingecko.com/learn/aevo-airdrop"),
}


def px_at(series, day):
    """First close on/after `day` (a date); falls back to the last close before it."""
    best = None
    for ts, p in series:
        d = D(ts)
        if d >= day:
            return d, p
        best = (d, p)
    return best


def oi_at(series, day):
    best = None
    for ts, v in series:
        d = D(ts)
        if d >= day:
            return d, v
        best = (d, v)
    return best


def main() -> int:
    data = json.loads(DATA.read_text(encoding="utf-8"))
    rows = []
    for name, f in FACTS.items():
        s = data["prices"].get(f["sym"])
        if not s:
            continue
        d0, p0 = s[0][0], s[0][1]
        d0d = D(d0)
        _, p30 = px_at(s, d0d + dt.timedelta(days=30))
        pnow = s[-1][1]
        peak = max(p for _, p in s[:31])
        tokens = f.get("tokens_m")
        r = {"program": name, "d0": str(d0d), "p0": p0, "p30": p30, "p_peak30": peak, "p_now": pnow,
             "chg_30d": p30 / p0 - 1, "chg_now": pnow / p0 - 1, "fdv0_m": p0 * f["supply_m"]}
        if tokens:
            r["airdrop_value0_m"], r["airdrop_value30_m"] = tokens * p0, tokens * p30
            r["airdrop_value_now_m"] = tokens * pnow
            if f.get("points_m"):
                tpp = tokens / f["points_m"]
                r.update(tokens_per_point=tpp, usd_per_point0=tpp * p0, usd_per_point30=tpp * p30, usd_per_point_now=tpp * pnow)
        vol = f.get("volume_b")
        if vol == "lighter":
            cut = int(dt.datetime(2025, 12, 30, tzinfo=dt.UTC).timestamp())
            vol = sum(v for t, v in data["lighter_main_metrics"]["volume"] if t < cut) / 1e9
        if vol and tokens:
            r["volume_b"] = vol
            # tokens in millions x price = $M; volume in $B; result = $ of airdrop per $1M of volume
            r["usd_per_1m_vol0"] = (tokens * p0 * 1e6) / (vol * 1e9) * 1e6
            r["usd_per_1m_vol30"] = (tokens * p30 * 1e6) / (vol * 1e9) * 1e6
            if f.get("volume_range"):
                lo, hi = f["volume_range"]
                r["usd_per_1m_vol0_range"] = ((tokens * p0 * 1e6) / (hi * 1e9) * 1e6, (tokens * p0 * 1e6) / (lo * 1e9) * 1e6)
            if f.get("tokens_low_m"):
                r["usd_per_1m_vol0_low_tokens"] = (f["tokens_low_m"] * p0 * 1e6) / (vol * 1e9) * 1e6
        oi = f.get("oi_m")
        if f.get("wallets") and tokens:
            r["wallets"] = f["wallets"]
            r["avg_usd_per_wallet0"] = tokens * 1e6 * p0 / f["wallets"]
            r["avg_usd_per_wallet30"] = tokens * 1e6 * p30 / f["wallets"]
        if f.get("oi_slug") and data["oi"].get(f["oi_slug"]):
            od, ov = oi_at(data["oi"][f["oi_slug"]], d0d)
            oi, r["oi_date"] = ov / 1e6, str(od)
        if oi:
            r["oi_m"] = oi
            r["fdv_over_oi"] = r["fdv0_m"] / oi
            if tokens:
                r["usd_per_usd_oi0"] = tokens * p0 / oi
                if f.get("weeks"):
                    r["cents_per_usd_oi_week0"] = 100 * tokens * p0 / oi / f["weeks"]
        r["conf"] = {k: f[k] for k in ("conf_tokens", "conf_points", "conf_volume") if k in f}
        r["src"] = f["src"]
        rows.append(r)
    OUT.write_text(json.dumps(rows, indent=1), encoding="utf-8")

    print("| Program | d0 price | +30d | now | Airdrop $M d0 / +30d | Tokens per point | $ per point d0 / +30d | Volume basis $B | $ per $1M volume d0 / +30d | OI at TGE $M | airdrop $ per $ OI | FDV/OI |")
    print("|---|---|---|---|---|---|---|---|---|---|---|---|")
    for r in rows:
        def g(k, fmt="{:,.2f}"):
            return fmt.format(r[k]) if k in r else "n/a"
        print(f"| {r['program']} | {r['p0']:.4g} | {r['p30']:.4g} ({r['chg_30d']:+.0%}) | {r['p_now']:.4g} ({r['chg_now']:+.0%}) | "
              f"{g('airdrop_value0_m', '{:,.0f}')} / {g('airdrop_value30_m', '{:,.0f}')} | {g('tokens_per_point', '{:,.2f}')} | "
              f"{g('usd_per_point0', '{:,.2f}')} / {g('usd_per_point30', '{:,.2f}')} | {g('volume_b', '{:,.1f}')} | "
              f"{g('usd_per_1m_vol0', '{:,.0f}')} / {g('usd_per_1m_vol30', '{:,.0f}')} | {g('oi_m', '{:,.0f}')} | {g('usd_per_usd_oi0', '{:.2f}')} | {g('fdv_over_oi', '{:.1f}')} |")
    print("\naverage airdrop per wallet (mean over all wallets, not a median; whales dominate):")
    for r in rows:
        if "avg_usd_per_wallet0" in r:
            print(f"  {r['program']}: ${r['avg_usd_per_wallet0']:,.0f} at d0, ${r['avg_usd_per_wallet30']:,.0f} at +30d ({r['wallets']:,} wallets)")
    print("\nairdrop value per $ of platform open interest per program week (cents; OI taken at TGE, so a lower bound on what a week of OI earned):")
    for r in rows:
        if "cents_per_usd_oi_week0" in r:
            print(f"  {r['program']}: {r['cents_per_usd_oi_week0']:.2f} c per $OI-week at d0")
    n = len(rows)
    below = sum(1 for r in rows if r["p_now"] < r["p0"])
    up30 = sum(1 for r in rows if r["p30"] > r["p0"])
    down50 = sum(1 for r in rows if r["p_now"] < 0.5 * r["p0"])
    print(f"\nsurvivorship: {up30}/{n} tokens were above their d0 close 30 days later; {below}/{n} are below it today; "
          f"{down50}/{n} are down more than 50%.")
    print("\nrange checks:")
    for r in rows:
        if "usd_per_1m_vol0_range" in r:
            lo, hi = r["usd_per_1m_vol0_range"]
            print(f"  {r['program']}: $ per $1M at d0 between {lo:,.0f} and {hi:,.0f} on the volume range")
        if "usd_per_1m_vol0_low_tokens" in r:
            print(f"  {r['program']}: with 320M tokens (stage 1 only) {r['usd_per_1m_vol0_low_tokens']:,.0f}")
    print("wrote", OUT)
    return 0


if __name__ == "__main__":
    sys.exit(main())
