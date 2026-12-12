"""창 변화 규칙(robust z) 공용 계산·기준 학습 작업 단위 시험(rule-set.md v4, trend-decision.md v2, trainer-service.md)."""
from __future__ import annotations

import random
import sys
import unittest
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import trend_aggregation as ta
import trend_rules as tr
from trainer import trend_rule_reference as job
from trainer.trend_training import prepare_split

from test_trend_training import BURST, snapshot_rows


def brute_threshold(units, per_day, days, share=tr.MAX_ALERT_SHARE):
    """연구 규칙의 정의대로: 높은 값부터 한 값씩 내려가며 (그 값 이상 경보의 묶음 수 ≤ 예산 ∧ 경보 비율 ≤ share)를 처음 어기기 직전 값."""
    best = {}
    for key, tick, value in units:
        best[(key, tick)] = max(best.get((key, tick), float("-inf")), value)
    flat = [(key, tick, value) for (key, tick), value in best.items()]
    kept = None
    for level in sorted({value for _, _, value in flat}, reverse=True):
        alerts = sum(value >= level for _, _, value in flat)
        if tr.count_episodes(flat, level) > per_day * days or alerts / len(flat) > share:
            break
        kept = level
    return kept


class BudgetThresholdTests(unittest.TestCase):
    def test_episodes_merge_within_gap_and_bridge(self):
        units = [("A", 0, 5.0), ("A", 11, 5.0), ("A", 23, 5.0), ("B", 0, 5.0)]
        self.assertEqual(tr.count_episodes(units, 5.0), 3)  # A: 0·11(틈 10) 한 묶음, 23(틈 11) 새 묶음, B 한 묶음
        # 다리: 0과 22가 따로 있다가 11이 들어오면 한 묶음
        result = tr.thresholds_for_budgets([("A", 0, 9.0), ("A", 22, 8.5), ("A", 11, 8.0)] + [("Z", t, 0.0) for t in range(1000)],
                                           [2], 1.0)[2]
        self.assertEqual((result["threshold"], result["episodes"], result["stoppedBy"]), (8.0, 1, "share"))

    def test_same_level_is_added_together(self):
        units = [("A", 0, 7.0), ("B", 0, 7.0), ("C", 0, 6.0)] + [("Z", t, 0.0) for t in range(1000)]
        result = tr.thresholds_for_budgets(units, [1], 1.0)[1]
        self.assertIsNone(result["threshold"])  # 7.0 두 개가 함께 들어와 첫 값에서 예산 1을 넘는다
        self.assertEqual(result["stoppedBy"], "episodes")

    def test_share_cap_and_matches_brute_force(self):
        rng = random.Random(3)
        for _ in range(30):
            units = [(f"K{rng.randrange(4)}", rng.randrange(600), round(rng.uniform(0, 10), 1)) for _ in range(800)]
            days = rng.choice([0.5, 1.0, 2.0])
            for per_day in (1, 6, 48):
                found = tr.thresholds_for_budgets(units, [per_day], days)[per_day]
                self.assertEqual(found["threshold"], brute_threshold(units, per_day, days))
        stopped = tr.thresholds_for_budgets([("A", t, 1.0) for t in range(0, 300, 20)] + [("Z", t, 0.0) for t in range(100)],
                                            [48], 1.0)[48]
        self.assertEqual((stopped["threshold"], stopped["stoppedBy"]), (None, "share"))

    def test_empty_input(self):
        self.assertIsNone(tr.thresholds_for_budgets([], [6], 1.0)[6]["threshold"])


class ScoreEvidenceTests(unittest.TestCase):
    def test_score_exceeded_order_and_code(self):
        z = [0.5, -4.0, 4.0, 3.71, -10.0, 0.0]
        self.assertEqual(tr.score(z), 10.0)
        self.assertEqual([item["feature"] for item in tr.exceeded(z, 3.71)],
                         ["elapsed_p95_w", "arrivals_5", "backlog_w", "fail_rate_w"])  # |z| 내림차순, 같으면 특성 순서
        evidence = tr.rule_evidence(z, 3.71)
        self.assertEqual((evidence["kind"], evidence["maxAbsZ"], evidence["threshold"]), ("robust_z", 10.0, 3.71))
        self.assertEqual(tr.rule_code("soft:trend_robust_z-3f9a2c1d"), "SOFT_TREND_ROBUST_Z_3F9A2C1D")
        self.assertTrue(tr.ID_PATTERN.fullmatch("soft:trend_robust_z-3f9a2c1d"))
        for bad in (0, -1, 10.5, float("nan"), True, "3"):
            self.assertFalse(tr.valid_threshold(bad))
        self.assertTrue(tr.valid_threshold(10))


def mad_zero_reference(medians):
    """중앙값 고정·MAD 0인 키 기준값(정상 구간에서 모두 같은 값)."""
    return {"median": list(medians), "mad": [0.0] * len(ta.FEATURE_NAMES), "expectedCountW": 30, "activeBins": 600}


class MadZeroTests(unittest.TestCase):
    """총괄 12/13 요청: MAD 0 특성이 작은 차이로 ±10에 몰려 경보가 사라지는지."""

    def base(self):
        return {"arrivals_w": 30.0, "arrivals_5": 5.0, "backlog_w": 0.0, "fail_rate_w": 0.0, "elapsed_p95_w": 100.0, "elapsed_shift": 0.0}

    def z_of(self, values, reference_values=None):
        reference = mad_zero_reference([ta.transform(reference_values or self.base())[name] for name in ta.FEATURE_NAMES])
        return dict(zip(ta.FEATURE_NAMES, ta.normalize(ta.transform(values), reference)))

    def test_continuous_features_do_not_saturate_on_small_change(self):
        # ① 연속 특성: 정상 창 값이 조금 달라도 |z|가 작다(±10에 몰리지 않음)
        changed = {**self.base(), "arrivals_w": 31.0, "backlog_w": 0.0328, "elapsed_p95_w": 101.0, "elapsed_shift": 0.0099}
        z = self.z_of(changed)
        for name in ("arrivals_w", "backlog_w", "elapsed_p95_w", "elapsed_shift"):
            self.assertLess(abs(z[name]), 1.0, name)

    def test_fail_rate_single_failure_is_recorded_as_is(self):
        # ② 기록용 고정: 평소 실패 0인 키에서 완료 n건 중 1건 실패 = z 100/n, n ≤ 10이면 상한 10
        for n, expected in ((30, 100 / 30), (100, 1.0), (10, 10.0), (5, 10.0)):
            z = self.z_of({**self.base(), "fail_rate_w": 1 / n})
            self.assertAlmostEqual(z["fail_rate_w"], expected, places=9)

    def test_saturated_tuning_gives_no_recommendation(self):
        # ③ 튜닝 정상 tick의 1% 넘게 상한 10에 붙으면 첫 값(10)에서 비율 상한에 걸려 추천값 없음(10 위 판정선을 저장하지 않음)
        units = [(f"K{t % 50}", t, 10.0 if t % 40 == 0 else 1.0) for t in range(4000)]
        found = tr.thresholds_for_budgets(units, [48], 30.0)[48]
        self.assertIsNone(found["threshold"])
        self.assertEqual(found["stoppedBy"], "share")

    def test_unsaturated_threshold_is_below_clip_and_alerts(self):
        # ④ 몰리지 않으면 판정선 < 10이고 이상 창이 실제로 울린다
        rng = random.Random(5)
        units = [(f"K{k}", t, abs(rng.gauss(0, 1))) for k in range(5) for t in range(1440)]
        found = tr.thresholds_for_budgets(units, [6], 1.0)[6]
        self.assertIsNotNone(found["threshold"])
        self.assertLess(found["threshold"], tr.THRESHOLD_MAX)
        anomaly = self.z_of({**self.base(), "fail_rate_w": 0.2})  # 완료 30건 중 6건 실패
        self.assertGreaterEqual(tr.score(list(anomaly.values())), found["threshold"])


class ReferenceDocumentTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        aggregation, coverage, _ = prepare_split(snapshot_rows(), "00000000-0000-4000-8000-000000000001")
        # 시험 자료는 20시간이라 튜닝 구간이 약 0.12일이다. 하루 6묶음이면 예산이 1묶음 미만(추천값 없음)이라 48로 둔다.
        cls.document, cls.extra = job.build_reference(aggregation, coverage, lookback_minutes=30, budget_per_day=48,
                                                      source_id="00000000-0000-4000-8000-000000000001",
                                                      snapshot_id=str(uuid.UUID(int=7)))

    def test_document_passes_check_and_recommends(self):
        document = tr.check_document(self.document, expected_sha256=tr.document_sha256(self.document))
        recommendation = document["recommendation"]
        self.assertEqual(recommendation["policy"], "trend-rule-alert-budget-v1")
        self.assertEqual(recommendation["alertBudgetPerDay"], 48)
        self.assertIsNotNone(recommendation["threshold"])
        self.assertTrue(0 < recommendation["threshold"] <= 10)
        self.assertLessEqual(recommendation["tuning"]["episodesPerDay"], 48)
        self.assertEqual([item["name"] for item in recommendation["percentiles"]], ["p95", "p99"])
        self.assertLessEqual(recommendation["percentiles"][0]["value"], recommendation["percentiles"][1]["value"])
        self.assertGreaterEqual(self.extra["counts"]["tuningTicks"], job.MIN_TUNING_TICKS)
        self.assertIn("byFeature", recommendation["saturation"])

    def test_held_out_burst_alerts(self):
        threshold = self.document["recommendation"]["threshold"]
        self.assertGreaterEqual(self.document["recommendation"]["heldOut"]["episodes"], 1)
        self.assertGreater(threshold, 0)
        self.assertIn(ta.key_id(*BURST[0]), self.document["keyReference"])

    def test_constants_and_hash_are_checked(self):
        with self.assertRaisesRegex(ValueError, "trend_rule_reference_constants_mismatch"):
            tr.check_document({**self.document, "madFloor": {**self.document["madFloor"], "fail_rate_w": 0.02}})
        with self.assertRaisesRegex(ValueError, "trend_rule_reference_hash_mismatch"):
            tr.check_document(self.document, expected_sha256="0" * 64)
        with self.assertRaisesRegex(ValueError, "invalid_trend_rule_reference"):
            tr.check_document({**self.document, "formatVersion": "other"})

    def test_input_is_strict(self):
        good = {"kind": "trend_rule_reference", "snapshotId": str(uuid.uuid4()), "sourceId": str(uuid.uuid4()),
                "lookbackMinutes": 30, "alertBudgetPerDay": 6}
        self.assertEqual(job.parse_input(good)["alertBudgetPerDay"], 6)
        for bad in ({**good, "lookbackMinutes": 20}, {**good, "alertBudgetPerDay": 0}, {**good, "alertBudgetPerDay": 49},
                    {**good, "alertBudgetPerDay": 6.0}, {**good, "extra": 1}, {**good, "kind": "train"}):
            with self.assertRaisesRegex(ValueError, "^invalid_job_input$"):
                job.parse_input(bad)

    def test_short_tuning_window_gives_no_recommendation(self):
        # 튜닝 일수 × 하루 예산이 1묶음 미만이면 어떤 판정선도 예산을 지킬 수 없다 → 추천값 없음(판정선 null)
        aggregation, coverage, _ = prepare_split(snapshot_rows(), "00000000-0000-4000-8000-000000000001")
        document, _ = job.build_reference(aggregation, coverage, lookback_minutes=30, budget_per_day=6,
                                          source_id="00000000-0000-4000-8000-000000000001", snapshot_id=str(uuid.UUID(int=7)))
        self.assertIsNone(document["recommendation"]["threshold"])
        self.assertIsNone(document["recommendation"]["heldOut"]["episodesPerDay"])
        self.assertEqual([item["name"] for item in document["recommendation"]["percentiles"]], ["p95", "p99"])

    def test_too_few_ticks_fail_with_summary(self):
        aggregation, coverage, _ = prepare_split(snapshot_rows()[:200], "00000000-0000-4000-8000-000000000001")
        with self.assertRaises(job.TrendRuleReferenceError) as caught:
            job.build_reference(aggregation, coverage, lookback_minutes=30, budget_per_day=6,
                                source_id="00000000-0000-4000-8000-000000000001", snapshot_id=str(uuid.UUID(int=7)))
        self.assertEqual(str(caught.exception), "insufficient_trend_rule_ticks")


if __name__ == "__main__":
    unittest.main()
