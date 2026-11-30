import { useEffect, useRef, useState, type ReactNode } from "react";
import { motion, useReducedMotion } from "motion/react";
import { Link, useNavigate } from "react-router-dom";
import { IconActivity, IconAlertTriangle, IconChartBar, IconDatabaseImport, IconHelpCircle, IconRoute, IconServer, IconShieldCheck, IconStack2 } from "@tabler/icons-react";
import { paths } from "@/app/routes";
import { Badge } from "@/components/ui/badge";
import { EmptyState, ErrorState, LoadingState } from "@/components/ui/feedback";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { cn } from "@/lib/utils";
import { ScrollArea } from "@/components/ui/scroll-area";
import { Bars, CountText, Legend, Ring, SeriesChart, StatusCells, StatusShare, Tip, TrendChart, ValueLine, toneFill, type StatusCell, type StatusTone } from "./OverviewVisuals";
import type { RuleSetState } from "@/features/detection/rules/ruleSetApi";
import { defaultListParams, listSearch } from "@/features/analysis/data/analysisApi";
import { methodLabel } from "@/features/analysis/labels";
import { methodBadge, ratioText as ratioTextOf, trendMethodBadge, undecided } from "@/features/detection/operations/methodStatus";
import type { MethodStatus, MethodStatusReport } from "@/features/detection/operations/operationsApi";
import { resultCodeLabel } from "@/features/analysis/labels";
import { useAuthSession } from "@/services/auth/AuthSessionProvider";
import type { ProcessDecision } from "@/services/api/pipeline.api";
import { frameLabels } from "@/features/detection/models/modelFrames";
import { operationsFreshness, operationsFreshUntil, type OperationsOverview } from "../data/operations";
import {
  useCollectionQuery,
  useMethodStatusQuery,
  useOperationsQuery,
  useRecentDecisionsQuery,
  useRuleNamesQuery,
  useStorageQuery,
  useTrendQuery,
} from "../data/useOperationsQuery";
import { FULL, type WidgetId, type WidgetSize } from "../data/widgetLayout";
import { diskUsedRatio, readErrorTitle, type TrendView } from "../data/operationsReads";
import { inputModeLabel } from "./inputModeText";
import { DASH, UNMEASURED, bytesText, clockText, dayText, durationText, hourLabel, msText, numberText, percentText, stampText } from "../format";

const errorTitle = readErrorTitle;

/** 조회 상태 공통 처리: 최초 로딩 / 실패(이전 값 없음) / 이전 값 + 실패 표시. 실패를 정상·빈 값으로 바꾸지 않는다. */
const QueryState = <T,>({
  query,
  what,
  children,
}: {
  query: { data: T | undefined; isPending: boolean; isError: boolean; error: unknown; refetch: () => unknown };
  what: string;
  children: (data: T) => ReactNode;
}) => {
  if (query.isPending && query.data === undefined) return <LoadingState />;
  if (query.data === undefined)
    return <ErrorState title={errorTitle(query.error, what)} onRetry={() => void query.refetch()} />;
  return (
    <>
      {query.isError && <p className="text-sm text-destructive-text">{errorTitle(query.error, what)} · 이전 관측값 표시</p>}
      {children(query.data)}
    </>
  );
};

/** 신선도(operationsFreshness)가 오래됨으로 바뀌는 때(받은 시각 + maxAgeMs) 다시 그린다. */
export const useObservationFreshness = (data: OperationsOverview | undefined) => {
  const [now, setNow] = useState(Date.now);
  useEffect(() => {
    setNow(Date.now());
    if (!data) return;
    const delay = operationsFreshUntil(data) - Date.now() + 1;
    if (delay <= 0) return;
    const timer = window.setTimeout(() => setNow(Date.now()), Math.min(delay, 2_147_483_647));
    return () => window.clearTimeout(timer);
  }, [data]);
  return operationsFreshness(data, now);
};

const ML_TERM = "머신러닝 모델";

/**
 * 위젯 머리 아이콘 색(B안 위젯별 색, 12/01: 바탕색 없이 아이콘 색만). 보라였던 자리(최근 판정·룰·모델 작동 상태·정상 여부 미확인)는
 * 사용자 12/01 "보라색은 별로"에 따라 짙은 파랑(info-text)으로 바꿨다.
 */
export const widgetAccents: Record<WidgetId, { icon: typeof IconRoute; tone: string }> = {
  flow: { icon: IconRoute, tone: "text-link" },
  recent: { icon: IconActivity, tone: "text-info-text" },
  trend: { icon: IconChartBar, tone: "text-link" },
  active: { icon: IconShieldCheck, tone: "text-info-text" },
  queue: { icon: IconStack2, tone: "text-warning-text" },
  collect: { icon: IconDatabaseImport, tone: "text-success-text" },
  storage: { icon: IconServer, tone: "text-link" },
  anomaly: { icon: IconAlertTriangle, tone: "text-warning-text" },
  unavailable: { icon: IconHelpCircle, tone: "text-info-text" },
};

/** 위젯 본문 틀: 내용 영역 안에서 세로 가운데, 그래프가 남는 높이를 차지한다(flex-1). */
const Body = ({ children, className }: { children: ReactNode; className?: string }) => (
  <div className={cn("flex min-h-0 flex-1 flex-col justify-center gap-3", className)}>{children}</div>
);
const ratioText = (value: number | null) => (value === null ? DASH : percentText(value));

/**
 * 단계 흐름: 값 한 줄(원천 발생 → 판정) + 다섯 단계 점 잇기(정지된 선). 점: 기록이 있으면 채움, 없으면(`—`) 빈 점 — 범례로 알린다.
 * 올리면 단계·날짜까지 붙은 시각, 누르면 수집 점은 수집 탭, 저장 점은 이상 분석(다른 점은 이동 없음). 1x1은 이름·값을 툴팁으로만.
 */
const FlowWidget = ({ size, collectHref }: { size: WidgetSize; collectHref: string }) => {
  const query = useOperationsQuery();
  const navigate = useNavigate();
  return (
    <QueryState query={query} what="운영 관측">
      {(data) => {
        const stamp = (iso: string | undefined) => ({ value: clockText(iso), full: iso ? stampText(iso, true) : DASH, on: Boolean(iso) });
        const pending = data.stages.observationQueue?.pendingCount;
        const steps: { label: string; value: string; full: string; on: boolean; to?: string }[] = [
          { label: "수집", ...stamp(data.stages.collector?.lastProcessedAt), to: collectHref },
          { label: "정제", ...stamp(data.stages.redaction?.lastProcessedAt) },
          { label: "큐", value: pending === undefined ? `대기 ${DASH}` : `대기 ${numberText(pending)}`, full: pending === undefined ? `대기 ${DASH}` : `대기 ${numberText(pending)}건`, on: pending !== undefined },
          { label: "Detector", ...stamp(data.stages.detector?.lastProcessedAt) },
          { label: "저장", ...stamp(data.stages.judgmentStore?.lastProcessedAt), to: paths.analysis },
        ];
        const tile = size === 1;
        return (
          <Body>
            <ValueLine label="원천 발생 → 판정">{data.endToEndLatencyMs === undefined ? UNMEASURED : <CountText value={data.endToEndLatencyMs} format={msText} />}</ValueLine>
            <div className="relative py-2">
              <span aria-hidden="true" className="absolute top-[calc(0.5rem+5px)] left-[10%] h-0.5 w-4/5 rounded-full bg-link/30" />
              <ol className="relative grid grid-cols-5 gap-1" aria-label="단계 흐름">
                {steps.map((step) => (
                  <li key={step.label} className="min-w-0">
                    <Tip
                      tip={<span>{step.label} · {step.full}</span>}
                      label={`${step.label} ${step.full}`}
                      onClick={step.to ? () => navigate(step.to!) : undefined}
                      className="grid justify-items-center gap-1 text-center"
                    >
                      <span aria-hidden="true" data-recorded={step.on} className={cn("size-3 rounded-full ring-4 ring-card transition-transform hover:scale-125", step.on ? "bg-link" : "border-2 border-subtle bg-card")} />
                      {!tile && (
                        <>
                          <span className="text-xs font-medium" aria-hidden="true">{step.label}</span>
                          <span className="max-w-full truncate text-xs text-muted-foreground tabular-nums" aria-hidden="true">{step.value}</span>
                        </>
                      )}
                    </Tip>
                  </li>
                ))}
              </ol>
            </div>
            {!tile && (
              <Legend
                label="단계 흐름 범례"
                items={[
                  { key: "on", label: "기록 있음", swatch: "bg-link" },
                  { key: "off", label: "기록 없음", swatch: "border-subtle", shape: "ring" },
                ]}
              />
            )}
          </Body>
        );
      }}
    </QueryState>
  );
};

const decisionResult = (decision: ProcessDecision) =>
  decision.evidence?.anomalous === true ? "이상 확인" : decision.evidence?.anomalous === false ? "선택 경로 정상" : "정상 여부 미확인";
/** 판정 코드: 판정 상세 판정 요약과 같은 결과 코드 이름표(`상태 F 실패`), 원래 코드는 툴팁. 이름표가 없는 코드는 원래 코드 그대로(툴팁 없음). */
const decisionCodeNode = (code: string): ReactNode => {
  const name = resultCodeLabel(code);
  return name === code ? code : <span title={code}>{name}</span>;
};
const resultTone = (decision: ProcessDecision) => (decision.evidence?.anomalous === true ? "anomaly" : decision.evidence?.anomalous === false ? "normal" : "unknown");
const resultDot = { anomaly: "bg-destructive", normal: "bg-success", unknown: "bg-subtle" } as const;

/**
 * 최근 판정: 최근 20건(RECENT_DECISION_COUNT)을 카드 안에서 스크롤(기존 ScrollArea — 끝에 닿으면 휠이 페이지로 넘어간다).
 * 줄 전체가 판정 상세 링크. 범례 항목을 누르면 그 결과만 걸러 본다(다시 누르면 전체).
 */
const RecentWidget = () => {
  const query = useRecentDecisionsQuery();
  const [only, setOnly] = useState<string | null>(null);
  return (
    <QueryState query={query} what="최근 판정">
      {(rows) => {
        if (!rows.length) return <EmptyState>저장된 판정이 없습니다.</EmptyState>;
        const shown = only ? rows.filter((decision) => resultTone(decision) === only) : rows;
        // 걸러서 0건이면 이상 분석 목록과 같은 문구(DecisionListView).
        return (
          <Body className="justify-start">
            {!shown.length && <p className="text-sm text-muted-foreground">검색 또는 분류 조건에 맞는 판정이 없습니다.</p>}
            <ScrollArea className={cn("min-h-0 flex-1", !shown.length && "hidden")} data-recent-scroll="">
              <ul className="grid gap-1.5 pr-3 text-sm">
                {shown.map((decision) => (
                  <li key={decision.id}>
                    <Link
                      to={paths.analysisDecision(decision.id)}
                      aria-label={`판정 ${decision.id}`}
                      className="flex min-w-0 items-center gap-2 rounded-md border bg-muted/50 px-3 py-1.5 transition-colors outline-none hover:border-ring/40 hover:bg-muted focus-visible:ring-2 focus-visible:ring-ring/50"
                    >
                      <span aria-hidden="true" className={cn("size-2 shrink-0 rounded-full", resultDot[resultTone(decision)])} />
                      <span className="shrink-0 font-medium text-link">{decision.id.slice(0, 8)}</span>
                      <span className="min-w-0 truncate">
                        {decisionResult(decision)}
                        {decision.decisionCode && <> · {decisionCodeNode(decision.decisionCode)}</>}
                      </span>
                      <span className="ml-auto shrink-0 text-xs text-muted-foreground tabular-nums">{stampText(decision.decidedAt, true)}</span>
                    </Link>
                  </li>
                ))}
              </ul>
            </ScrollArea>
            <Legend
              label="최근 판정 범례 · 누르면 걸러 보기"
              active={only}
              onToggle={(key) => setOnly((current) => (current === key ? null : key))}
              items={[
                { key: "anomaly", label: "이상 확인", swatch: resultDot.anomaly },
                { key: "normal", label: "선택 경로 정상", swatch: resultDot.normal },
                { key: "unknown", label: "정상 여부 미확인", swatch: resultDot.unknown },
              ]}
            />
          </Body>
        );
      }}
    </QueryState>
  );
};

type TrendItem = TrendView["items"][number];
const TrendTable = ({ items }: { items: TrendItem[] }) => (
  <Table>
    <TableHeader>
      <TableRow>
        {["날짜", "판정", "이상 신호", "정상 여부 미확인"].map((title) => (
          <TableHead key={title}>{title}</TableHead>
        ))}
      </TableRow>
    </TableHeader>
    <TableBody>
      {items.map((item) => (
        <TableRow key={item.day}>
          <TableCell>{dayText(item.day)}</TableCell>
          <TableCell>{numberText(item.decisionCount)}</TableCell>
          <TableCell>{ratioText(item.anomalySignalRatio)}</TableCell>
          <TableCell>{ratioText(item.unavailableRatio)}</TableCell>
        </TableRow>
      ))}
    </TableBody>
  </Table>
);
/** 날짜 툴팁: 그날 판정 수·이상 신호·정상 여부 미확인(판정 추이 표 열 그대로). */
const dayTip = (item: TrendItem) => (
  <>
    <strong>{dayText(item.day)}</strong>
    <span>판정 {numberText(item.decisionCount)}</span>
    <span>이상 신호 {ratioText(item.anomalySignalRatio)}</span>
    <span>정상 여부 미확인 {ratioText(item.unavailableRatio)}</span>
  </>
);
const dayTipLabel = (item: TrendItem) =>
  `${dayText(item.day)} 판정 ${numberText(item.decisionCount)}, 이상 신호 ${ratioText(item.anomalySignalRatio)}, 정상 여부 미확인 ${ratioText(item.unavailableRatio)}`;
const BLUE_BARS = { past: "fill-link/25", current: "fill-link" };
/** 판정 추이 한 줄판 기간: 기본 30일, 휠로 7일까지 줄이고, 불러온 범위보다 넓히면 1.5배씩 더 불러와 90일(API 상한)까지. */
export const TREND_WIDE = { initial: 30, min: 7, max: 90 } as const;
export const widenDays = (days: number) => Math.min(TREND_WIDE.max, Math.round(days * 1.5));

/**
 * 판정 추이(GET /api/operations/decision-trend).
 * - 1x1·2x1: 3일 막대(단색 파랑, 오늘 진하게). 2x1은 그날 비율 한 줄
 * - 한 줄 전체: 기본 30일. 위 = 판정 수 막대, 아래 = 이상 신호 비율 선(자기 눈금 — 막대와 섞지 않아 읽힌다). 막대 위 값은 올렸을 때만,
 *   휠로 기간 줄이기·늘리기(불러온 범위 밖으로 넓히면 더 불러옴, 90일 상한). 표는 화면 낭독용
 * 날짜 조건으로 이상 분석 목록을 여는 주소가 없어 누름 이동은 없다.
 */
const TrendWidget = ({ size }: { size: WidgetSize }) => {
  const wide = size === FULL;
  const [days, setDays] = useState<number>(TREND_WIDE.initial);
  const query = useTrendQuery(true, wide ? days : 3);
  // 넓히기 조회가 실패하면 마지막으로 받은 기간으로 돌아가 그 그래프를 그대로 두고(오류 화면으로 바꾸지 않음), 실패를 한 줄로 알린다.
  // 실패 줄은 다음 넓히기 시도·더 긴 기간 성공·기본 구간으로 돌아갈 때 지운다(같은 기간을 다시 받은 성공으로는 지우지 않는다).
  const [loaded, setLoaded] = useState<number>(TREND_WIDE.initial);
  const [widenError, setWidenError] = useState<unknown>(null);
  const [wheelRetry, setWheelRetry] = useState(false);
  const lastGood = useRef<TrendView | undefined>(undefined);
  if (wide && query.isSuccess && !query.isPlaceholderData && query.data) lastGood.current = query.data;
  useEffect(() => {
    if (!wide || !query.isSuccess || query.isPlaceholderData || days === loaded) return;
    setLoaded(days);
    setWidenError(null);
  }, [wide, days, loaded, query.isSuccess, query.isPlaceholderData]);
  useEffect(() => {
    if (!wide || !query.isError || days === loaded) return;
    setWidenError(query.error);
    setWheelRetry(false);
    setDays(loaded);
  }, [wide, days, loaded, query.isError, query.error]);
  // 넓히기 실패 동안에도 직전 그래프를 그린다(QueryState가 오류 화면으로 바꾸지 않게 — 그래프가 내려갔다 다시 자라지 않는다).
  const fallback = wide && days !== loaded && query.isError ? lastGood.current : undefined;
  const shown = fallback ? { ...query, data: fallback, isError: false } : query;
  return (
    <QueryState query={shown} what="판정 추이">
      {(trend) => {
        const last = trend.items.at(-1);
        if (!last) return <TrendTable items={trend.items} />;
        return (
          <Body>
            <div className="flex flex-wrap items-baseline justify-between gap-x-4 gap-y-1">
              <ValueLine label={`${dayText(last.day)} 판정`} className="justify-start">
                <CountText value={last.decisionCount} format={(value) => numberText(Math.round(value))} />
              </ValueLine>
              <span className="flex flex-wrap items-center gap-x-4 gap-y-1">
                {wide && (
                  <Legend
                    label="판정 추이 범례"
                    items={[
                      { key: "past", label: "판정", swatch: "bg-link/25", shape: "square" },
                      { key: "today", label: dayText(last.day), swatch: "bg-link", shape: "square" },
                      { key: "ratio", label: "이상 신호", swatch: "bg-warning", shape: "line" },
                    ]}
                  />
                )}
                {size !== 1 && (
                  <span className="text-xs text-muted-foreground tabular-nums">
                    이상 신호 <strong className="text-foreground">{ratioText(last.anomalySignalRatio)}</strong> · 정상 여부 미확인{" "}
                    <strong className="text-foreground">{ratioText(last.unavailableRatio)}</strong>
                  </span>
                )}
              </span>
            </div>
            {wide ? (
              <TrendChart
                className="flex-1"
                label={`판정 추이 · ${trend.items.length}일`}
                initial={TREND_WIDE.initial}
                min={TREND_WIDE.min}
                ratioLabel="이상 신호"
                ratioText={(value) => percentText(value)}
                canWiden={days < TREND_WIDE.max}
                onReset={() => setWidenError(null)}
                onPress={() => setWheelRetry(true)}
                onWiden={(source) => {
                  if (days >= TREND_WIDE.max || query.isFetching) return false;
                  // 넓히기가 실패한 뒤에는 휠로 다시 요청하지 않는다(휠은 페이지 스크롤로) — 다시 시도는 `−` 키나 그래프를 다시 누른 뒤의 휠.
                  if (source === "wheel" && widenError !== null && !wheelRetry) return false;
                  setWidenError(null);
                  setWheelRetry(false);
                  setDays(widenDays(days));
                  return true;
                }}
                points={trend.items.map((item) => ({
                  key: item.day, tick: dayText(item.day), value: item.decisionCount, ratio: item.anomalySignalRatio, tip: dayTip(item), tipLabel: dayTipLabel(item),
                }))}
              />
            ) : (
              <Bars
                className="h-auto min-h-16 flex-1"
                fill={BLUE_BARS}
                label={`판정 추이 · ${trend.items.map((item) => `${dayText(item.day)} ${numberText(item.decisionCount)}`).join(", ")}`}
                items={trend.items.map((item) => ({ key: item.day, label: dayText(item.day), value: item.decisionCount, tip: dayTip(item), tipLabel: dayTipLabel(item) }))}
              />
            )}
            {wide && widenError !== null && <p className="text-xs text-destructive-text" role="status">{errorTitle(widenError, "판정 추이")}</p>}
            <div className="sr-only">
              <TrendTable items={trend.items} />
            </div>
          </Body>
        );
      }}
    </QueryState>
  );
};

/**
 * 1x1 비율 타일(이상 신호 · 정상 여부 미확인): 날짜별 비율 막대(3일)가 주인공, 마지막 날 값 한 줄.
 * 막대를 누르면 이상 분석 목록의 판정 결과 분류(이상 신호 → `anomaly`, 정상 여부 미확인 → `undetermined`)로.
 */
const RatioTile = ({ field }: { field: "anomalySignalRatio" | "unavailableRatio" }) => {
  const query = useTrendQuery();
  const navigate = useNavigate();
  const to = paths.analysis + listSearch({ ...defaultListParams, category: field === "anomalySignalRatio" ? "anomaly" : "undetermined" });
  return (
    <QueryState query={query} what="판정 추이">
      {(trend) => {
        const last = trend.items.at(-1);
        if (!last) return <p className="text-sm text-muted-foreground">{DASH}</p>;
        const days = trend.items.filter((item) => item[field] !== null);
        return (
          <Body>
            <ValueLine label={dayText(last.day)}>{ratioText(last[field])}</ValueLine>
            {days.length > 0 && (
              <Bars
                className="h-auto min-h-16 flex-1"
                fill={BLUE_BARS}
                onOpen={() => navigate(to)}
                label={days.map((item) => `${dayText(item.day)} ${ratioText(item[field])}`).join(", ")}
                items={days.map((item) => ({ key: item.day, label: dayText(item.day), value: item[field] as number, tip: dayTip(item), tipLabel: dayTipLabel(item) }))}
              />
            )}
          </Body>
        );
      }}
    </QueryState>
  );
};

/** 규칙 표시 이름: 룰 세트 응답(하드룰 displayName · 소프트룰 name), 없으면 방법 이름표, 그것도 없으면 방법 ID. */
export const ruleNameOf = (methodId: string, rules: RuleSetState | undefined) =>
  rules?.hardRules.find((rule) => rule.id === methodId)?.displayName ?? rules?.softRules.find((rule) => rule.id === methodId)?.name ?? methodLabel(methodId) ?? methodId;
/**
 * 방법 하나의 상태 칸 — 운영 설정 화면(OperationsOverview StatCells)과 같은 판단: 서버 항목이 시계열(`frame: "trend"`)이면 판정 실패 비율만 보는
 * trendMethodBadge, 그 밖은 methodBadge. 시계열 자리 모델인데 서버 항목에 `frame`이 없으면(시계열 집계 전 서버) 항목이 없을 때처럼 `상태 —`(unknown).
 */
const cellOf = (method: MethodStatus | undefined, name: string, report: MethodStatusReport, now: number, trendSlot = false): StatusCell => {
  if (!method || (trendSlot && method.frame !== "trend"))
    return { key: name, tone: "unknown", tipLabel: `${name} 상태 ${DASH}`, tip: <><strong>{name}</strong><span>상태 {DASH}</span></> };
  const trend = method.frame === "trend";
  const badge = (trend ? trendMethodBadge : methodBadge)(method, report.firstRunWaitMs, now);
  const undecidedRatio = method.runs ? ratioTextOf((trend ? method.failed : undecided(method)) / method.runs) : DASH;
  return {
    key: method.methodId,
    tone: badge.tone,
    tipLabel: `${name} ${badge.label}`,
    tip: (
      <>
        <strong>{name}</strong>
        <span>{badge.label}{badge.why ? ` · ${badge.why}` : ""}</span>
        <span>실행 {numberText(method.runs)} · {trend ? "판정 실패" : "미판정"} {undecidedRatio}</span>
        <span>처리 시간 p95 {method.elapsedP95Ms === null ? DASH : msText(method.elapsedP95Ms)}</span>
      </>
    ),
  };
};
const toneNames: [StatusTone, string][] = [["success", "정상"], ["warning", "주의"], ["critical", "점검 필요"], ["secondary", "적용됨 · 첫 실행 대기"], ["unknown", `상태 ${DASH}`]];

/**
 * 룰·모델 작동 상태(12/01 이름 변경, 룰 버전 대신 작동 상태).
 * 값: GET /api/operations/method-status?period=1h(최근 1시간 방법별 실행·미판정·p95 — 운영 설정과 같은 집계·상태 기준)
 *   + GET /api/rule-set(규칙 이름) + 개요의 운영 모델(틀·이름). 규칙 = hard·soft 방법, 모델 = ml 방법.
 * 그림: 상태별 비율 막대 + 방법마다 한 칸(색 = 상태). 범례 = 상태 이름 + 칸 수, 누르면 그 상태만 걸러 본다.
 * 칸에 올리면 이름·상태·실행·미판정·p95, 누르면(관리자) 탐지 설정 › 운영 설정.
 */
const ActiveWidget = ({ size }: { size: WidgetSize }) => {
  const overview = useOperationsQuery();
  const query = useMethodStatusQuery();
  const rules = useRuleNamesQuery();
  const { user } = useAuthSession();
  const navigate = useNavigate();
  const [only, setOnly] = useState<StatusTone | null>(null);
  const admin = user?.userType === "admin";
  return (
    <QueryState query={query} what="작동 상태">
      {(report) => {
        const now = Date.now();
        const ruleMethods = report.methods.filter((method) => method.category !== "ml");
        const ruleCells = ruleMethods.map((method) => cellOf(method, ruleNameOf(method.methodId, rules.data), report, now));
        const models = overview.data?.operationalState?.models ?? overview.data?.activeConfiguration?.models ?? [];
        const modelCells = models.map((model) =>
          cellOf(
            report.methods.find((method) => method.methodId === `ml:${model.modelKey}`),
            `${model.frame ? frameLabels[model.frame as keyof typeof frameLabels] ?? model.frame : ML_TERM} · ${model.methodName ?? model.modelKey}`,
            report,
            now,
            model.frame === "trend",
          ),
        );
        const cells = [...ruleCells, ...modelCells];
        // 걸러 보던 상태의 칸이 없어지면(예: 첫 실행 대기가 끝남) 걸러 보기를 푼다 — 모든 칸이 흐리게 남지 않게.
        const shownOnly = only && cells.some((cell) => cell.tone === only) ? only : null;
        const p95 = ruleMethods.reduce<number | null>((value, method) => (method.elapsedP95Ms === null ? value : Math.max(value ?? 0, method.elapsedP95Ms)), null);
        const open = admin ? () => navigate(paths.detectionOperations) : undefined;
        return (
          <Body>
            <div className="flex flex-wrap items-baseline justify-between gap-x-3 gap-y-0.5 text-xs text-muted-foreground tabular-nums">
              <span>
                켜진 규칙 <strong className="text-sm text-foreground">{numberText(ruleMethods.length)}개</strong>
              </span>
              {size !== 1 && (
                <span>
                  처리 시간 p95 <strong className="text-foreground">{p95 === null ? DASH : msText(p95)}</strong>
                </span>
              )}
            </div>
            <StatusShare cells={cells} />
            <div className={cn("grid gap-2", size !== 1 && "grid-cols-[auto_minmax(0,1fr)] items-center gap-x-3")}>
              {size !== 1 && <span className="text-xs text-muted-foreground">규칙</span>}
              <StatusCells cells={ruleCells} label="규칙 작동 상태" only={shownOnly} onOpen={open} />
              {modelCells.length > 0 && (
                <>
                  {size !== 1 && <span className="text-xs text-muted-foreground">{ML_TERM}</span>}
                  <StatusCells cells={modelCells} label={`${ML_TERM} 작동 상태`} only={shownOnly} onOpen={open} />
                </>
              )}
            </div>
            <Legend
              label="작동 상태 범례 · 누르면 걸러 보기"
              active={shownOnly}
              // 칸이 0개인 상태는 눌러도 걸러 보기 값을 두지 않는다.
              onToggle={(key) => setOnly(shownOnly === key || !cells.some((cell) => cell.tone === key) ? null : (key as StatusTone))}
              items={toneNames
                .filter(([tone]) => (tone !== "secondary" && tone !== "unknown") || cells.some((cell) => cell.tone === tone))
                .map(([tone, name]) => ({
                  key: tone,
                  swatch: toneFill[tone],
                  shape: "square" as const,
                  label: (
                    <>
                      {name} <strong className="text-foreground tabular-nums">{cells.filter((cell) => cell.tone === tone).length}</strong>
                    </>
                  ),
                }))}
            />
          </Body>
        );
      }}
    </QueryState>
  );
};

/**
 * 큐 적체: 대기 건수 한 줄 + 두 대기 시간(가장 오래된 대기 · 큐 → Detector p95)을 같은 눈금의 가로 막대(노랑, 큐 색)로 견준다. 올리면 값.
 * 누르면 수집 탭(입력·적재 상태 — 대기 목록 화면은 없다).
 */
const QueueWidget = ({ collectHref }: { collectHref: string }) => {
  const query = useOperationsQuery();
  const navigate = useNavigate();
  return (
    <QueryState query={query} what="운영 관측">
      {(data) => {
        const queue = data.stages.observationQueue;
        const rows: [string, number | undefined, string][] = [
          ["가장 오래된 대기", queue?.oldestWaitMs, DASH],
          ["큐 → Detector p95", data.queueWaitP95Ms, UNMEASURED],
        ];
        const max = Math.max(1, ...rows.map(([, value]) => value ?? 0));
        return (
          <Body>
            <ValueLine label="판정 큐 대기">{queue?.pendingCount === undefined ? DASH : <CountText value={queue.pendingCount} format={(value) => `${numberText(Math.round(value))}건`} />}</ValueLine>
            <div className="grid gap-2.5">
              {rows.map(([label, value, missing]) => (
                <Tip
                  key={label}
                  tip={<span>{label} · {value === undefined ? missing : durationText(value)}</span>}
                  label={`${label} ${value === undefined ? missing : durationText(value)}`}
                  onClick={() => navigate(collectHref)}
                  className="grid gap-1"
                >
                  <span className="flex justify-between gap-2 text-xs" aria-hidden="true">
                    <span className="truncate text-muted-foreground">{label}</span>
                    <span className="shrink-0 font-medium tabular-nums">{value === undefined ? missing : durationText(value)}</span>
                  </span>
                  <svg viewBox="0 0 100 4" preserveAspectRatio="none" className="h-2 w-full overflow-hidden rounded-full bg-muted" aria-hidden="true">
                    {value !== undefined && <GrowRect ratio={value / max} />}
                  </svg>
                </Tip>
              ))}
            </div>
          </Body>
        );
      }}
    </QueryState>
  );
};
const GrowRect = ({ ratio }: { ratio: number }) => {
  const reduce = Boolean(useReducedMotion());
  return (
    <motion.rect
      y={0}
      height={4}
      className="fill-warning"
      initial={reduce ? false : { width: 0 }}
      animate={{ width: Math.max(2, ratio * 100) }}
      transition={{ duration: 0.9, ease: [0.2, 0, 0, 1] }}
    />
  );
};

/** 데이터 출처 선택 상태: 조회 중 / 실패 / 없음("") / 원천 ID. */
export type SourceState = { status: "loading" } | { status: "error"; title: string; retry: () => void } | { status: "ready"; id: string };
const sourceIdOf = (source: SourceState) => (source.status === "ready" ? source.id : "");

/**
 * 수집 요약: 시간별 트랜잭션 양(hourly, 24시간) 그래프(초록)가 주인공. 올리면 그 시간·건수, 휠로 구간 확대·축소, 끌어서 구간 선택하면 그 구간 합계.
 * 위 한 줄: 입력 모드 배지 · PROCESS 누적(작게) · 수집 탭.
 */
/**
 * 구간 합계의 끝 표기: 마지막 칸 시작 + 1시간(그 칸까지 더하므로). 선택의 첫 칸과 같은 날이면 시:분, 날이 다르면 월/일 시:분.
 * 예: 11/30 22:00 칸 ~ 12/01 00:00 칸 → "11/30 22:00 ~ 12/01 01:00", 24칸 전체 → "11/30 02:00 ~ 12/01 02:00".
 */
export const rangeUntilText = (firstStart: string, lastStart: string) => {
  const end = new Date(Date.parse(lastStart) + 3_600_000);
  const first = new Date(firstStart);
  const sameDay = first.getFullYear() === end.getFullYear() && first.getMonth() === end.getMonth() && first.getDate() === end.getDate();
  const text = stampText(end.toISOString());
  return sameDay ? text.slice(6) : text;
};
const CollectWidget = ({ size, source, collectHref, editing }: { size: WidgetSize; source: SourceState; collectHref: string; editing: boolean }) => {
  const query = useCollectionQuery(sourceIdOf(source));
  if (source.status === "loading") return <LoadingState />;
  if (source.status === "error") return <ErrorState title={source.title} onRetry={source.retry} />;
  if (!source.id) return <EmptyState>저장된 데이터 출처가 없습니다.</EmptyState>;
  return (
    <QueryState query={query} what="수집 현황">
      {(data) => {
        const process = data.layers.find((layer) => layer.layer === "P");
        const max = data.hourly.reduce((value, item) => Math.max(value, item.count), 0);
        const tile = size === 1;
        return (
          <Body className="justify-start">
            <div className="flex min-w-0 flex-wrap items-center justify-between gap-x-3 gap-y-1 text-xs">
              <span className="flex min-w-0 items-center gap-2">
                {data.input ? (
                  <Badge variant={data.input.mode === "api" ? "info" : data.input.mode === "csv" ? "warning" : "secondary"}>{inputModeLabel[data.input.mode]}</Badge>
                ) : (
                  <span>입력 모드 · {DASH} 확인 불가</span>
                )}
                {!tile && (
                  <span className="truncate text-muted-foreground tabular-nums">
                    PROCESS 누적 <strong className="text-foreground">{process?.storedCount == null ? DASH : numberText(process.storedCount)}</strong>
                  </span>
                )}
              </span>
              {!tile && (
                <Link to={collectHref} className="text-link underline-offset-4 hover:underline">
                  수집 탭
                </Link>
              )}
            </div>
            {data.hourly.length > 1 ? (
              <SeriesChart
                className="flex-1"
                stroke="stroke-success"
                fill="fill-success/10"
                dot="fill-success"
                unit="건"
                label={`시간별 트랜잭션 양 · 최근 24시간 · 최대 ${numberText(max)}건 · 현재 시간 ${numberText(data.hourly.at(-1)?.count ?? 0)}건`}
                selectable={!editing}
                sumLabel={(from, to, sum) => (
                  <span>
                    {from.title} ~ {rangeUntilText(from.key, to.key)} · <strong className="tabular-nums">{numberText(sum)}건</strong>
                  </span>
                )}
                points={data.hourly.map((item) => ({ key: item.hourStart, tick: hourLabel(item.hourStart), title: stampText(item.hourStart), value: item.count }))}
              />
            ) : (
              <p className="text-xs text-muted-foreground">PROCESS 누적 {process?.storedCount == null ? DASH : numberText(process.storedCount)}</p>
            )}
          </Body>
        );
      }}
    </QueryState>
  );
};

/**
 * 저장공간: 고리 게이지(데이터 마운트 초록 · CPU 파랑 · 메모리 노랑 — B안 색, 메모리는 보라 대신 노랑)가 주인공, 카드 가운데.
 * 2x1 = 셋, 1x1 = 데이터 마운트 하나(크게). 올리면 데이터 마운트 = 사용·여유·전체·측정 시각, CPU·메모리 = 백분율·최근 관측.
 */
const ResourceRings = ({ diskRing }: { diskRing: ReactNode }) => {
  const query = useOperationsQuery();
  const percent = (value: number | undefined) => (value === undefined ? null : value / 100);
  const overviewMissing = query.data === undefined;
  const resource = (label: string, value: number | undefined, stroke: string) => {
    const ratio = percent(value);
    const observed = query.data ? stampText(query.data.observedAt, true) : DASH;
    return (
      <Ring
        label={label}
        ratio={ratio}
        stroke={stroke}
        center={ratio === null ? DASH : percentText(ratio)}
        caption={ratio === null ? UNMEASURED : undefined}
        tip={<><strong>{label} {ratio === null ? UNMEASURED : percentText(ratio)}</strong><span>최근 관측 {observed}</span></>}
      />
    );
  };
  return (
    <>
      <div className="grid w-full max-w-sm grid-cols-3 gap-4">
        {diskRing}
        {overviewMissing && query.isPending ? (
          <div className="col-span-2">
            <LoadingState />
          </div>
        ) : (
          <>
            {resource("CPU", query.data?.cpuPercent, "stroke-link")}
            {resource("메모리", query.data?.memoryPercent, "stroke-warning")}
          </>
        )}
      </div>
      {/* 개요 조회 실패: 고리 아래 한 줄(재시도는 위 상태 줄의 새로고침) — 카드 높이를 넘지 않게. */}
      {overviewMissing && !query.isPending && <p className="text-center text-xs text-destructive-text">{errorTitle(query.error, "운영 관측")}</p>}
      {!overviewMissing && query.isError && <p className="text-sm text-destructive-text">{errorTitle(query.error, "운영 관측")} · 이전 관측값 표시</p>}
    </>
  );
};

const StorageWidget = ({ size }: { size: WidgetSize }) => {
  const query = useStorageQuery();
  return (
    <QueryState query={query} what="저장공간">
      {(data) => {
        const disk = data.disk;
        const used = diskUsedRatio(disk);
        const bytes = (value: number | null | undefined) => (value == null ? DASH : bytesText(value));
        const diskRing = (
          <Ring
            label="데이터 마운트"
            ratio={used}
            stroke="stroke-success"
            size={size === 1 ? "lg" : "md"}
            center={used === null ? DASH : percentText(used)}
            caption={used === null ? UNMEASURED : undefined}
            tip={
              <>
                <strong>데이터 마운트 {used === null ? UNMEASURED : `${percentText(used)} 사용`}</strong>
                <span>사용 {bytes(disk?.usedBytes)} · 여유 {bytes(disk?.availableBytes)}</span>
                <span>전체 {bytes(disk?.capacityBytes)}</span>
                <span>측정 {stampText(disk?.measuredAt ?? data.measuredAt, true)}</span>
              </>
            }
          />
        );
        return (
          <Body className="items-center">
            {size === 1 ? diskRing : <ResourceRings diskRing={diskRing} />}
            <p className={cn("text-center text-xs text-muted-foreground tabular-nums", size === 1 && "truncate")}>
              PostgreSQL {data.databaseBytes === null ? UNMEASURED : bytesText(data.databaseBytes)}
              {disk?.availableBytes != null && size !== 1 ? ` · 여유 ${bytesText(disk.availableBytes)}` : ""}
            </p>
          </Body>
        );
      }}
    </QueryState>
  );
};

/** 위젯 본문(크기별 내용). 배치에 있는 위젯만 렌더되므로 조회도 배치된 위젯만 한다. */
export const WidgetBody = ({ id, size, source, collectHref, editing = false }: { id: WidgetId; size: WidgetSize; source: SourceState; collectHref: string; editing?: boolean }) => {
  switch (id) {
    case "flow":
      return <FlowWidget size={size} collectHref={collectHref} />;
    case "recent":
      return <RecentWidget />;
    case "trend":
      return <TrendWidget size={size} />;
    case "active":
      return <ActiveWidget size={size} />;
    case "queue":
      return <QueueWidget collectHref={collectHref} />;
    case "collect":
      return <CollectWidget size={size} source={source} collectHref={collectHref} editing={editing} />;
    case "storage":
      return <StorageWidget size={size} />;
    case "anomaly":
      return <RatioTile field="anomalySignalRatio" />;
    case "unavailable":
      return <RatioTile field="unavailableRatio" />;
  }
};
