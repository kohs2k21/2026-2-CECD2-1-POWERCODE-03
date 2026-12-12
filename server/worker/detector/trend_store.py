"""시계열 판정 작업의 DB 읽기·쓰기(contracts/trend-decision.md). 무엇을 쓸지는 `detector.trend_runner`가 정한다.

- 쓰기 트랜잭션은 `pg_try_advisory_xact_lock(81744, 0)`을 먼저 잡는다(못 잡으면 다른 프로세스가 회차를 도는 중 — 건너뜀).
  그래서 구간 id 순서 = 커밋 순서(12절)이고 Detector 프로세스가 여럿이어도 쓰는 회차는 한 번에 하나다
- (키, tick) 하나의 구간 닫기·열기·갱신과 판정 INSERT는 savepoint 하나로 묶는다. 판정 INSERT가 `ON CONFLICT DO NOTHING`으로
  0행이면 그 savepoint로 되돌려 구간도 바꾸지 않는다(6절)
- 구간 시각(`opened_at` DEFAULT·`closed_at`)은 `clock_timestamp()`(8절)
- 방법 가족(trend-decision.md v2): 시계열 ML 행(`method_id` `ml:*`, 가족 'ml')과 창 변화 규칙 행(`soft:*`, 가족 = 규칙 id)이 같은 표에
  있다. ML 메서드는 ML 가족만, `*_rule_*` 메서드는 그 규칙만 읽고 쓴다(유일 키·열린 구간 UNIQUE가 가족 단위)
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
import json
from typing import Any, Iterable, Iterator, Mapping, Sequence
import uuid

LOCK_CLASS = 81744
LOCK_KEY = 0
SAVEPOINT = "trend_tick"
ROW_FETCH = 5000

Key = tuple[str, str, str]


@dataclass(frozen=True)
class Episode:
    """열린 구간 1개(`run_trend_episodes` status='open')."""
    id: int
    key: Key
    model_version_id: uuid.UUID
    lookback_minutes: int
    first_tick_at: datetime
    last_anomalous_tick_at: datetime
    anomalous_ticks: int
    not_ready_minutes: int
    max_score: float
    # 창 변화 규칙 구간만(ML 구간은 None): 규칙 id·기준값 id
    method_id: str | None = None
    reference_id: uuid.UUID | None = None


@dataclass(frozen=True)
class ReferenceRow:
    """창 변화 규칙 기준값 행(`ops_trend_rule_references`)과 원본 시계 기준."""
    source_id: uuid.UUID
    clock_basis: Any
    lookback_minutes: int
    document: Any
    document_sha256: str


ML_FAMILY = "method_id LIKE 'ml:%%'"


@dataclass(frozen=True)
class ModelRow:
    """시계열 모델 버전 행과 산출물 2개의 경로·hash. 모델 행이 정확히 1개가 아니면 모델 칸은 None."""
    source_id: uuid.UUID
    clock_basis: Any
    model_key: str | None
    training_settings: Any
    model_path: str | None
    model_hash: str | None
    fit_path: str | None
    fit_hash: str | None


class TrendStore:
    def __init__(self, conn: Any):
        self.conn = conn

    def _rows(self, sql: str, params: Sequence[Any] = ()) -> list[tuple]:
        with self.conn.cursor() as cur:
            cur.execute(sql, params)
            return cur.fetchall()

    def _execute(self, sql: str, params: Sequence[Any] = ()) -> int:
        with self.conn.cursor() as cur:
            cur.execute(sql, params)
            return cur.rowcount

    def commit(self) -> None:
        self.conn.commit()

    def rollback(self) -> None:
        self.conn.rollback()

    # ---------- 잠금·시각 ----------

    def try_lock(self) -> bool:
        return bool(self._rows("SELECT pg_try_advisory_xact_lock(%s, %s)", (LOCK_CLASS, LOCK_KEY))[0][0])

    def now(self) -> datetime:
        """서버 시각(칸 닫힘 판단 기준, trend-decision.md 2절)."""
        return self._rows("SELECT clock_timestamp()")[0][0]

    # ---------- 회차 준비 ----------

    def model_row(self, config_version_id: uuid.UUID) -> ModelRow | None:
        rows = self._rows(
            """SELECT v.source_id, s.clock_basis, cm.model_key, cm.training_settings,
                      m.relative_path, m.content_hash, f.relative_path, f.content_hash
                 FROM ml_config_versions AS v
                 JOIN ops_sources AS s ON s.id = v.source_id
                 LEFT JOIN ml_config_models AS cm ON cm.config_version_id = v.id
                 LEFT JOIN ml_artifacts AS m ON m.id = cm.model_artifact_id AND m.kind = 'model'
                 LEFT JOIN ml_artifacts AS f ON f.id = cm.fit_artifact_id AND f.kind = 'fit'
                WHERE v.id = %s""", (config_version_id,))
        if not rows:
            return None
        if len(rows) != 1:
            return ModelRow(rows[0][0], rows[0][1], None, None, None, None, None, None)
        return ModelRow(*rows[0])

    def history_start(self, revision: int, config_version_id: uuid.UUID) -> datetime | None:
        """이력 시작 = 스냅샷 항목 `activatedAtRevision` 리비전의 `changed_at`(3절). 찾지 못하면 None."""
        rows = self._rows("SELECT snapshot FROM ops_active_model_set_revisions WHERE revision = %s", (revision,))
        if not rows or not isinstance(rows[0][0], Mapping):
            return None
        activated = None
        for item in rows[0][0].get("models") or ():
            if isinstance(item, Mapping) and str(item.get("configVersionId")) == str(config_version_id):
                activated = item.get("activatedAtRevision")
        if type(activated) is not int or activated < 0:
            return None
        found = self._rows("SELECT changed_at FROM ops_active_model_set_revisions WHERE revision = %s", (activated,))
        return found[0][0] if found else None

    def process_rows(self, source_id: Any, after: datetime, until: datetime) -> Iterator[tuple]:
        """원본의 PROCESS 관측 중 `after < persisted_at ≤ until`, (persisted_at, revision_no, id) 순(같은 저장 시각이면 낮은 리비전
        먼저 — 앞 리비전 조회가 이미 읽은 행만 되살리게). 필요한 열만 서버 쪽 커서로 나눠 받는다(한 번에 메모리에
        올리지 않음). 색인 `data_observations_source_persisted_idx`(source_id, persisted_at) 범위 + `data_processes` 기본 키 조회.
        튜플 = (관측 id, persisted_at, execution_id, revision_no, adapter_type, process_id, start_time_raw, end_time_raw, status)."""
        with self.conn.cursor(name="trend_process_rows") as cur:
            cur.itersize = ROW_FETCH
            cur.execute(
                """SELECT o.id, o.persisted_at, o.execution_id, o.revision_no,
                          p.adapter_type, p.process_id, p.start_time_raw, p.end_time_raw, p.status
                     FROM data_observations AS o
                     JOIN data_processes AS p ON p.observation_id = o.id
                    WHERE o.source_id = %s AND o.layer = 'P' AND o.persisted_at > %s AND o.persisted_at <= %s
                    ORDER BY o.persisted_at, o.revision_no NULLS FIRST, o.id""", (source_id, after, until))
            yield from cur

    def earlier_revisions(self, execution_id: Any, revision: int, after: datetime, until: datetime) -> list[tuple]:
        """같은 실행의 앞 리비전(`revision_no < revision`, after < persisted_at ≤ until). 유일 키 (execution_id, revision_no) 색인."""
        return self._rows(
            """SELECT o.id, o.persisted_at, o.execution_id, o.revision_no,
                      p.adapter_type, p.process_id, p.start_time_raw, p.end_time_raw, p.status
                 FROM data_observations AS o
                 JOIN data_processes AS p ON p.observation_id = o.id
                WHERE o.execution_id = %s AND o.revision_no < %s AND o.layer = 'P'
                  AND o.persisted_at > %s AND o.persisted_at <= %s
                ORDER BY o.revision_no""", (execution_id, revision, after, until))

    def last_tick(self, source_id: uuid.UUID, model_version_id: uuid.UUID, lookback: int, keys: Iterable[Key],
                  lower: datetime, upper: datetime) -> datetime | None:
        """그 모델(버전·W)이 [lower, upper]에 만든 마지막 tick. 키마다 유일 키 색인을 거꾸로 1번 훑는다(키 수만큼 탐색)."""
        adapters, processes = [], []
        for _, adapter, process in keys:
            adapters.append(adapter)
            processes.append(process)
        if not adapters:
            return None
        rows = self._rows(
            """SELECT max(d.tick_at)
                 FROM unnest(%s::text[], %s::text[]) AS k(adapter_type, process_id)
                 CROSS JOIN LATERAL (
                   SELECT t.tick_at FROM run_trend_decisions AS t
                    WHERE t.source_id = %s AND t.adapter_type = k.adapter_type AND t.process_id = k.process_id
                      AND t.tick_at BETWEEN %s AND %s AND t.model_version_id = %s AND t.lookback_minutes = %s
                    ORDER BY t.tick_at DESC LIMIT 1) AS d""",
            (adapters, processes, source_id, lower, upper, model_version_id, lookback))
        return rows[0][0] if rows else None

    def last_rule_tick(self, source_id: uuid.UUID, rule_id: str, keys: Iterable[Key], lower: datetime,
                       upper: datetime) -> datetime | None:
        """그 규칙이 [lower, upper]에 만든 마지막 tick(유일 키 색인 — 가족 = 규칙 id)."""
        adapters = [key[1] for key in keys]
        processes = [key[2] for key in keys]
        if not adapters:
            return None
        rows = self._rows(
            """SELECT max(d.tick_at)
                 FROM unnest(%s::text[], %s::text[]) AS k(adapter_type, process_id)
                 CROSS JOIN LATERAL (
                   SELECT t.tick_at FROM run_trend_decisions AS t
                    WHERE t.source_id = %s AND t.adapter_type = k.adapter_type AND t.process_id = k.process_id
                      AND t.method_family = %s AND t.tick_at BETWEEN %s AND %s
                    ORDER BY t.tick_at DESC LIMIT 1) AS d""",
            (adapters, processes, source_id, rule_id, lower, upper))
        return rows[0][0] if rows else None

    def revision_saved_at(self, revision: int) -> datetime | None:
        """룰 세트 리비전의 저장 시각(창 규칙 이력 시작 = 규칙을 만든 리비전)."""
        rows = self._rows("SELECT saved_at FROM ops_rule_set_revisions WHERE revision = %s", (revision,))
        return rows[0][0] if rows else None

    def rule_reference(self, reference_id: uuid.UUID) -> ReferenceRow | None:
        rows = self._rows(
            """SELECT r.source_id, s.clock_basis, r.lookback_minutes, r.document, r.document_sha256
                 FROM ops_trend_rule_references AS r JOIN ops_sources AS s ON s.id = r.source_id
                WHERE r.id = %s""", (reference_id,))
        return ReferenceRow(*rows[0]) if rows else None

    # ---------- 구간 ----------

    def has_open_episodes(self) -> bool:
        """시계열 ML 가족의 열린 구간이 있는가."""
        return bool(self._rows(f"SELECT EXISTS (SELECT 1 FROM run_trend_episodes WHERE status = 'open' AND {ML_FAMILY})")[0][0])

    def close_open_episodes(self, keep: tuple[uuid.UUID, int] | None = None) -> int:
        """시계열 ML 가족의 열린 구간을 닫는다. `keep` = (버전, W)면 그 모델의 구간만 남긴다(4절·8절 (b))."""
        if keep is None:
            return self._execute(f"""UPDATE run_trend_episodes SET status = 'closed', closed_at = clock_timestamp()
                                      WHERE status = 'open' AND {ML_FAMILY}""")
        return self._execute(f"""UPDATE run_trend_episodes SET status = 'closed', closed_at = clock_timestamp()
                                  WHERE status = 'open' AND {ML_FAMILY}
                                    AND NOT (model_version_id = %s AND lookback_minutes = %s)""", keep)

    def has_open_rule_episodes(self) -> bool:
        return bool(self._rows("SELECT EXISTS (SELECT 1 FROM run_trend_episodes WHERE status = 'open' AND method_id LIKE 'soft:%%')")[0][0])

    def close_rule_episodes(self, keep: Sequence[tuple[str, uuid.UUID]] = ()) -> int:
        """창 변화 규칙의 열린 구간 중 (규칙 id, 기준값 id)가 `keep`에 없는 것을 닫는다(규칙이 꺼짐·삭제·기준값 바뀜)."""
        rule_ids = [item[0] for item in keep]
        references = [item[1] for item in keep]
        return self._execute(
            """UPDATE run_trend_episodes AS e SET status = 'closed', closed_at = clock_timestamp()
                WHERE e.status = 'open' AND e.method_id LIKE 'soft:%%'
                  AND NOT EXISTS (SELECT 1 FROM unnest(%s::text[], %s::uuid[]) AS k(method_id, reference_id)
                                   WHERE k.method_id = e.method_id AND k.reference_id = e.reference_id)""",
            (rule_ids, references))

    def expire_rule_episodes(self, rule_id: str, through: datetime) -> int:
        return self._execute("""UPDATE run_trend_episodes SET status = 'closed', closed_at = clock_timestamp()
                                 WHERE status = 'open' AND method_id = %s AND last_anomalous_tick_at <= %s""", (rule_id, through))

    def expire_open_episodes(self, model_version_id: uuid.UUID, lookback: int, through: datetime) -> int:
        """그 모델의 열린 구간 중 마지막 T가 `through` 이하인 것을 닫는다(마지막 T 뒤로 11분 이상 — 8절)."""
        return self._execute("""UPDATE run_trend_episodes SET status = 'closed', closed_at = clock_timestamp()
                                 WHERE status = 'open' AND model_version_id = %s AND lookback_minutes = %s
                                   AND last_anomalous_tick_at <= %s AND method_id LIKE 'ml:%%'""", (model_version_id, lookback, through))

    def open_episodes(self, source_id: uuid.UUID) -> dict[Key, Episode]:
        rows = self._rows(
            """SELECT id, source_id, adapter_type, process_id, model_version_id, lookback_minutes, first_tick_at,
                      last_anomalous_tick_at, anomalous_ticks, not_ready_minutes, max_score
                 FROM run_trend_episodes WHERE status = 'open' AND source_id = %s AND method_id LIKE 'ml:%%'""", (source_id,))
        found = {}
        for row in rows:
            key = (str(row[1]), row[2], row[3])
            found[key] = Episode(row[0], key, row[4], row[5], row[6], row[7], row[8], row[9], row[10])
        return found

    def open_rule_episodes(self, source_id: uuid.UUID, rule_id: str) -> dict[Key, Episode]:
        rows = self._rows(
            """SELECT id, source_id, adapter_type, process_id, model_version_id, lookback_minutes, first_tick_at,
                      last_anomalous_tick_at, anomalous_ticks, not_ready_minutes, max_score, method_id, reference_id
                 FROM run_trend_episodes WHERE status = 'open' AND source_id = %s AND method_id = %s""", (source_id, rule_id))
        found = {}
        for row in rows:
            key = (str(row[1]), row[2], row[3])
            found[key] = Episode(row[0], key, *row[4:])
        return found

    def count_not_ready(self, key: Key, after: datetime, before: datetime, method_id: str | None = None) -> int:
        """키의 `not_ready` tick 수, after < tick_at < before(구간 안 미판정 분 — 8절). 가족: ML(기본) 또는 그 규칙."""
        family = "ml" if method_id is None else method_id
        return int(self._rows(
            """SELECT count(*) FROM run_trend_decisions
                WHERE source_id = %s AND adapter_type = %s AND process_id = %s AND method_family = %s
                  AND tick_at > %s AND tick_at < %s AND status = 'not_ready'""", (*key, family, after, before))[0][0])

    def close_episode(self, episode_id: int) -> None:
        self._execute("""UPDATE run_trend_episodes SET status = 'closed', closed_at = clock_timestamp()
                          WHERE id = %s AND status = 'open'""", (episode_id,))

    def update_episode(self, episode: Episode) -> None:
        self._execute("""UPDATE run_trend_episodes SET first_tick_at = %s, last_anomalous_tick_at = %s, anomalous_ticks = %s,
                                not_ready_minutes = %s, max_score = %s WHERE id = %s AND status = 'open'""",
                      (episode.first_tick_at, episode.last_anomalous_tick_at, episode.anomalous_ticks,
                       episode.not_ready_minutes, episode.max_score, episode.id))

    def open_episode(self, key: Key, method_id: str, model_version_id: uuid.UUID, lookback: int,
                     tick_at: datetime, score: float) -> int:
        return self._rows(
            """INSERT INTO run_trend_episodes (source_id, adapter_type, process_id, method_id, model_version_id,
                      lookback_minutes, first_tick_at, last_anomalous_tick_at, status, anomalous_ticks, max_score)
               VALUES (%s, %s, %s, %s, %s, %s, %s, %s, 'open', 1, %s) RETURNING id""",
            (*key, method_id, model_version_id, lookback, tick_at, tick_at, score))[0][0]

    def open_rule_episode(self, key: Key, rule_id: str, reference_id: uuid.UUID, severity: str, rule_set_revision: int,
                          lookback: int, tick_at: datetime, score: float) -> int:
        return self._rows(
            """INSERT INTO run_trend_episodes (source_id, adapter_type, process_id, method_id, model_version_id, rule_set_revision,
                      reference_id, severity, lookback_minutes, first_tick_at, last_anomalous_tick_at, status, anomalous_ticks,
                      max_score)
               VALUES (%s, %s, %s, %s, NULL, %s, %s, %s, %s, %s, %s, 'open', 1, %s) RETURNING id""",
            (*key, rule_id, rule_set_revision, reference_id, severity, lookback, tick_at, tick_at, score))[0][0]

    # ---------- 판정 ----------

    def savepoint(self) -> None:
        self._execute(f"SAVEPOINT {SAVEPOINT}")

    def rollback_to_savepoint(self) -> None:
        self._execute(f"ROLLBACK TO SAVEPOINT {SAVEPOINT}")

    def release_savepoint(self) -> None:
        self._execute(f"RELEASE SAVEPOINT {SAVEPOINT}")

    def insert_decision(self, row: Mapping[str, Any]) -> int | None:
        """판정 1행. 같은 (키, tick)이 이미 있으면 None(첫 결과 유지 — 6절)."""
        found = self._rows(
            """INSERT INTO run_trend_decisions (source_id, adapter_type, process_id, tick_at, lookback_minutes, method_id,
                      model_version_id, frame, active_model_set_revision, status, anomalous, code, cause, failure_code,
                      score, threshold, direction, episode_id, evidence, rule_set_revision, reference_id)
               VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s::jsonb, %s, %s)
               ON CONFLICT ON CONSTRAINT run_trend_decisions_key DO NOTHING RETURNING id""",
            (row["source_id"], row["adapter_type"], row["process_id"], row["tick_at"], row["lookback_minutes"],
             row["method_id"], row["model_version_id"], row["frame"], row["active_model_set_revision"], row["status"],
             row["anomalous"], row["code"], row["cause"], row["failure_code"], row["score"], row["threshold"],
             row["direction"], row["episode_id"], json.dumps(row["evidence"], ensure_ascii=False, allow_nan=False),
             row.get("rule_set_revision"), row.get("reference_id")))
        return found[0][0] if found else None
