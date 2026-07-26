from __future__ import annotations
import os

import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import os
import sys
import pandas as pd

ENGINE = os.path.normpath(os.path.join(os.path.dirname(__file__), "..", "engine"))
sys.path.insert(0, ENGINE)

from framework import data as fdata

try:
    import MetaTrader5 as mt5
except Exception:
    mt5 = None

SYMBOLS = {
    "gold": "GOLD.i#",
    "nas100": "US100Cash#",
    "sp500": "US500Cash#",
    "dow": "US30Cash#",
    "dax": "GER40Cash#",
    "usdjpy": "USDJPY#",
    "eurusd": "EURUSD#",
    "gbpusd": "GBPUSD#",
    "gbpjpy": "GBPJPY#",
    "eurjpy": "EURJPY#",
    "audusd": "AUDUSD#",
    "usdcad": "USDCAD#"
}

def _safe_name(sym: str) -> str:
    return sym.replace("#", "").replace(".", "_").replace("/", "_")

def main():
    if mt5 is None:
        print("MetaTrader5 package not installed on this machine.")
        return
    if not mt5.initialize():
        print("MT5 initialize failed:", mt5.last_error())
        return

    bars = 90000
    os.makedirs(os.path.join(ENGINE, "datasets"), exist_ok=True)

    for key, sym in SYMBOLS.items():
        print(f"Pulling {sym} ({bars} bars)...")
        if not mt5.symbol_select(sym, True):
            print(f"  [X] cannot select {sym}: {mt5.last_error()}")
            continue
        r = mt5.copy_rates_from_pos(sym, mt5.TIMEFRAME_M5, 0, bars)
        if r is None or len(r) == 0:
            print(f"  [X] no rates returned for {sym}")
            continue
        df = pd.DataFrame(r)
        df["time"] = pd.to_datetime(df["time"], unit="s")
        df = df.rename(columns={"tick_volume": "volume"}).set_index("time").sort_index()
        df = df[["open", "high", "low", "close", "volume"]]
        df = fdata.tag_sessions(fdata._clean(df))
        
        out = os.path.join(ENGINE, "datasets", f"{_safe_name(sym)}_m5_clean.parquet")
        df.to_parquet(out)
        print(f"  [+] Saved {len(df):,} clean M5 bars ({df.index.min()} -> {df.index.max()})")

    mt5.shutdown()
    print("Done pulling all symbols!")

if __name__ == "__main__":
    main()
