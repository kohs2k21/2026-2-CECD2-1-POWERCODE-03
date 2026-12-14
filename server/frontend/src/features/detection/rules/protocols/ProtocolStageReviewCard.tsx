import { useState } from "react";
import { useLocation, useNavigate } from "react-router-dom";
import { SectionCard } from "@/components/layout/SectionCard";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { paths } from "@/app/routes";
import { useRuleSet } from "../useRuleSet";
import { ConfirmAnomalyDialog, type ConfirmTarget } from "./ConfirmAnomalyDialog";
import { KEY_TOO_LONG, count } from "./protocolLabels";
import {
  ADD_TO_PROTOCOL, CONFIRM_ANOMALY, canConfirm, keyTooLong, reviewBoxTitles, reviewLevelLabels, reviewResolution, reviewResolutionLabels, reviewStatusLabels,
  rowsMissing, stagesReasonText, type ProtocolReviewV2, type ProtocolStageAlertState, type ReviewStage,
} from "./protocolReview";

const START = "시작";
const Raw = ({ value }: { value: string }) => <span className="font-mono whitespace-pre">{value}</span>;
const registeredText = (stage: ReviewStage) => {
  if (stage.status === "known") return reviewStatusLabels.known;
  if (stage.status === "new" || !stage.registered) return "없음";
  return `앞 단계 ${stage.registered.dependsOn ?? START} · 어댑터 ${stage.registered.adapterType} · 채널 ${stage.registered.channelId}`;
};

/** 관리자 명령(analysis-ui.md 12/14): 상태가 null일 때만 [정상 프로토콜에 추가]·[이상으로 확정] — 알림과 같은 동작·같은 확인창. 상태는 현재 룰 세트와 대조(알림과 같은 규칙). */
const AdminCommands = ({ review, decisionId }: { review: ProtocolReviewV2; decisionId: string }) => {
  const rules = useRuleSet();
  const navigate = useNavigate();
  const location = useLocation();
  const [confirming, setConfirming] = useState<ConfirmTarget | null>(null);
  if (!rules.data) return null;
  const resolution = reviewResolution(rules.data, review);
  if (resolution) return <Badge variant="secondary" data-protocol-resolution={resolution}>{reviewResolutionLabels[resolution]}</Badge>;
  const add = () => {
    const state: ProtocolStageAlertState = {
      returnTo: `${location.pathname}${location.search}`,
      ...(review.stages.length ? { alertStages: { decisionId, compositionKey: review.compositionKey, stages: review.stages, processCount: review.processCount } } : {}),
    };
    navigate(paths.detectionRuleProtocol(review.interfaceId), { state });
  };
  const confirmable = canConfirm(rules.data, review);
  return (
    <span className="flex flex-wrap items-center gap-2" data-review-commands="">
      <Button size="sm" variant="outline" onClick={add}>{ADD_TO_PROTOCOL}</Button>
      {confirmable && !keyTooLong(review.compositionKey) && (
        <Button size="sm" variant="outline"
          onClick={() => setConfirming({ interfaceId: review.interfaceId, compositionKey: review.compositionKey!, decisionId, rowsMissing: rowsMissing(review) })}>{CONFIRM_ANOMALY}</Button>
      )}
      {confirmable && keyTooLong(review.compositionKey) && <span data-key-too-long="" className="text-xs text-muted-foreground">{KEY_TOO_LONG}</span>}
      {confirming && <ConfirmAnomalyDialog target={confirming} onClose={() => setConfirming(null)} />}
    </span>
  );
};

/**
 * 프로토콜 구성 확인 칸(analysis-ui.md 12/14, 문장은 protocol-settings-ui.md 4.1절): 최종 판정 `evidence.protocolReview` version 2 — 판정 자체는 정상.
 * 비교표(단계 · 앞 단계 · 어댑터 · 채널 · 등록된 정의 · 상태) + 보조 단계(비교에서 뺌)·PROCESS_COUNT. `stages: []`이면 표 대신 사유 이름. user·admin 모두 보기, 명령은 관리자만.
 */
export const ProtocolStageReviewCard = ({ review, decisionId, isAdmin }: { review: ProtocolReviewV2; decisionId: string | null; isAdmin: boolean }) => (
  <SectionCard
    title={reviewBoxTitles[review.kind]}
    aria-label={reviewBoxTitles[review.kind]}
    headingLevel={2}
    description={<span>인터페이스 <Raw value={review.interfaceId} /></span>}
    action={
      <span className="flex flex-wrap items-center gap-2">
        <Badge variant={review.level === "review" ? "warning" : "secondary"} data-review-level={review.level}>{reviewLevelLabels[review.level]}</Badge>
        {isAdmin && decisionId && <AdminCommands review={review} decisionId={decisionId} />}
      </span>
    }
  >
    <div className="grid gap-3 text-sm" data-protocol-stage-review={review.kind}>
      {review.stages.length === 0 ? (
        <p data-review-reason="">{stagesReasonText(review)}</p>
      ) : (
        <Table aria-label="단계 비교 표">
          <TableHeader>
            <TableRow>{["단계", "앞 단계", "어댑터", "채널", "등록된 정의", "상태"].map((title) => <TableHead key={title}>{title}</TableHead>)}</TableRow>
          </TableHeader>
          <TableBody>
            {review.stages.map((stage) => (
              <TableRow key={stage.processId} data-review-stage={stage.processId} data-stage-status={stage.status}>
                <TableCell><Raw value={stage.processId} /></TableCell>
                <TableCell>{stage.dependsOn === null ? START : <Raw value={stage.dependsOn} />}</TableCell>
                <TableCell><Raw value={stage.adapterType} /></TableCell>
                <TableCell><Raw value={stage.channelId} /></TableCell>
                <TableCell className="whitespace-pre-wrap">{registeredText(stage)}</TableCell>
                <TableCell>
                  <Badge variant={stage.status === "known" ? "secondary" : "warning"}>{reviewStatusLabels[stage.status]}</Badge>
                </TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      )}
      <p className="text-muted-foreground" data-review-auxiliary="">
        보조 단계(비교에서 뺌) · {review.auxiliary.length ? <Raw value={review.auxiliary.join(", ")} /> : "없음"}
      </p>
      <p className="text-muted-foreground" data-review-process-count="">PROCESS_COUNT · {review.processCount === null ? "없음" : count(review.processCount)}</p>
    </div>
  </SectionCard>
);
