"""Hyperliquid adapter: signing against the official SDK's published test vectors, the price rule, and the order
lifecycle against a scripted transport (no network): fills counted once, unknown outcomes, gates, keys."""
import asyncio

import eth_account
import pytest
from eth_utils import to_hex

from lbot import config as core
from lbot.envs import EnvError
from lbot.hyperliquid import HL_ENVS, round_px
from lbot.hyperliquid_exchange import (HlCreds, HlExchange, action_hash, cloid_hex, load_hl_creds, order_wire,
                                       sign_l1_action)
from lbot.orders import Place, _mint
from lbot.strategies import dn_config as dncfg
from dn_fixtures import HL_SPECS, Clock, FakeFeed, make_cfg

KEY = "0x0123456789012345678901234567890123456789012345678901234567890123"   # the SDK's public test key


# ---------------------------------------------------------------- vectors from hyperliquid-python-sdk tests/signing_test.py

def test_phantom_agent_matches_production():
    action = {"type": "order", "orders": [order_wire(4, True, 1670.1, 0.0147, False, "Ioc", None)], "grouping": "na"}
    h = action_hash(action, None, 1677777606040, None)
    assert to_hex(h) == "0x0fcbeda5ae3c4950a548021552a4fea2226858c4453571bf3f24ba017eac2908"


def test_l1_action_signing_matches():
    w = eth_account.Account.from_key(KEY)
    action = {"type": "dummy", "num": 100000000000}            # float_to_int_for_hashing(1000)
    m = sign_l1_action(w, action, None, 0, None, True)
    assert m == {"r": "0x53749d5b30552aeb2fca34b530185976545bb22d0b3ce6f62e31be961a59298",
                 "s": "0x755c40ba9bf05223521753995abb2f73ab3229be8ec921f350cb447e384d8ed8", "v": 27}
    t = sign_l1_action(w, action, None, 0, None, False)
    assert t == {"r": "0x542af61ef1f429707e3c76c5293c80d01f74ef853e34b76efffcb57e574f9510",
                 "s": "0x17b8b32f086e8cdede991f1e2c529f5dd5297cbe8128500e00cbaf766204a613", "v": 28}


def test_order_signing_matches_with_and_without_cloid():
    w = eth_account.Account.from_key(KEY)
    plain = {"type": "order", "orders": [order_wire(1, True, 100, 100, False, "Gtc", None)], "grouping": "na"}
    assert sign_l1_action(w, plain, None, 0, None, True) == {
        "r": "0xd65369825a9df5d80099e513cce430311d7d26ddf477f5b3a33d2806b100d78e",
        "s": "0x2b54116ff64054968aa237c20ca9ff68000f977c93289157748a3162b6ea940e", "v": 28}
    assert sign_l1_action(w, plain, None, 0, None, False) == {
        "r": "0x82b2ba28e76b3d761093aaded1b1cdad4960b3af30212b343fb2e6cdfa4e3d54",
        "s": "0x6b53878fc99d26047f4d7e8c90eb98955a109f44209163f52d8dc4278cbbd9f5", "v": 27}
    cl = {"type": "order", "orders": [order_wire(1, True, 100, 100, False, "Gtc", cloid_hex(1))], "grouping": "na"}
    assert sign_l1_action(w, cl, None, 0, None, True) == {
        "r": "0x41ae18e8239a56cacbc5dad94d45d0b747e5da11ad564077fcac71277a946e3",
        "s": "0x3c61f667e747404fe7eea8f90ab0e76cc12ce60270438b2058324681a00116da", "v": 27}
    assert sign_l1_action(w, cl, None, 0, None, False) == {
        "r": "0xeba0664bed2676fc4e5a743bf89e5c7501aa6d870bdb9446e122c9466c5cd16d",
        "s": "0x7f3e74825c9114bc59086f1eebea2928c190fdfbfde144827cb02b85bbe90988", "v": 28}


def test_vault_flag_vector():
    w = eth_account.Account.from_key(KEY)
    action = {"type": "dummy", "num": 100000000000}
    sig = sign_l1_action(w, action, "0x1719884eb866cb12b2287399b15f7db5e7d775ea", 0, None, True)
    assert sig["r"] == "0x3c548db75e479f8012acf3000ca3a6b05606bc2ec0c29c50c515066a326239" and sig["v"] == 28


def test_price_rule_five_significant_figures():
    assert round_px(80427.37, 5, up=False) == 80427.0             # BTC: integer dollars
    assert round_px(2337.77, 4, up=False) == 2337.7               # ETH: one decimal
    assert round_px(2337.71, 4, up=True) == 2337.8
    assert round_px(101.1068, 2, up=False) == 101.10              # SOL: two decimals
    assert round_px(123456.7, 5, up=True) == 123457.0
    assert round_px(0.0123456, 0, up=False) == 0.012345           # 5 sig figs and <= 6 decimals


# ---------------------------------------------------------------- adapter against a scripted transport

class Script:
    def __init__(self):
        self.sent: list[tuple[str, dict]] = []
        self.order_resp = None
        self.raise_on_order = None
        self.state = {"assetPositions": [], "marginSummary": {"accountValue": "1000.0"}}
        self.open_orders = []
        self.order_status = {"status": "unknownOid"}

    async def __call__(self, path, body):
        self.sent.append((path, body))
        if path == "/info":
            t = body["type"]
            if t == "clearinghouseState":
                return self.state
            if t == "frontendOpenOrders":
                return self.open_orders
            if t == "orderStatus":
                return self.order_status
            raise AssertionError(t)
        a = body["action"]
        if a["type"] == "order":
            if self.raise_on_order:
                raise self.raise_on_order
            return self.order_resp
        return {"status": "ok", "response": {"type": a["type"]}}


@pytest.fixture
def clock():
    return Clock()


async def make_ex(clock, tmp_path, script=None, env="hl_testnet", live_ok=False, mode="testnet"):
    feed = FakeFeed(HL_SPECS, clock)
    for s, (b, a) in {"BTC": (80090.0, 80091.0), "ETH": (2402.6, 2402.7), "SOL": (100.11, 100.12)}.items():
        feed.set(s, b, a)
    script = script or Script()
    cfg = make_cfg(tmp_path, hedge_env="hl")
    cfg = dncfg.leg_cfg(cfg, "hedge")                   # what dn_app hands the adapter (venue leverage set)
    ex = HlExchange(env=HL_ENVS[env], creds=HlCreds(env, "0x" + "11" * 20, KEY), specs=HL_SPECS, feed=feed,
                    cfg=cfg, mode=mode, live_ok=live_ok, clock=clock, poster=script)
    ex.approver = lambda op: _mint(op, "cancel", clock())
    ex.halt_check = lambda: None
    await ex.start()
    return ex, script, feed


def hedge(clock, cid=7, size=0.005, px=80000.0, reduce_only=False):
    return _mint(Place("BTC", True, px, size, cid, tif="ioc", reduce_only=reduce_only, tag="hedge"), "hedge", clock())


async def test_real_money_env_refused_off_the_live_path(clock, tmp_path):
    with pytest.raises(EnvError):
        await make_ex(clock, tmp_path, env="hl", live_ok=False, mode="testnet")


async def test_ioc_fill_counts_once_response_then_stream(clock, tmp_path):
    ex, sc, _ = await make_ex(clock, tmp_path)
    sc.order_resp = {"status": "ok", "response": {"type": "order", "data": {"statuses": [
        {"filled": {"totalSz": "0.005", "avgPx": "80080", "oid": 555}}]}}}
    rep = await ex.submit([hedge(clock)])
    assert rep.results[0].ok and ex.pos_units("BTC") == pytest.approx(-0.005)   # counted at once (response)
    assert ex.order(7) is None
    body = sc.sent[-1][1]
    w = body["action"]["orders"][0]
    assert list(w) == ["a", "b", "p", "s", "r", "t", "c"] and w["t"] == {"limit": {"tif": "Ioc"}}
    assert w["c"] == cloid_hex(7) and body["expiresAfter"] == body["nonce"] + 5000
    fills = []
    ex.on_fill = fills.append
    ex.handle_ws({"channel": "userFills", "data": {"user": ex.account, "fills": [
        {"coin": "BTC", "px": "80080", "sz": "0.003", "side": "A", "oid": 555, "tid": 1, "fee": "0.1", "crossed": True},
        {"coin": "BTC", "px": "80079", "sz": "0.002", "side": "A", "oid": 555, "tid": 2, "fee": "0.07", "crossed": True}]}})
    assert ex.pos_units("BTC") == pytest.approx(-0.005)                          # not -0.010
    ex.handle_ws({"channel": "userFills", "data": {"fills": [
        {"coin": "BTC", "px": "80080", "sz": "0.003", "side": "A", "oid": 555, "tid": 1, "fee": "0.1"}]}})
    assert ex.pos_units("BTC") == pytest.approx(-0.005) and len(fills) == 2     # duplicate tid ignored
    assert fills[0].maker is False and fills[0].fee_usd == pytest.approx(0.1)


async def test_stream_before_response_is_not_double_counted(clock, tmp_path):
    ex, sc, _ = await make_ex(clock, tmp_path)
    ex.handle_ws({"channel": "userFills", "data": {"fills": [
        {"coin": "BTC", "px": "80080", "sz": "0.005", "side": "A", "oid": 556, "tid": 3, "fee": "0.1"}]}})
    sc.order_resp = {"status": "ok", "response": {"data": {"statuses": [
        {"filled": {"totalSz": "0.005", "avgPx": "80080", "oid": 556}}]}}}
    await ex.submit([hedge(clock, cid=8)])
    assert ex.pos_units("BTC") == pytest.approx(-0.005)


async def test_ioc_without_a_match_is_done_not_an_error(clock, tmp_path):
    ex, sc, _ = await make_ex(clock, tmp_path)
    sc.order_resp = {"status": "ok", "response": {"data": {"statuses": [
        {"error": "Order could not immediately match against any resting orders. asset=0"}]}}}
    rep = await ex.submit([hedge(clock)])
    assert rep.results[0].ok and rep.results[0].detail == "ioc-no-fill" and ex.pos_units("BTC") == 0


async def test_timeout_is_an_unknown_outcome_settled_after_expiry(clock, tmp_path):
    ex, sc, _ = await make_ex(clock, tmp_path)
    sc.raise_on_order = asyncio.TimeoutError()
    rep = await ex.submit([hedge(clock)])
    assert not rep.results[0].ok and "unknown-outcome" in rep.results[0].detail
    assert ex.unsettled("BTC") and ex.order(7).status == "unknown"
    await ex._reconcile()
    assert ex.unsettled("BTC")                             # not before the expiresAfter window has passed
    clock.advance(8)
    await ex._reconcile()
    assert not ex.unsettled("BTC") and ex.order(7) is None
    assert ("/info", {"type": "orderStatus", "user": ex.account, "oid": cloid_hex(7)}) in sc.sent


async def test_reconcile_adopts_the_venue_only_when_quiet(clock, tmp_path):
    ex, sc, _ = await make_ex(clock, tmp_path)
    sc.order_resp = {"status": "ok", "response": {"data": {"statuses": [
        {"filled": {"totalSz": "0.005", "avgPx": "80080", "oid": 557}}]}}}
    await ex.submit([hedge(clock)])
    sc.state = {"assetPositions": [{"position": {"coin": "BTC", "szi": "-0.005", "liquidationPx": "100000"}}],
                "marginSummary": {"accountValue": "999.5"}}
    await ex._reconcile()                                  # a response fill is still pending: keep the bot's view
    assert ex.pos_units("BTC") == pytest.approx(-0.005)
    ex.handle_ws({"channel": "userFills", "data": {"fills": [
        {"coin": "BTC", "px": "80080", "sz": "0.005", "side": "A", "oid": 557, "tid": 9, "fee": "0.1"}]}})
    clock.advance(5)
    await ex._reconcile()
    assert ex.pos_units("BTC") == pytest.approx(-0.005)
    assert ex.liq_distance_pct("BTC") == pytest.approx((100000 - 80090.5) / 80090.5 * 100)
    assert ex.equity() == pytest.approx(999.5)


async def test_stop_halt_refuses_a_hedge_at_send_time(clock, tmp_path):
    ex, sc, _ = await make_ex(clock, tmp_path)
    ex.halt_check = lambda: ("STOP file", False)
    rep = await ex.submit([hedge(clock)])
    assert rep.results[0].detail == "halted-before-send"
    ex.halt_check = lambda: ("killed from console", True)            # a kill still lets the hedge out
    sc.order_resp = {"status": "ok", "response": {"data": {"statuses": [{"resting": {"oid": 1}}]}}}
    rep = await ex.submit([hedge(clock, cid=9)])
    assert rep.results[0].ok


async def test_stale_approval_is_refused(clock, tmp_path):
    ex, sc, _ = await make_ex(clock, tmp_path)
    a = hedge(clock)
    clock.advance(3)
    rep = await ex.submit([a])
    assert rep.results[0].detail == "stale-approval"


async def test_unapproved_ops_are_refused(clock, tmp_path):
    ex, _, _ = await make_ex(clock, tmp_path)
    with pytest.raises(TypeError):
        await ex.submit([Place("BTC", True, 80000.0, 0.005, 1, tif="ioc", tag="hedge")])


def test_creds_loader_refuses_the_account_key_and_hides_the_agent_key(tmp_path):
    acct = eth_account.Account.from_key(KEY).address
    (tmp_path / ".env").write_text(f"HL_ENV=hl_testnet\nHL_ACCOUNT_ADDRESS={acct}\nHL_AGENT_PRIVATE_KEY={KEY}\n")
    with pytest.raises(core.ConfigError, match="API \\(agent\\) wallet"):
        load_hl_creds(tmp_path)
    (tmp_path / ".env").write_text(f"HL_ENV=hl_testnet\nHL_ACCOUNT_ADDRESS=0x{'22' * 20}\nHL_AGENT_PRIVATE_KEY={KEY}\n")
    c = load_hl_creds(tmp_path)
    assert KEY not in repr(c) and c.account == "0x" + "22" * 20
