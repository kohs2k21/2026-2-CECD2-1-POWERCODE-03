import assert from "node:assert/strict";
import { register } from "node:module";
import React from "react";
import { act, create } from "react-test-renderer";

// 알림 패널·배지·알림 설정 화면 시험(contracts/notifications.md, 로컬 가짜 fetch만): 응답 해석·문구, 배지(서버 미확인 수·99+·확인 불가),
// 패널(읽지 않음/전체·항목 읽음·모두 읽음·더 보기·이동 링크·빈 목록·오류·범위 안내), 설정 › 알림(불러오기·바로 저장·실패 시 서버 값 유지·알림 조회 기간 입력),
// 작업 알림(문구·탐지 설정 메뉴 배지·작업 상세 링크·모두 읽음 jobsThrough·작업 종료 때 배지 다시 조회·관리자 설정 토글).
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
globalThis.document = { addEventListener() {}, removeEventListener() {} };
globalThis.ResizeObserver = class { observe() {} unobserve() {} disconnect() {} };

const { QueryClient, QueryClientProvider } = await import("@tanstack/react-query");
const { MemoryRouter } = await import("react-router-dom");
const { AuthSessionProvider, useAuthSession } = await import("../src/services/auth/AuthSessionProvider.tsx");
const api = await import("../src/features/notifications/notificationsApi.ts");
const labels = await import("../src/features/notifications/notificationLabels.ts");
const { NotificationPanels, notificationHref } = await import("../src/features/notifications/NotificationPanels.tsx");
const { NotificationsBell } = await import("../src/features/notifications/NotificationsBell.tsx");
const { NotificationsPage } = await import("../src/features/notifications/NotificationsPage.tsx");
const { NotificationSettings } = await import("../src/features/settings/sections/NotificationSettings.tsx");

const U1 = "11111111-1111-4111-8111-111111111111", U2 = "22222222-2222-4222-8222-222222222222", U3 = "33333333-3333-4333-8333-333333333333";
const decisionItem = (over = {}) => ({ key: `job:${U1}`, type: "decision", seq: "120", reason: "risk_raised", notifiedAt: "2026-11-13T01:02:03.000000Z", unread: true,
  decision: { detailId: U2, decisionId: U2, jobId: U1, stage: "final", completeness: "complete", grade: "anomaly", riskStatus: "rated", riskLevel: "critical",
    hasUnratedEvidence: false, processId: "P01", transactionId: "TX-1" }, ...over });
const incidentItem = (over = {}) => ({ key: `incident:${U3}`, type: "incident", seq: "118", reason: "grew", notifiedAt: "2026-11-13T01:00:00.000000Z", unread: true,
  incident: { id: U3, openedAt: "2026-11-13T00:00:00.000000Z", criteria: { kind: "response_code", value: "E500", longValue: false }, memberDecisions: 12,
    riskStatus: "unrated", riskLevel: null, hasUnratedEvidence: true }, ...over });
const listBody = (items, over = {}) => ({ observedAt: "2026-11-13T01:05:00.000Z", latestSeq: "130", readThrough: "0",
  window: { events: 5000, days: 7, fromSeq: "1", truncated: false, truncatedBy: null },
  settings: { decisionBasis: "interim", minRiskLevel: "info", includeUnrated: true, windowDays: 7, includeJobs: true }, unreadCount: items.filter((item) => item.unread).length, total: items.length, nextCursor: null, items, ...over });

/** 배지 응답(종류별 수 포함, 합 = unreadCount). 종류를 주지 않으면 모두 판정 알림. */
const unreadBody = (unreadCount, over = {}, byType = { decision: unreadCount, incident: 0, protocol: 0, job: 0 }) => ({ latestSeq: "130", unreadCount, unreadByType: byType, ...over });
const J1 = "44444444-4444-4444-8444-444444444444", V1 = "55555555-5555-4555-8555-555555555555";
const jobItem = (over = {}, job = {}) => ({ key: `work:${J1}`, type: "job", seq: "119", reason: "finished", notifiedAt: "2026-11-13T01:01:30.123456Z", unread: true,
  job: { id: J1, kind: "train", status: "failed", errorCode: "insufficient_complete_training_rows", finishedAt: "2026-11-13T01:01:30.123456Z",
    configVersionId: null, failedCount: null, replacementRecommended: false, ...job }, ...over });

// 1) 응답 해석·문구
{
  assert.throws(() => api.parseNotificationList({ items: [] }), /알림 목록 응답/);
  const parsed = api.parseNotificationList(listBody([decisionItem(), incidentItem(), { key: "flow:x", type: "flow" }, decisionItem({ reason: "grew" }),
    incidentItem({ incident: { ...incidentItem().incident, memberDecisions: 0 } })]));
  assert.deepEqual(parsed.items.map((item) => item.key), [`job:${U1}`, `incident:${U3}`], "unknown type, wrong reason for a decision and empty incidents are dropped");
  assert.throws(() => api.parseNotificationList(listBody([], { settings: { decisionBasis: "final" } })), /알림 목록/);
  for (const windowDays of [0, 31, 7.5, "7", undefined]) {
    assert.throws(() => api.parseNotificationList(listBody([], { settings: { decisionBasis: "interim", minRiskLevel: "info", includeUnrated: true, windowDays } })), /알림 목록/,
      `windowDays ${windowDays} rejected`);
  }
  assert.deepEqual(api.parseNotificationList(listBody([], { window: { events: 5000, days: 1, fromSeq: "9", truncated: true, truncatedBy: "days" } })).window,
    { events: 5000, days: 1, fromSeq: "9", truncated: true, truncatedBy: "days" });
  assert.equal(api.parseNotificationList(listBody([], { window: { events: 5000, days: 7, fromSeq: "1", truncated: false, truncatedBy: "x" } })).window.truncatedBy, null);
  assert.throws(() => api.parseUnreadCount({ latestSeq: "1", unreadCount: -1 }), /알림 수/);
  assert.throws(() => api.parseUnreadCount({ latestSeq: "1", unreadCount: 1 }), /알림 수/, "per-type counts are required");
  assert.throws(() => api.parseUnreadCount(unreadBody(3, {}, { decision: 1, incident: 1, protocol: 0, job: 0 })), /알림 수/, "per-type counts must add up to the total");
  assert.throws(() => api.parseUnreadCount(unreadBody(1, {}, { decision: 1, incident: -1, protocol: 1, job: 0 })), /알림 수/);
  assert.throws(() => api.parseUnreadCount(unreadBody(2, {}, { decision: 2, incident: 0, protocol: 0 })), /알림 수/, "job count is required");
  assert.throws(() => api.parseUnreadCount(unreadBody(2, {}, { decision: 1, incident: 0, protocol: 0, job: 2 })), /알림 수/, "job count is part of the total");
  const counted = api.parseUnreadCount(unreadBody(10, { latestJobAt: "2026-11-13T01:01:30.123456Z" }, { decision: 2, incident: 1, protocol: 4, job: 3 }));
  assert.equal(api.analysisUnread(counted), 3, "analysis menu badge = decisions + incidents");
  assert.equal(api.detectionUnread(counted), 3, "detection menu badge = job notifications");
  assert.deepEqual(api.readAllRequest(counted), { through: "130", jobsThrough: "2026-11-13T01:01:30.123456Z" }, "read-all sends the job boundary of the same count");
  assert.deepEqual(api.readAllRequest(api.parseUnreadCount(unreadBody(1, { latestJobAt: "2026-11-13" }))), { through: "130" }, "malformed job boundary is not sent");
  assert.throws(() => api.parseNotificationList(listBody([], { settings: { decisionBasis: "interim", minRiskLevel: "info", includeUnrated: true, windowDays: 7 } })), /알림 목록/,
    "includeJobs is required in the list settings");
  // 작업 알림 문구(와이어프레임 notifyJob): 학습 실패·완료(버전), 비교 평가 완료(일부 실패·교체 추천 있음)·실패. ID는 앞 8자리.
  const jobText = (job) => labels.notificationText(api.parseNotificationItem(jobItem({}, job))).headline;
  assert.deepEqual([
    jobText({}),
    jobText({ errorCode: null }),
    jobText({ status: "succeeded", errorCode: null, configVersionId: V1 }),
    jobText({ status: "succeeded", errorCode: null }),
    jobText({ kind: "compare", status: "succeeded", errorCode: null, failedCount: 1, replacementRecommended: true }),
    jobText({ kind: "compare", status: "succeeded", errorCode: null, failedCount: 0, replacementRecommended: false }),
    jobText({ kind: "compare", status: "failed", errorCode: "comparison_all_items_failed" }),
  ], ["학습 44444444 실패 · insufficient_complete_training_rows", "학습 44444444 실패", "학습 44444444 완료 · 버전 55555555", "학습 44444444 완료",
    "비교 평가 44444444 완료 · 일부 실패 · 교체 추천 있음", "비교 평가 44444444 완료", "비교 평가 44444444 실패 · comparison_all_items_failed"]);
  const failedJob = api.parseNotificationItem(jobItem());
  assert.deepEqual([labels.notificationText(failedJob).subject, labels.notificationTag(failedJob), labels.showsRisk(failedJob), notificationHref(failedJob)],
    ["", "탐지 설정", false, `/detection/operations/jobs/${J1}`], "job card: one line, detection tag, no risk, job detail link");
  assert.equal(api.parseNotificationItem(jobItem({ key: `work:${U1}` })), null, "job key must match the job id");
  assert.equal(api.parseNotificationItem(jobItem({ reason: "opened" })), null);
  assert.equal(api.parseNotificationItem(jobItem({}, { kind: "evaluate" })), null, "only train and compare jobs");
  assert.equal(api.parseNotificationItem(jobItem({}, { status: "running" })), null, "only finished jobs");
  assert.equal(labels.notificationTag(api.parseNotificationItem(decisionItem())), "이상 분석");
  assert.equal(labels.includeJobsLabel, "작업 알림(학습·비교 평가)");
  const [decision, incident] = parsed.items;
  assert.deepEqual(labels.notificationText(decision), { headline: "이상 · 최종 · 위험도 상승", subject: "거래 TX-1 · 프로세스 P01" });
  assert.deepEqual(labels.notificationText(incident), { headline: "사건 · 응답코드 E500 · 판정 추가", subject: "묶인 판정 12건" });
  const withdrawn = api.parseNotificationItem(decisionItem({ reason: "withdrawn", decision: { ...decisionItem().decision, stage: "no_final", decisionId: null, detailId: U1 } }));
  assert.equal(labels.notificationText(withdrawn).headline, "철회 · 판정 실패(최종 없음)");
  const cleared = (completeness, finalSignal) => api.parseNotificationItem(decisionItem({ reason: "withdrawn",
    decision: { ...decisionItem().decision, stage: "cleared", completeness, finalSignal, grade: "normal" } }));
  assert.deepEqual([cleared("complete", "no"), cleared("partial", "unknown"), cleared("unavailable", "unknown")].map((item) => labels.notificationText(item).headline),
    ["철회 · 최종 이상 신호 없음", "철회 · 최종 정상 여부 미확인", "철회 · 최종 판정불가"], "withdrawn by a non-anomalous final uses the analysis result words");
  assert.equal(labels.showsRisk(cleared("complete", "no")), false);
  assert.equal(labels.showsRisk(withdrawn), false);
  const sign = api.parseNotificationItem(decisionItem({ reason: "opened", decision: { ...decisionItem().decision, stage: "interim", grade: "anomaly_sign", transactionId: null, processId: null } }));
  assert.deepEqual(labels.notificationText(sign), { headline: "이상 징후 · 중간 판정", subject: "PROCESS 판정" });
  assert.deepEqual([labels.riskText(decision.decision), labels.riskText(incident.incident)], ["위험", "위험도 미정"]);
  assert.deepEqual([notificationHref(decision), notificationHref(withdrawn), notificationHref(incident)], [`/analysis/d/${U2}`, `/analysis/d/${U1}`, `/analysis/incidents/${U3}`]);
  assert.deepEqual([labels.badgeText(7), labels.badgeText(99), labels.badgeText(100)], ["7", "99", "99+"]);
  assert.equal(labels.savedSettingsMessage("admin"), "관리자 계정 알림 설정 반영 · 알림 목록·배지에 바로 적용");
  const settings = api.parseMySettings({ notifications: { decisionBasis: "final_any", minRiskLevel: "warning", includeUnrated: false, windowDays: 30, includeJobs: false,
    isDefault: false, updatedAt: "x" }, widgetLayout: { layout: null, updatedAt: null } });
  assert.deepEqual([settings.notifications.decisionBasis, settings.notifications.windowDays, settings.notifications.includeJobs, settings.widgetLayout.layout], ["final_any", 30, false, null]);
}

// 2) 화면: 가짜 fetch(계정 토큰별), SSE는 열린 채 이벤트 없음.
const requests = [];
let routes = {};
globalThis.fetch = async (url, options = {}) => {
  const target = new URL(String(url), "http://local.test");
  const body = options.body ? JSON.parse(options.body) : undefined;
  requests.push({ method: options.method ?? "GET", path: target.pathname, search: target.search, body });
  if (target.pathname === "/api/pipeline/events") return new Response(new ReadableStream({ start() {} }), { headers: { "Content-Type": "text/event-stream" } });
  const handler = routes[`${options.method ?? "GET"} ${target.pathname}`];
  if (!handler) return new Response(JSON.stringify({ code: "notification_storage_unavailable" }), { status: 503 });
  const [status, value] = await handler(target, body);
  return new Response(JSON.stringify(value), { status, headers: { "Content-Type": "application/json" } });
};
const rawText = (node) => (!node ? "" : typeof node === "string" ? node : Array.isArray(node) ? node.map(rawText).join("") : rawText(node.children));
const text = (node) => rawText(node).replace(/\s+/g, " ").trim();
const tick = (ms = 10) => act(async () => new Promise((resolve) => setTimeout(resolve, ms)));
const wait = async (check, label, tries = 300) => {
  for (let i = 0; i < tries && !check(); i++) await tick();
  assert.ok(check(), label);
};
const mount = async (element, role = "user", initialEntries = undefined) => {
  let session;
  const Probe = () => {
    session = useAuthSession();
    return null;
  };
  const client = new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: Infinity }, mutations: { gcTime: Infinity } } });
  let renderer;
  await act(async () => {
    renderer = create(React.createElement(MemoryRouter, initialEntries ? { initialEntries } : null, React.createElement(QueryClientProvider, { client },
      React.createElement(AuthSessionProvider, null, React.createElement(Probe), element))));
  });
  await act(async () => session.login({ token: `${role}-token`, user: { id: `${role}-1`, email: `${role}@example.test`, userType: role, createdAt: "2026-10-01T00:00:00Z" } }));
  return { renderer, client, shown: () => text(renderer.toJSON()), cleanup: async () => { await act(async () => renderer.unmount()); client.clear(); } };
};
const buttons = (app, label) => app.renderer.root.findAll((node) => node.type === "button" && text(node.children) === label);
const click = async (button) => act(async () => button.props.onClick?.({ preventDefault() {} }));

// 2-1) 배지: 서버 미확인 수, 99 초과 99+, 조회 실패는 확인 불가.
for (const [count, status, label, badge] of [[3, 200, "알림 · 읽지 않음 3건", "3"], [120, 200, "알림 · 읽지 않음 120건", "99+"], [0, 200, "알림", null],
  [null, 503, "알림 · 읽지 않은 수 확인 불가", "?"]]) {
  routes = { "GET /api/notifications/unread-count": () => [status, status === 200 ? unreadBody(count) : { code: "notification_storage_unavailable" }] };
  const app = await mount(React.createElement(NotificationsBell));
  await wait(() => app.renderer.root.findAll((n) => n.type === "button" && n.props["aria-label"] === label).length === 1, `bell label ${label}`);
  const marks = app.renderer.root.findAll((n) => n.props?.["data-notification-badge"] !== undefined && typeof n.type === "string");
  assert.deepEqual(marks.map((n) => text(n.children)), badge === null ? [] : [badge]);
  await app.cleanup();
}
assert.ok(requests.some((r) => r.path === "/api/pipeline/events" && new URLSearchParams(r.search).get("include") === "interims,trend"), "bell listens to the decision stream (with trend episode events) for refreshes");

// 2-1b) 상단 메뉴 이상 분석 배지(와이어프레임 badgeAnalysis): 알림 버튼과 같은 조회의 판정+사건 미확인(프로토콜 제외), 99 초과 99+,
// 0·조회 실패·형식 오류는 숨김(실패는 알림 버튼 ?), 탐지 설정 배지는 없음(작업 알림 없음).
{
  const { TopNav } = await import("../src/features/navigation/TopNav.tsx");
  const nav = (role) => React.createElement(TopNav, { pathname: "/operations", role, onLogout() {}, settingsPath: "/settings" });
  for (const [role, status, body, badge, label, bell, detect = null] of [
    ["admin", 200, unreadBody(7, {}, { decision: 2, incident: 1, protocol: 4, job: 0 }), "3", "이상 분석 · 미확인 3건", "알림 · 읽지 않음 7건"],
    ["user", 200, unreadBody(150, {}, { decision: 140, incident: 10, protocol: 0, job: 0 }), "99+", "이상 분석 · 미확인 150건", "알림 · 읽지 않음 150건"],
    ["admin", 200, unreadBody(5, {}, { decision: 0, incident: 0, protocol: 5, job: 0 }), null, undefined, "알림 · 읽지 않음 5건"],
    ["user", 200, unreadBody(0), null, undefined, "알림"],
    ["user", 503, { code: "notification_storage_unavailable" }, null, undefined, "알림 · 읽지 않은 수 확인 불가"],
    ["user", 200, { latestSeq: "130", unreadCount: 2 }, null, undefined, "알림 · 읽지 않은 수 확인 불가"],
    // 탐지 설정 배지(와이어프레임 badgeDetect = 작업 알림 미확인): 관리자, 벨 합계에 포함, 메뉴 이름 `탐지 설정 · 미확인 N건`.
    ["admin", 200, unreadBody(4, {}, { decision: 1, incident: 0, protocol: 1, job: 2 }), "1", "이상 분석 · 미확인 1건", "알림 · 읽지 않음 4건", ["2", "탐지 설정 · 미확인 2건"]],
    ["admin", 200, unreadBody(120, {}, { decision: 0, incident: 0, protocol: 0, job: 120 }), null, undefined, "알림 · 읽지 않음 120건", ["99+", "탐지 설정 · 미확인 120건"]],
  ]) {
    routes = { "GET /api/notifications/unread-count": () => [status, body] };
    const app = await mount(nav(role), role);
    await wait(() => app.renderer.root.findAll((n) => n.type === "button" && n.props["aria-label"] === bell).length === 1, `bell ${bell}`);
    const navBadges = app.renderer.root.findAll((n) => n.props?.["data-nav-badge"] !== undefined && typeof n.type === "string")
      .map((n) => [n.props["data-nav-badge"], text(n.children), n.props["aria-hidden"]]);
    assert.deepEqual(navBadges, [...(badge === null ? [] : [["analysis", badge, "true"]]), ...(detect ? [["detection", detect[0], "true"]] : [])],
      `menu badges for ${JSON.stringify(body)}`);
    const analysisLink = app.renderer.root.findAll((n) => n.type === "a" && n.props.href === "/analysis")[0];
    assert.equal(analysisLink.props["aria-label"], label);
    const detectionLinks = app.renderer.root.findAll((n) => n.type === "a" && n.props.href === "/detection/operations");
    assert.equal(detectionLinks.length, role === "admin" ? 1 : 0);
    if (detectionLinks.length) assert.equal(detectionLinks[0].props["aria-label"], detect ? detect[1] : undefined);
    await app.cleanup();
  }
}

// 2-2) 패널: 읽지 않음 기본, 항목 읽음 처리, 모두 읽음, 전체 보기, 더 보기, 이동 링크.
{
  let unreadCount = 2;
  routes = {
    "GET /api/notifications/unread-count": () => [200, unreadBody(unreadCount)],
    "GET /api/notifications": (target) => {
      const view = target.searchParams.get("view"), cursor = target.searchParams.get("cursor");
      if (cursor === "next-1") return [200, listBody([incidentItem({ key: `incident:${U1}`, unread: false, incident: { ...incidentItem().incident, id: U1 } })])];
      if (view === "all") return [200, listBody([decisionItem(), incidentItem(), decisionItem({ key: `decision:${U3}`, unread: false })], { nextCursor: "next-1" })];
      return [200, listBody(unreadCount ? [decisionItem(), incidentItem()] : [])];
    },
    "POST /api/notifications/read": (_target, body) => {
      unreadCount = "through" in body ? 0 : unreadCount - body.items.length;
      return [200, unreadBody(unreadCount, { readThrough: "through" in body ? body.through : "0" })];
    },
  };
  const app = await mount(React.createElement(NotificationPanels));
  await wait(() => app.renderer.root.findAll((n) => n.props?.["data-notification"] && typeof n.type === "string").length === 2, "unread items rendered");
  // 카드: 읽음/읽지 않음 모두 흰 배경(bg-card)·다른 카드와 같은 회색 테두리(border = --border 토큰, 사용자 11/21), 읽지 않음 구분은 "읽지 않음" 글자만.
  const cardClasses = () => new Set(app.renderer.root.findAll((n) => n.props?.["data-notification"] && typeof n.type === "string").map((n) => n.props.className));
  assert.deepEqual([...cardClasses()], ["grid gap-1.5 rounded-md border bg-card px-3 py-2 text-sm"], "unread cards: white with the default gray border");
  assert.equal(new URLSearchParams(requests.filter((r) => r.path === "/api/notifications").at(-1).search).get("view"), "unread", "unread is the default view");
  assert.ok(app.shown().includes("이상 · 최종 · 위험도 상승") && app.shown().includes("사건 · 응답코드 E500 · 판정 추가") && app.shown().includes("위험도 미정"));
  const links = app.renderer.root.findAll((n) => n.type === "a").map((a) => a.props.href);
  assert.deepEqual(links, [`/analysis/d/${U2}`, `/analysis/incidents/${U3}`]);
  // 경합: 읽음 요청 전에 시작한 느린 배지 조회(읽기 전 값)는 읽음 응답 뒤에 도착해도 배지를 덮지 않는다.
  let slow = true;
  const fast = routes["GET /api/notifications/unread-count"];
  routes["GET /api/notifications/unread-count"] = async (...args) => {
    const stale = fast(...args);
    if (slow) await new Promise((resolve) => setTimeout(resolve, 150));
    return stale;
  };
  await act(async () => void app.client.invalidateQueries({ queryKey: ["notifications-unread"] }));
  await click(buttons(app, "읽음 처리")[0]);
  await wait(() => requests.some((r) => r.method === "POST"), "item read sent");
  await tick(250);
  assert.equal(app.client.getQueryData(["notifications-unread", "user-1"]).unreadCount, 1, "stale count started before the read does not overwrite it");
  assert.deepEqual(app.client.getQueryData(["notifications-unread", "user-1"]).unreadByType, { decision: 1, incident: 0, protocol: 0, job: 0, trend: 0 }, "read response carries per-type counts for the menu badge (trend 0 when the server has none)");
  slow = false;
  assert.deepEqual(requests.filter((r) => r.method === "POST").at(-1).body, { items: [{ key: `job:${U1}`, seq: "120" }] });
  await click(buttons(app, "모두 읽음")[0]);
  await wait(() => requests.filter((r) => r.method === "POST").length === 2, "read-all sent");
  assert.deepEqual(requests.filter((r) => r.method === "POST").at(-1).body, { through: "130" }, "read-all uses the server latest sequence");
  await wait(() => app.shown().includes("읽지 않은 알림이 없습니다."), "unread view empties after read-all");
  assert.equal(buttons(app, "모두 읽음")[0].props.disabled, true, "nothing left to read");
  await click(buttons(app, "전체")[0]);
  await wait(() => app.renderer.root.findAll((n) => n.props?.["data-notification"] && typeof n.type === "string").length === 3, "all view rendered");
  await click(buttons(app, "더 보기")[0]);
  await wait(() => app.renderer.root.findAll((n) => n.props?.["data-notification"] && typeof n.type === "string").length === 4, "next page appended");
  assert.deepEqual([...cardClasses()], ["grid gap-1.5 rounded-md border bg-card px-3 py-2 text-sm"], "read and unread cards share one style");
  assert.ok(requests.some((r) => r.search.includes("cursor=next-1")));
  await app.cleanup();
}

// 2-2b) 알림 페이지(/notifications, 휴대폰 첫 화면): 같은 패널 본문, 보기 = 주소 view(replace), 버튼 기본 크기, 바로가기에 돌아가기 state.
{
  routes = {
    "GET /api/notifications/unread-count": () => [200, unreadBody(1)],
    "GET /api/notifications": (target) => [200, listBody(target.searchParams.get("view") === "all" ? [decisionItem(), incidentItem({ unread: false })] : [decisionItem()])],
  };
  const { useLocation, useNavigationType } = await import("react-router-dom");
  let where;
  const Where = () => {
    const location = useLocation();
    where = { at: location.pathname + location.search, type: useNavigationType() };
    return null;
  };
  const app = await mount(React.createElement(React.Fragment, null, React.createElement(NotificationsPage), React.createElement(Where)), "user", ["/notifications?view=all"]);
  const cards = () => app.renderer.root.findAll((n) => n.props?.["data-notification"] && typeof n.type === "string");
  await wait(() => cards().length === 2, "all view from the address");
  assert.equal(app.renderer.root.findAllByType("h1").map((h) => text(h.children)).join(), "알림", "visible page title");
  assert.equal(buttons(app, "전체")[0].props["aria-pressed"], true);
  assert.ok(buttons(app, "모두 읽음")[0].props.className.split(" ").includes("h-9"), "page buttons use the default size");
  assert.ok(buttons(app, "읽음 처리")[0].props.className.split(" ").includes("h-9"));
  const linkStates = app.renderer.root.findAll((n) => typeof n.type !== "string" && n.props?.to && n.props.state).map((n) => [n.props.to, n.props.state]);
  assert.deepEqual(linkStates, [[`/analysis/d/${U2}`, { returnTo: "/notifications?view=all" }], [`/analysis/incidents/${U3}`, { returnTo: "/notifications?view=all" }]],
    "links carry the alerts page as the return address");
  await click(buttons(app, "읽지 않음")[0]);
  await wait(() => where.at === "/notifications?view=unread" && cards().length === 1, "view switch writes the address");
  assert.equal(where.type, "REPLACE", "view switch does not pile up history");
  await app.cleanup();
  // 패널(기본)은 지금 그대로: 작은 버튼, 바로가기 state 없음.
  const panel = await mount(React.createElement(NotificationPanels));
  await wait(() => panel.renderer.root.findAll((n) => n.props?.["data-notification"] && typeof n.type === "string").length === 1, "panel rendered");
  assert.ok(buttons(panel, "모두 읽음")[0].props.className.split(" ").includes("h-8"), "panel keeps small buttons");
  assert.equal(panel.renderer.root.findAll((n) => typeof n.type !== "string" && n.props?.to && n.props.state).length, 0, "panel links carry no state");
  await panel.cleanup();
}

// 2-3) 패널 오류: 목록 조회 실패는 빈 목록이 아니라 오류.
{
  routes = { "GET /api/notifications/unread-count": () => [200, unreadBody(1, { latestSeq: "1" })] };
  const app = await mount(React.createElement(NotificationPanels));
  await wait(() => app.shown().includes("알림을 불러오지 못했습니다"), "list error shown");
  assert.ok(!app.shown().includes("읽지 않은 알림이 없습니다."));
  await app.cleanup();
}

// 2-3b) 범위 안내: 최근 이벤트 수 상한이 범위를 정하면 이벤트 문구, 조회 기간이 정하면 기간 문구, 잘림 없으면 둘 다 없음.
for (const truncatedBy of ["events", "days", null]) {
  routes = {
    "GET /api/notifications/unread-count": () => [200, unreadBody(1)],
    "GET /api/notifications": () => [200, listBody([decisionItem()], { window: { events: 5000, days: 7, fromSeq: "40", truncated: truncatedBy !== null, truncatedBy } })],
  };
  const app = await mount(React.createElement(NotificationPanels));
  await wait(() => app.shown().includes("이상 · 최종 · 위험도 상승"), `list rendered (${truncatedBy})`);
  assert.equal(app.shown().includes("최근 판정 이벤트 5,000건 안의 알림만 보입니다."), truncatedBy === "events", `events notice when truncated by ${truncatedBy}`);
  assert.equal(app.shown().includes("최근 7일 안의 알림만 보입니다."), truncatedBy === "days", `days notice when truncated by ${truncatedBy}`);
  await app.cleanup();
}

// 2-4) 설정 › 알림: 서버 값 표시, 바꾸면 바로 저장(알림 설정 3값 전부), 실패하면 서버 값 유지.
{
  let stored = { decisionBasis: "interim", minRiskLevel: "info", includeUnrated: true, windowDays: 7, includeJobs: true };
  let failPut = false;
  const settingsBody = () => ({ notifications: { ...stored, isDefault: false, updatedAt: "2026-11-13T00:00:00.000000Z" }, widgetLayout: { layout: null, updatedAt: null } });
  routes = {
    "GET /api/me/settings": () => [200, settingsBody()],
    "PUT /api/me/settings": (_target, body) => {
      if (failPut) return [503, { code: "notification_storage_unavailable" }];
      stored = body.notifications;
      return [200, settingsBody()];
    },
  };
  const user = { id: "admin-1", email: "admin@example.test", userType: "admin", createdAt: "2026-10-01T00:00:00Z" };
  const app = await mount(React.createElement(NotificationSettings, { currentUser: user }), "admin");
  await wait(() => app.shown().includes("알릴 판정 기준"), "settings loaded");
  const radio = () => app.renderer.root.findAll((n) => typeof n.props?.onValueChange === "function" && n.props["aria-label"] === "알릴 판정 기준")[0];
  assert.equal(radio().props.value, "interim");
  assert.ok(app.shown().includes("중간 판정부터") && app.shown().includes("최종(부분 포함)") && app.shown().includes("최종 완료만"));
  await act(async () => radio().props.onValueChange("final_complete"));
  await wait(() => app.shown().includes("관리자 계정 알림 설정 반영 · 알림 목록·배지에 바로 적용"), "saved status");
  assert.deepEqual(requests.filter((r) => r.method === "PUT").at(-1).body, { notifications: { decisionBasis: "final_complete", minRiskLevel: "info", includeUnrated: true, windowDays: 7, includeJobs: true, includeTrend: true } });
  const select = app.renderer.root.findAll((n) => n.type === "select" && n.props.id === "notif-min-risk")[0];
  assert.deepEqual(select.findAllByType("option").map((o) => text(o.children)), ["위험", "주의 이상", "참고 이상"]);
  failPut = true;
  await act(async () => select.props.onChange({ target: { value: "critical" } }));
  await wait(() => app.shown().includes("알림 설정을 저장하지 못했습니다"), "save failure shown");
  assert.equal(app.renderer.root.findAll((n) => n.type === "select" && n.props.id === "notif-min-risk")[0].props.value, "info", "failed save keeps the stored value");
  const box = app.renderer.root.findAll((n) => typeof n.props?.onCheckedChange === "function" && n.props.id === "notif-unrated")[0];
  failPut = false;
  await act(async () => box.props.onCheckedChange(false));
  await wait(() => requests.filter((r) => r.method === "PUT").at(-1).body.notifications.includeUnrated === false, "unrated toggle saved");
  await wait(() => !app.shown().includes("알림 설정을 저장하지 못했습니다"), "error cleared after a successful save");
  // 작업 알림 토글(관리자, 와이어프레임 notifJobs에서 모델 교체 뺀 문구): 바로 저장, 다른 값은 그대로.
  const jobsBox = () => app.renderer.root.findAll((n) => typeof n.props?.onCheckedChange === "function" && n.props.id === "notif-jobs")[0];
  const jobsLabel = app.renderer.root.findAll((n) => n.type === "label" && n.props.htmlFor === "notif-jobs")[0];
  assert.deepEqual([text(jobsLabel.children), jobsBox().props.checked], ["작업 알림(학습·비교 평가)", true]);
  await act(async () => jobsBox().props.onCheckedChange(false));
  await wait(() => requests.filter((r) => r.method === "PUT").at(-1).body.notifications.includeJobs === false, "job notifications toggle saved");
  assert.deepEqual(requests.filter((r) => r.method === "PUT").at(-1).body.notifications, { decisionBasis: "final_complete", minRiskLevel: "info", includeUnrated: false, windowDays: 7, includeJobs: false, includeTrend: true });
  await wait(() => jobsBox().props.checked === false, "saved value shown");
  await app.cleanup();
}

// 2-4b) 설정 › 알림 › 알림 조회 기간: 라벨·단위만, 1~30 정수 밖이면 입력 오류 표시·저장 비활성, 저장하면 4값 전송·목록·배지 다시 조회.
{
  let stored = { decisionBasis: "final_any", minRiskLevel: "warning", includeUnrated: false, windowDays: 7, includeJobs: true };
  let unreadReads = 0;
  let failPut = false;
  const settingsBody = () => ({ notifications: { ...stored, isDefault: false, updatedAt: "2026-11-14T00:00:00.000000Z" }, widgetLayout: { layout: null, updatedAt: null } });
  routes = {
    "GET /api/me/settings": () => [200, settingsBody()],
    "PUT /api/me/settings": (_target, body) => {
      if (failPut) return [503, { code: "notification_storage_unavailable" }];
      stored = body.notifications;
      return [200, settingsBody()];
    },
    "GET /api/notifications/unread-count": () => {
      unreadReads += 1;
      return [200, unreadBody(0)];
    },
  };
  const user = { id: "user-1", email: "user@example.test", userType: "user", createdAt: "2026-10-01T00:00:00Z" };
  const app = await mount(React.createElement(React.Fragment, null, React.createElement(NotificationsBell), React.createElement(NotificationSettings, { currentUser: user })));
  await wait(() => app.shown().includes("알림 조회 기간") && unreadReads === 1, "window days field and bell loaded");
  assert.equal(app.renderer.root.findAll((n) => n.props?.id === "notif-jobs").length, 0, "job notification toggle is admin only");
  const input = () => app.renderer.root.findAll((n) => n.type === "input" && n.props.id === "notif-window-days")[0];
  const saveButton = () => buttons(app, "저장")[0];
  const label = app.renderer.root.findAll((n) => n.type === "label" && n.props.htmlFor === "notif-window-days")[0];
  assert.equal(text(label.children), "알림 조회 기간");
  const unit = app.renderer.root.findAll((n) => n.type === "span" && text(n.children) === "일"
    && n.parent.findAll((c) => c.type === "input" && c.props.id === "notif-window-days").length === 1);
  assert.equal(unit.length, 1, "unit 일 next to the input");
  assert.deepEqual([input().props.value, input().props.min, input().props.max, input().props["aria-invalid"], saveButton().props.disabled], ["7", 1, 30, undefined, true],
    "stored value shown, unchanged value cannot be saved");
  for (const bad of ["0", "31", "7.5", "", "-1", "abc"]) {
    await act(async () => input().props.onChange({ target: { value: bad } }));
    assert.deepEqual([input().props["aria-invalid"], saveButton().props.disabled], [true, true], `out of range "${bad}": invalid mark and save disabled`);
  }
  for (const edge of ["1", "30"]) {
    await act(async () => input().props.onChange({ target: { value: edge } }));
    assert.deepEqual([input().props["aria-invalid"], saveButton().props.disabled], [undefined, false], `boundary ${edge} can be saved`);
  }
  const putsBefore = requests.filter((r) => r.method === "PUT").length;
  await click(saveButton());
  await wait(() => requests.filter((r) => r.method === "PUT").length === putsBefore + 1, "window days saved");
  assert.deepEqual(requests.filter((r) => r.method === "PUT").at(-1).body,
    { notifications: { decisionBasis: "final_any", minRiskLevel: "warning", includeUnrated: false, windowDays: 30, includeJobs: true, includeTrend: true } }, "all notification values are sent");
  await wait(() => app.shown().includes("일반 사용자 계정 알림 설정 반영 · 알림 목록·배지에 바로 적용"), "saved status");
  await wait(() => unreadReads === 2, "bell count is read again after the save");
  assert.deepEqual([input().props.value, saveButton().props.disabled], ["30", true], "saved value shown, draft cleared");
  // 다른 알림 설정을 바꿔도 저장된 조회 기간을 함께 보낸다.
  const box = app.renderer.root.findAll((n) => typeof n.props?.onCheckedChange === "function" && n.props.id === "notif-unrated")[0];
  await act(async () => box.props.onCheckedChange(true));
  await wait(() => requests.filter((r) => r.method === "PUT").at(-1).body.notifications.includeUnrated === true, "unrated saved");
  assert.equal(requests.filter((r) => r.method === "PUT").at(-1).body.notifications.windowDays, 30);
  // 저장 실패: 입력값(draft)은 그대로 두고 기존 오류 표시, 다시 저장할 수 있다. 서버 저장값(30)은 바뀌지 않는다.
  failPut = true;
  await act(async () => input().props.onChange({ target: { value: "14" } }));
  await click(saveButton());
  await wait(() => app.shown().includes("알림 설정을 저장하지 못했습니다"), "window days save failure shown");
  assert.ok(app.shown().includes("저장된 설정을 그대로 유지합니다."));
  assert.deepEqual([input().props.value, input().props["aria-invalid"], saveButton().props.disabled, stored.windowDays], ["14", undefined, false, 30],
    "failed save keeps the typed value for a retry and the stored value on the server");
  failPut = false;
  await click(saveButton());
  await wait(() => !app.shown().includes("알림 설정을 저장하지 못했습니다") && stored.windowDays === 14, "retry saves the typed value");
  await wait(() => input().props.value === "14" && saveButton().props.disabled === true, "draft cleared after the retry");
  await app.cleanup();
}

// 2-5) 프로토콜 알림(contracts/protocol-settings-ui.md 5절, 합성 값): 문구, 관리자만 [정상 프로토콜에 추가]·[이상 유지], 처리된 항목은 상태 배지,
//      추가 = 그 인터페이스 프로토콜 상세를 경로를 더한 초안으로 연다(경로 없는 알림은 상세만), 이상 유지 = 서버 기록 요청.
{
  const K1 = `protocol:${"a".repeat(64)}`, K2 = `protocol:${"b".repeat(64)}`, K3 = `protocol:${"c".repeat(64)}`;
  const protocolItem = (key, over = {}) => ({ key, type: "protocol", seq: "125", reason: "first_seen", notifiedAt: "2026-11-13T01:01:00.000000Z", unread: true,
    protocol: { kind: "path_unmatched", interfaceId: "IF_SYN_A", pathKey: "CH_A:CH%3AX", channels: ["CH_A", "CH:X"], routesReason: null, protocolRuleId: "hard:proto-0000000a",
      decisionId: U2, decisions: 3, resolution: null, keptAt: null, processId: "P01", transactionId: "TX-9", ...over } });
  const parsed = api.parseNotificationItem(protocolItem(K1));
  assert.equal(parsed.type, "protocol");
  assert.equal(api.parseNotificationItem(protocolItem(K1, { channels: null })), null, "pathKey without channels is dropped");
  assert.equal(api.parseNotificationItem({ ...protocolItem(K1), key: `job:${U1}` }), null, "protocol item needs a protocol key");
  assert.deepEqual(labels.notificationText(parsed), { headline: "정상 프로토콜 확인 · 처음 보는 경로", subject: "인터페이스 IF_SYN_A · 경로 CH_A → CH:X · 판정 3건" });
  assert.equal(labels.notificationText(api.parseNotificationItem(protocolItem(K2, { kind: "interface_unregistered", interfaceId: "IF_SYN_NEW", pathKey: null, channels: null }))).headline,
    "정상 프로토콜 확인 · 등록되지 않은 인터페이스");
  assert.equal(notificationHref(parsed), `/analysis/d/${U2}`, "move link opens the latest decision");
  const items = [protocolItem(K1), protocolItem(K2, { kind: "interface_unregistered", interfaceId: "IF_SYN_NEW", pathKey: null, channels: null, routesReason: "chain_broken" }),
    protocolItem(K3, { interfaceId: "IF_SYN_B", resolution: "kept", unread: false })];
  routes = {
    "GET /api/notifications/unread-count": () => [200, unreadBody(2, {}, { decision: 0, incident: 0, protocol: 2 })],
    "GET /api/notifications": () => [200, listBody(items)],
    "POST /api/notifications/protocol-alerts/keep": () => [200, unreadBody(1, { key: K1, keptThroughSeq: "125", keptAt: "x", keptBy: "admin-1", alreadyKept: false }, { decision: 0, incident: 0, protocol: 1 })],
    "POST /api/notifications/read": () => [200, unreadBody(1, { readThrough: "0" }, { decision: 0, incident: 0, protocol: 1 })],
  };
  const { useLocation } = await import("react-router-dom");
  let location;
  const Where = () => { location = useLocation(); return null; };
  const panel = () => React.createElement(React.Fragment, null, React.createElement(Where), React.createElement(NotificationPanels));
  const asUser = await mount(panel(), "user");
  await wait(() => asUser.shown().includes("정상 프로토콜 확인 · 처음 보는 경로"), "protocol items rendered");
  assert.equal(buttons(asUser, "이상 유지").length, 0, "actions are admin only");
  await asUser.cleanup();
  const app = await mount(panel(), "admin");
  await wait(() => buttons(app, "이상 유지").length === 2, "two unresolved items have actions");
  assert.ok(app.shown().includes("이상 유지됨"), "resolved item shows its state instead of actions");
  await click(buttons(app, "이상 유지")[0]);
  // 확인창(되돌릴 수 없는 전역 기록) 뒤에만 요청한다. 대화상자 본문은 포털이라 확인창 요소의 props로 확인한다.
  const confirm = () => app.renderer.root.findAll((n) => typeof n.props?.onConfirm === "function" && n.props.title === "이상 유지")[0];
  assert.ok(confirm(), "keep asks for confirmation");
  assert.equal(requests.filter((r) => r.path === "/api/notifications/protocol-alerts/keep").length, 0, "no request before confirming");
  assert.equal(confirm().props.actionText, "이상 유지");
  const { keepConfirmMessage } = await import("../src/features/notifications/NotificationPanels.tsx");
  assert.equal(keepConfirmMessage(parsed), "IF_SYN_A · CH_A → CH:X 알림을 이상으로 유지합니다. 같은 경로는 다시 알리지 않으며 되돌릴 수 없습니다(모든 관리자에게 적용).");
  await act(async () => confirm().props.onConfirm());
  await wait(() => requests.some((r) => r.path === "/api/notifications/protocol-alerts/keep"), "keep request");
  assert.deepEqual(requests.filter((r) => r.path === "/api/notifications/protocol-alerts/keep").at(-1).body, { interfaceId: "IF_SYN_A", pathKey: "CH_A:CH%3AX" });
  await click(buttons(app, "정상 프로토콜에 추가")[0]);
  await wait(() => location.pathname === "/detection/rules/protocols/IF_SYN_A", "add opens the protocol detail");
  assert.deepEqual(location.state, { returnTo: "/detection/rules/protocols", alertPath: { channels: ["CH_A", "CH:X"], decisionId: U2 } });
  await click(buttons(app, "정상 프로토콜에 추가")[1]);
  await wait(() => location.pathname === "/detection/rules/protocols/IF_SYN_NEW", "routes [] alert opens the detail only");
  assert.deepEqual(location.state, { returnTo: "/detection/rules/protocols" });
  await app.cleanup();
}

// 2-5b) 단계 구성 알림 v2(protocol-settings-ui.md 4.1·5.1절, notifications.md v2, 합성 값): 등급 "확인 필요"/"참고", 바뀐 단계 비교, 처리 상태 배지,
//       관리자 [정상 프로토콜에 추가](상세로 이동 + 미리 반영할 구성 전달)·[이상으로 확정](확인창 문장 = 재판정 없음 → 저장 본문), 이전 형식 항목이면 확정 버튼 숨김.
{
  const Q = (c) => `protocol:${c.repeat(64)}`;
  const D1 = "66666666-6666-4666-8666-666666666666";
  const P = (n) => `IF_SYN_CARD_PR00${n}`;
  const stage = (n, over = {}) => ({ processId: P(n), dependsOn: n === 1 ? null : P(n - 1), adapterType: "HTTP", channelId: `CH_${"ABC"[n - 1]}`, status: "known", ...over });
  // reviewVersion은 protocol 객체 안(API 구현과 같은 자리).
  const v2 = (key, over = {}, item = {}) => ({ key, type: "protocol", seq: "126", reason: "first_seen", notifiedAt: "2026-12-14T01:01:00.000000Z", unread: true,
    protocol: { reviewVersion: 2, kind: "stage_changed", level: "review", interfaceId: "IF_SYN_CARD", protocolRuleId: "hard:proto-0000000c", ruleSetRevision: 40,
      compositionKey: `${P(1)}::HTTP:CH_A|${P(2)}:${P(1)}:DB.WRITER:CH_B`,
      stages: [stage(1), stage(2, { adapterType: "DB.WRITER", status: "changed", registered: { dependsOn: P(1), adapterType: "HTTP", channelId: "CH_B" } })],
      auxiliary: ["IF_SYN_CARD_STUB"], processCount: 2, stagesReason: null, decisionId: D1, decisions: 4, resolution: null, processId: P(1), transactionId: "TX-SYN-1", ...over }, ...item });
  const items = [
    v2(Q("1")),
    v2(Q("2"), { kind: "combination_new", level: "info", compositionKey: `${P(1)}::HTTP:CH_A`, stages: [stage(1)], processCount: 1, decisions: 2 }),
    v2(Q("3"), { kind: "interface_new", interfaceId: "IF_SYN_NEW", protocolRuleId: null, compositionKey: null, stages: [], processCount: null, stagesReason: null, decisions: 1 }),
    v2(Q("4"), { kind: "interface_new", interfaceId: "IF_SYN_OLD", protocolRuleId: null, compositionKey: "IF_SYN_OLD_PR001::HTTP:CH_A",
      stages: [{ processId: "IF_SYN_OLD_PR001", dependsOn: null, adapterType: "HTTP", channelId: "CH_A", status: "new" }], processCount: 1 }),
    v2(Q("5"), { resolution: "added" }, { unread: false }),
    v2(Q("6"), { resolution: "confirmed" }, { unread: false }),
    { key: Q("7"), type: "protocol", seq: "120", reason: "first_seen", notifiedAt: "2026-12-13T01:01:00.000000Z", unread: true,
      protocol: { reviewVersion: 1, kind: "path_unmatched", interfaceId: "IF_SYN_OLD", pathKey: "CH_A", channels: ["CH_A"], routesReason: null, protocolRuleId: "hard:proto-0000000d",
        decisionId: U2, decisions: 1, resolution: null, keptAt: null, processId: "P01", transactionId: "TX-9" } },
  ];
  // 파서·문구
  const parsed = api.parseNotificationItem(items[0]);
  assert.equal(parsed.reviewVersion, 2);
  assert.deepEqual(labels.notificationText(parsed), { headline: "정상 프로토콜 확인 · 단계 구성 변경 확인 필요", subject: "인터페이스 IF_SYN_CARD · 바뀐 단계 1 · 새 단계 0 · 판정 4건" });
  assert.equal(labels.notificationText(api.parseNotificationItem(items[1])).headline, "정상 프로토콜 확인 · 처음 보는 조합(참고)");
  assert.deepEqual(labels.notificationText(api.parseNotificationItem(items[2])), { headline: "정상 프로토콜 확인 · 등록되지 않은 인터페이스 확인 필요", subject: "인터페이스 IF_SYN_NEW · 비교할 단계가 없음(모두 보조 단계) · 판정 1건" });
  assert.equal(labels.notificationText(api.parseNotificationItem(v2(Q("8"), { stages: [], compositionKey: null, stagesReason: "stages_incomplete" }))).subject, "인터페이스 IF_SYN_CARD · 구성을 만들 수 없음 · 단계 행 빠짐 · 판정 4건");
  assert.equal(api.parseNotificationItem(v2(Q("9"), { level: "info" })), null, "level must match the kind");
  assert.equal(api.parseNotificationItem(v2(Q("9"), { decisions: 0 })), null);
  assert.equal(api.parseNotificationItem({ ...items[0], protocol: { ...items[0].protocol, reviewVersion: 3 } }), null, "unknown version is dropped");
  assert.equal(api.parseNotificationItem({ ...items[0], reviewVersion: 2, protocol: { ...items[0].protocol, reviewVersion: undefined } }), null,
    "version is read inside protocol (a v2 body without it is not a valid v1 item either)");
  assert.equal(api.parseNotificationItem(items[6]).reviewVersion, 1, "v1 item stays v1");
  // 화면(관리자): 현재 룰 세트 — IF_SYN_CARD 새 형식, IF_SYN_OLD 이전 형식
  const hard = [{ id: "hard:unregistered-interface", methodVersion: "unregistered-interface-v1", displayName: "등록되지 않은 인터페이스", conditionText: "x", severity: "critical", enabled: true, editable: ["enabled", "severity"] }];
  const cardEntry = { id: "hard:proto-0000000c", interfaceId: "IF_SYN_CARD", stages: [{ processId: P(1), dependsOn: null, adapterType: "HTTP", channelId: "CH_A" }, { processId: P(2), dependsOn: P(1), adapterType: "HTTP", channelId: "CH_B" }],
    compositions: [[P(1), P(2)]], confirmedAnomalies: [], severity: "critical", enabled: true, source: null, createdAtRevision: 3, updatedAtRevision: 3 };
  const oldEntry = { id: "hard:proto-0000000d", interfaceId: "IF_SYN_OLD", paths: [{ channels: ["CH_A", "CH_B"], source: null }], severity: "critical", enabled: true, source: null, createdAtRevision: 3, updatedAtRevision: 3 };
  const ruleSet = (revision) => ({ contractVersion: "rule-set-v1", revision, contentHash: "a".repeat(64), contentHashVersion: 5, savedAt: "2026-12-14T00:00:00Z", savedBy: { actorId: "1", displayName: "admin@example.test" },
    restoredFromRevision: null, catalogVersion: "method-catalog-v2", protocolOptions: { auxiliarySuffixes: ["_DEV", "_GW", "_STUB"] },
    counts: { hardEnabled: 1, hardTotal: 1, softEnabled: 0, softTotal: 0, relationEnabled: 0, relationTotal: 0, protocolEnabled: 2, protocolTotal: 2 },
    hardRules: hard, softRules: [], relationRules: [], protocolRules: [cardEntry, oldEntry] });
  routes = {
    "GET /api/notifications/unread-count": () => [200, unreadBody(5, {}, { decision: 0, incident: 0, protocol: 5, job: 0 })],
    "GET /api/notifications": () => [200, listBody(items)],
    "GET /api/rule-set": () => [200, ruleSet(40)],
    "POST /api/rule-set/preview": () => [200, { valid: true, summary: {}, hardDisabledAfterSave: [], warnings: [],
      changes: [{ type: "protocol_updated", id: "hard:proto-0000000c", interfaceId: "IF_SYN_CARD", diff: { stagesAdded: [], stagesRemoved: [], stagesChanged: [], compositionsAdded: [], compositionsRemoved: [],
        confirmedAdded: [items[0].protocol.compositionKey], confirmedRemoved: [] } }] }],
    "PUT /api/rule-set": () => [200, { revision: 41, contentHash: "b".repeat(64), appliedAt: "x", changes: [] }],
  };
  const { useLocation } = await import("react-router-dom");
  const { RuleSaveDialog } = await import("../src/features/detection/rules/RuleDialogs.tsx");
  let location;
  const Where = () => { location = useLocation(); return null; };
  const panel = () => React.createElement(React.Fragment, null, React.createElement(Where), React.createElement(NotificationPanels));
  const asUser = await mount(panel(), "user");
  await wait(() => asUser.shown().includes("단계 구성 변경 확인 필요"), "v2 items rendered for users");
  assert.equal(buttons(asUser, "이상으로 확정").length + buttons(asUser, "정상 프로토콜에 추가").length, 0, "actions are admin only");
  await asUser.cleanup();
  const app = await mount(panel(), "admin");
  await wait(() => buttons(app, "이상으로 확정").length === 2, "confirm buttons once the rule set is read");
  const levels = app.renderer.root.findAll((n) => typeof n.type === "string" && n.props["data-review-level"] !== undefined);
  assert.deepEqual(levels.map((n) => [n.props["data-review-level"], text(n.children)]),
    [["review", "확인 필요"], ["info", "참고"], ["review", "확인 필요"], ["review", "확인 필요"], ["review", "확인 필요"], ["review", "확인 필요"]]);
  const diff = app.renderer.root.findAll((n) => typeof n.type === "string" && n.props["data-stage-status"] !== undefined).map((n) => text(n.children));
  assert.ok(diff.includes(`${P(2)} 바뀜 · 어댑터 HTTP → DB.WRITER`), diff.join(" / "));
  assert.ok(diff.includes("IF_SYN_OLD_PR001 새 단계 · 앞 단계 시작 · 어댑터 HTTP · 채널 CH_A"));
  const resolutions = app.renderer.root.findAll((n) => typeof n.type === "string" && n.props["data-protocol-resolution"] !== undefined).map((n) => text(n.children));
  assert.deepEqual(resolutions, ["정상 프로토콜에 추가됨", "이상으로 확정됨"]);
  // 버튼: 처리 전 v2 4개 + v1 1개 = [정상 프로토콜에 추가] 5개, [이상으로 확정]은 구성 키 있고 이전 형식이 아닌 2개(IF_SYN_CARD 둘), v1 [이상 유지] 그대로
  assert.equal(buttons(app, "정상 프로토콜에 추가").length, 5);
  assert.equal(buttons(app, "이상 유지").length, 1);
  // [정상 프로토콜에 추가] → 상세(미리 반영할 구성)
  await click(buttons(app, "정상 프로토콜에 추가")[0]);
  await wait(() => location.pathname === "/detection/rules/protocols/IF_SYN_CARD", "add opens the detail");
  assert.deepEqual(location.state, { returnTo: "/detection/rules/protocols",
    alertStages: { decisionId: D1, compositionKey: items[0].protocol.compositionKey, stages: items[0].protocol.stages, processCount: 2 } });
  await click(buttons(app, "정상 프로토콜에 추가")[2]);
  await wait(() => location.pathname === "/detection/rules/protocols/IF_SYN_NEW", "stages [] alert opens the detail only");
  assert.deepEqual(location.state, { returnTo: "/detection/rules/protocols" });
  // [이상으로 확정] → 확인창(재판정 없음 문장) → 저장 본문
  await click(buttons(app, "이상으로 확정")[0]);
  await wait(() => app.renderer.root.findAllByType(RuleSaveDialog).length === 1, "confirm dialog");
  const dialog = app.renderer.root.findByType(RuleSaveDialog);
  assert.equal(dialog.props.pending.title, "이상으로 확정");
  assert.equal(dialog.props.pending.lead, "IF_SYN_CARD의 이 구성을 이상으로 확정합니다. 저장한 뒤 시작하는 판정부터 같은 구성을 이상으로 판정합니다. 이미 정상으로 기록된 같은 구성의 판정은 다시 판정하지 않습니다.");
  assert.equal(requests.filter((r) => r.method === "PUT" && r.path === "/api/rule-set").length, 0, "no save before confirming");
  const preview = requests.filter((r) => r.path === "/api/rule-set/preview").at(-1).body;
  assert.deepEqual(preview.protocolRules.find((rule) => rule.interfaceId === "IF_SYN_CARD").confirmedAnomalies, [items[0].protocol.compositionKey]);
  assert.deepEqual(preview.protocolRules.find((rule) => rule.interfaceId === "IF_SYN_OLD").paths, [{ channels: ["CH_A", "CH_B"] }], "other items as they are");
  await act(async () => dialog.props.pending.run(false));
  await wait(() => requests.some((r) => r.method === "PUT" && r.path === "/api/rule-set"), "save request");
  const saved = requests.filter((r) => r.method === "PUT" && r.path === "/api/rule-set").at(-1).body;
  assert.deepEqual([saved.expectedRevision, saved.protocolRules[0].confirmedAnomalies], [40, [items[0].protocol.compositionKey]]);
  await app.cleanup();
  // 행이 빠진 거래의 구성: 확인창에 경고를 더하고, 항목이 없으면 확정 전용 항목을 만든다는 문장도
  const { confirmAnomalyMessage } = await import("../src/features/detection/rules/protocols/protocolReview.ts");
  assert.ok(confirmAnomalyMessage("IF_SYN_NEW", true, true).endsWith("이 인터페이스에 이상으로 확정한 구성만 있는 항목을 만듭니다. 이 구성은 단계 행이 빠진 거래에서 나왔습니다. 확정하면 그 뒤 같은 모양으로 단계 행이 빠진 거래도 이상으로 판정합니다."));
}

// 2-6) 작업 알림 패널(관리자, 합성 값): 카드 문구·탐지 설정 표시·위험도 없음·작업 상세 링크, 항목 읽음은 work: 키, 모두 읽음은 jobsThrough 포함.
{
  let unreadCount = 2;
  const latestJobAt = "2026-11-13T01:01:30.123456Z";
  routes = {
    "GET /api/notifications/unread-count": () => [200, unreadBody(unreadCount, { latestJobAt }, { decision: unreadCount ? 1 : 0, incident: 0, protocol: 0, job: unreadCount ? unreadCount - 1 : 0 })],
    "GET /api/notifications": () => [200, listBody(unreadCount ? [decisionItem(), jobItem({}, { kind: "compare", status: "succeeded", errorCode: null, failedCount: 2, replacementRecommended: true })] : [],
      { latestJobAt })],
    "POST /api/notifications/read": (_target, body) => {
      unreadCount = "through" in body ? 0 : unreadCount - body.items.length;
      return [200, unreadBody(unreadCount, { latestJobAt, readThrough: "0" }, { decision: unreadCount ? 1 : 0, incident: 0, protocol: 0, job: 0 })];
    },
  };
  const app = await mount(React.createElement(NotificationPanels), "admin");
  await wait(() => app.shown().includes("비교 평가 44444444 완료 · 일부 실패 · 교체 추천 있음"), "job card rendered");
  const card = app.renderer.root.findAll((n) => n.props?.["data-notification"] === `work:${J1}` && typeof n.type === "string")[0];
  assert.ok(text(card.children).includes("탐지 설정") && !text(card.children).includes("위험도"), "job card: detection tag, no risk badge");
  assert.deepEqual(card.findAll((n) => n.type === "a").map((a) => a.props.href), [`/detection/operations/jobs/${J1}`]);
  const readButton = card.findAll((n) => n.type === "button" && text(n.children) === "읽음 처리")[0];
  await click(readButton);
  await wait(() => requests.filter((r) => r.method === "POST").at(-1)?.body?.items?.[0]?.key === `work:${J1}`, "job item read sent");
  assert.deepEqual(requests.filter((r) => r.method === "POST").at(-1).body, { items: [{ key: `work:${J1}`, seq: "119" }] });
  await click(buttons(app, "모두 읽음")[0]);
  await wait(() => "through" in (requests.filter((r) => r.method === "POST").at(-1).body ?? {}), "read-all sent");
  assert.deepEqual(requests.filter((r) => r.method === "POST").at(-1).body, { through: "130", jobsThrough: latestJobAt }, "read-all carries the job boundary");
  await app.cleanup();
}

// 2-7) 작업 종료 반영(새 연결 없음): 화면이 읽는 작업 조회에서 대기·실행 중이던 작업이 완료·실패로 바뀌면 배지를 다시 조회한다. 처음 보는 완료 작업은 다시 조회하지 않는다.
{
  let reads = 0;
  routes = { "GET /api/notifications/unread-count": () => { reads += 1; return [200, unreadBody(0)]; } };
  const app = await mount(React.createElement(NotificationsBell), "admin");
  await wait(() => reads === 1, "bell loaded");
  const jobsKey = ["jobs", "admin-1", "all", "all"];
  await act(async () => void app.client.setQueryData(jobsKey, { items: [{ id: J1, status: "running" }, { id: U1, status: "succeeded" }], nextCursor: null, pages: 1 }));
  await tick(30);
  assert.equal(reads, 1, "already finished or still running: no refresh");
  await act(async () => void app.client.setQueryData(jobsKey, { items: [{ id: J1, status: "succeeded" }, { id: U1, status: "succeeded" }], nextCursor: null, pages: 1 }));
  await wait(() => reads === 2, "running → succeeded refreshes the badge");
  await act(async () => void app.client.setQueryData(["comparison", "admin-1", U2], { jobId: U2, status: "running" }));
  await act(async () => void app.client.setQueryData(["comparison", "admin-1", U2], { jobId: U2, status: "failed" }));
  await wait(() => reads === 3, "comparison detail running → failed refreshes the badge");
  await act(async () => void app.client.setQueryData(["job", "other-1", U3], { id: U3, status: "running" }));
  await act(async () => void app.client.setQueryData(["job", "other-1", U3], { id: U3, status: "failed" }));
  await tick(30);
  assert.equal(reads, 3, "another account's cache entry is ignored");
  await app.cleanup();
}

console.log("notifications page QA passed: alerts page (address view, default-size buttons, return state), parsers and wording, bell badge (count, 99+, unknown), analysis menu badge (decisions + incidents, 99+, hidden at 0/error), panel views/read/read-all/more/links/errors/range notice, notification settings save and failure, window days input (bounds, save, refresh), protocol alerts (wording, admin actions, add → detail, keep), stage-composition alerts v2 (level, stage diff, resolution, add → detail with stages, confirm dialog without re-decision → save body), job notifications (wording, detection menu badge, job detail link, read-all jobsThrough, refresh on job finish, admin toggle)");
