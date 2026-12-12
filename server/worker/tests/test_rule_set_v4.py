"""룰 세트 hash v4(창 변화 규칙 `trendRules`, rule-set.md v4)와 Detector 판독 단위 시험.

- v4 정규 객체 = v3 + `trendRules`(항상). 기준값 (v4-a)는 API(`backend/tests/rule-set-v4.test.mjs`)가 같은 문자열·hash로 확인한다
- v1~v3 행에 `trendRules` 키가 있으면 실패(`trend_rules_require_v4`)
- 행 판정은 창 규칙을 쓰지 않는다: 창 규칙 판독 실패는 `trend_rules_error`로만 남고 행 판정 고정은 계속한다
"""
from __future__ import annotations

from pathlib import Path
import sys
import unittest
import uuid

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from detector import operational_state as state
from detector.operational_state import check_rule_set_version, pin_fixed_state, read_trend_rules, rule_set_content_hash

from test_detection_attempt import FakeConn, snapshot

REFERENCE = "44444444-4444-4444-4444-444444444444"
RULE = {"id": "soft:trend_robust_z-0000000a", "kind": "robust_z", "name": "창 변화", "threshold": 3.71, "severity": "warning",
        "enabled": True, "referenceId": REFERENCE, "createdAtRevision": 3, "updatedAtRevision": 3}
# (v4-a) 입력·값(rule-set.md v4 시험 기준값). 이름·리비전 번호는 hash 밖이라 바꿔도 같은 값이다.
V4_A = {"hardRules": [{"id": "hard:unregistered-interface", "enabled": True, "severity": "warning"}], "softRules": [], "relationRules": [], "protocolRules": [],
        "trendRules": [{**RULE, "id": "soft:trend_robust_z-0000000b", "threshold": 5.22, "enabled": False, "severity": "critical"}, RULE]}
V4_A_CANONICAL = ('{"hardRules":[{"enabled":true,"id":"hard:unregistered-interface","severity":"warning"}],"protocolRules":[],"relationRules":[],'
                  '"softRules":[],"trendRules":[{"enabled":true,"id":"soft:trend_robust_z-0000000a","kind":"robust_z",'
                  '"referenceId":"44444444-4444-4444-4444-444444444444","severity":"warning","threshold":"3.71"},'
                  '{"enabled":false,"id":"soft:trend_robust_z-0000000b","kind":"robust_z",'
                  '"referenceId":"44444444-4444-4444-4444-444444444444","severity":"critical","threshold":"5.22"}]}')

V4_A_HASH = "9c5d76b767fbaa7a274ff5599bec3465095e7b47b822d9e38efbbcdea181b4f7"


class HashV4Tests(unittest.TestCase):
    def test_vector_v4_a(self):
        import hashlib
        self.assertEqual(rule_set_content_hash(V4_A, 4), hashlib.sha256(V4_A_CANONICAL.encode("utf-8")).hexdigest())
        self.assertEqual(rule_set_content_hash(V4_A, 4), V4_A_HASH)
        renamed = {**V4_A, "trendRules": [{**item, "name": "다른 이름", "updatedAtRevision": 9} for item in V4_A["trendRules"]]}
        self.assertEqual(rule_set_content_hash(renamed, 4), rule_set_content_hash(V4_A, 4))

    def test_v4_always_has_trend_rules_and_v3_is_unchanged(self):
        base = {key: value for key, value in V4_A.items() if key != "trendRules"}
        self.assertNotEqual(rule_set_content_hash(base, 4), rule_set_content_hash(base, 3))
        self.assertEqual(rule_set_content_hash(base, 3), rule_set_content_hash({**base, "trendRules": []}, 3))

    def test_trend_rules_key_requires_v4(self):
        for version in (1, 2, 3):
            with self.assertRaisesRegex(ValueError, "^trend_rules_require_v4$"):
                check_rule_set_version({**snapshot(), "trendRules": []}, version)
        check_rule_set_version(V4_A, 4)


class ReadTrendRulesTests(unittest.TestCase):
    def test_enabled_rules_only_and_shape_checked(self):
        rules = read_trend_rules(V4_A, 4)
        self.assertEqual([(rule.id, rule.threshold, rule.severity, str(rule.reference_id), rule.created_at_revision) for rule in rules],
                         [("soft:trend_robust_z-0000000a", 3.71, "warning", REFERENCE, 3)])
        self.assertEqual(read_trend_rules(V4_A, 3), ())
        for bad in ({**RULE, "id": "soft:trend-robust-z-0000000a"}, {**RULE, "kind": "other"}, {**RULE, "threshold": 0},
                    {**RULE, "threshold": 10.5}, {**RULE, "severity": "high"}, {**RULE, "referenceId": "x"},
                    {**RULE, "createdAtRevision": -1}, {**RULE, "enabled": "yes"}):
            with self.assertRaisesRegex(ValueError, "^invalid_trend_rule:"):
                read_trend_rules({"trendRules": [bad]}, 4)
        too_many = [{**RULE, "id": f"soft:trend_robust_z-0000000{index}"} for index in range(5)]
        with self.assertRaisesRegex(ValueError, "invalid_rule_set_snapshot:trendRules"):
            read_trend_rules({"trendRules": too_many}, 4)

    def test_row_pin_ignores_trend_rules(self):
        # 창 규칙이 잘못돼도 행 판정 고정은 성공하고(방법 수·k에도 세지 않음) 시계열 판정만 trend_rules_error로 멈춘다
        content = {**snapshot(), "relationRules": [], "protocolRules": [], "trendRules": [{**RULE, "threshold": 99}]}
        digest = rule_set_content_hash(content, 4)
        pinned = pin_fixed_state(FakeConn(stored=(digest, 4, content)), 1, digest, 0, None, [], active_model_set_revision=0)
        self.assertEqual((pinned.trend_rules, pinned.trend_rules_error), ((), "invalid_trend_rule:soft:trend_robust_z-0000000a"))
        good = {**content, "trendRules": [RULE]}
        digest = rule_set_content_hash(good, 4)
        pinned_good = pin_fixed_state(FakeConn(stored=(digest, 4, good)), 1, digest, 0, None, [], active_model_set_revision=0)
        self.assertEqual(pinned_good.hard_rules, pinned.hard_rules)
        self.assertEqual(pinned_good.soft_rules, pinned.soft_rules)
        self.assertEqual(len(pinned_good.trend_rules), 1)
        self.assertEqual(pinned_good.trend_rules[0].reference_id, uuid.UUID(REFERENCE))
        self.assertIn(4, state.HASH_VERSIONS)


if __name__ == "__main__":
    unittest.main()
