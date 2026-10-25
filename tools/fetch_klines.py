"""Download public 1-minute candles (Binance USDT-margined perps, the bot's reference price) into a local cache.
No account, no key: GET /fapi/v1/klines. Resumes from what is already cached.

    .venv\\Scripts\\python.exe tools\\fetch_klines.py --days 180              # BTC ETH SOL, 1m
    .venv\\Scripts\\python.exe tools\\fetch_klines.py --start 2026-10-25T08:00 --end 2026-10-25T12:00

Cache: data/cache/klines/<SYM>USDT-1m.csv (gitignored), rows: open_ms,open,high,low,close,volume.
"""
from __future__ import annotations

import argparse
import csv
import json
import sys
import time
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CACHE = ROOT / "data" / "cache" / "klines"
URL = "https://fapi.binance.com/fapi/v1/klines?symbol={s}&interval=1m&limit=1500&startTime={a}&endTime={b}"
MIN = 60_000


def path_for(sym: str) -> Path:
    return CACHE / f"{sym}USDT-1m.csv"


def load(sym: str) -> dict[int, tuple[float, float, float, float, float]]:
    out = {}
    p = path_for(sym)
    if p.exists():
        with p.open(newline="") as f:
            for r in csv.reader(f):
                out[int(r[0])] = tuple(float(x) for x in r[1:6])
    return out


def fetch(sym: str, start_ms: int, end_ms: int) -> int:
    CACHE.mkdir(parents=True, exist_ok=True)
    have = load(sym)
    a, added = start_ms - start_ms % MIN, 0
    while a < end_ms:
        b = min(end_ms, a + 1500 * MIN)
        if all(t in have for t in range(a, b, MIN)):
            a = b
            continue
        for attempt in range(5):
            try:
                with urllib.request.urlopen(URL.format(s=f"{sym}USDT", a=a, b=b - 1), timeout=30) as r:
                    rows = json.loads(r.read())
                break
            except Exception as e:  # noqa: BLE001 - public endpoint: back off and retry
                time.sleep(2 ** attempt)
                print(f"  {sym} retry {attempt + 1}: {e!r}"[:120], file=sys.stderr)
        else:
            raise SystemExit(f"{sym}: could not fetch {a}")
        for k in rows:
            t = int(k[0])
            if t not in have:
                have[t] = tuple(float(x) for x in k[1:6])
                added += 1
        a = b
        time.sleep(0.25)                       # well inside Binance's public weight limits
    with path_for(sym).open("w", newline="") as f:
        w = csv.writer(f)
        for t in sorted(have):
            w.writerow([t, *have[t]])
    return added


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--symbols", default="BTC,ETH,SOL")
    ap.add_argument("--days", type=float, default=None)
    ap.add_argument("--start", default=None, help="UTC, e.g. 2026-10-25T08:00")
    ap.add_argument("--end", default=None)
    x = ap.parse_args(argv)
    now = int(time.time() * 1000)
    if x.start:
        a = int(datetime.fromisoformat(x.start).replace(tzinfo=timezone.utc).timestamp() * 1000)
        b = int(datetime.fromisoformat(x.end).replace(tzinfo=timezone.utc).timestamp() * 1000) if x.end else now
    else:
        a, b = now - int((x.days or 180) * 86_400_000), now - now % MIN
    for s in x.symbols.split(","):
        n = fetch(s, a, b)
        print(f"{s}: +{n} candles, cache {path_for(s)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
