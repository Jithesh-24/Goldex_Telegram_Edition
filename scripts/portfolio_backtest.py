"""
Portfolio backtest for the MULTI-SETUP (4-6/day) bot.

Combines ONLY the four setups that are net-positive after cost
(asian_range_breakout, orb_london, tick_volume_expansion,
tick_volume_confirmation) and simulates them under the LIVE governor rules:
  * one position at a time (engine allow_overlap=False),
  * max N signals per day,
  * (optional) a per-setup session/regime gate for the weak volume setups.

Reports the realistic combined frequency and BLENDED expectancy — the number
that actually matters for "give me 4-6/day". Reuses the Phase-1 engine + costs
so it is apples-to-apples with the validated research.

Run from Goldex_Telegram_Edition/ :  python -m bot.portfolio_backtest
"""
from __future__ import annotations
import os

import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import os, sys

RESEARCH = os.path.normpath(os.path.join(os.path.dirname(__file__), "..", "engine"))
sys.path.insert(0, RESEARCH)

import numpy as np
import pandas as pd
from framework import data, features, engine, metrics  # noqa: E402
import strategies  # noqa: F401  (registers all)
from framework.registry import get_registry  # noqa: E402

COSTS = dict(spread=0.30, slippage=0.02, max_hold_bars=96)
POSITIVE = ["asian_range_breakout", "orb_london",
            "tick_volume_expansion", "tick_volume_confirmation",
            "vwap_volume_continuation"]
# weak volume setups only count in sessions where the research found them >0
VOLUME_OK_SESSIONS = {"LONDON", "NY"}
VOLUME_SETUPS = {"tick_volume_expansion", "tick_volume_confirmation"}


def collect_signals(feat, names, session_gate=True, skip_regimes=()):
    reg = get_registry()
    allsigs = []
    sess = feat["session"].values
    regime = feat["regime"].values
    for name in names:
        s = reg[name]()
        for sg in s.generate(feat):
            if (session_gate and name in VOLUME_SETUPS
                    and sess[sg.i] not in VOLUME_OK_SESSIONS):
                continue
            if regime[sg.i] in skip_regimes:
                continue
            sg._strategy = name
            sg.meta = dict(sg.meta or {}, strategy=name)
            allsigs.append(sg)
    allsigs.sort(key=lambda s: s.i)
    return allsigs


def cap_per_day(signals, feat, max_per_day):
    """Greedy: keep at most max_per_day signals per calendar day (earliest first)."""
    date = feat["date"].values
    kept, counts = [], {}
    for sg in signals:
        d = date[sg.i]
        if counts.get(d, 0) >= max_per_day:
            continue
        counts[d] = counts.get(d, 0) + 1
        kept.append(sg)
    return kept


def report(label, trades, n_days):
    if trades.empty:
        print(f"{label}: no trades"); return
    m = metrics.compute(trades)
    print(f"\n=== {label} ===")
    print(f"  trades={m['trade_count']}  /day={m['trade_count']/n_days:.2f}  "
          f"win={m['win_rate']:.0%}  expR={m['expectancy_R']:+.3f}  PF={m['profit_factor']:.2f}")
    # per-setup contribution
    if "strategy" in trades.columns:
        for name, g in trades.groupby("strategy"):
            gm = metrics.compute(g)
            print(f"    {name:26s} n={gm['trade_count']:4d} "
                  f"expR={gm['expectancy_R']:+.3f} PF={gm['profit_factor']:.2f} "
                  f"win={gm['win_rate']:.0%}")


def main():
    print("Loading data + features …")
    feat = features.build(data.load_m5())
    n_days = feat["date"].nunique()
    print(f"  {len(feat):,} bars, {n_days} days, {feat.index.min()} -> {feat.index.max()}")

    # tag the strategy onto each trade via engine meta -> we re-run per portfolio
    def run(signals):
        for sg in signals:
            sg._strategy = sg.meta.get("strategy", "?")
        tr = engine.run_backtest(feat, signals, allow_overlap=False, **COSTS)
        # attach strategy column from the surviving signals by entry index
        return tr

    # The engine drops the strategy tag; re-derive by matching decision bar.
    def run_tagged(signals):
        tag_by_i = {sg.i: sg.meta.get("strategy", "?") for sg in signals}
        tr = engine.run_backtest(feat, signals, allow_overlap=False, **COSTS)
        if not tr.empty and "entry_idx" in tr.columns:
            tr["strategy"] = tr["entry_idx"].map(tag_by_i)
        elif not tr.empty:
            # fall back: engine fills at i+1; map by (entry_time)
            tr["strategy"] = "mixed"
        return tr

    sigs = collect_signals(feat, POSITIVE, session_gate=True)
    print(f"\nRaw positive-portfolio signals (session-gated): {len(sigs)} "
          f"({len(sigs)/n_days:.2f}/day before one-at-a-time)")

    tr_all = run_tagged(sigs)
    report("Portfolio, one-at-a-time, NO daily cap", tr_all, n_days)

    for cap in (6, 4):
        capped = cap_per_day(sigs, feat, cap)
        tr = run_tagged(capped)
        report(f"Portfolio, one-at-a-time, max {cap}/day", tr, n_days)

    # regime-gated portfolio: drop the breakout-killer compressed-range regime
    sigs_g = collect_signals(feat, POSITIVE, session_gate=True,
                             skip_regimes=("RANGING_COMPRESSED",))
    report("Regime-gated (no COMPRESSED), max 6/day",
           run_tagged(cap_per_day(sigs_g, feat, 6)), n_days)
    sigs_g2 = collect_signals(feat, POSITIVE, session_gate=True,
                              skip_regimes=("RANGING_COMPRESSED", "RANGING"))
    report("Regime-gated (no COMPRESSED/RANGING), max 6/day",
           run_tagged(cap_per_day(sigs_g2, feat, 6)), n_days)

    # anchor-only reference (what the precision bot would do)
    anchor = collect_signals(feat, ["asian_range_breakout", "orb_london"])
    report("Quality core only (asian_range + orb_london)", run_tagged(anchor), n_days)


if __name__ == "__main__":
    main()
