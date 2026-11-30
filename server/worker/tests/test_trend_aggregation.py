"""시계열 틀 공용 집계 시험 벡터(server/contracts/trend-aggregation-vectors.json) 실행 + 모듈 규칙 고정(정본 trend-decision.md)."""
from __future__ import annotations

import json
import math
import sys
import unittest
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import trend_aggregation as ta

REPO = Path(__file__).resolve().parents[3]
VECTORS = json.loads((REPO / "server/contracts/trend-aggregation-vectors.json").read_text(encoding="utf-8"))
TOLERANCE = 1e-9


def label_bin(text: str) -> int:
    return ta.bin_of(datetime.fromisoformat(text))


def close(test: unittest.TestCase, actual, expected, message=""):
    if expected is None or actual is None:
        test.assertEqual(actual, expected, message)
    elif isinstance(expected, list):
        test.assertEqual(len(actual), len(expected), message)
        for left, right in zip(actual, expected):
            close(test, left, right, message)
    else:
        test.assertTrue(math.isclose(actual, expected, rel_tol=0, abs_tol=TOLERANCE), f"{message}: {actual} != {expected}")


def counts_from(item) -> ta.BinCounts:
    return ta.BinCounts(item["arrivals"], item["completions"], item["failures"], sorted(float(v) for v in item["elapsedMs"]))


def open_state(state) -> ta.OpenInterval:
    return ta.OpenInterval(state["firstTick"], state["lastAnomalyTick"], state["anomalyCount"], state["notReadyMinutes"],
                           state["pendingNotReady"])


def plain(item: ta.TrendInterval):
    return {"firstTick": item.first_tick, "lastAnomalyTick": item.last_anomaly_tick, "closed": item.closed,
            "anomalyCount": item.anomaly_count, "notReadyMinutes": item.not_ready_minutes}


class VectorTests(unittest.TestCase):
    def test_vector_header_matches_module(self):
        self.assertEqual(VECTORS["aggregationRuleVersion"], ta.AGGREGATION_RULE_VERSION)
        self.assertEqual(VECTORS["featureRecipe"], ta.FEATURE_RECIPE)
        self.assertEqual(VECTORS["featureNames"], list(ta.FEATURE_NAMES))
        self.assertEqual(VECTORS["constants"], {name: getattr(ta, name) for name in VECTORS["constants"]})

    def test_bins_late_rows_and_timezones(self):
        for case in VECTORS["bins"]:
            rows = [{key: value for key, value in row.items() if key != "note"} for row in case["rows"]]
            result = ta.aggregate_rows(rows, source_id=case["sourceId"], apply_lateness=case["applyLateness"],
                                       lateness_sec=case["allowedLatenessSec"], timezone_name=case["timezoneName"])
            expected = case["expected"]
            self.assertEqual(result.row_count, expected["rowCount"], case["name"])
            self.assertEqual(result.rejected, expected["rejected"], case["name"])
            actual = {(key[1], key[2], index): item for key, counts in result.bins.items() for index, item in counts.items()}
            wanted = {(item["adapterType"], item["processId"], label_bin(item["bin"])): counts_from(item) for item in expected["bins"]}
            self.assertEqual(actual, wanted, case["name"])
            self.assertTrue(all(key[0] == case["sourceId"] for key in result.bins))
            self.assertEqual([(item.key[1], item.key[2], list(item.bins), item.persisted_at) for item in result.late],
                             [(item["adapterType"], item["processId"], [label_bin(b) for b in item["bins"]],
                               datetime.fromisoformat(item["persistedAt"])) for item in expected["late"]], case["name"])
            for check in expected.get("lateRows", []):
                count = ta.late_rows(result, (case["sourceId"], check["adapterType"], check["processId"]), label_bin(check["first"]),
                                     label_bin(check["until"]), datetime.fromisoformat(check["watermarkAt"]))
                self.assertEqual(count, check["expected"], check["note"])

    def test_source_timezone(self):
        for case in VECTORS["sourceTimezone"]:
            self.assertEqual(list(ta.source_timezone(case["clockBasis"])), case["expected"], case)

    def test_bin_values(self):
        for case in VECTORS["binValues"]:
            self.assertEqual(ta.bin_values(counts_from(case["bin"])), case["expected"], case["name"])
        self.assertEqual(ta.bin_values(None), {"arrivals": 0, "completions": 0, "elapsedMedianMs": None, "elapsedP95Ms": None,
                                               "failures": 0, "failureRatio": None})

    def test_rounding(self):
        for value, expected in VECTORS["rounding"]["valid"]:
            self.assertEqual(ta.round_evidence(value), expected, value)
            self.assertLessEqual(len(json.dumps(ta.round_evidence(value))), ta.EVIDENCE_NUMBER_MAX_CHARS)
        for value in [*VECTORS["rounding"]["invalid"], float("nan"), float("inf")]:
            with self.assertRaisesRegex(ValueError, "evidence_number_invalid"):
                ta.round_evidence(value)

    def test_coverage(self):
        for case in VECTORS["coverage"]:
            coverage = ta.Coverage(case["start"], case["end"], case["unknown"])
            for check in case["checks"]:
                self.assertIs(coverage.covers(check["first"], check["until"]), check["covers"], (case["name"], check))

    def test_windows(self):
        for case in VECTORS["windows"]:
            base = label_bin(case["baseBin"])
            series = ta.KeySeries({base + item["offset"]: counts_from(item) for item in case["bins"]})
            window = ta.window_values(series, base + case["tickOffset"], case["lookbackMinutes"])
            for name in ta.FEATURE_NAMES:
                close(self, window.values[name], case["expected"]["values"][name], f"{case['name']} {name}")
            self.assertEqual(window.completions, case["expected"]["completions"])
            transformed = ta.transform(window.values)
            for name in ta.FEATURE_NAMES:
                close(self, transformed[name], case["expected"]["transformed"][name], f"{case['name']} transformed {name}")

    def test_references(self):
        for case in VECTORS["references"]:
            result = ta.key_reference(case["adapterType"], case["processId"], case["transformed"], case["arrivalsW"], case["activeBins"])
            expected = case["expected"]
            self.assertEqual(set(result), set(expected))
            for key, value in expected.items():
                if key in ("median", "mad", "expectedCountW"):
                    close(self, result[key], value, f"{case['name']} {key}")
                else:
                    self.assertEqual(result[key], value, f"{case['name']} {key}")

    def test_normalize(self):
        for case in VECTORS["normalize"]:
            close(self, ta.normalize(case["transformed"], case["reference"]), case["expected"], case["name"])

    def test_statuses(self):
        for case in VECTORS["statuses"]:
            status = ta.tick_status(covered=case["covered"], reference=case["reference"], history_ok=case["historyOk"],
                                    arrivals_w=case["arrivalsW"])
            expected = case["expected"]
            self.assertEqual(status, None if expected is None else ta.NotReady(expected["cause"], expected["detail"]), case["name"])

    def test_intervals(self):
        for case in VECTORS["intervals"]:
            found = ta.group_intervals([tuple(item) for item in case["ticks"]], end_tick=case["endTick"])
            self.assertEqual([plain(item) for item in found], case["expected"], case["name"])
        for case in VECTORS["advance"]:
            new_state, closed = ta.advance_interval(open_state(case["state"]), case["tick"], case["status"],
                                                    version_changed=case.get("versionChanged", False))
            expected_state = case["expectedState"]
            self.assertEqual(new_state, None if expected_state is None else open_state(expected_state), case["name"])
            self.assertEqual(None if closed is None else plain(closed), case["expectedClosed"], case["name"])

    def test_evidence(self):
        for case in VECTORS["evidence"]:
            self.assertEqual(ta.evidence_features(case["values"], case["z"]), case["expected"], case["name"])
            self.assertLessEqual(len(case["expected"]["values"]), ta.FEATURE_VALUES_MAX)


class ModuleRuleTests(unittest.TestCase):
    def test_constants_fixed_by_contract(self):
        self.assertEqual((ta.BIN_MINUTES, ta.ALLOWED_LATENESS_SEC, ta.TIMEZONE, ta.AGGREGATION_KEY),
                         (1, 120, "Asia/Seoul", "source_adapter_process"))
        self.assertEqual((ta.LOOKBACK_CHOICES, ta.DEFAULT_LOOKBACK_MINUTES, ta.MIN_TRAFFIC, ta.Z_CLIP), ((15, 30, 60), 30, 5, 10.0))
        self.assertEqual((ta.LOOKBACK_MINUTES_MAX, ta.EPISODE_GAP_MINUTES, ta.FEATURE_VALUES_MAX, ta.EVIDENCE_MAX_BYTES), (60, 10, 64, 16384))
        self.assertEqual(ta.NOT_READY_REASONS, ("coverage_unknown", "new_key", "insufficient_history", "insufficient_traffic"))
        self.assertEqual(set(ta.MAD_FLOOR), set(ta.FEATURE_NAMES))
        self.assertTrue(all(choice <= ta.LOOKBACK_MINUTES_MAX for choice in ta.LOOKBACK_CHOICES))
        for old in ("INTERVAL_GAP_MINUTES", "MAX_LOOKBACK_MINUTES", "EVIDENCE_VALUES_MAX"):
            self.assertFalse(hasattr(ta, old), old)
        for bad in (61, 120, 0, True, 30.0):
            with self.assertRaisesRegex(ValueError, "invalid_lookback_minutes"):
                ta.window_values(ta.KeySeries({}), 100, bad)
        self.assertEqual(ta.close_interval(None), None)
        self.assertEqual(ta.close_interval(ta.OpenInterval(3, 4, 2, 0, 1)), ta.TrendInterval(3, 4, True, 2, 0))

    def test_kst_minute_equals_utc_minute_and_watermark(self):
        kst = datetime.fromisoformat("2026-11-01T09:00:59.999+09:00")
        self.assertEqual(ta.bin_of(kst), ta.bin_of(datetime.fromisoformat("2026-11-01T00:00:00+00:00")))
        self.assertEqual(ta.parse_source_time("2026-11-01T09:00:00"), datetime.fromisoformat("2026-11-01T00:00:00+00:00"))
        self.assertEqual(ta.bin_label(ta.bin_of(kst)), "2026-11-01T09:00:00+09:00")
        self.assertEqual(ta.bin_closes_at(ta.bin_of(kst)), datetime.fromisoformat("2026-11-01T00:03:00+00:00"))
        for bad in ("", "  ", "\\N", None, 12, "2026-13-01T00:00:00"):
            self.assertIsNone(ta.parse_source_time(bad))
        self.assertIsNone(ta.parse_source_time("2026-11-01T09:00:00", "Not/AZone"))
        with self.assertRaisesRegex(ValueError, "persisted_at_requires_offset"):
            ta.parse_persisted("2026-11-01T09:00:00")

    def test_training_coverage_proxy(self):
        rows = [{"adapter_type": "FILE", "process_id": "P1", "start_time_raw": f"2026-11-01T09:{minute:02d}:10",
                 "end_time_raw": f"2026-11-01T09:{minute:02d}:20", "status": "S",
                 "persisted_at": "2026-11-05T00:00:00+09:00"} for minute in (0, 1, 3, 4, 5, 6, 7, 8)]
        aggregation = ta.aggregate_rows(rows, source_id="s1", apply_lateness=False)
        self.assertEqual(aggregation.late, [], "학습 일괄 경로는 지연 0")
        base = label_bin("2026-11-01T09:00:00+09:00")
        coverage = ta.training_coverage(
            aggregation,
            excluded=[(datetime.fromisoformat("2026-11-01T09:05:30+09:00"), datetime.fromisoformat("2026-11-01T09:05:40+09:00"))])
        # 저장 시각(나흘 뒤 재생)은 보지 않는다. 범위 = 첫 활동 칸 다음(09:01) ~ 마지막 활동 칸 앞(09:07까지, 끝 09:08).
        # 09:02 전체 공백, 09:05 제외 구간.
        self.assertEqual(coverage.to_dict(), {"start": base + 1, "end": base + 8, "unknown": [base + 2, base + 5]})
        self.assertFalse(coverage.covers(base, base + 2))
        self.assertTrue(coverage.covers(base + 1, base + 2))
        self.assertFalse(coverage.covers(base + 1, base + 3))
        self.assertTrue(coverage.covers(base + 6, base + 8))
        self.assertEqual(ta.training_coverage(ta.aggregate_rows([], source_id="s1", apply_lateness=False)).to_dict(),
                         {"start": 0, "end": 0, "unknown": []})

    def test_out_of_order_and_bad_status_are_rejected(self):
        state, _ = ta.advance_interval(None, 5, ta.TICK_ANOMALY)
        with self.assertRaisesRegex(ValueError, "tick_out_of_order"):
            ta.advance_interval(state, 5, ta.TICK_NORMAL)
        with self.assertRaisesRegex(ValueError, "invalid_tick_status"):
            ta.advance_interval(None, 1, "T")

    def test_no_database_or_research_imports(self):
        source = (REPO / "server/worker/trend_aggregation.py").read_text(encoding="utf-8")
        self.assertNotRegex(source, r"(?m)^\s*(from|import)\s+(research|psycopg|numpy|pandas|sklearn)")


if __name__ == "__main__":
    unittest.main()
