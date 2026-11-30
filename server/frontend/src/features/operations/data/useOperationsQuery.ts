import { useAccountQuery } from "@/lib/query";
import { fetchProcessDecisions } from "@/services/api/pipeline.api";
import { readMethodStatus } from "@/features/detection/operations/operationsApi";
import { readRuleSet } from "@/features/detection/rules/ruleSetApi";
import { readOperationsOverview } from "./operations";
import {
  readCollection,
  readLatency,
  readSourceFields,
  readStorage,
  readTrend,
  type CollectionView,
  type Layer,
} from "./operationsReads";

/**
 * 운영 현황 조회: 계정별 key·AbortSignal·세션 검증(useAccountQuery). 자동 재조회 없음(수동 새로고침).
 * 수집 현황만 입력 실행이 running일 때 5초 주기 조회(RUNNING_POLL_MS, 진행 중 작업 규칙).
 */
export const operationsQueryName = "operations-overview";
export const useOperationsQuery = () => useAccountQuery({ name: operationsQueryName, read: readOperationsOverview });

export const collectionRunning = (data: CollectionView | undefined) => data?.input?.status === "running";
export const useCollectionQuery = (sourceId: string) =>
  useAccountQuery({
    name: "operations-collection",
    params: [sourceId],
    read: (signal) => readCollection(sourceId, signal),
    enabled: Boolean(sourceId),
    staleTime: 0,
    isRunning: collectionRunning,
  });
export const useLatencyQuery = (sourceId: string) =>
  useAccountQuery({ name: "operations-latency", params: [sourceId], read: (signal) => readLatency(sourceId, signal), enabled: Boolean(sourceId) });
export const useSourceFieldsQuery = (sourceId: string, layer: Layer) =>
  useAccountQuery({
    name: "operations-source-fields",
    params: [sourceId, layer],
    read: (signal) => readSourceFields(sourceId, layer, signal),
    enabled: Boolean(sourceId),
  });
export const useStorageQuery = (enabled = true) => useAccountQuery({ name: "operations-storage", read: readStorage, enabled });
/** 판정 추이: days 1~90(2x1·1x1 = 3일, 한 줄판 = 30일부터 휠로 넓히면 90일까지). 기간을 바꾸는 동안 직전 결과를 유지한다. */
export const useTrendQuery = (enabled = true, days = 3) =>
  useAccountQuery({ name: "operations-decision-trend", params: [days], read: (signal) => readTrend(signal, days), enabled, keepPrevious: true });
/**
 * 룰·모델 작동 상태 위젯: 방법별 작동 상태(GET /api/operations/method-status?period=1h — user·admin, 집계만)와
 * 규칙 이름(GET /api/rule-set — 로그인 사용자 읽기). 운영 설정 화면(관리자 전용 조회)과 이름을 나눠 캐시가 섞이지 않게 한다.
 */
export const useMethodStatusQuery = (enabled = true) =>
  useAccountQuery({ name: "operations-method-status", read: (signal) => readMethodStatus("1h", signal), enabled });
export const useRuleNamesQuery = (enabled = true) => useAccountQuery({ name: "operations-rule-set", read: readRuleSet, enabled });
/** 최근 판정: 기존 저장 판정 목록 API(/api/pipeline/decisions) 재사용, 최근 20건(카드 안 스크롤). 판정 화면 캐시(SSE 병합)와 key를 나눈다. */
export const RECENT_DECISION_COUNT = 20;
export const useRecentDecisionsQuery = (enabled = true) =>
  useAccountQuery({
    name: "operations-recent-decisions",
    read: (signal) => fetchProcessDecisions(signal, RECENT_DECISION_COUNT),
    enabled,
  });
