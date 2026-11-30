import type { NextFunction, Request, Response, Router } from 'express';
import type { Pool } from 'pg';
import { resolveItem } from '../services/analysisReadModel.js';
import { AnalysisRequestError } from '../services/analysisWorkflow.js';
import { TREND_LIST_LIMITS, TREND_STATUSES, readDecisionTrend, readTrendEpisode, readTrendEpisodes, readTrendTargets, type TrendListFilter, type TrendStatus } from '../services/trendReadModel.js';

/**
 * 시계열 이상 구간 읽기 API(analysis-ui.md "시계열 이상 구간" 절, contracts/trend-decision.md). 이상 분석 라우터 안에 둔다(같은 인증·오류 형식·503 처리).
 * 읽기만 있다(035 두 표는 API 역할 SELECT만). user·admin 모두 읽는다(다른 이상 분석 읽기와 같음).
 */
const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[1-8][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i;
const EPISODE_ID = /^[1-9]\d{0,18}$/;
const ISO_TIME = /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d{1,6})?(Z|[+-]\d{2}:\d{2})$/;
const UTC_MICROS = /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{6}Z$/;
/** 어댑터 유형·프로세스 필터 값: 1~256자, 제어 문자 없음(원문 그대로 같음 비교). */
const KEY_VALUE_MAX = 256;
const CURSOR_MAX = 256;

const single = (req: Request, key: string, code: string): string | undefined => {
  const value = req.query[key];
  if (value === undefined) return undefined;
  if (typeof value !== 'string') throw new AnalysisRequestError(code);
  return value;
};
const allowOnly = (req: Request, keys: string[]) => {
  if (Object.keys(req.query).some((key) => !keys.includes(key))) throw new AnalysisRequestError('unknown_trend_filter');
};
const timeOf = (req: Request, key: 'from' | 'to') => {
  const value = single(req, key, `invalid_${key}`);
  if (value === undefined) return null;
  if (!ISO_TIME.test(value) || !Number.isFinite(Date.parse(value))) throw new AnalysisRequestError(`invalid_${key}`);
  return new Date(Date.parse(value)).toISOString();
};
const keyValueOf = (req: Request, key: 'adapterType' | 'processId', code: string) => {
  const value = single(req, key, code);
  if (value === undefined) return null;
  if (!value || [...value].length > KEY_VALUE_MAX || /[\u0000-\u001f\u007f]/.test(value)) throw new AnalysisRequestError(code);
  return value;
};

/** 목록 쿼리: status(open|closed)·from·to(ISO, opened_at 기준)·adapterType·processId·limit(1~100, 기본 20)·cursor(응답 nextCursor 그대로). */
export function parseTrendListFilter(req: Request): TrendListFilter {
  allowOnly(req, ['status', 'from', 'to', 'adapterType', 'processId', 'limit', 'cursor']);
  const status = single(req, 'status', 'invalid_status') ?? null;
  if (status !== null && !(TREND_STATUSES as readonly string[]).includes(status)) throw new AnalysisRequestError('invalid_status');
  const from = timeOf(req, 'from'), to = timeOf(req, 'to');
  if (from !== null && to !== null && Date.parse(from) > Date.parse(to)) throw new AnalysisRequestError('invalid_period');
  const limitText = single(req, 'limit', 'invalid_limit');
  if (limitText !== undefined && (!/^[1-9]\d{0,2}$/.test(limitText) || Number(limitText) > TREND_LIST_LIMITS.max)) throw new AnalysisRequestError('invalid_limit');
  const cursorText = single(req, 'cursor', 'invalid_cursor');
  let cursor: TrendListFilter['cursor'] = null;
  if (cursorText !== undefined) {
    if (cursorText.length > CURSOR_MAX || !/^[A-Za-z0-9_-]+$/.test(cursorText)) throw new AnalysisRequestError('invalid_cursor');
    try {
      const parsed = JSON.parse(Buffer.from(cursorText, 'base64url').toString('utf8'));
      if (Array.isArray(parsed) && parsed.length === 2 && typeof parsed[0] === 'string' && UTC_MICROS.test(parsed[0]) && Number.isFinite(Date.parse(parsed[0]))
        && typeof parsed[1] === 'string' && EPISODE_ID.test(parsed[1])) cursor = { openedAt: parsed[0], id: parsed[1] };
    } catch { /* 아래에서 거절 */ }
    if (!cursor) throw new AnalysisRequestError('invalid_cursor');
  }
  return {
    status: status as TrendStatus | null, from, to,
    adapterType: keyValueOf(req, 'adapterType', 'invalid_adapter_type'), processId: keyValueOf(req, 'processId', 'invalid_process_id'),
    limit: limitText === undefined ? TREND_LIST_LIMITS.default : Number(limitText), cursor,
  };
}

export function registerTrendRoutes(router: Router, database: () => Pool) {
  const route = (handler: (req: Request, res: Response) => Promise<void>) =>
    (req: Request, res: Response, next: NextFunction) => { void handler(req, res).catch(next); };
  router.get('/trend-episodes', route(async (req, res) => {
    res.json(await readTrendEpisodes(database(), parseTrendListFilter(req)));
  }));
  router.get('/trend-episodes/targets', route(async (req, res) => {
    allowOnly(req, []);
    res.json(await readTrendTargets(database()));
  }));
  router.get('/trend-episodes/:id', route(async (req, res) => {
    if (!EPISODE_ID.test(req.params.id)) throw new AnalysisRequestError('invalid_trend_episode_id');
    allowOnly(req, []);
    const value = await readTrendEpisode(database(), req.params.id);
    if (value === null) { res.status(404).json({ code: 'trend_episode_not_found' }); return; }
    res.json(value);
  }));
  // PROCESS 판정 상세의 "같은 시간 구간 결과"(trend-decision.md 11절). 판정 상세와 같은 id(판정 ID 또는 detect 작업 ID)·권한.
  router.get('/decisions/:id/trend', route(async (req, res) => {
    if (!UUID.test(req.params.id)) throw new AnalysisRequestError('invalid_decision_id');
    allowOnly(req, []);
    const item = await resolveItem(database(), req.params.id.toLowerCase());
    if (!item) { res.status(404).json({ code: 'decision_not_found' }); return; }
    res.json(await readDecisionTrend(database(), item));
  }));
}
