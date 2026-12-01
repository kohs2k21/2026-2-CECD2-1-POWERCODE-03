import crypto from 'node:crypto';
import type { Pool } from 'pg';
import type { DeliveryPayload } from '../emailAlerts/template.js';
import { renderPush } from './message.js';
import type { PushScanDeps } from './scan.js';
import { PushSendError, classifyPushError, type PushSender, type VapidDetails } from './sender.js';
import { PushRequestError } from './subscriptions.js';
import type { VapidSource } from './vapid.js';

/**
 * 푸시 발송(contracts/push-alerts.md "발송" 절). 대기열(ops_push_deliveries)에서 보낼 차례인 행을 FOR UPDATE SKIP LOCKED로 가져와
 * sending·lease_until을 커밋한 뒤 보낸다(API 프로세스가 여럿이어도 한 행은 한 곳만).
 * - 성공 sent. 일시 실패는 1·5·15분 뒤 다시(최대 MAX_ATTEMPTS번), 그 뒤·영구 실패는 failed. 코드와 응답 번호만 남긴다.
 * - 구독이 없어졌으면(404·410) 그 구독을 지운다(발송 행도 함께 지워짐).
 * - 보내는 중 멈춘 행(lease 지남)은 다시 보낸다 — 메일과 달리 같은 알림이 두 번 가도 tag·topic이 같아 앞 알림을 바꾼다.
 * - 만든 지 DELIVERY_TTL_SECONDS가 지난 대기 행은 보내지 않는다(push_expired). 늦게 온 알림은 화면 알림으로 본다.
 * - 서명 키·연락처가 없으면 보내지 않고 대기 행을 그대로 둔다(push_not_configured, 위 시간이 지나면 만료).
 */
export const MAX_ATTEMPTS = 4;
export const RETRY_DELAYS_MS = [60_000, 5 * 60_000, 15 * 60_000] as const;
export const CLAIM_LIMIT = 20;
/** 한 묶음(최대 20건 × 10초)이 끝나기 전에 lease가 지나지 않게. */
export const LEASE_SECONDS = 300;
export const DELIVERY_TTL_SECONDS = 3600;
export const TEST_INTERVAL_SECONDS = 10;

export type PushDeps = PushScanDeps & { sender: PushSender; vapid: VapidSource; subject: () => Promise<string | null> };
export type PushSendSummary = { configured: boolean; recovered: number; expired: number; sent: number; retrying: number; failed: number; gone: number };
type Outcome = { status: 'sent'; httpStatus: number } | { status: 'retrying' | 'failed'; error: PushSendError; delayMs: number | null };

/** 실패 → 다음 상태. attempts = 이번 시도까지 센 수. */
export function pushFailureOutcome(error: PushSendError, attempts: number): Outcome {
  if (error.transient && attempts < MAX_ATTEMPTS) return { status: 'retrying', error, delayMs: RETRY_DELAYS_MS[Math.min(attempts, RETRY_DELAYS_MS.length) - 1] };
  return { status: 'failed', error, delayMs: null };
}

async function finalize(db: Pick<Pool, 'query'>, id: string, outcome: Outcome) {
  const error = outcome.status === 'sent' ? null : outcome.error;
  await db.query(`UPDATE ops_push_deliveries SET status=$2,error_code=$3,http_status=$4,lease_until=NULL,
      next_attempt_at=CASE WHEN $2='retrying' THEN clock_timestamp()+($5::integer*interval '1 millisecond') END,
      sent_at=CASE WHEN $2='sent' THEN clock_timestamp() END,
      finished_at=CASE WHEN $2 IN ('sent','failed') THEN clock_timestamp() END
    WHERE id=$1 AND status='sending'`,
  [id, outcome.status, error?.code ?? null, outcome.status === 'sent' ? outcome.httpStatus : error?.httpStatus ?? null, outcome.status === 'sent' ? null : outcome.delayMs]);
}

export async function vapidDetails({ vapid, subject }: Pick<PushDeps, 'vapid' | 'subject'>): Promise<VapidDetails | null> {
  const keys = vapid.load(true);
  const contact = keys ? await subject() : null;
  return keys && contact ? { ...keys, subject: contact } : null;
}

type Claimed = { id: string; alert_id: string | null; actor_id: string; owner: string; payload: DeliveryPayload; attempts: number; risk_rank: number | null;
  subscription_id: string; endpoint: string; p256dh: string; auth: string };

/** 1건 보내기 → 결과 기록. 구독이 없어졌으면 지우고 'gone'. */
async function deliver(pool: Pool, sender: PushSender, details: VapidDetails, row: Claimed): Promise<'sent' | 'retrying' | 'failed' | 'gone'> {
  if (row.owner !== row.actor_id) {
    await finalize(pool, row.id, { status: 'failed', error: new PushSendError('push_subscription_reassigned'), delayMs: null });
    return 'failed';
  }
  try {
    const sent = await sender({ endpoint: row.endpoint, p256dh: row.p256dh, auth: row.auth }, JSON.stringify(renderPush(row.payload, row.alert_id)),
      { ttlSeconds: DELIVERY_TTL_SECONDS, urgency: row.risk_rank === 3 ? 'high' : 'normal', topic: row.alert_id ? row.alert_id.replace(/-/g, '') : null }, details);
    await finalize(pool, row.id, { status: 'sent', httpStatus: sent.httpStatus });
    await pool.query('UPDATE ops_push_subscriptions SET last_sent_at=clock_timestamp() WHERE id=$1', [row.subscription_id]);
    return 'sent';
  } catch (error) {
    const failure = classifyPushError(error);
    if (failure.gone) {
      await pool.query('DELETE FROM ops_push_subscriptions WHERE id=$1', [row.subscription_id]);
      return 'gone';
    }
    const outcome = pushFailureOutcome(failure, row.attempts);
    await finalize(pool, row.id, outcome);
    return outcome.status as 'retrying' | 'failed';
  }
}

/** 주기 작업의 발송 단계. */
export async function sendDuePush(pool: Pool, deps: PushDeps, limit = CLAIM_LIMIT): Promise<PushSendSummary> {
  const recovered = await pool.query(`UPDATE ops_push_deliveries SET status=CASE WHEN attempts>=$1 THEN 'failed' ELSE 'retrying' END,error_code='send_interrupted',lease_until=NULL,
      next_attempt_at=CASE WHEN attempts<$1 THEN clock_timestamp() END,finished_at=CASE WHEN attempts>=$1 THEN clock_timestamp() END
    WHERE status='sending' AND lease_until<clock_timestamp()`, [MAX_ATTEMPTS]);
  const expired = await pool.query(`UPDATE ops_push_deliveries SET status='failed',error_code='push_expired',next_attempt_at=NULL,finished_at=clock_timestamp()
    WHERE status IN ('queued','retrying') AND created_at<clock_timestamp()-($1::integer*interval '1 second')`, [DELIVERY_TTL_SECONDS]);
  const summary: PushSendSummary = { configured: true, recovered: recovered.rowCount ?? 0, expired: expired.rowCount ?? 0, sent: 0, retrying: 0, failed: 0, gone: 0 };
  const details = await vapidDetails(deps);
  if (!details) return { ...summary, configured: false };
  const { rows } = await pool.query(`WITH due AS (SELECT id FROM ops_push_deliveries WHERE status IN ('queued','retrying') AND next_attempt_at<=clock_timestamp()
      ORDER BY next_attempt_at,id LIMIT $1 FOR UPDATE SKIP LOCKED)
    UPDATE ops_push_deliveries d SET status='sending',attempts=d.attempts+1,lease_until=clock_timestamp()+($2::integer*interval '1 second')
    FROM due,ops_push_subscriptions s WHERE d.id=due.id AND s.id=d.subscription_id
    RETURNING d.id,d.alert_id,d.actor_id,d.payload,d.attempts,d.risk_rank,s.id AS subscription_id,s.actor_id AS owner,s.endpoint,s.p256dh,s.auth`, [limit, LEASE_SECONDS]);
  for (const row of rows as Claimed[]) summary[await deliver(pool, deps.sender, details, row)] += 1;
  return summary;
}

/**
 * POST /api/push/test: 내 기기 1대로 시험 알림을 바로 보낸다. 계정마다 TEST_INTERVAL_SECONDS초에 1번. 결과는 발송 기록(kind test)에 남고 그대로 돌려준다(성공 대체 없음).
 */
export async function sendTestPush(pool: Pool, actorId: string, endpoint: string, deps: PushDeps) {
  const { rows: [subscription] } = await pool.query('SELECT id,endpoint,p256dh,auth FROM ops_push_subscriptions WHERE endpoint=$1 AND actor_id=$2', [endpoint, actorId]);
  if (!subscription) throw new PushRequestError('push_subscription_not_found', 404);
  const details = await vapidDetails(deps);
  if (!details) throw new PushRequestError('push_not_configured', 503);
  const { rowCount: recent } = await pool.query(`SELECT 1 FROM ops_push_deliveries WHERE actor_id=$1 AND kind='test'
    AND created_at>clock_timestamp()-($2::integer*interval '1 second') LIMIT 1`, [actorId, TEST_INTERVAL_SECONDS]);
  if (recent) throw new PushRequestError('push_test_rate_limited', 429);
  const id = crypto.randomUUID();
  await pool.query(`INSERT INTO ops_push_deliveries(id,subscription_id,actor_id,kind,reason,payload,status,attempts,lease_until)
    VALUES($1,$2,$3,'test','test','{"type":"test"}','sending',1,clock_timestamp()+($4::integer*interval '1 second'))`, [id, subscription.id, actorId, LEASE_SECONDS]);
  const result = await deliver(pool, deps.sender, details, { id, alert_id: null, actor_id: actorId, owner: actorId, payload: { type: 'test' }, attempts: MAX_ATTEMPTS,
    risk_rank: null, subscription_id: subscription.id, endpoint: subscription.endpoint, p256dh: subscription.p256dh, auth: subscription.auth });
  if (result === 'gone') return { status: 'failed' as const, errorCode: 'push_subscription_gone', httpStatus: null };
  const { rows: [row] } = await pool.query('SELECT status,error_code,http_status FROM ops_push_deliveries WHERE id=$1', [id]);
  return { status: row.status as 'sent' | 'failed', errorCode: row.error_code as string | null, httpStatus: row.http_status as number | null };
}

/** 하루 한 번 정리: 30일 지난 발송 행, 30일 갱신 없는 알림 대상(매핑 함께, 발송 행은 alert_id NULL로 남음). 기기 구독은 나이로 지우지 않는다. */
export async function prunePush(pool: Pick<Pool, 'query'>) {
  const deliveries = await pool.query(`DELETE FROM ops_push_deliveries WHERE created_at<clock_timestamp()-interval '30 days' AND status NOT IN ('queued','retrying','sending')`);
  const alerts = await pool.query(`DELETE FROM ops_push_alerts WHERE updated_at<clock_timestamp()-interval '30 days'`);
  return { deliveries: deliveries.rowCount ?? 0, alerts: alerts.rowCount ?? 0 };
}
