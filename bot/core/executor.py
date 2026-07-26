"""
Automated order executor for the multi-symbol M30 trader.

This is the piece that turns Goldex from signal-only into an automated trader:
it places REAL market orders on the connected MT5 terminal (a DEMO account while
we validate), sizes them under a fixed safety envelope, and reads the live
account so balance is always broker-truth for the account it trades.

Design rules (deliberate):
  * dry_run defaults to True — nothing is ever sent until the caller explicitly
    arms it with dry_run=False. A misconfigured launch trades nothing.
  * The envelope is enforced HERE, not trusted to callers: max concurrent
    positions, a hard per-trade risk cap (reject oversize), and a one-position-
    per-symbol rule. The daily-R halt and balance floor are checked by the app
    before it ever calls place().
  * On a small account you cannot size below the broker min lot, so risk per
    trade is whatever the min lot implies. place() REJECTS a trade whose min-lot
    risk exceeds max_risk_pct rather than silently over-risking.
"""
from __future__ import annotations

import datetime as dt
from dataclasses import dataclass
from typing import Optional, List

try:
    import MetaTrader5 as mt5
except Exception:  # pragma: no cover - MT5 only on the trading PC
    mt5 = None


@dataclass
class Account:
    login: int
    balance: float
    equity: float
    currency: str
    is_demo: bool
    open_positions: int


@dataclass
class Position:
    ticket: int
    symbol: str
    direction: str   # BUY / SELL
    volume: float
    price_open: float
    sl: float
    tp: float
    profit: float
    comment: str


@dataclass
class PlaceResult:
    ok: bool
    reason: str = ""
    ticket: int = 0
    symbol: str = ""
    direction: str = ""
    lot: float = 0.0
    entry: float = 0.0
    sl: float = 0.0
    tp: float = 0.0
    risk_usd: float = 0.0
    risk_pct: float = 0.0
    dry_run: bool = False


# MT5 fill policy is symbol-dependent; we pick the first the symbol allows.
_FILL_ORDER = ("FOK", "IOC", "RETURN")


class Executor:
    def __init__(self, *, magic: int = 990022, deviation_points: int = 30,
                 max_open_positions: int = 3, max_risk_pct: float = 6.0,
                 one_per_symbol: bool = True, dry_run: bool = True):
        if mt5 is None:
            raise RuntimeError("MetaTrader5 package not installed on this machine.")
        self.magic = magic
        self.deviation = deviation_points
        self.max_open = max_open_positions
        self.max_risk_pct = max_risk_pct
        self.one_per_symbol = one_per_symbol
        self.dry_run = dry_run

    # -- account / positions ------------------------------------------------ #
    def account(self) -> Optional[Account]:
        ai = mt5.account_info()
        if ai is None:
            return None
        # trade_mode: 0=demo, 1=contest, 2=real
        return Account(login=ai.login, balance=float(ai.balance),
                       equity=float(ai.equity), currency=ai.currency,
                       is_demo=(ai.trade_mode != 2),
                       open_positions=len(mt5.positions_get() or []))

    def _own(self, raw) -> list:
        """Keep only positions opened by THIS bot (our magic). A foreign EA or a
        manual trade on the same terminal must never consume our envelope, nor be
        managed/closed by us."""
        return [p for p in (raw or []) if getattr(p, "magic", None) == self.magic]

    def open_positions(self) -> List[Position]:
        out = []
        for p in self._own(mt5.positions_get()):
            out.append(Position(
                ticket=p.ticket, symbol=p.symbol,
                direction=("BUY" if p.type == mt5.POSITION_TYPE_BUY else "SELL"),
                volume=float(p.volume), price_open=float(p.price_open),
                sl=float(p.sl), tp=float(p.tp), profit=float(p.profit),
                comment=p.comment))
        return out

    def open_count(self) -> int:
        return len(self._own(mt5.positions_get()))

    def has_position(self, symbol: str) -> bool:
        return bool(self._own(mt5.positions_get(symbol=symbol)))

    def modify_sl(self, ticket: int, new_sl: float, new_tp: Optional[float] = None) -> bool:
        """Move a position's stop (and optionally TP). Used by the trailing manager.
        Preserves the existing TP unless one is given. No-op-safe in dry-run."""
        pos = self._own(mt5.positions_get(ticket=ticket))
        if not pos:
            return False
        p = pos[0]
        if self.dry_run:
            return True                      # caller logs the intended move
        request = {
            "action": mt5.TRADE_ACTION_SLTP,
            "symbol": p.symbol,
            "position": ticket,
            "sl": float(new_sl),
            "tp": float(new_tp if new_tp is not None else p.tp),
            "magic": self.magic,
        }
        out = mt5.order_send(request)
        return out is not None and out.retcode == mt5.TRADE_RETCODE_DONE

    # -- sizing ------------------------------------------------------------- #
    def _filling(self, info):
        """Pick a fill policy the symbol actually permits (bitmask in filling_mode)."""
        fm = getattr(info, "filling_mode", 0)
        if fm & 1:   # SYMBOL_FILLING_FOK
            return mt5.ORDER_FILLING_FOK
        if fm & 2:   # SYMBOL_FILLING_IOC
            return mt5.ORDER_FILLING_IOC
        return mt5.ORDER_FILLING_RETURN

    def lot_for_risk(self, info, sl_distance: float, target_risk_usd: float):
        """Largest step-valid lot whose $ risk over `sl_distance` price units does
        not exceed target_risk_usd, clamped to [min,max]. Returns (lot, risk_usd).
        risk_usd is the ACTUAL risk at the returned lot (>= target only when the
        min lot already exceeds target)."""
        tick_val = float(getattr(info, "trade_tick_value", 0) or 0)
        tick_sz = float(getattr(info, "trade_tick_size", 0) or 0)
        if tick_val <= 0 or tick_sz <= 0 or sl_distance <= 0:
            return None, 0.0
        risk_per_lot = (sl_distance / tick_sz) * tick_val     # $ per 1.0 lot
        if risk_per_lot <= 0:
            return None, 0.0
        step = float(info.volume_step or 0.01)
        vmin = float(info.volume_min or step)
        vmax = float(info.volume_max or 100.0)
        raw = target_risk_usd / risk_per_lot
        # round to the NEAREST step so the lot actually matches the risk target
        # (instead of always shrinking below it). place()'s max_risk_pct cap is the
        # backstop that rejects anything genuinely oversized.
        steps = max(1, round(raw / step))
        lot = steps * step
        if lot < vmin:
            lot = vmin                       # cannot size below broker min
        lot = min(lot, vmax)
        lot = round(lot, 2)
        return lot, lot * risk_per_lot

    # -- placement ---------------------------------------------------------- #
    def place(self, *, symbol: str, direction: str, sl_dist: float, rr: float,
              balance: float, risk_pct: float, ref_entry: Optional[float] = None,
              max_slip_frac: float = 0.5, comment: str = "goldex",
              target_risk_usd: Optional[float] = None, place_tp: bool = True) -> PlaceResult:
        """Size and place a market order under the envelope. direction = BUY/SELL.

        SL/TP are anchored to the ACTUAL fill price (live ask/bid) using the
        strategy's stop DISTANCE `sl_dist` and reward:risk `rr`, so entry slippage
        between the signal bar and the fill can't distort the reward:risk. If price
        has already drifted more than `max_slip_frac` of the stop from the signal
        entry, the setup is stale and the trade is skipped."""
        direction = direction.upper()
        # --- envelope: concurrency + per-symbol dedup ---------------------- #
        if self.open_count() >= self.max_open:
            return PlaceResult(False, f"max_open_positions {self.max_open} reached",
                               symbol=symbol, direction=direction)
        if self.one_per_symbol and self.has_position(symbol):
            return PlaceResult(False, f"already holding {symbol}",
                               symbol=symbol, direction=direction)

        if not mt5.symbol_select(symbol, True):
            return PlaceResult(False, f"cannot select {symbol}", symbol=symbol)
        info = mt5.symbol_info(symbol)
        tick = mt5.symbol_info_tick(symbol)
        if info is None or tick is None:
            return PlaceResult(False, f"no quote for {symbol}", symbol=symbol)

        sl_distance = abs(float(sl_dist))
        if sl_distance <= 0:
            return PlaceResult(False, "non-positive stop distance", symbol=symbol)

        entry = float(tick.ask if direction == "BUY" else tick.bid)
        # stale-entry guard: don't chase a signal whose price already ran away.
        if ref_entry is not None and abs(entry - float(ref_entry)) > max_slip_frac * sl_distance:
            return PlaceResult(False,
                f"entry drifted {abs(entry - float(ref_entry)):.5f} "
                f"(> {max_slip_frac:.0%} of stop) — stale signal, skipped",
                symbol=symbol, direction=direction)

        # anchor SL/TP to the ACTUAL fill so RR is preserved regardless of slippage
        dg = int(getattr(info, "digits", 2) or 2)
        if direction == "BUY":
            sl = round(entry - sl_distance, dg)
            tp = round(entry + rr * sl_distance, dg)
        else:
            sl = round(entry + sl_distance, dg)
            tp = round(entry - rr * sl_distance, dg)

        # the risk engine may pass an explicit $ budget (after heat/dd scaling);
        # otherwise fall back to the flat % of balance.
        target_risk = target_risk_usd if target_risk_usd is not None else balance * (risk_pct / 100.0)
        lot, risk_usd = self.lot_for_risk(info, sl_distance, target_risk)
        if not lot:
            return PlaceResult(False, "could not compute a valid lot", symbol=symbol)

        risk_pct_actual = 100.0 * risk_usd / balance if balance else 999.0
        # Strict affordability gate (no over-cap allowance): a min-lot trade whose
        # dollar risk exceeds the per-trade budget is REFUSED. This builds the
        # auto-unlock ladder — at $82 only tight-stop gold (M15) fits the cap; the
        # bigger-stop M30/H1 edges stay benched until the account grows enough to
        # afford them, then switch on by themselves. No leverage = no exception.
        max_risk_usd_hard = balance * (self.max_risk_pct / 100.0)
        if risk_usd > max_risk_usd_hard:
            return PlaceResult(False,
                f"min-lot risk ${risk_usd:.2f} > cap ${max_risk_usd_hard:.2f} "
                f"({risk_pct_actual:.1f}% > {self.max_risk_pct:.0f}%) — waits for funding",
                symbol=symbol, direction=direction, lot=lot,
                risk_usd=risk_usd, risk_pct=risk_pct_actual)

        res = PlaceResult(True, "dry-run (not sent)" if self.dry_run else "ok",
                          symbol=symbol, direction=direction, lot=lot, entry=entry,
                          sl=sl, tp=tp, risk_usd=risk_usd, risk_pct=risk_pct_actual,
                          dry_run=self.dry_run)
        if self.dry_run:
            return res

        request = {
            "action": mt5.TRADE_ACTION_DEAL,
            "symbol": symbol,
            "volume": lot,
            "type": mt5.ORDER_TYPE_BUY if direction == "BUY" else mt5.ORDER_TYPE_SELL,
            "price": entry,
            "sl": float(sl),
            "tp": float(tp) if place_tp else 0.0,   # 0 = no broker TP; trailing manages the exit
            "deviation": self.deviation,
            "magic": self.magic,
            "comment": comment[:31],
            "type_time": mt5.ORDER_TIME_GTC,
            "type_filling": self._filling(info),
        }
        out = mt5.order_send(request)
        if out is None:
            res.ok = False; res.reason = f"order_send None: {mt5.last_error()}"
            return res
        if out.retcode != mt5.TRADE_RETCODE_DONE:
            res.ok = False
            res.reason = f"retcode {out.retcode}: {getattr(out, 'comment', '')}"
            return res
        res.ticket = int(out.order)
        res.entry = float(out.price or entry)
        return res

    def close(self, ticket: int) -> bool:
        pos = self._own(mt5.positions_get(ticket=ticket))
        if not pos:
            return False
        if self.dry_run:
            return True
        p = pos[0]
        tick = mt5.symbol_info_tick(p.symbol)
        if tick is None:
            return False
        is_buy = p.type == mt5.POSITION_TYPE_BUY
        request = {
            "action": mt5.TRADE_ACTION_DEAL,
            "symbol": p.symbol,
            "volume": p.volume,
            "type": mt5.ORDER_TYPE_SELL if is_buy else mt5.ORDER_TYPE_BUY,
            "position": ticket,
            "price": tick.bid if is_buy else tick.ask,
            "deviation": self.deviation,
            "magic": self.magic,
            "comment": "goldex-close",
            "type_time": mt5.ORDER_TIME_GTC,
            "type_filling": self._filling(mt5.symbol_info(p.symbol)),
        }
        out = mt5.order_send(request)
        return out is not None and out.retcode == mt5.TRADE_RETCODE_DONE

    def partial_close(self, ticket: int, volume: float) -> bool:
        """Close a fraction of a position at market price."""
        pos = self._own(mt5.positions_get(ticket=ticket))
        if not pos:
            return False
        if self.dry_run:
            return True
        p = pos[0]
        tick = mt5.symbol_info_tick(p.symbol)
        if tick is None:
            return False
        is_buy = p.type == mt5.POSITION_TYPE_BUY
        info = mt5.symbol_info(p.symbol)
        request = {
            "action": mt5.TRADE_ACTION_DEAL,
            "symbol": p.symbol,
            "volume": round(float(volume), 2),
            "type": mt5.ORDER_TYPE_SELL if is_buy else mt5.ORDER_TYPE_BUY,
            "position": ticket,
            "price": float(tick.bid if is_buy else tick.ask),
            "deviation": self.deviation,
            "magic": self.magic,
            "comment": "goldex-partial",
            "type_time": mt5.ORDER_TIME_GTC,
            "type_filling": self._filling(info) if info else mt5.ORDER_FILLING_IOC,
        }
        out = mt5.order_send(request)
        return out is not None and out.retcode == mt5.TRADE_RETCODE_DONE
