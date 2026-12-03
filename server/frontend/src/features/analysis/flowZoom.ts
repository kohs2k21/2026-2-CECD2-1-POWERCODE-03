/**
 * Process Flow 확대·축소(트리·그래프 보기 공용, analysis-ui.md Process Flow 확대·축소).
 * - 단추: 30%~200%, 한 번에 10%p. 지금 배율이 10% 눈금 사이(맞춤 배율 등)면 다음 눈금으로 간다(예: 73% → +는 80%, −는 70%).
 * - 맞춤(처음 열 때·전체 보기): 흐름 전체가 상자에 들어오는 배율, 100%보다 키우지 않고 10%보다 줄이지 않는다.
 *   10%까지 줄여도 넘치면 스크롤로 본다. 단추 범위(30%)보다 작을 수 있다 — 그때 축소 단추는 꺼진다.
 */
export const FLOW_ZOOM = { min: 0.3, max: 2, step: 0.1, fitMin: 0.1, fitMax: 1 } as const;

const pct = (zoom: number) => Math.round(zoom * 100);

/** 단추 한 번 뒤 배율. 한계에 있어 더 갈 수 없으면 null(단추를 끈다). */
export const stepZoom = (current: number, direction: 1 | -1): number | null => {
  if (!Number.isFinite(current)) return null;
  const now = pct(current);
  const step = pct(FLOW_ZOOM.step);
  if (direction > 0) {
    const max = pct(FLOW_ZOOM.max);
    return now >= max ? null : Math.min(max, (Math.floor(now / step) + 1) * step) / 100;
  }
  const min = pct(FLOW_ZOOM.min);
  return now <= min ? null : Math.max(min, (Math.ceil(now / step) - 1) * step) / 100;
};

/** 맞춤 배율: 보일 자리(상자 안쪽에서 여백을 뺀 크기)에 내용(배율 100% 크기)이 다 들어오는 배율. 0.01 단위로 내림. */
export const fitZoom = (room: { width: number; height: number }, content: { width: number; height: number }): number => {
  // 잴 수 없는 값(0·NaN·Infinity)이면 100%(처음 그린 그대로).
  const sizes = [room.width, room.height, content.width, content.height];
  if (!sizes.every(Number.isFinite) || !(content.width > 0) || !(content.height > 0)) return FLOW_ZOOM.fitMax;
  const raw = Math.min(FLOW_ZOOM.fitMax, Math.max(0, room.width) / content.width, Math.max(0, room.height) / content.height);
  return Math.max(FLOW_ZOOM.fitMin, Math.floor(raw * 100 + 1e-6) / 100);
};

/** 화면 표시 배율(예: 80%). */
export const zoomText = (zoom: number) => `${pct(zoom)}%`;
