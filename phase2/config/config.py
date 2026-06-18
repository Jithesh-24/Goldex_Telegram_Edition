"""
Central, typed, configuration for the Phase-2 signal engine.

Everything tunable lives here (no hardcoded values scattered in logic). The
defaults encode the Phase-1 *validated* parameters for the Asian-range-breakout
edge. A YAML/JSON file may override any field via load_config().
"""
from __future__ import annotations

from dataclasses import dataclass, field, asdict
from typing import Optional
import json
import os


@dataclass(frozen=True)
class SessionConfig:
    """Session windows in UTC (hours)."""
    asia_start: int = 0
    asia_end: int = 7            # Asian range = [asia_start, asia_end)
    london_open_start: int = 7   # breakout decision window
    london_open_end: int = 9
    ny_start: int = 12
    ny_end: int = 21


@dataclass(frozen=True)
class AsianRangeConfig:
    """Asian-range qualification thresholds, expressed in ATR multiples."""
    atr_period: int = 14
    # range width / ATR classification boundaries
    narrow_max_atr: float = 4.0   # width < this*ATR  -> NARROW
    expanded_min_atr: float = 9.0  # width > this*ATR -> EXPANDED
    # min/max acceptable width to allow a signal (filter)
    min_width_atr: float = 2.0
    max_width_atr: float = 12.0


@dataclass(frozen=True)
class BreakoutConfig:
    """Breakout detection / quality."""
    one_signal_per_day: bool = True
    # how far beyond the range counts as a clean break (in ATR)
    min_break_atr: float = 0.0
    # 'failed breakout' = closes back inside within this many bars (info only)
    failed_lookahead_bars: int = 3


@dataclass(frozen=True)
class RiskConfig:
    atr_stop_mult: float = 1.0   # SL distance = mult * ATR(period)
    reward_risk: float = 2.0     # TP = reward_risk * risk
    max_hold_bars: int = 96      # time stop (96 M5 bars = 8h)


@dataclass(frozen=True)
class VolumeConfig:
    """Approved volume confluence only (expansion / confirmation)."""
    lookback: int = 288                 # ~1 day of M5 for the z-score baseline
    expansion_z: float = 2.0            # tick-volume z to count as 'expansion'
    confirmation_z: float = 1.0         # z to count as 'confirmation'
    enabled: bool = True


@dataclass(frozen=True)
class FilterConfig:
    """Hard signal filters — prefer NO signal over a poor one."""
    max_spread_usd: float = 0.60        # reject if live spread above this
    abnormal_spread_mult: float = 3.0   # reject if spread > mult * median
    min_confidence: int = 50            # reject signals below this score
    require_volume: bool = False        # if True, block when volume data absent


@dataclass(frozen=True)
class CostConfig:
    """Backtest/validation cost assumptions (USD)."""
    spread: float = 0.30
    slippage: float = 0.02


@dataclass(frozen=True)
class Config:
    symbol: str = "GOLD.i#"
    timeframe: str = "M5"
    bar_minutes: int = 5
    session: SessionConfig = field(default_factory=SessionConfig)
    asian_range: AsianRangeConfig = field(default_factory=AsianRangeConfig)
    breakout: BreakoutConfig = field(default_factory=BreakoutConfig)
    risk: RiskConfig = field(default_factory=RiskConfig)
    volume: VolumeConfig = field(default_factory=VolumeConfig)
    filters: FilterConfig = field(default_factory=FilterConfig)
    cost: CostConfig = field(default_factory=CostConfig)

    def to_dict(self) -> dict:
        return asdict(self)


_SECTION_TYPES = {
    "session": SessionConfig, "asian_range": AsianRangeConfig,
    "breakout": BreakoutConfig, "risk": RiskConfig, "volume": VolumeConfig,
    "filters": FilterConfig, "cost": CostConfig,
}


def load_config(path: Optional[str] = None) -> Config:
    """Load Config, optionally overriding defaults from a JSON file."""
    if not path or not os.path.exists(path):
        return Config()
    with open(path) as f:
        raw = json.load(f)
    kwargs = {}
    for key, val in raw.items():
        if key in _SECTION_TYPES and isinstance(val, dict):
            kwargs[key] = _SECTION_TYPES[key](**val)
        else:
            kwargs[key] = val
    return Config(**kwargs)
