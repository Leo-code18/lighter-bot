import pytest

from lbot import config as cfgmod
from lbot.exchange import Exchange
from lbot.orders import Approved, Cancel, CancelAll, LiveOrder, Modify, Place, Veto
from lbot.risk import DayStore, RiskManager, guard_reasons
from conftest import BTC, ETH, SOL, build_engine, refresh


class View:
    """A hand-built RiskView so each rule can be tested alone."""

    def __init__(self, clock):
        self.clock = clock
        self._fair = {"BTC": 80000.0, "ETH": 2400.0, "SOL": 100.0}
        self.pos = {"BTC": 0.0, "ETH": 0.0, "SOL": 0.0}
        self.orders: dict[int, LiveOrder] = {}
        self.eq = 500.0
        self.guards: dict[str, list] = {}
        self.liq: dict[str, float | None] = {}

    def now(self): return self.clock()
    def fair(self, s): return self._fair.get(s)
    def mark(self, s): return self._fair.get(s)
    def pos_units(self, s): return self.pos.get(s, 0.0)
    def live_orders(self, sym=None): return [o for o in self.orders.values() if sym is None or o.symbol == sym]
    def equity(self): return self.eq
    def liq_distance_pct(self, s): return self.liq.get(s)
    def guard_reasons(self, s): return self.guards.get(s, [])
    def order(self, cid): return self.orders.get(cid)

    def add(self, cid, sym, is_ask, price, size, status="open"):
        self.orders[cid] = LiveOrder(cid, sym, is_ask, price, size, size, 0.0, 0.0, status)


@pytest.fixture
def rm(cfg, clock, tmp_path):
    specs = {"BTC": BTC, "ETH": ETH, "SOL": SOL}
    r = RiskManager(cfgmod.risk_params(cfg), 500.0, specs, tmp_path, clock=clock)
    r.view = View(clock)
    return r


def P(sym="BTC", is_ask=False, price=79900.0, size=0.001, cid=1, **kw):
    return Place(sym, is_ask, price, size, cid, **kw)


# ------------------------------------------------------------------ the gate itself
def test_approved_cannot_be_forged():
    with pytest.raises(PermissionError):
        Approved(P())
    with pytest.raises(PermissionError):
        Approved(P(), "x", object())


def test_exchange_refuses_unapproved_ops(rm):
    with pytest.raises(TypeError):
        Exchange.require_approved([P()])
    ok = rm.approve(P())
    assert Exchange.require_approved([ok]) == [ok]


@pytest.mark.asyncio
async def test_paper_exchange_submit_requires_approved(feed, cfg, clock):
    eng = build_engine(cfg, feed, clock)
    with pytest.raises(TypeError):
        await eng.ex.submit([P()])


# ------------------------------------------------------------------ order checks
def test_clean_order_is_approved(rm):
    a = rm.approve(P())
    assert isinstance(a, Approved) and a.op.cid == 1


def test_max_order_usd(rm):
    with pytest.raises(Veto) as e:
        rm.approve(P(size=0.0025))             # $200 > $150
    assert e.value.reason == "max-order-usd"


def test_price_deviation_from_fair(rm):
    with pytest.raises(Veto) as e:
        rm.approve(P(price=79000.0, size=0.001))        # 125 bps below fair
    assert e.value.reason == "price-dev"


def test_inventory_cap_counts_resting_orders(rm):
    rm.view.add(10, "BTC", False, 79900.0, 0.002)      # $160 resting bid
    with pytest.raises(Veto) as e:
        rm.approve(P(cid=2, size=0.001))               # +$80 -> $240 > $200
    assert e.value.reason == "max-inventory"


def test_inventory_cap_counts_position(rm):
    rm.view.pos["BTC"] = 0.002                         # +$160
    with pytest.raises(Veto):
        rm.approve(P(size=0.001))                      # buying more breaches $200
    rm.approve(P(is_ask=True, price=80100.0, size=0.001))   # selling is fine


def test_cancelling_orders_still_count_toward_exposure(rm):
    rm.view.add(10, "BTC", False, 79900.0, 0.002, status="cancelling")
    with pytest.raises(Veto):
        rm.approve(P(cid=2, size=0.001))


def test_gross_cap(rm):
    rm.view.pos["ETH"] = 0.07                          # $168
    rm.view.pos["SOL"] = 1.6                           # $160   -> $328 of $400
    with pytest.raises(Veto) as e:
        rm.approve(P(size=0.001))                      # +$80 -> $408
    assert e.value.reason == "max-gross"


def test_leverage_cap(cfg, clock, tmp_path):
    cfg["risk"]["max_gross_usd"] = 300.0
    specs = {"BTC": BTC, "ETH": ETH, "SOL": SOL}
    r = RiskManager(cfgmod.risk_params(cfg), 500.0, specs, tmp_path, clock=clock)
    r.view = View(clock)
    r.view.eq = 100.0                                   # equity collapsed: 2x cap = $200
    r.view.add(10, "BTC", False, 79900.0, 0.0015)       # $120 already resting
    with pytest.raises(Veto) as e:
        r.approve(P(sym="ETH", price=2399.0, size=0.04, cid=2))      # +$96 -> $216 gross = 2.16x
    assert e.value.reason == "leverage-cap"
    r.approve(P(sym="ETH", price=2399.0, size=0.03, cid=3))          # +$72 -> $192 = 1.92x is fine


def test_self_cross_blocked(rm):
    rm.view.add(10, "BTC", True, 79990.0, 0.001)       # our ask at 79990
    with pytest.raises(Veto) as e:
        rm.approve(P(price=79995.0, cid=2))            # a bid above it would trade against us
    assert e.value.reason == "self-cross"
    rm.approve(P(price=79980.0, cid=2))                # below is fine
    rm.view.orders.clear()
    rm.view.add(11, "BTC", False, 80010.0, 0.001)
    with pytest.raises(Veto):
        rm.approve(P(is_ask=True, price=80005.0, cid=3))


def test_self_cross_applies_to_modify(rm):
    rm.view.add(10, "BTC", True, 79990.0, 0.001)
    rm.view.add(11, "BTC", False, 79900.0, 0.001)
    with pytest.raises(Veto) as e:
        rm.approve(Modify("BTC", 11, 79991.0, 0.001, False))
    assert e.value.reason == "self-cross"
    rm.approve(Modify("BTC", 11, 79950.0, 0.001, False))


def test_ioc_must_reduce_and_is_never_opening(rm):
    with pytest.raises(Veto) as e:
        rm.approve(P(tif="ioc", reduce_only=False, tag="unwind"))
    assert e.value.reason == "ioc-must-reduce"
    rm.view.pos["BTC"] = 0.0015
    rm.approve(Place("BTC", True, 79950.0, 0.001, 5, "ioc", True, "unwind"))
    with pytest.raises(Veto) as e:
        rm.approve(Place("BTC", False, 80050.0, 0.001, 6, "ioc", True, "unwind"))     # buying while long
    assert e.value.reason == "reduce-only-wrong-way"
    with pytest.raises(Veto) as e:
        rm.approve(Place("BTC", True, 79950.0, 0.0016, 7, "ioc", True, "unwind"))     # bigger than position
    assert e.value.reason == "reduce-only-wrong-way"


def test_ioc_cannot_hit_our_own_resting_order(rm):
    rm.view.pos["BTC"] = 0.002
    rm.view.add(10, "BTC", False, 79960.0, 0.001, status="cancelling")      # our bid, still live
    with pytest.raises(Veto) as e:
        rm.approve(Place("BTC", True, 79950.0, 0.001, 5, "ioc", True, "unwind"))
    assert e.value.reason == "self-cross"


def test_ioc_slippage_bound(rm):
    rm.view.pos["BTC"] = 0.002
    with pytest.raises(Veto) as e:
        rm.approve(Place("BTC", True, 79800.0, 0.001, 5, "ioc", True, "unwind"))    # 25 bps below mark
    assert e.value.reason == "unwind-slippage"


def test_quotes_must_be_post_only(rm):
    with pytest.raises(Veto):
        rm.approve(Place("BTC", False, 79900.0, 0.001, 1, "ioc", False, "quote"))


def test_guard_blocks_new_risk_but_not_reduce_only(rm):
    rm.view.guards["BTC"] = ["ref-stale"]
    with pytest.raises(Veto) as e:
        rm.approve(P())
    assert e.value.reason.startswith("guard:")
    rm.view.pos["BTC"] = 0.002
    rm.approve(Place("BTC", True, 79950.0, 0.001, 5, "ioc", True, "unwind"))


def test_liq_distance_blocks_opening_orders(rm):
    rm.view.liq["BTC"] = 12.0
    with pytest.raises(Veto) as e:
        rm.approve(P())
    assert e.value.reason == "liq-distance"


def test_no_fair_no_quote(rm):
    rm.view._fair["BTC"] = None
    with pytest.raises(Veto):
        rm.approve(P())


# ------------------------------------------------------------------ halts
def test_stop_file_blocks_everything_but_cancels(rm, tmp_path):
    (tmp_path / "STOP").write_text("")
    for op in (P(), Modify("BTC", 1, 79900.0, 0.001)):
        with pytest.raises(Veto):
            rm.view.add(1, "BTC", False, 79900.0, 0.001)
            rm.approve(op)
    rm.view.pos["BTC"] = 0.002
    with pytest.raises(Veto):                                   # even a reduce-only exit: STOP is hard
        rm.approve(Place("BTC", True, 79950.0, 0.001, 5, "ioc", True, "unwind"))
    assert isinstance(rm.approve(Cancel("BTC", 1)), Approved)
    assert isinstance(rm.approve(CancelAll(None)), Approved)
    (tmp_path / "STOP").unlink()
    rm.view.pos["BTC"] = 0.0
    rm.view.orders.clear()
    rm.approve(P(cid=9))


def test_pause_and_resume(rm):
    rm.paused = "killed from console"
    with pytest.raises(Veto):
        rm.approve(P())
    assert rm.resume() == "resumed"
    rm.approve(P())


def test_flatten_allows_reduce_only_while_paused(rm):
    rm.paused, rm.flatten = "flatten from console", True
    rm.view.pos["BTC"] = 0.002
    rm.approve(Place("BTC", True, 79950.0, 0.001, 5, "ioc", True, "flatten"))
    with pytest.raises(Veto):
        rm.approve(P())


def test_daily_loss_limit_halts_and_survives_resume_and_restart(cfg, clock, tmp_path):
    specs = {"BTC": BTC}
    store = DayStore(tmp_path / "state" / "day.json")
    r = RiskManager(cfgmod.risk_params(cfg), 500.0, specs, tmp_path, day_store=store, clock=clock)
    r.view = View(clock)
    r.tick_day(500.0)
    assert r.halted() is None and r.start_equity == 500.0
    r.tick_day(490.0)
    assert r.halted() is None
    r.tick_day(484.99)                                           # -15.01 <= -15
    h = r.halted()
    assert h and "daily loss" in h[0] and h[1] is True          # flatten allowed by default
    with pytest.raises(Veto):
        r.approve(P())
    assert "daily-loss halt stays" in r.resume()
    assert r.halted() is not None
    # a restart on the same day keeps the original start equity, so the halt re-derives
    r2 = RiskManager(cfgmod.risk_params(cfg), 500.0, specs, tmp_path, day_store=store, clock=clock)
    r2.view = View(clock)
    r2.tick_day(484.0)
    assert r2.start_equity == 500.0 and r2.halted() is not None
    # next UTC day clears it
    clock.advance(86400)
    r2.tick_day(484.0)
    assert r2.start_equity == 484.0 and r2.halted() is None


def test_daily_loss_includes_unrealised(cfg, clock, tmp_path):
    r = RiskManager(cfgmod.risk_params(cfg), 500.0, {"BTC": BTC}, tmp_path, clock=clock)
    r.view = View(clock)
    r.tick_day(500.0)
    r.tick_day(500.0 - 16.0)       # equity (which includes open P&L) is what the limit watches
    assert r.loss_halt


def test_rate_breaches_halt(rm):
    rm.note_rate_breach(2)
    assert rm.halted() is None
    rm.note_rate_breach(3)
    assert rm.halted() and "rate-limit" in rm.halted()[0]
    with pytest.raises(Veto):
        rm.approve(P())
    rm.resume()
    assert rm.halted() is None


def test_exchange_halt_allows_reduce_only(rm):
    rm.exchange_halt = "Standard trading limit reached"
    with pytest.raises(Veto):
        rm.approve(P())
    rm.view.pos["BTC"] = 0.002
    rm.approve(Place("BTC", True, 79950.0, 0.001, 5, "ioc", True, "unwind"))


def test_loss_limit_cannot_be_disabled():
    c = dict(cfgmod.DEFAULTS)
    c = {**c, "risk": {**c["risk"], "daily_loss_usd": 0}, "_root": "."}
    with pytest.raises(cfgmod.ConfigError):
        cfgmod.validate(c)


# ------------------------------------------------------------------ kill conditions (pure)
def kc(book, ref, **kw):
    p = {"book_stale_s": 5.0, "max_spread_bps": 25.0, "min_liq_distance_pct": 20.0, "max_div_bps_ref": 12.0}
    return guard_reasons(book=book, ref=ref, now=0.0, book_now=kw.pop("book_now", 100.0), p=p, **kw)


class Ref:
    def __init__(self, fair=80000.5, div=0.0, warm=True):
        self.fair, self.div_bps, self.warm = fair, div, warm


def test_kill_conditions(feed, clock):
    bk = feed.books["BTC"]
    bk.updated = 100.0
    assert kc(bk, Ref()) == []
    assert "ref-stale" in kc(bk, None)
    assert "ref-conflict" in kc(bk, Ref(div=20.0))
    assert "ref-cold" in kc(bk, Ref(warm=False))
    assert "ref-dislocation" in kc(bk, Ref(fair=81000.0))             # 125 bps off the book mid
    assert "book-stale" in kc(bk, Ref(), book_now=110.0)
    assert "liq-distance" in kc(bk, Ref(), liq_distance_pct=10.0)
    bk.reset()
    assert "book-not-ready" in kc(bk, Ref())


def test_spread_blowout_and_crossed(feed):
    from conftest import set_book
    set_book(feed, "BTC", [(79000.0, 1)], [(80000.0, 1)], 100.0)
    feed.books["BTC"].updated = 100.0
    assert "spread-blowout" in kc(feed.books["BTC"], Ref(fair=79500.0))
    set_book(feed, "BTC", [(80002.0, 1)], [(80001.0, 1)], 100.0)
    feed.books["BTC"].updated = 100.0
    assert "book-crossed" in kc(feed.books["BTC"], Ref())


def test_rebase_only_when_paused_flat_and_without_orders(cfg, clock, tmp_path):
    r = RiskManager(cfgmod.risk_params(cfg), 500.0, {"BTC": BTC, "ETH": ETH, "SOL": SOL}, tmp_path, clock=clock,
                    day_store=DayStore(tmp_path / "d.json"))
    r.view = View(clock)
    r.tick_day(500.0)
    assert "refused: pause first" in r.rebase(900.0)            # running: never
    r.paused = "killed from console"
    r.view.pos["BTC"] = 0.001
    assert "positions open" in r.rebase(900.0)                   # a position could hide a trading loss
    r.view.pos["BTC"] = 0.0
    r.view.add(7, "BTC", False, 79000.0, 0.001)
    assert "orders are still resting" in r.rebase(900.0)
    r.view.orders.clear()
    assert "500.0 -> 900.00" in r.rebase(900.0)                  # flat, paused, nothing resting: a transfer
    assert r.start_equity == 900.0


def test_a_withdrawal_that_tripped_the_halt_is_cleared_only_by_a_flat_rebase(cfg, clock, tmp_path):
    r = RiskManager(cfgmod.risk_params(cfg), 500.0, {"BTC": BTC}, tmp_path, clock=clock,
                    day_store=DayStore(tmp_path / "d.json"))
    r.view = View(clock)
    r.tick_day(500.0)
    r.paused = "flatten from console"
    r.tick_day(400.0)                                           # you withdrew 100 while flat
    assert r.loss_halt
    assert "-> 400.00" in r.rebase(400.0)
    assert r.loss_halt is None and r.resume() == "resumed"


def test_reducing_quote_allowed_while_over_the_cap(rm):
    """Regression (paper run 1): long $172 with an $80 resting bid is over the $200 worst-case cap; the
    selling quote that brings it down must still be allowed, the buying one must not."""
    rm.view.pos["BTC"] = 172.0 / 80000.0
    rm.view.add(10, "BTC", False, 79900.0, 0.001)
    rm.approve(P(is_ask=True, price=80100.0, size=0.001, cid=2))
    with pytest.raises(Veto):
        rm.approve(P(price=79800.0, size=0.0005, cid=3))


def test_reducing_quote_allowed_while_over_gross(rm):
    rm.view.pos["ETH"] = 170.0 / 2400.0
    rm.view.pos["SOL"] = 170.0 / 100.0
    rm.view.pos["BTC"] = 80.0 / 80000.0                 # gross $420 > $400 already
    rm.approve(P(is_ask=True, price=80100.0, size=0.0005, cid=2))      # selling BTC lowers it: fine
    with pytest.raises(Veto) as e:
        rm.approve(P(price=79900.0, size=0.0005, cid=3))               # buying more is not
    assert e.value.reason in ("max-gross", "max-inventory")
