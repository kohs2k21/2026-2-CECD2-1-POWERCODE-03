"""Split, input A vs server feature_fit, window path vs server trend_aggregation (functions and contract vectors)."""
import json
import math
from datetime import datetime

import numpy as np
import pandas as pd
import pytest

from research.evaluation.model_selection import _paths, data, windows
from research.evaluation.model_selection.tests.fixtures import process_frame

_paths.ensure()
import feature_fit  # noqa: E402
import trend_aggregation as ta  # noqa: E402

FIELDS = json.loads((_paths.CONTRACTS / "ml-feature-fields.json").read_text(encoding="utf-8"))["fields"]


def test_split_assigns_dates_and_rejects_overlap():
    frame = process_frame(minutes=3, extras=False)
    frame.loc[frame.index[:4], "startTime"] = pd.Timestamp("2000-01-04 10:00:00")
    frame["day"] = frame["startTime"].dt.strftime("%Y-%m-%d")
    frame.loc[frame.index[-1], "startTime"] = pd.NaT
    segment = data.assign_segments(frame, {"train": ["2000-01-03"], "eval": ["2000-01-04"]})
    assert (segment.iloc[:4] == "eval").all()
    assert segment.iloc[-1] == "no_start"
    assert set(segment.iloc[4:-1]) == {"train"}
    with pytest.raises(ValueError, match="split_date_in_two_segments"):
        data.validate_split({"train": ["2000-01-03"], "eval": ["2000-01-03"]})
    unused = data.assign_segments(frame, {"train": ["2000-01-05"], "eval": ["2000-01-06"]})
    assert set(unused.iloc[:-1]) == {"unused"}


def _server_raw(row):
    def iso(value):
        return None if pd.isna(value) else pd.Timestamp(value).isoformat()
    return {"adapter_type": row.adapterType, "total_count": None if pd.isna(row.totalCount) else row.totalCount,
            "success_count": None if pd.isna(row.successCount) else row.successCount,
            "error_count": None if pd.isna(row.errorCount) else row.errorCount,
            "retry_count": None if pd.isna(row.retryCount) else row.retryCount,
            "start_time_raw": iso(row.startTime), "end_time_raw": iso(row.endTime)}


def test_input_a_equals_server_feature_fit():
    frame = process_frame(minutes=4, extras=True)
    frame = frame[frame["adapterType"].notna()]
    train = pd.Series(np.arange(len(frame)) % 3 != 0, index=frame.index)
    matrix, state = data.input_a(frame, train)
    definitions = [{"name": field["key"], "expression": {"op": "group_centered", "groupBy": "P.adapter_type",
                                                         "value": field["expression"]}} for field in FIELDS]
    rows = [{"raw": _server_raw(r)} for r in frame.itertuples(index=False)]
    fit_state = feature_fit.fit_features(definitions, [rows[i] for i in np.flatnonzero(train.to_numpy())], snapshot_id="t")
    compared = 0
    for position, (index, raw) in enumerate(zip(frame.index, rows)):
        values, missing = feature_fit.transform(definitions, raw["raw"], fit_state)
        if missing:
            assert index not in matrix.index
            continue
        compared += 1
        for name in data.ROW_FEATURES_A:
            assert math.isclose(float(values[name]), float(matrix.loc[index, name]), rel_tol=1e-12, abs_tol=1e-9), (index, name)
    assert compared == len(matrix) and compared > 10
    assert state["droppedIncomplete"] >= 1


def test_fast_aggregation_equals_server_aggregate_rows():
    frame = process_frame(minutes=15, per_minute=3, extras=True)
    exact = windows.aggregate_exact(frame)
    fast = windows.aggregate_fast(frame)
    assert fast.rejected == exact.rejected
    assert fast.row_count == exact.row_count
    assert fast.bins == exact.bins


def _vector_bins(case):
    base = ta.bin_of(datetime.fromisoformat(case["baseBin"]))
    return base, {base + item["offset"]: ta.BinCounts(item["arrivals"], item["completions"], item["failures"],
                                                     sorted(float(v) for v in item["elapsedMs"])) for item in case["bins"]}


def test_segment_ticks_reproduce_contract_window_vectors():
    vectors = json.loads((_paths.CONTRACTS / "trend-aggregation-vectors.json").read_text(encoding="utf-8"))
    checked = skipped = 0
    for case in vectors["windows"]:
        base, counts = _vector_bins(case)
        tick = base + case["tickOffset"]
        aggregation = ta.Aggregation({("research", "A", "P"): counts}, {}, 0)
        reference = windows.Reference({}, case["lookbackMinutes"], 0)
        coverage = ta.Coverage(tick - case["lookbackMinutes"] - 100, tick + 1)
        ticks = windows.segment_ticks(aggregation, coverage, reference, [(tick - 1, tick)])
        row = ticks[ticks["tick"] == tick]
        first_active = min(index for index, item in counts.items() if item.active) if counts else None
        if row.empty:  # only a tick before first activity + W may be missing (not a candidate in the batch path)
            assert first_active is None or tick < first_active + case["lookbackMinutes"], case["name"]
            skipped += 1
            continue
        for name in ta.FEATURE_NAMES:
            expected = case["expected"]["values"][name]
            got = row.iloc[0][name]
            if expected is None:
                assert got is None or (isinstance(got, float) and math.isnan(got))
            else:
                assert math.isclose(got, expected, abs_tol=1e-9), (case["name"], name)
        assert row.iloc[0]["not_ready"] == ta.NEW_KEY  # empty reference table -> new_key, as the server rule says
        checked += 1
    assert checked + skipped == len(vectors["windows"]) and checked >= 1


def test_reference_and_status_follow_server_rules():
    frame = process_frame(minutes=150, per_minute=6, extras=False)
    aggregation = windows.aggregate_fast(frame)
    coverage = ta.training_coverage(aggregation)
    first = min(aggregation.active_bins())
    reference = windows.fit_reference(aggregation, coverage, [(first, first + 100)], 30)
    entry = reference.table[ta.key_id("DB.READER", "P_A")]
    assert entry["activeBins"] == 100 and entry["median"] is not None
    ticks = windows.segment_ticks(aggregation, coverage, reference, [(first + 100, first + 150)])
    assert len(ticks) and ticks["not_ready"].isna().all()
    sample = ticks.iloc[0]
    series = windows.series_by_key(aggregation)[("research", "DB.READER", "P_A")] if sample["adapter"] == "DB.READER" else \
        windows.series_by_key(aggregation)[("research", sample["adapter"], sample["process"])]
    window = ta.window_values(series, int(sample["tick"]), 30)
    z = ta.normalize(ta.transform(window.values), reference.table[ta.key_id(sample["adapter"], sample["process"])])
    assert np.allclose([sample[f"{n}_z"] for n in ta.FEATURE_NAMES], z)
    short = windows.fit_reference(aggregation, coverage, [(first, first + 50)], 30)
    assert short.table[ta.key_id("DB.READER", "P_A")]["median"] is None  # < 60 active bins


def test_sequence_input_shape_and_neutral_values():
    frame = process_frame(minutes=90, per_minute=6, extras=False)
    aggregation = windows.aggregate_fast(frame)
    bins = windows.bin_table(aggregation)
    first = int(bins["bin"].min())
    reference = windows.sequence_reference(bins, [(first, first + 60)])
    ticks = pd.DataFrame({"adapter": ["DB.READER", "DB.READER"], "process": ["P_A", "P_A"], "tick": [first + 70, first + 10_000]})
    sequences = windows.sequence_input(bins, ticks, reference, 30)
    assert sequences.shape == (2, 30, 4)
    assert np.isfinite(sequences).all() and np.abs(sequences).max() <= 10
    # far future: no bins -> zero arrivals/completions (log1p 0 far below median -> negative z), rate/elapsed neutral 0
    assert (sequences[1, :, 0] < 0).all() and (sequences[1, :, 3] == 0).all()


def test_group_alerts_uses_server_gap_rule():
    alerts = pd.DataFrame({"adapter": ["A"] * 5, "process": ["P"] * 5, "tick": [100, 105, 116, 127, 128]})
    grouped = windows.group_alerts(alerts)
    # 100,105 (gap 4) ; 116 (gap 10 -> joins) ; 127 (gap 10 -> joins) -> one interval 100..128
    assert len(grouped) == 1 and grouped.iloc[0]["alerts"] == 5
    split = windows.group_alerts(pd.DataFrame({"adapter": ["A"] * 2, "process": ["P"] * 2, "tick": [100, 112]}))
    assert len(split) == 2


def test_input_b_flags_missing_predecessor_and_follows_stretched_rows():
    from research.evaluation.model_selection import realize

    frame = process_frame(minutes=30, per_minute=4, extras=False)
    train = pd.Series(True, index=frame.index)
    matrix, state = data.input_b(frame, train)
    assert list(matrix.columns) == [*data.ROW_FEATURES_A, *data.ROW_FEATURES_B_ADD]
    first = frame["processId"].astype("object") == "P_A"
    assert (matrix.loc[first[first].index, "no_predecessor"] == 1).all()
    assert (matrix.loc[first[first].index, "predecessor_gap_ms"] == 0).all()
    second = matrix.loc[first[~first].index]
    assert (second["no_predecessor"] == 0).all() and (second["predecessor_gap_ms"] > 0).all()
    # stretch the predecessor rows: their successors' gaps must be recomputed on the changed frame and may go negative
    rows = realize.prepare_rows(frame)
    start = int(rows["start_bin"].min())
    effects = pd.DataFrame([{"event_id": "R", "adapter": "DB.READER", "process": "P_A", "start_bin": start,
                             "end_bin": start + 29, "kind": "elapsed_factor", "value": 3.0, "max_rows": 1000}])
    changed = realize.apply_row_effects(rows, effects, seed=1)
    after, _ = data.input_b(changed, pd.Series(True, index=changed.index))
    successors = changed.index[changed["process"] == "P_B"]
    moved = (changed.loc[successors, "startTime"].to_numpy() - changed.loc[successors - 1, "endTime"].to_numpy())
    expected = pd.Series(moved).dt.total_seconds().to_numpy() * 1000
    assert np.allclose(after.loc[successors, "predecessor_gap_ms"].to_numpy(), expected)
    assert (after.loc[successors, "predecessor_gap_ms"] < 0).any()


def test_clones_look_like_their_source_rows_in_inputs_a_and_b():
    """A count-only spike is invisible to the row frame by construction: clone vectors equal their source rows'."""
    from research.evaluation.model_selection import realize

    frame = process_frame(minutes=60, per_minute=4, extras=False)
    rows = realize.prepare_rows(frame)
    first = int(rows["start_bin"].min())
    block = list(range(first + 30, first + 35))
    ev = pd.DataFrame([{"event_id": "S", "adapter": "DB.WRITER", "process": "P_B", "start_bin": block[0], "end_bin": block[-1]},
                       {"event_id": "Z", "adapter": "DB.WRITER", "process": "P_B", "start_bin": first + 50, "end_bin": first + 52}])
    targets = pd.concat([pd.DataFrame({"event_id": "S", "bin": block, "arrivals": [12.0] * 5}),
                         pd.DataFrame({"event_id": "Z", "bin": [first + 50, first + 51, first + 52], "arrivals": [0.0] * 3})],
                        ignore_index=True)
    result = realize.realize(rows, ev, targets, seed=4)
    train = result.rows["origin"] == "original"  # same training rows (same centering medians) on both sides
    train_uids = set(result.rows.loc[train, "uid"])
    matrix_a, _ = data.input_a(result.rows, train)
    matrix_b, state = data.input_b(result.rows, train, removed=result.removed)
    clones = result.rows.index[result.rows["origin"] == "clone"]
    assert len(clones) == 40 and state["clonesInherited"] == 40
    sources = pd.concat([result.rows, result.removed]).drop_duplicates("uid").set_index("uid")
    flat = sources.reset_index().assign(clone_of=pd.NA)
    source_b, _ = data.input_b(flat, flat["uid"].isin(train_uids))
    source_b.index = sources.index[source_b.index]
    wanted = result.rows.loc[clones, "clone_of"].astype("int64").to_numpy()
    assert np.allclose(matrix_b.loc[clones].to_numpy(), source_b.loc[wanted].to_numpy())
    assert (matrix_b.loc[clones, "no_predecessor"] == 0).all()  # P_B rows have a predecessor, so do their clones
    assert np.allclose(matrix_a.loc[clones].to_numpy(), matrix_b.loc[clones, list(data.ROW_FEATURES_A)].to_numpy())


def test_coverage_before_injection_keeps_ticks_of_a_full_stop():
    frame = process_frame(minutes=200, per_minute=4, extras=False, keys=(("DB.READER", "P_A"),))
    aggregation = windows.aggregate_fast(frame)
    coverage = ta.training_coverage(aggregation)
    first = min(aggregation.active_bins())
    reference = windows.fit_reference(aggregation, coverage, [(first, first + 120)], 30)
    ranges = [(first + 120, first + 200)]
    start = windows.epoch_minutes(frame["startTime"])
    stopped = frame[~((start >= first + 140) & (start < first + 170))]  # the only key stops for 30 minutes
    after = windows.aggregate_fast(stopped)
    before_ticks = windows.segment_ticks(aggregation, coverage, reference, ranges)
    kept = windows.segment_ticks(after, coverage, reference, ranges)
    lost = windows.segment_ticks(after, ta.training_coverage(after), reference, ranges)
    assert len(kept) == len(before_ticks)
    assert len(lost) < len(before_ticks)  # re-computing coverage after injection would drop the event's ticks


def test_failure_window_flag_marks_windows_with_non_normal_rows():
    frame = process_frame(minutes=60, per_minute=2, extras=False, keys=(("DB.READER", "P_A"),))
    frame["status"] = frame["status"].astype("object")
    first = int(windows.epoch_minutes(frame["startTime"]).min())
    failing = windows.epoch_minutes(frame["startTime"]) == first + 20
    frame.loc[failing, "status"] = "N"
    ticks = pd.DataFrame({"adapter": "DB.READER", "process": ["P_A"] * 4 + ["P_X"], "tick": [first + 20, first + 21, first + 50,
                                                                                          first + 51, first + 30]})
    flag = windows.failure_window_flag(frame, ticks, lookback=30)
    # window [t-30, t) holds minute first+20 for t in (first+20, first+50]
    assert flag.tolist() == [False, True, True, False, False]


def test_fast_aggregation_of_no_rows():
    empty = process_frame(minutes=1, per_minute=1, extras=False).iloc[0:0]
    result = windows.aggregate_fast(empty)
    assert result.bins == {} and result.row_count == 0


def test_failure_window_flag_covers_start_to_end_minutes():
    frame = process_frame(minutes=120, per_minute=2, extras=False, keys=(("DB.READER", "P_A"),))
    frame["status"] = frame["status"].astype("object")
    start = windows.epoch_minutes(frame["startTime"])
    m = int(start.min()) + 60
    row = int(np.flatnonzero(start == m)[0])
    frame.loc[row, "status"] = "F"
    frame.loc[row, "endTime"] = frame.loc[row, "startTime"].floor("min") + pd.Timedelta(minutes=3, seconds=10)  # END minute m+3
    frame["elapsed_ms"] = (frame["endTime"] - frame["startTime"]).dt.total_seconds() * 1000
    aggregation = windows.aggregate_fast(frame)
    coverage = ta.training_coverage(aggregation)
    first = min(aggregation.active_bins())
    reference = windows.fit_reference(aggregation, coverage, [(first, first + 60)], 30)
    ticks = windows.segment_ticks(aggregation, coverage, reference, [(first + 31, first + 119)])
    flag = windows.failure_window_flag(frame, ticks, lookback=30)
    flagged = set(ticks.loc[flag, "tick"])
    assert set(range(m + 1, m + 34)) <= flagged and flagged <= set(range(m + 1, m + 34))
    assert not ((ticks["fail_rate_w"] > 0) & ~flag).any()  # every window that sees the failure is flagged
