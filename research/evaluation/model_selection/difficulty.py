"""Difficulty definitions (fixed before any model run) and the 'times the median' conversion table.

sigma = 1.4826 x MAD of the key's normal distribution (adapter_type when the key has too few values), counts and
elapsed in log1p space, floor 0.05 (same as the server elapsed MAD floor). Fail rate is linear with floor 0.01
(server ratio floor). Levels: Hard / Medium / Easy.
Count spikes are multiples, not sigma: x1.5 / x2 / x5 of the key's median arrivals over active training minutes
(arrivals >= 1); the partial-drop reference cell is half of that median. The elapsed part of a count+elapsed spike stays
in sigma. All reference values come from the training segment (key, else its adapter_type).
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Iterable, Mapping, Sequence

import numpy as np
import pandas as pd

MAD_SCALE = 1.4826
SIGMA_FLOOR = 0.05
RATIO_FLOOR = 0.01
MIN_VALUES_FOR_KEY = 30
LEVELS = ("hard", "medium", "easy")
SIGMA_STEPS = {"hard": 2.0, "medium": 3.0, "easy": 5.0}
ZERO_DROP_MINUTES = {"hard": 3, "medium": 10, "easy": 30}
COUNT_LOSS = {"hard": 0.05, "medium": 0.20, "easy": 0.50}
COUNT_MULTIPLES = {"hard": 1.5, "medium": 2.0, "easy": 5.0}
PARTIAL_DROP_MULTIPLE = 0.5

# type -> how the level is defined (design table, section 3.3)
TABLE = {
    "sudden_spike_count": {"value": "arrivals per minute vs median of active training minutes", "levels": COUNT_MULTIPLES,
                           "unit": "multiple", "lengthMinutes": 10},
    "sudden_spike_count_elapsed": {"value": "arrivals (multiple) and elapsed p95 per minute (log1p sigma)",
                                   "levels": {"arrivals": COUNT_MULTIPLES, "elapsed_p95": SIGMA_STEPS},
                                   "unit": "multiple|sigma", "lengthMinutes": 10},
    "gradual_drift": {"value": "elapsed p95 reached at the end of a linear ramp (log1p)", "levels": SIGMA_STEPS, "unit": "sigma",
                      "lengthMinutes": 60, "delay": "first alert minus start"},
    "zero_drop": {"value": "length of the full stop", "levels": ZERO_DROP_MINUTES, "unit": "minutes", "depth": "full stop",
                  "reference": {"partial_drop": {"multiple": PARTIAL_DROP_MULTIPLE}}},
    "feature_mismatch_row": {"value": "elapsed shift with other values unchanged; count loss vs usual",
                             "levels": {"elapsed_sigma": SIGMA_STEPS, "count_loss": COUNT_LOSS}, "unit": "sigma|fraction",
                             "adbenchDependency": "single cell, no strength knob"},
    "feature_mismatch_window": {"value": "completions and fail rate (arrivals unchanged)", "levels": SIGMA_STEPS, "unit": "sigma",
                                "lengthMinutes": 10},
}


@dataclass(frozen=True)
class Scale:
    center: float  # median in transformed space
    sigma: float  # max(1.4826 MAD, floor)
    raw_sigma: float
    basis: str  # 'key' | 'adapter' | 'none'
    n: int


def robust_scale(values: Iterable[float], *, log: bool = True, floor: float = SIGMA_FLOOR) -> Scale | None:
    array = np.asarray(list(values), dtype="float64")
    array = array[np.isfinite(array)]
    if log:
        array = np.log1p(np.clip(array, 0, None))
    if not len(array):
        return None
    center = float(np.median(array))
    raw = MAD_SCALE * float(np.median(np.abs(array - center)))
    return Scale(center, max(raw, floor), raw, "key", int(len(array)))


def key_scale(key_values: Sequence[float], adapter_values: Sequence[float], *, log: bool = True,
              floor: float = SIGMA_FLOOR, min_values: int = MIN_VALUES_FOR_KEY) -> Scale | None:
    """Key scale, adapter scale when the key has fewer than `min_values` finite values."""
    finite = [v for v in key_values if v is not None and math.isfinite(v)]
    if len(finite) >= min_values:
        return robust_scale(finite, log=log, floor=floor)
    fallback = robust_scale(adapter_values, log=log, floor=floor)
    if fallback is None:
        return None
    return Scale(fallback.center, fallback.sigma, fallback.raw_sigma, "adapter", fallback.n)


def shifted_value(scale: Scale, steps: float, *, log: bool = True) -> float:
    """Value at center + steps x sigma, back in original units."""
    point = scale.center + steps * scale.sigma
    return float(np.expm1(point)) if log else float(point)


def multiple_of_median(scale: Scale, steps: float) -> float | None:
    """expm1(m + k sigma) / expm1(m) — how many times the median (log1p scales only)."""
    base = float(np.expm1(scale.center))
    return None if base <= 0 else float(np.expm1(scale.center + steps * scale.sigma) / base)


ELAPSED_MODES = ("sigma", "sigma_or_multiple")
ELAPSED_MULTIPLES = {"hard": 2.0, "medium": 3.0, "easy": 5.0}


def steps_for_multiple(scale: Scale, multiple: float) -> float | None:
    """sigma distance (log1p) at which the value is `multiple` x the median: inverse of `multiple_of_median`."""
    base = float(np.expm1(scale.center))
    if base <= 0:
        return None
    # the tiny upward nudge keeps the round trip `multiple_of_median(steps)` at or above `multiple` despite float error
    return float((np.log1p(multiple * base) - scale.center) / scale.sigma) * (1 + 1e-12)


def elapsed_steps(scale: Scale | None, level: str, mode: str = "sigma") -> float:
    """Elapsed difficulty of a level as a sigma distance (protocol `difficulty.elapsedDifficulty.mode`):
    - 'sigma': +2 / +3 / +5 sigma (Hard / Medium / Easy); events below 2x the median are marked not claimable (D11)
    - 'sigma_or_multiple': the larger of +k sigma and the distance that reaches 2x / 3x / 5x the median
    The multiple reached is `multiple_of_median(scale, steps)` either way (recorded per event)."""
    if mode not in ELAPSED_MODES:
        raise ValueError("invalid_elapsed_mode")
    steps = SIGMA_STEPS[level]
    if mode == "sigma" or scale is None:
        return steps
    needed = steps_for_multiple(scale, ELAPSED_MULTIPLES[level])
    return steps if needed is None else max(steps, needed)


def target_factor(scale: Scale, steps: float, current: float) -> float:
    """Multiplier that moves `current` (original units) to center + steps sigma; at least 1."""
    target = shifted_value(scale, steps)
    return max(1.0, target / current) if current > 0 else float("nan")


def conversion_table(groups: Mapping[str, Sequence[float]], *, log: bool = True, floor: float = SIGMA_FLOOR,
                     steps: Sequence[float] = (2.0, 3.0, 5.0)) -> pd.DataFrame:
    """Per group: median, sigma, x-median multiple and exceedance share at +k sigma (validation uses exceedance,
    not the median/MAD that defined the level)."""
    records = []
    for name, values in groups.items():
        array = np.asarray(values, dtype="float64")
        array = array[np.isfinite(array)]
        scale = robust_scale(array, log=log, floor=floor)
        if scale is None:
            continue
        record = {"group": name, "n": scale.n, "median": float(np.expm1(scale.center)) if log else scale.center,
                  "sigma": scale.sigma, "sigmaRaw": scale.raw_sigma, "floored": scale.raw_sigma < floor}
        for k in steps:
            point = shifted_value(scale, k, log=log)
            record[f"x_median_{k:g}"] = multiple_of_median(scale, k) if log else None
            record[f"value_{k:g}"] = point
            record[f"exceed_{k:g}"] = float((array > point).mean())
        records.append(record)
    return pd.DataFrame(records)


def active_count_median(arrivals: Iterable[float]) -> float | None:
    """Median arrivals over minutes with at least one arrival (the base of the count multiples)."""
    array = np.asarray(list(arrivals), dtype="float64")
    array = array[np.isfinite(array) & (array >= 1)]
    return float(np.median(array)) if len(array) else None


def count_shift(median: float, multiple: float) -> float:
    """log1p distance from the median to multiple x median (size used to rescale a count deviation)."""
    return float(abs(np.log1p(multiple * median) - np.log1p(median)))


def gradual_ramp(scale: Scale, steps: float, length: int) -> np.ndarray:
    """Per-minute multipliers of a linear ramp in log1p space reaching +steps sigma at the last minute."""
    reach = steps * scale.sigma
    return np.exp(reach * (np.arange(1, length + 1) / length))


def main() -> None:
    """Print the difficulty definitions; with --values <parquet> --group <col> --value <col> also the conversion table."""
    import argparse
    import json

    parser = argparse.ArgumentParser(description="difficulty table")
    parser.add_argument("--values", help="parquet with one row per normal unit")
    parser.add_argument("--group")
    parser.add_argument("--value")
    args = parser.parse_args()
    print(json.dumps(describe(), ensure_ascii=False, indent=1))
    if args.values:
        frame = pd.read_parquet(args.values)
        groups = {str(name): group[args.value].to_numpy() for name, group in frame.groupby(args.group)}
        print(conversion_table(groups).to_string(index=False))


def describe() -> dict:
    return {"madScale": MAD_SCALE, "sigmaFloor": SIGMA_FLOOR, "ratioFloor": RATIO_FLOOR, "levels": list(LEVELS),
            "sigmaSteps": SIGMA_STEPS, "zeroDropMinutes": ZERO_DROP_MINUTES, "countLoss": COUNT_LOSS, "types": TABLE,
            "minValuesForKeyScale": MIN_VALUES_FOR_KEY,
            "notes": ["delay-type cells below 2x the median are reported as sensitivity only (not performance claims)",
                      "statistics used to set strength (median, MAD) are not reused to validate it; use exceedance shares"]}
if __name__ == "__main__":
    main()
