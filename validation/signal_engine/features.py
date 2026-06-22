"""
Feature preparation for the signal engine. Combines the session, ATR and
volume layers into one frame plus the per-day Asian-range table. Used
identically by validation (batch) and the live observer (rolling tail).
"""
from __future__ import annotations
import pandas as pd

from config import Config
from common.indicators import atr
from session_engine import tag_sessions
from volume_engine import add_volume_features
from asian_range_engine import compute_asian_ranges


def prepare(df: pd.DataFrame, cfg: Config):
    """
    df: UTC-indexed OHLCV (volume may be synthetic; the core edge is price-based).
    Returns (feat, asian_ranges).
    """
    feat = tag_sessions(df, cfg.session)
    feat["atr"] = atr(feat, cfg.asian_range.atr_period)
    feat = add_volume_features(feat, cfg.volume)
    asian_ranges = compute_asian_ranges(feat, cfg.asian_range, cfg.session)
    return feat, asian_ranges
