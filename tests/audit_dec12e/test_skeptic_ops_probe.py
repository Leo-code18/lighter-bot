"""Skeptic probe (ops-3, ops-1): how many trim IOCs reach the paper exchange, does a limiter exist, and is the
underhedged case with the hedge venue down helped by the trim (so a blanket venue_up skip would be wrong)."""
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "audit_dec12d"))

from dn_fixtures import step                                       # noqa: E402
from lbot.dn_app import handle                                    # noqa: E402


async def test_skeptic_ops_probe_wide_book(tmp_path):
    from test_super_console_fixes import _partly_filled
    clock, cfg, ctl, txf, hlf, tx, hl = await _partly_filled(tmp_path)
    n0 = len(tx.orders)
    txf.set("BTC", 79000.0, 81000.0)
    await handle(SimpleNamespace(ctl=ctl), "kill")
    await step(ctl, clock, txf, hlf, n=120)
    placed = [o for o in list(tx.orders.values())[n0:] if getattr(o, "tag", "") == "unwind" or True]
    print("limiter", ctl.tx.limiter, "orders reaching paper", len(tx.orders) - n0,
          "slip cap", cfg["risk"]["unwind"]["max_slippage_bps"], "budget", getattr(ctl.tx.limiter, "available", None) and ctl.tx.limiter.available(0))


async def test_skeptic_ops_probe_underhedged_hedge_down(tmp_path):
    """Console-4 case (primary 0.0013, hedge -0.001), hedge venue down, kill: the trim REDUCES the naked leg."""
    from test_super_console_fixes import _partly_filled
    clock, cfg, ctl, txf, hlf, tx, hl = await _partly_filled(tmp_path)
    hlf.connected = False
    await step(ctl, clock, txf, hlf, n=2)
    assert not ctl.venue_up(ctl.hl)
    n0 = abs(tx.pos_units("BTC") + hl.pos_units("BTC"))
    await handle(SimpleNamespace(ctl=ctl), "kill")
    await step(ctl, clock, txf, hlf, n=10)
    n1 = abs(tx.pos_units("BTC") + hl.pos_units("BTC"))
    print("underhedged, hedge down: naked", n0, "->", n1, "primary", tx.pos_units("BTC"))
    assert n1 <= n0 + 1e-12
