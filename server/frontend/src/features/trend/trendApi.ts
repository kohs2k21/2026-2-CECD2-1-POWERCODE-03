import { httpClient } from "@/services/api/client";

/**
 * 시계열 이상 구간·판정 연결 읽기(analysis-ui.md "시계열 이상 구간" 절, contracts/trend-decision.md). 화면이 이 응답들에 닿는 곳은 이 파일 하나다.
 * 형식이 틀린 항목은 버리고(목록), 필수 머리 값이 틀리면 오류로 둔다(빈 목록·성공으로 바꾸지 않음).
 */
export type TrendKey = { sourceId: string; adapterType: string; processId: string };
export type TrendEpisode = TrendKey & {
  id: string;
  methodId: string;
  /** 알고리즘 표시 이름(방법 목록) 또는 창 변화 규칙 이름. 모르면 null. */
  methodName: string | null;
  /** 시계열 ML 구간만 값이 있다(창 변화 규칙 구간은 ""). */
  modelVersionId: string;
  /** 창 변화 규칙 구간의 위험도(rule-set.md v4). 시계열 ML 구간은 null. */
  severity: "info" | "warning" | "critical" | null;
  lookbackMinutes: number;
  openedAt: string;
  firstTickAt: string;
  lastAnomalousTickAt: string;
  status: "open" | "closed";
  closedAt: string | null;
  anomalousTicks: number;
  notReadyMinutes: number;
  maxScore: number | null;
};
export type TrendEpisodeList = { total: number; openCount: number; nextCursor: string | null; items: TrendEpisode[] };
export type TrendTarget = { adapterType: string; processId: string };
export type TrendTickStatus = "succeeded" | "not_ready" | "failed";
/** 창 마지막 칸 값(evidence `lastBin`). */
export type TrendBinValues = {
  arrivals: number | null; completions: number | null; elapsedMedianMs: number | null; elapsedP95Ms: number | null;
  failures: number | null; failureRatio: number | null; coverageUnknown: boolean;
};
export type TrendTick = {
  id: string;
  tickAt: string;
  lookbackMinutes: number;
  methodId: string;
  modelVersionId: string;
  status: TrendTickStatus;
  anomalous: boolean | null;
  code: string | null;
  cause: string | null;
  failureCode: string | null;
  score: number | null;
  threshold: number | null;
  direction: string | null;
  episodeId: string | null;
  decidedAt: string;
  /** evidence `trend-evidence-v1`에서 bins를 뺀 것(API가 tick마다 칸 배열을 되풀이하지 않음). */
  window: { start: string | null; end: string | null; watermarkAt: string | null; timezone: string | null; timezoneAssumed: boolean | null } | null;
  summary: { binCount: number; arrivals: number; completions: number; lateRows: number; coverageUnknownBins: number } | null;
  lastBin: (TrendBinValues & { binStart: string }) | null;
  notReadyDetail: string | null;
  features: Record<string, number | null>;
};
/** 그래프 점: 앞 칸(구간 전, 첫 tick bins) + tick마다 lastBin. */
export type TrendPoint = TrendBinValues & { binStart: string; tickAt: string | null; before: boolean };
export type TrendEpisodeDetail = { episode: TrendEpisode; truncated: boolean; ticks: TrendTick[]; series: TrendPoint[] };
/**
 * PROCESS 판정 상세의 같은 시간 구간 결과. state: decided(판정 행 있음) / pending(아직 없음) / unlinked(연결할 칸·키 없음 — reason).
 * late = 그 행이 늦게 도착해 연결 tick 칸에 들어가지 않음. trendModelActive = 실행 가능한 시계열 모델이 운영 중.
 */
export type DecisionTrend = {
  state: "decided" | "pending" | "unlinked";
  reason: string | null;
  trendModelActive: boolean;
  late: boolean;
  binStart: string | null;
  tickAt: string | null;
  key: Pick<TrendKey, "adapterType" | "processId"> | null;
  tick: TrendTick | null;
  episode: TrendEpisode | null;
};

type Obj = Record<string, unknown>;
const obj = (value: unknown): value is Obj => typeof value === "object" && value !== null && !Array.isArray(value);
const str = (value: unknown) => (typeof value === "string" && value ? value : null);
const num = (value: unknown) => (typeof value === "number" && Number.isFinite(value) ? value : null);
const count = (value: unknown): value is number => Number.isInteger(value) && (value as number) >= 0;
const fail = (what: string): never => {
  throw new Error(`${what} 응답 형식을 확인할 수 없습니다.`);
};

const parseEpisode = (value: unknown): TrendEpisode | null => {
  if (!obj(value)) return null;
  const { id, sourceId, adapterType, processId, methodId, modelVersionId, openedAt, firstTickAt, lastAnomalousTickAt, status } = value;
  if (!str(id) || !str(sourceId) || !str(adapterType) || !str(processId) || !str(methodId) || !str(openedAt) || !str(firstTickAt)
    || !(status === "open" || status === "closed") || !count(value.anomalousTicks) || !count(value.lookbackMinutes)) return null;
  return {
    id: id as string, sourceId: sourceId as string, adapterType: adapterType as string, processId: processId as string, methodId: methodId as string,
    methodName: str(value.methodName), modelVersionId: str(modelVersionId) ?? "",
    severity: value.severity === "info" || value.severity === "warning" || value.severity === "critical" ? value.severity : null,
    lookbackMinutes: value.lookbackMinutes as number,
    openedAt: openedAt as string, firstTickAt: firstTickAt as string, lastAnomalousTickAt: str(lastAnomalousTickAt) ?? (firstTickAt as string),
    status, closedAt: str(value.closedAt), anomalousTicks: value.anomalousTicks as number,
    notReadyMinutes: count(value.notReadyMinutes) ? value.notReadyMinutes : 0, maxScore: num(value.maxScore),
  };
};
const parseBin = (value: unknown): TrendBinValues => {
  const v = obj(value) ? value : {};
  return { arrivals: num(v.arrivals), completions: num(v.completions), elapsedMedianMs: num(v.elapsedMedianMs), elapsedP95Ms: num(v.elapsedP95Ms),
    failures: num(v.failures), failureRatio: num(v.failureRatio), coverageUnknown: v.coverageUnknown === true };
};
const parseTick = (value: unknown): TrendTick | null => {
  if (!obj(value)) return null;
  const status = value.status === "succeeded" || value.status === "not_ready" || value.status === "failed" ? value.status : null;
  if (!status || !str(value.tickAt) || !str(value.methodId)) return null;
  const evidence = obj(value.evidence) ? value.evidence : {};
  const window = obj(evidence.window) ? evidence.window : null;
  const summary = obj(evidence.summary) ? evidence.summary : null;
  const lastBin = obj(evidence.lastBin) && str(evidence.lastBin.binStart) ? { ...parseBin(evidence.lastBin), binStart: evidence.lastBin.binStart as string } : null;
  const features = obj(evidence.features) && obj(evidence.features.values) ? evidence.features.values : {};
  return {
    id: str(value.id) ?? (value.tickAt as string), tickAt: value.tickAt as string, lookbackMinutes: count(value.lookbackMinutes) ? value.lookbackMinutes : 0,
    methodId: value.methodId as string, modelVersionId: str(value.modelVersionId) ?? "", status,
    anomalous: status === "succeeded" && typeof value.anomalous === "boolean" ? value.anomalous : null,
    code: str(value.code), cause: str(value.cause), failureCode: str(value.failureCode), score: num(value.score), threshold: num(value.threshold),
    direction: str(value.direction), episodeId: str(value.episodeId), decidedAt: str(value.decidedAt) ?? (value.tickAt as string),
    window: window ? { start: str(window.start), end: str(window.end), watermarkAt: str(window.watermarkAt), timezone: str(window.timezone),
      timezoneAssumed: typeof window.timezoneAssumed === "boolean" ? window.timezoneAssumed : null } : null,
    summary: summary && count(summary.binCount) ? { binCount: summary.binCount, arrivals: num(summary.arrivals) ?? 0, completions: num(summary.completions) ?? 0,
      lateRows: num(summary.lateRows) ?? 0, coverageUnknownBins: num(summary.coverageUnknownBins) ?? 0 } : null,
    lastBin,
    notReadyDetail: obj(evidence.notReady) ? str(evidence.notReady.detail) : null,
    features: Object.fromEntries(Object.entries(features).map(([key, v]) => [key, num(v)])),
  };
};
const parsePoint = (value: unknown): TrendPoint | null =>
  obj(value) && str(value.binStart) ? { ...parseBin(value), binStart: value.binStart as string, tickAt: str(value.tickAt), before: value.before === true } : null;

export type TrendListQuery = { status: "open" | "closed" | null; from: string | null; processId: string | null; adapterType: string | null; cursor: string | null };
/** GET /api/analysis/trend-episodes(opened_at 역순). */
export const readTrendEpisodes = async (query: TrendListQuery, signal?: AbortSignal): Promise<TrendEpisodeList> => {
  const value = await httpClient.get<unknown>("/api/analysis/trend-episodes", {
    params: { status: query.status ?? undefined, from: query.from ?? undefined, processId: query.processId ?? undefined, adapterType: query.adapterType ?? undefined,
      cursor: query.cursor ?? undefined },
    signal,
  });
  if (!obj(value) || !Array.isArray(value.items) || !count(value.total) || !count(value.openCount)) return fail("시계열 이상 구간 목록");
  return { total: value.total, openCount: value.openCount, nextCursor: str(value.nextCursor),
    items: value.items.map(parseEpisode).filter((item): item is TrendEpisode => item !== null) };
};
/** GET /api/analysis/trend-episodes/targets: 필터 선택지(구간이 있는 대상). */
export const readTrendTargets = async (signal?: AbortSignal): Promise<TrendTarget[]> => {
  const value = await httpClient.get<unknown>("/api/analysis/trend-episodes/targets", { signal });
  if (!obj(value) || !Array.isArray(value.items)) return fail("시계열 대상 목록");
  return value.items.flatMap((item) => (obj(item) && str(item.adapterType) && str(item.processId) ? [{ adapterType: item.adapterType as string, processId: item.processId as string }] : []));
};
/** GET /api/analysis/trend-episodes/:id. */
export const readTrendEpisode = async (id: string, signal?: AbortSignal): Promise<TrendEpisodeDetail> => {
  const value = await httpClient.get<unknown>(`/api/analysis/trend-episodes/${encodeURIComponent(id)}`, { signal });
  const episode = obj(value) ? parseEpisode(value.episode) : null;
  if (!obj(value) || !episode || !Array.isArray(value.ticks) || !Array.isArray(value.series)) return fail("시계열 이상 구간");
  return { episode, truncated: value.truncated === true, ticks: value.ticks.map(parseTick).filter((tick): tick is TrendTick => tick !== null),
    series: value.series.map(parsePoint).filter((point): point is TrendPoint => point !== null) };
};
/** GET /api/analysis/decisions/:id/trend. */
export const readDecisionTrend = async (decisionId: string, signal?: AbortSignal): Promise<DecisionTrend> => {
  const value = await httpClient.get<unknown>(`/api/analysis/decisions/${encodeURIComponent(decisionId)}/trend`, { signal });
  if (!obj(value) || !(value.state === "decided" || value.state === "pending" || value.state === "unlinked")) return fail("같은 시간 구간 결과");
  const tick = value.tick === null || value.tick === undefined ? null : parseTick(value.tick);
  if (value.state === "decided" && !tick) return fail("같은 시간 구간 결과");
  const key = obj(value.key) && str(value.key.adapterType) && str(value.key.processId) ? { adapterType: value.key.adapterType as string, processId: value.key.processId as string } : null;
  return { state: value.state, reason: str(value.reason), trendModelActive: value.trendModelActive === true, late: value.late === true,
    binStart: str(value.binStart), tickAt: str(value.tickAt), key, tick, episode: parseEpisode(value.episode) };
};
