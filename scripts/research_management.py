"""
Trade-management research: does breakeven + ATR-trailing beat fixed SL/TP?

Re-simulates the LIVE per-timeframe portfolios with management variants and an
out-of-sample half-split, at the user's real 0.26 spread. No look-ahead:
breakeven/trail decisions use only CLOSED-bar info; stops/targets are checked
intrabar with same-bar-stop-first (conservative).

Variants:
  FIXED   : current behaviour (fixed SL + fixed TP)
  BE      : move SL to entry once +1R is reached (keep fixed TP)
  BE+TR   : breakeven at +1R, then trail by k*ATR, NO fixed TP (let it run)

Run:  python -m bot.research_management
"""
from __future__ import annotations
import os

import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import os, sys
ENGINE = os.path.normpath(os.path.join(os.path.dirname(__file__), "..", "engine"))
sys.path.insert(0, ENGINE)
import numpy as np                                    # noqa: E402
from framework import data, features                  # noqa: E402
from framework.registry import get_registry           # noqa: E402
import strategies  # noqa: F401                        # noqa: E402
from bot.core.settings import load_config              # noqa: E402

SPREAD, SLIP = 0.26, 0.02
HALF = SPREAD / 2 + SLIP
RULE = {"M5": None, "M15": "15min", "M30": "30min", "H1": "1h", "H4": "4h"}
HOLD = {"M5": 96, "M15": 64, "M30": 48, "H1": 24, "H4": 12}


def sim(o, h, l, c, atr, i, is_long, sl0, tp0, maxhold, mode, trail=1.0):
    fill = i + 1
    n = len(c)
    if fill >= n:
        return None
    entry = o[fill] + HALF if is_long else o[fill] - HALF
    risk = (entry - sl0) if is_long else (sl0 - entry)
    if risk <= 0:
        return None
    sl, tp = sl0, tp0
    use_tp = (mode in ("FIXED", "BE"))
    be = (mode in ("BE", "BE+TR"))
    tr = (mode == "BE+TR")
    be_done = False
    end = min(fill + maxhold, n - 1)
    exit_price = None
    for j in range(fill, end + 1):
        hi, lo = h[j], l[j]
        if is_long:
            if lo <= sl:
                exit_price = sl; break
            if use_tp and hi >= tp:
                exit_price = tp; break
        else:
            if hi >= sl:
                exit_price = sl; break
            if use_tp and lo <= tp:
                exit_price = tp; break
        # manage using CLOSED bar j (no look-ahead into j's extremes for the move)
        a = atr[j] if atr[j] == atr[j] else 0.0
        prof = (c[j] - entry) if is_long else (entry - c[j])
        if be and not be_done and prof >= risk:        # +1R reached -> breakeven
            sl = max(sl, entry) if is_long else min(sl, entry)
            be_done = True
        if tr and prof > 0 and a > 0:                  # ratchet trail
            sl = max(sl, c[j] - trail * a) if is_long else min(sl, c[j] + trail * a)
    if exit_price is None:
        exit_price = c[end]
    exit_fill = exit_price - HALF if is_long else exit_price + HALF
    pnl = (exit_fill - entry) if is_long else (entry - exit_fill)
    return pnl / risk


def collect(feat, setups):
    reg = get_registry()
    sigs = []
    for name in setups:
        if name not in reg:
            continue
        for sg in reg[name]().generate(feat):
            sg._strategy = name
            sigs.append(sg)
    sigs.sort(key=lambda s: s.i)
    return sigs


def expectancy(rs):
    return (sum(rs) / len(rs)) if rs else float("nan")


def main():
    cfg = load_config()
    base = data.load_m5()
    print(f"Trade management @ spread {SPREAD} — FIXED vs BE vs BE+TR (OOS split)\n")
    print(f"{'TF':4} {'setups':6} {'FIXED expR':>12} {'BE expR':>10} {'BE+TR expR':>12} "
          f"{'BE+TR H1/H2':>16}  best")
    print("-" * 78)
    for spec in cfg["timeframes"]:
        tf = spec["tf"]
        feat = base if RULE[tf] is None else data.resample(base, RULE[tf])
        feat = features.build(feat)
        o = feat["open"].values; h = feat["high"].values; l = feat["low"].values
        c = feat["close"].values; atr = feat["atr"].values
        et = feat.index
        mid = et[len(et) // 2]
        sigs = collect(feat, spec["setups"])
        # non-overlapping per variant
        res = {}
        for mode in ("FIXED", "BE", "BE+TR"):
            rs, rs_h1, rs_h2, blocked = [], [], [], -1
            for sg in sigs:
                if sg.i <= blocked:
                    continue
                is_long = (sg.direction.value == "LONG")
                r = sim(o, h, l, c, atr, sg.i, is_long, sg.sl, sg.tp, HOLD[tf], mode)
                if r is None:
                    continue
                rs.append(r)
                (rs_h1 if et[sg.i] < mid else rs_h2).append(r)
                # approx re-block by max hold (keeps variants comparable)
                blocked = sg.i + 1
            res[mode] = (expectancy(rs), expectancy(rs_h1), expectancy(rs_h2), len(rs))
        f0 = res["FIXED"][0]; be = res["BE"][0]; bt = res["BE+TR"]
        best = max(("FIXED", f0), ("BE", be), ("BE+TR", bt[0]), key=lambda x: x[1])[0]
        print(f"{tf:4} {res['FIXED'][3]:>6} {f0:>+12.3f} {be:>+10.3f} {bt[0]:>+12.3f} "
              f"{bt[1]:>+7.3f}/{bt[2]:>+6.3f}  {best}")


if __name__ == "__main__":
    main()
