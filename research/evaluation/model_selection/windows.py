"""1-minute bins, window features, tick eligibility and interval grouping via `server/worker/trend_aggregation`.

The server module is imported (not copied). `aggregate_fast` builds the same `trend_aggregation.Aggregation`
vectorised for large frames; `tests/test_data_windows.py` checks it equals `trend_aggregation.aggregate_rows` and that
window values match `server/contracts/trend-aggregation-vectors.json`.
Batch path = no lateness (server: learning/evaluation batch paths use `apply_lateness=False`), no revisions (CSV rows).
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any, Iterable, Mapping, Sequence

import numpy as np
import pandas as pd

from . import _paths

_paths.ensure()
import trend_aggregation as ta  # noqa: E402

SOURCE_ID = "research"
SEQUENCE_CHANNELS = ("arrivals", "completions", "fail_rate", "elapsed_p95")
SEQUENCE_LOG = frozenset({"arrivals", "completions", "elapsed_p95"})
SEQUENCE_FLOOR = {"arrivals": 0.1, "completions": 0.1, "fail_rate": 0.01, "elapsed_p95": 0.05}


def _kst_text(value: Any) -> str | None:
    if value is None or (isinstance(value, float) and math.isnan(value)) or value is pd.NaT:
        return None
    return pd.Timestamp(value).isoformat()


def server_rows(frame: pd.DataFrame) -> Iterable[dict[str, Any]]:
    """Frame rows as `aggregate_rows` input (naive KST ISO strings, tz added by the server function)."""
    for adapter, process, start, end, status in zip(frame["adapterType"].astype("object"), frame["processId"].astype("object"),
                                                     frame["startTime"], frame["endTime"], frame["status"].astype("object")):
        yield {"adapter_type": adapter if isinstance(adapter, str) else None,
               "process_id": process if isinstance(process, str) else None,
               "start_time_raw": None if pd.isna(start) else _kst_text(start),
               "end_time_raw": None if pd.isna(end) else _kst_text(end),
               "status": status if isinstance(status, str) else None}


def aggregate_exact(frame: pd.DataFrame, source_id: str = SOURCE_ID) -> ta.Aggregation:
    """Reference path: the server function itself (slow; use for small frames and tests)."""
    return ta.aggregate_rows(server_rows(frame), source_id=source_id, apply_lateness=False)


def epoch_minutes(times: pd.Series) -> np.ndarray:
    """Naive KST times -> UTC epoch minutes (server `bin_of(parse_source_time(...))`). NaT -> min int64."""
    aware = times.dt.tz_localize(ta.TIMEZONE, ambiguous="raise", nonexistent="raise")
    nanos = aware.dt.tz_convert("UTC").dt.as_unit("ns").astype("int64").to_numpy()  # pandas 3 may infer 'us'/'ms'
    out = np.floor_divide(nanos, 60_000_000_000)
    out[times.isna().to_numpy()] = np.iinfo(np.int64).min
    return out


def aggregate_fast(frame: pd.DataFrame, source_id: str = SOURCE_ID) -> ta.Aggregation:
    """Vectorised equivalent of `aggregate_rows(..., apply_lateness=False)` for rows without execution_id."""
    missing = np.iinfo(np.int64).min
    if not len(frame):
        return ta.Aggregation({}, {}, 0, [])
    adapter = frame["adapterType"].astype("object")
    process = frame["processId"].astype("object")
    has_key = adapter.map(lambda v: isinstance(v, str) and v.strip() not in ("", "\\N")) & \
        process.map(lambda v: isinstance(v, str) and v.strip() not in ("", "\\N"))
    start_bin, end_bin = epoch_minutes(frame["startTime"]), epoch_minutes(frame["endTime"])
    has_start, has_end = start_bin != missing, end_bin != missing
    rejected: dict[str, int] = {}
    if (~has_key).sum():
        rejected[ta.REJECT_KEY_MISSING] = int((~has_key).sum())
    no_time = has_key.to_numpy() & ~has_start & ~has_end
    if no_time.sum():
        rejected[ta.REJECT_TIME_UNPARSEABLE] = int(no_time.sum())
    keep = has_key.to_numpy() & (has_start | has_end)
    elapsed = (frame["endTime"] - frame["startTime"]).dt.total_seconds().to_numpy() * 1000
    elapsed_ok = has_start & has_end & (np.nan_to_num(elapsed, nan=-1) >= 0)
    codes, uniques = pd.factorize(pd.Series(list(zip(adapter, process)), index=frame.index))
    key_list = [(source_id, *item) for item in uniques]
    bins: dict[ta.Key, dict[int, ta.BinCounts]] = {}

    def item(code: int, index_bin: int) -> ta.BinCounts:
        return bins.setdefault(key_list[code], {}).setdefault(int(index_bin), ta.BinCounts())

    sel = keep & has_start
    pairs, numbers = np.unique(np.stack([codes[sel], start_bin[sel]], axis=1), axis=0, return_counts=True)
    for (code, index_bin), number in zip(pairs.tolist(), numbers.tolist()):
        item(code, index_bin).arrivals += number
    completion_bin = np.where(has_end, end_bin, start_bin)[keep]
    failed = (frame["status"].astype("object") == ta.FAILED_STATUS).to_numpy()[keep]
    values = np.where(elapsed_ok, elapsed, np.nan)[keep]
    code_kept = codes[keep]
    order = np.lexsort((values, completion_bin, code_kept))  # NaN sorts last within a bin
    code_sorted, bin_sorted = code_kept[order], completion_bin[order]
    failed_sorted, values_sorted = failed[order], values[order]
    boundary = np.flatnonzero((np.diff(code_sorted) != 0) | (np.diff(bin_sorted) != 0)) + 1
    starts = np.concatenate([[0], boundary])
    ends = np.concatenate([boundary, [len(order)]])
    for begin, end in zip(starts.tolist(), ends.tolist()):
        target = item(int(code_sorted[begin]), int(bin_sorted[begin]))
        target.completions += end - begin
        target.failures += int(failed_sorted[begin:end].sum())
        chunk = values_sorted[begin:end]
        target.elapsed_ms.extend(chunk[~np.isnan(chunk)].tolist())
    for counts in bins.values():
        for entry in counts.values():
            entry.elapsed_ms.sort()
    return ta.Aggregation(bins, rejected, len(frame), [])


def bin_table(aggregation: ta.Aggregation) -> pd.DataFrame:
    """Long table (adapter, process, bin, arrivals, completions, failures, fail_rate, elapsed_p50, elapsed_p95)."""
    records = []
    for key, counts in aggregation.bins.items():
        for index_bin, item in counts.items():
            records.append((key[1], key[2], index_bin, item.arrivals, item.completions, item.failures,
                            item.failures / item.completions if item.completions else np.nan,
                            ta.quantile(item.elapsed_ms, .5), ta.quantile(item.elapsed_ms, .95)))
    table = pd.DataFrame(records, columns=["adapter", "process", "bin", "arrivals", "completions", "failures", "fail_rate",
                                           "elapsed_p50", "elapsed_p95"])
    return table.astype({"elapsed_p50": "float64", "elapsed_p95": "float64"}).sort_values(["adapter", "process", "bin"],
                                                                                         ignore_index=True)


def series_by_key(aggregation: ta.Aggregation) -> dict[ta.Key, ta.KeySeries]:
    return {key: ta.KeySeries(counts) for key, counts in aggregation.bins.items() if any(c.active for c in counts.values())}


def active_bins(series: ta.KeySeries, first: int, until: int) -> int:
    return series.total("active", first, until)


def day_bin_range(days: Sequence[str]) -> list[tuple[int, int]]:
    """KST calendar days -> list of [first, until) bins (one per day)."""
    ranges = []
    for day in days:
        start = pd.Timestamp(day).tz_localize(ta.TIMEZONE).tz_convert("UTC")
        first = int(start.value // 60_000_000_000)
        ranges.append((first, first + 1440))
    return ranges


@dataclass
class Reference:
    """Key reference table fitted on the training segment (same function as the server `_key_reference_table`)."""
    table: dict[str, dict[str, Any]]
    lookback: int
    fit_ticks: int


def candidate_ticks_in(series: ta.KeySeries, coverage: ta.Coverage, ranges: Sequence[tuple[int, int]], lookback: int) -> list[int]:
    """Ticks t with the whole window [t-W, t) confirmed, t in a segment range (t-1 inside the range), after first activity + W."""
    if series.first_active is None:
        return []
    ticks = []
    for first, until in ranges:
        for tick in range(max(first + 1, series.first_active + lookback), until + 1):
            if coverage.covers(tick - lookback, tick):
                ticks.append(tick)
    return ticks


def fit_reference(aggregation: ta.Aggregation, coverage: ta.Coverage, train_ranges: Sequence[tuple[int, int]],
                  lookback: int = ta.DEFAULT_LOOKBACK_MINUTES) -> Reference:
    series = series_by_key(aggregation)
    table, total = {}, 0
    for key, item in sorted(series.items()):
        ticks = candidate_ticks_in(item, coverage, train_ranges, lookback)
        windows = [ta.window_values(item, tick, lookback) for tick in ticks]
        active = sum(item.total("active", first, until) for first, until in train_ranges)
        if not windows and not active:
            continue
        total += len(windows)
        table[ta.key_id(key[1], key[2])] = ta.key_reference(key[1], key[2], [ta.transform(w.values) for w in windows],
                                                            [w.values["arrivals_w"] for w in windows], active)
    return Reference(table, lookback, total)


def segment_ticks(aggregation: ta.Aggregation, coverage: ta.Coverage, reference: Reference,
                  ranges: Sequence[tuple[int, int]], *, keys: Iterable[ta.Key] | None = None) -> pd.DataFrame:
    """All candidate ticks of a segment with server `tick_status` and window values (raw and key z).
    History rule: window start >= the key's first activity (Trainer batch rule)."""
    series = series_by_key(aggregation)
    wanted = set(keys) if keys is not None else None
    records = []
    for key, item in sorted(series.items()):
        if wanted is not None and key not in wanted:
            continue
        ref = reference.table.get(ta.key_id(key[1], key[2]))
        for tick in candidate_ticks_in(item, coverage, ranges, reference.lookback):
            window = ta.window_values(item, tick, reference.lookback)
            status = ta.tick_status(covered=True, reference=ref, history_ok=tick - reference.lookback >= item.first_active,
                                    arrivals_w=window.values["arrivals_w"])
            transformed = ta.transform(window.values)
            z = ta.normalize(transformed, ref) if status is None else [np.nan] * len(ta.FEATURE_NAMES)
            records.append((key[1], key[2], tick, None if status is None else status.cause,
                            *[window.values[name] for name in ta.FEATURE_NAMES], *z))
    columns = ["adapter", "process", "tick", "not_ready", *ta.FEATURE_NAMES, *[f"{n}_z" for n in ta.FEATURE_NAMES]]
    return pd.DataFrame(records, columns=columns)


def sequence_reference(bins: pd.DataFrame, train_ranges: Sequence[tuple[int, int]]) -> dict[tuple[str, str], dict[str, tuple[float, float]]]:
    """Per key and channel: (median, MAD) of the transformed 1-minute values on active training bins."""
    in_train = np.zeros(len(bins), dtype=bool)
    for first, until in train_ranges:
        in_train |= (bins["bin"] >= first).to_numpy() & (bins["bin"] < until).to_numpy()
    frame = bins[in_train]
    result: dict[tuple[str, str], dict[str, tuple[float, float]]] = {}
    for key, group in frame.groupby(["adapter", "process"], sort=True):
        entry = {}
        for channel in SEQUENCE_CHANNELS:
            values = group[channel].to_numpy(dtype="float64")
            values = values[~np.isnan(values)]
            if channel in SEQUENCE_LOG:
                values = np.log1p(values)
            if len(values):
                center = float(np.median(values))
                entry[channel] = (center, float(np.median(np.abs(values - center))))
        result[key] = entry
    return result


def sequence_input(bins: pd.DataFrame, ticks: pd.DataFrame, reference: Mapping[tuple[str, str], Mapping[str, tuple[float, float]]],
                   lookback: int = ta.DEFAULT_LOOKBACK_MINUTES) -> np.ndarray:
    """T3/T4 input: for each tick row (adapter, process, tick) the previous W one-minute bins x 4 channels as key z
    ((x - median) / max(1.4826 MAD, floor), clipped to +-10). Missing bins = 0 arrivals/completions; missing
    fail_rate/elapsed (no completions) = 0 (neutral). Shape (n_ticks, W, 4)."""
    out = np.zeros((len(ticks), lookback, len(SEQUENCE_CHANNELS)), dtype=np.float32)
    indexed = {key: group.set_index("bin") for key, group in bins.groupby(["adapter", "process"], sort=False)}
    for row_number, (adapter, process, tick) in enumerate(zip(ticks["adapter"], ticks["process"], ticks["tick"])):
        group = indexed.get((adapter, process))
        ref = reference.get((adapter, process), {})
        span = range(int(tick) - lookback, int(tick))
        block = group.reindex(span) if group is not None else pd.DataFrame(index=span, columns=list(SEQUENCE_CHANNELS))
        for position, channel in enumerate(SEQUENCE_CHANNELS):
            values = block[channel].to_numpy(dtype="float64")
            if channel in ("arrivals", "completions"):
                values = np.nan_to_num(values, nan=0.0)
            if channel in SEQUENCE_LOG:
                values = np.log1p(values)
            if channel not in ref:
                continue
            center, mad = ref[channel]
            z = (values - center) / max(ta.MAD_SCALE * mad, SEQUENCE_FLOOR[channel])
            out[row_number, :, position] = np.clip(np.nan_to_num(z, nan=0.0), -ta.Z_CLIP, ta.Z_CLIP)
    return out


def group_alerts(alerts: pd.DataFrame, *, end_tick: int | None = None) -> pd.DataFrame:
    """Alerts (adapter, process, tick) -> server intervals per key (`group_intervals`, gap 10 min)."""
    records = []
    for (adapter, process), group in alerts.groupby(["adapter", "process"], sort=True):
        ticks = sorted({int(t) for t in group["tick"]})
        for interval in ta.group_intervals([(t, ta.TICK_ANOMALY) for t in ticks], end_tick=end_tick):
            records.append((adapter, process, interval.first_tick, interval.last_anomaly_tick, interval.anomaly_count))
    return pd.DataFrame(records, columns=["adapter", "process", "first_tick", "last_tick", "alerts"])


NON_NORMAL_STATUSES = ("N", "F", "P", "Z", "H")


def failure_window_flag(frame: pd.DataFrame, ticks: pd.DataFrame, lookback: int = ta.DEFAULT_LOOKBACK_MINUTES) -> np.ndarray:
    """True for (key, tick) whose window [t-W, t) touches at least one non-S row (N/F/P/Z/H): a row spans its START
    minute to its END minute (START only when END is missing, END only when START is missing), because the server puts
    arrivals at START and completions/failures/elapsed at END. Pass ALL rows before injection (including the previous
    day, whose rows fall in the first W minutes' windows), not just the evaluation segment.
    Used as an exclusion mask in `metrics` (units that are neither clean normal nor an injected event)."""
    status = frame["status"].astype("object")
    bad = frame[status.isin(NON_NORMAL_STATUSES).to_numpy()]
    out = np.zeros(len(ticks), dtype=bool)
    if not len(bad) or not len(ticks):
        return out
    missing = np.iinfo(np.int64).min
    first = epoch_minutes(bad["startTime"])
    last = epoch_minutes(bad["endTime"])
    first = np.where(first == missing, last, first)
    last = np.where(last == missing, first, np.maximum(last, first))
    keep = first != missing
    keys = list(zip(bad["adapterType"].astype("object")[keep], bad["processId"].astype("object")[keep]))
    spans: dict = {}
    for key, a, b in zip(keys, first[keep], last[keep]):
        spans.setdefault(key, []).append((int(a), int(b)))
    prepared = {}
    for key, items in spans.items():
        items.sort()
        starts = np.asarray([a for a, _ in items], dtype=np.int64)
        running_end = np.maximum.accumulate(np.asarray([b for _, b in items], dtype=np.int64))
        prepared[key] = (starts, running_end)
    tick_values = ticks["tick"].to_numpy(dtype=np.int64)
    for position, key in enumerate(zip(ticks["adapter"], ticks["process"])):
        item = prepared.get(key)
        if item is None:
            continue
        starts, running_end = item
        tick = tick_values[position]
        count = np.searchsorted(starts, tick, side="left")  # rows starting before t
        out[position] = count > 0 and running_end[count - 1] >= tick - lookback  # ... and still running at t-W or later
    return out
