# GOLDEX — Multi-Symbol M30 Trading Bot

A disciplined, **evidence-first** trading bot for MetaTrader 5. It runs on a
single **M30** timeframe across a small basket of liquid, gold-like instruments
(gold + index CFDs + major FX) and ships in **two separate editions** that share
one engine:

- **Auto-trader** (`start_bot.bat`) — fully autonomous. Launch it and it places
  real orders on the connected MT5 account, sized to a fixed risk envelope.
  **No Telegram, no token, no remote control.** Close the window to stop.
- **Signal edition** (`start_bot_telegram.bat`) — sends the single
  highest-confidence setup at a time to **Telegram** for manual trading, tracks
  it to win/loss by price, then releases the next. **Places no orders.**

Both can run at the same time on the same Telegram token (only the signal
edition talks to Telegram, send-only — no polling conflict).

> It is **not** a "wins every trade" bot — no such thing exists. Every setup it
> trades survived honest out-of-sample backtesting at real spread; win rates are
> a realistic ~38–55% with winners ~2× losers. The edge is restraint, not magic.

## How it works

- **Account & broker agnostic.** Symbols are configured as *logical* instruments
  (`gold`, `nas100`, `dow`, `sp500`, `dax`, `gbpusd`, `eurusd`, `usdjpy`) and
  resolved to whatever the connected broker actually names them. Add any account
  and it adapts; anything a broker doesn't offer is skipped, never crashes.
- **Correct sessions on any broker.** The broker's server-clock offset to UTC is
  auto-detected (and re-checked daily for DST) so London/NY/Asia tag correctly.
- **Risk-based sizing** under a fixed envelope: ≤3 concurrent positions, a
  per-trade risk cap that *rejects* oversize rather than over-risking, a daily
  loss halt and a balance floor (a survival floor while the system is young).
- **Evidence gate.** A symbol/strategy goes live only after it is positive in
  **both** out-of-sample halves at real spread (`bot/multitf_sweep.py`).

## Repository layout

```
start_bot.bat            Auto-trader launcher (autonomous, no Telegram).
start_bot_telegram.bat   Signal-edition launcher (Telegram, manual trading).
bot/
  config.example.json    Copy to config.json (gitignored) and fill in.
  run.py                 Entry point: --multi[ --live] | --signal | --once
  core/
    multi_trader.py      The two-edition multi-symbol M30 loop.
    executor.py          Real MT5 order placement + sizing under the envelope.
    multi_engine.py      Per-symbol signal engine (digit/pip aware).
    journal.py, runlog.py, telegram_client.py, news.py, ...
  pull_symbol.py         Export any broker symbol's M5 history (evidence-first).
  multitf_sweep.py       Grade every strategy across timeframes (OOS, real spread).
  finalize_setups.py     Per-timeframe optimal-lineup selection.
engine/
  framework/             Engine internals (features, regime, sessions, metrics).
  strategies/            Strategy implementations (register here).
  datasets/              Shipped XAUUSD M5 sample (others pulled locally).
validation/              OOS-validated reference engine for component checks.
```

## Quick start

1. Install MetaTrader 5 + this package's deps, and copy the config template:
   ```bash
   pip install -r requirements.txt
   cp bot/config.example.json bot/config.json     # then edit as needed
   ```
2. Open MT5, log into the account to trade, **enable Algo Trading**, and make the
   traded symbols visible in Market Watch.
3. **Auto-trade:** double-click `start_bot.bat` (or `python -m bot.run --multi --live`).
   It starts trading immediately and logs to `bot/data/logs/live/<account>/`.
4. **Manual signals:** double-click `start_bot_telegram.bat` (or
   `python -m bot.run --signal`). Put your Telegram bot token in
   `bot/.telegram_token` (the `.bat` asks once) and your chat id in `config.json`.

> **Secrets never get committed.** `bot/config.json`, `bot/.telegram_token`,
> all logs, journals and broker-pulled datasets are git-ignored.

## Research / verification (no live trading)

```bash
python -m bot.run --multi --once     # one inspection pass: what would fire now
python -m bot.pull_symbol --list     # list the broker's symbols
python -m bot.pull_symbol US100Cash# # export a symbol's M5 history
python -m bot.multitf_sweep          # grade every strategy, OOS, at real spread
```
