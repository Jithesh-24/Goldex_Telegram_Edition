"""Telegram message formatting (HTML parse mode)."""
from __future__ import annotations
import html
from typing import Optional


def _emoji_dir(direction: str) -> str:
    return "🟢 BUY" if direction.upper() == "BUY" else "🔴 SELL"


def signal_card(*, signal_id: int, signal, lot_plan, ladder_ref: dict,
                balance: float, trades_today: int, max_trades: int,
                spread_usd: Optional[float], bar_close=None) -> str:
    d = signal.direction.value if hasattr(signal.direction, "value") else str(signal.direction)
    sp = f"${spread_usd:.2f}" if spread_usd is not None else "n/a"
    setup = getattr(signal, "setup", "") or ""
    reasons = "\n".join(f"  • {html.escape(r)}" for r in signal.reasoning[:6])
    close_line = (f"M5 bar closed <code>{str(bar_close)[:16]}</code> (broker clock)\n"
                  if bar_close is not None else "")
    return (
        f"<b>⚡ GOLDEX SIGNAL #{signal_id}</b>  ({_emoji_dir(d)})\n"
        f"<b>{html.escape(signal.symbol)}</b> · <i>{html.escape(setup.replace('_', ' '))}</i>\n"
        f"{close_line}"
        f"conf <b>{signal.confidence}</b>/100 · {html.escape(signal.regime)} regime\n"
        f"━━━━━━━━━━━━━━━━━━━━\n"
        f"<b>Entry</b>   <code>{signal.entry:.2f}</code>\n"
        f"<b>SL</b>      <code>{signal.stop_loss:.2f}</code>  ({lot_plan.sl_pips:.0f} pips)\n"
        f"<b>TP</b>      <code>{signal.take_profit:.2f}</code>  ({lot_plan.tp_pips:.0f} pips)  ·  RR 1:{signal.reward_risk:.1f}\n"
        f"<b>Lot</b>     <code>{lot_plan.lot:.2f}</code>\n"
        f"━━━━━━━━━━━━━━━━━━━━\n"
        f"Risk <b>${lot_plan.dollar_risk:,.2f}</b>  →  Target <b>${lot_plan.dollar_reward:,.2f}</b>\n"
        f"<i>{html.escape(lot_plan.note)}</i>\n"
        f"Balance <b>${balance:,.2f}</b> · Ladder <b>L{ladder_ref['level']}</b>/"
        f"{ladder_ref['total_levels']} (nominal {ladder_ref['nominal_lot']} lot)\n"
        f"Spread {sp} · trade {trades_today + 1}/{max_trades} today\n"
        f"<b>Why:</b>\n{reasons}\n"
        f"━━━━━━━━━━━━━━━━━━━━\n"
        f"Reply <code>/win {signal_id}</code> · <code>/loss {signal_id}</code> · "
        f"<code>/be {signal_id}</code> when closed."
    )


def signal_console(*, signal_id: int, signal, lot_plan, spread_usd=None,
                   bar_close=None) -> str:
    """Plain-text (no HTML) full signal block for the terminal + daily log file,
    so the complete entry/SL/TP/lot/why is visible without Telegram."""
    d = signal.direction.value if hasattr(signal.direction, "value") else str(signal.direction)
    setup = getattr(signal, "setup", "") or ""
    sess = getattr(signal, "session", "") or "-"
    sp = f"${spread_usd:.2f}" if spread_usd is not None else "n/a"
    bc = f"  (bar closed {str(bar_close)[:16]})" if bar_close is not None else ""
    reasons = "; ".join(signal.reasoning[:6])
    # ASCII-only so it renders on ANY Windows console codepage (no box-drawing).
    return "\n".join([
        f"     +- SIGNAL #{signal_id}  {d} {setup.replace('_',' ')}{bc}",
        f"     |  ENTRY {signal.entry:.2f}   SL {signal.stop_loss:.2f} "
        f"({lot_plan.sl_pips:.0f}p)   TP {signal.take_profit:.2f} "
        f"({lot_plan.tp_pips:.0f}p)   RR 1:{signal.reward_risk:.1f}",
        f"     |  LOT {lot_plan.lot:.2f}   risk ${lot_plan.dollar_risk:,.2f}   "
        f"target ${lot_plan.dollar_reward:,.2f}",
        f"     |  conf {signal.confidence}/100   {sess}/{signal.regime}   "
        f"spread {sp}   ({lot_plan.note})",
        f"     |  why: {reasons}",
        f"     +- when closed reply:  /win {signal_id}  |  /loss {signal_id}  |  /be {signal_id}",
    ])


def status_card(*, state, ladder_ref: dict, cfg: dict, can: bool, reason: str,
                stats: dict, spread_usd: Optional[float]) -> str:
    sp = f"${spread_usd:.2f}" if spread_usd is not None else "n/a"
    wr = stats.get("winrate", 0.0)
    return (
        f"<b>📊 GOLDEX STATUS</b>\n"
        f"━━━━━━━━━━━━━━━━━━━━\n"
        f"Balance <b>${state.balance:,.2f}</b> (start ${state.starting_balance:,.2f})\n"
        f"Ladder <b>L{ladder_ref['level']}</b>/{ladder_ref['total_levels']} · "
        f"progress {ladder_ref['progress']*100:.0f}% · next target ${ladder_ref['level_target_usd']:,.0f}\n"
        f"Today: {state.trades_today}/{cfg['trading']['max_trades_per_day']} trades · "
        f"{state.realized_r_today:+.2f}R · ${state.realized_usd_today:+,.2f}\n"
        f"Consecutive losses: <b>{state.consecutive_losses}</b>"
        f"{' ⚠️ de-risking' if state.consecutive_losses >= 2 else ''}\n"
        f"All-time: {stats.get('n',0)} signals · {stats.get('wins',0)}W/"
        f"{stats.get('losses',0)}L · win {wr*100:.0f}% · {stats.get('total_r',0):+.2f}R · "
        f"${stats.get('total_usd',0):+,.2f}\n"
        f"Spread {sp} · {'🟢 ARMED' if can and not state.paused else '🔴 ' + ('PAUSED' if state.paused else 'HOLDING')}\n"
        f"<i>{html.escape(reason)}</i>"
    )


def log_card(rows) -> str:
    if not rows:
        return "No signals logged yet."
    out = ["<b>🗒 Recent signals</b>"]
    for r in rows:
        icon = {"WIN": "✅", "LOSS": "❌", "BE": "➖", "PENDING": "⏳", "SKIP": "🚫"}.get(r["status"], "•")
        rr = f"{r['result_r']:+.2f}R" if r["result_r"] is not None else "—"
        bt = (r["bar_time"] or "")[:16]
        out.append(f"{icon} #{r['id']} {r['direction']} @{r['entry']:.2f} "
                   f"SL{r['stop_loss']:.2f}/TP{r['take_profit']:.2f} "
                   f"lot{r['lot']:.2f} · {r['status']} {rr} · {bt}")
    return "\n".join(out)


HELP = (
    "<b>🤖 GOLDEX — XAUUSD signal bot</b>\n"
    "Validated edge: Asian-range breakout at the London open. Quality over "
    "quantity (≤6/day). You trade manually from each card.\n\n"
    "<b>Commands</b>\n"
    "/status — balance, ladder, today, armed/holding\n"
    "/log — last 10 signals\n"
    "/csv — download full journal as CSV\n"
    "/journal [date] — neat day report (trades + why-no-trade) as a text file\n"
    "/win &lt;id&gt; · /loss &lt;id&gt; · /be &lt;id&gt; — record an outcome\n"
    "/closed &lt;price&gt; — close at your exact exit price (books real P/L)\n"
    "/skip &lt;id&gt; — cancel a signal you didn't take (frees the engine)\n"
    "/note &lt;text&gt; — note on the last signal\n"
    "/balance &lt;amount&gt; — set/sync account balance\n"
    "/risk &lt;pct&gt; — set base risk %% per trade\n"
    "/pause · /resume — stop / start pushing signals\n"
    "/news — upcoming high-impact events · /news update|on|off\n"
    "/check — force an engine evaluation now\n"
    "/help — this message"
)
