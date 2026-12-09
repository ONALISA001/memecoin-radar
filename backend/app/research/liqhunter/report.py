"""Summarise a paper-test log (JSONL written by runner.py)."""
from __future__ import annotations

import json
import math
from collections import defaultdict
from pathlib import Path

from . import model
from .hawkes import fit_grid
from .runner import MIN_USD


def load(path: Path) -> list[dict]:
    rows = []
    with path.open(encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if line:
                try:
                    rows.append(json.loads(line))
                except json.JSONDecodeError:
                    pass   # a half-written last line from a killed run
    return rows


def brier(pairs: list[tuple[float, int]]) -> float | None:
    return sum((p - y) ** 2 for p, y in pairs) / len(pairs) if pairs else None


def book_stats(settles: list[dict]) -> dict:
    n = len(settles)
    pnl = sum(s["pnl"] for s in settles)
    staked = sum(s["staked"] for s in settles)
    wins = sum(1 for s in settles if s["side"] == s["outcome"])
    # rough 95% interval on mean P&L per trade
    mean = pnl / n if n else 0.0
    sd = math.sqrt(sum((s["pnl"] - mean) ** 2 for s in settles) / (n - 1)) if n > 1 else 0.0
    return {"trades": n, "wins": wins, "win_rate": round(wins / n, 3) if n else None,
            "pnl": round(pnl, 2), "staked": round(staked, 2),
            "roi": round(pnl / staked, 4) if staked else None,
            "pnl_per_trade": round(mean, 3),
            "ci95_per_trade": (round(mean - 1.96 * sd / math.sqrt(n), 3),
                               round(mean + 1.96 * sd / math.sqrt(n), 3)) if n > 1 else None}


def refit_k(decisions: list[dict], outcomes: dict[str, str]) -> dict:
    """Which drift k would have best explained the outcomes of triggered moments?
    Scored by log-loss; k=0 means the cascade signal adds nothing."""
    pts = [(d, 1 if outcomes[d["slug"]] == "up" else 0) for d in decisions if d.get("slug") in outcomes]
    if len(pts) < 5:
        return {"n": len(pts)}
    out = {}
    for k in (-1.0, -0.5, 0.0, 0.25, 0.5, 1.0, 2.0):
        ll = 0.0
        for d, y in pts:
            known = None   # not logged; only matters inside the last minute, which is excluded
            drift = model.drift_px(d["score"], d["mid"], d["sigma"], d["tau"], k)
            p = model.p_up(d["ref"], d["mid"], d["tau"], d["sigma"], known, drift)
            p = min(max(p, 1e-4), 1 - 1e-4)
            ll += -(y * math.log(p) + (1 - y) * math.log(1 - p))
        out[k] = round(ll / len(pts), 4)
    return {"n": len(pts), "logloss_by_k": out, "best_k": min(out, key=out.get)}


def summarize(rows: list[dict]) -> dict:
    by = defaultdict(list)
    for r in rows:
        by[r["type"]].append(r)
    outcomes = {r["slug"]: r["outcome"] for r in by["resolve"]}
    hours = (rows[-1]["ts"] - rows[0]["ts"]) / 3600 if len(rows) > 1 else 0.0

    # calibration: market mid vs our no-signal model at the fixed check time
    cal_mkt, cal_mod = [], []
    for c in by["calib"]:
        if c["slug"] in outcomes:
            y = 1 if outcomes[c["slug"]] == "up" else 0
            cal_mkt.append((c["pm_up_mid"], y))
            cal_mod.append((c["p_base"], y))

    # liquidation flow + Hawkes refit per asset (on the filtered events the trigger used)
    liqs = by["liq"]
    flow = {}
    fits = {}
    for a in sorted({l["asset"] for l in liqs}):
        al = [l for l in liqs if l["asset"] == a]
        used = sorted(l["t"] for l in al if l["usd"] >= MIN_USD.get(a, 2000))
        flow[a] = {"all": len(al), "used": len(used),
                   "by_venue": {v: sum(1 for l in al if l["venue"] == v) for v in ("binance", "bybit", "okx")}}
        if len(used) >= 20:
            t0 = used[0]
            prm, ll = fit_grid([t - t0 for t in used], used[-1] - t0 + 1)
            fits[a] = {"nu": round(prm.nu, 5), "K": prm.K, "c": prm.c, "p": prm.p,
                       "branching": round(prm.branching, 3)}

    settles = defaultdict(list)
    for s in by["settle"]:
        settles[s["book"]].append(s)

    return {
        "hours": round(hours, 2),
        "markets_seen": len({c["slug"] for c in by["calib"]}),
        "resolved": len(outcomes),
        "liquidations": flow,
        "hawkes_refit": fits,
        "triggers": len(by["trigger"]),
        "decisions": len(by["decision"]),
        "strategy": book_stats(settles["strategy"]),
        "control_no_signal": book_stats(settles["control"]),
        "calibration": {"n": len(cal_mkt), "brier_market": brier(cal_mkt), "brier_model": brier(cal_mod)},
        "signal_refit": refit_k(by["decision"], outcomes),
        "errors": len(by["error"]),
        "unsettled_trades": sum(1 for t in by["trade"]) - len(by["settle"]),
    }


def render(s: dict) -> str:
    st, ct, cal = s["strategy"], s["control_no_signal"], s["calibration"]
    lines = [
        f"Run length: {s['hours']} h | markets checked: {s['markets_seen']} | resolved: {s['resolved']}",
        f"Liquidations: {s['liquidations']}",
        f"Hawkes refit: {s['hawkes_refit'] or 'not enough events yet'}",
        f"Cascade triggers: {s['triggers']} | priced decisions: {s['decisions']}",
        "",
        f"STRATEGY (cascade + microprice): {st}",
        f"CONTROL  (same rule, no signal): {ct}",
        "",
        f"Calibration at the check time (lower Brier is better): market {cal['brier_market']} "
        f"vs our model {cal['brier_model']} over {cal['n']} markets",
        f"Signal refit (log-loss by drift k; k=0 = signal useless): {s['signal_refit']}",
        f"Errors logged: {s['errors']} | trades not yet settled: {s['unsettled_trades']}",
    ]
    return "\n".join(lines)
