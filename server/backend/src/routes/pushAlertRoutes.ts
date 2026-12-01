import express, { Router, type NextFunction, type Request, type Response } from 'express';
import type { Pool } from 'pg';
import { getDatabasePool } from '../config/database.js';
import { authenticateToken, type AuthenticatedRequest } from '../middleware/auth.js';
import { UserRepository } from '../repository/userRepository.js';
import { sendTestPush, vapidDetails, type PushDeps } from '../services/pushAlerts/outbox.js';
import { createWebPushSender } from '../services/pushAlerts/sender.js';
import { PushRequestError, parseEndpointBody, parseSubscription, removeSubscription, saveSubscription } from '../services/pushAlerts/subscriptions.js';
import { defaultVapidSource, normalizeSubject } from '../services/pushAlerts/vapid.js';

/**
 * 푸시 알림 API(contracts/push-alerts.md "API" 절). 로그인한 계정 누구나 자기 기기만 다룬다(authenticateToken, 관리자 구분 없음).
 * - 본문은 JSON만, 16KB 상한(앱 공통 express.json보다 먼저 연결). Bearer 인증만 써서(쿠키 없음) CSRF 토큰은 없다.
 * - 오류 본문은 {code}만. endpoint·키는 응답·오류·로그에 넣지 않는다. 저장소 오류는 503 push_alert_storage_unavailable(원문 비노출, 성공 대체 없음).
 */
const BODY_ERROR_CODES: Record<string, string> = {
  'entity.parse.failed': 'invalid_json',
  'entity.too.large': 'request_too_large',
  'charset.unsupported': 'unsupported_charset',
  'encoding.unsupported': 'unsupported_encoding',
  'request.aborted': 'request_aborted',
};

const route = (handler: (req: AuthenticatedRequest, res: Response) => Promise<void>) =>
  (req: Request, res: Response, next: NextFunction) => { void handler(req as AuthenticatedRequest, res).catch(next); };
const jsonBody = (req: Request) => {
  if (Object.keys(req.query).length) throw new PushRequestError('unknown_push_filter');
  if (!req.is('application/json')) throw new PushRequestError('invalid_push_subscription');
  return req.body as unknown;
};

/** 서명 연락처 기본값: PUSH_VAPID_SUBJECT(https 주소 또는 mailto 주소) → 가장 먼저 만든 관리자 계정의 메일 주소. */
export async function defaultPushSubject(users = UserRepository.getInstance()): Promise<string | null> {
  const configured = normalizeSubject(process.env.PUSH_VAPID_SUBJECT);
  if (configured) return configured;
  const admins = (await users.getAll()).filter((user) => user.userType === 'admin').sort((a, b) => a.createdAt.localeCompare(b.createdAt));
  return admins.length ? normalizeSubject(`mailto:${admins[0].email.trim()}`) : null;
}

export const defaultPushDeps = (): PushDeps => ({
  sender: createWebPushSender(),
  vapid: defaultVapidSource((code) => console.error(`[push-alerts] ${code}`)),
  subject: () => defaultPushSubject(),
  actorActive: async (actorId) => (await UserRepository.getInstance().getById(actorId)) !== null,
});

/** /api/push: GET /public-key, PUT·DELETE /subscription, POST /test. */
export function createPushAlertRouter({ database = getDatabasePool, deps = defaultPushDeps() }: { database?: () => Pool; deps?: PushDeps } = {}) {
  const router = Router();
  router.use(authenticateToken as any);
  router.use(express.json({ limit: '16kb', strict: true }));
  router.get('/public-key', route(async (req, res) => {
    if (Object.keys(req.query).length) throw new PushRequestError('unknown_push_filter');
    const details = await vapidDetails(deps);
    if (!details) throw new PushRequestError('push_not_configured', 503);
    res.json({ publicKey: details.publicKey });
  }));
  router.put('/subscription', route(async (req, res) => {
    const input = parseSubscription(jsonBody(req));
    res.json(await saveSubscription(database(), req.user!.id, input));
  }));
  router.delete('/subscription', route(async (req, res) => {
    res.json({ removed: await removeSubscription(database(), req.user!.id, parseEndpointBody(jsonBody(req))) });
  }));
  router.post('/test', route(async (req, res) => {
    res.json(await sendTestPush(database(), req.user!.id, parseEndpointBody(jsonBody(req)), deps));
  }));
  router.use((error: unknown, _req: Request, res: Response, _next: NextFunction) => {
    if (error instanceof PushRequestError) { res.status(error.status).json({ code: error.code }); return; }
    const parse = error as { type?: string; status?: number; statusCode?: number };
    const status = parse?.status ?? parse?.statusCode;
    if (typeof status === 'number' && status >= 400 && status < 500) {
      res.status(status).json({ code: BODY_ERROR_CODES[parse.type ?? ''] ?? 'invalid_request' });
      return;
    }
    res.status(503).json({ code: 'push_alert_storage_unavailable' });
  });
  return router;
}
