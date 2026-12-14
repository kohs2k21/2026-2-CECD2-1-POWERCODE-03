// 프로토콜 알림 항목 모양·상태(notifications.md protocol, protocol-settings-ui.md 5·5.1·5.2절, protocol-rules.md 20절) 단위 시험.
// SQL(묶음·판별·범위)은 notifications.integration.mjs가 실제 DB로 본다. 여기서는 SQL 결과 행을 흉내 낸 가짜 연결로 항목 모양·상태 계산·요약 집계만 본다.
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { protocolReviewAlertSql, protocolReviewListedSql, readNotifications, readProtocolReviewSummary } from '../dist/services/notificationReadModel.js';

const SETTINGS = { decisionBasis: 'interim', minRiskLevel: 'info', includeUnrated: true, windowDays: 7, includeJobs: true, includeTrend: true };
const fakeDb = ({ items = [], groups = [], rules = [], revision = 9, lo = '0' } = {}) => ({
  query: async (sql) => {
    if (sql.includes("snapshot->'protocolRules'")) return { rows: [{ revision, rules }] };
    return { rows: [{ top: '100', lo, by_days: false, latest_job_at: null, latest_trend_at: null, read_through: null, unread: items.length, total: items.length,
      items, groups, observed_at: '2026-12-14T06:00:00.000000Z' }] };
  },
});
const row = (extra, overrides = {}) => ({ kind: 'protocol', item_key: `protocol:${'a'.repeat(64)}`, seq_text: '5', reason: 'first_seen', notified_at: '2026-12-14T05:00:00.000000Z',
  unread: true, decision_id: 'd-1', members: 2, process_id: 'IF_A_PR001', transaction_id: 'TX-1', extra, ...overrides });
const read = async (extra, rules) => (await readNotifications(fakeDb({ items: [row(extra)], rules }), 'admin-1', SETTINGS,
  { view: 'all', limit: 20, cursor: null, protocol: true })).items[0].protocol;

const def = (processId, dependsOn, adapterType, channelId) => ({ processId, dependsOn, adapterType, channelId });
const S1 = { ...def('IF_A_PR001', null, 'DB.READER', 'CH_A'), status: 'known' };
const S2 = { ...def('IF_A_PR002', 'IF_A_PR001', 'DB.UPDATER', 'CH_B'), status: 'changed', registered: { dependsOn: 'IF_A_PR001', adapterType: 'DB.WRITER', channelId: 'CH_B' } };
const KEY = 'IF_A_PR001::DB.READER:CH_A|IF_A_PR002:IF_A_PR001:DB.UPDATER:CH_B';
const v2 = (overrides = {}) => ({ reviewVersion: 2, kind: 'stage_changed', level: 'review', interfaceId: 'IF_A', compositionKey: KEY, stages: [S1, S2],
  auxiliary: ['IF_A_STUB'], processCount: 2, stagesReason: null, protocolRuleId: 'hard:proto-0000000a', ruleSetRevision: 21, ...overrides });
const stageRule = (overrides = {}) => ({ id: 'hard:proto-0000000a', interfaceId: 'IF_A', severity: 'critical', enabled: true,
  stages: [def('IF_A_PR002', 'IF_A_PR001', 'DB.UPDATER', 'CH_B'), def('IF_A_PR001', null, 'DB.READER', 'CH_A')], compositions: [['IF_A_PR002', 'IF_A_PR001']],
  confirmedAnomalies: [], ...overrides });
const pathRule = (paths, overrides = {}) => ({ id: 'hard:proto-0000000b', interfaceId: 'IF_A', severity: 'warning', enabled: true,
  paths: paths.map((channels) => ({ channels, source: null })), ...overrides });

test('discriminators: explanation intake stays v1-only, the alert list takes v1 or v2', () => {
  const listed = protocolReviewListedSql('r');
  assert.match(listed, /r->'version'='1'::jsonb/);
  assert.doesNotMatch(listed, /'2'::jsonb|stage_changed/);
  const alert = protocolReviewAlertSql('r');
  for (const part of [/r->'version'='1'::jsonb/, /r->'version'='2'::jsonb/, /'stage_changed','interface_new'/, /'combination_new'/, /r->'stages'/]) assert.match(alert, part);
  assert.ok(alert.startsWith("(jsonb_typeof(r)='object' AND "), '038 partial index predicate first');
});

test('v2 item: reviewVersion 2, latest review values as they are, no v1-only keys', async () => {
  const item = await read(v2(), []);
  assert.deepEqual(item, { reviewVersion: 2, kind: 'stage_changed', level: 'review', interfaceId: 'IF_A', compositionKey: KEY, stages: [S1, S2], auxiliary: ['IF_A_STUB'],
    processCount: 2, stagesReason: null, protocolRuleId: 'hard:proto-0000000a', ruleSetRevision: 21, decisionId: 'd-1', decisions: 2, processId: 'IF_A_PR001',
    transactionId: 'TX-1', resolution: null });
  const unregistered = await read(v2({ kind: 'interface_new', compositionKey: null, stages: [], processCount: null, stagesReason: 'stage_value_absent', protocolRuleId: null }), []);
  assert.deepEqual([unregistered.compositionKey, unregistered.stages, unregistered.processCount, unregistered.stagesReason, unregistered.protocolRuleId],
    [null, [], null, 'stage_value_absent', null]);
});

test('v2 resolution: confirmed → added → null against the current rule set, enabled is not looked at', async () => {
  const cases = [
    ['no item', v2(), [], null],
    ['old-format item', v2(), [pathRule([['CH_A']])], null],
    ['confirmed (item off)', v2(), [stageRule({ enabled: false, confirmedAnomalies: [KEY] })], 'confirmed'],
    ['confirmed-only item', v2(), [stageRule({ stages: [], compositions: [], confirmedAnomalies: [KEY] })], 'confirmed'],
    ['confirmed comes before added', v2(), [stageRule({ confirmedAnomalies: [KEY] })], 'confirmed'],
    ['same definitions and composition set (any order)', v2(), [stageRule({ enabled: false })], 'added'],
    ['a definition differs (registered still DB.WRITER)', v2(), [stageRule({ stages: [def('IF_A_PR001', null, 'DB.READER', 'CH_A'), def('IF_A_PR002', 'IF_A_PR001', 'DB.WRITER', 'CH_B')] })], null],
    ['dependsOn null vs NONE text', v2({ stages: [{ ...S1, dependsOn: 'NONE' }], compositionKey: 'K1', processCount: 1 }), [stageRule()], null],
    ['stage not registered', v2({ stages: [S1, S2, { ...def('IF_A_PR003', 'IF_A_PR002', 'FILE.WRITER', 'CH_C'), status: 'new' }], processCount: 3 }), [stageRule()], null],
    ['composition set missing', v2({ kind: 'combination_new', level: 'info', stages: [S1], compositionKey: 'K1', processCount: 1 }), [stageRule()], null],
    ['composition set present', v2({ kind: 'combination_new', level: 'info', stages: [S1], compositionKey: 'K1', processCount: 1 }),
      [stageRule({ compositions: [['IF_A_PR001'], ['IF_A_PR001', 'IF_A_PR002']] })], 'added'],
    // 행이 빠진 거래의 구성(단계 수 < processCount): 조합 조건을 보지 않는다(protocol-rules.md 20절).
    ['rows missing: composition not needed', v2({ stages: [S1], compositionKey: 'K1', processCount: 3 }), [stageRule()], 'added'],
    ['rows missing: definition still needed', v2({ stages: [{ ...S1, channelId: 'CH_X' }], compositionKey: 'K1', processCount: 3 }), [stageRule()], null],
    ['processCount null: composition needed', v2({ stages: [S1], compositionKey: 'K1', processCount: null }), [stageRule()], null],
    ['processCount equal: composition needed', v2({ stages: [S1], compositionKey: 'K1', processCount: 1 }), [stageRule()], null],
    ['processCount not an integer', v2({ stages: [S1], compositionKey: 'K1', processCount: '3' }), [stageRule()], null],
    ['no stages: item with a stage', v2({ kind: 'interface_new', compositionKey: null, stages: [] }), [stageRule()], 'added'],
    ['no stages: confirmed-only item', v2({ kind: 'interface_new', compositionKey: null, stages: [] }), [stageRule({ stages: [], compositions: [], confirmedAnomalies: ['X'] })], null],
    ['malformed review stage', v2({ stages: [{ dependsOn: null }] }), [stageRule()], null],
    ['other interface', v2({ interfaceId: 'IF_B' }), [stageRule()], null],
  ];
  for (const [label, extra, rules, expected] of cases) assert.equal((await read(extra, rules)).resolution, expected, label);
});

test('v1 item: reviewVersion 1, kept first, added per the v5 rule (old-format path or new-format item; pathless = any item)', async () => {
  const v1 = (overrides = {}) => ({ reviewVersion: 1, kind: 'path_unmatched', interfaceId: 'IF_A', pathKey: 'CH_A:CH_B', channels: ['CH_A', 'CH_B'], routesReason: null,
    protocolRuleId: 'hard:proto-0000000b', keptAt: null, keptBy: null, ...overrides });
  const item = await read(v1(), []);
  assert.deepEqual(item, { reviewVersion: 1, kind: 'path_unmatched', interfaceId: 'IF_A', pathKey: 'CH_A:CH_B', channels: ['CH_A', 'CH_B'], routesReason: null,
    protocolRuleId: 'hard:proto-0000000b', decisionId: 'd-1', decisions: 2, resolution: null, keptAt: null, keptBy: null, processId: 'IF_A_PR001', transactionId: 'TX-1' });
  const pathless = v1({ kind: 'interface_unregistered', pathKey: null, channels: null, protocolRuleId: null });
  for (const [label, extra, rules, expected] of [
    ['path in the old-format item', v1(), [pathRule([['CH_A'], ['CH_A', 'CH_B']])], 'added'],
    ['path not in the old-format item', v1(), [pathRule([['CH_A']])], null],
    ['new-format item', v1(), [stageRule({ enabled: false })], 'added'],
    ['confirmed-only new-format item', v1(), [stageRule({ stages: [], compositions: [], confirmedAnomalies: ['K'] })], 'added'],
    ['no item', v1(), [], null],
    ['pathless, old-format item', pathless, [pathRule([['CH_Z']])], 'added'],
    ['pathless, new-format item', pathless, [stageRule()], 'added'],
    ['pathless, no item', pathless, [], null],
    ['kept wins', v1({ keptAt: '2026-12-14T05:00:00.000000Z', keptBy: 'admin-1' }), [pathRule([['CH_A', 'CH_B']])], 'kept'],
  ]) assert.equal((await read(extra, rules)).resolution, expected, label);
});

test('summary: unresolved v2 groups per interface by level, lastSeenAt newest first then interfaceId code point order', async () => {
  const group = (interfaceId, level, compositionKey, lastSeenAt, extra = {}) => ({ interfaceId, level, compositionKey, stages: [S1], processCount: 1, lastSeenAt, ...extra });
  const groups = [
    group('IF_A', 'review', 'K1', '2026-12-14T05:00:00.000001Z'),
    group('IF_A', 'info', 'K2', '2026-12-14T05:59:00.000000Z'),
    group('IF_A', 'review', KEY, '2026-12-14T05:59:30.000000Z'), // 확정됨 → 세지 않음(그 시각도 lastSeenAt에 넣지 않음)
    group('Ａ', 'review', 'K3', '2026-12-14T04:00:00.000000Z'),
    group('\u{10400}', 'review', null, '2026-12-14T04:00:00.000000Z', { stages: [] }),
    group('IF_DONE', 'review', 'K4', '2026-12-14T05:59:59.000000Z', { stages: [] }), // 단계 있는 새 형식 항목 → added
  ];
  const rules = [stageRule({ confirmedAnomalies: [KEY] }), stageRule({ id: 'hard:proto-0000000c', interfaceId: 'IF_DONE' })];
  const body = await readProtocolReviewSummary(fakeDb({ groups, rules, revision: 31, lo: '122' }), SETTINGS);
  assert.deepEqual(body, { observedAt: '2026-12-14T06:00:00.000000Z', ruleSetRevision: 31,
    window: { events: 5000, days: 7, fromSeq: '123', truncated: true },
    totals: { interfaces: 3, review: 3, info: 1 },
    items: [
      { interfaceId: 'IF_A', review: 1, info: 1, lastSeenAt: '2026-12-14T05:59:00.000000Z' },
      { interfaceId: 'Ａ', review: 1, info: 0, lastSeenAt: '2026-12-14T04:00:00.000000Z' },
      { interfaceId: '\u{10400}', review: 1, info: 0, lastSeenAt: '2026-12-14T04:00:00.000000Z' },
    ] });
  const empty = await readProtocolReviewSummary(fakeDb({ groups: [] }), { ...SETTINGS, windowDays: 30 });
  assert.deepEqual([empty.items, empty.totals, empty.window], [[], { interfaces: 0, review: 0, info: 0 }, { events: 5000, days: 30, fromSeq: '1', truncated: false }]);
});
