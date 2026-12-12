"""GutenTAG anomaly kinds (amplitude, mean with creeping, platform, variance), anomaly part only (normal stays real).

Source: GutenTAG (TimeEval/GutenTAG), PyPI `timeeval-gutentag` 1.5.0 wheel
(timeeval_gutentag-1.5.0-py3-none-any.whl, 64,255 bytes, sha256
79de446bf41b4ea1ffef0e0adccabe8a541c934c4b664c7e5194e2be5fb27852). Transcribed (calculation order and numpy calls kept,
the generator classes, the base-oscillation objects and the logging left out):

- `gutenTAG/anomalies/types/__init__.py` `BaseAnomaly.generate_creeping` -> `creeping`
- `gutenTAG/anomalies/types/amplitude.py` `AnomalyAmplitude.generate` -> `amplitude_bell`, `amplitude`
- `gutenTAG/anomalies/types/mean.py` `AnomalyMean.generate` -> `mean`
- `gutenTAG/anomalies/types/platform.py` `AnomalyPlatform.generate` -> `platform` (its `turn_off_trend` has nothing to
  act on here: the real series has no separate trend part)
- `gutenTAG/anomalies/types/variance.py` `AnomalyVariance.generate` (the branch for every base oscillation other than
  cylinder-bell-funnel) with `gutenTAG/base_oscillations/interface.py` `BaseOscillationInterface.generate_noise`
  -> `variance_noise`
File sha256 values are in `UPSTREAM_FILES`; the five anomaly files are byte-identical to the same paths at GitHub
TimeEval/GutenTAG commit 0bf06e601d57f1f1e4e2d52cfbfa27871dd6a021. Equivalence test (generation env, upstream wheel
read as a zip, the five files and their light helpers executed in memory): tests/test_gutentag.py
`test_gutentag_transcription_equals_upstream_wheel` (GUTENTAG_UPSTREAM_WHEEL).

GutenTAG licence (MIT), retained notice:
    Copyright (c) 2020-2021 Phillip Wenig and Sebastian Schmidl
    Permission is hereby granted, free of charge, to any person obtaining a copy of this software and associated
    documentation files (the "Software"), to deal in the Software without restriction, including without limitation the
    rights to use, copy, modify, merge, publish, distribute, sublicense, and/or sell copies of the Software, and to
    permit persons to whom the Software is furnished to do so, subject to the following conditions: The above copyright
    notice and this permission notice shall be included in all copies or substantial portions of the Software.
    THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR IMPLIED, INCLUDING BUT NOT LIMITED TO THE
    WARRANTIES OF MERCHANTABILITY, FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE AUTHORS OR
    COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR
    OTHERWISE, ARISING FROM, OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE SOFTWARE.

How the kinds are put on our per-minute series (GutenTAG's base oscillation = the key's real series, as its
`custom-input` base does; the strength rule of the protocol picks the parameter, nothing else is tuned):
- `spike_amplitude`: arrivals x amplitude bell, `amplitude_factor` = the count multiple of the point (1.5 / 2 / 5),
  10 minutes; counts rounded to whole rows (half up)
- `zero_drop_platform` (먹통): arrivals replaced by the platform value 0 for 3 / 10 / 30 minutes
- `sharp_drop_platform` (급감): arrivals replaced by the platform value = key active-minute median x 1/2, 1/3, 1/5
  (rounded half up) for 10 minutes; a minute already below the platform keeps its own count (a drop never adds rows,
  counted in `capped_minutes`)
- `drift_mean_creep`: elapsed p95 + offset x creeping over 60 minutes with creeping-length 54 (54 minutes of linear rise,
  6 flat minutes at the end); offset = strength-point p95 - key median p95, so the flat end reaches the strength point
- `feature_mismatch_variance` (row frame): log elapsed of later rows of multi-row transactions in a 10-minute interval
  = key log median + GutenTAG variance noise (variance = k x key sigma, base variance = key sigma, amplitude 1): the
  row's own noise is replaced by a wider one (realized in `injection.realize_variance`)
- `feature_mismatch_variance_frontier` (row frame, 4-b reference probe): the same call with variance = 0.95 / 1.0 /
  1.05 x key sigma (`VARIANCE_FRONTIER_K`), the narrow settings where the row relation check (FM) and the usual-range
  check (GR) meet on this data; recorded, never claimed
- `feature_mismatch_platform_low` (row frame, 4-b attempt 4): the same later rows in a 10-minute interval take the
  GutenTAG platform value = the key's TRAINING S-row elapsed quantile q (0.075 / 0.05 / 0.02 for hard / medium /
  easy, `PLATFORM_LOW_Q`): a constant short elapsed inside the usual range whatever the row's place in its
  transaction (realized in `injection.realize_platform_elapsed`). How q was picked (protocol cell `pointChoice`): a
  tuning-day simulation was looked at first and showed the low-side pass; the training segment was then used to
  re-check and set hard and easy; medium was picked after seeing the results. Reference cell: its blocking checks
  pass but its fit to the definition is not shown (protocol `definitionFitUnconfirmed`)
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from .. import difficulty
from . import numalogic_gen

PACKAGE = "timeeval-gutentag"
VERSION = "1.5.0"
WHEEL_SHA256 = "79de446bf41b4ea1ffef0e0adccabe8a541c934c4b664c7e5194e2be5fb27852"
GITHUB_COMMIT = "0bf06e601d57f1f1e4e2d52cfbfa27871dd6a021"
UPSTREAM_FILES = {
    "gutenTAG/anomalies/types/__init__.py": "58300e52790351a9d4fb314f9ae00255aca021468cbea6c56de8297db8024a06",
    "gutenTAG/anomalies/types/amplitude.py": "7b69b5398b96c55177bd92395915edd72d426da9d67daa74645a44f9c0e5e975",
    "gutenTAG/anomalies/types/mean.py": "4ce15c6d962ba54ce769d227a5310719af726ae7b88044a698bdd2fcfca0d7f3",
    "gutenTAG/anomalies/types/platform.py": "8e275c4b61e0930f3918a111896d515888c6fa6f7fcc586e8eaefe0974de3c8d",
    "gutenTAG/anomalies/types/variance.py": "ef0b58e50b3043140e82f2626def8e91897b5b6fff6126fb6c4d5c0a2d781774",
    "gutenTAG/base_oscillations/interface.py": "50f2f8f7b3c01a1ebea21666ff79e4b2f499d02f4c8e0e61d5c496c33fd453e8",
}


# ---------------------------------------------------------------- transcription (upstream formulas)

def creeping(length: int, creeping_length: int, custom_anomaly_length: int | None = None) -> np.ndarray:
    """`BaseAnomaly.generate_creeping`: linear 0..1 over `creeping_length`, then ones over the anomaly length (the
    length without creeping, or `custom_anomaly_length`)."""
    anomaly_length = length - creeping_length if custom_anomaly_length is None else custom_anomaly_length
    return np.concatenate([np.linspace(0, 1, creeping_length), np.ones(anomaly_length)])


def amplitude_bell(length: int, amplitude_factor: float, creeping_length: int = 0) -> np.ndarray:
    """`AnomalyAmplitude.generate`: the multiplier curve (plateau with normal-pdf transitions of 20% of the length on
    each side, or creeping + end transition), min-max scaled to [1, factor] (factor < 1: mirrored below 1)."""
    from scipy.stats import norm
    from sklearn.preprocessing import MinMaxScaler

    if creeping_length == 0:
        transition_length = int(round(length * 0.2))
        plateau_length = length - 2 * transition_length
        plateau = np.ones(plateau_length)
        start_transition = norm.pdf(np.linspace(-3, 0, transition_length), scale=1.05)
        end_transition = norm.pdf(np.linspace(0, 3, transition_length), scale=1.05)
        bell = np.concatenate([start_transition / start_transition.max(), plateau, end_transition / end_transition.max()])
    else:
        anomaly_length = length - creeping_length
        creeping_part = int(round(anomaly_length * 0.8))
        creep = creeping(length, creeping_length, custom_anomaly_length=creeping_part)
        end_transition_length = anomaly_length - creeping_part
        end_transition = norm.pdf(np.linspace(0, 3, end_transition_length), scale=1.05)
        bell = np.concatenate([creep, end_transition / end_transition.max()])
    if amplitude_factor < 1.0:
        bell = MinMaxScaler(feature_range=(1.0, 2.0 - amplitude_factor)).fit_transform(bell.reshape(-1, 1)).reshape(-1)
        bell = bell * -1 + 2
    else:
        bell = MinMaxScaler(feature_range=(1.0, amplitude_factor)).fit_transform(bell.reshape(-1, 1)).reshape(-1)
    return bell


def amplitude(series: np.ndarray, start: int, end: int, amplitude_factor: float, creeping_length: int = 0) -> np.ndarray:
    """`AnomalyAmplitude.generate`: subsequence = series[start:end] x amplitude bell."""
    return np.asarray(series)[start:end] * amplitude_bell(end - start, amplitude_factor, creeping_length)


def mean(series: np.ndarray, start: int, end: int, offset: float, creeping_length: int = 0) -> np.ndarray:
    """`AnomalyMean.generate`: subsequence = series[start:end] + offset x creeping."""
    return np.asarray(series)[start:end] + offset * creeping(end - start, creeping_length)


def platform(length: int, value: float) -> np.ndarray:
    """`AnomalyPlatform.generate`: the subsequence is the constant `value`."""
    return np.zeros(length) + value


def variance_noise(rng: np.random.Generator, length: int, variance: float, base_variance: float, base_amplitude: float,
                   creeping_length: int = 0) -> np.ndarray:
    """`AnomalyVariance.generate` (non cylinder-bell-funnel base): the noise that replaces the base noise over the
    interval. `rng` = the generation context's generator (`ctx.rng`); `generate_noise` draws N(0, variance x amplitude)."""
    variance_diff = variance - base_variance
    curve = creeping(length, creeping_length) * variance_diff + base_variance
    curve /= variance * base_amplitude
    subsequence_noise = rng.normal(0, variance * base_amplitude, length)
    return subsequence_noise * curve


# ---------------------------------------------------------------- our cells

# type -> how the kind is placed (module note); lengths in minutes
TYPES = {
    "spike_amplitude": {"kind": "amplitude", "channel": "arrivals", "frame": "window", "length": 10},
    # 1-b attempt 3: the same amplitude bell on elapsed: each row completing in minute m gets elapsed x bell(m)
    # (`realize.multiply_elapsed`, the multiplied rows themselves, no per-minute p95 matching)
    "elapsed_spike_amplitude": {"kind": "amplitude", "channel": "elapsed_p95", "frame": "window", "length": 10},
    "zero_drop_platform": {"kind": "platform", "channel": "arrivals", "frame": "window", "lengthByLevel": True},
    "sharp_drop_platform": {"kind": "platform", "channel": "arrivals", "frame": "window", "length": 10},
    "drift_mean_creep": {"kind": "mean", "channel": "elapsed_p95", "frame": "window", "length": 60, "creepingLength": 54},
    "throughput_decline_creep": {"kind": "mean", "channel": "arrivals", "frame": "window", "length": 60,
                                 "creepingLength": 54},
    # 3-b attempt 2: the decline as a multiplier (amplitude factor < 1 with creeping) instead of an added offset
    "throughput_decline_amplitude": {"kind": "amplitude", "channel": "arrivals", "frame": "window", "length": 60,
                                     "creepingLength": 54},
    # 4-a: completions only, to a low quantile of the key's training completions (arrivals unchanged)
    "completion_shortfall_platform": {"kind": "platform", "channel": "completions", "frame": "window", "length": 10},
    "feature_mismatch_variance": {"kind": "variance", "channel": "elapsed", "frame": "row", "length": 10},
    "feature_mismatch_variance_frontier": {"kind": "variance", "channel": "elapsed", "frame": "row", "length": 10},
    "feature_mismatch_platform_low": {"kind": "platform", "channel": "elapsed", "frame": "row", "length": 10},
}
# 4-b attempt 4: platform value = this quantile of the key's training S-row elapsed. Found on a tuning-day simulation
# first, re-checked on the training segment (hard / easy set there), medium picked after the results (pointChoice)
PLATFORM_LOW_Q = {"hard": 0.075, "medium": 0.05, "easy": 0.02}
# 4-b frontier probe: GutenTAG variance as a multiple of the key sigma (a smaller value = closer to normal = hard)
VARIANCE_FRONTIER_K = {"hard": 0.95, "medium": 1.0, "easy": 1.05}
VARIANCE_TYPES = frozenset({"feature_mismatch_variance", "feature_mismatch_variance_frontier"})
ROW_ELAPSED_TYPES = VARIANCE_TYPES | {"feature_mismatch_platform_low"}  # later rows of multi-row transactions


def variance_steps(event_type: str, level: str) -> float:
    """The GutenTAG `variance` parameter as a multiple of the key sigma for a variance cell's point."""
    if event_type == "feature_mismatch_variance_frontier":
        return VARIANCE_FRONTIER_K[level]
    return difficulty.SIGMA_STEPS[level]
# 4-a strength: the platform value is this quantile of the key's training completions per active minute (inside the
# usual range by construction: GR checks training p1..p99)
COMPLETION_QUANTILES = {"hard": 0.10, "medium": 0.05, "easy": 0.01}
WINDOW_TYPES = frozenset(t for t, r in TYPES.items() if r["frame"] == "window")


def event_length(event_type: str, level: str) -> int:
    recipe = TYPES[event_type]
    return difficulty.ZERO_DROP_MINUTES[level] if recipe.get("lengthByLevel") else int(recipe["length"])


def _whole(values: np.ndarray) -> np.ndarray:
    """Counts as whole rows: clipped at 0, rounded half up."""
    return np.floor(np.clip(np.asarray(values, dtype="float64"), 0, None) + 0.5)


def strength_rule(event_type: str, level: str, elapsed_mode: str = "sigma_or_multiple") -> str:
    if event_type == "spike_amplitude":
        rule = f"GutenTAG amplitude, amplitude_factor {difficulty.count_multiple(level):g} (first and last minute 1x)"
        return rule + " (below 2x: reference point, not judged)" if difficulty.is_reference_point(level, event_type) else rule
    if event_type == "elapsed_spike_amplitude":
        return ("GutenTAG amplitude on row elapsed, amplitude_factor = k (first and last minute 1x), k x key elapsed p95 "
                "median = " + difficulty.strength_rule(level, "elapsed", elapsed_mode))
    if event_type == "zero_drop_platform":
        return f"GutenTAG platform value 0 for {difficulty.ZERO_DROP_MINUTES[level]} minutes"
    if event_type == "sharp_drop_platform":
        return f"GutenTAG platform value = {difficulty.DROP_FRACTIONS[level]:.3g} x the key active-minute median"
    if event_type == "drift_mean_creep":
        return "GutenTAG mean, creeping 54 of 60 minutes, end reaches " + difficulty.strength_rule(level, "elapsed", elapsed_mode)
    if event_type == "throughput_decline_creep":
        return (f"GutenTAG mean, negative offset, creeping 54 of 60 minutes, end = {difficulty.DROP_FRACTIONS[level]:.3g}"
                " x the key active-minute median")
    if event_type == "throughput_decline_amplitude":
        return (f"GutenTAG amplitude, factor {difficulty.DROP_FRACTIONS[level]:.3g}, creeping 54 of 60 minutes (multiplier"
                " 1 -> factor)")
    if event_type == "completion_shortfall_platform":
        return f"GutenTAG platform on completions = training p{COMPLETION_QUANTILES[level] * 100:g} of the key"
    if event_type == "feature_mismatch_variance":
        return f"GutenTAG variance, new noise sd = {difficulty.SIGMA_STEPS[level]:g} x key sigma (log elapsed)"
    if event_type == "feature_mismatch_variance_frontier":
        return f"GutenTAG variance, new noise sd = {VARIANCE_FRONTIER_K[level]:g} x key sigma (log elapsed)"
    if event_type == "feature_mismatch_platform_low":
        return f"GutenTAG platform on row elapsed = training p{PLATFORM_LOW_Q[level] * 100:g} of the key's S-row elapsed"
    raise ValueError(f"unknown_gutentag_type:{event_type}")


def make_window_event(series: pd.DataFrame, plan: dict, basis: dict, elapsed_mode: str = "sigma",
                      record: dict | None = None) -> tuple[dict, pd.DataFrame]:
    """One window event of a GutenTAG type on a key's dense series (`numalogic_gen.dense_series`). `basis`: the size
    reference (`numalogic_gen.reference_basis` of the placing segment), `record`: the training basis (recorded only).
    Returns (event record, target rows: event_id, bin, the four channels with NaN = not targeted), the same layout as
    `numalogic_gen.make_event` so `realize` and the batch builder treat both alike."""
    event_type, level = plan["type"], plan["level"]
    recipe = TYPES[event_type]
    first_bin = series.attrs["first_bin"]
    start = int(plan["start_bin"]) - first_bin
    length = event_length(event_type, level)
    end = min(start + length, len(series))
    mask = np.zeros(len(series), dtype=bool)
    mask[start:end] = True
    base = numalogic_gen._filled(series)
    event = {"event_id": plan["event_id"], "adapter": plan["adapter"], "process": plan["process"], "type": event_type,
             "level": level, "generator": "gutentag", "variant": "parameters_only", "kind": recipe["kind"],
             "columns": recipe["channel"], "sign": None, "magnitude": "upstream_parameter", "seed": int(plan["seed"]),
             "target_multiple": None, "count_median": basis["countMedian"], "scale_basis": basis["basis"],
             "native_sigma": np.nan, "target_sigma": np.nan, "scaled": False, "direction_forced": False, "note": "",
             "elapsed_mode": elapsed_mode, "realized_multiple": np.nan, "x_median_elapsed": np.nan,
             "zero_minute_share": np.nan, "strength_rule": strength_rule(event_type, level, elapsed_mode),
             "trend_slope_ms": np.nan, "upstream_parameter": np.nan, "capped_minutes": 0, "g7_target_arrivals": np.nan,
             "g7_target_elapsed": np.nan,
             "source": f"{PACKAGE} {VERSION}"}
    target = pd.DataFrame(np.nan, index=series.index, columns=list(numalogic_gen.CHANNELS))
    before = series["arrivals"].to_numpy(dtype="float64")
    if event_type == "spike_amplitude":
        multiple = difficulty.count_multiple(level)
        event["target_multiple"] = multiple
        event["upstream_parameter"] = multiple
        if basis["countMedian"]:  # G7 target: the strength point x the key median every minute, not the bell itself
            event["g7_target_arrivals"] = float(multiple * basis["countMedian"])
        target.loc[mask, "arrivals"] = _whole(amplitude(before, start, end, multiple))
    elif event_type == "elapsed_spike_amplitude":
        scale = basis["scales"].get("elapsed_p95")
        steps = difficulty.elapsed_steps(scale, level, elapsed_mode) if scale is not None else np.nan
        event["target_sigma"] = steps
        median = float(np.expm1(scale.center)) if scale is not None else np.nan
        if scale is None or not np.isfinite(steps) or not median > 0:
            event["note"] += "elapsed_p95:no_reference_scale;"
        else:
            goal = float(np.expm1(scale.center + steps * scale.sigma))
            multiple = goal / median  # k: the strength point as a multiple of the key's elapsed p95 median
            event["target_multiple"] = multiple
            event["upstream_parameter"] = multiple
            event["x_median_elapsed"] = difficulty.multiple_of_median(scale, steps)
            event["g7_target_elapsed"] = goal  # G7: k x key median every minute, not the bell itself
            factor = amplitude(np.ones(len(series)), start, end, multiple)  # the upstream bell on a column of ones
            target["factor"] = np.nan
            target.loc[mask, "factor"] = factor
            current = base["elapsed_p95"].to_numpy(dtype="float64")[mask]
            target.loc[mask, "elapsed_p95"] = current * factor  # what the minute would show; realized by multiplying rows
    elif event_type == "zero_drop_platform":
        event["upstream_parameter"] = 0.0
        target.loc[mask, "arrivals"] = _whole(platform(end - start, 0.0))
    elif event_type == "sharp_drop_platform":
        fraction = difficulty.DROP_FRACTIONS[level]
        event["target_multiple"] = fraction
        if not basis["countMedian"]:
            event["note"] += "arrivals:no_count_median;"
        else:
            value = float(fraction * basis["countMedian"])
            event["upstream_parameter"] = value
            event["g7_target_arrivals"] = value  # G7 target: the fraction x the key median every minute
            level_value = _whole(platform(end - start, value))
            current = before[start:end]
            event["capped_minutes"] = int((current < level_value).sum())
            if not level_value.any():
                event["note"] += "platform_rounds_to_zero;"
            target.loc[mask, "arrivals"] = np.minimum(current, level_value)
    elif event_type == "throughput_decline_creep":
        fraction = difficulty.DROP_FRACTIONS[level]
        event["target_multiple"] = fraction
        if not basis["countMedian"]:
            event["note"] += "arrivals:no_count_median;"
        else:
            offset = float((fraction - 1.0) * basis["countMedian"])  # the flat end reaches fraction x key median
            event["upstream_parameter"] = offset
            event["g7_target_arrivals"] = float(fraction * basis["countMedian"])  # G7 end target (the flat end)
            values = _whole(mean(before, start, end, offset, min(int(recipe["creepingLength"]), end - start)))
            current = before[start:end]
            event["capped_minutes"] = int((current < values).sum())  # a decline never adds rows
            target.loc[mask, "arrivals"] = np.minimum(current, values)
    elif event_type == "throughput_decline_amplitude":
        fraction = difficulty.DROP_FRACTIONS[level]
        event["target_multiple"] = fraction
        event["upstream_parameter"] = fraction
        if basis["countMedian"]:
            event["g7_target_arrivals"] = float(fraction * basis["countMedian"])  # G7 end target
        else:
            event["note"] += "arrivals:no_count_median;"
        values = _whole(amplitude(before, start, end, fraction, min(int(recipe["creepingLength"]), end - start - 1)))
        current = before[start:end]
        event["capped_minutes"] = int((current < values).sum())
        target.loc[mask, "arrivals"] = np.minimum(current, values)
    elif event_type == "completion_shortfall_platform":
        low = (basis.get("completionsQuantiles") or {}).get(level)
        if low is None or not np.isfinite(low):
            event["note"] += "completions:no_training_quantile;"
        else:
            value = float(np.floor(low + 0.5))
            event["upstream_parameter"] = value
            done = series["completions"].to_numpy(dtype="float64")[start:end]
            event["capped_minutes"] = int((done < value).sum())  # never adds completions
            target.loc[mask, "completions"] = np.minimum(done, _whole(platform(end - start, value)))
    elif event_type == "drift_mean_creep":
        scale = basis["scales"].get("elapsed_p95")
        steps = difficulty.elapsed_steps(scale, level, elapsed_mode)
        event["target_sigma"] = steps
        if scale is None or not np.isfinite(steps):
            event["note"] += "elapsed_p95:no_reference_scale;"
        else:
            event["x_median_elapsed"] = difficulty.multiple_of_median(scale, steps)
            offset = float(np.expm1(scale.center + steps * scale.sigma) - np.expm1(scale.center))
            event["upstream_parameter"] = offset
            event["g7_target_elapsed"] = float(np.expm1(scale.center + steps * scale.sigma))  # G7 end: k x key median
            values = mean(base["elapsed_p95"].to_numpy(dtype="float64"), start, end, offset,
                          min(int(recipe["creepingLength"]), end - start))
            target.loc[mask, "elapsed_p95"] = np.clip(values, 0, None)
        event["scaled"] = True
    else:
        raise ValueError(f"not_a_window_type:{event_type}")
    if recipe["channel"] == "arrivals" and mask.any():
        planned = target["arrivals"].to_numpy()[mask]
        before_counts = before[mask]
        after_counts = np.where(np.isnan(planned), before_counts, planned)
        event["realized_multiple"] = float(after_counts.sum() / before_counts.sum()) if before_counts.sum() else np.nan
        if event_type in ("zero_drop_platform", "sharp_drop_platform"):
            event["zero_minute_share"] = float(np.mean(after_counts == 0))
    numalogic_gen.record_values(event, basis, record)
    changed = False
    for channel in numalogic_gen.CHANNELS:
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


def variance_log_values(rng: np.random.Generator, count: int, center: float, sigma: float, steps: float) -> np.ndarray:
    """New log elapsed values of `count` rows: key log median + the GutenTAG variance noise with variance = steps x
    sigma, base variance = sigma, amplitude 1 and no creeping (the noise the upstream call puts in place of the base
    noise)."""
    return center + variance_noise(rng, int(count), float(steps * sigma), float(sigma), 1.0, 0)
