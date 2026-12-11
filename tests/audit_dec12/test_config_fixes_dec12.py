"""Fixes of the 12 Dec audit, area `config` (config-1, config-2, config-3): the neighbouring cases."""
from __future__ import annotations

import copy
from pathlib import Path

import pytest
import yaml

from lbot import config as core
from lbot.strategies import dn_config as dncfg

ROOT = Path(__file__).resolve().parents[2]
EXAMPLE = ROOT / "config.dn-lighter-hedge.example.yaml"


def _load(tmp_path: Path, mutate, name: str = "config.dn-fix.yaml") -> dict:
    u = copy.deepcopy(yaml.safe_load(EXAMPLE.read_text(encoding="utf-8")))
    mutate(u)
    p = tmp_path / name
    p.write_text(yaml.safe_dump(u), encoding="utf-8")
    return dncfg.load_dn_config(p, root=tmp_path)


# ---------------------------------------------------------------------------------------------- config-1
def test_the_example_still_loads_with_finite_limits(tmp_path):
    cfg = _load(tmp_path, lambda u: None)
    assert cfg["risk"]["daily_loss_usd"] > 0 and cfg["risk"]["max_order_usd"] > 0


@pytest.mark.parametrize("key,value", [("daily_loss_usd", float("-inf")), ("max_order_usd", 0),
                                       ("max_order_usd", -5.0), ("daily_loss_usd", 0)])
def test_other_bad_risk_limits_are_refused_by_name(tmp_path, key, value):
    with pytest.raises(core.ConfigError, match=key):
        _load(tmp_path, lambda u: u.setdefault("risk", {}).__setitem__(key, value))


def test_a_nan_capital_is_refused(tmp_path):
    with pytest.raises(core.ConfigError, match="capital_usd"):
        _load(tmp_path, lambda u: u.__setitem__("capital_usd", float("nan")))


@pytest.mark.parametrize("value", [float("nan"), float("inf")])
def test_a_non_finite_hedge_capital_is_refused(tmp_path, value):
    with pytest.raises(core.ConfigError, match="hedge_capital_usd"):
        _load(tmp_path, lambda u: u["dn"].__setitem__("hedge_capital_usd", value))


@pytest.mark.parametrize("key", ["max_inventory_usd", "max_gross_usd", "max_order_usd", "daily_loss_usd"])
def test_the_market_maker_refuses_nan_limits_too(tmp_path, key):
    """core.validate is shared with the market maker: the same rule applies there."""
    u = yaml.safe_load((ROOT / "config.example.yaml").read_text(encoding="utf-8")) or {}
    core.load_config(_write(tmp_path, u), root=tmp_path)            # the example itself loads
    u.setdefault("risk", {})[key] = float("nan")
    with pytest.raises(core.ConfigError, match=key):
        core.load_config(_write(tmp_path, u), root=tmp_path)


def _write(tmp_path: Path, u: dict) -> Path:
    p = tmp_path / "config.yaml"
    p.write_text(yaml.safe_dump(u), encoding="utf-8")
    return p


# ---------------------------------------------------------------------------------------------- config-2
@pytest.mark.parametrize("key,value", [("horizon_h", -24), ("exit_horizon_h", -1.0), ("horizon_h", float("nan")),
                                       ("exit_horizon_h", float("inf")), ("horizon_h", None)])
def test_bad_carry_horizons_are_refused_by_name(tmp_path, key, value):
    with pytest.raises(core.ConfigError, match=key):
        _load(tmp_path, lambda u: u["dn"].setdefault("carry", {}).__setitem__(key, value))


def test_positive_carry_horizons_still_load(tmp_path):
    def m(u):
        u["dn"].setdefault("carry", {}).update({"horizon_h": 168, "exit_horizon_h": 0.5})
    cfg = _load(tmp_path, m)
    assert cfg["dn"]["carry"]["horizon_h"] == 168 and cfg["dn"]["carry"]["exit_horizon_h"] == 0.5


# ---------------------------------------------------------------------------------------------- config-3
@pytest.mark.parametrize("name,chan", [
    ("config.dn-lighter-hedge.yaml", "dn-paper-lighter-hedge"),               # the three running paper bots
    ("config.dn-lighter-hedge-sx.yaml", "dn-paper-lighter-hedge-sx"),
    ("config.dn-lighter-hedge-stocks.yaml", "dn-paper-lighter-hedge-stocks"),
    ("D:/lighter-bot/config.dn-lighter-hedge.yaml", "dn-paper-lighter-hedge"),  # the folder plays no part
    ("paper-runs/configs/config.dn-rh-10x-floor.yaml", "dn-paper-rh-10x-floor"),
    ("config.dn-xmr.yaml", "dn-paper-xmr"), ("config.dn-lighter2.yaml", "dn-paper-lighter2"),
    ("config.dn-smoke.yaml", "dn-paper-smoke"), ("config.dn-lit-2x-vgoff.yaml", "dn-paper-lit-2x-vgoff"),
    ("config.dn.yaml", "dn-paper"), ("config.yaml", "dn-paper"),
])
def test_usual_config_names_keep_their_channel(name, chan):
    """A changed channel would make a restarted bot lose its saved state, journal folder and lock."""
    assert dncfg.channel("paper", {"_path": name}) == chan


def test_the_default_config_and_other_modes_keep_their_channel():
    assert dncfg.channel("paper") == "dn-paper"
    assert dncfg.channel("paper", {}) == "dn-paper"
    for mode in ("testnet", "live"):
        assert dncfg.channel(mode, {"_path": "config.dn-lighter-hedge-sx.yaml"}) == f"dn-{mode}"


def test_unusual_names_get_channels_of_their_own():
    names = ["config.dn-a-b.yaml", "config.dn-a.b.yaml", "a-b.yaml", "a.b.yaml", "config.dn-config.dn-a-b.yaml",
             "config.dn-lighter-hedge.example.yaml", "config.dn-lighter-hedge-example.yaml", "config.dn.example.yaml",
             "config-dn-example.yaml", "config.dn-x.yaml", "x.yaml", "dn-x.yaml"]
    chans = [dncfg.channel("paper", {"_path": n}) for n in names]
    assert len(set(chans)) == len(names), chans
    assert chans[0] == "dn-paper-a-b"                       # the usual form is unchanged
    assert all(c.startswith("dn-paper") for c in chans)
