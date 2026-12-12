/** Versioned Trainer discovery; capabilities are not training/evaluation results. */
import { FITTED_OPERATIONS, GROUP_RATIO_FIXED, validateFeatureExpression } from './trainerFeatureValidation.js';
import { METHOD_CATALOG, ML_METHODS, executableInFrame, modelKeyOf } from '../ruleset/methodCatalog.js';
import { SYNTHETIC_PROFILES, SYNTHETIC_CATALOG_VERSION, staticSpecHash } from './syntheticEvaluationContract.js';
export const TRAINER_CONTRACT = 'trainer-service-v1';
export const EVALUATION_FAMILIES = ['rule_ml', 'synthetic', 'execution_cost', 'operational'] as const;
/**
 * 학습 제외 구간: Trainer가 모델 버전(v3) 학습에 선정 정책 v2로 적용한다(trainer-service.md 선정 정책 v2 절). `excludedIntervals`는 v3 키라
 * 이 값을 실은 요청은 v3 학습으로만 접수된다(`detectionPolicy`가 함께 오면 400 `invalid_detection_policy`). false로 두면 접수·capabilities·화면이
 * 함께 닫힌다. 학습 기간 기준은 아래 `snapshot.timeBasis` 하나만 지원한다.
 */
export const TRAINING_EXCLUSION_SUPPORTED = true as boolean;
export const TRAINER_CAPABILITIES = {
  contractVersion: TRAINER_CONTRACT,
  methodCatalog: METHOD_CATALOG,
  // supported = 그 방법의 틀에서 학습 가능(행 executable.process, 시계열 executable.trend). 틀은 methodCatalog.methods[].frame.
  models: ML_METHODS.map(method => ({ key: modelKeyOf(method), displayName: method.displayName, supported: executableInFrame(method) })),
  evaluationFamilies: EVALUATION_FAMILIES,
  // group_ratio는 키(groupBy 2열) 중앙값으로 나누고, 학습에 없던 키는 어댑터 중앙값(fallbackGroupBy)으로 나눈다(trainer-service.md).
  fittedFeatures: { operations: FITTED_OPERATIONS, groupBy: ['P.adapter_type'],
    unknownGroup: 'missing', fitSplit: 'train',
    ratio: { operation: 'group_ratio', ...GROUP_RATIO_FIXED, unknownKey: 'adapter_fallback' } },
  snapshot: { timeBasis: 'persisted_at', splitVersion: 'execution-block-v1' },
  training: { excludedIntervals: TRAINING_EXCLUSION_SUPPORTED },
  syntheticProfiles: { catalogVersion: SYNTHETIC_CATALOG_VERSION,
    limits: { seedMax: 2147483647, targetRowsMax: 100, repetitionsMax: 5, scenariosMax: 4, attemptsMax: 20 },
    items: Object.values(SYNTHETIC_PROFILES).map(profile => ({ ...profile, staticSpecHash: staticSpecHash(profile),
      unsupportedScenarios: profile.profileId === 'esb-process-research-v1'
        ? [{ scenario: 'P01', reason: 'synthetic_P01_semantics_unconfirmed' }] : [] })) },
};

type Member = { name: string; position: number; expression: Record<string, unknown>; requiresFit: boolean };
export function featureSetCapability(members: Member[]): { supported: boolean; reason: string | null } {
  if (members.some(member => member.expression?.op === 'prepared_column')) return { supported: false, reason: 'prepared_dataset_path_required' };
  if (!members.length || members.length > 32 || new Set(members.map(x => x.name)).size !== members.length ||
      members.some((m, i) => m.position !== i || typeof m.name !== 'string' || m.name.trim() !== m.name ||
        !/^[a-z][a-z0-9_]{1,63}$/.test(m.name))) return { supported: false, reason: 'invalid_feature_set' };
  for (const member of members) {
    const expression = member.expression;
    try { validateFeatureExpression(expression); } catch { return { supported: false, reason: 'unsupported_feature_definition' }; }
    if (!expression || typeof expression !== 'object') return { supported: false, reason: 'invalid_feature_definition' };
    const fitted = FITTED_OPERATIONS.includes(String(expression.op));
    // 그룹 조건은 validateFeatureExpression이 식마다 이미 검사했다(group_median·group_centered = P.adapter_type, group_ratio = 고정 조합).
    if (member.requiresFit !== fitted) {
      return { supported: false, reason: 'unsupported_fitted_feature' };
    }
    if (!['field', 'add', 'subtract', 'ratio', 'derived', ...FITTED_OPERATIONS].includes(String(expression.op))) {
      return { supported: false, reason: 'unsupported_feature_operation' };
    }
  }
  return { supported: true, reason: null };
}
