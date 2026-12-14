import crypto from 'node:crypto';
import express, { Router, Request, Response, NextFunction } from 'express';
import type { Pool } from 'pg';
import { getDatabasePool } from '../config/database.js';
import { authenticateToken, requireAdmin, AuthenticatedRequest } from '../middleware/auth.js';
import { UserRepository } from '../repository/userRepository.js';
import { RuleSetError, parseRuleSetRequest } from '../ruleset/ruleSetContract.js';
import {
  parseHistoryQuery, previewRuleSet, readHistory, readHistoryItem, readRuleSet, saveRuleSet, type ActorResolver,
} from '../ruleset/ruleSetStore.js';
import { parseCandidateSnapshotQuery, readCandidateSnapshots } from '../ruleset/candidateSnapshots.js';
import { computeThresholdStats, parseThresholdStatsRequest } from '../ruleset/thresholdStats.js';
import {
  enqueueCandidateJob, parseCandidateJobRequest, parseCandidateListQuery, readCandidateDetail, readCandidateList,
} from '../ruleset/ruleCandidates.js';
import { parseProtocolDraftQuery, readProtocolDrafts } from '../ruleset/protocolDrafts.js';
import { readCandidateSummary } from '../ruleset/candidateSummary.js';
import { enqueueTrendReferenceJob, parseTrendReferenceJobRequest, readTrendReference } from '../ruleset/trendReferences.js';
import { readProtocolReviewSummary } from '../services/notificationReadModel.js';
import { loadNotificationSettings } from '../services/userSettings.js';

/**
 * 룰 세트 API(rule-set.md)·규칙별 수식 추천(llm-recommendation-job.md).
 * 읽기·이력: 로그인 사용자. 저장·미리보기·수식 추천: 관리자. Bearer만 쓰므로 CSRF 토큰 없음. 본문은 JSON만, 64KB 상한 —
 * 저장·미리보기만 관리자 확인 뒤 2MB(v3 저장 본문은 프로토콜 경로 전체를 담는다, protocol-settings-ui.md 1절).
 * 규칙 추천(rule-candidates-ui.md)·프로토콜 초안(protocol-settings-ui.md): 읽기·작업 요청 모두 관리자(탐지 설정 화면, 작업 결과는 관리자만 읽음).
 * 프로토콜 확인 대기 요약(protocol-settings-ui.md 5.2절): 관리자.
 */
const BODY_ERROR_CODES: Record<string, string> = {
  'entity.parse.failed': 'invalid_json', 'entity.too.large': 'request_too_large',
  'charset.unsupported': 'unsupported_charset', 'encoding.unsupported': 'unsupported_encoding',
};
const IDEMPOTENCY_KEY = /^[a-zA-Z0-9_.:-]{1,128}$/;
const IDEMPOTENCY_MAX = 200;
type Replay = { requestHash: string; response: unknown };

export function createRuleSetRouter(database: () => Pool = getDatabasePool, users = UserRepository.getInstance()) {
  const router = Router();
  router.use(authenticateToken as any);
  // 앱 공통 express.json보다 먼저 연결한다(index.ts): 잘못된 JSON·과대 본문을 이 라우터 오류 형식으로 돌려준다.
  // 큰 본문(2MB, v3 저장 본문은 프로토콜 경로 전체)은 관리자 확인 뒤의 저장·미리보기에서만 읽는다. 그 밖은 64KB.
  const smallBody = express.json({ limit: '64kb', strict: true });
  const largeBody = express.json({ limit: '2mb', strict: true });
  const savesRuleSet = (req: Request) => (req.method === 'PUT' && req.path === '/') || (req.method === 'POST' && req.path === '/preview');
  router.use((req, res, next) => (savesRuleSet(req) ? next() : smallBody(req, res, next)));
  const route = (handler: (req: AuthenticatedRequest, res: Response) => Promise<void>) =>
    (req: Request, res: Response, next: NextFunction) => { void handler(req as AuthenticatedRequest, res).catch(next); };
  const admin = requireAdmin as any;
  const json = (req: Request) => {
    if (!req.is('application/json')) throw new RuleSetError('invalid_rule_set_request');
    return req.body;
  };
  /** 변경자 표시: 계정 email은 관리자에게만 보인다(GET /api/users와 같은 범위). 일반 사용자·계정 없는 값(r0의 system)은 계정 ID 그대로. */
  const actorOf = (req: AuthenticatedRequest): ActorResolver => async (actorId) => {
    const account = req.user!.userType === 'admin' ? await users.getById(actorId).catch(() => null) : null;
    return { actorId, displayName: account?.email ?? actorId };
  };

  // 저장 표에 멱등키 열이 없어 응답 재전송은 이 프로세스 메모리로만 보장한다. 재시작 뒤 같은 키 재요청은 expectedRevision이 막아 409로 끝난다(이중 적용 없음).
  const replays = new Map<string, Replay>();
  const replayKey = (req: AuthenticatedRequest) => {
    const header = req.headers['idempotency-key'];
    if (header === undefined) return null;
    if (typeof header !== 'string' || !IDEMPOTENCY_KEY.test(header)) throw new RuleSetError('invalid_idempotency_key');
    return `${req.user!.id}:${header}`;
  };
  const remember = (key: string, value: Replay) => {
    replays.set(key, value);
    if (replays.size > IDEMPOTENCY_MAX) replays.delete(replays.keys().next().value as string);
  };

  router.get('/', route(async (req, res) => { res.json(await readRuleSet(database(), actorOf(req))); }));
  router.put('/', admin, largeBody, route(async (req, res) => {
    const key = replayKey(req);
    const request = parseRuleSetRequest(json(req));
    const requestHash = crypto.createHash('sha256').update(JSON.stringify(request)).digest('hex');
    const prior = key ? replays.get(key) : undefined;
    if (prior) {
      if (prior.requestHash !== requestHash) throw new RuleSetError('idempotency_payload_conflict', 409);
      res.json(prior.response);
      return;
    }
    const response = await saveRuleSet(database(), request, req.user!.id, actorOf(req));
    if (key) remember(key, { requestHash, response });
    res.json(response);
  }));
  router.post('/preview', admin, largeBody, route(async (req, res) => {
    res.json(await previewRuleSet(database(), parseRuleSetRequest(json(req)), actorOf(req)));
  }));
  router.get('/history', route(async (req, res) => {
    res.json(await readHistory(database(), parseHistoryQuery(req.query), actorOf(req)));
  }));
  router.get('/history/:revision', route(async (req, res) => {
    if (!/^(0|[1-9]\d{0,14})$/.test(req.params.revision)) throw new RuleSetError('invalid_revision');
    res.json(await readHistoryItem(database(), Number(req.params.revision), actorOf(req)));
  }));
  router.post('/threshold-stats', admin, route(async (req, res) => {
    if (!req.is('application/json')) throw new RuleSetError('invalid_threshold_stats_request');
    res.json(await computeThresholdStats(database(), parseThresholdStatsRequest(req.body)));
  }));

  router.get('/candidates', admin, route(async (req, res) => {
    res.json(await readCandidateList(database(), parseCandidateListQuery(req.query as Record<string, unknown>)));
  }));
  // `/candidates/:candidateId`보다 먼저: 'summary'·'snapshots'가 후보 id로 읽히지 않게.
  router.get('/candidates/summary', admin, route(async (req, res) => {
    if (Object.keys(req.query).length) throw new RuleSetError('unknown_candidate_filter');
    res.json(await readCandidateSummary(database()));
  }));
  router.get('/candidates/snapshots', admin, route(async (req, res) => {
    parseCandidateSnapshotQuery(req.query as Record<string, unknown>);
    res.json(await readCandidateSnapshots(database()));
  }));
  router.get('/candidates/:candidateId', admin, route(async (req, res) => {
    if (Object.keys(req.query).length) throw new RuleSetError('unknown_candidate_filter');
    res.json(await readCandidateDetail(database(), req.params.candidateId));
  }));
  router.get('/protocol-drafts', admin, route(async (req, res) => {
    res.json(await readProtocolDrafts(database(), parseProtocolDraftQuery(req.query as Record<string, unknown>)));
  }));
  // 확인 대기 요약(protocol-settings-ui.md 5.2절): 요청한 관리자의 알림 조회 범위로 알림 목록과 같은 묶음·상태 계산을 센다.
  router.get('/protocol-reviews/summary', admin, route(async (req, res) => {
    if (Object.keys(req.query).length) throw new RuleSetError('unknown_protocol_review_filter');
    res.json(await readProtocolReviewSummary(database(), await loadNotificationSettings(database(), req.user!.id)));
  }));
  router.post('/candidates/jobs', admin, route(async (req, res) => {
    const header = req.headers['idempotency-key'];
    if (header !== undefined && (typeof header !== 'string' || !IDEMPOTENCY_KEY.test(header))) throw new RuleSetError('invalid_idempotency_key');
    if (!req.is('application/json')) throw new RuleSetError('invalid_candidate_job_request');
    const { created, job } = await enqueueCandidateJob(database(), parseCandidateJobRequest(req.body), req.user!.id, header ?? null);
    res.status(created ? 201 : 200).json(job);
  }));

  // 창 변화 규칙 기준 학습(rule-set.md v4). 작업 진행·결과는 GET /api/jobs/:id.
  router.post('/trend-references/jobs', admin, route(async (req, res) => {
    const header = req.headers['idempotency-key'];
    if (header !== undefined && (typeof header !== 'string' || !IDEMPOTENCY_KEY.test(header))) throw new RuleSetError('invalid_idempotency_key');
    if (!req.is('application/json')) throw new RuleSetError('invalid_trend_reference_job_request');
    const { created, job } = await enqueueTrendReferenceJob(database(), parseTrendReferenceJobRequest(req.body), req.user!.id, header ?? null);
    res.status(created ? 201 : 200).json(job);
  }));
  router.get('/trend-references/:referenceId', admin, route(async (req, res) => {
    if (Object.keys(req.query).length) throw new RuleSetError('unknown_trend_reference_filter');
    res.json(await readTrendReference(database(), req.params.referenceId));
  }));

  router.use((error: unknown, _req: Request, res: Response, _next: NextFunction) => {
    if (error instanceof RuleSetError) { res.status(error.status).json({ code: error.code, ...error.detail }); return; }
    const parse = error as { type?: string; status?: number; statusCode?: number };
    const status = parse?.status ?? parse?.statusCode;
    if (typeof status === 'number' && status >= 400 && status < 500) {
      res.status(status).json({ code: BODY_ERROR_CODES[parse.type ?? ''] ?? 'invalid_request' });
      return;
    }
    // 저장소 연결·조회 실패는 빈 룰·성공으로 바꾸지 않는다. 오류 원문은 노출하지 않는다.
    res.status(503).json({ code: 'rule_set_storage_unavailable' });
  });
  return router;
}

export default createRuleSetRouter();
