// 룰 세트 v5(프로토콜 단계 구성 새 형식·protocolOptions, rule-set.md v5): 정규 객체·hash 기준값(v5.6 — 문서에서 읽음), Detector와 같은 hash(배포 안전 장치),
// 저장 검증 순서·422 코드(v5.3 표), 저장 정렬, 변경 요약(protocol_added·protocol_updated·형식 변경·protocol_options_updated), 무변경 409, 되돌리기.
import assert from 'node:assert/strict';
import { spawnSync } from 'node:child_process';
import crypto from 'node:crypto';
import { readFile } from 'node:fs/promises';
import path from 'node:path';
import { test } from 'node:test';
import { fileURLToPath } from 'node:url';
import {
  CONTENT_HASH_VERSION, DEFAULT_AUXILIARY_SUFFIXES, RuleSetError, canonicalJson, canonicalObject, compareCodePoints, contentHash, defaultProtocolOptions,
  parseRuleSetRequest, planRuleSetChange, projectHardRules,
} from '../dist/ruleset/ruleSetContract.js';
import { HARD_RULES } from '../dist/ruleset/hardRuleCatalog.js';

const here = path.dirname(fileURLToPath(import.meta.url));
const workerRoot = process.env.DETECTOR_WORKER_ROOT ?? path.resolve(here, '../../worker');
const contractText = await readFile(path.join(here, '../../contracts/rule-set.md'), 'utf8');

/**
 * v5.6 기준값을 문서 문장에서 읽는다: `(v5-a)`·`(v5-b)` 항목의 직렬화 문자열(글자 수·UTF-8 바이트 수)과 SHA-256.
 * 값이 문서에서 바뀌어도 이 시험은 문서를 따른다(입력은 아래 reversedInput이 직렬화 문자열에서 만든다).
 */
const contractValue = (name) => {
  const start = contractText.indexOf('### v5.6');
  assert.ok(start >= 0, 'rule-set.md has the v5.6 section');
  const section = contractText.slice(start, contractText.indexOf('\n## ', start));
  const from = section.indexOf(`(${name})`);
  assert.ok(from >= 0, `(${name}) is in rule-set.md v5.6`);
  const next = section.indexOf('\n- (v5-', from + 1);
  const item = section.slice(from, next < 0 ? undefined : next);
  const match = /직렬화 문자열\(([\d,]+)자(?:, UTF-8 ([\d,]+)바이트)?\)\s*``(.+?)``\s*→\s*SHA-256\s*``([0-9a-f]{64})``/.exec(item);
  assert.ok(match, `(${name}) serialized string and SHA-256 are readable`);
  const number = (text) => (text === undefined ? null : Number(text.replaceAll(',', '')));
  return { chars: number(match[1]), bytes: number(match[2]), canonical: match[3], sha256: match[4] };
};

const reverse = (list) => [...list].reverse();
/**
 * 직렬화 문자열(정렬된 정규 객체)에서 저장 형식 입력을 만든다 — 일부러 정렬 순서를 모두 뒤집고(항목·단계·조합과 조합 안·확정 이상·경로·끝말),
 * hash에서 빠지는 값(항목 source·경로 source·리비전 번호)을 더한다. withoutOptions면 protocolOptions 키를 뺀다(기본값 해석 시험).
 */
const reversedInput = (canonical, { withoutOptions = false } = {}) => {
  const object = JSON.parse(canonical);
  for (const key of ['softRules', 'relationRules', 'trendRules']) assert.deepEqual(object[key], [], `${key} is empty in the vector`);
  const protocolRules = reverse(object.protocolRules).map((rule) => {
    const common = { source: { kind: 'draft', jobId: 'job-1' }, createdAtRevision: 3, updatedAtRevision: 4 };
    if (rule.paths) return { ...rule, ...common, paths: reverse(rule.paths).map((channels) => ({ channels, source: { kind: 'draft' } })) };
    return { ...rule, ...common, stages: reverse(rule.stages), compositions: reverse(rule.compositions).map(reverse), confirmedAnomalies: reverse(rule.confirmedAnomalies) };
  });
  const input = { hardRules: reverse(object.hardRules), softRules: [], relationRules: [], protocolRules, trendRules: [] };
  return withoutOptions ? input : { ...input, protocolOptions: { auxiliarySuffixes: reverse(object.protocolOptions.auxiliarySuffixes) } };
};
/** 원소별 배열 비교(사전순) — 계약이 쓰지 말라는 정렬. 기준값이 이 함정을 실제로 시험하는지 보려고만 쓴다. */
const elementwise = (left, right) => {
  for (let index = 0; index < Math.min(left.length, right.length); index += 1) {
    const order = compareCodePoints(left[index], right[index]);
    if (order) return order;
  }
  return left.length - right.length;
};

test('v5 reference values (v5-a, v5-b) match the contract string and hash', () => {
  assert.equal(CONTENT_HASH_VERSION, 5);
  for (const [name, options] of [['v5-a', { withoutOptions: true }], ['v5-b', {}]]) {
    const value = contractValue(name);
    assert.equal(crypto.createHash('sha256').update(value.canonical, 'utf8').digest('hex'), value.sha256, `(${name}) the document string hashes to the document value`);
    assert.equal([...value.canonical].length, value.chars, `(${name}) character count in the document`);
    if (value.bytes !== null) assert.equal(Buffer.byteLength(value.canonical, 'utf8'), value.bytes, `(${name}) UTF-8 byte count in the document`);
    const input = reversedInput(value.canonical, options);
    assert.equal(canonicalJson(canonicalObject(input, 5)), value.canonical, `(${name}) canonical string from a reversed input`);
    assert.equal(contentHash(input, 5), value.sha256, `(${name}) hash`);
    assert.equal(contentHash(input), value.sha256, `(${name}) the default version is 5`);
  }
  // (v5-a): protocolOptions 키 없음 = 기본값을 정렬한 값. 조합 정렬 키 순이 원소별 배열 비교와 다른 사례가 들어 있다.
  const a = JSON.parse(contractValue('v5-a').canonical);
  assert.deepEqual(a.protocolOptions, defaultProtocolOptions());
  assert.deepEqual(defaultProtocolOptions().auxiliarySuffixes, [...DEFAULT_AUXILIARY_SUFFIXES].sort(compareCodePoints));
  assert.ok(a.protocolRules.some((rule) => rule.compositions && canonicalJson([...rule.compositions].sort(elementwise)) !== canonicalJson(rule.compositions)),
    '(v5-a) exercises the composition sort-key trap');
  // (v5-b): JS 기본 정렬(UTF-16 단위)과 코드 포인트 순이 다른 끝말이 들어 있다.
  const b = JSON.parse(contractValue('v5-b').canonical);
  assert.notDeepEqual([...b.protocolOptions.auxiliarySuffixes].sort(), b.protocolOptions.auxiliarySuffixes, '(v5-b) exercises the UTF-16 sort trap');
  // v4 이하에는 protocolOptions가 없다(같은 내용이어도 버전마다 다른 hash).
  assert.ok(!('protocolOptions' in canonicalObject(reversedInput(contractValue('v5-b').canonical), 4)));
});

// ---------------------------------------------------------------------------------------------------------------
// 저장 검증·계획

const hardBody = () => HARD_RULES.map((rule) => ({ id: rule.id, enabled: true, ...(rule.editable.includes('severity') ? { severity: rule.severity } : {}) }));
const empty = (extra = {}) => ({ hardRules: projectHardRules(HARD_RULES.map((rule) => ({ ...rule, enabled: true }))), softRules: [], relationRules: [], protocolRules: [],
  trendRules: [], ...extra });
const body = (overrides = {}) => parseRuleSetRequest({ expectedRevision: 1, hardRules: hardBody(), softRules: [], relationRules: [], protocolRules: [], ...overrides });
let counter = 0;
const plan = (request, { state = empty(), restore = null, preview = false } = {}) => planRuleSetChange({
  request, current: state, restore, activeModelCount: 0, nextRevision: 9,
  assignId: preview ? () => null : (prefix) => `${prefix}${(counter += 1).toString(16).padStart(8, '0')}`,
});
const code = (fn) => { try { fn(); } catch (error) { assert.ok(error instanceof RuleSetError, String(error)); return error.code; } return 'passed'; };
const stage = (processId, dependsOn = null, adapterType = 'DB.READER', channelId = 'CH_A') => ({ processId, dependsOn, adapterType, channelId });
const staged = (overrides = {}) => ({ id: null, clientRef: 'p1', interfaceId: 'IF_A',
  stages: [stage('IF_A_PR002', 'IF_A_PR001', 'DB.WRITER', 'CH_B'), stage('IF_A_PR001')], compositions: [['IF_A_PR002', 'IF_A_PR001']],
  confirmedAnomalies: [], severity: 'critical', enabled: true, ...overrides });
const pathed = (overrides = {}) => ({ id: null, clientRef: 'p2', interfaceId: 'IF_B', paths: [{ channels: ['CH_A'] }], severity: 'warning', enabled: true, ...overrides });
const save = (protocolRules, extra = {}, options = {}) => plan(body({ protocolRules, ...extra }), options);
const saveCode = (protocolRules, extra = {}, options = {}) => code(() => save(protocolRules, extra, options));
/** 저장된 항목(현재 상태용). */
const storedStage = (overrides = {}) => ({ id: 'hard:proto-0000aaaa', interfaceId: 'IF_A', stages: [stage('IF_A_PR001'), stage('IF_A_PR002', 'IF_A_PR001', 'DB.WRITER', 'CH_B')],
  compositions: [['IF_A_PR001', 'IF_A_PR002']], confirmedAnomalies: [], severity: 'critical', enabled: true, source: { jobId: 'j0' }, createdAtRevision: 2, updatedAtRevision: 3,
  ...overrides });
const storedPath = (overrides = {}) => ({ id: 'hard:proto-0000bbbb', interfaceId: 'IF_B', paths: [{ channels: ['CH_A'], source: { kind: 'draft' } }, { channels: ['CH_A', 'CH_B'], source: null }],
  severity: 'warning', enabled: true, source: { jobId: 'j1' }, createdAtRevision: 2, updatedAtRevision: 3, ...overrides });
/** 기존 항목을 그대로 보내는 본문 항목. */
const sent = (rule) => {
  const { source: _s, createdAtRevision: _c, updatedAtRevision: _u, ...rest } = rule;
  return rest.paths ? { ...rest, paths: rest.paths.map(({ channels }) => ({ channels })) } : rest;
};

test('parse: item keys are the union of both shapes (400 outside), shape mix is 422', () => {
  assert.equal(code(() => body({ protocolRules: [{ ...staged(), pathKey: 'x' }] })), 'invalid_rule_set_request');
  assert.equal(code(() => body({ protocolRules: [pathed({ paths: 'x' })] })), 'invalid_rule_set_request', 'old shape: paths not an array stays 400 (v3.6)');
  assert.equal(code(() => body({ protocolRules: [pathed({ paths: [{ channels: ['A'], extra: 1 }] })] })), 'invalid_rule_set_request');
  assert.equal(code(() => body({ protocolRules: [staged({ clientRef: undefined })] })), 'invalid_rule_set_request', 'new item needs clientRef');
  assert.equal(code(() => body({ protocolRules: [staged()], protocolOptions: null })), 'passed', 'body protocolOptions is checked at 422, not parse');
  assert.equal('protocolOptions' in body(), false, 'omitted protocolOptions stays omitted');
});

test('422 protocol_rule_format_invalid (v5.3 order 3)', () => {
  for (const [label, item] of [
    ['both paths and stages', { ...staged(), paths: [{ channels: ['CH'] }] }],
    ['neither', (({ stages: _s, compositions: _c, confirmedAnomalies: _a, ...rest }) => rest)(staged())],
    ['paths item with compositions', pathed({ compositions: [] })],
    ['paths item with confirmedAnomalies', pathed({ confirmedAnomalies: [] })],
    ['stages item without compositions', (({ compositions: _c, ...rest }) => rest)(staged())],
    ['stages item without confirmedAnomalies', (({ confirmedAnomalies: _a, ...rest }) => rest)(staged())],
    ['stages not an array', staged({ stages: {} })],
    ['compositions not an array', staged({ compositions: null })],
    ['confirmedAnomalies not an array', staged({ confirmedAnomalies: 'K' })],
  ]) assert.equal(saveCode([item]), `protocol_rule_format_invalid:${item.clientRef}`, label);
});

test('422 new-format checks in v5.3 order 7-14 and the codes in between', () => {
  const many = (n, make) => Array.from({ length: n }, (_, index) => make(index));
  const stagesOf = (n) => many(n, (index) => stage(`S${String(index).padStart(2, '0')}`));
  const cases = [
    ['stage not an object', staged({ stages: ['IF_A_PR001'] }), 'protocol_stage_invalid'],
    ['stage extra key', staged({ stages: [{ ...stage('IF_A_PR001'), status: 'known' }], compositions: [['IF_A_PR001']] }), 'protocol_stage_invalid'],
    ['stage missing key', staged({ stages: [{ processId: 'IF_A_PR001', dependsOn: null, adapterType: 'A' }] }), 'protocol_stage_invalid'],
    ['processId absent value', staged({ stages: [stage('\\N')] }), 'protocol_stage_invalid'],
    ['adapterType blank', staged({ stages: [stage('IF_A_PR001', null, ' ')] }), 'protocol_stage_invalid'],
    ['channelId too long', staged({ stages: [stage('IF_A_PR001', null, 'A', 'x'.repeat(513))] }), 'protocol_stage_invalid'],
    ['dependsOn empty', staged({ stages: [stage('IF_A_PR001', '')] }), 'protocol_stage_invalid'],
    ['dependsOn NONE', staged({ stages: [stage('IF_A_PR001', 'NONE')] }), 'protocol_stage_invalid'],
    ['dependsOn padded NONE', staged({ stages: [stage('IF_A_PR001', ' NONE\t\r\n')] }), 'protocol_stage_invalid'],
    ['dependsOn number', staged({ stages: [stage('IF_A_PR001', 1)] }), 'protocol_stage_invalid'],
    ['duplicate processId', staged({ stages: [stage('IF_A_PR001'), stage('IF_A_PR001', 'X')], compositions: [['IF_A_PR001']] }), 'protocol_stage_duplicate'],
    ['65 stages', staged({ stages: stagesOf(65), compositions: [['S00']] }), 'protocol_stage_limit_exceeded'],
    ['empty item', staged({ stages: [], compositions: [], confirmedAnomalies: [] }), 'protocol_stage_limit_exceeded'],
    ['composition not an array', staged({ compositions: ['IF_A_PR001'] }), 'protocol_composition_invalid'],
    ['empty composition', staged({ compositions: [[]] }), 'protocol_composition_invalid'],
    ['unknown processId', staged({ compositions: [['IF_A_PR001', 'IF_A_PR003']] }), 'protocol_composition_invalid'],
    ['duplicate inside', staged({ compositions: [['IF_A_PR001', 'IF_A_PR001']] }), 'protocol_composition_invalid'],
    ['non-string element', staged({ compositions: [[1]] }), 'protocol_composition_invalid'],
    ['composition on a zero-stage item', staged({ stages: [], compositions: [['IF_A_PR001']], confirmedAnomalies: ['K'] }), 'protocol_composition_invalid'],
    ['same set twice', staged({ compositions: [['IF_A_PR001', 'IF_A_PR002'], ['IF_A_PR002', 'IF_A_PR001']] }), 'protocol_composition_duplicate'],
    ['65 compositions', staged({ stages: stagesOf(7), compositions: many(65, (index) => stagesOf(7).filter((_, bit) => ((index + 1) >> bit) & 1).map((s) => s.processId)) }),
      'protocol_composition_limit_exceeded'],
    ['stages without compositions', staged({ compositions: [] }), 'protocol_composition_limit_exceeded'],
    ['confirmed not a string', staged({ confirmedAnomalies: [1] }), 'protocol_confirmed_invalid'],
    ['confirmed empty', staged({ confirmedAnomalies: [''] }), 'protocol_confirmed_invalid'],
    ['confirmed 16385 code points', staged({ confirmedAnomalies: ['k'.repeat(16385)] }), 'protocol_confirmed_invalid'],
    ['confirmed NUL', staged({ confirmedAnomalies: ['a\u0000b'] }), 'protocol_confirmed_invalid'],
    ['confirmed lone surrogate', staged({ confirmedAnomalies: ['\uD800'] }), 'protocol_confirmed_invalid'],
    ['confirmed duplicate', staged({ confirmedAnomalies: ['K', 'K'] }), 'protocol_confirmed_invalid'],
    ['65 confirmed', staged({ confirmedAnomalies: many(65, (index) => `K${index}`) }), 'protocol_confirmed_limit_exceeded'],
    ['severity', staged({ severity: 'high' }), 'protocol_rule_severity_invalid'],
  ];
  for (const [label, item, expected] of cases) assert.equal(saveCode([item]), `${expected}:p1`, label);
  // 값 경계: 시작은 null만, `NONE`이 아닌 비슷한 값·16384 코드 포인트(서로게이트 쌍 — UTF-16으로 32768 단위)·64개는 통과. 확정 키 문법은 보지 않는다.
  for (const [label, item] of [
    ['dependsOn like NONE', staged({ stages: [stage('IF_A_PR001', 'NONE_X'), stage('IF_A_PR002', 'none')], compositions: [['IF_A_PR001', 'IF_A_PR002']] })],
    ['confirmed 16384 code points', staged({ confirmedAnomalies: ['\u{10400}'.repeat(16384)] })],
    ['64 stages', staged({ stages: stagesOf(64), compositions: [stagesOf(64).map((s) => s.processId)] })],
    ['confirmed-only item', staged({ stages: [], compositions: [], confirmedAnomalies: ['not a composition key'] })],
  ]) assert.equal(saveCode([item]), 'passed', label);
});

test('422 checks run per check kind over every item, and keep the v3.6 rows around them', () => {
  // 앞 종류 위반이 뒤 항목에 있어도 먼저 나온다: 3(형식) < 4(경로) < 7(단계) < 10(조합) < 13(확정) < 15(위험도) < 16(개수) < 17(options).
  assert.equal(saveCode([pathed({ clientRef: 'a', paths: [{ channels: [] }] }), staged({ clientRef: 'b', stages: {} })]), 'protocol_rule_format_invalid:b');
  assert.equal(saveCode([staged({ clientRef: 'a', stages: ['x'] }), pathed({ clientRef: 'b', paths: [{ channels: [] }] })]), 'protocol_path_invalid:b');
  assert.equal(saveCode([staged({ clientRef: 'a', stages: ['x'] }), pathed({ clientRef: 'b', paths: [{ channels: ['A'] }, { channels: ['A'] }] })]), 'protocol_path_duplicate:b');
  assert.equal(saveCode([staged({ clientRef: 'a', stages: ['x'] }), pathed({ clientRef: 'b', paths: [] })]), 'protocol_path_limit_exceeded:b');
  assert.equal(saveCode([staged({ clientRef: 'a', compositions: [[]] }), staged({ clientRef: 'b', interfaceId: 'IF_C', stages: ['x'] })]), 'protocol_stage_invalid:b');
  assert.equal(saveCode([staged({ clientRef: 'a', confirmedAnomalies: [1] }), staged({ clientRef: 'b', interfaceId: 'IF_C', compositions: [[]] })]), 'protocol_composition_invalid:b');
  assert.equal(saveCode([staged({ clientRef: 'a', severity: 'x' }), staged({ clientRef: 'b', interfaceId: 'IF_C', confirmedAnomalies: [1] })]), 'protocol_confirmed_invalid:b');
  assert.equal(saveCode([staged({ interfaceId: '' })]), 'protocol_rule_interface_invalid:p1', 'interface checks (order 2) come before the format');
  assert.equal(saveCode([staged({ clientRef: 'a', stages: {} }), staged({ clientRef: 'b' })]), 'protocol_rule_interface_duplicate:b', 'same interface across formats');
  assert.equal(saveCode([staged({ clientRef: 'a', stages: {} }), pathed({ clientRef: 'b', interfaceId: 'IF_A' })]), 'protocol_rule_interface_duplicate:b');
  // 500개 상한은 두 형식 합.
  const items = Array.from({ length: 501 }, (_, index) => (index % 2
    ? staged({ clientRef: `c${index}`, interfaceId: `IF_${index}` }) : pathed({ clientRef: `c${index}`, interfaceId: `IF_${index}` })));
  assert.equal(saveCode(items), 'protocol_rule_limit_exceeded');
  assert.equal(saveCode(items.slice(0, 500)), 'passed');
  // protocolOptions(17)는 프로토콜 행의 맨 끝: 위험도·개수 다음, 창 규칙 앞.
  assert.equal(saveCode([staged({ severity: 'x' })], { protocolOptions: null }), 'protocol_rule_severity_invalid:p1');
  assert.equal(saveCode([], { protocolOptions: null, trendRules: [{ id: null, clientRef: 't', kind: 'other', name: 'n', threshold: 3, severity: 'warning', enabled: true,
    referenceId: '44444444-4444-4444-4444-444444444444' }] }), 'protocol_options_invalid');
});

test('422 protocol_options_invalid (v5.3 order 17)', () => {
  const options = (auxiliarySuffixes) => ({ auxiliarySuffixes });
  for (const [label, value] of [
    ['null', null], ['array', []], ['no key', {}], ['extra key', { auxiliarySuffixes: [], other: 1 }], ['not an array', options('_STUB')],
    ['17 suffixes', options(Array.from({ length: 17 }, (_, index) => `_S${index}`))], ['empty string', options([''])], ['blank', options([' \t'])],
    ['absent marker', options(['\\N'])], ['33 code points', options(['x'.repeat(33)])], ['duplicate', options(['_A', '_A'])], ['number', options([1])],
    ['NUL', options(['_\u0000'])],
  ]) assert.equal(saveCode([], { protocolOptions: value }), 'protocol_options_invalid', label);
  for (const [label, value] of [['empty list', options([])], ['16 suffixes', options(Array.from({ length: 16 }, (_, index) => `_S${index}`))],
    ['32 code points (surrogate pairs)', options(['\u{10400}'.repeat(32)])], ['raw value kept, no trim', options([' _DEV'])]]) {
    assert.equal(saveCode([], { protocolOptions: value }), 'passed', label);
  }
});

test('saving a new-format item stores the v5.2 order and counts in protocol_added', () => {
  const added = save([staged({ stages: [stage('IF_A_PR002', 'IF_A_PR001', 'DB.WRITER', 'CH_B'), stage('IF_A_PR001-B', null, 'FILE.READER', 'CH_C'), stage('IF_A_PR001')],
    compositions: [['IF_A_PR002', 'IF_A_PR001'], ['IF_A_PR001-B']], confirmedAnomalies: ['K_B', 'K_A'], source: { jobId: 'job-9' } })]);
  const [rule] = added.snapshot.protocolRules;
  assert.match(rule.id, /^hard:proto-[0-9a-f]{8}$/);
  assert.deepEqual({ ...rule, id: null }, { id: null, interfaceId: 'IF_A',
    stages: [stage('IF_A_PR001'), stage('IF_A_PR001-B', null, 'FILE.READER', 'CH_C'), stage('IF_A_PR002', 'IF_A_PR001', 'DB.WRITER', 'CH_B')],
    compositions: [['IF_A_PR001-B'], ['IF_A_PR001', 'IF_A_PR002']], confirmedAnomalies: ['K_A', 'K_B'], severity: 'critical', enabled: true,
    source: { jobId: 'job-9' }, createdAtRevision: 9, updatedAtRevision: 9 });
  assert.ok(!('paths' in rule) && !('clientRef' in rule));
  assert.deepEqual(added.changes, [{ type: 'protocol_added', id: rule.id, clientRef: 'p1', interfaceId: 'IF_A', stages: 3, compositions: 2, confirmedAnomalies: 2 }]);
  assert.equal(added.summary.protocolAdded, 1);
  assert.deepEqual(added.snapshot.protocolOptions, defaultProtocolOptions(), 'v5 saves always write protocolOptions (default when the current row has none)');
  assert.equal(added.contentHash, contentHash(added.snapshot, 5));
  // 미리보기: id null, 같은 요약. 이전 형식 새 항목도 계속 받는다(v3.6 요약 그대로).
  const preview = save([staged()], {}, { preview: true });
  assert.equal(preview.changes[0].id, null);
  const old = save([pathed({ paths: [{ channels: ['CH_B'] }, { channels: ['CH_A'] }] })]);
  assert.deepEqual(old.changes[0], { type: 'protocol_added', id: old.snapshot.protocolRules[0].id, clientRef: 'p2', interfaceId: 'IF_B', paths: 2 });
  // 확정 전용 항목은 켜진 프로토콜 항목이라 미등록 규칙 경고가 없다. 꺼진 새 형식 항목뿐이면 경고.
  const confirmedOnly = save([staged({ stages: [], compositions: [], confirmedAnomalies: ['K'] })]);
  assert.equal(confirmedOnly.warnings.some((warning) => warning.code === 'protocol_unregistered_without_entries'), false);
  assert.equal(save([staged({ enabled: false })]).warnings.some((warning) => warning.code === 'protocol_unregistered_without_entries'), true);
});

test('protocol_updated diff between new-format items: seven arrays always, sorted like storage', () => {
  const before = storedStage({ confirmedAnomalies: ['K_OLD'] });
  const state = empty({ protocolRules: [before] });
  const next = { ...sent(before),
    stages: [stage('IF_A_PR003', 'IF_A_PR002', 'FILE.WRITER', 'CH_C'), stage('IF_A_PR002', 'IF_A_PR001', 'DB.UPDATER', 'CH_B'), stage('IF_A_PR001')],
    compositions: [['IF_A_PR003', 'IF_A_PR002', 'IF_A_PR001'], ['IF_A_PR001', 'IF_A_PR002']], confirmedAnomalies: ['K_NEW'], severity: 'warning' };
  const updated = save([next], {}, { state });
  assert.deepEqual(updated.changes, [{ type: 'protocol_updated', id: before.id, interfaceId: 'IF_A', diff: {
    stagesAdded: ['IF_A_PR003'], stagesRemoved: [], stagesChanged: ['IF_A_PR002'],
    compositionsAdded: [['IF_A_PR001', 'IF_A_PR002', 'IF_A_PR003']], compositionsRemoved: [], confirmedAdded: ['K_NEW'], confirmedRemoved: ['K_OLD'],
    severity: ['critical', 'warning'] } }]);
  const [rule] = updated.snapshot.protocolRules;
  assert.deepEqual([rule.id, rule.createdAtRevision, rule.updatedAtRevision, rule.source], [before.id, 2, 9, before.source], 'id, createdAtRevision and item source are kept');
  // 켜기만 바꾸면 protocol_disabled만, 같은 내용(순서만 다름)이면 변경 없음 → 전체가 같으면 409.
  const reordered = { ...sent(before), stages: reverse(before.stages), compositions: [reverse(before.compositions[0])], confirmedAnomalies: reverse(before.confirmedAnomalies) };
  assert.deepEqual(save([{ ...reordered, enabled: false }], {}, { state }).changes.map((change) => change.type), ['protocol_disabled']);
  assert.equal(saveCode([reordered], {}, { state }), 'rule_set_unchanged');
  const onlyConfirmed = save([{ ...reordered, confirmedAnomalies: ['K_OLD', 'K_2'] }], {}, { state });
  assert.deepEqual(onlyConfirmed.changes[0].diff, { stagesAdded: [], stagesRemoved: [], stagesChanged: [], compositionsAdded: [], compositionsRemoved: [],
    confirmedAdded: ['K_2'], confirmedRemoved: [] }, 'arrays stay even when empty; no severity key when unchanged');
  assert.equal(onlyConfirmed.summary.protocolUpdated, 1);
});

test('format change keeps the id and lists both formats (formatChanged)', () => {
  const oldItem = storedPath();
  const toStages = save([{ id: oldItem.id, interfaceId: 'IF_B', stages: [stage('IF_B_PR001')], compositions: [['IF_B_PR001']], confirmedAnomalies: [],
    severity: 'warning', enabled: true }], {}, { state: empty({ protocolRules: [oldItem] }) });
  assert.deepEqual(toStages.changes, [{ type: 'protocol_updated', id: oldItem.id, interfaceId: 'IF_B', diff: { formatChanged: ['paths', 'stages'],
    pathsAdded: [], pathsRemoved: [['CH_A'], ['CH_A', 'CH_B']], stagesAdded: ['IF_B_PR001'], stagesRemoved: [], stagesChanged: [],
    compositionsAdded: [['IF_B_PR001']], compositionsRemoved: [], confirmedAdded: [], confirmedRemoved: [] } }]);
  const [converted] = toStages.snapshot.protocolRules;
  assert.deepEqual([converted.id, converted.createdAtRevision, converted.updatedAtRevision, 'paths' in converted, converted.source], [oldItem.id, 2, 9, false, oldItem.source]);
  const newItem = storedStage();
  const toPaths = save([{ id: newItem.id, interfaceId: 'IF_A', paths: [{ channels: ['CH_X'] }], severity: 'info', enabled: true }], {},
    { state: empty({ protocolRules: [newItem] }) });
  assert.deepEqual(toPaths.changes[0].diff, { formatChanged: ['stages', 'paths'], pathsAdded: [['CH_X']], pathsRemoved: [],
    stagesAdded: [], stagesRemoved: ['IF_A_PR001', 'IF_A_PR002'], stagesChanged: [], compositionsAdded: [], compositionsRemoved: [['IF_A_PR001', 'IF_A_PR002']],
    confirmedAdded: [], confirmedRemoved: [], severity: ['critical', 'info'] });
  const [back] = toPaths.snapshot.protocolRules;
  assert.deepEqual([back.paths, 'stages' in back, 'compositions' in back, 'confirmedAnomalies' in back], [[{ channels: ['CH_X'], source: null }], false, false, false]);
  // 같은 id로 형식을 바꿔도 interfaceId는 불변(v3.6 그대로).
  assert.equal(saveCode([{ ...sent(newItem), interfaceId: 'IF_Z' }], {}, { state: empty({ protocolRules: [newItem] }) }), `protocol_rule_interface_immutable:${newItem.id}`);
});

test('protocolOptions: omitted keeps the current value, a different list adds protocol_options_updated', () => {
  const v4State = empty({ protocolRules: [storedStage()] });
  const keep = sent(storedStage());
  // v4 행(키 없음) 뒤 첫 v5 저장도 내용이 같으면 409(rule-set.md v5.3) — 본문 생략이든, 기본값을 다른 순서로 보내든.
  assert.equal(saveCode([keep], {}, { state: v4State }), 'rule_set_unchanged');
  assert.equal(saveCode([keep], { protocolOptions: { auxiliarySuffixes: ['_STUB', '_GW', '_DEV'] } }, { state: v4State }), 'rule_set_unchanged');
  const changed = save([keep], { protocolOptions: { auxiliarySuffixes: ['_STUB', '_TEST'] } }, { state: v4State });
  assert.deepEqual(changed.changes, [{ type: 'protocol_options_updated', diff: { auxiliarySuffixes: { from: ['_DEV', '_GW', '_STUB'], to: ['_STUB', '_TEST'] } } }]);
  assert.equal(changed.summary.protocolOptionsUpdated, 1);
  assert.deepEqual(changed.snapshot.protocolOptions, { auxiliarySuffixes: ['_STUB', '_TEST'] });
  const v5State = { ...v4State, protocolOptions: { auxiliarySuffixes: ['_STUB', '_TEST'] } };
  const omitted = save([{ ...keep, severity: 'info' }], {}, { state: v5State });
  assert.deepEqual(omitted.snapshot.protocolOptions, { auxiliarySuffixes: ['_STUB', '_TEST'] }, 'omitted = current value');
  assert.ok(!omitted.changes.some((change) => change.type === 'protocol_options_updated'));
  assert.equal(saveCode([keep], { protocolOptions: { auxiliarySuffixes: ['_TEST', '_STUB'] } }, { state: v5State }), 'rule_set_unchanged', 'order does not matter');
  // 빈 목록 = 보조 후보 없음(기본값과 다르다).
  assert.deepEqual(save([keep], { protocolOptions: { auxiliarySuffixes: [] } }, { state: v4State }).snapshot.protocolOptions, { auxiliarySuffixes: [] });
});

test('restore: protocolOptions and new-format items compare on the v5 canonical form', () => {
  const removed = storedStage({ id: 'hard:proto-0000cccc', interfaceId: 'IF_C', createdAtRevision: 4, updatedAtRevision: 5 });
  const snapshotRules = [storedPath(), removed];
  const current = empty({ protocolRules: [storedPath()], protocolOptions: { auxiliarySuffixes: ['_X'] } });
  const restoreBody = (extra = {}) => body({ restoreFromRevision: 5, protocolRules: snapshotRules.map(sent), ...extra });
  // 스냅샷에 protocolOptions가 없으면(v1~v4) 기본값으로 되돌린다.
  const restored = plan(restoreBody(), { state: current, restore: { ...empty(), hardRules: hardBody(), protocolRules: snapshotRules } });
  assert.deepEqual(restored.snapshot.protocolOptions, defaultProtocolOptions());
  assert.deepEqual(restored.changes.map((change) => change.type), ['protocol_added', 'protocol_options_updated']);
  assert.deepEqual(restored.changes[0], { type: 'protocol_added', id: removed.id, interfaceId: 'IF_C', stages: 2, compositions: 1, confirmedAnomalies: 0, restored: true });
  const recreated = restored.snapshot.protocolRules.find((rule) => rule.id === removed.id);
  assert.deepEqual([recreated.createdAtRevision, recreated.updatedAtRevision, recreated.source], [4, 9, removed.source]);
  // 스냅샷 값이 있으면 그 값. 본문에 넣으면 정규형이 같아야 한다(순서 무관), 다르면 restore_payload_mismatch.
  const withOptions = { ...empty(), hardRules: hardBody(), protocolRules: snapshotRules, protocolOptions: { auxiliarySuffixes: ['_A', '_B'] } };
  assert.deepEqual(plan(restoreBody(), { state: current, restore: withOptions }).snapshot.protocolOptions, { auxiliarySuffixes: ['_A', '_B'] });
  assert.equal(code(() => plan(restoreBody({ protocolOptions: { auxiliarySuffixes: ['_B', '_A'] } }), { state: current, restore: withOptions })), 'passed');
  assert.equal(code(() => plan(restoreBody({ protocolOptions: { auxiliarySuffixes: ['_A'] } }), { state: current, restore: withOptions })), 'restore_payload_mismatch');
  assert.equal(code(() => plan(restoreBody({ protocolOptions: null }), { state: current, restore: withOptions })), 'restore_payload_mismatch');
  // 새 형식 항목 내용이 스냅샷과 다르면 mismatch(정렬 순서만 다르면 같음, source는 비교 밖).
  const shuffled = snapshotRules.map(sent).map((rule) => (rule.stages ? { ...rule, stages: reverse(rule.stages), source: { other: 1 } } : rule));
  assert.equal(code(() => plan(body({ restoreFromRevision: 5, protocolRules: shuffled }), { state: current, restore: withOptions })), 'passed');
  const edited = snapshotRules.map(sent).map((rule) => (rule.stages ? { ...rule, confirmedAnomalies: ['K'] } : rule));
  assert.equal(code(() => plan(body({ restoreFromRevision: 5, protocolRules: edited }), { state: current, restore: withOptions })), 'restore_payload_mismatch');
  const asPaths = snapshotRules.map(sent).map((rule) => (rule.stages ? { id: rule.id, interfaceId: rule.interfaceId, paths: [{ channels: ['A'] }], severity: rule.severity,
    enabled: rule.enabled } : rule));
  assert.equal(code(() => plan(body({ restoreFromRevision: 5, protocolRules: asPaths }), { state: current, restore: withOptions })), 'restore_payload_mismatch',
    'a different format is a different item');
});

// ---------------------------------------------------------------------------------------------------------------
// Detector 대조(배포 안전 장치, rule-set.md v5.6 — v3·v4 시험과 같은 방식)

const SCRIPT = `
import json, sys
sys.path.insert(0, sys.argv[1])
from detector.operational_state import rule_set_content_hash
print(json.dumps([rule_set_content_hash(snapshot, 5) for snapshot in json.loads(sys.stdin.read())]))
`;

test('the Detector in this repository computes hash v5 the same way as this API (deploy guard)', () => {
  const saved = save([staged({ confirmedAnomalies: ['K_B', 'K_A'] }), pathed({ paths: [{ channels: ['CH_B'] }, { channels: ['CH_A', 'CH_B'] }] })],
    { protocolOptions: { auxiliarySuffixes: ['_GW', 'X:Y', '\u{10400}', 'X-Y', '\u{FF3F}DEV'] } }).snapshot;
  const cases = [reversedInput(contractValue('v5-a').canonical, { withoutOptions: true }), reversedInput(contractValue('v5-b').canonical), saved];
  let run = null;
  for (const python of process.platform === 'win32' ? ['python', 'python3'] : ['python3', 'python']) {
    const result = spawnSync(python, ['-I', '-c', SCRIPT, workerRoot], { input: JSON.stringify(cases), encoding: 'utf8' });
    if (!result.error) { run = result; break; }
  }
  assert.ok(run, 'python is required for the Detector hash v5 guard');
  assert.equal(run.status, 0, run.stderr);
  assert.deepEqual(JSON.parse(run.stdout), cases.map((snapshot) => contentHash(snapshot, 5)));
});
