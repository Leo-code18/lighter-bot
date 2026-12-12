"""Audit dec13, angle crash: faults found by crashing the real PairController (no shutdown, nothing saved at the end)
and building the next one from the saved state file, as a restart of the bot does. Each test fails on a18f9e0."""
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import dn_fixtures                                                   # noqa: E402
from dn_fixtures import Clock, FakeFeed, HL_PX, HL_SPECS, TX_PX, TX_SPECS, build_pair, make_cfg, tick_all   # noqa: E402
from lbot.journal import Journal                                     # noqa: E402
from lbot.paper import Fill, PaperExchange                           # noqa: E402
from lbot.risk import DayStore, RiskManager                          # noqa: E402
from lbot.strategies import dn_config as dncfg                       # noqa: E402
from lbot.strategies.delta_neutral import HEDGE, TX, FundingBook, Leg, PairController, epoch_start   # noqa: E402
from lbot.strategies.dn_risk import LegRisk                          # noqa: E402

H = 3600.0
EQUAL = {"mode": "equal", "max_weight": 1.0}


def settled_cfg(tmp, window_h=0, resume=False):
    cfg = make_cfg(tmp, profile="mechanics", primary_env="rh", hedge_env="mainnet", alloc=EQUAL,
                   boost={"directions": {"BTC": -1}, "auto": {"window_h": window_h, "lead": 3}},
                   funding={"settled": True})
    cfg["paper"]["resume"] = resume
    return cfg


def build(tmp, clock, cfg, mode):
    """dn_fixtures.build_pair with the controller in `mode`. Testnet/live keep their positions on the venue across a
    restart: the paper exchanges here stand in for the venue's adapters, and the caller puts the venue's positions
    back on the new ones (restore) as the adapter would read them."""
    txf, hlf = FakeFeed(TX_SPECS, clock), FakeFeed(HL_SPECS, clock)
    for s in TX_SPECS:
        txf.set(s, *TX_PX[s])
        hlf.set(s, *HL_PX[s])
    cap, hl_cap = cfg["capital_usd"], cfg["dn"]["hedge_capital_usd"]
    tx_ex = PaperExchange(txf, TX_SPECS, cap, 0.3, 0.3, 1.5, clock=clock, latency_taker_s=0.4, taker_fee_bps=4.5,
                          modify_keeps_queue=True, mmr=0.012)
    hl_ex = PaperExchange(hlf, HL_SPECS, hl_cap, 0.3, 0.3, 1.5, clock=clock, latency_taker_s=0.3, taker_fee_bps=4.5,
                          mmr=0.0125)
    for f, ex in ((txf, tx_ex), (hlf, hl_ex)):
        f.on_trades.append(ex.on_trades)
        f.on_book.append(ex.on_book)
    root = Path(cfg["_root"])
    tx_risk = LegRisk(dncfg.leg_risk_params(cfg, TX), cap, TX_SPECS, root, leg=TX, dn=cfg["dn"], clock=clock)
    hl_risk = LegRisk(dncfg.leg_risk_params(cfg, HEDGE), hl_cap, HL_SPECS, root, leg=HEDGE, dn=cfg["dn"], clock=clock)
    pair = RiskManager(dncfg.leg_risk_params(cfg), cap + hl_cap, TX_SPECS, root,
                       day_store=DayStore(root / "state" / "day.json"), clock=clock)
    fb = FundingBook(cfg["dn"]["carry"]["tau_h"], clock, cfg["dn"]["carry"].get("exit_tau_h"))
    for s in TX_SPECS:
        fb.update(TX, s, 0.0)
        fb.update(HEDGE, s, 0.0)
    mmr = {s: 0.012 for s in TX_SPECS}
    ctl = PairController(cfg, mode, Leg(TX, tx_ex, txf, TX_SPECS, tx_risk, paper=True, mmr=mmr, venue="lighter"),
                         Leg(HEDGE, hl_ex, hlf, HL_SPECS, hl_risk, paper=True, mmr={**mmr}, venue="lighter"),
                         Journal(root / "logs" / "dn-test", prefix="dn"), pair, fb, clock=clock,
                         state_path=root / "state" / "dn.json")
    ctl.mono = clock
    return ctl, txf, hlf, tx_ex, hl_ex


def hold(tx_ex, hl_ex, units, px=80000.0):
    for ex, u in ((tx_ex, units), (hl_ex, -units)):
        ex.restore({"capital": ex.capital, "pos": {"BTC": {"size": u, "avg_px": px, "n_fills": 1}} if u else {}})


def feed(ctl, hours: dict, px=80000.0):
    ctl.note_settled(TX, "BTC", {h: (p, px * p / 100.0) for h, (p, _) in hours.items()})
    ctl.note_settled(HEDGE, "BTC", {h: (q, px * q / 100.0) for h, (_, q) in hours.items()})


def records(root, kind):
    out = []
    for f in sorted((Path(root) / "logs" / "dn-test").glob("dn-*.jsonl")):
        out += [r for r in map(json.loads, f.read_text(encoding="utf-8").splitlines()) if r.get("kind") == kind]
    return out


async def advance(ctl, clock, txf, hlf, s):
    clock.advance(s)
    txf.touch()
    hlf.touch()
    await tick_all(ctl)


# ------------------------------------------------------------------------------------------------ crash-1 (MED)

async def test_crash_1_a_rate_limit_halt_survives_a_restart(tmp_path):
    """A leg's rate-limit halt ("N rate-limit answers in 10 min") stops all new risk until a human types `resume`
    (resume() clears it, L5). It is kept in neither the state file nor the day file, so any restart (the supervisor
    after a fatal loop, the owner deploying a fix, a reboot) silently lifts it and the bot trades again into the
    venue that was answering 429."""
    clock = Clock()
    cfg = make_cfg(tmp_path)
    ctl, txf, hlf, tx_ex, hl_ex = build_pair(tmp_path, clock, cfg)
    await tick_all(ctl)
    leg = ctl.hl
    n = int(leg.risk.p["rate_breaches_halt"])
    for _ in range(n):                                   # what send() does on each rate-limited answer
        leg.breaches.append(clock())
        leg.risk.note_rate_breach(sum(1 for t in leg.breaches if clock() - t < 600))
    assert leg.risk.rate_halt and leg.risk.halted() is not None
    await advance(ctl, clock, txf, hlf, 1.0)
    ctl.save_state()                                     # whatever the last save was before the crash
    del ctl                                              # crash: no shutdown
    again, txf, hlf, *_ = build_pair(tmp_path, clock, cfg)
    await advance(again, clock, txf, hlf, 1.0)
    assert again.hl.risk.halted() is not None, "the rate-limit halt was lifted by the restart, with no `resume`"


# ------------------------------------------------------------------------------------------------ crash-2 (LOW)

async def test_crash_2_testnet_an_hour_noted_before_a_restart_is_still_booked_and_scored(tmp_path):
    """Testnet/live: at each change of hour the pair notes what both legs held; the hour is booked (funding
    estimate) and scored against the hourly boost when both exchanges' settled records come in, 20-60 s later.
    The note is saved (fund_pending, funding_hour) but restored only under paper.resume: a testnet/live restart in
    that window loses the hour for good, from the ledger's funding and from the boosted-hour count."""
    hour0 = 1_800_000_000 // 3600 * 3600
    nxt = hour0 + 3600
    out = {}
    for crash in (False, True):
        tmp = tmp_path / ("crash" if crash else "nocrash")
        clock = Clock(float(hour0) + 60.0)
        cfg = settled_cfg(tmp)
        ctl, txf, hlf, tx_ex, hl_ex = build(tmp, clock, cfg, "testnet")
        hold(tx_ex, hl_ex, -0.015)
        await tick_all(ctl)
        await advance(ctl, clock, txf, hlf, H)           # the hour ends with 0.015 short on the primary
        assert nxt in ctl._fund_pending
        ctl.save_state()                                 # saved with the note (any save: a console line, a ledger write)
        if crash:
            del ctl                                      # crash before the settled records came in
            clock.advance(10.0)
            ctl, txf, hlf, tx2, hl2 = build(tmp, clock, cfg, "testnet")
            hold(tx2, hl2, -0.015)                       # the venue still holds the positions
            await tick_all(ctl)
        feed(ctl, {nxt: (0.0010, 0.0004)})
        await advance(ctl, clock, txf, hlf, 1.0)
        got = [r["result"] for r in records(tmp, "gap") if r["hour"] == nxt]
        fund = [r for r in records(tmp, "funding") if r.get("hour") == nxt]
        out[crash] = (got, len(fund), ctl.ledger.boosted_h)
    assert out[False] == (["boosted"], 2, 1)             # without the restart: scored and booked on both legs
    assert out[True] == out[False], f"the hour noted before the restart was lost: {out[True]}"


# ------------------------------------------------------------------------------------------------ crash-3 (LOW)

async def test_crash_3_testnet_fills_are_still_in_the_ledger_after_a_crash(tmp_path):
    """Testnet/live: the ledger (volume, fees, legging cost, funding: the weekly cost budget's input) is saved on a
    fill only under paper.resume; otherwise every 5 minutes. A crash loses up to 5 minutes of fills from it, while
    the journal keeps them: the week's ledger under-counts after every crash."""
    clock = Clock()
    cfg = make_cfg(tmp_path)
    ctl, txf, hlf, tx_ex, hl_ex = build(tmp_path, clock, cfg, "testnet")
    await tick_all(ctl)                                  # the first tick writes the ledger and saves
    f = Fill("BTC", False, 80000.0, 0.005, clock(), 1, fee_usd=0.06, maker=True, mid=80000.05)
    tx_ex.book.apply(f)
    ctl.on_fill(ctl.tx, f)                               # what the adapter's fill callback does
    for _ in range(4):
        await advance(ctl, clock, txf, hlf, 15.0)        # a minute of normal ticks
    assert ctl.ledger.tx_fills == 1
    del ctl                                              # crash
    back, *_ = build(tmp_path, clock, cfg, "testnet")
    assert len([r for r in records(tmp_path, "fill") if r["leg"] == TX]) == 1
    assert back.ledger.tx_fills == 1 and back.ledger.tx_volume == pytest.approx(400.0), \
        "a fill the journal has was lost from the restored ledger"


# ------------------------------------------------------------------------------------------------ crash-4 (LOW)

async def test_crash_4_the_hour_paid_at_monday_0000_stays_in_the_old_week_across_a_restart(tmp_path):
    """The hour paid at Monday 00:00 was held on Sunday 23:00-24:00: it belongs to the old week (clock-1), and it is
    settled ~20-50 s after the roll. The roll's archived week (_closed) is not saved: once the first save after the
    roll has written the new week's ledger (within 2 s), a restart before the settled records arrive books the
    old week's last hour (its boosted hour, its funding) into the NEW week, and the old week's `epoch` record is
    never corrected. Without the restart it is booked into the old week."""
    monday = epoch_start(1_800_000_000) + 7 * 86400
    results = {}
    for crash in (False, True):
        tmp = tmp_path / ("crash" if crash else "nocrash")
        clock = Clock(monday - 120.0)
        cfg = settled_cfg(tmp, resume=True)
        ctl, txf, hlf, tx_ex, hl_ex = build_pair(tmp, clock, cfg, carry=0.0)
        hold(tx_ex, hl_ex, -0.015)
        await tick_all(ctl)
        await advance(ctl, clock, txf, hlf, 125.0)       # Monday 00:00:05: the week rolls, the hour is noted
        await advance(ctl, clock, txf, hlf, 3.0)         # ... and saved within 2 s (a dirty account)
        assert ctl.ledger.epoch == monday and monday in ctl._fund_pending
        if crash:
            del ctl
            clock.advance(10.0)
            ctl, txf, hlf, *_ = build_pair(tmp, clock, cfg, carry=0.0)
        feed(ctl, {monday: (0.0010, 0.0004)})            # settled: short primary was the boosted direction
        await advance(ctl, clock, txf, hlf, 1.0)
        old = [r for r in records(tmp, "epoch") if r["epoch"] == monday - 7 * 86400]
        results[crash] = (ctl.ledger.boosted_h, old[-1]["boosted_h"] if old else None)
    assert results[False] == (0, 1)                      # without a restart: the old week's hour
    assert results[True] == results[False], f"after a restart the old week's last hour moved: {results[True]}"
