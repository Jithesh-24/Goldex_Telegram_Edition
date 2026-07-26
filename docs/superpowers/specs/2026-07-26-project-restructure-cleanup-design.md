# Project Restructuring & Cleanup Design

## Overview
Restructure the `Goldex_Telegram_Edition` trading bot repository for clean folder organization, git secret/data protection, and zero breakage to existing bot execution pathways.

## Proposed Directory Structure
```
Goldex_Telegram_Edition/
├── .gitignore              # Strict ignore rules for secrets, logs, cache, data
├── README.md               # Documentation
├── requirements.txt        # Python dependencies
├── start_bot.bat           # Windows launcher for live/demo bot
├── start_bot_telegram.bat  # Windows launcher for Telegram edition
├── bot/
│   ├── __init__.py
│   ├── run.py              # Primary bot entry point
│   ├── config.example.json # Template configuration file
│   ├── core/               # App controller, executor, risk engine, MT5 feed, Telegram client
│   └── tests/              # Unit and integration test suite
├── engine/
│   ├── framework/          # Backtesting engine, indicators, metrics, regime detection
│   ├── strategies/         # Strategy implementations (ORB, price action, VWAP, etc.)
│   └── datasets/           # Historical data storage (parquet files excluded from git)
├── validation/             # Validation engines & auxiliary analysis modules
└── scripts/                # Utility, research, parameter sweep, and smoke test scripts
    ├── edge_finder.py
    ├── finalize_setups.py
    ├── multitf_sweep.py
    ├── portfolio_backtest.py
    ├── pull_all_symbols.py
    ├── pull_symbol.py
    ├── research_management.py
    ├── smoke_multi.py
    ├── smoke_multitf.py
    ├── smoke_test.py
    ├── strategy_sweep.py
    ├── tf_edge_finder.py
    └── train_meta_model.py
```

## Cleanup & Ignored Artifacts
- **Files to Remove/Ignore**:
  - `bot/config.pre_82profile.json` (temporary profile backup)
  - `bot/test_pull.py` (temporary experiment script)
- **Git Protection (`.gitignore`)**:
  - Secrets & Credentials: `.telegram_token`, `bot/.telegram_token`, `config.json`, `bot/config.json`, `bot/config.conservative.json`
  - Databases & State: `*.db`, `*.sqlite`, `journal_live_*.db`, `portfolio_auto_*.json`
  - Logs & Runtime: `bot/data/logs/`, `*.log`, `__pycache__/`, `.claude/`
  - Large Datasets: `engine/datasets/*.parquet`

## Compatibility Guarantee
- `bot/run.py` remains in `bot/` for existing entry points (`python -m bot.run`, `start_bot.bat`, `start_bot_telegram.bat`).
- All moved scripts in `scripts/` will ensure root dir is present in `sys.path`.
