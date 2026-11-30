/**
 * 운영 현황 개요 위젯 배치. 계정별로 서버에 저장한다(PUT /api/me/settings widgetLayout, contracts/notifications.md — 서버는 형식만 검사).
 * 이 파일은 격자 라이브러리를 가져오지 않는 순수 함수만 둔다(시험·지연 로딩용).
 *
 * 빈칸 없는 격자(사용자 11/30·12/01 승인):
 * - 기준 칸 1x1 = 기준 6열 중 1열 × 한 줄(카드 한 장 높이). 위젯 크기는 1x1 · 2x1 · 한 줄 전체(가로 전체 x1) 세 가지, 높이는 늘 한 줄.
 * - 위치는 "읽는 순서 + 크기"로만 정한다: 순서대로 왼쪽→오른쪽으로 채우고, 줄 끝에 안 들어가면 다음 줄로(글자 줄 바꿈 방식).
 *   그래서 위젯이 열 중간에 떠 있는 일이 없고, 지우거나 옮기면 뒤 위젯들이 앞으로 당겨 채운다.
 * - 줄 끝에 크기가 안 맞아 남는 칸만 빈칸이 된다 → 편집 중 빈칸을 보여 주고, 그 칸에 들어가는 크기의 위젯을 추가해 채운다.
 * - 저장은 기준 6열로 채운 위치(x, y, w, h=1). 폭이 좁아 4열이 되어도 같은 순서·크기로 다시 채운다(한 줄 전체는 그 폭 전체).
 * - 저장 형식 v3 = { version: 3, items: [{i, x, y, w, h}] } (w = 1 | 2 | 6). 서버 검사 범위(version 1~99, w·h 1~99) 안이라 API·DB 변경 없음.
 */
import { getStored } from "@/lib/storage";

export const widgetIds = ["flow", "recent", "trend", "active", "queue", "collect", "storage", "anomaly", "unavailable"] as const;
export type WidgetId = (typeof widgetIds)[number];
/** 위젯 이름. anomaly·unavailable(1x1 타일 전용)은 판정 추이 표의 기존 열 이름을 그대로 쓴다. */
export const widgetLabels: Record<WidgetId, string> = {
  flow: "단계 흐름",
  recent: "최근 판정",
  trend: "판정 추이",
  active: "룰·모델 작동 상태",
  queue: "큐 적체",
  collect: "수집 요약",
  storage: "저장공간",
  anomaly: "이상 신호",
  unavailable: "정상 여부 미확인",
};

/** 기준 열 수(저장 좌표 기준). 화면 폭이 좁으면 COMPACT_COLUMNS로 다시 채운다. */
export const GRID_COLUMNS = 6;
export const COMPACT_COLUMNS = 4;
/** 크기 = 가로 칸 수. FULL은 "한 줄 전체"(기준 6열, 좁은 격자에서는 그 격자 폭 전체). */
export const FULL = GRID_COLUMNS;
export type WidgetSize = 1 | 2 | typeof FULL;
export const sizeLabels: Record<WidgetSize, string> = { 1: "1x1", 2: "2x1", [FULL]: "한 줄" };
/** 위젯별 지원 크기(작은 것부터). 크기마다 보이는 내용이 다르다(OverviewWidgets). */
export const widgetSizeOptions: Record<WidgetId, readonly WidgetSize[]> = {
  flow: [1, 2],
  recent: [2],
  trend: [1, 2, FULL],
  active: [1, 2],
  queue: [1, 2],
  collect: [1, 2],
  storage: [1, 2],
  anomaly: [1],
  unavailable: [1],
};
/** 위젯 추가 목록에서 넣을 때의 크기. */
export const defaultWidgetSize: Record<WidgetId, WidgetSize> = {
  flow: 2, recent: 2, trend: 2, active: 2, queue: 1, collect: 2, storage: 2, anomaly: 1, unavailable: 1,
};

export type WidgetPlacement = { i: WidgetId; x: number; y: number; w: number; h: number };
type Entry = { i: WidgetId; w: WidgetSize };

/** 격자 열 수에서의 실제 가로 칸 수. */
export const spanIn = (w: number, cols: number) => (w >= FULL ? cols : Math.min(w, cols));

/** 순서대로 왼쪽→오른쪽 채우기(줄 끝에 안 들어가면 다음 줄). */
export const packLayout = (entries: readonly Entry[], cols = GRID_COLUMNS): WidgetPlacement[] => {
  let pos = 0;
  return entries.map(({ i, w }) => {
    const span = spanIn(w, cols);
    let x = pos % cols;
    let y = Math.floor(pos / cols);
    if (x + span > cols) {
      y += 1;
      x = 0;
    }
    pos = y * cols + x + span;
    return { i, x, y, w: span, h: 1 };
  });
};

const byPosition = (a: WidgetPlacement, b: WidgetPlacement) => a.y - b.y || a.x - b.x;
/** 읽는 순서(위→아래, 왼쪽→오른쪽). 좁은 화면 한 줄 배치·키보드 앞/뒤 이동 기준. */
export const readingOrder = (layout: readonly WidgetPlacement[]) => [...layout].sort(byPosition).map((item) => item.i);

const isWidgetId = (value: unknown): value is WidgetId => typeof value === "string" && (widgetIds as readonly string[]).includes(value);
/** 저장된 가로 칸 수를 그 위젯이 지원하는 크기로: 6 이상이고 한 줄을 지원하면 한 줄, 아니면 넘지 않는 가장 큰 크기(없으면 가장 작은 크기). */
export const fitSize = (id: WidgetId, w: number): WidgetSize => {
  const options = widgetSizeOptions[id];
  if (w >= FULL && options.includes(FULL)) return FULL;
  return [...options].reverse().find((size) => size !== FULL && size <= w) ?? options[0];
};
const entriesOf = (layout: readonly WidgetPlacement[]): Entry[] => [...layout].sort(byPosition).map((item) => ({ i: item.i, w: fitSize(item.i, item.w) }));
/** 저장·편집 배치를 기준 6열로 다시 채운다. */
export const normalizeLayout = (layout: readonly WidgetPlacement[]) => packLayout(entriesOf(layout));
/** 화면 격자(cols열)에서의 위치. */
export const layoutForColumns = (layout: readonly WidgetPlacement[], cols: number) => packLayout(entriesOf(layout), cols);

export type GridGap = { x: number; y: number; w: number };
/** 빈칸: 채운 배치에서 줄마다 위젯이 없는 연속 칸(마지막 줄 끝 포함). */
export const layoutGaps = (packed: readonly WidgetPlacement[], cols: number): GridGap[] => {
  const rows = packed.reduce((max, item) => Math.max(max, item.y + 1), 0);
  const gaps: GridGap[] = [];
  for (let y = 0; y < rows; y += 1) {
    let start = -1;
    for (let x = 0; x <= cols; x += 1) {
      const used = x < cols && packed.some((item) => item.y === y && x >= item.x && x < item.x + item.w);
      if (!used && x < cols && start < 0) start = x;
      if ((used || x === cols) && start >= 0) {
        gaps.push({ x: start, y, w: x - start });
        start = -1;
      }
    }
  }
  return gaps;
};
/** 빈칸 앞에 놓인 위젯 수 = 그 빈칸에 새 위젯을 넣을 순서 위치. */
export const indexAt = (packed: readonly WidgetPlacement[], at: { x: number; y: number }) =>
  packed.filter((item) => item.y < at.y || (item.y === at.y && item.x < at.x)).length;

/**
 * 기본 배치(6열·4열 모두 빈칸 없음): 판정 추이 한 줄 → 이상 신호·큐 적체 1x1 + 단계 흐름·최근 판정 2x1 → 수집·저장공간·현재 운영 2x1.
 * 4열에서는 [판정 추이] [1·1·2] [2·2] [2·2]. "정상 여부 미확인" 타일은 목록에 남겨 둔다(빈칸 채우기용).
 */
export const defaultWidgetLayout: readonly WidgetPlacement[] = packLayout([
  { i: "trend", w: FULL },
  { i: "anomaly", w: 1 },
  { i: "queue", w: 1 },
  { i: "flow", w: 2 },
  { i: "recent", w: 2 },
  { i: "collect", w: 2 },
  { i: "storage", w: 2 },
  { i: "active", w: 2 },
]);

/** 저장값·격자 결과 검증: 알 수 없는 위젯·잘못된 수치 제거, 중복 제거, 지원 크기로 맞춤, 다시 채움. 배열이 아니면 null. */
export const sanitizeLayout = (value: unknown): WidgetPlacement[] | null => {
  if (!Array.isArray(value)) return null;
  const seen = new Set<WidgetId>();
  const result: WidgetPlacement[] = [];
  for (const entry of value) {
    if (!entry || typeof entry !== "object") continue;
    const item = entry as Record<string, unknown>;
    if (!isWidgetId(item.i) || seen.has(item.i)) continue;
    if (!["x", "y", "w", "h"].every((key) => typeof item[key] === "number" && Number.isFinite(item[key]))) continue;
    seen.add(item.i);
    result.push({ i: item.i, x: Math.max(0, Math.round(item.x as number)), y: Math.max(0, Math.round(item.y as number)), w: Math.round(item.w as number), h: 1 });
  }
  return normalizeLayout(result);
};

export const availableWidgets = (layout: readonly WidgetPlacement[]) => widgetIds.filter((id) => !layout.some((item) => item.i === id));

export type LayoutAction =
  | { type: "move"; id: WidgetId; direction: -1 | 1 }
  | { type: "remove"; id: WidgetId }
  | { type: "add"; id: WidgetId; index?: number; w?: WidgetSize }
  | { type: "resize"; id: WidgetId; w: WidgetSize }
  /** 격자 라이브러리 결과(화면 열 수 좌표): 순서만 읽고 크기는 지금 배치 것을 쓴다. */
  | { type: "change"; layout: readonly { i: string; x: number; y: number }[] }
  | { type: "reset" };

/** 편집 중 배치 변경. 바뀌지 않으면 같은 배열을 돌려준다. */
export const layoutReducer = (layout: readonly WidgetPlacement[], action: LayoutAction): readonly WidgetPlacement[] => {
  const entries = entriesOf(layout);
  const keepIfSame = (next: WidgetPlacement[]) => (sameLayout(next, layout) ? layout : next);
  switch (action.type) {
    case "move": {
      const from = entries.findIndex((entry) => entry.i === action.id);
      const to = from + action.direction;
      if (from < 0 || to < 0 || to >= entries.length) return layout;
      [entries[from], entries[to]] = [entries[to], entries[from]];
      return keepIfSame(packLayout(entries));
    }
    case "remove":
      return layout.some((item) => item.i === action.id) ? packLayout(entries.filter((entry) => entry.i !== action.id)) : layout;
    case "add": {
      if (layout.some((item) => item.i === action.id)) return layout;
      const w = action.w && widgetSizeOptions[action.id].includes(action.w) ? action.w : defaultWidgetSize[action.id];
      const index = Math.max(0, Math.min(entries.length, action.index ?? entries.length));
      entries.splice(index, 0, { i: action.id, w });
      return packLayout(entries);
    }
    case "resize": {
      const entry = entries.find((item) => item.i === action.id);
      if (!entry || !widgetSizeOptions[action.id].includes(action.w) || entry.w === action.w) return layout;
      entry.w = action.w;
      return packLayout(entries);
    }
    case "change": {
      const order = [...action.layout].sort((a, b) => a.y - b.y || a.x - b.x).map((item) => item.i);
      const next = order.flatMap((id) => entries.filter((entry) => entry.i === id));
      if (next.length !== entries.length) return layout;
      return keepIfSame(packLayout(next));
    }
    case "reset":
      return defaultWidgetLayout.map((item) => ({ ...item }));
  }
};

const key = (layout: readonly WidgetPlacement[]) =>
  [...layout].sort((a, b) => a.i.localeCompare(b.i)).map((item) => `${item.i}:${item.x},${item.y},${item.w},${item.h}`).join("|");
export const sameLayout = (a: readonly WidgetPlacement[], b: readonly WidgetPlacement[]) => key(a) === key(b);

/**
 * 저장 형식 v3(빈칸 없는 격자). 읽기 호환:
 * - v1(순서 배열): 그 순서대로 위젯별 추가 크기로 채움
 * - v2(6열 · 72px 줄, 위젯 2x3 등): 위치 순서 그대로, 가로 칸 수를 지원 크기로 맞추고(2 → 2x1, 6 이상 → 한 줄 또는 2x1) 높이는 한 줄로 바꿔 다시 채움
 * - v3: 다시 채움(형식 검사만)
 * 다시 저장하면 v3로 바뀐다. 옛 화면이 v3를 읽으면 버전이 달라 기본 배치로 보인다(한 번에 배포하면 문제없음).
 */
export const LAYOUT_VERSION = 3;
export const parseStoredLayout = (value: unknown): WidgetPlacement[] | null => {
  if (Array.isArray(value)) {
    const ids = [...new Set(value.filter(isWidgetId))];
    if (!ids.length && value.length) return null;
    return packLayout(ids.map((id) => ({ i: id, w: defaultWidgetSize[id] })));
  }
  if (!value || typeof value !== "object") return null;
  const version = (value as Record<string, unknown>).version;
  if (version !== 2 && version !== LAYOUT_VERSION) return null;
  return sanitizeLayout((value as Record<string, unknown>).items);
};

/**
 * 서버 저장 전 브라우저 저장소 배치(옛 키, 한 번만 옮김): 서버에 배치가 없고 이 값이 유효하면 화면이 이 배치를 쓰고 서버에 저장한 뒤 지운다.
 */
export const legacyLayoutKey = (accountId: string) => `esb_operations_widgets_${accountId}`;
export const readLegacyLayout = (accountId: string) => (accountId ? parseStoredLayout(getStored<unknown>(legacyLayoutKey(accountId), null)) : null);
export const removeLegacyLayout = (accountId: string) => {
  try {
    window.localStorage.removeItem(legacyLayoutKey(accountId));
  } catch {
    // 저장소를 쓸 수 없으면 다음에 다시 시도한다(서버 배치가 있으면 옛 값은 쓰지 않는다).
  }
};

/** 서버 저장 문서(v3). */
export const serializeLayout = (layout: readonly WidgetPlacement[]) => ({
  version: LAYOUT_VERSION,
  items: normalizeLayout(layout).map(({ i, x, y, w, h }) => ({ i, x, y, w, h })),
});

/** 저장 결과 문구(와이어프레임 widgets-save). */
export const savedLayoutMessage = (role: "admin" | "user", count: number) =>
  `배치 저장됨 · ${role === "admin" ? "관리자" : "일반 사용자"} 계정 · 위젯 ${count}개`;
export const cancelledLayoutMessage = "편집 취소 · 이전 배치 유지";
