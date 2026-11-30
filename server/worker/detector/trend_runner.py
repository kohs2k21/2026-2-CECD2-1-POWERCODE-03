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

관측 읽기: `data_observations`(PROCESS 층) `persisted_at` 범위를 증분으로 읽어 프로세스 메모리에 둔다(`RowCache`). tick마다 그 tick의
`watermarkAt` 이하에 저장된 행만 공용 집계(`aggregate_rows(apply_lateness=True)`)에 넣는다 — 칸마다 그 칸 닫힘 시각 이하의
`persisted_at`만 들어간다(2절 포함 규칙).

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
from detector.artifacts import verified_artifact_path
from detector.operational_state import ActiveModel, pin_operational_state
from detector.trend_store import Episode, Key, ModelRow, TrendStore
from methods.registry import MlMethod, method_for_key

EVIDENCE_SCHEMA = "trend-evidence-v1"
FRAME = "trend"
CATCHUP_TICKS_MAX = 60
TICKS_PER_ROUND_MAX = 15
ROUND_SECONDS = 60.0
SETTLE_SECONDS = 2.0  # 칸 닫힘 직후 커밋 중인 관측이 보이도록 조금 기다린다(14절 한계를 줄임)
READ_OVERLAP_SECONDS = 60  # 증분 읽기 때 앞 읽기 끝에서 이만큼 겹쳐 다시 읽는다(늦게 커밋된 행, id로 중복 제거)
EARLY_MARGIN_SECONDS = 300  # 원천 시각이 저장 시각보다 조금 앞선(시계 차이) 행까지 읽는 여유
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
    """그 회차에 쓰는 시계열 모델(고정 리비전의 스냅샷 항목 1개)."""
    mode: str
    model: ActiveModel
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

    @property
    def keep(self) -> tuple[uuid.UUID, int]:
        return self.model.config_version_id, self.lookback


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


def _mismatch_reference(root: Path | None, row: ModelRow) -> Mapping[str, Any]:
    """frame 불일치 회차의 판정 대상 키를 위한 키 표(읽을 수 있을 때만, sklearn 없이). 못 읽으면 관측 키만 쓴다."""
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
        return RoundModel(MODE_MISMATCH, lookback=settings_lookback, key_reference=_mismatch_reference(root, row), **base)
    from trend_model import TrendArtifactInvalid
    failure, checked, reference = None, None, None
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
        return RoundModel(MODE_FAILED, lookback=settings_lookback, failure_code=failure, **base)
    return RoundModel(MODE_RUN, lookback=checked["lookback"], key_reference=checked["key_reference"], reference=reference,
                      threshold=checked["threshold"], direction=checked["direction"], min_traffic=checked["min_traffic"],
                      result_code=method.result_code, scorer=method.adapter.score, **base)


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


def bin_evidence(series: ta.KeySeries, first: int, tick: int, late: int) -> tuple[dict[str, Any], Any, dict[str, Any]]:
    """(summary, bins, lastBin). 창 안 행이 0건이면 bins = null(최소판은 미확인 칸이 없다 — 2절)."""
    values = [ta.bin_values(series.counts.get(index)) for index in range(first, tick)]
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


def failure_outcome(key: Key, code: str, window: Mapping[str, Any], summary: Any = None, late: int = 0) -> Outcome:
    """`failed`/`failure`. 집계 뒤 실패면 summary를 남기고 bins·lastBin·features는 null(7절 크기 초과 문장과 같음)."""
    return Outcome(key, STATUS_FAILED, evidence(window, summary=summary), cause="failure", failure_code=code, late_rows=late)


def _reference_keys(model: RoundModel) -> set[Key]:
    keys = set()
    for entry in model.key_reference.values():
        if isinstance(entry, Mapping):
            adapter, process = entry.get("adapterType"), entry.get("processId")
            if isinstance(adapter, str) and adapter and isinstance(process, str) and process:
                keys.add((str(model.source_id), adapter, process))
    return keys


def target_keys(model: RoundModel, series: Mapping[Key, ta.KeySeries], first: int, tick: int) -> list[Key]:
    """판정 대상 키 = 키 표의 키 ∪ 창 안 칸에 행이 하나라도 있는 키(1절)."""
    observed = {key for key, item in series.items()
                if item.total("arrivals", first, tick) + item.total("completions", first, tick) > 0}
    return sorted(_reference_keys(model) | observed)


def judge_tick(model: RoundModel, aggregation: ta.Aggregation, tick: int) -> list[Outcome]:
    """tick 하나의 키별 결과(3절 우선순위: frame_mismatch → failure → coverage_unknown(최소판 없음) → new_key →
    insufficient_history → insufficient_traffic → 점수)."""
    from trend_model import TrendArtifactInvalid, TrendScoreInvalid
    first, watermark = tick - model.lookback, ta.bin_closes_at(tick - 1)
    window = window_evidence(model, tick)
    series = {key: ta.KeySeries(counts) for key, counts in aggregation.bins.items()}
    keys = target_keys(model, series, first, tick)
    if model.mode == MODE_MISMATCH:
        return [Outcome(key, STATUS_FAILED, evidence(window), cause="frame_mismatch") for key in keys]
    if model.mode == MODE_FAILED:
        return [failure_outcome(key, model.failure_code, window) for key in keys]
    empty = ta.KeySeries({})
    history_ok = ta.bin_start(first) >= model.history_start
    outcomes: dict[Key, Outcome] = {}
    ready: list[tuple[Key, list[float], dict[str, Any], dict[str, Any], Any, dict[str, Any], int]] = []
    for key in keys:
        current = series.get(key, empty)
        late = ta.late_rows(aggregation, key, first, tick, watermark)
        try:
            summary, bins, last_bin = bin_evidence(current, first, tick, late)
        except ValueError:
            outcomes[key] = failure_outcome(key, FAILURE_EXCEPTION, window, late=late)
            continue
        reference = model.key_reference.get(ta.key_id(key[1], key[2]))
        reference = reference if isinstance(reference, Mapping) else None
        reason = ta.tick_status(covered=True, reference=reference, history_ok=history_ok,
                                arrivals_w=summary["arrivals"], min_traffic=model.min_traffic)
        if reason is not None:
            detail = {"detail": reason.detail} if reason.detail is not None else None
            outcomes[key] = Outcome(key, STATUS_NOT_READY, evidence(window, summary=summary, bins=bins, last_bin=last_bin,
                                                                    not_ready=detail), cause=reason.cause, late_rows=late)
            continue
        try:
            values = ta.window_values(current, tick, model.lookback).values
            vector = ta.normalize(ta.transform(values), reference)
            features = ta.evidence_features(values, vector)
        except Exception:  # noqa: BLE001 - 창 변수·정규화 실패는 그 키만 exception
            outcomes[key] = failure_outcome(key, FAILURE_EXCEPTION, window, summary, late)
            continue
        ready.append((key, vector, summary, bins, last_bin, features, late))
    for item, score in zip(ready, _scores(model, [entry[1] for entry in ready], TrendArtifactInvalid, TrendScoreInvalid)):
        key, _, summary, bins, last_bin, features, late = item
        if isinstance(score, str):
            outcomes[key] = (Outcome(key, STATUS_FAILED, evidence(window, summary=summary, bins=bins, last_bin=last_bin,
                                                                  features=features),
                                     cause="failure", failure_code=score, late_rows=late) if score == FAILURE_SCORE
                             else failure_outcome(key, score, window, summary, late))
            continue
        anomalous = score >= model.threshold if model.direction == "higher_is_anomaly" else score <= model.threshold
        outcomes[key] = Outcome(key, STATUS_SUCCEEDED, evidence(window, summary=summary, bins=bins, last_bin=last_bin,
                                                                features=features),
                                anomalous=anomalous, score=score, threshold=model.threshold, direction=model.direction,
                                code=model.result_code if anomalous else None, late_rows=late)
    result = []
    for key in keys:
        outcome = outcomes[key]
        try:
            size = evidence_bytes(outcome.evidence)
        except ValueError:
            size = ta.EVIDENCE_MAX_BYTES + 1
        if size > EVIDENCE_SAFE_BYTES:
            # 7절: 넘으면 failed/failure/exception(bins·lastBin·features null)
            outcome = failure_outcome(key, FAILURE_EXCEPTION, window, outcome.evidence.get("summary"), outcome.late_rows)
        result.append(outcome)
    return result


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
    return {"source_id": model.source_id, "adapter_type": outcome.key[1], "process_id": outcome.key[2], "tick_at": tick_at,
            "lookback_minutes": model.lookback, "method_id": model.model.method_id,
            "model_version_id": model.model.config_version_id, "frame": model.model.frame,
            "active_model_set_revision": model.revision, "status": outcome.status, "anomalous": outcome.anomalous,
            "code": outcome.code, "cause": outcome.cause, "failure_code": outcome.failure_code, "score": outcome.score,
            "threshold": outcome.threshold, "direction": outcome.direction, "episode_id": episode_id,
            "evidence": outcome.evidence}


def episode_step(store: TrendStore, model: RoundModel, episode: Episode | None, tick_at: datetime,
                 outcome: Outcome) -> tuple[int | None, Episode | None]:
    """그 키의 tick 하나로 구간을 닫기·열기·갱신한다(8절). (판정 행 episode_id, 이 tick 뒤 열린 구간)."""
    gap = ta.EPISODE_GAP_MINUTES
    if episode is not None and (episode.model_version_id, episode.lookback_minutes) != model.keep:
        store.close_episode(episode.id)  # 회차 처음 정리 뒤에 남은 다른 모델의 구간(방어)
        episode = None
    if outcome.anomalous:
        if episode is not None and tick_at <= episode.last_anomalous_tick_at:
            episode = replace(episode, first_tick_at=min(episode.first_tick_at, tick_at),
                              anomalous_ticks=episode.anomalous_ticks + 1, max_score=max(episode.max_score, outcome.score))
            store.update_episode(episode)
        elif episode is not None and (tick_at - episode.last_anomalous_tick_at) // MINUTE - 1 <= gap:
            between = store.count_not_ready(outcome.key, episode.last_anomalous_tick_at, tick_at)
            episode = replace(episode, last_anomalous_tick_at=tick_at, anomalous_ticks=episode.anomalous_ticks + 1,
                              not_ready_minutes=episode.not_ready_minutes + between,
                              max_score=max(episode.max_score, outcome.score))
            store.update_episode(episode)
        else:
            if episode is not None:
                store.close_episode(episode.id)  # (a) 틈 > 10: 같은 트랜잭션에서 앞 구간을 먼저 닫고 새 구간을 연다
            episode_id = store.open_episode(outcome.key, model.model.method_id, model.model.config_version_id,
                                            model.lookback, tick_at, outcome.score)
            episode = Episode(episode_id, outcome.key, model.model.config_version_id, model.lookback, tick_at, tick_at,
                              1, 0, outcome.score)
        return episode.id, episode
    if episode is not None and tick_at - episode.last_anomalous_tick_at >= (gap + 1) * MINUTE:
        store.close_episode(episode.id)
        return None, None
    return None, episode


def write_tick(store: TrendStore, model: RoundModel, tick: int, outcomes: Sequence[Outcome]) -> int:
    """tick 하나를 쓴다(호출자가 잠금을 잡은 트랜잭션 안). 실제로 들어간 판정 행 수."""
    tick_at = ta.bin_start(tick)
    episodes = store.open_episodes(model.source_id)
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
                                       outcome.evidence.get("summary"), outcome.late_rows)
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


# ---------- 관측 읽기 ----------

class RowCache:
    """원본 1개의 PROCESS 관측(저장 시각 범위)을 메모리에 둔다. 범위 앞쪽은 버리고 뒤쪽은 증분으로 읽는다."""

    def __init__(self) -> None:
        self.source: uuid.UUID | None = None
        self.low: datetime | None = None
        self.cursor: datetime | None = None
        self.rows: dict[Any, dict[str, Any]] = {}

    def ensure(self, store: TrendStore, source: uuid.UUID, low: datetime, high: datetime) -> int:
        """(low, high] 저장 행이 메모리에 있게 한다. 읽은 행 수."""
        if self.source != source or self.low is None or self.cursor is None or low < self.low:
            self.rows, self.source, self.low = {}, source, low
            fetched = store.process_rows(source, low, high)
        else:
            fetched = store.process_rows(source, max(self.low, self.cursor - timedelta(seconds=READ_OVERLAP_SECONDS)), high)
        for row in fetched:
            self.rows[row["id"]] = row
        self.cursor = high if self.cursor is None else max(self.cursor, high)
        if low > self.low:
            self.rows = {key: row for key, row in self.rows.items() if row["persisted_at"] > low}
            self.low = low
        return len(fetched)

    def until(self, high: datetime) -> list[dict[str, Any]]:
        return sorted((row for row in self.rows.values() if row["persisted_at"] <= high),
                      key=lambda row: (row["persisted_at"], str(row["id"])))

    def keys(self) -> set[Key]:
        return {(str(self.source), row["adapter_type"], row["process_id"]) for row in self.rows.values()
                if isinstance(row.get("adapter_type"), str) and row["adapter_type"].strip() not in ("", "\\N")
                and isinstance(row.get("process_id"), str) and row["process_id"].strip() not in ("", "\\N")}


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

    def line(self) -> dict[str, Any]:
        return {"event": "trend_round", "status": self.status, "reason": self.reason, "keys": self.keys,
                "ticks": self.ticks, "decisions": self.decisions, "lateRows": self.late_rows,
                "closedEpisodes": self.closed_episodes, "rowsRead": self.rows_read, "elapsedMs": round(self.elapsed_ms, 1)}


def _reason(exc: BaseException) -> str:
    return (str(exc) if isinstance(exc, ValueError) else type(exc).__name__)[:100]


class TrendRunner:
    def __init__(self, conn: Any, root: Path | None, *, store: TrendStore | None = None):
        self.conn = conn
        self.root = root
        self.store = store or TrendStore(conn)
        self.cache = RowCache()

    def run_round(self) -> RoundReport:
        started = time.monotonic()
        report = RoundReport()
        try:
            self._round(report)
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

    def _ticks(self, model: RoundModel, report: RoundReport) -> None:
        store, source = self.store, model.source_id
        first_transaction, t_max, now, now_clock = True, None, None, 0.0
        lower = 0
        while report.ticks < TICKS_PER_ROUND_MAX:
            if not store.try_lock():
                store.rollback()
                if report.ticks == 0:
                    report.status = "skipped"
                break
            if first_transaction:
                first_transaction = False
                now, now_clock = store.now(), time.monotonic()
                # 8절 (b): 그 회차 모델(버전·W)과 다른 열린 구간을 닫는다. 불일치 회차는 실행 불가와 같이 모두 닫는다.
                report.closed_episodes += store.close_open_episodes(None if model.mode == MODE_MISMATCH else model.keep)
                t_max = math.floor((now.timestamp() - ta.ALLOWED_LATENESS_SEC) / 60)
                lower = max(math.ceil(model.history_start.timestamp() / 60), t_max - CATCHUP_TICKS_MAX + 1)
                if lower > t_max:
                    store.commit()
                    break
                low = ta.bin_start(lower - model.lookback) - timedelta(seconds=EARLY_MARGIN_SECONDS)
                report.rows_read += self.cache.ensure(store, source, low, ta.bin_closes_at(t_max - 1))
            last = store.last_tick(source, model.model.config_version_id, model.lookback,
                                   _reference_keys(model) | self.cache.keys(), ta.bin_start(lower), ta.bin_start(t_max))
            tick = lower if last is None else max(lower, ta.bin_of(last) + 1)
            if tick > t_max:
                if last is not None:
                    report.closed_episodes += store.expire_open_episodes(
                        *model.keep, ta.bin_start(ta.bin_of(last) - ta.EPISODE_GAP_MINUTES - 1))
                store.commit()
                break
            aggregation = ta.aggregate_rows(self.cache.until(ta.bin_closes_at(tick - 1)), source_id=str(source),
                                            apply_lateness=True, timezone_name=model.timezone_name)
            outcomes = judge_tick(model, aggregation, tick)
            inserted = write_tick(store, model, tick, outcomes)
            if inserted:
                report.closed_episodes += store.expire_open_episodes(
                    *model.keep, ta.bin_start(tick - ta.EPISODE_GAP_MINUTES - 1))
            store.commit()
            report.status = "completed"
            report.ticks += 1
            report.keys = max(report.keys, len(outcomes))
            report.decisions += inserted
            report.late_rows += sum(item.late_rows for item in outcomes)
        if report.ticks >= TICKS_PER_ROUND_MAX:
            report.wait_seconds = 0.0  # 남은 tick이 있을 수 있다: 곧바로 다음 회차(운영 상태를 다시 고정)
        elif t_max is not None and now is not None:
            due = (t_max + 1) * 60 + ta.ALLOWED_LATENESS_SEC + SETTLE_SECONDS
            report.wait_seconds = min(ROUND_SECONDS, max(1.0, due - now.timestamp() - (time.monotonic() - now_clock)))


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
