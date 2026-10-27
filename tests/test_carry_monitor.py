"""tools/carry_monitor.py against fake Lighter / Extended public endpoints (offline)."""
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))
import carry_monitor as CM  # noqa: E402

NOW = 1_800_000_000 - (1_800_000_000 % 3600) + 600   # 10 min past an hour


class FakeLighter:
    def __init__(self, rate_pct=0.0012, direction="long", eth_ltv="0.8000"):
        self.rate_pct, self.direction, self.eth_ltv = rate_pct, direction, eth_ltv

    def get(self, path, params=None):
        if path == "/api/v1/fundings":
            s, e = params["start_timestamp"], params["end_timestamp"]
            hs = [h for h in range((s // 3600 + 1) * 3600, e + 1, 3600)][-params["count_back"]:]
            return {"fundings": [{"timestamp": h, "rate": str(self.rate_pct), "direction": self.direction, "value": "1"} for h in hs]}
        if path == "/api/v1/assetDetails":
            return {"asset_details": [
                {"symbol": "ETH", "margin_mode": "enabled", "loan_to_value": self.eth_ltv, "liquidation_threshold": "0.9000",
                 "liquidation_factor": "0.9500", "liquidation_fee": "0.020000", "user_supply_cap": "2000", "global_supply_cap": "10000"},
                {"symbol": "USDC", "margin_mode": "enabled", "loan_to_value": "1.0000", "liquidation_threshold": "1.0000",
                 "liquidation_factor": "1.0000", "liquidation_fee": "0", "user_supply_cap": "0", "global_supply_cap": "0"}]}
        raise AssertionError(path)


class FakeExtended:
    def __init__(self, f=0.000013, haircut="0.1"):
        self.f, self.haircut = f, haircut
        self.fail = False

    def get(self, path, params=None):
        if self.fail:
            raise RuntimeError("down")
        if path.endswith("/funding"):
            s, e = params["startTime"] // 1000, params["endTime"] // 1000
            hs = [h for h in range((s // 3600 + 1) * 3600, e + 1, 3600)]
            return {"data": [{"m": "X", "f": str(self.f), "T": h * 1000 + 937} for h in reversed(hs)][:params["limit"]]}
        if path == "/api/v1/info/assets":
            def spot(n, ui):
                return {"name": n, "uiName": ui, "canBeUsedAsCollateral": True, "isActive": True,
                        "riskFactors": [{"upperBound": "1000000000", "riskFactor": self.haircut}],
                        "availableForTradeFactors": [{"upperBound": "1000000000", "riskFactor": "0.9"}]}
            return {"data": [spot("BTCSPOT", "cirBTC"), spot("ETHSPOT", "wETH"),
                             {"name": "USD", "uiName": "USD", "canBeUsedAsCollateral": True, "isActive": True,
                              "riskFactors": [], "availableForTradeFactors": []}]}
        raise AssertionError(path)


def test_carry_is_mean_hourly_rate_annualised():
    rows = [(NOW - 3600 * k, 0.00001) for k in range(200)]
    c = CM.carry(rows, NOW, 7)
    assert c["apr_pct"] == pytest.approx(8.76) and c["hours"] == 168 and c["coverage"] == 1.0 and c["neg_hours_pct"] == 0.0
    assert CM.carry([], NOW, 7)["apr_pct"] is None


def test_lighter_rate_is_percent_and_direction_short_is_negative():
    rows = CM.lighter_funding(FakeLighter(rate_pct=0.0012, direction="short"), 1, NOW, days=2)
    assert len(rows) == 48 and all(r == pytest.approx(-0.000012) for _, r in rows)


def test_ok_pass_writes_status_and_baseline(tmp_path):
    st = CM.run_pass(FakeLighter(), FakeExtended(), tmp_path, now=NOW)
    assert st["line"].startswith("OK") and not st["alerts"]
    assert st["legs"]["lighter ETH"]["carry_7d"]["apr_pct"] == pytest.approx(0.000012 * 8760 * 100)
    assert st["legs"]["extended BTC"]["carry_30d"]["apr_pct"] == pytest.approx(0.000013 * 8760 * 100)
    assert (tmp_path / "status.txt").read_text().splitlines()[0] == st["line"]
    assert json.loads((tmp_path / "baseline.json").read_text())["lighter"]["params"]["ETH"]["loan_to_value"] == "0.8000"


def test_negative_7d_carry_alerts_only_where_a_spot_leg_exists(tmp_path):
    st = CM.run_pass(FakeLighter(direction="short"), FakeExtended(), tmp_path, now=NOW)
    assert st["line"].startswith("ALERT")
    assert any("lighter ETH 7-day carry" in a for a in st["alerts"])
    assert not any("lighter BTC" in a for a in st["alerts"])           # no BTC spot on Lighter: a warning only
    assert any("lighter BTC" in w for w in st["warnings"])


def test_collateral_change_alerts_until_accepted(tmp_path):
    CM.run_pass(FakeLighter(), FakeExtended(), tmp_path, now=NOW)
    st = CM.run_pass(FakeLighter(eth_ltv="0.7000"), FakeExtended(haircut="0.2"), tmp_path, now=NOW + 3600)
    assert st["line"].startswith("ALERT")
    assert any("lighter collateral changed: ETH loan_to_value: 0.8000 -> 0.7000" in a for a in st["alerts"])
    assert any("extended collateral changed: BTCSPOT riskFactors" in a for a in st["alerts"])
    st = CM.run_pass(FakeLighter(eth_ltv="0.7000"), FakeExtended(haircut="0.2"), tmp_path, now=NOW + 7200)
    assert st["alerts"]                                                  # sticky until --accept
    st = CM.run_pass(FakeLighter(eth_ltv="0.7000"), FakeExtended(haircut="0.2"), tmp_path, now=NOW + 7200, accept="all")
    assert not st["alerts"] and st["line"].startswith("OK")


def test_a_venue_down_is_a_warning_and_keeps_the_baseline(tmp_path):
    CM.run_pass(FakeLighter(), FakeExtended(), tmp_path, now=NOW)
    ext = FakeExtended()
    ext.fail = True
    st = CM.run_pass(FakeLighter(), ext, tmp_path, now=NOW + 3600)
    assert st["line"].startswith("WARN") and "extended" in st["line"]
    assert "extended" in json.loads((tmp_path / "baseline.json").read_text())
    assert len((tmp_path / "history.jsonl").read_text().splitlines()) == 2


def test_first_answer_after_an_outage_sets_the_baseline_visibly(tmp_path):
    ext = FakeExtended()
    ext.fail = True
    CM.run_pass(FakeLighter(), ext, tmp_path, now=NOW)
    assert "extended" not in json.loads((tmp_path / "baseline.json").read_text())
    st = CM.run_pass(FakeLighter(), FakeExtended(), tmp_path, now=NOW + 3600)
    assert st["line"].startswith("OK") and "extended baseline set (first answer)" in st["line"]


def test_accept_one_venue_and_say_so_when_it_is_down(tmp_path):
    CM.run_pass(FakeLighter(), FakeExtended(), tmp_path, now=NOW)
    ext = FakeExtended(haircut="0.2")
    st = CM.run_pass(FakeLighter(eth_ltv="0.7000"), ext, tmp_path, now=NOW + 3600, accept="lighter")
    assert not any(a.startswith("lighter") for a in st["alerts"]) and any(a.startswith("extended") for a in st["alerts"])
    ext.fail = True
    st = CM.run_pass(FakeLighter(eth_ltv="0.7000"), ext, tmp_path, now=NOW + 7200, accept="extended")
    assert any("extended: NOT accepted" in w for w in st["warnings"])


def test_a_skipped_pass_keeps_the_last_table(tmp_path):
    st = CM.run_pass(FakeLighter(), FakeExtended(), tmp_path, now=NOW)
    CM.mark_stale(tmp_path, "pass skipped: free memory 600 MB < 700 MB", now=NOW + 3600)
    CM.mark_stale(tmp_path, "pass failed: boom", now=NOW + 3900)
    lines = (tmp_path / "status.txt").read_text().splitlines()
    assert lines[0].startswith("WARN") and "pass failed: boom" in lines[0] and lines[0].endswith("last good: " + st["line"])
    assert any("lighter ETH" in x for x in lines[1:])                      # the table is still there
    assert json.loads((tmp_path / "status.json").read_text())["stale_since"] == NOW + 3600
