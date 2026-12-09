"""Pre-listing screen: safety gates, size gates, unknown-data handling and the score."""
from app.main import ensure_schema_and_demo_user
from app.services import prelisting as PL

ensure_schema_and_demo_user()


def card(addr, **kw):
    base = {"address": addr, "symbol": addr.upper(), "name": addr, "mcap": 40_000_000, "liquidity": 2_000_000,
            "volume_24h": 3_000_000, "age_hours": 120 * 24, "holders": 15_000, "holders_capped": False,
            "holders_g_24h": 2.0, "buy_share": 0.55, "risk": 25, "price_change_h1": 2.0,
            "price_change_h24": 5.0, "sellp_band": "neutral", "whale_class": "neutral", "ath_status": None}
    base.update(kw)
    return base


def facts(**kw):
    base = {"verified": True, "mint_authority": False, "freeze_authority": False, "token_extensions": [],
            "transfer_fee_bps": None, "exit_sell_route": True, "exit_round_trip_loss_pct": 2.5,
            "top10_wallet_pct": 18.0, "checked_at": "2026-12-09T08:00:00"}
    base.update(kw)
    return base


def screen(cards, fx=None, verdicts=None):
    fx = fx if fx is not None else {c["address"]: facts() for c in cards}
    return PL.prelisting_screen(cards, fx, verdicts or {}, 30)


def test_safe_large_coin_passes_and_scores_high():
    out = screen([card("big")])
    assert [r["address"] for r in out["items"]] == ["big"]
    assert out["items"][0]["score"] >= 70
    assert out["items"][0]["stage"]["id"] == "mid"


def test_safety_failures_exclude_entirely():
    cards = [card("mint"), card("freeze"), card("fee"), card("nosell"), card("lossy"), card("rug")]
    fx = {"mint": facts(mint_authority=True), "freeze": facts(freeze_authority=True),
          "fee": facts(transfer_fee_bps=300), "nosell": facts(exit_sell_route=False),
          "lossy": facts(exit_round_trip_loss_pct=25.0), "rug": facts()}
    out = screen(cards, fx, {"rug": "RUG_RISK"})
    assert out["items"] == [] and out["unverified"] == [] and out["growing"] == []


def test_unchecked_contract_goes_to_unverified_not_items():
    out = screen([card("new")], {"new": {"verified": False}})
    assert out["items"] == []
    assert [r["address"] for r in out["unverified"]] == ["new"]
    assert "Mint authority renounced" in out["unverified"][0]["unknown"]


def test_small_or_young_safe_coins_are_growing():
    out = screen([card("tiny", mcap=400_000, liquidity=60_000, volume_24h=90_000), card("young", age_hours=30)])
    assert out["items"] == []
    missed = {r["address"]: r["missed"] for r in out["growing"]}
    assert set(missed) == {"tiny", "young"}
    assert any("days old" in m for m in missed["young"])


def test_concentration_and_size_move_the_score():
    spread = PL.prelisting_score(card("a"), facts(top10_wallet_pct=12))
    held = PL.prelisting_score(card("a"), facts(top10_wallet_pct=60))
    unknown = PL.prelisting_score(card("a"), facts(top10_wallet_pct=None))
    assert spread > unknown > held
    assert PL.prelisting_score(card("a", mcap=90_000_000, liquidity=6_000_000), facts()) > \
        PL.prelisting_score(card("a", mcap=2_000_000, liquidity=150_000), facts())


def test_wash_trading_is_penalised_and_severe_wash_excluded():
    clean = PL.prelisting_score(card("a"), facts())
    churn = PL.prelisting_score(card("a", volume_24h=2_000_000 * 20), facts())
    assert churn < clean
    out = screen([card("washed", volume_24h=2_000_000 * 40)])
    assert out["items"] == [] and out["growing"] == []


def test_min_score_filter_and_legend():
    out = PL.prelisting_screen([card("big")], {"big": facts()}, {}, 30, min_score=99)
    assert out["items"] == []
    assert len(out["gates"]) == 9
    assert abs(sum(w["weight"] for w in out["weights"]) - 1.0) < 1e-9


def test_endpoint_responds():
    from fastapi.testclient import TestClient
    from app.main import app
    r = TestClient(app).get("/api/screener/prelisting")
    assert r.status_code == 200
    body = r.json()
    assert {"items", "unverified", "growing", "gates", "note"} <= set(body)
