"""Protocol side effect (report value), extra observed G6 cases and summary.csv — invented data only."""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from research.evaluation.model_selection import protocol_effect as pe
from research.evaluation.model_selection import realize, validity
from research.evaluation.model_selection.external import rq34
from research.evaluation.model_selection.tests.fixtures import process_frame


@pytest.fixture(scope="module")
def world():
    rows = realize.prepare_rows(process_frame(minutes=40, extras=False))
    clean = pe.segment_clean(rows)
    interfaces = {tx: "IF1" for tx in clean["tx"]}
    rules = pe.mine_rules(pe.tx_rows(rows), interfaces)
    return rows, clean, pe.transaction_index(clean), rules


def _changed(rows, uid, *, start=None, end=None, batch="b1"):
    row = rows[rows["uid"] == uid].iloc[0]
    return pd.DataFrame({"uid": [uid], "startTime": [start if start is not None else row["startTime"]],
                         "endTime": [end if end is not None else row["endTime"]], "transactionId": [row["transactionId"]],
                         "clone_of": pd.array([pd.NA], dtype="Int64"), "batch": [batch]})


def _no_removed():
    return pd.DataFrame(columns=["uid", "batch"])


def _effect(world, changed, removed):
    rows, clean, index, rules = world
    return pe.cell_effect(changed, removed, clean, index, rules, max_units=50)


def test_rules_mined_from_training(world):
    info = world[3].info
    assert info["precedesRules"] == 1 and info["requiredStepRules"] == 2 and info["protocolInterfaces"] == 1


def test_time_shift_that_breaks_order_is_counted_as_time_only(world):
    rows = world[0]
    first = rows[(rows["transactionId"] == "T5") & (rows["process"] == "P_A")].iloc[0]
    second = rows[(rows["transactionId"] == "T5") & (rows["process"] == "P_B")].iloc[0]
    # the predecessor now ends after its successor started (the FM main cell moves END only)
    late_end = second["startTime"] + pd.Timedelta(milliseconds=500)
    out = _effect(world, _changed(rows, int(first["uid"]), end=late_end), _no_removed())
    slot = out["bySource"]["changed"]
    assert slot["units"] == 1 and slot["new"]["startBeforePredecessorEnd"] == 1
    assert slot["new"]["precedes"] == slot["new"]["requiredStep"] == slot["new"]["protocolPath"] == 0
    assert out["newViolationShare"] == 1.0 and out["newServerViolationShare"] == 0.0


def test_time_shift_that_keeps_order_adds_nothing(world):
    rows = world[0]
    second = rows[(rows["transactionId"] == "T5") & (rows["process"] == "P_B")].iloc[0]
    out = _effect(world, _changed(rows, int(second["uid"]), end=second["endTime"] + pd.Timedelta(seconds=3)), _no_removed())
    assert out["unitsWithNewViolation"] == 0 and out["newViolationShare"] == 0.0


def test_removed_predecessor_breaks_precedes_and_required_step(world):
    rows = world[0]
    first = rows[(rows["transactionId"] == "T7") & (rows["process"] == "P_A")].iloc[0]
    out = _effect(world, rows.iloc[0:0].assign(batch=[]), pd.DataFrame({"uid": [int(first["uid"])], "batch": ["b1"]}))
    slot = out["bySource"]["removed"]
    assert slot["units"] == 1 and slot["new"]["precedes"] == 1 and slot["new"]["requiredStep"] == 1
    assert slot["new"]["protocolRouteNotBuilt"] == 1  # the chain no longer starts at a start step


def test_clone_is_a_new_one_row_transaction(world):
    rows = world[0]
    second = rows[(rows["transactionId"] == "T9") & (rows["process"] == "P_B")].iloc[0]
    clone = pd.DataFrame({"uid": [-1], "startTime": [second["startTime"]], "endTime": [second["endTime"]],
                          "transactionId": ["clone:e1:1"], "clone_of": pd.array([int(second["uid"])], dtype="Int64"),
                          "batch": ["b1"]})
    out = _effect(world, clone, _no_removed())
    slot = out["bySource"]["clone"]
    assert slot["units"] == 1 and slot["before"]["precedes"] == 0 and slot["new"]["precedes"] == 1


def test_sample_cap_recorded(world):
    rows, clean, index, rules = world
    removed = pd.DataFrame({"uid": rows[rows["process"] == "P_A"]["uid"].to_numpy()[:30], "batch": "b1"})
    out = pe.cell_effect(rows.iloc[0:0].assign(batch=[]), removed, clean, index, rules, max_units=10)
    assert out["unitsTouched"] == 30 and out["unitsJudged"] == 10 and out["sampled"] is True


def test_without_interfaces_only_precedes_and_time(world):
    rules = pe.mine_rules(pe.tx_rows(world[0]), None)
    assert rules.info["requiredStepRules"] == 0 and rules.info["protocolInterfaces"] == 0
    assert rules.info["precedesRules"] == 1


# ---------------------------------------------------------------- extra observed cases (G6, report only)

def test_case_info_marks_split_and_refuses_evaluation_days():
    split = {"train": ["2000-01-01", "2000-01-02"], "tune": ["2000-01-03"], "eval": ["2000-01-04"]}
    info = rq34.case_info(split, "2000-01-02", ["2000-01-01"], label="step", cause="not a fault", shape="level_shift",
                          compare_type=None)
    assert info["inSplit"] == "train" and info["caseDayIn"] == "train" and info["compareType"] is None
    assert rq34.case_info(split, "2000-01-03", ["2000-01-01"], label="b", cause=None, shape="spike",
                          compare_type="sudden_spike")["inSplit"] == "train+tune"
    with pytest.raises(ValueError, match="evaluation_day"):
        rq34.case_info(split, "2000-01-04", ["2000-01-01"], label="x", cause=None, shape="spike", compare_type=None)
    with pytest.raises(ValueError, match="evaluation_day"):
        rq34.case_info(split, "2000-01-02", ["2000-01-04"], label="x", cause=None, shape="spike", compare_type=None)


def test_customer_burst_baseline_window_gives_the_after_over_before_multiple():
    frame = process_frame(minutes=1440, per_minute=1, extras=False, start="2000-01-03 00:00:00")
    later = process_frame(minutes=1440, per_minute=2, extras=False, start="2000-01-04 00:00:00", seed=1)
    later["transactionId"] = "L" + later["transactionId"].astype(str)
    both = pd.concat([frame, later], ignore_index=True)
    for column in ("adapterType", "processId", "dependProcessId", "processHubId", "channelId", "status"):
        both[column] = both[column].astype("category")
    sample = rq34.customer_burst_sample(both, ["2000-01-03"], "2000-01-04", "01:00-23:00", 1.5,
                                        normal_window="01:00-23:00")
    assert sample["info"]["keysKept"] == 2
    assert np.median(sample["anomaly"]) == pytest.approx(2.0, rel=0.05)


def _cell(user_type="sudden_spike"):
    data = validity.CellData(cell=None, entry={"userType": user_type}, events=pd.DataFrame(), rows_changed=pd.DataFrame(),
                             removed=np.zeros(0, np.int64), bins=pd.DataFrame(), window=pd.DataFrame(), rows={})
    return data


def test_extra_case_without_type_is_not_compared():
    case = {"label": "step", "cause": "not a fault", "inSplit": "train", "shape": "level_shift", "compareType": None}
    out = validity.extra_case_result(_cell(), None, case, {}, "sudden_spike")
    assert out["comparedWith"] is None and out["text"] == validity.NOT_COMPARED_SHAPE
    other = validity.extra_case_result(_cell(), None, {**case, "compareType": "zero_drop"}, {}, "sudden_spike")
    assert other["comparedWith"] is None and "another user type" in other["text"]


# ---------------------------------------------------------------- summary.csv

def test_summary_columns_and_check_text(tmp_path):
    from research.evaluation.model_selection import _paths

    rules = _paths.load_protocol()["validity"]
    checks = {"G1": {"pass": True, "missingCellFields": [], "missingCardFields": []},
              "G2": {"pass": True, "impossibleTotal": 0, "discardShare": 0.0},
              "G3": {"pass": True, "events": 40, "nothingInjected": 0},
              "G5": {"pass": None, "singleValueAuc": 0.9, "drops": []},
              "G7": {"pass": True, "realizedOverTargetMedian": 0.93, "shareAtLeast": 1.0},
              "G6": {"observation": False, "text": "no customer case (관측 근거 없음)",
                     "extraCases": [{"label": "step", "text": validity.NOT_COMPARED_SHAPE}]}}
    result = {"thresholds": rules, "cells": {"c1": {
        "status": "pass_no_observation", "blockingFailed": [], "role": "main", "userType": "sudden_spike",
        "generator": "numalogic", "type": "sudden_spike_count", "point": "x2", "causeFit": "ok", "checks": checks,
        "protocolSideEffect": {"unitsJudged": 5, "newViolationShare": 0.2, "newServerViolationShare": 0.0,
                               "bySource": {"changed": {"new": {"startBeforePredecessorEnd": 1}}}}}},
        "strengthCurve": [], "causeCards": []}
    rows = validity.summary_rows(result)
    assert list(rows[0]) == list(validity.SUMMARY_COLUMNS) == rules["summaryColumns"]["columns"]
    row = rows[0]
    assert row["status"] == "통과(관측 근거 없음)"
    assert row["G7"].startswith("실현 배수 중앙 0.93") and row["G7"].endswith("/ 통과") and "0.75~1.25" in row["G7"]
    assert row["G5"].endswith("해당 없음") and row["FM"] == ""
    assert "step" in row["G6_extraCases"] and "startBeforePredecessorEnd 1" in row["protocolSideEffect"]


def test_case_on_a_day_the_split_leaves_out_is_marked_outside():
    split = {"train": ["2000-01-01"], "tune": ["2000-01-03"], "eval": ["2000-01-04"], "excluded": ["2000-01-02"]}
    info = rq34.case_info(split, "2000-01-02", ["2000-01-01"], label="burst", cause=None, shape="spike",
                          compare_type="sudden_spike")
    assert info["caseDayIn"] == "outside" and info["inSplit"] == "outside+train"


def test_transaction_over_the_server_process_limit_is_cut_and_counted(world):
    rows, _, _, rules = world
    one = rows[rows["transactionId"] == "T3"]
    big = pd.concat([one] * (pe.PROCESS_LIMIT // 2 + 1), ignore_index=True)
    big["uid"] = np.arange(len(big)) + 10_000
    table = pe.segment_clean(big)
    flags = pe.server_flags(table, "IF1", rules)
    assert len(big) > pe.PROCESS_LIMIT and flags["protocolRouteNotBuilt"]  # held like the server (graph_truncated)
    removed = pd.DataFrame({"uid": [10_000], "batch": ["b1"]})
    out = pe.cell_effect(rows.iloc[0:0].assign(batch=[]), removed, table, pe.transaction_index(table), rules,
                         max_units=5)
    assert out["truncatedUnits"] == 1 and out["processLimit"] == pe.PROCESS_LIMIT
