"""
Goldex Telegram Edition — Phase 1 Research Framework.

A reusable, evidence-based research harness for discovering whether a
repeatable statistical edge exists in XAUUSD.

Design goals:
  * New strategies can be added WITHOUT modifying existing strategy logic
    (see framework.registry + framework.base.Strategy).
  * Every strategy is backtested independently by the same event-driven
    engine with identical, realistic cost assumptions.
  * No look-ahead: a strategy only sees bars up to and including the
    decision bar; fills happen on subsequent bars.
"""

from .base import Strategy, Signal, Direction
from .registry import register, get_registry, build_all

__all__ = [
    "Strategy",
    "Signal",
    "Direction",
    "register",
    "get_registry",
    "build_all",
]
