"""Scoring: PR-AUC, recall at a fixed alert rate, F1, alert budgets on grouped alerts, event recall and delay.

Score convention: larger = more anomalous; alert when score >= threshold (server convention).
Grouped alerts use the server interval function (`windows.group_alerts` -> `trend_aggregation.group_intervals`).
"Non-injected alerts" = alerts on units without an injected label (there is no confirmed-normal label).

Exclusion mask (`exclude`): units that are neither clean normal nor an injected event — e.g. windows holding a real
non-S row (`windows.failure_window_flag`) or out-of-scope labels of external data — are left out of PR-AUC, alert rates,
threshold search and the non-injected alert count. For unit tables the mask may also come as a boolean `excluded`
column. Event recall still sees every alert. `excluded_alerts` reports how many excluded units alert.
"""
from __future__ import annotations

from typing import Iterable, Mapping, Sequence

import numpy as np
import pandas as pd
from sklearn.metrics import average_precision_score

from . import windows


def _kept(length: int, exclude) -> np.ndarray:
    return np.ones(length, dtype=bool) if exclude is None else ~np.asarray(exclude, dtype=bool)


def _unit_exclusion(units: pd.DataFrame, exclude=None) -> np.ndarray:
    if exclude is not None:
        return np.asarray(exclude, dtype=bool)
    if "excluded" in units:
        return units["excluded"].to_numpy(dtype=bool)
    return np.zeros(len(units), dtype=bool)


def pr_auc(labels: Sequence[int], scores: Sequence[float], exclude: Sequence[bool] | None = None) -> float | None:
    keep = _kept(len(labels), exclude)
    labels = np.asarray(labels, dtype=int)[keep]
    scores = np.asarray(scores, dtype="float64")[keep]
    if labels.min(initial=0) == labels.max(initial=0):
        return None
    return float(average_precision_score(labels, np.asarray(scores, dtype="float64")))


def threshold_at_rate(normal_scores: Sequence[float], rate: float) -> float:
    """Smallest score threshold whose alert share on non-injected units is <= rate."""
    values = np.sort(np.asarray(normal_scores, dtype="float64"))
    if not len(values):
        return float("inf")
    allowed = int(np.floor(rate * len(values)))
    if allowed <= 0:
        return float(np.nextafter(values[-1], np.inf))
    candidate = values[len(values) - allowed]
    # ties: everything >= candidate alerts; move up until the share fits
    while (values >= candidate).sum() > allowed:
        higher = values[values > candidate]
        if not len(higher):
            return float(np.nextafter(candidate, np.inf))
        candidate = higher[0]
    return float(candidate)


def recall_at_threshold(labels: Sequence[int], scores: Sequence[float], threshold: float) -> float | None:
    labels, scores = np.asarray(labels, dtype=int), np.asarray(scores, dtype="float64")
    positives = labels == 1
    return float((scores[positives] >= threshold).mean()) if positives.any() else None


def recall_at_rate(labels: Sequence[int], scores: Sequence[float], rate: float = 0.01,
                   exclude: Sequence[bool] | None = None) -> dict:
    keep = _kept(len(labels), exclude)
    labels, scores = np.asarray(labels, dtype=int)[keep], np.asarray(scores, dtype="float64")[keep]
    threshold = threshold_at_rate(scores[labels == 0], rate)
    return {"rate": rate, "threshold": threshold, "recall": recall_at_threshold(labels, scores, threshold),
            "observedRate": float((scores[labels == 0] >= threshold).mean()) if (labels == 0).any() else None}


def f1_at_threshold(labels: Sequence[int], scores: Sequence[float], threshold: float,
                    exclude: Sequence[bool] | None = None) -> dict:
    keep = _kept(len(labels), exclude)
    labels, predicted = np.asarray(labels, dtype=int)[keep], np.asarray(scores, dtype="float64")[keep] >= threshold
    tp = int((predicted & (labels == 1)).sum())
    fp = int((predicted & (labels == 0)).sum())
    fn = int((~predicted & (labels == 1)).sum())
    precision = tp / (tp + fp) if tp + fp else None
    recall = tp / (tp + fn) if tp + fn else None
    f1 = 2 * precision * recall / (precision + recall) if precision and recall else 0.0
    return {"tp": tp, "fp": fp, "fn": fn, "precision": precision, "recall": recall, "f1": f1}


# ---------- grouped alerts and budgets ----------

def at_or_above(scores, threshold: float) -> np.ndarray:
    """score >= threshold compared in float64. Scores are float32 values, but the "nothing alerts" threshold is the next
    float64 above the top score (not a float32 value): a float32 comparison would round it down onto the top score."""
    return np.asarray(scores, dtype="float64") >= float(threshold)


def alerts_at(units: pd.DataFrame, threshold: float) -> pd.DataFrame:
    """units: columns adapter, process, tick, score[, injected]. Rows with score >= threshold (float64 comparison)."""
    return units[at_or_above(units["score"].to_numpy(), threshold)]


def count_non_injected_episodes(units: pd.DataFrame, threshold: float, exclude: Sequence[bool] | None = None) -> int:
    units = units[~_unit_exclusion(units, exclude)]
    alerts = alerts_at(units, threshold)
    if "injected" in alerts:
        alerts = alerts[~alerts["injected"].astype(bool)]
    if not len(alerts):
        return 0
    return int(len(windows.group_alerts(alerts)))


def excluded_alerts(units: pd.DataFrame, threshold: float, exclude: Sequence[bool] | None = None) -> dict:
    """Excluded units and how many of them alert at `threshold` (reported apart from the budget)."""
    mask = _unit_exclusion(units, exclude)
    alerting = units["score"].to_numpy(dtype="float64") >= threshold
    return {"excludedUnits": int(mask.sum()), "excludedAlerts": int((mask & alerting).sum())}


def threshold_for_budget(units: pd.DataFrame, per_day: float, days: float, *,
                         max_alert_share: float | None = 0.01, gap_minutes: int = 10,
                         exclude: Sequence[bool] | None = None) -> dict:
    """Main threshold rule: lower the threshold from strict to loose over the distinct scores of non-injected units and
    stop just before the first level where (a) grouped non-injected alerts exceed `per_day x days` or (b) the share of
    non-injected (key, minute) units in alert exceeds `max_alert_share` — whichever comes first.

    Grouped count is not monotone (more alerts can merge intervals), so it is tracked exactly while alerts are added
    level by level (server rule: a new alert joins a neighbour when the gap = distance - 1 <= `gap_minutes`).
    `stoppedBy`: 'episodes' | 'share' | 'none' (every level fits). When the share cap stops the search the episode budget
    was not binding up to that point (`episodeBudgetBinding` False)."""
    return thresholds_for_budgets(units, [per_day], days, max_alert_share=max_alert_share, gap_minutes=gap_minutes,
                                  exclude=exclude)[per_day]


def thresholds_for_budgets(units: pd.DataFrame, per_day: Sequence[float], days: float, *,
                           max_alert_share: float | None = 0.01, gap_minutes: int = 10,
                           exclude: Sequence[bool] | None = None) -> dict:
    """`threshold_for_budget` for several daily budgets in ONE walk over the scores (each budget stops at its own first
    breach; the alert-share cap is shared). Returns {per_day: result}."""
    excluded = _unit_exclusion(units, exclude)
    units = units[~excluded]
    normal = units[~units["injected"].astype(bool)] if "injected" in units else units
    normal = normal.groupby(["adapter", "process", "tick"], sort=False)["score"].max().reset_index()
    total = len(normal)
    budgets = {value: value * days for value in per_day}
    if not total:
        return {value: {"threshold": float("inf"), "episodes": 0, "budget": budgets[value], "withinBudget": True,
                        "alertShareNonInjected": None, "stoppedBy": "none", "episodeBudgetBinding": False,
                        "excludedUnits": int(excluded.sum())} for value in per_day}
    scores = normal["score"].to_numpy(dtype="float64")
    order = np.argsort(-scores, kind="stable")
    key_codes = pd.factorize((normal["adapter"].astype(str) + "\x1f" + normal["process"].astype(str)).to_numpy())[0]
    ticks = normal["tick"].to_numpy(dtype=np.int64)
    alerted: dict[int, set[int]] = {}
    episodes, count = 0, 0
    nothing = float(np.nextafter(scores[order[0]], np.inf))  # nothing alerts
    state = {value: {"threshold": nothing, "kept": (0, 0), "stopped": None} for value in per_day}
    open_budgets = set(per_day)
    reach = gap_minutes + 1
    position = 0
    while position < total and open_budgets:
        level = scores[order[position]]
        level_episodes, level_count = episodes, count
        while position < total and scores[order[position]] == level:
            index = order[position]
            members = alerted.setdefault(int(key_codes[index]), set())
            tick = int(ticks[index])
            if tick not in members:
                left = next((tick - d for d in range(1, reach + 1) if tick - d in members), None)
                right = next((tick + d for d in range(1, reach + 1) if tick + d in members), None)
                delta = 1 - (left is not None) - (right is not None)
                if left is not None and right is not None and right - left - 1 <= gap_minutes:
                    delta += 1  # the two neighbours were already one interval
                level_episodes += delta
                level_count += 1
                members.add(tick)
            position += 1
        share_breach = max_alert_share is not None and level_count / total > max_alert_share
        for value in open_budgets:
            if level_episodes > budgets[value]:
                state[value]["stopped"] = "episodes"
            elif share_breach:
                state[value]["stopped"] = "share"
            else:
                state[value]["threshold"] = float(level)
                state[value]["kept"] = (level_episodes, level_count)
        open_budgets = {v for v in open_budgets if state[v]["stopped"] is None}
        episodes, count = level_episodes, level_count
    out = {}
    for value in per_day:
        kept_episodes, kept_count = state[value]["kept"]
        stopped = state[value]["stopped"] or "none"
        out[value] = {"threshold": state[value]["threshold"], "episodes": kept_episodes,
                      "episodesPerDay": kept_episodes / days if days else None, "budget": budgets[value],
                      "withinBudget": kept_episodes <= budgets[value], "alertShareNonInjected": kept_count / total,
                      "stoppedBy": stopped, "episodeBudgetBinding": stopped == "episodes",
                      "maxAlertShare": max_alert_share, "excludedUnits": int(excluded.sum())}
    return out


# ---------- event-level recall ----------

def event_recall(events: pd.DataFrame, alerts: pd.DataFrame, lookback: int = 30) -> pd.DataFrame:
    """events: event_id, adapter, process, start_tick, end_tick (inclusive minute bins of the injected interval).
    Caught when an alert of that key has tick in [start + 1, end + W] (ticks are window ends, so tick start + 1 is the
    first that contains bin `start`; this is the design's [start, end + W] on bins). Delay = first such tick - start."""
    out = events.copy()
    detected, delay = [], []
    by_key = {key: np.sort(group["tick"].to_numpy(dtype=np.int64)) for key, group in alerts.groupby(["adapter", "process"])}
    for adapter, process, start, end in zip(events["adapter"], events["process"], events["start_tick"], events["end_tick"]):
        ticks = by_key.get((adapter, process))
        if ticks is None:
            detected.append(False)
            delay.append(np.nan)
            continue
        # a tick t covers bins < t (window end), so the first tick that can see bin `start` is start + 1
        position = np.searchsorted(ticks, start + 1, side="left")
        hit = position < len(ticks) and ticks[position] <= end + lookback
        detected.append(bool(hit))
        delay.append(float(ticks[position] - start) if hit else np.nan)
    out["detected"] = detected
    out["delay_minutes"] = delay
    return out


def row_alert_ticks(rows: pd.DataFrame, scores: Sequence[float], threshold: float) -> pd.DataFrame:
    """Row-frame alerts as (adapter, process, tick): a row is judged when it ends, tick = END minute bin + 1
    (same 'window end' convention as trend ticks)."""
    flagged = rows[np.asarray(scores, dtype="float64") >= threshold]
    return pd.DataFrame({"adapter": flagged["adapter"].to_numpy(), "process": flagged["process"].to_numpy(),
                         "tick": flagged["end_bin"].to_numpy(dtype=np.int64) + 1,
                         "injected": flagged["injected"].to_numpy() if "injected" in flagged else False})


def row_units(rows: pd.DataFrame, scores: Sequence[float]) -> pd.DataFrame:
    """Row scores collapsed to (key, tick) units with the max score, for budget search on grouped alerts."""
    frame = pd.DataFrame({"adapter": rows["adapter"].to_numpy(), "process": rows["process"].to_numpy(),
                          "tick": rows["end_bin"].to_numpy(dtype=np.int64) + 1,
                          "score": np.asarray(scores, dtype="float64"),
                          "injected": rows["injected"].to_numpy(dtype=bool) if "injected" in rows else False})
    # a unit counts as injected when any of its rows is injected; non-injected budget uses only clean units
    grouped = frame.groupby(["adapter", "process", "tick"], sort=False).agg(score=("score", "max"), injected=("injected", "max"))
    return grouped.reset_index()


# ---------- summaries ----------

def seed_range(values: Iterable[float | None]) -> dict:
    array = np.asarray([v for v in values if v is not None and np.isfinite(v)], dtype="float64")
    if not len(array):
        return {"n": 0, "min": None, "max": None, "mean": None}
    return {"n": int(len(array)), "min": float(array.min()), "max": float(array.max()), "mean": float(array.mean())}


def random_scores(count: int, seed: int) -> np.ndarray:
    """Random-alert baseline: uniform scores; put through the same budget search as any model."""
    return np.random.default_rng(seed).random(count)


def summarize_events(scored: pd.DataFrame, by: Sequence[str] = ("type", "level")) -> pd.DataFrame:
    grouped = scored.groupby(list(by), dropna=False)
    return grouped.agg(events=("detected", "size"), recall=("detected", "mean"),
                       median_delay=("delay_minutes", "median")).reset_index()
