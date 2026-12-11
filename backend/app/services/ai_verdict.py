"""Schedules AI verdicts, stores them, and sends the Telegram follow-up.

Who gets a verdict each tick (actively tracked real tokens only):
  * never judged, or the evidence changed materially (and the last verdict is at least
    VERDICT_MIN_GAP_MIN old), or the last verdict is older than VERDICT_REFRESH_HOURS
  * launch-alerted coins first, then never-judged, then by Trend Score
Gate verdicts (RUG_RISK / REVIEW) and rule verdicts are free. LLM debates are limited to
VERDICT_LLM_PER_TICK per tick and VERDICT_DAILY_LLM_MAX per 24 h; over the cap the
rule-based verdict is used and labelled as such.
"""
from __future__ import annotations

import asyncio
import datetime as dt
import html
import logging
import time

from sqlalchemy import func, select

from .. import config
from ..engine import telegram
from ..engine import verdict as V
from ..models import Token, TokenVerdict, TrendScore
from ..providers import llm as llm_mod
from .contract_facts import is_mock, latest_contract_facts

log = logging.getLogger("radar.verdict")
ACTIVE_WINDOW_S = 900          # a TrendScore within 15 min = actively tracked
GROK = "grok"                  # source of Grok's independent verdicts (never the main verdict)
MAIN_SOURCES = ("llm", "rules", "gate")


def _naive(d):
    return d.replace(tzinfo=None) if d is not None and d.tzinfo else d


def latest_verdicts(db, token_ids: list[int], source: str | None = None) -> dict[int, TokenVerdict]:
    """Latest main verdict per token (Grok's excluded), or the latest from `source` only."""
    if not token_ids:
        return {}
    which = TokenVerdict.source == source if source else TokenVerdict.source != GROK
    sub = (select(TokenVerdict.token_id, func.max(TokenVerdict.id).label("mid"))
           .where(TokenVerdict.token_id.in_(token_ids), which).group_by(TokenVerdict.token_id).subquery())
    rows = db.execute(select(TokenVerdict).join(sub, TokenVerdict.id == sub.c.mid)).scalars().all()
    return {r.token_id: r for r in rows}


def _launch_expected(token: Token, facts: dict) -> bool:
    """True if launch forensics should exist (recent launch, enabled, not hard-failed)."""
    if not config.LAUNCH_FORENSICS_ENABLED or not token.token_created_at:
        return False
    age_h = (time.time() * 1000 - token.token_created_at) / 3.6e6
    return age_h <= min(V.LAUNCH_RECENT_H, config.LAUNCH_FORENSICS_MAX_AGE_H)


def collect(db, now: dt.datetime | None = None) -> list[dict]:
    """Tokens due for a verdict, best first, with their evidence."""
    now = now or dt.datetime.utcnow()
    cutoff = int(time.time()) - ACTIVE_WINDOW_S
    sub = (select(TrendScore.token_id, func.max(TrendScore.ts).label("mts"))
           .where(TrendScore.kind == "live", TrendScore.ts >= cutoff).group_by(TrendScore.token_id).subquery())
    scores = db.execute(select(TrendScore).join(sub, (TrendScore.token_id == sub.c.token_id)
                                                & (TrendScore.ts == sub.c.mts))).scalars().all()
    by_tok = {s.token_id: s for s in scores}
    tokens = [t for t in db.execute(select(Token).where(Token.id.in_(list(by_tok)))).scalars().all()
              if not is_mock(t)]
    facts = latest_contract_facts(db, tokens)
    last = latest_verdicts(db, [t.id for t in tokens])
    llm_on = llm_mod.enabled()
    due = []
    for t in tokens:
        ev = V.build_evidence(t, facts[t.id], by_tok[t.id])
        h = V.evidence_hash(ev)
        prev = last.get(t.id)
        llm_only = False
        if prev is not None:
            age_min = (now - _naive(prev.created_at)).total_seconds() / 60 if prev.created_at else 1e9
            fresh = age_min < config.VERDICT_REFRESH_HOURS * 60 and (prev.evidence_hash == h or age_min < config.VERDICT_MIN_GAP_MIN)
            if fresh:
                # A rules verdict given while the AI queue was busy gets its AI review later,
                # on the same evidence. Gate verdicts (rug / review) never need one.
                if not (llm_on and prev.source == "rules" and prev.evidence_hash == h):
                    continue
                llm_only = True
        prio = (1 if llm_only else 0, 0 if t.launch_alert == "sent" else 1, 0 if prev is None else 1,
                -(by_tok[t.id].trend or 0))
        due.append({"prio": prio, "token": t, "evidence": ev, "hash": h, "llm_only": llm_only,
                    "launch_expected": _launch_expected(t, facts[t.id]), "score": by_tok[t.id]})
    due.sort(key=lambda d: d["prio"])
    return due


def llm_used_24h(db) -> int:
    since = dt.datetime.utcnow() - dt.timedelta(hours=24)
    return db.execute(select(func.count()).select_from(TokenVerdict).where(
        TokenVerdict.source == "llm", TokenVerdict.created_at >= since)).scalar() or 0


def _store(db, item: dict, out: dict, model: str | None) -> TokenVerdict:
    s = ((item["score"].components_json or {}).get("summary") or {})
    row = TokenVerdict(token_id=item["token"].id, rating=out["rating"], confidence=out.get("confidence"),
                       source=out["source"], reason=out.get("reason"),
                       positives_json=out.get("positives") or [], risks_json=out.get("risks") or [],
                       bull=out.get("bull"), bear=out.get("bear"), llm_rating=out.get("llm_rating"),
                       model=model, evidence_json=item["evidence"], evidence_hash=item["hash"],
                       price_at=s.get("price"), mcap_at=s.get("mcap"), liquidity_at=s.get("liquidity"),
                       created_at=dt.datetime.utcnow())
    db.add(row)
    return row


async def run_verdicts(session_factory, llm=None) -> dict:
    if not config.VERDICT_ENABLED:
        return {"status": "disabled"}
    with session_factory() as db:
        due = collect(db)
        llm_left = max(0, config.VERDICT_DAILY_LLM_MAX - llm_used_24h(db))
        record = None
        if config.VERDICT_TRACK_RECORD and due:
            from .outcomes import track_record_text
            try:
                record = track_record_text(db)
            except Exception:          # never let the memory block a verdict
                record = None
    use_llm = llm_mod.enabled() or llm is not None
    llm = llm or (llm_mod.LLMClient() if use_llm else None)
    res = {"due": len(due), "gate": 0, "rules": 0, "llm": 0, "llm_errors": 0}
    llm_budget = min(config.VERDICT_LLM_PER_TICK, llm_left) if use_llm else 0
    free_budget = config.VERDICT_RULES_PER_TICK
    for item in due:
        missing = V.missing_checks(item["evidence"], item["launch_expected"])
        out, model = V.gate(item["evidence"], item["launch_expected"]), None
        if out is None:
            if llm_budget > 0:
                llm_budget -= 1
                try:
                    out = await V.debate(item["evidence"], llm, config.LLM_QUICK_MODEL, config.LLM_JUDGE_MODEL,
                                         track_record=record)
                    model = config.LLM_JUDGE_MODEL
                    res["llm"] += 1
                    if missing:
                        out["reason"] += " Provisional: waiting for " + ", ".join(missing) + "."
                except llm_mod.LLMError as exc:
                    res["llm_errors"] += 1
                    # the raw error goes to the log, never into user-facing verdict text
                    log.warning("AI verdict failed for token %s: %s", item["token"].id, exc)
                    res.setdefault("llm_error", str(exc)[:160])
                    if item["llm_only"]:
                        continue    # keep the existing rules verdict
                    out = V.rules_verdict(item["evidence"], missing)
                    out["reason"] += " (AI review unavailable; rule-based verdict)"
            elif item["llm_only"]:
                continue            # already has a rules verdict; wait for an AI slot
            elif use_llm and llm_left <= 0:
                out = V.rules_verdict(item["evidence"], missing)
                out["reason"] += " (daily AI budget used; rule-based verdict)"
            elif use_llm:
                # No AI slot this tick: give a rules verdict now so the coin is never left
                # without a call; the AI reviews it on a later tick (llm_only above).
                out = V.rules_verdict(item["evidence"], missing)
                out["reason"] += " (AI review queued)"
            else:
                out = V.rules_verdict(item["evidence"], missing)
        if out["source"] != "llm":
            if free_budget <= 0:
                continue
            free_budget -= 1
            res[out["source"]] += 1
        with session_factory() as db:
            _store(db, item, out, model)
            db.commit()
    if llm is not None:
        res["llm_calls"] = getattr(llm, "calls", 0)
    if llm_mod.grok_enabled():
        res["grok"] = await run_grok_verdicts(session_factory)
    if config.VERDICT_TELEGRAM:
        res["telegram"] = await asyncio.to_thread(send_followups, session_factory)
    return res


# ---------------------------------------------------------------- Grok (second AI)
def grok_used_24h(db) -> int:
    since = dt.datetime.utcnow() - dt.timedelta(hours=24)
    return db.execute(select(func.count()).select_from(TokenVerdict).where(
        TokenVerdict.source == GROK, TokenVerdict.created_at >= since)).scalar() or 0


def collect_grok(db, now: dt.datetime | None = None) -> list[TokenVerdict]:
    """Main verdicts (AI or rules, within VERDICT_REFRESH_HOURS) that Grok hasn't judged on the
    same evidence yet, newest first. Gate verdicts are deterministic: no second opinion needed.
    Grok sees exactly the evidence the main verdict saw, so the two are a fair head-to-head."""
    now = now or dt.datetime.utcnow()
    since = now - dt.timedelta(hours=config.VERDICT_REFRESH_HOURS)
    sub = (select(TokenVerdict.token_id, func.max(TokenVerdict.id).label("mid"))
           .where(TokenVerdict.source != GROK).group_by(TokenVerdict.token_id).subquery())
    mains = db.execute(select(TokenVerdict).join(sub, TokenVerdict.id == sub.c.mid).where(
        TokenVerdict.source.in_(("llm", "rules")), TokenVerdict.created_at >= since)
        .order_by(TokenVerdict.id.desc())).scalars().all()
    if not mains:
        return []
    done = set(db.execute(select(TokenVerdict.token_id, TokenVerdict.evidence_hash).where(
        TokenVerdict.source == GROK, TokenVerdict.token_id.in_([m.token_id for m in mains]))).all())
    toks = {t.id: t for t in db.execute(select(Token).where(
        Token.id.in_([m.token_id for m in mains]))).scalars().all()}
    return [m for m in mains if (m.token_id, m.evidence_hash) not in done
            and m.evidence_json and m.token_id in toks and not is_mock(toks[m.token_id])]


X_PROMPT = (
    "Search X for posts from the last {days} days about the Solana meme coin ${symbol}, mint address {address}. "
    "Match on the mint address or the exact ticker in a Solana / meme coin context; ignore other coins that share "
    "the ticker. Then reply with ONE JSON object only, no other text:\n"
    '{{"mentions": "none|few|some|many", "trend": "rising|flat|falling|unknown", '
    '"tone": "bullish|mixed|bearish|unknown", "promo_share": "low|medium|high|unknown", '
    '"rug_warnings": false, "kol_accounts": ["max 5 handles of large accounts posting it"], '
    '"notes": "max 50 words: what people are saying, incl. any scam / rug / dev-dump claims"}}\n'
    "promo_share = how much looks paid, shilled, bot-like or copy-pasted. Use none / unknown when you find "
    "nothing; never guess.")
X_ENUMS = {"mentions": ("none", "few", "some", "many"), "trend": ("rising", "flat", "falling", "unknown"),
           "tone": ("bullish", "mixed", "bearish", "unknown"), "promo_share": ("low", "medium", "high", "unknown")}


async def x_social(llm, symbol: str | None, address: str, now: dt.datetime | None = None) -> dict:
    """Grok's read of X about one coin, for its own evidence. Never raises: a failed search
    becomes {"status": "unavailable"} and the verdict goes ahead without it."""
    now = now or dt.datetime.utcnow()
    since = (now - dt.timedelta(days=config.GROK_X_DAYS)).date().isoformat()
    try:
        res = await llm.x_search(X_PROMPT.format(days=config.GROK_X_DAYS, symbol=symbol or "?", address=address),
                                 config.GROK_JUDGE_MODEL, since, config.GROK_X_MAX_TURNS)
        raw = llm_mod.extract_json(res["text"], want_key="mentions")
    except llm_mod.LLMError as exc:
        log.warning("Grok X search failed for %s: %s", address, exc)
        return {"status": "unavailable", "source": "x search (grok)"}
    out = {"status": "ok", "since": since, "source": "x search (grok); unverified, bots and paid promotion common"}
    for k, allowed in X_ENUMS.items():
        v = str(raw.get(k, "unknown")).lower()
        out[k] = v if v in allowed else "unknown"
    out["rug_warnings"] = raw.get("rug_warnings") is True
    out["kol_accounts"] = [str(h).lstrip("@")[:40] for h in raw.get("kol_accounts") or []
                           if isinstance(h, str)][:5]
    out["notes"] = str(raw.get("notes") or "")[:400]
    out["links"] = [u for u in res.get("citations") or [] if isinstance(u, str) and u.startswith("http")][:5]
    out["posts_fetched"] = res.get("posts_fetched", 0)
    return out


def x_used_24h(db, now: dt.datetime | None = None) -> tuple[int, int]:
    """(X searches, posts fetched) in the last 24h, from Grok's stored verdicts."""
    since = (now or dt.datetime.utcnow()) - dt.timedelta(hours=24)
    searches = posts = 0
    for (ev,) in db.execute(select(TokenVerdict.evidence_json).where(
            TokenVerdict.source == GROK, TokenVerdict.created_at >= since)).all():
        x = (ev or {}).get("x_social") or {}
        if x.get("status") == "ok":
            searches += 1
            posts += int(x.get("posts_fetched") or 0)
    return searches, posts


def x_limit_reached(searches: int, posts: int) -> str | None:
    if searches >= config.GROK_X_DAILY_MAX:
        return f"daily X search limit reached ({config.GROK_X_DAILY_MAX} searches)"
    if posts >= config.GROK_X_DAILY_POSTS:
        return f"daily X post limit reached ({config.GROK_X_DAILY_POSTS} posts)"
    return None


async def run_grok_verdicts(session_factory, llm=None) -> dict:
    """Grok's own bull / bear / judge debate for up to GROK_VERDICT_PER_TICK coins
    (GROK_DAILY_MAX per 24h). Stored as source="grok" beside, never instead of, the main verdict."""
    with session_factory() as db:
        left = max(0, config.GROK_DAILY_MAX - grok_used_24h(db))
        todo = collect_grok(db)[:min(config.GROK_VERDICT_PER_TICK, left)]
        toks = {t.id: t for t in db.execute(select(Token).where(
            Token.id.in_([m.token_id for m in todo]))).scalars().all()} if todo else {}
        jobs = [(m.token_id, m.evidence_json, m.evidence_hash, m.price_at, m.mcap_at, m.liquidity_at,
                 toks[m.token_id].symbol, toks[m.token_id].address) for m in todo]
        x_searches, x_posts = x_used_24h(db) if config.GROK_X_SEARCH else (0, 0)
    res = {"due": len(todo), "done": 0, "errors": 0, "budget_left": left}
    if not jobs:
        return res
    llm = llm or llm_mod.grok_client()
    for tid, ev, h, price, mcap, liq, symbol, address in jobs:
        if config.GROK_X_SEARCH:
            # Grok's own extra evidence: the main verdict's evidence plus what X is saying now
            limit = x_limit_reached(x_searches, x_posts)
            if limit:
                ev = {**ev, "x_social": {"status": "skipped", "reason": limit, "source": "x search (grok)"}}
                res["x_skipped"] = res.get("x_skipped", 0) + 1
            else:
                ev = {**ev, "x_social": await x_social(llm, symbol, address)}
                if ev["x_social"]["status"] == "ok":
                    x_searches += 1
                    x_posts += ev["x_social"]["posts_fetched"]
                    res["x_searches"] = res.get("x_searches", 0) + 1
                    res["x_posts"] = res.get("x_posts", 0) + ev["x_social"]["posts_fetched"]
        try:
            out = await V.debate(ev, llm, config.GROK_QUICK_MODEL, config.GROK_JUDGE_MODEL)
        except llm_mod.LLMError as exc:
            res["errors"] += 1
            log.warning("Grok verdict failed for token %s: %s", tid, exc)
            res.setdefault("error", str(exc)[:160])
            continue
        with session_factory() as db:
            db.add(TokenVerdict(token_id=tid, rating=out["rating"], confidence=out.get("confidence"),
                                source=GROK, reason=out.get("reason"),
                                positives_json=out.get("positives") or [], risks_json=out.get("risks") or [],
                                bull=out.get("bull"), bear=out.get("bear"), llm_rating=out.get("llm_rating"),
                                model=config.GROK_JUDGE_MODEL[:64], evidence_json=ev, evidence_hash=h,
                                price_at=price, mcap_at=mcap, liquidity_at=liq,
                                created_at=dt.datetime.utcnow()))
            db.commit()
        res["done"] += 1
    res["calls"] = getattr(llm, "calls", 0)
    if config.GROK_X_SEARCH:
        res["x_used_24h"] = {"searches": x_searches, "max": config.GROK_X_DAILY_MAX,
                             "posts": x_posts, "max_posts": config.GROK_X_DAILY_POSTS}
    return res


# ---------------------------------------------------------------- Telegram
EMOJI = {"STRONG_WATCH": "🟢", "WATCH": "🟡", "NEUTRAL": "⚪", "AVOID": "🟠", "RUG_RISK": "🔴"}


def format_verdict(token: Token, v: TokenVerdict) -> str:
    e = lambda x: html.escape(str(x or ""), quote=False)  # noqa: E731
    src = {"llm": "AI debate", "rules": "rules", "gate": "safety gate"}.get(v.source, v.source)
    lines = [f"{EMOJI.get(v.rating, '⚪')} <b>FOMO verdict · ${e(token.symbol or '?')}: {V.LABEL.get(v.rating, v.rating)}</b>"
             f" <i>({e(v.confidence)} confidence, {src})</i>",
             e(v.reason)]
    if v.positives_json:
        lines.append("➕ " + e("; ".join(v.positives_json[:3])))
    if v.risks_json:
        lines.append("➖ " + e("; ".join(v.risks_json[:3])))
    lines += ["⚠️ Research label, not a buy or sell signal.", f"<code>{e(token.address)}</code>"]
    return "\n".join(lines)[:telegram.MAX_LEN]


def is_preliminary(v: TokenVerdict) -> bool:
    """Provisional (on-chain checks pending) or waiting for its AI review: shown in the app,
    but not worth a Telegram message; the follow-up waits for the complete call."""
    reason = v.reason or ""
    return "Provisional:" in reason or "AI review queued" in reason


def send_followups(session_factory) -> dict:
    """One verdict follow-up per launch-alerted coin (first non-REVIEW verdict)."""
    out = {"sent": 0, "failed": 0}
    if not telegram.is_configured() or config.TELEGRAM_PAPER_ONLY:
        return out
    with session_factory() as db:
        sent_tokens = set(db.execute(select(TokenVerdict.token_id).where(
            TokenVerdict.telegram_sent.is_(True))).scalars().all())
        toks = db.execute(select(Token).where(Token.launch_alert == "sent")).scalars().all()
        todo = [t for t in toks if t.id not in sent_tokens]
        last = latest_verdicts(db, [t.id for t in todo])
        for t in todo[:config.TELEGRAM_MAX_PER_TICK]:
            v = last.get(t.id)
            if v is None or v.rating == "REVIEW" or is_preliminary(v):
                continue
            r = telegram.send_text(format_verdict(t, v))
            if r.get("ok"):
                v.telegram_sent = True
                out["sent"] += 1
            else:
                out["failed"] += 1
        db.commit()
    return out
