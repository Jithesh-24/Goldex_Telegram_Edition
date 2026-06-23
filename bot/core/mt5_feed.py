"""
Live MT5 market feed for XAUUSD (GOLD.i#).

Pulls a rolling tail of CLOSED M5 bars (drops the still-forming current bar) plus
the live spread, in the broker's native clock — matching the validated dataset so
the engine sees exactly what it was tuned on. Read-only: this bot never sends
orders (you trade manually from the signals).
"""
from __future__ import annotations
import datetime as dt
from typing import Optional, Tuple

import pandas as pd

try:
    import MetaTrader5 as mt5
except Exception:  # pragma: no cover - MT5 only on the trading PC
    mt5 = None

_TF = {"M1": "TIMEFRAME_M1", "M5": "TIMEFRAME_M5", "M15": "TIMEFRAME_M15",
       "M30": "TIMEFRAME_M30", "H1": "TIMEFRAME_H1", "H4": "TIMEFRAME_H4"}


class MT5Feed:
    def __init__(self, symbol: str = "GOLD.i#", timeframe: str = "M5",
                 login: int = 0, password: str = "", server: str = ""):
        self.symbol = symbol
        self.timeframe = timeframe
        self.login = login
        self.password = password
        self.server = server
        self.connected = False
        self.contract_size = 100.0
        self.point = 0.01
        self.digits = 2

    # -- lifecycle ---------------------------------------------------------- #
    def connect(self) -> bool:
        if mt5 is None:
            raise RuntimeError("MetaTrader5 package not installed on this machine.")
        ok = (mt5.initialize(login=int(self.login), password=self.password, server=self.server)
              if self.login else mt5.initialize())
        if not ok:
            raise RuntimeError(f"MT5 initialize failed: {mt5.last_error()}")
        if not mt5.symbol_select(self.symbol, True):
            raise RuntimeError(f"Cannot select symbol {self.symbol}: {mt5.last_error()}")
        info = mt5.symbol_info(self.symbol)
        if info is not None:
            self.contract_size = float(getattr(info, "trade_contract_size", 100.0) or 100.0)
            self.point = float(getattr(info, "point", 0.01) or 0.01)
            self.digits = int(getattr(info, "digits", 2) or 2)
        self.connected = True
        return True

    def shutdown(self) -> None:
        if mt5 is not None and self.connected:
            mt5.shutdown()
            self.connected = False

    def health(self) -> bool:
        """Cheap liveness probe: are we connected and is the terminal answering?"""
        if mt5 is None or not self.connected:
            return False
        try:
            return (mt5.terminal_info() is not None
                    and mt5.symbol_info_tick(self.symbol) is not None)
        except Exception:
            return False

    def ensure_connected(self) -> bool:
        """Self-heal a dropped terminal: tear down and reconnect. Never raises."""
        if mt5 is None:
            return False
        try:
            self.shutdown()
        except Exception:
            pass
        self.connected = False
        try:
            return self.connect()
        except Exception:
            return False

    @staticmethod
    def package_available() -> bool:
        return mt5 is not None

    # -- data --------------------------------------------------------------- #
    def bars(self, count: int = 600) -> pd.DataFrame:
        """Rolling tail of CLOSED bars on the configured timeframe."""
        return self.bars_tf(self.timeframe, count)

    def bars_tf(self, timeframe: str, count: int = 500) -> pd.DataFrame:
        """Rolling tail of CLOSED bars for ANY timeframe (M5/M15/H1/H4…), used by
        the multi-timeframe monitor. Same native-clock, drop-the-forming-bar
        semantics as bars(). Raises on a feed error so the caller can isolate it."""
        if timeframe not in _TF:
            raise RuntimeError(f"Unsupported timeframe {timeframe!r}")
        tf = getattr(mt5, _TF[timeframe])
        # pull count+2 then drop the last (forming) bar
        r = mt5.copy_rates_from_pos(self.symbol, tf, 0, count + 2)
        if r is None or len(r) == 0:
            raise RuntimeError(f"No {timeframe} rates for {self.symbol}: {mt5.last_error()}")
        df = pd.DataFrame(r)
        df["time"] = pd.to_datetime(df["time"], unit="s")  # native broker clock, naive
        df = df.rename(columns={"tick_volume": "volume"})
        df = df.set_index("time").sort_index()
        df = df[["open", "high", "low", "close", "volume"]]
        df = df.iloc[:-1]                       # drop forming bar -> only closed bars
        df = df[~df.index.duplicated(keep="first")]
        return df

    def live_spread_usd(self) -> Optional[float]:
        tick = mt5.symbol_info_tick(self.symbol)
        if tick is None:
            return None
        return round(float(tick.ask - tick.bid), 3)

    def server_time(self) -> Optional[dt.datetime]:
        """The broker's latest tick time, in the SAME naive broker clock the bar
        index uses (so it can be compared directly to a bar timestamp). Used to
        detect future/corrupt bars. None if the terminal isn't answering."""
        tick = mt5.symbol_info_tick(self.symbol)
        if tick is None or not getattr(tick, "time", 0):
            return None
        return dt.datetime.utcfromtimestamp(int(tick.time))

    def quote(self) -> Tuple[Optional[float], Optional[float]]:
        tick = mt5.symbol_info_tick(self.symbol)
        if tick is None:
            return None, None
        return float(tick.bid), float(tick.ask)

    # NOTE: the bot deliberately does NOT read the MT5 account balance. Balance is
    # YOUR source of truth, supplied via Telegram (/balance). This keeps a demo
    # account's equity from ever driving live lot sizing. (Method removed on
    # purpose — do not re-add a balance/equity reader here.)
