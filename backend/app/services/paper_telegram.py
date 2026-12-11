"""Telegram messages for the paper trader's own trades.

After each tick, every new BUY and SELL on the main paper account, and on the Strategy Lab
strategies listed in TELEGRAM_PAPER_LAB_KEYS (by default W · Learn From Winners), goes to
Telegram. Other Lab accounts stay out so they don't flood the chat. Lab messages say which
strategy made the move.

  * buy:  coin, size and fill, the signal, the reasons it passed (the signal's checklist),
          any concern, the AI verdict, stop and target
  * sell: coin, why it sold, entry -> exit, P&L after fees, how long it was held

Progress is kept as the last timeline event id sent (DataSource "paper_telegram"), so a
restart neither repeats messages nor floods old ones: the first run starts at the present,
and trades older than TELEGRAM_PAPER_MAX_AGE_MIN are skipped. A failed send stops this
tick and is retried next tick.
"""
from __future__ import annotations

import html
import logging
import time

from sqlalchemy import select

from .. import config
from ..engine import telegram
from ..models import DataSource, DemoAccount, PaperPosition, PaperSignal, PaperTradeEvent, Token
from ..paper import config as PC
from ..paper.engine import EXIT_REASON_TEXT

log = logging.getLogger("radar.paper_telegram")
SOURCE = "paper_telegram"
MAX_REASONS = 6


def _e(v) -> str:
    return html.escape(str(v if v is not None else ""), quote=False)


def _px(v) -> str:
    return "—" if v is None else f"${v:.8g}"


def _usd(v) -> str:
    return "—" if v is None else f"${v:,.2f}"


def _held(secs: int | None) -> str:
    if not secs:
        return "—"
    if secs < 3600:
        return f"{max(1, secs // 60)}m"
    if secs < 86400:
        return f"{secs // 3600}h {secs % 3600 // 60}m"
    return f"{secs // 86400}d {secs % 86400 // 3600}h"


def _links(tok: Token | None) -> list[str]:
    if tok is None or not tok.address:
        return []
    return [f"<code>{_e(tok.address)}</code>",
            f'<a href="https://dexscreener.com/solana/{_e(tok.address)}">DexScreener</a>']


def account_name(acct: DemoAccount | None) -> str | None:
    """None for the main account; the strategy's name for a Strategy Lab account."""
    if acct is None or not acct.strategy_key:
        return None
    return (PC.PRESETS.get(acct.strategy_key) or {}).get("name") or acct.label or acct.strategy_key


def _who(acct: DemoAccount | None) -> str:
    name = account_name(acct)
    return f"\n🧪 <i>Strategy Lab: {_e(name)}</i>" if name else ""


def format_buy(pos: PaperPosition, sig: PaperSignal | None, tok: Token | None,
               acct: DemoAccount | None = None) -> str:
    sym = (tok.symbol if tok else None) or "?"
    lines = [f"🟢 <b>PAPER BUY · ${_e(sym)}</b> <i>(virtual funds)</i>{_who(acct)}",
             f"Bought {_usd(pos.size_usd)} at {_px(pos.entry_price)}"
             + (f" · confidence {pos.ai_confidence:.0f}%" if pos.ai_confidence is not None else "")
             + (f" · {_e(sig.importance)}" if sig is not None and sig.importance else "")]
    if sig is not None and sig.kind:
        lines.append(f"Signal: {_e(sig.kind.replace('_', ' '))}")
    reasons = [r for r in (pos.why_json or (sig.why_json if sig else None) or []) if r]
    if reasons:
        lines.append("\n<b>Why it bought:</b>")
        lines += [_e(r) for r in reasons[:MAX_REASONS]]
        if len(reasons) > MAX_REASONS:
            lines.append(f"…and {len(reasons) - MAX_REASONS} more")
    won = (pos.metrics_json or {}).get("winners") or {}
    if won.get("similar"):
        lines.append(f"📚 Similar past trades: {won.get('wins')} of {won['similar']} won"
                     + (f" ({won['win_rate']:.0f}%)" if won.get("win_rate") is not None else "")
                     + (f", average {won['avg_pct']:+.1f}% after costs" if won.get("avg_pct") is not None else ""))
    checks = ((sig.risk_decision_json or {}).get("checks") if sig is not None else None) or []
    if checks:
        passed = sum(1 for c in checks if c.get("passed"))
        lines.append(f"Risk checks passed: {passed}/{len(checks)}")
    verdict = (pos.metrics_json or {}).get("verdict") or {}
    if verdict.get("rating"):
        lines.append(f"AI verdict: {_e(str(verdict['rating']).replace('_', ' ').title())}"
                     + (f" ({_e(verdict.get('confidence'))})" if verdict.get("confidence") else ""))
    if sig is not None and sig.concern:
        lines.append(f"⚠️ Concern: {_e(sig.concern)}")
    stop = (f"Stop {_px(pos.stop_price)} ({(pos.stop_price / pos.entry_price - 1) * 100:+.0f}%)"
            if pos.stop_price and pos.entry_price else "Stop —")
    target = (f"target {_px(pos.target_price)} ({(pos.target_price / pos.entry_price - 1) * 100:+.0f}%)"
              if pos.target_price and pos.entry_price else "no fixed target (trailing stop)")
    lines.append(f"\n{stop} · {target}")
    lines += _links(tok)
    lines.append("<i>Paper trade, not financial advice.</i>")
    return "\n".join(lines)[:telegram.MAX_LEN]


def format_sell(pos: PaperPosition, tok: Token | None, acct: DemoAccount | None = None) -> str:
    sym = (tok.symbol if tok else None) or "?"
    pnl, pct = pos.realized_pnl or 0.0, pos.pnl_pct or 0.0
    head = "💰" if pnl >= 0 else "🔻"
    fees = (pos.entry_fee or 0) + (pos.exit_fee or 0)
    lines = [f"{head} <b>PAPER SELL · ${_e(sym)} {pnl:+,.2f} ({pct:+.1f}%)</b> <i>(virtual funds)</i>{_who(acct)}",
             f"<b>Why it sold:</b> {_e(EXIT_REASON_TEXT.get(pos.exit_reason, pos.exit_reason or 'closed'))}",
             f"Entry {_px(pos.entry_price)} → exit {_px(pos.exit_price)} · held {_held(pos.hold_secs)}",
             f"Size {_usd(pos.size_usd)} · fees {_usd(fees)} (P&L is after fees and slippage)"]
    lines += _links(tok)
    lines.append("<i>Paper trade, not financial advice.</i>")
    return "\n".join(lines)[:telegram.MAX_LEN]


def _state(db) -> DataSource:
    src = db.execute(select(DataSource).where(DataSource.name == SOURCE)).scalar_one_or_none()
    if src is None:
        src = DataSource(name=SOURCE, kind="telegram", status="ok", meta_json={})
        db.add(src)
        db.flush()
    return src


def send_trade_messages(session_factory, now: int | None = None) -> dict:
    """Blocking (run in a thread). Sends new main-account buys and sells."""
    out = {"sent": 0, "skipped": 0, "failed": 0}
    if not (config.TELEGRAM_PAPER_TRADES and telegram.is_configured()):
        out["status"] = "disabled"
        return out
    now = now or int(time.time())
    with session_factory() as db:
        src = _state(db)
        meta = dict(src.meta_json or {})
        accts = {a.id: a for a in db.execute(select(DemoAccount).where(
            DemoAccount.strategy_key.is_(None)
            | DemoAccount.strategy_key.in_(config.TELEGRAM_PAPER_LAB_KEYS or ["-"]))).scalars().all()}
        q = select(PaperTradeEvent).where(PaperTradeEvent.kind.in_(("BUY", "SELL")),
                                          PaperTradeEvent.account_id.in_(list(accts) or [-1]))
        if "last_event_id" not in meta:            # first run: start at the present
            last = db.execute(select(PaperTradeEvent.id).where(PaperTradeEvent.kind.in_(("BUY", "SELL")))
                              .order_by(PaperTradeEvent.id.desc()).limit(1)).scalar() or 0
            src.meta_json = {**meta, "last_event_id": last}
            db.commit()
            out["status"] = "started"
            return out
        cursor = int(meta["last_event_id"])
        events = db.execute(q.where(PaperTradeEvent.id > cursor).order_by(PaperTradeEvent.id.asc())
                            .limit(config.TELEGRAM_MAX_PER_TICK)).scalars().all()
        for ev in events:
            if ev.ts and now - ev.ts > config.TELEGRAM_PAPER_MAX_AGE_MIN * 60:
                cursor = ev.id
                out["skipped"] += 1
                continue
            pos = db.get(PaperPosition, ev.position_id) if ev.position_id else None
            if pos is None:
                cursor = ev.id
                out["skipped"] += 1
                continue
            tok = db.get(Token, pos.token_id)
            if ev.kind == "BUY":
                sig = db.get(PaperSignal, ev.signal_id or pos.signal_id) if (ev.signal_id or pos.signal_id) else None
                text = format_buy(pos, sig, tok, accts.get(ev.account_id))
            else:
                text = format_sell(pos, tok, accts.get(ev.account_id))
            res = telegram.send_text(text)
            if not res.get("ok"):
                out["failed"] += 1
                log.warning("paper trade message not delivered: %s", res.get("error"))
                break                               # retry from here next tick
            cursor = ev.id
            out["sent"] += 1
        src.meta_json = {**meta, "last_event_id": cursor}
        db.commit()
    return out
