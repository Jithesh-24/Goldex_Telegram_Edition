"""
Volume confluence engine — APPROVED concepts only.

Phase 1 approved exactly two volume concepts as optional *confirmation*
(never as standalone trade generators):
  * Tick Volume Expansion   (z-score > expansion_z)
  * Tick Volume Confirmation (z-score > confirmation_z)

This module never generates a trade; it only raises/lowers confidence.
"""
from __future__ import annotations
import numpy as np
import pandas as pd

from config import VolumeConfig
from common.indicators import zscore


def add_volume_features(df: pd.DataFrame, cfg: VolumeConfig) -> pd.DataFrame:
    out = df.copy()
    out["vol_z"] = zscore(out["volume"].astype(float), cfg.lookback)
    return out


def volume_state(vol_z: float, cfg: VolumeConfig) -> dict:
    """Classify the current bar's volume into approved confluence flags."""
    if vol_z is None or (isinstance(vol_z, float) and np.isnan(vol_z)):
        return {"expansion": False, "confirmation": False, "z": None, "available": False}
    return {
        "expansion": bool(vol_z >= cfg.expansion_z),
        "confirmation": bool(vol_z >= cfg.confirmation_z),
        "z": round(float(vol_z), 2),
        "available": True,
    }
