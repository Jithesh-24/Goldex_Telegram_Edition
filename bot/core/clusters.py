"""
Correlation clusters (Layer 2 of the risk engine).

Instruments inside one cluster move together, so the bot must not stack full-size
bets across them — four index shorts are one beta short wearing four hats. The
risk engine caps OPEN RISK per cluster (not a position count), which is the single
most effective anti-spiral lever measured on the live logs (a correlated basket
turned a green day red; capping it flipped it back).

Keyed by LOGICAL instrument (the roster key), resolved before broker-symbol
mapping, so the same map works on any broker's naming.
"""
from __future__ import annotations

# logical instrument -> cluster id
CLUSTER_OF = {
    "gold": "metals", "silver": "metals", "xauusd": "metals", "xagusd": "metals",
    "nas100": "indices", "dow": "indices", "sp500": "indices", "dax": "indices",
    "ftse100": "indices", "nikkei": "indices",
    # FX sub-blocs: yen crosses move together; EUR/GBP move together; commodity
    # dollars (AUD/CAD/NZD) move together. Treating "all USD pairs" as one bloc is
    # too coarse — these sub-blocs are the real correlation groups.
    "usdjpy": "fx_jpy", "eurjpy": "fx_jpy", "gbpjpy": "fx_jpy", "audjpy": "fx_jpy",
    "eurusd": "fx_eurgbp", "gbpusd": "fx_eurgbp", "eurgbp": "fx_eurgbp",
    "audusd": "fx_commodity", "usdcad": "fx_commodity", "nzdusd": "fx_commodity",
}

# per-cluster cap on OPEN risk as % of equity (Layer 2). Tunable from the live week.
DEFAULT_CLUSTER_CAP_PCT = {
    "metals": 2.0,
    "indices": 2.5,
    "fx_jpy": 2.0,
    "fx_eurgbp": 2.0,
    "fx_commodity": 2.0,
}
_FALLBACK_CAP_PCT = 2.0


def cluster_of(logical_key: str) -> str:
    """Cluster id for a roster key. Unknown keys get their own singleton cluster
    (so a new instrument is never silently lumped with an unrelated one)."""
    k = str(logical_key).strip().lower()
    for suffix in ["_m5", "_m15", "_m30", "_h1", "_h4"]:
        if k.endswith(suffix):
            k = k[:-len(suffix)]
            break
    return CLUSTER_OF.get(k, f"misc:{k}")


def cluster_cap_pct(cluster: str, overrides: dict | None = None) -> float:
    caps = dict(DEFAULT_CLUSTER_CAP_PCT)
    if overrides:
        caps.update({k: float(v) for k, v in overrides.items()})
    return float(caps.get(cluster, _FALLBACK_CAP_PCT))
