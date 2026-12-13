"""ML 입력 변수 선택 목록(`ml-feature-fields-v2`)과 세트 등록 hash 시험 벡터의 Python 원본.

- 화면이 고르는 필드 키 → 변수 정의(`{"name", "expression"}`) 변환 규칙을 고정한다. 변수 이름 = 필드 키.
- `error_ratio`의 AST는 소프트룰 등록 필드(`methods.registry.SOFT_RULE_FIELDS`)의 것을 그대로 쓴다.
- v2: `elapsed_ms`(처리 시간 ms)를 빼고 `elapsed_key_ratio`(처리 시간 ÷ 키 학습 중앙값, `group_ratio`)를 넣었다. 안쪽
  처리 시간 식은 소프트룰 `elapsed_ms`의 AST다. 그대로 남은 필드의 식(`provenance.source` 포함)은 v1과 같아서 같은 조합은
  같은 세트 hash를 낸다. 이미 등록된 `elapsed_ms` 세트·모델은 그대로 쓰인다(목록에서만 빠짐).
- `python -m trainer.feature_fields --write`가 `server/contracts/ml-feature-fields.json`과
  `server/contracts/feature-set-hash-vectors.json`을 만든다(`--check`는 커밋본 대조). API는 두 JSON을 읽거나
  시험 벡터로 쓴다(trainer-service.md 입력 변수 세트 등록 규칙). 런타임은 이 모듈을 쓰지 않는다.
"""

from __future__ import annotations

import argparse
import sys
import json
from pathlib import Path
from typing import Any, Sequence

from feature_fit import requires_fit
from feature_runtime import GROUP_RATIO_FIXED, validate_definitions
from methods.registry import SOFT_RULE_FIELDS_BY_ID
from trainer.catalog import (AVAILABILITY_SPEC, SCHEMA_VERSION, TRANSFORM_VERSION, VALUE_POLICY,
                             canonical_json, expression_hash, feature_set_content_hash)

FIELDS_VERSION = "ml-feature-fields-v2"
VECTORS_VERSION = "feature-set-hash-vectors-v2"
# 필드가 처음 들어온 목록 판. 식의 `provenance.source`라 바꾸면 그 필드의 식 hash가 바뀐다.
_FIELD_SOURCE = {"elapsed_key_ratio": "ml-feature-fields-v2"}
_FIELD_SOURCE_DEFAULT = "ml-feature-fields-v1"
DEFINITION_KIND = "operator_defined"
CONTRACTS = Path(__file__).resolve().parents[2] / "contracts"
FIELDS_PATH = CONTRACTS / "ml-feature-fields.json"
VECTORS_PATH = CONTRACTS / "feature-set-hash-vectors.json"
MAX_FIELDS = 32

_COUNT_FIELDS = ("total_count", "success_count", "error_count", "retry_count")
_DERIVED_FIELDS = ("elapsed_key_ratio", "error_ratio")
# 목록에만 있는 필드(소프트룰 등록 필드가 아님)의 표시 이름·단위.
_LIST_ONLY_FIELDS = {"elapsed_key_ratio": ("처리 시간(키 평소 대비 배수)", "ratio")}
_NOTES = {
    "elapsed_key_ratio": "처리 시간(END_TIME - START_TIME)을 같은 어댑터·처리 ID(키)의 학습 기간 중앙값으로 나눈 배수다. "
                         "학습 기간에 없던 키는 같은 어댑터의 학습 중앙값으로 나누고(판정 근거에 표시), 어댑터도 학습에 없거나 "
                         "처리 시간·처리 ID가 비면 값이 비어 판정하지 않는다. 중앙값이 1ms보다 작으면 1ms로 나눈다. "
                         "END_TIME이 없거나 시각을 읽지 못한 행은 학습에서 제외된다",
    "error_ratio": "TOTAL_COUNT가 0이거나 없는 행은 값이 비어 학습에서 제외된다",
}


class FeatureFieldError(ValueError):
    """선택 목록 밖 필드·중복·개수 위반. 값은 API 오류 코드와 같다."""


def _derived(source_field: str, key: str) -> dict[str, Any]:
    item = SOFT_RULE_FIELDS_BY_ID[source_field]
    return {"op": "derived", "ast": json.loads(json.dumps(item.source["ast"])), "outputType": item.value_type,
            "unit": item.unit, "provenance": {"source": _FIELD_SOURCE.get(key, _FIELD_SOURCE_DEFAULT), "field": key}}


def _expression(key: str) -> dict[str, Any]:
    if key in _COUNT_FIELDS:
        return {"op": "field", "field": f"P.{key}"}
    if key == "elapsed_key_ratio":
        return {"op": "group_ratio", **json.loads(json.dumps(GROUP_RATIO_FIXED)), "value": _derived("elapsed_ms", key)}
    return _derived(key, key)


def build_fields() -> list[dict[str, Any]]:
    entries = []
    for key in _COUNT_FIELDS + _DERIVED_FIELDS:
        if key in _LIST_ONLY_FIELDS:
            display_name, unit = _LIST_ONLY_FIELDS[key]
        else:
            display_name, unit = SOFT_RULE_FIELDS_BY_ID[key].display_name, SOFT_RULE_FIELDS_BY_ID[key].unit
        entry = {"key": key, "displayName": display_name, "unit": unit, "expression": _expression(key)}
        if key in _NOTES:
            entry["note"] = _NOTES[key]
        entries.append(entry)
    return entries


FIELDS = build_fields()
FIELD_ORDER = [item["key"] for item in FIELDS]
_EXPRESSIONS = {item["key"]: item["expression"] for item in FIELDS}


def definitions_for_fields(fields: Sequence[Any]) -> list[dict[str, Any]]:
    """요청 순서와 무관하게 목록 순서로 정렬한 정의. 빈 목록·32개 초과·중복·목록 밖 필드는 거절."""
    if not isinstance(fields, (list, tuple)) or not 1 <= len(fields) <= MAX_FIELDS:
        raise FeatureFieldError("invalid_feature_count")
    if any(not isinstance(item, str) or item not in _EXPRESSIONS for item in fields):
        raise FeatureFieldError("unknown_feature_field")
    if len(set(fields)) != len(fields):
        raise FeatureFieldError("duplicate_feature_field")
    chosen = set(fields)
    return validate_definitions([{"name": key, "expression": json.loads(json.dumps(_EXPRESSIONS[key]))}
                                 for key in FIELD_ORDER if key in chosen])


def build_fields_document() -> dict[str, Any]:
    return {
        "version": FIELDS_VERSION,
        "generatedBy": "python -m trainer.feature_fields --write",
        "order": "catalog",
        "maxFields": MAX_FIELDS,
        "definitionKind": DEFINITION_KIND,
        "featureName": "key",
        "fields": json.loads(json.dumps(FIELDS)),
    }


def _member(definition: dict[str, Any], position: int) -> dict[str, Any]:
    expression = definition["expression"]
    expression_json, digest = expression_hash(expression)
    return {"name": definition["name"], "canonicalExpressionJson": expression_json, "expressionHash": digest,
            "definition_key": definition["name"], "display_name": definition["name"],
            "definition_kind": DEFINITION_KIND, "output_type": expression.get("outputType", "decimal"),
            "output_unit": expression.get("unit"), "value_policy": dict(VALUE_POLICY),
            "availability_spec": dict(AVAILABILITY_SPEC), "requires_fit": requires_fit(expression),
            "model_input": True, "output_position": position, "output_name": definition["name"],
            "transform_settings": {}}


VECTOR_CASES = (
    ("single_count", ["error_count"]),
    ("all_six", list(_COUNT_FIELDS + _DERIVED_FIELDS)),
    ("subset_unordered", ["error_ratio", "total_count", "elapsed_key_ratio"]),
    ("derived_only", ["error_ratio", "elapsed_key_ratio"]),
)
INVALID_REQUESTS = (
    ([], "invalid_feature_count"),
    (["unknown_field"], "unknown_feature_field"),
    (["P.error_count"], "unknown_feature_field"),
    (["error_count", "error_count"], "duplicate_feature_field"),
    (["elapsed_ms"], "unknown_feature_field"),
)


def build_vector(case_id: str, fields: Sequence[str]) -> dict[str, Any]:
    definitions = definitions_for_fields(fields)
    return {
        "id": case_id,
        "fields": list(fields),
        "definitions": definitions,
        "canonicalDefinitionsJson": canonical_json(definitions),
        "contentHash": feature_set_content_hash(definitions, DEFINITION_KIND),
        "featureSet": {"schema_version": SCHEMA_VERSION, "transform_version": TRANSFORM_VERSION,
                       "output_schema": [item["name"] for item in definitions]},
        "members": [_member(item, position) for position, item in enumerate(definitions)],
    }


def build_vectors_document() -> dict[str, Any]:
    return {
        "version": VECTORS_VERSION,
        "fieldsVersion": FIELDS_VERSION,
        "generatedBy": "python -m trainer.feature_fields --write",
        "definitionKind": DEFINITION_KIND,
        "rules": {
            "canonicalJson": "json.dumps(value, sort_keys=True, separators=(',', ':')) — 키 사전순, 공백 없음, ASCII 밖은 \\uXXXX",
            "contentHash": "sha256_hex(utf8('operator_defined:' + canonicalDefinitionsJson))",
            "expressionHash": "sha256_hex(utf8(canonicalExpressionJson)) — 종류 접두 없음",
            "definitionsOrder": "ml-feature-fields.json fields[] 순서(요청 순서 무관)",
        },
        "cases": [build_vector(case_id, fields) for case_id, fields in VECTOR_CASES],
        "invalidRequests": [{"fields": list(fields), "error": error} for fields, error in INVALID_REQUESTS],
    }


def render(document: dict[str, Any]) -> str:
    return json.dumps(document, ensure_ascii=False, indent=2) + "\n"


def _outputs() -> list[tuple[Path, str]]:
    return [(FIELDS_PATH, render(build_fields_document())), (VECTORS_PATH, render(build_vectors_document()))]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m trainer.feature_fields",
                                     description="ml-feature-fields.json·feature-set-hash-vectors.json 생성(--write) / 대조(--check)")
    parser.add_argument("--write", action="store_true")
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args(argv)
    if args.check:
        stale = [path for path, text in _outputs() if not path.exists() or path.read_text(encoding="utf-8") != text]
        for path in stale:
            print(f"differs from generator: {path}", file=sys.stderr)
        return 1 if stale else 0
    if args.write:
        for path, text in _outputs():
            with open(path, "w", encoding="utf-8", newline="\n") as handle:
                handle.write(text)
            print(f"wrote {path}")
        return 0
    sys.stdout.write(render(build_fields_document()))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
