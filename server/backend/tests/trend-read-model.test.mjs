import assert from 'node:assert/strict';
import { test } from 'node:test';
import { ASSUMED_TIMEZONE, linkedBinStart, sourceTimeMinute, sourceTimezone, trendSeries } from '../dist/services/trendReadModel.js';
// 라우터 모듈은 인증 미들웨어를 함께 불러오므로 시험 전용 비밀값을 둔다(값은 쓰지 않음).
process.env.JWT_SECRET ??= 'qa-trend-unit-local-only-secret';
const { parseTrendListFilter } = await import('../dist/routes/trendRoutes.js');
const { parseReadBody } = await import('../dist/routes/notificationRoutes.js');
import { isItemKey, withTrend } from '../dist/services/notificationReadModel.js';
import { DEFAULT_NOTIFICATION_SETTINGS, parseNotificationSettings } from '../dist/services/userSettings.js';
import { decisionModelLabels } from '../dist/services/analysisReadModel.js';

const at = (iso) => Date.parse(iso);

// PROCESS 판정 연결 칸 b(trend-decision.md 11절, 원천 시각 해석은 incidents.md 3절과 같음).
test('source time: offset as written, naive text in the source or assumed time zone, minute floor', () => {
  assert.equal(sourceTimeMinute('2026-11-30T16:59:59.999+09:00', ASSUMED_TIMEZONE), at('2026-11-30T07:59:00Z'), 'explicit offset');
  assert.equal(sourceTimeMinute('2026-11-30T07:59:12Z', null), at('2026-11-30T07:59:00Z'), 'Z needs no zone');
  assert.equal(sourceTimeMinute('2026-11-30 16:59:12', 'Asia/Seoul'), at('2026-11-30T07:59:00Z'), 'naive text in Asia/Seoul');
  assert.equal(sourceTimeMinute('2026-11-30 16:59:12.123456', 'UTC'), at('2026-11-30T16:59:00Z'), 'verified source zone');
  assert.equal(sourceTimeMinute('2026-11-30T16:59', 'Asia/Seoul'), at('2026-11-30T07:59:00Z'), 'minutes only');
  assert.equal(sourceTimeMinute('2026-11-30', 'Asia/Seoul'), at('2026-11-29T15:00:00Z'), 'date only = midnight');
  assert.equal(sourceTimeMinute('2026-11-30T16:59:12-0500', null), at('2026-11-30T21:59:00Z'), 'compact offset');
  assert.equal(sourceTimeMinute('2026-11-30 16:59:12', null), null, 'naive text without a usable zone fails');
  for (const bad of ['', '30/11/2026 16:59', '2026-02-30 00:00:00', '2026-11-30T24:00:00', 'abc', '0001-01-01T00:00:00+09:00', null, undefined]) {
    assert.equal(sourceTimeMinute(bad, ASSUMED_TIMEZONE), null, String(bad));
  }
  assert.equal(sourceTimezone({ status: 'unknown' }), ASSUMED_TIMEZONE);
  assert.equal(sourceTimezone(null), ASSUMED_TIMEZONE);
  assert.equal(sourceTimezone({ status: 'verified', timezone: 'Europe/Paris' }), 'Europe/Paris');
  assert.equal(sourceTimezone({ status: 'verified' }), null, 'verified without a zone is not replaced by the assumption');
  assert.equal(sourceTimezone({ status: 'verified', timezone: 'Mars/Base' }), null);
  assert.equal(linkedBinStart('broken', '2026-11-30 16:58:00', ASSUMED_TIMEZONE), at('2026-11-30T07:58:00Z'), 'END unreadable → START');
  assert.equal(linkedBinStart(null, null, ASSUMED_TIMEZONE), null);
});

// 그래프 값(trend-decision.md 7절 lastBin 용도): 첫 tick bins로 구간 전 W−1칸, 그 뒤 tick마다 lastBin.
test('series: lead bins from the first tick, then one lastBin per tick', () => {
  const window = { start: '2026-11-30T07:57:00Z', end: '2026-11-30T08:00:00Z', lookbackMinutes: 3 };
  const bins = { arrivals: [14, null, 13], completions: [12, null, 14], elapsedMedianMs: [120.5, null, 118], elapsedP95Ms: [480, null, 455.5], failures: [0, null, 1], failureRatio: [0, null, 0.0714] };
  const lastBin = (binStart, arrivals) => ({ binStart, arrivals, completions: arrivals, elapsedMedianMs: 1, elapsedP95Ms: 2, failures: 0, failureRatio: 0, coverageUnknown: false });
  const points = trendSeries([
    { tickAt: '2026-11-30T08:00:00Z', evidence: { lastBin: lastBin('2026-11-30T07:59:00Z', 13) } },
    { tickAt: '2026-11-30T08:01:00Z', evidence: { lastBin: lastBin('2026-11-30T08:00:00Z', 9) } },
    { tickAt: '2026-11-30T08:02:00Z', evidence: { lastBin: null } },
  ], bins, window);
  assert.deepEqual(points.map((p) => [p.binStart, p.before, p.arrivals]), [
    ['2026-11-30T07:57:00.000Z', true, 14], ['2026-11-30T07:58:00.000Z', true, null],
    ['2026-11-30T07:59:00Z', false, 13], ['2026-11-30T08:00:00Z', false, 9], ['2026-11-30T08:01:00.000Z', false, null]]);
  assert.equal(points[1].coverageUnknown, true, 'null arrivals = unconfirmed bin');
  const zeros = trendSeries([{ tickAt: '2026-11-30T08:00:00Z', evidence: { lastBin: lastBin('2026-11-30T07:59:00Z', 0) } }], null, window);
  assert.deepEqual(zeros.slice(0, 2).map((p) => [p.arrivals, p.completions, p.failures, p.elapsedP95Ms]), [[0, 0, 0, null], [0, 0, 0, null]], 'bins null = all zero');
  assert.deepEqual(trendSeries([], null, null), []);
});

const request = (query) => ({ query });
test('list filter: known keys only, status, ISO period, key values, keyset cursor', () => {
  assert.deepEqual(parseTrendListFilter(request({})), { status: null, from: null, to: null, adapterType: null, processId: null, limit: 20, cursor: null });
  const cursor = Buffer.from(JSON.stringify(['2026-11-30T08:00:00.000000Z', '42'])).toString('base64url');
  const parsed = parseTrendListFilter(request({ status: 'open', from: '2026-11-29T00:00:00Z', processId: 'P01', adapterType: 'HTTP', limit: '50', cursor }));
  assert.deepEqual(parsed, { status: 'open', from: '2026-11-29T00:00:00.000Z', to: null, adapterType: 'HTTP', processId: 'P01', limit: 50, cursor: { openedAt: '2026-11-30T08:00:00.000000Z', id: '42' } });
  const code = (query) => { try { parseTrendListFilter(request(query)); return null; } catch (error) { return error.code; } };
  assert.equal(code({ status: 'gone' }), 'invalid_status');
  assert.equal(code({ sort: 'x' }), 'unknown_trend_filter');
  assert.equal(code({ from: '2026-11-30' }), 'invalid_from');
  assert.equal(code({ from: '2026-11-30T00:00:00Z', to: '2026-11-29T00:00:00Z' }), 'invalid_period');
  assert.equal(code({ limit: '101' }), 'invalid_limit');
  assert.equal(code({ processId: 'a\u0001' }), 'invalid_process_id');
  assert.equal(code({ cursor: Buffer.from(JSON.stringify(['x', '1'])).toString('base64url') }), 'invalid_cursor');
  assert.equal(code({ cursor: Buffer.from(JSON.stringify(['2026-11-30T08:00:00.000000Z', '0'])).toString('base64url') }), 'invalid_cursor');
});

// 시계열 알림(trend-decision.md 12절, notifications.md): 항목 키·모두 읽음 경계·설정.
test('notifications: trend keys, trendThrough, includeTrend', () => {
  assert.equal(isItemKey('trend:42'), true);
  assert.equal(isItemKey('trend:0'), false);
  assert.equal(isItemKey('trend:abc'), false);
  const body = (value) => ({ body: value, is: () => true });
  const t = '2026-11-30T08:00:00.123456Z';
  assert.deepEqual(parseReadBody(body({ through: '5' })), { through: '5' }, 'old clients unchanged');
  assert.deepEqual(parseReadBody(body({ through: '5', jobsThrough: t })), { through: '5', jobsThrough: t });
  assert.deepEqual(parseReadBody(body({ through: '5', trendThrough: t })), { through: '5', trendThrough: t });
  assert.deepEqual(parseReadBody(body({ through: '5', jobsThrough: t, trendThrough: t })), { through: '5', jobsThrough: t, trendThrough: t });
  assert.throws(() => parseReadBody(body({ through: '5', trendThrough: '2026-11-30T08:00:00Z' })), /invalid_read_request/);
  assert.throws(() => parseReadBody(body({ through: '5', other: t })), /invalid_read_request/);
  assert.deepEqual(parseReadBody(body({ items: [{ key: 'trend:7', seq: '3' }] })), { items: [{ key: 'trend:7', seq: '3' }] });
  assert.equal(DEFAULT_NOTIFICATION_SETTINGS.includeTrend, true);
  const base = { decisionBasis: 'interim', minRiskLevel: 'info', includeUnrated: true };
  assert.deepEqual(parseNotificationSettings(base), base, 'old clients may omit includeTrend');
  assert.deepEqual(parseNotificationSettings({ ...base, includeTrend: false }), { ...base, includeTrend: false });
  assert.throws(() => parseNotificationSettings({ ...base, includeTrend: 'no' }), /invalid_notification_settings/);
  assert.equal(withTrend({ ...DEFAULT_NOTIFICATION_SETTINGS }), true);
  assert.equal(withTrend({ ...DEFAULT_NOTIFICATION_SETTINGS, includeUnrated: false }), false, 'no risk level → only with includeUnrated');
  assert.equal(withTrend({ ...DEFAULT_NOTIFICATION_SETTINGS, includeTrend: false }), false);
});

// PROCESS 판정의 mlModels에는 행 틀 모델만(trend-decision.md 9절).
test('process decision model labels never list a trend model', () => {
  const labels = decisionModelLabels({ methodResults: [{ category: 'ml', methodId: 'ml:iforest' }, { category: 'ml', methodId: 'ml:trend-iforest' }] });
  assert.deepEqual(labels.map((label) => label.modelKey), ['iforest']);
});
