"""원천 시각 시험 벡터(server/backend/tests/source-time-vectors.json)를 trend_aggregation으로 다시 계산해 대조.

같은 벡터를 API(TypeScript, server/backend/src/services/sourceTime.ts)도 대조한다. 두 구현이 벌어지면 둘 중 한쪽 시험이 깨진다.
벡터 파일이 없거나 경로가 바뀌면 건너뛰지 않고 실패한다.
"""
from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import trend_aggregation as ta

VECTOR_PATH = Path(__file__).resolve().parents[2] / "backend" / "tests" / "source-time-vectors.json"


def utc_text(moment) -> str | None:
    """UTC aware datetime → `YYYY-MM-DDTHH:MM:SS.ffffffZ`(연도 4자리 고정; strftime %Y는 플랫폼마다 0 채움이 다르다)."""
    if moment is None:
        return None
    return moment.replace(tzinfo=None).isoformat(timespec="microseconds") + "Z"


class SourceTimeVectorTest(unittest.TestCase):
    vectors: dict

    @classmethod
    def setUpClass(cls):
        if not VECTOR_PATH.is_file():
            raise AssertionError(f"source time vector file missing: {VECTOR_PATH}")
        cls.vectors = json.loads(VECTOR_PATH.read_text(encoding="utf-8"))

    def test_parse_source_time_matches_every_input_and_zone(self):
        zones = self.vectors["zones"]
        cases = self.vectors["cases"]
        self.assertTrue(zones)
        self.assertTrue(cases)
        checked = 0
        for case in cases:
            raw = case["raw"]
            for zone in zones:
                with self.subTest(raw=raw, zone=zone):
                    self.assertIn(zone, case["results"], "vector has no expectation for this zone")
                    expected = case["results"][zone]
                    moment = ta.parse_source_time(raw, zone)
                    got = None if moment is None else {"utc": utc_text(moment), "bin": ta.bin_of(moment)}
                    self.assertEqual(got, expected)
                checked += 1
        self.assertGreaterEqual(checked, 500)

    def test_source_timezone_matches(self):
        items = self.vectors["sourceTimezone"]
        self.assertTrue(items)
        for item in items:
            with self.subTest(clock_basis=item["clockBasis"]):
                self.assertEqual(list(ta.source_timezone(item["clockBasis"])), item["expected"])

    def test_key_blank_matches_text(self):
        items = self.vectors["keyBlank"]
        self.assertTrue(items)
        for item in items:
            with self.subTest(value=item["value"]):
                self.assertEqual(ta._text(item["value"]) is None, item["blank"])


if __name__ == "__main__":
    unittest.main()
