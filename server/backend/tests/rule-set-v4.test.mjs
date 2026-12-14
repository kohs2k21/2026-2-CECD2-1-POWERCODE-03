// 룰 세트 v4(창 변화 규칙 `trendRules`, rule-set.md v4): 정규 객체·hash 기준값, Detector와 같은 hash(배포 안전 장치), 저장 검증·변경 요약.
import assert from 'node:assert/strict';
import { spawnSync } from 'node:child_process';
import path from 'node:path';
import { test } from 'node:test';
import { fileURLToPath } from 'node:url';
import {
  CONTENT_HASH_VERSION, RuleSetError, canonicalJson, canonicalObject, contentHash, parseRuleSetRequest, planRuleSetChange, projectHardRules,
} from '../dist/ruleset/ruleSetContract.js';
import { HARD_RULES } from '../dist/ruleset/hardRuleCatalog.js';
import { parseTrendReferenceJobRequest } from '../dist/ruleset/trendReferences.js';
import { TREND_RULE_CATALOG } from '../dist/ruleset/methodCatalog.js';
import { TREND_RULE_ID_PREFIX, TREND_RULE_KIND, TREND_RULE_MAX, TREND_RULE_THRESHOLD_MAX } from '../dist/ruleset/ruleSetContract.js';

const here = path.dirname(fileURLToPath(import.meta.url));
const workerRoot = process.env.DETECTOR_WORKER_ROOT ?? path.resolve(here, '../../worker');
const REFERENCE = '44444444-4444-4444-4444-444444444444';
const OTHER_REFERENCE = '55555555-5555-4555-8555-555555555555';
const RULE = { id: 'soft:trend_robust_z-0000000a', kind: 'robust_z', name: '창 변화', threshold: 3.71, severity: 'warning', enabled: true,
  referenceId: REFERENCE, createdAtRevision: 3, updatedAtRevision: 3 };
// (v4-a): worker tests/test_rule_set_v4.py와 같은 입력·값.
const V4_A = { hardRules: [{ id: 'hard:unregistered-interface', enabled: true, severity: 'warning' }], softRules: [], relationRules: [], protocolRules: [],
  trendRules: [{ ...RULE, id: 'soft:trend_robust_z-0000000b', threshold: 5.22, enabled: false, severity: 'critical' }, RULE] };
const V4_A_CANONICAL = '{"hardRules":[{"enabled":true,"id":"hard:unregistered-interface","severity":"warning"}],"protocolRules":[],"relationRules":[],'
  + '"softRules":[],"trendRules":[{"enabled":true,"id":"soft:trend_robust_z-0000000a","kind":"robust_z",'
  + '"referenceId":"44444444-4444-4444-4444-444444444444","severity":"warning","threshold":"3.71"},'
  + '{"enabled":false,"id":"soft:trend_robust_z-0000000b","kind":"robust_z",'
  + '"referenceId":"44444444-4444-4444-4444-444444444444","severity":"critical","threshold":"5.22"}]}';
const V4_A_HASH = '9c5d76b767fbaa7a274ff5599bec3465095e7b47b822d9e38efbbcdea181b4f7';

test('v4 canonical object and hash match the contract vector (v4-a)', () => {
  assert.equal(CONTENT_HASH_VERSION, 5, 'new saves are v5 (rule-set.md v5); v4 rows are still read and compared at version 4');
  assert.equal(canonicalJson(canonicalObject(V4_A, 4)), V4_A_CANONICAL);
  assert.equal(contentHash(V4_A, 4), V4_A_HASH);
  const base = { ...V4_A, trendRules: undefined };
  assert.notEqual(contentHash(base, 4), contentHash(base, 3), 'v4 always carries trendRules');
  assert.ok(!('trendRules' in canonicalObject(V4_A, 3)));
});

const references = new Map([[REFERENCE, { id: REFERENCE, sourceId: 's', lookbackMinutes: 30 }], [OTHER_REFERENCE, { id: OTHER_REFERENCE, sourceId: 's', lookbackMinutes: 30 }]]);
const hardBody = () => HARD_RULES.map((rule) => ({ id: rule.id, enabled: true, ...(rule.editable.includes('severity') ? { severity: rule.severity } : {}) }));
const empty = () => ({ hardRules: projectHardRules(HARD_RULES.map((rule) => ({ ...rule, enabled: true }))), softRules: [], relationRules: [], protocolRules: [], trendRules: [] });
const body = (trendRules, extra = {}) => parseRuleSetRequest({ expectedRevision: 1, hardRules: hardBody(), softRules: [], relationRules: [], protocolRules: [],
  ...(trendRules === undefined ? {} : { trendRules }), ...extra });
const newRule = (overrides = {}) => ({ id: null, clientRef: 't1', kind: 'robust_z', name: '창 변화 규칙', threshold: 3.71, severity: 'warning', enabled: true,
  referenceId: REFERENCE, ...overrides });
let counter = 0;
const plan = (request, { state = empty(), restore = null, preview = false } = {}) => planRuleSetChange({
  request, current: state, restore, activeModelCount: 0, nextRevision: 9, trendReferences: references,
  assignId: preview ? () => null : (prefix) => `${prefix}${(counter += 1).toString(16).padStart(8, '0')}`,
});
const code = (fn) => { try { fn(); } catch (error) { assert.ok(error instanceof RuleSetError, String(error)); return error.code; } return 'passed'; };

test('API window-rule constants match the generated method catalog block', () => {
  assert.ok(TREND_RULE_CATALOG);
  assert.equal(TREND_RULE_CATALOG.kind, TREND_RULE_KIND);
  assert.equal(TREND_RULE_CATALOG.maxRules, TREND_RULE_MAX);
  assert.equal(TREND_RULE_CATALOG.thresholdRange.maximum, TREND_RULE_THRESHOLD_MAX);
  assert.equal(TREND_RULE_CATALOG.instanceIdPattern, `^${TREND_RULE_ID_PREFIX}[0-9a-f]{8}$`);
  assert.equal(TREND_RULE_CATALOG.thresholdPolicy, 'trend-rule-alert-budget-v1');
  const budget = TREND_RULE_CATALOG.parameterSchema.properties.alertBudgetPerDay;
  assert.deepEqual([budget.minimum, budget.maximum, budget.default], [1, 48, 6]);
  assert.deepEqual([...TREND_RULE_CATALOG.lookbackMinutes], [15, 30, 60]);
});

test('adding, updating and removing window rules', () => {
  const added = plan(body([newRule()]));
  const [rule] = added.snapshot.trendRules;
  assert.match(rule.id, /^soft:trend_robust_z-[0-9a-f]{8}$/);
  assert.deepEqual({ ...rule, id: null }, { id: null, kind: 'robust_z', name: '창 변화 규칙', threshold: 3.71, severity: 'warning', enabled: true,
    referenceId: REFERENCE, createdAtRevision: 9, updatedAtRevision: 9 });
  assert.deepEqual(added.changes.map((change) => change.type), ['trend_rule_added']);
  assert.equal(added.summary.trendRuleAdded, 1);
  const state = { ...empty(), trendRules: [rule] };
  const keep = { ...newRule(), id: rule.id, clientRef: undefined };
  delete keep.clientRef;
  const updated = plan(body([{ ...keep, threshold: 4.5, referenceId: OTHER_REFERENCE }]), { state });
  assert.deepEqual(updated.changes, [{ type: 'trend_rule_updated', id: rule.id, name: '창 변화 규칙',
    diff: { threshold: [3.71, 4.5], referenceId: [REFERENCE, OTHER_REFERENCE] } }]);
  assert.equal(plan(body([{ ...keep, enabled: false }]), { state }).changes[0].type, 'trend_rule_disabled');
  assert.deepEqual(plan(body([]), { state }).changes, [{ type: 'trend_rule_removed', id: rule.id, name: '창 변화 규칙' }]);
  // 본문에 trendRules가 없으면 지금 창 규칙 그대로(v4 전 화면의 저장이 지우지 않음) → 다른 변경이 없으면 무변경 409
  assert.equal(code(() => plan(body(undefined), { state })), 'rule_set_unchanged');
  assert.equal(code(() => plan(body([keep]), { state })), 'rule_set_unchanged');
  // 이름만 바꿔도 저장한다(hash 밖이지만 이름 비교)
  assert.equal(plan(body([{ ...keep, name: '새 이름' }]), { state }).changes[0].type, 'trend_rule_updated');
});

test('window rule validation codes', () => {
  assert.equal(code(() => plan(body([newRule({ kind: 'other' })]))), 'trend_rule_kind_unknown:t1');
  for (const threshold of [0, -1, 10.0001]) assert.equal(code(() => plan(body([newRule({ threshold })]))), 'trend_rule_threshold_invalid:t1');
  assert.equal(code(() => plan(body([newRule({ threshold: 10 })]))), 'passed');
  assert.equal(code(() => plan(body([newRule({ severity: 'high' })]))), 'trend_rule_severity_invalid:t1');
  assert.equal(code(() => plan(body([newRule({ referenceId: '66666666-6666-4666-8666-666666666666' })]))), 'trend_rule_reference_unknown:t1');
  assert.equal(code(() => plan(body([newRule({ referenceId: 'nope' })]))), 'trend_rule_reference_unknown:t1');
  assert.equal(code(() => plan(body([newRule({ name: '  ' })]))), 'trend_rule_name_invalid');
  const soft = { id: null, clientRef: 's1', name: '창 변화 규칙', field: 'elapsed_ms', operator: 'gt', threshold: 1, severity: 'info', enabled: true };
  assert.equal(code(() => plan(body([newRule()], { softRules: [soft] }))), 'trend_rule_name_duplicate');
  const five = [1, 2, 3, 4, 5].map((index) => newRule({ clientRef: `t${index}`, name: `규칙 ${index}` }));
  assert.equal(code(() => plan(body(five))), 'trend_rule_limit_exceeded');
  assert.equal(code(() => plan(body([{ ...newRule(), id: 'soft:trend_robust_z-deadbeef', clientRef: undefined }]))), 'trend_rule_unknown:soft:trend_robust_z-deadbeef');
  assert.throws(() => body([{ ...newRule(), extra: 1 }]), (error) => error.code === 'invalid_rule_set_request');
  assert.throws(() => body('x'), (error) => error.code === 'invalid_rule_set_request');
});

test('window rules are not counted as row detection methods', () => {
  const hard = HARD_RULES.map((rule) => ({ id: rule.id, enabled: false, ...(rule.editable.includes('severity') ? { severity: rule.severity } : {}) }));
  const request = parseRuleSetRequest({ expectedRevision: 1, hardRules: hard, softRules: [], relationRules: [], protocolRules: [], trendRules: [newRule()],
    confirmHardRuleDisable: true });
  assert.equal(code(() => plan(request)), 'detection_methods_empty');
});

test('restore recreates removed window rules from the snapshot', () => {
  const stored = { ...empty(), hardRules: hardBody(), trendRules: [RULE] };
  const restored = plan(body(undefined, { restoreFromRevision: 3 }), { restore: stored });
  assert.deepEqual(restored.changes.filter((change) => change.type.startsWith('trend')), [{ type: 'trend_rule_added', id: RULE.id, name: RULE.name, restored: true }]);
  const { createdAtRevision, updatedAtRevision, ...sent } = RULE;
  assert.equal(code(() => plan(body([{ ...sent, threshold: 4 }], { restoreFromRevision: 3 }), { restore: stored })), 'restore_payload_mismatch');
});

test('trend reference job request', () => {
  assert.deepEqual(parseTrendReferenceJobRequest({ snapshotId: REFERENCE.toUpperCase() }), { snapshotId: REFERENCE, lookbackMinutes: 30, alertBudgetPerDay: 6 });
  for (const bad of [{}, { snapshotId: 'x' }, { snapshotId: REFERENCE, lookbackMinutes: 20 }, { snapshotId: REFERENCE, alertBudgetPerDay: 0 },
    { snapshotId: REFERENCE, alertBudgetPerDay: 49 }, { snapshotId: REFERENCE, alertBudgetPerDay: 6.5 }, { snapshotId: REFERENCE, extra: 1 }]) {
    assert.throws(() => parseTrendReferenceJobRequest(bad), (error) => error.code === 'invalid_trend_reference_job_request');
  }
});

const SCRIPT = `
import json, sys
sys.path.insert(0, sys.argv[1])
from detector.operational_state import rule_set_content_hash
print(json.dumps([rule_set_content_hash(snapshot, 4) for snapshot in json.loads(sys.stdin.read())]))
`;

test('the Detector in this repository computes hash v4 the same way as this API (deploy guard)', () => {
  const saved = plan(body([newRule(), newRule({ clientRef: 't2', name: '둘째', threshold: 0.5, enabled: false, severity: 'critical' })])).snapshot;
  const cases = [V4_A, saved];
  let run = null;
  for (const python of process.platform === 'win32' ? ['python', 'python3'] : ['python3', 'python']) {
    const result = spawnSync(python, ['-I', '-c', SCRIPT, workerRoot], { input: JSON.stringify(cases), encoding: 'utf8' });
    if (!result.error) { run = result; break; }
  }
  assert.ok(run, 'python is required for the Detector hash v4 guard');
  assert.equal(run.status, 0, run.stderr);
  assert.deepEqual(JSON.parse(run.stdout), cases.map((snapshot) => contentHash(snapshot, 4)));
});
