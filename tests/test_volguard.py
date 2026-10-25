"""Volatility guard: calendar, scheduled blackouts, hour-of-day windows, live 1-minute filter, pair advice,
engine wiring. All offline."""
from datetime import datetime, timezone
from pathlib import Path

import pytest

from lbot import config as cfgmod
from lbot.orders import Place, Veto
from lbot.volguard import ET, DEFAULTS, VolGuard, load_calendar, merge, parse_local, parse_windows
from conftest import build_engine, refresh

ROOT = Path(__file__).resolve().parent.parent
UTC = timezone.utc


def ts(s: str) -> float:
    return datetime.fromisoformat(s).replace(tzinfo=UTC).timestamp()


@pytest.fixture
def events():
    return load_calendar(ROOT / "data" / "events.yaml")


# ------------------------------------------------------------------ calendar
def test_calendar_converts_et_to_utc_with_daylight_saving(events):
    cpi_oct = next(e for e in events if e.kind == "CPI" and e.at == ts("2026-10-14T12:30"))   # EDT: UTC-4
    cpi_nov = next(e for e in events if e.kind == "CPI" and e.at == ts("2026-11-10T13:30"))   # EST: UTC-5
    assert cpi_oct.start == ts("2026-10-14T12:00") and cpi_oct.end == ts("2026-10-14T13:00")
    assert cpi_nov.end - cpi_nov.start == 3600
    fomc = next(e for e in events if e.kind == "FOMC" and e.at == ts("2026-10-28T18:00"))
    assert fomc.start == ts("2026-10-28T17:30") and fomc.end == ts("2026-10-28T19:30")      # +90 min presser
    elec = next(e for e in events if e.kind == "ELECTION")
    assert elec.at is None and elec.start == ts("2026-11-03T23:00") and elec.end == ts("2026-11-04T11:00")
    assert [e.start for e in events] == sorted(e.start for e in events)


def test_missing_calendar_is_empty_not_an_error(tmp_path):
    assert load_calendar(tmp_path / "nope.yaml") == []


def test_parse_local_honours_z():
    assert parse_local("2026-11-10 13:30Z") == ts("2026-11-10T13:30") == parse_local("2026-11-10 08:30", ET)


# ------------------------------------------------------------------ scheduled blackouts
def test_event_blackout_only_when_enabled(events):
    t_in, t_out = ts("2026-11-10T13:45"), ts("2026-11-10T14:05")
    off = VolGuard({}, events)                                          # default: blackouts OFF
    assert off.scheduled(t_in) is None and off.reasons("BTC", t_in) == []
    on = VolGuard({"events": {"enabled": True}}, events)
    assert on.scheduled(t_in) == "event:CPI" and on.blocked("ETH", t_in)
    assert on.scheduled(t_out) is None
    assert VolGuard({"enabled": False, "events": {"enabled": True}}, events).scheduled(t_in) is None


def test_hour_of_day_windows_by_weekday_and_wrapping():
    w = VolGuard({"windows": {"enabled": True, "list": [
        {"name": "us-open", "tz": "America/New_York", "days": "mon-fri", "start": "09:30", "end": "10:30"},
        {"name": "late", "tz": "UTC", "days": "sat", "start": "23:00", "end": "01:00"}]}})
    assert w.scheduled(ts("2026-10-26T13:45")) == "window:us-open"     # Monday 09:45 EDT
    assert w.scheduled(ts("2026-10-25T13:45")) is None                 # Sunday
    assert w.scheduled(ts("2026-11-02T14:45")) == "window:us-open"     # Monday 09:45 EST (clocks changed)
    assert w.scheduled(ts("2026-10-31T23:30")) == "window:late"        # Saturday 23:30
    assert w.scheduled(ts("2026-11-01T00:30")) == "window:late"        # ... wraps into Sunday 00:30
    assert w.scheduled(ts("2026-11-02T00:30")) is None                 # Monday 00:30: Sunday did not start one


def test_parse_windows_day_ranges():
    (w,) = parse_windows([{"days": "fri-mon", "start": "00:00", "end": "01:00"}])
    assert w.days == frozenset({4, 5, 6, 0})


# ------------------------------------------------------------------ live filter
def feed(g, sym, t0, prices, dt=1.0):
    for i, p in enumerate(prices):
        g.observe(sym, p, t0 + i * dt)
    return t0 + (len(prices) - 1) * dt


def test_live_filter_trips_on_range_waits_for_calm_then_clears():
    g = VolGuard({"live": {"enabled": True, "calm_min": 2}})
    t = feed(g, "BTC", 0.0, [80000.0] * 61)
    assert g.live("BTC", t) is None
    t = feed(g, "BTC", t + 1, [80000.0 + 10 * i for i in range(30)])    # +290 = 36 bps: under the move limit...
    assert g.live("BTC", t) is None
    t = feed(g, "BTC", t + 1, [80290.0 + 40 * i for i in range(10)])    # ... range now > 51 bps
    assert g.live("BTC", t).startswith("vol:range")
    assert g.blocked("BTC", t + 30) and g.live("BTC", t + 30) == "vol:calm"
    t = feed(g, "BTC", t + 1, [80650.0] * 200)                          # flat: stays calm
    assert g.live("BTC", t) is None and not g.blocked("BTC", t)
    assert g.live("ETH", t) is None                                     # per market


def test_live_filter_needs_a_full_minute_and_uses_per_market_thresholds():
    g = VolGuard({"live": {"enabled": True}})
    t = feed(g, "ETH", 0.0, [2400.0, 2412.0, 2400.0])                   # 50 bps, but only 3 s of data
    assert g.live("ETH", t) is None
    t = feed(g, "ETH", t + 1, [2400.0] * 60 + [2412.0])                 # 50 bps < ETH's 53 / 74
    assert g.live("ETH", t) is None
    t = feed(g, "BTC", 0.0, [80000.0] * 60 + [80320.0])                 # 40 bps > BTC's 37 bps move limit
    assert g.live("BTC", t).startswith("vol:jump")
    assert g.thresholds("SOL") == (83.0, 58.0) and g.thresholds("XYZ") == (51.0, 37.0)


def test_live_filter_off_by_default_ignores_spikes():
    g = VolGuard({})
    feed(g, "BTC", 0.0, [80000.0] * 60 + [90000.0])
    assert g.live("BTC", 61.0) is None


# ------------------------------------------------------------------ pair advice
def test_pair_advice_before_and_during_an_event_only(events):
    g = VolGuard({"pair": {"lead_min": 120, "leverage_scale": 0.5, "adl_scale": 0.75}}, events)
    a = g.pair_advice(ts("2026-11-10T11:30"))                           # 90 min before the CPI blackout
    assert a and a.event.kind == "CPI" and a.starts_in_s == 5400 and a.leverage_scale == 0.5 and a.adl_scale == 0.75
    assert g.pair_advice(ts("2026-11-10T13:40")).starts_in_s < 0        # during
    assert g.pair_advice(ts("2026-11-10T09:00")) is None                # too early
    assert VolGuard({"pair": {"enabled": False}}, events).pair_advice(ts("2026-11-10T13:40")) is None
    assert g.next_event(ts("2026-11-10T14:05")).kind == "NFP"              # 4 Dec comes before 9 Dec FOMC


def test_from_cfg_reads_the_calendar_and_variant_overrides(cfg):
    cfg["volguard"]["events"]["file"] = str(ROOT / "data" / "events.yaml")
    g = VolGuard.from_cfg(cfg, cfg["_root"])
    assert g.events and not g.event_blackout
    g2 = VolGuard.from_cfg(cfg, cfg["_root"], variant={"volguard": {"events": {"enabled": True}}})
    assert g2.event_blackout and g2.scheduled(ts("2026-11-10T13:45")) == "event:CPI"
    assert merge(DEFAULTS, {"live": {"calm_min": 9}})["live"]["max_range_bps"] == DEFAULTS["live"]["max_range_bps"]


@pytest.mark.parametrize("bad", [{"live": {"window_s": 5}}, {"live": {"max_range_bps": 0}},
                                 {"events": {"before_min": -1}}, {"pair": {"leverage_scale": 1.5}}])
def test_config_validation(cfg, bad):
    cfg["volguard"] = merge(cfg["volguard"], bad)
    with pytest.raises(cfgmod.ConfigError):
        cfgmod.validate(cfg)


# ------------------------------------------------------------------ engine wiring
@pytest.mark.asyncio
async def test_engine_pulls_quotes_and_refuses_new_risk_but_keeps_the_position(cfg, feed, clock):
    cfg["volguard"]["live"]["enabled"] = True
    eng = build_engine(cfg, feed, clock)
    for _ in range(70):                                                 # a calm minute, quotes up
        refresh(clock, feed, eng.ref)
        await eng.tick()
        clock.advance(1.0)
    assert any(o.symbol == "BTC" for o in eng.live_orders())
    for p in (80050.0, 80200.0, 80400.0, 80600.0):                      # BTC reference runs 75 bps
        refresh(clock, feed, eng.ref, {"BTC": p, "ETH": 2400.05, "SOL": 100.005})
        await eng.tick()
        clock.advance(1.0)
    assert any(r.startswith("vol:") for r in eng._guards["BTC"])
    assert not [o for o in eng.live_orders("BTC") if o.status != "cancelling"]   # BTC quotes pulled
    with pytest.raises(Veto):
        eng.risk.approve(Place("BTC", False, 80000.0, 0.001, 99))
    assert not any(r.startswith("vol:") for r in eng._guards["ETH"])     # only the market that moved
    assert not [o for o in eng.live_orders() if o.tag in ("unwind", "flatten")]   # the guard closes nothing
