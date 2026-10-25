import json

from lbot import awake
from lbot.report import summarize


def ev(t, kind, **kw):
    return {"t": t, "kind": kind, **kw}


def test_sleep_gaps_are_excluded_from_active_time():
    e = [ev(0, "start")]
    e += [ev(30 * i, "status", pnl_net=0.0, inv_usd={}) for i in range(1, 11)]          # 5 minutes
    e += [ev(300 + 4 * 3600 + 30 * i, "status", pnl_net=0.0, inv_usd={}) for i in range(1, 11)]   # 4 h asleep
    s = summarize(e)
    assert abs(s["hours"] - (300 + 270) / 3600) < 1e-6
    assert s["gaps_min"] and s["gaps_min"][0] > 200


def test_fills_per_hour_uses_active_time():
    e = [ev(0, "start")] + [ev(30 * i, "status", pnl_net=0.0, inv_usd={}) for i in range(1, 121)]   # 1 h
    e += [ev(10 * i, "fill", sym="BTC", side="buy", usd=10.0, maker=True) for i in range(60)]
    s = summarize(e)
    assert abs(s["fills_per_hour"] - 60) < 1


def test_awake_hold_is_harmless():
    awake.hold()
    awake.release()
