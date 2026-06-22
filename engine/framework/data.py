"""
Data loading, cleaning, session tagging and resampling for XAUUSD research.

All timestamps are normalised to tz-naive UTC. The primary dataset
(Goldex_Bot/data/xauusd_m5.csv) carries real MT5 tick volume.
"""
from __future__ import annotations

import os
import pandas as pd
import numpy as np

# ---------------------------------------------------------------------------
# Paths — derived from this file's location so the repo is portable (works
# wherever it is cloned). The cleaned dataset ships in research/datasets as a
# parquet cache, so backtests run standalone without the external source CSVs.
# ---------------------------------------------------------------------------
RESEARCH_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))  # research/
DATASETS_DIR = os.path.join(RESEARCH_DIR, "datasets")
PROJECT_ROOT = os.path.dirname(os.path.dirname(RESEARCH_DIR))               # .../Trading Bots

# Original source CSVs (only needed to REBUILD the cache via load_m5(use_cache=False)).
PRIMARY_M5_CSV = os.path.join(PROJECT_ROOT, "Goldex_Bot", "data", "xauusd_m5.csv")
SECONDARY_M1_CSV = os.path.join(PROJECT_ROOT, "gold_rigger_bot", "backtest_data", "XAUUSD_M1.csv")


# ---------------------------------------------------------------------------
# Session definitions (UTC). XAUUSD trades ~24h Mon-Fri.
#   Asia    : 00:00 - 06:59
#   London  : 07:00 - 11:59   (London open burst 07:00-08:59)
#   NewYork : 12:00 - 20:59   (NY open burst 12:00-14:59)
#   Late    : 21:00 - 23:59
# ---------------------------------------------------------------------------
def tag_sessions(df: pd.DataFrame) -> pd.DataFrame:
    h = df.index.hour
    sess = np.full(len(df), "LATE", dtype=object)
    sess[(h >= 0) & (h < 7)] = "ASIA"
    sess[(h >= 7) & (h < 12)] = "LONDON"
    sess[(h >= 12) & (h < 21)] = "NY"
    df = df.copy()
    df["session"] = sess
    # Finer "event windows" used by session strategies
    df["is_london_open"] = (h >= 7) & (h < 9)
    df["is_ny_open"] = (h >= 12) & (h < 15)
    df["hour"] = h
    df["dow"] = df.index.dayofweek  # 0=Mon
    df["date"] = df.index.normalize()
    return df


def _load_primary_m5() -> pd.DataFrame:
    df = pd.read_csv(PRIMARY_M5_CSV)
    df["Datetime"] = pd.to_datetime(df["Datetime"], utc=True).dt.tz_localize(None)
    df = df.rename(columns={
        "Datetime": "time", "Open": "open", "High": "high",
        "Low": "low", "Close": "close", "Volume": "volume",
    })
    df = df.set_index("time").sort_index()
    return df


def _clean(df: pd.DataFrame) -> pd.DataFrame:
    before = len(df)
    df = df[~df.index.duplicated(keep="first")]
    # basic OHLC sanity
    df = df[(df["high"] >= df["low"]) &
            (df["high"] >= df["open"]) & (df["high"] >= df["close"]) &
            (df["low"] <= df["open"]) & (df["low"] <= df["close"])]
    df = df[(df[["open", "high", "low", "close"]] > 0).all(axis=1)]
    # drop weekend bars (Sat=5, Sun before 21:00 broker open is noise)
    df = df[df.index.dayofweek < 5]
    df = df.dropna(subset=["open", "high", "low", "close"])
    df.attrs["rows_dropped"] = before - len(df)
    return df


def load_m5(use_cache: bool = True) -> pd.DataFrame:
    """Load cleaned, session-tagged primary M5 dataset."""
    cache = os.path.join(DATASETS_DIR, "xauusd_m5_clean.parquet")
    if use_cache and os.path.exists(cache):
        df = pd.read_parquet(cache)
        return df
    df = _clean(_load_primary_m5())
    df = tag_sessions(df)
    os.makedirs(DATASETS_DIR, exist_ok=True)
    try:
        df.to_parquet(cache)
    except Exception:
        pass
    return df


def load_m1_secondary() -> pd.DataFrame:
    """Secondary M1 (short span, synthetic volume) for cross-checks only."""
    df = pd.read_csv(SECONDARY_M1_CSV, header=None,
                     names=["time", "open", "high", "low", "close", "volume"])
    df["time"] = pd.to_datetime(df["time"])
    df = df.set_index("time").sort_index()
    df = _clean(df)
    df = tag_sessions(df)
    return df


def resample(df: pd.DataFrame, rule: str) -> pd.DataFrame:
    """Resample OHLCV to a coarser timeframe (e.g. '15min', '1h')."""
    agg = {"open": "first", "high": "max", "low": "min",
           "close": "last", "volume": "sum"}
    out = df.resample(rule, label="left", closed="left").agg(agg).dropna()
    return tag_sessions(out)


if __name__ == "__main__":
    d = load_m5(use_cache=False)
    print(f"Rows: {len(d):,}  dropped: {d.attrs.get('rows_dropped')}")
    print(f"Span: {d.index.min()} -> {d.index.max()}")
    print(d.head(3))
    print(d["session"].value_counts())
