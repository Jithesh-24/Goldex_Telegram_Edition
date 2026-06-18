"""
Bot configuration + persisted runtime state.

config.json  -> user-editable settings (token, risk, symbol ...). Created with
                sane defaults on first run; secrets are read from env first.
state.json   -> live runtime state the bot owns (balance, daily counters,
                consecutive losses, pause flag). Survives restarts.
"""
from __future__ import annotations
import os
import json
import datetime as dt
from dataclasses import dataclass, asdict, field
from typing import Optional

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))  # phase3_bot/
DATA_DIR = os.path.join(HERE, "data")
CONFIG_PATH = os.path.join(HERE, "config.json")
STATE_PATH = os.path.join(DATA_DIR, "state.json")

os.makedirs(DATA_DIR, exist_ok=True)


# --------------------------------------------------------------------------- #
# Settings (config.json)
# --------------------------------------------------------------------------- #
DEFAULT_CONFIG: dict = {
    "telegram": {
        # Prefer env vars TELEGRAM_BOT_TOKEN / TELEGRAM_CHAT_ID. Values here are
        # a fallback so you can paste them once if you don't want env vars.
        "bot_token": "",
        "chat_id": "",            # your numeric Telegram user id (the only allowed user)
        "poll_timeout": 30,
        # If your network/ISP blocks api.telegram.org (WinError 10060), route
        # Telegram through a proxy, e.g. "http://127.0.0.1:8080" or a SOCKS/HTTP
        # proxy. Leave "" to connect directly (or set the HTTPS_PROXY env var).
        "proxy": "",
    },
    "mt5": {
        "symbol": "GOLD.i#",      # XM Global gold symbol (matches validated feed)
        "timeframe": "M5",
        "history_bars": 800,      # rolling tail pulled each cycle (warmup for vol_z/ema200)
        "login": 0,               # 0 => use already-running terminal session
        "password": "",
        "server": "",
        "contract_size": 100.0,   # oz per 1.0 lot (auto-read from MT5 if available)
    },
    "trading": {
        "pip_size": 0.10,         # 1 "pip" of gold = $0.10 price (20 pips = $2.00)
        "max_trades_per_day": 6,  # mission cap
        "min_confidence": 50,     # engine quality gate (raise to 65 for tier-1 only)
        "session_cooldown_min": 20,  # min minutes between pushed signals
        "evaluate_seconds": 20,   # how often the live loop re-checks the closed bar
        "max_spread_usd": 0.60,   # withhold signals while spread is wider than this
                                  # ($ ask-bid; protects against news/illiquid fills)
        # The 4 net-positive setups (multi-setup 4-6/day portfolio). Trim to
        # ["asian_range_breakout","orb_london"] for the high-precision 1-3/day core.
        "setups": [
            "asian_range_breakout", "orb_london",
            "tick_volume_expansion", "tick_volume_confirmation",
        ],
        # 24/5: volume setups fire in any session when the market aligns. Set
        # true to restrict them to London/NY (higher edge, less coverage).
        "volume_session_gate": False,
    },
    "stops": {
        # BALANCED STRUCTURE stops (not too wide, not too tight). The SL is
        # anchored to the recent micro-swing extreme (last micro_lookback bars)
        # plus a small ATR buffer, then bounded to a MODERATE [min,max] × ATR
        # band; TP sits at a fixed reward:risk. Chosen by backtest over both the
        # full history and the recent high-volatility window (best in the current
        # regime, +0.20R, PF 1.35; positive long-term). Set mode="strategy" to
        # revert to each setup's original ATR stop.
        "mode": "structure_atr",
        "micro_lookback": 6,      # bars used for the recent micro-swing extreme
        "sl_buffer_atr": 0.15,    # buffer placed beyond the micro swing, in ATRs
        "min_sl_atr": 0.70,       # floor: stop never tighter than this × ATR
        "max_sl_atr": 1.40,       # cap:   stop never wider  than this × ATR
        "reward_risk": 1.8,       # TP distance = 1.8 × SL distance (1:1.8)
        "max_sl_pips": 0,         # optional HARD cap in pips (0 = off), e.g. 200
        "pip_size": 0.10,         # 1 gold pip = $0.10
    },
    "risk": {
        # Risk-based dynamic compounding (NOT the ladder's fixed lots).
        "base_risk_pct": 1.5,     # % of balance risked per trade at full size
        "min_lot": 0.01,
        "max_lot": 50.0,
        "lot_step": 0.01,
        # DE-RISK sizing after N consecutive losses (index 0 = 0 losses). The
        # opposite of martingale: bet SMALLER when cold so a bad run can't blow
        # the account, but NEVER fully halt — it keeps trading (min 0.25x) to
        # recover. Smaller bets when losing is what makes recovery survivable.
        "derisk_after_losses": [1.0, 1.0, 0.6, 0.4, 0.3, 0.25],
        # Daily halts DISABLED (0 = off) so the bot works the whole day to
        # recover. Set daily_loss_halt_R negative / _pct positive to re-arm.
        "daily_loss_halt_R": 0,
        "daily_loss_halt_pct": 0,
    },
    "news": {
        # Economic-calendar gating. Gold reacts hardest to high-impact USD
        # prints (NFP, FOMC, CPI, PCE, ISM ...). Signals are withheld inside the
        # window around each event. Calendar lives in data/news_calendar.json
        # and is auto-refreshed once a day from the free ForexFactory feed.
        "enabled": True,
        "block_before_min": 30,   # mute this many minutes BEFORE an event
        "block_after_min": 15,    # ...and this many minutes AFTER
        "impacts": ["High"],      # which impact levels to gate on
        "currencies": ["USD"],    # which currencies move gold (add "EUR" if wanted)
        "auto_update": True,      # pull the weekly feed once per UTC day
        "calendar_file": "news_calendar.json",
        # Tried in order; a dead host falls through to the next, then to the
        # cached calendar on disk. Add your own provider here if you have one.
        "feed_urls": [
            "https://nfs.faireconomy.media/ff_calendar_thisweek.json",
            "https://cdn-nfs.faireconomy.media/ff_calendar_thisweek.json",
        ],
    },
    "journal": {"db_file": "journal.db"},
    "log": {
        # Mirror the live terminal stream (candles, signals, connection/Telegram
        # status) into a daily file under data/logs/ for a persistent audit trail.
        "to_file": True,
        "dir": "logs",
    },
}


def _deep_merge(base: dict, override: dict) -> dict:
    out = dict(base)
    for k, v in (override or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _deep_merge(out[k], v)
        else:
            out[k] = v
    return out


def load_config() -> dict:
    cfg = json.loads(json.dumps(DEFAULT_CONFIG))  # deep copy
    if os.path.exists(CONFIG_PATH):
        with open(CONFIG_PATH, "r", encoding="utf-8") as f:
            cfg = _deep_merge(cfg, json.load(f))
    else:
        save_config(cfg)
    # env overrides (preferred for secrets)
    cfg["telegram"]["bot_token"] = os.environ.get("TELEGRAM_BOT_TOKEN") or cfg["telegram"]["bot_token"]
    cfg["telegram"]["chat_id"] = os.environ.get("TELEGRAM_CHAT_ID") or cfg["telegram"]["chat_id"]
    return cfg


def save_config(cfg: dict) -> None:
    with open(CONFIG_PATH, "w", encoding="utf-8") as f:
        json.dump(cfg, f, indent=2)


# --------------------------------------------------------------------------- #
# Runtime state (state.json)
# --------------------------------------------------------------------------- #
@dataclass
class State:
    balance: float = 10.0
    starting_balance: float = 10.0
    consecutive_losses: int = 0
    trades_today: int = 0
    realized_r_today: float = 0.0
    realized_usd_today: float = 0.0
    day: str = ""                       # ISO date of the current trading day (UTC)
    paused: bool = False
    last_signal_ts: str = ""            # ISO ts of last pushed signal (cooldown)
    last_signal_date: str = ""          # ISO date the engine last fired (1/day rule)
    day_start_balance: float = 10.0

    def roll_day(self, today: str) -> bool:
        """Reset daily counters when the UTC date changes. Returns True if rolled."""
        if self.day != today:
            self.day = today
            self.trades_today = 0
            self.realized_r_today = 0.0
            self.realized_usd_today = 0.0
            self.day_start_balance = self.balance
            return True
        return False


def load_state() -> State:
    if os.path.exists(STATE_PATH):
        with open(STATE_PATH, "r", encoding="utf-8") as f:
            data = json.load(f)
        known = {k: data[k] for k in State().__dict__ if k in data}
        return State(**known)
    return State()


def save_state(state: State) -> None:
    with open(STATE_PATH, "w", encoding="utf-8") as f:
        json.dump(asdict(state), f, indent=2)
