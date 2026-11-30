import assert from "node:assert/strict";
import { register } from "node:module";
import React from "react";
import { act, create } from "react-test-renderer";

// 운영 설정·모델 교체 화면 통합(로컬 가짜 fetch만): 방법별 작동 상태 배지(정상·주의·점검 필요·첫 실행 대기), 판정 정책 비노출, 운영에서 제외·복원 요청 본문과
// 결과·실패 안내, 모델 교체 3단계(가짜 비교 API 응답을 근거로 replace 본문, 추천 stale 거절, v1 비교 결과로 3단계까지), 비교 API가 없으면 2단계에서 막힘.
register("./svg-loader.mjs", import.meta.url);
globalThis.React = React;
globalThis.IS_REACT_ACT_ENVIRONMENT = true;
await import("react-hot-toast");
const storage = new Map();
globalThis.window = {
  location: { origin: "http://local.test" },
  localStorage: { getItem: (key) => storage.get(key) ?? null, setItem: (key, value) => storage.set(key, value), removeItem: (key) => storage.delete(key) },
  sessionStorage: { getItem: () => null, setItem() {}, removeItem() {} },
  addEventListener() {},
  removeEventListener() {},
  setTimeout,
  clearTimeout,
  matchMedia: () => ({ matches: false, addEventListener() {}, removeEventListener() {} }),
};
globalThis.document = { addEventListener() {}, removeEventListener() {} };
globalThis.HTMLFormElement = class {};
globalThis.ResizeObserver = class {
  observe() {}
  unobserve() {}
  disconnect() {}
};

const { readFile } = await import("node:fs/promises");
const { QueryClient, QueryClientProvider } = await import("@tanstack/react-query");
const { createMemoryRouter, Link, RouterProvider } = await import("react-router-dom");
const { Dialog } = await import("../src/components/ui/dialog.tsx");
const { Checkbox } = await import("../src/components/ui/checkbox.tsx");
const { RadioGroup } = await import("../src/components/ui/radio-group.tsx");
const { AuthSessionProvider } = await import("../src/services/auth/AuthSessionProvider.tsx");
const { appRoutes } = await import("../src/app/appRoutes.tsx");
const { useDraftStore } = await import("../src/stores/draftStore.ts");
const { activeSetErrorText } = await import("../src/features/detection/operations/activeSetResult.tsx");
const sample = await import("./evaluations-sample.ts");
const { evaluationResponse } = await import("./evaluations-fake-api.mjs");
const { methodBadge } = await import("../src/features/detection/operations/methodStatus.ts");

const catalog = JSON.parse(await readFile(new URL("../../contracts/method-catalog.json", import.meta.url), "utf8"));
const json = (body, status = 200) => new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });
const [V_ACTIVE, V_EXP7, , V_PREVIOUS] = sample.compareVersions.map((version) => version.id);
const SOURCE = "11111111-1111-4111-8111-111111111111";
const EVAL7 = "e7e7e7e7-1111-4111-8111-111111111111";
const now = Date.now();
const iso = (minutesAgo) => new Date(now - minutesAgo * 60_000).toISOString();
const actor = { actorId: "1", displayName: "admin@example.test" };

// 단위 기준(사용자 9.7·9.8): 실행 0은 적용 뒤 대기 시간 안이면 첫 실행 대기, 지나면 점검 필요. 미판정 10% 점검 필요, 2% 주의(기한 초과 2%도 주의).
const stat = (overrides) => ({ methodId: "x", category: "hard", modelVersionId: null, enabledSince: iso(600), runs: 100, succeeded: 100, notReady: 0, failed: 0, anomalous: 0, timeouts: 0, causes: [], lastRunAt: iso(1), elapsedP95Ms: 2, ...overrides });
assert.equal(methodBadge(stat({ runs: 0, enabledSince: iso(10) }), 3_600_000, now).label, "적용됨 · 첫 실행 대기");
assert.deepEqual(methodBadge(stat({ runs: 0, enabledSince: iso(61) }), 3_600_000, now), { label: "점검 필요", tone: "critical", why: "실행 없음" });
assert.equal(methodBadge(stat({ runs: 0, enabledSince: null }), 3_600_000, now).label, "점검 필요", "unknown start is not shown as waiting");
assert.deepEqual(methodBadge(stat({ succeeded: 90, notReady: 6, failed: 4 }), 3_600_000, now), { label: "점검 필요", tone: "critical", why: "미판정 10%" });
assert.equal(methodBadge(stat({ succeeded: 98, notReady: 2 }), 3_600_000, now).label, "주의");
assert.equal(methodBadge(stat({ timeouts: 2 }), 3_600_000, now).label, "주의");
assert.equal(methodBadge(stat({ succeeded: 99, notReady: 1 }), 3_600_000, now).label, "정상");

const version = (id, overrides = {}) => ({
  id, sourceId: SOURCE, schemaVersion: 2, displayName: sample.compareVersions.find((item) => item.id === id)?.displayName ?? null, contentHash: "c".repeat(64), createdAt: "2026-11-01T00:00:00Z",
  modelKey: "iforest", active: false, activeSince: null, createdFrom: { kind: "train", trainJobId: null }, executable: true,
  methods: [{ methodId: "ml:iforest", enabled: true, status: "supported", executable: { process: true, window: true }, executableReason: null }],
  trainingSelection: { trainingPeriod: { from: "2026-10-01T00:00:00Z", until: "2026-11-01T00:00:00Z", timeBasis: "persisted_at" }, excludedIntervalCount: 0 },
  modelSummary: { featureCount: 6, parameters: { n_estimators: 128 }, thresholdValue: "0.58" },
  latestEvaluation: { evaluationId: EVAL7, applicability: "valid", completedAt: "2026-11-02T00:00:00Z" },
  applicationEligibility: { eligible: true, evaluationId: EVAL7, reason: null }, ...overrides,
});
const versions = [version(V_EXP7), version(V_ACTIVE, { active: true }), version(V_PREVIOUS, { applicationEligibility: { eligible: false, evaluationId: null, reason: "no_eligible_evaluation" } })];
const hard = (id, name, enabled = true) => ({ id, methodVersion: "v1", displayName: name, conditionText: `${name} 조건`, severity: "critical", enabled, editable: ["enabled"] });
const ruleSet = {
  revision: 13, contentHash: "a".repeat(64), contentHashVersion: 2, savedAt: iso(120), savedBy: actor, restoredFromRevision: null,
  counts: { hardEnabled: 2, hardTotal: 3, softEnabled: 2, softTotal: 2 },
  hardRules: [hard("hard:process-status", "상태가 S가 아님"), hard("hard:negative-duration", "시각 역전"), hard("hard:count-conservation", "건수 합계", false)],
  softRules: [
    { id: "soft:error_ratio-1", name: "오류 비율", field: "error_ratio", operator: "gt", threshold: 0.2, unit: "ratio", severity: "critical", enabled: true },
    { id: "soft:total_count-2", name: "총 건수", field: "total_count", operator: "gte", threshold: 100, unit: "count", severity: "info", enabled: true },
  ],
};
const model = { configVersionId: V_ACTIVE, modelKey: "iforest", displayName: "V4", activatedAtRevision: 7 };
let operational;
const freshState = () => ({
  ruleSet: { revision: 13, contentHash: "a".repeat(64), contentHashVersion: 2, savedAt: iso(120), savedBy: actor },
  activeModelSet: { revision: 7, models: [model], changedAt: iso(300), changedBy: actor, restoredFromRevision: null },
  detectionPolicy: { revision: 0, policy: { version: 2, policyKey: "category-k-of-n-or-v1", k: { hard: 1, soft: 1, ml: 1 }, deadlineMs: 3000 }, isDefault: true },
  readAt: iso(0),
});
const report = (period) => ({
  period, from: iso(60), until: iso(0), firstRunWaitMs: 3_600_000, ruleSetRevision: 13, activeModelSetRevision: 7,
  decisionCount: 200, legacyDecisionCount: 0, failedWithoutDecision: { count: 4, byCode: [{ code: "operational_state_unavailable", count: 2 }, { code: "job_failed", count: 1 }, { code: "rule_set_hash_mismatch", count: 1 }] },
  methods: [
    stat({ methodId: "hard:process-status", runs: 200, succeeded: 200, anomalous: 3 }),
    stat({ methodId: "hard:negative-duration", runs: 200, succeeded: 194, notReady: 6, causes: [{ cause: "input_invalid", count: 6 }] }),
    stat({ methodId: "soft:error_ratio-1", category: "soft", runs: 200, succeeded: 170, failed: 30, causes: [{ cause: "input_invalid", count: 30 }] }),
    stat({ methodId: "soft:total_count-2", category: "soft", runs: 0, succeeded: 0, enabledSince: iso(5), lastRunAt: null, elapsedP95Ms: null }),
    stat({ methodId: "ml:iforest", category: "ml", modelVersionId: V_ACTIVE, runs: 200, succeeded: 199, notReady: 1, timeouts: 1, causes: [{ cause: "timeout", count: 1 }], elapsedP95Ms: 1440 }),
  ],
});
const historyItem = (revision, models, changes, extra = {}) => ({ revision, changedAt: iso(1000 - revision), changedBy: actor, note: null, restoredFromRevision: null, changes, summary: {}, snapshot: { models }, ...extra });
const history = {
  items: [
    historyItem(7, [model], [{ type: "replaced", configVersionId: V_ACTIVE, modelKey: "iforest", displayName: "V4", previousConfigVersionId: V_PREVIOUS, previousDisplayName: "V3" }]),
    historyItem(6, [{ ...model, configVersionId: V_PREVIOUS, displayName: "V3", activatedAtRevision: 6 }], [{ type: "activated", configVersionId: V_PREVIOUS, modelKey: "iforest", displayName: "V3" }]),
    historyItem(0, [], []),
  ],
  pagination: { limit: 50, hasMore: false, nextCursor: null },
};

const requested = [];
let routes;
const fake = { up: true };
let currentUser;
globalThis.fetch = async (url, options = {}) => {
  const target = new URL(String(url), "http://local.test");
  requested.push({ path: target.pathname, search: target.search, method: options.method ?? "GET", body: options.body ? JSON.parse(options.body) : undefined });
  if (target.pathname === "/api/auth/me") return json({ user: currentUser });
  // 비교 목록 응답을 상태 코드로 바꾸는 시험용 덮어쓰기(routes의 `GET /api/comparisons`가 있으면 그것이 먼저).
  const comparisonsOverride = target.pathname === "/api/comparisons" && routes[`GET /api/comparisons`];
  if (comparisonsOverride) return comparisonsOverride(target, options);
  const evaluation = evaluationResponse(sample, fake, options.method ?? "GET", target, options.body ? JSON.parse(options.body) : undefined);
  if (evaluation) return evaluation;
  const handler = routes[`${options.method ?? "GET"} ${target.pathname}`];
  return handler ? handler(target, options) : json({ code: "unavailable" }, 503);
};
const baseRoutes = (overrides = {}) => ({
  "GET /api/operational-state": () => json(operational),
  "GET /api/rule-set": () => json(ruleSet),
  "GET /api/jobs/capabilities": () => json({ methodCatalog: catalog, snapshot: { timeBasis: "persisted_at" } }),
  "GET /api/operations/method-status": (target) => json(report(target.searchParams.get("period"))),
  "GET /api/active-models/history": () => json(history),
  "GET /api/configurations": () => json({ items: versions, pagination: { limit: 50, hasMore: false, nextCursor: null } }),
  ...overrides,
});
const rawText = (node) => (!node ? "" : typeof node === "string" ? node : Array.isArray(node) ? node.map(rawText).join("") : rawText(node.children));
const text = (node) => rawText(node).replace(/\s+/g, " ").trim();
const tick = (ms = 10) => act(async () => new Promise((resolve) => setTimeout(resolve, ms)));
const wait = async (check, label, tries = 150) => {
  for (let i = 0; i < tries && !check(); i++) await tick();
  assert.ok(check(), label);
};
const mount = async (path, { up = true, state } = {}) => {
  fake.up = up;
  currentUser = { id: "admin-1", email: "admin@example.test", userType: "admin", createdAt: "2026-10-01T00:00:00Z" };
  storage.set("token", "token-admin");
  useDraftStore.getState().reset();
  const client = new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: Infinity } } });
  const router = createMemoryRouter(appRoutes, { initialEntries: [state ? { pathname: path.split("?")[0], search: path.includes("?") ? `?${path.split("?")[1]}` : "", state } : path] });
  let renderer;
  await act(async () => {
    renderer = create(React.createElement(QueryClientProvider, { client }, React.createElement(AuthSessionProvider, null, React.createElement(RouterProvider, { router }))), { createNodeMock: () => null });
  });
  for (let i = 0; i < 20 && text(renderer.toJSON()).includes("로그인 상태를 확인하는 중"); i++) await tick();
  const shown = () => text(renderer.toJSON());
  const button = (label) => renderer.root.findAll((node) => node.type === "button" && text(node.children) === label)[0];
  const click = async (label) => {
    assert.notEqual(button(label)?.props.disabled, true, `${label} is enabled`);
    await act(async () => button(label).props.onClick());
  };
  const link = (label) => renderer.root.findAll((node) => node.type === "a" && text(node.children).includes(label))[0];
  const go = async (label) => act(async () => { await router.navigate(link(label).props.href); });
  const row = (method) => text(renderer.root.findAll((node) => node.type === "tr" && node.props["data-method"] === method)[0]?.children);
  const cleanup = async () => {
    await act(async () => renderer.unmount());
    router.dispose();
    client.clear();
  };
  /** 조회가 모두 끝났다(진행 중인 조회 없음). */
  const idle = () => client.isFetching() === 0;
  return { renderer, router, shown, button, click, link, go, row, idle, cleanup };
};
const elements = (node) => (Array.isArray(node) ? node.flatMap(elements) : React.isValidElement(node) ? [node, ...elements(node.props.children)] : []);
const openDialog = (app) => app.renderer.root.findAllByType(Dialog).find((node) => node.props.open);
/** 확인창은 포털이라 시험 렌더러에 없다. 열린 Dialog 요소 트리에서 체크·버튼을 찾는다. */
const dialogPart = (app, match) => elements(openDialog(app).props.children).find(match);
const approveDialog = async (app) => act(async () => dialogPart(app, (node) => node.type === Checkbox).props.onCheckedChange(true));
const pressDialog = async (app, label) => {
  const target = dialogPart(app, (node) => node.props.onClick && node.props.children === label);
  assert.ok(target, label);
  assert.notEqual(target.props.disabled, true, `${label} is enabled`);
  await act(async () => target.props.onClick());
};
const posts = (path) => requested.filter((call) => call.method === "POST" && call.path === path);

const { detectionToc } = await import("../src/features/detection/detectionToc.ts");
/** 목차 영역 id → 화면 영역 제목(없으면 null). 영역 제목은 목차 이름과 같아야 한다. */
const tocSections = (app, menu) => detectionToc[menu].map(({ id }) => {
  const card = app.renderer.root.findAll((node) => node.type === "div" && node.props.id === id && node.props["data-slot"] === "section-card")[0];
  return [id, card ? text(card.findByType("h2").children) : null];
});
// 1) 운영 설정 overview: 켜진 규칙만, 상태 배지, 판정 없이 실패, 모델 행, 이력. 판정 정책은 보이지 않는다.
{
  operational = freshState();
  routes = baseRoutes();
  const app = await mount("/detection/operations", { up: false });
  await wait(() => app.row("ml:iforest").includes("1,440 ms"), "model row");
  // 맨 위 요약은 이름 + 값 상자(사용자 11/30): 상자마다 [이름, 값, 덧붙임].
  const summary = (key) => {
    const box = app.renderer.root.findAll((node) => node.type === "div" && (node.props["data-summary"] === key || (key === "no-verdict" && node.props["data-no-verdict"])))[0];
    return box ? box.findAll((node) => node.type === "dt" || node.type === "dd").map((node) => text(node.children)) : null;
  };
  assert.deepEqual(summary("rule-version").slice(0, 2), ["룰 버전", "13"]);
  assert.ok(summary("rule-version")[2].startsWith("마지막 변경") && summary("rule-version")[2].endsWith("룰 설정으로 이동"), summary("rule-version")[2]);
  assert.deepEqual(summary("models"), ["운영 머신러닝 모델", "1개"]);
  assert.equal(summary("decisions")[0], "최근 1시간 판정");
  assert.match(summary("decisions")[1], /^[0-9,]+건$/);
  // 맨 위 "운영 + 모델 교체·복원" 줄은 없다: 모델 교체는 현재 운영 머신러닝 모델 구역 제목 줄, 복원은 모델 교체 이력 카드 제목 줄(사용자 11/30).
  assert.ok(!app.renderer.root.findAll((node) => node.type === "h2").some((node) => text(node.children) === "운영"), "no top title row");
  const mlPart = app.renderer.root.findAll((node) => node.type === "section" && node.props["aria-label"] === "현재 운영 머신러닝 모델")[0];
  assert.ok(mlPart.findAll((node) => node.type === "a" && node.props.href === "/detection/operations/replace" && text(node.children) === "모델 교체").length === 1, "replace sits in the model part");
  const historyCard = app.renderer.root.findAll((node) => node.type === "div" && node.props.id === "operations-history")[0];
  assert.ok(historyCard.findAll((node) => node.type === "button" && text(node.children) === "복원").length === 1, "restore sits on the history card");
  assert.deepEqual(tocSections(app, "operations"), [["operations-status", "운영 버전 상태"], ["operations-history", "모델 교체 이력"], ["operations-jobs", "작업"]], "TOC targets carry the area titles");
  assert.ok(app.row("hard:process-status").startsWith("상태가 S가 아님") && app.row("hard:process-status").includes("정상"));
  assert.ok(app.row("hard:negative-duration").includes("주의") && app.row("hard:negative-duration").includes("입력 형식 오류 6"));
  assert.ok(app.row("soft:error_ratio-1").includes("점검 필요") && app.row("soft:error_ratio-1").includes("미판정 15%"));
  assert.ok(app.row("soft:total_count-2").includes("적용됨 · 첫 실행 대기"));
  assert.equal(app.row("hard:count-conservation"), "", "rules that are off are not listed");
  assert.ok(app.row("ml:iforest").includes("4d2f7c10 · V4") && app.row("ml:iforest").includes("기한 초과 1"));
  // 틀 2자리 표(operations-ui.md): 자리 · 모델 열, 운영 중인 행 단위 모델 + 비어 있는 시계열 자리(학습할 수 있는 알고리즘이 있으면 사유 없음). 교체 규칙은 그대로라고 표 설명에 적는다.
  assert.ok(app.row("ml:iforest").startsWith("행 단위 모델Isolation Forest4d2f7c10 · V4"), app.row("ml:iforest"));
  const emptySlot = app.renderer.root.findAll((node) => node.type === "tr" && node.props["data-empty-slot"] === "trend")[0];
  assert.equal(text(emptySlot.children), "시계열 모델없음운영 중인 시계열 모델이 없습니다", "ml:trend-iforest is trainable (executable.trend) so no reason is added");
  assert.ok(app.renderer.root.findAll((node) => node.type === "th").some((node) => text(node.children) === "자리 · 모델"));
  assert.ok(app.shown().includes("틀마다 1개 운영 · 같은 틀이면 교체, 빈 틀이면 추가"));
  assert.ok(!app.shown().includes("모델 종류마다 운영 버전 1개"));
  assert.deepEqual(summary("no-verdict"), ["판정 없이 실패", "4건", "최근 1시간 · 작업 실패 1 · 룰 세트 읽기 실패 1 · operational_state_unavailable 2 · 방법별 집계와 별도"]);
  assert.ok(app.shown().includes("2a91e6d7 · V3 → 4d2f7c10 · V4"));
  assert.ok(!/정책|deadlineMs|category-k-of-n/.test(app.shown()), "the detection policy is not shown");
  assert.ok(app.shown().includes("모델 교체 추천 미연결 · service_unavailable"), "production has no comparison sample");
  // 하위 화면 뒤로가기는 들어온 영역으로: 운영 버전 상태의 모델 버전 링크·모델 교체 → 운영 버전 상태, 작업 목록 → 작업
  const returns = app.renderer.root.findAll((node) => typeof node.type !== "string" && typeof node.props.to === "string" && node.props.state?.returnTo !== undefined)
    .map((node) => [node.props.to, node.props.state.returnTo]);
  assert.deepEqual(returns, [
    ["/detection/operations/replace", "/detection/operations#operations-status"],
    [`/detection/models/${V_ACTIVE}`, "/detection/operations#operations-status"],
    ["/detection/operations/jobs", "/detection/operations#operations-jobs"],
  ]);
  await app.click("최근 24시간");
  await wait(() => requested.some((call) => call.path === "/api/operations/method-status" && call.search === "?period=24h"), "24h read");
  await app.cleanup();
}

// 2) 운영에서 제외: 확인 체크 뒤 retire 본문(expectedRevision = 조회한 활성 집합 버전), 성공 안내와 다시 읽기. 실패는 서버 코드 그대로.
{
  operational = freshState();
  routes = baseRoutes({
    "POST /api/configurations/4d2f7c10-6b1e-4e39-9a44-1c0e7b85d2a6/applications": () => {
      operational = { ...operational, activeModelSet: { ...operational.activeModelSet, revision: 8, models: [] } };
      return json({ revision: 8, previousRevision: 7, models: [], changes: [{ type: "retired", configVersionId: V_ACTIVE, modelKey: "iforest" }], changedAt: iso(0), appliesFrom: "next_decision" });
    },
  });
  const app = await mount("/detection/operations", { up: false });
  await wait(() => app.button("운영에서 제외"), "retire button");
  await app.click("운영에서 제외");
  await wait(() => openDialog(app), "retire dialog");
  assert.equal(dialogPart(app, (node) => node.props.onClick && node.props.children === "운영에서 제외").props.disabled, true, "approval required");
  await approveDialog(app);
  await pressDialog(app, "운영에서 제외");
  await wait(() => app.shown().includes("운영 모델에서 4d2f7c10 · V4 제외됨 · 이후 판정부터 사용 안 함 · 현재 룰만으로 판정"), "retired");
  assert.deepEqual(posts(`/api/configurations/${V_ACTIVE}/applications`).at(-1).body, { operation: "retire", expectedRevision: 7, confirmRetire: true });
  await wait(() => app.shown().includes("운영 중인 머신러닝 모델이 없습니다. 룰만으로 판정합니다."), "reloaded state");
  await app.cleanup();

  // 제외는 성공했지만 다시 읽기(GET /api/operational-state)가 실패: 이전 값이 남아 있어도 실패 표시와 [다시 조회]가 운영 버전 상태 카드 안 맨 위에 보인다.
  operational = freshState();
  let stateDown = false;
  routes = baseRoutes({
    "GET /api/operational-state": () => (stateDown ? json({ code: "internal_error" }, 500) : json(operational)),
    "POST /api/configurations/4d2f7c10-6b1e-4e39-9a44-1c0e7b85d2a6/applications": () => {
      stateDown = true;
      return json({ revision: 8, previousRevision: 7, models: [], changes: [{ type: "retired", configVersionId: V_ACTIVE, modelKey: "iforest" }], changedAt: iso(0), appliesFrom: "next_decision" });
    },
  });
  const stale = await mount("/detection/operations", { up: false });
  await wait(() => stale.button("운영에서 제외"), "retire button");
  await stale.click("운영에서 제외");
  await wait(() => openDialog(stale), "retire dialog");
  await approveDialog(stale);
  await pressDialog(stale, "운영에서 제외");
  await wait(() => stale.shown().includes("제외됨") && stale.shown().includes("운영 상태 조회 실패 · internal_error"), "failure shown with the kept values");
  const statusCard = stale.renderer.root.findAll((node) => node.type === "div" && node.props.id === "operations-status")[0];
  assert.ok(text(statusCard.children).includes("운영 상태 조회 실패 · internal_error"), "failure sits in the status card");
  assert.ok(statusCard.findAll((node) => node.type === "button" && text(node.children) === "다시 조회").length === 1, "retry is offered");
  assert.ok(statusCard.findAll((node) => node.type === "div" && node.props["data-summary"] === "models").length === 1, "the earlier values stay visible");
  const reads = requested.filter((call) => call.path === "/api/operational-state").length;
  stateDown = false;
  // 맨 위 추천 미연결 패널에도 [다시 조회]가 있어(up: false) 카드 안의 버튼을 누른다.
  await act(async () => statusCard.findAll((node) => node.type === "button" && text(node.children) === "다시 조회")[0].props.onClick());
  await wait(() => requested.filter((call) => call.path === "/api/operational-state").length > reads && !stale.shown().includes("운영 상태 조회 실패"), "retry clears the failure");
  await stale.cleanup();

  operational = freshState();
  routes = baseRoutes({ [`POST /api/configurations/${V_ACTIVE}/applications`]: () => json({ code: "active_set_revision_conflict", currentRevision: 8 }, 409) });
  const failing = await mount("/detection/operations", { up: false });
  await wait(() => failing.button("운영에서 제외"), "retire button");
  await failing.click("운영에서 제외");
  await approveDialog(failing);
  await pressDialog(failing, "운영에서 제외");
  await wait(() => failing.shown().includes("active_set_revision_conflict · 운영 모델 4d2f7c10 · V4 유지"), "failure kept");
  await failing.cleanup();

  // 두 틀 규칙 거절(model-version.md "두 틀 — 활성 집합 규칙" 절)은 코드 대신 문장으로(틀 이름은 카탈로그 frames).
  operational = freshState();
  routes = baseRoutes({ [`POST /api/configurations/${V_ACTIVE}/applications`]: () => json({ code: "active_frame_occupied:row" }, 422) });
  const occupied = await mount("/detection/operations", { up: false });
  await wait(() => occupied.button("운영에서 제외"), "retire button");
  await occupied.click("운영에서 제외");
  await approveDialog(occupied);
  await pressDialog(occupied, "운영에서 제외");
  await wait(() => occupied.shown().includes("이 변경 뒤 행 단위 모델이 2개 이상이 되어 저장하지 않았습니다 · 틀마다 1개만 운영할 수 있습니다 · 운영 모델 4d2f7c10 · V4 유지"), "readable refusal");
  assert.ok(!occupied.shown().includes("active_frame_occupied"), "the code itself is not shown");
  await occupied.cleanup();
}
assert.equal(activeSetErrorText("active_frame_empty:trend"), "운영 중인 시계열 모델이 없어 교체하지 않았습니다");
assert.equal(activeSetErrorText("active_frame_occupied:row", { row: { displayName: "행 모델" } }), "이 변경 뒤 행 모델이 2개 이상이 되어 저장하지 않았습니다 · 틀마다 1개만 운영할 수 있습니다", "catalog frame name");
assert.equal(activeSetErrorText("frame_mismatch:ml:iforest"), "모델 버전에 기록된 틀이 방법 목록의 틀과 달라 운영에 넣지 않았습니다");
assert.equal(activeSetErrorText("active_frame_occupied:window"), "이 변경 뒤 같은 틀의 모델이 2개 이상이 되어 저장하지 않았습니다 · 틀마다 1개만 운영할 수 있습니다");
assert.equal(activeSetErrorText("active_set_revision_conflict"), "active_set_revision_conflict", "other codes unchanged");

// 3) 복원: 지금과 다른 이전 집합만 후보(빈 집합 제외). 전용 경로로 targetRevision·confirmRetire.
{
  // 지금 운영: V4(iforest) + KMeans. 버전 6 집합(V3만)으로 복원하면 V4 자리에 V3, KMeans는 빠진다.
  operational = freshState();
  operational.activeModelSet.models = [model, { configVersionId: "e8a3f1b6-2c74-49d0-96e1-7f05c4b2d913", modelKey: "minibatch_kmeans", displayName: "KMeans · K=6", activatedAtRevision: 7 }];
  routes = baseRoutes({
    "POST /api/active-models/restore": () => json({ revision: 8, previousRevision: 7, models: [{ ...model, configVersionId: V_PREVIOUS, displayName: "V3", activatedAtRevision: 8 }],
      changes: [{ type: "restored", configVersionId: V_PREVIOUS, modelKey: "iforest", previousConfigVersionId: V_ACTIVE }], changedAt: iso(0), appliesFrom: "next_decision" }),
  });
  const app = await mount("/detection/operations", { up: false });
  await wait(() => app.shown().includes("버전 6"), "history");
  await app.click("복원");
  await wait(() => openDialog(app), "restore dialog");
  const choices = elements(openDialog(app).props.children).filter((node) => node.props?.value && node.props.id?.startsWith("restore-"));
  assert.deepEqual(choices.map((node) => node.props.value), ["6"], "only a different, non-empty earlier set");
  const choiceText = elements(openDialog(app).props.children).filter((node) => node.props?.htmlFor === "restore-6").map((node) => [node.props.children].flat(Infinity).join("")).join("");
  assert.ok(choiceText.includes("현재 4d2f7c10 · V4 자리") && choiceText.includes("e8a3f1b6 · KMeans · K=6 → 제외"), choiceText);
  await approveDialog(app);
  await pressDialog(app, "복원 요청");
  await wait(() => app.shown().includes("운영 모델 2a91e6d7 · V3로 전환됨 · 이후 판정부터 2a91e6d7 · V3 사용"), "restored");
  assert.deepEqual(posts("/api/active-models/restore").at(-1).body, { operation: "restore", expectedRevision: 7, targetRevision: 6, confirmRetire: true });
  // 복원 결과 안내는 [복원]을 누른 모델 교체 이력 카드 바로 위(사용자 11/30): 운영 버전 상태 카드 뒤, 이력 카드 앞.
  const order = app.renderer.root.findAll((node) => typeof node.type === "string" && (node.props["data-banner"] === "changed" || node.props.id === "operations-status" || node.props.id === "operations-history"));
  assert.deepEqual(order.map((node) => node.props.id ?? node.props["data-banner"]), ["operations-status", "changed", "operations-history"], "restore result sits above the history card");
  await app.cleanup();
}

// 4) 모델 교체 3단계(가짜 비교 API): 1 선택 → 2 같은 평가 세트 비교 → 3 승인 → replace 본문, 운영 설정으로 돌아가 결과 안내.
{
  operational = freshState();
  let replaceBody;
  routes = baseRoutes({
    [`POST /api/configurations/${V_EXP7}/applications`]: (_target, options) => {
      replaceBody = JSON.parse(options.body);
      return json({ revision: 8, previousRevision: 7, models: [{ ...model, configVersionId: V_EXP7, displayName: "실험 7", activatedAtRevision: 8 }],
        changes: [{ type: "replaced", configVersionId: V_EXP7, modelKey: "iforest", previousConfigVersionId: V_ACTIVE }], changedAt: iso(0), appliesFrom: "next_decision" });
    },
  });
  const app = await mount("/detection/operations/replace");
  await wait(() => app.shown().includes("현재 운영: 4d2f7c10 · V4 · Isolation Forest"), "step 1");
  // 자리(틀) 열만 더하고 운영 변화 규칙은 그대로
  await wait(() => app.renderer.root.findAll((node) => node.type === "td" && node.props["data-frame"] === "row").length > 0, "slot column");
  assert.ok(app.renderer.root.findAll((node) => node.type === "th").some((node) => text(node.children) === "자리"));
  const slots = app.renderer.root.findAll((node) => node.type === "td" && node.props["data-frame"]).map((node) => [node.props["data-frame"], text(node.children)]);
  assert.ok(slots.every(([frame, label]) => label === { row: "행 단위 모델", trend: "시계열 모델" }[frame]), JSON.stringify(slots));
  assert.equal(slots.length, 3, "one slot cell per version");
  assert.equal(app.button("다음 · 비교 확인").props.disabled, true, "nothing selected");
  await act(async () => app.renderer.root.findByType(RadioGroup).props.onValueChange(V_EXP7));
  await app.go("다음 · 비교 확인");
  await wait(() => app.shown().includes("평가 세트 ESB 합성 E1 · b84e6d15"), "evidence");
  assert.ok(app.shown().includes("현재 4d2f7c10 · V4") && app.shown().includes("선택 7be19a34 · 실험 7"));
  await app.go("다음 · 승인·요청");
  await wait(() => app.shown().includes("바뀌지 않음 · 운영 룰 버전 13"), "step 3");
  assert.equal(app.button("모델 교체").props.disabled, true, "approval required");
  await act(async () => app.renderer.root.findAllByType(Checkbox).find((node) => node.props.id === "replace-approve").props.onCheckedChange(true));
  await app.click("모델 교체");
  await wait(() => app.router.state.location.pathname === "/detection/operations", "back to operations");
  assert.deepEqual(replaceBody, { operation: "replace", evaluationId: EVAL7, expectedRevision: 7, expectedActiveVersionId: V_ACTIVE });
  await wait(() => app.shown().includes("운영 모델 7be19a34 · 실험 7로 전환됨"), "result banner");
  await app.cleanup();
}

// 4b) 데이터가 이미 캐시에 있는 채로 모델 버전 상세에서 '이 버전으로 교체'(step=2)로 오면 2단계에 머문다(앞 렌더의 단계 상한으로 1단계로 되돌리지 않음).
{
  operational = freshState();
  routes = baseRoutes({ [`GET /api/configurations/${V_EXP7}`]: () => json({ ...version(V_EXP7), methods: [{ ...version(V_EXP7).methods[0], parameters: null }], models: [], configurationSpec: {} }) });
  const app = await mount("/detection/operations/replace");
  await wait(() => app.shown().includes("7be19a34 · 실험 7") && app.shown().includes("b84e6d15 · 66.67%"), "warm cache");
  await act(async () => { await app.router.navigate(`/detection/models/${V_EXP7}`); });
  await wait(() => app.link("이 버전으로 교체"), "replace entry on version detail");
  const entry = app.renderer.root.findAllByType(Link).find((node) => text(node.children) === "이 버전으로 교체").props;
  assert.deepEqual([entry.to, entry.state.targetVersionId], ["/detection/operations/replace?step=2", V_EXP7]);
  await act(async () => { await app.router.navigate(entry.to, { state: entry.state }); });
  for (let i = 0; i < 10; i++) await tick();
  assert.equal(app.router.state.location.search, "?step=2", "stays on step 2 with a warm cache");
  await wait(() => app.shown().includes("평가 세트 ESB 합성 E1 · b84e6d15"), "evidence at step 2");
  await app.cleanup();
}

// 5) 추천 수락의 stale 거절은 와이어프레임 문구로, 운영 모델은 그대로.
{
  operational = freshState();
  routes = baseRoutes({ [`POST /api/configurations/${V_EXP7}/applications`]: () => json({ code: "accepted_recommendation_stale" }, 400) });
  const accepted = { comparisonJobId: "bb220000-1111-4222-8333-444455556666", modelKey: "iforest", targetVersionId: V_EXP7 };
  const app = await mount("/detection/operations/replace?step=3", { state: { acceptedRecommendation: accepted } });
  await wait(() => app.shown().includes("추천 수락") && app.shown().includes("b84e6d15 추천 7be19a34 · 실험 7") && app.button("모델 교체"), "accepted at step 3");
  await act(async () => app.renderer.root.findAllByType(Checkbox).find((node) => node.props.id === "replace-approve").props.onCheckedChange(true));
  await app.click("모델 교체");
  await wait(() => app.shown().includes("교체 거절 · 400 accepted_recommendation_stale"), "stale");
  const sent = posts(`/api/configurations/${V_EXP7}/applications`).at(-1).body;
  assert.deepEqual(sent.acceptedRecommendation, accepted);
  assert.equal(sent.evaluationId, "7be19a34-0000-4000-8000-000000000000", "the recommendation target evaluation");
  assert.equal(app.router.state.location.pathname, "/detection/operations/replace");
  await app.cleanup();
}

// 6) 비교 평가 API가 없는 서버(503): 2단계에서 막힌다(성공 대체 없음). 바로 3단계 주소는 2단계로.
{
  operational = freshState();
  routes = baseRoutes();
  requested.length = 0;
  const app = await mount("/detection/operations/replace?step=3", { up: false, state: { targetVersionId: V_EXP7 } });
  await wait(() => app.shown().includes("비교 결과 미연결 · service_unavailable"), "not connected");
  await wait(() => app.router.state.location.search === "?step=2", "normalized to step 2");
  assert.equal(app.button("다음 · 승인·요청").props.disabled, true);
  assert.equal(posts(`/api/configurations/${V_EXP7}/applications`).length, 0);
  await app.cleanup();
}

// 7) v1 서버 비교 결과(교체 추천 없음 = not_implemented_v1): 운영 설정은 추천 미연결, 교체 2단계는 같은 세트 비교로 통과해 3단계까지.
{
  operational = freshState();
  let replaceBody;
  routes = baseRoutes({
    [`POST /api/configurations/${V_EXP7}/applications`]: (_target, options) => {
      replaceBody = JSON.parse(options.body);
      return json({ revision: 8, previousRevision: 7, models: [{ ...model, configVersionId: V_EXP7, displayName: "실험 7", activatedAtRevision: 8 }],
        changes: [{ type: "replaced", configVersionId: V_EXP7, modelKey: "iforest", previousConfigVersionId: V_ACTIVE }], changedAt: iso(0), appliesFrom: "next_decision" });
    },
  });
  const v1Row = { ...sample.comparisons[1], comparisonId: sample.C_V1, jobId: "ab120000-1111-4222-8333-444455556666", recommendations: null, recommendationsReason: "not_implemented_v1" };
  const saved = sample.comparisons.splice(0, sample.comparisons.length, v1Row);
  const ops = await mount("/detection/operations");
  await wait(() => ops.shown().includes("모델 교체 추천 미연결 · not_implemented_v1"), "v1 has no recommendations");
  assert.equal(ops.link("수락하고 교체"), undefined);
  await ops.cleanup();

  const app = await mount("/detection/operations/replace?step=2", { state: { targetVersionId: V_EXP7 } });
  await wait(() => app.shown().includes(`평가 세트 원본 검증 세트 10월 · ${sample.C_V1.slice(0, 8)}`), "v1 evidence");
  assert.ok(app.shown().includes("45%") && app.shown().includes("70%"), "recall from the comparison");
  assert.ok(app.shown().includes("평가 정책구성 정책 · ml_only"), "evaluation policy shown");
  assert.ok(app.shown().includes("판정 실패 행(완료 기준)0행0행"), "ml.unavailableCount is named as failed judgments");
  assert.ok(!app.shown().includes("평가 제외 행"), "old results have no excluded-row line");
  await app.go("다음 · 승인·요청");
  await wait(() => app.shown().includes("바뀌지 않음 · 운영 룰 버전 13"), "step 3");
  assert.ok(!app.shown().includes("평가 제외 행"), "old results: no excluded-row line in step 3");
  await act(async () => app.renderer.root.findAllByType(Checkbox).find((node) => node.props.id === "replace-approve").props.onCheckedChange(true));
  await app.click("모델 교체");
  await wait(() => app.router.state.location.pathname === "/detection/operations", "replaced");
  assert.deepEqual(replaceBody, { operation: "replace", evaluationId: EVAL7, expectedRevision: 7, expectedActiveVersionId: V_ACTIVE });
  await app.cleanup();

  // 11/14 결과: 2단계 표·카드와 3단계 요약(교체 버튼 위)에 평가 제외 행.
  sample.comparisons.splice(0, sample.comparisons.length, { ...v1Row, comparisonId: sample.C_V2, jobId: "cd340000-1111-4222-8333-444455556666" });
  const v2 = await mount("/detection/operations/replace?step=2", { state: { targetVersionId: V_EXP7 } });
  await wait(() => v2.shown().includes(`평가 세트 원본 검증 세트 10월 · ${sample.C_V2.slice(0, 8)}`), "v2 evidence");
  assert.ok(v2.shown().includes("평가 제외 행3행 · 입력 변수 계산 불가(예: 처리 건수 0) 3행0행처리 시간 p95"), "excluded rows per version in the metrics table");
  await v2.go("다음 · 승인·요청");
  await wait(() => v2.shown().includes("바뀌지 않음 · 운영 룰 버전 13"), "v2 step 3");
  assert.ok(v2.shown().includes("바뀌지 않음 · 운영 룰 버전 13평가 제외 행0행"), "target's excluded rows next to the approval");
  await v2.cleanup();

  // 같은 세트 비교가 없으면 '+ 새 비교 평가'가 교체할 버전을 비교 화면으로 넘긴다.
  sample.comparisons.splice(0, sample.comparisons.length);
  const none = await mount("/detection/operations/replace?step=2", { state: { targetVersionId: V_EXP7 } });
  await wait(() => none.link("+ 새 비교 평가"), "no evidence");
  const entry = none.renderer.root.findAllByType(Link).find((node) => text(node.children) === "+ 새 비교 평가").props;
  assert.deepEqual([entry.to, entry.state], ["/detection/evaluations?step=1", { compareVersionId: V_EXP7 }]);
  await act(async () => { await none.router.navigate(entry.to, { state: entry.state }); });
  await wait(() => useDraftStore.getState().drafts["/detection/evaluations"]?.value.versionIds?.includes(V_EXP7), "version handed to the comparison draft");
  assert.equal(useDraftStore.getState().drafts["/detection/evaluations"].value.setFormOpen, true, "set form opens for the default set");
  await none.cleanup();
  sample.comparisons.splice(0, sample.comparisons.length, ...saved);
}

// 8) 교체 추천 카드(사용자 11/15): modelKey마다 가장 최근 추천 원소 중 교체 추천(`recommend_replace`)만. 현재 유지·근거 부족·해당 없음이면 카드 없음.
{
  operational = freshState();
  routes = baseRoutes();
  const saved = sample.comparisons.splice(0);
  const latestRow = saved[1];
  const settle = async (app, id) => {
    await wait(() => requested.some((call) => call.path === `/api/comparisons/${id}`), `detail ${id} read`);
    // 추천은 조회 중에 아무것도 그리지 않으므로(사용자 11/30) 문구 대신 진행 중인 조회가 없을 때까지 기다린다.
    await wait(() => app.row("ml:iforest").includes("1,440 ms") && app.idle(), "card settled");
  };

  sample.comparisons.push(latestRow);
  requested.length = 0;
  const shown = await mount("/detection/operations");
  await settle(shown, latestRow.comparisonId);
  await wait(() => shown.shown().includes("모델 교체 추천 4d2f7c10 · V4 → 7be19a34 · 실험 7 · 시스템 추천 · 자동 교체 안 함"), "recommend_replace shown");
  assert.ok(!shown.shown().includes("해당 없음") && !shown.shown().includes("EIF 계열"), "not_applicable element is not shown");
  assert.ok(shown.link("수락하고 교체"), "accept from the card");
  // 화면 맨 위 알림 패널(사용자 11/30): info 바탕 + 아이콘, 첫 카드(운영 버전 상태)보다 앞, 카드 안에는 없다.
  const marks = shown.renderer.root.findAll((node) => typeof node.type === "string" && (node.props["data-rec-state"] === "current" || node.props.id === "operations-status"));
  assert.deepEqual(marks.map((node) => node.props.id ?? node.props["data-rec-state"]), ["current", "operations-status"], "the recommendation panel sits above the first card");
  assert.ok(marks[0].props.className.includes("bg-info-soft") && marks[0].props["data-rec-panel"] === "", "panel look");
  assert.ok(marks[0].findAll((node) => node.type === "a" && text(node.children) === "수락하고 교체")[0].props.className.includes("bg-info-text"), "accept button uses the info colour");
  assert.equal(marks[1].findAll((node) => node.props?.["data-rec-state"]).length, 0, "not inside the status card");
  await shown.cleanup();

  // 같은 종류의 더 최근 결과가 근거 부족이면 그 앞 추천도 보이지 않는다(eif는 해당 없음).
  sample.comparisons.splice(0, sample.comparisons.length, sample.extraRow(sample.C_V4), latestRow);
  requested.length = 0;
  const newer = await mount("/detection/operations");
  await settle(newer, latestRow.comparisonId);
  assert.ok(!newer.shown().includes("모델 교체 추천"), "no card for insufficient_evidence / not_applicable");
  assert.equal(newer.link("수락하고 교체"), undefined);
  await newer.cleanup();

  sample.comparisons.splice(0, sample.comparisons.length, saved[2]);
  requested.length = 0;
  const keep = await mount("/detection/operations");
  await settle(keep, saved[2].comparisonId);
  assert.ok(!keep.shown().includes("모델 교체 추천") && !keep.shown().includes("현재 유지"), "no card for keep_current");
  await keep.cleanup();
  sample.comparisons.splice(0, sample.comparisons.length, ...saved);

  // 추천 조회 미연결(503) = 회색 패널 + [다시 조회], 오류 표시 없음. 그 밖의 실패(500) = 오류 표시(사용자 11/30 승인).
  const errorBoxes = (app) => app.renderer.root.findAll((node) => typeof node.type === "string" && node.props.role === "alert" && text(node.children).includes("모델 교체 추천"));
  routes = baseRoutes({ "GET /api/comparisons": () => json({ code: "service_unavailable" }, 503) });
  const down = await mount("/detection/operations");
  await wait(() => down.shown().includes("모델 교체 추천 미연결 · service_unavailable") && down.idle(), "unconnected panel");
  const grey = down.renderer.root.findAll((node) => typeof node.type === "string" && node.props["data-rec-state"] === "unconnected")[0];
  assert.ok(grey.props.className.includes("bg-muted") && grey.props["data-rec-panel"] === "", "grey panel");
  assert.ok(grey.findAll((node) => node.type === "button" && text(node.children) === "다시 조회").length === 1, "retry in the panel");
  assert.equal(errorBoxes(down).length, 0, "no error box for an unconnected service");
  await down.cleanup();
  routes = baseRoutes({ "GET /api/comparisons": () => json({ code: "internal_error" }, 500) });
  const broken = await mount("/detection/operations");
  await wait(() => broken.shown().includes("모델 교체 추천 조회 실패 · internal_error") && broken.idle(), "error shown");
  assert.equal(errorBoxes(broken).length, 1, "a real failure is an error box");
  assert.equal(broken.renderer.root.findAll((node) => node.props?.["data-rec-panel"] === "").length, 0, "no panel for a real failure");
  await broken.cleanup();
}

// 9) 시계열 모델(model-version.md "시계열 모델" 절): 운영 모델 표의 시계열 줄은 방법별 집계(행 판정 시도에서 셈)에 실행이 없어 상태·집계 칸을 비운다(—, "점검 필요" 아님).
// 모델 교체: 2단계 = 학습 평가 확인(비교 평가 없음), 요청 = apply {evaluationId, expectedRevision}(추천 수락 없음). 적용 관문 사유는 지금처럼 그대로.
{
  const T1 = "7a1c2e3d-4b5f-4a60-9c71-8d2e3f4a5b61", T2 = "8b2d3f4e-5c60-4b71-8d82-9e3f4a5b6c72";
  const EVAL_T = "a1a1a1a1-2222-4222-8222-222222222222";
  const trendVersion = (id, overrides = {}) => version(id, {
    modelKey: "trend-iforest", frame: "trend", featureSetId: null, schemaVersion: 3, displayName: id === T1 ? "V1" : "실험 1",
    methods: [{ methodId: "ml:trend-iforest", enabled: true, status: "supported", executable: { process: false, window: false, trend: true }, executableReason: null }],
    modelSummary: { featureCount: 6, parameters: { n_estimators: 128 }, thresholdValue: "0.58", window: { lookbackMinutes: 30, binMinutes: 1, keyCount: 12 } },
    latestEvaluation: { evaluationId: EVAL_T, applicability: "valid", completedAt: "2026-11-28T09:40:00Z", populationCount: 120960, scoredCount: 118432, unavailableCount: 0 },
    latestComparison: { status: "skipped", reason: "comparison_frame_unsupported:trend" },
    applicationEligibility: { eligible: true, evaluationId: EVAL_T, reason: null }, ...overrides,
  });
  const trendVersions = [...versions, trendVersion(T1), trendVersion(T2, { latestEvaluation: null, applicationEligibility: { eligible: false, evaluationId: null, reason: "no_eligible_evaluation" } })];
  const trendModel = { configVersionId: T1, modelKey: "trend-iforest", frame: "trend", displayName: "V1", activatedAtRevision: 8 };

  // 운영 모델 표: 시계열 줄은 실행 0이어도 "점검 필요"가 아니다
  operational = { ...freshState(), activeModelSet: { ...freshState().activeModelSet, revision: 8, models: [model, trendModel] } };
  routes = baseRoutes({
    "GET /api/configurations": () => json({ items: trendVersions, pagination: { limit: 50, hasMore: false, nextCursor: null } }),
    "GET /api/operations/method-status": (target) => {
      const base = report(target.searchParams.get("period"));
      return json({ ...base, methods: [...base.methods, stat({ methodId: "ml:trend-iforest", category: "ml", modelVersionId: T1, runs: 0, succeeded: 0, enabledSince: iso(300), lastRunAt: null, elapsedP95Ms: null })] });
    },
  });
  let app = await mount("/detection/operations");
  await wait(() => app.row("ml:trend-iforest").includes("시계열 모델"), "trend slot row");
  const trendRow = app.row("ml:trend-iforest");
  assert.ok(trendRow.startsWith("시계열 모델Isolation Forest7a1c2e3d · V1"), trendRow);
  assert.ok(!trendRow.includes("점검 필요") && !trendRow.includes("첫 실행 대기"), "no warning from a count that does not see trend decisions");
  assert.ok(trendRow.includes("—") && trendRow.includes("운영에서 제외"), trendRow);
  assert.ok(app.row("ml:iforest").includes("기한 초과 1") || app.row("ml:iforest").includes("주의"), "the row model keeps its status");
  await app.cleanup();

  // 교체: 빈 시계열 자리에 추가 운영
  operational = freshState();
  let body;
  routes = baseRoutes({
    "GET /api/configurations": () => json({ items: trendVersions, pagination: { limit: 50, hasMore: false, nextCursor: null } }),
    [`POST /api/configurations/${T1}/applications`]: (_target, options) => {
      body = JSON.parse(options.body);
      return json({ revision: 8, previousRevision: 7, models: [model, trendModel], changes: [{ type: "activated", configVersionId: T1, modelKey: "trend-iforest" }], changedAt: iso(0), appliesFrom: "next_decision" });
    },
  });
  app = await mount("/detection/operations/replace");
  await wait(() => app.renderer.root.findAll((node) => node.type === "tr" && node.props["data-version"] === T1).length === 1, "trend version row");
  const rowOf = (id) => app.renderer.root.findAll((node) => node.type === "tr" && node.props["data-version"] === id)[0];
  assert.ok(text(rowOf(T1).children).includes("시계열 모델") && text(rowOf(T1).children).includes("추가 운영"));
  assert.equal(rowOf(T2).props.title, "no_eligible_evaluation", "gate reason as before (row tooltip)");
  await act(async () => app.renderer.root.findByType(RadioGroup).props.onValueChange(T1));
  assert.ok(app.shown().includes("2. 학습 평가 확인"), "step 2 is renamed for a trend target");
  await app.go("다음 · 학습 평가 확인");
  await wait(() => app.shown().includes("판정한 분 수"), "trend review");
  const review = app.shown();
  assert.ok(review.includes("118,432분") && review.includes("판정 실패 수0분") && review.includes("30분") && review.includes("12개"), review);
  assert.ok(review.includes("같은 틀의 운영 모델 없음(추가 운영)") && !review.includes("혼동행렬"), "no comparison evidence");
  await app.go("다음 · 승인·요청");
  await wait(() => app.shown().includes("학습 평가 a1a1a1a1"), "step 3 evidence");
  assert.ok(app.shown().includes("학습 평가 결과를 확인했고 운영 적용을 승인합니다"));
  await act(async () => app.renderer.root.findAllByType(Checkbox).find((node) => node.props.id === "replace-approve").props.onCheckedChange(true));
  await app.click("모델 교체");
  await wait(() => body, "apply sent");
  assert.deepEqual(body, { operation: "apply", evaluationId: EVAL_T, expectedRevision: 7 }, "apply without accepted recommendation");
  await app.cleanup();

  // 적용 관문 거절(창 지연 허용 불일치)은 서버 코드 그대로
  routes = baseRoutes({
    "GET /api/configurations": () => json({ items: trendVersions, pagination: { limit: 50, hasMore: false, nextCursor: null } }),
    [`POST /api/configurations/${T1}/applications`]: () => json({ code: "window_lateness_mismatch:ml:trend-iforest" }, 422),
  });
  app = await mount("/detection/operations/replace?step=3", { state: { targetVersionId: T1 } });
  await wait(() => app.shown().includes("학습 평가 a1a1a1a1"), "step 3 directly");
  await act(async () => app.renderer.root.findAllByType(Checkbox).find((node) => node.props.id === "replace-approve").props.onCheckedChange(true));
  await app.click("모델 교체");
  await wait(() => app.shown().includes("window_lateness_mismatch"), "gate refusal code shown");
  assert.equal(app.router.state.location.pathname, "/detection/operations/replace", "stays on the replace page");
  await app.cleanup();
}

// 10) 시계열 집계가 오는 서버(항목 frame='trend'): 시계열 줄에 실행·미판정 수치, 상태는 판정 실패 비율만(미판정 40%여도 정상), 표 아래 시계열 기준 문장.
{
  const T1 = "7a1c2e3d-4b5f-4a60-9c71-8d2e3f4a5b61";
  const trendModel = { configVersionId: T1, modelKey: "trend-iforest", frame: "trend", displayName: "V1", activatedAtRevision: 8 };
  operational = { ...freshState(), activeModelSet: { ...freshState().activeModelSet, revision: 8, models: [model, trendModel] } };
  routes = baseRoutes({
    "GET /api/operations/method-status": (target) => {
      const base = report(target.searchParams.get("period"));
      return json({ ...base, methods: [...base.methods, stat({ methodId: "ml:trend-iforest", category: "ml", modelVersionId: T1, frame: "trend", runs: 720, succeeded: 430, notReady: 288, failed: 2,
        anomalous: 9, causes: [{ cause: "insufficient_traffic", count: 280 }, { cause: "invalid_score", count: 2 }], elapsedP95Ms: 2600 })] });
    },
  });
  const app = await mount("/detection/operations");
  await wait(() => app.row("ml:trend-iforest").includes("720"), "trend row with counts");
  const row = app.row("ml:trend-iforest");
  assert.ok(row.includes("정상") && !row.includes("점검 필요") && !row.includes("주의"), row);
  assert.ok(row.includes("건수 부족 280") && row.includes("점수 계산 오류 2"), "trend cause labels");
  const criteria = text(app.renderer.root.findAll((node) => node.props["data-status-criteria"] !== undefined && typeof node.type === "string")[0].children);
  assert.ok(criteria.includes("시계열 모델은 판정 실패 비율만 상태 기준으로 봅니다"), criteria);
  await app.cleanup();
}

console.log("operations page tests passed: status badges, overview, retire, restore, replace 3 steps, stale, production block, trend slot and trend apply");
