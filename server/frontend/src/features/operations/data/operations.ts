import { parseModelLabel, type ModelLabel } from "@/features/detection/models/modelFrames";
import { HttpError, httpClient } from "@/services/api/client";
import { getStoredToken } from "@/services/auth/session";

export const operationStageIds = ["collector", "redaction", "observationQueue", "detector", "judgmentStore"] as const;
export type OperationStageId = typeof operationStageIds[number];
export type OperationStage = {
  state?: "healthy" | "degraded" | "stopped" | "unknown";
  pendingCount?: number;
  oldestWaitMs?: number;
  lastProcessedAt?: string;
};
export type OperationsOverview = {
  observedAt: string;
  maxAgeMs: number;
  /** 화면이 응답을 받은 시각(화면 시계 ms, readOperationsOverview가 붙임). 신선도는 이 시각부터 잰다(서버·화면 시계 차이와 무관). */
  receivedAt?: number;
  stages: Partial<Record<OperationStageId, OperationStage>>;
  activeConfigurationVersion?: string;
  endToEndLatencyMs?: number;
  collectorEps?: number;
  cpuPercent?: number;
  memoryPercent?: number;
  diskPercent?: number;
  alertDeliverySuccessPercent?: number;
  /** 전체 원천 판정 큐 대기(작업 생성 → 첫 시도) 최근 1시간 p95 ms. */
  queueWaitP95Ms?: number;
  /** 현재 운영 구성 요약(선택). 없으면 운영 구성 미적용 또는 확인 불가. */
  activeConfiguration?: ActiveConfiguration | null;
  /** 구성 없이(v04) 운영되는 룰 세트·활성 모델 집합 버전(선택). null = 확인 불가. */
  operationalState?: OperationalState | null;
};
/** 운영 모델 한 개: 키 + 서버가 카탈로그로 채운 표시 이름·틀(operations-ui.md 추가 필드, 없거나 모르면 null). */
export type OperationsModel = { modelKey: string; adapterName?: string } & Omit<ModelLabel, "modelKey">;
export type OperationalState = {
  ruleSetRevision?: number;
  activeModelSetRevision?: number;
  models: OperationsModel[];
};
export type ActiveConfiguration = {
  configVersionId: string;
  sourceId?: string;
  revision?: number;
  changedAt?: string;
  detectionMode?: string;
  ruleCount?: number;
  ruleSeverityCounts: Partial<Record<"info" | "warning" | "critical", number>>;
  models: OperationsModel[];
};
export const record = (v: unknown): v is Record<string, unknown> => Boolean(v) && typeof v === "object" && !Array.isArray(v);
export const finite = (v: unknown): v is number => typeof v === "number" && Number.isFinite(v) && v >= 0;
export const timestamp = (v: unknown): v is string => {
  if (typeof v !== "string" || !/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})$/.test(v) || !Number.isFinite(Date.parse(v))) return false;
  // Date.parse normalizes impossible calendar dates such as February 30.
  const calendar = new Date(v.slice(0, 10) + "T00:00:00Z");
  return calendar.toISOString().slice(0, 10) === v.slice(0, 10);
};
export const parseOperationsOverview = (value: unknown): OperationsOverview => {
  if (!record(value) || !timestamp(value.observedAt) || !finite(value.maxAgeMs) || value.maxAgeMs === 0) {
    throw new Error("운영 관측 응답을 확인할 수 없습니다.");
  }
  const result: OperationsOverview = { observedAt: value.observedAt, maxAgeMs: value.maxAgeMs, stages: {} };
  if (typeof value.activeConfigurationVersion === "string") result.activeConfigurationVersion = value.activeConfigurationVersion;
  for (const field of ["endToEndLatencyMs", "queueWaitP95Ms", "collectorEps", "cpuPercent", "memoryPercent", "diskPercent", "alertDeliverySuccessPercent"] as const) {
    if (finite(value[field]) && (!field.endsWith("Percent") || value[field] <= 100)) result[field] = value[field];
  }
  if (value.activeConfiguration === null) result.activeConfiguration = null;
  else if (record(value.activeConfiguration)) result.activeConfiguration = parseActiveConfiguration(value.activeConfiguration);
  if (value.operationalState === null) result.operationalState = null;
  else if (record(value.operationalState)) result.operationalState = parseOperationalState(value.operationalState);
  if (record(value.stages)) for (const id of operationStageIds) {
    const stage = value.stages[id];
    if (!record(stage)) continue;
    const safe: OperationStage = {};
    if (typeof stage.state === "string" && ["healthy", "degraded", "stopped", "unknown"].includes(stage.state)) safe.state = stage.state as OperationStage["state"];
    if (finite(stage.pendingCount) && Number.isInteger(stage.pendingCount)) safe.pendingCount = stage.pendingCount;
    if (finite(stage.oldestWaitMs)) safe.oldestWaitMs = stage.oldestWaitMs;
    if (timestamp(stage.lastProcessedAt)) safe.lastProcessedAt = stage.lastProcessedAt;
    result.stages[id] = safe;
  }
  return result;
};
const integer = (v: unknown): v is number => finite(v) && Number.isInteger(v);
const parseActiveConfiguration = (value: Record<string, unknown>): ActiveConfiguration | undefined => {
  if (typeof value.configVersionId !== "string" || !value.configVersionId) return undefined;
  const result: ActiveConfiguration = { configVersionId: value.configVersionId, ruleSeverityCounts: {}, models: [] };
  if (integer(value.revision)) result.revision = value.revision;
  if (timestamp(value.changedAt)) result.changedAt = value.changedAt;
  if (typeof value.sourceId === "string" && value.sourceId) result.sourceId = value.sourceId;
  if (typeof value.detectionMode === "string") result.detectionMode = value.detectionMode;
  if (integer(value.ruleCount)) result.ruleCount = value.ruleCount;
  if (record(value.ruleSeverityCounts)) for (const level of ["info", "warning", "critical"] as const) {
    const count = value.ruleSeverityCounts[level];
    if (integer(count)) result.ruleSeverityCounts[level] = count;
  }
  if (Array.isArray(value.models)) for (const model of value.models) {
    const label = parseModelLabel(model);
    if (!label || !record(model)) continue;
    result.models.push(typeof model.adapterName === "string" ? { ...label, adapterName: model.adapterName } : label);
  }
  return result;
};
const parseOperationalState = (value: Record<string, unknown>): OperationalState => {
  const result: OperationalState = { models: [] };
  if (integer(value.ruleSetRevision)) result.ruleSetRevision = value.ruleSetRevision;
  if (integer(value.activeModelSetRevision)) result.activeModelSetRevision = value.activeModelSetRevision;
  if (Array.isArray(value.models)) for (const model of value.models) {
    const label = parseModelLabel(model);
    if (label) result.models.push(label);
  }
  return result;
};
/**
 * 서버·화면 시계 차이 허용 폭(5분). PC 시계는 서버와 몇 초~몇 분 어긋나는 것이 보통이라(시간 동기화 주기 사이 드리프트) 그만큼은 정상으로 본다.
 * 5분은 시계 어긋남을 오류로 보는 흔한 기준(Kerberos 기본 허용 폭)과 같고, 그보다 크면 화면 시계를 믿을 수 없어 판단하지 않는다.
 */
export const CLOCK_SKEW_TOLERANCE_MS = 5 * 60_000;
/**
 * 운영 관측 신선도(operations-ui.md "상태 줄"). `observedAt`은 서버(DB 시계)가 응답을 만든 시각이다.
 * - 받은 시각(receivedAt)이 있으면: 신선도 = 화면 시계로 잰 받은 뒤 경과(maxAgeMs 넘으면 오래됨) — 두 시계의 차이가 끼지 않는다.
 *   시계 차이(observedAt − receivedAt)가 +허용 폭보다 크면(서버가 크게 앞섬) 확인 불가, −허용 폭보다 작으면(받을 때 이미 허용 폭 넘게 지난 관측 —
 *   캐시·재전송된 응답이거나 화면 시계가 크게 빠름) 오래됨
 * - 받은 시각이 없으면(직접 만든 값): observedAt 기준 경과, 허용 폭 안에서 앞선 것은 신선
 */
export const operationsFreshness = (data: OperationsOverview | undefined, now = Date.now()) => {
  if (!data) return "unknown";
  const observed = Date.parse(data.observedAt);
  if (data.receivedAt === undefined) {
    const age = now - observed;
    return age < -CLOCK_SKEW_TOLERANCE_MS ? "unknown" : age > data.maxAgeMs ? "stale" : "fresh";
  }
  const skew = observed - data.receivedAt;
  if (skew > CLOCK_SKEW_TOLERANCE_MS) return "unknown";
  if (skew < -CLOCK_SKEW_TOLERANCE_MS) return "stale";
  return now - data.receivedAt > data.maxAgeMs ? "stale" : "fresh";
};
/** 신선 → 오래됨으로 바뀌는 화면 시각(다시 그릴 때). 받은 시각이 있으면 receivedAt + maxAgeMs, 없으면 observedAt + maxAgeMs. */
export const operationsFreshUntil = (data: OperationsOverview) => (data.receivedAt ?? Date.parse(data.observedAt)) + data.maxAgeMs;
export const readOperationsOverview = async (signal?: AbortSignal) => {
  const token = getStoredToken();
  const value = await httpClient.get<unknown>("/api/operations/overview", { signal });
  if (signal?.aborted || token !== getStoredToken()) throw new DOMException("Session changed", "AbortError");
  return { ...parseOperationsOverview(value), receivedAt: Date.now() };
};
export const operationsReadUnavailable = (error: unknown) => error instanceof HttpError && [404, 503].includes(error.status);
