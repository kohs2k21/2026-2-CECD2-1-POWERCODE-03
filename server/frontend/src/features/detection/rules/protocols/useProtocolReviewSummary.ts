import { useAccountQuery } from "@/lib/query";
import { readProtocolReviewSummary } from "../ruleSetApi";

export const protocolReviewSummaryQueryName = "protocol-review-summary";

/** 확인 대기 요약(protocol-settings-ui.md 5.2절, 관리자). 목록을 열 때마다 다시 읽는다(알림 처리·룰 세트 저장 뒤 수가 바뀜). */
export const useProtocolReviewSummary = () =>
  useAccountQuery({ name: protocolReviewSummaryQueryName, adminOnly: true, staleTime: 0, read: (signal) => readProtocolReviewSummary(signal) });
