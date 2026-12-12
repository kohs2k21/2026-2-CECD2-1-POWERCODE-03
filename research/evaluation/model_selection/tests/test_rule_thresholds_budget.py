"""Stricter rule-recommendation numbers (rule_thresholds) and window models at the same alert count (budget_compare):
analysis tables next to the protocol values (invented data only)."""
from __future__ import annotations

import json
from decimal import Decimal

import numpy as np
import pandas as pd
import pytest

from research.evaluation.model_selection import _paths, budget_compare, dataset, fixed_rules, injection, models, \
    rule_thresholds, run_eval
from research.evaluation.model_selection.tests.fixtures import process_frame

SPLIT = {"train": ["2000-01-03"], "tune": ["2000-01-04"], "eval": ["2000-01-05"]}
CELLS = [injection.Cell("local_benchmark", "time_burst", "medium")]


@pytest.fixture(scope="module")
def base():
    frame = process_frame(minutes=3 * 1440, per_minute=1, extras=False, start="2000-01-03 00:00:00", seed=4)
    return dataset.load(None, SPLIT, "fx", frame=frame)


@pytest.fixture(scope="module")
def batches(base, tmp_path_factory):
    protocol = _paths.load_protocol()
    cache = tmp_path_factory.mktemp("cache")
    return run_eval.ensure_injections(base, protocol, "fx", [11], None, CELLS, ("A", "B"), cache, log=lambda *a: None)[11]


def test_quantile_is_the_server_p95_at_095_and_variants_only_change_the_number(base, batches):
    import rule_v3_capture as capture

    rng = np.random.default_rng(1)
    values = [Decimal(str(round(v, 3))) for v in rng.gamma(2.0, 50.0, 997)]
    assert rule_thresholds.quantile(values, "0.95") == capture.p95(values)
    keys = base.target_keys("eval")
    fitted = rule_thresholds.fit_variants(base.segment_rows("train"), keys)
    p95 = fixed_rules.fit_p95(base.segment_rows("train"), keys)
    assert fitted["p95"].rules == p95.rules and fitted["p95"].reasons == p95.reasons
    for name in rule_thresholds.VARIANTS:
        assert set(fitted[name].rules) == set(p95.rules)  # same keys get a rule; only the number differs
    order = ("p95", "p99", "p99.5", "p99.9", "max*1", "max*1.2", "max*1.5", "max*2", "max*3")
    for key in p95.rules:
        numbers = [float(fitted[name].rules[key]["threshold"]) for name in order]
        assert numbers == sorted(numbers)
    rows = base.segment_rows("eval")
    rows = rows[base.target_row_mask("eval", rows)]
    hits = pd.DataFrame({name: fixed_rules.p95_hits(rows, fitted[name]) for name in order})
    assert list(hits.sum()) == sorted(hits.sum(), reverse=True)
    alerts = rule_thresholds.clean_alerts(base, "eval", rows, hits["p95"].to_numpy())
    assert alerts["alertRows"] == int(hits["p95"].sum()) and alerts["episodes"] <= alerts["alertRows"]
    # the p95 variant detects exactly what the fixed-rule baseline detects on the same batches
    events, info = rule_thresholds.score_batches(batches["eval"], rows, hits, {n: fitted[n] for n in order},
                                                 base.lookback)
    assert info["batches"] > 0 and info["batchesWithoutRowRecord"] == 0
    clean_rows, clean_hits = fixed_rules.clean_hits(base, "eval", set(), p95)
    fixed, _ = fixed_rules.score_batches(batches["eval"], clean_rows, clean_hits, set(), p95, base.lookback)
    assert len(events) == len(fixed) > 0
    assert np.array_equal(events["detected_p95"].to_numpy(), fixed["detected_p95Rule"].to_numpy())
    counts = rule_thresholds.cell_counts(events, order)
    entry = counts[CELLS[0].id]
    assert entry["p95"]["detectedAll"] >= entry["max*3"]["detectedAll"]
    assert json.dumps(rule_thresholds.threshold_ratios(fitted))  # numbers only
    with pytest.raises(ValueError):
        rule_thresholds.statistic("q99")


def test_budget_compare_reproduces_the_window_main_threshold_and_matches_alerts(base, batches, tmp_path):
    protocol = _paths.load_protocol()
    adapter = models.REGISTRY["robust_z"]
    setting = adapter.settings[0]
    config = run_eval.Config("window", "fx", "window", "W", "robust_z", models.setting_id(setting), 11)
    folder = tmp_path / "runs" / "window" / "fx"
    source = run_eval.UnitSource(base)
    run_eval.write_unit_ids(source, "window", ("A", "B"), folder / "_units")
    run_eval.run_config(config, adapter, setting, source, batches, protocol, folder, threads=1, prov={})
    summary = budget_compare.run(tmp_path / "runs", "fx", tmp_path / "out")
    assert summary["configs"] == 1 and not summary["failed"]
    assert summary["reproducesMain"] == {"true": 1, "false": 0}  # tune way at 24 = guardRefit24 of the saved result
    alerts = pd.read_csv(tmp_path / "out" / "alerts_fx.csv")
    evaluation = alerts[alerts["way"] == "eval"]
    fits = evaluation["stoppedBy"] != "share"
    assert (evaluation.loc[fits, "evalEpisodes"] <= evaluation.loc[fits, "budget"]
            * evaluation.loc[fits, "evalScoredDays"] + 1e-9).all()
    cells = pd.read_csv(tmp_path / "out" / "cells_fx.csv")
    assert set(cells["budget"]) == set(budget_compare.BUDGETS) and (cells["detectedClaim"] <= cells["claimEvents"]).all()
    table = budget_compare.recall_table(cells, {"robust_z": config.setting}, {CELLS[0].id: "x"}, [CELLS[0].id],
                                        events="all")
    assert set(table["budget"]) == set(budget_compare.BUDGETS) and table["lowest"].between(0, 1).all()
    assert len(budget_compare.alert_table(alerts, {"robust_z": config.setting})) == 2 * len(budget_compare.BUDGETS)


def test_rule_threshold_batches_without_a_row_record_are_counted(base):
    class NoRecord:  # a batch whose cache kept no changed-row record
        events = pd.DataFrame({"event_id": ["e1"], "adapter": ["A"], "process": ["P"], "start_bin": [0], "end_bin": [1]})
        cell = CELLS[0].id

        def changed_rows(self):
            return None

    rows = base.segment_rows("eval")
    rows = rows[base.target_row_mask("eval", rows)]
    fitted = rule_thresholds.fit_variants(base.segment_rows("train"), base.target_keys("eval"), ("p95", "p99"))
    hits = pd.DataFrame({name: np.zeros(len(rows), dtype=bool) for name in fitted})
    events, info = rule_thresholds.score_batches([NoRecord(), NoRecord()], rows, hits, fitted, base.lookback)
    assert not len(events) and info == {"batches": 0, "batchesWithoutRowRecord": 2}
