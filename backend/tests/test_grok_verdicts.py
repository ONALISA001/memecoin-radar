"""Grok (xAI) as a second, independent AI.

Grok runs its own debate on the same evidence as the main verdict and is stored as
source="grok". It never becomes the coin's main verdict, it is scored on its own, and only
paper accounts with verdict_grok_only trade on it."""
import asyncio
import datetime as dt
import json
import time

import httpx
import pytest

from app import config
from app.database import SessionLocal
from app.main import ensure_schema_and_demo_user
from app.models import Token, TokenVerdict, VerdictOutcome
from app.paper import backtest as BT
from app.paper import filters as F
from app.providers import llm as L
from app.services import ai_verdict as AV
from app.services import outcomes as OC

ensure_schema_and_demo_user()
NOW = int(time.time())


def _at(minutes_ago: float) -> dt.datetime:
    return dt.datetime.utcnow() - dt.timedelta(minutes=minutes_ago)


@pytest.fixture()
def coin():
    with SessionLocal() as db:
        t = Token(chain="solana", address=f"GrokTest{NOW}{id(object())}pump", symbol="GRK")
        db.add(t); db.commit(); tid = t.id

    def add(rating, source, minutes_ago, ev_hash="h1", confidence="medium"):
        with SessionLocal() as db:
            v = TokenVerdict(token_id=tid, rating=rating, source=source, confidence=confidence,
                             evidence_json={"market": {"liquidity_usd": 50000}}, evidence_hash=ev_hash,
                             price_at=0.001, created_at=_at(minutes_ago))
            db.add(v); db.commit()
            return v.id
    yield tid, add
    with SessionLocal() as db:
        ids = [v.id for v in db.query(TokenVerdict).filter(TokenVerdict.token_id == tid)]
        db.query(VerdictOutcome).filter(VerdictOutcome.verdict_id.in_(ids)).delete()
        db.query(TokenVerdict).filter(TokenVerdict.token_id == tid).delete()
        db.query(Token).filter(Token.id == tid).delete()
        db.commit()


def test_grok_client_uses_xai_key_and_url_not_the_main_llm(monkeypatch):
    monkeypatch.setattr(config, "LLM_PROVIDER", "anthropic")
    monkeypatch.setattr(config, "LLM_API_KEY", "main-key")
    monkeypatch.setattr(config, "LLM_EXTRA_BODY", {"chat_template_kwargs": {"thinking": False}})
    monkeypatch.setattr(config, "GROK_API_KEY", "xai-secret")
    monkeypatch.setattr(config, "GROK_BASE_URL", "https://api.x.ai/v1")
    seen = {}

    def handler(req: httpx.Request) -> httpx.Response:
        seen["url"], seen["auth"] = str(req.url), req.headers.get("authorization")
        seen["body"] = json.loads(req.content)
        return httpx.Response(200, json={"choices": [{"message": {"content": "ok"}}]})
    out = asyncio.run(L.grok_client(httpx.MockTransport(handler)).complete("s", "u", "grok-x", 20))
    assert out == "ok"
    assert seen["url"] == "https://api.x.ai/v1/chat/completions"
    assert seen["auth"] == "Bearer xai-secret"
    assert "chat_template_kwargs" not in seen["body"] and seen["body"]["model"] == "grok-x"


def test_grok_key_is_scrubbed_from_errors(monkeypatch):
    monkeypatch.setattr(config, "GROK_API_KEY", "xai-secret")

    def handler(req):
        raise httpx.ConnectError("failed with key xai-secret")
    with pytest.raises(L.LLMError) as e:
        asyncio.run(L.grok_client(httpx.MockTransport(handler)).complete("s", "u", "m", 20))
    assert "xai-secret" not in str(e.value)


def test_grok_enabled_needs_key_and_models(monkeypatch):
    monkeypatch.setattr(config, "GROK_API_KEY", "k")
    monkeypatch.setattr(config, "GROK_QUICK_MODEL", "")
    monkeypatch.setattr(config, "GROK_JUDGE_MODEL", "g")
    assert not L.grok_enabled()
    monkeypatch.setattr(config, "GROK_QUICK_MODEL", "g")
    assert L.grok_enabled()


def test_grok_judges_the_main_verdicts_evidence_once(coin, monkeypatch):
    tid, add = coin
    add("WATCH", "rules", 5, ev_hash="evA")
    monkeypatch.setattr(config, "GROK_QUICK_MODEL", "gq")
    monkeypatch.setattr(config, "GROK_JUDGE_MODEL", "gj")
    monkeypatch.setattr(config, "GROK_VERDICT_PER_TICK", 1)
    monkeypatch.setattr(config, "GROK_DAILY_MAX", 10_000)
    monkeypatch.setattr(config, "GROK_X_SEARCH", False)
    calls = []

    async def fake_debate(ev, llm, quick, judge, track_record=None):
        calls.append((ev, quick, judge))
        return {"rating": "AVOID", "confidence": "high", "source": "llm", "reason": "thin flow",
                "positives": [], "risks": ["x"], "bull": "b", "bear": "r", "llm_rating": "AVOID"}
    monkeypatch.setattr(AV.V, "debate", fake_debate)

    with SessionLocal() as db:
        assert tid in [m.token_id for m in AV.collect_grok(db)]
    res = asyncio.run(AV.run_grok_verdicts(SessionLocal, llm=object()))
    assert res["done"] == 1
    assert calls[0][0] == {"market": {"liquidity_usd": 50000}} and calls[0][1:] == ("gq", "gj")
    with SessionLocal() as db:
        g = db.query(TokenVerdict).filter_by(token_id=tid, source="grok").one()
        assert (g.rating, g.evidence_hash, g.model, g.price_at) == ("AVOID", "evA", "gj", 0.001)
        # Grok's newer row is NOT the coin's main verdict
        assert AV.latest_verdicts(db, [tid])[tid].source == "rules"
        assert AV.latest_verdicts(db, [tid], source="grok")[tid].id == g.id
        # same evidence: no second Grok call
        assert tid not in [m.token_id for m in AV.collect_grok(db)]


def test_gate_verdicts_get_no_grok_opinion(coin):
    tid, add = coin
    add("RUG_RISK", "gate", 5)
    with SessionLocal() as db:
        assert tid not in [m.token_id for m in AV.collect_grok(db)]


def _checks(tid, settings):
    with SessionLocal() as db:
        tok = db.get(Token, tid)
        return {name: (ok, detail) for name, ok, detail in F.strategy_checks(db, settings, tok, {}, NOW)}


def test_paper_default_ignores_grok_and_grok_only_uses_it(coin):
    tid, add = coin
    add("NEUTRAL", "llm", 30)
    add("STRONG_WATCH", "grok", 10)
    base = {"verdict_filter": 1, "verdict_max_age_h": 6.0}
    assert _checks(tid, base)["AI verdict"][0] is False                     # main AI says Neutral
    assert _checks(tid, {**base, "verdict_ai_only": 1})["AI verdict"][0] is False
    ok, detail = _checks(tid, {**base, "verdict_grok_only": 1})["AI verdict"]
    assert ok and "Grok" in detail


def test_grok_only_safety_still_honours_the_gate(coin):
    tid, add = coin
    add("WATCH", "grok", 30)
    add("RUG_RISK", "gate", 10)
    s = {"block_bad_verdicts": 1, "verdict_max_age_h": 6.0, "verdict_grok_only": 1}
    assert _checks(tid, s)["AI verdict not negative"][0] is False


def test_grok_only_account_has_no_verdict_without_grok(coin):
    tid, add = coin
    add("STRONG_WATCH", "llm", 10)
    ok, detail = _checks(tid, {"verdict_filter": 1, "verdict_max_age_h": 6.0, "verdict_grok_only": 1})["AI verdict"]
    assert not ok and detail == "no Grok verdict yet"


def test_backtest_matches_live_sources(coin):
    tid, add = coin
    add("WATCH", "llm", 30)
    add("AVOID", "grok", 10)
    with SessionLocal() as db:
        vs = BT.Verdicts(db, NOW + 60)
    assert vs.at(tid, NOW)[0] == "WATCH"
    assert vs.at(tid, NOW, F.verdict_sources({"verdict_grok_only": 1}, "pick"))[0] == "AVOID"


def test_scorecard_keeps_grok_out_of_main_totals(coin):
    tid, add = coin
    vid_main = add("WATCH", "llm", 30)
    vid_grok = add("WATCH", "grok", 30)          # same coin and rating: must not be deduped away
    with SessionLocal() as db:
        for vid, src, res in ((vid_main, "llm", "right"), (vid_grok, "grok", "wrong")):
            db.add(VerdictOutcome(verdict_id=vid, token_id=tid, rating="WATCH", source=src,
                                  verdict_ts=NOW - 1800, status="done", result=res, ret_24h=1.0))
        db.commit()
        sc = OC.scorecard(db, hours=1)
    assert sc["by_source"]["grok"]["scored"] == 1 and sc["by_source"]["grok"]["wrong"] == 1
    assert sc["by_source"]["llm"]["right"] >= 1
    assert sc["overall"]["scored"] == sum(sc["by_source"][s]["scored"] for s in ("llm", "rules", "gate"))


# ---------------------------------------------------------------- X search
X_REPLY = {"mentions": "some", "trend": "rising", "tone": "BULLISH", "promo_share": "high",
           "rug_warnings": True, "kol_accounts": ["@bigcaller", 7], "notes": "Raid posts; a few say dev sold."}


def test_x_search_request_and_parsing(monkeypatch):
    monkeypatch.setattr(config, "GROK_API_KEY", "xai-secret")
    monkeypatch.setattr(config, "GROK_BASE_URL", "https://api.x.ai/v1")
    seen = {}

    def handler(req: httpx.Request) -> httpx.Response:
        seen["url"], seen["body"] = str(req.url), json.loads(req.content)
        return httpx.Response(200, json={
            "output": [{"type": "custom_tool_call", "call_id": "xs_1", "name": "x_keyword_search"},
                       {"type": "message", "content": [{"type": "output_text", "text": json.dumps(X_REPLY),
                        "annotations": [{"type": "url_citation", "url": "https://x.com/a/status/1"}]}]}],
            "citations": ["https://x.com/a/status/1", "https://x.com/b/status/2"],
            "usage": {"input_tokens": 900, "output_tokens": 80,
                      "server_side_tool_usage_details": {"x_search_calls": 2, "x_posts_fetched": 31}}})
    res = asyncio.run(L.grok_client(httpx.MockTransport(handler)).x_search("q", "grok-x", "2026-12-01", 2))
    assert seen["url"] == "https://api.x.ai/v1/responses"
    assert seen["body"]["tools"] == [{"type": "x_search", "from_date": "2026-12-01"}]
    assert seen["body"]["max_turns"] == 2 and seen["body"]["model"] == "grok-x"
    assert res["citations"] == ["https://x.com/a/status/1", "https://x.com/b/status/2"]
    assert res["posts_fetched"] == 31 and json.loads(res["text"])["mentions"] == "some"


class FakeX:
    def __init__(self, text=None, fail=False):
        self.text, self.fail, self.prompts = text, fail, []

    async def x_search(self, prompt, model, from_date, max_turns=2):
        self.prompts.append((prompt, from_date, max_turns))
        if self.fail:
            raise L.LLMError("HTTPStatusError: 429")
        return {"text": self.text, "citations": ["https://x.com/a/status/1", "javascript:alert(1)"],
                "posts_fetched": 12}


def test_x_social_is_normalised(monkeypatch):
    monkeypatch.setattr(config, "GROK_X_DAYS", 2)
    fx = FakeX("Searching...\n" + json.dumps({**X_REPLY, "trend": "to the moon"}))
    out = asyncio.run(AV.x_social(fx, "PEPE", "Mint111", now=dt.datetime(2026, 12, 3, 15)))
    assert out["status"] == "ok" and out["since"] == "2026-12-01"
    assert (out["mentions"], out["trend"], out["tone"], out["promo_share"]) == ("some", "unknown", "bullish", "high")
    assert out["rug_warnings"] is True and out["kol_accounts"] == ["bigcaller"]
    assert out["links"] == ["https://x.com/a/status/1"] and out["posts_fetched"] == 12
    assert "Mint111" in fx.prompts[0][0] and "$PEPE" in fx.prompts[0][0]


def test_x_social_failure_never_blocks_the_verdict():
    assert asyncio.run(AV.x_social(FakeX(fail=True), "X", "Mint"))["status"] == "unavailable"
    assert asyncio.run(AV.x_social(FakeX("no json here"), "X", "Mint"))["status"] == "unavailable"


def test_grok_verdict_includes_x_findings(coin, monkeypatch):
    tid, add = coin
    add("WATCH", "rules", 5, ev_hash="evX")
    for k, v in (("GROK_QUICK_MODEL", "gq"), ("GROK_JUDGE_MODEL", "gj"), ("GROK_VERDICT_PER_TICK", 1),
                 ("GROK_DAILY_MAX", 10_000), ("GROK_X_SEARCH", True)):
        monkeypatch.setattr(config, k, v)
    seen = []

    async def fake_debate(ev, llm, quick, judge, track_record=None):
        seen.append(ev)
        return {"rating": "NEUTRAL", "confidence": "low", "source": "llm", "reason": "promo heavy",
                "positives": [], "risks": [], "bull": "b", "bear": "r", "llm_rating": "NEUTRAL"}
    monkeypatch.setattr(AV.V, "debate", fake_debate)
    res = asyncio.run(AV.run_grok_verdicts(SessionLocal, llm=FakeX(json.dumps(X_REPLY))))
    assert res["done"] == 1 and res["x_searches"] == 1 and res["x_posts"] == 12
    assert seen[0]["x_social"]["promo_share"] == "high" and seen[0]["market"] == {"liquidity_usd": 50000}
    with SessionLocal() as db:
        g = db.query(TokenVerdict).filter_by(token_id=tid, source="grok").one()
        assert g.evidence_json["x_social"]["rug_warnings"] is True
        main = db.query(TokenVerdict).filter_by(token_id=tid, source="rules").one()
        assert "x_social" not in main.evidence_json          # only Grok saw X


def test_x_search_daily_limits(coin, monkeypatch):
    """Past the daily search or post limit, Grok's verdicts go ahead without searching X."""
    tid, add = coin
    for k, v in (("GROK_QUICK_MODEL", "gq"), ("GROK_JUDGE_MODEL", "gj"), ("GROK_VERDICT_PER_TICK", 1),
                 ("GROK_DAILY_MAX", 10_000), ("GROK_X_SEARCH", True)):
        monkeypatch.setattr(config, k, v)

    async def fake_debate(ev, llm, quick, judge, track_record=None):
        return {"rating": "NEUTRAL", "confidence": "low", "source": "llm", "reason": "r",
                "positives": [], "risks": [], "bull": "b", "bear": "r", "llm_rating": "NEUTRAL"}
    monkeypatch.setattr(AV.V, "debate", fake_debate)
    with SessionLocal() as db:
        searches, posts = AV.x_used_24h(db)
    # one search left under the cap: the first coin searches X, the second doesn't
    monkeypatch.setattr(config, "GROK_X_DAILY_MAX", searches + 1)
    monkeypatch.setattr(config, "GROK_X_DAILY_POSTS", 10 ** 9)
    fx = FakeX(json.dumps(X_REPLY))
    add("WATCH", "rules", 5, ev_hash="lim1")
    r1 = asyncio.run(AV.run_grok_verdicts(SessionLocal, llm=fx))
    add("WATCH", "rules", 1, ev_hash="lim2")
    r2 = asyncio.run(AV.run_grok_verdicts(SessionLocal, llm=fx))
    assert r1["x_searches"] == 1 and r2.get("x_skipped") == 1 and len(fx.prompts) == 1
    assert r2["x_used_24h"]["searches"] == searches + 1
    with SessionLocal() as db:
        rows = db.query(TokenVerdict).filter_by(token_id=tid, source="grok").order_by(TokenVerdict.id).all()
        assert rows[0].evidence_json["x_social"]["status"] == "ok"
        assert rows[1].evidence_json["x_social"]["status"] == "skipped"
        assert "search limit" in rows[1].evidence_json["x_social"]["reason"]
        assert AV.x_limit_reached(0, config.GROK_X_DAILY_POSTS) is not None   # post limit too
