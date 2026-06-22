"""
Institutional-concept strategies: Fair Value Gaps, Order Block retests,
Imbalance repricing.
"""
from __future__ import annotations
import numpy as np
from framework.base import Strategy
from framework.registry import register
from ._helpers import long_sig, short_sig


@register
class FairValueGap(Strategy):
    name = "fair_value_gap"
    group = "Institutional"
    description = ("Fair Value Gap (3-candle imbalance). A bullish FVG forms "
                   "when low[i] > high[i-2]; we arm it and go long when price "
                   "later retraces into the gap and holds, in trend direction.")

    def __init__(self, max_age=24, **p):
        super().__init__(**p); self.max_age = max_age

    def generate(self, df):
        h = df["high"].values; l = df["low"].values; c = df["close"].values
        a = df["atr"].values
        e50 = df["ema50"].values; e200 = df["ema200"].values
        n = len(df)
        sigs = []
        # gap registries: list of (top, bottom, expiry_index)
        bull = []  # price retraces DOWN into [bottom, top]
        bear = []
        for i in range(200, n - 1):
            if np.isnan(a[i]):
                continue
            # detect FVG using bars i-2..i (all known at i)
            if l[i] > h[i - 2]:
                bull.append((l[i], h[i - 2], i + self.max_age))   # top=l[i], bottom=h[i-2]
            if h[i] < l[i - 2]:
                bear.append((l[i - 2], h[i], i + self.max_age))   # top=l[i-2], bottom=h[i]
            # expire
            bull = [g for g in bull if g[2] >= i]
            bear = [g for g in bear if g[2] >= i]
            # entry: price dips into a bull gap and closes above its bottom, uptrend
            if e50[i] > e200[i]:
                for top, bot, _ in bull:
                    if l[i] <= top and c[i] >= bot and c[i] > l[i]:
                        sigs.append(long_sig(i, c[i], max(0.8 * a[i], c[i] - bot),
                                             2.0, "fvg_long"))
                        bull = []  # consume
                        break
            if e50[i] < e200[i]:
                for top, bot, _ in bear:
                    if h[i] >= bot and c[i] <= top and c[i] < h[i]:
                        sigs.append(short_sig(i, c[i], max(0.8 * a[i], top - c[i]),
                                              2.0, "fvg_short"))
                        bear = []
                        break
        return sigs


@register
class OrderBlockRetest(Strategy):
    name = "order_block_retest"
    group = "Institutional"
    description = ("Order Block: the last opposite-colour candle before a strong "
                   "displacement leg. Arm that candle's zone; trade its retest "
                   "in the displacement direction.")

    def __init__(self, max_age=36, **p):
        super().__init__(**p); self.max_age = max_age

    def generate(self, df):
        o = df["open"].values; c = df["close"].values
        h = df["high"].values; l = df["low"].values; a = df["atr"].values
        n = len(df)
        sigs = []
        bull_ob = []  # (top, bottom, expiry)
        bear_ob = []
        for i in range(200, n - 1):
            if np.isnan(a[i]) or a[i] == 0:
                continue
            disp = (h[i] - l[i]) / a[i]
            # bullish displacement up: prior down candle = bullish OB
            if disp >= 1.8 and c[i] > o[i] and c[i - 1] < o[i - 1]:
                bull_ob.append((h[i - 1], l[i - 1], i + self.max_age))
            if disp >= 1.8 and c[i] < o[i] and c[i - 1] > o[i - 1]:
                bear_ob.append((h[i - 1], l[i - 1], i + self.max_age))
            bull_ob = [g for g in bull_ob if g[2] >= i]
            bear_ob = [g for g in bear_ob if g[2] >= i]
            for top, bot, _ in bull_ob:
                if l[i] <= top and c[i] >= bot:
                    sigs.append(long_sig(i, c[i], max(0.8 * a[i], c[i] - bot),
                                         2.0, "ob_long"))
                    bull_ob = []
                    break
            for top, bot, _ in bear_ob:
                if h[i] >= bot and c[i] <= top:
                    sigs.append(short_sig(i, c[i], max(0.8 * a[i], top - c[i]),
                                          2.0, "ob_short"))
                    bear_ob = []
                    break
        return sigs


@register
class ImbalanceRepricing(Strategy):
    name = "imbalance_repricing"
    group = "Institutional"
    description = ("Large single-bar imbalance (gap-like displacement > 2.5 "
                   "ATR) tends to reprice/continue once the next bar confirms "
                   "direction — momentum continuation of the imbalance.")

    def generate(self, df):
        o = df["open"].values; c = df["close"].values
        h = df["high"].values; l = df["low"].values; a = df["atr"].values
        sigs = []
        for i in range(200, len(df) - 1):
            if np.isnan(a[i]) or a[i] == 0:
                continue
            disp = (h[i] - l[i]) / a[i]
            if disp < 2.5:
                continue
            if c[i] > o[i] and c[i] > c[i - 1]:
                sigs.append(long_sig(i, c[i], 1.2 * a[i], 1.8, "imb_long"))
            elif c[i] < o[i] and c[i] < c[i - 1]:
                sigs.append(short_sig(i, c[i], 1.2 * a[i], 1.8, "imb_short"))
        return sigs
