import { Fragment, useState, type ReactNode } from "react";
import { Link } from "react-router-dom";
import { IconArrowLeft, IconChevronDown, IconChevronRight } from "@tabler/icons-react";
import { paths } from "@/app/routes";
import { DescriptionList } from "@/components/layout/DescriptionList";
import { SectionCard } from "@/components/layout/SectionCard";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { ErrorState, LoadingState } from "@/components/ui/feedback";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { DASH, stampText } from "@/features/analysis/labels";
import { frameLabels } from "@/features/detection/models/modelFrames";
import { TREND_TERM, severityLabels } from "@/features/detection/rules/ruleDraft";
import { numberText } from "@/features/operations/format";
import { useAuthSession } from "@/services/auth/AuthSessionProvider";
import type { TrendEpisode, TrendEpisodeDetail, TrendTick } from "./trendApi";
import { TrendChart } from "./TrendChart";
import { EpisodeStatusBadge } from "./TrendEpisodeListView";
import { causeText, ratioPercent, scoreText, targetText, tickBadge, tickTone, trendText } from "./trendLabels";

type Query<T> = { data: T | undefined; isPending: boolean; isError: boolean; error: unknown; refetch: () => unknown };

/** 모델 이름표 `시계열 모델 · Isolation Forest`(이름을 모르면 방법 id). */
export const trendModelText = (item: Pick<TrendEpisode, "methodId" | "methodName"> & { severity?: TrendEpisode["severity"] }) =>
  item.methodId.startsWith("soft:")
    // 창 변화 규칙 구간(rule-set.md v4): 종류 · 규칙 이름 · 위험도.
    ? `${TREND_TERM} · ${item.methodName ?? item.methodId}${item.severity ? ` · ${severityLabels[item.severity]}` : ""}`
    : `${frameLabels.trend} · ${item.methodName ?? item.methodId}`;
const resultCell = (tick: TrendTick) => {
  const tone = tickTone(tick);
  return (
    <span className="flex flex-wrap items-center gap-1.5">
      <Badge variant={tickBadge[tone]}>{trendText.tickResult[tone]}</Badge>
      {(tone === "notReady" || tone === "failed") && <span className="text-xs text-muted-foreground" title={tick.cause ?? undefined}>{causeText(tick.cause, tick.failureCode)}</span>}
    </span>
  );
};

/** 펼친 tick: 창 요약(evidence summary) + 창 마지막 칸 값(lastBin) + 피처 값. 서버는 tick마다 칸 배열을 보내지 않는다(그래프가 칸을 잇는다). */
const TickExpanded = ({ tick }: { tick: TrendTick }) => {
  const w = tick.summary;
  const bin = tick.lastBin;
  const features = Object.entries(tick.features);
  if (!w && !bin && !features.length) return <p className="text-sm text-muted-foreground">{DASH}</p>;
  return (
    <div className="grid gap-3 py-2">
      {w && <p className="text-xs text-muted-foreground">{trendText.windowSummary(w.binCount, w.arrivals, w.completions, w.lateRows, w.coverageUnknownBins)}</p>}
      {bin && (
        <dl className="grid grid-cols-2 gap-x-4 gap-y-1 text-xs sm:grid-cols-3" aria-label="칸 값">
          <div className="flex gap-1"><dt className="text-muted-foreground">{trendText.decisionBin}</dt><dd className="tabular-nums">{stampText(bin.binStart).slice(6, 11)}{bin.coverageUnknown ? ` · ${trendText.causeLabels.coverage_unknown}` : ""}</dd></div>
          <div className="flex gap-1"><dt className="text-muted-foreground">{trendText.colArrivals}</dt><dd className="tabular-nums">{bin.arrivals === null ? DASH : numberText(bin.arrivals)}</dd></div>
          <div className="flex gap-1"><dt className="text-muted-foreground">{trendText.colCompletions}</dt><dd className="tabular-nums">{bin.completions === null ? DASH : numberText(bin.completions)}</dd></div>
          <div className="flex gap-1"><dt className="text-muted-foreground">{trendText.seriesMedian}</dt><dd className="tabular-nums">{bin.elapsedMedianMs === null ? DASH : `${numberText(Math.round(bin.elapsedMedianMs))} ms`}</dd></div>
          <div className="flex gap-1"><dt className="text-muted-foreground">{trendText.colP95}</dt><dd className="tabular-nums">{bin.elapsedP95Ms === null ? DASH : `${numberText(Math.round(bin.elapsedP95Ms))} ms`}</dd></div>
          <div className="flex gap-1"><dt className="text-muted-foreground">{trendText.colFailure}</dt><dd className="tabular-nums">{bin.failures === null ? DASH : numberText(bin.failures)} · {ratioPercent(bin.failureRatio)}</dd></div>
        </dl>
      )}
      {features.length > 0 && (
        <div className="grid gap-1">
          <h4 className="text-xs font-medium">{trendText.featuresTitle}</h4>
          <dl className="flex flex-wrap gap-x-4 gap-y-1 text-xs">
            {features.map(([key, value]) => (
              <div key={key} className="flex gap-1"><dt className="font-mono text-muted-foreground">{key}</dt><dd className="tabular-nums">{value === null ? DASH : Number.isInteger(value) ? numberText(value) : value.toFixed(3)}</dd></div>
            ))}
          </dl>
        </div>
      )}
    </div>
  );
};

const TickTable = ({ ticks, truncated }: { ticks: TrendTick[]; truncated: boolean }) => {
  const [open, setOpen] = useState<string | null>(null);
  const sorted = [...ticks].sort((a, b) => Date.parse(b.tickAt) - Date.parse(a.tickAt));
  return (
    <SectionCard title={trendText.tickTable} description={truncated ? `${trendText.tickTableNote} ${trendText.truncated(ticks.length)}` : trendText.tickTableNote} aria-label={trendText.tickTable}>
      <div className="max-h-[32rem] overflow-auto" tabIndex={0}>
        <Table aria-label={`${trendText.tickTable} 표`}>
          <TableHeader>
            <TableRow>
              <TableHead className="w-8" />
              <TableHead>{trendText.colTick}</TableHead>
              <TableHead>{trendText.colResult}</TableHead>
              <TableHead className="text-right">{trendText.colScoreThreshold}</TableHead>
              <TableHead className="text-right max-md:hidden">{trendText.colArrivals}</TableHead>
              <TableHead className="text-right max-md:hidden">{trendText.colCompletions}</TableHead>
              <TableHead className="text-right max-md:hidden">{trendText.colP95}</TableHead>
              <TableHead className="text-right max-md:hidden">{trendText.colFailure}</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {sorted.map((tick) => {
              const last = tick.lastBin;
              const expanded = open === tick.tickAt;
              const Chevron = expanded ? IconChevronDown : IconChevronRight;
              return (
                <Fragment key={tick.tickAt}>
                  <TableRow data-tick={tickTone(tick)} className={tickTone(tick) === "anomalous" ? "bg-warning-soft/40" : undefined}>
                    <TableCell>
                      <Button variant="ghost" size="icon" className="size-7" aria-expanded={expanded} aria-label={`${stampText(tick.tickAt)} 칸 값 ${expanded ? "접기" : "펼치기"}`} onClick={() => setOpen(expanded ? null : tick.tickAt)}>
                        <Chevron aria-hidden="true" />
                      </Button>
                    </TableCell>
                    <TableCell className="tabular-nums">{stampText(tick.tickAt).slice(6)}</TableCell>
                    <TableCell>{resultCell(tick)}</TableCell>
                    <TableCell className="text-right whitespace-nowrap tabular-nums">{scoreText(tick.score, tick.threshold)}</TableCell>
                    <TableCell className="text-right tabular-nums max-md:hidden">{last?.arrivals == null ? DASH : numberText(last.arrivals)}</TableCell>
                    <TableCell className="text-right tabular-nums max-md:hidden">{last?.completions == null ? DASH : numberText(last.completions)}</TableCell>
                    <TableCell className="text-right tabular-nums max-md:hidden">{last?.elapsedP95Ms == null ? DASH : `${numberText(Math.round(last.elapsedP95Ms))} ms`}</TableCell>
                    <TableCell className="text-right tabular-nums max-md:hidden">{ratioPercent(last?.failureRatio ?? null)}</TableCell>
                  </TableRow>
                  {expanded && (
                    <TableRow>
                      <TableCell colSpan={8} className="whitespace-normal">
                        <TickExpanded tick={tick} />
                      </TableCell>
                    </TableRow>
                  )}
                </Fragment>
              );
            })}
          </TableBody>
        </Table>
      </div>
    </SectionCard>
  );
};

/** 시계열 이상 구간 상세(analysis-ui.md "시계열 이상 구간" 절): 구간 요약 → 분 단위 그래프(3개 세로) → tick 표. 휴대폰 폭에서도 같은 순서(표는 핵심 칸만). */
export const TrendEpisodeDetailView = ({ query, backHref, backLabel = trendText.detailBack }: { query: Query<TrendEpisodeDetail>; backHref: string; backLabel?: string }) => {
  const { user } = useAuthSession();
  const detail = query.data;
  const back = (
    <Button asChild variant="ghost" size="sm">
      <Link to={backHref}><IconArrowLeft aria-hidden="true" />{backLabel}</Link>
    </Button>
  );
  let body: ReactNode;
  if (query.isPending && !detail) body = <LoadingState />;
  else if (!detail) body = <ErrorState title={`${trendText.detailCrumb} 조회 실패 · ${query.error instanceof Error ? query.error.message : String(query.error)}`} onRetry={() => void query.refetch()} />;
  else {
    const { episode, ticks, series, truncated } = detail;
    const threshold = ticks.find((tick) => tick.threshold !== null)?.threshold ?? null;
    body = (
      <>
        <SectionCard
          title={targetText(episode)}
          description={trendText.detailNoChange}
          aria-label="구간 요약"
          action={<><span className="contents">{back}</span><EpisodeStatusBadge status={episode.status} /></>}
        >
          <DescriptionList
            items={[
              { label: trendText.detailRange, value: trendText.rangeValue(stampText(episode.firstTickAt), stampText(episode.lastAnomalousTickAt), episode.status === "open") },
              { label: trendText.detailAnomalous, value: trendText.minutesValue(episode.anomalousTicks) },
              { label: trendText.detailNotReady, value: episode.notReadyMinutes ? trendText.minutesValue(episode.notReadyMinutes) : DASH },
              { label: trendText.detailMaxScore, value: scoreText(episode.maxScore, threshold) },
              { label: trendText.decisionWindow, value: trendText.detailWindow(episode.lookbackMinutes) },
              {
                label: trendText.detailModel,
                value: user?.userType === "admin" && episode.modelVersionId
                  ? <Link className="text-link underline-offset-2 hover:underline" to={paths.detectionModel(episode.modelVersionId)}>{trendModelText(episode)}</Link>
                  : trendModelText(episode),
              },
            ]}
          />
        </SectionCard>
        <SectionCard title={trendText.chartTitle} description={trendText.chartNote} aria-label={trendText.chartTitle}>
          <TrendChart series={series} ticks={ticks} />
        </SectionCard>
        <TickTable ticks={ticks} truncated={truncated} />
      </>
    );
  }
  return (
    <div className="grid gap-4">
      {!detail && <div className="flex flex-wrap items-center gap-2 text-sm">{back}</div>}
      {body}
    </div>
  );
};
