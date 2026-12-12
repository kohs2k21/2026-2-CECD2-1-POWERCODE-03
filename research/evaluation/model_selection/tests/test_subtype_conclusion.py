"""Protocol v14 (user 12/12 night): the verified sub-type counting cells are the ML conclusion cells; every other value
cell is shown apart (reference / cross / candidate) and never enters a verdict; the verdict numbers stay those of v13."""
from __future__ import annotations

import numpy as np
import pandas as pd

from research.evaluation.model_selection import _paths, aggregate, injection

COUNTING = {("gutentag", "spike_amplitude"): ("1-a", "main"),
            ("gutentag", "elapsed_spike_amplitude"): ("1-b", "main"),
            ("gutentag", "zero_drop_platform"): ("2-a", "main"),
            ("gutentag", "sharp_drop_platform"): ("2-b", "main"),
            ("numalogic", "gradual_drift"): ("3-a", "main"),
            ("gutentag", "drift_mean_creep"): ("3-a", "aux"),
            ("gutentag", "throughput_decline_amplitude"): ("3-b", "main")}
# protocol v13 numbers (verdict thresholds, budgets, alert cap factor, margins): v14 must not move them
V13_NUMBERS = {("easyTest", "ruleRecall"): 0.9, ("rq1", "minDifference"): 0.2, ("rq2", "totalBudget"): 24,
               ("rq2", "sensitivityBudget"): 48, ("recommendation", "minMargin"): 0.05,
               ("recommendation", "maxEvalAlertsFactor"): 2.0, ("recommendation", "minLiveSeeds"): 3,
               ("recommendation", "maxVsReference"): 2.0, ("recommendation", "rowMaxUsPerUnit"): 50.0,
               ("rq5", "ratio"): 0.8}


def _protocol():
    return _paths.load_protocol()


def test_conclusion_roles_are_the_sub_type_counting_cells():
    protocol = _protocol()
    conclusion = {(e["generator"], e["type"]): (e["subType"], e["role"]) for e in protocol["injection"]["cells"]
                  if e["role"] in injection.CONCLUSION_ROLES and not injection.server_rule_entry(e)}
    assert conclusion == COUNTING
    for entry in protocol["injection"]["cells"]:
        if (entry["generator"], entry["type"]) in COUNTING:
            assert entry.get("roleChange", "v14").startswith("v14")  # numalogic gradual drift: main already
        if entry["generator"] == "adbench" or entry.get("subType") == "4-b":
            assert entry["role"] not in injection.CONCLUSION_ROLES, entry["type"]  # reference cells, shown apart
    # 4-c path mismatch: the server path rules' anomaly, never claimed by a value model
    paths = [e for e in protocol["injection"]["cells"] if e.get("subType") == "4-c"]
    assert paths and all(injection.server_rule_entry(e) for e in paths)
    assert protocol["version"] == "model-selection-protocol-v14"


def test_claim_follows_the_new_roles():
    flags = injection.claim_flags
    assert flags(injection.Cell("gutentag", "spike_amplitude", "medium", variant="parameters_only"), None) == (True, "")
    # 1-a Hard = 1.5x: a strength reference point (difficulty.BELOW_TWO_TIMES), recorded and never claimed (v13 rule kept)
    assert flags(injection.Cell("gutentag", "spike_amplitude", "hard", variant="parameters_only"), None) == (
        False, "strength_reference_point")
    assert flags(injection.Cell("gutentag", "sharp_drop_platform", "easy", variant="parameters_only"), None) == (True, "")
    assert flags(injection.Cell("gutentag", "elapsed_spike_amplitude", "hard", variant="parameters_only"), 2.0) == (True, "")
    # D11 stays: a delay cell below 2x never claims
    assert flags(injection.Cell("gutentag", "drift_mean_creep", "hard", variant="parameters_only"), 1.8) == (
        False, "d11_below_2x")
    assert flags(injection.Cell("numalogic", "zero_drop_global", "hard", variant="structure_change"), None)[0] is False
    adbench = injection.Cell("adbench", "adbench_local", "single", "B", "log_space")
    assert flags(adbench, None) == (False, "fixed_value_or_reference")


def test_verdict_numbers_are_unchanged_and_type_lists_name_sub_type_cells():
    rules = _protocol()["rqRules"]
    for (section, key), value in V13_NUMBERS.items():
        assert rules[section][key] == value, (section, key)
    assert rules["recommendation"]["highBaseline"] == {"frames": ["window"], "aboveRecall": 0.95} or \
        rules["recommendation"]["highBaseline"]["aboveRecall"] == 0.95
    assert rules["rq2"]["splits"] == [[25, 75], [50, 50], [75, 25]]
    named = {tuple(p) for pairs in rules["rq1"]["types"].values() for p in pairs}
    named |= {tuple(p) for group in ("rowTypes", "windowTypes") for pairs in rules["rq5"][group].values() for p in pairs}
    assert named <= set(COUNTING)  # RQ lists name only conclusion cells
    assert {tuple(p) for pairs in rules["rq5"]["windowTypes"].values() for p in pairs} == set(COUNTING)
    # RQ1 = the non-structural sub-types (the row frame cannot see the structural ones by construction)
    rq1 = {tuple(p) for pairs in rules["rq1"]["types"].values() for p in pairs}
    assert not any(t in injection.STRUCTURAL_TYPES for _, t in rq1)
    assert {t for _, t in rq1} == {t for (_, t) in COUNTING if t not in injection.STRUCTURAL_TYPES}
    assert set(rules["rq2"]["generators"]) == {g for g, _ in COUNTING}
    assert set(_protocol()["claims"]["structural"]["types"]) == set(injection.STRUCTURAL_TYPES)


def _table(rows):
    return pd.DataFrame(rows)


def test_pair_mask_keeps_sub_types_that_share_a_design_type_apart():
    table = _table([{"generator": "gutentag", "type": "drift_mean_creep", "design_type": "gradual_drift",
                     "cell": "gutentag/drift_mean_creep/hard/parameters_only"},
                    {"generator": "gutentag", "type": "throughput_decline_amplitude", "design_type": "gradual_drift",
                     "cell": "gutentag/throughput_decline_amplitude/hard/parameters_only"},
                    {"generator": "numalogic", "type": "gradual_drift", "design_type": "gradual_drift",
                     "cell": "numalogic/gradual_drift/hard/structure_change"}])
    assert aggregate.pair_mask(table, [["gutentag", "drift_mean_creep"]]).tolist() == [True, False, False]
    assert aggregate.pair_mask(table, [["numalogic", "gradual_drift"]]).tolist() == [False, False, True]
    # the older design-type form still matches every cell of the design type
    assert aggregate.pair_mask(table, [["gutentag", "gradual_drift"]]).tolist() == [True, True, False]
    # no type column: the cell id gives the cell's own type
    assert aggregate.pair_mask(table.drop(columns=["type"]), [["gutentag", "drift_mean_creep"]]).tolist() == \
        [True, False, False]


def test_judged_points_on_the_sub_type_lists():
    rules = _protocol()["rqRules"]
    rows = []
    for generator, kind, variant in (("numalogic", "gradual_drift", "structure_change"),
                                     ("gutentag", "drift_mean_creep", "parameters_only"),
                                     ("gutentag", "throughput_decline_amplitude", "parameters_only"),
                                     ("gutentag", "elapsed_spike_amplitude", "parameters_only")):
        for point, rank in (("hard", 2), ("medium", 3), ("easy", 4)):
            easy = kind in ("gradual_drift", "elapsed_spike_amplitude") or point == "easy"
            rows.append({"cell": f"{generator}/{kind}/{point}/{variant}", "generator": generator, "type": kind,
                         "point": point, "rank": rank, "easy": easy, "conclusion": True})
    points = aggregate.judged_points(pd.DataFrame(rows), rules)
    assert set(points) == set(rules["rq1"]["types"])
    assert points["1-b"]["judgedPoint"] is None and points["3-a"]["judgedPoint"] is None  # every point easy
    aux = points["3-a aux"]
    assert aux["judgedPoint"] == "hard" and aux["judgedCells"] == ["gutentag/drift_mean_creep/hard/parameters_only"]
    # the 3-b cells (same design type gradual_drift) never enter a 3-a line
    assert not any("throughput" in c for entry in points.values() for c in entry["judgedCells"] + entry["easyPoints"])


def test_lowest_type_recall_by_sub_type():
    table = _table([{"cell": "gutentag/zero_drop_platform/hard/parameters_only", "design_type": "zero_drop",
                     "subType": "2-a", "recall_mean": 1.0},
                    {"cell": "gutentag/sharp_drop_platform/hard/parameters_only", "design_type": "zero_drop",
                     "subType": "2-b", "recall_mean": 0.4},
                    {"cell": "x/other/hard", "design_type": "gradual_drift", "subType": None, "recall_mean": 0.9}])
    lowest, per_type = aggregate.lowest_type_recall(table, "subType")
    assert lowest == 0.4 and per_type == {"2-a": 1.0, "2-b": 0.4, "gradual_drift": 0.9}
    lowest, per_type = aggregate.lowest_type_recall(table)  # design type (v13 rule)
    assert np.isclose(lowest, 0.7) and set(per_type) == {"zero_drop", "gradual_drift"}
    assert aggregate.cell_sub_type("gutentag/sharp_drop_platform/hard/parameters_only") == "2-b"


def test_feature_mismatch_sentence_only_with_a_feature_mismatch_rq1_type():
    cells = pd.DataFrame([{"cell": "gutentag/spike_amplitude/hard/parameters_only", "conclusion": True,
                           "causeFit": None, "validity": "checked"}])
    v14 = aggregate.conclusion_sentences(cells, _protocol()["rqRules"])
    assert not any("Feature Mismatch" in s for s in v14)
    assert any("Feature Mismatch" in s for s in aggregate.conclusion_sentences(cells))  # older call: kept


def test_rq1_feature_mismatch_sentence_only_with_a_feature_mismatch_rq1_type():
    from research.evaluation.model_selection.tests.rules_v13 import rq_rules_v13

    empty = pd.DataFrame()
    v14 = aggregate._rq1_with_operational({"types": []}, {}, _protocol()["rqRules"], {}, empty)
    assert "featureMismatchSentence" not in v14
    v13 = aggregate._rq1_with_operational({"types": []}, {}, rq_rules_v13(), {}, empty)
    assert "Feature Mismatch" in v13["featureMismatchSentence"]


def test_count_sub_types_are_judged_by_the_window_frame_only():
    """Coordinator decision 12/13: 1-a / 2-a / 2-b / 3-b (count cells: whole transactions cloned or removed, the row
    frame gets no changed row) are judged by the window frame only; the row frame judges 1-b / 3-a."""
    rules = _protocol()["rqRules"]
    assert aggregate.frame_sub_types(rules, "row") == ["1-b", "3-a"]
    assert set(aggregate.frame_sub_types(rules, "window")) == {sub for sub, _ in COUNTING.values()}
    cells = [f"{g}/{t}/medium/parameters_only" for g, t in COUNTING]
    row = aggregate.frame_cells(cells, rules, "row")
    assert {aggregate.cell_sub_type(c) for c in row} == {"1-b", "3-a"}
    assert aggregate.frame_cells(cells, rules, "window") == cells
    # the row-frame count cells are exactly the structural cells the RQ rules already leave out
    assert {t for (g, t) in COUNTING if f"{g}/{t}/medium/parameters_only" not in row} == \
        {t for (_, t) in COUNTING if t in injection.STRUCTURAL_TYPES}
    # the RQ lists of the row frame name only row sub-types
    rows = {tuple(p) for pairs in list(rules["rq1"]["types"].values()) + list(rules["rq5"]["rowTypes"].values())
            for p in pairs}
    assert {COUNTING[p][0] for p in rows} <= set(aggregate.frame_sub_types(rules, "row"))
    # an older protocol without the rule: every cell for both frames
    from research.evaluation.model_selection.tests.rules_v13 import rq_rules_v13
    older = rq_rules_v13()
    assert aggregate.frame_sub_types(older, "row") is None and aggregate.frame_cells(cells, older, "row") == cells


def test_rq5_row_uses_the_sub_type_window_cells_without_a_row_input():
    """v14 row RQ5 types are window cells (no row input): the row frame's input filter keeps them (the v13 filter kept
    only cells of input B, so the row table came out empty)."""
    from research.evaluation.model_selection import models
    from research.evaluation.model_selection.tests.test_harness import _event, _results

    settings = [models.setting_id(s) for s in models.IF_SETTINGS[:2]]
    configs, records = [], []
    for model, setting_list in (("iforest", settings), ("row_rule", ["default"])):
        for setting, seed in ((s, seed) for s in setting_list for seed in (11, 23, 37)):
            cid = f"{model}-{setting}-{seed}"
            configs.append({"id": cid, "frame": "row", "input": "B", "model": model, "setting": setting, "seed": seed,
                            "baseline": model == "row_rule"})
            for generator, kind, design in (("gutentag", "elapsed_spike_amplitude", "sudden_spike_count_elapsed"),
                                            ("numalogic", "gradual_drift", "gradual_drift"),
                                            ("gutentag", "drift_mean_creep", "gradual_drift")):
                hit = model == "iforest" and setting == settings[1]
                for seg in ("tune", "eval"):
                    records += [{**_event(seg, cid, f"{generator}/{kind}/medium", generator, design, "medium", hit, i),
                                 "type": kind} for i in range(5)]
    results = _results(records, configs)
    cells = sorted({r["cell"] for r in records})
    out = pd.DataFrame(aggregate.rq5_tables(results, _protocol()["rqRules"], cells_in=cells,
                                            frame_rules=_protocol()["rqRules"])["row"])
    iforest = out[out["model"] == "iforest"]
    assert set(iforest["heldOut"]) == {"1-b", "3-a"} and (iforest["verdict"] == "yes").all()
