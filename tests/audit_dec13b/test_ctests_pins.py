"""13 Dec audit b, angle "ctests": a mutation check of tonight's fixes (a18f9e0..c9979b1). Each test here PASSES on
the current code and pins one fix that no existing test noticed when it was undone (the mutation is named in each
docstring). Paper exchanges and a fake clock only: nothing is started, nothing goes on the network."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from dn_fixtures import Clock, build_pair, make_cfg                    # noqa: E402
from lbot.strategies.delta_neutral import MarketPlan                   # noqa: E402

H = 3600.0
MMR = 0.012


def _hold_two_long(ctl, txf, hlf, tx, hl, joint_pct: float):
    """(as tests/audit_dec13/test_risk_liq_joint.py) primary long BTC and ETH, ~$1,600 each, hedge short the same;
    the primary's collateral leaves it `joint_pct` % from liquidation on a joint move."""
    u = {"BTC": 0.02, "ETH": 0.667}
    mid_tx = {s: txf.books[s].mid for s in u}
    mid_hl = {s: hlf.books[s].mid for s in u}
    gross = sum(u[s] * mid_tx[s] for s in u)
    cap = MMR * gross + joint_pct / 100.0 * gross
    tx.restore({"capital": cap, "pos": {s: {"size": u[s], "avg_px": mid_tx[s], "n_fills": 1} for s in u}})
    hl.restore({"capital": 1e6, "pos": {s: {"size": -u[s], "avg_px": mid_hl[s], "n_fills": 1} for s in u}})
    for s in ctl.markets:
        q = u.get(s, 0.0)
        ctl.plans[s] = MarketPlan(1 if q else 0, q * mid_tx.get(s, 0.0), q, ctl.clock() - 10 * H)
    ctl._plan = lambda now: None
    return u, mid_tx, gross


def test_ctests_trim_factor_brings_the_joint_distance_back_to_the_target(tmp_path):
    """Mutation trim_gross: `eq / (max(gross, n) * tgt + maint)` -> `eq / (n * tgt + maint)` survived every test.
    With two same-side markets on a leg, the cut must bring the leg's JOINT distance back to T x target_headroom;
    solved with one market's notional it cuts about half as deep as needed."""
    clock = Clock()
    cfg = make_cfg(tmp_path)
    ctl, txf, hlf, tx, hl = build_pair(tmp_path, clock, cfg)
    u, mid_tx, gross = _hold_two_long(ctl, txf, hlf, tx, hl, joint_pct=2.0)
    eq = tx.equity()
    mm = MMR * gross
    tgt = ctl.threshold_pct("BTC") * cfg["dn"]["deleverage"]["target_headroom"]
    r = ctl._trim_factor()
    assert 0 < r < 0.95
    after = (eq - r * mm) / (r * gross) * 100.0          # both markets cut by r, equity unchanged
    assert after >= tgt - 1e-6, (f"trim factor {r:.3f} leaves the primary {after:.2f}% from liquidation on a joint "
                                 f"move, under the target {tgt:.2f}%")


def _two_long_readings(tmp_path, readings):
    clock = Clock()
    cfg = make_cfg(tmp_path)
    ctl, txf, hlf, tx, hl = build_pair(tmp_path, clock, cfg)
    _hold_two_long(ctl, txf, hlf, tx, hl, joint_pct=2.0)
    tx.liq_distance_pct = lambda s: readings.get(s)           # the venue's per-market distances, as a live leg reads
    eq = ctl.tx.equity()
    n = {s: abs(tx.pos_units(s)) * ctl.tx.mid(s) for s in readings}
    return ctl, eq, n, sum(n.values())


def test_ctests_joint_distance_takes_the_largest_implied_maintenance(tmp_path):
    """Mutation joint_maxmm: `mm = max(mms)` -> `mm = min(mms)` survived. Readings of 3 % (BTC) and 4 % (ETH) on
    equal notionals imply different maintenance; the conservative (larger) one must set the joint distance."""
    ctl, eq, n, gross = _two_long_readings(tmp_path, {"BTC": 3.0, "ETH": 4.0})
    mm = max(eq - 0.03 * n["BTC"], eq - 0.04 * n["ETH"])
    assert mm > eq - 0.04 * n["ETH"] > 0
    assert ctl.leg_liq_pct(ctl.tx) == pytest.approx((eq - mm) / gross * 100.0)


def test_ctests_joint_distance_ignores_far_readings(tmp_path):
    """Mutation joint_lt50: `if ld is not None and ld < 50.0:` -> `if ld is not None:` survived. With every held
    market reading 50 % or more (a far or capped distance), maintenance comes from the configured rates; read from
    the far distances it came out at 0 here and the leg looked further from liquidation than it is."""
    ctl, eq, n, gross = _two_long_readings(tmp_path, {"BTC": 80.0, "ETH": 80.0})
    mm = sum(n[s] * ctl.tx.mmr.get(s, 0.012) for s in n)
    assert ctl.leg_liq_pct(ctl.tx) == pytest.approx((eq - mm) / gross * 100.0)


def test_ctests_core_paper_distance_counts_the_funding_paid(tmp_path):
    """Mutation paper_fund_off: `eq += self.funding_offset` removed from lbot/paper.py PaperExchange.liq_distance_pct
    survived (only DnPaperExchange's override is pinned, by test_acct_money). The core paper exchange (build_pair's
    primary) must move its liquidation distance with the funding its leg paid, as the venue's collateral does."""
    clock = Clock()
    cfg = make_cfg(tmp_path)
    ctl, txf, hlf, tx, hl = build_pair(tmp_path, clock, cfg)
    _hold_two_long(ctl, txf, hlf, tx, hl, joint_pct=2.0)
    assert type(tx).liq_distance_pct is __import__("lbot.paper", fromlist=["PaperExchange"]).PaperExchange.liq_distance_pct
    d0 = tx.liq_distance_pct("BTC")
    ctl.tx.funding_paid = -20.0                                # the leg paid $20 of funding
    n = abs(tx.pos_units("BTC")) * tx.marks()["BTC"]
    assert tx.liq_distance_pct("BTC") == pytest.approx(d0 - 20.0 / n * 100.0)


def test_ctests_journal_down_is_a_hard_blocker(tmp_path):
    """Mutation journal_down_hard: "journal-down" taken out of HARD_BLOCKERS survived (test_disk_journal_recovers
    checks entry_blockers only). Chosen on 13 Dec: while the journal cannot write, a RESTING entry order is cancelled
    too, not only new ones refused."""
    from lbot.strategies.delta_neutral import HARD_BLOCKERS
    assert "journal-down" in HARD_BLOCKERS


async def test_ctests_kill_and_flatten_reach_the_legs_gates_at_once(tmp_path):
    """Mutations kill_sync / flatten_sync: the `c._sync_halts()` added to the console's `kill` and `flatten` (race-4)
    survived: test_race_console_midtick is caught by the per-market `pr.halted()` break alone. The legs' gates must
    know of the pause / flatten the moment the console acknowledges it, not at the next tick's _day."""
    from types import SimpleNamespace
    from lbot.dn_app import handle
    clock = Clock()
    cfg = make_cfg(tmp_path)
    ctl, txf, hlf, tx, hl = build_pair(tmp_path, clock, cfg)
    assert ctl.tx.risk.halted() is None and ctl.hl.risk.halted() is None
    out = await handle(SimpleNamespace(ctl=ctl), "kill")
    assert out.startswith("paused")
    assert ctl.tx.risk.halted() is not None and ctl.hl.risk.halted() is not None
    await handle(SimpleNamespace(ctl=ctl), "flatten")
    assert ctl.tx.risk.flatten and ctl.hl.risk.flatten


async def test_ctests_a_rate_halt_set_by_send_is_on_disk_at_once(tmp_path):
    """Mutation rate_save_send: the `self.save_state()` that send() calls when a rate-limited answer sets the leg's
    rate halt (crash-1, "kept from the moment it is set") survived: test_crash_1 saves the state itself before its
    crash. Here the venue answers 429 to every send until the halt is set, then the process dies at once."""
    from lbot.exchange import OpResult, SubmitReport
    from lbot.orders import Cancel
    clock = Clock()
    cfg = make_cfg(tmp_path)
    ctl, txf, hlf, tx, hl = build_pair(tmp_path, clock, cfg)
    ctl.save_state()
    leg = ctl.hl

    async def answer_429(ops):
        return SubmitReport(results=[OpResult(False, "rate-limited:429") for _ in ops], requests_used=1,
                            rate_limited=True)
    hl.submit = answer_429
    n = int(leg.risk.p["rate_breaches_halt"])
    for i in range(n):
        await ctl.send(leg, [Cancel("BTC", 1000 + i)])
    assert leg.risk.rate_halt
    del ctl                                                      # crash: no shutdown, no tick in between
    again, *_ = build_pair(tmp_path, clock, cfg)
    assert again.hl.risk.rate_halt, "the rate halt set by send() was not on disk when the process died"


async def test_ctests_a_rate_halt_set_by_stuck_cancels_is_on_disk_at_once(tmp_path):
    """Mutation rate_save_cancel: the same save in _stuck_cancels ("crash-1: as in send()") survived. A live adapter's
    stuck cancels answered 429 until the halt is set, then the process dies at once."""
    from lbot.exchange import OpResult, SubmitReport
    from lbot.orders import Cancel
    clock = Clock()
    cfg = make_cfg(tmp_path)
    ctl, txf, hlf, tx, hl = build_pair(tmp_path, clock, cfg)
    ctl.save_state()
    leg = ctl.hl

    async def answer_429(ops):
        return SubmitReport(results=[OpResult(False, "rate-limited:429") for _ in ops], requests_used=1,
                            rate_limited=True)
    hl.submit = answer_429
    hl.stuck_cancels = lambda now: [leg.risk.approve(Cancel("BTC", 4242))]
    n = int(leg.risk.p["rate_breaches_halt"])
    for _ in range(n):
        await ctl._stuck_cancels(clock())
    assert leg.risk.rate_halt
    del ctl
    again, *_ = build_pair(tmp_path, clock, cfg)
    assert again.hl.risk.rate_halt, "the rate halt set by _stuck_cancels was not on disk when the process died"


async def test_ctests_the_ledger_record_and_save_come_at_once_after_a_backward_clock_step(tmp_path):
    """Mutation due_ledger: `if due(now, self._last_ledger_write, 300):` -> `if now - self._last_ledger_write >= 300:`
    survived (disk-5). After the wall clock stepped back 10 minutes, the 5-minute ledger record and state save (the
    only periodic save of a testnet/live pair with nothing dirty) must not stand still for the whole step."""
    from dn_fixtures import step
    clock = Clock()
    cfg = make_cfg(tmp_path)
    ctl, txf, hlf, tx, hl = build_pair(tmp_path, clock, cfg)
    await step(ctl, clock, txf, hlf, n=3)
    kinds = []
    real = ctl.journal.write

    def write(kind, **data):
        kinds.append(kind)
        return real(kind, **data)
    ctl.journal.write = write
    assert ctl._last_ledger_write > clock() - 300                 # a ledger record was just written
    clock.advance(-600.0)                                         # a time sync steps the clock back 10 minutes
    txf.touch()
    hlf.touch()
    await ctl.tick()
    assert "ledger" in kinds, "no ledger record (and no state save) after the clock stepped back"


async def test_ctests_a_dirty_state_is_saved_after_a_backward_step_past_the_last_save(tmp_path):
    """Mutation due_paper2: `(self._paper_dirty and due(now, self._paper_saved, 2.0))` -> `... now - self._paper_saved
    >= 2.0` survived (disk-5 / crash-3). The last save (any save_state call, e.g. a halt) came after the last ledger
    record, then the clock stepped back past it: a fill since must still be on disk within 2 s, not after the step."""
    from dn_fixtures import step
    clock = Clock()
    cfg = make_cfg(tmp_path)
    ctl, txf, hlf, tx, hl = build_pair(tmp_path, clock, cfg)
    await step(ctl, clock, txf, hlf, n=3)
    now = clock()
    ctl._last_ledger_write = now - 100.0                          # the ledger record is not due
    ctl._paper_saved = now + 120.0                                # saved, then the clock stepped back 2 minutes
    ctl._paper_dirty = True                                       # a fill since
    saves = []
    real = ctl.save_state
    ctl.save_state = lambda: (saves.append(clock()), real())[1]
    clock.advance(0.5)
    txf.touch()
    hlf.touch()
    await ctl.tick()
    assert saves, "a dirty state was not saved: the clock stepped back past the last save"


def test_ctests_a_restored_carry_once_judged_expires_like_any_carry(tmp_path):
    """Mutation carry_flag_clear: `self._carry_restored = False` (O1: "judged on a trusted equity from here on, as any
    carry") removed survived. A carry read back at a restart waits for its first trusted equity instead of expiring;
    once one came (still past the old day's limit, inside loss_confirm_s), it is an ordinary carry again: no trusted
    equity until `until` drops it, as clock-5 drops one in a process left running."""
    clock = Clock()
    cfg = make_cfg(tmp_path)
    ctl, txf, hlf, tx, hl = build_pair(tmp_path, clock, cfg)
    limit = float(ctl.pair_risk.p["daily_loss_usd"])
    confirm = float(ctl.d["loss_confirm_s"])
    now = clock()
    seen, ref, until = now - 1.0, 1000.0, now + confirm
    ctl._loss_carry, ctl._carry_restored = (seen, ref, until), True
    ctl._carried_loss(now, ref - 2 * limit)                       # judged: still past the limit, confirm not over
    assert ctl._loss_carry is not None and not ctl.pair_risk.loss_halt
    ctl._carried_loss(until + 1.0, None)                          # then no trusted equity until past `until`
    assert ctl._loss_carry is None, "a judged carry from a restart never expires"
