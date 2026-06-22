"""
Signal Engine — the canonical Asian-range-breakout decision logic.

`_decide()` is the single pure decision used by BOTH:
  * batch validation (generate_signals over historical bars), and
  * the live engine (evaluate on the latest closed bar).

This guarantees what is validated is exactly what runs live. The engine ONLY
implements the Phase-1 validated edge (Asian range broken at the London open),
with the two approved volume concepts as optional confidence — no rejected
concepts exist anywhere in this module.
"""
from __future__ import annotations
from typing import Optional, List
import datetime as dt
import numpy as np
import pandas as pd

from config import Config
from common.types import Signal, Direction, AsianRange, RangeClass
from volume_engine import volume_state
from asian_range_engine import asian_range_for_day
from .quality import confidence_score


def _decide(*, ts, close, atr_i, atr_med, vol_z,
            arange: Optional[AsianRange], is_lon_open: bool,
            already_fired: bool, spread_usd, hist_winrate,
            cfg: Config, apply_filters: bool):
    """Return (Signal|None, reject_reason|None)."""
    if not is_lon_open:
        return None, "outside_london_open"
    if arange is None:
        return None, "no_asian_range"
    if cfg.breakout.one_signal_per_day and already_fired:
        return None, "already_fired_today"
    if atr_i is None or np.isnan(atr_i) or atr_i <= 0:
        return None, "no_atr"

    # range width filter
    if apply_filters:
        if arange.width_atr < cfg.asian_range.min_width_atr:
            return None, "range_too_narrow"
        if arange.width_atr > cfg.asian_range.max_width_atr:
            return None, "range_too_wide"

    buf = cfg.breakout.min_break_atr * atr_i
    if close > arange.high + buf:
        direction, ref = Direction.BUY, arange.high
    elif close < arange.low - buf:
        direction, ref = Direction.SELL, arange.low
    else:
        return None, "no_breakout"

    break_dist_atr = abs(close - ref) / atr_i
    risk = cfg.risk.atr_stop_mult * atr_i
    rr = cfg.risk.reward_risk
    if direction == Direction.BUY:
        sl, tp = close - risk, close + rr * risk
    else:
        sl, tp = close + risk, close - rr * risk

    vstate = volume_state(vol_z, cfg.volume)
    conf, qreasons = confidence_score(
        break_dist_atr=break_dist_atr, range_class=arange.classification,
        vol_state=vstate, spread_usd=spread_usd, atr_value=atr_i,
        atr_median=atr_med, historical_winrate=hist_winrate, cfg=cfg)

    reasoning = [
        f"Asian range breakout {'UP' if direction == Direction.BUY else 'DOWN'}",
        "London open participation",
    ] + qreasons

    # hard filters
    if apply_filters:
        if spread_usd is not None and spread_usd > cfg.filters.max_spread_usd:
            return None, "spread_abnormal"
        if conf < cfg.filters.min_confidence:
            return None, f"low_confidence({conf})"

    sig = Signal(
        timestamp=ts, direction=direction, entry=round(float(close), 2),
        stop_loss=round(float(sl), 2), take_profit=round(float(tp), 2),
        confidence=conf, regime=arange.classification.value,
        reasoning=reasoning, symbol=cfg.symbol,
        risk_usd=round(float(risk), 2), reward_risk=rr,
        meta={"asian_high": arange.high, "asian_low": arange.low,
              "width_atr": round(arange.width_atr, 2),
              "break_dist_atr": round(break_dist_atr, 2)},
    )
    return sig, None


def evaluate(feat: pd.DataFrame, i: int, asian_ranges: pd.DataFrame, cfg: Config,
             *, already_fired: bool = False, spread_usd=None,
             hist_winrate=None, apply_filters: bool = True):
    """Live/single-bar entry point. Decides on closed bar at position i."""
    ts = feat.index[i]
    arange = asian_range_for_day(asian_ranges, ts.normalize(), cfg.asian_range)
    return _decide(
        ts=ts, close=float(feat["close"].iat[i]), atr_i=float(feat["atr"].iat[i]),
        atr_med=float(feat["atr_med"].iat[i]) if "atr_med" in feat.columns else None,
        vol_z=float(feat["vol_z"].iat[i]) if not pd.isna(feat["vol_z"].iat[i]) else None,
        arange=arange, is_lon_open=bool(feat["is_london_open"].iat[i]),
        already_fired=already_fired, spread_usd=spread_usd,
        hist_winrate=hist_winrate, cfg=cfg, apply_filters=apply_filters)


def generate_signals(feat: pd.DataFrame, asian_ranges: pd.DataFrame, cfg: Config,
                     *, apply_filters: bool = True,
                     spread_series: Optional[pd.Series] = None) -> List[Signal]:
    """Batch generation over history (validation). One signal/day by default."""
    if "atr_med" not in feat.columns:
        feat = feat.copy()
        feat["atr_med"] = feat["atr"].rolling(cfg.volume.lookback * 5,
                                              min_periods=cfg.volume.lookback).median()
    close = feat["close"].values
    atrv = feat["atr"].values
    atrm = feat["atr_med"].values
    volz = feat["vol_z"].values
    is_lon = feat["is_london_open"].values
    dates = feat["date"].values
    idx = feat.index

    # precompute per-day range objects
    day_cache = {}
    out: List[Signal] = []
    fired = set()
    warmup = cfg.asian_range.atr_period + 5
    for i in range(warmup, len(feat)):
        if not is_lon[i]:
            continue
        d = pd.Timestamp(dates[i])
        if cfg.breakout.one_signal_per_day and d in fired:
            continue
        if d not in day_cache:
            day_cache[d] = asian_range_for_day(asian_ranges, d, cfg.asian_range)
        arange = day_cache[d]
        sp = float(spread_series.iloc[i]) if spread_series is not None else None
        sig, _ = _decide(
            ts=idx[i], close=float(close[i]), atr_i=float(atrv[i]),
            atr_med=float(atrm[i]) if not np.isnan(atrm[i]) else None,
            vol_z=float(volz[i]) if not np.isnan(volz[i]) else None,
            arange=arange, is_lon_open=True, already_fired=False,
            spread_usd=sp, hist_winrate=None, cfg=cfg, apply_filters=apply_filters)
        if sig is not None:
            sig.meta["i"] = i
            out.append(sig)
            fired.add(d)
    return out
