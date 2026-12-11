"""Volatility guard: calendar, scheduled blackouts, hour-of-day windows, live 1-minute filter, pair advice,
engine wiring. All offline."""
from datetime import datetime, timezone
from pathlib import Path

import pytest

from lbot import config as cfgmod
from lbot.orders import Place, Veto
from lbot.volguard import ET, DEFAULTS, Event, VolGuard, load_calendar, merge, parse_local, parse_windows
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


# ------------------------------------------------------------------ live filter (clock minutes, like the candles)
def feed(g, sym, t0, prices, dt=1.0):
    for i, p in enumerate(prices):
        g.observe(sym, p, t0 + i * dt)
    return t0 + (len(prices) - 1) * dt


def test_live_filter_trips_on_the_minute_range_waits_for_calm_then_clears():
    g = VolGuard({"live": {"enabled": True, "calm_min": 2}})
    t = feed(g, "BTC", 0.0, [80000.0] * 60)                             # minute 0, flat
    assert g.live("BTC", t) is None
    t = feed(g, "BTC", 60.0, [80000.0 + 10 * i for i in range(30)])     # minute 1: 290 = 36 bps range, move 36
    assert g.live("BTC", t) is None
    t = feed(g, "BTC", t + 1, [80290.0 + 40 * i for i in range(10)])    # still minute 1: range now 81 bps
    assert g.live("BTC", t) == "vol:range" and g.reasons("BTC", t) == ["vol:range"]   # constant strings
    assert g.blocked("BTC", t + 30) and g.live("BTC", t + 30) == "vol:calm"
    assert g.status(t)["minute_bps"]["BTC"]["range"] > 51 and g.status(t)["trips"] == 1
    t = feed(g, "BTC", 120.0, [80650.0] * 200)                          # flat minutes: calm runs out
    assert g.live("BTC", t) is None and not g.blocked("BTC", t)
    assert g.live("ETH", t) is None                                     # per market


def test_live_filter_move_is_against_the_previous_minutes_close():
    g = VolGuard({"live": {"enabled": True}})
    t = feed(g, "BTC", 0.0, [80000.0] * 60)
    t = feed(g, "BTC", 60.0, [80320.0])                                  # gap up 40 bps at the minute turn
    assert g.live("BTC", t) == "vol:jump"                                # range 0, move 40 > 37
    g2 = VolGuard({"live": {"enabled": True}})
    feed(g2, "ETH", 0.0, [2400.0] * 60)
    t = feed(g2, "ETH", 60.0, [2412.0])                                  # 50 bps < ETH's 53 move limit
    assert g2.live("ETH", t) is None
    assert g.thresholds("SOL") == (83.0, 58.0) and g.thresholds("XYZ") is None


def test_unknown_markets_are_not_filtered_and_bad_samples_ignored():
    g = VolGuard({"live": {"enabled": True}})
    feed(g, "XYZ", 0.0, [1.0, 2.0, 1.0])
    assert g.live("XYZ", 2.0) is None
    for bad in (0.0, -1.0, float("nan"), float("inf")):
        g.observe("BTC", bad, 1.0)
    assert "BTC" not in g._min


def test_clock_stepping_back_restarts_the_minute_and_never_extends_a_block():
    g = VolGuard({"live": {"enabled": True, "calm_min": 5}})
    feed(g, "BTC", 6000.0, [80000.0] * 30)
    feed(g, "BTC", 6030.0, [80500.0])                                    # 62 bps range: trip at t=6030
    assert g.live("BTC", 6031.0) == "vol:calm"
    g.observe("BTC", 80500.0, 5400.0)                                    # the clock jumps back 10 minutes
    assert g._over["BTC"] <= 5400.0
    assert g.live("BTC", 5400.0 + 301.0) is None                         # cleared on the new clock's calm


def test_a_gap_in_samples_forgets_the_old_close():
    g = VolGuard({"live": {"enabled": True}})
    feed(g, "BTC", 0.0, [80000.0] * 5)
    t = feed(g, "BTC", 600.0, [81000.0])                                 # 10 minutes later, 125 bps higher
    assert g.live("BTC", t) is None                                      # no fake "jump" across the gap


def test_shadow_records_trips_without_blocking():
    g = VolGuard({})                                                     # live off, shadow on (defaults)
    seen = []
    g.on_trip = lambda *a: seen.append(a)
    feed(g, "BTC", 0.0, [80000.0] * 60 + [90000.0])
    assert g.live("BTC", 61.0) is None and not g.blocked("BTC", 61.0)
    assert len(g.trips) == 1 and seen and seen[0][0] == "BTC"
    g.observe("BTC", 70000.0, 62.0)                                      # still inside calm: same trip
    assert len(g.trips) == 1
    off = VolGuard({"live": {"shadow": False}})
    feed(off, "BTC", 0.0, [80000.0] * 60 + [90000.0])
    assert off.trips == []


# ------------------------------------------------------------------ pair advice
def test_pair_advice_before_and_during_an_event_only(events):
    g = VolGuard({"pair": {"lead_min": 120, "leverage_scale": 0.5, "adl_scale": 0.75}}, events)
    a = g.pair_advice(ts("2026-11-10T11:30"))                           # 90 min before the CPI blackout
    assert a and a.event.kind == "CPI" and a.starts_in_s == 5400 and a.leverage_scale == 0.5 and a.adl_scale == 0.75
    assert g.pair_advice(ts("2026-11-10T13:40")).starts_in_s < 0        # during
    assert g.pair_advice(ts("2026-11-10T09:00")) is None                # too early
    assert VolGuard({"pair": {"enabled": False}}, events).pair_advice(ts("2026-11-10T13:40")) is None
    assert g.next_event(ts("2026-11-10T14:05")).kind == "NFP"           # 4 Dec comes before 9 Dec FOMC


def test_expired_calendar_warns(events, caplog):
    import logging
    with caplog.at_level(logging.WARNING):
        VolGuard({}, events, clock=lambda: events[-1].end + 1.0)
    assert "no future events" in caplog.text


def test_a_kind_that_ran_out_warns_while_others_go_on(caplog):
    """11 Dec 2026: the calendar ended with the CPI of 10 Dec and every bot said "no future events". With next
    year's FOMC meetings added that line goes quiet, and the CPI and jobs reports would be missing unnoticed."""
    import logging
    ev = [Event(k, k, ts(d + "T13:30"), ts(d + "T13:00"), ts(d + "T14:00"))
          for k, dates in (("FOMC", ("2026-10-28", "2026-12-09", "2027-01-27", "2027-03-17")),
                           ("CPI", ("2026-10-14", "2026-11-10", "2026-12-10")),
                           ("NFP", ("2026-11-06", "2026-12-04")),
                           ("ELECTION", ("2026-11-03",)))
          for d in dates]
    g = VolGuard({}, ev, clock=lambda: ts("2026-11-01T00:00"))
    assert g.kinds_run_out() == {} and g.run_out_text() == ""
    now = ts("2027-01-05T00:00")
    assert g.kinds_run_out(now) == {"CPI": ts("2026-12-10T14:00")}       # two jobs reports and one election: not
    assert g.run_out_text(now) == "CPI (the last one 2026-12-10)"        # kinds known to come round
    assert g.kinds_run_out(ts("2027-04-01T00:00")) == {"CPI": ts("2026-12-10T14:00"), "FOMC": ts("2027-03-17T14:00")}
    with caplog.at_level(logging.WARNING):
        VolGuard({}, ev, clock=lambda: now)
    assert "no CPI (the last one 2026-12-10) left" in caplog.text and "no future events" not in caplog.text
    caplog.clear()
    with caplog.at_level(logging.WARNING):
        VolGuard({}, ev, clock=lambda: ts("2026-11-01T00:00"))
        VolGuard({"pair": {"enabled": False}}, ev, clock=lambda: now)    # nothing uses the calendar: nothing to say
    assert "left" not in caplog.text


def test_the_calendar_file_says_what_it_is_missing(events):
    """The file as it stands on 11 Dec 2026: FOMC through November 2027; CPI and jobs reports end in Dec 2026."""
    g = VolGuard({}, events, clock=lambda: ts("2026-12-11T00:30"))
    assert g.next_event().kind == "FOMC" and g.next_event().at == ts("2027-01-27T19:00")     # 14:00 EST
    assert sorted(g.kinds_run_out()) == ["CPI", "NFP"]
    assert sum(1 for e in events if e.kind == "FOMC" and e.at > ts("2027-01-01T00:00")) == 8
    jun = next(e for e in events if e.kind == "FOMC" and ts("2027-06-01T00:00") < e.at < ts("2027-07-01T00:00"))
    assert jun.at == ts("2027-06-09T18:00")                              # 14:00 EDT


# ------------------------------------------------------------------ calendar details
def test_calendar_events_fall_on_weekdays_at_the_published_times(events):
    for e in events:
        if e.at is None:
            continue
        local = datetime.fromtimestamp(e.at, ET)
        assert local.weekday() < 5, e
        assert (local.hour, local.minute) == ({"FOMC": (14, 0)}.get(e.kind, (8, 30))), e


def test_span_events_kind_filter_and_file_values_beat_config(tmp_path):
    f = tmp_path / "ev.yaml"
    f.write_text("kinds:\n  FOMC: {after_min: 90}\nevents:\n"
                 "  - {kind: FOMC, at: '2026-12-09 14:00'}\n"
                 "  - {kind: CPI, at: '2026-12-10 08:30'}\n"
                 "  - {kind: OTHER, name: x, start: '2026-12-11 01:00Z', end: '2026-12-11 02:00Z'}\n", encoding="utf-8")
    ev = load_calendar(f, before_min=10, after_min=10)
    fomc, cpi, other = ev
    assert fomc.end - fomc.at == 90 * 60 and fomc.at - fomc.start == 10 * 60    # per-kind wins, config fills the rest
    assert cpi.end - cpi.at == 600 and other.start == ts("2026-12-11T01:00") and other.at is None
    assert [e.kind for e in load_calendar(f, kinds=["cpi"])] == ["CPI"]


def test_windows_enabled_alone_uses_the_history_windows():
    g = VolGuard({"windows": {"enabled": True}})
    assert g.scheduled(ts("2026-10-26T13:45")) == "window:us-open"      # Monday 09:45 EDT
    assert g.scheduled(ts("2026-10-26T12:30")) == "window:us-data"      # Monday 08:30 EDT


# ------------------------------------------------------------------ config
def test_from_cfg_reads_the_calendar_and_variant_overrides(cfg):
    cfg["volguard"]["events"]["file"] = str(ROOT / "data" / "events.yaml")
    g = VolGuard.from_cfg(cfg, cfg["_root"])
    assert g.events and not g.event_blackout
    g2 = VolGuard.from_cfg(cfg, cfg["_root"], variant={"volguard": {"events": {"enabled": True}}})
    assert g2.event_blackout and g2.scheduled(ts("2026-11-10T13:45")) == "event:CPI"
    assert merge(DEFAULTS, {"live": {"calm_min": 9}})["live"]["by_market"] == DEFAULTS["live"]["by_market"]


@pytest.mark.parametrize("bad", [{"live": {"calm_min": -1}}, {"live": {"by_market": {"BTC": {"max_range_bps": 0}}}},
                                 {"events": {"before_min": -1}}, {"pair": {"leverage_scale": 1.5}}])
def test_config_validation(cfg, bad):
    cfg["volguard"] = merge(cfg["volguard"], bad)
    with pytest.raises(cfgmod.ConfigError):
        cfgmod.validate(cfg)


def test_config_validation_covers_paper_variant_overrides(cfg):
    cfg["paper"]["variants"] = [{"name": "x", "volguard": {"live": {"by_market": {"ETH": {"max_jump_bps": 0}}}}}]
    with pytest.raises(cfgmod.ConfigError, match="paper variant x"):
        cfgmod.validate(cfg)


# ------------------------------------------------------------------ engine wiring
async def _ticks(eng, clock, feed_, n, prices=None, dt=0.2):
    for _ in range(n):
        refresh(clock, feed_, eng.ref, prices)
        await eng.tick()
        clock.advance(dt)


@pytest.mark.asyncio
async def test_engine_pulls_quotes_refuses_new_risk_and_resumes_after_calm(cfg, feed, clock):
    cfg["volguard"]["live"].update(enabled=True, calm_min=1)
    eng = build_engine(cfg, feed, clock)
    await _ticks(eng, clock, feed, 300)                                 # a calm minute at the 200 ms tick
    assert any(o.symbol == "BTC" and o.tag == "quote" for o in eng.live_orders())
    base = {"ETH": 2400.05, "SOL": 100.005}
    from conftest import set_book
    for p in (80050.0, 80200.0, 80400.0, 80600.0):                      # BTC runs 75 bps, the book follows
        set_book(feed, "BTC", [(p - 1.0, 1.0)], [(p + 1.0, 1.0)], clock.t, nonce=int(p))
        await _ticks(eng, clock, feed, 1, {"BTC": p, **base})
    assert "vol:range" in eng._guards["BTC"] or "vol:jump" in eng._guards["BTC"]
    assert not [o for o in eng.live_orders("BTC") if o.status != "cancelling" and o.tag == "quote"]
    with pytest.raises(Veto):
        eng.risk.approve(Place("BTC", False, 80000.0, 0.001, 99))
    assert not any(r.startswith("vol:") for r in eng._guards["ETH"])     # only the market that moved
    assert not [o for o in eng.live_orders() if o.tag in ("unwind", "flatten")]   # the guard closes nothing
    await _ticks(eng, clock, feed, 700, {"BTC": 80600.0, **base})       # 140 s: rest of the minute + 1 min calm + hold
    assert eng._guards["BTC"] == []
    assert any(o.symbol == "BTC" and o.tag == "quote" for o in eng.live_orders())   # quoting again


@pytest.mark.asyncio
async def test_event_blackout_keeps_only_a_reducing_post_only_order(cfg, feed, clock):
    cfg["volguard"]["events"].update(enabled=True, file=str(ROOT / "data" / "events.yaml"))
    clock.t = ts("2026-11-10T13:20")                                    # 10 min before the CPI blackout
    from conftest import make_ref, set_book
    ref = make_ref(clock, cfg, feed)
    eng = build_engine(cfg, feed, clock, ref=ref)
    await _ticks(eng, clock, feed, 50)
    eng.ex.book.get("BTC").size = 0.0015                                 # long 0.0015 BTC (about $120)
    assert eng.pos_units("BTC") == 0.0015
    clock.t = ts("2026-11-10T13:40")                                    # inside the blackout
    for sym, bk in feed.books.items():
        bk.updated = clock.t
    await _ticks(eng, clock, feed, 10)
    assert eng._guards["BTC"] == ["event:CPI"]
    btc = [o for o in eng.live_orders("BTC") if o.status != "cancelling"]
    assert len(btc) == 1 and all(o.tag == "reduce" and o.is_ask and o.reduce_only and o.tif == "post_only" for o in btc)
    assert btc[0].size <= eng.pos_units("BTC") + 1e-12 and btc[0].price >= feed.books["BTC"].best_bid
    assert not [o for o in eng.live_orders("ETH") if o.status != "cancelling"]       # flat ETH: nothing at all
    clock.t = ts("2026-11-10T14:10")                                    # blackout over
    await _ticks(eng, clock, feed, 30)
    assert not [o for o in eng.live_orders() if o.tag == "reduce" and o.status != "cancelling"]


@pytest.mark.asyncio
async def test_one_cancel_per_order_per_batch(cfg, feed, clock):
    eng = build_engine(cfg, feed, clock)
    await _ticks(eng, clock, feed, 50)
    o = next(iter(eng.live_orders()))
    sent = []
    orig = eng.ex.submit

    async def submit(ops):
        sent.extend(ops)
        return await orig(ops)
    eng.ex.submit = submit
    from lbot.orders import Cancel
    await eng.dispatch([Cancel(o.symbol, o.cid), Cancel(o.symbol, o.cid)], urgent=True, now=clock.t)
    assert len(sent) == 1


@pytest.mark.asyncio
async def test_markouts_come_due_in_time_order_not_fill_order(cfg, feed, clock):
    from lbot.orders import Fill
    eng = build_engine(cfg, feed, clock)
    eng._on_fill(Fill("BTC", False, 80000.0, 0.001, clock.t, 1))
    clock.advance(2.0)
    eng._on_fill(Fill("BTC", True, 80000.0, 0.001, clock.t, 2))
    clock.advance(4.0)                                                   # 1 s due for both, 5 s due for the first
    eng._process_markouts(clock.t)
    assert eng.mo_n.get(1) == 2 and eng.mo_n.get(5) == 1
