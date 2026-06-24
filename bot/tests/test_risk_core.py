"""Unit tests for the pure-logic risk/exit core (no MT5 needed)."""
import os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

import datetime as dt
from bot.core import clusters, regime_gate, edge_table
from bot.core.risk_engine import RiskEngine, RiskConfig, OpenRisk, config_from
from bot.core import position_manager as pm
from bot.core.position_manager import ManagedPosition


def approx(a, b, t=1e-6): return abs(a - b) <= t


def test_clusters():
    assert clusters.cluster_of("gold") == "metals"
    assert clusters.cluster_of("nas100") == clusters.cluster_of("dax") == "indices"
    assert clusters.cluster_of("usdjpy") == clusters.cluster_of("gbpjpy") == "fx_jpy"
    assert clusters.cluster_of("eurusd") == "fx_eurgbp"
    assert clusters.cluster_of("audusd") == "fx_commodity"
    assert clusters.cluster_of("zzz").startswith("misc:")
    assert clusters.cluster_cap_pct("indices") == 2.5
    assert clusters.cluster_cap_pct("indices", {"indices": 3.0}) == 3.0
    print("clusters OK")


def test_regime_gate():
    # trend setup: only with the trend
    assert regime_gate.allowed("bos_continuation", "TRENDING_UP", True)[0]
    assert not regime_gate.allowed("bos_continuation", "TRENDING_DOWN", True)[0]   # the USDJPY-today bug
    assert not regime_gate.allowed("bos_continuation", "RANGING", True)[0]
    # breakout blocked in plain range (today's asian_range losses)
    assert not regime_gate.allowed("asian_range_breakout", "RANGING", False)[0]
    assert regime_gate.allowed("asian_range_breakout", "TRENDING_DOWN", False)[0]
    # revert blocked in trend, ok in range
    assert not regime_gate.allowed("vwap_reversion", "TRENDING_UP", False)[0]
    assert regime_gate.allowed("vwap_reversion", "RANGING", False)[0]
    # session/unknown ungated
    assert regime_gate.allowed("london_open_momentum", "RANGING", True)[0]
    assert regime_gate.allowed("some_new_setup", "TRENDING_DOWN", True)[0]
    print("regime_gate OK")


def test_dd_scale():
    e = RiskEngine(RiskConfig())
    assert approx(e.dd_scale(100, 100)[0], 1.00)
    assert approx(e.dd_scale(98, 100)[0], 1.00)    # 2% dd
    assert approx(e.dd_scale(96, 100)[0], 0.75)    # 4%
    assert approx(e.dd_scale(94, 100)[0], 0.50)    # 6%
    assert approx(e.dd_scale(90, 100)[0], 0.25)    # 10%
    print("dd_scale OK")


def test_sizing_and_heat():
    e = RiskEngine(RiskConfig(base_risk_pct=1.5, portfolio_heat_pct=6.0))
    eq = 1000.0
    # clean slate: full base risk = 1.5%
    d = e.size(equity=eq, peak_equity=eq, cluster="indices", open_risks=[])
    assert d.ok and approx(d.target_risk_usd, 15.0, 0.01), d
    # drawdown halves it (6% dd -> 0.5x -> 0.75%)
    d2 = e.size(equity=940, peak_equity=1000, cluster="indices", open_risks=[])
    assert d2.ok and approx(d2.target_risk_usd, 940 * 0.0075, 0.01), d2
    # cluster cap: indices cap 2.5% = $25; one $20 open -> only $5 headroom
    d3 = e.size(equity=eq, peak_equity=eq, cluster="indices",
                open_risks=[OpenRisk("indices", 20.0)])
    assert d3.ok and approx(d3.target_risk_usd, 5.0, 0.01), d3
    # cluster full -> reject
    d4 = e.size(equity=eq, peak_equity=eq, cluster="indices",
                open_risks=[OpenRisk("indices", 25.0)])
    assert not d4.ok and "cluster" in d4.reason, d4
    # portfolio heat full (6% = $60) across clusters -> reject new metals trade
    d5 = e.size(equity=eq, peak_equity=eq, cluster="metals",
                open_risks=[OpenRisk("indices", 25), OpenRisk("fx_jpy", 20),
                            OpenRisk("fx_eurgbp", 20)])
    assert not d5.ok and "heat" in d5.reason, d5
    print("sizing/heat OK")


def test_cooldown():
    e = RiskEngine(RiskConfig(cooldown_losses=3, cooldown_minutes=360))
    now = dt.datetime(2026, 6, 23, 10, 0, 0)
    cb = e.cooldown
    for _ in range(2):
        cb.record("bos_continuation", "US100", won=False, now=now)
    assert not cb.blocked("bos_continuation", "US100", now=now)[0]      # 2 losses, ok
    cb.record("bos_continuation", "US100", won=False, now=now)          # 3rd loss
    assert cb.blocked("bos_continuation", "US100", now=now)[0]          # benched
    # a different combo is unaffected
    assert not cb.blocked("bos_continuation", "GOLD", now=now)[0]
    # re-arms after cooldown
    later = now + dt.timedelta(minutes=361)
    assert not cb.blocked("bos_continuation", "US100", now=later)[0]
    # a win resets the streak
    cb.record("bos_continuation", "US100", won=True, now=later)
    assert cb.streak[cb.key("bos_continuation", "US100")] == 0
    print("cooldown OK")


def test_emergency():
    e = RiskEngine(RiskConfig(emergency_daily_dd_pct=10.0, emergency_spread_mult=4.0))
    assert not e.emergency(equity=100, day_start_equity=100)[0]
    assert e.emergency(equity=89, day_start_equity=100)[0]              # 11% daily dd
    assert e.emergency(equity=100, day_start_equity=100, broker_ok=False)[0]
    assert e.emergency(equity=100, day_start_equity=100, exec_failure=True)[0]
    assert e.emergency(equity=100, day_start_equity=100, spread=0.5, spread_median=0.1)[0]
    assert not e.emergency(equity=100, day_start_equity=100, spread=0.2, spread_median=0.1)[0]
    print("emergency OK")


def test_trailing_math():
    # long, entry 100, risk 1.0 (SL 99), arm 1R, trail 0.75R
    p = ManagedPosition(ticket=1, symbol="X", direction="BUY", entry=100.0,
                        risk=1.0, cur_sl=99.0)
    assert pm.desired_sl(p, 100.5, arm_r=1.0, trail_r=0.75) is None       # +0.5R, not armed
    pm.update_excursion(p, 101.0)
    sl = pm.desired_sl(p, 101.0, arm_r=1.0, trail_r=0.75)                 # +1R -> trail dominates BE: 101-0.75=100.25
    assert approx(sl, 100.25), sl
    p.cur_sl = sl; p.be_armed = True
    pm.update_excursion(p, 103.0)
    sl2 = pm.desired_sl(p, 103.0, arm_r=1.0, trail_r=0.75)                # peak 103 -> 102.25
    assert approx(sl2, 102.25), sl2
    p.cur_sl = sl2
    # ratchet-only: a pullback does not lower the stop
    pm.update_excursion(p, 102.5)
    assert pm.desired_sl(p, 102.5, arm_r=1.0, trail_r=0.75) is None
    assert approx(p.mfe_r, 3.0)
    # short mirror
    s = ManagedPosition(ticket=2, symbol="Y", direction="SELL", entry=100.0,
                        risk=1.0, cur_sl=101.0)
    pm.update_excursion(s, 99.0)
    assert approx(pm.desired_sl(s, 99.0, arm_r=1.0, trail_r=0.75), 99.75)  # trail dominates BE
    print("trailing math OK")


class _FakeEx:
    def __init__(self): self.closed = []; self.sl_moves = []
    def close(self, ticket): self.closed.append(ticket); return True
    def modify_sl(self, ticket, sl, tp=None): self.sl_moves.append((ticket, sl)); return True


def test_giveback_exit():
    from bot.core.position_manager import PositionManager
    ex = _FakeEx()
    pm_ = PositionManager(ex, arm_r=1.0, trail_r=0.75, gb_arm_r=0.6, gb_frac=0.40,
                          reversal_exit_on=False)
    p = ManagedPosition(ticket=7, symbol="X", direction="BUY", entry=100.0,
                        risk=1.0, cur_sl=99.0)
    # run to +0.7R peak (arms give-back since >=0.6R)
    pm_.manage(p, price=100.7, digits=2)
    assert approx(p.mfe_r, 0.7, 1e-6) and not ex.closed
    # small pullback to +0.5R: 0.5 > 0.7*0.6=0.42 -> NOT yet a give-back
    pm_.manage(p, price=100.5, digits=2)
    assert not ex.closed
    # deeper pullback to +0.3R: 0.3 <= 0.42 -> give-back exit fires
    act = pm_.manage(p, price=100.3, digits=2)
    assert ex.closed == [7] and act.startswith("EXIT:giveback")
    print("giveback exit OK")


def test_broker_be_lock():
    # the US100 case: peaks ~0.94R (>=0.6R arm) -> broker SL must move to BE so an
    # outage can't turn it into a loss. (be_buffer 0 for an exact-BE assertion.)
    from bot.core.position_manager import PositionManager
    ex = _FakeEx()
    pm_ = PositionManager(ex, arm_r=1.0, trail_r=0.75, gb_arm_r=0.6, gb_frac=0.40,
                          be_buffer_frac=0.0, reversal_exit_on=False)
    p = ManagedPosition(ticket=9, symbol="US100", direction="SELL", entry=29438.0,
                        risk=80.0, cur_sl=29518.0)
    # SELL up to +0.94R, NOT a give-back retrace yet -> broker SL must jump to BE
    pm_.manage(p, price=29438.0 - 0.94 * 80.0, digits=2)
    assert p.lock_armed and approx(p.cur_sl, 29438.0, 1e-6), (p.lock_armed, p.cur_sl)
    assert ex.sl_moves and ex.sl_moves[-1] == (9, 29438.0)
    print("broker BE-lock OK")


def test_reversal_exit():
    p = ManagedPosition(ticket=1, symbol="X", direction="BUY", entry=100, risk=1)
    assert pm.reversal_exit(p, "TRENDING_DOWN")[0]
    assert not pm.reversal_exit(p, "TRENDING_UP")[0]
    assert not pm.reversal_exit(p, "RANGING")[0]
    print("reversal_exit OK")


def test_edge_table():
    # proven buckets press; unproven skip (default 0) or base (default 1)
    assert edge_table.conviction("trend_pullback", "TRENDING_UP") == 3.0
    assert edge_table.conviction("fair_value_gap", "TRENDING_UP") == 2.0
    assert edge_table.conviction("bos_continuation", "TRENDING_DOWN") == 1.0
    # case-insensitive regime
    assert edge_table.conviction("bos_continuation", "trending_up") == 3.0
    # unproven bucket: 0 in edge_only, 1 if default given
    assert edge_table.conviction("ny_reversal", "RANGING") == 0.0
    assert edge_table.conviction("ny_reversal", "RANGING", default=1.0) == 1.0
    assert edge_table.conviction("totally_new_setup", "TRENDING_UP") == 0.0
    assert edge_table.is_proven("trend_pullback", "RANGING")
    assert not edge_table.is_proven("ny_reversal", "RANGING")
    s = edge_table.summary()
    assert s["buckets"] == 30 and s["press_3x"] >= 15
    print("edge_table OK")


def test_config_from():
    rc = config_from({"base_risk_pct": 2.0, "portfolio_heat_pct": 7,
                      "cluster_caps": {"indices": 3.0},
                      "dd_ladder": [[0, 1.0], [4, 0.5]]})
    assert rc.base_risk_pct == 2.0 and rc.portfolio_heat_pct == 7.0
    assert rc.cluster_caps["indices"] == 3.0
    assert rc.dd_ladder == ((0.0, 1.0), (4.0, 0.5))
    print("config_from OK")


if __name__ == "__main__":
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
    print("\nALL PURE-LOGIC TESTS PASSED")
