/**
 * 운영 현황 개요 위젯 시각 부품(사용자 11/30 B안 · 12/01 피드백). 그리는 값은 모두 개요·관련 API 응답에서 온 값만 받는다(값이 없으면 기존 `—`/`측정 불가`).
 * - 그래프·그림이 주인공, 현재 값은 작은 한 줄(ValueLine). 색으로 뜻을 전하는 그림은 범례(Legend)를 단다.
 * - 마우스 올림·키보드 초점으로 값 읽기(Tip · 그래프 툴팁), 시간·날짜 그래프는 휠 확대·축소(useZoomWindow, ui.md "그래프 조작").
 * - 위치·크기는 SVG 속성(백분율·viewBox 단위)과 클래스로만 그린다(인라인 style 없음). Motion으로 움직이는 SVG 위치는 attrX·attrY로 준다
 *   (motion.rect의 x·y는 transform 인라인 style이 되므로 쓰지 않는다). 움직임은 Motion(동작 줄이기면 처음부터 최종 모습).
 */
import { useEffect, useId, useRef, useState, type KeyboardEvent, type PointerEvent, type ReactNode, type RefObject } from "react";
import { motion, useReducedMotion } from "motion/react";
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";
import { cn } from "@/lib/utils";

const easeOut = (t: number) => 1 - (1 - t) ** 3;
const DRAW = { duration: 0.9, ease: [0.2, 0, 0, 1] as [number, number, number, number] };

/** 숫자 올라가기: 처음 그릴 때 0에서, 값이 바뀌면 이전 값에서 새 값까지(ms 동안). 동작 줄이기면 바로 최종 값. */
export const useCountUp = (value: number, ms = 800) => {
  const reduce = Boolean(useReducedMotion());
  const [shown, setShown] = useState(reduce ? value : 0);
  const from = useRef(reduce ? value : 0);
  useEffect(() => {
    if (reduce || typeof requestAnimationFrame !== "function") {
      from.current = value;
      setShown(value);
      return;
    }
    const start = performance.now();
    const origin = from.current;
    let frame = 0;
    const tick = (now: number) => {
      const t = Math.min(1, (now - start) / ms);
      setShown(origin + (value - origin) * easeOut(t));
      if (t < 1) frame = requestAnimationFrame(tick);
      else from.current = value;
    };
    frame = requestAnimationFrame(tick);
    return () => {
      cancelAnimationFrame(frame);
      from.current = value;
    };
  }, [value, ms, reduce]);
  return shown;
};

/** 올라가며 보이는 숫자(화면 낭독은 최종 값). */
export const CountText = ({ value, format }: { value: number; format: (value: number) => string }) => {
  const shown = useCountUp(value);
  return (
    <>
      <span className="sr-only">{format(value)}</span>
      <span aria-hidden="true">{format(shown)}</span>
    </>
  );
};

/** 현재 값 한 줄(작게): 왼쪽 이름(기존 문구), 오른쪽 값. */
export const ValueLine = ({ label, children, className }: { label: ReactNode; children: ReactNode; className?: string }) => (
  <p className={cn("flex min-w-0 items-baseline justify-between gap-3 text-xs", className)}>
    <span className="truncate text-muted-foreground">{label}</span>
    <span className="shrink-0 text-sm font-semibold tabular-nums">{children}</span>
  </p>
);

/** 범례 한 줄: 색 = 뜻(기존 화면 문구). onToggle이 있으면 항목이 누름 단추(걸러 보기, aria-pressed). */
export type LegendItem = { key: string; label: ReactNode; swatch: string; shape?: "dot" | "square" | "line" | "ring" };
export const Legend = ({ items, label, active, onToggle, className }: { items: LegendItem[]; label: string; active?: string | null; onToggle?: (key: string) => void; className?: string }) => (
  <ul aria-label={label} className={cn("flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-muted-foreground", className)}>
    {items.map((item) => {
      const mark = (
        <span
          aria-hidden="true"
          className={cn(
            "inline-block shrink-0",
            item.shape === "line" ? "h-0.5 w-3 rounded-full" : item.shape === "square" ? "size-2.5 rounded-xs" : item.shape === "ring" ? "size-2.5 rounded-full border-2 bg-card" : "size-2 rounded-full",
            item.swatch,
          )}
        />
      );
      return (
        <li key={item.key}>
          {onToggle ? (
            <button
              type="button"
              aria-pressed={active === item.key}
              onClick={() => onToggle(item.key)}
              className={cn(
                "flex items-center gap-1.5 rounded-sm px-1 py-0.5 outline-none hover:bg-muted focus-visible:ring-2 focus-visible:ring-ring/50",
                active === item.key && "bg-muted text-foreground",
                active && active !== item.key && "opacity-50",
              )}
            >
              {mark}
              {item.label}
            </button>
          ) : (
            <span className="flex items-center gap-1.5">
              {mark}
              {item.label}
            </span>
          )}
        </li>
      );
    })}
  </ul>
);

/** 마우스 올림·키보드 초점에서 값이 뜨는 칸(기존 Tooltip 부품). 누를 곳이 있으면 onClick(Enter·Space 포함). */
export const Tip = ({ tip, children, className, label, onClick }: { tip: ReactNode; children: ReactNode; className?: string; label: string; onClick?: () => void }) => (
  <Tooltip>
    <TooltipTrigger asChild>
      <div
        role={onClick ? "button" : "img"}
        tabIndex={0}
        aria-label={label}
        onClick={onClick}
        onKeyDown={onClick ? (event) => (event.key === "Enter" || event.key === " ") && (event.preventDefault(), onClick()) : undefined}
        className={cn("rounded-sm outline-none focus-visible:ring-2 focus-visible:ring-ring/50", onClick && "cursor-pointer", className)}
      >
        {children}
      </div>
    </TooltipTrigger>
    <TooltipContent className="grid gap-0.5 text-left">{tip}</TooltipContent>
  </Tooltip>
);

/** 고리 게이지: ratio 0~1, 가운데 백분율. ratio가 null이면 바탕 고리 + `—`. stroke = 고리 색 클래스(stroke-*). 올리면 tip. */
export const Ring = ({ ratio, label, center, caption, tip, stroke, size = "md" }: {
  ratio: number | null; label: string; center: string; caption?: string; tip: ReactNode; stroke: string; size?: "md" | "lg";
}) => {
  const reduce = Boolean(useReducedMotion());
  const box = 64;
  const width = 7;
  const r = (box - width) / 2;
  return (
    <Tip tip={tip} label={`${label} ${center}`} className="grid justify-items-center gap-1">
      <div className={cn("relative", size === "lg" ? "size-24" : "size-16")}>
        <svg viewBox={`0 0 ${box} ${box}`} className="size-full -rotate-90" aria-hidden="true">
          <circle cx={box / 2} cy={box / 2} r={r} fill="none" strokeWidth={width} className="stroke-border" />
          {ratio !== null && (
            <motion.circle
              cx={box / 2}
              cy={box / 2}
              r={r}
              fill="none"
              strokeWidth={width}
              strokeLinecap="round"
              className={stroke}
              initial={reduce ? false : { pathLength: 0 }}
              animate={{ pathLength: Math.max(0.001, Math.min(1, ratio)) }}
              transition={DRAW}
            />
          )}
        </svg>
        <span className={cn("absolute inset-0 grid place-items-center font-semibold tabular-nums", size === "lg" ? "text-sm" : "text-xs")} aria-hidden="true">
          {center}
        </span>
      </div>
      <span className="text-xs text-muted-foreground" aria-hidden="true">
        {label}
        {caption ? ` · ${caption}` : ""}
      </span>
    </Tip>
  );
};

export type BarItem = { key: string; label: string; value: number; tip: ReactNode; tipLabel: string };
/**
 * 작은 막대(날짜별 값, 2x1·1x1): 단색, 과거 옅게·마지막(오늘) 진하게(fill = fill-* 색). 아래에서 자라며 나타남. 막대마다 올림·초점 툴팁, onOpen이면 누름 이동.
 */
export const Bars = ({ items, label, className, fill, onOpen }: { items: BarItem[]; label: string; className?: string; fill: { past: string; current: string }; onOpen?: () => void }) => {
  const reduce = Boolean(useReducedMotion());
  const max = Math.max(...items.map((item) => item.value), 1e-9);
  return (
    <div className={cn("grid h-20 min-h-0 auto-cols-fr grid-flow-col items-end gap-2", className)} role="group" aria-label={label}>
      {items.map((item, index) => {
        const current = index === items.length - 1;
        return (
          <Tip key={item.key} tip={item.tip} label={item.tipLabel} onClick={onOpen} className="grid h-full min-w-0 grid-rows-[minmax(0,1fr)_auto] items-end gap-1">
            {/* 막대 높이는 SVG 속성(y·height, viewBox 단위)으로 — 인라인 style 없음. Motion에는 attrY로 줘야 y 속성으로 나간다(y는 transform이 됨). */}
            <div className="relative h-full min-h-0">
            <svg viewBox="0 0 10 100" preserveAspectRatio="none" className="absolute inset-0 size-full overflow-visible" aria-hidden="true">
              <motion.rect
                x={0}
                width={10}
                className={cn("transition-opacity hover:opacity-80", current ? fill.current : fill.past)}
                initial={reduce ? false : { attrY: 100, height: 0 }}
                animate={{ attrY: 100 - Math.max(3, (item.value / max) * 100), height: Math.max(3, (item.value / max) * 100) }}
                transition={{ ...DRAW, delay: reduce ? 0 : index * 0.05 }}
              />
            </svg>
            </div>
            <span className={cn("truncate text-center text-xs tabular-nums", current ? "font-semibold" : "text-muted-foreground")} aria-hidden="true">
              {item.label}
            </span>
          </Tip>
        );
      })}
    </div>
  );
};

/**
 * 보이는 구간(휠 확대·축소): n개 점 중 [from, to). ui.md "그래프 조작" 규칙 —
 * 휠 = 포인터 위치 기준 0.7배 확대·1/0.7배 축소, Shift+휠·가로 휠 = 구간 1/4씩 좌우 이동, 더 넓히거나 좁힐 수 없으면 휠을 막지 않아 페이지가 스크롤,
 * 두 번 누르거나 0 = 기본 구간, 키보드 ←→ 시점·+/− 확대·축소.
 * 기본 구간은 끝(최근)에 맞춘다. 자료가 앞(과거)으로 늘면 같은 구간이 유지되게 위치를 옮기고, 더 불러오기(onWiden)를 기다리던 넓히기는 도착 뒤 적용한다.
 */
export const ZOOM_IN = 0.7;
export const zoomSpan = (span: number, factor: number, min: number, n: number) => Math.max(Math.min(min, n), Math.min(n, Math.round(span * factor)));
/** 기본 구간: 끝(최근)에서 initial개. */
export const startView = (count: number, initial: number) => [Math.max(0, count - Math.min(initial, count)), count] as [number, number];
/**
 * 자료 길이가 before → n으로 바뀐 뒤의 구간:
 * - 넓히기를 기다리던 중(waiting = 원한 폭)이면 끝에 맞춘 그 폭
 * - 일부 구간을 보던 중이고 자료가 앞(과거)으로 늘었으면 같은 날짜 구간을 유지(위치만 옮김)
 * - 전체를 보던 중이거나(예: 2x1 3일 → 한 줄 30일로 크기를 바꿔 30일이 도착) 자료가 줄었으면 기본 구간
 */
export const nextView = (view: [number, number], before: number, n: number, initial: number, waiting: number | null): [number, number] => {
  if (waiting !== null) {
    const span = Math.min(n, waiting);
    return [n - span, n];
  }
  const [a, b] = view;
  const whole = a <= 0 && b >= before;
  return n > before && !whole && b <= before ? [a + n - before, b + n - before] : startView(n, initial);
};
/** 넓히기를 일으킨 조작: 휠(초점이 있는 그래프 위) 또는 키(`−`). 넓히기 실패 뒤 휠 다시 시도를 막는 데 쓴다. */
export type WidenSource = "wheel" | "key";
export const useZoomWindow = (n: number, { min, initial = n, onWiden }: { min: number; initial?: number; onWiden?: (source: WidenSource) => boolean }) => {
  const start = (count: number) => startView(count, initial);
  const [view, setView] = useState<[number, number]>(() => start(n));
  const seen = useRef(n);
  const waiting = useRef<number | null>(null);
  useEffect(() => {
    const before = seen.current;
    seen.current = n;
    if (before === n) return;
    const wanted = waiting.current;
    waiting.current = null;
    setView((view) => nextView(view, before, n, initial, wanted));
    // initial은 그래프마다 고정이라 의존성에서 뺀다.
  }, [n]); // eslint-disable-line react-hooks/exhaustive-deps
  const [a, b] = [Math.min(view[0], Math.max(0, n - 1)), Math.min(view[1], n)];
  /** wide = 불러온 범위 밖으로 넓혀도 되는가(그래프에 초점이 있을 때·키보드만, ui.md "그래프 조작"). */
  const zoom = (factor: number, anchor: number, wide = true, source: WidenSource = "key") => {
    const span = b - a;
    const next = zoomSpan(span, factor, min, n);
    if (next === span) {
      if (wide && factor > 1 && span === n && onWiden?.(source)) {
        waiting.current = Math.round(span / ZOOM_IN);
        return true;
      }
      return false;
    }
    const ratio = span > 1 ? (anchor - a) / (span - 1) : 1;
    const from = Math.max(0, Math.min(n - next, Math.round(anchor - ratio * (next - 1))));
    setView([from, from + next]);
    return true;
  };
  const pan = (direction: number) => {
    const span = b - a;
    const from = Math.max(0, Math.min(n - span, a + direction * Math.max(1, Math.round(span / 4))));
    if (from === a) return false;
    setView([from, from + span]);
    return true;
  };
  const reset = () => setView(start(n));
  return { from: a, to: b, zoom, pan, reset };
};

/** 휠·키보드 조작 연결(차트 상자 하나). 네이티브 wheel(passive:false)로 받아 쓴 경우에만 페이지 스크롤을 막는다. */
const useChartControls = (box: RefObject<HTMLDivElement | null>, control: ReturnType<typeof useZoomWindow>, indexAt: (clientX: number) => number | null) => {
  const handlers = useRef({ control, indexAt });
  handlers.current = { control, indexAt };
  useEffect(() => {
    const element = box.current;
    if (!element?.addEventListener) return;
    const wheel = (event: WheelEvent) => {
      const { deltaX, deltaY, shiftKey, clientX } = event;
      const { control: c, indexAt: at } = handlers.current;
      let used = false;
      if (shiftKey || Math.abs(deltaX) > Math.abs(deltaY)) {
        const delta = deltaX || deltaY;
        if (delta) used = c.pan(delta > 0 ? 1 : -1);
      } else if (deltaY) {
        // 초점이 없는 그래프 위의 휠(페이지를 내리려던 휠일 수 있음)은 불러온 범위 안에서만 — 더 불러오기는 그래프를 누르거나 Tab으로 초점을 준 뒤.
        used = c.zoom(deltaY < 0 ? ZOOM_IN : 1 / ZOOM_IN, at(clientX) ?? c.to - 1, document.activeElement === element, "wheel");
      }
      if (used) event.preventDefault();
    };
    element.addEventListener("wheel", wheel, { passive: false });
    return () => element.removeEventListener("wheel", wheel);
  }, [box]);
};
const keyAction = (event: KeyboardEvent, control: ReturnType<typeof useZoomWindow>, hover: number | null, setHover: (index: number) => void, n: number) => {
  const current = hover ?? control.to - 1;
  const actions: Record<string, () => unknown> = {
    ArrowLeft: () => (current > control.from ? setHover(current - 1) : control.pan(-1) && setHover(Math.max(0, current - 1))),
    ArrowRight: () => (current < control.to - 1 ? setHover(current + 1) : control.pan(1) && setHover(Math.min(n - 1, current + 1))),
    "+": () => control.zoom(ZOOM_IN, current),
    "=": () => control.zoom(ZOOM_IN, current),
    "-": () => control.zoom(1 / ZOOM_IN, current),
    "0": () => control.reset(),
  };
  const run = actions[event.key];
  if (!run) return false;
  event.preventDefault();
  run();
  return true;
};
/** 눈금 위치(보이는 구간에서 최대 count개, 양 끝 포함). */
const tickIndexes = (from: number, to: number, count: number) => {
  const span = to - from;
  const shown = Math.min(count, span);
  return [...new Set(Array.from({ length: shown }, (_, k) => from + Math.round((k / Math.max(1, shown - 1)) * (span - 1))))];
};
/** 눈금 글자(SVG 백분율 x, 양 끝은 안쪽 정렬). */
const Ticks = ({ indexes, xOf, label }: { indexes: number[]; xOf: (index: number) => number; label: (index: number) => string }) => (
  <svg className="h-4 w-full overflow-visible text-xs" aria-hidden="true">
    {indexes.map((index, k) => (
      <text key={index} x={`${xOf(index)}%`} y="12" textAnchor={k === 0 ? "start" : k === indexes.length - 1 ? "end" : "middle"} className="fill-muted-foreground tabular-nums">
        {label(index)}
      </text>
    ))}
  </svg>
);
/** 그래프 툴팁: 포인터 반대쪽 위 모서리에 붙는다(위치 계산 없이 클래스 두 가지). */
const ChartTip = ({ left, children }: { left: boolean; children: ReactNode }) => (
  <div
    data-chart-tip=""
    className={cn(
      "pointer-events-none absolute top-0 z-10 grid gap-0.5 rounded-md border bg-popover px-2 py-1 text-xs whitespace-nowrap text-popover-foreground shadow-toast",
      left ? "left-1" : "right-1",
    )}
  >
    {children}
  </div>
);

/** key = 칸 시작 시각(ISO), title = 칸 시작 표기. 구간 합계 표기의 끝은 부르는 쪽(sumLabel)이 첫 칸과 견줘 정한다. */
export type SeriesPoint = { key: string; tick: string; title: string; value: number };
/**
 * 시간별 면적 그래프(수집 요약): 올리면 세로 안내선·점 + 그 시간·값, 휠 확대·축소(useZoomWindow), 끌어서 구간 선택(합계 표시, Esc·한 번 누르기로 해제).
 * 키보드: 초점 뒤 ←→ · +/− · 0.
 */
export const SeriesChart = ({ points, stroke, fill, dot, label, unit, sumLabel, selectable = true, className }: {
  points: SeriesPoint[]; stroke: string; fill: string; dot: string; label: string; unit: string; sumLabel: (from: SeriesPoint, to: SeriesPoint, sum: number) => ReactNode; selectable?: boolean; className?: string;
}) => {
  const reduce = Boolean(useReducedMotion());
  const id = useId().replace(/:/g, "");
  const box = useRef<HTMLDivElement>(null);
  const n = points.length;
  const control = useZoomWindow(n, { min: 4 });
  const { from: a, to: b } = control;
  const [hover, setHover] = useState<number | null>(null);
  const pointerFocus = useRef(false);
  const [drag, setDrag] = useState<{ start: number; end: number; active: boolean } | null>(null);
  // 구간을 바꾸면(확대·이동) 선택을 지운다 — 선택 띠가 보이는 구간 밖에 그려지지 않게.
  useEffect(() => setDrag(null), [a, b]);
  useEffect(() => {
    if (!selectable) setDrag(null);
  }, [selectable]);
  const shown = points.slice(a, b);
  const max = Math.max(1, ...shown.map((p) => p.value));
  const xOf = (i: number) => (shown.length > 1 ? ((i - a) / (shown.length - 1)) * 100 : 50);
  const yOf = (v: number) => 100 - (v / max) * 88;
  const line = shown.map((p, i) => `${i ? "L" : "M"}${xOf(a + i).toFixed(2)},${yOf(p.value).toFixed(2)}`).join(" ");
  const area = `${line} L100,100 L0,100 Z`;
  const indexAt = (clientX: number) => {
    const rect = box.current?.getBoundingClientRect();
    if (!rect || !shown.length) return null;
    return a + Math.round(Math.max(0, Math.min(1, (clientX - rect.left) / rect.width)) * (shown.length - 1));
  };
  useChartControls(box, control, indexAt);
  const focus = hover !== null && hover >= a && hover < b ? points[hover] : null;
  const range = drag && drag.start !== drag.end ? [Math.min(drag.start, drag.end), Math.max(drag.start, drag.end)] : null;
  const sum = range ? points.slice(range[0], range[1] + 1).reduce((total, p) => total + p.value, 0) : 0;
  return (
    <div className={cn("grid min-h-0 grid-rows-[minmax(0,1fr)_auto] gap-1", className)}>
      <div
        ref={box}
        tabIndex={0}
        role="group"
        aria-label={`${label} · ←→ 시점, +/− 확대·축소, 0 전체`}
        aria-describedby={`series-${id}`}
        data-series-chart=""
        data-view={`${a}-${b}`}
        onPointerDown={(event: PointerEvent<HTMLDivElement>) => {
          pointerFocus.current = true;
          if (event.button !== 0) return;
          const index = indexAt(event.clientX);
          // 편집 중(카드 끌기)에는 구간 선택을 하지 않는다.
          if (index !== null && selectable) setDrag({ start: index, end: index, active: true });
        }}
        onPointerMove={(event: PointerEvent<HTMLDivElement>) => {
          const index = indexAt(event.clientX);
          setHover(index);
          if (index !== null) setDrag((current) => (current?.active ? { ...current, end: index } : current));
        }}
        onPointerUp={() => setDrag((current) => (current && current.start !== current.end ? { ...current, active: false } : null))}
        onPointerLeave={() => {
          setHover(null);
          // 수집 그래프는 조회를 일으키지 않아 포인터가 떠나도 초점을 둔다(고른 구간을 Esc로 지울 수 있게).
          setDrag((current) => (current?.active ? (current.start !== current.end ? { ...current, active: false } : null) : current));
        }}
        onBlur={() => {
          setHover(null);
          pointerFocus.current = false;
        }}
        onDoubleClick={() => {
          control.reset();
          setDrag(null);
        }}
        onKeyDown={(event) => {
          if (event.key === "Escape") return setDrag(null);
          keyAction(event, control, hover, setHover, n);
        }}
        className="relative min-h-16 cursor-crosshair touch-none rounded-sm outline-none select-none focus:ring-2 focus:ring-ring/50"
      >
        <svg viewBox="0 0 100 100" preserveAspectRatio="none" className="absolute inset-0 size-full overflow-visible" aria-hidden="true">
          {/* 그려지기: 늘어나는 잘라내기 사각형(화면 기준 선 굵기와 pathLength를 함께 쓰면 선이 끊겨 보여서). */}
          <defs>
            <clipPath id={`reveal-${id}`}>
              <motion.rect x={0} y={-10} height={120} initial={reduce ? false : { width: 0 }} animate={{ width: 100 }} transition={DRAW} />
            </clipPath>
          </defs>
          {range && <rect data-range="" x={xOf(range[0])} y={0} width={Math.max(0.5, xOf(range[1]) - xOf(range[0]))} height={100} className="fill-muted" />}
          <g clipPath={`url(#reveal-${id})`}>
            <path d={area} className={fill} />
            <path d={line} fill="none" strokeWidth={2} strokeLinejoin="round" vectorEffect="non-scaling-stroke" className={stroke} />
          </g>
        </svg>
        {focus && (
          <svg className="pointer-events-none absolute inset-0 size-full overflow-visible" aria-hidden="true">
            <line data-guide="" x1={`${xOf(hover!)}%`} x2={`${xOf(hover!)}%`} y1="0" y2="100%" className="stroke-border" />
            <circle cx={`${xOf(hover!)}%`} cy={`${yOf(focus.value)}%`} r={4} strokeWidth={2} className={cn("stroke-card", dot)} />
          </svg>
        )}
        {(focus || range) && (
          <ChartTip left={hover === null || xOf(hover) > 50}>
            {range ? sumLabel(points[range[0]], points[range[1]], sum) : focus && <span>{focus.title} · <strong className="tabular-nums">{focus.value.toLocaleString("ko-KR")}{unit}</strong></span>}
          </ChartTip>
        )}
      </div>
      <Ticks indexes={tickIndexes(a, b, 4)} xOf={xOf} label={(index) => points[index]?.tick ?? ""} />
      <span id={`series-${id}`} className="sr-only" aria-live="polite">
        {range ? sumLabel(points[range[0]], points[range[1]], sum) : focus ? `${focus.title} ${focus.value.toLocaleString("ko-KR")}${unit}` : ""}
      </span>
    </div>
  );
};

export type TrendPoint = { key: string; tick: string; value: number; ratio: number | null; tip: ReactNode; tipLabel: string };
/**
 * 날짜별 막대 + 비율 작은 선 그래프(판정 추이 한 줄판): 위 = 날짜별 판정 수 막대(과거 옅게·오늘 진하게), 아래 = 이상 신호 비율 선(자기 눈금, 최대값 표시).
 * 막대 위 값은 올렸을 때만(툴팁), 눈금은 6개 이하로 간추린다. 휠 확대·축소(useZoomWindow), 불러온 범위보다 넓히면 onWiden으로 더 불러온다.
 */
export const TrendChart = ({ points, label, initial, min, onWiden, canWiden = false, onReset, onPress, ratioLabel, ratioText, className }: {
  points: TrendPoint[]; label: string; initial: number; min: number; onWiden?: (source: WidenSource) => boolean; canWiden?: boolean; onReset?: () => void;
  /** 그래프를 누름(넓히기 실패 뒤 휠 다시 시도를 다시 허용하는 분명한 조작). */
  onPress?: () => void;
  ratioLabel: string; ratioText: (value: number) => string; className?: string;
}) => {
  const reduce = Boolean(useReducedMotion());
  const box = useRef<HTMLDivElement>(null);
  const n = points.length;
  const control = useZoomWindow(n, { min, initial, onWiden });
  const { from: a, to: b } = control;
  const [hover, setHover] = useState<number | null>(null);
  const pointerFocus = useRef(false);
  // 초점 여부를 상태로 둬 초점이 생기거나 풀리는 즉시 안내 줄을 다시 그린다.
  const [focused, setFocused] = useState(false);
  const shown = points.slice(a, b);
  const span = Math.max(1, shown.length);
  const max = Math.max(1, ...shown.map((p) => p.value));
  const ratios = shown.map((p) => p.ratio).filter((v): v is number => v !== null);
  const ratioMax = Math.max(1e-9, ...ratios);
  const ratioMin = ratios.length ? Math.min(...ratios) : 0;
  const ratioSpan = Math.max(1e-9, ratioMax - ratioMin);
  const slot = 100 / span;
  const gap = Math.min(slot * 0.25, 1.2);
  const xOf = (i: number) => ((i - a + 0.5) / span) * 100;
  const indexAt = (clientX: number) => {
    const rect = box.current?.getBoundingClientRect();
    if (!rect || !shown.length) return null;
    return a + Math.min(span - 1, Math.max(0, Math.floor(((clientX - rect.left) / rect.width) * span)));
  };
  useChartControls(box, control, indexAt);
  const focus = hover !== null && hover >= a && hover < b ? points[hover] : null;
  // 비율 선은 보이는 구간의 최저~최고로 눈금을 잡는다(0부터 잡으면 2~6% 오르내림이 평평하게 보인다). 범위는 왼쪽 위 글자로 알린다.
  const line = shown.flatMap((p, i) => (p.ratio === null ? [] : [`${xOf(a + i).toFixed(2)},${(88 - ((p.ratio - ratioMin) / ratioSpan) * 76).toFixed(2)}`])).join(" ");
  return (
    <div className={cn("grid min-h-0 grid-rows-[minmax(0,1fr)_auto_auto] gap-1", className)}>
      <div
        ref={box}
        tabIndex={0}
        role="group"
        aria-label={`${label} · ←→ 날짜, +/− 기간 줄이기·늘리기, 0 기본 기간`}
        data-trend-chart=""
        data-view={`${a}-${b}`}
        onPointerDown={() => {
          pointerFocus.current = true;
          onPress?.();
        }}
        onFocus={() => setFocused(true)}
        onPointerMove={(event: PointerEvent<HTMLDivElement>) => setHover(indexAt(event.clientX))}
        onPointerLeave={() => {
          setHover(null);
          // 마우스로 눌러 준 초점(넓히기 가능 상태)은 포인터가 떠나면 푼다 — 그 뒤 페이지를 내리는 휠이 조회를 일으키지 않게.
          if (pointerFocus.current && document.activeElement === box.current) box.current?.blur();
        }}
        onBlur={() => {
          setHover(null);
          setFocused(false);
          pointerFocus.current = false;
        }}
        onDoubleClick={() => {
          control.reset();
          onReset?.();
        }}
        onKeyDown={(event) => {
          if (event.key === "0") onReset?.();
          keyAction(event, control, hover, setHover, n);
        }}
        // 초점(누르거나 Tab) = 휠로 더 불러올 수 있는 상태: 마우스로 눌러도 테두리를 보인다.
        className="relative grid min-h-28 grid-rows-[minmax(0,1fr)_2.75rem] gap-1 rounded-sm outline-none focus:ring-2 focus:ring-ring/50"
      >
        <svg viewBox="0 0 100 100" preserveAspectRatio="none" className="size-full overflow-visible" aria-hidden="true">
          {shown.map((p, i) => {
            const height = Math.max(1, (p.value / max) * 96);
            const index = a + i;
            return (
              <motion.rect
                key={p.key}
                data-bar={p.key}
                x={(i / span) * 100 + gap / 2}
                width={Math.max(0.3, slot - gap)}
                initial={reduce ? false : { attrY: 100, height: 0 }}
                animate={{ attrY: 100 - height, height }}
                transition={{ ...DRAW, delay: reduce ? 0 : Math.min(0.4, i * 0.015) }}
                className={cn(index === n - 1 ? "fill-link" : hover === index ? "fill-link/60" : "fill-link/25")}
              />
            );
          })}
        </svg>
        <div className="relative border-t border-dashed">
          <span className="absolute top-0.5 left-0 rounded-sm bg-card/80 pr-1 text-xs text-muted-foreground tabular-nums" aria-hidden="true">
            {ratioLabel} {ratios.length ? `${ratioText(ratioMin)} ~ ${ratioText(ratioMax)}` : "—"}
          </span>
          <svg viewBox="0 0 100 100" preserveAspectRatio="none" className="size-full overflow-visible" aria-hidden="true">
            <polyline points={line} fill="none" strokeWidth={2} strokeLinejoin="round" vectorEffect="non-scaling-stroke" className="stroke-warning" />
          </svg>
        </div>
        {focus && (
          <svg className="pointer-events-none absolute inset-0 size-full overflow-visible" aria-hidden="true">
            <line x1={`${xOf(hover!)}%`} x2={`${xOf(hover!)}%`} y1="0" y2="100%" className="stroke-border" />
          </svg>
        )}
        {focus && (
          <ChartTip left={xOf(hover!) > 50}>
            {focus.tip}
            {/* 더 불러올 수 있고 아직 초점이 없을 때만 조작 안내(제목 풍선 대신 — 값 툴팁과 겹치지 않게). 90일을 다 받으면 없음. */}
            {canWiden && !focused && <span className="mt-0.5 border-t pt-0.5 text-muted-foreground">누른 뒤 휠로 넓히면 더 불러옵니다</span>}
          </ChartTip>
        )}
      </div>
      <Ticks indexes={tickIndexes(a, b, 6)} xOf={xOf} label={(index) => points[index]?.tick ?? ""} />
      <span className="sr-only" aria-live="polite">{focus ? focus.tipLabel : ""}</span>
    </div>
  );
};

/** 상태 점: 연결됨 = 초록 + 맥박, 오래됨 = 노랑, 끊김·실패 = 빨강, 확인 중·불가 = 회색(멈춤). 장식(뜻은 옆 글자가 전한다). */
export const StatusDot = ({ state }: { state: "connected" | "stale" | "down" | "checking" }) => (
  <span
    aria-hidden="true"
    className={cn(
      "inline-block size-2 shrink-0 rounded-full",
      state === "connected" && "animate-status-pulse bg-success motion-reduce:animate-none",
      state === "stale" && "bg-warning",
      state === "down" && "bg-destructive",
      state === "checking" && "bg-subtle",
    )}
  />
);

/** 상태 칸 색: 정상·주의·점검 필요 = 운영 설정 배지 기준, secondary = 적용됨 · 첫 실행 대기, unknown = 집계 항목이 없어 상태를 모름(`상태 —`). */
export type StatusTone = "success" | "warning" | "critical" | "secondary" | "unknown";
export type StatusCell = { key: string; tone: StatusTone; tip: ReactNode; tipLabel: string };
export const toneFill: Record<StatusTone, string> = { success: "bg-success", warning: "bg-warning", critical: "bg-destructive", secondary: "bg-subtle/50", unknown: "border border-dashed border-subtle bg-card" };
/** 방법별 상태 칸(규칙·모델 하나에 한 칸). 걸러 보기(only)면 다른 상태 칸은 흐리게. 칸마다 올림·초점 툴팁, 누르면 onOpen. */
export const StatusCells = ({ cells, label, only, onOpen }: { cells: StatusCell[]; label: string; only?: StatusTone | null; onOpen?: () => void }) => (
  <div className="flex flex-wrap gap-1" role="group" aria-label={label}>
    {cells.map((cell) => (
      <Tip key={cell.key} tip={cell.tip} label={cell.tipLabel} onClick={onOpen} className={cn("transition-opacity", only && only !== cell.tone && "opacity-25")}>
        <span aria-hidden="true" data-tone={cell.tone} className={cn("block size-4 rounded-sm transition-transform hover:scale-110", toneFill[cell.tone])} />
      </Tip>
    ))}
  </div>
);
/** 상태별 비율 막대(한 줄): 칸 수 비율을 SVG 사각형으로, 왼쪽부터 정상 · 주의 · 점검 필요 · 적용됨 · 첫 실행 대기 · 상태 — 순. */
export const StatusShare = ({ cells }: { cells: StatusCell[] }) => {
  const order: StatusTone[] = ["success", "warning", "critical", "secondary", "unknown"];
  const fills: Record<StatusTone, string> = { success: "fill-success", warning: "fill-warning", critical: "fill-destructive", secondary: "fill-subtle/50", unknown: "fill-muted" };
  const total = Math.max(1, cells.length);
  let x = 0;
  return (
    <svg viewBox="0 0 100 4" preserveAspectRatio="none" className="h-2 w-full overflow-hidden rounded-full bg-muted" aria-hidden="true">
      {order.map((tone) => {
        const width = (cells.filter((cell) => cell.tone === tone).length / total) * 100;
        const rect = width ? <rect key={tone} x={x} y={0} width={width} height={4} className={fills[tone]} /> : null;
        x += width;
        return rect;
      })}
    </svg>
  );
};
