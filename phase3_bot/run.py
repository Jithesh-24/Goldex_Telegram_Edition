"""
GOLDEX — XAUUSD Telegram signal bot. Entry point.

    python -m phase3_bot.run          (from Goldex_Telegram_Edition/)
    python run.py                     (from phase3_bot/)

Requires: a running MetaTrader 5 terminal logged into the GOLD.i# account, and
a Telegram bot token (env TELEGRAM_BOT_TOKEN or phase3_bot/config.json).
"""
from __future__ import annotations
import os
import sys

# allow running as a loose script (python run.py) as well as a module
if __package__ in (None, ""):
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    from phase3_bot.core.app import GoldexApp
else:
    from .core.app import GoldexApp


def main():
    app = GoldexApp()
    print("GOLDEX starting — Telegram + MT5 loops. Ctrl-C to stop.")
    app.run()


if __name__ == "__main__":
    main()
