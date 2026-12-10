"""Read-only Polymarket lookups for the 5-minute crypto Up/Down markets.
Nothing here can place an order."""
from __future__ import annotations

import json
from dataclasses import dataclass

import httpx

GAMMA = "https://gamma-api.polymarket.com"
CLOB = "https://clob.polymarket.com"
WINDOW = 300


@dataclass
class Market:
    asset: str
    start: int             # window start, unix s
    slug: str
    up_token: str
    down_token: str
    fee_rate: float

    @property
    def end(self) -> int:
        return self.start + WINDOW


def slug_for(asset: str, start: int) -> str:
    return f"{asset}-updown-5m-{start}"


def parse_market(asset: str, start: int, event: dict) -> Market | None:
    ms = event.get("markets") or []
    if not ms:
        return None
    m = ms[0]
    outcomes = json.loads(m["outcomes"]) if isinstance(m.get("outcomes"), str) else m.get("outcomes")
    tokens = json.loads(m["clobTokenIds"]) if isinstance(m.get("clobTokenIds"), str) else m.get("clobTokenIds")
    if not tokens or len(tokens) != 2:
        return None
    idx = {str(o).lower(): i for i, o in enumerate(outcomes or ["Up", "Down"])}
    fee = (m.get("feeSchedule") or {}).get("rate", 0.0) if m.get("feesEnabled", True) else 0.0
    return Market(asset, start, m.get("slug") or slug_for(asset, start),
                  tokens[idx.get("up", 0)], tokens[idx.get("down", 1)], float(fee or 0.0))


def parse_resolution(event: dict) -> str | None:
    """'up' / 'down' once resolved, else None."""
    ms = event.get("markets") or []
    if not ms:
        return None
    m = ms[0]
    if not m.get("closed") or m.get("resolutionStatus") not in (None, "resolved"):
        return None
    prices = json.loads(m["outcomePrices"]) if isinstance(m.get("outcomePrices"), str) else m.get("outcomePrices")
    outcomes = json.loads(m["outcomes"]) if isinstance(m.get("outcomes"), str) else m.get("outcomes")
    if not prices:
        return None
    for o, p in zip(outcomes or ["Up", "Down"], prices):
        if float(p) >= 0.99:
            return str(o).lower()
    return None


def parse_book(book: dict) -> tuple[list[tuple[float, float]], list[tuple[float, float]]]:
    """(bids high->low, asks low->high)."""
    bids = sorted(((float(x["price"]), float(x["size"])) for x in book.get("bids", [])), reverse=True)
    asks = sorted((float(x["price"]), float(x["size"])) for x in book.get("asks", []))
    return bids, asks


class Client:
    def __init__(self, timeout: float = 8.0):
        self.http = httpx.AsyncClient(timeout=timeout, headers={"User-Agent": "liqhunter-paper/1.0"})

    async def close(self):
        await self.http.aclose()

    async def event(self, slug: str) -> dict | None:
        r = await self.http.get(f"{GAMMA}/events", params={"slug": slug})
        r.raise_for_status()
        data = r.json()
        return data[0] if data else None

    async def market(self, asset: str, start: int) -> Market | None:
        ev = await self.event(slug_for(asset, start))
        return parse_market(asset, start, ev) if ev else None

    async def resolution(self, slug: str) -> str | None:
        ev = await self.event(slug)
        return parse_resolution(ev) if ev else None

    async def book(self, token: str):
        r = await self.http.get(f"{CLOB}/book", params={"token_id": token})
        r.raise_for_status()
        return parse_book(r.json())
