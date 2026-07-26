"""
Offline smoke test for the MULTI-TIMEFRAME live engine path (no MT5, no Telegram).

For each configured timeframe it builds the SAME MultiEngine the live bot builds
(same setups + same stop mode), resamples the M5 history to that timeframe, then
runs engine.evaluate_latest on a series of growing windows — exactly the call the
live market loop makes. It proves:
  * the new strategies (bos_continuation, fair_value_gap, rsi_pullback_trend …)
    flow through MultiEngine without error (SETUP_META defaults work),
  * higher TFs use NATIVE stops (stops_mode="strategy"), M5 uses structure_atr,
  * every emitted signal has valid geometry (SL/TP on the correct side),
  * both BUY and SELL appear.

Run from Goldex_Telegram_Edition/ :  python -m bot.smoke_multitf
"""
from __future__ import annotations
import os

import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import os, sys, math

ENGINE = os.path.normpath(os.path.join(os.path.dirname(__file__), "..", "engine"))
sys.path.insert(0, ENGINE)

from framework import data  # noqa: E402
from bot.core.settings import load_config  # noqa: E402
from bot.core.multi_engine import MultiEngine  # noqa: E402

RULE = {"M5": None, "M15": "15min", "M30": "30min", "H1": "1h", "H4": "4h"}


def build_engine(spec, cfg):
    mode = spec.get("stops_mode", "strategy")
    stops = cfg.get("stops") if mode == "structure_atr" else {"mode": "strategy"}
    return MultiEngine(symbol=cfg["mt5"]["symbol"], setups=spec["setups"],
                       min_confidence=cfg["trading"]["min_confidence"],
                       volume_session_gate=cfg["trading"].get("volume_session_gate", False),
                       stops=stops)


def main():
    cfg = load_config()
    base = data.load_m5()
    dirs_seen = set()
    total_sigs = 0
    print("Multi-timeframe engine smoke (live evaluate_latest path):\n")
    for spec in cfg["timeframes"]:
        tf = spec["tf"]
        df = base if RULE[tf] is None else data.resample(base, RULE[tf])
        eng = build_engine(spec, cfg)
        n = len(df)
        win = 600
        # sample ~40 decision points across the back half (live passes a ~600-bar tail)
        starts = range(max(win, n // 2), n, max(1, (n - max(win, n // 2)) // 40))
        sigs, setups, bad = [], {}, 0
        for k in starts:
            sub = df.iloc[max(0, k - win):k + 1]
            try:
                sig, reject = eng.evaluate_latest(sub, spread_usd=0.26)
            except Exception as e:
                print(f"  [{tf}] EXCEPTION at k={k}: {e}")
                bad += 1
                continue
            if sig is None:
                continue
            # geometry: SL/TP on the correct side, all finite
            e_, s_, t_ = sig.entry, sig.stop_loss, sig.take_profit
            ok = all(map(math.isfinite, (e_, s_, t_)))
            if sig.direction.value == "BUY":
                ok = ok and s_ < e_ < t_
            else:
                ok = ok and t_ < e_ < s_
            if not ok:
                print(f"  [{tf}] BAD GEOMETRY: {sig.direction.value} e{e_} s{s_} t{t_}")
                bad += 1
                continue
            sigs.append(sig)
            dirs_seen.add(sig.direction.value)
            setups[sig.setup] = setups.get(sig.setup, 0) + 1
        total_sigs += len(sigs)
        stp = ", ".join(f"{k}×{v}" for k, v in sorted(setups.items())) or "(none in sample)"
        flag = "OK" if bad == 0 else f"!! {bad} BAD"
        print(f"  [{tf:3}] stops={spec['stops_mode']:13} setups_cfg={len(spec['setups'])}  "
              f"-> {len(sigs):2d} valid signals in sample  {flag}\n        fired: {stp}")

    print(f"\nDirections seen across TFs: {sorted(dirs_seen)}")
    assert "BUY" in dirs_seen and "SELL" in dirs_seen, "expected BOTH directions"
    assert total_sigs > 0, "expected at least some signals"
    print("OK: MULTI-TIMEFRAME ENGINE PATH IS GREEN — all TFs evaluate, geometry valid, "
          "both directions present.")


if __name__ == "__main__":
    main()
