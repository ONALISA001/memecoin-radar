"""Trend paper accounts: the rule, the fills, once-a-day trading, and bad or missing price data."""
import asyncio

import httpx
import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from app.models import Base, TrendAccount, TrendEquity, TrendTrade
from app.paper import trend as T

TODAY = 20_000 * T.DAY
NOW = TODAY + 3600
UP = [100.0 + i for i in range(500)]
DOWN = [1000.0 - i for i in range(500)]
N = len(T.COINS)


@pytest.fixture
def make_db(tmp_path):
    eng = create_engine(f"sqlite:///{tmp_path / 't.db'}")
    Base.metadata.create_all(eng)
    yield sessionmaker(bind=eng)
    eng.dispose()


def data(closes, day=TODAY - T.DAY, price=None, coins=T.COINS):
    return {c: {"day": day, "closes": closes, "price": price or closes[-1]} for c in coins}


def rows(closes, live, today=TODAY):
    n = len(closes)
    return [(today - (n - i) * T.DAY, c) for i, c in enumerate(closes)] + [(today, live)]


def account(db, key):
    return db.execute(select(TrendAccount).where(TrendAccount.key == key)).scalar_one()


def test_thirteen_coins_and_the_original_pair_is_untouched():
    assert set(T.COINS) == set("BTC ETH AVAX SOL ADA ONDO XRP XLM QNT ZBCN HBAR HYPE FET".split()) and N == 13
    assert {k: c for k, _, c, _ in T.ACCOUNTS}["trend"] == ("BTC", "ETH")


def test_rule_is_fully_in_when_rising_and_out_when_falling():
    assert T.target(UP) == 1.0
    assert T.target(DOWN) == 0.0


def test_breakout_remembers_it_is_in_until_the_lower_exit():
    flat = [100.0] * 60
    assert T._breakout(flat + [110.0] + [105.0] * 5, 20, 10)          # no new high, still in
    assert not T._breakout(flat + [110.0] + [105.0] * 15 + [90.0], 20, 10)


def test_costs_are_taken_on_both_sides():
    s = {"cash": 5000.0, "qty": 0.0}
    T.rebalance(s, 1.0, 100.0)
    assert s["cash"] == 0 and s["qty"] == pytest.approx(49.9)
    T.rebalance(s, 0.0, 100.0)
    assert s["qty"] == 0 and s["cash"] == pytest.approx(4990 * 0.998)


def test_small_gaps_are_left_alone_but_a_full_exit_is_not():
    s = {"cash": 5000.0, "qty": 50.0}
    assert T.rebalance(s, 0.52, 100.0) is None
    tiny = {"cash": 9900.0, "qty": 1.0}
    assert T.rebalance(tiny, 0.0, 100.0)["side"] == "SELL" and tiny["qty"] == 0


def test_never_borrows():
    s = {"cash": 100.0, "qty": 1.0}
    for want, price in ((1.0, 50.0), (3 / 7, 80.0), (6 / 7, 20.0), (0.0, 5.0), (1.0, 7.0)):
        T.rebalance(s, want, price)
        assert s["cash"] >= -1e-9 and s["qty"] >= 0


def test_downtrend_stays_in_cash_while_hold_buys(make_db):
    with make_db() as db:
        out = T.step(db, data(DOWN), NOW)["equity"]
        assert out["trend"] == 10_000 and out["hold"] == pytest.approx(9980)
        thin = 10_000 / N * 0.005 + 10_000 / N * 12 * 0.002             # ZBCN costs more to trade
        assert out["trend13"] == pytest.approx(10_000) and out["hold13"] == pytest.approx(10_000 - thin, abs=0.01)
        v = T.view(db, NOW)["accounts"]
        assert [a["key"] for a in v] == ["trend", "hold", "trend13", "hold13"]
        assert [len(a["trades"]) for a in v] == [0, 2, 0, 13]


def test_trades_once_per_finished_day(make_db):
    with make_db() as db:
        assert T.step(db, data(UP), NOW)["trades"] == 2 * (2 + N)
        assert T.step(db, data(DOWN), NOW + 600)["trades"] == 0                   # same day: no second decision
        assert T.step(db, data(DOWN, day=TODAY), NOW + T.DAY)["trades"] == 2 + N  # next day: the rule sells all
        assert len(db.execute(select(TrendTrade)).scalars().all()) == 3 * (2 + N)
        assert len(db.execute(select(TrendEquity)).scalars().all()) == 8          # one row per account and day
        assert all(s["qty"] == 0 for s in account(db, "trend13").sleeves_json.values())


def test_a_missing_coin_waits_while_the_others_trade(make_db):
    others = [c for c in T.COINS if c != "QNT"]
    with make_db() as db:
        T.step(db, data(UP, coins=others), NOW)
        a = account(db, "trend13")
        assert a.sleeves_json["QNT"]["qty"] == 0 and a.sleeves_json["BTC"]["qty"] > 0
        T.step(db, data(UP), NOW + 600)                                           # price is back: it trades, once
        assert account(db, "trend13").sleeves_json["QNT"]["qty"] > 0
        assert len([t for t in db.execute(select(TrendTrade)).scalars() if t.coin == "BTC"]) == 4


def test_a_coin_that_vanishes_is_worth_nothing_not_its_old_price(make_db):
    others = [c for c in T.COINS if c != "ZBCN"]
    with make_db() as db:
        before = T.step(db, data(UP), NOW)["equity"]["hold13"]
        soon = T.step(db, data(UP, coins=others), NOW + T.DAY)["equity"]["hold13"]
        later = T.step(db, data(UP, coins=others), NOW + 4 * T.DAY)["equity"]["hold13"]
        assert soon == before and later == pytest.approx(before - 10_000 / N * 0.995, abs=0.02)
        z = next(c for c in T.view(db)["accounts"][3]["coins"] if c["coin"] == "ZBCN")
        assert z["stale"] and z["value"] == 0


def test_prices_that_are_stale_gapped_or_absurd_are_refused():
    good = rows(UP, 600.0)
    assert T._split(good, NOW)["closes"] == UP
    for bad in (good[:-1], good[:200] + good[201:], rows(UP[:50], 150.0), rows(UP[:-1] + [0.0], 1.0), rows(UP, 0.0)):
        with pytest.raises(ValueError):
            T._split(bad, NOW)


def _transport(hl=600.0, binance=600.0, kucoin=600.0):
    """Each source answers with this live price, or fails when None."""
    def handle(req):
        host = req.url.host
        live = hl if "hyperliquid" in host else binance if "binance" in host else kucoin
        if live is None:
            return httpx.Response(500)
        kl = rows(UP, live)
        if "hyperliquid" in host:
            return httpx.Response(200, json=[{"t": t * 1000, "c": str(c)} for t, c in kl])
        if "binance" in host:
            return httpx.Response(200, json=[[t * 1000, "0", "0", "0", str(c)] for t, c in kl])
        return httpx.Response(200, json={"data": [[str(t), "0", str(c)] for t, c in reversed(kl)]})
    return httpx.MockTransport(handle)


def test_falls_back_to_the_other_price_sources(make_db):
    out = asyncio.run(T.run_once(make_db, NOW, _transport(hl=None, binance=None)))
    assert out["trades"] == 2 * (2 + N) and T.STATUS["ok"] and not T.STATUS["missing"]


def test_a_bad_tick_is_ignored_but_a_real_crash_counts():
    def price(**kw):
        got, missing = asyncio.run(T.fetch(NOW, _transport(**kw)))
        return got["BTC"]["price"] if "BTC" in got else missing["BTC"]
    assert price(hl=5.0) == 600.0                                  # only one source says -99%
    assert price(hl=100.0, binance=102.0) == 100.0                 # two agree on -83%
    assert "jumped" in price(hl=5.0, binance=None, kucoin=None)    # nobody to confirm it


def test_no_prices_means_no_trades_and_no_crash(make_db):
    out = asyncio.run(T.run_once(make_db, NOW, _transport(None, None, None)))
    assert "error" in out and T.STATUS["ok"] is False and len(T.STATUS["missing"]) == N
    with make_db() as db:
        assert db.execute(select(TrendAccount)).first() is None and T.view(db)["accounts"] == []


def test_page_endpoint_answers():
    from fastapi.testclient import TestClient
    from app.database import engine
    from app.main import app, ensure_schema_and_demo_user
    Base.metadata.create_all(engine)
    ensure_schema_and_demo_user()
    c = TestClient(app)
    tok = c.post("/api/auth/demo").json()["token"]
    r = c.get("/api/paper/trend", headers={"Authorization": f"Bearer {tok}"})
    assert r.status_code == 200 and "accounts" in r.json()
