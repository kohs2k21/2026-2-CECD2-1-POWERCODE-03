import { sendNotification } from 'web-push';
import { allowedEndpoint } from './subscriptions.js';
import type { VapidKeys } from './vapid.js';

/**
 * 푸시 서비스로 보내기(web-push: RFC 8291 내용 암호화 + RFC 8292 서명, contracts/push-alerts.md "발송" 절).
 * 실패는 코드만 남긴다(푸시 서비스 응답 본문·endpoint는 로그·기록에 넣지 않는다).
 * - 404·410: 구독이 없어짐(기기에서 끔·만료) → gone, 그 구독을 지운다.
 * - 429·5xx·응답 없음·연결 오류: 잠시 뒤 다시(transient). 같은 알림을 두 번 받아도 tag·topic이 같아 앞 알림을 바꾼다.
 * - 그 밖(400·401·403·413 등): 다시 보내도 같으므로 실패로 둔다.
 */
export type PushTarget = { endpoint: string; p256dh: string; auth: string };
export type PushSendOptions = { ttlSeconds: number; urgency: 'normal' | 'high'; topic: string | null };
export type VapidDetails = VapidKeys & { subject: string };
export type PushSender = (target: PushTarget, body: string, options: PushSendOptions, vapid: VapidDetails) => Promise<{ httpStatus: number }>;
export const SEND_TIMEOUT_MS = 10_000;

export class PushSendError extends Error {
  constructor(readonly code: string, readonly transient = false, readonly gone = false, readonly httpStatus: number | null = null) { super(code); }
}

const NETWORK_CODES = new Set(['ECONNRESET', 'ECONNREFUSED', 'ENOTFOUND', 'EAI_AGAIN', 'ETIMEDOUT', 'EPIPE', 'EHOSTUNREACH', 'ENETUNREACH', 'ECONNABORTED', 'ERR_SOCKET_CONNECTION_TIMEOUT']);

export function classifyPushError(error: unknown): PushSendError {
  if (error instanceof PushSendError) return error;
  const status = (error as { statusCode?: unknown } | null)?.statusCode;
  if (typeof status === 'number' && Number.isInteger(status) && status >= 100 && status <= 599) {
    if (status === 404 || status === 410) return new PushSendError('push_subscription_gone', false, true, status);
    if (status === 429 || status >= 500) return new PushSendError('push_service_unavailable', true, false, status);
    if (status === 401 || status === 403) return new PushSendError('push_vapid_rejected', false, false, status);
    if (status === 413) return new PushSendError('push_payload_too_large', false, false, status);
    return new PushSendError('push_request_rejected', false, false, status);
  }
  const code = (error as { code?: unknown } | null)?.code;
  if (typeof code === 'string' && NETWORK_CODES.has(code)) return new PushSendError('push_network_error', true);
  if (/socket timed out|timeout/i.test((error as Error | null)?.message ?? '')) return new PushSendError('push_timeout', true);
  return new PushSendError('push_send_failed');
}

/** 실제 전송. 허용 호스트를 보낼 때 한 번 더 확인한다(DB를 직접 고친 주소로 나가지 않게). */
export function createWebPushSender(timeoutMs = SEND_TIMEOUT_MS): PushSender {
  return async (target, body, options, vapid) => {
    if (!allowedEndpoint(target.endpoint)) throw new PushSendError('push_endpoint_not_allowed');
    const result = await sendNotification({ endpoint: target.endpoint, keys: { p256dh: target.p256dh, auth: target.auth } }, body, {
      vapidDetails: { subject: vapid.subject, publicKey: vapid.publicKey, privateKey: vapid.privateKey },
      TTL: options.ttlSeconds, urgency: options.urgency, timeout: timeoutMs, contentEncoding: 'aes128gcm',
      ...(options.topic ? { topic: options.topic } : {}),
    });
    return { httpStatus: result.statusCode };
  };
}
