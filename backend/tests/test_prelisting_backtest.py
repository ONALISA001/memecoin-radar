"""Pre-listing backtest: the screen re-run at past times, entries, exits and costs."""
import datetime as dt
from dataclasses import replace

from app.database import SessionLocal
from app.main import ensure_schema_and_demo_user
from app.models import PriceSnapshot, Token, TokenRiskCheck, TrendScore
from app.paper import prelisting_backtest as PB

ensure_schema_and_demo_user()
H, DAY = 3600, 86400
T0 = 1_800_000_000 - (1_800_000_000 % DAY)
SAFE = {"verified": True, "mint_authority": False, "freeze_authority": False, "token_extensions": [],
        "transfer_fee_bps": 0, "exit_sell_route": True, "exit_round_trip_loss_pct": 2.0, "top10_wallet_pct": 12.0}
P = replace(PB.Params(), step_h=6.0)


def card(**kw):
    c = {"mcap": 40e6, "liquidity": 2e6, "volume_24h": 3e6, "holders": 15000, "age_hours": 60 * 24,
         "buy_share": 0.55, "price_change_h24": 5.0, "price_change_h1": 0.5, "risk": 20}
    c.update(kw)
    return c


def world(prices, cards=None, facts=SAFE, verdict=None, days=10):
    h = PB.History()
    h.cards[1] = cards or [(T0 + i * H, card()) for i in range(0, days * 24)]
    h.prices[1] = prices
    h.facts[1] = [(T0 - DAY, facts)] if facts else []
    h.verdicts[1] = [(T0 - DAY, verdict)] if verdict else []
    h.symbols[1] = "LIST"
    return h


def path(fn, days=10):
    return [(T0 + i * 300, fn(i * 300)) for i in range(days * 288)]


def test_screen_needs_every_gate():
    h = world(path(lambda s: 1.0))
    assert [c["tid"] for c in PB.screen_at(h, T0 + DAY, P)] == [1]
    assert PB.screen_at(world(path(lambda s: 1.0), facts=None), T0 + DAY, P) == []          # unchecked contract
    assert PB.screen_at(world(path(lambda s: 1.0), verdict="RUG_RISK"), T0 + DAY, P) == []  # bad verdict
    young = [(T0 + i * H, card(age_hours=3 * 24)) for i in range(240)]
    assert PB.screen_at(world(path(lambda s: 1.0), cards=young), T0 + DAY, P) == []         # too young
    # stale snapshot: nothing in the last 3 hours
    assert PB.screen_at(world(path(lambda s: 1.0), cards=[(T0, card())]), T0 + DAY, P) == []


def test_contract_check_must_exist_before_the_trade():
    h = world(path(lambda s: 1.0))
    h.facts[1] = [(T0 + 2 * DAY, SAFE)]            # checked two days in: not usable before then
    assert PB.screen_at(h, T0 + DAY, P) == []
    assert PB.screen_at(h, T0 + 3 * DAY, P)


def test_trailing_stop_locks_a_rally_and_costs_are_paid():
    # doubles over 3 days, then gives half back
    def px(s):
        d = s / DAY
        return 1.0 + d / 3 if d <= 3 else max(0.5, 2.0 - (d - 3) * 0.5)
    r = PB.simulate(world(path(px)), T0 + 6 * H, T0 + 9 * DAY, 10_000, P)
    t = r["trade_list"][0]
    assert t["reason"] == "TRAILING_STOP"
    assert 30 < t["pnl_pct"] < 60                    # sold ~25% under the high, after costs
    assert r["return_pct"] > 0


def test_stop_loss_and_flat_trade_loses_only_costs():
    r = PB.simulate(world(path(lambda s: 1.0 - s / DAY * 0.2)), T0 + 6 * H, T0 + 9 * DAY, 10_000,
                    replace(P, exit_on_screen_fail=False, cooldown_h=1000))
    assert r["trade_list"][0]["reason"] == "STOP_LOSS"
    assert r["trade_list"][0]["pnl_pct"] < -25
    flat = PB.simulate(world(path(lambda s: 1.0)), T0 + 6 * H, T0 + 9 * DAY, 10_000,
                       replace(P, max_hold_days=2, cooldown_h=1000))
    t = flat["trade_list"][0]
    assert t["reason"] == "MAX_HOLD" and -6 < t["pnl_pct"] < 0     # round-trip costs only


def test_leaves_when_the_coin_fails_the_screen_and_skips_chasers():
    cards = [(T0 + i * H, card(liquidity=2e6 if i < 48 else 50e3)) for i in range(240)]
    r = PB.simulate(world(path(lambda s: 1.0), cards=cards), T0 + 6 * H, T0 + 9 * DAY, 10_000, P)
    assert r["trade_list"][0]["reason"] == "LEFT_SCREEN"
    hot = [(T0 + i * H, card(price_change_h24=120.0)) for i in range(240)]
    assert PB.simulate(world(path(lambda s: 1.0), cards=hot), T0 + 6 * H, T0 + 9 * DAY, 10_000, P)["trades"] == 0
    low = PB.simulate(world(path(lambda s: 1.0)), T0 + 6 * H, T0 + 9 * DAY, 10_000, replace(P, min_score=99))
    assert low["trades"] == 0


def test_load_reads_point_in_time_history_from_the_database():
    with SessionLocal() as db:
        tok = Token(chain="solana", address="PreListBacktestMint", symbol="PLB", name="plb")
        db.add(tok); db.flush()
        for i in range(0, 3 * 24):
            ts = T0 + i * H
            db.add(TrendScore(token_id=tok.id, ts=ts, risk=20, kind="live",
                              components_json={"summary": card()}))
            db.add(PriceSnapshot(token_id=tok.id, ts=ts, price_usd=1.0 + i * 0.001))
        db.add(TokenRiskCheck(token_id=tok.id, ok=True, mint_authority=None, freeze_authority=None,
                              token_2022=False, top10_wallet_pct=12.0, exit_sell_route=True,
                              exit_round_trip_loss_pct=2.0,
                              checked_at=dt.datetime.fromtimestamp(T0 - DAY, dt.timezone.utc)))
        db.commit()
        tid = tok.id
    try:
        with SessionLocal() as db:
            h = PB.load(db, T0, T0 + 3 * DAY)
            assert tid in h.cards and h.cards[tid][0][1]["mcap"] == 40e6 and h.cards[tid][0][1]["risk"] == 20
            assert h.facts[tid][0][1]["verified"] and h.symbols[tid] == "PLB"
            out = PB.simulate(h, T0 + 6 * H, T0 + 3 * DAY, 10_000, P)
            assert any(t["token_id"] == tid for t in out["trade_list"])
    finally:
        with SessionLocal() as db:
            for m in (TrendScore, PriceSnapshot, TokenRiskCheck):
                db.query(m).filter(m.token_id == tid).delete()
            db.query(Token).filter(Token.id == tid).delete()
            db.commit()


def test_a_missing_snapshot_is_not_leaving_the_screen():
    # snapshots stop after day 1 (the app stopped refreshing the coin), prices continue
    cards = [(T0 + i * H, card()) for i in range(24)]
    r = PB.simulate(world(path(lambda s: 1.0), cards=cards), T0 + 6 * H, T0 + 9 * DAY, 10_000,
                    replace(P, max_hold_days=5))
    assert r["trade_list"][0]["reason"] == "MAX_HOLD"


class _Resp:
    def __init__(self, rows, status=200):
        self.rows, self.status_code = rows, status

    def raise_for_status(self):
        pass

    def json(self):
        return {"data": {"attributes": {"ohlcv_list": self.rows}}}


def test_fetch_hourly_pages_backwards_and_dedupes():
    end = T0 + 30 * DAY
    calls = []

    def get(url, params):
        calls.append(params["before_timestamp"])
        b = params["before_timestamp"]
        # newest first, like GeckoTerminal; 1000 per page, then a short last page
        n = 1000 if len(calls) == 1 else 300
        return _Resp([[b - k * H, 1, 1, 1, 1.0 + k * 0.001, 10] for k in range(n)])

    rows = PB.fetch_hourly("POOL", end - 50 * DAY, end, get=get, pause=0)
    assert len(calls) == 2 and calls[1] == end - 999 * H
    ts = [r[0] for r in rows]
    assert ts == sorted(ts) and len(ts) == len(set(ts))


def test_history_from_candles_scales_size_with_price():
    now = T0 + 10 * DAY
    rows = [[T0 + i * H, 1, 1, 1, 0.5 if i < 120 else 1.0, 1000.0] for i in range(240)]
    base = {1: card(mcap=40e6, liquidity=2e6, age_hours=60 * 24)}
    h = PB.history_from_candles(base, {1: rows}, {1: SAFE}, {}, {1: "LIST"}, now)
    early = h.cards[1][10][1]
    assert early["mcap"] == 20e6 and abs(early["liquidity"] - 2e6 * 0.5 ** 0.5) < 1
    assert abs(early["age_hours"] - (60 * 24 - (now - (T0 + 10 * H)) / 3600)) < 1e-6
    assert early["volume_24h"] == 11 * 1000.0 and early["buy_share"] is None
    jump = h.cards[1][120][1]
    assert abs(jump["price_change_h1"] - 100) < 1e-6
    assert h.facts[1][0][0] < h.cards[1][0][0]
    assert PB.hold_all_return(h, T0, now) == 100.0
    r = PB.simulate(h, T0 + 6 * H, now, 10_000, P)
    assert r["trades"] >= 1


def test_pullback_entry_waits_for_a_dip_and_a_bounce():
    pb = replace(P, pullback_pct=20.0, bounce_pct=5.0)
    # rises to 2.0 on day 2, falls to 1.4 by day 4, then recovers
    def px(s):
        d = s / DAY
        return 1.0 + d / 2 if d <= 2 else (2.0 - (d - 2) * 0.3 if d <= 4 else 1.4 + (d - 4) * 0.1)
    series = path(px)
    at = lambda d: T0 + int(d * DAY)  # noqa: E731
    assert not PB.pullback_ok(series, at(2), 2.0, pb)            # at the high
    assert not PB.pullback_ok(series, at(4), 1.4, pb)            # 30% off the high but still falling
    assert PB.pullback_ok(series, at(4.8), 1.48, pb)             # off the high and bouncing
    assert PB.pullback_ok(series, at(2), 2.0, P)                 # rule off by default
    r = PB.simulate(world(series), T0 + 6 * H, T0 + 9 * DAY, 10_000, replace(pb, exit_on_screen_fail=False))
    assert r["trade_list"][0]["entry_ts"] >= at(4)


def test_trend_filter_needs_history_and_price_above_average():
    tr = replace(P, trend_days=3.0)
    falling = path(lambda s: 2.0 - s / DAY * 0.1)
    rising = path(lambda s: 1.0 + s / DAY * 0.1)
    assert PB.trend_average(rising, T0 + 1 * DAY, 3.0) is None                 # not enough history yet
    assert PB.trend_ok(rising, T0 + 5 * DAY, 1.5, tr)                          # above its 3-day average
    assert not PB.trend_ok(falling, T0 + 5 * DAY, 1.5, tr)                     # below it
    assert PB.simulate(world(falling), T0 + 6 * H, T0 + 9 * DAY, 10_000, tr)["trades"] == 0
    up = PB.simulate(world(rising), T0 + 6 * H, T0 + 9 * DAY, 10_000, replace(tr, exit_on_screen_fail=False))
    assert up["trades"] >= 1 and up["trade_list"][0]["entry_ts"] >= T0 + int(2.4 * DAY)


def test_trend_exit_sells_when_the_price_drops_below_the_average():
    def px(s):
        d = s / DAY
        return 1.0 + d * 0.1 if d <= 5 else 1.5 - (d - 5) * 0.08
    r = PB.simulate(world(path(px)), T0 + 6 * H, T0 + 9 * DAY, 10_000,
                    replace(P, trend_days=3.0, trend_exit=True, stop_loss_pct=90.0, cooldown_h=1000))
    assert r["trade_list"][0]["reason"] == "TREND_BROKE"
