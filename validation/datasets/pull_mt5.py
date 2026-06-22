"""
Pull INDEPENDENT XAUUSD data from the live MT5 terminal (XM Global, GOLD.i#)
and store it for Phase-2A out-of-sample validation.

This data is independent of Phase 1 in the sense that matters most for an
overfitting check: it is a DIFFERENT BROKER FEED (XM Global) with its own
ticks, tick-volume counts and spreads. The MT5 terminal only serves history
back to ~2025-01 for this symbol, so the calendar window overlaps Phase 1;
true different-era data (2022-2024) is not available from the MT5 source and
external feeds are disallowed by the brief. Coverage limits are documented in
the validation report.

Output (UTC, tz-naive), columns: open/high/low/close/volume/spread.
"""
from __future__ import annotations
import os
import datetime as dt
import pandas as pd

try:
    import MetaTrader5 as mt5
except Exception as e:  # pragma: no cover
    mt5 = None

SYMBOL = "GOLD.i#"
HERE = os.path.dirname(__file__)
TF = {"M5": "TIMEFRAME_M5", "M1": "TIMEFRAME_M1"}


def _page(symbol, timeframe, chunk=40000, max_chunks=60):
    frames = []
    anchor = dt.datetime.now() + dt.timedelta(days=1)
    for _ in range(max_chunks):
        r = mt5.copy_rates_from(symbol, timeframe, anchor, chunk)
        if r is None or len(r) == 0:
            break
        df = pd.DataFrame(r)
        df["t"] = pd.to_datetime(df["time"], unit="s")
        frames.append(df)
        oldest = df["t"].min()
        new_anchor = oldest - dt.timedelta(minutes=1)
        if new_anchor >= anchor:
            break
        anchor = new_anchor
        if len(df) < 1000:
            break
    if not frames:
        return None
    out = pd.concat(frames).drop_duplicates("time").sort_values("time")
    return out


def _normalise(df: pd.DataFrame) -> pd.DataFrame:
    df = df.rename(columns={"tick_volume": "volume", "real_volume": "real_volume"})
    df["time"] = pd.to_datetime(df["time"], unit="s")
    df = df.set_index("time").sort_index()
    keep = ["open", "high", "low", "close", "volume"]
    if "spread" in df.columns:
        keep.append("spread")
    df = df[keep]
    df = df[~df.index.duplicated(keep="first")]
    df = df[df.index.dayofweek < 5]
    return df


def pull_and_save():
    if mt5 is None:
        raise RuntimeError("MetaTrader5 package not available")
    if not mt5.initialize():
        raise RuntimeError(f"MT5 initialize failed: {mt5.last_error()}")
    try:
        mt5.symbol_select(SYMBOL, True)
        info = mt5.symbol_info(SYMBOL)
        tick = mt5.symbol_info_tick(SYMBOL)
        meta = {
            "symbol": SYMBOL,
            "broker": getattr(mt5.account_info(), "company", "unknown"),
            "server": getattr(mt5.account_info(), "server", "unknown"),
            "digits": info.digits,
            "point": info.point,
            "live_spread_usd": round(tick.ask - tick.bid, 3),
            "pulled_at": dt.datetime.now().isoformat(),
        }
        out = {}
        for label, attr in TF.items():
            raw = _page(SYMBOL, getattr(mt5, attr))
            if raw is None:
                continue
            df = _normalise(raw)
            path = os.path.join(HERE, f"xm_gold_{label.lower()}.parquet")
            df.to_parquet(path)
            out[label] = (len(df), str(df.index.min()), str(df.index.max()), path)
            print(f"{label}: {len(df):,} bars {df.index.min()} -> {df.index.max()} -> {path}")
        meta["coverage"] = {k: {"bars": v[0], "start": v[1], "end": v[2]} for k, v in out.items()}
        import json
        with open(os.path.join(HERE, "xm_gold_meta.json"), "w") as f:
            json.dump(meta, f, indent=2)
        print("meta:", json.dumps(meta, indent=2))
    finally:
        mt5.shutdown()


if __name__ == "__main__":
    pull_and_save()
