"""Live pool check for held coins the radar stopped pricing.

When a coin is rugged its pool falls to ~$0, under the radar's liquidity floor, so the coin drops
out of the tick. To the paper trader that looked like "no price" rather than a crash: stops never
fired, and hours later the position was sold at the last price from BEFORE the rug. This module asks
DexScreener about exactly those coins every tick, with no liquidity floor, so a rug is seen as one.

QUIET maps token_id -> {"state", "price", "liq", "pc_h1", "since", "ts"}. A coin whose lookup failed
is left out: unknown is never treated as dead, nor as sellable.
"""
from __future__ import annotations

import logging

from sqlalchemy import select

from ..models import DemoAccount, PaperPosition, Token
from ..services.contract_facts import is_mock

log = logging.getLogger("paper")

MIN_LIVE_LIQ_USD = 1000.0     # a pool holding less than this can't absorb a sale
CONFIRM_S = 600               # dead on every check for this long before we act on it
FRESH_S = 900                 # a reading older than this says nothing about now

QUIET: dict[int, dict] = {}


def classify(pool: dict | None) -> str:
    """live = can be sold · dead = pool is there but (nearly) empty · gone = no pool at all."""
    if pool is None:
        return "gone"
    if not pool.get("price"):
        return "dead"
    if pool.get("liq") is None:                      # bonding curves report no liquidity
        return "live" if pool.get("trades_h1") else "dead"
    return "live" if pool["liq"] >= MIN_LIVE_LIQ_USD else "dead"


def update(ids: dict[str, int], pools: dict[str, dict | None], now: int) -> None:
    """Replace QUIET with this tick's readings, keeping how long each coin has been unsellable."""
    new = {}
    for addr, tid in ids.items():
        if addr not in pools:
            continue
        pool, state = pools[addr], classify(pools[addr])
        prev = QUIET.get(tid)
        bad = state != "live"
        since = prev["since"] if bad and prev and prev["state"] != "live" else now
        new[tid] = {"state": state, "price": (pool or {}).get("price") or 0.0, "liq": (pool or {}).get("liq"),
                    "pc_h1": (pool or {}).get("pc_h1") or 0.0, "since": since, "ts": now}
    QUIET.clear()
    QUIET.update(new)


def reading(token_id: int, now: int) -> dict | None:
    q = QUIET.get(token_id)
    return q if q and now - q["ts"] <= FRESH_S else None


def held_without_price(db, priced: set[str]) -> dict[str, int]:
    """address -> token id of real coins held by an active paper account and missing from this tick."""
    toks = db.execute(select(Token).where(Token.chain == "solana", Token.id.in_(
        select(PaperPosition.token_id).join(DemoAccount, DemoAccount.id == PaperPosition.account_id)
        .where(PaperPosition.status == "open", DemoAccount.active == True)))).scalars().all()  # noqa: E712
    return {t.address: t.id for t in toks if not is_mock(t) and t.address not in priced}


async def refresh(session_factory, provider, priced: set[str], now: int) -> None:
    """Called once per live tick, before the paper engine runs."""
    with session_factory() as db:
        ids = held_without_price(db, priced)
    update(ids, await provider.fetch_pools(list(ids)) if ids else {}, now)
