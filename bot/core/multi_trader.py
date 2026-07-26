"""
Multi-symbol adaptive auto-trader (the redesigned spine).

Every closed bar (per-symbol timeframe), for each instrument in the BOOK, it runs
that instrument's strategy set, HARD-gates the signal on market regime, sizes it
through the adaptive 5-layer risk engine, and places a REAL market order with NO
fixed take-profit — the trade is then handed to the position manager which locks
breakeven, trails the move, and cuts on a true reversal. Every cycle it manages
open trades, reconciles closes (writing back outcome + MFE/MAE), and writes a
heartbeat so silence is a real alarm.

Design (from the full audit, see memory):
  * Awareness   — MFE/MAE + outcome write-back; persistent state; magic-filtered;
                  heartbeat. The bot is never flying blind.
  * Survival    — 5-layer risk engine (heat, correlation caps, drawdown scaling,
                  strategy cooldown, emergency breaker). ONE hard stop only.
  * Harness     — trailing exits (no fixed TP) to capture the move + cut reversals.
  * Edge        — behaviour-matched roster: momentum on indices/gold, mean-
                  reversion on FX; per-symbol timeframe; regime as a hard gate.

Run:  python -m bot.run --multi --live      (LIVE orders; dry-run without --live)
"""
from __future__ import annotations

import datetime as dt
import json
import os
import time
from collections import deque
from dataclasses import dataclass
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
from . import clusters, regime_gate
from . import risk_engine as RE
from . import edge_table
from .meta_model import MetaModel
from .news import NewsFilter
from .position_manager import PositionManager, ManagedPosition

_TF = {"M5": "TIMEFRAME_M5", "M15": "TIMEFRAME_M15", "M30": "TIMEFRAME_M30",
       "H1": "TIMEFRAME_H1", "H4": "TIMEFRAME_H4"}
_TF_MIN = {"M5": 5, "M15": 15, "M30": 30, "H1": 60, "H4": 240}

# Per-cluster trading session windows (UTC hours, inclusive)
# Bot should only take NEW entries during these windows
_SESSION_GATE = {
    "metals":       [(7, 9), (12, 16), (14, 17)],   # London open, NY COMEX, NY PM
    "indices":      [(7, 9), (13, 17)],               # London open, NY session
    "fx_eurgbp":    [(7, 12), (13, 17)],              # London + NY
    "fx_jpy":       [(0, 4), (7, 12)],                # Asian session + London
    "fx_commodity": [(7, 12), (13, 18)],              # London + NY/oil hours
}

def _in_session(cluster: str, now_utc: dt.datetime) -> bool:
    """Returns True if current UTC hour is within a valid session for this cluster."""
    windows = _SESSION_GATE.get(cluster, [])
    if not windows:
        return True  # no gate = always allowed
    h = now_utc.hour
    return any(start <= h < end for start, end in windows)

# Auto-scaling: risk parameters scale as account grows
RISK_TIERS = [
    # (min_balance, max_balance, base_risk_pct, heat_pct, conviction_max)
    # GOLD-only profile: small base% so min-lot (not conviction) governs size at
    # tiny accounts; heat allows ~1 gold trade at $82 (min-lot M15 ~10%). conv_max
    # 3.0 lets the strongest walk-forward regime buckets size up once affordable.
    (0,       300,    3.0, 12.0, 3.0),
    (300,     2000,   3.0, 18.0, 3.0),
    (2000,    10000,  2.5, 15.0, 2.5),
    (10000,   50000,  2.0, 10.0, 2.0),
    (50000,   200000, 1.5, 8.0,  1.8),
    (200000,  999999, 1.0, 6.0,  1.5),
]

# Logical instrument -> broker name prefixes. Same BOOK runs on any broker.
INSTRUMENTS: Dict[str, List[str]] = {
    "gold":   ["XAUUSD", "GOLD"],
    "nas100": ["US100", "NAS100", "USTEC", "USTECH", "NDX", "NAS"],
    "dow":    ["US30", "DJ30", "WS30", "DOW"],
    "sp500":  ["US500", "SPX500", "SP500", "SPX"],
    "dax":    ["GER40", "GER30", "DE40", "DE30", "DAX"],
    "gbpusd": ["GBPUSD"], "eurusd": ["EURUSD"], "usdjpy": ["USDJPY"],
    "gbpjpy": ["GBPJPY"], "eurjpy": ["EURJPY"],
    "audusd": ["AUDUSD"], "usdcad": ["USDCAD"],
}
_MONTHS = ("JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG",
           "SEP", "OCT", "NOV", "DEC")

# Behaviour-matched BOOK (evidence-seeded, see goldex-roster-by-behavior memory):
#   indices + gold  -> momentum/breakout, M30 (DOW/DAX H1)
#   FX majors+crosses -> mean-reversion/fade, H1 (GBPUSD M30 range_reversal kept)
# Each entry = {tf, setups}. Cluster + style are derived (clusters / regime_gate).
DEFAULT_BOOK: Dict[str, dict] = {
    "gold":   {"tf": "M30", "setups": ["ema20_reclaim_scalp", "tick_volume_confirmation",
                                       "bos_continuation", "asian_range_breakout",
                                       "vwap_volume_continuation"]},
    "nas100": {"tf": "M30", "setups": ["bos_continuation", "fair_value_gap",
                                       "vwap_volume_continuation", "tick_volume_confirmation",
                                       "asian_range_breakout"]},
    "sp500":  {"tf": "M30", "setups": ["bos_continuation", "fair_value_gap",
                                       "asian_range_breakout", "ema20_reclaim_scalp"]},
    "dow":    {"tf": "H1",  "setups": ["bos_continuation", "asian_range_breakout",
                                       "trend_pullback", "vwap_volume_continuation"]},
    "dax":    {"tf": "H1",  "setups": ["bos_continuation", "fair_value_gap",
                                       "asian_range_breakout", "vwap_volume_continuation"]},
    "usdjpy": {"tf": "H1",  "setups": ["vwap_reversion", "orb_failure", "range_reversal"]},
    "eurusd": {"tf": "H1",  "setups": ["orb_failure", "range_reversal", "vwap_rejection_scalp"]},
    "gbpusd": {"tf": "M30", "setups": ["range_reversal", "momentum_exhaustion_fade", "orb_failure"]},
    "gbpjpy": {"tf": "H1",  "setups": ["asian_range_breakout", "round_number_reversal",
                                       "ny_reversal", "range_reversal"]},
    "eurjpy": {"tf": "H1",  "setups": ["vwap_reversion", "deep_pullback_recovery"]},
    "audusd": {"tf": "H1",  "setups": ["london_open_momentum", "range_reversal"]},
    "usdcad": {"tf": "H1",  "setups": ["range_reversal", "orb_failure"]},
}


@dataclass
class SymbolCtx:
    symbol: str
    key: str                 # logical roster key (for cluster lookup)
    tf: str                  # per-symbol timeframe
    cluster: str
    engine: MultiEngine
    digits: int
    point: float
    last_bar: Optional[pd.Timestamp] = None
    primed: bool = False


class MultiTrader:
    def __init__(self, cfg: dict, *, dry_run: Optional[bool] = None, mode: str = "auto"):
        if mt5 is None:
            raise RuntimeError("MetaTrader5 not installed on this machine.")
        self.mode = "signal" if mode == "signal" else "auto"
        self.cfg = cfg
        mc = cfg.get("multi_trader", {})
        self.poll = int(mc.get("poll_seconds", 20))
        self.history = int(mc.get("history_bars", 600))
        self.min_conf = int(mc.get("min_confidence", 45))
        self.default_tf = mc.get("timeframe", "M30")     # fallback for flat rosters
        self.dry_run = mc.get("dry_run", True) if dry_run is None else dry_run

        # ---- risk engine + exits config ---------------------------------- #
        rcfg = mc.get("risk_engine", {})
        self.re = RE.RiskEngine(RE.config_from(rcfg))
        # edge_only: trade ONLY walk-forward-proven (setup x regime) buckets, sized
        # by their conviction (edge_table). Unproven buckets are skipped. Set False
        # to instead trade unproven buckets at base risk (conviction 1.0).
        self.edge_only = bool(rcfg.get("edge_only", True))
        self._edge_default = 0.0 if self.edge_only else 1.0
        # entry-selectivity toggles (LOOSE-FIRST methodology: start open, tighten
        # only from LIVE data). regime_gate off = collect data on counter-trend too.
        self.regime_gate_on = bool(mc.get("regime_gate", True))
        ex_cfg = mc.get("exits", {})
        self.place_tp = bool(ex_cfg.get("place_tp", False))   # False = trailing owns exits

        if not mt5.initialize():
            raise RuntimeError(f"MT5 initialize failed: {mt5.last_error()}")

        # executor: keep one-per-symbol; the risk engine (not a count) governs size.
        # Per-trade hard ceiling = the portfolio heat cap, so a broker MIN-LOT that
        # can't size down on a tiny account can never risk more than the whole heat
        # budget in one trade (wide-stop symbols auto-unlock as the account grows).
        self.executor = Executor(
            max_open_positions=int(mc.get("envelope", {}).get("max_open_positions", 50)),
            max_risk_pct=float(self.re.cfg.portfolio_heat_pct),
            one_per_symbol=True, dry_run=self.dry_run)
        # be_lock_r: EARLY breakeven lock (decoupled from the trail) — the live-audit
        # fix for the #1 leak (green trades round-tripping to a full -1R). Trail/
        # give-back/partial still engage LATER so runners keep room. partial1_r set
        # to ~1.0R where live winners actually reach (MFE p90 ~1.3R), not 1.5R+.
        CLUSTER_EXIT_CONFIGS = {
            "metals": {
                # Gold = volatile + quick: lock BE early, trail tight, and bank on a
                # shallow give-back so a fast spike isn't round-tripped. Get in,
                # secure, get out.
                "be_lock_r": 0.45, "arm_r": 0.8, "trail_r": 0.45,
                "give_back_arm_r": 0.9, "give_back_frac": 0.35,
                "partial1_r": 1.0, "partial1_pct": 0.40,
            },
            "indices": {
                "be_lock_r": 0.50, "arm_r": 0.9, "trail_r": 0.60,
                "give_back_arm_r": 1.2, "give_back_frac": 0.30,
                "partial1_r": 1.2, "partial1_pct": 0.50,
            },
            "fx_eurgbp": {
                "be_lock_r": 0.45, "arm_r": 0.8, "trail_r": 0.70,
                "give_back_arm_r": 0.9, "give_back_frac": 0.35,
                "partial1_r": 1.0, "partial1_pct": 0.50,
            },
            "fx_jpy": {
                "be_lock_r": 0.45, "arm_r": 0.9, "trail_r": 0.75,
                "give_back_arm_r": 1.1, "give_back_frac": 0.30,
                "partial1_r": 1.2, "partial1_pct": 0.40,
            },
            "fx_commodity": {
                "be_lock_r": 0.45, "arm_r": 0.8, "trail_r": 0.65,
                "give_back_arm_r": 1.0, "give_back_frac": 0.30,
                "partial1_r": 1.0, "partial1_pct": 0.45,
            },
        }

        self.pm = PositionManager(
            self.executor,
            arm_r=float(ex_cfg.get("arm_r", 0.85)),
            trail_r=float(ex_cfg.get("trail_r", 0.6)),
            be_buffer_frac=float(ex_cfg.get("be_buffer_frac", 0.05)),
            reversal_exit_on=bool(ex_cfg.get("reversal_exit", True)),
            gb_arm_r=float(ex_cfg.get("give_back_arm_r", 1.2)),
            gb_frac=float(ex_cfg.get("give_back_frac", 0.30)),
            be_lock_r=float(ex_cfg.get("be_lock_r", 0.45)),
            cluster_configs=CLUSTER_EXIT_CONFIGS,
            log=lambda m: self.rlog.write(m))
        # manage open trades FASTER than we scan for new ones, so trailing /
        # give-back react to fast moves instead of only every scan poll.
        self.manage_poll = int(mc.get("manage_seconds", 5))

        # --- protective guards: news, spread, stale feed ------------------- #
        guards = mc.get("guards", {})
        self.stale_factor = float(guards.get("stale_bar_factor", 2.5))
        self.spread_gate_mult = float(guards.get("spread_gate_mult", 3.0))
        # news gates NEW entries around high-impact events for the currencies we
        # trade (USD drives gold+indices; majors/crosses add their own legs).
        ncfg = dict(cfg.get("news", {}))
        ncfg.setdefault("enabled", True)
        ncfg.setdefault("currencies", ["USD", "EUR", "GBP", "JPY", "AUD", "CAD"])
        ncfg.setdefault("impacts", ["High"])
        self.news = NewsFilter(os.path.normpath(
            os.path.join(os.path.dirname(__file__), "..", "data")), ncfg)

        acc = self.executor.account()
        self.login = acc.login if acc else 0
        self.is_demo = acc.is_demo if acc else True

        if self.mode == "signal":
            tg = cfg.get("telegram", {})
            token = (tg.get("bot_token") or os.environ.get("TELEGRAM_BOT_TOKEN")
                     or self._read_token())
            self.chat_id = tg.get("chat_id", "")
            self.tg = TelegramClient(token, proxy=tg.get("proxy", "")) if token else None
        else:
            self.chat_id = ""
            self.tg = None

        tag = str(self.login) if self.login else "unknown"
        sub = "signal" if self.mode == "signal" else "live"
        self.rlog = RunLog(os.path.join(self._data_dir(), "logs", sub, tag))
        self.journal = Journal(f"journal_{sub}_{tag}.db")

        # meta-labeling model (secondary P(win) filter + conviction sizer). On by
        # default; falls back to flat/edge_table if the model file is absent.
        self.meta = (MetaModel.load(os.path.join(self._data_dir(), "meta_model.pkl"),
                     log=lambda m: self.rlog.write(m))
                     if mc.get("meta_model", True) else None)
        # Raise the entry bar (clean entries): override the model's baked-in
        # min_pwin from config so only higher-probability signals fire.
        if self.meta is not None and mc.get("min_pwin") is not None:
            self.meta.min_pwin = float(mc["min_pwin"])
            self.rlog.write(f"[META] min_pwin overridden to {self.meta.min_pwin:.2f} (config)")
        # Time-stop (get out — no holding for days): close a trade that has NOT
        # reached the breakeven lock within this many minutes. 0 disables.
        self.max_hold_min = float(mc.get("max_hold_min", 0) or 0)

        # ---- build the book (per-symbol tf/cluster/setups) --------------- #
        book = mc.get("book") or self._book_from_legacy(mc) or DEFAULT_BOOK
        stops = mc.get("stops", {"mode": "strategy"})
        all_names = [s.name for s in (mt5.symbols_get() or [])]
        self.symbols: Dict[str, SymbolCtx] = {}
        for key, spec in book.items():
            spec = spec if isinstance(spec, dict) else {"tf": self.default_tf, "setups": spec}
            tf = spec.get("tf", self.default_tf)
            setups = spec.get("setups", [])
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
            ctx_key = f"{concrete}:{tf}"
            self.symbols[ctx_key] = SymbolCtx(concrete, key, tf, clusters.cluster_of(key),
                                               eng, info.digits, info.point)
            self.rlog.write(f"[BOOK] {key} -> {concrete}  {tf}  cluster={clusters.cluster_of(key)}  "
                            f"setups={','.join(setups)}")

        # ---- portfolio state (persisted; survives restarts) -------------- #
        self.managed: Dict[int, ManagedPosition] = {}
        self.day = dt.date.today().isoformat()
        eq = acc.equity if acc else 0.0
        self.peak_equity = eq
        self._lifetime_peak = eq
        self.day_start_equity = eq
        self.start_balance = acc.balance if acc else 0.0
        self.halted = False
        self.halt_reason = ""
        self._spread_hist: Dict[str, deque] = {}
        self._last_heartbeat = 0.0
        self._stop = False
        self.paused = False
        self._pending_sig = None

        self._portfolio_path = os.path.join(
            self._data_dir(), f"portfolio_{self.mode}_{tag}.json")
        self._load_portfolio()
        # Re-baseline on a FLAT start: if nothing is open, whatever the balance is
        # now IS the baseline — so manually changing the account balance (the user
        # funds it to $82, $500, etc.) is never mistaken for a drawdown. We only
        # keep a persisted high-water / day-start across a restart when trades are
        # actually open (genuine mid-session crash recovery).
        # While FLAT, trading cannot move equity — so any gap between the
        # persisted high-water and the current equity is a deposit / withdrawal,
        # NOT a drawdown. Rebase ALL baselines (incl. lifetime_peak) to the live
        # equity so a manual balance change can't poison the DD-scaling layer
        # (a $184->$82 withdrawal was being read as a permanent 54% drawdown,
        # clamping risk to the x0.10 floor).
        flat = len(self.executor.open_positions()) == 0
        if flat:
            self.rlog.write(f"[REBASE] flat start — baselines reset to ${eq:.2f} "
                            f"(was lifetime_peak ${self._lifetime_peak:.2f}, "
                            f"peak ${self.peak_equity:.2f})")
            self.peak_equity = eq
            self.day_start_equity = eq
            self._lifetime_peak = eq
        self.peak_equity = max(self.peak_equity, eq)
        self._lifetime_peak = max(self._lifetime_peak, eq)

        cfg_off = mc.get("broker_utc_offset", None)
        self._cfg_offset = cfg_off
        self.utc_offset = int(cfg_off) if cfg_off is not None else self._detect_offset()
        self.rlog.write(f"[CLOCK] broker UTC offset {self.utc_offset:+d}h "
                        f"({'config' if cfg_off is not None else 'auto-detected'})")
        self._rebuild_managed()               # adopt any live positions after a restart

    # ---------------------------------------------------------------- helpers #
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

    def _book_from_legacy(self, mc: dict) -> Optional[dict]:
        """Adapt an old flat {'roster': {key:[setups]}} config to the book format
        (global timeframe), so old configs still load."""
        roster = mc.get("roster")
        if not roster:
            return None
        tf = mc.get("timeframe", self.default_tf)
        return {k: {"tf": tf, "setups": v} for k, v in roster.items()}

    def _resolve(self, key: str, all_names: List[str]) -> Optional[str]:
        if key in all_names and mt5.symbol_select(key, True):
            return key
        lookup_key = key.lower()
        for suffix in ["_m5", "_m15", "_m30", "_h1", "_h4"]:
            if lookup_key.endswith(suffix):
                lookup_key = lookup_key[:-len(suffix)]
                break
        patterns = INSTRUMENTS.get(lookup_key)
        if patterns is None:
            patterns = [self._clean(lookup_key)]
        best, best_score = None, -1e9
        for name in all_names:
            cn = self._clean(name)
            if not any(cn.startswith(p) for p in patterns):
                continue
            score = -0.1 * len(name)
            up = name.upper()
            if "-" in name or any(m in up for m in _MONTHS):
                score -= 100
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
        probes = [ctx.symbol for ctx in self.symbols.values()] + ["EURUSD", "EURUSD#", "GBPUSD#", "XAUUSD"]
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

    def _bars(self, symbol: str, tf: str) -> Optional[pd.DataFrame]:
        rates_tf = getattr(mt5, _TF[tf])
        r = mt5.copy_rates_from_pos(symbol, rates_tf, 0, self.history + 2)
        if r is None or len(r) == 0:
            return None
        df = pd.DataFrame(r)
        df["time"] = pd.to_datetime(df["time"], unit="s")
        df = df.rename(columns={"tick_volume": "volume"}).set_index("time").sort_index()
        df = df[["open", "high", "low", "close", "volume"]].iloc[:-1]
        if self.utc_offset:
            df.index = df.index - pd.Timedelta(hours=self.utc_offset)
        return df[~df.index.duplicated(keep="first")]

    def _spread(self, symbol: str) -> Optional[float]:
        t = mt5.symbol_info_tick(symbol)
        if not t:
            return None
        sp = round(float(t.ask - t.bid), 6)
        hist = self._spread_hist.setdefault(symbol, deque(maxlen=200))
        if sp > 0:
            hist.append(sp)
        return sp

    def _spread_median(self, symbol: str) -> Optional[float]:
        hist = self._spread_hist.get(symbol)
        if not hist:
            return None
        s = sorted(hist)
        return s[len(s) // 2]

    def _price(self, symbol: str, direction: str) -> Optional[float]:
        t = mt5.symbol_info_tick(symbol)
        if not t:
            return None
        # mark each side at the price it would CLOSE at (BUY closes on bid)
        return float(t.bid if direction == "BUY" else t.ask)

    def _link_ok(self) -> bool:
        """True only when the terminal is up AND connected to the broker. A dropped
        connection must NOT be read as 'no positions' — that would false-close live
        trades. When down we skip the whole cycle and retry."""
        ti = mt5.terminal_info()
        if ti is None or not getattr(ti, "connected", False):
            return False
        return mt5.account_info() is not None

    # --------------------------------------------------------- persistence #
    def _save_portfolio(self):
        try:
            data = {
                "peak_equity": self.peak_equity,
                "lifetime_peak": self._lifetime_peak,
                "day": self.day,
                "day_start_equity": self.day_start_equity,
                "cooldown": self.re.cooldown.to_dict(),
                "managed": {str(k): v.to_dict() for k, v in self.managed.items()},
            }
            with open(self._portfolio_path, "w", encoding="utf-8") as f:
                json.dump(data, f, indent=2)
        except Exception as e:
            self.rlog.write(f"[WARN] portfolio save failed: {e}")

    def _load_portfolio(self):
        if not os.path.exists(self._portfolio_path):
            return
        try:
            with open(self._portfolio_path, encoding="utf-8") as f:
                d = json.load(f)
            self.peak_equity = float(d.get("peak_equity", self.peak_equity))
            self._lifetime_peak = float(d.get("lifetime_peak", self.peak_equity))
            if d.get("day") == self.day:
                self.day_start_equity = float(d.get("day_start_equity", self.day_start_equity))
            self.re.cooldown.load(d.get("cooldown", {}))
            for k, v in (d.get("managed") or {}).items():
                try:
                    self.managed[int(k)] = ManagedPosition(**v)
                except Exception:
                    pass
            self.rlog.write(f"[STATE] restored peak ${self.peak_equity:.2f}, "
                            f"{len(self.managed)} managed, cooldowns loaded")
        except Exception as e:
            self.rlog.write(f"[WARN] portfolio load failed: {e}")

    def _rebuild_managed(self):
        """After a restart, adopt any of OUR live positions we aren't already
        tracking, so they keep being trailed/managed instead of going zombie."""
        for p in self.executor.open_positions():
            if p.ticket in self.managed:
                continue
            risk = abs(p.price_open - p.sl) if p.sl else 0.0
            tf = "M5"
            setup = ""
            if p.comment and ":" in p.comment:
                parts = p.comment.split(":")
                if len(parts) >= 2:
                    tf = parts[0]
                    setup = parts[1]
            ctx_key = f"{p.symbol}:{tf}"
            ctx = self.symbols.get(ctx_key)
            if not ctx:
                # Fallback to look for any SymbolCtx matching p.symbol
                for k, v in self.symbols.items():
                    if v.symbol == p.symbol:
                        ctx = v
                        tf = v.tf
                        break
            cl = ctx.cluster if ctx else clusters.cluster_of(p.symbol)
            self.managed[p.ticket] = ManagedPosition(
                ticket=p.ticket, symbol=p.symbol, direction=p.direction,
                entry=p.price_open, risk=risk or 1e-9, cur_sl=p.sl,
                cluster=cl, peak_price=p.price_open,
                opened_at=dt.datetime.utcnow().isoformat(timespec="seconds"),
                volume=p.volume, tf=tf, setup=setup)
            self.rlog.write(f"[ADOPT] #{p.ticket} {p.symbol} {p.direction} tf={tf} setup={setup} resumed after restart")
        self._save_portfolio()

    # --------------------------------------------------------------- core #
    def _roll_day(self):
        today = dt.date.today().isoformat()
        if today != self.day:
            acc = self.executor.account()
            self.day = today
            self.day_start_equity = acc.equity if acc else self.day_start_equity
            self.halted = False
            self.halt_reason = ""
            if self._cfg_offset is None:
                self.utc_offset = self._detect_offset()
            self.rlog.write(f"[DAY] new session {today}; day-start equity "
                            f"${self.day_start_equity:.2f}; peak ${self.peak_equity:.2f}")
            self._save_portfolio()

    def _open_risks(self) -> List[RE.OpenRisk]:
        return [RE.OpenRisk(p.cluster, p.risk_usd) for p in self.managed.values()]

    def _emergency_check(self, acc) -> bool:
        """Layer 5. Returns True if trading is halted. Existing trades keep being
        managed (so they stay protected); only NEW entries stop."""
        halt, why = self.re.emergency(
            equity=(acc.equity if acc else 0.0),
            day_start_equity=self.day_start_equity,
            broker_ok=acc is not None, exec_failure=False)
        if halt and not self.halted:
            self.halted = True
            self.halt_reason = why
            self.notify(f"⛔ <b>EMERGENCY BREAKER</b> — {why}. New entries stopped; "
                        f"open trades stay managed.")
            self.rlog.write(f"[EMERGENCY] {why} — new entries halted")
        return self.halted

    def _manage_all(self):
        """Advance every open trade one tick: MFE/MAE, breakeven, trail, reversal."""
        for ticket, pos in list(self.managed.items()):
            ctx = self.symbols.get(f"{pos.symbol}:{pos.tf}")
            if not ctx:
                for k, v in self.symbols.items():
                    if v.symbol == pos.symbol:
                        ctx = v
                        break
            price = self._price(pos.symbol, pos.direction)
            if price is None:
                continue
            regime = ctx.engine.last_regime if ctx else ""
            digits = ctx.digits if ctx else 5
            # Time-stop: if a trade hasn't earned its breakeven lock within the
            # window, it's a dead/slow trade — cut it (no holding for days). A
            # trade that HAS locked BE (lock_armed) is protected, so let it run.
            if (self.max_hold_min > 0 and not pos.lock_armed
                    and self._age_min(pos) >= self.max_hold_min):
                if self.executor.close(pos.ticket):
                    self.rlog.write(f"[TIME-STOP] #{pos.ticket} {pos.symbol} "
                                    f"closed after {self.max_hold_min:.0f}min unproven "
                                    f"(MFE {pos.mfe_r:.2f}R)")
                    continue
            self.pm.manage(pos, price=price, regime=regime, digits=digits)
        self._save_portfolio()

    def _age_min(self, pos) -> float:
        """Minutes since the position opened (from persisted opened_at)."""
        try:
            t0 = dt.datetime.fromisoformat(pos.opened_at)
            return (dt.datetime.utcnow() - t0).total_seconds() / 60.0
        except Exception:
            return 0.0

    def _reconcile(self):
        """Detect closed positions, write back outcome + MFE/MAE, feed the cooldown
        book, and refresh the high-water mark."""
        if mt5.positions_get() is None:
            # link error returns None (NOT an empty tuple) — never treat that as
            # "all positions closed", or a blip would false-close live trades.
            return
        live = {p.ticket for p in self.executor.open_positions()}
        for ticket in list(self.managed):
            if ticket in live:
                continue
            pos = self.managed.pop(ticket)
            profit = self._closed_profit(ticket)
            won = (profit or 0) >= 0
            # realized R is EXACT: $ P&L over the $ risked at entry (not an estimate)
            result_r = (profit / pos.risk_usd) if pos.risk_usd else 0.0
            exit_reason = self._exit_reason(ticket)
            if pos.sid:
                try:
                    self.journal.record_outcome(
                        pos.sid, status=("WIN" if won else "LOSS"),
                        result_r=round(result_r, 2), result_usd=round(profit, 2),
                        mfe_r=round(pos.mfe_r, 2), mae_r=round(pos.mae_r, 2),
                        exit_reason=exit_reason)
                except Exception:
                    pass
            ctx = self.symbols.get(f"{pos.symbol}:{pos.tf}")
            if not ctx:
                for k, v in self.symbols.items():
                    if v.symbol == pos.symbol:
                        ctx = v
                        break
            if ctx and pos.setup:
                self.re.cooldown.record(pos.setup, pos.symbol, won=won)
            emoji = "✅" if won else "\U0001f53b"
            self.notify(f"{emoji} <b>Closed {pos.symbol} {pos.direction}</b> "
                        f"P&L <b>${profit:+.2f}</b> · MFE {pos.mfe_r:.2f}R MAE {pos.mae_r:.2f}R")
            self.rlog.write(f"[CLOSED] #{ticket} {pos.symbol} {pos.direction} "
                            f"P&L ${profit:+.2f} MFE {pos.mfe_r:.2f}R MAE {pos.mae_r:.2f}R "
                            f"via {exit_reason}")
        acc = self.executor.account()
        if acc:
            self.peak_equity = max(self.peak_equity, acc.equity)
            self._lifetime_peak = max(self._lifetime_peak, acc.equity)
        self._save_portfolio()

    def _closed_profit(self, ticket: int) -> float:
        try:
            deals = mt5.history_deals_get(position=ticket)
            return round(sum(d.profit + d.swap + d.commission for d in (deals or [])), 2)
        except Exception:
            return 0.0

    def _exit_reason(self, ticket: int) -> str:
        try:
            deals = mt5.history_deals_get(position=ticket) or []
            for d in reversed(deals):
                cm = (getattr(d, "comment", "") or "").lower()
                if "sl" in cm or "stop" in cm:
                    return "SL/trail"
                if "tp" in cm:
                    return "TP"
            return "closed"
        except Exception:
            return "closed"

    def _scan(self, ctx: SymbolCtx):
        df = self._bars(ctx.symbol, ctx.tf)
        if df is None or len(df) < 2:
            return
        newbar = df.index[-1]
        if ctx.last_bar == newbar:
            return
        if not ctx.primed:
            ctx.last_bar = newbar
            ctx.primed = True
            self.rlog.write(f"[PRIME] {ctx.symbol} {ctx.tf}: synced to {newbar} — "
                            f"waiting for next close")
            return
        ctx.last_bar = newbar
        now_utc = dt.datetime.utcnow()
        if not _in_session(ctx.cluster, now_utc):
            return
        # stale-feed guard: if the latest bar is far older than its own width, the
        # feed is frozen / market effectively closed for this symbol — don't act.
        age_min = (dt.datetime.utcnow() - newbar.to_pydatetime()).total_seconds() / 60.0
        if age_min > self.stale_factor * _TF_MIN[ctx.tf]:
            return
        spread = self._spread(ctx.symbol)
        sig, reject = ctx.engine.evaluate_latest(df, spread_usd=spread)
        if sig is None:
            return

        is_long = sig.direction.value == "BUY"
        # --- Layer-0 entry gates: regime (optional) + cooldown ------------ #
        if self.regime_gate_on:
            ok, why = regime_gate.allowed(sig.setup, sig.regime, is_long)
            if not ok:
                self.rlog.write(f"[{ctx.symbol}] {sig.setup} {sig.direction.value} GATED: {why}")
                return
        blocked, why = self.re.cooldown.blocked(sig.setup, ctx.symbol)
        if blocked:
            self.rlog.write(f"[{ctx.symbol}] {sig.setup} {why}")
            return
        # --- spread gate: skip entries when spread blows out vs its median - #
        med = self._spread_median(ctx.symbol)
        if (med and spread and len(self._spread_hist.get(ctx.symbol, ())) >= 20
                and spread > self.spread_gate_mult * med):
            self.rlog.write(f"[{ctx.symbol}] {sig.setup} SPREAD-SKIP "
                            f"{spread:.5f} > {self.spread_gate_mult:.0f}x median {med:.5f}")
            return
        # --- news gate: block NEW entries around high-impact events -------- #
        nblk, nwhy = self.news.blocked()
        if nblk:
            self.rlog.write(f"[{ctx.symbol}] {sig.setup} NEWS-SKIP: {nwhy}")
            return

        # --- Layer 5: emergency breaker ----------------------------------- #
        acc = self.executor.account()
        if self._emergency_check(acc):
            return

        # --- conviction: meta-model P(win) if available, else edge table --- #
        confluence_boost = ctx.engine.last_confluence_boost
        if self.meta is not None:
            feats = self._meta_features(ctx, sig, df)
            pw = self.meta.pwin(feats)
            if pw < self.meta.min_pwin:
                self.rlog.write(f"[{ctx.symbol}] {sig.setup} META-SKIP "
                                f"P(win) {pw:.2f} < {self.meta.min_pwin:.2f}")
                return
            conv = MetaModel.conviction_from_pwin(
                pw, self.re.cfg.conviction_min, self.re.cfg.conviction_max) * min(1.5, confluence_boost)
            conv = round(min(self.re.cfg.conviction_max, max(self.re.cfg.conviction_min, conv)), 2)
            convtag = f"P(win) {pw:.2f} (conf {confluence_boost:.1f}x)"
        else:
            conv = edge_table.conviction(sig.setup, sig.regime, symbol_key=ctx.key, default=self._edge_default) * min(1.5, confluence_boost)
            conv = round(min(self.re.cfg.conviction_max, max(self.re.cfg.conviction_min, conv)), 2)
            if conv <= 0.0:
                self.rlog.write(f"[{ctx.symbol}] {sig.setup} EDGE-SKIP "
                                f"({sig.regime}: not a walk-forward-proven bucket)")
                return
            convtag = f"{conv:g}x (conf {confluence_boost:.1f}x)"
        self._take(ctx, sig, df.index[-1], conv, convtag)

    def _meta_features(self, ctx: SymbolCtx, sig, df) -> dict:
        """Build the meta-model feature dict — parity with bot/train_meta_model.py."""
        bt = df.index[-1]
        closes = df["close"]
        ret12 = float(closes.iloc[-1] / closes.iloc[-13] - 1.0) if len(closes) >= 13 else 0.0
        return {"sym": ctx.key, "setup": sig.setup, "regime": sig.regime,
                "session": sig.session, "hour": int(bt.hour), "dow": int(bt.dayofweek),
                "long": 1 if sig.direction.value == "BUY" else 0,
                "norm_slope": ctx.engine.last_norm_slope, "atr_pct": ctx.engine.last_atr_pct,
                "ret12": ret12, "rr": float(sig.reward_risk)}

    def _take(self, ctx: SymbolCtx, sig, bar_time, conv: float, convtag: str = ""):
        acc = self.executor.account()
        if not acc:
            return
        sl_dist = abs(sig.entry - sig.stop_loss)
        # --- Layers 1+2+3+1b: adaptive size under heat/cluster/drawdown ---- #
        dec = self.re.size(equity=acc.equity, peak_equity=self._lifetime_peak,
                           cluster=ctx.cluster, open_risks=self._open_risks(),
                           conviction=conv)
        if not dec.ok:
            self.rlog.write(f"[{ctx.symbol}] {sig.setup} {sig.direction.value} "
                            f"SIZE-REJECT: {dec.reason}")
            return

        res = self.executor.place(
            symbol=ctx.symbol, direction=sig.direction.value, sl_dist=sl_dist,
            rr=sig.reward_risk, balance=acc.balance, risk_pct=0.0,
            target_risk_usd=dec.target_risk_usd, place_tp=self.place_tp,
            ref_entry=sig.entry, comment=f"{ctx.tf}:{sig.setup}")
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
            ladder_level=0, balance_at=acc.balance,
            reasoning=" | ".join(sig.reasoning), setup=f"{ctx.tf}:{sig.setup}",
            ticket=res.ticket)

        tag = "\U0001f7e1 DRY-RUN" if res.dry_run else "\U0001f7e2 LIVE"
        self.notify(
            f"{tag} <b>{ctx.symbol} {sig.direction.value}</b> · {sig.setup} ({ctx.tf})\n"
            f"Entry <b>{res.entry}</b>  SL <b>{res.sl}</b>  (trailing, no fixed TP)\n"
            f"Lot {res.lot}  risk ${res.risk_usd:.2f}  {dec.reason}\n"
            f"{sig.session} · {sig.regime} · conf {sig.confidence}/100  (#{sid})")
        self.rlog.write(f"[{tag}] {ctx.symbol} {sig.direction.value} {sig.setup} {ctx.tf} "
                        f"{convtag} · entry={res.entry} sl={res.sl} lot={res.lot} "
                        f"risk=${res.risk_usd:.2f} | {dec.reason}")

        if not res.dry_run and res.ticket:
            self.managed[res.ticket] = ManagedPosition(
                ticket=res.ticket, symbol=ctx.symbol, direction=sig.direction.value,
                entry=res.entry, risk=abs(res.entry - res.sl) or sl_dist,
                sid=sid, setup=sig.setup, cluster=ctx.cluster, risk_usd=res.risk_usd,
                opened_at=dt.datetime.utcnow().isoformat(timespec="seconds"),
                cur_sl=res.sl, peak_price=res.entry, volume=res.lot, tf=ctx.tf)
            self._save_portfolio()

    def _heartbeat(self, acc):
        now = time.time()
        if now - self._last_heartbeat < 60:
            return
        self._last_heartbeat = now
        eq = acc.equity if acc else 0.0
        if acc:
            self._apply_risk_tier(acc.balance)
        heat = sum(p.risk_usd for p in self.managed.values())
        heat_pct = (100 * heat / eq) if eq else 0.0
        dds, ddp = self.re.dd_scale(eq, self._lifetime_peak)
        flag = f" HALTED({self.halt_reason})" if self.halted else ""
        self.rlog.write(f"[HEARTBEAT] eq ${eq:.2f} peak ${self._lifetime_peak:.2f} "
                        f"DD {ddp:.1f}% (x{dds:.2f}) open {len(self.managed)} "
                        f"heat {heat_pct:.1f}%{flag}")

    def _apply_risk_tier(self, balance: float):
        """Auto-scale risk parameters to balance tier. Called on each heartbeat."""
        for mn, mx, base, heat, conv_max in RISK_TIERS:
            if mn <= balance < mx:
                if (abs(self.re.cfg.base_risk_pct - base) > 0.01 or
                        abs(self.re.cfg.portfolio_heat_pct - heat) > 0.01):
                    self.re.cfg.base_risk_pct = base
                    self.re.cfg.portfolio_heat_pct = heat
                    self.re.cfg.conviction_max = conv_max
                    self.executor.max_risk_pct = heat
                    self.rlog.write(f"[TIER] balance ${balance:.0f} → "
                                    f"base {base}% heat {heat}% conv_max {conv_max}x")
                return

    # ----------------------------------------------------------------- run #
    def run(self):
        if self.mode == "signal":
            return self._run_signal()
        return self._run_auto()

    def _run_auto(self):
        acc = self.executor.account()
        mode = "DRY-RUN (no orders)" if self.dry_run else "LIVE ORDERS"
        self.rlog.write(
            f"[BOOT] AUTO adaptive trader — {mode} — account {acc.login} "
            f"({'demo' if acc.is_demo else 'REAL'}) equity ${acc.equity:.2f} — "
            f"{len(self.symbols)} symbols — risk {self.re.cfg.base_risk_pct}% base, "
            f"heat {self.re.cfg.portfolio_heat_pct}% — RUNNING")
        if self.meta is not None:
            self.rlog.write(
                f"[SIZING] meta-model P(win) — skip < {self.meta.min_pwin:.2f}, "
                f"conviction {self.re.cfg.conviction_min:g}x–{self.re.cfg.conviction_max:g}x by P(win); "
                f"regime_gate={'ON' if self.regime_gate_on else 'OFF'}")
        else:
            es = edge_table.summary()
            conv_flat = (self.re.cfg.conviction_min == 1.0 and self.re.cfg.conviction_max == 1.0)
            conv_desc = "FLAT(1x)" if conv_flat else f"press {es['buckets']} proven buckets"
            self.rlog.write(
                f"[SIZING] edge_table · edge_only={'ON' if self.edge_only else 'OFF'} · "
                f"regime_gate={'ON' if self.regime_gate_on else 'OFF'} · conviction={conv_desc}")
        link_down = False
        last_scan = 0.0
        while not self._stop:
            try:
                # connection guard: if the broker link is down, pause ALL work and
                # retry. Never process positions on a dead link (would false-close).
                if not self._link_ok():
                    if not link_down:
                        self.rlog.write("[LINK] terminal/broker disconnected — pausing; "
                                        "open trades stay protected by broker SL. Retrying…")
                        link_down = True
                    try:
                        mt5.initialize()
                    except Exception:
                        pass
                    time.sleep(self.manage_poll)
                    continue
                if link_down:
                    link_down = False
                    self.rlog.write("[LINK] reconnected — re-syncing positions and resuming")
                    self._rebuild_managed()      # adopt/re-sync after the outage
                self._roll_day()
                acc = self.executor.account()
                # FAST lane (every manage_poll): protect/trail/give-back + reconcile
                self._reconcile()
                self._manage_all()
                # SLOW lane (every poll): scan for new entries + news + heartbeat
                now = time.time()
                if now - last_scan >= self.poll:
                    last_scan = now
                    self.news.maybe_daily_update()
                    if not self._emergency_check(acc):
                        for ctx in self.symbols.values():
                            self._scan(ctx)
                    self._heartbeat(acc)
            except Exception as e:
                self.rlog.write(f"[ERROR] loop: {e}")
            time.sleep(self.manage_poll)

    # ------------------------------------------------- signal edition (kept) #
    @staticmethod
    def _winprob(sig) -> int:
        return int(sig.confidence)

    def _signal_cycle(self):
        if self._pending_sig:
            self._check_signal_outcome()
            if self._pending_sig:
                return
        fired = []
        for ctx in self.symbols.values():
            df = self._bars(ctx.symbol, ctx.tf)
            if df is None or len(df) < 2:
                continue
            newbar = df.index[-1]
            if ctx.last_bar == newbar:
                continue
            if not ctx.primed:
                ctx.last_bar = newbar
                ctx.primed = True
                continue
            ctx.last_bar = newbar
            sig, _ = ctx.engine.evaluate_latest(df, spread_usd=self._spread(ctx.symbol))
            if sig is None:
                continue
            ok, _ = regime_gate.allowed(sig.setup, sig.regime, sig.direction.value == "BUY")
            if ok:
                fired.append((ctx, sig, newbar))
        if not fired:
            return
        ctx, sig, bar = max(fired, key=lambda x: self._winprob(x[1]))
        self._emit_signal(ctx, sig, bar, len(fired) - 1)

    def _emit_signal(self, ctx, sig, bar, others: int):
        sid = self.journal.add_signal(
            bar_time=bar, symbol=ctx.symbol, direction=sig.direction.value,
            entry=sig.entry, stop_loss=sig.stop_loss, take_profit=sig.take_profit,
            sl_pips=abs(sig.entry - sig.stop_loss) / ctx.point,
            tp_pips=abs(sig.take_profit - sig.entry) / ctx.point,
            reward_risk=sig.reward_risk, confidence=sig.confidence, regime=sig.regime,
            lot=0.0, dollar_risk=0.0, dollar_reward=0.0, ladder_level=0,
            balance_at=0.0, reasoning=" | ".join(sig.reasoning),
            setup=f"{ctx.tf}:{sig.setup}")
        self._pending_sig = {"sid": sid, "symbol": ctx.symbol,
                             "dir": sig.direction.value, "sl": sig.stop_loss,
                             "tp": sig.take_profit, "digits": ctx.digits,
                             "rr": sig.reward_risk}
        pick = f"  (best of {others + 1})" if others else ""
        self.notify(
            f"\U0001f4e1 <b>SIGNAL #{sid} — {ctx.symbol} {sig.direction.value}</b>{pick}\n"
            f"Entry <b>{sig.entry}</b>  SL <b>{sig.stop_loss}</b>  TP <b>{sig.take_profit}</b>\n"
            f"RR 1:{sig.reward_risk} · {sig.session} · {sig.regime} · conf {sig.confidence}/100")
        self.rlog.write(f"[SIGNAL] #{sid} {ctx.symbol} {sig.direction.value} {sig.setup}")

    def _check_signal_outcome(self):
        p = self._pending_sig
        tick = mt5.symbol_info_tick(p["symbol"])
        if tick is None:
            return
        price = tick.bid if p["dir"] == "BUY" else tick.ask
        win = (price >= p["tp"]) if p["dir"] == "BUY" else (price <= p["tp"])
        loss = (price <= p["sl"]) if p["dir"] == "BUY" else (price >= p["sl"])
        if not (win or loss):
            return
        status, mark = ("WIN", "✅") if win else ("LOSS", "\U0001f53b")
        try:
            self.journal.record_outcome(p["sid"], status=status,
                                        result_r=(p.get("rr", 1.0) if win else -1.0),
                                        result_usd=0.0)
        except Exception:
            pass
        self.notify(f"{mark} <b>SIGNAL #{p['sid']} {p['symbol']} {status}</b>")
        self.rlog.write(f"[RESULT] #{p['sid']} {p['symbol']} {status} @ {price}")
        self._pending_sig = None

    def _run_signal(self):
        acc = self.executor.account()
        self.rlog.write(f"[BOOT] SIGNAL edition — account {acc.login} — "
                        f"symbols: {', '.join(self.symbols)}")
        self.notify(f"\U0001f4e1 <b>Goldex signal edition</b> running — "
                    f"{len(self.symbols)} symbols.")
        while not self._stop:
            try:
                self._roll_day()
                self._signal_cycle()
            except Exception as e:
                self.rlog.write(f"[ERROR] signal loop: {e}")
            time.sleep(self.poll)


def load_config() -> dict:
    here = os.path.dirname(__file__)
    real = os.path.normpath(os.path.join(here, "..", "config.json"))
    example = os.path.normpath(os.path.join(here, "..", "config.example.json"))
    path = real if os.path.exists(real) else example
    with open(path) as f:
        cfg = json.load(f)
    cfg.setdefault("multi_trader", {}).setdefault("book", DEFAULT_BOOK)
    return cfg


def main(argv=None):
    import sys
    argv = argv if argv is not None else sys.argv[1:]
    mode = "signal" if "--signal" in argv else "auto"
    dry = True if mode == "signal" else ("--live" not in argv)
    t = MultiTrader(load_config(), dry_run=dry, mode=mode)
    if "--once" in argv:
        acc = t.executor.account()
        print(f"account {acc.login} ({'demo' if acc.is_demo else 'REAL'}) "
              f"${acc.equity:.2f} · {len(t.symbols)} symbols")
        for sym_tf, ctx in t.symbols.items():
            df = t._bars(ctx.symbol, ctx.tf)
            if df is None or len(df) < 2:
                print(f"  {ctx.symbol:11} {ctx.tf} no bars"); continue
            sig, reject = ctx.engine.evaluate_latest(df, spread_usd=t._spread(ctx.symbol))
            if sig is None:
                print(f"  {ctx.symbol:11} {ctx.tf} {len(df)} bars -> {reject}")
            else:
                ok, why = regime_gate.allowed(sig.setup, sig.regime, sig.direction.value == "BUY")
                if t.regime_gate_on and not ok:
                    verdict = "GATED:" + why
                elif t.meta is not None:
                    pw = t.meta.pwin(t._meta_features(ctx, sig, df))
                    if pw < t.meta.min_pwin:
                        verdict = f"META-SKIP P(win) {pw:.2f}"
                    else:
                        cv = MetaModel.conviction_from_pwin(pw, t.re.cfg.conviction_min, t.re.cfg.conviction_max)
                        verdict = f"WOULD TAKE P(win) {pw:.2f} -> conv {cv:.1f}x"
                else:
                    cv = edge_table.conviction(sig.setup, sig.regime, symbol_key=ctx.key, default=t._edge_default)
                    verdict = (f"WOULD TAKE conv {max(t.re.cfg.conviction_min, min(t.re.cfg.conviction_max, cv)):g}x"
                               if cv > 0 else "EDGE-SKIP")
                print(f"  {ctx.symbol:11} {ctx.tf} {sig.direction.value} {sig.setup} {sig.regime} -> {verdict}")
        return
    t.run()


if __name__ == "__main__":
    main()
