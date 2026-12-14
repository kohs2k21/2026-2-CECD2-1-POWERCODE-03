import { isStageRule, type ProtocolDrafts, type ProtocolRule, type ProtocolStage, type RuleSetState } from "../ruleSetApi";

/**
 * 프로토콜 설정 화면 문구(contracts/protocol-settings-ui.md 4절). 근거:
 * - 화면·버튼 이름: 사용자 결정 11/13 "프로토콜 설정"(룰 설정 하위, 목록 → 상세)·"정상 프로토콜"·"허용 경로"·[관측 경로로 초안 만들기]
 * - 판정 문장: protocol-rules.md 1절 "거래 완료 때 그 인터페이스 허용 경로에 없으면 이상", 4.1 기능 켜짐 정의
 * - 미등록 규칙 이름·조건: 내장 하드룰 `hard:unregistered-interface` displayName·conditionText(서버 값 그대로 표시)
 * - 사유 이름: protocol-rules.md 3.4 표(관계 후보 화면 reasonLabels와 겹치는 것은 같은 이름)
 * 새 문장은 protocol-settings-ui.md 4절 목록에 함께 적는다.
 */
export const PROTOCOL_LIST_LEAD = "인터페이스별 허용 경로(거치는 채널 순서 전체)를 등록합니다. 켜진 항목이 있으면 거래 완료 때 그 인터페이스의 허용 경로에 없는 경로는 이상으로 판정합니다.";
export const UNREGISTERED_RULE_ID = "hard:unregistered-interface";
/** 서버 경고 protocol_unregistered_without_entries와 같은 문장(rule-set.md v3.6 — 문장은 WebUI 결정). */
export const UNREGISTERED_WITHOUT_ENTRIES = "켜진 프로토콜 항목이 없어 등록되지 않은 인터페이스 규칙이 아무것도 판정하지 않습니다.";
export const FIRST_ENTRY_UNREGISTERED = "등록되지 않은 인터페이스의 거래도 이상으로 판정(첫 항목 저장 때 함께 켬, 끌 수 있음)";
export const APPLIES_FROM = "저장 이후 새 판정부터 적용됩니다. 이미 이상으로 기록된 판정은 다시 판정하지 않습니다.";
export const PATHS_EMPTY_ISSUE = "허용 경로를 1개 이상 등록해 주세요";
export const DRAFT_BUTTON = "관측 경로로 초안 만들기";
export const DRAFT_LEAD = "학습 기간에 관측된 경로를 코드가 집계했습니다. 확인한 경로만 골라 허용 경로에 추가하고 저장합니다.";
export const DRAFT_NOT_OBSERVED = "학습 기간에 이 인터페이스의 경로가 관측되지 않았습니다.";
export const CHANNEL_INPUT_HELP = "채널 ID를 한 줄에 하나씩 거치는 순서대로 입력합니다(시작 → … → 끝). 값은 입력한 그대로 저장합니다.";
export const PATHS_MAX = 64;
export const STEPS_MAX = 64;

/**
 * v5 화면 문장(protocol-settings-ui.md 4.1절 [사용자 확인 문구] — 확정은 사용자). 단계 구성(새 형식) 항목·관측 구성 초안·확인 대기에 쓴다.
 * 4.1절에 없는 문장은 PR 본문 "사용자 확인 문구"에 함께 적는다(아래 `[4.1절 밖]` 표시).
 */
export const STAGE_LIST_LEAD = "인터페이스별 정상 프로토콜(단계 구성)을 등록합니다. 거래 완료 때 등록된 단계 구성과 비교해, 바뀐 단계나 처음 보는 조합이 있으면 확인 요청을 보냅니다. 관리자가 이상으로 확정한 구성만 이상으로 판정합니다.";
export const UNREGISTERED_V5 = "등록되지 않은 인터페이스의 거래가 오면 확인 요청을 보냅니다(이상으로 판정하지 않음).";
export const SUFFIXES_HELP = "이 끝말로 끝나는 단계는 PROCESS_COUNT에 들지 않을 때 비교에서 뺍니다.";
export const SUFFIXES_LIMIT = "끝말은 16개까지, 각 32자까지입니다.";
export const OLD_FORMAT = "이전 형식(채널 경로)";
export const NEW_FORMAT = "새 형식";
export const CONVERT_BUTTON = "관측 구성으로 바꾸기";
export const CONVERT_HELP = "관측 초안의 단계 구성으로 이 항목을 바꿉니다. 저장하면 채널 경로는 없어지고 단계 구성으로 비교합니다.";
export const CONVERT_NO_DRAFT = "이 인터페이스의 관측 구성 초안이 없어 바꿀 수 없습니다.";
/** [4.1절 밖] 초안은 있으나 근거 부족(완결 거래 < minTransactions)일 때 — 계약 3.1 "근거 부족이면 단추를 끄고 사유를 보인다". */
export const CONVERT_INSUFFICIENT = "이 인터페이스의 관측 구성 초안이 근거 부족이라 바꿀 수 없습니다.";
export const STAGE_DRAFT_BUTTON = "관측 구성으로 초안 만들기";
export const STAGE_DRAFT_LEAD = "학습 기간에 단계 행이 모두 있는 거래(완결 거래)로 단계 정의와 조합을 집계했습니다. 확인한 구성만 골라 추가하고 저장합니다.";
export const VARIANTS_HELP = "정의가 둘 이상인 단계입니다. 쓸 정의를 고르세요.";
export const STAGES_LIMIT = "단계는 64개까지입니다";
export const COMPOSITIONS_LIMIT = "조합은 64개까지입니다";
export const CONFIRMED_LIMIT = "이상으로 확정한 구성은 64개까지입니다";
export const KEY_TOO_LONG = "이 구성은 너무 길어 이상으로 확정할 수 없습니다";
export const CONFIRM_ONLY = "이상으로 확정한 구성만 있는 항목입니다. 정상 구성을 등록하려면 단계와 조합을 추가하세요.";
export const ALERT_APPLIED = "알림의 구성을 정상 프로토콜에 반영했습니다(바뀐 단계 정의 교체·새 단계·조합 추가). 저장하면 새 버전이 되고, 저장한 뒤 시작하는 판정부터 적용됩니다. 이미 기록된 판정은 다시 판정하지 않습니다.";
export const FROM_ALERT = "알림에서 가져옴";
/** [4.1절 밖] 새 형식 항목의 적용 시점(4.1절 알림 문장의 뒤 두 문장과 같은 뜻). */
export const STAGE_APPLIES_FROM = "저장한 뒤 시작하는 판정부터 적용됩니다. 이미 기록된 판정은 다시 판정하지 않습니다.";
/** [4.1절 밖] v5 첫 항목 저장 때 미등록 인터페이스 규칙 켬(v5에서 이 규칙은 이상이 아니라 확인 요청 — protocol-rules.md 15절). */
export const FIRST_ENTRY_UNREGISTERED_V5 = "등록되지 않은 인터페이스의 거래가 오면 확인 요청(첫 항목 저장 때 함께 켬, 끌 수 있음)";
/** [4.1절 밖] 새 형식 저장 전 확인. */
export const STAGES_EMPTY_ISSUE = "단계를 1개 이상 등록해 주세요";
export const COMPOSITIONS_EMPTY_ISSUE = "조합을 1개 이상 등록해 주세요";
/** 확인 대기 건수(4.1절). */
export const reviewCountText = (review: number, info: number) => `확인 필요 ${count(review)} · 참고 ${count(info)}`;

/** 상한(rule-set.md v5.2). 서버 검증이 최종. */
export const STAGES_MAX = 64;
export const COMPOSITIONS_MAX = 64;
export const CONFIRMED_MAX = 64;
export const CONFIRMED_KEY_MAX = 16384;
export const SUFFIXES_MAX = 16;
export const SUFFIX_LENGTH_MAX = 32;

/** 초안 없음 사유(protocol-settings-ui.md 2절 state). 빈 초안으로 보이지 않게 사유를 그대로 보인다. */
export const draftUnavailableText = (drafts: Extract<ProtocolDrafts, { state: "protocol_drafts_unavailable" }>) =>
  drafts.reason === "no_result"
    // [4.1절 밖] 4절 문장의 "경로"를 "구성"으로 바꾼 것.
    ? "관측 구성 초안 없음 · 성공한 규칙 추천 후보 작업 결과가 없습니다"
    : "관측 구성 초안 없음 · 최근 후보 작업 결과에 단계 구성 집계가 없습니다(다시 만들기 필요)";

/** protocol-rules.md 3.4 사유 → 화면 이름. 모르는 값은 코드 그대로. */
export const pathReasonLabels: Record<string, string> = {
  cross_split: "학습 분할 경계",
  anomaly_label: "이상 라벨 거래",
  no_transaction_row: "거래 행 없음",
  transaction_row_ambiguous: "거래 행 모호",
  interface_absent: "인터페이스 없음",
  graph_truncated: "단계 수 상한 초과",
  process_id_missing: "PROCESS_ID 없음",
  precedes_ambiguous: "선행 모호",
  depend_process_id_missing: "선행 값 없음",
  start_ambiguous: "시작 단계 모호",
  chain_broken: "선행 사슬 끊김",
  channel_absent: "채널 없음",
  channel_ambiguous: "채널 모호",
  path_too_long: "경로 단계 상한 초과",
  routes_too_many: "경로 수 상한 초과",
  // 새 형식(protocol-rules.md 12절 표, protocol-settings-ui.md 4.1절)
  stage_ambiguous: "단계 값 모호",
  stage_value_absent: "단계 값 없음",
  stages_too_many: "비교하는 단계가 64개를 넘음",
  process_count_absent: "PROCESS_COUNT 없음",
  stages_incomplete: "단계 행 빠짐",
  process_count_mismatch: "PROCESS_COUNT보다 단계가 많음",
};
export const pathReasonText = (code: string) => pathReasonLabels[code] ?? code;

/** 비율 표기: 한 자리 내림(규칙 추천 충족률과 같은 방식), 0·1만 정수. */
export const ratioText = (ratio: number) => {
  if (ratio <= 0) return "0%";
  if (ratio >= 1) return "100%";
  const tenth = Math.floor(ratio * 1000) / 10;
  return `${Math.min(99.9, Math.max(0.1, tenth)).toFixed(1)}%`;
};
export const count = (value: number) => value.toLocaleString("ko-KR");

/** 같은 채널 배열(원래 문자열·순서·길이 그대로)인가. 판정 규칙(protocol-rules.md 5.2)과 같은 비교. */
export const samePath = (left: readonly string[], right: readonly string[]) => left.length === right.length && left.every((value, index) => value === right[index]);
export const pathIndex = (paths: readonly (readonly string[])[], channels: readonly string[]) => paths.findIndex((path) => samePath(path, channels));

export const protocolEntry = (state: RuleSetState, interfaceId: string): ProtocolRule | null => (state.protocolRules ?? []).find((rule) => rule.interfaceId === interfaceId) ?? null;
export const unregisteredRule = (state: RuleSetState) => state.hardRules.find((rule) => rule.id === UNREGISTERED_RULE_ID) ?? null;
/** 프로토콜 기능 켜짐 = 켜진 항목이 1개 이상(protocol-rules.md 4.1). */
export const protocolFeatureOn = (state: RuleSetState) => (state.protocolRules ?? []).some((rule) => rule.enabled);

/** 줄마다 채널 하나. 줄 끝 CR만 떼고 값은 그대로(trim 없음 — 서버가 원래 값으로 비교). 빈 줄은 버린다. */
export const parseChannelLines = (text: string) => text.split("\n").map((line) => line.replace(/\r$/, "")).filter((line) => line !== "");

/**
 * v5 룰 세트인가: 행 hash 버전 5 이상, 또는 API가 v5(`protocolOptions`를 항상 싣는다 — rule-set.md v5.2). API v5에서는 모든 저장이 v5 행이 되므로
 * 이 화면에서 저장하는 순간부터 v5 판정이다. v5에서는 미등록 인터페이스 규칙이 이상을 내지 않는다(protocol-rules.md 15절).
 */
export const ruleSetV5 = (state: RuleSetState) => state.contentHashVersion >= 5 || state.protocolOptions !== undefined;

/** 코드 포인트 비교(rule-set.md v3.3·v5.4 — UTF-16 단위 비교·localeCompare 금지). */
export const compareCodePoints = (left: string, right: string) => {
  const [a, b] = [Array.from(left), Array.from(right)];
  for (let index = 0; index < Math.min(a.length, b.length); index++) {
    const diff = a[index].codePointAt(0)! - b[index].codePointAt(0)!;
    if (diff) return diff;
  }
  return a.length - b.length;
};
export const codePointLength = (value: string) => Array.from(value).length;

/** 구성 키 성분 이스케이프(protocol-rules.md 13절): `%` → `%25` 다음 `:` → `%3A` 다음 `|` → `%7C`. */
const escapeKeyPart = (value: string) => value.replaceAll("%", "%25").replaceAll(":", "%3A").replaceAll("|", "%7C");
const unescapeKeyPart = (value: string) => value.replaceAll("%7C", "|").replaceAll("%3A", ":").replaceAll("%25", "%");
/** 구성 키(13절): 단계마다 processId·dependsOn("" = 시작)·어댑터·채널을 이스케이프해 `:`로 잇고, 코드 포인트 순 정렬 뒤 `|`로 잇는다. 단계 0개 = null. */
export const compositionKeyOf = (stages: readonly ProtocolStage[]) =>
  stages.length ? stages.map((stage) => [stage.processId, stage.dependsOn ?? "", stage.adapterType, stage.channelId].map(escapeKeyPart).join(":")).sort(compareCodePoints).join("|") : null;
/** 확정 이상 목록 표시용으로만 구성 키를 푼다(13절). 문법이 맞지 않으면 null(키 원문을 보인다). */
export const parseCompositionKey = (key: string): ProtocolStage[] | null => {
  const stages = key.split("|").map((part) => part.split(":"));
  if (!key || stages.some((parts) => parts.length !== 4)) return null;
  return stages.map((parts) => {
    const [processId, dependsOn, adapterType, channelId] = parts.map(unescapeKeyPart);
    return { processId, dependsOn: dependsOn === "" ? null : dependsOn, adapterType, channelId };
  });
};
/** 조합 정렬 키(rule-set.md v5.4): 원소를 코드 포인트 순으로 정렬해 `%` → `%25`, `:` → `%3A`로 바꿔 `:`로 잇는다. 같은 키 = 같은 조합(집합). */
export const compositionSortKey = (processIds: readonly string[]) =>
  [...processIds].sort(compareCodePoints).map((value) => value.replaceAll("%", "%25").replaceAll(":", "%3A")).join(":");
export const sameDefinition = (left: Omit<ProtocolStage, "processId">, right: Omit<ProtocolStage, "processId">) =>
  left.dependsOn === right.dependsOn && left.adapterType === right.adapterType && left.channelId === right.channelId;
/** 조합 표시: processId를 코드 포인트 순으로(값은 원래 문자열). */
export const sortedIds = (processIds: readonly string[]) => [...processIds].sort(compareCodePoints);

/** 새 형식(단계 구성) 항목인가. 확정 전용 항목(`stages: []`)도 새 형식이다. */
export const stageEntry = (rule: ProtocolRule | null) => (rule && isStageRule(rule) ? rule : null);

/**
 * [4.1절 밖] 새 형식 저장 거절(rule-set.md v5.3 422) 쉬운 말. 배너는 코드를 그대로 보이고 뒤에 이 말을 붙인다(`<코드>:<항목>`의 앞부분으로 찾음).
 * 화면이 먼저 막는 경우가 대부분이고, 이 말은 서버가 거절했을 때만 보인다.
 */
export const protocolSaveErrorLabels: Record<string, string> = {
  protocol_rule_format_invalid: "프로토콜 항목 형식이 맞지 않습니다",
  protocol_stage_invalid: "단계 값이 맞지 않습니다(빈 값·\\N·512자 초과 등)",
  protocol_stage_duplicate: "같은 단계가 둘 있습니다",
  protocol_stage_limit_exceeded: "단계가 없거나 64개를 넘습니다",
  protocol_composition_invalid: "조합에 등록되지 않은 단계가 있거나 조합이 비어 있습니다",
  protocol_composition_duplicate: "같은 조합이 둘 있습니다",
  protocol_composition_limit_exceeded: "조합이 없거나 64개를 넘습니다",
  protocol_confirmed_invalid: "이상으로 확정한 구성 값이 맞지 않습니다",
  protocol_confirmed_limit_exceeded: CONFIRMED_LIMIT,
  protocol_options_invalid: "보조 단계 이름 끝 값이 맞지 않습니다",
};
export const protocolSaveErrorText = (code: string) => protocolSaveErrorLabels[code.split(":")[0]] ?? null;
