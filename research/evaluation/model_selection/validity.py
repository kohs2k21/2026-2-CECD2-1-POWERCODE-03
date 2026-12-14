"""Synthetic validity checks per cell (protocol `validity`): G1 cause card, G2 possible values, G3 generation success,
G4 strength record and rule preview, G5 position against the normal, G6 customer case comparison, G7 type-specific
checks, FM relation check of the Feature Mismatch main cell.

- Measured on events injected into the TUNING segment's normal (one seed). The evaluation segment (`segment="eval"`)
  is re-checked for G2, G3 and G7 (the cell status, `decide_eval_status`) and runs the sub-types' shape checks AB and
  GR with the same numbers (`EVAL_SHAPE_CHECKS`, user 2026-12-14: they feed only the evaluation sub-type table, never a
  cell status); the other checks (G4, G5, G6, FM) refuse it, so evaluation values never feed a setting
- Pass numbers come from the protocol and are written into the result. Nothing here changes a generator setting or
  searches for settings: a person changes a setting and runs again with the next attempt number (at most two retries)
- Inputs: a built injection cache (`injection.build`) of one (plan, seed, segment) and the clean base
- Outputs (`write`): validity.json, cells.csv, strength_curve.csv, cause_cards.csv (format: README "Validity result
  files"). Aggregate numbers only: no row, key name or date is written
"""
from __future__ import annotations

import json
import math
import time
import warnings
from dataclasses import dataclass, field
from pathlib import Path
from typing import Mapping, Sequence

import numpy as np
import pandas as pd

from . import baselines, dataset, difficulty, events, injection

STATUSES = ("pass", "pass_no_observation", "validity_failed", "reference_cell")
EVAL_STATUSES = ("recheck_pass", "reference_cell")
EVAL_CHECKS = ("G2", "G3", "G7")
# shape checks that also run on the evaluation segment (user 2026-12-14): recorded in the cell's checks and read by the
# evaluation sub-type table (`subtype_summary`); NOT in `decide_eval_status`, so the cell status and the conclusion
# cells stay G2 / G3 / G7. Numbers and ranges are the tuning ones (GR ranges come from the training segment)
EVAL_SHAPE_CHECKS = ("AB", "GR")
SAMPLE_CAP = 200_000  # normal values per comparison (seeded sample): bounds memory and time, no effect on the rule
SEED = 7

# direction of a cell's main value against the normal (G5 AUC and "outside" side)
DIRECTIONS = {"sudden_spike_count": "up", "sudden_spike_count_elapsed": "up", "zero_drop_global": "down",
              "zero_drop": "down", "gradual_drift": "up", "feature_mismatch_window": "up", "partial_drop": "down",
              "adbench_global_elapsed": "both", "adbench_local_elapsed": "both", "adbench_cluster_elapsed": "up",
              "adbench_dependency": "both", "adbench_local": "both", "feature_mismatch_elapsed": "up", "p02_delay": "up",
              "time_burst": "up", "input_stop": "down", "gradual_degradation": "up",
              "spike_amplitude": "up", "zero_drop_platform": "down", "sharp_drop_platform": "down",
              "drift_mean_creep": "up", "feature_mismatch_window_elapsed": "up", "feature_mismatch_variance": "both",
              "feature_mismatch_variance_frontier": "both", "feature_mismatch_platform_low": "down",
              "throughput_decline_creep": "down", "throughput_decline_amplitude": "down",
              "completion_shortfall_platform": "down", "sudden_spike_count_elapsed_mean": "up",
              "elapsed_spike_amplitude": "up", "feature_mismatch_contextual": "both",
              "feature_mismatch_contextual_result": "both"}
# window value per type (G5 / G6): bin channel
WINDOW_CHANNEL = {"sudden_spike_count": "arrivals", "sudden_spike_count_elapsed": "elapsed_p95",
                  "zero_drop_global": "arrivals", "zero_drop": "arrivals", "gradual_drift": "elapsed_p95",
                  "feature_mismatch_window": "fail_rate", "partial_drop": "arrivals", "time_burst": "arrivals",
                  "input_stop": "arrivals", "gradual_degradation": "elapsed_p95",
                  "spike_amplitude": "arrivals", "zero_drop_platform": "arrivals", "sharp_drop_platform": "arrivals",
                  "drift_mean_creep": "elapsed_p95", "feature_mismatch_window_elapsed": "elapsed_p95",
                  "throughput_decline_creep": "arrivals", "throughput_decline_amplitude": "arrivals",
                  "completion_shortfall_platform": "completions", "sudden_spike_count_elapsed_mean": "elapsed_p95",
                  "elapsed_spike_amplitude": "elapsed_p95"}
SPIKE_TYPES = frozenset({"sudden_spike_count", "sudden_spike_count_elapsed", "time_burst", "spike_amplitude",
                         "sudden_spike_count_elapsed_mean", "elapsed_spike_amplitude"})
ZERO_TYPES = frozenset({"zero_drop_global", "zero_drop", "input_stop", "zero_drop_platform"})
ZERO_REQUIRED = frozenset({"zero_drop_global", "zero_drop_platform"})  # G7 zero share judged (full stop: by definition)
DROP_TYPES = frozenset({"sharp_drop_platform"})  # sharp drop (급감): protocol validity.G7.sharp_drop
DRIFT_TYPES = frozenset({"gradual_drift", "gradual_degradation", "drift_mean_creep"})
DECLINE_TYPES = frozenset({"throughput_decline_creep", "throughput_decline_amplitude"})  # 3-b: protocol validity.G7.gradual_decline
# G7 target of these types = the strength point x the key median every minute (event column g7_target_arrivals), not
# the generator's own per-minute target (the amplitude bell would make G7 pass by itself)
STRENGTH_TARGET_TYPES = frozenset({"spike_amplitude", "sharp_drop_platform"})
# 1-b window cell: G7 on the elapsed multiple (protocol validity.G7.sudden_spike_elapsed, event column g7_target_elapsed)
ELAPSED_SPIKE_TYPES = frozenset({"sudden_spike_count_elapsed", "sudden_spike_count_elapsed_mean", "elapsed_spike_amplitude"})
LOW_END_TARGET_PER_MINUTE = 3  # 3-b record only: events whose end target (fraction x key median) is below this
FM_MAIN = ("adbench", "adbench_dependency")
# row relation check (protocol validity.FM): the FM main cell; window relation check (validity.FM.window, user decision
# 2026-12-12): the window FM cells
FM_WINDOW_TYPES = frozenset({"feature_mismatch_window", "feature_mismatch_window_elapsed", "completion_shortfall_platform"})


class EvaluationSegmentRefused(RuntimeError):
    """A check other than G2 / G3 / G7 / AB / GR was asked on the evaluation segment (or any check on another one)."""


def _refuse_eval(segment: str, check: str) -> None:
    if segment == "tune" or (segment == "eval" and check in EVAL_SHAPE_CHECKS):
        return
    raise EvaluationSegmentRefused(f"{check} is measured on the tuning segment only (asked: {segment})")


# ---------------------------------------------------------------- inputs

@dataclass
class CellData:
    cell: injection.Cell
    entry: dict | None
    events: pd.DataFrame
    rows_changed: pd.DataFrame
    removed: np.ndarray
    bins: pd.DataFrame
    window: pd.DataFrame
    rows: dict[str, pd.DataFrame]
    logs: list[dict] = field(default_factory=list)
    batches_ok: int = 0
    batches_failed: int = 0
    planned: int = 0
    dropped: dict = field(default_factory=dict)  # reason -> planned events that did not survive (ok batches)
    failed_logs: list[dict] = field(default_factory=list)  # logs of failed batches (ADBench discards)
    removed_batch: np.ndarray = field(default_factory=lambda: np.zeros(0, object))  # batch of each removed uid
    # window cells: minutes outside each event interval where its changed rows land (injection.landing_bins); None = the
    # cache has no landing file (built before it was recorded)
    landing: pd.DataFrame | None = None


def load_cells(directory: Path, cells: Sequence[injection.Cell], protocol: Mapping) -> dict[str, CellData]:
    """Per cell: every ok batch of the cache concatenated (events, changed rows, removed uids, event bins, window and row
    patch units) and the batch logs."""
    manifest = json.loads((Path(directory) / "manifest.json").read_text(encoding="utf-8"))
    out = {}
    for cell in cells:
        parts = {"events": [], "rows_changed": [], "removed": [], "removed_batch": [], "bins": [], "window": [], "rows": {},
                 "landing": []}
        landing_files = event_batches = 0
        logs, ok, failed, planned, dropped, failed_logs = [], 0, 0, 0, {}, []
        for batch_id, entry in sorted(manifest["batches"].items()):
            if entry["cell"] != cell.id:
                continue
            if entry.get("status") != "ok":
                failed += 1
                failed_logs.append(entry.get("log", {}) or {})
                lost = int(entry.get("planned", 0) or 0)  # a failed batch's planned events injected nothing
                planned += lost
                if lost:
                    dropped["batch_failed"] = dropped.get("batch_failed", 0) + lost
                continue
            ok += 1
            logs.append(entry.get("log", {}))
            planned += int(entry.get("planned", 0) or 0)
            for reason, n in (entry.get("droppedByReason") or {}).items():
                dropped[reason] = dropped.get(reason, 0) + int(n)
            folder = Path(directory) / batch_id
            if not (folder / "events.parquet").exists():
                continue
            parts["events"].append(pd.read_parquet(folder / "events.parquet"))
            event_batches += 1
            if (folder / "landing_bins.parquet").exists():
                landing_files += 1
                parts["landing"].append(pd.read_parquet(folder / "landing_bins.parquet"))
            for name, target in (("changed_rows.parquet", "rows_changed"), ("event_bins.parquet", "bins"),
                                 ("window.parquet", "window")):
                if (folder / name).exists():
                    table = pd.read_parquet(folder / name)
                    if target == "rows_changed":
                        table["batch"] = batch_id  # the same uid can be changed in two batches (each its own copy)
                    parts[target].append(table)
            if (folder / "removed_uids.npy").exists():
                parts["removed"].append(np.load(folder / "removed_uids.npy"))
                parts["removed_batch"].append(np.full(len(parts["removed"][-1]), batch_id, dtype=object))
            for path in folder.glob("rows_*.parquet"):
                if path.name == "changed_rows.parquet":
                    continue
                kind = path.stem.split("_")[1]
                parts["rows"].setdefault(kind, []).append(pd.read_parquet(path))

        def joined(items):
            items = [i for i in items if len(i)]
            return pd.concat(items, ignore_index=True) if items else pd.DataFrame()

        out[cell.id] = CellData(cell, injection.cell_entry(cell, protocol), joined(parts["events"]),
                                joined(parts["rows_changed"]),
                                np.concatenate(parts["removed"]) if parts["removed"] else np.zeros(0, np.int64),
                                joined(parts["bins"]), joined(parts["window"]),
                                {k: joined(v) for k, v in parts["rows"].items()}, logs, ok, failed, planned, dropped,
                                failed_logs,
                                np.concatenate(parts["removed_batch"]) if parts["removed_batch"] else np.zeros(0, object),
                                # recorded only when EVERY batch with events has the file (a cell built partly
                                # before landing_bins existed is treated as not recorded)
                                joined(parts["landing"]) if landing_files and landing_files == event_batches else None)
    return out


@dataclass
class Normal:
    """Clean values of one segment (before injection) the checks compare against."""
    segment: str
    reference: dict  # dataset.row_reference
    rows: pd.DataFrame  # S rows of target keys: uid, adapter, process, elapsed
    bins: pd.DataFrame  # minute bins of target keys
    count_median: dict  # key -> active-minute median arrivals
    p95_median: dict  # key -> median elapsed_p95 of active minutes
    ticks: pd.DataFrame  # clean scorable ticks (ready, not excluded) of target keys


def normal_of(base: dataset.Base, segment: str) -> Normal:
    keys = base.target_keys(segment)
    rows = base.segment_rows(segment)
    keep = (rows["status"] == "S").to_numpy() & np.fromiter(((a, p) in keys for a, p in zip(rows["adapter"], rows["process"])),
                                                           bool, len(rows))
    table = pd.DataFrame({"uid": rows.loc[keep, "uid"].to_numpy(), "adapter": rows.loc[keep, "adapter"].to_numpy(),
                          "process": rows.loc[keep, "process"].to_numpy(),
                          "elapsed": rows.loc[keep, "elapsed_ms"].to_numpy(dtype="float64")})
    bins = base.bins[segment]
    bins = bins[np.fromiter(((a, p) in keys for a, p in zip(bins["adapter"], bins["process"])), bool, len(bins))]
    active = bins[bins["arrivals"] > 0]
    count_median = active.groupby(["adapter", "process"])["arrivals"].median().to_dict()
    p95_median = bins.dropna(subset=["elapsed_p95"]).groupby(["adapter", "process"])["elapsed_p95"].median().to_dict()
    ticks = base.ticks[segment]
    ticks = ticks[ticks["not_ready"].isna().to_numpy() & ~ticks["excluded"].astype(bool).to_numpy()
                  & np.fromiter(((a, p) in keys for a, p in zip(ticks["adapter"], ticks["process"])), bool, len(ticks))]
    return Normal(segment, base.row_reference(segment), table, bins, count_median, p95_median, ticks)


def _sample(values: np.ndarray, cap: int = SAMPLE_CAP) -> np.ndarray:
    values = np.asarray(values, dtype="float64")
    values = values[np.isfinite(values)]
    if len(values) > cap:
        values = values[np.sort(np.random.default_rng(SEED).choice(len(values), cap, replace=False))]
    return values


# ---------------------------------------------------------------- G1

def check_g1(entry: Mapping | None, cards: Mapping, rules: Mapping) -> dict:
    if entry is None:
        return {"pass": False, "reason": "not_in_catalog"}
    missing_cell = [f for f in rules["cellFields"] if entry.get(f) in (None, "", [], {})]
    card = cards.get(entry.get("causeCard"))
    missing_card = list(rules["cardFields"]) if card is None else [f for f in rules["cardFields"] if not card.get(f)]
    if entry.get("modification") not in injection.MODIFICATIONS:
        missing_cell.append("modification(level)")
    return {"pass": not missing_cell and not missing_card, "missingCellFields": missing_cell,
            "missingCardFields": missing_card, "causeCard": entry.get("causeCard"),
            "note": "fields only; the cause match itself is a person's check (cause_cards.csv)"}


# ---------------------------------------------------------------- G2

def check_g2(data: CellData, base: dataset.Base, segment: str, rules: Mapping) -> dict:
    changed = data.rows_changed
    counts = {"endBeforeStart": 0, "negativeElapsed": 0, "zeroElapsedCreated": 0, "gapOutsideKeyRange": 0,
              "windowCountNegativeOrFraction": 0, "windowFailRateOutside": 0}
    if len(changed):
        start, end = pd.to_datetime(changed["startTime"]), pd.to_datetime(changed["endTime"])
        elapsed = (end - start).dt.total_seconds().to_numpy() * 1000
        counts["endBeforeStart"] = int((end < start).sum())
        counts["negativeElapsed"] = int((elapsed < 0).sum())
        frame = base.frame
        clean = pd.Series(frame["elapsed_ms"].to_numpy(dtype="float64"), index=frame["uid"].to_numpy())
        uids = pd.to_numeric(changed["uid"], errors="coerce").astype("float64")
        source = pd.to_numeric(changed["clone_of"], errors="coerce").astype("float64").fillna(uids) \
            if "clone_of" in changed else uids
        before = clean.reindex(source.to_numpy().astype(np.int64)).to_numpy()
        # a row below 1 ms that was >= 1 ms (or new): built by the injection; a clone or stretch of a real 0 ms row is not
        zero = (elapsed >= 0) & (np.round(elapsed) < injection.MIN_ELAPSED_MS)  # negatives are counted above
        created = zero & ~(np.round(np.nan_to_num(before, nan=1.0)) < injection.MIN_ELAPSED_MS)
        counts["zeroElapsedCreated"] = int(created.sum())
        counts["zeroElapsedInherited"] = int((zero & ~created).sum())
        moved = changed["changed"].astype(str).str.contains("startTime").to_numpy() if "changed" in changed else np.zeros(len(changed), bool)
        if moved.any():
            times = base.time_values(segment)
            by_uid = times.set_axis(base.segment_rows(segment)["uid"].to_numpy(), axis=0)
            starts = pd.Series(base.segment_rows(segment)["startTime"].to_numpy(), index=base.segment_rows(segment)["uid"].to_numpy())
            part = changed[moved]
            info = by_uid.reindex(part["uid"].to_numpy())
            shift = (pd.to_datetime(part["startTime"]).to_numpy() - starts.reindex(part["uid"].to_numpy()).to_numpy())
            shift_ms = shift.astype("timedelta64[ms]").astype("float64")
            gap = info["gap"].to_numpy(dtype="float64") + shift_ms
            found = info["found"].fillna(False).to_numpy(dtype=bool)
            outside = 0
            for (adapter, process, g, f) in zip(part["adapter"], part["process"], gap, found):
                if not f:
                    continue
                ref = dataset.reference_for(base.row_reference(segment), adapter, process)
                low, high = (ref or {}).get("gapRange") or (np.nan, np.nan)
                outside += int(not (low <= g <= high))
            counts["gapOutsideKeyRange"] = int(outside)
    try:  # report-only value: a failure here never stops the validity result
        following = following_gap_outside(changed, base, segment)
    except Exception as error:  # noqa: BLE001
        following = {"status": "계산 실패", "error": f"{type(error).__name__}: {str(error)[:200]}"}
    report = {"followingRowsGapOutsideKeyRange": following}
    if len(data.bins):
        for column in ("arrivals", "completions"):
            values = data.bins[column].to_numpy(dtype="float64")
            counts["windowCountNegativeOrFraction"] += int(((values < 0) | (np.abs(values - np.round(values)) > 1e-9)).sum())
        rate = data.bins["fail_rate"].to_numpy(dtype="float64")
        counts["windowFailRateOutside"] = int(((rate < 0) | (rate > 1)).sum())
    # negativeElapsed is the same row as endBeforeStart (reported, not added twice)
    impossible = sum(v for k, v in counts.items() if k not in ("zeroElapsedInherited", "negativeElapsed"))
    logs = [*data.logs, *data.failed_logs]  # a failed ADBench batch consumed vectors too
    consumed = sum(int(log.get("vectorsConsumedAllDraws", log.get("vectorsUsed", 0)) or 0) for log in logs)
    discarded = sum(int(log.get("vectorsDiscardedAllDraws", log.get("vectorsDiscarded", 0)) or 0) for log in logs)
    reasons = {r: int(sum(int(log.get(r, 0) or 0) for log in logs)) for r in injection.DISCARD_REASONS}
    share = discarded / consumed if consumed else None
    discard_ok = share is None or share <= rules["maxDiscardShare"]
    return {"pass": impossible <= rules["maxImpossibleRows"] and discard_ok, "impossible": counts,
            "impossibleTotal": int(impossible), "reportOnly": report,
            "scope": "injected rows (predecessor gap only for rows whose START moved); reportOnly counts the rows that "
                     "follow an injected row and whose own predecessor gap left the key's observed range (not blocking)",
            "vectorsConsumed": consumed, "vectorsDiscarded": discarded,
            "discardShare": share, "discardByReason": reasons, "discardApplies": consumed > 0}


def following_gap_outside(changed: pd.DataFrame, base: dataset.Base, segment: str) -> int | None:
    """Report-only G2 value (not blocking): rows the injection did not change whose predecessor gap
    (`data.predecessor_detail`: the predecessor by depend process inside the transaction) moved because an injected row
    before them changed its END, and now falls outside the key's observed normal range. Computed on the transactions
    of the changed rows (clones are left out: their transaction id is synthetic and they have no successor). Batches
    are separate copies of the clean data (the same uid can be changed in two of them): counted per batch, summed."""
    if not len(changed) or "endTime" not in changed:
        return None
    if "batch" in changed and changed["batch"].nunique() > 1:
        return int(sum(_following_gap_outside_one(part, base, segment) for _, part in changed.groupby("batch", sort=True)))
    return _following_gap_outside_one(changed, base, segment)


def _following_gap_outside_one(changed: pd.DataFrame, base: dataset.Base, segment: str) -> int:
    from . import data

    rows = base.segment_rows(segment).set_index("uid", drop=False)
    uids = pd.to_numeric(changed["uid"], errors="coerce").dropna().astype(np.int64)
    own = changed.assign(uid=pd.to_numeric(changed["uid"], errors="coerce"))
    own = own[own["uid"].isin(rows.index)].drop_duplicates("uid", keep="last")
    if not len(own):
        return 0
    tx = set(rows.loc[own["uid"].astype(np.int64), "transactionId"].dropna().astype("object"))
    group = rows[rows["transactionId"].astype("object").isin(tx).to_numpy()]
    if not len(group):
        return 0
    after = group.copy()
    moved = own.set_index(own["uid"].astype(np.int64))
    inside = after.index.isin(moved.index)
    for column in ("startTime", "endTime"):
        after.loc[inside, column] = pd.to_datetime(moved.loc[after.index[inside], column]).to_numpy()
    before_gap, before_found, _ = data.predecessor_detail(group)
    after_gap, after_found, _ = data.predecessor_detail(after)
    untouched = ~after.index.isin(uids.to_numpy())
    shifted = untouched & after_found.to_numpy(dtype=bool) & ~np.isclose(
        np.nan_to_num(after_gap.to_numpy(dtype="float64"), nan=np.inf),
        np.nan_to_num(before_gap.to_numpy(dtype="float64"), nan=np.inf))
    outside = 0
    for adapter, process, value in zip(after["adapter"].to_numpy()[shifted], after["process"].to_numpy()[shifted],
                                       after_gap.to_numpy(dtype="float64")[shifted]):
        ref = dataset.reference_for(base.row_reference(segment), adapter, process)
        low, high = (ref or {}).get("gapRange") or (np.nan, np.nan)
        outside += int(not (low <= value <= high))
    return int(outside)


# ---------------------------------------------------------------- G3

def zero_events_without_arrivals(data: CellData) -> list[str]:
    """Zero-drop events none of whose minutes had arrivals before the injection: nothing could be stopped."""
    if data.cell.type not in ZERO_TYPES or not len(data.bins) or "arrivals_before" not in data.bins:
        return []
    before = data.bins.groupby("event_id")["arrivals_before"].apply(lambda s: bool(np.nansum(s.to_numpy()) > 0))
    return sorted(before.index[~before.to_numpy()])


def check_g3(data: CellData, rules: Mapping) -> dict:
    """Events that changed something (>= minEventsPerCellSeed) and planned events that injected nothing (planned - kept
    over every ok batch, top-ups included, by reason; plus zero-drop events without arrivals before) <= maxNothingInjected."""
    events_n = int(data.events["event_id"].nunique()) if len(data.events) else 0
    reasons = dict(data.dropped)
    empty = zero_events_without_arrivals(data)
    if empty:
        reasons["no_arrivals_before"] = len(empty)
    nothing = int(sum(reasons.values()))
    return {"pass": events_n >= rules["minEventsPerCellSeed"] and nothing <= rules["maxNothingInjected"],
            "events": events_n, "planned": int(data.planned), "nothingInjected": nothing,
            "nothingInjectedByReason": reasons, "batchesOk": data.batches_ok, "batchesFailed": data.batches_failed}


# ---------------------------------------------------------------- shared values

def _row_injected(data: CellData) -> pd.DataFrame:
    """Injected row units of the cell's input (or the first input present): adapter, process, elapsed_raw."""
    kind = data.cell.input or next(iter(sorted(data.rows)), None)
    table = data.rows.get(kind) if kind else None
    if table is None or not len(table):
        return pd.DataFrame(columns=["adapter", "process", "elapsed_raw"])
    return table[table["injected"].astype(bool)]


def _key_median_elapsed(normal: Normal, adapter, process) -> float:
    ref = dataset.reference_for(normal.reference, adapter, process)
    return float(ref["median"]) if ref and ref["median"] > 0 else np.nan


def values_for(data: CellData, normal: Normal) -> tuple[np.ndarray, np.ndarray, str, str] | None:
    """(injected ratios, normal ratios of the same keys, direction, value name): value / key normal median of the
    segment (fail rate: the rate itself). None when the cell has no value to compare."""
    cell = data.cell
    direction = DIRECTIONS.get(cell.type, "up")
    if (data.entry or {}).get("frame") == "row" or cell.generator in ("adbench", "custom", "server_p02"):
        injected = _row_injected(data)
        if not len(injected):
            return None
        keys = set(zip(injected["adapter"], injected["process"]))
        medians = {k: _key_median_elapsed(normal, *k) for k in keys}
        anomaly = injected["elapsed_raw"].to_numpy(dtype="float64") / np.array(
            [medians[k] for k in zip(injected["adapter"], injected["process"])])
        rows = normal.rows[np.fromiter(((a, p) in keys for a, p in zip(normal.rows["adapter"], normal.rows["process"])),
                                       bool, len(normal.rows))]
        base_values = rows["elapsed"].to_numpy(dtype="float64") / np.array(
            [medians[k] for k in zip(rows["adapter"], rows["process"])])
        return anomaly, _sample(base_values), direction, "row elapsed / key median"
    channel = WINDOW_CHANNEL.get(cell.type)
    if channel is None or not len(data.bins) or not len(data.events):
        return None
    key_of = dict(zip(data.events["event_id"], zip(data.events["adapter"], data.events["process"])))
    bins = data.bins.copy()
    bins["key"] = bins["event_id"].map(key_of)
    keys = set(bins["key"].dropna())
    normal_bins = normal.bins[np.fromiter(((a, p) in keys for a, p in zip(normal.bins["adapter"], normal.bins["process"])),
                                          bool, len(normal.bins))]
    if channel == "fail_rate":
        return (bins[channel].dropna().to_numpy(dtype="float64"), _sample(normal_bins[channel].dropna().to_numpy()),
                direction, "fail rate per minute")
    medians = normal.count_median if channel in ("arrivals", "completions") else normal.p95_median
    scale = bins["key"].map(lambda k: medians.get(k, np.nan)).to_numpy(dtype="float64")
    anomaly = bins[channel].to_numpy(dtype="float64") / scale
    normal_scale = np.array([medians.get(k, np.nan) for k in zip(normal_bins["adapter"], normal_bins["process"])])
    reference = normal_bins[channel].to_numpy(dtype="float64") / normal_scale
    return anomaly[np.isfinite(anomaly)], _sample(reference), direction, f"{channel} per minute / key median"


def single_value_auc(anomaly: np.ndarray, normal: np.ndarray) -> float | None:
    from scipy.stats import rankdata

    anomaly, normal = np.asarray(anomaly, float), np.asarray(normal, float)
    anomaly, normal = anomaly[np.isfinite(anomaly)], normal[np.isfinite(normal)]
    if not len(anomaly) or not len(normal):
        return None
    ranks = rankdata(np.r_[normal, anomaly])
    n_a, n_n = len(anomaly), len(normal)
    return float((ranks[n_n:].sum() - n_a * (n_a + 1) / 2) / (n_a * n_n))


def directed_auc(anomaly, normal, direction: str) -> float | None:
    auc = single_value_auc(anomaly, normal)
    if auc is None:
        return None
    if direction == "down":
        return 1.0 - auc
    if direction == "both":
        return max(auc, 1.0 - auc)
    return auc


# ---------------------------------------------------------------- G4

@dataclass
class Rules:
    row: baselines.RowRule
    window: baselines.WindowRules


def fit_rules(base: dataset.Base) -> Rules:
    """The fixed one-line rules of the preview, fitted on training only (rows: adapter p99; window: key p99)."""
    train = base.segment_rows("train")
    train = train[(train["status"] == "S").to_numpy()]
    return Rules(baselines.RowRule.fit(train["adapter"], train["elapsed_ms"]),
                 baselines.WindowRules.fit(base.ticks["train"], base.reference.table))


def check_g4(data: CellData, normal: Normal, rules: Rules, segment: str) -> dict:
    _refuse_eval(segment, "G4")
    events_table = data.events
    record = {}
    for column, name in (("target_sigma", "sigmaDistance"), ("x_median_elapsed", "elapsedMultiple"),
                         ("x_median", "multiple"), ("target_multiple", "countMultiple"),
                         ("x_median_elapsed_train", "elapsedMultipleTrain"), ("x_median_train", "multipleTrain"),
                         ("target_multiple_train", "countMultipleTrain"), ("realized_multiple", "realizedCountMultiple")):
        if column in events_table and pd.to_numeric(events_table[column], errors="coerce").notna().any():
            values = pd.to_numeric(events_table[column], errors="coerce").dropna()
            record[name] = {"median": float(values.median()), "min": float(values.min()), "max": float(values.max())}
    rule_text = events_table["strength_rule"].dropna().astype(str).unique().tolist() if "strength_rule" in events_table else []
    out = {"strength": record, "strengthRule": rule_text[:3], "pointKind": _point_kind(data.cell)}
    values = values_for(data, normal)
    if values is not None:
        anomaly, reference, _, name = values
        positions = [difficulty.normal_quantile(reference, v) for v in [float(np.median(anomaly))]] if len(anomaly) else [None]
        out["normalQuantileOfMedian"] = positions[0]
        out["value"] = name
    if (data.entry or {}).get("frame") == "row" or data.cell.generator in ("adbench", "custom", "server_p02"):
        injected = _row_injected(data)
        score = rules.row.score(injected["adapter"], injected["elapsed_raw"]) if len(injected) else np.zeros(0)
        clean = normal.rows
        keys = set(zip(injected["adapter"], injected["process"]))
        same = clean[np.fromiter(((a, p) in keys for a, p in zip(clean["adapter"], clean["process"])), bool, len(clean))]
        same = same.iloc[np.sort(np.random.default_rng(SEED).choice(len(same), min(len(same), SAMPLE_CAP), replace=False))] \
            if len(same) else same
        floor = rules.row.score(same["adapter"], same["elapsed"]) if len(same) else np.zeros(0)
        out.update({"previewRule": "row elapsed > adapter training p99", "unit": "row",
                    "preview": float(np.mean(score > 1)) if len(score) else None, "units": int(len(score)),
                    "floor": float(np.mean(floor > 1)) if len(floor) else None, "floorUnits": int(len(floor))})
    else:
        window = data.window[data.window["injected"].astype(bool)] if len(data.window) else data.window
        score = rules.window.scores(window)["rule_any"].to_numpy() if len(window) else np.zeros(0)
        keys = set(zip(window["adapter"], window["process"])) if len(window) else set()
        clean = normal.ticks[np.fromiter(((a, p) in keys for a, p in zip(normal.ticks["adapter"], normal.ticks["process"])),
                                         bool, len(normal.ticks))]
        floor = rules.window.scores(clean)["rule_any"].to_numpy() if len(clean) else np.zeros(0)
        out.update({"previewRule": "any of the three window one-line rules (zero / spike / slow)", "unit": "tick",
                    "preview": float(np.mean(score > 1)) if len(score) else None, "units": int(len(score)),
                    "floor": float(np.mean(floor > 1)) if len(floor) else None, "floorUnits": int(len(floor))})
    return out


def _point_kind(cell: injection.Cell) -> str:
    return difficulty.point_kind(cell.level, cell.type)


# ---------------------------------------------------------------- G5

def check_g5_values(data: CellData, normal: Normal, rules: Mapping, segment: str) -> dict:
    """Reported values of G5 (the blocking part is `apply_g5_monotonic` over the strength points)."""
    from scipy.stats import ks_2samp, wasserstein_distance

    _refuse_eval(segment, "G5")
    values = values_for(data, normal)
    if values is None:
        return {"applies": False, "reason": "no_value"}
    anomaly, reference, direction, name = values
    if len(anomaly) < 2 or len(reference) < 2:
        return {"applies": False, "reason": "too_few_values", "value": name}
    log_a, log_n = np.log(np.maximum(anomaly, 1e-6)), np.log(np.maximum(reference, 1e-6))
    q = rules["outsideQuantile"]
    high, low = np.quantile(reference, q), np.quantile(reference, 1 - q)
    if direction == "down":
        outside = float(np.mean(anomaly < low))
    elif direction == "both":
        outside = float(np.mean((anomaly > high) | (anomaly < low)))
    else:
        outside = float(np.mean(anomaly > high))
    return {"applies": True, "value": name, "direction": direction, "n": int(len(anomaly)), "normalN": int(len(reference)),
            "ks": float(ks_2samp(log_a, log_n).statistic), "wasserstein": float(wasserstein_distance(log_a, log_n)),
            "singleValueAuc": directed_auc(anomaly, reference, direction), "shareOutsideNormal": outside,
            "outsideQuantile": q}


def apply_g5_monotonic(results: dict[str, dict], cells: Mapping[str, injection.Cell], rules: Mapping) -> None:
    """Blocking G5: along the strength order of one (generator, type, variant, input) the AUC of a judge point must not
    be lower than the previous judge point's by more than maxAucDrop (+ tolerance). A drop fails every judge point of
    that curve. Reference points are on the curve and never block (pass None). Single-point cells and the FM main
    cell: not applicable (pass None)."""
    tolerance = float(rules.get("tolerance", 1e-9))
    groups: dict[tuple, list[str]] = {}
    for cell_id, cell in cells.items():
        groups.setdefault((cell.generator, cell.type, cell.variant, cell.input), []).append(cell_id)
    for members in groups.values():
        ordered = sorted(members, key=lambda c: difficulty.strength_rank(cells[c].level))
        judged = [c for c in ordered if _point_kind(cells[c]) == "judge"]
        g5 = {c: results[c].setdefault("G5", {}) for c in ordered}
        curve = [{"cell": c, "auc": g5[c].get("singleValueAuc"), "pointKind": _point_kind(cells[c])} for c in ordered]
        single = len(judged) < 2 or (cells[ordered[0]].generator, cells[ordered[0]].type) == FM_MAIN
        if single:
            for c in ordered:
                g5[c]["pass"] = None
                g5[c]["monotonic"] = "not_applicable"
                g5[c]["curve"] = curve
            continue
        aucs = [g5[c].get("singleValueAuc") for c in judged]
        drops = [(judged[i - 1], judged[i], aucs[i - 1] - aucs[i]) for i in range(1, len(judged))
                 if aucs[i] is not None and aucs[i - 1] is not None
                 and aucs[i - 1] - aucs[i] > rules["maxAucDrop"] + tolerance]
        missing = any(a is None for a in aucs)
        for c in ordered:
            g5[c]["curve"] = curve
            g5[c]["drops"] = [{"from": a, "to": b, "drop": round(d, 4)} for a, b, d in drops]
            if c in judged:
                g5[c]["pass"] = False if drops else (None if missing else True)
            else:
                g5[c]["pass"] = None
                g5[c]["monotonic"] = "reference_point"


# ---------------------------------------------------------------- G6

def spike_five_minute_values(data: CellData, normal: Normal) -> tuple[np.ndarray, np.ndarray] | None:
    """Synthetic spike in the customer burst unit: arrivals summed over 5 minutes inside each event, and the same keys'
    normal 5-minute sums, both / the key's normal median of 5-minute sums."""
    from .external import rq34

    if not len(data.bins) or not len(data.events):
        return None
    key_of = dict(zip(data.events["event_id"], zip(data.events["adapter"], data.events["process"])))
    medians, normal_parts, anomaly_parts = {}, [], []
    for key in set(key_of.values()):
        group = normal.bins[(normal.bins["adapter"] == key[0]).to_numpy() & (normal.bins["process"] == key[1]).to_numpy()]
        _, five = rq34._rolling5(group["bin"].to_numpy(dtype=np.int64), group["arrivals"].to_numpy(dtype="float64"))
        median = float(np.median(five)) if len(five) else 0.0
        if median > 0:
            medians[key] = median
            normal_parts.append(five / median)
    for event_id, group in data.bins.groupby("event_id"):
        key = key_of.get(event_id)
        if key not in medians:
            continue
        minutes = group.sort_values("bin")["arrivals"].to_numpy(dtype="float64")
        if len(minutes) >= 5:
            anomaly_parts.append(np.convolve(minutes, np.ones(5), mode="valid") / medians[key])
    if not anomaly_parts or not normal_parts:
        return None
    return np.concatenate(anomaly_parts), _sample(np.concatenate(normal_parts))


def customer_cases(base: dataset.Base, burst: Mapping | None, protocol: Mapping) -> dict:
    """Customer cases per user type (protocol validity.G6.cases): {type: {"anomaly", "normal", "value"}} or None.
    Training + tuning days only; the values are ratios to each key's own normal median."""
    out: dict = {"sudden_spike": None, "zero_drop": None, "feature_mismatch": None, "gradual_drift": None}
    if burst:
        sample = burst.get("sudden_spike_count") or {}
        if sample.get("anomaly") is not None and len(sample["anomaly"]):
            out["sudden_spike"] = {"anomaly": np.asarray(sample["anomaly"], float), "normal": _sample(sample["normal"]),
                                   "value": "arrivals_5 / key median (customer burst day, cause unconfirmed)"}
    bins = pd.concat([base.bins["train"], base.bins["tune"]], ignore_index=True)
    active = bins[bins["arrivals"] > 0]
    medians = active.groupby(["adapter", "process"])["arrivals"].median()
    scale = pd.Series(list(zip(bins["adapter"], bins["process"]))).map(medians.to_dict()).to_numpy(dtype="float64")
    ratio = bins["arrivals"].to_numpy(dtype="float64") / scale
    minute = events.minute_of_day_kst(bins["bin"].to_numpy())
    guard = int(protocol["injection"].get("midnightGuardMinutes", 0))
    early = minute < guard  # the injection's midnight guard: no synthetic event is placed there
    if early.any():
        out["zero_drop"] = {"anomaly": _sample(ratio[early]), "normal": _sample(ratio[~early]),
                            "value": f"arrivals per minute / key active median, the {guard} minutes after midnight KST "
                                     "(midnight guard; probably a daily schedule)"}
    rows = pd.concat([base.segment_rows("train"), base.segment_rows("tune")])
    s = rows[(rows["status"] == "S").to_numpy()]
    key_median = s.groupby(["adapter", "process"])["elapsed_ms"].median()
    other = rows[rows["status"].isin(["F", "P", "Z"]).to_numpy() & rows["elapsed_ms"].notna().to_numpy()]
    if len(other):
        def ratio_of(frame):
            m = pd.Series(list(zip(frame["adapter"], frame["process"]))).map(key_median.to_dict()).to_numpy(dtype="float64")
            with np.errstate(divide="ignore", invalid="ignore"):
                return frame["elapsed_ms"].to_numpy(dtype="float64") / np.where(m > 0, m, np.nan)
        out["feature_mismatch"] = {"anomaly": _sample(ratio_of(other)), "normal": _sample(ratio_of(s)),
                                   "value": "row elapsed / key S median of non-S rows (F / P / Z)"}
    return out


def check_g6(data: CellData, normal: Normal, cases: Mapping, rules: Mapping, segment: str,
             extra_cases: Sequence[Mapping] = ()) -> dict:
    """G6 against the primary customer case of the cell's user type (decides `observation`), plus every extra observed
    case (`extraCases`, report only: never changes `observation` or the status)."""
    _refuse_eval(segment, "G6")
    user_type = (data.entry or {}).get("userType")
    out = _g6_primary(data, normal, cases, rules, user_type)
    if extra_cases:
        out["extraCases"] = [extra_case_result(data, normal, case, rules, user_type) for case in extra_cases]
    return out


NOT_COMPARED_SHAPE = "not compared: shape differs (견주지 않음, 모양 다름)"


def extra_case_result(data: CellData, normal: Normal, case: Mapping, rules: Mapping, user_type: str | None) -> dict:
    """One extra observed case against one cell (report only). A case is compared only with the user type it names
    (`compareType`); a case naming no type (a level shift has no matching type) is listed as not compared."""
    head = {"label": case.get("label"), "cause": case.get("cause"), "inSplit": case.get("inSplit"),
            "shape": case.get("shape"), "compareType": case.get("compareType")}
    if not case.get("compareType"):
        return {**head, "comparedWith": None, "text": NOT_COMPARED_SHAPE}
    if case["compareType"] != user_type:
        return {**head, "comparedWith": None, "text": "another user type than this cell"}
    result = _g6_primary(data, normal, {user_type: case}, rules, user_type)
    return {**head, "comparedWith": user_type, "observation": result.get("observation"),
            "overlap": result.get("overlap"), "unit": result.get("unit"), "text": result.get("text")}


def _g6_primary(data: CellData, normal: Normal, cases: Mapping, rules: Mapping, user_type: str | None) -> dict:
    from . import aggregate

    case = cases.get(user_type)
    if case is None:
        return {"case": None, "observation": False, "text": "no customer case (관측 근거 없음)"}
    values = values_for(data, normal)
    same_kind = values is not None and (
        (user_type == "sudden_spike" and "arrivals" in values[3])
        or (user_type == "zero_drop" and "arrivals" in values[3])
        or (user_type == "feature_mismatch" and "elapsed" in values[3]))
    if not same_kind:
        return {"case": case["value"], "observation": False,
                "text": "the customer case measures another value than this cell (관측 근거 없음 for this cell)"}
    anomaly, reference, _, _ = values
    unit = "per minute"
    if user_type == "sudden_spike":  # the customer burst sample is in 5-minute sums: same unit on the synthetic side
        five = spike_five_minute_values(data, normal)
        if five is None:
            return {"case": case["value"], "observation": False, "text": "no 5-minute synthetic value (관측 근거 없음)"}
        anomaly, reference = five
        unit = "5-minute sum"
    result = aggregate.rq3_compare(anomaly, reference, case["anomaly"], case["normal"],
                                   {"rq3": {"bootstrap": rules["bootstrap"], "interval": rules["interval"],
                                            "minAgreeing": 99}}, seed=SEED)
    if result.get("verdict") == "cannot_judge":  # counts as no observation (protocol validity.G6.cannotJudge)
        return {"case": case["value"], "observation": False, "overlap": None, "reason": result.get("reason"),
                "unit": unit, "text": "comparison cannot be judged (관측 근거 없음)"}
    stats = {k: v for k, v in result["statistics"].items() if k in rules["statistics"]}
    agreeing = int(sum(v["agree"] for v in stats.values()))
    return {"case": case["value"], "observation": True, "overlap": f"{agreeing}/{len(stats)}",
            "statistics": stats, "leftOut": rules["leftOut"], "unit": unit}


# ---------------------------------------------------------------- G7

def _ratio_g7(data: CellData, rule: Mapping, column: str, strength_column: str | None) -> dict:
    """Per event: mean realized `column` over the targeted minutes / the target; target = the event's strength column
    (a constant k x key median every minute) or, without one, the generator's own per-minute target. Pass = event
    median inside medianRatio and >= minShareAtLeast of the events at >= atLeast."""
    target_column = f"target_{column}"
    if target_column not in data.bins:
        return {"applies": True, "pass": False, "reason": "no_targeted_minutes"}
    strength = None
    if strength_column is not None:
        if strength_column not in data.events:
            return {"applies": True, "pass": False, "reason": f"no_{strength_column}"}
        strength = dict(zip(data.events["event_id"], pd.to_numeric(data.events[strength_column], errors="coerce")))
    ratios = []
    no_value = planned_minutes = 0
    for event_id, group in data.bins.groupby("event_id"):
        planned = group[target_column].notna()
        if not planned.any():
            continue
        want = strength.get(event_id, np.nan) if strength is not None else group.loc[planned, target_column].mean()
        values = group.loc[planned, column]
        planned_minutes += int(planned.sum())
        no_value += int(values.isna().sum())  # a targeted minute with no row: no value, left out of the mean
        got = values.mean()
        ratios.append(got / want if want > 0 else np.nan)
    ratios = np.asarray(ratios, float)
    ratios = ratios[np.isfinite(ratios)]
    if not len(ratios):
        return {"applies": True, "pass": False, "reason": "no_targeted_minutes"}
    median, share = float(np.median(ratios)), float(np.mean(ratios >= rule["atLeast"]))
    low, high = rule["medianRatio"]
    return {"applies": True, "pass": bool(low <= median <= high and share >= rule["minShareAtLeast"]),
            "realizedOverTargetMedian": median, "shareAtLeast": share, "atLeast": rule["atLeast"],
            "events": int(len(ratios)), "column": column,
            "targetedMinutes": int(planned_minutes), "targetedMinutesNoValue": int(no_value),
            "target": ("strength point x key median every minute" if strength is not None
                       else "generator target per minute")}


def check_g7(data: CellData, rules: Mapping, midnight_guard: int) -> dict:
    cell, entry = data.cell, data.entry or {}
    if entry.get("frame") != "window" or not len(data.bins) or not len(data.events):
        applies = entry.get("frame") == "window" and cell.type in SPIKE_TYPES | ZERO_TYPES | DRIFT_TYPES | DROP_TYPES \
            | DECLINE_TYPES
        return {"applies": applies, "pass": False if applies else None,
                "reason": "no_event_bins" if applies else "not_applicable"}
    bins = data.bins
    if cell.type in ELAPSED_SPIKE_TYPES:
        # 1-b (user decision 2026-12-12): the shape check is the elapsed multiple; the count part stays recorded
        # (1-a evidence), never blocking here
        out = _ratio_g7(data, rules["sudden_spike_elapsed"], "elapsed_p95", "g7_target_elapsed")
        if "target_arrivals" in data.bins and data.bins["target_arrivals"].notna().any():
            out["countPart"] = _ratio_g7(data, rules["sudden_spike"], "arrivals", None)
            out["countPartRole"] = "report only (1-a evidence)"
        return out
    if cell.type in SPIKE_TYPES | DROP_TYPES:
        rule = rules["sharp_drop" if cell.type in DROP_TYPES else "sudden_spike"]
        return _ratio_g7(data, rule, "arrivals", "g7_target_arrivals" if cell.type in STRENGTH_TARGET_TYPES else None)
    if cell.type in ZERO_TYPES:
        rule = rules["zero_drop"]
        overlap = int(sum(events.touches_midnight(int(e.start_bin), int(e.end_bin), midnight_guard)
                          for e in data.events.itertuples(index=False)))
        after = bins["arrivals"].to_numpy(dtype="float64")
        before = (bins["arrivals_before"].to_numpy(dtype="float64") if "arrivals_before" in bins
                  else np.ones(len(bins)))  # a cache without the column: every minute counts as active
        empty = set(zero_events_without_arrivals(data))
        active = (before > 0) & ~bins["event_id"].isin(empty).to_numpy()
        zero_share_all = float(np.mean(after == 0))
        zero_share = float(np.mean(after[active] == 0)) if active.any() else None
        per_event = bins[active].assign(zero=after[active] == 0).groupby("event_id")["zero"].mean()
        needs_zero = cell.type in ZERO_REQUIRED
        passed = overlap <= rule["maxMidnightOverlap"] and (
            not needs_zero or (zero_share is not None and zero_share >= rule["minZeroMinuteShare"]))
        return {"applies": True, "pass": bool(passed), "zeroMinuteShare": zero_share,
                "zeroMinuteShareAllMinutes": zero_share_all, "activeMinutesBefore": int(active.sum()),
                "eventsWithoutArrivalsBefore": len(empty),
                "zeroMinuteShareEventMedian": float(per_event.median()) if len(per_event) else None,
                "zeroShareRequired": needs_zero, "midnightOverlapEvents": overlap,
                "midnightGuardMinutes": midnight_guard}
    if cell.type in DRIFT_TYPES:
        from scipy.stats import spearmanr

        rule = rules["gradual_drift"]
        # end target (coordinator review 4, as 3-b): the constant k x key elapsed p95 median of the event
        # (g7_target_elapsed); an event without it (e.g. the cross-check gradual_degradation) keeps the generator's own
        # per-minute target
        goal = (dict(zip(data.events["event_id"], pd.to_numeric(data.events["g7_target_elapsed"], errors="coerce")))
                if "g7_target_elapsed" in data.events else {})
        rhos, ends = [], []
        constant = per_minute = 0
        for event_id, group in bins.groupby("event_id"):
            group = group.sort_values("bin")
            got = group["elapsed_p95"].to_numpy(dtype="float64")
            ok = np.isfinite(got)
            if ok.sum() >= 3 and np.ptp(got[ok]) > 0:
                rhos.append(float(spearmanr(np.arange(len(got))[ok], got[ok]).statistic))
            tail = group.tail(rule["endMinutes"])
            have = tail["elapsed_p95"].to_numpy(dtype="float64")
            fixed = goal.get(event_id, np.nan)
            if np.isfinite(fixed) and fixed > 0:
                want = np.full(len(have), fixed)
                constant += 1
            else:
                want = tail["target_elapsed_p95"].to_numpy(dtype="float64")
                per_minute += 1
            good = np.isfinite(want) & np.isfinite(have) & (want > 0)
            if good.any():
                ends.append(float(np.median(have[good] / want[good])))
        if not rhos or not ends:
            return {"applies": True, "pass": False, "reason": "too_few_minutes_with_rows"}
        rho, end = float(np.median(rhos)), float(np.median(ends))
        low, high = rule["endRatio"]
        return {"applies": True, "pass": bool(rho >= rule["minSpearman"] and low <= end <= high),
                "spearmanEventMedian": rho, "endRatioEventMedian": end, "events": int(len(rhos)),
                "endTarget": "k x key elapsed p95 median (event column g7_target_elapsed)",
                "eventsConstantEndTarget": int(constant), "eventsGeneratorEndTarget": int(per_minute)}
    if cell.type in DECLINE_TYPES:
        from scipy.stats import spearmanr

        rule = rules["gradual_decline"]
        strength = dict(zip(data.events["event_id"], pd.to_numeric(data.events.get("g7_target_arrivals"), errors="coerce")))
        rhos, ends = [], []
        for event_id, group in bins.groupby("event_id"):
            group = group.sort_values("bin")
            got = group["arrivals"].to_numpy(dtype="float64")
            if len(got) >= 3 and np.ptp(got) > 0:
                rhos.append(float(spearmanr(np.arange(len(got)), got).statistic))
            want = strength.get(event_id, np.nan)
            if np.isfinite(want) and want > 0:
                ends.append(float(group.tail(rule["endMinutes"])["arrivals"].mean() / want))
        if not rhos or not ends:
            return {"applies": True, "pass": False, "reason": "too_few_minutes_with_rows"}
        rho, end = float(np.median(rhos)), float(np.median(ends))
        low, high = rule["endRatio"]
        # weak-check record (coordinator review 4): the END TARGET (fraction x key median) below 3 per minute
        targets = pd.to_numeric(data.events["g7_target_arrivals"], errors="coerce") if "g7_target_arrivals" in data.events \
            else pd.Series(np.nan, index=data.events.index)
        ev = data.events
        key_list = (list(zip(ev["adapter"], ev["process"])) if {"adapter", "process"} <= set(ev.columns)
                    else list(ev["event_id"]))
        low_keys = {k for k, m in zip(key_list, targets) if np.isfinite(m) and m < LOW_END_TARGET_PER_MINUTE}
        return {"applies": True, "pass": bool(rho <= -rule["minSpearman"] and low <= end <= high),
                "spearmanEventMedian": rho, "endRatioEventMedian": end, "events": int(len(rhos)),
                "target": "end = fraction x key median (event column g7_target_arrivals)",
                "keysEndTargetBelow3PerMinute": int(len(low_keys)),
                "eventsEndTargetBelow3PerMinute": int(np.sum(np.isfinite(targets) & (targets < LOW_END_TARGET_PER_MINUTE))),
                "keys": int(len(set(key_list))),
                "endRatioNote": "weak check on low-count events: the realized counts are whole rows, so with an end "
                                "target (fraction x key median) below 3 per minute the end ratio moves in steps of 1/3 "
                                "or more and rounding alone can put it inside or outside endRatio"}
    return {"applies": False, "pass": None, "reason": "not_applicable"}


# ---------------------------------------------------------------- AB: abrupt change (2-a / 2-b; recorded for 3-b)

ABRUPT_SUBTYPES = ("2-a", "2-b")


def _constant_level(cell_type: str, event) -> float:
    """The constant target level of an event: 0 for a full stop; fraction x key median for a drop (g7_target_arrivals,
    else target_multiple x count_median). Never the generator's per-minute target."""
    if cell_type in ZERO_TYPES:
        return 0.0
    level = pd.to_numeric(pd.Series([event.get("g7_target_arrivals")]), errors="coerce").iloc[0]
    if not np.isfinite(level):
        multiple = pd.to_numeric(pd.Series([event.get("target_multiple")]), errors="coerce").iloc[0]
        median = pd.to_numeric(pd.Series([event.get("count_median")]), errors="coerce").iloc[0]
        level = multiple * median if np.isfinite(multiple) and np.isfinite(median) else np.nan
    return float(level)


def check_abrupt(data: CellData, base: dataset.Base, rules: Mapping, segment: str, record_only: bool = False) -> dict:
    """AB (protocol validity.AB, user decision 2026-12-12): the drop is reached within the first windowMinutes minutes
    (constant level) and most of the event's change is already there (early share vs the preceding normal minutes).
    Blocking for 2-a / 2-b; `record_only` (3-b) computes the same numbers with pass None (never a pass condition)."""
    _refuse_eval(segment, "AB")
    entry = data.entry or {}
    if entry.get("frame") != "window" or not len(data.bins) or not len(data.events):
        return {"applies": True, "pass": None if record_only else False, "reason": "no_event_bins"}
    width, before_n = int(rules["windowMinutes"]), int(rules["normalMinutes"])
    low, high = rules["reachRatio"]
    clean = base.bins[segment]
    keys = set(zip(data.events["adapter"], data.events["process"]))
    clean = clean[np.fromiter(((a, p) in keys for a, p in zip(clean["adapter"], clean["process"])), bool, len(clean))]
    series = {key: group.set_index("bin")["arrivals"] for key, group in clean.groupby(["adapter", "process"], sort=False)}
    by_event = {row["event_id"]: row for row in data.events.to_dict("records")}
    reached, early, counterfactual = [], [], []
    not_judged = {"no_constant_level": 0, "no_active_minute": 0}
    no_drop = 0
    for event_id, group in data.bins.groupby("event_id"):
        event = by_event.get(event_id)
        if event is None:
            continue
        group = group.sort_values("bin")
        first = group.head(width)
        after = first["arrivals"].to_numpy(dtype="float64")
        level = _constant_level(data.cell.type, event)
        if data.cell.type in ZERO_TYPES:
            active = (first["arrivals_before"].to_numpy(dtype="float64") > 0 if "arrivals_before" in first
                      and first["arrivals_before"].notna().all() else np.ones(len(first), bool))
            if not active.any():
                not_judged["no_active_minute"] += 1
                reached.append(False)
            else:
                reached.append(bool(((after == 0) & active).any()))
        elif not (np.isfinite(level) and level > 0):
            not_judged["no_constant_level"] += 1
            reached.append(False)
        else:
            ratio = after / level
            reached.append(bool(((ratio >= low) & (ratio <= high)).any()))
        start = int(group["bin"].iloc[0])
        key = (event["adapter"], event["process"])
        before = series.get(key)
        normal = float(before.reindex(range(start - before_n, start)).fillna(0.0).mean()) if before is not None else 0.0
        whole = normal - float(group["arrivals"].mean())
        if whole > 0:
            early.append((normal - float(np.mean(after))) / whole)
        else:
            no_drop += 1
        if "arrivals_before" in group and group["arrivals_before"].notna().all():
            drop = group["arrivals_before"].to_numpy(dtype="float64") - group["arrivals"].to_numpy(dtype="float64")
            if drop.mean() > 0:
                counterfactual.append(float(drop[:width].mean() / drop.mean()))
    if not reached:
        return {"applies": True, "pass": None if record_only else False, "reason": "no_event_bins"}
    reach_share = float(np.mean(reached))
    early_median = float(np.median(early)) if early else None
    would_pass = bool(reach_share >= rules["minReachShare"] and early_median is not None
                      and early_median >= rules["minEarlyShare"])
    return {"applies": True, "pass": None if record_only else would_pass,
            **({"recordOnly": True, "wouldPass": would_pass} if record_only else {}),
            "reachShare": reach_share, "events": int(len(reached)), "eventsNotJudged": not_judged,
            "earlyShareEventMedian": early_median, "earlyShareEvents": int(len(early)), "eventsWithoutDrop": int(no_drop),
            "earlyShareCounterfactualMedian": float(np.median(counterfactual)) if counterfactual else None,
            "windowMinutes": width, "normalMinutes": before_n, "minReachShare": rules["minReachShare"],
            "minEarlyShare": rules["minEarlyShare"],
            "level": "0 (full stop)" if data.cell.type in ZERO_TYPES else "fraction x key median (constant)"}


# ---------------------------------------------------------------- GR: changed values inside the usual range (4-a / 4-b)

RANGE_SUBTYPES = ("4-a", "4-b")
WINDOW_RANGE_CHANNELS = ("arrivals", "completions", "fail_rate", "elapsed_p95")
LANDING_RANGE_CHANNELS = ("completions", "elapsed_p95")  # judged at the landing minutes (injection.landing_bins)


def _key_ranges(table: pd.DataFrame, column: str, low_q: float, high_q: float, min_values: int) -> dict:
    out = {}
    for key, group in table.groupby(["adapter", "process"], sort=False):
        values = group[column].to_numpy(dtype="float64")
        values = values[np.isfinite(values)]
        if len(values) >= min_values:
            out[key] = (float(np.quantile(values, low_q)), float(np.quantile(values, high_q)))
    return out


def check_range(data: CellData, base: dataset.Base, rules: Mapping, segment: str) -> dict:
    """GR (protocol validity.GR, user decision 2026-12-12): every value the generator changed lies inside the event
    key's usual range = the training segment's [lowQuantile, highQuantile] of that value (window: the channel per active
    minute; row: S-row elapsed). Pass = share inside >= minInRangeShare. A key with fewer than minValuesPerKey training
    values has no range: its values count as OUTSIDE (blocking side; counted in valuesNoKeyRangeCountedOutside and
    keysNotJudged). A window minute with no value (NaN) is left out and counted (windowMinutesNoValue); no value = fail.
    Window cells also judge completions and elapsed p95 at the landing minutes (injection.landing_bins: where the
    event's changed rows end outside its interval, e.g. delayed completions at end_bin + 1), pooled into the same share
    and reported apart (`landing`); a window cache without that record fails (landing_minutes_not_recorded).
    Reported beside it: the same share for the segment's clean values of the same keys (the evidence for the number)."""
    _refuse_eval(segment, "GR")
    low_q, high_q, min_values = rules["lowQuantile"], rules["highQuantile"], int(rules["minValuesPerKey"])
    inside = total = 0
    normal_inside = normal_total = 0
    not_judged: set = set()
    unjudged_values = nan_values = 0
    by_column = {}
    landing_info: dict = {"recorded": None, "note": "row frame: every changed row is judged wherever it ends (the row is "
                                                    "the unit), so there is no separate landing minute"}
    entry = data.entry or {}
    if entry.get("frame") == "window":
        if not len(data.bins) or not len(data.events):
            return {"applies": True, "pass": False, "reason": "no_event_bins"}
        key_of = dict(zip(data.events["event_id"], zip(data.events["adapter"], data.events["process"])))
        bins = data.bins.assign(adapter=data.bins["event_id"].map(lambda e: key_of[e][0]),
                                process=data.bins["event_id"].map(lambda e: key_of[e][1]))
        train = base.bins["train"]
        train = train[(train["arrivals"] > 0) | (train["completions"] > 0)]
        clean = base.bins[segment]
        clean = clean[(clean["arrivals"] > 0) | (clean["completions"] > 0)]
        keys = set(key_of.values())
        clean = clean[np.fromiter(((a, p) in keys for a, p in zip(clean["adapter"], clean["process"])), bool, len(clean))]
        for channel in WINDOW_RANGE_CHANNELS:
            target = f"target_{channel}"
            if target not in bins:
                continue
            moved = bins[bins[target].notna()]
            if not len(moved):
                continue
            ranges = _key_ranges(train, channel, low_q, high_q, min_values)
            got = moved[channel].to_numpy(dtype="float64")
            lows = np.array([ranges.get(k, (np.nan, np.nan))[0] for k in zip(moved["adapter"], moved["process"])])
            highs = np.array([ranges.get(k, (np.nan, np.nan))[1] for k in zip(moved["adapter"], moved["process"])])
            has_value = np.isfinite(got)
            judged = np.isfinite(lows) & has_value
            not_judged |= {k for k in zip(moved["adapter"], moved["process"]) if k not in ranges}
            ok = judged & (got >= lows) & (got <= highs)
            # a value with no key range counts as OUTSIDE (blocking side); a minute with no value (NaN: no row in
            # the minute) cannot be placed in or out and is only counted
            counted = has_value
            inside += int(ok.sum()); total += int(counted.sum())
            unjudged_values += int((counted & ~judged).sum()); nan_values += int((~has_value).sum())
            c_got = clean[channel].to_numpy(dtype="float64")
            c_lows = np.array([ranges.get(k, (np.nan, np.nan))[0] for k in zip(clean["adapter"], clean["process"])])
            c_highs = np.array([ranges.get(k, (np.nan, np.nan))[1] for k in zip(clean["adapter"], clean["process"])])
            c_judged = np.isfinite(c_lows) & np.isfinite(c_got)
            normal_inside += int((c_judged & (c_got >= c_lows) & (c_got <= c_highs)).sum())
            normal_total += int(c_judged.sum())
            by_column[channel] = {"inRangeShare": float(ok.sum() / counted.sum()) if counted.any() else None,
                                  "values": int(counted.sum()), "valuesNoKeyRange": int((counted & ~judged).sum()),
                                  "minutesNoValue": int((~has_value).sum()),
                                  "normalInRangeShare": float((c_judged & (c_got >= c_lows) & (c_got <= c_highs)).sum()
                                                              / c_judged.sum()) if c_judged.any() else None}
        # landing minutes (coordinator 2nd review, applied to every 4-a / 4-b window cell): the minutes outside the
        # interval where the event's changed rows end (delayed completions at end_bin + 1, injection.landing_bins) are
        # changed values too: completions and elapsed p95 there are judged against the same key ranges
        if data.landing is None:
            landing_info = {"recorded": False}
        else:
            landing = data.landing
            landing = landing[landing["event_id"].isin(key_of)] if len(landing) else landing
            kinds = landing["kind"] if "kind" in landing else pd.Series(injection.LANDING_END, index=landing.index)
            moved = landing[(kinds == injection.LANDING_START).to_numpy()]
            landing = landing[(kinds != injection.LANDING_START).to_numpy()]
            landing_info = {"recorded": True, "minutes": int(len(landing)),
                            "events": int(landing["event_id"].nunique()) if len(landing) else 0,
                            "eventsTotal": int(len(key_of)),
                            "rowsLanded": int(landing["rows_landed"].sum()) if len(landing) else 0}
            land_inside = land_total = 0
            for channel in LANDING_RANGE_CHANNELS:
                if not len(landing):
                    break
                ranges = _key_ranges(train, channel, low_q, high_q, min_values)
                keys_l = [key_of[e] for e in landing["event_id"]]
                got = landing[channel].to_numpy(dtype="float64")
                lows = np.array([ranges.get(k, (np.nan, np.nan))[0] for k in keys_l])
                highs = np.array([ranges.get(k, (np.nan, np.nan))[1] for k in keys_l])
                has_value = np.isfinite(got)
                judged = np.isfinite(lows) & has_value
                not_judged |= {k for k in keys_l if k not in ranges}
                ok = judged & (got >= lows) & (got <= highs)
                land_inside += int(ok.sum()); land_total += int(has_value.sum())  # judged apart from the interval
                unjudged_values += int((has_value & ~judged).sum()); nan_values += int((~has_value).sum())
                above = has_value & judged & (got > highs)
                by_column[f"landing_{channel}"] = {
                    "inRangeShare": float(ok.sum() / has_value.sum()) if has_value.any() else None,
                    "values": int(has_value.sum()), "valuesNoKeyRange": int((has_value & ~judged).sum()),
                    "minutesNoValue": int((~has_value).sum()), "aboveRange": int(above.sum()),
                    "medianValue": float(np.nanmedian(got)) if has_value.any() else None,
                    "medianBefore": (float(np.nanmedian(landing[f"{channel}_before"].to_numpy(dtype="float64")))
                                     if np.isfinite(landing[f"{channel}_before"].to_numpy(dtype="float64")).any()
                                     else None)}
            landing_info["inRangeShare"] = land_inside / land_total if land_total else None
            landing_info["values"] = int(land_total)
            landing_info["pass"] = (None if not land_total
                                    else bool(land_inside / land_total >= rules["minInRangeShare"]))
            # START moved earlier (elapsed stretched past its END minute): arrivals change before the interval.
            # Recorded only (coordinator review 3 advice), never judged
            landing_info["startMoved"] = {
                "minutes": int(len(moved)), "rows": int(moved["rows_landed"].sum()) if len(moved) else 0,
                "arrivalsMedian": float(moved["arrivals"].median()) if len(moved) else None,
                "arrivalsBeforeMedian": (float(moved["arrivals_before"].median())
                                         if len(moved) and "arrivals_before" in moved else None),
                "role": "report only"}
    else:
        changed = data.rows_changed
        if "event_id" in changed:
            changed = changed[changed["event_id"].notna()]
        if not len(changed):
            return {"applies": True, "pass": False, "reason": "no_injected_rows"}
        train = base.segment_rows("train")
        train = pd.DataFrame({"adapter": train["adapter"].to_numpy(), "process": train["process"].to_numpy(),
                              "elapsed": np.where((train["status"] == "S").to_numpy(),
                                                  train["elapsed_ms"].to_numpy(dtype="float64"), np.nan)})
        ranges = _key_ranges(train, "elapsed", low_q, high_q, min_values)
        got = (pd.to_datetime(changed["endTime"]) - pd.to_datetime(changed["startTime"])).dt.total_seconds().to_numpy() * 1000
        keys_rows = list(zip(changed["adapter"], changed["process"]))
        lows = np.array([ranges.get(k, (np.nan, np.nan))[0] for k in keys_rows])
        highs = np.array([ranges.get(k, (np.nan, np.nan))[1] for k in keys_rows])
        judged = np.isfinite(lows)
        not_judged |= {k for k in keys_rows if k not in ranges}
        ok = judged & (got >= lows) & (got <= highs)
        inside, total = int(ok.sum()), int(len(got))  # a row with no key range counts as outside
        unjudged_values = int((~judged).sum())
        rows = base.segment_rows(segment)
        keys = set(keys_rows)
        keep = (rows["status"] == "S").to_numpy() & np.fromiter(((a, p) in keys for a, p in zip(rows["adapter"], rows["process"])),
                                                               bool, len(rows))
        c_got = rows.loc[keep, "elapsed_ms"].to_numpy(dtype="float64")
        c_keys = list(zip(rows.loc[keep, "adapter"], rows.loc[keep, "process"]))
        c_lows = np.array([ranges.get(k, (np.nan, np.nan))[0] for k in c_keys])
        c_highs = np.array([ranges.get(k, (np.nan, np.nan))[1] for k in c_keys])
        c_judged = np.isfinite(c_lows) & np.isfinite(c_got)
        normal_inside = int((c_judged & (c_got >= c_lows) & (c_got <= c_highs)).sum())
        normal_total = int(c_judged.sum())
        by_column["elapsed"] = {"inRangeShare": inside / total if total else None, "values": total,
                                "valuesNoKeyRange": unjudged_values,
                                "normalInRangeShare": normal_inside / normal_total if normal_total else None}
    share = inside / total if total else None
    # interval values and landing values are judged APART (coordinator review 3): each share >= minInRangeShare
    passed = bool(share is not None and share >= rules["minInRangeShare"]) and landing_info.get("pass") is not False
    reason = None
    if entry.get("frame") == "window" and not landing_info.get("recorded"):
        passed, reason = False, "landing_minutes_not_recorded"  # a cache from before landing_bins: cannot be judged
    elif landing_info.get("pass") is False:
        reason = "landing_minutes_outside_range"
    out = {"applies": True, "pass": passed, **({"reason": reason} if reason else {}),
            "inRangeShare": share, "values": int(total), "valuesScope": "event interval (landing minutes apart)",
            "keysNotJudged": int(len(not_judged)),
            "valuesNoKeyRangeCountedOutside": int(unjudged_values), "windowMinutesNoValue": int(nan_values),
            # report only (not a pass condition: a new blocking rule is a user decision)
            "windowMinutesNoValueShare": (nan_values / (total + nan_values)) if (total + nan_values) else None,
            "landing": landing_info,
            "normalInRangeShare": normal_inside / normal_total if normal_total else None,
            "byColumn": by_column, "range": f"training key p{low_q * 100:g}..p{high_q * 100:g}",
            "minInRangeShare": rules["minInRangeShare"]}
    return out


# ---------------------------------------------------------------- FM main cell

def signed_log1p(values) -> np.ndarray:
    """sign(x) * ln(1 + |x|): the gap columns (ms) on a log scale like elapsed; a negative gap (rows overlapping their
    predecessor) keeps its sign and order instead of being cut at 0 (protocol validity.FM.gapTransform)."""
    values = np.asarray(values, dtype="float64")
    return np.sign(values) * np.log1p(np.abs(values))


GAP_COLUMNS = ("tx_start_offset_ms", "predecessor_gap_ms")


def _pair_values(rows: pd.DataFrame, times: pd.DataFrame, reference: Mapping, pair: Sequence[str],
                 gap_transform: str | None = None) -> pd.DataFrame:
    """Key-centred pair values per row (NaN where undefined). `gap_transform` 'signed_log1p' puts the gap columns on
    the log scale before centring (the offset is centred on the transformed key median offset)."""
    refs = injection._row_references(rows, reference)
    log_gap = gap_transform == "signed_log1p"
    if gap_transform not in (None, "none", "signed_log1p"):
        raise ValueError(f"unknown_gap_transform:{gap_transform}")
    elapsed = rows["elapsed_ms"].to_numpy(dtype="float64") if "elapsed_ms" in rows else rows["elapsed"].to_numpy(dtype="float64")
    out = pd.DataFrame(index=rows.index)
    found = times["found"].astype(bool).to_numpy()
    for name in pair:
        if name == "log_elapsed":
            out[name] = np.log(np.maximum(elapsed, 1.0)) - refs["logMedian"].to_numpy()
        elif name == "tx_start_offset_ms":
            offset = np.where(times["tx_rows"].to_numpy() >= 2, times["tx_offset"].to_numpy(dtype="float64"), np.nan)
            median = refs["offsetMedian"].to_numpy()
            out[name] = signed_log1p(offset) - signed_log1p(median) if log_gap else offset - median
        elif name == "predecessor_gap_ms":
            gap = np.where(found, times["gap"].to_numpy(dtype="float64"), np.nan)
            out[name] = signed_log1p(gap) if log_gap else gap
        elif name == "log_pred_elapsed_ratio":
            before = times["pred_elapsed"].to_numpy(dtype="float64")
            with np.errstate(divide="ignore", invalid="ignore"):
                out[name] = np.where(found & (before > 0), np.log(np.maximum(elapsed, 1.0) / before), np.nan)
    return out


def _injected_times(data: CellData, base: dataset.Base, segment: str) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Injected rows of the cell (realized) and their time values after injection. The FM main cell moves END only
    (the Dependency vector's elapsed; START and so the offset and the predecessor gap stay), so these are the row's
    clean time values; a START that moved anyway is reported by `check_fm` (`rowsStartMoved`)."""
    changed = data.rows_changed
    rows = base.segment_rows(segment)
    if not len(changed):
        return changed, pd.DataFrame()
    clean = base.time_values(segment).set_axis(rows["uid"].to_numpy(), axis=0).reindex(changed["uid"].to_numpy())
    times = pd.DataFrame({"gap": clean["gap"].to_numpy(dtype="float64"), "found": clean["found"].fillna(False).to_numpy(),
                          "pred_elapsed": clean["pred_elapsed"].to_numpy(dtype="float64"),
                          "tx_offset": clean["tx_offset"].to_numpy(dtype="float64"),
                          "tx_rows": clean["tx_rows"].fillna(1).to_numpy()}, index=changed.index)
    return changed, times


def _relation_out(normal: np.ndarray, injected: np.ndarray, quantile: float) -> tuple[np.ndarray, float, float] | None:
    """Gaussian KDE on half of the key's normal pairs (standardized); the other half gives the floor. Returns (per
    injected point: outside the relation, threshold, floor share) or None when the KDE cannot be fitted."""
    from scipy.stats import gaussian_kde

    rng = np.random.default_rng(SEED)
    order = rng.permutation(len(normal))
    fit, held = normal[order[: len(order) // 2]], normal[order[len(order) // 2:]]
    center, spread = fit.mean(axis=0), fit.std(axis=0)
    if (spread <= 0).any() or len(fit) < 5:
        return None
    try:
        kde = gaussian_kde(((fit - center) / spread).T)
    except (np.linalg.LinAlgError, ValueError):
        return None
    threshold = float(np.quantile(kde(((fit - center) / spread).T), quantile))
    floor = float(np.mean(kde(((held - center) / spread).T) < threshold)) if len(held) else float("nan")
    outside = kde(((injected - center) / spread).T) < threshold
    return outside, threshold, floor


def check_fm(data: CellData, base: dataset.Base, normal: Normal, rules: Mapping, segment: str) -> dict:
    from scipy.stats import spearmanr

    _refuse_eval(segment, "FM")
    changed, times = _injected_times(data, base, segment)
    if not len(changed):
        return {"applies": True, "pass": False, "reason": "no_injected_rows"}
    rows = base.segment_rows(segment)
    clean_elapsed = pd.Series(rows["elapsed_ms"].to_numpy(dtype="float64"), index=rows["uid"].to_numpy())
    clean_start = pd.Series(rows["startTime"].to_numpy(), index=rows["uid"].to_numpy())
    uids = changed["uid"].to_numpy(dtype=np.int64)
    new_start, new_end = pd.to_datetime(changed["startTime"]), pd.to_datetime(changed["endTime"])
    new_elapsed = (new_end - new_start).dt.total_seconds().to_numpy() * 1000
    elapsed_changed = np.abs(new_elapsed - clean_elapsed.reindex(uids).to_numpy()) >= 1.0
    start_moved = int((new_start.to_numpy() != clean_start.reindex(uids).to_numpy()).sum())
    not_first = int(injection.offset_eligible(rows.set_index(rows["uid"].to_numpy()).loc[uids],
                                              base.time_values(segment).set_axis(rows["uid"].to_numpy(), axis=0)).sum())
    # the normal and the key reference are the injected row set: later rows of transactions of >= 2 rows
    reference = injection.space_reference(base, segment, injection.FM_SPACE)
    keys = set(zip(changed["adapter"], changed["process"]))
    keep = (rows["status"] == "S").to_numpy() & np.fromiter(((a, p) in keys for a, p in zip(rows["adapter"], rows["process"])),
                                                           bool, len(rows)) & ~rows["uid"].isin(changed["uid"]).to_numpy()
    keep &= injection.offset_eligible(rows, base.time_values(segment))
    normal_rows, normal_times = rows[keep], base.time_values(segment)[keep]
    results = {}
    for pair in [rules["pair"], *rules.get("otherPairs", [])]:
        name = "+".join(pair)
        inj = _pair_values(changed, times, reference, pair, rules.get("gapTransform"))
        nor = _pair_values(normal_rows, normal_times, reference, pair, rules.get("gapTransform"))
        inj_ok, nor_ok = inj.notna().all(axis=1).to_numpy(), nor.notna().all(axis=1).to_numpy()
        per_key, outside_all, floors, skipped = [], [], [], {}
        event_out = {}
        for key in keys:
            mine = inj_ok & (changed["adapter"].to_numpy() == key[0]) & (changed["process"].to_numpy() == key[1])
            theirs = nor_ok & (normal_rows["adapter"].to_numpy() == key[0]) & (normal_rows["process"].to_numpy() == key[1])
            if not mine.any():
                continue
            values = nor.to_numpy()[theirs]
            if len(values) < rules["minNormalRowsPerKey"]:
                skipped["too_few_normal_rows"] = skipped.get("too_few_normal_rows", 0) + int(mine.sum())
                continue
            if len(values) > rules["maxNormalRowsPerKey"]:
                values = values[np.random.default_rng(SEED).choice(len(values), rules["maxNormalRowsPerKey"], replace=False)]
            fitted = _relation_out(values, inj.to_numpy()[mine], rules["densityQuantile"])
            if fitted is None:
                skipped["kde_not_fitted"] = skipped.get("kde_not_fitted", 0) + int(mine.sum())
                continue
            outside, _, floor = fitted
            outside_all.append(outside)
            floors.append(floor)
            for event_id, flag in zip(changed.loc[mine, "event_id"], outside):
                event_out.setdefault(event_id, []).append(bool(flag))
        flags = np.concatenate(outside_all) if outside_all else np.zeros(0, bool)
        # denominator = every injected row: a row that could not be judged counts as "relation not broken"
        share = float(flags.sum() / len(changed)) if len(changed) else None
        rho_inj = spearmanr(inj[inj_ok].to_numpy()[:, 0], inj[inj_ok].to_numpy()[:, 1]).statistic if inj_ok.sum() >= 3 else np.nan
        sample = np.flatnonzero(nor_ok)
        if len(sample) > SAMPLE_CAP:
            sample = np.sort(np.random.default_rng(SEED).choice(sample, SAMPLE_CAP, replace=False))
        rho_nor = spearmanr(nor.to_numpy()[sample, 0], nor.to_numpy()[sample, 1]).statistic if len(sample) >= 3 else np.nan
        results[name] = {"relationOutShare": share, "rowsInjected": int(len(changed)), "rowsJudged": int(len(flags)),
                         "relationOutShareOfJudged": float(flags.mean()) if len(flags) else None,
                         "rowsSkipped": skipped,
                         "normalFloorMedian": float(np.nanmedian(floors)) if floors else None,
                         "spearmanInjected": float(rho_inj), "spearmanNormal": float(rho_nor),
                         "perEventRelationOutShare": {"median": float(np.median([np.mean(v) for v in event_out.values()]))
                                                      if event_out else None, "events": len(event_out)}}
    main = results["+".join(rules["pair"])]
    passed, weaker = fm_pass(main["relationOutShare"], main["spearmanInjected"], main["spearmanNormal"], rules)
    # per column single-value AUC (both directions): caught through the relation or through one column
    column_auc = {}
    inj = _pair_values(changed, times, reference, rules["pair"], rules.get("gapTransform"))
    nor = _pair_values(normal_rows, normal_times, reference, rules["pair"], rules.get("gapTransform"))
    for column in rules["pair"]:
        column_auc[column] = single_value_auc(inj[column].dropna().to_numpy(), _sample(nor[column].dropna().to_numpy()))
    return {"applies": True, "pass": bool(passed), "pairs": results, "rankCorrelationWeaker": weaker,
            "columnAuc": column_auc, "rowsInjected": int(len(changed)),
            "elapsedChangedShare": float(elapsed_changed.mean()) if len(changed) else None,
            "rowsStartMoved": start_moved, "rowsNotFirstOfTransaction": not_first,
            "gapTransform": rules.get("gapTransform") or "none",
            "normalRows": "later rows of transactions of >= 2 rows (the injected row set)"}


def check_fm_window(data: CellData, normal: Normal, rules: Mapping, segment: str) -> dict:
    """Window relation check (protocol validity.FM.window, user decision 2026-12-12): the FM row thresholds on the pair
    (arrivals per minute, completions per minute) of the event key. Per key a Gaussian KDE on half of the key's normal
    active minutes (`_relation_out`, standardized); a minute is outside the relation when its density is below the
    densityQuantile of that half. Injected minutes = event minutes whose arrivals or completions the generator targeted.
    Share over every injected minute: a minute of a key whose KDE cannot be fitted (too few minutes, or counts with a
    single value / a singular spread) counts as not broken, as in the row check; those keys are counted. Pass = share
    >= minRelationOutShare AND |Spearman| of the key-centred pair on injected minutes < the same on normal minutes."""
    from scipy.stats import spearmanr

    _refuse_eval(segment, "FM")
    window = rules["window"]
    if not len(data.bins) or not len(data.events):
        return {"applies": True, "pass": False, "reason": "no_event_bins", "pair": window["pair"]}
    key_of = dict(zip(data.events["event_id"], zip(data.events["adapter"], data.events["process"])))
    bins = data.bins.assign(key=data.bins["event_id"].map(key_of))
    targeted = np.zeros(len(bins), bool)
    for column in ("target_arrivals", "target_completions"):
        if column in bins:
            targeted |= bins[column].notna().to_numpy()
    injected = bins[targeted]
    flags, floors, skipped, keys_skipped = [], [], {}, {}
    centred_inj, centred_nor = [], []
    for key, group in injected.groupby("key"):
        mine = group[["arrivals", "completions"]].to_numpy(dtype="float64")
        clean = normal.bins[(normal.bins["adapter"] == key[0]).to_numpy() & (normal.bins["process"] == key[1]).to_numpy()]
        clean = clean[(clean["arrivals"] > 0).to_numpy() | (clean["completions"] > 0).to_numpy()]
        values = clean[["arrivals", "completions"]].to_numpy(dtype="float64")
        if len(values):
            median = np.median(values, axis=0)
            centred_inj.append(mine - median)
            centred_nor.append(values - median)
        if len(values) < rules["minNormalRowsPerKey"]:
            skipped["too_few_normal_minutes"] = skipped.get("too_few_normal_minutes", 0) + len(mine)
            keys_skipped["too_few_normal_minutes"] = keys_skipped.get("too_few_normal_minutes", 0) + 1
            continue
        if len(values) > rules["maxNormalRowsPerKey"]:
            values = values[np.random.default_rng(SEED).choice(len(values), rules["maxNormalRowsPerKey"], replace=False)]
        fitted = _relation_out(values, mine, rules["densityQuantile"])
        if fitted is None:
            skipped["kde_not_fitted"] = skipped.get("kde_not_fitted", 0) + len(mine)
            keys_skipped["kde_not_fitted"] = keys_skipped.get("kde_not_fitted", 0) + 1
            continue
        outside, _, floor = fitted
        flags.append(outside)
        floors.append(floor)
    flagged = np.concatenate(flags) if flags else np.zeros(0, bool)
    share = float(flagged.sum() / len(injected)) if len(injected) else None
    inj = np.concatenate(centred_inj) if centred_inj else np.zeros((0, 2))
    nor = np.concatenate(centred_nor) if centred_nor else np.zeros((0, 2))
    if len(nor) > SAMPLE_CAP:
        nor = nor[np.sort(np.random.default_rng(SEED).choice(len(nor), SAMPLE_CAP, replace=False))]
    rho_inj = float(spearmanr(inj[:, 0], inj[:, 1]).statistic) if len(inj) >= 3 and np.ptp(inj, axis=0).all() else np.nan
    rho_nor = float(spearmanr(nor[:, 0], nor[:, 1]).statistic) if len(nor) >= 3 and np.ptp(nor, axis=0).all() else np.nan
    passed, weaker = fm_pass(share, rho_inj, rho_nor, rules)
    return {"applies": True, "pass": bool(passed), "pair": window["pair"], "decided": window.get("decided"),
            "relationOutShare": share, "minutesInjected": int(len(injected)), "minutesJudged": int(len(flagged)),
            "relationOutShareOfJudged": float(flagged.mean()) if len(flagged) else None,
            "minutesSkipped": skipped, "keysNotJudged": keys_skipped, "keysInjected": int(injected["key"].nunique()),
            "eventMinutesAll": int(len(bins)), "normalFloorMedian": float(np.nanmedian(floors)) if floors else None,
            "spearmanInjected": rho_inj, "spearmanNormal": rho_nor, "rankCorrelationWeaker": weaker,
            "injectedMinutes": "event minutes whose arrivals or completions the generator targeted"}


def fm_pass(share: float | None, rho_injected: float, rho_normal: float, rules: Mapping) -> tuple[bool, bool]:
    """(pass, rank correlation weaker): relation-out share over every injected row >= minRelationOutShare and
    |Spearman| of the injected pairs below the normal's."""
    weaker = bool(np.isfinite(rho_injected) and np.isfinite(rho_normal) and abs(rho_injected) < abs(rho_normal))
    return bool(share is not None and share >= rules["minRelationOutShare"] - 1e-12 and weaker), weaker


# ---------------------------------------------------------------- statuses and the run

# ---------------------------------------------------------------- 4-c path mismatch (server relation rules)

PATH_SUBTYPES = ("4-c",)


def check_g7_path(data: CellData, rule: Mapping, shape: pd.DataFrame | None) -> dict:
    """G7 of sub-type 4-c (protocol validity.G7.path_mismatch): per event, realized share = changed transactions whose
    step structure is unusual (`protocol_effect.path_unusual`: signature never seen in training, or a step required
    for its interface missing) / transactions the generator was APPLIED to (events column tx_applied; upstream labels
    every applied case anomalous, also when Attribute drew the old value). Pass: median share >= minMedianShare and
    the share of events with share >= atLeast >= minShareAtLeast. Reported beside it: the same share over the changed
    transactions only."""
    if shape is None:
        return {"applies": True, "pass": False, "reason": "no_shape_inputs"}
    if not len(data.events):
        return {"applies": True, "pass": False, "reason": "no_events"}
    unusual = shape.groupby("event_id")["unusual"].sum() if len(shape) else pd.Series(dtype="float64")
    judged = shape.groupby("event_id").size() if len(shape) else pd.Series(dtype="float64")
    table = data.events.drop_duplicates("event_id").set_index("event_id")
    applied = table["tx_applied"].astype("float64")
    changed = table["tx_changed"].astype("float64")
    got = unusual.reindex(applied.index).fillna(0).astype("float64")
    share = (got / applied.where(applied > 0)).to_numpy(dtype="float64")
    of_changed = (got / changed.where(changed > 0)).to_numpy(dtype="float64")
    finite = share[np.isfinite(share)]
    median = float(np.median(finite)) if len(finite) else None
    at_least = float(np.mean(finite >= rule["atLeast"])) if len(finite) else None
    passed = (median is not None and median >= rule["minMedianShare"] and at_least is not None
              and at_least >= rule["minShareAtLeast"])
    missing = shape["missing"].dropna() if len(shape) else pd.Series(dtype=bool)
    return {"applies": True, "pass": bool(passed), "events": int(len(finite)), "medianShare": median,
            "shareOfEventsAtLeast": at_least, "atLeast": rule["atLeast"], "minMedianShare": rule["minMedianShare"],
            "minShareAtLeast": rule["minShareAtLeast"],
            "txApplied": int(applied.sum()), "txChanged": int(changed.sum()), "txJudged": int(judged.sum()),
            "txUnusual": int(got.sum()),
            "medianShareOfChanged": float(np.median(of_changed[np.isfinite(of_changed)]))
            if np.isfinite(of_changed).any() else None,
            "novelShare": float(shape["novel"].mean()) if len(shape) else None,
            "missingRequiredStepShare": float(missing.astype(bool).mean()) if len(missing) else None,
            "unit": "transactions per event; denominator = applied (no-op draws included)"}


def check_range_path(data: CellData, base: dataset.Base, rules: Mapping, segment: str) -> dict:
    """GR of sub-type 4-c (protocol validity.GR, 4-c part): the values the value models see stay inside the usual
    range. Judged: every active minute (realized arrivals or completions > 0) of every TARGET key the event's changed
    transactions touch, over the event interval and every minute a changed or added row starts or ends in
    (`injection.path_value_bins`), each channel of GR window channels against the key's training [p1, p99] of active
    minutes. A key with too few training values counts as outside (as GR). Keys outside the target set (an inserted step
    that never existed) are not scored by the value models: counted apart (`nonTargetValues`), not judged. Reported
    beside it: the same share for the same minutes before the injection (`cleanInRangeShare`)."""
    _refuse_eval(segment, "GR")
    bins = data.bins
    if not len(bins) or "target_key" not in bins:
        return {"applies": True, "pass": False, "reason": "no_event_bins"}
    low_q, high_q, min_values = rules["lowQuantile"], rules["highQuantile"], int(rules["minValuesPerKey"])
    train = base.bins["train"]
    train = train[(train["arrivals"] > 0) | (train["completions"] > 0)]
    target = bins[bins["target_key"].astype(bool).to_numpy()]
    active = target[(target["arrivals"] > 0).to_numpy() | (target["completions"] > 0).to_numpy()]
    active_before = target[(target["arrivals_before"] > 0).to_numpy() | (target["completions_before"] > 0).to_numpy()]
    inside = total = clean_inside = clean_total = no_range = 0
    by_column = {}
    for channel in WINDOW_RANGE_CHANNELS:
        if channel not in bins:
            continue
        ranges = _key_ranges(train, channel, low_q, high_q, min_values)

        def judge(frame: pd.DataFrame, column: str) -> tuple[int, int, int]:
            values = frame[column].to_numpy(dtype="float64")
            lows = np.array([ranges.get(k, (np.nan, np.nan))[0] for k in zip(frame["adapter"], frame["process"])])
            highs = np.array([ranges.get(k, (np.nan, np.nan))[1] for k in zip(frame["adapter"], frame["process"])])
            has = np.isfinite(values)
            ok = has & np.isfinite(lows) & (values >= lows) & (values <= highs)
            return int(ok.sum()), int(has.sum()), int((has & ~np.isfinite(lows)).sum())

        got_in, got_n, got_none = judge(active, channel)
        before_in, before_n, _ = judge(active_before, f"{channel}_before")
        inside += got_in; total += got_n; no_range += got_none
        clean_inside += before_in; clean_total += before_n
        by_column[channel] = {"inRangeShare": got_in / got_n if got_n else None, "values": got_n,
                              "valuesNoKeyRange": got_none,
                              "cleanInRangeShare": before_in / before_n if before_n else None}
    share = inside / total if total else None
    other = bins[~bins["target_key"].astype(bool).to_numpy()]
    return {"applies": True, "pass": bool(share is not None and share >= rules["minInRangeShare"]),
            "inRangeShare": share, "values": int(total), "valuesNoKeyRangeCountedOutside": int(no_range),
            "minInRangeShare": rules["minInRangeShare"], "byColumn": by_column,
            "cleanInRangeShare": clean_inside / clean_total if clean_total else None,
            "nonTargetValues": int(((other["arrivals"] > 0) | (other["completions"] > 0)).sum()) if len(other) else 0,
            "nonTargetKeys": int(other[["adapter", "process"]].drop_duplicates().shape[0]) if len(other) else 0,
            "unit": "active minutes x channels of the touched target keys"}


def server_rule_detection(effect: Mapping | None, baseline: Mapping | None) -> dict:
    """4-c report (never blocking): share of the changed transactions on which a server relation rule FIRES anew
    (precedes, required_step or protocol path unmatched: protocolSideEffect bySource.changed.unitsWithNewRule / units),
    apart from the share the server HOLDS (protocol route not built: not_ready, no anomaly raised), per kind, next to the
    clean floor (same rules on a clean sample)."""
    if not effect:
        return {"measured": False, "reason": "no protocol side effect (run without --transactions?)"}
    changed = effect["bySource"]["changed"]
    judged = changed["units"]
    return {"measured": True, "txJudged": int(judged), "sampled": bool(effect.get("sampled")),
            "detectedShare": (changed.get("unitsWithNewRule", 0) / judged) if judged else None,
            "heldShare": (changed["new"].get("protocolRouteNotBuilt", 0) / judged) if judged else None,
            "detectedOrHeldShare": (changed["unitsWithNewServer"] / judged) if judged else None,
            "byKind": {k: (changed["new"][k] / judged if judged else None) for k in changed["new"]},
            "afterByKind": {k: (changed["after"][k] / judged if judged else None) for k in changed["after"]},
            "cleanBaseline": dict(baseline) if baseline else None}


def decide_status(role: str | None, checks: Mapping, blocking: Sequence[str]) -> tuple[str, list[str]]:
    """Cell status from its role and the blocking checks (pass False = failed; None = not applicable)."""
    failed = [name for name in blocking if checks.get(name, {}).get("pass") is False]
    if role not in injection.STATUS_ROLES:
        return "reference_cell", failed
    if failed:
        return "validity_failed", failed
    observed = checks.get("G6", {}).get("observation", False)
    return ("pass" if observed else "pass_no_observation"), failed


def eval_shape_checks(item: CellData, base: dataset.Base, rules: Mapping, segment: str, path_cell: bool) -> dict:
    """The sub-types' shape checks on the evaluation segment (`EVAL_SHAPE_CHECKS`, user 2026-12-14), on the same cells
    and with the same numbers as on the tuning segment: GR on 4-c cells (`check_range_path`) and on 4-a / 4-b cells
    (`check_range`), AB on 2-a / 2-b (pass) and 3-b (record only). FM stays tuning-only (refused here), so a 4-a / 4-b
    cell has no shape check on this segment. Never read by `decide_eval_status`."""
    out = {}
    sub = (item.entry or {}).get("subType")
    if path_cell:
        out["GR"] = check_range_path(item, base, rules["GR"], segment)
    elif sub in RANGE_SUBTYPES and "GR" in rules:
        out["GR"] = check_range(item, base, rules["GR"], segment)
    if not path_cell and "AB" in rules and sub in rules["AB"]["subTypes"]:
        out["AB"] = check_abrupt(item, base, rules["AB"], segment)
    elif not path_cell and "AB" in rules and sub in rules["AB"].get("recordOnlySubTypes", ()):
        out["AB"] = check_abrupt(item, base, rules["AB"], segment, record_only=True)
    return out


def decide_eval_status(checks: Mapping, role: str | None = "main") -> tuple[str, list[str]]:
    """Evaluation recheck (G2, G3, G7 only): a conclusion cell stays usable (`recheck_pass`) unless one fails; a cross,
    reference or fallback cell is a reference cell whatever its checks say. The shape checks run on this segment
    (AB, GR: `eval_shape_checks`) are not read here: they only feed the evaluation sub-type table."""
    failed = [name for name in EVAL_CHECKS if checks.get(name, {}).get("pass") is False]
    if role not in injection.STATUS_ROLES:
        return "reference_cell", failed
    return ("reference_cell" if failed else "recheck_pass"), failed


def evaluate(base: dataset.Base, protocol: Mapping, directory: Path, cells: Sequence[injection.Cell], *, segment: str,
             seed: int, attempt: int = 1, burst: Mapping | None = None, plan: str = "", log=print,
             extra_cases: Sequence[Mapping] = (), interfaces: Mapping | None = None) -> dict:
    """Every check of every cell of a built injection cache. Returns the validity.json body.
    `extra_cases`: more observed customer cases for G6 (report only, `external.rq34.load_cases`). `interfaces`:
    transaction ID -> interface ID for the protocol side effect (None: precedes and time order only)."""
    rules = protocol["validity"]
    if segment not in ("tune", "eval"):
        raise ValueError("segment_must_be_tune_or_eval")
    if not 1 <= int(attempt) <= rules["maxAttempts"]:
        raise ValueError(f"attempt_outside_1_{rules['maxAttempts']}")
    cards = protocol["injection"]["causeCards"]
    midnight = int(protocol["injection"].get("midnightGuardMinutes", 0))
    data = load_cells(directory, cells, protocol)
    normal = normal_of(base, segment)
    by_id = {c.id: c for c in cells}
    results: dict[str, dict] = {}
    effects: dict[str, dict] = {}
    tune = segment == "tune"
    fitted = fit_rules(base) if tune else None
    cases = customer_cases(base, burst, protocol) if tune else {}
    extra = [dict(case) for case in extra_cases] if tune else []
    side = rules.get("protocolSideEffect", {})
    side_on = bool(side) and segment in side.get("segments", ()) and base is not None
    if side_on:
        from . import protocol_effect

        started = time.perf_counter()
        effect_rules = protocol_effect.mine_rules(protocol_effect.tx_rows(base.segment_rows("train")), interfaces)
        clean = protocol_effect.segment_clean(base.segment_rows(segment))
        tx_index = protocol_effect.transaction_index(clean)
        log(f"[validity] protocol side effect rules {effect_rules.info} ({time.perf_counter() - started:.1f}s)")
    path_cells = [cid for cid, item in data.items() if injection.server_rule_entry(item.entry)]
    path_inputs = None
    if path_cells and base is not None:  # 4-c: shape check inputs (training structures) and the clean floor
        from . import protocol_effect

        started = time.perf_counter()
        paths = protocol_effect.training_paths(protocol_effect.tx_rows(base.segment_rows("train")), interfaces)
        clean_path = clean if side_on else protocol_effect.segment_clean(base.segment_rows(segment))
        index_path = tx_index if side_on else protocol_effect.transaction_index(clean_path)
        baseline = protocol_effect.clean_baseline(clean_path, index_path, effect_rules, paths,
                                                  sample=int(rules["G7"]["path_mismatch"]["baselineSample"])) \
            if side_on else None
        path_inputs = {"paths": paths, "clean": clean_path, "txIndex": index_path, "baseline": baseline}
        log(f"[validity] 4-c path inputs: {paths['trainSignatures']} training signatures, baseline "
            f"{None if baseline is None else baseline.get('anyServerViolationShare')} "
            f"({time.perf_counter() - started:.1f}s)")
    for cell_id, item in data.items():
        path_cell = injection.server_rule_entry(item.entry)
        shape = None
        if path_cell and path_inputs is not None:
            removed_frame = pd.DataFrame({"uid": item.removed, "batch": item.removed_batch}) if len(item.removed) \
                else pd.DataFrame(columns=["uid", "batch"])
            shape = protocol_effect.path_shape(item.rows_changed, removed_frame, path_inputs["clean"],
                                               path_inputs["txIndex"], path_inputs["paths"], interfaces)
        checks = {"G1": check_g1(item.entry, cards, rules["G1"]), "G2": check_g2(item, base, segment, rules["G2"]),
                  "G3": check_g3(item, rules["G3"]),
                  "G7": (check_g7_path(item, rules["G7"]["path_mismatch"], shape) if path_cell
                         else check_g7(item, rules["G7"], midnight))}
        if tune and path_cell:
            # 4-c (judged by the server relation rules, kept apart from the value cells): no value-model preview,
            # no strength curve over a value, no customer path case; values-normal check = GR (4-c part)
            for name in ("G4", "G5"):
                checks[name] = {"applies": False, "pass": None, "reason": "server_rule_cell"}
            checks["G6"] = {"applies": False, "observation": False, "reason": "no customer path case"}
            checks["GR"] = check_range_path(item, base, rules["GR"], segment)
        elif tune:
            checks["G4"] = check_g4(item, normal, fitted, segment)
            checks["G5"] = check_g5_values(item, normal, rules["G5"], segment)
            checks["G6"] = check_g6(item, normal, cases, rules["G6"], segment, extra)
            if (item.cell.generator, item.cell.type) == FM_MAIN:
                checks["FM"] = check_fm(item, base, normal, rules["FM"], segment)
            elif item.cell.type in FM_WINDOW_TYPES and "window" in rules["FM"]:
                checks["FM"] = check_fm_window(item, normal, rules["FM"], segment)
            elif item.cell.type in ("feature_mismatch_variance", "feature_mismatch_variance_frontier",
                                    "feature_mismatch_platform_low", "feature_mismatch_contextual",
                                    "feature_mismatch_contextual_result"):
                # the row check on the GutenTAG row cells (all reference cells: recorded, not claimed; the 4-b platform
                # cell passes it but its fit to the definition is not shown, protocol definitionFitUnconfirmed)
                checks["FM"] = check_fm(item, base, normal, rules["FM"], segment)
            if (item.entry or {}).get("subType") in RANGE_SUBTYPES and "GR" in rules:
                checks["GR"] = check_range(item, base, rules["GR"], segment)
            sub = (item.entry or {}).get("subType")
            if "AB" in rules and sub in rules["AB"]["subTypes"]:
                checks["AB"] = check_abrupt(item, base, rules["AB"], segment)
            elif "AB" in rules and sub in rules["AB"].get("recordOnlySubTypes", ()):
                checks["AB"] = check_abrupt(item, base, rules["AB"], segment, record_only=True)
        else:
            checks.update(eval_shape_checks(item, base, rules, segment, path_cell))
        if side_on:  # report value: not in `blocking`, so it never decides a status
            removed = pd.DataFrame({"uid": item.removed, "batch": item.removed_batch}) if len(item.removed) \
                else pd.DataFrame(columns=["uid", "batch"])
            effects[cell_id] = protocol_effect.cell_effect(
                item.rows_changed, removed, clean, tx_index, effect_rules, max_units=int(side["maxUnitsPerCell"]))
        results[cell_id] = checks
        log(f"[validity] {segment} {cell_id}: events {checks['G3']['events']}")
    if tune:
        apply_g5_monotonic(results, by_id, rules["G5"])
    cells_out = {}
    for cell_id, checks in results.items():
        item = data[cell_id]
        entry = item.entry or {}
        if tune:
            status, failed = decide_status(entry.get("role"), checks, rules["blocking"])
        else:
            status, failed = decide_eval_status(checks, entry.get("role"))
        cells_out[cell_id] = {"status": status, "blockingFailed": failed, "role": entry.get("role"),
                              "userType": entry.get("userType"), "generator": item.cell.generator,
                              "type": item.cell.type, "point": item.cell.level, "pointKind": _point_kind(item.cell),
                              "input": item.cell.input, "variant": item.cell.variant,
                              "modification": entry.get("modification"), "causeCard": entry.get("causeCard"),
                              "causeFit": cards.get(entry.get("causeCard"), {}).get("causeFit"),
                              "attempt": int(attempt), "retriesLeft": int(rules["maxAttempts"] - attempt),
                              "events": checks["G3"]["events"], "checks": checks}
        if cell_id in effects:  # beside the checks: a report value, never read by a status
            cells_out[cell_id]["protocolSideEffect"] = effects[cell_id]
        if injection.server_rule_entry(entry):  # 4-c: what the server relation rules catch (report, never blocking)
            cells_out[cell_id]["serverRuleDetection"] = server_rule_detection(
                effects.get(cell_id), (path_inputs or {}).get("baseline"))
        failed_rows = failed_rows_report(item.events)
        if failed_rows is not None:  # Numalogic window FM cell: weak events shown, not blocking
            cells_out[cell_id]["failedRows"] = failed_rows
        cells_out[cell_id]["subType"] = entry.get("subType")
        if entry.get("role") not in injection.STATUS_ROLES:
            # cross / reference / fallback cell: its status as if it were a main cell (shown, never used; a fallback
            # cell's is used when the switch is on)
            cells_out[cell_id]["statusIfUsed"] = (decide_status("main", checks, rules["blocking"])[0] if tune
                                                  else decide_eval_status(checks, "main")[0])
    # the switch is decided on the tuning segment only: an evaluation file never decides (nor copies) it, so evaluation
    # values cannot pick the claim cell; there a fallback cell only carries its own re-check status (statusIfUsed)
    switches = fallback_switches(cells_out) if tune else {
        user_type: {"decidedIn": "tune", "note": "read the switch from the tuning validity.json; this file only "
                                                 "re-checks the fallback cell (statusIfUsed)"}
        for user_type in FALLBACK_SWITCH}
    return {"version": rules["version"], "plan": plan, "segment": segment, "seed": int(seed), "attempt": int(attempt),
            "protocolVersion": protocol.get("version"),
            # when this file was made (KST): merges of several files (subtype_report) order by it, not by argument order
            "createdAt": pd.Timestamp.now(tz="Asia/Seoul").isoformat(timespec="seconds"),
            "adbenchEquivalence": protocol["injection"]["adbench"].get("equivalence"),
            "fallbackSwitches": switches, "thresholds": rules, "cells": cells_out,
            "strengthCurve": strength_curve(cells_out) if tune else [],
            "causeCards": cause_card_table(cells, protocol),
            "nonNormalRows": non_normal_rows(base),
            "observedCases": observed_case_list(burst, extra) if tune else [],
            "protocolSideEffect": ({**protocol_effect.definition(effect_rules), "segment": segment,
                                    "maxUnitsPerCell": int(side["maxUnitsPerCell"])} if side_on else None),
            # evaluation: the same table from the re-check statuses (recheck_pass) and the shape checks run there
            # (G7, AB, GR; FM is tuning-only, so 4-a / 4-b cells are never counted on this segment)
            "subTypes": subtype_summary(cells_out, protocol) if tune else eval_subtype_words(
                subtype_summary(cells_out, protocol)),
            "note": "aggregate values only; a pass means 'plausible within the customer data constraints', not that a "
                    "real fault looks the same"}


PUBLIC_PASS, CUSTOM_PASS, NOT_MADE = "public_generator_pass", "custom_only_pass", "not_made"
# a sub-type the user took out of the goals (protocol validity.subTypes.types.<id>.excluded): neither passing nor not made
EXCLUDED = "excluded"
BY_CONSTRUCTION_WORDS = "크기 맞춤으로 통과 — G7은 구성상 1, 실현 확인만 함"
BY_DEFINITION_WORDS = "공개 생성기로 통과 — 정의상 모양, 실현 확인 + 급변 확인"
# 4-c counted shape-by-definition cell (protocol byConstructionCounted "GR+serverRules"): G7 is 1 by construction, the
# values stay normal (GR, which other 4-c cells fail) and the server rules fire on it far above the clean floor
BY_DEFINITION_PATH_WORDS = "공개 생성기로 통과 — 정의상 모양, 실현 확인 + GR 확인"
# a sub-type not made while one of its reference cells passes every blocking check but its fit to the definition is
# not shown (protocol cell definitionFitUnconfirmed): the verdict stays not_made, the words say a user decision waits
FIT_UNCONFIRMED_WORDS = "만들지 못함(정의 적합 미확인 칸 있음, 사용자 판단 대기)"


class SubtypeRoleWarning(UserWarning):
    """A result file records a cell role that differs from the current protocol (the protocol role is used)."""


SUBTYPE_WORDS = {PUBLIC_PASS: "공개 생성기로 통과", CUSTOM_PASS: "직접 구현으로만 통과", NOT_MADE: "만들지 못함",
                 "not_run": "이번 실행에 칸 없음", EXCLUDED: "대상에서 제외"}


PASSING_STATUSES = ("pass", "pass_no_observation", "recheck_pass")  # recheck_pass: evaluation files only


def _cell_passes(cell: Mapping) -> bool:
    status = cell.get("status")
    if status in PASSING_STATUSES:
        return True
    return cell.get("statusIfUsed") in PASSING_STATUSES


def _server_rule_realized(cell: Mapping) -> bool:
    """A counted 4-c shape-by-definition cell: the server relation rules newly fire on at least `minDetectedShare` of
    its changed transactions while they fire on at most `maxCleanRuleShare` of the clean sample
    (protocol validity.G7.path_mismatch.countedByConstruction, carried on the cell as `serverRuleGate`). A result
    without these values (or without the gate) is not realized."""
    gate = cell.get("serverRuleGate") or {}
    found = cell.get("serverRuleDetection") or {}
    detected = found.get("detectedShare")
    clean = (found.get("cleanBaseline") or {}).get("anyRuleFiredShare")
    if not gate or detected is None or clean is None:
        return False
    return float(detected) >= float(gate["minDetectedShare"]) and float(clean) <= float(gate["maxCleanRuleShare"])


def _shape_checked(cell: Mapping) -> bool:
    """The sub-type's shape check ran on the cell and passed: FM and GR for 4-a / 4-b, G7 otherwise. A window cell's GR
    counts only with the landing-minute record (`GR.landing.recorded` true): a result from before it (or from a cache
    recorded only in part) is not a shape check, whatever order the files are merged in."""
    checks = cell.get("checks") or {}
    if cell.get("subType") in PATH_SUBTYPES:  # 4-c: the path shape (G7) and the values-normal check (GR)
        shaped = all((checks.get(name) or {}).get("pass") is True for name in ("G7", "GR")) and \
            bool((checks.get("G7") or {}).get("applies"))
        # a counted shape-by-definition cell (G7 1 by construction) also needs the server rules to catch it
        return shaped and (not cell.get("byDefinition") or _server_rule_realized(cell))
    if cell.get("subType") in RANGE_SUBTYPES:
        if not all((checks.get(name) or {}).get("pass") is True for name in ("FM", "GR")):
            return False
        if cell.get("frame") == "window":
            return ((checks.get("GR") or {}).get("landing") or {}).get("recorded") is True
        return True
    if cell.get("subType") in ABRUPT_SUBTYPES and (checks.get("AB") or {}).get("pass") is not True:
        return False  # 2-a / 2-b: G7 and the abrupt-change check (a result from before AB is not a shape check)
    g7 = checks.get("G7") or {}
    return bool(g7.get("applies")) and g7.get("pass") is True


def subtype_cell_name(cell_id: str) -> str:
    """The cell without its strength point (input / variant / native kept): the sub-type table's unit."""
    parts = cell_id.split("/")
    return "/".join(parts[:2] + parts[3:])


def subtype_cell_role(cell: Mapping, protocol: Mapping, fit_text: Mapping | None = None) -> str | None:
    """The role a sub-type table reads for a result cell: the CURRENT protocol's, not the result file's (a file written
    when the cell had another role must not count it); a cell whose (generator, type) is marked definitionFitUnconfirmed
    is a reference cell whatever its variant or input. `fit_text`: the marked (generator, type) pairs (computed from the
    protocol when not given)."""
    if fit_text is None:
        fit_text = {(e["generator"], e["type"]) for e in protocol["injection"]["cells"] if e.get("definitionFitUnconfirmed")}
    if (cell.get("generator"), cell.get("type")) in fit_text:
        return "reference"
    # the catalog entry the cell was built from (generator, type, input, variant: `injection.cell_entry`), so the
    # native-size reference cell of a type is not read as its main cell
    entry = injection.cell_entry(injection.Cell(cell.get("generator"), cell.get("type"), cell.get("level") or "",
                                                cell.get("input"), cell.get("variant") or "original"), protocol)
    if entry is None:
        return cell.get("role")
    return "reference" if entry.get("definitionFitUnconfirmed") else entry.get("role")


def subtype_summary(cells: Mapping[str, Mapping], protocol: Mapping) -> dict:
    """Per sub-type (protocol validity.subTypes): public_generator_pass when one cell of a public generator
    (modification other than 'custom') passes every judged point it has, custom_only_pass when only a custom cell does,
    not_made otherwise, not_run when the run has no cell of it. A cell counts when its own status passes (statusIfUsed
    for cross / reference / fallback cells) AND its sub-type's shape check ran and passed (`_shape_checked`) at every
    judged point (reference-role cells never count: listed in passingReferenceOnly); a cell that passes without that check (row cells have no G7; a file from before GR) is listed in
    passingWithoutShapeCheck and does not count. Reference strength points (x1_2, x1_5, a Hard point below 2x) are not
    judged.
    A cell's role is the CURRENT protocol's (a protocol cell with definitionFitUnconfirmed is always a reference cell);
    a result file that records another role is warned about (SubtypeRoleWarning) and listed in roleChanged.
    A sub-type with protocol `excluded` (taken out of the goals by the user) gets verdict `excluded` and the protocol
    words whatever its cells did; its cell lists stay as records.
    Categories (userType) list their sub-types' answers. Report only: never changes a cell's status."""
    lookup = {(e["generator"], e["type"]): e.get("subType") for e in protocol["injection"]["cells"]}
    frame_of = {(e["generator"], e["type"]): e.get("frame") for e in protocol["injection"]["cells"]}
    # cells whose G7 is 1 by construction (protocol cell field shapeCheckByConstruction): listed, never counted
    construction = {(e["generator"], e["type"]) for e in protocol["injection"]["cells"]
                    if e.get("shapeCheckByConstruction") and not e.get("byConstructionCounted")}
    # shape by definition (platform cells, byConstructionCounted names the extra check, e.g. AB): counted, marked
    definition = {(e["generator"], e["type"]) for e in protocol["injection"]["cells"]
                  if e.get("shapeCheckByConstruction") and e.get("byConstructionCounted")}
    attempt_of = {(e["generator"], e["type"]): int(e.get("attempt", 1)) for e in protocol["injection"]["cells"]}
    # 4-c counted shape-by-definition cells: the server-rule realization gate (`_server_rule_realized`)
    path_gate = (((protocol.get("validity") or {}).get("G7") or {}).get("path_mismatch") or {}).get(
        "countedByConstruction")
    # reference cells whose blocking checks pass but whose fit to the definition is not shown: listed, never counted
    fit_text = {(e["generator"], e["type"]): e.get("definitionFitText", "") for e in protocol["injection"]["cells"]
                if e.get("definitionFitUnconfirmed")}
    def protocol_role(cell: Mapping) -> str | None:
        return subtype_cell_role(cell, protocol, fit_text)
    groups: dict[tuple, list] = {}
    attempts_seen: dict[str, int] = {}
    role_changed: dict[str, list] = {}
    for cell_id, cell in cells.items():
        key = (cell.get("generator"), cell.get("type"))
        cell = {**cell, "subType": cell.get("subType") or lookup.get(key), "frame": cell.get("frame") or frame_of.get(key),
                "byConstruction": key in construction, "byDefinition": key in definition, "fitText": fit_text.get(key),
                "serverRuleGate": path_gate}
        if not cell.get("subType") or cell.get("pointKind") == "reference":
            continue
        name = subtype_cell_name(cell_id)
        role = protocol_role(cell)
        if cell.get("role") is not None and cell.get("role") != role and name not in role_changed:
            role_changed[name] = [cell.get("role"), role]
            warnings.warn(f"{name}: role {cell.get('role')!r} in the result file, {role!r} in the protocol (protocol used)",
                          SubtypeRoleWarning, stacklevel=2)
        groups.setdefault((cell["subType"], name, cell.get("modification"), role), []).append(cell)
        attempts_seen[name] = attempt_of.get((cell.get("generator"), cell.get("type")), 1)
    out = {}
    for sub, spec in protocol["validity"]["subTypes"]["types"].items():
        everything = {name: (mod, role, items) for (s, name, mod, role), items in groups.items() if s == sub}
        # reference cells (native size, partial drop, variance, ...) are shown, never a sub-type's evidence
        reference_ok = sorted(name for name, (mod, role, items) in everything.items() if role == "reference"
                              and all(_cell_passes(c) and _shape_checked(c) for c in items))
        by_construction = sorted(name for name, (mod, role, items) in everything.items() if role != "reference"
                                 and items[0].get("byConstruction")
                                 and all(_cell_passes(c) and _shape_checked(c) for c in items))
        mine = {name: (mod, items) for name, (mod, role, items) in everything.items() if role != "reference"
                and not (items and items[0].get("byConstruction"))}
        passing = {name: mod for name, (mod, items) in mine.items()
                   if all(_cell_passes(c) and _shape_checked(c) for c in items)}
        unchecked = sorted(name for name, (mod, items) in mine.items()
                           if name not in passing and all(_cell_passes(c) for c in items))
        public = sorted(n for n, m in passing.items() if m != "custom")
        defined = sorted(n for n in passing if mine[n][1] and mine[n][1][0].get("byDefinition"))
        custom = sorted(n for n, m in passing.items() if m == "custom")
        verdict = "not_run" if not everything else PUBLIC_PASS if public else CUSTOM_PASS if custom else NOT_MADE
        words = SUBTYPE_WORDS[verdict]
        if verdict == PUBLIC_PASS and public and all(n in defined for n in public):
            # every public pass is a shape-by-definition cell (counted with AB; 4-c: with GR and the server rules)
            words = BY_DEFINITION_PATH_WORDS if sub in PATH_SUBTYPES else BY_DEFINITION_WORDS
        unconfirmed = {n: items[0]["fitText"] for n, (m, r, items) in everything.items()
                       if r == "reference" and items and items[0].get("fitText") is not None
                       and all(_cell_passes(c) and _shape_checked(c) for c in items)}
        if verdict == NOT_MADE and unconfirmed:
            words = FIT_UNCONFIRMED_WORDS
        excluded = spec.get("excluded")
        if excluded:
            # out of the goals: the cells below stay as records, the verdict is neither a pass nor not_made
            verdict, words = EXCLUDED, excluded.get("words") or SUBTYPE_WORDS[EXCLUDED]
        out[sub] = {"category": spec["category"], "name": spec["name"], "verdict": verdict, "words": words,
                    "passingPublic": public, "passingCustom": custom, "passingWithoutShapeCheck": unchecked,
                    "passingReferenceOnly": reference_ok,
                    # G7 is 1 by construction (the generator sizes to the target mean and the realization matches each
                    # minute): shown as BY_CONSTRUCTION_WORDS, never counted
                    "passingByConstruction": by_construction, "byConstructionWords": BY_CONSTRUCTION_WORDS,
                    # shape by definition, counted (AB passed too): listed with BY_DEFINITION_WORDS
                    "passingByDefinition": defined,
                    # reference cells passing every blocking check, fit to the definition not shown (never counted)
                    "passingFitUnconfirmed": {n: unconfirmed[n] for n in sorted(unconfirmed)},
                    # cells whose result-file role differs from the protocol role ([file, protocol]; protocol used)
                    "roleChanged": {n: r for n, r in sorted(role_changed.items()) if n in everything},
                    "notPassing": sorted([n for n in mine if n not in passing and n not in unchecked]
                                         + [n for n, (m, r, items) in everything.items() if r != "reference"
                                            and items and items[0].get("byConstruction") and n not in by_construction]),
                    # attempt number per cell (protocol cell field attempt): which try each cell is
                    "attempts": {name: attempts_seen[name] for name in sorted(everything)}}
    return out


# evaluation table label (user review 2026-12-14): a 4-a / 4-b sub-type whose cells pass the re-check but have no shape
# check there (FM is tuning-only) is not counted on the evaluation segment, which is not "not made"
EVAL_NOT_COUNTED_WORDS = "평가 구간에서 세지 않음(FM은 튜닝 전용)"


def eval_subtype_words(summary: dict) -> dict:
    """Evaluation sub-type table: the words only (verdict and cell lists unchanged) of a 4-a / 4-b sub-type left
    not_made because its cells pass without a shape check on this segment become EVAL_NOT_COUNTED_WORDS, with
    `evalNotCounted` true."""
    for sub, value in summary.items():
        if sub in RANGE_SUBTYPES and value.get("verdict") == NOT_MADE and value.get("passingWithoutShapeCheck"):
            value["words"] = EVAL_NOT_COUNTED_WORDS
            value["evalNotCounted"] = True
    return summary


def merge_subtype_cells(*files: Mapping) -> dict:
    """Cells of several validity.json bodies of one segment (tuning, or evaluation: never mixed, `subtype_report`
    refuses it) (later files win per cell id), for one sub-type table. Callers order
    the bodies by when they were made (`subtype_report.ordered`), so the argument order does not matter there."""
    cells: dict = {}
    for body in files:
        for cell_id, cell in body["cells"].items():
            cells[cell_id] = cell
    return cells


def observed_case_list(burst: Mapping | None, extra: Sequence[Mapping]) -> list[dict]:
    """The observed customer cases of this run (numbers and labels only): the primary burst case (decides G6
    `observation`) and the extra ones (report only)."""
    out = []
    if burst and burst.get("sudden_spike_count"):
        info = burst["sudden_spike_count"].get("info") or {}
        out.append({"role": "primary (G6 observation)", "label": info.get("label"), "cause": info.get("cause"),
                    "inSplit": info.get("inSplit"), "shape": info.get("shape"), "compareType": "sudden_spike",
                    "keysKept": info.get("keysKept"), "anomalyValues": int(len(burst["sudden_spike_count"]["anomaly"]))})
    for case in extra:
        out.append({"role": "extra (report only)", "label": case.get("label"), "cause": case.get("cause"),
                    "inSplit": case.get("inSplit"), "shape": case.get("shape"), "compareType": case.get("compareType"),
                    "keysKept": (case.get("info") or {}).get("keysKept"), "anomalyValues": int(len(case["anomaly"])),
                    "comparison": "compared with cells of user type " + case["compareType"] if case.get("compareType")
                    else NOT_COMPARED_SHAPE})
    return out


FALLBACK_SWITCH = {"zero_drop": ("zero_drop_global", "zero_drop")}  # protocol validity.fallbackSwitch


def fallback_switches(cells_out: dict) -> dict:
    """protocol validity.fallbackSwitch: a main zero_drop_global cell that fails G7 is not fixed and run again; the
    fallback cell (full stop, custom) of the same point is used instead. Marks the fallback cells (`fallbackActive`)
    and returns {userType: {active, points, mainFailedG7, fallbackCells}}."""
    out = {}
    for user_type, (main_type, fallback_type) in FALLBACK_SWITCH.items():
        failed = [c for c, v in cells_out.items() if v["type"] == main_type and v["role"] == "main"
                  and v["checks"].get("G7", {}).get("pass") is False]
        points = sorted({cells_out[c]["point"] for c in failed}, key=difficulty.strength_rank)
        used = []
        for cell_id, item in cells_out.items():
            if item["type"] == fallback_type and item["role"] == "fallback":
                item["fallbackActive"] = item["point"] in points
                if item["fallbackActive"]:
                    used.append(cell_id)
        out[user_type] = {"active": bool(failed), "points": points, "mainFailedG7": failed, "fallbackCells": used,
                          "rule": "main fails G7 -> fallback (custom) used as the claim cell, no attempt used"}
    return out


def strength_curve(cells_out: Mapping[str, Mapping]) -> list[dict]:
    rows = []
    for cell_id, item in cells_out.items():
        g4 = item["checks"].get("G4", {})
        g5 = item["checks"].get("G5", {})
        strength = g4.get("strength", {})
        rows.append({"generator": item["generator"], "type": item["type"], "variant": item["variant"],
                     "input": item["input"], "point": item["point"], "pointKind": item["pointKind"],
                     "rank": difficulty.strength_rank(item["point"]), "cell": cell_id, "status": item["status"],
                     "rule": "; ".join(g4.get("strengthRule", [])),
                     "sigmaMedian": strength.get("sigmaDistance", {}).get("median"),
                     "multipleMedian": (strength.get("elapsedMultiple") or strength.get("multiple")
                                        or strength.get("countMultiple") or {}).get("median"),
                     "multipleTrainMedian": (strength.get("elapsedMultipleTrain") or strength.get("multipleTrain")
                                             or strength.get("countMultipleTrain") or {}).get("median"),
                     "normalQuantile": g4.get("normalQuantileOfMedian"), "previewRule": g4.get("previewRule"),
                     "preview": g4.get("preview"), "previewFloor": g4.get("floor"), "unit": g4.get("unit"),
                     "auc": g5.get("singleValueAuc"), "shareOutsideNormal": g5.get("shareOutsideNormal")})
    return sorted(rows, key=lambda r: (r["generator"], r["type"], str(r["variant"]), str(r["input"]), r["rank"]))


def cause_card_table(cells: Sequence[injection.Cell], protocol: Mapping) -> list[dict]:
    cards = protocol["injection"]["causeCards"]
    seen, out = set(), []
    for cell in cells:
        entry = injection.cell_entry(cell, protocol) or {}
        key = (cell.generator, cell.type, cell.variant, cell.input)
        if key in seen:
            continue
        seen.add(key)
        card = cards.get(entry.get("causeCard"), {})
        out.append({"generator": cell.generator, "type": cell.type, "variant": cell.variant, "input": cell.input,
                    "role": entry.get("role"), "userType": entry.get("userType"), "frame": entry.get("frame"),
                    "points": ",".join(entry.get("points", [])), "modification": entry.get("modification"),
                    "causeFit": card.get("causeFit"),
                    "modificationParts": json.dumps(entry.get("modificationParts", {}), ensure_ascii=False),
                    "publicSource": entry.get("publicSource"), "causeCard": entry.get("causeCard"),
                    **{f"card_{k}": v for k, v in card.items()}})
    return out


def non_normal_rows(base: dataset.Base) -> dict:
    """Counts of non-S PROCESS rows per segment and status (aggregate numbers only)."""
    frame = base.frame
    table = frame[frame["status"].astype(str) != "S"].groupby(["segment", "status"]).size()
    return {f"{segment}/{status}": int(n) for (segment, status), n in table.items()}


def failed_rows_report(events: pd.DataFrame, weak_at_most: int = 2) -> dict | None:
    """Report only (never blocking): failed rows each fail-rate event made (`failures_set`, carried rounding) — minimum,
    median and the share of events with at most `weak_at_most` failed rows (weak events). None when the cell's events
    carry no failed-row count."""
    if not len(events) or "failures_set" not in events or events["failures_set"].isna().all():
        return None
    made = events["failures_set"].dropna().to_numpy(dtype="float64")
    return {"events": int(len(made)), "min": float(made.min()), "median": float(np.median(made)),
            "weakAtMost": int(weak_at_most), "weakShare": float(np.mean(made <= weak_at_most)),
            "expectedMedian": float(np.median(events["failures_expected"].dropna())) if "failures_expected" in events
            and events["failures_expected"].notna().any() else None,
            "note": "report only: failed rows per event of the fail-rate cell (weak events = at most 2 failed rows)"}


CELL_COLUMNS = ("cell", "status", "role", "userType", "generator", "type", "point", "pointKind", "input", "modification",
                "causeFit", "statusIfUsed", "fallbackActive", "events", "attempt", "retriesLeft", "blockingFailed", "G1",
                "G2_impossible", "G2_discardShare", "G2", "G3", "G3_nothingInjected", "G4_preview", "G4_floor", "G5_auc",
                "G5_outside", "G5", "G6_overlap", "G7", "G7_value", "FM", "FM_relationOut", "FM_elapsedChanged",
                "batchesFailed", "failRows_min", "failRows_median", "failRows_weakShare", "PE_unitsJudged",
                "PE_newShare", "PE_newServerShare")


def cell_rows(result: Mapping) -> list[dict]:
    rows = []
    for cell_id, item in result["cells"].items():
        checks = item["checks"]
        g7 = checks.get("G7", {})
        g7_value = next((g7[k] for k in ("realizedOverTargetMedian", "zeroMinuteShare", "spearmanEventMedian") if k in g7), None)
        fm = checks.get("FM", {})
        main_pair = (next(iter(fm.get("pairs", {}).values()), {}) if fm.get("pairs") else fm) if fm else {}
        rows.append({"cell": cell_id, "status": item["status"], "role": item["role"], "userType": item["userType"],
                     "generator": item["generator"], "type": item["type"], "point": item["point"],
                     "pointKind": item["pointKind"], "input": item["input"], "modification": item["modification"],
                     "causeFit": item.get("causeFit"), "statusIfUsed": item.get("statusIfUsed"),
                     "fallbackActive": item.get("fallbackActive"),
                     "events": item["events"], "attempt": item["attempt"], "retriesLeft": item["retriesLeft"],
                     "blockingFailed": ";".join(item["blockingFailed"]), "G1": checks["G1"].get("pass"),
                     "G2_impossible": checks["G2"].get("impossibleTotal"), "G2_discardShare": checks["G2"].get("discardShare"),
                     "G2": checks["G2"].get("pass"), "G3": checks["G3"].get("pass"),
                     "G3_nothingInjected": checks["G3"].get("nothingInjected"),
                     "G4_preview": checks.get("G4", {}).get("preview"), "G4_floor": checks.get("G4", {}).get("floor"),
                     "G5_auc": checks.get("G5", {}).get("singleValueAuc"),
                     "G5_outside": checks.get("G5", {}).get("shareOutsideNormal"), "G5": checks.get("G5", {}).get("pass"),
                     "G6_overlap": checks.get("G6", {}).get("overlap"), "G7": g7.get("pass"), "G7_value": g7_value,
                     "FM": fm.get("pass") if fm else None, "FM_relationOut": main_pair.get("relationOutShare"),
                     "FM_elapsedChanged": fm.get("elapsedChangedShare") if fm else None,
                     "batchesFailed": checks["G3"].get("batchesFailed"),
                     "failRows_min": (item.get("failedRows") or {}).get("min"),
                     "failRows_median": (item.get("failedRows") or {}).get("median"),
                     "failRows_weakShare": (item.get("failedRows") or {}).get("weakShare"),
                     "PE_unitsJudged": (item.get("protocolSideEffect") or {}).get("unitsJudged"),
                     "PE_newShare": (item.get("protocolSideEffect") or {}).get("newViolationShare"),
                     "PE_newServerShare": (item.get("protocolSideEffect") or {}).get("newServerViolationShare")})
    return rows


# ---------------------------------------------------------------- summary.csv (one readable line per cell)

SUMMARY_COLUMNS = ("cell", "userType", "type", "generator", "role", "point", "status", "statusCode", "blockingFailed",
                   "G1", "G2", "G3", "G5", "G7", "FM", "G4_strength", "G6_case", "G6_extraCases", "FM_relationOut",
                   "failedRows", "protocolSideEffect", "causeFit")
STATUS_WORDS = {"pass": "통과", "pass_no_observation": "통과(관측 근거 없음)", "validity_failed": "미통과",
                "reference_cell": "참고", "recheck_pass": "재확인 통과"}


def _num(value, digits: int = 3) -> str:
    if value is None or (isinstance(value, float) and not math.isfinite(value)):
        return "-"
    return f"{value:.{digits}g}" if isinstance(value, float) else str(value)


def _verdict(passed) -> str:
    return "해당 없음" if passed is None else ("통과" if passed else "미통과")


def summary_checks(checks: Mapping, rules: Mapping) -> dict[str, str]:
    """'measured / criterion / verdict' per blocking check (protocol validity.summaryColumns)."""
    out = {}
    g1 = checks.get("G1")
    if g1 is not None:
        missing = list(g1.get("missingCellFields") or []) + list(g1.get("missingCardFields") or [])
        out["G1"] = (f"빠진 칸 {len(missing)}{' (' + ','.join(missing) + ')' if missing else ''} / 원인 카드·칸 항목 모두 채움"
                     f" / {_verdict(g1.get('pass'))}")
    g2 = checks.get("G2")
    if g2 is not None:
        r = rules["G2"]
        out["G2"] = (f"불가능 행 {_num(g2.get('impossibleTotal'))}, 버림 비율 {_num(g2.get('discardShare'))} / "
                     f"불가능 행 <= {r['maxImpossibleRows']}, 버림 비율 <= {r['maxDiscardShare']} / {_verdict(g2.get('pass'))}")
    g3 = checks.get("G3")
    if g3 is not None:
        r = rules["G3"]
        out["G3"] = (f"사건 {_num(g3.get('events'))}, 안 들어간 사건 {_num(g3.get('nothingInjected'))} / "
                     f"사건 >= {r['minEventsPerCellSeed']}, 안 들어간 사건 <= {r['maxNothingInjected']} / "
                     f"{_verdict(g3.get('pass'))}")
    g5 = checks.get("G5")
    if g5 is not None:
        drops = g5.get("drops") or []
        worst = max((d["drop"] for d in drops), default=None)
        out["G5"] = (f"AUC {_num(g5.get('singleValueAuc'))}, 최대 하락 {_num(worst)} / 강도 순서에서 AUC 하락 <= "
                     f"{rules['G5']['maxAucDrop']} / {_verdict(g5.get('pass'))}")
    g7 = checks.get("G7")
    if g7 is not None:
        r = rules["G7"]
        if "realizedOverTargetMedian" in g7:
            low, high = r["sudden_spike"]["medianRatio"]
            measured = (f"실현 배수 중앙 {_num(g7['realizedOverTargetMedian'])}, {r['sudden_spike']['atLeast']} 이상 비율 "
                        f"{_num(g7.get('shareAtLeast'))}")
            criterion = f"{low}~{high}, 비율 >= {r['sudden_spike']['minShareAtLeast']}"
        elif "zeroMinuteShare" in g7:
            measured = f"0이 된 분 비율 {_num(g7['zeroMinuteShare'])}, 자정 겹침 {_num(g7.get('midnightOverlapEvents'))}"
            criterion = (f"비율 >= {r['zero_drop']['minZeroMinuteShare']}, 자정 겹침 <= "
                         f"{r['zero_drop']['maxMidnightOverlap']}")
        elif "spearmanEventMedian" in g7:
            low, high = r["gradual_drift"]["endRatio"]
            measured = (f"순위 상관 {_num(g7['spearmanEventMedian'])}, 끝 배수 {_num(g7.get('endRatioEventMedian'))}")
            criterion = f"상관 >= {r['gradual_drift']['minSpearman']}, 끝 배수 {low}~{high}"
        else:
            measured, criterion = (g7.get("reason") or "-"), "-"
        out["G7"] = f"{measured} / {criterion} / {_verdict(g7.get('pass'))}"
    fm = checks.get("FM")
    if fm is not None and "pairs" not in fm and "pair" in fm:  # window relation check
        out["FM"] = (f"창 관계 밖 비율 {_num(fm.get('relationOutShare'))}, 순위 상관 주입 {_num(fm.get('spearmanInjected'))}"
                     f" / 정상 {_num(fm.get('spearmanNormal'))}, 판정 못 한 키 {fm.get('keysNotJudged') or {}} / 비율 >= "
                     f"{rules['FM']['minRelationOutShare']}, |주입 상관| < |정상 상관| / {_verdict(fm.get('pass'))}")
    elif fm is not None:
        main = next(iter((fm.get("pairs") or {}).values()), {})
        out["FM"] = (f"관계 밖 비율 {_num(main.get('relationOutShare'))}, 순위 상관 주입 {_num(main.get('spearmanInjected'))}"
                     f" / 정상 {_num(main.get('spearmanNormal'))} / 비율 >= {rules['FM']['minRelationOutShare']}, "
                     f"|주입 상관| < |정상 상관| / {_verdict(fm.get('pass'))}")
    return out


def summary_rows(result: Mapping) -> list[dict]:
    rules = result["thresholds"]
    rows = []
    for cell_id, item in result["cells"].items():
        checks = item["checks"]
        g4 = checks.get("G4", {})
        strength = g4.get("strength", {}) or {}
        multiple = (strength.get("elapsedMultiple") or strength.get("multiple") or strength.get("countMultiple") or {})
        g6 = checks.get("G6", {})
        extra = g6.get("extraCases") or []
        fm = checks.get("FM", {})
        main_pair = (next(iter(fm.get("pairs", {}).values()), {}) if fm.get("pairs") else fm) if fm else {}
        failed = item.get("failedRows") or {}
        effect = item.get("protocolSideEffect") or {}
        new_kinds = {}
        for slot in (effect.get("bySource") or {}).values():
            for kind, n in slot.get("new", {}).items():
                new_kinds[kind] = new_kinds.get(kind, 0) + n
        top = ", ".join(f"{k} {v}" for k, v in sorted(new_kinds.items(), key=lambda kv: -kv[1]) if v)
        rows.append({"cell": cell_id, "userType": item.get("userType"), "type": item.get("type"),
                     "generator": item.get("generator"), "role": item.get("role"), "point": item.get("point"),
                     "status": STATUS_WORDS.get(item["status"], item["status"]), "statusCode": item["status"],
                     "blockingFailed": ";".join(item.get("blockingFailed") or []),
                     **{name: "" for name in ("G1", "G2", "G3", "G5", "G7", "FM")}, **summary_checks(checks, rules),
                     "G4_strength": (f"시그마 중앙 {_num(strength.get('sigmaDistance', {}).get('median'))}, 배수 중앙 "
                                     f"{_num(multiple.get('median'))}, 미리보기 {_num(g4.get('preview'))} / 바닥 "
                                     f"{_num(g4.get('floor'))}") if g4 else "",
                     "G6_case": (f"겹침 {g6.get('overlap')}" if g6.get("observation") else (g6.get("text") or "")) if g6 else "",
                     "G6_extraCases": "; ".join(f"{c.get('label')}: " + (f"겹침 {c.get('overlap')}" if c.get("observation")
                                                                         else (c.get("text") or "")) for c in extra),
                     "FM_relationOut": _num(main_pair.get("relationOutShare")) if fm else "",
                     "failedRows": (f"최소 {_num(failed.get('min'))}, 중앙 {_num(failed.get('median'))}, 약한 사건 비율 "
                                    f"{_num(failed.get('weakShare'))}") if failed else "",
                     "protocolSideEffect": (f"판정 거래 {effect.get('unitsJudged')}, 새 위반 비율 "
                                            f"{_num(effect.get('newViolationShare'))} (서버 규칙 "
                                            f"{_num(effect.get('newServerViolationShare'))}){'; ' + top if top else ''}")
                     if effect else "",
                     "causeFit": item.get("causeFit")})
    return rows


def write(result: Mapping, out: Path) -> dict:
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    (out / "validity.json").write_text(json.dumps(result, ensure_ascii=False, indent=1, default=_json_default),
                                       encoding="utf-8")
    pd.DataFrame(cell_rows(result), columns=list(CELL_COLUMNS)).to_csv(out / "cells.csv", index=False, encoding="utf-8")
    pd.DataFrame(summary_rows(result), columns=list(SUMMARY_COLUMNS)).to_csv(out / "summary.csv", index=False,
                                                                                encoding="utf-8-sig")
    pd.DataFrame(result["strengthCurve"]).to_csv(out / "strength_curve.csv", index=False, encoding="utf-8")
    pd.DataFrame(result["causeCards"]).to_csv(out / "cause_cards.csv", index=False, encoding="utf-8")
    counts = pd.Series([c["status"] for c in result["cells"].values()]).value_counts().to_dict()
    return {"out": str(out), "statuses": {k: int(v) for k, v in counts.items()}}


def _json_default(value):
    if isinstance(value, (np.integer,)):
        return int(value)
    if isinstance(value, (np.floating,)):
        return None if not math.isfinite(float(value)) else float(value)
    if isinstance(value, (np.bool_,)):
        return bool(value)
    if isinstance(value, np.ndarray):
        return value.tolist()
    return str(value)
