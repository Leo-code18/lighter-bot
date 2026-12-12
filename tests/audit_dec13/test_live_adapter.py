"""13 Dec audit, angle "live": the Lighter order adapter (lbot/lighter_exchange.py) against what the pair controller
expects from an exchange object, as the paper exchange delivers it.

The pair runs paper only; these are the paths a live hedge leg would take. Offline: a fake SignerPort (signing is a
JSON echo) and fake REST answers stand in for the venue, and the account WebSocket's messages are handed to
LighterExchange.handle_account_msg by the test, one channel at a time, in the order the test wants. Nothing signs,
nothing goes on the network."""
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from dn_fixtures import LIGHTER_SPECS, Clock, build_pair, make_cfg   # noqa: E402
from lbot.config import Creds                                           # noqa: E402
from lbot.envs import ENVS                                              # noqa: E402
from lbot.lighter_exchange import LighterExchange                       # noqa: E402
from lbot.orders import Fill                                            # noqa: E402
from lbot.ratelimit import SlidingWindow                                # noqa: E402
from lbot.signer_port import SendError, Signed                          # noqa: E402
from lbot.strategies import dn_config as dncfg                          # noqa: E402
from lbot.strategies.delta_neutral import MarketPlan                    # noqa: E402

ACCT = 7


class Venue:
    """The Lighter venue behind LighterExchange: the SignerPort and the REST reads the adapter makes. It never pushes
    an account message by itself: account_all (positions + trades) and account_all_orders are two separate
    subscriptions, so the test delivers each message when it wants to."""

    def __init__(self, specs):
        self.specs = specs
        self.by_id = {sp.market_id: s for s, sp in specs.items()}
        self.nonce = 100
        self.sent: list[dict] = []
        self.orders: dict[int, dict] = {}          # resting, by client_order_index
        self.positions = {s: 0.0 for s in specs}
        self.replies: list = []                    # queued answers for the next send() calls
        self.active_extra: list[dict] = []         # extra resting orders the REST read lists
        self.trade_id = 5000

    # ---------------------------------------------------------------- SignerPort
    def check_client(self):
        return None

    def _s(self, kind, **kw):
        return Signed(14, json.dumps({"kind": kind, **kw}), f"h{kw.get('nonce')}-{kind}")

    def create_order(self, **kw):
        return self._s("create", **kw)

    def modify_order(self, **kw):
        return self._s("modify", **kw)

    def cancel_order(self, **kw):
        return self._s("cancel", **kw)

    def cancel_all(self, **kw):
        return self._s("cancel_all", **kw)

    def update_leverage(self, **kw):
        return self._s("leverage", **kw)

    def auth_token(self, ttl_s):
        return "auth-token-for-tests-only"

    async def close(self):
        pass

    async def send(self, signed):
        txs = [json.loads(s.tx_info) for s in signed]
        if self.replies:
            r = self.replies.pop(0)
            if isinstance(r, Exception):
                raise r
            return r
        for k, tx in enumerate(txs):
            if tx["nonce"] != self.nonce + k:
                raise SendError(400, 21104, "invalid nonce")
        self.nonce += len(txs)
        self.sent.extend(txs)
        for tx in txs:
            if tx["kind"] == "create" and tx["post_only"]:
                sp = self.specs[self.by_id[tx["market_index"]]]
                size = sp.sz_f(tx["base_amount"])
                self.orders[tx["cid"]] = {"market_index": tx["market_index"], "client_order_index": tx["cid"],
                                          "order_index": 900_000 + len(self.sent), "is_ask": tx["is_ask"],
                                          "price": f"{sp.px_f(tx['price'])}", "remaining_base_amount": f"{size}",
                                          "initial_base_amount": f"{size}", "status": "open"}
        return {"code": 200, "message": "ok", "tx_hash": [s.tx_hash for s in signed], "volume_quota_remaining": 1}

    # ---------------------------------------------------------------- account messages (delivered by the test)
    def orders_msg(self, cid, status, remaining):
        o = {**self.orders[cid], "status": status, "remaining_base_amount": f"{remaining}"}
        if status != "open":
            self.orders.pop(cid, None)
        else:
            self.orders[cid] = o
        return {"type": "update/account_all_orders", "orders": {str(o["market_index"]): [o]}}

    def account_msg(self, sym, sold, price, size, maker, cid):
        """One trade of ours and the position it leaves (account_all carries both in one message)."""
        self.positions[sym] += -size if sold else size
        self.trade_id += 1
        sp = self.specs[sym]
        t = {"trade_id": self.trade_id, "market_id": sp.market_id, "price": str(price), "size": str(size),
             "ask_account_id": ACCT if sold else 99, "bid_account_id": 99 if sold else ACCT,
             "is_maker_ask": sold if maker else not sold, "maker_fee": 0, "taker_fee": 0,
             "ask_client_id": cid if sold else 5, "bid_client_id": 5 if sold else cid, "timestamp": 0}
        q = self.positions[sym]
        pos = {str(sp.market_id): {"market_id": sp.market_id, "position": str(abs(q)), "sign": 1 if q >= 0 else -1,
                                   "liquidation_price": "0"}}
        return {"type": "update/account_all", "positions": pos, "trades": {str(sp.market_id): [t]}}

    # ---------------------------------------------------------------- REST
    async def get(self, path, params=None, headers=None, max_wait=None):
        if path == "/":
            return {"status": 200, "timestamp": 1_800_000_000}
        if path == "/api/v1/nextNonce":
            return {"code": 200, "nonce": self.nonce}
        if path == "/api/v1/account":
            return {"accounts": [{"total_asset_value": "250", "collateral": "250", "l1_address": "0x" + "ab" * 20,
                                  "positions": [{"market_id": self.specs[s].market_id, "position": str(abs(q)),
                                                 "sign": 1 if q >= 0 else -1, "liquidation_price": "0"}
                                                for s, q in self.positions.items() if q]}]}
        if path == "/api/v1/accountActiveOrders":
            return {"orders": [dict(o) for o in self.orders.values()] + [dict(o) for o in self.active_extra]}
        raise AssertionError(path)


async def lighter_hedge(ctl, hlf, clock, cfg, venue=None):
    """Swap the pair's hedge leg for a LighterExchange on a fake venue, wired as dn_app wires it (approver and
    halt_check before start, on_fill by the controller)."""
    venue = venue or Venue(LIGHTER_SPECS)
    ex = LighterExchange(env=ENVS["testnet"], creds=Creds("testnet", ACCT, 5, "ab" * 20), specs=LIGHTER_SPECS,
                         feed=hlf, rest=venue, limiter=SlidingWindow(60, clock=clock),
                         cfg=dncfg.leg_cfg(cfg, "hedge"), mode="testnet", signer=venue, clock=clock)
    ex.approver, ex.halt_check = ctl.hl.risk.approve, ctl.hl.risk.stop_halt
    await ex.start(background=False)
    ctl.hl.exchange = ex
    ex.on_fill = lambda f: ctl.on_fill(ctl.hl, f)
    return ex, venue


async def safety(ctl, clock, txf, hlf, s=0.25):
    clock.advance(s)
    txf.touch()
    hlf.touch()
    assert not await ctl.safety_tick(), "a safety stage failed (see the log)"


async def resting_maker_hedge(tmp_path):
    """A primary long of 0.002 BTC and its maker hedge (post-only sell 0.002) resting on the Lighter hedge leg."""
    clock = Clock()
    cfg = make_cfg(tmp_path, profile="default")
    ctl, txf, hlf, tx_ex, _ = build_pair(tmp_path, clock, cfg, hedge_specs=LIGHTER_SPECS)
    ex, venue = await lighter_hedge(ctl, hlf, clock, cfg)
    tx_ex.book.apply(Fill("BTC", False, 80000.0, 0.002, clock(), 1, fee_usd=0.0, maker=True, mid=80000.05))
    ctl.plans["BTC"] = MarketPlan(1, 160.0, 0.002, clock())
    await safety(ctl, clock, txf, hlf)
    cid = ctl.mhedge["BTC"]
    assert cid is not None and venue.orders[cid]["is_ask"], venue.sent
    assert ex.order(cid).size == pytest.approx(0.002)
    ex.handle_account_msg(venue.orders_msg(cid, "open", 0.002))          # the venue says it rests
    await safety(ctl, clock, txf, hlf)
    assert ctl.maker_hedge("BTC") is not None and ex.order(cid).status == "open"
    return clock, cfg, ctl, txf, hlf, tx_ex, ex, venue, cid


# ------------------------------------------------------------------------------------------------ findings

async def test_live_1_a_filled_maker_hedge_whose_position_is_not_in_yet_is_hedged_again(tmp_path):
    """The maker hedge has waited maker_wait_s: the controller cancels it to take instead. At the venue it fills
    before the cancel lands. Lighter reports the order's end ("filled") on account_all_orders and the position and
    trade on account_all, two subscriptions with no order between them. When the order message is handled first,
    the adapter drops the order at once and the position still shows the primary naked: the next safety tick sends an
    IOC for the same 0.002 BTC the maker hedge has just sold. Once the position arrives the pair is over-hedged by a
    whole hedge (paper removes the order, moves the position and calls on_fill in one step, so it never shows this
    state; HlExchange has `unsettled` for its own version of this gap, LighterExchange has nothing)."""
    clock, cfg, ctl, txf, hlf, tx_ex, ex, venue, cid = await resting_maker_hedge(tmp_path)
    ctl.naked_since["BTC"] = clock() - cfg["dn"]["hedge"]["maker_wait_s"] - 0.5      # escalation is due
    n0 = len(venue.sent)
    await safety(ctl, clock, txf, hlf)
    assert [tx["kind"] for tx in venue.sent[n0:]] == ["cancel"] and ex.order(cid).status == "cancelling"
    # the race at the venue: a buyer lifts the maker hedge before the cancel executes (the cancel then finds nothing)
    ex.handle_account_msg(venue.orders_msg(cid, "filled", 0))
    n1 = len(venue.sent)
    await safety(ctl, clock, txf, hlf)                                    # account_all not handled yet
    again = [tx for tx in venue.sent[n1:] if tx["kind"] == "create"]
    ex.handle_account_msg(venue.account_msg("BTC", True, 80091.0, 0.002, True, cid))
    assert not again, (
        f"the maker hedge already sold 0.002 BTC (its order said 'filled'), yet before the position arrived the "
        f"controller sent {len(again)} more hedge order(s): {again}; the pair ends over-hedged by "
        f"{sum(LIGHTER_SPECS['BTC'].sz_f(t['base_amount']) for t in again):.4f} BTC")


async def test_live_2_a_partial_fill_of_a_maker_hedge_cancels_the_rest(tmp_path):
    """A partial fill of a resting maker hedge (0.001 of 0.002). account_all carries the position and the trade, and
    the adapter calls on_fill, which wakes the safety loop; the order's remaining size comes later on
    account_all_orders. In between, the controller compares the order's stale size (0.002) with the net now left
    (0.001), reads the hedge as the wrong size and cancels it, urgently: the remaining 0.001, which matches the net
    exactly, loses its place in the queue and is re-placed at the back (two requests of the 60 a minute, and a
    likelier taker escalation). Paper shrinks the order before on_fill, so a paper run keeps it resting."""
    clock, cfg, ctl, txf, hlf, tx_ex, ex, venue, cid = await resting_maker_hedge(tmp_path)
    venue.orders[cid]["remaining_base_amount"] = "0.001"
    ex.handle_account_msg(venue.account_msg("BTC", True, 80091.0, 0.001, True, cid))   # position + trade first
    assert ex.pos_units("BTC") == pytest.approx(-0.001)
    n0 = len(venue.sent)
    await safety(ctl, clock, txf, hlf)                                    # woken by the fill
    cancels = [tx for tx in venue.sent[n0:] if tx["kind"] == "cancel" and tx["cid"] == cid]
    ex.handle_account_msg(venue.orders_msg(cid, "open", 0.001))
    assert not cancels, (
        "a partial fill of the maker hedge left exactly the remaining net resting (0.001 against a net of 0.001), but "
        "the controller read the order's size before account_all_orders updated it and cancelled the rest")


async def _hedge_only(tmp_path, venue=None):
    clock = Clock()
    cfg = make_cfg(tmp_path, profile="default")
    ctl, txf, hlf, *_ = build_pair(tmp_path, clock, cfg, hedge_specs=LIGHTER_SPECS)
    ex, venue = await lighter_hedge(ctl, hlf, clock, cfg, venue)
    return clock, ctl, ex, venue


async def test_live_3_a_refused_leverage_batch_is_logged_as_set_and_its_nonces_kept(tmp_path):
    """start() sets the venue leverage in one signed batch. An answer whose code is not 200 is a refusal (the
    adapter's own _send_locked treats it so: nothing executed, nonce re-read), but _ensure_leverage only catches an
    exception: it logs "leverage set", advances the local nonce past three transactions that never executed and leaves
    it clean, so the first hedge of the run is signed with a nonce the venue refuses (one more round trip and two more
    requests before that hedge goes), and the account trades at whatever leverage it had."""
    venue = Venue(LIGHTER_SPECS)
    venue.replies.append({"code": 21120, "message": "invalid leverage"})     # the leverage batch is refused
    clock, ctl, ex, venue = await _hedge_only(tmp_path, venue)
    assert venue.nonce == 100                                                  # nothing executed at the venue
    assert ex._nonce_dirty or ex._nonce == venue.nonce, (
        f"the refused leverage batch was counted as executed: local nonce {ex._nonce}, venue nextNonce "
        f"{venue.nonce}, not marked for a re-read")


async def test_live_4_an_orphan_without_a_client_index_is_cancelled_by_order_index(tmp_path):
    """reconcile() finds a resting order the adapter does not know. _clear_orphans (start-up) keys such an order by
    client_order_index OR order_index ("an order placed by hand has no client index"); reconcile() keys it the same
    way to find it, then adopts and cancels it under client_order_index alone, i.e. cid 0: the cancel names no order,
    the real order keeps resting (it can still fill on the hedge account), and every poll adopts a ghost order 0 and
    sends the same useless cancel again."""
    clock, ctl, ex, venue = await _hedge_only(tmp_path)
    venue.active_extra.append({"market_index": 1, "client_order_index": 0, "order_index": 4242, "is_ask": False,
                               "price": "70000.0", "remaining_base_amount": "0.001", "initial_base_amount": "0.001",
                               "status": "open"})
    n0 = len(venue.sent)
    await ex.reconcile()
    cancels = [tx["cid"] for tx in venue.sent[n0:] if tx["kind"] == "cancel"]
    assert cancels == [4242], (f"the orphan (order_index 4242, no client index) was cancelled as {cancels}; the "
                               f"adapter now tracks ghost orders {sorted(ex.orders)}")


async def test_live_5_while_the_account_socket_is_down_a_rest_poll_is_ignored_once(tmp_path):
    """_adopt_rest_position lets REST win only on the second disagreeing poll in a row, because 'the WebSocket is
    faster than REST'. While the account socket is down there is no WebSocket data to be faster: REST is the only
    source, yet the first poll's position is thrown away and the stale socket value stays for another reconcile_s
    (60 s). Here the hedge position was closed while the socket was down (a reduce-only maker hedge filling, a
    liquidation): the controller keeps reading a hedge of -0.002 BTC that is gone."""
    clock, ctl, ex, venue = await _hedge_only(tmp_path)
    ex.handle_account_msg({"type": "update/account_all",
                           "positions": {"1": {"market_id": 1, "position": "0.002", "sign": -1,
                                               "liquidation_price": "90000"}}})
    assert ex.pos_units("BTC") == pytest.approx(-0.002)
    ex._ws_connected = False                       # the account socket drops (what _ws_loop's finally does)
    venue.positions["BTC"] = 0.0                   # ... and the hedge position closes meanwhile
    clock.advance(60.0)
    await ex.reconcile()
    assert ex.pos_units("BTC") == pytest.approx(0.0), (
        "with the account socket down, the REST poll said the hedge is flat and the adapter kept "
        f"{ex.pos_units('BTC'):+.4f} BTC for another poll")


async def test_live_6_a_hedge_filled_in_two_trades_books_the_legging_cost_of_one(tmp_path):
    """A hedge that matches two resting orders (two makers at the touch, or two levels) is ONE transaction and two
    trades, and Lighter sends both in one account_all message together with the position they leave. The adapter sets
    the position first (the whole 0.002), then calls on_fill once per trade. On the first callback the controller's
    _true_up_pieces sees the pair already flat and drops the primary's unhedged piece, so the second trade finds
    nothing to match: its legging cost is never booked and the tuner's cost sample covers half the hedge. Paper fills
    an IOC as one Fill, so a paper run never splits a hedge like this."""
    clock = Clock()
    cfg = make_cfg(tmp_path, profile="default")
    ctl, txf, hlf, tx_ex, _ = build_pair(tmp_path, clock, cfg, hedge_specs=LIGHTER_SPECS)
    ex, venue = await lighter_hedge(ctl, hlf, clock, cfg)
    f = Fill("BTC", False, 80000.0, 0.002, clock(), 1, fee_usd=0.0, maker=True, mid=80000.05)
    tx_ex.book.apply(f)                                   # as paper does: the position, then the callback
    ctl.on_fill(ctl.tx, f)
    assert sum(p.units for p in ctl.pieces["BTC"]) == pytest.approx(0.002)
    b = ctl.basis.ema.get("BTC", 0.0)
    want = 0.002 * (80000.0 / (1 + b / 1e4) - 80091.0)    # the legging cost of the whole 0.002 sold at 80091
    m1 = venue.account_msg("BTC", True, 80091.0, 0.001, False, 77)
    m2 = venue.account_msg("BTC", True, 80091.0, 0.001, False, 77)
    m1["positions"] = m2["positions"]                     # one message: both trades and the position after both
    m1["trades"] = {"1": m1["trades"]["1"] + m2["trades"]["1"]}
    ex.handle_account_msg(m1)
    assert ex.pos_units("BTC") == pytest.approx(-0.002) and ctl.ledger.hl_volume == pytest.approx(0.002 * 80091.0)
    assert ctl.ledger.legging_cost == pytest.approx(want, rel=1e-6), (
        f"legging cost booked {ctl.ledger.legging_cost:.4f} for a hedge of 0.002 BTC whose cost is {want:.4f}: the "
        "second trade of the same hedge found its piece already dropped")


async def test_live_7_after_error_52002_a_naked_hedge_is_never_reduced(tmp_path):
    """Error 52002 (Standard trading limit reached) sets LighterExchange.fatal. The adapter's own contract (module
    docstring): it "halts quoting (reduce-only exits stay possible)". But healthy() returns False while fatal is set,
    and nothing ever clears fatal, so the controller marks the hedge venue DOWN for the rest of the process: _hedge
    returns at once, and the legging guard will not unwind on a leg that is down. Here the pair was hedged, then the
    primary's resting exit filled: the hedge leg is now 0.002 BTC short and naked, and the reduce-only buy that the
    venue would take is never sent (after outage.flatten_after_min the outage rule then flattens the primary and
    leaves this leg open for good). Paper never sets fatal."""
    clock = Clock()
    cfg = make_cfg(tmp_path, profile="default")
    ctl, txf, hlf, tx_ex, _ = build_pair(tmp_path, clock, cfg, hedge_specs=LIGHTER_SPECS)
    ex, venue = await lighter_hedge(ctl, hlf, clock, cfg)
    ctl.hl.paper = False                                  # as dn_app builds a testnet/live leg
    tx_ex.book.apply(Fill("BTC", False, 80000.0, 0.002, clock(), 1, fee_usd=0.0, maker=True, mid=80000.05))
    venue.positions["BTC"] = -0.002
    ex.handle_account_msg({"type": "update/account_all", "positions": {"1": {
        "market_id": 1, "position": "0.002", "sign": -1, "liquidation_price": "95000"}}})
    ctl.plans["BTC"] = MarketPlan(1, 160.0, 0.002, clock())
    await safety(ctl, clock, txf, hlf)
    assert abs(ctl.naked_usd("BTC")) < 1.0 and ctl.venue_up(ctl.hl)          # hedged, both venues up
    ex.fatal = "Standard trading limit reached (52002)"   # what _send_locked sets on that answer
    tx_ex.book.apply(Fill("BTC", True, 80000.0, 0.002, clock(), 2, fee_usd=0.0, maker=True, mid=80000.05))
    ctl.plans["BTC"] = MarketPlan(0, 0.0, 0.0, clock())   # the primary's exit filled: it is flat
    n0 = len(venue.sent)
    for _ in range(160):                                  # 40 s: past maker_wait_s and legging.max_s
        await safety(ctl, clock, txf, hlf)
    buys = [tx for tx in venue.sent[n0:] if tx["kind"] == "create" and not tx["is_ask"] and tx["reduce_only"]]
    assert buys, (f"the hedge leg is {ex.pos_units('BTC'):+.4f} BTC with the primary flat (naked "
                  f"${ctl.naked_usd('BTC'):.0f}) and no reduce-only order was sent in 40 s: hedge venue down="
                  f"{not ctl.venue_up(ctl.hl)} because healthy() is False while `fatal` is set")


async def test_live_8_one_failed_rest_poll_marks_the_hedge_venue_down(tmp_path):
    """healthy() needs a REST account read within 120 s, and the poll loop reads every limits.reconcile_s (60 s by
    default) after the previous reconcile ends. So ONE failed poll (a REST timeout, a 5xx, or NoBudget while the
    limiter sits out a 429's 60 s block) is enough: the next success lands after 120 s plus its own run time, and
    in between the controller marks the hedge venue down while its account socket is live and current (no new hedge,
    entries blocked, the legging guard may cut the primary, venue_down/venue_up journalled). The adapter's own
    rule for positions waits for two disagreeing polls before it trusts REST over the socket; health does not.
    13 Dec fix (live-6, lead's decision: retry a failed poll after a short backoff): the test called reconcile() once
    and then jumped a whole reconcile_s ahead, i.e. it encoded the old loop's timing, which is what the fix changes.
    It now drives _poll_loop itself on the test's clock (the loop's sleep is injectable) and checks healthy() at
    every wake of the loop for three reconcile_s; the assertion is the same."""
    clock, ctl, ex, venue = await _hedge_only(tmp_path)
    ctl.hl.paper = False
    every = float(ex.cfg["limits"]["reconcile_s"])
    real = venue.get
    fail = [1]                                        # the next account read(s) to time out

    async def fails(path, *a, **kw):
        if path == "/api/v1/account" and fail[0] > 0:
            fail[0] -= 1
            raise TimeoutError("REST read timed out")
        return await real(path, *a, **kw)
    venue.get = fails
    t0, down = clock(), []

    async def sleep(s):                               # the poll loop's own sleep, on the test's clock
        clock.advance(s)
        if not ex.healthy():
            down.append(round(clock() - t0, 1))
        if clock() - t0 >= 3 * every:
            ex._stop = True
    ex._sleep = sleep
    await ex._poll_loop()                             # poll 1 (at reconcile_s) fails; the loop logs it and goes on
    assert fail == [0] and ex._ws_connected
    assert not down, (f"one failed REST poll and the account socket live, yet healthy() was False at "
                      f"{down[:3]} s (last REST read >= 120 s old): the hedge venue reads as down")
