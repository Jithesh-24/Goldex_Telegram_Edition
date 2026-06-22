"""
Session-behaviour strategies: Asian range breakout, London open momentum,
London continuation, NY open momentum, NY reversal.
"""
from __future__ import annotations
import numpy as np
from framework.base import Strategy
from framework.registry import register
from ._helpers import long_sig, short_sig


class _SessionBase(Strategy):
    group = "Session Behaviour"

    def _asia_levels(self, df):
        asia = df[df["session"] == "ASIA"]
        ah = asia.groupby("date")["high"].max().to_dict()
        al = asia.groupby("date")["low"].min().to_dict()
        return ah, al


@register
class AsianRangeBreakout(_SessionBase):
    name = "asian_range_breakout"
    description = ("Breakout of the Asian range during London — the canonical "
                   "session expansion play.")

    def generate(self, df):
        c = df["close"].values; a = df["atr"].values
        sess = df["session"].values; date = df["date"].values
        is_lon = df["is_london_open"].values
        ah, al = self._asia_levels(df)
        sigs = []
        fired = set()
        for i in range(200, len(df) - 1):
            if np.isnan(a[i]) or not is_lon[i]:
                continue
            d = date[i]
            if d not in ah or d in fired:
                continue
            hi, lo = ah[d], al[d]
            if c[i] > hi:
                fired.add(d)
                sigs.append(long_sig(i, c[i], 1.0 * a[i], 2.0, "asia_brk_long"))
            elif c[i] < lo:
                fired.add(d)
                sigs.append(short_sig(i, c[i], 1.0 * a[i], 2.0, "asia_brk_short"))
        return sigs


@register
class LondonOpenMomentum(_SessionBase):
    name = "london_open_momentum"
    description = ("First strong displacement candle after the London open "
                   "(07:00-09:00 UTC) — trade the momentum.")

    def generate(self, df):
        o = df["open"].values; c = df["close"].values
        h = df["high"].values; l = df["low"].values; a = df["atr"].values
        is_lon = df["is_london_open"].values
        date = df["date"].values
        sigs = []; fired = set()
        for i in range(200, len(df) - 1):
            if np.isnan(a[i]) or a[i] == 0 or not is_lon[i]:
                continue
            d = date[i]
            if d in fired:
                continue
            disp = (h[i] - l[i]) / a[i]
            if disp >= 1.3 and c[i] > o[i]:
                fired.add(d)
                sigs.append(long_sig(i, c[i], 1.2 * a[i], 1.5, "lon_mom_long"))
            elif disp >= 1.3 and c[i] < o[i]:
                fired.add(d)
                sigs.append(short_sig(i, c[i], 1.2 * a[i], 1.5, "lon_mom_short"))
        return sigs


@register
class NYOpenMomentum(_SessionBase):
    name = "ny_open_momentum"
    description = ("First strong displacement candle after the NY open "
                   "(12:00-15:00 UTC).")

    def generate(self, df):
        o = df["open"].values; c = df["close"].values
        h = df["high"].values; l = df["low"].values; a = df["atr"].values
        is_ny = df["is_ny_open"].values; date = df["date"].values
        sigs = []; fired = set()
        for i in range(200, len(df) - 1):
            if np.isnan(a[i]) or a[i] == 0 or not is_ny[i]:
                continue
            d = date[i]
            if d in fired:
                continue
            disp = (h[i] - l[i]) / a[i]
            if disp >= 1.3 and c[i] > o[i]:
                fired.add(d)
                sigs.append(long_sig(i, c[i], 1.2 * a[i], 1.5, "ny_mom_long"))
            elif disp >= 1.3 and c[i] < o[i]:
                fired.add(d)
                sigs.append(short_sig(i, c[i], 1.2 * a[i], 1.5, "ny_mom_short"))
        return sigs


@register
class NYReversal(_SessionBase):
    name = "ny_reversal"
    description = ("NY reversal: by NY afternoon the London move is often "
                   "faded. If price is stretched >1.5 ATR from VWAP into NY, "
                   "fade back to VWAP.")

    def generate(self, df):
        c = df["close"].values; a = df["atr"].values
        vwap = df["vwap"].values; sess = df["session"].values
        hour = df["hour"].values
        sigs = []
        for i in range(200, len(df) - 1):
            if np.isnan(a[i]) or np.isnan(vwap[i]) or sess[i] != "NY":
                continue
            if hour[i] < 14:   # only NY afternoon
                continue
            dev = (c[i] - vwap[i]) / a[i]
            if dev > 1.5:
                sigs.append(short_sig(i, c[i], 1.0 * a[i], 1.5, "ny_rev_short"))
            elif dev < -1.5:
                sigs.append(long_sig(i, c[i], 1.0 * a[i], 1.5, "ny_rev_long"))
        return sigs
