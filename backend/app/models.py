"""Database models — §27. Time-series snapshots are the backbone (§33)."""
from sqlalchemy import (
    Column, Integer, BigInteger, String, Float, DateTime, ForeignKey, JSON, Text,
    UniqueConstraint, Index, Boolean,
)
from sqlalchemy.sql import func

from .database import Base


class User(Base):
    __tablename__ = "users"
    id = Column(Integer, primary_key=True)
    email = Column(String(255), unique=True, nullable=False)
    password_hash = Column(String(255), nullable=False)
    api_token = Column(String(128), unique=True, index=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())


class Token(Base):
    __tablename__ = "tokens"
    id = Column(Integer, primary_key=True)
    address = Column(String(128), unique=True, nullable=False, index=True)
    chain = Column(String(32), index=True, default="solana")
    name = Column(String(160))
    symbol = Column(String(32), index=True)
    image_url = Column(String(512))
    description = Column(Text)
    deployer = Column(String(128))
    pair_address = Column(String(128))
    dex = Column(String(64))
    url = Column(String(512))
    archetype = Column(String(32))           # simulation archetype label (mock providers)
    state_json = Column(JSON)                # persisted simulator state (deterministic mocks)
    first_seen_at = Column(DateTime(timezone=True), server_default=func.now())
    token_created_at = Column(BigInteger)    # epoch ms from provider (needs 64-bit on Postgres)
    new_token_evented = Column(Boolean, default=False)  # v3: "new token" event emitted once ever
    discovery_source = Column(String(16))    # new_pool | boost | profile (first source wins)
    launch_alert = Column(String(8))         # launch-safety alert: None | sent | skipped | failed

    __table_args__ = (Index("ix_tokens_chain_addr", "chain", "address"),)


class TokenPair(Base):
    __tablename__ = "token_pairs"
    id = Column(Integer, primary_key=True)
    token_id = Column(Integer, ForeignKey("tokens.id"), index=True)
    dex = Column(String(64))
    pair_address = Column(String(128), unique=True)
    liquidity_usd = Column(Float)
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())


class PriceSnapshot(Base):
    __tablename__ = "price_snapshots"
    id = Column(Integer, primary_key=True)
    token_id = Column(Integer, ForeignKey("tokens.id"))
    ts = Column(Integer)                     # epoch seconds, 5-min bucket
    price_usd = Column(Float)
    mcap = Column(Float)
    fdv = Column(Float)
    __table_args__ = (Index("ix_price_tok_ts", "token_id", "ts"),)


class VolumeSnapshot(Base):
    __tablename__ = "volume_snapshots"
    id = Column(Integer, primary_key=True)
    token_id = Column(Integer, ForeignKey("tokens.id"))
    ts = Column(Integer)
    volume = Column(Float)                   # USD traded within the bucket
    txns = Column(Integer)
    buys = Column(Integer)
    sells = Column(Integer)
    __table_args__ = (Index("ix_vol_tok_ts", "token_id", "ts"),)


class LiquiditySnapshot(Base):
    __tablename__ = "liquidity_snapshots"
    id = Column(Integer, primary_key=True)
    token_id = Column(Integer, ForeignKey("tokens.id"))
    ts = Column(Integer)
    liquidity_usd = Column(Float)
    __table_args__ = (Index("ix_liq_tok_ts", "token_id", "ts"),)


class HolderSnapshot(Base):
    __tablename__ = "holder_snapshots"
    id = Column(Integer, primary_key=True)
    token_id = Column(Integer, ForeignKey("tokens.id"))
    ts = Column(Integer)
    holders = Column(Integer)
    top10_pct = Column(Float)
    deployer_pct = Column(Float)
    new_wallets = Column(Integer)            # within bucket
    active_wallets = Column(Integer)
    whale_net_usd = Column(Float)            # net whale flow within bucket
    __table_args__ = (Index("ix_hold_tok_ts", "token_id", "ts"),)


class SocialSnapshot(Base):
    __tablename__ = "social_snapshots"
    id = Column(Integer, primary_key=True)
    token_id = Column(Integer, ForeignKey("tokens.id"))
    ts = Column(Integer)
    mentions = Column(Integer)               # within bucket
    engagement = Column(Integer)
    unique_accounts = Column(Integer)
    likes = Column(Integer)
    reposts = Column(Integer)
    replies = Column(Integer)
    sentiment = Column(Float)                # -1..1
    influencer_posts = Column(Integer)
    low_quality_share = Column(Float)        # 0..1 share of bot-like accounts
    __table_args__ = (Index("ix_soc_tok_ts", "token_id", "ts"),)


class SocialPost(Base):
    __tablename__ = "social_posts"
    id = Column(Integer, primary_key=True)
    token_id = Column(Integer, ForeignKey("tokens.id"))
    ts = Column(Integer)
    author = Column(String(64))
    text = Column(Text)
    likes = Column(Integer, default=0)
    reposts = Column(Integer, default=0)
    quality = Column(Float, default=0.5)     # account quality 0..1
    __table_args__ = (Index("ix_post_tok_ts", "token_id", "ts"),)


class TelegramPost(Base):
    """A post from a watched PUBLIC Telegram call channel (t.me/s preview)."""
    __tablename__ = "telegram_posts"
    id = Column(Integer, primary_key=True)
    channel = Column(String(64), index=True)
    post_id = Column(String(96), unique=True)    # "<channel>/<n>"
    ts = Column(Integer, index=True)
    views = Column(Integer, default=0)
    text = Column(String(500))
    mints_json = Column(JSON)                     # contract addresses found in the post/links


class NewsArticle(Base):
    __tablename__ = "news_articles"
    id = Column(Integer, primary_key=True)
    ts = Column(Integer, index=True)
    source = Column(String(64))
    title = Column(String(300))
    url = Column(String(512))
    narrative = Column(String(120), index=True)
    sentiment = Column(Float)
    relevance = Column(Float)
    entities_json = Column(JSON)             # ["SYM", ...]


class Narrative(Base):
    __tablename__ = "narratives"
    id = Column(Integer, primary_key=True)
    name = Column(String(120), unique=True)
    kind = Column(String(16), default="seeded")   # seeded | auto
    keywords_json = Column(JSON)
    score = Column(Float, default=0)
    mentions_growth = Column(Float, default=0)
    token_count = Column(Integer, default=0)
    abnormal_volume_tokens = Column(Integer, default=0)
    strong_candidates = Column(Integer, default=0)
    cross_platform = Column(String(8), default="LOW")  # HIGH/MED/LOW
    first_seen_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())


class TokenNarrative(Base):
    __tablename__ = "token_narratives"
    token_id = Column(Integer, ForeignKey("tokens.id"), primary_key=True)
    narrative_id = Column(Integer, ForeignKey("narratives.id"), primary_key=True)
    relevance = Column(Float, default=0.5)


class WalletActivity(Base):
    __tablename__ = "wallet_activity"
    id = Column(Integer, primary_key=True)
    token_id = Column(Integer, ForeignKey("tokens.id"))
    ts = Column(Integer)
    wallet = Column(String(128))
    side = Column(String(8))                 # buy | sell
    amount_usd = Column(Float)
    kind = Column(String(24), default="whale")  # whale | deployer | fresh_wallet
    __table_args__ = (Index("ix_wa_tok_ts", "token_id", "ts"),)


class RiskEvent(Base):
    __tablename__ = "risk_events"
    id = Column(Integer, primary_key=True)
    token_id = Column(Integer, ForeignKey("tokens.id"), index=True)
    ts = Column(Integer, index=True)
    category = Column(String(48))
    severity = Column(String(12))            # info | warn | high
    message = Column(String(400))
    telegram_sent = Column(Boolean)          # high-severity events pushed to Telegram
    ai_note = Column(String(600))            # AI read attached to the Telegram alert


class TrendScore(Base):
    __tablename__ = "trend_scores"
    id = Column(Integer, primary_key=True)
    token_id = Column(Integer, ForeignKey("tokens.id"))
    ts = Column(Integer, index=True)
    trend = Column(Float)
    fomo = Column(Float)
    fomo_class = Column(String(16))
    risk = Column(Float)
    risk_class = Column(String(16))
    confidence = Column(String(8))           # HIGH | MEDIUM | LOW (§19)
    emerging = Column(Boolean, default=False)
    kind = Column(String(8), default="live", index=True)  # live | retro (backtest)
    components_json = Column(JSON)           # full explainability payload (§35)
    __table_args__ = (
        Index("ix_ts_tok_ts", "token_id", "ts"),
        Index("ix_ts_ts_trend", "ts", "trend"),
        Index("ix_ts_ts_risk", "ts", "risk"),
    )


class Alert(Base):
    __tablename__ = "alerts"
    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id"), index=True)
    name = Column(String(160))
    condition_json = Column(JSON)            # {metric, op, value, scope, address?}
    channel_json = Column(JSON)              # {type: browser|webhook, url?}
    enabled = Column(Boolean, default=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())


class Watchlist(Base):
    __tablename__ = "watchlists"
    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id"), index=True)
    token_id = Column(Integer, ForeignKey("tokens.id"), index=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    __table_args__ = (UniqueConstraint("user_id", "token_id", name="uq_watch"),)


class AlertEvent(Base):
    __tablename__ = "alert_events"
    id = Column(Integer, primary_key=True)
    alert_id = Column(Integer, ForeignKey("alerts.id"), index=True)
    token_id = Column(Integer, ForeignKey("tokens.id"), nullable=True)
    ts = Column(Integer, index=True)
    payload_json = Column(JSON)
    delivered_json = Column(JSON)            # per-channel delivery result
    read = Column(Boolean, default=False)


class SignalOutcome(Base):
    """Forward outcomes attached to score snapshots (backtesting, §21).
    Labels are produced lazily once the horizon has elapsed."""
    __tablename__ = "signal_outcomes"
    id = Column(Integer, primary_key=True)
    token_id = Column(Integer, ForeignKey("tokens.id"), index=True)
    ts = Column(Integer, index=True)                    # score snapshot time
    horizon_secs = Column(Integer)
    trend = Column(Float)
    fomo = Column(Float)
    risk = Column(Float)
    emerging = Column(Boolean, default=False)
    kind = Column(String(8), default="live")            # live | retro
    fwd_ret_pct = Column(Float)
    max_dd_pct = Column(Float)
    outcome = Column(String(16))                        # continued | faded | reversal | rug | neutral
    __table_args__ = (Index("ix_outcomes_unique", "token_id", "ts", "horizon_secs"),)


class SignalEvent(Base):
    """Notable market-intelligence events for the per-token signal timeline,
    the global live-intelligence feed, chains and alert/rules (v2/v3).
    Enriched rows (importance/confidence/checklist) are written by engine.intel;
    write path is cooldown-deduped with escalation keys (§43)."""
    __tablename__ = "signal_events"
    id = Column(Integer, primary_key=True)
    token_id = Column(Integer, ForeignKey("tokens.id"), index=True)
    ts = Column(Integer, index=True)
    kind = Column(String(32), index=True)
    key = Column(String(64), default="")
    title = Column(String(200))
    detail = Column(String(600))
    severity = Column(String(12), default="info")
    metrics_json = Column(JSON)
    # v3 enrichment (additive, nullable for backward compat)
    category = Column(String(16), index=True)          # new|momentum|volume|flow|whales|holders|liquidity|ath|reversal|distribution|risk|pattern
    importance = Column(String(8), index=True)         # LOW|MEDIUM|HIGH|CRITICAL
    importance_score = Column(Integer, default=0)
    confidence = Column(Integer, default=0)
    signal_text = Column(String(300))
    why_json = Column(JSON)
    concern = Column(String(300))
    chain_json = Column(JSON)
    checklist_json = Column(JSON)
    __table_args__ = (Index("ix_sigev_dedupe", "token_id", "kind", "key", "ts"),
                      Index("ix_sigev_feed", "ts", "importance_score"),)


class SignalEventOutcome(Base):
    """Forward returns after intelligence events (v3 §49 validation)."""
    __tablename__ = "signal_event_outcomes"
    id = Column(Integer, primary_key=True)
    event_id = Column(Integer, ForeignKey("signal_events.id"), index=True)
    token_id = Column(Integer, ForeignKey("tokens.id"), index=True)
    ts = Column(Integer, index=True)
    horizon_secs = Column(Integer)
    kind = Column(String(32), index=True)
    category = Column(String(16))
    importance = Column(String(8))
    fwd_ret_pct = Column(Float)
    max_dd_pct = Column(Float)
    max_up_pct = Column(Float)
    __table_args__ = (Index("ix_evout_unique", "event_id", "horizon_secs"),)


class TokenRiskCheck(Base):
    """Real on-chain risk facts from Solana RPC (Helius). One row per check;
    latest row per token is what the API serves."""
    __tablename__ = "token_risk_checks"
    id = Column(Integer, primary_key=True)
    token_id = Column(Integer, ForeignKey("tokens.id"), index=True, nullable=False)
    checked_at = Column(DateTime(timezone=True), server_default=func.now(), index=True)
    ok = Column(Boolean, default=False)
    error = Column(String(200))
    mint_authority = Column(String(64))      # None/"" = renounced (good)
    freeze_authority = Column(String(64))    # None/"" = none (good)
    supply = Column(Float)
    decimals = Column(Integer)
    top1_pct = Column(Float)
    top10_pct = Column(Float)
    holders_sampled = Column(Integer)
    token_2022 = Column(Boolean, default=False)
    holders_count = Column(Integer)          # REAL distinct holder wallets (None = unknown)
    holders_capped = Column(Boolean, default=False)   # True => "at least" (page cap hit)
    top1_wallet_pct = Column(Float)          # largest REAL wallet % (pools/PDAs/burn excluded)
    top10_wallet_pct = Column(Float)         # top-10 REAL wallets %
    excluded_pct = Column(Float)             # % held by pools / program accounts / burn
    # Token-2022 extensions: comma list of ACTIVE risky ones. None = not analysed, "" = none risky
    token_extensions = Column(String(200))
    transfer_fee_bps = Column(Integer)       # None = no transfer-fee extension
    transfer_fee_mutable = Column(Boolean)
    # Exit analyst (Jupiter round-trip quote). sell_route None = not checked / errored
    exit_sol_in = Column(Float)
    exit_buy_route = Column(Boolean)
    exit_sell_route = Column(Boolean)
    exit_round_trip_loss_pct = Column(Float)
    exit_route = Column(String(120))
    exit_error = Column(String(200))


class TokenLaunchForensics(Base):
    """Wallet-level launch analysis (bundles, snipers, funders). One row per token:
    launch facts never change, so a token is analysed once (errors retried)."""
    __tablename__ = "token_launch_forensics"
    id = Column(Integer, primary_key=True)
    token_id = Column(Integer, ForeignKey("tokens.id"), unique=True, index=True, nullable=False)
    analysed_at = Column(DateTime(timezone=True), server_default=func.now())
    status = Column(String(16))              # ok | too_active | no_data | error
    error = Column(String(200))
    method = Column(String(8))               # gtfa | rpc
    creator = Column(String(64))
    launch_slot = Column(BigInteger)
    launch_time = Column(BigInteger)
    dev_buy_pct = Column(Float)
    bundle_wallets = Column(Integer)
    bundle_pct = Column(Float)
    sniper_wallets = Column(Integer)
    sniper_pct = Column(Float)
    early_buyers = Column(Integer)
    early_pct = Column(Float)
    fresh_early_wallets = Column(Integer)
    shared_funder_wallets = Column(Integer)
    funded_by_creator = Column(Integer)
    funder_checked = Column(Integer)
    dev_holds_pct = Column(Float)            # at analysis time
    snipers_hold_pct = Column(Float)         # at analysis time
    wallets_json = Column(JSON)              # evidence: [{wallet, role, slot_offset, pct, funder?, fresh?}]


class CreatorProfile(Base):
    """Creator track record (earlier launches, dump conduct, power). One row per creator
    wallet, re-scored after CREATOR_TTL_H. Model ported from GMGN dev-score (MIT)."""
    __tablename__ = "creator_profiles"
    id = Column(Integer, primary_key=True)
    creator = Column(String(64), unique=True, index=True, nullable=False)
    scored_at = Column(DateTime(timezone=True), server_default=func.now(), index=True)
    status = Column(String(16))              # ok | new | error
    error = Column(String(200))
    method = Column(String(8))               # gtfa | rpc
    band = Column(String(16))                # clean | mixed | avoid | stay_away | new
    total = Column(Float)
    conduct = Column(Float)
    power = Column(Float)
    dump_tier = Column(String(16))
    launches = Column(Integer)
    txs_scanned = Column(Integer)
    score_json = Column(JSON)                # full breakdown + per-coin evidence


class TokenVerdict(Base):
    """AI verdict history (bull / bear / judge, or gate / rules). Market values at the
    time are kept so outcomes can be scored later (did the call age well?)."""
    __tablename__ = "token_verdicts"
    id = Column(Integer, primary_key=True)
    token_id = Column(Integer, ForeignKey("tokens.id"), index=True, nullable=False)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), index=True)
    rating = Column(String(16))              # STRONG_WATCH | WATCH | NEUTRAL | AVOID | RUG_RISK | REVIEW
    confidence = Column(String(8))
    source = Column(String(8))               # llm | rules | gate
    reason = Column(Text)
    positives_json = Column(JSON)
    risks_json = Column(JSON)
    bull = Column(Text)
    bear = Column(Text)
    llm_rating = Column(String(16))          # judge's raw rating before the safety caps
    model = Column(String(64))
    evidence_json = Column(JSON)
    evidence_hash = Column(String(16))
    price_at = Column(Float)
    mcap_at = Column(Float)
    liquidity_at = Column(Float)
    telegram_sent = Column(Boolean, default=False)


class VerdictOutcome(Base):
    """What happened after a verdict: returns at 1h / 6h / 24h, best and worst point,
    liquidity collapse, and whether the call was right. One row per verdict."""
    __tablename__ = "verdict_outcomes"
    id = Column(Integer, primary_key=True)
    verdict_id = Column(Integer, ForeignKey("token_verdicts.id"), unique=True, index=True, nullable=False)
    token_id = Column(Integer, ForeignKey("tokens.id"), index=True, nullable=False)
    rating = Column(String(16))
    source = Column(String(8))
    verdict_ts = Column(Integer, index=True)  # epoch seconds
    price_at = Column(Float)
    liquidity_at = Column(Float)
    ret_1h = Column(Float)                   # % change in price
    ret_6h = Column(Float)
    ret_12h = Column(Float)
    ret_24h = Column(Float)
    judge_h = Column(Integer)                # hours after the call it was judged (None = legacy 24h)
    ret_judge = Column(Float)                # % change at the judging point
    max_up_judge = Column(Float)             # best / worst point up to the judging point, %
    max_dd_judge = Column(Float)
    liq_change_judge = Column(Float)
    max_up_24h = Column(Float)               # best point vs price_at, %
    max_dd_24h = Column(Float)               # worst point vs price_at, %
    liq_change_24h = Column(Float)           # %
    rugged = Column(Boolean)
    data_source = Column(String(24))         # snapshots | dexscreener
    status = Column(String(10), default="pending")   # pending | judged | done | no_data
    result = Column(String(8))               # right | wrong | mixed (set at the judging point)
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())


class DataSource(Base):
    __tablename__ = "data_sources"
    id = Column(Integer, primary_key=True)
    name = Column(String(64), unique=True)
    kind = Column(String(24))                # market | social | onchain | news
    status = Column(String(16), default="ok")  # ok | mock | degraded | down
    last_ok_at = Column(DateTime(timezone=True), server_default=func.now())
    meta_json = Column(JSON)


class SystemLog(Base):
    __tablename__ = "system_logs"
    id = Column(Integer, primary_key=True)
    ts = Column(Integer, index=True)
    level = Column(String(8))
    source = Column(String(64))
    message = Column(String(500))


# ---------------------------------------------------------------- v4 paper trading
class StrategyVersion(Base):
    """Immutable strategy configuration snapshot (v4 §22). Trades link here so
    historical trades always keep the exact config that produced them."""
    __tablename__ = "strategy_versions"
    id = Column(Integer, primary_key=True)
    name = Column(String(64))                # e.g. "Momentum"
    version = Column(String(16))             # e.g. "4.0"
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    config_json = Column(JSON)               # full frozen configuration


class DemoAccount(Base):
    """Virtual-funds demo account (v4 §2). No path from here touches a chain,
    wallet, key or exchange — execution is virtual accounting only (§26)."""
    __tablename__ = "demo_accounts"
    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id"), index=True)
    label = Column(String(64), default="AI Paper Trader")
    starting_cash = Column(Float, default=10000.0)
    cash = Column(Float, default=10000.0)
    active = Column(Boolean, default=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    last_event_id = Column(Integer, default=0)     # idempotent signal cursor (§31)
    settings_json = Column(JSON)                    # §3 user-configurable settings
    strategy_version_id = Column(Integer, ForeignKey("strategy_versions.id"))
    peak_equity = Column(Float, default=10000.0)    # for drawdown tracking
    day_ts = Column(Integer, default=0)             # UTC day bucket for daily loss
    day_realized = Column(Float, default=0.0)
    consec_losses = Column(Integer, default=0)
    consec_wins = Column(Integer, default=0)
    halt_until = Column(Integer)                    # unix ts: no NEW buys until then (auto-resume)
    halt_reason = Column(String(16))                # loss_streak | drawdown
    strategy_key = Column(String(32))               # None = main account; else Strategy Lab preset


class PaperSignal(Base):
    """AI signal handed to the risk engine (v4 §4). Deduped on
    (account, source_event) — reprocessing the same event can never create a
    second signal/position (§31)."""
    __tablename__ = "paper_signals"
    id = Column(Integer, primary_key=True)
    account_id = Column(Integer, ForeignKey("demo_accounts.id"), index=True)
    token_id = Column(Integer, ForeignKey("tokens.id"), index=True)
    ts = Column(Integer, index=True)
    action = Column(String(8))               # BUY | SELL
    kind = Column(String(32))                # source event kind
    source_event_id = Column(Integer)        # signal_events.id — dedupe anchor
    price = Column(Float)                    # price at signal time
    confidence = Column(Float)               # 0–100
    importance = Column(String(8))
    importance_score = Column(Integer)
    risk_score = Column(Float)
    market_regime = Column(String(24))
    metrics_json = Column(JSON)              # §4 signal factor metrics
    why_json = Column(JSON)                  # §5 structured explanation
    concern = Column(String(300))
    status = Column(String(12), default="pending", index=True)  # approved | rejected
    reject_reason = Column(String(200))
    risk_decision_json = Column(JSON)        # every check the risk engine ran (§6)
    __table_args__ = (
        UniqueConstraint("account_id", "source_event_id", name="uq_signal_source"),
        Index("ix_papersig_feed", "account_id", "ts"),
    )


class PaperPosition(Base):
    """Position lifecycle = the trade ledger (v4 §9)."""
    __tablename__ = "paper_positions"
    id = Column(Integer, primary_key=True)
    account_id = Column(Integer, ForeignKey("demo_accounts.id"), index=True)
    signal_id = Column(Integer, ForeignKey("paper_signals.id"))
    strategy_version_id = Column(Integer, ForeignKey("strategy_versions.id"))
    token_id = Column(Integer, ForeignKey("tokens.id"), index=True)
    status = Column(String(8), default="open", index=True)      # open | closed
    entry_ts = Column(Integer, index=True)
    signal_price = Column(Float)
    entry_price = Column(Float)              # after slippage (§7)
    qty = Column(Float)
    size_usd = Column(Float)                 # notional requested
    cost_usd = Column(Float)                 # size − entry fee
    entry_fee = Column(Float)
    slippage_pct = Column(Float)
    stop_price = Column(Float)
    target_price = Column(Float)
    trail_pct = Column(Float)                # 0/None = trailing disabled
    peak_price = Column(Float)
    ai_confidence = Column(Float)
    risk_score = Column(Float)
    market_regime = Column(String(24))
    metrics_json = Column(JSON)              # signal factors at entry (§13)
    why_json = Column(JSON)                  # decision explanation (§5)
    max_hold_secs = Column(Integer)
    # close side
    exit_ts = Column(Integer)
    exit_price = Column(Float)
    exit_reason = Column(String(32), index=True)   # STOP_LOSS | TAKE_PROFIT | TRAILING_STOP |
                                                   # SELL_SIGNAL | CONFIDENCE_COLLAPSE |
                                                   # RISK_EXIT | LIQUIDITY_EXIT | MAX_HOLD |
                                                   # MANUAL | SLIPPAGE_EXEC
    exit_fee = Column(Float)
    realized_pnl = Column(Float)
    pnl_pct = Column(Float)
    hold_secs = Column(Integer)
    trough_price = Column(Float)             # lowest price seen while open (post-mortem MAE)


class PaperTradeReview(Base):
    """Post-mortem of one closed paper trade (paper/postmortem.py).

    Written provisionally at close from what happened during the trade, then
    finalized once POSTMORTEM_HOURS of real prices after the exit are in, so
    'stopped out, then recovered' and 'rugged after we left' can be judged."""
    __tablename__ = "paper_trade_reviews"
    id = Column(Integer, primary_key=True)
    position_id = Column(Integer, ForeignKey("paper_positions.id"), unique=True, index=True)
    account_id = Column(Integer, ForeignKey("demo_accounts.id"), index=True)
    token_id = Column(Integer, ForeignKey("tokens.id"), index=True)
    exit_ts = Column(Integer, index=True)
    reviewed_ts = Column(Integer)
    status = Column(String(12), default="provisional", index=True)   # provisional | final
    outcome = Column(String(8))              # win | loss
    cause = Column(String(24), index=True)   # see postmortem.CAUSES
    lesson = Column(String(300))
    pnl_pct = Column(Float)
    mfe_pct = Column(Float)                  # best point while open, vs entry
    mae_pct = Column(Float)                  # worst point while open, vs entry
    post_max_pct = Column(Float)             # best price after exit, vs ENTRY
    post_min_pct = Column(Float)             # worst price after exit, vs ENTRY
    post_end_pct = Column(Float)             # price at the end of the window, vs ENTRY
    post_hours = Column(Float)               # hours of real post-exit data seen
    reached_target_after = Column(Boolean)   # price later hit the entry's target level
    rugged = Column(Boolean)
    entry_chg_1h = Column(Float)             # how far it had already run in the hour before entry
    facts_json = Column(JSON)


class PaperTradeEvent(Base):
    """Chronological event stream per account (v4 §14)."""
    __tablename__ = "paper_trade_events"
    id = Column(Integer, primary_key=True)
    account_id = Column(Integer, ForeignKey("demo_accounts.id"), index=True)
    position_id = Column(Integer, ForeignKey("paper_positions.id"), index=True)
    signal_id = Column(Integer, ForeignKey("paper_signals.id"), index=True)  # retention look-ups
    ts = Column(Integer, index=True)
    kind = Column(String(12), index=True)    # SIGNAL RISK BUY SELL POSITION PROFIT LOSS SYSTEM
    title = Column(String(200))
    detail = Column(String(500))
    data_json = Column(JSON)


class EquitySnapshot(Base):
    """Portfolio equity time series (§16 charts, §30 PerformanceSnapshot)."""
    __tablename__ = "equity_snapshots"
    id = Column(Integer, primary_key=True)
    account_id = Column(Integer, ForeignKey("demo_accounts.id"), index=True)
    ts = Column(Integer, index=True)
    equity = Column(Float)
    cash = Column(Float)
    invested = Column(Float)
    unrealized = Column(Float)
    realized_cum = Column(Float)
    drawdown_pct = Column(Float)
    __table_args__ = (Index("ix_equity_acc_ts", "account_id", "ts", unique=True),)


class BacktestRun(Base):
    """Strategy backtests over recorded signal+price history (§20) and the
    frame series for historical replay (§21)."""
    __tablename__ = "backtest_runs"
    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id"), index=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    mode = Column(String(8), default="backtest")   # backtest | replay
    start_ts = Column(Integer)
    end_ts = Column(Integer)
    params_json = Column(JSON)                      # capital + strategy overrides
    result_json = Column(JSON)                      # summary stats
    frames_json = Column(JSON)                      # replay mode: per-tick frames
    status = Column(String(12), default="done")
    note = Column(String(300))


class StrategyProposal(Base):
    """A change the strategy supervisor suggests for the paper trader. Nothing happens
    until the owner approves it (retire a strategy, start a challenger, promote a
    challenger, or apply a post-mortem fix to the main account)."""
    __tablename__ = "strategy_proposals"
    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id"), index=True)
    created_ts = Column(Integer, index=True)
    kind = Column(String(16))                # retire | challenger | promote | fix_main
    fingerprint = Column(String(64), index=True)   # dedupe: same suggestion isn't re-proposed
    account_id = Column(Integer, ForeignKey("demo_accounts.id"))   # the account it concerns
    title = Column(String(160))
    reason = Column(Text)
    evidence_json = Column(JSON)             # stats, post-mortem cause, backtest check
    change_json = Column(JSON)               # settings to apply / challenger settings
    ai_note = Column(Text)                   # optional LLM explanation
    status = Column(String(12), default="pending", index=True)   # pending | approved | rejected | expired | undone
    decided_ts = Column(Integer)
    result_json = Column(JSON)               # what approving actually did
    origin = Column(String(8))               # rules (supervisor) | grok (Grok overseer); NULL = rules
    decided_by = Column(String(8))           # owner | grok
    grok_json = Column(JSON)                 # Grok overseer's call: decision, reason, tier, confidence


class PriorityPick(Base):
    """A coin entering the Priority list (or the Early list), with the price then, labelled later
    with what happened 1h and 4h after: the list's own track record."""
    __tablename__ = "priority_picks"
    id = Column(Integer, primary_key=True)
    token_id = Column(Integer, ForeignKey("tokens.id"), index=True)
    list_kind = Column(String(8))            # passing | early
    ts = Column(Integer, index=True)
    score = Column(Float)
    price = Column(Float)
    ret_1h = Column(Float)                   # % price change 1h after the pick
    ret_4h = Column(Float)
    max_up_4h = Column(Float)                # best point within 4h, %
    max_dd_4h = Column(Float)                # worst point within 4h, %
    status = Column(String(8), default="open")   # open | done | no_data


class TrendAccount(Base):
    """Trend and buy-and-hold paper accounts on established coins (paper/trend.py), separate from the memecoin accounts."""
    __tablename__ = "trend_accounts"
    id = Column(Integer, primary_key=True)
    key = Column(String(16), unique=True)    # trend | hold
    label = Column(String(64))
    starting_cash = Column(Float)
    created_ts = Column(Integer)
    updated_ts = Column(Integer)
    last_day = Column(Integer, default=0)    # finished UTC day the last decision was based on
    sleeves_json = Column(JSON)              # {coin: {cash, qty, day, seen}}
    signals_json = Column(JSON)              # {coin: {target, checks, close}} of the last decision
    prices_json = Column(JSON)               # {coin: live price} at updated_ts


class TrendTrade(Base):
    __tablename__ = "trend_trades"
    id = Column(Integer, primary_key=True)
    account_id = Column(Integer, ForeignKey("trend_accounts.id"), index=True)
    ts = Column(Integer)
    day = Column(Integer)
    coin = Column(String(12))
    side = Column(String(4))
    price = Column(Float)
    qty = Column(Float)
    usd = Column(Float)
    fee = Column(Float)                      # fee + slippage
    reason = Column(String(120))


class TrendEquity(Base):
    """One row per account and UTC day, updated through the day."""
    __tablename__ = "trend_equity"
    id = Column(Integer, primary_key=True)
    account_id = Column(Integer, ForeignKey("trend_accounts.id"))
    day = Column(Integer)
    equity = Column(Float)
    __table_args__ = (UniqueConstraint("account_id", "day", name="uq_trend_equity_day"),)
