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


KeyRanges = Mapping[tuple[str, str], Sequence[tuple[int, int]]]


def _ranges_of(key: tuple[str, str], ranges: Sequence[tuple[int, int]], key_ranges: KeyRanges | None):
    """Tick ranges of one key: the segment's day ranges, or the key's own ranges when the segment has them
    (`key_tick_ranges`; a key missing there has none)."""
    return ranges if key_ranges is None else key_ranges.get(key, ())


def day_runs(days: Iterable[str]) -> list[list[str]]:
    """Sorted KST days grouped into runs of consecutive calendar days."""
    runs: list[list[str]] = []
    for day in sorted(set(days)):
        if runs and pd.Timestamp(day) - pd.Timestamp(runs[-1][-1]) == pd.Timedelta(days=1):
            runs[-1].append(day)
        else:
            runs.append([day])
    return runs


def is_concatenated(days: Sequence[str]) -> bool:
    """True when the days of one segment are not a single run of consecutive days (date concatenation)."""
    return len(day_runs(days)) > 1


def key_tick_ranges(aggregation: ta.Aggregation, segment_days: Sequence[str], loaded_days: Iterable[str],
                    lookback: int) -> dict[tuple[str, str], list[tuple[int, int]]]:
    """Per key, the tick ranges of a concatenated segment (`is_concatenated`; README "날짜 이어 붙이기"): inside each run of
    consecutive LOADED days, a key's ticks start once the whole window follows its first active minute of that run and
    end one minute after its last active minute of that run. A key with no activity in a run has no tick on that run's
    segment days — otherwise the global coverage (any key active) would score its switched-off days as 0-arrival
    windows. Same (first, until] convention as `day_bin_range`."""
    runs = day_runs(loaded_days)
    run_of = {day: run for run in runs for day in run}
    segment_days = sorted(day for day in segment_days if day in run_of)  # a day without any row read has no tick
    spans = {}
    for run in {tuple(run_of[day]) for day in segment_days}:
        (low, _), = day_bin_range([run[0]])
        (_, high), = day_bin_range([run[-1]])
        spans[run] = (low, high)
    out: dict[tuple[str, str], list[tuple[int, int]]] = {}
    for key, counts in aggregation.bins.items():
        active = np.sort(np.fromiter((index for index, item in counts.items() if item.active), np.int64))
        for day in segment_days:
            low, high = spans[tuple(run_of[day])]
            inside = active[(active >= low) & (active < high)]
            if not len(inside):
                continue
            (day_first, day_until), = day_bin_range([day])
            first, until = max(day_first, int(inside[0]) + lookback - 1), min(day_until, int(inside[-1]) + 1)
            if first < until:
                out.setdefault((key[1], key[2]), []).append((first, until))
    return out


def fit_reference(aggregation: ta.Aggregation, coverage: ta.Coverage, train_ranges: Sequence[tuple[int, int]],
                  lookback: int = ta.DEFAULT_LOOKBACK_MINUTES, *, key_ranges: KeyRanges | None = None) -> Reference:
    """`key_ranges` (concatenated training segment): only the ticks; the reference's active-minute count stays on the
    day ranges."""
    series = series_by_key(aggregation)
    table, total = {}, 0
    for key, item in sorted(series.items()):
        ticks = candidate_ticks_in(item, coverage, _ranges_of((key[1], key[2]), train_ranges, key_ranges), lookback)
        windows = [ta.window_values(item, tick, lookback) for tick in ticks]
        active = sum(item.total("active", first, until) for first, until in train_ranges)
        if not windows and not active:
            continue
        total += len(windows)
        table[ta.key_id(key[1], key[2])] = ta.key_reference(key[1], key[2], [ta.transform(w.values) for w in windows],
                                                            [w.values["arrivals_w"] for w in windows], active)
    return Reference(table, lookback, total)


def segment_ticks(aggregation: ta.Aggregation, coverage: ta.Coverage, reference: Reference,
                  ranges: Sequence[tuple[int, int]], *, keys: Iterable[ta.Key] | None = None,
                  only: Mapping[tuple[str, str], Iterable[int]] | None = None,
                  key_ranges: KeyRanges | None = None) -> pd.DataFrame:
    """All candidate ticks of a segment with server `tick_status` and window values (raw and key z).
    History rule: window start >= the key's first activity (Trainer batch rule).
    `only` = {(adapter, process): ticks}: compute just these ticks (still subject to the candidate rule) — used to
    recompute the ticks an injection touched without redoing the whole segment."""
    series = series_by_key(aggregation)
    wanted = set(keys) if keys is not None else None
    selected = {key: set(int(t) for t in ticks) for key, ticks in only.items()} if only is not None else None
    records = []
    for key, item in sorted(series.items()):
        if wanted is not None and key not in wanted:
            continue
        if selected is not None and (key[1], key[2]) not in selected:
            continue
        chosen = selected[(key[1], key[2])] if selected is not None else None
        ref = reference.table.get(ta.key_id(key[1], key[2]))
        for tick in candidate_ticks_in(item, coverage, _ranges_of((key[1], key[2]), ranges, key_ranges), reference.lookback):
            if chosen is not None and tick not in chosen:
                continue
            window = ta.window_values(item, tick, reference.lookback)
            status = ta.tick_status(covered=True, reference=ref, history_ok=tick - reference.lookback >= item.first_active,
                                    arrivals_w=window.values["arrivals_w"])
            transformed = ta.transform(window.values)
            z = ta.normalize(transformed, ref) if status is None else [np.nan] * len(ta.FEATURE_NAMES)
            records.append((key[1], key[2], tick, None if status is None else status.cause,
                            *[window.values[name] for name in ta.FEATURE_NAMES], *z))
    columns = ["adapter", "process", "tick", "not_ready", *ta.FEATURE_NAMES, *[f"{n}_z" for n in ta.FEATURE_NAMES]]
    return pd.DataFrame(records, columns=columns)


def ticks_after_change(aggregation: ta.Aggregation, first_active: Mapping[tuple[str, str], int | None],
                       coverage: ta.Coverage, reference: Reference, ranges: Sequence[tuple[int, int]],
                       wanted: Mapping[tuple[str, str], Iterable[int]], *,
                       key_ranges: KeyRanges | None = None) -> pd.DataFrame:
    """Same rows as `segment_ticks` for the requested (key, tick) pairs of a CHANGED aggregation (an injected subset of
    keys). The candidate rule uses the keys' first activity of the clean data (`first_active`), the clean coverage and
    the training reference, so the only thing that differs from the clean ticks is the window content.
    A requested key with no bins left in the changed aggregation (e.g. a quiet key whose few rows near the event were all
    removed) is computed on empty bins (0 arrivals), not dropped: its ticks still exist in the full recompute."""
    records = []
    by_key = {(adapter, process): counts for (_, adapter, process), counts in aggregation.bins.items()}
    for adapter, process in sorted(wanted):
        ticks = wanted[(adapter, process)]
        first = first_active.get((adapter, process))
        if first is None:
            continue
        series = ta.KeySeries(by_key.get((adapter, process), {}))
        ref = reference.table.get(ta.key_id(adapter, process))
        own = _ranges_of((adapter, process), ranges, key_ranges)
        inside = [t for t in sorted(set(int(t) for t in ticks))
                  if t >= first + reference.lookback and any(a < t <= b for a, b in own)
                  and coverage.covers(t - reference.lookback, t)]
        for tick in inside:
            window = ta.window_values(series, tick, reference.lookback)
            status = ta.tick_status(covered=True, reference=ref, history_ok=tick - reference.lookback >= first,
                                    arrivals_w=window.values["arrivals_w"])
            transformed = ta.transform(window.values)
            z = ta.normalize(transformed, ref) if status is None else [np.nan] * len(ta.FEATURE_NAMES)
            records.append((adapter, process, tick, None if status is None else status.cause,
                            *[window.values[name] for name in ta.FEATURE_NAMES], *z))
    columns = ["adapter", "process", "tick", "not_ready", *ta.FEATURE_NAMES, *[f"{n}_z" for n in ta.FEATURE_NAMES]]
    return pd.DataFrame(records, columns=columns)


def changed_bins(before: ta.Aggregation, after: ta.Aggregation) -> dict[tuple[str, str], list[int]]:
    """Per key the minute bins whose counts/elapsed differ between two aggregations (missing = empty bin)."""
    out: dict[tuple[str, str], list[int]] = {}
    empty = ta.BinCounts()
    for key in set(before.bins) | set(after.bins):
        a, b = before.bins.get(key, {}), after.bins.get(key, {})
        diff = [index for index in set(a) | set(b) if a.get(index, empty) != b.get(index, empty)]
        if diff:
            out[(key[1], key[2])] = sorted(diff)
    return out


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


def _channel_z(values: np.ndarray, channel: str, ref: Mapping[str, tuple[float, float]]) -> np.ndarray | None:
    if channel in ("arrivals", "completions"):
        values = np.nan_to_num(values, nan=0.0)
    if channel in SEQUENCE_LOG:
        values = np.log1p(values)
    if channel not in ref:
        return None
    center, mad = ref[channel]
    z = (values - center) / max(ta.MAD_SCALE * mad, SEQUENCE_FLOOR[channel])
    return np.clip(np.nan_to_num(z, nan=0.0), -ta.Z_CLIP, ta.Z_CLIP)


def sequence_matrix(bins: pd.DataFrame, ticks: pd.DataFrame,
                    reference: Mapping[tuple[str, str], Mapping[str, tuple[float, float]]],
                    lookback: int = ta.DEFAULT_LOOKBACK_MINUTES) -> np.ndarray:
    """Vectorised `sequence_input` (same values; `tests` compare them): one dense per-key array over the needed
    minutes, then fancy indexing. Shape (n_ticks, W, 4), float32."""
    out = np.zeros((len(ticks), lookback, len(SEQUENCE_CHANNELS)), dtype=np.float32)
    if not len(ticks):
        return out
    by_key = {key: group for key, group in bins.groupby(["adapter", "process"], sort=False)}
    tick_values = ticks["tick"].to_numpy(dtype=np.int64)
    positions = ticks.groupby(["adapter", "process"], sort=False).indices
    for key, rows in positions.items():
        ref = reference.get(key, {})
        wanted = tick_values[rows]
        low, high = int(wanted.min()) - lookback, int(wanted.max())
        dense = pd.DataFrame(np.nan, index=pd.RangeIndex(low, high), columns=list(SEQUENCE_CHANNELS))
        group = by_key.get(key)
        if group is not None:
            inside = group[(group["bin"] >= low) & (group["bin"] < high)]
            dense.loc[inside["bin"].to_numpy(), list(SEQUENCE_CHANNELS)] = inside[list(SEQUENCE_CHANNELS)].to_numpy(dtype="float64")
        index = (wanted - lookback - low)[:, None] + np.arange(lookback)[None, :]
        for position, channel in enumerate(SEQUENCE_CHANNELS):
            z = _channel_z(dense[channel].to_numpy(dtype="float64"), channel, ref)
            if z is not None:
                out[rows, :, position] = z[index]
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


def row_minute_span(frame: pd.DataFrame) -> tuple[np.ndarray, np.ndarray]:
    """Minutes a row touches in the server binning: arrivals at START, completions at END. Span = the smaller to the
    larger of the two minutes (an END minute before the START minute still counts), the one present when the other is
    missing; both missing -> min int64."""
    missing = np.iinfo(np.int64).min
    first = epoch_minutes(frame["startTime"])
    last = epoch_minutes(frame["endTime"])
    both = (first != missing) & (last != missing)
    low = np.where(both, np.minimum(first, last), np.where(first == missing, last, first))
    high = np.where(both, np.maximum(first, last), low)
    return low, high


def end_before_start_minute(frame: pd.DataFrame, *, non_normal_only: bool = True) -> int:
    """Rows whose END minute is earlier than their START minute (count only; review advice 1 of the 3rd check)."""
    rows = frame
    if non_normal_only:
        rows = frame[frame["status"].astype("object").isin(NON_NORMAL_STATUSES).to_numpy()]
    missing = np.iinfo(np.int64).min
    start, end = epoch_minutes(rows["startTime"]), epoch_minutes(rows["endTime"])
    return int(((start != missing) & (end != missing) & (end < start)).sum())


def failure_window_flag(frame: pd.DataFrame, ticks: pd.DataFrame, lookback: int = ta.DEFAULT_LOOKBACK_MINUTES, *,
                        reasons: tuple[str, ...] = ("status", "transaction")) -> np.ndarray:
    """True for (key, tick) whose window [t-W, t) touches at least one real-failure row: a non-S row (N/F/P/Z/H,
    reason `status`) or a row whose transaction the transaction-failure hard rule marks failed (column `tx_failed`,
    reason `transaction`; absent column = none). A row spans the smaller to the larger of its START and END minutes
    (`row_minute_span`; START only when END is missing), because the server puts arrivals at START and
    completions/failures/elapsed at END. Pass ALL rows before injection (including the previous day, whose rows fall in
    the first W minutes' windows), not just the evaluation segment — injected rows are never a real failure.
    Used as an exclusion mask in `metrics` (units that are neither clean normal nor an injected event)."""
    status = frame["status"].astype("object")
    mask = status.isin(NON_NORMAL_STATUSES).to_numpy() if "status" in reasons else np.zeros(len(frame), dtype=bool)
    if "transaction" in reasons and "tx_failed" in frame:
        mask = mask | frame["tx_failed"].fillna(False).to_numpy(dtype=bool)
    bad = frame[mask]
    out = np.zeros(len(ticks), dtype=bool)
    if not len(bad) or not len(ticks):
        return out
    first, last = row_minute_span(bad)
    keep = first != np.iinfo(np.int64).min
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
