import { HttpError } from "@/services/api/client";

export const LOGIN_FAILED_MESSAGE = "로그인에 실패했습니다. 잠시 후 다시 시도해 주세요.";

/** 잠금 응답(429 login_rate_limited, contracts/auth.md)의 남은 시간을 분 단위(올림)로 읽는다. 값이 없거나 이상하면 null. */
export const loginRetryMinutes = (error: unknown): number | null => {
  if (!(error instanceof HttpError) || error.code !== "login_rate_limited") return null;
  const seconds = (error.payload as { retryAfterSeconds?: unknown } | undefined)?.retryAfterSeconds;
  return typeof seconds === "number" && Number.isFinite(seconds) && seconds > 0 ? Math.ceil(seconds / 60) : null;
};

/** 로그인 화면에 보일 오류 문구. */
export const loginErrorMessage = (error: unknown): string => {
  if (error instanceof HttpError && error.code === "login_rate_limited") {
    const minutes = loginRetryMinutes(error);
    return minutes === null
      ? "로그인 시도가 너무 많습니다. 잠시 후 다시 시도해 주세요."
      : `로그인 시도가 너무 많습니다. ${minutes}분 뒤 다시 시도해 주세요.`;
  }
  return error instanceof Error && error.message ? error.message : LOGIN_FAILED_MESSAGE;
};
