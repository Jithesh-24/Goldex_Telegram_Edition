"""
Minimal, dependency-light causal indicators for the live engine.

Kept local to phase2 so the signal engine is self-contained and deployable
without the Phase-1 research framework. All functions are causal (value at
bar t uses only data up to t).
"""
from __future__ import annotations
import numpy as np
import pandas as pd


def true_range(df: pd.DataFrame) -> pd.Series:
    pc = df["close"].shift(1)
    return pd.concat([
        df["high"] - df["low"],
        (df["high"] - pc).abs(),
        (df["low"] - pc).abs(),
    ], axis=1).max(axis=1)


def atr(df: pd.DataFrame, n: int = 14) -> pd.Series:
    return true_range(df).rolling(n).mean()


def zscore(s: pd.Series, n: int) -> pd.Series:
    ma = s.rolling(n).mean()
    sd = s.rolling(n).std()
    return (s - ma) / sd.replace(0, np.nan)
