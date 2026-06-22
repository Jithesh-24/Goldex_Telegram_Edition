# GOLDEX — XAUUSD Telegram Signal Bot

A disciplined, **evidence-first** gold (XAUUSD) signal bot. It watches the live
MT5 market on **M5**, throws precise, manually-traded signals to Telegram, sizes
each trade to a fixed % of your balance (compounds up, de-risks after losses),
and gates out high-impact news and wide spreads.

It is **not** a "wins every trade" bot — no such thing exists. Its edge is real
but selective: ~42–53% win rate with winners ~2× losers (positive expectancy).
The power is in *restraint* — only the setups that survived honest backtesting
are traded; 23 of 27 tested concepts were rejected because they lose after cost.

## What it does

- **Multi-timeframe monitoring** — watches **M5, M15, H1 and H4** at once; each
  signal card tells you which timeframe to go trade. Higher timeframes carry the
  bigger, cleaner edges (the fixed spread is a smaller slice of a larger target).
  Strategy sets per timeframe are chosen by `bot/multitf_sweep.py`.
- **24/5 monitoring** of XAUUSD via a running MetaTrader 5 terminal.
- **5 net-positive setups**, regime-weighted and symmetric (BUY/SELL):
  Asian-range breakout (anchor), London ORB, volume-confirmed VWAP continuation,
  tick-volume expansion, tick-volume confirmation.
- **Risk-based compounding** — lots solved from `% of balance ÷ ATR stop`, so
  dollar risk stays constant while stops breathe with volatility.
- **Anti-loss-spiral governor** — de-risk ladder after losses (not martingale),
  daily loss/drawdown halts, cooldown, one position at a time.
- **News & spread gating** — mutes signals around high-impact USD events
  (auto-pulled daily from the ForexFactory feed) and when spread is too wide.
- **Telegram UX** — signal cards + `/status /log /csv /win /loss /be /balance
  /risk /pause /resume /news /check`.

## Repository layout

```
start_bot.bat      Double-click to launch on Windows. The only file you "run".
bot/               The bot (entry point, live engine, risk, Telegram, news).
engine/
  framework/       Engine internals imported live (features, regime, sessions, metrics).
  strategies/      Strategy implementations (the 5 live setups register here).
  datasets/        Cleaned M5 parquet (bundled, so backtests run standalone).
validation/        The OOS-validated reference engine (used by the component smoke test).
requirements.txt
```

> `engine/framework`, `engine/strategies` and the `validation/` engine packages
> are **bot code** — the live engine imports them at runtime. The research
> *reports, charts and validation artifacts* are kept in git history but not in
> the working tree.

## Quick start

**Windows (easiest):** make sure MetaTrader 5 is open and logged into your gold
account, then **double-click `start_bot.bat`**. The first time it asks for your
Telegram bot token once and remembers it (saved to `bot/.telegram_token`, which
is git-ignored and never pushed).

**Manual / other platforms:**

```bash
pip install -r requirements.txt

# 1) point the bot at your Telegram bot (preferred: env var)
export TELEGRAM_BOT_TOKEN=123456:abc...      # or put it in bot/.telegram_token
# 2) make sure your MT5 terminal is open and logged into the gold account
python -m bot.run
```

Then message your bot once to bind the chat, and `/balance 80` to set your
starting balance.

> **Token safety:** the token is never stored in a tracked file. Keep it in
> `bot/.telegram_token` or the `TELEGRAM_BOT_TOKEN` env var. `bot/config.json`
> (token blank) and the token file are both in `.gitignore`.

## Verify the engine (no MT5 needed)

```bash
python -m bot.smoke_multi         # live multi-setup engine parity (M5)
python -m bot.smoke_multitf       # multi-timeframe engine path (M5/M15/H1/H4)
python -m bot.portfolio_backtest  # the M5 portfolio's real numbers
python -m bot.strategy_sweep      # grade ALL strategies on M5 (OOS split)
python -m bot.multitf_sweep       # grade ALL strategies on M5/M15/H1/H4 at your real spread
```
