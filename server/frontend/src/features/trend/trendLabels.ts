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
} as const;

/** 묶는 기준 키 이름(방법 목록 `inputRequirements.window.groupBy` 값). 모르는 키는 키 그대로. */
const GROUP_BY_LABELS: Record<string, string> = { source: "원본", adapter_type: "어댑터 유형", process_id: "프로세스" };
export const groupByText = (keys: string[]) => keys.map((key) => GROUP_BY_LABELS[key] ?? key).join(" · ");
