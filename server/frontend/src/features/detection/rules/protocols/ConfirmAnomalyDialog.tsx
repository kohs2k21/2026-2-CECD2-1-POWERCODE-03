import { useEffect, useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { Button } from "@/components/ui/button";
import { DialogFooter } from "@/components/ui/dialog";
import { ErrorState, LoadingState } from "@/components/ui/feedback";
import { Modal } from "@/components/ui/Modal";
import { accountQueryKey } from "@/lib/query";
import { useAuthSession } from "@/services/auth/AuthSessionProvider";
import { notificationListQueryName, unreadCountQueryName } from "@/features/notifications/useNotifications";
import { errorCode, requestFromState } from "../ruleDraft";
import { isStageRule, type RuleSetRequest, type RuleSetState } from "../ruleSetApi";
import { useRuleSet } from "../useRuleSet";
import { useRuleSetSave } from "../useRuleSetSave";
import { CONFIRMED_LIMIT, CONFIRMED_MAX, KEY_TOO_LONG, protocolEntry } from "./protocolLabels";
import { CONFIRM_ANOMALY, confirmAnomalyMessage, keyTooLong } from "./protocolReview";
import { protocolReviewSummaryQueryName } from "./useProtocolReviewSummary";

/** rowsMissing = 행이 빠진 거래에서 나온 구성(확인창에 경고를 붙인다). */
export type ConfirmTarget = { interfaceId: string; compositionKey: string; decisionId: string; rowsMissing: boolean };
/** [4.1절 밖] 확인창을 여는 사이 항목이 이전 형식으로 바뀐 경우(버튼은 이전 형식 항목이면 처음부터 숨긴다). */
export const CONFIRM_OLD_FORMAT = "이 인터페이스 항목이 이전 형식이라 이상으로 확정할 수 없습니다.";

/**
 * [이상으로 확정] 저장 본문(protocol-settings-ui.md 5.1절, rule-set.md v5.3): 지금 상태 + 그 항목 `confirmedAnomalies`에 구성 키 추가.
 * 항목이 없으면 확정 전용 새 항목(`stages: []`). 이전 형식 항목이면 null(더할 곳이 없다).
 */
export const confirmAnomalyRequest = (state: RuleSetState, target: ConfirmTarget, confirm: boolean): RuleSetRequest | null => {
  const base = requestFromState(state, confirm);
  const entry = protocolEntry(state, target.interfaceId);
  if (entry && !isStageRule(entry)) return null;
  if (entry) {
    return {
      ...base,
      protocolRules: base.protocolRules.map((rule) => (rule.id === entry.id && isStageRule(rule) && !rule.confirmedAnomalies.includes(target.compositionKey)
        ? { ...rule, confirmedAnomalies: [...rule.confirmedAnomalies, target.compositionKey] } : rule)),
    };
  }
  return {
    ...base,
    protocolRules: [...base.protocolRules, {
      id: null, clientRef: "protocol-confirm", interfaceId: target.interfaceId, stages: [], compositions: [], confirmedAnomalies: [target.compositionKey],
      severity: "critical", enabled: true, source: { kind: "alert", decisionId: target.decisionId },
    }],
  };
};
const blockedText = (state: RuleSetState, target: ConfirmTarget) => {
  const entry = protocolEntry(state, target.interfaceId);
  if (entry && !isStageRule(entry)) return CONFIRM_OLD_FORMAT;
  if (keyTooLong(target.compositionKey)) return KEY_TOO_LONG;
  if (entry && isStageRule(entry) && !entry.confirmedAnomalies.includes(target.compositionKey) && entry.confirmedAnomalies.length >= CONFIRMED_MAX) return CONFIRMED_LIMIT;
  return null;
};

/**
 * [이상으로 확정](관리자, 알림·분석 상세 공용): 현재 룰 세트를 읽어 서버 미리보기 변경 요약 + 4.1절 문장의 확인창 → 저장(일반 룰 세트 저장 흐름).
 * 409 충돌이면 다시 읽은 상태로 다시 묻는다. 저장하면 알림·확인 대기 요약을 다시 읽는다(묶음이 "이상으로 확정됨"이 됨). 알림 작은 창 밖에 연다.
 */
export const ConfirmAnomalyDialog = ({ target, onClose }: { target: ConfirmTarget; onClose: () => void }) => {
  const rules = useRuleSet();
  const cache = useQueryClient();
  const { user } = useAuthSession();
  const reload = async () => {
    const result = await rules.refetch();
    return result.isError ? undefined : result.data;
  };
  const [askedFor, setAskedFor] = useState<number | null>(null);
  const [saved, setSaved] = useState(false);
  const save = useRuleSetSave({
    state: rules.data, reload, onCancel: onClose,
    onSaved: () => {
      setSaved(true);
      for (const name of [notificationListQueryName, unreadCountQueryName, protocolReviewSummaryQueryName]) void cache.invalidateQueries({ queryKey: accountQueryKey(name, user?.id) });
    },
  });
  const state = rules.data;
  const blocked = state ? blockedText(state, target) : null;
  // 읽은 버전마다 한 번 묻는다(충돌 뒤 다시 읽으면 버전이 바뀌어 다시 묻는다). 저장 중·저장 뒤에는 묻지 않는다.
  useEffect(() => {
    if (!state || blocked || saved || save.busy || askedFor === state.revision) return;
    setAskedFor(state.revision);
    const creates = !protocolEntry(state, target.interfaceId);
    void save.open((confirm) => confirmAnomalyRequest(state, target, confirm)!, {
      title: CONFIRM_ANOMALY, actionText: CONFIRM_ANOMALY, lead: confirmAnomalyMessage(target.interfaceId, creates, target.rowsMissing),
    });
  }, [state, blocked, saved, save.busy, askedFor]); // eslint-disable-line react-hooks/exhaustive-deps

  if (save.dialog) return save.dialog;
  const shown = rules.isPending || rules.isError || blocked || save.banner;
  if (!shown) return null;
  return (
    <Modal isOpen onOpenChange={(open) => { if (!open) onClose(); }} title={CONFIRM_ANOMALY}>
      <div className="grid gap-3 text-sm" data-confirm-anomaly>
        {rules.isPending && <LoadingState>현재 운영 룰 조회 중…</LoadingState>}
        {rules.isError && <ErrorState title={`현재 운영 룰 조회 실패 · ${errorCode(rules.error)}`} onRetry={() => void rules.refetch()} retryLabel="다시 조회" />}
        {blocked && <p role="alert" className="text-warning-text">{blocked}</p>}
        {save.banner}
      </div>
      <DialogFooter>
        <Button variant="outline" onClick={onClose}>닫기</Button>
      </DialogFooter>
    </Modal>
  );
};
