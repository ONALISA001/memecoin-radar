"""Run the pre-listing strategy backtest and print a comparison of its variants.

    python scripts/prelisting_backtest.py --days 21
    python scripts/prelisting_backtest.py --days 21 --json out.json   # also save full results
    python scripts/prelisting_backtest.py --source gecko --days 90    # 90 days of GeckoTerminal candles

--source app (default) uses the app's own snapshots, which only go back 72 hours.
--source gecko downloads hourly candles for the coins that are big enough to screen today
(cached in data/prelisting/ for 12 hours). It is longer but biased towards coins that survived.

Uses DATABASE_URL like the app. It only reads; nothing is written to the database.
Paper research only: no orders are placed.
"""
import argparse
import json
import os
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from app.database import SessionLocal  # noqa: E402
from app.paper import prelisting_backtest as PB  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--days", type=float, default=21.0, help="how many days back to test")
    ap.add_argument("--capital", type=float, default=10_000.0)
    ap.add_argument("--json", help="write the full results (trades, equity) to this file")
    ap.add_argument("--source", choices=("app", "gecko"), default="app",
                    help="app = the app's own 72h of snapshots; gecko = GeckoTerminal hourly candles")
    ap.add_argument("--set", choices=("base", "pullback", "trend"), default="base",
                    help="base = score and hold variants; pullback = pullback entries with wider stops; "
                         "trend = only buy above the 14/30-day average")
    a = ap.parse_args()
    end = int(time.time())
    start = end - int(a.days * 86400)
    variants = {"pullback": PB.PULLBACK_VARIANTS, "trend": PB.TREND_VARIANTS}.get(a.set, PB.VARIANTS)
    with SessionLocal() as db:
        if a.source == "gecko":
            cache = os.path.join(os.path.dirname(__file__), "..", "data", "prelisting")
            out = PB.run_gecko(db, a.days, a.capital, variants=variants, cache_dir=cache, now=end)
        else:
            out = PB.run(db, start, end, a.capital, variants=variants)
    src = "GeckoTerminal hourly candles" if a.source == "gecko" else "the app's own snapshots"
    print(f"\nPre-listing backtest, last {a.days:g} days of {src} · ${a.capital:,.0f} start · "
          f"{out['coins_screened']} coins, {out['coins_with_contract_checks']} with contract checks")
    if out.get("hold_all_pct") is not None:
        print(f"Yardstick: buying every one of these coins at the start and holding = "
              f"{out['hold_all_pct']:+.1f}% on average (survivors only: they are all still big today)")
    print()
    print(f"{'Strategy':38} {'Return':>8} {'MaxDD':>7} {'Trades':>7} {'Win%':>6} {'Avg/trade':>10}  Exits")
    for r in out["results"]:
        wr = "—" if r["win_rate"] is None else f"{r['win_rate']:.0f}%"
        avg = "—" if r["avg_trade_pct"] is None else f"{r['avg_trade_pct']:+.1f}%"
        exits = ", ".join(f"{k.lower().replace('_', ' ')} {v}" for k, v in sorted(r["exits"].items()))
        print(f"{r['strategy'][:38]:38} {r['return_pct']:+7.1f}% {r['max_drawdown_pct']:6.1f}% "
              f"{r['trades']:7d} {wr:>6} {avg:>10}  {exits}")
    main_r = out["results"][0]
    if main_r["trade_list"]:
        print(f"\nTrades for {main_r['strategy']}:")
        for t in main_r["trade_list"]:
            print(f"  ${t['symbol']:<10} score {t['score']:5.1f}  {t['pnl_pct']:+7.1f}%  "
                  f"held {t['held_days']:5.1f}d  {t['reason'].lower().replace('_', ' ')}")
    if a.json:
        with open(a.json, "w", encoding="utf-8") as f:
            json.dump(out, f, indent=1, default=str)
        print(f"\nFull results written to {a.json}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
