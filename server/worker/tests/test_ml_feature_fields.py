"""ML 입력 변수 선택 목록과 세트 등록 hash 시험 벡터(trainer-service.md 입력 변수 세트 등록 규칙).

- 커밋된 두 JSON이 생성기와 같고, 목록의 모든 식이 실행 계약을 통과·계산된다.
- 벡터의 hash는 생성기와 별개로 hashlib로 다시 계산해 `trainer.catalog` 등록 함수와 같은지 본다(DB 없음).
"""
from __future__ import annotations

import hashlib
import json
import sys
import unittest
from decimal import Decimal
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from feature_fit import fit_features, requires_fit, transform
from feature_runtime import GROUP_RATIO_FIXED, calculate_features, validate_definitions
from methods.registry import SOFT_RULE_FIELDS_BY_ID
from trainer import catalog, feature_fields

FIELDS_DOC = json.loads(feature_fields.FIELDS_PATH.read_text(encoding="utf-8"))
VECTORS_DOC = json.loads(feature_fields.VECTORS_PATH.read_text(encoding="utf-8"))
ROW = {"total_count": "10", "success_count": "9", "error_count": "1", "retry_count": "0",
       "start_time_raw": "2026-01-01T00:00:00", "end_time_raw": "2026-01-01T00:00:01.250",
       "adapter_type": "HTTP", "process_id": "P1"}
# 계약 고정값: 바뀌면 API 직접 등록과 이미 등록된 세트의 재사용이 깨진다(v2 목록의 6개 전부).
ALL_SIX_CONTENT_HASH = "1259a91352d5a444cdea9a233d9a240ac9b630c8982a396f6a19c950842fc666"
# v1에서 그대로 남은 필드는 v1 목록과 같은 식 hash·세트 hash를 낸다(v1 생성기 값 — 이미 등록된 세트·변수 버전 재사용).
V1_SINGLE_COUNT_CONTENT_HASH = "285ffb400a4563d8ed693ee62ff93ff687198e6129a2db12c449e5c2e8a41613"
V1_ERROR_RATIO_EXPRESSION_HASH = "dc9013757f8ccf0883b47994cb04ddc9f5106160b4e8f8455d9badfbb38676a2"


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"))


class FieldCatalogTests(unittest.TestCase):
    def test_committed_json_matches_generator(self):
        self.assertEqual(FIELDS_DOC, feature_fields.build_fields_document(), "python -m trainer.feature_fields --write 로 재생성 필요")
        self.assertEqual(VECTORS_DOC, feature_fields.build_vectors_document(), "python -m trainer.feature_fields --write 로 재생성 필요")
        self.assertEqual(feature_fields.main(["--check"]), 0)

    def test_fixed_order_names_and_registry_sources(self):
        self.assertEqual(FIELDS_DOC["version"], "ml-feature-fields-v2")
        keys = [item["key"] for item in FIELDS_DOC["fields"]]
        self.assertEqual(keys, ["total_count", "success_count", "error_count", "retry_count", "elapsed_key_ratio", "error_ratio"])
        ratio = next(item for item in FIELDS_DOC["fields"] if item["key"] == "elapsed_key_ratio")
        self.assertEqual((ratio["displayName"], ratio["unit"]), ("처리 시간(키 평소 대비 배수)", "ratio"))
        expression = ratio["expression"]
        self.assertEqual({key: expression[key] for key in GROUP_RATIO_FIXED}, GROUP_RATIO_FIXED)
        self.assertEqual(expression["op"], "group_ratio")
        self.assertEqual(expression["value"]["ast"], SOFT_RULE_FIELDS_BY_ID["elapsed_ms"].source["ast"])
        self.assertEqual(expression["value"]["provenance"], {"source": "ml-feature-fields-v2", "field": "elapsed_key_ratio"})
        self.assertTrue(requires_fit(expression))
        self.assertIn("END_TIME", ratio["note"])
        for item in FIELDS_DOC["fields"]:
            if item["key"] == "elapsed_key_ratio":
                continue
            registry = SOFT_RULE_FIELDS_BY_ID[item["key"]]
            self.assertEqual((item["displayName"], item["unit"]), (registry.display_name, registry.unit))
            expression = item["expression"]
            if expression["op"] == "field":
                self.assertEqual(expression, {"op": "field", "field": "P." + item["key"]})
            else:
                self.assertEqual(expression["ast"], registry.source["ast"])
                self.assertEqual(expression["provenance"], {"source": "ml-feature-fields-v1", "field": item["key"]})
                self.assertEqual((expression["outputType"], expression["unit"]), (registry.value_type, registry.unit))
            self.assertFalse(requires_fit(expression))

    def test_every_field_validates_and_evaluates(self):
        definitions = [{"name": item["key"], "expression": item["expression"]} for item in FIELDS_DOC["fields"]]
        validate_definitions(definitions)
        # 키 중앙값 500ms(학습 행 2개: 250·750) → 1250 / 500 = 2.5
        train = [{"raw": {**ROW, "end_time_raw": end}, "label": None}
                 for end in ("2026-01-01T00:00:00.250", "2026-01-01T00:00:00.750")]
        state = fit_features(definitions, train, snapshot_id="fixture")
        values, missing = transform(definitions, ROW, state)
        self.assertEqual(missing, [])
        self.assertEqual({key: Decimal(value) for key, value in values.items()},
                         {"total_count": 10, "success_count": 9, "error_count": 1, "retry_count": 0,
                          "elapsed_key_ratio": Decimal("2.5"), "error_ratio": Decimal("0.1")})

    def test_missing_end_time_and_zero_total_are_missing_not_zero(self):
        definitions = feature_fields.definitions_for_fields(["elapsed_key_ratio", "error_ratio"])
        state = fit_features(definitions, [{"raw": ROW, "label": None}], snapshot_id="fixture")
        values, missing = transform(definitions, {**ROW, "end_time_raw": None, "total_count": "0"}, state)
        self.assertEqual((values, missing), ({"elapsed_key_ratio": None, "error_ratio": None}, ["elapsed_key_ratio", "error_ratio"]))
        values, missing = calculate_features(feature_fields.definitions_for_fields(["error_ratio"]), {**ROW, "total_count": "0"})
        self.assertEqual((values, missing), ({"error_ratio": None}, ["error_ratio"]))

    def test_request_rules(self):
        self.assertEqual([item["name"] for item in feature_fields.definitions_for_fields(["error_ratio", "total_count"])],
                         ["total_count", "error_ratio"])
        for case in VECTORS_DOC["invalidRequests"]:
            with self.subTest(case=case):
                with self.assertRaises(feature_fields.FeatureFieldError) as raised:
                    feature_fields.definitions_for_fields(case["fields"])
                self.assertEqual(str(raised.exception), case["error"])
        with self.assertRaises(feature_fields.FeatureFieldError):
            feature_fields.definitions_for_fields("error_count")


class HashVectorTests(unittest.TestCase):
    def test_vectors_reproduce_from_registration_functions(self):
        self.assertEqual({case["id"] for case in VECTORS_DOC["cases"]},
                         {"single_count", "all_six", "subset_unordered", "derived_only"})
        for case in VECTORS_DOC["cases"]:
            with self.subTest(case=case["id"]):
                definitions = case["definitions"]
                self.assertEqual(definitions, feature_fields.definitions_for_fields(case["fields"]))
                self.assertEqual([item["name"] for item in definitions],
                                 [key for key in feature_fields.FIELD_ORDER if key in case["fields"]])
                text = case["canonicalDefinitionsJson"]
                self.assertEqual(text, canonical(definitions))
                self.assertEqual(text, catalog.canonical_json(definitions))
                self.assertTrue(text.isascii())
                expected = hashlib.sha256(("operator_defined:" + text).encode("utf-8")).hexdigest()
                self.assertEqual(case["contentHash"], expected)
                self.assertEqual(catalog.feature_set_content_hash(definitions, "operator_defined"), expected)
                self.assertNotEqual(catalog.feature_set_content_hash(definitions, "model_generated"), expected)
                self.assertEqual(case["featureSet"], {"schema_version": catalog.SCHEMA_VERSION,
                                                      "transform_version": catalog.TRANSFORM_VERSION,
                                                      "output_schema": [item["name"] for item in definitions]})
                self.assertEqual(len(case["members"]), len(definitions))
                for position, (member, definition) in enumerate(zip(case["members"], definitions)):
                    member_json = canonical(definition["expression"])
                    self.assertEqual(member["canonicalExpressionJson"], member_json)
                    self.assertEqual(member["expressionHash"], hashlib.sha256(member_json.encode("utf-8")).hexdigest())
                    self.assertEqual(catalog.expression_hash(definition["expression"]), (member_json, member["expressionHash"]))
                    self.assertEqual({key: value for key, value in member.items()
                                      if key not in {"name", "canonicalExpressionJson", "expressionHash", "output_type", "output_unit"}},
                                     {"definition_key": definition["name"], "display_name": definition["name"],
                                      "definition_kind": "operator_defined", "value_policy": catalog.VALUE_POLICY,
                                      "availability_spec": catalog.AVAILABILITY_SPEC,
                                      "requires_fit": requires_fit(definition["expression"]),
                                      "model_input": True, "output_position": position, "output_name": definition["name"],
                                      "transform_settings": {}})
                    derived = definition["expression"]["op"] == "derived"
                    self.assertEqual((member["output_type"], member["output_unit"]),
                                     (definition["expression"]["outputType"], definition["expression"]["unit"]) if derived
                                     else ("decimal", None))

    def test_same_expression_has_same_member_hash_across_sets(self):
        hashes = {}
        for case in VECTORS_DOC["cases"]:
            for member in case["members"]:
                self.assertEqual(hashes.setdefault(member["name"], member["expressionHash"]), member["expressionHash"])
        self.assertEqual(next(case for case in VECTORS_DOC["cases"] if case["id"] == "all_six")["contentHash"],
                         ALL_SIX_CONTENT_HASH)
        self.assertEqual(next(case for case in VECTORS_DOC["cases"] if case["id"] == "single_count")["contentHash"],
                         V1_SINGLE_COUNT_CONTENT_HASH)
        self.assertEqual(hashes["error_ratio"], V1_ERROR_RATIO_EXPRESSION_HASH)


if __name__ == "__main__":
    unittest.main()
