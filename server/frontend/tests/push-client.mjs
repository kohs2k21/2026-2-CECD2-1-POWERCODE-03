// 푸시 알림 켜기·끄기(contracts/push-alerts.md "화면" 절, 가짜 브라우저·가짜 fetch만 — 실제 푸시 서비스 없음):
// 지원 판단(https·iOS 설치·미지원), 켜기 순서(권한 → 서비스 워커 → 공개 키 → 구독 → 서버 저장)와 실패 되돌리기, 서버 키 바뀜, 끄기,
// 앱을 열 때 맞추기(켜지 않은 기기는 건드리지 않음), 로그아웃(그 계정 토큰·실패해도 끔), 시험 알림, 서비스 워커(public/sw.js) 표시·누름.
import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import vm from "node:vm";

const storage = new Map([["token", "token-current"]]);
const calls = [];
const log = [];
let fetchPlan = () => null;
const b64url = (bytes) => Buffer.from(bytes).toString("base64url");
const KEY_A = b64url(new Uint8Array(65).fill(7)), KEY_B = b64url(new Uint8Array(65).fill(9));
let serverKey = KEY_A;

/** 가짜 브라우저: 구독 1개를 가질 수 있는 PushManager와 권한. */
function browser({ permission = "default", answer = "granted", secure = true, push = true, userAgent = "Mozilla/5.0 (Linux; Android 14)", standalone = false } = {}) {
  const state = { permission, subscription: null, registered: null, unsubscribed: 0, updated: 0 };
  const makeSubscription = (key) => ({
    endpoint: `https://fcm.googleapis.com/fcm/send/${Math.random().toString(16).slice(2)}`,
    options: { applicationServerKey: key.buffer.slice(key.byteOffset, key.byteOffset + key.byteLength) },
    toJSON() { return { endpoint: this.endpoint, keys: { p256dh: "p256dh-value", auth: "auth-value" } }; },
    async unsubscribe() { log.push("unsubscribe"); state.unsubscribed += 1; state.subscription = null; return true; },
  });
  const registration = {
    pushManager: {
      async getSubscription() { return state.subscription; },
      async subscribe(options) { log.push("subscribe"); assert.equal(options.userVisibleOnly, true); return (state.subscription = makeSubscription(options.applicationServerKey)); },
    },
    async update() { state.updated += 1; },
  };
  const navigator = { userAgent, platform: "Linux", maxTouchPoints: 0, standalone };
  if (push) {
    navigator.serviceWorker = {
      async register(url, options) { log.push("register"); state.registered = { url, scope: options.scope }; return registration; },
      get ready() { return Promise.resolve(registration); },
      async getRegistration(scope) { assert.equal(scope, "/"); return state.registered || state.subscription ? registration : undefined; },
    };
  }
  globalThis.window = {
    location: { origin: "https://aihub.example.test" },
    localStorage: { getItem: (key) => storage.get(key) ?? null, setItem: (key, value) => storage.set(key, value), removeItem: (key) => storage.delete(key) },
    isSecureContext: secure,
    navigator,
    matchMedia: () => ({ matches: standalone }),
    addEventListener() {},
    removeEventListener() {},
    ...(push ? { PushManager: class {}, Notification: { get permission() { return state.permission; }, async requestPermission() { log.push("permission"); return (state.permission = answer); } } } : {}),
  };
  return { state, registration, makeSubscription };
}

globalThis.fetch = async (url, init = {}) => {
  const call = { url: String(url), method: init.method ?? "GET", body: init.body ? JSON.parse(init.body) : undefined, authorization: new Headers(init.headers).get("authorization") };
  calls.push(call);
  log.push(`${call.method} ${call.url}`);
  const planned = fetchPlan(call);
  if (planned) return planned;
  const json = (body, status = 200) => new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });
  if (call.url === "/api/push/public-key") return json({ publicKey: serverKey });
  if (call.url === "/api/push/subscription") return json(call.method === "PUT" ? { id: "sub-1" } : { removed: 1 });
  if (call.url === "/api/push/test") return json({ status: "sent", errorCode: null, httpStatus: 201 });
  return json({ code: "not_found" }, 404);
};
const reset = () => { calls.length = 0; log.length = 0; fetchPlan = () => null; serverKey = KEY_A; };

browser();
const push = await import("../src/services/push/pushClient.ts");
const { pushBlockedText, pushErrorCode, pushText } = await import("../src/features/settings/push/pushLabels.ts");

// 1) 지원 판단.
assert.equal(push.pushSupport(), "supported");
browser({ secure: false });
assert.equal(push.pushSupport(), "insecure");
browser({ push: false, userAgent: "Mozilla/5.0 (iPhone; CPU iPhone OS 17_4 like Mac OS X)" });
assert.equal(push.pushSupport(), "ios_needs_install");
browser({ push: false, userAgent: "Mozilla/5.0 (iPhone; CPU iPhone OS 15_0 like Mac OS X)", standalone: true });
assert.equal(push.pushSupport(), "unsupported", "an installed iOS app without push is just unsupported");
browser({ push: false });
assert.equal(push.pushSupport(), "unsupported");
assert.deepEqual(await push.readPushStatus(), { support: "unsupported", permission: "default", subscribed: false });
delete globalThis.window;
assert.equal(push.pushSupport(), "unsupported", "outside a browser");
assert.deepEqual([pushBlockedText({ support: "insecure", permission: "default", subscribed: false }), pushBlockedText({ support: "ios_needs_install", permission: "default", subscribed: false }),
  pushBlockedText({ support: "supported", permission: "denied", subscribed: false }), pushBlockedText({ support: "supported", permission: "default", subscribed: false })],
[pushText.insecure, pushText.iosNeedsInstall, pushText.denied, null]);

// 2) 켜기: 권한을 가장 먼저 묻고, 서비스 워커는 앱 경로 범위로, 서버 키로 구독해 서버에 저장한다.
reset();
let b = browser();
assert.deepEqual(await push.readPushStatus(), { support: "supported", permission: "default", subscribed: false });
assert.deepEqual(await push.enablePush(), { support: "supported", permission: "granted", subscribed: true });
assert.deepEqual(log, ["permission", "register", "GET /api/push/public-key", "subscribe", "PUT /api/push/subscription"]);
assert.deepEqual(b.state.registered, { url: "/sw.js", scope: "/" });
assert.deepEqual(calls.at(-1).body, { endpoint: b.state.subscription.endpoint, keys: { p256dh: "p256dh-value", auth: "auth-value" } });
assert.equal(calls.at(-1).authorization, "Bearer token-current");
assert.deepEqual([...new Uint8Array(b.state.subscription.options.applicationServerKey)], [...new Uint8Array(65).fill(7)], "subscribed with the server key");

// 3) 권한 거절·닫기는 구독하지 않는다.
for (const [answer, code] of [["denied", "push_permission_denied"], ["default", "push_permission_dismissed"]]) {
  reset();
  b = browser({ answer });
  await assert.rejects(push.enablePush(), (error) => error instanceof push.PushClientError && error.code === code);
  assert.deepEqual(log, ["permission"]);
  assert.equal(b.state.subscription, null);
}

// 4) 서버 저장이 실패하면 브라우저 구독을 되돌린다(켜진 것처럼 보이지 않게).
reset();
b = browser();
fetchPlan = (call) => (call.method === "PUT" ? new Response(JSON.stringify({ code: "push_alert_storage_unavailable" }), { status: 503 }) : null);
await assert.rejects(push.enablePush(), (error) => pushErrorCode(error) === "push_alert_storage_unavailable");
assert.deepEqual([b.state.subscription, b.state.unsubscribed], [null, 1]);
assert.equal((await push.readPushStatus()).subscribed, false);
assert.deepEqual([pushErrorCode(new push.PushClientError("push_unsupported")), pushErrorCode(new TypeError("fetch failed")), pushErrorCode(new Error("x"))],
  ["push_unsupported", "network_error", "request_failed"]);

// 5) 앱을 열 때: 켜지 않은 기기는 건드리지 않는다. 켠 기기는 서버 기록을 다시 맞추고, 서버 키가 바뀌었으면 다시 구독한다.
reset();
b = browser({ permission: "default" });
await push.syncPush();
b = browser({ permission: "granted" });
await push.syncPush();
assert.deepEqual(log, [], "no permission prompt, no request for a device that never turned push on");
b = browser({ permission: "granted" });
b.state.subscription = b.makeSubscription(new Uint8Array(65).fill(7));
const kept = b.state.subscription;
await push.syncPush();
assert.deepEqual(log, ["GET /api/push/public-key", "PUT /api/push/subscription"]);
assert.deepEqual([b.state.subscription === kept, calls.at(-1).body.endpoint === kept.endpoint, b.state.updated], [true, true, 1]);
reset();
serverKey = KEY_B;
await push.syncPush();
assert.deepEqual(log, ["GET /api/push/public-key", "unsubscribe", "subscribe", "PUT /api/push/subscription"]);
assert.notEqual(calls.at(-1).body.endpoint, kept.endpoint);
assert.deepEqual([...new Uint8Array(b.state.subscription.options.applicationServerKey)], [...new Uint8Array(65).fill(9)]);

// 6) 시험 알림은 이 기기의 구독으로. 끄기는 서버 기록을 먼저 지우고 브라우저 구독을 끈다. 서버가 실패하면 그대로 켜진 상태다.
reset();
const endpoint = b.state.subscription.endpoint;
assert.deepEqual(await push.sendTestPush(), { status: "sent", errorCode: null, httpStatus: 201 });
assert.deepEqual([calls.at(-1).method, calls.at(-1).url, calls.at(-1).body], ["POST", "/api/push/test", { endpoint }]);
reset();
fetchPlan = () => new Response(JSON.stringify({ code: "push_alert_storage_unavailable" }), { status: 503 });
await assert.rejects(push.disablePush(), (error) => pushErrorCode(error) === "push_alert_storage_unavailable");
assert.equal((await push.readPushStatus()).subscribed, true);
reset();
assert.deepEqual(await push.disablePush(), { support: "supported", permission: "granted", subscribed: false });
assert.deepEqual(log, ["DELETE /api/push/subscription", "unsubscribe"]);
assert.deepEqual(calls[0].body, { endpoint });
await assert.rejects(push.sendTestPush(), (error) => error.code === "push_not_subscribed");

// 7) 로그아웃: 저장된 토큰이 이미 없어도 그 계정 토큰으로 지우고, 서버가 실패해도 브라우저 구독은 끈다.
reset();
b = browser({ permission: "granted" });
b.state.subscription = b.makeSubscription(new Uint8Array(65).fill(7));
storage.delete("token");
fetchPlan = () => new Response("{}", { status: 503 });
await push.releasePush("token-of-the-account-logging-out");
assert.deepEqual([calls[0].method, calls[0].authorization, b.state.subscription], ["DELETE", "Bearer token-of-the-account-logging-out", null]);
reset();
b = browser({ permission: "granted" });
await push.releasePush("token-x");
assert.deepEqual(log, [], "nothing to release on a device without a subscription");
storage.set("token", "token-current");

// 8) 서비스 워커: 푸시 → 알림 표시, 누르면 앱 범위 안의 그 화면으로(범위 밖 주소는 알림 화면으로).
const listeners = {};
const shown = [];
// 서비스 워커는 별도 실행 영역(vm)에서 돌므로 그쪽에서 만든 객체는 JSON으로 옮겨 비교한다.
const plain = (value) => JSON.parse(JSON.stringify(value));
const clients = { windows: [], opened: [], async matchAll() { return this.windows; }, async openWindow(url) { this.opened.push(url); }, async claim() {} };
const self = { addEventListener: (type, handler) => { listeners[type] = handler; }, skipWaiting() {}, clients,
  registration: { scope: "https://aihub.example.test/dongguk/", async showNotification(title, options) { shown.push(plain({ title, options })); } } };
vm.runInNewContext(await readFile(new URL("../public/sw.js", import.meta.url), "utf8"), { self, URL });
const fire = async (type, event) => { let pending; listeners[type]({ ...event, waitUntil: (promise) => { pending = promise; } }); await pending; };
await fire("push", { data: { json: () => ({ title: "ESB 알림", body: "위험 · 사건 · 응답코드 4905\n새 사건", tag: "esb-1", url: "analysis/incidents/abc" }) } });
assert.deepEqual(shown[0], { title: "ESB 알림", options: { body: "위험 · 사건 · 응답코드 4905\n새 사건", icon: "https://aihub.example.test/dongguk/icons/icon-192.png",
  badge: "https://aihub.example.test/dongguk/icons/icon-192.png", tag: "esb-1", renotify: true, data: { url: "analysis/incidents/abc" } } });
await fire("push", { data: { json: () => { throw new Error("not json"); } } });
assert.deepEqual([shown[1].title, shown[1].options.body, shown[1].options.data, "tag" in shown[1].options], ["ESB 알림", "새 알림이 있습니다", { url: "notifications" }, false]);
const click = (url) => fire("notificationclick", { notification: { close() {}, data: { url } } });
await click("analysis/incidents/abc");
assert.deepEqual(clients.opened, ["https://aihub.example.test/dongguk/analysis/incidents/abc"]);
const navigated = [];
clients.windows = [{ url: "https://other.example.test/x" }, { url: "https://aihub.example.test/dongguk/operations", async focus() { navigated.push("focus"); }, async navigate(url) { navigated.push(url); } }];
await click("analysis/incidents/abc");
assert.deepEqual([navigated, clients.opened.length], [["focus", "https://aihub.example.test/dongguk/analysis/incidents/abc"], 1], "an open app window is reused");
clients.windows = [];
for (const outside of ["https://evil.example.test/steal", "//evil.example.test/x", "/other-app/x", undefined]) await click(outside);
assert.deepEqual(clients.opened.slice(1), Array(4).fill("https://aihub.example.test/dongguk/notifications"), "addresses outside the app scope are not opened");

console.log("push client QA passed: support, enable order and rollback, key change, sync, disable, logout release, test push, service worker show/click");
