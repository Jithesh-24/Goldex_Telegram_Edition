"""
Multi-timeframe robustness sweep for XAUUSD.

Resamples the M5 history into M15 / H1 / H4 and grades EVERY registered strategy
on each timeframe with a first/second-half out-of-sample split, at the user's
REAL broker cost (spread ~0.26). The hypothesis: higher timeframes have larger
ATR targets, so the fixed spread is a smaller fraction of reward -> edges that
the spread kills on M5 may survive on M15/H1/H4.

A strategy/timeframe combo is ROBUST only if it is positive-expectancy in BOTH
halves with enough trades. Only robust combos should ever go live.

Run from Goldex_Telegram_Edition/ :  python -m bot.multitf_sweep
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
import strategies  # noqa: F401                       # noqa: E402
from framework.registry import get_registry          # noqa: E402

# user's real cost (median captured spread 0.26) — honest basis for Monday
SPREAD, SLIP = 0.26, 0.02
MIN_PER_HALF = 10

# timeframe -> (resample rule, time-stop in bars ~ comparable wall-clock)
TFS = [
    ("M5",  None,     96),   # native
    ("M15", "15min",  64),
    ("H1",  "1h",     24),
    ("H4",  "4h",     12),
]


def _expr(m):
    v = m["expectancy_R"]
    return v if v == v else float("nan")


def sweep_tf(label, feat, hold):
    idx = feat.index
    mid = idx[len(idx) // 2]
    days = feat["date"].nunique()
    reg = get_registry()
    out = []
    for name in sorted(reg):
        sigs = list(reg[name]().generate(feat))
        for sg in sigs:
            sg._strategy = name
        tr = engine.run_backtest(feat, sigs, allow_overlap=False,
                                 spread=SPREAD, slippage=SLIP, max_hold_bars=hold)
        if tr.empty:
            continue
        full = metrics.compute(tr)
        h1 = metrics.compute(tr[tr["entry_time"] < mid])
        h2 = metrics.compute(tr[tr["entry_time"] >= mid])
        robust = (h1["trade_count"] >= MIN_PER_HALF and h2["trade_count"] >= MIN_PER_HALF
                  and _expr(h1) > 0 and _expr(h2) > 0)
        out.append({"tf": label, "name": name, "n": full["trade_count"],
                    "per_day": full["trade_count"] / days, "win": full["win_rate"],
                    "expR": _expr(full), "pf": full["profit_factor"],
                    "stab": full["stability"], "h1": _expr(h1), "h2": _expr(h2),
                    "robust": robust})
    return out


def main():
    print("Loading M5 base + resampling to M15/H1/H4 …")
    base = data.load_m5()
    all_rows = []
    for label, rule, hold in TFS:
        raw = base if rule is None else data.resample(base, rule)
        feat = features.build(raw)
        days = feat["date"].nunique()
        print(f"\n################  {label}  ({len(feat):,} bars, {days} days, "
              f"cost spread={SPREAD})  ################")
        rows = sweep_tf(label, feat, hold)
        rows.sort(key=lambda r: (r["robust"], r["expR"] if r["expR"] == r["expR"] else -9),
                  reverse=True)
        hdr = (f"{'STRATEGY':28} {'n':>5} {'/day':>5} {'win%':>5} "
               f"{'expR':>7} {'H1':>7} {'H2':>7} {'PF':>5} {'t':>5}  EDGE")
        print(hdr); print("-" * len(hdr))
        for r in rows[:12]:   # top 12 per TF is plenty to see the winners
            flag = "ROBUST" if r["robust"] else ("pos" if r["expR"] > 0 else "neg")
            print(f"{r['name']:28} {r['n']:>5} {r['per_day']:>5.2f} {r['win']*100:>5.0f} "
                  f"{r['expR']:>+7.3f} {r['h1']:>+7.3f} {r['h2']:>+7.3f} {r['pf']:>5.2f} "
                  f"{r['stab']:>5.1f}  {flag}")
        all_rows.extend(rows)

    print("\n" + "=" * 70)
    print("ROBUST combos (positive BOTH halves, at your real 0.26 spread):")
    rob = [r for r in all_rows if r["robust"]]
    rob.sort(key=lambda r: r["expR"], reverse=True)
    inuse = {"asian_range_breakout", "orb_london", "vwap_volume_continuation",
             "tick_volume_confirmation", "tick_volume_expansion"}
    for r in rob:
        mark = "(already live on M5)" if (r["tf"] == "M5" and r["name"] in inuse) else "<-- NEW"
        print(f"  {r['tf']:4} {r['name']:28} expR={r['expR']:+.3f} "
              f"{r['per_day']:.2f}/day win={r['win']*100:.0f}%  {mark}")
    if not rob:
        print("  (none)")


if __name__ == "__main__":
    main()
