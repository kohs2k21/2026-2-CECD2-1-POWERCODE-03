"""시계열 틀 학습·검증 평가(`ml:trend-iforest`) — 시험 안에서 만든 작은 합성 자료(키 몇 개 × 몇 시간), DB 없음."""
from __future__ import annotations

import json
import math
import random
import sys
import tempfile
import unittest
import uuid
from contextlib import nullcontext
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import trend_aggregation as ta
import trend_model
from methods import registry
from trainer import runner, trend_training

SOURCE = "11111111-1111-4111-8111-111111111111"
START = datetime(2026, 11, 1, 0, 0, tzinfo=timezone.utc)  # 09:00 KST
KEYS = [("FILE", f"P{index}") for index in range(5)]


def synthetic_rows(start: datetime, minutes: int, *, seed: int, keys=KEYS, gap_minutes=(), burst=None):
    """키마다 분당 평균 4건(Poisson 근사), 처리시간 ~1초, 실패 2%. `burst=(key, from_minute, until_minute)`이면 그 구간
    유입 10배·처리시간 20배. 저장 시각 = END + 5초. `gap_minutes`는 모든 키가 비는 분(수집 공백)."""
    rng = random.Random(seed)
    rows = []
    for minute in range(minutes):
        if minute in gap_minutes:
            continue
        for key in keys:
            busy = burst is not None and key == burst[0] and burst[1] <= minute < burst[2]
            count = sum(rng.random() < 0.4 for _ in range(10)) * (10 if busy else 1)
            for _ in range(count):
                begun = start + timedelta(minutes=minute, seconds=rng.uniform(0, 59))
                finished = begun + timedelta(milliseconds=rng.lognormvariate(math.log(1000), 0.3) * (20 if busy else 1))
                rows.append({"adapter_type": key[0], "process_id": key[1], "status": "F" if rng.random() < 0.02 else "S",
                             "start_time_raw": begun.isoformat(), "end_time_raw": finished.isoformat(),
                             "persisted_at": finished + timedelta(seconds=5), "execution_id": str(uuid.uuid4()), "revision_no": 1})
    return rows


class WindowSpecTests(unittest.TestCase):
    def test_default_and_allowed_values(self):
        fixed = {"aggregationKey": "source_adapter_process", "binMinutes": 1, "allowedLatenessSec": 120,
                 "featureRecipe": "trend-features-v1"}
        self.assertEqual(trend_training.resolve_window_spec(None), {**fixed, "lookbackMinutes": 30})
        for lookback in (15, 30, 60):
            self.assertEqual(trend_training.resolve_window_spec({"lookbackMinutes": lookback, **fixed}),
                             {**fixed, "lookbackMinutes": lookback})

    def test_invalid_values_are_rejected(self):
        for value in ([], "30", {"lookbackMinutes": 20}, {"lookbackMinutes": 30.0}, {"lookbackMinutes": True},
                      {"binMinutes": 5}, {"allowedLatenessSec": 60}, {"aggregationKey": "source_adapter"},
                      {"featureRecipe": "trend-features-v2"}, {"timezone": "UTC"}, {"binMinutes": True}):
            with self.assertRaisesRegex(ValueError, "^invalid_job_input$"):
                trend_training.resolve_window_spec(value)

    def test_trend_request_has_no_feature_set_and_must_be_a_model_version_request(self):
        trend_training.check_trend_request({"modelKey": "trend-iforest"}, True)
        for spec, version in (({"modelKey": "trend-iforest", "featureSetId": SOURCE}, True), ({"modelKey": "trend-iforest"}, False),
                              ({"modelKey": "trend-iforest", "windowSpec": {"lookbackMinutes": 45}}, True)):
            with self.assertRaisesRegex(ValueError, "^invalid_job_input$"):
                trend_training.check_trend_request(spec, version)


class TrendTrainingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        sparse = [{"adapter_type": "DB", "process_id": "RARE", "status": "S", "start_time_raw": (START + timedelta(minutes=m)).isoformat(),
                   "end_time_raw": (START + timedelta(minutes=m, seconds=1)).isoformat(),
                   "persisted_at": START + timedelta(minutes=m, seconds=6)} for m in range(0, 1200, 60)]
        cls.train_rows = synthetic_rows(START, 1200, seed=7, gap_minutes=(330, 331, 332, 333, 334)) + sparse
        cls.aggregation, cls.coverage, cls.selection = trend_training.prepare_split(cls.train_rows, SOURCE)
        cls.directory = tempfile.TemporaryDirectory()
        cls.result = trend_model.train_trend_iforest(cls.aggregation, cls.coverage, cls.directory.name, lookback_minutes=15,
                                                     parameters=None, source_id=SOURCE)
        cls.reference = {"modelPath": cls.result["modelPath"], "fitPath": cls.result["fitPath"]}

    @classmethod
    def tearDownClass(cls):
        trend_model._load.cache_clear()
        cls.directory.cleanup()

    def test_selection_and_proxy_coverage(self):
        self.assertEqual(self.selection["policyVersion"], "trend-window-ticks-v1")
        self.assertEqual(self.selection["populationCount"], len(self.train_rows))
        self.assertEqual(self.selection["excludedCount"], 0)
        base = ta.bin_of(START)
        # 공백 앞 칸의 완료가 첫 공백 칸으로 넘어올 수 있어 가운데 칸만 본다.
        self.assertTrue({base + 331, base + 332, base + 333} <= set(self.coverage.unknown), "전체 공백 칸은 미확인")
        self.assertFalse(self.coverage.covers(base + 320, base + 335))
        self.assertTrue(self.coverage.covers(base + 340, base + 355))

    def test_artifacts_match_the_contract(self):
        fit = trend_model.read_fit(self.result["fitPath"])
        self.assertEqual(set(fit), set(trend_model.FIT_KEYS))
        self.assertEqual((fit["formatVersion"], fit["frame"], fit["methodId"], fit["sourceId"]),
                         ("trend-iforest-v1", "trend", "ml:trend-iforest", SOURCE))
        self.assertEqual((fit["lookbackMinutes"], fit["binMinutes"], fit["allowedLatenessSec"], fit["minTraffic"]), (15, 1, 120, 5))
        self.assertEqual((fit["aggregationRuleVersion"], fit["featureRecipe"]), ("trend-aggregation-v1", "trend-features-v1"))
        self.assertEqual((fit["timezone"], fit["timezoneAssumed"]), ("Asia/Seoul", True))
        self.assertEqual(fit["featureNames"], list(ta.FEATURE_NAMES))
        threshold = fit["threshold"]
        self.assertEqual((threshold["direction"], threshold["quantile"]), ("higher_is_anomaly", 0.999))
        self.assertTrue(math.isfinite(float(threshold["value"])))
        self.assertGreaterEqual(threshold["referenceCount"], trend_model.MIN_CALIBRATION_TICKS)
        self.assertEqual(self.result["thresholdSpec"], threshold)
        table = fit["keyReference"]
        self.assertEqual(set(table), {ta.key_id(*key) for key in KEYS} | {ta.key_id("DB", "RARE")})
        busy = table[ta.key_id("FILE", "P0")]
        self.assertEqual((len(busy["median"]), len(busy["mad"])), (6, 6))
        self.assertGreater(busy["expectedCountW"], 30)
        rare = table[ta.key_id("DB", "RARE")]
        self.assertEqual((rare["median"], rare["mad"], rare["expectedCountW"]), (None, None, None), "활동 칸 60 미만")
        summary = self.result["summary"]
        self.assertGreaterEqual(summary["fitTicks"], trend_model.MIN_FIT_TICKS)
        self.assertEqual(summary["keysWithReference"], 5)
        self.assertGreater(summary["notReady"]["insufficient_history"], 0, "기준값 없는 키는 insufficient_history")
        # fit.json은 피클 없는 JSON이다.
        json.loads(Path(self.result["fitPath"]).read_text(encoding="utf-8"))

    def test_loaded_model_scores_normalized_vectors(self):
        fit = trend_model.prepare_trend_iforest(self.reference)
        quiet = [0.0] * 6
        extreme = [10.0, 10.0, 10.0, 10.0, 10.0, 10.0]
        scores = trend_model.score_trend_iforest(self.reference, [quiet, extreme])
        self.assertGreater(scores[1], scores[0], "점수는 클수록 이상")
        self.assertGreaterEqual(scores[1], float(fit["threshold"]["value"]))
        with self.assertRaisesRegex(ValueError, "feature_schema_mismatch"):
            trend_model.score_trend_iforest(self.reference, [[0.0] * 5])
        self.assertEqual(trend_model.score_trend_iforest(self.reference, []), [])

    def test_a_fit_file_from_another_training_is_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            fit = json.loads(Path(self.result["fitPath"]).read_text(encoding="utf-8"))
            other = Path(directory) / "fit.json"
            other.write_text(json.dumps({**fit, "pairId": uuid.uuid4().hex}), encoding="utf-8")
            with self.assertRaisesRegex(trend_model.TrendArtifactInvalid, "^model_feature_schema_mismatch$"):
                trend_model.prepare_trend_iforest({"modelPath": self.result["modelPath"], "fitPath": str(other)})
            broken = Path(directory) / "broken.json"
            broken.write_text("{", encoding="utf-8")
            with self.assertRaisesRegex(trend_model.TrendArtifactInvalid, "^invalid_model_artifact$"):
                trend_model.prepare_trend_iforest({"modelPath": self.result["modelPath"], "fitPath": str(broken)})
            with self.assertRaisesRegex(trend_model.TrendArtifactInvalid, "^model_artifact_unavailable$"):
                trend_model.score_trend_iforest({"modelPath": self.result["modelPath"], "fitPath": str(Path(directory) / "none.json")}, [[0.0] * 6])

    def test_validation_evaluation_counts_key_ticks_and_finds_the_burst(self):
        start = START + timedelta(minutes=1200)
        rows = synthetic_rows(start, 240, seed=11, burst=(KEYS[2], 120, 140))
        rows += [{"adapter_type": "SERVICE", "process_id": "NEW", "status": "S", "start_time_raw": (start + timedelta(minutes=m)).isoformat(),
                  "end_time_raw": (start + timedelta(minutes=m, seconds=1)).isoformat(),
                  "persisted_at": start + timedelta(minutes=m, seconds=6)} for m in range(10, 240, 5)]
        aggregation, coverage, _ = trend_training.prepare_split(rows, SOURCE)
        fit = trend_model.prepare_trend_iforest(self.reference)
        measured = trend_training.evaluate_split(aggregation, coverage, fit, self.reference)
        summary, metrics = measured["summary"], measured["metrics"]
        self.assertEqual(summary["applicability"], "valid")
        self.assertGreater(summary["scoredCount"], 0)
        self.assertEqual(summary["unavailableCount"], 0)
        self.assertEqual(summary["populationCount"], summary["scoredCount"] + sum(metrics["notReady"].values()))
        self.assertGreater(metrics["notReady"]["coverage_unknown"], 0, "평가 분할 처음 W분은 이력이 앞 분할에 걸침")
        self.assertGreater(metrics["notReady"]["new_key"], 0)
        self.assertGreater(metrics["notReady"]["insufficient_history"], 0, "기준값 없는 키(RARE)")
        self.assertEqual(metrics["insufficientHistoryDetail"]["reference"], metrics["notReady"]["insufficient_history"],
                         "표 키의 이력 시작 = 검증 분할 첫 시각이라 window는 coverage_unknown이 먼저 잡는다")
        self.assertGreaterEqual(metrics["intervalCount"], 1)
        self.assertGreater(metrics["anomalyTicks"], 0)
        self.assertEqual(metrics["metricVersion"], "trend-eval-v1")
        self.assertEqual(measured["reasons"], ["labels_unavailable"])

    def test_too_few_ticks_fail_with_the_contract_code(self):
        rows = synthetic_rows(START, 120, seed=3)
        aggregation, coverage, _ = trend_training.prepare_split(rows, SOURCE)
        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaises(trend_model.TrendTrainingError) as caught:
                trend_model.train_trend_iforest(aggregation, coverage, directory, lookback_minutes=15, parameters=None, source_id=SOURCE)
        self.assertEqual(str(caught.exception), "insufficient_trend_training_ticks")
        self.assertLess(caught.exception.summary["fitTicks"], trend_model.MIN_FIT_TICKS)
        self.assertEqual(runner._terminal_error_code(caught.exception), "insufficient_trend_training_ticks")


class RecordingConnection:
    """execute 문장·인자만 기록하는 가짜 연결(DB 없음)."""

    def __init__(self):
        self.statements = []

    def cursor(self):
        return self

    def transaction(self):
        return nullcontext()

    def commit(self):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False

    def execute(self, query, args=None):
        self.statements.append((" ".join(query.split()), args))

    def fetchone(self):
        return None


class ExecuteTrainTests(unittest.TestCase):
    def test_version_row_has_no_feature_set_and_records_the_trend_frame(self):
        rows = TrendTrainingTests.train_rows if hasattr(TrendTrainingTests, "train_rows") else synthetic_rows(START, 1200, seed=7)
        method = registry.ML_METHODS_BY_ID["ml:trend-iforest"]
        finished = []
        snapshot = type("Snapshot", (), {"id": uuid.uuid4(), "counts": {"train": len(rows), "validation": 0, "test": 0}})()
        job = {"id": uuid.uuid4(), "actor": "admin", "input": {}}
        spec = {"sourceId": SOURCE, "from": "2026-11-01T00:00:00.000Z", "until": "2026-11-02T00:00:00.000Z",
                "modelKey": "trend-iforest", "windowSpec": {"lookbackMinutes": 15}}
        conn = RecordingConnection()
        with tempfile.TemporaryDirectory() as root, \
                patch.object(trend_training, "trend_rows", return_value=rows), \
                patch.object(trend_training, "lock_training_ownership", return_value=True), \
                patch.object(runner, "_finish", lambda *args, **kwargs: finished.append(args)):
            result = trend_training.execute_train(
                conn, job, spec=spec, snapshot=snapshot, method=method, parameters=registry.trend_iforest_parameters(None),
                exclusion=None, operational=None, artifact_root=Path(root), message=None, attempt_id=uuid.uuid4(),
                attempt_token=uuid.uuid4(), started=0.0, queue_wait=None)
            stored = sorted(path.suffix for path in Path(root).rglob("*") if path.is_file())
        self.assertEqual(stored, [".joblib", ".json"])
        artifacts = [args for query, args in conn.statements if query.startswith("INSERT INTO ml_artifacts")]
        self.assertEqual([(args[1], args[6]) for args in artifacts], [("fit", None), ("model", None)], "피처셋 NULL")
        self.assertEqual(json.loads(artifacts[0][12])["loader"], "json")
        version = next(args for query, args in conn.statements if query.startswith("INSERT INTO ml_config_versions"))
        config_spec = json.loads(version[2])
        self.assertEqual((config_spec["schemaVersion"], config_spec["featureSetId"], config_spec["methods"][0]["featureSetId"]), (3, None, None))
        self.assertEqual(config_spec["methods"][0]["methodId"], "ml:trend-iforest")
        query, model = next((q, a) for q, a in conn.statements if q.startswith("INSERT INTO ml_config_models"))
        self.assertIn("VALUES (%s, %s, NULL,", query)
        self.assertEqual(model[1], "trend-iforest")
        self.assertEqual(json.loads(model[4]), {"name": "sklearn-iforest-trend", "formatVersion": "trend-iforest-v1"})
        settings = json.loads(model[5])
        self.assertEqual((settings["frame"], settings["windowSpec"]["lookbackMinutes"], settings["featureRecipe"],
                          settings["aggregationRuleVersion"]), ("trend", 15, "trend-features-v1", "trend-aggregation-v1"))
        self.assertEqual(settings["featureNames"], list(ta.FEATURE_NAMES))
        self.assertEqual(json.loads(model[6])["direction"], "higher_is_anomaly")
        self.assertEqual(len(finished), 1)
        completed = finished[0][5]
        self.assertEqual((completed["frame"], completed["featureSetId"], completed["window"]["lookbackMinutes"]), ("trend", None, 15))
        self.assertTrue(result["_finalized"])


class RunnerDispatchTests(unittest.TestCase):
    """`runner._execute`가 시계열 학습을 피처셋 경로 전에 `trend_training.execute_train`으로 보낸다(DB 없음)."""

    class Conn(RecordingConnection):
        def fetchone(self):
            return None

    def run_train(self, spec):
        calls = []
        snapshot = type("Snapshot", (), {"id": uuid.uuid4(), "counts": {"train": 1}})()
        job = {"id": uuid.uuid4(), "kind": "train", "input": spec, "actor": "admin"}
        with patch.object(runner, "queue_wait_ms", return_value=None), \
                patch.object(runner, "read_operational_state", return_value=None), \
                patch.object(runner, "build_snapshot", return_value=snapshot), \
                patch.object(runner, "lock_training_ownership", return_value=True), \
                patch.object(trend_training, "execute_train", lambda *args, **kwargs: calls.append(kwargs) or {"_finalized": True}):
            result = runner._execute(self.Conn(), job, uuid.uuid4(), Path("."), None, uuid.uuid4())
        return result, calls

    def test_trend_training_takes_the_trend_branch(self):
        spec = {"sourceId": SOURCE, "from": "2026-11-01T00:00:00.000Z", "until": "2026-11-02T00:00:00.000Z",
                "modelKey": "trend-iforest", "windowSpec": {"lookbackMinutes": 60}}
        result, calls = self.run_train(spec)
        self.assertTrue(result["_finalized"])
        self.assertEqual(len(calls), 1)
        self.assertEqual((calls[0]["method"].method_id, calls[0]["parameters"]["thresholdPolicy"]),
                         ("ml:trend-iforest", "trend-calibration-q999-v1"))

    def test_trend_version_evaluation_takes_the_key_tick_path(self):
        class Conn(RecordingConnection):
            def fetchone(self):
                return (["trend-iforest"],)
        calls = []
        job = {"id": uuid.uuid4(), "kind": "evaluate", "input": {"sourceId": SOURCE, "configVersionId": str(uuid.uuid4()),
                                                                  "snapshotId": str(uuid.uuid4()), "purpose": "validation"}}
        with patch.object(runner, "queue_wait_ms", return_value=None), \
                patch.object(trend_training, "execute_evaluate", lambda *args: calls.append(args) or {"_finalized": True}):
            self.assertTrue(runner._evaluate(Conn(), job, Path("."), None, uuid.uuid4(), uuid.uuid4())["_finalized"])
            job["input"]["syntheticEvaluation"] = {}
            with self.assertRaisesRegex(ValueError, "^synthetic_frame_unsupported:trend$"):
                runner._evaluate(Conn(), job, Path("."), None, uuid.uuid4(), uuid.uuid4())
        self.assertEqual(len(calls), 1)

    def test_malformed_trend_or_row_requests_stop_before_the_snapshot(self):
        base = {"sourceId": SOURCE, "from": "2026-11-01T00:00:00.000Z", "until": "2026-11-02T00:00:00.000Z"}
        for spec in ({**base, "modelKey": "trend-iforest", "featureSetId": SOURCE},
                     {**base, "modelKey": "trend-iforest", "windowSpec": {"lookbackMinutes": 20}},
                     {**base, "modelKey": "iforest", "featureSetId": SOURCE, "windowSpec": {"lookbackMinutes": 30}}):
            with self.assertRaisesRegex(ValueError, "^invalid_job_input$"):
                self.run_train(spec)


if __name__ == "__main__":
    unittest.main()
