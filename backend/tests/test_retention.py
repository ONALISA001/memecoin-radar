"""Paper retention deletes only old rejected-signal history, in batches."""
import pytest
from sqlalchemy import delete, func, select

from app.database import SessionLocal
from app.main import ensure_schema_and_demo_user
from app.models import DemoAccount, PaperPosition, PaperSignal, PaperTradeEvent, Token, User
from app.services import retention as RET

ensure_schema_and_demo_user()

DAY = 86400
NOW = 1_800_000_000
_MADE: list[tuple[int, int, int]] = []          # (user, token, account) to remove afterwards


@pytest.fixture(autouse=True)
def _cleanup():
    """Other test files delete all tokens; leftover rows pointing at them would break that."""
    yield
    with SessionLocal() as db:
        for uid, tid, aid in _MADE:
            for model in (PaperTradeEvent, PaperPosition, PaperSignal):
                db.execute(delete(model).where(model.account_id == aid))
            db.execute(delete(DemoAccount).where(DemoAccount.id == aid))
            db.execute(delete(Token).where(Token.id == tid))
            db.execute(delete(User).where(User.id == uid))
        db.commit()
    _MADE.clear()


def _setup(db, tag):
    usr = User(email=f"{tag}@t.dev", password_hash="x", api_token=tag)
    tok = Token(address=f"{tag}Mint", chain="solana", symbol=tag[:6].upper())
    db.add_all([usr, tok]); db.flush()
    acct = DemoAccount(user_id=usr.id, label="AI Paper Trader", starting_cash=10_000, cash=10_000,
                       peak_equity=10_000, settings_json={})
    db.add(acct); db.flush()
    _MADE.append((usr.id, tok.id, acct.id))
    return acct, tok


def _sig(db, acct, tok, ts, status, n=[0]):
    n[0] += 1
    s = PaperSignal(account_id=acct.id, token_id=tok.id, ts=ts, action="BUY", kind="momentum",
                    source_event_id=10_000_000 + n[0], price=1.0, confidence=50, status=status,
                    reject_reason="low confidence" if status == "rejected" else None,
                    risk_decision_json={"checks": [{"name": "x", "ok": False}] * 20})
    db.add(s); db.flush()
    return s


def _ev(db, acct, ts, kind, sig=None, pos=None):
    e = PaperTradeEvent(account_id=acct.id, ts=ts, kind=kind, title=kind, detail="",
                        signal_id=sig.id if sig else None, position_id=pos.id if pos else None,
                        data_json={})
    db.add(e); db.flush()
    return e


def _pos(db, acct, tok, sig, ts):
    p = PaperPosition(account_id=acct.id, token_id=tok.id, signal_id=sig.id, status="closed",
                      entry_ts=ts, entry_price=1.0, qty=1.0, size_usd=1.0, cost_usd=1.0, entry_fee=0.0)
    db.add(p); db.flush()
    return p


def _alive(db, model, ids):
    return {i for (i,) in db.execute(select(model.id).where(model.id.in_(ids))).all()}


def test_prunes_only_old_rejections_and_keeps_everything_else():
    with SessionLocal() as db:
        acct, tok = _setup(db, "ret1")
        old, recent = NOW - 10 * DAY, NOW - 1 * DAY
        # old rejection + its RISK event: both go
        old_rej = _sig(db, acct, tok, old, "rejected")
        old_rej_ev = _ev(db, acct, old, "RISK", sig=old_rej)
        # recent rejection: kept
        new_rej = _sig(db, acct, tok, recent, "rejected")
        new_rej_ev = _ev(db, acct, recent, "RISK", sig=new_rej)
        # old approved signal with a position, BUY/SELL events: kept
        appr = _sig(db, acct, tok, old, "approved")
        pos = _pos(db, acct, tok, appr, old)
        buy = _ev(db, acct, old, "BUY", sig=appr, pos=pos)
        sell = _ev(db, acct, old, "SELL", sig=appr, pos=pos)
        # old "trading paused" RISK event (no signal): kept
        pause = _ev(db, acct, old, "RISK")
        # old rejected signal a position somehow points at: kept
        odd = _sig(db, acct, tok, old, "rejected")
        _pos(db, acct, tok, odd, old)
        # old rejected signal with a non-RISK event still pointing at it: kept
        odd2 = _sig(db, acct, tok, old, "rejected")
        odd2_ev = _ev(db, acct, old, "SIGNAL", sig=odd2)
        db.commit()

        res = RET.prune_paper_history(db, NOW, days=7, batch=100)
        db.commit()
        assert res == {"risk_events": 1, "rejected_signals": 1}
        sigs = _alive(db, PaperSignal, [old_rej.id, new_rej.id, appr.id, odd.id, odd2.id])
        assert sigs == {new_rej.id, appr.id, odd.id, odd2.id}
        evs = _alive(db, PaperTradeEvent, [old_rej_ev.id, new_rej_ev.id, buy.id, sell.id, pause.id, odd2_ev.id])
        assert evs == {new_rej_ev.id, buy.id, sell.id, pause.id, odd2_ev.id}


def test_batches_drain_a_backlog_over_several_calls():
    with SessionLocal() as db:
        acct, tok = _setup(db, "ret2")
        ids = []
        for i in range(25):
            s = _sig(db, acct, tok, NOW - 20 * DAY + i, "rejected")
            _ev(db, acct, s.ts, "RISK", sig=s)
            ids.append(s.id)
        db.commit()
        left = lambda: db.execute(select(func.count()).select_from(PaperSignal)  # noqa: E731
                                  .where(PaperSignal.id.in_(ids))).scalar()
        res = RET.prune_paper_history(db, NOW, days=7, batch=10); db.commit()
        assert res == {"risk_events": 10, "rejected_signals": 10}
        assert left() == 15
        for _ in range(3):
            RET.prune_paper_history(db, NOW, days=7, batch=10); db.commit()
        assert left() == 0


def test_zero_disables_and_window_has_a_floor():
    with SessionLocal() as db:
        acct, tok = _setup(db, "ret3")
        s = _sig(db, acct, tok, NOW - 1.5 * DAY, "rejected")
        _ev(db, acct, s.ts, "RISK", sig=s)
        db.commit()
        assert RET.prune_paper_history(db, NOW, days=0) == {"risk_events": 0, "rejected_signals": 0}
        # 0.5 days is raised to the 2-day floor, so a 1.5-day-old rejection survives
        assert RET.prune_paper_history(db, NOW, days=0.5, batch=100) == {"risk_events": 0, "rejected_signals": 0}
        assert _alive(db, PaperSignal, [s.id]) == {s.id}


def test_tick_hook_never_raises(monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("db hiccup")
    monkeypatch.setattr(RET, "prune_paper_history", boom)
    with SessionLocal() as db:
        assert RET.run_retention(db, NOW) is None


def test_signal_id_index_exists():
    from sqlalchemy import inspect
    from app.database import engine
    names = {ix["name"] for ix in inspect(engine).get_indexes("paper_trade_events")}
    assert "ix_paper_trade_events_signal_id" in names
