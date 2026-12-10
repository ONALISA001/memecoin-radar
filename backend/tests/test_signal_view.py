"""Dashboard view of rejected signals: capacity vs signal blocks, close calls,
and the signals / stats / timeline API fields built on it."""
import time

import jwt
import pytest
from fastapi.testclient import TestClient

from app import security
from app.database import SessionLocal
from app.main import app, ensure_schema_and_demo_user
from app.models import PaperSignal, PaperTradeEvent, Token
from app.paper import engine as PE
from app.paper import signal_view as SV

ensure_schema_and_demo_user()
client = TestClient(app)
NOW = int(time.time())


def _dec(*checks):
    """checks: (name, passed, detail)"""
    cs = [{"name": n, "passed": p, "detail": d} for n, p, d in checks]
    return {"checks": cs, "rejects": [c["detail"] for c in cs if not c["passed"]], "approved": False}


# ---------- pure classification ----------
def test_miss_pct_parses_risk_texts():
    assert SV.miss_pct("confidence 53 < required 55") == pytest.approx(3.6)
    assert SV.miss_pct("24h volume $17,738 < minimum $25,000") == pytest.approx(29.0)
    assert SV.miss_pct("risk 66 > max 60") == pytest.approx(10.0)
    assert SV.miss_pct("8 open positions ≥ max 8") is None


def test_capacity_only_rejection():
    v = SV.classify("rejected", "8 open positions ≥ max 8", _dec(
        ("minimum confidence", True, "confidence 58 < required 55"),
        ("max open positions", False, "8 open positions ≥ max 8")))
    assert v["block"] == "capacity" and not v["near_miss"]
    assert [f["label"] for f in v["failed"]] == ["portfolio full"]


def test_signal_rejection_and_close_call():
    v = SV.classify("rejected", "confidence 53 < required 55", _dec(
        ("minimum confidence", False, "confidence 53 < required 55"),
        ("max open positions", False, "8 open positions ≥ max 8")))
    assert v["block"] == "signal"           # the coin itself failed, not just the cap
    assert v["near_miss"] and v["miss_pct"] == pytest.approx(3.6)
    far = SV.classify("rejected", "x", _dec(("volume", False, "24h volume $17,738 < minimum $25,000")))
    assert far["block"] == "signal" and not far["near_miss"]
    assert far["failed"][0]["label"] == "low volume"


def test_filter_prefix_stripped_and_post_checklist_reasons():
    v = SV.classify("rejected", "x", _dec(("chase filter", False, "chase filter: up 40% in 1h")))
    assert v["failed"][0]["detail"] == "up 40% in 1h"
    late = SV.classify("rejected", "order $3.00 below minimum $5", {"checks": [], "rejects": []})
    assert late["block"] == "signal" and late["failed"][0]["label"] == "order too small"
    assert SV.classify("approved", None, None)["block"] is None


# ---------- API ----------
@pytest.fixture(autouse=True)
def _fresh():
    security._hits.clear()
    security._login_hits.clear()
    yield


@pytest.fixture(scope="module")
def seeded():
    tok_s = client.post("/api/auth/login", json={"key": "test-owner-key-123"}).json()["token"]
    h = {"Authorization": f"Bearer {tok_s}"}
    user_id = int(jwt.decode(tok_s, options={"verify_signature": False})["sub"])
    with SessionLocal() as db:
        acct = PE.get_or_create_account(db, user_id)
        db.commit()
        tok = Token(chain="solana", address="SigViewMint", symbol="SVIEW", name="sig view")
        db.add(tok); db.flush()
        full = PaperSignal(account_id=acct.id, token_id=tok.id, ts=NOW - 60, action="BUY",
                           kind="momentum_acceleration", confidence=58, importance="HIGH",
                           status="rejected", reject_reason="8 open positions ≥ max 8",
                           risk_decision_json=_dec(("max open positions", False, "8 open positions ≥ max 8")))
        close = PaperSignal(account_id=acct.id, token_id=tok.id, ts=NOW - 60, action="BUY",
                            kind="buy_pressure", confidence=53, importance="MEDIUM",
                            status="rejected", reject_reason="confidence 53 < required 55",
                            risk_decision_json=_dec(("minimum confidence", False, "confidence 53 < required 55")))
        db.add_all([full, close]); db.flush()
        db.add(PaperTradeEvent(account_id=acct.id, signal_id=close.id, ts=NOW - 60, kind="RISK",
                               title="🚫 SIGNAL REJECTED — $SVIEW", detail="old text", data_json={}))
        db.commit()
        ids = (tok.id, full.id, close.id)
    yield h, ids
    with SessionLocal() as db:
        db.query(PaperTradeEvent).filter(PaperTradeEvent.signal_id.in_(ids[1:])).delete(synchronize_session=False)
        db.query(PaperSignal).filter(PaperSignal.id.in_(ids[1:])).delete(synchronize_session=False)
        db.query(Token).filter(Token.id == ids[0]).delete(synchronize_session=False)
        db.commit()


def test_signals_api_fields(seeded):
    h, (_, full_id, close_id) = seeded
    j = client.get("/api/paper/signals?limit=50", headers=h).json()
    by = {s["id"]: s for s in j["items"]}
    assert by[full_id]["block"] == "capacity" and by[full_id]["address"] == "SigViewMint"
    assert by[close_id]["near_miss"] and by[close_id]["failed"][0]["label"] == "low confidence"
    assert set(j["capacity"]) == {"open_positions", "max_open_positions", "full"}


def test_stats_and_timeline_api(seeded):
    h, (_, _, close_id) = seeded
    st = client.get("/api/paper/signals/stats", headers=h).json()
    assert st["blocked_by_capacity"] >= 1 and st["near_misses"] >= 1
    assert any(r == "portfolio full" for r, _ in st["top_rejection_reasons"])
    tl = client.get("/api/paper/timeline?limit=50", headers=h).json()
    ev = next(e for e in tl["items"] if e["signal_id"] == close_id)
    assert ev["symbol"] == "SVIEW" and ev["signal_kind"] == "buy_pressure"
    assert ev["block"] == "signal" and ev["failed"][0]["detail"] == "confidence 53 < required 55"
    assert tl["counts_24h"].get("RISK", 0) >= 1
