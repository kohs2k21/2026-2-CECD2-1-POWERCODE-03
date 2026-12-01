"""시계열 틀 Isolation Forest(`ml:trend-iforest`, 산출물 `trend-iforest-v1`) 학습·적재·점수.

집계·창 변수·키별 정규화·tick 상태는 `trend_aggregation`(공용, 판정과 같은 함수)이 하고, 이 모듈은 tick 선택·fit/보정
분할·IF 학습·판정선·산출물 파일을 맡는다. 계약: `server/contracts/model-version.md` "시계열 모델 산출물" 절.

산출물(학습 1회 = 파일 2개)
- `model.joblib`(신뢰된 자체 산출물만 적재): `{formatVersion, sklearnVersion, featureNames, pairId, forest}`
- `fit.json`(피클 없음 — sklearn 없이 읽음): 창 규칙·변수 순서·키별 중앙값·MAD 표·판정선·원천 시각 분할 경계 등(`FIT_KEYS`).
  `pairId`가 두 파일을 묶는다. `sourceTimeSplit`은 Trainer 검증·시험 평가가 같은 tick 범위를 다시 고르는 데만 쓴다(판정은 쓰지 않음)
- 점수 = `-forest.score_samples(z 벡터)`. **클수록 이상**(`threshold.direction = higher_is_anomaly`), 점수 ≥ 판정선이면 이상
- 예외: 산출물이 잘못됨(파일 없음·형식·버전·짝 불일치) = `TrendArtifactInvalid`, 점수가 유한하지 않음 = `TrendScoreInvalid`
  (둘 다 ValueError, 메시지는 세부 코드). 그 밖의 예외(입력 벡터 모양 `feature_schema_mismatch` 등)는 호출자 오류다
"""
from __future__ import annotations

import json
import math
import random
import uuid
from datetime import datetime
from functools import lru_cache
from pathlib import Path
from typing import Any, Mapping, Sequence

import joblib
import numpy as np
import sklearn
from sklearn.ensemble import IsolationForest

import trend_aggregation as ta

FORMAT_VERSION = "trend-iforest-v1"
FRAME = "trend"
METHOD_ID = "ml:trend-iforest"
THRESHOLD_POLICY = "trend-calibration-adaptive-v1"
# 판정선 분위수 q = min(0.999, max(0.99, 1 − 5/n_cal)): 보정 tick이 판정선 위에 5개 이상 남는 가장 엄한 값(500 → 0.99, 5,000 이상 → 0.999).
# 0.999·0.99 양 끝은 추정값(근거 실험 없음, 알림이 많으면 값만 바꾼다)
THRESHOLD_QUANTILE_MAX = 0.999
THRESHOLD_QUANTILE_MIN = 0.99
THRESHOLD_TAIL_TICKS = 5
# 원천 시각 tick 순 분할(스냅샷의 persisted_at 블록 분할을 쓰지 않음): 후보 tick 시각 순 앞 70% = 학습, 다음 15% = 검증, 뒤 15% = 시험
SOURCE_TIME_SPLIT_POLICY = "trend-source-time-70-15-15-v1"
TRAIN_SHARE = 0.70
VALIDATION_SHARE = 0.85  # 누적(학습 + 검증)
SPLIT_PARTS = ("train", "validation", "test")
FIT_SHARE = 0.8  # 학습 몫 안에서 앞 80% = fit, 뒤 20% = 보정
# IF max_samples 기본 512보다 넉넉히 많은 fit, 가장 느슨한 분위수 0.99에서도 판정선 위 보정 tick 5개(0.01 × 500)
MIN_FIT_TICKS = 1000
MIN_CALIBRATION_TICKS = 500
TICK_LIMIT = 200000
TICK_SAMPLE_SEED = 42
FIT_KEYS = ("formatVersion", "frame", "methodId", "pairId", "sourceId", "sklearnVersion", "aggregationKey", "aggregationRuleVersion",
            "featureRecipe", "timezone", "timezoneAssumed", "binMinutes", "lookbackMinutes", "allowedLatenessSec", "featureNames", "logFeatures",
            "clip", "madScale", "madFloor", "minTraffic", "minReferenceActiveBins", "threshold", "keyReference", "sourceTimeSplit")


class TrendArtifactInvalid(ValueError):
    """산출물이 잘못됐다(Detector 판정 실패 코드 `artifact_invalid`로 옮김). 메시지 = 세부 코드."""


class TrendScoreInvalid(ValueError):
    """점수가 유한하지 않다(Detector 판정 실패 코드 `invalid_score`)."""


class TrendTrainingError(ValueError):
    """학습 tick이 부족하다(`insufficient_trend_training_ticks`). `summary`는 실패 요약(건수)."""

    def __init__(self, code: str, summary: Mapping[str, Any]):
        super().__init__(code)
        self.summary = dict(summary)


def threshold_quantile(calibration_count: int) -> float:
    """판정선 분위수 = min(0.999, max(0.99, 1 − 5/n_cal)). n_cal = 점수 낸 보정 tick 수(1 이상)."""
    if isinstance(calibration_count, bool) or not isinstance(calibration_count, int) or calibration_count < 1:
        raise ValueError("invalid_calibration_count")
    return min(THRESHOLD_QUANTILE_MAX, max(THRESHOLD_QUANTILE_MIN, 1 - THRESHOLD_TAIL_TICKS / calibration_count))


def candidate_ticks(series: Mapping[ta.Key, ta.KeySeries], coverage: ta.Coverage, lookback_minutes: int) -> list[tuple[int, ta.Key]]:
    """학습 후보 (tick, 키) — 키마다 첫 활동 칸 + W부터 범위 끝까지, 창 W칸이 모두 확인된 tick만. (tick, 키) 순으로 정렬."""
    candidates: list[tuple[int, ta.Key]] = []
    for key in sorted(series):
        first = series[key].first_active
        if first is None:
            continue
        for tick in range(first + lookback_minutes, coverage.end + 1):
            if coverage.covers(tick - lookback_minutes, tick):
                candidates.append((tick, key))
    candidates.sort()
    return candidates


def _tick_text(tick: int) -> str:
    return ta.bin_start(tick).isoformat()


def _text_tick(value: Any) -> int:
    if not isinstance(value, str):
        raise ValueError("invalid_source_time_split")
    try:
        moment = datetime.fromisoformat(value)
    except ValueError as exc:
        raise ValueError("invalid_source_time_split") from exc
    if moment.tzinfo is None or moment.utcoffset() is None or moment.second or moment.microsecond:
        raise ValueError("invalid_source_time_split")
    return ta.bin_of(moment)


def source_time_split(ticks: Sequence[int]) -> dict[str, Any]:
    """후보 tick 시각(정렬된 목록, 키마다 하나씩 — 같은 시각이 여러 번 나온다) → 원천 시각 분할 경계.

    경계는 행 수가 아니라 **tick 시각**이라 모든 키가 같은 자름 시각을 쓴다: 학습 = tick < `trainUntil`, 검증 = `trainUntil` ≤ tick <
    `validationUntil`, 시험 = tick ≥ `validationUntil`. 경계 tick = 정렬된 후보의 70%·85% 자리 tick(같은 시각은 모두 뒤 몫).
    값은 UTC ISO 8601 분 경계 문자열(평가 작업이 같은 경계를 다시 읽는다).
    """
    if not ticks:
        raise ValueError("invalid_source_time_split")
    count = len(ticks)
    train_until = ticks[min(count - 1, int(count * TRAIN_SHARE))]
    validation_until = ticks[min(count - 1, int(count * VALIDATION_SHARE))]
    return {"policy": SOURCE_TIME_SPLIT_POLICY, "trainUntil": _tick_text(train_until), "validationUntil": _tick_text(validation_until)}


def split_bounds(document: Any) -> tuple[int, int]:
    """`sourceTimeSplit` → (trainUntil tick, validationUntil tick). 형식·정책·순서가 어긋나면 ValueError(`invalid_source_time_split`)."""
    if not isinstance(document, Mapping) or set(document) != {"policy", "trainUntil", "validationUntil"} or \
            document["policy"] != SOURCE_TIME_SPLIT_POLICY:
        raise ValueError("invalid_source_time_split")
    train_until, validation_until = _text_tick(document["trainUntil"]), _text_tick(document["validationUntil"])
    if train_until > validation_until:
        raise ValueError("invalid_source_time_split")
    return train_until, validation_until


def split_part(tick: int, bounds: tuple[int, int]) -> str:
    """tick이 속한 원천 시각 분할 몫(`train`·`validation`·`test`)."""
    train_until, validation_until = bounds
    return "train" if tick < train_until else "validation" if tick < validation_until else "test"


def part_range(document: Any, part: str) -> tuple[int | None, int | None]:
    """몫의 tick 범위 [first, until)(None = 끝 없음). 평가 작업이 `fit.json` `sourceTimeSplit`으로 검증·시험 tick을 다시 고른다."""
    train_until, validation_until = split_bounds(document)
    ranges = {"train": (None, train_until), "validation": (train_until, validation_until), "test": (validation_until, None)}
    if part not in ranges:
        raise ValueError("invalid_split_part")
    return ranges[part]


def _key_reference_table(aggregation: ta.Aggregation, series: Mapping[ta.Key, ta.KeySeries],
                         fit: Sequence[tuple[int, ta.Key, ta.WindowValues]], boundary: int) -> dict[str, dict[str, Any]]:
    by_key: dict[ta.Key, list[ta.WindowValues]] = {}
    for _, key, window in fit:
        by_key.setdefault(key, []).append(window)
    table = {}
    for key in sorted(series):
        windows = by_key.get(key, [])
        active = series[key].total("active", -2 ** 62, boundary)
        table[ta.key_id(key[1], key[2])] = ta.key_reference(
            key[1], key[2], [ta.transform(item.values) for item in windows],
            [item.values["arrivals_w"] for item in windows], active)
    return table


def train_trend_iforest(aggregation: ta.Aggregation, coverage: ta.Coverage, output_directory: str, *,
                        lookback_minutes: int, parameters: Mapping[str, Any], source_id: str,
                        timezone_name: str = ta.TIMEZONE, timezone_assumed: bool = True) -> dict[str, Any]:
    """스냅샷 전체(학습·검증·시험 멤버 모두)를 한 번 모은 집계 → 산출물 2개(최소 경로 계획 4.2·4.4 순서).

    ① 키마다 첫 활동 칸부터 창 W를 다 채운 tick 중 창 W칸이 모두 확인된 tick(`coverage`)만 후보
    ② 후보를 **원천 시각 tick 순**으로 놓고 tick 시각 경계로 학습 70% / 검증 15% / 시험 15%(`source_time_split`, 모든 키가 같은 경계).
       창은 경계 앞 칸을 볼 수 있다(tick 앞의 이력은 그 tick 시점에 이미 있던 자료라 허용 — 자료를 더 쓴다)
    ③ 학습 몫(상한 `TICK_LIMIT`, 고정 시드 표본)을 시간순으로 앞 80%(tick 시각 < 경계) = fit, 뒤 20% = 보정.
       키 기준값(중앙값·MAD·expectedCountW·활동 칸)은 fit만으로, 기준값 표의 키 = 학습 몫 안에 활동이 있는 키
    ④ 활동 칸 < 60 키는 기준값 없음 ⑤ `tick_status`로 fit·보정 tick을 거른 뒤 fit z 벡터로 IF,
       보정 점수의 `threshold_quantile(보정 수)` 분위수 = 판정선
    """
    from methods.registry import trend_iforest_parameters
    settings = trend_iforest_parameters(parameters)
    if lookback_minutes not in ta.LOOKBACK_CHOICES:
        raise ValueError("invalid_window_spec")
    every = {key: ta.KeySeries(counts) for key, counts in aggregation.bins.items() if any(c.active for c in counts.values())}
    candidates = candidate_ticks(every, coverage, lookback_minutes)
    summary: dict[str, Any] = {"keyCount": len(every), "candidateTicks": len(candidates), "lookbackMinutes": lookback_minutes,
                               "minFitTicks": MIN_FIT_TICKS, "minCalibrationTicks": MIN_CALIBRATION_TICKS}
    if not candidates:
        raise TrendTrainingError("insufficient_trend_training_ticks",
                                 {**summary, "fitTicks": 0, "calibrationTicks": 0, "sourceTimeSplit": None,
                                  "partTicks": dict.fromkeys(SPLIT_PARTS, 0)})
    split = source_time_split([tick for tick, _ in candidates])
    bounds = split_bounds(split)
    parts = dict.fromkeys(SPLIT_PARTS, 0)
    for tick, _ in candidates:
        parts[split_part(tick, bounds)] += 1
    candidates = [item for item in candidates if item[0] < bounds[0]]
    series = {key: item for key, item in every.items() if item.first_active < bounds[0]}
    summary.update(keyCount=len(series), sourceTimeSplit=split, partTicks=parts)
    if not candidates:
        raise TrendTrainingError("insufficient_trend_training_ticks", {**summary, "fitTicks": 0, "calibrationTicks": 0})
    if len(candidates) > TICK_LIMIT:
        candidates = sorted(random.Random(TICK_SAMPLE_SEED).sample(candidates, TICK_LIMIT))
    boundary = candidates[min(len(candidates) - 1, int(len(candidates) * FIT_SHARE))][0]
    windows = [(tick, key, ta.window_values(series[key], tick, lookback_minutes)) for tick, key in candidates]
    fit = [item for item in windows if item[0] < boundary]
    calibration = [item for item in windows if item[0] >= boundary]
    table = _key_reference_table(aggregation, series, fit, boundary)
    not_ready = dict.fromkeys(ta.NOT_READY_REASONS, 0)

    def ready_vectors(items):
        vectors = []
        for _, key, window in items:
            reference = table[ta.key_id(key[1], key[2])]
            reason = ta.tick_status(covered=True, reference=reference, history_ok=True, arrivals_w=window.values["arrivals_w"])
            if reason is not None:
                not_ready[reason.cause] += 1
                continue
            vectors.append(ta.normalize(ta.transform(window.values), reference))
        return vectors

    fit_vectors, calibration_vectors = ready_vectors(fit), ready_vectors(calibration)
    summary.update(fitTicks=len(fit_vectors), calibrationTicks=len(calibration_vectors), notReady=not_ready,
                   keysWithReference=sum(entry["median"] is not None for entry in table.values()))
    if len(fit_vectors) < MIN_FIT_TICKS or len(calibration_vectors) < max(1, MIN_CALIBRATION_TICKS):
        raise TrendTrainingError("insufficient_trend_training_ticks", summary)
    values = np.asarray(fit_vectors, dtype=np.float64)
    if len(np.unique(values, axis=0)) < 2:
        raise ValueError("insufficient_distinct_training_vectors")
    forest = IsolationForest(
        n_estimators=settings["n_estimators"], max_samples=min(settings["max_samples"], len(values)),
        contamination=settings["contamination"], max_features=1.0, bootstrap=False,
        random_state=settings["random_state"], n_jobs=2,
    ).fit(values)
    scores = -forest.score_samples(np.asarray(calibration_vectors, dtype=np.float64))
    quantile = threshold_quantile(len(calibration_vectors))
    boundary_score = float(np.quantile(scores, quantile))
    if not math.isfinite(boundary_score):
        raise ValueError("invalid_model_threshold")
    # referenceCount = 분위수를 잡은 보정 tick 수(n_cal). quantile = 그 수로 고른 값
    threshold = {"direction": "higher_is_anomaly", "value": str(boundary_score), "quantile": quantile,
                 "referenceCount": len(calibration_vectors)}
    pair_id = uuid.uuid4().hex
    names = list(ta.FEATURE_NAMES)
    fit_document = {
        "formatVersion": FORMAT_VERSION, "frame": FRAME, "methodId": METHOD_ID, "pairId": pair_id, "sourceId": str(source_id),
        "sklearnVersion": sklearn.__version__, "aggregationKey": ta.AGGREGATION_KEY,
        "aggregationRuleVersion": ta.AGGREGATION_RULE_VERSION, "featureRecipe": ta.FEATURE_RECIPE, "timezone": timezone_name, "timezoneAssumed": bool(timezone_assumed),
        "binMinutes": ta.BIN_MINUTES, "lookbackMinutes": lookback_minutes, "allowedLatenessSec": ta.ALLOWED_LATENESS_SEC,
        "featureNames": names, "logFeatures": sorted(ta.LOG_FEATURES), "clip": ta.Z_CLIP, "madScale": ta.MAD_SCALE,
        "madFloor": dict(ta.MAD_FLOOR), "minTraffic": ta.MIN_TRAFFIC, "minReferenceActiveBins": ta.MIN_REFERENCE_ACTIVE_BINS,
        "threshold": threshold, "keyReference": table, "sourceTimeSplit": split,
    }
    directory = Path(output_directory)
    directory.mkdir(parents=True, exist_ok=True)
    model_path, fit_path = directory / "model.joblib", directory / "fit.json"
    joblib.dump({"formatVersion": FORMAT_VERSION, "sklearnVersion": sklearn.__version__, "featureNames": names,
                 "pairId": pair_id, "forest": forest}, model_path)
    fit_path.write_text(json.dumps(fit_document, ensure_ascii=False, sort_keys=True, allow_nan=False), encoding="utf-8")
    return {"modelPath": str(model_path), "fitPath": str(fit_path), "formatVersion": FORMAT_VERSION,
            "runtimeVersion": sklearn.__version__, "parameters": dict(settings), "thresholdSpec": threshold,
            "summary": summary, "keyReference": table, "sourceTimeSplit": split}


def read_fit(path: str | Path) -> dict[str, Any]:
    """fit.json 판독(형식·키 검사). sklearn 없이 쓸 수 있다."""
    try:
        document = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise TrendArtifactInvalid("invalid_model_artifact") from exc
    if not isinstance(document, dict) or set(document) != set(FIT_KEYS) or document["formatVersion"] != FORMAT_VERSION or \
            document["featureNames"] != list(ta.FEATURE_NAMES) or document["frame"] != FRAME or \
            document["lookbackMinutes"] not in ta.LOOKBACK_CHOICES or document["lookbackMinutes"] > ta.LOOKBACK_MINUTES_MAX:
        raise TrendArtifactInvalid("invalid_model_artifact")
    try:
        split_bounds(document["sourceTimeSplit"])
    except ValueError as exc:
        raise TrendArtifactInvalid("invalid_model_artifact") from exc
    return document


@lru_cache(maxsize=4)
def _load(model_path: str, fit_path: str, model_mtime: int, fit_mtime: int) -> tuple[IsolationForest, dict[str, Any]]:
    # 호출자는 DB에 저장된 SHA-256을 검증한 경로만 넘긴다. pickle은 신뢰된 자체 산출물만 적재한다.
    try:
        model = joblib.load(model_path)
    except Exception as exc:  # 손상된 피클·버전 불일치 등은 모두 산출물 오류다
        raise TrendArtifactInvalid("invalid_model_artifact") from exc
    fit = read_fit(fit_path)
    if not isinstance(model, dict) or model.get("formatVersion") != FORMAT_VERSION or \
            model.get("sklearnVersion") != sklearn.__version__ or fit["sklearnVersion"] != sklearn.__version__:
        raise TrendArtifactInvalid("incompatible_model_runtime")
    if model.get("pairId") != fit["pairId"] or model.get("featureNames") != fit["featureNames"]:
        raise TrendArtifactInvalid("model_feature_schema_mismatch")
    forest = model.get("forest")
    if not isinstance(forest, IsolationForest) or forest.n_features_in_ != len(fit["featureNames"]):
        raise TrendArtifactInvalid("invalid_model_artifact")
    return forest, fit


def _prepared(model_reference: Mapping[str, Any]) -> tuple[IsolationForest, dict[str, Any]]:
    try:
        model_path = Path(model_reference["modelPath"]).resolve(strict=True)
        fit_path = Path(model_reference["fitPath"]).resolve(strict=True)
    except (KeyError, TypeError, OSError, ValueError) as exc:
        raise TrendArtifactInvalid("model_artifact_unavailable") from exc
    if model_path.suffix != ".joblib" or fit_path.suffix != ".json" or not model_path.is_file() or not fit_path.is_file():
        raise TrendArtifactInvalid("model_artifact_unavailable")
    return _load(str(model_path), str(fit_path), model_path.stat().st_mtime_ns, fit_path.stat().st_mtime_ns)


def prepare_trend_iforest(model_reference: Mapping[str, Any]) -> dict[str, Any]:
    """산출물 2개를 적재·검사하고 fit.json 내용을 돌려준다. `model_reference` = `{modelPath, fitPath}`(hash 검증된 경로)."""
    return _prepared(model_reference)[1]


def score_trend_iforest(model_reference: Mapping[str, Any], vectors: Sequence[Sequence[float]]) -> list[float]:
    """z 벡터(`trend_aggregation.normalize` 결과, `featureNames` 순서) 여러 개의 점수(-score_samples, 클수록 이상)."""
    forest, fit = _prepared(model_reference)
    if not len(vectors):
        return []
    values = np.asarray(vectors, dtype=np.float64)
    if values.ndim != 2 or values.shape[1] != len(fit["featureNames"]):
        raise ValueError("feature_schema_mismatch")
    scores = -forest.score_samples(values)
    if not np.isfinite(scores).all():
        raise TrendScoreInvalid("invalid_model_score")
    return [float(score) for score in scores]
