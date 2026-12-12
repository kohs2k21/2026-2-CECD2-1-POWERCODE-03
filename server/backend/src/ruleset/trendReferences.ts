import crypto from 'node:crypto';
import type { Pool } from 'pg';
import { RuleSetError } from './ruleSetContract.js';
import { relationJobUnavailable } from './ruleCandidates.js';

/**
 * 창 변화 규칙 기준 학습(rule-set.md v4, trainer-service.md "창 규칙 기준 학습" 절).
 * - POST /api/rule-set/trend-references/jobs — Trainer 작업 `trend_rule_reference` 접수(관리자). 행 모양은 규칙 후보 작업(`recommend_relations`)과 같은
 *   v03 training(021·039 run_jobs_v03_contract). 진행·결과는 기존 GET /api/jobs/:id(`resultSummary` = 추천 결과 + `referenceId`)로 읽는다
 * - GET /api/rule-set/trend-references/:id — 기준값 행 요약(키 표는 내지 않음): 원본·스냅샷·W·추천 결과
 */
type Queryable = Pick<Pool, 'query'>;

export const TREND_REFERENCE_JOB_KIND = 'trend_rule_reference';
export const LOOKBACK_CHOICES = [15, 30, 60] as const;
export const LOOKBACK_DEFAULT = 30;
export const ALERT_BUDGET_DEFAULT = 6;
export const ALERT_BUDGET_MIN = 1;
export const ALERT_BUDGET_MAX = 48;
const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
const ISO = (column: string) => `to_char(${column} AT TIME ZONE 'UTC','YYYY-MM-DD"T"HH24:MI:SS.US"Z"')`;
const object = (value: unknown): value is Record<string, unknown> => typeof value === 'object' && value !== null && !Array.isArray(value);

export type TrendReferenceJobRequest = { snapshotId: string; lookbackMinutes: number; alertBudgetPerDay: number };

/** 본문 `{snapshotId, lookbackMinutes?(15·30·60, 기본 30), alertBudgetPerDay?(1~48 정수, 기본 6)}`. 그 밖은 400 `invalid_trend_reference_job_request`. */
export function parseTrendReferenceJobRequest(body: unknown): TrendReferenceJobRequest {
  const invalid = () => new RuleSetError('invalid_trend_reference_job_request');
  if (!object(body) || Object.keys(body).some((key) => !['snapshotId', 'lookbackMinutes', 'alertBudgetPerDay'].includes(key))) throw invalid();
  const { snapshotId, lookbackMinutes = LOOKBACK_DEFAULT, alertBudgetPerDay = ALERT_BUDGET_DEFAULT } = body;
  if (typeof snapshotId !== 'string' || !UUID.test(snapshotId)) throw invalid();
  if (!(LOOKBACK_CHOICES as readonly unknown[]).includes(lookbackMinutes)) throw invalid();
  if (!Number.isInteger(alertBudgetPerDay) || (alertBudgetPerDay as number) < ALERT_BUDGET_MIN || (alertBudgetPerDay as number) > ALERT_BUDGET_MAX) throw invalid();
  return { snapshotId: snapshotId.toLowerCase(), lookbackMinutes: lookbackMinutes as number, alertBudgetPerDay: alertBudgetPerDay as number };
}

const sha256 = (value: unknown) => crypto.createHash('sha256').update(JSON.stringify(value)).digest('hex');
export const trendReferenceRequestHash = (request: TrendReferenceJobRequest) =>
  sha256({ kind: TREND_REFERENCE_JOB_KIND, snapshotId: request.snapshotId, lookbackMinutes: request.lookbackMinutes, alertBudgetPerDay: request.alertBudgetPerDay });
const JOB_RETURN = `id::text AS id, status::text AS status, kind::text AS kind, input_spec AS "inputSpec"`;
const KIND = `kind::text = '${TREND_REFERENCE_JOB_KIND}'`;

/**
 * 작업 접수. 멱등은 규칙 후보 작업과 같다(같은 요청자·키 → 같은 작업 200, 본문이 다르면 409). 스냅샷은 ready·process-v1만(409 snapshot_not_ready).
 * DB에 작업 종류·CHECK가 아직 없으면(039 전) 503 `trend_reference_job_unavailable`.
 */
export async function enqueueTrendReferenceJob(pool: Pool, request: TrendReferenceJobRequest, actorId: string, idempotencyKey: string | null) {
  const client = await pool.connect();
  try {
    await client.query('BEGIN');
    const requestHash = trendReferenceRequestHash(request);
    const key = idempotencyKey ?? crypto.randomUUID();
    const prior = async () => {
      const { rows: [existing] } = await client.query(`SELECT ${JOB_RETURN}, request_hash FROM run_jobs
        WHERE requested_by_actor_id = $1 AND ${KIND} AND idempotency_key = $2`, [actorId, key]);
      if (!existing) return null;
      if (existing.request_hash !== requestHash) throw new RuleSetError('idempotency_payload_conflict', 409);
      const { request_hash: _hash, ...rest } = existing;
      return rest;
    };
    if (idempotencyKey !== null) {
      const existing = await prior();
      if (existing) {
        await client.query('COMMIT');
        return { created: false, job: existing };
      }
    }
    const { rows: [snapshot] } = await client.query<{ sourceId: string }>(`SELECT source_id::text AS "sourceId" FROM data_snapshots
      WHERE id = $1 AND status = 'ready' AND schema_version = 'process-v1'`, [request.snapshotId]);
    if (!snapshot) throw new RuleSetError('snapshot_not_ready', 409);
    const input = { kind: TREND_REFERENCE_JOB_KIND, snapshotId: request.snapshotId, sourceId: snapshot.sourceId,
      lookbackMinutes: request.lookbackMinutes, alertBudgetPerDay: request.alertBudgetPerDay };
    const id = crypto.randomUUID();
    let inserted;
    try {
      inserted = await client.query(`INSERT INTO run_jobs (id, kind, status, requested_by_actor_id, requester_role, idempotency_key, request_hash,
          input_snapshot_id, input_spec, max_attempts, attempt_count, next_run_at, created_at, contract_version, queue, producer_kind, producer_key)
        VALUES ($1, $2, 'queued', $3, 'admin', $4, $5, $6, $7::jsonb, 3, 0, clock_timestamp(), clock_timestamp(), 'v03', 'training', 'user', $3)
        ON CONFLICT (requested_by_actor_id, kind, idempotency_key) DO NOTHING
        RETURNING ${JOB_RETURN}`,
      [id, TREND_REFERENCE_JOB_KIND, actorId, key, requestHash, request.snapshotId, JSON.stringify(input)]);
    } catch (error) {
      throw relationJobUnavailable(error) ? new RuleSetError('trend_reference_job_unavailable', 503) : error;
    }
    let row = inserted.rows[0];
    if (!row) {
      row = await prior();
      if (!row) throw new RuleSetError('idempotency_payload_conflict', 409);
    } else {
      await client.query(`INSERT INTO powercode_queue.training_jobs (id, payload) VALUES ($1, $2::jsonb)`,
        [crypto.randomUUID(), JSON.stringify({ schemaVersion: 1, jobId: id, enqueuedAt: new Date().toISOString() })]);
    }
    await client.query('COMMIT');
    return { created: Boolean(inserted.rowCount), job: row };
  } catch (error) {
    await client.query('ROLLBACK').catch(() => undefined);
    throw error;
  } finally {
    client.release();
  }
}

export type TrendReferenceSummary = {
  id: string; sourceId: string; snapshotId: string; jobId: string; lookbackMinutes: number; createdAt: string; recommendation: unknown;
};

/** 기준값 행 요약. 없으면 404 `trend_reference_not_found`. 키 표(`keyReference`)는 내지 않는다. */
export async function readTrendReference(db: Queryable, id: string): Promise<TrendReferenceSummary> {
  if (!UUID.test(id)) throw new RuleSetError('trend_reference_not_found', 404);
  const { rows: [row] } = await db.query<TrendReferenceSummary>(`SELECT id::text AS id, source_id::text AS "sourceId", snapshot_id::text AS "snapshotId",
      job_id::text AS "jobId", lookback_minutes AS "lookbackMinutes", ${ISO('created_at')} AS "createdAt", document->'recommendation' AS recommendation
    FROM ops_trend_rule_references WHERE id = $1`, [id.toLowerCase()]);
  if (!row) throw new RuleSetError('trend_reference_not_found', 404);
  return row;
}
