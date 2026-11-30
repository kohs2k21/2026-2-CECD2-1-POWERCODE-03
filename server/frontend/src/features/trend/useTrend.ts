import { useAccountQuery } from "@/lib/query";
import { readDecisionTrend, readTrendEpisode, readTrendEpisodes, readTrendTargets, type TrendListQuery } from "./trendApi";

export const TREND_LIST_QUERY = "analysis-trend-episodes";
/** 시계열 이상 구간 목록. 조건을 바꾸는 동안 직전 결과를 유지한다. 실시간 재조회 없음(다시 조회로 재조회 — 사건 목록과 같음). */
export const useTrendEpisodes = (query: TrendListQuery, enabled = true) =>
  useAccountQuery({
    name: TREND_LIST_QUERY,
    params: [query.status, query.from, query.processId, query.adapterType, query.cursor],
    read: (signal) => readTrendEpisodes(query, signal),
    keepPrevious: true,
    enabled,
  });
/** 사이드바 진행 중 구간 수: 조건 없는 첫 쪽의 openCount(목록과 같은 조회 이름 — 목록 화면이면 같은 캐시를 쓴다). */
export const useTrendOpenCount = () =>
  useAccountQuery({
    name: TREND_LIST_QUERY,
    params: [null, null, null, null, null],
    read: (signal) => readTrendEpisodes({ status: null, from: null, processId: null, adapterType: null, cursor: null }, signal),
  });
export const useTrendTargets = (enabled = true) => useAccountQuery({ name: "analysis-trend-targets", read: readTrendTargets, enabled });
export const useTrendEpisode = (id: string) =>
  useAccountQuery({ name: "analysis-trend-episode", params: [id], read: (signal) => readTrendEpisode(id, signal), enabled: Boolean(id) });
/** 판정 상세의 같은 시간 구간 결과. 판정 전이면 판정 상세를 다시 열 때 다시 읽는다(주기 조회 없음). */
export const useDecisionTrend = (decisionId: string | null) =>
  useAccountQuery({ name: "analysis-decision-trend", params: [decisionId], read: (signal) => readDecisionTrend(decisionId!, signal), enabled: Boolean(decisionId) });
