"""
NEW candidate scalping edges for XAUUSD M5 — researched 2026-06-22.

These are hypotheses that are NOT in the original 28-strategy set. The goal is a
high-precision scalper: each entry has a STRUCTURE-anchored stop (placed beyond
the swing/level that invalidates the idea, not a fixed pip count) and a moderate
reward target, and each is symmetric (long + short).

They are registered so `python -m bot.strategy_sweep` grades them honestly on the
out-of-sample half-split. ONLY ones that are positive in BOTH halves should ever
be promoted live — anything else is a curve fit and stays on the bench.
"""
from __future__ import annotations
import numpy as np
import pandas as pd
from framework.base import Strategy
from framework.registry import register
from ._helpers import long_sig, short_sig


def _risk_long(low, c, i, atr, look=4, buf=0.10, lo=0.5, hi=1.6):
    """Structure stop for a long: just beyond the recent swing low, ATR-clamped."""
    sw = float(np.min(low[max(0, i - look + 1):i + 1]))
    d = (c - sw) + buf * atr
    return float(min(max(d, lo * atr), hi * atr))


def _risk_short(high, c, i, atr, look=4, buf=0.10, lo=0.5, hi=1.6):
    sw = float(np.max(high[max(0, i - look + 1):i + 1]))
    d = (sw - c) + buf * atr
    return float(min(max(d, lo * atr), hi * atr))


@register
class RSIPullbackTrend(Strategy):
    name = "rsi_pullback_trend"
    group = "ScalpNew"
    description = ("Buy-the-dip / sell-the-rally inside an EMA200 trend: when "
                   "RSI14 dips into a pullback zone and a reversal candle prints, "
                   "ride the trend resumption (Connors-style mean reversion).")

    def __init__(self, lo=40.0, hi=60.0, rr=1.5, **p):
        super().__init__(**p); self.lo = lo; self.hi = hi; self.rr = rr

    def generate(self, df):
        o = df["open"].values; c = df["close"].values; l = df["low"].values
        h = df["high"].values; a = df["atr"].values; r = df["rsi14"].values
        e50 = df["ema50"].values; e200 = df["ema200"].values
        sigs = []
        for i in range(300, len(df) - 1):
            if np.isnan(a[i]) or np.isnan(r[i]) or np.isnan(e200[i]):
                continue
            up = c[i] > e200[i] and e50[i] > e200[i]
            dn = c[i] < e200[i] and e50[i] < e200[i]
            if up and r[i] < self.lo and c[i] > o[i]:
                risk = _risk_long(l, c[i], i, a[i])
                sigs.append(long_sig(i, c[i], risk, self.rr, "rsi_dip_long"))
            elif dn and r[i] > self.hi and c[i] < o[i]:
                risk = _risk_short(h, c[i], i, a[i])
                sigs.append(short_sig(i, c[i], risk, self.rr, "rsi_rally_short"))
        return sigs


@register
class EMA20ReclaimScalp(Strategy):
    name = "ema20_reclaim_scalp"
    group = "ScalpNew"
    description = ("Dynamic-MA pullback: in a stacked EMA trend "
                   "(20>50>200 or reverse), price pulls back to touch the EMA20 "
                   "and closes back with the trend — a precision continuation scalp.")

    def __init__(self, rr=1.6, **p):
        super().__init__(**p); self.rr = rr

    def generate(self, df):
        o = df["open"].values; c = df["close"].values; l = df["low"].values
        h = df["high"].values; a = df["atr"].values
        e20 = df["ema20"].values; e50 = df["ema50"].values; e200 = df["ema200"].values
        sigs = []
        for i in range(300, len(df) - 1):
            if np.isnan(a[i]) or np.isnan(e200[i]):
                continue
            up = e20[i] > e50[i] > e200[i]
            dn = e20[i] < e50[i] < e200[i]
            if up and l[i] <= e20[i] and c[i] > e20[i] and c[i] > o[i]:
                risk = _risk_long(l, c[i], i, a[i])
                sigs.append(long_sig(i, c[i], risk, self.rr, "ema20_long"))
            elif dn and h[i] >= e20[i] and c[i] < e20[i] and c[i] < o[i]:
                risk = _risk_short(h, c[i], i, a[i])
                sigs.append(short_sig(i, c[i], risk, self.rr, "ema20_short"))
        return sigs


@register
class RoundNumberReversal(Strategy):
    name = "round_number_reversal"
    group = "ScalpNew"
    description = ("Psychological-level reaction: when price wicks through a "
                   "round $5 level and closes back, fade the rejection — gold "
                   "respects round figures.")

    def __init__(self, step=5.0, tol_atr=0.15, rr=1.3, **p):
        super().__init__(**p); self.step = step; self.tol_atr = tol_atr; self.rr = rr

    def generate(self, df):
        o = df["open"].values; c = df["close"].values
        l = df["low"].values; h = df["high"].values; a = df["atr"].values
        sigs = []
        for i in range(300, len(df) - 1):
            if np.isnan(a[i]) or a[i] <= 0:
                continue
            tol = self.tol_atr * a[i]
            # nearest round level to this bar
            lvl_dn = np.floor(c[i] / self.step) * self.step
            lvl_up = lvl_dn + self.step
            # support bounce: low pierces a level from above, closes back over it
            if (l[i] <= lvl_dn + tol and l[i] >= lvl_dn - tol
                    and c[i] > lvl_dn and c[i] > o[i]):
                risk = _risk_long(l, c[i], i, a[i])
                sigs.append(long_sig(i, c[i], risk, self.rr, "round_bounce_long"))
            # resistance reject: high pierces a level from below, closes back under
            elif (h[i] >= lvl_up - tol and h[i] <= lvl_up + tol
                    and c[i] < lvl_up and c[i] < o[i]):
                risk = _risk_short(h, c[i], i, a[i])
                sigs.append(short_sig(i, c[i], risk, self.rr, "round_reject_short"))
        return sigs


@register
class MomentumExhaustionFade(Strategy):
    name = "momentum_exhaustion_fade"
    group = "ScalpNew"
    description = ("Counter-scalp at an extreme: after a run of same-direction "
                   "candles drives RSI to an extreme, fade the first reversal "
                   "candle for a quick mean-revert.")

    def __init__(self, run=3, rsi_hi=75.0, rsi_lo=25.0, rr=1.2, **p):
        super().__init__(**p); self.run = run
        self.rsi_hi = rsi_hi; self.rsi_lo = rsi_lo; self.rr = rr

    def generate(self, df):
        o = df["open"].values; c = df["close"].values
        l = df["low"].values; h = df["high"].values
        a = df["atr"].values; r = df["rsi14"].values
        sigs = []
        for i in range(300, len(df) - 1):
            if np.isnan(a[i]) or np.isnan(r[i]):
                continue
            down_run = all(c[i - k] < o[i - k] for k in range(1, self.run + 1))
            up_run = all(c[i - k] > o[i - k] for k in range(1, self.run + 1))
            # exhausted down-move + oversold + bullish reversal -> long fade
            if down_run and r[i] < self.rsi_lo and c[i] > o[i]:
                risk = _risk_long(l, c[i], i, a[i])
                sigs.append(long_sig(i, c[i], risk, self.rr, "exh_long"))
            elif up_run and r[i] > self.rsi_hi and c[i] < o[i]:
                risk = _risk_short(h, c[i], i, a[i])
                sigs.append(short_sig(i, c[i], risk, self.rr, "exh_short"))
        return sigs


@register
class VWAPRejectionScalp(Strategy):
    name = "vwap_rejection_scalp"
    group = "ScalpNew"
    description = ("Stricter VWAP fade: in a ranging state, price stretches "
                   ">1.5 ATR from session VWAP AND prints a reversal candle with "
                   "an RSI extreme — fade back toward value.")

    def __init__(self, stretch=1.5, rsi_lo=35.0, rsi_hi=65.0, rr=1.4, **p):
        super().__init__(**p); self.stretch = stretch
        self.rsi_lo = rsi_lo; self.rsi_hi = rsi_hi; self.rr = rr

    def generate(self, df):
        o = df["open"].values; c = df["close"].values
        l = df["low"].values; h = df["high"].values
        a = df["atr"].values; r = df["rsi14"].values
        vwap = df["vwap"].values; trend = df["trend_state"].values
        sigs = []
        for i in range(300, len(df) - 1):
            if np.isnan(a[i]) or np.isnan(vwap[i]) or np.isnan(r[i]) or a[i] <= 0:
                continue
            if trend[i] != "RANGING":
                continue
            dev = (c[i] - vwap[i]) / a[i]
            if dev < -self.stretch and c[i] > o[i] and r[i] < self.rsi_lo:
                risk = _risk_long(l, c[i], i, a[i])
                sigs.append(long_sig(i, c[i], risk, self.rr, "vwap_rej_long"))
            elif dev > self.stretch and c[i] < o[i] and r[i] > self.rsi_hi:
                risk = _risk_short(h, c[i], i, a[i])
                sigs.append(short_sig(i, c[i], risk, self.rr, "vwap_rej_short"))
        return sigs
