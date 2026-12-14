"""Main-evaluation runner (model-agnostic skeleton). One configuration =
(frame, split plan, input A/B or window, model, setting candidate, seed):

1. fit on the TRAINING segment (normal units, seeded sample when the model has a `train_cap`)
2. score the clean tuning and evaluation units; thresholds come from TUNING scores only — grouped-alert budgets per day
   (`scoring.thresholdBudgetsPerDay`, main = 24 with the 1% non-injected share cap, 48 = sensitivity, the smaller ones
   for the parallel split of RQ2) and the fixed 1% alert rate
3. score every injection batch of the tuning segment (setting selection, RQ5 leave-one-type-out) and the evaluation
   segment (scoring only — nothing is fitted or chosen there)
4. write `runs/<bundle>/<plan>/<config>.json` (+ `.events.parquet`: per evaluation event the max score per tick of its
   key inside [start + 1, end + W], so any threshold or a parallel combination can be applied later)

Injection batches are built once per (plan, seed, segment) under `cache/<plan>/s<seed>/<segment>/` and shared by all
models (`injection.py`). A finished configuration is skipped on the next run (resume). Each configuration records wall
time, peak process memory (sampled), seeds, package versions, git commit and protocol version.

    python -m research.evaluation.model_selection.run_eval --bundle row --plan main --process <PROCESS.csv> \
        --splits <splits.json> --gen-python <generation venv python> [--seeds 11 23] [--models iforest ecod] \
        [--inputs A B] [--threads 4] [--keys-limit 5] [--dry-run]

Bundles: `row` / `window` (model runs; `--inject-only` builds the batches and stops), `cross` and `rq2` (computed from
saved results by `aggregate.py`, no model runs; the full report goes to `runs/report/<plan>/<bundle>.json`, the
terminal gets a summary), `speed-row` / `speed-window` (decision speed measured again alone, `speed_only`), `external`
(the same models on FlowBench / IoT-SFC / RCAEval RE2, `external/run.py`; `--flowbench`, `--iot-sfc`, `--re2`), `rq34` (RQ3 / RQ4 from saved
results, `runs/report/<plan>/rq34.json`) and `validity` (synthetic validity checks, `validity.py`: one seed, the tuning
segment by default, cells of roles main / aux / fallback; `--segment eval` re-checks G2 / G3 / G7 (the cell status) and runs AB / GR
(the evaluation sub-type table only);
`--attempt` = 1..3, recorded; results under `runs/validity/<plan>/<segment>/s<seed>/a<attempt>/`; the same attempt run
again retries the failed batches only), `fixed-rules` (hard-rule and rule-recommendation p95 baselines on the same
injection cache, `fixed_rules.py`, `runs/fixed/<plan>/`), `rule-thresholds` (the p95 rule's number made stricter —
p99 / p99.5 / p99.9 / max x k — on the same cache, analysis only, `rule_thresholds.py`,
`runs/rule_thresholds/<plan>/summary.json`) and `aggregate` (conclusion cells from the validity results,
strength-curve table and RQ answers, `aggregate.final_report`, `runs/report/<plan>/final.json`).
Row and window runs need `--transactions` (TRANSACTION.csv: rows of transactions failed by the server rule leave
scoring like non-S rows); `--inputs` defaults to A B Bx (Bx configurations score the Feature Mismatch main cell only).
"""
from __future__ import annotations

import argparse
import ctypes
import hashlib
import json
import os
import platform
import subprocess
import sys
import threading
import time
from dataclasses import dataclass
from importlib import metadata
from pathlib import Path
from typing import Any, Mapping, Sequence

import numpy as np
import pandas as pd

from . import _paths, dataset, injection, metrics, models

_paths.ensure()
import trend_aggregation as ta  # noqa: E402

PACKAGES = ("numpy", "pandas", "scikit-learn", "scipy", "torch", "pyod", "numalogic", "pyarrow")
Z_COLUMNS = [f"{name}_z" for name in ta.FEATURE_NAMES]
RUNS = _paths.PACKAGE_DIR / "runs"
CACHE = _paths.PACKAGE_DIR / "cache"


# ---------------------------------------------------------------- provenance and resources

def provenance_sha() -> str:
    """Hash of the protocol WITHOUT `rqRules`: what injection batches and configuration results depend on. The
    aggregation rules only act on saved results, so editing their text does not invalidate caches or results."""
    protocol = json.loads(_paths.PROTOCOL.read_text(encoding="utf-8"))
    protocol.pop("rqRules", None)
    return hashlib.sha256(json.dumps(protocol, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()


def split_sha(split: Mapping) -> str:
    """Hash of one plan's split content (days of every segment): the same plan name with other days is another run."""
    return hashlib.sha256(json.dumps({k: sorted(v) for k, v in split.items()}, sort_keys=True).encode()).hexdigest()


def data_sha(process: Path | None) -> str | None:
    """Hash of the data file's name and size (cheap identity of the PROCESS file the run read)."""
    if process is None:
        return None
    path = Path(process)
    size = path.stat().st_size if path.exists() else None
    return hashlib.sha256(f"{path.name}|{size}".encode()).hexdigest()


def provenance() -> dict:
    versions = {}
    for name in PACKAGES:
        try:
            versions[name] = metadata.version(name)
        except metadata.PackageNotFoundError:
            versions[name] = None
    try:
        commit = subprocess.run(["git", "rev-parse", "HEAD"], cwd=_paths.REPO, capture_output=True, text=True,
                                check=False).stdout.strip() or None
        dirty = subprocess.run(["git", "status", "--porcelain", "--", str(_paths.PACKAGE_DIR)], cwd=_paths.REPO,
                               capture_output=True, text=True, check=False).stdout.strip() != ""
    except OSError:
        commit, dirty = None, None
    protocol_bytes = _paths.PROTOCOL.read_bytes()
    return {"packages": versions, "python": platform.python_version(), "gitCommit": commit, "gitDirty": dirty,
            "protocolVersion": json.loads(protocol_bytes)["version"],
            "protocolSha256": hashlib.sha256(protocol_bytes).hexdigest(), "platform": platform.platform()}


class _MemoryCounters(ctypes.Structure):
    _fields_ = [("cb", ctypes.c_ulong), ("PageFaultCount", ctypes.c_ulong), ("PeakWorkingSetSize", ctypes.c_size_t),
                ("WorkingSetSize", ctypes.c_size_t), ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPagedPoolUsage", ctypes.c_size_t), ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                ("QuotaNonPagedPoolUsage", ctypes.c_size_t), ("PagefileUsage", ctypes.c_size_t),
                ("PeakPagefileUsage", ctypes.c_size_t)]


def current_rss() -> int | None:
    """Resident memory of this process in bytes (Windows working set; Linux /proc)."""
    if sys.platform == "win32":
        counters = _MemoryCounters()
        counters.cb = ctypes.sizeof(counters)
        kernel32, psapi = ctypes.windll.kernel32, ctypes.windll.psapi
        kernel32.GetCurrentProcess.restype = ctypes.c_void_p
        psapi.GetProcessMemoryInfo.argtypes = [ctypes.c_void_p, ctypes.POINTER(_MemoryCounters), ctypes.c_ulong]
        if psapi.GetProcessMemoryInfo(kernel32.GetCurrentProcess(), ctypes.byref(counters), counters.cb):
            return int(counters.WorkingSetSize)
        return None
    try:
        with open("/proc/self/statm", encoding="ascii") as handle:
            return int(handle.read().split()[1]) * os.sysconf("SC_PAGE_SIZE")
    except OSError:
        return None


class PeakMemory:
    """Peak resident memory while the block runs (a thread samples every `interval` s; covers numpy and torch)."""

    def __init__(self, interval: float = 0.05):
        self.interval, self.peak, self.start = interval, 0, None
        self._stop = threading.Event()

    def _run(self):
        while not self._stop.is_set():
            value = current_rss()
            if value is not None:
                self.peak = max(self.peak, value)
            self._stop.wait(self.interval)

    def __enter__(self):
        self.start = current_rss()
        self.peak = self.start or 0
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()
        return self

    def __exit__(self, *exc):
        self._stop.set()
        self._thread.join()
        value = current_rss()
        if value is not None:
            self.peak = max(self.peak, value)

    def report(self) -> dict:
        mib = 1024 * 1024
        return {"peakMiB": round(self.peak / mib, 1) if self.peak else None,
                "startMiB": round(self.start / mib, 1) if self.start else None,
                "peakAboveStartMiB": round((self.peak - self.start) / mib, 1) if self.peak and self.start else None}


# ---------------------------------------------------------------- units

@dataclass
class Units:
    """Scorable units of one segment for one frame/input: table (adapter, process, tick[, uid], injected, excluded) and
    the model inputs aligned with it."""
    table: pd.DataFrame
    X: np.ndarray
    meta: pd.DataFrame
    extra: Mapping[str, Any]


class UnitSource:
    """Clean units per segment, built once per base and shared by every configuration of the run."""

    def __init__(self, base: dataset.Base):
        self.base = base
        self._cache: dict = {}

    def row(self, segment: str, kind: str) -> Units:
        """Row units. Training: every S row (models are fitted like the server). Tuning / evaluation: the rows of the
        segment's target keys only (`Base.target_keys`), so the row frame's daily budget covers the same keys as the
        window frame; the left-out rows are counted in `row_info`."""
        key = ("row", segment, kind)
        if key not in self._cache:
            matrix, meta = self.base.row_units[(segment, kind)]
            X = matrix.to_numpy(dtype="float64")
            if segment != "train":
                keep = self.base.target_row_mask(segment, meta)
                self._cache[("rowInfo", segment, kind)] = {
                    "rows": int(len(meta)), "targetRows": int(keep.sum()), "rowsLeftOut": int((~keep).sum()),
                    "keysLeftOut": int(meta.loc[~keep, ["adapter", "process"]].drop_duplicates().shape[0]),
                    "targetKeys": int(meta.loc[keep, ["adapter", "process"]].drop_duplicates().shape[0])}
                meta, X = meta[keep].reset_index(drop=True), X[keep]
            table = meta[["adapter", "process", "tick", "uid"]].assign(injected=False, excluded=self.row_failure(segment, meta))
            if segment != "train":
                from . import windows

                by_status = windows.failure_window_flag(self.base.frame, meta, self.base.lookback, reasons=("status",))
                info = self._cache.setdefault(("rowInfo", segment, kind), {})
                info["excludedRows"] = int(table["excluded"].sum())
                info["excludedRowsByTransactionOnly"] = int((table["excluded"].to_numpy() & ~by_status).sum())
            self._cache[key] = Units(table, X, meta, {})
        return self._cache[key]

    def row_info(self, segment: str, kind: str) -> dict:
        self.row(segment, kind)
        return dict(self._cache.get(("rowInfo", segment, kind), {}))

    def row_failure(self, segment: str, meta: pd.DataFrame) -> np.ndarray:
        """Real-failure mask for row units: the row's alert tick (END minute + 1) has a window touching a non-S row of
        the key — the same (key, tick) rule as the window frame, so both frames leave out the same moments."""
        key = ("rowFailure", segment, len(meta))
        if key not in self._cache:
            from . import windows

            self._cache[key] = windows.failure_window_flag(self.base.frame, meta, self.base.lookback)
        return self._cache[key]

    def window(self, segment: str, sequence: bool) -> Units:
        key = ("window", segment, sequence)
        if key not in self._cache:
            ticks = self.base.evaluable_ticks(segment)  # target keys only (protocol targetKeys)
            table = ticks[["adapter", "process", "tick"]].assign(injected=False, excluded=ticks["excluded"].to_numpy(dtype=bool))
            if sequence:
                X = self.base_sequences(segment, ticks)
            else:
                X = ticks[Z_COLUMNS].to_numpy(dtype="float64")
            self._cache[key] = Units(table, X, ticks, {"referenceTable": self.base.reference.table})
        return self._cache[key]

    def base_sequences(self, segment: str, ticks: pd.DataFrame) -> np.ndarray:
        from . import windows

        if "bins" not in self._cache:
            self._cache["bins"] = windows.bin_table(self.base.aggregation)
        return windows.sequence_matrix(self._cache["bins"], ticks, self.base.sequence_reference, self.base.lookback)


def train_inputs(source: UnitSource, adapter: models.ModelAdapter, kind: str, seed: int) -> models.Inputs:
    """Training units (normal units of the training segment), seeded sample when the model caps them."""
    rng = np.random.default_rng(seed)
    if adapter.frame == "row":
        units = source.row("train", kind)
        rows = np.arange(len(units.X))
        if adapter.train_cap and len(rows) > adapter.train_cap:
            rows = np.sort(rng.choice(len(rows), size=adapter.train_cap, replace=False))
        return models.Inputs(units.X[rows], units.meta.iloc[rows].reset_index(drop=True), {})
    # window models: ready training ticks of the reference (target) keys; `all_keys` (sensitivity) = every key, as
    # the server trains
    ticks = source.base.ready_ticks("train") if adapter.train_scope == "all_keys" else source.base.evaluable_ticks("train")
    rows = np.arange(len(ticks))
    if adapter.train_cap and len(rows) > adapter.train_cap:
        rows = np.sort(rng.choice(len(rows), size=adapter.train_cap, replace=False))
    chosen = ticks.iloc[rows].reset_index(drop=True)
    if adapter.input == "sequence":
        X = source.base_sequences("train", chosen)
    else:
        X = chosen[Z_COLUMNS].to_numpy(dtype="float64")
    return models.Inputs(X, chosen, {"referenceTable": source.base.reference.table})


def batch_units(batch: injection.Batch, adapter: models.ModelAdapter, kind: str) -> Units | None:
    if adapter.frame == "row":
        table = batch.rows.get(kind)
        if table is None or not len(table):
            return None
        features = [c for c in table.columns if c not in ("injected", "excluded", "adapter", "process", "end_bin", "tick",
                                                          "elapsed_raw", "status")]
        meta = table.reset_index()[["uid", "adapter", "process", "end_bin", "tick", "elapsed_raw", "status"]]
        units = meta[["adapter", "process", "tick", "uid"]].assign(injected=table["injected"].to_numpy(dtype=bool),
                                                                   excluded=table["excluded"].to_numpy(dtype=bool))
        return Units(units, table[features].to_numpy(dtype="float64"), meta, {})
    if not len(batch.window):
        return None
    table = batch.window[["adapter", "process", "tick"]].assign(injected=batch.window["injected"].to_numpy(dtype=bool),
                                                                excluded=batch.window["excluded"].to_numpy(dtype=bool))
    X = batch.sequences if adapter.input == "sequence" else batch.window[Z_COLUMNS].to_numpy(dtype="float64")
    return Units(table, X, batch.window, {})


def unit_checksum(table: pd.DataFrame) -> str:
    """Identity of a clean unit list (order included), so saved clean scores can be matched to their units later."""
    columns = [c for c in ("adapter", "process", "tick", "uid") if c in table]
    digest = hashlib.sha256()
    for column in columns:
        digest.update(pd.util.hash_pandas_object(table[column], index=False).to_numpy().tobytes())
    return digest.hexdigest()[:16]


def batch_speed(adapter: models.ModelAdapter, model: Any, units: Units, seed: int, *, size: int = 1000,
                repeats: int = 30) -> dict:
    """Decision speed (plan 3.4 cost table): wall time of scoring one batch of `size` clean evaluation units, `repeats`
    seeded batches; P50 / P95 in ms and per unit in microseconds."""
    if len(units.X) < size:
        return {"batches": 0}
    rng = np.random.default_rng(seed)
    times = []
    for start in rng.integers(0, len(units.X) - size + 1, size=repeats):
        part = models.Inputs(units.X[start:start + size], units.meta.iloc[start:start + size].reset_index(drop=True),
                             units.extra)
        point = time.perf_counter()
        models.checked_scores(adapter, model, part)
        times.append((time.perf_counter() - point) * 1000)
    p50, p95 = float(np.percentile(times, 50)), float(np.percentile(times, 95))
    return {"batches": repeats, "size": size, "p50Ms": round(p50, 3), "p95Ms": round(p95, 3),
            "p95UsPerUnit": round(p95 * 1000 / size, 3)}


def score_units(adapter: models.ModelAdapter, model: Any, units: Units, chunk: int = 200_000) -> np.ndarray:
    out = []
    for begin in range(0, len(units.X), chunk):
        part = models.Inputs(units.X[begin:begin + chunk], units.meta.iloc[begin:begin + chunk].reset_index(drop=True),
                             units.extra)
        out.append(models.checked_scores(adapter, model, part))
    # one score dtype everywhere: clean scores, batch (patch) scores, saved event ticks and thresholds are float32 values,
    # so a threshold fitted on saved scores compares exactly like the one fitted in the run
    return (np.concatenate(out) if out else np.zeros(0)).astype(np.float32)


# ---------------------------------------------------------------- per-batch scoring

def _removed_mask(clean: pd.DataFrame, batch: injection.Batch, adapter: models.ModelAdapter, kind: str) -> np.ndarray:
    if adapter.frame == "row":
        gone = batch.rows_removed.get(kind)
        return clean["uid"].isin(gone).to_numpy() if gone is not None and len(gone) else np.zeros(len(clean), bool)
    if not len(batch.window_removed):
        return np.zeros(len(clean), bool)
    index = pd.MultiIndex.from_frame(batch.window_removed[["adapter", "process", "tick"]])
    return pd.MultiIndex.from_frame(clean[["adapter", "process", "tick"]]).isin(index)


def event_ticks(events: pd.DataFrame, units: pd.DataFrame, lookback: int) -> pd.DataFrame:
    """Per event: max score per tick of its key inside [start + 1, end + W] plus whether any excluded unit is there."""
    if not len(events):
        return pd.DataFrame(columns=["event_id", "tick", "score", "excluded"])
    by_key = units.groupby(["adapter", "process"], sort=False).indices
    ticks = units["tick"].to_numpy(dtype=np.int64)
    scores = units["score"].to_numpy(dtype="float64")
    excluded = units["excluded"].to_numpy(dtype=bool)
    parts = []
    for event in events.itertuples(index=False):
        rows = by_key.get((event.adapter, event.process))
        if rows is None:
            continue
        inside = rows[(ticks[rows] >= int(event.start_bin) + 1) & (ticks[rows] <= int(event.end_bin) + lookback)]
        if not len(inside):
            continue
        part = pd.DataFrame({"tick": ticks[inside], "score": scores[inside], "excluded": excluded[inside]})
        part = part.groupby("tick").agg(score=("score", "max"), excluded=("excluded", "max")).reset_index()
        part.insert(0, "event_id", event.event_id)
        parts.append(part)
    return pd.concat(parts, ignore_index=True) if parts else pd.DataFrame(columns=["event_id", "tick", "score", "excluded"])


def detect(events: pd.DataFrame, ticks: pd.DataFrame, threshold: float) -> pd.DataFrame:
    """detected / delay per event at a threshold, from `event_ticks`. Delay = first alerting tick - start."""
    alerting = ticks[metrics.at_or_above(ticks["score"].to_numpy(), threshold)]
    first = alerting.groupby("event_id")["tick"].min()
    touching = ticks.groupby("event_id")["excluded"].max() if len(ticks) else pd.Series(dtype=bool)
    out = events[["event_id", "start_bin"]].copy()
    out["first_tick"] = out["event_id"].map(first)
    out["detected"] = out["first_tick"].notna()
    out["delay_minutes"] = out["first_tick"] - out["start_bin"]
    out["touching_excluded"] = out["event_id"].map(touching).fillna(False).astype(bool)
    return out


def _cell_metrics(events: pd.DataFrame, ticks: pd.DataFrame, positives: np.ndarray, negatives: np.ndarray,
                  thresholds: Mapping[str, float]) -> dict:
    labels = np.r_[np.zeros(len(negatives), int), np.ones(len(positives), int)]
    scores = np.r_[negatives, positives]
    out = {"events": int(len(events)), "positiveUnits": int(len(positives)),
           "prAuc": metrics.pr_auc(labels, scores) if len(positives) else None}
    for name, threshold in thresholds.items():
        found = detect(events, ticks, threshold)
        clean = found[~found["touching_excluded"]]
        out[name] = {"unitRecall": float(metrics.at_or_above(positives, threshold).mean()) if len(positives) else None,
                     "eventRecall": float(found["detected"].mean()) if len(found) else None,
                     "eventRecallWithoutTouching": float(clean["detected"].mean()) if len(clean) else None,
                     "eventsTouchingExcluded": int(found["touching_excluded"].sum()),
                     "medianDelay": float(found["delay_minutes"].median()) if found["detected"].any() else None,
                     "f1": metrics.f1_at_threshold(labels, scores, threshold)["f1"] if len(positives) else None}
    return out


def scores_cell(events: pd.DataFrame, adapter: models.ModelAdapter, kind: str | None, *,
                operational: bool = False) -> bool:
    """Which cells a configuration scores. ADBench cells live in one row input: a row configuration scores only the
    cells of its own input, and window configurations none of them (an ADBench event changes at most
    `ADBENCH_MAX_ROWS_PER_EVENT` rows, so the window frame barely sees it; ADBench is a row-frame cell only).
    The one exception: the operating configuration M-운영 (`operational`, rqRules.models.operational.row, input A)
    also scores the ADBench cells of the other row inputs on input A rows recomputed from the changed rows
    (protocol injection.adbench.recomputeInputA)."""
    cell_input = events["input"].iloc[0] if "input" in events and len(events) else None
    if kind in injection.CELL_ONLY_INPUTS:  # a Bx configuration scores the cells living in Bx only
        return adapter.frame == "row" and cell_input == kind
    if cell_input is None or pd.isna(cell_input):
        return True
    if operational and adapter.frame == "row" and kind == "A":
        return True
    return adapter.frame == "row" and cell_input == kind


def is_operational(protocol: Mapping, adapter: models.ModelAdapter, kind: str | None, setting: Mapping) -> bool:
    """The operating configuration M-운영 of the row frame (rqRules.models.operational.row)."""
    item = protocol.get("rqRules", {}).get("models", {}).get("operational", {}).get("row") or {}
    return bool(item and adapter.frame == "row" and adapter.name == item.get("model") and kind == item.get("input")
                and models.setting_id(setting) == item.get("setting")
                and protocol["injection"].get("adbench", {}).get("recomputeInputA", False))


EVENT_COLUMNS = ("event_id", "cell", "batch", "generator", "type", "design_type", "level", "input", "variant",
                 "generator_variant", "claim", "claim_reason", "structural", "adapter", "process", "start_bin", "end_bin",
                 "realized_multiple", "x_median", "x_median_elapsed", "target_sigma", "elapsed_mode", "magnitude", "rows",
                 "rows_in_interval", "rows_capped", "max_rows_per_event", "recomputed_input")


def event_table(events: pd.DataFrame) -> pd.DataFrame:
    """The saved per-event columns of a batch's event table; the cell's row input becomes `cell_input` (the
    configuration's input is a separate column)."""
    return events[[c for c in EVENT_COLUMNS if c in events]].rename(columns={"input": "cell_input"})


def score_batches(adapter, model, kind: str, clean: Units, clean_scores: np.ndarray, batches: Sequence[injection.Batch],
                  thresholds: Mapping[str, float], lookback: int, *, keep_ticks: bool,
                  operational: bool = False) -> tuple[dict, pd.DataFrame, pd.DataFrame]:
    """Score each batch's patch units, then per cell pool the batches. Returns (cell metrics, event table, event ticks).
    `operational`: M-운영 also scores the ADBench cells of other row inputs on recomputed input A rows (their events
    carry `recomputed_input` = 'A'; a batch without input A rows is skipped)."""
    clean_table = clean.table.assign(score=clean_scores)
    clean_by_key = clean_table.groupby(["adapter", "process"], sort=False).indices
    target = set(clean_by_key)  # patch units of keys outside the clean (target) units are not scored
    negatives = clean_scores[~clean.table["injected"].to_numpy() & ~clean.table["excluded"].to_numpy()]
    by_cell: dict[str, dict] = {}
    event_frames, tick_frames = [], []
    for batch in batches:
        if not len(batch.events) or not scores_cell(batch.events, adapter, kind, operational=operational):
            continue
        cell_input = batch.events["input"].iloc[0] if "input" in batch.events else None
        recomputed = bool(operational and cell_input is not None and not pd.isna(cell_input) and cell_input != kind)
        if recomputed and kind not in batch.rows:
            continue  # an older cache without recomputed input A rows
        units = batch_units(batch, adapter, kind)
        keys = set(zip(batch.events["adapter"], batch.events["process"]))
        rows = [clean_by_key[k] for k in keys if k in clean_by_key]
        subset = clean_table.iloc[np.sort(np.concatenate(rows))] if rows else clean_table.iloc[0:0]
        kept = subset[~_removed_mask(subset, batch, adapter, kind)]
        if units is not None:
            inside = np.fromiter(((a, p) in target for a, p in zip(units.table["adapter"], units.table["process"])), bool,
                                 len(units.table))
            if not inside.all():
                units = Units(units.table[inside].reset_index(drop=True), units.X[inside],
                              units.meta[inside].reset_index(drop=True), units.extra)
        if units is not None and len(units.X):
            patch = units.table.assign(score=score_units(adapter, model, units))
            combined = pd.concat([kept, patch], ignore_index=True)
            positives = patch.loc[patch["injected"] & ~patch["excluded"], "score"].to_numpy(dtype="float64")
        else:
            combined, positives = kept, np.zeros(0)
        ticks = event_ticks(batch.events, combined, lookback)
        entry = by_cell.setdefault(batch.cell, {"events": [], "ticks": [], "positives": []})
        entry["events"].append(batch.events.assign(recomputed_input=kind) if recomputed else batch.events)
        entry["ticks"].append(ticks)
        entry["positives"].append(positives)
    cells = {}
    for cell, entry in by_cell.items():
        events = pd.concat(entry["events"], ignore_index=True)
        ticks = pd.concat(entry["ticks"], ignore_index=True)
        cells[cell] = _cell_metrics(events, ticks, np.concatenate(entry["positives"]), negatives, thresholds)
        if "recomputed_input" in events and events["recomputed_input"].notna().any():
            cells[cell]["recomputedInput"] = kind  # M-운영 on recomputed input A: kept out of PR-AUC means (aggregate)
        detections = {name: detect(events, ticks, value)["detected"].to_numpy() for name, value in thresholds.items()}
        table = event_table(events)
        for name, values in detections.items():
            table[f"detected_{name}"] = values
        event_frames.append(table)
        if keep_ticks:
            tick_frames.append(ticks)
    events_out = pd.concat(event_frames, ignore_index=True) if event_frames else pd.DataFrame()
    tick_table = pd.concat(tick_frames, ignore_index=True) if tick_frames else pd.DataFrame()
    return cells, events_out, tick_table


# ---------------------------------------------------------------- one configuration

@dataclass(frozen=True)
class Config:
    bundle: str
    plan: str
    frame: str
    input: str  # 'A' | 'B' for rows, 'W' for windows
    model: str
    setting: str
    seed: int

    @property
    def id(self) -> str:
        return f"{self.frame}__{self.input}__{self.model}__{self.setting}__s{self.seed}"


def threshold_diagnosis(units: pd.DataFrame, entry: Mapping) -> dict:
    """Why a budget threshold is where it is. Equal scores are one level (all alert or none), so when the highest level
    alone already breaks the budget or the 1% cap, no threshold inside the budget exists: `noUsableThreshold` = True and
    nothing alerts. `topTieShare` = share of the normal (key, tick) units on the highest score; `stoppedByCause`:
    `tie_at_top` (no usable threshold because of a tie at the top) | `episodes` | `share` | `none`."""
    normal = units[~units["injected"].astype(bool).to_numpy() & ~units["excluded"].astype(bool).to_numpy()]
    scores = normal.groupby(["adapter", "process", "tick"], sort=False)["score"].max().to_numpy(dtype="float64")
    if not len(scores):
        return {"noUsableThreshold": True, "topTieShare": None, "stoppedByCause": "no_units"}
    top = float(scores.max())
    tie = int((scores >= top).sum())
    usable = bool(entry["threshold"] <= top)
    cause = entry["stoppedBy"] if usable or tie == 1 else "tie_at_top"
    return {"noUsableThreshold": not usable, "topTieShare": round(tie / len(scores), 6), "stoppedByCause": cause}


def relevant_cells(cells: Sequence[str], adapter: models.ModelAdapter, kind: str | None, *,
                   operational: bool = False) -> list[str]:
    """Cell ids a configuration would score (`scores_cell` by id): ADBench cells only for the row input they live in
    (M-운영: every ADBench cell, on recomputed input A)."""
    out = []
    for cell in cells:
        parts = cell.split("/")
        if kind in injection.CELL_ONLY_INPUTS and not (len(parts) > 3 and parts[3] == kind):
            continue
        if parts[0] == "adbench" and not (adapter.frame == "row" and len(parts) > 3
                                          and (parts[3] == kind or (operational and kind == "A"))):
            continue
        out.append(cell)
    return sorted(out)


def threshold_names(protocol: Mapping) -> dict:
    return {f"budget{int(v)}": v for v in protocol["scoring"]["thresholdBudgetsPerDay"]}


def in_midnight_guard(ticks, guard: int) -> np.ndarray:
    """Ticks inside the first `guard` minutes after midnight KST (protocol injection.midnightGuardMinutes): the tick's
    own minute of the day (the minute the decision is made at)."""
    from . import events as event_rules

    ticks = np.asarray(ticks, dtype=np.int64)
    if guard <= 0 or not len(ticks):
        return np.zeros(len(ticks), dtype=bool)
    return event_rules.minute_of_day_kst(ticks) < guard


def midnight_values(protocol: Mapping, tune_units: pd.DataFrame, eval_units: pd.DataFrame, thresholds: Mapping[str, float],
                    eval_events: pd.DataFrame, eval_ticks: pd.DataFrame, *, tune_days: float, eval_days: float,
                    eval_scored_days: float, tune_events: pd.DataFrame | None = None,
                    tune_ticks: pd.DataFrame | None = None) -> tuple[dict, pd.DataFrame] | tuple[dict, pd.DataFrame, pd.DataFrame]:
    """The three midnight values (protocol scoring.midnight):
    ① `current`: the tuning thresholds as fitted (every tick) — the main results' own values
    ② `guardDrop`: the same thresholds, alerts at guard ticks removed (non-injected episodes and event detection)
    ③ `guardRefit` (main value): thresholds fitted again on the TUNING clean units without the guard ticks (they leave
       the budget walk like excluded units), applied with the guard ticks removed. An event's label ticks
       [start + 1, end + W] that fall in the guard (an event ending in the last W minutes before midnight) are not
       scored; the event is judged on its other label ticks (events are never placed in the guard, so every event keeps
       at least one). Nothing here reads evaluation values to set a threshold.
    `tune_days` = the tuning segment's scored days (scoring.alertsPerDay: the budget is per real scored day).
    Returns (summary, eval_events with detected_guardDrop<b> / detected_guardRefit<b> columns); with `tune_events`
    also the tuning events with the same columns (setting choice and the RQ2 split at the frame's main threshold)."""
    scoring = protocol["scoring"]
    guard = int(protocol["injection"].get("midnightGuardMinutes", 0))
    names = threshold_names(protocol)
    tune_guard = in_midnight_guard(tune_units["tick"], guard)
    exclude = tune_units["excluded"].to_numpy(dtype=bool) | tune_guard
    refit = metrics.thresholds_for_budgets(tune_units, list(names.values()), tune_days,
                                           max_alert_share=scoring["budgetRule"]["maxAlertShare"],
                                           gap_minutes=scoring["groupingGapMinutes"], exclude=exclude)
    eval_guard = in_midnight_guard(eval_units["tick"], guard)
    eval_exclude = eval_units["excluded"].to_numpy(dtype=bool)
    out = {"guardMinutes": guard, "tuneGuardUnits": int(tune_guard.sum()), "evalGuardUnits": int(eval_guard.sum()),
           "budgets": {}}
    events_out = eval_events.copy()
    ticks_kept = eval_ticks[~in_midnight_guard(eval_ticks["tick"], guard)] if len(eval_ticks) else eval_ticks
    tune_out = tune_events.copy() if tune_events is not None else None
    tune_kept = (tune_ticks[~in_midnight_guard(tune_ticks["tick"], guard)]
                 if tune_ticks is not None and len(tune_ticks) else tune_ticks)
    refit_units = tune_units[~tune_guard]
    for name, value in names.items():
        current = thresholds[name]
        refit_value = refit[value]["threshold"]
        entry = {}
        for label, threshold, drop in (("current", current, False), ("guardDrop", current, True),
                                       ("guardRefit", refit_value, True)):
            mask = eval_exclude | eval_guard if drop else eval_exclude
            episodes = metrics.count_non_injected_episodes(eval_units, threshold, exclude=mask)
            entry[label] = {"threshold": threshold, "episodes": episodes,
                            "episodesPerDay": episodes / eval_days if eval_days else None,
                            "episodesPerScoredDay": episodes / eval_scored_days if eval_scored_days else None}
        # `episodes` stays the evaluation count (the tuning walk's own count is `tuneEpisodes`)
        entry["guardRefit"].update({k: refit[value][k] for k in ("stoppedBy", "budget", "excludedUnits")
                                    if k in refit[value]} | {"tuneEpisodes": refit[value].get("episodes")}
                                   | threshold_diagnosis(refit_units, refit[value]))
        for table, kept in ((events_out, ticks_kept), (tune_out, tune_kept)):
            if table is None or not len(table) or "start_bin" not in table:
                continue
            for label, threshold in (("guardDrop", current), ("guardRefit", refit_value)):
                found = detect(table, kept, threshold) if kept is not None and len(kept) else None
                table[f"detected_{label}{int(value)}"] = (found["detected"].to_numpy() if found is not None
                                                          else np.zeros(len(table), dtype=bool))
        out["budgets"][name] = entry
    if tune_out is not None:
        return out, events_out, tune_out
    return out, events_out


def run_config(config: Config, adapter: models.ModelAdapter, setting: Mapping, source: UnitSource,
               batches: Mapping[str, Sequence[injection.Batch]], protocol: Mapping, out_dir: Path, *, threads: int,
               prov: Mapping, settings: Mapping | None = None, failed_cells: Sequence[str] = (),
               missing_cells: Sequence[str] = ()) -> dict:
    base = source.base
    scoring = protocol["scoring"]
    kind = config.input if adapter.frame == "row" else None
    operational = is_operational(protocol, adapter, kind, setting)
    # scoring.alertsPerDay: budgets and alerts per day are per real scored day (Base.scored_days); calendar days kept
    # next to them as the earlier value
    tune_scored = base.scored_days("tune") or float(base.days("tune"))
    eval_scored = base.scored_days("eval") or float(base.days("eval"))
    started = time.perf_counter()
    timing = {}
    with PeakMemory() as memory:
        train = train_inputs(source, adapter, kind, config.seed)
        model = adapter.fit(train, setting, config.seed, threads)
        timing["fitSec"] = round(time.perf_counter() - started, 2)
        timing["trainUnits"] = int(len(train.X))
        clean = {segment: (source.row(segment, kind) if adapter.frame == "row"
                           else source.window(segment, adapter.input == "sequence")) for segment in ("tune", "eval")}
        point = time.perf_counter()
        scores = {segment: score_units(adapter, model, units) for segment, units in clean.items()}
        timing["scoreCleanSec"] = round(time.perf_counter() - point, 2)
        timing["scoreCleanUnits"] = int(sum(len(u.X) for u in clean.values()))
        # thresholds: TUNING segment only
        tune_units = clean["tune"].table.assign(score=scores["tune"])
        budgets = metrics.thresholds_for_budgets(tune_units, list(threshold_names(protocol).values()), tune_scored,
                                                 max_alert_share=scoring["budgetRule"]["maxAlertShare"],
                                                 gap_minutes=scoring["groupingGapMinutes"])
        for value in budgets:
            budgets[value].update(threshold_diagnosis(tune_units, budgets[value]))
        normal = ~tune_units["injected"].to_numpy() & ~tune_units["excluded"].to_numpy()
        thresholds = {name: budgets[value]["threshold"] for name, value in threshold_names(protocol).items()}
        thresholds["rate1pct"] = metrics.threshold_at_rate(scores["tune"][normal], scoring["alertRate"])
        # evaluation clean units: observed non-injected alerts at the fixed thresholds
        eval_units = clean["eval"].table.assign(score=scores["eval"])
        excluded = eval_units["excluded"].to_numpy(dtype=bool)
        observed = {}
        scored_days = eval_scored
        for name, threshold in thresholds.items():
            alerting = metrics.at_or_above(eval_units["score"].to_numpy(), threshold)
            episodes = metrics.count_non_injected_episodes(eval_units, threshold)
            observed[name] = {"threshold": threshold,
                              # calendar days (earlier value) and real scored time (main): see Base.scored_days
                              "episodesPerDay": episodes / base.days("eval"),
                              "episodesPerScoredDay": episodes / scored_days if scored_days else None,
                              "alertShareNonInjected": float(alerting[~excluded].mean()) if (~excluded).any() else None,
                              **metrics.excluded_alerts(eval_units, threshold)}
        # reference only (rqRules.evalBudget): thresholds re-fitted on the EVALUATION clean units to the same daily
        # budgets; they use evaluation information, so they are never the main value
        calibrated = metrics.thresholds_for_budgets(eval_units, list(threshold_names(protocol).values()), eval_scored,
                                                    max_alert_share=scoring["budgetRule"]["maxAlertShare"],
                                                    gap_minutes=scoring["groupingGapMinutes"])
        for value in calibrated:
            calibrated[value].update(threshold_diagnosis(eval_units, calibrated[value]))
        eval_thresholds = {**thresholds, **{f"eval{name[0].upper()}{name[1:]}": calibrated[value]["threshold"]
                                            for name, value in threshold_names(protocol).items()}}
        point = time.perf_counter()
        tune_cells, tune_events, tune_ticks = score_batches(adapter, model, kind, clean["tune"], scores["tune"],
                                                            batches.get("tune", []), thresholds, base.lookback, keep_ticks=True,
                                                            operational=operational)
        eval_cells, eval_events, eval_ticks = score_batches(adapter, model, kind, clean["eval"], scores["eval"],
                                                            batches.get("eval", []), eval_thresholds, base.lookback,
                                                            keep_ticks=True, operational=operational)
        timing["scoreBatchesSec"] = round(time.perf_counter() - point, 2)
        midnight, eval_events, tune_events = midnight_values(
            protocol, tune_units, eval_units, thresholds, eval_events, eval_ticks, tune_days=tune_scored,
            eval_days=base.days("eval"), eval_scored_days=scored_days, tune_events=tune_events, tune_ticks=tune_ticks)
        speed = protocol.get("rqRules", {}).get("speed", {})
        timing["perBatch1000"] = batch_speed(adapter, model, clean["eval"], config.seed, size=speed.get("batchSize", 1000),
                                             repeats=speed.get("batches", 30))
    timing["totalSec"] = round(time.perf_counter() - started, 2)
    result = {"config": {**config.__dict__, "id": config.id, "settingValues": dict(setting), "library": adapter.library,
                         "baseline": adapter.baseline, "seeded": adapter.seeded, "trainCap": adapter.train_cap},
              "thresholds": {"segment": "tune", "budgets": {name: budgets[value] for name, value in threshold_names(protocol).items()},
                             "rate1pct": thresholds["rate1pct"], "tuneDays": base.days("tune"),
                             "budgetDays": tune_scored, "budgetDaysBasis": "tuning scored days (scoring.alertsPerDay)",
                             "evalCalibrated": {"note": "reference only: fitted on evaluation clean units (evaluation "
                                                        "information), detected_evalBudget<n> columns",
                                                "evalDays": base.days("eval"), "budgetDays": eval_scored,
                                                "budgets": {name: calibrated[value] for name, value in
                                                            threshold_names(protocol).items()}}},
              "midnight": midnight,
              "days": {"tune": base.days("tune"), "eval": base.days("eval"), "tuneScored": base.scored_days("tune"),
                       "evalScored": scored_days,
                       "note": "budgets and alerts per day are per real scored day (scoring.alertsPerDay: wall-clock "
                               "minutes with an evaluable tick / 1440); the calendar value (episodesPerDay) is kept "
                               "next to it for reference"},
              "dataInfo": {"transactionFailure": base.info.get("transactionFailure")},
              "operational": {"isOperational": operational,
                              "adbenchCells": "scored on input A recomputed from the changed rows (입력 A로 다시 계산)"
                              if operational else None},
              "evalClean": {"units": int(len(eval_units)), "excludedUnits": int(excluded.sum()),
                            "prAucNote": "no labels on clean units", "observed": observed,
                            "unitChecksum": {segment: unit_checksum(units.table) for segment, units in clean.items()}},
              "cleanUnits": {segment: {"window": base.evaluable_info(segment),
                                       **({"row": source.row_info(segment, kind)} if adapter.frame == "row" else {})}
                             for segment in ("tune", "eval")},
              "trainScope": adapter.train_scope if adapter.frame == "window" else "all_rows",
              "missingCells": relevant_cells(failed_cells, adapter, kind, operational=operational),
              "missingCellsFinal": relevant_cells(missing_cells, adapter, kind, operational=operational),
              "belowMinEvents": sorted(cell for cell, entry in eval_cells.items()
                                       if entry["events"] < protocol["injection"]["minEventsPerCell"]),
              "tune": tune_cells, "eval": eval_cells, "timing": timing, "memory": memory.report(), "provenance": dict(prov),
              "threads": threads, "runSettings": dict(settings or {}),
              # a cell whose batches failed is missing: the result is not final, the next run retries the batches and
              # scores this configuration again
              "status": "incomplete" if relevant_cells(failed_cells, adapter, kind, operational=operational) else "ok"}
    out_dir.mkdir(parents=True, exist_ok=True)
    stem = out_dir / config.id
    if len(eval_events):
        eval_events.to_parquet(stem.with_suffix(".eval_events.parquet"), index=False)
    if len(tune_events):
        tune_events.to_parquet(stem.with_suffix(".tune_events.parquet"), index=False)
    if len(eval_ticks):
        eval_ticks.to_parquet(stem.with_suffix(".eval_ticks.parquet"), index=False)
    if len(tune_ticks):  # tuning event ticks: setting choice, RQ2 split and RQ5 can be recomputed under other rules
        tune_ticks.to_parquet(stem.with_suffix(".tune_ticks.parquet"), index=False)
    # clean unit scores (float32, unit order = `UnitSource`, checked by `unitChecksum`): thresholds can be re-fitted later
    np.savez(stem.with_suffix(".clean_scores.npz"), tune=scores["tune"].astype(np.float32),
             eval=scores["eval"].astype(np.float32))
    stem.with_suffix(".json").write_text(json.dumps(result, ensure_ascii=False, indent=1, default=injection._json_default),
                                         encoding="utf-8")
    failed = out_dir / f"{config.id}.failed.json"
    if failed.exists():  # an earlier failed try of this configuration
        failed.unlink()
    return result


# ---------------------------------------------------------------- bundles

def configs_for(bundle: str, plan: str, adapters: Sequence[models.ModelAdapter], inputs: Sequence[str],
                seeds: Sequence[int]) -> list[tuple[Config, models.ModelAdapter, Mapping]]:
    out = []
    for adapter in adapters:
        frames_inputs = inputs if adapter.frame == "row" else ["W"]
        for kind in frames_inputs:
            for setting in adapter.settings:
                for seed in seeds:  # every model runs every seed: the seed also moves the injected events
                    out.append((Config(bundle, plan, adapter.frame, kind, adapter.name, models.setting_id(setting), int(seed)),
                                adapter, setting))
    return out


def run_settings(protocol_sha: str, plan: str, inputs: Sequence[str], cells: Sequence[injection.Cell],
                 generators: Sequence[str] | None, keys_limit: int | None, gen_python: Path | None, *,
                 split: Mapping | None = None, process: Path | None = None, transactions: Path | None = None) -> dict:
    """What the injection batches and the results depend on besides the seed. A cache or a result made with other
    settings is not reused: the run stops (`SettingsMismatch`) instead of mixing them. The protocol hash leaves out
    `rqRules` (aggregation only) but covers the target-key rule, elapsed difficulty mode and injection rules."""
    return {"protocolSha256": protocol_sha, "plan": plan, "splitSha256": split_sha(split) if split is not None else None,
            "dataSha256": data_sha(process), "inputs": sorted(inputs), "cells": sorted(c.id for c in cells),
            "skippedCells": sorted(injection.skipped_cells(inputs)),
            "generators": sorted(generators) if generators else None, "keysLimit": keys_limit,
            "targetKeys": {"minExpectedArrivalsW": dataset.MIN_EXPECTED_ARRIVALS_W, "rowsInSegment": True},
            "genPython": gen_python is not None,
            # the transaction-failure exclusion changes which units are scored (and the injection batches' exclusions)
            "transactionFailureExclusion": data_sha(transactions) if transactions is not None else None}


class SettingsMismatch(RuntimeError):
    pass


def ensure_injections(base: dataset.Base, protocol: Mapping, plan: str, seeds: Sequence[int], gen_python: Path | None,
                      cells: Sequence[injection.Cell], inputs: Sequence[str], cache: Path, log=print,
                      settings: Mapping | None = None) -> dict:
    """Build (or reuse) every batch for (plan, seed, segment); returns {seed: {segment: [Batch]}}. Per seed, cells short
    of events with a failed batch that will be tried again are in `ensure_injections.failed` (results scored now are
    'incomplete'); cells whose failed batches used every attempt are in `ensure_injections.missing` (final gap: the
    results are final and list them in missingCellsFinal). A filled cell is in neither, whatever failed."""
    out = {}
    ensure_injections.failed, ensure_injections.missing = {}, {}
    p02_fit = None
    if settings is None:
        settings = run_settings(provenance_sha(), plan, inputs, cells, None, None, gen_python)
    for seed in seeds:
        out[seed] = {}
        for segment in ("tune", "eval"):
            context = injection.BuildContext(base, protocol, cache / plan / f"s{seed}" / segment, gen_python, int(seed),
                                             segment, inputs, p02_fit,
                                             settings={**settings, "seed": int(seed), "segment": segment})
            manifest = injection.build(context, cells, log=log)
            states = manifest.get("cells", {})
            ensure_injections.failed.setdefault(seed, set()).update(c for c, v in states.items() if v["state"] == "retry")
            ensure_injections.missing.setdefault(seed, set()).update(c for c, v in states.items() if v["state"] == "missing")
            p02_fit = context.p02_fit
            out[seed][segment] = injection.load_batches(context.out)
    return out


def main(argv: Sequence[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--bundle", choices=("row", "window", "cross", "rq2", "external", "rq34", "speed-row",
                                             "speed-window", "validity", "fixed-rules", "rule-thresholds", "aggregate"),
                        required=True)
    parser.add_argument("--plan", default="main", help="split plan name in --splits (main | later)")
    parser.add_argument("--process", type=Path)
    parser.add_argument("--splits", type=Path)
    parser.add_argument("--gen-python", type=Path, help="generation-env python (Numalogic, ADBench dependency)")
    parser.add_argument("--seeds", type=int, nargs="*")
    parser.add_argument("--models", nargs="*")
    parser.add_argument("--inputs", nargs="*", default=list(DEFAULT_INPUTS),
                        help="row inputs (default A B Bx: Bx configurations score the Feature Mismatch main cell only)")
    parser.add_argument("--transactions", type=Path, help="TRANSACTION.csv: the transaction-failure hard rule (fixed-rule "
                                                          "baseline and the real-failure exclusion); response codes are "
                                                          "read, never written")
    parser.add_argument("--allow-no-transactions", action="store_true",
                        help="quick checks only: run without the transaction-failure rule (recorded in the results)")
    parser.add_argument("--validity", type=Path, help="aggregate: runs folder holding validity/<plan>/... (default --runs)")
    parser.add_argument("--allow-unverified-validity", action="store_true",
                        help="aggregate: no validity results -> use every claim cell, marked 'unverified' (타당성 미확인)")
    parser.add_argument("--allow-old-results", action="store_true",
                        help="aggregate: read results without ③ (window main threshold -> budget24) or without "
                             "scored-day alerts (-> calendar days); the fallen-back counts go to final.json and the "
                             "summary. Without it such results stop the report")
    parser.add_argument("--external-dirs", type=Path, nargs="*",
                        help="rq34: saved external result folders to read together (default <runs>/external)")
    parser.add_argument("--generators", nargs="*", help="injection generators to build (default: all)")
    parser.add_argument("--threads", type=int, default=4)
    parser.add_argument("--keys-limit", type=int, help="quick checks: keep the N busiest evaluation keys")
    parser.add_argument("--runs", type=Path, default=RUNS)
    parser.add_argument("--cache", type=Path, default=CACHE)
    parser.add_argument("--dry-run", action="store_true", help="list configurations and exit")
    parser.add_argument("--inject-only", action="store_true", help="build the injection batches of the seeds and exit")
    parser.add_argument("--flowbench", type=Path, help="external: FlowBench Hugging Face parquet folder (<workflow>/<split>-*.parquet)")
    parser.add_argument("--iot-sfc", type=Path, help="external: folder written by `external.iot_sfc reduce` (needs --datasets iot_sfc)")
    parser.add_argument("--datasets", nargs="*", default=["flowbench"],
                        help="external: datasets to run (default flowbench only; IoT-SFC / RCAEval RE2 only when asked: "
                             "iot_sfc, rcaeval_re2)")
    parser.add_argument("--earlier-rq34", type=Path, dest="earlier_rq34",
                        help="rq34: the earlier rq34.json; RE2's RQ3 verdict is read from it (summary-only source)")
    parser.add_argument("--re2", type=Path, help="external / rq34: RCAEval RE2 folder written by `external.rcaeval_re2 "
                                                 "fetch` (external needs --datasets rcaeval_re2)")
    parser.add_argument("--re2-faults", nargs="*", help="external: RCAEval RE2 fault kinds to run (default: all six)")
    parser.add_argument("--iot-splits", type=Path, help="external: explicit IoT-SFC split file {train, tune, eval: [days]}")
    parser.add_argument("--workflows", nargs="*", help="external: FlowBench workflows to run (default: all configured)")
    parser.add_argument("--frames", nargs="*", default=["row", "window"], help="external: frames to run")
    parser.add_argument("--train-scopes", nargs="*", default=["normal_only", "unlabeled_all"],
                        help="external: training scopes (normal_only = main, unlabeled_all = sensitivity)")
    parser.add_argument("--burst", type=Path, help="rq34 / validity: customer burst sample (.npz from `external.rq34 customer-burst`)")
    parser.add_argument("--observed-case", type=Path, action="append", default=[],
                        help="validity: an extra observed customer case for G6 (.npz from `external.rq34 customer-burst` "
                             "with --label / --cause / --shape / --compare-type), repeatable; report only")
    parser.add_argument("--segment", choices=("tune", "eval"), default="tune",
                        help="validity: tune = every check; eval = G2 / G3 / G7 decide the cell status, AB / GR feed the evaluation sub-type table only")
    parser.add_argument("--attempt", type=int, default=1, help="validity: 1 = first run, at most 3 (recorded)")
    parser.add_argument("--roles", nargs="*", help="validity: cell roles to build and check (default protocol "
                                                   "validity.rolesChecked)")
    parser.add_argument("--cells", nargs="*", help="keep only cells whose id matches one of these regular expressions "
                                                   "(re.search on the cell id, e.g. 'gutentag/' or "
                                                   "'numalogic/feature_mismatch_window'); default: every cell")
    args = parser.parse_args(argv)
    protocol = _paths.load_protocol()
    out = args.runs / args.bundle / args.plan
    if args.bundle == "external":
        from .external import run as external_run

        try:
            summary = external_run.run_external(runs=args.runs, flowbench_dir=args.flowbench, iot_dir=args.iot_sfc,
                                                iot_splits=args.iot_splits, model_names=args.models, seeds=args.seeds,
                                                threads=args.threads, workflows=args.workflows, frames=args.frames,
                                                train_scopes=args.train_scopes, datasets=args.datasets,
                                                dry_run=args.dry_run, re2_dir=args.re2, re2_faults=args.re2_faults)
        except (SettingsMismatch, external_run.ExternalArgumentError) as error:  # own errors only; others keep the traceback
            parser.exit(2, f"{error}\n")
        print(json.dumps({k: summary.get(k) for k in ("status", "failed", "reason", "statusFile")} |
                         {"sets": len(summary.get("sets", []))}))
        return
    if args.bundle == "rq34":
        from .external import run as external_run

        report = external_run.rq34_report(runs=args.runs, plan=args.plan, cache=args.cache, flowbench_dir=args.flowbench,
                                          iot_dir=args.iot_sfc, iot_splits=args.iot_splits, burst=args.burst,
                                          seeds=args.seeds, process=args.process, splits=args.splits, re2_dir=args.re2,
                                          external_dirs=args.external_dirs, earlier_rq34=args.earlier_rq34)
        target = args.runs / "report" / args.plan / "rq34.json"
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(report, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
        print(json.dumps({"report": str(target), **external_run.rq34_summary(report)}, ensure_ascii=False, default=str))
        return
    if args.bundle == "aggregate":
        from . import aggregate

        try:
            report = aggregate.final_report(args.runs, args.plan, validity_runs=args.validity or args.runs,
                                            allow_unverified=args.allow_unverified_validity,
                                            allow_old_results=args.allow_old_results)
        except aggregate.AggregateError as error:
            parser.exit(2, f"{error}\n")
        target = args.runs / "report" / args.plan / "final.json"
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(report, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
        print(json.dumps({"report": str(target), **aggregate.final_summary(report)}, ensure_ascii=False, default=str))
        return
    if args.bundle in ("cross", "rq2"):
        from . import aggregate

        report = aggregate.bundle_report(args.bundle, args.runs, args.plan, args.cache)
        target = args.runs / "report" / args.plan / f"{args.bundle}.json"  # the full report; the terminal gets a summary
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(report, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
        print(json.dumps({"report": str(target), **aggregate.report_summary(report)}, ensure_ascii=False, default=str))
        return
    if args.bundle == "validity":
        try:
            summary = run_validity(args, protocol)
        except (SettingsMismatch, ValueError) as error:
            parser.exit(2, f"{error}\n")
        print(json.dumps(summary, ensure_ascii=False, default=str))
        return
    if args.bundle == "fixed-rules":
        try:
            summary = run_fixed_rules(args, protocol)
        except (SettingsMismatch, ValueError) as error:
            parser.exit(2, f"{error}\n")
        print(json.dumps(summary, ensure_ascii=False, default=str))
        return
    if args.bundle == "rule-thresholds":
        from . import rule_thresholds

        try:
            summary = rule_thresholds.run_rule_thresholds(args, protocol)
        except (SettingsMismatch, ValueError) as error:
            parser.exit(2, f"{error}\n")
        print(json.dumps(summary, ensure_ascii=False, default=str))
        return
    if args.bundle.startswith("speed-"):
        frame = args.bundle.removeprefix("speed-")
        seeds = args.seeds or protocol["seeds"][:1]
        adapters = [a for a in models.REGISTRY.values() if a.frame == frame and (not args.models or a.name in args.models)]
        split = json.loads(args.splits.read_text(encoding="utf-8"))["plans"][args.plan]
        base = dataset.load(args.process, split, args.plan, lookback=protocol["windowFrame"]["lookbackMinutes"],
                            inputs=args.inputs)
        speed_only(base, protocol, configs_for(frame, args.plan, adapters, args.inputs, seeds),
                   args.runs / "speed" / args.plan, threads=args.threads)
        return
    seeds = args.seeds or protocol["seeds"]
    adapters = [a for a in models.REGISTRY.values() if a.frame == args.bundle and (not args.models or a.name in args.models)]
    configs = configs_for(args.bundle, args.plan, adapters, args.inputs, seeds)
    cells = filter_cells(injection.default_cells(protocol, inputs=args.inputs, include=args.generators), args.cells)
    needs_gen = [c.id for c in cells if c.generator == "numalogic" or c.type == "adbench_dependency"]
    if args.gen_python is None and needs_gen:
        parser.error("--gen-python is required for Numalogic / ADBench dependency cells (or leave them out with "
                     "--generators): " + ", ".join(needs_gen[:4]) + ("..." if len(needs_gen) > 4 else ""))
    split = json.loads(args.splits.read_text(encoding="utf-8"))["plans"][args.plan] if args.splits else None
    if args.transactions is None and not args.allow_no_transactions:
        parser.error("--transactions is required (transaction-failure exclusion); --allow-no-transactions for quick checks")
    settings = run_settings(provenance_sha(), args.plan, args.inputs, cells, args.generators, args.keys_limit,
                            args.gen_python, split=split, process=args.process, transactions=args.transactions)
    try:
        pending = [c for c in configs if not _done(out / f"{c[0].id}.json", settings)]
    except SettingsMismatch as error:
        parser.exit(2, f"{error}\n")
    print(json.dumps({"configs": len(configs), "pending": len(pending), "out": str(out)}))
    if args.dry_run:
        for config, _, _ in pending:
            print(config.id)
        return
    if not pending and not args.inject_only:
        return
    keys = _busiest_keys(args.process, split, args.keys_limit) if args.keys_limit else None
    failed_tx, tx_counts = transaction_failures(args.transactions, split)
    base = dataset.load(args.process, split, args.plan, lookback=protocol["windowFrame"]["lookbackMinutes"],
                        inputs=args.inputs, keys=keys, tx_failed=failed_tx)
    try:
        check_transactions(base, tx_counts)
    except ValueError as error:
        parser.exit(2, f"{error}\n")
    print(json.dumps({"base": {k: v for k, v in base.info.items() if k != "evaluable"}, "timing": base.timing,
                      "transactions": tx_counts}, default=str))
    try:
        by_seed = ensure_injections(base, protocol, args.plan, sorted(set(seeds) if args.inject_only else
                                                                      {c[0].seed for c in pending}), args.gen_python,
                                    cells, args.inputs, args.cache, settings=settings)
    except RuntimeError as error:
        if "injection_cache_settings_differ" in str(error):
            parser.exit(2, f"{error}\n")
        raise
    if args.inject_only:
        print(json.dumps({"injected": {s: {"retry": sorted(ensure_injections.failed.get(s, ())),
                                           "missing": sorted(ensure_injections.missing.get(s, ()))} for s in by_seed}}))
        return
    source = UnitSource(base)
    prov = provenance()
    write_unit_ids(source, args.bundle, args.inputs, out / "_units")
    for config, adapter, setting in pending:
        try:
            result = run_config(config, adapter, setting, source, by_seed[config.seed], protocol, out, threads=args.threads,
                                prov=prov, settings=settings,
                                failed_cells=sorted(ensure_injections.failed.get(config.seed, ())),
                                missing_cells=sorted(ensure_injections.missing.get(config.seed, ())))
            print(json.dumps({"config": config.id, "timing": result["timing"], "memory": result["memory"]}))
        except Exception as error:  # recorded, the next configuration goes on
            (out / f"{config.id}.failed.json").write_text(json.dumps({"config": config.id, "error": repr(error)[:2000]}),
                                                          encoding="utf-8")
            print(json.dumps({"config": config.id, "error": repr(error)[:300]}))


DEFAULT_INPUTS = ("A", "B", "Bx")


def filter_cells(cells: Sequence[injection.Cell], patterns: Sequence[str] | None) -> list[injection.Cell]:
    """`--cells`: the cells whose id matches any pattern (re.search); None or empty keeps every cell. A pattern that
    matches nothing is an error (a typo would otherwise run an empty set)."""
    import re

    if not patterns:
        return list(cells)
    compiled = [re.compile(p) for p in patterns]
    unused = [p.pattern for p in compiled if not any(p.search(c.id) for c in cells)]
    if unused:
        raise ValueError(f"cells_pattern_matches_nothing:{unused}")
    return [c for c in cells if any(p.search(c.id) for p in compiled)]


def transaction_failures(transactions: Path | None, split: Mapping | None) -> tuple[set | None, dict]:
    """Failed transaction IDs of the run's days by the server rule (`fixed_rules`), with counts; None when not given.
    The counts carry a private `_sample` of transaction IDs for `check_transactions` (popped there, never written)."""
    if transactions is None:
        return None, {"given": False}
    from . import fixed_rules

    days = None
    if split is not None:
        days = list(split["train"]) + list(split["tune"]) + list(split["eval"]) + dataset.context_days(split)
    failed, counts, sample = fixed_rules.read_transaction_failures(transactions, days=days)
    return failed, {"given": True, **counts, "_sample": sample}


def check_transactions(base: dataset.Base, counts: dict) -> dict:
    """Stop (ValueError) when a given TRANSACTION file has no transaction or no ID in common with the PROCESS rows."""
    from . import fixed_rules

    sample = counts.pop("_sample", None)
    if not counts.get("given"):
        return counts
    counts["overlap"] = fixed_rules.check_transactions(counts, sample or [], base.frame["transactionId"].astype("object"))
    return counts


def write_unit_ids(source: UnitSource, bundle: str, inputs: Sequence[str], folder: Path) -> None:
    """Identity of the clean units, in the order of every configuration's `.clean_scores.npz` (checked by
    `unitChecksum`): row units keep uid, transaction ID, PROCESS ID, adapter, START, END and tick; window units their
    key and minute (tick). Run folders only (never in Git); written once per run folder."""
    folder.mkdir(parents=True, exist_ok=True)
    frame = source.base.frame.set_index("uid")
    for segment in ("tune", "eval"):
        if bundle == "row":
            for kind in inputs:
                path = folder / f"{segment}_row_{kind}.parquet"
                if path.exists():
                    continue
                units = source.row(segment, kind)
                ids = units.table[["uid", "adapter", "process", "tick"]].copy()
                part = frame.reindex(ids["uid"].to_numpy())
                for column, name in (("transactionId", "transactionId"), ("processId", "processId"),
                                     ("startTime", "startTime"), ("endTime", "endTime")):
                    if column in part:
                        ids[name] = part[column].astype("object").to_numpy() if column.endswith("Id") \
                            else part[column].to_numpy()
                ids.assign(checksum=unit_checksum(units.table)).to_parquet(path, index=False)
        elif bundle == "window":
            for sequence in (False, True):
                path = folder / f"{segment}_window{'_sequence' if sequence else ''}.parquet"
                if path.exists():
                    continue
                units = source.window(segment, sequence)
                # `excluded` (real-failure windows): thresholds can be re-fitted later with the same mask
                # (budget_compare)
                units.table[["adapter", "process", "tick", "excluded"]].assign(
                    checksum=unit_checksum(units.table)).to_parquet(path, index=False)


def run_fixed_rules(args, protocol: Mapping, *, log=print) -> dict:
    """`--bundle fixed-rules`: the hard-rule and rule-recommendation p95 baselines (`fixed_rules`) on the same
    injection cache as the model runs (same settings; built when absent). Per seed `runs/fixed/<plan>/s<seed>.json`
    (clean non-injected alerts, per-cell event recall; outside the budget) and `.eval_events.parquet` /
    `.tune_events.parquet` (per event detected by each rule)."""
    from . import fixed_rules

    if args.process is None or args.splits is None:
        raise ValueError("fixed-rules needs --process and --splits")
    if args.transactions is None and not args.allow_no_transactions:
        raise ValueError("fixed-rules needs --transactions (or --allow-no-transactions for quick checks)")
    seeds = args.seeds or protocol["seeds"]
    split = json.loads(args.splits.read_text(encoding="utf-8"))["plans"][args.plan]
    cells = filter_cells(injection.default_cells(protocol, inputs=args.inputs, include=args.generators), args.cells)
    needs_gen = [c.id for c in cells if c.generator == "numalogic" or c.type == "adbench_dependency"]
    if args.gen_python is None and needs_gen:
        raise ValueError("--gen-python is required for Numalogic / ADBench dependency cells (or --generators)")
    settings = run_settings(provenance_sha(), args.plan, args.inputs, cells, args.generators, args.keys_limit,
                            args.gen_python, split=split, process=args.process, transactions=args.transactions)
    keys = _busiest_keys(args.process, split, args.keys_limit) if args.keys_limit else None
    failed, tx_counts = transaction_failures(args.transactions, split)
    base = dataset.load(args.process, split, args.plan, lookback=protocol["windowFrame"]["lookbackMinutes"],
                        inputs=args.inputs, keys=keys, tx_failed=failed)
    check_transactions(base, tx_counts)
    started = time.perf_counter()
    targets = base.target_keys("tune") | base.target_keys("eval")
    # the product splits its whole training snapshot once: every training row of the loaded keys
    p95 = fixed_rules.fit_p95(base.segment_rows("train"), targets)
    clean = {segment: fixed_rules.clean_hits(base, segment, failed, p95) for segment in ("tune", "eval")}
    summaries = {segment: fixed_rules.clean_summary(base, segment, *clean[segment]) for segment in clean}
    log(json.dumps({"fixedRules": "clean scored", "seconds": round(time.perf_counter() - started, 1)}))
    by_seed = ensure_injections(base, protocol, args.plan, sorted(set(seeds)), args.gen_python, cells, args.inputs,
                                args.cache, settings=settings, log=log)
    out = args.runs / "fixed" / args.plan
    out.mkdir(parents=True, exist_ok=True)
    written = []
    for seed in sorted(set(seeds)):
        result = {"seed": int(seed), "runSettings": json.loads(json.dumps(settings, default=injection._json_default)),
                  "transactions": tx_counts, "successCodes": fixed_rules.SUCCESS_CODES_SOURCE,
                  "hardRules": list(fixed_rules.HARD_RULE_IDS), "p95": p95.info, "clean": summaries, "cells": {},
                  "note": "fixed rules alert as they are (outside the daily budget): reported apart, never ranked "
                          "against the models"}
        for segment in ("tune", "eval"):
            events, info = fixed_rules.score_batches(by_seed[seed].get(segment, []), *clean[segment], failed, p95,
                                                     base.lookback)
            result["cells"][segment] = fixed_rules.cell_summary(events)
            result.setdefault("batches", {})[segment] = info
            if len(events):
                events.to_parquet(out / f"s{seed}.{segment}_events.parquet", index=False)
        result["provenance"] = provenance()
        (out / f"s{seed}.json").write_text(json.dumps(result, ensure_ascii=False, indent=1, default=injection._json_default),
                                          encoding="utf-8")
        written.append(f"s{seed}.json")
    return {"out": str(out), "written": written, "seconds": round(time.perf_counter() - started, 1),
            "keysWithRule": p95.info.get("keysWithRule"), "transactionsGiven": tx_counts.get("given")}


VALIDITY_INPUTS = ("B", "Bx")  # the row inputs of the catalog cells (ADBench cells use B, the FM main cell Bx)


def run_validity(args, protocol: Mapping, *, log=print) -> dict:
    """`--bundle validity`: build the injection batches of one seed and segment (cache under
    `<cache>/validity/<plan>/a<attempt>/s<seed>/<segment>`) and run every check (`validity.evaluate`)."""
    from . import validity
    from .external import rq34

    if args.process is None or args.splits is None:
        raise ValueError("validity needs --process and --splits")
    if args.gen_python is None:
        raise ValueError("validity needs --gen-python (Numalogic and ADBench dependency cells)")
    if not 1 <= int(args.attempt) <= protocol["validity"]["maxAttempts"]:  # before anything is built
        raise ValueError(f"attempt_outside_1_{protocol['validity']['maxAttempts']}")
    seed = int((args.seeds or protocol["seeds"][:1])[0])
    roles = args.roles or protocol["validity"]["rolesChecked"]
    # the validity bundle also builds the 4-c cells judged by the server relation rules (never scored by value models)
    cells = filter_cells(injection.default_cells(protocol, inputs=VALIDITY_INPUTS, include=args.generators, roles=roles,
                                                 server_rule_cells=True), args.cells)
    split = json.loads(args.splits.read_text(encoding="utf-8"))["plans"][args.plan]
    keys = _busiest_keys(args.process, split, args.keys_limit) if args.keys_limit else None
    base = dataset.load(args.process, split, args.plan, lookback=protocol["windowFrame"]["lookbackMinutes"],
                        inputs=VALIDITY_INPUTS, keys=keys)
    log(json.dumps({"base": {k: v for k, v in base.info.items() if k in ("rows", "keys", "rowUnits")},
                    "timing": base.timing}, default=str))
    settings = run_settings(provenance_sha(), args.plan, VALIDITY_INPUTS, cells, args.generators, args.keys_limit,
                            args.gen_python, split=split, process=args.process)
    cache = args.cache / "validity" / args.plan / f"a{args.attempt}" / f"s{seed}" / args.segment
    # a re-run with the same attempt and settings tries the failed batches again (finished and top-up batches kept);
    # other settings are refused (`injection_cache_settings_differ` -> SettingsMismatch)
    context = injection.BuildContext(base, protocol, cache, args.gen_python, seed, args.segment, VALIDITY_INPUTS,
                                     settings={**settings, "seed": seed, "segment": args.segment,
                                               "attempt": int(args.attempt)}, retry_failed=True)
    started = time.perf_counter()
    try:
        manifest = injection.build(context, cells, log=log)
    except RuntimeError as error:
        if "injection_cache_settings_differ" in str(error):
            raise SettingsMismatch(str(error)) from error
        raise
    built = round(time.perf_counter() - started, 1)
    interfaces = None
    if args.transactions is not None and protocol["validity"].get("protocolSideEffect"):
        # protocol side effect (report only): interfaces of the training days (rules) and of this segment (judging)
        from . import protocol_effect

        interfaces = protocol_effect.read_interfaces(args.transactions, list(split["train"]) + list(split[args.segment]))
    result = validity.evaluate(base, protocol, cache, cells, segment=args.segment, seed=seed, attempt=args.attempt,
                               burst=rq34.load_burst(args.burst), plan=args.plan, log=log,
                               extra_cases=rq34.load_cases(args.observed_case), interfaces=interfaces)
    result["build"] = {"seconds": built, "cells": manifest.get("cells", {}), "keysLimit": args.keys_limit,
                       # protocol injection.failRowPlacement: keys a fail-rate cell may be placed on
                       "placement": manifest.get("placement", {})}
    result["settings"] = {k: v for k, v in settings.items() if k not in ("cells",)}
    out = args.runs / "validity" / args.plan / args.segment / f"s{seed}" / f"a{args.attempt}"
    return {**validity.write(result, out), "seconds": round(time.perf_counter() - started, 1)}


def speed_only(base: dataset.Base, protocol: Mapping, configs: Sequence, out: Path, *, threads: int) -> None:
    """Decision speed measured again alone (rqRules.speed): train each configuration's model, score batchSize clean
    evaluation units repeats times. Run it with nothing else running on the machine: scoring next to other bundles
    moves the times. `aggregate.apply_speed` uses these values instead of the ones measured inside the main runs."""
    source = UnitSource(base)
    speed = protocol["rqRules"]["speed"]
    out.mkdir(parents=True, exist_ok=True)
    for config, adapter, setting in configs:
        kind = config.input if adapter.frame == "row" else None
        model = adapter.fit(train_inputs(source, adapter, kind, config.seed), setting, config.seed, threads)
        units = source.row("eval", kind) if adapter.frame == "row" else source.window("eval", adapter.input == "sequence")
        timing = batch_speed(adapter, model, units, config.seed, size=speed["batchSize"], repeats=speed["batches"])
        record = {"config": {**config.__dict__, "id": config.id}, "perBatch1000": timing, "threads": threads}
        (out / f"{config.id}.json").write_text(json.dumps(record, indent=1), encoding="utf-8")
        print(json.dumps({"config": config.id, **timing}))


def _done(path: Path, settings: Mapping | None = None) -> bool:
    """A finished result is skipped; one made with other settings (protocol, inputs, cells, generators, key limit,
    generation env) stops the run instead of being mixed with new results."""
    if not path.exists():
        return False
    try:
        result = json.loads(path.read_text(encoding="utf-8"))
    except ValueError:
        return False
    if result.get("status") != "ok":
        return False
    if settings is not None:
        stored = result.get("runSettings")
        wanted = json.loads(json.dumps(dict(settings), default=injection._json_default))
        if stored != wanted:
            raise SettingsMismatch(f"result_settings_differ: {path.name} was made with other settings (stored {stored!r}, "
                                   f"now {wanted!r}); use another --runs folder")
    return True


def _busiest_keys(process: Path, split: Mapping, limit: int) -> list[tuple[str, str]]:
    from . import data

    frame = data.read_process(process, days=split["eval"])
    s_rows = frame[frame["status"].astype("object") == "S"]
    counts = s_rows.groupby([s_rows["adapterType"].astype("object"), s_rows["processId"].astype("object")]).size()
    return list(counts.sort_values(ascending=False).index[:limit])


if __name__ == "__main__":
    main()
