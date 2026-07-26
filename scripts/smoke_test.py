"""
Offline end-to-end smoke test (no MT5, no Telegram). Validates that:
  * the engine bridge produces the validated signals on historical data,
  * the live single-bar path matches,
  * lot sizing + governor + ladder reference compute,
  * the journal logs, exports CSV, and the formatter renders.

Run from Goldex_Telegram_Edition/ :   python -m bot.smoke_test
"""
from __future__ import annotations
import os

import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import os
import pandas as pd

from bot.core.engine_bridge import EngineBridge, build_config, _PHASE2
from bot.core import risk, formatter
from bot.core.settings import load_config, State
from bot.core.journal import Journal

import sys
sys.path.insert(0, _PHASE2)
from signal_engine.features import prepare              # noqa: E402
from signal_engine.signal_engine import generate_signals  # noqa: E402

CSV = os.path.normpath(os.path.join(
    os.path.dirname(__file__), "..", "..", "Goldex_Bot", "data", "xauusd_m5.csv"))


def load_df(n_tail: int = 8000) -> pd.DataFrame:
    df = pd.read_csv(CSV)
    df["Datetime"] = pd.to_datetime(df["Datetime"], utc=True).dt.tz_localize(None)
    df = df.rename(columns=str.lower).rename(columns={"datetime": "time"})
    df = df.set_index("time").sort_index()
    return df[["open", "high", "low", "close", "volume"]].tail(n_tail)


def main():
    print(f"[1] loading {CSV}")
    df = load_df()
    print(f"    {len(df):,} bars  {df.index.min()} -> {df.index.max()}")

    cfg_engine = build_config(min_confidence=50)
    eng = EngineBridge(cfg_engine)

    print("[2] batch signals over the tail (validated engine)…")
    feat, ranges = prepare(df, cfg_engine)
    sigs = generate_signals(feat, ranges, cfg_engine, apply_filters=True)
    print(f"    {len(sigs)} signals generated; sample:")
    for s in sigs[-3:]:
        print(f"      {s.timestamp}  {s.direction.value}  entry {s.entry} "
              f"SL {s.stop_loss} TP {s.take_profit}  conf {s.confidence}")
    assert sigs, "expected at least one historical signal"

    print("[3] live single-bar path parity on the last signal bar…")
    last = sigs[-1]
    i = last.meta["i"]
    sub = df.iloc[: i + 1]                       # bars up to & including that bar
    live_sig, reject = eng.evaluate_latest(sub, spread_usd=0.25, already_fired=False)
    assert live_sig is not None, f"live path rejected: {reject}"
    assert abs(live_sig.entry - last.entry) < 1e-6, "live/batch entry mismatch"
    print(f"    live signal matches batch: {live_sig.direction.value} @ {live_sig.entry}")

    print("[4] lot sizing + governor + ladder…")
    cfg = load_config()
    st = State(balance=250.0, starting_balance=250.0)
    plan = risk.plan_lot(entry=live_sig.entry, stop_loss=live_sig.stop_loss,
                         take_profit=live_sig.take_profit, reward_risk=live_sig.reward_risk,
                         state=st, cfg=cfg, contract_size=100.0)
    print(f"    lot {plan.lot}  risk ${plan.dollar_risk}  reward ${plan.dollar_reward} "
          f"({plan.sl_pips:.0f}/{plan.tp_pips:.0f} pips)  [{plan.note}]")
    assert plan.lot > 0
    # de-risk check — use a larger account so the lot can scale above the 0.01 floor
    big0 = State(balance=5000.0, consecutive_losses=0)
    big3 = State(balance=5000.0, consecutive_losses=3)
    p0 = risk.plan_lot(entry=live_sig.entry, stop_loss=live_sig.stop_loss,
                       take_profit=live_sig.take_profit, reward_risk=live_sig.reward_risk,
                       state=big0, cfg=cfg, contract_size=100.0)
    p3 = risk.plan_lot(entry=live_sig.entry, stop_loss=live_sig.stop_loss,
                       take_profit=live_sig.take_profit, reward_risk=live_sig.reward_risk,
                       state=big3, cfg=cfg, contract_size=100.0)
    print(f"    $5k: lot {p0.lot} @0 losses -> lot {p3.lot} @3 losses "
          f"(factor {p3.derisk_factor}) — de-risked")
    assert p3.lot < p0.lot
    lref = risk.ladder_reference(st.balance)
    print(f"    ladder: L{lref['level']}/{lref['total_levels']} nominal {lref['nominal_lot']}")
    can, why = risk.can_trade(st, cfg)
    print(f"    can_trade: {can} ({why})")

    print("[5] journal + CSV + formatter…")
    jr = Journal("smoke_journal.db")
    sid = jr.add_signal(bar_time=live_sig.timestamp, symbol=live_sig.symbol,
        direction=live_sig.direction.value, entry=live_sig.entry,
        stop_loss=live_sig.stop_loss, take_profit=live_sig.take_profit,
        sl_pips=plan.sl_pips, tp_pips=plan.tp_pips, reward_risk=live_sig.reward_risk,
        confidence=live_sig.confidence, regime=live_sig.regime, lot=plan.lot,
        dollar_risk=plan.dollar_risk, dollar_reward=plan.dollar_reward,
        ladder_level=lref["level"], balance_at=st.balance,
        reasoning=" | ".join(live_sig.reasoning))
    jr.set_outcome(sid, "WIN", live_sig.reward_risk, plan.dollar_reward)
    jr.add_note("smoke test note", sid)
    path = jr.export_csv()
    stats = jr.stats()
    print(f"    logged #{sid}, stats={stats}")
    print(f"    csv -> {path} ({os.path.getsize(path)} bytes)")
    card = formatter.signal_card(signal_id=sid, signal=live_sig, lot_plan=plan,
        ladder_ref=lref, balance=st.balance, trades_today=0, max_trades=6, spread_usd=0.25)
    assert "GOLDEX SIGNAL" in card
    print("    signal card renders")
    # cleanup smoke artifacts
    jr.close()
    os.remove(jr.path); os.remove(path)
    print("\nOK: SMOKE TEST PASSED — engine->sizing->journal->format pipeline is green.")


if __name__ == "__main__":
    main()
