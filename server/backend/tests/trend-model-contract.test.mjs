// 시계열 틀 모델(ml:trend-iforest) API 계약(model-version.md "시계열 모델" 절, config-comparison-evaluation.md "두 틀 단위 비교" 절). DB 없음.
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { executableInFrame, mlMethod } from '../dist/ruleset/methodCatalog.js';
import { TREND_COMPARISON_SKIPPED, projectVersion } from '../dist/services/configurationReadModel.js';
import { ComparisonError, enqueueComparison } from '../dist/services/comparisonEvaluation.js';
import { TREND_ALLOWED_LATENESS_SEC } from '../dist/services/activeModelSet.js';
// jobRoutes는 인증 설정을 불러오므로 시험용 값을 먼저 둔다(요청 파싱만 쓴다).
process.env.JWT_SECRET ??= 'qa-trend-model-contract-only';
const { JobRequestError, WINDOW_LOOKBACK_MINUTES, parseRequest, parseWindowSpec } = await import('../dist/routes/jobRoutes.js');

const SOURCE = '22222222-2222-4222-8222-222222222222';
const trendTrain = { kind: 'train', sourceId: SOURCE, from: '2026-09-30T15:00:00Z', until: '2026-10-31T15:00:00Z', modelKey: 'trend-iforest' };
const refused = (body, status, code) => assert.throws(() => parseRequest(body),
  (error) => error instanceof JobRequestError && error.status === status && error.code === code, JSON.stringify(body));

test('trend training: no featureSetId, windowSpec at top level, full spec in the job input', () => {
  const window = mlMethod('trend-iforest').inputRequirements.window;
  const fixed = { aggregationKey: window.aggregationKey, binMinutes: window.binMinutes, allowedLatenessSec: window.allowedLatenessSec, featureRecipe: window.featureRecipe };
  assert.deepEqual(WINDOW_LOOKBACK_MINUTES, window.lookbackMinutes, 'API values = catalog inputRequirements.window');
  assert.equal(window.allowedLatenessSec, TREND_ALLOWED_LATENESS_SEC);
  const input = parseRequest(trendTrain);
  assert.equal(input.featureSetId, undefined);
  assert.equal(input.modelKey, 'trend-iforest');
  assert.deepEqual(input.windowSpec, { ...fixed, lookbackMinutes: window.defaultLookbackMinutes });
  for (const lookback of [15, 30, 60]) assert.equal(parseRequest({ ...trendTrain, windowSpec: { lookbackMinutes: lookback } }).windowSpec.lookbackMinutes, lookback);
  assert.deepEqual(parseRequest({ ...trendTrain, windowSpec: { ...fixed, lookbackMinutes: 15 } }).windowSpec, { ...fixed, lookbackMinutes: 15 });
  assert.deepEqual(parseWindowSpec(null), { ...fixed, lookbackMinutes: 30 });
});
test('trend training refuses a feature set, other window values, and windowSpec on row models', () => {
  refused({ ...trendTrain, featureSetId: '33333333-3333-4333-8333-333333333333' }, 400, 'invalid_job_request');
  refused({ ...trendTrain, modelKey: 'eif', featureSetId: '33333333-3333-4333-8333-333333333333' }, 422, 'method_not_executable:ml:eif');
  for (const windowSpec of [{ lookbackMinutes: 45 }, { lookbackMinutes: '30' }, { lookbackMinutes: null }, { lookbackMinutes: 30.5 }, { lookbackMinutes: 120 }, { binMinutes: 5 }, { allowedLatenessSec: 60 },
    { featureRecipe: 'trend-features-v2' }, { aggregationKey: 'source' }, { timezone: 'UTC' }, [], 'x']) {
    refused({ ...trendTrain, windowSpec }, 400, 'invalid_job_request');
  }
  refused({ ...trendTrain, modelKey: 'iforest', featureSetId: '33333333-3333-4333-8333-333333333333', windowSpec: { lookbackMinutes: 30 } }, 400, 'invalid_job_request');
  refused({ kind: 'evaluate', sourceId: SOURCE, configVersionId: '11111111-1111-4111-8111-111111111111',
    snapshotId: '33333333-3333-4333-8333-333333333333', purpose: 'validation', windowSpec: {} }, 400, 'invalid_job_request');
  refused({ ...trendTrain, parameters: { thresholdPolicy: 'train-internal-p99-v1' } }, 422, 'method_parameters_invalid:ml:trend-iforest');
  refused({ ...trendTrain, detectionPolicy: { mode: 'ml_only', deadlineMs: 3000, combination: 'selected_path' } }, 400, 'invalid_detection_policy');
  assert.equal(executableInFrame(mlMethod('trend-iforest')), true);
  assert.equal(executableInFrame(mlMethod('eif')), false, 'a research trend method is not executable');
});

const trendRow = (overrides = {}) => ({
  id: '11111111-1111-4111-8111-111111111111', sourceId: SOURCE, contentHash: 'h', createdAt: '2026-11-01T00:00:00Z',
  spec: { schemaVersion: 3, contentHashVersion: 2, featureSetId: null, displayName: 'Isolation Forest 2026-10-01~2026-11-01',
    methods: [{ methodId: 'ml:trend-iforest', kind: 'ml', enabled: true, parameters: { n_estimators: 128 } }], trainingSelection: {} },
  modelKeys: ['trend-iforest'], trainJobId: null, trainInput: null,
  modelSummary: { featureNames: ['arrivals_w', 'arrivals_5', 'backlog_w', 'fail_rate_w', 'elapsed_p95_w', 'elapsed_shift'], parameters: null,
    thresholdValue: '0.61', frame: 'trend', windowSpec: { lookbackMinutes: 30, binMinutes: 1 }, keyCount: 12 },
  latestEvaluation: null, eligibleEvaluationId: 'e1', unavailableEvaluation: false,
  latestComparison: { jobId: 'c1', jobStatus: 'succeeded', comparisonStatus: 'succeeded', evaluationSetId: null, completedAt: null, idempotencyKey: null, recommendations: null },
  ...overrides,
});
test('trend version response: frame, featureSetId null, window summary, executable from executable.trend, comparison skipped', () => {
  const version = projectVersion(trendRow(), new Map());
  assert.equal(version.frame, 'trend');
  assert.equal(version.featureSetId, null);
  assert.equal(version.executable, true);
  assert.deepEqual(version.methods, [{ methodId: 'ml:trend-iforest', kind: 'ml', enabled: true, status: 'supported',
    executable: { process: false, window: false, trend: true }, executableReason: null }]);
  assert.deepEqual(version.modelSummary, { featureCount: 6, parameters: { n_estimators: 128 }, thresholdValue: '0.61',
    window: { lookbackMinutes: 30, binMinutes: 1, keyCount: 12 } });
  assert.deepEqual(version.applicationEligibility, { eligible: true, evaluationId: 'e1', reason: null });
  assert.deepEqual(version.latestComparison, { ...TREND_COMPARISON_SKIPPED });
  assert.equal(version.latestComparison.reason, 'comparison_frame_unsupported:trend');
});
test('row versions keep their shape: frame row, no window summary', () => {
  const version = projectVersion(trendRow({ spec: { schemaVersion: 3, contentHashVersion: 2, featureSetId: 'f', methods: [{ methodId: 'ml:iforest', kind: 'ml', enabled: true }] },
    modelKeys: ['iforest'], modelSummary: { featureNames: ['a'], parameters: null, thresholdValue: '0.5' }, latestComparison: null }), new Map());
  assert.equal(version.frame, 'row');
  assert.equal(version.featureSetId, 'f');
  assert.equal('window' in version.modelSummary, false);
  assert.equal(version.latestComparison, null);
});

/** enqueueComparison이 읽는 표만 흉내 낸다(SQL 안의 표 이름으로 응답을 고른다). */
function fakePool(modelKey) {
  const client = {
    async query(sql) {
      if (/FROM run_jobs/.test(sql)) return { rows: [] };
      if (/FROM ops_sources/.test(sql)) return { rows: [{}], rowCount: 1 };
      if (/FROM data_evaluation_sets/.test(sql)) return { rows: [{ sourceId: SOURCE, status: 'ready' }] };
      if (/FROM ml_config_versions/.test(sql)) return { rows: [{ id: '11111111-1111-4111-8111-111111111111', sourceId: SOURCE, schemaVersion: 3, modelKeys: [modelKey] }] };
      if (/ops_operational_state/.test(sql)) throw new Error('trend comparison must be refused before reading the operational state');
      return { rows: [] };
    },
    release() {},
  };
  return { connect: async () => client };
}
test('comparison intake refuses trend versions with comparison_frame_unsupported:trend (400)', async () => {
  const request = { kind: 'compare', sourceId: SOURCE, evaluationSetId: '44444444-4444-4444-8444-444444444444', configVersionIds: ['11111111-1111-4111-8111-111111111111'] };
  await assert.rejects(enqueueComparison(fakePool('trend-iforest'), request, 'admin', null),
    (error) => error instanceof ComparisonError && error.code === 'comparison_frame_unsupported:trend' && error.status === 400);
  await assert.rejects(enqueueComparison(fakePool('iforest'), request, 'admin', null), /operational state/, 'row versions go on to the next step');
});
