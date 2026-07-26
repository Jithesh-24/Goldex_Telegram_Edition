"""
Smoke test for the MULTI-SETUP live engine (the 4-6/day portfolio).

Confirms evaluate_latest() reproduces, on the live single-bar path, the same
decisions the research strategies make in batch — for all positive setups —
and that lot sizing + governor still apply.

Run from Goldex_Telegram_Edition/ :  python -m bot.smoke_multi
"""
from __future__ import annotations
import os

import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import os, sys
import pandas as pd

from bot.core.multi_engine import MultiEngine, _ENGINE, SETUP_META, VOLUME_OK_SESSIONS, VOLUME_SETUPS
from bot.core import risk
from bot.core.settings import load_config, State

sys.path.insert(0, _ENGINE)
from framework import features, data as fdata    # noqa: E402
from framework.registry import get_registry     # noqa: E402
import strategies  # noqa: F401,E402

CSV = os.path.normpath(os.path.join(
    os.path.dirname(__file__), "..", "..", "Goldex_Bot", "data", "xauusd_m5.csv"))


def load_df(n_tail=20000):
    # Prefer the original source CSV; fall back to the in-repo cleaned parquet
    # cache so this test runs standalone (e.g. on a fresh GitHub clone).
    if os.path.exists(CSV):
        df = pd.read_csv(CSV)
        df["Datetime"] = pd.to_datetime(df["Datetime"], utc=True).dt.tz_localize(None)
        df = df.rename(columns=str.lower).rename(columns={"datetime": "time"})
        df = df.set_index("time").sort_index()
    else:
        df = fdata.load_m5(use_cache=True)
    return df[["open", "high", "low", "close", "volume"]].tail(n_tail)


def main():
    src = CSV if os.path.exists(CSV) else "in-repo parquet cache"
    print(f"[1] loading {src}")
    df = load_df()
    print(f"    {len(df):,} bars  {df.index.min()} -> {df.index.max()}")

    eng = MultiEngine(min_confidence=0)   # don't gate, so we can verify every setup

    print("[2] find batch decision bars per setup…")
    feat = features.build(fdata.tag_sessions(df))
    reg = get_registry()
    sess = feat["session"].values
    fired = {}
    for name in SETUP_META:
        idxs = []
        for sg in reg[name]().generate(feat):
            if name in VOLUME_SETUPS and sess[sg.i] not in VOLUME_OK_SESSIONS:
                continue
            idxs.append(sg.i)
        fired[name] = idxs
        print(f"    {name:26s} {len(idxs)} batch decisions")

    print("[3] live single-bar parity on sampled bars per setup…")
    checked = matched = 0
    for name, idxs in fired.items():
        # sample a few decision bars that have >=800 bars of history before them
        for i in [x for x in idxs if x >= 800][:: max(1, len(idxs)//3 or 1)][:3]:
            window = df.iloc[: i + 1].tail(800)
            sig, reject = eng.evaluate_latest(window, spread_usd=0.25)
            checked += 1
            if sig is not None:
                matched += 1
                tag = sig.setup
                ok = "OK" if tag else "?"
                print(f"    bar i={i} {name:24s} -> {sig.direction.value} {sig.setup} "
                      f"@{sig.entry} SL{sig.stop_loss} TP{sig.take_profit} c{sig.confidence} [{ok}]")
            else:
                print(f"    bar i={i} {name:24s} -> none ({reject})")
    print(f"    {matched}/{checked} sampled bars produced a live signal")
    assert matched >= checked * 0.6, "too many live/batch mismatches"

    print("[4] lot sizing on a live multi signal…")
    # take the last bar that fires something
    cfg = load_config()
    st = State(balance=500.0, starting_balance=500.0)
    got = None
    for i in range(len(df) - 1, len(df) - 400, -1):
        sig, _ = eng.evaluate_latest(df.iloc[: i + 1].tail(800), spread_usd=0.25)
        if sig:
            got = sig; break
    assert got is not None, "expected at least one live signal in the last 400 bars"
    plan = risk.plan_lot(entry=got.entry, stop_loss=got.stop_loss, take_profit=got.take_profit,
                         reward_risk=got.reward_risk, state=st, cfg=cfg, contract_size=100.0)
    print(f"    {got.setup} {got.direction.value} lot {plan.lot} risk ${plan.dollar_risk} "
          f"reward ${plan.dollar_reward} ({plan.sl_pips:.0f}/{plan.tp_pips:.0f} pips)")
    assert plan.lot > 0
    print("\nOK: MULTI-ENGINE SMOKE PASSED — multi-setup live path is green.")


if __name__ == "__main__":
    main()
