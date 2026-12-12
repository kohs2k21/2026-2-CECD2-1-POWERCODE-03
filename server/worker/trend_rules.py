"""창 변화 규칙(robust z) — 이상 징후 규칙(SR)의 창 규칙 종류 공용 계산(contracts/rule-set.md v4, trend-decision.md v2).

판정·기준 학습이 같은 함수를 쓴다. z 계산은 새로 만들지 않는다: 창 값 `trend_aggregation.window_values` → `transform`(log1p) →
`normalize`(1.4826 × MAD, `MAD_FLOOR`, ±`Z_CLIP` 자름)이 만든 6개 z 그대로다.
- 점수 = max |z|(6개), 판정 = 점수 ≥ 판정선(float64, 시계열 ML·연구 `at_or_above`와 같은 방향)
- 판정선 범위 0 < t ≤ `Z_CLIP`(10). 10 초과는 자른 z로는 절대 울리지 않는다
- 넘은 특성(`exceeded`) = |z| ≥ 판정선인 특성, |z| 내림차순(같으면 특성 순서)
- 판정선 추천(`thresholds_for_budgets`) = 연구 `metrics.thresholds_for_budgets`와 같은 규칙(서버 코드로 옮김):
  점수 높은 값부터 같은 값 묶음 단위로 내려가며 경보 (키, 분)을 더하고, 묶음 수(같은 키에서 틈 ≤ 10분이면 한 묶음)가
  하루 예산 × 일수를 넘거나 경보 (키, 분) 비율이 1%를 넘는 첫 값 바로 앞에서 멈춘다. 첫 값부터 넘으면 판정선 없음(null)
- 기준값 문서 형식 `trend-rule-reference-v1`(DB 표 `ops_trend_rule_references`.document). SHA-256은 정규 JSON 기준
"""
from __future__ import annotations

import hashlib
import json
import math
import re
from typing import Any, Iterable, Mapping, Sequence

import trend_aggregation as ta

KIND = "robust_z"
ID_PREFIX = "soft:trend_robust_z-"
ID_PATTERN = re.compile(r"^soft:trend_robust_z-[0-9a-f]{8}$")
METHOD_VERSION = "trend-robust-z-v1"
FORMAT_VERSION = "trend-rule-reference-v1"
THRESHOLD_POLICY = "trend-rule-alert-budget-v1"
THRESHOLD_MAX = float(ta.Z_CLIP)
MAX_RULES = 4
SEVERITIES = ("info", "warning", "critical")
ALERT_BUDGET_DEFAULT = 6
ALERT_BUDGET_MIN = 1
ALERT_BUDGET_MAX = 48
MAX_ALERT_SHARE = 0.01
PERCENTILES = (("p95", 0.95), ("p99", 0.99))
DOCUMENT_KEYS = ("formatVersion", "kind", "sourceId", "snapshotId", "aggregationKey", "aggregationRuleVersion", "featureRecipe",
                 "featureNames", "logFeatures", "timezone", "timezoneAssumed", "binMinutes", "lookbackMinutes", "allowedLatenessSec",
                 "clip", "madScale", "madFloor", "minTraffic", "minReferenceActiveBins", "episodeGapMinutes", "keyReference",
                 "sourceTimeSplit", "recommendation")


def rule_code(rule_id: str) -> str:
    """결과 코드 = 소프트룰과 같은 규칙(`SOFT_<키 대문자, - → _>`)."""
    return "SOFT_" + rule_id.split(":", 1)[1].upper().replace("-", "_")


def score(z: Sequence[float]) -> float:
    if len(z) != len(ta.FEATURE_NAMES):
        raise ValueError("feature_schema_mismatch")
    return max(abs(float(value)) for value in z)


def exceeded(z: Sequence[float], threshold: float) -> list[dict[str, Any]]:
    """|z| ≥ 판정선인 특성 `{feature, z}`, |z| 내림차순(같으면 특성 순서). z는 evidence와 같이 `round_evidence`."""
    found = [(abs(float(value)), position, name, float(value))
             for position, (name, value) in enumerate(zip(ta.FEATURE_NAMES, z)) if abs(float(value)) >= threshold]
    found.sort(key=lambda item: (-item[0], item[1]))
    return [{"feature": name, "z": ta.round_evidence(value)} for _, _, name, value in found]


def rule_evidence(z: Sequence[float], threshold: float) -> dict[str, Any]:
    """evidence `rule` 키(점수 낸 tick만)."""
    return {"kind": KIND, "maxAbsZ": ta.round_evidence(score(z)), "threshold": ta.round_evidence(float(threshold)),
            "exceeded": exceeded(z, threshold)}


def valid_threshold(value: Any) -> bool:
    return not isinstance(value, bool) and isinstance(value, (int, float)) and math.isfinite(value) and 0 < value <= THRESHOLD_MAX


# ---------- 묶음 수·판정선 추천 ----------

def count_episodes(units: Iterable[tuple[Any, int, float]], threshold: float, gap_minutes: int = ta.EPISODE_GAP_MINUTES) -> int:
    """(키, tick, 점수) 중 점수 ≥ 판정선인 tick을 키마다 묶은 수(같은 키 다음 tick 틈 = 거리 − 1 ≤ gap이면 한 묶음)."""
    by_key: dict[Any, set[int]] = {}
    for key, tick, value in units:
        if float(value) >= threshold:
            by_key.setdefault(key, set()).add(int(tick))
    total = 0
    for ticks in by_key.values():
        previous = None
        for tick in sorted(ticks):
            if previous is None or tick - previous - 1 > gap_minutes:
                total += 1
            previous = tick
    return total


def thresholds_for_budgets(units: Sequence[tuple[Any, int, float]], per_day: Sequence[float], days: float, *,
                           max_alert_share: float | None = MAX_ALERT_SHARE,
                           gap_minutes: int = ta.EPISODE_GAP_MINUTES) -> dict[float, dict[str, Any]]:
    """연구 `metrics.thresholds_for_budgets`(주입 라벨·제외 없음)와 같은 규칙. units = (키, tick, 점수), 같은 (키, tick)은 최댓값.

    결과 `threshold`가 None이면 가장 높은 점수에서 이미 예산 또는 비율을 넘는다(아무것도 울리지 않는 값 = 추천값 없음).
    `stoppedBy`: 'episodes' | 'share' | 'none'.
    """
    best: dict[tuple[Any, int], float] = {}
    for key, tick, value in units:
        value = float(value)
        if not math.isfinite(value):
            raise ValueError("invalid_score")
        slot = (key, int(tick))
        if slot not in best or value > best[slot]:
            best[slot] = value
    total = len(best)
    budgets = {value: value * days for value in per_day}
    if not total:
        return {value: {"threshold": None, "episodes": 0, "episodesPerDay": 0.0 if days else None, "budget": budgets[value],
                        "alertShare": None, "stoppedBy": "none"} for value in per_day}
    ordered = sorted(best.items(), key=lambda item: -item[1])
    alerted: dict[Any, set[int]] = {}
    episodes = count = 0
    state = {value: {"threshold": None, "kept": (0, 0), "stopped": None} for value in per_day}
    open_budgets = set(per_day)
    reach = gap_minutes + 1
    position = 0
    while position < total and open_budgets:
        level = ordered[position][1]
        level_episodes, level_count = episodes, count
        while position < total and ordered[position][1] == level:
            (key, tick), _ = ordered[position]
            members = alerted.setdefault(key, set())
            if tick not in members:
                left = next((tick - d for d in range(1, reach + 1) if tick - d in members), None)
                right = next((tick + d for d in range(1, reach + 1) if tick + d in members), None)
                delta = 1 - (left is not None) - (right is not None)
                if left is not None and right is not None and right - left - 1 <= gap_minutes:
                    delta += 1  # 두 이웃이 이미 한 묶음이었다
                level_episodes += delta
                level_count += 1
                members.add(tick)
            position += 1
        share_breach = max_alert_share is not None and level_count / total > max_alert_share
        for value in open_budgets:
            if level_episodes > budgets[value]:
                state[value]["stopped"] = "episodes"
            elif share_breach:
                state[value]["stopped"] = "share"
            else:
                state[value]["threshold"] = float(level)
                state[value]["kept"] = (level_episodes, level_count)
        open_budgets = {value for value in open_budgets if state[value]["stopped"] is None}
        episodes, count = level_episodes, level_count
    result = {}
    for value in per_day:
        kept_episodes, kept_count = state[value]["kept"]
        result[value] = {"threshold": state[value]["threshold"], "episodes": kept_episodes,
                         "episodesPerDay": kept_episodes / days if days else None, "budget": budgets[value],
                         "alertShare": kept_count / total, "stoppedBy": state[value]["stopped"] or "none"}
    return result


def percentile(values: Sequence[float], q: float) -> float | None:
    """선형 보간 분위수(numpy 기본 `linear`와 같음). 빈 목록은 None."""
    ordered = sorted(float(value) for value in values)
    if not ordered:
        return None
    position = (len(ordered) - 1) * q
    low = math.floor(position)
    high = min(low + 1, len(ordered) - 1)
    return ordered[low] + (ordered[high] - ordered[low]) * (position - low)


def span_days(ticks: Iterable[int]) -> float:
    """tick 시각 범위(마지막 − 처음 + 1분)를 일로. 빈 목록은 0."""
    ticks = list(ticks)
    return (max(ticks) - min(ticks) + 1) / 1440 if ticks else 0.0


# ---------- 기준값 문서 ----------

def canonical_json(document: Mapping[str, Any]) -> str:
    return json.dumps(document, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)


def document_sha256(document: Mapping[str, Any]) -> str:
    return hashlib.sha256(canonical_json(document).encode("utf-8")).hexdigest()


def constants(lookback_minutes: int) -> dict[str, Any]:
    """기준값 문서에 기록하는 창·변수 상수. Detector는 공용 모듈 값과 하나라도 다르면 그 규칙을 `artifact_invalid`로 둔다."""
    return {"aggregationKey": ta.AGGREGATION_KEY, "aggregationRuleVersion": ta.AGGREGATION_RULE_VERSION,
            "featureRecipe": ta.FEATURE_RECIPE, "featureNames": list(ta.FEATURE_NAMES), "logFeatures": sorted(ta.LOG_FEATURES),
            "binMinutes": ta.BIN_MINUTES, "lookbackMinutes": lookback_minutes, "allowedLatenessSec": ta.ALLOWED_LATENESS_SEC,
            "clip": ta.Z_CLIP, "madScale": ta.MAD_SCALE, "madFloor": dict(ta.MAD_FLOOR), "minTraffic": ta.MIN_TRAFFIC,
            "minReferenceActiveBins": ta.MIN_REFERENCE_ACTIVE_BINS, "episodeGapMinutes": ta.EPISODE_GAP_MINUTES}


class ReferenceInvalid(ValueError):
    """기준값 문서가 잘못됐다(판정 실패 `artifact_invalid`)."""


def check_document(document: Any, *, expected_sha256: str | None = None) -> dict[str, Any]:
    """기준값 문서 형식·상수·hash 검사. 통과하면 문서를 돌려준다."""
    if not isinstance(document, Mapping) or set(document) != set(DOCUMENT_KEYS) or document.get("formatVersion") != FORMAT_VERSION \
            or document.get("kind") != KIND:
        raise ReferenceInvalid("invalid_trend_rule_reference")
    lookback = document.get("lookbackMinutes")
    if isinstance(lookback, bool) or lookback not in ta.LOOKBACK_CHOICES:
        raise ReferenceInvalid("invalid_trend_rule_reference")
    expected = constants(lookback)
    if any(document[key] != value for key, value in expected.items()):
        raise ReferenceInvalid("trend_rule_reference_constants_mismatch")
    if not isinstance(document.get("keyReference"), Mapping) or not isinstance(document.get("timezone"), str):
        raise ReferenceInvalid("invalid_trend_rule_reference")
    if expected_sha256 is not None and document_sha256(document) != expected_sha256:
        raise ReferenceInvalid("trend_rule_reference_hash_mismatch")
    return dict(document)
