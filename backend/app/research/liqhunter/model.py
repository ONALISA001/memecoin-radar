"""Pricing and decision logic, all pure functions so they can be unit-tested.

Resolution (from the market text): Up wins if the 60-second Chainlink TWAP at
the end of the 5-minute range is >= the 60-second TWAP at its start. We use the
Binance perp mid as a proxy for the Chainlink price, so the *model* is
approximate, but every paper trade settles on Polymarket's real outcome.
"""
from __future__ import annotations

import math
from dataclasses import dataclass

TWAP_S = 60.0


def microprice(bid: float, ask: float, bid_qty: float, ask_qty: float) -> float:
    tot = bid_qty + ask_qty
    if tot <= 0:
        return (bid + ask) / 2
    return (ask * bid_qty + bid * ask_qty) / tot


def micro_tilt(bid: float, ask: float, bid_qty: float, ask_qty: float) -> float:
    """Microprice minus mid, in half-spreads: +1 = all size on the bid (pressure up),
    -1 = all size on the ask (the floor is thin)."""
    half = (ask - bid) / 2
    if half <= 0:
        return 0.0
    return (microprice(bid, ask, bid_qty, ask_qty) - (bid + ask) / 2) / half


def norm_cdf(z: float) -> float:
    return 0.5 * (1 + math.erf(z / math.sqrt(2)))


def end_twap_dist(now_px: float, tau: float, sigma: float,
                  known_avg: float | None = None) -> tuple[float, float]:
    """Mean and sd of the end-of-window 60 s TWAP.

    tau        seconds until the window ends
    sigma      per-sqrt-second log-vol
    known_avg  average price already observed inside the final 60 s (when tau < 60)
    A random walk's average over the next L seconds has variance sigma^2 * L / 3.
    """
    s2 = (sigma * now_px) ** 2
    if tau >= TWAP_S:
        return now_px, math.sqrt(s2 * ((tau - TWAP_S) + TWAP_S / 3))
    seen = TWAP_S - tau
    avg = now_px if known_avg is None else known_avg
    mean = (seen * avg + tau * now_px) / TWAP_S
    sd = (tau / TWAP_S) * math.sqrt(s2 * tau / 3)
    return mean, sd


def p_up(ref_twap: float, now_px: float, tau: float, sigma: float,
         known_avg: float | None = None, drift_px: float = 0.0) -> float:
    """P(end TWAP >= start TWAP). drift_px shifts the expected end price."""
    mean, sd = end_twap_dist(now_px, tau, sigma, known_avg)
    mean += drift_px
    if sd <= 0:
        return 1.0 if mean >= ref_twap else 0.0
    return norm_cdf((mean - ref_twap) / sd)


def direction_score(tilt: float, long_liq: float, short_liq: float,
                    w_micro: float = 0.5, w_liq: float = 0.5) -> float:
    """-1..+1. Longs being liquidated are forced sells (down); shorts, forced buys (up)."""
    tot = long_liq + short_liq
    liq = (short_liq - long_liq) / tot if tot > 0 else 0.0
    return max(-1.0, min(1.0, w_micro * max(-1.0, min(1.0, tilt)) + w_liq * liq))


def drift_px(score: float, now_px: float, sigma: float, tau: float,
             k: float = 0.5, horizon: float = 60.0) -> float:
    """Expected extra move from a cascade: k standard deviations of the move over
    min(tau, horizon) seconds, in the direction of the score. k is a guess the
    report refits from the logged outcomes; it is NOT tuned on live P&L."""
    return k * score * sigma * now_px * math.sqrt(max(0.0, min(tau, horizon)))


def taker_fee_per_share(price: float, rate: float) -> float:
    """Polymarket taker fee: fee = shares * rate * p * (1 - p)."""
    return rate * price * (1 - price)


@dataclass
class Fill:
    shares: float
    cost: float          # pUSD paid for the shares, before fees
    fee: float
    levels: int

    @property
    def avg_price(self) -> float:
        return self.cost / self.shares if self.shares else 0.0

    @property
    def all_in_per_share(self) -> float:
        return (self.cost + self.fee) / self.shares if self.shares else 0.0


def walk_asks(asks: list[tuple[float, float]], budget: float, fee_rate: float,
              max_price: float = 0.99) -> Fill:
    """Buy up to `budget` (fees included) from asks [(price, size)] in any order."""
    shares = cost = fee = 0.0
    levels = 0
    for price, size in sorted(asks):
        if price > max_price or budget - cost - fee <= 1e-9:
            break
        per = price + taker_fee_per_share(price, fee_rate)
        take = min(size, (budget - cost - fee) / per)
        if take <= 0:
            break
        shares += take
        cost += take * price
        fee += take * taker_fee_per_share(price, fee_rate)
        levels += 1
    return Fill(shares, cost, fee, levels)


@dataclass
class Decision:
    side: str | None         # "up" / "down" / None
    edge: float              # model prob minus all-in price per share
    p_model: float
    fill: Fill | None


def decide(p_up_model: float, up_asks, down_asks, budget: float, fee_rate: float,
           min_edge: float = 0.03) -> Decision:
    """Buy the side whose model probability beats its all-in fill price by min_edge."""
    best = Decision(None, -1.0, p_up_model, None)
    for side, p, asks in (("up", p_up_model, up_asks), ("down", 1 - p_up_model, down_asks)):
        if not asks:
            continue
        f = walk_asks(asks, budget, fee_rate)
        if f.shares <= 0:
            continue
        edge = p - f.all_in_per_share
        if edge > best.edge:
            best = Decision(side, edge, p, f)
    if best.edge < min_edge:
        return Decision(None, best.edge, best.p_model, best.fill)
    return best


def settle(fill: Fill, won: bool) -> float:
    """P&L of a held-to-resolution position: each winning share pays 1."""
    return (fill.shares if won else 0.0) - fill.cost - fill.fee


def realized_sigma(prices: list[float], dt: float = 1.0, floor: float = 2e-5) -> float:
    """Per-sqrt-second log-vol from evenly spaced prices."""
    rets = [math.log(b / a) for a, b in zip(prices, prices[1:]) if a > 0 and b > 0]
    if len(rets) < 30:
        return floor
    m = sum(rets) / len(rets)
    var = sum((r - m) ** 2 for r in rets) / (len(rets) - 1)
    return max(floor, math.sqrt(var / dt))
