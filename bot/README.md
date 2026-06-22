# GOLDEX — XAUUSD Telegram Signal Bot (Phase 3)

A **personal, interactive Telegram bot** that throws **high-precision XAUUSD
signals** (entry / SL / TP / lot) for you to **trade manually**. It runs on the
*validated* Phase-2 engine, feeds live from your local MT5 terminal, sizes lots
with **risk-based dynamic compounding** (no martingale), and journals every
signal with CSV export.

It does **not** place orders. It is a signal thrower + journal.

---

## What strategy it actually trades (and why)

Phase 1 tested **27** classic XAUUSD concepts on 99k bars of real-tick-volume
M5 data with honest costs. The verdict (`research/reports/FINAL_VERDICT.md`):

- **One robust edge:** the **Asian-range breakout at the London open**
  (+0.244R, PF 1.43, t-stat 2.34; positive long *and* short; ~0.5–3/day).
- **23 of 27** popular concepts (liquidity sweeps, BOS/CHoCH/SFP, FVG/order
  blocks, **VWAP**, vol-breakout, NY-open momentum…) are **net losers after
  cost** — permanently rejected as standalone signals.
- Phase 2 then **passed an out-of-sample gate** on two independent broker feeds
  and an unseen 2024-Q4 period (`phase2/reports/REPORT_2A...md`). Filters lift
  per-trade expectancy to **+0.36R, PF 1.71** by skipping low-quality setups.

### The setups it ships (and ONLY these)
Re-running the honest backtest, these setups are net-positive after cost AND
robust across a first/second-half split — everything else (sweeps, FVG,
BOS/CHoCH, NY-ORB, plain VWAP…) loses money:

| Setup | trades/day | exp R | PF | win% | tier |
|---|---|---|---|---|---|
| asian_range_breakout | 0.49 | +0.244 | 1.43 | 47% | 1 (London open) |
| orb_london | 0.98 | +0.086 | 1.14 | 41% | 1 (London open) |
| vwap_volume_continuation | 0.30 | +0.107 | 1.20 | 48% | 2 (24/5, volume+trend gated) |
| tick_volume_expansion | 2.03 | +0.026 | 1.04 | 37% | 2 (24/5) |
| tick_volume_confirmation | 6.63 | +0.042 | 1.07 | 40% | 2 (24/5) |

**On VWAP specifically.** *Plain* VWAP crossings are noise on XAUUSD —
`vwap_continuation` and `vwap_reversion` were both rejected in Phase 1
(−0.085R, PF 0.88, negative in all six OOS quarters). But a VWAP reclaim/loss
that happens **inside a confirmed trend AND is backed by a tick-volume spike**
(`vol_z ≥ 0.5`) *does* survive honest, regime-split testing: +0.107R, PF 1.20,
~48% win, positive in both halves of the sample (0.106 / 0.108). That — and
only that — is the institutional VWAP footprint, and it ships as
`vwap_volume_continuation`. Reproduce: `python -m analytics.vwap_regime_study`
(from `research/`). Fading VWAP (reversion) does **not** work on gold in any
gated form we could find, so it is not loaded.

**Run as one portfolio** (one position at a time, ≤6/day) on your data:
- **max 6/day (default):** ~3.5 signals/day, win 42%, **+0.101R, PF 1.17**.
- **max 4/day:** ~2.8/day, win 43%, **+0.109R, PF 1.18** — higher per-trade edge.

Both are net-positive; the default trades whenever strategy + market align.
Reproduce: `python -m phase3_bot.portfolio_backtest`.

This is the **multi-setup (4–6/day) mode** — the default. The marketing-grade
"64% win-rate VWAP gold scalper" you find online does **not** survive unbiased
testing; what *does* survive is the **volume-confirmed, trend-gated** VWAP above
(`vwap_volume_continuation`, ~48% win, +0.107R) — included precisely because it
earns its place on the evidence, not the hype. Two modes, set by
`trading.setups` in config.json:

- **Multi (default, 4–6/day):** all five setups → ~3.5/day, +0.101R.
- **Precision (1–3/day):** set `"setups": ["asian_range_breakout","orb_london"]`
  → ~1.2/day, +0.132R (higher per-trade quality, fewer trades).

Raise `trading.min_confidence` to 65 to keep only tier-1 signals.

### On the "20 Pips Challenge" ladder sheet
The sheet (`core/ladder.py`, identical to the one in `Minikee_Bot_V2`) is a
**sequential fixed-target martingale**: each level demands a bigger lot and
assumes you clear levels in order. On a ~46–53% win-rate edge that **loss-
spirals** (worst observed losing streak: 11). **We do not force SL/TP/lot to the
sheet.** Instead:
- **Lot = risk-based dynamic compounding** — a fixed % of your *current* balance
  (default 1.5%), so lots grow as the account grows and **shrink** as it draws
  down. After consecutive losses the bot **de-risks** (0 → ×1, 2 losses → ×0.5,
  3 → ×0.33, 4 → ×0.25, 5 → sit out) — the opposite of martingale. This is the
  "compound lot so I don't loss-spiral" you asked for, done correctly.
- **SL/TP = the engine's structure-aware levels** (ATR-based, ~15–45 pip SL,
  ~2R TP) — what was actually validated. Forcing a fixed 20-pip TP regardless of
  volatility breaks the edge.
- The ladder still shows up on every card and in `/status` as a **milestone
  tracker** (which level your balance sits on) so you keep the "level-up" view
  without the blow-up risk.

---

## Setup

1. **MT5**: keep the MetaTrader 5 terminal open and logged into the GOLD.i#
   account. (`MetaTrader5` Python package is already installed.)
2. **Telegram token**: talk to **@BotFather** → `/newbot` → copy the token.
3. Configure (env vars preferred):
   ```bash
   set TELEGRAM_BOT_TOKEN=123456:ABC...      # Windows: setx, or paste into config.json
   set TELEGRAM_CHAT_ID=                      # optional; bot binds to your first message
   ```
   Or edit `phase3_bot/config.json` (created on first run). Symbol, risk %,
   daily cap, cooldown, pip size and the de-risk schedule all live there.
4. **Run**:
   ```bash
   cd "Goldex_Telegram_Edition"
   python -m phase3_bot.run
   ```
   Then message your bot once (so it binds to your chat) and send `/help`.

Set your real balance with `/balance 250` so lot sizing is correct.

---

## Telegram commands

| Command | What it does |
|---|---|
| `/status` | balance, ladder level, today's trades/R, streak, armed/holding |
| `/log` | last 10 signals with outcomes |
| `/csv` | download the **full journal as CSV** |
| `/win <id>` `/loss <id>` `/be <id>` | record an outcome (updates balance, streak, de-risk) |
| `/note <text>` | attach a note to the last signal |
| `/balance <amt>` | set/sync account balance |
| `/risk <pct>` | set base risk % per trade (0–10) |
| `/pause` `/resume` | stop / start pushing signals |
| `/check` | force an engine evaluation right now |
| `/help` | command list |

Each signal card shows entry, SL, TP (price **and** pips), lot, $ risk → $
target, the de-risk note, your ladder level, live spread, and *why* (the
engine's reasoning). Reply `/win 12` etc. when the trade closes.

---

## How it works (architecture)

```
run.py
└─ core/app.py  (GoldexApp)
   ├─ market loop  every ~20s: mt5_feed.bars() → engine_bridge.evaluate_latest()
   │                → risk.can_trade() / risk.plan_lot() → journal + push card
   └─ telegram loop: stdlib long-poll → command handlers
core/
  multi_engine.py   → drives the net-positive setups live (reuses the research
                       framework strategy code; parity guaranteed). Default.
  engine_bridge.py  → anchor-only bridge to the phase2 signal_engine (used by the
                       component smoke test / precision reference)
  mt5_feed.py       → closed M5 bars + live spread, native broker clock
  risk.py           → risk-based lot sizing + anti-spiral governor + ladder ref
  journal.py        → SQLite signals/notes, outcome tracking, CSV export
  formatter.py      → Telegram cards (HTML)
  telegram_client.py→ tiny urllib Bot API client (no third-party deps)
  news.py           → economic-calendar gate: mutes signals around high-impact
                       USD events (auto-pulled daily from the ForexFactory feed)
  settings.py       → config.json + persisted runtime state.json
  ladder.py         → the 20-Pips-Challenge sheet (milestone reference only)
```

**News & spread gating:** `risk.can_trade()` withholds signals (a) inside a
window around high-impact USD events — default −30/+15 min, configurable under
`news` in `config.json` — and (b) whenever the live spread exceeds
`trading.max_spread_usd` (default $0.60). The calendar lives in
`data/news_calendar.json`, refreshes once per UTC day from the free
ForexFactory weekly feed, and can be hand-edited or refreshed on demand with
`/news update`. If the feed is unreachable the bot keeps running on the cached
calendar (fail-open) and tells you. Use `/news` to see upcoming events and
whether a lock is active; `/news on|off` to toggle.

**Time handling:** live bars come from the *same* MT5 terminal/clock as the
validated dataset and are fed **raw** (no tz conversion) to preserve session-
window parity — deliberately avoiding the UTC-offset inversion bug documented in
`phase2/reports/REPORT_2A...md`.

## Test

```bash
python -m phase3_bot.smoke_multi        # offline: 4-setup live engine parity
python -m phase3_bot.portfolio_backtest  # the 4-6/day portfolio's real numbers
python -m phase3_bot.smoke_test          # anchor component test
```

One position at a time is enforced: no new signal is pushed while a trade is
still open — resolve it with `/win` `/loss` `/be` first.

## Deploying live (checklist)
1. `pip install -r requirements.txt` on the Windows PC that runs MetaTrader 5.
2. Open the MT5 terminal and log into the gold account; confirm the symbol
   (`GOLD.i#`) is visible in Market Watch.
3. Set secrets via env vars (preferred): `TELEGRAM_BOT_TOKEN` (and optionally
   `TELEGRAM_CHAT_ID`). Otherwise edit `phase3_bot/config.json`.
4. `python -m phase3_bot.run`, then message the bot once to bind the chat and
   `/balance 80` to set your starting balance.
5. Keep the MT5 terminal running. If it drops, the bot **self-heals**: it pings
   the terminal each cycle, reconnects automatically, tells you when it's lost
   and again when it's back, and withholds signals while disconnected (your
   Telegram commands keep working the whole time).

For an always-on box, run it under a process manager that restarts on reboot
(Windows Task Scheduler "at logon", or NSSM as a service).

## Resilience
- **MT5 self-heal** — `mt5_feed.health()` + `ensure_connected()` reconnect a
  dropped terminal with no manual restart; the market loop never dies on a feed
  error (it flags the connection unhealthy and retries next cycle).
- **Telegram is non-fatal** — if Telegram is unreachable the bot keeps running:
  the MT5 market loop and the **terminal candle feed stay live**, signals print
  to the console, and Telegram is retried in the background ([TELEGRAM] lines
  show connect/drop/reconnect). It never crashes the engine.
- **Daily file log** — the whole terminal stream (candles, signals, connection
  and Telegram status) is mirrored to `data/logs/goldex_YYYY-MM-DD.log`, one file
  per UTC day, each line stamped with the write time. A persistent audit trail
  even when you're not watching the console. Toggle via `log.to_file` in config.
- **News feeds are redundant** — multiple calendar mirrors are tried in order
  (`news.feed_urls`), then the cached `data/news_calendar.json` as a last resort,
  so one dead provider can't silently disable the gate. Add your own provider to
  `feed_urls` if you have one.

### Telegram won't connect (WinError 10060)?
Your network resolves `api.telegram.org` but blocks the connection (common on
some ISPs / corporate / campus Wi-Fi). The bot still runs on the terminal feed.
To get Telegram working:
1. **Test on mobile data** — tether your phone's hotspot and restart. If it
   works there, your fixed line is blocking Telegram.
2. **Use a VPN** (e.g. Cloudflare WARP — free) to bypass the block, or
3. **Set a proxy** in `config.json` → `telegram.proxy`
   (e.g. `"http://127.0.0.1:8080"`), or export `HTTPS_PROXY`.
Diagnose any time with: `python -c "import socket; socket.create_connection((socket.gethostbyname('api.telegram.org'),443),5)"`
(no error = reachable).

## Honest limits (read these)
- In-sample era is one broad gold up-cycle; OOS gate passed but no 2022–24 bear
  test was available locally. **This is not fixable in code** — size
  conservatively and re-validate when bear-market data is in hand.
- The edge is **trend/volatility-expansion**; it fades to break-even in sideways
  / low-vol regimes (the quality filters screen most of this).
- Economic-calendar gating is built in (`news.py`, on by default) and mutes
  signals around high-impact USD prints; it depends on third-party feeds, so
  keep an eye on `/news` and don't rely on it alone around exotic events.
