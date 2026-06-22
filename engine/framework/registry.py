"""
Strategy registry — decouples strategy definitions from the runner.

Strategies self-register with @register. The orchestrator calls build_all()
to instantiate every registered strategy. Adding a new strategy file (and
importing it) is enough; no existing code changes.
"""
from __future__ import annotations

from typing import Dict, Type, List
from .base import Strategy

_REGISTRY: Dict[str, Type[Strategy]] = {}


def register(cls: Type[Strategy]):
    if not getattr(cls, "name", None):
        raise ValueError(f"Strategy {cls} must define a `name`")
    if cls.name in _REGISTRY:
        raise ValueError(f"Duplicate strategy name: {cls.name}")
    _REGISTRY[cls.name] = cls
    return cls


def get_registry() -> Dict[str, Type[Strategy]]:
    return dict(_REGISTRY)


def build_all() -> List[Strategy]:
    return [cls() for cls in _REGISTRY.values()]
