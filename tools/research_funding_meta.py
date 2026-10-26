"""Margin metadata used by the backtest: max leverage per coin (Hyperliquid meta, all dexes) and HL spot-pair availability.

    python tools/research_funding_meta.py
Writes research/data/funding/maxlev.json  {coin: maxLeverage}  and hl_spot.json (spot tokens that also have a perp).
Maintenance margin is modelled as 0.5 / maxLeverage (Hyperliquid's own rule); other venues are assumed alike per coin.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from research_funding_common import FUND, Limiter, http, norm  # noqa: E402

L = Limiter(1.0)
U = "https://api.hyperliquid.xyz/info"


def main() -> None:
    ml: dict[str, float] = {}
    meta = http("POST", U, L, json={"type": "meta"})
    for u in meta["universe"]:
        if not u.get("isDelisted"):
            ml[norm(u["name"])] = float(u["maxLeverage"])
    for d in http("POST", U, L, json={"type": "perpDexs"}):
        if not d:
            continue
        m = http("POST", U, L, json={"type": "meta", "dex": d["name"]})
        for u in m["universe"]:
            if not u.get("isDelisted"):
                ml.setdefault(norm(u["name"]), float(u["maxLeverage"]))
    json.dump(ml, open(FUND / "maxlev.json", "w"))
    print(len(ml), "coins with maxLeverage")
    sp = http("POST", U, L, json={"type": "spotMeta"})
    toks = {t["index"]: t["name"] for t in sp["tokens"]}
    pairs = []
    for u in sp["universe"]:
        base, quote = toks[u["tokens"][0]], toks[u["tokens"][1]]
        pairs.append(dict(name=u["name"], base=base, quote=quote, canonical=u.get("isCanonical")))
    json.dump(pairs, open(FUND / "hl_spot.json", "w"))
    print(len(pairs), "HL spot pairs")


if __name__ == "__main__":
    main()
