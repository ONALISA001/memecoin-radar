"""On-chain check queue: tracked coins first (newest first), never the whole token history."""
import datetime as dt
import uuid

from app.database import SessionLocal
from app.main import ensure_schema_and_demo_user
from app.models import Token, TokenRiskCheck, TrendScore
from app.services import ingestion as ING

ensure_schema_and_demo_user()


def test_queue_checks_tracked_coins_newest_first_and_skips_history(monkeypatch):
    monkeypatch.setattr(ING.jup_mod, "enabled", lambda: False)
    now = dt.datetime.utcnow()
    far = 4_000_000_000                      # newer than any other test's scores: only ours are "tracked"
    made = []
    with SessionLocal() as db:
        def tok(name, seen_h_ago, scored, check=None, source=None):
            t = Token(address=f"Q{name}{uuid.uuid4().hex}", chain="solana", symbol=name,
                      discovery_source=source, first_seen_at=now - dt.timedelta(hours=seen_h_ago))
            db.add(t)
            db.flush()
            made.append(t.id)
            if scored:
                db.add(TrendScore(token_id=t.id, ts=far, trend=50, fomo=10, risk=30, confidence=50,
                                  components_json={}))
            if check:
                db.add(TokenRiskCheck(token_id=t.id, checked_at=now - dt.timedelta(hours=check[0]), **check[1]))
            return t.id

        complete = {"ok": True, "holders_count": 900, "top10_wallet_pct": 20.0, "token_2022": False}
        history = tok("old", 72, scored=False)                                  # seen long ago, not tracked
        launch = tok("lau", 0.5, scored=True, source="new_pool")              # fresh launch, older id
        tracked_old = tok("tra", 48, scored=True)
        tracked_new = tok("trb", 30, scored=True)
        just_seen = tok("new", 0.2, scored=False)                               # not scored yet
        fresh_ok = tok("fok", 48, scored=True, check=(1, complete))              # checked an hour ago
        stale_bad = tok("bad", 48, scored=True, check=(2, {"ok": False}))       # failed 2h ago: retry
        db.commit()
        try:
            q = [tid for _, tid, _ in ING.helius_check_queue(db, now) if tid in made]
        finally:
            db.query(TokenRiskCheck).filter(TokenRiskCheck.token_id.in_(made)).delete(synchronize_session=False)
            db.query(TrendScore).filter(TrendScore.token_id.in_(made)).delete(synchronize_session=False)
            db.query(Token).filter(Token.id.in_(made)).delete(synchronize_session=False)
            db.commit()
    assert history not in q and fresh_ok not in q
    assert q == [launch, just_seen, tracked_new, tracked_old, stale_bad]
