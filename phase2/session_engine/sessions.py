"""
Session tracking (UTC). Single source of truth for what 'Asian session' and
'London open' mean across validation and the live engine.
"""
from __future__ import annotations
import datetime as dt
import numpy as np
import pandas as pd

from config import SessionConfig
from common.types import Session


def classify_session(ts: dt.datetime, cfg: SessionConfig) -> Session:
    h = ts.hour
    if cfg.asia_start <= h < cfg.asia_end:
        return Session.ASIA
    if cfg.asia_end <= h < cfg.ny_start:
        return Session.LONDON
    if cfg.ny_start <= h < cfg.ny_end:
        return Session.NY
    return Session.LATE


def is_london_open_window(ts: dt.datetime, cfg: SessionConfig) -> bool:
    return cfg.london_open_start <= ts.hour < cfg.london_open_end


def tag_sessions(df: pd.DataFrame, cfg: SessionConfig) -> pd.DataFrame:
    """Vectorised session tagging for batch/validation use."""
    h = df.index.hour
    sess = np.full(len(df), Session.LATE.value, dtype=object)
    sess[(h >= cfg.asia_start) & (h < cfg.asia_end)] = Session.ASIA.value
    sess[(h >= cfg.asia_end) & (h < cfg.ny_start)] = Session.LONDON.value
    sess[(h >= cfg.ny_start) & (h < cfg.ny_end)] = Session.NY.value
    out = df.copy()
    out["session"] = sess
    out["is_london_open"] = (h >= cfg.london_open_start) & (h < cfg.london_open_end)
    out["hour"] = h
    out["date"] = df.index.normalize()
    return out
