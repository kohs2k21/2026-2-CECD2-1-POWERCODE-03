// 로그인 화면 오류 문구(contracts/auth.md "로그인 시도 제한"): 잠금 응답은 남은 시간을 분으로 알리고, 그 밖의 오류는 그대로 둔다.
import assert from "node:assert/strict";
import { HttpError } from "../src/services/api/client.ts";
import { LOGIN_FAILED_MESSAGE, loginErrorMessage, loginRetryMinutes } from "../src/features/auth/loginError.ts";

const locked = (retryAfterSeconds) =>
  new HttpError("Too many failed login attempts. Try again later.", 429, "login_rate_limited", { code: "login_rate_limited", retryAfterSeconds });

assert.equal(loginErrorMessage(locked(60)), "로그인 시도가 너무 많습니다. 1분 뒤 다시 시도해 주세요.");
assert.equal(loginErrorMessage(locked(1)), "로그인 시도가 너무 많습니다. 1분 뒤 다시 시도해 주세요.", "남은 시간은 분으로 올림");
assert.equal(loginErrorMessage(locked(61)), "로그인 시도가 너무 많습니다. 2분 뒤 다시 시도해 주세요.");
assert.equal(loginErrorMessage(locked(900)), "로그인 시도가 너무 많습니다. 15분 뒤 다시 시도해 주세요.");
for (const bad of [undefined, null, "60", 0, -5, Number.NaN, Number.POSITIVE_INFINITY]) {
  assert.equal(loginRetryMinutes(locked(bad)), null, String(bad));
  assert.equal(loginErrorMessage(locked(bad)), "로그인 시도가 너무 많습니다. 잠시 후 다시 시도해 주세요.", String(bad));
}
assert.equal(loginErrorMessage(new HttpError("locked", 429, "login_rate_limited")), "로그인 시도가 너무 많습니다. 잠시 후 다시 시도해 주세요.", "본문 없는 잠금 응답");

// 잠금이 아닌 오류는 지금처럼 서버 문구를 보인다.
const wrong = new HttpError("Invalid email or password", 401);
assert.equal(loginRetryMinutes(wrong), null);
assert.equal(loginErrorMessage(wrong), "Invalid email or password");
assert.equal(loginErrorMessage(new HttpError("other", 429, "something_else", { retryAfterSeconds: 60 })), "other", "다른 429는 잠금으로 읽지 않음");
assert.equal(loginErrorMessage(new Error("로그인 응답 형식이 올바르지 않습니다.")), "로그인 응답 형식이 올바르지 않습니다.");
assert.equal(loginErrorMessage("boom"), LOGIN_FAILED_MESSAGE);
assert.equal(loginErrorMessage(new Error("")), LOGIN_FAILED_MESSAGE);

// 로그인 화면: 서버의 잠금 응답이 화면 문구로 이어지고, 요청은 로그인 주소로 토큰 없이 나간다.
const { register } = await import("node:module");
const React = (await import("react")).default;
const { act, create } = await import("react-test-renderer");
register("./svg-loader.mjs", import.meta.url);
globalThis.React = React;
globalThis.IS_REACT_ACT_ENVIRONMENT = true;
globalThis.window = { location: { origin: "http://localhost" }, localStorage: { getItem: () => null, setItem() {}, removeItem() {} } };
const { AuthPage } = await import("../src/features/auth/AuthPage.tsx");
const calls = [];
let reply;
globalThis.fetch = async (url, options) => {
  calls.push({ url: String(url), options });
  return new Response(JSON.stringify(reply.body), { status: reply.status, headers: { "content-type": "application/json" } });
};
const sessions = [];
let page;
await act(async () => { page = create(React.createElement(AuthPage, { onLoginSuccess: (session) => sessions.push(session) })); });
const type = (id, value) => act(async () => page.root.findByProps({ id }).props.onChange({ target: { value } }));
const submit = () => act(async () => page.root.findByType("form").props.onSubmit({ preventDefault() {} }));
const alertText = () => page.root.findAllByProps({ role: "alert" }).map((node) => node.children.join("")).join("|");
await type("login-email", " ops@example.test ");
await type("login-password", "local-test-password");

reply = { status: 429, body: { code: "login_rate_limited", message: "Too many failed login attempts. Try again later.", retryAfterSeconds: 240 } };
await submit();
assert.equal(alertText(), "로그인 시도가 너무 많습니다. 4분 뒤 다시 시도해 주세요.");
assert.equal(calls[0].url, "/api/auth/login");
assert.deepEqual(JSON.parse(calls[0].options.body), { email: "ops@example.test", password: "local-test-password" });
assert.equal(new Headers(calls[0].options.headers).get("authorization"), null);
assert.equal(page.root.findByProps({ type: "submit" }).props.disabled, false, "the form can be sent again after a lock answer");

reply = { status: 401, body: { message: "Invalid email or password" } };
await submit();
assert.equal(alertText(), "Invalid email or password", "the lock message is replaced by the next answer");

const user = { id: "2", email: "ops@example.test", userType: "user", createdAt: "2026-10-08T00:00:00Z" };
reply = { status: 200, body: { message: "Login successful", token: "local-test-token", user } };
await submit();
assert.equal(alertText(), "");
assert.deepEqual(sessions, [{ token: "local-test-token", user }]);
await act(async () => page.unmount());

console.log("login error messages passed");
