"""Grok overseer: Grok reads everything and makes the calls; code decides how far each call goes.

tier() is the guard: auto (Grok does it), approve (waits for the owner), locked (refused).
Safety settings always wait; real money / keys / budgets / starting capital are never Grok's."""
import asyncio
import json
import time
import uuid

import pytest

from app import config
from app.database import SessionLocal
from app.main import ensure_schema_and_demo_user
from app.models import (DemoAccount, EquitySnapshot, PaperPosition, PaperSignal, PaperTradeEvent,
                        PaperTradeReview, StrategyProposal, Token, User)
from app.paper import engine as PE
from app.paper import grok_overseer as GO
from app.paper import supervisor as SUP

ensure_schema_and_demo_user()


class FakeGrok:
    def __init__(self, reply: dict):
        self.reply, self.calls, self.prompts = reply, 0, []

    async def complete(self, system, user, model, max_tokens=400):
        self.calls += 1
        self.prompts.append(user)
        return "Thinking it over...\n" + json.dumps(self.reply)


@pytest.fixture()
def mode():
    """Set the overseer mode for one test, then put the old one back."""
    with SessionLocal() as db:
        old = (GO._state_row(db).meta_json or {}).get("mode")
        db.commit()

    def set_(m):
        with SessionLocal() as db:
            GO.set_mode(db, m)
            db.commit()
    yield set_
    with SessionLocal() as db:
        row = GO._state_row(db)
        meta = dict(row.meta_json or {})
        meta.pop("mode", None) if old is None else meta.update(mode=old)
        row.meta_json = meta
        db.commit()


@pytest.fixture()
def world():
    """A user with a main account, the baseline and a clearly losing lab strategy."""
    with SessionLocal() as db:
        u = User(email=f"ovs-{uuid.uuid4().hex}@t.dev", password_hash="x", api_token=f"ovs-{uuid.uuid4().hex}")
        db.add(u)
        db.flush()
        main = PE.get_or_create_account(db, u.id)
        base = DemoAccount(user_id=u.id, label="Lab · baseline", strategy_key="baseline", starting_cash=10_000,
                           cash=10_000, peak_equity=10_000, settings_json={})
        loser = DemoAccount(user_id=u.id, label="Lab · loser", strategy_key="loser", starting_cash=10_000,
                            cash=10_000, peak_equity=10_000, settings_json={})
        db.add_all([base, loser])
        db.flush()
        t = Token(address=f"OvsTok{uuid.uuid4().hex}", chain="solana", symbol="OVS")
        db.add(t)
        db.flush()
        for i in range(25):
            db.add(PaperPosition(account_id=loser.id, token_id=t.id, status="closed", entry_ts=1000 + i,
                                 exit_ts=2000 + i, entry_price=1, qty=100, size_usd=100, cost_usd=100,
                                 realized_pnl=-8, pnl_pct=-8, exit_reason="STOP_LOSS"))
        loser.cash = 10_000 - 200
        db.commit()
        ids = {"user": u.id, "main": main.id, "base": base.id, "loser": loser.id, "token": t.id}
    yield ids
    with SessionLocal() as db:      # leave nothing behind: other tests delete tokens and accounts
        accts = [a for (a,) in db.query(DemoAccount.id).filter(DemoAccount.user_id == ids["user"])]
        db.query(StrategyProposal).filter(StrategyProposal.user_id == ids["user"]).delete()
        for model in (PaperTradeEvent, PaperTradeReview, EquitySnapshot, PaperPosition, PaperSignal):
            db.query(model).filter(model.account_id.in_(accts)).delete(synchronize_session=False)
        db.query(DemoAccount).filter(DemoAccount.id.in_(accts)).delete(synchronize_session=False)
        db.query(Token).filter(Token.id == ids["token"]).delete()
        db.query(User).filter(User.id == ids["user"]).delete()
        db.commit()


def _review(reply, uid, monkeypatch, max_auto=2):
    monkeypatch.setattr(config, "GROK_OVERSEER_MAX_AUTO", max_auto)
    monkeypatch.setattr(config, "GROK_OVERSEER_MAX_AUTO_DAY", 100)
    llm = FakeGrok(reply)
    res = asyncio.run(GO.review(SessionLocal, uid, {}, llm, "grok-test", int(time.time())))
    return res, llm


# ---------------------------------------------------------------- the guard
def _acct(id_, key):
    return DemoAccount(id=id_, strategy_key=key)


@pytest.mark.parametrize("mode_, kind, change, acct, expect", [
    ("advise", "challenger", {"take_profit_pct": 50}, _acct(2, "x"), "approve"),
    ("limited", "challenger", {"take_profit_pct": 50}, _acct(2, "x"), "auto"),
    ("limited", "retire", None, _acct(2, "x"), "auto"),
    ("limited", "fix_main", {"take_profit_pct": 50}, _acct(1, None), "approve"),
    ("full", "fix_main", {"take_profit_pct": 50}, _acct(1, None), "auto"),
    ("full", "fix_main", {"stop_loss_pct": 10}, _acct(1, None), "approve"),          # safety: always yours
    ("full", "challenger", {"max_position_usd": 300}, _acct(2, "x"), "approve"),     # safety, even in the lab
    ("full", "fix_main", {"starting_capital": 1e6}, _acct(1, None), "locked"),       # not Grok's
    ("full", "fix_main", {"take_profit_pct": 9000}, _acct(1, None), "locked"),       # out of bounds
    ("full", "retire", None, _acct(2, "baseline"), "locked"),                        # the yardstick
    ("full", "retire", None, _acct(1, None), "locked"),                              # main isn't a lab strategy
    ("full", "challenger", {"take_profit_pct": 50}, None, "locked"),
])
def test_tier(mode_, kind, change, acct, expect):
    assert GO.tier(mode_, kind, change, acct, main_id=1)[0] == expect


def test_check_change_coerces_types():
    clean, problems, safety = GO.check_change({"verdict_filter": 2.0, "take_profit_pct": "40",
                                               "momentum_rising": 1, "nope": 3})
    assert clean == {"verdict_filter": 2, "take_profit_pct": 40.0} and not safety
    assert any("nope" in p for p in problems)


def test_mode_validation():
    with SessionLocal() as db, pytest.raises(ValueError):
        GO.set_mode(db, "godmode")


# ---------------------------------------------------------------- a full review
def test_limited_review_does_lab_changes_and_holds_the_rest(world, mode, monkeypatch):
    mode("limited")
    with SessionLocal() as db:
        p = StrategyProposal(user_id=world["user"], created_ts=int(time.time()), kind="retire",
                             fingerprint=uuid.uuid4().hex, account_id=world["loser"], title="Retire loser",
                             reason="losing", status="pending")
        db.add(p)
        db.commit()
        pid = p.id
    reply = {"summary": "Loser keeps losing; testing a wider take profit on the baseline.",
             "decisions": [{"proposal_id": pid, "decision": "approve", "reason": "25 trades, all stops"}],
             "actions": [
                 {"kind": "challenger", "account_id": world["base"], "change": {"take_profit_pct": 50},
                  "reason": "winners cut early", "confidence": "medium"},
                 {"kind": "fix_main", "account_id": world["main"], "change": {"stop_loss_pct": 10},
                  "reason": "tighter stops", "confidence": "low"},
                 {"kind": "fix_main", "account_id": world["main"], "change": {"starting_capital": 1e6},
                  "reason": "more money", "confidence": "high"}]}
    res, llm = _review(reply, world["user"], monkeypatch)
    brief = json.loads(llm.prompts[0].split("BRIEFING:\n", 1)[1])
    assert brief["pending_proposals"][0]["proposal_id"] == pid           # Grok saw everything
    assert "loser" in {a["name"] for a in brief["lab_accounts"]}
    assert brief["main_account"]["main"] and "verdict_scorecard_7d" in brief
    assert {a["name"]: a["protected"] for a in brief["lab_accounts"]}["loser"] is False
    assert [a["protected"] for a in brief["lab_accounts"] if a["account_id"] == world["base"]] == [True]
    assert len(res["auto"]) == 2 and any("take profit" in t for t in res["auto"])
    assert any("stop loss" in t for t in res["waiting"])                 # safety setting: yours
    assert any("starting_capital" in t for t in res["locked"])           # never Grok's
    with SessionLocal() as db:
        assert db.get(DemoAccount, world["loser"]).active is False
        retire = db.get(StrategyProposal, pid)
        assert (retire.status, retire.decided_by) == ("approved", "grok")
        assert retire.grok_json["reason"] == "25 trades, all stops"
        ch = db.query(StrategyProposal).filter_by(user_id=world["user"], kind="challenger").one()
        assert (ch.origin, ch.status, ch.decided_by) == ("grok", "approved", "grok")
        new = db.get(DemoAccount, ch.result_json["challenger_account"])
        assert new.active and PE.settings_for(new)["take_profit_pct"] == 50
        fix = db.query(StrategyProposal).filter_by(user_id=world["user"], kind="fix_main").one()
        assert fix.status == "pending" and fix.grok_json["tier"] == "approve"
        assert PE.settings_for(db.get(DemoAccount, world["main"]))["stop_loss_pct"] != 10
        assert GO.get_state(db)["last_summary"].startswith("Loser keeps losing")


def test_owner_can_undo_what_grok_did(world, mode, monkeypatch):
    mode("full")
    reply = {"summary": "s", "decisions": [], "actions": [
        {"kind": "fix_main", "account_id": world["main"], "change": {"take_profit_pct": 60}, "reason": "r"}]}
    with SessionLocal() as db:
        before = PE.settings_for(db.get(DemoAccount, world["main"]))["take_profit_pct"]
    res, _ = _review(reply, world["user"], monkeypatch)
    assert res["auto"]
    with SessionLocal() as db:
        assert PE.settings_for(db.get(DemoAccount, world["main"]))["take_profit_pct"] == 60
        p = db.query(StrategyProposal).filter_by(user_id=world["user"], kind="fix_main").one()
        SUP.undo(db, world["user"], p.id)
        db.commit()
        assert PE.settings_for(db.get(DemoAccount, world["main"]))["take_profit_pct"] == before
        assert db.get(StrategyProposal, p.id).status == "undone"
        with pytest.raises(ValueError):
            SUP.undo(db, world["user"], p.id)


def test_automatic_action_limit_sends_the_rest_to_the_owner(world, mode, monkeypatch):
    mode("limited")
    reply = {"summary": "s", "decisions": [], "actions": [
        {"kind": "challenger", "account_id": world["base"], "change": {"take_profit_pct": 45}, "reason": "r"}]}
    res, _ = _review(reply, world["user"], monkeypatch, max_auto=0)
    assert not res["auto"] and res["waiting"]
    with SessionLocal() as db:
        p = db.query(StrategyProposal).filter_by(user_id=world["user"], kind="challenger").one()
        assert p.status == "pending" and "limit" in p.grok_json["why"]


def test_advise_mode_changes_nothing(world, mode, monkeypatch):
    mode("advise")
    reply = {"summary": "s", "decisions": [], "actions": [
        {"kind": "retire", "account_id": world["loser"], "reason": "losing"}]}
    res, _ = _review(reply, world["user"], monkeypatch)
    assert not res["auto"] and res["waiting"]
    with SessionLocal() as db:
        assert db.get(DemoAccount, world["loser"]).active is True


def test_grok_cannot_touch_another_users_account(world, mode, monkeypatch):
    mode("full")
    with SessionLocal() as db:
        other = DemoAccount(user_id=None, label="someone else", strategy_key="theirs", starting_cash=1,
                            cash=1, peak_equity=1, settings_json={})
        db.add(other)
        db.commit()
        oid = other.id
    reply = {"summary": "s", "decisions": [], "actions": [{"kind": "retire", "account_id": oid, "reason": "r"}]}
    res, _ = _review(reply, world["user"], monkeypatch)
    assert res["locked"] and not res["auto"]
    with SessionLocal() as db:
        assert db.get(DemoAccount, oid).active is not False
        db.query(PaperTradeEvent).filter(PaperTradeEvent.account_id == oid).delete()
        db.delete(db.get(DemoAccount, oid))
        db.commit()


def test_off_mode_skips_grok(world, mode, monkeypatch):
    mode("off")
    res, llm = _review({"summary": "s"}, world["user"], monkeypatch)
    assert res == {"status": "off"} and llm.calls == 0


# ---------------------------------------------------------------- "Run now" in the background
def test_second_review_while_one_runs_is_refused(world, mode, monkeypatch):
    mode("limited")
    GO._RUNNING.add(world["user"])
    try:
        res, llm = _review({"summary": "s"}, world["user"], monkeypatch)
    finally:
        GO._RUNNING.discard(world["user"])
    assert res == {"status": "busy"} and llm.calls == 0


def test_run_now_returns_at_once_and_saves_the_result(world, mode, monkeypatch):
    mode("limited")
    monkeypatch.setattr(config, "GROK_OVERSEER_TELEGRAM", False)
    llm = FakeGrok({"summary": "background review done", "decisions": [], "actions": []})

    async def go():
        assert GO.run_now(SessionLocal, world["user"], {}, llm) is True
        assert llm.calls == 0                       # returned before Grok was even asked
        await asyncio.gather(*list(GO._TASKS))
    asyncio.run(go())
    with SessionLocal() as db:
        st = GO.get_state(db)
    assert st["last_summary"] == "background review done" and st.get("last_error") is None


def test_run_now_failure_is_recorded_for_the_panel(world, mode, monkeypatch):
    from app.providers.llm import LLMError
    mode("limited")

    class Down:
        async def complete(self, *a, **k):
            raise LLMError("HTTPStatusError: 503")

    async def go():
        GO.run_now(SessionLocal, world["user"], {}, Down())
        await asyncio.gather(*list(GO._TASKS))
    asyncio.run(go())
    with SessionLocal() as db:
        assert "503" in GO.get_state(db)["last_error"]
    assert not GO.is_running(world["user"])


def test_supervisor_skips_postmortem_suggestions_without_a_setting(world, monkeypatch):
    """An EARLY_EXIT suggestion whose exit reason has no knob names no setting; the supervisor
    used to crash on it (KeyError 'setting') and stop reviewing."""
    from app.paper import postmortem as PM
    monkeypatch.setattr(PM, "summary", lambda *a, **k: {"suggestions": [
        {"cause": "EARLY_EXIT", "why": "w", "tradeoff": "t"}]})
    with SessionLocal() as db:
        res = SUP.review(db, world["user"], {}, backtest=False)
        db.rollback()
    assert "created" in res


def test_fit_briefing_keeps_rules_and_stays_valid_json():
    """Many Lab accounts used to push allowed_settings past a hard cut, so Grok saw no rules."""
    import json
    from app.paper import grok_overseer as GO
    labs = [{"account_id": i, "name": f"Lab {i}", "main": False, "protected": False,
             "stats": {"trades": i}, "settings_changed_from_default": {f"k{j}": j for j in range(40)}}
            for i in range(80)]
    brief = {"now_utc": "2026-12-03T08:00",
             "allowed_settings": {k: list(v) for k, v in GO.BOUNDS.items()},
             "safety_settings_need_owner": sorted(GO.SAFETY),
             "main_account": {"account_id": 999, "main": True, "stats": {"trades": 69}},
             "lab_accounts": labs,
             "pending_proposals": [{"proposal_id": 1, "evidence": {"x": "y" * 2000}}],
             "your_recent_decisions": [{"title": "t"}] * 8}
    assert len(json.dumps(brief)) > 40000
    for limit in (40000, 12000, 4000):
        out = GO.fit_briefing(brief, limit)
        assert len(out) <= limit
        b = json.loads(out)
        assert b["allowed_settings"] == brief["allowed_settings"]
        assert b["safety_settings_need_owner"] == brief["safety_settings_need_owner"]
        assert b["main_account"]["account_id"] == 999
        assert b["pending_proposals"][0]["proposal_id"] == 1
        if b["lab_accounts"]:              # the busiest accounts are the ones kept
            assert max(a["stats"]["trades"] for a in b["lab_accounts"]) == 79
    small = {"allowed_settings": {}, "lab_accounts": []}
    assert json.loads(GO.fit_briefing(small)) == small


def test_briefing_puts_rules_first():
    from app.paper import grok_overseer as GO
    import inspect
    src = inspect.getsource(GO.briefing)
    assert src.index('"allowed_settings"') < src.index('"lab_accounts"')



def test_timeout_is_explained():
    import httpx
    from app.providers import llm as llm_mod

    def hang(request):
        raise httpx.ReadTimeout("", request=request)

    client = llm_mod.grok_client(transport=httpx.MockTransport(hang), timeout=180)
    with pytest.raises(llm_mod.LLMError) as e:
        asyncio.run(client.complete("s", "u", "m"))
    assert str(e.value) == "ReadTimeout: no reply from the AI service within 180s"


def test_failed_scheduled_review_uses_long_timeout_and_retries_soon(world, mode, monkeypatch):
    from app.providers import llm as llm_mod
    mode("limited")
    built = {}

    class Slow:
        async def complete(self, *a, **k):
            raise llm_mod.LLMError("ReadTimeout: no reply from the AI service within 180s")

    monkeypatch.setattr(llm_mod, "grok_client", lambda **k: built.update(k) or Slow())
    with SessionLocal() as db:
        GO._save_state(db, last_review_ts=0)
        db.commit()
    GO._LAST.clear()
    out = asyncio.run(GO.run_scheduled(SessionLocal, {}, 6))
    assert built["timeout"] == config.GROK_OVERSEER_TIMEOUT_S
    assert "ReadTimeout" in out["error"]
    with SessionLocal() as db:
        assert "within 180s" in GO.get_state(db)["last_error"]
    wait_s = GO._LAST[world["user"]] + 6 * 3600 - int(time.time())
    assert abs(wait_s - config.GROK_OVERSEER_RETRY_MIN * 60) < 5
