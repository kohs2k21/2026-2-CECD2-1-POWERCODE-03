import { useCallback, useEffect, useMemo, useRef, useState, type MouseEvent } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { AnimatePresence, motion } from "motion/react";
import ReactGridLayout, { useContainerWidth, type Layout } from "react-grid-layout";
import { wrapCompactor } from "react-grid-layout/extras";
import { IconChevronDown, IconChevronLeft, IconChevronRight, IconLayoutGridAdd, IconMinus, IconPencil, IconPlus, IconRefresh } from "@tabler/icons-react";
import { paths } from "@/app/routes";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover";
import { TooltipProvider } from "@/components/ui/tooltip";
import { Card, CardAction, CardContent, CardHeader } from "@/components/ui/card";
import { GRID_SETTLE_MS, motionTransition } from "@/lib/motion";
import { cn } from "@/lib/utils";
import { useAuthSession } from "@/services/auth/AuthSessionProvider";
import { useDraftStore } from "@/stores/draftStore";
import { ErrorState, LoadingState } from "@/components/ui/feedback";
import { inputErrorText, useSourcesQuery } from "../data/inputs";
import { useOperationsQuery } from "../data/useOperationsQuery";
import {
  COMPACT_COLUMNS,
  GRID_COLUMNS,
  availableWidgets,
  cancelledLayoutMessage,
  defaultWidgetLayout,
  defaultWidgetSize,
  indexAt,
  layoutForColumns,
  layoutGaps,
  layoutReducer,
  parseStoredLayout,
  readLegacyLayout,
  readingOrder,
  removeLegacyLayout,
  sanitizeLayout,
  savedLayoutMessage,
  serializeLayout,
  sizeLabels,
  widgetLabels,
  widgetSizeOptions,
  type GridGap,
  type LayoutAction,
  type WidgetId,
  type WidgetPlacement,
  type WidgetSize,
} from "../data/widgetLayout";
import { useMySettings, useSaveMySettings } from "@/features/notifications/useNotifications";
import { DASH } from "../format";
import { WidgetBody, useObservationFreshness, widgetAccents, type SourceState } from "./OverviewWidgets";
import { StatusDot } from "./OverviewVisuals";
import { stampText } from "../format";
import { WidgetCatalog } from "./WidgetCatalog";
import { WidgetMiniature } from "./WidgetMiniature";

/** 개요 위젯 편집 중 배치는 화면 초안(draftStore, /operations)으로 둔다 → 탭 이동 유지, 이탈 시 확인. */
const draftPath = paths.operations;
/**
 * 격자 수치(react-grid-layout 설정값): 한 줄 = 카드 한 장 높이 248px, 간격 16px. 위젯 영역 1000px 이상 6열, 600px 이상 4열,
 * 그보다 좁거나 폭을 재기 전에는 읽는 순서 배치(@2xl 이상 2열·그 밖 1열, 높이는 내용만큼, 끌기 없음, 키보드 이동).
 */
const ROW_HEIGHT = 248;
const GAP = 16;
const GRID_MIN_WIDTH = 1000;
const COMPACT_MIN_WIDTH = 600;
const spring = { type: "spring", stiffness: 420, damping: 30 } as const;
/** 끌기 시작 제외: 버튼·링크·입력(제거 배지·앞/뒤 버튼·위젯 안 링크). */
const DRAG_CANCEL = "button, a, input, select, textarea, [data-no-drag]";

type DragPreview = { id: WidgetId; x: number; y: number };
type Ghost = { id: WidgetId; x: number; y: number; width: number; height: number };

/**
 * 서버 연결 상태(개요 탭 바로 아래 한 줄). 근거:
 * - 운영 관측 조회(GET /api/operations/overview) 실패: 응답이 없으면(네트워크) "서버 연결 끊김", 서버가 오류로 답하면 "운영 관측 조회 실패"
 * - 조회 성공: 신선도(operationsFreshness — 받은 뒤 화면 시계로 maxAgeMs, 서버·화면 시계 차이 5분까지 허용)가 신선이면 "서버 연결됨", 지났거나 받을 때 이미 5분 넘게 지난 관측이면
 *   "운영 관측 오래됨", 서버 시각이 화면보다 5분 넘게 앞서면 "운영 상태 확인 불가"
 * - 첫 조회 중 "서버 연결 확인 중"
 * - 응답 없음은 네트워크 오류(fetch의 TypeError)만. 응답은 왔으나 형식이 틀린 경우(JSON 아님·필수 필드 없음)도 조회 실패로 본다
 * 실시간 판정 연결(decision-stream-hub)은 구독 커서가 필요해 이 줄의 근거로 쓰지 않는다(operations-ui.md "상태 줄").
 */
type ConnectionState = "connected" | "stale" | "down" | "checking";
export const connectionOf = (overview: { data?: unknown; isPending: boolean; isError: boolean; error: unknown }, freshness: string): { state: ConnectionState; label: string } => {
  if (overview.isError) return { state: "down", label: overview.error instanceof TypeError ? "서버 연결 끊김" : "운영 관측 조회 실패" };
  if (overview.isPending && !overview.data) return { state: "checking", label: "서버 연결 확인 중" };
  if (freshness === "fresh") return { state: "connected", label: "서버 연결됨" };
  if (freshness === "stale") return { state: "stale", label: "운영 관측 오래됨" };
  return { state: "checking", label: "운영 상태 확인 불가" };
};

/** 빈칸에 들어갈 수 있는 크기(큰 것부터): 격자 폭 전체면 한 줄, 2칸 이상이면 2x1, 그리고 1x1. 접근성 이름에 쓴다. */
export const gapSizes = (gap: GridGap, cols: number): WidgetSize[] => [...(gap.w >= cols ? [GRID_COLUMNS as WidgetSize] : []), ...(gap.w >= 2 ? [2 as WidgetSize] : []), 1];

/** 편집 중 흔들림 각도(--wiggle-angle): 칸 수에 반비례(1x1 0.25° 기준) — 카드 끝이 크기와 상관없이 같은 만큼(약 0.5px) 움직인다(사용자 12/01). */
export const wiggleClass = (size: WidgetSize) => (size === 1 ? "[--wiggle-angle:0.25deg]" : size === 2 ? "[--wiggle-angle:0.12deg]" : "[--wiggle-angle:0.04deg]");

/** 크기 메뉴(편집 중 머리 줄): 지금 크기 단추 → 지원 크기 목록(지금 크기는 눌린 상태). 좁은 1x1에서도 한 줄에 들어가게 접어 둔다. */
const SizeMenu = ({ label, size, sizes, onPick }: { label: string; size: WidgetSize; sizes: readonly WidgetSize[]; onPick: (size: WidgetSize) => void }) => {
  const [open, setOpen] = useState(false);
  return (
    <Popover open={open} onOpenChange={setOpen}>
      <PopoverTrigger asChild>
        <Button size="sm" variant="outline" aria-label={`${label} 크기 ${sizeLabels[size]}`} className="h-6 gap-0.5 px-1.5 text-xs">
          {sizeLabels[size]}
          <IconChevronDown className="size-3" aria-hidden="true" />
        </Button>
      </PopoverTrigger>
      <PopoverContent align="end" className="grid w-auto gap-1 p-1" role="group" aria-label={`${label} 크기`}>
        {sizes.map((option) => (
          <Button
            key={option}
            size="sm"
            variant={option === size ? "default" : "ghost"}
            aria-pressed={option === size}
            className="h-7 justify-start px-2 text-xs"
            onClick={() => {
              onPick(option);
              setOpen(false);
            }}
          >
            {sizeLabels[option]}
          </Button>
        ))}
      </PopoverContent>
    </Popover>
  );
};

/** 화면 열 수로 다시 채운 격자 항목(크기 조절 손잡이 없음 — 크기는 카드의 크기 단추로만). */
const toGridItems = (packed: readonly WidgetPlacement[]): Layout => packed.map((item) => ({ ...item, isResizable: false }));

/** 편집 중 빈칸 표시: 점선 칸 + 가운데 `+`(누르면 그 칸에 들어가는 위젯만 추가 목록에 보임). */
const GapMarks = ({ gaps, width, cols, onPick }: { gaps: GridGap[]; width: number; cols: number; onPick: (gap: GridGap) => void }) => {
  const column = (width - GAP * (cols - 1)) / cols;
  return (
    <>
      {gaps.map((gap) => (
        <motion.button
          key={`${gap.x}-${gap.y}`}
          type="button"
          data-gap={`${gap.x},${gap.y},${gap.w}`}
          aria-label={`위젯 추가 · ${gapSizes(gap, cols).map((size) => sizeLabels[size]).join(" · ")}`}
          onClick={() => onPick(gap)}
          initial={{ opacity: 0 }}
          animate={{ opacity: 1, left: gap.x * (column + GAP), top: gap.y * (ROW_HEIGHT + GAP), width: gap.w * column + (gap.w - 1) * GAP, height: ROW_HEIGHT }}
          transition={motionTransition("base")}
          className="absolute grid place-items-center rounded-lg border-2 border-dashed border-ring/50 bg-link/5 text-link transition-colors hover:border-ring hover:bg-link/10"
        >
          <IconPlus className="size-6" aria-hidden="true" />
        </motion.button>
      ))}
    </>
  );
};

/** 위젯 카드: 편집 중 살짝 흔들림·그림자, 모서리 제거 배지, 끌 때 들림(축소 동작 설정 시 멈춤). 추가될 때 스프링으로 등장. */
const WidgetCard = ({
  id,
  index,
  editing,
  grid,
  first,
  last,
  added,
  size,
  source,
  collectHref,
  onAction,
  onResize,
  onRemove,
}: {
  id: WidgetId;
  index: number;
  editing: boolean;
  grid: boolean;
  first: boolean;
  last: boolean;
  added: boolean;
  size: WidgetSize;
  source: SourceState;
  collectHref: string;
  onAction: (action: Extract<LayoutAction, { type: "move" }>) => void;
  onResize: (id: WidgetId, w: WidgetSize) => void;
  onRemove: (id: WidgetId, event: MouseEvent<HTMLButtonElement>) => void;
}) => {
  const label = widgetLabels[id];
  const accent = widgetAccents[id];
  const sizes = widgetSizeOptions[id];
  // 화면에 들어올 때 위젯이 읽는 순서대로 차례로 떠오른다(16px + 98% 확대, 70ms 간격). 편집 중 추가는 기존 스프링 그대로.
  return (
    <motion.div
      className="h-full"
      initial={added ? { opacity: 0, scale: 0.9, y: 12 } : { opacity: 0, y: 16, scale: 0.98 }}
      animate={{ opacity: 1, scale: 1, y: 0 }}
      transition={added ? spring : { duration: 0.5, ease: [0.2, 0, 0, 1], delay: index * 0.07 }}
    >
      <Card
        aria-label={label}
        data-size={size}
        className={cn(
          "relative h-full gap-3 py-5 transition-[box-shadow,scale,translate] duration-200",
          !editing && "hover:-translate-y-0.5 hover:shadow-widget-hover",
          editing && "animate-widget-wiggle shadow-widget-edit motion-reduce:animate-none",
          // 흔들림 각도를 칸 수에 반비례: 1x1 0.25° 기준, 2x1 0.12°, 한 줄 0.04° → 카드 끝이 크기와 상관없이 같은 만큼(약 0.5px) 움직인다.
          editing && wiggleClass(size),
          editing && grid && "cursor-grab select-none",
          "group-[.react-draggable-dragging]/item:scale-102 group-[.react-draggable-dragging]/item:animate-none group-[.react-draggable-dragging]/item:shadow-widget-lift group-[.react-draggable-dragging]/item:cursor-grabbing",
          "group-[.resizing]/item:animate-none",
        )}
      >
        <AnimatePresence>
          {editing && (
            <motion.span
              className="absolute -top-2 -left-2 z-10"
              initial={{ opacity: 0, scale: 0.6 }}
              animate={{ opacity: 1, scale: 1 }}
              exit={{ opacity: 0, scale: 0.6 }}
              transition={spring}
            >
              <Button
                size="icon-sm"
                variant="outline"
                aria-label={`${label} 제거`}
                onClick={(event) => onRemove(id, event)}
                className="size-6 rounded-full shadow-toast transition-[background-color,color,border-color,scale] hover:scale-110 hover:border-destructive hover:bg-destructive hover:text-primary-foreground"
              >
                <IconMinus className="size-3" aria-hidden="true" />
              </Button>
            </motion.span>
          )}
        </AnimatePresence>
        {/* 머리 줄 한 줄(모든 크기 같음): 아이콘·제목(좁으면 말줄임) | 편집 중 크기 메뉴 · 앞으로 · 뒤로. 제거 배지는 왼쪽 위 모서리. */}
        <CardHeader className="grid-cols-[minmax(0,1fr)_auto] px-5">
          <h2 className="flex min-w-0 items-center gap-2 text-section-title" title={label}>
            <accent.icon aria-hidden="true" className={cn("size-4 shrink-0", accent.tone)} />
            <span className="truncate">{label}</span>
          </h2>
          {editing && (
            <CardAction className="flex shrink-0 items-center gap-0.5">
              {sizes.length > 1 && <SizeMenu label={label} size={size} sizes={sizes} onPick={(w) => onResize(id, w)} />}
              <Button size="icon-sm" variant="ghost" className="size-6" disabled={first} aria-label={`${label} 앞으로`} onClick={() => onAction({ type: "move", id, direction: -1 })}>
                <IconChevronLeft aria-hidden="true" />
              </Button>
              <Button size="icon-sm" variant="ghost" className="size-6" disabled={last} aria-label={`${label} 뒤로`} onClick={() => onAction({ type: "move", id, direction: 1 })}>
                <IconChevronRight aria-hidden="true" />
              </Button>
            </CardAction>
          )}
        </CardHeader>
        {/* 내용 영역: 위젯 본문(Body)이 세로 가운데 맞춤·그래프에 남는 높이를 준다. */}
        <CardContent className={cn("flex min-h-0 flex-1 flex-col gap-4 px-5", grid && "overflow-auto")}>
          <WidgetBody id={id} size={size} source={source} collectHref={collectHref} editing={editing} />
        </CardContent>
      </Card>
    </motion.div>
  );
};

/**
 * 운영 현황 개요: 서버 연결 상태 줄 + 빈칸 없는 위젯 격자(react-grid-layout wrapCompactor, 순서 + 크기로 채움 — data/widgetLayout.ts).
 * 편집: 끌어서 순서 바꾸기(나머지가 당겨 채움), 머리 줄의 크기 메뉴·앞으로/뒤로, 제거 배지, 빈칸 '+'와 위젯 추가 목록(끌어 놓기·추가 버튼),
 * 배치 저장·기본 배치로 초기화·편집 취소. 좁은 화면은 읽는 순서 배치.
 * 배치는 계정별 서버 저장(GET·PUT /api/me/settings). 불러오기 전에는 위젯을 그리지 않고, 불러오지 못하면 기본 배치로 보이되 편집·저장은 막는다
 * (저장된 배치를 모르는 채 덮어쓰지 않음). 저장에 실패하면 편집 중 배치를 그대로 두고 다시 저장할 수 있다.
 */
export const OverviewTab = ({ collectHref }: { collectHref: string }) => {
  const { user } = useAuthSession();
  const role = user?.userType === "admin" ? "admin" : "user";
  const cache = useQueryClient();
  const overview = useOperationsQuery();
  const freshness = useObservationFreshness(overview.data);
  const connection = connectionOf(overview, freshness);
  const sources = useSourcesQuery();
  const settings = useMySettings();
  const saveLayout = useSaveMySettings();
  const storedLayout = settings.data?.widgetLayout.layout ?? null;
  const accountId = user?.id ?? "";
  // 옛 브라우저 저장 배치(서버 저장 전): 서버에 배치가 없을 때만 쓰고 서버로 한 번 옮긴다.
  const [legacy] = useState(() => readLegacyLayout(accountId));
  const useLegacy = settings.isSuccess && !storedLayout && Boolean(legacy);
  const saved = useMemo<readonly WidgetPlacement[]>(
    () => parseStoredLayout(storedLayout) ?? (useLegacy ? legacy : null) ?? defaultWidgetLayout.map((item) => ({ ...item })),
    [storedLayout, useLegacy, legacy],
  );
  const migrated = useRef(false);
  useEffect(() => {
    if (!settings.isSuccess || migrated.current || !accountId) return;
    migrated.current = true;
    if (storedLayout || !legacy) {
      removeLegacyLayout(accountId);
      return;
    }
    saveLayout.mutate({ widgetLayout: serializeLayout(legacy) }, { onSuccess: () => removeLegacyLayout(accountId) });
  }, [accountId, legacy, saveLayout, settings.isSuccess, storedLayout]);
  const layoutReady = settings.isSuccess;
  const [status, setStatus] = useState("");
  const [saveFailed, setSaveFailed] = useState(false);
  const [catalogOpen, setCatalogOpen] = useState(false);
  const [dragPreview, setDragPreview] = useState<DragPreview | null>(null);
  const [ghost, setGhost] = useState<Ghost | null>(null);
  const [added, setAdded] = useState<ReadonlySet<WidgetId>>(new Set());
  const { width, containerRef, mounted } = useContainerWidth({ initialWidth: 1216 });
  const draft = useDraftStore((state) => state.drafts[draftPath]);
  const editing = draft ? (sanitizeLayout(draft.value) ?? [...saved]) : null;
  const layout = editing ?? saved;
  const grid = mounted && width >= COMPACT_MIN_WIDTH;
  const cols = width >= GRID_MIN_WIDTH ? GRID_COLUMNS : COMPACT_COLUMNS;
  // 화면 열 수로 다시 채운 위치(저장은 기준 6열). 편집 중 빈칸은 이 위치에서 찾는다.
  const packed = useMemo(() => layoutForColumns(layout, cols), [layout, cols]);
  const gaps = useMemo(() => layoutGaps(packed, cols), [packed, cols]);
  const sizeOf = (id: WidgetId) => (layout.find((item) => item.i === id)?.w ?? defaultWidgetSize[id]) as WidgetSize;
  // 빈칸을 눌러 연 추가 목록: 그 칸 폭에 들어가는 크기의 위젯만, 그 칸 자리에 넣는다.
  const [gapTarget, setGapTarget] = useState<GridGap | null>(null);
  // 격자 전환(라이브러리 기본 CSS의 위치·크기 전환)은 편집 중과 편집을 끝낸 뒤 GRID_SETTLE_MS만 켠다(ui.md "움직임" 화면 전환).
  // 저장된 배치가 캐시에 있어 격자를 바로 그리면 첫 렌더는 initialWidth 기준 위치라, 실제 폭을 잰 다음 위치로 미끄러지던 것을 없앤다.
  const isEditing = Boolean(editing);
  const [gridMotion, setGridMotion] = useState(false);
  useEffect(() => {
    if (isEditing) {
      setGridMotion(true);
      return;
    }
    const timer = window.setTimeout(() => setGridMotion(false), GRID_SETTLE_MS);
    return () => window.clearTimeout(timer);
  }, [isEditing]);

  const activeSource = overview.data?.activeConfiguration?.sourceId;
  const source: SourceState = sources.isPending
    ? { status: "loading" }
    : sources.isError
      ? { status: "error", title: inputErrorText(sources.error), retry: () => void sources.refetch() }
      : { status: "ready", id: sources.data?.find((item) => item.id === activeSource)?.id ?? sources.data?.[0]?.id ?? "" };

  // 최신 편집 배치(창 이벤트 처리기에서 읽음).
  const editingRef = useRef(editing);
  editingRef.current = editing;
  const apply = useCallback((action: LayoutAction) => {
    const current = editingRef.current;
    if (!current) return;
    const next = layoutReducer(current, action);
    if (next !== current) useDraftStore.getState().edit(draftPath, next.map((item) => ({ ...item })));
    if (action.type === "add" && next !== current) setAdded((ids) => new Set(ids).add(action.id));
  }, []);
  // 키보드 초점 유지: 이동 후 끝에 닿아 버튼이 비활성되면 반대 방향 버튼, 제거 후에는 이웃 위젯의 제거 버튼(없으면 위젯 추가).
  const [focusTarget, setFocusTarget] = useState<string | null>(null);
  useEffect(() => {
    if (!focusTarget || typeof document.querySelector !== "function") return;
    const timer = window.setTimeout(() => {
      const element = document.querySelector<HTMLButtonElement>(focusTarget);
      (element && !element.disabled ? element : document.querySelector<HTMLElement>('[data-focus="add-widget"]'))?.focus();
      setFocusTarget(null);
    }, 0);
    return () => window.clearTimeout(timer);
  }, [focusTarget]);
  const buttonFor = (id: WidgetId, kind: "앞으로" | "뒤로" | "제거") => `[aria-label="${widgetLabels[id]} ${kind}"]`;
  const move = (action: Extract<LayoutAction, { type: "move" }>) => {
    const current = editingRef.current;
    if (!current) return;
    const order = readingOrder(layoutReducer(current, action));
    const index = order.indexOf(action.id);
    const atEdge = action.direction < 0 ? index === 0 : index === order.length - 1;
    apply(action);
    setFocusTarget(buttonFor(action.id, (action.direction < 0) !== atEdge ? "앞으로" : "뒤로"));
  };
  const startEdit = () => {
    if (!layoutReady) return;
    setStatus("");
    setSaveFailed(false);
    setAdded(new Set());
    useDraftStore.getState().edit(draftPath, saved.map((item) => ({ ...item })));
  };
  const save = () => {
    if (!editing || saveLayout.isPending) return;
    const next = editing.map((item) => ({ ...item }));
    setSaveFailed(false);
    setStatus("");
    saveLayout.mutate(
      { widgetLayout: serializeLayout(next) },
      {
        onSuccess: () => {
          useDraftStore.getState().discard(draftPath);
          setCatalogOpen(false);
          setStatus(savedLayoutMessage(role, next.length));
        },
        onError: () => setSaveFailed(true),
      },
    );
  };
  const cancel = () => {
    useDraftStore.getState().discard(draftPath);
    setCatalogOpen(false);
    setSaveFailed(false);
    setStatus(cancelledLayoutMessage);
  };
  const refresh = () =>
    void cache.refetchQueries({
      type: "active",
      predicate: (query) => {
        const name = String(query.queryKey[0]);
        return name.startsWith("operations-") || name === "pipeline-sources";
      },
    });
  // 제거: 카드 자리에 잔상을 남겨 작아지며 사라지게 한다(격자는 즉시 다시 배치).
  const remove = (id: WidgetId, event: MouseEvent<HTMLButtonElement>) => {
    const rect = event.currentTarget.closest("[data-widget]")?.getBoundingClientRect();
    if (rect) setGhost({ id, x: rect.left, y: rect.top, width: rect.width, height: rect.height });
    const order = readingOrder(editingRef.current ?? []);
    const index = order.indexOf(id);
    const neighbor = order[index + 1] ?? order[index - 1];
    apply({ type: "remove", id });
    setFocusTarget(neighbor ? buttonFor(neighbor, "제거") : '[data-focus="add-widget"]');
  };
  // 목록에서 끌기: 목록을 닫고 포인터를 따라 미리보기를 띄운다. 격자 위에서 놓으면 그 칸에, 밖이면 취소.
  const startCatalogDrag = (id: WidgetId, point: { x: number; y: number }) => {
    setCatalogOpen(false);
    setDragPreview({ id, ...point });
  };
  const packedRef = useRef(packed);
  packedRef.current = packed;
  const dragging = dragPreview?.id;
  useEffect(() => {
    if (!dragging) return;
    const move = (event: PointerEvent) => setDragPreview((current) => (current ? { ...current, x: event.clientX, y: event.clientY } : null));
    const up = (event: PointerEvent) => {
      const frame = containerRef.current?.getBoundingClientRect();
      if (frame && event.clientX >= frame.left && event.clientX <= frame.right && event.clientY >= frame.top && event.clientY <= frame.bottom + ROW_HEIGHT) {
        // 놓은 칸 앞에 있는 위젯 수 = 넣을 순서 위치(그 뒤 위젯은 뒤로 밀려 다시 채워진다).
        const column = (frame.width + GAP) / cols;
        const at = grid
          ? {
              x: Math.max(0, Math.min(cols - 1, Math.floor((event.clientX - frame.left) / column))),
              y: Math.max(0, Math.floor((event.clientY - frame.top) / (ROW_HEIGHT + GAP))),
            }
          : undefined;
        apply({ type: "add", id: dragging, index: at ? indexAt(packedRef.current, at) : undefined });
      }
      setDragPreview(null);
    };
    const escape = (event: KeyboardEvent) => event.key === "Escape" && setDragPreview(null);
    window.addEventListener("pointermove", move);
    window.addEventListener("pointerup", up);
    window.addEventListener("keydown", escape);
    return () => {
      window.removeEventListener("pointermove", move);
      window.removeEventListener("pointerup", up);
      window.removeEventListener("keydown", escape);
    };
  }, [apply, containerRef, dragging, grid, cols]);

  const order = readingOrder(layout);
  const card = (id: WidgetId) => (
    <WidgetCard
      id={id}
      index={order.indexOf(id)}
      editing={Boolean(editing)}
      grid={grid}
      first={order[0] === id}
      last={order.at(-1) === id}
      added={added.has(id)}
      size={sizeOf(id)}
      source={source}
      collectHref={collectHref}
      onAction={move}
      onResize={(target, w) => apply({ type: "resize", id: target, w })}
      onRemove={remove}
    />
  );
  // 빈칸 폭에 들어가는 위젯(지원 크기 중 가장 작은 것이 들어가면 후보), 넣을 크기 = 들어가는 가장 큰 크기.
  const fitsGap = (id: WidgetId, gap: GridGap) => widgetSizeOptions[id].some((w) => w !== GRID_COLUMNS && w <= gap.w) || (gap.w >= cols && widgetSizeOptions[id].includes(GRID_COLUMNS));
  const sizeForGap = (id: WidgetId, gap: GridGap): WidgetSize =>
    gap.w >= cols && widgetSizeOptions[id].includes(GRID_COLUMNS) ? GRID_COLUMNS : ([...widgetSizeOptions[id]].reverse().find((w) => w !== GRID_COLUMNS && w <= gap.w) ?? widgetSizeOptions[id][0]);
  const catalogWidgets = availableWidgets(layout).filter((id) => !gapTarget || fitsGap(id, gapTarget));
  // 위젯 툴팁(Tip)은 이 화면 안에서도 Provider를 둔다(앱 레이아웃 밖 — 시험·미리보기 — 에서도 동작).
  return (
    <TooltipProvider>
    <div className="grid gap-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        {/* 서버 연결 상태 + 최근 관측(룰 버전·모델 이름은 뺌). 판단: 운영 관측 조회 결과 + 관측 신선도(받은 시각 + maxAgeMs, 시계 차이 5분 허용). */}
        <div className="flex min-w-0 flex-wrap items-center gap-x-3 gap-y-1 text-sm" role="status" data-connection={connection.state}>
          <p className="flex min-w-0 items-center gap-2 rounded-full border bg-card px-3 py-1.5 shadow-xs">
            <StatusDot state={connection.state} />
            <strong className="font-medium">{connection.label}</strong>
          </p>
          <span className="text-muted-foreground tabular-nums">최근 관측 {overview.data ? stampText(overview.data.observedAt, true) : DASH}</span>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <Button variant="outline" size="sm" onClick={refresh} disabled={overview.isFetching}>
            <IconRefresh aria-hidden="true" className={cn(overview.isFetching && "animate-spin motion-reduce:animate-none")} />
            {overview.isFetching ? "운영 관측 조회 중" : "운영 관측 새로고침"}
          </Button>
          {!editing && (
            <Button variant="outline" size="sm" onClick={startEdit} disabled={!layoutReady}>
              <IconPencil aria-hidden="true" />
              위젯 편집
            </Button>
          )}
        </div>
      </div>
      <AnimatePresence initial={false}>
        {editing && (
          <motion.div
            key="edit-bar"
            role="group"
            aria-label="위젯 편집"
            initial={{ opacity: 0, y: -6 }}
            animate={{ opacity: 1, y: 0 }}
            exit={{ opacity: 0, y: -6 }}
            transition={motionTransition("base")}
            className="flex flex-wrap items-center gap-2 rounded-lg border bg-card px-4 py-3 text-sm shadow-xs"
          >
            <strong className="mr-auto">위젯 편집 중</strong>
            <Button
              size="sm"
              variant="outline"
              data-focus="add-widget"
              onClick={() => {
                setGapTarget(null);
                setCatalogOpen(true);
              }}
            >
              <IconLayoutGridAdd aria-hidden="true" />
              위젯 추가
            </Button>
            <Button size="sm" variant="outline" onClick={() => apply({ type: "reset" })}>
              기본 배치로 초기화
            </Button>
            <Button size="sm" variant="outline" onClick={cancel}>
              편집 취소
            </Button>
            <Button size="sm" onClick={save} disabled={saveLayout.isPending}>
              {saveLayout.isPending ? "배치 저장 중" : "배치 저장"}
            </Button>
          </motion.div>
        )}
      </AnimatePresence>
      {settings.isError && (
        <ErrorState title="저장된 위젯 배치를 불러오지 못했습니다" onRetry={() => void settings.refetch()}>
          기본 배치로 표시합니다. 다시 불러온 뒤 편집할 수 있습니다.
        </ErrorState>
      )}
      <div ref={containerRef} aria-label="운영 위젯" className="@container relative min-w-0">
        {settings.isPending ? (
          <LoadingState>위젯 배치를 불러오는 중...</LoadingState>
        ) : grid ? (
          <ReactGridLayout
            key={cols}
            width={width}
            layout={toGridItems(packed)}
            gridConfig={{ cols, rowHeight: ROW_HEIGHT, margin: [GAP, GAP], containerPadding: [0, 0] }}
            dragConfig={{ enabled: Boolean(editing), bounded: false, cancel: DRAG_CANCEL, threshold: 4 }}
            resizeConfig={{ enabled: false }}
            // 글자 줄 바꿈처럼 채우기: 순서대로 왼쪽→오른쪽, 줄 끝에 안 들어가면 다음 줄. 끌면 순서가 바뀌고 나머지가 당겨 채운다.
            compactor={wrapCompactor}
            onLayoutChange={(next) => apply({ type: "change", layout: next })}
            className={cn(
              !gridMotion && "transition-none [&_.react-grid-item]:transition-none",
              "[&_.react-grid-placeholder]:rounded-lg [&_.react-grid-placeholder]:border [&_.react-grid-placeholder]:border-dashed [&_.react-grid-placeholder]:border-ring [&_.react-grid-placeholder]:bg-muted [&_.react-grid-placeholder]:opacity-70",
            )}
          >
            {/* 자식 순서 = 읽는 순서(화면 순서와 같은 Tab·낭독 순서). 위치는 layout의 x, y로 정한다. */}
            {order.map((id) => (
              <div key={id} data-widget={id} className="group/item">
                {card(id)}
              </div>
            ))}
          </ReactGridLayout>
        ) : (
          <div className="grid gap-4 @2xl:grid-cols-2">
            {order.map((id) => (
              <div key={id} data-widget={id}>
                {card(id)}
              </div>
            ))}
          </div>
        )}
        {editing && grid && !settings.isPending && (
          <GapMarks
            gaps={gaps}
            width={width}
            cols={cols}
            onPick={(gap) => {
              setGapTarget(gap);
              setCatalogOpen(true);
            }}
          />
        )}
      </div>
      <WidgetCatalog
        open={catalogOpen}
        widgets={catalogWidgets}
        sizeFor={(id) => (gapTarget ? sizeForGap(id, gapTarget) : defaultWidgetSize[id])}
        onOpenChange={(open) => {
          setCatalogOpen(open);
          if (!open) setGapTarget(null);
        }}
        onAdd={(id) => {
          apply(gapTarget ? { type: "add", id, w: sizeForGap(id, gapTarget), index: indexAt(packed, gapTarget) } : { type: "add", id });
          setCatalogOpen(false);
          setGapTarget(null);
        }}
        onDragStart={startCatalogDrag}
      />
      <AnimatePresence>
        {dragPreview && (
          <motion.div
            key="drag-preview"
            aria-hidden="true"
            initial={{ opacity: 0, scale: 0.92, x: dragPreview.x, y: dragPreview.y }}
            animate={{ opacity: 1, scale: 1, x: dragPreview.x, y: dragPreview.y }}
            exit={{ opacity: 0, scale: 0.92 }}
            transition={{ x: { duration: 0 }, y: { duration: 0 }, default: spring }}
            className="pointer-events-none fixed top-0 left-0 z-(--z-drag) -translate-x-1/2 -translate-y-1/2"
          >
            <div className="grid h-widget-preview w-widget-drag overflow-hidden rounded-lg border bg-card shadow-widget-lift">
              <WidgetMiniature id={dragPreview.id} />
              <span className="border-t px-3 py-1.5 text-xs font-medium">{widgetLabels[dragPreview.id]}</span>
            </div>
          </motion.div>
        )}
      </AnimatePresence>
      <AnimatePresence>
        {ghost && (
          <motion.div
            key={`ghost-${ghost.id}`}
            aria-hidden="true"
            initial={{ opacity: 1, scale: 1, x: ghost.x, y: ghost.y, width: ghost.width, height: ghost.height }}
            animate={{ opacity: 0, scale: 0.9, x: ghost.x, y: ghost.y + 12, width: ghost.width, height: ghost.height }}
            transition={{ duration: 0.25, ease: [0.4, 0, 0.2, 1] }}
            onAnimationComplete={() => setGhost(null)}
            className="pointer-events-none fixed top-0 left-0 z-(--z-popover)"
          >
            <Card className="h-full gap-3 py-5 shadow-widget-edit">
              <CardHeader className="px-5">
                <h2 className="text-section-title">{widgetLabels[ghost.id]}</h2>
              </CardHeader>
            </Card>
          </motion.div>
        )}
      </AnimatePresence>
      <p role="status" className="text-sm text-muted-foreground">
        {status}
      </p>
      {saveFailed && (
        <Alert variant="destructive">
          <AlertDescription>배치를 저장하지 못했습니다. 편집 중인 배치를 그대로 두었으니 다시 저장해 주세요.</AlertDescription>
        </Alert>
      )}
    </div>
    </TooltipProvider>
  );
};
