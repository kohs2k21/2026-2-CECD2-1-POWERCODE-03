import assert from "node:assert/strict";
import { register } from "node:module";
import React from "react";
import { act, create } from "react-test-renderer";

// 설정 › 알림 설정 › 푸시 알림 카드(contracts/push-alerts.md "화면" 절, 가짜 브라우저·가짜 fetch만):
// 켤 수 없는 까닭이면 스위치 잠금 + 문구, 켜기 성공·실패(코드 표시·실제 상태로 복귀), 시험 알림 결과, 끄기, 알림 설정 화면에 카드가 있음.
register("./svg-loader.mjs", import.meta.url);
globalThis.React = React;
globalThis.IS_REACT_ACT_ENVIRONMENT = true;
await import("react-hot-toast");
const storage = new Map([["token", "token-current"]]);
let fetchPlan = () => null;
const requests = [];
const USER = { id: "u1", email: "user@example.test", userType: "user", createdAt: "2026-10-01T00:00:00Z" };

function browser({ permission = "default", answer = "granted", secure = true, push = true } = {}) {
  const state = { permission, subscription: null, registered: false };
  const registration = {
    pushManager: {
      async getSubscription() { return state.subscription; },
      async subscribe(options) {
        return (state.subscription = { endpoint: "https://fcm.googleapis.com/fcm/send/device-1", options, toJSON: () => ({ keys: { p256dh: "p", auth: "a" } }),
          async unsubscribe() { state.subscription = null; return true; } });
      },
    },
    async update() {},
  };
  globalThis.window = {
    location: { origin: "https://aihub.example.test" },
    localStorage: { getItem: (key) => storage.get(key) ?? null, setItem: (key, value) => storage.set(key, value), removeItem: (key) => storage.delete(key) },
    isSecureContext: secure,
    navigator: { userAgent: "Mozilla/5.0 (Linux; Android 14)", platform: "Linux", maxTouchPoints: 0,
      ...(push ? { serviceWorker: { async register() { state.registered = true; return registration; }, ready: Promise.resolve(registration),
        async getRegistration() { return state.registered ? registration : undefined; } } } : {}) },
    matchMedia: () => ({ matches: false, addEventListener() {}, removeEventListener() {} }),
    addEventListener() {},
    removeEventListener() {},
    setTimeout,
    clearTimeout,
    ...(push ? { PushManager: class {}, Notification: { get permission() { return state.permission; }, async requestPermission() { return (state.permission = answer); } } } : {}),
  };
  return state;
}
globalThis.HTMLFormElement = class {};
globalThis.document = { addEventListener() {}, removeEventListener() {} };
globalThis.ResizeObserver = class { observe() {} unobserve() {} disconnect() {} };
globalThis.fetch = async (url, init = {}) => {
  const call = { url: String(url), method: init.method ?? "GET" };
  requests.push(`${call.method} ${call.url}`);
  const json = (body, status = 200) => new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });
  const planned = fetchPlan(call, json);
  if (planned) return planned;
  if (call.url === "/api/push/public-key") return json({ publicKey: Buffer.from(new Uint8Array(65).fill(7)).toString("base64url") });
  if (call.url === "/api/push/subscription") return json(call.method === "PUT" ? { id: "sub-1" } : { removed: 1 });
  if (call.url === "/api/push/test") return json({ status: "sent", errorCode: null, httpStatus: 201 });
  if (call.url === "/api/auth/me") return json({ user: USER });
  if (call.url === "/api/me/settings") return json({ notifications: { decisionBasis: "interim", minRiskLevel: "info", includeUnrated: true, windowDays: 7, includeJobs: true, includeTrend: true },
    layout: null, updatedAt: null });
  return json({ code: "not_found" }, 404);
};

browser();
const { QueryClient, QueryClientProvider } = await import("@tanstack/react-query");
const { PushAlertsCard } = await import("../src/features/settings/push/PushAlertsCard.tsx");
const { pushText } = await import("../src/features/settings/push/pushLabels.ts");
const { NotificationSettings } = await import("../src/features/settings/sections/NotificationSettings.tsx");
const { AuthSessionProvider, useAuthSession } = await import("../src/services/auth/AuthSessionProvider.tsx");

const settle = async () => { for (let i = 0; i < 12; i += 1) await act(async () => { await new Promise((resolve) => setTimeout(resolve, 0)); }); };
const text = (node) => (typeof node === "string" ? node : Array.isArray(node) ? node.map(text).join("") : node?.children ? node.children.map(text).join("") : "");
const mount = async () => {
  let view;
  await act(async () => { view = create(React.createElement(PushAlertsCard)); });
  await settle();
  const all = () => text(view.toJSON());
  const toggle = () => view.root.findByProps({ id: "push-alerts-switch" });
  const status = () => text(view.root.findByProps({ role: "status" }));
  const testButton = () => view.root.findAll((node) => node.type === "button" && text(node) === pushText.testButton);
  return { view, all, toggle, status, testButton };
};
const flip = async (card, on) => { await act(async () => { card.toggle().props.onCheckedChange(on); }); await settle(); };

// 1) 켤 수 없는 까닭: 스위치 잠금 + 문구, 요청 없음.
for (const [options, message] of [[{ secure: false }, pushText.insecure], [{ push: false }, pushText.unsupported], [{ permission: "denied" }, pushText.denied]]) {
  requests.length = 0;
  browser(options);
  const card = await mount();
  assert.deepEqual([card.toggle().props.disabled, card.toggle().props.checked, card.all().includes(message), card.testButton().length], [true, false, true, 0], message);
  assert.deepEqual(requests, []);
  await act(async () => card.view.unmount());
}

// 2) 켜기 → 시험 알림 → 끄기.
requests.length = 0;
let state = browser();
let card = await mount();
assert.deepEqual([card.toggle().props.disabled, card.toggle().props.checked, card.all().includes(pushText.description)], [false, false, true]);
await flip(card, true);
assert.deepEqual([card.toggle().props.checked, card.status(), card.testButton().length], [true, pushText.enabled, 1]);
assert.deepEqual(requests, ["GET /api/push/public-key", "PUT /api/push/subscription"]);
await act(async () => { card.testButton()[0].props.onClick(); });
await settle();
assert.equal(card.status(), pushText.testSent);
fetchPlan = (call, json) => (call.url === "/api/push/test" ? json({ status: "failed", errorCode: "push_vapid_rejected", httpStatus: 403 }) : null);
await act(async () => { card.testButton()[0].props.onClick(); });
await settle();
assert.equal(card.status(), `${pushText.testFailed} · push_vapid_rejected`, "a failed test is shown as failed");
fetchPlan = (call, json) => (call.url === "/api/push/test" ? json({ code: "push_test_rate_limited" }, 429) : null);
await act(async () => { card.testButton()[0].props.onClick(); });
await settle();
assert.equal(card.status(), `${pushText.testFailed} · push_test_rate_limited`);
fetchPlan = () => null;
await flip(card, false);
assert.deepEqual([card.toggle().props.checked, card.status(), card.testButton().length, state.subscription], [false, pushText.disabled, 0, null]);
await act(async () => card.view.unmount());

// 3) 켜기 실패: 코드와 함께 보이고 스위치는 실제 상태(꺼짐)로 돌아간다. 권한 거절도 같다(그 뒤로는 차단 문구).
state = browser();
card = await mount();
fetchPlan = (call, json) => (call.method === "PUT" ? json({ code: "push_endpoint_not_allowed" }, 400) : null);
await flip(card, true);
assert.deepEqual([card.toggle().props.checked, card.status(), state.subscription], [false, `${pushText.enableFailed} · push_endpoint_not_allowed`, null]);
await act(async () => card.view.unmount());
fetchPlan = () => null;
browser({ answer: "denied" });
card = await mount();
await flip(card, true);
assert.deepEqual([card.toggle().props.checked, card.toggle().props.disabled, card.status(), card.all().includes(pushText.denied)],
  [false, true, `${pushText.enableFailed} · push_permission_denied`, true]);
await act(async () => card.view.unmount());

// 4) 알림 설정 화면에 카드가 있다(일반 사용자도).
browser();
const client = new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: Infinity } } });
let page, session;
await act(async () => {
  const Screen = () => {
    session = useAuthSession();
    return session.user ? React.createElement(NotificationSettings, { currentUser: session.user }) : null;
  };
  page = create(React.createElement(QueryClientProvider, { client }, React.createElement(AuthSessionProvider, null, React.createElement(Screen))));
});
await act(async () => session.login({ token: "token-current", user: USER }));
await settle();
assert.ok(text(page.toJSON()).includes(pushText.cardTitle) && text(page.toJSON()).includes(pushText.switchLabel));
await act(async () => page.unmount());
client.clear();

console.log("push card QA passed: blocked states, enable/test/disable, failures keep the real state, card on the notification settings screen");
