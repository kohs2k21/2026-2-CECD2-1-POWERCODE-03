"""프로토콜 새 형식(단계 구성 비교, protocol-rules.md 11~19절) Detector 판정 단위 시험.

- 공용 벡터(contracts/protocol-stage-vectors.json — Trainer 초안 집계와 같은 구성 만들기)의 모든 사례를 행 정순·역순으로
  판정까지 돌린다(구성 만들기·PROCESS_COUNT·결과·보류 사유·단계 상태)
- 비교 1~7·처음 보는 인터페이스(v5 갈래·v1~v4 갈래)·review v2 모양·evidence
DB 없이 관계 입력(RelationInputs)을 직접 만든다. 시도 모듈(attempt_v04 — 모델 실행 패키지가 필요)은 import하지 않는다 —
계획 → 방법 실행 → evidence 조립은 test_protocol_stages_assembly.py.
"""
from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timezone
import json
from pathlib import Path
import sys
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from detector import protocol_rules  # noqa: E402
from detector import stage_composition as sc  # noqa: E402
from detector.hard_rules import UNREGISTERED_INTERFACE  # noqa: E402
from detector.protocol_rules import (judge_protocol, read_protocol_rules, stage_statuses,  # noqa: E402
                                     unregistered_method_version, unregistered_reviews)
from detector.relation_graph import process_id  # noqa: E402
from detector.relation_inputs import RelationInputs  # noqa: E402

VECTORS = Path(__file__).resolve().parents[2] / "contracts" / "protocol-stage-vectors.json"
PROTO, OTHER = "hard:proto-0000000a", "hard:proto-0000000b"
OBS = ["00000000-0000-4000-8000-0000000000%02d" % n for n in range(2, 12)]
REVIEW_KINDS = ("stage_changed", "combination_new", "interface_new")
READ_AT = datetime(2026, 12, 14, tzinfo=timezone.utc)
FOCUS = "00000000-0000-4000-8000-000000000001"
TX_OBS = "00000000-0000-4000-8000-000000000090"


def tx_row(status="S", code="0000"):
    return {"observationId": TX_OBS, "revisionNo": "2", "retryCount": "0", "transactionId": "TX-1",
            "interfaceId": "IF_A", "channelId": "CH_A", "endChannelId": "CH_B", "status": status,
            "responseCode": code}


def inputs(transaction=None, *, executions=None, ambiguous=False, processes=(), truncated=False):
    """test_relation_decision.inputs와 같은 모양(거래 행 실행이 있으면 도착 확정)."""
    executions = (1 if transaction else 0) if executions is None else executions
    return RelationInputs(read_at=READ_AT, source_id="00000000-0000-4000-8000-0000000000aa",
                          focus_observation_id=FOCUS, focus_transaction_id="TX-1",
                          transaction_executions=executions, transaction=transaction, transaction_ambiguous=ambiguous,
                          transaction_confirmed=executions >= 1, processes=tuple(processes), messages=(),
                          processes_truncated=truncated, messages_truncated=False)


def protocol(rule_id, interface_id, paths, enabled=True, severity="warning"):
    """이전 형식 항목(test_detection_attempt.protocol과 같은 모양)."""
    return {"id": rule_id, "interfaceId": interface_id, "severity": severity, "enabled": enabled,
            "paths": [{"channels": list(path)} for path in paths]}


def stage(process_id, depends, adapter="DB.READER", channel="CH_A", *, observation=None, focus=False,
          end="2026-01-01 00:00:01", retry="0"):
    return {"observationId": observation or OBS[0], "executionId": None, "revisionNo": "1", "transactionId": "TX-1",
            "transactionObservationId": None, "processId": process_id, "dependsOn": depends, "status": "S",
            "responseCode": "0000", "totalCount": "1", "retryCount": retry, "channelId": channel,
            "adapterType": adapter, "processHubId": None, "focus": focus, "startTimeRaw": "2026-01-01 00:00:00",
            "endTimeRaw": end}


def two_stages(*, second_adapter="DB.WRITER", extra=()):
    """IF_A_PR001(시작, DB.READER, CH_A) → IF_A_PR002(DB.WRITER, CH_B), 판정 = PR002(가장 늦게 끝남)."""
    return [stage("IF_A_PR001", "NONE", observation=OBS[0]),
            *extra,
            stage("IF_A_PR002", "IF_A_PR001", second_adapter, "CH_B", observation=FOCUS, focus=True,
                  end="2026-01-01 00:00:09")]


def stage_entry(*, rule_id=PROTO, interface="IF_A", severity="warning", enabled=True, compositions=None,
                confirmed=(), stages=None):
    stages = stages if stages is not None else [
        {"processId": "IF_A_PR001", "dependsOn": None, "adapterType": "DB.READER", "channelId": "CH_A"},
        {"processId": "IF_A_PR002", "dependsOn": "IF_A_PR001", "adapterType": "DB.WRITER", "channelId": "CH_B"}]
    return {"id": rule_id, "interfaceId": interface, "severity": severity, "enabled": enabled, "stages": stages,
            "compositions": compositions if compositions is not None else [[item["processId"] for item in stages]],
            "confirmedAnomalies": list(confirmed)}


def tx(count="2", **fields):
    return {**tx_row("S", "0000"), "processCount": count, **fields}


class SharedVectors(unittest.TestCase):
    """공용 벡터 전 사례: 구성 만들기(Trainer와 같은 함수)와 판정 결과(14·15절)."""

    @classmethod
    def setUpClass(cls):
        cls.document = json.loads(VECTORS.read_text(encoding="utf-8"))

    def test_reason_orders_and_process_count_values(self):
        document = self.document
        self.assertEqual(document["reasonOrder"], list(sc.BUILD_REASONS))
        self.assertEqual(document["draftReasonOrder"], [*sc.BUILD_REASONS, *sc.COUNT_REASONS])
        for text, expected in document["processCountValues"]:
            with self.subTest(text=text):
                self.assertEqual(sc.parse_process_count(text), expected)
        for texts, expected in document["processCountFromExecutions"]:
            with self.subTest(texts=texts):
                self.assertEqual(sc.process_count_from_executions(texts), expected)

    def test_cases_forward_and_reversed(self):
        document = self.document
        for case in document["cases"]:
            rows = [{**dict(zip(document["processColumns"], values)), "observationId": f"o{n:03d}",
                     "transactionId": "TX-1", "focus": n == len(case["processes"]) - 1}
                    for n, values in enumerate(case["processes"])]
            entries = [protocol(OTHER, "IF_OTHER", (("CH_X",),))]  # 기능 켜짐(항목 없음 사례도 판정하게)
            if case["entry"] is not None:
                entries.append({"id": PROTO, "interfaceId": "IF_V", "severity": "critical", "enabled": True,
                                **case["entry"]})
            rules = read_protocol_rules(entries)
            entry = next((rule for rule in rules if rule.id == PROTO), None)
            for order in (rows, rows[::-1]):
                with self.subTest(case=case["name"], reversed=order is not rows):
                    relation_inputs = inputs(tx(case["processCount"], interfaceId="IF_V"), processes=order,
                                             truncated=case["truncated"])
                    outcome = judge_protocol(rules, "warning", relation_inputs, rule_set_revision=7, hash_version=5,
                                             auxiliary_suffixes=tuple(case["auxiliarySuffixes"]))
                    self.check_case(case["expected"], entry, relation_inputs, outcome)

    def check_case(self, expected, entry, relation_inputs, outcome):
        composition = outcome.composition
        self.assertEqual((composition.reason, list(composition.auxiliary),
                          [item.process_id for item in composition.stages], composition.key,
                          relation_inputs.process_count, sc.count_reason(composition, relation_inputs.process_count)),
                         (expected["reason"], expected["auxiliary"], expected["countedStages"],
                          expected["compositionKey"], expected["processCountValue"], expected["draftReason"]))
        [(method_id, method)] = outcome.methods
        self.assertEqual(method_id, PROTO if entry is not None else UNREGISTERED_INTERFACE)
        self.assertEqual(method["methodVersion"],
                         "protocol-stages-v1" if entry is not None else "unregistered-interface-v2")
        review = outcome.review
        if expected["outcome"] == "hold":
            self.assertEqual((method["status"], method["anomalous"], method["cause"], method["evidence"], review),
                             ("not_ready", None, sc.REASON_CAUSES[expected["holdReason"]],
                              [{"reason": expected["holdReason"]}], None))
        else:
            kind = expected["outcome"] if expected["outcome"] in REVIEW_KINDS else None
            hit = expected["outcome"] == "confirmed_anomaly"
            self.assertEqual((method["status"], method["anomalous"], method["code"], method["severity"]),
                             ("succeeded", hit, "PROTO_STAGES_CONFIRMED_ANOMALY" if hit else None,
                              "critical" if hit else None))
            self.assertEqual(method["evidence"], [{
                "interfaceMatched": entry is not None, "review": kind, "compositionKey": expected["compositionKey"],
                "steps": [process_id("TX-1", value) for value in expected["countedStages"]],
                "auxiliarySteps": [process_id("TX-1", value) for value in expected["auxiliary"]]}])
            self.assertEqual(None if review is None else (review["version"], review["kind"]),
                             None if kind is None else (2, kind))
        statuses = {item["processId"]: item["status"] for item in review["stages"]} if review else \
            stage_statuses(entry, composition.stages) if entry is not None else {}
        self.assertEqual(statuses, expected["stageStatus"])


class Comparison(unittest.TestCase):
    """14절 비교 순서와 review v2(17절)·evidence(16절) 모양."""

    def judge(self, rules, relation_inputs, *, hash_version=5, level="warning", suffixes=sc.DEFAULT_AUXILIARY_SUFFIXES):
        return judge_protocol(read_protocol_rules(rules), level, relation_inputs, rule_set_revision=7,
                              hash_version=hash_version, auxiliary_suffixes=suffixes)

    def test_known_composition_is_normal_without_review(self):
        outcome = self.judge([stage_entry()], inputs(tx(), processes=two_stages()))
        [(_, method)] = outcome.methods
        self.assertEqual((method["status"], method["anomalous"], method["methodVersion"], outcome.review),
                         ("succeeded", False, "protocol-stages-v1", None))
        self.assertEqual(method["evidence"], [{
            "interfaceMatched": True, "review": None,
            "compositionKey": "IF_A_PR001::DB.READER:CH_A|IF_A_PR002:IF_A_PR001:DB.WRITER:CH_B",
            "steps": ["process:TX-1:IF_A_PR001", "process:TX-1:IF_A_PR002"], "auxiliarySteps": []}])

    def test_stage_changed_review_v2_shape(self):
        rows = two_stages(second_adapter="DB.UPDATER", extra=[stage("IF_A_PR001_STUB", "IF_A_PR001",
                                                                    observation=OBS[1])])
        outcome = self.judge([stage_entry()], inputs(tx(), processes=rows))
        [(_, method)] = outcome.methods
        self.assertEqual((method["anomalous"], method["evidence"][0]["review"],
                          method["evidence"][0]["auxiliarySteps"]),
                         (False, "stage_changed", ["process:TX-1:IF_A_PR001_STUB"]))
        self.assertEqual(outcome.review, {
            "version": 2, "kind": "stage_changed", "level": "review", "interfaceId": "IF_A", "protocolRuleId": PROTO,
            "ruleSetRevision": 7, "transactionObservationId": TX_OBS,
            "compositionKey": "IF_A_PR001::DB.READER:CH_A|IF_A_PR002:IF_A_PR001:DB.UPDATER:CH_B",
            "stages": [{"processId": "IF_A_PR001", "dependsOn": None, "adapterType": "DB.READER", "channelId": "CH_A",
                        "status": "known"},
                       {"processId": "IF_A_PR002", "dependsOn": "IF_A_PR001", "adapterType": "DB.UPDATER",
                        "channelId": "CH_B", "status": "changed",
                        "registered": {"dependsOn": "IF_A_PR001", "adapterType": "DB.WRITER", "channelId": "CH_B"}}],
            "auxiliary": ["IF_A_PR001_STUB"], "processCount": 2, "stagesReason": None})

    def test_order_of_cases(self):
        both = stage_entry(compositions=[["IF_A_PR001", "IF_A_PR002"], ["IF_A_PR001"]])
        known_key = "IF_A_PR001::DB.READER:CH_A|IF_A_PR002:IF_A_PR001:DB.WRITER:CH_B"
        changed = two_stages(second_adapter="DB.UPDATER")
        changed_key = "IF_A_PR001::DB.READER:CH_A|IF_A_PR002:IF_A_PR001:DB.UPDATER:CH_B"
        only_first = [stage("IF_A_PR001", "NONE", observation=FOCUS, focus=True)]
        cases = [
            # 1: 확정 이상은 단계 상태·행 수보다 먼저(위험도 = 항목 severity).
            ("confirmed", stage_entry(confirmed=[changed_key], severity="info"), changed, "5", ("T", None)),
            # 2: 단계 변경이 행 빠짐보다 먼저.
            ("changed before incomplete", stage_entry(), changed, "3", ("N", "stage_changed")),
            # 3: PROCESS_COUNT 없음 + 모르는 조합 → 보류, 아는 조합이면 계속.
            ("count absent unknown", stage_entry(), only_first, None, ("hold", "process_count_absent")),
            ("count absent known", both, only_first, None, ("N", None)),
            # 4·5: 행 수 대조.
            ("incomplete", stage_entry(), only_first, "2", ("hold", "stages_incomplete")),
            ("mismatch", stage_entry(), two_stages(), "1", ("hold", "process_count_mismatch")),
            # 6: 새 조합(단계는 모두 아는 정의).
            ("combination new", stage_entry(), only_first, "1", ("N", "combination_new")),
            # 7: 정상.
            ("normal", stage_entry(), two_stages(), "2.0", ("N", None)),
            ("confirmed key differs", stage_entry(confirmed=[known_key + "|x"]), two_stages(), "2", ("N", None)),
        ]
        for name, rule, rows, count, expected in cases:
            with self.subTest(name=name):
                outcome = self.judge([rule], inputs(tx(count), processes=rows))
                [(_, method)] = outcome.methods
                if expected[0] == "hold":
                    got = ("hold", method["evidence"][0]["reason"])
                else:
                    got = ("T" if method["anomalous"] else "N", method["evidence"][0]["review"])
                self.assertEqual(got, expected)
                if name == "confirmed":
                    self.assertEqual((method["code"], method["severity"], outcome.review),
                                     ("PROTO_STAGES_CONFIRMED_ANOMALY", "info", None))
                if expected[1] == "combination_new":
                    self.assertEqual((outcome.review["level"], outcome.review["stages"][0]["status"]),
                                     ("info", "known"))

    def test_confirmed_only_entry(self):
        key = "IF_A_PR001::DB.READER:CH_A|IF_A_PR002:IF_A_PR001:DB.WRITER:CH_B"
        rule = stage_entry(stages=[], compositions=[], confirmed=[key])
        hit = self.judge([rule], inputs(tx(), processes=two_stages()))
        self.assertTrue(hit.methods[0][1]["anomalous"])
        # 다른 구성이면 모든 단계가 new → 확인 필요(N).
        other = self.judge([rule], inputs(tx(), processes=two_stages(second_adapter="X")))
        self.assertEqual((other.methods[0][1]["anomalous"], other.review["kind"],
                          [item["status"] for item in other.review["stages"]]), (False, "stage_changed", ["new", "new"]))

    def test_build_reason_holds_with_stage_causes(self):
        broken = two_stages()
        broken[0] = {**broken[0], "dependsOn": " \\N"}
        outcome = self.judge([stage_entry()], inputs(tx(), processes=broken))
        [(_, method)] = outcome.methods
        self.assertEqual((method["status"], method["cause"], method["evidence"], outcome.review),
                         ("not_ready", "input_missing", [{"reason": "depend_process_id_missing"}], None))

    def test_auxiliary_suffixes_come_from_snapshot(self):
        rows = two_stages(extra=[stage("IF_A_PR003_GW", "IF_A_PR002", observation=OBS[1])])
        normal = self.judge([stage_entry()], inputs(tx(), processes=rows))
        self.assertIsNone(normal.review)
        no_suffix = self.judge([stage_entry()], inputs(tx(), processes=rows), suffixes=())
        self.assertEqual((no_suffix.review["kind"], no_suffix.review["auxiliary"]), ("stage_changed", []))

    def test_disabled_entry_and_transaction_gates_are_unchanged(self):
        rules = [stage_entry(enabled=False), protocol(OTHER, "IF_B", (("CH_A",),))]
        outcome = self.judge(rules, inputs(tx(), processes=two_stages()))
        self.assertEqual((outcome.methods, [item["reason"] for item in outcome.notes]), ((), ["protocol_disabled"]))
        deferred = self.judge([stage_entry()], inputs(None, processes=two_stages()))
        self.assertEqual([item["result"] for item in deferred.notes], ["deferred_to_transaction"])
        not_last = two_stages()
        not_last[1] = {**not_last[1], "endTimeRaw": "2026-01-01 00:00:00"}
        self.assertEqual(self.judge([stage_entry()], inputs(tx(), processes=not_last)).methods, ())

    def test_ambiguous_transaction_row_uses_common_values(self):
        unknown = inputs(None, executions=2, ambiguous=True, processes=two_stages())
        common = replace(unknown, common_interface_id="IF_A", common_process_count=2)
        outcome = self.judge([stage_entry()], common)
        self.assertEqual((outcome.methods[0][1]["anomalous"], outcome.review), (False, None))
        changed = replace(common, processes=tuple(two_stages(second_adapter="X")))
        review = self.judge([stage_entry()], changed).review
        self.assertEqual((review["transactionObservationId"], review["processCount"]), (None, 2))
        held = self.judge([stage_entry()], replace(common, common_process_count=None,
                                                    processes=(two_stages()[0] | {"focus": True},)))
        self.assertEqual(held.methods[0][1]["evidence"], [{"reason": "process_count_absent"}])


class UnregisteredInterface(unittest.TestCase):
    """15절 갈래: v5 → N + review interface_new, v1~v4 → 4.1 표 그대로."""

    def judge(self, relation_inputs, hash_version, *, level="warning"):
        return judge_protocol(read_protocol_rules([stage_entry()]), level, relation_inputs, rule_set_revision=7,
                              hash_version=hash_version)

    def test_single_branch(self):
        self.assertEqual([unregistered_reviews(version) for version in (None, 1, 2, 3, 4, 5, 6)],
                         [False, False, False, False, False, True, True])
        self.assertEqual([unregistered_method_version(version) for version in (4, 5)],
                         ["unregistered-interface-v1", "unregistered-interface-v2"])

    def test_v5_interface_new(self):
        outcome = self.judge(inputs(tx("3", interfaceId="IF_N"), processes=two_stages()), 5)
        [(method_id, method)] = outcome.methods
        self.assertEqual((method_id, method["status"], method["anomalous"], method["methodVersion"]),
                         (UNREGISTERED_INTERFACE, "succeeded", False, "unregistered-interface-v2"))
        self.assertEqual(method["evidence"][0]["interfaceMatched"], False)
        self.assertEqual(outcome.review, {
            "version": 2, "kind": "interface_new", "level": "review", "interfaceId": "IF_N", "protocolRuleId": None,
            "ruleSetRevision": 7, "transactionObservationId": TX_OBS,
            "compositionKey": "IF_A_PR001::DB.READER:CH_A|IF_A_PR002:IF_A_PR001:DB.WRITER:CH_B",
            "stages": [{"processId": "IF_A_PR001", "dependsOn": None, "adapterType": "DB.READER", "channelId": "CH_A",
                        "status": "new"},
                       {"processId": "IF_A_PR002", "dependsOn": "IF_A_PR001", "adapterType": "DB.WRITER",
                        "channelId": "CH_B", "status": "new"}],
            "auxiliary": [], "processCount": 3, "stagesReason": None})

    def test_v5_not_built_and_truncated(self):
        broken = two_stages()
        broken[1] = {**broken[1], "adapterType": None}
        outcome = self.judge(inputs(tx(interfaceId="IF_N"), processes=broken), 5)
        self.assertEqual((outcome.methods[0][1]["anomalous"], outcome.review["stages"], outcome.review["compositionKey"],
                          outcome.review["stagesReason"]), (False, [], None, "stage_value_absent"))
        held = self.judge(inputs(tx(interfaceId="IF_N"), processes=two_stages(), truncated=True), 5)
        self.assertEqual((held.methods[0][1]["status"], held.methods[0][1]["methodVersion"],
                          held.methods[0][1]["evidence"], held.review),
                         ("not_ready", "unregistered-interface-v2", [{"reason": "graph_truncated"}], None))
        absent = self.judge(inputs(tx(interfaceId=" "), processes=two_stages()), 5)
        self.assertEqual((absent.methods[0][1]["methodVersion"], absent.methods[0][1]["evidence"]),
                         ("unregistered-interface-v2", [{"reason": "interface_absent"}]))

    def test_v4_and_unknown_version_keep_anomaly(self):
        for version in (None, 3, 4):
            with self.subTest(version=version):
                outcome = self.judge(inputs(tx(interfaceId="IF_N"), processes=two_stages()), version)
                method = outcome.methods[0][1]
                self.assertEqual((method["anomalous"], method["code"], method["methodVersion"], outcome.review["version"],
                                  outcome.review["kind"]),
                                 (True, "PROTO_INTERFACE_UNREGISTERED", "unregistered-interface-v1", 1,
                                  "interface_unregistered"))

    def test_reverting_the_branch_restores_v4_behaviour(self):
        # 되돌릴 때 이 갈래만 바꾼다: 갈래가 False면 v5 행에서도 4.1 표(T + review v1, methodVersion v1)다.
        with mock.patch.object(protocol_rules, "unregistered_reviews", lambda version: False):
            outcome = self.judge(inputs(tx(interfaceId="IF_N"), processes=two_stages()), 5)
        method = outcome.methods[0][1]
        self.assertEqual((method["anomalous"], method["methodVersion"], outcome.review["version"]),
                         (True, "unregistered-interface-v1", 1))


if __name__ == "__main__":
    unittest.main()
