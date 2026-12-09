"""Injection batches: made once per (split plan, seed, segment) and read by every model, so all models see the same
injected data.

- A cell = (generator, type, level[, input, variant]). Cells are injected SEPARATELY (design 3.3): each batch holds
  events of one cell only, and one batch adds at most `ratioOfScorableKeyMinutes` (1%) of the segment's scorable
  (key, minute) units; a cell gets as many batches as it needs to reach `minEventsPerCell` (30) events
- A batch is an independent copy of the segment: realize the events on the rows of the event keys, then recompute
  only what can change — window ticks whose window touches a changed minute bin, and row inputs of changed rows and
  of rows whose predecessor changed. The batch stores these "patch" units; everything else is the clean segment
- Window labels: tick t is injected when its window [t-W, t) overlaps the event interval (protocol); a tick whose
  window changed but that is not labelled is `excluded` (touched). Row labels: rows the injection changed or cloned;
  rows changed only through their predecessor (input B) are `excluded` (indirect)
- Event positions are drawn from the segment's ready ticks before any model runs
"""
from __future__ import annotations

import hashlib
import json
import math
import subprocess
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence

import numpy as np
import pandas as pd

from . import _paths, dataset, difficulty, events, realize, windows
from .generators import adbench, local_benchmark, numalogic_gen

_paths.ensure()
import trend_aggregation as ta  # noqa: E402

LEVELS = ("hard", "medium", "easy")
WINDOW_TYPES = ("sudden_spike_count", "sudden_spike_count_elapsed", "zero_drop", "gradual_drift")
DELAY_TYPES = frozenset({"sudden_spike_count_elapsed", "gradual_drift", "feature_mismatch_elapsed", "p02_delay",
                         "gradual_degradation"})
STRUCTURAL_TYPES = frozenset({"zero_drop", "sudden_spike_count", "input_stop", "time_burst"})  # row frame sees nothing
LOCAL_SCENARIOS = {"time_burst": "sudden_spike_count", "input_stop": "zero_drop", "gradual_degradation": "gradual_drift"}
# generator-specific type -> the design type it stands for (cross-generator comparisons, RQ tables)
DESIGN_TYPES = {**LOCAL_SCENARIOS, "feature_mismatch_elapsed": "feature_mismatch", "p02_delay": "feature_mismatch",
                "adbench_dependency": "feature_mismatch"}
FEATURE_MISMATCH_LENGTH = 10
DELAY_MIN_MULTIPLE_FOR_CLAIMS = 2.0  # protocol injection.delayMinMultipleForClaims (D11; a test checks they agree)
MAX_BATCH_ATTEMPTS = 3  # protocol injection.maxBatchAttempts: a batch failing this many runs makes its cell a final gap
P02_SEVERITY = {"hard": 1, "medium": 2, "easy": 3}  # server profile delay multipliers 1.5 / 2 / 3


@dataclass(frozen=True)
class Cell:
    generator: str  # numalogic | local_benchmark | custom | adbench | server_p02 | row_effect
    type: str
    level: str
    input: str | None = None  # adbench only: the row input the anomaly vectors live in
    variant: str = "original"

    @property
    def id(self) -> str:
        parts = [self.generator, self.type, self.level]
        if self.input:
            parts += [self.input, self.variant]
        elif self.variant == "native":
            parts.append("native")
        return "/".join(parts)

    @property
    def length(self) -> int:
        if self.generator in ("custom", "adbench", "server_p02", "row_effect"):
            return FEATURE_MISMATCH_LENGTH
        return events.event_length(self.type, self.level)


def default_cells(protocol: Mapping, *, inputs: Sequence[str] = ("A", "B"), include: Sequence[str] | None = None) -> list[Cell]:
    """Every cell of the design. `include` = generator names to keep (None = all)."""
    cells = [Cell("numalogic", t, level) for t in WINDOW_TYPES for level in LEVELS]
    cells += [Cell("numalogic", "partial_drop", "half", variant="reference"),
              Cell("numalogic", "feature_mismatch_window", "medium", variant="fixed_value"),
              # plan 3.6: Numalogic's own size kept ("public generator as is"), one reference cell, not a claim cell
              Cell("numalogic", "sudden_spike_count_elapsed", "medium", variant="native")]
    cells += [Cell("custom", "feature_mismatch_elapsed", level, variant="custom") for level in LEVELS]
    cells += [Cell("local_benchmark", s, level, variant="custom") for s in LOCAL_SCENARIOS for level in LEVELS]
    cells += [Cell("server_p02", "p02_delay", level, variant="relaxed_parent") for level in LEVELS]
    cells += [Cell("row_effect", "count_loss", "medium", variant="fixed_value")]
    for mode in protocol["injection"]["adbench"]["modes"]:
        for kind in inputs:
            if not (mode == "dependency" and kind == "A"):  # input A: fewer than two moving columns (measured)
                cells.append(Cell("adbench", f"adbench_{mode}", "single", kind, "moving_only"))
            if kind == "A" and not (mode == "dependency"):  # see SKIPPED_CELLS
                cells.append(Cell("adbench", f"adbench_{mode}", "single", kind, "fixed_value"))
    if include is not None:
        cells = [c for c in cells if c.generator in set(include)]
    return cells


def skipped_cells(inputs: Sequence[str] = ("A", "B")) -> dict[str, str]:
    """Design cells that are not built, with the reason (recorded in the run settings, never retried)."""
    out = {}
    if "A" in inputs:
        out[Cell("adbench", "adbench_dependency", "single", "A", "fixed_value").id] = (
            "copula fit refuses the constant columns of input A (every column is injected in fixed_value); "
            "a not-claimed reference cell")
    return out


def claim_flags(cell: Cell, x_median: float | None) -> tuple[bool, str]:
    """(usable for performance claims and RQ judgments, reason). Structural cells stay claimable here — RQ1/RQ2 drop
    them in `aggregate` (they are still valid inside one frame, e.g. RQ5 window)."""
    if cell.variant in ("fixed_value", "reference") or cell.type in ("partial_drop", "count_loss"):
        return False, "fixed_value_or_reference"
    if cell.variant == "native":
        return False, "public_generator_native"
    if cell.generator == "adbench" and cell.type != "adbench_dependency":
        return False, "robustness_only"
    if cell.type in DELAY_TYPES and (x_median is None or not math.isfinite(x_median)
                                     or x_median < DELAY_MIN_MULTIPLE_FOR_CLAIMS):
        return False, "d11_below_2x"
    return True, ""


def placeable_ticks(base: dataset.Base, segment: str) -> pd.DataFrame:
    """Ticks events can be placed on: the segment's evaluable ticks (`Base.evaluable_ticks`, the same rule as the clean
    window units)."""
    return base.evaluable_ticks(segment)


def elapsed_mode(protocol: Mapping) -> str:
    """Elapsed difficulty mode of the run (protocol `difficulty.elapsedDifficulty.mode`; the user picks it)."""
    return protocol.get("difficulty", {}).get("elapsedDifficulty", {}).get("mode", "sigma")


def _seed(*parts: Any) -> int:
    return int.from_bytes(hashlib.sha256("|".join(map(str, parts)).encode()).digest()[:4], "big")


def plan_batches(ready: pd.DataFrame, cell: Cell, *, seed: int, ratio: float, per_cell: int, guard: int) -> list[pd.DataFrame]:
    """Event plans of one cell: per batch at most ratio x scorable units / event length events, enough batches for
    `per_cell` events in total (spread evenly over the batches)."""
    cap = batch_cap(ready, cell, ratio)
    count = max(1, math.ceil(per_cell / cap))
    each = math.ceil(per_cell / count)
    return [plan_one(ready, cell, seed=seed, batch=batch, count=each, cap=cap, guard=guard) for batch in range(count)]


def batch_cap(ready: pd.DataFrame, cell: Cell, ratio: float) -> int:
    scorable = int(ready["not_ready"].isna().sum())
    return max(1, int(round(ratio * scorable / cell.length)))


def plan_one(ready: pd.DataFrame, cell: Cell, *, seed: int, batch: int, count: int, cap: int, guard: int) -> pd.DataFrame:
    plan = events.plan_events(ready, [(cell.type, cell.level)], ratio=0.0, seed=_seed(seed, cell.id, batch), guard=guard,
                              min_per_cell=min(count, cap))
    plan["event_id"] = [f"{e}-{_seed(cell.id, batch) % 10_000:04d}" for e in plan["event_id"]]
    plan["magnitude"] = "native" if cell.variant == "native" else "rescaled"
    plan.attrs.update(batch=batch, cap=cap, requested=min(count, cap))
    return plan


# ---------------------------------------------------------------- realization per generator

_KEY_INDEX: dict[int, tuple[pd.DataFrame, dict]] = {}


def _key_rows(rows: pd.DataFrame, keys: Iterable[tuple[str, str]]) -> pd.DataFrame:
    """Rows of the given (adapter, process) keys, in their original order. The per-key row index of a frame is built
    once and reused (the segment frames are shared by every batch)."""
    entry = _KEY_INDEX.get(id(rows))
    if entry is None or entry[0] is not rows:
        if len(_KEY_INDEX) >= 8:
            _KEY_INDEX.clear()
        entry = (rows, rows.groupby(["adapter", "process"], sort=False).indices)
        _KEY_INDEX[id(rows)] = entry
    parts = [entry[1][k] for k in set(keys) if k in entry[1]]
    return rows.iloc[np.sort(np.concatenate(parts))] if parts else rows.iloc[0:0]


@dataclass
class Realization:
    events: pd.DataFrame  # one row per kept event with cell metadata
    rows: pd.DataFrame  # realized rows of the event keys (prepared format)
    removed: pd.DataFrame
    overrides: dict[str, pd.DataFrame] = field(default_factory=dict)  # input -> uid-indexed feature values (adbench)
    log: dict = field(default_factory=dict)


def _changed(entry: Mapping) -> bool:
    return any(entry.get(k, 0) for k in ("cloned", "removed", "elapsedScaled", "completionsDelayed", "failuresSet"))


def realize_window_targets(rows: pd.DataFrame, event_table: pd.DataFrame, targets: pd.DataFrame, seed: int) -> Realization:
    subset = _key_rows(rows, zip(event_table["adapter"], event_table["process"]))
    done = realize.realize(subset, event_table, targets, seed=seed)
    changed = {e["event_id"] for e in done.log if _changed(e)}
    gap = realize.realized_gap(done.rows, event_table, targets) if len(event_table) else pd.DataFrame()
    log = {"realize": done.log, "unrealizedEvents": sorted(set(event_table["event_id"]) - changed),
           "gap": gap.to_dict("records") if len(gap) else []}
    return Realization(event_table[event_table["event_id"].isin(changed)].reset_index(drop=True), done.rows, done.removed,
                       log=log)


def realize_feature_mismatch(rows: pd.DataFrame, plan: pd.DataFrame, scales: Mapping, level: str,
                             elapsed_mode: str = "sigma") -> Realization:
    records = []
    for item in plan.itertuples(index=False):
        scale = dataset.scale_for(scales, item.adapter, item.process)
        if scale is None:
            continue
        steps = difficulty.elapsed_steps(scale, level, elapsed_mode)
        records.append({"event_id": item.event_id, "adapter": item.adapter, "process": item.process,
                        "start_bin": int(item.start_bin), "end_bin": int(item.start_bin) + FEATURE_MISMATCH_LENGTH - 1,
                        "log_shift": steps * scale.sigma, "x_median": difficulty.multiple_of_median(scale, steps),
                        "scale_basis": scale.basis, "target_sigma": steps})
    table = pd.DataFrame(records)
    if not len(table):
        return Realization(table, rows.iloc[0:0], rows.iloc[0:0])
    subset = _key_rows(rows, zip(table["adapter"], table["process"]))
    changed, log = realize.shift_elapsed(subset, table)
    kept = {entry["event_id"] for entry in log if entry["elapsedShifted"]}
    return Realization(table[table["event_id"].isin(kept)].reset_index(drop=True), changed, rows.iloc[0:0],
                       log={"shift": log})


def realize_row_effect(rows: pd.DataFrame, plan: pd.DataFrame, loss: float) -> Realization:
    table = plan.assign(end_bin=plan["start_bin"] + FEATURE_MISMATCH_LENGTH - 1, kind="count_loss", value=loss,
                        max_rows=10 ** 9)
    subset = _key_rows(rows, zip(table["adapter"], table["process"]))
    subset = subset[subset["status"] == "S"]
    changed = realize.apply_row_effects(subset, table, seed=0)
    kept = set(changed.loc[changed["injected"], "event_id"])
    return Realization(table[table["event_id"].isin(kept)].reset_index(drop=True), changed, rows.iloc[0:0])


def realize_p02(rows: pd.DataFrame, plan: pd.DataFrame, fit: Mapping, level: str, seed: int) -> Realization:
    from trainer import synthetic_profiles as profiles

    profile = profiles.PROFILES["esb-process-research-v1"]
    subset = _key_rows(rows, zip(plan["adapter"], plan["process"]))
    frame = subset.copy()
    records, summary = [], []
    for item in plan.itertuples(index=False):
        end = int(item.start_bin) + FEATURE_MISMATCH_LENGTH - 1
        inside = frame[(frame["adapter"] == item.adapter) & (frame["process"] == item.process)
                       & (frame["start_bin"] >= item.start_bin) & (frame["start_bin"] <= end) & frame["event_id"].isna()]
        out = local_benchmark._relaxed_delay(inside, fit, profile, severity=P02_SEVERITY[level], seed=seed,
                                             target_rows=len(inside))
        if len(out["changes"]):
            frame = local_benchmark.apply_server_changes(frame, out["changes"], item.event_id)
            multiplier = out["summary"]["delayMultiplier"]
            records.append({"event_id": item.event_id, "adapter": item.adapter, "process": item.process,
                            "start_bin": int(item.start_bin), "end_bin": end, "x_median": float(multiplier),
                            "delay_multiplier": float(multiplier)})
        summary.append(out["summary"])
    frame["injected"] = frame["event_id"].notna()
    return Realization(pd.DataFrame(records), frame, rows.iloc[0:0], log={"p02": summary})


ADBENCH_MAX_ROWS_PER_EVENT = 20
ADBENCH_VECTOR_MARGIN = 3  # vectors drawn per needed row: vectors that cannot be a real row are discarded (counted)
ADBENCH_RETRY_FACTORS = (8, 20, 50)  # larger draws when more were discarded (up to 50 vectors per row, then the batch fails)
TIME_COLUMNS = ("elapsed_ms", "elapsed_key_centered", "predecessor_gap_ms", "no_predecessor")


def adbench_rows(rows: pd.DataFrame, plan: pd.DataFrame, matrix: pd.DataFrame,
                 max_rows: int = ADBENCH_MAX_ROWS_PER_EVENT) -> list[tuple[str, np.ndarray]]:
    """Rows of each ADBench interval event (key, [start, start + 10)): scored S rows of the key that START in the
    interval and have a feature vector, at most `max_rows` of them (seeded by the event id; a busy key has thousands of
    rows in 10 minutes and the copula sampler slows down with the count). Returns [(event_id, uids)]; the number of
    rows in the interval before the cap is in `adbench_rows.last_counts` (event_id -> count)."""
    out, counts = [], {}
    subset = _key_rows(rows, zip(plan["adapter"], plan["process"]))
    subset = subset[(subset["status"] == "S").to_numpy() & subset["uid"].isin(matrix.index).to_numpy()]
    for item in plan.itertuples(index=False):
        end = int(item.start_bin) + FEATURE_MISMATCH_LENGTH - 1
        mask = ((subset["adapter"] == item.adapter) & (subset["process"] == item.process)
                & (subset["start_bin"] >= item.start_bin) & (subset["start_bin"] <= end))
        uids = subset.loc[mask.to_numpy(), "uid"].to_numpy(dtype=np.int64)
        counts[item.event_id] = int(len(uids))
        if len(uids) > max_rows:
            uids = np.sort(np.random.default_rng(_seed(item.event_id)).choice(uids, size=max_rows, replace=False))
        out.append((item.event_id, uids))
    adbench_rows.last_counts = counts
    return out


def place_adbench(rows: pd.DataFrame, plan: pd.DataFrame, matrix: pd.DataFrame, anomalies: np.ndarray,
                  injected_columns: Sequence[int], state: Mapping) -> Realization:
    """Design 3.5 item 4 (ADBench Dependency etc. as an interval event, same key, 10 minutes): the rows of the interval
    take the anomaly vectors in the injected (moving) columns; every other column keeps the row's own value.

    Time-derived columns are not written as numbers but turned into row times, and the row inputs are then recomputed
    from the rows (the same path as every other injection), so both frames see the same row and the vector stays a
    possible row:
    - elapsed: one processing time per row, from the injected `elapsed_ms` (adapter-centred: + adapter median) or, when
      only `elapsed_key_centered` is injected, from that (+ key median); END = START + elapsed. `elapsed_key_centered`
      is therefore recomputed from the same elapsed (the two columns always mean the same processing time)
    - predecessor gap: applied only to a row that has a predecessor (START moves by new gap - old gap, END keeps the
      elapsed); a row without one keeps gap 0 and `no_predecessor` = 1 (the injected gap is ignored, counted)
    - a vector giving a negative elapsed, or a negative gap for a row with a predecessor, is discarded and the next
      vector is used (counted as `vectorsDiscarded`); `anomalies` must hold enough vectors
    - other injected columns (counts, ratios: input A fixed_value variant) are written as values (`overrides`)"""
    columns = list(matrix.columns)
    injected = [columns[i] for i in injected_columns]
    time_injected = [c for c in injected if c in TIME_COLUMNS]
    value_columns = [c for c in injected if c not in TIME_COLUMNS]
    per_event = adbench_rows(rows, plan, matrix)
    in_interval = dict(adbench_rows.last_counts)
    subset = _key_rows(rows, zip(plan["adapter"], plan["process"])).copy()
    by_uid = pd.Series(subset.index, index=subset["uid"].to_numpy())
    adapter_median = state["groupMedians"].get("elapsed_ms", {})
    key_median, adapter_elapsed = state["keyElapsedMedian"], state["adapterElapsedMedian"]
    position = {name: columns.index(name) for name in columns}
    overrides, records, cursor = [], [], 0
    counts = {"vectorsDiscarded": 0, "negativeElapsedDiscarded": 0, "negativeGapDiscarded": 0,
              "gapIgnoredNoPredecessor": 0, "rowsRetimed": 0}
    for (event_id, uids), item in zip(per_event, plan.itertuples(index=False)):
        if not len(uids):
            continue
        clean = matrix.loc[uids]
        override_rows, placed = [], []
        for uid in uids:
            row = subset.loc[by_uid[uid]]
            base_values = clean.loc[uid]
            has_predecessor = "no_predecessor" in columns and base_values["no_predecessor"] == 0
            while True:
                if cursor >= len(anomalies):
                    raise ValueError("not_enough_anomalies")
                vector = anomalies[cursor]
                cursor += 1
                elapsed = float(row["elapsed_ms"])
                if "elapsed_ms" in time_injected:
                    elapsed = float(vector[position["elapsed_ms"]]) + float(adapter_median.get(row["adapter"], np.nan))
                elif "elapsed_key_centered" in time_injected:
                    reference = key_median.get((row["adapter"], row["process"]), adapter_elapsed.get(row["adapter"], np.nan))
                    elapsed = float(vector[position["elapsed_key_centered"]]) + float(reference)
                if not np.isfinite(elapsed) or elapsed < 0:
                    counts["vectorsDiscarded"] += 1
                    counts["negativeElapsedDiscarded"] += 1
                    continue
                shift_ms = 0.0
                if "predecessor_gap_ms" in time_injected:
                    if has_predecessor:
                        gap = float(vector[position["predecessor_gap_ms"]])
                        if not np.isfinite(gap) or gap < 0:
                            counts["vectorsDiscarded"] += 1
                            counts["negativeGapDiscarded"] += 1
                            continue
                        shift_ms = gap - float(base_values["predecessor_gap_ms"])
                    else:
                        counts["gapIgnoredNoPredecessor"] += 1
                break
            index = by_uid[uid]
            if time_injected:
                start = subset.at[index, "startTime"] + pd.to_timedelta(round(shift_ms), unit="ms")
                subset.at[index, "startTime"] = start
                subset.at[index, "endTime"] = start + pd.to_timedelta(round(elapsed), unit="ms")
                counts["rowsRetimed"] += 1
            if value_columns:
                override_rows.append([float(vector[position[c]]) for c in value_columns])
            placed.append(index)
        index = np.asarray(placed)
        if time_injected:
            realize._refresh_bins(subset, index)
            realize._mark(subset, index, event_id, "endTime")
            if "predecessor_gap_ms" in time_injected:
                realize._mark(subset, index, event_id, "startTime")
        if value_columns:
            overrides.append(pd.DataFrame(override_rows, index=uids, columns=value_columns))
            realize._mark(subset, index, event_id, "features")
        records.append({"event_id": event_id, "adapter": item.adapter, "process": item.process,
                        "start_bin": int(item.start_bin), "end_bin": int(item.start_bin) + FEATURE_MISMATCH_LENGTH - 1,
                        "rows": int(len(uids)), "rows_in_interval": in_interval.get(event_id, int(len(uids))),
                        "rows_capped": in_interval.get(event_id, 0) > ADBENCH_MAX_ROWS_PER_EVENT,
                        "max_rows_per_event": ADBENCH_MAX_ROWS_PER_EVENT})
    subset["injected"] = subset["event_id"].notna()
    table = pd.DataFrame(records)
    over = pd.concat(overrides) if overrides else pd.DataFrame(columns=value_columns)
    return Realization(table, subset, rows.iloc[0:0], overrides={"_": over},
                       log={"rowsPlaced": int(sum(len(u) for _, u in per_event)), "vectorsUsed": cursor, **counts,
                            "timeColumns": time_injected, "valueColumns": value_columns,
                            "recomputedFromRows": [c for c in TIME_COLUMNS if c in columns]})


# ---------------------------------------------------------------- patch units

@dataclass
class Patch:
    window: pd.DataFrame  # ticks recomputed for the batch: not_ready, values, z, injected, excluded
    sequences: np.ndarray  # (len(window ready), W, 4)
    window_removed: pd.DataFrame  # (adapter, process, tick) clean units this batch replaces or removes
    rows: dict[str, pd.DataFrame]  # input -> uid-indexed features + meta (injected, excluded)
    rows_removed: dict[str, np.ndarray]  # input -> clean uids this batch replaces or removes
    info: dict = field(default_factory=dict)


def _label_ticks(table: pd.DataFrame, event_table: pd.DataFrame, lookback: int) -> np.ndarray:
    injected = np.zeros(len(table), dtype=bool)
    if not len(table) or not len(event_table):
        return injected
    by_key = table.groupby(["adapter", "process"]).indices
    ticks = table["tick"].to_numpy(dtype=np.int64)
    for event in event_table.itertuples(index=False):
        rows = by_key.get((event.adapter, event.process))
        if rows is None:
            continue
        inside = (ticks[rows] > int(event.start_bin)) & (ticks[rows] - lookback <= int(event.end_bin))
        injected[rows[inside]] = True
    return injected


def window_patch(base: dataset.Base, segment: str, realized: Realization) -> tuple[pd.DataFrame, np.ndarray, pd.DataFrame]:
    lookback = base.lookback
    keys = set(zip(realized.events["adapter"], realized.events["process"])) if len(realized.events) else set()
    if not keys:
        empty = pd.DataFrame(columns=["adapter", "process", "tick"])
        return empty, np.zeros((0, lookback, 4), np.float32), empty
    frame = _key_rows(base.frame, keys)
    # minutes any changed row touches, before or after the change (clones and removed rows included); every bin of
    # [low - W - 1, high + W + 1] is complete when all rows starting or ending there are kept, which covers each window
    # of the ticks the change can reach
    changed = realized.rows[realized.rows["event_id"].notna()]
    originals = frame[frame["uid"].isin(changed["uid"]).to_numpy()]
    spans = [part[column].to_numpy(dtype=np.int64) for part in (changed, originals, realized.removed)
             if len(part) for column in ("start_bin", "end_bin")]
    # event intervals too: their labelled ticks are patch units (below), so their windows must be complete
    spans += [np.arange(int(a), int(b) + 1, dtype=np.int64)
              for a, b in zip(realized.events["start_bin"], realized.events["end_bin"])]
    values = np.concatenate(spans) if spans else np.zeros(0, np.int64)
    values = values[values != np.iinfo(np.int64).min]
    if not len(values):
        empty = pd.DataFrame(columns=["adapter", "process", "tick"])
        return empty, np.zeros((0, lookback, 4), np.float32), empty
    # touched minutes grouped into separate stretches (a tuning segment can span weeks between its days)
    values = np.unique(values)
    breaks = np.flatnonzero(np.diff(values) > 2 * lookback + 2)
    stretches = [(int(a) - lookback - 1, int(b) + lookback + 1)
                 for a, b in zip(np.r_[values[0], values[breaks + 1]], np.r_[values[breaks], values[-1]])]
    lows = np.array([a for a, _ in stretches], dtype=np.int64)
    highs = np.array([b for _, b in stretches], dtype=np.int64)

    def inside(column):
        position = np.searchsorted(lows, column, side="right") - 1
        clipped = np.clip(position, 0, len(lows) - 1)
        return (position >= 0) & (column <= highs[clipped])

    def near(table):
        return table[inside(table["start_bin"].to_numpy(dtype=np.int64)) | inside(table["end_bin"].to_numpy(dtype=np.int64))]
    clean = near(frame)
    replaced = clean["uid"].isin(realized.rows["uid"]) | (clean["uid"].isin(realized.removed["uid"])
                                                           if len(realized.removed) else False)
    columns = [c for c in clean.columns if c in realized.rows.columns]
    injected_rows = pd.concat([clean.loc[~np.asarray(replaced), columns], near(realized.rows)[columns]], ignore_index=True)
    before = windows.aggregate_fast(_as_source(clean))
    after = windows.aggregate_fast(_as_source(injected_rows))
    changed = windows.changed_bins(before, after)
    wanted = {key: {t for b in bins for t in range(b + 1, b + lookback + 1)} for key, bins in changed.items()}
    # ticks labelled injected by the protocol (window overlaps the event) are patch units even when their values did
    # not change (e.g. the first minutes of a ramp): they are positives of the batch, not clean negatives
    for event in realized.events.itertuples(index=False):
        wanted.setdefault((event.adapter, event.process), set()).update(
            range(int(event.start_bin) + 1, int(event.end_bin) + lookback + 1))
    wanted = {key: sorted(ticks) for key, ticks in wanted.items()}
    if "firstActive" not in base._cache:
        base._cache["firstActive"] = {(k[1], k[2]): s.first_active for k, s in windows.series_by_key(base.aggregation).items()}
    first = base._cache["firstActive"]
    table = windows.ticks_after_change(after, first, base.coverage, base.reference, base.ranges[segment], wanted)
    removed = pd.DataFrame([(a, p, t) for (a, p), ts in wanted.items() for t in ts], columns=["adapter", "process", "tick"])
    if not len(table):
        return table.assign(injected=False, excluded=False), np.zeros((0, lookback, 4), np.float32), removed
    table["injected"] = _label_ticks(table, realized.events, lookback)
    clean_ticks = base.ticks[segment].set_index(["adapter", "process", "tick"])
    index = pd.MultiIndex.from_arrays([table["adapter"], table["process"], table["tick"]])
    real_failure = clean_ticks["excluded"].reindex(index).fillna(False).to_numpy(dtype=bool)
    before_z = clean_ticks[[f"{n}_z" for n in ta.FEATURE_NAMES]].reindex(index).to_numpy(dtype="float64")
    after_z = table[[f"{n}_z" for n in ta.FEATURE_NAMES]].to_numpy(dtype="float64")
    same = np.isclose(before_z, after_z, equal_nan=True).all(axis=1)
    table["changed"] = ~same
    # touched but not labelled (e.g. a delayed completion one minute past the interval): neither normal nor injected
    table["excluded"] = real_failure | (~table["injected"].to_numpy() & ~same)
    table = table[table["not_ready"].isna()].reset_index(drop=True)
    sequences = windows.sequence_matrix(windows.bin_table(after), table, base.sequence_reference, lookback)
    return table, sequences, removed


def _as_source(rows: pd.DataFrame) -> pd.DataFrame:
    out = rows.copy()
    out["adapterType"] = out["adapter"]
    out["processId"] = out["process"]
    return out


def local_rows(base: dataset.Base, segment: str, realized: Realization) -> tuple[pd.DataFrame, np.ndarray]:
    """The segment's rows whose row inputs can differ after the injection: every row of a transaction (transaction,
    hub, retry) that holds a changed, cloned or removed row, plus the transaction of each cloned row's original (a
    clone inherits its original's predecessor values). Row inputs are per-row functions of the row, its predecessor in
    the same transaction and fitted training constants, so every other row keeps its clean value exactly. The realized
    versions replace the clean ones. Returns (rows to recompute, clean uids they stand for)."""
    segment_rows = base.segment_rows(segment)
    changed = realized.rows[realized.rows["event_id"].notna()]
    touched = pd.concat([changed, realized.removed], ignore_index=True) if len(realized.removed) else changed
    columns = [c for c in realize.SUCCESSOR_KEY if c in segment_rows.columns]
    if not columns or not len(touched):
        local = segment_rows[segment_rows["uid"].isin(touched["uid"]).to_numpy()] if len(touched) else segment_rows.iloc[0:0]
    else:
        originals = segment_rows[segment_rows["uid"].isin(changed["clone_of"].dropna().astype("int64")).to_numpy()]             if "clone_of" in changed else segment_rows.iloc[0:0]
        sources = pd.concat([touched[columns], originals[columns]], ignore_index=True).astype("object")
        wanted = pd.MultiIndex.from_frame(sources).unique()
        if ("txIndex", segment) not in base._cache:  # built once per segment
            base._cache[("txIndex", segment)] = pd.MultiIndex.from_frame(segment_rows[columns].astype("object"))
        local = segment_rows[base._cache[("txIndex", segment)].isin(wanted)]
    realized_part = realized.rows[(realized.rows["event_id"].notna() | realized.rows["uid"].isin(local["uid"])).to_numpy()]
    replaced = local["uid"].isin(realized.rows["uid"]) | (
        local["uid"].isin(realized.removed["uid"]) if len(realized.removed) else False)
    shared = list(local.columns.intersection(realized.rows.columns))
    full = pd.concat([local.loc[~np.asarray(replaced), shared], realized_part[shared]], ignore_index=True)
    full["injected"] = full["event_id"].notna()
    return full, local["uid"].to_numpy(dtype=np.int64)


def row_patch(base: dataset.Base, segment: str, realized: Realization, kind: str, indirect: pd.DataFrame,
              full: pd.DataFrame, clean_uids: np.ndarray) -> tuple[pd.DataFrame, np.ndarray, dict]:
    """Row units of input `kind` that differ from the clean segment (computed on `local_rows`), with labels and
    exclusions."""
    clean_matrix, _ = base.row_units[(segment, kind)]
    if not len(realized.events):
        return pd.DataFrame(), np.zeros(0, np.int64), {}
    clean_local = clean_matrix.index.intersection(pd.Index(clean_uids))
    matrix, meta = dataset.build_row_units(full, base.row_state, kind,
                                           removed=realized.removed if len(realized.removed) else None)
    meta = meta.set_index("uid")
    common = matrix.index.intersection(clean_local)
    differs = pd.Series(True, index=matrix.index)
    differs.loc[common] = ~np.isclose(matrix.loc[common].to_numpy(), clean_matrix.loc[common].to_numpy(), equal_nan=True).all(axis=1)
    injected_uids = full.loc[full["injected"], "uid"].to_numpy()
    override = realized.overrides.get("_")
    if override is not None and len(override):
        use = override.index.intersection(matrix.index)
        matrix.loc[use, list(override.columns)] = override.loc[use].to_numpy()
        differs.loc[use] = True
    is_injected = matrix.index.isin(injected_uids)
    patch = matrix[differs.to_numpy() | is_injected].copy()
    patch_meta = meta.loc[patch.index]
    indirect_uids = indirect["uid"].to_numpy() if len(indirect) else np.zeros(0, np.int64)
    patch["injected"] = patch.index.isin(injected_uids)
    patch = patch.join(patch_meta[["adapter", "process", "end_bin", "tick", "elapsed_raw", "status"]])
    real_failure = windows.failure_window_flag(base.frame, patch[["adapter", "process", "tick"]], base.lookback)
    patch["excluded"] = patch.index.isin(indirect_uids) | ~patch["injected"].to_numpy() | real_failure
    gone = np.setdiff1d(clean_local.to_numpy(), matrix.index.to_numpy())  # removed or no longer scorable
    removed_uids = np.union1d(gone, patch.index.intersection(clean_local).to_numpy())
    info = {"localRows": int(len(full)), "patchRows": int(len(patch)), "injectedRows": int(patch["injected"].sum()),
            "excludedRows": int(patch["excluded"].sum()), "goneRows": int(len(gone))}
    return patch, removed_uids.astype(np.int64), info


# ---------------------------------------------------------------- batch builder

@dataclass
class BuildContext:
    base: dataset.Base
    protocol: Mapping
    out: Path
    gen_python: Path | None
    seed: int
    segment: str
    inputs: Sequence[str] = ("A", "B")
    p02_fit: Mapping | None = None
    pools: dict = field(default_factory=dict)  # ADBench: one generator call per cell, sliced by batch
    settings: Mapping | None = None  # what the batches depend on (resume refuses a cache made with other settings)


def _gen_run(context: BuildContext, args: list[str]) -> subprocess.CompletedProcess:
    if context.gen_python is None:
        raise RuntimeError("generation_env_python_required")
    command = [str(context.gen_python), "-m", *args]
    return subprocess.run(command, cwd=_paths.REPO, capture_output=True, text=True, check=False)


def numalogic_targets(context: BuildContext, plans: pd.DataFrame, work: Path) -> tuple[pd.DataFrame, pd.DataFrame, dict]:
    work.mkdir(parents=True, exist_ok=True)
    base = context.base
    base.bins[context.segment].to_parquet(work / "segment_bins.parquet", index=False)
    base.bins["train"].to_parquet(work / "train_bins.parquet", index=False)
    columns = ["event_id", "adapter", "process", "start_bin", "type", "level", "seed"]
    table = plans[columns].copy()
    table["magnitude"] = plans["magnitude"] if "magnitude" in plans else "rescaled"
    table.to_parquet(work / "plan.parquet", index=False)
    done = _gen_run(context, ["research.evaluation.model_selection.generators.numalogic_gen", "--bins",
                              str(work / "segment_bins.parquet"), "--plan", str(work / "plan.parquet"), "--out-target",
                              str(work / "target.parquet"), "--out-events", str(work / "events.parquet"),
                              "--reference-bins", str(work / "train_bins.parquet"),
                              "--elapsed-difficulty", elapsed_mode(context.protocol)])
    if done.returncode != 0:
        raise RuntimeError("numalogic_gen failed: " + done.stderr[-2000:])
    summary = json.loads(done.stdout.strip().splitlines()[-1])
    return pd.read_parquet(work / "events.parquet"), pd.read_parquet(work / "target.parquet"), summary


def adbench_anomalies(context: BuildContext, matrix: np.ndarray, count: int, mode: str, seed: int,
                      columns: Sequence[int] | None, work: Path) -> dict:
    fit_rows = context.protocol["injection"]["adbench"]["fitRows"]
    if mode != "dependency":
        return adbench.generate_anomalies(matrix, count, mode=mode, seed=seed, fit_rows=fit_rows, columns=columns)
    work.mkdir(parents=True, exist_ok=True)
    np.save(work / "reference.npy", matrix)
    args = ["research.evaluation.model_selection.generators.adbench", "--reference", str(work / "reference.npy"),
            "--count", str(count), "--mode", mode, "--seed", str(seed), "--fit-rows", str(fit_rows),
            "--output", str(work / "dependency")]
    if columns is not None:
        args += ["--columns", ",".join(map(str, columns))]
    done = _gen_run(context, args)
    if done.returncode != 0:
        raise RuntimeError("adbench dependency failed: " + (done.stderr.strip().splitlines() or [""])[-1][:300])
    meta = json.loads((work / "dependency.json").read_text(encoding="utf-8"))
    return {**meta, "anomalies": np.load(work / "dependency.npy")}


def _event_frame(cell: Cell, batch: int, table: pd.DataFrame) -> pd.DataFrame:
    out = table.copy()
    out["cell"] = cell.id
    out["batch"] = batch
    out["generator"] = cell.generator
    out["type"] = cell.type
    out["level"] = cell.level
    out["input"] = cell.input
    out["design_type"] = DESIGN_TYPES.get(cell.type, cell.type)
    for column in ("realized_multiple", "x_median_elapsed"):  # always present (NaN when not a count / delay event)
        if column not in out:
            out[column] = np.nan
    # the event's variant is the CELL's variant (reference / fixed_value / native cells stay marked as such); a Numalogic
    # recipe's own label (original / custom) is kept apart in generator_variant
    if "variant" in out and cell.generator == "numalogic":
        out["generator_variant"] = out["variant"]
    if "variant" not in out or cell.generator != "numalogic" or cell.variant != "original":
        out["variant"] = cell.variant
    if cell.type in DELAY_TYPES:
        out["elapsed_mode"] = out["elapsed_mode"] if "elapsed_mode" in out else None
    if cell.type == "gradual_degradation":  # earlier benchmark: + p50 x (0.3, 0.6, 1.0) -> about 1.3 / 1.6 / 2.0 x
        out["x_median"] = 1.0 + local_benchmark.TREND_INCREMENT[local_benchmark.LEVEL_INDEX[cell.level]]
    x_median = out["x_median_elapsed"].astype("float64")
    if "x_median" in out:
        x_median = x_median.fillna(out["x_median"].astype("float64"))
    flags = [claim_flags(cell, None if pd.isna(x) else float(x)) for x in x_median]
    out["claim"] = [f[0] for f in flags]
    out["claim_reason"] = [f[1] for f in flags]
    out["structural"] = cell.type in STRUCTURAL_TYPES
    return out


def _p02_fit(context: BuildContext) -> Mapping:
    """Server `fit_generator` on a seeded sample of training rows (adapter elapsed medians); a full pass over every
    training row in Python would take minutes."""
    if context.p02_fit is None:
        from trainer import synthetic_generation as generation

        train = context.base.segment_rows("train")
        train = train[(train["status"] == "S").to_numpy()]
        sample = train.iloc[np.sort(np.random.default_rng(17).choice(len(train), size=min(50_000, len(train)), replace=False))]
        raw = sample.assign(adapterType=sample["adapter"], processId=sample["process"])
        context.p02_fit = generation.fit_generator([{"split": "train", "raw": local_benchmark._raw(r)}
                                                    for r in raw.itertuples(index=False)])
    return context.p02_fit


def build(context: BuildContext, cells: Sequence[Cell], *, log=print) -> dict:
    """Make every batch of `cells` for (plan, seed, segment) under `context.out`; batches already present are kept."""
    base, protocol, segment = context.base, context.protocol, context.segment
    injection = protocol["injection"]
    ready = placeable_ticks(base, segment)
    out = context.out
    out.mkdir(parents=True, exist_ok=True)
    manifest_path = out / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8")) if manifest_path.exists() else {"batches": {}}
    settings = json.loads(json.dumps(dict(context.settings or {}), default=_json_default))
    if manifest_path.exists() and manifest.get("settings") != settings:
        raise RuntimeError(f"injection_cache_settings_differ: {out} was built with other settings "
                           f"(stored {manifest.get('settings')!r}, now {settings!r}); use another --cache folder")
    manifest["settings"] = settings
    if context.gen_python is None and any(c.generator == "numalogic" or c.type == "adbench_dependency" for c in cells):
        raise RuntimeError("generation_env_python_required: Numalogic / ADBench dependency cells need --gen-python")
    plans = {cell: plan_batches(ready, cell, seed=context.seed, ratio=injection["ratioOfScorableKeyMinutes"],
                                per_cell=injection["minEventsPerCell"], guard=injection["guardMinutes"]) for cell in cells}
    rows = base.segment_rows(segment)
    # Numalogic: one generation-env call for every numalogic batch of this (plan, seed, segment)
    numa_cells = [c for c in cells if c.generator == "numalogic"]
    numa_events = numa_targets = None
    pending_numa = [(c, b) for c in numa_cells for b in range(len(plans[c])) if not _ok(manifest, _batch_id(c, b))]
    if pending_numa:
        combined = pd.concat([plans[c][b] for c, b in pending_numa], ignore_index=True)
        started = time.perf_counter()
        numa_events, numa_targets, summary = numalogic_targets(context, combined, out / "_numalogic")
        manifest["numalogic"] = {"seconds": round(time.perf_counter() - started, 1), **summary}
    for cell in cells:  # ADBench: one generator call per cell; each PLANNED batch owns a fixed slice of the draw
        if cell.generator != "adbench" or cell.id in context.pools:
            continue
        if all(_ok(manifest, _batch_id(cell, b)) for b in range(len(plans[cell]))):
            continue
        matrix, _ = base.row_units[(segment, cell.input)]
        sizes = [ADBENCH_VECTOR_MARGIN * sum(len(u) for _, u in adbench_rows(rows, plan, matrix)) for plan in plans[cell]]
        total = int(sum(sizes))
        reference = matrix.to_numpy(dtype="float64")
        mode = cell.type.removeprefix("adbench_")
        columns = adbench.moving_columns(reference)["moving"] if cell.variant == "moving_only" else None
        if not total or (columns is not None and mode == "dependency" and len(columns) < 2):
            continue  # the per-batch path records the reason
        try:
            # the draw covers every planned batch (not only the pending ones) with a seed of (seed, cell): a batch reads
            # the same vectors whether it is built in one run or after a resume
            context.pools[cell.id] = {"generated": adbench_anomalies(context, reference, total, mode,
                                                                     _seed(context.seed, cell.id), columns,
                                                                     out / "_work" / cell.id.replace("/", "__")),
                                      "offsets": np.r_[0, np.cumsum(sizes)].astype(int).tolist()}
        except Exception as error:
            log(f"[inject] {cell.id} pool failed: {error!r}")
    per_cell, top_ups = injection["minEventsPerCell"], injection.get("topUpBatches", 3)
    attempts_max = int(injection.get("maxBatchAttempts", MAX_BATCH_ATTEMPTS))

    def failed(batch_id: str, cell: Cell, error: Exception) -> None:
        before = manifest["batches"].get(batch_id, {}).get("attempts", 0)
        manifest["batches"][batch_id] = {"cell": cell.id, "status": "failed", "error": repr(error)[:300],
                                         "attempts": int(before) + 1, "topUp": batch >= len(plans[cell])}

    for cell in cells:
        batch = -1
        while True:
            batch += 1
            batch_id = _batch_id(cell, batch)
            if _ok(manifest, batch_id):  # finished batches are kept; failed ones are tried again
                continue
            entry = manifest["batches"].get(batch_id)
            if entry is not None and entry.get("status") == "failed":
                # a failed batch is not tried again once the cell already holds minEventsPerCell events (the cache, and
                # every result scored on it, then stays as it is) or after maxBatchAttempts runs (final gap)
                if _cell_events(manifest, cell) >= per_cell or entry.get("attempts", 1) >= attempts_max:
                    if batch >= len(plans[cell]) + top_ups:
                        break
                    continue
            cell_events, cell_targets = numa_events, numa_targets
            if batch < len(plans[cell]):
                plan = plans[cell][batch]
            else:  # top-up: events that changed nothing were dropped, so the cell can be short of `per_cell`
                done = sum(e.get("events", 0) for e in manifest["batches"].values()
                           if e["cell"] == cell.id and e.get("status") == "ok")
                if done >= per_cell or batch >= len(plans[cell]) + top_ups:
                    break
                cap = plans[cell][0].attrs["cap"]
                planned = sum(e.get("planned", 0) for e in manifest["batches"].values() if e["cell"] == cell.id)
                kept = done / planned if planned else 1.0  # share of planned events that changed something so far
                plan = plan_one(ready, cell, seed=context.seed, batch=batch,
                                count=math.ceil(1.2 * (per_cell - done) / max(kept, 0.05)), cap=cap,
                                guard=injection["guardMinutes"])
                if not len(plan):
                    break
                if cell.generator == "numalogic":
                    try:
                        cell_events, cell_targets, _ = numalogic_targets(context, plan, out / "_numalogic" / batch_id)
                    except Exception as error:
                        failed(batch_id, cell, error)
                        continue
            started = time.perf_counter()
            try:
                realized = _realize(context, cell, plan, rows, cell_events, cell_targets, out / "_work" / batch_id,
                                    batch=batch)
            except Exception as error:  # a generator failure is recorded for the cell, other cells go on
                failed(batch_id, cell, error)
                log(f"[inject] {batch_id} failed: {error!r}")
                continue
            event_table = _event_frame(cell, batch, realized.events) if len(realized.events) else pd.DataFrame()
            realized.events = event_table
            patch = _patch(context, realized)
            _save(out / batch_id, event_table, patch)
            manifest["batches"][batch_id] = {"cell": cell.id, "status": "ok", "planned": int(len(plan)),
                                             "topUp": batch >= len(plans[cell]),
                                             "events": int(len(event_table)), "cap": plan.attrs.get("cap"),
                                             "seconds": round(time.perf_counter() - started, 2), **patch.info,
                                             "log": _short_log(realized.log)}
            manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=1, default=_json_default), encoding="utf-8")
            log(f"[inject] {segment} seed {context.seed} {batch_id}: {len(event_table)} events, "
                f"{manifest['batches'][batch_id]['seconds']} s")
    manifest["cells"] = cell_states(manifest, cells, per_cell, attempts_max)
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=1, default=_json_default), encoding="utf-8")
    return manifest


def _cell_events(manifest: Mapping, cell: Cell) -> int:
    return int(sum(e.get("events", 0) for e in manifest["batches"].values()
                   if e["cell"] == cell.id and e.get("status") == "ok"))


def cell_states(manifest: Mapping, cells: Sequence[Cell], per_cell: int, attempts_max: int = MAX_BATCH_ATTEMPTS) -> dict:
    """Per cell after a build: `filled` (>= per_cell events; failed batches, top-up or not, are recorded but change
    nothing), `retry` (short and a failed batch has attempts left: results scored now are 'incomplete'), `missing` (short
    and every failed batch used its attempts: a final gap, the run ends) or `short` (no failure, fewer events: reported
    by belowMinEvents)."""
    out = {}
    for cell in cells:
        entries = [e for e in manifest["batches"].values() if e["cell"] == cell.id]
        events = _cell_events(manifest, cell)
        failures = [e for e in entries if e.get("status") != "ok"]
        if events >= per_cell:
            state = "filled"
        elif any(e.get("attempts", 1) < attempts_max for e in failures):
            state = "retry"
        elif failures:
            state = "missing"
        else:
            state = "short"
        out[cell.id] = {"state": state, "events": events, "failedBatches": len(failures)}
    return out


def _ok(manifest: Mapping, batch_id: str) -> bool:
    return manifest["batches"].get(batch_id, {}).get("status") == "ok"


def _json_default(value):
    if isinstance(value, (np.integer,)):
        return int(value)
    if isinstance(value, (np.floating,)):
        return float(value)
    if isinstance(value, np.ndarray):
        return value.tolist()
    return str(value)


def _short_log(log: Mapping) -> dict:
    out = {}
    for key, value in log.items():
        if key == "realize":
            out["unrealizedBins"] = int(sum(len(e["unrealized"]) for e in value))
            out["startOutsideBlock"] = int(sum(e["startOutsideBlock"] for e in value))
            out["completionsDelayed"] = int(sum(e["completionsDelayed"] for e in value))
            out["changedRows"] = int(sum(e["elapsedScaled"] + e["cloned"] + e["failuresSet"] for e in value))
        elif key == "gap":
            gap = pd.DataFrame(value)
            out["gapMedianRelDiff"] = gap.groupby("channel")["medianRelDiff"].median().to_dict() if len(gap) else {}
        elif key in ("unrealizedEvents",):
            out[key] = len(value)
        elif key in ("rowsPlaced", "vectorsUsed", "vectorsDiscarded", "negativeElapsedDiscarded", "negativeGapDiscarded",
                     "gapIgnoredNoPredecessor", "rowsRetimed", "timeColumns", "valueColumns", "adbench", "vectorDraws"):
            out[key] = value
    return out


def _batch_id(cell: Cell, batch: int) -> str:
    return cell.id.replace("/", "__") + f"__b{batch}"


def _realize(context: BuildContext, cell: Cell, plan: pd.DataFrame, rows: pd.DataFrame, numa_events, numa_targets,
             work: Path, *, batch: int = 0) -> Realization:
    base = context.base
    if not len(plan):
        return Realization(pd.DataFrame(), rows.iloc[0:0], rows.iloc[0:0])
    if cell.generator == "numalogic":
        ids = set(plan["event_id"])
        table = numa_events[numa_events["event_id"].isin(ids)] if numa_events is not None and len(numa_events) else pd.DataFrame()
        if not len(table):
            return Realization(pd.DataFrame(), rows.iloc[0:0], rows.iloc[0:0], log={"generated": 0})
        targets = numa_targets[numa_targets["event_id"].isin(ids)]
        return realize_window_targets(rows, table.reset_index(drop=True), targets, context.seed)
    if cell.generator == "local_benchmark":
        tables, targets = [], []
        segment_bins = base.bins[context.segment]
        present = set(zip(segment_bins["adapter"], segment_bins["process"]))
        for index, item in enumerate(plan.to_dict("records")):
            if (item["adapter"], item["process"]) not in present:
                continue  # no rows of the key in the segment: nothing to change
            series = numalogic_gen.dense_series(segment_bins, item["adapter"], item["process"],
                                                span=(int(segment_bins["bin"].min()), int(segment_bins["bin"].max())))
            train = base.bins["train"]
            reference = None
            if ((train["adapter"] == item["adapter"]) & (train["process"] == item["process"])).any():
                reference = numalogic_gen.dense_series(train, item["adapter"], item["process"])
            event, target = local_benchmark.window_event(series, {**item, "scenario": cell.type, "index": index},
                                                         base_seed=context.seed, reference=reference)
            tables.append(event)
            targets.append(target)
        if not tables:
            return Realization(pd.DataFrame(), rows.iloc[0:0], rows.iloc[0:0])
        return realize_window_targets(rows, pd.DataFrame(tables), pd.concat(targets, ignore_index=True), context.seed)
    if cell.generator == "custom":
        out = realize_feature_mismatch(rows, plan, base.elapsed_scales, cell.level, elapsed_mode(context.protocol))
        if len(out.events):
            out.events["elapsed_mode"] = elapsed_mode(context.protocol)
        return out
    if cell.generator == "row_effect":
        return realize_row_effect(rows, plan, difficulty.COUNT_LOSS[cell.level])
    if cell.generator == "server_p02":
        return realize_p02(rows, plan, _p02_fit(context), cell.level, context.seed)
    if cell.generator == "adbench":
        matrix, _ = base.row_units[(context.segment, cell.input)]
        reference = matrix.to_numpy(dtype="float64")
        moving = adbench.moving_columns(reference)
        mode = cell.type.removeprefix("adbench_")
        columns = moving["moving"] if cell.variant == "moving_only" else None
        if columns is not None and mode == "dependency" and len(columns) < 2:
            raise ValueError("dependency_needs_two_moving_columns")
        count = sum(len(u) for _, u in adbench_rows(rows, plan, matrix))
        if not count:
            return Realization(pd.DataFrame(), rows.iloc[0:0], rows.iloc[0:0])
        need = ADBENCH_VECTOR_MARGIN * count
        pool = context.pools.get(cell.id)
        offsets = pool["offsets"] if pool else None
        if pool is not None and batch + 1 < len(offsets) and offsets[batch + 1] - offsets[batch] >= need:
            generated = pool["generated"]  # the planned batch's own slice of the cell draw
            vectors = generated["anomalies"][offsets[batch]:offsets[batch + 1]]
        else:  # top-up batch or no cell draw: its own draw, seeded by the batch
            generated = adbench_anomalies(context, reference, need, mode, _seed(context.seed, cell.id, "batch", batch),
                                          columns, work)
            vectors = generated["anomalies"]
        try:
            realized = place_adbench(rows, plan, matrix, vectors, generated["injectedColumns"], base.row_state)
            realized.log["vectorDraws"] = ADBENCH_VECTOR_MARGIN
        except ValueError as error:  # more vectors discarded than the margin allows: fresh, larger draws (seeded by batch)
            if str(error) != "not_enough_anomalies":
                raise
            realized = None
            for factor in ADBENCH_RETRY_FACTORS:
                generated = adbench_anomalies(context, reference, factor * count, mode,
                                              _seed(context.seed, cell.id, "retry", batch, factor), columns, work)
                try:
                    realized = place_adbench(rows, plan, matrix, generated["anomalies"], generated["injectedColumns"],
                                             base.row_state)
                    break
                except ValueError as again:
                    if str(again) != "not_enough_anomalies":
                        raise
            if realized is None:
                raise ValueError(f"adbench_vectors_mostly_impossible: fewer than {count} of "
                                 f"{ADBENCH_RETRY_FACTORS[-1] * count} vectors are possible rows")
            realized.log["vectorDraws"] = factor
        realized.overrides = {cell.input: realized.overrides["_"]}
        realized.log["adbench"] = {"injectedColumns": [matrix.columns[i] for i in generated["injectedColumns"]],
                                   "movingShare": dict(zip(matrix.columns, moving["share"])), "variant": generated["variant"]}
        return realized
    raise ValueError(f"unknown_generator:{cell.generator}")


def _patch(context: BuildContext, realized: Realization) -> Patch:
    base, segment = context.base, context.segment
    if not len(realized.events):
        empty = pd.DataFrame(columns=["adapter", "process", "tick"])
        return Patch(empty, np.zeros((0, base.lookback, 4), np.float32), empty, {}, {}, {"empty": True})
    # generators hand back every row of every planned key; keys whose events were all dropped (nothing changed) are
    # clean and must not enter the patch (their rows would look new against the event keys' clean units)
    keys = set(zip(realized.events["adapter"], realized.events["process"]))
    def of_kept_keys(table):
        if not len(table):
            return table
        return table[np.fromiter(((a, p) in keys for a, p in zip(table["adapter"], table["process"])), bool, len(table))]
    realized = Realization(realized.events, of_kept_keys(realized.rows), of_kept_keys(realized.removed),
                           realized.overrides, realized.log)
    full, clean_uids = local_rows(base, segment, realized)
    indirect = realize.indirect_rows(full, realized.removed if len(realized.removed) else full.iloc[0:0])
    window, sequences, window_removed = window_patch(base, segment, realized)
    row_tables, row_removed, info = {}, {}, {"indirectRows": int(len(indirect)),
                                            "windowPatchTicks": int(len(window)),
                                            "windowInjectedTicks": int(window["injected"].sum()) if len(window) else 0}
    overrides = dict(realized.overrides)
    for kind in context.inputs:
        if (realized.events["input"].notna().any() and kind not in overrides):
            continue  # ADBench vectors exist for one input only
        local = Realization(realized.events, realized.rows, realized.removed, {"_": overrides[kind]} if kind in overrides else {})
        table, gone, detail = row_patch(base, segment, local, kind, indirect, full, clean_uids)
        row_tables[kind], row_removed[kind] = table, gone
        info[f"rows{kind}"] = detail
    return Patch(window, sequences, window_removed, row_tables, row_removed, info)


def _save(directory: Path, event_table: pd.DataFrame, patch: Patch) -> None:
    directory.mkdir(parents=True, exist_ok=True)
    event_table.to_parquet(directory / "events.parquet", index=False)
    patch.window.to_parquet(directory / "window.parquet", index=False)
    np.save(directory / "sequences.npy", patch.sequences)
    patch.window_removed.to_parquet(directory / "window_removed.parquet", index=False)
    for kind, table in patch.rows.items():
        table.rename_axis("uid").reset_index().to_parquet(directory / f"rows_{kind}.parquet", index=False)
        np.save(directory / f"rows_{kind}_removed.npy", patch.rows_removed[kind])


@dataclass
class Batch:
    id: str
    cell: str
    events: pd.DataFrame
    window: pd.DataFrame
    sequences: np.ndarray
    window_removed: pd.DataFrame
    rows: dict[str, pd.DataFrame]
    rows_removed: dict[str, np.ndarray]


def load_batches(directory: Path) -> list[Batch]:
    manifest = json.loads((directory / "manifest.json").read_text(encoding="utf-8"))
    out = []
    for batch_id, entry in sorted(manifest["batches"].items()):
        folder = directory / batch_id
        if entry.get("status") != "ok" or not (folder / "events.parquet").exists():
            continue
        rows, removed = {}, {}
        for path in folder.glob("rows_*.parquet"):
            kind = path.stem.split("_")[1]
            rows[kind] = pd.read_parquet(path).set_index("uid")
            removed[kind] = np.load(folder / f"rows_{kind}_removed.npy")
        out.append(Batch(batch_id, entry["cell"], pd.read_parquet(folder / "events.parquet"),
                         pd.read_parquet(folder / "window.parquet"), np.load(folder / "sequences.npy"),
                         pd.read_parquet(folder / "window_removed.parquet"), rows, removed))
    return out
