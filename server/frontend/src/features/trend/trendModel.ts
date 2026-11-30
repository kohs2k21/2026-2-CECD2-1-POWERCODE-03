import type { CatalogMethod, ModelVersion } from "@/features/detection/models/modelsApi";

/**
 * 시계열 모델(틀 `trend`) 학습·버전 화면이 서버 값에 닿는 곳(model-version.md "시계열 모델" 절, method-catalog.md).
 * 정해진 값(묶는 기준·칸 크기·늦게 온 기록 기다림·고를 수 있는 시간 길이와 기본값)은 방법 목록 `inputRequirements.window`에서 읽고 화면에 숫자를 두지 않는다.
 */
export type TrendWindowRequirement = {
  groupBy: string[];
  binMinutes: number;
  allowedLatenessSec: number;
  lookbackMinutes: number[];
  defaultLookbackMinutes: number;
};
const isCount = (value: unknown): value is number => Number.isInteger(value) && (value as number) >= 0;

/** 방법 목록의 창 규격. 값이 모자라면 null(호출부가 시계열 학습을 열지 않는다 — 짐작 값 금지). */
export const trendWindowOf = (method: Pick<CatalogMethod, "inputRequirements"> | null | undefined): TrendWindowRequirement | null => {
  const window = method?.inputRequirements.window;
  if (!window || typeof window !== "object") return null;
  const { groupBy, binMinutes, allowedLatenessSec, lookbackMinutes, defaultLookbackMinutes } = window as Record<string, unknown>;
  if (!Array.isArray(groupBy) || !groupBy.every((item) => typeof item === "string") || !isCount(binMinutes) || !isCount(allowedLatenessSec)
    || !Array.isArray(lookbackMinutes) || !lookbackMinutes.length || !lookbackMinutes.every(isCount) || !isCount(defaultLookbackMinutes)
    || !lookbackMinutes.includes(defaultLookbackMinutes)) return null;
  return { groupBy: groupBy as string[], binMinutes, allowedLatenessSec, lookbackMinutes: lookbackMinutes as number[], defaultLookbackMinutes };
};
/** 초안 값이 허용 목록에 있으면 그 값, 아니면(미선택 포함) 방법 목록 기본값. */
export const lookbackOf = (window: TrendWindowRequirement, value: number | null) => (value !== null && window.lookbackMinutes.includes(value) ? value : window.defaultLookbackMinutes);

/**
 * 시계열 학습 요청 본문(model-version.md "시계열 모델" 절 학습 요청): `featureSetId` 없음(보내면 400), 본문 최상위 `windowSpec{lookbackMinutes}`.
 * 고정 키는 서버가 채우므로 보내지 않는다.
 */
export const trendTrainBody = (input: { sourceId: string; from: string; until: string; modelKey: string; lookbackMinutes: number; timeBasis?: string; excludedIntervals: { from: string; until: string }[] }) => ({
  kind: "train",
  sourceId: input.sourceId,
  from: input.from,
  until: input.until,
  modelKey: input.modelKey,
  windowSpec: { lookbackMinutes: input.lookbackMinutes },
  ...(input.timeBasis ? { timeBasis: input.timeBasis } : {}),
  ...(input.excludedIntervals.length ? { excludedIntervals: input.excludedIntervals } : {}),
});

/** 버전 응답의 창 요약(`modelSummary.window`, 시계열 버전만). 값이 없으면 null인 칸은 그대로 null. */
export type VersionWindow = { lookbackMinutes: number | null; binMinutes: number | null; keyCount: number | null };
export const versionWindowOf = (version: Pick<ModelVersion, "modelSummary">): VersionWindow | null => {
  const window = version.modelSummary?.window;
  if (!window || typeof window !== "object") return null;
  const w = window as Record<string, unknown>;
  return { lookbackMinutes: isCount(w.lookbackMinutes) ? w.lookbackMinutes : null, binMinutes: isCount(w.binMinutes) ? w.binMinutes : null, keyCount: isCount(w.keyCount) ? w.keyCount : null };
};
/** 시계열 버전의 비교 평가 불가 사유(`latestComparison.reason`, 예 `comparison_frame_unsupported:trend`). 없으면 null. */
export const comparisonBlockedReason = (version: Pick<ModelVersion, "latestComparison">) =>
  version.latestComparison?.status === "skipped" && typeof version.latestComparison.reason === "string" && version.latestComparison.reason.startsWith("comparison_frame_unsupported")
    ? version.latestComparison.reason
    : null;
