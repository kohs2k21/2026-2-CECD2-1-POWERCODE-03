import type { UserRole } from "@/types/app";

/**
 * 화면 경로 단일 기준(navigation.md). 와이어프레임 #93 구조:
 * 상단 메뉴 운영 현황 / 이상 분석 / 탐지 설정(관리자), 탐지 설정 사이드바 4메뉴.
 */
export const paths = {
  login: "/login",
  /** 알림 전체 페이지(휴대폰 첫 화면, contracts/notifications.md 화면). PC는 상단 알림 버튼의 작은 창을 쓴다. */
  notifications: "/notifications",
  operations: "/operations",
  analysis: "/analysis",
  analysisDecision: (decisionId: string) => `/analysis/d/${encodeURIComponent(decisionId)}`,
  /** 사건 보기(층 C, contracts/incidents-ui.md). */
  analysisIncidents: "/analysis/incidents",
  analysisIncident: (incidentId: string) => `/analysis/incidents/${encodeURIComponent(incidentId)}`,
  /** 시계열 이상 구간(시안): 목록 → 구간 상세. */
  analysisTrends: "/analysis/trends",
  analysisTrend: (episodeId: string) => `/analysis/trends/${encodeURIComponent(episodeId)}`,
  settings: "/settings",
  detection: "/detection",
  detectionOperations: "/detection/operations",
  /** 작업 목록(학습·평가·추천 작업, operations-ui.md) → 작업 상세. */
  detectionJobs: "/detection/operations/jobs",
  detectionJob: (jobId: string) => `/detection/operations/jobs/${encodeURIComponent(jobId)}`,
  detectionReplace: "/detection/operations/replace",
  detectionRules: "/detection/rules",
  /**
   * 규칙 추천(룰 설정의 추천 한 곳, contracts/rule-candidates-ui.md 8절): 탭(주소 `tab`) 이상 징후 / 실행 흐름 규칙 → 후보 상세·프로토콜 상세.
   * 쿼리 `interface`는 후보 결과의 인터페이스 선택(두 탭 공통).
   */
  detectionRuleCandidates: "/detection/rules/candidates",
  detectionRuleCandidate: (candidateId: string) => `/detection/rules/candidates/${encodeURIComponent(candidateId)}`,
  /** 프로토콜 설정(정상 프로토콜 = 인터페이스별 허용 경로, contracts/protocol-settings-ui.md): 목록 → 인터페이스 상세. */
  detectionRuleProtocols: "/detection/rules/protocols",
  detectionRuleProtocol: (interfaceId: string) => `/detection/rules/protocols/${encodeURIComponent(interfaceId)}`,
  /** 응답 코드(사전 메시지 + 거래 실패 규칙 코드별 위험도, contracts/response-codes-ui.md): 목록 → 코드 상세. */
  detectionRuleResponseCodes: "/detection/rules/response-codes",
  detectionRuleResponseCode: (code: string) => `/detection/rules/response-codes/${encodeURIComponent(code)}`,
  detectionModels: "/detection/models",
  detectionModel: (versionId: string) => `/detection/models/${encodeURIComponent(versionId)}`,
  detectionEvaluations: "/detection/evaluations",
  detectionEvaluation: (evaluationId: string) => `/detection/evaluations/${encodeURIComponent(evaluationId)}`,
} as const;

export type TopNavId = "operations" | "analysis" | "detection";
export const topNavItems: { id: TopNavId; label: string; to: string; adminOnly?: boolean }[] = [
  { id: "operations", label: "운영 현황", to: paths.operations },
  { id: "analysis", label: "이상 분석", to: paths.analysis },
  { id: "detection", label: "탐지 설정", to: paths.detectionOperations, adminOnly: true },
];
export const visibleTopNavItems = (role: UserRole) =>
  topNavItems.filter((item) => role === "admin" || !item.adminOnly);

export const activeTopNav = (pathname: string): TopNavId | "settings" | null =>
  pathname === paths.settings
    ? "settings"
    : pathname.startsWith(paths.analysis)
      ? "analysis"
      : pathname.startsWith(paths.detection)
        ? "detection"
        : pathname.startsWith(paths.operations)
          ? "operations"
          : null;

export type DetectionMenuId = "operations" | "rules" | "models" | "evaluations";
export const detectionMenu: { id: DetectionMenuId; label: string; to: string }[] = [
  { id: "operations", label: "운영 설정", to: paths.detectionOperations },
  { id: "rules", label: "룰 설정", to: paths.detectionRules },
  { id: "models", label: "머신러닝 모델", to: paths.detectionModels },
  { id: "evaluations", label: "평가 결과", to: paths.detectionEvaluations },
];
export const activeDetectionMenu = (pathname: string): DetectionMenuId | null =>
  detectionMenu.find((item) => pathname === item.to || pathname.startsWith(item.to + "/"))?.id ?? null;

/** URL 선택값(탭·단계·항목). 첫 값이 기본값. */
export const urlOptions = {
  operationsTab: ["overview", "collect"],
  /** 알림 페이지 보기(notifications.md 패널 보기와 같은 값). */
  notificationsView: ["unread", "all"],
  settingsSection: ["notifications", "integrations", "display", "profile"],
  /** 머신러닝 모델 새 학습의 틀(models-ui.md 틀 절). 첫 값이 기본. */
  modelFrame: ["row", "trend"],
  evaluationsTab: ["current", "all"],
  jobsTab: ["all", "running", "done", "failed"],
  jobsKind: ["all", "train", "evaluate", "evaluation_set", "compare", "recommend_thresholds", "recommend_relations", "trend_rule_reference"],
  /** 규칙 추천 탭: 이상 징후(처리 시간 후보·임계값 재추천) / 실행 흐름 규칙(경로·단계 조건). */
  ruleCandidatesTab: ["anomaly", "flow"],
} as const;
/** 작업 영역 단계 수(navigation.md). 단계 화면은 각 하위 Issue에서 붙인다. */
export const workStepCount = { train: 3, compare: 3, replace: 3 } as const;

/** 미지정은 기본값(주소 그대로), 잘못된 값은 기본값으로 replace 정규화 대상. */
export const resolveOption = <T extends string>(
  value: string | null,
  allowed: readonly T[],
): { value: T; invalid: boolean } =>
  value === null
    ? { value: allowed[0], invalid: false }
    : allowed.includes(value as T)
      ? { value: value as T, invalid: false }
      : { value: allowed[0], invalid: true };

/** 단계(1..max): 미지정은 1, 범위 밖·숫자 아님은 가까운 유효 단계로 replace 정규화 대상. */
export const resolveStep = (value: string | null, max: number): { value: number; invalid: boolean } => {
  if (value === null) return { value: 1, invalid: false };
  const parsed = Number(value);
  if (!/^\d+$/.test(value) || !Number.isInteger(parsed)) return { value: 1, invalid: true };
  const clamped = Math.min(max, Math.max(1, parsed));
  return { value: clamped, invalid: clamped !== parsed };
};

/** 현재 쿼리를 보존하면서 한 값만 바꾼 주소(기타 쿼리 보존 규칙). */
export const withSearchParam = (search: string | URLSearchParams, key: string, value: string | null) => {
  const next = new URLSearchParams(search);
  if (value === null) next.delete(key);
  else next.set(key, value);
  const text = next.toString();
  return text ? `?${text}` : "";
};

/**
 * 옛 주소 → 새 주소(replace). 폐지 화면: /detection/pipeline,
 * 탐지 관리 실험·운영 그룹(create·evaluation·versions·collection), 저장된 탐지 판정(/analysis/process-decisions → 이상 분석, #105).
 */
export const legacyRedirect = (pathname: string, search: string): string | null => {
  const params = new URLSearchParams(search);
  switch (pathname.replace(/\/+$/, "") || "/") {
    case "/analysis/process-decisions":
      return paths.analysis;
    case "/detection":
    case "/detection/pipeline":
    case "/detection/versions":
      return paths.detectionOperations;
    case "/detection/create":
      return params.get("tab") === "rules" ? paths.detectionRules : paths.detectionModels;
    case "/detection/evaluation":
      return paths.detectionEvaluations;
    case "/detection/collection":
      return `${paths.operations}?tab=collect`;
    default:
      return null;
  }
};

const appPathPatterns: RegExp[] = [
  /^\/notifications$/,
  /^\/operations$/,
  /^\/analysis$/,
  /^\/analysis\/d\/[^/]+$/,
  /^\/analysis\/incidents$/,
  /^\/analysis\/incidents\/[^/]+$/,
  /^\/analysis\/trends$/,
  /^\/analysis\/trends\/[^/]+$/,
  /^\/settings$/,
  /^\/detection\/operations$/,
  /^\/detection\/operations\/replace$/,
  /^\/detection\/operations\/jobs$/,
  /^\/detection\/operations\/jobs\/[^/]+$/,
  /^\/detection\/rules$/,
  /^\/detection\/rules\/candidates$/,
  /^\/detection\/rules\/candidates\/[^/]+$/,
  /^\/detection\/rules\/protocols$/,
  /^\/detection\/rules\/protocols\/[^/]+$/,
  /^\/detection\/rules\/response-codes$/,
  /^\/detection\/rules\/response-codes\/[^/]+$/,
  /^\/detection\/models$/,
  /^\/detection\/models\/[^/]+$/,
  /^\/detection\/evaluations$/,
  /^\/detection\/evaluations\/[^/]+$/,
];
export const isAppPath = (pathname: string) => appPathPatterns.some((pattern) => pattern.test(pathname));

/** 로그인 복귀 주소: 앱 내부 허용 경로만(외부 URL·프로토콜 상대 URL 금지). 옛 주소는 새 주소로 바꿔 허용. */
export const safeReturnPath = (value: unknown, fallback: string = paths.operations) => {
  if (typeof value !== "string" || !value.startsWith("/") || value.startsWith("//")) return fallback;
  try {
    const parsed = new URL(value, "https://local.invalid");
    if (parsed.origin !== "https://local.invalid") return fallback;
    const legacy = legacyRedirect(parsed.pathname, parsed.search);
    if (legacy) return legacy;
    return isAppPath(parsed.pathname) ? parsed.pathname + parsed.search + parsed.hash : fallback;
  } catch {
    return fallback;
  }
};
/** 첫 화면: 휴대폰 폭이면 알림 페이지, 그 밖은 운영 현황(navigation.md 기본 경로). */
export const homePath = (mobile: boolean) => (mobile ? paths.notifications : paths.operations);
/** 로그인 복귀 주소. 돌아갈 주소가 없거나 허용되지 않으면 fallback(첫 화면). 일반 사용자의 탐지 설정 주소도 fallback. */
export const loginReturnPath = (value: unknown, role: UserRole, fallback: string = paths.operations) => {
  const path = safeReturnPath(value, fallback);
  return role !== "admin" && new URL(path, "https://local.invalid").pathname.startsWith(paths.detection)
    ? fallback
    : path;
};
