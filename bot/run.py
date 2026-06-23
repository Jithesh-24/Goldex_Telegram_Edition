"""
GOLDEX — XAUUSD Telegram signal bot. Entry point.

    python -m bot.run                 (from Goldex_Telegram_Edition/)
    python run.py                     (from bot/)

Requires: a running MetaTrader 5 terminal logged into the GOLD.i# account, and
a Telegram bot token (env TELEGRAM_BOT_TOKEN or bot/config.json).
"""
from __future__ import annotations
import os
import sys

# allow running as a loose script (python run.py) as well as a module
if __package__ in (None, ""):
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    from bot.core.app import GoldexApp
    from bot.core.multi_trader import main as multi_main
else:
    from .core.app import GoldexApp
    from .core.multi_trader import main as multi_main


def main():
    # Multi-symbol M30 engine — two editions share the same roster + token:
    #   python -m bot.run --multi --live    # AUTO trader: places real demo orders
    #   python -m bot.run --multi           # AUTO trader, dry-run (no orders)
    #   python -m bot.run --multi --once    # one inspection pass, then exit
    #   python -m bot.run --signal          # SIGNAL edition: best signal at a time, manual
    if "--signal" in sys.argv:
        multi_main([a for a in sys.argv[1:]])   # mode resolved from --signal
        return
    if "--multi" in sys.argv:
        multi_main([a for a in sys.argv[1:] if a != "--multi"])
        return
    app = GoldexApp()
    print("GOLDEX starting — Telegram + MT5 loops. Ctrl-C to stop.")
    app.run()


if __name__ == "__main__":
    main()
