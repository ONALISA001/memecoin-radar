"""Trend-following paper accounts on established coins (virtual funds), each next to a buy-and-hold one.

Rule: seven common trend checks on daily closes. The share that says "up" is the share of each
coin's slice of the account that is invested; the rest is cash. Decided once a day per coin on the
finished UTC day, filled at the next live price. Long only, no borrowing.

Two pairs of accounts. Backtest from 2023 to Dec 2026, costs included, yearly return / worst drop:
  BTC + ETH            rule +29% / 29%   hold +20% / 68%
  10 of the 13 coins   rule +31% / 53%   hold +16% / 81%   (the other three are too new)
The smaller drops have support; a higher return than holding does not. The 11 extra coins were
picked by hand in Dec 2026, so their past is flattered by hindsight.

Kept apart from the memecoin engine on purpose: own tables, own prices, own loop.
"""
from __future__ import annotations

import asyncio
import logging
import time

import httpx
from sqlalchemy import select

from ..models import TrendAccount, TrendEquity, TrendTrade

log = logging.getLogger("paper.trend")

DAY = 86400
MAJORS = ("BTC", "ETH")
COINS = MAJORS + ("SOL", "XRP", "ADA", "AVAX", "XLM", "HBAR", "HYPE", "ONDO", "QNT", "FET", "ZBCN")
START_CASH = 10_000.0
COST = 0.002                 # per side: 0.1% fee + 0.1% slippage, as in the backtest
THIN_COST = {"ZBCN": 0.005}  # trades about $0.1M a day on KuCoin, so fills cost more
REBALANCE_BAND = 0.05        # ignore smaller gaps between target and actual share
HISTORY_DAYS = 800           # breakout checks remember their state, so they need a long run-up
MIN_DAYS = 400
MAX_JUMP = 0.5               # live price this far from the last close needs a second source to agree
DEAD_AFTER_S = 3 * DAY       # no price anywhere for this long: count the holding as worth nothing
LOOP_S = 600
# key, label, coins, follows the rule (False = buy and hold)
ACCOUNTS = (("trend", "BTC + ETH trend", MAJORS, True), ("hold", "BTC + ETH just hold", MAJORS, False),
            ("trend13", "13 coins trend", COINS, True), ("hold13", "13 coins just hold", COINS, False))
HL = "https://api.hyperliquid.xyz/info"
BINANCE = "https://data-api.binance.vision/api/v3/klines"
KUCOIN = "https://api.kucoin.com/api/v1/market/candles"

STATUS: dict = {"ok": None, "error": None, "checked_ts": None, "missing": {}}


# ------------------------------------------------------------------ the rule
def _above_average(closes: list[float], n: int) -> bool:
    return closes[-1] > sum(closes[-n:]) / n


def _breakout(closes: list[float], up: int, down: int) -> bool:
    """In after a close above the previous `up` days' highest close, out below the previous `down` days' lowest."""
    on = False
    for i in range(up, len(closes)):
        if on and closes[i] < min(closes[i - down:i]):
            on = False
        elif not on and closes[i] > max(closes[i - up:i]):
            on = True
    return on


def checks(closes: list[float]) -> list[dict]:
    if len(closes) < 201:
        raise ValueError("need at least 201 daily closes")
    return [
        {"label": "Above 50-day average", "up": _above_average(closes, 50)},
        {"label": "Above 100-day average", "up": _above_average(closes, 100)},
        {"label": "Above 200-day average", "up": _above_average(closes, 200)},
        {"label": "Higher than 30 days ago", "up": closes[-1] > closes[-31]},
        {"label": "Higher than 90 days ago", "up": closes[-1] > closes[-91]},
        {"label": "20-day breakout", "up": _breakout(closes, 20, 10)},
        {"label": "55-day breakout", "up": _breakout(closes, 55, 20)},
    ]


def target(closes: list[float]) -> float:
    c = checks(closes)
    return sum(x["up"] for x in c) / len(c)


# ------------------------------------------------------------------ prices
def _split(rows: list[tuple[int, float]], now: int) -> dict:
    """Finished days + live price from daily candles (the last one is still forming)."""
    today = now // DAY * DAY
    done = [(t, c) for t, c in rows if t < today]
    live = [c for t, c in rows if t == today]
    if len(done) < MIN_DAYS or not live:
        raise ValueError("incomplete daily prices")
    ts = [t for t, _ in done]
    if ts[-1] != today - DAY or any(b - a != DAY for a, b in zip(ts, ts[1:])):
        raise ValueError("daily prices have a gap")
    if any(c <= 0 for _, c in done) or live[0] <= 0:
        raise ValueError("daily prices look wrong")
    return {"day": ts[-1], "closes": [c for _, c in done], "price": live[0]}


async def _hyperliquid(client: httpx.AsyncClient, coin: str, now: int) -> list[tuple[int, float]]:
    r = await client.post(HL, json={"type": "candleSnapshot", "req": {
        "coin": coin, "interval": "1d", "startTime": (now - HISTORY_DAYS * DAY) * 1000, "endTime": now * 1000}})
    r.raise_for_status()
    return [(int(c["t"]) // 1000, float(c["c"])) for c in r.json() or []]


async def _binance(client: httpx.AsyncClient, coin: str, now: int) -> list[tuple[int, float]]:
    r = await client.get(BINANCE, params={"symbol": f"{coin}USDT", "interval": "1d", "limit": HISTORY_DAYS})
    r.raise_for_status()
    return [(int(c[0]) // 1000, float(c[4])) for c in r.json()]


async def _kucoin(client: httpx.AsyncClient, coin: str, now: int) -> list[tuple[int, float]]:
    r = await client.get(KUCOIN, params={"symbol": f"{coin}-USDT", "type": "1day",
                                         "startAt": now - HISTORY_DAYS * DAY, "endAt": now})
    r.raise_for_status()
    return sorted((int(c[0]), float(c[2])) for c in r.json().get("data") or [])     # sent newest first


async def _fetch_coin(client: httpx.AsyncClient, coin: str, now: int) -> dict:
    """{day, closes, price} from the first source that has it. A jump over MAX_JUMP is believed only
    when a second source shows about the same price, so a real crash counts and a bad tick does not."""
    errors, jump = [], None
    for name, get in (("Hyperliquid", _hyperliquid), ("Binance", _binance), ("KuCoin", _kucoin)):
        try:
            d = _split(await get(client, coin, now), now)
        except Exception as exc:  # noqa: BLE001  try the next source
            errors.append(f"{name}: {exc or type(exc).__name__}")
            continue
        if abs(d["price"] / d["closes"][-1] - 1) <= MAX_JUMP:
            return d
        if jump and abs(d["price"] / jump["price"] - 1) <= 0.1:
            return jump
        jump = jump or d
        errors.append(f"{name}: price jumped too far")
    raise RuntimeError("; ".join(errors))


async def fetch(now: int, transport: httpx.AsyncBaseTransport | None = None) -> tuple[dict, dict]:
    """({coin: {day, closes, price}}, {coin: why it is missing}). One coin failing never stops the others."""
    data, missing = {}, {}
    async with httpx.AsyncClient(timeout=20.0, transport=transport) as client:
        for c in COINS:
            try:
                data[c] = await _fetch_coin(client, c, now)
            except Exception as exc:  # noqa: BLE001
                missing[c] = str(exc)[:200]
    return data, missing


# ------------------------------------------------------------------ trading
def rebalance(sleeve: dict, want: float, price: float, cost: float | None = None) -> dict | None:
    """Move one coin's slice of the account to `want` (0..1). Changes the sleeve; returns the trade, if any."""
    cost = COST if cost is None else cost
    held = sleeve["qty"] * price
    total = sleeve["cash"] + held
    have = held / total if total > 0 else 0.0
    full_exit, full_entry = want == 0 and held > 0, want == 1 and have < 0.995
    if not (full_exit or full_entry or abs(want - have) > REBALANCE_BAND):
        return None
    if want > have:
        usd = min(sleeve["cash"], (want - have) * total)
        qty, fee = usd * (1 - cost) / price, usd * cost
        sleeve["cash"] -= usd
        sleeve["qty"] += qty
        side = "BUY"
    else:
        qty = sleeve["qty"] if want == 0 else (have - want) * total / price
        usd, fee = qty * price, qty * price * cost
        sleeve["cash"] += usd - fee
        sleeve["qty"] = 0.0 if want == 0 else sleeve["qty"] - qty
        side = "SELL"
    return {"side": side, "qty": qty, "usd": usd, "fee": fee}


def holding_value(sleeve: dict, price: float | None, now: int) -> float:
    """What the coins are worth. A coin nobody has priced for days is worth nothing, not its old price."""
    if not price or now - sleeve.get("seen", now) > DEAD_AFTER_S:
        return 0.0
    return sleeve["qty"] * price


def equity(sleeves: dict, prices: dict, now: int) -> float:
    return sum(s["cash"] + holding_value(s, prices.get(c), now) for c, s in sleeves.items())


def _account(db, key: str, label: str, coins: tuple, now: int) -> TrendAccount:
    a = db.execute(select(TrendAccount).where(TrendAccount.key == key).with_for_update()).scalar_one_or_none()
    if a is None:
        a = TrendAccount(key=key, label=label, starting_cash=START_CASH, created_ts=now, last_day=0,
                         sleeves_json={c: {"cash": START_CASH / len(coins), "qty": 0.0, "day": 0} for c in coins},
                         signals_json={}, prices_json={})
        db.add(a)
        db.flush()
    return a


def step(db, data: dict, now: int) -> dict:
    """Trade each coin at most once per finished day, then record today's value. The row lock and the
    stored day keep it to once even while an old and a new server overlap during a deploy."""
    out = {"trades": 0, "equity": {}}
    for key, label, coins, follows in ACCOUNTS:
        have = [c for c in coins if c in data]
        if not have:
            continue
        a = _account(db, key, label, coins, now)
        sleeves = {c: dict(s) for c, s in a.sleeves_json.items()}
        signals, prices = dict(a.signals_json or {}), dict(a.prices_json or {})
        for c in have:
            d, s = data[c], sleeves[c]
            prices[c], s["seen"] = d["price"], now
            if d["day"] <= s.get("day", 0):
                continue
            cs = checks(d["closes"]) if follows else []
            up = sum(x["up"] for x in cs)
            want = up / len(cs) if cs else 1.0
            signals[c], s["day"] = {"target": want, "checks": cs, "close": d["closes"][-1]}, d["day"]
            t = rebalance(s, want, d["price"], THIN_COST.get(c))
            if t:
                reason = f"{up} of {len(cs)} trend checks are up" if cs else "Buy and hold"
                db.add(TrendTrade(account_id=a.id, ts=now, day=d["day"], coin=c, price=d["price"], reason=reason, **t))
                out["trades"] += 1
            a.last_day = max(a.last_day or 0, d["day"])
        a.sleeves_json, a.signals_json, a.prices_json, a.updated_ts = sleeves, signals, prices, now
        value, today = equity(sleeves, prices, now), now // DAY * DAY
        row = db.execute(select(TrendEquity).where(TrendEquity.account_id == a.id,
                                                   TrendEquity.day == today)).scalar_one_or_none()
        if row is None:
            db.add(TrendEquity(account_id=a.id, day=today, equity=value))
        else:
            row.equity = value
        out["equity"][key] = round(value, 2)
    db.commit()
    return out


async def run_once(session_factory, now: int | None = None, transport=None) -> dict:
    now = int(now or time.time())
    STATUS["checked_ts"] = now
    try:
        data, missing = await fetch(now, transport)
        STATUS["missing"] = missing
        if missing:
            log.warning("trend accounts: no price for %s", missing)
        if not data:
            raise RuntimeError("no prices from any source")

        def work():
            with session_factory() as db:
                return step(db, data, now)
        out = await asyncio.to_thread(work)
        STATUS.update(ok=True, error=None)
        return out
    except Exception as exc:  # noqa: BLE001  bad or missing prices: trade nothing, try again later
        STATUS.update(ok=False, error=str(exc)[:300])
        log.warning("trend accounts skipped: %s", exc)
        return {"error": str(exc)}


async def loop(session_factory) -> None:
    while True:
        res = await run_once(session_factory)
        if res.get("trades"):
            log.info("trend accounts: %s", res)
        await asyncio.sleep(LOOP_S)


# ------------------------------------------------------------------ page
def view(db, now: int | None = None) -> dict:
    now = int(now or time.time())
    accounts = []
    for key, *_ in ACCOUNTS:
        a = db.execute(select(TrendAccount).where(TrendAccount.key == key)).scalar_one_or_none()
        if a is None or not a.prices_json:
            continue
        curve = db.execute(select(TrendEquity.day, TrendEquity.equity).where(
            TrendEquity.account_id == a.id).order_by(TrendEquity.day)).all()
        peak, drop = a.starting_cash, 0.0
        for _, e in curve:
            peak = max(peak, e)
            drop = max(drop, 1 - e / peak)
        trades = db.execute(select(TrendTrade).where(TrendTrade.account_id == a.id)
                            .order_by(TrendTrade.id.desc()).limit(50)).scalars().all()
        # as of the last update, so an idle server does not look like every coin died at once
        asof = a.updated_ts or now
        value = equity(a.sleeves_json, a.prices_json, asof)
        accounts.append({
            "key": a.key, "label": a.label, "starting_cash": a.starting_cash, "created_ts": a.created_ts,
            "updated_ts": a.updated_ts, "decided_day": a.last_day, "equity": round(value, 2),
            "return_pct": round(100 * (value / a.starting_cash - 1), 2), "worst_drop_pct": round(100 * drop, 2),
            "cash": round(sum(s["cash"] for s in a.sleeves_json.values()), 2),
            "coins": [{"coin": c, "qty": s["qty"], "price": a.prices_json.get(c),
                       "value": round(holding_value(s, a.prices_json.get(c), asof), 2), "cash": round(s["cash"], 2),
                       "stale": c not in a.prices_json or asof - s.get("seen", asof) > 3600,
                       **((a.signals_json or {}).get(c) or {})} for c, s in a.sleeves_json.items()],
            "curve": [{"day": d, "equity": round(e, 2)} for d, e in curve],
            "trades": [{"id": t.id, "ts": t.ts, "coin": t.coin, "side": t.side, "price": t.price, "usd": round(t.usd, 2),
                        "fee": round(t.fee, 2), "reason": t.reason} for t in trades]})
    return {"accounts": accounts, "status": {"ok": STATUS["ok"], "checked_ts": STATUS["checked_ts"],
                                             "missing": sorted(STATUS["missing"])}}
