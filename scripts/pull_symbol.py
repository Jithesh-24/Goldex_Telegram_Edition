"""
Pull M5 history for ANY symbol from your RUNNING MT5 terminal, so a new
instrument can be validated BEFORE we ever trade it (evidence-first).

Run this on the PC with MetaTrader 5 open and logged in:

    python -m bot.pull_symbol --list                 # show available symbol names
    python -m bot.pull_symbol --list gold            # ...filtered
    python -m bot.pull_symbol XAGUSD                  # export silver M5 history
    python -m bot.pull_symbol "US30.i#" 120000        # export Dow, 120k bars

It saves engine/datasets/<symbol>_m5_clean.parquet. Then grade it with:
    python -m bot.multitf_sweep --symbol <SYMBOL>
and we enable it live ONLY if it shows a robust edge.
"""
from __future__ import annotations
import os

import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import os, sys

ENGINE = os.path.normpath(os.path.join(os.path.dirname(__file__), "..", "engine"))
sys.path.insert(0, ENGINE)

import pandas as pd                       # noqa: E402
from framework import data as fdata       # noqa: E402

try:
    import MetaTrader5 as mt5
except Exception:
    mt5 = None


def _safe_name(sym: str) -> str:
    return sym.replace("#", "").replace(".", "_").replace("/", "_")


def main():
    if mt5 is None:
        print("MetaTrader5 package not installed on this machine — run on the trading PC.")
        return
    args = sys.argv[1:]
    if not args:
        print(__doc__); return
    if not mt5.initialize():
        print("MT5 initialize failed:", mt5.last_error()); return

    if args[0] == "--list":
        needle = (args[1].lower() if len(args) > 1 else "")
        syms = mt5.symbols_get()
        names = sorted(s.name for s in syms if needle in s.name.lower())
        print(f"{len(names)} symbols" + (f" matching '{needle}'" if needle else "") + ":")
        for n in names[:200]:
            print("  ", n)
        mt5.shutdown(); return

    sym = args[0]
    bars = int(args[1]) if len(args) > 1 else 100000
    if not mt5.symbol_select(sym, True):
        print(f"cannot select {sym}: {mt5.last_error()}"); mt5.shutdown(); return
    r = mt5.copy_rates_from_pos(sym, mt5.TIMEFRAME_M5, 0, bars)
    info = mt5.symbol_info(sym)
    cs = float(getattr(info, "trade_contract_size", 0) or 0) if info else 0
    mt5.shutdown()
    if r is None or len(r) == 0:
        print("no rates returned"); return
    df = pd.DataFrame(r)
    df["time"] = pd.to_datetime(df["time"], unit="s")
    df = df.rename(columns={"tick_volume": "volume"}).set_index("time").sort_index()
    df = df[["open", "high", "low", "close", "volume"]]
    df = fdata.tag_sessions(fdata._clean(df))
    os.makedirs(os.path.join(ENGINE, "datasets"), exist_ok=True)
    out = os.path.join(ENGINE, "datasets", f"{_safe_name(sym)}_m5_clean.parquet")
    df.to_parquet(out)
    print(f"saved {len(df):,} clean M5 bars ({df.index.min()} -> {df.index.max()})")
    print(f"  contract size: {cs:g} units/lot")
    print(f"  -> {out}")
    print("Now grade it:  python -m bot.multitf_sweep --symbol", sym)


if __name__ == "__main__":
    main()
