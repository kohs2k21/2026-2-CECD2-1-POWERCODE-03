import crypto from 'node:crypto';
import type { Pool, PoolClient } from 'pg';

/**
 * 기기 구독 값 검사·저장(037 ops_push_subscriptions, contracts/push-alerts.md "구독" 절).
 * - endpoint는 서버가 요청을 보낼 주소라서 알려진 푸시 서비스 호스트만 받는다(https, 계정·포트 없음). 그 밖의 주소(내부망 등)로 요청이 나가지 않게 한다.
 * - 같은 endpoint를 다른 계정이 다시 켜면 그 행의 계정을 바꾼다(기기는 하나, 마지막에 켠 계정이 받는다). 앞 계정 앞으로 대기 중이던 발송은 지운다.
 * - 계정당 MAX_SUBSCRIPTIONS_PER_ACTOR대. 넘으면 가장 오래 갱신이 없던 기기를 지운다.
 */
export class PushRequestError extends Error {
  constructor(readonly code: string, readonly status = 400) { super(code); }
}
export const MAX_SUBSCRIPTIONS_PER_ACTOR = 10;
export const ENDPOINT_MAX = 2048;
/** Chrome·Edge(Android 포함) FCM, Firefox, Safari(iOS·macOS), Edge(Windows) WNS. */
const PUSH_HOSTS = [/^fcm\.googleapis\.com$/, /^updates\.push\.services\.mozilla\.com$/, /^[a-z0-9-]+\.push\.apple\.com$/, /^[a-z0-9-]+\.notify\.windows\.com$/];
export type PushSubscriptionInput = { endpoint: string; p256dh: string; auth: string };

const plainObject = (value: unknown): value is Record<string, unknown> => typeof value === 'object' && value !== null && !Array.isArray(value);
const exactKeys = (value: Record<string, unknown>, keys: readonly string[]) => Object.keys(value).sort().join() === [...keys].sort().join();

/** 허용된 푸시 서비스의 https 주소인가. 맞으면 그대로, 아니면 null. */
export function allowedEndpoint(value: unknown): string | null {
  if (typeof value !== 'string' || value.length > ENDPOINT_MAX || /\s/.test(value)) return null;
  let url: URL;
  try { url = new URL(value); } catch { return null; }
  if (url.protocol !== 'https:' || url.username || url.password || url.port || url.pathname.length < 2) return null;
  return PUSH_HOSTS.some((host) => host.test(url.hostname)) ? value : null;
}

/** 브라우저가 주는 키(base64 또는 base64url, 패딩 있거나 없음) → 길이를 확인한 base64url. */
function keyOf(value: unknown, bytes: number, firstByte?: number): string | null {
  if (typeof value !== 'string' || value.length > 200 || !/^[A-Za-z0-9+/_-]+={0,2}$/.test(value)) return null;
  const decoded = Buffer.from(value, 'base64');
  if (decoded.length !== bytes || (firstByte !== undefined && decoded[0] !== firstByte)) return null;
  return decoded.toString('base64url');
}

/** PUT /api/push/subscription 본문 `{endpoint, keys:{p256dh, auth}}`. */
export function parseSubscription(body: unknown): PushSubscriptionInput {
  if (!plainObject(body) || !exactKeys(body, ['endpoint', 'keys']) || !plainObject(body.keys) || !exactKeys(body.keys, ['p256dh', 'auth'])) {
    throw new PushRequestError('invalid_push_subscription');
  }
  const endpoint = allowedEndpoint(body.endpoint);
  if (!endpoint) throw new PushRequestError('push_endpoint_not_allowed');
  const p256dh = keyOf(body.keys.p256dh, 65, 4);
  const auth = keyOf(body.keys.auth, 16);
  if (!p256dh || !auth) throw new PushRequestError('invalid_push_subscription');
  return { endpoint, p256dh, auth };
}

/** DELETE /api/push/subscription·POST /api/push/test 본문 `{endpoint}`. 지울 때는 허용 호스트를 다시 묻지 않는다(저장된 값과 같은지만 본다). */
export function parseEndpointBody(body: unknown): string {
  if (!plainObject(body) || !exactKeys(body, ['endpoint']) || typeof body.endpoint !== 'string' || !body.endpoint || body.endpoint.length > ENDPOINT_MAX) {
    throw new PushRequestError('invalid_push_subscription');
  }
  return body.endpoint;
}

export async function saveSubscription(pool: Pool, actorId: string, input: PushSubscriptionInput): Promise<{ id: string }> {
  const client: PoolClient = await pool.connect();
  try {
    await client.query('BEGIN');
    const { rows: [row] } = await client.query(`INSERT INTO ops_push_subscriptions(id,actor_id,endpoint,p256dh,auth) VALUES($1,$2,$3,$4,$5)
      ON CONFLICT (endpoint) DO UPDATE SET actor_id=EXCLUDED.actor_id,p256dh=EXCLUDED.p256dh,auth=EXCLUDED.auth,updated_at=clock_timestamp()
      RETURNING id`, [crypto.randomUUID(), actorId, input.endpoint, input.p256dh, input.auth]);
    // 기기가 다른 계정으로 넘어왔으면 앞 계정 앞으로 대기 중이던 발송은 보내지 않는다.
    await client.query(`DELETE FROM ops_push_deliveries WHERE subscription_id=$1 AND actor_id<>$2 AND status IN ('queued','retrying')`, [row.id, actorId]);
    await client.query(`DELETE FROM ops_push_subscriptions WHERE id IN (
      SELECT id FROM ops_push_subscriptions WHERE actor_id=$1 ORDER BY updated_at DESC,id OFFSET $2)`, [actorId, MAX_SUBSCRIPTIONS_PER_ACTOR]);
    await client.query('COMMIT');
    return { id: row.id as string };
  } catch (error) {
    await client.query('ROLLBACK').catch(() => {});
    throw error;
  } finally {
    client.release();
  }
}

/** 내 기기만 지운다. 없거나 다른 계정 것이면 아무것도 하지 않는다(반환 = 지운 수). */
export async function removeSubscription(db: Pick<Pool, 'query'>, actorId: string, endpoint: string): Promise<number> {
  const { rowCount } = await db.query('DELETE FROM ops_push_subscriptions WHERE endpoint=$1 AND actor_id=$2', [endpoint, actorId]);
  return rowCount ?? 0;
}
