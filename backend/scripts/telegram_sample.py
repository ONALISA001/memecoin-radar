"""Send one sample paper-trade message to the configured Telegram chat.

Checks the bot reaches the chat and shows the message layout. The coin and figures are
made up, and the message starts with a "SAMPLE MESSAGE: not a real trade" line.

    python scripts/telegram_sample.py              # sample buy
    python scripts/telegram_sample.py --sell       # sample sell
    python scripts/telegram_sample.py --winners    # as the Learn From Winners strategy

Against production, with Railway's settings (the bot token is never printed):

    railway run --service memecoin-radar python scripts/telegram_sample.py
"""
import argparse
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from app.engine import telegram  # noqa: E402
from app.models import DemoAccount, PaperPosition, PaperSignal, Token  # noqa: E402
from app.services.paper_telegram import format_buy, format_sell  # noqa: E402

HEADER = "🧪 <b>SAMPLE MESSAGE: not a real trade</b>\nThis is what each paper {kind} will look like.\n\n"


def build(sell: bool, winners: bool) -> str:
    tok = Token(symbol="SAMPLE", address="So11111111111111111111111111111111111111112")
    acct = DemoAccount(strategy_key="winners", label="Lab · W") if winners else None
    sig = PaperSignal(kind="momentum_acceleration", importance="HIGH", concern="example concern: thin liquidity",
                      why_json=["✓ Momentum rising (72)", "✓ Buyers 61% of volume (61)", "✓ Liquidity $48k (48000)"],
                      risk_decision_json={"checks": [{"passed": True}] * 9})
    metrics = {"verdict": {"rating": "STRONG_WATCH", "confidence": "high"}}
    if winners:
        metrics["winners"] = {"similar": 12, "wins": 9, "win_rate": 75.0, "avg_pct": 8.1}
    pos = PaperPosition(size_usd=100, entry_price=0.002, ai_confidence=64, stop_price=0.0017, target_price=None,
                        why_json=sig.why_json, metrics_json=metrics)
    if not sell:
        return HEADER.format(kind="buy") + format_buy(pos, sig, tok, acct)
    pos.exit_price, pos.exit_reason, pos.hold_secs = 0.0026, "TRAILING_STOP", 7500
    pos.realized_pnl, pos.pnl_pct, pos.entry_fee, pos.exit_fee = 29.4, 29.4, 0.3, 0.3
    return HEADER.format(kind="sell") + format_sell(pos, tok, acct)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--sell", action="store_true", help="send a sample sell instead of a buy")
    ap.add_argument("--winners", action="store_true", help="label it as the Learn From Winners strategy")
    ap.add_argument("--print", action="store_true", help="print the message instead of sending it")
    a = ap.parse_args()
    text = build(a.sell, a.winners)
    if a.print:
        print(text)
        return 0
    if not telegram.is_configured():
        print("Telegram is not configured (TELEGRAM_BOT_TOKEN / TELEGRAM_CHAT_ID).")
        return 1
    res = telegram.send_text(text)
    print("sent" if res.get("ok") else f"not sent: {res.get('error')}")
    return 0 if res.get("ok") else 1


if __name__ == "__main__":
    sys.exit(main())
