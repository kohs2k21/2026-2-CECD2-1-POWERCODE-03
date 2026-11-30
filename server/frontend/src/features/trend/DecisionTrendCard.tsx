import type { ReactNode } from "react";
import { Link, useLocation } from "react-router-dom";
import { paths } from "@/app/routes";
import { DescriptionList } from "@/components/layout/DescriptionList";
import { SectionCard } from "@/components/layout/SectionCard";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { ErrorState, LoadingState } from "@/components/ui/feedback";
import { DASH, stampText } from "@/features/analysis/labels";
import type { DecisionTrend } from "./trendApi";
import { causeText, scoreText, targetText, tickTone, trendText } from "./trendLabels";
import { useDecisionTrend } from "./useTrend";

const hhmm = (iso: string | null | undefined) => (iso ? stampText(iso).slice(6, 11) : DASH);
/** 1분 칸 `17:15 ~ 17:16`(칸 시작 ~ 판정 시각). */
const binRange = (binStart: string | null) => (binStart ? `${hhmm(binStart)} ~ ${hhmm(new Date(Date.parse(binStart) + 60_000).toISOString())}` : DASH);

/** 상태 배지 4개(+ 판정 준비 중·연결 불가): 구간 판정 전 / 정상 / 이상 징후 / 미판정(사유). 늦게 도착은 배지와 함께 따로 보인다. */
const badgeOf = (result: DecisionTrend): { badge: ReactNode; note: string | null; details: boolean } => {
  if (result.state === "unlinked") {
    const reason = trendText.unlinkedReasons[result.reason ?? ""] ?? result.reason ?? DASH;
    return { badge: <Badge variant="secondary">{trendText.decisionUnlinked(reason)}</Badge>, note: null, details: false };
  }
  if (result.state === "pending" || !result.tick) {
    return result.trendModelActive
      ? { badge: <Badge variant="secondary">{trendText.decisionPending}</Badge>, note: trendText.decisionPendingNote(hhmm(result.binStart)), details: false }
      : { badge: <Badge variant="secondary">{trendText.decisionPreparing}</Badge>, note: trendText.decisionPreparingNote, details: false };
  }
  const tick = result.tick;
  const tone = tickTone(tick);
  if (tone === "anomalous") return { badge: <Badge variant="warning">{trendText.decisionAnomalous}</Badge>, note: null, details: true };
  if (tone === "notReady") return { badge: <Badge variant="secondary">{trendText.decisionNotReady(causeText(tick.cause, tick.failureCode))}</Badge>, note: null, details: true };
  if (tone === "failed") return { badge: <Badge variant="critical">{trendText.decisionFailed(causeText(tick.cause, tick.failureCode))}</Badge>, note: null, details: true };
  return { badge: <Badge variant="success">{trendText.decisionNormal}</Badge>, note: null, details: true };
};

/**
 * 판정 상세의 "같은 시간 구간의 시계열 결과"(사용자 11/30 안A — Process Flow 묶음 아래 별도 카드, trend-decision.md 11절).
 * 그 행의 분 b → 같은 대상의 `tickAt = b + 1분` 시계열 판정. PROCESS 판정의 결과·등급·위험도를 바꾸지 않는다는 문장을 늘 함께 둔다. 구간이 있으면 시계열 상세로 가는 링크.
 */
export const DecisionTrendCard = ({ decisionId }: { decisionId: string }) => {
  const location = useLocation();
  const query = useDecisionTrend(decisionId);
  const result = query.data;
  let body: ReactNode;
  let action: ReactNode = undefined;
  if (query.isPending) body = <LoadingState />;
  else if (!result) body = <ErrorState title={`${trendText.decisionCard} 조회 실패 · ${query.error instanceof Error ? query.error.message : String(query.error)}`} onRetry={() => void query.refetch()} />;
  else {
    const view = badgeOf(result);
    const tick = result.tick;
    action = <>{view.badge}{result.late && <Badge variant="outline" data-trend-late>{trendText.decisionLate}</Badge>}</>;
    body = (
      <>
        {view.note && <p className="text-sm text-muted-foreground">{view.note}</p>}
        {result.late && <p className="text-sm text-muted-foreground">{trendText.decisionLateNote}</p>}
        <DescriptionList
          items={[
            { label: trendText.decisionBin, value: binRange(result.binStart) },
            { label: trendText.decisionTarget, value: targetText(result.key) },
            ...(view.details && tick
              ? [
                  { label: trendText.decisionScore, value: scoreText(tick.score, tick.threshold) },
                  { label: trendText.decisionWindow, value: trendText.detailWindow(tick.lookbackMinutes) },
                ]
              : []),
          ]}
        />
        {result.episode && tick && tickTone(tick) === "anomalous" && (
          <div>
            <Button asChild size="sm" variant="outline">
              <Link to={paths.analysisTrend(result.episode.id)} state={{ returnTo: location.pathname + location.search }}>{trendText.decisionEpisodeLink}</Link>
            </Button>
          </div>
        )}
        <p className="text-xs text-muted-foreground" data-trend-no-change>{trendText.decisionNoChange}</p>
      </>
    );
  }
  return (
    <div data-decision-trend="card">
      <SectionCard title={trendText.decisionCard} action={action} aria-label={trendText.decisionCard}>{body}</SectionCard>
    </div>
  );
};
