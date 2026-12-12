"""시계열 판정 작업(이상 ML 시계열 틀, contracts/trend-decision.md). Detector 서비스 안의 스레드 1개가 1분마다 회차를 돈다.

회차(`TrendRunner.run_round`)
1. 운영 상태 고정(`pin_operational_state`, 5절): 시계열 틀 항목(`trend_models`)·고정 시 불일치(`trend_frame_mismatch`)를 얻는다
2. 시계열 모델이 없거나 카탈로그 `executable.trend`가 false면 판정 행을 만들지 않고 열린 구간만 닫는다(4절). 열린 구간이 없으면
   쓰기 0건(구간 존재 조회 1번)
3. 모델이 있으면 tick 범위를 정한다: 서버 시각으로 마지막 칸이 닫힌 tick(`t + 120초 ≤ 지금`)까지, 그 모델(버전·W)이 아직 만들지
   않은 tick. 시작 = 이력 시작(활성화 리비전 `changed_at`) 뒤 첫 분 경계. 따라잡기 상한은 `CATCHUP_TICKS_MAX`(아래)
4. tick마다 트랜잭션 1개(`pg_try_advisory_xact_lock(81744, 0)` 아래): 키(산출물 `keyReference` ∪ 창 안 관측 키)마다
   `tick_status` → 창 변수 → 정규화 → 점수 → 판정선(≥) → evidence(`round_evidence`, 크기 검사) → 판정 INSERT. 구간 닫기·열기·갱신과
   판정 INSERT는 (키, tick)마다 savepoint 1개(`detector.trend_store`)
5. 끝 정리: 마지막 T 뒤로 11분 이상 지난 그 모델의 열린 구간을 닫는다(tick이 없는 키 포함)

관측 읽기·집계: `detector.trend_bins.BinWindow`가 칸 단위로 증분 집계한다. 칸 b는 b 닫힘 시각까지 저장된 행을 읽은 뒤 한 번 닫고
(2절 포함 규칙), 행은 열린 칸 누적값에만 남는다. tick의 창 변수·evidence는 닫힌 칸 값으로 만든다.

진행: 모델(버전·W·원본·시간대)마다 메모리 커서(다음 tick)를 두고, 판정 행이 0건인 tick(대상 키 0개)도 진행으로 친다. 프로세스를 새로
띄웠거나 모델이 바뀌었을 때는 DB의 마지막 tick(키 표 ∪ 관측 키로 탐색)과 따라잡기 상한으로 커서를 정하고, 회차마다 DB의 마지막
tick이 커서보다 앞서 있으면(다른 프로세스가 만듦) 커서를 그 뒤로 옮긴다.

따라잡기 상한 `CATCHUP_TICKS_MAX` = 60(1시간): 멈췄다 다시 시작하면 지금부터 60 tick 앞까지만 만들고 그 전 tick은 만들지 않는다
(만들지 않은 분은 구간 틈에 센다 — 8절). 이유: ① 다시 시작한 첫 회차의 관측 읽기 범위가 W + 60분(최대 2시간) 안에 머문다
② 한 시간보다 오래된 이상은 알림 시각(`opened_at` = 지금)과 너무 멀어 새 알림으로서 쓸모가 적다 ③ 포함 규칙이 결정적이라 늦게
만든 tick도 제때 만든 것과 결과가 같으므로 그 안에서는 빠짐없이 만든다. 회차당 tick 수는 `TICKS_PER_ROUND_MAX`(15)로 묶어
한 회차의 고정 리비전이 너무 오래 쓰이지 않게 하고, 남으면 곧바로 다음 회차를 돈다.
"""
from __future__ import annotations

from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta, timezone
import json
import math
import threading
import time
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence
import uuid

import trend_aggregation as ta
import trend_rules as trr
from detector.artifacts import verified_artifact_path
from detector.operational_state import ActiveModel, TrendRule, pin_operational_state
from detector.trend_bins import BinWindow, TrendCapacityExceeded
from detector.trend_store import Episode, Key, ModelRow, TrendStore
from methods.registry import MlMethod, method_for_key

EVIDENCE_SCHEMA = "trend-evidence-v1"
FRAME = "trend"
CATCHUP_TICKS_MAX = 60
TICKS_PER_ROUND_MAX = 15
ROUND_SECONDS = 60.0
SETTLE_SECONDS = 2.0  # 칸 닫힘 직후 커밋 중인 관측이 보이도록 조금 기다린다(14절 한계를 줄임)
EVIDENCE_SAFE_BYTES = ta.EVIDENCE_MAX_BYTES - 1024  # 숫자 표기 차이(파이썬 json ↔ jsonb::text)에 대비한 여유
INITIAL_DELAY_SECONDS = 2.0
MAX_BACKOFF_SECONDS = 300.0
DIRECTIONS = ("higher_is_anomaly", "lower_is_anomaly")

MODE_RUN = "run"
MODE_MISMATCH = "frame_mismatch"
MODE_FAILED = "failure"

STATUS_SUCCEEDED, STATUS_NOT_READY, STATUS_FAILED = "succeeded", "not_ready", "failed"
FAILURE_ARTIFACT, FAILURE_SCORE, FAILURE_EXCEPTION = "artifact_invalid", "invalid_score", "exception"


# ---------- 회차 모델 ----------

@dataclass(frozen=True)
class RoundModel:
    """그 회차에 쓰는 시계열 모델(고정 리비전의 스냅샷 항목 1개) 또는 창 변화 규칙 1개(`rule`, trend-decision.md v2).

    규칙이면 `model`은 None, `revision`은 고정한 룰 세트 리비전, 판정선은 규칙 값, 점수는 max |z|(`trend_rules.score`)다."""
    mode: str
    model: ActiveModel | None
    revision: int
    source_id: uuid.UUID
    lookback: int
    history_start: datetime
    timezone_name: str
    timezone_assumed: bool
    key_reference: Mapping[str, Any] = field(default_factory=dict)
    failure_code: str | None = None
    reference: Mapping[str, str] | None = None
    threshold: float | None = None
    direction: str | None = None
    min_traffic: float = ta.MIN_TRAFFIC
    result_code: str | None = None
    scorer: Callable[[Mapping[str, str], Sequence[Sequence[float]]], list[float]] | None = None
    rule: TrendRule | None = None

    @property
    def keep(self) -> tuple[uuid.UUID, int]:
        """열린 구간을 이어 쓸 수 있는 소유자: ML = (버전, W), 규칙 = (기준값, W)."""
        if self.rule is not None:
            return self.rule.reference_id, self.lookback
        return self.model.config_version_id, self.lookback

    @property
    def method_id(self) -> str:
        return self.rule.id if self.rule is not None else self.model.method_id

    @property
    def version_id(self) -> uuid.UUID | None:
        return None if self.rule is not None else self.model.config_version_id


def _number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _lookback(value: Any) -> int | None:
    return value if type(value) is int and 1 <= value <= ta.LOOKBACK_MINUTES_MAX else None


def _settings_lookback(settings: Any) -> int | None:
    window = settings.get("windowSpec") if isinstance(settings, Mapping) else None
    return _lookback(window.get("lookbackMinutes")) if isinstance(window, Mapping) else None


def check_fit(fit: Mapping[str, Any], settings: Any, *, source_id: uuid.UUID, method_id: str) -> dict[str, Any]:
    """산출물 `fit.json`·버전 행 `training_settings.windowSpec`의 방어 검사(계약 상수 — 칸 1분, 120초, W ≤ 60).
    맞지 않으면 ValueError(→ `artifact_invalid`). 맞으면 판정에 쓰는 값."""
    lookback = _lookback(fit.get("lookbackMinutes"))
    window = settings.get("windowSpec") if isinstance(settings, Mapping) else None
    if lookback is None or fit.get("binMinutes") != ta.BIN_MINUTES or type(fit.get("binMinutes")) is not int \
            or fit.get("allowedLatenessSec") != ta.ALLOWED_LATENESS_SEC or type(fit.get("allowedLatenessSec")) is not int:
        raise ValueError("fit_window_mismatch")
    if not isinstance(window, Mapping) or window.get("binMinutes") != ta.BIN_MINUTES or type(window.get("binMinutes")) is not int \
            or window.get("allowedLatenessSec") != ta.ALLOWED_LATENESS_SEC or type(window.get("allowedLatenessSec")) is not int \
            or window.get("lookbackMinutes") != lookback or type(window.get("lookbackMinutes")) is not int:
        raise ValueError("window_spec_mismatch")
    if fit.get("aggregationRuleVersion") != ta.AGGREGATION_RULE_VERSION or fit.get("featureRecipe") != ta.FEATURE_RECIPE:
        raise ValueError("aggregation_rule_mismatch")
    if fit.get("sourceId") != str(source_id) or fit.get("methodId") != method_id:
        raise ValueError("fit_identity_mismatch")
    threshold = fit.get("threshold")
    if not isinstance(threshold, Mapping) or threshold.get("direction") not in DIRECTIONS:
        raise ValueError("invalid_threshold")
    try:
        value = float(threshold.get("value"))
    except (TypeError, ValueError) as exc:
        raise ValueError("invalid_threshold") from exc
    if not math.isfinite(value) or isinstance(threshold.get("value"), bool):
        raise ValueError("invalid_threshold")
    min_traffic = fit.get("minTraffic")
    if not _number(min_traffic) or min_traffic < 0 or not isinstance(fit.get("keyReference"), Mapping):
        raise ValueError("invalid_fit")
    return {"lookback": lookback, "threshold": value, "direction": threshold["direction"], "min_traffic": min_traffic,
            "key_reference": fit["keyReference"]}


def _fit_reference(root: Path | None, row: ModelRow) -> Mapping[str, Any]:
    """판정 대상 키를 위한 키 표(`fit.json` hash가 맞고 읽을 수 있을 때만, sklearn 없이). 못 읽으면 빈 표 — 관측 키만 판정한다."""
    path = verified_artifact_path(root, row.fit_path, row.fit_hash, suffixes=(".json",))
    if path is None:
        return {}
    try:
        from trend_model import read_fit
        table = read_fit(path).get("keyReference")
    except Exception:  # noqa: BLE001 - 불일치 회차는 키 표 없이도 기록한다
        return {}
    return table if isinstance(table, Mapping) else {}


def resolve_model(store: TrendStore, root: Path | None, model: ActiveModel, revision: int, method: MlMethod | None,
                  mismatch: bool) -> RoundModel | str:
    """회차 모델을 만든다. 판정 행을 쓸 수 없으면(버전·이력 시작·W를 읽지 못함) 사유 문자열 — 그 회차는 쓰기 없이 실패."""
    row = store.model_row(model.config_version_id)
    if row is None:
        return "trend_model_version_unavailable"
    history = store.history_start(revision, model.config_version_id)
    if history is None:
        return "trend_history_start_unavailable"
    timezone_name, assumed = ta.source_timezone(row.clock_basis)
    settings_lookback = _settings_lookback(row.training_settings)
    base = {"model": model, "revision": revision, "source_id": row.source_id, "history_start": history,
            "timezone_name": timezone_name, "timezone_assumed": assumed}
    if mismatch:
        # 10절: W는 버전 행 training_settings.windowSpec.lookbackMinutes. 그것도 읽지 못하면 판정 행 없이 회차 실패.
        if settings_lookback is None:
            return "trend_lookback_unavailable"
        return RoundModel(MODE_MISMATCH, lookback=settings_lookback, key_reference=_fit_reference(root, row), **base)
    from trend_model import TrendArtifactInvalid
    failure, checked, reference, fit = None, None, None, None
    model_path = verified_artifact_path(root, row.model_path, row.model_hash) if row.model_key == model.model_key else None
    fit_path = verified_artifact_path(root, row.fit_path, row.fit_hash, suffixes=(".json",)) \
        if row.model_key == model.model_key else None
    if model_path is None or fit_path is None:
        failure = FAILURE_ARTIFACT
    else:
        reference = {"modelPath": model_path, "fitPath": fit_path}
        try:
            fit = method.adapter.prepare(reference)
            checked = check_fit(fit, row.training_settings, source_id=row.source_id, method_id=model.method_id)
        except TrendArtifactInvalid:
            failure = FAILURE_ARTIFACT
        except ValueError:
            failure = FAILURE_ARTIFACT  # check_fit: 산출물·창 설정이 계약 상수와 다름
        except Exception:  # noqa: BLE001 - 적재 중 그 밖의 오류는 판정 실패 exception
            failure = FAILURE_EXCEPTION
    if failure is not None:
        if settings_lookback is None:
            return "trend_lookback_unavailable"
        # 실패한 모델이라도 판정 대상 키(1절 — 키 표 ∪ 관측 키)에는 failed 행을 남긴다. 키 표는 읽을 수 있을 때만.
        table = fit.get("keyReference") if isinstance(fit, Mapping) else None
        table = table if isinstance(table, Mapping) else _fit_reference(root, row)
        return RoundModel(MODE_FAILED, lookback=settings_lookback, failure_code=failure, key_reference=table, **base)
    return RoundModel(MODE_RUN, lookback=checked["lookback"], key_reference=checked["key_reference"], reference=reference,
                      threshold=checked["threshold"], direction=checked["direction"], min_traffic=checked["min_traffic"],
                      result_code=method.result_code, scorer=method.adapter.score, **base)


def resolve_rule(store: TrendStore, rule: TrendRule, rule_set_revision: int) -> RoundModel | str:
    """창 변화 규칙의 회차 모델. 기준값 행·이력 시작을 읽지 못하면 사유 문자열(그 규칙만 쓰기 없이 건너뜀).
    기준값 문서가 형식·상수·hash 검사를 통과하지 못하면 MODE_FAILED(`artifact_invalid`) — 대상 키에 failed 행을 남긴다."""
    row = store.rule_reference(rule.reference_id)
    if row is None:
        return "trend_rule_reference_unavailable"
    history = store.revision_saved_at(rule.created_at_revision)
    if history is None:
        return "trend_rule_history_start_unavailable"
    timezone_name, assumed = ta.source_timezone(row.clock_basis)
    base = {"model": None, "rule": rule, "revision": rule_set_revision, "source_id": row.source_id, "history_start": history,
            "timezone_name": timezone_name, "timezone_assumed": assumed, "lookback": row.lookback_minutes}
    try:
        document = trr.check_document(row.document, expected_sha256=row.document_sha256)
        if document["lookbackMinutes"] != row.lookback_minutes or document["sourceId"] != str(row.source_id):
            raise trr.ReferenceInvalid("trend_rule_reference_identity_mismatch")
    except ValueError:
        table = row.document.get("keyReference") if isinstance(row.document, Mapping) else None
        return RoundModel(MODE_FAILED, failure_code=FAILURE_ARTIFACT,
                          key_reference=table if isinstance(table, Mapping) else {}, **base)
    return RoundModel(MODE_RUN, key_reference=document["keyReference"], threshold=rule.threshold, direction="higher_is_anomaly",
                      min_traffic=document["minTraffic"], result_code=trr.rule_code(rule.id), **base)


# ---------- evidence ----------

def iso(moment: datetime) -> str:
    return moment.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def window_evidence(model: RoundModel, tick: int) -> dict[str, Any]:
    return {"start": iso(ta.bin_start(tick - model.lookback)), "end": iso(ta.bin_start(tick)),
            "lookbackMinutes": model.lookback, "binMinutes": ta.BIN_MINUTES, "allowedLatenessSec": ta.ALLOWED_LATENESS_SEC,
            "watermarkAt": iso(ta.bin_closes_at(tick - 1)), "timezone": model.timezone_name,
            "timezoneAssumed": model.timezone_assumed}


def evidence(window: Mapping[str, Any], *, summary: Any = None, bins: Any = None, last_bin: Any = None,
             not_ready: Any = None, features: Any = None) -> dict[str, Any]:
    """7절 키를 모두 싣는다(없는 값은 null)."""
    return {"schemaVersion": EVIDENCE_SCHEMA, "window": dict(window), "summary": summary, "bins": bins,
            "lastBin": last_bin, "notReady": not_ready, "features": features}


def evidence_bytes(value: Mapping[str, Any]) -> int:
    """jsonb 문자열 표기(`", "`·`": "` 구분자, UTF-8) 기준 바이트 수(7절 크기 상한)."""
    return len(json.dumps(value, ensure_ascii=False, allow_nan=False).encode("utf-8"))


def bin_evidence(window: BinWindow, key: Key, first: int, tick: int, late: int) -> tuple[dict[str, Any], Any, dict[str, Any]]:
    """(summary, bins, lastBin) — 닫힌 칸 값으로. 창 안 행이 0건이면 bins = null(최소판은 미확인 칸이 없다 — 2절)."""
    values = [window.bin_value(key, index) for index in range(first, tick)]
    arrivals = sum(item["arrivals"] for item in values)
    completions = sum(item["completions"] for item in values)
    summary = {"binCount": tick - first, "arrivals": arrivals, "completions": completions, "lateRows": late,
               "coverageUnknownBins": 0}
    bins = None
    if arrivals + completions:
        bins = {name: [item[name] for item in values]
                for name in ("arrivals", "completions", "elapsedMedianMs", "elapsedP95Ms", "failures", "failureRatio")}
    last_bin = {"binStart": iso(ta.bin_start(tick - 1)), **values[-1], "coverageUnknown": False}
    return summary, bins, last_bin


# ---------- tick 판정(DB 없음) ----------

@dataclass
class Outcome:
    key: Key
    status: str
    evidence: dict[str, Any]
    cause: str | None = None
    failure_code: str | None = None
    anomalous: bool | None = None
    score: float | None = None
    threshold: float | None = None
    direction: str | None = None
    code: str | None = None
    late_rows: int = 0

    @property
    def tick_kind(self) -> str:
        if self.anomalous:
            return ta.TICK_ANOMALY
        return {STATUS_SUCCEEDED: ta.TICK_NORMAL, STATUS_NOT_READY: ta.TICK_NOT_READY}.get(self.status, ta.TICK_FAILED)


def failure_outcome(key: Key, code: str, window: Mapping[str, Any], summary: Any = None, bins: Any = None,
                    last_bin: Any = None, late: int = 0) -> Outcome:
    """`failed`/`failure`. 집계 뒤 실패면 summary·bins·lastBin을 싣고 features는 null(7절). 크기 초과만 summary만 싣는다."""
    return Outcome(key, STATUS_FAILED, evidence(window, summary=summary, bins=bins, last_bin=last_bin), cause="failure",
                   failure_code=code, late_rows=late)


def _reference_keys(model: RoundModel) -> set[Key]:
    keys = set()
    for entry in model.key_reference.values():
        if isinstance(entry, Mapping):
            adapter, process = entry.get("adapterType"), entry.get("processId")
            if isinstance(adapter, str) and adapter and isinstance(process, str) and process:
                keys.add((str(model.source_id), adapter, process))
    return keys


def target_keys(model: RoundModel, window: BinWindow, first: int, tick: int) -> list[Key]:
    """판정 대상 키 = 키 표의 키 ∪ 창 안 칸에 행이 하나라도 있는 키(1절)."""
    return sorted(_reference_keys(model) | window.observed(first, tick))


def judge_tick(model: RoundModel, window: BinWindow, tick: int) -> list[Outcome]:
    """tick 하나의 키별 결과(3절 우선순위: frame_mismatch → failure → coverage_unknown(최소판 없음) → new_key →
    insufficient_history → insufficient_traffic → 점수). 칸 `tick − 1`까지 닫힌 `window`를 받는다."""
    from trend_model import TrendArtifactInvalid, TrendScoreInvalid
    first, watermark = tick - model.lookback, ta.bin_closes_at(tick - 1)
    frame = window_evidence(model, tick)
    keys = target_keys(model, window, first, tick)
    if model.mode == MODE_MISMATCH:
        return [Outcome(key, STATUS_FAILED, evidence(frame), cause="frame_mismatch") for key in keys]
    # 규칙은 이력 시작의 창 검사를 하지 않는다(수집은 규칙과 무관하게 돌고 있었다 — trend-decision.md v2)
    history_ok = model.rule is not None or ta.bin_start(first) >= model.history_start
    outcomes: dict[Key, Outcome] = {}
    ready: list[tuple[Key, list[float], dict[str, Any], Any, dict[str, Any], dict[str, Any], int]] = []
    for key in keys:
        late = window.late_rows(key, first, tick, watermark)
        try:
            summary, bins, last_bin = bin_evidence(window, key, first, tick, late)
        except ValueError:
            outcomes[key] = failure_outcome(key, FAILURE_EXCEPTION, frame, late=late)  # 칸 값을 evidence로 못 만듦
            continue
        if model.mode == MODE_FAILED:
            outcomes[key] = failure_outcome(key, model.failure_code, frame, summary, bins, last_bin, late)
            continue
        reference = model.key_reference.get(ta.key_id(key[1], key[2]))
        reference = reference if isinstance(reference, Mapping) else None
        reason = ta.tick_status(covered=True, reference=reference, history_ok=history_ok,
                                arrivals_w=summary["arrivals"], min_traffic=model.min_traffic)
        if reason is not None:
            detail = {"detail": reason.detail} if reason.detail is not None else None
            outcomes[key] = Outcome(key, STATUS_NOT_READY, evidence(frame, summary=summary, bins=bins, last_bin=last_bin,
                                                                    not_ready=detail), cause=reason.cause, late_rows=late)
            continue
        try:
            values = window.window_values(key, tick, model.lookback)
            vector = ta.normalize(ta.transform(values), reference)
            features = ta.evidence_features(values, vector)
        except Exception:  # noqa: BLE001 - 창 변수·정규화 실패는 그 키만 exception
            outcomes[key] = failure_outcome(key, FAILURE_EXCEPTION, frame, summary, bins, last_bin, late)
            continue
        if model.rule is not None:
            outcomes[key] = rule_outcome(model, key, vector, frame, summary, bins, last_bin, features, late)
            continue
        ready.append((key, vector, summary, bins, last_bin, features, late))
    for item, score in zip(ready, _scores(model, [entry[1] for entry in ready], TrendArtifactInvalid, TrendScoreInvalid)):
        key, _, summary, bins, last_bin, features, late = item
        if isinstance(score, str):
            outcomes[key] = (Outcome(key, STATUS_FAILED, evidence(frame, summary=summary, bins=bins, last_bin=last_bin,
                                                                  features=features),
                                     cause="failure", failure_code=score, late_rows=late) if score == FAILURE_SCORE
                             else failure_outcome(key, score, frame, summary, bins, last_bin, late))
            continue
        anomalous = score >= model.threshold if model.direction == "higher_is_anomaly" else score <= model.threshold
        outcomes[key] = Outcome(key, STATUS_SUCCEEDED, evidence(frame, summary=summary, bins=bins, last_bin=last_bin,
                                                                features=features),
                                anomalous=anomalous, score=score, threshold=model.threshold, direction=model.direction,
                                code=model.result_code if anomalous else None, late_rows=late)
    result = []
    for key in keys:
        outcome = outcomes[key]
        if model.rule is not None:
            outcome.evidence.setdefault("rule", None)  # 규칙 행은 `rule` 키를 항상 둔다(점수 없으면 null)
        try:
            size = evidence_bytes(outcome.evidence)
        except ValueError:
            size = ta.EVIDENCE_MAX_BYTES + 1
        if size > EVIDENCE_SAFE_BYTES:
            # 7절: 넘으면 failed/failure/exception(bins·lastBin·features null, summary만)
            outcome = failure_outcome(key, FAILURE_EXCEPTION, frame, outcome.evidence.get("summary"), late=outcome.late_rows)
        result.append(outcome)
    return result


def rule_outcome(model: RoundModel, key: Key, vector: list[float], frame: Mapping[str, Any], summary: Any, bins: Any,
                 last_bin: Any, features: Any, late: int) -> Outcome:
    """창 변화 규칙 점수(max |z|)·판정(≥ 판정선)·evidence `rule`(넘은 특성)."""
    score = trr.score(vector)
    anomalous = score >= model.threshold
    body = evidence(frame, summary=summary, bins=bins, last_bin=last_bin, features=features)
    body["rule"] = trr.rule_evidence(vector, model.threshold)
    return Outcome(key, STATUS_SUCCEEDED, body, anomalous=anomalous, score=score, threshold=model.threshold,
                   direction="higher_is_anomaly", code=model.result_code if anomalous else None, late_rows=late)


def _scores(model: RoundModel, vectors: list[list[float]], artifact_error: type, score_error: type) -> list[float | str]:
    """점수 또는 실패 코드. 묶음 점수가 비유한으로 실패하면 하나씩 다시 매겨 그 키만 `invalid_score`로 둔다."""
    if not vectors:
        return []

    def one(batch: list[list[float]]) -> list[float | str]:
        scores = model.scorer(model.reference, batch)
        if len(scores) != len(batch):
            raise RuntimeError("score_count_mismatch")
        return [float(value) if _number(value) else FAILURE_SCORE for value in scores]

    try:
        return one(vectors)
    except score_error:
        found: list[float | str] = []
        for vector in vectors:
            try:
                found.extend(one([vector]))
            except score_error:
                found.append(FAILURE_SCORE)
            except artifact_error:
                found.append(FAILURE_ARTIFACT)
            except Exception:  # noqa: BLE001
                found.append(FAILURE_EXCEPTION)
        return found
    except artifact_error:
        return [FAILURE_ARTIFACT] * len(vectors)
    except Exception:  # noqa: BLE001 - 그 밖의 점수 오류는 묶음 전체 exception
        return [FAILURE_EXCEPTION] * len(vectors)


# ---------- 쓰기 ----------

MINUTE = timedelta(minutes=1)


def _decision_row(model: RoundModel, tick_at: datetime, outcome: Outcome, episode_id: int | None) -> dict[str, Any]:
    rule = model.rule
    body = outcome.evidence if rule is None or "rule" in outcome.evidence else {**outcome.evidence, "rule": None}
    return {"source_id": model.source_id, "adapter_type": outcome.key[1], "process_id": outcome.key[2], "tick_at": tick_at,
            "lookback_minutes": model.lookback, "method_id": model.method_id,
            "model_version_id": model.version_id, "frame": FRAME,
            "active_model_set_revision": None if rule else model.revision, "status": outcome.status, "anomalous": outcome.anomalous,
            "code": outcome.code, "cause": outcome.cause, "failure_code": outcome.failure_code, "score": outcome.score,
            "threshold": outcome.threshold, "direction": outcome.direction, "episode_id": episode_id,
            "evidence": body, "rule_set_revision": model.revision if rule else None,
            "reference_id": rule.reference_id if rule else None}


def episode_step(store: TrendStore, model: RoundModel, episode: Episode | None, tick_at: datetime,
                 outcome: Outcome) -> tuple[int | None, Episode | None]:
    """그 키의 tick 하나로 구간을 닫기·열기·갱신한다(8절). (판정 행 episode_id, 이 tick 뒤 열린 구간)."""
    gap = ta.EPISODE_GAP_MINUTES
    rule = model.rule
    owner = None if episode is None else episode.reference_id if rule is not None else episode.model_version_id
    if episode is not None and (owner, episode.lookback_minutes) != model.keep:
        store.close_episode(episode.id)  # 회차 처음 정리 뒤에 남은 다른 모델의 구간(방어)
        episode = None
    if outcome.anomalous:
        if episode is not None and tick_at <= episode.last_anomalous_tick_at:
            episode = replace(episode, first_tick_at=min(episode.first_tick_at, tick_at),
                              anomalous_ticks=episode.anomalous_ticks + 1, max_score=max(episode.max_score, outcome.score))
            store.update_episode(episode)
        elif episode is not None and (tick_at - episode.last_anomalous_tick_at) // MINUTE - 1 <= gap:
            between = store.count_not_ready(outcome.key, episode.last_anomalous_tick_at, tick_at) if rule is None else \
                store.count_not_ready(outcome.key, episode.last_anomalous_tick_at, tick_at, method_id=rule.id)
            episode = replace(episode, last_anomalous_tick_at=tick_at, anomalous_ticks=episode.anomalous_ticks + 1,
                              not_ready_minutes=episode.not_ready_minutes + between,
                              max_score=max(episode.max_score, outcome.score))
            store.update_episode(episode)
        else:
            if episode is not None:
                store.close_episode(episode.id)  # (a) 틈 > 10: 같은 트랜잭션에서 앞 구간을 먼저 닫고 새 구간을 연다
            if rule is None:
                episode_id = store.open_episode(outcome.key, model.model.method_id, model.model.config_version_id,
                                                model.lookback, tick_at, outcome.score)
                episode = Episode(episode_id, outcome.key, model.model.config_version_id, model.lookback, tick_at, tick_at,
                                  1, 0, outcome.score)
            else:
                episode_id = store.open_rule_episode(outcome.key, rule.id, rule.reference_id, rule.severity, model.revision,
                                                     model.lookback, tick_at, outcome.score)
                episode = Episode(episode_id, outcome.key, None, model.lookback, tick_at, tick_at, 1, 0, outcome.score,
                                  rule.id, rule.reference_id)
        return episode.id, episode
    if episode is not None and tick_at - episode.last_anomalous_tick_at >= (gap + 1) * MINUTE:
        store.close_episode(episode.id)
        return None, None
    return None, episode


def write_tick(store: TrendStore, model: RoundModel, tick: int, outcomes: Sequence[Outcome]) -> int:
    """tick 하나를 쓴다(호출자가 잠금을 잡은 트랜잭션 안). 실제로 들어간 판정 행 수."""
    tick_at = ta.bin_start(tick)
    episodes = store.open_episodes(model.source_id) if model.rule is None else \
        store.open_rule_episodes(model.source_id, model.rule.id)
    inserted = 0
    for outcome in outcomes:
        store.savepoint()
        after = episodes.get(outcome.key)
        try:
            episode_id, after = episode_step(store, model, after, tick_at, outcome)
            decision_id = store.insert_decision(_decision_row(model, tick_at, outcome, episode_id))
        except Exception:  # noqa: BLE001 - 그 키만 exception 판정으로 남긴다(구간은 그대로)
            store.rollback_to_savepoint()
            after = episodes.get(outcome.key)
            fallback = failure_outcome(outcome.key, FAILURE_EXCEPTION, outcome.evidence["window"],
                                       outcome.evidence.get("summary"), outcome.evidence.get("bins"),
                                       outcome.evidence.get("lastBin"), outcome.late_rows)
            store.savepoint()
            try:
                decision_id = store.insert_decision(_decision_row(model, tick_at, fallback, None))
            except Exception:
                store.rollback_to_savepoint()
                raise
        if decision_id is None:
            store.rollback_to_savepoint()  # 이미 있는 (키, tick): 첫 결과 유지, 이 tick의 구간 변경도 되돌림
            continue
        store.release_savepoint()
        inserted += 1
        if after is None:
            episodes.pop(outcome.key, None)
        else:
            episodes[outcome.key] = after
    return inserted


# ---------- 진행 상태 ----------

@dataclass
class TickState:
    """모델(버전·W·원본·시간대) 하나의 메모리 상태: 칸 증분 집계와 다음 tick 커서."""
    identity: tuple
    window: BinWindow
    next_tick: int


# ---------- 회차 ----------

@dataclass
class RoundReport:
    status: str = "idle"
    reason: str | None = None
    keys: int = 0
    ticks: int = 0
    decisions: int = 0
    late_rows: int = 0
    closed_episodes: int = 0
    rows_read: int = 0
    elapsed_ms: float = 0.0
    wait_seconds: float = ROUND_SECONDS
    # 창 변화 규칙 단계(규칙마다 1개, 없으면 빈 목록 — 로그 줄에 키를 두지 않음)
    rules: list[dict[str, Any]] = field(default_factory=list)

    def line(self) -> dict[str, Any]:
        line = {"event": "trend_round", "status": self.status, "reason": self.reason, "keys": self.keys,
                "ticks": self.ticks, "decisions": self.decisions, "lateRows": self.late_rows,
                "closedEpisodes": self.closed_episodes, "rowsRead": self.rows_read, "elapsedMs": round(self.elapsed_ms, 1)}
        if self.rules:
            line["rules"] = self.rules
        return line


def _reason(exc: BaseException) -> str:
    return (str(exc) if isinstance(exc, ValueError) else type(exc).__name__)[:100]


class TrendRunner:
    def __init__(self, conn: Any, root: Path | None, *, store: TrendStore | None = None):
        self.conn = conn
        self.root = root
        self.store = store or TrendStore(conn)
        self.state: TickState | None = None
        self.rule_states: dict[str, TickState] = {}

    def run_round(self) -> RoundReport:
        started = time.monotonic()
        report = RoundReport()
        try:
            self._round(report)
        except TrendCapacityExceeded as exc:
            # 열린 칸 행이 메모리 상한을 넘음: OOM 대신 그 회차를 실패로 남기고 상태를 버린다(쓰기 없음 — 그 tick 트랜잭션은 되돌림)
            self.store.rollback()
            self.state = None
            self.rule_states.clear()
            report.status, report.reason = "failed", str(exc)
        finally:
            report.elapsed_ms = (time.monotonic() - started) * 1000
        return report

    def _round(self, report: RoundReport) -> None:
        try:
            state = pin_operational_state(self.conn)
            self.store.commit()
        except Exception as exc:  # noqa: BLE001 - 고정 실패 회차는 쓰기 없이 끝낸다(행 판정도 같은 이유로 실패한다)
            self.store.rollback()
            report.status, report.reason = "failed", "pin:" + _reason(exc)
            return
        self._model_round(state, report)
        self._rule_round(state, report)

    def _model_round(self, state: Any, report: RoundReport) -> None:
        models = state.trend_models
        if not models:
            return self._close_only(report, "no_trend_model")
        if len(models) > 1:
            report.status, report.reason = "failed", "trend_models_ambiguous"  # 저장 검증을 거치지 않은 집합: 쓰지 않음
            return
        model = models[0]
        mismatch = model.method_id in state.trend_frame_mismatch
        method = method_for_key(model.model_key)
        if not mismatch and (method is None or not method.executable_trend):
            return self._close_only(report, "not_executable")
        resolved = resolve_model(self.store, self.root, model, state.revisions.active_model_set_revision, method, mismatch)
        self.store.commit()
        if isinstance(resolved, str):
            report.status, report.reason = "failed", resolved
            return
        if resolved.mode != MODE_RUN:
            report.reason = resolved.mode if resolved.mode == MODE_MISMATCH else f"{MODE_FAILED}:{resolved.failure_code}"
        self._ticks(resolved, report)

    def _rule_round(self, state: Any, report: RoundReport) -> None:
        """창 변화 규칙 단계(trend-decision.md v2). 시계열 ML과 독립 — 모델이 없어도 켜진 규칙마다 tick을 만든다.
        규칙이 없으면 열린 규칙 구간만 닫는다(없으면 조회 1번). 판독 실패(`trend_rules_error`)면 쓰지 않고 다음 회차에 다시 본다."""
        error = getattr(state, "trend_rules_error", None)
        if error:
            report.rules.append({"status": "failed", "reason": error})
            return
        rules = tuple(getattr(state, "trend_rules", ()))
        store = self.store
        resolved: list[RoundModel] = []
        for rule in rules:
            model = resolve_rule(store, rule, state.revisions.rule_set_revision)
            store.commit()
            if isinstance(model, str):
                report.rules.append({"ruleId": rule.id, "status": "failed", "reason": model})
                continue
            resolved.append(model)
        for gone in set(self.rule_states) - {model.rule.id for model in resolved}:
            del self.rule_states[gone]
        if store.has_open_rule_episodes():
            if not store.try_lock():
                store.rollback()
                report.rules.append({"status": "skipped"})
                return
            report.closed_episodes += store.close_rule_episodes([(model.rule.id, model.rule.reference_id) for model in resolved])
        store.commit()
        for model in resolved:
            part = RoundReport()
            self._ticks(model, part)
            report.rules.append({"ruleId": model.rule.id, "status": part.status, "reason": None if model.mode == MODE_RUN
                                 else f"{MODE_FAILED}:{model.failure_code}", "ticks": part.ticks, "decisions": part.decisions})
            report.closed_episodes += part.closed_episodes
            report.rows_read += part.rows_read
            report.late_rows += part.late_rows
            report.wait_seconds = min(report.wait_seconds, part.wait_seconds)

    def _close_only(self, report: RoundReport, reason: str) -> None:
        """4절: 판정 행 없이 열린 구간만 닫는다. 열린 구간이 없으면 조회 1번으로 끝(쓰기 0건)."""
        report.reason = reason
        if not self.store.has_open_episodes():
            self.store.commit()
            return
        if not self.store.try_lock():
            self.store.rollback()
            report.status = "skipped"
            return
        report.closed_episodes = self.store.close_open_episodes()
        self.store.commit()
        report.status = "closed"

    def _tick_state(self, model: RoundModel, lower: int) -> TickState:
        """모델(버전·W·원본·시간대)이 같고 커서가 따라잡기 범위 안이면 기존 상태, 아니면 `lower`에서 새로 시작한다."""
        identity = (*model.keep, model.source_id, model.timezone_name)
        state = self.state if model.rule is None else self.rule_states.get(model.rule.id)
        if state is None or state.identity != identity or state.next_tick < lower:
            keep = max(model.lookback, ta.SHORT_WINDOW_BINS)
            state = TickState(identity, BinWindow(model.source_id, model.timezone_name, keep, lower - keep), lower)
            if model.rule is None:
                self.state = state
            else:
                self.rule_states[model.rule.id] = state
        return state

    def _ticks(self, model: RoundModel, report: RoundReport) -> None:
        store = self.store
        if not store.try_lock():
            store.rollback()
            report.status = "skipped"
            return
        now, now_clock = store.now(), time.monotonic()
        # 8절 (b): 그 회차 모델(버전·W)과 다른 열린 구간을 닫는다. 불일치 회차는 실행 불가와 같이 모두 닫는다.
        # 규칙의 다른 기준값 구간은 규칙 단계 처음(close_rule_episodes)이 닫는다.
        if model.rule is None:
            report.closed_episodes += store.close_open_episodes(None if model.mode == MODE_MISMATCH else model.keep)
        t_max = math.floor((now.timestamp() - ta.ALLOWED_LATENESS_SEC) / 60)
        lower = max(math.ceil(model.history_start.timestamp() / 60), t_max - CATCHUP_TICKS_MAX + 1)
        if lower > t_max:
            store.commit()
            report.wait_seconds = _wait(t_max, now, now_clock)
            return
        state = self._tick_state(model, lower)
        window = state.window
        read_before = window.rows_read
        lock_lost = False
        try:
            # 커서: 새 상태면 lower까지 칸을 채운 뒤(관측 키를 알게 됨) DB의 마지막 tick으로 맞추고, 기존 상태도 다른 프로세스가
            # 앞서 만든 tick이 있으면 그 뒤로 옮긴다(같은 tick을 다시 쓰지 않게 — 다시 써도 ON CONFLICT로 바뀌지 않는다).
            # 닫을 수 있는 칸은 서버 시각으로 닫힌 칸(t_max − 1)까지다 — 그 뒤 칸은 아직 행이 더 올 수 있다
            window.advance(store, min(state.next_tick, t_max) - 1)
            keys = _reference_keys(model) | window.keys()
            last = store.last_tick(model.source_id, model.model.config_version_id, model.lookback, keys,
                                   ta.bin_start(lower), ta.bin_start(t_max)) if model.rule is None else \
                store.last_rule_tick(model.source_id, model.rule.id, keys, ta.bin_start(lower), ta.bin_start(t_max))
            if last is not None:
                state.next_tick = max(state.next_tick, ta.bin_of(last) + 1)
            in_transaction = True
            while state.next_tick <= t_max and report.ticks < TICKS_PER_ROUND_MAX:
                if not in_transaction:
                    if not store.try_lock():
                        store.rollback()
                        lock_lost = True
                        break
                    in_transaction = True
                tick = state.next_tick
                window.advance(store, tick - 1)
                outcomes = judge_tick(model, window, tick)
                inserted = write_tick(store, model, tick, outcomes)
                report.closed_episodes += _expire(store, model, ta.bin_start(tick - ta.EPISODE_GAP_MINUTES - 1))
                store.commit()
                in_transaction = False
                # 판정 행이 0건인 tick(대상 키 0개)도 진행으로 친다
                state.next_tick = tick + 1
                report.status = "completed"
                report.ticks += 1
                report.keys = max(report.keys, len(outcomes))
                report.decisions += inserted
                report.late_rows += sum(item.late_rows for item in outcomes)
            if in_transaction:
                # 새 tick이 없는 회차: 마지막 tick 기준 끝 정리(tick이 없는 키의 열린 구간)
                report.closed_episodes += _expire(store, model, ta.bin_start(state.next_tick - 1 - ta.EPISODE_GAP_MINUTES - 1))
                store.commit()
        finally:
            report.rows_read += window.rows_read - read_before
        # 대기: 실제로 남은 tick이 있을 때만 곧바로 다음 회차(운영 상태를 다시 고정). 잠금을 잃었으면 보통 간격.
        report.wait_seconds = 0.0 if state.next_tick <= t_max and not lock_lost else _wait(t_max, now, now_clock)


def _expire(store: TrendStore, model: RoundModel, through: datetime) -> int:
    if model.rule is None:
        return store.expire_open_episodes(*model.keep, through)
    return store.expire_rule_episodes(model.rule.id, through)


def _wait(t_max: int, now: datetime, now_clock: float) -> float:
    """다음 tick(`t_max + 1`)의 닫힘 시각 + `SETTLE_SECONDS`까지(1~60초)."""
    due = (t_max + 1) * 60 + ta.ALLOWED_LATENESS_SEC + SETTLE_SECONDS
    return min(ROUND_SECONDS, max(1.0, due - now.timestamp() - (time.monotonic() - now_clock)))


# ---------- 서비스 스레드 ----------

def trend_enabled(value: str | None) -> bool:
    """`DETECTOR_TREND_ENABLED`: 없으면 켬. `true`·`1` 켬, `false`·`0` 끔, 그 밖은 시작 실패."""
    if value is None:
        return True
    if value in ("true", "1"):
        return True
    if value in ("false", "0"):
        return False
    raise ValueError("invalid_detector_trend_enabled: true|false|1|0")


def wait_after_failure(failures: int) -> float:
    return min(MAX_BACKOFF_SECONDS, ROUND_SECONDS * 2 ** min(max(failures - 1, 0), 8))


class TrendLoop:
    """Detector 서비스 프로세스 안의 시계열 판정 스레드 1개. 회차 예외는 로그 한 줄만 남기고 다음 회차에 새로 시도한다
    (행 판정 작업자에 영향 없음). 쓰는 회차는 DB 잠금(81744, 0)으로 프로세스 전체에서 하나다."""

    def __init__(self, database_url: str, root: Path | None, *, connect: Callable[[str], Any] | None = None,
                 emit: Callable[[dict[str, Any]], None] | None = None, initial_delay: float = INITIAL_DELAY_SECONDS):
        self.database_url, self.root = database_url, root
        self.connect = connect
        self.emit = emit or (lambda line: print(json.dumps(line, ensure_ascii=False, default=str), flush=True))
        self.initial_delay = initial_delay
        self.stop_event = threading.Event()
        self.thread = threading.Thread(target=self._run, name="detector-trend", daemon=True)

    def start(self) -> "TrendLoop":
        self.thread.start()
        return self

    def stop(self, timeout: float = 10.0) -> None:
        self.stop_event.set()
        if self.thread.is_alive():
            self.thread.join(timeout)

    def _run(self) -> None:
        conn, runner, failures, wait = None, None, 0, self.initial_delay
        while not self.stop_event.wait(wait):
            try:
                if conn is None or conn.closed or getattr(conn, "broken", False):
                    if self.connect is None:
                        import psycopg
                        conn = psycopg.connect(self.database_url)
                    else:
                        conn = self.connect(self.database_url)
                    runner = TrendRunner(conn, self.root)
                report = runner.run_round()
                self.emit(report.line())
                failures = failures + 1 if report.status == "failed" else 0
                wait = report.wait_seconds if report.status != "failed" else wait_after_failure(failures)
            except Exception as exc:  # noqa: BLE001 - 회차 실패는 다음 회차에 다시 시도한다
                failures += 1
                self.emit({"event": "trend_round", "status": "failed", "reason": _reason(exc)})
                conn = _discard(conn)
                runner = None
                wait = wait_after_failure(failures)
        _discard(conn)


def _discard(conn: Any) -> None:
    if conn is None:
        return None
    try:
        conn.rollback()
    except Exception:  # noqa: BLE001
        pass
    try:
        conn.close()
    except Exception:  # noqa: BLE001
        pass
    return None


def start_trend_loop(database_url: str, root: Path | None) -> TrendLoop:
    return TrendLoop(database_url, root).start()
