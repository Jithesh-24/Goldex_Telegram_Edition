"""
Liquidity strategies: sweeps / stop hunts, equal highs/lows grabs,
session liquidity grabs.
"""
from __future__ import annotations
import numpy as np
import pandas as pd
from framework.base import Strategy
from framework.registry import register
from ._helpers import long_sig, short_sig


@register
class LiquiditySweepReversal(Strategy):
    name = "liquidity_sweep_reversal"
    group = "Liquidity"
    description = ("Stop hunt: price takes out the prior N-bar high/low "
                   "(resting liquidity) then snaps back. Fade the sweep with a "
                   "tight stop beyond the wick.")

    def __init__(self, lookback=60, **p):
        super().__init__(**p); self.lb = lookback

    def generate(self, df):
        c = df["close"].values; h = df["high"].values; l = df["low"].values
        a = df["atr"].values
        prior_high = pd.Series(h).shift(1).rolling(self.lb).max().values
        prior_low = pd.Series(l).shift(1).rolling(self.lb).min().values
        sigs = []
        for i in range(max(200, self.lb), len(df) - 1):
            if np.isnan(a[i]) or np.isnan(prior_high[i]):
                continue
            # sweep of highs then close back below -> short
            if h[i] > prior_high[i] and c[i] < prior_high[i]:
                risk = max(0.6 * a[i], h[i] - c[i])
                sigs.append(short_sig(i, c[i], risk, 2.0, "sweep_short"))
            elif l[i] < prior_low[i] and c[i] > prior_low[i]:
                risk = max(0.6 * a[i], c[i] - l[i])
                sigs.append(long_sig(i, c[i], risk, 2.0, "sweep_long"))
        return sigs


@register
class EqualHighsLowsSweep(Strategy):
    name = "equal_highs_lows_sweep"
    group = "Liquidity"
    description = ("Equal highs/lows act as liquidity magnets. Detect a double "
                   "level (two swhigs within tolerance), trade the sweep + "
                   "rejection of that level.")

    def __init__(self, tol_atr=0.25, **p):
        super().__init__(**p); self.tol = tol_atr

    def generate(self, df):
        c = df["close"].values; h = df["high"].values; l = df["low"].values
        a = df["atr"].values
        swh = df["sw_high"].values; swh_prev = df["sw_high_prev"].values
        swl = df["sw_low"].values; swl_prev = df["sw_low_prev"].values
        sigs = []
        for i in range(200, len(df) - 1):
            if np.isnan(a[i]):
                continue
            tol = self.tol * a[i]
            # equal highs: last two swing highs near-equal, swept then rejected
            if (not np.isnan(swh[i]) and not np.isnan(swh_prev[i])
                    and abs(swh[i] - swh_prev[i]) <= tol
                    and h[i] > swh[i] and c[i] < swh[i]):
                risk = max(0.7 * a[i], h[i] - c[i])
                sigs.append(short_sig(i, c[i], risk, 2.0, "eqh_short"))
            elif (not np.isnan(swl[i]) and not np.isnan(swl_prev[i])
                  and abs(swl[i] - swl_prev[i]) <= tol
                  and l[i] < swl[i] and c[i] > swl[i]):
                risk = max(0.7 * a[i], c[i] - l[i])
                sigs.append(long_sig(i, c[i], risk, 2.0, "eql_long"))
        return sigs


@register
class SessionLiquidityGrab(Strategy):
    name = "session_liquidity_grab"
    group = "Liquidity"
    description = ("London/NY open sweeps the Asian-session range extreme then "
                   "reverses — classic session liquidity grab.")

    def generate(self, df):
        c = df["close"].values; h = df["high"].values; l = df["low"].values
        a = df["atr"].values
        sess = df["session"].values
        date = df["date"].values
        # Asian range per day
        asia = df[df["session"] == "ASIA"]
        ah = asia.groupby("date")["high"].max()
        al = asia.groupby("date")["low"].min()
        ah_map = ah.to_dict(); al_map = al.to_dict()
        sigs = []
        for i in range(200, len(df) - 1):
            if np.isnan(a[i]) or sess[i] not in ("LONDON", "NY"):
                continue
            d = date[i]
            if d not in ah_map:
                continue
            hi = ah_map[d]; lo = al_map[d]
            if h[i] > hi and c[i] < hi:
                risk = max(0.7 * a[i], h[i] - c[i])
                sigs.append(short_sig(i, c[i], risk, 2.0, "asia_grab_short"))
            elif l[i] < lo and c[i] > lo:
                risk = max(0.7 * a[i], c[i] - l[i])
                sigs.append(long_sig(i, c[i], risk, 2.0, "asia_grab_long"))
        return sigs
