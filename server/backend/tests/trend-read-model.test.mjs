import assert from 'node:assert/strict';
import { test } from 'node:test';
import { readFileSync } from 'node:fs';
import { ASSUMED_TIMEZONE, blankKey, linkedBinStart, parseSourceTime, sourceTimeMinute, sourceTimezone, trendSeries } from '../dist/services/trendReadModel.js';
// 라우터 모듈은 인증 미들웨어를 함께 불러오므로 시험 전용 비밀값을 둔다(값은 쓰지 않음).
process.env.JWT_SECRET ??= 'qa-trend-unit-local-only-secret';
const { parseTrendListFilter } = await import('../dist/routes/trendRoutes.js');
const { parseReadBody } = await import('../dist/routes/notificationRoutes.js');
const { parseEventInclude, trendEventReader } = await import('../dist/routes/pipelineRoutes.js');
import { isItemKey, withTrend } from '../dist/services/notificationReadModel.js';
import { DEFAULT_NOTIFICATION_SETTINGS, parseNotificationSettings } from '../dist/services/userSettings.js';
import { decisionModelLabels } from '../dist/services/analysisReadModel.js';

const at = (iso) => Date.parse(iso);

// PROCESS 판정 연결 칸 b(trend-decision.md 11절): 원천 시각 해석은 Detector trend_aggregation.py parse_source_time과 같아야 한다.
// source-time-vectors.json = 그 파이썬 함수를 CPython으로 실행해 적은 값(입력 원문 × 시간대 이름 → UTC 순간·칸).
const vectors = JSON.parse(readFileSync(new URL('./source-time-vectors.json', import.meta.url), 'utf8'));
const shared = JSON.parse(readFileSync(new URL('../../contracts/trend-aggregation-vectors.json', import.meta.url), 'utf8'));
const utcOf = (parsed) => (parsed ? `${new Date(parsed.sec * 1000).toISOString().slice(0, 19)}.${String(parsed.us).padStart(6, '0')}Z` : null);

test('source time: same instant and minute bin as Detector parse_source_time for every vector', () => {
  let checked = 0;
  for (const { raw, results } of vectors.cases) {
    for (const zone of vectors.zones) {
      const expected = results[zone];
      const parsed = parseSourceTime(raw, zone === '' ? null : zone);
      const got = utcOf(parsed);
      assert.equal(got, expected ? expected.utc : null, `${JSON.stringify(raw)} @ ${JSON.stringify(zone)}`);
      const minute = sourceTimeMinute(raw, zone === '' ? null : zone);
      assert.equal(minute === null ? null : minute / 60_000, expected ? expected.bin : null, `bin ${JSON.stringify(raw)} @ ${JSON.stringify(zone)}`);
      checked++;
    }
  }
  assert.ok(checked >= 500);
  for (const bad of [null, undefined, 20261130, {}]) assert.equal(sourceTimeMinute(bad, ASSUMED_TIMEZONE), null, String(bad));
});

test('source time zone and blank keys: same as Detector source_timezone and _text', () => {
  for (const { clockBasis, expected: [zone] } of vectors.sourceTimezone) {
    assert.equal(sourceTimezone(clockBasis) ?? '', zone, JSON.stringify(clockBasis));
  }
  for (const { value, blank } of vectors.keyBlank) assert.equal(blankKey(value), blank, JSON.stringify(value));
  // verified인데 시간대 이름이 잘못됐으면 파이썬은 이름을 넘기고 _zone이 None → 시간대 없는 원문은 해석 불가. 오프셋 있는 원문은 그대로.
  const wrong = sourceTimezone({ status: 'verified', timezone: 'Mars/Base' });
  assert.equal(sourceTimeMinute('2026-11-30 16:59:12', wrong), null);
  assert.equal(sourceTimeMinute('2026-11-30T16:59:12Z', wrong), Date.parse('2026-11-30T16:59:00Z'));
  assert.equal(linkedBinStart('broken', '2026-11-30 16:58:00', ASSUMED_TIMEZONE), Date.parse('2026-11-30T07:58:00Z'), 'END unreadable → START');
  assert.equal(linkedBinStart(' \\N ', '2026-11-30 16:58:00', ASSUMED_TIMEZONE), Date.parse('2026-11-30T07:58:00Z'), 'END \\N → START');
  assert.equal(linkedBinStart(null, null, ASSUMED_TIMEZONE), null);
});

// 공용 집계 벡터(trend-aggregation-vectors.json bins)의 원문 행: 키 없음·시각 해석 불가 건수가 같고, 완료 칸(END → 없으면 START)이 기대 칸에 있다.
test('shared aggregation vectors: rejected rows and completion bins match', () => {
  const binKey = (adapterType, processId, at) => `${adapterType}|${processId}|${Date.parse(at)}`;
  for (const item of shared.bins) {
    const zone = item.timezoneName === '' ? null : item.timezoneName;
    const rejected = {};
    const expectedBins = new Set([
      ...item.expected.bins.filter((bin) => bin.completions > 0).map((bin) => binKey(bin.adapterType, bin.processId, bin.bin)),
      ...item.expected.late.flatMap((late) => late.bins.map((at) => binKey(late.adapterType, late.processId, at))),
    ]);
    for (const row of item.rows) {
      if (blankKey(row.adapter_type) || blankKey(row.process_id)) { rejected.key_missing = (rejected.key_missing ?? 0) + 1; continue; }
      const bin = linkedBinStart(row.end_time_raw, row.start_time_raw, zone);
      if (bin === null) { rejected.time_unparseable = (rejected.time_unparseable ?? 0) + 1; continue; }
      assert.ok(expectedBins.has(`${row.adapter_type}|${row.process_id}|${bin}`), `${item.name}: ${row.note ?? row.start_time_raw}`);
    }
    assert.deepEqual(rejected, item.expected.rejected, item.name);
  }
});

// SSE include 질의(pipeline /events): 없음·interims·trend·둘 다, 그 밖은 400.
test('event include: interims, trend, both; anything else is rejected', () => {
  assert.deepEqual(parseEventInclude(undefined), { interims: false, trend: false });
  assert.deepEqual(parseEventInclude('interims'), { interims: true, trend: false });
  assert.deepEqual(parseEventInclude('trend'), { interims: false, trend: true });
  assert.deepEqual(parseEventInclude('interims,trend'), { interims: true, trend: true });
  assert.deepEqual(parseEventInclude('trend,interims'), { interims: true, trend: true });
  for (const bad of ['', 'trend,', 'trend,trend', 'TREND', 'jobs', ['trend'], { a: 1 }]) assert.equal(parseEventInclude(bad), null, JSON.stringify(bad));
});

// SSE 시계열 이벤트 읽기: 1초에 한 번만, 보낸 id는 SQL에서 빼고(겹쳐 읽기 60초), 기억은 범위 밖을 지운다.
test('trend events: read at most once a second, overlap 60 s without resending, bounded memory', async () => {
  const calls = [];
  let answer = [];
  const db = { query: async (sql, values) => {
    if (/max\(id\)/.test(sql)) return { rows: [{ top: '10' }] };
    calls.push({ sql, values });
    return { rows: answer };
  } };
  let now = 1_000_000;
  const read = await trendEventReader(db, () => now);
  const row = (id, openedAt) => ({ episodeId: String(id), sourceId: 's', adapterType: 'HTTP', processId: 'P01', openedAt });
  answer = [row(11, '2026-11-30T08:00:00.000000Z'), row(12, '2026-11-30T08:00:30.000000Z')];
  const first = await read();
  assert.deepEqual(first.map((event) => [event.event, event.data.episodeId]), [['trend', '11'], ['trend', '12']]);
  assert.equal(calls.length, 1);
  assert.deepEqual(calls[0].values, ['10', 60, []]);
  assert.match(calls[0].sql, /ORDER BY t\.id/);
  assert.match(calls[0].sql, /now\(\)-make_interval/);
  assert.doesNotMatch(calls[0].sql, /clock_timestamp/);
  now += 250;
  assert.deepEqual(await read(), [], 'within a second: no read');
  assert.equal(calls.length, 1);
  now += 750;
  answer = [row(9, '2026-11-30T08:00:40.000000Z')];
  const late = await read();
  assert.deepEqual(late.map((event) => event.data.episodeId), ['9'], 'a lower id seen late is sent once');
  assert.deepEqual(calls[1].values, ['12', 60, ['11', '12']], 'already sent ids are excluded in SQL');
  now += 1000;
  answer = [row(13, '2026-11-30T08:03:00.000000Z')];
  await read();
  assert.deepEqual(calls[2].values, ['12', 60, ['11', '12', '9']]);
  now += 1000;
  answer = [];
  await read();
  assert.deepEqual(calls[3].values[2], ['13'], 'ids older than the overlap range are forgotten');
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
