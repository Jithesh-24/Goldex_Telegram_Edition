"""
FINAL per-timeframe optimisation: test ALL 28 strategies on EVERY timeframe and
pick each TF's optimal lineup.

Selection rule (the lesson learned the hard way): maximise TOTAL R/day = expR x
frequency, keeping only ROBUST setups (positive expectancy in BOTH out-of-sample
halves, enough trades). A positive-but-thin setup that fires often beats a strong-
but-rare one. Quality floor: full-sample expR >= MIN_EXPR.

Run:  python -m bot.finalize_setups
"""
from __future__ import annotations
import os

import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import os, sys
ENGINE = os.path.normpath(os.path.join(os.path.dirname(__file__), "..", "engine"))
sys.path.insert(0, ENGINE)
from framework import data, features, engine, metrics      # noqa: E402
from framework.registry import get_registry               # noqa: E402
import strategies  # noqa: F401                            # noqa: E402

SPREAD, SLIP = 0.26, 0.02
MIN_EXPR = 0.03          # quality floor (clearly positive after costs)
MIN_PER_HALF = 12
TFS = [("M5", None, 96), ("M15", "15min", 64), ("M30", "30min", 48),
       ("H1", "1h", 24), ("H4", "4h", 12)]


def main():
    base = data.load_m5()
    reg = get_registry()
    chosen = {}
    print(f"Quality floor expR>={MIN_EXPR}, robust=both OOS halves>0, >={MIN_PER_HALF} trades/half\n")
    for label, rule, hold in TFS:
        feat = base if rule is None else data.resample(base, rule)
        feat = features.build(feat)
        idx = feat.index; mid = idx[len(idx) // 2]; days = feat["date"].nunique()
        keep = []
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
                      and h1["expectancy_R"] > 0 and h2["expectancy_R"] > 0)
            if robust and full["expectancy_R"] >= MIN_EXPR:
                perday = full["trade_count"] / days
                keep.append((name, full["expectancy_R"], perday, perday * full["expectancy_R"],
                             full["win_rate"]))
        keep.sort(key=lambda x: x[3], reverse=True)   # by total R/day contribution
        chosen[label] = [k[0] for k in keep]
        # portfolio (one-at-a-time) of the chosen set
        psigs = []
        for name in chosen[label]:
            for sg in reg[name]().generate(feat):
                sg._strategy = name; psigs.append(sg)
        psigs.sort(key=lambda s: s.i)
        ptr = engine.run_backtest(feat, psigs, allow_overlap=False,
                                  spread=SPREAD, slippage=SLIP, max_hold_bars=hold)
        pm = metrics.compute(ptr)
        print(f"### {label}: portfolio {pm['trade_count']/days:.2f}/day  "
              f"expR={pm['expectancy_R']:+.3f}  win={pm['win_rate']*100:.0f}%  "
              f"TOTAL {pm['trade_count']/days*pm['expectancy_R']:+.3f} R/day")
        for name, e, pd_, tot, w in keep:
            print(f"    {name:26} expR={e:+.3f}  {pd_:5.2f}/day  win={w*100:2.0f}%  (+{tot:.3f} R/day)")
        print()

    print("=" * 60)
    print("PROPOSED config setups per timeframe:")
    for tf in chosen:
        print(f'  {tf:4}: {chosen[tf]}')
    # active-account frequency (M5+M15), one-at-a-time across both
    print("\nActive small-account TFs (M5+M15) combined raw signals/day:")
    tot = 0
    for tf, rule, hold in [("M5", None, 96), ("M15", "15min", 64)]:
        feat = base if rule is None else data.resample(base, rule)
        feat = features.build(feat); days = feat["date"].nunique()
        s = []
        for name in chosen[tf]:
            for sg in reg[name]().generate(feat):
                sg._strategy = name; s.append(sg)
        tr = engine.run_backtest(feat, s, allow_overlap=False, spread=SPREAD, slippage=SLIP, max_hold_bars=hold)
        pd_ = metrics.compute(tr)["trade_count"] / days
        tot += pd_
        print(f"  {tf}: {pd_:.2f}/day")
    print(f"  COMBINED ~{tot:.1f}/day  (goal: >=6)")


if __name__ == "__main__":
    main()
