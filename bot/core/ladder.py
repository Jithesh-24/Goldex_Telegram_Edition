"""
The "20 Pips Challenge - Gold" ladder sheet (copied verbatim from the user's
sheet, identical to Minikee_Bot_V2/minikee_v3/config/ladder_table.py).

IMPORTANT — how this bot uses it (see README "Ladder verdict"):
The ladder is used as a *progression reference* only (which level the account
sits on, the sheet's nominal lot, the sheet's profit target). The bot does NOT
force SL/TP/lot to the sheet's fixed values, because the sheet is a sequential
fixed-target martingale that loss-spirals on a ~46-53% win-rate edge. Real lot
sizing is risk-based (see core/risk.py). The ladder stays as a gamified
milestone tracker so you keep the "level up" view without the blow-up risk.
"""
from __future__ import annotations

LADDER_TABLE: list[dict] = [
    {"level":  1, "starting_balance":    10.00, "risk_dollars":    1.25, "profit_dollars":     3.00, "lot_size":  0.01, "ending_balance":    13.00, "withdrawal":    0.00},
    {"level":  2, "starting_balance":    13.00, "risk_dollars":    1.56, "profit_dollars":     3.00, "lot_size":  0.02, "ending_balance":    16.00, "withdrawal":    0.00},
    {"level":  3, "starting_balance":    16.00, "risk_dollars":    1.95, "profit_dollars":     4.00, "lot_size":  0.02, "ending_balance":    20.00, "withdrawal":    0.00},
    {"level":  4, "starting_balance":    20.00, "risk_dollars":    2.44, "profit_dollars":     6.00, "lot_size":  0.03, "ending_balance":    26.00, "withdrawal":    0.00},
    {"level":  5, "starting_balance":    26.00, "risk_dollars":    6.00, "profit_dollars":     8.00, "lot_size":  0.04, "ending_balance":    34.00, "withdrawal":    0.00},
    {"level":  6, "starting_balance":    34.00, "risk_dollars":    8.00, "profit_dollars":    10.00, "lot_size":  0.05, "ending_balance":    44.00, "withdrawal":    0.00},
    {"level":  7, "starting_balance":    44.00, "risk_dollars":   10.00, "profit_dollars":    14.00, "lot_size":  0.07, "ending_balance":    58.00, "withdrawal":    0.00},
    {"level":  8, "starting_balance":    58.00, "risk_dollars":   14.00, "profit_dollars":    18.00, "lot_size":  0.09, "ending_balance":    76.00, "withdrawal":    0.00},
    {"level":  9, "starting_balance":    76.00, "risk_dollars":   18.00, "profit_dollars":    22.00, "lot_size":  0.11, "ending_balance":    98.00, "withdrawal":    0.00},
    {"level": 10, "starting_balance":    98.00, "risk_dollars":   22.00, "profit_dollars":    28.00, "lot_size":  0.14, "ending_balance":   126.00, "withdrawal":    0.00},
    {"level": 11, "starting_balance":   126.00, "risk_dollars":   28.00, "profit_dollars":    38.00, "lot_size":  0.19, "ending_balance":   164.00, "withdrawal":    0.00},
    {"level": 12, "starting_balance":   164.00, "risk_dollars":   38.00, "profit_dollars":    48.00, "lot_size":  0.24, "ending_balance":   212.00, "withdrawal":    0.00},
    {"level": 13, "starting_balance":   212.00, "risk_dollars":   48.00, "profit_dollars":    64.00, "lot_size":  0.32, "ending_balance":   276.00, "withdrawal":    0.00},
    {"level": 14, "starting_balance":   276.00, "risk_dollars":   64.00, "profit_dollars":    82.00, "lot_size":  0.41, "ending_balance":   358.00, "withdrawal":    0.00},
    {"level": 15, "starting_balance":   358.00, "risk_dollars":   82.00, "profit_dollars":   108.00, "lot_size":  0.54, "ending_balance":   466.00, "withdrawal":    0.00},
    {"level": 16, "starting_balance":   466.00, "risk_dollars":  108.00, "profit_dollars":   140.00, "lot_size":  0.70, "ending_balance":   606.00, "withdrawal":    0.00},
    {"level": 17, "starting_balance":   606.00, "risk_dollars":   75.75, "profit_dollars":   182.00, "lot_size":  0.91, "ending_balance":   788.00, "withdrawal":   75.00},
    {"level": 18, "starting_balance":   713.00, "risk_dollars":   89.13, "profit_dollars":   311.00, "lot_size":  1.18, "ending_balance":  1024.00, "withdrawal":    0.00},
    {"level": 19, "starting_balance":  1024.00, "risk_dollars":  128.00, "profit_dollars":   308.00, "lot_size":  1.54, "ending_balance":  1332.00, "withdrawal":  128.00},
    {"level": 20, "starting_balance":  1204.00, "risk_dollars":  150.50, "profit_dollars":   528.00, "lot_size":  2.00, "ending_balance":  1732.00, "withdrawal":    0.00},
    {"level": 21, "starting_balance":  1732.00, "risk_dollars":  216.50, "profit_dollars":   520.00, "lot_size":  2.60, "ending_balance":  2252.00, "withdrawal":  216.00},
    {"level": 22, "starting_balance":  2036.00, "risk_dollars":  254.50, "profit_dollars":   890.00, "lot_size":  3.37, "ending_balance":  2926.00, "withdrawal":    0.00},
    {"level": 23, "starting_balance":  2926.00, "risk_dollars":  365.75, "profit_dollars":   878.00, "lot_size":  4.39, "ending_balance":  3804.00, "withdrawal":  365.00},
    {"level": 24, "starting_balance":  3439.00, "risk_dollars":  429.88, "profit_dollars":  1505.00, "lot_size":  5.70, "ending_balance":  4944.00, "withdrawal":    0.00},
    {"level": 25, "starting_balance":  4944.00, "risk_dollars":  618.00, "profit_dollars":  1482.00, "lot_size":  7.41, "ending_balance":  6426.00, "withdrawal":  618.00},
    {"level": 26, "starting_balance":  5808.00, "risk_dollars":  726.00, "profit_dollars":  2546.00, "lot_size":  9.64, "ending_balance":  8354.00, "withdrawal":    0.00},
    {"level": 27, "starting_balance":  8354.00, "risk_dollars": 1044.25, "profit_dollars":  2506.00, "lot_size": 12.53, "ending_balance": 10860.00, "withdrawal": 1044.00},
    {"level": 28, "starting_balance":  9816.00, "risk_dollars": 1227.00, "profit_dollars":  4300.00, "lot_size": 16.28, "ending_balance": 14116.00, "withdrawal":    0.00},
    {"level": 29, "starting_balance": 14116.00, "risk_dollars": 1764.50, "profit_dollars":  4234.00, "lot_size": 21.17, "ending_balance": 18350.00, "withdrawal": 1764.00},
    {"level": 30, "starting_balance": 16586.00, "risk_dollars": 2073.25, "profit_dollars":  7268.00, "lot_size": 27.52, "ending_balance": 23854.00, "withdrawal":    0.00},
    {"level": 31, "starting_balance": 23854.00, "risk_dollars": 2981.75, "profit_dollars":  7156.00, "lot_size": 35.78, "ending_balance": 31010.00, "withdrawal": 2981.00},
    {"level": 32, "starting_balance": 28029.00, "risk_dollars": 3503.63, "profit_dollars": 12283.00, "lot_size": 46.51, "ending_balance": 40312.00, "withdrawal":    0.00},
    {"level": 33, "starting_balance": 40312.00, "risk_dollars": 5039.00, "profit_dollars": 12092.00, "lot_size": 60.46, "ending_balance": 52404.00, "withdrawal": 5039.00},
    {"level": 34, "starting_balance": 47365.00, "risk_dollars": 5920.63, "profit_dollars": 12635.00, "lot_size": 65.00, "ending_balance": 60000.00, "withdrawal":    0.00},
]


def level_for_balance(balance: float) -> dict:
    """Highest ladder level whose starting_balance <= current balance."""
    result = LADDER_TABLE[0]
    for entry in LADDER_TABLE:
        if balance >= entry["starting_balance"]:
            result = entry
    return result.copy()


def progress_within_level(balance: float) -> float:
    """0..1 fraction of the way from this level's start to its ending_balance."""
    lvl = level_for_balance(balance)
    span = lvl["ending_balance"] - lvl["starting_balance"]
    if span <= 0:
        return 0.0
    return max(0.0, min(1.0, (balance - lvl["starting_balance"]) / span))


def total_levels() -> int:
    return len(LADDER_TABLE)
