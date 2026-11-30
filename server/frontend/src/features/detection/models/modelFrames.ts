import type { CatalogFrames, CatalogMethod } from "./modelsApi";

/**
 * 머신러닝 모델의 두 틀(models-ui.md 틀 절, ui.md 용어): 행 단위 모델(PROCESS 한 행) / 시계열 모델(시간 구간 집계).
 * 틀은 방법 카탈로그(method-catalog v3) 방법 항목의 `frame` 그대로다. `frame`이 없는 방법은 틀 미확인으로 두고 다른 값으로 짐작하지 않는다.
 * `executable.window`는 예전 시간창 경로 표시용이라 틀 판단에 쓰지 않는다(method-catalog.md).
 * 틀 이름은 카탈로그 `frames.<frame>.displayName`(frameName). 틀 화면 문구는 이 파일 한 곳에 둔다.
 * 서버 응답의 `frame` 값(analysis-ui.md·operations-ui.md 추가 필드)도 같은 두 값이다.
 */
export const modelFrames = ["row", "trend"] as const;
export type ModelFrame = (typeof modelFrames)[number];

/**
 * 카탈로그를 읽지 않는 화면(목차·판정 분석·운영 현황 위젯)과 카탈로그에 틀 이름이 없을 때 쓰는 이름. 지금 카탈로그 값과 같다.
 * 카탈로그를 읽는 화면은 frameName에 카탈로그 `frames`를 넘긴다.
 */
export const frameLabels: Record<ModelFrame, string> = { row: "행 단위 모델", trend: "시계열 모델" };
/** 틀 이름: 카탈로그 `frames.<frame>.displayName`(서버 값), 없으면 frameLabels. */
export const frameName = (frame: ModelFrame, frames?: CatalogFrames | null) => {
  const name = frames?.[frame]?.displayName;
  return typeof name === "string" && name ? name : frameLabels[frame];
};
/** 틀 한 줄 설명(머신러닝 모델 화면 구역 설명). */
export const frameNotes: Record<ModelFrame, string> = {
  row: "PROCESS 한 행을 보고 바로 판정",
  trend: "시간 구간으로 모아 추세를 보고 판정",
};
/** 틀 화면 문구(models-ui.md·operations-ui.md). */
export const frameText = {
  current: "현재 운영",
  none: "없음",
  newTrain: "새 학습",
  trainFrame: "학습할 틀",
  switchTo: (name: string) => `${name}로 바꾸기`,
  algorithms: (total: number, trainable: number) => `알고리즘 ${total}개 · 학습 가능 ${trainable}개`,
  research: "연구 중",
  notTrainable: "새 학습 불가",
  noAlgorithm: "이 틀의 알고리즘이 카탈로그에 없음",
  blocked: (name: string) => `${name}은 지금 학습할 수 없습니다 · 서버에서 학습할 수 있는 알고리즘이 없습니다.`,
  noVersions: (name: string) => `${name}의 학습된 버전이 없습니다.`,
  slot: "자리",
  /** 운영 설정 운영 모델 표 설명(model-version.md "두 틀 — 활성 집합 규칙" 절): 틀마다 1개, 같은 틀이면 교체, 빈 틀이면 추가. */
  slotCaption: "틀마다 1개 운영 · 같은 틀이면 교체, 빈 틀이면 추가",
  slotModel: "자리 · 모델",
  emptySlot: (name: string) => `운영 중인 ${name}이 없습니다`,
  noTrainable: "학습할 수 있는 알고리즘 없음",
  unknownFrame: "틀 미확인",
} as const;

export const isModelFrame = (value: unknown): value is ModelFrame => value === "row" || value === "trend";
export const frameOfMethod = (method: Pick<CatalogMethod, "frame"> | undefined | null): ModelFrame | null => (isModelFrame(method?.frame) ? method.frame : null);
/**
 * 운영 중인 모델이 차지한 자리(틀): 활성 집합 항목의 `frame`, 키가 없으면 `row`(model-version.md "두 틀 — 활성 집합 규칙" 절 — 서버 판단과 같은 값).
 * 교체/추가 판단과 복원 미리보기가 쓴다. 표의 자리 묶음 표시는 카탈로그 틀(frameOfModelKey)이다(정상 데이터에서는 둘이 같다).
 */
export const activeSlotOf = (model: { frame?: string | null }) => model.frame ?? "row";
/**
 * 시계열 틀 학습 흐름이 화면에 준비됐는가. 지금 학습 흐름(기간·피처셋·모델)은 행 단위 전용이라 시계열 [새 학습]을 열면 `featureSetId`를 보내
 * 서버가 400으로 거절한다. false인 동안 학습 가능한 시계열 방법(카탈로그 `executable.trend`)은 틀 방법 목록에서 빼서 시계열 구역 글자를 지금과
 * 같게 두고 [새 학습]을 열지 않는다. 시계열 학습 흐름을 만드는 변경(WebUI)이 이 상수를 지운다.
 */
export const TREND_TRAIN_FLOW_READY = false as boolean;
type FrameExecutable = Pick<CatalogMethod, "frame"> & { executable: CatalogMethod["executable"] & { trend?: boolean } };
/**
 * 학습할 수 있는(서버에서 실행 가능한) 방법인가 — 화면의 유일한 판단(구역 `학습 가능 m개`·[새 학습]·3단계 선택 가능·기본 선택이 모두 이것을 쓴다).
 * 그 방법 틀의 실행 표시를 본다: 행 단위 = 카탈로그 `executable.process`, 시계열 = `executable.trend`(method-catalog.md).
 */
export const methodTrainable = (method: FrameExecutable) =>
  frameOfMethod(method) === "trend" ? method.executable.trend === true : method.executable.process;
const closedTrendMethod = (method: CatalogMethod) => !TREND_TRAIN_FLOW_READY && frameOfMethod(method) === "trend" && methodTrainable(method);
/** 그 틀의 방법 목록. 시계열 학습 흐름이 준비되기 전(TREND_TRAIN_FLOW_READY)에는 학습 가능한 시계열 방법을 빼고 돌려준다. */
export const methodsOfFrame = (methods: CatalogMethod[] | undefined, frame: ModelFrame) =>
  (methods ?? []).filter((method) => frameOfMethod(method) === frame && !closedTrendMethod(method));
const keyOf = (method: Pick<CatalogMethod, "methodId">) => method.methodId.slice(method.methodId.indexOf(":") + 1);
export const frameOfModelKey = (methods: CatalogMethod[] | undefined, modelKey: string | null | undefined) =>
  modelKey ? frameOfMethod(methods?.find((method) => keyOf(method) === modelKey)) : null;
/** 학습할 수 있는 알고리즘이 있는 틀인가. 시계열 학습 흐름이 준비되기 전에는 시계열 방법을 세지 않는다. */
export const frameTrainable = (methods: CatalogMethod[]) => methods.some((method) => methodTrainable(method) && !closedTrendMethod(method));
/** 학습 불가 사유: 카탈로그 `executableReason` 코드 그대로(없으면 상태). */
export const notTrainableReason = (method: CatalogMethod) => method.executableReason?.process ?? method.status;
/** 모델 이름표 `행 단위 모델 · Isolation Forest`(틀 이름 · 알고리즘 표시 이름). 틀이나 이름을 모르면 null(호출부가 지금 표시를 유지). */
export const modelLabelText = (frame: ModelFrame | null | undefined, methodName: string | null | undefined, frames?: CatalogFrames | null) =>
  frame && methodName ? `${frameName(frame, frames)} · ${methodName}` : null;

/** 서버 응답의 모델 이름표 추가 필드(analysis-ui.md `mlModels`, operations-ui.md `models[]`): 틀·이름을 모르면 null. */
export type ModelLabel = { modelKey: string; methodName: string | null; frame: ModelFrame | null };
export const parseModelLabel = (value: unknown): ModelLabel | null => {
  if (!value || typeof value !== "object" || Array.isArray(value)) return null;
  const item = value as Record<string, unknown>;
  if (typeof item.modelKey !== "string" || !item.modelKey) return null;
  return {
    modelKey: item.modelKey,
    methodName: typeof item.methodName === "string" && item.methodName ? item.methodName : null,
    frame: isModelFrame(item.frame) ? item.frame : null,
  };
};
/** 모델 키 → 이름표(`행 단위 모델 · Isolation Forest`). 응답에 없거나 틀·이름을 모르면 null. */
export const labelOfModelKey = (labels: readonly ModelLabel[] | undefined, modelKey: string | null | undefined) => {
  // map(methodLabel)처럼 두 번째 인자로 다른 값이 와도 무시한다.
  const label = modelKey && Array.isArray(labels) ? labels.find((item) => item.modelKey === modelKey) : undefined;
  return label ? modelLabelText(label.frame, label.methodName) : null;
};
