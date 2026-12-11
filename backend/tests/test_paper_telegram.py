"""Telegram carries the main paper account's buys (with reasons) and sells only."""
import asyncio
import time

import pytest

from app import config
from app.database import SessionLocal
from app.engine import alerts as alerts_engine
from app.engine import telegram
from app.main import ensure_schema_and_demo_user
from app.models import (DataSource, DemoAccount, PaperPosition, PaperSignal, PaperTradeEvent, Token,
                        User)
from app.services import ai_verdict, launch_alerts, outcomes, paper_telegram, risk_alerts

ensure_schema_and_demo_user()
NOW = int(time.time())


@pytest.fixture
def sent(monkeypatch):
    box = []
    monkeypatch.setattr(config, "TELEGRAM_BOT_TOKEN", "test-token")
    monkeypatch.setattr(config, "TELEGRAM_CHAT_ID", "123")
    monkeypatch.setattr(config, "TELEGRAM_PAPER_TRADES", True)
    monkeypatch.setattr(config, "TELEGRAM_PAPER_ONLY", True)
    monkeypatch.setattr(telegram, "send_text", lambda text, **kw: box.append(text) or {"ok": True})
    return box


@pytest.fixture
def world():
    with SessionLocal() as db:
        db.query(DataSource).filter(DataSource.name == paper_telegram.SOURCE).delete()
        user = db.query(User).filter(User.email == "demo@memecoin.radar").one()
        main = DemoAccount(user_id=user.id, label="main", starting_cash=10000, cash=10000, settings_json={})
        lab = DemoAccount(user_id=user.id, label="lab", starting_cash=10000, cash=10000, settings_json={},
                          strategy_key="test_lab")
        tok = Token(chain="solana", address="TgPaperMint<x>", symbol="TGP&", name="tg paper")
        db.add_all([main, lab, tok]); db.flush()
        sig = PaperSignal(account_id=main.id, token_id=tok.id, ts=NOW, action="BUY", kind="momentum_acceleration",
                          confidence=64, importance="HIGH", status="approved", concern="thin liquidity <$20k",
                          why_json=["✓ Momentum rising (72)", "✓ Buyers 61% of volume (61)"],
                          risk_decision_json={"checks": [{"name": "a", "passed": True}, {"name": "b", "passed": True}]})
        db.add(sig); db.flush()
        pos = PaperPosition(account_id=main.id, signal_id=sig.id, token_id=tok.id, status="open", entry_ts=NOW,
                            entry_price=0.002, qty=50000, size_usd=100, cost_usd=99.7, entry_fee=0.3,
                            stop_price=0.0017, target_price=None, ai_confidence=64,
                            why_json=sig.why_json, metrics_json={"verdict": {"rating": "STRONG_WATCH", "confidence": "high"}})
        lab_pos = PaperPosition(account_id=lab.id, token_id=tok.id, status="open", entry_ts=NOW, entry_price=0.002,
                                qty=1, size_usd=50, cost_usd=50, entry_fee=0)
        db.add_all([pos, lab_pos]); db.commit()
        ids = {"main": main.id, "lab": lab.id, "tok": tok.id, "sig": sig.id, "pos": pos.id, "lab_pos": lab_pos.id}
    yield ids
    with SessionLocal() as db:
        db.query(PaperTradeEvent).filter(PaperTradeEvent.account_id.in_((ids["main"], ids["lab"]))).delete()
        db.query(PaperPosition).filter(PaperPosition.id.in_((ids["pos"], ids["lab_pos"]))).delete()
        db.query(PaperSignal).filter(PaperSignal.id == ids["sig"]).delete()
        db.query(DemoAccount).filter(DemoAccount.id.in_((ids["main"], ids["lab"]))).delete()
        db.query(Token).filter(Token.id == ids["tok"]).delete()
        db.query(DataSource).filter(DataSource.name == paper_telegram.SOURCE).delete()
        db.commit()


def _event(acct, pos, kind, ts=NOW, signal_id=None):
    with SessionLocal() as db:
        db.add(PaperTradeEvent(account_id=acct, position_id=pos, signal_id=signal_id, ts=ts, kind=kind,
                               title=kind, detail="", data_json={}))
        db.commit()


def test_buy_and_sell_messages(sent, world):
    first = paper_telegram.send_trade_messages(SessionLocal, NOW)
    assert first["status"] == "started" and sent == []          # starts at the present, no backlog

    _event(world["main"], world["pos"], "BUY", signal_id=world["sig"])
    _event(world["lab"], world["lab_pos"], "BUY")                # Strategy Lab trades stay out of Telegram
    assert paper_telegram.send_trade_messages(SessionLocal, NOW)["sent"] == 1
    buy = sent[0]
    assert "PAPER BUY · $TGP&amp;" in buy and "Why it bought:" in buy
    assert "Momentum rising (72)" in buy and "Risk checks passed: 2/2" in buy
    assert "AI verdict: Strong Watch (high)" in buy and "thin liquidity &lt;$20k" in buy
    assert "Stop $0.0017 (-15%)" in buy and "trailing stop" in buy
    assert "TgPaperMint&lt;x&gt;" in buy

    with SessionLocal() as db:
        p = db.get(PaperPosition, world["pos"])
        p.status, p.exit_price, p.exit_reason = "closed", 0.0026, "TRAILING_STOP"
        p.realized_pnl, p.pnl_pct, p.exit_fee, p.hold_secs = 29.4, 29.4, 0.3, 7500
        db.commit()
    _event(world["main"], world["pos"], "SELL")
    assert paper_telegram.send_trade_messages(SessionLocal, NOW)["sent"] == 1
    sell = sent[1]
    assert "💰" in sell and "+29.40 (+29.4%)" in sell
    assert "Why it sold:</b> Trailing stop triggered" in sell and "held 2h 5m" in sell
    assert paper_telegram.send_trade_messages(SessionLocal, NOW)["sent"] == 0    # never repeats


def test_stale_skipped_and_failed_send_retried(sent, world, monkeypatch):
    paper_telegram.send_trade_messages(SessionLocal, NOW)
    _event(world["main"], world["pos"], "BUY", ts=NOW - 5 * 3600)    # older than the max age
    assert paper_telegram.send_trade_messages(SessionLocal, NOW) == {"sent": 0, "skipped": 1, "failed": 0}
    _event(world["main"], world["pos"], "BUY", signal_id=world["sig"])
    monkeypatch.setattr(telegram, "send_text", lambda text, **kw: {"ok": False, "error": "down"})
    assert paper_telegram.send_trade_messages(SessionLocal, NOW)["failed"] == 1
    monkeypatch.setattr(telegram, "send_text", lambda text, **kw: sent.append(text) or {"ok": True})
    assert paper_telegram.send_trade_messages(SessionLocal, NOW)["sent"] == 1     # retried next tick


def test_other_messages_silenced_in_paper_only_mode(sent):
    msg = alerts_engine.deliver({"type": "telegram"}, {"alert": "x"})
    assert not msg["ok"] and "paper trades only" in msg["error"]
    assert ai_verdict.send_followups(SessionLocal) == {"sent": 0, "failed": 0}
    assert outcomes.maybe_send_daily(SessionLocal)["sent"] is False
    assert asyncio.run(risk_alerts.run_risk_alerts(SessionLocal))["status"] == "disabled"
    with SessionLocal() as db:
        tok = Token(chain="solana", address="TgLaunchMint", symbol="TGL", name="tg launch")
        db.add(tok); db.commit(); tid = tok.id
    try:
        assert launch_alerts.send_launch_alerts([(tid, "launch text")]) == 0
        with SessionLocal() as db:
            assert db.get(Token, tid).launch_alert != "failed"        # the decision is kept
    finally:
        with SessionLocal() as db:
            db.query(Token).filter(Token.id == tid).delete(); db.commit()
    assert sent == []


def test_disabled_without_credentials(monkeypatch):
    monkeypatch.setattr(config, "TELEGRAM_BOT_TOKEN", "")
    assert paper_telegram.send_trade_messages(SessionLocal, NOW)["status"] == "disabled"


def test_learn_from_winners_trades_are_sent_and_labelled(sent, world, monkeypatch):
    monkeypatch.setattr(config, "TELEGRAM_PAPER_LAB_KEYS", ["winners"])
    with SessionLocal() as db:
        user = db.query(User).filter(User.email == "demo@memecoin.radar").one()
        w = DemoAccount(user_id=user.id, label="Lab · W", starting_cash=10000, cash=10000, settings_json={},
                        strategy_key="winners")
        db.add(w); db.flush()
        pos = PaperPosition(account_id=w.id, token_id=world["tok"], status="open", entry_ts=NOW, entry_price=0.002,
                            qty=1, size_usd=75, cost_usd=75, entry_fee=0, stop_price=0.0017,
                            why_json=["✓ Momentum rising (72)"],
                            metrics_json={"winners": {"similar": 12, "wins": 9, "win_rate": 75.0, "avg_pct": 8.14}})
        db.add(pos); db.commit()
        wid, pid = w.id, pos.id
    try:
        paper_telegram.send_trade_messages(SessionLocal, NOW)          # sets the starting point
        _event(wid, pid, "BUY")
        _event(world["lab"], world["lab_pos"], "BUY")                 # other Lab strategies stay out
        assert paper_telegram.send_trade_messages(SessionLocal, NOW)["sent"] == 1
        assert "Strategy Lab: W · Learn From Winners" in sent[0]
        assert "Similar past trades: 9 of 12 won (75%), average +8.1% after costs" in sent[0]
        with SessionLocal() as db:
            p = db.get(PaperPosition, pid)
            p.status, p.exit_price, p.exit_reason, p.realized_pnl, p.pnl_pct, p.hold_secs = \
                "closed", 0.0017, "STOP_LOSS", -11.25, -15.0, 1200
            db.commit()
        _event(wid, pid, "SELL")
        assert paper_telegram.send_trade_messages(SessionLocal, NOW)["sent"] == 1
        assert "🔻" in sent[1] and "Strategy Lab: W · Learn From Winners" in sent[1]
        assert "Stop loss reached" in sent[1]
        # with the setting emptied, only the main account is sent
        monkeypatch.setattr(config, "TELEGRAM_PAPER_LAB_KEYS", [])
        _event(wid, pid, "BUY")
        assert paper_telegram.send_trade_messages(SessionLocal, NOW)["sent"] == 0
    finally:
        with SessionLocal() as db:
            db.query(PaperTradeEvent).filter(PaperTradeEvent.account_id == wid).delete()
            db.query(PaperPosition).filter(PaperPosition.id == pid).delete()
            db.query(DemoAccount).filter(DemoAccount.id == wid).delete()
            db.commit()
