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

- **24/5 monitoring** of XAUUSD on M5 via a running MetaTrader 5 terminal.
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
phase3_bot/        The bot (entry point, live engine, risk, Telegram, news).  ← run this
research/
  framework/       Engine internals imported live (features, regime, sessions, metrics).
  strategies/      Strategy implementations (the 5 live setups register here).
  datasets/        Cleaned M5 parquet (bundled, so backtests run standalone).
phase2/            The OOS-validated reference engine (used by the component smoke test).
requirements.txt
```

> `research/framework`, `research/strategies` and the `phase2/` engine packages
> are **bot code** — the live engine imports them at runtime. The research
> *reports, charts and validation artifacts* are kept in git history but not in
> the working tree.

## Quick start

```bash
pip install -r requirements.txt

# 1) point the bot at your Telegram bot (preferred: env vars)
export TELEGRAM_BOT_TOKEN=123456:abc...      # or edit phase3_bot/config.json
# 2) make sure your MT5 terminal is open and logged into the gold account
python -m phase3_bot.run
```

Then message your bot once to bind the chat, and `/balance 80` to set your
starting balance.

## Verify the engine (no MT5 needed)

```bash
python -m phase3_bot.smoke_multi         # live multi-setup engine parity
python -m phase3_bot.portfolio_backtest  # the 4–6/day portfolio's real numbers
python -m phase3_bot.smoke_test          # anchor component (phase2) reference
```

See `phase3_bot/README.md` for the full strategy justification, risk model and
honest limits.
