"""Time-of-day robust z (stage 2 comparison rule, reference baseline — not a candidate, not the server rule).

Same as the server robust z (`trend_aggregation.normalize`: transform = log1p of arrivals_w / arrivals_5 /
elapsed_p95_w, z = (x - median) / max(1.4826 x MAD, MAD_FLOOR), clipped to [-10, 10], max |z| over the 6 window
features) except that the median and MAD are fitted per (key, KST hour of the tick) from the training ticks. A
(key, hour, feature) with fewer than MIN_BUCKET training values uses the key's one reference (the server's) instead.

Registered as `robust_z_hour` when this module is imported (the stage 2 runner `variation_run` imports it); the
default registry and earlier results are untouched.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

from . import _paths, models

_paths.ensure()
import trend_aggregation as ta  # noqa: E402

MIN_BUCKET = 20
KST_OFFSET_MINUTES = 9 * 60


def kst_hour(ticks: np.ndarray) -> np.ndarray:
    """UTC epoch minute -> KST hour of day."""
    return ((np.asarray(ticks, dtype=np.int64) + KST_OFFSET_MINUTES) // 60) % 24


def transformed(meta: pd.DataFrame) -> np.ndarray:
    out = np.empty((len(meta), len(ta.FEATURE_NAMES)))
    for i, name in enumerate(ta.FEATURE_NAMES):
        values = meta[name].to_numpy(dtype="float64")
        out[:, i] = np.log1p(values) if name in ta.LOG_FEATURES else values
    return out


@dataclass
class HourRobustZ:
    center: dict  # (adapter, process, hour) -> (6,) medians (NaN = use the key reference)
    spread: dict  # same keys -> (6,) MAD
    key_center: dict  # (adapter, process) -> (6,) server key medians (NaN when absent)
    key_spread: dict


def fit_hour_rule(train: models.Inputs, setting, seed, threads=1) -> HourRobustZ:
    meta = train.meta
    values = transformed(meta)
    frame = pd.DataFrame(values, columns=list(ta.FEATURE_NAMES))
    frame["adapter"], frame["process"] = meta["adapter"].to_numpy(), meta["process"].to_numpy()
    frame["hour"] = kst_hour(meta["tick"].to_numpy())
    center, spread = {}, {}
    for key, group in frame.groupby(["adapter", "process", "hour"], sort=False):
        block = group[list(ta.FEATURE_NAMES)].to_numpy()
        med, mad = np.full(len(ta.FEATURE_NAMES), np.nan), np.full(len(ta.FEATURE_NAMES), np.nan)
        for i in range(block.shape[1]):
            column = block[:, i][~np.isnan(block[:, i])]
            if len(column) >= MIN_BUCKET:
                med[i] = np.median(column)
                mad[i] = np.median(np.abs(column - med[i]))
        center[key], spread[key] = med, mad
    key_center, key_spread = {}, {}
    for entry in train.extra.get("referenceTable", {}).values():
        if entry.get("median") is None:
            continue
        k = (entry["adapterType"], entry["processId"])
        key_center[k] = np.array([np.nan if v is None else v for v in entry["median"]], dtype="float64")
        key_spread[k] = np.array([0.0 if v is None else v for v in entry["mad"]], dtype="float64")
    return HourRobustZ(center, spread, key_center, key_spread)


def score_hour_rule(model: HourRobustZ, units: models.Inputs) -> np.ndarray:
    meta = units.meta
    values = transformed(meta)
    hours = kst_hour(meta["tick"].to_numpy())
    n, f = values.shape
    center, spread = np.full((n, f), np.nan), np.zeros((n, f))
    blank = np.full(f, np.nan)
    for i, (a, p, h) in enumerate(zip(meta["adapter"].to_numpy(), meta["process"].to_numpy(), hours)):
        med, mad = model.center.get((a, p, h), blank), model.spread.get((a, p, h), blank)
        kmed, kmad = model.key_center.get((a, p), blank), model.key_spread.get((a, p), np.zeros(f))
        use_hour = ~np.isnan(med)
        center[i] = np.where(use_hour, med, kmed)
        spread[i] = np.where(use_hour, mad, kmad)
    floor = np.array([ta.MAD_FLOOR[name] for name in ta.FEATURE_NAMES])
    z = (values - center) / np.maximum(ta.MAD_SCALE * np.nan_to_num(spread, nan=0.0), floor)
    z = np.clip(np.nan_to_num(z, nan=0.0), -ta.Z_CLIP, ta.Z_CLIP)  # missing value or reference -> 0 (server rule)
    return np.abs(z).max(axis=1)


if "robust_z_hour" not in models.REGISTRY:
    models.register(models.ModelAdapter(
        "robust_z_hour", "window", "features", fit_hour_rule, score_hour_rule, seeded=False, baseline=True,
        note="max |z| of the 6 window features with median / MAD per (key, KST hour) from training ticks "
             f"(< {MIN_BUCKET} values -> the key's one reference)"))
