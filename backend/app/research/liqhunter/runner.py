"""Live paper test. Never places orders.

Every second, per asset:
  * sample the Binance perp mid (for volatility and the TWAP proxy)
  * compute the Hawkes intensity of liquidations (local arrival times, which is
    what a live bot would see)
  * if the intensity breaks the cascade line, fetch both Polymarket books, price
    Up with and without the cascade signal, and paper-buy whichever side clears
    fees + min_edge at the real asks (one trade per market)

Also, once per market at `calib_at` seconds into the window, log the market's
mid next to the no-signal model ("calib") and what the same decision rule would
buy *without* the signal ("control"). If control makes as much as the strategy,
the edge isn't coming from the cascade.
"""
from __future__ import annotations

import asyncio
import json
import logging
import time
from collections import deque
from dataclasses import asdict, dataclass, field
from pathlib import Path

from . import feeds, model, polymarket as pm
from .hawkes import HawkesParams, Intensity

log = logging.getLogger("liqhunter")

SYMBOLS = {"btc": "BTCUSDT", "eth": "ETHUSDT", "sol": "SOLUSDT", "xrp": "XRPUSDT", "doge": "DOGEUSDT"}
STALE_S = 5.0     # never price or sample off a quote older than this
MIN_USD = {"btc": 10_000, "eth": 5_000, "sol": 2_000, "xrp": 2_000, "doge": 2_000}


@dataclass
class Config:
    assets: tuple[str, ...] = ("btc", "eth", "sol", "xrp", "doge")
    budget: float = 100.0            # paper pUSD per trade, fees included
    min_edge: float = 0.03           # model prob minus all-in price
    trigger_mult: float = 8.0        # cascade line: lambda >= mult * background
    min_burst: int = 3               # and at least this many liquidations in burst_s
    burst_s: float = 30.0
    k: float = 0.5                   # cascade drift, in sds of the next minute's move
    min_tau: float = 30.0            # don't enter in the last 30 s
    max_tau: float = 270.0           # or the first 30 s (start TWAP not settled)
    calib_at: float = 120.0
    warmup_s: float = 600.0          # background rate needs history before triggering
    hawkes: HawkesParams = field(default_factory=HawkesParams)


class AssetState:
    def __init__(self, asset: str, cfg: Config, t0: float):
        self.asset = asset
        self.top: feeds.Top | None = None
        self.top_seen = 0.0     # local time of the last quote
        self.mids: deque[tuple[float, float]] = deque(maxlen=1200)   # 20 min @ 1 Hz
        self.lam = Intensity(cfg.hawkes)
        self.recent: deque[tuple[float, bool, float]] = deque()     # (t, long, usd), last hour
        self.t0 = t0
        self.last_trigger_log = 0.0

    def background(self, now: float) -> float:
        while self.recent and now - self.recent[0][0] > 3600:
            self.recent.popleft()
        span = min(3600.0, max(now - self.t0, 1.0))
        return max(len(self.recent) / span, 1 / 1800)

    def liq_split(self, now: float, window: float = 60.0) -> tuple[float, float]:
        lo = sh = 0.0
        for t, is_long, usd in reversed(self.recent):
            if now - t > window:
                break
            if is_long:
                lo += usd
            else:
                sh += usd
        return lo, sh

    def avg_mid(self, a: float, b: float) -> tuple[float | None, int]:
        xs = [m for t, m in self.mids if a <= t <= b]
        return (sum(xs) / len(xs), len(xs)) if xs else (None, 0)


class Runner:
    def __init__(self, cfg: Config, out: Path):
        self.cfg = cfg
        self.out = out
        out.parent.mkdir(parents=True, exist_ok=True)
        self.fh = out.open("a", encoding="utf-8")
        self.t0 = time.time()
        self.st = {a: AssetState(a, cfg, self.t0) for a in cfg.assets}
        self.markets: dict[tuple[str, int], pm.Market] = {}
        self.traded: set[tuple[str, int]] = set()
        self.busy: set[tuple[str, int]] = set()
        self.calibrated: set[tuple[str, int]] = set()
        self.open_trades: dict[tuple[str, int], list[dict]] = {}
        self.stats = {"liqs": 0, "triggers": 0, "trades": 0, "settled": 0, "pnl": 0.0,
                      "control_pnl": 0.0}
        self.client = pm.Client()
        self.stop = asyncio.Event()
        self.emit({"type": "start", "cfg": {**asdict(cfg), "hawkes": asdict(cfg.hawkes)}})

    # ---------- logging ----------
    def emit(self, row: dict) -> None:
        row.setdefault("ts", round(time.time(), 3))
        self.fh.write(json.dumps(row, separators=(",", ":")) + "\n")
        self.fh.flush()

    # ---------- feed callbacks ----------
    def on_liq(self, ev: feeds.Liq) -> None:
        now = time.time()
        self.emit({"type": "liq", "asset": ev.asset, "venue": ev.venue, "long": ev.long_liq,
                   "usd": round(ev.usd, 2), "ex_t": ev.t, "t": round(now, 3)})
        if ev.usd < MIN_USD.get(ev.asset, 2000):
            return
        s = self.st[ev.asset]
        s.lam.add(now)
        s.recent.append((now, ev.long_liq, ev.usd))
        self.stats["liqs"] += 1

    def on_top(self, asset: str, top: feeds.Top) -> None:
        self.st[asset].top = top
        self.st[asset].top_seen = time.time()

    # ---------- pricing ----------
    def price_state(self, s: AssetState, mk: pm.Market, now: float) -> dict | None:
        if not s.top or now - s.top_seen > STALE_S:
            return None
        mid = (s.top.bid + s.top.ask) / 2
        ref, n_ref = s.avg_mid(mk.start - model.TWAP_S, mk.start)
        if ref is None or n_ref < 30:
            return None
        tau = mk.end - now
        known = s.avg_mid(mk.end - model.TWAP_S, now)[0] if tau < model.TWAP_S else None
        sigma = model.realized_sigma([m for _, m in list(s.mids)[-900:]])
        p_base = model.p_up(ref, mid, tau, sigma, known)
        tilt = model.micro_tilt(s.top.bid, s.top.ask, s.top.bid_qty, s.top.ask_qty)
        lo, sh = s.liq_split(now)
        score = model.direction_score(tilt, lo, sh)
        drift = model.drift_px(score, mid, sigma, tau, self.cfg.k)
        p_sig = model.p_up(ref, mid, tau, sigma, known, drift)
        return {"mid": mid, "ref": ref, "tau": round(tau, 2), "sigma": sigma, "tilt": round(tilt, 4),
                "long_usd": round(lo), "short_usd": round(sh), "score": round(score, 4),
                "p_base": round(p_base, 4), "p_sig": round(p_sig, 4)}

    async def books(self, mk: pm.Market):
        (ub, ua), (db, da) = await asyncio.gather(self.client.book(mk.up_token),
                                                  self.client.book(mk.down_token))
        return ub, ua, db, da

    @staticmethod
    def fill_row(d: model.Decision) -> dict | None:
        if not d.fill:
            return None
        f = d.fill
        return {"shares": round(f.shares, 4), "cost": round(f.cost, 4), "fee": round(f.fee, 4),
                "avg": round(f.avg_price, 4), "levels": f.levels}

    async def evaluate(self, asset: str, mk: pm.Market, trigger: dict) -> None:
        key = (asset, mk.start)
        try:
            ub, ua, db, da = await self.books(mk)
            now = time.time()
            ps = self.price_state(self.st[asset], mk, now)
            if ps is None:
                return
            d = model.decide(ps["p_sig"], ua, da, self.cfg.budget, mk.fee_rate, self.cfg.min_edge)
            d0 = model.decide(ps["p_base"], ua, da, self.cfg.budget, mk.fee_rate, self.cfg.min_edge)
            up_mid = (ub[0][0] + ua[0][0]) / 2 if ub and ua else None
            row = {"type": "decision", "asset": asset, "slug": mk.slug, "start": mk.start,
                   **trigger, **ps, "pm_up_mid": up_mid,
                   "up_ask": ua[0][0] if ua else None, "down_ask": da[0][0] if da else None,
                   "fee_rate": mk.fee_rate, "side": d.side, "edge": round(d.edge, 4),
                   "fill": self.fill_row(d), "base_side": d0.side, "base_edge": round(d0.edge, 4)}
            self.emit(row)
            if d.side:
                self.traded.add(key)
                self.stats["trades"] += 1
                trade = {"type": "trade", "book": "strategy", "asset": asset, "slug": mk.slug,
                         "start": mk.start, "side": d.side, "p_model": d.p_model,
                         "edge": round(d.edge, 4), "fill": self.fill_row(d), "tau": ps["tau"]}
                self.emit(trade)
                self.open_trades.setdefault(key, []).append(trade)
                log.info("PAPER BUY %s %s %s @ %.3f edge %.3f", asset, mk.slug, d.side,
                         d.fill.avg_price, d.edge)
        except Exception as e:  # noqa: BLE001
            self.emit({"type": "error", "where": "evaluate", "asset": asset, "err": str(e)[:200]})
        finally:
            self.busy.discard(key)

    async def calibrate(self, asset: str, mk: pm.Market) -> None:
        try:
            ub, ua, db, da = await self.books(mk)
            ps = self.price_state(self.st[asset], mk, time.time())
            if ps is None or not ub or not ua:
                return
            d0 = model.decide(ps["p_base"], ua, da, self.cfg.budget, mk.fee_rate, self.cfg.min_edge)
            self.emit({"type": "calib", "asset": asset, "slug": mk.slug, "start": mk.start, **ps,
                       "pm_up_mid": (ub[0][0] + ua[0][0]) / 2, "up_ask": ua[0][0],
                       "down_ask": da[0][0] if da else None})
            if d0.side:
                trade = {"type": "trade", "book": "control", "asset": asset, "slug": mk.slug,
                         "start": mk.start, "side": d0.side, "p_model": d0.p_model,
                         "edge": round(d0.edge, 4), "fill": self.fill_row(d0), "tau": ps["tau"]}
                self.emit(trade)
                self.open_trades.setdefault((asset, mk.start), []).append(trade)
        except Exception as e:  # noqa: BLE001
            self.emit({"type": "error", "where": "calibrate", "asset": asset, "err": str(e)[:200]})

    # ---------- loops ----------
    async def sampler(self) -> None:
        cfg = self.cfg
        while not self.stop.is_set():
            now = time.time()
            start = int(now) - int(now) % pm.WINDOW
            for a, s in self.st.items():
                if s.top and now - s.top_seen <= STALE_S:
                    s.mids.append((now, (s.top.bid + s.top.ask) / 2))
                mk = self.markets.get((a, start))
                if not mk:
                    continue
                key = (a, start)
                if key not in self.calibrated and now - start >= cfg.calib_at:
                    self.calibrated.add(key)
                    asyncio.create_task(self.calibrate(a, mk))
                if now - self.t0 < cfg.warmup_s:
                    continue
                nu = s.background(now)
                lam = s.lam.intensity(now, nu)
                burst = s.lam.count_since(now - cfg.burst_s)
                if lam < cfg.trigger_mult * nu or burst < cfg.min_burst:
                    continue
                trig = {"lam": round(lam, 5), "nu": round(nu, 5), "ratio": round(lam / nu, 2),
                        "burst": burst}
                if now - s.last_trigger_log > 10:
                    s.last_trigger_log = now
                    self.stats["triggers"] += 1
                    self.emit({"type": "trigger", "asset": a, "start": start, **trig})
                tau = mk.end - now
                if key in self.traded or key in self.busy or not (cfg.min_tau <= tau <= cfg.max_tau):
                    continue
                self.busy.add(key)
                asyncio.create_task(self.evaluate(a, mk, trig))
            await asyncio.sleep(1 - (time.time() % 1))

    async def market_loop(self) -> None:
        while not self.stop.is_set():
            now = int(time.time())
            start = now - now % pm.WINDOW
            for st in (start, start + pm.WINDOW):
                for a in self.cfg.assets:
                    if (a, st) in self.markets:
                        continue
                    try:
                        mk = await self.client.market(a, st)
                        if mk:
                            self.markets[(a, st)] = mk
                    except Exception as e:  # noqa: BLE001
                        self.emit({"type": "error", "where": "market", "asset": a, "err": str(e)[:200]})
            for k in [k for k in self.markets if k[1] < start - 3600]:
                self.markets.pop(k, None)
            await asyncio.sleep(10)

    async def settle_once(self) -> None:
        now = time.time()
        for key in list(self.open_trades):
            asset, start = key
            if now < start + pm.WINDOW + 20:
                continue
            trades = self.open_trades[key]
            try:
                outcome = await self.client.resolution(trades[0]["slug"])
            except Exception as e:  # noqa: BLE001
                self.emit({"type": "error", "where": "resolve", "err": str(e)[:200]})
                continue
            if outcome is None:
                continue
            self.emit({"type": "resolve", "asset": asset, "slug": trades[0]["slug"], "outcome": outcome})
            for tr in trades:
                f = tr["fill"]
                fill = model.Fill(f["shares"], f["cost"], f["fee"], f["levels"])
                pnl = model.settle(fill, tr["side"] == outcome)
                self.emit({"type": "settle", "book": tr["book"], "asset": asset, "slug": tr["slug"],
                           "side": tr["side"], "outcome": outcome, "pnl": round(pnl, 4),
                           "staked": round(f["cost"] + f["fee"], 4)})
                if tr["book"] == "strategy":
                    self.stats["settled"] += 1
                    self.stats["pnl"] += pnl
                else:
                    self.stats["control_pnl"] += pnl
            del self.open_trades[key]

    async def settle_loop(self) -> None:
        while not self.stop.is_set():
            await self.settle_once()
            await asyncio.sleep(20)

    async def status_loop(self) -> None:
        while not self.stop.is_set():
            await asyncio.sleep(300)
            log.info("status %s", {k: round(v, 2) if isinstance(v, float) else v
                                   for k, v in self.stats.items()})

    async def run(self, minutes: float, settle_wait_min: float = 10.0) -> dict:
        syms = {SYMBOLS[a]: a for a in self.cfg.assets}
        tasks = [
            asyncio.create_task(feeds.binance_feed(syms, self.on_liq, self.on_top, self.stop)),
            asyncio.create_task(feeds.bybit_feed(syms, self.on_liq, self.stop)),
            asyncio.create_task(feeds.okx_feed(syms, self.on_liq, self.stop)),
            asyncio.create_task(self.sampler()),
            asyncio.create_task(self.market_loop()),
            asyncio.create_task(self.settle_loop()),
            asyncio.create_task(self.status_loop()),
        ]
        try:
            await asyncio.sleep(minutes * 60)
        finally:
            self.stop.set()
            for t in tasks:
                t.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            deadline = time.time() + settle_wait_min * 60
            while self.open_trades and time.time() < deadline:
                await self.settle_once()
                if self.open_trades:
                    await asyncio.sleep(20)
            self.emit({"type": "end", "stats": self.stats, "unsettled": len(self.open_trades)})
            await self.client.close()
            self.fh.close()
        return self.stats


def run(cfg: Config, out: Path, minutes: float, settle_wait_min: float = 10.0) -> dict:
    return asyncio.run(Runner(cfg, out).run(minutes, settle_wait_min))

