"""13 Dec audit, angle "risk": validate_dn still accepts `.inf` for knobs that bound the pair's risk. The 12 Dec audit
(config-1) fixed this pattern for risk.daily_loss_usd and risk.max_order_usd ("accept .inf and .nan, which switch the
limits off"); the same `>= x` comparisons remain elsewhere:

  dn.legging.tolerance_usd: .inf   tol() = inf: no position is ever "naked", so the legging guard (forced flatten of
                                   an unhedged leg after legging.max_s) and the "naked-leg" entry/exit blockers are off
  dn.deleverage.maker_wait_s: .inf a maker deleverage never escalates to taker on time and a stalled one is never
                                   cleared (4 x maker_wait_s), so "delever" blocks every entry for good
  dn.deleverage.recheck_s: .inf    after the first trim no second one is started unless the distance falls further

Each is a deliberate YAML value (`.inf`), not a typo, hence LOW. Config only: nothing is started."""
import math

import pytest

from lbot.config import ConfigError
from lbot.strategies import dn_config as dncfg


@pytest.mark.parametrize("section,key", [("legging", "tolerance_usd"), ("deleverage", "maker_wait_s"),
                                         ("deleverage", "recheck_s")])
def test_risk_validate_dn_refuses_an_infinite_risk_knob(section, key):
    cfg = dncfg.default_config()
    dncfg.validate_dn(cfg)                                          # the defaults pass
    cfg["dn"][section][key] = math.inf
    with pytest.raises(ConfigError):
        dncfg.validate_dn(cfg)
