"""
Multi-symbol M30 automated trader.

The spine of the redesigned bot. Every closed M30 bar, for each symbol in the
roster, it runs that symbol's strategy set (the loose, evidence-seeded basket),
and when a setup fires it:
  1. sizes + places a REAL market order via Executor (dry-run until armed),
  2. fires a Telegram mirror alert so you can copy it on your own account,
  3. journals the trade,
and on every cycle it reconciles positions that have closed (SL/TP hit) and
alerts you with the realised P&L.

Safety envelope (Medium): <=3 concurrent positions, per-trade risk cap, a daily
loss halt and a balance floor — a SURVIVAL floor so a loose bot can't blow the
demo before we have logs to tighten it from. Strategy selectivity is loose on
purpose; we tighten from the daily log reviews, not up front.

Run:  python -m bot.run --multi        (dry-run unless config arms it)
"""
from __future__ import annotations

import datetime as dt
import json
import os
import time
from dataclasses import dataclass, field
from typing import Dict, List, Optional

try:
    import MetaTrader5 as mt5
except Exception:  # pragma: no cover
    mt5 = None
import pandas as pd

from .multi_engine import MultiEngine
from .executor import Executor
from .journal import Journal
from .telegram_client import TelegramClient
from .runlog import RunLog

_TF = {"M5": "TIMEFRAME_M5", "M15": "TIMEFRAME_M15", "M30": "TIMEFRAME_M30",
       "H1": "TIMEFRAME_H1", "H4": "TIMEFRAME_H4"}

# Logical instrument -> the name prefixes brokers use for it. The resolver matches
# the connected broker's actual symbol list against these, so the SAME roster runs
# on any broker/account without hardcoding one broker's naming (GOLD.i# on XM,
# XAUUSD elsewhere, US100Cash#/NAS100/USTEC for the Nasdaq, etc.).
INSTRUMENTS: Dict[str, List[str]] = {
    "gold":   ["XAUUSD", "GOLD"],
    "nas100": ["US100", "NAS100", "USTEC", "USTECH", "NDX", "NAS"],
    "dow":    ["US30", "DJ30", "WS30", "DOW", "US30"],
    "sp500":  ["US500", "SPX500", "SP500", "SPX"],
    "dax":    ["GER40", "GER30", "DE40", "DE30", "DAX"],
    "gbpusd": ["GBPUSD"],
    "eurusd": ["EURUSD"],
    "usdjpy": ["USDJPY"],
}
_MONTHS = ("JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG",
           "SEP", "OCT", "NOV", "DEC")

# Loose-first roster keyed by LOGICAL instrument (resolved to the broker's real
# symbol at startup). Seeded from the per-symbol robust map (goldex-edge-map) plus
# a few extras for coverage; we trim it down from the daily log reviews.
DEFAULT_ROSTER: Dict[str, List[str]] = {
    "gold":   ["ema20_reclaim_scalp", "tick_volume_confirmation", "bos_continuation",
               "asian_range_breakout", "vwap_volume_continuation"],
    "nas100": ["ny_open_momentum", "rsi_pullback_trend", "bos_continuation",
               "vwap_continuation", "fair_value_gap", "tick_volume_confirmation"],
    "dow":    ["tick_volume_expansion", "vwap_volume_continuation", "asian_range_breakout",
               "trend_pullback", "tick_volume_confirmation"],
    "sp500":  ["bos_continuation", "fair_value_gap", "asian_range_breakout",
               "ema20_reclaim_scalp"],
    "dax":    ["bos_continuation", "vwap_continuation", "fair_value_gap",
               "asian_range_breakout"],
    "gbpusd": ["range_reversal", "bos_continuation", "vwap_continuation"],
    "eurusd": ["bos_continuation", "vwap_continuation", "range_reversal"],
    "usdjpy": ["bos_continuation", "trend_pullback", "vwap_continuation"],
}


@dataclass
class SymbolCtx:
    symbol: str
    engine: MultiEngine
    digits: int
    point: float
    last_bar: Optional[pd.Timestamp] = None


@dataclass
class TradeRef:
    ticket: int
    symbol: str
    direction: str
    lot: float
    entry: float


class MultiTrader:
    def __init__(self, cfg: dict, *, dry_run: Optional[bool] = None, mode: str = "auto"):
        if mt5 is None:
            raise RuntimeError("MetaTrader5 not installed on this machine.")
        # "auto"   = the executing auto-trader (start_bot.bat)
        # "signal" = the Telegram signal edition (start_bot_telegram.bat): no orders,
        #            emits only the single best signal at a time for manual trading.
        self.mode = "signal" if mode == "signal" else "auto"
        self.cfg = cfg
        mc = cfg.get("multi_trader", {})
        self.tf = mc.get("timeframe", "M30")
        self.poll = int(mc.get("poll_seconds", 30))
        self.history = int(mc.get("history_bars", 500))
        self.risk_pct = float(mc.get("risk_pct", 2.0))
        self.min_conf = int(mc.get("min_confidence", 45))
        self.daily_loss_pct = float(mc.get("daily_loss_halt_pct", 10.0))
        self.floor_pct = float(mc.get("balance_floor_pct", 45.0))
        env = mc.get("envelope", {})
        self.dry_run = mc.get("dry_run", True) if dry_run is None else dry_run

        if not mt5.initialize():
            raise RuntimeError(f"MT5 initialize failed: {mt5.last_error()}")

        self.executor = Executor(
            max_open_positions=int(env.get("max_open_positions", 3)),
            max_risk_pct=float(env.get("max_risk_pct", 6.0)),
            dry_run=self.dry_run)

        # account FIRST, so logs + journal can be namespaced per account.
        acc = self.executor.account()
        self.login = acc.login if acc else 0
        self.is_demo = acc.is_demo if acc else True

        # Telegram exists ONLY in the signal edition. The auto-trader has ZERO
        # Telegram dependency — it just trades and writes its log. No token needed.
        if self.mode == "signal":
            tg = cfg.get("telegram", {})
            token = (tg.get("bot_token") or os.environ.get("TELEGRAM_BOT_TOKEN")
                     or self._read_token())
            self.chat_id = tg.get("chat_id", "")
            self.tg = TelegramClient(token, proxy=tg.get("proxy", "")) if token else None
        else:
            self.chat_id = ""
            self.tg = None

        # SEPARATE records per account + mode: the live trader logs under
        # data/logs/live/<login>/ and its own journal_live_<login>.db, so it never
        # mixes with the signal edition (python -m bot.run -> data/logs/, journal.db)
        # or with a different account you switch to later.
        tag = str(self.login) if self.login else "unknown"
        sub = "signal" if self.mode == "signal" else "live"
        self.rlog = RunLog(os.path.join(self._data_dir(), "logs", sub, tag))
        self.journal = Journal(f"journal_{sub}_{tag}.db")

        roster = mc.get("roster", DEFAULT_ROSTER)
        stops = {"mode": "strategy"}   # keep the strategy's own SL/TP — matches what we backtested
        all_names = [s.name for s in (mt5.symbols_get() or [])]
        self.symbols: Dict[str, SymbolCtx] = {}
        for key, setups in roster.items():
            concrete = self._resolve(key, all_names)
            if not concrete:
                self.rlog.write(f"[SKIP] '{key}': no matching symbol on {self._broker_name()}")
                continue
            info = mt5.symbol_info(concrete)
            if info is None:
                self.rlog.write(f"[SKIP] '{key}' -> {concrete}: no symbol_info")
                continue
            eng = MultiEngine(symbol=concrete, setups=setups, min_confidence=self.min_conf,
                              stops=stops, digits=info.digits, pip_size=info.point)
            self.symbols[concrete] = SymbolCtx(concrete, eng, info.digits, info.point)
            if concrete.upper() != str(key).upper():
                self.rlog.write(f"[RESOLVE] '{key}' -> {concrete}")

        self.tracked: Dict[int, TradeRef] = {}
        self.day = dt.date.today().isoformat()
        self.day_start_balance = acc.balance if acc else 0.0
        self.start_balance = self.day_start_balance
        self.halted = False
        # Telegram control: start PAUSED so trading only begins when you send
        # /start, and can be /stop-ped any time without killing the process.
        self.paused = False             # auto-trader trades on launch; close window = stop
        self._stop = False
        self._pending_sig = None        # signal-mode: the one live signal we're tracking
        # broker server clock vs UTC — normalise live bars so session tagging
        # (London/NY/Asia, defined in UTC) is correct on any broker/DST.
        cfg_off = mc.get("broker_utc_offset", None)
        self._cfg_offset = cfg_off
        self.utc_offset = int(cfg_off) if cfg_off is not None else self._detect_offset()
        self.rlog.write(f"[CLOCK] broker UTC offset {self.utc_offset:+d}h "
                        f"({'config' if cfg_off is not None else 'auto-detected'})")

    # -- helpers ------------------------------------------------------------ #
    def _data_dir(self):
        return os.path.normpath(os.path.join(os.path.dirname(__file__), "..", "data"))

    def _read_token(self):
        p = os.path.normpath(os.path.join(os.path.dirname(__file__), "..", ".telegram_token"))
        try:
            return open(p).read().strip()
        except Exception:
            return ""

    def notify(self, text: str):
        if self.tg and self.chat_id:
            self.tg.send_message(self.chat_id, text)

    def _broker_name(self) -> str:
        ti = mt5.terminal_info()
        return getattr(ti, "company", None) or getattr(ti, "name", None) or "this broker"

    @staticmethod
    def _clean(name: str) -> str:
        return "".join(ch for ch in name.upper() if ch.isalnum())

    def _resolve(self, key: str, all_names: List[str]) -> Optional[str]:
        """Map a roster key to a concrete tradeable symbol on the connected broker.
        An exact symbol name is used as-is; otherwise the key is treated as a
        logical instrument and matched against the broker's symbol list."""
        # exact name already on this broker? use it.
        if key in all_names and mt5.symbol_select(key, True):
            return key
        patterns = INSTRUMENTS.get(str(key).lower())
        if patterns is None:
            # unknown key that isn't a real symbol — try it as a bare prefix
            patterns = [self._clean(key)]
        best, best_score = None, -1e9
        for name in all_names:
            cn = self._clean(name)
            if not any(cn.startswith(p) for p in patterns):
                continue
            score = -0.1 * len(name)
            up = name.upper()
            if "-" in name or any(m in up for m in _MONTHS):
                score -= 100              # expiry-dated future, not the spot/cash
            if "CASH" in up:
                score += 5
            if name.endswith("#"):
                score += 2
            info = mt5.symbol_info(name)
            if info is None:
                score -= 50
            elif info.trade_mode == getattr(mt5, "SYMBOL_TRADE_MODE_FULL", 4):
                score += 10
            if score > best_score:
                best, best_score = name, score
        if best and mt5.symbol_select(best, True):
            return best
        return None

    def _detect_offset(self) -> int:
        """Broker server clock minus UTC, in whole hours, from the freshest tick.
        Falls back to 0 if no fresh tick is available (market closed at startup)."""
        import time as _t
        probes = list(self.symbols) + ["EURUSD", "EURUSD#", "GBPUSD#", "XAUUSD"]
        freshest = None
        for sym in probes:
            t = mt5.symbol_info_tick(sym)
            if t and getattr(t, "time", 0):
                if freshest is None or t.time > freshest:
                    freshest = t.time
        if not freshest:
            return 0
        server_wall = dt.datetime.utcfromtimestamp(freshest)
        off = round((server_wall - dt.datetime.utcnow()).total_seconds() / 3600)
        return off if -12 <= off <= 14 else 0

    def _bars(self, symbol: str) -> Optional[pd.DataFrame]:
        tf = getattr(mt5, _TF[self.tf])
        r = mt5.copy_rates_from_pos(symbol, tf, 0, self.history + 2)
        if r is None or len(r) == 0:
            return None
        df = pd.DataFrame(r)
        df["time"] = pd.to_datetime(df["time"], unit="s")
        df = df.rename(columns={"tick_volume": "volume"}).set_index("time").sort_index()
        df = df[["open", "high", "low", "close", "volume"]].iloc[:-1]   # drop forming bar
        if self.utc_offset:
            # server wall-clock -> UTC, so UTC-defined sessions tag correctly
            df.index = df.index - pd.Timedelta(hours=self.utc_offset)
        return df[~df.index.duplicated(keep="first")]

    def _spread(self, symbol: str) -> Optional[float]:
        t = mt5.symbol_info_tick(symbol)
        return round(float(t.ask - t.bid), 5) if t else None

    # -- core --------------------------------------------------------------- #
    def _roll_day(self):
        today = dt.date.today().isoformat()
        if today != self.day:
            acc = self.executor.account()
            self.day = today
            self.day_start_balance = acc.balance if acc else self.day_start_balance
            self.halted = False
            if self._cfg_offset is None:        # re-detect for DST changes
                self.utc_offset = self._detect_offset()
            self.rlog.write(f"[DAY] new session {today}; day-start "
                            f"${self.day_start_balance:.2f}; UTC offset {self.utc_offset:+d}h")

    def _safety_ok(self) -> bool:
        acc = self.executor.account()
        if not acc:
            return False
        if acc.equity <= self.start_balance * (self.floor_pct / 100.0):
            if not self.halted:
                self.notify(f"⛔ <b>CAPITAL FLOOR</b> — equity ${acc.equity:.2f} ≤ "
                            f"{self.floor_pct:.0f}% of start ${self.start_balance:.2f}. "
                            f"All new trades halted.")
                self.rlog.write("[HALT] balance floor hit")
            self.halted = True
        day_loss = acc.equity - self.day_start_balance
        if day_loss <= -self.day_start_balance * (self.daily_loss_pct / 100.0):
            if not self.halted:
                self.notify(f"⛔ <b>DAILY LOSS HALT</b> — down ${-day_loss:.2f} "
                            f"({self.daily_loss_pct:.0f}% of day-start). Stopping for today.")
                self.rlog.write("[HALT] daily loss halt")
            self.halted = True
        return not self.halted

    def _reconcile(self):
        """Detect tracked positions that have closed (SL/TP) and alert with P&L."""
        live = {p.ticket for p in self.executor.open_positions()}
        for ticket in list(self.tracked):
            if ticket in live:
                continue
            ref = self.tracked.pop(ticket)
            profit = self._closed_profit(ticket)
            emoji = "✅" if (profit or 0) >= 0 else "🔻"
            self.notify(f"{emoji} <b>Closed {ref.symbol} {ref.direction}</b> "
                        f"({ref.lot} lot) — P&L <b>${profit:+.2f}</b>")
            self.rlog.write(f"[CLOSED] #{ticket} {ref.symbol} {ref.direction} "
                            f"P&L ${profit:+.2f}")

    def _closed_profit(self, ticket: int) -> float:
        try:
            deals = mt5.history_deals_get(position=ticket)
            return round(sum(d.profit + d.swap + d.commission for d in (deals or [])), 2)
        except Exception:
            return 0.0

    def _scan(self, ctx: SymbolCtx):
        df = self._bars(ctx.symbol)
        if df is None or len(df) < 2:
            return
        newbar = df.index[-1]
        if ctx.last_bar == newbar:
            return                       # this closed bar already judged
        ctx.last_bar = newbar
        spread = self._spread(ctx.symbol)
        sig, reject = ctx.engine.evaluate_latest(df, spread_usd=spread)
        if sig is None:
            return
        if not self._safety_ok():
            self.rlog.write(f"[{ctx.symbol}] signal withheld — safety halt active")
            return
        self._take(ctx, sig, df.index[-1], spread)

    def _take(self, ctx: SymbolCtx, sig, bar_time, spread):
        sl_dist = abs(sig.entry - sig.stop_loss)      # strategy's stop DISTANCE
        res = self.executor.place(
            symbol=ctx.symbol, direction=sig.direction.value,
            sl_dist=sl_dist, rr=sig.reward_risk, ref_entry=sig.entry,
            balance=self.executor.account().balance, risk_pct=self.risk_pct,
            comment=f"{self.tf}:{sig.setup}")
        if not res.ok:
            self.rlog.write(f"[{ctx.symbol}] {sig.direction.value} {sig.setup} "
                            f"REJECTED: {res.reason}")
            return
        sid = self.journal.add_signal(
            bar_time=bar_time, symbol=ctx.symbol, direction=sig.direction.value,
            entry=res.entry, stop_loss=res.sl, take_profit=res.tp,
            sl_pips=abs(res.entry - res.sl) / ctx.point,
            tp_pips=abs(res.tp - res.entry) / ctx.point,
            reward_risk=sig.reward_risk, confidence=sig.confidence, regime=sig.regime,
            lot=res.lot, dollar_risk=res.risk_usd, dollar_reward=res.risk_usd * sig.reward_risk,
            ladder_level=0, balance_at=self.executor.account().balance,
            reasoning=" | ".join(sig.reasoning), setup=f"{self.tf}:{sig.setup}")
        tag = "🟡 DRY-RUN" if res.dry_run else "🟢 LIVE"
        self.notify(
            f"{tag} <b>{ctx.symbol} {sig.direction.value}</b> · {sig.setup}\n"
            f"Entry <b>{res.entry}</b>  SL <b>{res.sl}</b>  TP <b>{res.tp}</b>\n"
            f"Lot {res.lot}  risk ${res.risk_usd:.2f} ({res.risk_pct:.1f}%)  RR 1:{sig.reward_risk}\n"
            f"{sig.session} · {sig.regime} · conf {sig.confidence}/100  (#{sid})")
        self.rlog.write(f"[{tag}] {ctx.symbol} {sig.direction.value} {sig.setup} "
                        f"entry={res.entry} sl={res.sl} tp={res.tp} "
                        f"lot={res.lot} risk=${res.risk_usd:.2f}")
        if not res.dry_run and res.ticket:
            self.tracked[res.ticket] = TradeRef(res.ticket, ctx.symbol,
                                                sig.direction.value, res.lot, res.entry)

    # -- signal edition (manual trading: one best signal at a time) --------- #
    @staticmethod
    def _winprob(sig) -> int:
        """Rank for picking the single best signal = the engine's confidence score
        (its win-probability proxy, built from setup tier + regime alignment).
        Refine later with backtested per-setup win rates."""
        return int(sig.confidence)

    def _signal_cycle(self):
        """Evaluate every symbol; if a signal is already live, just track it to
        resolution (one at a time). Otherwise emit ONLY the single best signal."""
        if self._pending_sig:
            self._check_signal_outcome()
            if self._pending_sig:
                return                       # still open — hold; one signal at a time
        fired = []
        for ctx in self.symbols.values():
            df = self._bars(ctx.symbol)
            if df is None or len(df) < 2:
                continue
            newbar = df.index[-1]
            if ctx.last_bar == newbar:
                continue
            ctx.last_bar = newbar            # mark seen (best-of-cycle, no queue)
            sig, _ = ctx.engine.evaluate_latest(df, spread_usd=self._spread(ctx.symbol))
            if sig is not None:
                fired.append((ctx, sig, newbar))
        if not fired:
            return
        ctx, sig, bar = max(fired, key=lambda x: self._winprob(x[1]))
        others = len(fired) - 1
        self._emit_signal(ctx, sig, bar, others)

    def _emit_signal(self, ctx, sig, bar, others: int):
        sid = self.journal.add_signal(
            bar_time=bar, symbol=ctx.symbol, direction=sig.direction.value,
            entry=sig.entry, stop_loss=sig.stop_loss, take_profit=sig.take_profit,
            sl_pips=abs(sig.entry - sig.stop_loss) / ctx.point,
            tp_pips=abs(sig.take_profit - sig.entry) / ctx.point,
            reward_risk=sig.reward_risk, confidence=sig.confidence, regime=sig.regime,
            lot=0.0, dollar_risk=0.0, dollar_reward=0.0, ladder_level=0,
            balance_at=0.0, reasoning=" | ".join(sig.reasoning),
            setup=f"{self.tf}:{sig.setup}")
        self._pending_sig = {"sid": sid, "symbol": ctx.symbol,
                             "dir": sig.direction.value, "sl": sig.stop_loss,
                             "tp": sig.take_profit, "digits": ctx.digits,
                             "rr": sig.reward_risk}
        pick = f"  (best of {others + 1})" if others else ""
        self.notify(
            f"📡 <b>SIGNAL #{sid} — {ctx.symbol} {sig.direction.value}</b>{pick}\n"
            f"Entry <b>{sig.entry}</b>  SL <b>{sig.stop_loss}</b>  TP <b>{sig.take_profit}</b>\n"
            f"RR 1:{sig.reward_risk} · {sig.session} · {sig.regime} · conf {sig.confidence}/100\n"
            f"<i>Trade this manually. Next signal comes after this one resolves.</i>")
        self.rlog.write(f"[SIGNAL] #{sid} {ctx.symbol} {sig.direction.value} {sig.setup} "
                        f"entry={sig.entry} sl={sig.stop_loss} tp={sig.take_profit} "
                        f"conf={sig.confidence} (best of {others + 1})")

    def _check_signal_outcome(self):
        """Resolve the pending signal by live price: TP or SL touched -> notify and
        free the slot for the next best signal."""
        p = self._pending_sig
        tick = mt5.symbol_info_tick(p["symbol"])
        if tick is None:
            return
        price = tick.bid if p["dir"] == "BUY" else tick.ask
        win = (price >= p["tp"]) if p["dir"] == "BUY" else (price <= p["tp"])
        loss = (price <= p["sl"]) if p["dir"] == "BUY" else (price >= p["sl"])
        if not (win or loss):
            return
        status, mark = ("WIN", "✅") if win else ("LOSS", "🔻")
        try:
            self.journal.set_outcome(p["sid"], status,
                                     p.get("rr", 1.0) if win else -1.0, 0.0)
        except Exception:
            pass
        self.notify(f"{mark} <b>SIGNAL #{p['sid']} {p['symbol']} {status}</b> "
                    f"(price {round(price, p['digits'])}). Watching for the next setup.")
        self.rlog.write(f"[RESULT] #{p['sid']} {p['symbol']} {status} @ {price}")
        self._pending_sig = None

    def run(self):
        if self.mode == "signal":
            return self._run_signal()
        return self._run_auto()

    def _run_auto(self):
        """Autonomous auto-trader. No Telegram, no remote control: launching starts
        trading, closing the window stops it. Everything goes to the run log."""
        acc = self.executor.account()
        mode = "DRY-RUN (no orders sent)" if self.dry_run else "LIVE ORDERS"
        self.rlog.write(f"[BOOT] AUTO {self.tf} trader — {mode} — "
                        f"account {acc.login} ({'demo' if acc.is_demo else 'REAL'}) "
                        f"${acc.balance:.2f} — symbols: {', '.join(self.symbols)} — RUNNING")
        while not self._stop:
            try:
                self._roll_day()
                self._reconcile()
                for ctx in self.symbols.values():
                    self._scan(ctx)
            except Exception as e:
                self.rlog.write(f"[ERROR] loop: {e}")
            time.sleep(self.poll)

    def _run_signal(self):
        """Telegram signal edition: no orders, no command polling (so it shares the
        bot token with the auto-trader). Emits one best signal at a time."""
        acc = self.executor.account()
        self.rlog.write(f"[BOOT] SIGNAL edition {self.tf} — account {acc.login} "
                        f"({'demo' if acc.is_demo else 'REAL'}) — "
                        f"symbols: {', '.join(self.symbols)}")
        self.notify(f"📡 <b>Goldex signal edition {self.tf}</b> running — "
                    f"{len(self.symbols)} symbols.\nYou'll get the single best setup at "
                    f"a time to trade manually; the next comes after it resolves.")
        while not self._stop:
            try:
                self._roll_day()
                self._signal_cycle()
            except Exception as e:
                self.rlog.write(f"[ERROR] signal loop: {e}")
            time.sleep(self.poll)


def load_config() -> dict:
    """Load bot/config.json, falling back to bot/config.example.json on a fresh
    clone (config.json is gitignored). The roster also defaults in code, so the
    bot still runs even with a minimal config."""
    here = os.path.dirname(__file__)
    real = os.path.normpath(os.path.join(here, "..", "config.json"))
    example = os.path.normpath(os.path.join(here, "..", "config.example.json"))
    path = real if os.path.exists(real) else example
    with open(path) as f:
        cfg = json.load(f)
    cfg.setdefault("multi_trader", {}).setdefault("roster", DEFAULT_ROSTER)
    return cfg


def main(argv=None):
    import sys
    argv = argv if argv is not None else sys.argv[1:]
    mode = "signal" if "--signal" in argv else "auto"
    # signal edition never trades; auto-trader is dry-run unless --live.
    dry = True if mode == "signal" else ("--live" not in argv)
    t = MultiTrader(load_config(), dry_run=dry, mode=mode)
    if "--once" in argv:
        # inspection pass: evaluate every symbol, print what WOULD fire, no orders
        acc = t.executor.account()
        print(f"account {acc.login} ({'demo' if acc.is_demo else 'REAL'}) "
              f"${acc.balance:.2f} · open {acc.open_positions} · {len(t.symbols)} symbols")
        for sym, ctx in t.symbols.items():
            df = t._bars(sym)
            if df is None or len(df) < 2:
                print(f"  {sym:11} no bars"); continue
            sig, reject = ctx.engine.evaluate_latest(df, spread_usd=t._spread(sym))
            if sig is None:
                print(f"  {sym:11} {len(df)} bars d={ctx.digits} -> {reject}")
            else:
                print(f"  {sym:11} SIGNAL {sig.direction.value} {sig.setup} "
                      f"entry={sig.entry} sl={sig.stop_loss} tp={sig.take_profit} "
                      f"conf={sig.confidence}")
        return
    t.run()


if __name__ == "__main__":
    main()
