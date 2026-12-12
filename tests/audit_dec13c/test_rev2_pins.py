"""rev2 (13 Dec, review of 4ac595b): pins for two of its fixes that no test in the default suite would miss. Both pass
on 4ac595b; each fails when its fix is taken out (checked by mutation in the review).

- sim-1, the collateral alert waits while the legs' sizes differ for a moment: its only test is in
  tests/audit_dec13b/test_sim_replay.py, which is skipped unless LBOT_REC_DIR points at the recording.
- end-2, the final ledger record at shutdown refreshes pnl_usd as the tick does: test_end_final_ledger checks the
  counters, not the P&L (it passes with the refresh taken out).

Paper exchanges and a fake clock only."""
import json
import sys
import types
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from dn_fixtures import Clock, build_pair, make_cfg                        # noqa: E402
from lbot.dn_app import DnApp                                               # noqa: E402


def _hold(ex, units):
    ex.restore({"capital": ex.capital, "pos": {"BTC": {"size": units, "avg_px": 80000.0, "n_fills": 1}} if units else {}})


def test_rev2_pin_the_collateral_alert_waits_while_a_fill_is_unhedged(tmp_path):
    clock = Clock()
    cfg = make_cfg(tmp_path)
    # contrast: the legs matched, the hedge account three times the primary's: the alert is raised
    ctl, txf, hlf, tx, hl = build_pair(tmp_path / "a", clock, make_cfg(tmp_path / "a"))
    hl.capital = 3000.0
    _hold(tx, 0.035)
    _hold(hl, -0.035)
    ctl._collateral_guard(clock())
    assert ctl.collateral is not None, "the harness must raise the alert on matched legs with unequal collateral"
    # the pin: equal collateral, a fill of $2,800 on the primary whose hedge has not landed yet
    ctl, txf, hlf, tx, hl = build_pair(tmp_path / "b", clock, cfg)
    _hold(tx, 0.035)
    _hold(hl, 0.0)
    assert ctl.naked_usd("BTC") > ctl.tol("BTC")
    ctl._collateral_guard(clock())
    assert ctl.collateral is None, f"a legging moment raised the collateral alert: {ctl.collateral}"


async def test_rev2_pin_the_final_ledger_record_carries_the_pnl_of_the_shutdown(tmp_path, monkeypatch):
    clock = Clock()
    cfg = make_cfg(tmp_path)
    ctl, txf, hlf, tx, hl = build_pair(tmp_path, clock, cfg)
    ctl.ledger.start_equity = 2000.0
    ctl.ledger.pnl_usd = 0.0                              # what the last 300 s ledger said
    tx.capital += 7.5                                     # since then: $7.50 earned
    app = types.SimpleNamespace(ctl=ctl, cfg=cfg, tx_feed=None, hl_feed=None, tasks=[], mode="paper")

    async def nothing(*a, **k):
        return None

    ctl.cancel_all = nothing
    ctl.drain = nothing
    import lbot.dn_app as dn_app
    import lbot.strategies.dn_report as rep
    monkeypatch.setattr(rep, "write_summary", lambda app: None)
    monkeypatch.setattr(dn_app.awake, "release", lambda: None)
    try:
        await DnApp.shutdown(app)
    except Exception:  # noqa: BLE001 - only the journal matters here
        pass
    recs = []
    for f in sorted(ctl.journal.folder.glob("dn-*.jsonl")):
        recs += [json.loads(x) for x in f.read_text(encoding="utf-8").splitlines()]
    led = [r for r in recs if r.get("kind") == "ledger"]
    assert led, "no ledger record at shutdown"
    assert abs(led[-1]["pnl_usd"] - 7.5) < 0.01, led[-1]["pnl_usd"]
