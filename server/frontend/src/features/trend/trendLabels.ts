import { DASH } from "@/features/operations/format";
import type { TrendKey, TrendTick } from "./trendApi";

/**
 * 시계열 모델 화면 문구(사용자 11/30: 시안 문구 그대로, 모델이 바뀔 수 있어 다듬지 않음). 화면에 두는 시계열 문구는 이 파일 한곳에 모은다.
 * 모델에 딸린 값(알고리즘 이름·설명·사유 코드·창 규격)은 서버 값(방법 목록·버전 응답)을 쓴다.
 * 화면 용어: "분" = 대상별 1분 칸(평가 수치 단위). "구간"은 이상 구간(알림 1건) 단위로만 쓴다.
 */
export const trendText = {
  // 새 학습(시계열): 기간 → 살펴볼 시간 길이 → 확인·요청
  trendSteps: ["기간", "살펴볼 시간 길이", "확인·요청"],
  lookbackTitle: "살펴볼 시간 길이",
  lookbackNote: "판정할 때마다 직전 몇 분을 함께 볼지 고릅니다. 길수록 느린 변화를 보고, 짧을수록 빨리 알아챕니다.",
  lookbackOption: (minutes: number) => `${minutes}분`,
  lookbackDefault: "기본",
  fixedTitle: "정해진 값",
  fixedNote: "시계열 모델은 아래 값이 정해져 있어 바꿀 수 없습니다.",
  fixedKey: "묶는 기준",
  fixedBin: "칸 크기",
  fixedLate: "늦게 온 기록 기다림",
  fixedValues: "보는 값",
  secondsValue: (seconds: number) => `${seconds}초`,
  noFeatureStep: "행 단위 모델과 달리 입력 변수를 고르지 않습니다.",
  confirmPeriod: "기간",
  confirmModel: "모델",
  confirmParams: "학습 파라미터",
  confirmParamsValue: "기본값 그대로",
  nextLookback: "다음 · 살펴볼 시간 길이",
  /**
   * 1단계 요약 `학습에 쓰는 건수`(시계열): worker trainer/trend_training.py는 스냅샷 train 분할의 PROCESS 행을 상태 구분 없이 모두 쓰고(실패 F는 실패 비율 값),
   * train 분할은 trainer/snapshot.py assign_splits가 저장 시각 순 블록으로 나눈 앞 약 70%다.
   */
  trainCount: (count: string, trainPercent: number) => `${count}건 · 상태 구분 없이 모두(실패 F는 실패 비율로 씀) · train 분할은 이 중 저장 시각 순 앞 약 ${trainPercent}%`,
  nextConfirm: "다음 · 확인·요청",
  readyLine: (period: string, minutes: number, method: string) => `통과 · ${period} · 살펴볼 시간 ${minutes}분 · ${method}`,
  windowUnavailable: "방법 목록에 창 규격이 없어 시계열 학습을 열 수 없습니다",

  // 머신러닝 모델 화면 · 버전 상세
  lookbackColumn: "살펴볼 시간",
  keyCountColumn: "대상 수",
  keyCountValue: (count: number) => `${count.toLocaleString("ko-KR")}개`,
  windowCard: "살펴볼 시간 창",
  windowLookback: "살펴볼 시간 길이",
  windowBin: "칸 크기",
  windowKeys: "대상(어댑터 유형 · 프로세스) 수",
  evalCard: "학습 평가",
  evalNote: "검증 기간을 대상별 1분마다 판정한 결과입니다.",
  evalPopulation: "대상 분 수",
  evalScored: "판정한 분 수",
  evalUnavailable: "판정 실패 수",
  evalNone: "학습 평가 전",
  minutesValue: (count: number) => `${count.toLocaleString("ko-KR")}분`,
  compareBlocked: "시계열 버전은 비교 평가를 하지 않습니다",

  // 모델 교체(2단계 학습 평가 확인)
  replaceTrendReview: "학습 평가 확인",
  replaceTrendNote: "시계열 모델은 비교할 운영 모델이 없어 비교 평가를 하지 않습니다. 학습 때 검증 기간에서 판정한 결과로 확인합니다.",
  replaceTrendEvidenceValue: (id: string) => `학습 평가 ${id.slice(0, 8)}`,
  replaceTrendApprove: "학습 평가 결과를 확인했고 운영 적용을 승인합니다",

  // 운영 설정 · 미판정 사유(서버 cause, 실패는 failure_code)
  causeLabels: {
    insufficient_history: "쌓인 기록 부족",
    insufficient_traffic: "건수 부족",
    coverage_unknown: "수집 범위 확인 안 됨",
    new_key: "처음 보는 대상",
    frame_mismatch: "모델 형식 불일치",
    artifact_invalid: "모델 파일 오류",
    invalid_score: "점수 계산 오류",
    exception: "실행 오류",
  } as Record<string, string>,

  // 이상 분석 · 시계열 이상
  navGroup: "시계열",
  navItem: "이상 구간",
  listTitle: "시계열 이상 구간",
  listNote: "같은 대상에서 이상으로 본 1분이 10분 안에 이어지면 한 구간으로 묶습니다. 구간 1개가 알림 1건입니다.",
  filterStatus: "상태",
  filterPeriod: "기간",
  filterProcess: "프로세스",
  filterProcessAll: "전체",
  statusLabels: { all: "전체", open: "진행 중", closed: "끝남" } as Record<string, string>,
  periodLabels: { "1d": "최근 1일", "7d": "최근 7일", all: "전체" } as Record<string, string>,
  totalLine: (count: number) => `구간 ${count.toLocaleString("ko-KR")}개`,
  empty: "시계열 이상 구간이 없습니다.",
  colTarget: "대상",
  colOpened: "시작",
  colStatus: "상태",
  colAnomalous: "이상 분",
  colNotReady: "미판정 분",
  colScore: "가장 높은 점수",
  openBadge: "진행 중",
  closedBadge: "끝남",
  // 구간 끝 = 마지막으로 이상으로 본 판정 시각(last_anomalous_tick_at). 닫힌 시각(closed_at)은 Detector가 구간을 닫은 시각이라 쓰지 않는다.
  lastAnomalous: (stamp: string) => `마지막 이상 ${stamp}`,

  detailCrumb: "시계열 이상 구간",
  detailBack: "구간 목록",
  detailWindow: (minutes: number) => `직전 ${minutes}분을 보고 판정`,
  detailRange: "기간",
  /** 처음·마지막으로 이상으로 본 판정 시각. 진행 중이면 뒤에 더 이어질 수 있음을 붙인다. */
  rangeValue: (first: string, last: string, open: boolean) => `${first} ~ ${last}${open ? " (진행 중)" : ""}`,
  detailTarget: "대상",
  detailModel: "모델",
  detailAnomalous: "이상으로 본 분",
  detailNotReady: "판정하지 못한 분",
  detailMaxScore: "가장 높은 점수 · 판정선",
  detailNoChange: "이 구간은 PROCESS 판정의 결과·등급·위험도를 바꾸지 않습니다.",
  chartTitle: "분 단위 흐름",
  chartNote: "칸 값은 각 판정 시각 직전 1분입니다. 붉은 띠 = 이상으로 본 분, 회색 띠 = 판정하지 못한 분.",
  chartCounts: "유입·완료 건수",
  chartElapsed: "처리 시간",
  chartFailure: "실패 비율",
  seriesArrivals: "유입",
  seriesCompletions: "완료",
  seriesMedian: "중앙값",
  seriesP95: "p95",
  seriesFailure: "실패 비율",
  legendAnomalous: "이상으로 본 분",
  legendNotReady: "판정하지 못한 분",
  legendBefore: "구간 전",
  tickTable: "분 단위 판정",
  tickTableNote: "판정 시각마다 1행입니다. 행을 누르면 그 분의 칸 값과 피처 값이 펼쳐집니다.",
  truncated: (count: number) => `앞에서부터 ${count.toLocaleString("ko-KR")}분만 보입니다.`,
  colTick: "판정 시각",
  colResult: "결과",
  colScoreThreshold: "점수 / 판정선",
  colArrivals: "유입",
  colCompletions: "완료",
  colP95: "처리 시간 p95",
  colFailure: "실패 비율",
  featuresTitle: "피처 값",
  windowSummary: (bins: number, arrivals: number, completions: number, late: number, unknown: number) =>
    `칸 ${bins}개 · 유입 ${arrivals.toLocaleString("ko-KR")}건 · 완료 ${completions.toLocaleString("ko-KR")}건 · 늦게 온 기록 ${late.toLocaleString("ko-KR")}건 · 수집 범위 확인 안 된 칸 ${unknown}개`,
  tickResult: { normal: "정상", anomalous: "이상 징후", notReady: "미판정", failed: "판정 실패" },

  // 판정 상세 · 같은 시간 구간 결과
  decisionCard: "같은 시간 구간의 시계열 결과",
  decisionNoChange: "PROCESS 판정의 결과·등급·위험도는 이 결과로 바뀌지 않습니다.",
  decisionPending: "구간 판정 전",
  decisionPendingNote: (stamp: string) => `${stamp} 칸은 아직 시계열 판정 전입니다. 칸이 닫히고 늦게 온 기록을 기다린 뒤 판정합니다.`,
  decisionNormal: "정상",
  decisionAnomalous: "이상 징후",
  decisionNotReady: (cause: string) => `미판정 · ${cause}`,
  decisionFailed: (cause: string) => `판정 실패 · ${cause}`,
  decisionLate: "늦게 도착해 시계열 판정에 포함되지 않음",
  decisionLateNote: "이 행은 그 1분 칸을 판정한 뒤에 도착해 시계열 판정에 들어가지 않았습니다.",
  decisionBin: "칸",
  decisionTarget: "대상",
  decisionScore: "점수 / 판정선",
  decisionWindow: "살펴본 시간",
  decisionEpisodeLink: "이 구간 보기",
  decisionModel: "모델",
  decisionPreparing: "판정 준비 중",
  decisionPreparingNote: "운영 중인 시계열 모델이 없어 시계열 판정을 하지 않습니다.",
  decisionUnlinked: (reason: string) => `미판정 · ${reason}`,
  unlinkedReasons: { source_time_missing: "원천 시각 없음", key_missing: "대상 없음", not_final: "최종 판정 전" } as Record<string, string>,

  // 알림
  notificationHeadline: "시계열 이상 · 새 구간",
  notificationSubject: (target: string) => `대상 ${target}`,
  notificationTag: "이상 분석",
  includeTrendLabel: "시계열 이상 구간 알림",

  // 운영 설정 운영 모델 표(시계열 줄)
  statusCriteria: "시계열 모델은 판정 실패 비율만 상태 기준으로 봅니다(미판정은 건수가 적은 대상에서 흔함) · 완료 시각은 칸 확정 뒤 기준",
} as const;

export const targetText = (key: Pick<TrendKey, "adapterType" | "processId"> | null | undefined) => (key ? `${key.adapterType} · ${key.processId}` : DASH);
/** 미판정 사유: 실패(failure)는 세부 failure_code. 이름이 없는 코드는 코드 그대로. */
export const causeText = (cause: string | null, failureCode: string | null = null) => {
  const code = cause === "failure" && failureCode ? failureCode : cause;
  return code ? (trendText.causeLabels[code] ?? code) : DASH;
};
export type TickTone = "normal" | "anomalous" | "notReady" | "failed";
export const tickTone = (tick: Pick<TrendTick, "status" | "anomalous">): TickTone =>
  tick.status === "not_ready" ? "notReady" : tick.status === "failed" ? "failed" : tick.anomalous ? "anomalous" : "normal";
export const tickBadge: Record<TickTone, "success" | "warning" | "secondary" | "critical"> = { normal: "success", anomalous: "warning", notReady: "secondary", failed: "critical" };
export const scoreText = (score: number | null, threshold: number | null) =>
  score === null ? DASH : `${score.toFixed(3)}${threshold === null ? "" : ` / ${threshold.toFixed(3)}`}`;
export const ratioPercent = (value: number | null) => (value === null ? DASH : `${(value * 100).toFixed(1).replace(/\.0$/, "")}%`);

/** 묶는 기준 키 이름(방법 목록 `inputRequirements.window.groupBy` 값). 모르는 키는 키 그대로. */
const GROUP_BY_LABELS: Record<string, string> = { source: "원본", adapter_type: "어댑터 유형", process_id: "프로세스" };
export const groupByText = (keys: string[]) => keys.map((key) => GROUP_BY_LABELS[key] ?? key).join(" · ");
