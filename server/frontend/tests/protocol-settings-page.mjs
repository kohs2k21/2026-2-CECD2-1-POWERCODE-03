import assert from "node:assert/strict";
import { register } from "node:module";
import React from "react";
import { act, create } from "react-test-renderer";

// 프로토콜 설정(contracts/protocol-settings-ui.md 3·3.1·4.1·5·5.1절) 화면 시험(로컬 가짜 fetch만, 합성 인터페이스·단계·채널 이름): 룰 설정 진입 카드,
// 목록(형식·단계·조합·확정 이상 수·확인 대기 열과 상단 건수·보조 단계 이름 끝 편집·v5 미등록 규칙 위험도 숨김·초안 없음 사유),
// 상세 새 항목(관측 구성 초안 → 정의 고르기·조합 고르기 → 저장 본문 v5), 이전 형식 항목(경로 추가·삭제·항목 삭제·[관측 구성으로 바꾸기]),
// 새 형식 항목(단계 표·그래프·조합 표·확정 이상 목록 삭제·단계 삭제 확인), 알림 미리 반영(v1 경로·v2 구성·행 빠짐), 입력 본문, 구성 키·상태 계산,
// 규칙 추천 승인, 일반 사용자 접근 불가.
register("./svg-loader.mjs", import.meta.url);
register("data:text/javascript," + encodeURIComponent('export const load = (url, context, next) => url.endsWith(".css") ? { format: "module", source: "", shortCircuit: true } : next(url, context);'));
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
globalThis.requestAnimationFrame = (callback) => setTimeout(callback, 0);
globalThis.cancelAnimationFrame = (handle) => clearTimeout(handle);
globalThis.ResizeObserver = class { observe() {} unobserve() {} disconnect() {} };

const { QueryClient, QueryClientProvider } = await import("@tanstack/react-query");
const { createMemoryRouter, RouterProvider } = await import("react-router-dom");
const { AuthSessionProvider } = await import("../src/services/auth/AuthSessionProvider.tsx");
const { appRoutes } = await import("../src/app/appRoutes.tsx");
const { isAppPath, paths } = await import("../src/app/routes.ts");
const { RuleSaveDialog } = await import("../src/features/detection/rules/RuleDialogs.tsx");
const labels = await import("../src/features/detection/rules/protocols/protocolLabels.ts");
const ruleDraft = await import("../src/features/detection/rules/ruleDraft.ts");
const approvalLib = await import("../src/features/detection/rules/candidates/candidateApproval.ts");
const reviewLib = await import("../src/features/detection/rules/protocols/protocolReview.ts");

const json = (body, status = 200) => new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });
const STATUS_DEFAULT = { PROCESS_STATUS_F: "critical", PROCESS_STATUS_P: "warning", PROCESS_STATUS_Z: "warning", PROCESS_STATUS_H: "info", PROCESS_STATUS_N: "info" };
const hardRules = (unregisteredOn = false) => [
  { id: "hard:process-status", methodVersion: "process-status-hr-v2", displayName: "상태가 S가 아님", conditionText: "STATUS ≠ S", severity: { byCode: STATUS_DEFAULT }, enabled: true, editable: ["enabled", "severity"] },
  { id: "hard:negative-duration", methodVersion: "negative-duration-v1", displayName: "시작 시각이 종료 시각보다 늦음", conditionText: "x", severity: "critical", enabled: true, editable: ["enabled"] },
  { id: "hard:transaction-failed", methodVersion: "transaction-failed-v1", displayName: "거래 실패", conditionText: "y", severity: { byCode: {}, default: "warning" }, enabled: false, editable: ["enabled", "severity"] },
  { id: "hard:unregistered-interface", methodVersion: "unregistered-interface-v1", displayName: "등록되지 않은 인터페이스",
    conditionText: "프로토콜 설정에 없는 인터페이스의 거래(켜진 프로토콜 항목이 1개 이상일 때만)", severity: "critical", enabled: unregisteredOn, editable: ["enabled", "severity"] },
];
const ENTRY_IDS = { IF_SYN_PAY: "0000000a", IF_SYN_ORDER: "0000000b", IF_SYN_CARD: "0000000c" };
const entry = (interfaceId, channelsList, extra = {}) => ({ id: `hard:proto-${ENTRY_IDS[interfaceId]}`, interfaceId,
  paths: channelsList.map((channels) => ({ channels, source: null })), severity: "critical", enabled: true, source: null, createdAtRevision: 3, updatedAtRevision: 3, ...extra });
const stageEntry = (interfaceId, stages, compositions, confirmedAnomalies = [], extra = {}) => ({ id: `hard:proto-${ENTRY_IDS[interfaceId]}`, interfaceId,
  stages, compositions, confirmedAnomalies, severity: "critical", enabled: true, source: null, createdAtRevision: 3, updatedAtRevision: 3, ...extra });
const state = (revision = 12, extra = {}) => ({
  contractVersion: "rule-set-v1", revision, contentHash: "a".repeat(64), contentHashVersion: 3, savedAt: "2026-11-13T08:00:00Z", savedBy: { actorId: "1", displayName: "admin@example.test" },
  restoredFromRevision: null, catalogVersion: "method-catalog-v2",
  counts: { hardEnabled: 2, hardTotal: 4, softEnabled: 0, softTotal: 0, relationEnabled: 0, relationTotal: 0, protocolEnabled: 0, protocolTotal: 0 },
  hardRules: hardRules(), softRules: [], relationRules: [], protocolRules: [], ...extra,
});
const SUFFIXES = ["_DEV", "_GW", "_STUB"];
const stateV5 = (revision = 12, extra = {}) => state(revision, { contentHashVersion: 5, protocolOptions: { auxiliarySuffixes: [...SUFFIXES] }, ...extra });
const draftJob = { id: "11111111-2222-4333-8444-555555555555", status: "succeeded", errorCode: null, createdAt: "2026-11-13T01:00:00.000000Z", finishedAt: "2026-11-13T01:01:00.000000Z", snapshotId: "snap-1" };
const O = (n) => `IF_SYN_ORDER_PR00${n}`;
const C = (n) => `IF_SYN_CARD_PR00${n}`;
const stageSummary = (interfaceId, extra = {}) => ({ interfaceId, status: "draft", transactions: 155, completeTransactions: 150, excludedReasons: {},
  auxiliary: { transactions: 3, processIds: [`${interfaceId}_STUB`], omittedProcessIds: 0 }, omittedStages: 0, distinctCompositions: 3,
  omittedCompositions: { compositions: 0, transactions: 0 }, listedStages: 3, listedCompositions: 3, ...extra });
const draftsHead = { state: "available", latestJob: draftJob, job: draftJob, snapshotId: "snap-1", sourceId: "src-1", period: { from: "2026-10-01T00:00:00Z", until: "2026-11-01T00:00:00Z" },
  version: 1, split: "train",
  parameters: { auxiliarySuffixes: SUFFIXES, minTransactions: 30, rarePercent: 1, maxStages: 64, maxProcessRows: 200, maxOutputStages: 256, maxVariants: 16,
    maxAuxiliaryProcessIds: 64, maxOutputCompositions: 64, reasonOrder: ["stages_incomplete"] },
  excludedReasons: {}, transactionIdMissingRows: 0,
  interfaces: [stageSummary("IF_SYN_ORDER"), stageSummary("IF_SYN_PAY", { status: "insufficient_evidence", transactions: 25, completeTransactions: 20 })] };
const orderDraft = { ...stageSummary("IF_SYN_ORDER", { excludedReasons: { stages_incomplete: 5 }, omittedCompositions: { compositions: 1, transactions: 1 } }),
  stages: [
    { processId: O(1), dependsOn: null, adapterType: "DB.READER", channelId: "CH_GW", transactions: 150 },
    { processId: O(2), dependsOn: O(1), adapterType: "DB.UPDATER", channelId: "CH_ORDER", transactions: 149,
      variants: [{ dependsOn: O(1), adapterType: "DB.UPDATER", channelId: "CH_ORDER", transactions: 119 }, { dependsOn: O(1), adapterType: "DB.WRITER", channelId: "CH_ORDER", transactions: 30 }],
      omittedVariants: 0 },
    { processId: O(3), dependsOn: O(2), adapterType: "HTTP", channelId: "CH DB", transactions: 30 },
  ],
  compositions: [
    { processIds: [O(1), O(2)], transactions: 119, ratio: 0.793333, rare: false },
    { processIds: [O(1), O(2), O(3)], transactions: 30, ratio: 0.2, rare: false },
    { processIds: [O(1)], transactions: 1, ratio: 0.006667, rare: true },
  ] };
const cardStages = [{ processId: C(1), dependsOn: null, adapterType: "DB.READER", channelId: "CH_A" }, { processId: C(2), dependsOn: C(1), adapterType: "DB.UPDATER", channelId: "CH:B" }];
/** 확정 이상 구성 키(protocol-rules.md 13절 — `:`는 %3A로). */
const CARD_KEY = `${C(1)}::DB.READER:CH_A|${C(2)}:${C(1)}:DB.UPDATER:CH%3AX`;
const reviewSummary = (revision, items) => ({ observedAt: "2026-12-14T06:00:00.000000Z", ruleSetRevision: revision, window: { events: 5000, days: 7, fromSeq: "1", truncated: false },
  totals: { interfaces: items.length, review: items.reduce((sum, item) => sum + item.review, 0), info: items.reduce((sum, item) => sum + item.info, 0) },
  items: items.map((item) => ({ lastSeenAt: "2026-12-14T05:59:00.000000Z", ...item })) });

let routes = {};
const requested = [];
globalThis.fetch = async (url, options = {}) => {
  const target = new URL(String(url), "http://local.test");
  const method = options.method ?? "GET";
  requested.push({ method, path: target.pathname, search: target.search, body: options.body ? JSON.parse(options.body) : undefined });
  if (target.pathname === "/api/auth/me") return json({ user: currentUser });
  if (target.pathname === "/api/pipeline/events") return new Response(new ReadableStream({ start() {} }), { headers: { "Content-Type": "text/event-stream" } });
  const handler = routes[`${method} ${target.pathname}`];
  return handler ? handler(target, options) : json({ code: "rule_set_storage_unavailable" }, 503);
};
const calls = (method, path) => requested.filter((item) => item.method === method && item.path === path);
const rawText = (node) => (!node ? "" : typeof node === "string" ? node : Array.isArray(node) ? node.map(rawText).join("") : rawText(node.children));
const text = (node) => rawText(node).replace(/\s+/g, " ").trim();
const tick = (ms = 10) => act(async () => new Promise((resolve) => setTimeout(resolve, ms)));
const wait = async (check, label, tries = 200) => {
  for (let i = 0; i < tries && !check(); i++) await tick();
  assert.ok(check(), label);
};
let currentUser;
const mount = async (path, userType = "admin", locationState = undefined) => {
  currentUser = { id: `${userType}-1`, email: `${userType}@example.test`, userType, createdAt: "2026-10-01T00:00:00Z" };
  storage.set("token", `token-${userType}`);
  const client = new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: Infinity }, mutations: { gcTime: Infinity } } });
  const router = createMemoryRouter(appRoutes, { initialEntries: [locationState ? { pathname: path, state: locationState } : path] });
  let renderer;
  await act(async () => {
    renderer = create(React.createElement(QueryClientProvider, { client }, React.createElement(AuthSessionProvider, null, React.createElement(RouterProvider, { router }))));
  });
  const shown = () => text(renderer.toJSON());
  const cleanup = async () => { await act(async () => renderer.unmount()); router.dispose(); client.clear(); };
  const click = async (label, index = 0) => {
    const buttons = renderer.root.findAll((n) => n.type === "button" && text(n.children).includes(label) && !n.props.disabled);
    assert.ok(buttons[index], `button ${label}`);
    await act(async () => buttons[index].props.onClick?.({ stopPropagation() {}, preventDefault() {} }));
  };
  return { renderer, router, client, shown, cleanup, click };
};
const byData = (app, key) => app.renderer.root.findAll((node) => node.props?.[key] !== undefined && typeof node.type === "string");
const rowsOf = (app, key) => byData(app, key).map((row) => row.findAllByType("td").map((td) => text(td.children)));
const pendingOf = (app) => app.renderer.root.findByType(RuleSaveDialog).props.pending;
const buttonExact = (app, label) => app.renderer.root.findAll((n) => n.type === "button" && text(n.children) === label)[0];
const byLabel = (app, label, prop) => app.renderer.root.findAll((n) => n.props?.["aria-label"] === label && typeof n.props[prop] === "function")[0];
const saveDialogs = (app) => app.renderer.root.findAllByType(RuleSaveDialog).length;
const previewOk = (changes, warnings = []) => () => json({ valid: true, summary: {}, hardDisabledAfterSave: [], changes, warnings });

// 1) 문구·주소·비교 규칙
{
  assert.equal(paths.detectionRuleProtocol("IF A/%"), "/detection/rules/protocols/IF%20A%2F%25");
  assert.ok(isAppPath("/detection/rules/protocols") && isAppPath("/detection/rules/protocols/IF_A"));
  assert.deepEqual(labels.parseChannelLines("CH_A\r\n 채널 B \n\nCH:C\n"), ["CH_A", " 채널 B ", "CH:C"], "no trim, CR removed, blank lines dropped");
  assert.ok(labels.samePath(["A", "B"], ["A", "B"]) && !labels.samePath(["A", "B"], ["A", "B "]) && !labels.samePath(["A"], ["A", "A"]));
  assert.deepEqual([0, 0.0004, 0.764331, 0.9996, 1].map(labels.ratioText), ["0%", "0.1%", "76.4%", "99.9%", "100%"]);
  assert.equal(labels.UNREGISTERED_WITHOUT_ENTRIES, "켜진 프로토콜 항목이 없어 등록되지 않은 인터페이스 규칙이 아무것도 판정하지 않습니다.", "same sentence as the API warning");
  // 4.1절 [사용자 확인 문구]
  assert.equal(labels.STAGE_LIST_LEAD, "인터페이스별 정상 프로토콜(단계 구성)을 등록합니다. 거래 완료 때 등록된 단계 구성과 비교해, 바뀐 단계나 처음 보는 조합이 있으면 확인 요청을 보냅니다. 관리자가 이상으로 확정한 구성만 이상으로 판정합니다.");
  assert.equal(labels.reviewCountText(3, 1), "확인 필요 3 · 참고 1");
  assert.deepEqual(["stage_ambiguous", "stage_value_absent", "stages_too_many", "process_count_absent", "stages_incomplete", "process_count_mismatch"].map(labels.pathReasonText),
    ["단계 값 모호", "단계 값 없음", "비교하는 단계가 64개를 넘음", "PROCESS_COUNT 없음", "단계 행 빠짐", "PROCESS_COUNT보다 단계가 많음"]);
  assert.equal(labels.protocolSaveErrorText("protocol_stage_invalid:hard:proto-0000000a"), "단계 값이 맞지 않습니다(빈 값·\\N·512자 초과 등)", "422 code with the item ref");
  assert.equal(labels.protocolSaveErrorText("protocol_path_invalid:x"), null, "old codes stay as codes");
}

// 2) 룰 설정 진입 카드
{
  routes = {
    "GET /api/rule-set": () => json(state(12, { protocolRules: [entry("IF_SYN_PAY", [["CH_GW", "CH_PAY"]])] })),
    "GET /api/rule-set/history": () => json({ items: [], pagination: { limit: 50, hasMore: false, nextCursor: null } }),
    "GET /api/jobs/capabilities": () => json({ methodCatalog: { softRuleFields: [] } }),
  };
  const app = await mount(paths.detectionRules);
  // 사이드바 목차에도 "프로토콜 설정"이 있으므로 카드 설명으로 기다린다.
  await wait(() => app.shown().includes("인터페이스별 단계 구성"), "entry card");
  assert.ok(app.shown().includes("인터페이스별 단계 구성 · 정상 프로토콜 1개(켜짐 1개)"), app.shown().slice(0, 400));
  const link = app.renderer.root.findAll((n) => n.type === "a" && n.props.href === "/detection/rules/protocols");
  assert.equal(link.length, 1);
  assert.ok(app.shown().includes("관계 규칙: 표시할 항목이 없습니다."));
  await app.cleanup();
}

// 3) 목록(v5): 형식·단계·조합·확정 이상 수, 확인 대기 열·상단 건수(요약 API), 확인 대기 행 먼저 → 인터페이스 ID 순, 검색,
//    미등록 규칙 위험도 숨김(저장값은 그대로 실어 보냄)·v5 문장, 켜기 → 확인창 → 저장 본문(두 형식 항목 그대로)
{
  let current = stateV5(12, { protocolRules: [entry("IF_SYN_PAY", [["CH_GW", "CH_PAY"], ["CH_GW", "CH_PAY%"]], { enabled: false }),
    stageEntry("IF_SYN_CARD", cardStages, [[C(1), C(2)]], [CARD_KEY])] });
  routes = {
    "GET /api/rule-set": () => json(current),
    "GET /api/rule-set/protocol-drafts": () => json(draftsHead),
    "GET /api/rule-set/protocol-reviews/summary": () => json(reviewSummary(current.revision, [{ interfaceId: "IF_SYN_NEW", review: 1, info: 0 }, { interfaceId: "IF_SYN_CARD", review: 1, info: 1 }])),
    "POST /api/rule-set/preview": previewOk([{ type: "hard_enabled", id: "hard:unregistered-interface", displayName: "등록되지 않은 인터페이스" }]),
    "PUT /api/rule-set": () => { current = stateV5(13, { hardRules: hardRules(true), protocolRules: current.protocolRules }); return json({ revision: 13, contentHash: "b".repeat(64), appliedAt: "x", changes: [] }); },
  };
  const app = await mount(paths.detectionRuleProtocols);
  await wait(() => byData(app, "data-protocol-row").length === 4 && byData(app, "data-review-totals").length === 1, "registered + observed + review-only rows");
  assert.deepEqual(rowsOf(app, "data-protocol-row"), [
    ["IF_SYN_CARD", "새 형식", "2개", "1개", "1개", "위험", "켜짐", "확인 필요 1 · 참고 1", "—"],
    ["IF_SYN_NEW", "—", "—", "—", "—", "—", "미등록", "확인 필요 1 · 참고 0", "—"],
    ["IF_SYN_ORDER", "—", "—", "—", "—", "—", "미등록", "", "완결 거래 150건"],
    ["IF_SYN_PAY", "이전 형식(채널 경로)", "—", "—", "—", "위험", "꺼짐", "", "완결 거래 20건 · 근거 부족"],
  ], "pending rows first, then interface id");
  assert.equal(text(byData(app, "data-review-totals")[0].children), "확인 필요 2 · 참고 1", "top count from summary totals");
  assert.equal(calls("GET", "/api/rule-set/protocol-reviews/summary").at(-1).search, "", "summary has no query");
  assert.ok(app.shown().includes(labels.STAGE_LIST_LEAD));
  assert.ok(app.shown().includes("관측 구성 초안 · 후보 작업 완료"));
  assert.ok(app.shown().includes(labels.UNREGISTERED_V5), "v5 card sentence");
  assert.equal(app.renderer.root.findAll((n) => n.props?.["aria-label"] === "등록되지 않은 인터페이스 위험도").length, 0, "severity hidden under v5");
  const search = app.renderer.root.findAll((n) => n.type === "input" && n.props["aria-label"] === "인터페이스 검색")[0];
  await act(async () => search.props.onChange({ target: { value: "order" } }));
  assert.deepEqual(rowsOf(app, "data-protocol-row").map((row) => row[0]), ["IF_SYN_ORDER"], "case-insensitive substring");
  await act(async () => search.props.onChange({ target: { value: "nothing" } }));
  assert.ok(app.shown().includes("검색 결과가 없습니다."));
  const toggle = byLabel(app, "등록되지 않은 인터페이스 켜기", "onCheckedChange");
  await act(async () => toggle.props.onCheckedChange(true));
  await wait(() => saveDialogs(app) === 1, "confirm dialog");
  const preview = calls("POST", "/api/rule-set/preview").at(-1).body;
  assert.deepEqual(preview.hardRules.find((rule) => rule.id === "hard:unregistered-interface"), { id: "hard:unregistered-interface", enabled: true, severity: "critical" }, "stored severity still sent");
  assert.deepEqual(preview.protocolRules, [
    { id: "hard:proto-0000000a", interfaceId: "IF_SYN_PAY", paths: [{ channels: ["CH_GW", "CH_PAY"] }, { channels: ["CH_GW", "CH_PAY%"] }], severity: "critical", enabled: false },
    { id: "hard:proto-0000000c", interfaceId: "IF_SYN_CARD", stages: cardStages, compositions: [[C(1), C(2)]], confirmedAnomalies: [CARD_KEY], severity: "critical", enabled: true },
  ], "other items are sent as they are, both formats");
  assert.equal("protocolOptions" in preview, false, "options omitted when not changed");
  await act(async () => pendingOf(app).run(false));
  await wait(() => app.shown().includes("운영에 적용됨 · 버전 13"), "applied");
  assert.equal(calls("PUT", "/api/rule-set").length, 1);
  await app.cleanup();
}

// 3-1) 보조 단계 이름 끝: 칩 삭제·추가 → 서버 미리보기 변경 요약 확인창 → 저장 본문 protocolOptions, 입력 확인(\N·중복·길이)
{
  const current = stateV5(14);
  routes = {
    "GET /api/rule-set": () => json(current),
    "GET /api/rule-set/protocol-drafts": () => json(draftsHead),
    "GET /api/rule-set/protocol-reviews/summary": () => json(reviewSummary(current.revision, [])),
    "POST /api/rule-set/preview": previewOk([{ type: "protocol_options_updated", diff: { auxiliarySuffixes: { from: SUFFIXES, to: ["_DEV", "_STUB"] } } }]),
  };
  const app = await mount(paths.detectionRuleProtocols);
  await wait(() => byData(app, "data-suffix").length === 3, "suffix chips");
  await tick(30);
  assert.equal(byData(app, "data-review-totals").length, 0, "no pending count when zero");
  assert.ok(app.shown().includes(`${labels.SUFFIXES_HELP} ${labels.SUFFIXES_LIMIT}`));
  await act(async () => byLabel(app, "_GW 삭제", "onClick").props.onClick());
  await wait(() => saveDialogs(app) === 1, "confirm");
  assert.deepEqual(calls("POST", "/api/rule-set/preview").at(-1).body.protocolOptions, { auxiliarySuffixes: ["_DEV", "_STUB"] });
  assert.deepEqual(pendingOf(app).changes.map(ruleDraft.changeLine), ["프로토콜 설정 수정 · 보조 단계 이름 끝 · _DEV, _GW, _STUB → _DEV, _STUB"]);
  await act(async () => app.renderer.root.findByType(RuleSaveDialog).props.onCancel());
  const input = () => app.renderer.root.findAll((n) => n.type === "input" && n.props["aria-label"] === "끝말 추가")[0];
  const alertText = () => byData(app, "data-auxiliary-suffixes")[0].findAll((n) => n.props?.role === "alert" && typeof n.type === "string").map((n) => text(n.children)).join("");
  for (const [value, message] of [["\\N", "\\N은 값이 없음을 뜻해 쓸 수 없습니다."], ["_DEV", "이미 있는 끝말입니다."], ["x".repeat(33), labels.SUFFIXES_LIMIT]]) {
    await act(async () => input().props.onChange({ target: { value } }));
    assert.equal(alertText(), message, value.slice(0, 5));
    assert.equal(buttonExact(app, "추가").props.disabled, true);
  }
  await act(async () => input().props.onChange({ target: { value: " _TEMP" } }));
  assert.equal(alertText(), "");
  await act(async () => buttonExact(app, "추가").props.onClick());
  await wait(() => saveDialogs(app) === 1, "confirm add");
  assert.deepEqual(calls("POST", "/api/rule-set/preview").at(-1).body.protocolOptions, { auxiliarySuffixes: [...SUFFIXES, " _TEMP"] }, "raw value, server sorts");
  await app.cleanup();
}

// 4) 초안 없음 사유는 빈 목록이 아니라 명시 문구
{
  routes = {
    "GET /api/rule-set": () => json(state()),
    "GET /api/rule-set/protocol-drafts": () => json({ state: "protocol_drafts_unavailable", reason: "not_in_result", latestJob: draftJob, job: draftJob }),
  };
  const app = await mount(paths.detectionRuleProtocols);
  await wait(() => byData(app, "data-drafts-unavailable").length === 1, "unavailable reason");
  assert.equal(text(byData(app, "data-drafts-unavailable")[0].children), "관측 구성 초안 없음 · 최근 후보 작업 결과에 단계 구성 집계가 없습니다(다시 만들기 필요)");
  // 요약 API 오류는 빈 목록으로 바꾸지 않고 코드를 보인다(5.2절 503).
  await wait(() => byData(app, "data-review-error").length === 1, "summary error shown");
  assert.equal(text(byData(app, "data-review-error")[0].children), "확인 대기 조회 실패 · rule_set_storage_unavailable");
  assert.ok(app.shown().includes("정상 프로토콜: 표시할 항목이 없습니다."));
  await app.cleanup();
}

// 4-1) 후보 작업 요청은 규칙 추천 화면 한 곳(사용자 11/15): 목록에는 [후보 작업 요청] 대신 "추천 n건 보기"(규칙 추천 › 실행 흐름 규칙 › 경로).
// 초안 상태 줄의 최근 작업(대기·실패)은 그대로 보이고, 대기·실행 중이면 5초 조회 → 성공하면 초안 표가 들어온다, 실패는 `실패 · <코드>`
{
  const candidateLabels = await import("../src/features/detection/rules/candidates/candidateLabels.ts");
  const pageButton = (app, label) => app.renderer.root.findAll((n) => n.type === "button" && text(n.children) === label)[0];
  const NEW_JOB = "44444444-5555-4666-8777-888888888888";
  const newJob = { ...draftJob, id: NEW_JOB, snapshotId: "snap-2" };
  let phase = "queued";
  routes = {
    "GET /api/rule-set": () => json(state()),
    "GET /api/rule-set/protocol-drafts": () => json(phase === "queued" ? { state: "protocol_drafts_unavailable", reason: "not_in_result", latestJob: { ...newJob, status: "queued", finishedAt: null }, job: draftJob }
      : phase === "failed" ? { state: "protocol_drafts_unavailable", reason: "not_in_result", latestJob: { ...newJob, status: "failed", errorCode: "relation_snapshot_not_ready" }, job: draftJob }
        : { ...draftsHead, latestJob: newJob, job: newJob, snapshotId: "snap-2" }),
    // 건수는 건수 요약 API(rule-candidates-ui.md 2-1절)가 센다 — 화면은 초안 목록으로 다시 세지 않는다.
    "GET /api/rule-set/candidates/summary": () => json(phase === "queued"
      ? { latestJob: { ...newJob, status: "queued", finishedAt: null }, job: null, ruleSetRevision: 12, counts: { anomaly: 0, relation: 0, protocol: 0 } }
      : { latestJob: newJob, job: newJob, ruleSetRevision: 12, counts: { anomaly: 0, relation: 0, protocol: 2 } }),
  };
  const app = await mount(paths.detectionRuleProtocols);
  await wait(() => byData(app, "data-latest-job").length === 1, "queued job shown");
  assert.equal(pageButton(app, candidateLabels.JOB_REQUEST), undefined, "no request button on the protocol list");
  assert.equal(byData(app, "data-candidate-running").length, 0);
  const recommend = () => app.renderer.root.findAll((n) => typeof n.type !== "string" && n.props?.["data-recommend-link"] === "flow")[0];
  assert.deepEqual([recommend().props.to, recommend().props.state], ["/detection/rules/candidates?tab=flow#recommend-paths", { returnTo: "/detection/rules/protocols" }], "link to the paths section of rule recommendations");
  await wait(() => text(recommend().children) === "추천 0건 보기", "no draft yet: zero");
  const latest = byData(app, "data-latest-job")[0];
  assert.ok(text(latest.children).startsWith("최근 작업 대기"), text(latest.children));
  assert.equal(latest.findAllByType("a")[0].props.href, `/detection/operations/jobs/${NEW_JOB}`, "job detail link");
  phase = "succeeded";
  await wait(() => byData(app, "data-protocol-row").length === 2 && byData(app, "data-latest-job").length === 0, "drafts table filled after polling", 800);
  assert.equal(byData(app, "data-drafts-unavailable").length, 0);
  await wait(() => text(recommend().children) === "추천 2건 보기", "summary count re-read while the job runs", 800);
  assert.deepEqual(calls("GET", "/api/rule-set/candidates/summary").at(-1).search, "", "summary has no query");
  await app.cleanup();
  phase = "failed";
  const failed = await mount(paths.detectionRuleProtocols);
  await wait(() => byData(failed, "data-latest-job").length === 1, "failed job shown");
  assert.ok(text(byData(failed, "data-latest-job")[0].children).startsWith("최근 작업 실패 · relation_snapshot_not_ready"), "failure keeps the code; old reason stays");
  assert.equal(byData(failed, "data-drafts-unavailable").length, 1);
  await failed.cleanup();
}

// 5) 상세(첫 항목, 새 형식): 초안을 불러와 정의를 고르고(variants) 고른 조합만 추가, 미등록 규칙 켬 미리 선택(v5 문장), 저장 본문 v5
{
  let current = stateV5(12);
  routes = {
    "GET /api/rule-set": () => json(current),
    "GET /api/rule-set/protocol-drafts": (target) => json({ ...draftsHead, interface: target.searchParams.get("interfaceId") === "IF_SYN_ORDER" ? orderDraft : null }),
    "POST /api/rule-set/preview": previewOk([{ type: "hard_enabled", id: "hard:unregistered-interface", displayName: "등록되지 않은 인터페이스" },
      { type: "protocol_added", id: null, clientRef: "protocol-new", interfaceId: "IF_SYN_ORDER", stages: 3, compositions: 2, confirmedAnomalies: 0 }]),
    "PUT /api/rule-set": () => {
      current = stateV5(13, { hardRules: hardRules(true), protocolRules: [stageEntry("IF_SYN_ORDER", [{ processId: O(1), dependsOn: null, adapterType: "DB.READER", channelId: "CH_GW" }], [[O(1)]])] });
      return json({ revision: 13, contentHash: "b".repeat(64), appliedAt: "x", changes: [] });
    },
  };
  requested.length = 0;
  const app = await mount(paths.detectionRuleProtocol("IF_SYN_ORDER"), "admin", { returnTo: paths.detectionRuleProtocols });
  await wait(() => app.shown().includes("새 항목"), "new entry");
  assert.ok(!calls("GET", "/api/rule-set/protocol-drafts").length, "drafts are read only on request");
  assert.ok(app.shown().includes("확인 필요 · 단계를 1개 이상 등록해 주세요"));
  assert.equal(text(byData(app, "data-protocol-format")[0].children), "새 형식", "new items are new format only");
  assert.equal(byData(app, "data-allowed-path").length, 0, "no path table for new items");
  const back = app.renderer.root.findAll((n) => n.type === "a" && n.props["aria-label"]?.startsWith("뒤로"))[0];
  assert.equal(back.props.href, "/detection/rules/protocols");
  await app.click("관측 구성으로 초안 만들기");
  await wait(() => byData(app, "data-draft-stage").length === 3 && byData(app, "data-draft-composition").length === 3, "draft rows");
  assert.equal(calls("GET", "/api/rule-set/protocol-drafts").at(-1).search, "?interfaceId=IF_SYN_ORDER");
  assert.deepEqual(rowsOf(app, "data-draft-composition").map((row) => row.slice(1)), [
    [`${O(1)}${O(2)}`, "119건", "79.3%", ""], [`${O(1)}${O(2)}${O(3)}`, "30건", "20.0%", ""], [O(1), "1건", "0.6%", "드묾 · 1% 미만"],
  ]);
  assert.equal(text(byData(app, "data-draft-complete")[0].children), "완결 거래 150건 / 이 인터페이스 거래 155건");
  assert.equal(text(byData(app, "data-draft-excluded")[0].children), "완결 거래가 아닌 거래 · 단계 행 빠짐 5건");
  assert.ok(text(byData(app, "data-draft-auxiliary")[0].children).includes("IF_SYN_ORDER_STUB"));
  assert.ok(text(byData(app, "data-draft-omitted")[0].children).startsWith("표시하지 않은 조합 1개 · 거래 1건"));
  assert.equal(text(byData(app, "data-variants-help")[0].children), labels.VARIANTS_HELP);
  assert.equal(byData(app, "data-stage-variants").length, 1, "only the stage with two definitions has a picker");
  await act(async () => byLabel(app, `${O(2)} 정의 고르기`, "onChange").props.onChange({ target: { value: "1" } }));
  const pick = (label) => byLabel(app, `${label} 선택`, "onCheckedChange");
  await act(async () => pick(`${O(1)} + ${O(2)}`).props.onCheckedChange(true));
  await act(async () => pick(`${O(1)} + ${O(2)} + ${O(3)}`).props.onCheckedChange(true));
  await app.click("선택한 구성 추가");
  await wait(() => byData(app, "data-stage").length === 3 && byData(app, "data-composition").length === 2, "stages and compositions added");
  assert.deepEqual(rowsOf(app, "data-stage"), [
    [O(1), "시작", "DB.READER", "CH_GW", "추가", "삭제"],
    [O(2), O(1), "DB.WRITER", "CH_ORDER", "추가초안에 정의가 둘 이상", "삭제"],
    [O(3), O(2), "HTTP", "CH DB", "추가", "삭제"],
  ], "chosen definition, raw values");
  assert.equal(byData(app, "data-draft-composition").filter((row) => text(row.children).includes("등록됨")).length, 2, "added compositions are marked in the draft table");
  assert.deepEqual(rowsOf(app, "data-composition").map((row) => row.slice(1, 3)), [["119건", "79.3%"], ["30건", "20.0%"]], "draft counts in the composition table");
  const first = app.renderer.root.findAll((n) => n.props?.id === "protocol-first-unregistered" && typeof n.props.onCheckedChange === "function")[0];
  assert.equal(first.props.checked, true, "unregistered-interface rule pre-selected on the first entry");
  assert.ok(app.shown().includes(labels.FIRST_ENTRY_UNREGISTERED_V5));
  await app.click("저장");
  await wait(() => saveDialogs(app) === 1, "confirm");
  const body = calls("POST", "/api/rule-set/preview").at(-1).body;
  assert.deepEqual(body.protocolRules, [{ id: null, clientRef: "protocol-new", interfaceId: "IF_SYN_ORDER", severity: "critical", enabled: true,
    stages: [
      { processId: O(1), dependsOn: null, adapterType: "DB.READER", channelId: "CH_GW" },
      { processId: O(2), dependsOn: O(1), adapterType: "DB.WRITER", channelId: "CH_ORDER" },
      { processId: O(3), dependsOn: O(2), adapterType: "HTTP", channelId: "CH DB" },
    ],
    compositions: [[O(1), O(2)], [O(1), O(2), O(3)]], confirmedAnomalies: [],
    source: { jobId: draftJob.id, snapshotId: "snap-1", period: draftsHead.period } }]);
  assert.equal(body.hardRules.find((rule) => rule.id === "hard:unregistered-interface").enabled, true);
  assert.deepEqual([body.relationRules, body.softRules, body.restoreFromRevision], [[], [], null]);
  assert.deepEqual(pendingOf(app).changes.map(ruleDraft.changeLine).at(-1), "정상 프로토콜 추가 · IF_SYN_ORDER · 단계 3개 · 조합 2개");
  await act(async () => pendingOf(app).run(false));
  await wait(() => app.shown().includes("운영에 적용됨 · 버전 13") && app.shown().includes("등록됨") && !app.shown().includes("새 항목"), "saved and reloaded");
  assert.ok(!app.shown().includes("hard:proto-"), "no internal rule id on screen");
  assert.ok(!app.shown().includes("확인 필요 ·"), "edit reset to the saved state");
  assert.equal(app.renderer.root.findAll((n) => n.props?.["aria-label"] === "LLM 설명").length, 0, "no LLM explanation box on new-format items");
  await app.cleanup();
}

// 6) 상세(기존 항목): 경로 직접 추가·삭제, 꺼짐 유지 → 미등록 규칙 선택 없음, 항목 삭제 → 목록으로
{
  let current = state(20, { hardRules: hardRules(true), protocolRules: [entry("IF_SYN_PAY", [["CH_GW", "CH_PAY"], ["CH_GW", "CH_BANK:01"]])] });
  routes = {
    "GET /api/rule-set": () => json(current),
    "GET /api/rule-set/protocol-drafts": () => json(draftsHead),
    "POST /api/rule-set/preview": previewOk([{ type: "protocol_updated", id: "hard:proto-0000000a", interfaceId: "IF_SYN_PAY", diff: { pathsAdded: [["CH_GW", " CH_X"]], pathsRemoved: [["CH_GW", "CH_BANK:01"]] } }]),
    "PUT /api/rule-set": () => { current = state(21, { hardRules: hardRules(true) }); return json({ revision: 21, contentHash: "c".repeat(64), appliedAt: "x", changes: [] }); },
  };
  const app = await mount(paths.detectionRuleProtocol("IF_SYN_PAY"));
  await wait(() => byData(app, "data-allowed-path").length === 2, "stored paths");
  assert.equal(app.renderer.root.findAll((n) => n.props?.id === "protocol-first-unregistered").length, 0, "not the first entry");
  const saveButton = () => app.renderer.root.findAll((n) => n.type === "button" && text(n.children) === "저장")[0];
  assert.equal(saveButton().props.disabled, true, "no change yet");
  await app.click("경로 추가");
  // 대화상자 본문(포털)은 시험 렌더러에 그려지지 않으므로 본문은 따로 시험하고(9), 여기서는 추가 명령만 부른다.
  const addDialog = app.renderer.root.findAll((n) => typeof n.props?.onAdd === "function" && Array.isArray(n.props.existing))[0];
  await act(async () => addDialog.props.onAdd(["CH_GW", " CH_X"]));
  await wait(() => byData(app, "data-allowed-path").length === 3, "manual path added");
  await act(async () => app.renderer.root.findAll((n) => n.type === "button" && n.props["aria-label"] === "CH_GW → CH_BANK:01 삭제")[0].props.onClick());
  assert.equal(byData(app, "data-removed-path").length, 1, "removed stored path shown until saved");
  await act(async () => saveButton().props.onClick());
  await wait(() => app.renderer.root.findAllByType(RuleSaveDialog).length === 1, "confirm");
  assert.deepEqual(calls("POST", "/api/rule-set/preview").at(-1).body.protocolRules, [{ id: "hard:proto-0000000a", interfaceId: "IF_SYN_PAY", severity: "critical", enabled: true,
    paths: [{ channels: ["CH_GW", "CH_PAY"] }, { channels: ["CH_GW", " CH_X"] }] }], "raw channel values, no source for manual paths");
  assert.deepEqual(pendingOf(app).changes.map(ruleDraft.changeLine), ["정상 프로토콜 수정 · IF_SYN_PAY · 허용 경로 추가 CH_GW →  CH_X, 허용 경로 삭제 CH_GW → CH_BANK:01"]);
  await act(async () => app.renderer.root.findByType(RuleSaveDialog).props.onCancel());
  await app.click("항목 삭제");
  const confirm = app.renderer.root.findAll((n) => typeof n.props?.onConfirm === "function" && n.props.actionText === "다음")[0];
  assert.equal(confirm.props.message, "IF_SYN_PAY 항목(허용 경로 2개)을 삭제합니다. 다음 확인창에서 저장하면 운영에 반영됩니다.");
  await act(async () => confirm.props.onConfirm());
  await wait(() => app.renderer.root.findAllByType(RuleSaveDialog).length === 1, "delete confirm");
  assert.deepEqual(calls("POST", "/api/rule-set/preview").at(-1).body.protocolRules, [], "entry removed from the full state");
  await act(async () => pendingOf(app).run(false));
  await wait(() => app.router.state.location.pathname === paths.detectionRuleProtocols, "back to the list after delete");
  await app.cleanup();
}

// 6-1) 이전 형식 항목 [관측 구성으로 바꾸기]: 초안 요약으로 단추를 켜고(없음·근거 부족이면 끄고 사유), 누르면 그 인터페이스 초안을 읽어
//      드묾이 아닌 조합 전부와 가장 흔한 정의로 같은 id의 새 형식 편집 상태 → 경로는 "저장하면 삭제" → 저장 본문·변경 요약(formatChanged)
{
  const current = stateV5(22, { hardRules: hardRules(true), protocolRules: [entry("IF_SYN_ORDER", [["CH_GW", "CH_ORDER"]]), entry("IF_SYN_PAY", [["CH_GW", "CH_PAY"]])] });
  routes = {
    "GET /api/rule-set": () => json(current),
    "GET /api/rule-set/protocol-drafts": (target) => json({ ...draftsHead, ...(target.searchParams.has("interfaceId") ? { interface: target.searchParams.get("interfaceId") === "IF_SYN_ORDER" ? orderDraft : null } : {}) }),
    "POST /api/rule-set/preview": previewOk([{ type: "protocol_updated", id: "hard:proto-0000000b", interfaceId: "IF_SYN_ORDER", diff: {
      formatChanged: ["paths", "stages"], pathsAdded: [], pathsRemoved: [["CH_GW", "CH_ORDER"]], stagesAdded: [O(1), O(2), O(3)], stagesRemoved: [], stagesChanged: [],
      compositionsAdded: [[O(1), O(2)], [O(1), O(2), O(3)]], compositionsRemoved: [], confirmedAdded: [], confirmedRemoved: [] } }]),
  };
  const app = await mount(paths.detectionRuleProtocol("IF_SYN_ORDER"));
  await wait(() => byData(app, "data-old-format").length === 1 && buttonExact(app, labels.CONVERT_BUTTON)?.props.disabled === false, "convert enabled");
  assert.ok(app.shown().includes(labels.CONVERT_HELP));
  assert.equal(app.renderer.root.findAll((n) => n.props?.["aria-label"] === "LLM 설명").length, 0, "no path explanation box (path drafts are no longer produced)");
  await act(async () => buttonExact(app, labels.CONVERT_BUTTON).props.onClick());
  await wait(() => byData(app, "data-format-change").length === 1 && byData(app, "data-stage").length === 3, "converted edit state");
  assert.equal(calls("GET", "/api/rule-set/protocol-drafts").at(-1).search, "?interfaceId=IF_SYN_ORDER");
  assert.equal(text(byData(app, "data-format-change")[0].children), "이전 형식(채널 경로) → 새 형식");
  assert.deepEqual(rowsOf(app, "data-stage").map((row) => row.slice(0, 4)), [[O(1), "시작", "DB.READER", "CH_GW"], [O(2), O(1), "DB.UPDATER", "CH_ORDER"], [O(3), O(2), "HTTP", "CH DB"]],
    "most common definitions");
  assert.equal(byData(app, "data-composition").length, 2, "rare composition is not picked by default");
  assert.equal(byData(app, "data-removed-path").length, 1, "paths disappear on save");
  await app.click("저장");
  await wait(() => saveDialogs(app) === 1, "confirm");
  const item = calls("POST", "/api/rule-set/preview").at(-1).body.protocolRules.find((rule) => rule.interfaceId === "IF_SYN_ORDER");
  assert.deepEqual(item, { id: "hard:proto-0000000b", interfaceId: "IF_SYN_ORDER", severity: "critical", enabled: true,
    stages: [{ processId: O(1), dependsOn: null, adapterType: "DB.READER", channelId: "CH_GW" }, { processId: O(2), dependsOn: O(1), adapterType: "DB.UPDATER", channelId: "CH_ORDER" },
      { processId: O(3), dependsOn: O(2), adapterType: "HTTP", channelId: "CH DB" }],
    compositions: [[O(1), O(2)], [O(1), O(2), O(3)]], confirmedAnomalies: [] }, "same id, no paths, no source");
  assert.deepEqual(pendingOf(app).changes.map(ruleDraft.changeLine), [
    `정상 프로토콜 수정 · IF_SYN_ORDER · 형식 이전 형식(채널 경로) → 새 형식, 허용 경로 삭제 CH_GW → CH_ORDER, 단계 추가 ${O(1)}, ${O(2)}, ${O(3)}, 조합 추가 ${O(1)} + ${O(2)} / ${O(1)} + ${O(2)} + ${O(3)}`,
  ]);
  await app.cleanup();
  // 근거 부족·초안 없음이면 단추를 끄고 사유를 보인다.
  current.protocolRules.push({ ...entry("IF_SYN_PAY", [["CH_X"]]), id: "hard:proto-0000000d", interfaceId: "IF_SYN_GONE" });
  for (const [interfaceId, reason] of [["IF_SYN_PAY", labels.CONVERT_INSUFFICIENT], ["IF_SYN_GONE", labels.CONVERT_NO_DRAFT]]) {
    const blocked = await mount(paths.detectionRuleProtocol(interfaceId));
    await wait(() => byData(blocked, "data-convert-blocked").length === 1, `${interfaceId} blocked`);
    assert.equal(text(byData(blocked, "data-convert-blocked")[0].children), reason);
    assert.equal(buttonExact(blocked, labels.CONVERT_BUTTON).props.disabled, true);
    await blocked.cleanup();
  }
}

// 6-2) 새 형식 항목: 단계 표·단계 그래프·조합 표·확정 이상 목록(키를 풀어 단계 표, 삭제 = 확정 거둠), 단계 삭제는 쓰는 조합을 먼저 알리고 함께 삭제
{
  let current = stateV5(25, { hardRules: hardRules(true), protocolRules: [stageEntry("IF_SYN_CARD", cardStages, [[C(1), C(2)]], [CARD_KEY, "not-a-key"])] });
  routes = {
    "GET /api/rule-set": () => json(current),
    "POST /api/rule-set/preview": previewOk([{ type: "protocol_updated", id: "hard:proto-0000000c", interfaceId: "IF_SYN_CARD", diff: {
      stagesAdded: [], stagesRemoved: [], stagesChanged: [], compositionsAdded: [], compositionsRemoved: [], confirmedAdded: [], confirmedRemoved: [CARD_KEY] } }]),
  };
  const app = await mount(paths.detectionRuleProtocol("IF_SYN_CARD"));
  await wait(() => byData(app, "data-stage").length === 2, "stage table");
  assert.deepEqual(rowsOf(app, "data-stage"), [[C(1), "시작", "DB.READER", "CH_A", "", "삭제"], [C(2), C(1), "DB.UPDATER", "CH:B", "", "삭제"]]);
  assert.deepEqual(byData(app, "data-composition").map((row) => row.props["data-composition"]), [`${C(1)}:${C(2)}`]);
  assert.equal(byData(app, "data-confirmed").length, 2);
  const confirmedText = text(byData(app, "data-confirmed")[0].children);
  assert.ok(confirmedText.includes(`${C(2)}${C(1)}DB.UPDATERCH:X`), `key decoded for display: ${confirmedText}`);
  assert.ok(text(byData(app, "data-confirmed")[1].children).startsWith("not-a-key"), "unparsable key shown raw");
  await wait(() => byData(app, "data-stage-graph").length === 1, "stage graph");
  assert.deepEqual(app.renderer.root.findAll((n) => n.props?.["data-pattern-step"] !== undefined && typeof n.type === "string").map((n) => n.props["data-pattern-step"]), [C(1), C(2)], "stage = node");
  assert.equal(text(byData(app, "data-pattern-counts")[0].children), "단계 2 · 앞 단계 연결 1");
  assert.equal(app.renderer.root.findAll((n) => n.props?.["aria-label"] === "LLM 설명").length, 0, "no LLM box on new-format items");
  await act(async () => app.renderer.root.findAll((n) => n.type === "button" && n.props["aria-label"] === "이상으로 확정한 구성 삭제")[0].props.onClick());
  assert.equal(byData(app, "data-removed-confirmed").length, 1, "removed confirmed key shown until saved");
  await app.click("저장");
  await wait(() => saveDialogs(app) === 1, "confirm");
  assert.deepEqual(calls("POST", "/api/rule-set/preview").at(-1).body.protocolRules[0].confirmedAnomalies, ["not-a-key"]);
  assert.deepEqual(pendingOf(app).changes.map(ruleDraft.changeLine), ["정상 프로토콜 수정 · IF_SYN_CARD · 이상으로 확정한 구성 삭제 1개"]);
  await act(async () => app.renderer.root.findByType(RuleSaveDialog).props.onCancel());
  await act(async () => byLabel(app, `${C(1)} 단계 삭제`, "onClick").props.onClick());
  const ask = app.renderer.root.findAll((n) => typeof n.props?.onConfirm === "function" && n.props.title === "단계 삭제")[0];
  assert.equal(ask.props.message, `${C(1)} 단계를 쓰는 조합 1개도 함께 삭제합니다.`);
  await act(async () => ask.props.onConfirm());
  await wait(() => byData(app, "data-stage").length === 1 && byData(app, "data-composition").length === 0, "stage and its composition removed");
  assert.ok(app.shown().includes("확인 필요 · 조합을 1개 이상 등록해 주세요"));
  assert.equal(byData(app, "data-removed-stage").length, 1);
  await app.cleanup();
  // 확정 전용 항목: 단계·조합 표 대신 안내
  current = stateV5(26, { protocolRules: [stageEntry("IF_SYN_CARD", [], [], [CARD_KEY])] });
  const only = await mount(paths.detectionRuleProtocol("IF_SYN_CARD"));
  await wait(() => byData(only, "data-confirm-only").length === 1, "confirm-only notice");
  assert.equal(text(byData(only, "data-confirm-only")[0].children), labels.CONFIRM_ONLY);
  assert.ok(!only.shown().includes("확인 필요 ·"), "confirm-only item is valid");
  await only.cleanup();
}

// 7) 규칙 추천 승인: 관계 후보 → relationRules 새 항목(서버 id 발급), 이미 같은 조건이 있으면 승인됨
{
  const JOB = "8cc86810-673b-4886-87b1-e026856fe636";
  const draft = { kind: "precedes", scope: { interfaceId: "IF-A", adapterType: "HTTP" }, from: { processId: "P1" }, to: { processId: "P2" }, match: null, enabled: true, source: { jobId: JOB } };
  const detail = { job: { ...draftJob, id: JOB }, snapshotId: "snap-1", sourceId: "s-1", period: { from: null, until: null, timeBasis: null }, generatedAt: null, experimental: true,
    parameters: { minApplicable: 30, candidatePercent: 99, reviewPercent: 95, maxCounterexamples: 5 }, isLatest: true, approval: { available: true, reason: null, contentHashVersion: 3 },
    type: "relation", relation: { candidateId: `${JOB}.r0`, kind: "precedes", status: "candidate", approvable: true, listedForPairing: false, pairApprovable: null, interfaceId: "IF-A",
      scope: { adapterType: "HTTP" }, from: { processId: "P1" }, to: { processId: "P2" }, match: null, counts: { applicable: 100, satisfied: 100, violated: 0, undetermined: 0 },
      satisfactionRate: 1, evaluatedAt: "successor", patternEdgeId: null, nonStandardProcessId: false, violationReasons: {}, undeterminedReasons: {}, violationsByTransactionStatus: {},
      fromAdapterTypes: [], bySuffixClass: null },
    counterexamples: [], pairedPrecedes: null, ruleDraft: draft };
  let current = state(30);
  routes = {
    "GET /api/rule-set": () => json(current),
    [`GET /api/rule-set/candidates/${JOB}.r0`]: () => json(detail),
    "POST /api/rule-set/preview": previewOk([{ type: "relation_added", id: null, clientRef: "candidate", kind: "precedes", interfaceId: "IF-A", from: "P1", to: "P2" }]),
    "PUT /api/rule-set": () => {
      current = state(31, { relationRules: [{ ...draft, id: "hard:rel-0000000c", severity: "warning", scope: { interfaceId: "IF-A", adapterType: "HTTP" }, createdAtRevision: 31, updatedAtRevision: 31 }] });
      return json({ revision: 31, contentHash: "d".repeat(64), appliedAt: "x", changes: [] });
    },
  };
  const app = await mount(paths.detectionRuleCandidate(`${JOB}.r0`));
  await wait(() => app.shown().includes("승인하면 룰 세트 새 버전으로 저장되고 되돌리기할 수 있습니다"), "approve enabled");
  await app.click("승인");
  const ask = app.renderer.root.findAll((n) => typeof n.props?.onNext === "function" && n.props.kind === "relation")[0];
  await act(async () => ask.props.onNext({ name: "", severity: "warning" }));
  await wait(() => app.renderer.root.findAllByType(RuleSaveDialog).length === 1, "approve confirm");
  const sent = calls("POST", "/api/rule-set/preview").at(-1).body;
  assert.deepEqual(sent.relationRules, [{ ...draft, id: null, clientRef: "candidate", severity: "warning", enabled: true }]);
  assert.deepEqual(pendingOf(app).changes.map(ruleDraft.changeLine), ["관계 규칙 추가 · 선행 관계 P1 → P2"]);
  await act(async () => pendingOf(app).run(false));
  await wait(() => byData(app, "data-approved").length === 1, "approved after save (same condition exists)");
  assert.equal(approvalLib.approvedRelation(current, { ...draft, scope: { adapterType: "HTTP", interfaceId: "OTHER" } }), true, "display interfaceId is outside the condition");
  assert.equal(approvalLib.approvedRelation(current, { ...draft, scope: null }), false, "adapter scope is part of the condition");
  await app.cleanup();
}

// 9) 경로 추가 본문: 한 줄에 채널 하나, 없음 값·중복·단계 상한은 먼저 막는다.
{
  const { AddPathBody } = await import("../src/features/detection/rules/protocols/ProtocolDetailPage.tsx");
  const added = [];
  let body;
  await act(async () => { body = create(React.createElement(AddPathBody, { existing: [["CH_GW", "CH_PAY"]], onAdd: (channels) => added.push(channels), onCancel() {} })); });
  const area = () => body.root.findAll((n) => n.type === "textarea")[0];
  const add = () => body.root.findAll((n) => n.type === "button" && text(n.children) === "추가")[0];
  const problem = () => body.root.findAll((n) => n.props?.role === "alert").map((n) => text(n.children)).join("");
  assert.equal(add().props.disabled, true, "empty input");
  const absentMessage = "빈 값·\\N인 채널은 저장할 수 없습니다.";
  for (const [value, message] of [["CH_GW\nCH_PAY", "이미 있는 허용 경로입니다."], ["CH_GW\n \\N ", absentMessage], ["CH_GW\n  ", absentMessage],
    [Array.from({ length: 65 }, (_, index) => `C${index}`).join("\n"), "경로 하나는 64단계까지입니다."]]) {
    await act(async () => area().props.onChange({ target: { value } }));
    assert.equal(problem(), message, JSON.stringify(value).slice(0, 30));
    assert.equal(add().props.disabled, true);
  }
  await act(async () => area().props.onChange({ target: { value: "CH_GW\r\n CH_X\nCH_GW" } }));
  assert.equal(problem(), "");
  await act(async () => add().props.onClick());
  assert.deepEqual(added, [["CH_GW", " CH_X", "CH_GW"]], "raw values, repeated channels are not merged");
  await act(async () => body.unmount());
}

// 9-1) 단계 추가 본문: 네 값 그대로(CR만 뗌), 시작 단계는 선택(앞 단계에 "NONE" 금지), 없음 값·같은 단계 먼저 막음. 조합 추가 본문: 같은 집합 조합 막음.
{
  const { AddStageBody, AddCompositionBody, STAGE_START_HINT, STAGE_VALUE_ABSENT, STAGE_DUPLICATE, COMPOSITION_DUPLICATE } = await import("../src/features/detection/rules/protocols/ProtocolDetailPage.tsx");
  const added = [];
  let body;
  await act(async () => { body = create(React.createElement(AddStageBody, { existing: cardStages, onAdd: (stage) => added.push(stage), onCancel() {} })); });
  const input = (id) => body.root.findAll((n) => n.type === "input" && n.props.id === `protocol-stage-${id}`)[0];
  const type = async (id, value) => act(async () => input(id).props.onChange({ target: { value } }));
  const add = () => body.root.findAll((n) => n.type === "button" && text(n.children) === "추가")[0];
  const problem = () => body.root.findAll((n) => n.props?.role === "alert" && typeof n.type === "string").map((n) => text(n.children)).join("");
  assert.equal(add().props.disabled, true, "empty input");
  await type("processId", C(3));
  await type("dependsOn", " NONE\t");
  await type("adapterType", "HTTP");
  await type("channelId", "CH C\r");
  assert.equal(problem(), STAGE_START_HINT, "start stage is a choice, not NONE");
  await type("dependsOn", " \\N ");
  assert.equal(problem(), STAGE_VALUE_ABSENT);
  await type("dependsOn", C(2));
  await type("processId", C(1));
  assert.equal(problem(), STAGE_DUPLICATE);
  await type("processId", C(3));
  assert.equal(problem(), "");
  await act(async () => add().props.onClick());
  assert.deepEqual(added, [{ processId: C(3), dependsOn: C(2), adapterType: "HTTP", channelId: "CH C" }], "CR removed, spaces kept");
  await type("dependsOn", "none");
  assert.equal(problem(), "", "only exact NONE is the start marker");
  const start = body.root.findAll((n) => n.props?.id === "protocol-stage-start" && typeof n.props.onCheckedChange === "function")[0];
  await act(async () => start.props.onCheckedChange(true));
  assert.equal(input("dependsOn"), undefined, "no previous-stage input for a start stage");
  await act(async () => add().props.onClick());
  assert.deepEqual(added[1], { processId: C(3), dependsOn: null, adapterType: "HTTP", channelId: "CH C" }, "start stage = null");
  await act(async () => body.unmount());

  const compositions = [];
  await act(async () => { body = create(React.createElement(AddCompositionBody, { stages: cardStages, existing: [[C(1), C(2)]], onAdd: (ids) => compositions.push(ids), onCancel() {} })); });
  const check = (id) => body.root.findAll((n) => n.props?.["aria-label"] === `${id} 선택` && typeof n.props.onCheckedChange === "function")[0];
  await act(async () => check(C(2)).props.onCheckedChange(true));
  await act(async () => check(C(1)).props.onCheckedChange(true));
  assert.equal(problem(), COMPOSITION_DUPLICATE, "same set in another order");
  assert.equal(add().props.disabled, true);
  await act(async () => check(C(2)).props.onCheckedChange(false));
  await act(async () => add().props.onClick());
  assert.deepEqual(compositions, [[C(1)]]);
  await act(async () => body.unmount());
}

// 9-2) 구성 키·조합 정렬 키·상태 계산(protocol-rules.md 13·20절, rule-set.md v5.4) — 코드 포인트 순, 이스케이프, v2 판별, 알림 본문, 확정 저장 본문
{
  const review = reviewLib;
  const key = labels.compositionKeyOf([{ processId: "B", dependsOn: "A", adapterType: "X|Y", channelId: "50%" }, { processId: "A", dependsOn: null, adapterType: "R", channelId: "C:1" }]);
  assert.equal(key, "A::R:C%3A1|B:A:X%7CY:50%25", "escape %, :, | then sort by code point");
  assert.deepEqual(labels.parseCompositionKey(key), [{ processId: "A", dependsOn: null, adapterType: "R", channelId: "C:1" }, { processId: "B", dependsOn: "A", adapterType: "X|Y", channelId: "50%" }]);
  assert.equal(labels.parseCompositionKey("a:b"), null);
  assert.equal(labels.compositionKeyOf([]), null);
  // 코드 포인트 순(UTF-16 단위 비교와 다른 경우: U+FF61 < U+1F600)
  assert.ok(labels.compareCodePoints("｡", "\u{1F600}") < 0 && "｡" > "\u{1F600}", "code point order, not UTF-16");
  assert.equal(labels.compositionSortKey(["b:1", "a%"]), "a%25:b%3A1");
  const reviewed = (stages, extra = {}) => ({ interfaceId: "IF_SYN_CARD", compositionKey: labels.compositionKeyOf(stages), processCount: stages.length, stages: stages.map((stage) => ({ ...stage, status: "known" })), ...extra });
  const withCard = stateV5(30, { protocolRules: [stageEntry("IF_SYN_CARD", cardStages, [[C(2), C(1)]], [CARD_KEY])] });
  assert.equal(review.reviewResolution(withCard, reviewed(cardStages)), "added", "all stages same definition + composition registered (order-free)");
  assert.equal(review.reviewResolution(withCard, reviewed(cardStages, { compositionKey: CARD_KEY })), "confirmed", "confirmed first");
  assert.equal(review.reviewResolution(withCard, reviewed([cardStages[0]])), null, "composition not registered");
  assert.equal(review.reviewResolution(withCard, reviewed([cardStages[0]], { processCount: 2 })), "added", "rows-missing composition: composition condition skipped");
  assert.equal(review.reviewResolution(withCard, reviewed([cardStages[0], { ...cardStages[1], adapterType: "OTHER" }])), null, "definition differs");
  assert.equal(review.reviewResolution(withCard, { interfaceId: "IF_SYN_CARD", compositionKey: null, processCount: null, stages: [] }), "added", "stages [] → item with stages");
  assert.equal(review.reviewResolution(stateV5(30, { protocolRules: [entry("IF_SYN_CARD", [["X"]])] }), reviewed(cardStages)), null, "old-format item → null");
  // v2 판별: 단계 형식이 하나라도 틀리면 전체를 버림, level이 kind와 맞아야 함
  const base = { version: 2, kind: "stage_changed", level: "review", interfaceId: "IF_SYN_CARD", protocolRuleId: null, ruleSetRevision: 3, compositionKey: CARD_KEY,
    stages: [{ ...cardStages[0], status: "known" }, { ...cardStages[1], status: "changed", registered: { dependsOn: C(1), adapterType: "DB.READER", channelId: "CH:B" } }],
    auxiliary: ["IF_SYN_CARD_STUB"], processCount: 2, stagesReason: null };
  assert.ok(review.readProtocolReviewV2(base));
  assert.equal(review.readProtocolReviewV2({ ...base, level: "info" }), null);
  assert.equal(review.readProtocolReviewV2({ ...base, version: 1 }), null);
  assert.equal(review.readProtocolReviewV2({ ...base, stages: [base.stages[0], { ...base.stages[1], registered: undefined }] }), null, "changed needs registered");
  assert.equal(review.readProtocolReviewV2({ ...base, compositionKey: "" }), null);
  assert.equal(review.reviewSubject(review.readProtocolReviewV2(base), 3), "인터페이스 IF_SYN_CARD · 바뀐 단계 1 · 새 단계 0 · 판정 3건");
  assert.equal(review.reviewSubject({ interfaceId: "IF_N", stages: [], stagesReason: "stages_incomplete" }, 1), "인터페이스 IF_N · 구성을 만들 수 없음 · 단계 행 빠짐 · 판정 1건");
  assert.equal(review.reviewSubject({ interfaceId: "IF_N", stages: [], stagesReason: null }, 1), "인터페이스 IF_N · 비교할 단계가 없음(모두 보조 단계) · 판정 1건");
  assert.equal(review.rowsMissing({ stages: [1, 2], processCount: 3 }), true);
  assert.equal(review.rowsMissing({ stages: [1, 2], processCount: 2 }), false);
  assert.equal(review.rowsMissing({ stages: [1, 2], processCount: null }), false);
  const message = review.confirmAnomalyMessage("IF_SYN_CARD", true, true);
  assert.equal(message, "IF_SYN_CARD의 이 구성을 이상으로 확정합니다. 저장한 뒤 시작하는 판정부터 같은 구성을 이상으로 판정합니다. 이미 정상으로 기록된 같은 구성의 판정은 다시 판정하지 않습니다."
    + " 이 인터페이스에 이상으로 확정한 구성만 있는 항목을 만듭니다."
    + " 이 구성은 단계 행이 빠진 거래에서 나왔습니다. 확정하면 그 뒤 같은 모양으로 단계 행이 빠진 거래도 이상으로 판정합니다.", "4.1 sentences, no re-decision");
  // [이상으로 확정] 저장 본문: 항목에 키 추가 / 없으면 확정 전용 새 항목 / 이전 형식이면 null
  const { confirmAnomalyRequest } = await import("../src/features/detection/rules/protocols/ConfirmAnomalyDialog.tsx");
  const target = { interfaceId: "IF_SYN_CARD", compositionKey: "K1", decisionId: "d-1", rowsMissing: false };
  assert.deepEqual(confirmAnomalyRequest(withCard, target, false).protocolRules[0].confirmedAnomalies, [CARD_KEY, "K1"]);
  assert.deepEqual(confirmAnomalyRequest(stateV5(30), target, false).protocolRules, [{ id: null, clientRef: "protocol-confirm", interfaceId: "IF_SYN_CARD", stages: [], compositions: [],
    confirmedAnomalies: ["K1"], severity: "critical", enabled: true, source: { kind: "alert", decisionId: "d-1" } }]);
  assert.equal(confirmAnomalyRequest(stateV5(30, { protocolRules: [entry("IF_SYN_CARD", [["X"]])] }), target, false), null);
}

// 8) 일반 사용자는 탐지 설정에 들어올 수 없다
{
  requested.length = 0;
  const app = await mount(paths.detectionRuleProtocols, "user");
  await tick(30);
  assert.equal(calls("GET", "/api/rule-set/protocol-drafts").length, 0, "no admin request as a user");
  assert.ok(!app.shown().includes("정상 프로토콜 목록"), "admin screen is not shown");
  await app.cleanup();
}
// 10) 이전 형식(v1) 알림 [정상 프로토콜에 추가]: 이전 형식 항목이면 넘겨받은 경로를 초안에 더해 열고(출처 alert), 새 형식 항목·새 항목이면 미리 반영 없이 연다(5절 v5).
{
  const DECISION = "44444444-4444-4444-8444-444444444444";
  routes = {
    "GET /api/rule-set": () => json(stateV5(40, { hardRules: hardRules(true), protocolRules: [entry("IF_SYN_PAY", [["CH_GW", "CH_PAY"]]), stageEntry("IF_SYN_CARD", cardStages, [[C(1), C(2)]])] })),
    "GET /api/rule-set/protocol-drafts": () => json(draftsHead),
    "POST /api/rule-set/preview": previewOk([{ type: "protocol_updated", id: "hard:proto-0000000a", interfaceId: "IF_SYN_PAY", diff: { pathsAdded: [["CH_GW", "CH:X"]], pathsRemoved: [] } }]),
  };
  const app = await mount(paths.detectionRuleProtocol("IF_SYN_PAY"), "admin", { returnTo: paths.detectionRuleProtocols, alertPath: { channels: ["CH_GW", "CH:X"], decisionId: DECISION } });
  await wait(() => byData(app, "data-allowed-path").length === 2, "alert path added to the draft");
  assert.equal(byData(app, "data-alert-path").length, 1);
  await app.click("저장");
  await wait(() => saveDialogs(app) === 1, "confirm");
  assert.deepEqual(calls("POST", "/api/rule-set/preview").at(-1).body.protocolRules[0].paths,
    [{ channels: ["CH_GW", "CH_PAY"] }, { channels: ["CH_GW", "CH:X"], source: { kind: "alert", decisionId: DECISION } }]);
  await app.cleanup();
  // 이미 허용된 경로면 더하지 않는다.
  const again = await mount(paths.detectionRuleProtocol("IF_SYN_PAY"), "admin", { alertPath: { channels: ["CH_GW", "CH_PAY"], decisionId: DECISION } });
  await wait(() => byData(again, "data-allowed-path").length === 1, "already allowed");
  assert.equal(byData(again, "data-alert-path").length, 0);
  // 같은 상세가 열린 채로 알림에서 다시 열어도(같은 주소, 다른 경로) 초안을 새로 만든다.
  await act(async () => again.router.navigate(paths.detectionRuleProtocol("IF_SYN_PAY"), { state: { alertPath: { channels: ["CH_GW", "CH_NEW"], decisionId: DECISION } } }));
  await wait(() => byData(again, "data-allowed-path").length === 2 && byData(again, "data-alert-path").length === 1, "same-route navigation adds the new alert path");
  await again.cleanup();
  // 새 형식 항목·새 항목: 경로를 더하지 않고 새 형식 상세만 연다.
  for (const interfaceId of ["IF_SYN_CARD", "IF_SYN_NEW"]) {
    const stage = await mount(paths.detectionRuleProtocol(interfaceId), "admin", { alertPath: { channels: ["CH_GW", "CH:X"], decisionId: DECISION } });
    await wait(() => byData(stage, "data-protocol-format").length === 1 && text(byData(stage, "data-protocol-format")[0].children) === "새 형식", `${interfaceId} new format`);
    assert.equal(byData(stage, "data-allowed-path").length + byData(stage, "data-alert-path").length, 0, `${interfaceId}: no path pre-apply`);
    await stage.cleanup();
  }
}

// 10-1) v2 알림 [정상 프로토콜에 추가] 미리 반영(5.1절): 바뀐 정의 교체·새 단계 추가·조합 추가 + "알림에서 가져옴", 4.1절 문장.
//       행 빠짐(단계 수 < PROCESS_COUNT)이면 조합은 더하지 않고 안내(조합 0개면 추가 안내도), 이전 형식 항목이면 형식 변경, 항목이 없으면 새 항목(출처 alert)
{
  const DECISION = "55555555-4444-4444-8444-444444444444";
  const observed = [
    { ...cardStages[0], status: "known" },
    { processId: C(2), dependsOn: C(1), adapterType: "DB.WRITER", channelId: "CH:B", status: "changed", registered: { dependsOn: C(1), adapterType: "DB.UPDATER", channelId: "CH:B" } },
    { processId: C(3), dependsOn: C(2), adapterType: "HTTP", channelId: "CH_C", status: "new" },
  ];
  const alertStages = (stages, processCount) => ({ alertStages: { decisionId: DECISION, compositionKey: "k", stages, processCount } });
  let current = stateV5(41, { hardRules: hardRules(true), protocolRules: [stageEntry("IF_SYN_CARD", cardStages, [[C(1), C(2)]])] });
  routes = {
    "GET /api/rule-set": () => json(current),
    "GET /api/rule-set/protocol-drafts": () => json(draftsHead),
    "POST /api/rule-set/preview": previewOk([]),
  };
  const app = await mount(paths.detectionRuleProtocol("IF_SYN_CARD"), "admin", alertStages(observed, 3));
  await wait(() => byData(app, "data-stage").length === 3, "alert stages applied");
  assert.equal(text(byData(app, "data-alert-stages")[0].children), labels.ALERT_APPLIED);
  assert.deepEqual(rowsOf(app, "data-stage").map((row) => [row[0], row[2], row[4]]), [[C(1), "DB.READER", ""], [C(2), "DB.WRITER", `정의 바뀜${labels.FROM_ALERT}`], [C(3), "HTTP", `추가${labels.FROM_ALERT}`]]);
  assert.equal(byData(app, "data-composition").length, 2, "observed composition added");
  await app.click("저장");
  await wait(() => saveDialogs(app) === 1, "confirm");
  const sent = calls("POST", "/api/rule-set/preview").at(-1).body.protocolRules[0];
  assert.deepEqual([sent.stages.map((stage) => stage.adapterType), sent.compositions, "source" in sent], [["DB.READER", "DB.WRITER", "HTTP"], [[C(1), C(2)], [C(1), C(2), C(3)]], false]);
  await app.cleanup();
  // 행 빠짐: 단계 정의 교체·추가만, 조합은 더하지 않음
  const missing = await mount(paths.detectionRuleProtocol("IF_SYN_CARD"), "admin", alertStages(observed.slice(0, 2), 3));
  await wait(() => byData(missing, "data-alert-stages").length === 1, "rows-missing notice");
  assert.equal(text(byData(missing, "data-alert-stages")[0].children), reviewLib.ROWS_MISSING_APPLIED);
  assert.equal(byData(missing, "data-composition").length, 1, "no composition from a rows-missing alert");
  assert.equal(rowsOf(missing, "data-stage")[1][2], "DB.WRITER", "definition still replaced");
  await missing.cleanup();
  // 행 빠짐 + 새 항목: 조합 0개 → 조합을 추가해야 저장할 수 있다는 안내도
  const missingNew = await mount(paths.detectionRuleProtocol("IF_SYN_NEW"), "admin",
    alertStages([{ processId: "IF_SYN_NEW_PR001", dependsOn: null, adapterType: "HTTP", channelId: "CH_A", status: "new" }], 2));
  await wait(() => byData(missingNew, "data-alert-stages").length === 1, "rows-missing new item");
  assert.equal(text(byData(missingNew, "data-alert-stages")[0].children), `${reviewLib.ROWS_MISSING_APPLIED} ${reviewLib.COMPOSITIONS_NEEDED}`);
  assert.ok(missingNew.shown().includes("확인 필요 · 조합을 1개 이상 등록해 주세요"));
  await missingNew.cleanup();
  // 이전 형식 항목: 형식 변경 편집 상태(경로 없어짐 표시)
  current = stateV5(42, { hardRules: hardRules(true), protocolRules: [entry("IF_SYN_PAY", [["CH_GW", "CH_PAY"]])] });
  const old = await mount(paths.detectionRuleProtocol("IF_SYN_PAY"), "admin", alertStages(observed.slice(2).map((stage) => ({ ...stage, dependsOn: null })), 1));
  await wait(() => byData(old, "data-format-change").length === 1, "format change from alert");
  assert.deepEqual([byData(old, "data-stage").length, byData(old, "data-composition").length, byData(old, "data-removed-path").length], [1, 1, 1]);
  await old.cleanup();
  // 항목 없음: 새 형식 새 항목, 출처 = 알림
  const fresh = await mount(paths.detectionRuleProtocol("IF_SYN_NEW"), "admin", alertStages([{ processId: "IF_SYN_NEW_PR001", dependsOn: null, adapterType: "HTTP", channelId: "CH_A", status: "new" }], 1));
  await wait(() => byData(fresh, "data-stage").length === 1, "new item from alert");
  await fresh.click("저장");
  await wait(() => saveDialogs(fresh) === 1, "confirm");
  const created = calls("POST", "/api/rule-set/preview").at(-1).body.protocolRules.find((rule) => rule.interfaceId === "IF_SYN_NEW");
  assert.deepEqual([created.id, created.source, created.compositions], [null, { kind: "alert", decisionId: DECISION }, [["IF_SYN_NEW_PR001"]]]);
  await fresh.cleanup();
  // stages [] 알림은 미리 반영 없이 상세만
  const none = await mount(paths.detectionRuleProtocol("IF_SYN_NEW"), "admin", alertStages([], null));
  await wait(() => none.shown().includes("새 항목"), "detail only");
  assert.equal(byData(none, "data-stage").length + byData(none, "data-alert-stages").length, 0);
  await none.cleanup();
}

console.log("protocol settings page tests passed");
