"""Generator interfaces. ADBench local/cluster/global vs the server port (main env); Numalogic and ADBench dependency
need the generation-only environment (marker `generation_env`)."""
import numpy as np
import pandas as pd
import pytest

from research.evaluation.model_selection import _paths, difficulty, realize, windows
from research.evaluation.model_selection.generators import adbench
from research.evaluation.model_selection.tests.fixtures import process_frame


def _reference(rows=300, seed=0):
    rng = np.random.default_rng(seed)
    return np.column_stack([rng.normal(0, 1, rows), rng.normal(5, 2, rows), np.full(rows, 3.0), rng.lognormal(1, .3, rows)])


@pytest.mark.parametrize("mode", ["local", "cluster", "global"])
def test_adbench_matches_server_port(mode):
    _paths.ensure()
    from threadpoolctl import threadpool_limits
    from trainer import synthetic_adbench as server

    reference = _reference()
    ours = adbench.generate_anomalies(reference, 40, mode=mode, seed=7)
    variable = np.ptp(reference, axis=0) > 1e-12
    state = np.random.get_state()
    try:
        np.random.seed(7)
        with threadpool_limits(limits=2):
            values, labels = server._official_generate(np.ascontiguousarray(reference[:, variable]), 40, mode, 7)
    finally:
        np.random.set_state(state)
    expected = np.tile(reference[0], (40, 1))
    expected[:, variable] = values[labels == 1]
    assert np.allclose(ours["anomalies"], expected, rtol=0, atol=1e-9)
    assert ours["constantColumns"] == [2] and (ours["anomalies"][:, 2] == 3.0).all()
    assert server.COMMIT == adbench.COMMIT and server.SOURCE_SHA256 == adbench.SOURCE_SHA256


def test_adbench_rejects_bad_input_and_restores_rng():
    with pytest.raises(ValueError):
        adbench.generate_anomalies(np.ones((20, 3)), 5, mode="global", seed=1)
    np.random.seed(123)
    before = np.random.get_state()[1].copy()
    adbench.generate_anomalies(_reference(), 5, mode="global", seed=1, fit_rows=100)
    assert (np.random.get_state()[1] == before).all()


def test_local_benchmark_window_events_and_server_profile():
    from research.evaluation.model_selection.generators import local_benchmark, numalogic_gen

    frame = process_frame(minutes=120, per_minute=6, extras=False, keys=(("DB.READER", "P_A"),))
    bins = windows.bin_table(windows.aggregate_fast(frame))
    series = numalogic_gen.dense_series(bins, "DB.READER", "P_A")
    first = series.attrs["first_bin"]
    for scenario, level, column in (("time_burst", "medium", "arrivals"), ("input_stop", "easy", "arrivals"),
                                    ("gradual_degradation", "hard", "elapsed_p95")):
        event, target = local_benchmark.window_event(series, {"event_id": scenario, "adapter": "DB.READER", "process": "P_A",
                                                              "start_bin": first + 30, "scenario": scenario, "level": level,
                                                              "index": 1}, base_seed=5)
        assert event["generator"] == "local_benchmark" and event["end_bin"] >= event["start_bin"]
        assert target[column].notna().all() and len(target) == event["end_bin"] - event["start_bin"] + 1
    # gradual degradation: the added part (target - current) never decreases, whatever the shape
    current = series["elapsed_p95"].ffill().bfill().to_numpy()[target["bin"].to_numpy() - first]
    added = target["elapsed_p95"].to_numpy() - current
    assert event["shape"] == "stairs" and (np.diff(added) >= -1e-9).all() and added[-1] > 0
    # the increment is based on the reference (training) series when one is given
    doubled = series.assign(elapsed_p95=series["elapsed_p95"] * 2)
    event_ref, _ = local_benchmark.window_event(series, {"event_id": "g", "adapter": "DB.READER", "process": "P_A",
                                                         "start_bin": first + 30, "scenario": "gradual_degradation",
                                                         "level": "hard", "index": 1}, base_seed=5, reference=doubled)
    assert event_ref["increment_ms"] == pytest.approx(2 * event["increment_ms"])
    # server P04 on invented rows with parents that contain them
    rows = realize.prepare_rows(frame)
    tx = rows.groupby("transactionId", observed=True).agg(startTime=("startTime", "min"), endTime=("endTime", "max")).reset_index()
    tx["processHubId"], tx["retryCount"], tx["interfaceId"] = "H1", 0.0, "IF1"
    tx["endTime"] = tx["endTime"] + pd.Timedelta(seconds=30)
    out = local_benchmark.server_profile_inject(rows.iloc[:200], rows.iloc[200:400], tx, scenario="P04", severity=2, seed=1,
                                                target_rows=10)
    assert out["summary"]["generated"] == 10 and set(out["changes"]["field"]) == {"total_count"}
    applied = local_benchmark.apply_server_changes(rows, out["changes"], "P04-1")
    assert applied["injected"].sum() == 10
    strict = local_benchmark.server_profile_inject(rows.iloc[:200], rows.iloc[200:400], tx, scenario="P02", severity=3, seed=1,
                                                   target_rows=10, variant="server")
    assert strict["summary"]["variant"] == "server" and strict["summary"]["generated"] == 10  # parents end 30 s later
    tight = tx.assign(endTime=tx["endTime"] - pd.Timedelta(seconds=30))  # parent ends with its last row: no headroom
    blocked = local_benchmark.server_profile_inject(rows.iloc[:200], rows.iloc[200:400], tight, scenario="P02", severity=3,
                                                    seed=1, target_rows=10, variant="server")
    assert blocked["summary"]["generated"] == 0
    assert set(blocked["summary"]["rejectReasons"]) == {"insufficient_parent_or_dependency_headroom"}
    relaxed = local_benchmark.server_profile_inject(rows.iloc[:200], rows.iloc[200:400], tx, scenario="P02", severity=3,
                                                    seed=1, target_rows=10)
    assert relaxed["summary"]["variant"] == "relaxed_parent" and relaxed["summary"]["generated"] == 10
    median = float(rows.iloc[:200]["elapsed_ms"].median())
    applied = local_benchmark.apply_server_changes(rows, relaxed["changes"], "P02-1")
    moved = applied[applied["event_id"] == "P02-1"]
    added = (moved["elapsed_ms"] - rows.loc[moved.index, "elapsed_ms"]).to_numpy()
    assert len(moved) == 10 and np.allclose(added, median * 2, atol=1.0)  # severity 3 -> multiplier 3 -> + 2 x median


@pytest.mark.generation_env
def test_numalogic_generator_injects_and_scales():
    from research.evaluation.model_selection.generators import numalogic_gen

    frame = process_frame(minutes=600, per_minute=6, extras=False, keys=(("DB.READER", "P_A"),), seed=3)
    frame["startTime"] = frame["startTime"] + pd.to_timedelta(np.random.default_rng(1).integers(0, 3, len(frame)), unit="min")
    frame["endTime"] = frame["startTime"] + pd.to_timedelta(frame["elapsed_ms"], unit="ms")
    # build bins without the main-env server import path: minute = floor of KST time as UTC epoch minute
    start_bin = ((frame["startTime"] - pd.Timedelta(hours=9)).astype("int64") // 60_000_000_000).astype(int)
    end_bin = ((frame["endTime"] - pd.Timedelta(hours=9)).astype("int64") // 60_000_000_000).astype(int)
    arrivals = start_bin.value_counts()
    completions = end_bin.value_counts()
    p95 = frame.groupby(end_bin)["elapsed_ms"].quantile(.95)
    index = sorted(set(arrivals.index) | set(completions.index))
    bins = pd.DataFrame({"adapter": "DB.READER", "process": "P_A", "bin": index,
                         "arrivals": arrivals.reindex(index).fillna(0).to_numpy(),
                         "completions": completions.reindex(index).fillna(0).to_numpy(),
                         "fail_rate": 0.0, "elapsed_p95": p95.reindex(index).to_numpy()})
    first = int(bins["bin"].min())
    plan = pd.DataFrame([{"event_id": f"E{i}", "adapter": "DB.READER", "process": "P_A", "start_bin": first + 60 + 90 * i,
                          "type": kind, "level": "medium", "seed": 10 + i}
                         for i, kind in enumerate(["sudden_spike_count", "sudden_spike_count_elapsed", "feature_mismatch_window",
                                                   "partial_drop", "zero_drop", "gradual_drift"])])
    with pytest.raises(ValueError):
        numalogic_gen.generate(bins, plan)  # the evaluation segment must not silently become the reference
    events, targets, skipped = numalogic_gen.generate(bins, plan, allow_segment_reference=True)
    # block position: global/collective/full-stop/ramp start at the planned minute; causal starts inside its span
    starts = events.set_index("event_id")["start_bin"]
    planned = plan.set_index("event_id")["start_bin"]
    for event_id in ("E0", "E1", "E3", "E4", "E5"):
        assert starts[event_id] == planned[event_id], event_id
    # 6 completions a minute x a fail-rate step of 3 x 0.01: a per-minute round gave no failure; the event total is
    # rounded once (carried rounding), so the causal event is generated with round(expected) failed rows
    assert skipped == [] and "E2" in set(events["event_id"])
    causal_event = events.set_index("event_id").loc["E2"]
    assert causal_event["added_failures"] == numalogic_gen.round_half_up(causal_event["expected_added_failures"]) >= 1
    assert (events["note"].fillna("") == "").all(), events["note"].tolist()
    assert (events["end_bin"] >= events["start_bin"]).all()
    assert set(events["magnitude"]) == {"rescaled", "custom"} and "direction_forced" in events
    series = numalogic_gen.dense_series(bins, "DB.READER", "P_A")
    scale = numalogic_gen.channel_scale(series, "arrivals")
    median = difficulty.active_count_median(series["arrivals"])
    spike = targets[targets["event_id"] == "E0"]
    assert len(spike) == 10
    base = np.log1p(series["arrivals"].to_numpy()[spike["bin"].to_numpy() - first])
    shift = np.log1p(spike["arrivals"].to_numpy()) - base
    wanted = difficulty.count_shift(median, difficulty.COUNT_MULTIPLES["medium"])  # x2 of the active median
    assert abs(shift.mean() - wanted) < 0.1 and events.set_index("event_id").loc["E0", "target_multiple"] == 2.0
    drop = targets[targets["event_id"] == "E3"]
    drop_shift = np.log1p(series["arrivals"].to_numpy()[drop["bin"].to_numpy() - first]) - np.log1p(drop["arrivals"].to_numpy())
    assert abs(np.nanmean(drop_shift) - difficulty.count_shift(median, 0.5)) < 0.15  # partial drop: half of the median
    zero = targets[targets["event_id"] == "E4"]
    assert len(zero) == difficulty.ZERO_DROP_MINUTES["medium"] and (zero["arrivals"] == 0).all()
    assert set(events["variant"]) == {"original", "custom", "structure_change", "fixed_value"}  # drift: trend inside
    # busier key: the same fail-rate step adds failures, so the causal event is generated
    busy = bins.assign(arrivals=bins["arrivals"] * 100, completions=bins["completions"] * 100)
    events_busy, targets_busy, skipped_busy = numalogic_gen.generate(busy, plan[plan["event_id"] == "E2"],
                                                                         allow_segment_reference=True)
    assert not skipped_busy and events_busy.loc[0, "variant"] == "fixed_value" and events_busy.loc[0, "added_failures"] > 0
    causal = targets_busy[targets_busy["event_id"] == "E2"]
    assert causal["completions"].notna().any() and causal["fail_rate"].notna().any() and causal["arrivals"].isna().all()
    # native magnitude keeps Numalogic's own size (no rescale to the level)
    # training reference: scales and the count median come from the reference bins, not the segment
    reference = bins.assign(arrivals=bins["arrivals"] * 3)
    ref_events, ref_targets, _ = numalogic_gen.generate(bins, plan[plan["event_id"] == "E0"], reference_bins=reference)
    assert ref_events.loc[0, "scale_basis"] == "key"
    assert ref_events.loc[0, "count_median"] == difficulty.active_count_median(reference["arrivals"])
    native, native_targets, _ = numalogic_gen.generate(bins, plan[plan["event_id"] == "E0"], magnitude="native",
                                                           allow_segment_reference=True)
    assert native.loc[0, "magnitude"] == "native" and not native.loc[0, "scaled"]
    moved = np.log1p(native_targets["arrivals"].to_numpy()) - base
    assert abs(moved.mean() - native.loc[0, "native_sigma"] * scale.sigma) < 0.5 * scale.sigma


def _count_bins(process: str, minutes: int, adapter: str = "DB.READER", start: int = 30_000_000) -> pd.DataFrame:
    rng = np.random.default_rng(len(process))
    arrivals = np.tile([5.0, 6.0, 7.0], minutes // 3 + 1)[:minutes]  # active-minute median exactly 6
    return pd.DataFrame({"adapter": adapter, "process": process, "bin": np.arange(start, start + minutes),
                         "arrivals": arrivals, "completions": arrivals, "fail_rate": 0.0,
                         "elapsed_p95": rng.lognormal(6, 0.2, minutes)})


@pytest.mark.generation_env
def test_count_spike_reaches_absolute_multiples_of_the_training_median():
    from research.evaluation.model_selection.generators import numalogic_gen

    train = _count_bins("P_A", 600)
    segment = _count_bins("P_A", 300, start=30_001_000)
    plan = pd.DataFrame([{"event_id": f"C{level}", "adapter": "DB.READER", "process": "P_A",
                          "start_bin": 30_001_000 + 60 + 80 * i, "type": "sudden_spike_count", "level": level, "seed": 7 + i}
                         for i, level in enumerate(("hard", "medium", "easy"))])
    events, targets, skipped = numalogic_gen.generate(segment, plan, reference_bins=train)
    assert not skipped and (events["count_median"] == 6.0).all() and (events["scale_basis"] == "key").all()
    # median 6 -> Hard about 9, Medium about 12, Easy about 30 arrivals a minute (block mean, +-15% for the Numalogic
    # shape and rounding to whole counts)
    expected = {"hard": 9.0, "medium": 12.0, "easy": 30.0}
    for event in events.itertuples():
        block = targets[targets["event_id"] == event.event_id]["arrivals"].dropna()
        assert abs(block.mean() - expected[event.level]) <= 0.15 * expected[event.level], (event.level, block.mean())
        assert abs(event.realized_multiple - expected[event.level] / 6.0) <= 0.15 * expected[event.level] / 6.0


@pytest.mark.generation_env
def test_count_reference_falls_back_to_adapter_and_skips_without_any():
    from research.evaluation.model_selection.generators import numalogic_gen

    # the key has 10 active training minutes (< 30): the adapter's other key (median 6) is used instead
    train = pd.concat([_count_bins("P_A", 10).assign(arrivals=40.0, completions=40.0), _count_bins("P_B", 600)])
    segment = pd.concat([_count_bins("P_A", 300, start=30_001_000),
                         _count_bins("P_C", 300, adapter="FILE", start=30_001_000)])
    plan = pd.DataFrame([{"event_id": "A1", "adapter": "DB.READER", "process": "P_A", "start_bin": 30_001_100,
                          "type": "sudden_spike_count", "level": "medium", "seed": 3},
                         {"event_id": "F1", "adapter": "FILE", "process": "P_C", "start_bin": 30_001_100,
                          "type": "sudden_spike_count", "level": "medium", "seed": 3}])
    events, _, skipped = numalogic_gen.generate(segment, plan, reference_bins=train)
    row = events.set_index("event_id").loc["A1"]
    adapter_median = float(np.median(np.r_[np.full(10, 40.0), _count_bins("P_B", 600)["arrivals"]]))
    assert row["scale_basis"] == "adapter" and row["count_median"] == adapter_median
    assert skipped == [{"event_id": "F1", "type": "sudden_spike_count", "level": "medium", "reason": "no_training_reference"}]


@pytest.mark.generation_env
def test_adbench_dependency_runs_in_generation_env():
    reference = _reference(rows=400)
    reference[:, 1] = reference[:, 0] * 2 + np.random.default_rng(1).normal(0, .1, 400)
    out = adbench.generate_anomalies(reference, 30, mode="dependency", seed=3)
    anomalies = out["anomalies"]
    assert anomalies.shape == (30, 4) and np.isfinite(anomalies).all()
    # relation broken: correlation of the two linked columns falls well below the reference's
    assert abs(np.corrcoef(anomalies[:, 0], anomalies[:, 1])[0, 1]) < 0.8 < abs(np.corrcoef(reference[:, 0], reference[:, 1])[0, 1])


@pytest.mark.generation_env
def test_adbench_dependency_moving_only_touches_only_given_columns():
    reference = _reference(rows=400)
    reference[:, 1] = reference[:, 0] * 2 + np.random.default_rng(1).normal(0, .1, 400)
    out = adbench.generate_anomalies(reference, 20, mode="dependency", seed=3, columns=[0, 1])
    assert out["variant"] == "moving_only" and set(out["injectedColumns"]) <= {0, 1}
    untouched = [i for i in range(reference.shape[1]) if i not in out["injectedColumns"]]
    np.testing.assert_array_equal(out["anomalies"][:, untouched], np.repeat(reference[:1, untouched], 20, axis=0))


def test_elapsed_steps_modes():
    scale = difficulty.Scale(center=float(np.log1p(1000.0)), sigma=0.05, raw_sigma=0.05, basis="key", n=100)
    for level, multiple in difficulty.ELAPSED_MULTIPLES.items():
        assert difficulty.elapsed_steps(scale, level, "sigma") == difficulty.SIGMA_STEPS[level]
        steps = difficulty.elapsed_steps(scale, level, "sigma_or_multiple")
        assert steps > difficulty.SIGMA_STEPS[level]  # a narrow key: the multiple decides
        assert 0 <= difficulty.multiple_of_median(scale, steps) - multiple < 1e-6  # never a hair under the multiple
    wide = difficulty.Scale(center=float(np.log1p(1000.0)), sigma=1.0, raw_sigma=1.0, basis="key", n=100)
    assert difficulty.elapsed_steps(wide, "medium", "sigma_or_multiple") == 3.0  # +3 sigma is already above 3x
    with pytest.raises(ValueError):
        difficulty.elapsed_steps(scale, "medium", "other")


@pytest.mark.generation_env
def test_elapsed_mode_and_per_plan_native_magnitude():
    from research.evaluation.model_selection.generators import numalogic_gen

    train = _count_bins("P_A", 600)
    segment = _count_bins("P_A", 400, start=30_001_000)
    plan = pd.DataFrame([{"event_id": f"D{i}", "adapter": "DB.READER", "process": "P_A",
                          "start_bin": 30_001_000 + 40 + 120 * i, "type": kind, "level": "hard", "seed": 3 + i,
                          "magnitude": magnitude}
                         for i, (kind, magnitude) in enumerate((("sudden_spike_count_elapsed", "rescaled"),
                                                                ("gradual_drift", "rescaled"),
                                                                ("sudden_spike_count_elapsed", "native")))])
    sigma, _, _ = numalogic_gen.generate(segment, plan, reference_bins=train, elapsed_mode="sigma")
    multiple, _, _ = numalogic_gen.generate(segment, plan, reference_bins=train, elapsed_mode="sigma_or_multiple")
    sigma, multiple = sigma.set_index("event_id"), multiple.set_index("event_id")
    for event_id in ("D0", "D1"):
        assert sigma.loc[event_id, "target_sigma"] == 2.0 and sigma.loc[event_id, "x_median_elapsed"] < 2.0
        assert abs(multiple.loc[event_id, "x_median_elapsed"] - 2.0) < 1e-6 and multiple.loc[event_id, "target_sigma"] > 2.0
        assert multiple.loc[event_id, "elapsed_mode"] == "sigma_or_multiple"
    assert sigma.loc["D2", "magnitude"] == "native" and not sigma.loc["D2", "scaled"]
    # 3-a G7 end target (protocol v10): the constant k x key median, recorded on the drift event
    drift = sigma.loc["D1"]
    assert np.isfinite(drift["g7_target_elapsed"]) and drift["g7_target_elapsed"] > 0
    assert np.isnan(sigma.loc["D2", "g7_target_elapsed"]) or sigma.loc["D2", "g7_target_elapsed"] > 0


@pytest.mark.generation_env
def test_zero_drop_global_keeps_numalogic_size_floored_at_zero():
    """Zero-Drop main cell: Numalogic global (sign -) with its own size, floored at 0, length = the level's minutes;
    the share of event minutes at 0 arrivals is recorded (G7 reads it)."""
    from research.evaluation.model_selection.generators import numalogic_gen

    segment = _count_bins("P_A", 400, start=30_001_000)
    plan = pd.DataFrame([{"event_id": f"Z{i}", "adapter": "DB.READER", "process": "P_A",
                          "start_bin": 30_001_000 + 50 + 100 * i, "type": "zero_drop_global", "level": level,
                          "seed": 5 + i, "magnitude": "rescaled"} for i, level in enumerate(("hard", "medium", "easy"))])
    events, targets, skipped = numalogic_gen.generate(segment, plan, reference_bins=segment)
    assert not skipped and set(events["magnitude"]) == {"native"} and events["target_sigma"].isna().all()
    series = numalogic_gen.dense_series(segment, "DB.READER", "P_A")
    for event in events.itertuples():
        block = targets[targets["event_id"] == event.event_id]
        assert len(block) == difficulty.ZERO_DROP_MINUTES[event.level]
        before = series["arrivals"].to_numpy()[block["bin"].to_numpy() - series.attrs["first_bin"]]
        after = block["arrivals"].fillna(pd.Series(before, index=block.index)).to_numpy()
        assert (after >= 0).all() and (after <= before).all() and (after < before).any()  # down, never below 0
        assert event.zero_minute_share == pytest.approx(float(np.mean(after == 0)))  # reaching 0 is measured, not forced
        assert "floor at 0" in event.strength_rule


@pytest.mark.generation_env
def test_gradual_drift_is_a_linear_trend_reaching_the_strength_point():
    """Drift main cell: SyntheticTSGenerator.trend() added inside the interval: the added amount grows linearly from 0
    and the last minute is (target - median) above where it was; the target is the confirmed rule (2x / 3x / 5x or more)."""
    from research.evaluation.model_selection.generators import numalogic_gen

    segment = _count_bins("P_A", 400, start=30_001_000)
    plan = pd.DataFrame([{"event_id": f"T{i}", "adapter": "DB.READER", "process": "P_A",
                          "start_bin": 30_001_000 + 20 + 120 * i, "type": "gradual_drift", "level": level, "seed": 9}
                         for i, level in enumerate(("x1_2", "medium", "easy"))])
    events, targets, _ = numalogic_gen.generate(segment, plan, reference_bins=segment, elapsed_mode="sigma_or_multiple")
    series = numalogic_gen.dense_series(segment, "DB.READER", "P_A")
    scale = numalogic_gen.channel_scale(series, "elapsed_p95")
    for event in events.itertuples():
        block = targets[targets["event_id"] == event.event_id].sort_values("bin")
        assert len(block) == 60
        before = series["elapsed_p95"].to_numpy()[block["bin"].to_numpy() - series.attrs["first_bin"]]
        added = block["elapsed_p95"].to_numpy() - before
        steps = np.diff(added)
        assert abs(added[0]) < 1.0 and np.allclose(steps, steps.mean(), atol=1.0)  # linear, rounded to whole ms
        wanted = {"x1_2": 1.2, "medium": 3.0, "easy": 5.0}[event.level]
        assert event.x_median_elapsed >= wanted - 1e-6
        reach = np.expm1(scale.center + event.target_sigma * scale.sigma) - np.expm1(scale.center)
        assert abs(added[-1] - reach) <= 1.0 and event.trend_slope_ms == pytest.approx(reach / 59)


@pytest.mark.generation_env
def test_reference_points_and_training_record():
    """Reference points use the multiple alone (1.2x); the size follows the reference bins and is also recorded
    against the record bins (training)."""
    from research.evaluation.model_selection.generators import numalogic_gen

    segment = _count_bins("P_A", 300, start=30_001_000)
    train = _count_bins("P_A", 600).assign(arrivals=lambda f: f["arrivals"] * 2)  # training median 12, segment 6
    plan = pd.DataFrame([{"event_id": "R1", "adapter": "DB.READER", "process": "P_A", "start_bin": 30_001_100,
                          "type": "sudden_spike_count", "level": "x1_2", "seed": 4},
                         {"event_id": "R2", "adapter": "DB.READER", "process": "P_A", "start_bin": 30_001_200,
                          "type": "sudden_spike_count_elapsed", "level": "x1_5", "seed": 4}])
    events, _, _ = numalogic_gen.generate(segment, plan, reference_bins=segment, record_bins=train,
                                          elapsed_mode="sigma_or_multiple")
    events = events.set_index("event_id")
    assert events.loc["R1", "target_multiple"] == 1.2 and events.loc["R1", "count_median"] == 6.0
    assert events.loc["R1", "count_median_train"] == 12.0 and events.loc["R1", "target_multiple_train"] == pytest.approx(0.6)
    assert abs(events.loc["R2", "x_median_elapsed"] - 1.5) < 1e-6 and events.loc["R2", "target_multiple"] == 1.5
    assert "reference point" in events.loc["R1", "strength_rule"]


@pytest.mark.generation_env
def test_fail_rate_rows_are_carried_over_the_event_on_a_quiet_key():
    """Numalogic window FM cell on a key with 2 completions a minute: a per-minute round of the fail-rate increase
    gives 0 failed rows every minute; the carried rounding makes round(sum of the per-minute increases) failed rows
    over the event, and the same seed gives the same rows."""
    from research.evaluation.model_selection.generators import numalogic_gen

    frame = process_frame(minutes=400, per_minute=2, extras=False, keys=(("DB.READER", "P_A"),), seed=5)
    frame["endTime"] = frame["startTime"] + pd.to_timedelta(frame["elapsed_ms"], unit="ms")
    rows = realize.prepare_rows(frame)
    agg = windows.bin_table(windows.aggregate_fast(rows))
    bins = agg[["adapter", "process", "bin", "arrivals", "completions", "fail_rate", "elapsed_p95"]].copy()
    first = int(bins["bin"].min())
    plan = pd.DataFrame([{"event_id": "F0", "adapter": "DB.READER", "process": "P_A", "start_bin": first + 200,
                          "type": "feature_mismatch_window", "level": "medium", "seed": 21}])
    events, targets, skipped = numalogic_gen.generate(bins, plan, allow_segment_reference=True)
    assert not skipped and len(events) == 1
    event = events.iloc[0]
    block = targets[targets["event_id"] == "F0"]
    per_minute = (block["fail_rate"].fillna(0) * block["completions"].fillna(2)).to_numpy()
    assert (np.round(per_minute[per_minute > 0]) == 0).all()  # quiet key: every minute alone rounds to no failure
    assert event["added_failures"] == numalogic_gen.round_half_up(event["expected_added_failures"]) >= 1
    table = events[["event_id", "adapter", "process", "start_bin", "end_bin"]]
    first_run = realize.realize(rows, table, targets, seed=11)
    again = realize.realize(rows, table, targets, seed=11)
    log = first_run.log[0]
    assert log["failuresSet"] >= 1 and log["failuresSet"] == numalogic_gen.round_half_up(log["failuresExpected"])
    # the generator's expected failed rows and realize's expected value are the same number
    assert log["failuresExpected"] == pytest.approx(event["expected_added_failures"])
    made = first_run.rows[(first_run.rows["event_id"] == "F0") & (first_run.rows["status"] == "F")]
    assert len(made) == log["failuresSet"]
    assert set(made["uid"]) == set(again.rows.loc[(again.rows["event_id"] == "F0") & (again.rows["status"] == "F"), "uid"])


@pytest.mark.generation_env
def test_adbench_transcription_equals_upstream_file():
    """The upstream ADBench file (kept outside Git; path in ADBENCH_UPSTREAM_FILE) has the pinned hash, and its
    `generate_realistic_synthetic` — read as text, only that method executed, the adbench.* imports left out (used by
    __init__ only) — gives bit-identical output to `_upstream` in all four modes on made-up data."""
    import ast
    import hashlib
    import os
    import types
    from pathlib import Path

    path = os.environ.get("ADBENCH_UPSTREAM_FILE")
    if not path or not Path(path).is_file():
        pytest.skip("ADBENCH_UPSTREAM_FILE not set (upstream file not present)")
    raw = Path(path).read_bytes()
    assert hashlib.sha256(raw).hexdigest() == adbench.SOURCE_SHA256
    tree = ast.parse(raw.decode("utf-8"))
    cls = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == "DataGenerator")
    method = next(n for n in cls.body if isinstance(n, ast.FunctionDef) and n.name == "generate_realistic_synthetic")
    imports = [n for n in tree.body if isinstance(n, (ast.Import, ast.ImportFrom))
               and not (isinstance(n, ast.ImportFrom) and (n.module or "").startswith("adbench"))]
    namespace: dict = {}
    exec(compile(ast.Module(body=imports + [method], type_ignores=[]), path, "exec"), namespace)
    upstream = namespace["generate_realistic_synthetic"]
    for mode in adbench.MODES:
        for case, (n, d, a) in enumerate([(400, 2, 40), (300, 3, 25), (500, 4, 60)]):
            rng = np.random.default_rng(100 + case)
            X = np.column_stack([rng.normal(size=n), rng.normal(size=n) * 0.5 + rng.normal(size=n)]
                                + [rng.gamma(2.0, size=n) for _ in range(d - 2)])
            y = np.r_[np.zeros(n - a, int), np.ones(a, int)]
            seed = 7 + case
            np.random.seed(seed)
            x_up, y_up = upstream(types.SimpleNamespace(seed=seed), X.copy(), y.copy(), mode, adbench.ALPHA,
                                  adbench.PERCENTAGE)
            np.random.seed(seed)
            x_port, y_port = adbench._upstream(X.copy(), y.copy(), mode, adbench.ALPHA, adbench.PERCENTAGE, seed)
            assert x_up.shape == x_port.shape and np.array_equal(x_up, x_port) and np.array_equal(y_up, y_port), (mode, case)
