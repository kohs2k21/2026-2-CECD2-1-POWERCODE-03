import type { Pool } from 'pg';
import { executableInFrame, mlMethod } from '../ruleset/methodCatalog.js';

/**
 * 시계열 이상 구간·판정 읽기(contracts/trend-decision.md, 화면 계약 analysis-ui.md "시계열 이상 구간" 절). 035 표 두 개(run_trend_episodes·run_trend_decisions)를
 * 읽기만 한다(API 역할 SELECT). 판정·구간을 다시 계산하지 않는다. 표가 비어 있으면 빈 목록·"판정 전" 그대로(지어낸 값 없음).
 * 색인: 목록 = run_trend_episodes_recent_idx(opened_at DESC, id DESC) 키셋, 프로세스·어댑터 조건이 있으면 그 행만 거른다(키별 색인은 원본까지 3열이 앞이라
 * 원본이 하나인 지금은 run_trend_episodes_key_idx를 원본 = 활성 원본으로 탄다 — 아래 listSql 참고), 진행 중 수 = run_trend_episodes_open_idx(부분 UNIQUE),
 * 구간의 tick = run_trend_decisions_key(유일 키 — 키 3열 + tick_at 범위), PROCESS 판정 연결 = 같은 유일 키 등호 1건.
 */
type Queryable = Pick<Pool, 'query'>;

export const TREND_LIST_LIMITS = { default: 20, max: 100 } as const;
export const TREND_STATUSES = ['open', 'closed'] as const;
export type TrendStatus = typeof TREND_STATUSES[number];
/** 구간 상세에서 읽는 tick 행 상한(첫 tick부터 시간순). 넘으면 truncated. 1행 = 1분이라 12시간. */
export const TREND_TICKS_MAX = 720;
const ISO = (column: string) => `to_char(${column} AT TIME ZONE 'UTC','YYYY-MM-DD"T"HH24:MI:SS.US"Z"')`;
/** evidence 시각(ISO 8601 UTC 'Z' 문자열 — trend-decision.md 7절)을 timestamptz로. 형식이 다르면 NULL(캐스트 오류로 요청 전체가 실패하지 않게). */
const EVIDENCE_TIME = (expr: string) => `CASE WHEN jsonb_typeof(${expr})='string' AND (${expr})#>>'{}' ~ '^\\d{4}-\\d{2}-\\d{2}T\\d{2}:\\d{2}:\\d{2}(\\.\\d{1,6})?Z$'
  THEN ((${expr})#>>'{}')::timestamptz END`;

export type TrendListFilter = {
  status: TrendStatus | null;
  from: string | null;
  to: string | null;
  adapterType: string | null;
  processId: string | null;
  limit: number;
  cursor: { openedAt: string; id: string } | null;
};

/** 알고리즘 표시 이름: 방법 목록(카탈로그) `displayName`. 카탈로그에 없으면 null(지어내지 않음). */
const methodNameOf = (methodId: string) => (methodId.startsWith('ml:') ? mlMethod(methodId.slice(3))?.displayName ?? null : null);

const EPISODE_JSON = (alias: string) => `jsonb_build_object('id',${alias}.id::text,'sourceId',${alias}.source_id,'adapterType',${alias}.adapter_type,
  'processId',${alias}.process_id,'methodId',${alias}.method_id,'modelVersionId',${alias}.model_version_id,'lookbackMinutes',${alias}.lookback_minutes,
  'openedAt',${ISO(`${alias}.opened_at`)},'firstTickAt',${ISO(`${alias}.first_tick_at`)},'lastAnomalousTickAt',${ISO(`${alias}.last_anomalous_tick_at`)},
  'status',${alias}.status,'closedAt',${ISO(`${alias}.closed_at`)},'anomalousTicks',${alias}.anomalous_ticks,'notReadyMinutes',${alias}.not_ready_minutes,
  'maxScore',${alias}.max_score)`;
type EpisodeRow = { id: string; methodId: string; [key: string]: unknown };
const withName = <T extends EpisodeRow>(episode: T) => ({ ...episode, methodName: methodNameOf(episode.methodId) });

/**
 * GET /api/analysis/trend-episodes: opened_at 역순(같으면 id 역순) 키셋 쪽. total = 조건에 맞는 구간 수, openCount = 지금 진행 중인 구간 수(조건 무관 — 사이드바).
 * 기간 조건은 opened_at(알림 시각)으로 본다: from ≤ opened_at < to.
 */
export async function readTrendEpisodes(db: Queryable, filter: TrendListFilter) {
  const values: unknown[] = [];
  const add = (value: unknown) => { values.push(value); return `$${values.length}`; };
  const conditions = ['true'];
  if (filter.status) conditions.push(`e.status=${add(filter.status)}`);
  if (filter.from) conditions.push(`e.opened_at>=${add(filter.from)}::timestamptz`);
  if (filter.to) conditions.push(`e.opened_at<${add(filter.to)}::timestamptz`);
  if (filter.adapterType) conditions.push(`e.adapter_type=${add(filter.adapterType)}`);
  if (filter.processId) conditions.push(`e.process_id=${add(filter.processId)}`);
  const where = conditions.join(' AND ');
  const page = filter.cursor ? `(e.opened_at,e.id)<(${add(filter.cursor.openedAt)}::timestamptz,${add(filter.cursor.id)}::bigint)` : 'true';
  const limit = add(filter.limit + 1);
  const { rows: [row] } = await db.query(`SELECT
      (SELECT count(*)::integer FROM run_trend_episodes e WHERE ${where}) AS total,
      (SELECT count(*)::integer FROM run_trend_episodes e WHERE e.status='open') AS "openCount",
      (SELECT coalesce(jsonb_agg(item ORDER BY n),'[]'::jsonb) FROM (
         SELECT ${EPISODE_JSON('e')} AS item,row_number() OVER (ORDER BY e.opened_at DESC,e.id DESC) AS n
         FROM (SELECT * FROM run_trend_episodes e WHERE ${where} AND ${page} ORDER BY e.opened_at DESC,e.id DESC LIMIT ${limit}) e) p) AS items`, values);
  const items = row.items as EpisodeRow[];
  const shown = items.slice(0, filter.limit);
  const last = shown.at(-1);
  return {
    observedAt: new Date().toISOString(),
    total: row.total as number,
    openCount: row.openCount as number,
    nextCursor: items.length > filter.limit && last
      ? Buffer.from(JSON.stringify([last.openedAt, last.id]), 'utf8').toString('base64url') : null,
    items: shown.map(withName),
  };
}

/** GET /api/analysis/trend-episodes/targets: 구간이 있는 대상(어댑터 유형·프로세스) — 목록 필터 선택지. 최근 구간 순. */
export async function readTrendTargets(db: Queryable) {
  const { rows } = await db.query(`SELECT adapter_type AS "adapterType",process_id AS "processId",${ISO('max(opened_at)')} AS "lastOpenedAt",count(*)::integer AS episodes
    FROM run_trend_episodes GROUP BY adapter_type,process_id ORDER BY max(opened_at) DESC,adapter_type,process_id LIMIT 500`);
  return { items: rows };
}

/** tick 판정 행 → 응답(evidence의 bins는 빼고 window·summary·lastBin·notReady·features만 — 크기). */
const TICK_JSON = (alias: string) => `jsonb_build_object('id',${alias}.id::text,'tickAt',${ISO(`${alias}.tick_at`)},'lookbackMinutes',${alias}.lookback_minutes,
  'methodId',${alias}.method_id,'modelVersionId',${alias}.model_version_id,'status',${alias}.status,'anomalous',${alias}.anomalous,'code',${alias}.code,
  'cause',${alias}.cause,'failureCode',${alias}.failure_code,'score',${alias}.score,'threshold',${alias}.threshold,'direction',${alias}.direction,
  'episodeId',${alias}.episode_id::text,'decidedAt',${ISO(`${alias}.decided_at`)},
  'evidence',jsonb_build_object('schemaVersion',${alias}.evidence->'schemaVersion','window',${alias}.evidence->'window','summary',${alias}.evidence->'summary',
    'lastBin',${alias}.evidence->'lastBin','notReady',${alias}.evidence->'notReady','features',${alias}.evidence->'features'))`;

export type TrendBinPoint = {
  binStart: string; tickAt: string | null; before: boolean;
  arrivals: number | null; completions: number | null; elapsedMedianMs: number | null; elapsedP95Ms: number | null;
  failures: number | null; failureRatio: number | null; coverageUnknown: boolean;
};
const num = (value: unknown) => (typeof value === 'number' && Number.isFinite(value) ? value : null);
const isObject = (value: unknown): value is Record<string, unknown> => typeof value === 'object' && value !== null && !Array.isArray(value);
const MINUTE = 60_000;

/**
 * 그래프 값(trend-decision.md 7절 `lastBin` 용도): 구간 tick 행마다 `lastBin`을 시간순으로 잇고, 구간 시작 전 W분은 첫 tick의 `bins`(마지막 칸 제외 — 그 칸은 첫 tick의
 * lastBin)로 채운다. 첫 tick `bins`가 null이면(창 0건, 미확인 칸 없음) 앞 칸은 건수 0·나머지 null. lastBin이 없는 tick(frame_mismatch 등)은 값 없는 점(coverageUnknown false).
 */
export function trendSeries(ticks: { tickAt: string; evidence: Record<string, unknown> | null }[], firstBins: unknown, firstWindow: unknown): TrendBinPoint[] {
  const points: TrendBinPoint[] = [];
  const first = ticks[0];
  if (first && isObject(firstWindow) && typeof firstWindow.start === 'string' && Number.isInteger(firstWindow.lookbackMinutes)) {
    const start = Date.parse(firstWindow.start);
    const count = (firstWindow.lookbackMinutes as number) - 1;
    const bins = isObject(firstBins) ? firstBins : null;
    const column = (key: string, index: number) => (bins && Array.isArray(bins[key]) ? num((bins[key] as unknown[])[index]) : null);
    for (let index = 0; Number.isFinite(start) && index < count; index++) {
      const unknown = bins !== null && Array.isArray(bins.arrivals) && (bins.arrivals as unknown[])[index] === null;
      points.push({
        binStart: new Date(start + index * MINUTE).toISOString(), tickAt: null, before: true,
        arrivals: bins ? column('arrivals', index) : 0, completions: bins ? column('completions', index) : 0,
        elapsedMedianMs: column('elapsedMedianMs', index), elapsedP95Ms: column('elapsedP95Ms', index),
        failures: bins ? column('failures', index) : 0, failureRatio: column('failureRatio', index), coverageUnknown: unknown,
      });
    }
  }
  for (const tick of ticks) {
    const bin = isObject(tick.evidence?.lastBin) ? tick.evidence!.lastBin as Record<string, unknown> : null;
    points.push({
      binStart: typeof bin?.binStart === 'string' ? bin.binStart : new Date(Date.parse(tick.tickAt) - MINUTE).toISOString(), tickAt: tick.tickAt, before: false,
      arrivals: num(bin?.arrivals), completions: num(bin?.completions), elapsedMedianMs: num(bin?.elapsedMedianMs), elapsedP95Ms: num(bin?.elapsedP95Ms),
      failures: num(bin?.failures), failureRatio: num(bin?.failureRatio), coverageUnknown: bin?.coverageUnknown === true,
    });
  }
  return points;
}

/**
 * GET /api/analysis/trend-episodes/:id: 구간 + 그 키·그 모델 버전의 tick 판정 행([first_tick_at, closed_at 또는 지금], 시간순, 최대 TREND_TICKS_MAX) + 그래프 값.
 * 범위 읽기는 유일 키 색인(source_id, adapter_type, process_id, tick_at). 없으면 null(404).
 */
export async function readTrendEpisode(db: Queryable, id: string) {
  const { rows: [row] } = await db.query(`WITH e AS (SELECT * FROM run_trend_episodes WHERE id=$1::bigint),
    t AS (
      SELECT d.* FROM e JOIN run_trend_decisions d ON d.source_id=e.source_id AND d.adapter_type=e.adapter_type AND d.process_id=e.process_id
        AND d.tick_at>=e.first_tick_at AND d.tick_at<=coalesce(e.closed_at,clock_timestamp()) AND d.model_version_id=e.model_version_id
      ORDER BY d.tick_at LIMIT ${TREND_TICKS_MAX + 1}
    ), f AS (SELECT t.evidence->'bins' AS bins,t.evidence->'window' AS window FROM t ORDER BY t.tick_at LIMIT 1)
    SELECT (SELECT ${EPISODE_JSON('e')} FROM e) AS episode,
      (SELECT coalesce(jsonb_agg(${TICK_JSON('t')} ORDER BY t.tick_at),'[]'::jsonb) FROM t) AS ticks,
      (SELECT bins FROM f) AS "firstBins",(SELECT window FROM f) AS "firstWindow"`, [id]);
  if (!row?.episode) return null;
  const all = row.ticks as { tickAt: string; evidence: Record<string, unknown> | null }[];
  const ticks = all.slice(0, TREND_TICKS_MAX);
  return {
    episode: withName(row.episode as EpisodeRow),
    truncated: all.length > TREND_TICKS_MAX,
    ticks,
    series: trendSeries(ticks, row.firstBins, row.firstWindow),
  };
}

// ---------- PROCESS 판정과의 연결(trend-decision.md 11절) ----------

/** 시간대 없는 원문에 붙이는 가정 시간대(incidents.md 3절 — 원본 clock_basis가 verified가 아니면). */
export const ASSUMED_TIMEZONE = 'Asia/Seoul';
/**
 * 원천 시각 원문(ISO 8601 — Detector `datetime.fromisoformat`와 같은 확장 형식: `YYYY-MM-DD[T| ]HH[:MM[:SS[.ffffff]]]` + 선택 오프셋 `Z`·`±HH[:MM[:SS]]`,
 * 또는 날짜만)을 UTC 분 경계(epoch ms)로. 시간대 없는 원문은 `timezone`(IANA)으로 본다. 해석 실패·범위(1~9999년) 밖이면 null.
 */
const RAW_TIME = /^(\d{4})-(\d{2})-(\d{2})(?:[T ](\d{2})(?::(\d{2})(?::(\d{2})(?:[.,](\d{1,6}))?)?)?)?(Z|[+-]\d{2}(?::?\d{2}(?::?\d{2}(?:\.\d{1,6})?)?)?)?$/;
const offsetMs = (timezone: string, utcMs: number) => {
  const parts = new Intl.DateTimeFormat('en-US', { timeZone: timezone, hourCycle: 'h23', year: 'numeric', month: '2-digit', day: '2-digit',
    hour: '2-digit', minute: '2-digit', second: '2-digit', era: 'short' }).formatToParts(new Date(utcMs));
  const value = (type: string) => Number(parts.find((part) => part.type === type)?.value);
  const era = parts.find((part) => part.type === 'era')?.value;
  const year = era === 'BC' || era === 'B' ? 1 - value('year') : value('year');
  const local = Date.UTC(year, value('month') - 1, value('day'), value('hour'), value('minute'), value('second'));
  const base = new Date(utcMs);
  base.setUTCMilliseconds(0);
  return local - base.getTime();
};
export function sourceTimeMinute(raw: string | null | undefined, timezone: string | null): number | null {
  if (typeof raw !== 'string') return null;
  const match = RAW_TIME.exec(raw);
  if (!match) return null;
  const [, y, mo, d, h = '0', mi = '0', s = '0', , offset] = match;
  const year = Number(y), month = Number(mo), day = Number(d), hour = Number(h), minute = Number(mi), second = Number(s);
  if (year < 1 || month < 1 || month > 12 || day < 1 || hour > 23 || minute > 59 || second > 59) return null;
  const wall = new Date(0);
  wall.setUTCFullYear(year, month - 1, day);
  wall.setUTCHours(hour, minute, second, 0);
  if (wall.getUTCDate() !== day || wall.getUTCMonth() !== month - 1) return null;
  let utc: number;
  if (offset) {
    let shift = 0;
    if (offset !== 'Z') {
      const sign = offset[0] === '-' ? -1 : 1;
      const digits = offset.slice(1).replace(/:/g, '');
      const oh = Number(digits.slice(0, 2)), om = Number(digits.slice(2, 4) || 0), os = Number(digits.slice(4) || 0);
      if (oh > 23 || om > 59 || os >= 60) return null;
      shift = sign * ((oh * 60 + om) * 60 + os) * 1000;
    }
    utc = wall.getTime() - shift;
  } else {
    if (!timezone) return null;
    try {
      // 두 번 맞춤(벽시계 → 그 시각의 오프셋). 일광절약 경계의 겹친 시각은 앞쪽(Python zoneinfo fold=0과 같음).
      const first = wall.getTime() - offsetMs(timezone, wall.getTime());
      utc = wall.getTime() - offsetMs(timezone, first);
    } catch {
      return null;
    }
  }
  const out = new Date(utc);
  if (!Number.isFinite(utc) || out.getUTCFullYear() < 1 || out.getUTCFullYear() > 9999) return null;
  return Math.floor(utc / MINUTE) * MINUTE;
}
/** 원본 clock_basis → 시간대 없는 원문에 붙일 시간대. verified인데 시간대가 없거나 잘못됐으면 null(그 원문은 해석 실패, incidents.md 3절). */
export function sourceTimezone(clockBasis: unknown): string | null {
  if (!isObject(clockBasis) || clockBasis.status !== 'verified') return ASSUMED_TIMEZONE;
  const zone = clockBasis.timezone;
  if (typeof zone !== 'string' || !zone) return null;
  try {
    new Intl.DateTimeFormat('en-US', { timeZone: zone });
    return zone;
  } catch {
    return null;
  }
}
/** 연결 칸 b: END_TIME → 없거나 해석 실패면 START_TIME(trend-decision.md 2절·11절). 둘 다 실패면 null. */
export const linkedBinStart = (endRaw: string | null, startRaw: string | null, timezone: string | null) =>
  sourceTimeMinute(endRaw, timezone) ?? sourceTimeMinute(startRaw, timezone);

/**
 * GET /api/analysis/decisions/:id/trend: PROCESS 최종 판정 1건 → 같은 키의 `tick_at = b + 1분` 시계열 판정(유일 키 1건).
 * state: decided(판정 행 있음) / pending(아직 없음) / unlinked(연결할 칸·키가 없음 — reason source_time_missing | key_missing | not_final).
 * late = 판정 관측의 persisted_at > 연결 tick evidence.window.watermarkAt(상태는 tick 결과 그대로). trendModelActive = 활성 집합에 실행 가능한 시계열 모델이 있음.
 * 판정을 찾지 못하면 null(404).
 */
export async function readDecisionTrend(db: Queryable, item: { id: string; kind?: string; processObservationId?: string | null }) {
  const { rows: [base] } = await db.query(`SELECT o.source_id AS "sourceId",p.adapter_type AS "adapterType",
      p.process_id AS "processId",p.start_time_raw AS "startRaw",p.end_time_raw AS "endRaw",s.clock_basis AS "clockBasis",
      (SELECT coalesce(jsonb_agg(m),'[]'::jsonb) FROM ops_operational_state st CROSS JOIN LATERAL jsonb_array_elements(
        CASE WHEN jsonb_typeof(st.active_models)='array' THEN st.active_models ELSE '[]'::jsonb END) m WHERE m->>'frame'='trend') AS "trendModels"
    FROM data_observations o JOIN data_processes p ON p.observation_id=o.id JOIN ops_sources s ON s.id=o.source_id WHERE o.id=$1::uuid`,
  [item.processObservationId ?? null]);
  const trendModelActive = Array.isArray(base?.trendModels)
    && (base.trendModels as { modelKey?: unknown }[]).some((model) => executableInFrame(mlMethod(model.modelKey)));
  const empty = { id: item.id, binStart: null, tickAt: null, key: null, late: false, tick: null, episode: null };
  if (item.kind !== 'final' || !base) return { ...empty, state: 'unlinked' as const, reason: 'not_final', trendModelActive };
  const key = { sourceId: base.sourceId as string, adapterType: base.adapterType as string | null, processId: base.processId as string | null };
  if (!key.adapterType || !key.processId) return { ...empty, key, state: 'unlinked' as const, reason: 'key_missing', trendModelActive };
  const bin = linkedBinStart(base.endRaw, base.startRaw, sourceTimezone(base.clockBasis));
  if (bin === null) return { ...empty, key, state: 'unlinked' as const, reason: 'source_time_missing', trendModelActive };
  const binStart = new Date(bin).toISOString();
  const tickAt = new Date(bin + MINUTE).toISOString();
  const { rows: [found] } = await db.query(`SELECT ${TICK_JSON('d')} AS tick,
      ${EVIDENCE_TIME(`d.evidence->'window'->'watermarkAt'`)}<(SELECT o.persisted_at FROM data_observations o WHERE o.id=$5::uuid) AS late,
      (SELECT ${EPISODE_JSON('e')} FROM run_trend_episodes e WHERE e.id=d.episode_id) AS episode
    FROM run_trend_decisions d WHERE d.source_id=$1::uuid AND d.adapter_type=$2 AND d.process_id=$3 AND d.tick_at=$4::timestamptz`,
  [key.sourceId, key.adapterType, key.processId, tickAt, item.processObservationId]);
  if (!found) return { ...empty, key, binStart, tickAt, state: 'pending' as const, reason: null, trendModelActive };
  return { id: item.id, key, binStart, tickAt, state: 'decided' as const, reason: null, trendModelActive, late: found.late === true,
    tick: found.tick, episode: found.episode ? withName(found.episode as EpisodeRow) : null };
}

// ---------- 운영 상태(trend-decision.md 12.1) ----------

/**
 * 시계열 모델 방법별 집계: 실행 = (키 × tick) 판정 행, 성공 = succeeded, 미판정 = not_ready, 실패 = failed, 이상 탐지 = anomalous true,
 * 마지막 실행 = max(decided_at), 완료 시각 p95 = decided_at − evidence.window.watermarkAt(ms). 미판정 사유 = cause(failure는 failure_code).
 * 기간 = decided_at [from, until). decided_at 색인이 없어 판정 표를 훑는다(PROCESS 판정 집계와 같음 — 행 수 = 키 수 × 1,440/일).
 */
export const TREND_STATUS_SQL = `WITH t AS MATERIALIZED (
    SELECT d.method_id,lower(d.model_version_id::text) AS version,d.status,d.anomalous,d.decided_at,
      CASE WHEN d.cause='failure' THEN coalesce(d.failure_code,'failure') ELSE d.cause END AS cause,
      extract(epoch FROM d.decided_at-${EVIDENCE_TIME(`d.evidence->'window'->'watermarkAt'`)})*1000 AS elapsed
    FROM run_trend_decisions d WHERE d.decided_at>=$1 AND d.decided_at<$2 AND d.model_version_id=ANY($3::uuid[])
  ), stats AS (
    SELECT method_id AS "methodId",version AS "modelVersionId",count(*)::int AS runs,count(*) FILTER (WHERE status='succeeded')::int AS succeeded,
      count(*) FILTER (WHERE status='not_ready')::int AS "notReady",count(*) FILTER (WHERE status='failed')::int AS failed,
      count(*) FILTER (WHERE anomalous IS TRUE)::int AS anomalous,0 AS timeouts,
      ${ISO('max(decided_at)')} AS "lastRunAt",percentile_cont(0.95) WITHIN GROUP (ORDER BY elapsed) AS "elapsedP95Ms"
    FROM t GROUP BY 1,2
  ), causes AS (
    SELECT method_id AS "methodId",version AS "modelVersionId",coalesce(cause,'unknown') AS cause,count(*)::int AS count
    FROM t WHERE status IN ('not_ready','failed') GROUP BY 1,2,3
  )
  SELECT (SELECT coalesce(json_agg(stats),'[]') FROM stats) AS stats,(SELECT coalesce(json_agg(causes ORDER BY count DESC,cause),'[]') FROM causes) AS causes`;
