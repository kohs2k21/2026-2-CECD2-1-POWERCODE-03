"""Where candidate models attach. No model is registered here yet (candidates are a user decision).

Contract for every candidate (row frame and window frame alike):
- `fit(X_train) -> model`: X_train = 2-D float array of normal units from the training segment only
  (row input A/B, window features, or (n, W, 4) sequences flattened or not — the adapter decides)
- `score(model, X) -> 1-D float array`: larger = more anomalous; must be finite
- thresholds are NOT chosen by the adapter: the harness picks them from tuning-segment scores (`metrics`)
- `settings`: the 3 setting candidates tried on tuning data; `seeded`: whether the seed changes the model
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable, Mapping

import numpy as np


@dataclass(frozen=True)
class ModelAdapter:
    name: str
    frame: str  # 'row' | 'window'
    fit: Callable[[np.ndarray, Mapping[str, Any], int], Any]  # (X_train, setting, seed) -> model
    score: Callable[[Any, np.ndarray], np.ndarray]
    settings: tuple[Mapping[str, Any], ...] = field(default_factory=tuple)
    seeded: bool = True


REGISTRY: dict[str, ModelAdapter] = {}


def register(adapter: ModelAdapter) -> None:
    if adapter.frame not in ("row", "window"):
        raise ValueError("invalid_frame")
    if adapter.name in REGISTRY:
        raise ValueError(f"duplicate_model:{adapter.name}")
    REGISTRY[adapter.name] = adapter


def checked_scores(adapter: ModelAdapter, model: Any, X: np.ndarray) -> np.ndarray:
    scores = np.asarray(adapter.score(model, X), dtype="float64")
    if scores.shape != (len(X),) or not np.isfinite(scores).all():
        raise ValueError(f"invalid_scores:{adapter.name}")
    return scores
