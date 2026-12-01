// 로그인 시도 제한(contracts/auth.md "로그인 시도 제한") 단위 시험: 잠금 시점과 길이·성공 시 초기화·오래된 실패 버림·계정 구분·기억 상한. 시계는 가짜.
import assert from 'node:assert/strict';
import { test } from 'node:test';

const { createLoginThrottle, LOGIN_THROTTLE } = await import('../dist/services/loginThrottle.js');
const MIN = 60_000;
const setup = (options = {}) => {
  const clock = { at: 1_800_000_000_000 };
  const throttle = createLoginThrottle({ ...LOGIN_THROTTLE, ...options }, () => clock.at);
  return { clock, throttle, fail: (email, times = 1) => { let last = 0; for (let i = 0; i < times; i += 1) last = throttle.recordFailure(email); return last; } };
};

test('defaults: 5 failures, 15 minute window, 1 minute lock doubling to a 15 minute cap', () => {
  assert.deepEqual({ ...LOGIN_THROTTLE }, { maxFailures: 5, windowMs: 15 * MIN, baseLockMs: MIN, maxLockMs: 15 * MIN, maxTracked: 5000 });
});

test('the first four failures do not lock; the fifth locks for one minute', () => {
  const { clock, throttle, fail } = setup();
  assert.equal(throttle.retryAfterSeconds('a@example.test'), 0);
  for (let i = 1; i <= 4; i += 1) {
    assert.equal(fail('a@example.test'), 0, `failure ${i}`);
    assert.equal(throttle.retryAfterSeconds('a@example.test'), 0, `failure ${i}`);
  }
  assert.equal(fail('a@example.test'), 60);
  assert.equal(throttle.retryAfterSeconds('a@example.test'), 60);
  clock.at += 59_001;
  assert.equal(throttle.retryAfterSeconds('a@example.test'), 1, 'remaining time rounds up');
  clock.at += 999;
  assert.equal(throttle.retryAfterSeconds('a@example.test'), 0, 'the lock ends exactly at its time');
});

test('each further failure doubles the lock: 1, 2, 4, 8, then 15 minutes at most', () => {
  const { clock, throttle, fail } = setup();
  fail('a@example.test', 4);
  const locks = [];
  for (let i = 0; i < 7; i += 1) {
    const locked = fail('a@example.test');
    locks.push(locked / 60);
    clock.at += locked * 1000;
    assert.equal(throttle.retryAfterSeconds('a@example.test'), 0);
  }
  assert.deepEqual(locks, [1, 2, 4, 8, 15, 15, 15]);
});

test('a success clears the count', () => {
  const { throttle, fail } = setup();
  fail('a@example.test', 4);
  throttle.recordSuccess('a@example.test');
  assert.equal(throttle.size(), 0);
  assert.equal(fail('a@example.test', 4), 0, 'four more failures after a success still do not lock');
  assert.equal(fail('a@example.test'), 60);
});

test('failures older than the window are dropped, but only once the lock has ended', () => {
  const { clock, throttle, fail } = setup();
  fail('a@example.test', 4);
  clock.at += 15 * MIN;
  assert.equal(fail('a@example.test'), 60, 'exactly at the window edge the earlier failures still count');
  clock.at += 15 * MIN + 1;
  assert.equal(throttle.retryAfterSeconds('a@example.test'), 0);
  assert.equal(throttle.size(), 0, 'reading an expired entry removes it');
  assert.equal(fail('a@example.test', 4), 0, 'counting starts again');

  const long = setup({ windowMs: MIN, baseLockMs: 10 * MIN });
  long.fail('b@example.test', 5);
  long.clock.at += 5 * MIN;
  assert.equal(long.throttle.retryAfterSeconds('b@example.test'), 300, 'a lock longer than the window is kept until it ends');
});

test('accounts are counted apart; the key ignores case and outer spaces, like account lookup', () => {
  const { throttle, fail } = setup();
  fail('Admin@Example.test', 2);
  fail('  admin@example.TEST  ', 2);
  assert.equal(fail('admin@example.test'), 60, 'the same account under different spellings');
  assert.equal(throttle.retryAfterSeconds('ADMIN@EXAMPLE.TEST'), 60);
  assert.equal(throttle.retryAfterSeconds('user@example.test'), 0, 'another account is not locked');
  assert.equal(fail('user@example.test', 4), 0);
  assert.equal(throttle.size(), 2);
});

test('unknown and very long emails are counted the same way, under a bounded key', () => {
  const { throttle, fail } = setup();
  const long = `${'x'.repeat(5000)}@example.test`;
  assert.equal(fail(long, 5), 60);
  assert.equal(throttle.retryAfterSeconds(`${'x'.repeat(320)}-different-tail`), 60, 'only the first 320 characters make the key');
  assert.equal(throttle.size(), 1);
});

test('the number of remembered accounts is bounded; locked accounts are the last to go', () => {
  const { clock, throttle, fail } = setup({ maxTracked: 3 });
  fail('locked@example.test', 5);
  fail('old@example.test');
  fail('new@example.test');
  assert.equal(throttle.size(), 3);
  fail('flood-1@example.test');
  assert.equal(throttle.size(), 3);
  assert.equal(throttle.retryAfterSeconds('locked@example.test'), 60, 'a flood of other emails does not release a lock');
  assert.equal(fail('old@example.test', 4), 0, 'the oldest unlocked entry was dropped, so its count started over');

  // 기한이 지난 것부터 치운다.
  clock.at += 16 * MIN;
  fail('later@example.test');
  assert.equal(throttle.size(), 1);

  // 모두 잠겨 있어 치울 것이 없으면 가장 오래된 잠금을 내준다(상한은 지킨다).
  const full = setup({ maxTracked: 2 });
  full.fail('a@example.test', 5);
  full.fail('b@example.test', 5);
  full.fail('c@example.test');
  assert.equal(full.throttle.size(), 2);
  assert.equal(full.throttle.retryAfterSeconds('a@example.test'), 0);
  assert.equal(full.throttle.retryAfterSeconds('b@example.test'), 60);
});
