// 프로토콜 관측 구성 초안 읽기(protocol-settings-ui.md 2절, 12/14) 단위 시험: Trainer `protocolStageDrafts` 모양 검사(엄격), 키 없음 = protocol_drafts_unavailable
// (옛 `protocolPathDrafts`만 있는 결과 포함 — 옛 키는 읽지 않음), 버전·모양 오류 503, 인터페이스 요약·상세(Trainer 값 그대로).
// 고정값 fixtures/protocol-stage-drafts.json은 trainer-service.md 결과 모양을 손으로 적은 합성 값이다(Trainer 실행 출력 아님).
import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import path from 'node:path';
import { test } from 'node:test';
import { fileURLToPath } from 'node:url';
import { RuleSetError } from '../dist/ruleset/ruleSetContract.js';
import { parseProtocolDraftQuery, parseProtocolDrafts, readProtocolDrafts } from '../dist/ruleset/protocolDrafts.js';
import { RELATION_CONTRACT_VERSION } from '../dist/ruleset/ruleCandidates.js';

const here = path.dirname(fileURLToPath(import.meta.url));
const drafts = JSON.parse(await readFile(path.join(here, 'fixtures/protocol-stage-drafts.json'), 'utf8'));
const oldDrafts = JSON.parse(await readFile(path.join(here, 'fixtures/protocol-path-drafts.json'), 'utf8'));
const JOB = '11111111-2222-4333-8444-555555555555';
const job = (extra = {}) => ({ id: JOB, status: 'succeeded', errorCode: null, createdAt: '2026-11-13T01:00:00.000000Z', finishedAt: '2026-11-13T01:01:00.000000Z',
  inputSpec: { kind: 'recommend_relations', snapshotId: 'snap-1' }, ...extra });
const result = (extra = {}) => ({ relationContractVersion: RELATION_CONTRACT_VERSION, snapshotId: 'snap-1', sourceId: 'src-1',
  period: { from: '2026-10-01T00:00:00Z', until: '2026-11-01T00:00:00Z' }, candidates: [], protocolStageDrafts: structuredClone(drafts), ...extra });
const fakeDb = ({ latest = job(), succeeded = { ...job(), result: result() } } = {}) => ({
  query: async (sql) => ({ rows: sql.includes("status = 'succeeded'") ? (succeeded ? [succeeded] : []) : (latest ? [latest] : []) }),
});
const mutate = (fn) => { const copy = structuredClone(drafts); fn(copy); return copy; };
const code = (fn) => { try { fn(); } catch (error) { assert.ok(error instanceof RuleSetError, String(error)); return error.code; } return 'passed'; };

test('the Trainer output shape parses and comes back unchanged', () => {
  const parsed = parseProtocolDrafts(drafts);
  assert.deepEqual(parsed.interfaces, drafts.interfaces, 'interfaces are the Trainer objects as they are');
  assert.deepEqual(parsed.parameters, drafts.parameters, 'parameters as they are (extra description keys kept, not read)');
  assert.deepEqual([parsed.version, parsed.split, parsed.excludedReasons, parsed.transactionIdMissingRows], [1, 'train', drafts.excludedReasons, 0]);
});

test('shape errors are 503 protocol_drafts_invalid, version errors 503 protocol_drafts_version_unsupported', () => {
  assert.equal(code(() => parseProtocolDrafts(mutate((d) => { d.version = 2; }))), 'protocol_drafts_version_unsupported');
  const order = (d) => d.interfaces[1];
  for (const [label, fn] of [
    ['interfaces not a list', (d) => { d.interfaces = null; }],
    ['auxiliarySuffixes not strings', (d) => { d.parameters.auxiliarySuffixes = [1]; }],
    ['limit missing', (d) => { delete d.parameters.maxVariants; }],
    ['limit zero', (d) => { d.parameters.maxOutputStages = 0; }],
    ['reasonOrder not strings', (d) => { d.parameters.reasonOrder = [1]; }],
    ['unknown reason (top)', (d) => { d.excludedReasons.made_up = 1; }],
    ['unknown reason (interface)', (d) => { order(d).excludedReasons.made_up = 1; }],
    ['negative count', (d) => { d.interfaces[0].transactions = -1; }],
    ['completeTransactions', (d) => { delete d.interfaces[0].completeTransactions; }],
    ['status', (d) => { d.interfaces[0].status = 'candidate'; }],
    ['interfaceId not a string', (d) => { d.interfaces[0].interfaceId = 1; }],
    ['duplicate interface', (d) => { d.interfaces.push(d.interfaces[0]); }],
    ['auxiliary missing', (d) => { delete order(d).auxiliary; }],
    ['auxiliary processIds above the cap', (d) => { d.parameters.maxAuxiliaryProcessIds = 1; order(d).auxiliary.processIds.push('X_STUB'); }],
    ['auxiliary omittedProcessIds', (d) => { order(d).auxiliary.omittedProcessIds = '0'; }],
    ['stages above the cap', (d) => { d.parameters.maxOutputStages = 2; }],
    ['stage processId', (d) => { order(d).stages[0].processId = 1; }],
    ['stage dependsOn', (d) => { order(d).stages[0].dependsOn = 1; }],
    ['stage adapterType', (d) => { delete order(d).stages[0].adapterType; }],
    ['stage channelId null', (d) => { order(d).stages[0].channelId = null; }],
    ['stage transactions', (d) => { order(d).stages[0].transactions = 1.5; }],
    ['duplicate stage', (d) => { order(d).stages.push(order(d).stages[0]); }],
    ['one variant only', (d) => { order(d).stages[1].variants.pop(); }],
    ['variants above the cap', (d) => { d.parameters.maxVariants = 1; }],
    ['variant shape', (d) => { order(d).stages[1].variants[0].channelId = 3; }],
    ['omittedVariants without variants', (d) => { order(d).stages[0].omittedVariants = 0; }],
    ['variants without omittedVariants', (d) => { delete order(d).stages[1].omittedVariants; }],
    ['omittedStages', (d) => { delete order(d).omittedStages; }],
    ['compositions above the cap', (d) => { d.parameters.maxOutputCompositions = 1; }],
    ['empty composition', (d) => { order(d).compositions[0].processIds = []; }],
    ['duplicate inside a composition', (d) => { order(d).compositions[0].processIds = ['A', 'A']; }],
    ['same composition set twice', (d) => { order(d).compositions[1].processIds = [...order(d).compositions[0].processIds].reverse(); }],
    ['ratio above 1', (d) => { order(d).compositions[0].ratio = 1.5; }],
    ['rare not boolean', (d) => { order(d).compositions[0].rare = 'no'; }],
    ['distinctCompositions', (d) => { order(d).distinctCompositions = null; }],
    ['omittedCompositions', (d) => { order(d).omittedCompositions = { compositions: 0 }; }],
    ['transactionIdMissingRows', (d) => { d.transactionIdMissingRows = '1'; }],
  ]) assert.equal(code(() => parseProtocolDrafts(mutate(fn))), 'protocol_drafts_invalid', label);
  // 보지 않는 값: parameters의 설명 문자열 키, stage/variant 객체 안 모르는 키는 그대로 지나간다(계약이 정한 키만 검사).
  assert.equal(code(() => parseProtocolDrafts(mutate((d) => { d.parameters.extra = 'x'; }))), 'passed');
});

test('read: summary list, one interface on request, explicit unavailable states', async () => {
  const list = await readProtocolDrafts(fakeDb(), null);
  assert.equal(list.state, 'available');
  assert.equal('interface' in list, false);
  assert.deepEqual(list.interfaces.map((item) => [item.interfaceId, item.listedStages, item.listedCompositions, 'stages' in item, 'compositions' in item]),
    [['IF_SYN_NOTICE', 1, 1, false, false], ['IF_SYN_ORDER', 3, 2, false, false], ['IF_SYN_PAY', 2, 1, false, false]]);
  const { stages: _s, compositions: _c, ...orderSummary } = drafts.interfaces[1];
  assert.deepEqual(list.interfaces[1], { ...orderSummary, listedStages: 3, listedCompositions: 2 }, 'other keys as they are');
  assert.deepEqual([list.job.id, list.snapshotId, list.sourceId, list.period, list.version, list.split, list.transactionIdMissingRows],
    [JOB, 'snap-1', 'src-1', { from: '2026-10-01T00:00:00Z', until: '2026-11-01T00:00:00Z' }, 1, 'train', 0]);
  assert.deepEqual([list.parameters, list.excludedReasons], [drafts.parameters, drafts.excludedReasons]);
  const one = await readProtocolDrafts(fakeDb(), 'IF_SYN_PAY');
  assert.deepEqual(one.interface, drafts.interfaces[2], 'one interface: the Trainer object as it is (stages, compositions included)');
  assert.equal((await readProtocolDrafts(fakeDb(), 'IF_NOT_SEEN')).interface, null, 'not observed in the period: null, not an error');
  const { protocolStageDrafts: _drop, ...older } = result();
  for (const [label, body] of [['no draft key', older], ['only the old protocolPathDrafts key', { ...older, protocolPathDrafts: oldDrafts }]]) {
    assert.deepEqual(await readProtocolDrafts(fakeDb({ succeeded: { ...job(), result: body } }), null),
      { state: 'protocol_drafts_unavailable', reason: 'not_in_result', latestJob: list.latestJob, job: list.job }, `${label}: explicit state, no mock, old key not converted`);
  }
  assert.deepEqual(await readProtocolDrafts(fakeDb({ latest: null, succeeded: null }), null), { state: 'protocol_drafts_unavailable', reason: 'no_result', latestJob: null });
  await assert.rejects(readProtocolDrafts(fakeDb({ succeeded: { ...job(), result: result({ relationContractVersion: 'x' }) } }), null), { code: 'rule_candidate_contract_unsupported' });
  await assert.rejects(readProtocolDrafts(fakeDb({ succeeded: { ...job(), result: result({ protocolStageDrafts: null }) } }), null), { code: 'protocol_drafts_invalid' });
});

test('query parsing', () => {
  assert.equal(parseProtocolDraftQuery({}), null);
  assert.equal(parseProtocolDraftQuery({ interfaceId: 'IF A' }), 'IF A');
  assert.equal(code(() => parseProtocolDraftQuery({ other: '1' })), 'unknown_protocol_draft_filter');
  for (const bad of ['', 'x'.repeat(513), ['a']]) assert.equal(code(() => parseProtocolDraftQuery({ interfaceId: bad })), 'invalid_interface_id');
});
