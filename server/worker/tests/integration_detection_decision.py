"""판정 구조 v2 실행 경로의 실제 PostgreSQL 시험. 합성 입력만 쓰고, 격리된 localhost QA DB에서만 돌린다.

실행: PIPELINE_TEST_DATABASE_URL=postgresql://...@127.0.0.1:<port>/qa_detection_decision
      python server/worker/tests/integration_detection_decision.py
이 시험은 운영 리비전 표에 행을 더하고 지우므로 다른 시험과 DB를 함께 쓰지 않는다.
"""
from __future__ import annotations

import contextlib
import hashlib
import json
import os
from pathlib import Path
from queue import SimpleQueue
import sys
import tempfile
import threading
import time
from unittest.mock import patch
from urllib.parse import urlsplit
import uuid

import psycopg

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from collector.storage import ingest_observation
from integration_research_pipeline import observe, source
from detector import attempt_v04, operational_state
from detector.computation import legacy_feature_hash
from detector.hard_rules import HARD_RULES, V3_HARD_RULE_IDS, read_hard_rule_snapshot
from detector.jobs import claim_waiting_input, enqueue_observation
from detector.operational_state import rule_set_content_hash
from detector.relation_inputs import read_relation_inputs
from detector.relation_plan import needs_relation_inputs, plan_relations
from detector.runner import process_detection_message
from detector.status_rule import default_policy
from feature_fit import definitions_hash, fit_features, transform
from pg_queue import claim, enqueue
from trainer.catalog import register_feature_set
import model_adapters

REPO = Path(__file__).resolve().parents[3]
R1_HASH = "de6a2ad8d0dcee189f36852a279263d3408f826632b95b4f14a97406b801bed0"
DEFINITIONS = [{"name": "count_total", "expression": {"op": "field", "field": "P.total_count"}},
               {"name": "count_error", "expression": {"op": "field", "field": "P.error_count"}}]
FIT_DEFINITIONS = [{"name": "count_raw", "expression": {"op": "field", "field": "P.total_count"}},
                   {"name": "count_centered", "expression": {"op": "group_centered", "groupBy": "P.adapter_type",
                                                             "value": {"op": "field", "field": "P.total_count"}}}]
# 기한이 주제가 아닌 시험은 부하에 흔들리지 않게 허용 상한을 쓴다.
LONG_DEADLINE = 30000
RAW = {"status": "S", "start_time_raw": "2026-01-01 00:00:00", "end_time_raw": "2026-01-01 00:00:01",
       "total_count": "10", "success_count": "10", "error_count": "0", "retry_count": "0"}
ELAPSED_SOFT = {"id": "soft:elapsed_ms-3f9a2c1d", "name": "처리 시간", "field": "elapsed_ms", "operator": "gt",
                "threshold": 5000, "unit": "ms", "severity": "warning", "enabled": True}
RETRY_SOFT = {"id": "soft:retry_count-91ab77e0", "name": "재시도", "field": "retry_count", "operator": "gte",
              "threshold": 3, "unit": "count", "severity": "info", "enabled": True}
ROOT: Path


V2_HARD_RULES = [rule for rule in HARD_RULES if rule["id"] not in V3_HARD_RULE_IDS]


def hard_rules(**enabled):
    """v1·v2 행의 내장 4개 전체(v3 전용 2개 제외). enabled에 false로 준 규칙만 끈다(키는 - 대신 _)."""
    return [{**rule, "enabled": enabled.get(rule["id"].split(":")[1].replace("-", "_"), True)}
            for rule in V2_HARD_RULES]


@contextlib.contextmanager
def contract(value):
    with patch.dict(os.environ, {"DETECT_JOB_CONTRACT": value}):
        yield


def save_rule_set(conn, *, hard=None, soft=(), version=2, content_hash=None, extra=None):
    snapshot = {"hardRules": hard if hard is not None else hard_rules(), "softRules": list(soft), **(extra or {})}
    revision = conn.execute("SELECT max(revision)+1 FROM ops_rule_set_revisions").fetchone()[0]
    conn.execute("""INSERT INTO ops_rule_set_revisions(revision,content_hash,content_hash_version,snapshot,changes,summary,
        saved_by_actor_id) VALUES(%s,%s,%s,%s::jsonb,'[]','{}','integration')""",
        (revision, content_hash or rule_set_content_hash(snapshot, version), version, json.dumps(snapshot)))
    conn.commit()
    return revision


def save_policy(conn, policy):
    revision = conn.execute("SELECT COALESCE(max(revision),0)+1 FROM ops_detection_policy_revisions").fetchone()[0]
    conn.execute("""INSERT INTO ops_detection_policy_revisions(revision,policy,saved_by_actor_id)
        VALUES(%s,%s::jsonb,'integration')""", (revision, json.dumps(policy)))
    conn.commit()
    return revision


def policy(deadline=3000, **k):
    return {"version": 2, "policyKey": "category-k-of-n-or-v1", "k": {"hard": 1, "soft": 1, "ml": 1, **k},
            "deadlineMs": deadline}


def save_models(conn, models):
    revision = conn.execute("SELECT max(revision)+1 FROM ops_active_model_set_revisions").fetchone()[0]
    conn.execute("""INSERT INTO ops_active_model_set_revisions(revision,snapshot,changes,changed_by_actor_id)
        VALUES(%s,%s::jsonb,'[]','integration')""", (revision, json.dumps({"models": models})))
    conn.commit()
    return revision


def active(config_id, key="iforest"):
    return {"configVersionId": str(config_id), "modelKey": key, "displayName": key, "activatedAtRevision": 1}


def config(conn, sid, spec):
    identifier = uuid.uuid4()
    conn.execute("""INSERT INTO ml_config_versions(id,source_id,configuration_spec,explanation_spec,content_hash,
        created_by_actor_id,created_at) VALUES(%s,%s,%s::jsonb,'{}',%s,'integration',clock_timestamp())""",
        (identifier, sid, json.dumps(spec), hashlib.sha256(str(identifier).encode()).hexdigest()))
    conn.commit()
    return identifier


def artifact(conn, kind, path, feature_set, fit=None, *, runtime):
    identifier = uuid.uuid4()
    relative = Path(path).resolve().relative_to(ROOT.resolve()).as_posix()
    data = Path(path).read_bytes()
    conn.execute("""INSERT INTO ml_artifacts(id,kind,relative_path,content_hash,byte_size,feature_set_id,fit_artifact_id,
        format_version,runtime_version,metadata,created_at) VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,'{}',clock_timestamp())""",
        (identifier, kind, relative, hashlib.sha256(data).hexdigest(), len(data), feature_set, fit,
         runtime["formatVersion"], runtime["runtimeVersion"]))
    return identifier


def trained_model(conn, sid):
    """실제 IF 산출물. 입력은 합성 건수다."""
    feature_set = register_feature_set(conn, DEFINITIONS, "integration", definition_kind="operator_defined")
    rows = [{"features": {"count_total": float(10 + index % 40), "count_error": float(index % 3)}} for index in range(1000)]
    trained = model_adapters.train_iforest(rows, [item["name"] for item in DEFINITIONS], str(ROOT / str(uuid.uuid4())))
    identifier = config(conn, sid, {"schemaVersion": 3, "featureSetId": str(feature_set)})
    fit = artifact(conn, "fit", trained["fitPath"], feature_set, runtime=trained)
    model = artifact(conn, "model", trained["modelPath"], feature_set, fit, runtime=trained)
    conn.execute("""INSERT INTO ml_config_models(config_version_id,model_key,feature_set_id,model_artifact_id,fit_artifact_id,
        adapter_spec,training_settings,threshold_spec) VALUES(%s,'iforest',%s,%s,%s,'{}',%s::jsonb,%s::jsonb)""",
        (identifier, feature_set, model, fit,
         json.dumps({"featureNames": [item["name"] for item in DEFINITIONS], "thresholdPolicy": "train-internal-p99-v1"}),
         json.dumps(trained["thresholdSpec"])))
    conn.commit()
    return identifier, feature_set


def fitted_model(conn, sid):
    """fit 상태를 쓰는 모델. 변수 캐시 키에 모델 식별이 없어 이 값은 저장하면 안 된다."""
    feature_set = register_feature_set(conn, FIT_DEFINITIONS, "integration", definition_kind="operator_defined")
    raws = [{"total_count": str(10 + index % 40), "adapter_type": "HTTP"} for index in range(1000)]
    state = fit_features(FIT_DEFINITIONS, [{"raw": raw} for raw in raws], snapshot_id=uuid.uuid4())
    rows = [{"features": transform(FIT_DEFINITIONS, raw, state)[0]} for raw in raws]
    names = [item["name"] for item in FIT_DEFINITIONS]
    trained = model_adapters.train_iforest(rows, names, str(ROOT / str(uuid.uuid4())), preprocessing=state)
    identifier = config(conn, sid, {"schemaVersion": 3, "featureSetId": str(feature_set)})
    fit = artifact(conn, "fit", trained["fitPath"], feature_set, runtime=trained)
    model = artifact(conn, "model", trained["modelPath"], feature_set, fit, runtime=trained)
    conn.execute("""INSERT INTO ml_config_models(config_version_id,model_key,feature_set_id,model_artifact_id,fit_artifact_id,
        adapter_spec,training_settings,threshold_spec) VALUES(%s,'iforest',%s,%s,%s,'{}',%s::jsonb,%s::jsonb)""",
        (identifier, feature_set, model, fit,
         json.dumps({"featureNames": names, "thresholdPolicy": "train-internal-p99-v1",
                     "definitionsHash": definitions_hash(FIT_DEFINITIONS)}),
         json.dumps(trained["thresholdSpec"])))
    conn.commit()
    return identifier, feature_set


def v04_job(conn, sid, key, raw=None):
    seen = observe(conn, sid, f"{key}-{uuid.uuid4()}", {**RAW, **(raw or {})})
    with contract("v04"):
        payload = enqueue_observation(conn, seen.observation_id)
    conn.commit()
    return seen, payload


def attempt(conn, payload):
    """Detector 실행 고리와 같이 임대·처리한다. 실패는 예외 값으로 돌려준다."""
    identifier = uuid.UUID(payload["jobId"])
    conn.execute("UPDATE powercode_queue.detection_logs SET available_at=clock_timestamp() WHERE id=%s", (identifier,))
    conn.commit()
    message = claim(conn, "detection", message_id=identifier)
    conn.commit()
    assert message is not None, "message_not_claimable"
    try:
        process_detection_message(conn, message, ROOT)
        conn.commit()
    except Exception as exc:
        conn.rollback()
        return exc
    return None


def judged(conn, payload):
    failure = attempt(conn, payload)
    assert failure is None, repr(failure)
    return decision(conn, payload)


def decision(conn, payload):
    row = conn.execute("""SELECT status::text,rule_status::text,ml_status::text,decision_code,anomaly_score,evidence,
        config_version_id,latency_status::text FROM run_process_decisions WHERE job_id=%s""", (payload["jobId"],)).fetchone()
    conn.commit()
    return row


def job_state(conn, payload):
    row = conn.execute("""SELECT contract_version,status::text,input_config_version_id,attempt_count,error_code
        FROM run_jobs WHERE id=%s""", (payload["jobId"],)).fetchone()
    conn.commit()
    return row


def interims(conn, payload):
    rows = conn.execute("""SELECT attempt_id,kind,evidence_version,payload,superseded_by_attempt_id,reason_code
        FROM run_decision_interims WHERE job_id=%s ORDER BY created_at,seq""", (payload["jobId"],)).fetchall()
    conn.commit()
    return rows


class SpyQueue(SimpleQueue):
    """메인 스레드의 대기 시간을 기록한다. 기한보다 오래 기다리면 늦은 모델에 끌려간 것이다."""
    waits: list = []

    def get(self, block=True, timeout=None):
        type(self).waits.append(timeout)
        return super().get(block, timeout)


def wait_until(predicate, message, seconds=10):
    limit = time.monotonic() + seconds
    while not predicate():
        assert time.monotonic() < limit, message
        time.sleep(.01)


def other_connection():
    return psycopg.connect(os.environ["DATABASE_URL"], autocommit=True)


def interim_count(payload):
    with other_connection() as other:
        return other.execute("SELECT count(*) FROM run_decision_interims WHERE job_id=%s",
                             (payload["jobId"],)).fetchone()[0]


def after_interims(payload, count, run):
    """고정 대기 대신 앞선 기록이 DB에 남은 뒤에 방법을 끝내 도착 순서를 강제한다."""
    def wrapped(*args):
        wait_until(lambda: interim_count(payload) >= count, f"interim {count} not written")
        return run(*args)
    return wrapped


def materialized(conn, payload):
    count = conn.execute("""SELECT count(*) FROM data_feature_materializations m
        JOIN run_process_decisions d ON d.process_observation_id=m.observation_id WHERE d.job_id=%s""",
        (payload["jobId"],)).fetchone()[0]
    conn.commit()
    return count


def method(evidence, method_id):
    return next(item for item in evidence["methodResults"] if item["methodId"] == method_id)


def assert_fail_closed(conn, sid, reason, key):
    """판정 행 없이 시도가 실패하고, 빈 판정이나 정상으로 대신하지 않는다."""
    _, payload = v04_job(conn, sid, key)
    failure = attempt(conn, payload)
    assert isinstance(failure, ValueError) and str(failure).startswith(reason), repr(failure)
    assert decision(conn, payload) is None, key
    state = job_state(conn, payload)
    assert state[1] == "queued" and state[3] == 1 and state[4].startswith(reason), state
    # 원인 코드는 작업·시도·큐 어디서 봐도 같다.
    stored = conn.execute("""SELECT a.error_code,q.last_error FROM run_job_attempts a
        JOIN powercode_queue.detection_logs q ON q.id=a.job_id WHERE a.job_id=%s""", (payload["jobId"],)).fetchone()
    conn.commit()
    assert stored[0].startswith(reason) and stored[1].startswith(reason), stored
    return payload


def pinning_and_fail_closed(conn, sid):
    _, payload = v04_job(conn, sid, "pinned-default")
    assert "configVersionId" not in payload, payload
    assert job_state(conn, payload)[:3] == ("v04", "queued", None)
    row = judged(conn, payload)
    evidence = row[5]
    assert evidence["ruleSetRevision"] == 1 and evidence["ruleSetHash"] == R1_HASH, evidence
    assert evidence["detectionPolicyRevision"] == 0 and evidence["activeModelSetRevision"] == 0
    assert evidence["detectionPolicy"] == policy(), evidence["detectionPolicy"]
    print("PASS (a) 시도 시작 고정: r1·기본 정책(리비전 0)·활성 집합 r0, 모델 없이 룰만 판정")

    # 시도 도중 저장은 그 시도에 영향이 없고, 재시도는 새로 읽는다.
    real_execute = attempt_v04.execute_methods
    saved = []

    def save_during_attempt(*args, **kwargs):
        if not saved:
            with psycopg.connect(os.environ["DATABASE_URL"]) as other:
                saved.append(save_rule_set(other, hard=hard_rules(process_status=False)))
        return real_execute(*args, **kwargs)

    _, payload = v04_job(conn, sid, "pinned-during", {"status": "F", "total_count": "10", "success_count": "9",
                                                      "error_count": "1"})
    with patch.object(attempt_v04, "execute_methods", save_during_attempt):
        row = judged(conn, payload)
    assert row[5]["ruleSetRevision"] == 1 and method(row[5], "hard:process-status")["anomalous"] is True, row[5]
    _, payload = v04_job(conn, sid, "pinned-next", {"status": "F", "total_count": "10", "success_count": "9",
                                                    "error_count": "1"})
    row = judged(conn, payload)
    assert row[5]["ruleSetRevision"] == saved[0] and row[5]["checkers"]["hr"]["status"] == "skipped", row[5]["checkers"]
    assert row[5]["statusRulePolicy"] is None and row[0] == "complete" and row[5]["anomalous"] is False, row[5]
    good = save_rule_set(conn)

    real_build = attempt_v04.build_evidence

    def fail_once(*args, **kwargs):
        patch_state["calls"] += 1
        if patch_state["calls"] == 1:
            with psycopg.connect(os.environ["DATABASE_URL"]) as other:
                patch_state["revision"] = save_rule_set(other, hard=hard_rules(negative_duration=False))
            raise ValueError("simulated_attempt_failure")
        return real_build(*args, **kwargs)

    patch_state = {"calls": 0}
    _, payload = v04_job(conn, sid, "pinned-retry")
    with patch.object(attempt_v04, "build_evidence", fail_once):
        first = attempt(conn, payload)
        assert str(first) == "simulated_attempt_failure" and decision(conn, payload) is None
        row = judged(conn, payload)
    assert row[5]["ruleSetRevision"] == patch_state["revision"] > good, row[5]["ruleSetRevision"]
    assert "hard:negative-duration" not in [item["methodId"] for item in row[5]["methodResults"]]
    save_rule_set(conn)
    print("PASS (a) 시도 도중 저장은 그 시도에 영향 없음, 다음 작업·재시도는 새 리비전을 읽음")

    # 같은 객체: 판정과 evidence 기록이 읽기 1회의 결과를 함께 쓴다.
    seen = {"reads": [], "evaluated": [], "recorded": []}
    real_read, real_runners = operational_state.read_hard_rule_snapshot, attempt_v04.hard_rule_runners

    def read(rules, *rest):
        seen["reads"].append(real_read(rules, *rest))
        return seen["reads"][-1]

    def runners(selection, raw, *rest):
        seen["evaluated"].append(selection)
        return real_runners(selection, raw, *rest)

    def build(policy_value, methods, revisions, selection, **kwargs):
        seen["recorded"].append(selection)
        return real_build(policy_value, methods, revisions, selection, **kwargs)

    _, payload = v04_job(conn, sid, "same-selection", {"status": "H"})
    with patch.object(operational_state, "read_hard_rule_snapshot", read), \
            patch.object(attempt_v04, "hard_rule_runners", runners), patch.object(attempt_v04, "build_evidence", build):
        judged(conn, payload)
    assert len(seen["reads"]) == len(seen["evaluated"]) == len(seen["recorded"]) == 1, seen
    assert seen["reads"][0] is seen["evaluated"][0] is seen["recorded"][0]
    print("PASS (a) HardRuleSelection은 시도당 1회 읽고 판정·build_evidence가 같은 객체를 씀")

    # 저장 검증을 거치지 않은 비정상 상태. 뒤에 정상 리비전을 저장해 복구한다.
    save_rule_set(conn, content_hash="0" * 64)
    assert_fail_closed(conn, sid, "rule_set_hash_mismatch", "hash-mismatch")
    save_rule_set(conn, version=1, content_hash=rule_set_content_hash({"hardRules": hard_rules(), "softRules": []}, 2))
    assert_fail_closed(conn, sid, "rule_set_hash_mismatch", "hash-version")
    save_rule_set(conn, hard=[*hard_rules(), {"id": "hard:unknown-rule", "enabled": True, "severity": "critical"}])
    assert_fail_closed(conn, sid, "hard_rule_unknown", "unknown-hard")
    save_rule_set(conn, soft=[{**ELAPSED_SOFT, "id": "sr:r00-3f9a2c1d"}])
    assert_fail_closed(conn, sid, "method_kind_not_allowed", "sr-method")
    save_rule_set(conn, hard=hard_rules(process_status=False, negative_duration=False, success_with_error=False,
                                        count_conservation=False))
    assert_fail_closed(conn, sid, "detection_methods_empty", "no-methods")
    save_rule_set(conn)
    save_policy(conn, policy(hard=9))
    assert_fail_closed(conn, sid, "combination_k_out_of_range:hard", "k-above-n")
    save_policy(conn, policy(hard=0))
    assert_fail_closed(conn, sid, "combination_k_out_of_range:hard", "k-below-one")
    save_policy(conn, {"mode": "parallel", "deadlineMs": 3000, "combination": "any_anomaly"})
    assert_fail_closed(conn, sid, "invalid_detection_policy", "v1-policy")
    save_policy(conn, {**policy(), "policyKey": "unknown-policy"})
    assert_fail_closed(conn, sid, "unsupported_detection_policy", "unknown-policy")
    save_policy(conn, policy())

    # 뷰 0행: 불변 트리거를 이 연결에서만 건너뛰고 활성 집합을 비웠다가 복구한다.
    stored = conn.execute("SELECT revision,snapshot,changes,changed_by_actor_id FROM ops_active_model_set_revisions").fetchall()
    conn.execute("SET session_replication_role=replica")
    conn.execute("DELETE FROM ops_active_model_set_revisions")
    conn.execute("SET session_replication_role=DEFAULT")
    conn.commit()
    payload = assert_fail_closed(conn, sid, "operational_state_unavailable", "view-empty")
    conn.execute("SET session_replication_role=replica")
    for revision, snapshot, changes, actor in stored:
        conn.execute("""INSERT INTO ops_active_model_set_revisions(revision,snapshot,changes,changed_by_actor_id)
            VALUES(%s,%s::jsonb,%s::jsonb,%s)""", (revision, json.dumps(snapshot), json.dumps(changes), actor))
    conn.execute("SET session_replication_role=DEFAULT")
    conn.commit()
    row = judged(conn, payload)
    assert row[0] == "complete" and job_state(conn, payload)[1:4:2] == ("succeeded", 2), job_state(conn, payload)
    print("PASS (a) fail-closed 10종(hash·hash 버전·미지 규칙·sr·방법 0개·k 2종·정책 2종·뷰 0행): 판정 행 없음, 원인 코드 기록, 복구 뒤 재시도 판정")

    _, payload = v04_job(conn, sid, "all-attempts-fail")
    save_rule_set(conn, content_hash="1" * 64)
    for number in (1, 2, 3):
        failure = attempt(conn, payload)
        assert str(failure) == "rule_set_hash_mismatch", failure
    state = job_state(conn, payload)
    assert state[1] == "failed" and state[3] == 3 and decision(conn, payload) is None, state
    assert state[4] == "rule_set_hash_mismatch", state
    save_rule_set(conn)
    print("PASS (a) 세 시도 모두 실패하면 작업이 판정 없이 failed")


def evidence_and_columns(conn, sid, model_config, feature_set):
    save_policy(conn, policy(deadline=LONG_DEADLINE))
    revision = save_rule_set(conn, soft=[ELAPSED_SOFT, RETRY_SOFT])
    model_revision = save_models(conn, [active(model_config)])

    # 소프트룰만 이상. 건수가 학습 범위 안이라 IF는 정상이다.
    seen, payload = v04_job(conn, sid, "soft-only", {"end_time_raw": "2026-01-01 00:00:08", "total_count": "20",
                                                     "success_count": "20"})
    row = judged(conn, payload)
    status, rule_status, ml_status, code, score, evidence, config_id, latency = row
    assert (status, rule_status, ml_status) == ("complete", "succeeded", "succeeded"), row[:3]
    assert config_id is None and latency == "unavailable"
    assert evidence["schemaVersion"] == 4 and evidence["ruleSetRevision"] == revision
    assert evidence["activeModelSetRevision"] == model_revision
    assert [item["methodId"] for item in evidence["methodResults"]] == [
        "hard:process-status", "hard:negative-duration", "hard:success-with-error", "hard:count-conservation",
        ELAPSED_SOFT["id"], RETRY_SOFT["id"], "ml:iforest"], evidence["methodResults"]
    soft = method(evidence, ELAPSED_SOFT["id"])
    assert soft["anomalous"] is True and soft["riskLevel"] == "warning" and soft["observedValue"] == "8000", soft
    assert soft["condition"] == {"field": "elapsed_ms", "operator": "gt", "threshold": "5000", "unit": "ms"}, soft
    assert code == soft["code"] == "SOFT_ELAPSED_MS_3F9A2C1D", code
    model = method(evidence, "ml:iforest")
    assert model["status"] == "succeeded" and model["methodVersion"] == "process-iforest-v1", model
    assert model["modelVersionId"] == str(model_config) and type(model["score"]) is float, model
    assert model["scoreDetail"]["thresholdPolicy"] == "train-internal-p99-v1", model
    assert model["scoreDetail"]["raw"] == model["score"] and abs(float(score) - model["score"]) < 1e-9, (score, model)
    assert model["anomalous"] is False and model["riskLevel"] is None, model
    assert model["attribution"] == {"version": "baseline-shapley-v1", "status": "skipped", "reason": "not_anomalous"}
    composite = evidence["composite"]
    assert (composite["status"], composite["anomalous"], composite["grade"]) == ("complete", True, "anomaly_sign"), composite
    assert composite["risk"] == {"policy": "risk-max-v1", "levelTable": "method-defined-v2", "status": "rated",
                                 "level": "warning", "determinedBy": [ELAPSED_SOFT["id"]], "unratedMethods": []}, composite
    assert composite["policy"] == {key: value for key, value in evidence["detectionPolicy"].items() if key != "deadlineMs"}
    assert all(type(item["elapsedMs"]) in (int, float) for item in evidence["methodResults"])
    assert composite["firstAnomalyElapsedMs"] == soft["elapsedMs"], composite
    assert evidence["categoryResults"]["hard"] == {"n": 4, "k": 1, "result": "normal", "status": "succeeded",
                                                   "anomalous": False}, evidence["categoryResults"]
    assert evidence["checkers"]["sr"] == {"status": "skipped", "anomalous": None, "evidence": []}
    assert evidence["requestedMode"] == "parallel" and evidence["actualPaths"] == ["rule", "ml"]
    assert evidence["outcomes"] == {"classificationVersion": "detector-outcomes-v1"}
    assert evidence["observation"]["id"] == str(seen.observation_id) and evidence["telemetry"]["status"] == "measured"
    assert evidence["telemetry"]["metrics"]["inferenceMs"]["value"] is not None, evidence["telemetry"]["metrics"]
    assert conn.execute("""SELECT count(*) FROM ops_pipeline_measurements WHERE observation_id=%s AND stage='detector'
        AND config_version_id IS NULL""", (seen.observation_id,)).fetchone()[0] == 1
    assert conn.execute("SELECT count(*) FROM data_feature_materializations WHERE observation_id=%s AND feature_set_id=%s",
                        (seen.observation_id, feature_set)).fetchone()[0] == 1
    assert conn.execute("""SELECT count(*) FROM run_decision_events e JOIN run_process_decisions d ON d.id=e.decision_id
        WHERE d.job_id=%s""", (payload["jobId"],)).fetchone()[0] == 1
    summary = conn.execute("SELECT result_summary FROM run_jobs WHERE id=%s", (payload["jobId"],)).fetchone()[0]
    assert summary["status"] == "complete" and summary["checkers"] == evidence["checkers"], summary
    conn.commit()
    print("PASS (b) evidence v4 전체·판정 열·이상 징후·위험도 주의·실제 IF 점수·측정 행 저장")

    # 하드룰 이상 + 소프트 이상: 등급은 이상, 위험도는 최고값, 코드는 상태 규칙이 우선이다.
    _, payload = v04_job(conn, sid, "hard-grade", {"status": "F", "end_time_raw": "2026-01-01 00:00:09",
                                                   "total_count": "20", "success_count": "19", "error_count": "1"})
    row = judged(conn, payload)
    composite = row[5]["composite"]
    assert composite["grade"] == "anomaly" and composite["risk"]["level"] == "critical", composite
    assert row[3] == "PROCESS_STATUS_F", row[3]
    assert composite["basisMethods"] == ["hard:process-status", ELAPSED_SOFT["id"]], composite

    # 상태 규칙의 코드별 단계는 고정한 룰 세트 값이 evidence·위험도에 그대로 쓰인다.
    custom = {"PROCESS_STATUS_F": "critical", "PROCESS_STATUS_P": "warning", "PROCESS_STATUS_Z": "warning",
              "PROCESS_STATUS_H": "critical", "PROCESS_STATUS_N": "info"}
    rules = hard_rules()
    rules[0] = {**rules[0], "severity": {"byCode": custom}}
    save_rule_set(conn, hard=rules)
    _, payload = v04_job(conn, sid, "custom-level", {"status": "H"})
    row = judged(conn, payload)
    assert row[5]["composite"]["risk"]["level"] == "critical" and row[3] == "PROCESS_STATUS_H", row[5]["composite"]
    assert row[5]["statusRulePolicy"]["mapping"]["H"] == "critical" and row[5]["statusRulePolicy"]["version"] == "process-status-hr-v2"
    save_rule_set(conn, soft=[ELAPSED_SOFT, RETRY_SOFT])

    # 입력 없음·정의 밖 값: 정상으로 바꾸지 않는다.
    _, payload = v04_job(conn, sid, "undetermined", {"status": "Q"})
    row = judged(conn, payload)
    assert row[0] == "partial" and row[5]["anomalous"] is None and row[5]["composite"]["grade"] == "undetermined", row[5]["composite"]
    assert row[5]["composite"]["risk"]["status"] == "not_applicable" and row[3] is None
    assert method(row[5], "hard:process-status")["cause"] == "input_invalid"

    # 한 소프트룰 비정상이 다른 방법 결과를 지우지 않는다(행동 변경 2). 숫자가 아닌 값은 재시도 소프트룰만 failed다.
    _, payload = v04_job(conn, sid, "soft-isolated", {"status": "F", "retry_count": "많음", "total_count": "20",
                                                      "success_count": "19", "error_count": "1"})
    row = judged(conn, payload)
    assert row[0] == "partial" and row[1] == "failed" and row[5]["anomalous"] is True, row[:3]
    assert method(row[5], RETRY_SOFT["id"])["cause"] == "input_invalid", row[5]["methodResults"]
    assert method(row[5], "hard:process-status")["anomalous"] is True
    print("PASS (b) 이상 등급·코드 순서, 코드별 단계, 미판정 보존, 소프트룰 오류 격리")

    # 산출물 변조·다른 source 모델은 그 모델만 미판정이다.
    other_source = source(conn, "다른 원천")
    _, payload = v04_job(conn, other_source, "model-other-source")
    row = judged(conn, payload)
    model = method(row[5], "ml:iforest")
    assert (model["status"], model["cause"]) == ("not_ready", "not_configured"), model
    assert model["evidence"] == [{"reason": "config_source_mismatch"}] and row[0] == "partial" and row[2] == "not_ready"
    assert row[5]["anomalous"] is None, "모델 미판정인데 정상이 되면 안 된다"
    print("PASS (b) 다른 source 모델은 not_configured와 사유를 남기고 정상이 되지 않음")

    # 모르는 schemaVersion 구성은 모델 행이 있어도 읽지 않는다. 그 모델만 미판정이고 룰 결과는 남는다.
    unknown = config(conn, sid, {"schemaVersion": 4, "featureSetId": str(feature_set)})
    conn.execute("""INSERT INTO ml_config_models(config_version_id,model_key,feature_set_id,model_artifact_id,fit_artifact_id,
        adapter_spec,training_settings,threshold_spec) SELECT %s,model_key,feature_set_id,model_artifact_id,fit_artifact_id,
        adapter_spec,training_settings,threshold_spec FROM ml_config_models WHERE config_version_id=%s""", (unknown, model_config))
    conn.commit()
    save_models(conn, [active(unknown)])
    _, payload = v04_job(conn, sid, "model-unknown-schema")
    row = judged(conn, payload)
    model = method(row[5], "ml:iforest")
    assert (model["status"], model["cause"], model["evidence"]) == (
        "not_ready", "not_configured", [{"reason": "unsupported_config_schema"}]), model
    assert model["modelVersionId"] == str(unknown) and row[0] == "partial" and row[5]["anomalous"] is None, row[:3]
    assert method(row[5], "hard:process-status")["status"] == "succeeded", row[5]["methodResults"]
    save_models(conn, [active(model_config)])
    print("PASS (b) 모르는 schemaVersion 모델은 unsupported_config_schema로 그 모델만 미판정")

    # 산출물 파일이 없으면 준비 안 됨, 있는데 내용이 다르면 실패다.
    path = conn.execute("""SELECT a.relative_path FROM ml_config_models c JOIN ml_artifacts a ON a.id=c.model_artifact_id
        WHERE c.config_version_id=%s""", (model_config,)).fetchone()[0]
    conn.commit()
    artifact_file = ROOT / path
    original = artifact_file.read_bytes()
    artifact_file.write_bytes(original + b"tampered")
    _, payload = v04_job(conn, sid, "artifact-tampered")
    row = judged(conn, payload)
    model = method(row[5], "ml:iforest")
    assert (model["status"], model["cause"], model["failureCode"]) == ("failed", "failure", "artifact_invalid"), model
    assert row[0] == "partial" and row[2] == "failed" and row[5]["anomalous"] is None, row[:3]
    artifact_file.unlink()
    _, payload = v04_job(conn, sid, "artifact-missing")
    row = judged(conn, payload)
    model = method(row[5], "ml:iforest")
    assert (model["status"], model["cause"], model["failureCode"]) == ("not_ready", "not_configured", None), model
    assert row[2] == "not_ready" and row[5]["anomalous"] is None, row[:3]
    artifact_file.write_bytes(original)

    # fit 파일만 없어도 준비 안 됨이다.
    fit_path = conn.execute("""SELECT a.relative_path FROM ml_config_models c JOIN ml_artifacts a ON a.id=c.fit_artifact_id
        WHERE c.config_version_id=%s""", (model_config,)).fetchone()[0]
    conn.commit()
    fit_file = ROOT / fit_path
    fit_original = fit_file.read_bytes()
    fit_file.unlink()
    _, payload = v04_job(conn, sid, "artifact-fit-missing")
    row = judged(conn, payload)
    model = method(row[5], "ml:iforest")
    assert (model["status"], model["cause"], model["failureCode"]) == ("not_ready", "not_configured", None), model
    fit_file.write_bytes(fit_original)
    _, payload = v04_job(conn, sid, "artifact-restored")
    assert method(judged(conn, payload)[5], "ml:iforest")["status"] == "succeeded"
    print("PASS (b) 산출물 변조는 failed·artifact_invalid, 모델·fit 파일 없음은 not_ready·not_configured, 복구 뒤 정상 실행")

    # 모델 입력이 없거나 변환에 실패하면 feature_unavailable이다(D22).
    seen = observe(conn, sid, f"ml-input-missing-{uuid.uuid4()}", {key: value for key, value in RAW.items() if key != "total_count"})
    with contract("v04"):
        payload = enqueue_observation(conn, seen.observation_id)
    conn.commit()
    row = judged(conn, payload)
    model = method(row[5], "ml:iforest")
    assert (model["status"], model["cause"], model["anomalous"]) == ("not_ready", "feature_unavailable", None), model
    assert row[2] == "not_ready" and row[4] is None, row[:5]

    def broken_features(*_args):
        raise ValueError("feature_failed")

    _, payload = v04_job(conn, sid, "ml-input-broken")
    with patch.object(attempt_v04, "calculate_features", broken_features):
        row = judged(conn, payload)
    assert method(row[5], "ml:iforest")["cause"] == "feature_unavailable", row[5]["methodResults"]
    print("PASS (b) ML 입력 결측·변환 실패는 not_ready·feature_unavailable")

    save_models(conn, [active(model_config), active(uuid.uuid4(), "minibatch_kmeans")])
    _, payload = v04_job(conn, sid, "model-not-executable")
    row = judged(conn, payload)
    assert method(row[5], "ml:minibatch_kmeans")["cause"] == "not_executable", row[5]["methodResults"]
    assert row[4] is None, "활성 ML이 2개면 anomaly_score는 null이다"
    save_models(conn, [])
    print("PASS (b) 실행 불가 모델 분리, 활성 ML 2개면 점수 열 null")

    fit_config, fit_set = fitted_model(conn, sid)
    save_models(conn, [active(fit_config)])
    seen, payload = v04_job(conn, sid, "fitted-features", {"adapter_type": "HTTP"})
    row = judged(conn, payload)
    assert method(row[5], "ml:iforest")["status"] == "succeeded", row[5]["methodResults"]
    assert conn.execute("SELECT count(*) FROM data_feature_materializations WHERE observation_id=%s AND feature_set_id=%s",
                        (seen.observation_id, fit_set)).fetchone()[0] == 0
    conn.commit()
    save_models(conn, [])
    print("PASS (b) fit을 쓰는 모델의 변수값은 저장하지 않음")
    save_policy(conn, policy())
    return revision


def queue_status(conn, payload):
    row = conn.execute("SELECT status FROM powercode_queue.detection_logs WHERE id=%s", (payload["jobId"],)).fetchone()
    conn.commit()
    return row[0]


def success_store_pipeline(conn, sid):
    """v04 성공 저장 묶음(detector/finish.py): 묶음 안 오류·ack 0행은 측정 행까지 ROLLBACK, 같은 연결의 다음 판정은 정상."""
    import detector.finish as finish
    # 판정 INSERT를 실제 DB 오류로 막는다(묶음에서 측정 INSERT 뒤, 완료·ack 앞). 시험 동안만 있는 트리거.
    conn.execute("""CREATE FUNCTION qa_reject_decision() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN RAISE EXCEPTION 'qa decision rejected'; END $$""")
    conn.execute("""CREATE TRIGGER qa_reject_decision BEFORE INSERT ON run_process_decisions
        FOR EACH ROW EXECUTE FUNCTION qa_reject_decision()""")
    conn.commit()
    try:
        seen, payload = v04_job(conn, sid, "pipeline-trigger")
        failure = attempt(conn, payload)
    finally:
        conn.rollback()
        conn.execute("DROP TRIGGER qa_reject_decision ON run_process_decisions")
        conn.execute("DROP FUNCTION qa_reject_decision()")
        conn.commit()
    assert isinstance(failure, psycopg.errors.RaiseException) and "qa decision rejected" in str(failure), repr(failure)
    assert decision(conn, payload) is None and measurements(conn, seen.observation_id) == []
    state = job_state(conn, payload)
    assert (state[1], state[4]) == ("queued", "detection_processing_failed"), state
    assert queue_status(conn, payload) == "pending" and conn.pgconn.pipeline_status == 0

    # ack가 0행(큐 임대를 잃은 것과 같음): 다른 lease_token으로 ack 문장을 만든다.
    real_statement = finish.acknowledge_statement

    def other_token(queue, message):
        sql, params = real_statement(queue, message)
        return sql, (params[0], uuid.uuid4())

    seen, payload = v04_job(conn, sid, "pipeline-ack")
    with patch.object(finish, "acknowledge_statement", other_token):
        failure = attempt(conn, payload)
    assert isinstance(failure, RuntimeError) and str(failure) == "training_queue_lease_lost", repr(failure)
    assert decision(conn, payload) is None and measurements(conn, seen.observation_id) == []
    state = job_state(conn, payload)
    assert (state[1], state[4]) == ("queued", "detection_processing_failed"), state
    assert queue_status(conn, payload) == "pending"

    # 같은 연결로 다음 판정: 판정 1행, 측정 detector → judgment_store, 작업·시도 succeeded, 큐 done.
    seen, payload = v04_job(conn, sid, "pipeline-after")
    assert judged(conn, payload) is not None
    assert [item[0] for item in measurements(conn, seen.observation_id)] == ["detector", "judgment_store"]
    state = job_state(conn, payload)
    assert (state[1], state[4]) == ("succeeded", None), state
    attempt_row = conn.execute("""SELECT a.status::text,a.error_code,a.finished_at IS NOT NULL FROM run_jobs j
        JOIN run_job_attempts a ON a.id=j.current_attempt_id WHERE j.id=%s""", (payload["jobId"],)).fetchone()
    conn.commit()
    assert attempt_row == ("succeeded", None, True), attempt_row
    assert queue_status(conn, payload) == "done"
    print("PASS 성공 저장 묶음: 묶음 안 트리거 오류·ack 0행은 측정 행까지 ROLLBACK·시도 실패, 다음 판정은 시도·작업·큐 완료")


def ml_attribution(conn, sid, model_config):
    """ML 기여도(detection-decision.md 6.1): 이상 T인 ML 결과만 계산해 methodResults[ml].attribution에 저장한다.
    계산 예외는 attribution.failed로 흡수되고 판정 행·방법 결과는 그대로 저장된다."""
    save_policy(conn, policy(deadline=LONG_DEADLINE))
    save_rule_set(conn)
    # 합성 학습값이 격자라 범위 밖 행의 점수가 판정선(p99)에 머문다. 같은 산출물·낮춘 판정선의 구성으로 이상 T를 만든다.
    lowered = config(conn, sid, conn.execute("SELECT configuration_spec FROM ml_config_versions WHERE id=%s",
                                             (model_config,)).fetchone()[0])
    conn.execute("""INSERT INTO ml_config_models(config_version_id,model_key,feature_set_id,model_artifact_id,fit_artifact_id,
        adapter_spec,training_settings,threshold_spec) SELECT %s,model_key,feature_set_id,model_artifact_id,fit_artifact_id,
        adapter_spec,training_settings,threshold_spec || '{"value": "0.5"}'::jsonb FROM ml_config_models
        WHERE config_version_id=%s""", (lowered, model_config))
    conn.commit()
    save_models(conn, [active(lowered)])
    far = {"total_count": "5000", "success_count": "4000", "error_count": "1000"}
    _, payload = v04_job(conn, sid, "ml-attribution", far)
    row = judged(conn, payload)
    model = method(row[5], "ml:iforest")
    assert model["status"] == "succeeded" and model["anomalous"] is True, model
    found = model["attribution"]
    assert found["status"] == "succeeded" and found["version"] == "baseline-shapley-v1", found
    assert found["scoreActual"] == model["score"] and found["threshold"] == model["scoreDetail"]["threshold"], found
    assert [player["playerId"] for player in found["players"]] == ["count_total", "count_error"], found["players"]
    assert abs(found["efficiencyError"]) <= max(1e-9, 1e-9 * abs(model["score"])), found
    assert found["topK"] and len(found["counterfactual"]) == len(found["topK"]), found
    assert type(found["computeMs"]) is float and "attribution" not in json.dumps(row[5]["telemetry"])
    assert "ml:iforest" in row[5]["composite"]["basisMethods"], row[5]["composite"]

    # 같은 입력에서 기여도 계산이 예외를 내도 판정·방법 결과는 같고 attribution만 failed다.
    _, payload = v04_job(conn, sid, "ml-attribution-broken", far)
    with patch.object(model_adapters, "score_iforest_batch", side_effect=RuntimeError("attribution_broken")):
        broken = judged(conn, payload)
    failed = method(broken[5], "ml:iforest")
    assert failed["attribution"]["status"] == "failed" and failed["attribution"]["failureCode"] == "exception", failed
    assert set(failed["attribution"]) == {"version", "status", "failureCode", "computeMs"}, failed["attribution"]
    keep = ("status", "anomalous", "score", "scoreDetail", "code", "cause", "failureCode")
    assert {key: failed[key] for key in keep} == {key: model[key] for key in keep}, (failed, model)
    assert broken[:5] == row[:5] and broken[5]["composite"]["basisMethods"] == row[5]["composite"]["basisMethods"]
    save_models(conn, [])
    print("PASS ML 기여도: 이상 T만 계산·저장(재현·효율성), 계산 예외는 attribution.failed로만 남고 판정 불변")


def interim_records(conn, sid, model_config):
    save_policy(conn, policy(deadline=LONG_DEADLINE))
    save_rule_set(conn, soft=[ELAPSED_SOFT])
    save_models(conn, [active(model_config)])
    real_soft, real_score = attempt_v04.evaluate_soft_rule, model_adapters.score_iforest

    # 상태 F가 먼저, 소프트 T가 뒤에 오고 ML이 가장 늦다.
    raw = {"status": "F", "end_time_raw": "2026-01-01 00:00:09", "total_count": "20", "success_count": "19", "error_count": "1"}
    _, payload = v04_job(conn, sid, "interim-order", raw)
    with patch.object(attempt_v04, "evaluate_soft_rule", after_interims(payload, 1, real_soft)), \
            patch.object(model_adapters, "score_iforest", after_interims(payload, 2, real_score)):
        row = judged(conn, payload)
    records = interims(conn, payload)
    assert [item[1] for item in records] == ["first_anomaly", "evidence_added"], records
    first, added = records[0][3], records[1][3]
    assert records[0][2] == records[1][2] == "detector-evidence-v4"
    assert first["schemaVersion"] == 4 and first["composite"]["basisMethods"] == ["hard:process-status"], first["composite"]
    assert first["composite"]["grade"] == "anomaly" and first["composite"]["status"] == "partial", first["composite"]
    assert first["ruleSetRevision"] == row[5]["ruleSetRevision"] and first["ruleSetHash"] == row[5]["ruleSetHash"]
    assert first["detectionPolicy"] == row[5]["detectionPolicy"] and first["activeModelSetRevision"] == row[5]["activeModelSetRevision"]
    pending = [item for item in first["methodResults"] if item["cause"] == "pending"]
    assert {item["methodId"] for item in pending} == {ELAPSED_SOFT["id"], "ml:iforest"}, first["methodResults"]
    assert all(item["elapsedMs"] is None for item in pending)
    assert added["composite"]["basisMethods"] == ["hard:process-status", ELAPSED_SOFT["id"]], added["composite"]
    assert [item["methodId"] for item in added["methodResults"] if item["cause"] == "pending"] == ["ml:iforest"]
    assert first["elapsedMs"] < added["elapsedMs"], (first["elapsedMs"], added["elapsedMs"])
    assert row[5]["composite"]["basisMethods"] == added["composite"]["basisMethods"] or "ml:iforest" in row[5]["composite"]["basisMethods"]
    assert "cause" not in row[5] and all(item["cause"] != "pending" for item in row[5]["methodResults"])
    events = conn.execute("""SELECT event_kind FROM run_decision_events e JOIN run_decision_interims i ON i.id=e.interim_id
        WHERE i.job_id=%s ORDER BY e.id""", (payload["jobId"],)).fetchall()
    assert [item[0] for item in events] == ["first_anomaly", "evidence_added"], events
    conn.commit()
    print("PASS (c) 첫 이상·근거 추가 기록, 전체 스냅샷·미도착 pending·같은 리비전, 이벤트 순서")

    # 근거가 그대로면 결과가 더 도착해도 새로 쓰지 않는다. 호출 횟수를 세어 두 번째 도착을 기다린다.
    calls = []
    real_call = attempt_v04.InterimRecorder.__call__

    def counted(recorder, methods):
        real_call(recorder, methods)
        calls.append(1)

    def score_after_second_arrival(*args):
        wait_until(lambda: len(calls) >= 2, "second arrival did not reach the recorder")
        return real_score(*args)

    _, payload = v04_job(conn, sid, "interim-same-basis", {**raw, "end_time_raw": "2026-01-01 00:00:01"})
    with patch.object(attempt_v04, "evaluate_soft_rule", after_interims(payload, 1, real_soft)), \
            patch.object(attempt_v04.InterimRecorder, "__call__", counted), \
            patch.object(model_adapters, "score_iforest", score_after_second_arrival):
        row = judged(conn, payload)
    assert [item[1] for item in interims(conn, payload)] == ["first_anomaly"] and len(calls) == 2, calls
    assert method(row[5], ELAPSED_SOFT["id"])["anomalous"] is False, row[5]["methodResults"]
    print("PASS (c) 근거가 같으면 결과가 더 도착해도 기록하지 않음")

    # 이상이 없으면 최종까지 기록이 없다.
    _, payload = v04_job(conn, sid, "interim-none", {"total_count": "20", "success_count": "20"})
    row = judged(conn, payload)
    assert interims(conn, payload) == [] and row[5]["anomalous"] is False, row[5]["composite"]

    # 재시도: 이전 시도 기록은 새 시도가 닫는다.
    real_build = attempt_v04.build_evidence
    calls = []

    def fail_first(*args, **kwargs):
        calls.append(1)
        if len(calls) == 1:
            raise ValueError("simulated_attempt_failure")
        return real_build(*args, **kwargs)

    _, payload = v04_job(conn, sid, "interim-superseded", raw)
    with patch.object(attempt_v04, "build_evidence", fail_first), \
            patch.object(model_adapters, "score_iforest", after_interims(payload, 1, real_score)):
        assert str(attempt(conn, payload)) == "simulated_attempt_failure"
        before = interims(conn, payload)
        assert before and before[0][1] == "first_anomaly"
        row = judged(conn, payload)
    kinds = [item[1] for item in interims(conn, payload)]
    assert kinds.count("superseded") == 1 and row[5]["anomalous"] is True, kinds
    closed = next(item for item in interims(conn, payload) if item[1] == "superseded")
    assert closed[0] == before[0][0] and closed[4] != closed[0], closed

    # 모든 시도 실패: 열린 기록은 최종 없음으로 닫힌다.
    def always_fail(*_args, **_kwargs):
        raise ValueError("simulated_attempt_failure")

    _, payload = v04_job(conn, sid, "interim-no-final", raw)
    with patch.object(attempt_v04, "build_evidence", always_fail), \
            patch.object(model_adapters, "score_iforest", after_interims(payload, 1, real_score)):
        for _ in range(3):
            assert str(attempt(conn, payload)) == "simulated_attempt_failure"
    records = interims(conn, payload)
    assert job_state(conn, payload)[1] == "failed" and decision(conn, payload) is None
    assert "no_final" in [item[1] for item in records], [item[1] for item in records]
    assert [item[5] for item in records if item[1] == "no_final"] == ["simulated_attempt_failure"], records
    print("PASS (c) 이상 없으면 기록 없음, 재시도 대체됨, 전 시도 실패 최종 없음")

    # 기한: 측정값 기록, 기한 뒤 결과 버림, 기한 뒤 중간 기록 없음.
    # 기한은 시도 시작부터 재므로 상태 규칙이 부하에도 그 안에 끝나도록 충분히 둔다.
    revision = save_policy(conn, policy(deadline=2000))
    released, finished = threading.Event(), threading.Event()
    real_run_model, real_telemetry = attempt_v04._run_model, attempt_v04._telemetry

    def stuck_score(*args):
        released.wait(30)
        return real_score(*args)

    def run_model(*args):
        try:
            return real_run_model(*args)
        finally:
            finished.set()

    def telemetry_after_late_model(*args, **kwargs):
        # 메인 스레드는 이미 ML을 timeout으로 정했다. 그 뒤에 모델 스레드가 끝나도 그 값은 쓰이면 안 된다.
        assert not finished.is_set(), "메인이 기한에 돌아오지 않고 모델을 기다렸다"
        released.set()
        assert finished.wait(30), "late model did not finish"
        time.sleep(.02)
        return real_telemetry(*args, **kwargs)

    _, payload = v04_job(conn, sid, "deadline", raw)
    SpyQueue.waits = []
    with patch.object(model_adapters, "score_iforest", stuck_score), patch.object(attempt_v04, "_run_model", run_model), \
            patch.object(attempt_v04, "_telemetry", telemetry_after_late_model), \
            patch("detector.method_runner.SimpleQueue", SpyQueue):
        row = judged(conn, payload)
    assert max(SpyQueue.waits, default=0) <= 2 + 1e-6, SpyQueue.waits
    model = method(row[5], "ml:iforest")
    assert (model["status"], model["cause"], model["anomalous"]) == ("not_ready", "timeout", None), model
    assert model["elapsedMs"] >= 1999.9, model["elapsedMs"]
    assert row[0] == "partial" and row[2] == "not_ready" and row[5]["anomalous"] is True, row[:3]
    assert row[5]["detectionPolicyRevision"] == revision and row[5]["detectionPolicy"]["deadlineMs"] == 2000
    assert row[5]["composite"]["risk"]["level"] == "critical"
    assert materialized(conn, payload) == 0, "기한을 넘긴 모델의 값은 저장하지 않는다"
    assert row[5]["telemetry"]["metrics"]["inferenceMs"]["value"] is None, row[5]["telemetry"]["metrics"]["inferenceMs"]

    # 결과는 기한 안에 도착했지만 메인 스레드가 늦으면 중간 기록을 쓰지 않는다.
    real_decide = attempt_v04.decide
    stuck = threading.Event()

    def late_decide(policy_value, methods):
        time.sleep(policy_value.deadline_ms / 1000 + .05)
        return real_decide(policy_value, methods)

    def blocked_score(*args):
        stuck.wait(30)
        return real_score(*args)

    _, payload = v04_job(conn, sid, "interim-after-deadline", raw)
    with patch.object(attempt_v04, "decide", late_decide), patch.object(model_adapters, "score_iforest", blocked_score):
        row = judged(conn, payload)
    stuck.set()
    assert interims(conn, payload) == [] and row[5]["anomalous"] is True, interims(conn, payload)
    save_policy(conn, policy())
    save_models(conn, [])
    save_rule_set(conn)
    print("PASS (c) 기한 초과 elapsedMs 측정값, 늦은 모델의 변수·측정값 저장 없음, 기한 뒤 중간 기록 없음, 확인된 이상 유지")


def lease_loss(conn, sid):
    """소유권을 잃은 시도는 판정도 중간 기록도 남기지 않는다."""
    save_policy(conn, policy(deadline=LONG_DEADLINE))
    save_rule_set(conn)
    raw = {"status": "F", "total_count": "10", "success_count": "9", "error_count": "1"}
    save_rule_set(conn, soft=[ELAPSED_SOFT])
    real_soft = attempt_v04.evaluate_soft_rule
    real_lock = attempt_v04.lock_training_ownership

    # 큐 임대만 잃는 경우는 DB 트리거가 보지 않으므로 Detector의 소유권 확인이 막아야 한다.
    real_decide = attempt_v04.decide
    _, payload = v04_job(conn, sid, "lease-queue", raw)

    def expire_queue_then_decide(*args):
        with other_connection() as other:
            other.execute("UPDATE powercode_queue.detection_logs SET lease_until=clock_timestamp()-interval '1 second' WHERE id=%s",
                          (payload["jobId"],))
        return real_decide(*args)

    def hold_soft(*args):
        wait_until(lambda: gate.is_set(), "attempt did not stop")
        return real_soft(*args)

    gate = threading.Event()
    with patch.object(attempt_v04, "decide", expire_queue_then_decide), patch.object(attempt_v04, "evaluate_soft_rule", hold_soft):
        failure = attempt(conn, payload)
    gate.set()
    assert isinstance(failure, RuntimeError), repr(failure)
    assert interims(conn, payload) == [] and decision(conn, payload) is None
    print("PASS 임대 상실: 큐 임대를 잃으면 중간 기록을 쓰지 않음")

    # 중간 기록에서 임대 상실을 확인하면 시도를 멈춘다. 뒤에서 소유권이 돌아와도 판정을 쓰지 않는다.
    answers = [False]

    def lost_once(*args):
        return answers.pop() if answers else real_lock(*args)

    gate = threading.Event()
    _, payload = v04_job(conn, sid, "lease-interim-once", raw)
    with patch.object(attempt_v04, "lock_training_ownership", lost_once), patch.object(attempt_v04, "evaluate_soft_rule", hold_soft):
        failure = attempt(conn, payload)
    gate.set()
    assert str(failure) == "detection_lease_lost", repr(failure)
    assert interims(conn, payload) == [] and decision(conn, payload) is None
    assert job_state(conn, payload)[1:5:3] == ("queued", "detection_processing_failed"), job_state(conn, payload)
    print("PASS 임대 상실: 중간 기록에서 잃으면 시도를 멈추고 판정을 쓰지 않음")

    # 최종 저장 직전 소유권 확인.
    save_rule_set(conn)
    _, payload = v04_job(conn, sid, "lease-final")
    with patch.object(attempt_v04, "lock_training_ownership", lambda *args: False):
        failure = attempt(conn, payload)
    assert str(failure) == "detection_lease_lost" and decision(conn, payload) is None, repr(failure)

    # 임대 갱신 스레드가 상실을 알린 경우.
    class LostHeartbeat:
        lost = True

        def __init__(self, *args, **kwargs):
            pass

        def start(self):
            pass

        def stop(self):
            pass

    _, payload = v04_job(conn, sid, "lease-heartbeat")
    with patch("trainer.lease.TrainingLeaseHeartbeat", LostHeartbeat):
        failure = attempt(conn, payload)
    assert str(failure) == "detection_lease_lost" and decision(conn, payload) is None, repr(failure)

    # 시도 임대가 실제로 만료된 경우.
    real_telemetry = attempt_v04._telemetry
    _, payload = v04_job(conn, sid, "lease-attempt")

    def expire_attempt(*args, **kwargs):
        with other_connection() as other:
            other.execute("UPDATE run_job_attempts SET lease_until=clock_timestamp()-interval '1 second' WHERE job_id=%s",
                          (payload["jobId"],))
        return real_telemetry(*args, **kwargs)

    with patch.object(attempt_v04, "_telemetry", expire_attempt):
        failure = attempt(conn, payload)
    assert isinstance(failure, RuntimeError) and decision(conn, payload) is None, repr(failure)
    save_policy(conn, policy())
    print("PASS 임대 상실: 최종 소유권 확인, 갱신 스레드 상실, 시도 임대 만료 모두 판정을 쓰지 않음")


def legacy_paths(conn, sid):
    status = default_policy(sid)
    rule_only = config(conn, sid, {"statusRulePolicy": status,
                                   "detectionPolicy": {"mode": "rule_only", "deadlineMs": LONG_DEADLINE, "combination": "selected_path"}})
    legacy = config(conn, sid, {"statusRulePolicy": status})
    parallel = config(conn, sid, {"statusRulePolicy": status,
                                  "detectionPolicy": {"mode": "parallel", "deadlineMs": LONG_DEADLINE, "combination": "any_anomaly"}})

    def v03(key, config_id, raw=None, setting="v03"):
        seen = observe(conn, sid, f"{key}-{uuid.uuid4()}", {**RAW, **(raw or {})})
        with contract(setting):
            payload = enqueue_observation(conn, seen.observation_id, config_id=config_id)
        conn.commit()
        return seen, payload

    # 기본 설정은 v03이고 판정 구조는 그대로다.
    with patch.dict(os.environ):
        os.environ.pop("DETECT_JOB_CONTRACT", None)
        seen = observe(conn, sid, f"default-{uuid.uuid4()}", {**RAW, "status": "F"})
        payload = enqueue_observation(conn, seen.observation_id, config_id=rule_only)
        conn.commit()
    assert payload["configVersionId"] == str(rule_only) and job_state(conn, payload)[:3] == ("v03", "queued", rule_only)
    row = judged(conn, payload)
    evidence = row[5]
    assert evidence["schemaVersion"] == 3 and row[6] == rule_only and row[:3] == ("complete", "succeeded", "skipped"), row[:3]
    assert row[3] == "PROCESS_STATUS_F" and evidence["detectionPolicy"]["mode"] == "rule_only"
    assert evidence["statusRulePolicy"]["version"] == "process-status-hr-v1"
    assert "methodResults" not in evidence and "composite" not in evidence and "ruleSetRevision" not in evidence
    assert evidence["checkers"]["sr"]["evidence"] == [{"reason": "sr_experiment_pending"}]
    assert interims(conn, payload) == [] and evidence["requestedMode"] == "rule_only"
    print("PASS (d) 기본 설정 v03 작업: rule_only 구성 evidence v3·구성 열 유지, 중간 기록 없음")

    _, payload = v03("legacy-policy", legacy, {"status": "P"})
    row = judged(conn, payload)
    assert row[5]["schemaVersion"] == 3 and row[5]["detectionPolicy"] == {
        "mode": "parallel", "deadlineMs": 3000, "combination": "any_anomaly", "legacy": True}, row[5]["detectionPolicy"]
    assert row[0] == "partial" and row[1] == "succeeded" and row[2] == "not_ready" and row[5]["anomalous"] is True
    assert row[5]["ruleSeverities"] == ["warning"], "v1 상태 규칙의 P 단계는 그대로다"
    _, payload = v03("v1-status-n", rule_only, {"status": "N", "end_time_raw": ""})
    row = judged(conn, payload)
    assert row[5]["anomalous"] is True and row[5]["ruleSeverities"] == ["warning"], "v1의 N은 END_TIME과 무관하게 이상·주의다"
    _, payload = v03("v1-status-h", rule_only, {"status": "H"})
    row = judged(conn, payload)
    assert row[0] == "unavailable" and row[5]["anomalous"] is None, "v1의 H는 미판정이다"
    print("PASS (d) legacy·v1 정책 판정 값 불변: 상태 P·N·H, 새 규칙 미적용")

    # v03 시도 실패의 기록 코드는 그대로다.
    _, payload = v03("v03-failure-code", rule_only)

    def broken_context(*_args):
        raise ValueError("config_source_mismatch")

    with patch("detector.computation.load_context", broken_context):
        failure = attempt(conn, payload)
    assert str(failure) == "config_source_mismatch", repr(failure)
    assert job_state(conn, payload)[4] == "detection_processing_failed", job_state(conn, payload)
    last_error = conn.execute("SELECT last_error FROM powercode_queue.detection_logs WHERE id=%s", (payload["jobId"],)).fetchone()[0]
    conn.commit()
    assert last_error == "detection_processing_failed", last_error
    print("PASS (d) v03 시도 실패 코드는 detection_processing_failed 유지")

    # v04 설정에서도 입력 검증은 v03이고, 그 구성의 판정을 쓴다.
    conn.execute("INSERT INTO ops_input_controls(source_id,updated_by_actor_id) VALUES(%s,'integration') ON CONFLICT DO NOTHING", (sid,))
    conn.execute("UPDATE ops_input_controls SET config_version_id=%s WHERE source_id=%s", (parallel, sid))
    conn.commit()
    seen = observe(conn, sid, f"input-validation-{uuid.uuid4()}", {**RAW, "status": "F"})
    with contract("v04"):
        payload = enqueue_observation(conn, seen.observation_id)
    conn.commit()
    assert payload["configVersionId"] == str(parallel) and job_state(conn, payload)[0] == "v03", payload
    with contract("v04"):
        row = judged(conn, payload)
    assert row[5]["schemaVersion"] == 3 and row[6] == parallel
    conn.execute("UPDATE ops_input_controls SET config_version_id=NULL WHERE source_id=%s", (sid,))
    conn.commit()

    # 승인 구성이 활성이어도 v04 설정의 승인 경로는 구성 없이 만든다.
    conn.execute("UPDATE ops_system_state SET active_config_version_id=%s WHERE id=1", (parallel,))
    conn.commit()
    seen = observe(conn, sid, f"approved-{uuid.uuid4()}", RAW)
    with contract("v04"):
        approved = enqueue_observation(conn, seen.observation_id, config_id=parallel)
        conn.commit()
    assert job_state(conn, approved)[:3] == ("v04", "queued", None) and "configVersionId" not in approved
    conn.execute("UPDATE ops_system_state SET active_config_version_id=NULL WHERE id=1")
    conn.commit()
    judged(conn, approved)
    print("PASS (d) v04 설정에서 입력 검증은 v03 유지, 활성 구성을 고른 승인 입력은 v04")

    # 같은 입력은 전환 전후로 작업 1개다.
    seen = observe(conn, sid, f"one-job-a-{uuid.uuid4()}", RAW)
    first = enqueue_observation(conn, seen.observation_id, config_id=rule_only)
    conn.commit()
    conn.execute("UPDATE ops_input_controls SET config_version_id=NULL WHERE source_id=%s", (sid,))
    with contract("v04"):
        second = enqueue_observation(conn, seen.observation_id)
    conn.commit()
    assert second["jobId"] == first["jobId"] and second["configVersionId"] == str(rule_only), second
    seen = observe(conn, sid, f"one-job-b-{uuid.uuid4()}", RAW)
    with contract("v04"):
        first = enqueue_observation(conn, seen.observation_id)
        repeated = enqueue_observation(conn, seen.observation_id)
    conn.commit()
    assert repeated["jobId"] == first["jobId"]
    second = enqueue_observation(conn, seen.observation_id, config_id=rule_only)
    conn.commit()
    assert second["jobId"] == first["jobId"] and "configVersionId" not in second, second
    count = conn.execute("""SELECT count(*) FROM run_jobs j JOIN run_input_manifests m ON m.id=j.input_manifest_id
        WHERE j.kind='detect' AND m.process_observation_id=%s""", (seen.observation_id,)).fetchone()[0]
    conn.commit()
    assert count == 1, count

    def job_count(observation_id):
        count = conn.execute("""SELECT count(*) FROM run_jobs j JOIN run_input_manifests m ON m.id=j.input_manifest_id
            WHERE j.kind='detect' AND m.process_observation_id=%s""", (observation_id,)).fetchone()[0]
        conn.commit()
        return count

    def concurrent_with_manifest_state(key, keep_manifest):
        """앞 생산자가 커밋하기 전에 뒤 생산자가 들어온다. 어느 잠금에서 기다리는지는 pg_locks로 확인한다."""
        seen = observe(conn, sid, f"{key}-{uuid.uuid4()}", RAW)
        if keep_manifest:
            # 작업 없이 manifest만 커밋된 상태. 코드는 이 상태를 만들지 않으므로 지워서 만든다.
            made = enqueue_observation(conn, seen.observation_id, config_id=rule_only)
            conn.commit()
            conn.execute("DELETE FROM powercode_queue.detection_logs WHERE id=%s", (made["jobId"],))
            conn.execute("DELETE FROM run_jobs WHERE id=%s", (made["jobId"],))
            conn.commit()
        first = enqueue_observation(conn, seen.observation_id, config_id=rule_only)
        answer = {}

        def concurrent():
            with psycopg.connect(os.environ["DATABASE_URL"]) as other:
                answer["payload"] = enqueue_observation(other, seen.observation_id)

        def waiting():
            with other_connection() as watcher:
                return watcher.execute("""SELECT count(*) FROM pg_stat_activity
                    WHERE wait_event_type='Lock' AND datname=current_database()""").fetchone()[0] > 0

        with contract("v04"):
            worker = threading.Thread(target=concurrent)
            worker.start()
            wait_until(lambda: waiting() or not worker.is_alive(), "second producer neither waited nor finished")
            assert worker.is_alive(), "앞 트랜잭션이 끝나기 전에 뒤 생산자가 지나갔다"
            conn.commit()
            worker.join(10)
        assert answer["payload"]["jobId"] == first["jobId"], answer
        assert job_count(seen.observation_id) == 1

    concurrent_with_manifest_state("race-new-manifest", False)
    concurrent_with_manifest_state("race-committed-manifest", True)

    # 먼저 만든 작업이 failed여도 재사용한다. 다시 판정하지 않는다.
    seen = observe(conn, sid, f"one-job-failed-{uuid.uuid4()}", RAW)
    first = enqueue_observation(conn, seen.observation_id, config_id=rule_only)
    conn.execute("UPDATE run_jobs SET status='failed',error_code='test',finished_at=clock_timestamp() WHERE id=%s", (first["jobId"],))
    conn.commit()
    with contract("v04"):
        second = enqueue_observation(conn, seen.observation_id)
    conn.commit()
    assert second["jobId"] == first["jobId"] and job_count(seen.observation_id) == 1, second
    print("PASS (d) 같은 입력의 v03·v04 작업은 어느 순서로도, 동시에 넣어도 1개, failed 작업도 재사용")

    # 옛 메시지 복구: 기존 판정 확인과 hash 대조는 v04에서도 같다.
    def legacy_message(seen, **extra):
        identifier = uuid.uuid4()
        enqueue(conn, "detection", {"schemaVersion": 1, "eventId": str(identifier), "sourceId": str(sid),
                                    "observationId": str(seen.observation_id), **extra}, message_id=identifier)
        conn.commit()
        message = claim(conn, "detection", message_id=identifier)
        conn.commit()
        return message

    seen = observe(conn, sid, f"legacy-decided-{uuid.uuid4()}", RAW)
    execution, as_of = conn.execute("SELECT execution_id,persisted_at FROM data_observations WHERE id=%s",
                                    (seen.observation_id,)).fetchone()
    conn.execute("""INSERT INTO run_process_decisions(id,execution_id,process_observation_id,config_version_id,
        input_manifest_hash,input_as_of,status,rule_status,ml_status,evidence,decided_at,latency_status)
        VALUES(%s,%s,%s,%s,%s,%s,'complete','succeeded','skipped','{}',clock_timestamp(),'unavailable')""",
        (uuid.uuid4(), execution, seen.observation_id, rule_only, "a" * 64, as_of))
    conn.commit()
    message = legacy_message(seen)
    with contract("v04"):
        process_detection_message(conn, message, ROOT)
        conn.commit()
    assert job_count(seen.observation_id) == 0, "legacy 판정이 있는 관측에 v04 작업이 새로 생겼다"
    assert conn.execute("SELECT status::text FROM powercode_queue.detection_logs WHERE id=%s", (message.id,)).fetchone()[0] == "done"
    conn.commit()

    # v03 쪽은 그 구성의 판정만 본다. 다른 구성의 판정이 있어도 작업을 만든다.
    message = legacy_message(seen, configVersionId=str(parallel))
    process_detection_message(conn, message, ROOT)
    conn.commit()
    assert job_count(seen.observation_id) == 1, "v03 복구는 다른 구성의 판정으로 막히면 안 된다"
    seen = observe(conn, sid, f"legacy-same-config-{uuid.uuid4()}", RAW)
    execution, as_of = conn.execute("SELECT execution_id,persisted_at FROM data_observations WHERE id=%s",
                                    (seen.observation_id,)).fetchone()
    conn.execute("""INSERT INTO run_process_decisions(id,execution_id,process_observation_id,config_version_id,
        input_manifest_hash,input_as_of,status,rule_status,ml_status,evidence,decided_at,latency_status)
        VALUES(%s,%s,%s,%s,%s,%s,'complete','succeeded','skipped','{}',clock_timestamp(),'unavailable')""",
        (uuid.uuid4(), execution, seen.observation_id, rule_only, "b" * 64, as_of))
    conn.commit()
    message = legacy_message(seen, configVersionId=str(rule_only))
    process_detection_message(conn, message, ROOT)
    conn.commit()
    assert job_count(seen.observation_id) == 0, "v03 복구는 같은 구성의 판정이 있으면 만들지 않는다"

    conn.execute("UPDATE ops_system_state SET active_config_version_id=%s WHERE id=1", (parallel,))
    conn.commit()
    # 구성이 없으면 대조할 기준이 없으므로, 구성 없는 값으로 계산해 맞는 모양의 hash여도 거부한다.
    empty_hash = legacy_feature_hash({"featureSetId": None, "featureHash": None}, uuid.uuid4(), "")
    for name, extra in (("wrong", {"configVersionId": str(parallel), "inputManifestHash": "0" * 64}),
                        ("no-config", {"inputManifestHash": "0" * 64}),
                        ("no-config-matching-hash", {"inputManifestHash": empty_hash})):
        seen = observe(conn, sid, f"legacy-{name}-{uuid.uuid4()}", RAW)
        message = legacy_message(seen, **extra)
        with contract("v04"):
            try:
                process_detection_message(conn, message, ROOT)
            except ValueError as exc:
                assert str(exc) == "input_manifest_mismatch", exc
            else:
                raise AssertionError(f"hash mismatch accepted: {name}")
        conn.rollback()
        assert job_count(seen.observation_id) == 0
    seen = observe(conn, sid, f"legacy-right-{uuid.uuid4()}", RAW)
    content_hash = conn.execute("SELECT content_hash FROM data_observations WHERE id=%s", (seen.observation_id,)).fetchone()[0]
    conn.commit()
    context = {"featureSetId": None, "featureHash": None}
    message = legacy_message(seen, configVersionId=str(parallel),
                             inputManifestHash=legacy_feature_hash(context, seen.observation_id, content_hash))
    with contract("v04"):
        process_detection_message(conn, message, ROOT)
        conn.commit()
    assert job_count(seen.observation_id) == 1
    conn.execute("UPDATE ops_system_state SET active_config_version_id=NULL WHERE id=1")
    conn.commit()
    print("PASS (d) 옛 메시지 복구 v04: 기존 판정이면 작업을 만들지 않고, hash가 다르면 거부")

    # 구성 없는 입력: v03 설정은 기다리고 v04 설정은 작업이 된다.
    waiting_source = source(conn, "구성 없는 입력")
    seen = observe(conn, waiting_source, f"waiting-{uuid.uuid4()}", RAW)
    waiting = enqueue_observation(conn, seen.observation_id)
    conn.commit()
    assert "jobId" not in waiting
    assert claim_waiting_input(conn) is None
    conn.commit()
    message = claim(conn, "detection", source_id=str(waiting_source))
    conn.commit()
    try:
        process_detection_message(conn, message, ROOT)
    except ValueError as exc:
        assert str(exc) == "active_config_unavailable", exc
    else:
        raise AssertionError("v03 설정의 구성 없는 입력이 작업이 됐다")
    conn.rollback()
    conn.execute("UPDATE powercode_queue.detection_logs SET status='pending',lease_until=NULL,lease_token=NULL,attempts=0 WHERE id=%s", (message.id,))
    conn.commit()
    with contract("v04"):
        message = claim_waiting_input(conn)
        conn.commit()
        assert message is not None and message.id == uuid.UUID(waiting["eventId"]), message
        process_detection_message(conn, message, ROOT)
        conn.commit()
    row = conn.execute("""SELECT j.id,j.contract_version FROM run_jobs j JOIN run_input_manifests m ON m.id=j.input_manifest_id
        WHERE j.kind='detect' AND m.process_observation_id=%s""", (seen.observation_id,)).fetchone()
    conn.commit()
    assert row[1] == "v04", row
    assert judged(conn, {"jobId": str(row[0])})[5]["schemaVersion"] == 4
    print("PASS (d) 구성 없는 입력: v03은 그대로 대기·active_config_unavailable, v04는 대기 입력을 작업으로 바꿔 판정")


def runtime_roles(conn, sid):
    """실제 권한으로 돈다. 작업 생성은 collector, 판정·중간 기록은 detector 권한이다."""
    conn.execute((REPO / "server/infra/scripts/database-roles.sql").read_text(encoding="utf-8"))
    conn.commit()
    seen = observe(conn, sid, f"roles-{uuid.uuid4()}", {**RAW, "status": "F"})
    conn.execute("SET ROLE powercode_collector")
    with contract("v04"):
        payload = enqueue_observation(conn, seen.observation_id)
    conn.commit()
    conn.execute("SET ROLE powercode_detector")
    conn.commit()
    try:
        real_soft = attempt_v04.evaluate_soft_rule

        def slow_soft(*args):
            time.sleep(.2)
            return real_soft(*args)

        save = psycopg.connect(os.environ["DATABASE_URL"])
        save_rule_set(save, soft=[ELAPSED_SOFT])
        save.close()
        with patch.object(attempt_v04, "evaluate_soft_rule", slow_soft):
            row = judged(conn, payload)
        assert row[5]["schemaVersion"] == 4 and interims(conn, payload), row[5]["composite"]
    finally:
        conn.rollback()
        conn.execute("RESET ROLE")
        conn.commit()
    print("PASS 실제 권한: collector가 v04 작업 생성, detector가 뷰 읽기·중간 기록·판정 저장")


def source_latency(conn, sid):
    """원천 → 판정 지연 열(detection-decision.md 18절). 출처 행은 Collector input_store.admit과 같은 모양으로 직접 넣는다."""
    run_id = uuid.uuid4()
    conn.execute("""INSERT INTO ops_input_runs(id,source_id,mode,settings,status)
        VALUES(%s,%s,'api','{"pollSeconds":2}'::jsonb,'running')""", (run_id, sid))
    conn.commit()
    positions = iter(range(1000))

    def judge(key, raw, phase):
        seen, payload = v04_job(conn, sid, key, raw)
        if phase is not None:
            conn.execute("""INSERT INTO data_input_origins(observation_id,run_id,mode,position,namespace,ingest_phase)
                VALUES(%s,%s,'api',%s,'integration',%s)""", (seen.observation_id, run_id, next(positions), phase))
            conn.commit()
        assert attempt(conn, payload) is None
        row = conn.execute("""SELECT d.latency_status::text,d.source_latency_ms,d.source_log_occurred_at,
                o.source_log_occurred_at,o.clock_status,
                d.source_latency_ms = extract(epoch FROM d.decided_at-o.source_log_occurred_at)*1000
            FROM run_process_decisions d JOIN data_observations o ON o.id=d.process_observation_id
            WHERE d.job_id=%s""", (payload["jobId"],)).fetchone()
        conn.commit()
        return row

    offset = {"start_time_raw": "2026-01-01 00:00:00+00:00", "end_time_raw": "2026-01-01 00:00:01+00:00"}
    status, latency, copied, observed, clock, same_clock = judge("latency-live", offset, "live")
    assert (status, clock) == ("measured", "offset") and observed is not None, (status, clock)
    assert copied == observed and latency > 0 and same_clock is True, (copied, observed, latency)
    # 원천 시계가 DB 시계보다 앞선 경우: 음수 원값 그대로 measured(집계에서 빼는 일은 API 몫)
    future = {"start_time_raw": "2999-01-01 00:00:00+00:00", "end_time_raw": "2999-01-01 00:00:01+00:00"}
    status, latency, copied, observed, _, same_clock = judge("latency-skew", future, "live")
    assert status == "measured" and latency < 0 and copied == observed and same_clock is True, (status, latency)
    # 시간대 표기 없는 원천 시각: Collector가 KST로 해석한 assumed_tz도 measured(사용자 결정 11/15)
    status, latency, copied, observed, clock, same_clock = judge("latency-assumed", {}, "live")
    assert (status, clock) == ("measured", "assumed_tz") and copied == observed and same_clock is True, (status, clock)
    # 조건 거짓: 첫 조회(initial), 출처 행 없음 — 관측 원천 시각이 있어도 복사하지 않는다
    for key, raw, phase, expected_clock in (("latency-initial", offset, "initial", "offset"),
                                            ("latency-no-origin", offset, None, "offset")):
        status, latency, copied, observed, clock, _ = judge(key, raw, phase)
        assert (status, latency, copied, clock) == ("unavailable", None, None, expected_clock), (key, status, clock)
        assert observed is not None, key
    print("PASS 원천 → 판정 지연: live·원천 시각(offset·verified_tz·assumed_tz)만 measured(음수 포함), "
          "그 밖은 unavailable·원천 시각 미복사")


def measurements(conn, observation_id):
    rows = conn.execute("""SELECT stage,config_version_id,duration_ms,measured_at FROM ops_pipeline_measurements
        WHERE observation_id=%s ORDER BY measured_at""", (observation_id,)).fetchall()
    conn.commit()
    return rows


def judgment_store(conn, sid):
    """판정 저장 소요(detection-decision.md 19절, migration 031). 재판정 제외는 integration_relation_recheck.py가 본다."""
    seen, payload = v04_job(conn, sid, "store")
    row = judged(conn, payload)
    assert row is not None
    rows = measurements(conn, seen.observation_id)
    assert [item[0] for item in rows] == ["detector", "judgment_store"], rows
    _, config_id, duration, measured_at = rows[1]
    # 판정 COMMIT 뒤 별도 트랜잭션이라 detector 행(판정과 같은 트랜잭션)보다 늦다
    assert config_id is None and duration >= 0 and measured_at > rows[0][3], rows
    committed = conn.execute("""SELECT d.decided_at < m.measured_at FROM run_process_decisions d
        JOIN ops_pipeline_measurements m ON m.observation_id=d.process_observation_id AND m.stage='judgment_store'
        WHERE d.job_id=%s""", (payload["jobId"],)).fetchone()[0]
    conn.commit()
    assert committed is True
    # 다른 단계 값은 여전히 거부(031 CHECK), feature 단계는 구성 필수
    for stage, code in (("judgment-store", "23514"), ("feature", "23514")):
        try:
            conn.execute("""INSERT INTO ops_pipeline_measurements(id,observation_id,stage,config_version_id,duration_ms)
                VALUES(%s,%s,%s,NULL,1)""", (uuid.uuid4(), seen.observation_id, stage))
            raise AssertionError(f"{stage} accepted")
        except psycopg.Error as exc:
            assert exc.sqlstate == code, (stage, exc.sqlstate)
        conn.rollback()

    # 측정 INSERT 실패를 실제 DB 오류로 강제한다: judgment_store 행만 막는 시험용 트리거
    conn.execute("""CREATE FUNCTION qa_reject_judgment_store() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN IF NEW.stage='judgment_store' THEN RAISE EXCEPTION 'qa judgment_store rejected'; END IF; RETURN NEW; END $$""")
    conn.execute("""CREATE TRIGGER qa_reject_judgment_store BEFORE INSERT ON ops_pipeline_measurements
        FOR EACH ROW EXECUTE FUNCTION qa_reject_judgment_store()""")
    conn.commit()
    try:
        seen, payload = v04_job(conn, sid, "store-fail")
        with patch.object(attempt_v04.LOGGER, "warning") as warned:
            failure = attempt(conn, payload)
        assert failure is None, repr(failure)
        assert warned.call_count == 1 and "judgment_store" in warned.call_args[0][0], warned.call_args
        assert decision(conn, payload) is not None
        state = job_state(conn, payload)
        assert (state[1], state[4]) == ("succeeded", None), state
        assert [item[0] for item in measurements(conn, seen.observation_id)] == ["detector"]
    finally:
        conn.rollback()
        conn.execute("DROP TRIGGER qa_reject_judgment_store ON ops_pipeline_measurements")
        conn.execute("DROP FUNCTION qa_reject_judgment_store()")
        conn.commit()
    # 같은 연결로 다음 판정도 측정된다(실패한 측정 트랜잭션이 연결 상태를 남기지 않음)
    seen, payload = v04_job(conn, sid, "store-after")
    judged(conn, payload)
    assert [item[0] for item in measurements(conn, seen.observation_id)] == ["detector", "judgment_store"]
    print("PASS 판정 저장 소요: 첫 판정마다 COMMIT 뒤 judgment_store 1행(구성 NULL), 다른 단계 거부, "
          "측정 INSERT 실패는 로그만 남기고 판정·작업 성공 유지")


def observe_layer(conn, sid, layer, raw):
    """T·M 행(실행 1개·리비전 1). 탐지 큐에는 넣지 않는다."""
    execution_id, key = uuid.uuid4(), f"{layer}-{uuid.uuid4()}"
    conn.execute("""INSERT INTO data_executions(id,source_id,layer,execution_key,key_parts,key_contract_version,
        first_observed_at) VALUES (%s,%s,%s,%s,'{}'::jsonb,'test-v1',clock_timestamp())""",
                 (execution_id, sid, layer, key))
    result = ingest_observation(conn, source_id=sid, layer=layer, dedup_key=key, raw=raw, execution_id=execution_id,
                                revision_no=1)
    conn.commit()
    return result


def judge_as_detector(conn, sid, key, raw):
    """실제 권한(detector)으로 판정한다."""
    _, payload = v04_job(conn, sid, key, raw)
    conn.execute("SET ROLE powercode_detector")
    conn.commit()
    try:
        return judged(conn, payload)
    finally:
        conn.rollback()
        conn.execute("RESET ROLE")
        conn.commit()


def rule_set_v3_transaction(conn, sid):
    """protocol-rules.md 10절 2~4단계: v3 행 + hard:transaction-failed. 실제 권한(detector)으로 판정한다."""
    tx_failed = {"id": "hard:transaction-failed", "enabled": True,
                 "severity": {"byCode": {"E901": "critical"}, "default": "warning"}}
    empty = {"relationRules": [], "protocolRules": []}
    save_rule_set(conn, hard=[*hard_rules(), tx_failed], version=3, extra=empty)
    transaction = f"TXF-{uuid.uuid4()}"

    def judge_as_detector_tx(raw):
        return judge_as_detector(conn, sid, "v3-tx", {**raw, "transaction_id": transaction})

    first = judge_as_detector_tx({"process_id": "IF_T_PR001", "depend_process_id": "NONE"})
    evidence = first[5]
    assert "hard:transaction-failed" not in [m["methodId"] for m in evidence["methodResults"]], evidence
    assert evidence["categoryResults"]["hard"]["n"] == 4 and evidence["composite"]["grade"] == "normal", evidence
    assert evidence["relationNotes"] == [{"ruleId": "hard:transaction-failed", "kind": "transaction",
                                          "result": "held", "reason": "transaction_pending",
                                          "waitingFor": {"layer": "T"}}], evidence
    inputs = evidence["relationInputs"]
    assert inputs["transaction"] is None and len(inputs["processes"]) == 1 and inputs["messages"] == [], inputs
    assert inputs["processes"][0]["observationId"] == evidence["observation"]["id"], inputs
    print("PASS (v3) 거래 행 전: hard:transaction-failed는 방법 결과가 아니라 relationNotes 보류, n=4")

    tx_row = observe_layer(conn, sid, "T", {"transaction_id": transaction, "status": "F", "response_code": "E901",
                                            "retry_count": "0", "interface_id": "IF_T"})
    observe_layer(conn, sid, "M", {"transaction_id": transaction, "process_id": "IF_T_PR001", "direction": "OUT",
                                   "message_id": "M-1"})
    observe_layer(conn, sid, "M", {"transaction_id": transaction, "process_id": "IF_T_PR002", "direction": "IN",
                                   "message_id": "M-1"})
    second = judge_as_detector_tx({"process_id": "IF_T_PR002", "depend_process_id": "IF_T_PR001"})
    evidence = second[5]
    failed = method(evidence, "hard:transaction-failed")
    assert (failed["anomalous"], failed["riskLevel"], failed["code"]) == (True, "critical", "HARD_TRANSACTION_FAILED")
    assert failed["evidence"] == [{"result": "hit", "transactionObservationId": str(tx_row.observation_id),
                                   "responseCode": "E901"}], failed
    assert second[3] == "HARD_TRANSACTION_FAILED" and evidence["composite"]["grade"] == "anomaly", second[3]
    inputs = evidence["relationInputs"]
    # 방금 들어온 거래 행이라 도착 확정 전이지만, 거래 실패는 행 자체 값으로 판정한다(도착 확정 불필요).
    assert inputs["transaction"] == {"executions": 1, "ambiguous": False, "arrivalConfirmed": False,
                                     "observationId": str(tx_row.observation_id), "revisionNo": 1}, inputs
    assert len(inputs["processes"]) == 2 and len(inputs["messages"]) == 2 and evidence["relationNotes"] == [], inputs
    assert evidence["rules"][-1]["ruleKey"] == "transaction-failed", evidence["rules"]
    # 같은 행으로 만든 층 A 그래프(5·6단계가 쓸 입력): 선행 문자열 일치 verified, MESSAGE_ID 인계 match.
    graph = read_relation_inputs(conn, sid, uuid.UUID(evidence["observation"]["id"])).graph
    conn.commit()
    edge = next(item for item in graph["edges"] if item["kind"] == "precedes")
    assert (edge["from"], edge["to"], edge["verification"], edge["evidence"]) == (
        f"process:{transaction}:IF_T_PR001", f"process:{transaction}:IF_T_PR002", "verified",
        {"handoff": "match", "reason": None}), edge
    print("PASS (v3) 거래 행 뒤: 같은 거래 PROCESS·MESSAGE·TRANSACTION을 읽고 STATUS F·E901 → 이상(위험)")

    observe_layer(conn, sid, "T", {"transaction_id": transaction, "status": "S", "response_code": "0000",
                                   "retry_count": "0"})
    third = judge_as_detector_tx({"process_id": "IF_T_PR003", "depend_process_id": "IF_T_PR002"})
    failed = method(third[5], "hard:transaction-failed")
    assert (failed["status"], failed["cause"], failed["evidence"]) == (
        "not_ready", "input_invalid", [{"reason": "transaction_row_ambiguous"}]), failed
    assert third[5]["composite"]["grade"] == "undetermined", third[5]["composite"]
    print("PASS (v3) 같은 재시도 번호의 거래 실행 2개 → 방법 결과 보류 input_invalid(transaction_row_ambiguous)")

    save_rule_set(conn, hard=[*hard_rules(), {**tx_failed, "enabled": False}])
    assert_fail_closed(conn, sid, "relation_rules_require_v3", "v2-new-builtin")
    save_rule_set(conn)
    print("PASS (v3) v2 행의 새 내장 규칙은 시도 실패")


def rule_set_v3_relations(conn, sid):
    """protocol-rules.md 10절 5단계: 관계 규칙 precedes·required_step과 scope 소프트룰을 실제 DB 입력으로 판정한다."""
    transaction = f"TXR-{uuid.uuid4()}"
    precedes = {"id": "hard:rel-0000000a", "kind": "precedes", "scope": {"interfaceId": "IF_R", "adapterType": "HTTP"},
                "from": {"processId": "IF_R_PR001"}, "to": {"processId": "IF_R_PR002"}, "match": None,
                "severity": "critical", "enabled": True}
    required = {"id": "hard:rel-0000000b", "kind": "required_step", "scope": {"interfaceId": "IF_R"},
                "from": {"processId": "IF_R_PR005"}, "to": None, "match": None, "severity": "warning", "enabled": True}
    scoped = {**ELAPSED_SOFT, "scope": {"processId": "IF_R_PR002", "interfaceId": "IF_R"}}
    elsewhere = {**RETRY_SOFT, "threshold": 0, "scope": {"processId": "IF_R_PR009"}}
    save_rule_set(conn, hard=hard_rules(), soft=[scoped, elsewhere], version=3,
                  extra={"relationRules": [precedes, required], "protocolRules": []})
    base = {"transaction_id": transaction, "process_id": "IF_R_PR002", "depend_process_id": "IF_R_PR001",
            "adapter_type": "HTTP"}

    first = judge_as_detector(conn, sid, "v3-rel", base)[5]
    assert [m["methodId"] for m in first["methodResults"] if m["category"] != "hard"] == [scoped["id"]], first
    assert first["categoryResults"]["hard"]["n"] == 4 and first["composite"]["grade"] == "normal", first
    assert first["relationNotes"] == [
        {"ruleId": precedes["id"], "kind": "precedes", "result": "held", "reason": "collection_incomplete",
         "waitingFor": {"processId": "IF_R_PR001"}},
        {"ruleId": None, "kind": "required_step", "result": "deferred_to_transaction", "reason": None,
         "waitingFor": {"layer": "T"}}], first["relationNotes"]
    print("PASS (v3) 관계 규칙 첫 판정(선행·거래 행 없음): 수집 미완료 보류·deferred_to_transaction 기록, n 밖, "
          "scope 맞는 소프트룰만 실행")

    # CSV 재생처럼 거래 행이 PROCESS보다 먼저 커밋된 상태: 도착 확정(최소 지연 30초) 전이라 "없음 = 위반"을 내지 않는다.
    tx_row = observe_layer(conn, sid, "T", {"transaction_id": transaction, "status": "S", "response_code": "0000",
                                            "retry_count": "0", "interface_id": "IF_R"})
    early = judge_as_detector(conn, sid, "v3-rel", {**base, "retry_count": "2"})[5]
    assert early["relationInputs"]["transaction"]["arrivalConfirmed"] is False, early["relationInputs"]
    assert precedes["id"] not in [m["methodId"] for m in early["methodResults"]], early["methodResults"]
    assert early["relationNotes"] == first["relationNotes"], early["relationNotes"]
    assert early["composite"]["grade"] == "normal", early["composite"]
    print("PASS (v3) 거래 행이 PROCESS보다 먼저(도착 확정 전): 선행 없음·필수 단계 없음을 위반으로 내지 않고 보류")

    observe(conn, sid, f"v3-rel-pred-{uuid.uuid4()}", {**RAW, **base, "process_id": "IF_R_PR001",
                                                        "depend_process_id": "NONE"})
    # 최소 지연이 지난 것으로 만든다(거래 행 persisted_at을 DB 시계 기준 1분 전으로).
    conn.execute("UPDATE data_observations SET persisted_at=clock_timestamp()-interval '1 minute' WHERE id=%s",
                 (tx_row.observation_id,))
    conn.commit()
    row = judge_as_detector(conn, sid, "v3-rel", {**base, "retry_count": "1", "end_time_raw": "2026-01-01 00:00:09"})
    evidence = row[5]
    edge = method(evidence, precedes["id"])
    assert (edge["status"], edge["anomalous"], edge["methodVersion"]) == ("succeeded", False, "relation-precedes-v1"), edge
    step = method(evidence, required["id"])
    assert (step["anomalous"], step["code"], step["riskLevel"]) == (True, "REL_REQUIRED_STEP", "warning"), step
    assert step["evidence"][0]["present"] is False, step
    assert step["evidence"][0]["transaction"] == f"transaction:{transaction}", step
    soft = method(evidence, scoped["id"])
    assert soft["anomalous"] is True, soft  # 9초 > 5초
    assert [m["methodId"] for m in evidence["methodResults"]] == [
        *(rule["id"] for rule in V2_HARD_RULES), precedes["id"], required["id"], scoped["id"]], evidence["methodResults"]
    assert evidence["composite"]["basisMethods"] == [required["id"], scoped["id"]], evidence["composite"]
    assert (row[3], evidence["composite"]["grade"], evidence["composite"]["risk"]["level"]) == (
        "REL_REQUIRED_STEP", "anomaly", "warning"), (row[3], evidence["composite"])
    assert evidence["relationNotes"] == [], evidence["relationNotes"]
    assert evidence["relationInputs"]["transaction"]["observationId"] == str(tx_row.observation_id), evidence
    assert evidence["relationInputs"]["transaction"]["arrivalConfirmed"] is True, evidence["relationInputs"]
    assert "rel-0000000b" not in [rule["ruleKey"] for rule in evidence["rules"]], evidence["rules"]
    print("PASS (v3) 거래 행 뒤 가장 늦게 끝난 PROCESS: 선행 verified → N, 필수 단계 없음 → 이상(REL_REQUIRED_STEP), "
          "관계 규칙은 rules[] 투영 밖")

    save_rule_set(conn, hard=hard_rules(), version=3, extra={"protocolRules": [], "relationRules": [
        {**precedes, "id": "hard:rel-0000000c", "kind": "lingers", "enabled": False}]})
    assert_fail_closed(conn, sid, "relation_rule_kind_unknown:hard:rel-0000000c", "v3-kind")
    save_rule_set(conn)
    print("PASS (v3) 모르는 kind는 꺼져 있어도 시도 실패(relation_rule_kind_unknown)")


def rule_set_v3_protocol(conn, sid):
    """protocol-rules.md 10절 6단계: 프로토콜 항목·미등록 인터페이스를 실제 DB 입력·실제 권한(detector)으로 판정한다."""
    unregistered = {"id": "hard:unregistered-interface", "enabled": True, "severity": "warning"}
    entry = {"id": "hard:proto-0000000a", "interfaceId": "IF_Q", "severity": "critical", "enabled": True,
             "paths": [{"channels": ["CH_A", "CH_B"], "source": {"kind": "draft"}}]}
    save_rule_set(conn, hard=[*hard_rules(), unregistered], version=3,
                  extra={"relationRules": [], "protocolRules": [entry]})
    transaction = f"TXQ-{uuid.uuid4()}"
    base = {"transaction_id": transaction, "process_id": "IF_Q_PR002", "depend_process_id": "IF_Q_PR001",
            "channel_id": "CH_C"}
    observe(conn, sid, f"v3-proto-first-{uuid.uuid4()}", {**RAW, **base, "process_id": "IF_Q_PR001",
                                                           "depend_process_id": "NONE", "channel_id": "CH_A"})
    first = judge_as_detector(conn, sid, "v3-proto", base)[5]
    assert [m["methodId"] for m in first["methodResults"]] == [rule["id"] for rule in V2_HARD_RULES], first
    assert first["relationNotes"] == [{"ruleId": None, "kind": "protocol", "result": "deferred_to_transaction",
                                       "reason": None, "waitingFor": {"layer": "T"}}], first["relationNotes"]
    assert "protocolReview" not in first and first["composite"]["grade"] == "normal", first["composite"]
    print("PASS (v3) 프로토콜 첫 판정(거래 행 없음): deferred_to_transaction 기록, 방법·n 밖")

    tx_row = observe_layer(conn, sid, "T", {"transaction_id": transaction, "status": "S", "response_code": "0000",
                                            "retry_count": "0", "interface_id": "IF_Q", "start_channel_id": "CH_A",
                                            "end_channel_id": "CH_B"})
    conn.execute("UPDATE data_observations SET persisted_at=clock_timestamp()-interval '1 minute' WHERE id=%s",
                 (tx_row.observation_id,))
    conn.commit()
    row = judge_as_detector(conn, sid, "v3-proto", {**base, "retry_count": "1", "end_time_raw": "2026-01-01 00:00:09"})
    evidence = row[5]
    proto = method(evidence, entry["id"])
    assert (proto["anomalous"], proto["code"], proto["riskLevel"], proto["methodVersion"]) == (
        True, "PROTO_PATH_UNMATCHED", "critical", "protocol-path-v1"), proto
    assert proto["evidence"] == [{"interfaceMatched": True, "routes": [
        {"steps": [f"process:{transaction}:IF_Q_PR001", f"process:{transaction}:IF_Q_PR002"], "matched": False}]}], proto
    review = evidence["protocolReview"]
    assert review == {"version": 1, "kind": "path_unmatched", "interfaceId": "IF_Q", "protocolRuleId": entry["id"],
                      "ruleSetRevision": evidence["ruleSetRevision"],
                      "transactionObservationId": str(tx_row.observation_id),
                      "routes": [{"channels": ["CH_A", "CH_C"], "pathKey": "CH_A:CH_C", "matched": False}],
                      "routesReason": None,
                      "endpoints": {"start": "CH_A", "end": "CH_B", "matchesRoutes": False, "ambiguous": False}}, review
    assert (row[3], evidence["composite"]["grade"]) == ("PROTO_PATH_UNMATCHED", "anomaly"), row[3]
    assert [m["methodId"] for m in evidence["methodResults"]][-1] == entry["id"], evidence["methodResults"]
    assert evidence["relationNotes"] == [] and "proto-0000000a" not in [r["ruleKey"] for r in evidence["rules"]]
    print("PASS (v3) 거래 행 도착 확정 뒤 가장 늦게 끝난 PROCESS: 경로 CH_A→CH_C 불일치 → 이상(PROTO_PATH_UNMATCHED), "
          "protocolReview 기록, 끝점은 기록만")

    # 같은 재시도 번호의 거래 실행 2개(대표 행 모호): 모든 실행의 interface_id가 같으면 그 값(3.1a), 하나라도 없음이면 None.
    observe_layer(conn, sid, "T", {"transaction_id": transaction, "status": "S", "response_code": "0000",
                                   "retry_count": "0", "interface_id": "IF_Q"})
    same = read_relation_inputs(conn, sid, uuid.UUID(evidence["observation"]["id"]))
    observe_layer(conn, sid, "T", {"transaction_id": transaction, "status": "S", "response_code": "0000",
                                   "retry_count": "0", "interface_id": " \\N "})
    mixed = read_relation_inputs(conn, sid, uuid.UUID(evidence["observation"]["id"]))
    conn.commit()
    assert (same.transaction_ambiguous, same.common_interface_id) == (True, "IF_Q"), same
    assert (mixed.transaction_ambiguous, mixed.transaction_executions, mixed.common_interface_id) == (True, 3, None), mixed
    print("PASS (v3) 대표 행 모호: 모든 실행 interface_id가 같으면 그 값, 없음 값이 섞이면 인터페이스 모름")

    other = f"TXU-{uuid.uuid4()}"
    tx_other = observe_layer(conn, sid, "T", {"transaction_id": other, "status": "S", "response_code": "0000",
                                              "retry_count": "0", "interface_id": "IF_NEW"})
    conn.execute("UPDATE data_observations SET persisted_at=clock_timestamp()-interval '1 minute' WHERE id=%s",
                 (tx_other.observation_id,))
    conn.commit()
    lone = judge_as_detector(conn, sid, "v3-proto-u", {"transaction_id": other, "process_id": "IF_N_PR001",
                                                       "depend_process_id": "NONE", "channel_id": "CH_A"})[5]
    new = method(lone, "hard:unregistered-interface")
    assert (new["anomalous"], new["code"], new["riskLevel"]) == (True, "PROTO_INTERFACE_UNREGISTERED", "warning"), new
    assert (lone["protocolReview"]["kind"], lone["protocolReview"]["routes"]) == (
        "interface_unregistered", [{"channels": ["CH_A"], "pathKey": "CH_A", "matched": False}]), lone["protocolReview"]
    assert "unregistered-interface" not in [r["ruleKey"] for r in lone["rules"]], lone["rules"]
    print("PASS (v3) 미등록 인터페이스 → 이상(PROTO_INTERFACE_UNREGISTERED, 위험도 = 내장 규칙 severity)")

    save_rule_set(conn, hard=hard_rules(), version=3, extra={"relationRules": [], "protocolRules": [
        {**entry, "paths": [{"channels": []}]}]})
    assert_fail_closed(conn, sid, "invalid_protocol_rule:hard:proto-0000000a", "v3-proto-bad")
    save_rule_set(conn)
    print("PASS (v3) 저장 검증을 거치지 않은 프로토콜 항목은 시도 실패(invalid_protocol_rule)")


def rule_set_v5_protocol(conn, sid):
    """protocol-rules.md 11~19절: 룰 세트 v5 새 형식 항목·처음 보는 인터페이스를 실제 DB 입력·실제 권한(detector)으로 판정한다.

    거래 행 process_count(numeric `::text`)·보조 끝말(protocolOptions)·review v2 저장·v5 시도 실패 코드를 본다.
    """
    unregistered = {"id": "hard:unregistered-interface", "enabled": True, "severity": "warning"}
    entry = {"id": "hard:proto-0000000c", "interfaceId": "IF_S", "severity": "critical", "enabled": True,
             "stages": [{"processId": "IF_S_PR001", "dependsOn": None, "adapterType": "DB.READER", "channelId": "CH_A"},
                        {"processId": "IF_S_PR002", "dependsOn": "IF_S_PR001", "adapterType": "DB.WRITER",
                         "channelId": "CH_B"}],
             "compositions": [["IF_S_PR001", "IF_S_PR002"]], "confirmedAnomalies": [], "source": {"kind": "draft"}}
    v5 = {"relationRules": [], "protocolRules": [entry], "trendRules": [],
          "protocolOptions": {"auxiliarySuffixes": ["_AUX"]}}
    save_rule_set(conn, hard=[*hard_rules(), unregistered], version=5, extra=v5)

    def settled_transaction(transaction, interface, count):
        row = observe_layer(conn, sid, "T", {"transaction_id": transaction, "status": "S", "response_code": "0000",
                                             "retry_count": "0", "interface_id": interface, "process_count": count})
        conn.execute("UPDATE data_observations SET persisted_at=clock_timestamp()-interval '1 minute' WHERE id=%s",
                     (row.observation_id,))
        conn.commit()
        return row

    transaction = f"TXS-{uuid.uuid4()}"
    tx_row = settled_transaction(transaction, "IF_S", "2.0")
    observe(conn, sid, f"v5-proto-first-{uuid.uuid4()}", {
        **RAW, "transaction_id": transaction, "process_id": "IF_S_PR001", "depend_process_id": "NONE",
        "adapter_type": "DB.READER", "channel_id": "CH_A"})
    # 보조 끝말(_AUX) 단계: 전체 3단계 ≠ PROCESS_COUNT 2라 비교에서 빠진다(기본 끝말이면 보통 단계라 행 수가 맞지 않음).
    observe(conn, sid, f"v5-proto-aux-{uuid.uuid4()}", {
        **RAW, "transaction_id": transaction, "process_id": "IF_S_PR003_AUX", "depend_process_id": "IF_S_PR002",
        "adapter_type": "HTTP", "channel_id": "CH_X"})
    # 판정 PROCESS(가장 늦게 끝남): 어댑터가 등록 정의와 다르다 → 정상 + 확인 필요(stage_changed).
    row = judge_as_detector(conn, sid, "v5-proto", {
        "transaction_id": transaction, "process_id": "IF_S_PR002", "depend_process_id": "IF_S_PR001",
        "adapter_type": "DB.UPDATER", "channel_id": "CH_B", "end_time_raw": "2026-01-01 00:00:09"})
    evidence = row[5]
    proto = method(evidence, entry["id"])
    key = "IF_S_PR001::DB.READER:CH_A|IF_S_PR002:IF_S_PR001:DB.UPDATER:CH_B"
    assert (proto["status"], proto["anomalous"], proto["code"], proto["methodVersion"]) == (
        "succeeded", False, None, "protocol-stages-v1"), proto
    assert proto["evidence"] == [{"interfaceMatched": True, "review": "stage_changed", "compositionKey": key,
                                  "steps": [f"process:{transaction}:IF_S_PR001", f"process:{transaction}:IF_S_PR002"],
                                  "auxiliarySteps": [f"process:{transaction}:IF_S_PR003_AUX"]}], proto
    review = evidence["protocolReview"]
    assert review == {
        "version": 2, "kind": "stage_changed", "level": "review", "interfaceId": "IF_S", "protocolRuleId": entry["id"],
        "ruleSetRevision": evidence["ruleSetRevision"], "transactionObservationId": str(tx_row.observation_id),
        "compositionKey": key,
        "stages": [{"processId": "IF_S_PR001", "dependsOn": None, "adapterType": "DB.READER", "channelId": "CH_A",
                    "status": "known"},
                   {"processId": "IF_S_PR002", "dependsOn": "IF_S_PR001", "adapterType": "DB.UPDATER",
                    "channelId": "CH_B", "status": "changed",
                    "registered": {"dependsOn": "IF_S_PR001", "adapterType": "DB.WRITER", "channelId": "CH_B"}}],
        "auxiliary": ["IF_S_PR003_AUX"], "processCount": 2, "stagesReason": None}, review
    # 프로토콜 방법은 정상이라 판정 근거가 되지 않는다(등급은 다른 방법 결과에 따름 — ML 모델 상태와 무관하게 본다).
    assert entry["id"] not in (evidence["composite"].get("basisMethods") or []), evidence["composite"]
    print("PASS (v5) 새 형식 항목: 단계 정의 변경 → 정상 + protocolReview v2(stage_changed), 보조 단계 제외, "
          "PROCESS_COUNT numeric '2.0' → 2")

    other = f"TXN-{uuid.uuid4()}"
    settled_transaction(other, "IF_NEW5", "1")
    lone = judge_as_detector(conn, sid, "v5-proto-u", {"transaction_id": other, "process_id": "IF_N_PR001",
                                                       "depend_process_id": "NONE", "adapter_type": "HTTP",
                                                       "channel_id": "CH_A"})
    new = method(lone[5], "hard:unregistered-interface")
    assert (new["status"], new["anomalous"], new["methodVersion"]) == (
        "succeeded", False, "unregistered-interface-v2"), new
    assert "hard:unregistered-interface" not in (lone[5]["composite"].get("basisMethods") or []), lone[5]["composite"]
    assert (lone[5]["protocolReview"]["version"], lone[5]["protocolReview"]["kind"],
            lone[5]["protocolReview"]["protocolRuleId"], lone[5]["protocolReview"]["compositionKey"],
            lone[5]["protocolReview"]["processCount"]) == (
        2, "interface_new", None, "IF_N_PR001::HTTP:CH_A", 1), lone[5]["protocolReview"]
    print("PASS (v5) 처음 보는 인터페이스 → 정상 + protocolReview v2(interface_new), methodVersion unregistered-interface-v2")

    save_rule_set(conn, hard=[*hard_rules(), unregistered], version=5, extra={
        **v5, "protocolRules": [{**entry, "enabled": False, "compositions": [["IF_S_PR009"]]}]})
    assert_fail_closed(conn, sid, "invalid_protocol_rule:hard:proto-0000000c", "v5-proto-bad")
    save_rule_set(conn, hard=hard_rules(), version=5, extra={**v5, "protocolOptions": {"auxiliarySuffixes": ["_A", "_A"]}})
    assert_fail_closed(conn, sid, "invalid_rule_set_snapshot:protocolOptions", "v5-proto-options")
    save_rule_set(conn, hard=hard_rules(), version=4, extra=v5)
    assert_fail_closed(conn, sid, "protocol_stages_require_v5", "v5-proto-v4-row")
    save_rule_set(conn)
    print("PASS (v5) 꺼진 새 형식 항목도 판독(invalid_protocol_rule), protocolOptions 판독 실패, "
          "v4 행의 새 형식 → protocol_stages_require_v5")


def judge_row_matches_v04(conn, sid, model_config):
    """비교 평가 종합 경로(pin_fixed_state → load_models → plan_relations → judge_row)가 같은 입력에서 v04 시도가
    저장한 판정과 같다: methodResults(elapsedMs 제외)·categoryResults·composite(firstAnomalyElapsedMs 제외)·relationNotes.
    하드 6종(내장 4 + transaction-failed·unregistered-interface)·소프트·모델·hard:rel-*·hard:proto-*와 보류 기록을 함께 본다."""
    tx_failed = {"id": "hard:transaction-failed", "enabled": True,
                 "severity": {"byCode": {"E901": "critical"}, "default": "warning"}}
    unregistered = {"id": "hard:unregistered-interface", "enabled": True, "severity": "warning"}
    precedes = {"id": "hard:rel-0000000d", "kind": "precedes", "scope": {"adapterType": "HTTP"},
                "from": {"processId": "IF_J_PR001"}, "to": {"processId": "IF_J_PR002"}, "match": None,
                "severity": "critical", "enabled": True}
    entry = {"id": "hard:proto-0000000d", "interfaceId": "IF_J", "severity": "critical", "enabled": True,
             "paths": [{"channels": ["CH_A", "CH_B"]}]}
    save_rule_set(conn, hard=[*hard_rules(), tx_failed, unregistered], soft=[ELAPSED_SOFT], version=3,
                  extra={"relationRules": [precedes], "protocolRules": [entry]})
    save_models(conn, [active(model_config)])
    save_policy(conn, policy(deadline=LONG_DEADLINE))

    def without(item, key):
        return {name: value for name, value in item.items() if name != key}

    def compare(raw, key):
        seen, payload = v04_job(conn, sid, key, raw)
        stored = judged(conn, payload)[5]
        view = conn.execute("""SELECT rule_set_revision,rule_set_content_hash,detection_policy_revision,detection_policy,
            active_models,active_model_set_revision FROM ops_operational_state""").fetchone()
        values = conn.execute("SELECT allowed_values FROM data_observations WHERE id=%s",
                              (seen.observation_id,)).fetchone()[0]
        state = operational_state.pin_fixed_state(conn, view[0], view[1], view[2], view[3], view[4],
                                                  active_model_set_revision=view[5])
        assert state == operational_state.pin_operational_state(conn), "고정 값 판독 = 운영 뷰 판독"
        models = attempt_v04.load_models(conn, state, sid)
        inputs = read_relation_inputs(conn, sid, seen.observation_id) if needs_relation_inputs(state, values) else None
        conn.commit()
        plan = plan_relations(state, inputs, values)
        decided = attempt_v04.judge_row(state, models, values, ROOT, plan, started_at=time.monotonic()).decided
        # 기여도(attribution)는 v04 시도만 계산한다(비교 평가 경로는 계산하지 않음, detection-decision.md 6.1).
        assert [without(item, "elapsedMs") for item in decided["methodResults"]] == \
            [without(without(item, "elapsedMs"), "attribution") for item in stored["methodResults"]], \
            (decided["methodResults"], stored["methodResults"])
        assert decided["categoryResults"] == stored["categoryResults"], (decided["categoryResults"], stored["categoryResults"])
        assert without(decided["composite"], "firstAnomalyElapsedMs") == without(stored["composite"], "firstAnomalyElapsedMs")
        assert (decided["composite"]["firstAnomalyElapsedMs"] is None) == (stored["composite"]["firstAnomalyElapsedMs"] is None)
        assert plan.evidence_fields().get("relationNotes", []) == stored.get("relationNotes", []), stored.get("relationNotes")
        return stored

    transaction = f"TXJ-{uuid.uuid4()}"
    base = {"transaction_id": transaction, "process_id": "IF_J_PR002", "depend_process_id": "IF_J_PR001",
            "adapter_type": "HTTP", "channel_id": "CH_C"}
    held = compare(base, "judge-row-held")
    notes = {(note["ruleId"], note["result"], note["reason"]) for note in held["relationNotes"]}
    assert ("hard:transaction-failed", "held", "transaction_pending") in notes, notes
    assert any(result == "deferred_to_transaction" for _, result, _ in notes), notes
    print("PASS judge_row = v04 저장 판정(거래 행 전: transaction_pending·deferred_to_transaction 보류 기록 같음)")

    observe(conn, sid, f"judge-row-pred-{uuid.uuid4()}", {**RAW, **base, "process_id": "IF_J_PR001",
                                                          "depend_process_id": "NONE", "channel_id": "CH_A"})
    tx_row = observe_layer(conn, sid, "T", {"transaction_id": transaction, "status": "F", "response_code": "E901",
                                            "retry_count": "0", "interface_id": "IF_J", "start_channel_id": "CH_A",
                                            "end_channel_id": "CH_B"})
    other = f"TXJ-{uuid.uuid4()}"
    tx_other = observe_layer(conn, sid, "T", {"transaction_id": other, "status": "S", "response_code": "0000",
                                              "retry_count": "0", "interface_id": "IF_J_NEW"})
    conn.execute("UPDATE data_observations SET persisted_at=clock_timestamp()-interval '1 minute' WHERE id = ANY(%s)",
                 ([tx_row.observation_id, tx_other.observation_id],))
    conn.commit()
    full = compare({**base, "retry_count": "1", "end_time_raw": "2026-01-01 00:00:09"}, "judge-row-full")
    lone = compare({"transaction_id": other, "process_id": "IF_K_PR001", "depend_process_id": "NONE",
                    "channel_id": "CH_A"}, "judge-row-unregistered")
    seen_ids = {item["methodId"] for evidence in (full, lone) for item in evidence["methodResults"]}
    expected = {*(rule["id"] for rule in V2_HARD_RULES), tx_failed["id"], unregistered["id"], precedes["id"], entry["id"],
                ELAPSED_SOFT["id"], "ml:iforest"}
    assert expected <= seen_ids, expected - seen_ids
    assert full["composite"]["grade"] == "anomaly", full["composite"]
    save_rule_set(conn)
    save_models(conn, [])
    save_policy(conn, policy())
    print("PASS judge_row = v04 저장 판정(하드 6종·소프트·모델·hard:rel-*·hard:proto-*, pin_fixed_state = 운영 뷰 판독)")


def main():
    dsn = os.environ.get("PIPELINE_TEST_DATABASE_URL")
    parsed = urlsplit(dsn or "")
    if parsed.hostname not in ("localhost", "127.0.0.1") or not parsed.path.startswith("/qa_"):
        raise SystemExit("localhost qa_ 시험 DB만 허용한다")
    os.environ["DATABASE_URL"] = dsn
    global ROOT
    with tempfile.TemporaryDirectory(prefix="powercode-detection-") as directory, psycopg.connect(dsn) as conn:
        ROOT = Path(directory)
        conn.execute("INSERT INTO ops_system_state(id,revision,detector_state,changed_at) VALUES (1,0,'{}',clock_timestamp())")
        sid = source(conn, "판정 구조 시험")
        model_config, feature_set = trained_model(conn, sid)
        assert read_hard_rule_snapshot(conn.execute("SELECT snapshot->'hardRules' FROM ops_rule_set_revisions WHERE revision=1").fetchone()[0]).enabled_ids == \
            tuple(rule["id"] for rule in V2_HARD_RULES)
        conn.commit()
        pinning_and_fail_closed(conn, sid)
        evidence_and_columns(conn, sid, model_config, feature_set)
        source_latency(conn, sid)
        judgment_store(conn, sid)
        success_store_pipeline(conn, sid)
        ml_attribution(conn, sid, model_config)
        interim_records(conn, sid, model_config)
        lease_loss(conn, sid)
        legacy_paths(conn, sid)
        runtime_roles(conn, sid)
        rule_set_v3_transaction(conn, sid)
        rule_set_v3_relations(conn, sid)
        rule_set_v3_protocol(conn, sid)
        rule_set_v5_protocol(conn, sid)
        judge_row_matches_v04(conn, sid, model_config)
    print("PASS integration_detection_decision")


if __name__ == "__main__":
    main()
