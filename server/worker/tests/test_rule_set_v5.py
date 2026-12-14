"""룰 세트 hash v5(프로토콜 새 형식·`protocolOptions`, rule-set.md v5)와 Detector 판독 단위 시험.

- 기준값 (v5-a)·(v5-b)의 직렬화 문자열·SHA-256은 rule-set.md v5.6에서 읽는다(값을 코드에 두지 않는다 — 문서 값이 바뀌면
  이 시험도 그 값으로 본다). 입력은 문서 문자열(정규 객체)을 저장 순서와 반대로 뒤집고 hash 밖 값(`source` 등)을 붙여
  만든다: 정규화가 정렬·빼기를 모두 해야 문서 문자열이 다시 나온다
- v1~v4 행의 새 형식 항목·`protocolOptions` 키 → `protocol_stages_require_v5`, 판독 실패 코드(v5.5)
- 시도 모듈(attempt_v04 — 모델 실행 패키지가 필요)을 import하지 않는다: 룰 세트 판독·hash만 본다
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import re
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from detector.operational_state import check_rule_set_version, pin_fixed_state, rule_set_content_hash  # noqa: E402
from detector.protocol_rules import read_protocol_options, read_protocol_rules  # noqa: E402
from detector.stage_composition import DEFAULT_AUXILIARY_SUFFIXES  # noqa: E402

RULE_SET_DOC = Path(__file__).resolve().parents[2] / "contracts" / "rule-set.md"
UNREGISTERED = "hard:unregistered-interface"
BYCODE = {"PROCESS_STATUS_F": "critical", "PROCESS_STATUS_P": "warning", "PROCESS_STATUS_Z": "warning",
          "PROCESS_STATUS_H": "info", "PROCESS_STATUS_N": "info"}


def hard(rule_id, enabled=True, severity="critical"):
    return {"id": rule_id, "enabled": enabled, "severity": severity}


# 내장 하드룰 4개(test_detection_attempt.BASE_HARD와 같은 값).
BASE_HARD = [hard("hard:count-conservation"), hard("hard:negative-duration"),
             hard("hard:process-status", severity={"byCode": BYCODE}), hard("hard:success-with-error")]


def protocol(rule_id, interface_id, paths, enabled=True, severity="warning"):
    return {"id": rule_id, "interfaceId": interface_id, "severity": severity, "enabled": enabled,
            "paths": [{"channels": list(path)} for path in paths]}


def v3(hard_rules=(), protocol_rules=()):
    return {"hardRules": list(hard_rules), "softRules": [], "relationRules": [], "protocolRules": list(protocol_rules)}


class StoredConn:
    """read_rule_set_snapshot이 읽는 저장 행 하나만 돌려준다(실제 표 경로는 integration 시험)."""

    def __init__(self, stored):
        self.stored = stored

    def cursor(self):
        return self

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False

    def execute(self, sql, params=None):
        pass

    def fetchone(self):
        return self.stored
STAGE_ENTRY = {"id": "hard:proto-0000000a", "interfaceId": "IF_A", "severity": "warning", "enabled": True,
               "stages": [{"processId": "IF_A_PR001", "dependsOn": None, "adapterType": "DB.READER", "channelId": "CH_A"},
                          {"processId": "IF_A_PR002", "dependsOn": "IF_A_PR001", "adapterType": "DB.WRITER",
                           "channelId": "CH_B"}],
               "compositions": [["IF_A_PR001", "IF_A_PR002"]], "confirmedAnomalies": []}


def doc_vectors() -> dict[str, tuple[str, str]]:
    """rule-set.md v5.6에서 기준값 이름 → (직렬화 문자열, SHA-256)."""
    text = RULE_SET_DOC.read_text(encoding="utf-8")
    section = text.split("### v5.6 ", 1)[1].split("\n## ", 1)[0]
    found = {}
    for name, body in re.findall(r"^- \((v5-[a-z])\)(.*?)(?=^- |\Z)", section, re.M | re.S):
        match = re.search(r"직렬화 문자열\([^)]*\) ``(.+?)`` → SHA-256 ``([0-9a-f]{64})``", body)
        if match:
            found[name] = (match.group(1), match.group(2))
    return found


def scrambled_input(canonical: dict) -> dict:
    """정규 객체 → 저장 순서를 모두 뒤집고 hash 밖 값을 붙인 스냅샷. protocolOptions가 기본값이면 키를 뺀다(키 없음 = 기본값)."""
    snapshot = {key: value for key, value in canonical.items() if key != "protocolOptions"}
    options = canonical["protocolOptions"]
    if options != {"auxiliarySuffixes": sorted(DEFAULT_AUXILIARY_SUFFIXES)}:
        snapshot["protocolOptions"] = {"auxiliarySuffixes": options["auxiliarySuffixes"][::-1]}
    items = []
    for item in canonical["protocolRules"][::-1]:
        changed = {**item, "source": {"kind": "draft"}, "createdAtRevision": 1, "updatedAtRevision": 2}
        if "paths" in item:
            changed["paths"] = [{"channels": channels, "source": {"kind": "draft"}} for channels in item["paths"][::-1]]
        else:
            changed["stages"] = item["stages"][::-1]
            changed["compositions"] = [combination[::-1] for combination in item["compositions"][::-1]]
            changed["confirmedAnomalies"] = item["confirmedAnomalies"][::-1]
        items.append(changed)
    snapshot["protocolRules"] = items
    return snapshot


class HashV5Vectors(unittest.TestCase):
    def test_document_vectors(self):
        vectors = doc_vectors()
        self.assertEqual(sorted(vectors), ["v5-a", "v5-b"])
        for name, (serialized, digest) in vectors.items():
            with self.subTest(vector=name):
                # 문서 문자열 자체가 그 hash이고, sort_keys 직렬화 규칙(v5.4)대로 다시 써도 같은 문자열이다.
                self.assertEqual(hashlib.sha256(serialized.encode("utf-8")).hexdigest(), digest)
                canonical = json.loads(serialized)
                self.assertEqual(json.dumps(canonical, sort_keys=True, separators=(",", ":"), ensure_ascii=False),
                                 serialized)
                snapshot = scrambled_input(canonical)
                self.assertEqual(rule_set_content_hash(snapshot, 5), digest)
                # 저장 검증을 거친 값이라 v5 행으로 읽힌다(판독 실패 없음).
                check_rule_set_version(snapshot, 5)
                rules = read_protocol_rules(snapshot["protocolRules"])
                self.assertEqual(sorted(rule.id for rule in rules),
                                 [item["id"] for item in canonical["protocolRules"]])
                self.assertEqual(sorted(read_protocol_options(snapshot, 5)),
                                 canonical["protocolOptions"]["auxiliarySuffixes"])

    def test_v5_a_omits_options_and_v5_b_has_old_format_entry(self):
        # 문서가 말한 함정이 실제 입력에 들어 있는지(키 없음 = 기본값, 이전 형식·확정 전용 항목이 함께 있음).
        vectors = {name: json.loads(serialized) for name, (serialized, _) in doc_vectors().items()}
        self.assertNotIn("protocolOptions", scrambled_input(vectors["v5-a"]))
        kinds = {("paths" in item, len(item.get("stages", ())) == 0) for item in vectors["v5-b"]["protocolRules"]}
        self.assertEqual(kinds, {(True, True), (False, True)})

    def test_protocol_options_changes_hash_and_default_equals_missing(self):
        base = v3(BASE_HARD + [hard(UNREGISTERED)], protocol_rules=[STAGE_ENTRY])
        base["trendRules"] = []
        default = {**base, "protocolOptions": {"auxiliarySuffixes": list(DEFAULT_AUXILIARY_SUFFIXES)}}
        self.assertEqual(rule_set_content_hash(base, 5), rule_set_content_hash(default, 5))
        other = {**base, "protocolOptions": {"auxiliarySuffixes": ["_STUB"]}}
        self.assertNotEqual(rule_set_content_hash(base, 5), rule_set_content_hash(other, 5))
        self.assertNotEqual(rule_set_content_hash(base, 5), rule_set_content_hash(base, 4))
        # source·감사 값은 hash 밖.
        audited = {**base, "protocolRules": [{**STAGE_ENTRY, "source": {"jobId": "x"}, "updatedAtRevision": 9}]}
        self.assertEqual(rule_set_content_hash(audited, 5), rule_set_content_hash(base, 5))

    def test_v4_rows_unchanged(self):
        # v1~v4 정규 객체는 바뀌지 않는다(이전 형식 항목만 있는 v3 행).
        content = v3(BASE_HARD + [hard(UNREGISTERED)], protocol_rules=[protocol("hard:proto-0000000a", "IF_A",
                                                                                 (("CH_A", "CH_B"),))])
        self.assertEqual(rule_set_content_hash(content, 3), rule_set_content_hash({**content}, 3))
        check_rule_set_version(content, 3)


class VersionGate(unittest.TestCase):
    def test_stage_entries_and_options_require_v5(self):
        with_stage = v3(BASE_HARD, protocol_rules=[STAGE_ENTRY])
        with_options = {**v3(BASE_HARD), "protocolOptions": {"auxiliarySuffixes": []}}
        for version in (3, 4):
            for name, content in (("stage", with_stage), ("options", with_options)):
                with self.subTest(version=version, content=name):
                    with self.assertRaisesRegex(ValueError, "^protocol_stages_require_v5$"):
                        check_rule_set_version({**content, **({"trendRules": []} if version == 4 else {})}, version)
        for version in (1, 2):
            with self.assertRaisesRegex(ValueError, "^protocol_stages_require_v5$"):
                check_rule_set_version({"hardRules": [], "softRules": [], "protocolOptions": {}}, version)
        check_rule_set_version({**with_stage, "trendRules": []}, 5)

    def test_pin_fails_closed_with_contract_codes(self):
        def pin(content, version=5):
            digest = rule_set_content_hash(content, version)
            return pin_fixed_state(StoredConn((digest, version, content)), 1, digest, 0, None, [],
                                   active_model_set_revision=0)

        base = {**v3(BASE_HARD + [hard(UNREGISTERED)], protocol_rules=[STAGE_ENTRY]), "trendRules": []}
        pinned = pin(base)
        self.assertEqual((pinned.rule_set_hash_version, pinned.auxiliary_suffixes),
                         (5, DEFAULT_AUXILIARY_SUFFIXES))
        self.assertEqual(pin({**base, "protocolOptions": {"auxiliarySuffixes": ["_X"]}}).auxiliary_suffixes, ("_X",))
        self.assertEqual(pin(v3(BASE_HARD), 3).rule_set_hash_version, 3)
        for options in ({}, {"auxiliarySuffixes": ["_X"], "other": 1}, {"auxiliarySuffixes": ["_X", "_X"]},
                        {"auxiliarySuffixes": [""]}, {"auxiliarySuffixes": [" \\N "]}, {"auxiliarySuffixes": ["x" * 33]},
                        {"auxiliarySuffixes": [f"_{n}" for n in range(17)]}, {"auxiliarySuffixes": "_X"},
                        {"auxiliarySuffixes": [1]}, []):
            with self.subTest(options=options):
                with self.assertRaisesRegex(ValueError, r"^invalid_rule_set_snapshot:protocolOptions$"):
                    pin({**base, "protocolOptions": options})
        # 꺼진 새 형식 항목도 판독한다.
        broken = {**STAGE_ENTRY, "enabled": False, "compositions": [["IF_A_PR009"]]}
        with self.assertRaisesRegex(ValueError, r"^invalid_protocol_rule:hard:proto-0000000a$"):
            pin({**base, "protocolRules": [broken]})


class StageEntryReading(unittest.TestCase):
    def test_shape_violations_fail_closed(self):
        stage = STAGE_ENTRY["stages"][0]
        cases = {
            "paths and stages": {**STAGE_ENTRY, "paths": [{"channels": ["CH_A"]}]},
            "neither": {key: value for key, value in STAGE_ENTRY.items() if key != "stages"},
            "no compositions key": {key: value for key, value in STAGE_ENTRY.items() if key != "compositions"},
            "no confirmed key": {key: value for key, value in STAGE_ENTRY.items() if key != "confirmedAnomalies"},
            "stage extra key": {**STAGE_ENTRY, "stages": [{**stage, "x": 1}, STAGE_ENTRY["stages"][1]]},
            "stage absent value": {**STAGE_ENTRY, "stages": [{**stage, "channelId": " \\N"}, STAGE_ENTRY["stages"][1]]},
            "stage too long": {**STAGE_ENTRY, "stages": [{**stage, "adapterType": "A" * 513},
                                                         STAGE_ENTRY["stages"][1]]},
            "stage NUL": {**STAGE_ENTRY, "stages": [{**stage, "adapterType": "A\x00"}, STAGE_ENTRY["stages"][1]]},
            "depends NONE string": {**STAGE_ENTRY, "stages": [{**stage, "dependsOn": " NONE\t"},
                                                              STAGE_ENTRY["stages"][1]]},
            "duplicate processId": {**STAGE_ENTRY, "stages": [stage, stage], "compositions": [["IF_A_PR001"]]},
            "unknown member": {**STAGE_ENTRY, "compositions": [["IF_A_PR001", "IF_A_PR009"]]},
            "empty combination": {**STAGE_ENTRY, "compositions": [[]]},
            "duplicate member": {**STAGE_ENTRY, "compositions": [["IF_A_PR001", "IF_A_PR001"]]},
            "same combination twice": {**STAGE_ENTRY, "compositions": [["IF_A_PR001", "IF_A_PR002"],
                                                                       ["IF_A_PR002", "IF_A_PR001"]]},
            "stages without compositions": {**STAGE_ENTRY, "compositions": []},
            "empty entry": {**STAGE_ENTRY, "stages": [], "compositions": []},
            "confirmed only with compositions": {**STAGE_ENTRY, "stages": [], "confirmedAnomalies": ["k"]},
            "confirmed duplicate": {**STAGE_ENTRY, "confirmedAnomalies": ["k", "k"]},
            "confirmed empty string": {**STAGE_ENTRY, "confirmedAnomalies": [""]},
            "confirmed too long": {**STAGE_ENTRY, "confirmedAnomalies": ["k" * 16385]},
            "too many stages": {**STAGE_ENTRY, "stages": [{**stage, "processId": f"P{n}"} for n in range(65)],
                                "compositions": [["P0"]]},
            "too many compositions": {**STAGE_ENTRY, "stages": [{**stage, "processId": f"P{n}"} for n in range(65)][:64],
                                      "compositions": [["P0"]] + [["P0", f"P{n}"] for n in range(1, 64)] + [["P1"]]},
        }
        for name, item in cases.items():
            with self.subTest(name=name):
                with self.assertRaisesRegex(ValueError, r"^invalid_protocol_rule:hard:proto-0000000a$"):
                    read_protocol_rules([item])

    def test_valid_entries(self):
        [rule] = read_protocol_rules([STAGE_ENTRY])
        self.assertEqual((rule.stage_format, rule.method_version, rule.paths), (True, "protocol-stages-v1", None))
        self.assertEqual(rule.registered()["IF_A_PR002"], ("IF_A_PR001", "DB.WRITER", "CH_B"))
        self.assertEqual(rule.compositions, frozenset({frozenset({"IF_A_PR001", "IF_A_PR002"})}))
        confirmed_only = {**STAGE_ENTRY, "stages": [], "compositions": [], "confirmedAnomalies": ["any text"]}
        [rule] = read_protocol_rules([confirmed_only])
        self.assertEqual((rule.stages, rule.confirmed_anomalies), ((), frozenset({"any text"})))
        # 이전 형식 항목과 섞여도 인터페이스·id 유일 규칙은 같다.
        old = protocol("hard:proto-0000000b", "IF_B", (("CH_A",),))
        self.assertEqual([rule.method_version for rule in read_protocol_rules([STAGE_ENTRY, old])],
                         ["protocol-stages-v1", "protocol-path-v1"])
        with self.assertRaisesRegex(ValueError, "^invalid_protocol_rule:hard:proto-0000000b$"):
            read_protocol_rules([STAGE_ENTRY, {**old, "interfaceId": "IF_A"}])


if __name__ == "__main__":
    unittest.main()
