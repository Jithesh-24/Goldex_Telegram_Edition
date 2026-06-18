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
        self.engine = MultiEngine(
            symbol=self.cfg["mt5"]["symbol"],
            setups=self.cfg["trading"].get("setups"),
            min_confidence=self.cfg["trading"]["min_confidence"],
            volume_session_gate=self.cfg["trading"].get("volume_session_gate", False),
            stops=self.cfg.get("stops"))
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
            except Exception as e:
                # a raised error usually means the feed dropped mid-call; flag the
                # connection unhealthy so the next cycle reconnects.
                self.rlog.write(f"[ERROR] market loop: {e}")
                self.feed.connected = False
            time.sleep(period)

    def _evaluate_once(self, force_reply_chat: Optional[str] = None):
        df = self.feed.bars(self.cfg["mt5"]["history_bars"])
        spread = self.feed.live_spread_usd()
        self._last_spread = spread
        last_bar = df.index[-1]                       # M5 bar OPEN (broker clock)
        # bar CLOSE = open + one bar's width (decisions are timed to the bar, not
        # the system clock).
        bar_step = (df.index[-1] - df.index[-2]) if len(df) > 1 else dt.timedelta(minutes=5)
        bar_close = last_bar + bar_step
        today = self._today_str(last_bar)

        def _log(reason, took=False, sid=None, sig=None):
            self.journal.log_decision(
                bar_time=bar_close, reason=reason, took=took, signal_id=sid,
                spread=spread, regime=(sig.regime if sig else ""),
                session=(getattr(sig, "session", "") if sig else ""))
            # Terminal mirror: one line per CLOSED M5 bar (always print a taken
            # signal). This is the live candle-by-candle feed you can watch in the
            # console even when Telegram is unreachable. Telegram still gets the
            # signal CARD only — not this per-candle stream.
            if took or bar_close != self._last_console_bar:
                self._last_console_bar = bar_close
                sess = (getattr(sig, "session", "") if sig else "") or "-"
                reg = (sig.regime if sig else "") or "-"
                sp = f"${spread:.2f}" if spread is not None else "n/a"
                tag = "🟢 SIGNAL" if took else "·  no-trade"
                self.rlog.write(f"[{str(bar_close)[:16]}] {sess:<6} {reg:<17} "
                                f"spread {sp:<6} {tag}: {reason}")

        with self.lock:
            self.state.roll_day(today)
            sig, reject = self.engine.evaluate_latest(df, spread_usd=spread)

            if sig is None:
                _log(reject or "no_setup_triggered")
                if force_reply_chat:
                    self.tg.send_message(force_reply_chat,
                        f"No signal on bar closing {str(bar_close)[:16]} — {reject}.")
                self._save()
                return

            can, why = risk.can_trade(self.state, self.cfg,
                                      news_filter=self.news, spread_usd=spread)
            if not can:
                _log(f"withheld: {why}", sig=sig)
                if force_reply_chat:
                    self.tg.send_message(force_reply_chat,
                        f"Signal formed but withheld: {why}.")
                self._save()
                return

            # ONE signal at a time — never push a new one while a trade is still
            # open/unresolved. Reply /win|/loss|/be on the open one to free it.
            open_sig = self.journal.last_pending()
            if open_sig is not None:
                _log(f"holding open #{open_sig['id']}", sig=sig)
                if force_reply_chat:
                    self.tg.send_message(force_reply_chat,
                        f"Holding: signal #{open_sig['id']} is still open — "
                        f"resolve it (/win {open_sig['id']} · /loss · /be) first.")
                self._save()
                return

            plan = risk.plan_lot(
                entry=sig.entry, stop_loss=sig.stop_loss, take_profit=sig.take_profit,
                reward_risk=sig.reward_risk, state=self.state, cfg=self.cfg,
                contract_size=self.cfg["mt5"]["contract_size"])
            lref = risk.ladder_reference(self.state.balance)

            sid = self.journal.add_signal(
                bar_time=last_bar, symbol=sig.symbol, direction=sig.direction.value,
                entry=sig.entry, stop_loss=sig.stop_loss, take_profit=sig.take_profit,
                sl_pips=plan.sl_pips, tp_pips=plan.tp_pips, reward_risk=sig.reward_risk,
                confidence=sig.confidence, regime=sig.regime, lot=plan.lot,
                dollar_risk=plan.dollar_risk, dollar_reward=plan.dollar_reward,
                ladder_level=lref["level"], balance_at=self.state.balance,
                reasoning=" | ".join(sig.reasoning), setup=getattr(sig, "setup", ""))
            _log(f"signal #{sid} {sig.direction.value} {getattr(sig,'setup','')}",
                 took=True, sid=sid, sig=sig)

            self.state.trades_today += 1
            self.state.last_signal_ts = dt.datetime.utcnow().isoformat(timespec="seconds")
            self.state.last_signal_date = today
            self._save()

            card = formatter.signal_card(
                signal_id=sid, signal=sig, lot_plan=plan, ladder_ref=lref,
                balance=self.state.balance, trades_today=self.state.trades_today - 1,
                max_trades=self.cfg["trading"]["max_trades_per_day"], spread_usd=spread,
                bar_close=bar_close)
            # full signal block to the terminal + daily log (visible without Telegram)
            self.rlog.write(formatter.signal_console(
                signal_id=sid, signal=sig, lot_plan=plan, spread_usd=spread,
                bar_close=bar_close))
        self.notify(card)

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

    def handle_command(self, text: str, chat_id: str):
        parts = text.split()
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
                    spread_usd=self._last_spread)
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
        toks = rest.split()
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
                             "edit phase3_bot/config.json.")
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
