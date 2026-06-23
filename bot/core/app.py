"""
GOLDEX orchestrator — wires the validated engine, MT5 feed, risk governor,
journal and Telegram together.

Two cooperating threads:
  * market loop   — every `evaluate_seconds`, pull closed M5 bars, run the
                    engine on the last bar, and push a signal card if the
                    governor allows (≤6/day, cooldown, de-risk halts).
  * telegram loop — long-poll for your commands (status/log/csv/win/loss/...).

The bot NEVER places orders; it only throws precise signals you trade manually.
"""
from __future__ import annotations
import os
import re
import time
import threading
import datetime as dt
from typing import Optional

from . import formatter, risk
from .settings import load_config, save_config, load_state, save_state, State, DATA_DIR
from .journal import Journal
from .multi_engine import MultiEngine
from .mt5_feed import MT5Feed
from .news import NewsFilter
from .runlog import RunLog
from .telegram_client import TelegramClient


class GoldexApp:
    def __init__(self):
        self.cfg = load_config()
        self.state = load_state()
        self.lock = threading.Lock()
        self.journal = Journal(self.cfg["journal"]["db_file"])
        self.tf_engines = self._build_tf_engines()   # ordered H4..M5 (highest edge first)
        self.engine = next((e["engine"] for e in self.tf_engines
                            if e["tf"] == "M5"), self.tf_engines[0]["engine"])
        self._last_bar_seen: dict = {}   # last closed-bar time evaluated, per timeframe
        self._tf_warned: dict = {}       # one-time "this TF's feed is unavailable" notices
        self._bar_seen_at: dict = {}     # tf -> (latest_bar_time, wall-clock first seen)
        self._market_state = "?"         # OPEN / CLOSED — surfaced in /status
        self.feed = MT5Feed(
            symbol=self.cfg["mt5"]["symbol"], timeframe=self.cfg["mt5"]["timeframe"],
            login=self.cfg["mt5"].get("login", 0),
            password=self.cfg["mt5"].get("password", ""),
            server=self.cfg["mt5"].get("server", ""))
        self.news = NewsFilter(DATA_DIR, self.cfg.get("news", {}))
        _log_cfg = self.cfg.get("log", {})
        self.rlog = RunLog(os.path.join(DATA_DIR, _log_cfg.get("dir", "logs")),
                           to_file=_log_cfg.get("to_file", True))
        self.tg = TelegramClient(self.cfg["telegram"]["bot_token"],
                                 timeout=self.cfg["telegram"].get("poll_timeout", 30),
                                 proxy=self.cfg["telegram"].get("proxy", ""))
        self.chat_id = str(self.cfg["telegram"].get("chat_id") or "")
        self.running = True
        self._last_spread: Optional[float] = None
        self._mt5_down = False           # tracks connection-lost state (no spam)
        self._tg_down = False            # tracks Telegram reachability (no spam)
        self._last_console_bar = None    # last M5 bar printed to the terminal
        self._adverse_warned_id = None   # open-trade id already warned as "market turned"

    # -- helpers ------------------------------------------------------------ #
    def _save(self):
        save_state(self.state)

    def notify(self, text: str):
        if self.chat_id:
            self.tg.send_message(self.chat_id, text)

    def _today_str(self, ts) -> str:
        return str(ts)[:10]

    def _resolve_day(self, arg: str) -> str:
        """Map a /journal argument to a UTC date string (default: today)."""
        arg = (arg or "").strip().lower()
        today = dt.datetime.utcnow().date()
        if arg in ("", "today"):
            return today.isoformat()
        if arg in ("yesterday", "yday"):
            return (today - dt.timedelta(days=1)).isoformat()
        try:                                   # accept an explicit YYYY-MM-DD
            return dt.date.fromisoformat(arg).isoformat()
        except ValueError:
            return today.isoformat()

    def _build_tf_engines(self) -> list:
        """One engine per ENABLED timeframe, each with its own validated strategy
        set + stop mode (see bot/multitf_sweep.py). Ordered highest-edge-first
        (H4..M5) so that when two timeframes fire on the same cycle, the bigger-edge
        higher-timeframe signal wins the single position slot."""
        specs = self.cfg.get("timeframes") or [{
            "tf": "M5", "enabled": True, "stops_mode": "structure_atr",
            "history_bars": self.cfg["mt5"]["history_bars"],
            "setups": self.cfg["trading"].get("setups")}]
        sym = self.cfg["mt5"]["symbol"]
        minc = self.cfg["trading"]["min_confidence"]
        vgate = self.cfg["trading"].get("volume_session_gate", False)
        rank = {"M5": 1, "M15": 2, "M30": 3, "H1": 4, "H4": 5}
        out = []
        for spec in specs:
            if not spec.get("enabled", True):
                continue
            mode = spec.get("stops_mode", "strategy")
            stops = self.cfg.get("stops") if mode == "structure_atr" else {"mode": "strategy"}
            eng = MultiEngine(symbol=sym, setups=spec.get("setups"), min_confidence=minc,
                              volume_session_gate=vgate, stops=stops)
            out.append({"tf": spec["tf"], "engine": eng,
                        "history_bars": int(spec.get("history_bars", 500)),
                        "manage": spec.get("manage", "fixed")})
        out.sort(key=lambda e: rank.get(e["tf"], 0), reverse=True)
        return out

    def _bar_status(self, tf, newbar, step, server_t, now_wall):
        """Decide whether a timeframe's latest CLOSED bar is tradeable RIGHT NOW.
        Returns 'ok', 'future' (corrupt: bar dated ahead of the broker clock), or
        'stale' (no new bar has formed in real time -> market closed/halted).

        Two independent checks, because they catch different failures:
          * future : broker handed a bar timestamped after its own live tick
                     (the 06-24 garbage bars seen at the weekend reopen).
          * stale  : the latest bar stopped advancing in REAL wall-clock time
                     (weekend / holiday / feed stall) — clock-offset-agnostic.
        """
        factor = float(self.cfg.get("market", {}).get("stale_bar_factor", 2.5))
        if server_t is not None and newbar > server_t + 2 * step:
            return "future"
        prev = self._bar_seen_at.get(tf)
        if prev is None or prev[0] != newbar:
            self._bar_seen_at[tf] = (newbar, now_wall)
            first_seen = now_wall
        else:
            first_seen = prev[1]
        if (now_wall - first_seen).total_seconds() > factor * step.total_seconds():
            return "stale"
        return "ok"

    def _tf_bars(self, tf: str, history: int):
        """Closed bars for a timeframe, isolating feed errors so one timeframe can
        never break the others or the M5 path. Returns None on any feed trouble."""
        try:
            return self.feed.bars_tf(tf, history)
        except Exception as e:
            if not self._tf_warned.get(tf):
                self.rlog.write(f"[TF {tf}] feed unavailable ({e}); skipping it.")
                self._tf_warned[tf] = True
            return None

    # -- market loop -------------------------------------------------------- #
    def _arm(self):
        """One-time arming once the feed is first live: refresh news + announce."""
        self.cfg["mt5"]["contract_size"] = self.feed.contract_size
        if self.news.enabled and self.news.auto_update:
            _, msg = self.news.update_from_feed()
            self.rlog.write(f"news: {msg}")
        self.rlog.write(f"[ARMED] {self.cfg['mt5']['symbol']} contract "
                        f"{self.feed.contract_size:g} oz/lot · news events "
                        f"{len(self.news.events)} · live candle feed below:")
        self.notify(f"🟢 GOLDEX armed on <b>{self.cfg['mt5']['symbol']}</b> "
                    f"(contract {self.feed.contract_size:g} oz/lot). "
                    f"Watching for the London-open Asian-range break."
                    + (f"\n🗞 News gate ON · {len(self.news.events)} high-impact "
                       f"events loaded." if self.news.enabled else ""))

    def market_loop(self):
        if not self.feed.package_available():
            self.rlog.write("[OFF] MetaTrader5 package not installed — market loop OFF.")
            self.notify("⚠️ MetaTrader5 package not installed on this machine — "
                        "market loop is OFF; Telegram commands still work.")
            return
        self.rlog.write("[BOOT] market loop starting — connecting to MT5…")
        period = self.cfg["trading"]["evaluate_seconds"]
        armed = False
        while self.running:
            try:
                # --- keep the terminal connection alive (self-healing) -------- #
                if not self.feed.health():
                    if self.feed.ensure_connected():
                        self.cfg["mt5"]["contract_size"] = self.feed.contract_size
                        if not armed:
                            armed = True
                            self._arm()
                        elif self._mt5_down:
                            self.rlog.write("[RECONNECTED] MT5 back online.")
                            self.notify("🔌 MT5 reconnected — back online and watching.")
                        self._mt5_down = False
                    else:
                        if not self._mt5_down:
                            self.rlog.write(f"[DISCONNECTED] MT5 lost — retrying every {period}s.")
                            self.notify("⚠️ MT5 connection lost — retrying every "
                                        f"{period}s. Signals paused until it's back "
                                        "(commands still work).")
                            self._mt5_down = True
                        time.sleep(period)
                        continue
                # --- normal cycle --------------------------------------------- #
                self.news.maybe_daily_update()
                self._evaluate_once()
                self._maybe_daily_report()
            except Exception as e:
                # a raised error usually means the feed dropped mid-call; flag the
                # connection unhealthy so the next cycle reconnects.
                self.rlog.write(f"[ERROR] market loop: {e}")
                self.feed.connected = False
            time.sleep(period)

    def _emit_signal(self, sig, tf, last_bar, bar_close, spread, today, plan,
                     manage="fixed"):
        """Journal, count and render ONE signal (tagged with its timeframe) using a
        pre-computed lot plan. Must be called while holding self.lock. Returns
        (signal_id, telegram_card)."""
        lref = risk.ladder_reference(self.state.balance)
        reasoning = [f"TIMEFRAME {tf} — trade this on your {tf} chart"] + list(sig.reasoning)
        sid = self.journal.add_signal(
            bar_time=last_bar, symbol=sig.symbol, direction=sig.direction.value,
            entry=sig.entry, stop_loss=sig.stop_loss, take_profit=sig.take_profit,
            sl_pips=plan.sl_pips, tp_pips=plan.tp_pips, reward_risk=sig.reward_risk,
            confidence=sig.confidence, regime=sig.regime, lot=plan.lot,
            dollar_risk=plan.dollar_risk, dollar_reward=plan.dollar_reward,
            ladder_level=lref["level"], balance_at=self.state.balance,
            reasoning=" | ".join(reasoning), setup=f"{tf}:{getattr(sig, 'setup', '')}")
        self.state.trades_today += 1
        self.state.last_signal_ts = dt.datetime.utcnow().isoformat(timespec="seconds")
        self.state.last_signal_date = today
        self._save()
        card = formatter.signal_card(
            signal_id=sid, signal=sig, lot_plan=plan, ladder_ref=lref,
            balance=self.state.balance, trades_today=self.state.trades_today - 1,
            max_trades=self.cfg["trading"]["max_trades_per_day"], spread_usd=spread,
            bar_close=bar_close, timeframe=tf, manage=manage)
        self.rlog.write(formatter.signal_console(
            signal_id=sid, signal=sig, lot_plan=plan, spread_usd=spread,
            bar_close=bar_close, timeframe=tf))
        return sid, card

    # timeframe ranking (minutes) — a faster TF turning against a slower-TF trade
    # is just noise; only same-or-higher TF flips matter for an open position.
    _TF_MIN = {"M1": 1, "M5": 5, "M15": 15, "M30": 30, "H1": 60, "H4": 240, "D1": 1440}

    def _watch_open_trade(self, holding, *, regime, opposing, tf, bar_close):
        """One position is open. We never open a second (one-position rule), but if
        the market turns against the open trade — on the trade's OWN timeframe or a
        higher one — we push ONE management heads-up. This is not a tradeable signal;
        it just flags that conditions changed so the trade can be protected/exited.

        Faster timeframes are ignored on purpose: an M5 blip against an M15/H1 swing
        is noise (e.g. #7 won despite a brief M5 down-flick). 'Against' = the live
        trend regime on this TF flipped opposite the trade, or an opposing setup
        formed on this TF. The latch clears when the market re-aligns (or a different
        trade becomes the open one), so a genuine later turn warns again."""
        trade_tf = str(holding["setup"] or "").split(":")[0] or "M5"
        # only the trade's own timeframe or slower can warn about it
        if self._TF_MIN.get(tf, 0) < self._TF_MIN.get(trade_tf, 0):
            return
        sid = holding["id"]
        side = str(holding["direction"]).upper()                 # BUY / SELL
        reg = (regime or "").upper()
        trend_against = ((side == "BUY" and reg == "TRENDING_DOWN") or
                         (side == "SELL" and reg == "TRENDING_UP"))
        setup_against = (opposing is not None
                         and opposing.direction.value.upper() != side)
        if not (trend_against or setup_against):
            if self._adverse_warned_id == sid:
                self._adverse_warned_id = None                   # re-aligned: re-arm
            return
        if self._adverse_warned_id == sid:
            return                                               # already warned
        self._adverse_warned_id = sid

        reasons = []
        if trend_against:
            reasons.append(f"the <b>{tf}</b> regime flipped to <b>{reg}</b>")
        if setup_against:
            reasons.append(f"an opposing <b>{opposing.direction.value} "
                           f"{getattr(opposing, 'setup', '')}</b> setup formed on "
                           f"<b>{tf}</b>")
        why = " and ".join(reasons)
        self.rlog.write(f"[{str(bar_close)[:16]}] ⚠ ADVERSE on open #{sid} "
                        f"({side}, {trade_tf}): {why}")
        self.notify(
            f"⚠️ <b>Manage open #{sid} ({side} · {trade_tf})</b>\n"
            f"Not a new signal — just a heads-up: {why}.\n"
            f"Consider protecting this trade — move SL to <b>breakeven</b>, take "
            f"partial, or reply <code>closed at &lt;price&gt;</code> when you're out. "
            f"The bot stays on the one-position rule either way.")

    def _evaluate_once(self, force_reply_chat: Optional[str] = None):
        """Scan every enabled timeframe (highest edge first). Push the first valid
        signal; one position at a time across ALL timeframes. The M5 stream drives
        the per-candle terminal feed."""
        spread = self.feed.live_spread_usd()
        self._last_spread = spread
        m5 = self.feed.bars(self.cfg["mt5"]["history_bars"])
        m5_step = (m5.index[-1] - m5.index[-2]) if len(m5) > 1 else dt.timedelta(minutes=5)
        today = self._today_str(m5.index[-1])
        try:
            server_t = self.feed.server_time()     # broker clock, for future-bar detection
        except Exception:
            server_t = None
        now_wall = dt.datetime.utcnow()            # real time, for staleness (market closed)

        def _decide_log(bar_close, reason, took=False, sid=None, sig=None, tf="M5"):
            self.journal.log_decision(
                bar_time=bar_close, reason=(reason if tf == "M5" else f"[{tf}] {reason}"),
                took=took, signal_id=sid, spread=spread,
                regime=(sig.regime if sig else ""),
                session=(getattr(sig, "session", "") if sig else ""))
            # terminal candle feed: one line per closed M5 bar, plus every taken signal
            if took or (tf == "M5" and bar_close != self._last_console_bar):
                if tf == "M5":
                    self._last_console_bar = bar_close
                sess = (getattr(sig, "session", "") if sig else "") or "-"
                reg = (sig.regime if sig else "") or "-"
                sp = f"${spread:.2f}" if spread is not None else "n/a"
                tag = f"🟢 {tf} SIGNAL" if took else "·  no-trade"
                self.rlog.write(f"[{str(bar_close)[:16]}] {tf:<3} {sess:<6} {reg:<17} "
                                f"spread {sp:<6} {tag}: {reason}")

        card = None
        with self.lock:
            self.state.roll_day(today)
            holding = self.journal.last_pending()       # one position across ALL TFs
            for spec in self.tf_engines:                # H4, H1, M15, M5
                tf = spec["tf"]
                df = m5 if tf == "M5" else self._tf_bars(tf, spec["history_bars"])
                if df is None or len(df) < 2:
                    continue
                newbar = df.index[-1]
                step = (df.index[-1] - df.index[-2]) if len(df) > 1 else m5_step
                bar_close = newbar + step
                # MARKET-STATE GUARD (runs every cycle, BEFORE the signal dedup, so
                # staleness can accumulate). Never trade a future/corrupt bar or a
                # market that has stopped producing fresh bars (weekend/halt).
                status = self._bar_status(tf, newbar, step, server_t, now_wall)
                if status != "ok":
                    if tf == "M5":
                        self._market_state = "CLOSED"
                        _decide_log(bar_close, (
                            "market data rejected: bar is dated in the future (feed glitch)"
                            if status == "future" else
                            "market CLOSED / stale — no fresh bar forming, not trading"),
                            tf="M5")
                    continue
                if tf == "M5":
                    self._market_state = "OPEN"

                forced_m5 = bool(force_reply_chat) and tf == "M5"
                if self._last_bar_seen.get(tf) == newbar and not forced_m5:
                    continue                            # this closed bar already judged
                self._last_bar_seen[tf] = newbar

                sig, reject = spec["engine"].evaluate_latest(df, spread_usd=spread)
                # A position is open: we won't open a second (one-position rule),
                # but watch the market turning against the open trade and warn once
                # so it can be protected/exited instead of silently riding the flip.
                if holding is not None:
                    self._watch_open_trade(
                        holding, regime=getattr(spec["engine"], "last_regime", ""),
                        opposing=sig, tf=tf, bar_close=bar_close)
                if sig is None:
                    if tf == "M5":
                        _decide_log(bar_close, reject or "no_setup_triggered", tf="M5")
                    if forced_m5:
                        self.tg.send_message(force_reply_chat,
                            f"No signal on bar closing {str(bar_close)[:16]} — {reject}.")
                    continue
                if holding is not None:
                    _decide_log(bar_close, f"holding open #{holding['id']}", sig=sig, tf=tf)
                    if forced_m5:
                        self.tg.send_message(force_reply_chat,
                            f"Holding #{holding['id']} — resolve it first (reply "
                            f"'TP hit' / 'SL hit' / 'closed at &lt;price&gt;').")
                    continue
                can, why = risk.can_trade(self.state, self.cfg,
                                          news_filter=self.news, spread_usd=spread)
                if not can:
                    _decide_log(bar_close, f"withheld: {why}", sig=sig, tf=tf)
                    if forced_m5:
                        self.tg.send_message(force_reply_chat, f"[{tf}] withheld: {why}.")
                    continue
                # Size the trade, then refuse it if even the MIN lot would over-risk
                # the account (wide higher-TF stop on a small balance). Higher TFs
                # auto-unlock only once the balance can size their stops safely.
                plan = risk.plan_lot(
                    entry=sig.entry, stop_loss=sig.stop_loss, take_profit=sig.take_profit,
                    reward_risk=sig.reward_risk, state=self.state, cfg=self.cfg,
                    contract_size=self.cfg["mt5"]["contract_size"])
                max_rpt = self.cfg["risk"].get("max_risk_pct_per_trade") or 0
                if (max_rpt and self.state.balance > 0
                        and plan.dollar_risk > self.state.balance * max_rpt / 100.0):
                    pct = plan.dollar_risk / self.state.balance * 100.0
                    _decide_log(bar_close, f"withheld: stop too wide for balance "
                                f"(min lot risks ${plan.dollar_risk:.2f} = {pct:.0f}% "
                                f"> {max_rpt:.0f}% cap)", sig=sig, tf=tf)
                    if forced_m5:
                        self.tg.send_message(force_reply_chat,
                            f"[{tf}] withheld: stop too wide — min lot would risk "
                            f"{pct:.0f}% of balance (cap {max_rpt:.0f}%). This timeframe "
                            f"needs a bigger account to trade safely.")
                    continue
                sid, card = self._emit_signal(sig, tf, newbar, bar_close, spread, today,
                                              plan, spec.get("manage", "fixed"))
                _decide_log(bar_close, f"signal #{sid} {sig.direction.value} "
                            f"{getattr(sig, 'setup', '')}", took=True, sid=sid, sig=sig, tf=tf)
                holding = {"id": sid}                   # now locked; no more emits this cycle
            self._save()
        if card:
            self.notify(card)

    def _maybe_daily_report(self):
        """Once per UTC day, at/after the configured hour, push the day's journal
        (trades + why-no-trade) to Telegram, with a reminder of any signal still
        open. Cheap no-op on every other cycle."""
        rep = self.cfg.get("daily_report", {})
        if not rep.get("enabled", True):
            return
        now = dt.datetime.utcnow()
        if now.hour < int(rep.get("utc_hour", 21)):
            return
        today = now.date().isoformat()
        if self.state.last_report_date == today:
            return
        with self.lock:
            self.state.last_report_date = today
            self._save()
            try:
                text = self.journal.day_report_text(today)
            except Exception as e:
                text = f"(journal report unavailable: {e})"
            pend = self.journal.last_pending()
        msg = f"🌙 <b>End-of-day journal — {today}</b>\n<pre>{text[:3500]}</pre>"
        if pend:
            msg += (f"\n⏳ <b>Signal #{pend['id']} is still open.</b> It stays pending "
                    f"(and blocks new signals) until you reply <code>TP hit</code> / "
                    f"<code>SL hit</code> / <code>closed at &lt;price&gt;</code>.")
        self.notify(msg)
        self.rlog.write(f"[DAILY REPORT] sent for {today}"
                        + (f"; #{pend['id']} still pending" if pend else ""))

    # -- telegram loop ------------------------------------------------------ #
    def telegram_loop(self):
        me = self.tg.get_me()
        if me.get("ok"):
            self.rlog.write(f"[TELEGRAM] connected as "
                            f"@{(me.get('result') or {}).get('username','?')}.")
            self._tg_down = False
        else:
            self.rlog.write("[TELEGRAM] not reachable yet: "
                            f"{me.get('error') or me}\n           Bot keeps running — "
                            "terminal feed is live; will keep retrying in the background.")
            self._tg_down = True
        offset = 0
        while self.running:
            try:
                updates = self.tg.get_updates(offset)
                # transition logging (uses the cheap health flag, no extra call)
                if self.tg.last_ok and self._tg_down:
                    self.rlog.write("[TELEGRAM] reconnected.")
                    self._tg_down = False
                elif not self.tg.last_ok and not self._tg_down:
                    self.rlog.write("[TELEGRAM] unreachable — retrying; terminal feed still live.")
                    self._tg_down = True
                for u in updates:
                    offset = u["update_id"] + 1
                    msg = u.get("message") or u.get("edited_message")
                    if not msg or "text" not in msg:
                        continue
                    chat_id = str(msg["chat"]["id"])
                    # bind to the first chatter if no chat_id configured yet
                    if not self.chat_id:
                        self.chat_id = chat_id
                        self.cfg["telegram"]["chat_id"] = chat_id
                        save_config(self.cfg)
                        self.tg.send_message(chat_id, "🔗 Bound to this chat. " + formatter.HELP)
                    if chat_id != self.chat_id:
                        continue
                    try:
                        self.handle_command(msg["text"].strip(), chat_id)
                    except Exception as e:
                        self.tg.send_message(chat_id, f"⚠️ error: {e}")
            except Exception as e:
                # the loop must never die — Telegram trouble can't stop the engine
                self.rlog.write(f"[TELEGRAM] loop error (retrying in 5s): {e}")
                time.sleep(5)

    def _normalize_message(self, text: str) -> str:
        """Translate a plain-English reply into the equivalent command, so you
        never have to type slash syntax. Examples:
            'TP hit' / 'target hit' / 'won'        -> win
            'SL hit' / 'stopped out' / 'lost'      -> loss
            'break even' / 'BE'                    -> be
            'closed at 4710' / 'out at 4710.5'     -> closed 4710
            'skip' / 'no trade' / "didn't take"    -> skip
        Anything that is already a command (with or without a leading '/'),
        a /note, or unrelated text is returned unchanged."""
        raw = text.strip()
        if not raw or raw.startswith("/"):
            return raw                       # explicit slash command — leave as-is
        low = raw.lower()
        head = low.split()[0]
        # commands that keep their own argument parsing are passed through as-is
        if head in ("status", "log", "csv", "journal", "logs", "balance", "risk",
                    "pause", "resume", "check", "news", "note", "help", "start",
                    "win", "loss", "be", "skip", "cancel", "closed", "close"):
            return raw
        # closed at a price:  "closed at 4710", "out at 4710.5", "exit 4710"
        if re.search(r"\b(clos\w*|exit\w*|book\w*|fill\w*|sold|out\s+at|done\s+at)\b", low):
            nums = re.findall(r"-?\d+(?:\.\d+)?", low)
            return f"closed {nums[-1]}" if nums else "closed"
        if re.search(r"\bbreak[\s-]?even\b|\bbe\s*hit\b|\bscratch\b", low):
            return "be"
        if re.search(r"\b(tp|take[\s-]?profit|target|won|winner|win|profit)\b", low):
            return "win"
        if re.search(r"\b(sl|stop[\s-]?loss|stop[\s-]?out|stopped|lost|loss|loser)\b", low):
            return "loss"
        if re.search(r"\b(skip\w*|cancel\w*|void|missed|miss|no[\s-]?trade|ignore)\b|didn'?t\s+take", low):
            return "skip"
        return raw

    def handle_command(self, text: str, chat_id: str):
        text = self._normalize_message(text)
        parts = text.split()
        if not parts:
            return
        cmd = parts[0].lower().lstrip("/").split("@")[0]
        arg = parts[1] if len(parts) > 1 else ""
        rest = text.partition(" ")[2].strip()

        if cmd in ("start", "help"):
            self.tg.send_message(chat_id, formatter.HELP)

        elif cmd == "status":
            with self.lock:
                can, why = risk.can_trade(self.state, self.cfg,
                                          news_filter=self.news,
                                          spread_usd=self._last_spread)
                card = formatter.status_card(
                    state=self.state, ladder_ref=risk.ladder_reference(self.state.balance),
                    cfg=self.cfg, can=can, reason=why, stats=self.journal.stats(),
                    spread_usd=self._last_spread, market_state=self._market_state)
            self.tg.send_message(chat_id, card)

        elif cmd == "log":
            self.tg.send_message(chat_id, formatter.log_card(self.journal.recent(10)))

        elif cmd == "csv":
            path = self.journal.export_csv()
            res = self.tg.send_document(chat_id, path, caption="Goldex journal export")
            if not res.get("ok"):
                self.tg.send_message(chat_id, f"CSV export failed: {res.get('error')}")

        elif cmd in ("journal", "logs"):
            day = self._resolve_day(arg)
            with self.lock:
                preview = self.journal.day_report_text(day)
                path = self.journal.export_day_text(day)
            res = self.tg.send_document(chat_id, path,
                                        caption=f"Goldex journal — {day}")
            if not res.get("ok"):
                # fall back to inline text if the document upload fails
                self.tg.send_message(chat_id, "<pre>" + preview[:3900] + "</pre>")

        elif cmd in ("win", "loss", "be"):
            self._record_outcome(cmd, arg, chat_id)

        elif cmd in ("skip", "cancel"):
            self._skip_signal(arg, chat_id)

        elif cmd in ("closed", "closedat", "close"):
            self._record_closed(rest, chat_id)

        elif cmd == "note":
            if not rest:
                self.tg.send_message(chat_id, "Usage: /note your text")
                return
            last = self.journal.last_pending()
            sid = last["id"] if last else None
            self.journal.add_note(rest, sid)
            self.tg.send_message(chat_id, f"📝 noted{' on #' + str(sid) if sid else ''}.")

        elif cmd == "balance":
            try:
                bal = float(arg)
            except ValueError:
                self.tg.send_message(chat_id, "Usage: /balance 250.00"); return
            with self.lock:
                if self.state.starting_balance <= 0 or self.state.balance == self.state.starting_balance:
                    self.state.starting_balance = bal
                self.state.balance = bal
                self.state.day_start_balance = bal
                self._save()
            self.tg.send_message(chat_id, f"💰 balance set to ${bal:,.2f}.")

        elif cmd == "risk":
            try:
                pct = float(arg)
                assert 0 < pct <= 10
            except (ValueError, AssertionError):
                self.tg.send_message(chat_id, "Usage: /risk 1.5  (0–10% per trade)"); return
            self.cfg["risk"]["base_risk_pct"] = pct
            save_config(self.cfg)
            self.tg.send_message(chat_id, f"🎚 base risk set to {pct}% per trade.")

        elif cmd == "pause":
            with self.lock:
                self.state.paused = True; self._save()
            self.tg.send_message(chat_id, "⏸ paused — no signals will be pushed.")

        elif cmd == "resume":
            with self.lock:
                self.state.paused = False; self._save()
            self.tg.send_message(chat_id, "▶️ resumed — armed for signals.")

        elif cmd == "check":
            self.tg.send_message(chat_id, "🔎 forcing an evaluation…")
            try:
                self._evaluate_once(force_reply_chat=chat_id)
            except Exception as e:
                self.tg.send_message(chat_id, f"check failed: {e}")

        elif cmd == "news":
            self._news_command(arg.lower(), chat_id)

        else:
            self.tg.send_message(chat_id, "Unknown command. /help for the list.")

    def _news_command(self, arg: str, chat_id: str):
        if arg in ("on", "off"):
            self.news.enabled = (arg == "on")
            self.cfg.setdefault("news", {})["enabled"] = self.news.enabled
            save_config(self.cfg)
            self.tg.send_message(chat_id,
                f"🗞 news gate {'ON' if self.news.enabled else 'OFF'}.")
            return
        if arg in ("update", "refresh"):
            ok, msg = self.news.update_from_feed()
            self.tg.send_message(chat_id, f"{'✅' if ok else '⚠️'} {msg}.")
            return

        now = dt.datetime.utcnow()
        blocked, why = self.news.blocked(now)
        head = ("🚫 <b>news lock active</b> — " + why if blocked
                else "🟢 no news lock right now")
        if not self.news.enabled:
            head = "🗞 news gate is OFF (/news on to enable)"
        lines = [head, ""]
        up = self.news.upcoming(now, hours=48)
        if up:
            lines.append("<b>Next high-impact (48h, UTC):</b>")
            for e in up[:8]:
                mins = (e.time - now).total_seconds() / 60.0
                eta = f"{mins/60:.1f}h" if mins >= 60 else f"{mins:.0f}m"
                lines.append(f"• {e.time:%a %d %H:%M} · {e.currency} {e.title} "
                             f"(in {eta})")
        else:
            lines.append("No high-impact events in the next 48h "
                         "(or calendar empty — try /news update).")
        lines.append(f"\nWindow: −{self.news.before_min}/+{self.news.after_min} min "
                     f"· /news update · /news on|off")
        self.tg.send_message(chat_id, "\n".join(lines))

    def _skip_signal(self, arg: str, chat_id: str):
        """Cancel a signal you didn't take — frees the one-position lock WITHOUT
        touching balance or the loss streak, and gives back the daily-cap slot."""
        with self.lock:
            row = self.journal.get(int(arg)) if arg.isdigit() else self.journal.last_pending()
            if row is None or row["status"] != "PENDING":
                self.tg.send_message(chat_id, "No open signal to skip.")
                return
            sid = row["id"]
            self.journal.set_outcome(sid, "SKIP", 0.0, 0.0)
            if self.state.trades_today > 0:
                self.state.trades_today -= 1
            self._save()
        self.rlog.write(f"[SKIP] #{sid} cancelled (not taken) — engine free for next setup.")
        self.tg.send_message(chat_id,
            f"⏭ #{sid} skipped (not taken). Engine is free for the next setup; "
            f"this slot was returned to today's count.")

    def _record_closed(self, rest: str, chat_id: str):
        """Close a trade at the EXACT exit price you give and book the real P/L.
        Usage: /closed <price>   or   /closed <id> <price>"""
        # tolerate natural phrasing like "closed at 4710" / "@4710"
        toks = [t for t in rest.replace("@", " ").split() if t.lower() != "at"]
        try:
            if len(toks) >= 2:
                sid_arg, price = int(toks[0]), float(toks[1])
            elif len(toks) == 1:
                sid_arg, price = None, float(toks[0])
            else:
                raise ValueError
        except ValueError:
            self.tg.send_message(chat_id, "Usage: /closed 4250.50   (or /closed 2 4250.50)")
            return
        with self.lock:
            row = self.journal.get(sid_arg) if sid_arg else self.journal.last_pending()
            if row is None:
                self.tg.send_message(chat_id, "No matching signal to close."); return
            sid = row["id"]
            sign = 1.0 if str(row["direction"]).upper() == "BUY" else -1.0
            entry = float(row["entry"]); sl_dist = abs(entry - float(row["stop_loss"]))
            cs = self.cfg["mt5"]["contract_size"]
            move = (price - entry) * sign                 # favourable price move
            usd = round(move * float(row["lot"]) * cs, 2)
            r = round(move / sl_dist, 2) if sl_dist else 0.0
            status = "WIN" if usd > 0 else "LOSS" if usd < 0 else "BE"
            self.journal.set_outcome(sid, status, r, usd)
            self.state.balance += usd
            self.state.realized_r_today += r
            self.state.realized_usd_today += usd
            if usd < 0:
                self.state.consecutive_losses += 1
            elif usd > 0:
                self.state.consecutive_losses = 0
            self._save()
            new_lref = risk.ladder_reference(self.state.balance)
        icon = {"WIN": "✅", "LOSS": "❌", "BE": "➖"}[status]
        self.rlog.write(f"[CLOSED] #{sid} @ {price:.2f} -> {status} {r:+.2f}R ${usd:+,.2f}")
        self.tg.send_message(chat_id,
            f"{icon} #{sid} closed @ <code>{price:.2f}</code> · {status} · "
            f"{r:+.2f}R · ${usd:+,.2f}\n"
            f"Est. balance ≈ <b>${self.state.balance:,.2f}</b> · Ladder L{new_lref['level']} · "
            f"streak {self.state.consecutive_losses} loss"
            + "\n👉 Reply <code>/balance &lt;exact&gt;</code> to sync your real balance.")

    def _record_outcome(self, kind: str, arg: str, chat_id: str):
        with self.lock:
            if arg.isdigit():
                row = self.journal.get(int(arg))
            else:
                row = self.journal.last_pending()
            if row is None:
                self.tg.send_message(chat_id, "No matching signal to update."); return
            sid = row["id"]
            if kind == "win":
                r, usd, status = row["reward_risk"], row["dollar_reward"], "WIN"
            elif kind == "loss":
                r, usd, status = -1.0, -row["dollar_risk"], "LOSS"
            else:
                r, usd, status = 0.0, 0.0, "BE"
            self.journal.set_outcome(sid, status, r, usd)

            self.state.balance += usd
            self.state.realized_r_today += r
            self.state.realized_usd_today += usd
            if status == "LOSS":
                self.state.consecutive_losses += 1
            elif status == "WIN":
                self.state.consecutive_losses = 0
            self._save()
            new_lref = risk.ladder_reference(self.state.balance)
        icon = {"WIN": "✅", "LOSS": "❌", "BE": "➖"}[status]
        self.tg.send_message(chat_id,
            f"{icon} #{sid} {status} · {r:+.2f}R · ${usd:+,.2f}\n"
            f"Est. balance ≈ <b>${self.state.balance:,.2f}</b> · Ladder L{new_lref['level']} · "
            f"streak {self.state.consecutive_losses} loss"
            + (" ⚠️ de-risking next trade" if self.state.consecutive_losses >= 2 else "")
            + "\n👉 Reply <code>/balance &lt;exact&gt;</code> with your real account "
              "balance — that figure is the source of truth for the next lot size.")

    # -- run ---------------------------------------------------------------- #
    def run(self):
        if not self.cfg["telegram"]["bot_token"]:
            raise SystemExit("No Telegram bot token. Set TELEGRAM_BOT_TOKEN or "
                             "edit bot/config.json.")
        t = threading.Thread(target=self.market_loop, daemon=True)
        t.start()
        # The MARKET loop (MT5 feed + terminal candle stream) runs in its own
        # thread and must outlive any Telegram trouble. Keep the Telegram loop
        # supervised here: if it ever throws, restart it — never exit the process
        # and kill the engine just because Telegram is unreachable.
        try:
            while self.running:
                try:
                    self.telegram_loop()
                except Exception as e:
                    self.rlog.write(f"[TELEGRAM] supervisor restart in 5s: {e}")
                    time.sleep(5)
        except KeyboardInterrupt:
            self.running = False
            self.feed.shutdown()
            print("stopped.")
