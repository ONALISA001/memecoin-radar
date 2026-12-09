"""Liquidation Hunter research module: maths, pricing, parsing and the report.
No network."""
import json
import math

from app.research.liqhunter import feeds, hawkes, model, polymarket as pm, report
from app.research.liqhunter.hawkes import HawkesParams


# ---------- Hawkes ----------
def test_intensity_matches_formula():
    prm = HawkesParams(nu=0.1, K=0.3, c=1.0, p=1.5)
    lam = hawkes.Intensity(prm)
    for t in (0.0, 2.0, 5.0):
        lam.add(t)
    t = 10.0
    want = 0.1 + sum(0.3 / (1.0 + t - ti) ** 1.5 for ti in (0.0, 2.0, 5.0))
    assert math.isclose(lam.intensity(t), want, rel_tol=1e-12)
    assert lam.count_since(4.0) == 1


def test_kernel_integral_matches_numeric():
    prm = HawkesParams(K=0.4, c=0.5, p=1.7)
    n, T = 200_000, 30.0
    h = T / n
    numeric = sum(hawkes.kernel((i + 0.5) * h, prm) for i in range(n)) * h
    assert math.isclose(hawkes.kernel_integral(T, prm), numeric, rel_tol=1e-6)


def test_branching_ratio():
    assert math.isclose(HawkesParams(K=0.25, c=1.0, p=1.3).branching, 0.25 / 0.3)


def test_fit_prefers_true_params_over_poisson():
    true = HawkesParams(nu=0.02, K=0.3, c=1.0, p=1.6)   # branching 0.5
    times = hawkes.simulate(true, 20_000, seed=3)
    assert len(times) > 300
    T = 20_000
    fit, ll = hawkes.fit_grid(times, T)
    poisson = hawkes.log_likelihood(times, T, HawkesParams(nu=len(times) / T, K=1e-9))
    assert ll > poisson + 20            # clustering is detected
    assert 0.25 < fit.branching < 0.9   # and roughly the right amount of it


# ---------- pricing ----------
def test_microprice_and_tilt():
    assert model.microprice(100, 101, 1, 1) == 100.5
    assert model.microprice(100, 101, 9, 1) == 100.9        # heavy bid pulls it to the ask
    assert model.micro_tilt(100, 101, 1, 9) < 0              # thin bids -> negative
    assert math.isclose(model.micro_tilt(100, 101, 1, 0), 1.0)


def test_p_up_symmetry_and_twap_tail():
    assert math.isclose(model.p_up(100, 100, 200, 1e-4), 0.5)
    assert model.p_up(100, 100.2, 200, 1e-4) > 0.5
    assert model.p_up(100, 99.8, 200, 1e-4) < 0.5
    # in the final minute, an average already well above the ref locks in Up
    assert model.p_up(100, 100.0, 5, 1e-4, known_avg=100.5) > 0.99
    # more time left = less certain
    assert model.p_up(100, 100.1, 250, 1e-4) < model.p_up(100, 100.1, 80, 1e-4)


def test_direction_and_drift():
    # longs liquidated + thin bids = down
    s = model.direction_score(tilt=-0.8, long_liq=900_000, short_liq=100_000)
    assert s < -0.5
    assert model.drift_px(s, 100, 1e-4, 120) < 0
    assert model.drift_px(s, 100, 1e-4, 120, k=0) == 0


def test_fee_and_book_walk():
    assert math.isclose(model.taker_fee_per_share(0.5, 0.05), 0.0125)
    asks = [(0.55, 50), (0.52, 100)]          # unsorted on purpose
    f = model.walk_asks(asks, budget=60, fee_rate=0.05)
    assert f.levels == 2
    assert math.isclose(f.cost + f.fee, 60, rel_tol=1e-9)
    assert 0.52 < f.avg_price < 0.55
    small = model.walk_asks(asks, budget=10, fee_rate=0.0)
    assert small.levels == 1 and math.isclose(small.avg_price, 0.52)


def test_decide_needs_edge_after_fees():
    up = [(0.50, 1000)]
    down = [(0.52, 1000)]
    # 0.53 vs 0.50 + fee 0.0125 = 0.5125 -> edge 0.0175 < 0.03
    assert model.decide(0.53, up, down, 100, 0.05).side is None
    d = model.decide(0.60, up, down, 100, 0.05)
    assert d.side == "up" and d.edge > 0.08
    d = model.decide(0.30, up, down, 100, 0.05)
    assert d.side == "down"


def test_settle():
    f = model.Fill(shares=100, cost=50, fee=1.25, levels=1)
    assert math.isclose(model.settle(f, True), 48.75)
    assert math.isclose(model.settle(f, False), -51.25)


def test_realized_sigma():
    # log returns alternate +0.001 / -0.001
    prices = [100 * math.exp(0.001 * (i % 2)) for i in range(100)]
    assert 0.0009 < model.realized_sigma(prices) < 0.0011
    assert model.realized_sigma([100, 101]) == 2e-5          # too short -> floor


# ---------- parsing ----------
def test_parse_feeds():
    assets = {"BTCUSDT": "btc"}
    liq = feeds.parse_binance({"stream": "btcusdt@forceOrder", "data": {"e": "forceOrder", "o": {
        "s": "BTCUSDT", "S": "SELL", "q": "0.5", "z": "0.5", "ap": "60000", "p": "59900", "T": 1000}}}, assets)
    assert liq.long_liq and liq.usd == 30000 and liq.t == 1.0
    top = feeds.parse_binance({"stream": "btcusdt@depth5@100ms",
                               "data": {"e": "depthUpdate", "T": 5000,
                                        "b": [["1", "2"], ["0.9", "7"]],
                                        "a": [["3", "4"], ["3.1", "7"]]}}, assets)
    assert (top.bid, top.bid_qty, top.ask, top.ask_qty) == (1, 2, 3, 4)
    by = feeds.parse_bybit({"topic": "allLiquidation.BTCUSDT", "data": [
        {"T": 2000, "s": "BTCUSDT", "S": "Sell", "v": "2", "p": "50000"}]}, assets)
    assert len(by) == 1 and not by[0].long_liq and by[0].usd == 100000
    ok = feeds.parse_okx({"arg": {"channel": "liquidation-orders", "instType": "SWAP"}, "data": [
        {"instId": "BTC-USDT-SWAP", "details": [
            {"posSide": "short", "side": "buy", "sz": "100", "bkPx": "50000", "ts": "3000"},
            {"posSide": "net", "side": "sell", "sz": "10", "bkPx": "50000", "ts": "3001"}]},
        {"instId": "BTC-USD-SWAP", "details": [
            {"posSide": "long", "side": "sell", "sz": "1", "bkPx": "1", "ts": "1"}]}]}, assets)
    assert [(x.long_liq, x.usd, x.venue) for x in ok] == [(False, 50000.0, "okx"), (True, 5000.0, "okx")]


def _event(closed=False, prices='["0.5", "0.5"]'):
    return {"markets": [{"slug": "btc-updown-5m-300", "outcomes": '["Up", "Down"]',
                         "clobTokenIds": '["111", "222"]', "feesEnabled": True,
                         "feeSchedule": {"rate": 0.05}, "closed": closed,
                         "resolutionStatus": "resolved" if closed else "active",
                         "outcomePrices": prices}]}


def test_parse_polymarket():
    m = pm.parse_market("btc", 300, _event())
    assert (m.up_token, m.down_token, m.fee_rate, m.end) == ("111", "222", 0.05, 600)
    assert pm.parse_resolution(_event()) is None
    assert pm.parse_resolution(_event(True, '["0", "1"]')) == "down"
    bids, asks = pm.parse_book({"bids": [{"price": "0.1", "size": "5"}, {"price": "0.3", "size": "1"}],
                                "asks": [{"price": "0.9", "size": "5"}, {"price": "0.4", "size": "1"}]})
    assert bids[0] == (0.3, 1.0) and asks[0] == (0.4, 1.0)


# ---------- report ----------
def test_report_summary(tmp_path):
    rows = [{"type": "start", "ts": 0}]
    for i in range(30):
        rows.append({"type": "liq", "asset": "btc", "venue": "bybit", "long": True,
                     "usd": 50_000, "t": i * 7.0, "ts": i})
    rows += [
        {"type": "calib", "slug": "s1", "pm_up_mid": 0.7, "p_base": 0.6, "ts": 100},
        {"type": "settle", "book": "strategy", "slug": "s1", "side": "up", "outcome": "up",
         "pnl": 40.0, "staked": 60.0, "ts": 400},
        {"type": "settle", "book": "control", "slug": "s1", "side": "down", "outcome": "up",
         "pnl": -30.0, "staked": 30.0, "ts": 400},
        {"type": "resolve", "slug": "s1", "outcome": "up", "ts": 400},
        {"type": "end", "ts": 3600},
    ]
    p = tmp_path / "run.jsonl"
    p.write_text("\n".join(json.dumps(r) for r in rows) + "\n{broken", encoding="utf-8")
    s = report.summarize(report.load(p))
    assert s["strategy"]["pnl"] == 40.0 and s["strategy"]["win_rate"] == 1.0
    assert s["control_no_signal"]["pnl"] == -30.0
    assert math.isclose(s["calibration"]["brier_market"], 0.09)
    assert s["liquidations"]["btc"]["used"] == 30 and "btc" in s["hawkes_refit"]
    assert "STRATEGY" in report.render(s)
