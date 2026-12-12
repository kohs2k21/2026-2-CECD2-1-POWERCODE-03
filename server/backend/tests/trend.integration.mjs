// 시계열 이상 구간 읽기·판정 연결·시계열 알림·운영 상태 집계 통합 시험(contracts/trend-decision.md, analysis-ui.md "시계열 이상 구간" 절, notifications.md 시계열 알림 절).
// 로컬 새 QA DB(qa_analysis_trend*)에 001~039가 적용돼 있어야 한다(10절 창 변화 규칙 = 039). 실행 전 `npm run build`.
// 확인: 인증·user 읽기, 목록(opened_at 역순·상태·기간·프로세스 필터·키셋 커서·openCount), 대상 목록, 상세(tick 범위·모델 버전·그래프 앞 칸 = 첫 tick bins),
// PROCESS 판정 → tick_at = b + 1분(판정 전·판정·늦게 도착·원천 시각 없음), 시계열 알림(includeTrend·includeUnrated·읽음·모두 읽음 trendThrough·설정),
// 운영 상태 시계열 집계 문장(TREND_STATUS_SQL), PROCESS 판정 mlModels에 시계열 없음, powercode_api 역할 SELECT만으로 동작·INSERT 거부, 400·404 code.
import assert from 'node:assert/strict';
import crypto from 'node:crypto';
import { spawn } from 'node:child_process';
import { mkdtemp, readFile, rm } from 'node:fs/promises';
import net from 'node:net';
import os from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import pg from 'pg';
import { seedAnalysisFixture } from './analysis-fixture.mjs';

const url = process.env.PIPELINE_TEST_DATABASE_URL;
if (!url) throw new Error('PIPELINE_TEST_DATABASE_URL is required');
const parsed = new URL(url);
if (!['localhost', '127.0.0.1'].includes(parsed.hostname) || !/^\/qa_analysis_trend[a-z_0-9]*$/.test(parsed.pathname)) {
  throw new Error('Only a local qa_analysis_trend database is permitted');
}
const here = path.dirname(fileURLToPath(import.meta.url));
const backend = path.resolve(here, '..');
const { readTrendEpisodes, readTrendEpisode, TREND_STATUS_SQL } = await import('../dist/services/trendReadModel.js');
const { readNotifications, readUnreadCount, markNotificationsRead } = await import('../dist/services/notificationReadModel.js');
const temporary = await mkdtemp(path.join(os.tmpdir(), 'powercode-trend-'));
const pool = new pg.Pool({ connectionString: url });
// 서버·읽기 모델은 운영과 같은 powercode_api 역할로 붙는다(판정 연결·알림 읽음 쓰기 권한까지 확인 — notifications.integration.mjs와 같은 방식).
const apiUrl = new URL(url);
apiUrl.searchParams.set('options', '-c role=powercode_api');
const api = new pg.Pool({ connectionString: apiUrl.toString() });
let child;

const id = () => crypto.randomUUID();
const sha = (value) => crypto.createHash('sha256').update(value).digest('hex');
const MINUTE = 60_000;
/** 기준 tick(분 경계, 지금보다 3시간 전 — 알림 조회 기간 안). */
const T0 = Math.floor((Date.now() - 3 * 3_600_000) / MINUTE) * MINUTE;
const tick = (minutes) => new Date(T0 + minutes * MINUTE);
const isoZ = (minutes) => tick(minutes).toISOString().replace('.000Z', 'Z');
const micros = (minutes) => tick(minutes).toISOString().replace('Z', '000Z');
const W = 3;
const evidence = (minutes, { bins = true, lastBin = true } = {}) => ({
  schemaVersion: 'trend-evidence-v1',
  window: { start: isoZ(minutes - W), end: isoZ(minutes), lookbackMinutes: W, binMinutes: 1, allowedLatenessSec: 120,
    watermarkAt: new Date(T0 + minutes * MINUTE + 120_000).toISOString().replace('.000Z', 'Z'), timezone: 'Asia/Seoul', timezoneAssumed: true },
  summary: { binCount: W, arrivals: 30, completions: 29, lateRows: 0, coverageUnknownBins: 0 },
  bins: bins ? { arrivals: [10, 11, 9], completions: [10, 10, 9], elapsedMedianMs: [100, 110, 120], elapsedP95Ms: [300, 310, 320], failures: [0, 1, 0], failureRatio: [0, 0.1, 0] } : null,
  lastBin: lastBin ? { binStart: isoZ(minutes - 1), arrivals: 9, completions: 9, elapsedMedianMs: 120, elapsedP95Ms: 320, failures: 0, failureRatio: 0, coverageUnknown: false } : null,
  notReady: null, features: { recipe: 'trend-features-v1', aggregationRuleVersion: 'trend-aggregation-v1', values: { arrivals_w: 30 } },
});

async function freePort() {
  const server = net.createServer();
  await new Promise((resolve) => server.listen(0, '127.0.0.1', resolve));
  const port = server.address().port;
  await new Promise((resolve) => server.close(resolve));
  return port;
}
async function request(base, route, token, init = {}) {
  const response = await fetch(`${base}${route}`, { ...init, headers: { ...(token ? { Authorization: `Bearer ${token}` } : {}), ...(init.body ? { 'content-type': 'application/json' } : {}) } });
  const text = await response.text();
  let body = null;
  try { body = JSON.parse(text); } catch { /* not JSON */ }
  return { status: response.status, body };
}

try {
  await pool.query(await readFile(path.join(here, '../../infra/scripts/database-roles.sql'), 'utf8'));
  assert.equal(Number((await pool.query('SELECT count(*) AS n FROM run_trend_episodes')).rows[0].n), 0, 'use a new qa_analysis_trend database');
  const fixture = await seedAnalysisFixture(pool);
  const { sourceId, configId } = fixture;
  const client = await pool.connect();
  const E = {};
  const D = {};
  let trendVersion;
  try {
    await client.query('BEGIN');
    // 시계열 모델 버전(모델 행 없이 버전만 — 판정·구간 FK용)과 활성 집합 리비전(FK용).
    trendVersion = id();
    await client.query(`INSERT INTO ml_config_versions(id,source_id,configuration_spec,explanation_spec,content_hash,created_by_actor_id,created_at)
      VALUES($1,$2,'{}','{}',$3,'trend-fixture',clock_timestamp())`, [trendVersion, sourceId, sha(trendVersion)]);
    const { rows: [{ revision }] } = await client.query('SELECT coalesce(max(revision),0) AS revision FROM ops_active_model_set_revisions');
    if (revision === null) throw new Error('active model set revision row is required');
    const episode = async (name, { adapter, processId, first, last, status, ticks, notReady = 0, maxScore = 0.7, openedOffsetMs = 0 }) => {
      const { rows: [row] } = await client.query(`INSERT INTO run_trend_episodes(source_id,adapter_type,process_id,method_id,model_version_id,lookback_minutes,opened_at,
          first_tick_at,last_anomalous_tick_at,status,closed_at,anomalous_ticks,not_ready_minutes,max_score)
        VALUES($1,$2,$3,'ml:trend-iforest',$4,$5,$6,$7,$8,$9,$10,$11,$12,$13) RETURNING id::text`,
      [sourceId, adapter, processId, trendVersion, W, new Date(tick(first).getTime() + 125_000 + openedOffsetMs), tick(first), tick(last), status,
        status === 'closed' ? new Date(tick(last).getTime() + 12 * MINUTE) : null, ticks, notReady, maxScore]);
      E[name] = row.id;
      return row.id;
    };
    const decide = (adapter, processId, minutes, result) => client.query(`INSERT INTO run_trend_decisions(source_id,adapter_type,process_id,tick_at,lookback_minutes,method_id,
        model_version_id,frame,active_model_set_revision,status,anomalous,code,cause,failure_code,score,threshold,direction,episode_id,evidence,decided_at)
      VALUES($1,$2,$3,$4,$5,'ml:trend-iforest',$6,'trend',$7,$8,$9,$10,$11,$12,$13,$14,$15,$16,$17::jsonb,$18)`,
    [sourceId, adapter, processId, tick(minutes), W, trendVersion, revision, result.status, result.anomalous ?? null, result.anomalous ? 'ML_TREND_IFOREST' : null,
      result.cause ?? null, result.failureCode ?? null, result.score ?? null, result.score === undefined ? null : 0.58, result.score === undefined ? null : 'higher_is_anomaly',
      result.episode ?? null, JSON.stringify(evidence(minutes, result.evidence)), new Date(tick(minutes).getTime() + 120_000 + (result.delayMs ?? 1500))]);
    await episode('closed', { adapter: 'MQ', processId: 'P07', first: 0, last: 2, status: 'closed', ticks: 2, notReady: 1 });
    await episode('open', { adapter: 'HTTP', processId: 'P01', first: 30, last: 31, status: 'open', ticks: 2, maxScore: 0.9 });
    await decide('MQ', 'P07', 0, { status: 'succeeded', anomalous: true, score: 0.7, episode: E.closed });
    await decide('MQ', 'P07', 1, { status: 'not_ready', cause: 'insufficient_traffic' });
    await decide('MQ', 'P07', 2, { status: 'succeeded', anomalous: true, score: 0.65, episode: E.closed });
    await decide('MQ', 'P07', 3, { status: 'failed', cause: 'failure', failureCode: 'invalid_score', evidence: { bins: false, lastBin: false } });
    // 닫힌 구간(마지막 이상 tick 2, closed_at = 2 + 12분)의 끝 = least(2 + 11분, closed_at 분 경계) = tick 13. tick 14는 구간 밖.
    await decide('MQ', 'P07', 13, { status: 'succeeded', anomalous: false, score: 0.3 });
    await decide('MQ', 'P07', 14, { status: 'succeeded', anomalous: false, score: 0.3 });
    await decide('HTTP', 'P01', 30, { status: 'succeeded', anomalous: true, score: 0.9, episode: E.open, evidence: { bins: false } });
    await decide('HTTP', 'P01', 31, { status: 'succeeded', anomalous: true, score: 0.8, episode: E.open });
    await decide('HTTP', 'P01', 40, { status: 'succeeded', anomalous: false, score: 0.4 });

    // PROCESS 판정 3건(같은 키 HTTP·P01): END 분 39 → tick 40(정상), 늦게 저장된 관측, END 없음·START만 분 50 → tick 51(판정 전).
    const process = async (name, { end, start, persistedAt }) => {
      const exec = id(), obs = id();
      await client.query(`INSERT INTO data_executions(id,source_id,layer,execution_key,key_parts,key_contract_version,first_observed_at)
        VALUES($1,$2,'P',$3,'{}','v1',clock_timestamp())`, [exec, sourceId, `exec-${exec}`]);
      await client.query(`INSERT INTO data_observations(id,source_id,layer,execution_id,revision_no,dedup_key,content_hash,api_received_at,persisted_at,
          clock_status,parsed_times,allowed_values,quality_flags,missing_fields) VALUES($1,$2,'P',$3,1,$4,$5,$6,$6,'unknown','{}','{}','[]','[]')`,
      [obs, sourceId, exec, `P:${obs}`, sha(obs), persistedAt]);
      await client.query(`INSERT INTO data_processes(observation_id,transaction_id,process_id,adapter_type,status,start_time_raw,end_time_raw)
        VALUES($1,'TX-TREND','P01','HTTP','F',$2,$3)`, [obs, start, end]);
      const decisionId = id();
      await client.query(`INSERT INTO run_process_decisions(id,execution_id,process_observation_id,config_version_id,input_manifest_hash,status,
          rule_status,ml_status,decision_code,evidence,decided_at,latency_status)
        VALUES($1,$2,$3,$4,$5,'complete','succeeded','succeeded',NULL,$6::jsonb,clock_timestamp(),'unavailable')`,
      [decisionId, exec, obs, configId, sha(obs), JSON.stringify({ schemaVersion: 4, anomalous: true, methodResults: [{ category: 'ml', methodId: 'ml:iforest' }] })]);
      D[name] = decisionId;
    };
    // 원천 시각은 시간대 없는 원문(Asia/Seoul 가정): UTC 분 + 9시간.
    const seoul = (minutes, extraSec = 15) => new Date(T0 + minutes * MINUTE + 9 * 3_600_000 + extraSec * 1000).toISOString().replace('T', ' ').replace(/\.\d{3}Z$/, '');
    await process('normal', { end: seoul(39), start: seoul(38), persistedAt: new Date(T0 + 40 * MINUTE + 30_000) });
    await process('late', { end: seoul(39, 40), start: null, persistedAt: new Date(T0 + 40 * MINUTE + 125_000) });
    await process('pending', { end: null, start: seoul(50), persistedAt: new Date(T0 + 50 * MINUTE + 30_000) });
    await process('noTime', { end: 'not a time', start: '', persistedAt: new Date(T0 + 50 * MINUTE) });
    await client.query('COMMIT');
  } catch (error) {
    await client.query('ROLLBACK');
    throw error;
  } finally { client.release(); }

  // 0) API 역할 SELECT만으로 읽는다(쓰기 거부).
  assert.equal((await readTrendEpisodes(api, { status: null, from: null, to: null, adapterType: null, processId: null, limit: 20, cursor: null })).total, 2);
  assert.ok(await readTrendEpisode(api, E.open));
  await assert.rejects(api.query(`UPDATE run_trend_episodes SET status='closed' WHERE id=$1`, [E.open]), /permission denied/);
  await assert.rejects(api.query('DELETE FROM run_trend_decisions'), /permission denied/);

  const environment = { PATH: process.env.PATH, SystemRoot: process.env.SystemRoot, NODE_ENV: 'test', DATABASE_URL: apiUrl.toString(),
    JWT_SECRET: 'qa-trend-local-only-secret',
    SEED_USER_EMAIL: 'trend-user@example.test', SEED_USER_PASSWORD: 'qa-trend-local-only-password',
    SEED_ADMIN_EMAIL: 'trend-admin@example.test', SEED_ADMIN_PASSWORD: 'qa-trend-admin-local-only',
    USER_DATA_PATH: path.join(temporary, 'users.json'), PORT: String(await freePort()),
    DOTENV_CONFIG_PATH: path.join(temporary, 'no-local-env-file') };
  child = spawn(process.execPath, [path.join(backend, 'dist/index.js')], { cwd: temporary, env: environment, stdio: 'ignore' });
  const base = `http://127.0.0.1:${environment.PORT}`;
  let ready = false;
  for (let attempt = 0; attempt < 50 && !ready; attempt += 1) {
    try { ready = (await fetch(`${base}/health`)).ok; } catch { /* 시작 대기 */ }
    if (!ready) await new Promise((resolve) => setTimeout(resolve, 100));
  }
  assert.equal(ready, true);
  const login = async (email, password) => (await (await fetch(`${base}/api/auth/login`, { method: 'POST', headers: { 'content-type': 'application/json' },
    body: JSON.stringify({ email, password }) })).json()).token;
  const user = await login(environment.SEED_USER_EMAIL, environment.SEED_USER_PASSWORD);
  const ok = async (route, init) => {
    const response = await request(base, route, user, init);
    assert.equal(response.status, 200, `${route} → ${JSON.stringify(response.body)}`);
    return response.body;
  };
  const code = async (route, status, expected) => {
    const response = await request(base, route, user);
    assert.deepEqual([response.status, response.body?.code], [status, expected], route);
  };

  // 1) 인증
  for (const route of ['/api/analysis/trend-episodes', `/api/analysis/trend-episodes/${E.open}`, '/api/analysis/trend-episodes/targets', `/api/analysis/decisions/${D.normal}/trend`]) {
    assert.equal((await request(base, route)).status, 401, route);
    await ok(route);
  }

  // 2) 목록·필터·커서·진행 중 수
  const list = await ok('/api/analysis/trend-episodes');
  assert.deepEqual([list.total, list.openCount, list.items.map((e) => e.id)], [2, 1, [E.open, E.closed]]);
  assert.deepEqual(list.items[0], { id: E.open, sourceId, adapterType: 'HTTP', processId: 'P01', methodId: 'ml:trend-iforest', methodName: 'Isolation Forest',
    modelVersionId: list.items[0].modelVersionId, lookbackMinutes: W, openedAt: list.items[0].openedAt, firstTickAt: micros(30), lastAnomalousTickAt: micros(31),
    status: 'open', closedAt: null, anomalousTicks: 2, notReadyMinutes: 0, maxScore: 0.9, ruleSetRevision: null, referenceId: null, severity: null });
  assert.deepEqual((await ok('/api/analysis/trend-episodes?status=closed')).items.map((e) => e.id), [E.closed]);
  assert.deepEqual((await ok('/api/analysis/trend-episodes?processId=P07&adapterType=MQ')).items.map((e) => e.id), [E.closed]);
  const first = await ok('/api/analysis/trend-episodes?limit=1');
  assert.ok(first.nextCursor);
  assert.deepEqual((await ok(`/api/analysis/trend-episodes?limit=1&cursor=${first.nextCursor}`)).items.map((e) => e.id), [E.closed]);
  assert.deepEqual((await ok(`/api/analysis/trend-episodes?from=${encodeURIComponent(new Date(T0 + 20 * MINUTE).toISOString())}`)).items.map((e) => e.id), [E.open]);
  assert.deepEqual((await ok('/api/analysis/trend-episodes/targets')).items.map((t) => [t.adapterType, t.processId]), [['HTTP', 'P01'], ['MQ', 'P07']]);
  await code('/api/analysis/trend-episodes?status=x', 400, 'invalid_status');
  await code('/api/analysis/trend-episodes?sort=x', 400, 'unknown_trend_filter');
  await code('/api/analysis/trend-episodes/abc', 400, 'invalid_trend_episode_id');
  await code('/api/analysis/trend-episodes/999999', 404, 'trend_episode_not_found');

  // 3) 상세: 닫힌 구간 = [first_tick_at, least(last_anomalous_tick_at + 11분, closed_at 분 경계)]의 같은 모델 tick, 그래프 = 앞 W−1칸(첫 tick bins) + tick마다 lastBin
  const closed = await ok(`/api/analysis/trend-episodes/${E.closed}`);
  assert.deepEqual(closed.ticks.map((t) => [t.tickAt, t.status, t.anomalous, t.cause, t.failureCode]), [
    [micros(0), 'succeeded', true, null, null], [micros(1), 'not_ready', null, 'insufficient_traffic', null],
    [micros(2), 'succeeded', true, null, null], [micros(3), 'failed', null, 'failure', 'invalid_score'], [micros(13), 'succeeded', false, null, null]],
  'tick 14 is after the closing tick');
  assert.ok(closed.ticks.every((t) => !('bins' in t.evidence)), 'bins are not repeated per tick');
  assert.deepEqual(closed.series.map((p) => [p.before, p.arrivals]), [[true, 10], [true, 11], [false, 9], [false, 9], [false, 9], [false, null], [false, 9]]);
  assert.equal(closed.truncated, false);
  const open = await ok(`/api/analysis/trend-episodes/${E.open}`);
  assert.deepEqual(open.ticks.map((t) => t.tickAt), [micros(30), micros(31), micros(40)], 'open episode reads up to now');
  assert.deepEqual(open.series.slice(0, 2).map((p) => [p.before, p.arrivals, p.elapsedP95Ms]), [[true, 0, null], [true, 0, null]], 'first tick bins null = zero bins');

  // 4) PROCESS 판정 연결
  const normal = await ok(`/api/analysis/decisions/${D.normal}/trend`);
  assert.deepEqual([normal.state, normal.late, normal.binStart, normal.tickAt, normal.tick.anomalous, normal.tick.score],
    ['decided', false, tick(39).toISOString(), tick(40).toISOString(), false, 0.4]);
  const late = await ok(`/api/analysis/decisions/${D.late}/trend`);
  assert.deepEqual([late.state, late.late, late.tick.tickAt], ['decided', true, micros(40)], 'persisted after the watermark');
  const pending = await ok(`/api/analysis/decisions/${D.pending}/trend`);
  assert.deepEqual([pending.state, pending.tickAt, pending.tick], ['pending', tick(51).toISOString(), null], 'START used when END is missing');
  const noTime = await ok(`/api/analysis/decisions/${D.noTime}/trend`);
  assert.deepEqual([noTime.state, noTime.reason], ['unlinked', 'source_time_missing']);
  assert.equal(normal.trendModelActive, false, 'no trend model in the active set of this fixture');
  await code(`/api/analysis/decisions/${id()}/trend`, 404, 'decision_not_found');
  const detail = await ok(`/api/analysis/decisions/${D.normal}`);
  assert.ok(detail.mlModels.every((label) => label.frame !== 'trend'));

  // 5) 시계열 알림: 모든 사용자, 위험도 없음, 읽음·모두 읽음, 설정
  const notes = await ok('/api/notifications?view=all');
  const trendItems = notes.items.filter((item) => item.type === 'trend');
  assert.deepEqual(trendItems.map((item) => [item.key, item.reason, item.trend.episodeId, item.unread]), [[`trend:${E.open}`, 'opened', E.open, true], [`trend:${E.closed}`, 'opened', E.closed, true]]);
  assert.equal(trendItems[0].trend.adapterType, 'HTTP');
  assert.ok(notes.latestTrendAt);
  const count = await ok('/api/notifications/unread-count');
  assert.equal(count.unreadByType.trend, 2);
  assert.equal(count.unreadCount, Object.values(count.unreadByType).reduce((a, b) => a + b, 0));
  const one = await ok('/api/notifications/read', { method: 'POST', body: JSON.stringify({ items: [{ key: `trend:${E.closed}`, seq: trendItems[1].seq }] }) });
  assert.equal(one.unreadByType.trend, 1);
  const all = await ok('/api/notifications/read', { method: 'POST', body: JSON.stringify({ through: count.latestSeq, trendThrough: count.latestTrendAt }) });
  assert.equal(all.unreadByType.trend, 0);
  const settings = await ok('/api/me/settings');
  assert.equal(settings.notifications.includeTrend, true);
  await ok('/api/me/settings', { method: 'PUT', body: JSON.stringify({ notifications: { decisionBasis: 'interim', minRiskLevel: 'info', includeUnrated: true, includeTrend: false } }) });
  assert.equal((await ok('/api/notifications?view=all')).items.filter((item) => item.type === 'trend').length, 0, 'includeTrend=false hides trend items');
  await ok('/api/me/settings', { method: 'PUT', body: JSON.stringify({ notifications: { decisionBasis: 'interim', minRiskLevel: 'info', includeUnrated: false } }) });
  assert.equal((await ok('/api/me/settings')).notifications.includeTrend, false, 'omitted includeTrend keeps the stored value');

  // 5-1) 작업 항목과 시계열 항목이 함께 있고 둘 다 읽음 행이 있을 때(관리자 화면): 읽음 조인의 형변환이 다른 종류 항목 id(숫자 ↔ uuid)에 닿지 않는다.
  //      읽기 모델을 API 역할로 직접 부른다(작업 알림 = 관리자 ∧ includeJobs, 서버 값). 합성 작업 행(시험 전용 값).
  const adminActor = 'trend-admin-fixture';
  const jobId = id(), attemptId = id();
  await pool.query(`INSERT INTO run_jobs (id, kind, status, requested_by_actor_id, requester_role, idempotency_key, request_hash,
      input_spec, max_attempts, attempt_count, next_run_at, created_at, contract_version, queue, producer_kind, producer_key)
    VALUES ($1, 'train', 'queued', $2, 'admin', $3, $4, '{"kind":"train"}'::jsonb, 3, 0, clock_timestamp(), clock_timestamp(), 'v03', 'training', 'user', $2)`,
  [jobId, adminActor, id(), id()]);
  await pool.query(`INSERT INTO run_job_attempts (id, job_id, attempt_no, status, worker_id, lease_token, lease_until, started_at)
    VALUES ($1, $2, 1, 'running', 'trainer-test', $3, clock_timestamp() + interval '10 minutes', clock_timestamp())`, [attemptId, jobId, id()]);
  await pool.query(`UPDATE run_jobs SET status='running', attempt_count=1, current_attempt_id=$2 WHERE id=$1`, [jobId, attemptId]);
  await pool.query(`UPDATE run_jobs SET status='failed', error_code='worker_unavailable', finished_at=clock_timestamp() WHERE id=$1`, [jobId]);
  await pool.query(`UPDATE run_job_attempts SET status='failed', finished_at=clock_timestamp() WHERE id=$1`, [attemptId]);
  const adminSettings = { decisionBasis: 'interim', minRiskLevel: 'info', includeUnrated: true, windowDays: 7, includeJobs: true, includeTrend: true };
  const view = (name) => readNotifications(api, adminActor, adminSettings, { view: name, limit: 50, cursor: null, jobs: true, trend: true });
  const before = await view('all');
  const mixed = Object.fromEntries(before.items.filter((item) => item.type === 'job' || item.type === 'trend').map((item) => [item.key, item]));
  assert.deepEqual(Object.keys(mixed).sort(), [`trend:${E.closed}`, `trend:${E.open}`, `work:${jobId}`].sort());
  await markNotificationsRead(api, adminActor, adminSettings, { items: [{ key: `work:${jobId}`, seq: mixed[`work:${jobId}`].seq },
    { key: `trend:${E.closed}`, seq: mixed[`trend:${E.closed}`].seq }] }, undefined, false, true, true);
  assert.equal(Number((await pool.query('SELECT count(*) AS n FROM ops_user_job_notification_reads WHERE actor_id=$1', [adminActor])).rows[0].n), 1);
  assert.equal(Number((await pool.query('SELECT count(*) AS n FROM ops_user_trend_notification_reads WHERE actor_id=$1', [adminActor])).rows[0].n), 1);
  const after = Object.fromEntries((await view('all')).items.map((item) => [item.key, item.unread]));
  assert.deepEqual([after[`work:${jobId}`], after[`trend:${E.closed}`], after[`trend:${E.open}`]], [false, false, true], 'both read rows apply to their own kind only');
  assert.deepEqual((await view('unread')).items.filter((item) => item.type === 'job' || item.type === 'trend').map((item) => item.key), [`trend:${E.open}`]);
  const mixedCount = await readUnreadCount(api, adminActor, adminSettings, undefined, false, true, true);
  assert.deepEqual([mixedCount.unreadByType.job, mixedCount.unreadByType.trend], [0, 1]);

  // 6) 운영 상태 시계열 집계(API 역할): 실행 = 판정 행, 실패만 따로, p95 = decided_at − watermarkAt
  const { rows: [stat] } = await api.query(TREND_STATUS_SQL, [new Date(T0 - MINUTE), new Date(Date.now() + MINUTE), [trendVersion]]);
  const row = stat.stats[0];
  assert.deepEqual([row.runs, row.succeeded, row.notReady, row.failed, row.anomalous], [9, 7, 1, 1, 4]);
  assert.ok(Math.abs(Number(row.elapsedP95Ms) - 1500) < 1, `p95 ${row.elapsedP95Ms}`);
  assert.deepEqual(stat.causes.map((c) => [c.cause, c.count]).sort(), [['insufficient_traffic', 1], ['invalid_score', 1]]);

  // 7) 시계열 모델을 활성 집합에 넣으면: 운영 상태 API가 그 항목을 판정 표 대신 run_trend_decisions로 세고 frame:'trend'를 붙인다. 판정 연결은 trendModelActive.
  const { rows: [{ next }] } = await pool.query('SELECT coalesce(max(revision),0)+1 AS next FROM ops_active_model_set_revisions');
  await pool.query(`INSERT INTO ops_active_model_set_revisions(revision,snapshot,changes,changed_by_actor_id) VALUES($1,$2::jsonb,'[]','trend-fixture')`,
    [next, JSON.stringify({ models: [{ configVersionId: trendVersion, modelKey: 'trend-iforest', frame: 'trend', displayName: null, activatedAtRevision: Number(next) }] })]);
  const status = await ok('/api/operations/method-status?period=24h');
  const trendEntry = status.methods.find((method) => method.methodId === 'ml:trend-iforest');
  assert.ok(trendEntry, JSON.stringify(status.methods.map((method) => method.methodId)));
  assert.deepEqual([trendEntry.frame, trendEntry.category, trendEntry.modelVersionId, trendEntry.runs, trendEntry.succeeded, trendEntry.notReady, trendEntry.failed,
    trendEntry.anomalous, trendEntry.timeouts], ['trend', 'ml', trendVersion, 9, 7, 1, 1, 4, 0]);
  assert.deepEqual(trendEntry.causes.map((c) => [c.cause, c.count]).sort(), [['insufficient_traffic', 1], ['invalid_score', 1]]);
  assert.ok(Math.abs(trendEntry.elapsedP95Ms - 1500) < 1, `p95 ${trendEntry.elapsedP95Ms}`);
  assert.equal((await ok(`/api/analysis/decisions/${D.normal}/trend`)).trendModelActive, true, 'active trend model');

  // 8) 실시간(SSE, API 역할로 띄운 서버): 화면과 같은 include=interims,trend로 1회 연결 → 연결 뒤 연 구간 1개가 `event: trend` 1건으로 오고,
  //    겹쳐 읽기(60초)로 다시 읽혀도 같은 구간은 다시 오지 않으며, 연결은 오류로 끊기지 않는다(구간 읽기 SQL이 실패하면 스트림이 끝난다).
  const { rows: [{ seq }] } = await pool.query('SELECT coalesce(max(id),0)::text AS seq FROM run_decision_events');
  const controller = new AbortController();
  const stream = await fetch(`${base}/api/pipeline/events?include=interims,trend`, { headers: { Authorization: `Bearer ${user}`, 'Last-Event-ID': seq },
    signal: controller.signal });
  assert.equal(stream.status, 200);
  const reader = stream.body.getReader();
  const decoder = new TextDecoder();
  let streamText = '';
  let ended = false;
  let pendingRead = null;
  const pump = async (until, ms) => {
    const deadline = Date.now() + ms;
    while (!ended && !until() && Date.now() < deadline) {
      pendingRead ??= reader.read();
      const chunk = await Promise.race([pendingRead, new Promise((resolve) => setTimeout(() => resolve(null), Math.max(1, deadline - Date.now())))]);
      if (chunk === null) break;
      pendingRead = null;
      if (chunk.done) { ended = true; break; }
      streamText += decoder.decode(chunk.value, { stream: true });
    }
  };
  const trendFrames = () => streamText.split('\n\n').filter((frame) => frame.startsWith('event: trend\n'))
    .map((frame) => JSON.parse(frame.slice(frame.indexOf('data: ') + 'data: '.length)));
  try {
    await pump(() => streamText.includes(': keepalive'), 5000);
    assert.ok(streamText.includes(': keepalive') && !ended, `connected: ${streamText.slice(0, 200)}`);
    assert.equal(trendFrames().length, 0, 'episodes opened before the connection are not sent');
    const { rows: [fresh] } = await pool.query(`INSERT INTO run_trend_episodes(source_id,adapter_type,process_id,method_id,model_version_id,lookback_minutes,
        first_tick_at,last_anomalous_tick_at,status,anomalous_ticks,max_score)
      VALUES($1,'SSE','P30','ml:trend-iforest',$2,$3,$4,$4,'open',1,0.8) RETURNING id::text AS id,
        to_char(opened_at AT TIME ZONE 'UTC','YYYY-MM-DD"T"HH24:MI:SS.US"Z"') AS "openedAt"`, [sourceId, trendVersion, W, tick(90)]);
    await pump(() => trendFrames().length >= 1, 8000);
    assert.deepEqual(trendFrames(), [{ episodeId: fresh.id, sourceId, adapterType: 'SSE', processId: 'P30', openedAt: fresh.openedAt }]);
    // 구간 읽기는 1초에 한 번: 3초 더 읽어 겹쳐 읽기 범위 안에서 두세 번 다시 읽힌 뒤에도 1건.
    await pump(() => false, 3000);
    assert.equal(trendFrames().length, 1, 'the same episode is not sent again');
    assert.equal(ended, false, 'the stream stays open');
  } finally {
    controller.abort();
    await reader.cancel().catch(() => {});
  }

  // 9) 구간 상세 tick 범위의 경계(키 FILE·P20): X = 닫힌 구간(이상 tick 60, closed_at = 63분 20초 — 마지막 이상 + 11분보다 이르다),
  //    Y = 그 뒤 같은 키·같은 버전으로 다시 연 구간(첫 이상 tick 63). tick 62는 다른 모델 버전.
  //    X = [60, least(71, 63)] 중 같은 버전·Y에 붙지 않은 tick = 60·61. Y = [63, 마지막 판정 tick] = 63·64.
  const otherVersion = id();
  await pool.query(`INSERT INTO ml_config_versions(id,source_id,configuration_spec,explanation_spec,content_hash,created_by_actor_id,created_at)
    VALUES($1,$2,'{}','{}',$3,'trend-fixture',clock_timestamp())`, [otherVersion, sourceId, sha(otherVersion)]);
  const { rows: [{ rev }] } = await pool.query('SELECT max(revision) AS rev FROM ops_active_model_set_revisions');
  const edgeEpisode = async ({ first, status, closedAt = null }) => (await pool.query(`INSERT INTO run_trend_episodes(source_id,adapter_type,process_id,method_id,
      model_version_id,lookback_minutes,opened_at,first_tick_at,last_anomalous_tick_at,status,closed_at,anomalous_ticks,max_score)
    VALUES($1,'FILE','P20','ml:trend-iforest',$2,$3,$4,$5,$5,$6,$7,1,0.7) RETURNING id::text AS id`,
  [sourceId, trendVersion, W, new Date(tick(first).getTime() + 125_000), tick(first), status, closedAt])).rows[0].id;
  const edgeDecide = (minutes, { version = trendVersion, episode = null }) => pool.query(`INSERT INTO run_trend_decisions(source_id,adapter_type,process_id,tick_at,
      lookback_minutes,method_id,model_version_id,frame,active_model_set_revision,status,anomalous,code,score,threshold,direction,episode_id,evidence,decided_at)
    VALUES($1,'FILE','P20',$2,$3,'ml:trend-iforest',$4,'trend',$5,'succeeded',$6,$7,$8,0.58,'higher_is_anomaly',$9,$10::jsonb,$11)`,
  [sourceId, tick(minutes), W, version, rev, episode !== null, episode !== null ? 'ML_TREND_IFOREST' : null, episode !== null ? 0.7 : 0.3, episode,
    JSON.stringify(evidence(minutes)), new Date(tick(minutes).getTime() + 121_500)]);
  const X = await edgeEpisode({ first: 60, status: 'closed', closedAt: new Date(tick(63).getTime() + 20_000) });
  await edgeDecide(60, { episode: X });
  await edgeDecide(61, {});
  await edgeDecide(62, { version: otherVersion });
  const Y = await edgeEpisode({ first: 63, status: 'open' });
  await edgeDecide(63, { episode: Y });
  await edgeDecide(64, {});
  const ticksOf = async (episodeId) => (await ok(`/api/analysis/trend-episodes/${episodeId}`)).ticks.map((t) => [t.tickAt, t.episodeId]);
  assert.deepEqual(await ticksOf(X), [[micros(60), X], [micros(61), null]],
    'closed early: ends at the closed_at minute, other model version and the next episode\'s tick are left out');
  assert.deepEqual(await ticksOf(Y), [[micros(63), Y], [micros(64), null]], 'open: from its first tick to the last decision tick of the key');

  // 10) 창 변화 규칙(rule-set.md v4, trend-decision.md v2, 039): 기준 학습 작업 접수(API 역할) → 기준값 행·v4 룰 세트 → 같은 키·tick에 ML 행과 규칙 행이 함께 있고
  //     (유일 키 = 키·tick·방법 가족), 판정 연결은 ML tick 그대로 + rules[], 구간 목록·상세는 규칙 이름·위험도, 운영 상태 시계열 집계는 규칙 행을 세지 않는다.
  const admin = await login(environment.SEED_ADMIN_EMAIL, environment.SEED_ADMIN_PASSWORD);
  const statBefore = (await api.query(TREND_STATUS_SQL, [new Date(T0 - MINUTE), new Date(Date.now() + MINUTE), [trendVersion]])).rows[0].stats;
  const adminCall = (route, init) => request(base, route, admin, init);
  const ruleSnapshot = id();
  await pool.query(`INSERT INTO data_snapshots(id,source_id,status,observation_cutoff_at,selection_spec,split_spec,schema_version,created_by_actor_id,created_at,ready_at)
    VALUES($1,$2,'ready',clock_timestamp(),'{}','{}','process-v1','trend-fixture',clock_timestamp(),clock_timestamp())`, [ruleSnapshot, sourceId]);
  assert.equal((await request(base, '/api/rule-set/trend-references/jobs', user, { method: 'POST', body: JSON.stringify({ snapshotId: ruleSnapshot }) })).status, 403);
  const enqueued = await adminCall('/api/rule-set/trend-references/jobs', { method: 'POST', body: JSON.stringify({ snapshotId: ruleSnapshot, lookbackMinutes: 15 }) });
  assert.equal(enqueued.status, 201, JSON.stringify(enqueued.body));
  const refJob = enqueued.body;
  assert.deepEqual([refJob.kind, refJob.inputSpec], ['trend_rule_reference',
    { kind: 'trend_rule_reference', snapshotId: ruleSnapshot, sourceId, lookbackMinutes: 15, alertBudgetPerDay: 6 }]);
  assert.equal(Number((await pool.query(`SELECT count(*) AS n FROM powercode_queue.training_jobs WHERE payload->>'jobId'=$1`, [refJob.id])).rows[0].n), 1);
  assert.equal((await adminCall('/api/rule-set/trend-references/jobs', { method: 'POST', body: JSON.stringify({ snapshotId: id() }) })).body.code, 'snapshot_not_ready');
  const referenceId = id();
  const recommendation = { policy: 'trend-rule-alert-budget-v1', alertBudgetPerDay: 6, threshold: 4.2,
    percentiles: [{ name: 'p95', value: 2.1, tuningEpisodesPerDay: 120, heldOutEpisodesPerDay: 110 }, { name: 'p99', value: 3.0, tuningEpisodesPerDay: 50, heldOutEpisodesPerDay: 60 }] };
  const trainer = new pg.Pool({ connectionString: url });
  try {
    const writer = await trainer.connect();
    try {
      await writer.query('SET ROLE powercode_trainer');
      await writer.query(`INSERT INTO ops_trend_rule_references(id,source_id,job_id,snapshot_id,lookback_minutes,format_version,document,document_sha256)
        VALUES($1,$2,$3,$4,15,'trend-rule-reference-v1',$5::jsonb,$6)`, [referenceId, sourceId, refJob.id, ruleSnapshot,
        JSON.stringify({ recommendation, keyReference: {} }), sha('fixture')]);
      await assert.rejects(writer.query(`UPDATE ops_trend_rule_references SET lookback_minutes=30 WHERE id=$1`, [referenceId]), /permission denied|immutable/);
    } finally { writer.release(); }
  } finally { await trainer.end(); }
  await assert.rejects(pool.query(`UPDATE ops_trend_rule_references SET lookback_minutes=30 WHERE id=$1`, [referenceId]), /immutable|cannot/i, 'reference rows are immutable');
  const reference = await adminCall(`/api/rule-set/trend-references/${referenceId}`);
  assert.deepEqual([reference.status, reference.body.lookbackMinutes, reference.body.recommendation.threshold, reference.body.jobId], [200, 15, 4.2, refJob.id]);
  assert.ok(!('keyReference' in reference.body));
  assert.equal((await adminCall(`/api/rule-set/trend-references/${id()}`)).body.code, 'trend_reference_not_found');
  // 룰 세트 v4 저장(API, 실제 저장 경로): 지금 규칙 그대로 + 창 규칙 1개.
  const currentSet = (await adminCall('/api/rule-set')).body;
  const asSoft = ({ id: softId, name, field, operator, threshold, severity, enabled, scope }) => ({ id: softId, name, field, operator, threshold, severity, enabled, scope });
  const saved = await adminCall('/api/rule-set', { method: 'PUT', body: JSON.stringify({ expectedRevision: currentSet.revision,
    hardRules: currentSet.hardRules.map(({ id: hardId, enabled, severity }) => ({ id: hardId, enabled, severity })), softRules: currentSet.softRules.map(asSoft),
    relationRules: currentSet.relationRules.map(({ id: relId, kind, scope, from, to, match, severity, enabled }) => ({ id: relId, kind, scope, from, to, match, severity, enabled })),
    protocolRules: currentSet.protocolRules.map(({ id: protoId, interfaceId, paths, severity, enabled }) => ({ id: protoId, interfaceId, paths: paths.map(({ channels }) => ({ channels })), severity, enabled })),
    trendRules: [{ id: null, clientRef: 't', kind: 'robust_z', name: '창 변화 시험', threshold: 4.2, severity: 'critical', enabled: true, referenceId }] }) });
  assert.equal(saved.status, 200, JSON.stringify(saved.body));
  const ruleId = saved.body.changes.find((change) => change.type === 'trend_rule_added').id;
  assert.match(ruleId, /^soft:trend_robust_z-[0-9a-f]{8}$/);
  const ruleRevision = saved.body.revision;
  const stored = (await adminCall('/api/rule-set')).body;
  assert.deepEqual([stored.contentHashVersion, stored.trendRules.map((rule) => [rule.id, rule.threshold, rule.referenceId, rule.lookbackMinutes]), stored.counts.trendRuleEnabled],
    [4, [[ruleId, 4.2, referenceId, 15]], 1]);
  const ruleCode = `SOFT_${ruleId.slice('soft:'.length).toUpperCase().replace(/-/g, '_')}`;
  const ruleEvidence = { ...evidence(40), rule: { kind: 'robust_z', maxAbsZ: 6.5, threshold: 4.2, exceeded: [{ feature: 'arrivals_w', z: 6.5 }] } };
  const { rows: [ruleEpisode] } = await pool.query(`INSERT INTO run_trend_episodes(source_id,adapter_type,process_id,method_id,model_version_id,rule_set_revision,reference_id,severity,
      lookback_minutes,opened_at,first_tick_at,last_anomalous_tick_at,status,anomalous_ticks,max_score)
    VALUES($1,'HTTP','P01',$2,NULL,$3,$4,'critical',$5,$6,$7,$7,'open',1,6.5) RETURNING id::text AS id`,
  [sourceId, ruleId, ruleRevision, referenceId, W, new Date(tick(40).getTime() + 125_000), tick(40)]);
  // 같은 키에 ML 열린 구간(E.open)과 규칙 열린 구간이 함께 열린다(열린 구간 유일 = 키·방법 가족).
  const ruleDecide = (minutes, values = {}) => pool.query(`INSERT INTO run_trend_decisions(source_id,adapter_type,process_id,tick_at,lookback_minutes,method_id,
      model_version_id,frame,active_model_set_revision,rule_set_revision,reference_id,status,anomalous,code,score,threshold,direction,episode_id,evidence,decided_at)
    VALUES($1,'HTTP','P01',$2,$3,$4,$5,'trend',$6,$7,$8,'succeeded',true,$9,6.5,4.2,'higher_is_anomaly',$10,$11::jsonb,$12)`,
  [sourceId, tick(minutes), W, values.methodId ?? ruleId, values.version ?? null, values.activeRevision ?? null, values.ruleRevision === undefined ? ruleRevision : values.ruleRevision,
    values.reference === undefined ? referenceId : values.reference, values.code ?? ruleCode, ruleEpisode.id, JSON.stringify(ruleEvidence), new Date(tick(minutes).getTime() + 121_500)]);
  await ruleDecide(40);
  // 종류별 CHECK: 규칙 행에 모델 버전, 기준값 없음, ML 코드 → 거절. 같은 키·tick·규칙 두 번째 행 → 유일 키 위반.
  const { rows: [{ rev: activeRevision }] } = await pool.query('SELECT max(revision) AS rev FROM ops_active_model_set_revisions');
  await assert.rejects(ruleDecide(41, { version: trendVersion, activeRevision }), /run_trend_decisions_kind_check/);
  await assert.rejects(ruleDecide(41, { reference: null }), /run_trend_decisions_kind_check/);
  await assert.rejects(ruleDecide(41, { code: 'ML_TREND_IFOREST' }), /run_trend_decisions_kind_check/);
  await assert.rejects(ruleDecide(40, { methodId: 'ml:trend-iforest', version: trendVersion, activeRevision, ruleRevision: null, reference: null, code: 'ML_TREND_IFOREST' }),
    /run_trend_decisions_key/, 'ML family already has a row at this key and tick (D.normal tick 40)');
  await assert.rejects(ruleDecide(40), /run_trend_decisions_key/);
  await assert.rejects(pool.query(`INSERT INTO run_trend_episodes(source_id,adapter_type,process_id,method_id,rule_set_revision,reference_id,severity,lookback_minutes,first_tick_at,
      last_anomalous_tick_at,status,anomalous_ticks,max_score) VALUES($1,'HTTP','P01',$2,$3,$4,'critical',$5,$6,$6,'open',1,5)`, [sourceId, ruleId, ruleRevision, referenceId, W, tick(41)]),
  /run_trend_episodes_open_idx/);
  await assert.rejects(pool.query(`INSERT INTO run_trend_episodes(source_id,adapter_type,process_id,method_id,model_version_id,lookback_minutes,first_tick_at,
      last_anomalous_tick_at,status,anomalous_ticks,max_score) VALUES($1,'HTTP','P09',$2,$3,$4,$5,$5,'open',1,5)`, [sourceId, ruleId, trendVersion, W, tick(41)]),
  /run_trend_episodes_kind_check/);
  // 판정 연결: ML tick(0.4)은 그대로, 규칙 행은 rules[]로(이름·evidence.rule·구간).
  const linked = await ok(`/api/analysis/decisions/${D.normal}/trend`);
  assert.deepEqual([linked.state, linked.tick.score, linked.tick.methodId], ['decided', 0.4, 'ml:trend-iforest']);
  assert.equal(linked.rules.length, 1);
  assert.deepEqual([linked.rules[0].methodName, linked.rules[0].tick.methodId, linked.rules[0].tick.code, linked.rules[0].tick.referenceId, linked.rules[0].tick.evidence.rule.exceeded],
    ['창 변화 시험', ruleId, ruleCode, referenceId, [{ feature: 'arrivals_w', z: 6.5 }]]);
  assert.deepEqual([linked.rules[0].episode.id, linked.rules[0].episode.methodName, linked.rules[0].episode.severity], [ruleEpisode.id, '창 변화 시험', 'critical']);
  // 구간 목록·상세: 규칙 구간은 규칙 이름·위험도, 상세 tick은 같은 규칙 행만(ML 행 tick 40은 빠진다).
  const listed = (await ok('/api/analysis/trend-episodes')).items.find((item) => item.id === ruleEpisode.id);
  assert.deepEqual([listed.methodId, listed.methodName, listed.severity, listed.ruleSetRevision, listed.referenceId], [ruleId, '창 변화 시험', 'critical', Number(ruleRevision), referenceId]);
  const ruleDetail = await ok(`/api/analysis/trend-episodes/${ruleEpisode.id}`);
  assert.deepEqual(ruleDetail.ticks.map((t) => [t.tickAt, t.methodId, t.score]), [[micros(40), ruleId, 6.5]]);
  const mlDetail = await ok(`/api/analysis/trend-episodes/${E.open}`);
  assert.ok(mlDetail.ticks.every((t) => t.methodId === 'ml:trend-iforest'), 'ML episode detail leaves rule rows out');
  // 운영 상태 시계열 집계는 모델 버전으로 거르므로 규칙 행을 세지 않는다(6절 값 그대로).
  const statAfter = (await api.query(TREND_STATUS_SQL, [new Date(T0 - MINUTE), new Date(Date.now() + MINUTE), [trendVersion]])).rows[0].stats;
  assert.deepEqual(statAfter, statBefore, 'rule rows are not counted as trend model runs');
  // 시계열 알림: 규칙 구간도 시계열 알림과 같은 경로(위험도 거름 없음, 관리자 읽기 모델 직접 호출).
  const ruleNotes = await readNotifications(api, adminActor, adminSettings, { view: 'all', limit: 50, cursor: null, jobs: false, trend: true });
  assert.ok(ruleNotes.items.some((item) => item.key === `trend:${ruleEpisode.id}`), 'rule episode notification');

  console.log('trend API integration passed: list, detail (range edges), decision link, notifications (job + trend read rows), method status with an active trend model, SSE trend events, API role, window rules (039)');
} finally {
  // Windows: API 프로세스가 끝나기 전에 임시 폴더를 지우면 EBUSY가 나고 그 오류가 앞선 단언 실패를 가린다. 종료를 기다린 뒤 지운다.
  if (child && child.exitCode === null) {
    const exited = new Promise((resolve) => child.once('exit', resolve));
    child.kill();
    await exited;
  }
  await pool.end();
  await api.end();
  await rm(temporary, { recursive: true, force: true, maxRetries: 5, retryDelay: 200 });
}
