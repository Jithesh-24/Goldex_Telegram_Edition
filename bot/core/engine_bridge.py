"""
Bridge to the *validated* Phase-2 signal engine.

This is the only place that touches phase2. It puts phase2 on sys.path and runs
the exact same `prepare()` + `evaluate()` that passed out-of-sample validation
(Asian-range breakout at the London open + approved volume confluence). What is
pushed to Telegram is therefore exactly what was validated — no re-implemented
strategy logic lives in the bot.

Time handling: live bars come from the SAME MT5 terminal/clock as the validated
dataset, so they are fed RAW (no tz conversion) to preserve session-window
parity (the validation report's UTC-offset bug came from re-aligning feeds; we
avoid it by never re-aligning the native feed).
"""
from __future__ import annotations
import os
import sys
import dataclasses
from typing import Optional, Tuple

import pandas as pd

# --- put the validation engine on the path (its modules import each other by
#     bare name) ------------------------------------------------------------
_PHASE2 = os.path.normpath(
    os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "validation")
)
if _PHASE2 not in sys.path:
    sys.path.insert(0, _PHASE2)

from config import Config, FilterConfig            # noqa: E402  (phase2)
from common.types import Signal                    # noqa: E402
from signal_engine.features import prepare         # noqa: E402
from signal_engine.signal_engine import evaluate   # noqa: E402


def build_config(min_confidence: int = 50, symbol: str = "GOLD.i#") -> Config:
    """Validated defaults, with the few bot-tunable knobs applied."""
    base = Config(symbol=symbol)
    filters = dataclasses.replace(base.filters, min_confidence=int(min_confidence))
    return dataclasses.replace(base, filters=filters)


class EngineBridge:
    def __init__(self, cfg: Config):
        self.cfg = cfg

    def evaluate_latest(
        self,
        df: pd.DataFrame,
        *,
        spread_usd: Optional[float] = None,
        already_fired: bool = False,
    ) -> Tuple[Optional[Signal], Optional[str]]:
        """
        df: UTC/broker-clock naive DatetimeIndex with open/high/low/close/volume.
            The LAST row must be a CLOSED bar.
        Returns (Signal|None, reject_reason|None) for the last closed bar.
        """
        if df is None or len(df) < self.cfg.asian_range.atr_period + 10:
            return None, "insufficient_history"
        feat, asian_ranges = prepare(df, self.cfg)
        i = len(feat) - 1
        return evaluate(
            feat, i, asian_ranges, self.cfg,
            already_fired=already_fired, spread_usd=spread_usd,
            apply_filters=True,
        )
