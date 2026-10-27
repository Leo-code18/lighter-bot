"""Paper runner for the trend port (lbot/trend.py) on live Lighter mainnet data. Public endpoints only: no account,
no keys, no orders.

    .venv\\Scripts\\pythonw.exe run_trend.py --weeks 12        (normally via the Explorer shortcut lbot-trend-paper.lnk)

Two books, $2,000 each: '1d' (9 long-flat variants) and '4h' (6). Each variant is a sub-book with capital / N, as in
the research's menu average. At each bar open (00:00 UTC for 1d, every 4 h for 4h), once Lighter has published the
closed candle of the previous bar:
  1. weights for the new bar from the closed Lighter candles (trend.target_weights)
  2. each sub-book's USD trade (trend.rebalance: 5% band, flip, close-out), netted per asset across the book
  3. the net order is filled by walking the live Lighter order book (REST orderBookOrders, 250 levels a side): VWAP,
     levels used, slippage against the mid and against the bar's open; every sub-book trades at that VWAP. Fee 0
     (Lighter Standard). These fills replace the research's slippage estimate (BTC/ETH 1.0, SOL 1.5 bps).
Each tick runs rebalance, funding, snapshot and report as separate stages (one failing stage does not block the others).
Hourly: funding from Lighter's hourly funding record (`value` = rate x mark per base unit; direction long = longs pay),
charged on the position held during that hour; then an equity snapshot marked at the book mid.
Weekly (Monday 00:30 UTC): lbot/trend_report.py writes logs/trend-paper/report-<date>.md and report-latest.md.
Shared laptop: the process runs at below-normal priority and the loop pauses while available memory is < 700 MB.
State is saved after every change (logs/trend-paper/state.json), so a restart continues the same books.
"""
from __future__ import annotations

import json
import logging
import math
import os
import time
from datetime import datetime, timezone
from pathlib import Path

from . import trend as T
from .envs import ENVS, check_sentinels
from .hostguard import MIN_AVAIL_MB, avail_mb
from .journal import Journal
from .markets import MarketSpec

log = logging.getLogger("lbot.trend")
SETTLE_S = 60             # wait after a bar boundary before asking for the closed candle
STALE_GIVE_UP_S = 1800    # no closed candle 30 min after the boundary: skip that bar's rebalance (logged)
FUND_DELAY_S = 90         # hourly funding is published just after the hour
HISTORY_BARS = {"1d": 500, "4h": 1500}  # EWMA span 240 (4h) needs ~1,000+ bars to forget its start
BOOK_LEVELS = 250
STATE_VERSION = 1


def iso(ts: float) -> str:
    return datetime.fromtimestamp(ts, timezone.utc).strftime("%Y-%m-%d %H:%M")


# ---- order book walk ----------------------------------------------------------------------------------------------------
def walk(levels: list[tuple[float, float]], qty: float) -> tuple[float, int, bool]:
    """VWAP for `qty` base units against `levels` [(price, size)] best first: (vwap, levels used, depth_short).
    If the fetched levels run out, the rest is priced at the last level (flagged)."""
    left, cost, used = qty, 0.0, 0
    last = levels[0][0] if levels else math.nan
    for px, sz in levels:
        if left <= 0:
            break
        take = min(sz, left)
        cost += take * px
        left -= take
        used += 1
        last = px
    short = left > 1e-12
    if short:
        cost += left * last
    return (cost / qty if qty > 0 else math.nan), used, short


def fill_prices(qs: dict[str, float], vwap: float, mid: float) -> dict[str, float]:
    """Per-sub-book price for one asset when sub-books trade both ways at one bar: the quantity that crosses inside
    the book is priced at the mid, only the net goes to the market (at `vwap`). Book cash = -net x vwap exactly."""
    buys = sum(q for q in qs.values() if q > 0)
    sells = -sum(q for q in qs.values() if q < 0)
    net = buys - sells
    out = {}
    for name, q in qs.items():
        if not q:
            continue
        same_side = (q > 0 and net > 0) or (q < 0 and net < 0)
        if same_side:
            f = abs(net) / (buys if net > 0 else sells)  # this share of each net-side trade went to the market
            out[name] = f * vwap + (1.0 - f) * mid
        else:
            out[name] = mid
    return out


def parse_book(d: dict) -> tuple[list[tuple[float, float]], list[tuple[float, float]]]:
    def side(rows, rev):
        agg: dict[float, float] = {}
        for r in rows or []:
            p, s = float(r["price"]), float(r["remaining_base_amount"])
            if s > 0:
                agg[p] = agg.get(p, 0.0) + s
        return sorted(agg.items(), reverse=rev)
    return side(d.get("bids"), True), side(d.get("asks"), False)


# ---- the runner -----------------------------------------------------------------------------------------------------------
class TrendPaper:
    def __init__(self, folder: str | Path, http, *, capital: float = 2000.0, menus=("1d", "4h"),
                 clock=time.time, env: str = "mainnet", mem=avail_mb, journal: Journal | None = None):
        self.folder = Path(folder)
        self.folder.mkdir(parents=True, exist_ok=True)
        self.http, self.clock, self.mem = http, clock, mem
        self.env = ENVS[env]
        self.capital, self.menus = float(capital), tuple(menus)
        self.journal = journal or Journal(self.folder, prefix="trend")
        self.specs: dict[str, MarketSpec] = {}
        self.candles: dict[str, dict[str, dict[int, tuple]]] = {m: {} for m in self.menus}
        self.paused_since: float | None = None
        self._fund_retry: dict[str, float] = {}
        self.state = self._load()

    # -- state ----------------------------------------------------------------------------------------------------------
    @property
    def state_path(self) -> Path:
        return self.folder / "state.json"

    def _load(self) -> dict:
        if self.state_path.exists():
            st = json.loads(self.state_path.read_text())
            if st.get("version") != STATE_VERSION:
                raise RuntimeError(f"{self.state_path}: state version {st.get('version')} != {STATE_VERSION}")
            return st
        now = self.clock()
        books = {}
        for m in self.menus:
            names = [T.variant_name(k, p) for k, p in T.MENUS[m]["grid"]]
            books[m] = {"capital0": self.capital, "last_bar": None,
                        "sub": {n: {"cash": self.capital / len(names), "qty": {a: 0.0 for a in T.ASSETS}} for n in names},
                        "pos_hist": [], "peak": self.capital, "mdd": 0.0, "funding_paid": 0.0, "slip_paid_mid": 0.0,
                        "traded_usd": 0.0, "fills": 0, "below_min": 0, "missed_bars": 0, "stale_bars": 0}
        return {"version": STATE_VERSION, "started": now, "env": self.env.name, "books": books,
                "funding_until": {a: int(now) for a in T.ASSETS}, "last_snapshot_h": None, "last_report_week": None,
                "mem_pause_s": 0.0, "mids": {}}

    def save(self) -> None:
        tmp = self.state_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.state, indent=1))
        for i in range(10):  # Windows: a reader (report, editor, antivirus) can hold the file for a moment
            try:
                os.replace(tmp, self.state_path)
                return
            except PermissionError:
                if i == 9:
                    raise
                time.sleep(0.3)

    # -- market data ----------------------------------------------------------------------------------------------------
    def load_specs(self) -> None:
        det = self.http.get("/api/v1/orderBookDetails").get("order_book_details", [])
        check_sentinels(self.env, det)
        by = {d["symbol"]: d for d in det if d.get("market_type", "perp") == "perp"}
        for a in T.ASSETS:
            self.specs[a] = MarketSpec.from_details(by[a])

    def fetch_candles(self, menu: str, asset: str, n_bars: int, end_s: int) -> dict[int, tuple]:
        """About n_bars candles ending at end_s, paged up to 500 at a time: {open_ms: (o, h, l, c, fetched_at_s)}.
        Lighter treats count_back as a floor, so each request's window is sized to what is wanted. Raises when the
        venue answers with no candles at all (an empty answer must not pass for "nothing new")."""
        bar_s = T.MENUS[menu]["bar_s"]
        mid = self.specs[asset].market_id
        out: dict[int, tuple] = {}
        end = end_s
        while len(out) < n_bars:
            k = max(min(n_bars - len(out), 500), 1)
            r = self.http.get("/api/v1/candles", {"market_id": mid, "resolution": menu, "start_timestamp": end - k * bar_s,
                                                  "end_timestamp": end, "count_back": k})
            cs = r.get("c") or []
            if not cs:
                break
            got = self.clock()
            for x in cs:
                out[int(x["t"])] = (float(x["o"]), float(x["h"]), float(x["l"]), float(x["c"]), got)
            first = min(int(x["t"]) for x in cs) // 1000
            if first >= end or len(cs) < 2:
                break
            end = first - 1
        if not out:
            raise RuntimeError(f"no {menu} candles for {asset} up to {iso(end_s)}")
        return out

    def update_candles(self, menu: str, now: float) -> None:
        bar_s = T.MENUS[menu]["bar_s"]
        for a in T.ASSETS:
            have = self.candles[menu].get(a)
            if not have:
                self.candles[menu][a] = self.fetch_candles(menu, a, HISTORY_BARS[menu], int(now))
                continue
            # everything since the last bar we hold (+ the last 3 again: the in-progress bar keeps changing), so a
            # long outage leaves no hole; a hole in Lighter's own record stays NaN, as in the research panel
            n = min(int((now * 1000 - max(have)) // (bar_s * 1000)) + 3, HISTORY_BARS[menu])
            have.update(self.fetch_candles(menu, a, n, int(now)))
            ts = sorted(have)
            if len(ts) > HISTORY_BARS[menu] + 50:
                for t in ts[:len(ts) - HISTORY_BARS[menu]]:
                    del have[t]

    def panel(self, menu: str, bar_open_s: int) -> tuple[dict, dict[str, float]] | None:
        """Closed bars before `bar_open_s` on a shared index, plus each asset's open of the new bar.
        None (wait) unless, for every asset: Lighter already shows the NEW bar (its clock has passed the boundary), the
        previous bar is in the record, and every bar used was fetched after it closed (a cached in-progress candle
        must never pass for a closed one)."""
        bar_ms = T.MENUS[menu]["bar_s"] * 1000
        b_ms = bar_open_s * 1000
        rows = self.candles[menu]
        for a in T.ASSETS:
            r = rows.get(a, {})
            if b_ms not in r or (b_ms - bar_ms) not in r:
                return None
            if any(t < b_ms and v[4] * 1000 < t + bar_ms for t, v in r.items()):
                return None
        keys = sorted({t for a in T.ASSETS for t in rows[a] if t < b_ms})
        index = list(range(keys[0], keys[-1] + bar_ms, bar_ms))
        nan = float("nan")
        panel = {a: {k: [rows[a][t][j] if t in rows[a] else nan for t in index] for j, k in enumerate("ohlc")}
                 for a in T.ASSETS}
        opens = {a: rows[a][b_ms][0] for a in T.ASSETS if b_ms in rows[a]}
        return panel, opens

    def _check_revisions(self, menu: str, bar: int) -> None:
        """The closes used at the previous rebalance vs the same candles now: a change means a close read SETTLE_S after
        the boundary was not final yet (journal 'candle_revised'). Then remembers this bar's closes."""
        b = self.state["books"][menu]
        bar_ms = T.MENUS[menu]["bar_s"] * 1000
        rows = self.candles[menu]
        for a, (t, c) in (b.get("last_closes") or {}).items():
            v = rows.get(a, {}).get(t)
            if v is not None and v[3] != c:
                self.journal.write("candle_revised", menu=menu, sym=a, bar=iso(t / 1000), was=c, now=v[3],
                                   bps=round((v[3] / c - 1.0) * 1e4, 3))
        b["last_closes"] = {a: [bar * 1000 - bar_ms, rows[a][bar * 1000 - bar_ms][3]] for a in T.ASSETS}

    def books(self, assets, limit: int = BOOK_LEVELS) -> dict[str, tuple[list, list]]:
        return {a: parse_book(self.http.get("/api/v1/orderBookOrders",
                                            {"market_id": self.specs[a].market_id, "limit": limit}))
                for a in assets}

    # -- accounting -----------------------------------------------------------------------------------------------------
    def sub_equity(self, sub: dict, mids: dict[str, float]) -> float:
        return sub["cash"] + sum(q * mids[a] for a, q in sub["qty"].items() if q)

    def book_equity(self, menu: str, mids: dict[str, float]) -> float:
        return sum(self.sub_equity(s, mids) for s in self.state["books"][menu]["sub"].values())

    def _mark(self, menu: str, eq: float) -> None:
        b = self.state["books"][menu]
        b["peak"] = max(b["peak"], eq)
        b["mdd"] = min(b["mdd"], eq / b["peak"] - 1.0)

    # -- rebalance ------------------------------------------------------------------------------------------------------
    def due_bar(self, menu: str, now: float) -> int:
        bar_s = T.MENUS[menu]["bar_s"]
        return int(now // bar_s) * bar_s

    def rebalance(self, menu: str, now: float) -> str:
        """Returns 'done', 'wait' (closed candle not published yet), 'skip' (gave up on this bar) or 'idle'."""
        b = self.state["books"][menu]
        bar = self.due_bar(menu, now)
        if b["last_bar"] is not None and bar <= b["last_bar"]:
            return "idle"
        if now < bar + SETTLE_S:
            return "wait"
        self.update_candles(menu, now)
        got = self.panel(menu, bar)
        if got is None:
            if now - bar < STALE_GIVE_UP_S:
                return "wait"
            b["stale_bars"] += 1
            self.journal.write("stale_bar", menu=menu, bar=iso(bar), waited_s=round(now - bar))
            b["last_bar"] = bar
            self.save()
            return "skip"
        panel, opens = got
        self._check_revisions(menu, bar)
        tw = T.target_weights(panel, menu)
        books = self.books(T.ASSETS)
        mids = {}
        for a, (bids, asks) in books.items():
            mids[a] = (bids[0][0] + asks[0][0]) / 2
        b = json.loads(json.dumps(b))  # work on a copy: a failure half-way must not leave half the trades applied
        missed = 0 if b["last_bar"] is None else (bar - b["last_bar"]) // T.MENUS[menu]["bar_s"] - 1
        b["missed_bars"] += max(missed, 0)
        # each sub-book's trade, in base units at the mid
        d_qty: dict[str, dict[str, float]] = {}
        for name, sub in b["sub"].items():
            eq = self.sub_equity(sub, mids)
            pos_usd = {a: sub["qty"][a] * mids[a] for a in T.ASSETS}
            d_usd = T.rebalance(pos_usd, tw[name], eq)
            d_qty[name] = {a: (-sub["qty"][a] if tw[name][a] == 0 and pos_usd[a] != 0 else v / mids[a])
                           for a, v in d_usd.items()}
        fills, crosses = [], []
        for a in T.ASSETS:
            qs = {name: d[a] for name, d in d_qty.items() if d.get(a)}
            if not qs:
                continue
            net = sum(qs.values())
            bids, asks = books[a]
            side_levels = asks if net > 0 else bids
            spec = self.specs[a]
            if net:
                vwap, used, short = walk(side_levels, abs(net))
            else:
                vwap, used, short = mids[a], 0, False
            sgn = 1.0 if net > 0 else -1.0
            px = fill_prices(qs, vwap, mids[a])
            for name, q in qs.items():
                sub = b["sub"][name]
                sub["qty"][a] += q
                if abs(sub["qty"][a]) < 1e-12:
                    sub["qty"][a] = 0.0
                sub["cash"] -= q * px[name]
            if not net:
                crosses.append({"menu": menu, "sym": a, "qty": sum(q for q in qs.values() if q > 0), "mid": mids[a],
                                "bar": iso(bar)})
                continue
            usd = abs(net) * vwap
            slip_mid = sgn * (vwap / mids[a] - 1.0) * 1e4
            slip_open = sgn * (vwap / opens[a] - 1.0) * 1e4 if a in opens else None
            below = usd < spec.min_quote or abs(net) < spec.min_base
            b["fills"] += 1
            b["traded_usd"] += usd
            b["slip_paid_mid"] += abs(net) * (vwap - mids[a]) * sgn
            b["below_min"] += int(below)
            fill = {"menu": menu, "sym": a, "side": "buy" if net > 0 else "sell", "qty": abs(net), "usd": round(usd, 4),
                    "gross_usd": round(sum(abs(q) for q in qs.values()) * vwap, 4),  # before netting
                    "vwap": vwap, "mid": mids[a], "touch": side_levels[0][0] if side_levels else None,
                    "bar_open": opens.get(a), "slip_mid_bps": round(slip_mid, 4),
                    "slip_open_bps": None if slip_open is None else round(slip_open, 4),
                    "research_bps": T.RESEARCH_SLIP_BPS[a], "levels": used, "depth_short": short, "below_min": below,
                    "delay_s": round(now - bar, 1), "bar": iso(bar),
                    "n_sub": len(qs), "crossed_qty": (sum(abs(q) for q in qs.values()) - abs(net)) / 2}
            fills.append(fill)
        b["pos_hist"].append([int(now), {n: dict(s["qty"]) for n, s in b["sub"].items()}])  # held from the trade on
        b["pos_hist"] = b["pos_hist"][-60:]
        b["last_bar"] = bar
        self.state["books"][menu] = b
        self.state["mids"] = mids
        self.save()
        if missed > 0:
            self.journal.write("missed_bars", menu=menu, n=missed, now=iso(bar))
        for fill in fills:
            self.journal.write("fill", **fill)
        for x in crosses:
            self.journal.write("cross", **x)
        eq = self.book_equity(menu, mids)
        self._mark(menu, eq)
        net_w = {a: sum(s["qty"][a] for s in b["sub"].values()) * mids[a] / eq for a in T.ASSETS}
        longs = {a: sum(1 for w in tw.values() if w[a] > 0) for a in T.ASSETS}
        self.journal.write("rebalance", menu=menu, bar=iso(bar), equity=round(eq, 4), net_weight=net_w, variants_long=longs,
                           n_fills=len(fills), mids=mids, delay_s=round(now - bar, 1),
                           weights={n: {a: round(v, 5) for a, v in w.items()} for n, w in tw.items()})
        self.save()
        return "done"

    # -- funding and snapshots ------------------------------------------------------------------------------------------
    def held_at(self, menu: str, ts: int) -> dict[str, dict[str, float]] | None:
        """Sub-book quantities held at the funding time `ts` (pos_hist rows start at the trade time)."""
        held = None
        for t_from, q in self.state["books"][menu]["pos_hist"]:
            if t_from < ts:
                held = q
        return held

    def accrue_funding(self, now: float) -> int:
        n = 0
        for a in T.ASSETS:
            since = self.state["funding_until"][a]
            if now < since + 3600 + FUND_DELAY_S or now < self._fund_retry.get(a, 0.0):
                continue
            try:
                r = self.http.get("/api/v1/fundings", {"market_id": self.specs[a].market_id, "resolution": "1h",
                                                       "start_timestamp": since, "end_timestamp": int(now),
                                                       "count_back": min(int((now - since) // 3600) + 1, 500)})
            except Exception as e:  # noqa: BLE001 - this asset again in 2 min; the other assets go on
                self._fund_retry[a] = now + 120
                log.warning("fundings %s failed: %r", a, e)
                self.journal.write("error", stage="funding", sym=a, err=repr(e)[:300])
                continue
            evs = sorted(((int(x["timestamp"]), x) for x in r.get("fundings") or [] if int(x["timestamp"]) > since),
                         key=lambda e: e[0])
            for ts, x in evs:
                sgn = 1.0 if x.get("direction") == "long" else -1.0
                per_unit = sgn * float(x["value"]) if x.get("value") not in (None, "") else None
                rate = sgn * float(x["rate"]) / 100.0
                for menu in self.menus:
                    held = self.held_at(menu, ts)
                    if not held:
                        continue
                    pay_unit = per_unit if per_unit is not None else rate * self.state["mids"].get(a, 0.0)
                    paid = 0.0
                    for name, q in held.items():
                        p = q.get(a, 0.0) * pay_unit
                        self.state["books"][menu]["sub"][name]["cash"] -= p
                        paid += p
                    if paid:
                        self.state["books"][menu]["funding_paid"] += paid
                        self.journal.write("funding", menu=menu, sym=a, ts=ts, rate=rate, per_unit=pay_unit,
                                           qty=sum(q.get(a, 0.0) for q in held.values()), paid=paid)
                        n += 1
                self.state["funding_until"][a] = ts
            if not evs:
                self._fund_retry[a] = now + 120  # not published yet: ask again in 2 min, not every tick
        if n:
            self.save()
        return n

    def snapshot(self, now: float) -> bool:
        h = int(now // 3600) * 3600
        if self.state["last_snapshot_h"] == h:
            return False
        books = self.books(T.ASSETS, limit=5)
        mids = {a: (bb[0][0] + aa[0][0]) / 2 for a, (bb, aa) in books.items()}
        self.state["mids"] = mids
        row = {}
        for menu in self.menus:
            if self.state["books"][menu]["last_bar"] is None:
                continue
            eq = self.book_equity(menu, mids)
            self._mark(menu, eq)
            b = self.state["books"][menu]
            row[menu] = {"equity": round(eq, 4), "dd": round(eq / b["peak"] - 1.0, 6), "mdd": round(b["mdd"], 6),
                         "net_weight": {a: round(sum(s["qty"][a] for s in b["sub"].values()) * mids[a] / eq, 5)
                                        for a in T.ASSETS}}
        self.journal.write("equity", hour=iso(h), mids=mids, books=row)
        self.state["last_snapshot_h"] = h
        self.save()
        return True

    def maybe_report(self, now: float) -> bool:
        dt = datetime.fromtimestamp(now, timezone.utc)
        week = dt.strftime("%G-W%V")
        if dt.weekday() != 0 or (dt.hour, dt.minute) < (0, 30) or self.state["last_report_week"] == week:
            return False
        if now - self.state["started"] < 3 * 86400:  # the first Monday after a start is too early for a report
            self.state["last_report_week"] = week
            self.save()
            return False
        from .trend_report import write_report
        path = write_report(self.folder)
        self.journal.write("report", week=week, path=str(path))
        self.state["last_report_week"] = week
        self.save()
        return True

    # -- loop -----------------------------------------------------------------------------------------------------------
    def step(self) -> None:
        now = self.clock()
        mb = self.mem()
        if mb is not None and mb < MIN_AVAIL_MB:
            if self.paused_since is None:
                self.paused_since = now
                self.journal.write("mem_pause", avail_mb=round(mb))
            return
        if self.paused_since is not None:
            self.state["mem_pause_s"] += now - self.paused_since
            self.journal.write("mem_resume", paused_s=round(now - self.paused_since), avail_mb=round(mb or 0))
            self.paused_since = None
            self.save()
        if not self.specs:
            self.load_specs()
        # each stage on its own: a failing funding call must not cost a rebalance. The order does not matter for
        # funding: pos_hist rows start at the trade time, so an event at the boundary is charged on the earlier position.
        stages = [(f"rebalance {m}", lambda m=m: self.rebalance(m, now)) for m in self.menus]
        stages += [("funding", lambda: self.accrue_funding(now)), ("snapshot", lambda: self.snapshot(now)),
                   ("report", lambda: self.maybe_report(now))]
        for name, fn in stages:
            try:
                fn()
            except Exception as e:  # noqa: BLE001 - logged; the next tick retries
                log.exception("%s failed", name)
                self.journal.write("error", stage=name, err=repr(e)[:300])

    def run(self, until: float, tick_s: float = 15.0, stop_file: Path | None = None) -> None:
        self.journal.write("start", started=iso(self.state["started"]), until=iso(until), menus=list(self.menus),
                           capital=self.capital, env=self.env.name, pid=os.getpid())
        reason = "end of run"
        while self.clock() < until:
            if stop_file is not None and stop_file.exists():
                reason = "STOP file"
                break
            try:
                self.step()
            except Exception as e:  # noqa: BLE001 - a network blip must not end an 8-12 week run
                log.exception("step failed")
                self.journal.write("error", err=repr(e)[:300])
            time.sleep(tick_s)
        self.journal.write("stop", reason=reason)
