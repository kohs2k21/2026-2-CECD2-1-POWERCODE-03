import assert from 'node:assert/strict';
import { test } from 'node:test';
import { featureSetCapability, TRAINER_CAPABILITIES } from '../dist/routes/trainerContract.js';

const field = { op: 'field', field: 'P.total_count' };
const ratio = () => ({ op: 'group_ratio', groupBy: ['P.adapter_type', 'P.process_id'], fallbackGroupBy: 'P.adapter_type', minDenominator: '1', value: field });
const member = (expression = field, requiresFit = false) => ({ name: 'count_value', position: 0, expression, requiresFit });
const accepted = value => assert.equal(featureSetCapability([value]).supported, true);
const rejected = value => assert.equal(featureSetCapability([value]).supported, false);

test('catalog supports exactly the executable recipe and four evaluation families', () => {
  // 틀마다 학습 가능한 방법 1개: 행 iforest(executable.process), 시계열 trend-iforest(executable.trend).
  assert.deepEqual(TRAINER_CAPABILITIES.models.filter(x => x.supported).map(x => x.key), ['iforest', 'trend-iforest']);
  assert.deepEqual(TRAINER_CAPABILITIES.evaluationFamilies, ['rule_ml', 'synthetic', 'execution_cost', 'operational']);
});
test('plain, arithmetic, fitted, and typed derived expressions are discoverable', () => {
  accepted(member());
  accepted(member({ op: 'ratio', left: field, right: field }));
  for (const op of ['group_median', 'group_centered']) accepted(member({ op, groupBy: 'P.adapter_type', value: field }, true));
  accepted(member(ratio(), true));
  accepted(member({ op: 'derived', outputType: 'boolean', unit: 'boolean', provenance: {},
    ast: { op: 'is_missing', args: [{ op: 'column', table: 'EC_PROCESS_MONITORING', column: 'END_TIME' }] } }));
});
test('prepared columns remain unavailable to raw training and identify the dedicated dataset path', () => {
  for (const name of ['prepared_value', 'startTimeHourSin']) {
    assert.deepEqual(featureSetCapability([{ name, position: 0, requiresFit: false,
      expression: { op: 'prepared_column', column: name, inputStage: 'model_input' } }]),
    { supported: false, reason: 'prepared_dataset_path_required' });
  }
  assert.deepEqual(featureSetCapability([member({ op: 'unregistered_operation' })]),
    { supported: false, reason: 'unsupported_feature_definition' });
});
test('invalid source, AST, group, and requiresFit never claim support', () => {
  for (const expression of [
    { op: 'field', field: 'P.password' },
    { op: 'field', field: 'P.total_count', ignored: true },
    { op: 'group_median', groupBy: 'P.adapter_type' },
    { op: 'add', left: { op: 'execute' }, right: field },
    { op: 'group_centered', groupBy: 'P.channel_id', value: field },
    { op: 'add', left: { op: 'group_median', groupBy: 'P.adapter_type', value: field }, right: field },
  ]) rejected(member(expression, expression.op.startsWith('group_')));
  rejected(member(field, true));
  rejected(member({ op: 'group_median', groupBy: 'P.adapter_type', value: field }, false));
  rejected(member(ratio(), false));
});
test('group_ratio accepts only the fixed key, fallback and denominator (same as Python GROUP_RATIO_FIXED)', () => {
  for (const change of [{ groupBy: ['P.process_id', 'P.adapter_type'] }, { groupBy: ['P.adapter_type'] }, { groupBy: 'P.adapter_type' },
    { fallbackGroupBy: 'P.process_id' }, { minDenominator: '2' }, { minDenominator: 1 }, { unit: 'ratio' },
    { value: { op: 'group_centered', groupBy: 'P.adapter_type', value: field } }, { value: ratio() }]) {
    rejected(member({ ...ratio(), ...change }, true));
  }
  const { fallbackGroupBy, ...missing } = ratio();
  rejected(member(missing, true));
  rejected(member({ op: 'group_centered', groupBy: 'P.adapter_type', value: ratio() }, true));
  assert.deepEqual(TRAINER_CAPABILITIES.fittedFeatures.operations, ['group_median', 'group_centered', 'group_ratio']);
  assert.deepEqual(TRAINER_CAPABILITIES.fittedFeatures.ratio, { operation: 'group_ratio', groupBy: ['P.adapter_type', 'P.process_id'],
    fallbackGroupBy: 'P.adapter_type', minDenominator: '1', unknownKey: 'adapter_fallback' });
});
test('invalid feature ordering, duplicate output names, empty and oversized sets reject', () => {
  for (const members of [[], [{ ...member(), position: 1 }], [{ ...member(), name: 'bad-name' }], [{ ...member(), name: 'valid_name\n' }],
    [member(), { ...member(), position: 1 }], Array.from({ length: 33 }, (_, i) => ({ ...member(), name: `value_${i}`, position: i }))]) {
    assert.equal(featureSetCapability(members).supported, false);
  }
});
test('derived units and bounded tree depth are enforced', () => {
  const time = column => ({ op: 'column', table: 'EC_PROCESS_MONITORING', column });
  const ast = { op: 'datetime_diff', args: [time('END_TIME'), time('START_TIME')], unit: 'ms' };
  accepted(member({ op: 'derived', ast, outputType: 'number', unit: 'ms', provenance: {} }));
  rejected(member({ op: 'derived', ast, outputType: 'number', unit: 's', provenance: {} }));
  let expression = field;
  for (let i = 0; i < 4; i++) expression = { op: 'add', left: expression, right: field };
  rejected(member(expression));
});
