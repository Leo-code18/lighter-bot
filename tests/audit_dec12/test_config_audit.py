"""Audit 12 Dec, area `config`: lbot/strategies/dn_config.py, lbot/dn_app.py, run_dn.py and friends.

Each test asserts the CORRECT behaviour and fails on the code as audited.
"""
from __future__ import annotations

import copy
from pathlib import Path

import pytest
import yaml

from lbot import config as core
from lbot.strategies import dn_config as dncfg

ROOT = Path(__file__).resolve().parents[2]
EXAMPLE = ROOT / "config.dn-lighter-hedge.example.yaml"


def _load(tmp_path: Path, name: str, mutate) -> dict:
    u = yaml.safe_load(EXAMPLE.read_text(encoding="utf-8"))
    u = copy.deepcopy(u)
    mutate(u)
    p = tmp_path / name
    p.write_text(yaml.safe_dump(u), encoding="utf-8")
    return dncfg.load_dn_config(p, root=tmp_path)


@pytest.mark.parametrize("key,value", [
    ("daily_loss_usd", float("inf")),
    ("daily_loss_usd", float("nan")),
    ("max_order_usd", float("inf")),
    ("max_order_usd", float("nan")),
])
def test_config_risk_limits_refuse_inf_and_nan(tmp_path, key, value):
    """MED. risk.daily_loss_usd: .inf (or .nan) and risk.max_order_usd: .inf / .nan pass validation, and each
    silently switches its limit OFF.

    What is wrong: core.validate (lbot/config.py:168) refuses `daily_loss_usd <= 0` with the message "the loss limit
    cannot be disabled", but `.inf` is positive and `.nan` compares False, so both pass load_dn_config. At run time
    the halt test in lbot/risk.py:194 is `pnl <= -daily_loss_usd`: against -inf or NaN it is never true, so the
    pair's daily-loss halt (and its flatten) can never fire. The same holds for max_order_usd: validate_dn
    (dn_config.py:463, `slice_usd > max_order_usd`) lets NaN/inf through and the per-order cap of the gate never
    binds.

    Why it matters: `.inf` is the natural YAML spelling for "no limit", i.e. exactly the bypass the validator says
    it forbids. On a real account that removes the last automatic stop on a losing day.

    Fix: in core.validate and validate_dn require math.isfinite(...) and > 0 for every risk limit (daily_loss_usd,
    max_order_usd, and the other numeric limits read with float()).
    """
    with pytest.raises((core.ConfigError, ValueError)):
        _load(tmp_path, "config.dn-audit.yaml", lambda u: u.setdefault("risk", {}).__setitem__(key, value))


@pytest.mark.parametrize("key", ["exit_horizon_h", "horizon_h"])
def test_config_zero_carry_horizon_is_refused_or_harmless(tmp_path, key):
    """LOW. dn.carry.exit_horizon_h: 0 (or horizon_h: 0) passes validation, then every plan raises ZeroDivisionError.

    What is wrong: validate_dn (dn_config.py:445-452) checks exit_tau_h, exit_shortfall_pct and seed_h of dn.carry
    but never horizon_h or exit_horizon_h. Planner.exit_threshold (delta_neutral.py:358) divides by exit_horizon_h
    and Planner.net_rate (delta_neutral.py:355) by horizon_h. Under the fixed-direction / hourly rule the plan calls
    planner.boost_exit_level() on EVERY plan (delta_neutral.py:2279), so with exit_horizon_h 0 each plan raises:
    _loop counts an error and the plan never completes, i.e. nothing is entered, and a held market is never turned
    or left when the hourly rule says so, while the bot looks alive.

    Why it matters: elsewhere in this config 0 means "off" (window_h, seed_h, weekly_usd, flatten_after_min), so
    0 is a natural value to try; the bot accepts it at `check` and then stops trading the rule without a refusal.

    Fix: validate_dn: require horizon_h > 0 and exit_horizon_h > 0 (finite).
    """
    from lbot.strategies.delta_neutral import Planner
    try:
        cfg = _load(tmp_path, "config.dn-audit.yaml",
                    lambda u: u["dn"].setdefault("carry", {}).__setitem__(key, 0))
    except core.ConfigError:
        return                                            # refused at load: correct
    pl = Planner(cfg)
    pl.boost_exit_level()                                 # called by every plan under dn.boost (delta_neutral:2279)
    pl.net_rate(0.01)


def test_config_two_config_files_never_share_a_channel():
    """LOW. dn_config.channel (dn_config.py:612-618) maps different config files to ONE channel.

    What is wrong: the channel is the file stem with "config.dn-" removed and dots turned into dashes, so
    config.dn-lighter-hedge-sx.yaml, config.dn-lighter-hedge.sx.yaml and lighter-hedge-sx.yaml all become
    dn-paper-lighter-hedge-sx. The channel names the bot's named mutex (dn_app.py:224), its log, its journal folder
    and its state files (dn_app.py:307-309).

    Why it matters: the docstring promises that paper runs from another config file "get their own" channel so
    variants can run side by side. With a collision the second variant refuses to start (same mutex), writes into
    the first one's journal and log, and with paper.resume and the same markets/balances (paper_run_key) it silently
    CONTINUES the other config's simulated accounts, so the two variants' results are mixed.

    Fix: derive the channel injectively from the stem (e.g. keep dots, or refuse at load a config whose channel
    is already the channel of a different file), or include a short hash of the config path.
    """
    names = ["config.dn-lighter-hedge-sx.yaml", "config.dn-lighter-hedge.sx.yaml", "lighter-hedge-sx.yaml"]
    chans = {dncfg.channel("paper", {"_path": n}) for n in names}
    assert len(chans) == len(names), f"three config files share the channel(s) {chans}"
