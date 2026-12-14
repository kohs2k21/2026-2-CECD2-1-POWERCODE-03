"""프로토콜 새 형식 판정 조립 단위 시험: 룰 세트 v5 행 고정 → 계획 → 방법 실행(attempt_v04._tasks) → evidence 조립.

review v2를 최종 결과(정상)에 붙이는지, 시간 초과·슬롯 부족이면 빼는지, 확정 이상 위험도 대조, v5 미등록 인터페이스의
methodVersion(시간 초과 결과 포함), v5 행의 이전 형식 항목 불변을 본다. 판정 함수 자체는 test_protocol_stages.py.
"""
from __future__ import annotations

from pathlib import Path
import sys
import unittest
import uuid

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from detector import attempt_v04  # noqa: E402
from detector.evidence_v4 import build_evidence  # noqa: E402
from detector.hard_rules import UNREGISTERED_INTERFACE, unresolved_hard_result  # noqa: E402
from detector.method_results import with_elapsed  # noqa: E402
from detector.operational_state import pin_operational_state  # noqa: E402
from detector.relation_plan import plan_relations  # noqa: E402
from test_detection_attempt import BASE_HARD, FakeConn, hard, protocol, v3  # noqa: E402
from test_protocol_stages import PROTO, stage_entry, two_stages, tx  # noqa: E402
from test_relation_decision import FOCUS, POLICY, READ_AT, REVISIONS, inputs, run  # noqa: E402


def v5_state(entries, *, unregistered="warning", options=None):
    content = {**v3(BASE_HARD + ([hard(UNREGISTERED_INTERFACE, True, unregistered)] if unregistered else []),
                    protocol_rules=entries), "trendRules": []}
    if options is not None:
        content["protocolOptions"] = {"auxiliarySuffixes": list(options)}
    return pin_operational_state(FakeConn(content=content, version=5))


def evidence_of(state, result, methods):
    return build_evidence(POLICY, methods, REVISIONS, state.hard_rules, source_id=uuid.uuid4(), telemetry={},
                          observation={"id": FOCUS, "revisionNo": 1, "inputAsOf": READ_AT.isoformat()},
                          input_manifest_hash="b" * 64, evaluated_hard_ids=result.hard_ids,
                          relation=result.evidence_fields())


class Assembly(unittest.TestCase):
    """룰 세트 v5 행을 고정해 계획 → 방법 실행 → evidence 조립까지."""

    def test_review_v2_is_attached_to_normal_result(self):
        state = v5_state([stage_entry()])
        result = plan_relations(state, inputs(tx(), processes=two_stages(second_adapter="X")), {})
        methods = run(state, result)
        evidence = evidence_of(state, result, methods)
        method = next(item for item in evidence["methodResults"] if item["methodId"] == PROTO)
        self.assertEqual((method["methodVersion"], method["anomalous"]), ("protocol-stages-v1", False))
        self.assertEqual(evidence["composite"]["grade"], "normal")
        self.assertEqual((evidence["protocolReview"]["version"], evidence["protocolReview"]["kind"]),
                         (2, "stage_changed"))
        # 최종 결과가 시간 초과·슬롯 부족이면 review를 두지 않는다(17절).
        for cause in ("timeout", "capacity"):
            with self.subTest(cause=cause):
                unresolved = with_elapsed(unresolved_hard_result(PROTO, cause, method_version="protocol-stages-v1"),
                                          3000.0)
                replaced = [unresolved if item["methodId"] == PROTO else item for item in methods]
                self.assertNotIn("protocolReview", evidence_of(state, result, replaced))

    def test_confirmed_anomaly_grade_and_severity_check(self):
        key = "IF_A_PR001::DB.READER:CH_A|IF_A_PR002:IF_A_PR001:DB.WRITER:CH_B"
        state = v5_state([stage_entry(confirmed=[key], severity="critical")])
        result = plan_relations(state, inputs(tx(), processes=two_stages()), {})
        evidence = evidence_of(state, result, run(state, result))
        self.assertEqual((evidence["composite"]["grade"], evidence["composite"]["basisMethods"]),
                         ("anomaly", [PROTO]))
        self.assertNotIn("protocolReview", evidence)

    def test_v5_unregistered_interface_is_normal_with_review(self):
        state = v5_state([stage_entry()], unregistered="critical")
        self.assertEqual(state.rule_set_hash_version, 5)
        result = plan_relations(state, inputs(tx(interfaceId="IF_N"), processes=two_stages()), {})
        self.assertIn(UNREGISTERED_INTERFACE, result.hard_ids)
        methods = run(state, result)
        evidence = evidence_of(state, result, methods)
        method = next(item for item in evidence["methodResults"] if item["methodId"] == UNREGISTERED_INTERFACE)
        self.assertEqual((method["methodVersion"], method["anomalous"], evidence["composite"]["grade"]),
                         ("unregistered-interface-v2", False, "normal"))
        self.assertEqual(evidence["protocolReview"]["kind"], "interface_new")
        # 시간 초과 결과의 methodVersion도 같은 갈래(v5 = v2)로 남는다(attempt_v04._tasks).
        [task] = [task for task in attempt_v04._tasks(state, [], {}, None, result)
                  if task.method_id == UNREGISTERED_INTERFACE]
        self.assertEqual(task.unresolved("timeout")["methodVersion"], "unregistered-interface-v2")

    def test_old_format_entry_in_v5_row_is_unchanged(self):
        state = v5_state([protocol(PROTO, "IF_A", (("CH_A",),))])
        result = plan_relations(state, inputs(tx(), processes=two_stages()), {})
        evidence = evidence_of(state, result, run(state, result))
        method = next(item for item in evidence["methodResults"] if item["methodId"] == PROTO)
        self.assertEqual((method["methodVersion"], method["anomalous"], method["code"]),
                         ("protocol-path-v1", True, "PROTO_PATH_UNMATCHED"))
        self.assertEqual((evidence["protocolReview"]["version"], evidence["protocolReview"]["kind"]),
                         (1, "path_unmatched"))


if __name__ == "__main__":
    unittest.main()
