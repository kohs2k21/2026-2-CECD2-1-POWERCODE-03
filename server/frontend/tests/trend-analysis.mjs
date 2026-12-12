import assert from "node:assert/strict";
import { register } from "node:module";
import React from "react";
import { act, create } from "react-test-renderer";

// 시계열 이상 구간 화면 통합(로컬 가짜 fetch만): 사이드바 "시계열 › 이상 구간"(진행 중 수), 목록(필터 → API 쿼리, 빈 목록, 오류), 상세(요약·그래프 3개·tick 표·펼침),
// 판정 상세 "같은 시간 구간의 시계열 결과"(정상·이상 징후·판정 전·판정 준비 중·미판정·늦게 도착·연결 불가), 알림 trend 항목·새 알림 판단, 운영 상태 시계열 배지.
register("./svg-loader.mjs", import.meta.url);
globalThis.React = React;
globalThis.IS_REACT_ACT_ENVIRONMENT = true;
await import("react-hot-toast");
const storage = new Map();
globalThis.window = {
  location: { origin: "http://local.test" },
  localStorage: { getItem: (key) => storage.get(key) ?? null, setItem: (key, value) => storage.set(key, value), removeItem: (key) => storage.delete(key) },
  addEventListener() {},
  removeEventListener() {},
  setTimeout,
  clearTimeout,
  matchMedia: () => ({ matches: false, addEventListener() {}, removeEventListener() {} }),
};
globalThis.HTMLFormElement = class {};
globalThis.window.HTMLSelectElement = class { get value() { return ""; } set value(_value) {} };
globalThis.ResizeObserver = class { observe() {} unobserve() {} disconnect() {} };

const { QueryClient, QueryClientProvider } = await import("@tanstack/react-query");
const { createMemoryRouter, RouterProvider } = await import("react-router-dom");
const { AuthSessionProvider } = await import("../src/services/auth/AuthSessionProvider.tsx");
const { appRoutes } = await import("../src/app/appRoutes.tsx");
const api = await import("../src/features/notifications/notificationsApi.ts");
const { notificationHref } = await import("../src/features/notifications/NotificationPanels.tsx");
const { notificationText, showsRisk } = await import("../src/features/notifications/notificationLabels.ts");
const { isNewNotification } = await import("../src/features/notifications/notificationLive.ts");
const { trendMethodBadge, methodBadge } = await import("../src/features/detection/operations/methodStatus.ts");
const { chartPoints } = await import("../src/features/trend/TrendChart.tsx");
const { stampText } = await import("../src/features/analysis/labels.ts");

const json = (body, status = 200) => new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });
const episode = (id, over = {}) => ({ id, sourceId: "s-1", adapterType: "HTTP", processId: "P01", methodId: "ml:trend-iforest", methodName: "Isolation Forest",
  modelVersionId: "v-1", lookbackMinutes: 30, openedAt: "2026-11-30T08:02:05.000000Z", firstTickAt: "2026-11-30T08:00:00.000000Z",
  lastAnomalousTickAt: "2026-11-30T08:05:00.000000Z", status: "open", closedAt: null, anomalousTicks: 4, notReadyMinutes: 1, maxScore: 0.731, ...over });
const lastBin = (binStart, arrivals) => ({ binStart, arrivals, completions: arrivals - 1, elapsedMedianMs: 120, elapsedP95Ms: 480, failures: 1, failureRatio: 0.05, coverageUnknown: false });
const tickRow = (minute, over = {}) => ({ id: `t${minute}`, tickAt: `2026-11-30T08:0${minute}:00.000000Z`, lookbackMinutes: 30, methodId: "ml:trend-iforest", modelVersionId: "v-1",
  status: "succeeded", anomalous: false, code: null, cause: null, failureCode: null, score: 0.4, threshold: 0.58, direction: "higher_is_anomaly", episodeId: null,
  decidedAt: `2026-11-30T08:0${minute}:02.000000Z`, evidence: { schemaVersion: "trend-evidence-v1", window: { start: "x", end: "y", watermarkAt: "z" },
    summary: { binCount: 30, arrivals: 300, completions: 290, lateRows: 2, coverageUnknownBins: 0 }, lastBin: lastBin(`2026-11-30T08:0${minute - 1}:00Z`, 10 + minute),
    notReady: null, features: { recipe: "trend-features-v1", values: { arrivals_w: 300, elapsed_shift: 1.25 } } }, ...over });
const detail = {
  episode: episode("42"), truncated: false,
  ticks: [tickRow(1, { anomalous: true, code: "ML_TREND_IFOREST", score: 0.7, episodeId: "42" }),
    tickRow(2, { status: "not_ready", anomalous: null, score: null, threshold: null, direction: null, cause: "insufficient_traffic" }),
    tickRow(3, { status: "failed", anomalous: null, score: null, threshold: null, direction: null, cause: "failure", failureCode: "invalid_score" })],
  series: [{ binStart: "2026-11-30T07:59:00Z", tickAt: null, before: true, arrivals: 9, completions: 9, elapsedMedianMs: 100, elapsedP95Ms: 300, failures: 0, failureRatio: 0, coverageUnknown: false },
    ...[1, 2, 3].map((m) => ({ ...lastBin(`2026-11-30T08:0${m - 1}:00Z`, 10 + m), tickAt: `2026-11-30T08:0${m}:00.000000Z`, before: false }))],
};
let routes = {};
const requested = [];
globalThis.fetch = async (url, options = {}) => {
  const target = new URL(String(url), "http://local.test");
  requested.push({ path: target.pathname, search: target.search, method: options.method ?? "GET" });
  if (target.pathname === "/api/auth/me") return json({ user: currentUser });
  if (target.pathname === "/api/pipeline/events") return new Response(new ReadableStream({ start(controller) { options.signal?.addEventListener("abort", () => controller.error(new DOMException("aborted", "AbortError"))); } }), { headers: { "Content-Type": "text/event-stream" } });
  const handler = routes[`${options.method ?? "GET"} ${target.pathname}`];
  return handler ? handler(target, options) : json({ code: "unavailable" }, 503);
};
const rawText = (node) => (!node ? "" : typeof node === "string" ? node : Array.isArray(node) ? node.map(rawText).join("") : rawText(node.children));
const text = (node) => rawText(node).replace(/\s+/g, " ").trim();
const tick = (ms = 10) => act(async () => new Promise((resolve) => setTimeout(resolve, ms)));
const wait = async (check, label, tries = 80) => {
  for (let i = 0; i < tries && !check(); i++) await tick();
  assert.ok(check(), label);
};
let currentUser;
const mount = async (path, userType = "user") => {
  currentUser = { id: `${userType}-1`, email: `${userType}@example.test`, userType, createdAt: "2026-10-01T00:00:00Z" };
  storage.set("token", `token-${userType}`);
  const client = new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: Infinity }, mutations: { gcTime: Infinity } } });
  const router = createMemoryRouter(appRoutes, { initialEntries: [path] });
  let renderer;
  await act(async () => {
    renderer = create(React.createElement(QueryClientProvider, { client }, React.createElement(AuthSessionProvider, null, React.createElement(RouterProvider, { router }))));
  });
  for (let i = 0; i < 20 && text(renderer.toJSON()).includes("로그인 상태를 확인하는 중"); i++) await tick();
  const shown = () => text(renderer.toJSON());
  const cleanup = async () => { await act(async () => renderer.unmount()); router.dispose(); client.clear(); };
  return { renderer, router, shown, cleanup };
};
const listBody = (items, openCount = 1) => ({ observedAt: "2026-11-30T09:00:00Z", total: items.length, openCount, nextCursor: null, items });
const decisionsBody = { observedAt: "x", counts: {}, total: 0, page: 1, pageSize: 10, latestDecidedAt: null, latestEventId: "0", items: [] };

// 1) 목록: 사이드바 "시계열 › 이상 구간"(진행 중 수), 표 1행 = 구간 1개, 대상 필터 → API 쿼리(adapterType·processId), 상세 링크
{
  routes = {
    "GET /api/analysis/decisions": () => json(decisionsBody),
    "GET /api/analysis/trend-episodes": () => json(listBody([episode("42"), episode("41", { adapterType: "MQ", processId: "P07", status: "closed", lastAnomalousTickAt: "2026-11-30T07:18:00.000000Z", closedAt: "2026-11-30T07:30:00.000000Z", notReadyMinutes: 0 })])),
    "GET /api/analysis/trend-episodes/targets": () => json({ items: [{ adapterType: "HTTP", processId: "P01" }, { adapterType: "MQ", processId: "P07" }] }),
  };
  const app = await mount("/analysis/trends");
  await wait(() => app.shown().includes("HTTP · P01") && app.shown().includes("MQ · P07"), "episode rows");
  const side = app.renderer.root.findByProps({ id: "analysis-categories" });
  const trendLink = side.findAllByType("a").find((a) => text(a.children).startsWith("이상 구간"));
  assert.equal(text(trendLink.children), "이상 구간1", "open episode count from openCount");
  assert.equal(trendLink.props["aria-current"], "page");
  const rows = app.renderer.root.findAll((node) => node.type === "tr" && node.props["data-trend-row"]);
  assert.deepEqual(rows.map((row) => row.props["data-trend-row"]), ["42", "41"]);
  assert.ok(text(rows[0].children).includes("진행 중") && text(rows[0].children).includes("4분") && text(rows[0].children).includes("0.731"));
  // 구간 끝 = 마지막 이상 판정 시각(last_anomalous_tick_at). Detector가 닫은 시각(closed_at)은 보이지 않는다.
  assert.ok(text(rows[0].children).includes(`마지막 이상 ${stampText("2026-11-30T08:05:00.000000Z")}`));
  assert.ok(text(rows[1].children).includes("끝남") && text(rows[1].children).includes(`마지막 이상 ${stampText("2026-11-30T07:18:00.000000Z")}`));
  assert.ok(!text(rows[1].children).includes(stampText("2026-11-30T07:30:00.000000Z")), "closed_at is not shown");
  const calls = requested.filter((r) => r.path === "/api/analysis/trend-episodes").map((r) => new URLSearchParams(r.search));
  assert.ok(calls.some((q) => q.get("from") && Date.now() - Date.parse(q.get("from")) > 6.9 * 86_400_000), "list default period = last 7 days");
  assert.ok(calls.some((q) => [...q.keys()].length === 0), "sidebar open count reads the unfiltered first page");
  await act(async () => { await app.router.navigate("/analysis/trends?target=MQ%1FP07&status=closed&period=all"); });
  await wait(() => requested.filter((r) => r.path === "/api/analysis/trend-episodes").some((r) => {
    const q = new URLSearchParams(r.search);
    return q.get("adapterType") === "MQ" && q.get("processId") === "P07" && q.get("status") === "closed" && !q.get("from");
  }), "target filter reaches the API as adapterType + processId");
  const link = app.renderer.root.findAll((node) => node.type === "a" && text(node.children) === "HTTP · P01")[0];
  assert.ok(link.props.href.startsWith("/analysis/trends/42"));
  await app.cleanup();

  // 빈 목록·오류는 그대로
  routes["GET /api/analysis/trend-episodes"] = () => json(listBody([], 0));
  const empty = await mount("/analysis/trends");
  await wait(() => empty.shown().includes("시계열 이상 구간이 없습니다."), "empty list");
  await empty.cleanup();
  routes["GET /api/analysis/trend-episodes"] = () => json({ code: "analysis_storage_unavailable" }, 503);
  const failed = await mount("/analysis/trends");
  await wait(() => failed.shown().includes("조회 실패"), "error is shown, not an empty list");
  assert.ok(!failed.shown().includes("시계열 이상 구간이 없습니다."));
  await failed.cleanup();
}

// 2) 상세: 요약(PROCESS 판정을 바꾸지 않는다는 문장) → 그래프 3개 → tick 표(결과·사유) → 펼침(칸 값·피처)
{
  routes = { "GET /api/analysis/decisions": () => json(decisionsBody), "GET /api/analysis/trend-episodes": () => json(listBody([])),
    "GET /api/analysis/trend-episodes/42": () => json(detail) };
  const app = await mount("/analysis/trends/42");
  await wait(() => app.shown().includes("분 단위 판정"), "detail");
  const shown = app.shown();
  assert.ok(shown.includes(`${stampText(detail.episode.firstTickAt)} ~ ${stampText(detail.episode.lastAnomalousTickAt)}${detail.episode.status === "open" ? " (진행 중)" : ""}`), "range = first ~ last anomalous tick");
  assert.ok(shown.includes("이 구간은 PROCESS 판정의 결과·등급·위험도를 바꾸지 않습니다.") && shown.includes("시계열 모델 · Isolation Forest") && shown.includes("직전 30분을 보고 판정"));
  assert.equal(app.renderer.root.findAll((node) => node.props["data-trend-chart"] && typeof node.type === "string").length, 3, "three stacked charts");
  assert.deepEqual(app.renderer.root.findAll((node) => node.type === "tr" && node.props["data-tick"]).map((row) => row.props["data-tick"]), ["failed", "notReady", "anomalous"], "newest first");
  assert.ok(shown.includes("점수 계산 오류") && shown.includes("건수 부족") && shown.includes("이상 징후"), "cause labels (failure → failure code)");
  const expand = app.renderer.root.findAll((node) => node.type === "button" && String(node.props["aria-label"] ?? "").endsWith("칸 값 펼치기"))[0];
  await act(async () => expand.props.onClick());
  await wait(() => app.shown().includes("elapsed_shift"), "expanded tick shows feature values");
  assert.ok(app.shown().includes("늦게 온 기록 2건"), "window summary line");
  await app.cleanup();
  const points = chartPoints(detail.series, detail.ticks);
  assert.deepEqual(points.map((p) => [p.before, p.tone]), [[true, null], [false, "anomalous"], [false, "notReady"], [false, "failed"]], "chart points carry the tick tone");
}

// 3) 판정 상세의 같은 시간 구간 결과(Process Flow 아래 별도 카드)
{
  const decision = (id) => ({ id, kind: "final", stage: "final", signal: "yes", decisionId: id, jobId: null, jobStatus: null, sourceId: "s-1", processObservationId: `o-${id}`,
    configVersionId: "c-1", status: "complete", ruleStatus: "succeeded", mlStatus: "succeeded", decisionCode: null, anomalyScore: null, evidence: { schemaVersion: 3, anomalous: true, rules: [], models: [] },
    occurredAt: "2026-11-30T08:00:00.000000Z", decidedAt: "2026-11-30T08:00:01.000000Z", transactionId: `TX-${id}`, processId: "P01", interfaceId: null, channelId: null,
    processStatus: "F", responseCode: null, grade: "anomaly", riskStatus: "unrated", riskLevel: null, workflowState: "detected", unread: false,
    configuration: null, job: null, evidenceSummary: null, polishState: "none", polished: null, polishRequestable: false, mlModels: [] });
  // 화면 시각 = 지역 시각(labels.ts stampText와 같음).
  const hm = (iso) => { const d = new Date(iso), two = (n) => String(n).padStart(2, "0"); return `${two(d.getHours())}:${two(d.getMinutes())}`; };
  const base = { reason: null, trendModelActive: true, late: false, binStart: "2026-11-30T08:04:00.000Z", tickAt: "2026-11-30T08:05:00.000Z", key: { adapterType: "HTTP", processId: "P01" }, tick: null, episode: null };
  const cases = [
    ["normal", { ...base, state: "decided", tick: tickRow(5) }, ["정상", `${hm(base.binStart)} ~ ${hm(base.tickAt)}`], []],
    ["anomalous", { ...base, state: "decided", tick: tickRow(5, { anomalous: true, score: 0.7, episodeId: "42" }), episode: episode("42") }, ["이상 징후", "이 구간 보기", "0.700 / 0.580"], []],
    ["pending", { ...base, state: "pending" }, ["구간 판정 전", "아직 시계열 판정 전"], ["이 구간 보기"]],
    ["preparing", { ...base, state: "pending", trendModelActive: false }, ["판정 준비 중"], ["구간 판정 전"]],
    ["notready", { ...base, state: "decided", tick: tickRow(5, { status: "not_ready", anomalous: null, score: null, cause: "insufficient_history" }) }, ["미판정 · 쌓인 기록 부족"], []],
    ["late", { ...base, state: "decided", late: true, tick: tickRow(5) }, ["정상", "늦게 도착해 시계열 판정에 포함되지 않음"], []],
    ["unlinked", { ...base, state: "unlinked", reason: "source_time_missing", binStart: null, tickAt: null }, ["미판정 · 원천 시각 없음"], []],
  ];
  for (const [name, body, expected, absent] of cases) {
    const id = `11111111-1111-4111-8111-${String(cases.findIndex((c) => c[0] === name)).padStart(12, "0")}`;
    routes = { "GET /api/analysis/decisions": () => json(decisionsBody), [`GET /api/analysis/decisions/${id}`]: () => json(decision(id)),
      [`GET /api/analysis/decisions/${id}/trend`]: () => json(body), [`GET /api/analysis/decisions/${id}/interims`]: () => json({ id, jobId: null, items: [] }) };
    const app = await mount(`/analysis/d/${id}`);
    await wait(() => app.renderer.root.findAll((node) => node.props["data-decision-trend"] === "card").length === 1 && app.shown().includes(expected[0]), `${name} card`);
    const card = text(app.renderer.root.findAll((node) => node.props["data-decision-trend"] === "card")[0].children);
    for (const word of expected) assert.ok(card.includes(word), `${name}: ${word} in ${card}`);
    for (const word of absent) assert.ok(!card.includes(word), `${name}: no ${word}`);
    assert.ok(card.includes("PROCESS 판정의 결과·등급·위험도는 이 결과로 바뀌지 않습니다."), `${name}: no-change sentence`);
    await app.cleanup();
  }
}

// 4) 알림 trend 항목: 파싱·문구·바로가기·위험도 없음·새 알림 판단(구간 열린 시각)·배지 합산·모두 읽음 경계
{
  const raw = { key: "trend:42", type: "trend", seq: "0", reason: "opened", notifiedAt: "2026-11-30T08:02:05.123456Z", unread: true,
    trend: { episodeId: "42", sourceId: "s-1", adapterType: "HTTP", processId: "P01", openedAt: "2026-11-30T08:02:05.123456Z", status: "open", anomalousTicks: 2 } };
  const item = api.parseNotificationItem(raw);
  assert.equal(item.type, "trend");
  assert.equal(api.parseNotificationItem({ ...raw, key: "trend:41" }), null, "key must match the episode id");
  assert.deepEqual(notificationText(item), { headline: "시계열 이상 · 새 구간", subject: "대상 HTTP · P01" });
  assert.equal(notificationHref(item), "/analysis/trends/42");
  assert.equal(showsRisk(item), false);
  assert.equal(isNewNotification(item, { seq: 100n, jobAt: null, trendAt: "2026-11-30T08:00:00.000000Z", settings: "" }), true, "opened after the last trend boundary");
  assert.equal(isNewNotification(item, { seq: 0n, jobAt: null, trendAt: "2026-11-30T08:02:05.123456Z", settings: "" }), false, "already seen");
  const count = api.parseUnreadCount({ latestSeq: "5", latestJobAt: null, latestTrendAt: "2026-11-30T08:02:05.123456Z", unreadCount: 3, unreadByType: { decision: 1, incident: 1, protocol: 0, job: 0, trend: 1 } });
  assert.equal(api.analysisUnread(count), 3, "menu badge adds trend");
  assert.deepEqual(api.readAllRequest(count), { through: "5", trendThrough: "2026-11-30T08:02:05.123456Z" });
  const old = api.parseUnreadCount({ latestSeq: "5", unreadCount: 2, unreadByType: { decision: 1, incident: 1, protocol: 0, job: 0 } });
  assert.deepEqual([old.unreadByType.trend, old.latestTrendAt], [0, null], "older server without trend fields");
  assert.equal(api.parseNotificationSettings({ decisionBasis: "interim", minRiskLevel: "info", includeUnrated: true, windowDays: 7, includeJobs: true }).includeTrend, true, "older server = default on");
}

// 5) 운영 상태 시계열 배지: 판정 실패 비율만(미판정은 기준 밖)
{
  const stat = (over) => ({ methodId: "ml:trend-iforest", category: "ml", modelVersionId: "v-1", enabledSince: new Date(Date.now() - 7_200_000).toISOString(), runs: 100, succeeded: 60,
    notReady: 40, failed: 0, anomalous: 3, timeouts: 0, causes: [], lastRunAt: null, elapsedP95Ms: 2000, frame: "trend", ...over });
  const now = Date.now();
  assert.equal(trendMethodBadge(stat({}), 3_600_000, now).label, "정상", "40% not_ready alone is fine");
  assert.equal(methodBadge(stat({}), 3_600_000, now).label, "점검 필요", "the row rule would flag it");
  assert.deepEqual(trendMethodBadge(stat({ failed: 3, succeeded: 57 }), 3_600_000, now), { label: "주의", tone: "warning", why: "판정 실패 3%" });
  assert.equal(trendMethodBadge(stat({ failed: 10, succeeded: 50 }), 3_600_000, now).label, "점검 필요");
  assert.equal(trendMethodBadge(stat({ runs: 0, succeeded: 0, notReady: 0 }), 3_600_000, now).label, "점검 필요", "no runs after the wait = same as rows");
}

// 창 변화 규칙 구간(trend-decision.md 17절): 종류 · 규칙 이름 · 위험도. 시계열 ML 구간은 지금 문구 그대로.
{
  const { trendModelText } = await import("../src/features/trend/TrendEpisodeDetailView.tsx");
  assert.equal(trendModelText({ methodId: "soft:trend_robust_z-0000000a", methodName: "창 변화", severity: "critical" }), "창 변화 규칙(robust z) · 창 변화 · 위험");
  assert.equal(trendModelText({ methodId: "soft:trend_robust_z-0000000a", methodName: null, severity: null }), "창 변화 규칙(robust z) · soft:trend_robust_z-0000000a");
  assert.ok(trendModelText({ methodId: "ml:trend-iforest", methodName: "Isolation Forest", severity: null }).endsWith(" · Isolation Forest"));
}
console.log("trend analysis QA passed: sidebar, list, detail, decision link card, trend notifications, trend status badge");
