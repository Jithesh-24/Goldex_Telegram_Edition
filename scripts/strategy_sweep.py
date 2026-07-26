"""
Honest robustness sweep over EVERY registered strategy (incl. all the
"institutional" concepts: FVG, order blocks, liquidity sweeps, BOS/CHoCH, MSS).

For each strategy it runs the event-driven backtest with realistic costs, then
splits the trades into the FIRST half and SECOND half of history. A strategy
only earns "ROBUST" if it is positive-expectancy in BOTH halves with enough
trades — that is the test that kills curve-fit, in-sample-only flukes.

It ranks by expectancy (R per trade), NOT win rate, because that is what makes
money. Use it to answer "are our strategies weak / is there a better edge?".

Run from Goldex_Telegram_Edition/ :  python -m bot.strategy_sweep
"""
from __future__ import annotations
import os

import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import os, sys

ENGINE = os.path.normpath(os.path.join(os.path.dirname(__file__), "..", "engine"))
sys.path.insert(0, ENGINE)

import numpy as np                                   # noqa: E402
import pandas as pd                                  # noqa: E402
from framework import data, features, engine, metrics  # noqa: E402
import strategies  # noqa: F401  (registers all)     # noqa: E402
from framework.registry import get_registry          # noqa: E402

COSTS = dict(spread=0.30, slippage=0.02, max_hold_bars=96)
MIN_PER_HALF = 12   # need at least this many trades each half to trust the split


def _expr(m):
    v = m["expectancy_R"]
    return v if v == v else float("nan")   # NaN-safe


def main():
    print("Loading data + features (this builds regimes/sessions/VWAP/ATR) …")
    feat = features.build(data.load_m5())
    idx = feat.index
    mid = idx[len(idx) // 2]
    days_all = feat["date"].nunique()
    span = f"{idx.min()} -> {idx.max()}"
    print(f"  {len(feat):,} M5 bars | {days_all} trading days | {span}")
    print(f"  out-of-sample split at {mid}  (H1 = before, H2 = after)\n")

    reg = get_registry()
    rows = []
    for name in sorted(reg):
        sigs = list(reg[name]().generate(feat))
        for sg in sigs:
            sg._strategy = name
        tr = engine.run_backtest(feat, sigs, allow_overlap=False, **COSTS)
        if tr.empty:
            rows.append({"name": name, "n": 0, "robust": False, "expR": float("nan")})
            continue
        full = metrics.compute(tr)
        h1 = metrics.compute(tr[tr["entry_time"] < mid])
        h2 = metrics.compute(tr[tr["entry_time"] >= mid])
        robust = (h1["trade_count"] >= MIN_PER_HALF and h2["trade_count"] >= MIN_PER_HALF
                  and _expr(h1) > 0 and _expr(h2) > 0)
        rows.append({
            "name": name, "n": full["trade_count"], "per_day": full["trade_count"] / days_all,
            "win": full["win_rate"], "expR": _expr(full), "pf": full["profit_factor"],
            "stab": full["stability"], "long": full["long_share"],
            "h1": _expr(h1), "h2": _expr(h2), "robust": robust,
        })

    rows.sort(key=lambda r: (r["robust"], r["expR"] if r["expR"] == r["expR"] else -9),
              reverse=True)

    hdr = (f"{'STRATEGY':28} {'n':>5} {'/day':>5} {'win%':>5} "
           f"{'expR':>7} {'H1':>7} {'H2':>7} {'PF':>5} {'t':>5} {'long%':>6}  EDGE")
    print(hdr); print("-" * len(hdr))
    for r in rows:
        if r["n"] == 0:
            print(f"{r['name']:28} {'0':>5}   (no signals on this data)"); continue
        flag = "ROBUST" if r["robust"] else ("pos" if r["expR"] > 0 else "LOSER")
        print(f"{r['name']:28} {r['n']:>5} {r['per_day']:>5.2f} {r['win']*100:>5.0f} "
              f"{r['expR']:>+7.3f} {r['h1']:>+7.3f} {r['h2']:>+7.3f} {r['pf']:>5.2f} "
              f"{r['stab']:>5.1f} {r['long']*100:>6.0f}  {flag}")

    robust = [r for r in rows if r["robust"]]
    print(f"\nROBUST (positive in BOTH halves, >={MIN_PER_HALF} trades/half): "
          f"{len(robust)} of {len([r for r in rows if r['n']>0])} that produced trades")
    print("  " + (", ".join(r["name"] for r in robust) or "(none)"))
    inuse = {"asian_range_breakout", "orb_london", "vwap_volume_continuation",
             "tick_volume_expansion", "tick_volume_confirmation"}
    new = [r["name"] for r in robust if r["name"] not in inuse]
    print(f"  Robust AND not already in the live bot: {new or '(none - we already use the survivors)'}")


if __name__ == "__main__":
    main()
