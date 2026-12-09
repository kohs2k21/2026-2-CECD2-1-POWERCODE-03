import { decisionSignalUnknownSql, decisionSignalYesSql } from './decisionSignal.js';

const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[1-8][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i;
const UTC_TIME = /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?Z$/;
export class ReportRequestError extends Error {
  constructor(readonly code: string) { super(code); }
}
export type ReportFilter = {
  sourceId: string; configVersionId?: string; from: string; until: string;
  timezone: string; scope: 'live' | 'replay'; limit: number; offset: number;
};
export function parseCandidateFilter(query: Record<string, unknown>) {
  if (Object.keys(query).some(key => !['sourceId','limit','cursor'].includes(key))) throw new ReportRequestError('unknown_report_filter');
  if (typeof query.sourceId !== 'string' || !UUID.test(query.sourceId)) throw new ReportRequestError('invalid_sourceId');
  let after: {createdAt:string;id:string} | null = null;
  if (query.cursor !== undefined) {
    try {
      if (typeof query.cursor !== 'string' || !/^[A-Za-z0-9_-]{1,256}$/.test(query.cursor)) throw new Error();
      after = JSON.parse(Buffer.from(query.cursor,'base64url').toString('utf8'));
      if (!after || Object.keys(after).sort().join(',') !== 'createdAt,id' || !time(after.createdAt) ||
          typeof after.id !== 'string' || !UUID.test(after.id)) throw new Error();
    } catch {throw new ReportRequestError('invalid_cursor');}
  }
  return {sourceId:query.sourceId,limit:pagination(query).limit,after};
}
function pagination(query: Record<string, unknown>) {
  const integers = {limit: 31, offset: 0};
  for (const key of ['limit','offset'] as const) {
    const value = query[key];
    if (value === undefined) continue;
    if (typeof value !== 'string' || !/^(0|[1-9]\d{0,4})$/.test(value) ||
        Number(value) > (key === 'limit' ? 100 : 10000) || (key === 'limit' && Number(value) === 0)) {
      throw new ReportRequestError(`invalid_${key}`);
    }
    integers[key] = Number(value);
  }
  return integers;
}
function time(value: unknown): value is string {
  if (typeof value !== 'string' || !UTC_TIME.test(value) || value.startsWith('0000-')) return false;
  const parsed = new Date(value);
  return Number.isFinite(parsed.getTime()) && parsed.toISOString().slice(0, 19) === value.slice(0, 19);
}
function microseconds(value: string): bigint {
  const fraction = value.slice(19,-1).replace(/^\./,'').padEnd(6,'0');
  return BigInt(Date.parse(value.slice(0,19)+'Z'))*1000n+BigInt(fraction);
}
// configVersionId를 주면 그 구성의 판정·작업만, 생략하면 원천 기준으로 구성과 무관하게 본다(v04 판정은 구성이 없다).
export function parseReportFilter(query: Record<string, unknown>, {requireConfig = false} = {}): ReportFilter {
  const permitted = ['sourceId','configVersionId','from','until','timezone','scope','limit','offset'];
  if (Object.keys(query).some(key => !permitted.includes(key))) throw new ReportRequestError('unknown_report_filter');
  for (const key of ['sourceId','configVersionId']) {
    if (key === 'configVersionId' && query[key] === undefined && !requireConfig) continue;
    if (typeof query[key] !== 'string' || !UUID.test(query[key] as string)) throw new ReportRequestError(`invalid_${key}`);
  }
  if (!time(query.from) || !time(query.until) || microseconds(query.from) >= microseconds(query.until) ||
      microseconds(query.until) - microseconds(query.from) > 31n * 86400000000n) throw new ReportRequestError('invalid_report_period');
  if (query.scope !== 'live' && query.scope !== 'replay') throw new ReportRequestError('invalid_report_scope');
  if (typeof query.timezone !== 'string' || query.timezone.length > 64 ||
      !/^[A-Za-z_]+(?:\/[A-Za-z_+\-0-9]+){0,2}$/.test(query.timezone)) throw new ReportRequestError('invalid_report_timezone');
  try { new Intl.DateTimeFormat('en', { timeZone: query.timezone }); }
  catch { throw new ReportRequestError('invalid_report_timezone'); }
  return {...query, ...pagination(query)} as ReportFilter;
}
export function reportParameters(filter: ReportFilter): unknown[] {
  return [filter.sourceId, filter.configVersionId ?? null, filter.from, filter.until, filter.timezone, filter.scope, filter.limit, filter.offset];
}

// Origin is authoritative for switchable sources; older unknown sources are never called live.
export const SCOPED_OBSERVATIONS = `WITH parameters AS (
 SELECT $1::uuid AS source_id,$2::uuid AS config_id,$3::timestamptz AS report_from,
 $4::timestamptz AS report_until,$5::text AS timezone,$6::text AS scope
), scoped AS (
 SELECT o.*, CASE WHEN i.mode='api' THEN 'live' WHEN i.mode='csv' THEN 'replay'
   WHEN s.ingestion_method='customer-api' THEN 'live'
   WHEN s.ingestion_method IN ('demo-replay','csv-replay-v1') THEN 'replay' ELSE 'unknown' END AS report_scope
 FROM data_observations o JOIN ops_sources s ON s.id=o.source_id
 LEFT JOIN data_input_origins i ON i.observation_id=o.id
 WHERE o.source_id=$1 AND o.layer='P' AND o.persisted_at<$4::timestamptz
), ranked AS (
 SELECT o.*,row_number() OVER(PARTITION BY execution_id ORDER BY revision_no DESC,persisted_at DESC,id DESC) AS rank
 FROM scoped o WHERE execution_id IS NOT NULL AND report_scope=$6
), latest AS (
 SELECT o.*,d.id AS decision_id,d.status AS decision_status,d.rule_status,d.ml_status,d.evidence,d.decided_at,
 d.source_latency_ms,d.latency_status
 FROM ranked o LEFT JOIN LATERAL (
  SELECT d.* FROM run_process_decisions d WHERE d.process_observation_id=o.id AND ($2::uuid IS NULL OR d.config_version_id=$2)
   AND d.decided_at<$4::timestamptz ORDER BY d.decided_at DESC,d.id DESC LIMIT 1
 ) d ON true WHERE o.rank=1
), cohort AS (SELECT * FROM latest WHERE decided_at >= $3::timestamptz)
`;

export const OPERATIONAL_SQL = `${SCOPED_OBSERVATIONS}, days AS (
 SELECT day::date::text AS day FROM generate_series(($3::timestamptz AT TIME ZONE $5)::date,
 (($4::timestamptz-interval '1 microsecond') AT TIME ZONE $5)::date,interval '1 day') day
), counts AS (
 SELECT (decided_at AT TIME ZONE $5)::date::text AS day,count(*)::integer AS total,
 count(*) FILTER(WHERE decision_status<>'unavailable' AND
   (evidence->'anomalous'='true'::jsonb OR (decision_status='complete' AND evidence->'anomalous'='false'::jsonb)))::integer AS decidable,
 count(*) FILTER(WHERE decision_status<>'unavailable' AND evidence->'anomalous'='true'::jsonb)::integer AS alarms,
 count(*) FILTER(WHERE rule_status='failed' OR ml_status='failed')::integer AS failed,
 max(decided_at) AS last_processed_at
 FROM cohort GROUP BY 1
), pending AS (
 SELECT (persisted_at AT TIME ZONE $5)::date::text AS day,count(*)::integer AS pending
 FROM latest WHERE decision_id IS NULL AND persisted_at >= $3::timestamptz GROUP BY 1
), pairs AS (
 SELECT (c.decided_at AT TIME ZONE $5)::date::text AS day,path,
 count(*) FILTER(WHERE comparable)::integer AS comparable,
 count(*) FILTER(WHERE comparable AND rule_hit AND ml_hit)::integer AS both_count,
 count(*) FILTER(WHERE comparable AND rule_hit AND NOT ml_hit)::integer AS rule_only,
 count(*) FILTER(WHERE comparable AND NOT rule_hit AND ml_hit)::integer AS ml_only,
 count(*) FILTER(WHERE comparable AND NOT rule_hit AND NOT ml_hit)::integer AS neither,
 count(*) FILTER(WHERE path='sr' AND c.evidence#>'{checkers,sr,evidence}' @> '[{"reason":"sr_experiment_pending"}]'::jsonb)::integer AS sr_pending
 FROM cohort c CROSS JOIN (VALUES ('hr'),('sr')) p(path)
 CROSS JOIN LATERAL (SELECT
  c.evidence#>ARRAY['checkers',path,'status']='"succeeded"'::jsonb AND
  c.evidence#>'{checkers,ml,status}'='"succeeded"'::jsonb AND
  jsonb_typeof(c.evidence#>ARRAY['checkers',path,'anomalous'])='boolean' AND
  jsonb_typeof(c.evidence#>'{checkers,ml,anomalous}')='boolean' AS comparable,
  c.evidence#>ARRAY['checkers',path,'anomalous']='true'::jsonb AS rule_hit,
  c.evidence#>'{checkers,ml,anomalous}'='true'::jsonb AS ml_hit) flags
 GROUP BY 1,2
)
SELECT days.day,coalesce(c.total,0) AS total,coalesce(c.decidable,0) AS decidable,
 coalesce(c.alarms,0) AS alarms,coalesce(c.failed,0) AS failed,c.last_processed_at AS "lastProcessedAt",
 coalesce(p.pending,0) AS pending,
 (SELECT jsonb_object_agg(path,jsonb_build_object('comparable',comparable,'both',both_count,'ruleOnly',rule_only,
  'mlOnly',ml_only,'neither',neither,'srPending',sr_pending)) FROM pairs WHERE pairs.day=days.day) AS comparisons,
 (SELECT count(*)::integer FROM days) AS "totalDays"
 FROM days LEFT JOIN counts c USING(day) LEFT JOIN pending p USING(day)
 ORDER BY days.day LIMIT $7 OFFSET $8`;

/** SCOPED_OBSERVATIONS의 report_scope 식(같은 글자). `i` = data_input_origins, `s` = ops_sources 별칭. */
const reportScopeSql = (i: string, s: string) => `CASE WHEN ${i}.mode='api' THEN 'live' WHEN ${i}.mode='csv' THEN 'replay'
   WHEN ${s}.ingestion_method='customer-api' THEN 'live'
   WHEN ${s}.ingestion_method IN ('demo-replay','csv-replay-v1') THEN 'replay' ELSE 'unknown' END`;
/**
 * Daily decision count, decidable and alarm counts (GET /api/operations/decision-trend), live and replay scopes of one source summed
 * (unknown-scope observations excluded). $1 source, $2 config (NULL = any), $3 from, $4 until (cutoff), $5 timezone.
 * Same population as SCOPED_OBSERVATIONS `cohort` per scope: per scope and execution the latest revision persisted before the cutoff
 * (row_number over revision_no, persisted_at, id descending), its latest decision before the cutoff (decided_at, id descending,
 * same config filter), counted when that decision falls in [from, until). The ranking is per execution within one scope, as there.
 * Only the starting point differs, so the rows read follow the decisions in the period (038 decided index), not the source's history:
 * - win: per observation the latest decision in [from, until). A later decision before the cutoff is also in the period (it is later than
 *   one that is >= from), so this is the latest decision before the cutoff exactly when that one falls in the period.
 * - ranked: SCOPED_OBSERVATIONS scoped/ranked restricted to the executions of those observations (whole partitions, so the ranks agree).
 * Signal sets come from the 038 partial indexes (decisionSignal.ts) instead of decompressing evidence: alarms = yes,
 * decidable = yes + no = not unknown — the same count filters as OPERATIONAL_SQL counts. The sets are tested with uncorrelated IN
 * (one hash per set) rather than joins: the cohort row estimate is poor and joins turned into per-row lookups.
 */
export const DECISION_TREND_SQL = `WITH win AS (
 SELECT DISTINCT ON (d.process_observation_id) d.id,d.process_observation_id,d.decided_at FROM run_process_decisions d
 WHERE d.decided_at>=$3::timestamptz AND d.decided_at<$4::timestamptz AND ($2::uuid IS NULL OR d.config_version_id=$2)
 ORDER BY d.process_observation_id,d.decided_at DESC,d.id DESC
), obs AS (
 SELECT w.id AS decision_id,w.decided_at,o.id,o.execution_id FROM win w JOIN data_observations o ON o.id=w.process_observation_id
 WHERE o.source_id=$1 AND o.layer='P' AND o.persisted_at<$4::timestamptz AND o.execution_id IS NOT NULL
), ranked AS (
 SELECT r.id,r.report_scope,row_number() OVER(PARTITION BY r.execution_id,r.report_scope ORDER BY r.revision_no DESC,r.persisted_at DESC,r.id DESC) AS rank
 FROM (SELECT o.id,o.execution_id,o.revision_no,o.persisted_at,${reportScopeSql('i', 's')} AS report_scope
  FROM data_observations o JOIN ops_sources s ON s.id=o.source_id LEFT JOIN data_input_origins i ON i.observation_id=o.id
  WHERE o.source_id=$1 AND o.layer='P' AND o.persisted_at<$4::timestamptz AND o.execution_id IN (SELECT execution_id FROM obs)) r
), cohort AS (
 SELECT obs.decision_id,obs.decided_at FROM obs JOIN ranked r ON r.id=obs.id AND r.rank=1 AND r.report_scope IN ('live','replay')
), yes AS (
 SELECT y.id FROM run_process_decisions y WHERE ${decisionSignalYesSql('y')}
  AND y.decided_at>=$3::timestamptz AND y.decided_at<$4::timestamptz
), unknown AS (
 SELECT u.id FROM run_process_decisions u WHERE ${decisionSignalUnknownSql('u')}
  AND u.decided_at>=$3::timestamptz AND u.decided_at<$4::timestamptz
)
SELECT (c.decided_at AT TIME ZONE $5)::date::text AS day,count(*)::integer AS total,
 count(*) FILTER(WHERE NOT (c.decision_id IN (SELECT id FROM unknown)))::integer AS decidable,
 count(*) FILTER(WHERE c.decision_id IN (SELECT id FROM yes))::integer AS alarms
 FROM cohort c GROUP BY 1`;

export const COVERAGE_SQL = `${SCOPED_OBSERVATIONS}
SELECT count(*) FILTER(WHERE report_scope='unknown')::integer AS "unknownScopeObservations",
 count(*) FILTER(WHERE report_scope=$6 AND execution_id IS NULL)::integer AS "missingIdentityObservations"
 FROM scoped WHERE persisted_at >= $3::timestamptz`;

export const COHORT_SUMMARY_SQL = `${SCOPED_OBSERVATIONS}
SELECT count(*)::integer AS "decisionCount",
 (($4::timestamptz-interval '1 microsecond') AT TIME ZONE $5)::date-($3::timestamptz AT TIME ZONE $5)::date+1 AS "totalDays"
 FROM cohort`;

export const BACKLOG_SQL = `${SCOPED_OBSERVATIONS}
SELECT count(*)::integer AS targets,
 count(*) FILTER(WHERE j.status='queued')::integer AS queued,
 count(*) FILTER(WHERE j.status='running')::integer AS running,
 count(*) FILTER(WHERE j.status='failed' AND j.finished_at >= $3::timestamptz AND j.finished_at < $4::timestamptz)::integer AS failed,
 extract(epoch FROM clock_timestamp()-min(j.created_at) FILTER(WHERE j.status IN ('queued','running'))) AS "oldestWaitSeconds"
 FROM run_jobs j JOIN run_input_manifests m ON m.id=j.input_manifest_id JOIN scoped o ON o.id=m.process_observation_id
 WHERE j.kind='detect' AND ($2::uuid IS NULL OR j.input_config_version_id=$2) AND o.report_scope=$6`;

// Reconstructs open detect jobs at min(cutoff, now) from job and attempt intervals.
// Queued and blocked are not distinguishable historically, so both count as waiting.
// An attempt ends at its finish or lease expiry, whichever is first: a crashed worker's
// unreaped 'running' attempt stops counting once its lease lapsed (live leases exceed now).
export const BACKLOG_AT_CUTOFF_SQL = `${SCOPED_OBSERVATIONS}, as_of AS (SELECT least($4::timestamptz, clock_timestamp()) AS at),
open_jobs AS (
 SELECT j.created_at, EXISTS(SELECT 1 FROM run_job_attempts a WHERE a.job_id=j.id AND a.started_at<=t.at AND
   least(coalesce(a.finished_at,'infinity'::timestamptz),a.lease_until) > t.at) AS running
 FROM run_jobs j JOIN run_input_manifests m ON m.id=j.input_manifest_id JOIN scoped o ON o.id=m.process_observation_id CROSS JOIN as_of t
 WHERE j.kind='detect' AND ($2::uuid IS NULL OR j.input_config_version_id=$2) AND o.report_scope=$6
   AND j.created_at<=t.at AND (j.finished_at IS NULL OR j.finished_at>t.at)
)
SELECT (SELECT at FROM as_of) AS "asOf",
 count(*) FILTER(WHERE NOT running)::integer AS waiting,
 count(*) FILTER(WHERE running)::integer AS running,
 extract(epoch FROM (SELECT at FROM as_of)-min(created_at)) AS "oldestWaitSeconds"
 FROM open_jobs`;

export const COST_KEYS = ['totalMs','preprocessMs','trainMs','evaluationMs','inferenceMs','ruleMs','queueWaitMs','processRssBytes','throughput'];
export const COST_VALUE_SQL = `CASE WHEN jsonb_typeof(m.value->'value')='number' THEN
 CASE WHEN (m.value->>'value')::numeric BETWEEN 0 AND '1e100'::numeric THEN (m.value->>'value')::double precision END END`;
export const DETECTOR_COST_SQL = `${SCOPED_OBSERVATIONS}
SELECT m.key,count(*)::integer AS samples,sum(sample.value) AS sum,
 percentile_cont(.5) WITHIN GROUP(ORDER BY sample.value) AS p50,
 percentile_cont(.95) WITHIN GROUP(ORDER BY sample.value) AS p95,
 (SELECT count(*)::integer FROM cohort) AS total
 FROM cohort c CROSS JOIN LATERAL jsonb_each(CASE WHEN jsonb_typeof(c.evidence#>'{telemetry,metrics}')='object'
 THEN c.evidence#>'{telemetry,metrics}' ELSE '{}'::jsonb END) m
 CROSS JOIN LATERAL (SELECT ${COST_VALUE_SQL} AS value) sample
 WHERE c.evidence#>>'{telemetry,metricVersion}'='execution-cost-v1' AND c.evidence#>>'{telemetry,status}'='measured'
 AND m.key=ANY($7::text[]) AND sample.value IS NOT NULL
 AND m.value->>'unit'=CASE WHEN m.key='processRssBytes' THEN 'bytes' WHEN m.key='throughput' THEN 'rows/s' ELSE 'ms' END
 GROUP BY m.key`;

export function measurement(value: number | null, unit: string, numerator: number | null,
  denominator: number | null, coverage: number | null, reason: string | null = null) {
  return {status: value === null ? 'unavailable' : 'measured', value, unit, numerator, denominator, coverage, reason};
}
export function dailyReport(row: Record<string, any>) {
  const total = row.total, decidable = row.decidable, alarms = row.alarms;
  const count = (n: number) => measurement(total ? n : null, 'process', total ? n : null, total, total ? 1 : null, total ? null : 'no_targets');
  const comparison = (path: string) => {
    const pair = row.comparisons?.[path], available = pair?.comparable ?? 0;
    // Same code as the offline evaluation when every SR checker reports the pending experiment.
    const missing = path === 'sr' && total && pair?.srPending === total ? 'sr_experiment_pending' : 'checker_evidence_unavailable';
    const reason = !total ? 'no_targets' : !available ? missing : null;
    return {total, comparable: available, unavailable: total - available, coverage: total ? available / total : null,
      both: measurement(available ? pair.both : null, 'process', available ? pair.both : null, available, total ? available / total : null, reason),
      ruleOnly: measurement(available ? pair.ruleOnly : null, 'process', available ? pair.ruleOnly : null, available, total ? available / total : null, reason),
      mlOnly: measurement(available ? pair.mlOnly : null, 'process', available ? pair.mlOnly : null, available, total ? available / total : null, reason),
      neither: measurement(available ? pair.neither : null, 'process', available ? pair.neither : null, available, total ? available / total : null, reason)};
  };
  return {day: row.day, processCount: count(total), alarmProcessCount: count(alarms),
    alarmRatio: measurement(decidable ? alarms / decidable : null, 'ratio', alarms, decidable, total ? decidable / total : null,
      !total ? 'no_targets' : !decidable ? 'no_decidable_processes' : null),
    unavailableRate: measurement(total ? (total - decidable) / total : null, 'ratio', total ? total - decidable : null, total,
      total ? 1 : null, total ? null : 'no_targets'),
    failedProcessCount: count(row.failed), lastProcessedAt: row.lastProcessedAt,
    // The pending query always counts its population, so zero is an observed value.
    pendingArrivalCount: typeof row.pending === 'number' ? measurement(row.pending, 'process', row.pending, null, 1)
      : measurement(null, 'process', null, null, null, 'pending_count_unavailable'),
    comparisons: {hrMl: comparison('hr'), srMl: comparison('sr')}};
}
export function costReport(rows: Record<string, any>[], total: number, keys = COST_KEYS) {
  return Object.fromEntries(keys.map(key => {
    const row = rows.find(item => item.key === key), samples = row?.samples ?? 0;
    const unit = key === 'processRssBytes' ? 'bytes' : key === 'throughput' ? 'rows/s' : 'ms';
    const reason = !total ? 'no_targets' : !samples ? 'telemetry_unavailable' : null;
    const metric = (value: number | null) => measurement(value, unit, null, samples, total ? samples / total : null, reason);
    return [key, {samples, targets: total, sum: ['processRssBytes','throughput'].includes(key) ? undefined : metric(row ? Number(row.sum) : null),
      p50: metric(row ? Number(row.p50) : null), p95: metric(row ? Number(row.p95) : null)}];
  }));
}
export const DETECTOR_COST_KEYS = COST_KEYS.filter(key => !['trainMs','evaluationMs'].includes(key));
