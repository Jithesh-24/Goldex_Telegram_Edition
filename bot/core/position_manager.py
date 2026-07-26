"""
Position manager — harness the move.

Audit evidence: the old bot was set-and-forget (fixed SL/TP, no management). It
capped winners at a fixed 2R AND gave back ~1-in-4 winners that had gone >=+1R
before reversing. Replacing the fixed TP with a TRAILING stop (lock breakeven at
+1R, then trail behind the move, no fixed TP) ~tripled expectancy, lifted win-rate
35->50% and halved drawdown across every symbol, robustly across trail distances.

This module owns the open trade after entry:
  * tracks MFE/MAE (so we can finally MEASURE give-back live),
  * Stage 1 protect: at +arm_r R, move SL to breakeven (+ a spread buffer),
  * Stage 2 ride: trail SL trail_r R behind the running extreme, ratchet-only,
  * cut-if-true-reversal: exit on an opposite regime flip / displacement.

The pure decision math (desired_sl / exit checks) is unit-tested; the MT5 apply
(modify SL, close) goes through the Executor.
"""
from __future__ import annotations

import datetime as dt
from dataclasses import dataclass, field, asdict
from typing import Optional, Tuple


@dataclass
class ManagedPosition:
    ticket: int
    symbol: str
    direction: str            # BUY / SELL
    entry: float
    risk: float               # SL distance in price (1R), > 0
    sid: int = 0              # journal signal id
    setup: str = ""
    cluster: str = ""
    risk_usd: float = 0.0     # $ risked at entry (for heat accounting)
    opened_at: str = ""
    cur_sl: float = 0.0
    be_armed: bool = False
    peak_price: float = 0.0   # best price seen in our favour
    mfe_r: float = 0.0        # max favourable excursion, in R
    mae_r: float = 0.0        # max adverse excursion, in R (positive number)
    lock_armed: bool = False  # broker SL has been pushed to breakeven (outage-proof)
    volume: float = 0.0
    partial1_done: bool = False
    tf: str = ""

    def to_dict(self) -> dict:
        return asdict(self)


def is_buy(pos: ManagedPosition) -> bool:
    return pos.direction.upper() == "BUY"


def fav_r(pos: ManagedPosition, price: float) -> float:
    """Favourable excursion in R at `price` (negative = currently adverse)."""
    if pos.risk <= 0:
        return 0.0
    return ((price - pos.entry) if is_buy(pos) else (pos.entry - price)) / pos.risk


def update_excursion(pos: ManagedPosition, price: float) -> float:
    """Update peak/MFE/MAE from a fresh price. Returns current favourable R."""
    f = fav_r(pos, price)
    pos.mfe_r = max(pos.mfe_r, f)
    pos.mae_r = max(pos.mae_r, -f)
    if pos.peak_price == 0.0:
        pos.peak_price = price
    else:
        pos.peak_price = max(pos.peak_price, price) if is_buy(pos) else min(pos.peak_price, price)
    return f


def desired_sl(pos: ManagedPosition, price: float, *, arm_r: float = 1.0,
               trail_r: float = 0.75, be_buffer: float = 0.0) -> Optional[float]:
    """The SL we WANT given the current price, or None if no improvement.

    Stage 1: once favourable >= arm_r, lock breakeven (entry +/- be_buffer toward
    profit). Stage 2: trail trail_r * risk behind the running extreme. The stop
    only ever ratchets in the profitable direction (never loosens)."""
    f = fav_r(pos, price)
    if f < arm_r and not pos.be_armed:
        return None                                   # not yet armed
    buy = is_buy(pos)
    be_level = pos.entry + be_buffer if buy else pos.entry - be_buffer
    if buy:
        trail_level = pos.peak_price - trail_r * pos.risk
        cand = max(be_level, trail_level)
        improved = cand > pos.cur_sl + 1e-12
        return round(cand, 10) if improved else None
    else:
        trail_level = pos.peak_price + trail_r * pos.risk
        cand = min(be_level, trail_level)
        improved = cand < pos.cur_sl - 1e-12
        return round(cand, 10) if improved else None


def reversal_exit(pos: ManagedPosition, regime: str) -> Tuple[bool, str]:
    """Cut the trade if the regime has flipped against it (a true reversal), per
    the user's 'exit only if it's truly a reversal'. Conservative: only acts on a
    decisive opposite TREND label, not on noise."""
    R = (regime or "").upper()
    if is_buy(pos) and R == "TRENDING_DOWN":
        return True, "regime flipped TRENDING_DOWN against long"
    if (not is_buy(pos)) and R == "TRENDING_UP":
        return True, "regime flipped TRENDING_UP against short"
    return False, ""


class PositionManager:
    """Applies the trailing/BE/reversal plan to live MT5 positions via Executor."""

    def __init__(self, executor, *, arm_r: float = 1.0, trail_r: float = 0.75,
                 be_buffer_frac: float = 0.05, reversal_exit_on: bool = True,
                 gb_arm_r: float = 0.6, gb_frac: float = 0.40,
                 be_lock_r: float = 0.45,
                 cluster_configs: Optional[dict] = None,
                 log=lambda m: None):
        self.ex = executor
        self.arm_r = float(arm_r)
        self.trail_r = float(trail_r)
        self.be_buffer_frac = float(be_buffer_frac)   # buffer as frac of risk
        self.reversal_exit_on = bool(reversal_exit_on)
        self.gb_arm_r = float(gb_arm_r)
        self.gb_frac = float(gb_frac)
        # be_lock_r: push the BROKER stop to breakeven this early (in R), DECOUPLED
        # from the trail (arm_r). Live audit (48 trades): 27% of losers went green
        # (>=0.4R) then round-tripped to a full -1R because protection only armed at
        # 0.8R. Locking BE at ~0.45R turned expectancy -0.12R -> ~breakeven without
        # choking runners (the trail still only engages later at arm_r).
        self.be_lock_r = float(be_lock_r)
        self.cluster_configs = cluster_configs or {}
        self.log = log

    def _cfg_for(self, pos: ManagedPosition) -> dict:
        """Return exit config for this position's cluster."""
        return self.cluster_configs.get(pos.cluster, {})

    def manage(self, pos: ManagedPosition, *, price: float,
               regime: str = "", digits: int = 5) -> str:
        """Advance one position by one tick. Returns an action tag for logging:
        '', 'BE', 'TRAIL', or 'EXIT:<reason>'. Caller persists `pos` after."""
        cfg = self._cfg_for(pos)
        gb_arm = cfg.get("give_back_arm_r", self.gb_arm_r)
        gb_frac = cfg.get("give_back_frac", self.gb_frac)
        arm_r   = cfg.get("arm_r", self.arm_r)
        trail_r = cfg.get("trail_r", self.trail_r)
        be_lock_r = cfg.get("be_lock_r", self.be_lock_r)

        f = update_excursion(pos, price)

        # --- Partial close (NEW) ---
        partial1_r = cfg.get("partial1_r", 0.0)
        partial1_pct = cfg.get("partial1_pct", 0.0)
        if partial1_r > 0 and partial1_pct > 0 and pos.mfe_r >= partial1_r:
            if not getattr(pos, "partial1_done", False):
                min_vol = 0.01
                vol = getattr(pos, "volume", 0.0) or min_vol
                close_vol = round(vol * partial1_pct, 2)
                close_vol = max(close_vol, min_vol)
                if self.ex.partial_close(pos.ticket, close_vol):
                    pos.partial1_done = True
                    # Move SL to 1R to lock profit on remainder
                    be = pos.entry + pos.risk if is_buy(pos) else pos.entry - pos.risk
                    self.ex.modify_sl(pos.ticket, round(be, digits))
                    pos.cur_sl = round(be, digits)
                    # reduce our managed volume
                    pos.volume = round(vol - close_vol, 2)
                    self.log(f"[PARTIAL1] #{pos.ticket} {pos.symbol} "
                             f"closed {close_vol:.2f}lot at {pos.mfe_r:.2f}R, SL->1R")

        # give-back exit (primary profit-securer): peaked >= gb_arm and has now
        # retraced gb_frac of that peak -> bank the rest before it round-trips.
        # Disable give-back exit if a partial profit-take has already been completed,
        # allowing the trailing stop to manage the remaining runner for maximum upside.
        if (not getattr(pos, "partial1_done", False) and gb_arm > 0 and pos.mfe_r >= gb_arm
                and f <= pos.mfe_r * (1.0 - gb_frac)):
            if self.ex.close(pos.ticket):
                self.log(f"[EXIT] #{pos.ticket} {pos.symbol} {pos.direction} — give-back "
                         f"(peak {pos.mfe_r:.2f}R -> {f:.2f}R, banked)")
                return f"EXIT:giveback({pos.mfe_r:.2f}R)"

        # broker-side BE lock (ROUND-TRIP + OUTAGE INSURANCE): once peaked
        # >= be_lock_r (EARLY, ~0.45R), push the REAL stop to breakeven+buffer so a
        # green trade can't decay into a full -1R loss (the #1 expectancy leak in the
        # live audit) and a disconnect/crash can't turn a winner into a loser. This
        # is DECOUPLED from the trail: we do NOT set be_armed here, so the ride
        # (desired_sl) still only engages at the later arm_r — runners keep room.
        buf = self.be_buffer_frac * pos.risk
        if (be_lock_r > 0 and not pos.lock_armed and pos.mfe_r >= be_lock_r):
            be = round(pos.entry + buf if is_buy(pos) else pos.entry - buf, digits)
            improves = (be > pos.cur_sl) if is_buy(pos) else (be < pos.cur_sl)
            if improves and self.ex.modify_sl(pos.ticket, be):
                pos.cur_sl = be
                pos.lock_armed = True
                self.log(f"[LOCK] #{pos.ticket} {pos.symbol} broker SL -> breakeven "
                         f"(peak {pos.mfe_r:.2f}R @ {be_lock_r:.2f}R lock, round-trip-proof)")

        if self.reversal_exit_on:
            cut, why = reversal_exit(pos, regime)
            if cut and self.ex.close(pos.ticket):
                self.log(f"[EXIT] #{pos.ticket} {pos.symbol} {pos.direction} — {why} "
                         f"(MFE {pos.mfe_r:.2f}R)")
                return f"EXIT:{why}"

        new_sl = desired_sl(pos, price, arm_r=arm_r, trail_r=trail_r,
                            be_buffer=buf)
        if new_sl is None:
            return ""
        was_armed = pos.be_armed
        new_sl = round(new_sl, digits)
        if self.ex.modify_sl(pos.ticket, new_sl):
            pos.cur_sl = new_sl
            if not was_armed:
                pos.be_armed = True
                self.log(f"[BE] #{pos.ticket} {pos.symbol} SL->{new_sl} (breakeven, +{arm_r:.1f}R)")
                return "BE"
            self.log(f"[TRAIL] #{pos.ticket} {pos.symbol} SL->{new_sl} "
                     f"(MFE {pos.mfe_r:.2f}R)")
            return "TRAIL"
        return ""
