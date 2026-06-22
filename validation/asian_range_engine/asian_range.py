"""
Asian-session range analyzer.

Computes, per trading day: Asian high/low, range width, width in ATR units,
compression/expansion classification, and the ATR at the London open. These
feed the breakout decision and the quality score.
"""
from __future__ import annotations
import datetime as dt
import numpy as np
import pandas as pd

from config import AsianRangeConfig, SessionConfig
from common.indicators import atr
from common.types import AsianRange, RangeClass


def classify_width(width_atr: float, cfg: AsianRangeConfig) -> RangeClass:
    if width_atr < cfg.narrow_max_atr:
        return RangeClass.NARROW
    if width_atr > cfg.expanded_min_atr:
        return RangeClass.EXPANDED
    return RangeClass.NORMAL


def compute_asian_ranges(df: pd.DataFrame,
                         arc: AsianRangeConfig,
                         sc: SessionConfig) -> pd.DataFrame:
    """
    Batch: returns a DataFrame indexed by date with the Asian range stats.
    `df` must have a UTC DatetimeIndex and OHLC columns.
    ATR at open = ATR(period) measured at the last Asian bar (causal).
    """
    a = atr(df, arc.atr_period)
    h = df.index.hour
    asia_mask = (h >= sc.asia_start) & (h < sc.asia_end)
    asia = df[asia_mask].copy()
    asia["date"] = asia.index.normalize()
    grp = asia.groupby("date")
    rng = pd.DataFrame({
        "high": grp["high"].max(),
        "low": grp["low"].min(),
    })
    rng["width"] = rng["high"] - rng["low"]
    # ATR at the final Asian bar of each day (causal proxy for 'ATR at open')
    a_asia = a[asia_mask]
    atr_last = a_asia.groupby(asia.index.normalize()).last()
    rng["atr_at_open"] = atr_last
    rng["width_atr"] = rng["width"] / rng["atr_at_open"].replace(0, np.nan)
    rng["classification"] = rng["width_atr"].apply(
        lambda w: classify_width(w, arc).value if pd.notna(w) else None)
    return rng


def asian_range_for_day(rng_df: pd.DataFrame, day, arc: AsianRangeConfig) -> AsianRange | None:
    """Lookup helper returning a typed AsianRange for a given day (or None)."""
    key = pd.Timestamp(day).normalize()
    if key not in rng_df.index:
        return None
    r = rng_df.loc[key]
    if pd.isna(r["width_atr"]):
        return None
    return AsianRange(
        date=key.date(), high=float(r["high"]), low=float(r["low"]),
        width=float(r["width"]), width_atr=float(r["width_atr"]),
        classification=RangeClass(r["classification"]),
        atr_at_open=float(r["atr_at_open"]),
    )
