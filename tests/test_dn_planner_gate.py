"""Planner (direction by carry, flips only when they pay, weights, min hold), the live gate for the pair, and
secret scrubbing for both venues' keys."""
import logging

import pytest

from lbot import config as core
from lbot.envs import EnvError
from lbot.journal import Journal
from lbot.strategies import dn_config as dncfg
from lbot.strategies.delta_neutral import HEDGE, TX, FundingBook, MarketPlan, Planner, clamp_weights
from dn_fixtures import Clock, make_cfg

H = 3600.0


def fb_with(clock, carries: dict[str, float]):
    fb = FundingBook(2.0, clock)
    for s, c in carries.items():
        fb.update(TX, s, -c / 2)
        fb.update(HEDGE, s, c / 2)
    return fb


def test_direction_follows_carry_so_net_funding_is_not_negative(tmp_path):
    clock = Clock()
    cfg = make_cfg(tmp_path)
    pl = Planner(cfg)
    fb = fb_with(clock, {"BTC": 0.002, "ETH": -0.003, "SOL": 0.0})
    plans = {s: MarketPlan() for s in cfg["markets"]}
    new, reasons, _ = pl.plan(plans, fb, 3000.0, clock(), None, {"BTC": 80000.0, "ETH": 2400.0, "SOL": 100.0})
    assert new["BTC"].dir == 1 and new["ETH"].dir == -1           # long TxFlow where hedge funding is higher
    assert new["SOL"].dir == 1                                     # zero carry: either side, picks long
    assert sum(p.usd for p in new.values()) == pytest.approx(3000.0)
    assert new["ETH"].units < 0 and new["BTC"].units > 0


def test_flip_needs_confirmation_min_hold_and_payback(tmp_path):
    clock = Clock()
    cfg = make_cfg(tmp_path)                    # daily: min hold 4 h; flip confirm 2 h; horizon 24 h; cost 7.5 bps
    pl = Planner(cfg)
    cur = MarketPlan(1, 1000.0, 0.0125, clock())
    fb = fb_with(clock, {"BTC": -0.01})         # carry now strongly against a long-TxFlow position
    assert pl.direction("BTC", cur, fb, clock())[1] == "flip-unconfirmed"
    clock.advance(2.5 * H)
    fb.update(TX, "BTC", 0.005)
    assert pl.direction("BTC", cur, fb, clock())[1] == "flip-min-hold"
    clock.advance(2 * H)
    fb.update(TX, "BTC", 0.005)
    assert pl.direction("BTC", cur, fb, clock()) == (-1, "flip")
    small = fb_with(clock, {"ETH": -0.002})     # 0.002 %/h x 24 h = 0.048% < 0.075% one-way cost
    cur_eth = MarketPlan(1, 1000.0, 0.4, clock() - 10 * H)
    clock.advance(3 * H)
    small.update(TX, "ETH", 0.001)
    assert pl.direction("ETH", cur_eth, small, clock())[1] == "flip-does-not-pay"


def test_resize_waits_for_the_schedule_and_the_min_hold(tmp_path):
    clock = Clock()
    cfg = make_cfg(tmp_path)
    pl = Planner(cfg)
    fb = fb_with(clock, {"BTC": 0.003, "ETH": 0.001, "SOL": 0.001})
    mids = {"BTC": 80000.0, "ETH": 2400.0, "SOL": 100.0}
    plans, _, reb = pl.plan({s: MarketPlan() for s in cfg["markets"]}, fb, 3000.0, clock(), None, mids)
    assert reb
    t0 = clock()
    fb2 = fb_with(clock, {"BTC": 0.0005, "ETH": 0.003, "SOL": 0.001})
    clock.advance(2 * H)
    same, _, _ = pl.plan(plans, fb2, 3000.0, clock(), t0, mids)
    assert {s: p.usd for s, p in same.items()} == {s: p.usd for s, p in plans.items()}   # not due yet
    clock.advance(23 * H)
    for s in cfg["markets"]:
        fb2.update(TX, s, fb2.get(TX, s))
    moved, reasons, reb = pl.plan(plans, fb2, 3000.0, clock(), t0, mids)
    assert reb and moved["ETH"].usd > plans["ETH"].usd and any("resize" in r for r in reasons)


def test_weights_are_clamped_and_sum_to_one():
    w = clamp_weights({"BTC": 0.0, "ETH": 1.0, "SOL": 10.0}, 0.15, 0.6)
    assert sum(w.values()) == pytest.approx(1.0)
    assert w["BTC"] == pytest.approx(0.15) and w["SOL"] == pytest.approx(0.6)
    assert w["ETH"] == pytest.approx(0.25)
    assert clamp_weights({"A": 0.0, "B": 0.0}, 0.1, 0.9) == {"A": 0.5, "B": 0.5}


def test_min_hold_below_one_hour_is_refused(tmp_path):
    cfg = make_cfg(tmp_path)
    cfg["dn"]["turnover_override"] = {"min_hold_h": 0.05}
    with pytest.raises(core.ConfigError, match="hours, never seconds"):
        dncfg.validate_dn(cfg)


def test_config_refuses_leverage_above_three_and_mixed_networks(tmp_path):
    cfg = make_cfg(tmp_path)
    cfg["risk"]["leverage_cap"] = 4.0
    with pytest.raises(core.ConfigError):
        dncfg.validate_dn(cfg)
    cfg = make_cfg(tmp_path)
    cfg["dn"]["hedge_env"] = "hl_testnet"                  # real TxFlow + test Hyperliquid
    with pytest.raises(core.ConfigError, match="both be real or both be test"):
        dncfg.validate_dn(cfg)


def test_live_needs_every_key(tmp_path):
    cfg = make_cfg(tmp_path)
    dncfg.check_pair_gate(cfg, "paper", False)
    with pytest.raises(EnvError):
        dncfg.check_pair_gate(cfg, "live", True)                 # live: false
    cfg["live"] = True
    with pytest.raises(EnvError):
        dncfg.check_pair_gate(cfg, "live", False)                # no --live flag
    with pytest.raises(EnvError, match="WRITTEN bot permission"):
        dncfg.check_pair_gate(cfg, "live", True)                 # no TxFlow permission
    cfg["txflow"]["bot_permission_confirmed"] = True
    with pytest.raises(EnvError, match="WRITTEN bot permission"):
        dncfg.check_pair_gate(cfg, "live", True)                 # flag without a reference
    cfg["txflow"]["permission_reference"] = "email from TxFlow support, 2026-11-01"
    dncfg.check_pair_gate(cfg, "live", True)                     # every key present
    with pytest.raises(EnvError):
        dncfg.check_pair_gate(cfg, "testnet", False)             # a real env is never a testnet run


def test_testnet_pairs_test_with_test(tmp_path):
    cfg = make_cfg(tmp_path)
    cfg["env"] = "txflow_testnet"
    cfg["dn"]["hedge_env"] = "hl_testnet"
    dncfg.validate_dn(cfg)
    dncfg.check_pair_gate(cfg, "testnet", False)
    with pytest.raises(EnvError):
        dncfg.check_pair_gate(cfg, "testnet", True)              # --live on a testnet run
    with pytest.raises(EnvError):
        dncfg.check_pair_gate(cfg, "live", True)


def test_both_keys_are_scrubbed_from_logs_and_journal(tmp_path, caplog):
    from lbot.hyperliquid_exchange import HlCreds
    tx_key = "0x" + "ab" * 32
    hl_key = "0x" + "cd" * 32
    class TxCreds:                                    # TxFlowCreds' shape: the core filter registers it
        def private_key(self):
            return tx_key
    core.install_secret_filter(TxCreds())
    HlCreds("hl_testnet", "0x" + "11" * 20, hl_key).register_secret()
    lg = logging.getLogger("lbot.test")
    with caplog.at_level(logging.INFO):
        lg.info("keys %s %s", tx_key, hl_key[2:])
    assert tx_key not in caplog.text and hl_key[2:] not in caplog.text
    j = Journal(tmp_path, prefix="dn")
    j.write("x", a=tx_key, b=hl_key)
    j.close()
    text = "".join(p.read_text() for p in tmp_path.glob("dn-*.jsonl"))
    assert tx_key not in text and hl_key not in text and "<redacted>" in text
    c = HlCreds("hl_testnet", "0x" + "11" * 20, hl_key)
    assert hl_key not in repr(c) and hl_key not in str(c)
