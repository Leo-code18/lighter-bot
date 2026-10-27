"""Record RAW public market data for the order-flow study: Lighter-RH (books + trades), TxFlow (l2Book +
trades) and Binance USDT-perp (bookTicker + aggTrade), all stamped with ONE local receive clock.

PUBLIC DATA ONLY. No account, no key, no order. Lighter uses the bot's own read-only feed
(lbot.marketdata.LighterFeed); TxFlow is polled through public POST /info reads; Binance is its public
stream. Nothing here imports a signer or reads .env.

Output (default logs/orderflow-rec-<stamp>/, gitignored):
  meta.json     specs (market id, decimals) and the run arguments
  rh.jsonl.gz   one line per Lighter message: {"t": recv_time, "m": <raw message>}
  tx.jsonl.gz   TxFlow: {"t", "m": {"k": "l2"|"tr"|"trw", "s": sym, ...}}  (l2 = book snapshot, tr = new trades)
  bn.jsonl.gz   Binance, compact arrays: [t,"b",i,bid,bidsz,ask,asksz,T] and [t,"a",i,px,qty,buyer_is_maker,T] (the "trade" stream; aggTrade sends nothing on fstream)
  conn.jsonl    reconnect markers and a 60 s heartbeat (counts per source)
Files are sync-flushed every few seconds, so a killed run still leaves readable data.

TxFlow's /ws allows 10 live connections per IP and the paper bots on this machine already hold all 10, so
this recorder does NOT take a slot (it could starve a bot's reconnect). It polls /info instead (books 1 Hz and trades 0.5 Hz
per market, about 4.5 requests/s: 13 req/s drew 429s although the docs say 50/s per IP). Resolution: books about 0.5 s; trades carry
the server's own timestamp.

  .venv\\Scripts\\python.exe tools\\orderflow_record.py --hours 8
Stop early: create a file named STOP-REC in the output folder (or Ctrl+C).
"""
from __future__ import annotations

import argparse
import asyncio
import gzip
import json
import sys
import time
from datetime import datetime
from pathlib import Path

import websockets

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from lbot import awake                                            # noqa: E402
from lbot.envs import ENVS                                        # noqa: E402
from lbot.marketdata import LighterFeed, Rest, load_specs         # noqa: E402
from lbot.txflow_marketdata import TxRest, load_specs_txflow      # noqa: E402

BINANCE = {"BTC": "BTCUSDT", "ETH": "ETHUSDT", "SOL": "SOLUSDT", "LIT": "LITUSDT"}


class Sink:
    """gzip JSON-lines writer with periodic sync flush."""

    def __init__(self, path: Path):
        self.f = gzip.open(path, "ab", compresslevel=5)
        self.n = 0
        self._last_flush = time.monotonic()

    def _tick(self) -> None:
        self.n += 1
        now = time.monotonic()
        if now - self._last_flush > 5.0:
            self.f.flush()
            self._last_flush = now

    def write(self, t: float, m: dict) -> None:
        self.f.write((json.dumps({"t": round(t, 4), "m": m}, separators=(",", ":")) + "\n").encode())
        self._tick()

    def write_line(self, line: str) -> None:
        self.f.write((line + "\n").encode())
        self._tick()

    def close(self) -> None:
        try:
            self.f.close()
        except Exception:  # noqa: BLE001
            pass


def spec_dict(sp) -> dict:
    return {"symbol": sp.symbol, "market_id": sp.market_id, "price_dec": sp.price_dec, "size_dec": sp.size_dec,
            "min_base": sp.min_base, "min_quote": sp.min_quote}


async def binance_loop(sink: Sink, syms: list[str], stop: asyncio.Event, st: dict) -> None:
    streams = "/".join(f"{BINANCE[s].lower()}@bookTicker/{BINANCE[s].lower()}@trade" for s in syms)
    url = f"wss://fstream.binance.com/stream?streams={streams}"
    idx = {BINANCE[s]: i for i, s in enumerate(syms)}
    last: dict[int, tuple] = {}          # per symbol: (bid, ask, t_written)
    backoff = 1.0
    while not stop.is_set():
        try:
            async with websockets.connect(url, max_size=None, ping_interval=20, ping_timeout=20, proxy=None) as ws:
                st["bn_connected"] = True
                backoff = 1.0
                while not stop.is_set():
                    raw = await asyncio.wait_for(ws.recv(), timeout=20.0)
                    now = time.time()
                    d = json.loads(raw)
                    d = d.get("data", d)
                    i = idx.get(d.get("s"))
                    if i is None:
                        continue
                    e = d.get("e")
                    if e == "bookTicker":
                        b, a = d["b"], d["a"]
                        prev = last.get(i)
                        if prev and prev[0] == b and prev[1] == a and now - prev[2] < 0.1:
                            continue                      # size-only change inside 100 ms: skip
                        last[i] = (b, a, now)
                        sink.write_line(json.dumps([round(now, 4), "b", i, float(b), float(d["B"]), float(a),
                                                    float(d["A"]), d.get("T")], separators=(",", ":")))
                    elif e == "trade":
                        sink.write_line(json.dumps([round(now, 4), "a", i, float(d["p"]), float(d["q"]),
                                                    1 if d["m"] else 0, d.get("T")], separators=(",", ":")))
        except asyncio.CancelledError:
            raise
        except Exception as e:  # noqa: BLE001
            st["bn_reconnects"] = st.get("bn_reconnects", 0) + 1
            st["bn_last_err"] = repr(e)[:120]
        finally:
            st["bn_connected"] = False
        if stop.is_set():
            break
        await asyncio.sleep(backoff)
        backoff = min(backoff * 2, 30.0)


async def txflow_poll(sink: Sink, rest: TxRest, specs: dict, hz: float, stop: asyncio.Event, st: dict) -> None:
    """Poll POST /info l2Book and trades for each market (public reads; no key, no account)."""
    seen: dict[str, set] = {s: set() for s in specs}
    warm = {s: False for s in specs}

    async def one(sym: str, sp, offset: float) -> None:
        await asyncio.sleep(offset)
        cid = str(sp.market_id)
        period = 1.0 / hz
        cycle = 0
        while not stop.is_set():
            cycle += 1
            t0 = time.monotonic()
            try:
                now = time.time()
                book = await rest.info({"type": "l2Book", "coin": cid})
                lv = book.get("levels") or [[], []]
                sink.write(time.time(), {"k": "l2", "s": sym, "srv": book.get("time"), "t0": round(now, 4),
                                         "d": [[[float(x["px"]), float(x["sz"])] for x in lv[0][:20]],
                                               [[float(x["px"]), float(x["sz"])] for x in lv[1][:20]]]})
                if cycle % 2:                              # trades every other cycle: they carry server time
                    await asyncio.sleep(max(0.0, period - (time.monotonic() - t0)))
                    continue
                now = time.time()
                trs = await rest.info({"type": "trades", "coin": cid})
                fresh = []
                for t in trs or []:
                    tid = int(t.get("tid", 0))
                    if tid in seen[sym]:
                        continue
                    seen[sym].add(tid)
                    fresh.append([tid, float(t["px"]), float(t["sz"]), 1 if t.get("side") == "B" else 0,
                                  int(t.get("time", 0))])
                if len(seen[sym]) > 4000:
                    for old in sorted(seen[sym])[:2000]:
                        seen[sym].discard(old)
                if not warm[sym]:
                    warm[sym] = True                      # first poll = history, not news
                    sink.write(time.time(), {"k": "trw", "s": sym, "t0": round(now, 4), "d": fresh})
                elif fresh:
                    sink.write(time.time(), {"k": "tr", "s": sym, "t0": round(now, 4), "d": fresh})
                st["tx_polls"] = st.get("tx_polls", 0) + 1
            except asyncio.CancelledError:
                raise
            except TxRest.RateLimited as e:
                st["tx_429"] = st.get("tx_429", 0) + 1
                await asyncio.sleep(min(5.0, getattr(e, "retry_after", 1.0)))
            except Exception as e:  # noqa: BLE001
                st["tx_err"] = st.get("tx_err", 0) + 1
                st["tx_last_err"] = repr(e)[:120]
                await asyncio.sleep(1.0)
            await asyncio.sleep(max(0.0, period - (time.monotonic() - t0)))

    await asyncio.gather(*(one(s, sp, i * 0.17) for i, (s, sp) in enumerate(specs.items())))


async def main(args) -> None:
    out = Path(args.out) if args.out else ROOT / "logs" / f"orderflow-rec-{datetime.now():%Y%m%d-%H%M}"
    out.mkdir(parents=True, exist_ok=True)
    rh_markets = args.rh_markets.split(",")
    tx_markets = [m for m in args.tx_markets.split(",") if m]
    env_rh, env_tx = ENVS["rh"], ENVS["txflow"]
    async with Rest(env_rh.rest) as rest:
        specs_rh = await load_specs(rest, env_rh, rh_markets)
    specs_tx = {}
    if tx_markets:
        async with TxRest(env_tx.rest) as rest:
            specs_tx = await load_specs_txflow(rest, env_tx, tx_markets)
    meta = {"started": time.time(), "started_iso": datetime.now().astimezone().isoformat(), "args": vars(args),
            "rh": {s: spec_dict(sp) for s, sp in specs_rh.items()},
            "tx": {s: spec_dict(sp) for s, sp in specs_tx.items()},
            "binance": [s for s in rh_markets if s in BINANCE],       # index i in bn lines = position here
            "rh_delays_ms": {"maker": env_rh.maker_delay_ms, "cancel": env_rh.cancel_delay_ms,
                             "taker": env_rh.taker_delay_ms},
            "tx_fees_bps": {"maker": env_tx.maker_fee_bps, "taker": env_tx.taker_fee_bps}}
    (out / "meta.json").write_text(json.dumps(meta, indent=1))

    rh_sink, tx_sink, bn_sink = Sink(out / "rh.jsonl.gz"), Sink(out / "tx.jsonl.gz"), Sink(out / "bn.jsonl.gz")
    conn = open(out / "conn.jsonl", "a", buffering=1)
    stop = asyncio.Event()
    st: dict = {}

    rh = LighterFeed(env_rh, specs_rh, readonly=True)
    rh_orig = rh.handle

    def rh_tap(msg: dict):
        if msg.get("type") in ("subscribed/order_book", "update/order_book", "subscribed/trade", "update/trade"):
            rh_sink.write(rh.clock(), msg)
        return rh_orig(msg)
    rh.handle = rh_tap

    tx_rest = None
    awake.hold()
    tasks = [asyncio.create_task(rh.run()),
             asyncio.create_task(binance_loop(bn_sink, meta["binance"], stop, st))]
    if specs_tx:
        tx_rest = TxRest(env_tx.rest)
        await tx_rest.__aenter__()
        tasks.append(asyncio.create_task(txflow_poll(tx_sink, tx_rest, specs_tx, args.tx_hz, stop, st)))
    t_end = time.time() + args.hours * 3600
    last_rc = 0
    t0 = time.time()
    print(f"recording to {out} for {args.hours} h (RH {rh_markets}, TxFlow {tx_markets} by REST, Binance)",
          flush=True)
    try:
        beat = 0.0
        while time.time() < t_end and not (out / "STOP-REC").exists():
            await asyncio.sleep(1.0)
            now = time.time()
            if rh.reconnects != last_rc:
                last_rc = rh.reconnects
                conn.write(json.dumps({"t": round(now, 3), "ev": "reconnect", "src": "rh", "n": last_rc}) + "\n")
            if now - beat >= 60:
                beat = now
                conn.write(json.dumps({"t": round(now, 3), "ev": "beat", "rh": rh_sink.n, "tx": tx_sink.n,
                                       "bn": bn_sink.n, "rh_conn": rh.connected, "bn_conn": st.get("bn_connected"),
                                       "rh_rc": rh.reconnects, "bn_rc": st.get("bn_reconnects", 0),
                                       "rh_resync": rh.resyncs, "tx_polls": st.get("tx_polls", 0),
                                       "tx_429": st.get("tx_429", 0), "tx_err": st.get("tx_err", 0)}) + "\n")
                print(f"{(now - t0) / 60:6.1f} min  rh={rh_sink.n} tx={tx_sink.n} bn={bn_sink.n} "
                      f"conn rh/bn={rh.connected}/{st.get('bn_connected')} tx polls={st.get('tx_polls', 0)} "
                      f"429={st.get('tx_429', 0)} err={st.get('tx_err', 0)}", flush=True)
    except (KeyboardInterrupt, asyncio.CancelledError):
        pass
    finally:
        stop.set()
        rh.stop()
        for t in tasks:
            t.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        for s in (rh_sink, tx_sink, bn_sink):
            s.close()
        conn.write(json.dumps({"t": round(time.time(), 3), "ev": "stop"}) + "\n")
        conn.close()
        if tx_rest is not None:
            await tx_rest.close()
        awake.release()
        print("stopped", flush=True)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--hours", type=float, default=8.0)
    ap.add_argument("--out", default=None)
    ap.add_argument("--rh-markets", default="BTC,ETH,SOL,LIT")
    ap.add_argument("--tx-markets", default="BTC,ETH,SOL")
    ap.add_argument("--tx-hz", type=float, default=1.0, help="TxFlow l2Book polls per second per market (trades every 2nd)")
    asyncio.run(main(ap.parse_args()))
