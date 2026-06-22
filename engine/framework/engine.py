"""
Event-driven backtest engine.

Guarantees:
  * No look-ahead: a Signal decided on bar i is filled at bar i+1 open.
  * Conservative fills: full round-turn spread charged; if a single bar's
    range spans BOTH stop and target, the STOP is assumed hit first (loss).
  * One position per strategy at a time (non-overlapping trades) so that the
    R-multiple equity curve and expectancy are unambiguous.

Results are expressed in R-multiples (risk-normalised) so the engine never
needs a position-sizing or account model — exactly what Phase 1 requires.
"""
from __future__ import annotations

from typing import List
import numpy as np
import pandas as pd

from .base import Signal, Direction


def run_backtest(df: pd.DataFrame,
                 signals: List[Signal],
                 spread: float = 0.30,
                 slippage: float = 0.02,
                 max_hold_bars: int = 96,      # 96 M5 bars = 8 hours
                 allow_overlap: bool = False) -> pd.DataFrame:
    """
    Simulate signals against OHLC. Returns a trades DataFrame (one row/trade).
    """
    o = df["open"].values
    h = df["high"].values
    l = df["low"].values
    c = df["close"].values
    idx = df.index
    n = len(df)

    half = spread / 2.0 + slippage  # cost per side, in price units

    regime = df["regime"].values if "regime" in df.columns else np.array(["NA"] * n)
    session = df["session"].values if "session" in df.columns else np.array(["NA"] * n)

    signals = sorted(signals, key=lambda s: s.i)
    trades = []
    blocked_until = -1  # integer index until which new entries are suppressed

    for sig in signals:
        i = sig.i
        if i + 1 >= n:
            continue
        if (not allow_overlap) and i <= blocked_until:
            continue

        fill_bar = i + 1
        is_long = sig.direction == Direction.LONG

        # entry fill with cost (buy at ask / sell at bid)
        entry = o[fill_bar] + half if is_long else o[fill_bar] - half
        sl = sig.sl
        tp = sig.tp

        # risk in price (based on actual fill vs stop)
        risk = (entry - sl) if is_long else (sl - entry)
        if risk <= 0:
            continue  # malformed signal (stop on wrong side)

        exit_price = None
        exit_bar = None
        outcome = None
        end = min(fill_bar + max_hold_bars, n - 1)

        for j in range(fill_bar, end + 1):
            hi, lo = h[j], l[j]
            if is_long:
                hit_sl = lo <= sl
                hit_tp = hi >= tp
                if hit_sl and hit_tp:
                    exit_price, outcome = sl, "SL"      # conservative
                elif hit_sl:
                    exit_price, outcome = sl, "SL"
                elif hit_tp:
                    exit_price, outcome = tp, "TP"
            else:
                hit_sl = hi >= sl
                hit_tp = lo <= tp
                if hit_sl and hit_tp:
                    exit_price, outcome = sl, "SL"
                elif hit_sl:
                    exit_price, outcome = sl, "SL"
                elif hit_tp:
                    exit_price, outcome = tp, "TP"
            if exit_price is not None:
                exit_bar = j
                break

        if exit_price is None:  # time stop
            exit_bar = end
            exit_price = c[end]
            outcome = "TIME"

        # exit cost (sell at bid / buy at ask)
        exit_fill = exit_price - half if is_long else exit_price + half
        pnl_price = (exit_fill - entry) if is_long else (entry - exit_fill)
        r_mult = pnl_price / risk

        trades.append({
            "strategy": getattr(sig, "_strategy", ""),
            "tag": sig.tag,
            "direction": sig.direction.value,
            "entry_time": idx[fill_bar],
            "exit_time": idx[exit_bar],
            "entry": entry,
            "sl": sl,
            "tp": tp,
            "exit_price": exit_fill,
            "risk_price": risk,
            "pnl_price": pnl_price,
            "R": r_mult,
            "outcome": outcome,
            "bars_held": exit_bar - fill_bar,
            "session": session[i],
            "regime": regime[i],
        })
        blocked_until = exit_bar

    cols = ["strategy", "tag", "direction", "entry_time", "exit_time", "entry",
            "sl", "tp", "exit_price", "risk_price", "pnl_price", "R", "outcome",
            "bars_held", "session", "regime"]
    return pd.DataFrame(trades, columns=cols)
