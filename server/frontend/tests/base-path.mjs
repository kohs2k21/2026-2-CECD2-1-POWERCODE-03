// 앱 경로(/dongguk 등): 경로 다듬기, API 주소 앞에 붙이기, 웹 앱 정보(manifest)의 상대 주소가 앱 경로 아래로 풀리는지.
import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";

const { normalizeBasePath, withBasePath, appBasePath } = await import("../src/lib/basePath.ts");

assert.equal(normalizeBasePath(undefined), "");
assert.equal(normalizeBasePath("/"), "");
assert.equal(normalizeBasePath("/dongguk/"), "/dongguk");
assert.equal(normalizeBasePath("dongguk"), "/dongguk");
assert.equal(normalizeBasePath(" //a/b// "), "/a/b");
assert.equal(appBasePath, "", "outside Vite the app sits at the root");

assert.equal(withBasePath("/api/notifications", "/dongguk"), "/dongguk/api/notifications");
assert.equal(withBasePath("api/notifications", "/dongguk"), "/dongguk/api/notifications");
assert.equal(withBasePath("/api/notifications", ""), "/api/notifications");

// 같은 origin 요청은 경로만, 별도 API origin이 없으면 앱 경로(시험에서는 루트)를 붙인다.
globalThis.window = { location: { origin: "https://aihub.inzent.com" } };
const { buildApiUrl } = await import("../src/services/api/client.ts");
assert.equal(buildApiUrl("/api/pipeline/events", { include: "interims" }), "/api/pipeline/events?include=interims");

// manifest의 주소는 manifest 파일 위치 기준 상대 주소여야 어느 앱 경로에서든 그 아래로 풀린다.
const manifest = JSON.parse(await readFile(new URL("../public/manifest.webmanifest", import.meta.url), "utf8"));
for (const base of ["https://aihub.inzent.com/dongguk/", "http://server:8080/"]) {
  const at = (value) => new URL(value, new URL("manifest.webmanifest", base)).href;
  assert.equal(at(manifest.scope), base);
  assert.equal(at(manifest.start_url), `${base}notifications`);
  for (const icon of manifest.icons) assert.ok(at(icon.src).startsWith(`${base}icons/`), icon.src);
}

console.log("base path QA passed: normalize, API prefix, manifest scope/start/icons resolve under the app path");
