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
        "max_trades_per_day": 10,  # generous daily cap; the de-risk governor (not
                                   # a throttle) is what protects against spirals
        "min_confidence": 50,     # engine quality gate (raise to 65 for tier-1 only)
        "session_cooldown_min": 0,  # 0 = no cooldown; re-arms the moment you close
        "evaluate_seconds": 20,   # how often the live loop re-checks the closed bar
        "max_spread_usd": 0.60,   # withhold signals while spread is wider than this
                                  # ($ ask-bid; protects against news/illiquid fills)
        # ALL 5 net-positive, robustness-split-validated setups (the full ~4-6/day
        # portfolio). Trim to ["asian_range_breakout","orb_london"] for the
        # high-precision 1-3/day core. Only setups proven >0 after cost are listed.
        "setups": [
            "asian_range_breakout", "orb_london", "vwap_volume_continuation",
            "tick_volume_expansion", "tick_volume_confirmation",
        ],
        # 24/5: volume setups fire in any session when the market aligns. Set
        # true to restrict them to London/NY (higher edge, less coverage).
        "volume_session_gate": False,
    },
    # Multi-timeframe monitoring. Each timeframe runs its OWN robust strategy set
    # (chosen by bot/multitf_sweep.py) so the bot catches setups on M5/M15/H1/H4.
    # Higher TFs use each strategy's NATIVE stop (stops_mode="strategy") — exactly
    # what was validated in the sweep; M5 keeps the structure_atr stop. The signal
    # card tells you which timeframe to go trade. Set "enabled": false to mute a TF.
    "timeframes": [
        # "manage" = validated per-TF trade plan (bot/research_management.py):
        #   fixed=fixed SL/TP · be=move to breakeven at +1R · be_trail=breakeven
        #   then trail ~1xATR, no fixed TP (let winners run).
        {"tf": "M5", "enabled": True, "stops_mode": "structure_atr", "history_bars": 600,
         "manage": "fixed",
         "setups": ["tick_volume_confirmation", "asian_range_breakout",
                    "tick_volume_expansion", "vwap_volume_continuation"]},
        {"tf": "M15", "enabled": True, "stops_mode": "strategy", "history_bars": 500,
         "manage": "be_trail",
         "setups": ["orb_london", "asian_range_breakout", "tick_volume_confirmation"]},
        {"tf": "M30", "enabled": True, "stops_mode": "strategy", "history_bars": 500,
         "manage": "be_trail",
         "setups": ["ema20_reclaim_scalp", "tick_volume_confirmation", "bos_continuation"]},
        {"tf": "H1", "enabled": True, "stops_mode": "strategy", "history_bars": 500,
         "manage": "be",
         "setups": ["vwap_rejection_scalp", "range_reversal", "rsi_pullback_trend",
                    "tick_volume_confirmation"]},
        {"tf": "H4", "enabled": True, "stops_mode": "strategy", "history_bars": 450,
         "manage": "be_trail",
         "setups": ["bos_continuation", "asian_range_breakout", "london_open_momentum",
                    "vwap_volume_continuation", "fair_value_gap", "tick_volume_confirmation",
                    "vwap_continuation", "trend_pullback", "mss_momentum",
                    "ema20_reclaim_scalp", "ny_open_momentum", "rsi_pullback_trend"]},
    ],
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
        "base_risk_pct": 2.0,     # % per trade — HALF-KELLY for the measured edge
                                  # (bot/research_management.py: full-Kelly ~4.1%)
        "min_lot": 0.01,
        "max_lot": 50.0,
        "lot_step": 0.01,
        # DE-RISK sizing after N consecutive losses (index 0 = 0 losses). The
        # opposite of martingale: bet SMALLER when cold so a bad run can't blow
        # the account, but NEVER fully halt — it keeps trading (min 0.25x) to
        # recover. Smaller bets when losing is what makes recovery survivable.
        "derisk_after_losses": [1.0, 1.0, 0.6, 0.4, 0.3, 0.25],
        # Anti-spiral halts (ENABLED). The bot stops pushing signals for the rest
        # of the UTC day once EITHER trips, then resets next day:
        "daily_loss_halt_R": -3.0,    # stop after -3R realised on the day
        "daily_loss_halt_pct": 15.0,  # ...or after a 15% drawdown from day-start
        # Hard anti-blow-up backstop: halt entirely if balance falls to this % of
        # the starting balance (needs a manual /balance reset to resume).
        "min_balance_floor_pct": 40.0,
        # Max risk a SINGLE trade may carry, as % of balance. Because the broker
        # min lot (0.01) can't size below a floor, a wide stop on a small account
        # can risk far more than base_risk_pct. If even the min lot would risk MORE
        # than this, the signal is WITHHELD ("stop too wide for balance"). This is
        # what makes higher timeframes auto-unlock only once the account is big
        # enough to size their wider stops safely. 0 = disabled.
        "max_risk_pct_per_trade": 10.0,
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
    # Automatic end-of-day journal pushed to Telegram (the day's trades + why-no-
    # trade summary), plus a reminder of any signal still open/pending. Fires once
    # per UTC day at/after utc_hour (21:00 UTC = NY session close).
    "daily_report": {"enabled": True, "utc_hour": 21},
    # Market open/closed awareness. A timeframe is treated as CLOSED/stale (and
    # NOT traded) if its latest bar hasn't advanced in real time for longer than
    # stale_bar_factor x the bar width (so weekends/holidays/feed-stalls are sat
    # out), and any bar dated ahead of the broker's live clock is rejected.
    "market": {"stale_bar_factor": 2.5},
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
    last_report_date: str = ""          # ISO date the end-of-day journal was sent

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
