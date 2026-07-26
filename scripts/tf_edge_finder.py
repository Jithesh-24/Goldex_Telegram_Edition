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
    "metals": {"spread": 0.30, "slippage": 0.02},
    "indices": {"spread": 1.2, "slippage": 0.05},
    "fx_eurgbp": {"spread": 0.00012, "slippage": 0.00001},
    "fx_jpy": {"spread": 0.012, "slippage": 0.001},
    "fx_commodity": {"spread": 0.00015, "slippage": 0.00001},
}

TFS = [
    ("M5",  None,     96),   # native
    ("M15", "15min",  64),
    ("H1",  "1h",     24),
    ("H4",  "4h",     12),
]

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
        
    results = []
    
    # We will generate a markdown report
    report_lines = []
    report_lines.append("# Goldex Bot Multi-Timeframe Walk-Forward Edge Analysis")
    report_lines.append(f"Generated at: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
    report_lines.append("\nThis report runs walk-forward testing (50% in-sample/50% out-of-sample split) on all 12 symbols across timeframes M5, M15, H1, H4.")
    report_lines.append("\n## Robustness Criteria:")
    report_lines.append("- Expectancy in both halves must be > 0.02R (to ensure a statistical edge after cost)")
    report_lines.append("- Trade count per half must be >= 8")
    
    for key, sym in SYMBOLS.items():
        cl = CLUSTERS[key]
        costs = CLUSTER_COSTS[cl]
        file_name = f"{_safe_name(sym)}_m5_clean.parquet"
        file_path = os.path.join(ENGINE, "datasets", file_name)
        
        if not os.path.exists(file_path):
            print(f"Skipping {key} (no clean parquet found at {file_path})")
            continue
            
        print(f"\nProcessing {key} ({sym}) multi-timeframe...")
        base = pd.read_parquet(file_path)
        
        for tf_label, rule, hold in TFS:
            # Resample
            raw = base if rule is None else fdata.resample(base, rule)
            if len(raw) < 500:
                continue
                
            # Build features
            feat = features.build(raw)
            idx = feat.index
            mid = idx[len(idx) // 2]
            days = feat["date"].nunique()
            
            reg = get_registry()
            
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
                                         max_hold_bars=hold)
                if tr.empty:
                    continue
                    
                full = metrics.compute(tr)
                h1 = metrics.compute(tr[tr["entry_time"] < mid])
                h2 = metrics.compute(tr[tr["entry_time"] >= mid])
                
                is_robust = (h1["trade_count"] >= 8 and h2["trade_count"] >= 8 
                             and _expr(h1) > 0.02 and _expr(h2) > 0.02)
                             
                results.append({
                    "symbol": key,
                    "tf": tf_label,
                    "setup": name,
                    "n": full["trade_count"],
                    "win": full["win_rate"],
                    "expR": _expr(full),
                    "pf": full["profit_factor"],
                    "h1_exp": _expr(h1),
                    "h2_exp": _expr(h2),
                    "is_robust": is_robust
                })

    # Overall Summary of Robust Edges
    report_lines.append("\n## == DETECTED ROBUST EDGES (All timeframes) ==")
    report_lines.append("\n| Symbol | Timeframe | Setup Name | Total Trades | Win% | Full Exp (R) | H1 Exp (R) | H2 Exp (R) | PF |")
    report_lines.append("|---|---|---|---|---|---|---|---|")
    
    robust_only = [r for r in results if r["is_robust"]]
    robust_only.sort(key=lambda x: x["expR"], reverse=True)
    
    for r in robust_only:
        report_lines.append(f"| {r['symbol'].upper()} | {r['tf']} | {r['setup']} | {r['n']} | {r['win']*100:.0f}% | {r['expR']:+.3f} | {r['h1_exp']:+.3f} | {r['h2_exp']:+.3f} | {r['pf']:.2f} |")
        
    if not robust_only:
        report_lines.append("| - | - | No robust edges found on any timeframe. | - | - | - | - | - | - |")

    # Grouped by Symbol for configuration guidance
    report_lines.append("\n## == SYMBOL CONFIGURATION GUIDANCE ==")
    for key in SYMBOLS.keys():
        sym_robust = [r for r in robust_only if r["symbol"] == key]
        report_lines.append(f"\n### {key.upper()}")
        if not sym_robust:
            report_lines.append("*No robust walk-forward edges found on M5/M15/H1/H4 under retail costs.*")
            continue
        report_lines.append("\n| Timeframe | Setup Name | Total Trades | Win% | Full Exp (R) | H1 Exp (R) | H2 Exp (R) | PF |")
        report_lines.append("|---|---|---|---|---|---|---|---|")
        for r in sym_robust:
            report_lines.append(f"| {r['tf']} | {r['setup']} | {r['n']} | {r['win']*100:.0f}% | {r['expR']:+.3f} | {r['h1_exp']:+.3f} | {r['h2_exp']:+.3f} | {r['pf']:.2f} |")

    # Save artifact
    artifact_dir = os.path.join(os.path.expanduser("~"), ".gemini", "antigravity", "brain", "4f9dd76b-8b54-4bde-bb37-7c6fd90b7919")
    if os.path.exists(artifact_dir):
        out_path = os.path.join(artifact_dir, "multi_tf_walkforward_results.md")
        with open(out_path, "w", encoding="utf-8") as f:
            f.write("\n".join(report_lines))
        print(f"\nSaved multi-timeframe results report to {out_path}!")
    else:
        print(f"\nSaved locally. Artifact dir not found: {artifact_dir}")
        print("\n" + "\n".join(report_lines))

if __name__ == "__main__":
    main()
