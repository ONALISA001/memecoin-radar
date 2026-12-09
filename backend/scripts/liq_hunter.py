"""Liquidation Hunter paper test (research only; never places orders).

    python scripts/liq_hunter.py run --minutes 240          # live paper test
    python scripts/liq_hunter.py report data/liqhunter/<file>.jsonl

Logs go to backend/data/liqhunter/ (git-ignored).
"""
from __future__ import annotations

import argparse
import json
import logging
import sys
import time
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))

from app.research.liqhunter import report, runner  # noqa: E402
from app.research.liqhunter.hawkes import HawkesParams  # noqa: E402


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("--minutes", type=float, default=240)
    r.add_argument("--assets", default="btc,eth,sol,xrp,doge")
    r.add_argument("--budget", type=float, default=100.0)
    r.add_argument("--min-edge", type=float, default=0.03)
    r.add_argument("--trigger-mult", type=float, default=8.0)
    r.add_argument("--k", type=float, default=0.5)
    r.add_argument("--warmup-min", type=float, default=10.0)
    r.add_argument("--settle-wait-min", type=float, default=10.0)
    r.add_argument("--out", type=Path, default=None)
    p = sub.add_parser("report")
    p.add_argument("log", type=Path)
    p.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    if a.cmd == "run":
        cfg = runner.Config(assets=tuple(x.strip() for x in a.assets.split(",") if x.strip()),
                            budget=a.budget, min_edge=a.min_edge, trigger_mult=a.trigger_mult,
                            k=a.k, warmup_s=a.warmup_min * 60, hawkes=HawkesParams())
        out = a.out or BACKEND / "data" / "liqhunter" / f"run-{time.strftime('%Y%m%d-%H%M%S')}.jsonl"
        print(f"Paper test for {a.minutes} min -> {out}", flush=True)
        runner.run(cfg, out, a.minutes, a.settle_wait_min)
        print(report.render(report.summarize(report.load(out))))
        return 0
    s = report.summarize(report.load(a.log))
    print(json.dumps(s, indent=2, default=str) if a.json else report.render(s))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
