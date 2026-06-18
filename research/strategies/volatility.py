"""
Volatility strategies: compression->expansion breakout, volatility breakout
on ATR regime shift, failed-breakout fade.
"""
from __future__ import annotations
import numpy as np
import pandas as pd
from framework.base import Strategy
from framework.registry import register
from ._helpers import long_sig, short_sig


@register
class CompressionExpansion(Strategy):
    name = "compression_expansion"
    group = "Volatility"
    description = ("Trade the expansion out of a low-volatility squeeze: when "
                   "ATR percentile is in the bottom third (COMPRESSING) and "
                   "price breaks the recent range, ride the expansion.")

    def __init__(self, box=24, **p):
        super().__init__(**p); self.box = box

    def generate(self, df):
        c = df["close"].values; h = df["high"].values; l = df["low"].values
        a = df["atr"].values; vstate = df["vol_state"].values
        hi = pd.Series(h).shift(1).rolling(self.box).max().values
        lo = pd.Series(l).shift(1).rolling(self.box).min().values
        sigs = []
        for i in range(300, len(df) - 1):
            if np.isnan(a[i]) or np.isnan(hi[i]):
                continue
            if vstate[i] != "COMPRESSING":
                continue
            if c[i] > hi[i]:
                sigs.append(long_sig(i, c[i], 1.0 * a[i], 2.5, "squeeze_long"))
            elif c[i] < lo[i]:
                sigs.append(short_sig(i, c[i], 1.0 * a[i], 2.5, "squeeze_short"))
        return sigs


@register
class VolatilityBreakout(Strategy):
    name = "volatility_breakout"
    group = "Volatility"
    description = ("Momentum breakout: a candle whose range exceeds 2x ATR and "
                   "closes in the top/bottom 20% of its range signals an "
                   "expansion impulse — enter with the impulse.")

    def generate(self, df):
        o = df["open"].values; c = df["close"].values
        h = df["high"].values; l = df["low"].values; a = df["atr"].values
        sigs = []
        for i in range(300, len(df) - 1):
            if np.isnan(a[i]) or a[i] == 0:
                continue
            rng = h[i] - l[i]
            if rng == 0 or rng / a[i] < 2.0:
                continue
            close_pos = (c[i] - l[i]) / rng
            if close_pos > 0.8:
                sigs.append(long_sig(i, c[i], 1.0 * a[i], 1.5, "volbrk_long"))
            elif close_pos < 0.2:
                sigs.append(short_sig(i, c[i], 1.0 * a[i], 1.5, "volbrk_short"))
        return sigs


@register
class FailedBreakout(Strategy):
    name = "failed_breakout"
    group = "Volatility"
    description = ("Fade a failed breakout: price closes beyond an N-bar range "
                   "but the next bar closes back inside — trap, fade it.")

    def __init__(self, box=36, **p):
        super().__init__(**p); self.box = box

    def generate(self, df):
        c = df["close"].values; a = df["atr"].values
        hi = pd.Series(df["high"]).shift(1).rolling(self.box).max().values
        lo = pd.Series(df["low"]).shift(1).rolling(self.box).min().values
        sigs = []
        for i in range(300, len(df) - 1):
            if np.isnan(a[i]) or np.isnan(hi[i]):
                continue
            # broke above box on i-1, closed back inside on i -> short
            if c[i - 1] > hi[i - 1] and c[i] < hi[i]:
                sigs.append(short_sig(i, c[i], 1.0 * a[i], 1.8, "failbrk_short"))
            elif c[i - 1] < lo[i - 1] and c[i] > lo[i]:
                sigs.append(long_sig(i, c[i], 1.0 * a[i], 1.8, "failbrk_long"))
        return sigs
