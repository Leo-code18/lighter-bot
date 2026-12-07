"""The COLLATERAL alert of a two-account pair, and the console's `paper-transfer`, which rehearses the move it asks
for. The move itself is the owner's: the bot never moves funds, and `paper-transfer` only changes the simulated
balances of the two paper accounts (tests/test_dn_lighter.py still finds no fund-moving call in lbot/)."""
import json
from types import SimpleNamespace

import pytest

from lbot.dn_app import HELP, handle
from lbot.orders import Fill
from dn_fixtures import HL_PX, Clock, build_pair, make_cfg, step


@pytest.fixture
def clock():
    return Clock()


def records(tmp_path, kind=None):
    out = []
    for f in sorted((tmp_path / "logs" / "dn-test").glob("dn-*.jsonl")):
        out += [r for r in map(json.loads, f.read_text(encoding="utf-8").splitlines()) if kind in (None, r["kind"])]
    return out


def hold_btc(clock, tx_ex, hl_ex, units=0.035):
    """A hedged pair without the order flow: short the primary leg, long the hedge leg, both at their mid."""
    tx_ex.book.apply(Fill("BTC", True, 80_000.05, units, clock(), 1))
    hl_ex.book.apply(Fill("BTC", False, 80_090.5, units, clock(), 2))


# ------------------------------------------------------------------------------------------------ the alert

def test_the_alert_tells_two_lighter_accounts_apart(tmp_path, clock):
    ctl, *_ = build_pair(tmp_path, clock, make_cfg(tmp_path, primary_env="rh", hedge_env="mainnet"))
    assert ctl.leg_label(ctl.tx) == "txflow" and ctl.leg_label(ctl.hl) == "lighter"   # two venues: their names
    ctl.tx.venue = "lighter"                       # what dn_app gives a Lighter primary leg (the harness: "txflow")
    assert ctl.leg_label(ctl.tx) == "primary (rh)" and ctl.leg_label(ctl.hl) == "hedge (mainnet)"
    ctl.tx.gross = lambda m: 2700.0
    ctl.hl.gross = lambda m: 2700.0
    ctl.tx.funding_paid, ctl.hl.funding_paid = 400.0, -150.0        # equity 1,400 / 850 at 3x: free 36% / -6%
    ctl._collateral_guard(clock())
    c = ctl.collateral
    assert c["from"] == "primary (rh)" and c["to"] == "hedge (mainnet)" and c["usd"] == pytest.approx(275.0)
    assert "COLLATERAL: move ~$275 primary (rh) -> hedge (mainnet)" in ctl.status_line()   # was "lighter -> lighter"
    ctl.tx.funding_paid, ctl.hl.funding_paid = -150.0, 400.0        # the price came back the other way
    ctl._collateral_guard(clock())
    assert ctl.collateral["to"] == "primary (rh)"
    assert [r["to"] for r in records(tmp_path, "collateral_alert")] == ["hedge (mainnet)", "primary (rh)"]


def test_the_alert_waits_while_a_book_is_missing(tmp_path, clock):
    ctl, txf, hlf, tx_ex, hl_ex = build_pair(tmp_path, clock)       # $1,000 a leg at 3x
    hold_btc(clock, tx_ex, hl_ex)                                   # $2,800 a leg: $934 of margin each
    tx_ex.capital, hl_ex.capital = 1400.0, 850.0
    ctl._collateral_guard(clock())
    first = dict(ctl.collateral)
    assert first["to"] == "lighter" and first["usd"] == pytest.approx(275.0)
    txf.books["BTC"].reset()                       # the primary feed reconnects: no mark, the position reads as $0
    assert ctl.trusted_equity() is None
    ctl._collateral_guard(clock())
    assert ctl.collateral == first                 # (it used to name the primary account's whole equity)
    hlf.books["BTC"].reset()                       # the hedge feed too
    ctl._collateral_guard(clock())
    assert ctl.collateral == first                 # (it used to clear, then fire again a second later)
    txf.set("BTC", 80_000.0, 80_000.1)
    hlf.set("BTC", *HL_PX["BTC"])
    ctl._collateral_guard(clock())
    assert ctl.collateral == first
    kinds = [r["kind"] for r in records(tmp_path)]
    assert kinds.count("collateral_alert") == 1 and "collateral_ok" not in kinds


# ------------------------------------------------------------------------------------------------ paper-transfer

async def test_paper_collateral_moves_at_once_and_the_pair_total_stays(tmp_path, clock):
    ctl, txf, hlf, tx_ex, hl_ex = build_pair(tmp_path, clock)       # $1,000 on each paper account
    app = SimpleNamespace(ctl=ctl)
    out = await handle(app, "paper-transfer 150 to hedge")
    assert tx_ex.capital == pytest.approx(850.0) and hl_ex.capital == pytest.approx(1150.0)
    assert ctl.pair_equity() == pytest.approx(2000.0)
    assert out.startswith("paper: $150.00 moved from txflow") and "to lighter" in out
    assert "`rebase -150`" in out and "`rebase +150`" in out        # the reply names the real steps
    rec = records(tmp_path, "paper_transfer")
    assert len(rec) == 1 and (rec[0]["usd"], rec[0]["from"], rec[0]["to"], rec[0]["minutes"]) == (150.0, "txflow",
                                                                                             "lighter", 0.0)
    assert rec[0]["equity_after"] == {"txflow": pytest.approx(850.0), "hedge": pytest.approx(1150.0)}
    await handle(app, "PAPER-TRANSFER 50.5 TO PRIMARY")
    assert tx_ex.capital == pytest.approx(900.5) and hl_ex.capital == pytest.approx(1099.5)
    assert "paper-transfer" in HELP and "PAPER ONLY" in HELP


async def test_a_command_it_cannot_read_moves_nothing(tmp_path, clock):
    ctl, txf, hlf, tx_ex, hl_ex = build_pair(tmp_path, clock)
    app = SimpleNamespace(ctl=ctl)
    for bad in ("paper-transfer", "paper-transfer 100", "paper-transfer 100 hedge", "paper-transfer x to hedge",
                "paper-transfer -5 to hedge", "paper-transfer 0 to hedge", "paper-transfer nan to hedge",
                "paper-transfer inf to hedge", "paper-transfer 100 to core", "paper-transfer 100 from hedge",
                "paper-transfer 100 to hedge soon", "paper-transfer 100 to hedge -3",
                "paper-transfer 100 to hedge 2000", "paper-transfer 100 to hedge 5 now"):
        assert (await handle(app, bad)).startswith("usage: paper-transfer"), bad
    assert tx_ex.capital == 1000.0 and hl_ex.capital == 1000.0 and not records(tmp_path, "paper_transfer")


async def test_it_is_refused_on_anything_but_two_paper_accounts(tmp_path, clock):
    ctl, txf, hlf, tx_ex, hl_ex = build_pair(tmp_path, clock)
    for mode in ("testnet", "live"):
        ctl.mode = mode
        out = ctl.paper_move(100.0, "hedge")
        assert out.startswith("refused: paper only") and "never moves funds" in out
    ctl.mode = "paper"
    ctl.hl.paper = False                           # a leg that is not a paper leg
    assert ctl.paper_move(100.0, "hedge").startswith("refused: paper only")
    ctl.hl.paper = True
    real = SimpleNamespace(capital=1000.0)         # a leg whose exchange is not the paper simulator
    ctl.hl.exchange = real
    assert ctl.paper_move(100.0, "hedge").startswith("refused: paper only")
    assert ctl.paper_move(100.0, "primary").startswith("refused: paper only")
    assert tx_ex.capital == 1000.0 and hl_ex.capital == 1000.0 and real.capital == 1000.0
    assert not records(tmp_path, "paper_transfer")


async def test_only_free_margin_can_leave_an_account(tmp_path, clock):
    ctl, txf, hlf, tx_ex, hl_ex = build_pair(tmp_path, clock)       # $1,000 a leg at 3x
    hold_btc(clock, tx_ex, hl_ex, units=0.03)                       # $2,400 a leg: $800 of each account is margin
    out = ctl.paper_move(250.0, "hedge")
    assert out.startswith("refused: txflow has $1,000.00") and "at most $200.00" in out
    assert tx_ex.capital == 1000.0 and hl_ex.capital == 1000.0
    assert ctl.paper_move(190.0, "hedge").startswith("paper: $190.00 moved")
    clock.advance(31.0)                            # the books are stale: the accounts cannot be read
    assert "cannot be read" in ctl.paper_move(5.0, "hedge")
    assert tx_ex.capital == pytest.approx(810.0)


async def test_money_on_its_way_takes_the_real_steps(tmp_path, clock):
    ctl, txf, hlf, tx_ex, hl_ex = build_pair(tmp_path, clock)
    app = SimpleNamespace(ctl=ctl)
    pr = ctl.pair_risk
    await step(ctl, clock, txf, hlf)                                # the day's start equity is set: $2,000
    assert "`kill`" in await handle(app, "paper-transfer 100 to hedge 20")       # not paused: refused
    await handle(app, "kill")
    out = await handle(app, "paper-transfer 100 to hedge 20")       # paused, but the bot was not told
    assert out.startswith("refused") and "`rebase -100`" in out and "flatten" in out
    assert tx_ex.capital == 1000.0 and not ctl._paper_transit
    assert "2000.00 -> 1900.00" in await handle(app, "rebase -100")
    out = await handle(app, "paper-transfer 100 to hedge 20")
    assert out.startswith("paper: $100.00 left txflow") and "in 20 min" in out and "`rebase +100`" in out
    assert tx_ex.capital == pytest.approx(900.0) and hl_ex.capital == pytest.approx(1000.0)
    assert ctl.pair_equity() == pytest.approx(1900.0) and pr.day_pnl(ctl.pair_equity()) == pytest.approx(0.0)
    assert "still on its way" in await handle(app, "paper-transfer 50 to hedge")      # one at a time
    assert "PAPER $100 on its way to lighter, 20 min left" in ctl.status_line()
    await step(ctl, clock, txf, hlf, s=60.0, n=19)                  # 19 minutes later: not there yet
    assert hl_ex.capital == pytest.approx(1000.0) and pr.loss_halt is None
    await step(ctl, clock, txf, hlf, s=60.0, n=1)
    assert hl_ex.capital == pytest.approx(1100.0) and ctl.pair_equity() == pytest.approx(2000.0)
    assert not ctl._paper_transit and "on its way" not in ctl.status_line()
    assert "1900.00 -> 2000.00" in await handle(app, "rebase +100")
    await handle(app, "resume")
    await step(ctl, clock, txf, hlf, n=3)
    assert pr.halted() is None and pr.day_pnl(ctl.pair_equity()) == pytest.approx(0.0, abs=0.01)
    kinds = [r["kind"] for r in records(tmp_path)]
    assert kinds.count("paper_transfer") == 1 and kinds.count("paper_transfer_arrived") == 1
    arrived = records(tmp_path, "paper_transfer_arrived")[0]
    assert arrived["usd"] == 100.0 and arrived["to"] == "lighter"
