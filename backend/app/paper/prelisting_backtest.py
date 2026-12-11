"""Backtest of a pre-listing strategy: buy coins the pre-listing screen ranks highly, hold
for days, exit on a stop, a trailing stop, a time limit, or when the coin drops out of the
screen.

The screen is the live one (services/prelisting.py), re-run as of each rebalance time
using only what was known then:
  * the coin's latest score snapshot at or before t (market cap, liquidity, age, holders,
    buy share, volume, red-flag inputs)
  * its latest contract check at or before t (mint, freeze, extensions, top-10 wallets,
    sellability)
  * its latest verdict at or before t
Prices for entries, exits and stops are the 5-minute price snapshots. Fills use the
paper trader's cost model (fee, slippage that grows with size vs liquidity, half-spread).

Not modelled: exchange listings themselves (not tracked anywhere), and coins whose price
history stops (counted as data gaps and closed at their last price).

`simulate()` is pure (no database), so the strategy logic is unit-tested directly;
`load()` reads the history and `run()` ties them together.
"""
from __future__ import annotations

import bisect
import datetime as dt
import logging
from dataclasses import dataclass, field, replace

from sqlalchemy import select

from ..models import PriceSnapshot, Token, TokenRiskCheck, TrendScore
from ..services import prelisting as PL
from . import config as PC
from . import execution as X

log = logging.getLogger("paper.prelisting_backtest")
SNAP_MAX_AGE = 3 * 3600          # a coin with no snapshot in the last 3h is not screened at t
SUMMARY_FIELDS = ("price", "mcap", "liquidity", "volume_24h", "holders", "holders_capped", "age_hours",
                  "buy_share", "holders_g_24h", "holder_growth", "price_change_h1", "price_change_h24",
                  "ath_status", "liq_band", "momentum_band", "organic", "sellp_band", "whale_class")


@dataclass(frozen=True)
class Params:
    name: str = "PL · Pre-Listing Profile"
    step_h: float = 6.0               # re-run the screen every 6 hours
    min_score: float = 55.0           # pre-listing score needed to buy
    max_positions: int = 5
    size_pct: float = 10.0            # % of starting capital per position
    max_chase_24h: float = 50.0       # skip coins already up more than this in 24h
    max_drop_24h: float = 30.0        # …or down more than this (falling knife)
    stop_loss_pct: float = 25.0
    trail_activate_pct: float = 40.0  # trailing stop arms once the trade is up this much
    trail_pct: float = 25.0           # …then sells on this drop from the high
    max_hold_days: float = 14.0
    exit_on_screen_fail: bool = True  # sell when the coin fails a gate at a rebalance
    cooldown_h: float = 48.0          # no re-entry into the same coin for this long
    pullback_pct: float = 0.0         # buy only when the price is this far below its recent high (0 = off)
    pullback_days: float = 7.0        # …the high over this many days
    bounce_pct: float = 0.0           # …and up this much from its 24h low (not still falling; 0 = off)
    trend_days: float = 0.0           # buy only above the average price of this many days (0 = off)
    trend_exit: bool = False          # …and sell at a rebalance when the price falls below it


_PB = replace(Params(), stop_loss_pct=40.0, trail_pct=30.0, pullback_pct=20.0)
PULLBACK_VARIANTS = (
    Params(),
    replace(_PB, name="Pullback 20%, stop 40%"),
    replace(_PB, name="Pullback 30%, stop 40%", pullback_pct=30.0),
    replace(_PB, name="Pullback 20% + 5% bounce, stop 40%", bounce_pct=5.0),
    replace(_PB, name="Pullback 20%, stop 60%", stop_loss_pct=60.0),
    replace(_PB, name="Pullback 20%, no stop, 30-day hold", stop_loss_pct=99.0, max_hold_days=30.0),
    replace(_PB, name="Pullback 20% + bounce, score 45+", bounce_pct=5.0, min_score=45.0),
)

_TR = replace(_PB, trend_days=30.0, bounce_pct=5.0)
TREND_VARIANTS = (
    replace(_PB, name="Pullback 20% + bounce (no trend filter)", bounce_pct=5.0),
    replace(Params(), name="Trend 30d only (original stops)", trend_days=30.0),
    replace(_TR, name="Trend 30d + pullback 20% + bounce"),
    replace(_TR, name="Trend 30d + pullback 15% + bounce", pullback_pct=15.0),
    replace(_TR, name="Trend 14d + pullback 20% + bounce", trend_days=14.0),
    replace(_TR, name="Trend 30d + pullback + trend exit", trend_exit=True),
    replace(_TR, name="Trend 30d + pullback, score 45+", min_score=45.0),
)

VARIANTS = (
    Params(),
    replace(Params(), name="Gates only (no score threshold)", min_score=0.0),
    replace(Params(), name="Stricter score (65+)", min_score=65.0),
    replace(Params(), name="Looser score (45+)", min_score=45.0),
    replace(Params(), name="Hold longer (30 days, wider stop)", max_hold_days=30.0, stop_loss_pct=35.0,
            trail_pct=35.0),
)


@dataclass
class History:
    cards: dict[int, list[tuple[int, dict]]] = field(default_factory=dict)    # tid -> [(ts, card)]
    prices: dict[int, list[tuple[int, float]]] = field(default_factory=dict)  # tid -> [(ts, price)]
    facts: dict[int, list[tuple[int, dict]]] = field(default_factory=dict)    # tid -> [(ts, facts)]
    verdicts: dict[int, list[tuple[int, str]]] = field(default_factory=dict)  # tid -> [(ts, rating)]
    symbols: dict[int, str] = field(default_factory=dict)


def _at(rows: list[tuple[int, object]] | None, t: int, max_age: int | None = None):
    """Latest value at or before t (None when there is none, or it is older than max_age)."""
    if not rows:
        return None
    i = bisect.bisect_right([r[0] for r in rows], t) - 1
    if i < 0 or (max_age is not None and t - rows[i][0] > max_age):
        return None
    return rows[i][1]


def screen_at(h: History, t: int, p: Params) -> list[dict]:
    """Coins that pass every pre-listing gate at time t, best score first."""
    out = []
    for tid, rows in h.cards.items():
        c = _at(rows, t, SNAP_MAX_AGE)
        if c is None:
            continue
        facts, verdict = _at(h.facts.get(tid), t), _at(h.verdicts.get(tid), t)
        checks = PL.prelisting_checks(c, facts, verdict)
        if any(k["passed"] is not True for k in checks):     # failed or unknown = not a candidate
            continue
        out.append({"tid": tid, "score": PL.prelisting_score(c, facts), "card": c})
    out.sort(key=lambda r: r["score"], reverse=True)
    return out


def pullback_ok(series: list[tuple[int, float]] | None, t: int, px: float, p: Params) -> bool:
    """The pullback entry rule: far enough below the recent high, and (optionally) bouncing."""
    if p.pullback_pct <= 0 and p.bounce_pct <= 0:
        return True
    if not series:
        return False
    times = [s[0] for s in series]
    j = bisect.bisect_right(times, t)
    recent = [v for _, v in series[bisect.bisect_left(times, t - int(p.pullback_days * 86400)):j]]
    if not recent:
        return False
    if p.pullback_pct > 0 and px > max(recent) * (1 - p.pullback_pct / 100):
        return False
    day = [v for _, v in series[bisect.bisect_left(times, t - 86400):j]]
    return not (p.bounce_pct > 0 and (not day or px < min(day) * (1 + p.bounce_pct / 100)))


def trend_average(series: list[tuple[int, float]] | None, t: int, days: float) -> float | None:
    """Average price over the last `days` before t; None until the coin has that much history
    (at least 80% of the window), so a young coin never passes on a short average."""
    if not series or days <= 0:
        return None
    times = [s[0] for s in series]
    i, j = bisect.bisect_left(times, t - int(days * 86400)), bisect.bisect_right(times, t)
    window = series[i:j]
    if not window or window[-1][0] - window[0][0] < 0.8 * days * 86400:
        return None
    return sum(v for _, v in window) / len(window)


def trend_ok(series, t: int, px: float, p: Params) -> bool:
    if p.trend_days <= 0:
        return True
    avg = trend_average(series, t, p.trend_days)
    return avg is not None and px > avg


def fails_screen(h: History, tid: int, t: int) -> bool:
    """True only when a held coin's latest known data (up to a day old) fails a gate. A coin
    the app simply hasn't refreshed lately is not a failure: snapshots come and go."""
    c = _at(h.cards.get(tid), t, 24 * 3600)
    if c is None:
        return False
    checks = PL.prelisting_checks(c, _at(h.facts.get(tid), t), _at(h.verdicts.get(tid), t))
    return any(k["passed"] is False for k in checks)


def simulate(h: History, start: int, end: int, capital: float, p: Params, exec_cfg: dict | None = None) -> dict:
    ex = exec_cfg or PC.merged_settings({})["execution"]
    step = int(p.step_h * 3600)
    cash, peak, max_dd = capital, capital, 0.0
    open_pos: dict[int, dict] = {}
    last_exit: dict[int, int] = {}
    trades: list[dict] = []
    equity: list[tuple[int, float]] = []
    gaps = 0

    def close(tid: int, t: int, px: float, reason: str):
        nonlocal cash
        pos = open_pos.pop(tid)
        fill = X.sell_fill(px, pos["qty"], pos["liq"], 0.0, ex)
        cash += fill["proceeds"]
        pnl = fill["proceeds"] - pos["size"]
        last_exit[tid] = t
        trades.append({"symbol": h.symbols.get(tid, str(tid)), "token_id": tid, "entry_ts": pos["ts"],
                       "exit_ts": t, "entry_price": pos["entry_px"], "exit_price": px, "size": pos["size"],
                       "pnl": round(pnl, 2), "pnl_pct": round(pnl / pos["size"] * 100, 2),
                       "score": pos["score"], "reason": reason,
                       "held_days": round((t - pos["ts"]) / 86400, 2)})

    def walk_exits(t0: int, t1: int):
        """Check stops on every 5-minute price in (t0, t1]."""
        for tid in list(open_pos):
            pos = open_pos[tid]
            series = h.prices.get(tid) or []
            i = bisect.bisect_right([s[0] for s in series], t0)
            for ts, px in series[i:]:
                if ts > t1:
                    break
                pos["last_px"], pos["last_ts"] = px, ts
                pos["high"] = max(pos["high"], px)
                chg = (px / pos["entry_px"] - 1) * 100
                if chg <= -p.stop_loss_pct:
                    close(tid, ts, px, "STOP_LOSS")
                    break
                if pos["high"] >= pos["entry_px"] * (1 + p.trail_activate_pct / 100) and \
                        px <= pos["high"] * (1 - p.trail_pct / 100):
                    close(tid, ts, px, "TRAILING_STOP")
                    break
                if ts - pos["ts"] >= p.max_hold_days * 86400:
                    close(tid, ts, px, "MAX_HOLD")
                    break

    t, prev = start, start
    while t <= end:
        walk_exits(prev, t)
        cands = screen_at(h, t, p)
        for tid in list(open_pos):
            pos = open_pos[tid]
            if t - pos["last_ts"] > 24 * 3600:                # price feed stopped
                gaps += 1
                close(tid, t, pos["last_px"], "DATA_GAP")
            elif p.exit_on_screen_fail and fails_screen(h, tid, t):
                close(tid, t, pos["last_px"], "LEFT_SCREEN")
            elif p.trend_exit and p.trend_days > 0 and \
                    (avg := trend_average(h.prices.get(tid), t, p.trend_days)) is not None and pos["last_px"] < avg:
                close(tid, t, pos["last_px"], "TREND_BROKE")
        for c in cands:
            if len(open_pos) >= p.max_positions or c["score"] < p.min_score:
                break
            tid = c["tid"]
            if tid in open_pos or t - last_exit.get(tid, -10**12) < p.cooldown_h * 3600:
                continue
            chg24 = c["card"].get("price_change_h24")
            if chg24 is not None and (chg24 > p.max_chase_24h or chg24 < -p.max_drop_24h):
                continue
            px = _at(h.prices.get(tid), t, 3600)
            size = capital * p.size_pct / 100
            if not px or cash < size or not pullback_ok(h.prices.get(tid), t, px, p) \
                    or not trend_ok(h.prices.get(tid), t, px, p):
                continue
            liq = float(c["card"].get("liquidity") or 0)
            fill = X.buy_fill(px, size, liq, float(c["card"].get("price_change_h1") or 0), ex)
            cash -= size
            open_pos[tid] = {"ts": t, "entry_px": fill["exec_price"], "qty": fill["qty"], "size": size,
                             "liq": liq, "high": px, "last_px": px, "last_ts": t, "score": c["score"]}
        value = cash + sum(o["qty"] * o["last_px"] for o in open_pos.values())
        equity.append((t, round(value, 2)))
        peak = max(peak, value)
        max_dd = max(max_dd, (peak - value) / peak * 100 if peak else 0.0)
        prev, t = t, t + step
    for tid in list(open_pos):                                  # mark the rest at the end
        close(tid, end, open_pos[tid]["last_px"], "END_OF_TEST")

    final = cash
    wins = [x for x in trades if x["pnl"] > 0]
    return {"strategy": p.name, "params": p.__dict__, "start": start, "end": end, "capital": capital,
            "final": round(final, 2), "return_pct": round((final / capital - 1) * 100, 2),
            "max_drawdown_pct": round(max_dd, 2), "trades": len(trades), "wins": len(wins),
            "win_rate": round(len(wins) / len(trades) * 100, 1) if trades else None,
            "avg_trade_pct": round(sum(x["pnl_pct"] for x in trades) / len(trades), 2) if trades else None,
            "best": max(trades, key=lambda x: x["pnl_pct"], default=None),
            "worst": min(trades, key=lambda x: x["pnl_pct"], default=None),
            "exits": {r: sum(1 for x in trades if x["reason"] == r) for r in {x["reason"] for x in trades}},
            "data_gaps": gaps, "trade_list": trades, "equity": equity}


def _ts(d) -> int:
    return int((d if d.tzinfo else d.replace(tzinfo=dt.timezone.utc)).timestamp())


def load(db, start: int, end: int) -> History:
    """Point-in-time history for coins that were ever big enough to pass the size gates."""
    from ..models import TokenVerdict
    from ..services.contract_facts import facts_from_check
    h = History()
    cj = TrendScore.components_json
    mcap, liq = cj[("summary", "mcap")].as_float(), cj[("summary", "liquidity")].as_float()
    cols = [cj[("summary", f)].as_string() if f in ("ath_status", "liq_band", "momentum_band", "sellp_band",
                                                     "whale_class") else
            cj[("summary", f)].as_string() if f == "holders_capped" else
            cj[("summary", f)].as_float() for f in SUMMARY_FIELDS]
    rows = db.execute(select(TrendScore.token_id, TrendScore.ts, TrendScore.risk, *cols).where(
        TrendScore.ts >= start - SNAP_MAX_AGE, TrendScore.ts <= end, TrendScore.kind == "live",
        mcap >= PL.MIN_MCAP * 0.8, liq >= PL.MIN_LIQ * 0.8).order_by(TrendScore.ts.asc())).all()
    for r in rows:
        c = dict(zip(SUMMARY_FIELDS, r[3:]))
        c["holders_capped"] = str(c["holders_capped"]).lower() in ("true", "1")
        c["risk"] = r[2]
        h.cards.setdefault(r[0], []).append((r[1], c))
    tids = sorted(h.cards)
    log.info("pre-listing backtest: %d snapshots for %d coins", len(rows), len(tids))
    if not tids:
        return h
    for tid, ts, px in db.execute(select(PriceSnapshot.token_id, PriceSnapshot.ts, PriceSnapshot.price_usd).where(
            PriceSnapshot.token_id.in_(tids), PriceSnapshot.ts >= start - 3600, PriceSnapshot.ts <= end)
            .order_by(PriceSnapshot.ts.asc())).all():
        if px:
            h.prices.setdefault(tid, []).append((ts, px))
    for chk in db.execute(select(TokenRiskCheck).where(TokenRiskCheck.token_id.in_(tids), TokenRiskCheck.ok.is_(True))
                          .order_by(TokenRiskCheck.checked_at, TokenRiskCheck.id)).scalars():
        if chk.checked_at is not None:
            h.facts.setdefault(chk.token_id, []).append((_ts(chk.checked_at), facts_from_check(chk)))
    for tid, created, rating in db.execute(select(TokenVerdict.token_id, TokenVerdict.created_at, TokenVerdict.rating)
                                           .where(TokenVerdict.token_id.in_(tids), TokenVerdict.rating != "REVIEW")
                                           .order_by(TokenVerdict.id)).all():
        if created is not None:
            h.verdicts.setdefault(tid, []).append((_ts(created), rating))
    for rows_ in h.verdicts.values():
        rows_.sort(key=lambda r: r[0])
    h.symbols = {t.id: t.symbol or t.address[:8] for t in
                 db.execute(select(Token).where(Token.id.in_(tids))).scalars()}
    return h


def run(db, start: int, end: int, capital: float = 10_000.0, variants: tuple[Params, ...] = VARIANTS) -> dict:
    h = load(db, start, end)
    results = [simulate(h, start, end, capital, p) for p in variants]
    return {"coins_screened": len(h.cards), "coins_with_contract_checks": len(h.facts),
            "results": results}


# ---------------------------------------------------------------------------------------------
# Longer history from GeckoTerminal price candles
#
# The app keeps only 72 hours of its own snapshots, so a multi-day strategy can't be tested on
# them. This mode takes the coins that are big enough to screen today, downloads up to 90 days of
# hourly candles for each, and rebuilds the screen's inputs at each past hour:
#   * market cap  = today's market cap × (price then ÷ price now)   (supply barely changes)
#   * liquidity   = today's liquidity × √(price then ÷ price now)    (constant-product pool value)
#   * age         = today's age minus the time since
#   * 24h volume, 1h and 24h price change from the candles
# Contract checks, holders and verdict are today's values, applied to the whole window.
# That and the coin list itself (coins still alive and big today) make results look better than
# a live run would: survivorship bias. The report says so and shows the plain average return of
# every coin in the list over the same window as the yardstick.
# ---------------------------------------------------------------------------------------------
GT_PAGE = 1000                     # candles per GeckoTerminal request
GT_PAUSE_S = 2.1                   # free tier: 30 calls a minute


def fetch_hourly(pool: str, start: int, end: int, get=None, pause: float = GT_PAUSE_S) -> list[list[float]]:
    """Hourly candles [t, o, h, l, c, v] for a pool, oldest first, paginating backwards."""
    import time as _time
    import httpx
    from ..config import GECKOTERMINAL_BASE
    get = get or (lambda url, params: httpx.get(url, params=params, timeout=20,
                                                headers={"accept": "application/json"}))
    out: dict[int, list[float]] = {}
    before = end
    for _ in range(10):
        r = get(f"{GECKOTERMINAL_BASE}/networks/solana/pools/{pool}/ohlcv/hour",
                {"aggregate": 1, "limit": GT_PAGE, "before_timestamp": before, "currency": "usd"})
        if getattr(r, "status_code", 200) == 429:
            _time.sleep(30)
            continue
        r.raise_for_status()
        rows = ((r.json().get("data") or {}).get("attributes") or {}).get("ohlcv_list") or []
        for row in rows:
            if len(row) >= 6 and row[4]:
                out[int(row[0])] = [float(x or 0) for x in row[:6]]
        if pause:
            _time.sleep(pause)
        if len(rows) < GT_PAGE:
            break
        before = int(min(row[0] for row in rows))
        if before <= start:
            break
    return [out[t] for t in sorted(out) if start - 86400 <= t <= end]


def history_from_candles(base: dict[int, dict], candles: dict[int, list[list[float]]],
                         facts: dict[int, dict], verdicts: dict[int, str], symbols: dict[int, str],
                         now: int) -> History:
    """Rebuild point-in-time screen inputs from today's card (`base`) and hourly candles."""
    import math
    h = History(symbols=dict(symbols))
    for tid, rows in candles.items():
        c0 = base.get(tid)
        if not rows or not c0:
            continue
        p_now = rows[-1][4]
        if p_now <= 0:
            continue
        ts = [int(r[0]) for r in rows]
        vols = [r[5] for r in rows]
        age_now = c0.get("age_hours")
        cards = []
        for i, (t, _o, _hi, _lo, close, _v) in enumerate(rows):
            ratio = close / p_now
            j24 = bisect.bisect_left(ts, t - 86400)
            j1 = bisect.bisect_left(ts, t - 3600)
            prev24, prev1 = rows[j24][4] if j24 < i else None, rows[j1][4] if j1 < i else None
            cards.append((int(t), {
                "price": close,
                "mcap": (c0.get("mcap") or 0) * ratio,
                "liquidity": (c0.get("liquidity") or 0) * math.sqrt(ratio),
                "volume_24h": sum(vols[j24:i + 1]),
                "age_hours": None if age_now is None else age_now - (now - t) / 3600,
                "holders": c0.get("holders"), "holders_capped": c0.get("holders_capped"),
                "price_change_h24": (close / prev24 - 1) * 100 if prev24 else None,
                "price_change_h1": (close / prev1 - 1) * 100 if prev1 else None,
                "buy_share": None,     # not in candles: scored as unknown, never as good
            }))
        h.cards[tid] = cards
        h.prices[tid] = [(int(r[0]), r[4]) for r in rows]
        if facts.get(tid):
            h.facts[tid] = [(cards[0][0] - 1, facts[tid])]
        if verdicts.get(tid):
            h.verdicts[tid] = [(cards[0][0] - 1, verdicts[tid])]
    return h


def hold_all_return(h: History, start: int, end: int) -> float | None:
    """Average return of every coin in the list, bought at the start and held: the yardstick."""
    rets = []
    for rows in h.prices.values():
        a = _at(rows, start + 3 * 3600) or next((px for t, px in rows if t >= start), None)
        b = _at(rows, end)
        if a and b:
            rets.append((b / a - 1) * 100)
    return round(sum(rets) / len(rets), 2) if rets else None


def run_gecko(db, days: float, capital: float = 10_000.0, variants: tuple[Params, ...] = VARIANTS,
              cache_dir: str | None = None, get=None, now: int | None = None, log_fn=print) -> dict:
    """Backtest on GeckoTerminal hourly candles for today's screenable coins."""
    import json
    import os
    import time as _time
    now = now or int(_time.time())
    start = now - int(days * 86400)
    recent = load(db, now - 72 * 3600, now)              # who is big enough to screen today
    base = {tid: rows[-1][1] for tid, rows in recent.cards.items()}
    facts = {tid: rows[-1][1] for tid, rows in recent.facts.items()}
    verdicts = {tid: rows[-1][1] for tid, rows in recent.verdicts.items()}
    pools = {t.id: t.pair_address for t in db.execute(select(Token).where(Token.id.in_(list(base) or [-1]))).scalars()}
    candles: dict[int, list] = {}
    for n, (tid, pool) in enumerate(sorted(pools.items()), 1):
        if not pool:
            continue
        path = os.path.join(cache_dir, f"{pool}_{days:g}d.json") if cache_dir else None
        if path and os.path.exists(path) and now - os.path.getmtime(path) < 12 * 3600:
            with open(path, encoding="utf-8") as f:
                candles[tid] = json.load(f)
            continue
        try:
            candles[tid] = fetch_hourly(pool, start, now, get=get)
        except Exception as exc:                          # noqa: BLE001  one coin failing is not fatal
            log_fn(f"  {recent.symbols.get(tid, tid)}: no candles ({str(exc)[:80]})")
            continue
        log_fn(f"  [{n}/{len(pools)}] ${recent.symbols.get(tid, tid)}: {len(candles[tid])} hourly candles")
        if path:
            os.makedirs(cache_dir, exist_ok=True)
            with open(path, "w", encoding="utf-8") as f:
                json.dump(candles[tid], f)
    h = history_from_candles(base, candles, facts, verdicts, recent.symbols, now)
    results = [simulate(h, start, now, capital, p) for p in variants]
    return {"coins_screened": len(h.cards), "coins_with_contract_checks": len(h.facts),
            "hold_all_pct": hold_all_return(h, start, now), "source": "geckoterminal", "results": results}
