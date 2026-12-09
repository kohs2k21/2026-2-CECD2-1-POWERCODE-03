"""Main-evaluation scoring split in two steps so thresholds never see the evaluation segment.

1. `fit_thresholds(tune_units, ...)`: thresholds from TUNING-segment scores only — the main rule (grouped budget per day
   plus the non-injected alert share cap, `metrics.threshold_for_budget`) and the fixed alert rate
   (`metrics.threshold_at_rate`)
2. `score_eval(eval_units, thresholds, events, ...)`: the fixed thresholds applied to EVALUATION scores — recall,
   observed non-injected alert share, grouped non-injected alerts per day, event recall; nothing is re-fitted

units: adapter, process, tick, score, injected[, excluded]. Exclusion masks follow `metrics`.
"""
from __future__ import annotations

from typing import Mapping, Sequence

import numpy as np
import pandas as pd

from . import metrics


def fit_thresholds(tune_units: pd.DataFrame, *, per_day: float, days: float, max_alert_share: float | None = 0.01,
                   rate: float = 0.01, gap_minutes: int = 10, exclude: Sequence[bool] | None = None) -> dict:
    budget = metrics.threshold_for_budget(tune_units, per_day=per_day, days=days, max_alert_share=max_alert_share,
                                          gap_minutes=gap_minutes, exclude=exclude)
    excluded = metrics._unit_exclusion(tune_units, exclude)
    normal = ~tune_units["injected"].to_numpy(dtype=bool) & ~excluded
    return {"budget": budget["threshold"], "rate": metrics.threshold_at_rate(tune_units["score"].to_numpy()[normal], rate),
            "fit": {"segment": "tune", "budget": budget, "rate": rate, "days": days}}


def events_touching(events: pd.DataFrame, excluded_units: pd.DataFrame, lookback: int = 30) -> int:
    """Events whose scoring interval [start + 1, end + W] holds at least one excluded tick of the same key."""
    if not len(events) or not len(excluded_units):
        return 0
    by_key = {key: np.sort(group["tick"].to_numpy(dtype=np.int64))
              for key, group in excluded_units.groupby(["adapter", "process"])}
    count = 0
    for adapter, process, start, end in zip(events["adapter"], events["process"], events["start_tick"], events["end_tick"]):
        ticks = by_key.get((adapter, process))
        if ticks is None:
            continue
        position = np.searchsorted(ticks, int(start) + 1)
        count += bool(position < len(ticks) and ticks[position] <= int(end) + lookback)
    return int(count)


def score_eval(eval_units: pd.DataFrame, thresholds: Mapping, events: pd.DataFrame | None = None, *, days: float,
               lookback: int = 30, exclude: Sequence[bool] | None = None) -> dict:
    """events: event_id, adapter, process, start_tick, end_tick[, type, level] (optional)."""
    excluded = metrics._unit_exclusion(eval_units, exclude)
    kept = eval_units[~excluded]
    labels = kept["injected"].to_numpy(dtype=bool)
    scores = kept["score"].to_numpy(dtype="float64")
    out = {"units": int(len(kept)), "excludedUnits": int(excluded.sum()),
           "prAuc": metrics.pr_auc(labels.astype(int), scores),
           "eventsTouchingExcluded": events_touching(events, eval_units[excluded], lookback) if events is not None else None}
    for name in ("budget", "rate"):
        threshold = float(thresholds[name])
        alerting = scores >= threshold
        result = {"threshold": threshold,
                  "recall": metrics.recall_at_threshold(labels.astype(int), scores, threshold),
                  "alertShareNonInjected": float(alerting[~labels].mean()) if (~labels).any() else None,
                  "episodesPerDay": metrics.count_non_injected_episodes(kept, threshold) / days if days else None,
                  **metrics.excluded_alerts(eval_units, threshold, excluded)}
        if events is not None and len(events):
            scored = metrics.event_recall(events, metrics.alerts_at(eval_units, threshold), lookback)
            result["eventRecall"] = float(scored["detected"].mean())
            group = [c for c in ("type", "level") if c in scored]
            if group:
                result["eventRecallBy"] = metrics.summarize_events(scored, group).to_dict("records")
        out[name] = result
    return out
