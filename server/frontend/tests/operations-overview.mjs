import assert from "node:assert/strict";
import React from "react";
import { act, create } from "react-test-renderer";

globalThis.IS_REACT_ACT_ENVIRONMENT = true;
globalThis.React = React;
await import("react-hot-toast");
const storage = new Map();
let storageBroken = false;
globalThis.window = {
  location: { origin: "http://local.test" },
  localStorage: {
    getItem: (key) => {
      if (storageBroken) throw new Error("blocked");
      return storage.get(key) ?? null;
    },
    setItem: (key, value) => {
      if (storageBroken) throw new Error("blocked");
      storage.set(key, value);
    },
    removeItem: (key) => storage.delete(key),
  },
  addEventListener() {},
  removeEventListener() {},
  setTimeout,
  clearTimeout,
};
// Radix RadioGroup·Recharts 효과용 최소 대역(포털 body 없음).
globalThis.HTMLFormElement = class {};
globalThis.document = { addEventListener() {}, removeEventListener() {} };
globalThis.ResizeObserver = class { observe() {} unobserve() {} disconnect() {} };

const layout = await import("../src/features/operations/data/widgetLayout.ts");
const reads = await import("../src/features/operations/data/operationsReads.ts");
const { parseOperationsOverview, operationsReadUnavailable } = await import("../src/features/operations/data/operations.ts");
const { percentText, durationText } = await import("../src/features/operations/format.ts");
const { HttpError } = await import("../src/services/api/client.ts");

// 1) 위젯 격자(빈칸 없는 격자, 사용자 11/30·12/01): 6열 · 한 줄 단위, 위치 = 읽는 순서 + 크기(1 · 2 · 한 줄), 줄 바꿈 채우기.
const { layoutReducer, defaultWidgetLayout, availableWidgets, sanitizeLayout, packLayout, layoutForColumns, layoutGaps, indexAt, readingOrder, parseStoredLayout, sameLayout,
  widgetSizeOptions, widgetLabels, fitSize, GRID_COLUMNS, COMPACT_COLUMNS, FULL } = layout;
const at = (items, id) => items.find((item) => item.i === id);
const noOverlap = (items) => items.every((a) => items.every((b) => a === b || a.y !== b.y || a.x + a.w <= b.x || b.x + b.w <= a.x));
const inBounds = (items, cols = GRID_COLUMNS) => items.every((item) => item.x >= 0 && item.x + item.w <= cols && item.y >= 0 && item.h === 1);
assert.equal(widgetLabels.active, "룰·모델 작동 상태", "renamed widget (user 12/01)");
assert.deepEqual(readingOrder(defaultWidgetLayout), ["trend", "anomaly", "queue", "flow", "recent", "collect", "storage", "active"]);
assert.deepEqual(availableWidgets(defaultWidgetLayout), ["unavailable"], "one tile is left in the catalog to fill gaps");
assert.deepEqual(at(defaultWidgetLayout, "trend"), { i: "trend", x: 0, y: 0, w: FULL, h: 1 }, "trend takes the whole first row");
assert(noOverlap(defaultWidgetLayout) && inBounds(defaultWidgetLayout));
// 기본 배치는 6열·4열 모두 빈칸 없음.
for (const cols of [GRID_COLUMNS, COMPACT_COLUMNS]) {
  const packedDefault = layoutForColumns(defaultWidgetLayout, cols);
  assert.deepEqual(layoutGaps(packedDefault, cols), [], `default layout has no gaps at ${cols} columns`);
  assert(noOverlap(packedDefault) && inBounds(packedDefault, cols));
  assert.equal(at(packedDefault, "trend").w, cols, "a full-row widget spans the grid width");
}
// 줄 바꿈 채우기: 줄 끝에 안 들어가는 위젯은 다음 줄 처음으로(열 중간에 뜨지 않음), 남는 칸이 빈칸.
const packed = packLayout([{ i: "anomaly", w: 1 }, { i: "flow", w: 2 }, { i: "recent", w: 2 }, { i: "collect", w: 2 }, { i: "queue", w: 1 }]);
assert.deepEqual(packed.map(({ i, x, y }) => [i, x, y]), [["anomaly", 0, 0], ["flow", 1, 0], ["recent", 3, 0], ["collect", 0, 1], ["queue", 2, 1]]);
assert.deepEqual(layoutGaps(packed, GRID_COLUMNS), [{ x: 5, y: 0, w: 1 }, { x: 3, y: 1, w: 3 }], "gaps are the cells left at row ends");
assert.equal(indexAt(packed, { x: 5, y: 0 }), 3, "insertion index of a gap = widgets before it");
// 지원 크기로 맞춤: 6 이상 → 한 줄(지원할 때), 아니면 넘지 않는 가장 큰 크기, 그것도 없으면 가장 작은 크기.
assert.equal(fitSize("trend", 9), FULL);
assert.equal(fitSize("flow", 6), 2, "flow has no full-row size");
assert.equal(fitSize("recent", 1), 2, "recent has only 2x1");
assert.equal(fitSize("anomaly", 2), 1);
assert.deepEqual(widgetSizeOptions.trend, [1, 2, FULL]);
// 검증: 모르는 위젯·잘못된 수치·중복 제거, 높이는 늘 한 줄, 다시 채움.
assert.deepEqual(sanitizeLayout([{ i: "bogus", x: 0, y: 0, w: 2, h: 2 }, { i: "flow", x: "0", y: 0, w: 2, h: 3 }, { i: "queue", x: 3, y: 4, w: 2, h: 3 }, { i: "queue", x: 2, y: 0, w: 2, h: 3 }]),
  [{ i: "queue", x: 0, y: 0, w: 2, h: 1 }], "unknown, malformed and duplicate entries are dropped and the rest repacked");
assert.equal(sanitizeLayout({ flow: true }), null);
// 제거·추가: 지우면 뒤 위젯이 당겨 채우고, 추가는 끝 또는 빈칸 자리(순서 위치)·그 칸 크기로.
const removed = layoutReducer(defaultWidgetLayout, { type: "remove", id: "active" });
assert.deepEqual(layoutGaps(removed, GRID_COLUMNS), [{ x: 4, y: 2, w: 2 }], "removing the last 2x1 leaves a 2-cell gap");
const filled = layoutReducer(layoutReducer(removed, { type: "add", id: "unavailable", index: indexAt(removed, { x: 4, y: 2 }), w: 1 }), { type: "add", id: "active", index: 8, w: 1 });
assert.deepEqual(layoutGaps(filled, GRID_COLUMNS), [], "two 1x1 tiles fill the gap");
assert.deepEqual([at(filled, "unavailable").x, at(filled, "active").x, at(filled, "active").w], [4, 5, 1]);
const middle = layoutReducer(defaultWidgetLayout, { type: "remove", id: "flow" });
assert.deepEqual(readingOrder(middle).slice(2, 4), ["queue", "recent"], "later widgets move up in order");
assert.equal(layoutReducer(filled, { type: "add", id: "trend" }), filled, "no duplicates");
assert.equal(at(layoutReducer(removed, { type: "add", id: "active", w: FULL }), "active").w, 2, "unsupported size falls back to the default size");
// 크기 바꾸기: 지원 크기만, 바뀌면 다시 채움.
const resized = layoutReducer(defaultWidgetLayout, { type: "resize", id: "trend", w: 2 });
assert.deepEqual([at(resized, "trend").w, at(resized, "anomaly").x, at(resized, "anomaly").y], [2, 2, 0], "following widgets flow into the freed row");
assert.equal(layoutReducer(defaultWidgetLayout, { type: "resize", id: "recent", w: 1 }), defaultWidgetLayout, "unsupported size is ignored");
assert.equal(layoutReducer(defaultWidgetLayout, { type: "resize", id: "trend", w: FULL }), defaultWidgetLayout, "same size is not a change");
// 키보드 대안: 읽는 순서의 이웃과 자리 바꾸기, 양 끝은 변화 없음.
const moved = layoutReducer(defaultWidgetLayout, { type: "move", id: "recent", direction: -1 });
assert.deepEqual(readingOrder(moved).slice(3, 5), ["recent", "flow"]);
assert.equal(layoutReducer(defaultWidgetLayout, { type: "move", id: "trend", direction: -1 }), defaultWidgetLayout, "first cannot move forward");
assert.equal(layoutReducer(defaultWidgetLayout, { type: "move", id: "active", direction: 1 }), defaultWidgetLayout, "last cannot move back");
// 격자 라이브러리 결과(change, 화면 열 수 좌표): 순서만 읽고 크기는 지금 배치 것, 같은 순서면 같은 배열(편집 초안 갱신 반복 방지).
assert.equal(layoutReducer(defaultWidgetLayout, { type: "change", layout: layoutForColumns(defaultWidgetLayout, COMPACT_COLUMNS) }), defaultWidgetLayout, "4-column positions of the same order are not a change");
const dragged = layoutReducer(defaultWidgetLayout, { type: "change", layout: [
  { i: "trend", x: 0, y: 1 }, { i: "anomaly", x: 0, y: 0 }, { i: "queue", x: 1, y: 0 }, { i: "flow", x: 2, y: 0 }, { i: "recent", x: 4, y: 0 },
  { i: "collect", x: 0, y: 2 }, { i: "storage", x: 2, y: 2 }, { i: "active", x: 4, y: 2 }] });
assert.deepEqual(readingOrder(dragged), ["anomaly", "queue", "flow", "recent", "trend", "collect", "storage", "active"], "drag reorders by reading order");
assert.equal(at(dragged, "trend").w, FULL, "sizes come from the current layout, not the library");
assert.deepEqual(dragged.map((item) => item.i), readingOrder(dragged), "array order equals reading order");
assert.equal(layoutReducer(dragged, { type: "change", layout: [{ i: "anomaly", x: 0, y: 0 }] }), dragged, "a partial library layout is ignored");
assert(sameLayout(layoutReducer(dragged, { type: "reset" }), defaultWidgetLayout));
// 저장 형식 읽기: v1(순서 배열)은 위젯별 추가 크기로, v2(6열 · 72px 줄)는 위치 순서 그대로 지원 크기·한 줄 높이로, v3는 다시 채움. 그 밖은 null(기본 배치).
assert.deepEqual(readingOrder(parseStoredLayout(["queue", "flow", "bogus", "queue"])), ["queue", "flow"], "v1 order-only format is migrated");
assert.deepEqual(parseStoredLayout(["queue", "flow"]).map((item) => item.w), [1, 2]);
assert.equal(parseStoredLayout(["bogus"]), null);
assert.equal(parseStoredLayout({ items: [] }), null, "unversioned object falls back to default");
assert.equal(parseStoredLayout({ version: 4, items: [] }), null, "unknown version falls back to default");
assert.equal(parseStoredLayout("flow"), null);
const v2 = parseStoredLayout({ version: 2, items: [
  { i: "flow", x: 0, y: 0, w: 2, h: 3 }, { i: "recent", x: 2, y: 0, w: 2, h: 3 }, { i: "trend", x: 4, y: 0, w: 6, h: 3 },
  { i: "active", x: 0, y: 3, w: 3, h: 3 }, { i: "storage", x: 0, y: 6, w: 2, h: 3 }] });
assert.deepEqual(v2.map(({ i, x, y, w, h }) => [i, x, y, w, h]),
  [["flow", 0, 0, 2, 1], ["recent", 2, 0, 2, 1], ["trend", 0, 1, FULL, 1], ["active", 0, 2, 2, 1], ["storage", 2, 2, 2, 1]], "v2 keeps the reading order, fits sizes and repacks");
assert.equal(parseStoredLayout(null), null, "no stored layout → default");

// 2) 서버 저장 문서(v3): 직렬화 → 읽기 왕복(기준 6열 좌표), 서버 값도 읽을 때 위젯 이름·크기를 다시 적용한다.
const doc = layout.serializeLayout(layoutForColumns(resized, COMPACT_COLUMNS));
assert.equal(doc.version, 3);
assert(sameLayout(parseStoredLayout(doc), resized), "4-column positions are saved as 6-column positions");
assert.deepEqual(Object.keys(doc.items[0]).sort(), ["h", "i", "w", "x", "y"], "only placement fields are sent");
assert.deepEqual(parseStoredLayout({ version: 3, items: [{ i: "bogus", x: 0, y: 0, w: 2, h: 1 }, { i: "flow", x: 3, y: 2, w: 1, h: 4 }] }),
  [{ i: "flow", x: 0, y: 0, w: 1, h: 1 }], "unknown widgets dropped, stored values repacked");

// 2b) 화면 규칙(순수 함수): 연결 상태 판단, 흔들림 각도, 휠 확대·축소 한계, 판정 추이 기간 넓히기.
{
  const { connectionOf, wiggleClass, gapSizes } = await import("../src/features/operations/components/OverviewTab.tsx");
  const { HttpError: Http } = await import("../src/services/api/client.ts");
  assert.deepEqual(connectionOf({ isPending: true, isError: false, error: null }, "unknown"), { state: "checking", label: "서버 연결 확인 중" });
  assert.deepEqual(connectionOf({ data: {}, isPending: false, isError: false, error: null }, "fresh"), { state: "connected", label: "서버 연결됨" });
  assert.deepEqual(connectionOf({ data: {}, isPending: false, isError: false, error: null }, "stale"), { state: "stale", label: "운영 관측 오래됨" });
  assert.deepEqual(connectionOf({ data: {}, isPending: false, isError: false, error: null }, "unknown"), { state: "checking", label: "운영 상태 확인 불가" });
  assert.deepEqual(connectionOf({ isPending: false, isError: true, error: new TypeError("Failed to fetch") }, "unknown"), { state: "down", label: "서버 연결 끊김" }, "network failure never shows the raw message");
  assert.deepEqual(connectionOf({ data: {}, isPending: false, isError: true, error: new Http("x", 503, "operations_storage_unavailable") }, "fresh"), { state: "down", label: "운영 관측 조회 실패" }, "server error answer");
  assert.deepEqual(connectionOf({ isPending: false, isError: true, error: new Error("운영 관측 응답을 확인할 수 없습니다.") }, "unknown"), { state: "down", label: "운영 관측 조회 실패" },
    "a malformed answer is a failed read, not a lost connection (only fetch TypeError is)");
  // 빈칸 '+'의 접근성 이름: 들어갈 수 있는 크기들(3칸 빈칸은 2x1·1x1, 4열의 한 줄 빈칸은 한 줄까지).
  assert.deepEqual(gapSizes({ x: 3, y: 1, w: 3 }, GRID_COLUMNS), [2, 1]);
  assert.deepEqual(gapSizes({ x: 0, y: 1, w: 1 }, GRID_COLUMNS), [1]);
  assert.deepEqual(gapSizes({ x: 0, y: 1, w: 4 }, COMPACT_COLUMNS), [FULL, 2, 1]);
  // 흔들림 각도: 칸 수에 반비례(1x1 0.25° 기준) — 카드 끝 이동이 크기와 상관없이 비슷하다.
  assert.deepEqual([wiggleClass(1), wiggleClass(2), wiggleClass(FULL)], ["[--wiggle-angle:0.25deg]", "[--wiggle-angle:0.12deg]", "[--wiggle-angle:0.04deg]"]);
  const { zoomSpan, ZOOM_IN, nextView, startView } = await import("../src/features/operations/components/OverviewVisuals.tsx");
  assert.equal(ZOOM_IN, 0.7);
  assert.equal(zoomSpan(24, ZOOM_IN, 4, 24), 17, "zoom in by 0.7");
  assert.equal(zoomSpan(4, ZOOM_IN, 4, 24), 4, "cannot zoom in past the minimum (wheel goes to the page)");
  assert.equal(zoomSpan(24, 1 / ZOOM_IN, 4, 24), 24, "cannot zoom out past the loaded range");
  assert.equal(zoomSpan(3, ZOOM_IN, 7, 3), 3, "minimum never exceeds the data");
  // 자료 길이가 바뀐 뒤의 구간: 크기 전환(2x1 3일 → 한 줄, 3일 자리표시 뒤 30일 도착)은 기본 30일 구간 — 3일 구간을 뒤로 옮기지 않는다.
  assert.deepEqual(startView(30, 30), [0, 30]);
  assert.deepEqual(nextView([0, 3], 3, 30, 30, null), [0, 30], "size switch: whole 3-day view becomes the default 30-day view");
  assert.deepEqual(nextView([0, 30], 30, 45, 30, 43), [2, 45], "a pending widen applies its span at the end");
  assert.deepEqual(nextView([10, 20], 30, 45, 30, null), [25, 35], "a zoomed view keeps the same days when older days are prepended");
  assert.deepEqual(nextView([0, 30], 30, 3, 30, null), [0, 3], "shrinking data resets to the default view");
  const { TREND_WIDE, widenDays, rangeUntilText } = await import("../src/features/operations/components/OverviewWidgets.tsx");
  // 수집 구간 합계 끝 표기: 마지막 칸 시작 + 1시간, 선택 첫 칸과 날짜가 다르면 끝에도 월/일(자정을 넘는 구간·24칸 전체).
  {
    const two = (n) => String(n).padStart(2, "0");
    const local = (y, m, d, h) => new Date(y, m - 1, d, h).toISOString();
    assert.equal(rangeUntilText(local(2026, 11, 30, 9), local(2026, 11, 30, 12)), "13:00", "same day → time only");
    assert.equal(rangeUntilText(local(2026, 11, 30, 22), local(2026, 12, 1, 0)), "12/01 01:00", "crossing midnight shows the date");
    assert.equal(rangeUntilText(local(2026, 11, 30, 2), local(2026, 12, 1, 1)), "12/01 02:00", "24 cells → next day");
    assert.equal(rangeUntilText(local(2026, 11, 30, 22), local(2026, 11, 30, 23)), `12/01 ${two(0)}:00`, "the last cell ending at midnight is the next day");
  }
  assert.deepEqual(TREND_WIDE, { initial: 30, min: 7, max: 90 });
  assert.deepEqual([widenDays(30), widenDays(45), widenDays(68), widenDays(90)], [45, 68, 90, 90], "widening loads 1.5x more days up to the API limit");
}

// 3) 응답 파서: 명시 필드만 복사, 잘못된 값은 null, 필수 누락은 실패.
const overview = parseOperationsOverview({ observedAt: "2026-11-03T01:00:00.000Z", maxAgeMs: 60000, stages: {},
  activeConfiguration: { configVersionId: "cfg", sourceId: "src", ruleCount: 2, ruleSeverityCounts: { warning: 1, critical: -1, secret: 3 },
    models: [{ modelKey: "iforest", adapterName: "sklearn-iforest", path: "/models/x" }, { bad: true }], token: "x" } });
assert.deepEqual(overview.activeConfiguration, { configVersionId: "cfg", sourceId: "src", ruleCount: 2, ruleSeverityCounts: { warning: 1 },
  models: [{ modelKey: "iforest", methodName: null, frame: null, adapterName: "sklearn-iforest" }] }, "label fields absent → null (old server)");
assert.equal(parseOperationsOverview({ observedAt: "2026-11-03T01:00:00Z", maxAgeMs: 1, activeConfiguration: null }).activeConfiguration, null);
assert.equal("activeConfiguration" in parseOperationsOverview({ observedAt: "2026-11-03T01:00:00Z", maxAgeMs: 1 }), false);
// 구성 없이(v04) 운영되는 룰 세트·활성 모델 집합 버전: 명시 필드만, 잘못된 버전·모델은 버린다.
const v04Overview = parseOperationsOverview({ observedAt: "2026-11-03T01:00:00Z", maxAgeMs: 1, activeConfiguration: null,
  operationalState: { ruleSetRevision: 1, activeModelSetRevision: -1, models: [{ modelKey: "iforest", configVersionId: "c" }, { modelKey: "" }], extra: 1 } });
assert.deepEqual(v04Overview.operationalState, { ruleSetRevision: 1, models: [{ modelKey: "iforest", methodName: null, frame: null }] });
// 모델 이름표 추가 필드(operations-ui.md methodName·frame): 형식이 맞을 때만, 모르는 틀 값은 null.
assert.deepEqual(parseOperationsOverview({ observedAt: "2026-11-03T01:00:00Z", maxAgeMs: 1, activeConfiguration: null,
  operationalState: { ruleSetRevision: 1, models: [{ modelKey: "iforest", methodName: "Isolation Forest", frame: "row" }, { modelKey: "x", methodName: 3, frame: "window" }] } }).operationalState.models,
[{ modelKey: "iforest", methodName: "Isolation Forest", frame: "row" }, { modelKey: "x", methodName: null, frame: null }]);
assert.equal(parseOperationsOverview({ observedAt: "2026-11-03T01:00:00Z", maxAgeMs: 1, operationalState: null }).operationalState, null);

const collectionBody = {
  observedAt: "2026-11-03T01:00:00.000Z",
  source: { id: "src", datasetKey: "k", displayName: "d", ingestionMethod: "switchable-input", secret: "x" },
  input: { mode: "csv", revision: 7, status: "running", lastError: "boom", csv: { replayKey: "s1", recordCount: 3000, rate: 10, repeat: 2, position: 1248, total: 6000 }, api: null },
  layers: [{ layer: "P", storedCount: 41, lastMinuteCount: 5, lastPersistedAt: "2026-11-03T00:59:59.000Z", revisionArrivalCount: 1 },
    { layer: "T", storedCount: -1, lastMinuteCount: 1.5, lastPersistedAt: "bad", revisionArrivalCount: 0 }],
  hourly: { items: [{ hourStart: "2026-11-03T00:00:00.000Z", count: 3 }, { hourStart: "x", count: 1 }] },
  history: [{ id: "r1", createdAt: "2026-11-03T00:30:00.000Z", mode: "csv", replayKey: "s1", status: "running", settings: { secret: 1 } }, { id: "r2", mode: "ftp" }],
};
const collection = reads.parseCollection(collectionBody);
assert.deepEqual(collection.input, { mode: "csv", revision: 7, status: "running", csv: { replayKey: "s1", recordCount: 3000, rate: 10, repeat: 2, position: 1248, total: 6000 }, pollSeconds: null });
assert.deepEqual(collection.layers.map((row) => row.layer), ["T", "P", "M", "B"], "every layer row present");
assert.deepEqual(collection.layers[0], { layer: "T", storedCount: null, lastMinuteCount: null, lastPersistedAt: null, revisionArrivalCount: 0 });
assert.equal(collection.layers[2].storedCount, null, "missing layer is unknown, not zero");
assert.equal(collection.hourly.length, 1);
assert.deepEqual(collection.history, [{ id: "r1", createdAt: "2026-11-03T00:30:00.000Z", mode: "csv", replayKey: "s1", status: "running" }]);
assert.equal(reads.parseCollection({ ...collectionBody, input: { mode: "ftp" } }).input, null);
assert.throws(() => reads.parseCollection({ source: { id: "src" } }));

const latency = reads.parseLatency({ observedAt: "2026-11-03T01:00:00Z", window: "1h", stages: [
  { id: "collector", samples: 3, p50Ms: 60, p95Ms: 114, recentFailures: 1, queuePending: null },
  { id: "detectionQueue", samples: 0, p50Ms: null, p95Ms: null, queuePending: 2, oldestWaitMs: 3000 },
], endToEnd: { p50Ms: null, reason: "source_clock_unverified" } });
assert.deepEqual(latency.stages.map((stage) => stage.id), ["collector", "persist", "detectionQueue", "detector", "judgmentStore"]);
assert.equal(latency.stages[1].p50Ms, null, "unreported stage is unmeasured");
assert.equal(latency.stages[2].queuePending, 2);
assert.equal(latency.endToEndP50Ms, null);
assert.throws(() => reads.parseLatency({ observedAt: "2026-11-03T01:00:00Z" }));
assert.equal(latency.sourceToStored, null, "no sourceToStored key (older API) is unmeasured");
// 판정 저장 단계·원천 발생 → 판정·원천 → 저장이 측정되면 그 값을 그대로 쓴다(skewCount·clockCheck는 화면에 두지 않는다).
const measuredLatency = reads.parseLatency({ observedAt: "2026-11-03T01:00:00Z", window: "1h", stages: [
  { id: "judgmentStore", samples: 4, p50Ms: 3.5, p95Ms: 9, recentFailures: null, queuePending: null },
], endToEnd: { window: "1h", samples: 3, p50Ms: 1200, p95Ms: 2400, skewCount: 1, reason: null },
  sourceToStored: { window: "1h", samples: 3, p50Ms: 850, p95Ms: 2400, skewCount: 0, excludedCounts: { unparsed: 0, absent: 0, legacyUnknown: 0 }, reason: null } });
assert.deepEqual([measuredLatency.stages[4].p50Ms, measuredLatency.stages[4].p95Ms, measuredLatency.stages[4].recentFailures], [3.5, 9, null]);
assert.equal(measuredLatency.endToEndP50Ms, 1200);
assert.deepEqual(measuredLatency.sourceToStored, { p50Ms: 850, p95Ms: 2400, reason: null });
assert.deepEqual(reads.parseLatency({ observedAt: "2026-11-03T01:00:00Z", window: "1h", stages: [],
  sourceToStored: { samples: 0, p50Ms: null, p95Ms: -1, reason: "no_live_api_samples" } }).sourceToStored, { p50Ms: null, p95Ms: null, reason: "no_live_api_samples" });

const fields = reads.parseSourceFields({ layer: "T", sampleSize: 10, sampleLimit: 1000, fields: [{ name: "retry_count", presentCount: 0, nullCount: 10, missingCount: 0, sample: "TX-1" }, { name: "bad" }],
  qualityFlags: [{ flag: "invalid_numeric:retry_count", count: 1 }] });
assert.deepEqual(fields.fields, [{ name: "retry_count", presentCount: 0, nullCount: 10, missingCount: 0 }]);
assert.throws(() => reads.parseSourceFields({ layer: "X", sampleSize: 1 }));
assert.deepEqual(reads.parseStorage({ measuredAt: "2026-11-03T01:00:00Z", databaseBytes: 1024, disk: null }), { measuredAt: "2026-11-03T01:00:00Z", databaseBytes: 1024, disk: null });
// 데이터 마운트 사용률 = used / (used + available): 예약 블록이 있어 capacity와 다를 때도 df Use%·개요 diskPercent와 같다.
const measuredDisk = reads.parseStorage({ measuredAt: "2026-11-03T01:00:00Z", databaseBytes: 1024,
  disk: { storageKey: "database_data", capacityBytes: 1000, usedBytes: 600, availableBytes: 200, warningState: "warning", measuredAt: "2026-11-03T01:00:00Z" } }).disk;
assert.equal(reads.diskUsedRatio(measuredDisk), 0.75);
assert.equal(reads.diskUsedRatio(null), null);
assert.equal(reads.diskUsedRatio({ ...measuredDisk, availableBytes: null }), null, "missing available is unmeasured, not capacity-based");
assert.equal(reads.diskUsedRatio({ ...measuredDisk, usedBytes: 0, availableBytes: 0 }), null);
const trend = reads.parseTrend({ timezone: "Asia/Seoul", items: [{ day: "2026-11-03", decisionCount: 30, anomalySignalRatio: 0.069, unavailableRatio: 1.5 }, { day: "11/03", decisionCount: 1 }] });
assert.deepEqual(trend.items, [{ day: "2026-11-03", decisionCount: 30, anomalySignalRatio: 0.069, unavailableRatio: null }]);
assert.deepEqual(reads.parseTrend({ timezone: "Asia/Seoul", items: [] }), { timezone: "Asia/Seoul", items: [] });
assert.equal(percentText(0.06896), "6.9%");
assert.equal(percentText(0.5), "50%");
assert.equal(percentText(0), "0%");
// 대기 시간 표시: 작은 값은 ms·초, 긴 대기는 분·초/시간·분.
assert.equal(durationText(420), "420 ms");
assert.equal(durationText(1800), "1.8초");
assert.equal(durationText(59_999), "59.9초");
assert.equal(durationText(60_000), "1분");
assert.equal(durationText(1_109_500), "18분 29초");
assert.equal(durationText(3_600_000), "1시간");
assert.equal(durationText(3 * 3_600_000 + 5 * 60_000 + 30_000), "3시간 5분");
// 오류 제목: 원천 없음(404 source_not_found)은 미연결(404 경로 없음·503)과 구분.
assert.equal(reads.readErrorTitle(new HttpError("x", 404, "source_not_found"), "수집 현황"), "수집 현황 · 원천 없음");
assert.equal(reads.readErrorTitle(new HttpError("x", 404, "not_found"), "수집 현황"), "수집 현황 미연결");
assert.equal(reads.readErrorTitle(new HttpError("x", 503, "operations_storage_unavailable"), "수집 현황"), "수집 현황 미연결");
assert.equal(parseOperationsOverview({ observedAt: "2026-11-03T01:00:00Z", maxAgeMs: 1, queueWaitP95Ms: 420 }).queueWaitP95Ms, 420);
assert.equal("queueWaitP95Ms" in parseOperationsOverview({ observedAt: "2026-11-03T01:00:00Z", maxAgeMs: 1, queueWaitP95Ms: -1 }), false);

// 4) 조회 함수: 경로·쿼리·AbortSignal, 404/503은 미연결(성공 대체 없음).
let token = "local-token";
window.localStorage.setItem("token", token);
const seen = [];
let mode = "ok";
let bodies = {};
globalThis.fetch = async (url, options) => {
  const parsed = new URL(String(url), "http://local.test");
  seen.push(parsed.pathname + parsed.search);
  if (mode === "503") return new Response(JSON.stringify({ code: "operations_storage_unavailable" }), { status: 503 });
  if (parsed.pathname === "/api/me/settings" && settingsMode !== "ok" && (settingsMode === "all" || options?.method === settingsMode)) {
    return new Response(JSON.stringify({ code: "notification_storage_unavailable" }), { status: 503 });
  }
  const body = bodies[parsed.pathname];
  if (!body) return new Response(JSON.stringify({ code: "not_found" }), { status: 404 });
  const value = typeof body === "function" ? body(parsed, options) : body;
  // 경로 함수가 { __status }를 돌려주면 그 상태 코드로 실패를 재현한다(예: 판정 추이 넓히기 실패).
  if (value?.__status) return new Response(JSON.stringify({ code: value.code ?? "not_found" }), { status: value.__status });
  return new Response(JSON.stringify(value), { headers: { "Content-Type": "application/json" } });
};
bodies = { "/api/operations/collection": collectionBody };
const controller = new AbortController();
assert.equal((await reads.readCollection("src", controller.signal)).source.id, "src");
assert.equal(seen.at(-1), "/api/operations/collection?sourceId=src");
await assert.rejects(reads.readLatency("src"), operationsReadUnavailable);
mode = "503";
await assert.rejects(reads.readStorage(), operationsReadUnavailable);
await assert.rejects(reads.readTrend(), (error) => operationsReadUnavailable(error) && seen.at(-1) === "/api/operations/decision-trend?days=3");
mode = "ok";

// 5) 화면: 일반 사용자/관리자 렌더(운영 설정 링크·입력 모드 변경은 관리자만), 위젯 편집·저장·취소.
const { QueryClient, QueryClientProvider } = await import("@tanstack/react-query");
const { MemoryRouter } = await import("react-router-dom");
const { AuthSessionProvider, useAuthSession } = await import("../src/services/auth/AuthSessionProvider.tsx");
const { OperationsPage } = await import("../src/features/operations/OperationsPage.tsx");
const { RadioGroup } = await import("../src/components/ui/radio-group.tsx");
const { useDraftStore } = await import("../src/stores/draftStore.ts");

const overviewBody = { observedAt: new Date().toISOString(), maxAgeMs: 60000,
  stages: { collector: { lastProcessedAt: "2026-11-03T00:59:00.000Z" }, observationQueue: { pendingCount: 2, oldestWaitMs: 3000 }, detector: { pendingCount: 0 }, judgmentStore: {} },
  activeConfiguration: { configVersionId: "cfg", sourceId: "src", ruleCount: 2, ruleSeverityCounts: {}, models: [{ modelKey: "iforest", adapterName: "sklearn-iforest" }] },
  activeConfigurationVersion: "cfg" };
// 계정별 서버 설정(GET·PUT /api/me/settings): 토큰별로 저장, settingsMode로 실패 재현.
const serverLayouts = {};
let settingsMode = "ok";
const settingsBody = (auth) => ({ notifications: { decisionBasis: "interim", minRiskLevel: "info", includeUnrated: true, windowDays: 7, includeJobs: true, isDefault: true, updatedAt: null },
  widgetLayout: serverLayouts[auth] ? { layout: serverLayouts[auth], updatedAt: "2026-11-03T01:00:00.000000Z" } : { layout: null, updatedAt: null } });
const settingsRoute = (_url, options) => {
  const auth = new Headers(options?.headers).get("Authorization");
  if (options?.method === "PUT") serverLayouts[auth] = JSON.parse(options.body).widgetLayout;
  return settingsBody(auth);
};
bodies = {
  "/api/me/settings": settingsRoute,
  "/api/operations/overview": overviewBody,
  "/api/pipeline/sources": { items: [{ id: "src", datasetKey: "k", displayName: "d", createdAt: "2026-11-01T00:00:00Z" }] },
  "/api/pipeline/decisions": { items: [{ id: "decision-0001", sourceId: "src", processObservationId: "o", configVersionId: "cfg", status: "complete", ruleStatus: "succeeded", mlStatus: "succeeded", decisionCode: "R1", anomalyScore: "0.9", decidedAt: "2026-11-03T00:58:00.000Z", evidence: { anomalous: true } },
    { id: "decision-0002", sourceId: "src", processObservationId: "o2", configVersionId: "cfg", status: "complete", ruleStatus: "succeeded", mlStatus: "succeeded", decisionCode: "PROCESS_STATUS_F", anomalyScore: "0.9", decidedAt: "2026-11-03T00:57:00.000Z", evidence: { anomalous: true } }] },
  "/api/operations/decision-trend": { timezone: "Asia/Seoul", items: [{ day: "2026-11-03", decisionCount: 30, anomalySignalRatio: 0.069, unavailableRatio: 0.033 }] },
  "/api/operations/collection": collectionBody,
  "/api/operations/latency": { observedAt: "2026-11-03T01:00:00Z", window: "1h", stages: [{ id: "detectionQueue", samples: 0, p50Ms: null, p95Ms: null, queuePending: 2 }], endToEnd: { p50Ms: null } },
  "/api/operations/source-fields": { layer: "T", sampleSize: 0, sampleLimit: 1000, fields: [], qualityFlags: [] },
  "/api/operations/storage": { measuredAt: "2026-11-03T01:00:00Z", databaseBytes: 2048, disk: null },
  // 룰·모델 작동 상태: 방법별 작동 상태(최근 1시간) + 규칙 이름(룰 세트).
  "/api/operations/method-status": { period: "1h", from: "2026-11-03T00:00:00Z", until: "2026-11-03T01:00:00Z", firstRunWaitMs: 3600000, ruleSetRevision: 1, activeModelSetRevision: 0,
    decisionCount: 100, legacyDecisionCount: 0, failedWithoutDecision: { count: 0, byCode: [] },
    methods: [{ methodId: "hard:process-status", category: "hard", modelVersionId: null, enabledSince: "2026-11-01T00:00:00Z", runs: 100, succeeded: 100, notReady: 0, failed: 0, anomalous: 2, timeouts: 0, causes: [], lastRunAt: "2026-11-03T00:59:00Z", elapsedP95Ms: 1.5 },
      { methodId: "ml:iforest", category: "ml", modelVersionId: "v", enabledSince: "2026-11-01T00:00:00Z", runs: 100, succeeded: 85, notReady: 15, failed: 0, anomalous: 0, timeouts: 0, causes: [], lastRunAt: "2026-11-03T00:59:00Z", elapsedP95Ms: 40 }] },
  "/api/rule-set": { revision: 1, hardRules: [{ id: "hard:process-status", displayName: "처리 상태 실패", enabled: true }], softRules: [] },
  "/api/inputs": { enabled: true, sourceId: "src", storedCounts: {}, csvResume: null, replays: [], configurations: [],
    control: { mode: "paused", revision: 3, runId: null, configVersionId: null, status: null, settings: null, position: null, accepted: 0, duplicates: 0, unidentified: 0, lastError: null, workerHeartbeatAt: null } },
};
const tick = () => act(async () => new Promise((resolve) => setTimeout(resolve, 10)));
const wait = async (check, label) => {
  // 부하가 큰 환경에서도 렌더를 기다리도록 상한만 늘린다(약 6초, 조건 충족 즉시 종료 — 단언은 그대로).
  for (let i = 0; i < 600 && !check(); i++) await tick();
  assert.ok(check(), label);
};
const textOf = (node) => (typeof node === "string" ? node : Array.isArray(node) ? node.map(textOf).join("") : node?.children ? textOf(node.children) : "");

const renderAs = async (role, entry) => {
  seen.length = 0;
  let session;
  const Probe = () => {
    session = useAuthSession();
    return null;
  };
  const cache = new QueryClient({ defaultOptions: { queries: { gcTime: Infinity }, mutations: { gcTime: Infinity } } });
  let renderer;
  await act(async () => {
    renderer = create(
      React.createElement(MemoryRouter, { initialEntries: [entry] },
        React.createElement(QueryClientProvider, { client: cache },
          React.createElement(AuthSessionProvider, null, React.createElement(Probe), React.createElement(OperationsPage)))),
    );
  });
  await act(async () => session.login({ token: `${role}-token`, user: { id: `${role}-1`, email: `${role}@example.test`, userType: role, createdAt: "2026-10-01T00:00:00Z" } }));
  const text = () => textOf(renderer.toJSON());
  return { renderer, text, cache, session };
};
const findButton = (renderer, label) =>
  renderer.root.findAll((node) => typeof node.type !== "string" && node.props?.onClick && (node.props["aria-label"] === label || flat(node.props.children) === label))[0];
const flat = (children) => (typeof children === "string" ? children : Array.isArray(children) ? children.map(flat).join("") : children?.props ? flat(children.props.children) : "");

// 일반 사용자: 개요 위젯 렌더, 운영 설정 링크 없음.
let view = await renderAs("user", "/operations");
await wait(() => view.text().includes("서버 연결됨") && view.text().includes("decision"), "user overview widgets render");
assert(view.text().includes("최근 관측") && !view.text().includes("현재 운영:"), "status line: connection + latest observation, no rule version (user 12/01)");
assert(!view.text().includes("운영 설정"), "user has no 운영 설정 link");
assert(view.text().includes("원천 발생 → 판정측정 불가"));
assert(view.text().includes("6.9%"));
// 판정 추이 한 줄판(기본 배치)은 30일, 1x1 타일은 3일을 요청한다.
assert(seen.includes("/api/operations/decision-trend?days=30") && seen.includes("/api/operations/decision-trend?days=3"), "wide trend asks 30 days, tiles 3 days");
// 룰·모델 작동 상태: 규칙 이름은 룰 세트에서, 상태는 방법별 작동 상태 기준(미판정 15% → 점검 필요). 일반 사용자는 칸을 눌러 이동하지 않는다.
await wait(() => view.renderer.root.findAll((node) => node.props?.["aria-label"] === "처리 상태 실패 정상").length > 0, "rule cell named from the rule set");
assert(view.renderer.root.findAll((node) => node.props?.["aria-label"] === "머신러닝 모델 · iforest 점검 필요").length > 0, "model cell status");
assert.equal(view.renderer.root.findAll((node) => node.props?.["aria-label"] === "처리 상태 실패 정상" && node.props.role === "button").length, 0, "user cells are not buttons");
assert(view.text().includes("켜진 규칙") && view.text().includes("1개"));
// 범례: 색의 뜻(기존 문구), 최근 판정·작동 상태 범례 항목은 누르면 걸러 본다.
assert(view.text().includes("이상 확인") && view.text().includes("선택 경로 정상") && view.text().includes("점검 필요"));
assert(view.renderer.root.findAll((node) => node.type === "button" && node.props["aria-pressed"] === false).length >= 6, "legend toggles");
// 최근 판정·단계 흐름: 날짜를 붙여 MM/DD HH:mm:ss(로컬 시간, 다른 화면과 같은 형식).
{
  const two = (n) => String(n).padStart(2, "0");
  const stamp = (iso) => { const at = new Date(iso); return `${two(at.getMonth() + 1)}/${two(at.getDate())} ${two(at.getHours())}:${two(at.getMinutes())}:${two(at.getSeconds())}`; };
  assert(view.text().includes(stamp("2026-11-03T00:58:00.000Z")), "recent decision shows date and time");
  assert(view.renderer.root.findAll((node) => node.props?.["aria-label"] === `수집 ${stamp("2026-11-03T00:59:00.000Z")}`).length > 0, "stage dot keeps the date in its label and tooltip (shows time only)");
}
// 최근 판정 판정 코드: 판정 요약과 같은 이름표(원래 코드는 툴팁), 이름표 없는 코드(R1)는 원래 코드 그대로·툴팁 없음.
{
  const titled = view.renderer.root.findAll((node) => node.type === "span" && node.props.title === "PROCESS_STATUS_F");
  assert.equal(titled.length, 1, "labelled code keeps the raw code in the tooltip");
  assert.equal(textOf(titled[0].children), "상태 F 실패");
  assert(view.text().includes("이상 확인 · R1") && !view.text().includes("· PROCESS_STATUS_F"), "unlabelled code stays raw, labelled code is not shown raw");
  assert.equal(view.renderer.root.findAll((node) => node.type === "span" && node.props.title === "R1").length, 0);
}
// 저장공간은 기본 배치에 있다: CPU·메모리 줄(개요에 cpuPercent·memoryPercent가 없으면 키 생략 → 측정 불가).
assert(seen.some((url) => url.startsWith("/api/operations/storage")), "default storage widget fetches");
await wait(() => view.text().includes("CPU · 측정 불가") && view.text().includes("메모리 · 측정 불가"), "default layout shows CPU and memory rings");

// 위젯 편집(좁은 화면·격자 측정 전 = 한 줄 배치, 키보드 버튼 경로): 제거 → 저장 / 다시 편집 → 위젯 추가 목록 → 추가 → 취소.
const { Dialog } = await import("../src/components/ui/dialog.tsx");
const dialogButton = (renderer, label) => {
  const walk = (node, found = []) => {
    if (Array.isArray(node)) node.forEach((child) => walk(child, found));
    else if (node && typeof node === "object" && node.props) { found.push(node); walk(node.props.children, found); }
    return found;
  };
  return walk(renderer.root.findByType(Dialog).props.children).find((el) => el.props?.["aria-label"] === label);
};
await wait(() => Boolean(findButton(view.renderer, "위젯 편집")), "lazy overview tab loaded");
await act(async () => findButton(view.renderer, "위젯 편집").props.onClick());
assert(useDraftStore.getState().drafts["/operations"]?.dirty, "editing registers a page draft (navigation guard)");
assert(findButton(view.renderer, "단계 흐름 뒤로"), "keyboard move buttons in edit mode");
assert(view.renderer.root.findAll((node) => node.props?.["aria-label"] === "판정 추이 크기 한 줄").length > 0, "size menu in the header row");
await act(async () => findButton(view.renderer, "판정 추이 제거").props.onClick({ currentTarget: { closest: () => null } }));
await act(async () => findButton(view.renderer, "최근 판정 앞으로").props.onClick());
// 저장 실패: 편집 중 배치 유지 + 안내, 서버 값 없음. 다시 저장하면 성공.
settingsMode = "PUT";
await act(async () => findButton(view.renderer, "배치 저장").props.onClick());
await wait(() => view.text().includes("배치를 저장하지 못했습니다"), "save failure alert");
assert(useDraftStore.getState().drafts["/operations"]?.dirty, "failed save keeps the edit");
assert.equal(serverLayouts["Bearer user-token"], undefined);
settingsMode = "ok";
await act(async () => findButton(view.renderer, "배치 저장").props.onClick());
await wait(() => Boolean(serverLayouts["Bearer user-token"]), "layout saved to the server");
const savedValue = serverLayouts["Bearer user-token"];
assert.equal(savedValue.version, 3);
assert.deepEqual(readingOrder(savedValue.items), ["anomaly", "queue", "recent", "flow", "collect", "storage", "active"], "removal pulls later widgets up, keyboard move swaps");
assert(noOverlap(savedValue.items) && inBounds(savedValue.items));
await wait(() => view.text().includes("배치 저장됨 · 일반 사용자 계정 · 위젯 7개"), "saved status");
assert(!view.text().includes("배치를 저장하지 못했습니다"), "failure alert cleared after a successful save");
assert.equal(useDraftStore.getState().drafts["/operations"], undefined, "saved edit clears the draft");
await act(async () => findButton(view.renderer, "위젯 편집").props.onClick());
assert.equal(view.renderer.root.findByType(Dialog).props.open, false);
await act(async () => findButton(view.renderer, "위젯 추가").props.onClick());
assert.equal(view.renderer.root.findByType(Dialog).props.open, true, "위젯 추가 opens the catalog");
assert(dialogButton(view.renderer, "판정 추이 추가") && !dialogButton(view.renderer, "저장공간 추가"), "only removed widgets are in the catalog");
await act(async () => dialogButton(view.renderer, "판정 추이 추가").props.onClick());
assert.equal(view.renderer.root.findByType(Dialog).props.open, false, "adding closes the catalog");
await wait(() => view.renderer.root.findAll((node) => typeof node.type === "string" && node.props?.["data-widget"] === "trend").length === 1, "added trend widget shown");
await act(async () => findButton(view.renderer, "편집 취소").props.onClick());
assert(view.text().includes("편집 취소 · 이전 배치 유지"));
assert.equal(view.renderer.root.findAll((node) => typeof node.type === "string" && node.props?.["data-widget"] === "trend").length, 0, "cancel restores the saved layout");
assert.equal(serverLayouts["Bearer user-token"].items.length, 7);
await act(async () => view.renderer.unmount());

// 다시 열면 서버 배치(7개)를 그대로 그린다. 배치를 불러오지 못하면 기본 배치 + 안내, 편집은 막는다.
view = await renderAs("user", "/operations");
await wait(() => view.renderer.root.findAll((node) => typeof node.type === "string" && node.props?.["data-widget"]).length === 7, "server layout restored");
assert.equal(view.renderer.root.findAll((node) => typeof node.type === "string" && node.props?.["data-widget"] === "trend").length, 0);
await act(async () => view.renderer.unmount());
// 옛 브라우저 배치(서버 저장 전 키): 서버에 배치가 없으면 그 배치를 쓰고 서버에 저장한 뒤 지운다. 서버에 배치가 있으면 지우기만 한다.
storage.set(layout.legacyLayoutKey("admin-1"), JSON.stringify({ version: 2, items: [{ i: "queue", x: 0, y: 0, w: 2, h: 3 }, { i: "storage", x: 2, y: 0, w: 2, h: 2 }] }));
// 저장공간 위젯의 CPU·메모리: 서버 값(0~100) 그대로. 한쪽만 있으면 다른 쪽은 측정 불가.
bodies["/api/operations/overview"] = { ...overviewBody, cpuPercent: 42, memoryPercent: 63.5 };
view = await renderAs("admin", "/operations");
await wait(() => ["CPU 42%", "메모리 63.5%"].every((label) => view.renderer.root.findAll((node) => node.props?.["aria-label"] === label).length > 0), "storage widget shows measured CPU and memory");
await act(async () => view.renderer.unmount());
bodies["/api/operations/overview"] = { ...overviewBody, memoryPercent: 7 };
view = await renderAs("admin", "/operations");
await wait(() => view.text().includes("CPU · 측정 불가") && view.renderer.root.findAll((node) => node.props?.["aria-label"] === "메모리 7%").length > 0, "missing CPU alone is unmeasured");
await wait(() => Boolean(serverLayouts["Bearer admin-token"]), "legacy layout saved to the server");
assert.deepEqual(serverLayouts["Bearer admin-token"].items.map((item) => item.i), ["queue", "storage"]);
await wait(() => !storage.has(layout.legacyLayoutKey("admin-1")), "legacy key removed after the server save");
await wait(() => view.renderer.root.findAll((node) => typeof node.type === "string" && node.props?.["data-widget"]).length === 2, "legacy layout shown");
await act(async () => view.renderer.unmount());
bodies["/api/operations/overview"] = overviewBody;
storage.set(layout.legacyLayoutKey("user-1"), JSON.stringify({ version: 2, items: [{ i: "queue", x: 0, y: 0, w: 2, h: 3 }] }));
view = await renderAs("user", "/operations");
await wait(() => !storage.has(layout.legacyLayoutKey("user-1")), "stale legacy key removed when the server has a layout");
assert.equal(serverLayouts["Bearer user-token"].items.length, 7, "server layout kept");
await act(async () => view.renderer.unmount());
delete serverLayouts["Bearer admin-token"];
settingsMode = "all";
view = await renderAs("user", "/operations");
await wait(() => view.text().includes("저장된 위젯 배치를 불러오지 못했습니다"), "layout load failure shown");
assert.equal(view.renderer.root.findAll((node) => typeof node.type === "string" && node.props?.["data-widget"] === "trend").length, 1, "default layout shown");
assert.equal(findButton(view.renderer, "위젯 편집").props.disabled, true, "editing blocked without the stored layout");
settingsMode = "ok";
await act(async () => view.renderer.unmount());

// 일반 사용자 수집 탭: 읽기 전용 카드, /api/inputs 요청·라디오 없음.
view = await renderAs("user", "/operations?tab=collect");
await wait(() => view.text().includes("원본별 저장 건수") && view.text().includes("CSV 재생(시뮬레이션)"), "user collect cards render");
assert.equal(view.renderer.root.findAllByType(RadioGroup).length, 0, "no input mode controls for users");
assert(!seen.some((url) => url.startsWith("/api/inputs")), "users never call the admin input API");
assert(view.text().includes("수집 안 함 · 판정 입력 아님"));
assert(view.text().includes("1,248 / 6,000행"));
assert(!view.text().includes("boom"), "input error text is not shown from the read model");
// 단계별 지연의 원천 → 저장: sourceToStored가 없으면 측정 불가(적체·실패 칸 없음).
await wait(() => view.text().includes("원천 → 저장측정 불가측정 불가——"), "source-to-stored row unmeasured");
await act(async () => view.renderer.unmount());

// 관리자: 작동 상태 칸을 누르면 운영 설정으로(버튼), 수집 탭 입력 모드 라디오(/api/inputs), 다른 계정 배치와 분리.
view = await renderAs("admin", "/operations");
await wait(() => view.renderer.root.findAll((node) => node.props?.["aria-label"] === "처리 상태 실패 정상" && node.props.role === "button").length > 0, "admin cells open 운영 설정");
assert.equal(view.renderer.root.findAll((node) => node.props?.["data-widget"] === "trend").length, 1, "admin uses own (default) layout");
await act(async () => view.renderer.unmount());
const latencyBody = bodies["/api/operations/latency"];
bodies["/api/operations/latency"] = { ...latencyBody, sourceToStored: { window: "1h", samples: 3, p50Ms: 850, p95Ms: 2400, skewCount: 0, reason: null } };
view = await renderAs("admin", "/operations?tab=collect");
await wait(() => view.renderer.root.findAllByType(RadioGroup).length === 1, "admin gets input mode radios");
await wait(() => view.text().includes("원천 → 저장850 ms2,400 ms——"), "source-to-stored row measured");
bodies["/api/operations/latency"] = latencyBody;
assert(seen.some((url) => url.startsWith("/api/inputs?sourceId=src")));
await act(async () => view.renderer.unmount());

// 구성 없이(v04) 운영: 작동 상태 위젯의 모델 칸은 개요의 운영 모델(틀·이름표)로 이름을 붙인다. 모델이 없으면 규칙 칸만.
bodies["/api/operations/overview"] = { ...overviewBody, activeConfiguration: null, activeConfigurationVersion: undefined,
  operationalState: { ruleSetRevision: 1, activeModelSetRevision: 0, models: [] } };
view = await renderAs("user", "/operations");
await wait(() => view.renderer.root.findAll((node) => node.props?.["aria-label"] === "처리 상태 실패 정상").length > 0, "v04 rule cells");
assert.equal(view.renderer.root.findAll((node) => node.props?.["aria-label"] === "머신러닝 모델 작동 상태").length, 0, "no model group without active models");
await act(async () => view.renderer.unmount());
bodies["/api/operations/overview"] = { ...overviewBody, activeConfiguration: null, activeConfigurationVersion: undefined,
  operationalState: { ruleSetRevision: 1, activeModelSetRevision: 1, models: [{ modelKey: "iforest", methodName: "Isolation Forest", frame: "row" }, { modelKey: "trend-iforest", methodName: "Isolation Forest", frame: "trend" }] } };
view = await renderAs("user", "/operations");
await wait(() => view.renderer.root.findAll((node) => node.props?.["aria-label"] === "행 단위 모델 · Isolation Forest 점검 필요").length > 0, "labeled row model cell");
assert(view.renderer.root.findAll((node) => node.props?.["aria-label"] === "시계열 모델 · Isolation Forest 상태 —").length > 0, "trend slot without a frame:'trend' item has unknown status");
assert(view.text().includes("상태 —") && !view.text().includes("적용됨 · 첫 실행 대기"), "unknown status is its own legend entry, not first-run wait");
await act(async () => view.renderer.unmount());
// 시계열 집계가 있는 서버(method-status 항목 frame:"trend"): 운영 설정과 같은 trendMethodBadge — 판정 실패 30% → 점검 필요.
const methodBody = bodies["/api/operations/method-status"];
bodies["/api/operations/method-status"] = { ...methodBody, methods: [...methodBody.methods,
  // 미판정(notReady) 30%·판정 실패 0.4%: 행 기준(methodBadge)이면 점검 필요, 시계열 기준(trendMethodBadge — 판정 실패만)이면 정상.
  { methodId: "ml:trend-iforest", category: "ml", frame: "trend", modelVersionId: "t", enabledSince: "2026-11-01T00:00:00Z", runs: 720, succeeded: 501, notReady: 216, failed: 3, anomalous: 9, timeouts: 0, causes: [], lastRunAt: "2026-11-03T00:59:00Z", elapsedP95Ms: null }] };
view = await renderAs("user", "/operations");
await wait(() => view.renderer.root.findAll((node) => node.props?.["aria-label"] === "시계열 모델 · Isolation Forest 정상").length > 0, "trend model status follows trendMethodBadge (failure ratio only)");
assert.equal(view.renderer.root.findAll((node) => node.props?.["aria-label"] === "시계열 모델 · Isolation Forest 점검 필요").length, 0, "the row rule (undecided ratio) is not applied to trend");
bodies["/api/operations/method-status"] = methodBody;
await act(async () => view.renderer.unmount());
bodies["/api/operations/overview"] = overviewBody;

// 판정 추이 한 줄판 넓히기 실패: 30일 그래프를 그대로 두고(오류 화면으로 바뀌지 않음) 실패 한 줄이 남는다. 막대는 SVG 속성으로만(인라인 style 없음).
{
  let failAbove = 30;
  const trendDays = (parsed) => {
    const days = Number(parsed.searchParams.get("days") ?? 3);
    if (days > failAbove) return { __status: 404 };
    return { timezone: "Asia/Seoul", items: Array.from({ length: days }, (_, i) => ({ day: `2026-10-${String(i + 1).padStart(2, "0")}`, decisionCount: 100 + i, anomalySignalRatio: 0.03, unavailableRatio: 0.01 })) };
  };
  const trendBody = bodies["/api/operations/decision-trend"];
  bodies["/api/operations/decision-trend"] = trendDays;
  // 관리자 계정은 저장된 배치가 없어 기본 배치(판정 추이 한 줄)를 쓴다.
  view = await renderAs("admin", "/operations");
  const chart = () => view.renderer.root.findAll((node) => typeof node.type === "string" && node.props?.["data-trend-chart"] === "")[0];
  const bars = () => view.renderer.root.findAll((node) => node.type === "rect" && node.props?.["data-bar"]).length;
  await wait(() => chart() && bars() === 30, "30-day trend chart");
  const styled = view.renderer.root.findAll((node) => node.type === "rect" && node.props.style && Object.keys(node.props.style).length > 0);
  assert.equal(styled.length, 0, "chart and bar rects carry no inline style (attrY/height are attributes)");
  assert.equal(typeof view.renderer.root.findAll((node) => node.type === "rect" && node.props?.["data-bar"])[0].props.y, "number", "bar position is the y attribute");
  await act(async () => chart().props.onKeyDown({ key: "-", preventDefault() {} }));
  await wait(() => seen.includes("/api/operations/decision-trend?days=45"), "widen requests 45 days");
  await wait(() => view.text().includes("판정 추이 미연결"), "widen failure line shown");
  for (let i = 0; i < 20; i++) await tick();
  assert(view.text().includes("판정 추이 미연결"), "the failure line stays");
  assert.equal(bars(), 30, "the 30-day graph stays");
  assert.equal(chart().props["data-view"], "0-30", "the same 30-day view stays (no remount, no error screen)");
  // 실패 뒤 휠은 다시 요청하지 않는다(페이지 스크롤로 넘김) — 다시 시도는 그래프를 다시 누른 뒤의 휠이나 '−' 키.
  const { TrendChart } = await import("../src/features/operations/components/OverviewVisuals.tsx");
  const trendChart = () => view.renderer.root.findByType(TrendChart);
  const requests45 = () => seen.filter((url) => url === "/api/operations/decision-trend?days=45").length;
  const before = requests45();
  let used;
  await act(async () => { used = trendChart().props.onWiden("wheel"); });
  for (let i = 0; i < 5; i++) await tick();
  assert.equal(used, false, "wheel after a failure does not widen (the wheel scrolls the page)");
  assert.equal(requests45(), before, "no new request from the wheel after a failure");
  assert(view.text().includes("판정 추이 미연결"), "the failure line stays while the wheel is refused");
  await act(async () => trendChart().props.onPress());
  await act(async () => { used = trendChart().props.onWiden("wheel"); });
  assert.equal(used, true, "pressing the chart re-allows the wheel retry");
  await wait(() => requests45() === before + 1, "the retry asks 45 days again");
  await wait(() => view.text().includes("판정 추이 미연결"), "a failed retry shows the line again");
  await act(async () => { used = trendChart().props.onWiden("wheel"); });
  assert.equal(used, false, "after the retry fails the wheel is refused again");
  await act(async () => chart().props.onKeyDown({ key: "-", preventDefault() {} }));
  await wait(() => requests45() === before + 2, "the '−' key retries without pressing");
  await wait(() => view.text().includes("판정 추이 미연결"), "failure line after the key retry");
  // 지우는 조작: 0 키(기본 구간), 두 번 누르기, 더 긴 기간 성공.
  await act(async () => chart().props.onKeyDown({ key: "0", preventDefault() {} }));
  await wait(() => !view.text().includes("판정 추이 미연결"), "the 0 key clears the failure line");
  await act(async () => chart().props.onKeyDown({ key: "-", preventDefault() {} }));
  await wait(() => view.text().includes("판정 추이 미연결"), "fails again");
  await act(async () => chart().props.onDoubleClick());
  await wait(() => !view.text().includes("판정 추이 미연결"), "back to the default view clears the failure line");
  await act(async () => chart().props.onKeyDown({ key: "-", preventDefault() {} }));
  await wait(() => view.text().includes("판정 추이 미연결"), "fails once more");
  failAbove = 90;
  await act(async () => chart().props.onKeyDown({ key: "-", preventDefault() {} }));
  await wait(() => chart().props["data-view"] === "2-45" && !view.text().includes("판정 추이 미연결"), "a longer successful period clears the line and widens to 43 of 45 days");
  await act(async () => view.renderer.unmount());
  // 2x1 판정 추이판(3일판): 3일을 따로 조회해 날짜별 막대 3개를 그린다.
  serverLayouts["Bearer admin-token"] = { version: 3, items: [{ i: "trend", x: 0, y: 0, w: 2, h: 1 }] };
  view = await renderAs("admin", "/operations");
  {
    const { Bars } = await import("../src/features/operations/components/OverviewVisuals.tsx");
    await wait(() => view.renderer.root.findAllByType(Bars).length === 1, "2x1 trend bars");
    const bars2 = view.renderer.root.findAllByType(Bars)[0];
    assert.deepEqual(bars2.props.items.map((item) => item.key), ["2026-10-01", "2026-10-02", "2026-10-03"], "2x1 trend draws the 3-day read");
    assert.deepEqual(seen.filter((url) => url.startsWith("/api/operations/decision-trend")), ["/api/operations/decision-trend?days=3"], "2x1 trend asks 3 days once");
    assert.equal(bars2.props.label.split(", ").length, 3, "the screen-reader label lists the same 3 days");
  }
  await act(async () => view.renderer.unmount());
  delete serverLayouts["Bearer admin-token"];
  bodies["/api/operations/decision-trend"] = trendBody;
}

console.log("operations overview QA passed: gap-free grid (order + size, wrap packing, gaps, v1/v2 read, v3 save), connection state, wiggle angle, zoom limits, trend period widening, method status widget, legends, server layout save/load failure, strict parsers, unavailable reads, user vs admin, edit save/cancel with draft");
