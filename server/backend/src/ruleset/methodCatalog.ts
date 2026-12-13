import { readFileSync } from 'node:fs';

/**
 * 방법 카탈로그. 정본은 레지스트리 생성물 server/contracts/method-catalog.json(method-catalog.md)이고 이 모듈은 그 파일을 읽기만 한다.
 * 파일은 개발(src)·빌드(dist) 모두 이 모듈에서 세 단계 위이며, 배포 이미지는 backend/Dockerfile이 같은 상대 위치(/contracts)에 넣는다.
 * 파일이 없거나 형식이 다르면 시작에서 실패한다(값을 코드에서 대신 채우지 않는다).
 */
export type SoftRuleOperator = 'gte' | 'gt' | 'lte' | 'lt';
type ColumnNode = { op: 'column'; table: 'EC_PROCESS_MONITORING'; column: string };
type DerivedAst = { op: 'datetime_diff'; unit: 'ms'; args: [ColumnNode, ColumnNode] } | { op: 'divide'; args: [ColumnNode, ColumnNode] };
export type SoftRuleField = {
  fieldId: string; displayName: string; description?: string; valueType: 'integer' | 'number'; unit: string;
  source: { kind: 'column'; column: string; ruleDslField: string } | { kind: 'derived'; ast: DerivedAst };
  operators: readonly SoftRuleOperator[]; displayPrecision: number; displayPrecisionMode?: 'fixed' | 'significant';
  status: 'supported'; sourceMissingPolicy?: Record<string, 'not_applicable' | 'unavailable'>;
  sourceRef: { path: string; lines: string; commit: string }; notes?: string;
};
type ParameterRule = {
  type?: 'integer' | 'number' | 'string' | 'boolean'; const?: unknown; enum?: unknown[];
  minimum?: number; maximum?: number; exclusiveMinimum?: number; exclusiveMaximum?: number;
};
export type ModelFrame = 'row' | 'trend';
export type MlMethod = {
  methodId: string; kind: 'ml'; displayName: string; status: string; methodVersion: string; frame: ModelFrame; resultCode: string;
  executable: { process: boolean; window: boolean; trend: boolean }; executableReason?: { process?: string; window?: string; trend?: string };
  parameterSchema: { additionalProperties?: boolean; required?: string[]; properties: Record<string, ParameterRule>; allOf?: unknown[] };
  defaults: Record<string, unknown> | null; inputRequirements: Record<string, unknown>;
};
type MethodCatalog = {
  catalogVersion: string; generatedFrom: { gitRef: string }; categoryDisplayNames: Record<'hard' | 'soft' | 'ml', string>;
  hardRules: Record<string, unknown>;
  softRule: { displayName: string; instanceIdPattern: string; operators: readonly SoftRuleOperator[]; severities: readonly string[]; maxRules: number; thresholdSerialization: string };
  /** 이상 징후 규칙의 창 규칙 종류(창 변화 규칙 robust z, rule-set.md v4). 선택 키 */
  trendRule?: { displayName: string; kind: string; instanceIdPattern: string; severities: readonly string[]; maxRules: number;
    thresholdRange: { exclusiveMinimum: number; maximum: number }; lookbackMinutes: readonly number[]; defaultLookbackMinutes: number;
    thresholdPolicy: string; parameterSchema: Record<string, unknown> };
  softRuleFields: readonly SoftRuleField[]; methods: readonly MlMethod[];
  /** 틀 이름·틀별 추천(method-catalog.md 틀·결과 코드·틀별 추천 절, v3). */
  frames: Record<ModelFrame, { displayName: string; recommendedMethodId: string | null; recommendedParameters: Record<string, unknown> | null; evidence: unknown }>;
};
const FRAMES: readonly ModelFrame[] = ['row', 'trend'];

function readCatalog(): MethodCatalog {
  const value = JSON.parse(readFileSync(new URL('../../../contracts/method-catalog.json', import.meta.url), 'utf8'));
  if (typeof value?.catalogVersion !== 'string' || !Array.isArray(value.softRuleFields) || !Array.isArray(value.methods) || !value.softRule) {
    throw new Error('method_catalog_invalid');
  }
  // 활성 집합 틀 검사가 방법별 frame에 기대므로 v3 틀 값이 없거나 다르면 시작에서 실패한다.
  if (!FRAMES.every((frame) => typeof value.frames?.[frame]?.displayName === 'string') ||
      !value.methods.every((method: { frame?: unknown }) => FRAMES.includes(method.frame as ModelFrame))) throw new Error('method_catalog_invalid');
  return value;
}

/** `GET /api/jobs/capabilities`의 `methodCatalog`(method-catalog.md 조회 API). */
export const METHOD_CATALOG = readCatalog();
export const CATALOG_VERSION = METHOD_CATALOG.catalogVersion;
export const SOFT_RULE = METHOD_CATALOG.softRule;
export const TREND_RULE_CATALOG = METHOD_CATALOG.trendRule ?? null;
export const SOFT_RULE_FIELDS = METHOD_CATALOG.softRuleFields;
export const ML_METHODS = METHOD_CATALOG.methods;
export const softRuleField = (fieldId: string) => SOFT_RULE_FIELDS.find((field) => field.fieldId === fieldId);

/** `ml:<model_key>`의 `<model_key>`. */
export const modelKeyOf = (method: Pick<MlMethod, 'methodId'>) => method.methodId.slice(method.methodId.indexOf(':') + 1);
export const mlMethod = (modelKey: unknown) =>
  typeof modelKey === 'string' ? ML_METHODS.find((method) => modelKeyOf(method) === modelKey) : undefined;

/**
 * 머신러닝 모델의 틀(method-catalog.md 틀·결과 코드·틀별 추천 절): 카탈로그 방법 항목의 `frame` 그대로. 카탈로그에 없으면 null.
 * `executable.window`로 틀을 정하지 않는다.
 */
export const frameOfMethod = (method: Pick<MlMethod, 'frame'> | undefined): ModelFrame | null =>
  method && FRAMES.includes(method.frame) ? method.frame : null;
/**
 * 그 방법의 틀에서 서버가 학습·실행할 수 있는가(method-catalog.md 틀 절): 행 = `executable.process`, 시계열 = `executable.trend`.
 * 워커 `MlMethod.trainable`과 같은 판단이다. 카탈로그에 없으면 false.
 */
export const executableInFrame = (method: Pick<MlMethod, 'frame' | 'executable'> | undefined): boolean =>
  method?.frame === 'trend' ? method.executable.trend === true : method?.frame === 'row' && method.executable.process === true;
/**
 * 응답에 덧붙이는 모델 이름표(analysis-ui.md `mlModels`, operations-ui.md `models[]`): 키 그대로 + 카탈로그 표시 이름·틀.
 * 카탈로그에 없는 키(옛 데이터 등)는 methodName·frame을 null로 둔다(지어내지 않음).
 */
export type ModelLabel = { modelKey: string; methodName: string | null; frame: ModelFrame | null };
export const modelLabel = (modelKey: string): ModelLabel => {
  const method = mlMethod(modelKey);
  return { modelKey, methodName: method?.displayName ?? null, frame: frameOfMethod(method) };
};

const finite = (value: unknown): value is number => typeof value === 'number' && Number.isFinite(value);
const plain = (value: unknown): value is Record<string, unknown> => Boolean(value) && typeof value === 'object' && !Array.isArray(value);
const onlyKeys = (value: Record<string, unknown>, expected: string[]) =>
  Object.keys(value).length === expected.length && expected.every((key) => Object.hasOwn(value, key));
export type ConditionalRule = { key: string; value: unknown; dependent: string; defaultValue: unknown };
/**
 * `parameterSchema.allOf`의 조건부 키 규칙(worker `methods.registry.conditional_rules`와 같은 꼴 하나만):
 * `{if: {properties: {K: {const: V}}, required: [K]}, then: {properties: {X: {default: D}}}, else: {not: {required: [X]}}}`.
 * K가 V일 때만 X를 받고(없으면 워커가 D로 채움), 아니면 X를 보내면 안 된다. 다른 꼴이 있으면 null(검사 불가 → 거절).
 */
export function conditionalRules(schema: MlMethod['parameterSchema']): ConditionalRule[] | null {
  const rules = schema.allOf ?? [];
  if (!Array.isArray(rules)) return null;
  const parsed: ConditionalRule[] = [];
  for (const rule of rules) {
    if (!plain(rule) || !onlyKeys(rule, ['if', 'then', 'else'])) return null;
    const { if: condition, then, else: otherwise } = rule;
    if (!plain(condition) || !onlyKeys(condition, ['properties', 'required']) || !plain(condition.properties)) return null;
    const [key, ...restKeys] = Object.keys(condition.properties);
    const expected = condition.properties[key];
    if (key === undefined || restKeys.length || !plain(expected) || !onlyKeys(expected, ['const']) ||
        !Array.isArray(condition.required) || condition.required.length !== 1 || condition.required[0] !== key) return null;
    if (!plain(then) || !onlyKeys(then, ['properties']) || !plain(then.properties)) return null;
    const [dependent, ...restDependents] = Object.keys(then.properties);
    const annotation = then.properties[dependent];
    if (dependent === undefined || restDependents.length || !plain(annotation) || !onlyKeys(annotation, ['default'])) return null;
    if (!plain(otherwise) || !onlyKeys(otherwise, ['not']) || !plain(otherwise.not) || !onlyKeys(otherwise.not, ['required']) ||
        !Array.isArray(otherwise.not.required) || otherwise.not.required.length !== 1 || otherwise.not.required[0] !== dependent) return null;
    if (!Object.hasOwn(schema.properties, dependent) || (schema.required ?? []).includes(dependent)) return null;
    parsed.push({ key, value: expected.const, dependent, defaultValue: annotation.default });
  }
  return parsed;
}
/** 요청의 `parameters`를 기본값 위에 얹어 `parameterSchema` 검사. worker `methods.registry.validate_parameters`와 같은 부분집합이다. */
export function parametersValid(method: MlMethod, parameters: unknown): boolean {
  if (parameters === undefined || parameters === null) return true;
  if (typeof parameters !== 'object' || Array.isArray(parameters)) return false;
  const schema = method.parameterSchema;
  const rules = conditionalRules(schema);
  if (rules === null) return false;
  const merged: Record<string, unknown> = { ...(method.defaults ?? {}), ...(parameters as Record<string, unknown>) };
  if (rules.some((rule) => merged[rule.key] !== rule.value && Object.hasOwn(merged, rule.dependent))) return false;
  if (schema.additionalProperties === false && Object.keys(merged).some((key) => !Object.hasOwn(schema.properties, key))) return false;
  if ((schema.required ?? []).some((key) => !Object.hasOwn(merged, key))) return false;
  return Object.entries(schema.properties).every(([key, rule]) => {
    if (!Object.hasOwn(merged, key)) return true;
    const value = merged[key];
    if ('const' in rule && value !== rule.const) return false;
    if (rule.enum && !rule.enum.includes(value)) return false;
    if (rule.type === 'integer' && !Number.isSafeInteger(value)) return false;
    if (rule.type === 'number' && !finite(value)) return false;
    if (rule.type === 'string' && typeof value !== 'string') return false;
    if (rule.type === 'boolean' && typeof value !== 'boolean') return false;
    if (rule.type !== 'integer' && rule.type !== 'number') return true;
    const number = value as number;
    return !(rule.minimum !== undefined && number < rule.minimum) && !(rule.maximum !== undefined && number > rule.maximum) &&
      !(rule.exclusiveMinimum !== undefined && number <= rule.exclusiveMinimum) && !(rule.exclusiveMaximum !== undefined && number >= rule.exclusiveMaximum);
  });
}
