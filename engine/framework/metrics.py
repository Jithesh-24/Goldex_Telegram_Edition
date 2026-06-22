"""
Performance metrics, all computed in R-multiples (risk-normalised).

The ranking model intentionally does NOT use win-rate as a primary key —
profitability (expectancy, profit factor) and robustness (drawdown,
stability) dominate, per the Phase-1 brief.
"""
from __future__ import annotations

import numpy as np
import pandas as pd


def _max_consecutive(mask: np.ndarray) -> int:
    best = cur = 0
    for v in mask:
        cur = cur + 1 if v else 0
        best = max(best, cur)
    return int(best)


def compute(trades: pd.DataFrame, bar_minutes: int = 5) -> dict:
    n = len(trades)
    if n == 0:
        return {"trade_count": 0, "win_rate": np.nan, "expectancy_R": np.nan,
                "profit_factor": np.nan, "avg_RR": np.nan, "max_dd_R": np.nan,
                "total_R": 0.0, "stability": np.nan, "max_cons_loss": 0,
                "max_cons_win": 0, "avg_hold_min": np.nan, "avg_win_R": np.nan,
                "avg_loss_R": np.nan, "long_share": np.nan}

    R = trades["R"].values
    wins = R > 0
    losses = R <= 0

    gross_win = R[wins].sum()
    gross_loss = -R[losses].sum()
    profit_factor = (gross_win / gross_loss) if gross_loss > 0 else np.inf

    equity = np.cumsum(R)
    peak = np.maximum.accumulate(equity)
    dd = peak - equity
    max_dd = float(dd.max()) if n else 0.0

    avg_win = R[wins].mean() if wins.any() else 0.0
    avg_loss = R[losses].mean() if losses.any() else 0.0
    avg_rr = (avg_win / abs(avg_loss)) if avg_loss != 0 else np.inf

    expectancy = float(R.mean())
    std = float(R.std(ddof=1)) if n > 1 else np.nan
    # Stability ~ t-stat of mean R (higher = more reliable edge)
    stability = (expectancy / std * np.sqrt(n)) if std and std > 0 else np.nan

    return {
        "trade_count": int(n),
        "win_rate": round(float(wins.mean()), 4),
        "expectancy_R": round(expectancy, 4),
        "profit_factor": round(float(profit_factor), 3),
        "avg_RR": round(float(avg_rr), 3),
        "avg_win_R": round(float(avg_win), 3),
        "avg_loss_R": round(float(avg_loss), 3),
        "total_R": round(float(R.sum()), 2),
        "max_dd_R": round(max_dd, 2),
        "stability": round(float(stability), 3) if not np.isnan(stability) else np.nan,
        "max_cons_loss": _max_consecutive(losses),
        "max_cons_win": _max_consecutive(wins),
        "avg_hold_min": round(float(trades["bars_held"].mean() * bar_minutes), 1),
        "long_share": round(float((trades["direction"] == "LONG").mean()), 3),
    }


def breakdown(trades: pd.DataFrame, by: str) -> pd.DataFrame:
    """Per-group expectancy/PF/winrate (e.g. by='session' or by='regime')."""
    if trades.empty:
        return pd.DataFrame()
    rows = []
    for key, g in trades.groupby(by):
        m = compute(g)
        rows.append({by: key, "trades": m["trade_count"],
                     "win_rate": m["win_rate"], "expectancy_R": m["expectancy_R"],
                     "profit_factor": m["profit_factor"], "total_R": m["total_R"]})
    return pd.DataFrame(rows).sort_values("total_R", ascending=False)
