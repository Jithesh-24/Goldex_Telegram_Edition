"""
Trade/signal journal — SQLite, with notes, outcome tracking and CSV export.

Every pushed signal is logged. You report the result back from Telegram
(/win /loss /be) and add notes (/note ...); everything is downloadable as CSV
(/csv) for journaling outside the bot.
"""
from __future__ import annotations
import os
import csv
import sqlite3
import datetime as dt
from typing import Optional

from .settings import DATA_DIR


class Journal:
    def __init__(self, db_file: str = "journal.db"):
        self.path = os.path.join(DATA_DIR, db_file)
        self.conn = sqlite3.connect(self.path, check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self._init_schema()

    def _init_schema(self) -> None:
        c = self.conn.cursor()
        c.execute("""
            CREATE TABLE IF NOT EXISTS signals (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                created_at   TEXT,
                bar_time     TEXT,
                symbol       TEXT,
                direction    TEXT,
                entry        REAL,
                stop_loss    REAL,
                take_profit  REAL,
                sl_pips      REAL,
                tp_pips      REAL,
                reward_risk  REAL,
                confidence   INTEGER,
                regime       TEXT,
                setup        TEXT,
                lot          REAL,
                dollar_risk  REAL,
                dollar_reward REAL,
                ladder_level INTEGER,
                balance_at   REAL,
                reasoning    TEXT,
                status       TEXT DEFAULT 'PENDING',  -- PENDING/WIN/LOSS/BE/SKIP
                result_r     REAL,
                result_usd   REAL,
                closed_at    TEXT,
                note         TEXT,
                ticket       INTEGER,    -- MT5 position ticket (links to broker history)
                mfe_r        REAL,       -- max favourable excursion, in R (give-back analysis)
                mae_r        REAL,       -- max adverse excursion, in R
                exit_reason  TEXT        -- SL/TP/TRAIL/BE/EXIT:<why>
            )""")
        # migrate older DBs that predate the management columns (safe no-op if present)
        for col, decl in (("ticket", "INTEGER"), ("mfe_r", "REAL"),
                          ("mae_r", "REAL"), ("exit_reason", "TEXT")):
            try:
                c.execute(f"ALTER TABLE signals ADD COLUMN {col} {decl}")
            except sqlite3.OperationalError:
                pass  # column already exists
        c.execute("""
            CREATE TABLE IF NOT EXISTS notes (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                created_at TEXT,
                signal_id  INTEGER,
                text       TEXT
            )""")
        # One row per CLOSED M5 bar: WHY a trade was or wasn't taken on it.
        # bar_time is UNIQUE so the same candle is never double-logged across the
        # 20s evaluation cycles — this is the auditable "every candle" record.
        c.execute("""
            CREATE TABLE IF NOT EXISTS decisions (
                bar_time   TEXT PRIMARY KEY,   -- M5 bar (broker clock), not system time
                logged_at  TEXT,
                session    TEXT,
                regime     TEXT,
                spread     REAL,
                took       INTEGER DEFAULT 0,  -- 1 if a signal was pushed on this bar
                signal_id  INTEGER,
                reason     TEXT
            )""")
        self.conn.commit()

    def close(self) -> None:
        try:
            self.conn.close()
        except Exception:
            pass

    # -- writes ------------------------------------------------------------- #
    def add_signal(self, *, bar_time, symbol, direction, entry, stop_loss,
                   take_profit, sl_pips, tp_pips, reward_risk, confidence,
                   regime, lot, dollar_risk, dollar_reward, ladder_level,
                   balance_at, reasoning, setup="", ticket=0) -> int:
        c = self.conn.cursor()
        c.execute("""INSERT INTO signals (created_at, bar_time, symbol, direction,
            entry, stop_loss, take_profit, sl_pips, tp_pips, reward_risk,
            confidence, regime, setup, lot, dollar_risk, dollar_reward, ladder_level,
            balance_at, reasoning, ticket)
            VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (dt.datetime.utcnow().isoformat(timespec="seconds"), str(bar_time),
             symbol, direction, entry, stop_loss, take_profit, sl_pips, tp_pips,
             reward_risk, confidence, regime, setup, lot, dollar_risk, dollar_reward,
             ladder_level, balance_at, reasoning, int(ticket)))
        self.conn.commit()
        return int(c.lastrowid)

    def record_outcome(self, signal_id: int, *, status: str, result_r: float,
                       result_usd: float, mfe_r: float = None, mae_r: float = None,
                       exit_reason: str = "") -> bool:
        """Write-back the closed trade with its excursion stats. Fixes the audit
        bug where auto-trades stayed PENDING forever and MFE/MAE were never kept."""
        c = self.conn.cursor()
        c.execute("""UPDATE signals SET status=?, result_r=?, result_usd=?,
                     mfe_r=?, mae_r=?, exit_reason=?, closed_at=? WHERE id=?""",
                  (status, result_r, result_usd, mfe_r, mae_r, exit_reason,
                   dt.datetime.utcnow().isoformat(timespec="seconds"), signal_id))
        self.conn.commit()
        return c.rowcount > 0

    def log_decision(self, *, bar_time, reason: str, took: bool = False,
                     signal_id: Optional[int] = None, spread=None,
                     regime: str = "", session: str = "") -> None:
        """Record (once) why this M5 bar did or didn't produce a trade."""
        c = self.conn.cursor()
        # first decision for the bar wins; upgrade only when a signal is taken
        c.execute("""INSERT OR IGNORE INTO decisions
            (bar_time, logged_at, session, regime, spread, took, signal_id, reason)
            VALUES (?,?,?,?,?,?,?,?)""",
            (str(bar_time), dt.datetime.utcnow().isoformat(timespec="seconds"),
             session, regime, spread, 1 if took else 0, signal_id, reason))
        if took:
            c.execute("""UPDATE decisions SET took=1, signal_id=?, reason=?
                         WHERE bar_time=?""", (signal_id, reason, str(bar_time)))
        self.conn.commit()

    def last_pending(self) -> Optional[sqlite3.Row]:
        c = self.conn.cursor()
        c.execute("SELECT * FROM signals WHERE status='PENDING' ORDER BY id DESC LIMIT 1")
        return c.fetchone()

    def get(self, signal_id: int) -> Optional[sqlite3.Row]:
        c = self.conn.cursor()
        c.execute("SELECT * FROM signals WHERE id=?", (signal_id,))
        return c.fetchone()

    def set_outcome(self, signal_id: int, status: str, result_r: float,
                    result_usd: float) -> bool:
        c = self.conn.cursor()
        c.execute("""UPDATE signals SET status=?, result_r=?, result_usd=?,
                     closed_at=? WHERE id=?""",
                  (status, result_r, result_usd,
                   dt.datetime.utcnow().isoformat(timespec="seconds"), signal_id))
        self.conn.commit()
        return c.rowcount > 0

    def add_note(self, text: str, signal_id: Optional[int] = None) -> None:
        c = self.conn.cursor()
        c.execute("INSERT INTO notes (created_at, signal_id, text) VALUES (?,?,?)",
                  (dt.datetime.utcnow().isoformat(timespec="seconds"), signal_id, text))
        if signal_id is not None:
            c.execute("UPDATE signals SET note=COALESCE(note||' | ','')||? WHERE id=?",
                      (text, signal_id))
        self.conn.commit()

    # -- reads -------------------------------------------------------------- #
    def recent(self, n: int = 10) -> list[sqlite3.Row]:
        c = self.conn.cursor()
        c.execute("SELECT * FROM signals ORDER BY id DESC LIMIT ?", (n,))
        return list(c.fetchall())

    def stats(self) -> dict:
        c = self.conn.cursor()
        c.execute("""SELECT
            COUNT(*) AS n,
            SUM(status='WIN')  AS wins,
            SUM(status='LOSS') AS losses,
            SUM(status='BE')   AS be,
            SUM(status='PENDING') AS pending,
            COALESCE(SUM(result_r),0)   AS total_r,
            COALESCE(SUM(result_usd),0) AS total_usd
            FROM signals""")
        row = dict(c.fetchone())
        closed = (row["wins"] or 0) + (row["losses"] or 0)
        row["winrate"] = (row["wins"] or 0) / closed if closed else 0.0
        return row

    def day_report_text(self, day: Optional[str] = None) -> str:
        """Neat, auditable plain-text report for one UTC day (default: today).
        Lists every trade taken with its outcome, the daily tally, and a count
        of why no trade was taken on the other candles."""
        day = day or dt.datetime.utcnow().strftime("%Y-%m-%d")
        c = self.conn.cursor()
        c.execute("SELECT * FROM signals WHERE substr(bar_time,1,10)=? ORDER BY id",
                  (day,))
        sigs = list(c.fetchall())
        c.execute("""SELECT reason, COUNT(*) n FROM decisions
                     WHERE substr(bar_time,1,10)=? AND took=0
                     GROUP BY reason ORDER BY n DESC""", (day,))
        no_trade = list(c.fetchall())
        c.execute("SELECT COUNT(*) FROM decisions WHERE substr(bar_time,1,10)=?", (day,))
        bars_seen = c.fetchone()[0]

        L = []
        L.append(f"GOLDEX — daily journal {day} (UTC, M5 bar clock)")
        L.append("=" * 56)
        if not sigs:
            L.append("No signals taken today.")
        else:
            wins = sum(1 for s in sigs if s["status"] == "WIN")
            losses = sum(1 for s in sigs if s["status"] == "LOSS")
            be = sum(1 for s in sigs if s["status"] == "BE")
            pend = sum(1 for s in sigs if s["status"] == "PENDING")
            rsum = sum((s["result_r"] or 0) for s in sigs)
            usum = sum((s["result_usd"] or 0) for s in sigs)
            L.append(f"Trades: {len(sigs)}  |  {wins}W {losses}L {be}BE {pend}open"
                     f"  |  {rsum:+.2f}R  ${usum:+,.2f}")
            L.append("-" * 56)
            for s in sigs:
                rr = f"{s['result_r']:+.2f}R" if s["result_r"] is not None else "—"
                L.append(
                    f"#{s['id']} {s['bar_time']}  {s['direction']} {s['setup']}\n"
                    f"   entry {s['entry']:.2f}  SL {s['stop_loss']:.2f}  "
                    f"TP {s['take_profit']:.2f}  RR 1:{s['reward_risk']:.1f}  "
                    f"lot {s['lot']:.2f}\n"
                    f"   conf {s['confidence']}/100  {s['regime']}  "
                    f"bal@ ${s['balance_at']:,.2f}\n"
                    f"   why: {s['reasoning']}\n"
                    f"   result: {s['status']} {rr} ${(s['result_usd'] or 0):+,.2f}"
                    + (f"  note: {s['note']}" if s["note"] else ""))
        L.append("-" * 56)
        L.append(f"Candles evaluated: {bars_seen}.  No-trade reasons:")
        if no_trade:
            for r in no_trade:
                L.append(f"   {r['n']:>4}  {r['reason']}")
        else:
            L.append("   (no decision rows recorded)")
        return "\n".join(L)

    def export_day_text(self, day: Optional[str] = None,
                        out_path: Optional[str] = None) -> str:
        day = day or dt.datetime.utcnow().strftime("%Y-%m-%d")
        out_path = out_path or os.path.join(DATA_DIR, f"journal_{day}.txt")
        with open(out_path, "w", encoding="utf-8") as f:
            f.write(self.day_report_text(day))
        return out_path

    def export_csv(self, out_path: Optional[str] = None) -> str:
        out_path = out_path or os.path.join(
            DATA_DIR, f"journal_export_{dt.datetime.utcnow():%Y%m%d_%H%M%S}.csv")
        c = self.conn.cursor()
        c.execute("SELECT * FROM signals ORDER BY id")
        rows = c.fetchall()
        cols = [d[0] for d in c.description]
        with open(out_path, "w", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            w.writerow(cols)
            for r in rows:
                w.writerow([r[col] for col in cols])
        return out_path
