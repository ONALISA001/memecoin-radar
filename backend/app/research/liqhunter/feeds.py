"""Live websocket feeds: liquidations (Binance, Bybit, OKX) and Binance perp top of book.

Binance's forceOrder stream sends at most one liquidation per symbol per second
(the largest), so it under-counts. Bybit's allLiquidation stream sends every
one; OKX's liquidation-orders channel adds a third venue. All are merged; each event carries its venue so the report can split them.

Top of book comes from the 100 ms top-5 depth snapshots. The bookTicker stream
sends ~1,300 messages a second for five symbols, which a Python loop can't keep
up with, and Binance drops slow readers.
"""
from __future__ import annotations

import asyncio
import json
import logging
import time
from dataclasses import dataclass
from typing import Awaitable, Callable

import websockets

log = logging.getLogger("liqhunter.feeds")


@dataclass
class Liq:
    t: float          # exchange time, seconds
    asset: str        # "btc"
    venue: str        # "binance" / "bybit"
    long_liq: bool    # True = a long was liquidated (forced sell)
    usd: float


@dataclass
class Top:
    bid: float
    ask: float
    bid_qty: float
    ask_qty: float
    t: float


def parse_binance(msg: dict, assets: dict[str, str]) -> Liq | Top | None:
    data = msg.get("data", msg)
    stream = msg.get("stream", "")
    if data.get("e") == "forceOrder":
        o = data["o"]
        asset = assets.get(o["s"])
        if not asset:
            return None
        px = float(o.get("ap") or o.get("p") or 0)
        qty = float(o.get("z") or o.get("q") or 0)
        # the liquidation order SELLs when a long is closed
        return Liq(o["T"] / 1000, asset, "binance", o["S"] == "SELL", px * qty)
    if data.get("e") == "depthUpdate" and data.get("b") and data.get("a"):
        # partial depth snapshot (top 5 levels every 100 ms); microprice uses level 1
        (bp, bq), (ap, aq) = data["b"][0], data["a"][0]
        return Top(float(bp), float(ap), float(bq), float(aq),
                   data.get("T", time.time() * 1000) / 1000)
    return None


def parse_bybit(msg: dict, assets: dict[str, str]) -> list[Liq]:
    if not str(msg.get("topic", "")).startswith("allLiquidation."):
        return []
    out = []
    for d in msg.get("data", []):
        asset = assets.get(d.get("s"))
        if asset:
            # Bybit: S is the side of the liquidated position ("Buy" = a long was liquidated)
            out.append(Liq(int(d["T"]) / 1000, asset, "bybit", d["S"] == "Buy",
                           float(d["v"]) * float(d["p"])))
    return out


# OKX swap contract sizes (coins per contract), from /api/v5/public/instruments
OKX_CT_VAL = {"BTC": 0.01, "ETH": 0.1, "SOL": 1.0, "XRP": 100.0, "DOGE": 1000.0}


def parse_okx(msg: dict, assets: dict[str, str]) -> list[Liq]:
    """OKX liquidation-orders push. posSide is the liquidated position's side;
    in one-way mode it is "net" and side "sell" means a long was closed."""
    if (msg.get("arg") or {}).get("channel") != "liquidation-orders":
        return []
    out = []
    for x in msg.get("data", []):
        inst = x.get("instId", "")              # BTC-USDT-SWAP
        base = inst.split("-")[0]
        asset = assets.get(f"{base}USDT")
        if not asset or not inst.endswith("-USDT-SWAP"):
            continue
        for d in x.get("details", []):
            pos = d.get("posSide")
            is_long = pos == "long" or (pos not in ("long", "short") and d.get("side") == "sell")
            usd = float(d["sz"]) * OKX_CT_VAL.get(base, 0.0) * float(d["bkPx"])
            out.append(Liq(int(d["ts"]) / 1000, asset, "okx", is_long, usd))
    return out


OnLiq = Callable[[Liq], Awaitable[None] | None]
OnTop = Callable[[str, Top], None]


async def _forever(name: str, run: Callable[[], Awaitable[None]], stop: asyncio.Event) -> None:
    delay = 1.0
    while not stop.is_set():
        try:
            await run()
            delay = 1.0
        except asyncio.CancelledError:
            raise
        except Exception as e:  # noqa: BLE001 - reconnect on anything
            log.warning("%s feed dropped: %s; reconnecting in %.0fs", name, e, delay)
            await asyncio.sleep(delay)
            delay = min(delay * 2, 30)


async def binance_feed(assets: dict[str, str], on_liq: OnLiq, on_top: OnTop,
                       stop: asyncio.Event) -> None:
    streams = "/".join(f"{s.lower()}@forceOrder/{s.lower()}@depth5@100ms" for s in assets)
    url = f"wss://fstream.binance.com/stream?streams={streams}"
    by_stream = {s.lower(): a for s, a in assets.items()}

    async def run():
        async with websockets.connect(url, ping_interval=20, max_size=2**20) as ws:
            async for raw in ws:
                if stop.is_set():
                    return
                msg = json.loads(raw)
                ev = parse_binance(msg, assets)
                if isinstance(ev, Liq):
                    on_liq(ev)
                elif isinstance(ev, Top):
                    on_top(by_stream[msg["stream"].split("@")[0]], ev)

    await _forever("binance", run, stop)


async def bybit_feed(assets: dict[str, str], on_liq: OnLiq, stop: asyncio.Event) -> None:
    url = "wss://stream.bybit.com/v5/public/linear"

    async def run():
        async with websockets.connect(url, ping_interval=None, max_size=2**20) as ws:
            await ws.send(json.dumps({"op": "subscribe",
                                      "args": [f"allLiquidation.{s}" for s in assets]}))

            async def pinger():
                while True:
                    await asyncio.sleep(20)
                    await ws.send(json.dumps({"op": "ping"}))
            ping = asyncio.create_task(pinger())
            try:
                async for raw in ws:
                    if stop.is_set():
                        return
                    for ev in parse_bybit(json.loads(raw), assets):
                        on_liq(ev)
            finally:
                ping.cancel()

    await _forever("bybit", run, stop)


async def okx_feed(assets: dict[str, str], on_liq: OnLiq, stop: asyncio.Event) -> None:
    url = "wss://ws.okx.com/ws/v5/public"

    async def run():
        async with websockets.connect(url, ping_interval=None, max_size=2**20) as ws:
            await ws.send(json.dumps({"op": "subscribe",
                                      "args": [{"channel": "liquidation-orders", "instType": "SWAP"}]}))

            async def pinger():
                while True:
                    await asyncio.sleep(25)
                    await ws.send("ping")
            ping = asyncio.create_task(pinger())
            try:
                async for raw in ws:
                    if stop.is_set():
                        return
                    if raw == "pong":
                        continue
                    for ev in parse_okx(json.loads(raw), assets):
                        on_liq(ev)
            finally:
                ping.cancel()

    await _forever("okx", run, stop)
