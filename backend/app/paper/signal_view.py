"""Read-side view of risk decisions for the dashboard (no trading logic here).

Splits a rejected signal's failed checks into two kinds:
  * capacity: account-level limits (position cap, exposure, loss limits, pauses).
    Every signal is blocked by these until something changes, so the dashboard
    shows them once instead of on every row.
  * signal:   checks about this coin (confidence, volume, liquidity ...).

For a single failed signal check it also measures how far the coin missed, so
close calls can be told apart from coins that were nowhere near.
"""
from __future__ import annotations

import re

CAPACITY_CHECKS = {
    "trading allowed", "max open positions", "portfolio exposure", "daily loss limit",
    "max drawdown", "consecutive losses",
}

# check name -> short label for summaries ("6 rejected: 4 portfolio full, 2 low volume")
SHORT = {
    "max open positions": "portfolio full", "portfolio exposure": "exposure cap",
    "trading allowed": "trading paused", "daily loss limit": "daily loss limit",
    "max drawdown": "drawdown limit", "consecutive losses": "loss streak",
    "minimum confidence": "low confidence", "volume": "low volume", "liquidity": "low liquidity",
    "market cap": "small market cap", "risk score": "high risk", "bullish signals": "weak support",
    "no duplicate token position": "already holding", "re-entry cooldown": "cooldown",
    "confluence": "weak confluence", "similar trades won": "poor track record",
}

NEAR_MISS_PCT = 10.0   # a single failed check within 10% of its threshold is a close call

_NUM = r"\$?(-?[\d,]+(?:\.\d+)?)"
# detail texts written by paper/risk.py: "<value> < <threshold>" or "<value> > <max>"
_LOW = re.compile(rf"{_NUM}\s*<\s*(?:required|minimum)\s*{_NUM}")
_HIGH = re.compile(rf"{_NUM}\s*>\s*max\s*{_NUM}")


def _f(s: str) -> float:
    return float(s.replace(",", ""))


def miss_pct(detail: str) -> float | None:
    """How far a value missed its threshold, as % of the threshold. None if unknown."""
    m = _LOW.search(detail or "")
    if m:
        val, need = _f(m.group(1)), _f(m.group(2))
        return round(100 * (need - val) / need, 1) if need > 0 else None
    m = _HIGH.search(detail or "")
    if m:
        val, cap = _f(m.group(1)), _f(m.group(2))
        return round(100 * (val - cap) / cap, 1) if cap > 0 else None
    return None


def short_label(name: str | None, detail: str = "") -> str:
    if name and name in SHORT:
        return SHORT[name]
    if "round-trip cost" in detail:
        return "costs too high"
    if "below minimum" in detail:
        return "order too small"
    if "market data unavailable" in detail:
        return "no market data"
    return name or "other"


def classify(status: str | None, reject_reason: str | None, decision: dict | None) -> dict:
    """-> {block: None|"capacity"|"signal", failed: [{name, label, detail, miss_pct}],
           near_miss: bool, miss_pct}"""
    if status != "rejected":
        return {"block": None, "failed": [], "near_miss": False, "miss_pct": None}
    decision = decision or {}
    rejects = set(decision.get("rejects") or [])
    failed = [c for c in decision.get("checks") or []
              if not c.get("passed") and (not rejects or c.get("detail") in rejects)]
    if not failed and reject_reason:      # rejected after the checklist (costs, order size …)
        failed = [{"name": None, "detail": reject_reason}]
    rows = []
    for c in failed:
        detail = c.get("detail") or ""
        name = c.get("name")
        rows.append({"name": name, "label": short_label(name, detail),
                     "detail": re.sub(rf"^{re.escape(name)}:\s*", "", detail) if name else detail,
                     "capacity": name in CAPACITY_CHECKS, "miss_pct": miss_pct(detail)})
    sig_fails = [r for r in rows if not r["capacity"]]
    block = "signal" if sig_fails or not rows else "capacity"
    miss = sig_fails[0]["miss_pct"] if len(sig_fails) == 1 else None
    return {"block": block, "failed": rows,
            "near_miss": miss is not None and miss <= NEAR_MISS_PCT, "miss_pct": miss}
