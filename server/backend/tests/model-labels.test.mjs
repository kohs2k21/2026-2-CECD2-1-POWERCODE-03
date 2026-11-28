import assert from 'node:assert/strict';
import { test } from 'node:test';
import { METHOD_CATALOG, frameOfMethod, mlMethod, modelLabel } from '../dist/ruleset/methodCatalog.js';
import { decisionModelLabels } from '../dist/services/analysisReadModel.js';
import { ActiveSetError, checkFrameOccupancy, checkFrames, rowModelCount, snapshotModels } from '../dist/services/activeModelSet.js';

// 모델 이름표(analysis-ui.md `mlModels`, operations-ui.md `models[].methodName·frame`): 틀은 카탈로그 방법 항목의 frame(method-catalog v3) 그대로.
test('frame comes from the catalog frame field', () => {
  assert.equal(frameOfMethod(mlMethod('iforest')), 'row');
  assert.equal(frameOfMethod(mlMethod('minibatch_kmeans')), 'row', 'executable.window=true does not make it a trend model');
  assert.equal(frameOfMethod(mlMethod('eif')), 'trend');
  assert.equal(frameOfMethod(undefined), null);
  assert.equal(frameOfMethod({ frame: 'window' }), null);
  assert.equal(frameOfMethod({ frame: 'trend', inputRequirements: { unit: 'process_row' } }), 'trend', 'unit is not read any more');
  assert.deepEqual(Object.keys(METHOD_CATALOG.frames).sort(), ['row', 'trend']);
  assert.equal(METHOD_CATALOG.frames.row.recommendedMethodId, null, 'no recommendation before experiments');
});

// 두 틀 — 활성 집합 규칙(model-version.md): 틀 일치 → 틀당 1개 → 탐지 방법 0개는 행 틀 모델만 센다.
const rejects = (run, code) => assert.throws(run, (error) => error instanceof ActiveSetError && error.code === code && error.status === 422, code);
test('frame match: catalog vs version row vs restored snapshot entry', () => {
  assert.doesNotThrow(() => checkFrames([{ modelKey: 'iforest', frame: 'row', versionFrame: 'row' }]));
  rejects(() => checkFrames([{ modelKey: 'iforest', frame: 'row', versionFrame: 'trend' }]), 'frame_mismatch:ml:iforest');
  rejects(() => checkFrames([{ modelKey: 'iforest', frame: 'row', versionFrame: 'row' }, { modelKey: 'x', frame: 'row', versionFrame: 'row', snapshotFrame: 'trend' }]), 'frame_mismatch:ml:x');
  assert.doesNotThrow(() => checkFrames([{ modelKey: 'iforest', frame: 'row', versionFrame: 'row', snapshotFrame: 'row' }]));
});
test('one model per frame, row models counted for detection_methods_empty', () => {
  assert.doesNotThrow(() => checkFrameOccupancy([{ frame: 'row' }, { frame: 'trend' }]));
  assert.doesNotThrow(() => checkFrameOccupancy([]));
  rejects(() => checkFrameOccupancy([{ frame: 'row' }, { frame: 'trend' }, { frame: 'row' }]), 'active_frame_occupied:row');
  rejects(() => checkFrameOccupancy([{ frame: 'trend' }, { frame: 'trend' }]), 'active_frame_occupied:trend');
  assert.equal(rowModelCount([{ frame: 'trend' }]), 0, 'a trend model alone is not a PROCESS method');
  assert.equal(rowModelCount([{ frame: 'row' }, { frame: 'trend' }]), 1);
});

test('modelLabel adds catalog name and frame, unknown keys stay null', () => {
  assert.deepEqual(modelLabel('iforest'), { modelKey: 'iforest', methodName: 'Isolation Forest', frame: 'row' });
  assert.deepEqual(modelLabel('lof'), { modelKey: 'lof', methodName: null, frame: null });
});

test('decisionModelLabels collects ML keys from stored evidence once, in order', () => {
  const v4 = { schemaVersion: 4, methodResults: [
    { methodId: 'hard:process-status', category: 'hard' },
    { methodId: 'ml:iforest', category: 'ml' },
    { methodId: 'ml:lof', category: 'ml' },
    { methodId: 'ml:', category: 'ml' },
  ], models: [{ modelKey: 'iforest' }] };
  assert.deepEqual(decisionModelLabels(v4), [
    { modelKey: 'iforest', methodName: 'Isolation Forest', frame: 'row' },
    { modelKey: 'lof', methodName: null, frame: null },
  ]);
  assert.deepEqual(decisionModelLabels({ schemaVersion: 3, models: [{ modelKey: 'iforest', anomalous: false }, { modelKey: '' }] }),
    [{ modelKey: 'iforest', methodName: 'Isolation Forest', frame: 'row' }], 'v3 models[]');
  assert.deepEqual(decisionModelLabels(null), []);
  assert.deepEqual(decisionModelLabels({ schemaVersion: 4, methodResults: [] }), []);
});

// 저장하는 스냅샷 항목의 frame은 'row'|'trend' 문자열만(키 없음·null → row). Detector는 null을 형식 오류(invalid_active_model_set)로 본다.
test('snapshot entries never carry a null frame', () => {
  const read = snapshotModels({ models: [
    { configVersionId: 'a', modelKey: 'iforest', activatedAtRevision: 1 },
    { configVersionId: 'b', modelKey: 'iforest', frame: null, activatedAtRevision: 2 },
    { configVersionId: 'c', modelKey: 'eif', frame: 'trend', displayName: 'C', activatedAtRevision: 3 },
  ] });
  assert.deepEqual(read.map((model) => model.frame), ['row', 'row', 'trend']);
  const written = JSON.parse(JSON.stringify({ models: read }));
  assert.ok(written.models.every((model) => typeof model.frame === 'string' && model.frame !== ''), 'serialized as strings');
  assert.deepEqual(snapshotModels({}), []);
});
