"""Fixed-rule baselines, transaction-failure exclusion, midnight values, conclusion cells and external reuse
(invented data only)."""
from __future__ import annotations

import json

import numpy as np
import pandas as pd
import pytest

from research.evaluation.model_selection import _paths, aggregate, data, dataset, fixed_rules, injection, metrics, models, run_eval, validity
from research.evaluation.model_selection.external import common, rq34
from research.evaluation.model_selection.tests.fixtures import process_frame
from research.evaluation.model_selection.tests.rules_v13 import rq_rules_v13
from research.evaluation.model_selection.tests.test_external import _write_external

SPLIT = {"train": ["2000-01-03"], "tune": ["2000-01-04"], "eval": ["2000-01-05"]}
CODE = "QZ71"  # an invented failure code: it must never appear in any output


@pytest.fixture(scope="module")
def frame():
    return process_frame(minutes=3 * 1440, per_minute=1, extras=False, start="2000-01-03 00:00:00", seed=8)


# ---------------------------------------------------------------- hard rules

def _rule_rows() -> pd.DataFrame:
    rows = process_frame(minutes=3, per_minute=2, extras=True)
    rows = rows.astype({"status": "object"})
    extra = rows.iloc[[0]].copy()
    extra["status"], extra["errorCount"], extra["totalCount"] = "S", 2.0, 15.0  # success with error, sum off
    rows = pd.concat([rows, extra], ignore_index=True)
    rows["adapter"], rows["process"] = rows["adapterType"].astype("object"), rows["processId"].astype("object")
    return rows


def test_hard_rules_are_decided_by_the_server_functions(monkeypatch):
    rows = _rule_rows()
    calls = {}

    def spy(name):
        original = getattr(fixed_rules.hr, name)

        def wrapped(*args, **kwargs):
            calls[name] = calls.get(name, 0) + 1
            return original(*args, **kwargs)
        return wrapped

    for name in ("evaluate_process_status", "evaluate_negative_duration", "evaluate_success_with_error",
                 "evaluate_count_conservation"):
        monkeypatch.setattr(fixed_rules.hr, name, spy(name))
    cached = fixed_rules.row_rule_hits(rows)
    assert all(calls.get(n, 0) > 0 for n in ("evaluate_process_status", "evaluate_negative_duration",
                                             "evaluate_success_with_error", "evaluate_count_conservation"))
    per_row = fixed_rules.row_rule_hits(rows, per_row=True)
    pd.testing.assert_frame_equal(cached, per_row)  # the input cache gives the same decisions as one call per row
    status = rows["status"].to_numpy()
    assert cached.loc[status == "F", fixed_rules.hr.PROCESS_STATUS].all()
    assert not cached.loc[status == "N", fixed_rules.hr.PROCESS_STATUS].any()  # N without END: not applicable
    assert cached[fixed_rules.hr.NEGATIVE_DURATION].sum() == 1  # the END-before-START row
    assert cached[fixed_rules.hr.SUCCESS_WITH_ERROR].iloc[-1] and cached[fixed_rules.hr.COUNT_CONSERVATION].iloc[-1]


def _transaction_csv(path):
    rows = [  # TRANSACTION_ID, STATUS, RETRY_COUNT, RESPONSE_CODE
        ("T1", "F", "0", CODE), ("T2", "F", "0", "0000"), ("T3", "S", "0", CODE), ("T4", "F", "1", CODE),
        ("T4", "S", "1", "0000"), ("T5", "S", "0", "0000"), ("T5", "F", "1", f" {CODE} "), ("T6", "F", "0", "")]
    table = pd.DataFrame(rows, columns=["TRANSACTION_ID", "STATUS", "RETRY_COUNT", "RESPONSE_CODE"])
    table["START_TIME"] = "2000-01-04 10:00:00"
    table["RESPONSE_MESSAGE"] = "invented message text"
    for column in data.TRANSACTION_SOURCE_COLUMNS:
        if column not in table:
            table[column] = "1"
    table.to_csv(path, index=False)


def test_transaction_failed_by_the_server_rule_and_codes_never_leave(tmp_path, monkeypatch, capsys):
    path = tmp_path / "TRANSACTION.csv"
    _transaction_csv(path)
    seen = {"picked": 0, "evaluated": 0}
    pick, evaluate = fixed_rules.pick_transaction_row, fixed_rules.hr.evaluate_transaction_failed
    monkeypatch.setattr(fixed_rules, "pick_transaction_row",
                        lambda *a, **k: (seen.__setitem__("picked", seen["picked"] + 1), pick(*a, **k))[1])
    monkeypatch.setattr(fixed_rules.hr, "evaluate_transaction_failed",
                        lambda *a, **k: (seen.__setitem__("evaluated", seen["evaluated"] + 1), evaluate(*a, **k))[1])
    frame = data.read_transaction_rule_input(path)
    assert "RESPONSE_MESSAGE" not in frame.columns
    failed, counts = fixed_rules.transaction_failures(frame)
    # T1: F + failure code; T5: highest retry is F + failure code (trimmed like the server); T4: two executions with
    # the same retry number -> ambiguous (not decided); T2 / T6: success code / no code; T3: STATUS S
    assert failed == {"T1", "T5"} and counts["ambiguous"] == 1 and counts["transactions"] == 6
    assert seen["picked"] == 6 and 0 < seen["evaluated"] <= 6
    rows = process_frame(minutes=2, per_minute=1, extras=False).astype({"status": "object"})
    rows["transactionId"] = ["T1", "T1", "T2", "T2"][: len(rows)]
    rows["adapter"], rows["process"] = rows["adapterType"].astype("object"), rows["processId"].astype("object")
    hits = fixed_rules.hard_rule_hits(rows, failed)
    assert hits[fixed_rules.hr.TRANSACTION_FAILED].tolist() == [True, True, False, False]
    text = json.dumps({"failed": sorted(failed), "counts": counts, "hits": hits.astype(int).to_dict("list")})
    assert CODE not in text and CODE not in capsys.readouterr().out


# ---------------------------------------------------------------- transaction-failure exclusion

def test_rows_of_failed_transactions_leave_scoring_and_are_counted(frame):
    rows = frame[(frame["day"] == "2000-01-05") & (frame["processId"] == "P_A")]
    tx = str(rows["transactionId"].iloc[len(rows) // 2])
    base = dataset.load(None, SPLIT, "fx", frame=frame, tx_failed={tx})
    plain = dataset.load(None, SPLIT, "fx", frame=frame)
    info = base.info["transactionFailure"]
    assert info["given"] and info["sRows"] == 2  # both rows of the transaction (S): real failures by the rule
    assert info["windowTicks"]["eval"]["ticksExcludedByTransactionOnly"] > 0
    assert base.ticks["eval"]["excluded"].sum() > plain.ticks["eval"]["excluded"].sum()
    source = run_eval.UnitSource(base)
    units = source.row("eval", "A")
    uid = base.frame.loc[base.frame["transactionId"].astype(str) == tx, "uid"]
    assert units.table.set_index("uid").loc[uid, "excluded"].all()
    assert source.row_info("eval", "A")["excludedRowsByTransactionOnly"] >= 2
    assert "tx_failed" not in frame  # the caller's frame is not changed


def test_injected_failure_rows_stay_scored(frame, tmp_path):
    base = dataset.load(None, SPLIT, "fx", frame=frame)
    context = injection.BuildContext(base, _paths.load_protocol(), tmp_path, None, 11, "eval")
    rows = base.segment_rows("eval")
    start = int(rows.loc[rows["process"] == "P_A", "start_bin"].iloc[len(rows) // 4])
    events = pd.DataFrame([{"event_id": "e1", "adapter": "DB.READER", "process": "P_A", "start_bin": start,
                            "end_bin": start + 9}])
    targets = pd.DataFrame({"event_id": "e1", "bin": np.arange(start, start + 10), "arrivals": np.nan,
                            "completions": np.nan, "fail_rate": 1.0, "elapsed_p95": np.nan})
    realized = injection.realize_window_targets(rows, events, targets, seed=11)
    realized.events = injection._event_frame(injection.Cell("numalogic", "feature_mismatch_window", "medium",
                                                            variant="fixed_value"), 0, realized.events)
    patch = injection._patch(context, realized)
    table = patch.rows["A"]
    failed = table[table["injected"].astype(bool) & (table["status"].astype("object") == "F")]
    assert len(failed) and not failed["excluded"].astype(bool).any()  # injected F rows are units, not real failures


# ---------------------------------------------------------------- midnight values

def _units(ticks, scores, injected=False):
    return pd.DataFrame({"adapter": "A", "process": "P", "tick": ticks, "score": np.asarray(scores, dtype="float32"),
                         "injected": injected, "excluded": False})


def test_midnight_refit_uses_tuning_values_only():
    protocol = _paths.load_protocol()
    guard = protocol["injection"]["midnightGuardMinutes"]
    midnight = 1440 * 100 - 9 * 60  # a KST midnight as a UTC epoch minute
    ticks = np.arange(midnight - 300, midnight + 300, dtype=np.int64)
    rng = np.random.default_rng(1)
    tune_scores = rng.random(len(ticks)) * 0.5
    in_guard = run_eval.in_midnight_guard(ticks, guard)
    assert in_guard.sum() == guard
    tune_scores[in_guard] = 5.0  # the daily dip: the highest tuning scores are in the guard
    tune = _units(ticks, tune_scores)
    events = pd.DataFrame({"event_id": ["e1"], "start_bin": [midnight - 20], "end_bin": [midnight - 10]})
    event_ticks = pd.DataFrame({"event_id": "e1", "tick": [midnight - 5, midnight + 3], "score": [0.1, 9.0],
                                "excluded": False})
    thresholds = {name: 4.0 for name in run_eval.threshold_names(protocol)}
    out = {}
    for label, scale in (("low", 0.1), ("high", 50.0)):  # evaluation scores move: nothing fitted may follow them
        evaluation = _units(ticks, rng.random(len(ticks)) * scale)
        out[label] = run_eval.midnight_values(protocol, tune, evaluation, thresholds, events, event_ticks,
                                              tune_days=1, eval_days=1, eval_scored_days=600 / 1440)
    refit = {k: v["guardRefit"]["threshold"] for k, v in out["low"][0]["budgets"].items()}
    assert refit == {k: v["guardRefit"]["threshold"] for k, v in out["high"][0]["budgets"].items()}
    assert all(value < 5.0 for value in refit.values())  # fitted without the guard ticks
    marked = out["low"][1]
    # the only alerting label tick lies in the guard: dropped there (2 and 3), counted by the current thresholds
    assert not marked["detected_guardDrop24"].iloc[0] and not marked["detected_guardRefit24"].iloc[0]


# ---------------------------------------------------------------- conclusion cells and strength points

def _events(cells):
    records = []
    for cell, claim in cells.items():
        records += [{"event_id": f"{cell}-{i}", "cell": cell, "claim": claim, "claim_reason": "" if claim else "x"}
                    for i in range(3)]
    return {"eval": pd.DataFrame(records), "tune": pd.DataFrame(records), "configs": pd.DataFrame()}


def test_conclusion_cells_need_claim_and_both_validity_statuses():
    main_ok, main_failed, aux_no_eval = ("numalogic/gradual_drift/hard", "numalogic/gradual_drift/medium",
                                         "numalogic/feature_mismatch_window/medium")
    reference, fallback, fallback_off = ("numalogic/partial_drop/half", "numalogic/zero_drop/hard",
                                         "numalogic/zero_drop/medium")
    results = _events({main_ok: True, main_failed: True, aux_no_eval: True, reference: False, fallback: False,
                       fallback_off: False})
    tune = {"cells": {main_ok: {"status": "pass", "role": "main"}, main_failed: {"status": "validity_failed", "role": "main"},
                      aux_no_eval: {"status": "pass_no_observation", "role": "aux"},
                      reference: {"status": "reference_cell", "role": "reference"},
                      fallback: {"status": "validity_failed", "role": "fallback", "statusIfUsed": "pass"},
                      fallback_off: {"status": "pass", "role": "fallback", "statusIfUsed": "pass"}},
            "fallbackSwitches": {"zero_drop": {"fallbackCells": [fallback]}}}
    evaluation = {"cells": {main_ok: {"status": "recheck_pass"}, main_failed: {"status": "recheck_pass"},
                            fallback: {"status": "reference_cell", "statusIfUsed": "recheck_pass"},
                            fallback_off: {"statusIfUsed": "recheck_pass"}},
                  # the evaluation file never decides the switch
                  "fallbackSwitches": {"zero_drop": {"fallbackCells": [fallback_off]}}}
    table = aggregate.conclusion_cells(results, tune, evaluation).set_index("cell")
    assert table["conclusion"].to_dict() == {main_ok: True, main_failed: False, aux_no_eval: False, reference: False,
                                            fallback: True, fallback_off: False}
    assert table.loc[aux_no_eval, "why"] == "eval_validity_missing" and table.loc[reference, "group"] == "reference"
    tune["cells"]["numalogic/feature_mismatch_window/hard"] = {"status": "validity_failed", "role": "aux", "events": 0}
    empty = aggregate.conclusion_cells(results, tune, evaluation).set_index("cell")  # no ML events: still listed
    assert empty.loc["numalogic/feature_mismatch_window/hard", "why"] == "no_ml_events"
    del tune["cells"]["numalogic/feature_mismatch_window/hard"]
    claimed = aggregate.with_fallback_claims(results, table.reset_index())
    assert claimed["eval"].loc[claimed["eval"]["cell"] == fallback, "claim"].all()
    with pytest.raises(aggregate.AggregateError):
        aggregate.conclusion_cells(results, None, evaluation)
    unverified = aggregate.conclusion_cells(results, None, None, allow_unverified=True)
    assert (unverified["validity"] == "unverified").all() and unverified["conclusion"].sum() == 3
    assert any("타당성 미확인" in line for line in aggregate.conclusion_sentences(unverified))
    aggregate.check_validity_hash("h1", {"settings": {"protocolSha256": "h1"}}, None)
    with pytest.raises(aggregate.AggregateError):
        aggregate.check_validity_hash("h1", {"settings": {"protocolSha256": "h1"}}, {"settings": {"protocolSha256": "h2"}})


def test_rq1_judges_the_lowest_non_easy_point():
    rules = rq_rules_v13()  # v13 type lists (Numalogic cells); the v14 sub-type lists: test_subtype_conclusion
    rows = []
    for point, rank, easy in (("x1_5", 1, False), ("hard", 2, False), ("medium", 3, False), ("easy", 4, True)):
        rows.append({"cell": f"numalogic/gradual_drift/{point}", "generator": "numalogic", "type": "gradual_drift",
                     "point": point, "rank": rank, "easy": easy, "conclusion": point != "x1_5"})
    rows.append({"cell": "numalogic/sudden_spike_count_elapsed/easy", "generator": "numalogic",
                 "type": "sudden_spike_count_elapsed", "point": "easy", "rank": 4, "easy": True, "conclusion": True})
    points = aggregate.judged_points(pd.DataFrame(rows), rules)
    assert points["gradual_drift"]["judgedPoint"] == "hard"  # x1_5 is a reference point (not a conclusion cell)
    assert [p["point"] for p in points["gradual_drift"]["nonEasyPoints"]] == ["hard", "medium"]
    assert points["sudden_spike_count_elapsed"]["judgedPoint"] is None  # every point is an easy test
    assert points["feature_mismatch"]["judgedPoint"] is None


# ---------------------------------------------------------------- validity carry-overs

def test_gap_columns_go_on_the_log_scale_before_the_kde():
    values = np.array([-1000.0, -1.0, 0.0, 1.0, 1000.0])
    out = validity.signed_log1p(values)
    assert out[2] == 0 and out[0] == -out[4] and np.all(np.diff(out) > 0)  # sign and order kept
    rows = pd.DataFrame({"adapter": "A", "process": "P", "elapsed_ms": [10.0, 20.0]})
    times = pd.DataFrame({"found": [True, True], "gap": [-5.0, 500.0], "tx_rows": [2, 2], "tx_offset": [50.0, 500.0],
                          "pred_elapsed": [1.0, 1.0]})
    reference = {"key": {("A", "P"): {"logMedian": 1.0, "median": 3.0, "offsetMedian": 100.0, "gapRange": None,
                                      "n": 50}}, "adapter": {}}
    pair = ["tx_start_offset_ms", "predecessor_gap_ms"]
    logged = validity._pair_values(rows, times, reference, pair, "signed_log1p")
    np.testing.assert_allclose(logged["tx_start_offset_ms"], np.log1p([50.0, 500.0]) - np.log1p(100.0))
    np.testing.assert_allclose(logged["predecessor_gap_ms"], [-np.log1p(5.0), np.log1p(500.0)])
    assert _paths.load_protocol()["validity"]["FM"]["gapTransform"] == "signed_log1p"


def test_key_reference_mixing_first_and_later_rows_narrows_to_later_rows(frame):
    """A key that is the first row of some transactions and a later row of others: the narrowed reference (later rows
    of transactions of >= 2 rows) keeps only its later rows."""
    mixed = frame.copy()
    later = mixed["processId"].astype("object") == "P_B"
    first = mixed["processId"].astype("object") == "P_A"
    starts = mixed.loc[first].set_index(mixed.loc[first, "transactionId"].astype("object"))["startTime"]
    swap = later & (mixed.index % 4 == 1)  # every other transaction: P_B starts before P_A (offset 0 for P_B)
    moved = mixed.loc[swap, "transactionId"].astype("object").map(starts) - pd.Timedelta(milliseconds=5)
    length = mixed.loc[swap, "endTime"] - mixed.loc[swap, "startTime"]
    mixed.loc[swap, "startTime"] = moved.to_numpy()
    mixed.loc[swap, "endTime"] = (moved + length).to_numpy()
    base = dataset.load(None, SPLIT, "fx", frame=mixed)
    times = base.time_values("eval")
    rows = base.segment_rows("eval")
    own = (rows["process"] == "P_B").to_numpy()
    assert (times.loc[own, "tx_offset"] == 0).any() and (times.loc[own, "tx_offset"] > 0).any()  # mixed key
    every = dataset.reference_for(base.row_reference("eval"), "DB.WRITER", "P_B")
    narrow = dataset.reference_for(base.row_reference("eval", offset_rows=True), "DB.WRITER", "P_B")
    eligible = injection.offset_eligible(rows[own], times)
    assert narrow["n"] == int(eligible.sum()) < every["n"]
    assert narrow["offsetMedian"] > every["offsetMedian"]  # the first-row zeros are no longer in the median


# ---------------------------------------------------------------- external results reused from two folders

def test_external_results_are_read_from_two_folders(tmp_path):
    first, second = tmp_path / "runs_a" / "external", tmp_path / "runs_b" / "external"
    points = [("iforest", "a"), ("ecod", "default")]
    _write_external(first, "flowbench", "row", dict(zip(points, (0.8, 0.4))), group="wf_a")
    _write_external(second, "rcaeval_re2", "row", dict(zip(points, (0.7, 0.3))), group="delay")
    both = [first, second]
    assert len(common.load_results(both, "flowbench", "row")) == 2
    assert len(common.load_results(both, "rcaeval_re2", "row")) == 2
    assert rq34.external_points(both, "rcaeval_re2", "row")["iforest__a"] == 0.7
    report = rq34.rq4_report(None, both, _paths.load_protocol()["rqRules"])
    assert set(report["external"]) >= {"row/flowbench", "row/rcaeval_re2"}


def test_p95_rule_is_the_products_number_judged_by_the_server(frame, monkeypatch):
    import rule_v3_capture as capture

    base = dataset.load(None, SPLIT, "fx", frame=frame)
    calls = {"split": 0, "judge": 0}
    split, judge = capture.split_avoiding_held, fixed_rules.evaluate_soft_rule
    monkeypatch.setattr(capture, "split_avoiding_held",
                        lambda *a, **k: (calls.__setitem__("split", calls["split"] + 1), split(*a, **k))[1])
    monkeypatch.setattr(fixed_rules, "evaluate_soft_rule",
                        lambda *a, **k: (calls.__setitem__("judge", calls["judge"] + 1), judge(*a, **k))[1])
    keys = base.target_keys("eval")
    rules = fixed_rules.fit_p95(base.segment_rows("train"), keys)
    assert calls["split"] == 1 and set(rules.rules) == set(keys)
    rule = rules.rule_for("DB.READER", "P_A")
    assert rule["operator"] == "gt" and rule["scope"] == {"processId": "P_A", "adapterType": "DB.READER"}
    reference = [capture.field_value("elapsed_ms", row) for row in split(
        [(i, {"status": "S", "transaction_id": str(t), "start_time_raw": s.strftime("%Y-%m-%dT%H:%M:%S.%f"),
              "end_time_raw": e.strftime("%Y-%m-%dT%H:%M:%S.%f"), "process_id": p, "adapter_type": a,
              "process_hub_id": "H1"}, "train", None)
         for i, (t, s, e, p, a) in enumerate(zip(*(base.segment_rows("train")[c] for c in (
             "transactionId", "startTime", "endTime", "process", "adapter"))))], None)[0]["reference"]
        if row["process_id"] == "P_A"]
    assert float(rule["threshold"]) == pytest.approx(float(capture.p95(reference)), abs=1)
    rows = base.segment_rows("eval")
    hits = fixed_rules.p95_hits(rows, rules)
    assert calls["judge"] == len(rows) and 0.01 < hits.mean() < 0.2  # about the top 5% of a stable key
    few = fixed_rules.fit_p95(base.segment_rows("train").iloc[:30], keys)
    assert not few.rules and set(few.reasons.values()) <= {"too_few_values", "no_current_values", "constant_reference"}


# ---------------------------------------------------------------- review fixes (B review)

def _fixture3(seed=4):
    frame = process_frame(minutes=3 * 1440, per_minute=1, extras=False, start="2000-01-03 00:00:00", seed=seed)
    return dataset.load(None, SPLIT, "fx", frame=frame)


def test_following_gap_is_counted_per_batch_when_a_uid_is_in_two_batches():
    base = _fixture3()
    rows = base.segment_rows("eval")
    first = rows[rows["process"] == "P_A"].iloc[100:103]  # first rows: their END moves the P_B predecessor gap
    parts = []
    for batch, shift in (("b0", 400_000), ("b1", 900_000)):
        moved = first[["uid", "adapter", "process", "startTime", "endTime"]].copy()
        moved["endTime"] = moved["endTime"] + pd.Timedelta(milliseconds=shift)
        moved["batch"] = batch
        parts.append(moved)
    both = pd.concat(parts, ignore_index=True)  # the same uids in two batches
    total = validity.following_gap_outside(both, base, "eval")
    each = sum(validity.following_gap_outside(p.drop(columns="batch"), base, "eval") for p in parts)
    assert total == each and total > 0


def test_a_failing_report_only_value_does_not_stop_g2(monkeypatch):
    base = _fixture3()
    rows = base.segment_rows("eval").iloc[:2]
    changed = rows[["uid", "adapter", "process", "startTime", "endTime", "elapsed_ms"]].assign(changed="endTime")

    def broken(*args, **kwargs):
        raise ValueError("boom")

    monkeypatch.setattr(validity, "following_gap_outside", broken)
    data = validity.CellData(injection.Cell("custom", "feature_mismatch_elapsed", "medium"), None, pd.DataFrame(),
                             changed, np.zeros(0, np.int64), pd.DataFrame(), pd.DataFrame(), {})
    result = validity.check_g2(data, base, "eval", _paths.load_protocol()["validity"]["G2"])
    assert result["reportOnly"]["followingRowsGapOutsideKeyRange"]["status"] == "계산 실패"
    assert "pass" in result


def test_validity_retry_builds_a_failed_batch_again(tmp_path):
    base = _fixture3()
    protocol = _paths.load_protocol()
    cell = injection.Cell("custom", "feature_mismatch_elapsed", "medium", variant="custom")
    first = injection.BuildContext(base, protocol, tmp_path / "c", None, 11, "eval", inputs=("B",))
    manifest = injection.build(first, [cell], log=lambda *a: None)
    batch = sorted(b for b, e in manifest["batches"].items() if e["status"] == "ok")[0]
    path = tmp_path / "c" / "manifest.json"
    stored = json.loads(path.read_text(encoding="utf-8"))
    stored["batches"][batch].update({"status": "failed", "attempts": 99})  # attempts used up, cell otherwise full
    path.write_text(json.dumps(stored), encoding="utf-8")
    plain = injection.BuildContext(base, protocol, tmp_path / "c", None, 11, "eval", inputs=("B",))
    assert injection.build(plain, [cell], log=lambda *a: None)["batches"][batch]["status"] == "failed"
    retry = injection.BuildContext(base, protocol, tmp_path / "c", None, 11, "eval", inputs=("B",), retry_failed=True)
    assert injection.build(retry, [cell], log=lambda *a: None)["batches"][batch]["status"] == "ok"


def test_midnight_refit_keeps_the_evaluation_episode_count():
    protocol = _paths.load_protocol()
    midnight = 1440 * 100 - 9 * 60
    ticks = np.arange(midnight - 300, midnight + 300, dtype=np.int64)
    rng = np.random.default_rng(3)
    tune = _units(ticks, rng.random(len(ticks)))
    evaluation = _units(ticks, rng.random(len(ticks)) * 3)  # many evaluation alerts, unlike tuning
    thresholds = {name: 0.9 for name in run_eval.threshold_names(protocol)}
    summary, _ = run_eval.midnight_values(protocol, tune, evaluation, thresholds, pd.DataFrame(), pd.DataFrame(),
                                          tune_days=600 / 1440, eval_days=1, eval_scored_days=600 / 1440)
    entry = summary["budgets"]["budget24"]["guardRefit"]
    guard = run_eval.in_midnight_guard(evaluation["tick"], protocol["injection"]["midnightGuardMinutes"])
    expected = metrics.count_non_injected_episodes(evaluation, entry["threshold"], exclude=guard)
    assert entry["episodes"] == expected and "tuneEpisodes" in entry and "noUsableThreshold" in entry


def test_budgets_use_the_tuning_scored_days(tmp_path):
    base = _fixture3()
    protocol = _paths.load_protocol()
    adapter = models.REGISTRY["robust_z"]
    config = run_eval.Config("window", "fx", "window", "W", "robust_z", models.setting_id(adapter.settings[0]), 11)
    result = run_eval.run_config(config, adapter, adapter.settings[0], run_eval.UnitSource(base), {}, protocol,
                                 tmp_path, threads=1, prov={})
    assert result["thresholds"]["budgetDays"] == pytest.approx(base.scored_days("tune"))
    units = run_eval.UnitSource(base).window("tune", False)
    scores = np.load(tmp_path / f"{config.id}.clean_scores.npz")["tune"]
    again = metrics.thresholds_for_budgets(units.table.assign(score=scores), [24], base.scored_days("tune"),
                                           max_alert_share=protocol["scoring"]["budgetRule"]["maxAlertShare"],
                                           gap_minutes=protocol["scoring"]["groupingGapMinutes"])
    assert result["thresholds"]["budgets"]["budget24"]["threshold"] == again[24]["threshold"]
    assert "transactionFailure" in result["dataInfo"]


def test_scored_days_count_wall_clock_minutes_with_an_evaluable_tick():
    base = _fixture3()
    ticks = base.evaluable_ticks("eval")
    assert base.scored_days("eval") == pytest.approx(ticks["tick"].nunique() / 1440)
    assert 0 < base.scored_days("eval") <= base.days("eval")


def test_operational_configuration_scores_adbench_cells_on_recomputed_input_a(tmp_path):
    base = _fixture3()
    protocol = _paths.load_protocol()
    cell = injection.Cell("adbench", "adbench_global_elapsed", "single", "B", "log_space")
    context = injection.BuildContext(base, protocol, tmp_path / "c", None, 11, "eval", inputs=("A", "B"))
    injection.build(context, [cell], log=lambda *a: None)
    batches = injection.load_batches(tmp_path / "c")
    batch = next(b for b in batches if len(b.events))
    assert {"A", "B"} <= set(batch.rows) and batch.rows["A"]["injected"].any()
    iforest = models.REGISTRY["iforest"]
    operational = protocol["rqRules"]["models"]["operational"]["row"]
    setting = next(s for s in iforest.settings if models.setting_id(s) == operational["setting"])
    assert run_eval.is_operational(protocol, iforest, "A", setting)
    assert not run_eval.is_operational(protocol, iforest, "B", setting)
    assert run_eval.scores_cell(batch.events, iforest, "A", operational=True)
    assert not run_eval.scores_cell(batch.events, iforest, "A")  # every other configuration: own input only
    source = run_eval.UnitSource(base)
    config = run_eval.Config("row", "fx", "row", "A", "iforest", operational["setting"], 11)
    result = run_eval.run_config(config, iforest, setting, source, {"eval": batches, "tune": batches}, protocol,
                                 tmp_path / "r", threads=1, prov={})
    assert cell.id in result["eval"] and result["operational"]["isOperational"]
    events = pd.read_parquet(tmp_path / "r" / f"{config.id}.eval_events.parquet")
    assert set(events["recomputed_input"]) == {"A"}


def test_fail_rate_cells_are_placed_only_where_a_failed_row_can_appear():
    base = _fixture3()
    protocol = _paths.load_protocol()
    cell_type = "feature_mismatch_window"
    keys, info = injection.fail_row_keys(base, "eval", protocol, "medium", cell_type=cell_type)
    # fixture: one completion per minute, fail-rate sigma at its floor -> 3 x 0.01 x 1 x 10 minutes < 1 failed row
    # expected over the event: no key qualifies
    assert keys == set() and info["keysQualifying"] == 0 and info["keysWithCompletions"] == 2
    assert info["blockMinutesPerColumn"] == 10
    lowered = json.loads(json.dumps(protocol))
    lowered["injection"]["failRowPlacement"]["minExpectedFailRowsPerEvent"] = 0.1
    keys, _ = injection.fail_row_keys(base, "eval", lowered, "medium", cell_type=cell_type)
    assert keys == {("DB.READER", "P_A"), ("DB.WRITER", "P_B")}
    # narrowing to the ready keys first gives the same answer for those keys
    one, narrowed = injection.fail_row_keys(base, "eval", lowered, "medium", cell_type=cell_type,
                                            keys_in={("DB.READER", "P_A")})
    assert one == {("DB.READER", "P_A")} and narrowed["keysLookedAt"] == 1
    placement = {}
    ready = injection.placeable_ticks(base, "eval")
    kept = injection._ready_for(injection.Cell("numalogic", "feature_mismatch_window", "medium", variant="fixed_value"),
                                ready, base.segment_rows("eval"), base, "eval", protocol, placement)
    assert not len(kept) and placement["numalogic/feature_mismatch_window/medium"]["readyKeysKept"] == 0


def test_p95_fit_on_s_rows_only_equals_the_server_on_every_row(frame):
    """Memory: only S rows are handed to the server split (its own first step keeps S rows); the rules equal the
    server path run on every row, F rows included."""
    import rule_v3_capture as capture
    from methods.registry import SOFT_RULE_FIELDS_BY_ID
    from threshold_values import fixed_threshold

    base = dataset.load(None, SPLIT, "fx", frame=frame)
    train = base.segment_rows("train").astype({"status": "object"}).copy()
    train.loc[train.index[::7], "status"] = "F"  # non-S rows mixed in: the server leaves them out itself
    keys = {("DB.READER", "P_A"), ("DB.WRITER", "P_B")}
    rules = fixed_rules.fit_p95(train, keys)
    assert rules.info["rowsNotS"] == len(train.index[::7]) and "heldWindowExcludedRows" in rules.info
    every = [(i, {"status": st, "transaction_id": str(t), "start_time_raw": s_.strftime("%Y-%m-%dT%H:%M:%S.%f"),
                  "end_time_raw": e.strftime("%Y-%m-%dT%H:%M:%S.%f"), "process_id": p, "adapter_type": a,
                  "process_hub_id": "H1"}, "train", None)
             for i, (st, t, s_, e, p, a) in enumerate(zip(*(train[c] for c in (
                 "status", "transactionId", "startTime", "endTime", "process", "adapter"))))]
    split, _ = capture.split_avoiding_held(every, None)
    field_ = SOFT_RULE_FIELDS_BY_ID["elapsed_ms"]
    assert set(rules.rules) == keys
    for adapter, process in keys:
        values = [capture.field_value("elapsed_ms", r) for r in split["reference"] if r["process_id"] == process]
        expected = json.loads(fixed_threshold(capture.p95([v for v in values if v is not None]), field_.value_type,
                                              field_.display_precision, field_.display_precision_mode))
        assert rules.rule_for(adapter, process)["threshold"] == expected


def test_transaction_file_must_match_the_process_rows():
    with pytest.raises(fixed_rules.TransactionInputError):
        fixed_rules.check_transactions({"transactions": 0}, [], ["T1"])
    with pytest.raises(fixed_rules.TransactionInputError):
        fixed_rules.check_transactions({"transactions": 2}, ["Z1", "Z2"], ["T1", "T2"])
    assert fixed_rules.check_transactions({"transactions": 2}, ["Z1", "T2"], ["T1", "T2"])["sampledIdsInProcess"] == 1


def test_validity_and_ml_must_share_split_and_data():
    results = {"configs": pd.DataFrame([{"id": "c", "splitSha256": "s1", "dataSha256": "d1", "keysLimit": None}])}
    same = {"settings": {"splitSha256": "s1", "dataSha256": "d1"}, "attempt": 1}
    assert aggregate.check_validity_settings(results, same, {**same, "attempt": 1}) == []
    assert aggregate.check_validity_settings(results, same, {**same, "attempt": 2})  # warning only
    with pytest.raises(aggregate.AggregateError):
        aggregate.check_validity_settings(results, {"settings": {"splitSha256": "s2"}}, None)
    with pytest.raises(aggregate.AggregateError):
        aggregate.check_validity_settings(results, None, {"settings": {"dataSha256": "d9"}})


def test_unverified_mode_with_one_validity_file_keeps_its_failures():
    cells = {"numalogic/gradual_drift/medium": True, "numalogic/sudden_spike_count_elapsed/medium": True}
    results = _events(cells)
    tune = {"cells": {"numalogic/gradual_drift/medium": {"status": "validity_failed", "role": "main"},
                      "numalogic/sudden_spike_count_elapsed/medium": {"status": "pass", "role": "main"}}}
    table = aggregate.conclusion_cells(results, tune, None, allow_unverified=True).set_index("cell")
    assert not table.loc["numalogic/gradual_drift/medium", "conclusion"]
    assert table.loc["numalogic/sudden_spike_count_elapsed/medium", "why"] == "validity_unverified"


def test_window_high_baseline_branch_compares_alerts_per_scored_day():
    from research.evaluation.model_selection.tests.test_harness import _event, _results

    rules = _paths.load_protocol()["rqRules"]
    configs, records = [], []
    for model, hit, alerts in (("trend_iforest", True, 10.0), ("window_rule", True, 12.0)):
        for seed in (11, 23, 37):
            cid = f"{model}-s{seed}"
            configs.append({"id": cid, "frame": "window", "input": "W", "model": model,
                            "setting": models.setting_id(models.REGISTRY[model].settings[0]), "seed": seed,
                            "baseline": model == "window_rule", "sensitivity": False,
                            "evalEpisodesPerDay_budget24": 1.0, "evalEpisodesPerScoredDay_budget24": alerts})
            records += [_event(seg, cid, "numalogic/gradual_drift/medium", "numalogic", "gradual_drift", "medium",
                               hit, i) for seg in ("tune", "eval") for i in range(30)]
    results = _results(records, configs)
    for column in ("evalEpisodesPerDay_budget24", "evalEpisodesPerScoredDay_budget24", "sensitivity"):
        results["configs"][column] = [c[column] for c in configs]
    out = aggregate.recommend(results, rules, "window")
    assert out["rule"] == "highBaseline" and out["highBaselineAlertsPerDay"] == 12.0  # the scored-day value
    candidate = next(c for c in out["candidates"] if c["model"] == "trend_iforest")
    assert candidate["beatsBaseline"] and candidate["evalAlertsPerDay"] == 10.0
    assert candidate["evalAlertsPerCalendarDay"] == 1.0


def test_final_report_uses_the_frame_main_thresholds_and_shows_m_operational(tmp_path):
    base = _fixture3()
    protocol = _paths.load_protocol()
    rules = protocol["rqRules"]
    cells = [injection.Cell("adbench", "adbench_global_elapsed", "single", "B", "log_space"),
             injection.Cell("local_benchmark", "time_burst", "medium")]
    by_seed = run_eval.ensure_injections(base, protocol, "fx", [11], None, cells, ("A", "B"), tmp_path / "cache",
                                         log=lambda *a: None)
    source = run_eval.UnitSource(base)
    operational = rules["models"]["operational"]
    runs = tmp_path / "runs"
    for frame, model, kind, setting_id in (("row", "iforest", "A", operational["row"]["setting"]),
                                           ("row", "iforest", "B", operational["row"]["setting"]),
                                           ("row", "row_rule", "B", "default"),
                                           ("window", "trend_iforest", "W", operational["window"]["setting"]),
                                           ("window", "window_rule", "W", "default")):
        adapter = models.REGISTRY[model]
        setting = next(s for s in adapter.settings if models.setting_id(s) == setting_id)
        config = run_eval.Config(frame, "fx", frame, kind, model, setting_id, 11)
        run_eval.run_config(config, adapter, setting, source, by_seed[11], protocol, runs / frame / "fx", threads=1,
                            prov={}, settings={"protocolSha256": "h"})
    # fixed rules on the same batches
    failed = set()
    p95 = fixed_rules.fit_p95(base.segment_rows("train"), base.target_keys("eval"))
    rows, hits = fixed_rules.clean_hits(base, "eval", failed, p95)
    events, _ = fixed_rules.score_batches(by_seed[11]["eval"], rows, hits, failed, p95, base.lookback)
    assert {"detected_hardRules", "detectedByInjectedRow_p95Rule"} <= set(events.columns)
    (runs / "fixed" / "fx").mkdir(parents=True)
    events.to_parquet(runs / "fixed" / "fx" / "s11.eval_events.parquet", index=False)
    (runs / "fixed" / "fx" / "s11.json").write_text(json.dumps(
        {"clean": {"eval": fixed_rules.clean_summary(base, "eval", rows, hits)}}, default=str), encoding="utf-8")
    validity_cells = {c.id: {"status": "pass", "role": (injection.cell_entry(c) or {}).get("role")} for c in cells}
    for segment, status in (("tune", "pass"), ("eval", "recheck_pass")):
        folder = runs / "validity" / "fx" / segment / "s11" / "a1"
        folder.mkdir(parents=True)
        folder.joinpath("validity.json").write_text(json.dumps(
            {"attempt": 1, "settings": {"protocolSha256": "h"},
             "cells": {k: {**v, "status": status} for k, v in validity_cells.items()}}), encoding="utf-8")
    report = aggregate.final_report(runs, "fx")
    sources = report["thresholds"]["sources"]
    assert sources["window"]["sources"] == {"guardRefit": 2} and sources["row"]["sources"] == {"budget": 3}
    table = pd.DataFrame(report["strengthCurve"]).set_index("cell")
    adbench = cells[0].id
    assert table.loc[adbench, "Mop_row_basis"] in ("입력 A로 다시 계산", "값 없음(입력이 다름)")
    assert pd.notna(table.loc[adbench, "Mop_row"]) and table.loc[adbench, "Mop_row_basis"] == "입력 A로 다시 계산"
    for column in ("hardRules_byInjectedRow", "p95Rule_alertsPerScoredDay", "p95Rule_alertsPerCalendarDay"):
        assert column in table
    assert set(report["recommendation"]["operational"]) == {"row", "window"}
    assert "operational" in report["rq2"] and all("operational" in t for t in report["rq1"]["types"])
    assert set(report["rq1"]["evalAlertsPerDay"]) == {"row", "window"}
    results = aggregate.load_plan(runs, "fx")
    aggregate.ensure_main(results, rules)
    window = results["configs"][results["configs"]["frame"] == "window"].iloc[0]
    assert window["threshold_main24"] == window["threshold_guardRefit24"]
    assert window["evalEpisodesPerScoredDay_main24"] == window["evalEpisodesPerScoredDay_guardRefit24"]


def test_budget_follows_the_tuning_scored_days_when_they_differ_from_calendar_days(tmp_path):
    """The tuning day has rows in its first half only: its scored days are about half a calendar day, and the
    threshold budget (allowed grouped alerts) is budget x scored days, not x 1 day."""
    frame = process_frame(minutes=3 * 1440, per_minute=1, extras=False, start="2000-01-03 00:00:00", seed=6)
    tune_day = pd.Timestamp("2000-01-04")
    afternoon = (frame["startTime"] >= tune_day + pd.Timedelta(hours=12)) & (frame["startTime"] < tune_day + pd.Timedelta(days=1))
    base = dataset.load(None, SPLIT, "fx", frame=frame[~afternoon].reset_index(drop=True))
    scored, calendar = base.scored_days("tune"), base.days("tune")
    assert 0.4 < scored < 0.75 * calendar
    protocol = _paths.load_protocol()
    adapter = models.REGISTRY["robust_z"]
    config = run_eval.Config("window", "fx", "window", "W", "robust_z", models.setting_id(adapter.settings[0]), 11)
    result = run_eval.run_config(config, adapter, adapter.settings[0], run_eval.UnitSource(base), {}, protocol,
                                 tmp_path, threads=1, prov={})
    assert result["thresholds"]["budgetDays"] == pytest.approx(scored)
    entry = result["thresholds"]["budgets"]["budget24"]
    assert entry["budget"] == pytest.approx(24 * scored)  # in proportion to the scored days
    units = run_eval.UnitSource(base).window("tune", False)
    scores = np.load(tmp_path / f"{config.id}.clean_scores.npz")["tune"]
    fit = lambda days: metrics.thresholds_for_budgets(
        units.table.assign(score=scores), [24], days, max_alert_share=protocol["scoring"]["budgetRule"]["maxAlertShare"],
        gap_minutes=protocol["scoring"]["groupingGapMinutes"])[24]
    assert entry["threshold"] == fit(scored)["threshold"]
    assert fit(scored)["budget"] < fit(calendar)["budget"]



def _two_frame_results(cells_claim: dict, *, guard_refit: bool = True, scored_alerts: bool = True,
                       operational: bool = False):
    """Invented results: row iforest / row_rule (input B), window trend_iforest / window_rule / robust_z; every
    configuration catches every event; `cells_claim` = {cell: claim}."""
    from research.evaluation.model_selection.tests.test_harness import _event, _results

    specs = [("row", "B", "iforest", None), ("row", "B", "row_rule", None), ("window", "W", "trend_iforest", None),
             ("window", "W", "window_rule", None), ("window", "W", "robust_z", None)]
    if operational:  # the operating configurations M-운영 (rqRules.models.operational)
        op = _paths.load_protocol()["rqRules"]["models"]["operational"]
        specs += [("row", op["row"]["input"], op["row"]["model"], op["row"]["setting"]),
                  ("window", "W", op["window"]["model"], op["window"]["setting"])]
    configs, records = [], []
    for frame, kind, model, setting in specs:
        setting = setting or models.setting_id(models.REGISTRY[model].settings[0])
        cid = f"{frame}-{kind}-{model}-{setting}"
        if cid in {c["id"] for c in configs}:
            continue
        configs.append({"id": cid, "frame": frame, "input": kind, "model": model,
                        "setting": setting, "seed": 11,
                        "baseline": model in ("row_rule", "window_rule", "robust_z"), "sensitivity": False})
        for cell, claim in cells_claim.items():
            parts = cell.split("/")
            records += [{**_event(seg, cid, cell, parts[0], parts[1], parts[2], True, i, claim=claim),
                         **({"detected_guardRefit24": True} if frame == "window" and guard_refit else {})}
                        for seg in ("tune", "eval") for i in range(5)]
    results = _results(records, configs)
    configs_table = results["configs"]
    if guard_refit:
        configs_table.loc[configs_table["frame"] == "window", "threshold_guardRefit24"] = 0.5
    for b in (6, 12, 18, 24, 36, 48):
        configs_table[f"threshold_evalBudget{b}"] = 0.5
    configs_table["evalEpisodesPerDay_budget24"] = 2.0
    configs_table["evalEpisodesPerDay_guardRefit24"] = 2.0
    if scored_alerts:
        configs_table["evalEpisodesPerScoredDay_budget24"] = 3.0
        configs_table["evalEpisodesPerScoredDay_guardRefit24"] = 3.0
    return results


def test_strength_curve_rows_of_reference_points_read_every_event():
    rules = _paths.load_protocol()["rqRules"]
    conclusion, reference = "numalogic/gradual_drift/medium", "numalogic/gradual_drift/x1_5"
    results = _two_frame_results({conclusion: True, reference: False})
    cells = pd.DataFrame([{"cell": c, "group": "g", "conclusion": c == conclusion, "role": "main",
                           "userType": "gradual_drift", "point": c.split("/")[2], "causeFit": "ok"}
                          for c in (conclusion, reference)])
    table = aggregate.strength_table(results, cells, pd.DataFrame(), rules).set_index("cell")
    for column in ("oneLineRule_window", "robustZ_window", "Mrep_window"):
        assert table.loc[reference, column] == 1.0 and table.loc[conclusion, column] == 1.0, column
    assert table.loc[reference, "eventsRead"].startswith("all events")
    # RQ values keep claim events only: the reference point has none
    assert pd.isna(aggregate.family_recall(results, "window", "trend_iforest", None, "W", [reference])[reference])
    # the easy test is one computation over claim events: the conclusion cell is easy (rule catches all), not the
    # reference point (no claim events)
    assert table.loc[conclusion, "easy"] is True and table.loc[reference, "easy"] is None  # empty: not a claim row
    assert {conclusion} == aggregate._easy_set(results, rules)


def test_old_results_stop_the_report_unless_allowed():
    rules = _paths.load_protocol()["rqRules"]
    old = _two_frame_results({"numalogic/gradual_drift/medium": True}, guard_refit=False, scored_alerts=False)
    counts = aggregate.fallback_counts(old, rules)
    assert counts == {"mainThresholdFellBack": 3, "scoredDayAlertsMissing": 5}
    new = _two_frame_results({"numalogic/gradual_drift/medium": True})
    assert aggregate.fallback_counts(new, rules) == {"mainThresholdFellBack": 0, "scoredDayAlertsMissing": 0}


def test_final_report_stops_on_old_results(tmp_path, monkeypatch):
    results = _two_frame_results({"numalogic/gradual_drift/medium": True}, guard_refit=False)
    results["dir"] = tmp_path  # no tick files: the parallel comparison has nothing to read
    monkeypatch.setattr(aggregate, "load_plan", lambda runs, plan: results)
    monkeypatch.setattr(aggregate, "_latest_validity", lambda *a: (None, "missing"))
    with pytest.raises(aggregate.AggregateError, match="old_results_need_fallback"):
        aggregate.final_report(tmp_path, "fx", allow_unverified=True)
    report = aggregate.final_report(tmp_path, "fx", allow_unverified=True, allow_old_results=True)
    assert report["fallbacks"]["mainThresholdFellBack"] == 3 and report["fallbacks"]["allowed"]
    assert aggregate.final_summary(report)["fallbacks"]["mainThresholdFellBack"] == 3


def test_conclusion_cell_values_read_claim_events_only():
    rules = _paths.load_protocol()["rqRules"]
    cell = "numalogic/gradual_drift/medium"
    results = _two_frame_results({cell: True})
    for segment in ("tune", "eval"):  # missed events of the same cell that are not claim events
        extra = results[segment].copy()
        extra["claim"], extra["event_id"] = False, extra["event_id"] + "-x"
        for column in [c for c in extra.columns if c.startswith("detected_")]:
            extra[column] = False
        results[segment] = pd.concat([results[segment], extra], ignore_index=True)
    cells = pd.DataFrame([{"cell": cell, "group": "g", "conclusion": True, "role": "main", "userType": "gradual_drift",
                           "point": "medium", "causeFit": "ok"}])
    table = aggregate.strength_table(results, cells, pd.DataFrame(), rules).set_index("cell")
    assert table.loc[cell, "Mrep_window"] == 1.0 and table.loc[cell, "eventsRead"] == "claim events"


def test_rq2_operational_parallel_uses_the_main_comparison_cells(tmp_path):
    rules = _paths.load_protocol()["rqRules"]
    cells = ["numalogic/gradual_drift/medium", "numalogic/sudden_spike_count_elapsed/medium"]
    results = _two_frame_results({c: True for c in cells}, operational=True)
    results["dir"] = tmp_path
    out = aggregate.rq2(results, rules, judged_cells=cells, easy=set())
    assert out["operationalParallel"] is not None
    assert out["operationalParallel"]["cells"] == out["main"]["cells"] == sorted(cells)
    assert out["operationalParallel"]["pair"]["row"]["model"] == rules["models"]["operational"]["row"]["model"]


def test_placement_takes_a_quiet_keys_sigma_from_its_adapter_as_the_generator_does():
    """A quiet key (few active minutes) takes its fail-rate sigma from its adapter pooled; narrowing to the ready keys
    must not drop the busy key of the same adapter from that pool."""
    rng = np.random.default_rng(4)
    quiet = pd.DataFrame({"adapter": "DB.READER", "process": "P_Q", "bin": np.arange(10), "arrivals": 1.0,
                          "completions": 1.0, "fail_rate": 0.0, "elapsed_p95": 100.0})
    busy = pd.DataFrame({"adapter": "DB.READER", "process": "P_B", "bin": np.arange(1000), "arrivals": 50.0,
                         "completions": 50.0, "fail_rate": rng.uniform(0, 0.4, 1000), "elapsed_p95": 100.0})
    bins = pd.concat([quiet, busy], ignore_index=True)

    class FakeBase:
        pass

    base = FakeBase()
    base.bins = {"train": bins, "tune": bins, "eval": bins}
    protocol = _paths.load_protocol()
    every, _ = injection.fail_row_keys(base, "eval", protocol, "medium", cell_type="feature_mismatch_window")
    narrowed, info = injection.fail_row_keys(base, "eval", protocol, "medium", cell_type="feature_mismatch_window",
                                             keys_in={("DB.READER", "P_Q")})
    assert ("DB.READER", "P_Q") in every and narrowed == {("DB.READER", "P_Q")} and info["keysLookedAt"] == 1
