"""
Market regime classification for XAUUSD.

Each bar is labelled with:
  * trend_state : TRENDING_UP / TRENDING_DOWN / RANGING
  * vol_state   : COMPRESSING / NORMAL / EXPANDING
  * regime      : a combined, mutually-exclusive label used in reports

All features are causal (computed from data up to bar t).
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from . import indicators as ind


def classify(df: pd.DataFrame,
             trend_n: int = 50,
             vol_n: int = 14,
             vol_lookback: int = 288 * 5,   # ~5 trading days of M5
             slope_thresh: float = 0.04) -> pd.DataFrame:
    """
    Returns a copy of df with regime columns added.

    trend: rolling-regression slope of close over `trend_n` bars, normalised
    by ATR. |norm_slope| below slope_thresh => RANGING.

    vol: ATR percentile over `vol_lookback`. <0.33 COMPRESSING, >0.66 EXPANDING.
    """
    out = df.copy()
    a = ind.atr(out, vol_n)
    slope = ind.rolling_slope(out["close"], trend_n)
    norm_slope = slope / a.replace(0, np.nan)

    trend = np.where(norm_slope > slope_thresh, "TRENDING_UP",
             np.where(norm_slope < -slope_thresh, "TRENDING_DOWN", "RANGING"))

    vp = ind.rolling_percentile(a, vol_lookback)
    vol = np.where(vp < 0.33, "COMPRESSING",
           np.where(vp > 0.66, "EXPANDING", "NORMAL"))

    out["atr"] = a
    out["norm_slope"] = norm_slope
    out["atr_pct"] = vp
    out["trend_state"] = trend
    out["vol_state"] = vol

    # Combined regime: trend dominates; volatility refines RANGING.
    regime = np.array(trend, dtype=object)
    rng = regime == "RANGING"
    regime[rng & (vol == "COMPRESSING")] = "RANGING_COMPRESSED"
    regime[rng & (vol == "EXPANDING")] = "RANGING_VOLATILE"
    out["regime"] = regime
    return out


def regime_summary(df: pd.DataFrame) -> pd.DataFrame:
    """Distribution of regimes (share of bars) for Report 1."""
    vc = df["regime"].value_counts(normalize=True).round(4)
    return vc.rename("share_of_bars").to_frame()
