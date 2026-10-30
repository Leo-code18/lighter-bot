r"""Record both XMR books' tops (public data, read-only): dYdX v4 XMR-USD and Lighter mainnet XMR, once a second.

    .venv\Scripts\python.exe -B tools\xmr_touch_record.py [--hours 4] [--qty 0.42]

Writes data/cache/xmr/touch-<UTC date>.csv: t, dYdX bid/ask, Lighter bid/ask, and the average price to sell --qty XMR
into dYdX's bids / buy it from Lighter's asks (and the reverse), walking each book: what a taker slice of the XMR pair
would get. tools/xmr_basis_timing.py --touch replays the timing rule on it. No account, key or order.
"""
from __future__ import annotations

import sys

sys.dont_write_bytecode = True

import argparse
import asyncio
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from lbot.dydx import DydxFeed, DydxRest, get_dydx_env, load_specs_dydx  # noqa: E402
from lbot.envs import get_env  # noqa: E402
from lbot.marketdata import LighterFeed, Rest, load_specs  # noqa: E402


def walk(book, qty: float, sell: bool) -> float | None:
    """Average price of taking qty from one side (sell into bids: highest first; buy from asks: lowest first). The
    book keeps integer ticks; the spec converts them."""
    levels, sp = (book.bids if sell else book.asks), book.spec
    left, cost = qty, 0.0
    for i in sorted(levels, reverse=sell):
        p = sp.px_f(i)
        q = min(left, sp.sz_f(levels[i]))
        cost += q * p
        left -= q
        if left <= 1e-12:
            return cost / qty
    return None


async def main(hours: float, qty: float) -> None:
    denv, lenv = get_dydx_env("dydx"), get_env("mainnet")
    async with DydxRest(denv) as r:
        dspecs, _ = await load_specs_dydx(r, ["XMR"])
    async with Rest(lenv.rest) as r:
        lspecs = await load_specs(r, lenv, ["XMR"])
    df, lf = DydxFeed(denv, dspecs), LighterFeed(lenv, lspecs, readonly=True)
    tasks = [asyncio.create_task(df.run()), asyncio.create_task(lf.run())]
    out = ROOT / "data" / "cache" / "xmr" / f"touch-{datetime.now(timezone.utc):%Y%m%d-%H%M}.csv"
    out.parent.mkdir(parents=True, exist_ok=True)
    end, n = time.time() + hours * 3600, 0
    with out.open("w", encoding="utf-8") as f:
        f.write("t,d_bid,d_ask,l_bid,l_ask,d_sell,d_buy,l_sell,l_buy\n")
        while time.time() < end:
            await asyncio.sleep(1.0 - time.time() % 1.0)
            db, lb = df.books["XMR"], lf.books["XMR"]
            if not (db.best_bid and db.best_ask and lb.best_bid and lb.best_ask) or db.crossed or lb.crossed:
                continue
            row = [time.time(), db.best_bid, db.best_ask, lb.best_bid, lb.best_ask,
                   walk(db, qty, True), walk(db, qty, False), walk(lb, qty, True), walk(lb, qty, False)]
            f.write(",".join("" if v is None else f"{v:.6f}" if i else f"{v:.3f}" for i, v in enumerate(row)) + "\n")
            n += 1
            if n % 600 == 0:
                f.flush()
                print(f"{n} rows -> {out.name}", flush=True)
    for t in tasks:
        t.cancel()
    print(f"done: {n} rows in {out}", flush=True)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--hours", type=float, default=4.0)
    ap.add_argument("--qty", type=float, default=0.42)              # one $250 taker slice at ~$590
    a = ap.parse_args()
    asyncio.run(main(a.hours, a.qty))
