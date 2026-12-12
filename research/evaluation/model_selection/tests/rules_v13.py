"""rqRules with the v13 type lists (Numalogic / ADBench design types) for the tests of the RQ mechanisms written on
v13-style hand-made events. Protocol v14 (user 12/12) moved the conclusion cells to the verified sub-type counting
cells and changed only these lists (rq1.types, rq2.generators, rq5 rowTypes / windowTypes, recommendation.typeKey,
conclusionCells.frameSubTypes);
every number of rqRules is the same (test_subtype_conclusion checks it), so the mechanisms are tested unchanged."""
from __future__ import annotations

import copy

from research.evaluation.model_selection import _paths

V13_RQ1_TYPES = {"sudden_spike_count_elapsed": [["numalogic", "sudden_spike_count_elapsed"]],
                 "gradual_drift": [["numalogic", "gradual_drift"]],
                 "feature_mismatch": [["numalogic", "feature_mismatch_window"]]}
V13_RQ5_ROW = {"sudden_spike": [["adbench", "sudden_spike_count_elapsed"]], "gradual_drift": [["adbench", "gradual_drift"]],
               "feature_mismatch": [["adbench", "feature_mismatch"]]}
V13_RQ5_WINDOW = {"spike": [["numalogic", "sudden_spike_count"], ["numalogic", "sudden_spike_count_elapsed"]],
                  "zero_drop": [["numalogic", "zero_drop"]], "gradual_drift": [["numalogic", "gradual_drift"]],
                  "feature_mismatch": [["numalogic", "feature_mismatch_window"]]}


def rq_rules_v13() -> dict:
    rules = copy.deepcopy(_paths.load_protocol()["rqRules"])
    rules["rq1"]["types"] = copy.deepcopy(V13_RQ1_TYPES)
    rules["rq2"]["generators"] = ["numalogic"]
    rules["rq5"]["rowTypes"] = copy.deepcopy(V13_RQ5_ROW)
    rules["rq5"]["windowTypes"] = copy.deepcopy(V13_RQ5_WINDOW)
    rules["recommendation"].pop("typeKey", None)
    rules["conclusionCells"].pop("frameSubTypes", None)  # v14 per-frame sub-types (coordinator 12/13)
    return rules
