"""
Signal Quality Engine — confidence score 0..100.

Components (max points):
  breakout_quality      35   decisiveness of the close beyond the range, and
                             a preference for NORMAL (not already-EXPANDED) ranges
  volume_confirmation   25   approved tick-volume expansion/confirmation
  spread_conditions     15   live spread tightness
  volatility_conditions 15   ATR in a healthy band (not dead, not chaotic)
  historical_similarity 10   prior win-rate of this range-class setup

The score is a transparent, weighted sum; every contribution is returned in
`reasons` so the engine can explain itself.
"""
from __future__ import annotations
from typing import Optional
import numpy as np

from config import Config
from common.types import RangeClass


def _clip(x, lo=0.0, hi=1.0):
    return max(lo, min(hi, x))


def confidence_score(*,
                     break_dist_atr: float,
                     range_class: RangeClass,
                     vol_state: dict,
                     spread_usd: Optional[float],
                     atr_value: float,
                     atr_median: float,
                     historical_winrate: Optional[float],
                     cfg: Config):
    reasons = []
    pts = 0.0

    # --- breakout quality (35) ---
    # Entries sit at the breakout bar's close (near the level), so exact break
    # distance is structurally small; range STRUCTURE (Phase-1's key finding)
    # dominates, with a modest bonus for a decisive break and a penalty for
    # over-extension (chasing).
    bq = 0.55 + 0.45 * _clip(break_dist_atr / 0.5)   # base credit + decisiveness
    if break_dist_atr > 2.0:
        bq *= 0.7                                     # over-extended, chasing
    cls_factor = {RangeClass.NORMAL: 1.0, RangeClass.NARROW: 0.85,
                  RangeClass.EXPANDED: 0.55}[range_class]
    bq *= cls_factor
    pts += 35 * bq
    reasons.append(f"breakout quality {bq:.2f} ({range_class.value} range, "
                   f"{break_dist_atr:.2f} ATR beyond)")

    # --- volume confirmation (25) ---
    if cfg.volume.enabled and vol_state.get("available"):
        if vol_state["expansion"]:
            pts += 25; reasons.append(f"volume EXPANSION (z={vol_state['z']})")
        elif vol_state["confirmation"]:
            pts += 15; reasons.append(f"volume confirmation (z={vol_state['z']})")
        else:
            reasons.append(f"volume neutral (z={vol_state['z']})")
    else:
        pts += 8  # neutral credit when volume unavailable, don't over-penalise
        reasons.append("volume data unavailable (neutral)")

    # --- spread conditions (15) ---
    if spread_usd is None:
        pts += 8; reasons.append("spread unknown (neutral)")
    else:
        sp = _clip(1 - (spread_usd - 0.15) / (cfg.filters.max_spread_usd - 0.15))
        pts += 15 * sp
        reasons.append(f"spread ${spread_usd:.2f} (score {sp:.2f})")

    # --- volatility conditions (15) ---
    if atr_median and atr_median > 0:
        ratio = atr_value / atr_median
        # healthy band 0.7..1.6; dead or chaotic penalised
        if 0.7 <= ratio <= 1.6:
            vfac = 1.0
        elif ratio < 0.7:
            vfac = _clip(ratio / 0.7)
        else:
            vfac = _clip(1 - (ratio - 1.6) / 1.4)
        pts += 15 * vfac
        reasons.append(f"volatility ratio {ratio:.2f} (score {vfac:.2f})")
    else:
        pts += 8

    # --- historical similarity (10) ---
    if historical_winrate is not None:
        hf = _clip((historical_winrate - 0.35) / 0.25)   # 0.35->0, 0.60->1
        pts += 10 * hf
        reasons.append(f"historical win-rate {historical_winrate:.0%} (score {hf:.2f})")
    else:
        pts += 5

    return int(round(_clip(pts, 0, 100))), reasons
