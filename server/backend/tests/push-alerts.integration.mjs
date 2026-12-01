// 푸시 알림(contracts/push-alerts.md) 통합 시험: 실제 PostgreSQL(새 QA DB qa_push_alerts*, 001~037 적용) + API 역할(powercode_api) + 가짜 전송.
// 실제 푸시 서비스·외부 연결 없음(전송은 시험이 주입한 가짜). 라우터는 시험 프로세스 안 Express 앱에 붙인다(인증은 실제 미들웨어).
// 확인: 로그인 필요·일반 사용자도 사용, 서명 키 파일(0600)·공개 키, 구독 값 검사(허용 호스트·키 길이)·다시 켜기·계정 바뀜, 처음 회차는 지난 판정 제외,
// 켠 기기 없으면 경계만 이동, 사건 묶음 경계 대기, 계정별 위험도 하한·계정별 새 사건/위험도 상승, 구성원 증가 무발송, 알림 내용(문구·주소·tag·긴급도·topic),
// 구독 없어짐(410) 삭제, 일시 실패 재시도, 시간당 제한·생략 수, 없어진 계정 기기 삭제, 만료, 멈춘 발송 다시, 시험 발송(남의 기기 404·간격 429), 끄기.
// 실행 전 `npm run build`.
import assert from 'node:assert/strict';
import crypto from 'node:crypto';
import fs from 'node:fs';
import { mkdtemp, readFile, rm } from 'node:fs/promises';
import os from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import pg from 'pg';
import { fixtureWriters } from './analysis-fixture.mjs';

const url = process.env.PIPELINE_TEST_DATABASE_URL;
if (!url) throw new Error('PIPELINE_TEST_DATABASE_URL is required');
const parsed = new URL(url);
if (!['localhost', '127.0.0.1'].includes(parsed.hostname) || !/^\/qa_push_alerts[a-z_0-9]*$/.test(parsed.pathname)) {
  throw new Error('Only a local qa_push_alerts database is permitted');
}
const here = path.dirname(fileURLToPath(import.meta.url));
const temporary = await mkdtemp(path.join(os.tmpdir(), 'powercode-push-alerts-'));
// 모듈을 읽기 전에: 작업 폴더를 임시 폴더로(dotenv가 저장소의 .env를 읽지 않게), 인증·계정 저장은 임시 값.
process.chdir(temporary);
Object.assign(process.env, {
  NODE_ENV: 'test', JWT_SECRET: 'qa-push-alerts-local-only-secret', USER_DATA_PATH: path.join(temporary, 'users.json'),
  SEED_ADMIN_EMAIL: 'push-admin@example.test', SEED_ADMIN_PASSWORD: 'qa-push-admin-local-only',
  SEED_USER_EMAIL: 'push-user@example.test', SEED_USER_PASSWORD: 'qa-push-user-local-only',
});
for (const name of ['PUSH_VAPID_PUBLIC_KEY', 'PUSH_VAPID_PRIVATE_KEY', 'PUSH_VAPID_SUBJECT', 'PUSH_VAPID_KEY_FILE']) delete process.env[name];
const { default: express } = await import('express');
const { default: authRoutes } = await import('../dist/routes/authRoutes.js');
const { createPushAlertRouter, defaultPushSubject } = await import('../dist/routes/pushAlertRoutes.js');
const { runPushScan } = await import('../dist/services/pushAlerts/scan.js');
const { sendDuePush, prunePush, MAX_ATTEMPTS } = await import('../dist/services/pushAlerts/outbox.js');
const { createVapidSource, validVapidKeys } = await import('../dist/services/pushAlerts/vapid.js');
const { UserRepository } = await import('../dist/repository/userRepository.js');

const pool = new pg.Pool({ connectionString: url });
const apiUrl = new URL(url);
apiUrl.searchParams.set('options', '-c role=powercode_api');
const api = new pg.Pool({ connectionString: apiUrl.toString() });
const id = () => crypto.randomUUID();
const sha = (value) => crypto.createHash('sha256').update(value).digest('hex');
const v4 = ({ level = 'critical', grade = 'anomaly', anomalous = true } = {}) => ({
  schemaVersion: 4, anomalous,
  composite: { status: 'complete', anomalous, grade, basisMethods: [],
    risk: anomalous ? { policy: 'risk-max-v1', status: level ? 'rated' : 'unrated', level, determinedBy: [], unratedMethods: [] }
      : { policy: 'risk-max-v1', status: 'not_applicable', level: null, determinedBy: [], unratedMethods: [] } },
});

// 가짜 전송: 보낸 알림을 기록하고, plan에 넣은 오류를 차례로 던진다.
const fake = { sent: [], plan: [] };
const sender = async (target, body, options, vapid) => {
  const step = fake.plan.shift();
  if (step) throw step;
  fake.sent.push({ target, notification: JSON.parse(body), options, vapid });
  return { httpStatus: 201 };
};
const keyFile = path.join(temporary, 'data', 'push-vapid.json');
const users = UserRepository.getInstance();
const deps = { sender, vapid: createVapidSource({ filePath: keyFile }), subject: () => defaultPushSubject(users), actorActive: async (actor) => (await users.getById(actor)) !== null };
// 기기 1대의 구독 값(실제 형식: P-256 공개 키 65바이트, auth 16바이트).
const device = (host = 'https://fcm.googleapis.com/fcm/send/') => {
  const ecdh = crypto.createECDH('prime256v1');
  ecdh.generateKeys();
  return { endpoint: `${host}${crypto.randomBytes(12).toString('hex')}`, keys: { p256dh: ecdh.getPublicKey().toString('base64url'), auth: crypto.randomBytes(16).toString('base64url') } };
};
let server;

try {
  await pool.query(await readFile(path.join(here, '../../infra/scripts/database-roles.sql'), 'utf8'));
  assert.equal(Number((await pool.query('SELECT count(*) AS n FROM run_decision_events')).rows[0].n), 0, 'use a new qa_push_alerts database');
  assert.equal((await api.query('SELECT current_user AS u')).rows[0].u, 'powercode_api');

  // 앱: 푸시 알림 라우터(가짜 전송) + 로그인.
  const app = express();
  app.use('/api/push', createPushAlertRouter({ database: () => api, deps }));
  app.use(express.json());
  app.use('/api/auth', authRoutes);
  server = await new Promise((resolve) => { const s = app.listen(0, '127.0.0.1', () => resolve(s)); });
  const base = `http://127.0.0.1:${server.address().port}`;
  const login = async (email, password) => (await (await fetch(`${base}/api/auth/login`, { method: 'POST', headers: { 'content-type': 'application/json' },
    body: JSON.stringify({ email, password }) })).json());
  const adminLogin = await login(process.env.SEED_ADMIN_EMAIL, process.env.SEED_ADMIN_PASSWORD);
  const userLogin = await login(process.env.SEED_USER_EMAIL, process.env.SEED_USER_PASSWORD);
  const admin = adminLogin.token, user = userLogin.token;
  assert.ok(admin && user, 'seeded accounts log in');
  const adminId = (await users.getByEmail(process.env.SEED_ADMIN_EMAIL)).id;
  const userId = (await users.getByEmail(process.env.SEED_USER_EMAIL)).id;
  const call = async (method, route, token, body) => {
    const headers = token ? { Authorization: `Bearer ${token}` } : {};
    if (body !== undefined) headers['content-type'] = 'application/json';
    const response = await fetch(`${base}${route}`, { method, headers, body: body === undefined ? undefined : typeof body === 'string' ? body : JSON.stringify(body) });
    const text = await response.text();
    let json = null;
    try { json = JSON.parse(text); } catch { /* not JSON */ }
    return { status: response.status, body: json, text };
  };
  const code = async (method, route, status, expected, body, token = admin) => {
    const r = await call(method, route, token, body);
    assert.deepEqual([r.status, r.body?.code], [status, expected], `${method} ${route} ${r.text}`);
    return r;
  };
  const subscriptions = async () => (await pool.query('SELECT id,actor_id,endpoint,last_sent_at FROM ops_push_subscriptions ORDER BY created_at,id')).rows;

  // 1) 로그인 필요, 일반 사용자도 사용. 공개 키는 처음 요청 때 키 파일을 만들고 같은 값을 준다.
  for (const [method, route] of [['GET', '/api/push/public-key'], ['PUT', '/api/push/subscription'], ['DELETE', '/api/push/subscription'], ['POST', '/api/push/test']]) {
    await code(method, route, 401, 'authentication_required', undefined, null);
  }
  assert.equal(fs.existsSync(keyFile), false, 'no key file before the first request');
  const key = await call('GET', '/api/push/public-key', user);
  assert.equal(key.status, 200, key.text);
  assert.equal(Buffer.from(key.body.publicKey, 'base64url').length, 65);
  assert.ok(validVapidKeys(JSON.parse(fs.readFileSync(keyFile, 'utf8'))), 'key file holds a matching pair');
  if (process.platform !== 'win32') assert.equal(fs.statSync(keyFile).mode & 0o777, 0o600);
  assert.equal(key.text.includes(JSON.parse(fs.readFileSync(keyFile, 'utf8')).privateKey), false, 'private key never leaves');
  assert.equal((await call('GET', '/api/push/public-key', admin)).body.publicKey, key.body.publicKey);
  assert.equal(createVapidSource({ filePath: keyFile }).load(false).publicKey, key.body.publicKey, 'a restart reads the same key');
  await code('GET', '/api/push/public-key?x=1', 400, 'unknown_push_filter');
  console.log('PASS auth, signing key file, public key');

  // 2) 구독 값 검사·저장.
  const A1 = device(), A2 = device('https://web.push.apple.com/'), U1 = device('https://updates.push.services.mozilla.com/wpush/v2/');
  await code('PUT', '/api/push/subscription', 400, 'push_endpoint_not_allowed', { ...A1, endpoint: 'https://internal.example.test/push/1' });
  await code('PUT', '/api/push/subscription', 400, 'push_endpoint_not_allowed', { ...A1, endpoint: A1.endpoint.replace('https:', 'http:') });
  await code('PUT', '/api/push/subscription', 400, 'push_endpoint_not_allowed', { ...A1, endpoint: 'https://fcm.googleapis.com.evil.example/fcm/send/x' });
  await code('PUT', '/api/push/subscription', 400, 'invalid_push_subscription', { endpoint: A1.endpoint, keys: { p256dh: 'AAAA', auth: A1.keys.auth } });
  await code('PUT', '/api/push/subscription', 400, 'invalid_push_subscription', { endpoint: A1.endpoint, keys: A1.keys, extra: 1 });
  await code('PUT', '/api/push/subscription', 400, 'invalid_json', '{"endpoint":');
  assert.equal((await subscriptions()).length, 0, 'rejected requests store nothing');
  const savedA1 = await call('PUT', '/api/push/subscription', admin, A1);
  assert.equal(savedA1.status, 200, savedA1.text);
  // 브라우저가 패딩 있는 base64를 줘도 같은 값으로 저장한다. 다시 켜면 같은 행.
  const again = await call('PUT', '/api/push/subscription', admin, { endpoint: A1.endpoint,
    keys: { p256dh: Buffer.from(A1.keys.p256dh, 'base64url').toString('base64'), auth: Buffer.from(A1.keys.auth, 'base64url').toString('base64') } });
  assert.deepEqual([again.status, again.body.id], [200, savedA1.body.id]);
  assert.deepEqual((await pool.query('SELECT p256dh,auth FROM ops_push_subscriptions')).rows, [{ p256dh: A1.keys.p256dh, auth: A1.keys.auth }]);
  assert.deepEqual((await subscriptions()).map((s) => s.actor_id), [adminId]);
  console.log('PASS subscription validation, idempotent save');

  // 3) 시험 데이터 쓰기 도구(메일 알림 통합 시험과 같은 모양).
  const client = await pool.connect();
  const out = { decisions: {}, jobs: {} };
  const sourceId = id(), config = id();
  await client.query(`INSERT INTO ops_sources(id,dataset_key,display_name,ingestion_method,schema_version,clock_basis,field_catalog,created_at)
    VALUES($1,$2,$2,'switchable-input','arrival-snapshot-v1','{"status":"unknown"}','{"layers":["T","P","M","B"]}',clock_timestamp())`, [sourceId, `push-${sourceId}`]);
  await client.query(`INSERT INTO ml_config_versions(id,source_id,configuration_spec,explanation_spec,content_hash,created_by_actor_id,created_at)
    VALUES($1,$2,'{}','{}',$3,'push-fixture',clock_timestamp())`, [config, sourceId, sha(config)]);
  const w = fixtureWriters(client, sourceId, config, out);
  let serial = 0;
  const decision = async (level = 'critical', minutes = 5) => { serial += 1; return w.legacyDecision(`d${serial}`, minutes, 'complete', v4({ level })); };
  const seqOf = async (decisionId) => (await pool.query('SELECT id::text AS n FROM run_decision_events WHERE decision_id=$1', [decisionId])).rows[0].n;
  const incidentRun = async ({ incidents = [], members = [], cursorTo }) => {
    const run = id();
    await client.query('BEGIN');
    for (const i of incidents) {
      await client.query(`INSERT INTO run_incidents(id,source_id,criteria,criteria_version,group_key,time_basis,opened_at,continues_from,added_by_run)
        VALUES($1,$2,'{"gapSeconds":300}','incident-gap-v1',$3,'decided_at',clock_timestamp()-interval '5 minutes',NULL,$4)`, [i.id, sourceId, i.groupKey ?? 'response_code:E500', run]);
    }
    for (const [incidentId, decisionId] of members) {
      await client.query(`INSERT INTO run_incident_members(decision_id,incident_id,occurred_at,occurred_basis,added_by_run) VALUES($1,$2,clock_timestamp(),'decided_at',$3)`,
        [decisionId, incidentId, run]);
    }
    await client.query(`INSERT INTO run_incident_runs(id,source_id,criteria_version,cursor_from,cursor_to,added_members,opened_incidents,merged_incidents,started_at)
      VALUES($1,$2,'incident-gap-v1',0,$3,$4,$5,0,clock_timestamp())`, [run, sourceId, cursorTo, members.length, incidents.length]);
    await client.query('COMMIT');
  };
  /** 사건 1개 + 구성원 판정 1개를 만들고 묶음 경계까지 옮긴다. */
  const openIncident = async (level, groupKey) => {
    const d = await decision(level), incident = id();
    await incidentRun({ incidents: [{ id: incident, groupKey }], members: [[incident, d]], cursorTo: await seqOf(d) });
    return incident;
  };
  const addMember = async (incident, level) => { const d = await decision(level); await incidentRun({ members: [[incident, d]], cursorTo: await seqOf(d) }); };
  const latest = async () => (await pool.query('SELECT coalesce(max(id),0)::text AS n FROM run_decision_events')).rows[0].n;
  const deliveries = async () => (await pool.query(`SELECT d.id,d.kind,d.reason,d.risk_rank,d.actor_id,d.subscription_id,d.status,d.attempts,d.error_code,d.http_status,d.payload,a.alert_key
    FROM ops_push_deliveries d LEFT JOIN ops_push_alerts a ON a.id=d.alert_id ORDER BY d.created_at,d.actor_id,d.id`)).rows;
  const scan = (options) => runPushScan(api, deps, options);
  const send = () => sendDuePush(api, deps);

  try {
    // 4) 처음 회차 = 지금부터(지난 사건은 보내지 않음). 켠 기기가 없으면 경계만 옮긴다.
    await openIncident('critical', 'response_code:OLD');
    const armed = await scan();
    assert.deepEqual([armed.status, armed.processedThrough], ['armed', await latest()]);
    assert.equal((await scan()).queued, 0);
    await pool.query('DELETE FROM ops_push_subscriptions');
    await openIncident('critical', 'response_code:NOBODY');
    const idle = await scan();
    assert.deepEqual([idle.status, idle.processedThrough, idle.queued], ['idle', await latest(), 0]);
    assert.equal((await pool.query('SELECT count(*)::int AS n FROM ops_push_alerts')).rows[0].n, 0, 'nothing is judged while no device is on');
    console.log('PASS first tick arms at the newest event, idle without devices');

    // 5) 관리자 2대(하한 기본 = 참고), 일반 사용자 1대(하한 위험). 사건 묶음 경계 전이면 기다린다.
    for (const d of [A1, A2]) assert.equal((await call('PUT', '/api/push/subscription', admin, d)).status, 200);
    assert.equal((await call('PUT', '/api/push/subscription', user, U1)).status, 200);
    await pool.query(`INSERT INTO ops_user_notification_settings(actor_id,decision_basis,min_risk_level,include_unrated) VALUES($1,'interim','critical',false)`, [userId]);
    const pending = await decision('warning');
    const waiting = await scan();
    assert.deepEqual([waiting.waiting, waiting.queued], [true, 0], 'membership not decided yet → wait');
    const I1 = id();
    await incidentRun({ incidents: [{ id: I1, groupKey: 'response_code:4905' }], members: [[I1, pending]], cursorTo: await seqOf(pending) });
    // 주의 사건: 관리자 기기 2대만(계정 1명 = 1건으로 센다).
    const first = await scan();
    assert.deepEqual([first.queued, first.suppressed], [1, 0]);
    let rows = await deliveries();
    assert.deepEqual(rows.map((r) => [r.kind, r.reason, r.risk_rank, r.actor_id, r.status, r.alert_key]),
      [['incident', 'opened', 2, adminId, 'queued', `incident:${I1}`], ['incident', 'opened', 2, adminId, 'queued', `incident:${I1}`]]);
    assert.equal((await scan()).queued, 0, 'a second scan queues nothing');
    let summary = await send();
    assert.deepEqual([summary.configured, summary.sent, summary.failed], [true, 2, 0]);
    const note = fake.sent[0];
    assert.deepEqual(note.notification, { title: 'ESB 알림', body: '주의 · 사건 · 응답코드 4905\n새 사건 · 묶인 판정 1건 · 거래 1건',
      tag: `esb-${(await pool.query('SELECT id FROM ops_push_alerts')).rows[0].id}`, url: `analysis/incidents/${I1}` });
    assert.deepEqual([note.options.urgency, note.options.ttlSeconds, /^[0-9a-f]{32}$/.test(note.options.topic)], ['normal', 3600, true]);
    assert.deepEqual([note.vapid.subject, note.vapid.publicKey], [`mailto:${process.env.SEED_ADMIN_EMAIL}`, key.body.publicKey]);
    assert.deepEqual(new Set(fake.sent.map((s) => s.target.endpoint)), new Set([A1.endpoint, A2.endpoint]));
    assert.equal(/TX-/.test(JSON.stringify(fake.sent)), false, 'no transaction ids in a push');
    assert.ok((await subscriptions()).filter((s) => s.actor_id === adminId).every((s) => s.last_sent_at !== null));
    console.log('PASS boundary wait, per-account risk floor, notification content');

    // 6) 구성원 증가만으로는 보내지 않는다. 위험으로 오르면: 관리자 = 위험도 상승, 일반 사용자 = 처음 받으므로 새 사건.
    await addMember(I1, 'warning');
    assert.equal((await scan()).queued, 0, 'growth sends nothing');
    fake.sent.length = 0;
    await addMember(I1, 'critical');
    assert.equal((await scan()).queued, 2);
    rows = (await deliveries()).filter((r) => r.risk_rank === 3);
    assert.deepEqual(rows.map((r) => [r.actor_id === adminId ? 'admin' : 'user', r.reason]).sort(), [['admin', 'risk_raised'], ['admin', 'risk_raised'], ['user', 'opened']]);
    summary = await send();
    assert.equal(summary.sent, 3);
    const raised = fake.sent.find((s) => s.target.endpoint === A1.endpoint), opened = fake.sent.find((s) => s.target.endpoint === U1.endpoint);
    assert.equal(raised.notification.body, '위험 · 사건 · 응답코드 4905 · 위험도 상승\n위험도 상승 · 묶인 판정 3건 · 거래 3건');
    assert.equal(opened.notification.body, '위험 · 사건 · 응답코드 4905\n새 사건 · 묶인 판정 3건 · 거래 3건');
    assert.deepEqual([raised.options.urgency, raised.notification.tag], ['high', note.notification.tag], 'same tag replaces the earlier notification');
    console.log('PASS growth silent, risk raised per account');

    // 7) 구독이 없어짐(410) → 그 기기 삭제. 일시 실패(503) → 다시 시도 뒤 보냄.
    await openIncident('critical', 'channel_id:CH-9');
    assert.equal((await scan()).queued, 2);
    fake.sent.length = 0;
    const order = (await pool.query(`SELECT s.endpoint FROM ops_push_deliveries d JOIN ops_push_subscriptions s ON s.id=d.subscription_id
      WHERE d.status='queued' ORDER BY d.next_attempt_at,d.id`)).rows.map((r) => r.endpoint);
    fake.plan.push(Object.assign(new Error('gone'), { statusCode: 410 }), Object.assign(new Error('busy'), { statusCode: 503 }));
    summary = await send();
    assert.deepEqual([summary.gone, summary.retrying, summary.sent], [1, 1, 1]);
    assert.equal((await subscriptions()).some((s) => s.endpoint === order[0]), false, 'a gone subscription is removed');
    const retrying = (await deliveries()).find((r) => r.status === 'retrying');
    assert.deepEqual([retrying.error_code, retrying.http_status, retrying.attempts], ['push_service_unavailable', 503, 1]);
    assert.equal((await send()).sent, 0, 'not due yet');
    await pool.query(`UPDATE ops_push_deliveries SET next_attempt_at=clock_timestamp() WHERE status='retrying'`);
    assert.equal((await send()).sent, 1);
    assert.equal(fake.sent.at(-1).notification.body.startsWith('위험 · 사건 · 채널 CH-9'), true);
    assert.equal((await deliveries()).some((r) => r.status === 'queued' || r.status === 'retrying'), false);
    console.log('PASS gone subscription removed, transient failure retried');

    // 8) 시간당 제한(시험에서는 0건 = 이미 넘음): 생략으로 남기고, 다음 알림에 생략 수를 적는다.
    await openIncident('critical', 'response_code:LIMIT');
    const limited = await scan({ perHour: 0 });
    assert.deepEqual([limited.queued, limited.suppressed], [0, 2]);
    assert.equal((await deliveries()).filter((r) => r.status === 'suppressed').length, 2, 'one suppressed row per device');
    assert.equal((await send()).sent, 0, 'suppressed rows are not sent');
    await openIncident('critical', 'response_code:AFTER');
    assert.equal((await scan({ perHour: 1000 })).queued, 2);
    fake.sent.length = 0;
    await send();
    assert.ok(fake.sent.every((s) => s.notification.body.endsWith('발송 제한으로 생략된 사건 1건이 있습니다.')), fake.sent[0].notification.body);
    console.log('PASS hourly limit, suppressed count on the next push');

    // 9) 없어진 계정의 기기는 지운다. 기기가 다른 계정으로 넘어가면 앞 계정 앞으로 대기 중이던 발송은 지운다.
    const ghost = device();
    await pool.query(`INSERT INTO ops_push_subscriptions(id,actor_id,endpoint,p256dh,auth) VALUES($1,'deleted-account',$2,$3,$4)`, [id(), ghost.endpoint, ghost.keys.p256dh, ghost.keys.auth]);
    await openIncident('critical', 'response_code:MOVE');
    assert.equal((await scan({ perHour: 1000 })).queued, 2);
    assert.equal((await subscriptions()).some((s) => s.actor_id === 'deleted-account'), false, 'devices of a removed account are dropped');
    const before = (await deliveries()).filter((r) => r.status === 'queued');
    assert.equal(before.some((r) => r.actor_id === userId), true);
    assert.equal((await call('PUT', '/api/push/subscription', admin, U1)).status, 200);
    assert.deepEqual((await subscriptions()).find((s) => s.endpoint === U1.endpoint).actor_id, adminId);
    assert.equal((await deliveries()).some((r) => r.status === 'queued' && r.actor_id === userId), false, 'queued pushes of the previous account are dropped');
    await send();
    console.log('PASS removed account, device handed to another account');

    // 10) 만료(1시간 지난 대기 행은 보내지 않음), 보내는 중 멈춘 행은 다시.
    await openIncident('critical', 'response_code:LATE');
    assert.ok((await scan({ perHour: 1000 })).queued >= 1);
    await pool.query(`UPDATE ops_push_deliveries SET created_at=clock_timestamp()-interval '2 hours' WHERE status='queued'`);
    fake.sent.length = 0;
    summary = await send();
    assert.ok(summary.expired >= 1 && summary.sent === 0);
    assert.ok((await deliveries()).some((r) => r.error_code === 'push_expired' && r.status === 'failed'));
    await openIncident('critical', 'response_code:STUCK');
    await scan({ perHour: 1000 });
    await pool.query(`UPDATE ops_push_deliveries SET status='sending',attempts=1,lease_until=clock_timestamp()-interval '1 minute',next_attempt_at=NULL WHERE status='queued'`);
    summary = await send();
    assert.ok(summary.recovered >= 1 && summary.sent >= 1, JSON.stringify(summary));
    await pool.query(`UPDATE ops_push_deliveries SET status='sending',attempts=$1,lease_until=clock_timestamp()-interval '1 minute' WHERE id=(SELECT id FROM ops_push_deliveries WHERE status='sent' LIMIT 1)`, [MAX_ATTEMPTS]);
    await send();
    assert.ok((await deliveries()).some((r) => r.error_code === 'send_interrupted' && r.status === 'failed'), 'no attempts left → failed');
    console.log('PASS expiry, interrupted sends retried');

    // 11) 시험 발송: 내 기기만, 계정마다 10초에 1번, 결과 그대로.
    await code('POST', '/api/push/test', 404, 'push_subscription_not_found', { endpoint: A2.endpoint }, user);
    await code('POST', '/api/push/test', 400, 'invalid_push_subscription', { endpoint: '' });
    const mine = (await subscriptions()).find((s) => s.actor_id === adminId).endpoint;
    fake.sent.length = 0;
    const test = await call('POST', '/api/push/test', admin, { endpoint: mine });
    assert.deepEqual([test.status, test.body], [200, { status: 'sent', errorCode: null, httpStatus: 201 }]);
    assert.deepEqual(fake.sent[0].notification, { title: 'ESB 알림', body: '푸시 알림 시험입니다.', tag: 'esb-test', url: 'notifications' });
    await code('POST', '/api/push/test', 429, 'push_test_rate_limited', { endpoint: mine });
    await pool.query(`UPDATE ops_push_deliveries SET created_at=clock_timestamp()-interval '1 minute' WHERE kind='test'`);
    fake.plan.push(Object.assign(new Error('forbidden'), { statusCode: 403 }));
    const failed = await call('POST', '/api/push/test', admin, { endpoint: mine });
    assert.deepEqual(failed.body, { status: 'failed', errorCode: 'push_vapid_rejected', httpStatus: 403 }, 'a failed test is reported as failed');
    console.log('PASS test push');

    // 12) 끄기: 내 기기만 지워진다. 정리.
    await code('DELETE', '/api/push/subscription', 400, 'invalid_push_subscription', {});
    assert.deepEqual((await call('DELETE', '/api/push/subscription', user, { endpoint: mine })).body, { removed: 0 });
    assert.equal((await subscriptions()).some((s) => s.endpoint === mine), true, "another account's device stays");
    assert.deepEqual((await call('DELETE', '/api/push/subscription', admin, { endpoint: mine })).body, { removed: 1 });
    assert.equal((await subscriptions()).some((s) => s.endpoint === mine), false);
    await pool.query(`UPDATE ops_push_deliveries SET created_at=clock_timestamp()-interval '31 days'`);
    await pool.query(`UPDATE ops_push_alerts SET updated_at=clock_timestamp()-interval '31 days'`);
    const pruned = await prunePush(api);
    assert.ok(pruned.alerts >= 1);
    assert.deepEqual((await pool.query('SELECT (SELECT count(*)::int FROM ops_push_deliveries) AS d,(SELECT count(*)::int FROM ops_push_alerts) AS a,(SELECT count(*)::int FROM ops_push_alert_incidents) AS m')).rows[0],
      { d: 0, a: 0, m: 0 });
    // 다른 실행 역할은 푸시 표를 읽지 못한다.
    for (const role of ['powercode_detector', 'powercode_collector', 'powercode_trainer', 'powercode_llm']) {
      await client.query(`SET ROLE ${role}`);
      try { await assert.rejects(client.query('SELECT 1 FROM ops_push_subscriptions LIMIT 1'), (e) => e.code === '42501'); } finally { await client.query('RESET ROLE'); }
    }
    console.log('PASS turning off, prune, other roles denied');
  } finally {
    client.release();
  }
  console.log('push alerts integration passed');
} finally {
  await new Promise((resolve) => (server ? server.close(resolve) : resolve()));
  await Promise.all([pool.end(), api.end()]);
  await rm(temporary, { recursive: true, force: true });
}
