"""Reference baselines (not candidates): one-line rules and per-key robust z maximum.

Every baseline returns a continuous score (larger = more anomalous) so it goes through the same threshold/budget
search as models, plus the rule's own fixed alert (score > 1 means the rule fires).
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Mapping

import numpy as np
import pandas as pd

from . import _paths

_paths.ensure()
import trend_aggregation as ta  # noqa: E402

RULE_QUANTILE = 0.99


@dataclass
class RowRule:
    """elapsed_ms > training p99 of its adapter_type."""
    p99: dict[str, float]

    @classmethod
    def fit(cls, adapters: pd.Series, elapsed: pd.Series, quantile: float = RULE_QUANTILE) -> "RowRule":
        frame = pd.DataFrame({"a": adapters.astype("object"), "e": elapsed}).dropna()
        return cls(frame.groupby("a")["e"].quantile(quantile).to_dict())

    def score(self, adapters: pd.Series, elapsed: pd.Series) -> np.ndarray:
        reference = adapters.astype("object").map(self.p99).astype("float64").to_numpy()
        values = elapsed.to_numpy(dtype="float64")
        with np.errstate(divide="ignore", invalid="ignore"):
            score = values / np.where(reference > 0, reference, np.nan)
        return np.nan_to_num(score, nan=0.0)


@dataclass
class WindowRules:
    """Three rules on window ticks: (i) arrivals_w == 0 and key expectedCountW >= 5, (ii) arrivals_w > training p99,
    (iii) elapsed_p95_w > training p99 (per key, from training ticks)."""
    p99: dict[tuple[str, str], dict[str, float]]
    expected: dict[tuple[str, str], float]

    @classmethod
    def fit(cls, train_ticks: pd.DataFrame, reference_table: Mapping[str, Mapping], quantile: float = RULE_QUANTILE) -> "WindowRules":
        ready = train_ticks[train_ticks["not_ready"].isna()]
        p99 = {}
        for key, group in ready.groupby(["adapter", "process"]):
            p99[key] = {name: float(np.nanquantile(group[name].to_numpy(dtype="float64"), quantile))
                        if group[name].notna().any() else np.nan for name in ("arrivals_w", "elapsed_p95_w")}
        expected = {}
        for entry in reference_table.values():
            if entry.get("expectedCountW") is not None:
                expected[(entry["adapterType"], entry["processId"])] = float(entry["expectedCountW"])
        return cls(p99, expected)

    def scores(self, ticks: pd.DataFrame) -> pd.DataFrame:
        keys = list(zip(ticks["adapter"], ticks["process"]))
        expected = np.array([self.expected.get(k, np.nan) for k in keys])
        p_arr = np.array([self.p99.get(k, {}).get("arrivals_w", np.nan) for k in keys])
        p_el = np.array([self.p99.get(k, {}).get("elapsed_p95_w", np.nan) for k in keys])
        arrivals = ticks["arrivals_w"].to_numpy(dtype="float64")
        elapsed = ticks["elapsed_p95_w"].to_numpy(dtype="float64")
        zero = np.where((arrivals == 0) & (expected >= ta.MIN_TRAFFIC), 2.0, 0.0)
        with np.errstate(divide="ignore", invalid="ignore"):
            spike = np.nan_to_num(arrivals / np.where(p_arr > 0, p_arr, np.nan), nan=0.0)
            slow = np.nan_to_num(elapsed / np.where(p_el > 0, p_el, np.nan), nan=0.0)
        out = pd.DataFrame({"rule_zero": zero, "rule_spike": spike, "rule_slow": slow}, index=ticks.index)
        out["rule_any"] = out.max(axis=1)
        return out


def robust_z_max(ticks: pd.DataFrame) -> np.ndarray:
    """max |z| over the six window z values (server key normalization, already clipped to +-10)."""
    columns = [f"{name}_z" for name in ta.FEATURE_NAMES]
    return np.nan_to_num(np.abs(ticks[columns].to_numpy(dtype="float64")).max(axis=1), nan=0.0)
