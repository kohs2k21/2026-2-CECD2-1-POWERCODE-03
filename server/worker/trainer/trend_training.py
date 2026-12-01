"""시계열 틀(`ml:trend-iforest`) 학습·검증 평가 작업(contracts/model-version.md "시계열 모델" 절).

행 IF와 같은 작업 종류(`train`·`evaluate`)·같은 스냅샷·같은 모델 버전 저장(schemaVersion 3)을 쓰고 다른 점만 여기 둔다.
- 학습 요청: `featureSetId` 없음, 선택 `windowSpec`(lookbackMinutes 15·30·60, 기본 30 — 나머지는 고정값만 허용·기록)
- 입력: 스냅샷 멤버 전부(학습·검증·시험 분할을 가리지 않음)의 PROCESS 행(상태 F 포함 — 실패율이 변수라 성공 행만 고르지 않음,
  라벨은 쓰지 않음). 한 번 모은 뒤 후보 tick을 **원천 시각 tick 순** 70/15/15로 나눈다(`trend_model.source_time_split`).
  스냅샷 분할은 `persisted_at` 블록 순이라 원천 시각 순으로 저장되지 않은 재생 자료에서는 분할마다 같은 분들이 흩어져 분당 건수가
  묽어지기 때문이다. 스냅샷 `splitCounts`는 추적용으로 그대로 남긴다
- 집계·tick: `trend_aggregation`(공용), 학습·판정선: `trend_model`
- 버전 행: `ml_config_models.feature_set_id` NULL(migration 034), `training_settings.frame = "trend"`
- 검증 평가: 멤버 전부를 다시 모으고 `fit.json` `sourceTimeSplit` 경계로 그 몫(검증·시험)의 tick만 key-tick 단위로 센다.
  `run_evaluations` population = key-tick 전체, scored = 점수 낸 key-tick, unavailable = 실행 실패 key-tick
  → 활성 집합 gate SQL(`scored_count>0 ∧ unavailable_count=0`)을 바꾸지 않는다
"""
from __future__ import annotations

import hashlib
import json
import time
import uuid
from pathlib import Path
from typing import Any, Mapping, Sequence

import model_adapters
import trend_aggregation as ta
from trainer.lease import lock_training_ownership
from trainer.model_version import build_spec, content_hash as model_version_hash, training_period
from trainer.workspace import training_workspace
from telemetry import cost_family

WINDOW_SPEC_FIXED = {"aggregationKey": ta.AGGREGATION_KEY, "binMinutes": ta.BIN_MINUTES,
                     "allowedLatenessSec": ta.ALLOWED_LATENESS_SEC, "featureRecipe": ta.FEATURE_RECIPE}
WINDOW_SPEC_KEYS = frozenset({*WINDOW_SPEC_FIXED, "lookbackMinutes"})
SELECTION_POLICY = "trend-window-ticks-v1"
METRIC_VERSION = "trend-eval-v1"
ADAPTER_NAME = "sklearn-iforest-trend"
SCORE_CHUNK = 4096
ROW_LIMIT = 1000000


def resolve_window_spec(value: Any) -> dict[str, Any]:
    """요청 `windowSpec` → 기록할 창 규격. 고정 키는 같은 값만, `lookbackMinutes`는 15·30·60(기본 30). 위반은 `invalid_job_input`."""
    if value is None:
        value = {}
    if not isinstance(value, Mapping) or not set(value) <= WINDOW_SPEC_KEYS:
        raise ValueError("invalid_job_input")
    for key, fixed in WINDOW_SPEC_FIXED.items():
        if key in value and (value[key] != fixed or isinstance(value[key], bool) or type(value[key]) is not type(fixed)):
            raise ValueError("invalid_job_input")
    lookback = value.get("lookbackMinutes", ta.DEFAULT_LOOKBACK_MINUTES)
    if isinstance(lookback, bool) or not isinstance(lookback, int) or lookback not in ta.LOOKBACK_CHOICES:
        raise ValueError("invalid_job_input")
    return {**WINDOW_SPEC_FIXED, "lookbackMinutes": lookback}


def check_trend_request(spec: Mapping[str, Any], model_version_request: bool) -> None:
    """시계열 학습 요청 형식(워커 방어 검사 — API가 400으로 먼저 거른다). 피처셋 키가 있거나 v3 요청이 아니면 거절."""
    if not model_version_request or spec.get("featureSetId") is not None or spec.get("ruleVersionIds"):
        raise ValueError("invalid_job_input")
    resolve_window_spec(spec.get("windowSpec"))


def trend_rows(conn: Any, snapshot_id: Any) -> list[dict[str, Any]]:
    """스냅샷 멤버 전부(분할 무관)의 PROCESS 행 + 저장 시각(`input_as_of` = 스냅샷에 고정한 persisted_at)·실행 id·리비전."""
    with conn.cursor() as cur:
        cur.execute(
            """SELECT o.allowed_values, m.input_as_of, o.execution_id, o.revision_no
                 FROM data_snapshot_members AS m JOIN data_observations AS o ON o.id = m.observation_id
                WHERE m.snapshot_id = %s
                ORDER BY m.input_as_of, o.id LIMIT %s""",
            (snapshot_id, ROW_LIMIT + 1))
        rows = cur.fetchall()
    if len(rows) > ROW_LIMIT:
        raise ValueError("snapshot_row_limit_exceeded")
    result = []
    for raw, persisted, execution_id, revision in rows:
        raw = raw if isinstance(raw, Mapping) else {}
        result.append({"adapter_type": raw.get("adapter_type"), "process_id": raw.get("process_id"),
                       "start_time_raw": raw.get("start_time_raw"), "end_time_raw": raw.get("end_time_raw"),
                       "status": raw.get("status"), "persisted_at": persisted,
                       "execution_id": execution_id, "revision_no": revision})
    return result


def source_clock(conn: Any, source_id: Any) -> tuple[str, bool]:
    """원본 `clock_basis` → (시간대 이름, 가정 여부)(trend-decision.md 2절 — verified면 그 시간대, 아니면 Asia/Seoul 가정)."""
    with conn.cursor() as cur:
        cur.execute("SELECT clock_basis FROM ops_sources WHERE id=%s", (source_id,))
        row = cur.fetchone()
    return ta.source_timezone(row[0] if row else None)


def prepare_split(rows: Sequence[Mapping[str, Any]], source_id: str, exclusion: Any = None, *,
                  timezone_name: str = ta.TIMEZONE) -> tuple[ta.Aggregation, ta.Coverage, dict[str, Any]]:
    """스냅샷 멤버 전부의 행 → (집계, 대용 수집 범위, 선정 요약). 일괄 경로라 칸 닫힘 검사를 끈다(전부 포함, 지연 0 — 재생 자료는
    `persisted_at`이 원천 시각보다 훨씬 늦다). 수집 범위는 `trend_aggregation.training_coverage`를 모은 전체 시계열에 건다
    (전체 첫 활동 칸 + 1 ~ 마지막 활동 칸 − 1, 모든 키가 0건인 칸·제외 구간은 미확인)."""
    if not rows:
        raise ValueError("snapshot_insufficient_process_rows")
    aggregation = ta.aggregate_rows(rows, source_id=str(source_id), apply_lateness=False, timezone_name=timezone_name)
    intervals = tuple(exclusion.intervals) if exclusion is not None else ()
    coverage = ta.training_coverage(aggregation, excluded=intervals)
    rejected = sum(aggregation.rejected.values())
    late = len(aggregation.late)  # 일괄 경로는 항상 0
    selection = {"policyVersion": SELECTION_POLICY, "split": "all", "populationCount": aggregation.row_count,
                 "selectedCount": aggregation.row_count - rejected, "excludedCount": rejected,
                 "excludedReasons": dict(aggregation.rejected), "lateCount": late,
                 "excludedIntervalCount": len(intervals),
                 "excludedIntervalsHash": exclusion.digest if exclusion is not None else None,
                 "timeBasis": "persisted_at", "intervalTimeBasis": "source_minute_axis" if intervals else None,
                 "coverage": {"startBin": ta.bin_label(coverage.start), "endBin": ta.bin_label(coverage.end),
                              "unknownBins": len(coverage.unknown)}}
    return aggregation, coverage, selection


def _settings(*, snapshot_id: Any, method: Any, parameters: Mapping[str, Any], window: Mapping[str, Any],
              selection: Mapping[str, Any], period: Mapping[str, str], result: Mapping[str, Any], exclusion: Any) -> dict[str, Any]:
    summary = result["summary"]
    settings = {"snapshotId": str(snapshot_id), "split": "all", "frame": "trend",
                "featureNames": list(ta.FEATURE_NAMES), "featureRecipe": ta.FEATURE_RECIPE,
                "aggregationRuleVersion": ta.AGGREGATION_RULE_VERSION, "windowSpec": dict(window),
                "splitVersion": "execution-block-v1", "thresholdPolicy": parameters["thresholdPolicy"],
                "trainingSelection": dict(selection), "methodId": method.method_id, "methodVersion": method.method_version,
                "parameters": dict(parameters), "timeBasis": period["timeBasis"], "trainingPeriod": dict(period),
                "keyCount": summary["keyCount"], "keysWithReference": summary["keysWithReference"],
                "sourceTimeSplit": dict(result["sourceTimeSplit"]),
                "tickCounts": {"candidate": summary["candidateTicks"], **summary["partTicks"], "fit": summary["fitTicks"],
                               "calibration": summary["calibrationTicks"], "notReady": summary["notReady"]}}
    if exclusion is not None:
        settings["excludedIntervals"] = exclusion.settings()
    return settings


def execute_train(conn: Any, job: dict[str, Any], *, spec: Mapping[str, Any], snapshot: Any, method: Any,
                  parameters: Mapping[str, Any], exclusion: Any, operational: Any, artifact_root: Path | None,
                  message: Any, attempt_id: uuid.UUID, attempt_token: uuid.UUID, started: float,
                  queue_wait: float | None) -> dict[str, Any]:
    from trainer import runner
    from trend_model import TrendTrainingError
    if artifact_root is None:
        raise model_adapters.ModelNotConfigured("artifact_root_not_configured")
    window = resolve_window_spec(spec.get("windowSpec"))
    period = training_period(spec)
    source_id = uuid.UUID(spec["sourceId"])
    preprocessing_started = time.monotonic()
    timezone_name, timezone_assumed = source_clock(conn, source_id)
    rows = trend_rows(conn, snapshot.id)
    conn.commit()
    aggregation, coverage, selection = prepare_split(rows, str(source_id), exclusion, timezone_name=timezone_name)
    selection["trainingPeriod"] = period
    preprocessing_ms = (time.monotonic() - preprocessing_started) * 1000
    with training_workspace(artifact_root, attempt_id) as (output, promoted):
        training_started = time.monotonic()
        try:
            result = method.adapter.fit(aggregation, coverage, str(output), lookback_minutes=window["lookbackMinutes"],
                                        parameters=parameters, source_id=str(source_id), timezone_name=timezone_name,
                                        timezone_assumed=timezone_assumed)
        except TrendTrainingError as short:
            # 재시도해도 같은 행이므로 종료 실패. 화면이 건수를 보이도록 tick 요약을 남긴다.
            runner._finish(conn, message, job, attempt_id, attempt_token, None, str(short), True,
                           failure_summary={"snapshotId": str(snapshot.id), "splitCounts": snapshot.counts,
                                            "methodId": method.method_id, "trainingSelection": selection,
                                            "trendTicks": short.summary})
            return {"_finalized": True}
        training_ms = (time.monotonic() - training_started) * 1000
        fit_path = runner._promote_output(artifact_root, output, result["fitPath"], "fit", suffix=".json")
        promoted.append(fit_path)
        model_path = runner._promote_output(artifact_root, output, result["modelPath"], "model")
        promoted.append(model_path)
        with conn.transaction():
            if not lock_training_ownership(conn, message, job["id"], attempt_id, attempt_token):
                raise RuntimeError("training_ownership_lost")
            fit_id = runner._register_artifact(conn, root=artifact_root, path_value=fit_path, kind="fit",
                                               snapshot_id=snapshot.id, feature_set_id=None, job_id=job["id"],
                                               attempt_id=attempt_id, runtime_version=result["runtimeVersion"],
                                               format_version=result["formatVersion"], suffix=".json", loader="json")
            model_id = runner._register_artifact(conn, root=artifact_root, path_value=model_path, kind="model",
                                                 snapshot_id=snapshot.id, feature_set_id=None, job_id=job["id"],
                                                 attempt_id=attempt_id, runtime_version=result["runtimeVersion"],
                                                 format_version=result["formatVersion"], fit_artifact_id=fit_id)
            config_id = uuid.uuid4()
            config_spec = build_spec(config_id=config_id, job_id=job["id"], source_id=source_id, feature_set_id=None,
                                     snapshot_id=snapshot.id, method=method, parameters=parameters,
                                     parameters_requested=bool(spec.get("parameters")), model_artifact_id=model_id,
                                     fit_artifact_id=fit_id, selection=selection, period=period)
            settings = _settings(snapshot_id=snapshot.id, method=method, parameters=parameters, window=window,
                                 selection=selection, period=period, result=result, exclusion=exclusion)
            with conn.cursor() as cur:
                cur.execute(
                    """INSERT INTO ml_config_versions
                         (id, source_id, configuration_spec, explanation_spec, content_hash, created_by_actor_id, created_at)
                       VALUES (%s, %s, %s::jsonb, '{}'::jsonb, %s, %s, clock_timestamp())""",
                    (config_id, source_id, json.dumps(config_spec), model_version_hash(config_spec), job["actor"]))
                cur.execute(
                    """INSERT INTO ml_config_models
                         (config_version_id, model_key, feature_set_id, model_artifact_id,
                          fit_artifact_id, adapter_spec, training_settings, threshold_spec)
                       VALUES (%s, %s, NULL, %s, %s, %s::jsonb, %s::jsonb, %s::jsonb)""",
                    (config_id, method.model_key, model_id, fit_id,
                     json.dumps({"name": ADAPTER_NAME, "formatVersion": result["formatVersion"]}),
                     json.dumps(settings), json.dumps(result["thresholdSpec"])))
            completed = {"snapshotId": str(snapshot.id), "featureSetId": None, "frame": "trend",
                         "configVersionId": str(config_id), "artifactId": str(model_id),
                         "splitCounts": snapshot.counts, "trainingSelection": selection,
                         "window": {"lookbackMinutes": window["lookbackMinutes"], "binMinutes": ta.BIN_MINUTES,
                                    "keyCount": settings["keyCount"], "keysWithReference": settings["keysWithReference"]},
                         "trendTicks": settings["tickCounts"], "sourceTimeSplit": settings["sourceTimeSplit"],
                         "executionCost": cost_family({"totalMs": (time.monotonic() - started) * 1000,
                                                       "preprocessMs": preprocessing_ms, "trainMs": training_ms},
                                                      batch_size=result["summary"]["fitTicks"], queue_wait=queue_wait)}
            completed["executionCost"]["details"]["modelNJobs"] = 2
            completed["executionCost"]["details"]["scope"] = "offline_training"
            if operational is not None:
                completed.update(operational.result_fields())
            runner._finish(conn, message, job, attempt_id, attempt_token, completed, None, True)
    return {**completed, "_finalized": True}


def evaluate_split(aggregation: ta.Aggregation, coverage: ta.Coverage, fit: Mapping[str, Any],
                   model_reference: Mapping[str, Any], *, purpose: str) -> dict[str, Any]:
    """스냅샷 전체 집계 위에서 원천 시각 몫(`purpose` = validation·test) tick만 key-tick 평가(DB 없음).

    몫의 tick 범위는 `fit.json` `sourceTimeSplit` 경계(학습 때와 같은 값)로 다시 고른다. 표의 키는 몫 범위 전체, 표에 없는 키는
    첫 활동 칸 다음 tick부터. 창은 몫 경계 앞 칸을 볼 수 있다(학습과 같음). 이력 시작(`insufficient_history` window 판단) =
    모은 전체 시계열의 첫 활동 칸이라 몫 처음 W분 tick도 앞 몫의 칸으로 창을 채운다. 판정 쪽은 활성 집합 적용 시각이다.
    """
    from trend_model import part_range, score_trend_iforest
    if purpose not in ("validation", "test"):
        raise ValueError("invalid_job_input")
    part_first, part_until = part_range(fit["sourceTimeSplit"], purpose)
    lookback, table = int(fit["lookbackMinutes"]), fit["keyReference"]
    threshold = float(fit["threshold"]["value"])
    min_traffic = fit["minTraffic"]
    source = fit["sourceId"]
    series = {ta.key_id(key[1], key[2]): ta.KeySeries(counts) for key, counts in aggregation.bins.items()}
    keys = sorted(set(table) | set(series))
    not_ready = dict.fromkeys(ta.NOT_READY_REASONS, 0)
    history_detail = dict.fromkeys((ta.HISTORY_DETAIL_WINDOW, ta.HISTORY_DETAIL_REFERENCE), 0)
    active = aggregation.active_bins()
    series_start = min(active) if active else coverage.start
    # 몫의 tick 범위 [range_first, range_until) — 대용 수집 범위 안 tick(첫 칸 + 1 ~ 끝)과 겹치는 부분
    range_first = max(coverage.start + 1, part_first if part_first is not None else coverage.start + 1)
    range_until = max(range_first, min(coverage.end + 1, part_until if part_until is not None else coverage.end + 1))
    population = 0
    ready: list[tuple[str, int, list[float]]] = []
    statuses: dict[str, list[tuple[int, str]]] = {}
    empty = ta.KeySeries({})
    for key in keys:
        current = series.get(key, empty)
        reference = table.get(key)
        first = coverage.start if reference is not None else max(coverage.start, current.first_active if current.first_active is not None else coverage.end)
        history_start = series_start if reference is not None else first
        rows = statuses.setdefault(key, [])
        for tick in range(max(first + 1, range_first), range_until):
            population += 1
            arrivals = current.total("arrivals", tick - lookback, tick)
            reason = ta.tick_status(covered=coverage.covers(tick - lookback, tick), reference=reference,
                                    history_ok=tick - lookback >= history_start, arrivals_w=arrivals, min_traffic=min_traffic)
            if reason is not None:
                not_ready[reason.cause] += 1
                if reason.detail is not None:
                    history_detail[reason.detail] += 1
                rows.append((tick, ta.TICK_NOT_READY))
                continue
            window = ta.window_values(current, tick, lookback)
            ready.append((key, tick, ta.normalize(ta.transform(window.values), reference)))
    scores: list[float] = []
    failed = 0
    anomalies = 0
    for start in range(0, len(ready), SCORE_CHUNK):
        chunk = ready[start:start + SCORE_CHUNK]
        try:
            chunk_scores = score_trend_iforest(model_reference, [item[2] for item in chunk])
        except ValueError:
            failed += len(chunk)
            for key, tick, _ in chunk:
                statuses[key].append((tick, ta.TICK_FAILED))
            continue
        for (key, tick, _), score in zip(chunk, chunk_scores):
            scores.append(score)
            anomalous = score >= threshold
            anomalies += int(anomalous)
            statuses[key].append((tick, ta.TICK_ANOMALY if anomalous else ta.TICK_NORMAL))
    intervals = [item for key in keys for item in ta.group_intervals(statuses[key], end_tick=range_until - 1)]
    days = (range_until - range_first) / 1440
    scored = len(scores)
    reasons = ["labels_unavailable"]
    if not scored:
        reasons.append("trend_ticks_unscored")
    if failed:
        reasons.append("trend_scoring_failed")
    applicability = "valid" if scored > 0 and failed == 0 else "unmeasured"
    metrics = {"metricVersion": METRIC_VERSION, "frame": "trend", "sourceId": source, "lookbackMinutes": lookback,
               "keyCount": len(keys), "keysWithReference": sum(entry.get("median") is not None for entry in table.values()),
               "notReady": not_ready, "insufficientHistoryDetail": history_detail, "failedTicks": failed, "anomalyTicks": anomalies,
               "intervalCount": len(intervals), "closedIntervalCount": sum(item.closed for item in intervals),
               "days": days, "intervalsPerDay": len(intervals) / days if days else None,
               "scoreMin": min(scores) if scores else None, "scoreMax": max(scores) if scores else None,
               "threshold": dict(fit["threshold"]), "lateCount": len(aggregation.late),
               "sourceTimeSplit": dict(fit["sourceTimeSplit"]),
               "tickRange": {"part": purpose, "from": ta.bin_start(range_first).isoformat(),
                             "until": ta.bin_start(range_until).isoformat()}}
    summary = {"populationCount": population, "scoredCount": scored, "unavailableCount": failed, "excludedCount": 0,
               "applicability": applicability, "metrics": metrics, "reasonCodes": reasons}
    # statuses: key 문자열 → [(tick, 상태)] — 저장하지 않는다(시험·진단용)
    return {"summary": summary, "metrics": metrics, "reasons": reasons, "statuses": statuses}


def _verified_file(root: Path, relative_path: Any, expected_hash: Any, suffix: str) -> str:
    if not isinstance(relative_path, str) or not isinstance(expected_hash, str):
        raise ValueError("model_artifact_unavailable")
    try:
        base = root.resolve(strict=True)
        path = (base / relative_path).resolve(strict=True)
    except (OSError, ValueError) as exc:
        raise ValueError("model_artifact_unavailable") from exc
    if not path.is_relative_to(base) or not path.is_file() or path.suffix != suffix:
        raise ValueError("model_artifact_unavailable")
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    if digest.hexdigest() != expected_hash:
        raise ValueError("artifact_hash_mismatch")
    return str(path)


def model_reference(conn: Any, config_id: uuid.UUID, root: Path | None) -> tuple[dict[str, str], dict[str, Any]]:
    """버전 행의 산출물 2개(DB hash 검증) → (`{modelPath, fitPath}`, threshold_spec)."""
    if root is None:
        raise model_adapters.ModelNotConfigured("artifact_root_not_configured")
    with conn.cursor() as cur:
        cur.execute("""SELECT m.relative_path, m.content_hash, f.relative_path, f.content_hash, cm.threshold_spec
                         FROM ml_config_models cm JOIN ml_artifacts m ON m.id = cm.model_artifact_id AND m.kind = 'model'
                         JOIN ml_artifacts f ON f.id = cm.fit_artifact_id AND f.kind = 'fit'
                        WHERE cm.config_version_id = %s AND m.fit_artifact_id = f.id""", (config_id,))
        row = cur.fetchone()
    if row is None:
        raise ValueError("model_unavailable")
    return ({"modelPath": _verified_file(Path(root), row[0], row[1], ".joblib"),
             "fitPath": _verified_file(Path(root), row[2], row[3], ".json")}, row[4])


def execute_evaluate(conn: Any, job: dict[str, Any], root: Path | None, message: Any,
                     attempt_id: uuid.UUID, attempt_token: uuid.UUID) -> dict[str, Any]:
    """시계열 버전의 `kind=evaluate`(검증·시험 몫 key-tick 평가). 스냅샷 멤버 전부를 다시 모으고 `fit.json` `sourceTimeSplit`
    경계로 `purpose` 몫의 tick만 센다(학습 작업과 같은 경계 → 같은 tick 범위). 결과 행 모양은 행 평가와 같다."""
    from trainer import runner
    from trend_model import prepare_trend_iforest
    started = time.monotonic()
    queue_wait = runner.queue_wait_ms(conn, message, attempt_id)
    spec = job["input"]
    config_id, snapshot_id = uuid.UUID(spec["configVersionId"]), uuid.UUID(spec["snapshotId"])
    reference, threshold_spec = model_reference(conn, config_id, root)
    rows = trend_rows(conn, snapshot_id)
    conn.commit()
    if not rows:
        raise ValueError("evaluation_empty_population")
    fit = prepare_trend_iforest(reference)
    if fit["sourceId"] != str(uuid.UUID(spec["sourceId"])):
        raise ValueError("config_source_mismatch")
    aggregation, coverage, _ = prepare_split(rows, fit["sourceId"], timezone_name=fit["timezone"])
    measured = evaluate_split(aggregation, coverage, fit, reference, purpose=spec["purpose"])
    evaluation_id = uuid.uuid4()
    evaluation_spec = {"schemaVersion": 2, "metricVersion": METRIC_VERSION, "threshold": threshold_spec,
                       "labelSource": "none", "purpose": spec["purpose"], "frame": "trend",
                       "lookbackMinutes": fit["lookbackMinutes"], "aggregationRuleVersion": fit["aggregationRuleVersion"],
                       "featureRecipe": fit["featureRecipe"], "sourceTimeSplit": dict(fit["sourceTimeSplit"])}
    execution_cost = cost_family({"totalMs": (time.monotonic() - started) * 1000}, batch_size=measured["summary"]["scoredCount"],
                                 queue_wait=queue_wait)
    execution_cost["details"].update(scope="offline_snapshot", modelNJobs=2)
    with conn.transaction():
        if not lock_training_ownership(conn, message, job["id"], attempt_id, attempt_token):
            raise RuntimeError("training_ownership_lost")
        with conn.cursor() as cur:
            runner._insert_evaluation(cur, evaluation_id=evaluation_id, job_id=job["id"], config_id=config_id,
                                      snapshot_id=snapshot_id, purpose=spec["purpose"], metric_version=METRIC_VERSION,
                                      evaluation_spec=evaluation_spec, measured=measured)
        completed = {**measured["summary"], "evaluationId": str(evaluation_id), "executionCost": execution_cost}
        runner._finish(conn, message, job, attempt_id, attempt_token, completed, None, True)
    return {**completed, "_finalized": True}
