"""Paper-trading configuration (v4 §3). Every knob lives here and is
user-editable via the settings API — no code changes required."""

STRATEGY_NAME = "MemeAI Momentum"
STRATEGY_BASE_VERSION = "4.0"

DEFAULT_SETTINGS: dict = {
    # capital (§2/§3)
    "starting_capital": 10000.0,
    # position management
    "max_position_usd": 500.0,
    "max_position_pct": 5.0,          # % of equity per trade
    "max_open_positions": 8,
    "max_exposure_pct": 40.0,         # % of equity invested max
    "min_cash_reserve_pct": 20.0,     # keep this % of equity in cash
    # strategy filters
    "min_confidence": 60.0,
    "min_liquidity_usd": 15000.0,
    "min_volume_24h_usd": 25000.0,
    "min_mcap_usd": 30000.0,
    "max_risk_score": 70.0,
    "min_bullish_signals": 2,         # supporting checklist checks that passed
    # risk management
    "stop_loss_pct": 12.0,
    "take_profit_pct": 35.0,
    "trailing_stop_pct": 0.0,         # 0 = disabled; e.g. 10 = trail from peak
    "max_daily_loss_pct": 8.0,
    "max_drawdown_pct": 25.0,
    "max_loss_per_trade_pct": 1.5,    # of equity
    "max_consecutive_losses": 5,
    "loss_streak_cooldown_hours": 3.0,  # pause after the streak, then auto-resume (streak reset)
    # max_drawdown_pct pause lasts until the next UTC day, then drawdown is re-measured
    # from current equity (otherwise an idle account could never trade again)
    "max_hold_hours": 24.0,
    "confidence_collapse_pts": 25.0,  # exit if momentum falls this far vs entry
    "sell_pressure_exit": 60.0,       # exit if sell pressure crosses this
    "liquidity_exit_pct": -20.0,      # exit if pool 3h change worse than this
    "no_price_exit_h": 6.0,           # coin has no pool left and no price for this long: book it as a
                                      # loss (an emptied pool is booked within minutes); 0 = never
    # ---- strategy-lab rules (all OFF by default: 0 / False / empty = not applied) ----
    "allowed_kinds": [],              # buy-event kinds to act on; [] = all BUY_KINDS
    "min_token_age_h": 0.0,           # skip coins younger than this (most launches die day 1)
    "max_token_age_h": 0.0,
    "fresh_pool_only": False,         # only coins found as fresh pools that PASSED launch checks
    "require_verified_contract": False,   # Helius: mint + freeze authority off, standard SPL
    "max_top10_wallet_pct": 0.0,      # real-wallet concentration cap (needs Helius data)
    "max_vol_liq_ratio": 0.0,         # wash-trading guard: 24h volume / liquidity
    "max_chase_pct_1h": 0.0,          # don't buy after a 1h pump bigger than this
    "min_buy_share_pct": 0.0,         # buys as % of 1h trades
    "breakeven_at_pct": 0.0,          # once up this much, stop moves to break-even (+fees)
    "trail_activate_pct": 0.0,        # trailing stop only arms after this gain (0 = +2%)
    # AI verdict rules (bull / bear / judge verdicts). All OFF by default.
    "verdict_filter": 0,              # 0 off · 1 = only Watch or Strong watch · 2 = Strong watch only
    "verdict_max_age_h": 6.0,         # a verdict older than this doesn't count
    "block_bad_verdicts": 0,          # 1 = never buy a coin rated Avoid / Rug risk (even with filter off)
    "verdict_sizing": 0,              # 1 = size by conviction (Strong watch/high = full size ... low = 40%)
    "verdict_exit": 0,                # 1 = close if the coin is re-judged Avoid / Rug risk after entry
    "verdict_ai_only": 0,             # 1 = only AI-debate verdicts count (rules verdicts ignored;
                                      #     block / exit also honour the hard-fail safety gate)
    "verdict_grok_only": 0,           # 1 = only Grok's independent verdicts count (second AI;
                                      #     block / exit also honour the hard-fail safety gate)
    # momentum-confluence rules (paper/confluence.py). All OFF by default.
    "min_momentum": 0.0,              # buy only if momentum ≥ this (e.g. 65)
    "momentum_confirm_readings": 0,   # …for this many consecutive 5-min readings (anti-chase)
    "momentum_rising": False,         # latest momentum reading above the previous one
    "min_volume_accel_pct": 0.0,      # 1h volume growth ≥ this % (e.g. 40)
    "require_bullish_regime": False,  # coin-level regime must be BULLISH
    "block_distribution_regime": False,  # never buy in a DISTRIBUTION regime
    "max_entry_sell_pressure": 0.0,   # sell pressure must be below this (e.g. 40)
    "min_market_breadth_pct": 0.0,    # % of tracked coins up over 24h (market-wide filter)
    "confluence_sizing": False,       # size by factors met: 4 → full, 3 → 60%, fewer → skip
    "confluence_min_factors": 3,
    "confluence_size_3": 0.6,
    "momentum_exit_below": 0.0,       # close when momentum falls below this (e.g. 50)
    "regime_exit": False,             # close when the coin's regime turns DISTRIBUTION
    "time_stop_hours": 0.0,           # close a trade that hasn't worked after N hours…
    "time_stop_min_gain_pct": 2.0,    # …i.e. isn't up at least this much
    "reentry_cooldown_h": 0.0,        # at most one entry per coin per N hours
    # priority-coin entries: buy coins on the Priority list (every gate passed) when the
    # account's own entry rules also pass. OFF by default.
    "priority_entries": False,
    "priority_window_h": 4,            # look-back for the list's event flow: 1, 2, 4, 6, 12, 24
    "priority_min_score": 55.0,        # priority score needed (0–100)
    "priority_signal_cooldown_h": 2.0,  # at most one priority signal per coin per N hours
    # learn-from-winners gate (paper/winners.py): buy only setups whose most similar past
    # trades — from every paper account — mostly won. OFF by default.
    "learn_from_winners": False,
    "winners_lookback_days": 14.0,     # history window
    "winners_min_history": 30,         # closed trades needed before the gate can approve anything
    "winners_neighbors": 20,           # compare with at most this many most-similar trades
    "winners_min_similar": 8,          # …and need at least this many
    "winners_min_match": 0.6,          # share of known entry facts that must match to count as similar
    "winners_min_win_rate": 55.0,      # % of similar trades that won
    "winners_min_avg_pct": 2.0,        # their average net return (after the ~3.6% round-trip costs)
    "winners_sizing": False,           # size by evidence: ≥70% winners full, ≥60% 75%, else 50%
    # SOL market regime (providers/sol_market.py, Hyperliquid): memecoins fall with SOL. OFF by default.
    "sol_regime_filter": 0,            # 0 off · 1 = no buys while SOL is in a downtrend · 2 = buy only in an uptrend
    "sol_flat_size_mult": 1.0,         # size multiplier while SOL is flat (with the filter on)
    # cost-aware sizing: estimated round trip (fees + both-side slippage for this size and pool).
    # Shrinks the order until the estimate is under the cap; skips the trade if even the minimum
    # order is too expensive. 0 = off. The fixed part alone is ~3.6%, so useful caps start near 4.5.
    "max_round_trip_cost_pct": 0.0,
    # creator track record (services/creator_profiles.py). OFF by default.
    "creator_filter": 0,               # 1 = never buy coins whose creator is rated Avoid / Stay away
                                       # 2 = only coins whose creator has a Clean record
    "creator_min_launches": 2,         # with 2: earlier launches the record must be built on
    # clean launch (launch forensics: bundles, snipers, dev holdings, linked wallets). OFF by default.
    # With it on, a coin needs a finished forensics analysis that stays under every cap. Defaults sit
    # below the levels the radar already flags (bundles ≥5% mild / ≥15% severe, snipers ≥10% / ≥25%).
    "clean_launch": False,
    "launch_max_bundle_pct": 5.0,       # supply bought in the launch-block bundle
    "launch_max_sniper_pct": 10.0,      # supply bought by snipers in the first slots
    "launch_max_dev_holds_pct": 5.0,    # creator's holding when analysed
    "launch_max_linked_wallets": 2,     # early wallets sharing a funder or funded by the creator
    # ensemble entries: buy a coin once several OTHER paper accounts bought it recently. OFF by default.
    "ensemble_entries": False,
    "ensemble_min_votes": 2,            # distinct other accounts that opened it…
    "ensemble_window_min": 30,          # …within this many minutes
    "ensemble_sizing": True,            # 2 votes → 60% size, 3 → 80%, 4+ → full
    # narrative rotation (paper/themes.py): only coins in a narrative money is rotating into, ranked
    # from real market data (median 1h volume growth, rising median price). OFF by default.
    "narrative_rotation": False,
    "narrative_top_k": 2,               # how many of the hottest narratives count
    "narrative_min_members": 3,         # tracked coins a narrative needs to be ranked
    # Telegram calls (public call channels). OFF by default.
    "tg_call_filter": 0,                # 1 = skip coins called in the window (fade the call)
                                        # 2 = only coins called by ≥ tg_min_channels in the window
    "tg_call_window_min": 30,
    "tg_min_channels": 2,
    "telegram_entries": False,          # create buy signals from fresh multi-channel calls
    # graduation entries: pump.fun coins that just left the bonding curve for a DEX. OFF by default.
    "graduation_entries": False,
    "graduation_window_min": 30,        # minutes since graduation
    # pullback entries: generated from market data, not from intel events
    "pullback_entries": False,
    "pullback_min_chg_24h": 40.0,     # established uptrend
    "pullback_dip_1h": [-20.0, -6.0], # 1h dip range (%)
    "pullback_min_chg_15m": 0.0,      # bounce has started (15m change ≥ this)
    "pullback_cooldown_h": 6.0,       # max one pullback entry per coin per N hours
    # execution simulation (§7/§8)
    "execution": {
        "fee_pct": 0.3,               # per side
        # Realistic memecoin costs (per side): fee 0.3% + slippage 1.0% + half-spread 0.5%
        # = 1.8%, ~3.6% round trip — the cost model measured on Solana memecoins in the
        # solana-social-engine research. The old 0.35% baseline made paper results rosy.
        "base_slippage_pct": 1.0,
        "half_spread_pct": 0.5,
        "impact_weight": 0.6,         # × (size / pool liquidity) price impact
        "impact_cap_pct": 6.0,
        "vol_weight": 0.02,           # × |1h price change| extra slip
        "vol_cap_pct": 2.0,
        "min_order_usd": 25.0,
    },
}

# buy-side event kinds the strategy converts into BUY signals (v3 categories).
# Important/danger events re-open nothing; sell-side kinds drive risk exits.
BUY_KINDS = (
    "momentum_acceleration", "unusual_volume", "buy_pressure_increasing",
    "holder_growth", "liquidity_increase", "new_high", "whale_accumulation",
    "pattern_emerging",
)
SELL_KINDS = (
    "sell_pressure_increasing", "distribution_warning", "liquidity_drop",
    "pattern_distribution", "momentum_reversal", "elevated_risk",
)


# ---------------------------------------------------------------- strategy lab
# Each preset runs in its own $10k virtual account next to the main one, on the
# same live market, so strategies are compared under identical conditions.
# Grounding (see PR): most launches die within a day; most >100% runners show
# artificial volume; short-horizon prices tend to revert after aggressive buying;
# memecoin returns are fat-tailed (fixed small take-profits cut the winners).
_EXITS_LET_RUN = {"take_profit_pct": 0.0, "breakeven_at_pct": 20.0,
                  "trailing_stop_pct": 20.0, "trail_activate_pct": 30.0}
_SAFETY = {"require_verified_contract": True, "max_top10_wallet_pct": 35.0, "max_vol_liq_ratio": 15.0}

# Momentum-confluence family (A–F): built on what the paper analytics showed working —
# strong momentum (≥65), momentum + accelerating volume, bullish regime. Shared:
# let winners run (break-even at +15%, then a 20% trail), exit when momentum fades
# below 50 or the regime turns to distribution, a 3h time stop for trades that never
# worked, no chasing 1h pumps over 60%, one entry per coin per 4h.
_MOMENTUM_EXITS = {"take_profit_pct": 0.0, "breakeven_at_pct": 15.0, "trailing_stop_pct": 20.0,
                   "trail_activate_pct": 25.0, "momentum_exit_below": 50.0, "regime_exit": True,
                   "time_stop_hours": 3.0, "time_stop_min_gain_pct": 2.0, "max_hold_hours": 8.0,
                   "stop_loss_pct": 12.0, "max_loss_per_trade_pct": 1.0}
_NO_CHASE = {"max_chase_pct_1h": 60.0, "reentry_cooldown_h": 4.0, "max_vol_liq_ratio": 15.0,
             "block_distribution_regime": True}
_MOM65 = {"min_momentum": 65.0, "momentum_rising": True, "momentum_confirm_readings": 2}

PRESETS: dict[str, dict] = {
    "baseline": {
        "name": "Baseline (current rules)",
        "summary": "The current MemeAI Momentum rules, unchanged — the yardstick.",
        "settings": {},
    },
    "verified_momentum": {
        "name": "Verified Momentum",
        "summary": "Momentum signals only on coins ≥1h old with clean contracts and spread wallets; "
                   "skips wash-traded volume and 1h pumps >60%; no fixed take-profit — break-even "
                   "at +20%, then a 20% trailing stop lets winners run.",
        "settings": {**_SAFETY, **_EXITS_LET_RUN, "min_token_age_h": 1.0, "max_chase_pct_1h": 60.0,
                     "min_buy_share_pct": 52.0, "stop_loss_pct": 15.0, "max_hold_hours": 12.0,
                     "max_loss_per_trade_pct": 1.0, "min_confidence": 65.0},
    },
    "launch_survivor": {
        "name": "Launch Survivor",
        "summary": "Only fresh launches that passed the launch safety checks AND survived their first "
                   "hour (1–6h old) with real buying; small size, wide stop, trailing exit.",
        "settings": {**_SAFETY, "fresh_pool_only": True, "min_token_age_h": 1.0, "max_token_age_h": 6.0,
                     "min_liquidity_usd": 20000.0, "min_buy_share_pct": 55.0, "max_chase_pct_1h": 80.0,
                     "stop_loss_pct": 20.0, "take_profit_pct": 0.0, "breakeven_at_pct": 25.0,
                     "trailing_stop_pct": 25.0, "trail_activate_pct": 40.0, "max_hold_hours": 6.0,
                     "max_position_usd": 250.0, "max_loss_per_trade_pct": 0.75, "min_confidence": 55.0},
    },
    "pullback": {
        "name": "Trend Pullback",
        "summary": "Doesn't chase: buys coins in a 24h uptrend (+40%) after a 6–20% 1h dip once the "
                   "15m bounce starts, with clean contracts; quick exits (+25% target, 12% stop, 8h max).",
        "settings": {**_SAFETY, "allowed_kinds": ["__none__"], "pullback_entries": True,
                     "min_token_age_h": 6.0, "stop_loss_pct": 12.0, "take_profit_pct": 25.0,
                     "breakeven_at_pct": 12.0, "max_hold_hours": 8.0, "min_confidence": 60.0,
                     "max_loss_per_trade_pct": 1.0},
    },
    "ai_verdict": {
        "name": "AI Verdict Follower",
        "summary": "Trades only coins the FOMO verdict rates Watch or Strong watch (verdict under 6h old), "
                   "sizes by the verdict's conviction and sells if the coin is re-judged Avoid / Rug risk; "
                   "clean contracts, let-winners-run exits. Tests whether the verdict adds an edge.",
        "settings": {**_SAFETY, **_EXITS_LET_RUN, "verdict_filter": 1, "block_bad_verdicts": 1,
                     "verdict_sizing": 1, "verdict_exit": 1, "verdict_max_age_h": 6.0,
                     "min_confidence": 55.0, "stop_loss_pct": 15.0, "max_hold_hours": 12.0,
                     "max_loss_per_trade_pct": 1.0},
    },
    "liquid_scalper": {
        "name": "Liquid Scalper",
        "summary": "A different market: only established coins (≥24h old, liquidity ≥$150K, mcap ≥$1M) "
                   "with real buying; quick in and out — +10% target, 6% stop, 3h max hold, no chasing "
                   "1h pumps over 25%. Lower costs per trade, smaller swings.",
        "settings": {"require_verified_contract": True, "max_vol_liq_ratio": 15.0,
                     "min_token_age_h": 24.0, "min_liquidity_usd": 150000.0, "min_mcap_usd": 1_000_000.0,
                     "min_volume_24h_usd": 100000.0, "min_buy_share_pct": 55.0, "max_chase_pct_1h": 25.0,
                     "take_profit_pct": 10.0, "stop_loss_pct": 6.0, "breakeven_at_pct": 5.0,
                     "max_hold_hours": 3.0, "max_risk_score": 50.0, "min_confidence": 60.0,
                     "max_position_usd": 800.0, "max_position_pct": 8.0, "max_open_positions": 6,
                     "max_loss_per_trade_pct": 1.0},
    },
    "mom_a": {
        "name": "A · Momentum 65",
        "summary": "Buys only when momentum is ≥65 for two readings in a row and still rising. "
                   "Momentum exits, no chasing, one entry per coin per 4h.",
        "settings": {**_MOM65, **_MOMENTUM_EXITS, **_NO_CHASE},
    },
    "mom_b": {
        "name": "B · Momentum + Volume",
        "summary": "A, plus 1h volume must be up at least 40% — momentum confirmed by money flowing in.",
        "settings": {**_MOM65, **_MOMENTUM_EXITS, **_NO_CHASE, "min_volume_accel_pct": 40.0},
    },
    "mom_c": {
        "name": "C · Bullish Regime",
        "summary": "Your current rules, but only when the coin's regime is bullish (emerging momentum); "
                   "closes if the regime turns to distribution. Isolates the regime effect.",
        "settings": {"require_bullish_regime": True, "regime_exit": True},
    },
    "mom_d": {
        "name": "D · Full Confluence",
        "summary": "All of A + B + C, sell pressure under 40, and at least half the market up over 24h. "
                   "Fewest trades, highest bar.",
        "settings": {**_MOM65, **_MOMENTUM_EXITS, **_NO_CHASE, "min_volume_accel_pct": 40.0,
                     "require_bullish_regime": True, "max_entry_sell_pressure": 40.0,
                     "min_market_breadth_pct": 50.0},
    },
    "mom_e": {
        "name": "E · Confluence + AI Verdict",
        "summary": "D, plus the FOMO verdict must be Watch or Strong watch; sells if re-judged Avoid / Rug risk.",
        "settings": {**_MOM65, **_MOMENTUM_EXITS, **_NO_CHASE, "min_volume_accel_pct": 40.0,
                     "require_bullish_regime": True, "max_entry_sell_pressure": 40.0,
                     "min_market_breadth_pct": 50.0, "verdict_filter": 1, "block_bad_verdicts": 1,
                     "verdict_exit": 1, "verdict_max_age_h": 6.0},
    },
    "mom_f": {
        "name": "F · Confluence Sizing",
        "summary": "No hard momentum filter: counts the 4 factors (momentum ≥65, volume +40%, bullish regime, "
                   "sell pressure <40) — full size with 4, 60% with 3, skips 2 or fewer. More trades, "
                   "money weighted to the best setups.",
        "settings": {**_MOMENTUM_EXITS, **_NO_CHASE, "confluence_sizing": True, "confluence_min_factors": 3},
    },
}

PRESETS["priority"] = {
    "name": "G · Priority Coins",
    "summary": "Trades only coins on the Priority list (risk <50, liquidity ≥$15K, no distribution, no "
               "Avoid/Rug verdict, momentum or constructive events) with a priority score ≥55, when momentum "
               "is ≥60 and rising. Momentum exits, no chasing, one entry per coin per 4h.",
    "settings": {**_MOMENTUM_EXITS, **_NO_CHASE, "allowed_kinds": ["__none__"], "priority_entries": True,
                 "min_momentum": 60.0, "momentum_rising": True, "min_confidence": 55.0},
}

# Built from the radar's own measured signal outcomes (signal_event_outcomes, Nov 21-23 2026,
# ~1,900 labelled buy-side events). Per event kind, the 4h median return and the share that beat a
# 3.6% round trip: buy_pressure_increasing +10.4% / 57%, new_high +6.1% / 53%,
# momentum_acceleration +2.6% / 49% (break-even after costs), unusual_volume -1.1% / 43% (loses),
# liquidity_increase -13.8% / 25% (loses). Average 4h drawdown was 12-19%, so a 12% stop was
# hit 31-48% of the time: wider stop, smaller size. Average return was far above the median
# (fat right tail), so no fixed take-profit: lock in at +15% and trail. Gains were mostly made
# within 4h (4h and 24h medians are similar), so trades that haven't worked after 2h are cut.
# CAVEATS: under 3 days of data from one market; outcomes of coins that stopped being tracked
# (often rugs) are missing, so these numbers are optimistic. new_token is left out for that
# reason: only 162 of 778 launches have an outcome. Re-check once weeks of history exist.
PRESETS["evidence"] = {
    "name": "H · Measured Signals",
    "summary": "Trades only the signal kinds that beat costs in the radar's own outcome history "
               "(buy pressure rising, new highs, momentum acceleration); skips unusual-volume and "
               "liquidity-increase signals, which lost money. 18% stop with smaller size (avg 4h "
               "drawdown was 12-19%), no fixed target: break-even at +15%, 20% trail from +25%, "
               "2h time stop, 6h max hold. Clean contracts, no chasing.",
    "settings": {**_SAFETY, **_NO_CHASE,
                 "allowed_kinds": ["buy_pressure_increasing", "new_high", "momentum_acceleration"],
                 "min_token_age_h": 0.5, "min_confidence": 60.0,
                 "stop_loss_pct": 18.0, "max_loss_per_trade_pct": 0.75, "max_position_usd": 300.0,
                 "take_profit_pct": 0.0, "breakeven_at_pct": 15.0,
                 "trailing_stop_pct": 20.0, "trail_activate_pct": 25.0,
                 "time_stop_hours": 2.0, "time_stop_min_gain_pct": 3.0, "max_hold_hours": 6.0,
                 "regime_exit": True},
}

# Learns from the whole lab: every candidate is compared with the closed trades of ALL paper
# accounts (main, every preset, challengers) and bought only when its most similar past
# setups mostly won and beat costs on average. Takes every signal source the other accounts
# use, so it sees the same opportunities; the history decides. Needs 30+ closed trades in the
# last 14 days before it can buy anything. Exits copy the let-winners-run family.
PRESETS["winners"] = {
    "name": "W · Learn From Winners",
    "summary": "Studies every closed trade across all accounts and only buys setups whose most similar "
               "past trades mostly won: at least 8 look-alikes (signal, verdict, regime, momentum, 1h move, "
               "liquidity, buy share, sell pressure, confidence), 55%+ of them winners, average +2% after "
               "costs. Sizes by the evidence; clean contracts, no Avoid/Rug coins, let-winners-run exits.",
    "settings": {**_SAFETY, **_EXITS_LET_RUN, "learn_from_winners": True, "winners_sizing": True,
                 "block_bad_verdicts": 1, "priority_entries": True, "pullback_entries": True,
                 "min_confidence": 50.0, "stop_loss_pct": 15.0, "max_hold_hours": 12.0,
                 "max_loss_per_trade_pct": 1.0},
}

# Controlled experiments: AI Verdict Follower with ONE rule added, so the gap between each and
# the plain AI Verdict Follower account is that rule's effect (same signals, same exits).
PRESETS["verdict_sol"] = {
    "name": "V1 · AI Verdict + SOL Regime",
    "summary": "AI Verdict Follower, but no buys while SOL is in a downtrend (below its 24h average and "
               "down 3%+ over 24h, from Hyperliquid) and 60% size while SOL is flat. Tests whether "
               "memecoin losses are mostly bad SOL days.",
    "settings": {**PRESETS["ai_verdict"]["settings"], "sol_regime_filter": 1, "sol_flat_size_mult": 0.6},
}
PRESETS["verdict_cost"] = {
    "name": "V2 · AI Verdict + Cost Cap",
    "summary": "AI Verdict Follower, but each order shrinks until its estimated round trip (fees + slippage "
               "for that pool and size) is under 5%, and trades that cost more even at the minimum order "
               "are skipped. Tests whether thin pools are eating the returns.",
    "settings": {**PRESETS["ai_verdict"]["settings"], "max_round_trip_cost_pct": 5.0},
}
# The AI Verdict Follower above takes any verdict, and almost all of them come from the rules.
# This is the same account with only the AI debate's (bull / bear / judge) calls counting, so
# the gap between the two is the AI's edge over the rules. Expect few trades: the AI judges a
# limited number of coins a day (VERDICT_DAILY_LLM_MAX).
PRESETS["verdict_ai_only"] = {
    "name": "V3 · AI Verdict (AI debate only)",
    "summary": "AI Verdict Follower, but only verdicts from the AI debate count: buys need an AI Watch or "
               "Strong watch under 6h old, sizes by the AI's conviction, sells if the AI (or the hard-fail "
               "safety gate) later rates the coin Avoid / Rug risk. Rules verdicts are ignored. Tests "
               "whether the AI beats the rules.",
    "settings": {**PRESETS["ai_verdict"]["settings"], "verdict_ai_only": 1},
}
# Grok (xAI) as a second AI: the same account as V3, trading on Grok's own debate instead of the
# main AI's. Both judge the same coins on the same evidence, so V3 vs V4 is a head-to-head of the
# two AIs. Needs GROK_API_KEY; without it this account never buys.
PRESETS["verdict_grok_only"] = {
    "name": "V4 · Grok Verdict (Grok only)",
    "summary": "V3 with Grok as the trader: buys need a Grok Watch or Strong watch under 6h old, sizes by "
               "Grok's conviction, sells if Grok (or the hard-fail safety gate) later rates the coin Avoid / "
               "Rug risk. The main AI's and the rules' verdicts are ignored. Compare with V3 to see which AI "
               "picks better.",
    "settings": {**PRESETS["ai_verdict"]["settings"], "verdict_grok_only": 1},
}
# Creator records come from launch forensics + Helius history scans (credit-guarded), so only a
# share of coins have one: expect few trades. A creator with 3+ earlier launches and a clean record
# (no habitual dumping at open, coins that lived) is the one signal here a rug-puller can't fake cheaply.
PRESETS["proven_creator"] = {
    "name": "P · Proven Creator",
    "summary": "Only coins whose creator has a Clean track record over 3+ earlier launches (didn't dump at "
               "open, coins survived), with clean contracts and no Avoid / Rug verdict; let-winners-run "
               "exits. Few trades — only scored creators qualify.",
    "settings": {**_SAFETY, **_EXITS_LET_RUN, "creator_filter": 2, "creator_min_launches": 3,
                 "block_bad_verdicts": 1, "min_confidence": 55.0, "stop_loss_pct": 15.0,
                 "max_hold_hours": 12.0, "max_loss_per_trade_pct": 1.0},
}

# Agreement between differently-built strategies is rarer than any one of them firing, and less
# likely to be noise. Buys only through ensemble signals (no intel events of its own).
PRESETS["ensemble"] = {
    "name": "E2 · Ensemble Vote",
    "summary": "Buys a coin only when at least 2 other paper accounts (main or lab) opened it in the last "
               "30 minutes; 60% size with 2 votes, 80% with 3, full with 4+. Clean contracts, no Avoid / "
               "Rug coins, let-winners-run exits. Tests whether strategies agreeing beats any one alone.",
    "settings": {**_SAFETY, **_EXITS_LET_RUN, "allowed_kinds": ["__none__"], "ensemble_entries": True,
                 "block_bad_verdicts": 1, "min_confidence": 50.0, "stop_loss_pct": 15.0,
                 "max_hold_hours": 12.0, "max_loss_per_trade_pct": 1.0},
}
# Launch Survivor checks the contract and waits an hour; this judges how fair the launch itself
# was (bundles, snipers, dev bag, linked wallets) and rides the first hours.
PRESETS["clean_launch"] = {
    "name": "L · Clean Launch",
    "summary": "Coins up to 6h old whose launch looked fair: under 5% bundled, under 10% sniped, dev holding "
               "under 5%, at most 2 linked early wallets, clean contract and real buying. Small size, 20% "
               "stop, let-winners-run exits, 6h max hold.",
    "settings": {**_SAFETY, "clean_launch": True, "max_token_age_h": 6.0, "min_buy_share_pct": 55.0,
                 "max_chase_pct_1h": 80.0, "block_bad_verdicts": 1, "stop_loss_pct": 20.0,
                 "take_profit_pct": 0.0, "breakeven_at_pct": 25.0, "trailing_stop_pct": 25.0,
                 "trail_activate_pct": 40.0, "max_hold_hours": 6.0, "max_position_usd": 250.0,
                 "max_loss_per_trade_pct": 0.75, "min_confidence": 55.0},
}
# The radar's outcome history shows short-horizon prices reverting after aggressive buying, and
# Trend Pullback (the mild dip-buyer) has lost least. This is the deep version: a coin that ran
# 100%+ in 24h, then gave back 25-50% in the last hour, with a 15m bounce and buyers back in control.
PRESETS["fade_pump"] = {
    "name": "F2 · Fade the Pump",
    "summary": "Doesn't chase pumps: waits for a coin up 100%+ over 24h to drop 25–50% in an hour, then buys "
               "only once the 15m bounce is under way (+2%) with buyers back in control. Clean contracts; "
               "quick exits (+30% target, 15% stop, 6h max), one entry per coin per 12h.",
    "settings": {**_SAFETY, "allowed_kinds": ["__none__"], "pullback_entries": True,
                 "pullback_min_chg_24h": 100.0, "pullback_dip_1h": [-50.0, -25.0],
                 "pullback_min_chg_15m": 2.0, "pullback_cooldown_h": 12.0, "min_buy_share_pct": 55.0,
                 "min_token_age_h": 3.0, "block_bad_verdicts": 1, "stop_loss_pct": 15.0,
                 "take_profit_pct": 30.0, "breakeven_at_pct": 15.0, "max_hold_hours": 6.0,
                 "max_loss_per_trade_pct": 0.75, "max_position_usd": 300.0, "min_confidence": 60.0},
}

# Money moves between themes; the 2nd and 3rd coins of a hot theme often run after the leader.
PRESETS["narrative"] = {
    "name": "N · Narrative Rotation",
    "summary": "Takes the usual buy signals, but only on coins in one of the 2 narratives money is "
               "rotating into right now (highest median 1h volume growth with rising prices, 3+ tracked "
               "coins; real market data only). Clean contracts, no chasing 1h pumps over 60%, "
               "let-winners-run exits with a 3h time stop.",
    "settings": {**_SAFETY, **_EXITS_LET_RUN, "narrative_rotation": True, "max_chase_pct_1h": 60.0,
                 "block_bad_verdicts": 1, "min_confidence": 55.0, "stop_loss_pct": 15.0,
                 "time_stop_hours": 3.0, "time_stop_min_gain_pct": 2.0, "max_hold_hours": 12.0,
                 "max_loss_per_trade_pct": 1.0},
}
# Graduation is a clean, measurable event: the coin survived the bonding curve and now has a real
# pool. Buy in the first 30 minutes only while buyers still lead and the pool is real.
PRESETS["graduation"] = {
    "name": "G2 · Graduation Play",
    "summary": "Buys pump.fun coins in their first 30 minutes after graduating to a DEX, only while "
               "buyers lead (55%+ of 1h trades), the pool holds $20K+ and the 1h move isn't already "
               "over 80%. No Avoid / Rug coins; small size, 20% stop, trailing exit, 6h max.",
    "settings": {"allowed_kinds": ["__none__"], "graduation_entries": True, "graduation_window_min": 30,
                 "min_buy_share_pct": 55.0, "min_liquidity_usd": 20000.0, "max_chase_pct_1h": 80.0,
                 "max_vol_liq_ratio": 15.0, "block_bad_verdicts": 1, "stop_loss_pct": 20.0,
                 "take_profit_pct": 0.0, "breakeven_at_pct": 20.0, "trailing_stop_pct": 25.0,
                 "trail_activate_pct": 35.0, "max_hold_hours": 6.0, "max_position_usd": 250.0,
                 "max_loss_per_trade_pct": 0.75, "min_confidence": 55.0},
}
# Do Telegram calls start moves or mark tops? This account follows fresh calls from 2+ channels
# (before the coin has run); every other account's trades are tagged with call facts, so Winning
# patterns shows whether called coins won or lost — the fade answer comes from that data.
PRESETS["telegram"] = {
    "name": "T · Telegram Call Follow",
    "summary": "Buys coins called by 2+ public Telegram call channels in the last 30 minutes, but only if "
               "the 1h move is under 40% (early, not the top) and buyers lead. Clean contracts, quick exits "
               "(+25% target, 12% stop, 3h max). Its results say whether following calls pays.",
    "settings": {**_SAFETY, "allowed_kinds": ["__none__"], "telegram_entries": True, "tg_call_filter": 2,
                 "tg_min_channels": 2, "tg_call_window_min": 30, "max_chase_pct_1h": 40.0,
                 "min_buy_share_pct": 52.0, "block_bad_verdicts": 1, "stop_loss_pct": 12.0,
                 "take_profit_pct": 25.0, "breakeven_at_pct": 12.0, "max_hold_hours": 3.0,
                 "max_loss_per_trade_pct": 0.75, "max_position_usd": 300.0, "min_confidence": 55.0},
}

# the Strategy Lab's momentum family, compared side by side in the backtester
MOMENTUM_FAMILY = ("baseline", "mom_a", "mom_b", "mom_c", "mom_d", "mom_e", "mom_f")


def merged_settings(overrides: dict | None) -> dict:
    """Deep-merge user overrides onto DEFAULT_SETTINGS."""
    import copy
    s = copy.deepcopy(DEFAULT_SETTINGS)
    def rec(dst, src):
        for k, v in (src or {}).items():
            if isinstance(v, dict) and isinstance(dst.get(k), dict):
                rec(dst[k], v)
            elif k in dst:
                dst[k] = v
    rec(s, overrides or {})
    return s
