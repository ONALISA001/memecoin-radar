"""Retention for the paper trader's rejected-signal history.

Every account runs every new signal event through the risk engine. Most are rejected, and each
rejection writes a PaperSignal (with its full risk checklist) plus a RISK timeline event that
repeats that checklist. On the hosted database those two kinds of rows were ~2.7 GB of 3.3 GB
after three weeks, growing ~130 MB a day.

This job deletes only that rejected-signal history once it is older than
PAPER_REJECTED_RETENTION_DAYS. It never deletes:
  * approved signals, or any signal a position or a kept timeline event points at;
  * BUY / SELL / SYSTEM / other non-RISK timeline events, or RISK events tied to a position;
  * RISK events with no signal (trading paused after a losing streak or drawdown);
  * signal_events, score/price snapshots or anything the backtester reads (it replays
    signal_events and keeps its own rejection count in memory).
The paper engine finds new signal events through a per-account id cursor, so deleting old
signals cannot make it reprocess them; its cooldown look-ups reach back at most ~12 hours, and
the window is never allowed below RETENTION_FLOOR_DAYS.

It deletes at most `batch` rows per table per call (the ingestion tick calls it each minute),
so a large backlog drains gradually instead of in one long transaction. Deleting makes the space
reusable by Postgres (autovacuum); it does not shrink the files on disk (see the PR notes for
VACUUM FULL)."""
from __future__ import annotations

import logging

from sqlalchemy import and_, delete, exists, select

from ..models import PaperPosition, PaperSignal, PaperTradeEvent

log = logging.getLogger("retention")

RETENTION_FLOOR_DAYS = 2.0


def prune_paper_history(db, now: int, days: float | None = None, batch: int | None = None) -> dict:
    """Delete up to `batch` old rejection timeline events and rejected signals. Returns counts."""
    from ..config import PAPER_REJECTED_RETENTION_DAYS, RETENTION_BATCH
    days = PAPER_REJECTED_RETENTION_DAYS if days is None else days
    batch = RETENTION_BATCH if batch is None else batch
    out = {"risk_events": 0, "rejected_signals": 0}
    if days <= 0 or batch <= 0:
        return out                               # 0 turns retention off
    days = max(days, RETENTION_FLOOR_DAYS)
    cut = now - int(days * 86400)

    # 1) RISK timeline events written for a rejected signal (never position or pause events).
    rejected_sig = and_(PaperSignal.id == PaperTradeEvent.signal_id, PaperSignal.status == "rejected")
    ev_ids = [i for (i,) in db.execute(
        select(PaperTradeEvent.id).where(
            PaperTradeEvent.kind == "RISK",
            PaperTradeEvent.position_id.is_(None),
            PaperTradeEvent.signal_id.isnot(None),
            PaperTradeEvent.ts < cut,
            exists().where(rejected_sig))
        .order_by(PaperTradeEvent.id.asc()).limit(batch)).all()]
    if ev_ids:
        out["risk_events"] = db.execute(
            delete(PaperTradeEvent).where(PaperTradeEvent.id.in_(ev_ids))).rowcount or 0

    # 2) Rejected signals nothing points at any more.
    sig_ids = [i for (i,) in db.execute(
        select(PaperSignal.id).where(
            PaperSignal.status == "rejected",
            PaperSignal.ts < cut,
            ~exists().where(PaperPosition.signal_id == PaperSignal.id),
            ~exists().where(PaperTradeEvent.signal_id == PaperSignal.id))
        .order_by(PaperSignal.id.asc()).limit(batch)).all()]
    if sig_ids:
        out["rejected_signals"] = db.execute(
            delete(PaperSignal).where(PaperSignal.id.in_(sig_ids))).rowcount or 0
    return out


def run_retention(db, now: int) -> dict | None:
    """Tick hook: never let retention break ingestion."""
    try:
        with db.begin_nested():
            res = prune_paper_history(db, now)
    except Exception as exc:                     # noqa: BLE001
        log.warning("paper retention failed: %s", exc)
        return None
    if res["risk_events"] or res["rejected_signals"]:
        log.info("paper retention: deleted %d rejection events, %d rejected signals",
                 res["risk_events"], res["rejected_signals"])
    return res
