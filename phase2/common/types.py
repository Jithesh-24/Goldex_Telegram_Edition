"""Shared enums and value objects."""
from __future__ import annotations
from dataclasses import dataclass, field, asdict
from enum import Enum
from typing import Optional, List
import datetime as dt


class Session(str, Enum):
    ASIA = "ASIA"
    LONDON = "LONDON"
    NY = "NY"
    LATE = "LATE"


class Direction(str, Enum):
    BUY = "BUY"
    SELL = "SELL"


class RangeClass(str, Enum):
    NARROW = "NARROW"
    NORMAL = "NORMAL"
    EXPANDED = "EXPANDED"


class BreakoutState(str, Enum):
    NONE = "NONE"
    VALID_UP = "VALID_UP"
    VALID_DOWN = "VALID_DOWN"
    FAILED = "FAILED"


@dataclass
class Signal:
    timestamp: dt.datetime
    direction: Direction
    entry: float
    stop_loss: float
    take_profit: float
    confidence: int                 # 0..100
    regime: str
    reasoning: List[str] = field(default_factory=list)
    symbol: str = "GOLD.i#"
    risk_usd: float = 0.0
    reward_risk: float = 0.0
    meta: dict = field(default_factory=dict)

    def to_row(self) -> dict:
        d = asdict(self)
        d["direction"] = self.direction.value
        d["reasoning"] = " | ".join(self.reasoning)
        d["meta"] = None
        return d


@dataclass
class AsianRange:
    date: dt.date
    high: float
    low: float
    width: float
    width_atr: float
    classification: RangeClass
    atr_at_open: float
    complete: bool = True
