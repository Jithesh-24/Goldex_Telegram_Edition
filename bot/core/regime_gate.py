"""
Regime gate — make market regime a HARD entry filter, not decoration.

Audit finding: the engine computed regime and only nudged a confidence score by a
few points, so counter-trend trades (BUY in a downtrend) and breakouts inside a
range still fired — and they were a large share of the losses. This module turns
regime into a yes/no gate keyed to each setup's STYLE:

  trend   : only in a trending regime, and only WITH the trend (longs in
            TRENDING_UP, shorts in TRENDING_DOWN). Kills counter-trend entries.
  breakout: blocked inside a plain RANGE (false-breakout trap); allowed when
            trending or when compression is resolving.
  revert  : the opposite — only in range/reversal regimes, never into a strong
            trend (don't fade a freight train).
  any/session: ungated (e.g. session-open momentum that defines its own context).

Behavioural mapping (which markets like which style) lives in the roster; this
module only enforces the regime logic per style. Evidence: matching strategy
STYLE to asset BEHAVIOUR is where the real edge was (FX wants revert, indices
want trend).
"""
from __future__ import annotations
from typing import Tuple

# setup name -> trading style. Unknown setups default to "any" (ungated) so a new
# strategy is never silently blocked; add it here to gate it.
SETUP_STYLE = {
    # trend / momentum / continuation
    "bos_continuation": "trend", "trend_pullback": "trend",
    "rsi_pullback_trend": "trend", "vwap_continuation": "trend",
    "vwap_volume_continuation": "trend", "ema20_reclaim_scalp": "trend",
    "mss_momentum": "trend", "fair_value_gap": "trend",
    "tick_volume_confirmation": "trend", "tick_volume_expansion": "trend",
    "imbalance_repricing": "trend", "order_block_retest": "trend",
    "deep_pullback_recovery": "trend",
    # breakout / expansion
    "asian_range_breakout": "breakout", "orb_london": "breakout",
    "orb_newyork": "breakout", "volatility_breakout": "breakout",
    "compression_expansion": "breakout",
    # reversion / fade / failure
    "vwap_reversion": "revert", "vwap_rejection_scalp": "revert",
    "range_reversal": "revert", "round_number_reversal": "revert",
    "ny_reversal": "revert", "choch_reversal": "revert",
    "momentum_exhaustion_fade": "revert", "swing_failure": "revert",
    "failed_breakout": "revert", "orb_failure": "revert",
    # session momentum — define their own context, leave ungated
    "london_open_momentum": "session", "ny_open_momentum": "session",
}


def style_of(setup: str) -> str:
    return SETUP_STYLE.get(setup, "any")


def allowed(setup: str, regime: str, is_long: bool) -> Tuple[bool, str]:
    """Return (ok, reason). The bot REJECTS the entry when ok is False."""
    style = style_of(setup)
    R = (regime or "").upper()
    trending = R.startswith("TRENDING")
    up = R == "TRENDING_UP"
    down = R == "TRENDING_DOWN"
    plain_range = R == "RANGING"          # not RANGING_COMPRESSED

    if style == "trend":
        if not trending:
            return False, f"trend setup blocked: regime {R or 'NA'} not trending"
        if up and not is_long:
            return False, "trend up: shorts blocked"
        if down and is_long:
            return False, "trend down: longs blocked"
        return True, "ok"

    if style == "breakout":
        if plain_range:
            return False, "breakout blocked inside plain range (false-breakout risk)"
        return True, "ok"

    if style == "revert":
        if trending:
            return False, f"revert setup blocked: regime {R} is trending (don't fade a trend)"
        return True, "ok"

    # "session" / "any" -> ungated
    return True, "ok"
