"""Harness pieces: sequence matrix, patch ticks, ADBench moving columns, elapsed shift, 3rd-review cases (no_change skip,
indirect rows after a re-timed predecessor, END-less and END-before-START non-S rows), multi-budget thresholds, and a
small end-to-end run of `run_eval` on invented data."""
import json
import os
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from research.evaluation.model_selection import _paths, aggregate, data, dataset, difficulty, evaluate, injection, metrics, models, realize, run_eval, windows
from research.evaluation.model_selection.generators import adbench, numalogic_gen
from research.evaluation.model_selection.tests.fixtures import process_frame
from research.evaluation.model_selection.tests.rules_v13 import rq_rules_v13

_paths.ensure()
import trend_aggregation as ta  # noqa: E402

W = 30


def _aggregation(minutes=400, seed=0):
    frame = process_frame(minutes=minutes, per_minute=3, extras=False, start="2000-01-03 00:00:00", seed=seed)
    return frame, windows.aggregate_fast(frame)


def test_sequence_matrix_equals_sequence_input():
    frame, agg = _aggregation()
    bins = windows.bin_table(agg)
    reference = windows.sequence_reference(bins, [(int(bins["bin"].min()), int(bins["bin"].min()) + 200)])
    first = int(bins["bin"].min())
    ticks = pd.DataFrame([(a, p, first + t) for a, p in {(r.adapter, r.process) for r in bins.itertuples()}
                          for t in (35, 36, 120, 399, 420)], columns=["adapter", "process", "tick"])
    ticks.loc[len(ticks)] = ("NONE", "P_X", first + 50)  # unknown key -> zeros
    np.testing.assert_array_equal(windows.sequence_matrix(bins, ticks, reference, W),
                                  windows.sequence_input(bins, ticks, reference, W))


def test_ticks_after_change_matches_segment_ticks_on_unchanged_data():
    frame, agg = _aggregation()
    coverage = ta.training_coverage(agg)
    first = min(min(counts) for counts in agg.bins.values())
    train, scored = [(first, first + 250)], [(first + 250, first + 400)]
    reference = windows.fit_reference(agg, coverage, train, W)
    full = windows.segment_ticks(agg, coverage, reference, scored)
    wanted = {(a, p): list(range(first + 240, first + 300)) for a, p in set(zip(full["adapter"], full["process"]))}
    starts = {(k[1], k[2]): s.first_active for k, s in windows.series_by_key(agg).items()}
    patch = windows.ticks_after_change(agg, starts, coverage, reference, scored, wanted)
    expected = full[(full["tick"] >= first + 240) & (full["tick"] < first + 300)].reset_index(drop=True)
    pd.testing.assert_frame_equal(patch.reset_index(drop=True), expected, check_dtype=False)


def test_ticks_after_change_keeps_a_key_with_no_bins_left():
    """A requested key missing from the changed aggregation is computed on empty bins (0 arrivals), as a full
    recompute would, instead of being dropped."""
    frame, agg = _aggregation()
    coverage = ta.training_coverage(agg)
    first = min(min(counts) for counts in agg.bins.values())
    train, scored = [(first, first + 250)], [(first + 250, first + 400)]
    reference = windows.fit_reference(agg, coverage, train, W)
    starts = {(k[1], k[2]): s.first_active for k, s in windows.series_by_key(agg).items()}
    emptied = ta.Aggregation({k: v for k, v in agg.bins.items() if k[2] != "P_A"}, {}, 0, [])
    wanted = {("DB.READER", "P_A"): list(range(first + 300, first + 320))}
    patch = windows.ticks_after_change(emptied, starts, coverage, reference, scored, wanted)
    assert len(patch) == 20 and (patch["arrivals_w"] == 0).all()
    empty_bins = ta.Aggregation({**{k: v for k, v in agg.bins.items() if k[2] != "P_A"},
                                 **{k: {} for k in agg.bins if k[2] == "P_A"}}, {}, 0, [])
    expected = windows.ticks_after_change(empty_bins, starts, coverage, reference, scored, wanted)
    pd.testing.assert_frame_equal(patch, expected)


def test_changed_bins_finds_only_moved_minutes():
    frame, agg = _aggregation(minutes=60)
    rows = realize.prepare_rows(frame)
    target = rows.index[(rows["process"] == "P_A")][:1]
    moved = rows.copy()
    moved.loc[target, "endTime"] = moved.loc[target, "endTime"] + pd.Timedelta(minutes=5)
    after = windows.aggregate_fast(moved.drop(columns=["adapter", "process"]).rename(columns={}))
    changed = windows.changed_bins(agg, after)
    assert set(changed) == {("DB.READER", "P_A")}
    assert len(changed[("DB.READER", "P_A")]) == 2  # old END minute and new END minute


def test_moving_columns_and_moving_only_variant():
    rng = np.random.default_rng(0)
    matrix = np.c_[np.zeros(500), rng.normal(size=500), rng.integers(0, 2, 500), np.r_[np.ones(498), [2, 3]],
                   rng.lognormal(size=500)]
    found = adbench.moving_columns(matrix)
    assert found["moving"] == [1, 4]  # fixed, indicator and almost fixed (0.4% rows move) columns are left out
    assert found["indicator"][2] and not found["indicator"][1]
    moving = adbench.generate_anomalies(matrix, 20, mode="global", seed=1, columns=found["moving"])
    assert moving["variant"] == "moving_only" and set(moving["injectedColumns"]) <= {1, 4}
    every = adbench.generate_anomalies(matrix, 20, mode="global", seed=1)
    assert every["variant"] == "fixed_value"


def test_shift_elapsed_keeps_start_and_moves_end():
    frame = process_frame(minutes=30, per_minute=2, extras=False)
    rows = realize.prepare_rows(frame)
    rows["elapsed_ms"] = (rows["endTime"] - rows["startTime"]).dt.total_seconds() * 1000
    first = int(rows["start_bin"].min())
    events = pd.DataFrame([{"event_id": "e1", "adapter": "DB.READER", "process": "P_A", "start_bin": first + 5,
                            "end_bin": first + 14, "log_shift": np.log(4.0)}])
    out, log = realize.shift_elapsed(rows, events)
    hit = out["event_id"] == "e1"
    assert log[0]["elapsedShifted"] == hit.sum() > 0
    assert (out.loc[hit, "startTime"] == rows.loc[hit, "startTime"]).all()
    ratio = (out.loc[hit, "elapsed_ms"] + 1) / (rows.loc[hit, "elapsed_ms"] + 1)
    np.testing.assert_allclose(ratio, 4.0, rtol=1e-2)
    assert out.loc[hit, "changed"].str.contains("endTime").all()
    assert (out.loc[~hit, "endTime"] == rows.loc[~hit, "endTime"]).all()


def test_review_indirect_rows_after_retimed_predecessor():
    frame = process_frame(minutes=3, per_minute=2, extras=False)
    rows = realize.prepare_rows(frame)
    first_a = rows.index[(rows["process"] == "P_A") & (rows["transactionId"] == "T1")][0]
    rows.loc[first_a, "endTime"] = rows.loc[first_a, "endTime"] + pd.Timedelta(seconds=30)
    realize._mark(rows, [first_a], "e1", "endTime")
    found = realize.indirect_rows(rows, rows.iloc[0:0])
    successor = rows.index[(rows["process"] == "P_B") & (rows["transactionId"] == "T1")]
    assert list(found["uid"]) == list(rows.loc[successor, "uid"]) and list(found["event_id"]) == ["e1"]


def test_review_no_change_event_is_skipped():
    bins = pd.DataFrame({"adapter": "DB.READER", "process": "P_A", "bin": np.arange(1000, 1200),
                         "arrivals": 5.0, "completions": 5.0, "fail_rate": 0.0, "elapsed_p95": 100.0})
    quiet = (bins["bin"] >= 1100) & (bins["bin"] < 1150)
    bins.loc[quiet, ["arrivals", "completions"]] = 0.0
    bins.loc[quiet, ["fail_rate", "elapsed_p95"]] = np.nan
    plan = pd.DataFrame([{"event_id": "e1", "adapter": "DB.READER", "process": "P_A", "start_bin": 1110,
                          "type": "zero_drop", "level": "medium", "seed": 1}])
    events, targets, skipped = numalogic_gen.generate(bins, plan, allow_segment_reference=True)
    assert not len(events) and [s["reason"] for s in skipped] == ["no_change"]


def _non_normal(frame, start, end):
    row = frame.iloc[[0]].copy()
    row["status"] = "N"
    row["startTime"] = start
    row["endTime"] = end
    return pd.concat([frame, row], ignore_index=True)


def test_review_endless_non_s_row_and_end_before_start():
    frame = process_frame(minutes=200, per_minute=1, extras=False, start="2000-01-03 00:00:00")
    at = lambda m: pd.Timestamp("2000-01-03 00:00:00") + pd.Timedelta(minutes=m)
    start_minute = int(windows.epoch_minutes(pd.Series([at(50)]))[0])
    endless = _non_normal(frame, at(50), pd.NaT)
    ticks = pd.DataFrame({"adapter": "DB.READER", "process": "P_A",
                          "tick": np.arange(start_minute - 5, start_minute + 40)})
    flag = windows.failure_window_flag(endless, ticks, W)
    # window [t-W, t) holds the START minute <=> start < t <= start + W
    expected = (ticks["tick"] > start_minute) & (ticks["tick"] <= start_minute + W)
    np.testing.assert_array_equal(flag, expected.to_numpy())
    reversed_row = _non_normal(frame, at(50), at(40))  # END minute 10 minutes before START minute
    assert windows.end_before_start_minute(reversed_row) == 1
    span_ticks = np.arange(start_minute - 15, start_minute + 40)
    flag = windows.failure_window_flag(reversed_row, pd.DataFrame({"adapter": "DB.READER", "process": "P_A",
                                                                   "tick": span_ticks}), W)
    expected = (span_ticks > start_minute - 10) & (span_ticks <= start_minute + W)
    np.testing.assert_array_equal(flag, expected)


def test_touching_mask_and_detect_without_touching():
    events = pd.DataFrame({"adapter": ["a", "a"], "process": ["p", "p"], "start_tick": [100, 300], "end_tick": [109, 309]})
    excluded = pd.DataFrame({"adapter": ["a"], "process": ["p"], "tick": [130]})
    assert list(evaluate.touching_mask(events, excluded, W)) == [True, False]
    found = pd.DataFrame({"event_id": ["e1"] * 3, "tick": [101, 120, 130], "score": [0.1, 0.9, 0.2],
                          "excluded": [False, False, True]})
    result = run_eval.detect(pd.DataFrame({"event_id": ["e1"], "start_bin": [100]}), found, 0.5)
    assert result["detected"].item() and result["delay_minutes"].item() == 20 and result["touching_excluded"].item()


def test_thresholds_for_budgets_match_single_budget_calls():
    rng = np.random.default_rng(1)
    units = pd.DataFrame({"adapter": "a", "process": rng.choice(["p", "q", "r"], 3000), "tick": rng.integers(0, 1440, 3000),
                          "score": rng.random(3000), "injected": False})
    many = metrics.thresholds_for_budgets(units, [6, 24, 48], 1.0, max_alert_share=0.01)
    for budget in (6, 24, 48):
        single = metrics.threshold_for_budget(units, budget, 1.0, max_alert_share=0.01)
        assert many[budget]["threshold"] == single["threshold"] and many[budget]["episodes"] == single["episodes"]
    assert many[6]["threshold"] >= many[24]["threshold"] >= many[48]["threshold"]
    assert many[6]["episodes"] <= 6


def test_end_to_end_run_on_invented_data(tmp_path):
    frame = process_frame(minutes=4 * 1440, per_minute=1, extras=False, start="2000-01-03 00:00:00", seed=2)
    split = {"train": ["2000-01-03", "2000-01-04"], "tune": ["2000-01-05"], "eval": ["2000-01-06"]}
    base = dataset.load(None, split, "fx", frame=frame)
    protocol = _paths.load_protocol()
    cells = [injection.Cell("custom", "feature_mismatch_elapsed", "easy", variant="custom"),
             injection.Cell("local_benchmark", "time_burst", "easy", variant="custom")]
    batches = run_eval.ensure_injections(base, protocol, "fx", [11], None, cells, ("A", "B"), tmp_path / "cache",
                                         log=lambda *a: None)
    assert {b.cell for b in batches[11]["eval"]} == {c.id for c in cells}
    events = pd.concat([b.events for b in batches[11]["eval"]])
    assert events.groupby("cell").size().min() >= 1 and "realized_multiple" in events
    source = run_eval.UnitSource(base)
    out = tmp_path / "runs"
    for name, kind in (("iforest", "B"), ("robust_z", "W"), ("window_random", "W")):
        adapter = models.REGISTRY[name]
        config = run_eval.Config(adapter.frame, "fx", adapter.frame, kind, name, models.setting_id(adapter.settings[0]), 11)
        result = run_eval.run_config(config, adapter, adapter.settings[0], source, batches[11], protocol, out, threads=1,
                                     prov={"test": True})
        assert set(result["eval"]) == {c.id for c in cells}
        assert result["thresholds"]["segment"] == "tune" and result["memory"]["peakMiB"]
        saved = json.loads((out / f"{config.id}.json").read_text(encoding="utf-8"))
        assert saved["status"] == "ok" and run_eval._done(out / f"{config.id}.json")
        assert (out / f"{config.id}.eval_events.parquet").exists()
    window = json.loads((out / "window__W__robust_z__default__s11.json").read_text(encoding="utf-8"))
    burst = window["eval"]["local_benchmark/time_burst/easy"]["budget24"]["eventRecall"]
    assert burst is not None and burst > 0.5  # an easy count burst is caught by max |z| on the window frame
    # aggregation: setting choice on tuning events, seed summary, realized multiple table, matrix figure
    results = aggregate.load(out)
    assert set(results["configs"]["model"]) == {"iforest", "robust_z", "window_random"}
    chosen = aggregate.choose_settings(results)
    table = aggregate.cell_table(results, chosen, claim_only=False)
    assert {"recall_mean", "recall_min", "recall_max"} <= set(table.columns) and len(table)
    figure = aggregate.plot_matrix(table[table["model"] == "robust_z"], tmp_path / "matrix.png")
    assert figure.exists() and figure.stat().st_size > 1000
    assert "realized_multiple" in results["eval"]


@pytest.mark.parametrize("cell, gapped", [(injection.Cell("custom", "feature_mismatch_elapsed", "easy", variant="custom"), False),
                                          (injection.Cell("local_benchmark", "input_stop", "easy", variant="custom"), False),
                                          (injection.Cell("row_effect", "count_loss", "medium", variant="fixed_value"), False),
                                          (injection.Cell("local_benchmark", "time_burst", "easy", variant="custom"), True)])
def test_patch_units_equal_a_full_recompute(cell, gapped, tmp_path):
    """The batch patch (only the touched ticks and rows) gives the same window and row values as recomputing the whole
    injected segment, and every unit that differs from the clean segment is in the patch."""
    frame = process_frame(minutes=(5 if gapped else 3) * 1440, per_minute=1, extras=False, start="2000-01-03 00:00:00", seed=4)
    split = {"train": ["2000-01-03"], "tune": ["2000-01-04"], "eval": ["2000-01-05"]}
    if gapped:  # an evaluation segment of two days with a day between them (events in separate stretches)
        split = {"train": ["2000-01-03"], "tune": ["2000-01-04"], "eval": ["2000-01-05", "2000-01-07"], "excluded": ["2000-01-06"]}
    base = dataset.load(None, split, "fx", frame=frame)
    protocol = _paths.load_protocol()
    context = injection.BuildContext(base, protocol, tmp_path, None, 11, "eval")
    plan = injection.plan_batches(base.ready_ticks("eval"), cell, seed=11, ratio=0.01, per_cell=30, guard=40)[0]
    rows = base.segment_rows("eval")
    realized = injection._realize(context, cell, plan, rows, None, None, tmp_path / "w")
    realized.events = injection._event_frame(cell, 0, realized.events)
    assert len(realized.events)
    patch = injection._patch(context, realized)
    _assert_patch_matches_full_recompute(base, realized, patch, "eval")


def _assert_patch_matches_full_recompute(base, realized, patch, segment):
    """Patch units == the same units from recomputing the whole injected segment: window values, sequences, labels
    (injected / excluded) and removed clean ticks; row inputs A/B and removed rows."""
    keep = ~base.frame["uid"].isin(realized.rows["uid"]) & ~base.frame["uid"].isin(
        realized.removed["uid"] if len(realized.removed) else [])
    columns = [c for c in base.frame.columns if c in realized.rows.columns]
    whole = pd.concat([base.frame.loc[keep.to_numpy(), columns], realized.rows[columns]], ignore_index=True)
    after = windows.aggregate_fast(injection._as_source(whole))
    full_all = windows.segment_ticks(after, base.coverage, base.reference, base.ranges[segment],
                                     key_ranges=base.key_ranges.get(segment))  # clean key ranges, as the patch uses
    if segment in base.key_ranges:  # a concatenated segment: its key ranges drop no tick the day ranges keep here
        plain = windows.segment_ticks(after, base.coverage, base.reference, base.ranges[segment])
        assert len(plain) == len(full_all)
    clean_all = base.ticks[segment].set_index(["adapter", "process", "tick"])
    clean = clean_all[clean_all["not_ready"].isna()]
    full_ticks = full_all[full_all["not_ready"].isna()].set_index(["adapter", "process", "tick"])
    z = [f"{n}_z" for n in ta.FEATURE_NAMES]
    differs = ~np.isclose(full_ticks[z].to_numpy(), clean.reindex(full_ticks.index)[z].to_numpy(), equal_nan=True).all(axis=1)
    patched = patch.window.set_index(["adapter", "process", "tick"])
    assert set(full_ticks.index[differs]) <= set(patched.index)
    removed = set(map(tuple, patch.window_removed[["adapter", "process", "tick"]].itertuples(index=False)))
    gone = clean.index.difference(full_ticks.index)  # clean ready ticks that are no longer ready after the injection
    assert set(gone) <= removed and set(patched.index.intersection(clean.index)) <= removed
    if len(patched):  # count_loss changes success_count only: the window frame does not see it
        np.testing.assert_allclose(patched[z].to_numpy(dtype="float64"),
                                   full_ticks.reindex(patched.index)[z].to_numpy(dtype="float64"))
        seq = windows.sequence_matrix(windows.bin_table(after), patch.window, base.sequence_reference, W)
        np.testing.assert_allclose(patch.sequences, seq)
        # labels: injected = window overlaps the event; excluded = real failure or changed but not labelled
        full_table = full_ticks.reset_index()
        labels = injection._label_ticks(full_table, realized.events, W)
        full_table["injected"] = labels
        full_table = full_table.set_index(["adapter", "process", "tick"])
        assert (patched["injected"].to_numpy() == full_table.loc[patched.index, "injected"].to_numpy()).all()
        assert set(full_table.index[full_table["injected"]]) <= set(patched.index)
        changed = ~np.isclose(patched[z].to_numpy(dtype="float64"),
                              clean_all.reindex(patched.index)[z].to_numpy(dtype="float64"), equal_nan=True).all(axis=1)
        failure = clean_all["excluded"].reindex(patched.index).fillna(False).to_numpy(dtype=bool)
        expected_excluded = failure | (~patched["injected"].to_numpy(dtype=bool) & changed)
        assert (patched["excluded"].to_numpy(dtype=bool) == expected_excluded).all()
    # rows
    segment_after = whole[whole["segment"] == segment].copy()
    segment_after["injected"] = segment_after["event_id"].notna()
    for kind in patch.rows:
        matrix, _ = dataset.build_row_units(segment_after, base.row_state, kind,
                                            removed=realized.removed if len(realized.removed) else None)
        clean_matrix, _ = base.row_units[(segment, kind)]
        common = matrix.index.intersection(clean_matrix.index)
        changed = common[~np.isclose(matrix.loc[common].to_numpy(), clean_matrix.loc[common].to_numpy(),
                                     equal_nan=True).all(axis=1)]
        new = matrix.index.difference(clean_matrix.index)
        gone_rows = clean_matrix.index.difference(matrix.index)
        table = patch.rows[kind]
        assert set(changed) | set(new) <= set(table.index)
        assert set(gone_rows) <= set(patch.rows_removed[kind])
        features = list(matrix.columns)
        np.testing.assert_allclose(table[features].to_numpy(dtype="float64"),
                                   matrix.loc[table.index, features].to_numpy(dtype="float64"), equal_nan=True)


def _quiet_key_frame(period=40):
    """Busy pair of keys (every minute) plus a quiet key: 12 rows every `period` minutes (review case 1)."""
    frame = process_frame(minutes=6 * 1440, per_minute=1, extras=False, start="2000-01-03 00:00:00", seed=6)
    start = pd.Timestamp("2000-01-03 00:00:00")
    records = []
    for burst in range(0, 6 * 1440, period):
        for i in range(12):
            begin = start + pd.Timedelta(minutes=burst, seconds=2 + 4 * i)
            records.append({"transactionId": f"Q{burst}-{i}", "processId": "P_Q", "dependProcessId": None,
                            "processHubId": "H1", "adapterType": "FILE.X", "channelId": "C1", "status": "S",
                            "startTime": begin, "endTime": begin + pd.Timedelta(milliseconds=800 + 10 * i),
                            "successCount": 1.0, "errorCount": 0.0, "totalCount": 1.0, "retryCount": 0.0})
    quiet = pd.DataFrame(records)
    quiet["elapsed_ms"] = (quiet["endTime"] - quiet["startTime"]).dt.total_seconds() * 1000
    quiet["day"] = quiet["startTime"].dt.strftime("%Y-%m-%d")
    frame = pd.concat([frame.astype({c: "object" for c in ("adapterType", "status", "processId", "dependProcessId",
                                                            "processHubId", "channelId")}), quiet], ignore_index=True)
    for column in ("adapterType", "status", "processId", "dependProcessId", "processHubId", "channelId"):
        frame[column] = frame[column].astype("category")
    return frame


@pytest.mark.parametrize("period", [40, 90])
def test_patch_keeps_ticks_of_a_quiet_key_whose_rows_near_the_event_are_all_removed(period, tmp_path):
    """Review case 1: a key with 12 rows every 40 minutes, 30-minute full stop. Every row near the event is removed, so
    the changed aggregation has no bins of the key there; its ticks must still be recomputed (0 arrivals)."""
    frame = _quiet_key_frame(period)
    split = {"train": ["2000-01-03", "2000-01-04", "2000-01-05", "2000-01-06"], "tune": ["2000-01-07"],
             "eval": ["2000-01-08"]}
    base = dataset.load(None, split, "fx", frame=frame)
    ready = base.ready_ticks("eval")
    assert (ready["process"] == "P_Q").sum() > 30  # the quiet key is scorable
    context = injection.BuildContext(base, _paths.load_protocol(), tmp_path, None, 11, "eval")
    rows = base.segment_rows("eval")
    burst = int(rows.loc[rows["process"] == "P_Q", "start_bin"].iloc[len(rows[rows["process"] == "P_Q"]) // 2])
    events = pd.DataFrame([{"event_id": "e1", "adapter": "FILE.X", "process": "P_Q", "start_bin": burst - 5,
                            "end_bin": burst + 24}])
    targets = pd.DataFrame({"event_id": "e1", "bin": np.arange(burst - 5, burst + 25), "arrivals": 0.0,
                            "completions": np.nan, "fail_rate": np.nan, "elapsed_p95": np.nan})
    realized = injection.realize_window_targets(rows, events, targets, seed=11)
    assert len(realized.removed) == 12  # the whole burst inside the stop
    cell = injection.Cell("numalogic", "zero_drop", "easy")
    realized.events = injection._event_frame(cell, 0, realized.events)
    patch = injection._patch(context, realized)
    assert (patch.window_removed["process"] == "P_Q").any()
    quiet = patch.window[patch.window["process"] == "P_Q"]
    if period == 40:  # windows with 0 arrivals stay ready (expected traffic); with a 90-minute period they turn not ready
        assert len(quiet) and (quiet["arrivals_w"] == 0).sum() > 0
    _assert_patch_matches_full_recompute(base, realized, patch, "eval")


def _fake_results(tmp_path):
    """Hand-made results: the row model catches every feature-mismatch event and no drift event, the window model the
    reverse; two seeds; RQ functions must find 'yes' for RQ1 and a parallel gain for RQ2."""
    configs, tune, evaluation = [], [], []
    budgets = [6, 12, 18, 24, 36, 48]
    for frame, model, kind in (("row", "iforest", "B"), ("window", "trend_iforest", "W")):
        for seed in (11, 23):
            cid = f"{frame}__{kind}__{model}__s{seed}"
            configs.append({"id": cid, "bundle": frame, "plan": "fx", "frame": frame, "input": kind, "model": model,
                            "setting": models.setting_id(models.IF_SETTINGS[0]),
                            "seed": seed, "baseline": False, "tunePrAuc": 0.5, "evalEpisodesPerDay_budget24": 20.0,
                            **{f"threshold_budget{b}": 0.5 for b in budgets},
                            **{f"threshold_evalBudget{b}": 0.5 for b in budgets}})
            ticks = []
            for segment, bucket in (("tune", tune), ("eval", evaluation)):
                # v9: the feature mismatch cell both frames score is the Numalogic window cell (rqRules.rq1.types)
                for design, generator in (("feature_mismatch_window", "numalogic"), ("gradual_drift", "numalogic")):
                    hit = (design == "feature_mismatch_window") == (frame == "row")
                    for i in range(30):  # minEventsPerCell: fewer would make the type "below_min_events"
                        eid = f"{segment}-{design}-{i}"
                        bucket.append({"event_id": eid, "config": cid, "generator": generator, "design_type": design,
                                       "cell": f"{generator}/{design}/medium",
                                       "type": design, "level": "medium", "claim": True, "structural": False,
                                       "start_bin": 100, "end_bin": 109, "realized_multiple": np.nan,
                                       **{f"detected_budget{b}": hit for b in budgets},
                                       **({f"detected_evalBudget{b}": hit for b in budgets} if segment == "eval" else {})})
                        if segment == "eval":
                            ticks.append({"event_id": eid, "tick": 105, "score": 0.9 if hit else 0.1, "excluded": False})
            pd.DataFrame(ticks).to_parquet(tmp_path / f"{cid}.eval_ticks.parquet", index=False)
    return {"configs": pd.DataFrame(configs), "tune": pd.DataFrame(tune), "eval": pd.DataFrame(evaluation),
            "cellPrAuc": pd.DataFrame(columns=["config", "cell", "prAuc", "events"]), "dir": tmp_path}


def test_rq_functions_on_hand_made_results(tmp_path):
    results = _fake_results(tmp_path)
    protocol = _paths.load_protocol()
    rules = rq_rules_v13()  # v13 type lists: the hand-made events are Numalogic design-type cells
    one = aggregate.rq1(results, rules)
    verdicts = {t["design_type"]: t["winner"] for t in one["types"]}
    assert verdicts["feature_mismatch"] == "row" and verdicts["gradual_drift"] == "window" and one["answer"] == "yes"
    assert one["judgedTypes"] == 2 and verdicts["sudden_spike_count_elapsed"] == "no_data"
    few = {**results, "eval": results["eval"][~results["eval"]["event_id"].str.endswith(tuple(f"-{i}" for i in range(10, 30)))]}
    assert aggregate.rq1(few, rules)["answer"] == "cannot_judge"  # every type below 30 events: nothing judged
    two = aggregate.rq2(results, rules, protocol)
    main = two["main"]
    assert main["summary"]["parallel"]["mean"] == 1.0 and main["summary"]["row"]["mean"] == 0.5 and two["answer"] == "yes"
    assert {t["design_type"]: t["row"] for t in main["perType"]} == {"feature_mismatch_window": 1.0, "gradual_drift": 0.0}
    assert two["sensitivityBudget48"]["budgetPerDay"] == 48 and two["sensitivityAllCells"]["answer"] == "yes"
    assert aggregate.rank_agreement({"a__1": 1, "b__1": 2, "c__1": 3}, {"a__1": 1, "b__1": 2, "c__1": 3})["spearman"] == 1.0


def test_row_units_share_the_real_failure_mask():
    frame = process_frame(minutes=3 * 1440, per_minute=1, extras=False, start="2000-01-03 00:00:00", seed=5)
    bad = frame.index[(frame["processId"] == "P_A") & (frame["startTime"] >= pd.Timestamp("2000-01-05 12:00:00"))][0]
    frame["status"] = frame["status"].astype("object")
    frame.loc[bad, "status"] = "N"
    base = dataset.load(None, {"train": ["2000-01-03"], "tune": ["2000-01-04"], "eval": ["2000-01-05"]}, "fx", frame=frame)
    units = run_eval.UnitSource(base).row("eval", "A")
    flagged = units.table[units.table["excluded"]]
    assert len(flagged) and set(flagged["process"]) == {"P_A"}
    failure_minute = int(windows.epoch_minutes(frame.loc[[bad], "startTime"])[0])
    assert ((flagged["tick"] > failure_minute) & (flagged["tick"] <= failure_minute + W + 1)).all()


def test_event_before_the_keys_first_segment_minute_has_a_position():
    from research.evaluation.model_selection.generators import local_benchmark

    bins = pd.DataFrame({"adapter": "DB.READER", "process": "P_A", "bin": np.arange(1100, 1200), "arrivals": 5.0,
                         "completions": 5.0, "fail_rate": 0.0, "elapsed_p95": 100.0})
    series = numalogic_gen.dense_series(bins, "DB.READER", "P_A", span=(1000, 1199))
    assert series.attrs["first_bin"] == 1000 and len(series) == 200
    event, target = local_benchmark.window_event(series, {"event_id": "e1", "adapter": "DB.READER", "process": "P_A",
                                                          "start_bin": 1095, "scenario": "time_burst", "level": "medium",
                                                          "index": 0}, base_seed=1)
    assert len(target) and target["bin"].min() >= 1095


def test_patch_ignores_rows_of_keys_whose_events_were_dropped(tmp_path):
    """Generators return every row of every planned key; a key whose events changed nothing adds no patch units."""
    frame = process_frame(minutes=3 * 1440, per_minute=1, extras=False, start="2000-01-03 00:00:00", seed=4)
    base = dataset.load(None, {"train": ["2000-01-03"], "tune": ["2000-01-04"], "eval": ["2000-01-05"]}, "fx", frame=frame)
    context = injection.BuildContext(base, _paths.load_protocol(), tmp_path, None, 11, "eval")
    cell = injection.Cell("custom", "feature_mismatch_elapsed", "easy", variant="custom")
    plan = injection.plan_batches(base.ready_ticks("eval"), cell, seed=11, ratio=0.01, per_cell=30, guard=40)[0]
    rows = base.segment_rows("eval")
    plan = plan[plan["process"] == "P_A"]
    realized = injection._realize(context, cell, plan, rows, None, None, tmp_path / "w")
    realized.events = injection._event_frame(cell, 0, realized.events)
    alone = injection._patch(context, realized)
    other = rows[rows["process"] == "P_B"].assign(injected=False)
    realized.rows = pd.concat([realized.rows, other], ignore_index=True)
    padded = injection._patch(context, realized)
    assert len(padded.window) == len(alone.window) and set(padded.window["process"]) == {"P_A"}
    for kind in ("A", "B"):
        assert len(padded.rows[kind]) == len(alone.rows[kind]) and set(padded.rows[kind]["process"]) <= {"P_A", "P_B"}


def _fixture_base(days=3, seed=4):
    frame = process_frame(minutes=days * 1440, per_minute=1, extras=False, start="2000-01-03 00:00:00", seed=seed)
    split = {"train": ["2000-01-03"], "tune": ["2000-01-04"], "eval": ["2000-01-05"]}
    return dataset.load(None, split, "fx", frame=frame)


def _joined(*parts):
    frame = pd.concat([p.astype({c: "object" for c in p.select_dtypes("category")}) for p in parts], ignore_index=True)
    for column in ("adapterType", "status", "processId", "dependProcessId", "processHubId", "channelId"):
        frame[column] = frame[column].astype("category")
    return frame


def test_split_with_days_far_apart_scores_no_window_across_the_gap():
    """Date concatenation: a segment may list days that are not next to each other. Real times are kept (nothing is
    shifted); the minutes between the parts have no loaded row, so `training_coverage` marks them unknown and no tick
    window, scored unit or event reaches into them. In a concatenated segment a key's ticks follow its own activity in
    each run of loaded days (`windows.key_tick_ranges`): a key switched off for a whole run has no 0-arrival ticks
    there, which the global coverage alone would give it (another key keeps those minutes covered)."""
    first = process_frame(minutes=3 * 1440, per_minute=1, extras=False, start="2000-01-03 00:00:00", seed=6)
    only_a = process_frame(minutes=1440, per_minute=1, extras=False, start="2000-01-10 00:00:00", seed=7,
                           keys=(("DB.READER", "P_A"),))
    both = process_frame(minutes=1440, per_minute=1, extras=False, start="2000-01-11 00:00:00", seed=8)
    only_a["transactionId"] = "L" + only_a["transactionId"].astype(str)
    both["transactionId"] = "M" + both["transactionId"].astype(str)
    frame = _joined(first, only_a, both)
    split = {"train": ["2000-01-03", "2000-01-10"], "tune": ["2000-01-04"], "eval": ["2000-01-05", "2000-01-11"]}
    assert dataset.context_days(split) == [] and windows.day_runs(split["train"]) == [["2000-01-03"], ["2000-01-10"]]
    base = dataset.load(None, split, "fx", frame=frame)
    assert set(base.key_ranges) == {"train", "eval"} and base.info["concatenated"]["train"]["runs"] == 2
    (gap_first, _), = windows.day_bin_range(["2000-01-06"])
    (resume, resume_until), = windows.day_bin_range(["2000-01-10"])
    (second_day, second_until), = windows.day_bin_range(["2000-01-11"])
    gap = (gap_first + 1, resume)  # the last rows of the first part may complete in the first minute after midnight
    for segment in ("train", "tune", "eval"):
        ticks = base.ready_ticks(segment)["tick"].to_numpy(dtype=np.int64)
        assert len(ticks) and not ((ticks - W < gap[1]) & (ticks > gap[0])).any()
    train = base.ready_ticks("train")
    after = train[(train["tick"] > resume) & (train["tick"] <= resume_until)]
    assert set(after["process"]) == {"P_A"} and after["tick"].min() == resume + W  # P_B: off that run, no tick
    plain = windows.segment_ticks(base.aggregation, base.coverage, base.reference, base.ranges["train"])
    plain_b = plain[(plain["process"] == "P_B") & (plain["tick"] > resume) & (plain["tick"] <= resume_until)]
    assert len(plain_b) and (plain_b["arrivals_w"] == 0).all()  # what the day ranges alone would have scored
    reference = base.reference.table[ta.key_id("DB.WRITER", "P_B")]
    assert reference["expectedCountW"] == 30 and reference["trainingTicks"] == 1440 - W
    evaluation = base.evaluable_ticks("eval")
    late_b = evaluation[(evaluation["process"] == "P_B") & (evaluation["tick"] > second_day)]
    late_a = evaluation[(evaluation["process"] == "P_A") & (evaluation["tick"] > second_day)]
    assert late_b["tick"].min() == second_day + W and late_a["tick"].min() == second_day + 1  # P_A ran the day before
    assert (evaluation["tick"] <= gap_first).any() and (evaluation["arrivals_w"] > 0).all()
    cell = injection.Cell("custom", "feature_mismatch_elapsed", "easy", variant="custom")
    for plan in injection.plan_batches(evaluation, cell, seed=11, ratio=0.01, per_cell=30, guard=40):
        starts = plan["start_bin"].to_numpy(dtype=np.int64)
        ends = starts + cell.length - 1
        assert len(plan) and not ((starts < gap[1]) & (ends >= gap[0])).any()  # no event minute in the gap
    consecutive = dataset.load(None, {"train": ["2000-01-03"], "tune": ["2000-01-04"], "eval": ["2000-01-05"]}, "fx",
                               frame=first)
    assert consecutive.key_ranges == {} and "concatenated" not in consecutive.info  # other plans: nothing changes


def _check_row_vectors_possible(base, table):
    """Review case 2: the two elapsed columns mean the same processing time, no predecessor -> gap 0, elapsed >= 0."""
    state = base.row_state
    rows = table[table["injected"]]
    assert len(rows)
    adapter_median = rows["adapter"].map(state["groupMedians"]["elapsed_ms"]).to_numpy(dtype="float64")
    raw = rows["elapsed_ms"].to_numpy(dtype="float64") + adapter_median
    key_median = np.array([state["keyElapsedMedian"].get((a, p), state["adapterElapsedMedian"].get(a))
                           for a, p in zip(rows["adapter"], rows["process"])], dtype="float64")
    np.testing.assert_allclose(raw, rows["elapsed_key_centered"].to_numpy(dtype="float64") + key_median, atol=1e-6)
    assert (raw >= 0).all()
    lone = rows["no_predecessor"].to_numpy() == 1
    assert (rows.loc[lone, "predecessor_gap_ms"] == 0).all()


def _place_hand_made(base, space="log_elapsed_gap"):
    """Hand-made vectors on the eval segment of the fixture: P_B rows have a predecessor (P_A), P_A rows do not."""
    rows = base.segment_rows("eval")
    matrix, _ = base.row_units[("eval", "B")]
    first = int(rows["start_bin"].min()) + 200
    plan = pd.DataFrame([{"event_id": "a1", "adapter": "DB.WRITER", "process": "P_B", "start_bin": first},
                         {"event_id": "a2", "adapter": "DB.READER", "process": "P_A", "start_bin": first + 100}])
    reference = base.row_reference("eval")
    low, high = reference["key"][("DB.WRITER", "P_B")]["gapRange"]
    vectors = np.zeros((60, 2))
    vectors[:, 1] = (low + high) / 2  # inside the key's observed gap range
    vectors[0, 0] = -50.0  # exp(-50) x median: below 1 ms -> discarded
    vectors[1, 1] = high + 10_000.0  # gap outside the key's observed range -> discarded (P_B row has a predecessor)
    realized = injection.place_adbench(rows, plan, matrix, vectors, space, reference, base.time_values("eval"))
    return realized, rows, (low + high) / 2


def test_place_adbench_turns_vectors_into_possible_rows():
    """Hand-made vectors: a vector below 1 ms or with a gap outside the key's observed range is discarded (counted by
    reason), a gap for a row without a predecessor is ignored, the elapsed is the key median (log space, v = 0) and
    the predecessor gap of a re-timed P_B row is the vector's gap."""
    base = _fixture_base()
    realized, rows, gap = _place_hand_made(base)
    log = realized.log
    assert log["elapsed_below_1ms"] == 1 and log["gap_outside_range"] == 1 and log["vectorsDiscarded"] == 2
    assert log["gapIgnoredNoPredecessor"] == 10  # P_A rows have no predecessor
    assert log["discardShare"] == pytest.approx(2 / 22)
    assert set(realized.events["rows"]) == {10} and not realized.events["rows_capped"].any()
    changed = realized.rows[realized.rows["event_id"].notna()]
    medians = {k: v["median"] for k, v in base.row_reference("eval")["key"].items()}
    expected = np.array([round(np.exp(np.log(max(medians[(a, p)], 1.0)))) for a, p in zip(changed["adapter"], changed["process"])])
    np.testing.assert_allclose(changed["elapsed_ms"].to_numpy(dtype="float64"), expected, atol=1)
    assert (changed["elapsed_ms"] >= injection.MIN_ELAPSED_MS).all()
    lone = changed["process"] == "P_A"
    assert (changed.loc[lone, "startTime"].to_numpy() == rows.set_index("uid").loc[changed.loc[lone, "uid"], "startTime"].to_numpy()).all()
    after = realized.rows.copy()
    times = data.row_time_values(after)
    moved = (after["process"] == "P_B").to_numpy() & after["event_id"].notna().to_numpy()
    np.testing.assert_allclose(times.loc[moved, "gap"].to_numpy(dtype="float64"), round(gap), atol=1)


def test_place_adbench_offset_space_moves_only_the_elapsed():
    """FM main cell (offset space): only the elapsed of the Dependency vector is written; every injected row is a later
    row of a multi-row transaction and keeps its START (so its offset and predecessor gap), whatever offset was drawn."""
    base = _fixture_base()
    rows = base.segment_rows("eval")
    times = base.time_values("eval")
    matrix, _ = base.row_units[("eval", "B")]
    first = int(rows["start_bin"].min()) + 300
    plan = pd.DataFrame([{"event_id": "o1", "adapter": "DB.WRITER", "process": "P_B", "start_bin": first}])
    reference = injection.space_reference(base, "eval", "log_elapsed_offset")
    entry = reference["key"][("DB.WRITER", "P_B")]
    vectors = np.column_stack([np.full(40, 1.0), np.full(40, -1e6)])  # e x the key median; an impossible offset, unused
    realized = injection.place_adbench(rows, plan, matrix, vectors, "log_elapsed_offset", reference, times)
    changed = realized.rows[realized.rows["event_id"].notna()]
    clean = rows.set_index("uid").loc[changed["uid"]]
    assert len(changed) and realized.log["vectorsDiscarded"] == 0 and realized.log["rowsStartMoved"] == 0
    assert (changed["startTime"].to_numpy() == clean["startTime"].to_numpy()).all()
    elapsed = (changed["endTime"] - changed["startTime"]).dt.total_seconds().to_numpy() * 1000
    np.testing.assert_allclose(elapsed, round(np.exp(1.0 + entry["logMedian"])), atol=1)
    assert injection.offset_eligible(clean.reset_index(drop=True).set_index(changed.index),
                                     times.set_axis(rows["uid"].to_numpy(), axis=0).loc[changed["uid"]]
                                     .set_axis(changed.index, axis=0)).all()
    assert realized.log["columnsKept"] == ["tx_offset"] and "offset_outside_range" not in injection.DISCARD_REASONS
    # the space's key reference is the injected row set: no first row (offset 0) in the offset median or range
    assert entry["offsetMedian"] > 0 and "offsetRange" not in entry  # the unused range was removed
    assert base.row_reference("eval")["key"][("DB.WRITER", "P_B")] == entry  # P_B rows are all later rows here
    fit = injection.adbench_space(base, "eval", "log_elapsed_offset")
    assert set(rows.set_index("uid").loc[fit.index, "process"]) == {"P_B"}
    # the earliest row of a transaction (offset 0 by definition) is never an offset-space row: an event on a key whose
    # rows are all first rows places nothing and is dropped with its reason (G3 counts it)
    head = plan.assign(adapter="DB.READER", process="P_A")
    vectors = np.column_stack([np.full(40, 0.5), np.full(40, 1e6)])
    realized = injection.place_adbench(rows, head, matrix, vectors, "log_elapsed_offset", reference,
                                       base.time_values("eval"))
    assert realized.log["rowsRetimed"] == 0 and realized.log["droppedEvents"] == {"o1": "no_row_in_interval"}
    times = base.time_values("eval")
    eligible = injection.offset_eligible(rows, times)
    assert not eligible[(rows["process"] == "P_A").to_numpy()].any() and eligible[(rows["process"] == "P_B").to_numpy()].all()


def test_adbench_b_cell_rows_are_possible_and_match_a_full_recompute(tmp_path):
    base = _fixture_base()
    context = injection.BuildContext(base, _paths.load_protocol(), tmp_path, None, 11, "eval", inputs=("B",))
    cell = injection.Cell("adbench", "adbench_local", "single", "B", "log_space")
    plan = injection.plan_batches(base.ready_ticks("eval"), cell, seed=11, ratio=0.01, per_cell=30, guard=40)[0]
    rows = base.segment_rows("eval")
    realized = injection._realize(context, cell, plan, rows, None, None, tmp_path / "w")
    assert realized.log["spaceColumns"] == ["log_elapsed", "gap"] and realized.log["adbench"]["equivalence"] == \
        _paths.load_protocol()["injection"]["adbench"]["equivalence"]["status"]
    realized.events = injection._event_frame(cell, 0, realized.events)
    assert {"rows", "rows_in_interval", "rows_capped", "max_rows_per_event", "role", "user_type", "modification",
            "cause_card"} <= set(realized.events.columns)
    # protocol v14: ADBench cells are reference cells (the conclusion cells are the sub-type counting cells)
    assert set(realized.events["role"]) == {"reference"} and set(realized.events["design_type"]) == {"feature_mismatch"}
    patch = injection._patch(context, realized)
    assert set(patch.rows) == {"B"}
    _check_row_vectors_possible(base, patch.rows["B"])
    assert (patch.rows["B"].loc[patch.rows["B"]["injected"], "elapsed_raw"] >= injection.MIN_ELAPSED_MS).all()
    _assert_patch_matches_full_recompute(base, realized, patch, "eval")


# ---------------------------------------------------------------- review advice: thresholds, resume, aggregation

def test_thresholds_do_not_move_when_evaluation_scores_change(tmp_path):
    """Thresholds come from tuning scores only: changing every evaluation input leaves them as they were."""
    base = _fixture_base(days=3)
    protocol = _paths.load_protocol()
    adapter = models.REGISTRY["robust_z"]
    config = run_eval.Config("window", "fx", "window", "W", "robust_z", models.setting_id(adapter.settings[0]), 11)
    source = run_eval.UnitSource(base)
    first = run_eval.run_config(config, adapter, adapter.settings[0], source, {}, protocol, tmp_path / "a", threads=1, prov={})
    units = source.window("eval", False)
    source._cache[("window", "eval", False)] = run_eval.Units(units.table, units.X * 7.0 + 3.0, units.meta, units.extra)
    second = run_eval.run_config(config, adapter, adapter.settings[0], source, {}, protocol, tmp_path / "b", threads=1, prov={})
    tuned = lambda r: {k: v for k, v in r["thresholds"].items() if k != "evalCalibrated"}
    assert tuned(first) == tuned(second)  # the evaluation-budget reference moves by design, the tuning thresholds not
    assert first["thresholds"]["evalCalibrated"] != second["thresholds"]["evalCalibrated"]
    assert first["evalClean"]["observed"]["budget24"]["episodesPerDay"] != second["evalClean"]["observed"]["budget24"]["episodesPerDay"]
    saved = np.load(tmp_path / "a" / f"{config.id}.clean_scores.npz")
    assert saved["eval"].dtype == np.float32 and len(saved["tune"]) == len(source.window("tune", False).X)
    speed = first["timing"]["perBatch1000"]
    assert len(source.window("eval", False).X) >= 1000  # the fixture is big enough for 1,000-unit batches
    assert speed["batches"] == 30 and 0 < speed["p50Ms"] <= speed["p95Ms"]
    scores = np.load(tmp_path / "a" / f"{config.id}.clean_scores.npz")["tune"]
    threshold = first["thresholds"]["budgets"]["budget24"]["threshold"]
    assert np.float32(threshold) == threshold and threshold in set(scores.astype(np.float64))  # one dtype
    assert first["status"] == "ok" and first["missingCells"] == []
    tie = first["thresholds"]["budgets"]["budget24"]
    assert {"noUsableThreshold", "topTieShare", "stoppedByCause"} <= set(tie)


def test_resume_refuses_other_settings_and_retries_failed_batches(tmp_path):
    base = _fixture_base(days=3)
    protocol = _paths.load_protocol()
    cells = [injection.Cell("custom", "feature_mismatch_elapsed", "easy", variant="custom")]
    settings = run_eval.run_settings("sha", "fx", ("A", "B"), cells, None, None, None)
    run_eval.ensure_injections(base, protocol, "fx", [11], None, cells, ("A", "B"), tmp_path, log=lambda *a: None,
                               settings=settings)
    manifest_path = tmp_path / "fx" / "s11" / "eval" / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    batch_id = next(iter(manifest["batches"]))
    manifest["batches"][batch_id] = {"cell": cells[0].id, "status": "failed", "error": "x"}
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    run_eval.ensure_injections(base, protocol, "fx", [11], None, cells, ("A", "B"), tmp_path, log=lambda *a: None,
                               settings=settings)
    assert json.loads(manifest_path.read_text(encoding="utf-8"))["batches"][batch_id]["status"] == "ok"
    other = {**settings, "keysLimit": 5}
    with pytest.raises(RuntimeError, match="injection_cache_settings_differ"):
        run_eval.ensure_injections(base, protocol, "fx", [11], None, cells, ("A", "B"), tmp_path, log=lambda *a: None,
                                   settings=other)
    numalogic = [injection.Cell("numalogic", "zero_drop", "easy")]
    with pytest.raises(RuntimeError, match="generation_env_python_required"):
        run_eval.ensure_injections(base, protocol, "fx", [11], None, numalogic, ("A", "B"), tmp_path / "n",
                                   log=lambda *a: None)
    result = tmp_path / "r.json"
    result.write_text(json.dumps({"status": "ok", "runSettings": settings}), encoding="utf-8")
    assert run_eval._done(result, settings)
    with pytest.raises(run_eval.SettingsMismatch):
        run_eval._done(result, other)


def test_adbench_cells_are_scored_by_their_own_row_input_only():
    events = pd.DataFrame({"input": ["B"]})
    plain = pd.DataFrame({"input": [None]})
    row, window = models.REGISTRY["iforest"], models.REGISTRY["trend_iforest"]
    assert run_eval.scores_cell(events, row, "B") and not run_eval.scores_cell(events, row, "A")
    assert not run_eval.scores_cell(events, window, None)
    assert run_eval.scores_cell(plain, row, "A") and run_eval.scores_cell(plain, window, None)


def _results(records, configs, tmp_path=None):
    budgets = [6, 12, 18, 24, 36, 48]
    table = pd.DataFrame(configs)
    for b in budgets:
        table[f"threshold_budget{b}"] = 0.5
    table["tunePrAuc"] = 0.5
    events = pd.DataFrame(records)
    return {"configs": table, "tune": events[events["segment"] == "tune"].drop(columns="segment"),
            "eval": events[events["segment"] == "eval"].drop(columns="segment"),
            "cellPrAuc": pd.DataFrame(columns=["config", "cell", "prAuc", "events"]), "dir": tmp_path}


def _event(segment, config, cell, generator, design, level, hit, i, claim=True, cell_input=None, variant="original"):
    return {"segment": segment, "event_id": f"{segment}-{cell}-{i}", "config": config, "cell": cell, "generator": generator,
            "design_type": design, "type": design, "level": level, "claim": claim, "structural": False,
            "cell_input": cell_input, "variant": variant, "start_bin": 100, "end_bin": 109,
            **{f"detected_budget{b}": hit for b in (6, 12, 18, 24, 36, 48)},
            **({f"detected_evalBudget{b}": hit for b in (6, 12, 18, 24, 36, 48)} if segment == "eval" else {})}


def test_cell_table_keeps_cells_with_the_same_type_apart():
    configs = [{"id": "c1", "frame": "row", "input": "A", "model": "iforest", "setting": "s", "seed": 11, "baseline": False}]
    records = []
    for cell, variant, hit in (("adbench/adbench_dependency/single/A/moving_only", "moving_only", True),
                               ("adbench/adbench_dependency/single/A/fixed_value", "fixed_value", False)):
        records += [_event(seg, "c1", cell, "adbench", "feature_mismatch", "single", hit, i, cell_input="A", variant=variant)
                    for seg in ("tune", "eval") for i in range(4)]
    results = _results(records, configs)
    table = aggregate.cell_table(results, aggregate.choose_settings(results))
    assert len(table) == 2 and set(table["recall_mean"]) == {1.0, 0.0} and set(table["variant"]) == {"moving_only", "fixed_value"}
    assert table["belowMinEvents"].all()


def test_rq5_can_answer_yes_on_not_claimed_robustness_cells():
    """A model whose second setting catches every type: leaving one type out still picks it -> 'yes' (the old code
    dropped the not-claimed ADBench cells and always said 'no')."""
    configs, records = [], []
    types = ("adbench_global_elapsed", "adbench_cluster_elapsed", "adbench_local")  # v9 generator types of input B
    settings = [models.setting_id(s) for s in models.IF_SETTINGS[:2]]
    for model, setting_list in (("iforest", settings), ("row_rule", ["default"])):
        for setting, seed in ((s, seed) for s in setting_list for seed in (11, 23, 37)):
            cid = f"{model}-{setting}-{seed}"
            configs.append({"id": cid, "frame": "row", "input": "B", "model": model, "setting": setting, "seed": seed,
                            "baseline": model == "row_rule"})
            for t in types:
                hit = model == "iforest" and setting == settings[1]
                for seg in ("tune", "eval"):
                    design = injection.DESIGN_TYPES.get(t, t)  # rqRules.rq5.rowTypes: v9 design types
                    records += [_event(seg, cid, f"adbench/{t}/single/B/log_space", "adbench", design, "single",
                                       hit or (model == "row_rule" and i == 0), i, claim=t == "adbench_local",
                                       cell_input="B") for i in range(5)]
    results = _results(records, configs)
    out = pd.DataFrame(aggregate.rq5_tables(results, rq_rules_v13())["row"])
    iforest = out[out["model"] == "iforest"]
    assert set(iforest["heldOut"]) == {"sudden_spike", "gradual_drift", "feature_mismatch"}
    assert len(iforest) == 3 and (iforest["verdict"] == "yes").all()
    assert (out[out["model"] == "row_rule"]["verdict"] == "n/a").all()


def test_rq5_window_uses_four_types_and_marks_the_other_generator():
    settings = [models.setting_id(s) for s in models.IF_SETTINGS[:2]]
    configs, records = [], []
    for setting in settings:
        cid = f"t-{setting}"
        configs.append({"id": cid, "frame": "window", "input": "W", "model": "trend_iforest", "setting": setting,
                        "seed": 11, "baseline": False})
        for generator, design in (("numalogic", "gradual_drift"), ("numalogic", "zero_drop"),
                                  ("numalogic", "sudden_spike_count_elapsed"), ("numalogic", "feature_mismatch_window")):
            for seg in ("tune", "eval"):
                records += [_event(seg, cid, f"{generator}/{design}/medium", generator, design, "medium", True, i)
                            for i in range(5)]
        for seg in ("tune", "eval"):  # must not count: native / reference cells and an event below 2x
            records += [_event(seg, cid, "numalogic/sudden_spike_count_elapsed/medium/native", "numalogic",
                               "sudden_spike_count_elapsed", "medium", False, i, claim=False, variant="native")
                        for i in range(5)]
            records += [{**_event(seg, cid, "numalogic/partial_drop/half", "numalogic", "partial_drop", "half", False, i,
                                  claim=False, variant="reference"), "claim_reason": "fixed_value_or_reference"}
                        for i in range(5)]
            below = _event(seg, cid, "numalogic/gradual_drift/hard", "numalogic", "gradual_drift", "hard", False, 9,
                           claim=False)
            records.append({**below, "claim_reason": "d11_below_2x"})
    results = _results(records, configs)
    window = pd.DataFrame(aggregate.rq5_tables(results, rq_rules_v13())["window"])
    assert set(window["heldOut"]) == {"spike", "zero_drop", "gradual_drift", "feature_mismatch"}
    # v9: the window Feature Mismatch is the Numalogic window cell (the custom elapsed shift is a cross cell)
    assert dict(zip(window["heldOut"], window["generators"]))["feature_mismatch"] == "numalogic"
    # every kept event is caught: the held-out recall is 1.0 (a native / reference / below-2x event would lower it)
    assert (window["recallLeaveOut"] == 1.0).all()


def test_generator_cross_scores_the_other_generator_with_the_setting_chosen_on_one():
    settings = [models.setting_id(s) for s in models.IF_SETTINGS[:2]]
    configs, records = [], []
    for setting in settings:
        cid = f"t-{setting}"
        configs.append({"id": cid, "frame": "window", "input": "W", "model": "trend_iforest", "setting": setting,
                        "seed": 11, "baseline": False})
        for generator, good in (("numalogic", settings[0]), ("local_benchmark", settings[1])):
            for seg in ("tune", "eval"):
                records += [_event(seg, cid, f"{generator}/gradual_drift/medium", generator, "gradual_drift", "medium",
                                   setting == good, i) for i in range(5)]
    results = _results(records, configs)
    cross = aggregate.generator_cross(results, [("numalogic", "local_benchmark")], "window", "W")
    assert len(cross) == 1 and cross.iloc[0]["recall_mean"] == 0.0  # tuned on numalogic -> the setting local misses


def test_rq_rules_in_protocol_and_code_are_the_same_list():
    rules = _paths.load_protocol()["rqRules"]
    assert set(rules) - {"status"} == set(aggregate.RULES)
    for name in ("rq1", "rq2", "rq3", "rq4", "rq5", "easyTest", "recommendation", "speed"):
        assert isinstance(rules[name]["text"], str) and rules[name]["text"]


def test_rq3_and_rq4_verdicts():
    rules = _paths.load_protocol()["rqRules"]
    rng = np.random.default_rng(0)
    normal = rng.lognormal(0, 0.3, 400)
    same = aggregate.rq3_compare(rng.lognormal(1, 0.3, 200), normal, rng.lognormal(1, 0.3, 200), normal, rules)
    far = aggregate.rq3_compare(rng.lognormal(3, 0.3, 200), normal, rng.lognormal(1, 0.3, 200), normal, rules)
    assert same["verdict"] == "similar" and far["verdict"] == "not_similar"
    assert aggregate.rq3({"zero_drop": None}, rules)["zero_drop"]["verdict"] == "cannot_judge"
    points = {f"m{i}__s": float(i) for i in range(6)}
    out = aggregate.rq4({("row", "x"): (points, points), ("row", "y"): (points, {k: -v for k, v in points.items()})}, rules)
    assert [p["verdict"] for p in out["pairs"]] == ["yes", "no"]


def test_realize_per_key_equals_one_pass():
    frame = process_frame(minutes=120, per_minute=3, extras=False, start="2000-01-03 00:00:00", seed=3)
    rows = realize.prepare_rows(frame)
    first = int(rows["start_bin"].min())
    events = pd.DataFrame([{"event_id": "e1", "adapter": "DB.READER", "process": "P_A", "start_bin": first + 10, "end_bin": first + 19},
                           {"event_id": "e2", "adapter": "DB.WRITER", "process": "P_B", "start_bin": first + 15, "end_bin": first + 24},
                           {"event_id": "e3", "adapter": "DB.READER", "process": "P_A", "start_bin": first + 60, "end_bin": first + 69}])
    targets = pd.concat([pd.DataFrame({"event_id": "e1", "bin": range(first + 10, first + 20), "arrivals": 9.0}),
                         pd.DataFrame({"event_id": "e2", "bin": range(first + 15, first + 25), "elapsed_p95": 50_000.0}),
                         pd.DataFrame({"event_id": "e3", "bin": range(first + 60, first + 70), "arrivals": 0.0})],
                        ignore_index=True)
    for column in realize.TARGET_COLUMNS:
        if column not in targets:
            targets[column] = np.nan
    per_key = realize.realize(rows, events, targets, seed=5)
    frame_one, removed_parts, log, _ = realize._realize_events(rows, events, targets, seed=5, next_uid=-1)
    columns = ["adapter", "process", "startTime", "endTime", "event_id", "origin", "changed", "status"]
    order = lambda f: f[columns].astype(str).sort_values(columns).reset_index(drop=True)
    pd.testing.assert_frame_equal(order(per_key.rows), order(frame_one))
    assert removed_parts and len(per_key.removed)  # e3 sets arrivals to 0: rows are removed in both paths
    assert sorted(per_key.removed["uid"]) == sorted(pd.concat(removed_parts)["uid"])
    assert [e["event_id"] for e in per_key.log] == ["e1", "e2", "e3"]
    assert per_key.rows["uid"].is_unique


def test_realize_p02_delays_end_times_by_the_profile_multiplier():
    base = _fixture_base(days=3)
    context = injection.BuildContext(base, _paths.load_protocol(), None, None, 11, "eval")
    rows = base.segment_rows("eval")
    first = int(rows["start_bin"].min()) + 300
    plan = pd.DataFrame([{"event_id": "p1", "adapter": "DB.WRITER", "process": "P_B", "start_bin": first}])
    out = injection.realize_p02(rows, plan, injection._p02_fit(context), "medium", 11)
    changed = out.rows[out.rows["event_id"] == "p1"]
    assert len(out.events) == 1 and len(changed)
    before = rows.set_index("uid").loc[changed["uid"]]
    assert (changed["endTime"].to_numpy() >= before["endTime"].to_numpy()).all()
    assert (changed["startTime"].to_numpy() == before["startTime"].to_numpy()).all()
    assert out.events.iloc[0]["x_median"] == out.events.iloc[0]["delay_multiplier"] > 1


def test_adbench_draws_more_vectors_when_most_are_impossible_rows(tmp_path, monkeypatch):
    """When most vectors give a negative elapsed the cell draws a larger pool instead of failing the batch."""
    base = _fixture_base()
    context = injection.BuildContext(base, _paths.load_protocol(), tmp_path, None, 11, "eval", inputs=("B",))
    cell = injection.Cell("adbench", "adbench_global_elapsed", "single", "B", "log_space")
    plan = injection.plan_batches(base.ready_ticks("eval"), cell, seed=11, ratio=0.01, per_cell=30, guard=40)[0]
    original = injection.adbench_anomalies
    calls = []

    def mostly_impossible(context, matrix, count, mode, seed, columns, work):
        out = original(context, matrix, count, mode, seed, columns, work)
        calls.append(count)
        anomalies = out["anomalies"].copy()
        impossible = np.arange(len(anomalies)) % 10 != 0  # 1 in 10 vectors is a possible row
        anomalies[impossible, 0] = -1e3  # log elapsed far below the key median: below 1 ms, not a possible row
        return {**out, "anomalies": anomalies}

    monkeypatch.setattr(injection, "adbench_anomalies", mostly_impossible)
    realized = injection._realize(context, cell, plan, base.segment_rows("eval"), None, None, tmp_path / "w")
    assert realized.log["vectorDraws"] in injection.ADBENCH_RETRY_FACTORS and len(calls) >= 2
    assert realized.log["elapsed_below_1ms"] > 0 and realized.log["rowsRetimed"] > 0
    assert realized.log["vectorsConsumedAllDraws"] > realized.log["vectorsUsed"]  # the failed draw is counted too


# ---------------------------------------------------------------- 2nd review: target keys, settings, recommend, ...

def test_target_keys_drop_low_expected_keys_from_both_frames():
    base = _fixture_base(days=3)
    keys = sorted(base.reference_keys())
    assert len(keys) >= 2
    dropped = keys[0]
    for entry in base.reference.table.values():  # make one key look like an idle-in-training key (expected 0)
        if (entry["adapterType"], entry["processId"]) == dropped:
            entry["expectedCountW"] = 0
    base._cache.clear()
    for segment in ("tune", "eval"):
        ticks = base.evaluable_ticks(segment)
        assert dropped not in set(zip(ticks["adapter"], ticks["process"]))
        info = base.evaluable_info(segment)
        assert info["keysLowExpectedOrNoReference"] >= 1 and info["ticksLowExpectedOrNoReference"] > 0
        source = run_eval.UnitSource(base)
        rows = source.row(segment, "B")
        assert dropped not in set(zip(rows.table["adapter"], rows.table["process"])) and len(rows.table)
        row_info = source.row_info(segment, "B")
        assert row_info["rowsLeftOut"] > 0 and row_info["targetRows"] == len(rows.table)
        placeable = injection.placeable_ticks(base, segment)
        assert dropped not in set(zip(placeable["adapter"], placeable["process"]))
    train = run_eval.UnitSource(base).row("train", "B")
    assert dropped in set(zip(train.table["adapter"], train.table["process"]))  # row models train on every row
    source = run_eval.UnitSource(base)
    target = run_eval.train_inputs(source, models.REGISTRY["trend_iforest"], None, 11)
    every = run_eval.train_inputs(source, models.REGISTRY["trend_iforest_allkeys"], None, 11)
    assert dropped not in set(zip(target.meta["adapter"], target.meta["process"]))
    assert dropped in set(zip(every.meta["adapter"], every.meta["process"]))


def test_constants_match_the_protocol():
    protocol = _paths.load_protocol()
    difficulty_rules, adbench_rules = protocol["difficulty"], protocol["injection"]["adbench"]
    assert difficulty.SIGMA_STEPS == difficulty_rules["sigmaSteps"]
    assert difficulty.COUNT_MULTIPLES == difficulty_rules["countMultiples"]
    assert difficulty.ELAPSED_MULTIPLES == difficulty_rules["elapsedDifficulty"]["multiples"]
    assert difficulty.ZERO_DROP_MINUTES == difficulty_rules["zeroDropMinutes"]
    assert difficulty.COUNT_LOSS == difficulty_rules["countLoss"]
    assert set(difficulty_rules["elapsedDifficulty"]["options"]) == set(difficulty.ELAPSED_MODES)
    assert injection.ADBENCH_MAX_ROWS_PER_EVENT == adbench_rules["maxRowsPerEvent"]
    assert injection.ADBENCH_VECTOR_MARGIN == adbench_rules["vectorMargin"]
    assert list(injection.ADBENCH_RETRY_FACTORS) == adbench_rules["retryFactors"]
    assert set(injection.skipped_cells()) == set(adbench_rules["skippedCells"])
    assert dataset.MIN_EXPECTED_ARRIVALS_W == protocol["targetKeys"]["minExpectedArrivalsW"]
    assert injection.DELAY_MIN_MULTIPLE_FOR_CLAIMS == protocol["injection"]["delayMinMultipleForClaims"]
    assert injection.MAX_BATCH_ATTEMPTS == protocol["injection"]["maxBatchAttempts"]
    below = injection.Cell("numalogic", "gradual_drift", "medium")
    assert injection.claim_flags(below, protocol["injection"]["delayMinMultipleForClaims"] - 0.01) == (False, "d11_below_2x")
    assert injection.claim_flags(below, protocol["injection"]["delayMinMultipleForClaims"]) == (True, "")


def test_split_days_and_data_file_are_part_of_the_run_settings(tmp_path):
    base = _fixture_base(days=3)
    protocol = _paths.load_protocol()
    cells = [injection.Cell("custom", "feature_mismatch_elapsed", "easy", variant="custom")]
    split = {"train": ["2000-01-03"], "tune": ["2000-01-04"], "eval": ["2000-01-05"]}
    data = tmp_path / "process.csv"
    data.write_text("x", encoding="utf-8")
    settings = run_eval.run_settings("sha", "fx", ("B",), cells, None, None, None, split=split, process=data)
    run_eval.ensure_injections(base, protocol, "fx", [11], None, cells, ("B",), tmp_path / "c", log=lambda *a: None,
                               settings=settings)
    moved = run_eval.run_settings("sha", "fx", ("B",), cells, None, None, None, split={**split, "eval": ["2000-01-06"]},
                                  process=data)
    assert moved["splitSha256"] != settings["splitSha256"]
    with pytest.raises(RuntimeError, match="injection_cache_settings_differ"):
        run_eval.ensure_injections(base, protocol, "fx", [11], None, cells, ("B",), tmp_path / "c", log=lambda *a: None,
                                   settings=moved)
    data.write_text("xy", encoding="utf-8")
    assert run_eval.run_settings("sha", "fx", ("B",), cells, None, None, None, split=split,
                                 process=data)["dataSha256"] != settings["dataSha256"]
    result = tmp_path / "r.json"
    result.write_text(json.dumps({"status": "ok", "runSettings": settings}), encoding="utf-8")
    with pytest.raises(run_eval.SettingsMismatch):
        run_eval._done(result, moved)


def test_protocol_hash_ignores_rq_rules_only(tmp_path, monkeypatch):
    original = json.loads(_paths.PROTOCOL.read_text(encoding="utf-8"))
    copy = tmp_path / "protocol.json"
    monkeypatch.setattr(_paths, "PROTOCOL", copy)
    copy.write_text(json.dumps(original), encoding="utf-8")
    first = run_eval.provenance_sha()
    copy.write_text(json.dumps({**original, "rqRules": {**original["rqRules"], "status": "edited"}}), encoding="utf-8")
    assert run_eval.provenance_sha() == first
    changed = json.loads(json.dumps(original))
    changed["targetKeys"]["minExpectedArrivalsW"] = 6
    copy.write_text(json.dumps(changed), encoding="utf-8")
    assert run_eval.provenance_sha() != first


def test_threshold_diagnosis_marks_a_tie_at_the_top():
    units = pd.DataFrame({"adapter": "a", "process": "p", "tick": np.arange(1000), "score": 1.0, "injected": False,
                          "excluded": False})
    units.loc[:899, "score"] = np.linspace(0, 0.5, 900)  # 10% of the units share the highest score
    found = metrics.thresholds_for_budgets(units, [24], 1.0, max_alert_share=0.01)[24]
    diagnosis = run_eval.threshold_diagnosis(units, found)
    assert diagnosis == {"noUsableThreshold": True, "topTieShare": 0.1, "stoppedByCause": "tie_at_top"}
    units.loc[900:, "score"] = np.linspace(0.6, 1.0, 100)
    found = metrics.thresholds_for_budgets(units, [24], 1.0, max_alert_share=0.01)[24]
    assert not run_eval.threshold_diagnosis(units, found)["noUsableThreshold"]


def test_a_configuration_with_a_failed_cell_is_incomplete(tmp_path):
    base = _fixture_base(days=3)
    adapter = models.REGISTRY["robust_z"]
    config = run_eval.Config("window", "fx", "window", "W", "robust_z", "default", 11)
    result = run_eval.run_config(config, adapter, adapter.settings[0], run_eval.UnitSource(base), {},
                                 _paths.load_protocol(), tmp_path, threads=1, prov={},
                                 failed_cells=["numalogic/gradual_drift/medium", "adbench/adbench_global/single/B/moving_only"])
    assert result["status"] == "incomplete" and result["missingCells"] == ["numalogic/gradual_drift/medium"]
    assert not run_eval._done(tmp_path / f"{config.id}.json")  # the next run scores it again
    assert run_eval.relevant_cells(["adbench/adbench_global/single/B/moving_only"], models.REGISTRY["iforest"], "B")


def test_adbench_batch_reads_the_same_vectors_after_a_resume(tmp_path):
    base = _fixture_base()
    protocol = _paths.load_protocol()
    cell = injection.Cell("adbench", "adbench_global_elapsed", "single", "B", "log_space")
    first = injection.BuildContext(base, protocol, tmp_path / "a", None, 11, "eval", inputs=("B",))
    manifest = injection.build(first, [cell], log=lambda *a: None)
    ids = sorted(b for b, e in manifest["batches"].items() if e["status"] == "ok")
    assert ids
    last = ids[-1]
    path = tmp_path / "a" / "manifest.json"
    stored = json.loads(path.read_text(encoding="utf-8"))
    stored["batches"][last]["status"] = "failed"  # only this batch is built again, in a fresh context
    path.write_text(json.dumps(stored), encoding="utf-8")
    before = pd.read_parquet(tmp_path / "a" / last / "rows_B.parquet")
    again = injection.BuildContext(base, protocol, tmp_path / "a", None, 11, "eval", inputs=("B",))
    injection.build(again, [cell], log=lambda *a: None)
    after = pd.read_parquet(tmp_path / "a" / last / "rows_B.parquet")
    pd.testing.assert_frame_equal(before, after)


def _recommend_results(candidate_hits: dict, rule_hits: dict, *, dead_rule_seeds=(), seeds=(11, 23, 37),
                       candidate_alerts=20.0):
    """Row candidate iforest vs baseline row_rule, one config per seed; `hits` = {(design, structural): i -> hit}."""
    configs, records = [], []
    for model, hits in (("iforest", candidate_hits), ("row_rule", rule_hits)):
        for seed in seeds:
            cid = f"{model}-s{seed}"
            configs.append({"id": cid, "frame": "row", "input": "B", "model": model,
                            "setting": models.setting_id(models.REGISTRY[model].settings[0]), "seed": seed,
                            "baseline": model == "row_rule",
                            "noUsable_budget24": model == "row_rule" and seed in dead_rule_seeds,
                            "evalEpisodesPerDay_budget24": candidate_alerts if model == "iforest" else 20.0,
                            "sensitivity": False})
            dead = model == "row_rule" and seed in dead_rule_seeds  # a dead seed alerts on nothing
            for (design, structural), hit in hits.items():
                cell = f"custom/{design}/medium"
                for seg in ("tune", "eval"):
                    for i in range(30):
                        records.append({**_event(seg, cid, cell, "custom", design, "medium", hit(i) and not dead, i),
                                        "structural": structural})
    results = _results(records, configs)
    for column in ("noUsable_budget24", "evalEpisodesPerDay_budget24", "sensitivity"):
        results["configs"][column] = [c[column] for c in configs]
    return results


def test_recommend_uses_visible_cells_lowest_type_recall_and_live_baselines():
    rules = _paths.load_protocol()["rqRules"]
    # candidate: feature mismatch 1.0, drift 0.5 -> lowest 0.5; rule: 0.2 / 0.5 -> lowest 0.2; the structural zero-drop
    # cell (rule 1.0, candidate 0) is not visible to the row frame and changes nothing
    results = _recommend_results({("feature_mismatch", False): lambda i: True, ("zero_drop", True): lambda i: False,
                                  ("gradual_drift", False): lambda i: i < 15},
                                 {("feature_mismatch", False): lambda i: i < 6, ("zero_drop", True): lambda i: True,
                                  ("gradual_drift", False): lambda i: i < 15})
    out = aggregate.recommend(results, rules, "row")
    candidate = next(c for c in out["candidates"] if c["model"] == "iforest")
    assert out["recommended"] == "iforest" and candidate["lowestTypeRecall"] == 0.5
    assert out["baselineBar"] == pytest.approx(0.2) and set(candidate["typeRecall"]) == {"feature_mismatch", "gradual_drift"}
    # never better than the rule -> no recommendation
    worse = _recommend_results({("feature_mismatch", False): lambda i: i < 3}, {("feature_mismatch", False): lambda i: i < 6})
    assert aggregate.recommend(worse, rules, "row")["status"] == "none_baseline_is_not_beaten"
    # only two live seeds (< minLiveSeeds 3): the baseline is no comparison target -> no recommendation
    dead = _recommend_results({("feature_mismatch", False): lambda i: True}, {("feature_mismatch", False): lambda i: False},
                              dead_rule_seeds=(11,))
    out = aggregate.recommend(dead, rules, "row")
    assert out["status"] == "no_comparison_baseline" and out["deadBaselines"] == ["row_rule"] and out["recommended"] is None


def test_recommend_margin_live_seed_mean_and_alert_cap():
    rules = _paths.load_protocol()["rqRules"]
    # by hand: rule 15/30 = 0.5 on live seeds; candidate 16/30 = 0.533 < 0.5 + 0.05 -> not beaten; 17/30 = 0.567 -> beaten
    close = _recommend_results({("feature_mismatch", False): lambda i: i < 16}, {("feature_mismatch", False): lambda i: i < 15})
    assert aggregate.recommend(close, rules, "row")["recommended"] is None
    clear = _recommend_results({("feature_mismatch", False): lambda i: i < 17}, {("feature_mismatch", False): lambda i: i < 15})
    assert aggregate.recommend(clear, rules, "row")["recommended"] == "iforest"
    # a dead seed (recall 0) is left out of the baseline mean: 4 seeds, 1 dead -> bar 0.5, not 0.375
    mixed = _recommend_results({("feature_mismatch", False): lambda i: i < 17}, {("feature_mismatch", False): lambda i: i < 15},
                               dead_rule_seeds=(41,), seeds=(11, 23, 37, 41))
    out = aggregate.recommend(mixed, rules, "row")
    assert out["baselineBar"] == pytest.approx(0.5) and out["recommended"] == "iforest"
    # evaluation-day alerts over 2 x 24 = 48 per day: out, with the reason
    loud = _recommend_results({("feature_mismatch", False): lambda i: True}, {("feature_mismatch", False): lambda i: i < 15},
                              candidate_alerts=49.0)
    out = aggregate.recommend(loud, rules, "row")
    candidate = next(c for c in out["candidates"] if c["model"] == "iforest")
    assert out["recommended"] is None and candidate["excludedBecause"] == ["eval_alerts_over_cap"]
    assert out["status"] == "none_over_alert_budget"


def test_easy_cells_flag_cells_the_rule_already_catches():
    rules = _paths.load_protocol()["rqRules"]
    results = _recommend_results({("feature_mismatch", False): lambda i: True, ("gradual_drift", False): lambda i: True},
                                 {("feature_mismatch", False): lambda i: i < 28, ("gradual_drift", False): lambda i: i < 3})
    table = aggregate.easy_cells(results, rules)
    easy = dict(zip(table["cell"], table["easy"]))
    assert easy == {"custom/feature_mismatch/medium": True, "custom/gradual_drift/medium": False}


def test_synthetic_rank_points_use_candidates_and_claim_cells_only():
    configs = [{"id": c, "frame": "window", "input": "W", "model": m, "setting": "s", "seed": 11, "baseline": b,
                "sensitivity": sens}
               for c, m, b, sens in (("c1", "trend_iforest", False, False), ("c2", "robust_z", True, False),
                                     ("c3", "trend_iforest_allkeys", False, True))]
    records = [_event("eval", "c1", "numalogic/gradual_drift/medium", "numalogic", "gradual_drift", "medium", True, 0),
               _event("eval", "c1", "numalogic/x/medium/native", "numalogic", "x", "medium", True, 1, claim=False)]
    results = _results(records + [{**records[0], "segment": "tune"}], configs)
    results["configs"]["sensitivity"] = [c["sensitivity"] for c in configs]
    results["cellPrAuc"] = pd.DataFrame([{"config": c, "cell": cell, "prAuc": v, "events": 1}
                                         for c in ("c1", "c2", "c3")
                                         for cell, v in (("numalogic/gradual_drift/medium", 0.4), ("numalogic/x/medium/native", 0.9))])
    assert aggregate.synthetic_rank_points(results, "window", "W") == {"trend_iforest__s": 0.4}


def test_discarded_vector_share_per_adbench_cell(tmp_path):
    folder = tmp_path / "s11" / "eval"
    folder.mkdir(parents=True)
    # a real place_adbench log: 20 rows placed, vectors 0 and 1 discarded (below 1 ms, gap outside the key range)
    base = _fixture_base()
    log = _place_hand_made(base)[0].log
    placed, discarded = log["rowsPlaced"], 2
    assert log["vectorsDiscarded"] == discarded and placed == 20
    batches = {"b0": {"cell": "adbench/x", "status": "ok", "log": log},
               "b1": {"cell": "adbench/x", "status": "ok", "log": {"vectorsUsed": 10, "vectorsDiscarded": 0, "rowsPlaced": 10}},
               "b2": {"cell": "numalogic/y", "status": "ok", "log": {}}}
    (folder / "manifest.json").write_text(json.dumps({"batches": batches}, default=str), encoding="utf-8")
    table = aggregate.discarded_vectors(tmp_path)
    # by hand: consumed = placed + discarded = 22 + 10, share = 2 / 32 (the old formula gave 2 / 34)
    assert table.to_dict("records") == [{"cell": "adbench/x", "vectorsConsumed": 32, "vectorsDiscarded": 2,
                                         "rowsPlaced": 30, "discardedVectorShare": pytest.approx(2 / 32)}]


# ---------------------------------------------------------------- 3rd review

def _gen_python() -> Path:
    """Generation env python: MODEL_SELECTION_GEN_PYTHON when set (another worktree, the Linux server), otherwise the
    repository's .venv/_gen (Windows Scripts/python.exe or POSIX bin/python)."""
    named = os.environ.get("MODEL_SELECTION_GEN_PYTHON")
    if named:
        return Path(named)
    base = _paths.REPO / ".venv" / "_gen"
    windows_python = base / "Scripts" / "python.exe"
    return windows_python if windows_python.exists() else base / "bin" / "python"


GEN_PYTHON = _gen_python()


def _small_protocol(per_cell=5):
    protocol = json.loads(json.dumps(_paths.load_protocol()))
    protocol["injection"]["minEventsPerCell"] = per_cell
    return protocol


def test_rq5_window_leaves_out_reference_cells_of_a_real_injection(tmp_path):
    """Real injection (fixture data + generation env): the partial-drop reference cell keeps variant 'reference' and
    claim = false in the event table, so RQ5's window types never contain it. Since v9 the custom elapsed shift is a
    cross-check cell (claim false) too, so the window Feature Mismatch group of rqRules.rq5 has no claimed event left."""
    if not GEN_PYTHON.exists():  # shown with -rs: the real-injection check did NOT run
        pytest.skip(f"generation env python missing ({GEN_PYTHON}): real-injection RQ5 check not run")
    base = _fixture_base(days=3)
    cells = [injection.Cell("numalogic", "partial_drop", "half", variant="reference"),
             injection.Cell("numalogic", "gradual_drift", "medium"),
             injection.Cell("custom", "feature_mismatch_elapsed", "medium", variant="custom")]
    context = injection.BuildContext(base, _small_protocol(), tmp_path / "c", GEN_PYTHON, 11, "eval")
    injection.build(context, cells, log=lambda *a: None)
    events = pd.concat([b.events for b in injection.load_batches(tmp_path / "c")], ignore_index=True)
    drop = events[events["type"] == "partial_drop"]
    assert len(drop) and set(drop["variant"]) == {"reference"} and not drop["claim"].any()
    assert set(drop["claim_reason"]) == {"fixed_value_or_reference"}
    # feed the real event table to RQ5 (every event caught by one window model with two settings)
    settings = [models.setting_id(s) for s in models.IF_SETTINGS[:2]]
    configs = [{"id": f"t-{s}", "frame": "window", "input": "W", "model": "trend_iforest", "setting": s, "seed": 11,
                "baseline": False} for s in settings]
    # the reference events are MISSED, every other event caught: a held-out recall of 1.0 shows they were left out
    records = [{**row, "segment": segment, "config": c["id"],
                **{f"detected_{p}{b}": row["type"] != "partial_drop" for p in ("budget", "evalBudget")
                   for b in (6, 12, 18, 24, 36, 48)}}
               for c in configs for segment in ("tune", "eval") for row in run_eval.event_table(events).to_dict("records")]
    window = pd.DataFrame(aggregate.rq5_tables(_results(records, configs), rq_rules_v13())["window"])
    custom = events[events["generator"] == "custom"]
    assert len(custom) and not custom["claim"].any() and set(custom["claim_reason"]) == {"cross_check_custom"}
    assert set(window["heldOut"]) == {"gradual_drift"}
    assert (window["recallLeaveOut"] == 1.0).all() and (window["recallAllTypes"] == 1.0).all()


def test_cell_states_by_hand():
    cells = [injection.Cell("custom", "feature_mismatch_elapsed", level, variant="custom") for level in ("hard", "easy")]
    hard, easy = (c.id for c in cells)
    manifest = {"batches": {
        "h0": {"cell": hard, "status": "ok", "events": 30},
        "h1": {"cell": hard, "status": "failed", "attempts": 1, "topUp": True},  # filled: a failed top-up changes nothing
        "e0": {"cell": easy, "status": "ok", "events": 20},
        "e1": {"cell": easy, "status": "failed", "attempts": 2}}}
    states = injection.cell_states(manifest, cells, 30, 3)
    assert states[hard] == {"state": "filled", "events": 30, "failedBatches": 1}
    assert states[easy]["state"] == "retry"
    manifest["batches"]["e1"]["attempts"] = 3
    assert injection.cell_states(manifest, cells, 30, 3)[easy]["state"] == "missing"
    del manifest["batches"]["e1"]
    assert injection.cell_states(manifest, cells, 30, 3)[easy]["state"] == "short"


def test_failed_batches_stop_after_max_attempts_and_filled_cells_are_left_alone(tmp_path, monkeypatch):
    base = _fixture_base(days=3)
    protocol = _small_protocol()
    cell = injection.Cell("custom", "feature_mismatch_elapsed", "easy", variant="custom")
    calls = []

    def broken(*args, **kwargs):
        calls.append(kwargs.get("batch"))
        raise RuntimeError("generator broke")

    monkeypatch.setattr(injection, "_realize", broken)
    for run in range(injection.MAX_BATCH_ATTEMPTS + 1):  # the last run tries nothing: every attempt is used
        before = len(calls)
        context = injection.BuildContext(base, protocol, tmp_path / "a", None, 11, "eval")
        manifest = injection.build(context, [cell], log=lambda *a: None)
        if run == injection.MAX_BATCH_ATTEMPTS:
            assert len(calls) == before
    assert manifest["cells"][cell.id]["state"] == "missing"
    assert all(e["attempts"] == injection.MAX_BATCH_ATTEMPTS for e in manifest["batches"].values())
    # a filled cell with a recorded failed top-up: not tried again, state filled
    monkeypatch.undo()
    context = injection.BuildContext(base, protocol, tmp_path / "b", None, 11, "eval")
    manifest = injection.build(context, [cell], log=lambda *a: None)
    assert manifest["cells"][cell.id]["state"] == "filled"
    path = tmp_path / "b" / "manifest.json"
    stored = json.loads(path.read_text(encoding="utf-8"))
    stored["batches"][injection._batch_id(cell, 7)] = {"cell": cell.id, "status": "failed", "attempts": 1, "topUp": True}
    path.write_text(json.dumps(stored), encoding="utf-8")
    calls.clear()
    monkeypatch.setattr(injection, "_realize", broken)
    context = injection.BuildContext(base, protocol, tmp_path / "b", None, 11, "eval")
    manifest = injection.build(context, [cell], log=lambda *a: None)
    assert calls == [] and manifest["cells"][cell.id] == {"state": "filled", "events": manifest["cells"][cell.id]["events"],
                                                          "failedBatches": 1}


def test_row_info_is_kept_per_input():
    source = run_eval.UnitSource(_fixture_base(days=3))
    source.row("eval", "B")
    info = source.row_info("eval", "A")  # not a copy of B's entry
    assert ("rowInfo", "eval", "A") in source._cache and ("rowInfo", "eval", "B") in source._cache
    assert info["targetRows"] == len(source.row("eval", "A").table)


def test_scores_are_float32_values():
    base = _fixture_base(days=3)
    source = run_eval.UnitSource(base)
    adapter = models.REGISTRY["robust_z"]
    model = adapter.fit(run_eval.train_inputs(source, adapter, None, 11), adapter.settings[0], 11, 1)
    assert run_eval.score_units(adapter, model, source.window("eval", False)).dtype == np.float32


def test_combine_answers():
    assert aggregate.combine_answers("yes", "yes") == "yes"
    assert aggregate.combine_answers("no", "no") == "no"
    assert aggregate.combine_answers("yes", "no") == "partial_budget_disagreement"
    assert aggregate.combine_answers("no", "partial") == "partial_budget_disagreement"
    assert aggregate.combine_answers("partial", "partial") == "partial"  # an RQ's own partial stays as it is
    assert aggregate.combine_answers("cannot_judge", "yes") == "cannot_judge"
    assert aggregate.combine_answers("yes", "cannot_judge") == "yes"  # no reference answer: the main answer stands
    assert aggregate.combine_answers("no", None) == "no"


def test_rq1_and_rq2_turn_partial_when_the_evaluation_budget_disagrees(tmp_path):
    results = _fake_results(tmp_path)
    rules = rq_rules_v13()
    # at the evaluation-budget threshold the row model misses every feature-mismatch event: row wins nothing there
    events = results["eval"]
    row = events["config"].str.startswith("row") & (events["design_type"] == "feature_mismatch_window")
    results["eval"].loc[row, "detected_evalBudget24"] = False
    rows = results["configs"]["frame"] == "row"  # and its evaluation-budget thresholds are above every saved tick score
    for b in (6, 12, 18, 24, 36, 48):
        results["configs"].loc[rows, f"threshold_evalBudget{b}"] = 2.0
    one = aggregate.rq1(results, rules)
    assert one["answerTuneThreshold"] == "yes" and one["evalBudget"]["answer"] == "partial"
    assert one["answer"] == "partial_budget_disagreement"
    assert one["evalAlertsPerDay"]["row"] == 20.0
    two = aggregate.rq2(results, rules)
    assert two["main"]["answerTuneThreshold"] == "yes" and two["main"]["evalBudget"]["answer"] == "no"
    assert two["answer"] == "partial_budget_disagreement"
    summary = aggregate.report_summary({"rq1": one, "rq2": two})
    assert summary["rq1"] == {"answer": "partial_budget_disagreement", "tuneThreshold": "yes", "evalBudget": "partial"}
    assert summary["rq2"] == {"answer": "partial_budget_disagreement", "tuneThreshold": "yes", "evalBudget": "no"}


def test_rq2_all_cells_uses_the_same_cells_for_both_frames(tmp_path):
    results = _fake_results(tmp_path)
    rules = _paths.load_protocol()["rqRules"]
    extra = []
    for cid in results["configs"]["id"]:
        frame = cid.split("__")[0]
        for segment, bucket in (("tune", "tune"), ("eval", "eval")):
            for i in range(30):
                if frame == "row":  # an ADBench cell only the row frame scores
                    extra.append((bucket, {**results[bucket].iloc[0].to_dict(), "event_id": f"{segment}-ad-{i}", "config": cid,
                                           "cell": "adbench/adbench_global/single/B/moving_only", "generator": "adbench",
                                           "design_type": "adbench_global", "claim": False}))
                extra.append((bucket, {**results[bucket].iloc[0].to_dict(), "event_id": f"{segment}-zd-{i}", "config": cid,
                                       "cell": "numalogic/zero_drop/medium", "design_type": "zero_drop",
                                       "generator": "numalogic", "structural": True}))
    for bucket in ("tune", "eval"):
        results[bucket] = pd.concat([results[bucket], pd.DataFrame([r for b, r in extra if b == bucket])], ignore_index=True)
    out = aggregate.rq2(results, rules)["sensitivityAllCells"]
    assert "numalogic/zero_drop/medium" in out["cells"]  # structural cell included (design 3.4)
    assert not any(c.startswith("adbench/") for c in out["cells"])  # only the row frame scores it
    empty = {**results, "eval": results["eval"].iloc[0:0], "tune": results["tune"].iloc[0:0]}
    assert aggregate.rq2(empty, rules)["answer"] == "cannot_judge"


def test_report_bundle_is_saved_whole(tmp_path, capsys):
    run_eval.main(["--bundle", "rq2", "--plan", "fx", "--runs", str(tmp_path)])
    saved = json.loads((tmp_path / "report" / "fx" / "rq2.json").read_text(encoding="utf-8"))
    assert saved == {"status": "no_results"} and "rq2.json" in capsys.readouterr().out
    # with results: one row and one window configuration on fixture data
    base = _fixture_base(days=3)
    source, protocol = run_eval.UnitSource(base), _paths.load_protocol()
    for frame, kind, name in (("row", "B", "row_rule"), ("window", "W", "robust_z")):
        adapter = models.REGISTRY[name]
        config = run_eval.Config(frame, "fx", frame, kind, name, models.setting_id(adapter.settings[0]), 11)
        run_eval.run_config(config, adapter, adapter.settings[0], source, {}, protocol, tmp_path / frame / "fx",
                            threads=1, prov={})
    run_eval.main(["--bundle", "rq2", "--plan", "fx", "--runs", str(tmp_path)])
    saved = json.loads((tmp_path / "report" / "fx" / "rq2.json").read_text(encoding="utf-8"))
    assert {"rq1", "rq2", "rq5", "recommendation", "cost"} <= set(saved)
    printed = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert printed["report"].endswith("rq2.json") and set(printed["rq1"]) == {"answer", "tuneThreshold", "evalBudget"}


# ---------------------------------------------------------------- 4th review


def test_no_usable_threshold_means_no_alert_on_evaluation_days(tmp_path, monkeypatch):
    """A tie at the top (every unit the same float32 score): the 'nothing alerts' threshold is the next float64 above
    it. Counting evaluation alerts and detecting events must both find nothing."""
    scores = np.full(500, 0.7, dtype=np.float32)
    units = pd.DataFrame({"adapter": "a", "process": "p", "tick": np.arange(500), "score": scores, "injected": False,
                          "excluded": False})
    found = metrics.thresholds_for_budgets(units, [24], 1.0, max_alert_share=0.01)[24]
    assert found["threshold"] > float(np.float32(0.7)) and np.float32(found["threshold"]) == np.float32(0.7)
    assert metrics.count_non_injected_episodes(units, found["threshold"]) == 0 and not len(metrics.alerts_at(units, found["threshold"]))
    ticks = pd.DataFrame({"event_id": "e", "tick": [3, 4], "score": np.float32(0.7), "excluded": False})
    events = pd.DataFrame({"event_id": ["e"], "start_bin": [2]})
    assert not run_eval.detect(events, ticks, found["threshold"])["detected"].any()
    # the whole configuration: constant scores -> no usable threshold -> 0 evaluation alerts at every budget
    base = _fixture_base(days=3)
    monkeypatch.setattr(run_eval, "score_units", lambda adapter, model, units, chunk=0: np.full(len(units.X), 0.7, np.float32))
    adapter = models.REGISTRY["robust_z"]
    config = run_eval.Config("window", "fx", "window", "W", "robust_z", models.setting_id(adapter.settings[0]), 11)
    result = run_eval.run_config(config, adapter, adapter.settings[0], run_eval.UnitSource(base), {},
                                 _paths.load_protocol(), tmp_path, threads=1, prov={})
    assert result["thresholds"]["budgets"]["budget24"]["noUsableThreshold"]
    for name, observed in result["evalClean"]["observed"].items():
        if name.startswith("budget"):
            assert observed["episodesPerDay"] == 0 and observed["alertShareNonInjected"] == 0


def test_speed_measured_alone_replaces_only_its_configurations(tmp_path):
    configs = pd.DataFrame([{"id": "a", "frame": "row", "input": "B", "model": "iforest", "setting": "s", "p50Ms": 1.0,
                             "p95Ms": 2.0, "p95UsPerUnit": 2.0},
                            {"id": "b", "frame": "row", "input": "B", "model": "ecod", "setting": "default", "p50Ms": 3.0,
                             "p95Ms": 4.0, "p95UsPerUnit": 4.0}])
    (tmp_path / "x.json").write_text(json.dumps({"config": {"frame": "row", "input": "B", "model": "iforest", "setting": "s"},
                                                 "perBatch1000": {"p50Ms": 0.5, "p95Ms": 0.9, "p95UsPerUnit": 0.9}}),
                                     encoding="utf-8")
    out = aggregate.apply_speed({"configs": configs}, tmp_path)["configs"].set_index("id")
    assert out.loc["a", "p95UsPerUnit"] == 0.9 and out.loc["a", "speedSource"] == "measured_alone"
    assert out.loc["b", "p95UsPerUnit"] == 4.0 and out.loc["b", "speedSource"] == "main_run"
    table = aggregate.speed_table({"configs": out.reset_index()}).set_index("model")
    assert table.loc["ecod", "p95UsPerUnit"] == 4.0 and table.loc["ecod", "speedSource"] == "main_run"


def _rq5_rule_results(rule_hit, dead_rule_seeds=(), rule_seeds=(11, 23, 37)):
    """Row RQ5 on ADBench types: iforest's second setting catches everything; the rule catches `rule_hit(i)`."""
    types = ("adbench_global_elapsed", "adbench_cluster_elapsed", "adbench_local")  # v9 generator types of input B
    settings = [models.setting_id(s) for s in models.IF_SETTINGS[:2]]
    configs, records = [], []
    for model, setting_list, seeds in (("iforest", settings, (11, 23, 37)), ("row_rule", ["default"], rule_seeds)):
        for setting, seed in ((s, seed) for s in setting_list for seed in seeds):
            cid = f"{model}-{setting}-{seed}"
            configs.append({"id": cid, "frame": "row", "input": "B", "model": model, "setting": setting, "seed": seed,
                            "baseline": model == "row_rule",
                            "noUsable_budget24": model == "row_rule" and seed in dead_rule_seeds,
                            "noUsable_evalBudget24": model == "row_rule" and seed in dead_rule_seeds})
            for t in types:
                for seg in ("tune", "eval"):
                    hit = (lambda i: setting == settings[1]) if model == "iforest" else rule_hit
                    records += [_event(seg, cid, f"adbench/{t}/single/B/moving_only", "adbench",
                                       injection.DESIGN_TYPES.get(t, t), "single", hit(i), i,
                                       claim=t == "adbench_local", cell_input="B") for i in range(5)]
    results = _results(records, configs)
    for column in ("noUsable_budget24", "noUsable_evalBudget24"):
        results["configs"][column] = [c[column] for c in configs]
    out = pd.DataFrame(aggregate.rq5_tables(results, rq_rules_v13())["row"])
    return out[out["model"] == "iforest"]


def test_rq5_rule_must_be_a_live_comparison():
    # rule recall 0 with live thresholds: compared as it is -> yes
    assert (_rq5_rule_results(lambda i: False)["verdict"] == "yes").all()
    # the rule's threshold is dead on 1 of 3 seeds: fewer than 3 live seeds -> nothing to beat
    dead = _rq5_rule_results(lambda i: False, dead_rule_seeds=(11,))
    assert (dead["verdict"] == "cannot_judge").all() and (dead["ratioOnly"] == "yes").all()
    # no rule result at all -> nothing to beat
    missing = _rq5_rule_results(lambda i: False, rule_seeds=())
    assert (missing["verdict"] == "cannot_judge").all()
