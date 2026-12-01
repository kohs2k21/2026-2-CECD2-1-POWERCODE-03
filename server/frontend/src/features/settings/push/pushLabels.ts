import type { PushStatus } from "@/services/push/pushClient";

/** 푸시 알림 카드 문구(contracts/push-alerts.md "화면" 절, 새 문구 — 사용자 승인 대상). 이 파일 한 곳에 모은다. */
export const pushText = {
  cardTitle: "푸시 알림",
  switchLabel: "이 기기에서 푸시 알림 받기",
  description: "새 사건과 위험도 상승을 이 기기의 알림으로 받습니다. 위 알림 대상의 위험도 하한을 따릅니다.",
  loading: "푸시 알림 상태를 확인하는 중...",
  insecure: "푸시 알림은 https 주소에서만 쓸 수 있습니다.",
  iosNeedsInstall: "iPhone·iPad는 공유 버튼의 '홈 화면에 추가'로 설치한 앱에서만 푸시 알림을 켤 수 있습니다.",
  unsupported: "이 브라우저는 푸시 알림을 지원하지 않습니다.",
  denied: "브라우저에서 이 사이트의 알림이 차단되어 있습니다. 브라우저 설정에서 알림을 허용한 뒤 다시 켜 주세요.",
  enabling: "푸시 알림을 켜는 중...",
  disabling: "푸시 알림을 끄는 중...",
  enabled: "이 기기에서 푸시 알림을 켰습니다.",
  disabled: "이 기기에서 푸시 알림을 껐습니다.",
  enableFailed: "푸시 알림을 켜지 못했습니다",
  disableFailed: "푸시 알림을 끄지 못했습니다",
  testButton: "시험 알림 보내기",
  testing: "시험 알림을 보내는 중...",
  testSent: "시험 알림을 보냈습니다.",
  testFailed: "시험 알림 실패",
} as const;

/** 켤 수 없는 까닭(없으면 null = 스위치를 쓸 수 있음). */
export const pushBlockedText = (status: PushStatus): string | null => {
  if (status.support === "insecure") return pushText.insecure;
  if (status.support === "ios_needs_install") return pushText.iosNeedsInstall;
  if (status.support === "unsupported") return pushText.unsupported;
  return status.permission === "denied" ? pushText.denied : null;
};

/** 오류 → 보일 코드: 서버 `code`, 화면 코드(push_*), 그 밖은 request_failed. */
export const pushErrorCode = (error: unknown): string => {
  const code = (error as { code?: unknown } | null)?.code;
  if (typeof code === "string" && code) return code;
  const status = (error as { status?: unknown } | null)?.status;
  return typeof status === "number" ? `http_${status}` : error instanceof TypeError ? "network_error" : "request_failed";
};
