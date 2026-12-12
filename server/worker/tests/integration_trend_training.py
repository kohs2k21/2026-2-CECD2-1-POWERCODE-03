"""시계열 틀 모델(`ml:trend-iforest`) 학습·검증 평가를 실제 DB(034 적용)·실제 IF 학습으로 확인한다(model-version.md "시계열 모델" 절).

작은 합성 PROCESS 행(키 3개 × 300분)을 넣고 큐로 `train` → `evaluate`를 돌린다. 학습·평가는 스냅샷 멤버 전부를 모아 원천 시각
tick 순 70/15/15로 나눈다. 자료가 작아 최소 tick 수만 시험 안에서 낮춘다(규칙·코드 경로는 그대로). 고객 입력 없음.
로컬 전용 새 QA 데이터베이스(`qa_*`)만 허용한다.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import hashlib
import json
import os
from pathlib import Path
import random
import sys
import tempfile
from unittest.mock import patch
from urllib.parse import urlsplit

import psycopg

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import trend_model
import trend_rules
from trainer import trend_rule_reference
from integration_model_version_v3 import finish, submit, succeeded
from integration_research_pipeline import observe, source
from trainer.model_version import content_hash

KEYS = [("FILE", "TP1"), ("DB", "TP2"), ("SERVICE", "TP3")]
MINUTES = 300
KST = timezone(timedelta(hours=9))


def seed(conn):
    """키 3개 × 300분, 분마다 1~3건(결정적), 처리시간 0.8~1.2초, 저장 시각 = END + 5초(원천 시각 순)."""
    sid = source(conn, "Trend model fixture")
    start = (datetime.now(timezone.utc) - timedelta(hours=8)).replace(second=0, microsecond=0)
    rng = random.Random(34)
    index = 0
    for minute in range(MINUTES):
        for adapter, process in KEYS:
            for _ in range(1 + (minute + len(process)) % 3):
                begun = start + timedelta(minutes=minute, seconds=rng.randint(0, 55))
                finished = begun + timedelta(milliseconds=rng.randint(800, 1200))
                raw = {"adapter_type": adapter, "process_id": process, "status": "F" if rng.random() < 0.02 else "S",
                       "start_time_raw": begun.astimezone(KST).replace(tzinfo=None).isoformat(timespec="milliseconds"),
                       "end_time_raw": finished.astimezone(KST).replace(tzinfo=None).isoformat(timespec="milliseconds"),
                       "total_count": "1", "success_count": "1", "error_count": "0"}
                observe(conn, sid, f"trend-{sid}-{index}", raw, persisted=finished + timedelta(seconds=5))
                index += 1
    conn.commit()
    until = start + timedelta(minutes=MINUTES + 2)
    return {"kind": "train", "sourceId": str(sid), "modelKey": "trend-iforest",
            "windowSpec": {"aggregationKey": "source_adapter_process", "binMinutes": 1, "allowedLatenessSec": 120,
                           "featureRecipe": "trend-features-v1", "lookbackMinutes": 15},
            "from": (start - timedelta(seconds=1)).isoformat().replace("+00:00", "Z"),
            "until": until.isoformat().replace("+00:00", "Z")}, index


def verify_insufficient(conn, spec):
    """실제 최소 tick 수(fit 1,000·보정 500)에는 못 미친다(학습 몫 약 600 tick) → 종료 실패, 건수·분할 경계 요약."""
    status, code, summary = finish(conn, submit(conn, spec))
    assert (status, code) == ("failed", "insufficient_trend_training_ticks"), (status, code)
    ticks = summary["trendTicks"]
    assert ticks["fitTicks"] < trend_model.MIN_FIT_TICKS and summary["methodId"] == "ml:trend-iforest", summary
    assert ticks["sourceTimeSplit"]["policy"] == trend_model.SOURCE_TIME_SPLIT_POLICY, ticks
    assert sum(ticks["partTicks"].values()) == ticks["candidateTicks"], ticks
    assert summary["trainingSelection"]["policyVersion"] == "trend-window-ticks-v1"


def verify_train(conn, spec, artifact_root, rows):
    with patch.object(trend_model, "MIN_FIT_TICKS", 300), patch.object(trend_model, "MIN_CALIBRATION_TICKS", 50):
        result = succeeded(conn, spec)
    assert (result["frame"], result["featureSetId"]) == ("trend", None), result
    assert result["window"]["lookbackMinutes"] == 15 and result["window"]["keyCount"] == 3, result["window"]
    config_id = result["configVersionId"]
    config, stored_hash = conn.execute("SELECT configuration_spec,content_hash FROM ml_config_versions WHERE id=%s", (config_id,)).fetchone()
    model = conn.execute("""SELECT model_key,feature_set_id,model_artifact_id,fit_artifact_id,adapter_spec,training_settings,threshold_spec
                              FROM ml_config_models WHERE config_version_id=%s""", (config_id,)).fetchall()
    conn.commit()
    assert config["schemaVersion"] == 3 and config["featureSetId"] is None and config["methods"][0]["featureSetId"] is None, config
    assert config["methods"][0]["methodId"] == "ml:trend-iforest" and stored_hash == content_hash(config)
    assert config["trainingSelection"]["populationCount"] == rows, "스냅샷 멤버 전부(분할 무관)"
    assert len(model) == 1
    key, feature_set, model_id, fit_id, adapter, settings, threshold = model[0]
    assert (key, feature_set) == ("trend-iforest", None)
    assert adapter == {"name": "sklearn-iforest-trend", "formatVersion": "trend-iforest-v1"}, adapter
    assert settings["frame"] == "trend" and settings["windowSpec"]["lookbackMinutes"] == 15 and settings["windowSpec"]["allowedLatenessSec"] == 120
    assert settings["featureRecipe"] == "trend-features-v1" and settings["aggregationRuleVersion"] == "trend-aggregation-v1"
    assert threshold["direction"] == "higher_is_anomaly", threshold
    # 보정 tick이 적어(약 120) 분위수 하한 0.99
    assert threshold["quantile"] == trend_model.threshold_quantile(threshold["referenceCount"]) == 0.99, threshold
    assert settings["split"] == "all" and settings["sourceTimeSplit"]["policy"] == trend_model.SOURCE_TIME_SPLIT_POLICY, settings
    counts = settings["tickCounts"]
    assert counts["train"] + counts["validation"] + counts["test"] == counts["candidate"] and result["splitCounts"], (counts, result)
    artifacts = {row[0]: row[1:] for row in conn.execute(
        """SELECT id,kind::text,relative_path,content_hash,feature_set_id,fit_artifact_id,metadata,format_version
             FROM ml_artifacts WHERE id = ANY(%s)""", ([model_id, fit_id],)).fetchall()}
    conn.commit()
    fit_kind, fit_path, fit_hash, fit_set, _, fit_meta, fit_format = artifacts[fit_id]
    model_kind, model_path, model_hash, model_set, model_fit, _, _ = artifacts[model_id]
    assert (fit_kind, model_kind, fit_set, model_set, model_fit) == ("fit", "model", None, None, fit_id)
    assert fit_path.endswith(".json") and model_path.endswith(".joblib") and fit_meta["loader"] == "json" and fit_format == "trend-iforest-v1"
    for relative, digest in ((fit_path, fit_hash), (model_path, model_hash)):
        assert hashlib.sha256((artifact_root / relative).read_bytes()).hexdigest() == digest, relative
    fit = trend_model.read_fit(artifact_root / fit_path)
    assert fit["sourceId"] == spec["sourceId"] and fit["lookbackMinutes"] == 15 and fit["timezone"] == "Asia/Seoul" and fit["timezoneAssumed"] is True
    assert len(fit["keyReference"]) == 3 and fit["threshold"] == threshold and fit["sourceTimeSplit"] == settings["sourceTimeSplit"]
    return result, fit


def verify_evaluate(conn, spec, version, fit):
    request = {"kind": "evaluate", "sourceId": spec["sourceId"], "snapshotId": version["snapshotId"],
               "configVersionId": version["configVersionId"], "purpose": "validation"}
    result = succeeded(conn, request, config=version["configVersionId"], snapshot=version["snapshotId"])
    assert result["applicability"] == "valid" and result["scoredCount"] > 0 and result["unavailableCount"] == 0, result
    row = conn.execute("""SELECT purpose::text,evaluation_spec_version,applicability,population_count,scored_count,unavailable_count,metrics,reason_codes
                            FROM run_evaluations WHERE id=%s""", (result["evaluationId"],)).fetchone()
    conn.commit()
    purpose, metric_version, applicability, population, scored, unavailable, metrics, reasons = row
    assert (purpose, metric_version, applicability) == ("validation", "trend-eval-v1", "valid")
    assert population == scored + sum(metrics["notReady"].values()) and unavailable == 0 and scored == result["scoredCount"]
    assert reasons == ["labels_unavailable"] and metrics["sourceTimeSplit"] == fit["sourceTimeSplit"], (metrics, reasons)
    # 검증 몫 = 학습 때 경계 [trainUntil, validationUntil)(전체 시계열 가운데라 대용 수집 범위 안). 키 3개 모두 표에 있어 몫 전체 tick
    train_until, validation_until = trend_model.split_bounds(fit["sourceTimeSplit"])
    assert population == 3 * (validation_until - train_until), (population, train_until, validation_until)
    # 창이 몫 경계 앞 칸을 보므로 몫 처음 W분도 이력 부족(window)이나 범위 미확인이 아니다
    assert metrics["insufficientHistoryDetail"]["window"] == 0 and metrics["notReady"]["coverage_unknown"] == 0, metrics
    # 적용 관문 조건 일부(activeModelSet.ts의 평가 조건 — purpose·applicability·scored·unavailable)를 이 평가가 만족한다.
    gate = conn.execute("""SELECT count(*) FROM run_evaluations e WHERE e.config_version_id=%s AND e.purpose='validation'
                             AND e.applicability='valid' AND e.scored_count>0 AND e.unavailable_count=0""", (version["configVersionId"],)).fetchone()[0]
    conn.commit()
    assert gate == 1


def verify_rule_reference(conn, spec, version):
    """창 변화 규칙 기준 학습(trend_rule_reference, 039): 같은 스냅샷으로 큐 작업 → ops_trend_rule_references 1행(Trainer 역할 INSERT),
    문서 hash = document_sha256, 결과 요약 = 추천(p95·p99 함께). 최소 튜닝 tick(500) 미만이면 종료 실패 + 요약."""
    request = {"kind": "trend_rule_reference", "snapshotId": version["snapshotId"], "sourceId": spec["sourceId"], "lookbackMinutes": 15,
               "alertBudgetPerDay": 48}
    status, code, summary = finish(conn, submit(conn, request, snapshot=version["snapshotId"]))
    assert (status, code) == ("failed", "insufficient_trend_rule_ticks"), (status, code, summary)
    assert summary["tuningTicks"] < trend_rule_reference.MIN_TUNING_TICKS, summary
    assert conn.execute("SELECT count(*) FROM ops_trend_rule_references").fetchone()[0] == 0
    conn.commit()
    with patch.object(trend_rule_reference, "MIN_TUNING_TICKS", 50):
        result = succeeded(conn, request, snapshot=version["snapshotId"])
    row = conn.execute("""SELECT source_id::text, snapshot_id::text, lookback_minutes, format_version, document, document_sha256, job_id::text
                            FROM ops_trend_rule_references WHERE id=%s""", (result["referenceId"],)).fetchone()
    conn.commit()
    assert row[:4] == (spec["sourceId"], version["snapshotId"], 15, "trend-rule-reference-v1"), row[:4]
    document = trend_rules.check_document(row[4], expected_sha256=row[5])
    assert len(document["keyReference"]) == 3 and document["recommendation"] == result["recommendation"]
    recommendation = result["recommendation"]
    assert [item["name"] for item in recommendation["percentiles"]] == ["p95", "p99"], recommendation
    assert recommendation["policy"] == "trend-rule-alert-budget-v1" and recommendation["alertBudgetPerDay"] == 48
    print(f"rule reference threshold {recommendation['threshold']} stoppedBy {recommendation['stoppedBy']} "
          f"tuning {recommendation['tuning']} heldOut {recommendation['heldOut']}", flush=True)
    return result


def main():
    dsn = os.environ["PIPELINE_TEST_DATABASE_URL"]
    parsed = urlsplit(dsn)
    assert parsed.hostname in {"localhost", "127.0.0.1"} and parsed.path.startswith("/qa_")
    with tempfile.TemporaryDirectory(prefix="powercode-trend-model-") as directory:
        artifact_root = Path(directory).resolve()
        os.environ.update(DATABASE_URL=dsn, ARTIFACT_ROOT=str(artifact_root))
        with psycopg.connect(dsn) as conn:
            spec, rows = seed(conn)
            verify_insufficient(conn, spec)
            version, fit = verify_train(conn, spec, artifact_root, rows)
            verify_evaluate(conn, spec, version, fit)
            verify_rule_reference(conn, spec, version)
    print("trend model integration passed: train (NULL feature set, .json fit, trend settings, source-time split), insufficient ticks, "
          "key-tick validation evaluation on the same source-time part, window-rule reference job")


if __name__ == "__main__":
    main()
