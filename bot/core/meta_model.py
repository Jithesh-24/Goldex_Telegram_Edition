"""
Meta-labeling model (López de Prado style) — secondary P(win) filter/sizer.

The strategies are the PRIMARY model (they pick direction/side). This SECONDARY
model looks at each fired signal's context (regime, session, time, volatility,
trend strength, recent momentum, reward:risk, setup, symbol) and predicts the
probability the trade wins. The bot then (a) skips signals below `min_pwin` and
(b) sizes conviction by P(win). This is what breaks the tighten/loosen loop:
the filter is LEARNED from trade outcomes, not hand-tuned.

Walk-forward validated (see bot/train_meta_model.py). Fails safe: if the model
file or sklearn is missing, `pwin()` returns None and the caller falls back to
flat sizing — the bot keeps trading.
"""
from __future__ import annotations
import os
import pickle
from typing import Optional

import numpy as np


class MetaModel:
    def __init__(self, path: str):
        with open(path, "rb") as f:
            d = pickle.load(f)
        self.clf = d["clf"]
        self.scaler = d["scaler"]
        self.columns = list(d["columns"])
        self.numeric = list(d["numeric"])
        self.min_pwin = float(d.get("min_pwin", 0.50))
        self.trained = d.get("trained", "")
        self.n = int(d.get("n", 0))

    @classmethod
    def load(cls, path: str, log=lambda m: None) -> Optional["MetaModel"]:
        try:
            if not os.path.exists(path):
                log(f"[META] no model at {path} — meta sizing OFF (flat fallback)")
                return None
            m = cls(path)
            log(f"[META] loaded model ({m.n} trades, {len(m.columns)} features, "
                f"min_pwin {m.min_pwin})")
            return m
        except Exception as e:
            log(f"[META] load failed ({e}) — meta sizing OFF (flat fallback)")
            return None

    def pwin(self, f: dict) -> float:
        """P(win) for a signal described by feature dict f. Feature parity with
        training: numeric columns by name + one-hot s_/r_/ses_/sym_ prefixes."""
        row = {c: 0.0 for c in self.columns}
        for k in self.numeric:
            try:
                row[k] = float(f.get(k, 0.0))
            except (TypeError, ValueError):
                row[k] = 0.0
        for pre, key in (("s_", "setup"), ("r_", "regime"),
                         ("ses_", "session"), ("sym_", "sym")):
            col = pre + str(f.get(key, ""))
            if col in row:
                row[col] = 1.0
        X = np.array([[row[c] for c in self.columns]], dtype=float)
        X = np.nan_to_num(X, nan=0.0, posinf=0.0, neginf=0.0)
        Xs = self.scaler.transform(X)
        return float(self.clf.predict_proba(Xs)[0, 1])

    @staticmethod
    def conviction_from_pwin(pw: float, lo: float = 0.5, hi: float = 2.5) -> float:
        """Map P(win) -> conviction multiplier. 0.50->0.6x, 0.55->1.0x, 0.60->1.4x,
        0.65->1.8x... clamped to [lo,hi]. Sizes capital by measured confidence."""
        return float(max(lo, min(hi, 0.6 + (pw - 0.50) * 8.0)))
