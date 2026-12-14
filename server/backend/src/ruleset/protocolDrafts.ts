import type { Pool } from 'pg';
import { RuleSetError } from './ruleSetContract.js';
import { RELATION_CONTRACT_VERSION, latestRelationJobs, relationJobOf } from './ruleCandidates.js';

/**
 * 프로토콜 설정 [관측 구성으로 초안 만들기] — 가장 최근 성공한 Trainer `recommend_relations` 결과의 `protocolStageDrafts`를 읽는다
 * (trainer-service.md "프로토콜 단계 구성 초안" 절, contracts/protocol-settings-ui.md 2절). 새 표 없음, 결과를 고치지 않는다.
 * - 결과가 없거나 그 결과에 `protocolStageDrafts` 키가 없으면(`protocolPathDrafts`만 있는 12/14 전 결과 포함) `state: "protocol_drafts_unavailable"` + 사유.
 *   빈 초안·가짜 초안으로 바꾸지 않고, 옛 `protocolPathDrafts`를 새 모양으로 바꿔 내지도 않는다(옛 키는 읽지 않는다).
 * - 키가 있는데 모양이 계약과 다르면 503 `protocol_drafts_invalid`(해석하지 않음). 초안 버전이 다르면 503 `protocol_drafts_version_unsupported`.
 * - 검사를 통과한 값은 Trainer 값 그대로 낸다(목록은 인터페이스 객체에서 `stages`·`compositions`만 빼고 길이를 더한다).
 */
type Queryable = Pick<Pool, 'query'>;
type Json = Record<string, unknown>;
export const PROTOCOL_DRAFT_VERSION = 1;
const STATUSES = ['draft', 'insufficient_evidence'] as const;
const INTERFACE_MAX = 512;
/** parameters에서 보는 양의 정수 키(protocol-settings-ui.md 2절). 그 밖의 키(설명 문자열 등)는 보지 않는다. */
const LIMIT_KEYS = ['minTransactions', 'rarePercent', 'maxStages', 'maxProcessRows', 'maxOutputStages', 'maxVariants', 'maxAuxiliaryProcessIds',
  'maxOutputCompositions'] as const;

const object = (value: unknown): value is Json => typeof value === 'object' && value !== null && !Array.isArray(value);
const count = (value: unknown): value is number => Number.isSafeInteger(value) && (value as number) >= 0;
const positive = (value: unknown): value is number => Number.isSafeInteger(value) && (value as number) > 0;
const text = (value: unknown): value is string => typeof value === 'string';
const texts = (value: unknown): value is string[] => Array.isArray(value) && value.every(text);
const invalid = () => new RuleSetError('protocol_drafts_invalid', 503);
const check = (ok: boolean) => { if (!ok) throw invalid(); };

type Limits = { reasonOrder: readonly string[]; maxOutputStages: number; maxVariants: number; maxAuxiliaryProcessIds: number; maxOutputCompositions: number };

/** 사유별 건수: 키는 결과 `parameters.reasonOrder` 안, 값은 0 이상 정수. */
const reasonsValid = (value: unknown, order: readonly string[]) => object(value) && Object.entries(value).every(([key, n]) => order.includes(key) && count(n));
/** 단계 정의 세 값: `dependsOn`은 null(시작) 또는 문자열, 어댑터·채널은 문자열. */
const definitionValid = (raw: Json) => (raw.dependsOn === null || text(raw.dependsOn)) && text(raw.adapterType) && text(raw.channelId) && count(raw.transactions);

function checkStage(raw: unknown, limits: Limits) {
  check(object(raw) && text(raw.processId) && definitionValid(raw));
  const stage = raw as Json;
  if (stage.variants === undefined) return check(stage.omittedVariants === undefined);
  const variants = stage.variants;
  check(Array.isArray(variants) && variants.length >= 2 && variants.length <= limits.maxVariants && count(stage.omittedVariants));
  for (const variant of variants as unknown[]) check(object(variant) && definitionValid(variant));
}

function checkComposition(raw: unknown) {
  check(object(raw));
  const composition = raw as Json;
  const ids = composition.processIds;
  check(texts(ids) && ids.length > 0 && new Set(ids).size === ids.length && count(composition.transactions) && typeof composition.rare === 'boolean'
    && typeof composition.ratio === 'number' && Number.isFinite(composition.ratio) && composition.ratio >= 0 && composition.ratio <= 1);
}
/** 같은 `processIds` 집합 비교 키(순서 무관). */
const setKey = (ids: string[]) => JSON.stringify([...ids].sort());

function checkInterface(raw: unknown, limits: Limits) {
  check(object(raw) && text(raw.interfaceId) && (STATUSES as readonly unknown[]).includes(raw.status)
    && count(raw.transactions) && count(raw.completeTransactions) && reasonsValid(raw.excludedReasons, limits.reasonOrder));
  const item = raw as Json;
  const { auxiliary, stages, compositions, omittedCompositions } = item;
  check(object(auxiliary) && count(auxiliary.transactions) && texts(auxiliary.processIds) && auxiliary.processIds.length <= limits.maxAuxiliaryProcessIds
    && count(auxiliary.omittedProcessIds));
  check(Array.isArray(stages) && stages.length <= limits.maxOutputStages && count(item.omittedStages));
  for (const stage of stages as unknown[]) checkStage(stage, limits);
  const processIds = (stages as Json[]).map((stage) => stage.processId as string);
  check(new Set(processIds).size === processIds.length);
  check(Array.isArray(compositions) && compositions.length <= limits.maxOutputCompositions && count(item.distinctCompositions)
    && object(omittedCompositions) && count(omittedCompositions.compositions) && count(omittedCompositions.transactions));
  for (const composition of compositions as unknown[]) checkComposition(composition);
  const keys = (compositions as Json[]).map((composition) => setKey(composition.processIds as string[]));
  check(new Set(keys).size === keys.length);
}

/**
 * `protocolStageDrafts` 전체 검사(trainer-service.md 결과 모양, protocol-settings-ui.md 2절 엄격 검사). 통과하면 Trainer 값을 그대로 돌려준다.
 * 인터페이스 `interfaceId`는 결과 안에서 유일해야 한다.
 */
export function parseProtocolDrafts(raw: unknown) {
  if (!object(raw)) throw invalid();
  if (raw.version !== PROTOCOL_DRAFT_VERSION) throw new RuleSetError('protocol_drafts_version_unsupported', 503);
  const parameters = raw.parameters;
  check(object(parameters) && texts(parameters.auxiliarySuffixes) && texts(parameters.reasonOrder)
    && LIMIT_KEYS.every((key) => positive((parameters as Json)[key])));
  const p = parameters as Json;
  const limits: Limits = {
    reasonOrder: p.reasonOrder as string[], maxOutputStages: p.maxOutputStages as number, maxVariants: p.maxVariants as number,
    maxAuxiliaryProcessIds: p.maxAuxiliaryProcessIds as number, maxOutputCompositions: p.maxOutputCompositions as number,
  };
  check(Array.isArray(raw.interfaces) && reasonsValid(raw.excludedReasons, limits.reasonOrder) && count(raw.transactionIdMissingRows));
  const interfaces = raw.interfaces as Json[];
  for (const item of interfaces) checkInterface(item, limits);
  check(new Set(interfaces.map((item) => item.interfaceId)).size === interfaces.length);
  return {
    version: raw.version as number,
    split: raw.split ?? null,
    parameters: p,
    excludedReasons: raw.excludedReasons as Json,
    transactionIdMissingRows: raw.transactionIdMissingRows as number,
    interfaces: interfaces as (Json & { interfaceId: string; status: (typeof STATUSES)[number]; stages: unknown[]; compositions: unknown[] })[],
  };
}

export function parseProtocolDraftQuery(query: Record<string, unknown>): string | null {
  if (Object.keys(query).some((key) => key !== 'interfaceId')) throw new RuleSetError('unknown_protocol_draft_filter');
  const value = query.interfaceId;
  if (value === undefined) return null;
  if (!text(value) || !value || [...value].length > INTERFACE_MAX) throw new RuleSetError('invalid_interface_id');
  return value;
}

/**
 * GET /api/rule-set/protocol-drafts[?interfaceId=] — 목록은 인터페이스 요약(`stages`·`compositions` 대신 `listedStages`·`listedCompositions`),
 * interfaceId가 있으면 그 인터페이스의 Trainer 객체 그대로. 결과에 없으면 `interface: null`(학습 기간에 관측되지 않음 — 오류 아님).
 */
export async function readProtocolDrafts(db: Queryable, interfaceId: string | null) {
  const { latest, succeeded } = await latestRelationJobs(db);
  const latestJob = latest && relationJobOf(latest);
  if (!succeeded) return { state: 'protocol_drafts_unavailable' as const, reason: 'no_result' as const, latestJob };
  const result = succeeded.result;
  if (!object(result)) throw invalid();
  if (result.relationContractVersion !== RELATION_CONTRACT_VERSION) throw new RuleSetError('rule_candidate_contract_unsupported', 503);
  if (!('protocolStageDrafts' in result)) return { state: 'protocol_drafts_unavailable' as const, reason: 'not_in_result' as const, latestJob, job: relationJobOf(succeeded) };
  const drafts = parseProtocolDrafts(result.protocolStageDrafts);
  const period = object(result.period) ? result.period : {};
  const selected = interfaceId === null ? undefined : drafts.interfaces.find((item) => item.interfaceId === interfaceId) ?? null;
  return {
    state: 'available' as const,
    latestJob,
    job: relationJobOf(succeeded),
    snapshotId: text(result.snapshotId) ? result.snapshotId : null,
    sourceId: text(result.sourceId) ? result.sourceId : null,
    period: { from: text(period.from) ? period.from : null, until: text(period.until) ? period.until : null },
    version: drafts.version,
    split: drafts.split,
    parameters: drafts.parameters,
    excludedReasons: drafts.excludedReasons,
    transactionIdMissingRows: drafts.transactionIdMissingRows,
    interfaces: drafts.interfaces.map(({ stages, compositions, ...summary }) => ({ ...summary, listedStages: stages.length, listedCompositions: compositions.length })),
    ...(selected === undefined ? {} : { interface: selected }),
  };
}
