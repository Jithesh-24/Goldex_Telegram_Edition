"""
Opening Range strategies: ORB (London & NY) and ORB failure (fade).

The opening range is the first 30 minutes (6 M5 bars) after a session open.
"""
from __future__ import annotations
import numpy as np
import pandas as pd
from framework.base import Strategy
from framework.registry import register
from ._helpers import long_sig, short_sig

OPENS = {"LONDON": 7, "NY": 12}   # UTC open hours
OR_BARS = 6                       # 30 minutes of M5


def _opening_ranges(df, open_hour):
    """Per-day opening range high/low for the 30 min after open_hour."""
    hour = df["hour"].values
    minute = df.index.minute
    mask = (df["hour"] == open_hour) & (df.index.minute < 30)
    sub = df[mask]
    orh = sub.groupby("date")["high"].max().to_dict()
    orl = sub.groupby("date")["low"].min().to_dict()
    return orh, orl


class _ORBBase(Strategy):
    group = "Opening Range"
    open_hour = 7

    def _levels(self, df):
        return _opening_ranges(df, self.open_hour)

    def _after_open(self, df):
        # bars strictly after the OR window, same day, within ~4h
        h = df["hour"].values
        return (h >= self.open_hour) & (h < self.open_hour + 4)


@register
class ORBLondon(_ORBBase):
    name = "orb_london"
    open_hour = 7
    description = "London opening-range breakout (first 30m range, 07:00 UTC)."

    def generate(self, df):
        c = df["close"].values; a = df["atr"].values
        date = df["date"].values; minute = df.index.minute.values
        hour = df["hour"].values
        orh, orl = self._levels(df)
        win = self._after_open(df)
        sigs = []; fired = set()
        for i in range(300, len(df) - 1):
            if np.isnan(a[i]) or not win[i]:
                continue
            d = date[i]
            if d not in orh or d in fired:
                continue
            # only after OR window completes
            if hour[i] == self.open_hour and minute[i] < 30:
                continue
            if c[i] > orh[d]:
                fired.add(d)
                sigs.append(long_sig(i, c[i], 1.0 * a[i], 2.0, "orb_lon_long"))
            elif c[i] < orl[d]:
                fired.add(d)
                sigs.append(short_sig(i, c[i], 1.0 * a[i], 2.0, "orb_lon_short"))
        return sigs


@register
class ORBNewYork(_ORBBase):
    name = "orb_newyork"
    open_hour = 12
    description = "New York opening-range breakout (first 30m range, 12:00 UTC)."

    def generate(self, df):
        c = df["close"].values; a = df["atr"].values
        date = df["date"].values; minute = df.index.minute.values
        hour = df["hour"].values
        orh, orl = self._levels(df)
        win = self._after_open(df)
        sigs = []; fired = set()
        for i in range(300, len(df) - 1):
            if np.isnan(a[i]) or not win[i]:
                continue
            d = date[i]
            if d not in orh or d in fired:
                continue
            if hour[i] == self.open_hour and minute[i] < 30:
                continue
            if c[i] > orh[d]:
                fired.add(d)
                sigs.append(long_sig(i, c[i], 1.0 * a[i], 2.0, "orb_ny_long"))
            elif c[i] < orl[d]:
                fired.add(d)
                sigs.append(short_sig(i, c[i], 1.0 * a[i], 2.0, "orb_ny_short"))
        return sigs


@register
class ORBFailure(_ORBBase):
    name = "orb_failure"
    open_hour = 7
    description = ("Opening-range failure: London breakout that reverses back "
                   "into the range — fade the failed breakout.")

    def generate(self, df):
        c = df["close"].values; a = df["atr"].values
        date = df["date"].values; hour = df["hour"].values
        minute = df.index.minute.values
        orh, orl = self._levels(df)
        win = self._after_open(df)
        sigs = []; fired = set()
        broke = {}  # date -> 'up'/'down'
        for i in range(300, len(df) - 1):
            if np.isnan(a[i]) or not win[i]:
                continue
            d = date[i]
            if d not in orh:
                continue
            if hour[i] == self.open_hour and minute[i] < 30:
                continue
            # track first breakout
            if d not in broke:
                if c[i] > orh[d]:
                    broke[d] = "up"; continue
                if c[i] < orl[d]:
                    broke[d] = "down"; continue
            else:
                if d in fired:
                    continue
                if broke[d] == "up" and c[i] < orh[d]:
                    fired.add(d)
                    sigs.append(short_sig(i, c[i], 1.0 * a[i], 1.5, "orb_fail_short"))
                elif broke[d] == "down" and c[i] > orl[d]:
                    fired.add(d)
                    sigs.append(long_sig(i, c[i], 1.0 * a[i], 1.5, "orb_fail_long"))
        return sigs
