"""Window-series anomalies with Numalogic `AnomalyGenerator` (run in the generation-only environment, pandas 2).

Source: numalogic 0.13.2 (numaproj/numalogic), `numalogic/synthetic/anomalies.py`, Apache License 2.0
(http://www.apache.org/licenses/LICENSE-2.0). The library is called unchanged; nothing is copied from it.
Its in-place block updates (`outlier_block += ...` on a pandas view) inject nothing under pandas 3 copy-on-write,
so this script must run with pandas 2.x (checked at start).

Command line (files only, so the main environment never imports numalogic):

    python -m research.evaluation.model_selection.generators.numalogic_gen \
        --bins <segment_bins.parquet> --reference-bins <train_bins.parquet> --plan <plan.parquet> \n        --out-target <target.parquet> --out-events <events.parquet>

- bins: adapter, process, bin (UTC epoch minute), arrivals, completions, fail_rate, elapsed_p95 (normal series of the
  segment the events are for; also the Numalogic scaler input)
- reference-bins: same columns for the bins the SIZE is computed against (protocol difficulty.sizeReference: the placing
  segment before injection); sigma and the active-minute median arrivals come from here (key, else adapter_type;
  `scale_basis` records which). record-bins (training): the same target expressed against it (`*_train` columns)
- size: count spikes = x1.5 / x2 / x5 of the active-minute median arrivals (reference points x1.2 / x1.5), partial drop =
  half of it, elapsed / fail rate = +2 / 3 / 5 sigma; with `--elapsed-difficulty sigma_or_multiple` the elapsed part is
  the larger of +k sigma and the distance reaching 2x / 3x / 5x the key median (reference points: 1.2x / 1.5x alone;
  `target_sigma` holds the distance used, `x_median_elapsed` the multiple reached, `strength_rule` the rule)
- zero_drop_global: Numalogic global (sign -) with its own size, floored at 0 (`zero_minute_share` = share of event
  minutes at 0 arrivals); zero_drop: full stop (custom); gradual_drift: `SyntheticTSGenerator.trend()` added inside
  the interval (slope set so that the last minute reaches the strength point)
- plan: event_id, adapter, process, start_bin, type, level, seed[, magnitude]  (from `events.plan_events`; a plan row's
  `magnitude` overrides `--magnitude` for that event, used by the native reference cell)
- target: event_id, bin, arrivals, completions, fail_rate, elapsed_p95 (NaN = channel not targeted)
- events: event_id, adapter, process, start_bin, end_bin, type, level, generator, variant, kind, columns, sign,
  magnitude, target_multiple, realized_multiple (block sum after / before, count types), count_median, scale_basis, native_sigma, target_sigma, scaled, direction_forced, seed, note
- `--magnitude rescaled` (default): the Numalogic deviation keeps its shape and is rescaled to the planned sigma
  distance of the level; `native`: Numalogic's own size is kept (`native_sigma` records it either way)
- direction: when Numalogic moved a channel against the type's direction (e.g. completions up for a backlog) the sign is
  flipped and `direction_forced` is set
- events whose fail-rate target adds no failure once rounded to whole rows (or whose fail rate Numalogic left
  unchanged) are not generated (counted as skipped, by reason)

Variants: `original` = the Numalogic kind decides block position/shape. `fixed_value` = same, but the fail-rate step is
a fixed size per level (sigma floor). `structure_change` = a borrowed Numalogic calculation used in a way the library
does not (trend inside an interval). `custom` = not in Numalogic (full stop).
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import numpy as np
import pandas as pd

from .. import difficulty

CHANNELS = ("arrivals", "completions", "fail_rate", "elapsed_p95")
LOG_CHANNELS = frozenset({"arrivals", "completions", "elapsed_p95"})
COUNT_CHANNELS = frozenset({"arrivals", "completions"})
FLOOR = {"arrivals": difficulty.SIGMA_FLOOR, "completions": difficulty.SIGMA_FLOOR,
         "elapsed_p95": difficulty.SIGMA_FLOOR, "fail_rate": difficulty.RATIO_FLOOR}
# user type -> generator recipe (design table 3.2)
TYPES = {
    "sudden_spike_count": {"variant": "original", "kind": "global", "columns": ["arrivals"], "sign": "positive",
                           "length": 10, "direction": {"arrivals": 1}},
    "sudden_spike_count_elapsed": {"variant": "original", "kind": "collective", "columns": ["arrivals", "elapsed_p95"],
                                   "sign": "positive", "length": 10, "direction": {"arrivals": 1, "elapsed_p95": 1}},
    # 1-b attempt 2: the same collective recipe, elapsed sized on the ARITHMETIC mean of the moved minutes (as the counts:
    # mean of the moved minutes' elapsed p95 = the strength point x key median) instead of the log-space mean step
    "sudden_spike_count_elapsed_mean": {"variant": "original", "kind": "collective", "columns": ["arrivals", "elapsed_p95"],
                                        "sign": "positive", "length": 10, "direction": {"arrivals": 1, "elapsed_p95": 1},
                                        "elapsedSizing": "arithmetic"},
    # fail-rate part: the fail-rate sigma sits on its floor for almost every key, so k x sigma is a fixed rate step per
    # level ("fixed_value" variant, a reference cell, not a main result cell)
    "feature_mismatch_window": {"variant": "fixed_value", "kind": "causal", "columns": ["completions", "fail_rate"],
                                "sign": "positive", "length": 10, "direction": {"completions": -1, "fail_rate": 1}},
    # FM window candidate (type-generator mapping): Numalogic causal on completions (down) and elapsed p95 (up), arrivals
    # unchanged; both columns rescaled to the strength point (completions: k sigma, elapsed: the elapsed difficulty)
    "feature_mismatch_window_elapsed": {"variant": "original", "kind": "causal", "columns": ["completions", "elapsed_p95"],
                                        "sign": "positive", "length": 10,
                                        "direction": {"completions": -1, "elapsed_p95": 1}},
    "partial_drop": {"variant": "original", "kind": "global", "columns": ["arrivals"], "sign": "negative", "length": 10,
                     "direction": {"arrivals": -1}, "countMultiple": difficulty.PARTIAL_DROP_MULTIPLE},
    # zero-drop main cell: Numalogic global, sign -, its own size (never rescaled), floored at 0; length = level minutes.
    # Whether the floor reaches 0 is recorded per event (zero_minute_share)
    "zero_drop_global": {"variant": "original", "kind": "global", "columns": ["arrivals"], "sign": "negative",
                         "lengthByLevel": True, "direction": {"arrivals": -1}, "magnitude": "native"},
    # zero-drop fallback: every arrival removed (no public counterpart)
    "zero_drop": {"variant": "custom", "kind": "full_stop", "columns": ["arrivals"], "lengthByLevel": True},
    # drift: Numalogic SyntheticTSGenerator.trend() (slope x time) added inside the interval only (structure change)
    "gradual_drift": {"variant": "structure_change", "kind": "trend", "columns": ["elapsed_p95"], "length": 60},
}


# protocol cell entries may override a recipe (`injection.cells[].recipe`: columns, direction, sign, length, kind) so a
# cell's setting changes in the protocol, not in code; the batch builder sets them and hands them to this script
RECIPE_KEYS = frozenset({"columns", "direction", "sign", "length", "kind"})
RECIPE_OVERRIDES: dict[str, dict] = {}


def set_recipe_overrides(overrides: dict | None) -> None:
    """Replace the recipe overrides ({type: {key: value}}, keys from RECIPE_KEYS only)."""
    RECIPE_OVERRIDES.clear()
    for name, override in (overrides or {}).items():
        unknown = set(override) - RECIPE_KEYS
        if name not in TYPES or unknown:
            raise ValueError(f"invalid_recipe_override:{name}:{sorted(unknown)}")
        RECIPE_OVERRIDES[name] = dict(override)


def recipe_of(plan_type: str) -> dict:
    """The recipe of a type with its protocol override (`set_recipe_overrides`)."""
    return {**TYPES[plan_type], **RECIPE_OVERRIDES.get(plan_type, {})}


def recipe_length(recipe: dict, level: str) -> int:
    return difficulty.ZERO_DROP_MINUTES[level] if recipe.get("lengthByLevel") else int(recipe["length"])


def _transform(channel: str, values: np.ndarray) -> np.ndarray:
    return np.log1p(np.clip(values, 0, None)) if channel in LOG_CHANNELS else values


def _inverse(channel: str, values: np.ndarray) -> np.ndarray:
    out = np.expm1(values) if channel in LOG_CHANNELS else values
    out = np.clip(out, 0, None)
    if channel == "fail_rate":
        out = np.clip(out, 0, 1)
    if channel in COUNT_CHANNELS:
        out = np.round(out)
    return out


def dense_series(bins: pd.DataFrame, adapter: str, process: str, span: tuple[int, int] | None = None) -> pd.DataFrame:
    """Per-minute series of one key over its first..last bin, or over `span` = (first, last) bin when given (missing
    minutes = 0 counts, NaN rate/elapsed). Pass the segment's span so that an event planned before the key's first
    row of the segment still has a position in the series."""
    group = bins[(bins["adapter"] == adapter) & (bins["process"] == process)].set_index("bin").sort_index()
    if span is not None:
        span = range(min(int(span[0]), int(group.index.min())), max(int(span[1]), int(group.index.max())) + 1)
    else:
        span = range(int(group.index.min()), int(group.index.max()) + 1)
    frame = group.reindex(span)[list(CHANNELS)]
    frame[["arrivals", "completions"]] = frame[["arrivals", "completions"]].fillna(0)
    frame.index = pd.date_range(pd.Timestamp(span[0] * 60, unit="s"), periods=len(span), freq="min")
    frame.attrs["first_bin"] = span[0]
    return frame


def channel_scale(series: pd.DataFrame, channel: str) -> difficulty.Scale | None:
    active = series[(series["arrivals"] > 0) | (series["completions"] > 0)]
    values = active[channel].to_numpy(dtype="float64")
    return difficulty.robust_scale(values, log=channel in LOG_CHANNELS, floor=FLOOR[channel])


def reference_basis(reference_bins: pd.DataFrame | None, adapter: str, process: str) -> dict:
    """Scales from `reference_bins`: per channel robust scale and the median arrivals of active minutes, from the key
    when it has >= MIN_VALUES_FOR_KEY active minutes there, else from its adapter_type pooled. `basis` records which.
    In the injection paths, which bins are passed follows protocol difficulty.sizeReference: with the default mode
    placing_segment the size is computed from the clean bins of the segment the events are placed in (before
    injection) and the training bins only record the same target (`*_train` columns, via a second call); with mode
    training the roles swap. Other callers pass their own bins (e.g. measure_prep: always the training bins)."""
    out = {"scales": {}, "countMedian": None, "basis": "none"}
    if reference_bins is None or not len(reference_bins):
        return out
    active = reference_bins[(reference_bins["arrivals"] > 0) | (reference_bins["completions"] > 0)]
    key = active[(active["adapter"] == adapter) & (active["process"] == process)]
    if len(key) >= difficulty.MIN_VALUES_FOR_KEY:
        source, out["basis"] = key, "key"
    else:
        source = active[active["adapter"] == adapter]
        out["basis"] = "adapter" if len(source) else "none"
    if not len(source):
        return out
    for channel in CHANNELS:
        out["scales"][channel] = difficulty.robust_scale(source[channel].to_numpy(dtype="float64"),
                                                         log=channel in LOG_CHANNELS, floor=FLOOR[channel])
    out["countMedian"] = difficulty.active_count_median(source["arrivals"].to_numpy(dtype="float64"))
    return out


def _segment_basis(series: pd.DataFrame) -> dict:
    """Fallback when no training bins are given (tests, quick checks): scales of the series itself."""
    return {"scales": {channel: channel_scale(series, channel) for channel in CHANNELS},
            "countMedian": difficulty.active_count_median(series["arrivals"].to_numpy(dtype="float64")), "basis": "segment"}


def _filled(series: pd.DataFrame) -> pd.DataFrame:
    """Inputs for the scaler: rate/elapsed gaps filled (fail_rate 0, elapsed carried forward/back)."""
    out = series.copy()
    out["fail_rate"] = out["fail_rate"].fillna(0.0)
    out["elapsed_p95"] = out["elapsed_p95"].ffill().bfill().fillna(0.0)
    return out


def run_numalogic(reference: pd.DataFrame, target: pd.DataFrame, kind: str, columns: list[str], sign: str, start: int,
                  length: int, seed: int) -> tuple[pd.DataFrame, np.ndarray]:
    """Call AnomalyGenerator unchanged. Returns (output values, labelled mask). Block length is set through
    anomaly_ratio; position via anomaly_start_idx (global/collective), a sliced target (contextual) or the seeded
    global numpy RNG that DataFrame.sample uses (causal: start falls within the first gap range after `start`)."""
    from numalogic.synthetic import AnomalyGenerator

    if kind in ("global", "collective"):
        part = target
        offset = 0
        ratio = (length - 0.5) / len(part)
        kwargs = {"anomaly_start_idx": int(start)}
    elif kind == "contextual":
        offset = int(start)
        part = target.iloc[offset:offset + length + 1]
        ratio = (length - 0.5) / len(part)
        kwargs = {}
    elif kind == "causal":
        offset = int(start)
        span = len(columns) * length + 20 * (len(columns) - 1) + 21
        part = target.iloc[offset:offset + span]
        ratio = (length - 0.5) / len(part)
        kwargs = {}
    else:
        raise ValueError(f"unsupported_kind:{kind}")
    np.random.seed(seed)
    generator = AnomalyGenerator(reference, anomaly_type=kind, anomaly_ratio=ratio, anomaly_sign=sign, random_seed=seed)
    output = generator.inject_anomalies(part.copy(), cols=columns, **kwargs)
    mask = np.zeros(len(target), dtype=bool)
    mask[offset:offset + len(part)] = output["is_anomaly"].to_numpy() != 0
    values = target.copy()
    values.iloc[offset:offset + len(part)] = output[list(target.columns)].to_numpy()
    return values, mask


MAGNITUDES = ("rescaled", "native")


def round_half_up(value: float) -> int:
    """Whole rows from an expected count: halves go up (fixed, unlike numpy's round-half-to-even)."""
    return int(np.floor(float(value) + 0.5))


def expected_added_failures(series: pd.DataFrame, target: pd.DataFrame, mask: np.ndarray) -> float | None:
    """Expected failed rows the fail-rate target adds over the block: sum over the minutes of (fail-rate increase x
    completions after the event's own change); minutes where the rate does not rise add nothing. None when the
    target leaves the fail rate alone."""
    if target["fail_rate"].iloc[np.flatnonzero(mask)].isna().all():
        return None
    rows = np.flatnonzero(mask)
    completions = target["completions"].to_numpy()[rows]
    completions = np.where(np.isnan(completions), series["completions"].to_numpy()[rows], completions)
    wanted = target["fail_rate"].to_numpy()[rows]
    before = np.nan_to_num(series["fail_rate"].to_numpy()[rows])
    has = ~np.isnan(wanted)
    return float(np.clip((wanted[has] - before[has]) * completions[has], 0, None).sum())


def added_failures(series: pd.DataFrame, target: pd.DataFrame, mask: np.ndarray) -> int:
    """Failures the fail-rate target adds over the block, in whole rows: the event total is rounded once
    (round_half_up of `expected_added_failures`) — the rows are carried minute to minute when the window value is
    moved to rows (`realize`, carried rounding), so a key with few completions per minute still gets its failed rows.
    -1: the target leaves the fail rate alone."""
    expected = expected_added_failures(series, target, mask)
    return -1 if expected is None else round_half_up(expected)


def _count_factor(before: np.ndarray, step: np.ndarray, direction: int, target_mean: float) -> float:
    """f >= 0 with mean(expm1(before + direction x step x f)) = target_mean (log1p space, clipped at 0), by bisection."""
    def mean_at(f):
        return float(np.mean(np.expm1(np.clip(before + direction * step * f, 0, None))))
    low, high = 0.0, 1.0
    for _ in range(60):  # grow until the target is bracketed (or the value stops moving, e.g. floor at 0)
        if (mean_at(high) - target_mean) * direction >= 0:
            break
        low, high = high, high * 2
    for _ in range(80):
        middle = (low + high) / 2
        if (mean_at(middle) - target_mean) * direction >= 0:
            high = middle
        else:
            low = middle
    return high


COUNT_SPIKE_TYPES = frozenset({"sudden_spike_count", "sudden_spike_count_elapsed", "sudden_spike_count_elapsed_mean"})


def _strength_rule(plan_type: str, recipe: dict, level: str, elapsed_mode: str) -> str:
    if recipe["kind"] == "full_stop":
        return f"every arrival removed for {recipe_length(recipe, level)} minutes"
    if plan_type == "zero_drop_global":
        return f"Numalogic global (sign -) own size, floor at 0, {recipe_length(recipe, level)} minutes"
    if plan_type == "partial_drop":
        return "half the key active-minute median"
    if plan_type == "sudden_spike_count":
        rule = difficulty.strength_rule(level, "count")
        return rule + " (below 2x: reference point, not judged)" if difficulty.is_reference_point(level, plan_type) else rule
    if plan_type == "feature_mismatch_window":
        return f"fail rate +{difficulty.SIGMA_STEPS.get(level, float('nan')):g} sigma (floor)"
    if plan_type == "feature_mismatch_window_elapsed":
        return (f"completions -{difficulty.SIGMA_STEPS.get(level, float('nan')):g} sigma; elapsed "
                + difficulty.strength_rule(level, "elapsed", elapsed_mode))
    rule = difficulty.strength_rule(level, "elapsed", elapsed_mode)
    if plan_type == "sudden_spike_count_elapsed":
        return "arrivals " + difficulty.strength_rule(level, "count") + "; elapsed " + rule
    if plan_type == "sudden_spike_count_elapsed_mean":
        return ("arrivals " + difficulty.strength_rule(level, "count") + "; elapsed " + rule
                + " (arithmetic mean of the moved minutes)")
    if plan_type == "gradual_drift":
        return "linear trend whose last minute reaches " + rule
    return rule


def record_values(event: dict, basis: dict, record: dict | None) -> None:
    """Express the event's size against a second reference (`record`, the training bins) next to the one used."""
    event["count_median_train"] = record["countMedian"] if record else np.nan
    event["x_median_elapsed_train"] = np.nan
    event["target_multiple_train"] = np.nan
    if not record:
        return
    if event.get("target_multiple") is not None and basis["countMedian"] and record["countMedian"]:
        event["target_multiple_train"] = float(event["target_multiple"] * basis["countMedian"] / record["countMedian"])
    scale, other = basis["scales"].get("elapsed_p95"), record["scales"].get("elapsed_p95")
    steps = event.get("target_sigma")
    if scale is not None and other is not None and steps is not None and np.isfinite(steps or np.nan):
        median = float(np.expm1(other.center))
        if median > 0:
            event["x_median_elapsed_train"] = float(np.expm1(scale.center + steps * scale.sigma) / median)


def make_event(series: pd.DataFrame, plan: dict, magnitude: str = "rescaled", basis: dict | None = None,
               elapsed_mode: str = "sigma", record: dict | None = None) -> tuple[dict, pd.DataFrame]:
    """basis: `reference_basis` of the key (the size reference: the placing segment by protocol); None -> the series'
    own values (marked 'segment'). record: a second basis the size is also expressed against (training), recorded only.
    elapsed_mode: elapsed difficulty (`difficulty.elapsed_steps`): 'sigma' or 'sigma_or_multiple'."""
    recipe = recipe_of(plan["type"])
    magnitude = recipe.get("magnitude") or plan.get("magnitude") or magnitude
    if magnitude not in MAGNITUDES:
        raise ValueError("invalid_magnitude")
    basis = basis if basis is not None else _segment_basis(series)
    first_bin = series.attrs["first_bin"]
    start = int(plan["start_bin"]) - first_bin
    level = plan["level"]
    target_sigma = difficulty.SIGMA_STEPS.get(level)
    multiple = recipe.get("countMultiple", difficulty.count_multiple(level) if plan["type"] in COUNT_SPIKE_TYPES else None)
    base = _filled(series)
    event = {"event_id": plan["event_id"], "adapter": plan["adapter"], "process": plan["process"], "type": plan["type"],
             "level": level, "generator": "numalogic" if recipe["variant"] == "original" else "custom",
             "variant": recipe["variant"], "kind": recipe["kind"], "columns": ",".join(recipe["columns"]),
             "sign": recipe.get("sign"), "magnitude": magnitude, "seed": int(plan["seed"]),
             "target_multiple": multiple, "count_median": basis["countMedian"], "scale_basis": basis["basis"], "native_sigma": np.nan, "target_sigma": target_sigma,
             "scaled": False, "direction_forced": False, "note": "", "elapsed_mode": elapsed_mode,
             # always present (NaN when the type moves no count) so per-cell summaries never miss the column
             "realized_multiple": np.nan, "x_median_elapsed": np.nan, "zero_minute_share": np.nan,
             "g7_target_elapsed": np.nan,
             "strength_rule": _strength_rule(plan["type"], recipe, level, elapsed_mode),
             "trend_slope_ms": np.nan}
    target = pd.DataFrame(np.nan, index=series.index, columns=list(CHANNELS))
    if recipe["kind"] == "full_stop":
        length = recipe_length(recipe, level)
        mask = np.zeros(len(series), dtype=bool)
        mask[start:start + length] = True
        target.loc[mask, "arrivals"] = 0.0
        event["target_sigma"] = np.nan
        event["magnitude"] = "custom"
    elif recipe["kind"] == "trend":
        length = recipe_length(recipe, level)
        scale = basis["scales"].get("elapsed_p95")
        mask = np.zeros(len(series), dtype=bool)
        mask[start:start + length] = True
        steps = difficulty.elapsed_steps(scale, level, elapsed_mode)
        event["target_sigma"] = steps
        if scale is None or not np.isfinite(steps):
            event["note"] += "elapsed_p95:no_reference_scale;"
        else:
            event["x_median_elapsed"] = difficulty.multiple_of_median(scale, steps)
            # slope (ms per minute) so that the last minute is (end target - median) above where it was
            reach = float(np.expm1(scale.center + steps * scale.sigma) - np.expm1(scale.center))
            event["g7_target_elapsed"] = float(np.expm1(scale.center + steps * scale.sigma))  # G7 end: k x key median
            count = int(mask.sum())
            slope = reach / max(count - 1, 1)
            trend = numalogic_trend(count, slope, int(plan["seed"]))
            current = base["elapsed_p95"].to_numpy(dtype="float64")[mask]
            target.loc[mask, "elapsed_p95"] = _inverse("elapsed_p95", _transform("elapsed_p95", current + trend))
            event["trend_slope_ms"] = slope
        event["scaled"] = True
    else:
        output, mask = run_numalogic(base, base, recipe["kind"], recipe["columns"], recipe["sign"], start,
                                     recipe_length(recipe, level), int(plan["seed"]))
        if not mask.any():
            event["note"] = "numalogic_injected_nothing"
        natives = []
        for channel in recipe["columns"]:
            scale = basis["scales"].get(channel)
            before = _transform(channel, base[channel].to_numpy()[mask])
            after = _transform(channel, output[channel].to_numpy(dtype="float64")[mask])
            delta = after - before
            # causal labels several column blocks; each channel moves in its own block. Scaler round trips leave float
            # noise on unmoved points, so "moved" needs a real step (1e-6 in log1p space is far below one count)
            moved = np.abs(delta) > 1e-6
            size = float(np.mean(np.abs(delta[moved]))) if moved.any() else 0.0
            natives.append(size / scale.sigma if scale else np.nan)
            if size == 0 or scale is None:
                event["note"] += f"{channel}:no_deviation;"
                continue
            direction = recipe["direction"][channel]
            if np.any(np.sign(delta[moved]) != direction):
                event["direction_forced"] = True
            if magnitude != "rescaled":
                factor = 1.0
            elif channel == "arrivals" and multiple is not None:
                if not basis["countMedian"]:
                    event["note"] += "arrivals:no_count_median;"
                    continue
                # counts: the moved minutes' MEAN reaches multiple x the active training median (arithmetic, so a
                # Numalogic shape that moves some minutes far more than others does not overshoot the multiple)
                factor = _count_factor(before[moved], np.abs(delta[moved]), direction, multiple * basis["countMedian"])
            elif channel == "elapsed_p95" and recipe.get("elapsedSizing") == "arithmetic":
                # 1-b attempt 2: the moved minutes' arithmetic MEAN elapsed p95 reaches expm1(center + steps x sigma)
                # (the G7 target), as the counts above; the upstream sizes in log space (mean step = steps x sigma)
                steps = difficulty.elapsed_steps(scale, level, elapsed_mode)
                if not np.isfinite(steps):
                    event["note"] += "elapsed_p95:no_strength;"
                    continue
                factor = _count_factor(before[moved], np.abs(delta[moved]), direction,
                                       float(np.expm1(scale.center + steps * scale.sigma)))
            else:
                steps = difficulty.elapsed_steps(scale, level, elapsed_mode) if channel == "elapsed_p95" else target_sigma
                factor = steps * scale.sigma / size
            if channel == "elapsed_p95":  # D11: how many times the median this elapsed step is (delay claims need >= 2)
                steps = difficulty.elapsed_steps(scale, level, elapsed_mode) if magnitude == "rescaled" else size / scale.sigma
                event["x_median_elapsed"] = difficulty.multiple_of_median(scale, steps)
                event["target_sigma"] = steps
                # G7 of 1-b (validity.G7.sudden_spike_elapsed): k x key median p95 every minute = the strength point
                event["g7_target_elapsed"] = float(np.expm1(scale.center + steps * scale.sigma))
            shifted = before + direction * np.abs(delta) * factor
            column = np.full(mask.sum(), np.nan)
            column[moved] = _inverse(channel, shifted[moved])
            target.loc[mask, channel] = column
        event["native_sigma"] = float(np.nanmean(natives)) if natives else np.nan
        event["scaled"] = magnitude == "rescaled"
        if magnitude == "native" and multiple is None and "elapsed_p95" not in recipe["columns"]:
            event["target_sigma"] = np.nan  # no planned distance: Numalogic's own size
        if "fail_rate" in recipe["columns"]:
            event["added_failures"] = added_failures(series, target, mask)
            event["expected_added_failures"] = expected_added_failures(series, target, mask)
    if "arrivals" in recipe["columns"] and mask.any():
        planned = target["arrivals"].to_numpy()[mask]
        before_counts = series["arrivals"].to_numpy(dtype="float64")[mask]
        after_counts = np.where(np.isnan(planned), before_counts, planned)
        event["realized_multiple"] = float(after_counts.sum() / before_counts.sum()) if before_counts.sum() else np.nan
        downward = recipe["kind"] == "full_stop" or recipe.get("direction", {}).get("arrivals", 0) < 0
        if downward:
            event["zero_minute_share"] = float(np.mean(after_counts == 0))
    record_values(event, basis, record)
    changed = False
    for channel in CHANNELS:
        planned = target[channel].to_numpy()[mask]
        current = base[channel].to_numpy(dtype="float64")[mask]
        has = ~np.isnan(planned)
        changed |= bool(has.any() and not np.allclose(planned[has], current[has]))
    event["changed"] = changed
    labelled = np.flatnonzero(mask)
    event["start_bin"] = int(first_bin + labelled[0]) if len(labelled) else int(plan["start_bin"])
    event["end_bin"] = int(first_bin + labelled[-1]) if len(labelled) else int(plan["start_bin"])
    rows = target[mask].copy()
    rows.insert(0, "bin", first_bin + np.flatnonzero(mask))
    rows.insert(0, "event_id", plan["event_id"])
    return event, rows.reset_index(drop=True)


def numalogic_trend(length: int, slope: float, seed: int) -> np.ndarray:
    """`SyntheticTSGenerator.trend()` (slope x time step) with a fixed slope: slope_range = (slope, slope)."""
    from numalogic.synthetic import SyntheticTSGenerator

    generator = SyntheticTSGenerator(seq_len=int(length), num_series=1, slope_range=(slope, slope), random_seed=seed)
    return np.asarray(generator.trend(), dtype="float64")


def generate(bins: pd.DataFrame, plan: pd.DataFrame, magnitude: str = "rescaled",
             reference_bins: pd.DataFrame | None = None, *, allow_segment_reference: bool = False,
             elapsed_mode: str = "sigma", record_bins: pd.DataFrame | None = None
             ) -> tuple[pd.DataFrame, pd.DataFrame, list[dict]]:
    """bins: segment the events go into; reference_bins: bins the SIZE is computed against (protocol
    difficulty.sizeReference: the placing segment's own bins before injection, passed explicitly); record_bins: a
    second reference the size is also expressed against (training), recorded only. Without reference_bins the
    segment itself is used only with allow_segment_reference=True (tests).
    Returns (events, targets, skipped). Skipped (not generated): no training reference for the key or its adapter,
    nothing changed, fail rate not moved or rounding to 0 failures."""
    if reference_bins is None and not allow_segment_reference:
        raise ValueError("reference_bins_required")
    events, targets, skipped, cache, bases, records = [], [], [], {}, {}, {}
    segment_span = (int(bins["bin"].min()), int(bins["bin"].max())) if len(bins) else None
    for item in plan.to_dict("records"):
        key = (item["adapter"], item["process"])
        if key not in cache:
            present = bool(((bins["adapter"] == key[0]) & (bins["process"] == key[1])).any())
            cache[key] = dense_series(bins, *key, span=segment_span) if present else None
            bases[key] = reference_basis(reference_bins, *key) if reference_bins is not None else None
            records[key] = reference_basis(record_bins, *key) if record_bins is not None else None
        if cache[key] is None:  # the key has no rows in the segment (its ready ticks lean on the previous day)
            skipped.append({"event_id": item["event_id"], "type": item["type"], "level": item["level"],
                            "reason": "no_rows_in_segment"})
            continue
        if bases[key] is not None and bases[key]["basis"] == "none":
            skipped.append({"event_id": item["event_id"], "type": item["type"], "level": item["level"],
                            "reason": "no_training_reference"})
            continue
        event, rows = make_event(cache[key], item, magnitude, bases[key], elapsed_mode, records[key])
        if not event["changed"]:
            skipped.append({"event_id": event["event_id"], "type": event["type"], "level": event["level"],
                            "reason": "no_change"})
            continue
        added = event.get("added_failures")
        if added is not None and added <= 0:  # -1: Numalogic left the fail rate unchanged; 0: rounds to no failure
            skipped.append({"event_id": event["event_id"], "type": event["type"], "level": event["level"],
                            "reason": "fail_rate_not_moved" if added < 0 else "fail_rate_rounds_to_zero_failures"})
            continue
        events.append(event)
        targets.append(rows)
    empty = pd.DataFrame(columns=["event_id", "bin", *CHANNELS])
    return pd.DataFrame(events), pd.concat(targets, ignore_index=True) if targets else empty, skipped


def check_environment() -> dict:
    major = int(pd.__version__.split(".")[0])
    if major >= 3:
        raise RuntimeError("numalogic injection needs pandas 2.x (copy-on-write in pandas 3 drops the in-place update)")
    return {"pandas": pd.__version__, "numpy": np.__version__}


def main() -> None:
    parser = argparse.ArgumentParser(description="Numalogic window anomalies")
    parser.add_argument("--bins", type=Path, required=True)
    parser.add_argument("--plan", type=Path, required=True)
    parser.add_argument("--out-target", type=Path, required=True)
    parser.add_argument("--out-events", type=Path, required=True)
    parser.add_argument("--magnitude", choices=MAGNITUDES, default="rescaled",
                        help="default for plan rows without a 'magnitude' column value")
    parser.add_argument("--elapsed-difficulty", choices=difficulty.ELAPSED_MODES, default="sigma")
    parser.add_argument("--reference-bins", type=Path,
                        help="bins the size is computed against (sigma and count medians; the placing segment by protocol)")
    parser.add_argument("--record-bins", type=Path, help="second reference the size is also recorded against (training)")
    parser.add_argument("--recipes", type=Path, help="recipe overrides {type: {columns, direction, sign, length, kind}}")
    parser.add_argument("--allow-segment-reference", action="store_true",
                        help="wiring checks only: without --reference-bins use the segment itself as the reference")
    args = parser.parse_args()
    environment = check_environment()
    set_recipe_overrides(json.loads(args.recipes.read_text(encoding="utf-8")) if args.recipes else None)
    reference = pd.read_parquet(args.reference_bins) if args.reference_bins else None
    if reference is None and not args.allow_segment_reference:
        parser.error("--reference-bins is required")
    record = pd.read_parquet(args.record_bins) if args.record_bins else None
    events, targets, skipped = generate(pd.read_parquet(args.bins), pd.read_parquet(args.plan), args.magnitude, reference,
                                        allow_segment_reference=args.allow_segment_reference,
                                        elapsed_mode=args.elapsed_difficulty, record_bins=record)
    args.out_target.parent.mkdir(parents=True, exist_ok=True)
    targets.to_parquet(args.out_target, index=False)
    events.to_parquet(args.out_events, index=False)
    print(json.dumps({"environment": environment, "magnitude": args.magnitude, "elapsedDifficulty": args.elapsed_difficulty,
                      "events": len(events),
                      "targetRows": len(targets), "skipped": len(skipped),
                      "skippedByCell": pd.DataFrame(skipped).groupby(["type", "level", "reason"]).size().rename("n").reset_index()
                      .to_dict("records") if skipped else [],
                      "nothingInjected": int((events["note"].str.contains("injected_nothing")).sum()) if len(events) else 0}))


if __name__ == "__main__":
    main()
