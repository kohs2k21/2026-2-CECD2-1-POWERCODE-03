import type { Pool, PoolClient } from 'pg';
import { ML_METHODS, executableInFrame, frameOfMethod, mlMethod, modelKeyOf, type ModelFrame } from '../ruleset/methodCatalog.js';
import { realCalendarTime } from '../ruleset/thresholdStats.js';
import { activeContext, recommendationState, type ActiveContext } from './comparisonEvaluation.js';
import { ACTIVATABLE_SCHEMA_VERSIONS } from './activeModelSet.js';

/**
 * 모델 버전 조회 GET /api/configurations·GET /api/configurations/:id(model-version.md 조회). 저장된 구성을 바꾸지 않고 응답만 만든다.
 * schemaVersion 1·2 행은 v1·v2 투영을 쓰고, v3 행(새 학습)은 spec 값을 읽는다. `executable`은 저장하지 않고 응답 시 카탈로그로 계산한다.
 * 운영 적용 가능 판단(`applicationEligibility`)은 활성 집합 gate와 같이 schemaVersion 1·2·3 밖이면 적격으로 표시하지 않는다.
 */
const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[1-8][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i;
const UTC_MICROSECONDS = /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{6}Z$/;
const DEFAULT_LIMIT = 50;

export class ConfigurationQueryError extends Error {
  constructor(readonly code: string) { super(code); }
}

export type ConfigurationQuery = {
  sourceId: string | null; limit: number; after: { createdAt: string; id: string } | null;
  createdFrom: 'train' | 'compose' | null; modelKey: string | null; executable: boolean | null; active: boolean | null;
};

function parseCursor(value: unknown): ConfigurationQuery['after'] {
  try {
    if (typeof value !== 'string' || !/^[A-Za-z0-9_-]{1,256}$/.test(value)) throw new Error();
    const after = JSON.parse(Buffer.from(value, 'base64url').toString('utf8'));
    if (!after || Object.keys(after).sort().join(',') !== 'createdAt,id' || typeof after.createdAt !== 'string' || !UTC_MICROSECONDS.test(after.createdAt) || !realCalendarTime(after.createdAt) ||
        typeof after.id !== 'string' || !UUID.test(after.id)) throw new Error();
    return after;
  } catch { throw new ConfigurationQueryError('invalid_cursor'); }
}

export function parseConfigurationQuery(query: Record<string, unknown>): ConfigurationQuery {
  if (Object.keys(query).some((key) => !['sourceId', 'limit', 'cursor', 'createdFrom', 'modelKey', 'executable', 'active'].includes(key))) throw new ConfigurationQueryError('unknown_configuration_filter');
  const { sourceId, limit, cursor, createdFrom, modelKey, executable, active } = query;
  if (sourceId !== undefined && (typeof sourceId !== 'string' || !UUID.test(sourceId))) throw new ConfigurationQueryError('invalid_source_id');
  if (limit !== undefined && (typeof limit !== 'string' || !/^[1-9]\d{0,2}$/.test(limit) || Number(limit) > 100)) throw new ConfigurationQueryError('invalid_limit');
  if (createdFrom !== undefined && createdFrom !== 'train' && createdFrom !== 'compose') throw new ConfigurationQueryError('invalid_created_from');
  if (modelKey !== undefined && (typeof modelKey !== 'string' || !/^[a-z][a-z0-9_-]{1,63}$/.test(modelKey))) throw new ConfigurationQueryError('invalid_model_key');
  if (executable !== undefined && executable !== 'true' && executable !== 'false') throw new ConfigurationQueryError('invalid_executable');
  if (active !== undefined && active !== 'true' && active !== 'false') throw new ConfigurationQueryError('invalid_active');
  return {
    sourceId: sourceId === undefined ? null : (sourceId as string).toLowerCase(), limit: limit === undefined ? DEFAULT_LIMIT : Number(limit),
    after: cursor === undefined ? null : parseCursor(cursor), createdFrom: (createdFrom as ConfigurationQuery['createdFrom']) ?? null,
    modelKey: (modelKey as string | undefined) ?? null, executable: executable === undefined ? null : executable === 'true',
    active: active === undefined ? null : active === 'true',
  };
}

type Spec = Record<string, any>;
type ActiveSince = { revision: number; at: string };
/** 운영 중인 버전 → 포함된 시점. */
export type ActiveState = Map<string, ActiveSince>;

/**
 * 활성 집합(ops_active_model_set_revisions)이 정본이다(v04 판정이 시도마다 읽는 집합). 활성 집합 저장 경로(운영 설정 하위 7)가 생겨
 * v1·v2 운영의 ops_system_state 단일 구성은 운영 중으로 보지 않는다(교체·복원 화면의 기준과 같게).
 */
export async function readActiveState(db: Pick<PoolClient, 'query'>): Promise<ActiveState> {
  const { rows: [set] } = await db.query<{ revision: string; models: { configVersionId: string; activatedAtRevision: number }[] }>(
    'SELECT active_model_set_revision AS revision,active_models AS models FROM ops_operational_state');
  if (!set) throw new Error('active_model_set_missing');
  const models = set.models ?? [];
  const revisions = await db.query<{ revision: string; at: string }>(
    `SELECT revision,to_char(changed_at AT TIME ZONE 'UTC','YYYY-MM-DD"T"HH24:MI:SS.MS"Z"') AS at FROM ops_active_model_set_revisions WHERE revision=ANY($1::bigint[])`,
    [models.map((model) => model.activatedAtRevision)]);
  const changedAt = new Map(revisions.rows.map((row) => [Number(row.revision), row.at]));
  return new Map(models.map((model) => [model.configVersionId, { revision: model.activatedAtRevision, at: changedAt.get(model.activatedAtRevision) ?? '' }]));
}

/** 카탈로그 기준 방법 상태(실행 가능 여부는 저장값이 아니라 지금 카탈로그). 카탈로그에 없는 키는 실행 불가다. */
const methodState = (modelKey: string, enabled: boolean) => {
  const method = mlMethod(modelKey);
  const frame = frameOfMethod(method);
  return {
    methodId: `ml:${modelKey}`, kind: 'ml', enabled, status: method?.status ?? 'unknown',
    executable: method?.executable ?? { process: false, window: false, trend: false },
    // 실행 불가 사유는 그 방법의 틀 키(행 process, 시계열 trend).
    executableReason: method ? ((frame === 'trend' ? method.executableReason?.trend : method.executableReason?.process) ?? null) : 'method_not_in_catalog',
    inFrame: executableInFrame(method),
  };
};
type MethodState = ReturnType<typeof methodState>;
const v3 = (spec: Spec) => spec.schemaVersion === 3;
const requestedMode = (spec: Spec): string | null =>
  v3(spec) ? 'ml' : spec.schemaVersion === 1 || spec.schemaVersion === 2 ? (spec.detectionPolicy?.mode ?? 'parallel') : null;
const specMethods = (spec: Spec, modelKeys: string[]): MethodState[] =>
  v3(spec) && Array.isArray(spec.methods)
    ? spec.methods.map((item: Spec) => methodState(String(item.methodId).slice(3), item.enabled === true))
    : modelKeys.map((key) => methodState(key, true));

type TrainInput = { from?: unknown; until?: unknown } | null;
function trainingSelection(spec: Spec, input: TrainInput) {
  const selection = spec.trainingSelection ?? {};
  if (v3(spec)) return { ...selection, excludedIntervalCount: selection.excludedIntervalCount ?? 0 };
  const known = typeof input?.from === 'string' && typeof input?.until === 'string';
  return { ...selection, trainingPeriod: known ? { from: input!.from, until: input!.until, timeBasis: 'persisted_at' } : null, excludedIntervalCount: 0 };
}
function operationalEligibility(spec: Spec) {
  if (spec.operationalEligibility) return { eligible: spec.operationalEligibility.eligible === true, reason: spec.operationalEligibility.reason ?? null };
  return spec.preparedDatasetId ? { eligible: false, reason: 'prepared_detector_reproduction_unverified' } : { eligible: true, reason: null };
}

type StoredSummary = { featureNames?: unknown; parameters?: unknown; thresholdValue?: unknown; frame?: unknown; windowSpec?: unknown; keyCount?: unknown };
/**
 * 목록의 입력 변수·학습 파라미터·판정선 요약. 저장된 값만 쓰고 없으면 null이다(#111 이전 v1·v2 행은 파라미터가 없다). 모델 없는 구성은 요약 자체가 null.
 * v3 파라미터는 spec의 `methods[0].parameters`가 정본이다. 시계열 버전은 `window{lookbackMinutes, binMinutes, keyCount}`를 더한다(행 버전은 없음).
 */
function modelSummary(spec: Spec, stored: StoredSummary | null) {
  if (!stored) return null;
  const parameters = (v3(spec) ? spec.methods?.[0]?.parameters : undefined) ?? stored.parameters ?? null;
  const window = stored.windowSpec && typeof stored.windowSpec === 'object' ? stored.windowSpec as Record<string, unknown> : null;
  const count = (value: unknown) => (Number.isInteger(value) ? value as number : null);
  return {
    featureCount: Array.isArray(stored.featureNames) ? stored.featureNames.length : null, parameters,
    thresholdValue: typeof stored.thresholdValue === 'string' ? stored.thresholdValue : null,
    ...(stored.frame === 'trend' ? { window: { lookbackMinutes: count(window?.lookbackMinutes), binMinutes: count(window?.binMinutes), keyCount: count(stored.keyCount) } } : {}),
  };
}
/** 버전의 틀: 버전 행 `training_settings.frame`(없으면 row — model-version.md "두 틀" 절). 모델 없는 구성은 null. */
function versionFrame(stored: StoredSummary | null): ModelFrame | null {
  if (!stored) return null;
  return stored.frame === 'trend' ? 'trend' : 'row';
}
/** 시계열 버전은 비교를 접수하지 않고 학습 뒤 자동 비교도 생략한다(config-comparison-evaluation.md "두 틀 단위 비교" 절). */
export const TREND_COMPARISON_SKIPPED = {
  comparisonJobId: null, evaluationSetId: null, status: 'skipped', completedAt: null, auto: true,
  reason: 'comparison_frame_unsupported:trend', recommendation: null,
} as const;

/** 그 버전이 항목(기준 운영 버전 포함)인 가장 최근 비교 작업. 없으면 null. */
type StoredComparison = {
  jobId: string; jobStatus: string; comparisonStatus: string | null; evaluationSetId: string | null; completedAt: string | null;
  idempotencyKey: string | null; recommendations: unknown;
};
export type VersionRow = {
  id: string; sourceId: string; spec: Spec; contentHash: string; createdAt: string | Date; modelKeys: string[]; modelSummary: StoredSummary | null;
  trainJobId: string | null; trainInput: TrainInput; latestEvaluation: Record<string, unknown> | null;
  eligibleEvaluationId: string | null; unavailableEvaluation: boolean; latestComparison?: StoredComparison | null;
};

/** 자동 비교 평가 작업의 멱등키 형식(queues.md 자동 비교 평가: `auto-compare:<configVersionId>:<evaluationSetId>`). */
const AUTO_COMPARE_KEY = 'auto-compare:';
/**
 * `latestComparison`(model-version.md 조회 절): 상태는 비교 목록과 같은 규칙(묶음이 있으면 그 값, 없으면 작업 상태).
 * `recommendation`은 저장된 추천 중 이 버전의 `modelKey` 항목이고 상태는 조회 때 파생한다. 추천이 없으면(v1 `not_implemented_v1`) null.
 */
function latestComparisonOf(stored: StoredComparison | null | undefined, modelKey: string | null, context: ActiveContext | null) {
  if (!stored) return null;
  const rec = Array.isArray(stored.recommendations) && modelKey
    ? (stored.recommendations as Record<string, any>[]).find((item) => item?.modelKey === modelKey) ?? null : null;
  return {
    comparisonJobId: stored.jobId, evaluationSetId: stored.evaluationSetId, status: stored.comparisonStatus ?? stored.jobStatus, completedAt: stored.completedAt,
    auto: typeof stored.idempotencyKey === 'string' && stored.idempotencyKey.startsWith(AUTO_COMPARE_KEY),
    recommendation: rec && context && stored.evaluationSetId
      ? { modelKey: rec.modelKey, targetVersionId: rec.targetVersionId ?? null, state: recommendationState(rec, context, stored.evaluationSetId) } : null,
  };
}
/** 추천이 저장된 비교가 있을 때만 운영 상태를 읽는다(v1은 추천이 없어 읽지 않는다). */
async function comparisonContext(db: Pick<PoolClient, 'query'>, rows: VersionRow[]) {
  const sets = rows.filter((row) => Array.isArray(row.latestComparison?.recommendations)).map((row) => row.latestComparison!.evaluationSetId).filter((id): id is string => typeof id === 'string' && UUID.test(id));
  return sets.length ? activeContext(db, [...new Set(sets)]) : null;
}

/** 목록·상세 공통 투영(model-version.md 조회 절). */
export function projectVersion(row: VersionRow, active: ActiveState, comparisons: ActiveContext | null = null) {
  const { spec } = row;
  const methods = specMethods(spec, row.modelKeys);
  const executable = methods.length > 0 && methods.every((method) => !method.enabled || method.inFrame);
  const operational = operationalEligibility(spec);
  const applicationEligibility =
    !ACTIVATABLE_SCHEMA_VERSIONS.includes(spec.schemaVersion) ? { eligible: false, evaluationId: null, reason: 'config_schema_not_supported_yet' }
    : !operational.eligible ? { eligible: false, evaluationId: null, reason: 'operational_ineligible' }
      : !executable ? { eligible: false, evaluationId: null, reason: 'not_executable' }
        : row.eligibleEvaluationId ? { eligible: true, evaluationId: row.eligibleEvaluationId, reason: null }
          : { eligible: false, evaluationId: null, reason: row.unavailableEvaluation ? 'method_results_unavailable' : 'no_eligible_evaluation' };
  const since = active.get(row.id) ?? null;
  const modelKey = methods[0]?.methodId.slice(3) ?? null;
  const frame = versionFrame(row.modelSummary);
  return {
    id: row.id, sourceId: row.sourceId, schemaVersion: spec.schemaVersion ?? null, displayName: spec.displayName ?? null, contentHash: row.contentHash,
    contentHashVersion: spec.contentHashVersion ?? 1, createdAt: row.createdAt, requestedMode: requestedMode(spec), modelKey, frame,
    featureSetId: spec.featureSetId ?? null,
    active: since !== null, activeSince: since,
    createdFrom: spec.createdFrom ?? { kind: 'train', trainJobId: row.trainJobId, recommendationJobId: null },
    executable, methods: methods.map(({ inFrame: _inFrame, ...method }) => method),
    trainingSelection: trainingSelection(spec, row.trainInput), operationalEligibility: operational, applicationEligibility,
    modelSummary: modelSummary(spec, row.modelSummary), latestEvaluation: row.latestEvaluation,
    latestComparison: frame === 'trend' ? { ...TREND_COMPARISON_SKIPPED } : latestComparisonOf(row.latestComparison, modelKey, comparisons),
    ...(v3(spec) ? {} : { legacyRules: { statusRule: spec.statusRulePolicy !== undefined, ruleVersionIds: spec.ruleVersionIds ?? [] } }),
  };
}

const VERSION_COLUMNS = `c.id,c.source_id AS "sourceId",c.configuration_spec AS spec,c.content_hash AS "contentHash",c.created_at AS "createdAt",
  to_char(c.created_at AT TIME ZONE 'UTC','YYYY-MM-DD"T"HH24:MI:SS.US"Z"') AS "cursorCreatedAt",COALESCE(m.keys,'{}') AS "modelKeys",m.summary AS "modelSummary",
  j.id AS "trainJobId",j.input_spec AS "trainInput",e.summary AS "latestEvaluation",g.id AS "eligibleEvaluationId",COALESCE(u.found,false) AS "unavailableEvaluation",
  lc.summary AS "latestComparison"`;
const VERSION_JOINS = `LEFT JOIN LATERAL (SELECT array_agg(model_key ORDER BY model_key) AS keys,(array_agg(jsonb_build_object('featureNames',training_settings->'featureNames',
      'parameters',training_settings->'parameters','thresholdValue',threshold_spec->'value','frame',training_settings->'frame',
      'windowSpec',training_settings->'windowSpec','keyCount',training_settings->'keyCount') ORDER BY model_key))[1] AS summary
    FROM ml_config_models WHERE config_version_id=c.id) m ON true
  LEFT JOIN LATERAL (SELECT id,input_spec FROM run_jobs WHERE result_config_version_id=c.id AND kind='train' AND status='succeeded' ORDER BY finished_at DESC,id DESC LIMIT 1) j ON true
  LEFT JOIN LATERAL (SELECT jsonb_build_object('evaluationId',id,'snapshotId',snapshot_id,'purpose',purpose,'metricVersion',evaluation_spec_version,
      'applicability',applicability,'completedAt',completed_at,'populationCount',population_count,'scoredCount',scored_count,
      'unavailableCount',unavailable_count) AS summary
    FROM run_evaluations WHERE config_version_id=c.id ORDER BY completed_at DESC,id DESC LIMIT 1) e ON true
  LEFT JOIN LATERAL (SELECT x.id FROM run_evaluations x WHERE x.config_version_id=c.id AND x.purpose='validation' AND x.applicability='valid'
      AND x.scored_count>0 AND x.unavailable_count=0 AND NOT EXISTS(SELECT 1 FROM data_prepared_datasets d WHERE d.snapshot_id=x.snapshot_id)
    ORDER BY x.completed_at DESC,x.id DESC LIMIT 1) g ON true
  LEFT JOIN LATERAL (SELECT true AS found FROM run_evaluations x WHERE x.config_version_id=c.id AND x.purpose='validation' AND x.applicability='valid' AND x.unavailable_count>0 LIMIT 1) u ON true
  LEFT JOIN LATERAL (SELECT jsonb_build_object('jobId',cj.id::text,'jobStatus',cj.status::text,'comparisonStatus',cc.status,'evaluationSetId',cj.input_spec->>'evaluationSetId',
      'completedAt',to_char(COALESCE(cc.completed_at,cj.finished_at) AT TIME ZONE 'UTC','YYYY-MM-DD"T"HH24:MI:SS.US"Z"'),'idempotencyKey',cj.idempotency_key,
      'recommendations',cc.summary->'replacementRecommendations') AS summary
    FROM run_jobs cj LEFT JOIN run_config_comparisons cc ON cc.job_id=cj.id
    WHERE cj.kind='compare' AND cj.input_spec->'configVersionIds' @> jsonb_build_array(c.id::text)
    ORDER BY cj.created_at DESC,cj.id DESC LIMIT 1) lc ON true`;

async function readOnly<T>(pool: Pick<Pool, 'connect'>, read: (client: PoolClient) => Promise<T>): Promise<T> {
  const client = await pool.connect() as PoolClient;
  try {
    await client.query('BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY');
    const value = await read(client);
    await client.query('COMMIT');
    return value;
  } catch (error) {
    await client.query('ROLLBACK').catch(() => undefined);
    throw error;
  } finally {
    client.release();
  }
}

export function readConfigurations(pool: Pick<Pool, 'connect'>, query: ConfigurationQuery) {
  const runnable = ML_METHODS.filter(executableInFrame).map(modelKeyOf);
  return readOnly(pool, async (client) => {
    const active = await readActiveState(client);
    // 실행 가능 = 모델이 있고 전부 지금 카탈로그에서 실행 가능. v3 행의 모델도 ml_config_models 1행이라 같은 식이다.
    const { rows } = await client.query<VersionRow & { cursorCreatedAt: string }>(
      `SELECT ${VERSION_COLUMNS} FROM ml_config_versions c ${VERSION_JOINS}
       WHERE ($1::uuid IS NULL OR c.source_id=$1)
         AND ($2::timestamptz IS NULL OR (c.created_at,c.id)<($2::timestamptz,$3::uuid))
         AND ($4::text IS NULL OR COALESCE(c.configuration_spec->'createdFrom'->>'kind','train')=$4)
         AND ($5::text IS NULL OR $5=ANY(COALESCE(m.keys,'{}')))
         AND ($6::boolean IS NULL OR $6=(cardinality(COALESCE(m.keys,'{}'))>0 AND COALESCE(m.keys,'{}')<@$7::text[]))
         AND ($8::boolean IS NULL OR $8=(c.id=ANY($9::uuid[])))
       ORDER BY c.created_at DESC,c.id DESC LIMIT $10`,
      [query.sourceId, query.after?.createdAt ?? null, query.after?.id ?? null, query.createdFrom, query.modelKey, query.executable, runnable, query.active, [...active.keys()], query.limit + 1]);
    const page = rows.slice(0, query.limit);
    const hasMore = rows.length > query.limit, last = page.at(-1);
    const comparisons = await comparisonContext(client, page);
    return {
      items: page.map((row) => projectVersion(row, active, comparisons)),
      pagination: {
        limit: query.limit, hasMore,
        nextCursor: hasMore && last ? Buffer.from(JSON.stringify({ createdAt: last.cursorCreatedAt, id: last.id })).toString('base64url') : null,
      },
    };
  });
}

type ModelRow = {
  modelKey: string; featureSetId: string | null; modelArtifactId: string | null; fitArtifactId: string | null;
  adapterSpec: unknown; trainingSettings: Spec; thresholdSpec: unknown;
};

/** 상세의 `methods[]`: v3는 spec 그대로, v1·v2는 `training_settings`(#111 이전 행은 파라미터가 없어 null). */
function detailMethods(row: VersionRow, models: ModelRow[], base: ReturnType<typeof projectVersion>['methods']) {
  return base.map((method: { methodId: string }, index: number) => {
    const stored = v3(row.spec) ? row.spec.methods?.[index] : undefined;
    if (stored) return { ...stored, ...method };
    const model = models.find((item) => `ml:${item.modelKey}` === method.methodId);
    return {
      ...method, methodVersion: model?.trainingSettings?.methodVersion ?? null, featureSetId: model?.featureSetId ?? null, parameters: model?.trainingSettings?.parameters ?? null,
      artifacts: { candidateConfigVersionId: row.id, trainJobId: row.trainJobId, modelArtifactId: model?.modelArtifactId ?? null, fitArtifactId: model?.fitArtifactId ?? null },
    };
  });
}

/** 없으면 null. 기존 키(`configurationSpec` 등)는 유지하고 더한다. */
export function readConfiguration(pool: Pick<Pool, 'connect'>, id: string) {
  return readOnly(pool, async (client) => {
    const { rows: [row] } = await client.query<VersionRow>(`SELECT ${VERSION_COLUMNS} FROM ml_config_versions c ${VERSION_JOINS} WHERE c.id=$1`, [id]);
    if (!row) return null;
    const active = await readActiveState(client);
    const { rows: models } = await client.query<ModelRow>(
      `SELECT model_key AS "modelKey",feature_set_id AS "featureSetId",model_artifact_id AS "modelArtifactId",fit_artifact_id AS "fitArtifactId",
         adapter_spec AS "adapterSpec",training_settings AS "trainingSettings",threshold_spec AS "thresholdSpec"
       FROM ml_config_models WHERE config_version_id=$1 ORDER BY model_key`, [id]);
    const version = projectVersion(row, active, await comparisonContext(client, [row]));
    const rules = v3(row.spec) ? {} : {
      rules: (await client.query(`SELECT rule_version_id AS "ruleVersionId",evaluation_order AS "evaluationOrder" FROM ml_config_rules WHERE config_version_id=$1 ORDER BY evaluation_order`, [id])).rows,
    };
    return { ...version, configurationSpec: row.spec, methods: detailMethods(row, models, version.methods), models, ...rules };
  });
}
