"""RQ3 (do synthetic anomalies look like real ones) and RQ4 (does the synthetic model ranking hold on external data)
from saved results — no model runs here.

RQ4 (`rqRules.rq4`): per (frame, external dataset) the points model x setting (candidates only) — synthetic side =
mean evaluation PR-AUC over the claim cells of the design types the dataset maps to (`typeMatched`), external side =
mean evaluation PR-AUC of the external runs over the (workflow, seed) runs every point shares -> `aggregate.rq4`. Main =
external runs trained on normal units (`normal_only`); next to it the label-blind runs (`unlabeled_all`) and the
synthetic side over every claim cell. Pairs in `rqRules.rq4.referenceOnly` ((row, IoT-SFC)) are shown apart and never
enter the main value. A pair without a mapping, with fewer than 3 shared points, without shared runs or with all-equal
scores is 'cannot_judge'. IoT-SFC was not run in this evaluation (the file was not received). (row, RCAEval RE2) is a
main pair like (row, FlowBench); `rqRules.rq4.groupSensitivity` repeats a pair over part of its groups (RE2: the four
fault kinds with a clear shift) as a sensitivity only (`sensitivityGroups`).

RQ3 (`rqRules.rq3`): per design type, Medium synthetic anomalies vs real anomalies, every value divided by its own key's
(or workflow's) normal median before pooling -> `aggregate.rq3_compare`. Real sources: IoT-SFC flood / DoS intervals
(count: arrivals_5; not run this time), FlowBench label 1 (delay: runtime), and the customer data's burst day (count,
cause unconfirmed — `customer-burst` step, run separately because it reads the customer PROCESS file; its keys were
chosen for a burst multiple >= 2, so it always looks like a spike: a reference source only). The answer of a type is its
primary source's verdict (`rqRules.rq3.realSources`: spike = IoT-SFC, delay = FlowBench, RCAEval RE2 span elapsed a
reference); reference sources are
compared and shown but never decide; no primary source -> 'cannot_judge' with the reference values. The synthetic
Feature Mismatch normal side = the clean row units of the event keys (needs the PROCESS and split files).

    python -m research.evaluation.model_selection.external.rq34 customer-burst --process <PROCESS.csv> \
        --splits <splits.json> --plan main --day <YYYY-MM-DD> --window <HH:MM-HH:MM> --out <burst.npz>
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Mapping, Sequence

import numpy as np
import pandas as pd

from .. import _paths, aggregate, models, windows
from . import common

_paths.ensure()
import trend_aggregation as ta  # noqa: E402

PAIRS = (("row", "flowbench"), ("row", "iot_sfc"), ("window", "iot_sfc"), ("window", "flowbench"), ("row", "rcaeval_re2"))
SPIKE_CELLS = ("sudden_spike_count", "sudden_spike_count_elapsed")
RQ3_TYPES = ("sudden_spike_count", "feature_mismatch", "gradual_drift", "zero_drop")


# ---------------------------------------------------------------- RQ4

def external_points_info(root: Path, dataset: str, frame: str, train_scope: str = common.MAIN_SCOPE,
                         groups: Sequence[str] | None = None) -> tuple[dict[str, float], dict]:
    """(model__setting -> mean evaluation PR-AUC, info) of one training scope, candidates only; `groups` keeps those
    groups only (a sensitivity on part of the groups; None = every group). Every point is averaged
    over the SAME (group, seed) runs: when the points hold different runs (a run failed or is missing), only the runs
    every point has are averaged and the left-out runs are listed per point (`missingRuns`); when no run is shared the
    points are empty (`status` 'no_common_runs' -> RQ4 cannot judge)."""
    table = common.load_results(root, dataset, frame, train_scope)
    if len(table):
        table = table[~table["baseline"] & ~table["sensitivity"] & table["prAuc"].notna()]
    if len(table) and groups is not None:
        table = table[table["group"].astype(str).isin(set(groups))]
    if not len(table):
        return {}, {"status": "no_results", "runs": 0, "missingRuns": {}}
    table = table.assign(point=table["model"] + "__" + table["setting"],
                         run=table["group"].astype(str) + "/s" + table["seed"].astype(str))
    runs = {point: set(group["run"]) for point, group in table.groupby("point", sort=True)}
    every = set().union(*runs.values())
    shared = set.intersection(*runs.values())
    missing = {point: sorted(every - own) for point, own in runs.items() if every - own}
    info = {"status": "ok" if shared else "no_common_runs", "runs": len(shared), "allRuns": len(every),
            "missingRuns": missing, "leftOutRuns": sorted(every - shared)}
    if not shared:
        return {}, info
    values = table[table["run"].isin(shared)].groupby("point")["prAuc"].mean()
    return {point: float(value) for point, value in values.items()}, info


def external_points(root: Path, dataset: str, frame: str, train_scope: str = common.MAIN_SCOPE) -> dict[str, float]:
    """model__setting -> mean evaluation PR-AUC over the shared (group, seed) runs (`external_points_info`)."""
    return external_points_info(root, dataset, frame, train_scope)[0]


def external_summary(root: Path, dataset: str, frame: str) -> list[dict]:
    """Per training scope and model / setting (baselines too): seed (and group) mean PR-AUC, main-threshold recall, F1,
    normal alert share."""
    table = common.load_results(root, dataset, frame)
    if not len(table):
        return []
    columns = ["prAuc", "unitRecall", "f1", "eventRecall", "alertShareNormal", "p95UsPerUnit"]
    keys = ["trainScope", "model", "setting", "baseline", "sensitivity"]
    table[columns] = table[columns].astype("float64")
    out = table.groupby(keys)[columns].mean().reset_index()
    out["runs"] = table.groupby(keys).size().to_numpy()
    return out.to_dict("records")


def rq4_report(results: Mapping | None, root: Path, rules: Mapping) -> dict:
    """RQ4 main (type-matched synthetic cells vs `normal_only` external runs) and, next to it, the label-blind external
    runs (`unlabeledAll`) and every claim cell on the synthetic side (`allClaimCells`). Pairs listed in
    `rqRules.rq4.referenceOnly` are computed the same way but kept out of the main value and its median
    (`referenceOnly`). External points average the same (group, seed) runs (`external_points_info`)."""
    rule = rules["rq4"]
    matched = rule["typeMatched"]
    reference_pairs = {tuple(p) for p in rule.get("referenceOnly", {}).get("pairs", [])}
    points = {"main": {}, "all": {}, "blind": {}, "reference": {}}
    notes, runs = {}, {}
    kind = {"row": rules["rowMainInput"]["input"], "window": "W"}
    for frame, dataset in PAIRS:
        name = f"{frame}/{dataset}"
        types = matched.get(dataset, {}).get(frame)
        if not types:
            notes[name] = "no_mapping"
            continue
        external, info = external_points_info(root, dataset, frame, "normal_only")
        blind, blind_info = external_points_info(root, dataset, frame, "unlabeled_all")
        runs[name] = {"normal_only": info, "unlabeled_all": blind_info}
        synthetic_typed = aggregate.synthetic_rank_points(results, frame, kind[frame], design_types=types) if results else {}
        synthetic_all = aggregate.synthetic_rank_points(results, frame, kind[frame]) if results else {}
        if (frame, dataset) in reference_pairs:
            points["reference"][(frame, dataset)] = (synthetic_typed, external)
        else:
            points["main"][(frame, dataset)] = (synthetic_typed, external)
            points["all"][(frame, dataset)] = (synthetic_all, external)
            points["blind"][(frame, dataset)] = (synthetic_typed, blind)
        if info["status"] == "no_common_runs":
            notes[name] = "no_common_runs"
        elif not external:
            notes[name] = "not_run_this_time" if dataset == "iot_sfc" else "no_external_results"
        elif not synthetic_typed:
            notes[name] = "no_synthetic_results"
    main = aggregate.rq4(points["main"], rules)
    sensitivity = aggregate.rq4(points["all"], rules)
    unlabeled = aggregate.rq4(points["blind"], rules)
    reference = aggregate.rq4(points["reference"], rules)
    for frame, dataset in PAIRS:
        if notes.get(f"{frame}/{dataset}") == "no_mapping":
            main["pairs"].append({"frame": frame, "dataset": dataset, "points": 0, "spearman": None, "kendall": None,
                                  "sameTop": None, "verdict": "cannot_judge", "reason": "no_mapping"})
    for entry in main["pairs"] + reference["pairs"]:
        name = f"{entry['frame']}/{entry['dataset']}"
        entry["reason"] = notes.get(name) or entry.get("reason")
        entry["typeMatched"] = matched.get(entry["dataset"], {}).get(entry["frame"])
        entry["externalRuns"] = (runs.get(name) or {}).get("normal_only")
    reference["text"] = rule.get("referenceOnly", {}).get("text")
    subsets = {}
    for dataset, by_frame in rule.get("groupSensitivity", {}).items():  # e.g. RE2: the fault kinds with a clear shift
        if not isinstance(by_frame, Mapping):
            continue
        for frame, wanted in by_frame.items():
            if (frame, dataset) not in PAIRS or not matched.get(dataset, {}).get(frame):
                continue
            external, info = external_points_info(root, dataset, frame, "normal_only", groups=wanted)
            synthetic_typed = aggregate.synthetic_rank_points(results, frame, kind[frame],
                                                              design_types=matched[dataset][frame]) if results else {}
            found = aggregate.rq4({(frame, dataset): (synthetic_typed, external)}, rules)
            pair = found["pairs"][0] if found["pairs"] else {}
            subsets[f"{frame}/{dataset}"] = {**pair, "groups": list(wanted), "externalRuns": info}
    return {"main": main, "sensitivityGroups": subsets, "trainScopeMain": "normal_only", "sensitivityUnlabeledAll": unlabeled,
            "sensitivityAllClaimCells": sensitivity, "referenceOnly": reference, "notes": notes,
            "external": {f"{f}/{d}": external_summary(root, d, f) for f, d in PAIRS if matched.get(d, {}).get(f)}}


def detection_pattern(results: Mapping | None, root: Path, rules: Mapping) -> list[dict]:
    """RQ3 'detection pattern' (no verdict): per (frame, dataset, model) the synthetic evaluation event recall at the
    frame's main threshold (row budget24, window ③ guardRefit24; `aggregate.cell_table`) on the type-matched cells (chosen setting) next to the external unit recall at the external main threshold (same
    setting, seed mean)."""
    if not results:
        return []
    out = []
    matched = rules["rq4"]["typeMatched"]
    chosen = aggregate.choose_settings(results)
    kind = {"row": rules["rowMainInput"]["input"], "window": "W"}
    for frame, dataset in PAIRS:
        types = matched.get(dataset, {}).get(frame)
        if not types:
            continue
        own = chosen[(chosen["frame"] == frame) & (chosen["input"] == kind[frame])]
        table = aggregate.cell_table(results, own, types=list(types), levels=[rules["rq3"]["level"]])
        external = common.load_results(root, dataset, frame, common.MAIN_SCOPE)
        for model in own["model"]:
            setting = own[own["model"] == model].iloc[0]["setting"]
            synthetic = table[table["model"] == model]["recall_mean"].mean() if len(table) else np.nan
            ext = external[(external["model"] == model) & (external["setting"] == setting)] if len(external) else external
            out.append({"frame": frame, "dataset": dataset, "model": model, "setting": setting,
                        "syntheticEventRecall": None if pd.isna(synthetic) else float(synthetic),
                        "externalUnitRecall": float(ext["unitRecall"].mean()) if len(ext) and ext["unitRecall"].notna().any() else None,
                        "externalEventRecall": float(ext["eventRecall"].mean()) if len(ext) and ext["eventRecall"].notna().any() else None})
    return out


# ---------------------------------------------------------------- RQ3 samples: synthetic side (main evaluation cache)

def _rolling5(dense_bins: np.ndarray, arrivals: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Per-minute arrivals of one key (sparse bins) -> (ticks, arrivals in [t-5, t)) for every tick of its range."""
    if not len(dense_bins):
        return np.zeros(0, dtype=np.int64), np.zeros(0)
    first, last = int(dense_bins.min()), int(dense_bins.max())
    dense = np.zeros(last - first + 1)
    dense[dense_bins - first] = arrivals
    cumulative = np.concatenate([[0.0], np.cumsum(dense)])
    ticks = np.arange(first + ta.SHORT_WINDOW_BINS, last + 2, dtype=np.int64)
    return ticks, cumulative[ticks - first] - cumulative[ticks - first - ta.SHORT_WINDOW_BINS]


def _batches(segment_dir: Path, cells: Sequence[str]) -> list[Path]:
    manifest = segment_dir / "manifest.json"
    if not manifest.exists():
        return []
    entries = json.loads(manifest.read_text(encoding="utf-8"))["batches"]
    return [segment_dir / name for name, entry in sorted(entries.items())
            if entry.get("status") == "ok" and entry.get("cell") in set(cells) and (segment_dir / name / "events.parquet").exists()]


def clean_row_loader(process: Path | None, split: Mapping, plan: str, *, lookback: int, segment: str = "eval",
                     frame: pd.DataFrame | None = None):
    """keys -> clean row sample of those keys in `segment`: the main evaluation's clean row units (`dataset.load` +
    `run_eval.UnitSource.row`, as `run_eval` builds them — S rows of the segment's target keys, real-failure windows
    excluded, nothing injected), columns adapter, process, elapsed_raw. Only the asked keys are loaded (`keys`; every
    per-key value — reference, target-key rule, failure mask — is the same as in a full load). `frame` = an already read
    PROCESS frame (tests). The caller keeps numbers only."""
    from .. import dataset, run_eval

    def load(keys) -> pd.DataFrame:
        keys = sorted(set(keys))
        if not keys:
            return pd.DataFrame(columns=["adapter", "process", "elapsed_raw"])
        base = dataset.load(process, split, plan, lookback=lookback, inputs=("A",), keys=keys, frame=frame)
        units = run_eval.UnitSource(base).row(segment, "A")
        kept = ~units.table["excluded"].to_numpy(dtype=bool) & (units.meta["status"].astype("object") == "S").to_numpy()
        return units.meta.loc[kept, ["adapter", "process", "elapsed_raw"]].reset_index(drop=True)

    return load


def synthetic_samples(cache_plan: Path, seeds: Sequence[int] | None = None, *, segment: str = "eval",
                      level: str | None = None, clean_rows=None) -> dict:
    """Synthetic anomalies at `level` (default rqRules.rq3.level) of the main evaluation's injection cache
    (`cache/<plan>`), claim events only:
    - sudden_spike_count: arrivals_5 at injected ticks whose 5-minute span lies inside the event (Numalogic count and
      count+elapsed cells), and arrivals_5 of every clean tick of the same keys (`_numalogic/segment_bins.parquet`),
      both / the key's clean median arrivals_5 (keys with median 0 left out, counted)
    - feature_mismatch: elapsed of injected (not excluded) rows of the custom elapsed-shift cell, and the clean rows of
      the same keys (`clean_rows(keys)`, usually `clean_row_loader`: the main evaluation's clean row units — no injection,
      no indirect effect, no real-failure window), both / the key's median of the clean minute elapsed p50. The batch
      files cannot give the normal side: their not-injected rows are all marked excluded (changed by the injection or
      indirectly). Without `clean_rows` the normal side is empty (cannot judge)."""
    if level is None:
        level = _paths.load_protocol()["rqRules"]["rq3"]["level"]
    cache_plan = Path(cache_plan)
    folders = sorted(p for p in cache_plan.glob("s*") if p.is_dir() and (seeds is None or int(p.name[1:]) in set(seeds)))
    spike_cells = [f"numalogic/{t}/{level}" for t in SPIKE_CELLS]
    delay_cells = [f"custom/feature_mismatch_elapsed/{level}"]
    spike_a, spike_n, delay_a, delay_n = [], [], [], []
    info = {"seeds": [], "spikeKeysDropped": 0, "spikeEvents": 0, "delayEvents": 0, "delayKeysDropped": 0}
    delay_keys: dict = {}  # key -> clean median elapsed p50 (first seed that saw it; the clean data is the same)
    for folder in folders:
        segment_dir = folder / segment
        bins_file = segment_dir / "_numalogic" / "segment_bins.parquet"
        if not bins_file.exists():
            continue
        info["seeds"].append(folder.name)
        bins = pd.read_parquet(bins_file)
        by_key = {k: g for k, g in bins.groupby(["adapter", "process"], sort=False)}
        bases, clean_values = {}, {}
        for path in _batches(segment_dir, spike_cells):
            events = pd.read_parquet(path / "events.parquet")
            events = events[events["claim"].astype(bool)] if "claim" in events else events
            window = pd.read_parquet(path / "window.parquet")
            info["spikeEvents"] += int(len(events))
            for event in events.itertuples(index=False):
                key = (event.adapter, event.process)
                if key not in bases:
                    group = by_key.get(key)
                    ticks, five = _rolling5(group["bin"].to_numpy(dtype=np.int64), group["arrivals"].to_numpy(dtype="float64")) \
                        if group is not None else (np.zeros(0, dtype=np.int64), np.zeros(0))
                    bases[key] = float(np.median(five)) if len(five) else 0.0
                    clean_values[key] = five
                if bases[key] <= 0:
                    info["spikeKeysDropped"] += 1
                    continue
                rows = window[(window["adapter"] == event.adapter) & (window["process"] == event.process)
                              & window["injected"].astype(bool) & ~window["excluded"].astype(bool)
                              & (window["tick"] - ta.SHORT_WINDOW_BINS >= event.start_bin) & (window["tick"] - 1 <= event.end_bin)]
                spike_a.append(rows["arrivals_5"].to_numpy(dtype="float64") / bases[key])
        for key, base in bases.items():
            if base > 0:
                spike_n.append(clean_values[key] / base)
        elapsed_base = {}
        for path in _batches(segment_dir, delay_cells):
            events = pd.read_parquet(path / "events.parquet")
            events = events[events["claim"].astype(bool)] if "claim" in events else events
            info["delayEvents"] += int(len(events))
            files = sorted(path.glob("rows_*.parquet"))
            files = [f for f in files if not f.stem.endswith("_removed")]
            if not files:
                continue
            rows = pd.read_parquet(files[-1])  # rows_B when present (sorted: A, B); elapsed_raw is the same in both
            keys = set(zip(events["adapter"], events["process"]))
            for key in keys:
                if key not in elapsed_base:
                    group = by_key.get(key)
                    values = group["elapsed_p50"].dropna().to_numpy(dtype="float64") if group is not None else np.zeros(0)
                    elapsed_base[key] = float(np.median(values)) if len(values) else 0.0
                base = elapsed_base[key]
                if base <= 0:
                    info["delayKeysDropped"] += 1
                    continue
                own = rows[(rows["adapter"] == key[0]) & (rows["process"] == key[1]) & ~rows["excluded"].astype(bool)]
                delay_a.append(own.loc[own["injected"].astype(bool), "elapsed_raw"].to_numpy(dtype="float64") / base)
                delay_keys.setdefault(key, base)
    delay_info = {"normalSource": "not_given", "normalKeys": 0}
    if clean_rows is not None and delay_keys:
        clean = clean_rows(list(delay_keys))
        for key, base in delay_keys.items():
            own = clean[(clean["adapter"] == key[0]) & (clean["process"] == key[1])]
            delay_n.append(own["elapsed_raw"].to_numpy(dtype="float64") / base)
        delay_info = {"normalSource": "clean row units of the same keys (main evaluation rule)",
                      "normalKeys": int(sum(len(part) > 0 for part in delay_n))}
    join = lambda parts: np.concatenate(parts) if parts else np.zeros(0)
    return {"sudden_spike_count": {"anomaly": join(spike_a), "normal": join(spike_n),
                                   "info": {"statistic": "arrivals_5 / key clean median", "cells": spike_cells, **info}},
            "feature_mismatch": {"anomaly": join(delay_a), "normal": join(delay_n),
                                 "info": {"statistic": "elapsed_raw / key clean median elapsed p50", "cells": delay_cells,
                                          "seeds": info["seeds"], "delayEvents": info["delayEvents"],
                                          "delayKeysDropped": info["delayKeysDropped"], **delay_info}}}


# ---------------------------------------------------------------- RQ3 samples: customer burst day (count only)

def burst_bins(day: str, window: str) -> tuple[int, int]:
    """'HH:MM-HH:MM' on a KST day -> [first, until) UTC minute bins."""
    begin, end = window.split("-")
    first = pd.Timestamp(f"{day} {begin}").tz_localize(ta.TIMEZONE).tz_convert("UTC")
    until = pd.Timestamp(f"{day} {end}").tz_localize(ta.TIMEZONE).tz_convert("UTC")
    return int(first.value // 60_000_000_000), int(until.value // 60_000_000_000) + 1


def customer_burst_sample(frame: pd.DataFrame, normal_days: Sequence[str], day: str, window: str,
                          min_multiple: float = 2.0, normal_window: str | None = None) -> dict:
    """Count sample of the customer burst (RQ3, plan 0.3 — cause unconfirmed). `frame` = PROCESS rows of the normal days
    and the burst day (any status: N rows have a START and count as arrivals, as on the server). Per key: arrivals_5 at
    ticks whose 5-minute span lies inside the burst window and at every tick of the normal days, both / the key's normal
    median arrivals_5. Keys kept: >= 1 arrival in the window and a median burst multiple (median of the inside values)
    >= `min_multiple` (rqRules.rq3.customerBurstKeyMinMultiple); keys with a normal median of 0 are left out. Every
    count is reported. Only numbers leave this function (no key names).
    `normal_window` (optional 'HH:MM-HH:MM'): the normal is only that window of each normal day (a level shift: the
    baseline days before the change, so the value is the multiple after the change over before it)."""
    bins = windows.bin_table(windows.aggregate_fast(frame))
    normal_ranges = windows.day_bin_range(normal_days)
    if normal_window:
        normal_ranges = []
        for normal_day in normal_days:
            low, high = burst_bins(normal_day, normal_window)
            normal_ranges.append((low - 1 + ta.SHORT_WINDOW_BINS, high))  # ticks whose 5-minute span lies inside
    first, until = burst_bins(day, window)
    anomaly, normal = [], []
    keys_active = dropped = below = 0
    for _, group in bins.groupby(["adapter", "process"], sort=False):
        ticks, five = _rolling5(group["bin"].to_numpy(dtype=np.int64), group["arrivals"].to_numpy(dtype="float64"))
        if not len(ticks):
            continue
        in_normal = np.zeros(len(ticks), dtype=bool)
        for low, high in normal_ranges:
            in_normal |= (ticks > low) & (ticks <= high)
        inside = (ticks - ta.SHORT_WINDOW_BINS >= first) & (ticks <= until)
        active = group[(group["bin"] >= first) & (group["bin"] < until)]["arrivals"].sum() > 0
        if not active:
            continue
        keys_active += 1
        base = float(np.median(five[in_normal])) if in_normal.any() else 0.0
        if base <= 0:
            dropped += 1
            continue
        values = five[inside] / base
        if not len(values) or float(np.median(values)) < min_multiple:
            below += 1
            continue
        anomaly.append(values)
        normal.append(five[in_normal] / base)
    join = lambda parts: np.concatenate(parts) if parts else np.zeros(0)
    return {"anomaly": join(anomaly), "normal": join(normal),
            "info": {"source": "customer_burst", "cause": "unconfirmed", "role": "reference",
                     "statistic": "arrivals_5 / key normal-day median", "keysActiveInBurst": keys_active,
                     "keysDroppedZeroMedian": dropped, "keysBelowMultiple": below, "keysKept": len(anomaly),
                     "keySelection": f"keys with >= 1 arrival in the burst window and a median burst multiple >= {min_multiple}"}}


# ---------------------------------------------------------------- RQ3 report

def _subsample(values: np.ndarray, limit: int, seed: int) -> np.ndarray:
    values = np.asarray(values, dtype="float64")
    values = values[np.isfinite(values)]
    if len(values) <= limit:
        return values
    return np.random.default_rng(seed).choice(values, size=limit, replace=False)


SUMMARY_ONLY_SOURCES = ("rcaeval_re2",)  # earlier verdict kept; the new synthetic sample is compared by 3 statistics


def summary_statistics(anomaly, normal) -> dict:
    """The three summary statistics a summary-only source is compared by (median multiple, share above the normal
    p95, single-value AUC), each side against its own normal."""
    anomaly = np.asarray(anomaly, dtype="float64")
    normal = np.asarray(normal, dtype="float64")
    if not len(anomaly) or not len(normal):
        return {}
    return aggregate._point_stats(anomaly[np.isfinite(anomaly)], normal[np.isfinite(normal)])


def earlier_verdicts(path: Path | None) -> dict:
    """{(design type, source): earlier RQ3 entry} read from an earlier `rq34.json` (None or missing -> {})."""
    if path is None or not Path(path).exists():
        return {}
    report = json.loads(Path(path).read_text(encoding="utf-8"))
    out = {}
    for design, entry in (report.get("rq3") or {}).items():
        for name, found in ((entry or {}).get("sources") or {}).items():
            out[(design, name)] = found
    return out


def rq3_report(synthetic: Mapping[str, Mapping], reals: Mapping[str, Mapping[str, Mapping]], rules: Mapping, *,
               not_run: Sequence[str] = (), summary_only: Sequence[str] = SUMMARY_ONLY_SOURCES,
               earlier: Mapping | None = None) -> dict:
    """RQ3 is a reference here: the main RQ3 answer is the internal validity of the synthetic cells (validity G6,
    `rqRules.rq3.main`); this comparison with external data is shown next to it.

    Per design type and real source: `aggregate.rq3_compare` on own-normal-median ratios (each sample capped at
    rqRules.rq3.maxValuesPerSample values, seeded). The type's answer (`verdict`) is its primary source's verdict
    (rqRules.rq3.realSources); reference sources are shown next to it and never decide. No primary sample ->
    'cannot_judge' (reason `primary_source_not_run` when the primary dataset was not run this time — `not_run` —, else
    `no_primary_real_source`) with the reference values; no real source -> 'cannot_judge'. Every type carries a reason.

    Sources in `summary_only` keep their earlier verdict, read from the earlier `rq34.json` (`earlier`, see
    `earlier_verdicts`; not recomputed — 'earlier_value_missing' when it was not given), and are compared with the new
    synthetic sample by three summary statistics only; the sample sizes of both sides are recorded."""
    rule = rules["rq3"]
    limit = int(rule.get("maxValuesPerSample", 20000))
    roles = rule.get("realSources", {})
    out = {}
    for design in RQ3_TYPES:
        syn = synthetic.get(design)
        role = roles.get(design) or {}
        primary = role.get("primary") if isinstance(role, Mapping) else None
        sources = {name: samples[design] for name, samples in reals.items() if samples and design in samples}
        missing_primary = "primary_source_not_run" if primary in not_run else "no_primary_real_source"
        if not sources:
            reason = missing_primary if primary in not_run else "no_real_counterpart"
            out[design] = {"verdict": "cannot_judge", "reason": reason, "primary": primary}
            continue
        if syn is None or not len(syn.get("anomaly", [])):
            out[design] = {"verdict": "cannot_judge", "reason": "no_synthetic_sample", "sources": sorted(sources),
                           "primary": primary}
            continue
        if not len(syn.get("normal", [])):
            out[design] = {"verdict": "cannot_judge", "reason": "no_synthetic_normal_sample", "sources": sorted(sources),
                           "primary": primary, "synthetic": {"anomalyValues": int(len(syn["anomaly"])),
                                                              "normalValues": 0, "info": syn.get("info")}}
            continue
        entry = {"sources": {}, "primary": primary,
                 "synthetic": {"anomalyValues": int(len(syn["anomaly"])), "normalValues": int(len(syn["normal"])),
                               "info": syn.get("info")}}
        for offset, (name, real) in enumerate(sorted(sources.items())):
            if name in summary_only:
                before = (earlier or {}).get((design, name))
                entry["sources"][name] = {
                    "role": "summary_only",
                    "verdict": (before or {}).get("verdict", "earlier_value_missing"),
                    "earlier": ({k: before.get(k) for k in ("verdict", "agreeing", "reason", "real") if k in before}
                                if before else None),
                    "synthetic": summary_statistics(syn["anomaly"], syn["normal"]),
                    "real": summary_statistics(real["anomaly"], real["normal"]),
                    "samples": {"syntheticAnomalyValues": int(len(syn["anomaly"])),
                                "syntheticNormalValues": int(len(syn["normal"])),
                                "realAnomalyValues": int(len(real["anomaly"])),
                                "realNormalValues": int(len(real["normal"])),
                                "realCases": (real.get("info") or {}).get("cases")},
                    "note": "earlier verdict read from the earlier rq34.json, not recomputed; the new synthetic sample "
                            "is compared by three summary statistics only"}
                continue
            found = aggregate.rq3_compare(_subsample(syn["anomaly"], limit, 1), _subsample(syn["normal"], limit, 2),
                                          _subsample(real["anomaly"], limit, 3 + offset),
                                          _subsample(real["normal"], limit, 7 + offset), rules)
            found["real"] = {"anomalyValues": int(len(real["anomaly"])), "normalValues": int(len(real["normal"])),
                             "info": real.get("info")}
            if (real.get("info") or {}).get("cause") == "unconfirmed":
                found["note"] = "real side = an anomaly candidate whose cause is unconfirmed (failure or loading issue)"
            found["role"] = "primary" if name == primary else "reference"
            entry["sources"][name] = found
        if primary in entry["sources"] and entry["sources"][primary].get("role") != "summary_only":
            found = entry["sources"][primary]
            entry["verdict"] = found["verdict"]
            entry["reason"] = found.get("reason") or f"primary source {primary}: {found.get('agreeing')} of 4 statistics agree"
        else:
            entry["verdict"] = "cannot_judge"
            entry["reason"] = missing_primary
        entry["role"] = "reference"
        out[design] = entry
    return out


def external_check(results: Mapping | None, root, rules: Mapping) -> dict:
    """Per frame: is the representative model (M-대표: tuning pick, `aggregate.best_models`) among the external runs
    (same model and setting)? When it is not: '외부 확인 없음' (nothing is run again)."""
    if not results:
        return {}
    kinds = aggregate.main_inputs(rules)
    best = aggregate.best_models(results, input_by_frame=kinds)
    out = {}
    for frame, item in best.items():
        found = []
        for f, dataset in PAIRS:
            if f != frame:
                continue
            table = common.load_results(root, dataset, frame)
            if len(table) and ((table["model"] == item["model"]) & (table["setting"] == item["setting"])).any():
                found.append(dataset)
        out[frame] = {"model": item["model"], "setting": item["setting"], "externalDatasets": sorted(set(found)),
                      "status": "checked" if found else "외부 확인 없음"}
    return out


def case_info(split: Mapping, day: str, normal_days: Sequence[str], *, label: str | None, cause: str | None,
              shape: str, compare_type: str | None) -> dict:
    """Labels of one observed case and where its days are in the split (`inSplit`). An evaluation day is refused (no
    evaluation value may reach a check); a day outside training and tuning (a day the split leaves out included) is
    accepted and marked `outside` (protocol validity.G6.observedCases)."""
    segment_of = {d: name for name in ("train", "tune", "eval") for d in split.get(name, [])}
    used = [day, *normal_days]
    if any(segment_of.get(d) == "eval" for d in used):
        raise ValueError("observed_case_uses_evaluation_day")
    places = sorted({segment_of.get(d, "outside") for d in used})
    return {"label": label, "cause": cause, "shape": shape, "compareType": compare_type,
            "inSplit": "+".join(places) if places != ["outside"] else "outside",
            "caseDayIn": segment_of.get(day, "outside")}


def load_cases(paths: Sequence[Path] | None) -> list[dict]:
    """Extra observed cases for G6 (report only): one .npz + .json pair per path (`customer-burst`). The normal values
    get the same seeded cap as the primary case (`validity._sample`)."""
    from ..validity import _sample

    out = []
    for path in paths or ():
        data = np.load(path)
        info_file = Path(path).with_suffix(".json")
        info = json.loads(info_file.read_text(encoding="utf-8")) if info_file.exists() else {}
        compare = info.get("compareType")
        out.append({"label": info.get("label") or Path(path).stem, "cause": info.get("cause"),
                    "inSplit": info.get("inSplit"), "shape": info.get("shape"), "compareType": compare,
                    "anomaly": np.asarray(data["anomaly"], float), "normal": _sample(data["normal"]),
                    "value": f"arrivals_5 / key normal median ({info.get('label') or Path(path).stem})", "info": info})
    return out


def load_burst(path: Path | None) -> dict | None:
    if path is None or not Path(path).exists():
        return None
    data = np.load(path)
    info_file = Path(path).with_suffix(".json")
    info = json.loads(info_file.read_text(encoding="utf-8")) if info_file.exists() else {}
    return {"sudden_spike_count": {"anomaly": data["anomaly"], "normal": data["normal"], "info": info}}


def main(argv: Sequence[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("step", choices=("customer-burst",))
    parser.add_argument("--process", type=Path, required=True)
    parser.add_argument("--splits", type=Path, required=True)
    parser.add_argument("--plan", default="main")
    parser.add_argument("--day", required=True, help="burst day (KST, YYYY-MM-DD) — kept outside Git")
    parser.add_argument("--window", required=True, help="HH:MM-HH:MM (KST)")
    parser.add_argument("--out", type=Path, required=True, help="output .npz (numbers only; a .json with counts beside it)")
    parser.add_argument("--label", help="case name written beside the numbers (G6 observed cases)")
    parser.add_argument("--cause", help="cause text, e.g. a known non-fault cause (kept with the case)")
    parser.add_argument("--shape", choices=("spike", "level_shift"), default="spike",
                        help="spike = short burst; level_shift = arrivals stay at a new level")
    parser.add_argument("--compare-type", default="sudden_spike", choices=("sudden_spike", "none"),
                        help="user type the case is compared with in G6; 'none' = not compared (shape differs)")
    parser.add_argument("--baseline-days", nargs="+",
                        help="normal days of the comparison (default: the plan's training days); training / tuning only")
    parser.add_argument("--baseline-window", help="HH:MM-HH:MM (KST): only this window of each baseline day")
    parser.add_argument("--min-multiple", type=float,
                        help="key kept when its median multiple >= this (default protocol customerBurstKeyMinMultiple)")
    args = parser.parse_args(argv)
    from .. import data

    split = json.loads(args.splits.read_text(encoding="utf-8"))["plans"][args.plan]
    normal_days = list(args.baseline_days or split["train"])
    compare = None if args.compare_type in (None, "", "none") else args.compare_type
    info = case_info(split, args.day, normal_days, label=args.label, cause=args.cause, shape=args.shape,
                     compare_type=compare)
    frame = data.read_process(args.process, days=sorted(set(normal_days + [args.day])))  # never reads RESPONSE_MESSAGE
    multiple = float(args.min_multiple if args.min_multiple is not None
                     else _paths.load_protocol()["rqRules"]["rq3"]["customerBurstKeyMinMultiple"])
    sample = customer_burst_sample(frame, normal_days, args.day, args.window, multiple, args.baseline_window)
    if info["cause"] is None:  # keep the sample's own "unconfirmed"
        info.pop("cause")
    sample["info"].update(info, minMultiple=multiple, baseline="window of the baseline days" if args.baseline_window
                          else "whole baseline days", baselineDays=len(normal_days))
    args.out.parent.mkdir(parents=True, exist_ok=True)
    np.savez(args.out, anomaly=sample["anomaly"].astype(np.float32), normal=sample["normal"].astype(np.float32))
    args.out.with_suffix(".json").write_text(json.dumps(sample["info"], indent=1), encoding="utf-8")
    print(json.dumps({"anomalyValues": int(len(sample["anomaly"])), "normalValues": int(len(sample["normal"])),
                      **sample["info"]}))


if __name__ == "__main__":
    main()
