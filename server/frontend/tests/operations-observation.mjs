import assert from "node:assert/strict";
import { parseOperationsOverview, operationsFreshness, operationsFreshUntil, readOperationsOverview, operationsReadUnavailable, CLOCK_SKEW_TOLERANCE_MS } from "../src/features/operations/data/operations.ts";
import { HttpError } from "../src/services/api/client.ts";
const now = Date.parse("2026-10-09T10:00:00Z");
const data = parseOperationsOverview({ observedAt: "2026-10-09T09:59:50Z", maxAgeMs: 30000, stages: { collector: { state: "healthy", pendingCount: 0, oldestWaitMs: 12, rawBody: "must disappear" }, detector: { pendingCount: -1 } }, cpuPercent: 42, memoryPercent: 101, activeConfigurationVersion: "v3", secret: "must disappear" });
assert.equal(operationsFreshness(data, now), "fresh");
assert.equal(operationsFreshness(data, now + 30000), "stale");
assert.equal(operationsFreshness(data, now - 20000), "fresh", "an observation up to 5 minutes ahead of the screen clock is normal clock skew");
assert.equal(operationsFreshness(data, now - CLOCK_SKEW_TOLERANCE_MS - 10001), "unknown", "more than 5 minutes ahead cannot be judged");
assert.equal(operationsFreshness(undefined, now), "unknown");
assert.equal(data.stages.collector.pendingCount, 0);
assert.equal(data.stages.detector.pendingCount, undefined);
assert.equal(data.memoryPercent, undefined);
assert.equal(data.secret, undefined);
assert.equal(data.stages.collector.rawBody, undefined);
assert.throws(() => parseOperationsOverview({ observedAt: "invalid", maxAgeMs: 30 }));
assert.throws(() => parseOperationsOverview({ observedAt: "2026-10-09T10:00:00Z", maxAgeMs: 0 }));
for (const invalid of ["2026-10-09", "2026-10-09T10:00:00", "2026-02-30T10:00:00Z", "2026-10-09T25:00:00Z"]) assert.throws(() => parseOperationsOverview({ observedAt: invalid, maxAgeMs: 30000 }));
const invalidStage = parseOperationsOverview({ observedAt: "2026-10-09T19:00:00+09:00", maxAgeMs: 30000, stages: { collector: { state: ["healthy"], lastProcessedAt: "2026-10-09" }, detector: { state: {}, lastProcessedAt: "2026-10-09T10:00:00" } } });
assert.equal(invalidStage.stages.collector.state, undefined);
assert.equal(invalidStage.stages.collector.lastProcessedAt, undefined);
assert.equal(invalidStage.stages.detector.state, undefined);
assert.equal(invalidStage.stages.detector.lastProcessedAt, undefined);
assert.equal(operationsFreshness(invalidStage, now), "fresh");
assert.equal(operationsFreshness(invalidStage, now - 1), "fresh", "slightly ahead is fresh (clock skew)");
assert.equal(operationsFreshness(invalidStage, now + 30000), "fresh");
assert.equal(operationsFreshness(invalidStage, now + 30001), "stale");
// 받은 시각(receivedAt) 기준 신선도(12/01 운영 결함: 서버 시계가 화면보다 1초 빨라 "서버 연결됨"이 한 번도 보이지 않던 것).
{
  const received = Date.parse("2026-12-01T03:54:16Z");
  const at = (skewMs) => ({ ...parseOperationsOverview({ observedAt: new Date(received + skewMs).toISOString(), maxAgeMs: 60000 }), receivedAt: received });
  assert.equal(operationsFreshness(at(1000), received), "fresh", "server 1 second ahead → connected");
  assert.equal(operationsFreshness(at(120_000), received + 30_000), "fresh", "server 2 minutes ahead → connected");
  assert.equal(operationsFreshness(at(CLOCK_SKEW_TOLERANCE_MS + 1000), received), "unknown", "server more than 5 minutes ahead → cannot judge");
  assert.equal(operationsFreshness(at(-120_000), received), "fresh", "screen 2 minutes fast: just received, not stale");
  assert.equal(operationsFreshness(at(1000), received + 60_001), "stale", "maxAgeMs after receiving → stale");
  assert.equal(operationsFreshness(at(-120_000), received + 60_000), "fresh", "the age counts from receiving, not from observedAt");
  assert.equal(operationsFreshness(at(-10 * 60_000), received), "stale", "an observation already 10 minutes old when received is stale");
  assert.equal(operationsFreshUntil(at(-120_000)), received + 60_000, "redraw when the received data ages out");
}
let token = "local-test-a";
globalThis.window = { location: { origin: "http://127.0.0.1:5173" }, localStorage: { getItem: () => token } };
let requestSignal;
globalThis.fetch = async (url, options) => {
  assert.equal(url, "/api/operations/overview");
  requestSignal = options.signal;
  return new Response(JSON.stringify(data));
};
const controller = new AbortController();
{
  const before = Date.now();
  const read = await readOperationsOverview(controller.signal);
  assert.equal(read.cpuPercent, 42);
  assert(read.receivedAt >= before && read.receivedAt <= Date.now(), "the read stamps the screen time it received the answer");
}
assert.equal(requestSignal, controller.signal);
globalThis.fetch = async () => { token = "local-test-b"; return new Response(JSON.stringify(data)); };
await assert.rejects(readOperationsOverview(), e => e.name === "AbortError");
globalThis.fetch = async () => new Response(null, { status: 404 });
await assert.rejects(readOperationsOverview(), operationsReadUnavailable);
assert.equal(operationsReadUnavailable(new HttpError("unavailable", 503)), true);
assert.equal(operationsReadUnavailable(new HttpError("forbidden", 403)), false);
console.log("operations observation QA passed: server freshness, unknown fields, zero queues, sanitized metrics, cancellation, session isolation, missing service");
