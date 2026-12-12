"""시계열 판정 작업(detector.trend_runner, contracts/trend-decision.md)을 실제 DB(034·035·역할 스크립트 적용)로 확인한다.

1. 메모리의 작은 합성 이력(키 2개 × 860분 — 원천 시각 앞 70%인 약 600분이 학습 몫)으로 실제 `trend_model.train_trend_iforest`
   산출물 2개를 만든다(최소 tick 수와 판정선 분위수 하한만 시험 안에서 바꿈 — 보정 tick이 약 240개라 분위수가 0.99로 내려가면
   정상 키도 판정선을 넘을 수 있다). 버전 행·산출물 행·활성 집합 리비전(활성화 시각 = 40분 전)을 넣는다
2. 최근 45분 PROCESS 관측(키 A 정상 + 늦게 저장된 행 1개, 키 B 정상 뒤 마지막 8분 몰림)을 넣는다
3. Detector 역할(SET ROLE powercode_detector)로 회차를 돌려 판정 행·구간 행·evidence를 확인한다. 재처리(ON CONFLICT 0행)면 구간이
   그대로인지, 다른 연결이 잠금(81744, 0)을 쥐면 회차를 건너뛰는지, 활성 집합에서 빼면 판정 없이 구간만 닫는지 본다

실행: TREND_TEST_ADMIN_URL=postgresql://postgres@127.0.0.1:<port>/postgres python server/worker/tests/integration_trend_decision.py
- 새 DB qa_trend_decision을 만들고(이미 있으면 실패, DROP 없음) prepare-runtime-db.py의 `migration_names()` 순서(034·035 포함)로
  migration과 scripts/database-roles.sql을 적용한다. 준비 데이터는 소유자로 넣고 회차는 powercode_detector 역할로 돌린다(권한 확인)
- 고객 입력 없음. localhost만 허용한다
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import random
import shutil
import sys
import tempfile
import time
from unittest.mock import patch
from urllib.parse import urlsplit, urlunsplit
import uuid

import psycopg
from psycopg import sql

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import trend_aggregation as ta
import trend_model
from detector import trend_runner as tr
from detector.operational_state import rule_set_content_hash
from detector.trend_store import TrendStore
import trend_rules as trr
from trainer import trend_rule_reference as trend_reference

INFRA = Path(__file__).resolve().parents[2] / "infra"
DATABASE = "qa_trend_decision"
KEYS = [("FILE", "TA1"), ("DB", "TB2")]
TRAIN_MINUTES = 860
LIVE_MINUTES = 45
HISTORY_MINUTES = 40
BURST_MINUTES = 8


def _rows(start, minutes, rng, *, burst_from=None):
    """분마다 키별 2~4건(처리시간 0.8~1.2초). burst_from 이후 분의 두 번째 키는 몰림(40건, 처리시간 20~30초, 실패 절반)."""
    rows = []
    for minute in range(minutes):
        for index, (adapter, process) in enumerate(KEYS):
            count = 2 + (minute + index) % 3
            burst = burst_from is not None and index == 1 and minute >= burst_from
            if burst:
                count = 40
            for _ in range(count):
                begun = start + timedelta(minutes=minute, seconds=rng.randint(0, 55))
                finished = begun + timedelta(milliseconds=rng.randint(20000, 30000) if burst else rng.randint(800, 1200))
                failed = rng.random() < (0.5 if burst else 0.02)
                rows.append({"adapter_type": adapter, "process_id": process, "status": "F" if failed else "S",
                             "start_time_raw": begun.isoformat(timespec="milliseconds"),
                             "end_time_raw": finished.isoformat(timespec="milliseconds"),
                             "persisted_at": finished + timedelta(seconds=5)})
    return rows


def train(source_id, directory):
    rng = random.Random(35)
    start = datetime(2026, 11, 1, tzinfo=timezone.utc)
    aggregation = ta.aggregate_rows(_rows(start, TRAIN_MINUTES, rng), source_id=str(source_id), apply_lateness=False)
    coverage = ta.training_coverage(aggregation)
    with patch.object(trend_model, "MIN_FIT_TICKS", 300), patch.object(trend_model, "MIN_CALIBRATION_TICKS", 50), \
            patch.object(trend_model, "THRESHOLD_QUANTILE_MIN", trend_model.THRESHOLD_QUANTILE_MAX):
        return trend_model.train_trend_iforest(aggregation, coverage, str(directory), lookback_minutes=15, parameters={},
                                               source_id=str(source_id))


def seed_model(conn, root, now):
    source_id = uuid.uuid4()
    conn.execute("""INSERT INTO ops_sources(id,dataset_key,display_name,ingestion_method,schema_version,clock_basis,field_catalog,created_at)
                    VALUES (%s,%s,'Trend decision fixture','synthetic-test','v1','{}'::jsonb,'{}'::jsonb,clock_timestamp())""",
                 (source_id, f"trend-decision-{source_id}"))
    folder = Path(f"trend-decision/{uuid.uuid4().hex}")
    output = root / folder
    result = train(source_id, output)
    ids = {}
    for kind, name, loader in (("fit", "fit.json", "json"), ("model", "model.joblib", "trusted-joblib")):
        data = (output / name).read_bytes()
        ids[kind] = uuid.uuid4()
        conn.execute("""INSERT INTO ml_artifacts(id,kind,relative_path,content_hash,byte_size,fit_artifact_id,format_version,
                               runtime_version,metadata,created_at)
                        VALUES (%s,%s,%s,%s,%s,%s,'trend-iforest-v1',%s,%s::jsonb,clock_timestamp())""",
                     (ids[kind], kind, str(folder / name).replace("\\", "/"), hashlib.sha256(data).hexdigest(), len(data),
                      ids.get("fit") if kind == "model" else None, result["runtimeVersion"], json.dumps({"loader": loader})))
    version = uuid.uuid4()
    spec = {"schemaVersion": 3, "featureSetId": None, "methods": [{"methodId": "ml:trend-iforest", "featureSetId": None}]}
    conn.execute("""INSERT INTO ml_config_versions(id,source_id,configuration_spec,explanation_spec,content_hash,created_by_actor_id,created_at)
                    VALUES (%s,%s,%s::jsonb,'{}'::jsonb,%s,'integration',clock_timestamp())""",
                 (version, source_id, json.dumps(spec), hashlib.sha256(json.dumps(spec).encode()).hexdigest()))
    settings = {"frame": "trend", "windowSpec": {"aggregationKey": "source_adapter_process", "binMinutes": 1,
                                                 "allowedLatenessSec": 120, "featureRecipe": "trend-features-v1",
                                                 "lookbackMinutes": 15}}
    conn.execute("""INSERT INTO ml_config_models(config_version_id,model_key,feature_set_id,model_artifact_id,fit_artifact_id,
                           adapter_spec,training_settings,threshold_spec)
                    VALUES (%s,'trend-iforest',NULL,%s,%s,%s::jsonb,%s::jsonb,%s::jsonb)""",
                 (version, ids["model"], ids["fit"], json.dumps({"name": "sklearn-iforest-trend", "formatVersion": "trend-iforest-v1"}),
                  json.dumps(settings), json.dumps(result["thresholdSpec"])))
    activated = now - timedelta(minutes=HISTORY_MINUTES, seconds=-10)
    snapshot = {"models": [{"configVersionId": str(version), "modelKey": "trend-iforest", "frame": "trend",
                            "displayName": "trend", "activatedAtRevision": 1}]}
    conn.execute("""INSERT INTO ops_active_model_set_revisions(revision,snapshot,changes,changed_by_actor_id,changed_at)
                    VALUES (1,%s::jsonb,'[]','integration',%s)""", (json.dumps(snapshot), activated))
    conn.commit()
    return source_id, version, result["thresholdSpec"], activated


def seed_observations(conn, source_id, now):
    start = now.replace(second=0, microsecond=0) - timedelta(minutes=LIVE_MINUTES)
    rows = _rows(start, LIVE_MINUTES - 1, random.Random(36), burst_from=LIVE_MINUTES - 1 - BURST_MINUTES)
    # 키 A 20분 전 칸의 행을 그 칸 닫힘(+3분) 뒤인 15분 전에 저장 = 지연 도착
    late_start = start + timedelta(minutes=LIVE_MINUTES - 20, seconds=10)
    rows.append({"adapter_type": KEYS[0][0], "process_id": KEYS[0][1], "status": "S",
                 "start_time_raw": late_start.isoformat(timespec="milliseconds"),
                 "end_time_raw": (late_start + timedelta(seconds=1)).isoformat(timespec="milliseconds"),
                 "persisted_at": late_start + timedelta(minutes=5)})
    rows = [item for item in rows if item["persisted_at"] <= now]
    executions, observations, processes = [], [], []
    for index, item in enumerate(rows):
        execution, observation = uuid.uuid4(), uuid.uuid4()
        executions.append((execution, source_id, f"trend-live-{index}"))
        observations.append((observation, source_id, execution, f"trend-live-{index}", item["persisted_at"]))
        processes.append((observation, item["process_id"], item["adapter_type"], item["status"], item["start_time_raw"],
                          item["end_time_raw"]))
    # 리비전 2(키 A, 창 안 칸): 5초 뒤 저장 2건, 리비전 1과 같은 저장 시각 2건(읽는 순서 — 낮은 리비전 먼저), 칸 닫힘 뒤 저장(무시·지연) 1건.
    # 칸을 옮기는 리비전은 넣지 않는다(닫힌 칸 불변 규칙과 공용 일괄 집계가 다른 경우 — 14절, 단위 시험이 따로 고정).
    window_from, window_until = start + timedelta(minutes=10), start + timedelta(minutes=30)
    picked = [index for index, item in enumerate(rows)
              if item["adapter_type"] == KEYS[0][0] and window_from <= item["persisted_at"] <= window_until][:5]
    revisions = 0
    for shape, index in zip(("later", "later", "same", "same", "late"), picked):
        item = rows[index]
        begun, finished = datetime.fromisoformat(item["start_time_raw"]), datetime.fromisoformat(item["end_time_raw"])
        if shape == "late":
            persisted, finished_new = ta.bin_closes_at(ta.bin_of(finished)) + timedelta(seconds=30), finished
        else:
            finished_new = finished + timedelta(seconds=2)
            persisted = item["persisted_at"] + (timedelta(seconds=5) if shape == "later" else timedelta(0))
        # 칸을 옮기는 리비전은 넣지 않는다(위 주석): 처리시간을 바꾸는 리비전(later·same)도 완료 칸이 그대로여야 한다.
        # late는 처리시간이 같아 늘 같은 칸. 키 A는 START 0~55초 + 처리시간 0.8~1.2초라 +2초가 분을 넘지 않는다
        assert shape == "late" or ta.bin_of(finished_new) == ta.bin_of(finished), (shape, finished, finished_new)
        observation = uuid.uuid4()
        observations.append((observation, source_id, executions[index][0], f"trend-live-{index}-r2", persisted, 2))
        # 상태는 그대로(실패율을 바꾸면 키 A도 이상이 된다), 처리시간만 바꾼다
        processes.append((observation, item["process_id"], item["adapter_type"], item["status"], item["start_time_raw"],
                          finished_new.isoformat(timespec="milliseconds")))
        revisions += 1
    assert revisions == 5, revisions
    observations = [entry if len(entry) == 6 else (*entry, 1) for entry in observations]
    with conn.cursor() as cur:
        cur.executemany("""INSERT INTO data_executions(id,source_id,layer,execution_key,key_parts,key_contract_version,first_observed_at)
                           VALUES (%s,%s,'P',%s,'{}'::jsonb,'test-v1',clock_timestamp())""", executions)
        cur.executemany("""INSERT INTO data_observations(id,source_id,layer,execution_id,revision_no,dedup_key,content_hash,
                                  persisted_at,clock_status,parsed_times,allowed_values,quality_flags,missing_fields)
                           VALUES (%s,%s,'P',%s,%s,%s,'h',%s,'unknown','{}'::jsonb,'{}'::jsonb,'{}'::jsonb,'[]'::jsonb)""",
                        [(o, src, ex, rev, key, at) for o, src, ex, key, at, rev in observations])
        cur.executemany("""INSERT INTO data_processes(observation_id,process_id,adapter_type,status,start_time_raw,end_time_raw)
                           VALUES (%s,%s,%s,%s,%s,%s)""", processes)
    conn.commit()
    return len(observations), revisions


def rule_section(admin, conn, dsn, root, source_id, now):
    """창 변화 규칙(039, rule-set.md v4, trend-decision.md v2)을 실제 DB로: 기준값 행(Trainer 역할) → v4 룰 세트 → Detector 역할 회차.
    ML 모델이 빠진 뒤에도 규칙은 돈다. 같은 키·tick에 ML 행과 규칙 행이 함께 있고(유일 키 = 키·tick·방법 가족), 규칙을 끄면 규칙 구간만 닫힌다."""
    rng = random.Random(35)
    start = datetime(2026, 11, 1, tzinfo=timezone.utc)
    aggregation = ta.aggregate_rows(_rows(start, TRAIN_MINUTES, rng), source_id=str(source_id), apply_lateness=False)
    coverage = ta.training_coverage(aggregation)
    snapshot_id, job_id, reference_id = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    with patch.object(trend_reference, "MIN_TUNING_TICKS", 100):
        document, extra = trend_reference.build_reference(aggregation, coverage, lookback_minutes=15, budget_per_day=48,
                                                          source_id=str(source_id), snapshot_id=str(snapshot_id))
    print(f"rule reference recommendation {json.dumps(extra['recommendation'])[:400]}", flush=True)
    admin.execute("""INSERT INTO data_snapshots(id,source_id,status,observation_cutoff_at,selection_spec,split_spec,schema_version,
                            created_by_actor_id,created_at,ready_at)
                     VALUES (%s,%s,'ready',clock_timestamp(),'{}','{}','process-v1','integration',clock_timestamp(),clock_timestamp())""",
                  (snapshot_id, source_id))
    admin.execute("""INSERT INTO run_jobs(id,kind,status,requested_by_actor_id,requester_role,idempotency_key,request_hash,input_snapshot_id,
                            input_spec,max_attempts,attempt_count,next_run_at,created_at,contract_version,queue,producer_kind,producer_key)
                     VALUES (%s,'trend_rule_reference','queued','integration','admin',%s,%s,%s,'{}'::jsonb,3,0,clock_timestamp(),
                             clock_timestamp(),'v03','training','user','integration')""",
                  (job_id, str(job_id), hashlib.sha256(str(job_id).encode()).hexdigest(), snapshot_id))
    admin.commit()
    with psycopg.connect(dsn) as trainer:
        trainer.execute("SET ROLE powercode_trainer")
        trainer.execute("""INSERT INTO ops_trend_rule_references(id,source_id,job_id,snapshot_id,lookback_minutes,format_version,document,
                                  document_sha256) VALUES (%s,%s,%s,%s,15,%s,%s::jsonb,%s)""",
                        (reference_id, source_id, job_id, snapshot_id, trr.FORMAT_VERSION, json.dumps(document), trr.document_sha256(document)))
        trainer.commit()
    current = admin.execute("SELECT revision, snapshot FROM ops_rule_set_revisions ORDER BY revision DESC LIMIT 1").fetchone()
    admin.commit()

    def save_rules(revision, enabled, saved_at):
        rule = {"id": "soft:trend_robust_z-0000a0b1", "kind": "robust_z", "name": "창 변화 통합", "threshold": 8.0, "severity": "warning",
                "enabled": enabled, "referenceId": str(reference_id), "createdAtRevision": current[0] + 1, "updatedAtRevision": revision}
        snapshot = {**current[1], "relationRules": current[1].get("relationRules", []), "protocolRules": current[1].get("protocolRules", []),
                    "trendRules": [rule]}
        admin.execute("""INSERT INTO ops_rule_set_revisions(revision,content_hash,content_hash_version,snapshot,changes,summary,saved_by_actor_id,saved_at)
                         VALUES (%s,%s,4,%s::jsonb,'[]','{}','integration',%s)""",
                      (revision, rule_set_content_hash(snapshot, 4), json.dumps(snapshot), saved_at))
        admin.commit()
        return rule["id"]

    rule_id = save_rules(current[0] + 1, True, now - timedelta(minutes=30))
    ml_rows = admin.execute("SELECT count(*) FROM run_trend_decisions WHERE method_family = 'ml'").fetchone()[0]
    admin.commit()
    runner = tr.TrendRunner(conn, root)
    # report.ticks는 ML 단계 tick만 센다. 규칙 단계는 회차마다 최대 15 tick이라 규칙 tick이 0이 될 때까지 돈다.
    reports = []
    for _ in range(8):
        report = runner.run_round()
        reports.append(report)
        print(json.dumps(report.line()), flush=True)
        assert report.status in ("completed", "idle"), report.line()
        if not any(item.get("ticks") for item in report.rules):
            break
    assert any(item.rules for item in reports), [item.line() for item in reports]
    rows = admin.execute(
        """SELECT adapter_type, tick_at, status, anomalous, score, threshold, code, model_version_id, active_model_set_revision,
                  rule_set_revision, reference_id, method_family, evidence, episode_id
             FROM run_trend_decisions WHERE source_id = %s AND method_id = %s ORDER BY tick_at, adapter_type""",
        (source_id, rule_id)).fetchall()
    admin.commit()
    assert rows, "rule decisions"
    assert {(row[7], row[8], row[9], row[10], row[11]) for row in rows} == {(None, None, current[0] + 1, reference_id, rule_id)}
    scored = [row for row in rows if row[2] == "succeeded"]
    # evidence 숫자는 소수 넷째 자리로 반올림해 싣는다(trend-decision.md 7절), 표의 score는 계산값 그대로.
    assert scored and all(row[5] == 8.0 and ta.round_evidence(row[4]) == row[12]["rule"]["maxAbsZ"] and (row[4] >= 8.0) == row[3]
                          for row in scored), [(row[4], row[5], row[12]["rule"]) for row in scored if ta.round_evidence(row[4]) != row[12]["rule"]["maxAbsZ"]][:3]
    assert all(bool(row[12]["rule"]["exceeded"]) == row[3] for row in scored)
    assert all(row[12]["rule"] is None for row in rows if row[2] != "succeeded")
    anomalies = [row for row in scored if row[3]]
    print(f"rule ticks {len({row[1] for row in rows})}, scored {len(scored)}, anomalies "
          f"{[(row[0], row[1].isoformat(), row[12]['rule']['exceeded'][:2]) for row in anomalies]}", flush=True)
    assert "DB" in {row[0] for row in anomalies}, "burst key alerts under the rule"
    assert all(row[6] == trr.rule_code(rule_id) and row[13] is not None for row in anomalies)
    assert admin.execute("SELECT count(*) FROM run_trend_decisions WHERE method_family = 'ml'").fetchone()[0] == ml_rows, "ML rows untouched"
    overlap = admin.execute(
        """SELECT count(*) FROM run_trend_decisions r JOIN run_trend_decisions m
              ON m.source_id = r.source_id AND m.adapter_type = r.adapter_type AND m.process_id = r.process_id AND m.tick_at = r.tick_at
             AND m.method_family = 'ml' WHERE r.method_id = %s""", (rule_id,)).fetchone()[0]
    episodes = admin.execute("""SELECT adapter_type, status, severity, rule_set_revision, reference_id, model_version_id, method_family
                                  FROM run_trend_episodes WHERE method_id = %s""", (rule_id,)).fetchall()
    admin.commit()
    assert overlap > 0, "ML row and rule row at the same key and tick"
    assert episodes and {row[0] for row in episodes} >= {"DB"} and all(
        (row[2], row[3], row[4], row[5], row[6]) == ("warning", current[0] + 1, reference_id, None, rule_id) for row in episodes), episodes
    # 재처리 0행·잠금 건너뜀은 ML 경로와 같은 함수(write_tick·try_lock) — 위에서 봤다. 규칙을 끄면 규칙 구간만 닫힌다.
    save_rules(current[0] + 2, False, now)
    report = runner.run_round()
    print(json.dumps({**report.line(), "note": "rule disabled"}), flush=True)
    still_open = admin.execute("SELECT count(*) FROM run_trend_episodes WHERE method_id = %s AND status = 'open'", (rule_id,)).fetchone()[0]
    admin.commit()
    assert still_open == 0
    return len(rows), len(anomalies), overlap


def migration_files() -> list[str]:
    """prepare-runtime-db.py의 적용 순서(읽기만, DB 접속 없음). 034·035가 있어야 한다."""
    spec = importlib.util.spec_from_file_location("prepare_runtime_db", INFRA / "tests" / "prepare-runtime-db.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    files = module.migration_names()
    assert "034_trend_model_feature_set_optional.sql" in files and "035_trend_decisions.sql" in files, files[-3:]
    return files


def prepare(admin_url: str) -> str:
    parsed = urlsplit(admin_url)
    if parsed.hostname not in ("localhost", "127.0.0.1") or parsed.path != "/postgres":
        raise SystemExit("only a local postgres admin URL is permitted")
    with psycopg.connect(admin_url, autocommit=True) as admin:
        admin.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(DATABASE)))
    url = urlunsplit(parsed._replace(path="/" + DATABASE))
    with psycopg.connect(url, autocommit=True) as conn:
        for name in migration_files():
            conn.execute((INFRA / "migrations" / name).read_text(encoding="utf-8"))
        conn.execute((INFRA / "scripts" / "database-roles.sql").read_text(encoding="utf-8"))
    return url


def rounds(runner, limit=6):
    reports = []
    for _ in range(limit):
        report = runner.run_round()
        reports.append(report)
        print(json.dumps(report.line()), flush=True)
        assert report.status in ("completed", "idle"), report.line()
        if report.ticks == 0:
            break
    return reports


def main():
    admin_url = os.environ.get("TREND_TEST_ADMIN_URL")
    if not admin_url:
        raise SystemExit("TREND_TEST_ADMIN_URL이 필요하다")
    dsn = prepare(admin_url)
    root = Path(tempfile.mkdtemp(prefix="powercode-trend-decision-")).resolve()
    try:
        with psycopg.connect(dsn) as admin, psycopg.connect(dsn) as conn, psycopg.connect(dsn) as other:
            now = admin.execute("SELECT clock_timestamp()").fetchone()[0]
            admin.commit()
            source_id, version, threshold, activated = seed_model(admin, root, now)
            count, revisions = seed_observations(admin, source_id, now)
            print(f"seeded {count} PROCESS observations ({revisions} revision 2), threshold {threshold['value']}", flush=True)
            conn.execute("SET ROLE powercode_detector")
            conn.commit()
            runner = tr.TrendRunner(conn, root)

            reports = rounds(runner)
            made = sum(item.ticks for item in reports)
            # 읽은 행 = 넣은 행(리비전 2 포함, 겹침 다시 읽기는 한 번만 셈)
            assert sum(item.rows_read for item in reports) == count, (sum(item.rows_read for item in reports), count)
            first_tick = ta.bin_start(-(-int(activated.timestamp()) // 60))
            decisions = admin.execute(
                """SELECT adapter_type, tick_at, status, cause, anomalous, score, threshold, episode_id, method_id, frame,
                          active_model_set_revision, model_version_id, evidence, octet_length(evidence::text), code, lookback_minutes
                     FROM run_trend_decisions WHERE source_id=%s ORDER BY tick_at, adapter_type""", (source_id,)).fetchall()
            admin.commit()
            ticks = sorted({row[1] for row in decisions})
            assert len(decisions) == 2 * len(ticks) == 2 * made, (len(decisions), len(ticks), made)
            assert ticks[0] == first_tick and all(b - a == timedelta(minutes=1) for a, b in zip(ticks, ticks[1:])), ticks[:3]
            last_closed = ta.bin_start(int((now.timestamp() - 120) // 60))
            assert ticks[-1] >= last_closed, (ticks[-1], last_closed)
            assert {(row[8], row[9], row[10], row[11], row[15]) for row in decisions} == {("ml:trend-iforest", "trend", 1, version, 15)}
            window = [row for row in decisions if row[3] == "insufficient_history"]
            assert window and {row[12]["notReady"]["detail"] for row in window} == {"window"}
            assert all(row[1] - timedelta(minutes=15) < activated for row in window)
            scored = [row for row in decisions if row[2] == "succeeded"]
            assert scored and all(row[1] - timedelta(minutes=15) >= activated for row in scored)
            assert all(row[6] == float(threshold["value"]) and (row[5] >= row[6]) == row[4] for row in scored)
            anomalies = [row for row in scored if row[4]]
            for name in ("FILE", "DB"):
                values = [round(row[5], 4) for row in scored if row[0] == name]
                print(f"{name} scores min {min(values)} max {max(values)} last {values[-6:]}", flush=True)
            print(f"ticks {len(ticks)}, scored {len(scored)}, anomalies {[(row[0], row[1].isoformat()) for row in anomalies]}", flush=True)
            assert anomalies and {row[0] for row in anomalies} == {"DB"}, "burst key only"
            assert all(row[14] == "ML_TREND_IFOREST" and row[7] is not None for row in anomalies)
            assert max(row[13] for row in decisions) <= 16384
            late = [row[12]["summary"]["lateRows"] for row in decisions if row[0] == "FILE" and row[12]["summary"]]
            assert max(late) >= 1, late  # 정확한 값은 아래 창 전체 재계산 대조가 본다
            sample = scored[-1][12]
            assert set(sample) == {"schemaVersion", "window", "summary", "bins", "lastBin", "notReady", "features"}
            assert len(sample["bins"]["arrivals"]) == 15 and sample["window"]["watermarkAt"].endswith("Z")
            episodes = admin.execute(
                """SELECT id, adapter_type, status, anomalous_ticks, first_tick_at, last_anomalous_tick_at, max_score, opened_at
                     FROM run_trend_episodes WHERE source_id=%s ORDER BY id""", (source_id,)).fetchall()
            admin.commit()
            assert {row[1] for row in episodes} == {"DB"} and episodes[-1][2] == "open", episodes
            assert sum(row[3] for row in episodes) == len(anomalies)
            assert {row[7] for row in anomalies} == {row[0] for row in episodes}
            assert abs(max(row[6] for row in episodes) - max(row[5] for row in anomalies)) < 1e-9

            # 재처리: 마지막 tick을 같은 결과로 다시 쓰면 0행, 구간 그대로
            before = admin.execute("SELECT row_to_json(e)::text FROM run_trend_episodes e WHERE source_id=%s ORDER BY id",
                                   (source_id,)).fetchall()
            admin.commit()
            store = TrendStore(conn)
            state = tr.pin_operational_state(conn)
            conn.commit()
            model = tr.resolve_model(store, root, state.trend_models[0], 1, tr.method_for_key("trend-iforest"), False)
            conn.commit()
            tick = ta.bin_of(ticks[-1])
            window = runner.state.window
            assert window.finalized_through == tick - 1
            outcomes = tr.judge_tick(model, window, tick)
            assert store.try_lock()
            assert tr.write_tick(store, model, tick, outcomes) == 0
            conn.commit()
            after = admin.execute("SELECT row_to_json(e)::text FROM run_trend_episodes e WHERE source_id=%s ORDER BY id",
                                  (source_id,)).fetchall()
            admin.commit()
            assert before == after
            stored = {row[0]: row for row in decisions if row[1] == ticks[-1]}
            for item in outcomes:
                row = stored[item.key[1]]
                assert (item.status, item.anomalous, item.evidence["summary"]) == (row[2], row[4], row[12]["summary"])
            # 창 전체를 한 번에 다시 계산한 값(공용 aggregate_rows, watermarkAt 이하 저장 행)과 저장된 evidence가 같다
            checked_windows = 0
            for when in ticks:  # 모든 tick(리비전 2가 든 창 포함)
                tick = ta.bin_of(when)
                watermark = ta.bin_closes_at(tick - 1)
                raw = admin.execute(
                    """SELECT p.adapter_type, p.process_id, p.start_time_raw, p.end_time_raw, p.status, o.persisted_at,
                              o.execution_id, o.revision_no
                         FROM data_observations o JOIN data_processes p ON p.observation_id = o.id
                        WHERE o.source_id = %s AND o.layer = 'P' AND o.persisted_at <= %s""", (source_id, watermark)).fetchall()
                admin.commit()
                whole = ta.aggregate_rows([dict(zip(("adapter_type", "process_id", "start_time_raw", "end_time_raw", "status",
                                                     "persisted_at", "execution_id", "revision_no"), item)) for item in raw],
                                          source_id=str(source_id), apply_lateness=True, timezone_name=model.timezone_name)
                for row in (row for row in decisions if row[1] == when):
                    key = (str(source_id), row[0], KEYS[[k[0] for k in KEYS].index(row[0])][1])
                    counts = whole.bins.get(key, {})
                    values = [ta.bin_values(counts.get(index)) for index in range(tick - 15, tick)]
                    expected = {"binCount": 15, "arrivals": sum(v["arrivals"] for v in values),
                                "completions": sum(v["completions"] for v in values),
                                "lateRows": ta.late_rows(whole, key, tick - 15, tick, watermark), "coverageUnknownBins": 0}
                    assert row[12]["summary"] == expected, (row[12]["summary"], expected)
                    names = ("arrivals", "completions", "elapsedMedianMs", "elapsedP95Ms", "failures", "failureRatio")
                    assert row[12]["bins"] == ({name: [v[name] for v in values] for name in names}
                                               if expected["arrivals"] + expected["completions"] else None)
                    if row[2] == "succeeded":
                        recomputed = ta.window_values(ta.KeySeries(counts), tick, 15).values
                        stored_values = row[12]["features"]["values"]
                        for name in ta.FEATURE_NAMES:
                            assert stored_values[name] == ta.round_evidence(recomputed[name]), (name, tick)
                    checked_windows += 1

            assert checked_windows == 2 * len(ticks), checked_windows
            print(f"whole-window recomputation matched stored evidence for {checked_windows} decisions", flush=True)

            # 다른 연결이 잠금을 쥐면 회차를 건너뛴다(쓰기 없음)
            other.execute("SELECT pg_advisory_xact_lock(81744, 0)")
            started = time.monotonic()
            report = runner.run_round()
            other.rollback()
            assert report.status == "skipped", report.line()
            print(json.dumps({**report.line(), "note": "lock held by other connection"}), flush=True)

            # 회차 처리 시간 한 번(새 tick이 없을 때의 회차)
            report = runner.run_round()
            print(json.dumps({**report.line(), "note": "idle round timing"}), flush=True)

            # 활성 집합에서 빼면: 판정 없이 열린 구간만 닫는다. 다시 돌면 쓰기 0
            admin.execute("""INSERT INTO ops_active_model_set_revisions(revision,snapshot,changes,changed_by_actor_id)
                             VALUES (2,'{"models": []}'::jsonb,'[]','integration')""")
            admin.commit()
            total = admin.execute("SELECT count(*) FROM run_trend_decisions").fetchone()[0]
            admin.commit()
            report = runner.run_round()
            assert (report.status, report.reason) == ("closed", "no_trend_model") and report.closed_episodes >= 1, report.line()
            report = runner.run_round()
            assert (report.status, report.closed_episodes) == ("idle", 0), report.line()
            assert admin.execute("SELECT count(*) FROM run_trend_decisions").fetchone()[0] == total
            assert admin.execute("SELECT count(*) FROM run_trend_episodes WHERE status='open'").fetchone()[0] == 0
            closed = admin.execute("SELECT bool_and(closed_at >= opened_at) FROM run_trend_episodes").fetchone()[0]
            admin.commit()
            assert closed
            print(f"rounds {[item.line() for item in reports]}", flush=True)
            print(f"elapsed since lock check {time.monotonic() - started:.2f}s", flush=True)
            made_rules, rule_anomalies, overlap = rule_section(admin, conn, dsn, root, source_id, now)
            print(f"window rule rows {made_rules}, anomalies {rule_anomalies}, same key·tick as ML rows {overlap}", flush=True)
    finally:
        shutil.rmtree(root, ignore_errors=True)
    print("trend decision integration passed: ticks, reasons, threshold, evidence, episodes, replay, lock, model removal, window rules")


if __name__ == "__main__":
    main()
