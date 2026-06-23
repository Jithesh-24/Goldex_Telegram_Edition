"""
Adaptive risk engine — the 5-layer survival + sizing model.

Philosophy: harness, not harden. There is exactly ONE hard stop in the whole bot
(Layer 5, the emergency breaker). Everything else flexes, scales, and breathes
back up as conditions recover. No daily full-day halt, no position-count cap, no
max-trades-per-day throttle.

  Layer 1  Portfolio heat .... total OPEN risk <= heat_cap_pct of equity
  Layer 2  Correlation caps ... OPEN risk per cluster <= that cluster's cap
  Layer 3  Drawdown scaling ... risk multiplier falls as equity drops below its
                                 high-water mark, and RESTORES as it recovers:
                                   0-3% DD -> 1.00x   3-5% -> 0.75x
                                   5-8% DD -> 0.50x   8%+  -> 0.25x
  Layer 4  Strategy cooldown .. 3 losses in a row on a (setup x symbol) benches
                                 ONLY that combo for a cooldown, then auto re-arms.
  Layer 5  Emergency breaker ... the only full stop: daily DD >= cap, broker down,
                                 abnormal spread, or execution failure. Should be
                                 extremely rare.

Adaptive sizing (Layer 1b): risk_$ = equity * base% * ddScale * conviction, then
clamped to the Layer-1 and Layer-2 headroom (reduce-to-fit, not reject), and
floored — if it can't fit even the minimum, the trade is skipped. Lots are never
fixed: they compound as equity grows. The conversion of risk_$ -> lot is done by
the Executor (which knows the symbol's tick value); this module owns the $ budget.
"""
from __future__ import annotations

import datetime as dt
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

from . import clusters


# --------------------------------------------------------------------------- #
# Config container (filled from config.json "risk_engine" block, with defaults)
# --------------------------------------------------------------------------- #
@dataclass
class RiskConfig:
    base_risk_pct: float = 1.5          # per-trade base, % of equity (compounds)
    conviction_min: float = 1.0         # conviction multiplier floor
    conviction_max: float = 1.0         # ceiling (>1 only once a p-table exists)
    portfolio_heat_pct: float = 6.0     # Layer 1
    cluster_caps: dict = field(default_factory=dict)   # Layer 2 overrides
    # Layer 3 drawdown scaling ladder: list of (dd_pct_threshold, multiplier),
    # ascending; first row is the no-drawdown baseline.
    dd_ladder: tuple = ((0.0, 1.0), (3.0, 0.75), (5.0, 0.50), (8.0, 0.25))
    min_risk_pct: float = 0.30          # smallest trade worth taking (heat floor)
    # Layer 4
    cooldown_losses: int = 3
    cooldown_minutes: int = 360         # bench a losing (setup x symbol) this long
    # Layer 5 emergency breaker
    emergency_daily_dd_pct: float = 10.0
    emergency_spread_mult: float = 4.0  # live spread > this x rolling median = abort


@dataclass
class OpenRisk:
    """A currently-open position's risk footprint, for heat accounting."""
    cluster: str
    risk_usd: float


@dataclass
class SizeDecision:
    ok: bool
    target_risk_usd: float = 0.0
    dd_scale: float = 1.0
    reason: str = ""


# --------------------------------------------------------------------------- #
# Layer 4 — per-(setup x symbol) cooldown book
# --------------------------------------------------------------------------- #
class CooldownBook:
    """Benches ONE strategy/symbol combo after N consecutive losses, then auto
    re-arms after the cooldown. A loss anywhere else never touches it — surgical,
    not a blanket de-risk (blanket size-cuts after losses BACKFIRED in testing)."""

    def __init__(self, cfg: RiskConfig):
        self.cfg = cfg
        self.streak: Dict[str, int] = {}        # key -> consecutive losses
        self.until: Dict[str, str] = {}         # key -> ISO time benched until

    @staticmethod
    def key(setup: str, symbol: str) -> str:
        return f"{setup}@{symbol}"

    def record(self, setup: str, symbol: str, won: bool,
               now: Optional[dt.datetime] = None) -> None:
        now = now or dt.datetime.utcnow()
        k = self.key(setup, symbol)
        if won:
            self.streak[k] = 0
            self.until.pop(k, None)
            return
        self.streak[k] = self.streak.get(k, 0) + 1
        if self.streak[k] >= self.cfg.cooldown_losses:
            self.until[k] = (now + dt.timedelta(minutes=self.cfg.cooldown_minutes)).isoformat()

    def blocked(self, setup: str, symbol: str,
                now: Optional[dt.datetime] = None) -> Tuple[bool, str]:
        now = now or dt.datetime.utcnow()
        k = self.key(setup, symbol)
        ts = self.until.get(k)
        if not ts:
            return False, ""
        try:
            if now < dt.datetime.fromisoformat(ts):
                return True, f"cooldown: {setup} benched until {ts[11:16]} ({self.streak.get(k,0)} losses)"
        except ValueError:
            pass
        # expired -> re-arm
        self.until.pop(k, None)
        self.streak[k] = 0
        return False, ""

    def to_dict(self) -> dict:
        return {"streak": self.streak, "until": self.until}

    def load(self, d: dict) -> None:
        if not d:
            return
        self.streak = {str(k): int(v) for k, v in (d.get("streak") or {}).items()}
        self.until = {str(k): str(v) for k, v in (d.get("until") or {}).items()}


# --------------------------------------------------------------------------- #
# The engine
# --------------------------------------------------------------------------- #
class RiskEngine:
    def __init__(self, cfg: RiskConfig):
        self.cfg = cfg
        self.cooldown = CooldownBook(cfg)

    # --- Layer 3 ----------------------------------------------------------- #
    def dd_scale(self, equity: float, peak_equity: float) -> Tuple[float, float]:
        """Return (multiplier, dd_pct). Drawdown is measured from the all-time
        high-water mark, so the scale-down persists through a bleed and restores
        as new highs are made."""
        if peak_equity <= 0:
            return 1.0, 0.0
        dd_pct = max(0.0, 100.0 * (peak_equity - equity) / peak_equity)
        mult = self.cfg.dd_ladder[0][1]
        for thr, m in self.cfg.dd_ladder:
            if dd_pct >= thr:
                mult = m
        return float(mult), dd_pct

    # --- Layer 5 ----------------------------------------------------------- #
    def emergency(self, *, equity: float, day_start_equity: float,
                  broker_ok: bool = True, spread: Optional[float] = None,
                  spread_median: Optional[float] = None,
                  exec_failure: bool = False) -> Tuple[bool, str]:
        """The ONLY full halt. Returns (halt, reason)."""
        if not broker_ok:
            return True, "broker/account unreachable"
        if exec_failure:
            return True, "execution failure (order_send)"
        if (spread is not None and spread_median and spread_median > 0
                and spread > self.cfg.emergency_spread_mult * spread_median):
            return True, (f"abnormal spread {spread:.5f} > "
                          f"{self.cfg.emergency_spread_mult:.0f}x median {spread_median:.5f}")
        if day_start_equity > 0:
            ddp = 100.0 * (day_start_equity - equity) / day_start_equity
            if ddp >= self.cfg.emergency_daily_dd_pct:
                return True, f"daily drawdown {ddp:.1f}% >= {self.cfg.emergency_daily_dd_pct:.0f}%"
        return False, ""

    # --- Layers 1 + 2 + 1b sizing ----------------------------------------- #
    def size(self, *, equity: float, peak_equity: float, cluster: str,
             open_risks: List[OpenRisk], conviction: float = 1.0) -> SizeDecision:
        """Compute the $ risk budget for a new trade in `cluster`, after drawdown
        scaling (L3), portfolio-heat headroom (L1) and cluster headroom (L2).
        Reduce-to-fit, not reject, down to a sensible floor."""
        if equity <= 0:
            return SizeDecision(False, reason="no equity")
        dds, dd_pct = self.dd_scale(equity, peak_equity)
        conv = max(self.cfg.conviction_min, min(self.cfg.conviction_max, conviction))
        base = equity * (self.cfg.base_risk_pct / 100.0) * dds * conv

        total_open = sum(r.risk_usd for r in open_risks)
        cluster_open = sum(r.risk_usd for r in open_risks if r.cluster == cluster)
        head_total = max(0.0, equity * (self.cfg.portfolio_heat_pct / 100.0) - total_open)
        cap_pct = clusters.cluster_cap_pct(cluster, self.cfg.cluster_caps)
        head_cluster = max(0.0, equity * (cap_pct / 100.0) - cluster_open)

        risk = min(base, head_total, head_cluster)
        floor = equity * (self.cfg.min_risk_pct / 100.0)
        if risk < floor:
            if head_total < floor:
                return SizeDecision(False, dd_scale=dds,
                                    reason=f"portfolio heat full ({total_open/equity*100:.1f}% open)")
            return SizeDecision(False, dd_scale=dds,
                                reason=f"{cluster} cluster heat full ({cluster_open/equity*100:.1f}%/{cap_pct:.1f}%)")
        return SizeDecision(True, target_risk_usd=round(risk, 2), dd_scale=dds,
                            reason=(f"risk ${risk:.2f} (base {self.cfg.base_risk_pct}%"
                                    f"x{dds:.2f}dd{('x%.2f' % conv) if conv != 1 else ''}, "
                                    f"heat {total_open/equity*100:.1f}/{self.cfg.portfolio_heat_pct:.0f}%, "
                                    f"{cluster} {cluster_open/equity*100:.1f}/{cap_pct:.1f}%)"))


def config_from(d: dict) -> RiskConfig:
    """Build RiskConfig from a config.json 'risk_engine' dict (all keys optional)."""
    d = d or {}
    rc = RiskConfig()
    for f in ("base_risk_pct", "conviction_min", "conviction_max",
              "portfolio_heat_pct", "min_risk_pct", "cooldown_losses",
              "cooldown_minutes", "emergency_daily_dd_pct", "emergency_spread_mult"):
        if f in d:
            setattr(rc, f, type(getattr(rc, f))(d[f]))
    if "cluster_caps" in d and isinstance(d["cluster_caps"], dict):
        rc.cluster_caps = dict(d["cluster_caps"])
    if "dd_ladder" in d:
        rc.dd_ladder = tuple((float(a), float(b)) for a, b in d["dd_ladder"])
    return rc
