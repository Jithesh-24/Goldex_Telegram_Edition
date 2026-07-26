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

# NEW: (setup, regime, symbol_key) → conviction
# Falls back to (setup, regime) if no symbol-specific entry.
# symbol_key can be timeframe-specific (e.g. "gold_m5") or generic (e.g. "gold").
CONVICTION_SYMBOL = {
    # === GOLD (H4 & M5 Robust Edges) ===
    ("tick_volume_expansion", "TRENDING_UP", "gold_h4"):       3.0,
    ("tick_volume_expansion", "TRENDING_UP", "gold"):          3.0,
    ("bos_continuation", "TRENDING_UP", "gold_h4"):            3.0,
    ("bos_continuation", "TRENDING_UP", "gold"):               3.0,
    ("london_open_momentum", "TRENDING_UP", "gold_h4"):        2.0,
    ("trend_pullback", "TRENDING_UP", "gold_h4"):              2.0,
    ("asian_range_breakout", "TRENDING_UP", "gold_m5"):        1.0,
    ("asian_range_breakout", "TRENDING_UP", "gold_h4"):        1.0,
    ("asian_range_breakout", "TRENDING_UP", "gold"):           1.0,
    ("tick_volume_confirmation", "TRENDING_UP", "gold_h4"):    1.0,
    ("ema20_reclaim_scalp", "TRENDING_UP", "gold_h4"):          1.0,
    ("mss_momentum", "TRENDING_UP", "gold_h4"):                1.0,
    ("fair_value_gap", "TRENDING_DOWN", "gold_h4"):            1.0,
    ("vwap_volume_continuation", "TRENDING_UP", "gold_m5"):    1.0,
    ("vwap_continuation", "TRENDING_UP", "gold_h4"):           1.0,

    # === EURUSD (H4 Robust Edges) ===
    ("deep_pullback_recovery", "TRENDING_DOWN", "eurusd_h4"):  3.0,
    ("deep_pullback_recovery", "TRENDING_DOWN", "eurusd"):     3.0,
    ("bos_continuation", "TRENDING_UP", "eurusd_h4"):          2.0,
    ("bos_continuation", "TRENDING_UP", "eurusd"):             2.0,
    ("order_block_retest", "TRENDING_UP", "eurusd_h4"):        2.0,
    ("volatility_breakout", "TRENDING_UP", "eurusd_h4"):       1.0,

    # === GBPJPY (H4 & H1 Robust Edges) ===
    ("rsi_pullback_trend", "TRENDING_UP", "gbpjpy_h4"):        3.0,
    ("rsi_pullback_trend", "TRENDING_UP", "gbpjpy"):           3.0,
    ("swing_failure", "TRENDING_UP", "gbpjpy_h4"):             2.0,
    ("round_number_reversal", "TRENDING_DOWN", "gbpjpy_h1"):   1.0,
    ("imbalance_repricing", "TRENDING_UP", "gbpjpy_h1"):       1.0,
    ("failed_breakout", "TRENDING_UP", "gbpjpy_h4"):           0.5,
    ("ny_reversal", "TRENDING_DOWN", "gbpjpy_h1"):             0.5,

    # === USDJPY (H4 Robust Edges) ===
    ("deep_pullback_recovery", "TRENDING_DOWN", "usdjpy_h4"):  3.0,
    ("deep_pullback_recovery", "TRENDING_DOWN", "usdjpy"):     3.0,
    ("london_open_momentum", "TRENDING_UP", "usdjpy_h4"):      1.0,
    ("asian_range_breakout", "TRENDING_UP", "usdjpy_h4"):      1.0,

    # === EURJPY (H4 Robust Edges) ===
    ("rsi_pullback_trend", "TRENDING_UP", "eurjpy_h4"):        3.0,
    ("rsi_pullback_trend", "TRENDING_UP", "eurjpy"):           3.0,
    ("fair_value_gap", "TRENDING_DOWN", "eurjpy_h4"):          1.0,

    # === DOW (H4 & H1 Robust Edges) ===
    ("deep_pullback_recovery", "TRENDING_DOWN", "dow_h4"):     3.0,
    ("deep_pullback_recovery", "TRENDING_DOWN", "dow"):        3.0,
    ("tick_volume_expansion", "TRENDING_UP", "dow_h1"):        2.0,
    ("failed_breakout", "TRENDING_UP", "dow_h4"):              2.0,
    ("rsi_pullback_trend", "TRENDING_UP", "dow_h4"):           1.0,
    ("ny_reversal", "TRENDING_UP", "dow_h4"):                  1.0,

    # === NAS100 (H4 & H1 Robust Edges) ===
    ("london_open_momentum", "TRENDING_UP", "nas100_h4"):      3.0,
    ("london_open_momentum", "TRENDING_UP", "nas100"):         3.0,
    ("london_open_momentum", "TRENDING_UP", "nas100_h1"):      1.0,
    ("compression_expansion", "TRENDING_UP", "nas100_h1"):     1.0,
    ("deep_pullback_recovery", "TRENDING_DOWN", "nas100_h1"):  1.0,
    ("asian_range_breakout", "TRENDING_UP", "nas100_h1"):      1.0,
    ("tick_volume_confirmation", "TRENDING_UP", "nas100_h4"):  1.0,

    # === USDCAD (H4 Robust Edges) ===
    ("fair_value_gap", "TRENDING_DOWN", "usdcad_h4"):          2.0,
    ("fair_value_gap", "TRENDING_DOWN", "usdcad"):             2.0,
    ("bos_continuation", "TRENDING_UP", "usdcad_h4"):          2.0,
    ("imbalance_repricing", "TRENDING_UP", "usdcad_h4"):       2.0,
    ("london_open_momentum", "TRENDING_UP", "usdcad_h4"):      1.0,
    ("ema20_reclaim_scalp", "TRENDING_UP", "usdcad_h4"):        1.0,
    ("trend_pullback", "TRENDING_UP", "usdcad_h4"):            1.0,

    # === AUDUSD (H4 Robust Edges) ===
    ("range_reversal", "TRENDING_UP", "audusd_h4"):            1.0,
    ("range_reversal", "TRENDING_UP", "audusd"):               1.0,
    ("volatility_breakout", "TRENDING_UP", "audusd_h4"):       1.0,

    # === DAX (M15 & M5 & H4 Robust Edges) ===
    ("orb_failure", "TRENDING_UP", "dax_m15"):                 1.0,
    ("orb_failure", "TRENDING_UP", "dax"):                     1.0,
    ("ny_open_momentum", "TRENDING_UP", "dax_m15"):            1.0,
    ("ny_open_momentum", "TRENDING_UP", "dax_m5"):             0.5,
    ("failed_breakout", "TRENDING_UP", "dax_h4"):              0.5,

    # === SP500 (H1 Robust Edges) ===
    ("ema20_reclaim_scalp", "TRENDING_UP", "sp500_h1"):        0.5,
    ("ema20_reclaim_scalp", "TRENDING_UP", "sp500"):           0.5,
    ("bos_continuation", "TRENDING_UP", "sp500_h1"):           0.5,
}

# === GOLD walk-forward regime edges ========================================
# Auto-generated from a 90,000-bar (15-month) gold M5 walk-forward (resampled
# to M15/M30/H1), 50/50 in/out-of-sample, after metals spread+slippage cost.
# Only (setup, regime, gold_TF) buckets with a POSITIVE out-of-sample
# expectancy are listed; conviction tiers track the measured expectancy_R.
# Everything NOT listed is skipped in edge_only mode — i.e. gold is traded ONLY
# in the regimes where each setup actually made money. Regenerate via
# scratchpad gold_sweep.py. (Comment = measured expectancy_R.)
CONVICTION_GOLD = {
    ("london_open_momentum", "TRENDING_UP", "gold_m15"): 2.0,           # +0.217R
    ("london_open_momentum", "RANGING_COMPRESSED", "gold_m15"): 1.6,    # +0.182R
    ("london_open_momentum", "TRENDING_DOWN", "gold_m15"): 1.6,         # +0.169R
    ("london_open_momentum", "RANGING", "gold_m15"): 1.2,               # +0.110R
    ("orb_london", "TRENDING_DOWN", "gold_m15"): 1.2,                   # +0.108R
    ("orb_london", "TRENDING_UP", "gold_m15"): 1.2,                     # +0.099R
    ("tick_volume_confirmation", "RANGING_COMPRESSED", "gold_m15"): 2.5,# +0.341R
    ("tick_volume_confirmation", "RANGING_VOLATILE", "gold_m15"): 1.2,  # +0.113R
    ("tick_volume_confirmation", "TRENDING_DOWN", "gold_m15"): 1.2,     # +0.081R
    ("vwap_volume_continuation", "TRENDING_UP", "gold_m15"): 1.2,       # +0.084R
    ("bos_continuation", "RANGING_VOLATILE", "gold_m30"): 1.6,          # +0.180R
    ("bos_continuation", "RANGING_COMPRESSED", "gold_m30"): 1.6,        # +0.165R
    ("bos_continuation", "TRENDING_UP", "gold_m30"): 1.6,              # +0.161R
    ("ema20_reclaim_scalp", "RANGING", "gold_m30"): 1.6,               # +0.175R
    ("ema20_reclaim_scalp", "TRENDING_UP", "gold_m30"): 1.6,           # +0.166R
    ("ema20_reclaim_scalp", "TRENDING_DOWN", "gold_m30"): 1.2,         # +0.066R
    ("tick_volume_confirmation", "RANGING_COMPRESSED", "gold_m30"): 3.0,# +0.451R
    ("tick_volume_confirmation", "TRENDING_UP", "gold_m30"): 1.6,       # +0.135R
    ("bos_continuation", "RANGING_VOLATILE", "gold_h1"): 3.0,           # +0.556R
    ("bos_continuation", "RANGING_COMPRESSED", "gold_h1"): 3.0,         # +0.497R
    ("bos_continuation", "TRENDING_UP", "gold_h1"): 2.5,              # +0.332R
    ("bos_continuation", "RANGING", "gold_h1"): 2.0,                  # +0.250R
    ("mss_momentum", "RANGING_COMPRESSED", "gold_h1"): 3.0,            # +0.626R
    ("mss_momentum", "TRENDING_DOWN", "gold_h1"): 2.0,                # +0.204R
    ("mss_momentum", "RANGING_VOLATILE", "gold_h1"): 2.0,             # +0.201R
    ("mss_momentum", "RANGING", "gold_h1"): 1.6,                      # +0.158R
    ("rsi_pullback_trend", "TRENDING_UP", "gold_h1"): 2.0,            # +0.233R
    ("rsi_pullback_trend", "RANGING_VOLATILE", "gold_h1"): 1.6,       # +0.175R
    ("rsi_pullback_trend", "TRENDING_DOWN", "gold_h1"): 1.6,          # +0.147R
    ("rsi_pullback_trend", "RANGING", "gold_h1"): 1.6,               # +0.121R
    ("tick_volume_confirmation", "RANGING_COMPRESSED", "gold_h1"): 2.5,# +0.371R
    ("tick_volume_confirmation", "TRENDING_UP", "gold_h1"): 2.0,      # +0.248R
    ("tick_volume_confirmation", "RANGING", "gold_h1"): 2.0,          # +0.247R
    ("tick_volume_expansion", "RANGING", "gold_h1"): 2.5,             # +0.302R
    ("tick_volume_expansion", "TRENDING_DOWN", "gold_h1"): 2.0,       # +0.265R
    ("tick_volume_expansion", "RANGING_VOLATILE", "gold_h1"): 1.6,    # +0.179R
    ("volatility_breakout", "RANGING_COMPRESSED", "gold_h1"): 3.0,    # +0.576R
    ("volatility_breakout", "TRENDING_UP", "gold_h1"): 1.6,          # +0.163R
    ("vwap_rejection_scalp", "RANGING_COMPRESSED", "gold_h1"): 2.0,   # +0.296R
}


def conviction(setup: str, regime: str, symbol_key: str = "", default: float = 0.0) -> float:
    """Conviction multiplier for a (setup, regime) with symbol-specific overrides first.
    Unproven buckets return `default` — 0.0 in edge_only mode (skip), or 1.0 to allow at base risk.
    Supports suffix fallbacks for multi-timeframe keying."""
    if symbol_key:
        k = str(symbol_key).lower()
        # 0. GOLD is EXCLUSIVELY governed by the walk-forward regime table — no
        # fallback to the generic/legacy tables, so gold trades ONLY in the
        # (setup x regime x TF) buckets that actually made money out-of-sample.
        # Anything not listed returns `default` (0.0 = skip in edge_only mode).
        if k.startswith("gold"):
            return CONVICTION_GOLD.get((str(setup), str(regime).upper(), k), default)
        # 1. Exact match (timeframe specific e.g., "gold_m5")
        sym_val = CONVICTION_SYMBOL.get((str(setup), str(regime).upper(), k))
        if sym_val is not None:
            return sym_val

        # 2. Stripped match (generic symbol e.g., "gold")
        for suffix in ["_m5", "_m15", "_m30", "_h1", "_h4"]:
            if k.endswith(suffix):
                stripped = k[:-len(suffix)]
                sym_val = CONVICTION_SYMBOL.get((str(setup), str(regime).upper(), stripped))
                if sym_val is not None:
                    return sym_val
                break
    return CONVICTION.get((str(setup), str(regime).upper()), default)


def is_proven(setup: str, regime: str) -> bool:
    return (str(setup), str(regime).upper()) in CONVICTION


def summary() -> dict:
    """Counts by tier, for logging/inspection."""
    from collections import Counter
    c = Counter(CONVICTION.values())
    return {"buckets": len(CONVICTION), "press_3x": c.get(3.0, 0),
            "solid_2x": c.get(2.0, 0), "base_1x": c.get(1.0, 0)}
