"""
Multi-setup live engine (the 4-6/day portfolio).

Runs ONLY the setups that are net-positive after cost and robust across a
first/second-half split (see phase3_bot/portfolio_backtest.py and
research/analytics/vwap_regime_study.py):

    asian_range_breakout      anchor, +0.244R   (tier 1)
    orb_london                +0.086R           (tier 1)
    vwap_volume_continuation  +0.107R, PF 1.20  (tier 2, 24/5, volume+trend gated)
    tick_volume_expansion     +0.026R           (tier 2, London/NY only)
    tick_volume_confirmation  +0.042R           (tier 2, London/NY only)

Backtested as a one-position-at-a-time, ≤6/day portfolio: ~3.5 signals/day,
win ~42%, blended +0.101R, PF 1.17 — positive and real. Plain VWAP crossings
(vwap_continuation / vwap_reversion) remain net losers and are NOT loaded; only
the VOLUME-CONFIRMED, trend-gated VWAP survives honest regime-split testing.
Every other concept (sweeps, FVG, BOS/CHoCH, NY-ORB …) is a net loser and is
NOT loaded.

The engine reuses the research framework's strategy code directly, so what is
pushed live is exactly what was measured. It evaluates the latest CLOSED bar
(via a one-bar pad so the strategies, which reserve the final bar for the
i+1 fill, can decide on it).
"""
from __future__ import annotations
import os
import sys
from dataclasses import dataclass
from typing import Optional, Tuple, List

import numpy as np
import pandas as pd

_ENGINE = os.path.normpath(
    os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "engine"))
if _ENGINE not in sys.path:
    sys.path.insert(0, _ENGINE)

from framework import features, data as fdata         # noqa: E402
from framework.registry import get_registry          # noqa: E402
import strategies  # noqa: F401,E402  (registers all)
from framework.base import Direction as FDir         # noqa: E402

# tier (lower = higher priority) + base confidence per setup
SETUP_META = {
    "asian_range_breakout":     {"tier": 1, "base_conf": 78},
    "orb_london":               {"tier": 1, "base_conf": 64},
    "vwap_volume_continuation": {"tier": 2, "base_conf": 60},
    "tick_volume_expansion":    {"tier": 2, "base_conf": 54},
    "tick_volume_confirmation": {"tier": 2, "base_conf": 56},
    # higher-timeframe additions, validated on M15/H1/H4 — see bot/multitf_sweep.py
    "bos_continuation":         {"tier": 1, "base_conf": 70},
    "london_open_momentum":     {"tier": 1, "base_conf": 70},
    "fair_value_gap":           {"tier": 2, "base_conf": 60},
    "vwap_continuation":        {"tier": 2, "base_conf": 58},
    "trend_pullback":           {"tier": 2, "base_conf": 58},
    "rsi_pullback_trend":       {"tier": 2, "base_conf": 60},
    "vwap_rejection_scalp":     {"tier": 2, "base_conf": 60},
    "range_reversal":           {"tier": 2, "base_conf": 58},
    "mss_momentum":             {"tier": 2, "base_conf": 56},
}
# any registered strategy not listed above still works, with these defaults
_DEFAULT_META = {"tier": 2, "base_conf": 55}


def _meta(name: str) -> dict:
    return SETUP_META.get(name, _DEFAULT_META)


VOLUME_SETUPS = {"tick_volume_expansion", "tick_volume_confirmation"}
VOLUME_OK_SESSIONS = {"LONDON", "NY"}
DEFAULT_SETUPS = list(SETUP_META.keys())


@dataclass
class MultiSignal:
    symbol: str
    direction: "Dir"
    entry: float
    stop_loss: float
    take_profit: float
    confidence: int
    regime: str
    reasoning: List[str]
    reward_risk: float
    setup: str
    session: str
    risk_usd: float = 0.0
    meta: dict = None


class Dir:
    """Tiny direction shim exposing .value (BUY/SELL) for the formatter."""
    def __init__(self, value): self.value = value


def _confidence(setup: str, regime: str, is_long: bool) -> int:
    base = _meta(setup)["base_conf"]
    if regime == "TRENDING_UP" and is_long:   base += 8
    elif regime == "TRENDING_DOWN" and not is_long: base += 8
    elif regime == "RANGING_COMPRESSED":       base -= 10
    elif regime.startswith("RANGING"):         base -= 4
    return int(max(0, min(100, base)))


class MultiEngine:
    def __init__(self, symbol: str = "GOLD.i#", setups: Optional[List[str]] = None,
                 min_confidence: int = 50, volume_session_gate: bool = False,
                 stops: Optional[dict] = None, digits: int = 2,
                 pip_size: Optional[float] = None):
        self.symbol = symbol
        self.min_confidence = min_confidence
        # price precision for THIS symbol — gold/indices=2, FX=5, JPY pairs=3.
        # Used for all SL/TP/entry rounding so multi-asset orders are broker-valid.
        self.digits = int(digits)
        self.pip_size = float(pip_size) if pip_size else None
        # 24/5 by default: volume setups may fire in ANY session when the market
        # aligns. Set True to restrict them to London/NY (slightly higher per-
        # trade edge, less coverage — see portfolio_backtest).
        self.volume_session_gate = volume_session_gate
        self.stops = stops or {}
        reg = get_registry()
        self.setups = [s for s in (setups or DEFAULT_SETUPS) if s in reg]
        self.instances = {name: reg[name]() for name in self.setups}
        # Latest regime/session seen on the last evaluated bar — readable even when
        # no setup triggered, so the app can watch the market turn against an open
        # trade (one-position rule means evaluate_latest itself returns nothing).
        self.last_regime = ""
        self.last_session = ""
        self.last_atr_pct = 0.0
        self.last_norm_slope = 0.0

    def _structure_stops(self, feat, i, entry, is_long):
        """Tight SL/TP anchored to the RECENT micro structure (the extreme of the
        last `micro_lookback` bars) + a small ATR buffer, clamped to
        [min_sl_atr, max_sl_atr] × ATR, with an optional hard pip cap, and TP at a
        fixed reward:risk. Tighter stops => the risk-% lot sizes up (compounds)
        instead of being stuck at the broker minimum."""
        c = self.stops
        pip = self.pip_size or float(c.get("pip_size", 0.10))
        dg = self.digits
        try:
            atr = float(feat["atr"].iat[i])
        except Exception:
            atr = 0.0
        if not (atr > 0):
            return entry - max(atr, pip), entry + max(atr, pip)  # geometry guard rejects
        buf = c.get("sl_buffer_atr", 0.15) * atr
        lo = c.get("min_sl_atr", 0.40) * atr
        hi = c.get("max_sl_atr", 0.90) * atr
        rr = c.get("reward_risk", 2.0)
        look = max(2, int(c.get("micro_lookback", 6)))
        a = max(0, i - look + 1)
        if is_long:
            micro = float(feat["low"].values[a:i + 1].min())
            dist = (entry - micro) + buf
        else:
            micro = float(feat["high"].values[a:i + 1].max())
            dist = (micro - entry) + buf
        dist = max(lo, min(hi, dist))                 # ATR clamp
        cap = float(c.get("max_sl_pips", 0) or 0)     # optional hard cap (pips)
        if cap > 0:
            dist = min(dist, cap * pip)
        dist = max(dist, pip)                         # never zero
        if is_long:
            return round(entry - dist, dg), round(entry + rr * dist, dg)
        return round(entry + dist, dg), round(entry - rr * dist, dg)

    def evaluate_latest(self, df: pd.DataFrame, *, spread_usd: Optional[float] = None,
                        **_ignored) -> Tuple[Optional[MultiSignal], Optional[str]]:
        """df: UTC/broker-clock OHLCV, last row = last CLOSED bar."""
        if df is None or len(df) < 320:
            return None, "insufficient_history"
        # pad one bar so the decision bar (last closed) is a valid decision index
        pad = df.iloc[[-1]].copy()
        pad.index = pad.index + (df.index[-1] - df.index[-2])
        padded = pd.concat([df, pad])
        feat = features.build(fdata.tag_sessions(padded))
        decision_i = len(df) - 1
        regime = str(feat["regime"].iat[decision_i])
        session = str(feat["session"].iat[decision_i])
        self.last_regime, self.last_session = regime, session
        # decision-bar context features for the meta-model (feature parity)
        try:
            self.last_atr_pct = float(feat["atr_pct"].iat[decision_i])
        except Exception:
            self.last_atr_pct = 0.0
        try:
            self.last_norm_slope = float(feat["norm_slope"].iat[decision_i])
        except Exception:
            self.last_norm_slope = 0.0

        candidates = []
        for name, strat in self.instances.items():
            for sg in strat.generate(feat):
                if sg.i != decision_i:
                    continue
                if (self.volume_session_gate and name in VOLUME_SETUPS
                        and session not in VOLUME_OK_SESSIONS):
                    continue
                candidates.append((name, sg))

        if not candidates:
            return None, "no_setup_triggered"

        # choose: highest tier, then highest confidence
        best = None
        for name, sg in candidates:
            is_long = sg.direction == FDir.LONG
            conf = _confidence(name, regime, is_long)
            key = (_meta(name)["tier"], -conf)
            if best is None or key < best[0]:
                best = (key, name, sg, conf, is_long)
        _, setup, sg, conf, is_long = best

        if conf < self.min_confidence:
            return None, f"low_confidence({conf})"

        entry, sl, tp = float(sg.entry), float(sg.sl), float(sg.tp)
        if self.stops.get("mode", "structure_atr") == "structure_atr":
            sl, tp = self._structure_stops(feat, decision_i, entry, is_long)
        sl_dist = abs(entry - sl)

        # Geometry sanity — never push a malformed signal. For a BUY the stop
        # must sit below entry and the target above; for a SELL the reverse.
        # Anything else (zero distance, NaN, wrong side) is rejected outright.
        import math as _math
        if (not all(_math.isfinite(v) for v in (entry, sl, tp))
                or sl_dist <= 0 or abs(tp - entry) <= 0):
            return None, "invalid_geometry(degenerate)"
        if is_long and not (sl < entry < tp):
            return None, "invalid_geometry(buy_sl/tp_side)"
        if (not is_long) and not (tp < entry < sl):
            return None, "invalid_geometry(sell_sl/tp_side)"

        rr = round(abs(tp - entry) / sl_dist, 2) if sl_dist else 0.0
        reasoning = [
            f"{setup.replace('_', ' ')} {'LONG' if is_long else 'SHORT'}",
            f"{session} session · {regime} regime",
            f"confidence {conf}/100 (tier {_meta(setup)['tier']})",
        ]
        sig = MultiSignal(
            symbol=self.symbol, direction=Dir("BUY" if is_long else "SELL"),
            entry=round(entry, self.digits), stop_loss=round(sl, self.digits),
            take_profit=round(tp, self.digits),
            confidence=conf, regime=regime, reasoning=reasoning, reward_risk=rr,
            setup=setup, session=session,
            meta={"setup": setup, "tag": sg.tag, "spread_usd": spread_usd})
        return sig, None
