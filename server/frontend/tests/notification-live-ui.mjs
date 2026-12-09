import assert from "node:assert/strict";
import { register } from "node:module";
import React from "react";
import { act, create } from "react-test-renderer";

// 브라우저 수명주기·가짜 HTTP/SSE로 실제 컴포넌트 연결을 시험한다. 모든 값은 시험용이다.
register("./svg-loader.mjs", import.meta.url);
globalThis.React = React;
globalThis.IS_REACT_ACT_ENVIRONMENT = true;
await import("react-hot-toast");
const browserEvents = new EventTarget(), pageEvents = new EventTarget(), storage = new Map();
const originalTimer = globalThis.setTimeout;
globalThis.setTimeout = (call, delay, ...args) => originalTimer(call, [250, 3000, 10000].includes(delay) ? 5 : delay, ...args);
let online = true;
Object.defineProperty(globalThis, "navigator", { configurable: true, value: { get onLine() { return online; } } });
globalThis.window = {
  location: { origin: "http://local.test" },
  localStorage: { getItem: (key) => storage.get(key) ?? null, setItem: (key, value) => storage.set(key, value), removeItem: (key) => storage.delete(key) },
  addEventListener: browserEvents.addEventListener.bind(browserEvents), removeEventListener: browserEvents.removeEventListener.bind(browserEvents),
  setTimeout: globalThis.setTimeout, clearTimeout,
  matchMedia: () => ({ matches: true, addEventListener() {}, removeEventListener() {} }),
};
globalThis.document = { visibilityState: "visible", addEventListener: pageEvents.addEventListener.bind(pageEvents), removeEventListener: pageEvents.removeEventListener.bind(pageEvents) };
globalThis.HTMLFormElement = class {};
globalThis.ResizeObserver = class { observe() {} unobserve() {} disconnect() {} };

const { QueryClient, QueryClientProvider } = await import("@tanstack/react-query");
const { MemoryRouter } = await import("react-router-dom");
const { AuthSessionProvider, useAuthSession } = await import("../src/services/auth/AuthSessionProvider.tsx");
const { NotificationLiveProvider } = await import("../src/features/notifications/NotificationLiveProvider.tsx");
const { NotificationLiveContext } = await import("../src/features/notifications/NotificationLiveContext.ts");
const { NotificationLiveFeedback } = await import("../src/features/notifications/NotificationLiveFeedback.tsx");
const { NotificationsBell } = await import("../src/features/notifications/NotificationsBell.tsx");
const { NotificationsPage } = await import("../src/features/notifications/NotificationsPage.tsx");
const { subscribeDecisionStream } = await import("../src/services/api/decision-stream-hub.ts");
const { useSaveMySettings } = await import("../src/features/notifications/useNotifications.ts");
const U1 = "11111111-1111-4111-8111-111111111111", U2 = "22222222-2222-4222-8222-222222222222";
const settings = { decisionBasis: "interim", minRiskLevel: "info", includeUnrated: true, windowDays: 7, includeJobs: true };
const item = (seq, reason = "opened") => ({ key: `decision:${U1}`, type: "decision", seq: String(seq), reason, notifiedAt: "2026-11-25T00:00:00.000000Z", unread: true,
  decision: { detailId: U1, decisionId: U1, jobId: null, stage: "final", completeness: "complete", grade: "anomaly", riskStatus: "rated", riskLevel: "critical", hasUnratedEvidence: false, processId: "P01", transactionId: "TX-1" } });
const snapshot = (seq) => ({ observedAt: "2026-11-25T00:00:00Z", latestSeq: String(seq), latestJobAt: null, readThrough: "0", settings,
  window: { events: 5000, days: 7, fromSeq: "1", truncated: false, truncatedBy: null }, unreadCount: 1, total: 1, nextCursor: null, items: [item(seq)] });
let data = snapshot(10), failHead = false, failCount = false, delayedHead = null;
const requests = [], streams = [];
const json = (body, status = 200) => new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
globalThis.fetch = async (url, options = {}) => {
  const target = new URL(String(url), "http://local.test");
  const method = options.method ?? "GET";
  requests.push({ method, path: target.pathname, head: target.searchParams.get("limit") === "50", limit: target.searchParams.get("limit") });
  if (target.pathname === "/api/pipeline/events") {
    let controller;
    const body = new ReadableStream({ start(value) { controller = value; } });
    const stream = { controller, signal: options.signal };
    streams.push(stream);
    options.signal.addEventListener("abort", () => { try { controller.close(); } catch {} }, { once: true });
    return new Response(body, { headers: { "Content-Type": "text/event-stream" } });
  }
  if (target.pathname === "/api/notifications/unread-count") return failCount ? json({ code: "notification_storage_unavailable" }, 503)
    : json({ latestSeq: data.latestSeq, latestJobAt: null, unreadCount: 1, unreadByType: { decision: 1, incident: 0, protocol: 0, job: 0 } });
  if (target.pathname === "/api/notifications") {
    if (target.searchParams.get("limit") === "50") {
      if (delayedHead) return delayedHead;
      if (failHead) return json({ code: "notification_storage_unavailable" }, 503);
    }
    return json(data);
  }
  if (target.pathname === "/api/me/settings" && method === "PUT") {
    const next = JSON.parse(options.body).notifications;
    data = { ...data, settings: next };
    return json({ notifications: { ...next, isDefault: false, updatedAt: "2026-11-25T00:00:00Z" }, widgetLayout: { layout: null, updatedAt: null } });
  }
  return json({ code: "unhandled_test_request" }, 503);
};
let session, live, save;
const SessionProbe = () => { session = useAuthSession(); return null; };
const LiveProbe = () => { live = React.useContext(NotificationLiveContext); save = useSaveMySettings(); return null; };
const tick = () => act(async () => new Promise((resolve) => originalTimer(resolve, 10)));
const wait = async (check, label) => {
  for (let i = 0; i < 200 && !check(); i++) await tick();
  assert.ok(check(), label);
};
const textOf = (node) => !node ? "" : typeof node === "string" ? node : Array.isArray(node) ? node.map(textOf).join("") : textOf(node.children);
const countHeads = () => requests.filter((row) => row.head).length;
const emit = (target, name) => act(async () => target.dispatchEvent(new Event(name)));
const login = async (id) => act(async () => session.login({ token: `test-${id}`, user: { id, email: "test@example.test", userType: "admin", createdAt: "2026-11-25T00:00:00Z" } }));
const client = new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: Infinity, refetchOnWindowFocus: false, refetchOnReconnect: false }, mutations: { gcTime: Infinity } } });
let renderer, stopAnalysis;
try {
  await act(async () => {
    renderer = create(React.createElement(MemoryRouter, { initialEntries: ["/notifications"] }, React.createElement(QueryClientProvider, { client },
      React.createElement(AuthSessionProvider, null, React.createElement(SessionProbe),
        React.createElement(NotificationLiveProvider, null, React.createElement(LiveProbe), React.createElement(NotificationsBell),
          React.createElement(NotificationLiveFeedback), React.createElement(NotificationsPage))))));
  });
  await login(U1);
  await wait(() => live.state.lastCheckedAt !== null, "최초 성공 확인 시각");
  // 알림 화면 진입 1회의 조회 수: 배지 1회, 목록 첫 쪽(20개) 1회, 새 알림 기준 목록(50개) 1회.
  // 기준 목록이 배지 응답과 같은 경계·미확인 수면 방금 받은 배지·목록을 다시 조회하지 않는다(진입 직후 중복 무효화 없음).
  for (let i = 0; i < 10; i++) await tick();
  const entryReads = (path, limit) => requests.filter((row) => row.method === "GET" && row.path === path && (limit === undefined || row.limit === limit)).length;
  assert.equal(entryReads("/api/notifications/unread-count"), 1, "진입 때 배지 조회 1회");
  assert.equal(entryReads("/api/notifications", "20"), 1, "진입 때 목록 첫 쪽 조회 1회");
  assert.equal(entryReads("/api/notifications", "50"), 1, "진입 때 새 알림 기준 조회 1회");
  assert.equal(live.state.banner, null, "최초 이력은 배너 없음");
  assert.equal(streams.length, 1, "종 버튼·페이지는 SSE 한 개 공유");
  stopAnalysis = subscribeDecisionStream({ after: "10", onEvent() {} });
  assert.equal(streams.length, 1, "분석 화면 구독도 같은 SSE 공유");
  assert.ok(textOf(renderer.toJSON()).includes("마지막 확인"));

  data = { ...snapshot(11), items: [item(11, "risk_raised")] };
  await act(async () => streams[0].controller.enqueue(new TextEncoder().encode(`id: 11\nevent: decision\ndata: {"id":"${U1}","status":"complete"}\n\n`)));
  await wait(() => live.state.banner?.riskRaised === true, "이벤트 뒤 서버 목록 기반 배너");
  assert.ok(textOf(renderer.toJSON()).includes("위험도가 상승한 알림"));
  const close = renderer.root.findAll((node) => node.type === "button" && node.props["aria-label"] === "새 알림 배너 닫기")[0];
  await act(async () => close.props.onClick());
  assert.equal(live.state.banner, null);
  assert.ok(requests.every((row) => row.method === "GET"), "표시·닫기는 읽음 API 호출 없음");

  document.visibilityState = "hidden"; await emit(pageEvents, "visibilitychange");
  assert.equal(live.state.connection, "paused");
  const hiddenHeads = countHeads();
  data = snapshot(12); await emit(browserEvents, "focus"); await tick();
  assert.equal(countHeads(), hiddenHeads, "숨긴 화면에서는 다시 조회하지 않음");
  document.visibilityState = "visible"; await emit(pageEvents, "visibilitychange");
  await wait(() => live.state.banner !== null, "복귀 시 놓친 새 알림 확인");
  assert.equal(streams.length, 1, "분석 구독이 남아 있으면 알림 복귀도 연결 추가 없음");
  stopAnalysis(); stopAnalysis = null;
  online = false; await emit(browserEvents, "offline");
  assert.equal(live.state.connection, "offline"); assert.ok(streams[0].signal.aborted);
  assert.ok(textOf(renderer.toJSON()).includes("네트워크 연결 끊김"));
  online = true; await emit(browserEvents, "online");
  await wait(() => live.state.connection === "connected" && !live.state.refreshing, "온라인 복귀");
  assert.equal(streams.length, 2);

  const successfulAt = live.state.lastCheckedAt;
  failHead = true; await act(async () => live.refresh());
  await wait(() => live.state.refreshFailed, "조회 실패 표시");
  assert.equal(live.state.lastCheckedAt, successfulAt); assert.ok(textOf(renderer.toJSON()).includes("최신 상태가 아닐 수 있습니다"));
  failHead = false; await act(async () => live.refresh()); await wait(() => !live.state.refreshFailed && !live.state.refreshing, "수동 확인 복구");
  assert.equal(live.state.banner?.riskRaised, false);
  await act(async () => save.mutate({ notifications: { ...settings, windowDays: 30 } }));
  await wait(() => save.isSuccess && !live.state.refreshing, "설정 저장 완료");
  assert.equal(live.state.banner, null, "설정 변경 뒤 배너 초기화");
  assert.ok(requests.filter((row) => row.method !== "GET").every((row) => row.path === "/api/me/settings"), "읽음은 별도 동작");

  let release;
  delayedHead = new Promise((resolve) => { release = resolve; });
  await act(async () => live.refresh()); await tick();
  assert.ok(live.state.refreshing);
  const stale = snapshot(100);
  data = snapshot(20); failCount = true;
  await login(U2);
  await wait(() => live.state.refreshFailed, "새 계정 최초 배지 조회 실패 표시");
  assert.equal(live.state.banner, null); assert.equal(live.state.lastCheckedAt, null);
  delayedHead = null; await act(async () => release(json(stale)));
  assert.equal(live.state.lastCheckedAt, null, "이전 계정 응답은 새 계정에 표시되지 않음");
  failCount = false; await emit(browserEvents, "focus");
  await wait(() => live.state.lastCheckedAt !== null && !live.state.refreshFailed, "최초 실패도 포커스 복귀로 재시작");
  assert.equal(live.state.banner, null, "새 계정 최초 이력도 무음");
  await act(async () => session.logout());
  assert.equal(live.state.banner, null); assert.equal(live.state.lastCheckedAt, null);
} finally {
  stopAnalysis?.();
  if (renderer) await act(async () => renderer.unmount());
  client.clear();
  globalThis.setTimeout = originalTimer;
}
assert.ok(streams.every((stream) => stream.signal.aborted), "종료 뒤 모든 SSE 정리");

// 앱 안 화면 이동의 알림 조회 수와 배지·기준 목록이 다를 때의 맞추기(가짜 HTTP만, 연결 이벤트 없음).
{
  const { createMemoryRouter, RouterProvider, Outlet } = await import("react-router-dom");
  let seq = 10, gate = null, failBadge = false, failBase = false, failPage = false;
  const log = [];
  const navStreams = [];
  const countBody = () => ({ latestSeq: String(seq), latestJobAt: null, unreadCount: 1, unreadByType: { decision: 1, incident: 0, protocol: 0, job: 0 } });
  globalThis.fetch = async (url, options = {}) => {
    const target = new URL(String(url), "http://local.test");
    if (target.pathname === "/api/pipeline/events") {
      const body = new ReadableStream({ start(controller) { options.signal.addEventListener("abort", () => { try { controller.close(); } catch {} }, { once: true }); } });
      navStreams.push(options.signal);
      return new Response(body, { headers: { "Content-Type": "text/event-stream" } });
    }
    log.push({ path: target.pathname, limit: target.searchParams.get("limit") });
    if (target.pathname === "/api/notifications/unread-count") {
      if (gate) await gate;
      if (failBadge) return json({ code: "notification_storage_unavailable" }, 503);
      return json(countBody());
    }
    if (target.pathname === "/api/notifications") {
      if ((failBase && target.searchParams.get("limit") === "50") || (failPage && target.searchParams.get("limit") === "20"))
        return json({ code: "notification_storage_unavailable" }, 503);
      return json({ ...snapshot(seq), items: [item(seq)] });
    }
    return json({ code: "unhandled_test_request" }, 503);
  };
  const reads = (path, limit) => log.filter((row) => row.path === path && (limit === undefined || row.limit === limit)).length;
  const counts = () => [reads("/api/notifications/unread-count"), reads("/api/notifications", "20"), reads("/api/notifications", "50")];
  const Screen = ({ name }) => React.createElement("p", null, name);
  const Layout = () => React.createElement(AuthSessionProvider, null, React.createElement(SessionProbe),
    React.createElement(NotificationLiveProvider, null, React.createElement(LiveProbe), React.createElement(NotificationsBell), React.createElement(Outlet)));
  const mountAt = async (path) => {
    const cache = new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: Infinity, refetchOnWindowFocus: false, refetchOnReconnect: false }, mutations: { gcTime: Infinity } } });
    const router = createMemoryRouter([{ element: React.createElement(Layout), children: [
      { path: "/a", element: React.createElement(Screen, { name: "a" }) },
      { path: "/b", element: React.createElement(Screen, { name: "b" }) },
      { path: "/notifications", element: React.createElement(NotificationsPage) },
    ] }], { initialEntries: [path] });
    let view;
    await act(async () => { view = create(React.createElement(QueryClientProvider, { client: cache }, React.createElement(RouterProvider, { router }))); });
    await login(U1);
    return { view, router, cache };
  };
  const settleReads = async () => {
    for (let i = 0; i < 30; i++) await tick();
    await wait(() => !live.state.refreshing && !app.cache.isFetching(), "reads settled");
  };
  const go = async (path) => { log.length = 0; await act(async () => app.router.navigate(path)); await settleReads(); };
  let app = await mountAt("/a");
  try {
    await wait(() => live.state.lastCheckedAt !== null, "nav: baseline read");
    await settleReads();
    assert.deepEqual(counts(), [1, 0, 1], "fresh open of another screen: badge 1, baseline 1");
    // 다른 화면 → 다른 화면: 기준 목록 1회, 바뀐 것이 없으면 배지·목록을 다시 읽지 않는다(이전 2·0·1).
    await go("/b");
    assert.deepEqual(counts(), [0, 0, 1], "navigate between screens: baseline 1, nothing else");
    // 다른 화면 → 알림 화면: 목록 첫 쪽 1회 + 기준 목록 1회(이전 3·2·1).
    await go("/notifications");
    assert.deepEqual(counts(), [0, 1, 1], "navigate to the alerts page: page list 1, baseline 1");
    // 이동 사이에 새 알림: 기준 목록과 다른 배지·목록만 다시 조회해 최신이 된다.
    await go("/b");
    seq = 11;
    await go("/notifications");
    assert.deepEqual(counts(), [1, 1, 1], "a new alert while moving: the badge is read again once");
    assert.equal(app.cache.getQueryData(["notifications-unread", U1]).latestSeq, "11", "badge is up to date after navigation");
    seq = 12;
    await go("/a");
    assert.equal(reads("/api/notifications/unread-count"), 1, "badge differing from the baseline is read again");
    assert.equal(app.cache.getQueryData(["notifications-unread", U1]).latestSeq, "12");
    assert.equal(app.cache.getQueryState(["notifications-list", U1, "unread", null]).isInvalidated, true, "inactive page list differing from the baseline is marked stale");
    // 배지 조회가 실패한 채(이전 값은 기준과 같음) 화면을 옮기면 배지를 다시 조회해 오류 상태를 벗어난다(origin/dev와 같은 복구).
    failBadge = true;
    await act(async () => live.refresh());
    await settleReads();
    assert.equal(app.cache.getQueryState(["notifications-unread", U1]).status, "error", "badge read failed");
    failBadge = false;
    await go("/b");
    assert.equal(reads("/api/notifications/unread-count"), 1, "a failed badge is read again on navigation even if its old value matches");
    assert.equal(app.cache.getQueryState(["notifications-unread", U1]).status, "success", "the badge recovers after navigation");
    // 기준 목록(50개) 조회가 실패하는 동안의 이동: 비교할 기준이 없으므로 이동 전처럼 배지를 다시 조회한다(이동 한 번에 한 번, 반복 없음).
    failBase = true; seq = 13;
    await go("/a");
    assert.deepEqual(counts(), [1, 0, 1], "baseline failure on navigation: the badge is read once");
    assert.equal(app.cache.getQueryData(["notifications-unread", U1]).latestSeq, "13", "the badge is current despite the failed baseline");
    assert.equal(live.state.refreshFailed, true);
    await go("/b");
    assert.deepEqual(counts(), [1, 0, 1], "a failure that continues still reads the badge once per navigation");
    failBase = false;
    await go("/a");
    assert.deepEqual(counts(), [0, 0, 1], "after the baseline recovers, navigation is back to the baseline read only");
    assert.equal(live.state.refreshFailed, false);
    // 알림 화면의 목록(20개) 조회가 실패한 뒤 같은 화면 안 이동: 실패한 목록만 다시 조회해 회복한다.
    await go("/notifications");
    failPage = true;
    await act(async () => live.refresh());
    await settleReads();
    assert.equal(app.cache.getQueryState(["notifications-list", U1, "unread", null]).status, "error", "page list read failed");
    failPage = false;
    await go("/notifications");
    assert.deepEqual(counts(), [0, 1, 1], "a failed page list is read again on navigation within the alerts page");
    assert.equal(app.cache.getQueryState(["notifications-list", U1, "unread", null]).status, "success", "the page list recovers");
  } finally {
    await act(async () => app.view.unmount());
    await act(async () => session.logout());
  }
  // 순서 경합: 목록 첫 쪽 응답(순번 12) → 새 알림 → 배지 응답(순번 13). 기준 목록(13)과 다른 목록만 다시 조회한다.
  {
    let release;
    seq = 12;
    gate = new Promise((resolve) => { release = resolve; });
    log.length = 0;
    app = await mountAt("/notifications");
    try {
      await wait(() => reads("/api/notifications", "20") === 1 && reads("/api/notifications/unread-count") === 1, "page list and badge requested");
      await wait(() => app.cache.getQueryData(["notifications-list", U1, "unread", null]) !== undefined, "page list answered first");
      assert.equal(app.cache.getQueryData(["notifications-list", U1, "unread", null]).latestSeq, "12");
      seq = 13; gate = null; release();
      await wait(() => live.state.lastCheckedAt !== null, "race: baseline read");
      await settleReads();
      assert.deepEqual(counts(), [1, 2, 1], "the stale page list is read again once, the badge is not");
      assert.equal(app.cache.getQueryData(["notifications-list", U1, "unread", null]).latestSeq, "13", "page list ends up current");
    } finally {
      await act(async () => app.view.unmount());
    }
  }
  assert.ok(navStreams.every((signal) => signal.aborted), "navigation section closes its streams");
}
console.log("notification live UI QA passed: shared SSE, filtered banner, no implicit reads, visibility, offline/recovery, stale status, settings and account isolation");
