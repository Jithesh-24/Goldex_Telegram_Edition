"""
Money management: risk-based dynamic compounding + anti-loss-spiral governor.

Why not the ladder's lots? The "20 Pips Challenge" sheet is a *sequential
fixed-target martingale*: each level demands a bigger lot and assumes you clear
levels in order. On a ~46-53% win-rate edge that loss-spirals (worst observed
streak = 11). So lot size here is risk-based: a fixed % of the CURRENT balance,
which compounds up as the account grows and shrinks as it draws down — the same
"lots grow with the account" feel, without the blow-up. After consecutive
losses we DE-RISK (the opposite of martingale). The ladder is shown only as a
milestone tracker.
"""
from __future__ import annotations
import math
import datetime as dt
from dataclasses import dataclass
from typing import Optional, Tuple

from . import ladder
from .settings import State


@dataclass
class LotPlan:
    lot: float
    dollar_risk: float
    dollar_reward: float
    derisk_factor: float
    value_per_lot: float          # $ lost per 1.0 lot if SL is hit
    sl_pips: float
    tp_pips: float
    note: str


def _round_step(x: float, step: float) -> float:
    return math.floor(x / step) * step


def derisk_factor(consecutive_losses: int, schedule: list[float]) -> float:
    if not schedule:
        return 1.0
    idx = min(consecutive_losses, len(schedule) - 1)
    return float(schedule[idx])


def plan_lot(*, entry: float, stop_loss: float, take_profit: float,
             reward_risk: float, state: State, cfg: dict,
             contract_size: float) -> LotPlan:
    rk = cfg["risk"]
    pip = cfg["trading"]["pip_size"]
    sl_dist = abs(entry - stop_loss)
    tp_dist = abs(take_profit - entry)
    value_per_lot = sl_dist * contract_size            # $ at risk per 1.0 lot
    factor = derisk_factor(state.consecutive_losses, rk["derisk_after_losses"])
    target_risk = state.balance * (rk["base_risk_pct"] / 100.0) * factor

    if factor <= 0 or value_per_lot <= 0:
        return LotPlan(0.0, 0.0, 0.0, factor, value_per_lot,
                       sl_dist / pip, tp_dist / pip,
                       "DE-RISK HALT: too many consecutive losses — sit out.")

    raw_lot = target_risk / value_per_lot
    lot = _round_step(raw_lot, rk["lot_step"])
    lot = max(rk["min_lot"], min(rk["max_lot"], lot))
    dollar_risk = lot * value_per_lot
    dollar_reward = dollar_risk * (reward_risk or 2.0)
    note = f"risk {rk['base_risk_pct']}%×{factor:.2f} of ${state.balance:,.2f}"
    if factor < 1.0:
        note += f" (de-risked after {state.consecutive_losses} losses)"
    return LotPlan(round(lot, 2), round(dollar_risk, 2), round(dollar_reward, 2),
                   factor, round(value_per_lot, 2),
                   round(sl_dist / pip, 1), round(tp_dist / pip, 1), note)


def ladder_reference(balance: float) -> dict:
    lvl = ladder.level_for_balance(balance)
    return {
        "level": lvl["level"],
        "total_levels": ladder.total_levels(),
        "nominal_lot": lvl["lot_size"],
        "level_target_usd": lvl["profit_dollars"],
        "level_end_balance": lvl["ending_balance"],
        "progress": round(ladder.progress_within_level(balance), 2),
    }


# --------------------------------------------------------------------------- #
# Governor — may we push another signal right now?
# --------------------------------------------------------------------------- #
def can_trade(state: State, cfg: dict, now: Optional[dt.datetime] = None,
              news_filter=None, spread_usd: Optional[float] = None) -> Tuple[bool, str]:
    now = now or dt.datetime.utcnow()
    tr, rk = cfg["trading"], cfg["risk"]
    if state.paused:
        return False, "bot is paused (/resume to enable)"
    if news_filter is not None:
        blocked, why = news_filter.blocked(now)
        if blocked:
            return False, why
    max_spread = tr.get("max_spread_usd")
    if max_spread and spread_usd is not None and spread_usd > max_spread:
        return False, f"spread too wide (${spread_usd:.2f} > ${max_spread:.2f})"
    if state.trades_today >= tr["max_trades_per_day"]:
        return False, f"daily cap reached ({tr['max_trades_per_day']} trades)"
    # Daily loss/drawdown halts are OPT-IN: 0 (or null) = disabled, so the bot
    # keeps working the day to recover. Set a negative R / positive % to re-arm.
    halt_r = rk.get("daily_loss_halt_R") or 0
    if halt_r < 0 and state.realized_r_today <= halt_r:
        return False, f"daily loss halt ({state.realized_r_today:.2f}R <= {halt_r}R)"
    halt_pct = rk.get("daily_loss_halt_pct") or 0
    if halt_pct > 0 and state.day_start_balance > 0:
        dd_pct = (state.day_start_balance - state.balance) / state.day_start_balance * 100.0
        if dd_pct >= halt_pct:
            return False, f"daily drawdown halt ({dd_pct:.1f}% >= {halt_pct}%)"
    # Hard CAPITAL FLOOR circuit-breaker: stop signalling entirely if the account
    # has fallen to a floor (% of the starting balance). This is the anti-blow-up
    # backstop — it forces a manual review (/balance to reset) instead of trading
    # a damaged account further down. 0 = disabled.
    floor_pct = rk.get("min_balance_floor_pct") or 0
    if floor_pct > 0 and state.starting_balance > 0:
        floor = state.starting_balance * floor_pct / 100.0
        if state.balance <= floor:
            return False, (f"CAPITAL FLOOR hit: ${state.balance:,.2f} <= "
                           f"{floor_pct:.0f}% of start ${state.starting_balance:,.2f}. "
                           f"Signals halted to prevent blow-up — review, then /balance to reset.")
    if derisk_factor(state.consecutive_losses, rk["derisk_after_losses"]) <= 0:
        return False, f"de-risk halt ({state.consecutive_losses} consecutive losses)"
    if state.last_signal_ts:
        try:
            last = dt.datetime.fromisoformat(state.last_signal_ts)
            gap = (now - last).total_seconds() / 60.0
            if gap < tr["session_cooldown_min"]:
                return False, f"cooldown ({gap:.0f}/{tr['session_cooldown_min']} min since last signal)"
        except ValueError:
            pass
    return True, "ok"
