"""Trend port (lbot/trend.py), its paper runner (lbot/trend_paper.py) and weekly report. All offline: the runner talks
to a fake Lighter REST."""
import json
import math
import random
from pathlib import Path

import pytest

from lbot import trend as T
from lbot.trend_paper import SETTLE_S, TrendPaper, fill_prices, parse_book, walk
from lbot.trend_report import build, verdict, write_report

NAN = float("nan")
DAY = 86_400
H4 = 14_400


# ------------------------------------------------------------------ indicators
def direct_ewm_std(x, span):
    """Bias-corrected adjusted EWM std from its definition (weights (1-a)^(n-1-i), no NaN)."""
    a = 2 / (span + 1)
    w = [(1 - a) ** (len(x) - 1 - i) for i in range(len(x))]
    sw, sw2 = sum(w), sum(v * v for v in w)
    m = sum(wi * xi for wi, xi in zip(w, x)) / sw
    var_b = sum(wi * (xi - m) ** 2 for wi, xi in zip(w, x)) / sw
    return math.sqrt(var_b * sw * sw / (sw * sw - sw2))


def test_ewm_std_matches_its_definition():
    rng = random.Random(3)
    x = [rng.gauss(0, 0.02) for _ in range(120)]
    got = T.ewm_std(x, 40, 13)
    for i in (12, 13, 50, 119):
        want = direct_ewm_std(x[:i + 1], 40) if i + 1 >= 13 else NAN
        assert (math.isnan(got[i]) and math.isnan(want)) or got[i] == pytest.approx(want, rel=1e-10)
    assert all(math.isnan(v) for v in got[:12])


def test_ewm_std_skips_leading_nans_like_pandas():
    rng = random.Random(4)
    x = [NAN] * 5 + [rng.gauss(0, 1) for _ in range(40)]
    got = T.ewm_std(x, 10, 10)
    assert all(math.isnan(v) for v in got[:14])            # 10 observations needed
    assert got[44] == pytest.approx(direct_ewm_std(x[5:], 10), rel=1e-10)


def test_ewma_vol_is_annualised_log_return_std():
    c = [100 * math.exp(0.01 * ((-1) ** i)) for i in range(60)]
    v = T.ewma_vol(c, 40, 365)
    assert math.isnan(v[12]) and not math.isnan(v[13])     # diff drops one bar, min periods 13
    assert v[-1] == pytest.approx(direct_ewm_std([math.log(c[i] / c[i - 1]) for i in range(1, 60)], 40) * math.sqrt(365))


def test_signals():
    up = [float(i) for i in range(1, 31)]
    assert T.raw_signal("ma", (3, 5), up, up, up)[3] != T.raw_signal("ma", (3, 5), up, up, up)[3]  # NaN until MA 5
    assert T.raw_signal("ma", (3, 5), up, up, up)[10] == 1.0
    assert T.raw_signal("mom", 5, up, up, up)[4] != T.raw_signal("mom", 5, up, up, up)[4]
    assert T.raw_signal("mom", 5, up, up, up)[5] == 1.0
    # Donchian: state starts at 0 once the channel exists, +1 on a close above the PRIOR 3-bar high, held until a break down
    c = [10, 10, 10, 10, 11, 10.5, 10.5, 10.5, 10.5, 9.0, 9.5]
    s = T.raw_signal("dc", 3, c, c, c)
    assert math.isnan(s[2]) and s[3] == 0.0 and s[4] == 1.0 and s[8] == 1.0 and s[9] == -1.0 and s[10] == -1.0


def _panel(n, seed=1, drift=0.002):
    rng = random.Random(seed)
    out = {}
    for j, a in enumerate(T.ASSETS):
        p, cols = 100.0 * (j + 1), {"o": [], "h": [], "l": [], "c": []}
        for _ in range(n):
            o = p
            p *= math.exp(drift + rng.gauss(0, 0.03))
            cols["o"].append(o), cols["c"].append(p)
            cols["h"].append(max(o, p) * 1.01), cols["l"].append(min(o, p) * 0.99)
        out[a] = cols
    return out


def test_weights_lag_cap_and_long_flat():
    P = _panel(300)
    w = T.weights(P, "mom", 30, 1.0, 365, 40)
    sig = {a: T.raw_signal("mom", 30, P[a]["h"], P[a]["l"], P[a]["c"]) for a in T.ASSETS}
    vol = {a: T.ewma_vol(P[a]["c"], 40, 365) for a in T.ASSETS}
    for i in range(1, 300):
        for a in T.ASSETS:
            s, v = sig[a][i - 1], vol[a][i - 1]
            want = 0.0 if (math.isnan(s) or math.isnan(v)) else max(s, 0) * min(0.4 / v, 1.5) / 3
            assert w[a][i] == pytest.approx(want)
            assert 0.0 <= w[a][i] <= 0.5 + 1e-12
    assert all(w[a][0] == 0.0 for a in T.ASSETS)


def test_target_weights_are_the_next_bars_lagged_weights():
    P = _panel(400, seed=2)
    tw = T.target_weights({a: {k: v[:399] for k, v in d.items()} for a, d in P.items()}, "1d")
    assert len(tw) == 9 and all(n.endswith("|LF") for n in tw)
    for kind, p in T.MENUS["1d"]["grid"]:
        full = T.weights(P, kind, p, 1.0, 365, 40)
        for a in T.ASSETS:
            assert tw[T.variant_name(kind, p)][a] == pytest.approx(full[a][399])


def test_rebalance_band_flip_and_close_out():
    E = 1000.0
    assert T.rebalance({"BTC": 0.0}, {"BTC": 0.04}, E) == {}                          # $40 < 5% band
    assert T.rebalance({"BTC": 0.0}, {"BTC": 0.06}, E) == {"BTC": pytest.approx(60.0)}
    assert T.rebalance({"BTC": 30.0}, {"BTC": 0.0}, E) == {"BTC": -30.0}              # close-out ignores the band
    assert T.rebalance({"BTC": -10.0}, {"BTC": 0.01}, E) == {"BTC": pytest.approx(20.0)}  # flip ignores the band


def test_simulate_by_hand():
    P = {"BTC": {"o": [100.0, 110.0], "h": [111.0, 110.0], "l": [99.0, 110.0], "c": [110.0, 110.0]}}
    r = T.simulate(P, {"BTC": [0.5, 0.5]}, 0.0, {"BTC": 1.0}, E0=1000.0)
    assert r["equity"][0] == pytest.approx(1000 + 50 - 0.05)                      # $500 long, +10%, 1 bp on $500
    assert r["equity"][1] == pytest.approx(r["equity"][0])                       # drift to 52% is inside the band
    assert r["traded"] == [500.0, 0.0]


def test_walk_and_parse_book():
    bids, asks = parse_book({"bids": [{"price": "99", "remaining_base_amount": "1"}, {"price": "98", "remaining_base_amount": "2"}],
                             "asks": [{"price": "101", "remaining_base_amount": "1"}, {"price": "101", "remaining_base_amount": "0.5"},
                                      {"price": "103", "remaining_base_amount": "1"}]})
    assert bids[0] == (99.0, 1.0) and asks[0] == (101.0, 1.5)
    vwap, used, short = walk(asks, 2.0)
    assert vwap == pytest.approx((1.5 * 101 + 0.5 * 103) / 2) and used == 2 and not short
    vwap, used, short = walk(asks, 5.0)
    assert short and vwap == pytest.approx((1.5 * 101 + 3.5 * 103) / 5)


# ------------------------------------------------------------------ paper runner against a fake Lighter
class FakeLighter:
    """orderBookDetails, candles (1d / 4h, a deterministic up-trend, the in-progress bar included, count_back treated
    as a floor like the real API), orderBookOrders, fundings."""
    IDS = {"ETH": 0, "BTC": 1, "SOL": 2}

    def __init__(self, clock, t_end):
        self.clock = clock
        self.calls = []
        self.fund_value = 0.5
        self.fund_direction = "long"
        self.fail_fundings = False
        self.empty_candles = False
        self.drop_prev_bar = False
        self.series = {}
        for res, bar in (("1d", DAY), ("4h", H4)):
            for a, mid in self.IDS.items():
                rng = random.Random(mid * 7 + bar)
                p, rows = 1000.0 * (mid + 1), []
                n = 900 if res == "1d" else 2400
                t0 = t_end - n * bar
                drift = 0.004 if res == "1d" else 0.0007
                for i in range(n + 40):
                    o = p
                    p *= math.exp(drift + rng.gauss(0, 0.01))
                    rows.append({"t": (t0 + i * bar) * 1000, "o": o, "h": max(o, p) * 1.002, "l": min(o, p) * 0.998, "c": p})
                self.series[(res, mid)] = rows

    def get(self, path, params=None):
        self.calls.append((path, dict(params or {})))
        now = self.clock()
        if path.endswith("orderBookDetails"):
            return {"order_book_details": [{"symbol": a, "market_id": i, "market_type": "perp", "price_decimals": 2,
                                            "size_decimals": 4, "min_base_amount": "0.0001", "min_quote_amount": "10",
                                            "status": "active"} for a, i in self.IDS.items()]}
        if path.endswith("candles"):
            if self.empty_candles:
                return {"code": 200}
            res, mid = params["resolution"], params["market_id"]
            start, end = params["start_timestamp"], min(params["end_timestamp"], now)
            bar = DAY if res == "1d" else H4
            rows = [r for r in self.series[(res, mid)] if r["t"] <= end * 1000]
            if self.drop_prev_bar:
                cur = int(now // bar) * bar
                rows = [r for r in rows if r["t"] < (cur - bar) * 1000]
            in_window = [r for r in rows if r["t"] >= start * 1000]
            return {"c": in_window if len(in_window) >= params["count_back"] else rows[-params["count_back"]:]}
        if path.endswith("orderBookOrders"):
            mid = params["market_id"]
            px = self.price(mid, now)
            return {"bids": [{"price": str(round(px - 0.05 - 0.1 * k, 2)), "remaining_base_amount": "0.02"} for k in range(50)],
                    "asks": [{"price": str(round(px + 0.05 + 0.1 * k, 2)), "remaining_base_amount": "0.02"} for k in range(50)]}
        if path.endswith("fundings"):
            if self.fail_fundings:
                raise RuntimeError("GET /api/v1/fundings failed")
            s, e = params["start_timestamp"], params["end_timestamp"]
            hs = range((s // 3600 + 1) * 3600, e + 1, 3600)
            return {"fundings": [{"timestamp": h, "value": str(self.fund_value), "rate": "0.0012",
                                  "direction": self.fund_direction} for h in hs]}
        raise AssertionError(path)

    def price(self, mid, now):
        rows = self.series[("4h", mid)]
        last = [r for r in rows if r["t"] <= now * 1000][-1]
        return round(last["o"], 2)


@pytest.fixture
def rig(tmp_path):
    t = {"now": 2_000_000_000 - (2_000_000_000 % DAY)}  # a UTC midnight: both books due

    def clock():
        return t["now"]
    fake = FakeLighter(clock, t["now"])
    mem = {"mb": 2000.0}
    tp = TrendPaper(tmp_path, fake, clock=clock, mem=lambda: mem["mb"])
    return tp, fake, t, mem, tmp_path


def _rows(folder, kind=None):
    out = []
    for p in sorted(Path(folder).glob("trend-*.jsonl")):
        out += [json.loads(x) for x in p.read_text().splitlines() if x.strip()]
    return [r for r in out if kind is None or r["kind"] == kind]


def _qty(tp, m):
    return {a: sum(s["qty"][a] for s in tp.state["books"][m]["sub"].values()) for a in T.ASSETS}


def test_paper_start_rebalances_both_books_and_fills_at_the_book(rig):
    tp, fake, t, mem, folder = rig
    t["now"] += SETTLE_S - 10
    tp.step()
    assert tp.state["books"]["1d"]["last_bar"] is None                    # settle delay after the boundary
    t["now"] += 10
    tp.step()
    for m in ("1d", "4h"):
        b = tp.state["books"][m]
        assert b["last_bar"] == t["now"] - SETTLE_S
        assert len(b["sub"]) == (9 if m == "1d" else 6)
    fills = _rows(folder, "fill")
    assert fills, "an up-trend must open longs"
    for f in fills:
        assert f["side"] == "buy" and f["vwap"] > f["mid"] and f["slip_mid_bps"] > 0 and f["crossed_qty"] == 0
        assert f["research_bps"] == T.RESEARCH_SLIP_BPS[f["sym"]]
    # the books lost exactly the slippage they paid against the mid
    mids = tp.state["mids"]
    for m in ("1d", "4h"):
        b = tp.state["books"][m]
        assert tp.book_equity(m, mids) == pytest.approx(2000.0 - b["slip_paid_mid"], abs=1e-9)
        for sub in b["sub"].values():                                       # k = 1, vol scale capped at 1.5, / 3 assets
            gross = sum(abs(q) * mids[a] for a, q in sub["qty"].items())
            assert gross <= 1.5 * tp.sub_equity(sub, mids) * 1.001 and min(sub["qty"].values()) >= 0
    # a second tick in the same bar does nothing
    n = len(fills)
    t["now"] += 15
    tp.step()
    assert len(_rows(folder, "fill")) == n


def test_candle_requests_are_sized_to_the_window(rig):
    tp, fake, t, mem, folder = rig
    t["now"] += SETTLE_S
    tp.step()
    fake.calls.clear()
    t["now"] += H4
    tp.step()
    asks = [c for path, c in fake.calls if path.endswith("candles")]
    assert asks and all(c["count_back"] <= 4 and c["end_timestamp"] - c["start_timestamp"] == c["count_back"] * H4
                        for c in asks)


def test_paper_4h_book_rebalances_every_4h_and_1d_waits(rig):
    tp, fake, t, mem, folder = rig
    t["now"] += SETTLE_S
    tp.step()
    t["now"] += H4
    tp.step()
    assert tp.state["books"]["4h"]["last_bar"] == t["now"] - SETTLE_S
    assert tp.state["books"]["1d"]["last_bar"] == t["now"] - SETTLE_S - H4
    assert len(_rows(folder, "rebalance")) == 3


def test_missed_bars_are_counted_and_only_the_latest_bar_is_traded(rig):
    tp, fake, t, mem, folder = rig
    t["now"] += SETTLE_S
    tp.step()
    t["now"] += 3 * H4
    tp.step()
    assert tp.state["books"]["4h"]["missed_bars"] == 2 and len(_rows(folder, "missed_bars")) == 1
    assert len([r for r in _rows(folder, "rebalance") if r["menu"] == "4h"]) == 2


def test_paper_state_survives_a_restart(rig):
    tp, fake, t, mem, folder = rig
    t["now"] += SETTLE_S
    tp.step()
    eq = {m: tp.book_equity(m, tp.state["mids"]) for m in ("1d", "4h")}
    tp2 = TrendPaper(folder, fake, clock=tp.clock, mem=tp.mem)
    assert {m: tp2.book_equity(m, tp.state["mids"]) for m in ("1d", "4h")} == eq
    t["now"] += 15
    tp2.step()
    assert len(_rows(folder, "rebalance")) == 2                            # nothing re-traded after the restart
    t["now"] += H4                                                        # a restart across a boundary trades it once
    tp3 = TrendPaper(folder, fake, clock=tp.clock, mem=tp.mem)
    tp3.step()
    tp3.step()
    assert len(_rows(folder, "rebalance")) == 3


def test_a_stale_or_empty_candle_answer_never_trades(rig):
    tp, fake, t, mem, folder = rig
    t["now"] += SETTLE_S
    tp.step()
    n = len(_rows(folder, "fill"))
    last = tp.state["books"]["4h"]["last_bar"]
    fake.empty_candles = True                       # the refetch fails: the cached in-progress candle must not be used
    t["now"] += H4
    tp.step()
    assert tp.state["books"]["4h"]["last_bar"] == last and len(_rows(folder, "fill")) == n
    assert any(r.get("stage") == "rebalance 4h" for r in _rows(folder, "error"))
    fake.empty_candles = False
    t["now"] += 15
    tp.step()
    assert tp.state["books"]["4h"]["last_bar"] == last + H4


def test_the_new_bar_must_exist_before_trading(rig):
    tp, fake, t, mem, folder = rig
    t["now"] += SETTLE_S
    tp.step()
    nxt = t["now"] - SETTLE_S + H4
    for (res, mid), rows in fake.series.items():   # Lighter's clock behind ours: no 4h candle for the new bar yet
        if res == "4h":
            fake.series[(res, mid)] = [r for r in rows if r["t"] < nxt * 1000]
    t["now"] = nxt + SETTLE_S
    assert tp.rebalance("4h", t["now"]) == "wait"


def test_paper_funding_charges_the_position_held_at_each_hour(rig):
    tp, fake, t, mem, folder = rig
    start = t["now"]
    t["now"] += SETTLE_S
    tp.step()
    q = {m: _qty(tp, m) for m in ("1d", "4h")}
    t["now"] = start + 2 * 3600 + 100                                     # the 01:00 and 02:00 hours are published
    tp.step()
    rows = _rows(folder, "funding")
    assert {r["ts"] for r in rows} == {start + 3600, start + 7200}         # the 00:00 event predates our first trade
    for r in rows:
        assert r["paid"] == pytest.approx(q[r["menu"]][r["sym"]] * fake.fund_value)  # direction long: longs pay
    for m in ("1d", "4h"):
        want = 2 * sum(q[m][a] for a in T.ASSETS) * fake.fund_value
        assert tp.state["books"][m]["funding_paid"] == pytest.approx(want)
    # nothing is charged twice
    t["now"] += 60
    tp.step()
    assert len(_rows(folder, "funding")) == len(rows)


def test_short_direction_funding_is_received_by_longs(rig):
    tp, fake, t, mem, folder = rig
    fake.fund_direction = "short"
    start = t["now"]
    t["now"] += SETTLE_S
    tp.step()
    q = _qty(tp, "1d")
    t["now"] = start + 3600 + 100
    tp.step()
    assert tp.state["books"]["1d"]["funding_paid"] == pytest.approx(-sum(q.values()) * fake.fund_value)


def test_a_failing_funding_call_does_not_block_the_rebalance(rig):
    tp, fake, t, mem, folder = rig
    start = t["now"]
    t["now"] += SETTLE_S
    tp.step()
    fake.fail_fundings = True
    t["now"] = start + H4 + SETTLE_S
    tp.step()
    assert tp.state["books"]["4h"]["last_bar"] == start + H4
    assert any(r.get("stage") == "funding" for r in _rows(folder, "error"))
    n_calls = len([c for c in fake.calls if c[0].endswith("fundings")])
    t["now"] += 15
    tp.step()                                                              # throttled: no new funding call for 2 min
    assert len([c for c in fake.calls if c[0].endswith("fundings")]) == n_calls


def test_a_revised_close_is_logged(rig):
    tp, fake, t, mem, folder = rig
    start = t["now"]
    t["now"] += SETTLE_S
    tp.step()
    for (res, mid), rows in fake.series.items():   # the venue changes the close we used after we read it
        if res == "4h":
            for r in rows:
                if r["t"] == (start - H4) * 1000:
                    r["c"] *= 1.001
    tp.candles["4h"] = {}                          # force a full refetch, as after a restart
    t["now"] = start + H4 + SETTLE_S
    tp.step()
    rev = _rows(folder, "candle_revised")
    assert len(rev) == 3 and all(abs(r["bps"] - 10.0) < 1e-6 for r in rev)


def test_fill_prices_cross_inside_the_book_at_mid():
    px = fill_prices({"a": 2.0, "b": -1.0}, vwap=101.0, mid=100.0)       # net +1 goes to the market
    assert px == {"a": pytest.approx(100.5), "b": 100.0}
    cash = -(2.0 * px["a"]) + 1.0 * px["b"]
    assert cash == pytest.approx(-1.0 * 101.0)                            # book cash = -net x vwap
    assert fill_prices({"a": 1.0, "b": -1.0}, vwap=100.0, mid=100.0) == {"a": 100.0, "b": 100.0}
    assert fill_prices({"a": 1.0, "b": 3.0}, vwap=101.0, mid=100.0) == {"a": 101.0, "b": 101.0}


def test_paper_waits_for_the_closed_candle_then_gives_up(rig):
    tp, fake, t, mem, folder = rig
    fake.drop_prev_bar = True
    t["now"] += SETTLE_S
    tp.step()
    assert tp.state["books"]["1d"]["last_bar"] is None
    t["now"] += 1800
    tp.step()
    assert tp.state["books"]["1d"]["stale_bars"] == 1 and len(_rows(folder, "stale_bar")) == 2
    assert not _rows(folder, "fill")


def test_paper_pauses_while_memory_is_low(rig):
    tp, fake, t, mem, folder = rig
    mem["mb"] = 650.0
    t["now"] += SETTLE_S
    tp.step()
    assert not fake.calls and _rows(folder, "mem_pause")
    mem["mb"] = 900.0
    t["now"] += 300
    tp.step()
    assert tp.state["mem_pause_s"] == pytest.approx(300) and tp.state["books"]["1d"]["last_bar"] is not None
    assert _rows(folder, "fill")[0]["delay_s"] == SETTLE_S + 300.0


def test_weekly_report(rig):
    tp, fake, t, mem, folder = rig
    t["now"] += SETTLE_S
    tp.step()
    t["now"] += 3600
    tp.step()
    bands = {"binance_1d": {"bands": {"1": {"ret_pct": {"5": -4.0, "50": 0.0, "95": 6.0}, "mdd_pct": {"5": -6.0, "50": -1.0, "95": 0.0}}}},
             "binance_4h": {"bands": {"1": {"ret_pct": {"5": -4.0, "50": 0.0, "95": 6.0}, "mdd_pct": {"5": -6.0, "50": -1.0, "95": 0.0}}}}}
    text = build(folder, bands, now=t["now"])
    assert "## Books" in text and "| 1d |" in text and "| 4h |" in text and "inside" in text and "-0.00" not in text
    bp = folder / "bands.json"
    bp.write_text(json.dumps(bands))
    out = write_report(folder, bp, now=t["now"])
    assert out.exists() and (folder / "report-latest.md").read_text() == text


def test_verdict():
    band = {"ret_pct": {"5": -5.0, "50": 0.0, "95": 8.0}, "mdd_pct": {"5": -9.0, "50": -3.0, "95": 0.0}}
    assert verdict(-6.0, -2.0, band).startswith("return below")
    assert verdict(9.0, -2.0, band).startswith("return above")
    assert verdict(1.0, -10.0, band).endswith("deeper than 95% of backtest windows")
    assert verdict(1.0, -1.0, None) == "no band"
