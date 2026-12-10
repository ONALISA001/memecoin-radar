"""Liquidation Hunter: a paper test of the "Hawkes cascade + microprice" idea.

The claim under test (from a viral post): a power-law Hawkes process on forced
liquidations spots cascades early, the order-book microprice gives their
direction, and together they beat Polymarket's 5-minute crypto Up/Down markets
after fees.

This package never places orders. It records live data, decides what the
strategy *would* buy at the real ask (walking the real Polymarket book, with
the real taker fee), and settles each paper trade on the market's real
resolution. Every decision and every liquidation is logged to JSONL so the
parameters can be refit afterwards instead of tuned live.

Modules:
  hawkes   power-law Hawkes intensity, log-likelihood, grid fit, simulator
  model    microprice, TWAP-aware Up probability, fees, book walking, decision
  feeds    Binance + Bybit liquidation and top-of-book websockets
  polymarket  Gamma / CLOB lookups for the 5-minute markets
  runner   the live paper-test loop
  report   summary of a run (P&L, calibration vs the market, refit Hawkes)
"""
