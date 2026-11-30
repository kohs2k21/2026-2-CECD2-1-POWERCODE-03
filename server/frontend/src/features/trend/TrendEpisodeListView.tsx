import type { ReactNode } from "react";
import { Link } from "react-router-dom";
import { IconChevronRight, IconChevronsLeft } from "@tabler/icons-react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription } from "@/components/ui/card";
import { EmptyState, ErrorState, LoadingState } from "@/components/ui/feedback";
import { PendingRegion, TopProgress, useListPending } from "@/components/ui/pending";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { DASH, stampText } from "@/features/analysis/labels";
import type { TrendEpisodeList, TrendTarget } from "./trendApi";
import { targetText, trendText } from "./trendLabels";

export const trendStatusFilters = ["all", "open", "closed"] as const;
export type TrendStatusFilter = (typeof trendStatusFilters)[number];
export const trendPeriods = ["1d", "7d", "all"] as const;
export type TrendPeriod = (typeof trendPeriods)[number];
/** 대상 필터 값(어댑터 유형 · 프로세스 — 주소 `target`): `<어댑터 유형>\u001f<프로세스>`. */
export const targetValue = (target: TrendTarget) => `${target.adapterType}\u001f${target.processId}`;
export const targetOf = (value: string | null): TrendTarget | null => {
  const [adapterType, processId, extra] = (value ?? "").split("\u001f");
  return adapterType && processId && extra === undefined ? { adapterType, processId } : null;
};
type Query<T> = { data: T | undefined; isPending: boolean; isError: boolean; isPlaceholderData: boolean; error: unknown; refetch: () => unknown };
export type TrendListParams = { status: TrendStatusFilter; period: TrendPeriod; target: string | null; cursor: string | null };
const ALL = "__all";
const errorTitle = (error: unknown) => `${trendText.listTitle} 조회 실패 · ${error instanceof Error ? error.message : String(error)}`;

export const EpisodeStatusBadge = ({ status }: { status: "open" | "closed" }) =>
  status === "open" ? <Badge variant="warning">{trendText.openBadge}</Badge> : <Badge variant="secondary">{trendText.closedBadge}</Badge>;

/**
 * 시계열 이상 구간 목록(analysis-ui.md "시계열 이상 구간" 절): 목록 1행 = 구간 1개 = 알림 1건. `openedAt` 역순. 필터 = 상태·기간(구간 시작)·대상(어댑터 유형 · 프로세스). 줄 → 구간 상세.
 * 휴대폰 폭은 표 대신 카드 목록(알림 → 상세 흐름에서 목록으로 돌아올 수 있게).
 */
export const TrendEpisodeListView = ({ params, query, targets, detailHref, onChange }: {
  params: TrendListParams;
  query: Query<TrendEpisodeList>;
  /** 대상 필터 선택지(GET /api/analysis/trend-episodes/targets). */
  targets: TrendTarget[];
  detailHref: (id: string) => string;
  onChange: (next: Partial<TrendListParams>) => void;
}) => {
  const data = query.data;
  const pending = useListPending({ pending: query.isPlaceholderData, condition: `${params.status}|${params.period}|${params.target}` });
  let body: ReactNode;
  if (query.isPending && !data) body = <LoadingState />;
  else if (!data) body = <ErrorState title={errorTitle(query.error)} onRetry={() => void query.refetch()} />;
  else if (!data.items.length) body = <EmptyState>{trendText.empty}</EmptyState>;
  else
    body = (
      <>
        <Table aria-label={`${trendText.listTitle} 표`} className="max-md:hidden">
          <TableHeader>
            <TableRow>
              <TableHead>{trendText.colTarget}</TableHead>
              <TableHead>{trendText.colOpened}</TableHead>
              <TableHead>{trendText.colStatus}</TableHead>
              <TableHead className="text-right">{trendText.colAnomalous}</TableHead>
              <TableHead className="text-right">{trendText.colNotReady}</TableHead>
              <TableHead className="text-right">{trendText.colScore}</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {data.items.map((item) => (
              <TableRow key={item.id} data-trend-row={item.id}>
                <TableCell>
                  <Link to={detailHref(item.id)} className="font-medium text-link hover:underline">{targetText(item)}</Link>
                  <div className="text-xs text-muted-foreground">{trendText.detailWindow(item.lookbackMinutes)}</div>
                </TableCell>
                <TableCell className="tabular-nums">{stampText(item.openedAt)}</TableCell>
                <TableCell>
                  <span className="grid gap-0.5">
                    <EpisodeStatusBadge status={item.status} />
                    <span className="text-xs text-muted-foreground">{item.status === "closed" ? trendText.closedAt(stampText(item.closedAt)) : trendText.ongoing}</span>
                  </span>
                </TableCell>
                <TableCell className="text-right tabular-nums">{trendText.minutesValue(item.anomalousTicks)}</TableCell>
                <TableCell className="text-right tabular-nums">{item.notReadyMinutes ? trendText.minutesValue(item.notReadyMinutes) : DASH}</TableCell>
                <TableCell className="text-right tabular-nums">{item.maxScore === null ? DASH : item.maxScore.toFixed(3)}</TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
        <ul className="grid gap-2 md:hidden" aria-label={`${trendText.listTitle} 목록`}>
          {data.items.map((item) => (
            <li key={item.id}>
              <Link to={detailHref(item.id)} className="grid gap-1 rounded-md border bg-card px-3 py-2 text-sm hover:bg-accent" data-trend-card={item.id}>
                <span className="flex items-center justify-between gap-2">
                  <strong className="font-medium">{targetText(item)}</strong>
                  <EpisodeStatusBadge status={item.status} />
                </span>
                <span className="text-xs text-muted-foreground">
                  {trendText.colOpened} {stampText(item.openedAt)} · {trendText.colAnomalous} {trendText.minutesValue(item.anomalousTicks)}
                  {item.notReadyMinutes ? ` · ${trendText.colNotReady} ${trendText.minutesValue(item.notReadyMinutes)}` : ""}
                </span>
              </Link>
            </li>
          ))}
        </ul>
      </>
    );
  return (
    <Card className="relative gap-4">
      <TopProgress show={pending.show && pending.kind === "dim"} />
      <CardContent className="grid gap-4 max-md:px-4">
        <header className="grid gap-1">
          <h2 className="text-section-title">{trendText.listTitle}</h2>
          <CardDescription>{trendText.listNote}</CardDescription>
        </header>
        <div className="flex flex-wrap items-center gap-3 text-sm text-muted-foreground" aria-live="polite">
          <span id="trend-status-label">{trendText.filterStatus}</span>
          <Select value={params.status} onValueChange={(value) => onChange({ status: value as TrendStatusFilter, cursor: null })}>
            <SelectTrigger size="sm" aria-labelledby="trend-status-label"><SelectValue /></SelectTrigger>
            <SelectContent>{trendStatusFilters.map((value) => <SelectItem key={value} value={value}>{trendText.statusLabels[value]}</SelectItem>)}</SelectContent>
          </Select>
          <span id="trend-period-label">{trendText.filterPeriod}</span>
          <Select value={params.period} onValueChange={(value) => onChange({ period: value as TrendPeriod, cursor: null })}>
            <SelectTrigger size="sm" aria-labelledby="trend-period-label"><SelectValue /></SelectTrigger>
            <SelectContent>{trendPeriods.map((value) => <SelectItem key={value} value={value}>{trendText.periodLabels[value]}</SelectItem>)}</SelectContent>
          </Select>
          <span id="trend-process-label">{trendText.colTarget}</span>
          <Select value={params.target ?? ALL} onValueChange={(value) => onChange({ target: value === ALL ? null : value, cursor: null })}>
            <SelectTrigger size="sm" aria-labelledby="trend-process-label"><SelectValue /></SelectTrigger>
            <SelectContent>
              <SelectItem value={ALL}>{trendText.filterProcessAll}</SelectItem>
              {targets.map((target) => <SelectItem key={targetValue(target)} value={targetValue(target)}>{targetText(target)}</SelectItem>)}
            </SelectContent>
          </Select>
          <strong className="text-foreground">{data ? trendText.totalLine(data.total) : DASH}</strong>
        </div>
        {query.isError && data && <ErrorState title={`${errorTitle(query.error)} · 이전 관측값 표시`} onRetry={() => void query.refetch()} />}
        <PendingRegion show={pending.show} kind={pending.kind} pending={pending.pending} className="grid gap-4" label={trendText.listTitle}>
          {body}
        </PendingRegion>
        {data && (params.cursor || data.nextCursor) && (
          <nav aria-label="페이지" className="flex items-center justify-end gap-1 text-sm">
            <Button variant="ghost" size="sm" disabled={!params.cursor} onClick={() => onChange({ cursor: null })}><IconChevronsLeft aria-hidden="true" />처음</Button>
            <Button variant="ghost" size="sm" disabled={!data.nextCursor} onClick={() => onChange({ cursor: data.nextCursor })}>다음<IconChevronRight aria-hidden="true" /></Button>
          </nav>
        )}
      </CardContent>
    </Card>
  );
};
