"""LIT backtest support: spot specs, tagged paper runs, Premium tier budget, LIT guard thresholds, LPP snapshots."""
import asyncio
import copy
import json
from pathlib import Path

import pytest

from lbot import config as cfgmod
from lbot.app import App
from lbot.envs import ENVS
from lbot.marketdata import load_specs
from lbot.volguard import VolGuard
from conftest import BTC, set_book


class FakeRest:
    def __init__(self, data):
        self.data = data

    async def get(self, path, params=None, headers=None, max_wait=30.0):
        assert path == "/api/v1/orderBookDetails"
        return self.data


def detail(sym, mid, mtype="perp"):
    return {"symbol": sym, "market_id": mid, "market_type": mtype, "status": "active", "price_decimals": 4,
            "size_decimals": 2, "min_base_amount": "1.00", "min_quote_amount": "10.0"}


@pytest.mark.asyncio
async def test_load_specs_reads_spot_markets_too():
    data = {"order_book_details": [detail("ETH", 0), detail("BTC", 1), detail("SOL", 2), detail("LIT", 120)],
            "spot_order_book_details": [detail("LIT/USDC", 2049, "spot"), detail("LIT", 9999, "spot")]}
    specs = await load_specs(FakeRest(data), ENVS["mainnet"], ["LIT", "LIT/USDC"], allow_spot=True)
    assert specs["LIT"].market_id == 120                     # the perp wins a name clash
    assert specs["LIT/USDC"].market_id == 2049
    from lbot.envs import EnvError
    with pytest.raises(EnvError, match="paper mode only"):    # testnet/live: a spot balance would be invisible
        await load_specs(FakeRest(data), ENVS["mainnet"], ["LIT/USDC"])
    assert (await load_specs(FakeRest(data), ENVS["mainnet"], ["LIT"]))["LIT"].market_id == 120


@pytest.mark.parametrize("tag", ["a b", "x" + chr(92) + "y", "../up", "z" * 40])
def test_paper_tag_must_be_a_safe_name(cfg, tag):
    cfg["paper"]["tag"] = tag
    with pytest.raises(cfgmod.ConfigError):
        cfgmod.validate(cfg)


@pytest.mark.asyncio
async def test_premium_tier_outside_paper_needs_confirmation(cfg, monkeypatch):
    from lbot.envs import EnvError
    cfg.update(env="testnet")
    cfg["limits"].update(tier="premium", requests_per_min=600)
    app = App(cfg, "testnet", False)
    with pytest.raises(EnvError, match="premium_confirmed"):
        await app.build()


def test_tagged_paper_runs_get_their_own_channel_folder_and_lock(cfg):
    cfg.update(env="mainnet")
    assert cfgmod.channel_name(cfg, "paper") == "paper-mainnet"
    cfg["paper"]["tag"] = "litspot"
    assert cfgmod.channel_name(cfg, "paper") == "paper-mainnet-litspot"
    app = App(cfg, "paper", False)
    assert app.paper_dir.name == "paper-mainnet-litspot"


def test_premium_tier_unlocks_a_larger_request_budget(cfg):
    cfg["limits"]["requests_per_min"] = 600
    with pytest.raises(cfgmod.ConfigError):
        cfgmod.validate(cfg)                                  # Standard: 60/min
    cfg["limits"]["tier"] = "premium"
    cfgmod.validate(cfg)
    cfg["limits"]["tier"] = "vip"
    with pytest.raises(cfgmod.ConfigError):
        cfgmod.validate(cfg)


def test_lit_has_reference_symbols_and_guard_thresholds():
    d = cfgmod.DEFAULTS["ref"]["symbols"]
    assert d["LIT"]["binance"] == "LITUSDT" and d["LIT/USDC"]["hyperliquid"] == "LIT"
    g = VolGuard({})
    assert g.thresholds("LIT") == (207.0, 143.0) == g.thresholds("LIT/USDC")


def test_lpp_snapshot_journals_book_and_each_variants_resting_orders(cfg, feed, clock, tmp_path):
    cfg["paper"]["lpp_markets"] = ["BTC"]
    app = App(cfg, "paper", False)
    app.feed = feed

    class E:
        name = "v1"
        written = []

        class journal:                                        # noqa: N801 - minimal stub
            @staticmethod
            def write(kind, **kw):
                E.written.append((kind, kw))

        @staticmethod
        def live_orders(sym):
            from lbot.orders import LiveOrder
            return [LiveOrder(1, "BTC", False, 79990.0, 0.001, 0.001, 0, 0, "open"),
                    LiveOrder(2, "BTC", True, 80020.0, 0.001, 0.001, 0, 0, "pending")]
    app.engines = {"v1": E}
    assert app.lpp_snapshot() == 1
    kind, kw = E.written[0]
    assert kind == "lpp_snap" and kw["sym"] == "BTC"
    assert kw["bids"][0][0] == 80000.0 and kw["asks"][0][0] == 80001.0
    assert kw["ours"] == [[False, 79990.0, 0.001]]            # only resting (open) orders count
