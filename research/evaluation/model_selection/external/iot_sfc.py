"""IoT-SFC v2 (Zeek conn records with attack labels) -> row-frame and window-frame unit sets, read inside the zip.

The zip (about 0.9 GB, about 13.85 GB of CSV when extracted) is never extracted. Steps:

1. `inspect`: zip entries and sizes, the header and the first rows of each CSV (label column candidates and values).
2. `reduce` (one streaming pass, chunked): per (key = (proto, service), minute) exact counts — arrivals at the ts minute
   by label class, completions and failures at the ts + duration minute — plus attack-label minutes and a uniform row
   sample of every label class (labels not used to choose rows). Before the pass the derived size is estimated from
   the first rows; above `maxDerivedMB` it stops without writing (the caller asks the user first).
3. `build_sets`: an `Aggregation` (server `trend_aggregation` bins: exact counts, elapsed values from the sample) ->
   the main evaluation's server functions (`windows.fit_reference`, `segment_ticks`, `bin_table`,
   `sequence_reference`, `sequence_matrix`) and its target-key rule -> window units; the sampled rows of the target
   keys -> row units. Labels (`external_protocol.json` datasets.iot_sfc): flood / DDoS / DoS (and Slowloris) = in scope,
   scan / brute force / spoofing / sniffing / malformed / camera = out of scope (excluded), anything else = unmapped
   (excluded, counted).

    python -m research.evaluation.model_selection.external.iot_sfc inspect --zip <iot_dataset_complete.zip>
    python -m research.evaluation.model_selection.external.iot_sfc reduce --zip <zip> --out <reduced folder> \
        [--label-column <name>] [--estimate-only] [--max-rows N]
"""
from __future__ import annotations

import argparse
import hashlib
import io
import json
import re
import sys
import time
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Mapping, Sequence

import numpy as np
import pandas as pd

from .. import _paths, dataset, windows
from . import common

_paths.ensure()
import trend_aggregation as ta  # noqa: E402

SEGMENTS = ("train", "tune", "eval")
COUNT_COLUMNS = ["arrivals", "completions", "failures", *[f"n_{c}" for c in common.LABEL_CLASSES]]
KEY_COLUMNS = ["adapter", "process"]  # adapter = proto, process = service (missing -> 'none')
LABEL_COLUMNS = ["label_value", "label_class", "design_type", "label_name"]


def settings_of(xp: Mapping) -> dict:
    return xp["datasets"]["iot_sfc"]


def sample_columns(settings: Mapping) -> list[str]:
    """Columns kept for sampled rows: ts, duration, the other numeric columns, key, conn_state and the label columns."""
    columns = settings["columns"]
    numeric = [c for c in columns["numeric"] if c != columns["duration"]]
    return ["ts", "duration", *numeric, *KEY_COLUMNS, "conn_state", *LABEL_COLUMNS]


def csv_entries(archive: zipfile.ZipFile, pattern: str) -> list[zipfile.ZipInfo]:
    regex = re.compile(pattern, re.IGNORECASE)
    return [info for info in archive.infolist() if not info.is_dir() and regex.search(info.filename)]


# ---------------------------------------------------------------- inspect

def pick_label_column(columns: Sequence[str], sample: pd.DataFrame, candidates: Sequence[str]) -> str | None:
    """First candidate column present whose sample values are not all numbers (a 0/1 label cannot tell flood from scan)."""
    for name in candidates:
        if name not in columns:
            continue
        values = sample[name].dropna().astype(str) if name in sample else pd.Series(dtype=str)
        if not len(values) or pd.to_numeric(values, errors="coerce").isna().any():
            return name
    return None


def inspect(zip_path: Path, xp: Mapping, rows: int = 2000) -> dict:
    """Entries with sizes, and per CSV entry the header, the first `rows` rows' label candidates and value counts and
    the ts range of those rows. Reads only the beginning of each entry."""
    settings = settings_of(xp)
    out = {"zip": Path(zip_path).name, "zipBytes": Path(zip_path).stat().st_size, "entries": [], "csv": []}
    with zipfile.ZipFile(zip_path) as archive:
        for info in archive.infolist():
            out["entries"].append({"name": info.filename, "compressedBytes": info.compress_size, "bytes": info.file_size})
        for info in csv_entries(archive, settings["zipEntryPattern"]):
            with archive.open(info) as handle:
                head = pd.read_csv(handle, nrows=rows, dtype=str, low_memory=False)
            label = pick_label_column(list(head.columns), head, settings["labelColumnCandidates"])
            candidates = {name: head[name].value_counts(dropna=False).head(30).to_dict()
                          for name in settings["labelColumnCandidates"] if name in head}
            ts = pd.to_numeric(head.get(settings["columns"]["ts"], pd.Series(dtype=str)), errors="coerce")
            out["csv"].append({"name": info.filename, "bytes": info.file_size, "columns": list(head.columns),
                               "columnCount": int(head.shape[1]), "labelColumn": label, "labelCandidates": candidates,
                               "needed": {k: (v in head.columns) for k, v in settings["columns"].items() if isinstance(v, str)},
                               "tsNumericShare": float(ts.notna().mean()) if len(ts) else None,
                               "tsFirst": float(ts.min()) if ts.notna().any() else None,
                               "tsLast": float(ts.max()) if ts.notna().any() else None})
    out["csvBytesTotal"] = int(sum(item["bytes"] for item in out["csv"]))
    return out


# ---------------------------------------------------------------- reduce (one streaming pass)

def to_epoch_seconds(values: pd.Series, timezone: str = "UTC") -> np.ndarray:
    """Zeek ts: epoch seconds (number) or a date-time text (read in `timezone` when it has no offset)."""
    numeric = pd.to_numeric(values, errors="coerce")
    if numeric.notna().mean() >= 0.5 or not len(values):
        return numeric.to_numpy(dtype="float64")
    parsed = pd.to_datetime(values, errors="coerce", utc=False, format="mixed")
    if getattr(parsed.dt, "tz", None) is None:
        parsed = parsed.dt.tz_localize(timezone, ambiguous="NaT", nonexistent="NaT")
    nanos = parsed.dt.tz_convert("UTC").dt.as_unit("ns").astype("int64").to_numpy().astype("float64")
    nanos[parsed.isna().to_numpy()] = np.nan
    return nanos / 1e9


def prepare_chunk(chunk: pd.DataFrame, settings: Mapping, label_column: str, rules, cache: dict) -> pd.DataFrame:
    """Raw CSV chunk -> one row per conn with key, minute bins, elapsed, failure flag and label class."""
    columns = settings["columns"]
    if settings.get("rowFilter"):
        rule = settings["rowFilter"]
        chunk = chunk[chunk[rule["column"]].astype(str).isin(rule["values"])]
    ts = to_epoch_seconds(chunk[columns["ts"]], settings.get("tsTimezone", "UTC"))
    duration = pd.to_numeric(chunk[columns["duration"]], errors="coerce").to_numpy(dtype="float64") \
        if columns["duration"] in chunk else np.full(len(chunk), np.nan)
    duration = np.where(duration >= 0, duration, np.nan)
    start_bin = np.floor(ts / 60)
    end_bin = np.where(np.isnan(duration), start_bin, np.floor((ts + np.nan_to_num(duration)) / 60))
    classes = common.classify_labels(chunk[label_column], rules, cache)
    state = chunk[columns["connState"]].astype("object") if columns.get("connState") in chunk else pd.Series(None, index=chunk.index)
    frame = pd.DataFrame({
        "adapter": _key_text(chunk, columns.get("proto")), "process": _key_text(chunk, columns.get("service")),
        "ts": ts, "duration": duration, "start_bin": start_bin, "end_bin": end_bin,
        "failed": state.isin(settings["failureConnStates"]).to_numpy(),
        "conn_state": state.astype("string").to_numpy(),
        "label_value": chunk[label_column].astype("string").to_numpy(),
        "label_class": classes["label_class"].to_numpy(), "design_type": classes["design_type"].to_numpy(),
        "label_name": classes["label_name"].to_numpy()})
    for name in columns["numeric"]:
        if name != columns["duration"]:
            frame[name] = pd.to_numeric(chunk[name], errors="coerce").to_numpy(dtype="float64") if name in chunk else np.nan
    frame = frame[np.isfinite(frame["ts"].to_numpy())]
    frame["start_bin"] = frame["start_bin"].astype(np.int64)
    frame["end_bin"] = frame["end_bin"].astype(np.int64)
    return frame


def _key_text(chunk: pd.DataFrame, column: str | None) -> np.ndarray:
    if not column or column not in chunk:
        return np.full(len(chunk), "none", dtype=object)
    values = chunk[column].astype("object")
    return values.where(values.notna() & (values.astype(str).str.strip() != "") & (values.astype(str) != "-"), "none").to_numpy()


def chunk_counts(frame: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame]:
    """(minute counts, attack-label minutes) of one prepared chunk."""
    arrivals = frame.groupby(["adapter", "process", "start_bin", "label_class"]).size().unstack("label_class", fill_value=0)
    arrivals = arrivals.reindex(columns=list(common.LABEL_CLASSES), fill_value=0).add_prefix("n_")
    arrivals["arrivals"] = arrivals.sum(axis=1)
    arrivals.index = arrivals.index.set_names(["adapter", "process", "bin"])
    done = frame.groupby(["adapter", "process", "end_bin"]).agg(completions=("failed", "size"), failures=("failed", "sum"))
    done.index = done.index.set_names(["adapter", "process", "bin"])
    counts = arrivals.join(done, how="outer").fillna(0)
    attacks = frame[frame["label_class"] != common.NORMAL]
    labels = attacks.groupby(["adapter", "process", "start_bin", "label_class", "design_type", "label_name"],
                             dropna=False).size().rename("rows")
    labels.index = labels.index.set_names(["adapter", "process", "bin", "label_class", "design_type", "label_name"])
    return counts, labels


def _compact(parts: list, index_names: Sequence[str]) -> list:
    if len(parts) <= 1:
        return parts
    merged = pd.concat(parts)
    return [merged.groupby(level=list(range(len(index_names))), dropna=False).sum()]


def estimate(zip_path: Path, xp: Mapping, label_column: str | None = None) -> dict:
    """Derived-size estimate from the first `estimateRows` rows of the first CSV entry: rows per byte of CSV ->
    total rows -> sampled rows x measured parquet bytes per sampled row, plus the minute tables (measured per row)."""
    settings = settings_of(xp)
    with zipfile.ZipFile(zip_path) as archive:
        entries = csv_entries(archive, settings["zipEntryPattern"])
        if not entries:
            raise FileNotFoundError("no_csv_entry_in_zip")
        total_bytes = sum(e.file_size for e in entries)
        with archive.open(entries[0]) as handle:
            raw = handle.read(64 * 1024 * 1024)
    text = raw[: raw.rfind(b"\n") + 1]
    head = pd.read_csv(io.BytesIO(text), nrows=settings["estimateRows"], dtype=str, low_memory=False)
    used_bytes = len(b"".join(text.splitlines(keepends=True)[: len(head) + 1]))
    label_column = label_column or pick_label_column(list(head.columns), head, settings["labelColumnCandidates"])
    if label_column is None:
        raise ValueError("label_column_not_found: pass --label-column")
    prepared = prepare_chunk(head, settings, label_column, common.label_rules(settings["labelClasses"]), {})
    rate = settings["sample"]["rate"]
    sample = prepared.sample(frac=rate, random_state=0) if len(prepared) else prepared
    buffer = io.BytesIO()
    sample.reindex(columns=sample_columns(settings)).to_parquet(buffer, index=False)
    counts, labels = chunk_counts(prepared)
    per_row_sample = buffer.tell() / max(1, len(sample))
    rows_total = total_bytes / max(1, used_bytes) * len(head)
    minutes_ratio = (len(counts) + len(labels)) / max(1, len(head))
    sample_mb = rows_total * rate * per_row_sample / 1e6
    minutes_mb = min(rows_total * minutes_ratio, 5e6) * 40 / 1e6  # bounded by keys x minutes; ~40 B per row compressed
    return {"csvBytes": int(total_bytes), "rowsEstimated": int(rows_total), "labelColumn": label_column,
            "sampleRate": rate, "sampleRowsEstimated": int(rows_total * rate), "sampleMB": round(sample_mb, 1),
            "minuteTablesMBUpperBound": round(minutes_mb, 1), "derivedMB": round(sample_mb + minutes_mb, 1),
            "maxDerivedMB": settings["maxDerivedMB"]}


def reduce(zip_path: Path, out: Path, xp: Mapping, *, label_column: str | None = None, max_rows: int | None = None,
           log=print) -> dict:
    """One streaming pass over the CSV entries (never extracted). Writes minute_counts.parquet, label_minutes.parquet,
    sample/part-*.parquet and reduce_manifest.json under `out`. Stops before the pass when the estimate is above
    `maxDerivedMB` (status `stopped_size_estimate`), and during the pass if the written size goes above it."""
    settings = settings_of(xp)
    started = time.perf_counter()
    guess = estimate(zip_path, xp, label_column)
    label_column = guess["labelColumn"]
    if guess["derivedMB"] > settings["maxDerivedMB"] and max_rows is None:
        return {"status": "stopped_size_estimate", "estimate": guess}
    out = Path(out)
    (out / "sample").mkdir(parents=True, exist_ok=True)
    rules = common.label_rules(settings["labelClasses"])
    cache: dict = {}
    count_parts, label_parts = [], []
    totals = {"rows": 0, "rowsWithoutTs": 0, "byClass": {c: 0 for c in common.LABEL_CLASSES}, "byLabel": {},
              "sampleRows": 0}
    columns = settings["columns"]
    wanted = {columns["ts"], columns["duration"], columns["proto"], columns["service"], columns["connState"], label_column,
              *columns["numeric"]}
    if settings.get("rowFilter"):
        wanted.add(settings["rowFilter"]["column"])
    rate, seed = settings["sample"]["rate"], settings["sample"]["seed"]
    written = 0
    with zipfile.ZipFile(zip_path) as archive:
        entries = csv_entries(archive, settings["zipEntryPattern"])
        for entry_index, info in enumerate(entries):
            with archive.open(info) as handle:
                reader = pd.read_csv(handle, usecols=lambda c: c in wanted, dtype=str, chunksize=settings["chunkRows"],
                                     low_memory=False)
                for chunk_index, chunk in enumerate(reader):
                    if max_rows is not None and totals["rows"] >= max_rows:
                        break
                    totals["rows"] += len(chunk)
                    frame = prepare_chunk(chunk, settings, label_column, rules, cache)
                    totals["rowsWithoutTs"] += len(chunk) - len(frame)
                    for name, value in frame["label_class"].value_counts().items():
                        totals["byClass"][name] += int(value)
                    for name, value in frame["label_value"].value_counts(dropna=False).items():
                        totals["byLabel"][str(name)] = totals["byLabel"].get(str(name), 0) + int(value)
                    counts, labels = chunk_counts(frame)
                    count_parts.append(counts)
                    label_parts.append(labels)
                    if len(count_parts) >= 16:
                        count_parts = _compact(count_parts, ["adapter", "process", "bin"])
                        label_parts = _compact(label_parts, range(6))
                    keep = np.random.default_rng([seed, entry_index, chunk_index]).random(len(frame)) < rate
                    part = frame[keep].reindex(columns=sample_columns(settings))
                    path = out / "sample" / f"part-{entry_index:03d}-{chunk_index:05d}.parquet"
                    part.to_parquet(path, index=False)
                    totals["sampleRows"] += len(part)
                    written += path.stat().st_size
                    if written / 1e6 > settings["maxDerivedMB"]:
                        manifest = {"status": "stopped_size_written", "writtenMB": round(written / 1e6, 1), "estimate": guess}
                        (out / "reduce_manifest.json").write_text(json.dumps(manifest, indent=1), encoding="utf-8")
                        return manifest
                    log(json.dumps({"entry": info.filename, "chunk": chunk_index, "rows": totals["rows"],
                                    "sec": round(time.perf_counter() - started, 1)}))
    counts = _compact(count_parts, ["adapter", "process", "bin"])[0].reset_index() if count_parts else \
        pd.DataFrame(columns=["adapter", "process", "bin", *COUNT_COLUMNS])
    counts[COUNT_COLUMNS] = counts[COUNT_COLUMNS].astype(np.int64)
    counts.to_parquet(out / "minute_counts.parquet", index=False)
    labels = _compact(label_parts, range(6))[0].reset_index() if label_parts else pd.DataFrame(
        columns=["adapter", "process", "bin", "label_class", "design_type", "label_name", "rows"])
    labels.to_parquet(out / "label_minutes.parquet", index=False)
    derived = sum(p.stat().st_size for p in out.rglob("*.parquet"))
    manifest = {"status": "ok", "zip": Path(zip_path).name, "zipBytes": Path(zip_path).stat().st_size,
                "entries": [e.filename for e in entries], "labelColumn": label_column, "estimate": guess,
                "sample": {"rate": rate, "seed": seed}, "totals": totals, "maxRows": max_rows,
                "labelMap": {str(k): list(v) for k, v in cache.items()},
                "derivedMB": round(derived / 1e6, 1), "seconds": round(time.perf_counter() - started, 1),
                "externalSha256": common.external_sha("iot_sfc")}
    (out / "reduce_manifest.json").write_text(json.dumps(manifest, indent=1, default=str), encoding="utf-8")
    return manifest


# ---------------------------------------------------------------- reduced data -> unit sets

@dataclass
class Reduced:
    counts: pd.DataFrame
    labels: pd.DataFrame
    sample: pd.DataFrame
    manifest: dict
    folder: Path | None = None


def load_reduced(folder: Path) -> Reduced:
    folder = Path(folder)
    manifest = json.loads((folder / "reduce_manifest.json").read_text(encoding="utf-8"))
    if manifest.get("status") != "ok":
        raise RuntimeError(f"reduced_data_not_ok:{manifest.get('status')}")
    parts = sorted((folder / "sample").glob("part-*.parquet"))
    sample = pd.concat([pd.read_parquet(p) for p in parts], ignore_index=True) if parts else pd.DataFrame(columns=["ts", "duration", *KEY_COLUMNS, *LABEL_COLUMNS])
    return Reduced(pd.read_parquet(folder / "minute_counts.parquet"), pd.read_parquet(folder / "label_minutes.parquet"),
                   sample, manifest, folder)


def reduced_identity(reduced: Reduced) -> dict:
    keep = {k: reduced.manifest.get(k) for k in ("zip", "zipBytes", "labelColumn", "sample", "totals", "maxRows")}
    return {"sha256": hashlib.sha256(json.dumps(keep, sort_keys=True, default=str).encode()).hexdigest()}


def kst_day(bins: np.ndarray) -> np.ndarray:
    moments = pd.to_datetime(np.asarray(bins, dtype=np.int64) * 60, unit="s", utc=True).tz_convert(ta.TIMEZONE)
    return np.asarray(moments.strftime("%Y-%m-%d"))


def split_days(counts: pd.DataFrame, xp: Mapping, explicit: Mapping | None = None) -> dict[str, list[str]]:
    """Segments as KST calendar days: an explicit split ({train, tune, eval: [days]}) or the configured day fractions
    of the distinct active days in time order (each segment at least one day)."""
    if explicit is not None:
        return {s: sorted(explicit[s]) for s in SEGMENTS}
    days = sorted(set(kst_day(counts.loc[counts["arrivals"] > 0, "bin"].to_numpy())))
    if len(days) < 3:
        raise ValueError("iot_sfc_needs_three_days")
    fractions = settings_of(xp)["split"]["fractions"]
    n_tune = max(1, int(round(fractions["tune"] * len(days))))
    n_eval = max(1, int(round(fractions["eval"] * len(days))))
    n_train = max(1, len(days) - n_tune - n_eval)
    return {"train": days[:n_train], "tune": days[n_train:n_train + n_tune], "eval": days[n_train + n_tune:]}


def aggregation(counts: pd.DataFrame, sample: pd.DataFrame) -> ta.Aggregation:
    """Server bins: exact arrivals / completions / failures; elapsed values = sampled rows' duration (ms) at their
    completion minute (rows without a duration add no elapsed, as the server does with an END-less row)."""
    bins: dict = {}
    for adapter, process, index, arrivals, completions, failures in zip(
            counts["adapter"], counts["process"], counts["bin"].astype(np.int64), counts["arrivals"].astype(np.int64),
            counts["completions"].astype(np.int64), counts["failures"].astype(np.int64)):
        bins.setdefault((windows.SOURCE_ID, adapter, process), {})[int(index)] = ta.BinCounts(int(arrivals), int(completions),
                                                                                                int(failures))
    valid = sample[np.isfinite(sample["duration"].to_numpy(dtype="float64"))]
    if len(valid):
        end_bin = np.floor((valid["ts"].to_numpy(dtype="float64") + valid["duration"].to_numpy(dtype="float64")) / 60)
        frame = pd.DataFrame({"adapter": valid["adapter"].to_numpy(), "process": valid["process"].to_numpy(),
                              "bin": end_bin.astype(np.int64), "ms": valid["duration"].to_numpy(dtype="float64") * 1000})
        for (adapter, process, index), group in frame.groupby(["adapter", "process", "bin"], sort=False):
            item = bins.setdefault((windows.SOURCE_ID, adapter, process), {}).setdefault(int(index), ta.BinCounts())
            item.elapsed_ms.extend(sorted(group["ms"].tolist()))
    for counts_by_bin in bins.values():
        for item in counts_by_bin.values():
            item.elapsed_ms.sort()
    return ta.Aggregation(bins, {}, int(counts["arrivals"].sum()), [])


def _sample_keys(sample: pd.DataFrame) -> pd.DataFrame:
    """The sample with the key columns the bins use (already 'none' for a missing proto / service; kept safe)."""
    return sample.reset_index(drop=True).assign(
        adapter=lambda f: f["adapter"].astype("object").where(f["adapter"].notna(), "none"),
        process=lambda f: f["process"].astype("object").where(f["process"].notna(), "none"))


def window_class_counts(counts: pd.DataFrame, ticks: pd.DataFrame, lookback: int) -> pd.DataFrame:
    """Per tick row: in-scope / out-of-scope / unmapped attack rows of its key whose arrival minute is in [t-W, t)."""
    names = [f"n_{c}" for c in (common.IN_SCOPE, common.OUT_OF_SCOPE, common.UNMAPPED)]
    out = np.zeros((len(ticks), len(names)), dtype=np.int64)
    by_key = {key: group for key, group in counts.groupby(["adapter", "process"], sort=False)}
    positions = ticks.groupby(["adapter", "process"], sort=False).indices
    tick_values = ticks["tick"].to_numpy(dtype=np.int64)
    for key, rows in positions.items():
        group = by_key.get(key)
        if group is None:
            continue
        bins = group["bin"].to_numpy(dtype=np.int64)
        order = np.argsort(bins)
        bins = bins[order]
        cumulative = np.vstack([np.zeros(len(names), dtype=np.int64),
                                np.cumsum(group[names].to_numpy(dtype=np.int64)[order], axis=0)])
        wanted = tick_values[rows]
        high = np.searchsorted(bins, wanted, side="left")
        low = np.searchsorted(bins, wanted - lookback, side="left")
        out[rows] = cumulative[high] - cumulative[low]
    return pd.DataFrame(out, columns=names, index=ticks.index)


def attack_events(counts: pd.DataFrame, labels: pd.DataFrame, gap: int) -> pd.DataFrame:
    """In-scope attack intervals per key ([start_bin, end_bin], grouped like the server) with the dominant in-scope
    label and its design type."""
    minutes = counts.loc[counts["n_in_scope"] > 0, ["adapter", "process", "bin"]]
    events = common.minute_intervals(minutes, gap)
    if not len(events):
        return events.assign(event_id=pd.Series(dtype=str), label_name=None, design_type=None)
    scope = labels[labels["label_class"] == common.IN_SCOPE]
    names, designs = [], []
    by_key = {key: group for key, group in scope.groupby(["adapter", "process"], sort=False)}
    for event in events.itertuples(index=False):
        group = by_key.get((event.adapter, event.process))
        inside = group[(group["bin"] >= event.start_bin) & (group["bin"] <= event.end_bin)] if group is not None else None
        if inside is None or not len(inside):
            names.append(None)
            designs.append(None)
            continue
        top = inside.groupby(["label_name", "design_type"], dropna=False)["rows"].sum().idxmax()
        names.append(top[0])
        designs.append(top[1] if isinstance(top[1], str) else None)
    events = events.assign(label_name=names, design_type=designs)
    events.insert(0, "event_id", [f"iot-{i}" for i in range(len(events))])
    return events


def _row_features(sample: pd.DataFrame, settings: Mapping) -> pd.DataFrame:
    numeric = settings["columns"]["numeric"]
    values = sample[[c if c != settings["columns"]["duration"] else "duration" for c in numeric]].astype("float64").copy()
    values.columns = ["duration_ms" if c == settings["columns"]["duration"] else c for c in numeric]
    values["duration_ms"] = values["duration_ms"] * 1000
    return values


def build_sets(reduced: Reduced, xp: Mapping, *, explicit_split: Mapping | None = None,
               frames: Sequence[str] = ("row", "window"), train_scope: str = common.MAIN_SCOPE) -> dict[str, common.ExternalSet]:
    """Window and row unit sets of one training scope. `normal_only`: models fit the training units labelled normal
    (window ticks with no attack row in [t-W, t), rows with a normal label) and the row centering medians come from
    those rows. The window key reference (server `key_reference`: median / MAD / expected count) and the sequence
    scaling still come from every training-day row, as the server builds them from what it collected — the server has
    no labels; this difference is reported (info `referenceFromAllRows`)."""
    settings = settings_of(xp)
    lookback, gap = settings["lookbackMinutes"], settings["eventGapMinutes"]
    counts, labels = reduced.counts, reduced.labels
    sample = _sample_keys(reduced.sample)
    split = split_days(counts, xp, explicit_split)
    ranges = {s: windows.day_bin_range(split[s]) for s in SEGMENTS}
    agg = aggregation(counts, sample)
    coverage = ta.training_coverage(agg)
    reference = windows.fit_reference(agg, coverage, ranges["train"], lookback)
    reference_keys = {(e["adapterType"], e["processId"]) for e in reference.table.values()
                      if e.get("median") is not None and e.get("expectedCountW") is not None
                      and e["expectedCountW"] >= dataset.MIN_EXPECTED_ARRIVALS_W}

    def in_ranges(bins: np.ndarray, segment: str) -> np.ndarray:
        mask = np.zeros(len(bins), dtype=bool)
        for first, until in ranges[segment]:
            mask |= (bins >= first) & (bins < until)
        return mask

    segment_keys = {s: set(map(tuple, counts.loc[in_ranges(counts["bin"].to_numpy(), s) & (counts["arrivals"] > 0).to_numpy(),
                                                 ["adapter", "process"]].drop_duplicates().to_numpy().tolist()))
                    for s in SEGMENTS}
    target = {s: reference_keys & segment_keys[s] for s in ("tune", "eval")}
    target["train"] = reference_keys
    events_all = attack_events(counts, labels, gap)
    events = {}
    for s in ("tune", "eval"):
        inside = in_ranges(events_all["start_bin"].to_numpy(dtype=np.int64), s) if len(events_all) else np.zeros(0, bool)
        chosen = events_all[inside] if len(events_all) else events_all
        keys = list(zip(chosen["adapter"], chosen["process"]))
        events[s] = chosen[np.fromiter((k in target[s] for k in keys), bool, len(keys))].reset_index(drop=True)
    days = {s: float(len(split[s])) for s in SEGMENTS}
    info_common = {"split": split, "days": days, "referenceKeys": len(reference_keys),
                   "targetKeys": {s: len(target[s]) for s in SEGMENTS},
                   "eventsAll": int(len(events_all)), "eventsOnTargetKeys": {s: int(len(events[s])) for s in events},
                   "eventDesignTypes": events_all["design_type"].value_counts(dropna=False).to_dict() if len(events_all) else {},
                   "elapsedP95": "estimated from the uniform row sample", "trainScope": train_scope,
                   "referenceFromAllRows": True, "verifiedWithRealZip": False}
    identity = reduced_identity(reduced)
    out = {}
    if "window" in frames:
        out["window"] = _window_set(agg, coverage, reference, ranges, counts, target, events, days, lookback, identity,
                                    info_common)
    if "row" in frames:
        out["row"] = _row_set(sample, settings, ranges, target, events, days, lookback, identity, info_common, train_scope)
    for item in out.values():
        item.train_scope = train_scope
    return out


def _window_set(agg, coverage, reference, ranges, counts, target, events, days, lookback, identity, info_common):
    bin_frame = windows.bin_table(agg)
    sequence_ref = windows.sequence_reference(bin_frame, ranges["train"])
    segments, info = {}, dict(info_common)
    all_keys = None
    for s in SEGMENTS:
        ticks = windows.segment_ticks(agg, coverage, reference, ranges[s])
        ready = ticks[ticks["not_ready"].isna()].reset_index(drop=True)
        keys = list(zip(ready["adapter"], ready["process"]))
        keep = np.fromiter((k in target[s] for k in keys), bool, len(keys))
        chosen = ready[keep].reset_index(drop=True)
        classes = window_class_counts(counts, chosen, lookback)
        label = (classes["n_in_scope"] > 0).to_numpy()
        excluded = ~label & ((classes["n_out_of_scope"] + classes["n_unmapped"]) > 0).to_numpy()
        table = chosen[["adapter", "process", "tick"]].assign(uid=np.arange(len(chosen), dtype=np.int64),
                                                              label=label.astype(np.int8), excluded=excluded,
                                                              category=np.where(label, "in_scope_window", "normal"))
        z = chosen[[f"{n}_z" for n in ta.FEATURE_NAMES]].to_numpy(dtype="float64")
        sequences = windows.sequence_matrix(bin_frame, chosen, sequence_ref, lookback)
        segments[s] = common.Segment({"features": z, "sequence": sequences}, table, chosen,
                                     {"referenceTable": reference.table})
        info[f"ticks_{s}"] = {"ready": int(len(ready)), "target": int(len(chosen)), "inScope": int(label.sum()),
                              "excluded": int(excluded.sum())}
        if s == "train":
            # trend_iforest_allkeys (sensitivity) reads the 6 window features only: no sequences for every key; its
            # window labels decide which ticks `normal_only` fits
            every = window_class_counts(counts, ready, lookback)
            every_label = (every["n_in_scope"] > 0).to_numpy()
            every_excluded = ~every_label & ((every["n_out_of_scope"] + every["n_unmapped"]) > 0).to_numpy()
            all_keys = common.Segment({"features": ready[[f"{n}_z" for n in ta.FEATURE_NAMES]].to_numpy(dtype="float64")},
                                      ready[["adapter", "process", "tick"]].assign(
                                          uid=np.arange(len(ready)), label=every_label.astype(np.int8),
                                          excluded=every_excluded, category="train"),
                                      ready, {"referenceTable": reference.table})
    return common.ExternalSet("iot_sfc", "all", "window", segments["train"], segments["tune"], segments["eval"], days,
                              lookback, events, identity, info, train_all_keys=all_keys)


def _row_set(sample, settings, ranges, target, events, days, lookback, identity, info_common, train_scope):
    start_bin = np.floor(sample["ts"].to_numpy(dtype="float64") / 60).astype(np.int64)
    duration = sample["duration"].to_numpy(dtype="float64")
    end_bin = np.where(np.isfinite(duration), np.floor((sample["ts"].to_numpy(dtype="float64") + np.nan_to_num(duration)) / 60),
                       start_bin).astype(np.int64)
    features = _row_features(sample, settings)
    keys = list(zip(sample["adapter"], sample["process"]))
    masks = {}
    for s in SEGMENTS:
        mask = np.zeros(len(sample), dtype=bool)
        for first, until in ranges[s]:
            mask |= (start_bin >= first) & (start_bin < until)
        if s != "train":  # training: every row (as the server trains); tuning / evaluation: rows of the target keys
            mask &= np.fromiter((k in target[s] for k in keys), bool, len(keys))
        masks[s] = mask
    fit = masks["train"].copy()
    if train_scope == "normal_only":  # centering medians from the rows the model fits
        fit &= (sample["label_class"].to_numpy() == common.NORMAL)
    train = features[fit]
    groups = sample.loc[fit, "adapter"]
    medians = train.groupby(groups.to_numpy()).median()
    overall = train.median().fillna(0.0)
    segments, info = {}, dict(info_common)
    for s in SEGMENTS:
        part = features[masks[s]]
        group = sample.loc[masks[s], "adapter"].to_numpy()
        center = medians.reindex(group).fillna(overall)
        center.index = part.index
        X = (part.fillna(center) - center).to_numpy(dtype="float64")
        classes = sample.loc[masks[s], "label_class"].to_numpy()
        table = pd.DataFrame({"adapter": group, "process": sample.loc[masks[s], "process"].to_numpy(),
                              "tick": end_bin[masks[s]] + 1, "uid": np.flatnonzero(masks[s]).astype(np.int64),
                              "label": (classes == common.IN_SCOPE).astype(np.int8),
                              "excluded": np.isin(classes, [common.OUT_OF_SCOPE, common.UNMAPPED]),
                              "category": sample.loc[masks[s], "label_name"].astype("object").fillna("normal").to_numpy()})
        meta = table[["adapter", "process", "tick", "uid"]].assign(end_bin=end_bin[masks[s]],
                                                                   elapsed_raw=part["duration_ms"].to_numpy(dtype="float64"),
                                                                   status="S")
        segments[s] = common.Segment({"row": X}, table, meta)
        info[f"rows_{s}"] = {"rows": int(masks[s].sum()), "inScope": int(table["label"].sum()),
                             "excluded": int(table["excluded"].sum())}
    return common.ExternalSet("iot_sfc", "all", "row", segments["train"], segments["tune"], segments["eval"], days,
                              lookback, events, identity, info)


def rq3_sample(reduced: Reduced, xp: Mapping, *, explicit_split: Mapping | None = None) -> dict:
    """RQ3 count sample (sudden spike): arrivals_5 (= arrivals in the 5 minutes before a tick, the server window value)
    at ticks whose 5-minute span lies inside an in-scope spike interval of the key (anomaly), and at ticks of the same
    keys with no attack row in that span (normal), each divided by the key's median arrivals_5 over normal ticks of
    the TRAINING days. Keys with a median of 0 are left out (counted). Labels are used: RQ3 fits nothing."""
    settings = settings_of(xp)
    counts = reduced.counts
    split = split_days(counts, xp, explicit_split)
    train_ranges = windows.day_bin_range(split["train"])
    events = attack_events(counts, reduced.labels, settings["eventGapMinutes"])
    spikes = events[events["design_type"].isin(["sudden_spike_count", "sudden_spike_count_elapsed"])] if len(events) else events
    anomaly, normal, dropped = [], [], 0
    attack_total = counts[[f"n_{c}" for c in (common.IN_SCOPE, common.OUT_OF_SCOPE, common.UNMAPPED)]].sum(axis=1)
    frame = counts.assign(attack=attack_total)
    for (adapter, process), group in spikes.groupby(["adapter", "process"]) if len(spikes) else []:
        rows = frame[(frame["adapter"] == adapter) & (frame["process"] == process)]
        five, attack5, ticks = _rolling5(rows)
        in_train = np.zeros(len(ticks), dtype=bool)
        for first, until in train_ranges:
            in_train |= (ticks > first) & (ticks <= until)
        clean = attack5 == 0
        base = np.median(five[clean & in_train]) if (clean & in_train).any() else 0.0
        if base <= 0:
            dropped += 1
            continue
        inside = np.zeros(len(ticks), dtype=bool)
        for event in group.itertuples(index=False):
            inside |= (ticks - 5 >= event.start_bin) & (ticks - 1 <= event.end_bin)
        anomaly.append(five[inside] / base)
        normal.append(five[clean] / base)
    return {"sudden_spike_count": {"anomaly": np.concatenate(anomaly) if anomaly else np.zeros(0),
                                   "normal": np.concatenate(normal) if normal else np.zeros(0),
                                   "info": {"source": "iot_sfc", "statistic": "arrivals_5 / key training normal median",
                                            "keys": int(len(anomaly)), "keysDroppedZeroMedian": dropped,
                                            "events": int(len(spikes))}}}


def _rolling5(rows: pd.DataFrame) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Dense per-minute arrivals of one key -> (arrivals in [t-5, t), attack rows in [t-5, t), t) for every tick t."""
    if not len(rows):
        return np.zeros(0), np.zeros(0), np.zeros(0, dtype=np.int64)
    first, last = int(rows["bin"].min()), int(rows["bin"].max())
    dense = np.zeros(last - first + 1)
    attack = np.zeros(last - first + 1)
    dense[rows["bin"].to_numpy(dtype=np.int64) - first] = rows["arrivals"].to_numpy(dtype="float64")
    attack[rows["bin"].to_numpy(dtype=np.int64) - first] = rows["attack"].to_numpy(dtype="float64")
    c = np.concatenate([[0.0], np.cumsum(dense)])
    a = np.concatenate([[0.0], np.cumsum(attack)])
    ticks = np.arange(first + ta.SHORT_WINDOW_BINS, last + 2, dtype=np.int64)
    high, low = ticks - first, ticks - first - ta.SHORT_WINDOW_BINS
    return c[high] - c[low], a[high] - a[low], ticks


def main(argv: Sequence[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("step", choices=("inspect", "estimate", "reduce"))
    parser.add_argument("--zip", type=Path, required=True)
    parser.add_argument("--out", type=Path)
    parser.add_argument("--label-column")
    parser.add_argument("--max-rows", type=int, help="quick wiring checks only: stop after about N rows")
    args = parser.parse_args(argv)
    xp = common.load_external_protocol()
    if args.step == "inspect":
        print(json.dumps(inspect(args.zip, xp), ensure_ascii=False, indent=1, default=str))
    elif args.step == "estimate":
        print(json.dumps(estimate(args.zip, xp, args.label_column), indent=1))
    else:
        if args.out is None:
            parser.error("--out is required for reduce")
        manifest = reduce(args.zip, args.out, xp, label_column=args.label_column, max_rows=args.max_rows)
        print(json.dumps({k: manifest.get(k) for k in ("status", "estimate", "derivedMB", "seconds", "totals")},
                         ensure_ascii=False, default=str))
        if manifest.get("status") != "ok":
            sys.exit(3)


if __name__ == "__main__":
    main()
