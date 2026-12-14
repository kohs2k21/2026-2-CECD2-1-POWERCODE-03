"""GutenTAG port (generators/gutentag.py): upstream formulas, window events, transaction-unit use, the cell filter,
Numalogic recipe overrides and the sharp-drop / window-FM checks."""
from __future__ import annotations

import json
import numpy as np
import pandas as pd
import pytest

from research.evaluation.model_selection import _paths, difficulty, injection, run_eval, validity
from research.evaluation.model_selection.generators import gutentag, numalogic_gen


def _series(counts, elapsed=None, first_bin=1000):
    counts = np.asarray(counts, dtype="float64")
    frame = pd.DataFrame({"arrivals": counts, "completions": counts, "fail_rate": 0.0,
                          "elapsed_p95": np.full(len(counts), 100.0) if elapsed is None else np.asarray(elapsed, float)})
    frame.attrs["first_bin"] = first_bin
    return frame


def _basis(median=10.0):
    scale = difficulty.Scale(center=float(np.log1p(100.0)), sigma=0.2, raw_sigma=0.2, basis="key", n=100)
    return {"scales": {"elapsed_p95": scale, "arrivals": scale, "completions": scale, "fail_rate": scale},
            "countMedian": median, "basis": "key"}


def _plan(event_type, level, start_bin=1010, event_id="E0"):
    return {"event_id": event_id, "adapter": "A", "process": "p", "type": event_type, "level": level,
            "start_bin": start_bin, "seed": 3}


def test_upstream_formulas():
    assert np.array_equal(gutentag.platform(4, 0.0), np.zeros(4))
    assert np.allclose(gutentag.creeping(5, 3), [0, 0.5, 1, 1, 1])
    bell = gutentag.amplitude_bell(10, 2.0)
    assert bell[0] == pytest.approx(1.0) and bell[-1] == pytest.approx(1.0) and np.allclose(bell[2:8], 2.0)
    assert np.allclose(gutentag.mean(np.zeros(6), 0, 6, 3.0, 3), [0, 1.5, 3, 3, 3, 3])
    # variance with no creeping: the new noise is N(0, variance x amplitude) (curve = 1 / amplitude x amplitude)
    noise = gutentag.variance_noise(np.random.default_rng(0), 20000, 2.0, 0.5, 1.0)
    assert np.std(noise) == pytest.approx(2.0, rel=0.03)


def test_spike_amplitude_event_targets_and_g7_target():
    event, rows = gutentag.make_window_event(_series(np.full(40, 10.0)), _plan("spike_amplitude", "easy"), _basis())
    assert event["changed"] and len(rows) == 10 and event["start_bin"] == 1010 and event["end_bin"] == 1019
    assert rows["arrivals"].iloc[0] == 10 and rows["arrivals"].iloc[-1] == 10  # bell ends stay 1x
    assert rows["arrivals"].iloc[2:8].eq(50).all()
    assert event["g7_target_arrivals"] == pytest.approx(50.0)  # 5 x key median, not the bell


def test_sharp_drop_never_adds_rows_and_zero_platform():
    counts = np.full(40, 9.0)
    counts[12] = 1.0  # a minute already below the platform keeps its own count
    event, rows = gutentag.make_window_event(_series(counts), _plan("sharp_drop_platform", "hard"), _basis(9.0))
    assert rows["arrivals"].tolist()[:3] == [5.0, 5.0, 1.0] and event["capped_minutes"] == 1  # round_half_up(4.5) = 5
    assert event["g7_target_arrivals"] == pytest.approx(4.5)
    event, rows = gutentag.make_window_event(_series(counts), _plan("zero_drop_platform", "medium"), _basis(9.0))
    assert len(rows) == difficulty.ZERO_DROP_MINUTES["medium"] and rows["arrivals"].eq(0).all()
    assert event["zero_minute_share"] == 1.0


def test_drift_mean_creep_reaches_point_at_end():
    event, rows = gutentag.make_window_event(_series(np.full(80, 10.0)), _plan("drift_mean_creep", "medium", 1005),
                                             _basis(), "sigma")
    values = rows["elapsed_p95"].to_numpy()
    assert len(values) == 60 and values[0] == pytest.approx(100.0)
    assert np.all(np.diff(values[:54]) > 0) and np.allclose(values[53:], values[-1])
    assert values[-1] == pytest.approx(np.expm1(np.log1p(100.0) + 3 * 0.2))
    assert event["g7_target_elapsed"] == pytest.approx(np.expm1(np.log1p(100.0) + 3 * 0.2))  # constant G7 end target


def test_transaction_unit_covers_gutentag_count_cells():
    protocol = _paths.load_protocol()
    unit = injection.transaction_unit_types(protocol)
    assert {"spike_amplitude", "zero_drop_platform", "sharp_drop_platform"} <= unit
    assert "throughput_decline_creep" in unit
    assert not unit & {"drift_mean_creep", "feature_mismatch_variance", "feature_mismatch_window_elapsed"}


def test_gutentag_window_realize_uses_transaction_unit(monkeypatch):
    """Count-changing GutenTAG cells go through spread_to_transactions (realize_window_targets transaction_unit=True);
    the elapsed drift does not."""
    import types as pytypes

    protocol = _paths.load_protocol()
    seen = {}
    events = pd.DataFrame({"event_id": ["E0"]})
    monkeypatch.setattr(injection, "gutentag_window_targets", lambda context, plan: (events, pd.DataFrame(), {}))

    def fake(rows, table, targets, seed, *, transaction_unit=False, lookback=0):
        seen["unit"] = transaction_unit
        return injection.Realization(pd.DataFrame(), rows, rows, log={})
    monkeypatch.setattr(injection, "realize_window_targets", fake)
    context = pytypes.SimpleNamespace(protocol=protocol, seed=1, base=pytypes.SimpleNamespace(lookback=0))
    for cell_type, expected in (("spike_amplitude", True), ("zero_drop_platform", True),
                                ("sharp_drop_platform", True), ("drift_mean_creep", False)):
        injection.realize_gutentag_window(context, injection.Cell("gutentag", cell_type, "medium", None,
                                                                  "parameters_only"), pd.DataFrame(), pd.DataFrame())
        assert seen.pop("unit") is expected, cell_type


def test_new_cells_roles_and_catalog():
    protocol = _paths.load_protocol()
    entries = {(e["generator"], e["type"]): e for e in protocol["injection"]["cells"]}
    # protocol v14 (user 12/12 night): the verified sub-type counting cells are conclusion cells
    assert entries[("gutentag", "sharp_drop_platform")]["role"] == "main"
    assert entries[("gutentag", "zero_drop_platform")]["role"] == "main"
    assert entries[("gutentag", "feature_mismatch_variance")]["role"] == "reference"
    for e in entries.values():
        assert e["causeCard"] in protocol["injection"]["causeCards"], e["type"]
        assert e["subType"] in protocol["validity"]["subTypes"]["types"], e["type"]
    assert entries[("numalogic", "zero_drop_global")]["subType"] == "2-a"  # not moved to 2-b
    # v14: a main cell claims (v13: a candidate, never claimed)
    assert injection.claim_flags(injection.Cell("gutentag", "sharp_drop_platform", "medium", None, "parameters_only"),
                                 None)[0] is True
    # zero_drop_global keeps its own G7 rule; the sharp drop rule has the Spike numbers
    g7 = protocol["validity"]["G7"]
    assert g7["sharp_drop"]["medianRatio"] == g7["sudden_spike"]["medianRatio"]
    assert "zero_drop_global" in g7["zero_drop"]["appliesTo"]


def test_cell_filter():
    cells = [injection.Cell("gutentag", "spike_amplitude", "hard", None, "parameters_only"),
             injection.Cell("numalogic", "feature_mismatch_window", "medium")]
    assert run_eval.filter_cells(cells, None) == cells
    assert run_eval.filter_cells(cells, []) == cells
    assert run_eval.filter_cells(cells, ["^gutentag/"]) == cells[:1]
    with pytest.raises(ValueError, match="matches_nothing"):
        run_eval.filter_cells(cells, ["^gutentag/", "nothing_here"])


def test_recipe_override_from_protocol():
    protocol = _paths.load_protocol()
    overrides = injection.recipe_overrides(protocol)
    assert overrides["feature_mismatch_window_elapsed"]["columns"] == ["completions", "elapsed_p95"]
    try:
        numalogic_gen.set_recipe_overrides({"feature_mismatch_window_elapsed": {"length": 7}})
        assert numalogic_gen.recipe_of("feature_mismatch_window_elapsed")["length"] == 7
        with pytest.raises(ValueError):
            numalogic_gen.set_recipe_overrides({"feature_mismatch_window_elapsed": {"magnitude": 1}})
    finally:
        numalogic_gen.set_recipe_overrides(None)
    assert numalogic_gen.recipe_of("feature_mismatch_window_elapsed") == numalogic_gen.TYPES["feature_mismatch_window_elapsed"]


def _cell_data(cell_type, events, bins):
    cell = injection.Cell("gutentag", cell_type, "medium", None, "parameters_only")
    return validity.CellData(cell, {"frame": "window"}, events, pd.DataFrame(), np.zeros(0), bins, pd.DataFrame(), {})


def test_sharp_drop_g7_uses_fraction_target():
    rules = _paths.load_protocol()["validity"]["G7"]
    events = pd.DataFrame({"event_id": ["E0", "E1"], "g7_target_arrivals": [5.0, 5.0]})
    bins = pd.DataFrame({"event_id": ["E0"] * 3 + ["E1"] * 3, "target_arrivals": [5.0] * 6,
                         "arrivals": [5, 5, 5, 4, 4, 4]})
    out = validity.check_g7(_cell_data("sharp_drop_platform", events, bins), rules, 0)
    assert out["pass"] and out["realizedOverTargetMedian"] == pytest.approx(0.9)
    bins["arrivals"] = [9, 9, 9, 9, 9, 9]  # nothing dropped: realized 9 / target 5
    assert not validity.check_g7(_cell_data("sharp_drop_platform", events, bins), rules, 0)["pass"]


def test_window_fm_check_counts_unfitted_keys_as_not_broken():
    rules = _paths.load_protocol()["validity"]["FM"]
    rng = np.random.default_rng(1)
    arrivals = rng.poisson(20, 400).astype(float)
    normal_bins = pd.DataFrame({"adapter": "A", "process": "p", "arrivals": arrivals,
                                "completions": arrivals - rng.integers(0, 2, 400)})
    normal_bins = pd.concat([normal_bins, pd.DataFrame({"adapter": "B", "process": "q", "arrivals": [3.0] * 50,
                                                        "completions": [3.0] * 50})], ignore_index=True)
    normal = validity.Normal("tune", {}, pd.DataFrame(), normal_bins, {}, {}, pd.DataFrame())
    events = pd.DataFrame({"event_id": ["E0", "E1"], "adapter": ["A", "B"], "process": ["p", "q"]})
    bins = pd.DataFrame({"event_id": ["E0"] * 10 + ["E1"] * 10, "arrivals": [20.0] * 10 + [3.0] * 10,
                         "completions": [2.0] * 10 + [0.0] * 10, "target_completions": [2.0] * 10 + [0.0] * 10})
    data = _cell_data("feature_mismatch_window_elapsed", events, bins)
    out = validity.check_fm_window(data, normal, rules, "tune")
    assert out["minutesInjected"] == 20 and out["keysNotJudged"] == {"kde_not_fitted": 1}  # key B: a single value
    assert out["relationOutShare"] == pytest.approx(0.5)  # key A broken, key B counted as not broken
    with pytest.raises(validity.EvaluationSegmentRefused):
        validity.check_fm_window(data, normal, rules, "eval")


def test_throughput_decline_event_and_g7():
    event, rows = gutentag.make_window_event(_series(np.full(80, 10.0)), _plan("throughput_decline_creep", "medium", 1005),
                                             _basis(10.0))
    values = rows["arrivals"].to_numpy()
    assert len(values) == 60 and values[0] == 10 and values[-1] == 3  # 10 + (1/3 - 1) x 10 = 3.33 -> 3
    assert np.all(np.diff(values) <= 0) and event["g7_target_arrivals"] == pytest.approx(10 / 3)
    rules = _paths.load_protocol()["validity"]["G7"]
    events = pd.DataFrame({"event_id": ["E0"], "g7_target_arrivals": [10 / 3]})
    bins = pd.DataFrame({"event_id": "E0", "bin": np.arange(60), "target_arrivals": values, "arrivals": values})
    out = validity.check_g7(_cell_data("throughput_decline_creep", events, bins), rules, 0)
    assert out["pass"] and out["spearmanEventMedian"] < -0.8 and out["endRatioEventMedian"] == pytest.approx(0.9)
    bins["arrivals"] = 10.0 - np.r_[np.zeros(59), 1.0]  # nothing declined
    assert not validity.check_g7(_cell_data("throughput_decline_creep", events, bins), rules, 0)["pass"]


def test_range_check_window_counts_values_outside_training_range():
    import types as pytypes

    rules = _paths.load_protocol()["validity"]["GR"]
    rng = np.random.default_rng(3)
    train = pd.DataFrame({"adapter": "A", "process": "p", "arrivals": rng.poisson(20, 500).astype(float),
                          "completions": rng.poisson(20, 500).astype(float), "fail_rate": 0.0, "elapsed_p95": 100.0})
    base = pytypes.SimpleNamespace(bins={"train": train, "tune": train.copy()})
    events = pd.DataFrame({"event_id": ["E0"], "adapter": ["A"], "process": ["p"]})
    bins = pd.DataFrame({"event_id": "E0", "arrivals": [20.0] * 10, "completions": [20.0] * 8 + [0.0] * 2,
                         "target_completions": [20.0] * 8 + [0.0] * 2})
    cell = injection.Cell("numalogic", "feature_mismatch_window_elapsed", "medium")
    data = validity.CellData(cell, {"frame": "window"}, events, pd.DataFrame(), np.zeros(0), bins, pd.DataFrame(), {})
    out = validity.check_range(data, base, rules, "tune")
    assert out["inRangeShare"] == pytest.approx(0.8) and not out["pass"] and out["normalInRangeShare"] > 0.95


def _without_exclusion(protocol: dict) -> dict:
    """A protocol copy with no sub-type excluded (validity.subTypes.types.<id>.excluded): the tests of the verdict
    mechanics (not_made, fit unconfirmed, roles) on 4-b keep testing them after the user took 4-b out of the goals."""
    copy = json.loads(json.dumps(protocol))
    for spec in copy["validity"]["subTypes"]["types"].values():
        spec.pop("excluded", None)
    return copy


def test_excluded_subtype_is_reported_as_excluded():
    """4-b is out of the goals (user 2026-12-12): even with cells of 4-b in the results that would pass, the verdict
    is `excluded` with the protocol words; the cells stay listed; other sub-types are unaffected."""
    protocol = _protocol_with_roles(V13_ROLES)  # ADBench Dependency as a main cell (v13), as the cells below say
    spec = protocol["validity"]["subTypes"]["types"]["4-b"]["excluded"]
    assert spec["decided"].startswith("user decision 2026-12-12") and spec["words"].startswith("대상에서 제외(사용자 12/12)")
    passing = {"FM": {"applies": True, "pass": True}, "GR": {"applies": True, "pass": True}}
    cells = {f"adbench/adbench_dependency/{p}/Bx/log_space": {
        "generator": "adbench", "type": "adbench_dependency", "input": "Bx", "role": "main", "status": "pass",
        "modification": "structure_change", "pointKind": "judge", "checks": passing} for p in ("hard", "medium", "easy")}
    cells.update({f"gutentag/feature_mismatch_platform_low/{p}": {
        "generator": "gutentag", "type": "feature_mismatch_platform_low", "role": "reference", "status": "reference_cell",
        "statusIfUsed": "pass", "modification": "structure_change", "pointKind": "judge", "checks": passing}
        for p in ("hard", "medium", "easy")})
    out = validity.subtype_summary(cells, protocol)
    assert out["4-b"]["verdict"] == validity.EXCLUDED and out["4-b"]["words"] == spec["words"]
    assert out["4-b"]["verdict"] not in (validity.PUBLIC_PASS, validity.CUSTOM_PASS, validity.NOT_MADE)
    assert out["4-b"]["passingPublic"] and "gutentag/feature_mismatch_platform_low" in out["4-b"]["passingFitUnconfirmed"]
    assert out["4-a"]["verdict"] == "not_run" and "excluded" not in protocol["validity"]["subTypes"]["types"]["4-a"]
    # the same cells with the exclusion removed: 4-b would be a public-generator pass (the mark alone decides)
    assert validity.subtype_summary(cells, _without_exclusion(protocol))["4-b"]["verdict"] == validity.PUBLIC_PASS
    assert [k for k, v in protocol["validity"]["subTypes"]["types"].items() if v.get("excluded")] == ["4-b"]


# protocol v13 roles of the cells whose role v14 changed (user 12/12 night: the verified sub-type counting cells became
# the conclusion cells): the sub-type table mechanics below are tested on the v13 roles they were written for
V13_ROLES = {("gutentag", "spike_amplitude"): "cross", ("gutentag", "elapsed_spike_amplitude"): "candidate",
             ("gutentag", "zero_drop_platform"): "cross", ("gutentag", "sharp_drop_platform"): "candidate",
             ("gutentag", "drift_mean_creep"): "candidate", ("gutentag", "throughput_decline_amplitude"): "candidate",
             ("numalogic", "sudden_spike_count"): "main", ("numalogic", "sudden_spike_count_elapsed"): "main",
             ("adbench", "adbench_global_elapsed"): "main", ("adbench", "adbench_local_elapsed"): "aux",
             ("numalogic", "zero_drop_global"): "main", ("numalogic", "zero_drop"): "fallback",
             ("adbench", "adbench_cluster_elapsed"): "aux", ("adbench", "adbench_dependency"): "main",
             ("adbench", "adbench_local"): "aux", ("numalogic", "feature_mismatch_window"): "aux"}


def _protocol_with_roles(roles: dict) -> dict:
    """The live protocol with the given (generator, type) roles fixed, so the cell-table tests do not depend on later
    role changes in the catalog."""
    copy = json.loads(json.dumps(_paths.load_protocol()))
    for entry in copy["injection"]["cells"]:
        if (entry["generator"], entry["type"]) in roles:
            entry["role"] = roles[(entry["generator"], entry["type"])]
    return copy


def test_cell_table_keeps_reference_cells_with_a_reason(tmp_path, monkeypatch):
    """User 2026-12-12: cells that fail or are not counted stay visible as reference cells with one line on why
    (subtype_report.cell_table); the verdicts are unchanged."""
    from research.evaluation.model_selection import subtype_report

    fixed = _protocol_with_roles({
        ("gutentag", "spike_amplitude"): "cross", ("numalogic", "sudden_spike_count"): "main",
        ("numalogic", "sudden_spike_count_elapsed"): "main", ("adbench", "adbench_local"): "aux"})
    monkeypatch.setattr(subtype_report._paths, "load_protocol", lambda: fixed)
    g7 = lambda value, ok: {"applies": True, "pass": ok, "realizedOverTargetMedian": value}  # noqa: E731
    cells = {}
    for p in ("hard", "medium", "easy"):
        cells[f"gutentag/spike_amplitude/{p}"] = {
            "generator": "gutentag", "type": "spike_amplitude", "role": "cross", "status": "cross_check",
            "statusIfUsed": "pass", "point": p, "modification": "parameters_only", "pointKind": "judge",
            "blockingFailed": [], "checks": {"G7": g7(0.9, True)}}
        cells[f"numalogic/sudden_spike_count/{p}"] = {
            "generator": "numalogic", "type": "sudden_spike_count", "role": "main", "status": "pass", "point": p,
            "modification": "parameters_only", "pointKind": "judge", "blockingFailed": [], "checks": {"G7": g7(1.0, True)}}
        cells[f"numalogic/sudden_spike_count_elapsed/{p}"] = {
            "generator": "numalogic", "type": "sudden_spike_count_elapsed", "role": "main", "point": p,
            "status": "validity_failed" if p == "easy" else "pass", "modification": "parameters_only", "pointKind": "judge",
            "blockingFailed": ["G7"] if p == "easy" else [], "checks": {"G7": g7(1.46 if p == "easy" else 1.0, p != "easy")}}
        cells[f"adbench/adbench_local/{p}/B/log_space"] = {
            "generator": "adbench", "type": "adbench_local", "input": "B", "role": "aux", "status": "validity_failed",
            "point": p, "modification": "structure_change", "pointKind": "judge", "blockingFailed": ["GR"],
            "checks": {"FM": {"pass": True}, "GR": {"applies": True, "pass": False, "inRangeShare": 0.582}}}
    path = tmp_path / "validity.json"
    path.write_text(json.dumps({"createdAt": "2026-12-12T23:00:00+09:00", "protocolVersion": "x", "cells": cells}),
                    encoding="utf-8")
    table = subtype_report.cell_table([path]).set_index("cell")
    assert table.loc["gutentag/spike_amplitude", "use"] == "셈"
    assert table.loc["numalogic/sudden_spike_count", "use"] == "참고 칸"
    assert "구성상 1" in table.loc["numalogic/sudden_spike_count", "reasonNotUsed"]
    assert table.loc["numalogic/sudden_spike_count_elapsed", "reasonNotUsed"] == "E: G7 1.46"
    local = table.loc["adbench/adbench_local/B/log_space"]
    assert local["subType"] == "4-b" and local["use"] == "참고 칸"
    assert local["reasonNotUsed"].startswith("세부 유형 대상에서 제외(사용자 12/12)") and "GR 0.582" in local["reasonNotUsed"]
    # the verdict table is unchanged by the cell table
    summary = subtype_report.table([path]).set_index("subType")
    assert summary.loc["1-a", "verdict"] == validity.PUBLIC_PASS and summary.loc["4-b", "verdict"] == validity.EXCLUDED


def test_cell_table_fm_reason_names_the_rank_correlation_and_fit_unconfirmed(tmp_path, monkeypatch):
    """An FM share above the line that fails on the rank-correlation condition is not shown as a bare share (it would
    read as a pass): window FM (values at the top level) and row FM (values in pairs). A definitionFitUnconfirmed
    reference cell gets the Korean reason and its protocol text in its own column."""
    from research.evaluation.model_selection import subtype_report

    fixed = _protocol_with_roles({("numalogic", "feature_mismatch_window"): "aux"})
    monkeypatch.setattr(subtype_report._paths, "load_protocol", lambda: fixed)
    window_fm = {"applies": True, "pass": False, "relationOutShare": 0.381, "rankCorrelationWeaker": False,
                 "spearmanInjected": 0.996, "spearmanNormal": 0.991}
    row_fm = {"applies": True, "pass": False, "rankCorrelationWeaker": False,
              "pairs": {"log_elapsed+tx_start_offset_ms": {"relationOutShare": 0.2, "spearmanInjected": 0.5,
                                                           "spearmanNormal": 0.4}}}
    assert subtype_report.check_value("FM", window_fm) == "관계 밖 0.381(순위 상관이 약해지지 않음: 주입 0.996·정상 0.991)"
    assert subtype_report.check_value("FM", row_fm) == "관계 밖 0.2(순위 상관이 약해지지 않음: 주입 0.5·정상 0.4)"
    assert subtype_report.check_value("FM", {**window_fm, "rankCorrelationWeaker": True}) == "관계 밖 0.381"
    assert subtype_report.check_value("G7", {"applies": False}) == "없음(행 칸)"
    passing = {"FM": {"applies": True, "pass": True}, "GR": {"applies": True, "pass": True}}
    cells = {"numalogic/feature_mismatch_window/medium": {
        "generator": "numalogic", "type": "feature_mismatch_window", "role": "aux", "status": "validity_failed",
        "point": "medium", "frame": "window", "modification": "structure_change", "pointKind": "judge",
        "blockingFailed": ["FM"], "checks": {"FM": window_fm}}}
    cells.update({f"gutentag/feature_mismatch_platform_low/{p}": {
        "generator": "gutentag", "type": "feature_mismatch_platform_low", "role": "reference", "status": "reference_cell",
        "statusIfUsed": "pass", "point": p, "modification": "structure_change", "pointKind": "judge",
        "blockingFailed": [], "checks": passing} for p in ("hard", "medium", "easy")})
    path = tmp_path / "validity.json"
    path.write_text(json.dumps({"createdAt": "2026-12-12T23:00:00+09:00", "protocolVersion": "x", "cells": cells}),
                    encoding="utf-8")
    table = subtype_report.cell_table([path]).set_index("cell")
    assert table.loc["numalogic/feature_mismatch_window", "reasonNotUsed"] == \
        "M: FM 관계 밖 0.381(순위 상관이 약해지지 않음: 주입 0.996·정상 0.991)"
    low = table.loc["gutentag/feature_mismatch_platform_low"]
    assert low["use"] == "참고 칸" and "정의 적합 미확인(protocol 문구는 definitionFitText 열)" in low["reasonNotUsed"]
    assert "not confirmed" in low["definitionFitText"] and "not confirmed" not in low["reasonNotUsed"]


def test_subtype_summary_verdicts():
    # the 4-b mechanics (4-b is out of the goals now), on the v13 roles the cells below were written for
    protocol = _without_exclusion(_protocol_with_roles(V13_ROLES))
    g7 = {"G7": {"applies": True, "pass": True}, "AB": {"pass": True}}  # 2-a / 2-b also need AB (v11)
    cells = {"gutentag/sharp_drop_platform/hard": {"generator": "gutentag", "type": "sharp_drop_platform", "status": "pass",
                                                   "modification": "structure_change", "pointKind": "judge", "checks": g7},
             "numalogic/zero_drop_global/hard": {"generator": "numalogic", "type": "zero_drop_global",
                                                 "status": "validity_failed", "modification": "structure_change",
                                                 "pointKind": "judge"},
             "numalogic/zero_drop/hard": {"generator": "numalogic", "type": "zero_drop", "status": "reference_cell",
                                          "statusIfUsed": "pass", "modification": "custom", "pointKind": "judge",
                                          "checks": g7},
             "gutentag/drift_mean_creep/hard": {"generator": "gutentag", "type": "drift_mean_creep", "status": "pass",
                                                "modification": "structure_change", "pointKind": "judge", "checks": g7},
             "adbench/adbench_local/single/B/log_space": {"generator": "adbench", "type": "adbench_local", "input": "B",
                                                          "status": "pass", "modification": "structure_change",
                                                          "pointKind": "judge", "checks": {}},
             "gutentag/drift_mean_creep/easy": {"generator": "gutentag", "type": "drift_mean_creep",
                                                "status": "validity_failed", "modification": "structure_change",
                                                "pointKind": "judge"}}
    out = validity.subtype_summary(cells, protocol)
    assert out["2-b"]["verdict"] == validity.PUBLIC_PASS
    assert out["2-a"]["verdict"] == validity.CUSTOM_PASS and out["2-a"]["notPassing"] == ["numalogic/zero_drop_global"]
    assert out["3-a"]["verdict"] == validity.NOT_MADE  # one failed judged point fails the cell
    assert out["4-c"]["verdict"] == "not_run"
    # passes its gates but has no FM / GR result: listed apart, not counted
    assert out["4-b"]["verdict"] == validity.NOT_MADE
    assert out["4-b"]["passingWithoutShapeCheck"] == ["adbench/adbench_local/B/log_space"]


@pytest.mark.generation_env
def test_gutentag_transcription_equals_upstream_wheel(tmp_path):
    """The upstream 1.5.0 wheel (kept outside Git; path in GUTENTAG_UPSTREAM_WHEEL) has the pinned hash and file
    hashes; its own modules — read from the wheel in memory: the custom-input base oscillation (one series column as
    the base, noise / offset / variance 0), `Anomaly.generate` and the amplitude, mean, platform and variance kinds —
    give bit-identical subsequences (variance: the base noise it writes) to the port. Stubbed, never called: the
    package root (imports the whole generator), the other base oscillations (only their KIND names are read) and the
    anomaly kind enum (imports every other kind)."""
    import hashlib
    import os
    import sys
    import types
    import zipfile
    from pathlib import Path

    path = os.environ.get("GUTENTAG_UPSTREAM_WHEEL")
    if not path or not Path(path).is_file():
        pytest.skip("GUTENTAG_UPSTREAM_WHEEL not set (upstream wheel not present)")
    assert hashlib.sha256(Path(path).read_bytes()).hexdigest() == gutentag.WHEEL_SHA256
    wheel = zipfile.ZipFile(path)
    for name, digest in gutentag.UPSTREAM_FILES.items():
        assert hashlib.sha256(wheel.read(name)).hexdigest() == digest, name

    saved = {k: v for k, v in sys.modules.items() if k == "gutenTAG" or k.startswith("gutenTAG.")}
    for k in saved:
        del sys.modules[k]

    def module(name, file=None, package=False):
        mod = types.ModuleType(name)
        mod.__package__ = name if package else name.rpartition(".")[0]
        if package:
            mod.__path__ = []
        sys.modules[name] = mod
        if file is not None:
            mod.__file__ = f"{path}!{file}"
            exec(compile(wheel.read(file).decode("utf-8"), mod.__file__, "exec"), mod.__dict__)
        return mod

    try:
        module("gutenTAG", package=True)
        module("gutenTAG.utils", "gutenTAG/utils/__init__.py", package=True)
        for sub in ("global_variables", "default_values", "types", "logger"):
            module(f"gutenTAG.utils.{sub}", f"gutenTAG/utils/{sub}.py")
        bo = module("gutenTAG.base_oscillations", package=True)
        bo.BaseOscillationInterface = module("gutenTAG.base_oscillations.interface",
                                             "gutenTAG/base_oscillations/interface.py").BaseOscillationInterface
        bo.BaseOscillation = module("gutenTAG.base_oscillations.base_oscillation",
                                    "gutenTAG/base_oscillations/base_oscillation.py").BaseOscillation
        for kind_name, kind in (("Polynomial", "polynomial"), ("Formula", "formula"),
                                ("RandomModeJump", "random-mode-jump"), ("CylinderBellFunnel", "cylinder-bell-funnel")):
            setattr(bo, kind_name, type(kind_name, (), {"KIND": kind}))
        custom = module("gutenTAG.base_oscillations.custom_input", "gutenTAG/base_oscillations/custom_input.py")
        module("gutenTAG.anomalies", package=True)
        module("gutenTAG.anomalies.types", "gutenTAG/anomalies/types/__init__.py", package=True)
        module("gutenTAG.anomalies.types.kind").AnomalyKind = None
        anomalies = sys.modules["gutenTAG.anomalies"]
        exec(compile(wheel.read("gutenTAG/anomalies/__init__.py").decode("utf-8"),
                     f"{path}!gutenTAG/anomalies/__init__.py", "exec"), anomalies.__dict__)
        kinds = {kind: module(f"gutenTAG.anomalies.types.{kind}", f"gutenTAG/anomalies/types/{kind}.py")
                 for kind in ("amplitude", "mean", "platform", "variance")}
        utypes = sys.modules["gutenTAG.utils.types"]

        series = np.random.default_rng(5).poisson(12, 200).astype("float64")
        csv = tmp_path / "series.csv"
        pd.DataFrame({"value": series}).to_csv(csv, index=False)
        base = custom.CustomInput(**{"length": 200, "variance": 0.0, "amplitude": 1.0, "offset": 0.0,
                                     "input-timeseries-path-test": str(csv), "use-column-test": "value"})
        base.generate_timeseries_and_variations(utypes.GenerationContext(np.random.SeedSequence(1)).to_bo())
        assert np.array_equal(np.asarray(base.timeseries), series) and not np.asarray(base.noise).any()

        def run(kind, parameters, start, length, creeping=0, seed=9):
            module_ = kinds[kind]
            cls = next(v for k, v in vars(module_).items() if k.startswith("Anomaly") and not k.endswith("Parameters")
                       and isinstance(v, type) and v.__module__ == module_.__name__)
            ctx = utypes.GenerationContext(np.random.SeedSequence(seed)).to_anomaly(base, [])
            anomaly = anomalies.Anomaly(anomalies.Position.Middle, start, length, creeping_length=creeping)
            return anomaly.set_anomaly(cls(cls.get_parameter_class()(**parameters))).generate(ctx)

        for factor in (1.5, 2.0, 5.0):
            got = np.asarray(run("amplitude", {"amplitude_factor": factor}, 50, 10).subsequences[0])
            assert np.array_equal(got, gutentag.amplitude(series, 50, 60, factor)), factor
        for value in (0.0, 4.5):
            got = np.asarray(run("platform", {"value": value}, 40, 10).subsequences[0])
            assert np.array_equal(got, gutentag.platform(10, value)), value
        got = np.asarray(run("mean", {"offset": 37.5}, 20, 60, creeping=54).subsequences[0])
        assert np.array_equal(got, gutentag.mean(series, 20, 80, 37.5, 54))
        base.variance = 0.3
        run("variance", {"variance": 0.9}, 70, 10, seed=13)
        rng = utypes.GenerationContext(np.random.SeedSequence(13)).rng
        assert np.array_equal(np.asarray(base.noise)[70:80], gutentag.variance_noise(rng, 10, 0.9, 0.3, 1.0))
    finally:
        for k in [k for k in sys.modules if k == "gutenTAG" or k.startswith("gutenTAG.")]:
            del sys.modules[k]
        sys.modules.update(saved)


def test_subtype_report_reads_validity_files(tmp_path):
    from research.evaluation.model_selection import subtype_report

    body = {"cells": {"gutentag/sharp_drop_platform/hard": {
        "generator": "gutentag", "type": "sharp_drop_platform", "status": "pass", "modification": "structure_change",
        "pointKind": "judge", "checks": {"G7": {"applies": True, "pass": True}, "AB": {"pass": True}}}}}
    path = tmp_path / "validity.json"
    path.write_text(__import__("json").dumps(body), encoding="utf-8")
    out = subtype_report.table([path]).set_index("subType")
    assert out.loc["2-b", "verdict"] == "public_generator_pass" and out.loc["1-a", "verdict"] == "not_run"


def test_subtype_report_reads_evaluation_files_and_refuses_mixed_segments(tmp_path):
    """User 2026-12-14: an evaluation file gives the same table from recheck_pass and the shape checks run there (AB
    for 2-b); a tuning and an evaluation file are never merged (a later run of a cell would overwrite the other)."""
    from research.evaluation.model_selection import subtype_report

    def body(segment, status, ab):
        return {"segment": segment, "cells": {"gutentag/sharp_drop_platform/hard": {
            "generator": "gutentag", "type": "sharp_drop_platform", "status": status, "modification": "structure_change",
            "pointKind": "judge", "checks": {"G7": {"applies": True, "pass": True}, "AB": {"pass": ab}}}}}

    paths = {}
    for name, item in {"eval_ok": body("eval", "recheck_pass", True), "eval_ab": body("eval", "recheck_pass", False),
                       "eval_ref": body("eval", "reference_cell", True), "tune": body("tune", "pass", True)}.items():
        paths[name] = tmp_path / f"{name}.json"
        paths[name].write_text(json.dumps(item), encoding="utf-8")
    verdict = {name: subtype_report.table([paths[name]]).set_index("subType").loc["2-b", "verdict"]
               for name in ("eval_ok", "eval_ab", "eval_ref")}
    assert verdict == {"eval_ok": validity.PUBLIC_PASS, "eval_ab": validity.NOT_MADE, "eval_ref": validity.NOT_MADE}
    with pytest.raises(subtype_report.SegmentMixError, match="older file without a segment field"):
        subtype_report.table([paths["tune"], paths["eval_ok"]])
    # 4-a on an evaluation file: re-check passes, no FM there -> 'not counted on the evaluation segment' (words only)
    four_a = {"generator": "gutentag", "type": "completion_shortfall_platform", "status": "recheck_pass",
              "modification": "structure_change", "pointKind": "judge", "subType": "4-a", "frame": "window",
              "checks": {"G7": {"applies": True, "pass": True}, "GR": {"pass": True, "landing": {"recorded": True}}}}
    for segment, words in (("eval", validity.EVAL_NOT_COUNTED_WORDS), ("tune", validity.SUBTYPE_WORDS[validity.NOT_MADE])):
        path = tmp_path / f"four_a_{segment}.json"
        path.write_text(json.dumps({"segment": segment, "cells": {"gutentag/completion_shortfall_platform/hard": four_a}}),
                        encoding="utf-8")
        row = subtype_report.table([path]).set_index("subType").loc["4-a"]
        assert row["verdict"] == validity.NOT_MADE and row["words"] == words, segment


def test_protocol_has_no_duplicate_keys():
    import json

    def strict(pairs):
        keys = [key for key, _ in pairs]
        duplicated = sorted({key for key in keys if keys.count(key) > 1})
        assert not duplicated, duplicated
        return dict(pairs)
    json.loads(_paths.PACKAGE_DIR.joinpath("protocol.json").read_text(encoding="utf-8"), object_pairs_hook=strict)


def test_range_check_counts_keys_without_range_as_outside():
    import types as pytypes

    rules = _paths.load_protocol()["validity"]["GR"]
    rng = np.random.default_rng(4)
    train = pd.DataFrame({"adapter": ["A"] * 400 + ["B"] * 5, "process": ["p"] * 400 + ["q"] * 5,
                          "arrivals": np.r_[rng.poisson(20, 400), [3] * 5].astype(float),
                          "completions": np.r_[rng.poisson(20, 400), [3] * 5].astype(float),
                          "fail_rate": 0.0, "elapsed_p95": 100.0})
    base = pytypes.SimpleNamespace(bins={"train": train, "tune": train.copy()})
    events = pd.DataFrame({"event_id": ["E0", "E1"], "adapter": ["A", "B"], "process": ["p", "q"]})
    bins = pd.DataFrame({"event_id": ["E0"] * 10 + ["E1"] * 10, "arrivals": 20.0,
                         "completions": [20.0] * 10 + [3.0] * 10, "target_completions": [20.0] * 10 + [3.0] * 10,
                         "elapsed_p95": [100.0] * 9 + [np.nan] + [100.0] * 10,
                         "target_elapsed_p95": [100.0] * 10 + [np.nan] * 10})
    cell = injection.Cell("gutentag", "completion_shortfall_platform", "medium", None, "parameters_only")
    data = validity.CellData(cell, {"frame": "window"}, events, pd.DataFrame(), np.zeros(0), bins, pd.DataFrame(), {})
    out = validity.check_range(data, base, rules, "tune")
    # key B has 5 training minutes (< 30): its 10 values count as outside; the NaN minute is left out and counted
    assert out["valuesNoKeyRangeCountedOutside"] == 10 and out["keysNotJudged"] == 1
    assert out["windowMinutesNoValue"] == 1 and out["values"] == 29
    assert out["inRangeShare"] == pytest.approx(19 / 29) and not out["pass"]


def test_elapsed_spike_g7_uses_elapsed_multiple_and_keeps_count_part():
    rules = _paths.load_protocol()["validity"]["G7"]
    events = pd.DataFrame({"event_id": ["E0", "E1"], "g7_target_elapsed": [300.0, 300.0]})
    bins = pd.DataFrame({"event_id": ["E0"] * 2 + ["E1"] * 2, "target_arrivals": [20.0] * 4, "arrivals": [20.0] * 4,
                         "target_elapsed_p95": [250.0] * 4, "elapsed_p95": [290.0, 310.0, 150.0, 150.0]})
    cell = injection.Cell("numalogic", "sudden_spike_count_elapsed", "medium")
    data = validity.CellData(cell, {"frame": "window"}, events, pd.DataFrame(), np.zeros(0), bins, pd.DataFrame(), {})
    out = validity.check_g7(data, rules, 0)
    assert out["column"] == "elapsed_p95" and out["realizedOverTargetMedian"] == pytest.approx(0.75)
    assert out["shareAtLeast"] == pytest.approx(1.0) and out["pass"]
    assert out["countPart"]["pass"] and out["countPart"]["column"] == "arrivals"
    bins["elapsed_p95"] = [100.0] * 4  # elapsed not raised: fails although the count part passes
    out = validity.check_g7(data, rules, 0)
    assert not out["pass"] and out["countPart"]["pass"]


def test_decline_amplitude_and_completion_shortfall_events():
    event, rows = gutentag.make_window_event(_series(np.full(80, 10.0)),
                                             _plan("throughput_decline_amplitude", "easy", 1005), _basis(10.0))
    values = rows["arrivals"].to_numpy()
    assert values[0] == 10 and values[-1] == 2 and np.all(np.diff(values) <= 0)
    assert event["g7_target_arrivals"] == pytest.approx(2.0)
    basis = {**_basis(10.0), "completionsQuantiles": {"hard": 7.2, "medium": 6.0, "easy": 4.4}}
    event, rows = gutentag.make_window_event(_series(np.full(40, 10.0)),
                                             _plan("completion_shortfall_platform", "medium"), basis)
    assert rows["completions"].eq(6.0).all() and rows["arrivals"].isna().all()  # arrivals not targeted
    event, rows = gutentag.make_window_event(_series(np.full(40, 10.0)),
                                             _plan("completion_shortfall_platform", "medium"), _basis(10.0))
    assert not event["changed"] and "no_training_quantile" in event["note"]


def test_subtype_summary_reference_cells_never_count():
    cells = {"numalogic/sudden_spike_count_elapsed/medium/native": {
        "generator": "numalogic", "type": "sudden_spike_count_elapsed", "variant": "native", "role": "reference",
        "status": "reference_cell", "statusIfUsed": "pass", "modification": "structure_change", "pointKind": "judge",
        "checks": {"G7": {"applies": True, "pass": True}}}}
    out = validity.subtype_summary(cells, _paths.load_protocol())["1-b"]
    assert out["verdict"] == validity.NOT_MADE
    assert out["passingReferenceOnly"] == ["numalogic/sudden_spike_count_elapsed/native"]


def _gr_world(seed=5):
    import types as pytypes

    rng = np.random.default_rng(seed)
    train = pd.DataFrame({"adapter": "A", "process": "p", "arrivals": rng.poisson(20, 500).astype(float),
                          "completions": rng.poisson(20, 500).astype(float), "fail_rate": 0.0,
                          "elapsed_p95": rng.normal(100, 5, 500)})
    return pytypes.SimpleNamespace(bins={"train": train, "tune": train.copy()})


def test_range_check_judges_landing_minutes_of_delayed_rows():
    """GR (coordinator review 2): completions and elapsed p95 at the minute where delayed rows land (after the
    interval) are judged with the interval values; a window cache without the landing record fails."""
    rules = _paths.load_protocol()["validity"]["GR"]
    base = _gr_world()
    events = pd.DataFrame({"event_id": ["E0"], "adapter": ["A"], "process": ["p"]})
    bins = pd.DataFrame({"event_id": "E0", "arrivals": 20.0, "completions": [15.0] * 10,
                         "target_completions": [15.0] * 10, "elapsed_p95": 100.0})
    cell = injection.Cell("gutentag", "completion_shortfall_platform", "medium", None, "parameters_only")
    missing = validity.CellData(cell, {"frame": "window"}, events, pd.DataFrame(), np.zeros(0), bins, pd.DataFrame(), {})
    out = validity.check_range(missing, base, rules, "tune")
    assert out["inRangeShare"] == 1.0 and not out["pass"] and out["reason"] == "landing_minutes_not_recorded"
    landing = pd.DataFrame({"event_id": ["E0"], "bin": [10], "arrivals": [20.0], "completions": [70.0],
                            "fail_rate": [0.0], "elapsed_p95": [60_000.0], "rows_landed": [50],
                            "completions_before": [20.0], "elapsed_p95_before": [100.0]})
    data = validity.CellData(cell, {"frame": "window"}, events, pd.DataFrame(), np.zeros(0), bins, pd.DataFrame(), {},
                             landing=landing)
    out = validity.check_range(data, base, rules, "tune")
    # judged apart (review 3): the 10 interval values are all inside, the 2 landing values (completions 70, elapsed
    # 60 s) are both outside -> the landing share 0 < 0.9 fails GR on its own
    assert out["values"] == 10 and out["inRangeShare"] == 1.0 and not out["pass"]
    assert out["reason"] == "landing_minutes_outside_range" and out["landing"]["pass"] is False
    assert out["landing"]["minutes"] == 1 and out["landing"]["inRangeShare"] == 0.0 and out["landing"]["rowsLanded"] == 50
    assert out["byColumn"]["landing_completions"]["aboveRange"] == 1
    assert out["windowMinutesNoValueShare"] == 0.0
    # nothing landed outside (empty record): the interval alone decides
    empty = validity.CellData(cell, {"frame": "window"}, events, pd.DataFrame(), np.zeros(0), bins, pd.DataFrame(), {},
                              landing=landing.iloc[0:0])
    out = validity.check_range(empty, base, rules, "tune")
    assert out["pass"] and out["landing"]["minutes"] == 0


def test_ratio_g7_counts_targeted_minutes_without_value():
    rules = _paths.load_protocol()["validity"]["G7"]
    events = pd.DataFrame({"event_id": ["E0"], "g7_target_elapsed": [300.0]})
    bins = pd.DataFrame({"event_id": "E0", "bin": np.arange(10), "arrivals": 10.0, "target_arrivals": 10.0,
                         "elapsed_p95": [300.0] * 8 + [np.nan] * 2, "target_elapsed_p95": 300.0})
    out = validity.check_g7(_cell_data("sudden_spike_count_elapsed_mean", events, bins), rules, 0)
    assert out["pass"] and out["targetedMinutes"] == 10 and out["targetedMinutesNoValue"] == 2


def test_decline_g7_records_low_end_target_events():
    """Review 4: the weak-check record counts END TARGETS (fraction x key median) below 3, not key medians: E0 (median
    8, target 2.5) counts, E1 (median 2.5 but target given as 4) does not."""
    rules = _paths.load_protocol()["validity"]["G7"]
    events = pd.DataFrame({"event_id": ["E0", "E1"], "adapter": ["A", "B"], "process": ["p", "q"],
                           "g7_target_arrivals": [2.5, 4.0], "count_median": [8.0, 2.5]})
    bins = pd.concat([pd.DataFrame({"event_id": e, "bin": np.arange(60),
                                    "arrivals": np.linspace(m, t, 60).round()}) for e, m, t in (("E0", 8, 2.5), ("E1", 8, 4))])
    out = validity.check_g7(_cell_data("throughput_decline_amplitude", events, bins), rules, 0)
    assert out["keysEndTargetBelow3PerMinute"] == 1 and out["eventsEndTargetBelow3PerMinute"] == 1 and out["keys"] == 2
    assert "weak check" in out["endRatioNote"]


def test_subtype_summary_records_attempt_numbers():
    protocol = _paths.load_protocol()
    ok = {"status": "pass", "checks": {"G7": {"applies": True, "pass": True}}}
    cells = {"gutentag/throughput_decline_creep/easy": {**ok, "generator": "gutentag", "type": "throughput_decline_creep",
                                                         "role": "candidate", "modification": "structure_change",
                                                         "status": "validity_failed"},
             "gutentag/throughput_decline_amplitude/easy": {**ok, "generator": "gutentag",
                                                             "type": "throughput_decline_amplitude", "role": "candidate",
                                                             "modification": "structure_change"}}
    out = validity.subtype_summary(cells, protocol)["3-b"]
    assert out["attempts"] == {"gutentag/throughput_decline_amplitude": 2, "gutentag/throughput_decline_creep": 1}
    assert out["verdict"] == validity.PUBLIC_PASS


def test_elapsed_mean_cell_is_registered_like_the_elapsed_cell():
    protocol = _paths.load_protocol()
    entry = next(c for c in protocol["injection"]["cells"] if c["type"] == "sudden_spike_count_elapsed_mean")
    assert entry["subType"] == "1-b" and entry["attempt"] == 2 and entry["role"] == "candidate"
    assert "arithmetic" in entry["modificationParts"]["size"].lower()
    assert "sudden_spike_count_elapsed_mean" in injection.transaction_unit_types(protocol)
    assert injection.DESIGN_TYPES["sudden_spike_count_elapsed_mean"] == "sudden_spike_count_elapsed"
    assert "sudden_spike_count_elapsed_mean" in validity.ELAPSED_SPIKE_TYPES


@pytest.mark.generation_env
def test_elapsed_mean_cell_sizes_on_the_arithmetic_mean():
    """1-b attempt 2: the moved minutes' mean elapsed p95 target = expm1(center + steps x sigma) (= g7_target_elapsed);
    the attempt-1 recipe (log-space step) lands above it on the same series and seed."""
    from research.evaluation.model_selection.generators import numalogic_gen

    rng = np.random.default_rng(9)
    n = 400
    segment = pd.DataFrame({"adapter": "DB.READER", "process": "P_A", "bin": 30_001_000 + np.arange(n),
                            "arrivals": rng.poisson(20, n).astype(float), "completions": rng.poisson(20, n).astype(float),
                            "fail_rate": 0.0, "elapsed_p95": np.exp(rng.normal(np.log(200), 0.3, n))})
    plan = pd.DataFrame([{"event_id": f"S{i}", "adapter": "DB.READER", "process": "P_A",
                          "start_bin": 30_001_000 + 100, "type": kind, "level": "easy", "seed": 21,
                          "magnitude": "rescaled"}
                         for i, kind in enumerate(("sudden_spike_count_elapsed_mean", "sudden_spike_count_elapsed"))])
    events, targets, _ = numalogic_gen.generate(segment, plan, reference_bins=segment)
    events = events.set_index("event_id")
    mean_new = targets.loc[targets["event_id"] == "S0", "elapsed_p95"].mean()
    mean_old = targets.loc[targets["event_id"] == "S1", "elapsed_p95"].mean()
    assert events.loc["S0", "g7_target_elapsed"] == pytest.approx(events.loc["S1", "g7_target_elapsed"])
    assert mean_new == pytest.approx(events.loc["S0", "g7_target_elapsed"], rel=1e-3)
    assert mean_old > mean_new
    assert "arithmetic" in events.loc["S0", "strength_rule"]


def test_range_check_landing_and_interval_must_each_pass():
    """Interval 9/10 inside and landing 1/2 inside: pooled it would be 10/12 (< 0.9 anyway); with interval 10/10 and
    landing 1/2 the pooled share 11/12 = 0.917 would pass, the separate landing share 0.5 fails."""
    rules = _paths.load_protocol()["validity"]["GR"]
    base = _gr_world()
    events = pd.DataFrame({"event_id": ["E0"], "adapter": ["A"], "process": ["p"]})
    bins = pd.DataFrame({"event_id": "E0", "arrivals": 20.0, "completions": [15.0] * 10, "target_completions": [15.0] * 10,
                         "elapsed_p95": 100.0})
    landing = pd.DataFrame({"event_id": ["E0", "E0"], "bin": [10, 3], "kind": ["end_landing", "start_moved"],
                            "arrivals": [20.0, 30.0], "completions": [20.0, 20.0], "fail_rate": [0.0, 0.0],
                            "elapsed_p95": [60_000.0, 100.0], "rows_landed": [5, 4], "arrivals_before": [20.0, 21.0],
                            "completions_before": [20.0, 20.0], "elapsed_p95_before": [100.0, 100.0]})
    cell = injection.Cell("gutentag", "completion_shortfall_platform", "medium", None, "parameters_only")
    data = validity.CellData(cell, {"frame": "window"}, events, pd.DataFrame(), np.zeros(0), bins, pd.DataFrame(), {},
                             landing=landing)
    out = validity.check_range(data, base, rules, "tune")
    assert out["inRangeShare"] == 1.0 and out["landing"]["inRangeShare"] == 0.5 and not out["pass"]
    # the start-moved minute is recorded only (arrivals there), never judged
    assert out["landing"]["minutes"] == 1 and out["landing"]["startMoved"]["minutes"] == 1
    assert out["landing"]["startMoved"]["arrivalsMedian"] == 30.0 and out["landing"]["startMoved"]["arrivalsBeforeMedian"] == 21.0


def _window_gr_cell(recorded, gr_pass=True):
    gr = {"pass": gr_pass, "landing": {"recorded": True}} if recorded else {"pass": gr_pass}
    return {"generator": "gutentag", "type": "completion_shortfall_platform", "status": "pass" if gr_pass else "validity_failed",
            "role": "candidate", "modification": "structure_change", "pointKind": "judge",
            "checks": {"FM": {"pass": True}, "GR": gr}}


def test_window_range_cell_needs_landing_record_to_count():
    protocol = _paths.load_protocol()
    old = {"gutentag/completion_shortfall_platform/hard": _window_gr_cell(recorded=False)}
    out = validity.subtype_summary(old, protocol)["4-a"]
    assert out["verdict"] == validity.NOT_MADE
    assert out["passingWithoutShapeCheck"] == ["gutentag/completion_shortfall_platform"]
    new = {"gutentag/completion_shortfall_platform/hard": _window_gr_cell(recorded=True)}
    assert validity.subtype_summary(new, protocol)["4-a"]["verdict"] == validity.PUBLIC_PASS


def test_subtype_report_does_not_depend_on_file_order(tmp_path):
    """An older file (GR without landing, 'passing') and a newer one (GR with landing, failing) give the same table in
    either argument order: files merge by createdAt, and the old result is not a shape check anyway."""
    from research.evaluation.model_selection import subtype_report

    older = {"createdAt": "2026-12-12T15:00:00+09:00",
             "cells": {"gutentag/completion_shortfall_platform/hard": _window_gr_cell(recorded=False)}}
    newer = {"createdAt": "2026-12-12T15:30:00+09:00",
             "cells": {"gutentag/completion_shortfall_platform/hard": _window_gr_cell(recorded=True, gr_pass=False)}}
    a, b = tmp_path / "a.json", tmp_path / "b.json"
    a.write_text(json.dumps(older), encoding="utf-8")
    b.write_text(json.dumps(newer), encoding="utf-8")
    one, two = subtype_report.table([a, b]), subtype_report.table([b, a])
    pd.testing.assert_frame_equal(one, two)
    row = one.set_index("subType").loc["4-a"]
    assert row["verdict"] == validity.NOT_MADE and row["notPassing"] == "gutentag/completion_shortfall_platform"
    assert row["sources"] == f"gutentag/completion_shortfall_platform <- {b}"
    # without createdAt the file time decides (older file written first), with a warning
    del older["createdAt"], newer["createdAt"]
    a.write_text(json.dumps(older), encoding="utf-8")
    import os
    os.utime(a, (1_000_000, 1_000_000))
    b.write_text(json.dumps(newer), encoding="utf-8")
    with pytest.warns(subtype_report.SubtypeMergeWarning, match="no createdAt"):
        one = subtype_report.table([a, b])
    with pytest.warns(subtype_report.SubtypeMergeWarning):
        two = subtype_report.table([b, a])
    pd.testing.assert_frame_equal(one, two)


def test_subtype_report_warns_on_mixed_protocol_versions(tmp_path):
    from research.evaluation.model_selection import subtype_report

    cell = {"gutentag/completion_shortfall_platform/hard": _window_gr_cell(recorded=True)}
    a, b = tmp_path / "a.json", tmp_path / "b.json"
    a.write_text(json.dumps({"createdAt": "2026-12-12T15:00:00+09:00", "protocolVersion": "v9", "cells": cell}), encoding="utf-8")
    b.write_text(json.dumps({"createdAt": "2026-12-12T16:00:00+09:00", "protocolVersion": "v10", "cells": {}}),
                 encoding="utf-8")
    with pytest.warns(subtype_report.SubtypeMergeWarning, match="protocol versions differ"):
        out = subtype_report.table([a, b])
    assert out.set_index("subType").loc["4-a", "sources"] == f"gutentag/completion_shortfall_platform <- {a}"


def test_partial_landing_record_counts_as_not_recorded(tmp_path):
    """A cell whose batches have the landing file only in part has no landing record (GR then fails)."""
    events = pd.DataFrame({"event_id": ["E0"], "adapter": ["A"], "process": ["p"], "start_bin": [0], "end_bin": [9]})
    landing = pd.DataFrame({"event_id": ["E0"], "bin": [10], "kind": ["end_landing"]})
    cell = injection.Cell("gutentag", "completion_shortfall_platform", "medium", None, "parameters_only")
    manifest = {"batches": {}}
    for name, with_landing in (("b1", True), ("b2", False)):
        folder = tmp_path / name
        folder.mkdir()
        events.to_parquet(folder / "events.parquet", index=False)
        if with_landing:
            landing.to_parquet(folder / "landing_bins.parquet", index=False)
        manifest["batches"][name] = {"cell": cell.id, "status": "ok", "planned": 1, "log": {}}
    (tmp_path / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    data = validity.load_cells(tmp_path, [cell], _paths.load_protocol())[cell.id]
    assert data.landing is None
    (tmp_path / "b2" / "landing_bins.parquet").write_bytes((tmp_path / "b1" / "landing_bins.parquet").read_bytes())
    assert validity.load_cells(tmp_path, [cell], _paths.load_protocol())[cell.id].landing is not None


def test_by_construction_cells_are_listed_not_counted():
    protocol = _protocol_with_roles(V13_ROLES)  # v13 roles, as the cells below say (v14: test_subtype_conclusion)
    g7 = {"G7": {"applies": True, "pass": True}}
    base = {"status": "pass", "modification": "structure_change", "pointKind": "judge", "checks": g7}
    cells = {"numalogic/sudden_spike_count_elapsed_mean/hard": {**base, "generator": "numalogic",
                                                                 "type": "sudden_spike_count_elapsed_mean",
                                                                 "role": "candidate"},
             "numalogic/sudden_spike_count/hard": {**base, "generator": "numalogic", "type": "sudden_spike_count",
                                                   "role": "main"},
             "gutentag/spike_amplitude/medium": {**base, "generator": "gutentag", "type": "spike_amplitude",
                                                 "role": "cross", "status": "reference_cell", "statusIfUsed": "pass"}}
    out = validity.subtype_summary(cells, protocol)
    assert out["1-b"]["verdict"] == validity.NOT_MADE
    assert out["1-b"]["passingByConstruction"] == ["numalogic/sudden_spike_count_elapsed_mean"]
    assert out["1-a"]["verdict"] == validity.PUBLIC_PASS and out["1-a"]["passingPublic"] == ["gutentag/spike_amplitude"]
    assert out["1-a"]["passingByConstruction"] == ["numalogic/sudden_spike_count"]
    assert "구성상" in out["1-a"]["byConstructionWords"]


def test_elapsed_amplitude_event_uses_the_upstream_bell_and_constant_target():
    event, rows = gutentag.make_window_event(_series(np.full(40, 10.0)), _plan("elapsed_spike_amplitude", "medium"),
                                             _basis(10.0))
    median = float(np.expm1(np.log1p(100.0)))
    k = event["g7_target_elapsed"] / median
    assert event["target_multiple"] == pytest.approx(k) and k > 1
    assert np.allclose(rows["factor"].to_numpy(), gutentag.amplitude_bell(10, k))
    assert rows["factor"].iloc[0] == pytest.approx(1.0) and rows["factor"].max() == pytest.approx(k)
    assert np.allclose(rows["elapsed_p95"].to_numpy(), 100.0 * rows["factor"].to_numpy())
    assert rows["arrivals"].isna().all()  # arrivals untouched


def test_drift_g7_end_uses_the_constant_target():
    """Review 4: the 3-a end ratio = realized tail p95 / g7_target_elapsed (k x key median), not the per-minute target."""
    rules = _paths.load_protocol()["validity"]["G7"]
    ramp = np.linspace(100, 300, 60)
    bins = pd.DataFrame({"event_id": "E0", "bin": np.arange(60), "elapsed_p95": ramp, "target_elapsed_p95": ramp * 2})
    events = pd.DataFrame({"event_id": ["E0"], "g7_target_elapsed": [300.0]})
    out = validity.check_g7(_cell_data("drift_mean_creep", events, bins), rules, 0)
    assert out["pass"] and out["endRatioEventMedian"] == pytest.approx(np.median(ramp[-6:]) / 300.0)
    assert out["eventsConstantEndTarget"] == 1 and out["eventsGeneratorEndTarget"] == 0
    # without the column (cross-check cells): the generator's per-minute target, counted apart
    out = validity.check_g7(_cell_data("drift_mean_creep", events.drop(columns="g7_target_elapsed"), bins), rules, 0)
    assert out["eventsGeneratorEndTarget"] == 1 and out["endRatioEventMedian"] == pytest.approx(0.5)


def _ab_world(level_series):
    """Clean tune bins of key (A, p): 10 arrivals every minute for bins 0..99 (the event sits at 50..)."""
    import types as pytypes

    clean = pd.DataFrame({"adapter": "A", "process": "p", "bin": np.arange(100), "arrivals": 10.0})
    return pytypes.SimpleNamespace(bins={"tune": clean, "train": clean})


def _ab_data(cell_type, after, g7_target=None, before=10.0):
    events = pd.DataFrame({"event_id": ["E0"], "adapter": ["A"], "process": ["p"],
                           "g7_target_arrivals": [g7_target if g7_target is not None else np.nan],
                           "target_multiple": [np.nan], "count_median": [10.0]})
    after = np.asarray(after, float)
    bins = pd.DataFrame({"event_id": "E0", "bin": 50 + np.arange(len(after)), "arrivals": after,
                         "target_arrivals": after, "arrivals_before": before})
    cell = injection.Cell("gutentag", cell_type, "medium", None, "parameters_only")
    return validity.CellData(cell, {"frame": "window"}, events, pd.DataFrame(), np.zeros(0), bins, pd.DataFrame(), {})


def test_abrupt_check_passes_a_step_and_fails_a_ramp_or_late_step():
    rules = _paths.load_protocol()["validity"]["AB"]
    base = _ab_world(None)
    step = validity.check_abrupt(_ab_data("sharp_drop_platform", [3.0] * 10, 10 / 3), base, rules, "tune")
    assert step["pass"] and step["reachShare"] == 1.0 and step["earlyShareEventMedian"] == pytest.approx(1.0)
    stop = validity.check_abrupt(_ab_data("zero_drop_platform", [0.0] * 3), base, rules, "tune")
    assert stop["pass"] and stop["reachShare"] == 1.0
    ramp = np.round(np.linspace(10, 3, 60))  # a 3-b-like decline over 60 minutes
    out = validity.check_abrupt(_ab_data("sharp_drop_platform", ramp, 10 / 3), base, rules, "tune")
    assert not out["pass"] and out["reachShare"] == 0.0 and out["earlyShareEventMedian"] < 0.2
    late = validity.check_abrupt(_ab_data("sharp_drop_platform", [10.0] * 3 + [3.0] * 7, 10 / 3), base, rules, "tune")
    assert not late["pass"]  # the step comes after the window: neither reached nor early


def test_abrupt_check_uses_the_constant_level_not_the_generator_target():
    """The bins' target_arrivals equal the realized values (a matched generator target), but the constant level
    (fraction x key median) is 2: realized 5 every minute is a drop, yet it does not reach the level -> fails."""
    rules = _paths.load_protocol()["validity"]["AB"]
    out = validity.check_abrupt(_ab_data("sharp_drop_platform", [5.0] * 10, 2.0), _ab_world(None), rules, "tune")
    assert not out["pass"] and out["reachShare"] == 0.0 and out["earlyShareEventMedian"] == pytest.approx(1.0)
    # no constant level at all: not judged, counted as not reached
    out = validity.check_abrupt(_ab_data("sharp_drop_platform", [3.0] * 10, None), _ab_world(None), rules, "tune")
    assert not out["pass"] and out["eventsNotJudged"]["no_constant_level"] == 1


def test_abrupt_check_is_record_only_for_3b():
    rules = _paths.load_protocol()["validity"]["AB"]
    ramp = np.round(np.linspace(10, 3, 60))
    out = validity.check_abrupt(_ab_data("throughput_decline_amplitude", ramp, 10 / 3), _ab_world(None), rules, "tune",
                                record_only=True)
    assert out["pass"] is None and out["recordOnly"] and out["wouldPass"] is False
    status, failed = validity.decide_status("candidate", {"AB": out}, _paths.load_protocol()["validity"]["blocking"])
    assert "AB" not in failed


def test_definitional_cells_count_only_with_the_abrupt_check():
    protocol = _paths.load_protocol()
    entry = next(c for c in protocol["injection"]["cells"] if c["type"] == "sharp_drop_platform")
    assert entry["shapeCheckByConstruction"] and entry["byConstructionCounted"] == "AB"
    assert "AB" in protocol["validity"]["blocking"] and int(protocol["version"].rsplit("-v", 1)[1]) >= 11
    cell = {"generator": "gutentag", "type": "sharp_drop_platform", "status": "pass", "role": "candidate",
            "modification": "structure_change", "pointKind": "judge",
            "checks": {"G7": {"applies": True, "pass": True}, "AB": {"pass": True}}}
    out = validity.subtype_summary({"gutentag/sharp_drop_platform/hard": cell}, protocol)["2-b"]
    assert out["verdict"] == validity.PUBLIC_PASS and out["words"] == validity.BY_DEFINITION_WORDS
    assert out["passingByDefinition"] == ["gutentag/sharp_drop_platform"] and out["passingByConstruction"] == []
    # a result from before AB (no AB check) is not a shape check
    old = {**cell, "checks": {"G7": {"applies": True, "pass": True}}}
    out = validity.subtype_summary({"gutentag/sharp_drop_platform/hard": old}, protocol)["2-b"]
    assert out["verdict"] == validity.NOT_MADE and out["passingWithoutShapeCheck"] == ["gutentag/sharp_drop_platform"]


def test_variance_frontier_probe_is_reference_with_its_own_settings():
    """4-b probe: GutenTAG variance at 0.95 / 1.0 / 1.05 x key sigma (hard -> easy), reference role (never claimed),
    placed like the variance reference cell and checked with the row FM check."""
    protocol = _paths.load_protocol()
    entries = {(e["generator"], e["type"]): e for e in protocol["injection"]["cells"]}
    entry = entries[("gutentag", "feature_mismatch_variance_frontier")]
    assert entry["role"] == "reference" and entry["subType"] == "4-b" and entry["frame"] == "row"
    assert [gutentag.variance_steps("feature_mismatch_variance_frontier", p) for p in entry["points"]] == [0.95, 1.0, 1.05]
    assert gutentag.variance_steps("feature_mismatch_variance", "hard") == 2.0  # the first variance cell is unchanged
    assert "feature_mismatch_variance_frontier" in gutentag.VARIANCE_TYPES
    # the same upstream noise: sd = k x sigma around the key log median
    values = gutentag.variance_log_values(np.random.default_rng(3), 20000, 5.0, 0.4, 0.95)
    assert abs(values.mean() - 5.0) < 0.01 and abs(values.std() - 0.95 * 0.4) < 0.01
    assert validity.DIRECTIONS["feature_mismatch_variance_frontier"] == "both"


def test_platform_low_uses_training_quantiles_and_records_how_q_was_picked():
    """4-b attempt 4: GutenTAG platform on row elapsed = the key's TRAINING S-row elapsed quantile (inside the GR
    range p1..p99 by choice of q). How q was picked is recorded as it happened (pointChoice): tuning-day simulation
    first, training segment to re-check, medium after the results."""
    protocol = _paths.load_protocol()
    entries = {(e["generator"], e["type"]): e for e in protocol["injection"]["cells"]}
    entry = entries[("gutentag", "feature_mismatch_platform_low")]
    # reference since the coordinator decision 2026-12-12 (fit to the definition not shown); the point choice records
    # that the tuning-day simulation was looked at first
    assert entry["role"] == "reference" and entry["subType"] == "4-b" and "TRAINING" in entry["pointChoice"]
    assert "FIRST" in entry["pointChoice"] and "after seeing the results" in entry["pointChoice"]
    assert gutentag.PLATFORM_LOW_Q == {"hard": 0.075, "medium": 0.05, "easy": 0.02}
    assert "feature_mismatch_platform_low" in gutentag.ROW_ELAPSED_TYPES
    assert validity.DIRECTIONS["feature_mismatch_platform_low"] == "down"

    class FakeBase:
        _cache: dict = {}

        def segment_rows(self, segment):
            assert segment == "train"
            values = np.arange(1, 101, dtype="float64")
            return pd.DataFrame({"adapter": ["a"] * 100 + ["b"] * 10, "process": ["p"] * 110,
                                 "status": ["S"] * 99 + ["F"] + ["S"] * 10,
                                 "elapsed_ms": np.concatenate([values, np.ones(10)])})

    fake = FakeBase()
    # S rows only (the F row 100 ms is left out, as in the GR range)
    assert injection.training_elapsed_quantile(fake, "a", "p", 0.05) == pytest.approx(np.quantile(np.arange(1, 100), 0.05))
    assert injection.training_elapsed_quantile(fake, "b", "p", 0.05) is None  # fewer than MIN_VALUES_FOR_KEY rows
    assert list(gutentag.platform(3, 7.0)) == [7.0, 7.0, 7.0]


def test_realize_platform_elapsed_changes_only_target_rows_keeps_start():
    """`realize_platform_elapsed`: only S rows that are later rows of a multi-row transaction, of the event key, starting
    in the 10-minute interval get elapsed = round(training quantile) (END moves, START stays); the rest is untouched."""
    from pathlib import Path

    from research.evaluation.model_selection import windows

    start = pd.Timestamp("2025-12-28 10:00:00")
    times = [start + pd.Timedelta(seconds=5), start + pd.Timedelta(minutes=1, seconds=3),
             start + pd.Timedelta(minutes=2), start + pd.Timedelta(minutes=12), start + pd.Timedelta(minutes=3)]
    rows = pd.DataFrame({"uid": range(5), "adapter": ["a", "a", "a", "a", "b"], "process": ["p"] * 5,
                         "status": ["S", "S", "F", "S", "S"], "startTime": times,
                         "endTime": [t + pd.Timedelta(milliseconds=400) for t in times],
                         "elapsed_ms": [400.0] * 5, "event_id": pd.Series([None] * 5, dtype="object"),
                         "changed": [""] * 5})
    rows["start_bin"] = windows.epoch_minutes(rows["startTime"])
    rows["end_bin"] = windows.epoch_minutes(rows["endTime"])
    timing = pd.DataFrame({"tx_rows": [2, 2, 2, 2, 2], "tx_offset": [0.0, 50.0, 50.0, 50.0, 50.0]}, index=rows.index)
    train = pd.DataFrame({"adapter": ["a"] * 99, "process": ["p"] * 99, "status": ["S"] * 99,
                          "elapsed_ms": np.arange(1, 100, dtype="float64")})

    class FakeBase:
        def __init__(self):
            self._cache = {}

        def time_values(self, segment):
            return timing

        def segment_rows(self, segment):
            return train

    context = injection.BuildContext(base=FakeBase(), protocol={}, out=Path("."), gen_python=None, seed=11, segment="tune")
    plan = pd.DataFrame({"event_id": ["e1"], "adapter": ["a"], "process": ["p"], "start_bin": [int(rows["start_bin"][0])]})
    cell = injection.Cell("gutentag", "feature_mismatch_platform_low", "hard")
    out = injection.realize_platform_elapsed(context, cell, plan, rows)
    got = out.rows.set_index("uid")
    value = round(float(np.quantile(np.arange(1, 100), gutentag.PLATFORM_LOW_Q["hard"])))
    assert got.loc[1, "event_id"] == "e1" and got.loc[1, "elapsed_ms"] == value
    assert got.loc[1, "startTime"] == times[1] and got.loc[1, "endTime"] == times[1] + pd.Timedelta(milliseconds=value)
    for uid in (0, 2, 3):  # first row of its transaction / failed row / outside the interval
        assert pd.isna(got.loc[uid, "event_id"]) and got.loc[uid, "endTime"] == times[uid] + pd.Timedelta(milliseconds=400)
    assert 4 not in got.index  # another key: not in the event key's rows
    assert out.events["upstream_parameter"].tolist() == [value] and out.log["rowsPlaced"] == 1


def test_fit_unconfirmed_reference_cell_keeps_subtype_not_made():
    """4-b platform-low (coordinator decision 2026-12-12): reference role, its blocking checks pass but the fit to the
    definition is not shown -> listed in passingFitUnconfirmed, never counted; the sub-type stays not_made with the
    'user decision waits' words."""
    protocol = _without_exclusion(_paths.load_protocol())  # the 4-b mechanics, 4-b is out of the goals now
    entry = {(e["generator"], e["type"]): e for e in protocol["injection"]["cells"]}[("gutentag", "feature_mismatch_platform_low")]
    assert entry["role"] == "reference" and entry["definitionFitUnconfirmed"] is True
    passing = {"FM": {"applies": True, "pass": True}, "GR": {"applies": True, "pass": True}}
    cells = {f"gutentag/feature_mismatch_platform_low/{p}": {
        "generator": "gutentag", "type": "feature_mismatch_platform_low", "role": "reference", "status": "reference_cell",
        "statusIfUsed": "pass", "modification": "structure_change", "pointKind": "judge", "checks": passing}
        for p in ("hard", "medium", "easy")}
    cells["adbench/adbench_dependency/single/Bx/log_space"] = {
        "generator": "adbench", "type": "adbench_dependency", "input": "Bx", "role": "main", "status": "validity_failed",
        "modification": "structure_change", "pointKind": "judge", "checks": {"FM": {"pass": False}}}
    out = validity.subtype_summary(cells, protocol)["4-b"]
    assert out["verdict"] == validity.NOT_MADE and out["words"] == validity.FIT_UNCONFIRMED_WORDS
    assert out["passingPublic"] == [] and list(out["passingFitUnconfirmed"]) == ["gutentag/feature_mismatch_platform_low"]
    assert "not confirmed" in out["passingFitUnconfirmed"]["gutentag/feature_mismatch_platform_low"]


def test_role_comes_from_the_protocol_not_the_result_file():
    """A result file written while platform-low was a candidate (role 'candidate', status 'pass') must not make 4-b a
    public-generator pass: the protocol role is used (definitionFitUnconfirmed -> reference) and the mismatch warned."""
    protocol = _without_exclusion(_paths.load_protocol())  # the 4-b mechanics, 4-b is out of the goals now
    passing = {"FM": {"applies": True, "pass": True}, "GR": {"applies": True, "pass": True}}
    cells = {f"gutentag/feature_mismatch_platform_low/{p}": {
        "generator": "gutentag", "type": "feature_mismatch_platform_low", "role": "candidate", "status": "pass",
        "modification": "structure_change", "pointKind": "judge", "checks": passing} for p in ("hard", "medium", "easy")}
    with pytest.warns(validity.SubtypeRoleWarning):
        out = validity.subtype_summary(cells, protocol)["4-b"]
    assert out["verdict"] == validity.NOT_MADE and out["passingPublic"] == []
    assert out["words"] == validity.FIT_UNCONFIRMED_WORDS
    assert out["roleChanged"] == {"gutentag/feature_mismatch_platform_low": ["candidate", "reference"]}
    # even with the field removed from a protocol copy, the file role is not trusted over the protocol role
    copy = json.loads(json.dumps(protocol))
    for e in copy["injection"]["cells"]:
        if e["type"] == "feature_mismatch_platform_low":
            e.pop("definitionFitUnconfirmed")
    with pytest.warns(validity.SubtypeRoleWarning):
        assert validity.subtype_summary(cells, copy)["4-b"]["passingPublic"] == []


def test_fit_unconfirmed_cell_stays_reference_for_any_variant_or_input():
    """A cell whose (generator, type) is marked definitionFitUnconfirmed is a reference cell even when its variant or
    input matches no catalog entry (a native-size or synthetic cell must not bypass the mark)."""
    protocol = _without_exclusion(_paths.load_protocol())  # the 4-b mechanics, 4-b is out of the goals now
    passing = {"FM": {"applies": True, "pass": True}, "GR": {"applies": True, "pass": True}}
    for variant, inp in (("native", None), ("original", "Bx")):
        cells = {f"gutentag/feature_mismatch_platform_low/{p}/{variant}": {
            "generator": "gutentag", "type": "feature_mismatch_platform_low", "role": "main", "status": "pass",
            "variant": variant, "input": inp, "level": p, "modification": "structure_change", "pointKind": "judge",
            "checks": passing} for p in ("hard", "medium", "easy")}
        with pytest.warns(validity.SubtypeRoleWarning):
            out = validity.subtype_summary(cells, protocol)["4-b"]
        assert out["verdict"] == validity.NOT_MADE and out["passingPublic"] == [], (variant, inp)
