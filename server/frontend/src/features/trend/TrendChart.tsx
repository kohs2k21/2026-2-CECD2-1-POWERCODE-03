import { CartesianGrid, ComposedChart, Line, ReferenceArea, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { numberText } from "@/features/operations/format";
import type { TrendPoint, TrendTick } from "./trendApi";
import { ratioPercent, tickTone, trendText, type TickTone } from "./trendLabels";

/**
 * 시계열 구간 상세의 분 단위 그래프(사용자 11/30 안A — 값 묶음별 작은 그래프 3개 세로). 운영 현황 시간별 막대와 같은 recharts·축/격자 토큰, 새 색 토큰 없음.
 * 점 = 서버 series(앞 칸 = 구간 전 첫 tick 창, 그 뒤 tick마다 창 마지막 칸 lastBin — trend-decision.md 7절). x = 칸 끝(= tick 시각).
 * 띠: 이상으로 본 분(붉은 연한 띠), 판정하지 못한 분(회색 띠), 구간 전(옅은 바탕).
 */
type ChartPoint = { at: number; before: boolean; tone: TickTone | null; arrivals: number | null; completions: number | null; median: number | null; p95: number | null; failureRatio: number | null };
const MINUTE = 60_000;
export const chartPoints = (series: TrendPoint[], ticks: TrendTick[]): ChartPoint[] => {
  const byTick = new Map(ticks.map((tick) => [Date.parse(tick.tickAt), tick]));
  return series.map((point) => {
    const at = point.tickAt ? Date.parse(point.tickAt) : Date.parse(point.binStart) + MINUTE;
    const tick = point.tickAt ? byTick.get(at) : undefined;
    return { at, before: point.before, tone: tick ? tickTone(tick) : null, arrivals: point.arrivals, completions: point.completions,
      median: point.elapsedMedianMs, p95: point.elapsedP95Ms, failureRatio: point.failureRatio };
  });
};

const two = (n: number) => String(n).padStart(2, "0");
const clock = (ms: number) => { const d = new Date(ms); return `${two(d.getHours())}:${two(d.getMinutes())}`; };
const axisTick = { fill: "var(--chart-axis)", fontSize: "var(--chart-axis-font-size)" };

type Metric = "counts" | "elapsed" | "failure";
const METRICS: { id: Metric; label: string }[] = [
  { id: "counts", label: trendText.chartCounts },
  { id: "elapsed", label: trendText.chartElapsed },
  { id: "failure", label: trendText.chartFailure },
];
const LINES: Record<Metric, { key: keyof ChartPoint; name: string; stroke: string; dash?: string }[]> = {
  counts: [
    { key: "arrivals", name: trendText.seriesArrivals, stroke: "var(--link)" },
    { key: "completions", name: trendText.seriesCompletions, stroke: "var(--body)", dash: "4 3" },
  ],
  elapsed: [
    { key: "median", name: trendText.seriesMedian, stroke: "var(--link)" },
    { key: "p95", name: trendText.seriesP95, stroke: "var(--warning-text)" },
  ],
  failure: [{ key: "failureRatio", name: trendText.seriesFailure, stroke: "var(--error-text)" }],
};
const valueText = (metric: Metric, value: number) => (metric === "failure" ? ratioPercent(value) : metric === "elapsed" ? `${numberText(Math.round(value))} ms` : `${numberText(value)}건`);

const PointTooltip = ({ active, payload, metric }: { active?: boolean; payload?: { payload: ChartPoint }[]; metric: Metric }) => {
  const item = active ? payload?.[0]?.payload : undefined;
  if (!item) return null;
  const tone = item.before ? trendText.legendBefore : item.tone ? trendText.tickResult[item.tone] : "";
  return (
    <div className="grid gap-0.5 rounded-md border bg-popover px-2 py-1 text-xs text-popover-foreground shadow-toast">
      <span className="font-medium">{clock(item.at)}{tone ? ` · ${tone}` : ""}</span>
      {LINES[metric].map((line) => {
        const value = item[line.key];
        return <span key={line.key}>{line.name} {typeof value === "number" ? valueText(metric, value) : "—"}</span>;
      })}
    </div>
  );
};

const MetricChart = ({ points, metric }: { points: ChartPoint[]; metric: Metric }) => {
  const bands = points.filter((p) => p.tone === "anomalous" || p.tone === "notReady" || p.tone === "failed");
  const firstEpisode = points.find((p) => !p.before)?.at;
  const label = METRICS.find((m) => m.id === metric)!.label;
  return (
    <div className="grid gap-1" data-trend-chart={metric}>
      <div className="flex flex-wrap items-center gap-3 text-xs text-muted-foreground">
        <span className="font-medium text-foreground">{label}</span>
        {LINES[metric].map((line) => (
          <span key={line.key} className="flex items-center gap-1">
            <svg aria-hidden="true" width="14" height="6"><line x1="0" y1="3" x2="14" y2="3" stroke={line.stroke} strokeWidth="2" strokeDasharray={line.dash} /></svg>
            {line.name}
          </span>
        ))}
      </div>
      <div className="h-32" role="img" aria-label={`${label} 분 단위 그래프`}>
        <ResponsiveContainer width="100%" height="100%" initialDimension={{ width: 1, height: 1 }}>
          <ComposedChart data={points} margin={{ top: 4, right: 8, bottom: 0, left: 0 }}>
            <CartesianGrid vertical={false} stroke="var(--chart-grid)" />
            {firstEpisode !== undefined && points[0]?.before && (
              <ReferenceArea x1={points[0].at - MINUTE} x2={firstEpisode - MINUTE} fill="var(--canvas-soft-2)" fillOpacity={1} ifOverflow="hidden" />
            )}
            {bands.map((p) => (
              <ReferenceArea key={p.at} x1={p.at - MINUTE} x2={p.at} fill={p.tone === "anomalous" ? "var(--error-soft)" : "var(--hairline)"} fillOpacity={p.tone === "anomalous" ? 0.9 : 1} ifOverflow="hidden" />
            ))}
            <XAxis dataKey="at" type="number" domain={["dataMin", "dataMax"]} scale="time" tickFormatter={clock} tickLine={false} axisLine={{ stroke: "var(--chart-grid)" }} tick={axisTick} minTickGap={24} />
            <YAxis width={44} tickLine={false} axisLine={false} tick={axisTick} tickFormatter={(value: number) => (metric === "failure" ? ratioPercent(value) : numberText(value))} />
            <Tooltip content={<PointTooltip metric={metric} />} isAnimationActive={false} />
            {LINES[metric].map((line) => (
              <Line key={line.key} dataKey={line.key} name={line.name} type="linear" stroke={line.stroke} strokeWidth={1.5} strokeDasharray={line.dash} dot={false} isAnimationActive={false} connectNulls={false} />
            ))}
          </ComposedChart>
        </ResponsiveContainer>
      </div>
    </div>
  );
};

const Legend = () => (
  <div className="flex flex-wrap items-center gap-3 text-xs text-muted-foreground" data-trend-legend>
    <span className="flex items-center gap-1.5"><span aria-hidden="true" className="inline-block h-2.5 w-3 rounded-sm bg-destructive-soft" />{trendText.legendAnomalous}</span>
    <span className="flex items-center gap-1.5"><span aria-hidden="true" className="inline-block h-2.5 w-3 rounded-sm bg-border" />{trendText.legendNotReady}</span>
    <span className="flex items-center gap-1.5"><span aria-hidden="true" className="inline-block h-2.5 w-3 rounded-sm bg-secondary" />{trendText.legendBefore}</span>
  </div>
);

export const TrendChart = ({ series, ticks }: { series: TrendPoint[]; ticks: TrendTick[] }) => {
  const points = chartPoints(series, ticks);
  return (
    <div className="grid gap-3">
      <Legend />
      {METRICS.map((item) => <MetricChart key={item.id} points={points} metric={item.id} />)}
    </div>
  );
};
