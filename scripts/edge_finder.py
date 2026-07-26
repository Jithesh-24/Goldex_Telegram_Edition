from __future__ import annotations
import os

import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import os
import sys
import numpy as np
import pandas as pd
from datetime import datetime

ENGINE = os.path.normpath(os.path.join(os.path.dirname(__file__), "..", "engine"))
sys.path.insert(0, ENGINE)

from framework import data as fdata, features, engine, metrics
from framework.registry import get_registry
import strategies  # registers all

SYMBOLS = {
    "gold": "GOLD.i#",
    "nas100": "US100Cash#",
    "sp500": "US500Cash#",
    "dow": "US30Cash#",
    "dax": "GER40Cash#",
    "usdjpy": "USDJPY#",
    "eurusd": "EURUSD#",
    "gbpusd": "GBPUSD#",
    "gbpjpy": "GBPJPY#",
    "eurjpy": "EURJPY#",
    "audusd": "AUDUSD#",
    "usdcad": "USDCAD#"
}

CLUSTERS = {
    "gold": "metals",
    "nas100": "indices",
    "sp500": "indices",
    "dow": "indices",
    "dax": "indices",
    "usdjpy": "fx_jpy",
    "eurusd": "fx_eurgbp",
    "gbpusd": "fx_eurgbp",
    "gbpjpy": "fx_jpy",
    "eurjpy": "fx_jpy",
    "audusd": "fx_commodity",
    "usdcad": "fx_commodity"
}

CLUSTER_COSTS = {
    "metals": {"spread": 0.30, "slippage": 0.02, "hold": 96},        # ~8 hours
    "indices": {"spread": 1.2, "slippage": 0.05, "hold": 96},
    "fx_eurgbp": {"spread": 0.00012, "slippage": 0.00001, "hold": 96},
    "fx_jpy": {"spread": 0.012, "slippage": 0.001, "hold": 96},
    "fx_commodity": {"spread": 0.00015, "slippage": 0.00001, "hold": 96},
}

def _safe_name(sym: str) -> str:
    return sym.replace("#", "").replace(".", "_").replace("/", "_")

def _expr(m):
    v = m["expectancy_R"]
    return v if v == v else 0.0

def main():
    try:
        sys.stdout.reconfigure(encoding='utf-8')
    except Exception:
        pass
    args = sys.argv[1:]
    target_syms = SYMBOLS.keys()
    if args:
        target_syms = [a for a in args if a in SYMBOLS]
        if not target_syms:
            print(f"Usage: python -m bot.edge_finder [symbol1 symbol2 ...]")
            print(f"Available symbols: {list(SYMBOLS.keys())}")
            return

    results = []
    
    # We will generate a markdown report
    report_lines = []
    report_lines.append("# Goldex Bot Multi-Pair Walk-Forward Edge Analysis")
    report_lines.append(f"Generated at: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
    report_lines.append("\nThis report runs walk-forward testing (50% in-sample/50% out-of-sample split) on all 12 symbols using retail-broker spreads & slippage costs.")
    report_lines.append("\n## Robustness Criteria:")
    report_lines.append("- Expectancy in both halves must be > 0.0R")
    report_lines.append("- Trade count per half must be >= 8")
    
    for key in target_syms:
        sym = SYMBOLS[key]
        cl = CLUSTERS[key]
        costs = CLUSTER_COSTS[cl]
        file_name = f"{_safe_name(sym)}_m5_clean.parquet"
        file_path = os.path.join(ENGINE, "datasets", file_name)
        
        if not os.path.exists(file_path):
            print(f"Skipping {key} (no clean parquet found at {file_path})")
            continue
            
        print(f"\nProcessing {key} ({sym})...")
        df = pd.read_parquet(file_path)
        
        # Build features
        feat = features.build(df)
        idx = feat.index
        mid = idx[len(idx) // 2]
        days = feat["date"].nunique()
        
        reg = get_registry()
        symbol_robust_setups = []
        
        for name in sorted(reg):
            s = reg[name]()
            sigs = list(s.generate(feat))
            for sg in sigs:
                sg._strategy = name
                sg.meta = dict(sg.meta or {}, strategy=name)
                
            if not sigs:
                continue
                
            tr = engine.run_backtest(feat, sigs, allow_overlap=False,
                                     spread=costs["spread"], slippage=costs["slippage"],
                                     max_hold_bars=costs["hold"])
            if tr.empty:
                continue
                
            full = metrics.compute(tr)
            h1 = metrics.compute(tr[tr["entry_time"] < mid])
            h2 = metrics.compute(tr[tr["entry_time"] >= mid])
            
            # Check robustness on M5
            is_robust = (h1["trade_count"] >= 8 and h2["trade_count"] >= 8 
                         and _expr(h1) > 0.01 and _expr(h2) > 0.01)
                         
            symbol_robust_setups.append({
                "setup": name,
                "n": full["trade_count"],
                "win": full["win_rate"],
                "expR": _expr(full),
                "pf": full["profit_factor"],
                "h1_exp": _expr(h1),
                "h2_exp": _expr(h2),
                "is_robust": is_robust
            })
            
        # Sort by robustness and expectancy
        symbol_robust_setups.sort(key=lambda x: (x["is_robust"], x["expR"]), reverse=True)
        
        # Add to main results
        for rs in symbol_robust_setups:
            rs["symbol"] = key
            results.append(rs)
            
        # Write report section for this symbol
        report_lines.append(f"\n### {key.upper()} ({sym})")
        report_lines.append(f"- **Data Range**: {df.index.min()} -> {df.index.max()} ({days} trading days)")
        report_lines.append(f"- **Simulated Costs**: Spread={costs['spread']}, Slippage={costs['slippage']}, MaxHold={costs['hold']} bars")
        report_lines.append("\n| Setup Name | Total Trades | Win% | Full Exp (R) | H1 Exp (R) | H2 Exp (R) | PF | Status |")
        report_lines.append("|---|---|---|---|---|---|---|---|")
        
        for rs in symbol_robust_setups[:8]:  # Show top 8 setups
            status = "🟢 ROBUST" if rs["is_robust"] else ("🟡 POSITIVE" if rs["expR"] > 0 else "🔴 NEGATIVE")
            report_lines.append(f"| {rs['setup']} | {rs['n']} | {rs['win']*100:.0f}% | {rs['expR']:+.3f} | {rs['h1_exp']:+.3f} | {rs['h2_exp']:+.3f} | {rs['pf']:.2f} | {status} |")

    # Overall Summary
    report_lines.append("\n## == OVERALL PORTFOLIO ROBUST EDGES ==")
    report_lines.append("\n| Symbol | Setup Name | Total Trades | Win% | Full Exp (R) | H1 Exp (R) | H2 Exp (R) | PF |")
    report_lines.append("|---|---|---|---|---|---|---|---|")
    
    robust_only = [r for r in results if r["is_robust"]]
    robust_only.sort(key=lambda x: x["expR"], reverse=True)
    
    for r in robust_only:
        report_lines.append(f"| {r['symbol'].upper()} | {r['setup']} | {r['n']} | {r['win']*100:.0f}% | {r['expR']:+.3f} | {r['h1_exp']:+.3f} | {r['h2_exp']:+.3f} | {r['pf']:.2f} |")
        
    if not robust_only:
        report_lines.append("| - | No robust edges found on M5 timeframe. | - | - | - | - | - | - |")
        report_lines.append("\n> [!WARNING]\n> No M5 setups met the strict walk-forward robustness criteria (expectancy > 0.0R in both halves). Sizing conviction should be carefully controlled using the Meta-Model or conservative multipliers.")

    # Save artifact
    artifact_dir = os.path.join(os.path.expanduser("~"), ".gemini", "antigravity", "brain", "4f9dd76b-8b54-4bde-bb37-7c6fd90b7919")
    if os.path.exists(artifact_dir):
        out_path = os.path.join(artifact_dir, "backtest_walkforward_results.md")
        with open(out_path, "w", encoding="utf-8") as f:
            f.write("\n".join(report_lines))
        print(f"\nSaved walk-forward results report to {out_path}!")
    else:
        print(f"\nSaved locally. Artifact dir not found: {artifact_dir}")
        print("\n" + "\n".join(report_lines))

if __name__ == "__main__":
    main()
