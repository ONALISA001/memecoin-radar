"""Held coins the radar stopped pricing: rugged pools are booked as the loss they are."""
import asyncio
import time

import httpx
import pytest

from app.database import SessionLocal
from app.main import ensure_schema_and_demo_user
from app.models import DemoAccount, PaperPosition, PriceSnapshot, Token, User
from app.paper import config as PC
from app.paper import engine as PE
from app.paper import execution as X
from app.paper import pools as POOLS
from app.paper import winners as W
from app.providers import dexscreener as DX

ensure_schema_and_demo_user()


@pytest.fixture(autouse=True)
def _clean():
    POOLS.QUIET.clear()
    yield
    POOLS.QUIET.clear()


def _pool(price, liq, trades=5):
    return {"price": price, "liq": liq, "pc_h1": 0.0, "trades_h1": trades}


def _seen(tok, pool, now, since_s=900):
    """The pool looked like this on the check `since_s` ago and still does."""
    POOLS.QUIET.clear()
    for t in (now - since_s, now):
        POOLS.update({tok.address: tok.id}, {tok.address: pool}, t)


def _setup(db, tag, settings=None):
    usr = User(email=f"{tag}@t.dev", password_hash="x", api_token=tag)
    tok = Token(address=f"{tag}Mint", chain="solana", symbol=tag[:6].upper())
    db.add_all([usr, tok]); db.flush()
    acct = DemoAccount(user_id=usr.id, label="AI Paper Trader", starting_cash=10_000, cash=9_700,
                       peak_equity=10_000, settings_json=settings or {})
    db.add(acct); db.flush()
    return acct, tok


def _pos(db, acct, tok, entry_ts):
    p = PaperPosition(account_id=acct.id, token_id=tok.id, status="open", entry_ts=entry_ts, entry_price=1.0,
                      qty=297.0, size_usd=300.0, cost_usd=299.1, entry_fee=0.9, peak_price=1.2, trough_price=0.7,
                      stop_price=0.88, metrics_json={}, max_hold_secs=None, ai_confidence=70.0, risk_score=30.0)
    db.add(p); db.flush()
    return p


def _manage(db, acct, p, now):
    st = {"signals": 0, "approved": 0, "rejected": 0, "bought": 0, "sold": 0, "accounts": 1}
    closed = PE._manage_exit(db, acct, PC.merged_settings(acct.settings_json), p, now, {}, {}, st)
    db.flush()
    return closed


def test_default_is_six_hours():
    assert PC.DEFAULT_SETTINGS["no_price_exit_h"] == 6.0


def test_rugged_pool_is_a_total_loss_not_a_sale_at_the_old_price():
    now = int(time.time())
    with SessionLocal() as db:
        acct, tok = _setup(db, "pool-rug")
        p = _pos(db, acct, tok, now - 3600)
        db.add(PriceSnapshot(token_id=tok.id, ts=now - 1200, price_usd=3.0)); db.flush()   # "up 200%"
        try:
            cash0 = acct.cash
            _seen(tok, _pool(2.9, 0.0), now, since_s=300)
            assert not _manage(db, acct, p, now)                        # one blink isn't a rug
            _seen(tok, _pool(2.9, 0.0), now)
            assert _manage(db, acct, p, now)
            assert p.exit_reason == "DEAD_POOL" and p.pnl_pct < -99 and p.exit_price > 0
            assert acct.cash == cash0
            assert PE.EXIT_REASON_TEXT["DEAD_POOL"]
        finally:
            db.rollback()


def test_small_leftover_pool_pays_only_what_it_holds():
    now = int(time.time())
    with SessionLocal() as db:
        acct, tok = _setup(db, "pool-dust")
        p = _pos(db, acct, tok, now - 3600)
        try:
            cash0 = acct.cash
            _seen(tok, _pool(1.0, 200.0), now)
            assert _manage(db, acct, p, now)
            assert 0 < acct.cash - cash0 < 100                          # half of $200 is the money side
        finally:
            db.rollback()


def test_coin_still_trading_outside_the_radar_is_managed_at_its_live_price():
    now = int(time.time())
    with SessionLocal() as db:
        acct, tok = _setup(db, "pool-live")
        p = _pos(db, acct, tok, now - 3600)
        try:
            _seen(tok, _pool(1.1, 50_000.0), now)
            assert not _manage(db, acct, p, now) and p.status == "open"
            _seen(tok, _pool(0.5, 50_000.0), now)
            assert _manage(db, acct, p, now) and p.exit_reason == "STOP_LOSS"
            assert 0.45 < p.exit_price < 0.5
        finally:
            db.rollback()


def test_vanished_pool_waits_for_the_hours_setting():
    now = int(time.time())
    with SessionLocal() as db:
        acct, tok = _setup(db, "pool-gone")
        p = _pos(db, acct, tok, now - 48 * 3600)
        db.add(PriceSnapshot(token_id=tok.id, ts=now - 3600, price_usd=2.0)); db.flush()
        acct2, tok2 = _setup(db, "pool-goneoff", {"no_price_exit_h": 0})
        p2 = _pos(db, acct2, tok2, now - 100 * 3600)
        try:
            _seen(tok, None, now)
            assert not _manage(db, acct, p, now)
            later = now + 6 * 3600
            _seen(tok, None, later)
            assert _manage(db, acct, p, later) and p.exit_reason == "DEAD_POOL" and p.pnl_pct < -99
            _seen(tok2, None, now)
            assert not _manage(db, acct2, p2, now)
        finally:
            db.rollback()


def test_failed_or_stale_check_never_closes():
    now = int(time.time())
    with SessionLocal() as db:
        acct, tok = _setup(db, "pool-unknown")
        p = _pos(db, acct, tok, now - 100 * 3600)
        db.add(PriceSnapshot(token_id=tok.id, ts=now - 90 * 3600, price_usd=3.0)); db.flush()
        try:
            assert not _manage(db, acct, p, now)
            _seen(tok, _pool(3.0, 0.0), now - 3600)
            assert not _manage(db, acct, p, now)                        # reading is an hour old
            POOLS.update({tok.address: tok.id}, {}, now)                # lookup failed
            assert tok.id not in POOLS.QUIET and p.status == "open"
        finally:
            db.rollback()


def test_manual_close_of_a_rugged_coin_uses_the_pool_not_the_stored_price():
    now = int(time.time())
    with SessionLocal() as db:
        acct, tok = _setup(db, "pool-manual")
        p = _pos(db, acct, tok, now - 3600)
        try:
            _seen(tok, _pool(3.0, 0.0), now)
            PE.manual_close(db, acct, p.id, now, {tok.id: {"price": 3.0, "liq": 90_000}})
            assert p.exit_reason == "MANUAL" and p.pnl_pct < -99
        finally:
            db.rollback()


def test_winners_ignore_old_no_price_sales_but_learn_from_dead_pools():
    now = int(time.time())
    with SessionLocal() as db:
        acct, tok = _setup(db, "pool-winners")
        for reason, pct in (("NO_PRICE_EXIT", 250.0), ("DEAD_POOL", -100.0), ("TAKE_PROFIT", 30.0)):
            p = _pos(db, acct, tok, now - 7200)
            p.status, p.exit_ts, p.exit_reason, p.pnl_pct = "closed", now - 60, reason, pct
        db.flush()
        W._CACHE.clear()
        try:
            assert sorted(r for _, r in W.history(db, acct.user_id, now, 14)) == [-100.0, 30.0]
        finally:
            W._CACHE.clear(); db.rollback()


def test_held_coins_missing_from_the_tick_are_the_ones_checked():
    with SessionLocal() as db:
        acct, tok = _setup(db, "pool-held")
        _pos(db, acct, tok, 1)
        try:
            assert POOLS.held_without_price(db, set())[tok.address] == tok.id
            assert tok.address not in POOLS.held_without_price(db, {tok.address})
        finally:
            db.rollback()


def test_ordinary_sales_are_unchanged():
    cfg = PC.DEFAULT_SETTINGS["execution"]
    assert X.sell_fill(1.0, 300, 80_000, 5, cfg) == X.sell_fill(1.0, 300, 80_000, 5, cfg, pool_usd=80_000)


def test_fetch_pools_keeps_empty_pools_marks_missing_and_skips_failures(monkeypatch):
    async def fake(self, client, path):
        if "boom" in path:
            raise httpx.ConnectError("down")
        pair = lambda a, liq: {"baseToken": {"address": a}, "priceUsd": "2", "liquidity": {"usd": liq}}  # noqa: E731
        return [pair("rug", 0), pair("ok", 10), pair("ok", 9000)]
    monkeypatch.setattr(DX.DexscreenerProvider, "_get", fake)
    prov = DX.DexscreenerProvider()
    got = asyncio.run(prov.fetch_pools(["rug", "ok", "none"]))
    assert got["rug"]["liq"] == 0 and got["ok"]["liq"] == 9000 and got["none"] is None
    assert asyncio.run(prov.fetch_pools(["boom"])) == {}
    assert [POOLS.classify(got[k]) for k in ("rug", "ok", "none")] == ["dead", "live", "gone"]
