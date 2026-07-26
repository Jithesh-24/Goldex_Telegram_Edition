# Project Restructuring & Cleanup Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Restructure the `Goldex_Telegram_Edition` trading bot repository by organizing loose scripts into `scripts/`, cleaning up obsolete files, and securing `.gitignore` rules while ensuring zero breakage.

**Architecture:** Move 13 standalone research/sweep scripts from `bot/` into `scripts/`, update script path logic to preserve python module resolution, remove obsolete files, update `.gitignore`, and verify pytest suite and entry points.

**Tech Stack:** Python 3, Git, Pytest, Windows PowerShell/Batch

## Global Constraints
- Do not alter core bot logic inside `bot/core/` or `engine/`.
- Entry point `bot/run.py` and batch scripts (`start_bot.bat`, `start_bot_telegram.bat`) must remain untouched and fully working.
- `.telegram_token` and `config.json` must be strictly excluded from git.

---

### Task 1: Create `scripts/` Directory and Move Loose Scripts

**Files:**
- Create/Populate: `scripts/`
- Move from `bot/`:
  - `edge_finder.py` -> `scripts/edge_finder.py`
  - `finalize_setups.py` -> `scripts/finalize_setups.py`
  - `multitf_sweep.py` -> `scripts/multitf_sweep.py`
  - `portfolio_backtest.py` -> `scripts/portfolio_backtest.py`
  - `pull_all_symbols.py` -> `scripts/pull_all_symbols.py`
  - `pull_symbol.py` -> `scripts/pull_symbol.py`
  - `research_management.py` -> `scripts/research_management.py`
  - `smoke_multi.py` -> `scripts/smoke_multi.py`
  - `smoke_multitf.py` -> `scripts/smoke_multitf.py`
  - `smoke_test.py` -> `scripts/smoke_test.py`
  - `strategy_sweep.py` -> `scripts/strategy_sweep.py`
  - `tf_edge_finder.py` -> `scripts/tf_edge_finder.py`
  - `train_meta_model.py` -> `scripts/train_meta_model.py`

- [ ] **Step 1: Move scripts into `scripts/` directory**

Move files from `bot/` to `scripts/`. Ensure each moved script has `sys.path` set up for importing root modules:
```python
import sys, os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
```

- [ ] **Step 2: Remove obsolete untracked files**

Remove `bot/config.pre_82profile.json` and `bot/test_pull.py`.

- [ ] **Step 3: Commit structural changes**

```bash
git add scripts/
git rm -f bot/edge_finder.py bot/finalize_setups.py bot/multitf_sweep.py bot/portfolio_backtest.py bot/pull_all_symbols.py bot/pull_symbol.py bot/research_management.py bot/smoke_multi.py bot/smoke_multitf.py bot/smoke_test.py bot/strategy_sweep.py bot/tf_edge_finder.py bot/train_meta_model.py 2>nul || true
git commit -m "refactor: move utility and sweep scripts to scripts/ directory"
```

---

### Task 2: Strengthen `.gitignore` Rules

**Files:**
- Modify: `.gitignore`

- [ ] **Step 1: Update `.gitignore` with strict protection rules**

Ensure `.gitignore` contains:
```gitignore
# Secrets and Credentials
.telegram_token
bot/.telegram_token
config.json
bot/config.json
bot/config.conservative.json
bot/config.pre_82profile.json

# Databases & Runtime Logs/State
*.db
*.sqlite
bot/data/*.db
bot/data/logs/
bot/data/portfolio_auto_*.json
bot/data/journal_live_*.json

# Datasets & Large Binaries
engine/datasets/*.parquet
*.parquet

# Python Caches & IDEs
__pycache__/
*.pyc
.claude/
.idea/
.vscode/
```

- [ ] **Step 2: Check git status to ensure ignored files are hidden**

Run: `git status --ignored`
Expected: Secrets, `.telegram_token`, `config.json`, `.parquet` datasets listed under ignored section.

- [ ] **Step 3: Commit `.gitignore` changes**

```bash
git add .gitignore
git commit -m "chore: strengthen gitignore rules for secrets, logs, datasets and cache"
```

---

### Task 3: Verify Unit Tests and Bot Execution

**Files:**
- Test: `bot/tests/test_risk_core.py`

- [ ] **Step 1: Run pytest to verify unit tests pass**

Run: `pytest bot/tests`
Expected: All tests pass cleanly.

- [ ] **Step 2: Verify `bot/run.py` help output**

Run: `python -m bot.run --help` or `python bot/run.py --help`
Expected: Script loads modules without `ImportError`.

- [ ] **Step 3: Final verification commit**
