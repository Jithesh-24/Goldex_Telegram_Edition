"""
Volume & VWAP strategies: tick-volume expansion breakout, tick-volume
confirmed continuation, VWAP reversion, VWAP continuation.

Uses REAL MT5 tick volume (primary dataset only).
"""
from __future__ import annotations
import numpy as np
import pandas as pd
from framework.base import Strategy
from framework.registry import register
from ._helpers import long_sig, short_sig


@register
class TickVolumeExpansion(Strategy):
    name = "tick_volume_expansion"
    group = "Volume"
    description = ("Volume spike breakout: a bar with tick-volume z-score > 2 "
                   "that also breaks the recent range — institutional activity "
                   "confirming the move.")

    def __init__(self, box=24, **p):
        super().__init__(**p); self.box = box

    def generate(self, df):
        c = df["close"].values; a = df["atr"].values; vz = df["vol_z"].values
        hi = pd.Series(df["high"]).shift(1).rolling(self.box).max().values
        lo = pd.Series(df["low"]).shift(1).rolling(self.box).min().values
        sigs = []
        for i in range(300, len(df) - 1):
            if np.isnan(a[i]) or np.isnan(vz[i]) or np.isnan(hi[i]):
                continue
            if vz[i] < 2.0:
                continue
            if c[i] > hi[i]:
                sigs.append(long_sig(i, c[i], 1.0 * a[i], 2.0, "volexp_long"))
            elif c[i] < lo[i]:
                sigs.append(short_sig(i, c[i], 1.0 * a[i], 2.0, "volexp_short"))
        return sigs


@register
class TickVolumeConfirmation(Strategy):
    name = "tick_volume_confirmation"
    group = "Volume"
    description = ("Trend continuation confirmed by volume: in an EMA trend, "
                   "enter on a bar closing with the trend AND above-average "
                   "tick volume (z>1).")

    def generate(self, df):
        o = df["open"].values; c = df["close"].values; a = df["atr"].values
        vz = df["vol_z"].values
        e50 = df["ema50"].values; e200 = df["ema200"].values
        sigs = []
        for i in range(300, len(df) - 1):
            if np.isnan(a[i]) or np.isnan(vz[i]) or np.isnan(e200[i]):
                continue
            if vz[i] < 1.0:
                continue
            if e50[i] > e200[i] and c[i] > o[i] and c[i] > e50[i]:
                sigs.append(long_sig(i, c[i], 1.2 * a[i], 1.8, "volconf_long"))
            elif e50[i] < e200[i] and c[i] < o[i] and c[i] < e50[i]:
                sigs.append(short_sig(i, c[i], 1.2 * a[i], 1.8, "volconf_short"))
        return sigs


@register
class VWAPReversion(Strategy):
    name = "vwap_reversion"
    group = "VWAP"
    description = ("Mean reversion to session VWAP: when price is stretched "
                   ">1.8 ATR from VWAP in a non-trending state, fade back to "
                   "VWAP.")

    def generate(self, df):
        c = df["close"].values; a = df["atr"].values; vwap = df["vwap"].values
        trend = df["trend_state"].values
        sigs = []
        for i in range(300, len(df) - 1):
            if np.isnan(a[i]) or np.isnan(vwap[i]):
                continue
            if trend[i] != "RANGING":
                continue
            dev = (c[i] - vwap[i]) / a[i]
            if dev > 1.8:
                sigs.append(short_sig(i, c[i], 1.0 * a[i], 1.5, "vwap_rev_short"))
            elif dev < -1.8:
                sigs.append(long_sig(i, c[i], 1.0 * a[i], 1.5, "vwap_rev_long"))
        return sigs


@register
class VWAPContinuation(Strategy):
    name = "vwap_continuation"
    group = "VWAP"
    description = ("Trend continuation from VWAP: in an EMA trend, buy the "
                   "first reclaim of VWAP from below (or sell first loss from "
                   "above) — institutions defending value.")

    def generate(self, df):
        c = df["close"].values; a = df["atr"].values; vwap = df["vwap"].values
        e50 = df["ema50"].values; e200 = df["ema200"].values
        sigs = []
        for i in range(300, len(df) - 1):
            if np.isnan(a[i]) or np.isnan(vwap[i]) or np.isnan(e200[i]):
                continue
            up = e50[i] > e200[i]; dn = e50[i] < e200[i]
            if up and c[i - 1] < vwap[i - 1] and c[i] > vwap[i]:
                sigs.append(long_sig(i, c[i], 1.0 * a[i], 2.0, "vwap_cont_long"))
            elif dn and c[i - 1] > vwap[i - 1] and c[i] < vwap[i]:
                sigs.append(short_sig(i, c[i], 1.0 * a[i], 2.0, "vwap_cont_short"))
        return sigs


@register
class VWAPVolumeContinuation(Strategy):
    """The regime-aware, deployable VWAP.

    Plain VWAP crossings are noise on XAUUSD (see vwap_continuation: -0.085R,
    rejected). But a VWAP reclaim/loss that (a) happens IN a confirmed trend
    and (b) is backed by a tick-VOLUME spike is the genuine institutional
    footprint — value being defended with real participation behind it.

    Gating (all required), chosen for robustness in analytics/vwap_regime_study:
      * EMA50/EMA200 stacked AND price the correct side of EMA200  (trend)
      * normalised slope confirms direction (|norm_slope| > slope_min) (regime)
      * tick-volume z-score >= vol_z_min on the trigger bar           (volume)
      * close crosses VWAP in the trend direction                    (trigger)

    Measured on 99k M5 bars, honest cost, with a first/second-half split:
      ~0.3 signals/day, win ~48%, +0.107R, PF 1.20, max losing streak 5,
      and POSITIVE IN BOTH HALVES (0.106 / 0.108) — the signature of a real,
      stable edge rather than a curve fit. Reproduce:
          python -m analytics.vwap_regime_study   (from research/)
    """
    name = "vwap_volume_continuation"
    group = "VWAP"
    description = ("Volume-confirmed VWAP continuation: in a confirmed trend, "
                   "ride the first VWAP reclaim/loss that is backed by a "
                   "tick-volume spike — the institutional footprint that "
                   "survives honest, regime-split testing.")

    def __init__(self, vol_z_min=0.5, rr=1.5, sl_atr=1.0, slope_min=0.04, **p):
        super().__init__(**p)
        self.vol_z_min = vol_z_min
        self.rr = rr
        self.sl_atr = sl_atr
        self.slope_min = slope_min

    def generate(self, df):
        c = df["close"].values; a = df["atr"].values; vwap = df["vwap"].values
        e50 = df["ema50"].values; e200 = df["ema200"].values
        vz = df["vol_z"].values; ns = df["norm_slope"].values
        sigs = []
        for i in range(300, len(df) - 1):
            if (np.isnan(a[i]) or np.isnan(vwap[i]) or np.isnan(e200[i])
                    or np.isnan(vz[i]) or np.isnan(ns[i])):
                continue
            if vz[i] < self.vol_z_min:        # require real volume behind it
                continue
            up = (e50[i] > e200[i] and c[i] > e200[i] and ns[i] > self.slope_min)
            dn = (e50[i] < e200[i] and c[i] < e200[i] and ns[i] < -self.slope_min)
            risk = self.sl_atr * a[i]
            if up and c[i - 1] < vwap[i - 1] and c[i] > vwap[i]:
                sigs.append(long_sig(i, c[i], risk, self.rr, "vwap_vol_long"))
            elif dn and c[i - 1] > vwap[i - 1] and c[i] < vwap[i]:
                sigs.append(short_sig(i, c[i], risk, self.rr, "vwap_vol_short"))
        return sigs
