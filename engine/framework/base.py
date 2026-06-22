"""
Strategy contract.

A Strategy implements `generate(df) -> list[Signal]`. It receives the FULL
prepared dataframe (with indicators/regime/session columns precomputed) and
must return discrete trade signals. Each signal references the *decision bar*
index `i`; the engine fills the trade on bar i+1's open, so a strategy may
only use information available at or before bar i.

This contract lets new strategies be added without touching existing ones.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import List
import pandas as pd


class Direction(str, Enum):
    LONG = "LONG"
    SHORT = "SHORT"


@dataclass
class Signal:
    i: int                 # decision-bar integer position
    direction: Direction
    entry: float           # intended entry price (engine fills at next open w/ cost)
    sl: float              # stop-loss price
    tp: float              # take-profit price
    tag: str = ""          # optional sub-variant label
    meta: dict = field(default_factory=dict)


class Strategy:
    name: str = "base"
    group: str = "uncategorised"
    description: str = ""

    # parameters can be overridden per instance
    def __init__(self, **params):
        self.params = params

    def prepare(self, df: pd.DataFrame) -> pd.DataFrame:
        """Optional: add strategy-specific columns. Default: passthrough."""
        return df

    def generate(self, df: pd.DataFrame) -> List[Signal]:
        raise NotImplementedError

    def __repr__(self):
        return f"<Strategy {self.name}>"
