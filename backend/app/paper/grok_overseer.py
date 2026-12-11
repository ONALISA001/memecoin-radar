"""Grok overseer: Grok reads the whole paper-trading system and makes the calls.

Every GROK_OVERSEER_INTERVAL_H hours (or on demand) Grok gets one briefing with everything the
app knows: every account's record and settings, both AIs' verdict scorecards, the main account's
post-mortem lessons, the supervisor's pending proposals and Grok's own recent decisions. It
replies with a summary, a decision on each pending proposal, and up to MAX_ACTIONS changes of its
own (start a challenger, retire a strategy, change a main-account setting).

How far a decision goes on its own is decided HERE, in code, never by the model (tier()):

  auto      carried out by Grok, logged with its reason, undoable for 72h
  approve   waits for the owner, with Grok's recommendation attached
  locked    refused: outside the allowed settings or bounds, or protected

Mode (owner switch in the app; GROK_OVERSEER_MODE is the starting value):
  off       Grok doesn't run
  advise    every decision waits for the owner
  limited   Strategy Lab changes are automatic; main account and safety settings wait
  full      main-account changes are automatic too; safety settings still wait
On top: at most GROK_OVERSEER_MAX_AUTO automatic actions per review and
GROK_OVERSEER_MAX_AUTO_DAY per 24h; past that, decisions wait for the owner.
Never Grok's, in any mode: real money, API keys, AI budgets, the verdict safety gate, starting
capital, retiring the baseline yardstick. Simulation with virtual funds only.
"""
from __future__ import annotations

import asyncio
import datetime as dt
import json
import logging
import time

from sqlalchemy import func, select

from .. import config
from ..models import DataSource, DemoAccount, StrategyProposal
from . import config as PC
from . import engine as PE
from . import lab as LAB
from . import postmortem as PM
from . import supervisor as SUP

log = logging.getLogger("radar.overseer")
MODES = ("off", "advise", "limited", "full")
MAX_ACTIONS = 3
STATE = "grok_overseer"          # DataSource row holding mode + last review

# Settings Grok may change, with hard bounds. Anything else is locked.
BOUNDS: dict[str, tuple] = {
    "min_confidence": (40, 90), "min_liquidity_usd": (5_000, 500_000), "min_volume_24h_usd": (5_000, 5_000_000),
    "min_mcap_usd": (10_000, 50_000_000), "min_bullish_signals": (0, 6),
    "take_profit_pct": (10, 300), "trailing_stop_pct": (0, 40), "max_hold_hours": (1, 72),
    "confidence_collapse_pts": (5, 60), "sell_pressure_exit": (30, 95),
    "min_token_age_h": (0, 168), "max_token_age_h": (0, 720), "max_top10_wallet_pct": (0, 100),
    "max_vol_liq_ratio": (0, 100), "max_chase_pct_1h": (0, 500), "min_buy_share_pct": (0, 90),
    "breakeven_at_pct": (0, 100), "trail_activate_pct": (0, 100),
    "verdict_filter": (0, 2), "verdict_max_age_h": (1, 24), "verdict_sizing": (0, 1),
    "verdict_ai_only": (0, 1), "verdict_grok_only": (0, 1),
    "min_momentum": (0, 95), "momentum_confirm_readings": (0, 6), "min_volume_accel_pct": (0, 500),
    "max_entry_sell_pressure": (0, 95), "min_market_breadth_pct": (0, 90),
    "momentum_exit_below": (0, 90), "time_stop_hours": (0, 48), "time_stop_min_gain_pct": (0, 50),
    "reentry_cooldown_h": (0, 72), "priority_min_score": (30, 95), "winners_min_win_rate": (40, 90),
    "sol_regime_filter": (0, 2), "max_round_trip_cost_pct": (0, 15), "creator_filter": (0, 2),
    # safety settings: allowed, but a change ALWAYS waits for the owner
    "stop_loss_pct": (3, 40), "max_daily_loss_pct": (2, 20), "max_drawdown_pct": (5, 40),
    "max_loss_per_trade_pct": (0.25, 3), "max_consecutive_losses": (2, 10),
    "max_position_usd": (50, 2_000), "max_position_pct": (0.5, 10), "max_exposure_pct": (5, 60),
    "min_cash_reserve_pct": (10, 80), "max_open_positions": (1, 15), "max_risk_score": (30, 85),
    "block_bad_verdicts": (0, 1), "verdict_exit": (0, 1), "liquidity_exit_pct": (-60, -5),
    "no_price_exit_h": (1, 24),
}
SAFETY = {"stop_loss_pct", "max_daily_loss_pct", "max_drawdown_pct", "max_loss_per_trade_pct",
          "max_consecutive_losses", "max_position_usd", "max_position_pct", "max_exposure_pct",
          "min_cash_reserve_pct", "max_open_positions", "max_risk_score", "block_bad_verdicts",
          "verdict_exit", "liquidity_exit_pct", "no_price_exit_h"}
BOOLISH = {k for k, v in PC.DEFAULT_SETTINGS.items() if isinstance(v, bool)}


# ---------------------------------------------------------------- state (mode, last review)
def _state_row(db) -> DataSource:
    row = db.execute(select(DataSource).where(DataSource.name == STATE)).scalar_one_or_none()
    if row is None:
        row = DataSource(name=STATE, kind="ai", status="ok", meta_json={})
        db.add(row)
        db.flush()
    return row


def get_state(db) -> dict:
    meta = dict(_state_row(db).meta_json or {})
    mode = meta.get("mode") or config.GROK_OVERSEER_MODE
    meta["mode"] = mode if mode in MODES else "advise"
    return meta


def _save_state(db, **kw) -> dict:
    row = _state_row(db)
    row.meta_json = {**(row.meta_json or {}), **kw}
    db.flush()
    return row.meta_json


def set_mode(db, mode: str) -> dict:
    if mode not in MODES:
        raise ValueError(f"mode must be one of {', '.join(MODES)}")
    return _save_state(db, mode=mode, mode_changed_ts=int(time.time()))


# ---------------------------------------------------------------- the rules (code, not the model)
def check_change(change: dict) -> tuple[dict, list[str], bool]:
    """(clean change, problems, touches_safety). A problem makes the action locked."""
    clean, problems = {}, []
    for k, v in (change or {}).items():
        if k not in BOUNDS:
            problems.append(f"{k} is not a setting Grok may change")
            continue
        lo, hi = BOUNDS[k]
        try:
            num = float(v)
        except (TypeError, ValueError):
            problems.append(f"{k}={v!r} is not a number")
            continue
        if not lo <= num <= hi:
            problems.append(f"{k}={v} is outside {lo}–{hi}")
            continue
        default = PC.DEFAULT_SETTINGS.get(k)
        clean[k] = bool(num) if k in BOOLISH else int(num) if isinstance(default, int) else num
    return clean, problems, any(k in SAFETY for k in clean)


def tier(mode: str, kind: str, change: dict | None, account: DemoAccount | None, main_id: int) -> tuple[str, str]:
    """(auto | approve | locked, why). Decided in code from the mode and the change itself."""
    if account is None:
        return "locked", "unknown account"
    if kind == "retire" and account.strategy_key in SUP.PROTECTED:
        return "locked", "the baseline yardstick is never retired"
    if kind in ("retire", "promote", "challenger") and account.id == main_id:
        return "locked", "the main account isn't a Strategy Lab strategy"
    if kind == "fix_main" and account.id != main_id:
        return "locked", "fix_main only applies to the main account"
    touches_safety = False
    if change:
        _, problems, touches_safety = check_change(change)
        if problems:
            return "locked", "; ".join(problems)
    if mode == "advise":
        return "approve", "advise mode: you decide everything"
    if touches_safety:
        return "approve", "changes a safety setting: always yours to approve"
    if kind == "fix_main":
        return ("auto", "full mode: main-account change") if mode == "full" else \
               ("approve", "main-account change: yours to approve in limited mode")
    return "auto", "Strategy Lab change"


def auto_used_24h(db, user_id: int, now: int) -> int:
    return db.execute(select(func.count()).select_from(StrategyProposal).where(
        StrategyProposal.user_id == user_id, StrategyProposal.decided_by == "grok",
        StrategyProposal.status.in_(("approved", "undone")),
        StrategyProposal.decided_ts >= now - 86400)).scalar() or 0


# ---------------------------------------------------------------- the briefing ("everything")
def _non_default(settings: dict) -> dict:
    return {k: v for k, v in settings.items()
            if k in PC.DEFAULT_SETTINGS and v != PC.DEFAULT_SETTINGS[k] and k != "starting_capital"}


def briefing(db, user_id: int, market: dict, now: int) -> dict:
    from ..services import outcomes as OC
    main = PE.get_or_create_account(db, user_id)
    accts = [a for a in SUP._all_lab(db, user_id) if a.active]
    keep = ("trades", "win_rate_pct", "return_pct", "profit_factor", "max_drawdown_pct", "edge", "open_positions")

    def acct_info(a, is_main=False):
        st = LAB._stats(db, a, market)
        return {"account_id": a.id, "name": SUP._name(db, a), "main": is_main,
                "protected": is_main or a.strategy_key in SUP.PROTECTED,
                "stats": {k: st.get(k) for k in keep if k in st},
                "settings_changed_from_default": _non_default(PE.settings_for(a))}
    try:
        sc = OC.scorecard(db, 7)
        score = {"judged_at_h": sc.get("judge_h"),
                 "by_source": {s: {k: v.get(k) for k in ("scored", "hit_rate", "avg_ret_judged", "rug_rate")}
                               for s, v in sc["by_source"].items()},
                 "by_rating": {r: {k: v.get(k) for k in ("scored", "hit_rate", "avg_ret_judged", "rug_rate")}
                               for r, v in sc["by_rating"].items()}}
    except Exception:            # never let one source block the review
        score = None
    msettings = PE.settings_for(main)
    lessons = [{k: s.get(k) for k in ("setting", "current", "suggested", "why", "tradeoff")}
               for s in (PM.summary(db, main.id, msettings, now=now).get("suggestions") or [])[:4]]
    pending = db.execute(select(StrategyProposal).where(
        StrategyProposal.user_id == user_id, StrategyProposal.status == "pending")
        .order_by(StrategyProposal.id)).scalars().all()
    mine = db.execute(select(StrategyProposal).where(
        StrategyProposal.user_id == user_id, StrategyProposal.origin == "grok")
        .order_by(StrategyProposal.id.desc()).limit(8)).scalars().all()
    # Rules first: if anything has to be trimmed it is account detail, never what Grok may do.
    return {
        "now_utc": dt.datetime.utcfromtimestamp(now).isoformat(timespec="minutes"),
        "allowed_settings": {k: list(v) for k, v in BOUNDS.items()},
        "safety_settings_need_owner": sorted(SAFETY),
        "main_account": acct_info(main, True),
        "lab_accounts": [acct_info(a) for a in accts],
        "verdict_scorecard_7d": score,
        "main_account_postmortem_lessons": lessons,
        "pending_proposals": [{"proposal_id": p.id, "kind": p.kind, "title": p.title, "reason": p.reason,
                               "account_id": p.account_id,
                               "change": (p.change_json or {}).get("diff") if p.change_json else None,
                               "evidence": p.evidence_json} for p in pending],
        "your_recent_decisions": [{"title": p.title, "status": p.status, "decided_by": p.decided_by,
                                   "reason": (p.grok_json or {}).get("reason")} for p in mine],
    }


BRIEF_MAX_CHARS = 40000


def fit_briefing(brief: dict, limit: int = BRIEF_MAX_CHARS) -> str:
    """The briefing as valid JSON within `limit` characters. Trims the least useful detail first
    (settings of small-sample Lab accounts, proposal evidence, then the smallest Lab accounts),
    never the rules (allowed_settings, safety settings), the main account or pending proposals."""
    def dump(b):
        return json.dumps(b, default=str)

    out = dump(brief)
    if len(out) <= limit:
        return out
    b = json.loads(out)                       # deep copy
    labs = b.get("lab_accounts") or []
    trades = lambda a: (a.get("stats") or {}).get("trades") or 0
    steps = [
        lambda: [a.pop("settings_changed_from_default", None) for a in labs if trades(a) < 30],
        lambda: [a.pop("settings_changed_from_default", None) for a in labs],
        lambda: [p.pop("evidence", None) for p in b.get("pending_proposals") or []],
        lambda: b.update(your_recent_decisions=(b.get("your_recent_decisions") or [])[:3]),
        lambda: b.pop("main_account_postmortem_lessons", None),
    ]
    for step in steps:
        step()
        out = dump(b)
        if len(out) <= limit:
            return out
    # still too big: keep the Lab accounts with the most trades
    labs.sort(key=trades, reverse=True)
    while labs and len(out) > limit:
        labs.pop()
        b["lab_accounts_dropped_for_space"] = b.get("lab_accounts_dropped_for_space", 0) + 1
        out = dump(b)
    return out


SYSTEM = (
    "You are the OVERSEER of a paper-trading research system for Solana meme coins (virtual funds only; "
    "never real money). You get one JSON briefing with everything the system knows. Your job: keep what "
    "works, stop what loses, and test careful improvements. Use ONLY the numbers given; never invent any. "
    "Small samples (under ~30 trades) are noise: prefer testing a change as a challenger over changing a "
    "live strategy, and prefer no action over a guess. Meme coins are extremely risky and most go to zero.\n"
    "Reply with ONE JSON object only:\n"
    '{"summary": "max 80 words: state of the system and what you did",\n'
    ' "decisions": [{"proposal_id": 1, "decision": "approve|reject|defer", "reason": "max 30 words"}],\n'
    ' "actions": [{"kind": "challenger|retire|fix_main", "account_id": 1, '
    '"change": {"setting": 0}, "reason": "max 40 words citing numbers", "confidence": "low|medium|high"}]}\n'
    "Rules: decide every pending proposal. At most 3 actions. challenger = a copy of a Strategy Lab account "
    "with your change (the original keeps trading); retire = stop a losing Strategy Lab account (no change; "
    "never one marked protected: the baseline is the yardstick everything else is measured against); "
    "fix_main = change the main account's settings. Only use settings and ranges from allowed_settings. "
    "Changes to safety_settings_need_owner always wait for the owner. Don't repeat your_recent_decisions."
)


# ---------------------------------------------------------------- one review
_RUNNING: set[int] = set()       # users with a review in progress (one at a time)


def is_running(user_id: int) -> bool:
    return user_id in _RUNNING


def _prepare(session_factory, user_id: int, market: dict, now: int):
    with session_factory() as db:
        mode = get_state(db)["mode"]
        if mode == "off":
            return None
        return mode, briefing(db, user_id, market, now)


async def review(session_factory, user_id: int, market: dict, llm, model: str,
                 now: int | None = None) -> dict:
    """Brief Grok, apply its decisions through tier(), log everything. Raises LLMError.
    The database and backtest work runs in a worker thread so the API stays responsive."""
    from ..providers.llm import extract_json
    now = now or int(time.time())
    if user_id in _RUNNING:
        return {"status": "busy"}
    _RUNNING.add(user_id)
    try:
        prep = await asyncio.to_thread(_prepare, session_factory, user_id, market, now)
        if prep is None:
            return {"status": "off"}
        mode, brief = prep
        raw = await llm.complete(SYSTEM, "BRIEFING:\n" + fit_briefing(brief), model, 1500)
        out = extract_json(raw, want_key="summary")
        return await asyncio.to_thread(_apply, session_factory, user_id, market, mode, out, now)
    finally:
        _RUNNING.discard(user_id)


def _apply(session_factory, user_id: int, market: dict, mode: str, out: dict, now: int) -> dict:
    res = {"mode": mode, "summary": str(out.get("summary") or "")[:600], "auto": [], "waiting": [],
           "rejected": [], "locked": [], "deferred": 0}
    with session_factory() as db:
        main = PE.get_or_create_account(db, user_id)
        auto_left = max(0, min(config.GROK_OVERSEER_MAX_AUTO,
                               config.GROK_OVERSEER_MAX_AUTO_DAY - auto_used_24h(db, user_id, now)))

        def gate(kind, change, acct):
            t, why = tier(mode, kind, change, acct, main.id)
            nonlocal auto_left
            if t == "auto":
                if auto_left <= 0:
                    return "approve", "Grok's automatic-action limit is used up; yours to approve"
                auto_left -= 1
            return t, why

        # 1) the supervisor's pending proposals
        pending = {p.id: p for p in db.execute(select(StrategyProposal).where(
            StrategyProposal.user_id == user_id, StrategyProposal.status == "pending")).scalars().all()}
        for d in out.get("decisions") or []:
            try:
                p = pending.get(int(d.get("proposal_id")))
            except (TypeError, ValueError):
                p = None
            decision = str(d.get("decision", "")).lower()
            if p is None or decision not in ("approve", "reject", "defer"):
                continue
            reason = str(d.get("reason") or "")[:300]
            change = (p.change_json or {}).get("diff") if p.kind in ("challenger", "fix_main") else None
            t, why = tier(mode, p.kind, change, db.get(DemoAccount, p.account_id), main.id)
            if decision == "defer":
                p.grok_json = {"decision": "defer", "reason": reason, "ts": now}
                res["deferred"] += 1
                continue
            if t == "auto" and decision == "approve":
                t, why = gate(p.kind, change, db.get(DemoAccount, p.account_id))
            p.grok_json = {"decision": decision, "reason": reason, "tier": t, "why": why, "ts": now}
            if t == "auto":
                SUP.decide(db, user_id, p.id, decision == "approve", now, by="grok")
                (res["auto"] if decision == "approve" else res["rejected"]).append(p.title)
            else:
                res["waiting"].append(f"{p.title} (Grok: {decision})")

        # 2) Grok's own actions
        for a in (out.get("actions") or [])[:MAX_ACTIONS]:
            kind = str(a.get("kind", "")).lower()
            if kind not in ("challenger", "retire", "fix_main"):
                continue
            try:
                acct = db.get(DemoAccount, int(a.get("account_id")))
            except (TypeError, ValueError):
                acct = None
            if acct is not None and acct.user_id != user_id:
                acct = None
            raw_change = a.get("change") if isinstance(a.get("change"), dict) else {}
            change, _, _ = check_change(raw_change)
            reason = str(a.get("reason") or "")[:400]
            conf = str(a.get("confidence") or "low").lower()
            t, why = tier(mode, kind, raw_change if kind != "retire" else None, acct, main.id)
            if t != "locked" and kind != "retire" and not change:
                t, why = "locked", "no change given"
            if t == "locked":
                res["locked"].append(f"{kind}: {why}")
                continue
            name = SUP._name(db, acct)
            fp = SUP._fp("grok", kind, acct.id, change)
            if fp in SUP._recent_fps(db, user_id, now):
                continue
            evidence: dict = {"grok_confidence": conf}
            change_json = None
            if kind == "challenger":
                parent = dict(acct.settings_json or {})
                try:
                    evidence["backtest"] = SUP._backtest_check(db, parent, change, now)
                except Exception:          # the backtester must never block a decision
                    evidence["backtest"] = None
                bt = evidence["backtest"]
                if bt and bt["enough_data"] and not bt["not_worse"] and t == "auto":
                    t, why = "approve", "did worse on past data: yours to approve"
                change_json = {"settings": {**parent, **change}, "diff": change}
                title = f"Grok: test {name} with " + ", ".join(f"{k.replace('_', ' ')} → {v}" for k, v in change.items())
            elif kind == "retire":
                st = LAB._stats(db, acct, market)
                if (st.get("trades") or 0) < SUP.PARENT_MIN_TRADES and t == "auto":
                    t, why = "approve", f"fewer than {SUP.PARENT_MIN_TRADES} trades: yours to approve"
                evidence["stats"] = {k: st.get(k) for k in ("trades", "win_rate_pct", "return_pct",
                                                             "profit_factor", "max_drawdown_pct")}
                title = f"Grok: retire {name}"
            else:
                change_json = {"diff": change}
                title = "Grok: main account " + ", ".join(f"{k.replace('_', ' ')} → {v}" for k, v in change.items())
            if t == "auto":
                t, why = gate(kind, change, acct)
            p = StrategyProposal(user_id=user_id, created_ts=now, kind=kind, fingerprint=fp, account_id=acct.id,
                                 title=title[:160], reason=reason or "Grok overseer decision.",
                                 evidence_json=evidence, change_json=change_json, status="pending", origin="grok",
                                 grok_json={"decision": "approve", "reason": reason, "tier": t, "why": why,
                                            "confidence": conf, "ts": now})
            db.add(p)
            db.flush()
            if t == "auto":
                SUP.decide(db, user_id, p.id, True, now, by="grok")
                res["auto"].append(p.title)
            else:
                res["waiting"].append(p.title)
        _save_state(db, last_review_ts=now, last_summary=res["summary"], last_error=None,
                    last_result={k: res[k] for k in ("auto", "waiting", "rejected", "locked", "deferred")})
        db.commit()
    return res


def format_telegram(res: dict) -> str | None:
    import html
    if not (res.get("auto") or res.get("waiting")):
        return None
    e = lambda x: html.escape(str(x), quote=False)  # noqa: E731
    lines = ["🤖 <b>Grok overseer</b> <i>(paper trading, virtual funds)</i>", e(res.get("summary") or "")]
    lines += ["✅ Did: " + e(t) for t in res.get("auto", [])[:5]]
    lines += ["⏳ Needs your approval: " + e(t) for t in res.get("waiting", [])[:5]]
    lines.append("Undo anything from the Strategy supervisor panel within 72h.")
    return "\n".join(lines)


_LAST: dict[int, int] = {}
_TASKS: set = set()              # keep background reviews referenced until they finish


def _record_error(session_factory, msg: str) -> None:
    with session_factory() as db:
        _save_state(db, last_error=msg[:200], last_error_ts=int(time.time()))
        db.commit()


def _notify(res: dict) -> None:
    if not config.GROK_OVERSEER_TELEGRAM or config.TELEGRAM_PAPER_ONLY:
        return
    from ..engine import telegram
    text = format_telegram(res)
    if text and telegram.is_configured():
        telegram.send_text(text[:telegram.MAX_LEN])


def run_now(session_factory, user_id: int, market: dict, llm=None) -> bool:
    """Start a review in the background (the "Run now" button) and return at once: a review
    takes longer than the 30 s the web proxy waits. False if one is already running."""
    from ..providers import llm as llm_mod
    if user_id in _RUNNING:
        return False
    client = llm or llm_mod.grok_client(timeout=config.GROK_OVERSEER_TIMEOUT_S)

    async def go():
        try:
            res = await review(session_factory, user_id, market, client, config.GROK_JUDGE_MODEL)
            if res.get("status") is None:
                await asyncio.to_thread(_notify, res)
        except Exception as exc:  # noqa: BLE001  recorded for the panel, never raised into the loop
            log.warning("Grok overseer run failed for user %s: %s", user_id, exc)
            msg = str(exc) if isinstance(exc, llm_mod.LLMError) else f"{type(exc).__name__}: {exc}"
            await asyncio.to_thread(_record_error, session_factory, msg)
    task = asyncio.get_running_loop().create_task(go())
    _TASKS.add(task)
    task.add_done_callback(_TASKS.discard)
    return True


async def run_scheduled(session_factory, market: dict, interval_h: float, llm=None) -> dict:
    """Ingestion hook: one Grok review per owner at most every interval_h hours."""
    from ..models import User
    from ..providers import llm as llm_mod
    now = int(time.time())
    with session_factory() as db:
        if get_state(db)["mode"] == "off":
            return {"status": "off"}
        last = get_state(db).get("last_review_ts") or 0
        users = [u for (u,) in db.execute(select(DemoAccount.user_id).where(
            DemoAccount.strategy_key.isnot(None), DemoAccount.active == True).distinct()).all()  # noqa: E712
                 if db.get(User, u) is not None]
    out = {"reviewed": 0}
    llm = llm or llm_mod.grok_client(timeout=config.GROK_OVERSEER_TIMEOUT_S)
    for uid in users:
        if now - max(_LAST.get(uid, 0), last) < interval_h * 3600:
            continue
        _LAST[uid] = now
        try:
            res = await review(session_factory, uid, market, llm, config.GROK_JUDGE_MODEL, now)
        except llm_mod.LLMError as exc:
            log.warning("Grok overseer failed for user %s: %s", uid, exc)
            out["error"] = str(exc)[:160]
            # retry after GROK_OVERSEER_RETRY_MIN, not a whole interval later
            _LAST[uid] = now - int(interval_h * 3600) + int(config.GROK_OVERSEER_RETRY_MIN * 60)
            await asyncio.to_thread(_record_error, session_factory, str(exc))
            continue
        if res.get("status"):          # busy (a "Run now" review is in progress) or off
            continue
        out["reviewed"] += 1
        out.setdefault("results", []).append({k: res.get(k) for k in ("auto", "waiting", "locked")})
        await asyncio.to_thread(_notify, res)
    return out
