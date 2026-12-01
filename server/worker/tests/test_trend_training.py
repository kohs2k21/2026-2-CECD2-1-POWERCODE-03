"""시계열 틀 학습·검증 평가(`ml:trend-iforest`) — 시험 안에서 만든 작은 합성 자료(키 몇 개 × 몇 시간), DB 없음.

학습·평가는 스냅샷 멤버 전부를 한 번 모은 시계열을 원천 시각 tick 순 70/15/15로 나눈다(model-version.md "시계열 모델" 절)."""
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


def sparse_rows(start: datetime, adapter: str, process: str, minutes: range):
    return [{"adapter_type": adapter, "process_id": process, "status": "S", "start_time_raw": (start + timedelta(minutes=m)).isoformat(),
             "end_time_raw": (start + timedelta(minutes=m, seconds=1)).isoformat(),
             "persisted_at": start + timedelta(minutes=m, seconds=6)} for m in minutes]


BURST = (KEYS[2], 960, 980)  # 검증 몫(원천 시각 약 883~1044분) 안의 몰림


def snapshot_rows():
    """스냅샷 멤버 전부(1,200분): 키 5개 + 기준값 없는 희소 키(RARE) + 검증 몫부터 나오는 새 키(NEW, 900분부터 5분마다)."""
    return (synthetic_rows(START, 1200, seed=7, gap_minutes=(330, 331, 332, 333, 334), burst=BURST)
            + sparse_rows(START, "DB", "RARE", range(0, 1200, 60)) + sparse_rows(START, "SERVICE", "NEW", range(900, 1200, 5)))


class SourceTimeSplitTests(unittest.TestCase):
    def test_boundaries_are_tick_times_shared_by_every_key(self):
        ticks = sorted(tick for tick in range(100) for _ in range(2))  # 키 2개 × tick 100개
        split = trend_model.source_time_split(ticks)
        self.assertEqual(split["policy"], "trend-source-time-70-15-15-v1")
        self.assertEqual(trend_model.split_bounds(split), (70, 85))
        self.assertEqual(split["trainUntil"], "1970-01-01T01:10:00+00:00")
        self.assertEqual([trend_model.split_part(tick, (70, 85)) for tick in (69, 70, 84, 85)], ["train", "validation", "validation", "test"])
        self.assertEqual(trend_model.part_range(split, "validation"), (70, 85))
        self.assertEqual(trend_model.part_range(split, "test"), (85, None))
        with self.assertRaisesRegex(ValueError, "^invalid_split_part$"):
            trend_model.part_range(split, "all")
        for broken in (None, {}, {**split, "policy": "execution-block-v1"}, {**split, "trainUntil": "2026-11-01T00:00:30+00:00"},
                       {**split, "trainUntil": "2026-11-01T00:00:00"},
                       {**split, "trainUntil": split["validationUntil"], "validationUntil": split["trainUntil"]},
                       {**split, "extra": 1}):
            with self.assertRaisesRegex(ValueError, "^invalid_source_time_split$"):
                trend_model.split_bounds(broken)

    def test_adaptive_threshold_quantile(self):
        self.assertEqual(trend_model.THRESHOLD_POLICY, "trend-calibration-adaptive-v1")
        self.assertEqual(registry.TREND_IFOREST_THRESHOLD_POLICY, trend_model.THRESHOLD_POLICY)
        self.assertAlmostEqual(trend_model.threshold_quantile(500), 0.99)
        self.assertAlmostEqual(trend_model.threshold_quantile(1000), 0.995)
        self.assertAlmostEqual(trend_model.threshold_quantile(5000), 0.999)
        self.assertEqual(trend_model.threshold_quantile(100000), 0.999, "상한 0.999")
        self.assertEqual(trend_model.threshold_quantile(120), 0.99, "하한 0.99")
        for count in (500, 1000, 5000, 20000):
            # 판정선 위에 남는 보정 tick 기대 수 (1 − q) × n ≥ 5(상한에 걸리면 그보다 많다)
            self.assertGreaterEqual((1 - trend_model.threshold_quantile(count)) * count, 5 - 1e-9)
        for count in (0, -1, True, 1.5):
            with self.assertRaisesRegex(ValueError, "^invalid_calibration_count$"):
                trend_model.threshold_quantile(count)

    def test_minimums(self):
        self.assertEqual((trend_model.MIN_FIT_TICKS, trend_model.MIN_CALIBRATION_TICKS), (1000, 500))
        self.assertGreater(trend_model.MIN_FIT_TICKS, registry.TREND_IFOREST_DEFAULTS["max_samples"], "fit은 max_samples 512보다 넉넉히")
        self.assertAlmostEqual((1 - trend_model.threshold_quantile(trend_model.MIN_CALIBRATION_TICKS)) * trend_model.MIN_CALIBRATION_TICKS, 5)


class TrendTrainingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.train_rows = snapshot_rows()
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
        self.assertEqual(threshold["direction"], "higher_is_anomaly")
        self.assertGreaterEqual(threshold["referenceCount"], trend_model.MIN_CALIBRATION_TICKS)
        self.assertEqual(threshold["referenceCount"], self.result["summary"]["calibrationTicks"])
        self.assertEqual(threshold["quantile"], trend_model.threshold_quantile(threshold["referenceCount"]))
        self.assertTrue(0.99 <= threshold["quantile"] < 0.999, threshold)
        self.assertTrue(math.isfinite(float(threshold["value"])))
        split = fit["sourceTimeSplit"]
        self.assertEqual(split, self.result["sourceTimeSplit"])
        self.assertEqual(split["policy"], "trend-source-time-70-15-15-v1")
        self.assertEqual(self.result["thresholdSpec"], threshold)
        table = fit["keyReference"]
        self.assertEqual(set(table), {ta.key_id(*key) for key in KEYS} | {ta.key_id("DB", "RARE")}, "검증 몫부터 나온 NEW는 표에 없음")
        busy = table[ta.key_id("FILE", "P0")]
        self.assertEqual((len(busy["median"]), len(busy["mad"])), (6, 6))
        self.assertGreater(busy["expectedCountW"], 30)
        rare = table[ta.key_id("DB", "RARE")]
        self.assertEqual((rare["median"], rare["mad"], rare["expectedCountW"]), (None, None, None), "활동 칸 60 미만")
        summary = self.result["summary"]
        self.assertGreaterEqual(summary["fitTicks"], trend_model.MIN_FIT_TICKS)
        self.assertEqual((summary["keysWithReference"], summary["keyCount"]), (5, 6))
        self.assertGreater(summary["notReady"]["insufficient_history"], 0, "기준값 없는 키는 insufficient_history")
        parts = summary["partTicks"]
        self.assertEqual(sum(parts.values()), summary["candidateTicks"])
        self.assertAlmostEqual(parts["train"] / summary["candidateTicks"], 0.70, delta=0.01)
        self.assertAlmostEqual(parts["validation"] / summary["candidateTicks"], 0.15, delta=0.01)
        # 몰림(960~980분)과 NEW 첫 활동(900분)이 검증 몫에 있어야 아래 평가 시험이 뜻이 있다
        bounds = trend_model.split_bounds(summary["sourceTimeSplit"])
        base = ta.bin_of(START)
        self.assertTrue(bounds[0] < base + 900 and base + BURST[2] + 15 < bounds[1], (bounds, base))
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
            # 12/01 이전 형식(`sourceTimeSplit` 없음)·경계가 잘못된 fit.json은 판독 거절
            for name, document in (("old.json", {key: value for key, value in fit.items() if key != "sourceTimeSplit"}),
                                   ("bad-split.json", {**fit, "sourceTimeSplit": {**fit["sourceTimeSplit"], "policy": "other"}})):
                stale = Path(directory) / name
                stale.write_text(json.dumps(document), encoding="utf-8")
                with self.assertRaisesRegex(trend_model.TrendArtifactInvalid, "^invalid_model_artifact$"):
                    trend_model.read_fit(stale)
            broken = Path(directory) / "broken.json"
            broken.write_text("{", encoding="utf-8")
            with self.assertRaisesRegex(trend_model.TrendArtifactInvalid, "^invalid_model_artifact$"):
                trend_model.prepare_trend_iforest({"modelPath": self.result["modelPath"], "fitPath": str(broken)})
            with self.assertRaisesRegex(trend_model.TrendArtifactInvalid, "^model_artifact_unavailable$"):
                trend_model.score_trend_iforest({"modelPath": self.result["modelPath"], "fitPath": str(Path(directory) / "none.json")}, [[0.0] * 6])

    def test_validation_evaluation_counts_key_ticks_and_finds_the_burst(self):
        fit = trend_model.prepare_trend_iforest(self.reference)
        measured = trend_training.evaluate_split(self.aggregation, self.coverage, fit, self.reference, purpose="validation")
        summary, metrics = measured["summary"], measured["metrics"]
        self.assertEqual(summary["applicability"], "valid")
        self.assertGreater(summary["scoredCount"], 0)
        self.assertEqual(summary["unavailableCount"], 0)
        self.assertEqual(summary["populationCount"], summary["scoredCount"] + sum(metrics["notReady"].values()))
        self.assertGreater(metrics["notReady"]["new_key"], 0)
        self.assertGreater(metrics["notReady"]["insufficient_history"], 0, "기준값 없는 키(RARE)")
        self.assertEqual(metrics["insufficientHistoryDetail"], {"window": 0, "reference": metrics["notReady"]["insufficient_history"]},
                         "창은 몫 경계 앞 칸을 본다(이력 시작 = 모은 시계열 첫 활동 칸)")
        self.assertGreaterEqual(metrics["intervalCount"], 1)
        self.assertGreater(metrics["anomalyTicks"], 0)
        burst_key = ta.key_id(*BURST[0])
        base = ta.bin_of(START)
        anomalies = {tick for tick, status in measured["statuses"][burst_key] if status == ta.TICK_ANOMALY}
        self.assertTrue(any(base + BURST[1] < tick <= base + BURST[2] + 15 for tick in anomalies), "몰림 구간을 찾는다")
        self.assertEqual(metrics["metricVersion"], "trend-eval-v1")
        self.assertEqual(metrics["sourceTimeSplit"], fit["sourceTimeSplit"])
        self.assertEqual(metrics["tickRange"]["part"], "validation")
        self.assertEqual(measured["reasons"], ["labels_unavailable"])

    def test_evaluation_reproduces_the_training_part_tick_sets(self):
        """평가는 학습과 같은 경계(fit.json)로 몫을 다시 고른다: 학습 후보 중 검증·시험 몫 tick = 평가가 만든 tick 중 학습 후보 조건을 채우는 것."""
        fit = trend_model.prepare_trend_iforest(self.reference)
        lookback = fit["lookbackMinutes"]
        bounds = trend_model.split_bounds(fit["sourceTimeSplit"])
        every = {key: ta.KeySeries(counts) for key, counts in self.aggregation.bins.items() if any(c.active for c in counts.values())}
        firsts = {ta.key_id(key[1], key[2]): series.first_active for key, series in every.items()}
        candidates = trend_model.candidate_ticks(every, self.coverage, lookback)
        for part in ("validation", "test"):
            expected = {(ta.key_id(key[1], key[2]), tick) for tick, key in candidates if trend_model.split_part(tick, bounds) == part}
            self.assertEqual(len(expected), self.result["summary"]["partTicks"][part])
            measured = trend_training.evaluate_split(self.aggregation, self.coverage, fit, self.reference, purpose=part)
            made = {(key, tick) for key, rows in measured["statuses"].items() for tick, _ in rows}
            self.assertTrue(made and all(trend_model.split_part(tick, bounds) == part for _, tick in made), part)
            self.assertEqual(len(made), measured["summary"]["populationCount"])
            seen = {(key, tick) for key, tick in made
                    if key in firsts and tick - lookback >= firsts[key] and self.coverage.covers(tick - lookback, tick)}
            self.assertEqual(seen, expected, part)
        with self.assertRaisesRegex(ValueError, "^invalid_job_input$"):
            trend_training.evaluate_split(self.aggregation, self.coverage, fit, self.reference, purpose="train")

    def test_persisted_order_does_not_change_the_split(self):
        """재생 자료처럼 저장 시각·입력 순서가 원천 시각과 무관해도 tick 분할·기준값·판정선이 같다."""
        rng = random.Random(5)
        shuffled = [dict(row) for row in self.train_rows]
        replay = START + timedelta(days=30)
        for row in shuffled:
            row["persisted_at"] = replay + timedelta(seconds=rng.uniform(0, 3600))
        rng.shuffle(shuffled)
        aggregation, coverage, _ = trend_training.prepare_split(shuffled, SOURCE)
        with tempfile.TemporaryDirectory() as directory:
            result = trend_model.train_trend_iforest(aggregation, coverage, directory, lookback_minutes=15, parameters=None, source_id=SOURCE)
        self.assertEqual(result["sourceTimeSplit"], self.result["sourceTimeSplit"])
        self.assertEqual(result["summary"], self.result["summary"])
        self.assertEqual(result["keyReference"], self.result["keyReference"])
        self.assertEqual(result["thresholdSpec"], self.result["thresholdSpec"])

    def test_execute_evaluate_reads_every_member_and_records_the_split(self):
        fit = trend_model.prepare_trend_iforest(self.reference)
        expected = trend_training.evaluate_split(self.aggregation, self.coverage, fit, self.reference, purpose="validation")["summary"]
        finished = []
        calls = []
        job = {"id": uuid.uuid4(), "kind": "evaluate", "input": {"sourceId": SOURCE, "configVersionId": str(uuid.uuid4()),
                                                                  "snapshotId": str(uuid.uuid4()), "purpose": "validation"}}
        conn = RecordingConnection()
        with patch.object(trend_training, "model_reference", return_value=(self.reference, self.result["thresholdSpec"])), \
                patch.object(trend_training, "trend_rows", lambda *args: calls.append(args) or self.train_rows), \
                patch.object(trend_training, "lock_training_ownership", return_value=True), \
                patch.object(runner, "queue_wait_ms", return_value=None), \
                patch.object(runner, "_finish", lambda *args, **kwargs: finished.append(args)):
            trend_training.execute_evaluate(conn, job, Path("."), None, uuid.uuid4(), uuid.uuid4())
        self.assertEqual(len(calls[0]), 2, "분할 인자 없이 스냅샷 멤버 전부")
        inserted = next(args for query, args in conn.statements if query.startswith("INSERT INTO run_evaluations"))
        spec = json.loads(inserted[7])
        self.assertEqual((inserted[4], spec["purpose"], spec["sourceTimeSplit"]), ("validation", "validation", fit["sourceTimeSplit"]))
        self.assertEqual((inserted[9], inserted[10], inserted[11]),
                         (expected["populationCount"], expected["scoredCount"], expected["unavailableCount"]))
        self.assertEqual(finished[0][5]["populationCount"], expected["populationCount"])

    def test_too_few_ticks_fail_with_the_contract_code(self):
        rows = synthetic_rows(START, 120, seed=3)
        aggregation, coverage, _ = trend_training.prepare_split(rows, SOURCE)
        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaises(trend_model.TrendTrainingError) as caught:
                trend_model.train_trend_iforest(aggregation, coverage, directory, lookback_minutes=15, parameters=None, source_id=SOURCE)
        self.assertEqual(str(caught.exception), "insufficient_trend_training_ticks")
        self.assertLess(caught.exception.summary["fitTicks"], trend_model.MIN_FIT_TICKS)
        self.assertEqual(caught.exception.summary["sourceTimeSplit"]["policy"], "trend-source-time-70-15-15-v1")
        self.assertEqual(sum(caught.exception.summary["partTicks"].values()), caught.exception.summary["candidateTicks"])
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
        rows = TrendTrainingTests.train_rows if hasattr(TrendTrainingTests, "train_rows") else snapshot_rows()
        method = registry.ML_METHODS_BY_ID["ml:trend-iforest"]
        finished = []
        counts = {"train": len(rows) - 2 * (len(rows) // 7), "validation": len(rows) // 7, "test": len(rows) // 7}
        snapshot = type("Snapshot", (), {"id": uuid.uuid4(), "counts": counts})()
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
        self.assertEqual((settings["split"], settings["splitVersion"], settings["thresholdPolicy"]),
                         ("all", "execution-block-v1", "trend-calibration-adaptive-v1"))
        self.assertEqual(settings["sourceTimeSplit"]["policy"], "trend-source-time-70-15-15-v1")
        self.assertEqual(set(settings["tickCounts"]), {"candidate", "train", "validation", "test", "fit", "calibration", "notReady"})
        self.assertEqual(settings["trainingSelection"]["populationCount"], len(rows), "스냅샷 멤버 전부")
        threshold = json.loads(model[6])
        self.assertEqual(threshold["direction"], "higher_is_anomaly")
        self.assertEqual(threshold["quantile"], trend_model.threshold_quantile(threshold["referenceCount"]))
        self.assertEqual(len(finished), 1)
        completed = finished[0][5]
        self.assertEqual((completed["frame"], completed["featureSetId"], completed["window"]["lookbackMinutes"]), ("trend", None, 15))
        self.assertEqual(completed["splitCounts"], counts, "스냅샷 분할 수는 추적용으로 그대로")
        self.assertEqual(completed["sourceTimeSplit"], settings["sourceTimeSplit"])
        self.assertEqual(completed["trendTicks"], settings["tickCounts"])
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
                         ("ml:trend-iforest", "trend-calibration-adaptive-v1"))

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
