"""Process 행용 Isolation Forest 모델 연결 지점.

피처 v5·Rule v2는 내부 생성 서비스로 연결하고 IF는 운영 변수셋으로 새로 학습한다.
최신 v12 시간창 모델은 window_worker의 별도 입력 계약으로 실행한다.
"""

from __future__ import annotations

import math
import os
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from pathlib import Path
from typing import Any, Mapping, Sequence

import joblib
import numpy as np
import sklearn
from sklearn.ensemble import IsolationForest
from sklearn.preprocessing import RobustScaler

from methods.registry import iforest_parameters


FORMAT_VERSION = "process-iforest-v1"
MIN_FIT_ROWS = 500
MIN_THRESHOLD_ROWS = 100
# fit/판정선 분할용 셔플 시드. 모델 파라미터(`random_state`)와 별개의 고정값이며 카탈로그 파라미터가 아니다.
SPLIT_SHUFFLE_SEED = 42
THRESHOLD_QUANTILE = .99  # thresholdPolicy `train-internal-p99-v1`
# 판정선 정책 `train-alert-budget-v1`(model-version.md "판정선 정책" 절). 학습 행을 원천 시각 순으로 앞 80% fit, 뒤 20% 보정.
# 보정 단위 = (키, 원천 시각 1분)의 최대 점수. 키별로 틈 ≤ EPISODE_GAP_MINUTES(10)분인 경보를 한 묶음으로 센다
# (trend_aggregation.EPISODE_GAP_MINUTES와 같은 값 — 시험이 대조).
ALERT_BUDGET_POLICY = "train-alert-budget-v1"
EPISODE_GAP_MINUTES = 10
MINUTES_PER_DAY = 1440
# 경보 단위가 보정 단위의 1%를 넘는 판정선은 쓰지 않는다(묶음 예산이 넉넉해도 거의 모든 행이 경보가 되는 것을 막음).
MAX_ALERT_SHARE_PERCENT = 1
_EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)
NUMERIC_FIELDS = ("success_count", "error_count", "total_count", "retry_count")


class ModelNotConfigured(RuntimeError):
    """실행 환경·번들·생성 서비스가 아직 구성되지 않았다."""


class AlertBudgetUnreachable(ValueError):
    """예산 판정선을 정할 수 없다(맨 위 같은 점수 묶음만으로 멈춤 조건을 넘음). `str()`은 코드 그대로다.

    `details` = 멈춘 까닭(`stoppedBy`: 묶음 수 초과 `episodes` | 보정 칸 1% 상한 `share`)과 그때의 수
    (`calibrationEpisodeLimit`·`topScoreEpisodes`·`topScoreUnits`·`calibrationUnitCount` 등). Trainer가 실패 요약에 싣는다.
    """
    code = "alert_budget_unreachable"

    def __init__(self, details: dict[str, Any]):
        super().__init__(self.code)
        self.details = details


def recommend_features(rows: Sequence[Mapping[str, Any]]):
    """허용된 P 수치 필드 중 충분히 관측된 필드를 안전한 변수로 등록한다."""
    if os.environ.get("FEATURE_DESIGN_PROVIDER", "research") == "research":
        if not os.environ.get("RESEARCH_BUNDLE_ROOT"):
            raise ModelNotConfigured("research_bundle_not_configured")
        from research_design import recommend_features as design
        from generation_client import GenerationUnavailable
        try:
            return design(rows)
        except GenerationUnavailable as exc:
            raise ModelNotConfigured(str(exc)) from exc
    if os.environ.get("FEATURE_DESIGN_PROVIDER") != "numeric":
        raise ValueError("unsupported_feature_design_provider")
    if not rows:
        raise ValueError("feature_reference_empty")
    definitions = []
    for name in NUMERIC_FIELDS:
        observed = sum(_finite_number(row.get(name)) is not None for row in rows)
        if observed >= max(1, math.ceil(len(rows) * .9)):
            definitions.append({"name": name, "expression": {"op": "field", "field": f"P.{name}"}})
    if not definitions:
        raise ValueError("feature_reference_insufficient")
    return definitions


def recommend_rules(rows: Sequence[Mapping[str, Any]], feature_set_id: str,
                    definitions: list[dict[str, Any]] | None = None):
    """Rule v2가 검증된 변수·측정 근거에서 SR 초안을 제안한다."""
    from research_design import recommend_rules as design
    from generation_client import GenerationUnavailable
    if definitions is None or not os.environ.get("RESEARCH_BUNDLE_ROOT"):
        raise ModelNotConfigured("research_rule_context_not_configured")
    try:
        return design(rows, feature_set_id, definitions)
    except GenerationUnavailable as exc:
        raise ModelNotConfigured(str(exc)) from exc


def recommend_thresholds(plan: Any, rows: Sequence[Any], snapshot_id: Any, time_basis: str | None, *,
                         source_tz: str | None = None, progress: Any = None) -> dict[str, Any]:
    """코드 p95에 Rule v2·v3 상태·근거를 붙인다. 생성 서비스 장애는 부분 결과 없이 작업 실패다."""
    from generation_client import GenerationUnavailable
    from rule_v3_runtime import RuleV3NotConfigured
    from threshold_recommendation import PROVIDER_V3, recommend
    if getattr(plan, "provider", None) != PROVIDER_V3 and not os.environ.get("RESEARCH_BUNDLE_ROOT"):
        raise ModelNotConfigured("research_rule_context_not_configured")
    try:
        return recommend(plan, rows, snapshot_id, time_basis, source_tz=source_tz, progress=progress)
    except RuleV3NotConfigured as exc:
        raise ModelNotConfigured(str(exc)) from exc
    except GenerationUnavailable as exc:
        raise ModelNotConfigured(str(exc)) from exc


def _finite_number(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        result = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return result if math.isfinite(result) else None


def _vector(features: Mapping[str, Any], names: Sequence[str]) -> list[float]:
    if not isinstance(features, Mapping) or set(features) != set(names):
        raise ValueError("feature_schema_mismatch")
    values = [_finite_number(features[name]) for name in names]
    if any(value is None for value in values):
        raise ValueError("features_unavailable")
    return values  # type: ignore[return-value]


def _source_minute(row: Mapping[str, Any]) -> tuple[int, str] | None:
    """(원천 시각 UTC 분 번호, 키) — 예산 정책 보정 위치. 시각(UTC aware datetime)이나 키(문자열)가 없으면 None."""
    moment, key = row.get("sourceTime"), row.get("key")
    if not isinstance(moment, datetime) or moment.utcoffset() is None or not isinstance(key, str) or not key:
        return None
    return (moment - _EPOCH) // timedelta(minutes=1), key


def alert_budget_threshold(scores: Sequence[float], positions: Sequence[tuple[int, str]],
                           alert_budget_per_day: int) -> dict[str, Any]:
    """보정 행 점수·(분, 키) → 하루 경보 묶음 예산을 넘지 않는 가장 낮은 판정선(같은 점수 묶음 단위).

    - 보정 단위 = (키, 분)마다 최대 점수. 높은 점수부터 같은 점수 묶음을 통째로 내리며 키별 경보 묶음 수를 늘려 센다
      (틈 = 뒤 분 − 앞 분 − 1 ≤ 10이면 같은 묶음). 한 단위마다 이웃 11분만 보므로 정렬을 빼면 선형이다(O(U log U))
    - 허용 묶음 수 = max(1, ⌊예산 × 보정 분 / 1440⌋), 보정 분 = 마지막 분 − 첫 분 + 1(정수 산술)
    - 멈춤: 묶음 수가 허용을 넘거나(`episodes`) 경보 단위가 보정 단위의 1%를 넘으면(`share`) 그 점수 묶음 앞에서 멈춘다.
      맨 위 점수 묶음부터 넘으면 쓸 수 있는 판정선이 없으므로 `AlertBudgetUnreachable`(코드 `alert_budget_unreachable`,
      경보 없는 판정선으로 대신하지 않음)
    """
    if len(scores) != len(positions) or not scores:
        raise ValueError("invalid_calibration_rows")
    units: dict[tuple[str, int], float] = {}
    for score, (minute, key) in zip(scores, positions):
        unit = (key, minute)
        if unit not in units or score > units[unit]:
            units[unit] = float(score)
    minutes = [minute for minute, _ in positions]
    span = max(minutes) - min(minutes) + 1
    limit = max(1, alert_budget_per_day * span // MINUTES_PER_DAY)
    ordered = sorted(units.items(), key=lambda item: -item[1])
    total = len(ordered)
    alerted: dict[str, set[int]] = {}
    reach = EPISODE_GAP_MINUTES + 1
    episodes = count = 0
    threshold: float | None = None
    stopped = "none"
    position = 0
    while position < total:
        level = ordered[position][1]
        level_episodes, level_count = episodes, count
        while position < total and ordered[position][1] == level:
            (key, minute), _score = ordered[position]
            members = alerted.setdefault(key, set())
            left = next((minute - d for d in range(1, reach + 1) if minute - d in members), None)
            right = next((minute + d for d in range(1, reach + 1) if minute + d in members), None)
            delta = 1 - (left is not None) - (right is not None)
            if left is not None and right is not None and right - left - 1 <= EPISODE_GAP_MINUTES:
                delta += 1  # 두 이웃이 이미 한 묶음이었다
            level_episodes += delta
            level_count += 1
            members.add(minute)
            position += 1
        if level_episodes > limit:
            stopped = "episodes"
            break
        if level_count * 100 > total * MAX_ALERT_SHARE_PERCENT:
            stopped = "share"
            break
        threshold, episodes, count = level, level_episodes, level_count
    if threshold is None:
        # 맨 위 점수 묶음에서 멈췄으므로 level_episodes·level_count가 그 묶음만의 수다.
        raise AlertBudgetUnreachable({
            "stoppedBy": stopped, "alertBudgetPerDay": alert_budget_per_day, "calibrationMinutes": span,
            "calibrationEpisodeLimit": limit, "topScoreEpisodes": level_episodes, "topScoreUnits": level_count,
            "calibrationUnitCount": total, "maxAlertShare": MAX_ALERT_SHARE_PERCENT / 100})
    return {"value": threshold, "calibrationMinutes": span, "calibrationDays": round(span / MINUTES_PER_DAY, 6),
            "calibrationEpisodeLimit": limit, "calibrationEpisodes": episodes, "calibrationAlertUnits": count,
            "calibrationUnitCount": total, "maxAlertShare": MAX_ALERT_SHARE_PERCENT / 100, "stoppedBy": stopped}


def train_iforest(rows: Sequence[Mapping[str, Any]], feature_names: Sequence[str],
                  output_directory: str, *, preprocessing: dict | None = None,
                  parameters: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """Train 분할 안의 별도 보정 행으로 판정선을 정한다(`thresholdPolicy`).

    - `train-internal-p99-v1`(기본): 고정 시드로 섞은 뒤 20%(최소 100행) 보정 행 점수의 P99
    - `train-alert-budget-v1`: 행의 `sourceTime`(원천 시각, UTC aware)·`key`(`feature_fit.ratio_key`) 순으로 앞 80% fit,
      뒤 20%(최소 100행) 보정(`alert_budget_threshold`). 시각·키가 없는 행은 fit·보정 모두에서 빼고 수만 남긴다

    `parameters`는 카탈로그 `ml:iforest` 스키마로 검증되며 미지정 키는 레지스트리 기본값
    (128/512/auto/42/p99)을 쓴다 — 기본값 호출은 파라미터화 이전과 같은 모델·점수·판정선을 낸다.
    """
    settings = iforest_parameters(parameters)
    budget = settings["thresholdPolicy"] == ALERT_BUDGET_POLICY
    names = list(feature_names)
    if not names or len(names) > 32 or len(set(names)) != len(names) or not all(
        isinstance(name, str) and name for name in names
    ):
        raise ValueError("invalid_feature_names")
    vectors, positions = [], []
    unplaced = 0
    for row in rows:
        if not isinstance(row, Mapping) or not isinstance(row.get("features"), Mapping):
            raise ValueError("invalid_training_row")
        if row.get("label") == "anomaly":
            continue
        if row.get("missing"):
            continue
        vector = _vector(row["features"], names)
        if budget:
            placed = _source_minute(row)
            if placed is None:
                unplaced += 1
                continue
            positions.append(placed)
        vectors.append(vector)
    if len(vectors) < MIN_FIT_ROWS + MIN_THRESHOLD_ROWS:
        raise ValueError("insufficient_complete_training_rows")
    values = np.asarray(vectors, dtype=np.float64)
    if not np.isfinite(values).all():
        raise ValueError("invalid_training_values")
    if budget:
        # 원천 시각 순(같은 분은 키, 그다음 입력 순서). 뒤쪽이 보정 구간이다.
        order = sorted(range(len(values)), key=lambda index: (positions[index][0], positions[index][1], index))
        shuffled = values[order]
        positions = [positions[index] for index in order]
    else:
        # _snapshot_rows는 UUID 정렬이므로 고정 시드로 섞어 서로 겹치지 않는 집합을 만든다.
        shuffled = values[np.random.default_rng(SPLIT_SHUFFLE_SEED).permutation(len(values))]
    threshold_count = max(MIN_THRESHOLD_ROWS, math.ceil(len(shuffled) * .2))
    fit_rows, threshold_rows = shuffled[:-threshold_count], shuffled[-threshold_count:]
    if len(fit_rows) < MIN_FIT_ROWS:
        raise ValueError("insufficient_complete_training_rows")
    if len(np.unique(fit_rows, axis=0)) < 2:
        raise ValueError("insufficient_distinct_training_vectors")
    scaler = RobustScaler().fit(fit_rows)
    fit_values = scaler.transform(fit_rows)
    forest = IsolationForest(
        n_estimators=settings["n_estimators"], max_samples=min(settings["max_samples"], len(fit_values)),
        contamination=settings["contamination"], max_features=1.0, bootstrap=False,
        random_state=settings["random_state"], n_jobs=2,
    ).fit(fit_values)
    threshold_scores = -forest.score_samples(scaler.transform(threshold_rows))
    p95 = float(np.quantile(threshold_scores, .95))
    p99 = float(np.quantile(threshold_scores, THRESHOLD_QUANTILE))
    if budget:
        chosen = alert_budget_threshold([float(score) for score in threshold_scores], positions[-threshold_count:],
                                        settings["alertBudgetPerDay"])
        boundary = chosen.pop("value")
        threshold_spec = {"direction": "higher_is_anomaly", "value": str(boundary), "policy": ALERT_BUDGET_POLICY,
                          "alertBudgetPerDay": settings["alertBudgetPerDay"], **chosen,
                          "referenceCount": len(threshold_rows), "rowsWithoutTimeOrKey": unplaced,
                          "scoreP95": str(p95), "scoreP99": str(p99)}
    else:
        boundary = p99
        threshold_spec = {"direction": "higher_is_anomaly", "value": str(boundary),
                          "quantile": THRESHOLD_QUANTILE, "referenceCount": len(threshold_rows),
                          "scoreP95": str(p95), "scoreP99": str(p99)}
    if not math.isfinite(boundary) or not math.isfinite(p95) or not math.isfinite(p99):
        raise ValueError("invalid_model_threshold")
    directory = Path(output_directory)
    directory.mkdir(parents=True, exist_ok=True)
    model_path = directory / "model.joblib"
    fit_path = directory / "fit.joblib"
    metadata = {"formatVersion": FORMAT_VERSION, "sklearnVersion": sklearn.__version__,
                "featureNames": names}
    if preprocessing is not None:
        from feature_fit import state_hash
        metadata['preprocessingHash'] = state_hash(preprocessing)
    joblib.dump({**metadata, "forest": forest}, model_path)
    joblib.dump({**metadata, "scaler": scaler, **({'preprocessing': preprocessing} if preprocessing is not None else {})}, fit_path)
    return {"modelPath": str(model_path), "fitPath": str(fit_path),
            "formatVersion": FORMAT_VERSION, "runtimeVersion": sklearn.__version__,
            "parameters": dict(settings), "thresholdSpec": threshold_spec}


@lru_cache(maxsize=4)
def _load_pair(model_path: str, fit_path: str, model_mtime: int, fit_mtime: int) -> tuple[Any, Any, tuple[str, ...]]:
    # 호출자는 DB에 저장된 SHA-256을 검증한 경로만 넘겨야 한다. pickle은 신뢰된 자체 산출물만 로드한다.
    model = joblib.load(model_path)
    fit = joblib.load(fit_path)
    if not isinstance(model, dict) or not isinstance(fit, dict):
        raise ValueError("invalid_model_artifact")
    for item in (model, fit):
        if item.get("formatVersion") != FORMAT_VERSION or item.get("sklearnVersion") != sklearn.__version__:
            raise ValueError("incompatible_model_runtime")
    from feature_fit import state_hash
    preprocessing = fit.get('preprocessing')
    if model.get('preprocessingHash') != fit.get('preprocessingHash') or \
            (preprocessing is not None and state_hash(preprocessing) != fit.get('preprocessingHash')) or \
            (preprocessing is None and fit.get('preprocessingHash') is not None):
        raise ValueError('preprocessing_hash_mismatch')
    names = model.get("featureNames")
    if not isinstance(names, list) or not names or names != fit.get("featureNames"):
        raise ValueError("model_feature_schema_mismatch")
    forest, scaler = model.get("forest"), fit.get("scaler")
    if not isinstance(forest, IsolationForest) or not isinstance(scaler, RobustScaler):
        raise ValueError("invalid_model_artifact")
    if forest.n_features_in_ != len(names) or scaler.n_features_in_ != len(names):
        raise ValueError("model_feature_schema_mismatch")
    return forest, scaler, tuple(names)


def _prepared(model_reference: Mapping[str, Any]) -> tuple[Any, Any, tuple[str, ...]]:
    try:
        model_path = Path(model_reference["modelPath"]).resolve(strict=True)
        fit_path = Path(model_reference["fitPath"]).resolve(strict=True)
    except (KeyError, TypeError, OSError, ValueError) as exc:
        raise ValueError("model_artifact_unavailable") from exc
    if not model_path.is_file() or not fit_path.is_file() or model_path.suffix != ".joblib" or fit_path.suffix != ".joblib":
        raise ValueError("model_artifact_unavailable")
    forest, scaler, names = _load_pair(str(model_path), str(fit_path),
                                       model_path.stat().st_mtime_ns, fit_path.stat().st_mtime_ns)
    expected = model_reference.get("featureNames")
    if expected is not None and (not isinstance(expected, (list, tuple)) or list(expected) != list(names)):
        raise ValueError("model_feature_schema_mismatch")
    return forest, scaler, names


def prepare_iforest(model_reference: Mapping[str, Any]) -> None:
    """활성 구성의 파일을 메모리에 적재하고 포맷·버전·열 순서를 검사한다."""
    _prepared(model_reference)


@lru_cache(maxsize=4)
def _preprocessing(path: str, modified: int):
    return joblib.load(path).get('preprocessing')


def transform_iforest_features_with_basis(model_reference, definitions, raw):
    """`transform_iforest_features`와 같은 값 + `group_ratio` 변수별 근거(`feature_fit.transform_with_basis`).

    Only called with artifact paths whose DB content hashes were verified."""
    from feature_fit import transform_with_basis, requires_fit, definitions_hash
    from feature_runtime import calculate_features
    _prepared(model_reference)
    path = Path(model_reference['fitPath']).resolve(strict=True)
    state = _preprocessing(str(path), path.stat().st_mtime_ns)
    expected = model_reference.get('definitionsHash')
    if expected is not None and expected != definitions_hash(definitions):
        raise ValueError('preprocessing_definition_mismatch')
    if state is not None:
        return transform_with_basis(definitions, raw, state)
    if any(requires_fit(item['expression']) for item in definitions):
        raise ValueError('preprocessing_state_required')
    values, missing = calculate_features(definitions, raw)
    return values, missing, {}


def transform_iforest_features(model_reference, definitions, raw):
    """Only called with artifact paths whose DB content hashes were verified."""
    values, missing, _basis = transform_iforest_features_with_basis(model_reference, definitions, raw)
    return values, missing


def score_iforest(model_reference: Mapping[str, Any], features: Mapping[str, Any]) -> float:
    """Process 관측 한 건의 원시 이상 점수(-score_samples)를 반환한다."""
    forest, scaler, names = _prepared(model_reference)
    value = -forest.score_samples(scaler.transform([_vector(features, names)]))[0]
    if not math.isfinite(value):
        raise ValueError("invalid_model_score")
    return float(value)


ATTRIBUTION_BASELINE_KIND = "train_median_robust_scaler_center"


def attribution_baseline(model_reference: Mapping[str, Any]) -> dict[str, Any]:
    """기여도 기준값(detection-decision.md 6.1): fit 산출물 RobustScaler `center_`(변수 단위, fit 분할의 열별 중앙값).

    `scaleIsUnit`은 열별 `scale_ == 1.0`(IQR 0이라 sklearn이 1로 둔 경우 포함, `with_scaling=False`면 모두 참)이다.
    중심값이 없거나(`with_centering=False`) 유한하지 않으면 ValueError — 기여도는 `skipped`/`baseline_unavailable`.
    """
    _forest, scaler, names = _prepared(model_reference)
    center = getattr(scaler, "center_", None)
    if center is None or len(center) != len(names) or not np.isfinite(np.asarray(center, dtype=np.float64)).all():
        raise ValueError("attribution_baseline_unavailable")
    scale = getattr(scaler, "scale_", None)
    unit = [True] * len(names) if scale is None else [bool(float(value) == 1.0) for value in scale]
    return {"kind": ATTRIBUTION_BASELINE_KIND, "values": [float(value) for value in center], "scaleIsUnit": unit}


def score_iforest_batch(model_reference: Mapping[str, Any], matrix: Sequence[Sequence[float]]) -> list[float]:
    """여러 행(변수 단위, featureNames 열 순서)을 같은 scaler·forest로 한 번에 점수(-score_samples) 매긴다.

    `score_iforest`와 같은 식이다. 점수 하나라도 유한하지 않으면 ValueError.
    """
    forest, scaler, names = _prepared(model_reference)
    values = np.asarray(matrix, dtype=np.float64)
    if values.ndim != 2 or values.shape[1] != len(names):
        raise ValueError("feature_schema_mismatch")
    scores = -forest.score_samples(scaler.transform(values))
    if not np.isfinite(scores).all():
        raise ValueError("invalid_model_score")
    return [float(score) for score in scores]
