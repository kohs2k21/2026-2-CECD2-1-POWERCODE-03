/**
 * 로그인 시도 제한(contracts/auth.md "로그인 시도 제한" 절). 계정(정규화 email)마다 틀린 로그인을 세어 잠근다.
 * - 실패 maxFailures번째부터 잠금: 1분 → 2분 → 4분 → 8분 → 15분(상한). 잠긴 동안은 맞는 비밀번호도 받지 않는다(429).
 * - 성공하면 지운다. 마지막 실패 뒤 windowMs 동안 실패가 없고 잠금도 끝났으면 지운다(오래된 실패는 세지 않음).
 * - 없는 계정도 똑같이 센다(잠금 여부로 계정이 있는지 알 수 없게).
 * - IP가 아니라 계정 기준이다: 요청이 프록시를 거쳐 들어와 실제 접속 주소를 믿을 수 없다.
 * - API 프로세스 메모리에만 둔다(다시 시작하면 비워짐, 프로세스가 여럿이면 프로세스마다 따로 센다).
 * - 기억하는 계정 수는 maxTracked로 막는다. 넘치면 기한 지난 것 → 잠기지 않은 것 → 오래된 순으로 지운다(없는 email을 쏟아부어 잠금을 밀어내기 어렵게).
 */
export const LOGIN_THROTTLE = { maxFailures: 5, windowMs: 15 * 60_000, baseLockMs: 60_000, maxLockMs: 15 * 60_000, maxTracked: 5000 } as const;
export type LoginThrottleOptions = { maxFailures: number; windowMs: number; baseLockMs: number; maxLockMs: number; maxTracked: number };
type Entry = { failures: number; lastFailureAt: number; lockedUntil: number };

export type LoginThrottle = {
  /** 지금 잠겨 있으면 남은 초(올림), 아니면 0. */
  retryAfterSeconds(email: string): number;
  /** 실패 1번을 센다. 이번 실패로 잠겼으면 잠긴 초, 아니면 0. 로그인 처리는 비밀번호 확인 전에 부르고 맞으면 recordSuccess로 지운다. */
  recordFailure(email: string): number;
  recordSuccess(email: string): void;
  size(): number;
};

export function createLoginThrottle(options: LoginThrottleOptions = LOGIN_THROTTLE, now: () => number = Date.now): LoginThrottle {
  // Map은 넣은 순서를 지킨다: 실패할 때마다 다시 넣어 최근 것이 뒤에 오게 한다.
  const entries = new Map<string, Entry>();
  const keyOf = (email: string) => email.trim().toLowerCase().slice(0, 320);
  const expired = (entry: Entry, at: number) => entry.lockedUntil <= at && at - entry.lastFailureAt > options.windowMs;
  const current = (key: string, at: number) => {
    const entry = entries.get(key);
    if (entry && expired(entry, at)) { entries.delete(key); return undefined; }
    return entry;
  };
  const makeRoom = (at: number) => {
    if (entries.size < options.maxTracked) return;
    for (const [key, entry] of entries) if (expired(entry, at)) entries.delete(key);
    for (const [key, entry] of entries) {
      if (entries.size < options.maxTracked) return;
      if (entry.lockedUntil <= at) entries.delete(key);
    }
    for (const key of entries.keys()) {
      if (entries.size < options.maxTracked) return;
      entries.delete(key);
    }
  };
  const seconds = (ms: number) => Math.max(0, Math.ceil(ms / 1000));
  return {
    retryAfterSeconds(email) {
      const at = now();
      const entry = current(keyOf(email), at);
      return entry ? seconds(entry.lockedUntil - at) : 0;
    },
    recordFailure(email) {
      const at = now();
      const key = keyOf(email);
      const previous = current(key, at);
      if (!previous) makeRoom(at);
      const failures = (previous?.failures ?? 0) + 1;
      const over = failures - options.maxFailures;
      const lockMs = over < 0 ? 0 : Math.min(options.baseLockMs * 2 ** Math.min(over, 30), options.maxLockMs);
      entries.delete(key);
      entries.set(key, { failures, lastFailureAt: at, lockedUntil: lockMs ? at + lockMs : 0 });
      return seconds(lockMs);
    },
    recordSuccess(email) { entries.delete(keyOf(email)); },
    size: () => entries.size,
  };
}

/** API 프로세스 하나가 쓰는 제한기. */
export const loginThrottle = createLoginThrottle();
