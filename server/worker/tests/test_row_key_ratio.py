"""행 모델 처리시간 키 기준 비율(`group_ratio`, 상태 v2)과 경보 예산 판정선(`train-alert-budget-v1`).

- 특성 계산: 키 있음·학습에 없던 키(어댑터 중앙값 대체, 근거 표시)·어댑터도 없음·중앙값 0·처리시간 결측·처리 ID 없음
- 상태 v1/v2 검증, Trainer(`feature_fit.transform`)와 Detector(fit 산출물을 읽는 `transform_iforest_features_with_basis`)가 같은 값
- 예산 판정선: 손 계산 사례, 같은 점수 묶음 초과 → `alert_budget_unreachable`(실패 세부: 묶음 초과·1% 상한), p95·p99 기록, 학습→채점 끝까지(DB 없음)
"""
from __future__ import annotations

import copy
import hashlib
import sys
import tempfile
import unittest
import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import model_adapters
import trend_aggregation
from detector import attempt_v04, attribution
from detector.operational_state import ActiveModel
from feature_fit import (BASIS_ADAPTER_FALLBACK, BASIS_KEY, FIT_VERSION, FIT_VERSION_V2, definitions_hash, fit_features,
                         ratio_key, state_hash, transform, transform_with_basis, validate_state)
from feature_runtime import InvalidFeatureDefinition, calculate_features, validate_definitions
from trainer import feature_fields, runner


def elapsed_expression():
    return copy.deepcopy(feature_fields.definitions_for_fields(["elapsed_key_ratio"])[0]["expression"]["value"])


RATIO = {"name": "elapsed_key_ratio", "expression": feature_fields.definitions_for_fields(["elapsed_key_ratio"])[0]["expression"]}
CENTERED = {"name": "total_centered", "expression": {"op": "group_centered", "groupBy": "P.adapter_type",
                                                     "value": {"op": "field", "field": "P.total_count"}}}
TOTAL = {"name": "total_count", "expression": {"op": "field", "field": "P.total_count"}}
START = datetime(2026, 12, 1, tzinfo=timezone.utc)


def raw(adapter, process, elapsed_ms, *, total=10, start=START):
    row = {"total_count": str(total), "status": "S", "start_time_raw": start.isoformat()}
    if elapsed_ms is not None:
        row["end_time_raw"] = (start + timedelta(milliseconds=elapsed_ms)).isoformat()
    if adapter is not None:
        row["adapter_type"] = adapter
    if process is not None:
        row["process_id"] = process
    return row


def train(rows, definitions=(RATIO,)):
    return fit_features(list(definitions), [{"raw": item, "label": None} for item in rows], snapshot_id="fixture")


class DefinitionValidation(unittest.TestCase):
    def test_only_the_fixed_combination_is_accepted(self):
        validate_definitions([RATIO])
        expression = RATIO["expression"]
        broken = [
            {**expression, "groupBy": ["P.process_id", "P.adapter_type"]},
            {**expression, "groupBy": "P.adapter_type"},
            {**expression, "fallbackGroupBy": "P.process_id"},
            {**expression, "minDenominator": "2"},
            {**expression, "minDenominator": 1},
            {**expression, "value": {**CENTERED["expression"]}},
            {**expression, "value": copy.deepcopy(expression)},
        ]
        for item in broken:
            with self.subTest(item=item), self.assertRaisesRegex(InvalidFeatureDefinition, "unsupported_fitted_feature"):
                validate_definitions([{"name": "x_ratio", "expression": item}])
        for item in ({**expression, "unit": "ratio"}, {key: value for key, value in expression.items() if key != "fallbackGroupBy"}):
            with self.assertRaises(InvalidFeatureDefinition):
                validate_definitions([{"name": "x_ratio", "expression": item}])
        # 다른 fit 식 안에 넣을 수 없고, fit 상태 없이 계산하면 거절한다.
        with self.assertRaisesRegex(InvalidFeatureDefinition, "unsupported_fitted_feature"):
            validate_definitions([{"name": "x_nested", "expression": {**CENTERED["expression"], "value": copy.deepcopy(expression)}}])
        with self.assertRaisesRegex(InvalidFeatureDefinition, "preprocessing_state_required"):
            calculate_features([RATIO], raw("A", "P1", 100))


class RatioValues(unittest.TestCase):
    def setUp(self):
        # 키 A|P1 중앙값 200, A|P2 중앙값 0(분모 1), 어댑터 A 전체 중앙값 100(0·0·100·200·300 → 100).
        self.state = train([raw("A", "P1", 100), raw("A", "P1", 200), raw("A", "P1", 300),
                            raw("A", "P2", 0), raw("A", "P2", 0), raw("A", None, 5000)])

    def ratio(self, row):
        values, missing, basis = transform_with_basis([RATIO], row, self.state)
        self.assertEqual(transform([RATIO], row, self.state), (values, missing))
        value = values["elapsed_key_ratio"]
        return (None if value is None else Decimal(value)), missing, basis

    def test_state_v2_shape(self):
        self.assertEqual(self.state["version"], FIT_VERSION_V2)
        item = self.state["features"]["elapsed_key_ratio"]
        self.assertEqual({key: Decimal(value) for key, value in item["groups"].items()}, {'["A","P1"]': 200, '["A","P2"]': 0})
        self.assertEqual(item["referenceCounts"], {'["A","P1"]': 3, '["A","P2"]': 2})
        # 처리 ID가 없는 행은 키 중앙값에는 안 들어가고 어댑터 중앙값에는 들어간다.
        self.assertEqual({key: Decimal(value) for key, value in item["fallbackGroups"].items()}, {"A": 150})
        self.assertEqual(item["fallbackReferenceCounts"], {"A": 6})
        self.assertEqual(item["minDenominator"], "1")
        self.assertEqual(self.state["reference"]["unknownKey"], BASIS_ADAPTER_FALLBACK)

    def test_known_key_unseen_key_and_missing(self):
        self.assertEqual(self.ratio(raw("A", "P1", 500)), (Decimal("2.5"), [], {"elapsed_key_ratio": BASIS_KEY}))
        # 학습에 없던 키 → 어댑터 학습 중앙값(150)으로 나누고 근거를 남긴다.
        self.assertEqual(self.ratio(raw("A", "NEW", 300)), (Decimal(2), [], {"elapsed_key_ratio": BASIS_ADAPTER_FALLBACK}))
        # 중앙값 0 → 분모 1.
        self.assertEqual(self.ratio(raw("A", "P2", 7)), (Decimal(7), [], {"elapsed_key_ratio": BASIS_KEY}))
        # 어댑터도 학습에 없음·처리 시간 결측·처리 ID 없음·어댑터 열 없음 → 값 없음(0이나 1로 채우지 않음).
        for row in (raw("B", "P1", 100), raw("A", "P1", None), raw("A", None, 100), raw(None, "P1", 100),
                    {**raw("A", "P1", 100), "end_time_raw": "not-a-time"}):
            with self.subTest(row=row):
                self.assertEqual(self.ratio(row), (None, ["elapsed_key_ratio"], {}))

    def test_negative_or_zero_median_uses_min_denominator(self):
        state = train([raw("A", "P1", -50), raw("A", "P1", -50)])
        self.assertEqual(Decimal(transform([RATIO], raw("A", "P1", 30), state)[0]["elapsed_key_ratio"]), 30)

    def test_empty_reference_fails(self):
        with self.assertRaisesRegex(ValueError, "fitted_feature_reference_empty"):
            train([raw("A", "P1", None)])
        with self.assertRaisesRegex(ValueError, "fitted_feature_reference_empty"):
            train([raw("A", None, 100)])  # 어댑터 중앙값은 있으나 키가 하나도 없다


class StateVersions(unittest.TestCase):
    def test_sets_without_ratio_keep_v1_bytes(self):
        definitions = [TOTAL, CENTERED]
        state = train([raw("A", "P1", 10, total=4), raw("A", "P1", 10, total=6)], definitions)
        self.assertEqual(state, {"version": FIT_VERSION, "definitionsHash": definitions_hash(definitions),
                                 "features": {"total_centered": {"groups": {"A": "5"}, "referenceCounts": {"A": 2}}},
                                 "reference": {"snapshotId": "fixture", "split": "train", "excludedLabel": "anomaly",
                                               "unknownGroup": "missing"}})
        validate_state(definitions, state)

    def test_version_follows_definitions_and_rejects_cross_use(self):
        ratio_state = train([raw("A", "P1", 100)])
        validate_state([RATIO], ratio_state)
        for state in ({**ratio_state, "version": FIT_VERSION},):
            with self.assertRaisesRegex(ValueError, "preprocessing_definition_mismatch"):
                validate_state([RATIO], state)
        v1 = train([raw("A", "P1", 10)], [CENTERED])
        with self.assertRaisesRegex(ValueError, "preprocessing_definition_mismatch"):
            validate_state([CENTERED], {**v1, "version": FIT_VERSION_V2})
        mixed = [CENTERED, RATIO]
        mixed_state = train([raw("A", "P1", 10)], mixed)
        self.assertEqual(mixed_state["version"], FIT_VERSION_V2)
        self.assertEqual(set(mixed_state["features"]["total_centered"]), {"groups", "referenceCounts"})
        validate_state(mixed, mixed_state)
        for change in ({"minDenominator": "2"}, {"fallbackGroups": {}}, {"fallbackGroups": {"A": "x"}}):
            broken = copy.deepcopy(ratio_state)
            broken["features"]["elapsed_key_ratio"].update(change)
            with self.subTest(change=change), self.assertRaisesRegex(ValueError, "invalid_preprocessing_state"):
                validate_state([RATIO], broken)
        broken = copy.deepcopy(ratio_state)
        del broken["features"]["elapsed_key_ratio"]["fallbackGroups"]
        with self.assertRaisesRegex(ValueError, "invalid_preprocessing_state"):
            validate_state([RATIO], broken)


class TrainerEvaluationExclusion(unittest.TestCase):
    def test_missing_key_column_is_undefined_but_unseen_key_is_not(self):
        context = {"models": [("set",)], "policy": SimpleNamespace(mode="ml_only"), "definitions": [RATIO]}
        undefined = runner._inputs_undefined_check(context)
        self.assertFalse(undefined(raw("A", "NEVER_SEEN", 10)))
        self.assertTrue(undefined(raw("A", None, 10)))
        self.assertTrue(undefined(raw(None, "P1", 10)))
        self.assertTrue(undefined(raw("A", "P1", None)))


class AttributionSources(unittest.TestCase):
    def test_ratio_sources_are_its_value_sources(self):
        self.assertEqual(attribution.source_fields(RATIO["expression"]), frozenset({"P.start_time_raw", "P.end_time_raw"}))


def budget(scores_positions, per_day):
    scores = [item[0] for item in scores_positions]
    positions = [(item[1], item[2]) for item in scores_positions]
    return model_adapters.alert_budget_threshold(scores, positions, per_day)


# 하루(1분 ~ 1440분)를 채우는 낮은 점수 단위 1000개(키마다 하나) — 1% 상한 = 경보 단위 10개까지.
FILLER = [(0.1, 1 + index, f"f{index}") for index in range(1000)] + [(0.1, 1439, "f-last")]
HAND = [(0.9, 0, "k1"), (0.8, 5, "k1"), (0.7, 30, "k1"), (0.65, 41, "k1"), (0.8, 0, "k2"), (0.6, 100, "k2"),
        (0.5, 100, "k2")]  # 같은 (키, 분)은 최대 점수 하나만 단위가 된다


class AlertBudgetThreshold(unittest.TestCase):
    def test_constants_match_trend_episode_rule(self):
        self.assertEqual(model_adapters.EPISODE_GAP_MINUTES, trend_aggregation.EPISODE_GAP_MINUTES)

    def test_hand_computed_levels(self):
        # 손 계산(보정 1440분 = 1일, 허용 = 예산):
        #  .9  k1@0             → 묶음 1, 단위 1
        #  .8  k1@5(0과 틈 4 → 이음), k2@0 → 묶음 2, 단위 3
        #  .7  k1@30(5와 틈 24 → 새 묶음) → 묶음 3, 단위 4
        #  .65 k1@41(30과 틈 10 → 이음) → 묶음 3, 단위 5
        #  .6  k2@100            → 묶음 4, 단위 6
        #  .1  낮은 단위 1001개  → 묶음 1005 → 멈춤
        expected = {1: (0.9, 1, 1), 2: (0.8, 2, 3), 3: (0.65, 3, 5), 4: (0.6, 4, 6)}
        for per_day, (value, episodes, units) in expected.items():
            with self.subTest(per_day=per_day):
                result = budget(HAND + FILLER, per_day)
                self.assertEqual((result["value"], result["calibrationEpisodes"], result["calibrationAlertUnits"]),
                                 (value, episodes, units))
                self.assertEqual((result["calibrationMinutes"], result["calibrationDays"], result["calibrationEpisodeLimit"],
                                  result["calibrationUnitCount"], result["stoppedBy"]),
                                 (1440, 1.0, per_day, 1007, "episodes"))

    def test_joining_two_episodes_counts_one(self):
        # k@0·k@20은 따로(틈 19), k@10이 들어오면 둘을 잇는다(틈 9·9) → 묶음 2 → 1.
        rows = [(0.95, 0, "k"), (0.95, 20, "k"), (0.94, 10, "k"), (0.93, 200, "j")] + FILLER
        # .95(묶음 2) → .94(1) → .93(2) → .1(넘음): 예산 2면 .93. 예산 1이면 맨 위 .95 묶음에서 이미 넘는다(뒤에서 줄어도 되살리지 않음).
        result = budget(rows, 2)
        self.assertEqual((result["value"], result["calibrationEpisodes"], result["calibrationAlertUnits"]), (0.93, 2, 4))
        with self.assertRaisesRegex(ValueError, "^alert_budget_unreachable$"):
            budget(rows, 1)

    def test_short_calibration_is_proportional_with_floor_one(self):
        # 보정 360분(0~359분) = 0.25일 → 허용 24 × 360 // 1440 = 6. 서로 다른 키 7개가 점수 순으로 하나씩 들어온다.
        top = [(0.9 - index / 100, 0, f"t{index}") for index in range(7)]
        filler = [(0.01, 1 + index % 359, f"z{index}") for index in range(1000)]
        result = budget(top + filler, 24)
        self.assertEqual((result["calibrationMinutes"], result["calibrationEpisodeLimit"], result["value"],
                          result["calibrationEpisodes"]), (360, 6, top[5][0], 6))
        # 2분뿐이면 24 × 2 // 1440 = 0 → 최소 1 묶음.
        tiny = budget([(0.9, 0, "a"), (0.1, 1, "b")] + [(0.05, 1, f"c{index}") for index in range(300)], 24)
        self.assertEqual((tiny["calibrationMinutes"], tiny["calibrationEpisodeLimit"], tiny["value"]), (2, 1, 0.9))

    def test_top_tie_over_budget_is_a_training_failure(self):
        rows = [(0.9, 0, "a"), (0.9, 0, "b"), (0.9, 0, "c")] + FILLER
        with self.assertRaisesRegex(ValueError, "^alert_budget_unreachable$") as raised:
            budget(rows, 2)
        # 실패 세부: 맨 위 .9 묶음(키 3개 = 묶음 3, 칸 3)이 허용 2를 넘어 멈춤. 보정 칸 = 3 + FILLER 1001.
        self.assertIsInstance(raised.exception, model_adapters.AlertBudgetUnreachable)
        self.assertEqual(raised.exception.details,
                         {"stoppedBy": "episodes", "alertBudgetPerDay": 2, "calibrationMinutes": 1440,
                          "calibrationEpisodeLimit": 2, "topScoreEpisodes": 3, "topScoreUnits": 3,
                          "calibrationUnitCount": 1004, "maxAlertShare": 0.01})
        self.assertEqual(budget(rows, 3)["value"], 0.9)

    def test_alert_share_cap(self):
        # 한 키가 계속 경보면 묶음은 1개지만, 단위가 1%(1000개 중 10개)를 넘는 점수 묶음 앞에서 멈춘다.
        rows = [(1.0 - minute / 100, minute, "busy") for minute in range(20)] + \
               [(0.01, 30 + index, f"q{index}") for index in range(980)]
        result = budget(rows, 1440)
        self.assertEqual((result["value"], result["calibrationEpisodes"], result["calibrationAlertUnits"], result["stoppedBy"]),
                         (1.0 - 9 / 100, 1, 10, "share"))
        # 맨 위 같은 점수 묶음(15단위)만으로 1%를 넘으면 쓸 판정선이 없다.
        tied = [(0.9, minute, "busy") for minute in range(15)] + [(0.01, 30 + index, f"q{index}") for index in range(985)]
        with self.assertRaisesRegex(ValueError, "^alert_budget_unreachable$") as raised:
            budget(tied, 1440)
        # 실패 세부: 묶음은 1개라 허용(보정 0~1014분 = 1015분 → 1440 × 1015 // 1440 = 1015) 안이지만 칸 15 > 1000의 1%.
        self.assertEqual(raised.exception.details,
                         {"stoppedBy": "share", "alertBudgetPerDay": 1440, "calibrationMinutes": 1015,
                          "calibrationEpisodeLimit": 1015, "topScoreEpisodes": 1, "topScoreUnits": 15,
                          "calibrationUnitCount": 1000, "maxAlertShare": 0.01})


def timed_rows(count=900, *, spike_every=None):
    """키 8개(어댑터 2 × 처리 ID 4), 3분 간격 원천 시각. 키마다 처리 시간 수준이 다르다."""
    rng = np.random.default_rng(13)
    rows = []
    for index in range(count):
        adapter, process = ("A", "B")[index % 2], f"P{index % 4}"
        base = {"A": 100, "B": 900}[adapter] * (1 + index % 4)
        elapsed = int(base * (0.8 + 0.4 * rng.random()))
        if spike_every and index % spike_every == 0:
            elapsed *= 6
        rows.append(raw(adapter, process, elapsed, total=20 + int(rng.integers(0, 10)),
                        start=START + timedelta(minutes=3 * index)))
    return rows


class TrainAndScore(unittest.TestCase):
    DEFINITIONS = [TOTAL, RATIO]
    NAMES = ["total_count", "elapsed_key_ratio"]

    @classmethod
    def setUpClass(cls):
        cls.directory = tempfile.TemporaryDirectory(prefix="key-ratio-")
        cls.raws = timed_rows()
        cls.state = train(cls.raws, cls.DEFINITIONS)

    @classmethod
    def tearDownClass(cls):
        model_adapters._load_pair.cache_clear()
        model_adapters._preprocessing.cache_clear()
        cls.directory.cleanup()

    def prepared(self, *, positions):
        rows = []
        for item in self.raws:
            values, missing = transform(self.DEFINITIONS, item, self.state)
            row = {"features": values, "missing": missing, "label": None}
            if positions:
                row.update(sourceTime=datetime.fromisoformat(item["end_time_raw"]), key=ratio_key(item))
            rows.append(row)
        return rows

    def trained(self, name, parameters, *, positions):
        return model_adapters.train_iforest(self.prepared(positions=positions), self.NAMES,
                                            str(Path(self.directory.name) / name), preprocessing=self.state,
                                            parameters=parameters)

    def test_p99_policy_records_p95_and_keeps_existing_keys(self):
        spec = self.trained("p99", None, positions=False)["thresholdSpec"]
        self.assertEqual(set(spec), {"direction", "value", "quantile", "referenceCount", "scoreP95", "scoreP99"})
        self.assertEqual((spec["quantile"], spec["referenceCount"], spec["value"]), (0.99, 180, spec["scoreP99"]))
        self.assertLessEqual(float(spec["scoreP95"]), float(spec["scoreP99"]))

    def test_budget_policy_end_to_end_and_detector_reads_same_values(self):
        result = self.trained("budget", {"thresholdPolicy": "train-alert-budget-v1", "alertBudgetPerDay": 24}, positions=True)
        spec = result["thresholdSpec"]
        self.assertEqual(result["parameters"]["alertBudgetPerDay"], 24)
        self.assertEqual((spec["policy"], spec["alertBudgetPerDay"], spec["referenceCount"], spec["rowsWithoutTimeOrKey"]),
                         ("train-alert-budget-v1", 24, 180, 0))
        # 보정 = 뒤 180행 = 179 × 3분 + 1 = 538분 → 허용 묶음 24 × 538 // 1440 = 8
        self.assertEqual((spec["calibrationMinutes"], spec["calibrationEpisodeLimit"]), (538, 8))
        self.assertLessEqual(spec["calibrationEpisodes"], 8)
        self.assertLessEqual(float(spec["scoreP95"]), float(spec["scoreP99"]))
        reference = {"modelPath": result["modelPath"], "fitPath": result["fitPath"], "featureNames": self.NAMES,
                     "definitionsHash": definitions_hash(self.DEFINITIONS)}
        # Detector는 fit 산출물에 고정된 상태로 같은 값을 낸다(학습에 없던 키는 근거 표시).
        for row in (raw("A", "P0", 2400), raw("B", "P9", 900), raw("C", "P1", 100)):
            trainer_values = transform(self.DEFINITIONS, row, self.state)
            detector_values = model_adapters.transform_iforest_features_with_basis(reference, self.DEFINITIONS, row)
            self.assertEqual(detector_values[:2], trainer_values)
            self.assertEqual(model_adapters.transform_iforest_features(reference, self.DEFINITIONS, row), trainer_values)
        self.assertEqual(model_adapters.transform_iforest_features_with_basis(reference, self.DEFINITIONS, raw("B", "P9", 900))[2],
                         {"elapsed_key_ratio": BASIS_ADAPTER_FALLBACK})
        # 키 A|P0(평소 약 100ms): 평소 행은 판정선 아래, 키 평소의 20배인 행은 보정 점수 p95 위.
        usual = model_adapters.score_iforest(reference, transform(self.DEFINITIONS, raw("A", "P0", 100, total=24), self.state)[0])
        spike = model_adapters.score_iforest(reference, transform(self.DEFINITIONS, raw("A", "P0", 2000, total=24), self.state)[0])
        self.assertLess(usual, float(spec["value"]))
        self.assertGreater(spike, float(spec["scoreP95"]))
        self.assertGreater(spike, usual)

    def test_budget_policy_without_positions_fails_closed(self):
        with self.assertRaisesRegex(ValueError, "insufficient_complete_training_rows"):
            self.trained("no-positions", {"thresholdPolicy": "train-alert-budget-v1"}, positions=False)

    def test_detector_run_model_records_adapter_fallback_basis(self):
        result = self.trained("detector", None, positions=False)
        root = Path(self.directory.name)
        model_rel = Path(result["modelPath"]).relative_to(root).as_posix()
        fit_rel = Path(result["fitPath"]).relative_to(root).as_posix()
        digest = lambda path: hashlib.sha256((root / path).read_bytes()).hexdigest()  # noqa: E731
        settings = {"featureNames": self.NAMES, "thresholdPolicy": "train-internal-p99-v1",
                    "definitionsHash": definitions_hash(self.DEFINITIONS)}
        context = {"models": [("set", model_rel, digest(model_rel), fit_rel, digest(fit_rel), settings,
                               result["thresholdSpec"], "iforest")],
                   "definitions": self.DEFINITIONS, "featureSetId": "set", "featureHash": "f" * 64}
        model = attempt_v04._Model(ActiveModel(uuid.uuid4(), "iforest"), context)
        unseen = attempt_v04._run_model(model, raw("B", "P9", 900), root)
        self.assertEqual(unseen.result["status"], "succeeded")
        self.assertEqual(unseen.result["evidence"], [{"featureBasis": {"elapsed_key_ratio": BASIS_ADAPTER_FALLBACK}}])
        known = attempt_v04._run_model(model, raw("A", "P0", 100), root)
        self.assertEqual((known.result["status"], known.result["evidence"]), ("succeeded", []))
        missing = attempt_v04._run_model(model, raw("C", "P1", 200), root)
        self.assertEqual((missing.result["status"], missing.result["cause"]), ("not_ready", "feature_unavailable"))
        self.assertEqual(state_hash(self.state), state_hash(train(self.raws, self.DEFINITIONS)))


if __name__ == "__main__":
    unittest.main()
