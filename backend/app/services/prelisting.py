"""Pre-listing screen: tracked coins whose profile looks like memecoins that later reached
big centralized exchanges (WIF, BONK, BOME, PNUT, ACT ...). Before their listings those
coins were weeks or months old, worth tens to hundreds of millions, had deep liquidity,
many holders and no single wallet group in control.

The screen has two parts:
* gates — safety and size checks a coin must pass to be a candidate at all
  (renounced mint, no freeze authority, sellable, not flagged, big and old enough);
* score — 0–100 for how close the coin is to that profile, from weighted, explainable
  factors, minus the shared red-flag penalties from market_views.

Unknown data never helps a coin: an unchecked contract puts it in `unverified`, not in
`items`, and a missing holder figure scores low. We do not track which exchanges list a
coin, so the screen cannot see the MEXC → Gate → Bybit/OKX ladder; say so in the UI.

Pure functions over card() dicts + contract facts, unit-testable without a database.
A research shortlist, never a prediction that a coin will be listed or a buy signal.
"""
from __future__ import annotations

import math

from .market_views import BAD_VERDICTS, red_flags

# gates (kept here so tests and the UI legend use the same numbers)
MIN_MCAP = 1_000_000.0
MIN_LIQ = 100_000.0
MIN_AGE_H = 7 * 24.0
MAX_EXIT_LOSS_PCT = 10.0          # Jupiter round-trip loss above this = hard to sell

# score scales: (value at 0 points, value at 100 points), log-scaled between
MCAP_SCALE = (1_000_000.0, 100_000_000.0)
LIQ_SCALE = (100_000.0, 5_000_000.0)
AGE_SCALE_H = (7 * 24.0, 90 * 24.0)
HOLDERS_SCALE = (500.0, 20_000.0)
TOP10_GOOD, TOP10_BAD = 15.0, 50.0     # % of supply in the 10 largest real wallets
LIQ_RATIO_GOOD, LIQ_RATIO_BAD = 0.10, 0.02   # liquidity ÷ market cap

# rough size stage on the way to a big listing
STAGES = ((50_000_000.0, "late", "$50M+ — size that big exchanges have listed"),
          (5_000_000.0, "mid", "$5–50M — growing, still well below typical listing size"),
          (0.0, "early", "under $5M — early, most coins this size never get listed"))


def _num(v, default=0.0) -> float:
    try:
        return float(v) if v is not None else default
    except (TypeError, ValueError):
        return default


def _clamp(v: float) -> float:
    return max(0.0, min(100.0, v))


def _log_scale(v: float, lo: float, hi: float) -> float:
    """0 at `lo`, 100 at `hi`, logarithmic in between."""
    if v <= lo:
        return 0.0
    if v >= hi:
        return 100.0
    return _clamp(math.log(v / lo) / math.log(hi / lo) * 100)


def _linear_down(v: float, good: float, bad: float) -> float:
    """100 at or better than `good`, 0 at or worse than `bad` (lower is better)."""
    return _clamp((bad - v) / (bad - good) * 100)


def stage(mcap) -> dict:
    m = _num(mcap)
    for floor, sid, label in STAGES:
        if m >= floor:
            return {"id": sid, "label": label}
    return {"id": "early", "label": STAGES[-1][2]}


def prelisting_checks(c: dict, facts: dict | None, verdict: str | None) -> list[dict]:
    """Gates a coin must pass to be a candidate. `passed` is None when the fact is unknown
    (contract not checked yet) — the coin then goes to `unverified`, never to `items`."""
    f = facts or {}
    verified = bool(f.get("verified"))
    mcap, liq, age = _num(c.get("mcap")), _num(c.get("liquidity")), c.get("age_hours")
    exts = f.get("token_extensions") or []
    fee = _num(f.get("transfer_fee_bps"))
    sell_route, loss = f.get("exit_sell_route"), f.get("exit_round_trip_loss_pct")
    severe = [x["label"] for x in red_flags(c) if x["severe"]] if c else []

    def known(ok):
        return ok if verified else None

    if not verified:
        exit_ok, exit_val = None, "not checked"
    elif sell_route is False:
        exit_ok, exit_val = False, "no sell route"
    elif loss is not None:
        exit_ok, exit_val = _num(loss) <= MAX_EXIT_LOSS_PCT, f"{_num(loss):.1f}% round-trip loss"
    else:
        exit_ok, exit_val = True, "not quoted"      # route not quoted is not a failure

    return [
        {"id": "mint", "label": "Mint authority renounced", "kind": "safety",
         "value": "unknown" if not verified else ("renounced" if not f.get("mint_authority") else "still active"),
         "passed": known(not f.get("mint_authority"))},
        {"id": "freeze", "label": "No freeze authority", "kind": "safety",
         "value": "unknown" if not verified else ("none" if not f.get("freeze_authority") else "can freeze wallets"),
         "passed": known(not f.get("freeze_authority"))},
        {"id": "extensions", "label": "No risky token extensions or transfer fee", "kind": "safety",
         "value": "unknown" if not verified else (", ".join(exts) or (f"{fee:.0f} bps fee" if fee else "none")),
         "passed": known(not exts and not fee)},
        {"id": "exit", "label": f"Sellable (round-trip loss ≤ {MAX_EXIT_LOSS_PCT:.0f}%)", "kind": "safety",
         "value": exit_val, "passed": exit_ok},
        {"id": "verdict", "label": "Verdict not Avoid / Rug risk", "kind": "safety",
         "value": verdict or "none yet", "passed": verdict not in BAD_VERDICTS},
        {"id": "red_flags", "label": "No severe red flags", "kind": "safety",
         "value": "; ".join(severe) or "none", "passed": not severe},
        {"id": "mcap", "label": f"Market cap ≥ ${MIN_MCAP / 1e6:.0f}M", "kind": "size",
         "value": f"${mcap:,.0f}", "passed": mcap >= MIN_MCAP},
        {"id": "liquidity", "label": f"Liquidity ≥ ${MIN_LIQ / 1e3:.0f}K", "kind": "size",
         "value": f"${liq:,.0f}", "passed": liq >= MIN_LIQ},
        {"id": "age", "label": f"At least {MIN_AGE_H / 24:.0f} days old", "kind": "size",
         "value": "unknown" if age is None else f"{_num(age) / 24:.1f} days",
         "passed": age is not None and _num(age) >= MIN_AGE_H},
    ]


def score_factors(c: dict, facts: dict | None) -> list[dict]:
    """What the pre-listing score is made of: weighted 0–100 sub-scores and red-flag penalties."""
    f = facts or {}
    mcap, liq = _num(c.get("mcap")), _num(c.get("liquidity"))
    vol24 = _num(c.get("volume_24h"))
    holders = c.get("holders")
    top10 = f.get("top10_wallet_pct")
    bs = c.get("buy_share")
    turnover = vol24 / liq if liq > 0 else 0.0
    # volume 0.5–5× liquidity a day reads as real two-way trading; dead below, churn above
    trading = 0.0 if turnover <= 0 else (
        _clamp(turnover / 0.5 * 100) if turnover < 0.5 else 100.0 if turnover <= 5 else _clamp(100 - (turnover - 5) * 10))
    hg = c.get("holders_g_24h", c.get("holder_growth"))
    parts = [
        ("size", "Market cap toward listing size", 0.20, _log_scale(mcap, *MCAP_SCALE)),
        ("depth", "Deep liquidity", 0.15, _log_scale(liq, *LIQ_SCALE)),
        ("liq_ratio", "Liquidity large vs market cap", 0.10,
         _clamp(((liq / mcap if mcap > 0 else 0.0) - LIQ_RATIO_BAD) / (LIQ_RATIO_GOOD - LIQ_RATIO_BAD) * 100)),
        ("age", "Staying power (age)", 0.15, _log_scale(_num(c.get("age_hours")), *AGE_SCALE_H)),
        ("spread", "Holdings spread out (top 10 wallets)", 0.15,
         20.0 if top10 is None else _linear_down(_num(top10), TOP10_GOOD, TOP10_BAD)),
        ("holders", "Many holders", 0.10,
         20.0 if holders is None else (100.0 if c.get("holders_capped") else _log_scale(_num(holders), *HOLDERS_SCALE))),
        ("trading", "Real two-way trading", 0.05, trading),
        ("growth", "Holders growing", 0.05, 30.0 if hg is None else _clamp(50 + _num(hg) * 5)),
        ("buyers", "Buyers not outnumbered", 0.05, 30.0 if bs is None else _clamp((_num(bs) - 0.4) / 0.2 * 100)),
    ]
    out = [{"id": k, "label": l, "weight": w, "value": round(v, 1), "points": round(w * v, 1)} for k, l, w, v in parts]
    for x in red_flags(c):
        out.append({"id": x["id"], "label": x["label"], "weight": None, "value": None, "points": -x["penalty"]})
    return out


def prelisting_score(c: dict, facts: dict | None) -> float:
    return round(_clamp(sum(x["points"] for x in score_factors(c, facts))), 1)


def _row(c: dict, facts: dict | None, verdict: str | None, checks: list[dict]) -> dict:
    f = facts or {}
    return {**{k: c.get(k) for k in (
        "address", "symbol", "name", "image_url", "chain", "price", "mcap", "liquidity", "volume_24h",
        "price_change_h24", "holders", "holders_capped", "age_hours", "risk", "buy_share")},
        "top10_wallet_pct": f.get("top10_wallet_pct"), "facts_checked_at": f.get("checked_at"),
        "verdict": verdict, "stage": stage(c.get("mcap")),
        "score": prelisting_score(c, facts), "factors": score_factors(c, facts),
        "flags": [x["label"] for x in red_flags(c)], "checks": checks}


def prelisting_screen(cards: list[dict], facts: dict[str, dict], verdicts: dict[str, str],
                      limit: int = 30, min_score: float = 0.0) -> dict:
    """cards: card() dicts; facts: address -> contract facts; verdicts: address -> rating.

    items        — pass every gate, ranked by score
    unverified   — pass every known gate but the contract has not been checked yet
    growing      — safe so far, failing only on size (mcap / liquidity / age)"""
    items, unverified, growing = [], [], []
    for c in cards:
        a = c["address"]
        f, v = facts.get(a), verdicts.get(a)
        checks = prelisting_checks(c, f, v)
        failed = [k for k in checks if k["passed"] is False]
        unknown = [k for k in checks if k["passed"] is None]
        row = _row(c, f, v, checks)
        if row["score"] < min_score:
            continue
        if not failed and not unknown:
            items.append(row)
        elif not failed:
            unverified.append({**row, "unknown": [k["label"] for k in unknown]})
        elif all(k["kind"] == "size" for k in failed) and not unknown:
            growing.append({**row, "missed": [k["label"] for k in failed]})
    for lst in (items, unverified, growing):
        lst.sort(key=lambda r: r["score"], reverse=True)
    return {"items": items[:limit], "unverified": unverified[:limit], "growing": growing[:10],
            "passed": len(items), "unverified_count": len(unverified), "growing_count": len(growing),
            "checked": len(cards), "gates": [k["label"] for k in prelisting_checks({}, None, None)],
            "weights": [{"id": x["id"], "label": x["label"], "weight": x["weight"]}
                        for x in score_factors({}, None) if x["weight"] is not None]}
