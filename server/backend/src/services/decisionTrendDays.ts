/**
 * GET /api/operations/decision-trend 기간(days) 검사. 기본 3일, 1~90일 정수(앞자리 0 없음).
 * 상한 90일 근거: 조회(DECISION_TREND_SQL)는 기간과 상관없이 원천의 PROCESS 관측 전체(persisted_at < 지금)를 읽어
 * 실행별 최신 리비전·최신 판정을 고른 뒤 판정 시각으로 기간을 거른다 — 기간을 늘려도 읽는 행 수는 같고 결과 행(날짜)만 늘어난다.
 * 날짜 생성(generate_series)·합산 비용은 90행 수준이라 무시할 만하다. 화면(운영 현황 판정 추이 한 줄판)은 기본 30일, 휠로 최대 90일.
 */
export const DECISION_TREND_DEFAULT_DAYS = 3;
export const DECISION_TREND_MAX_DAYS = 90;
const DAYS = /^[1-9]\d?$/;

/** 쿼리 값 → 일수. 허용 범위 밖·형식 오류는 null(라우트가 400 invalid_days). */
export const parseTrendDays = (value: unknown): number | null => {
  if (value === undefined) return DECISION_TREND_DEFAULT_DAYS;
  if (typeof value !== 'string' || !DAYS.test(value)) return null;
  const days = Number(value);
  return days >= 1 && days <= DECISION_TREND_MAX_DAYS ? days : null;
};
