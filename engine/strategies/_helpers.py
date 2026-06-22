"""Shared helpers for strategy definitions."""
from __future__ import annotations
from framework.base import Signal, Direction


def long_sig(i, entry, risk, rr, tag="", **meta):
    return Signal(i=i, direction=Direction.LONG, entry=entry,
                  sl=entry - risk, tp=entry + rr * risk, tag=tag, meta=meta)


def short_sig(i, entry, risk, rr, tag="", **meta):
    return Signal(i=i, direction=Direction.SHORT, entry=entry,
                  sl=entry + risk, tp=entry - rr * risk, tag=tag, meta=meta)
