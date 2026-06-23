"""
Edge table — measured conviction map for aggressive-WITH-edge sizing.

Built from a walk-forward backtest (2026-06-24, ~38k trades, trailing exit) that
graded every (setup x regime) bucket and kept ONLY those positive in BOTH
out-of-sample halves with enough trades (robust=True). Each robust bucket gets a
conviction multiplier by expectancy tier; everything else is unproven.

How it's used: the risk engine multiplies the per-trade $ budget by this
conviction. So capital concentrates on the measured, walk-forward-validated edges
(bet ~3x on the +0.13R buckets) and avoids the rest. In `edge_only` mode an
unproven (setup x regime) returns 0.0 and the trade is SKIPPED — trade only what
is measured.

Regenerate with scratchpad/edge_table.py when the live p-table grows; do NOT
hand-tune — the walk-forward split is what keeps this honest (it already killed
several in-sample mirages).

    conviction tiers:  +0.12R+ -> 3x   +0.08-0.12 -> 2x   +0.04-0.08 -> 1x
                       +0.02-0.04 -> 0.5x   (else / not robust -> 0 skip)
"""
from __future__ import annotations

# (setup, regime) -> conviction multiplier. Robust (OOS-positive) buckets only.
CONVICTION = {
    # --- 3x: strongest, walk-forward-proven --------------------------------
    ("momentum_exhaustion_fade", "RANGING"): 3.0,
    ("vwap_volume_continuation", "TRENDING_UP"): 3.0,
    ("vwap_rejection_scalp", "RANGING_COMPRESSED"): 3.0,
    ("trend_pullback", "RANGING_COMPRESSED"): 3.0,
    ("trend_pullback", "RANGING"): 3.0,
    ("ema20_reclaim_scalp", "RANGING"): 3.0,
    ("ema20_reclaim_scalp", "RANGING_COMPRESSED"): 3.0,
    ("bos_continuation", "TRENDING_UP"): 3.0,
    ("orb_failure", "RANGING_COMPRESSED"): 3.0,
    ("tick_volume_confirmation", "TRENDING_UP"): 3.0,
    ("asian_range_breakout", "TRENDING_UP"): 3.0,
    ("asian_range_breakout", "RANGING_COMPRESSED"): 3.0,
    ("tick_volume_confirmation", "RANGING_VOLATILE"): 3.0,
    ("tick_volume_confirmation", "RANGING"): 3.0,
    ("round_number_reversal", "TRENDING_DOWN"): 3.0,
    ("trend_pullback", "TRENDING_UP"): 3.0,
    ("ema20_reclaim_scalp", "TRENDING_UP"): 3.0,
    ("fair_value_gap", "RANGING_COMPRESSED"): 3.0,
    ("fair_value_gap", "TRENDING_DOWN"): 3.0,
    # --- 2x: solid ---------------------------------------------------------
    ("fair_value_gap", "TRENDING_UP"): 2.0,
    ("bos_continuation", "RANGING"): 2.0,
    ("trend_pullback", "TRENDING_DOWN"): 2.0,
    ("ema20_reclaim_scalp", "TRENDING_DOWN"): 2.0,
    ("fair_value_gap", "RANGING"): 2.0,
    # --- 1x: marginal but OOS-positive ------------------------------------
    ("trend_pullback", "RANGING_VOLATILE"): 1.0,
    ("deep_pullback_recovery", "TRENDING_DOWN"): 1.0,
    ("asian_range_breakout", "TRENDING_DOWN"): 1.0,
    ("vwap_reversion", "RANGING_VOLATILE"): 1.0,
    ("bos_continuation", "TRENDING_DOWN"): 1.0,
    ("vwap_reversion", "RANGING_COMPRESSED"): 1.0,
}


def conviction(setup: str, regime: str, default: float = 0.0) -> float:
    """Conviction multiplier for a (setup, regime). Unproven buckets return
    `default` — 0.0 in edge_only mode (skip), or 1.0 to allow at base risk."""
    return CONVICTION.get((str(setup), str(regime).upper()), default)


def is_proven(setup: str, regime: str) -> bool:
    return (str(setup), str(regime).upper()) in CONVICTION


def summary() -> dict:
    """Counts by tier, for logging/inspection."""
    from collections import Counter
    c = Counter(CONVICTION.values())
    return {"buckets": len(CONVICTION), "press_3x": c.get(3.0, 0),
            "solid_2x": c.get(2.0, 0), "base_1x": c.get(1.0, 0)}
