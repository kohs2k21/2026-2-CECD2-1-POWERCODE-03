"""창 변화 규칙 기준 학습 작업 `trend_rule_reference`(contracts/trainer-service.md "창 규칙 기준 학습" 절).

시계열 ML 학습과 같은 입력·분할을 쓰고 IF 대신 키별 기준값(중앙값·MAD)과 판정선 추천만 만든다. LLM·GPU 없음.
- 입력(API가 만든 `input_spec`): `{kind, snapshotId, sourceId, lookbackMinutes(15·30·60), alertBudgetPerDay(1~48)}`
- 스냅샷 멤버 전부의 PROCESS 행 → `trend_training.prepare_split`(일괄 경로) → 후보 tick(`trend_model.candidate_ticks`)
  → 원천 시각 70/15/15(`trend_model.source_time_split`) → 학습 몫(상한·표본은 시계열 학습과 같음) 앞 80% = fit, 뒤 20% = 튜닝
- 키 기준값 = `trend_model._key_reference_table`(시계열 학습과 같은 함수), 튜닝 tick 점수 = max |z| → 예산 맞춤 판정선
  (`trend_rules.thresholds_for_budgets`, 하루 묶음 예산 × 튜닝 일수, 경보 비율 1%). 검증·시험 몫(뒤 30%) = 학습에 안 쓴 확인 구간
- p95·p99(튜닝 max |z|)도 함께 내고, 각 값을 판정선으로 썼을 때 하루 묶음 수를 튜닝·확인 구간에 나란히 둔다
- 저장: 기준값 문서 1행(`ops_trend_rule_references`, 불변). 결과 요약 = 추천 결과(키 표 없음) + `referenceId`
- 재시도(완료 기록 전 실패): 같은 작업의 기준값 행이 이미 있으면 그 행을 다시 쓴다(작업 id 유일)
"""
from __future__ import annotations

import random
import uuid
from typing import Any, Mapping

import trend_aggregation as ta
import trend_model as tm
import trend_rules as tr

INPUT_KEYS = frozenset({"kind", "snapshotId", "sourceId", "lookbackMinutes", "alertBudgetPerDay"})
MIN_TUNING_TICKS = tm.MIN_CALIBRATION_TICKS


class TrendRuleReferenceError(ValueError):
    """기준 학습 tick이 부족하다. `summary`는 실패 요약(건수)."""

    def __init__(self, code: str, summary: Mapping[str, Any]):
        super().__init__(code)
        self.summary = dict(summary)


def parse_input(spec: Any) -> dict[str, Any]:
    if not isinstance(spec, Mapping) or set(spec) != INPUT_KEYS or spec.get("kind") != "trend_rule_reference":
        raise ValueError("invalid_job_input")
    try:
        snapshot_id, source_id = str(uuid.UUID(str(spec["snapshotId"]))), str(uuid.UUID(str(spec["sourceId"])))
    except ValueError as exc:
        raise ValueError("invalid_job_input") from exc
    lookback, budget = spec["lookbackMinutes"], spec["alertBudgetPerDay"]
    if isinstance(lookback, bool) or lookback not in ta.LOOKBACK_CHOICES or isinstance(budget, bool) or \
            not isinstance(budget, int) or not tr.ALERT_BUDGET_MIN <= budget <= tr.ALERT_BUDGET_MAX:
        raise ValueError("invalid_job_input")
    return {"snapshotId": snapshot_id, "sourceId": source_id, "lookbackMinutes": lookback, "alertBudgetPerDay": budget}


def _scored(items, table, series, lookback, not_ready=None):
    """(tick, 키) → [(키 id, tick, z 벡터)]. `tick_status`(이력 창 검사 없음)로 거른다."""
    scored = []
    for tick, key in items:
        reference = table.get(ta.key_id(key[1], key[2]))
        window = ta.window_values(series[key], tick, lookback)
        reason = ta.tick_status(covered=True, reference=reference, history_ok=True, arrivals_w=window.values["arrivals_w"])
        if reason is not None:
            if not_ready is not None:
                not_ready[reason.cause] += 1
            continue
        scored.append((ta.key_id(key[1], key[2]), tick, ta.normalize(ta.transform(window.values), reference)))
    return scored


def _per_day(units, threshold, days):
    if threshold is None or not days:
        return None
    return tr.count_episodes(units, threshold) / days


def _saturation(scored, table):
    by_feature = {name: {"atClip": 0, "madZero": 0} for name in ta.FEATURE_NAMES}
    at_clip = 0
    for key, _, z in scored:
        mads = table[key]["mad"]
        hit = False
        for position, name in enumerate(ta.FEATURE_NAMES):
            if abs(z[position]) >= ta.Z_CLIP:
                hit = True
                by_feature[name]["atClip"] += 1
                if mads[position] == 0:
                    by_feature[name]["madZero"] += 1
        at_clip += hit
    return {"ticksAtClip": at_clip, "share": at_clip / len(scored) if scored else None, "byFeature": by_feature}


def build_reference(aggregation: ta.Aggregation, coverage: ta.Coverage, *, lookback_minutes: int, budget_per_day: int,
                    source_id: str, snapshot_id: str, timezone_name: str = ta.TIMEZONE,
                    timezone_assumed: bool = True) -> tuple[dict[str, Any], dict[str, Any]]:
    """집계 → (기준값 문서, 결과 요약의 추천·건수 부분). tick이 모자라면 `TrendRuleReferenceError`."""
    if lookback_minutes not in ta.LOOKBACK_CHOICES:
        raise ValueError("invalid_job_input")
    every = {key: ta.KeySeries(counts) for key, counts in aggregation.bins.items() if any(c.active for c in counts.values())}
    candidates = tm.candidate_ticks(every, coverage, lookback_minutes)
    summary: dict[str, Any] = {"keyCount": len(every), "candidateTicks": len(candidates), "lookbackMinutes": lookback_minutes,
                               "minTuningTicks": MIN_TUNING_TICKS}
    if not candidates:
        raise TrendRuleReferenceError("insufficient_trend_rule_ticks", {**summary, "tuningTicks": 0, "sourceTimeSplit": None})
    split = tm.source_time_split([tick for tick, _ in candidates])
    bounds = tm.split_bounds(split)
    train = [item for item in candidates if item[0] < bounds[0]]
    held_out = [item for item in candidates if item[0] >= bounds[0]]
    series = {key: item for key, item in every.items() if item.first_active < bounds[0]}
    summary.update(keyCount=len(series), sourceTimeSplit=split)
    if not train:
        raise TrendRuleReferenceError("insufficient_trend_rule_ticks", {**summary, "tuningTicks": 0})
    if len(train) > tm.TICK_LIMIT:
        train = sorted(random.Random(tm.TICK_SAMPLE_SEED).sample(train, tm.TICK_LIMIT))
    boundary = train[min(len(train) - 1, int(len(train) * tm.FIT_SHARE))][0]
    fit = [(tick, key, ta.window_values(series[key], tick, lookback_minutes)) for tick, key in train if tick < boundary]
    table = tm._key_reference_table(aggregation, series, fit, boundary)
    not_ready = dict.fromkeys(ta.NOT_READY_REASONS, 0)
    tuning = _scored([item for item in train if item[0] >= boundary], table, series, lookback_minutes, not_ready)
    checked = _scored(held_out, table, every, lookback_minutes)
    summary.update(fitTicks=len(fit), tuningTicks=len(tuning), heldOutTicks=len(checked), notReady=not_ready,
                   keysWithReference=sum(entry["median"] is not None for entry in table.values()))
    if len(tuning) < MIN_TUNING_TICKS:
        raise TrendRuleReferenceError("insufficient_trend_rule_ticks", summary)
    tuning_units = [(key, tick, tr.score(z)) for key, tick, z in tuning]
    checked_units = [(key, tick, tr.score(z)) for key, tick, z in checked]
    tuning_days = tr.span_days(tick for _, tick, _ in tuning_units)
    checked_days = tr.span_days(tick for _, tick, _ in checked_units)
    found = tr.thresholds_for_budgets(tuning_units, [budget_per_day], tuning_days)[budget_per_day]
    threshold = found["threshold"] if found["threshold"] is not None and tr.valid_threshold(found["threshold"]) else None
    scores = [value for _, _, value in tuning_units]
    percentiles = []
    for name, q in tr.PERCENTILES:
        value = tr.percentile(scores, q)
        usable = value if value is not None and tr.valid_threshold(value) else None
        percentiles.append({"name": name, "value": value, "tuningEpisodesPerDay": _per_day(tuning_units, usable, tuning_days),
                            "heldOutEpisodesPerDay": _per_day(checked_units, usable, checked_days)})
    recommendation = {
        "policy": tr.THRESHOLD_POLICY, "alertBudgetPerDay": budget_per_day, "maxAlertShare": tr.MAX_ALERT_SHARE,
        "threshold": threshold, "stoppedBy": found["stoppedBy"],
        "tuning": {"ticks": len(tuning_units), "days": tuning_days,
                   "episodes": found["episodes"] if threshold is not None else 0,
                   "episodesPerDay": found["episodesPerDay"] if threshold is not None else None,
                   "alertShare": found["alertShare"] if threshold is not None else None},
        "heldOut": {"ticks": len(checked_units), "days": checked_days,
                    "episodes": tr.count_episodes(checked_units, threshold) if threshold is not None else None,
                    "episodesPerDay": _per_day(checked_units, threshold, checked_days)},
        "percentiles": percentiles, "saturation": _saturation(tuning, table),
    }
    document = {"formatVersion": tr.FORMAT_VERSION, "kind": tr.KIND, "sourceId": str(source_id), "snapshotId": str(snapshot_id),
                "timezone": timezone_name, "timezoneAssumed": bool(timezone_assumed), **tr.constants(lookback_minutes),
                "keyReference": table, "sourceTimeSplit": split, "recommendation": recommendation}
    tr.check_document(document)
    return document, {"recommendation": recommendation, "counts": summary}


def _result(reference_id: Any, document: Mapping[str, Any], counts: Mapping[str, Any] | None) -> dict[str, Any]:
    return {"kind": "trend_rule_reference", "referenceId": str(reference_id), "sourceId": document["sourceId"],
            "snapshotId": document["snapshotId"], "lookbackMinutes": document["lookbackMinutes"],
            "recommendation": document["recommendation"], **({"counts": dict(counts)} if counts is not None else {})}


def execute(conn: Any, job: Mapping[str, Any]) -> dict[str, Any]:
    """DB 경로. 기준값 행은 이 연결의 트랜잭션에 넣고, 호출자(runner)가 커밋한 뒤 작업 완료를 기록한다."""
    from trainer.trend_training import prepare_split, source_clock, trend_rows
    parsed = parse_input(job["input"])
    existing = conn.execute("SELECT id, document FROM ops_trend_rule_references WHERE job_id=%s", (job["id"],)).fetchone()
    if existing is not None:
        return _result(existing[0], existing[1], None)
    snapshot = conn.execute("SELECT source_id::text, status::text, schema_version FROM data_snapshots WHERE id=%s",
                            (parsed["snapshotId"],)).fetchone()
    if snapshot is None or snapshot[1] != "ready" or snapshot[2] != "process-v1":
        raise ValueError("trend_rule_snapshot_not_ready")
    if snapshot[0] != parsed["sourceId"]:
        raise ValueError("snapshot_conditions_mismatch")
    timezone_name, assumed = source_clock(conn, parsed["sourceId"])
    aggregation, coverage, _ = prepare_split(trend_rows(conn, parsed["snapshotId"]), parsed["sourceId"], None,
                                             timezone_name=timezone_name)
    document, extra = build_reference(aggregation, coverage, lookback_minutes=parsed["lookbackMinutes"],
                                      budget_per_day=parsed["alertBudgetPerDay"], source_id=parsed["sourceId"],
                                      snapshot_id=parsed["snapshotId"], timezone_name=timezone_name, timezone_assumed=assumed)
    reference_id = uuid.uuid4()
    conn.execute("""INSERT INTO ops_trend_rule_references
                      (id, source_id, job_id, snapshot_id, lookback_minutes, format_version, document, document_sha256)
                    VALUES (%s,%s,%s,%s,%s,%s,%s::jsonb,%s)""",
                 (reference_id, parsed["sourceId"], job["id"], parsed["snapshotId"], parsed["lookbackMinutes"],
                  tr.FORMAT_VERSION, tr.canonical_json(document), tr.document_sha256(document)))
    return _result(reference_id, document, extra["counts"])
