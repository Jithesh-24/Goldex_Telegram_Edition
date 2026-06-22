"""
Vectorised technical primitives used by strategies and the regime engine.

Everything here is causal: value at bar t uses only data up to bar t.
"""
from __future__ import annotations

import numpy as np
import pandas as pd


def true_range(df: pd.DataFrame) -> pd.Series:
    pc = df["close"].shift(1)
    tr = pd.concat([
        df["high"] - df["low"],
        (df["high"] - pc).abs(),
        (df["low"] - pc).abs(),
    ], axis=1).max(axis=1)
    return tr


def atr(df: pd.DataFrame, n: int = 14) -> pd.Series:
    return true_range(df).rolling(n).mean()


def ema(s: pd.Series, n: int) -> pd.Series:
    return s.ewm(span=n, adjust=False).mean()


def rsi(s: pd.Series, n: int = 14) -> pd.Series:
    delta = s.diff()
    up = delta.clip(lower=0).rolling(n).mean()
    dn = (-delta.clip(upper=0)).rolling(n).mean()
    rs = up / dn.replace(0, np.nan)
    return 100 - 100 / (1 + rs)


def rolling_slope(s: pd.Series, n: int) -> pd.Series:
    """Slope (per bar) of a rolling linear fit, normalised later by ATR."""
    x = np.arange(n)
    x = x - x.mean()
    denom = (x ** 2).sum()

    def _f(window):
        y = window - window.mean()
        return (x * y).sum() / denom

    return s.rolling(n).apply(_f, raw=True)


def swings(df: pd.DataFrame, left: int = 2, right: int = 2):
    """
    Fractal swing highs/lows. A swing high at i has `left` lower highs to
    its left and `right` lower highs to its right (strict). Returns two
    boolean Series. Confirmation only available `right` bars later — callers
    must respect that to avoid look-ahead.
    """
    h = df["high"].values
    l = df["low"].values
    n = len(df)
    sh = np.zeros(n, dtype=bool)
    sl = np.zeros(n, dtype=bool)
    for i in range(left, n - right):
        wh = h[i - left:i + right + 1]
        wl = l[i - left:i + right + 1]
        if h[i] == wh.max() and (wh.argmax() == left):
            sh[i] = True
        if l[i] == wl.min() and (wl.argmin() == left):
            sl[i] = True
    return pd.Series(sh, index=df.index), pd.Series(sl, index=df.index)


def session_vwap(df: pd.DataFrame, group_col: str = "date") -> pd.Series:
    """Volume-weighted average price, reset each session day (UTC)."""
    tp = (df["high"] + df["low"] + df["close"]) / 3.0
    pv = tp * df["volume"]
    g = df.groupby(group_col)
    cum_pv = g[pv.name if pv.name else "tp"].cumsum() if False else pv.groupby(df[group_col]).cumsum()
    cum_v = df["volume"].groupby(df[group_col]).cumsum()
    return cum_pv / cum_v.replace(0, np.nan)


def rolling_percentile(s: pd.Series, n: int) -> pd.Series:
    """Percentile rank (0..1) of the current value within trailing n bars."""
    def _f(w):
        return (w[-1] >= w).mean()
    return s.rolling(n).apply(_f, raw=True)


def bollinger_width(s: pd.Series, n: int = 20, k: float = 2.0) -> pd.Series:
    ma = s.rolling(n).mean()
    sd = s.rolling(n).std()
    return (2 * k * sd) / ma
