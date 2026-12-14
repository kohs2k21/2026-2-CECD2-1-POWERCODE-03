import { isStageRule, type ProtocolStage, type RuleSetState } from "../ruleSetApi";
import { CONFIRMED_KEY_MAX, codePointLength, compositionSortKey, count, pathReasonText, protocolEntry, sameDefinition } from "./protocolLabels";

/**
 * 단계 구성 확인 근거 `evidence.protocolReview` version 2(protocol-rules.md 17절)와 알림 v2 묶음(protocol-settings-ui.md 5.1절) 공용 읽기·문구·상태.
 * 알림 목록·분석 상세가 같은 판별·같은 상태 계산을 쓴다. 문장은 protocol-settings-ui.md 4.1절 [사용자 확인 문구].
 */
export type ReviewKind = "stage_changed" | "combination_new" | "interface_new";
export type ReviewLevel = "review" | "info";
export type ReviewStageStatus = "known" | "changed" | "new";
export type ReviewStage = ProtocolStage & { status: ReviewStageStatus; registered?: Omit<ProtocolStage, "processId"> };
export type ProtocolReviewV2 = {
  kind: ReviewKind;
  level: ReviewLevel;
  interfaceId: string;
  protocolRuleId: string | null;
  ruleSetRevision: number | null;
  compositionKey: string | null;
  stages: ReviewStage[];
  auxiliary: string[];
  processCount: number | null;
  stagesReason: string | null;
};
export type ReviewResolution = "added" | "confirmed" | null;

type Obj = Record<string, unknown>;
const obj = (value: unknown): value is Obj => typeof value === "object" && value !== null && !Array.isArray(value);
const kinds: readonly ReviewKind[] = ["stage_changed", "combination_new", "interface_new"];
const statuses: readonly ReviewStageStatus[] = ["known", "changed", "new"];
const levelOf = (kind: ReviewKind): ReviewLevel => (kind === "combination_new" ? "info" : "review");
const strOrNull = (value: unknown) => value === null || typeof value === "string";

const readDefinition = (value: unknown): Omit<ProtocolStage, "processId"> | null =>
  obj(value) && strOrNull(value.dependsOn) && typeof value.adapterType === "string" && typeof value.channelId === "string"
    ? { dependsOn: value.dependsOn as string | null, adapterType: value.adapterType, channelId: value.channelId } : null;
const readStage = (value: unknown): ReviewStage | null => {
  if (!obj(value) || typeof value.processId !== "string") return null;
  const definition = readDefinition(value);
  const status = statuses.find((item) => item === value.status);
  if (!definition || !status) return null;
  const registered = status === "changed" ? readDefinition(value.registered) : null;
  if (status === "changed" && !registered) return null;
  return { processId: value.processId, ...definition, status, ...(registered ? { registered } : {}) };
};

/**
 * v2 판별(protocol-settings-ui.md 5.1절): 객체, version 2, kind 셋 중 하나, level이 kind와 맞음, interfaceId 비지 않은 문자열,
 * compositionKey 비지 않은 문자열 또는 null, stages 배열. 단계 원소 형식이 틀리면 전체를 버린다(일부 단계만 보이면 비교 뜻이 바뀐다).
 */
export const readProtocolReviewV2 = (value: unknown): ProtocolReviewV2 | null => {
  if (!obj(value) || value.version !== 2) return null;
  const kind = kinds.find((item) => item === value.kind);
  if (!kind || value.level !== levelOf(kind) || typeof value.interfaceId !== "string" || !value.interfaceId) return null;
  const key = value.compositionKey;
  if (!(key === null || (typeof key === "string" && key !== "")) || !Array.isArray(value.stages)) return null;
  const stages = value.stages.map(readStage);
  if (stages.some((stage) => stage === null)) return null;
  const revision = value.ruleSetRevision;
  return {
    kind, level: levelOf(kind), interfaceId: value.interfaceId,
    protocolRuleId: typeof value.protocolRuleId === "string" ? value.protocolRuleId : null,
    ruleSetRevision: Number.isSafeInteger(revision) && (revision as number) >= 0 ? (revision as number) : null,
    compositionKey: key as string | null,
    stages: stages as ReviewStage[],
    auxiliary: Array.isArray(value.auxiliary) ? value.auxiliary.filter((item): item is string => typeof item === "string") : [],
    processCount: Number.isSafeInteger(value.processCount) && (value.processCount as number) >= 0 ? (value.processCount as number) : null,
    stagesReason: typeof value.stagesReason === "string" && value.stagesReason ? value.stagesReason : null,
  };
};

/**
 * 묶음 상태(protocol-rules.md 20절·protocol-settings-ui.md 5.1절, 읽을 때 현재 룰 세트와 대조 — 항목 켜짐 여부는 보지 않음): confirmed → added → null.
 * 분석 상세가 관리자 명령을 보일지 정할 때 쓴다(알림 항목은 서버가 같은 규칙으로 계산한 `resolution`을 쓴다).
 */
export const reviewResolution = (state: RuleSetState, review: Pick<ProtocolReviewV2, "interfaceId" | "compositionKey" | "stages" | "processCount">): ReviewResolution => {
  const entry = protocolEntry(state, review.interfaceId);
  if (!entry || !isStageRule(entry)) return null;
  if (review.compositionKey !== null && entry.confirmedAnomalies.includes(review.compositionKey)) return "confirmed";
  if (!review.stages.length) return entry.stages.length > 0 ? "added" : null;
  const allKnown = review.stages.every((stage) => entry.stages.some((item) => item.processId === stage.processId && sameDefinition(item, stage)));
  const key = compositionSortKey(review.stages.map((stage) => stage.processId));
  // 행이 빠진 거래의 구성은 조합 조건을 보지 않는다(5.1절 — 미리 반영이 조합을 더하지 않으므로).
  return allKnown && (rowsMissing(review) || entry.compositions.some((composition) => compositionSortKey(composition) === key)) ? "added" : null;
};

/** [이상으로 확정]을 둘 수 있는가(5.1절): 구성 키가 있고, 항목이 이전 형식이 아님. 키 길이는 따로(`keyTooLong`) — 버튼 대신 4.1절 문장. */
export const canConfirm = (state: RuleSetState | undefined, review: Pick<ProtocolReviewV2, "interfaceId" | "compositionKey">) => {
  if (review.compositionKey === null) return false;
  if (!state) return false;
  const entry = protocolEntry(state, review.interfaceId);
  return !entry || isStageRule(entry);
};
export const keyTooLong = (key: string | null) => key !== null && codePointLength(key) > CONFIRMED_KEY_MAX;

/** 알림 제목(4.1절). */
export const reviewHeadlines: Record<ReviewKind, string> = {
  stage_changed: "정상 프로토콜 확인 · 단계 구성 변경 확인 필요",
  combination_new: "정상 프로토콜 확인 · 처음 보는 조합(참고)",
  interface_new: "정상 프로토콜 확인 · 등록되지 않은 인터페이스 확인 필요",
};
/** 분석 상세 칸 이름(4.1절). */
export const reviewBoxTitles: Record<ReviewKind, string> = {
  stage_changed: "구성 변경 확인 필요",
  combination_new: "처음 보는 조합(참고)",
  interface_new: "등록되지 않은 인터페이스 확인 필요",
};
/** 표시 등급(protocol-rules.md 20절): review = 확인 필요, info = 참고. */
export const reviewLevelLabels: Record<ReviewLevel, string> = { review: "확인 필요", info: "참고" };
export const reviewStatusLabels: Record<ReviewStageStatus, string> = { known: "같음", changed: "바뀜", new: "새 단계" };
export const reviewResolutionLabels: Record<"added" | "confirmed", string> = { added: "정상 프로토콜에 추가됨", confirmed: "이상으로 확정됨" };
/** 비교할 단계가 0개(`stages: []`·`stagesReason: null` — 모든 단계가 보조 단계로 빠짐, protocol-rules.md 17절). 4.1절 문구. */
export const NO_COUNTED_STAGES = "비교할 단계가 없음(모두 보조 단계)";
/** 행이 빠진 거래의 구성인가(protocol-settings-ui.md 5.1절): `processCount`가 있고 단계 수 < `processCount`. */
export const rowsMissing = (review: Pick<ProtocolReviewV2, "stages" | "processCount">) =>
  review.processCount !== null && review.stages.length < review.processCount;
/** 행이 빠진 거래의 구성을 [정상 프로토콜에 추가]로 열 때(조합은 더하지 않음) — 4.1절 문구. */
export const ROWS_MISSING_APPLIED = "알림의 단계 정의를 정상 프로토콜에 반영했습니다(바뀐 단계 정의 교체·새 단계). 이 구성은 단계 행이 빠진 거래에서 나와 조합에는 더하지 않았습니다. 저장하면 새 버전이 되고, 저장한 뒤 시작하는 판정부터 적용됩니다. 이미 기록된 판정은 다시 판정하지 않습니다.";
/** 위 경우 조합이 0개면 함께(4.1절 문구, rule-set.md v5.3 12번). */
export const COMPOSITIONS_NEEDED = "조합을 1개 이상 추가해야 저장할 수 있습니다.";
/** 행이 빠진 거래의 구성을 이상으로 확정할 때 확인창 경고(4.1절 문구). */
export const ROWS_MISSING_CONFIRM = "이 구성은 단계 행이 빠진 거래에서 나왔습니다. 확정하면 그 뒤 같은 모양으로 단계 행이 빠진 거래도 이상으로 판정합니다.";
/** 구성을 만들 수 없을 때 표시(4.1절): 사유가 있으면 "구성을 만들 수 없음 · <사유>", 없으면(모두 보조 단계) "비교할 단계가 없음(모두 보조 단계)". */
export const stagesReasonText = (review: Pick<ProtocolReviewV2, "stagesReason">) =>
  review.stagesReason ? `구성을 만들 수 없음 · ${pathReasonText(review.stagesReason)}` : NO_COUNTED_STAGES;

/**
 * 알림 본문(4.1절 그대로): `인터페이스 <ID> · 바뀐 단계 n · 새 단계 m · 판정 N건`, 구성을 못 만들면 `인터페이스 <ID> · 구성을 만들 수 없음 · <사유> · 판정 N건`,
 * 비교할 단계가 0개면 `인터페이스 <ID> · 비교할 단계가 없음(모두 보조 단계) · 판정 N건`. 분석 상세 칸은 칸 설명에 인터페이스가 있어 `stagesReasonText`만 쓴다.
 */
export const reviewSubject = (review: Pick<ProtocolReviewV2, "interfaceId" | "stages" | "stagesReason">, decisions: number) => {
  const head = `인터페이스 ${review.interfaceId}`;
  const tail = `판정 ${count(decisions)}건`;
  if (!review.stages.length) return `${head} · ${stagesReasonText(review)} · ${tail}`;
  const changed = review.stages.filter((stage) => stage.status === "changed").length;
  const added = review.stages.filter((stage) => stage.status === "new").length;
  return `${head} · 바뀐 단계 ${count(changed)} · 새 단계 ${count(added)} · ${tail}`;
};

/** [이상으로 확정] 확인창 문장(4.1절). 항목이 없으면 확정 전용 항목을 만든다는 문장, 행 빠짐 거래 구성이면 경고를 붙인다. */
export const confirmAnomalyMessage = (interfaceId: string, creates: boolean, missing = false) =>
  `${interfaceId}의 이 구성을 이상으로 확정합니다. 저장한 뒤 시작하는 판정부터 같은 구성을 이상으로 판정합니다. 이미 정상으로 기록된 같은 구성의 판정은 다시 판정하지 않습니다.`
  + (creates ? " 이 인터페이스에 이상으로 확정한 구성만 있는 항목을 만듭니다." : "")
  + (missing ? ` ${ROWS_MISSING_CONFIRM}` : "");
export const CONFIRM_ANOMALY = "이상으로 확정";
export const ADD_TO_PROTOCOL = "정상 프로토콜에 추가";

/** [정상 프로토콜에 추가]가 상세로 넘기는 값(5.1절 미리 반영). */
export type AlertStages = { decisionId: string; compositionKey: string | null; stages: ReviewStage[]; processCount: number | null };
export type ProtocolStageAlertState = { returnTo?: string; alertStages?: AlertStages };
