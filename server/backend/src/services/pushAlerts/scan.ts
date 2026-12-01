import crypto from 'node:crypto';
import type { Pool, PoolClient } from 'pg';
import { RANK_LEVEL, RISK_RANK, type RiskLevel } from '../emailAlerts/config.js';
import { BATCH_SQL, SCAN_BATCH, incidentAlert, payloadOf, type Alert, type AlertTables, type Notify, type Row } from '../emailAlerts/scan.js';
import type { IncidentPayload } from '../emailAlerts/template.js';

/**
 * 푸시 알림 감지(contracts/push-alerts.md "감지" 절). 메일 알림 감지(emailAlerts/scan.ts)와 같은 읽기·같은 판단을 자기 표(037)로 한다 — 메일 알림이 꺼져 있어도 돈다.
 * API 주기 작업이 회차마다 한 트랜잭션으로 돈다(pg_try_advisory_xact_lock(81743, 2), 못 잡으면 건너뜀).
 * 1) 처리 경계(ops_push_alert_cursor) 다음의 최종 판정 이벤트를 읽는다. 경계가 없으면 지금부터 본다(지난 판정은 보내지 않음).
 *    켠 기기가 하나도 없으면 판단하지 않고 경계만 끝으로 옮긴다(나중에 켠 기기는 그 뒤 사건부터 받는다).
 * 2) 규칙: 이상 ∧ 위험도 있음(참고 이상) ∧ 사건 구성원. 사건 소속이 정해질 때까지(사건 묶음 경계) 기다린다. 묶이지 않은 판정·위험도 미정은 보내지 않는다(사용자 12/01).
 * 3) 보내는 때: 사건 흐름이 처음(opened) + 알린 위험 단계보다 높아짐(risk_raised)만. 구성원이 늘기만 하면 보내지 않는다.
 * 4) 받는 기기: 켠 기기 전부 중 그 계정의 알림 설정 위험도 하한(022, 없으면 참고) 이상인 계정. 계정이 그 흐름의 알림을 처음 받으면 새 사건, 아니면 위험도 상승.
 *    없어진 계정의 기기는 지운다.
 * 5) 발송 제한: 계정마다 새 알림(알림 대상·위험 단계) 시간당 NEW_ALERTS_PER_HOUR건. 넘으면 suppressed로 남기고, 그 계정의 다음 알림에 생략된 수를 적는다.
 * 대기 행 INSERT와 경계 이동이 같은 트랜잭션이라 재시작·동시 실행에도 같은 알림이 두 번 들어가지 않는다(UNIQUE (alert_id, risk_rank, subscription_id)도 막음).
 */
export const PUSH_SCAN_LOCK = [81743, 2] as const;
export const NEW_ALERTS_PER_HOUR = 10;
export const PUSH_ALERT_TABLES: AlertTables = { alerts: 'ops_push_alerts', incidents: 'ops_push_alert_incidents' };

export type PushScanResult = { status: 'skipped' | 'armed' | 'idle' | 'completed'; processedThrough: string | null; queued: number; suppressed: number; waiting: boolean };
export type PushScanDeps = { actorActive: (actorId: string) => Promise<boolean> };

const TARGETS_SQL = `SELECT s.id,s.actor_id,coalesce(n.min_risk_level,'info') AS min_risk
  FROM ops_push_subscriptions s LEFT JOIN ops_user_notification_settings n ON n.actor_id=s.actor_id ORDER BY s.actor_id,s.id`;
/** 계정 한 명의 상태: 이 알림 대상을 받은 적 있나, 최근 1시간 새 알림 수, 마지막으로 대기열에 들어간 알림 뒤의 생략 수. */
const ACTOR_SQL = `SELECT
  EXISTS (SELECT 1 FROM ops_push_deliveries WHERE actor_id=$1 AND alert_id=$2 AND kind<>'test') AS prior,
  (SELECT count(DISTINCT (alert_id,risk_rank))::integer FROM ops_push_deliveries
    WHERE actor_id=$1 AND kind<>'test' AND status<>'suppressed' AND created_at>clock_timestamp()-interval '1 hour') AS used,
  (SELECT count(DISTINCT (alert_id,risk_rank))::integer FROM ops_push_deliveries WHERE actor_id=$1 AND status='suppressed'
    AND created_at>coalesce((SELECT max(created_at) FROM ops_push_deliveries WHERE actor_id=$1 AND kind<>'test' AND status<>'suppressed'),'-infinity'::timestamptz)) AS skipped`;

export async function runPushScan(pool: Pool, deps: PushScanDeps, { batch = SCAN_BATCH, perHour = NEW_ALERTS_PER_HOUR }: { batch?: number; perHour?: number } = {}): Promise<PushScanResult> {
  const client: PoolClient = await pool.connect();
  const result: PushScanResult = { status: 'completed', processedThrough: null, queued: 0, suppressed: 0, waiting: false };
  try {
    await client.query('BEGIN');
    const { rows: [lock] } = await client.query('SELECT pg_try_advisory_xact_lock($1,$2) AS ok', [...PUSH_SCAN_LOCK]);
    if (!lock.ok) { await client.query('ROLLBACK'); return { ...result, status: 'skipped' }; }
    const { rows: [cursor] } = await client.query('SELECT processed_through_seq::text AS seq FROM ops_push_alert_cursor WHERE id=1');
    if (!cursor) {
      const { rows: [armed] } = await client.query(`INSERT INTO ops_push_alert_cursor(id,processed_through_seq,armed_at,last_tick_at)
        VALUES(1,(SELECT coalesce(max(id),0) FROM run_decision_events),clock_timestamp(),clock_timestamp()) RETURNING processed_through_seq::text AS seq`);
      await client.query('COMMIT');
      return { ...result, status: 'armed', processedThrough: armed.seq };
    }
    const { rows: [any] } = await client.query('SELECT EXISTS (SELECT 1 FROM ops_push_subscriptions) AS subscribed');
    if (!any.subscribed) {
      const { rows: [moved] } = await client.query(`UPDATE ops_push_alert_cursor SET processed_through_seq=greatest(processed_through_seq,
        (SELECT coalesce(max(id),0) FROM run_decision_events)),last_tick_at=clock_timestamp() WHERE id=1 RETURNING processed_through_seq::text AS seq`);
      await client.query('COMMIT');
      return { ...result, status: 'idle', processedThrough: moved.seq };
    }
    const { rows: [scan] } = await client.query(BATCH_SQL, [cursor.seq, batch]);
    const rows = scan.rows as Row[];
    const active = new Map<string, boolean>();
    let through = BigInt(cursor.seq);
    for (const row of rows) {
      const seq = BigInt(row.seq);
      if (row.anomaly && row.rank >= 1) {
        if (row.boundary === null || seq > BigInt(row.boundary)) { result.waiting = true; break; }
        const notified = row.incidentId ? await incidentAlert(client, row, PUSH_ALERT_TABLES) : null;
        if (notified) {
          const counts = await fanOut(client, deps, active, notified, row, perHour);
          result.queued += counts.queued;
          result.suppressed += counts.suppressed;
        }
      }
      through = seq;
    }
    if (!result.waiting && rows.length < batch && BigInt(scan.top) > through) through = BigInt(scan.top);
    await client.query('UPDATE ops_push_alert_cursor SET processed_through_seq=$1::bigint,last_tick_at=clock_timestamp() WHERE id=1', [through.toString()]);
    await client.query('COMMIT');
    return { ...result, processedThrough: through.toString() };
  } catch (error) {
    await client.query('ROLLBACK').catch(() => {});
    throw error;
  } finally {
    client.release();
  }
}

/** 알림 1건 → 받을 계정마다(위험도 하한 이상) 그 계정의 기기마다 1행. 반환 = 대기열·생략 계정 수. */
async function fanOut(client: PoolClient, deps: PushScanDeps, active: Map<string, boolean>, notified: { alert: Alert; notify: Notify; head: string }, row: Row, perHour: number) {
  const { alert, notify } = notified;
  const counts = { queued: 0, suppressed: 0 };
  const { rows: targets } = await client.query(TARGETS_SQL);
  const byActor = new Map<string, { minRisk: RiskLevel; subscriptions: string[] }>();
  for (const target of targets) {
    const entry = byActor.get(target.actor_id) ?? { minRisk: target.min_risk as RiskLevel, subscriptions: [] };
    entry.subscriptions.push(target.id);
    byActor.set(target.actor_id, entry);
  }
  let base: IncidentPayload | null = null;
  for (const [actorId, { minRisk, subscriptions }] of byActor) {
    if (notify.rank < RISK_RANK[minRisk]) continue;
    if (!active.has(actorId)) active.set(actorId, await deps.actorActive(actorId));
    if (!active.get(actorId)) {
      await client.query('DELETE FROM ops_push_subscriptions WHERE actor_id=$1', [actorId]);
      continue;
    }
    const { rows: [state] } = await client.query(ACTOR_SQL, [actorId, alert.id]);
    const status = state.used < perHour ? 'queued' : 'suppressed';
    const reason = state.prior ? 'risk_raised' : 'opened';
    let payload: Record<string, unknown>;
    if (status === 'queued') {
      base ??= await payloadOf(client, notified.head, notify, row, { incident: 0, decision: 0 }) as IncidentPayload;
      payload = { ...base, reason, suppressed: { incident: state.skipped, decision: 0 } };
    } else {
      payload = { type: 'incident', reason, riskLevel: RANK_LEVEL[notify.rank], incidentId: notified.head };
    }
    for (const subscriptionId of subscriptions) {
      await client.query(`INSERT INTO ops_push_deliveries(id,alert_id,subscription_id,actor_id,kind,reason,risk_rank,trigger_seq,payload,status,next_attempt_at,finished_at)
        VALUES($1,$2,$3,$4,'incident',$5,$6,$7::bigint,$8::jsonb,$9,CASE WHEN $9='queued' THEN clock_timestamp() END,CASE WHEN $9='suppressed' THEN clock_timestamp() END)
        ON CONFLICT (alert_id,risk_rank,subscription_id) DO NOTHING`,
      [crypto.randomUUID(), alert.id, subscriptionId, actorId, reason, notify.rank, notify.seq, JSON.stringify(payload), status]);
    }
    counts[status] += 1;
  }
  return counts;
}
