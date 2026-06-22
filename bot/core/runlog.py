"""
Run log — mirror the live terminal stream (candle feed, signals, connection and
Telegram status) into a daily plain-text file so there is a persistent,
auditable record even when nobody is watching the console.

One file per UTC day: data/logs/goldex_YYYY-MM-DD.log
Each line is prefixed with the system UTC time it was written, e.g.

    2026-06-18 07:35:02  [2026-06-18 07:35] LONDON TRENDING_UP spread $0.27  🟢 SIGNAL: ...

Writing never raises (a disk hiccup must not stop the trading loop).
"""
from __future__ import annotations
import os
import sys
import datetime as dt


class RunLog:
    def __init__(self, log_dir: str, to_file: bool = True, echo: bool = True):
        self.dir = log_dir
        self.to_file = to_file
        self.echo = echo
        # Make the console tolerant of any Unicode (emoji, symbols) on legacy
        # Windows codepages — replace unprintable chars instead of crashing.
        try:
            sys.stdout.reconfigure(errors="replace")
        except Exception:
            pass
        if to_file:
            try:
                os.makedirs(log_dir, exist_ok=True)
            except Exception:
                self.to_file = False

    def _path(self) -> str:
        return os.path.join(self.dir, f"goldex_{dt.datetime.utcnow():%Y-%m-%d}.log")

    def write(self, msg: str) -> None:
        """Echo to the console (unchanged formatting) and append to today's file.
        Neither step may ever raise — logging must not break the trading loop."""
        if self.echo:
            try:
                print(msg, flush=True)
            except Exception:
                try:
                    enc = sys.stdout.encoding or "ascii"
                    print(msg.encode(enc, "replace").decode(enc), flush=True)
                except Exception:
                    pass
        if not self.to_file:
            return
        try:
            stamp = dt.datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S")
            with open(self._path(), "a", encoding="utf-8") as f:
                f.write(f"{stamp}  {msg}\n")
        except Exception:
            pass   # never let logging break the bot
