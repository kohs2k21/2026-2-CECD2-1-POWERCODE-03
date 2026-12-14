"""Cell catalog, strength points, midnight guard, input Bx and the validity checks (validity.py) on small invented
tables (no customer values)."""
import json

import numpy as np
import pandas as pd
import pytest

from research.evaluation.model_selection import _paths, data, dataset, difficulty, events, injection, validity
from research.evaluation.model_selection.tests.fixtures import process_frame
from research.evaluation.model_selection.tests.test_harness import GEN_PYTHON, _fixture_base


# ---------------------------------------------------------------- catalog, strength points, planning

def test_every_catalog_cell_has_its_mapping_fields_and_cause_card():
    protocol = _paths.load_protocol()
    rules = protocol["validity"]["G1"]
    cells = injection.default_cells(protocol)
    assert cells and injection.skipped_cells() == {}
    for cell in cells:
        entry = injection.cell_entry(cell, protocol)
        assert entry is not None, cell.id
        assert validity.check_g1(entry, protocol["injection"]["causeCards"], rules)["pass"], cell.id
        assert entry["role"] in injection.ROLES and entry["modification"] in injection.MODIFICATIONS
    mains = [injection.cell_entry(c, protocol) for c in cells if injection.cell_entry(c, protocol)["role"] == "main"]
    # protocol v14 (user 12/12): every verified sub-type (1-a ... 3-b) has a main cell; 4-a / 4-b have none (reference
    # cells only) and 4-c is judged by the server path rules (not a value cell)
    assert {e["subType"] for e in mains} == {"1-a", "1-b", "2-a", "2-b", "3-a", "3-b"}
    assert {e["userType"] for e in mains} == {"sudden_spike", "zero_drop", "gradual_drift"}
    broken = {**injection.cell_entry(cells[0], protocol), "causeCard": "missing"}
    assert not validity.check_g1(broken, protocol["injection"]["causeCards"], rules)["pass"]


def test_claim_follows_the_role_and_the_strength_point():
    flags = injection.claim_flags
    assert flags(injection.Cell("numalogic", "gradual_drift", "hard", variant="structure_change"), 2.0) == (True, "")
    assert flags(injection.Cell("numalogic", "gradual_drift", "x1_5", variant="structure_change"), 1.5) == (
        False, "strength_reference_point")
    zero = injection.Cell("numalogic", "zero_drop", "hard", variant="custom")
    # a fallback cell (role decided by the catalog entry) never claims by itself; v14 has no fallback cell any more:
    # the full-stop custom cell is a reference cell
    assert flags(zero, None, {**injection.cell_entry(zero), "role": "fallback"}) == (False, "fallback_custom_pending")
    assert flags(zero, None) == (False, "fixed_value_or_reference")
    assert flags(injection.Cell("custom", "feature_mismatch_elapsed", "easy", variant="custom"), 5.0) == (False, "cross_check_custom")
    assert flags(injection.Cell("numalogic", "sudden_spike_count_elapsed", "medium", variant="native"), 3.0) == (
        False, "public_generator_native")
    assert flags(injection.Cell("adbench", "adbench_global", "single", "B", "moving_only"), None) == (False, "not_in_catalog")
    # count-only spike: Hard is 1.5x (below 2x) -> recorded like a reference point, never claimed; 2x and 5x are judged
    count = injection.Cell("numalogic", "sudden_spike_count", "medium")
    as_main = {**injection.cell_entry(count), "role": "main"}  # v13 role (v14: a reference cell, never claimed)
    assert flags(injection.Cell("numalogic", "sudden_spike_count", "hard"), None, as_main) == (False, "strength_reference_point")
    assert flags(count, None, as_main) == (True, "")
    assert flags(count, None) == (False, "fixed_value_or_reference")
    assert difficulty.point_kind("hard", "sudden_spike_count") == "reference"
    assert difficulty.point_kind("hard", "sudden_spike_count_elapsed") == "judge"
    main = injection.default_cells(_paths.load_protocol(), roles=["main"])
    assert {c.generator for c in main} == {"numalogic", "gutentag"}  # v14: the sub-type counting cells (ADBench: reference)


def test_strength_points_reference_multiples_and_rules():
    scale = difficulty.Scale(center=float(np.log1p(1000.0)), sigma=0.5, raw_sigma=0.5, basis="key", n=100)
    for level, multiple in difficulty.REFERENCE_MULTIPLES.items():
        steps = difficulty.elapsed_steps(scale, level, "sigma_or_multiple")
        assert abs(difficulty.multiple_of_median(scale, steps) - multiple) < 1e-6  # multiple alone, no sigma step
        assert difficulty.count_multiple(level) == multiple
    assert difficulty.count_multiple("hard") == 1.5
    assert difficulty.strength_rank("x1_2") < difficulty.strength_rank("x1_5") < difficulty.strength_rank("hard")
    assert "larger of +3 sigma and 3x" in difficulty.strength_rule("medium")
    protocol = _paths.load_protocol()["difficulty"]
    assert difficulty.REFERENCE_MULTIPLES == protocol["strengthPoints"]["referenceMultiples"]
    assert list(difficulty.STRENGTH_ORDER) == protocol["strengthPoints"]["order"]
    assert {k: list(v) for k, v in difficulty.BELOW_TWO_TIMES.items()} == protocol["strengthPoints"]["belowTwoTimes"]


def test_no_event_minute_falls_right_after_midnight():
    start = 30_000_000 - (30_000_000 + events.KST_OFFSET_MINUTES) % 1440  # a KST midnight
    minutes = np.arange(start, start + 3 * 1440)
    ticks = pd.DataFrame({"adapter": "A", "process": "P", "tick": minutes, "not_ready": None})
    plan = events.plan_events(ticks, [("zero_drop_global", "easy")], ratio=0.0, seed=1, guard=0, min_per_cell=60,
                              midnight_guard=30)
    assert len(plan)
    for row in plan.itertuples(index=False):
        assert not events.touches_midnight(row.start_bin, row.start_bin + 29, 30)
    assert events.touches_midnight(start + 1440 - 2, start + 1440 + 3, 30) and not events.touches_midnight(start + 31, start + 40, 30)


def test_input_bx_adds_transaction_offset_and_predecessor_ratio():
    frame = process_frame(minutes=30, per_minute=2, extras=False)
    prepared = dataset.realize.prepare_rows(frame)
    train = prepared[prepared["status"] == "S"]
    state = data.fit_row_inputs(train, pd.Series(True, index=train.index))
    matrix, _ = data.row_inputs(prepared, state, "Bx")
    b, _ = data.row_inputs(prepared, state, "B")
    assert list(matrix.columns) == [*b.columns, *data.ROW_FEATURES_BX_ADD]
    first = prepared["process"] == "P_A"
    assert (matrix.loc[first, "tx_start_offset_ms"] == 0).all() and (matrix.loc[first, "pred_elapsed_ratio"] == 0).all()
    second = prepared["process"] == "P_B"
    elapsed_a = prepared.loc[first, "elapsed_ms"].to_numpy()
    np.testing.assert_allclose(matrix.loc[second, "pred_elapsed_ratio"].to_numpy(),
                               prepared.loc[second, "elapsed_ms"].to_numpy() / elapsed_a)
    assert (matrix.loc[second, "tx_start_offset_ms"] > elapsed_a).all()  # P_B starts after P_A ends


# ---------------------------------------------------------------- check boundaries on hand-made tables

def _cell_data(cell, entry=None, **parts):
    empty = pd.DataFrame()
    return validity.CellData(cell, entry, parts.get("events", empty), parts.get("rows_changed", empty),
                             np.zeros(0, np.int64), parts.get("bins", empty), parts.get("window", empty),
                             parts.get("rows", {}), parts.get("logs", []), planned=parts.get("planned", 0),
                             dropped=parts.get("dropped", {}), failed_logs=parts.get("failed_logs", []))


def test_g2_counts_impossible_rows_and_discard_share_boundary():
    base = _fixture_base()
    rules = _paths.load_protocol()["validity"]["G2"]
    rows = base.segment_rows("tune").head(3)
    changed = rows[["uid", "adapter", "process", "startTime", "endTime", "status"]].copy()
    changed["clone_of"], changed["changed"] = pd.NA, "endTime"
    cell = injection.Cell("adbench", "adbench_local", "single", "B", "log_space")
    ok = validity.check_g2(_cell_data(cell, rows_changed=changed, logs=[{"vectorsConsumedAllDraws": 100,
                                                                          "vectorsDiscardedAllDraws": 10}]), base, "tune", rules)
    assert ok["pass"] and ok["impossibleTotal"] == 0 and ok["discardShare"] == pytest.approx(0.10)
    over = validity.check_g2(_cell_data(cell, rows_changed=changed, logs=[{"vectorsConsumedAllDraws": 100,
                                                                            "vectorsDiscardedAllDraws": 11}]), base, "tune", rules)
    assert not over["pass"]
    bad = changed.copy()
    bad.iloc[0, bad.columns.get_loc("endTime")] = bad.iloc[0]["startTime"] - pd.Timedelta(milliseconds=5)
    bad.iloc[1, bad.columns.get_loc("endTime")] = bad.iloc[1]["startTime"]  # 0 ms built from a >= 1 ms row
    out = validity.check_g2(_cell_data(cell, rows_changed=bad), base, "tune", rules)
    assert not out["pass"] and out["impossible"]["endBeforeStart"] == 1 and out["impossible"]["zeroElapsedCreated"] == 1
    assert out["impossible"]["negativeElapsed"] == 1 and out["impossibleTotal"] == 2  # the negative row counted once
    failed = validity.check_g2(_cell_data(cell, rows_changed=changed, logs=[{"vectorsConsumedAllDraws": 100,
                                                                              "vectorsDiscardedAllDraws": 5}],
                                          failed_logs=[{"vectorsConsumedAllDraws": 50, "vectorsDiscardedAllDraws": 50,
                                                        "gap_outside_range": 50}]), base, "tune", rules)
    assert failed["discardShare"] == pytest.approx(55 / 150) and not failed["pass"]  # a failed batch's draws count
    assert failed["discardByReason"]["gap_outside_range"] == 50
    window = pd.DataFrame({"event_id": ["e"] * 2, "bin": [1, 2], "arrivals": [1.0, 2.5], "completions": [1.0, 1.0],
                           "fail_rate": [0.0, 1.2]})
    out = validity.check_g2(_cell_data(cell, bins=window), base, "tune", rules)
    assert out["impossible"]["windowCountNegativeOrFraction"] == 1 and out["impossible"]["windowFailRateOutside"] == 1


def test_g3_boundary_counts_planned_events_that_were_dropped():
    rules = _paths.load_protocol()["validity"]["G3"]
    cell = injection.Cell("numalogic", "gradual_drift", "hard", variant="structure_change")
    table = pd.DataFrame({"event_id": [f"e{i}" for i in range(30)]})
    assert validity.check_g3(_cell_data(cell, events=table, planned=30), rules)["pass"]
    assert not validity.check_g3(_cell_data(cell, events=table.iloc[:29], planned=29), rules)["pass"]
    # 30 kept after a top-up, but one planned event changed nothing: still a failure (maxNothingInjected 0)
    out = validity.check_g3(_cell_data(cell, events=table, planned=31, dropped={"generator_no_change": 1}), rules)
    assert not out["pass"] and out["nothingInjected"] == 1 and out["nothingInjectedByReason"] == {"generator_no_change": 1}
    # a zero-drop event whose minutes had no arrivals before the injection counts too
    zero, zero_entry = _window_cell("zero_drop_global")
    bins = _bins([(np.zeros(10), np.full(10, np.nan), None, None)] * 2)
    bins["arrivals_before"] = np.r_[np.full(10, 3.0), np.zeros(10)]
    out = validity.check_g3(_cell_data(zero, zero_entry, events=_events(2), bins=bins, planned=2), rules)
    assert out["nothingInjectedByReason"] == {"no_arrivals_before": 1}


def test_g3_counts_the_planned_events_of_a_failed_batch(tmp_path):
    cell = injection.Cell("numalogic", "gradual_drift", "hard", variant="structure_change")
    manifest = {"batches": {"b0": {"cell": cell.id, "status": "ok", "planned": 30, "events": 30, "droppedByReason": {}},
                            "b1": {"cell": cell.id, "status": "failed", "planned": 7, "log": {}}}}
    (tmp_path / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    data = validity.load_cells(tmp_path, [cell], _paths.load_protocol())[cell.id]
    data.events = pd.DataFrame({"event_id": [f"e{i}" for i in range(30)]})
    out = validity.check_g3(data, _paths.load_protocol()["validity"]["G3"])
    assert not out["pass"] and out["planned"] == 37 and out["nothingInjectedByReason"] == {"batch_failed": 7}
    assert out["batchesFailed"] == 1 and "batchesFailed" in validity.CELL_COLUMNS


def test_dropped_events_by_reason():
    plan = pd.DataFrame({"event_id": ["a", "b", "c", "d"]})
    kept = pd.DataFrame({"event_id": ["a"]})
    log = {"droppedEvents": {"b": "generator_no_change"}, "unrealizedEvents": ["c"]}
    assert injection.dropped_events(plan, kept, log) == {"generator_no_change": 1, "rows_unchanged": 1, "no_change": 1}


def _window_cell(cell_type, variant="original"):
    cell = injection.Cell("numalogic", cell_type, "medium", variant=variant)
    return cell, injection.cell_entry(cell)


def _bins(per_event):
    parts = []
    for i, (got, want, elapsed, target_elapsed) in enumerate(per_event):
        n = len(got)
        parts.append(pd.DataFrame({"event_id": f"e{i}", "bin": np.arange(n), "arrivals": got, "completions": got,
                                   "fail_rate": 0.0, "elapsed_p95": elapsed if elapsed is not None else np.nan,
                                   "target_arrivals": want, "target_completions": np.nan, "target_fail_rate": np.nan,
                                   "target_elapsed_p95": target_elapsed if target_elapsed is not None else np.nan}))
    return pd.concat(parts, ignore_index=True)


def _events(n, start=10_000_000):
    start = start - (start + events.KST_OFFSET_MINUTES) % 1440 + 600  # 10:00 KST
    return pd.DataFrame({"event_id": [f"e{i}" for i in range(n)], "adapter": "A", "process": "P",
                         "start_bin": [start + 100 * i for i in range(n)], "end_bin": [start + 100 * i + 9 for i in range(n)]})


def test_g7_spike_boundaries():
    rules = _paths.load_protocol()["validity"]["G7"]
    cell, entry = _window_cell("sudden_spike_count")
    want = np.full(10, 20.0)
    good = _bins([(np.full(10, 20.0), want, None, None)] * 9 + [(np.full(10, 9.0), want, None, None)])
    out = validity.check_g7(_cell_data(cell, entry, bins=good, events=_events(10)), rules, 30)
    assert out["pass"] and out["realizedOverTargetMedian"] == pytest.approx(1.0) and out["shareAtLeast"] == pytest.approx(0.9)
    low = _bins([(np.full(10, 14.0), want, None, None)] * 10)  # 0.7 of the target
    assert not validity.check_g7(_cell_data(cell, entry, bins=low, events=_events(10)), rules, 30)["pass"]
    spread = _bins([(np.full(10, 20.0), want, None, None)] * 8 + [(np.full(10, 9.0), want, None, None)] * 2)
    assert not validity.check_g7(_cell_data(cell, entry, bins=spread, events=_events(10)), rules, 30)["pass"]  # 80% >= 0.5


def test_g7_zero_drop_boundaries_and_midnight():
    rules = _paths.load_protocol()["validity"]["G7"]
    cell, entry = _window_cell("zero_drop_global")
    nine = _bins([(np.r_[np.zeros(9), 3.0], np.full(10, np.nan), None, None)])
    nine["arrivals_before"] = 3.0
    out = validity.check_g7(_cell_data(cell, entry, bins=nine, events=_events(1)), rules, 30)
    assert out["pass"] and out["zeroMinuteShare"] == pytest.approx(0.9)
    eight = _bins([(np.r_[np.zeros(8), 3.0, 3.0], np.full(10, np.nan), None, None)])
    eight["arrivals_before"] = 3.0
    assert not validity.check_g7(_cell_data(cell, entry, bins=eight, events=_events(1)), rules, 30)["pass"]
    # minutes that were already 0 before the injection do not count: 4 of 5 active minutes stopped -> 0.8, fails,
    # although 9 of 10 minutes are 0
    mixed = _bins([(np.r_[np.zeros(9), 3.0], np.full(10, np.nan), None, None)])
    mixed["arrivals_before"] = np.r_[np.zeros(5), np.full(5, 3.0)]
    out = validity.check_g7(_cell_data(cell, entry, bins=mixed, events=_events(1)), rules, 30)
    assert not out["pass"] and out["zeroMinuteShare"] == pytest.approx(0.8)
    assert out["zeroMinuteShareAllMinutes"] == pytest.approx(0.9) and out["activeMinutesBefore"] == 5
    midnight = _events(1)
    midnight[["start_bin", "end_bin"]] -= 600 - 5  # 00:05 KST
    out = validity.check_g7(_cell_data(cell, entry, bins=nine, events=midnight), rules, 30)
    assert not out["pass"] and out["midnightOverlapEvents"] == 1
    full, full_entry = _window_cell("zero_drop", "custom")  # the full stop: midnight only, the zero share is reported
    out = validity.check_g7(_cell_data(full, full_entry, bins=eight, events=_events(1)), rules, 30)
    assert out["pass"] and not out["zeroShareRequired"]


def test_evaluation_file_does_not_decide_the_fallback_switch(tmp_path, monkeypatch):
    """The switch is read from the tuning file only: an evaluation run whose main cell fails G7 still does not turn it
    on (nor mark the fallback cell); the fallback cell only carries its own re-check status."""
    main = injection.Cell("numalogic", "zero_drop_global", "hard")
    fallback = injection.Cell("numalogic", "zero_drop", "hard", variant="custom")
    (tmp_path / "manifest.json").write_text('{"batches": {}}', encoding="utf-8")
    g7 = {main.id: False, fallback.id: True}
    monkeypatch.setattr(validity, "check_g7", lambda item, rules, midnight: {"applies": True, "pass": g7[item.cell.id]})
    monkeypatch.setattr(validity, "check_g2", lambda *a: {"pass": True})
    monkeypatch.setattr(validity, "check_g3", lambda *a: {"pass": True, "events": 30})
    monkeypatch.setattr(validity, "normal_of", lambda base, segment: None)
    monkeypatch.setattr(validity, "non_normal_rows", lambda base: {})
    protocol = _paths.load_protocol()
    out = validity.evaluate(None, protocol, tmp_path, [main, fallback], segment="eval", seed=11, log=lambda *a: None)
    assert out["fallbackSwitches"]["zero_drop"]["decidedIn"] == "tune" and "active" not in out["fallbackSwitches"]["zero_drop"]
    assert "fallbackActive" not in out["cells"][fallback.id] and out["cells"][fallback.id]["statusIfUsed"] == "recheck_pass"
    assert out["cells"][main.id]["status"] == "reference_cell"  # the main cell's own re-check failed
    assert {"fallbackActive": None, "statusIfUsed": "recheck_pass"}.items() <= validity.cell_rows(out)[1].items()


def test_zero_drop_fallback_switch_is_readable():
    """A main zero_drop_global point that fails G7 turns its fallback (full stop, custom) point on."""
    def cell(type_, role, point, g7):
        return {"type": type_, "role": role, "point": point, "checks": {"G7": {"pass": g7}}}
    cells = {"m_hard": cell("zero_drop_global", "main", "hard", True), "m_easy": cell("zero_drop_global", "main", "easy", False),
             "f_hard": cell("zero_drop", "fallback", "hard", True), "f_easy": cell("zero_drop", "fallback", "easy", True)}
    out = validity.fallback_switches(cells)["zero_drop"]
    assert out["active"] and out["points"] == ["easy"] and out["fallbackCells"] == ["f_easy"]
    assert cells["f_easy"]["fallbackActive"] and not cells["f_hard"]["fallbackActive"]
    assert _paths.load_protocol()["validity"]["fallbackSwitch"]["zero_drop"]["rule"]


def test_g7_drift_boundaries():
    rules = _paths.load_protocol()["validity"]["G7"]
    cell, entry = _window_cell("gradual_drift", "structure_change")
    ramp = np.linspace(100, 300, 60)
    good = _bins([(np.full(60, 5.0), np.full(60, np.nan), ramp, ramp)] * 3)
    out = validity.check_g7(_cell_data(cell, entry, bins=good, events=_events(3)), rules, 30)
    assert out["pass"] and out["spearmanEventMedian"] == pytest.approx(1.0) and out["endRatioEventMedian"] == pytest.approx(1.0)
    short = _bins([(np.full(60, 5.0), np.full(60, np.nan), ramp * 0.7, ramp)] * 3)  # ends at 0.7 of the target
    assert not validity.check_g7(_cell_data(cell, entry, bins=short, events=_events(3)), rules, 30)["pass"]
    noise = np.random.default_rng(0).permutation(ramp)
    flat = _bins([(np.full(60, 5.0), np.full(60, np.nan), noise, ramp)] * 3)
    assert not validity.check_g7(_cell_data(cell, entry, bins=flat, events=_events(3)), rules, 30)["pass"]


def test_g5_curve_fails_when_auc_drops_more_than_the_limit():
    rules = _paths.load_protocol()["validity"]["G5"]
    cells = {f"c{i}": injection.Cell("numalogic", "gradual_drift", level, variant="structure_change")
             for i, level in enumerate(("x1_2", "x1_5", "hard", "medium", "easy"))}
    # judge points: 0.95 -> 0.93 (a drop of exactly 0.02 passes) -> 0.96; the reference points drop and never block
    results = {"c0": {"G5": {"singleValueAuc": 0.99}}, "c1": {"G5": {"singleValueAuc": 0.60}},
               "c2": {"G5": {"singleValueAuc": 0.95}}, "c3": {"G5": {"singleValueAuc": 0.93}},
               "c4": {"G5": {"singleValueAuc": 0.96}}}
    validity.apply_g5_monotonic(results, cells, rules)
    assert all(results[c]["G5"]["pass"] for c in ("c2", "c3", "c4"))
    assert results["c0"]["G5"]["pass"] is None and results["c1"]["G5"]["monotonic"] == "reference_point"
    assert len(results["c2"]["G5"]["curve"]) == 5  # the reference points stay on the curve
    results["c3"]["G5"]["singleValueAuc"] = 0.92  # 0.03
    validity.apply_g5_monotonic(results, cells, rules)
    assert not any(results[c]["G5"]["pass"] for c in ("c2", "c3", "c4")) and results["c2"]["G5"]["drops"]
    assert results["c0"]["G5"]["pass"] is None
    count = {f"k{i}": injection.Cell("numalogic", "sudden_spike_count", level) for i, level in enumerate(("hard", "medium", "easy"))}
    out = {"k0": {"G5": {"singleValueAuc": 0.99}}, "k1": {"G5": {"singleValueAuc": 0.7}}, "k2": {"G5": {"singleValueAuc": 0.8}}}
    validity.apply_g5_monotonic(out, count, rules)
    assert out["k0"]["G5"]["pass"] is None and out["k1"]["G5"]["pass"] and out["k2"]["G5"]["pass"]  # 1.5x is not judged
    single = {"d": injection.Cell("adbench", "adbench_dependency", "single", "Bx", "log_space")}
    one = {"d": {"G5": {"singleValueAuc": 0.5}}}
    validity.apply_g5_monotonic(one, single, rules)
    assert one["d"]["G5"]["pass"] is None  # the FM main cell has no strength axis
    assert validity.directed_auc([0, 0], [1, 1], "down") == 1.0 and validity.directed_auc([0, 0], [1, 1], "both") == 1.0


def test_status_from_role_and_blocking_checks():
    blocking = _paths.load_protocol()["validity"]["blocking"]
    ok = {"G1": {"pass": True}, "G2": {"pass": True}, "G3": {"pass": True}, "G5": {"pass": None}, "G7": {"pass": True},
          "G6": {"observation": True}}
    assert validity.decide_status("main", ok, blocking) == ("pass", [])
    assert validity.decide_status("aux", {**ok, "G6": {"observation": False}}, blocking)[0] == "pass_no_observation"
    assert validity.decide_status("main", {**ok, "G7": {"pass": False}}, blocking) == ("validity_failed", ["G7"])
    assert validity.decide_status("cross", ok, blocking)[0] == "reference_cell"
    assert validity.decide_status("fallback", ok, blocking)[0] == "reference_cell"
    assert validity.decide_eval_status({"G2": {"pass": True}, "G3": {"pass": False}, "G7": {"pass": None}}) == (
        "reference_cell", ["G3"])
    assert validity.decide_eval_status(ok, "main") == ("recheck_pass", [])
    assert validity.decide_eval_status(ok, "cross")[0] == "reference_cell"  # a cross cell never becomes usable


def test_fm_rows_that_cannot_be_judged_stay_in_the_denominator(monkeypatch):
    """Rows of a key that cannot be judged (no normal rows) are not judged but still count (as not broken): the share
    over every injected row is lower than the share over the judged rows."""
    monkeypatch.setattr(validity, "_relation_out", lambda normal, injected, q: (np.ones(len(injected), bool), 0.0, 0.05))
    base = _fixture_base()
    cell = injection.Cell("adbench", "adbench_dependency", "single", "Bx", "log_space")
    rows = base.segment_rows("tune")
    later = rows[injection.offset_eligible(rows, base.time_values("tune"))].head(10)
    changed = later.assign(endTime=later["endTime"] + pd.Timedelta(milliseconds=50), event_id="e1", injected=True)
    changed.loc[changed.index[:4], "process"] = "P_NONE"  # a key with no normal rows: its 4 rows cannot be judged
    rules = {**_paths.load_protocol()["validity"]["FM"], "minNormalRowsPerKey": 1}
    out = validity.check_fm(_cell_data(cell, rows_changed=changed), base, validity.normal_of(base, "tune"), rules, "tune")
    pair = out["pairs"]["log_elapsed+tx_start_offset_ms"]
    assert pair["rowsInjected"] == 10 and pair["rowsJudged"] == 6 and pair["rowsSkipped"] == {"too_few_normal_rows": 4}
    assert pair["relationOutShareOfJudged"] == 1.0 and pair["relationOutShare"] == pytest.approx(0.6)
    assert out["elapsedChangedShare"] == 1.0 and out["rowsStartMoved"] == 0 and out["rowsNotFirstOfTransaction"] == 10


def test_fm_pass_boundary():
    rules = _paths.load_protocol()["validity"]["FM"]
    assert validity.fm_pass(0.15, 0.1, 0.5, rules) == (True, True)
    assert validity.fm_pass(0.149, 0.1, 0.5, rules)[0] is False
    assert validity.fm_pass(0.5, 0.6, 0.5, rules) == (False, False)  # rank correlation not weaker
    assert validity.fm_pass(None, 0.1, 0.5, rules)[0] is False


def test_relation_out_share_separates_a_broken_relation():
    rng = np.random.default_rng(1)
    x = rng.normal(0, 1, 2000)
    normal = np.column_stack([x, x + rng.normal(0, 0.2, 2000)])
    broken = np.column_stack([rng.normal(0, 1, 300), rng.normal(0, 1, 300)])  # each column normal, relation gone
    out, _, floor = validity._relation_out(normal, broken, 0.05)
    same, _, _ = validity._relation_out(normal, np.column_stack([x[:300], x[:300] + rng.normal(0, 0.2, 300)]), 0.05)
    assert out.mean() >= 0.15 and same.mean() < 0.15 and floor < 0.15


# ---------------------------------------------------------------- tuning vs evaluation

def test_evaluation_values_never_change_tuning_batches(tmp_path):
    """Two bases that differ only in the evaluation day: the tuning batches (events, sizes, rows) are identical, and the
    checks that set or judge settings refuse the evaluation segment."""
    frame = process_frame(minutes=3 * 1440, per_minute=1, extras=False, start="2000-01-03 00:00:00", seed=4)
    other = frame.copy()
    late = (other["day"] == "2000-01-05").to_numpy()
    other.loc[late, "endTime"] = other.loc[late, "startTime"] + pd.to_timedelta(other.loc[late, "elapsed_ms"] * 7, unit="ms")
    other["elapsed_ms"] = (other["endTime"] - other["startTime"]).dt.total_seconds() * 1000
    split = {"train": ["2000-01-03"], "tune": ["2000-01-04"], "eval": ["2000-01-05"]}
    protocol = json.loads(json.dumps(_paths.load_protocol()))
    protocol["injection"]["minEventsPerCell"] = 5
    cells = [injection.Cell("custom", "feature_mismatch_elapsed", "medium", variant="custom"),
             injection.Cell("adbench", "adbench_local", "single", "B", "log_space")]
    out = []
    for name, table in (("a", frame), ("b", other)):
        base = dataset.load(None, split, "fx", frame=table, inputs=("B",))
        context = injection.BuildContext(base, protocol, tmp_path / name, None, 11, "tune", inputs=("B",))
        injection.build(context, cells, log=lambda *a: None)
        batches = injection.load_batches(tmp_path / name)
        rows = {kind: pd.concat([b.rows[kind] for b in batches if kind in b.rows], ignore_index=True)
                for kind in sorted({k for b in batches for k in b.rows})}
        out.append((pd.concat([b.events for b in batches], ignore_index=True), rows))
    pd.testing.assert_frame_equal(out[0][0], out[1][0])
    assert out[0][1].keys() == out[1][1].keys() and out[0][1]
    for kind in out[0][1]:  # the injected row units of every input are the same too
        pd.testing.assert_frame_equal(out[0][1][kind], out[1][1][kind])
    for check in (lambda: validity.check_g4(None, None, None, "eval"),
                  lambda: validity.check_g5_values(None, None, {}, "eval"),
                  lambda: validity.check_g6(None, None, {}, {}, "eval"),
                  lambda: validity.check_fm(None, None, None, {}, "eval")):
        with pytest.raises(validity.EvaluationSegmentRefused):
            check()


def test_evaluation_segment_opens_only_the_shape_checks_ab_and_gr():
    """User 2026-12-14: AB and GR also run on the evaluation segment; FM (and G4..G6) stay tuning-only; no check runs
    on any other segment name."""
    assert validity.EVAL_SHAPE_CHECKS == ("AB", "GR")
    for check in ("AB", "GR"):
        validity._refuse_eval("eval", check)
        validity._refuse_eval("tune", check)
        with pytest.raises(validity.EvaluationSegmentRefused):
            validity._refuse_eval("train", check)
    for check in ("FM", "G4", "G5", "G6"):
        with pytest.raises(validity.EvaluationSegmentRefused):
            validity._refuse_eval("eval", check)
    data = validity.CellData(injection.Cell("gutentag", "zero_drop_platform", "medium"), {"frame": "window"},
                             pd.DataFrame(), pd.DataFrame(), np.zeros(0), pd.DataFrame(), pd.DataFrame(), {})
    rules = _paths.load_protocol()["validity"]
    assert validity.check_abrupt(data, None, rules["AB"], "eval")["reason"] == "no_event_bins"
    assert validity.check_range_path(data, None, rules["GR"], "eval")["reason"] == "no_event_bins"
    with pytest.raises(validity.EvaluationSegmentRefused):
        validity.check_fm_window(data, None, rules["FM"], "eval")


def test_evaluation_run_records_ab_and_gr_without_changing_the_cell_status(tmp_path, monkeypatch):
    """On the evaluation segment: 2-a gets AB (pass judged), 3-b AB record only, 4-c GR (path part); the cell status
    stays the G2 / G3 / G7 re-check (an AB or GR failure never makes a reference cell), and the evaluation sub-type
    table counts a cell only when its re-check passes AND its shape checks (G7, AB / GR) pass there."""
    protocol = _paths.load_protocol()
    wanted = {"gutentag/zero_drop_platform/medium", "gutentag/throughput_decline_amplitude/medium",
              "deepalign/path_insert/medium"}
    cells = [c for c in injection.default_cells(protocol, inputs=("B", "Bx"), roles=protocol["validity"]["rolesChecked"]
                                                + ["candidate", "reference", "cross", "aux"], server_rule_cells=True)
             if c.id in wanted]
    assert {c.id for c in cells} == wanted
    (tmp_path / "manifest.json").write_text('{"batches": {}}', encoding="utf-8")
    calls = []
    ab_pass = {"value": False}

    def abrupt(item, base, rules, segment, record_only=False):
        calls.append(("AB", item.cell.type, segment, record_only))
        return {"applies": True, "pass": None if record_only else ab_pass["value"]}

    def range_path(item, base, rules, segment):
        calls.append(("GR", item.cell.type, segment, None))
        return {"applies": True, "pass": True}

    monkeypatch.setattr(validity, "check_abrupt", abrupt)
    monkeypatch.setattr(validity, "check_range_path", range_path)
    monkeypatch.setattr(validity, "check_g7", lambda item, rules, midnight: {"applies": True, "pass": True})
    monkeypatch.setattr(validity, "check_g7_path", lambda item, rule, shape: {"applies": True, "pass": True})
    monkeypatch.setattr(validity, "check_g2", lambda *a: {"pass": True})
    monkeypatch.setattr(validity, "check_g3", lambda *a: {"pass": True, "events": 30})
    monkeypatch.setattr(validity, "normal_of", lambda base, segment: None)
    monkeypatch.setattr(validity, "non_normal_rows", lambda base: {})
    out = validity.evaluate(None, protocol, tmp_path, cells, segment="eval", seed=11, log=lambda *a: None)
    assert sorted(calls) == [("AB", "throughput_decline_amplitude", "eval", True), ("AB", "zero_drop_platform", "eval", False),
                             ("GR", "path_insert", "eval", None)]
    got = out["cells"]
    assert set(got["gutentag/zero_drop_platform/medium"]["checks"]) == {"G1", "G2", "G3", "G7", "AB"}
    assert set(got["deepalign/path_insert/medium"]["checks"]) == {"G1", "G2", "G3", "G7", "GR"}
    # AB failed on 2-a: the status is still the re-check's, the evaluation sub-type table does not count the cell
    assert got["gutentag/zero_drop_platform/medium"]["status"] == "recheck_pass"
    assert got["gutentag/zero_drop_platform/medium"]["blockingFailed"] == []
    assert out["subTypes"]["2-a"]["verdict"] == validity.NOT_MADE
    assert out["subTypes"]["3-b"]["verdict"] == validity.PUBLIC_PASS  # AB is a record there
    # 4-c also needs the server-rule gate (no protocol side effect without a base): not counted, as on tuning
    assert out["subTypes"]["4-c"]["verdict"] == validity.NOT_MADE
    ab_pass["value"] = True
    out = validity.evaluate(None, protocol, tmp_path, cells, segment="eval", seed=11, log=lambda *a: None)
    assert out["subTypes"]["2-a"]["verdict"] == validity.PUBLIC_PASS
    assert out["subTypes"]["2-a"]["words"] == validity.BY_DEFINITION_WORDS


def test_evaluation_run_judges_4a_4b_cells_with_the_range_check_and_labels_them_not_counted(tmp_path, monkeypatch):
    """On the evaluation segment a 4-a window cell and a 4-b row cell go through `check_range` (GR, same numbers), get
    no FM (tuning-only) and so no shape check: the evaluation sub-type table keeps verdict not_made for 4-a but says
    'not counted on the evaluation segment' instead of 'not made'; 4-b stays excluded. The tuning table is unchanged."""
    protocol = _paths.load_protocol()
    wanted = {"gutentag/completion_shortfall_platform/medium", "adbench/adbench_local/single/B/log_space"}
    cells = [c for c in injection.default_cells(protocol, inputs=("B", "Bx"), roles=["main", "aux", "candidate",
                                                                                     "reference", "cross", "fallback"])
             if c.id in wanted]
    assert {c.id for c in cells} == wanted
    (tmp_path / "manifest.json").write_text('{"batches": {}}', encoding="utf-8")
    calls = []

    def ranged(item, base, rules, segment):
        calls.append((item.cell.type, segment, rules["minInRangeShare"]))
        return {"applies": True, "pass": True, "landing": {"recorded": True}}

    monkeypatch.setattr(validity, "check_range", ranged)
    monkeypatch.setattr(validity, "check_g7", lambda item, rules, midnight: {"applies": True, "pass": True})
    monkeypatch.setattr(validity, "check_g2", lambda *a: {"pass": True})
    monkeypatch.setattr(validity, "check_g3", lambda *a: {"pass": True, "events": 30})
    monkeypatch.setattr(validity, "normal_of", lambda base, segment: None)
    monkeypatch.setattr(validity, "non_normal_rows", lambda base: {})
    out = validity.evaluate(None, protocol, tmp_path, cells, segment="eval", seed=11, log=lambda *a: None)
    gr = protocol["validity"]["GR"]["minInRangeShare"]
    assert sorted(calls) == [("adbench_local", "eval", gr), ("completion_shortfall_platform", "eval", gr)]
    for cell in out["cells"].values():
        assert "GR" in cell["checks"] and "FM" not in cell["checks"] and "AB" not in cell["checks"]
    four_a = out["subTypes"]["4-a"]
    assert four_a["verdict"] == validity.NOT_MADE and four_a["evalNotCounted"]
    assert four_a["words"] == validity.EVAL_NOT_COUNTED_WORDS
    assert four_a["passingWithoutShapeCheck"] == ["gutentag/completion_shortfall_platform"]
    assert out["subTypes"]["4-b"]["verdict"] == validity.EXCLUDED
    # the label is evaluation-only: the same summary on tuning keeps the plain words
    plain = validity.subtype_summary(out["cells"], protocol)["4-a"]
    assert plain["words"] == validity.SUBTYPE_WORDS[validity.NOT_MADE] and "evalNotCounted" not in plain


def test_validity_run_writes_cell_statuses_on_row_cells(tmp_path):
    """End to end without the generation env: build row cells on the fixture's tuning day, run every check, write the
    four result files."""
    base = _fixture_base()
    protocol = json.loads(json.dumps(_paths.load_protocol()))
    protocol["injection"]["minEventsPerCell"] = 5
    cells = [injection.Cell("adbench", "adbench_global_elapsed", "single", "B", "log_space"),
             injection.Cell("adbench", "adbench_cluster_elapsed", "single", "B", "ratio_space"),
             injection.Cell("custom", "feature_mismatch_elapsed", "medium", variant="custom")]
    context = injection.BuildContext(base, protocol, tmp_path / "c", None, 11, "tune", inputs=("B",))
    injection.build(context, cells, log=lambda *a: None)
    result = validity.evaluate(base, protocol, tmp_path / "c", cells, segment="tune", seed=11, attempt=2, log=lambda *a: None)
    summary = validity.write(result, tmp_path / "out")
    for name in ("validity.json", "cells.csv", "strength_curve.csv", "cause_cards.csv"):
        assert (tmp_path / "out" / name).exists()
    stored = json.loads((tmp_path / "out" / "validity.json").read_text(encoding="utf-8"))
    assert stored["attempt"] == 2 and stored["thresholds"]["G2"]["maxDiscardShare"] == 0.10
    assert stored["adbenchEquivalence"] == protocol["injection"]["adbench"]["equivalence"]
    assert "zero_drop" in stored["fallbackSwitches"]
    # report values beside the checks: protocol side effect on every cell, the readable summary file
    assert stored["protocolSideEffect"]["rules"]["precedesRules"] >= 1
    for item in stored["cells"].values():
        effect = item["protocolSideEffect"]
        assert effect["unitsJudged"] > 0 and "protocolSideEffect" not in item["checks"]
        # a row whose times move keeps DEPEND_PROCESS_ID and every step: no new server-rule violation from it
        assert all(effect["bySource"]["changed"]["new"][k] == 0 for k in ("precedes", "requiredStep"))
    summary_table = pd.read_csv(tmp_path / "out" / "summary.csv", encoding="utf-8-sig")
    assert list(summary_table.columns) == list(validity.SUMMARY_COLUMNS) and len(summary_table) == len(stored["cells"])
    assert stored["cells"]["adbench/adbench_global_elapsed/single/B/log_space"]["causeFit"] == "weak"
    statuses = {c: v["status"] for c, v in stored["cells"].items()}
    assert set(statuses.values()) <= set(validity.STATUSES)
    assert statuses["custom/feature_mismatch_elapsed/medium"] == "reference_cell"
    for cell_id, item in stored["cells"].items():
        assert item["retriesLeft"] == 1 and {"G1", "G2", "G3", "G4", "G5", "G6", "G7"} <= set(item["checks"])
        if item["generator"] == "adbench":
            assert item["checks"]["G2"]["impossibleTotal"] == 0 and item["checks"]["G2"]["discardApplies"]
            assert item["checks"]["G4"]["unit"] == "row" and item["checks"]["G4"]["preview"] is not None
    table = pd.read_csv(tmp_path / "out" / "cells.csv")
    assert list(table.columns) == list(validity.CELL_COLUMNS) and len(table) == 3
    assert sum(summary["statuses"].values()) == 3
    evaluation = validity.evaluate(base, protocol, tmp_path / "c", cells, segment="tune", seed=11, log=lambda *a: None)
    assert evaluation["cells"].keys() == result["cells"].keys()
    with pytest.raises(ValueError):
        validity.evaluate(base, protocol, tmp_path / "c", cells, segment="tune", seed=11, attempt=4, log=lambda *a: None)


def test_validity_run_on_window_cells_with_real_numalogic(tmp_path):
    """Real Numalogic injection (fixture + generation env): window cells get event bins and a G7 value; the FM main
    cell gets the relation check. Skipped (shown with -rs) when the generation env is missing."""
    if not GEN_PYTHON.exists():
        pytest.skip(f"generation env python missing ({GEN_PYTHON}): window validity check not run")
    frame = process_frame(minutes=3 * 1440, per_minute=1, extras=False, start="2000-01-03 00:00:00", seed=4)
    split = {"train": ["2000-01-03"], "tune": ["2000-01-04"], "eval": ["2000-01-05"]}
    base = dataset.load(None, split, "fx", frame=frame, inputs=("B", "Bx"))
    protocol = json.loads(json.dumps(_paths.load_protocol()))
    protocol["injection"]["minEventsPerCell"] = 2  # small: each batch is one generation-env subprocess
    for entry in protocol["injection"]["cells"]:  # v13 roles (v14 made them reference cells): a main cell's status
        if (entry["generator"], entry["type"]) in {("numalogic", "zero_drop_global"), ("numalogic", "sudden_spike_count"),
                                                   ("adbench", "adbench_dependency")}:
            entry["role"] = "main"
    cells = [injection.Cell("numalogic", "gradual_drift", "medium", variant="structure_change"),
             injection.Cell("numalogic", "zero_drop_global", "medium"),
             injection.Cell("numalogic", "sudden_spike_count", "easy"),
             injection.Cell("adbench", "adbench_dependency", "single", "Bx", "log_space")]
    context = injection.BuildContext(base, protocol, tmp_path / "c", GEN_PYTHON, 11, "tune", inputs=("B", "Bx"))
    injection.build(context, cells, log=lambda *a: None)
    result = validity.evaluate(base, protocol, tmp_path / "c", cells, segment="tune", seed=11, log=lambda *a: None)
    by_type = {v["type"]: v for v in result["cells"].values()}
    for name in ("gradual_drift", "sudden_spike_count"):
        assert by_type[name]["checks"]["G7"]["applies"] and by_type[name]["events"] > 0, name
        assert by_type[name]["checks"]["G4"]["unit"] == "tick"
    assert "spearmanEventMedian" in by_type["gradual_drift"]["checks"]["G7"]
    # the fixture's arrivals are flat (1 per minute, sigma 0): Numalogic global (-) changes nothing, so the cell has no
    # event and G3 blocks it instead of a made-up pass
    zero = by_type["zero_drop_global"]
    assert zero["events"] == 0 and zero["checks"]["G3"]["pass"] is False and zero["status"] == "validity_failed"
    g3 = zero["checks"]["G3"]  # the real path: every planned event was left out by the generator, top-ups included
    assert g3["nothingInjected"] == g3["planned"] > 0 and set(g3["nothingInjectedByReason"]) == {"generator_no_change"}
    fm = by_type["adbench_dependency"]["checks"]["FM"]
    assert fm["applies"] and "log_elapsed+tx_start_offset_ms" in fm["pairs"]
    # only the elapsed moves, on later rows of multi-row transactions only: every injected row is such a row, keeps
    # its START, and most elapsed values really changed
    pair = fm["pairs"]["log_elapsed+tx_start_offset_ms"]
    assert fm["rowsNotFirstOfTransaction"] == fm["rowsInjected"] == pair["rowsInjected"] > 0
    assert fm["rowsStartMoved"] == 0 and fm["elapsedChangedShare"] > 0.5
    evaluation_context = injection.BuildContext(base, protocol, tmp_path / "e", GEN_PYTHON, 11, "eval", inputs=("B", "Bx"))
    injection.build(evaluation_context, cells[:1], log=lambda *a: None)
    recheck = validity.evaluate(base, protocol, tmp_path / "e", cells[:1], segment="eval", seed=11, log=lambda *a: None)
    for item in recheck["cells"].values():
        assert item["status"] in validity.EVAL_STATUSES and set(item["checks"]) == {"G1", "G2", "G3", "G7"}


def test_validity_run_refuses_an_attempt_outside_the_range_before_building(tmp_path, monkeypatch):
    """`--attempt 4` stops before the data is read or any batch is built."""
    from argparse import Namespace

    from research.evaluation.model_selection import run_eval

    def must_not_run(*a, **k):
        raise AssertionError("built before the attempt check")

    monkeypatch.setattr(dataset, "load", must_not_run)
    monkeypatch.setattr(injection, "build", must_not_run)
    args = Namespace(process=tmp_path / "p.csv", splits=tmp_path / "s.json", gen_python=tmp_path / "python", attempt=4,
                     seeds=None, roles=None, generators=None, plan="main", keys_limit=None, cache=tmp_path, segment="tune")
    with pytest.raises(ValueError, match="attempt_outside_1_3"):
        run_eval.run_validity(args, _paths.load_protocol(), log=lambda *a: None)
    assert not any(tmp_path.iterdir())
