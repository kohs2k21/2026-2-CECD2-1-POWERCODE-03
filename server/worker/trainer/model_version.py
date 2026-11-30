"""모델 버전 구성 `configuration_spec` schemaVersion 3의 생성·판독(contracts/model-version.md).

학습 1회 = 모델 버전 1개다. v1·v2 구성은 이 모듈이 만들지 않고 기존 경로가 그대로 만든다.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import hashlib
import json
from typing import Any, Mapping

from methods.registry import CATALOG_VERSION, MlMethod
from trainer.selection import Exclusion, parse_exclusion

SCHEMA_VERSION = 3
CONTRACT_VERSION = "model-version-v1"
CONTENT_HASH_VERSION = 2
READABLE_SCHEMA_VERSIONS = (1, 2, SCHEMA_VERSION)
# 이 키가 하나라도 있고 detectionPolicy 키가 없는 train 요청이 v3 산출이다(model-version.md 생성 경로 (A)).
# detectionPolicy가 함께 있으면 schemaVersion 1·2 경로다. API는 이 조합을 400 invalid_detection_policy로 막으므로
# 큐에 직접 들어온 입력만 해당한다(model-version.md 생성 경로 (A), 워커 판별). evaluationSetId는 계약의 v3 키지만 API가
# 아직 받지 않아(jobRoutes.ts 허용 키 밖) detectionPolicy 유무와 관계없이 400 invalid_job_request이므로, 워커가 보는
# evaluationSetId 요청도 큐에 직접 들어온 입력뿐이다.
REQUEST_KEYS = ("modelKey", "parameters", "excludedIntervals", "timeBasis", "evaluationSetId")
DEFAULT_TIME_BASIS = "persisted_at"
# 학습 요청에 이름 키가 없어 기간으로 만든다. 한국은 일광절약시간이 없어 고정 오프셋이다.
_DISPLAY_TIMEZONE = timezone(timedelta(hours=9))
_DISPLAY_NAME_MAX = 120


def is_model_version_request(spec: Mapping[str, Any]) -> bool:
    return "detectionPolicy" not in spec and any(key in spec for key in REQUEST_KEYS)


def check_training_scope(spec: Mapping[str, Any]) -> Exclusion | None:
    """Trainer가 적용하지 못하는 키는 무시해서 성공시키지 않는다(API와 같은 코드).

    학습 제외 구간은 모델 버전(v3) 학습만 적용한다(선정 정책 v2). v1·v2 구성 경로(`detectionPolicy`가 있는 요청)는
    구간을 기록할 자리가 없어 지금처럼 `config_schema_not_supported_yet`으로 끝낸다. 반환은 v2 선정 조건이고
    `excludedIntervals` 키가 없으면(v1 선정 정책) None이다.
    """
    if spec.get("timeBasis", DEFAULT_TIME_BASIS) != DEFAULT_TIME_BASIS:
        raise ValueError("config_schema_not_supported_yet")
    model_version = is_model_version_request(spec)
    if not model_version:
        if spec.get("excludedIntervals") is not None:
            raise ValueError("config_schema_not_supported_yet")
        return None
    if spec.get("ruleVersionIds"):
        raise ValueError("invalid_job_input")
    if "excludedIntervals" not in spec:
        return None
    return parse_exclusion(spec["excludedIntervals"], spec, spec.get("timeBasis", DEFAULT_TIME_BASIS))


def training_period(spec: Mapping[str, Any]) -> dict[str, str]:
    return {"from": spec["from"], "until": spec["until"], "timeBasis": spec.get("timeBasis", DEFAULT_TIME_BASIS)}


def _display_day(value: str) -> str:
    moment = datetime.fromisoformat(value.replace("Z", "+00:00"))
    return moment.astimezone(_DISPLAY_TIMEZONE).date().isoformat()


def display_name(method: MlMethod, period: Mapping[str, str]) -> str:
    return f"{method.display_name} {_display_day(period['from'])}~{_display_day(period['until'])}"[:_DISPLAY_NAME_MAX]


def build_spec(*, config_id: Any, job_id: Any, source_id: Any, feature_set_id: Any, snapshot_id: Any,
               method: MlMethod, parameters: Mapping[str, Any], parameters_requested: bool,
               model_artifact_id: Any, fit_artifact_id: Any, selection: Mapping[str, Any],
               period: Mapping[str, str]) -> dict[str, Any]:
    # 시계열 틀(피처셋을 쓰지 않는 방법)은 featureSetId가 null이다(model-version.md 시계열 모델 절).
    feature_set = None if feature_set_id is None else str(feature_set_id)
    return {
        "schemaVersion": SCHEMA_VERSION, "contractVersion": CONTRACT_VERSION,
        "contentHashVersion": CONTENT_HASH_VERSION, "sourceId": str(source_id), "baseVersionId": None,
        "displayName": display_name(method, period), "catalogVersion": CATALOG_VERSION,
        "featureSetId": feature_set, "trainingSnapshotId": str(snapshot_id),
        "methods": [{"methodId": method.method_id, "kind": method.kind, "enabled": True,
                     "methodVersion": method.method_version, "featureSetId": feature_set,
                     "parameters": dict(parameters),
                     "parameterSource": "user" if parameters_requested else "catalog_default",
                     "artifacts": {"candidateConfigVersionId": str(config_id), "trainJobId": str(job_id),
                                   "modelArtifactId": str(model_artifact_id),
                                   "fitArtifactId": str(fit_artifact_id)}}],
        "trainingSelection": dict(selection),
        "createdFrom": {"kind": "train", "trainJobId": str(job_id), "recommendationJobId": None},
    }


def content_hash(spec: Mapping[str, Any]) -> str:
    """`contentHashVersion: 2`. 룰 세트 contentHash와 같은 직렬화이고 v1·v2 행의 hash 코드와는 다르다."""
    document = {"sourceId": spec["sourceId"], "featureSetId": spec["featureSetId"],
                "methods": [{"methodId": method["methodId"], "enabled": method["enabled"],
                             "parameters": method["parameters"], "featureSetId": method["featureSetId"],
                             "artifacts": {"modelArtifactId": method["artifacts"]["modelArtifactId"],
                                           "fitArtifactId": method["artifacts"]["fitArtifactId"]}}
                            for method in spec["methods"]]}
    text = json.dumps(document, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def read_schema_version(spec: Any) -> int:
    """모르는 구성은 v1 규칙으로 해석하지 않고 멈춘다(model-version.md 판독 규칙)."""
    version = spec.get("schemaVersion") if isinstance(spec, Mapping) else None
    if type(version) is not int or version not in READABLE_SCHEMA_VERSIONS:
        raise ValueError("unsupported_config_schema")
    return version


def read_model_key(spec: Mapping[str, Any]) -> str:
    """v3 구성의 `<model_key>`. 계약 형식이 아니면 판독하지 않는다."""
    methods = spec.get("methods")
    method = methods[0] if isinstance(methods, list) and len(methods) == 1 else None
    method_id = method.get("methodId") if isinstance(method, Mapping) else None
    if spec.get("contractVersion") != CONTRACT_VERSION or spec.get("contentHashVersion") != CONTENT_HASH_VERSION or \
            "detectionPolicy" in spec or not isinstance(method_id, str) or not method_id.startswith("ml:") or \
            method.get("kind") != "ml" or method.get("enabled") is not True:
        raise ValueError("unsupported_config_schema")
    return method_id.split(":", 1)[1]
