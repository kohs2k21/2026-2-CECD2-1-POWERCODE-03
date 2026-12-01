// 푸시 알림 단위 시험(DB·외부 연결 없음, 가짜 값만): 서명 키 만들기·검사·키 파일·환경 변수, 연락처 형식, 구독 값 검사(허용 호스트·키 길이),
// 알림 문구(메일 제목 형식), 실패 분류·재시도 판단. 실행 전 `npm run build`.
import assert from 'node:assert/strict';
import crypto from 'node:crypto';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { test } from 'node:test';

const { createVapidSource, generateVapidKeys, normalizeSubject, validVapidKeys } = await import('../dist/services/pushAlerts/vapid.js');
const { PushRequestError, allowedEndpoint, parseEndpointBody, parseSubscription } = await import('../dist/services/pushAlerts/subscriptions.js');
const { renderPush } = await import('../dist/services/pushAlerts/message.js');
const { PushSendError, classifyPushError } = await import('../dist/services/pushAlerts/sender.js');
const { MAX_ATTEMPTS, RETRY_DELAYS_MS, pushFailureOutcome } = await import('../dist/services/pushAlerts/outbox.js');

const temporary = fs.mkdtempSync(path.join(os.tmpdir(), 'powercode-push-unit-'));
test.after(() => fs.rmSync(temporary, { recursive: true, force: true }));
const keys = () => {
  const ecdh = crypto.createECDH('prime256v1');
  ecdh.generateKeys();
  return { p256dh: ecdh.getPublicKey().toString('base64url'), auth: crypto.randomBytes(16).toString('base64url') };
};

test('signing keys: generated pair is valid, mismatched or malformed pairs are not', () => {
  const pair = generateVapidKeys();
  assert.ok(validVapidKeys(pair));
  assert.deepEqual([Buffer.from(pair.publicKey, 'base64url').length, Buffer.from(pair.privateKey, 'base64url').length], [65, 32]);
  assert.equal(validVapidKeys({ publicKey: pair.publicKey, privateKey: generateVapidKeys().privateKey }), false, 'keys from different pairs');
  assert.equal(validVapidKeys({ publicKey: pair.publicKey }), false);
  assert.equal(validVapidKeys({ publicKey: 'AAAA', privateKey: 'AAAA' }), false);
  assert.equal(validVapidKeys(null), false);
});

test('signing key file: created once with 0600, reused, never created by a read', () => {
  const filePath = path.join(temporary, 'data', 'push-vapid.json');
  const warnings = [];
  assert.equal(createVapidSource({ filePath }).load(false), null, 'a read does not create the file');
  assert.equal(fs.existsSync(filePath), false);
  const created = createVapidSource({ filePath }).load(true);
  assert.ok(validVapidKeys(created));
  if (process.platform !== 'win32') assert.equal(fs.statSync(filePath).mode & 0o777, 0o600);
  assert.deepEqual(createVapidSource({ filePath }).load(true), created, 'the same key after a restart');
  assert.deepEqual(fs.readdirSync(path.dirname(filePath)), ['push-vapid.json'], 'no temporary file left');
  fs.writeFileSync(filePath, '{"publicKey":"x"}');
  assert.equal(createVapidSource({ filePath, warn: (code) => warnings.push(code) }).load(true), null, 'a broken file is not replaced');
  assert.deepEqual(warnings, ['push_vapid_key_invalid']);
  // 파일 아래 폴더처럼 만들 수 없는 곳.
  fs.writeFileSync(path.join(temporary, 'not-a-dir'), '');
  assert.equal(createVapidSource({ filePath: path.join(temporary, 'not-a-dir', 'k.json') }).load(true), null);
});

test('signing keys from the environment win over the file and must be a matching pair', () => {
  const pair = generateVapidKeys();
  const filePath = path.join(temporary, 'env', 'push-vapid.json');
  assert.deepEqual(createVapidSource({ envPublic: pair.publicKey, envPrivate: pair.privateKey, filePath }).load(true), pair);
  assert.equal(fs.existsSync(filePath), false, 'no file is written when the environment has the keys');
  const warnings = [];
  assert.equal(createVapidSource({ envPublic: pair.publicKey, filePath, warn: (code) => warnings.push(code) }).load(true), null, 'half a pair is an error, not a fallback');
  assert.deepEqual(warnings, ['push_vapid_key_invalid']);
});

test('contact subject: https or mailto only', () => {
  assert.equal(normalizeSubject(' mailto:ops@example.test '), 'mailto:ops@example.test');
  assert.equal(normalizeSubject('https://aihub.example.test/dongguk/'), 'https://aihub.example.test/dongguk/');
  for (const bad of [undefined, '', 'ops@example.test', 'http://example.test', 'https://localhost/x', 'mailto:ops example@test', 'mailto:<ops@example.test>']) {
    assert.equal(normalizeSubject(bad), null, String(bad));
  }
});

test('subscription endpoint: known push services over https only', () => {
  for (const ok of ['https://fcm.googleapis.com/fcm/send/abc', 'https://updates.push.services.mozilla.com/wpush/v2/abc', 'https://web.push.apple.com/abc',
    'https://wns2-by3p.notify.windows.com/w/?token=abc']) assert.equal(allowedEndpoint(ok), ok);
  for (const bad of ['http://fcm.googleapis.com/fcm/send/abc', 'https://fcm.googleapis.com.evil.example/x', 'https://evil.example/fcm.googleapis.com', 'https://127.0.0.1/x',
    'https://user:pw@fcm.googleapis.com/x', 'https://fcm.googleapis.com:8443/x', 'https://fcm.googleapis.com/', 'https://push.apple.com/x', `https://fcm.googleapis.com/${'a'.repeat(2100)}`,
    'not a url', 42, null]) assert.equal(allowedEndpoint(bad), null, String(bad).slice(0, 60));
});

test('subscription body: exact keys, key lengths, padded base64 normalized', () => {
  const k = keys();
  const endpoint = 'https://fcm.googleapis.com/fcm/send/abc';
  assert.deepEqual(parseSubscription({ endpoint, keys: k }), { endpoint, ...k });
  const padded = { p256dh: Buffer.from(k.p256dh, 'base64url').toString('base64'), auth: Buffer.from(k.auth, 'base64url').toString('base64') };
  assert.deepEqual(parseSubscription({ endpoint, keys: padded }), { endpoint, ...k });
  const rejects = (body, code) => assert.throws(() => parseSubscription(body), (e) => e instanceof PushRequestError && e.code === code && e.status === 400);
  rejects({ endpoint: 'https://internal.example.test/x', keys: k }, 'push_endpoint_not_allowed');
  rejects({ endpoint, keys: { ...k, auth: 'short' } }, 'invalid_push_subscription');
  rejects({ endpoint, keys: { ...k, p256dh: crypto.randomBytes(65).fill(2, 0, 1).toString('base64url') } }, 'invalid_push_subscription');
  rejects({ endpoint, keys: k, expirationTime: null }, 'invalid_push_subscription');
  rejects({ endpoint }, 'invalid_push_subscription');
  rejects([], 'invalid_push_subscription');
  assert.equal(parseEndpointBody({ endpoint }), endpoint);
  assert.throws(() => parseEndpointBody({ endpoint: '' }), (e) => e.code === 'invalid_push_subscription');
  assert.throws(() => parseEndpointBody({ endpoint, x: 1 }), (e) => e.code === 'invalid_push_subscription');
});

test('notification text reuses the mail subject format', () => {
  const incident = { type: 'incident', reason: 'opened', riskLevel: 'critical', incidentId: '11111111-1111-4111-8111-111111111111',
    criteria: { kind: 'response_code', value: '4905', longValue: false }, transactions: 1234, decisions: 12, startAt: null, startBasis: null, suppressed: { incident: 0, decision: 0 } };
  assert.deepEqual(renderPush(incident, '22222222-2222-4222-8222-222222222222'), { title: 'ESB 알림', body: '위험 · 사건 · 응답코드 4905\n새 사건 · 묶인 판정 12건 · 거래 1,234건',
    tag: 'esb-22222222-2222-4222-8222-222222222222', url: 'analysis/incidents/11111111-1111-4111-8111-111111111111' });
  const raised = renderPush({ ...incident, reason: 'risk_raised', riskLevel: 'warning', criteria: { kind: 'channel_id', value: null, longValue: true }, decisions: null, transactions: null,
    suppressed: { incident: 3, decision: 0 } }, null);
  assert.equal(raised.body, '주의 · 사건 · 채널 값 생략(긴 값) · 위험도 상승\n위험도 상승\n발송 제한으로 생략된 사건 3건이 있습니다.');
  assert.equal(raised.tag, `esb-${incident.incidentId}`);
  // 값의 줄바꿈·제어 문자는 한 줄로, 긴 값은 자른다.
  const noisy = renderPush({ ...incident, criteria: { kind: 'response_code', value: `E\n500\u0007${'x'.repeat(300)}`, longValue: false } }, null);
  assert.equal(noisy.body.split('\n').length, 2);
  assert.ok(noisy.body.split('\n')[0].length < 110);
  assert.deepEqual(renderPush({ type: 'test' }, null), { title: 'ESB 알림', body: '푸시 알림 시험입니다.', tag: 'esb-test', url: 'notifications' });
  assert.ok(Buffer.byteLength(JSON.stringify(noisy)) < 3000, 'fits a push payload');
});

test('send failures: gone, transient, permanent', () => {
  const of = (statusCode) => classifyPushError(Object.assign(new Error('Received unexpected response code'), { statusCode, body: 'secret body', endpoint: 'https://x' }));
  assert.deepEqual([of(410).code, of(410).gone, of(404).gone, of(410).httpStatus], ['push_subscription_gone', true, true, 410]);
  assert.deepEqual([of(429).transient, of(503).transient, of(503).code], [true, true, 'push_service_unavailable']);
  assert.deepEqual([of(403).code, of(401).code, of(413).code, of(400).code], ['push_vapid_rejected', 'push_vapid_rejected', 'push_payload_too_large', 'push_request_rejected']);
  assert.ok([of(403), of(413), of(400)].every((e) => !e.transient && !e.gone));
  assert.deepEqual([classifyPushError(Object.assign(new Error('x'), { code: 'ECONNRESET' })).code, classifyPushError(new Error('Socket timed out')).code],
    ['push_network_error', 'push_timeout']);
  assert.deepEqual([classifyPushError(new Error('boom')).code, classifyPushError(new Error('boom')).transient], ['push_send_failed', false]);
  assert.equal(of(500).message.includes('secret'), false, 'the service response is not kept');
  const known = new PushSendError('push_endpoint_not_allowed');
  assert.equal(classifyPushError(known), known);
});

test('retry plan: 1, 5, 15 minutes, then failed', () => {
  const transient = new PushSendError('push_service_unavailable', true, false, 503);
  assert.deepEqual([1, 2, 3].map((attempts) => pushFailureOutcome(transient, attempts).delayMs), [...RETRY_DELAYS_MS]);
  assert.deepEqual([pushFailureOutcome(transient, MAX_ATTEMPTS).status, pushFailureOutcome(new PushSendError('push_request_rejected'), 1).status], ['failed', 'failed']);
});
