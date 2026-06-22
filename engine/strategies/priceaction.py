"""
Price-action strategies: range reversal, trend pullback continuation,
deep pullback recovery.
"""
from __future__ import annotations
import numpy as np
import pandas as pd
from framework.base import Strategy
from framework.registry import register
from ._helpers import long_sig, short_sig


@register
class RangeReversal(Strategy):
    name = "range_reversal"
    group = "Price Action"
    description = ("Mean reversion at range extremes: in a RANGING regime, "
                   "fade touches of the N-bar high/low with RSI confirmation.")

    def __init__(self, box=48, **p):
        super().__init__(**p); self.box = box

    def generate(self, df):
        c = df["close"].values; h = df["high"].values; l = df["low"].values
        a = df["atr"].values; rsi = df["rsi14"].values
        trend = df["trend_state"].values
        hi = pd.Series(h).shift(1).rolling(self.box).max().values
        lo = pd.Series(l).shift(1).rolling(self.box).min().values
        sigs = []
        for i in range(300, len(df) - 1):
            if np.isnan(a[i]) or np.isnan(hi[i]) or np.isnan(rsi[i]):
                continue
            if trend[i] != "RANGING":
                continue
            if h[i] >= hi[i] and rsi[i] > 65 and c[i] < hi[i]:
                sigs.append(short_sig(i, c[i], 1.0 * a[i], 1.5, "range_short"))
            elif l[i] <= lo[i] and rsi[i] < 35 and c[i] > lo[i]:
                sigs.append(long_sig(i, c[i], 1.0 * a[i], 1.5, "range_long"))
        return sigs


@register
class TrendPullback(Strategy):
    name = "trend_pullback"
    group = "Price Action"
    description = ("Trend continuation pullback: in an established EMA trend, "
                   "buy a pullback to EMA20 that resumes (close back above "
                   "EMA20) — classic 'buy the dip' in trend.")

    def generate(self, df):
        c = df["close"].values; l = df["low"].values; h = df["high"].values
        a = df["atr"].values
        e20 = df["ema20"].values; e50 = df["ema50"].values; e200 = df["ema200"].values
        sigs = []
        for i in range(300, len(df) - 1):
            if np.isnan(a[i]) or np.isnan(e200[i]):
                continue
            up = e20[i] > e50[i] > e200[i]
            dn = e20[i] < e50[i] < e200[i]
            # pullback touched ema20 this bar, closed back above it (long)
            if up and l[i] <= e20[i] and c[i] > e20[i]:
                sigs.append(long_sig(i, c[i], 1.2 * a[i], 2.0, "pullback_long"))
            elif dn and h[i] >= e20[i] and c[i] < e20[i]:
                sigs.append(short_sig(i, c[i], 1.2 * a[i], 2.0, "pullback_short"))
        return sigs


@register
class DeepPullbackRecovery(Strategy):
    name = "deep_pullback_recovery"
    group = "Price Action"
    description = ("Deep pullback to EMA200 in a higher-timeframe trend that "
                   "recovers — buying capitulation dips inside a trend.")

    def generate(self, df):
        c = df["close"].values; l = df["low"].values; h = df["high"].values
        a = df["atr"].values; rsi = df["rsi14"].values
        e50 = df["ema50"].values; e200 = df["ema200"].values
        sigs = []
        for i in range(300, len(df) - 1):
            if np.isnan(a[i]) or np.isnan(e200[i]) or np.isnan(rsi[i]):
                continue
            up = e50[i] > e200[i]
            dn = e50[i] < e200[i]
            if up and l[i] <= e200[i] and c[i] > e200[i] and rsi[i] < 45:
                sigs.append(long_sig(i, c[i], 1.5 * a[i], 2.5, "deeppb_long"))
            elif dn and h[i] >= e200[i] and c[i] < e200[i] and rsi[i] > 55:
                sigs.append(short_sig(i, c[i], 1.5 * a[i], 2.5, "deeppb_short"))
        return sigs
