"""
Market-structure strategies: BOS, CHoCH, Market Structure Shift, Swing Failure.

All use confirmed-swing columns (sw_high/sw_low) which already respect the
fractal confirmation lag, so signals are causal.
"""
from __future__ import annotations
import numpy as np
from framework.base import Strategy
from framework.registry import register
from ._helpers import long_sig, short_sig


@register
class BOSContinuation(Strategy):
    name = "bos_continuation"
    group = "Market Structure"
    description = ("Break of Structure: enter in the breakout direction when "
                   "close breaks the last confirmed swing high/low while the "
                   "longer EMA stack agrees (trend continuation).")

    def generate(self, df):
        c = df["close"].values; a = df["atr"].values
        swh = df["sw_high"].values; swl = df["sw_low"].values
        e50 = df["ema50"].values; e200 = df["ema200"].values
        sigs = []
        for i in range(200, len(df) - 1):
            if np.isnan(a[i]) or np.isnan(swh[i]) or np.isnan(swl[i]):
                continue
            risk = 1.2 * a[i]
            # bullish BOS: break prior swing high, uptrend filter
            if c[i] > swh[i] and c[i - 1] <= swh[i - 1] and e50[i] > e200[i]:
                sigs.append(long_sig(i, c[i], risk, 2.0, "bos_long"))
            elif c[i] < swl[i] and c[i - 1] >= swl[i - 1] and e50[i] < e200[i]:
                sigs.append(short_sig(i, c[i], risk, 2.0, "bos_short"))
        return sigs


@register
class CHoCHReversal(Strategy):
    name = "choch_reversal"
    group = "Market Structure"
    description = ("Change of Character: after a down-leg, price breaks the "
                   "most recent swing high (first sign of reversal) — fade the "
                   "prior trend. Counter-trend by construction.")

    def generate(self, df):
        c = df["close"].values; a = df["atr"].values
        swh = df["sw_high"].values; swl = df["sw_low"].values
        e50 = df["ema50"].values; e200 = df["ema200"].values
        sigs = []
        for i in range(200, len(df) - 1):
            if np.isnan(a[i]) or np.isnan(swh[i]) or np.isnan(swl[i]):
                continue
            risk = 1.2 * a[i]
            # bullish CHoCH: prior downtrend, close breaks last swing high
            if c[i] > swh[i] and c[i - 1] <= swh[i - 1] and e50[i] < e200[i]:
                sigs.append(long_sig(i, c[i], risk, 1.8, "choch_long"))
            elif c[i] < swl[i] and c[i - 1] >= swl[i - 1] and e50[i] > e200[i]:
                sigs.append(short_sig(i, c[i], risk, 1.8, "choch_short"))
        return sigs


@register
class SwingFailure(Strategy):
    name = "swing_failure"
    group = "Market Structure"
    description = ("Swing Failure Pattern (SFP): price wicks beyond the prior "
                   "confirmed swing then closes back inside — trap reversal.")

    def generate(self, df):
        c = df["close"].values; h = df["high"].values; l = df["low"].values
        a = df["atr"].values
        swh = df["sw_high"].values; swl = df["sw_low"].values
        sigs = []
        for i in range(200, len(df) - 1):
            if np.isnan(a[i]) or np.isnan(swh[i]) or np.isnan(swl[i]):
                continue
            risk = 1.0 * a[i]
            # bearish SFP: wick above swing high but close back below it
            if h[i] > swh[i] and c[i] < swh[i]:
                sigs.append(short_sig(i, c[i], risk, 2.0, "sfp_short"))
            # bullish SFP: wick below swing low but close back above it
            elif l[i] < swl[i] and c[i] > swl[i]:
                sigs.append(long_sig(i, c[i], risk, 2.0, "sfp_long"))
        return sigs


@register
class MarketStructureShift(Strategy):
    name = "mss_momentum"
    group = "Market Structure"
    description = ("Market Structure Shift: a strong displacement candle "
                   "(range > 1.8x ATR) that breaks the last swing — enter on "
                   "the displacement in its direction.")

    def generate(self, df):
        o = df["open"].values; c = df["close"].values
        h = df["high"].values; l = df["low"].values; a = df["atr"].values
        swh = df["sw_high"].values; swl = df["sw_low"].values
        sigs = []
        for i in range(200, len(df) - 1):
            if np.isnan(a[i]) or a[i] == 0:
                continue
            rng = h[i] - l[i]
            disp = rng / a[i]
            risk = 1.3 * a[i]
            if disp >= 1.8 and c[i] > o[i] and not np.isnan(swh[i]) and c[i] > swh[i]:
                sigs.append(long_sig(i, c[i], risk, 1.8, "mss_long"))
            elif disp >= 1.8 and c[i] < o[i] and not np.isnan(swl[i]) and c[i] < swl[i]:
                sigs.append(short_sig(i, c[i], risk, 1.8, "mss_short"))
        return sigs
