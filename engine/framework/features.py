"""
Shared causal feature layer.

Computed ONCE and handed to every strategy so backtests are comparable and
fast. Critically, swing-derived columns respect fractal confirmation lag:
a swing pivot at bar p is only 'known' from bar p+right onwards.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from . import indicators as ind
from . import regime as regime_mod


def _confirmed_swing_levels(df, sh, sl, right):
    """
    Build causal arrays of the last & previous confirmed swing high/low prices,
    plus the bar position of the last confirmed pivots (for structure logic).
    """
    n = len(df)
    h = df["high"].values
    l = df["low"].values
    shv = sh.values
    slv = sl.values

    last_h = np.full(n, np.nan)
    prev_h = np.full(n, np.nan)
    last_l = np.full(n, np.nan)
    prev_l = np.full(n, np.nan)
    last_h_pos = np.full(n, -1, dtype=int)
    last_l_pos = np.full(n, -1, dtype=int)

    cur_h = prev_hi = np.nan
    cur_l = prev_lo = np.nan
    cur_h_pos = cur_l_pos = -1

    # confirmation of a pivot at position p happens at p+right
    for t in range(n):
        p = t - right
        if p >= 0:
            if shv[p]:
                prev_hi = cur_h
                cur_h = h[p]
                cur_h_pos = p
            if slv[p]:
                prev_lo = cur_l
                cur_l = l[p]
                cur_l_pos = p
        last_h[t] = cur_h
        prev_h[t] = prev_hi
        last_l[t] = cur_l
        prev_l[t] = prev_lo
        last_h_pos[t] = cur_h_pos
        last_l_pos[t] = cur_l_pos

    return last_h, prev_h, last_l, prev_l, last_h_pos, last_l_pos


def build(df: pd.DataFrame, swing_left=3, swing_right=3) -> pd.DataFrame:
    out = regime_mod.classify(df)   # adds atr, regime, etc.

    out["ema20"] = ind.ema(out["close"], 20)
    out["ema50"] = ind.ema(out["close"], 50)
    out["ema200"] = ind.ema(out["close"], 200)
    out["rsi14"] = ind.rsi(out["close"], 14)
    out["vwap"] = ind.session_vwap(out)

    # tick-volume normalisation (z-score over trailing day)
    vol = out["volume"].astype(float)
    out["vol_ma"] = vol.rolling(288).mean()
    out["vol_sd"] = vol.rolling(288).std()
    out["vol_z"] = (vol - out["vol_ma"]) / out["vol_sd"].replace(0, np.nan)

    sh, sl = ind.swings(out, swing_left, swing_right)
    out["swing_high"] = sh
    out["swing_low"] = sl
    (last_h, prev_h, last_l, prev_l,
     last_h_pos, last_l_pos) = _confirmed_swing_levels(out, sh, sl, swing_right)
    out["sw_high"] = last_h
    out["sw_high_prev"] = prev_h
    out["sw_low"] = last_l
    out["sw_low_prev"] = prev_l
    out["sw_high_pos"] = last_h_pos
    out["sw_low_pos"] = last_l_pos

    out.attrs["swing_right"] = swing_right
    return out
