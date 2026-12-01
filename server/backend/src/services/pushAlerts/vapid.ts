import crypto from 'node:crypto';
import fs from 'node:fs';
import path from 'node:path';

/**
 * 푸시 서명 키(VAPID, RFC 8292 — contracts/push-alerts.md "서명 키" 절). P-256 키 한 쌍: 공개 키는 브라우저가 구독할 때 쓰고(화면에 내려감),
 * 비밀 키는 푸시 서비스로 보내는 요청에 서명한다. 키가 바뀌면 그 전 구독은 모두 못 쓰게 된다(화면이 새 키로 다시 구독).
 * - 키 출처(앞이 이김): 환경 변수 PUSH_VAPID_PUBLIC_KEY + PUSH_VAPID_PRIVATE_KEY(둘 다, base64url) → 키 파일(PUSH_VAPID_KEY_FILE, 기본 = API 데이터 폴더
 *   `dirname(USER_DATA_PATH)/push-vapid.json`). 파일이 없으면 처음 필요할 때 한 번 만든다(secretBox.ts 키 파일과 같은 원자적 생성: 임시 파일 0600 → linkSync).
 * - 값은 응답·오류·로그에 넣지 않는다(공개 키만 `/api/push/public-key`로 나간다). 키 파일은 users.json과 함께 백업한다.
 */
export type VapidKeys = { publicKey: string; privateKey: string };
export type VapidSource = {
  /** create=false: 있으면 읽기만. create=true: 없으면 만든다. 쓸 수 없으면 null(코드는 warn으로 한 번). */
  load(create: boolean): VapidKeys | null;
};
const B64URL = /^[A-Za-z0-9_-]+$/;

/** 공개 키 65바이트(비압축 점)·비밀 키 32바이트이고 서로 짝인지. */
export function validVapidKeys(value: unknown): value is VapidKeys {
  if (typeof value !== 'object' || value === null) return false;
  const { publicKey, privateKey } = value as Record<string, unknown>;
  if (typeof publicKey !== 'string' || typeof privateKey !== 'string' || !B64URL.test(publicKey) || !B64URL.test(privateKey)) return false;
  const pub = Buffer.from(publicKey, 'base64url');
  const priv = Buffer.from(privateKey, 'base64url');
  if (pub.length !== 65 || pub[0] !== 4 || priv.length !== 32) return false;
  try {
    const ecdh = crypto.createECDH('prime256v1');
    ecdh.setPrivateKey(priv);
    return ecdh.getPublicKey().equals(pub);
  } catch {
    return false;
  }
}

export function generateVapidKeys(): VapidKeys {
  const ecdh = crypto.createECDH('prime256v1');
  ecdh.generateKeys();
  // 비밀 키 앞자리가 0이면 짧게 나오므로 32바이트로 채운다.
  const priv = Buffer.concat([Buffer.alloc(32), ecdh.getPrivateKey()]).subarray(-32);
  return { publicKey: ecdh.getPublicKey().toString('base64url'), privateKey: priv.toString('base64url') };
}

export type VapidSourceOptions = { envPublic?: string | undefined; envPrivate?: string | undefined; filePath: string; warn?: (code: string) => void };

export function createVapidSource({ envPublic, envPrivate, filePath, warn = () => {} }: VapidSourceOptions): VapidSource {
  let cached: VapidKeys | null = null;
  let warned: string | null = null;
  const fail = (code: string) => { if (warned !== code) { warned = code; warn(code); } return null; };
  const read = (): VapidKeys | null | undefined => {
    let text: string;
    try { text = fs.readFileSync(filePath, 'utf8'); } catch (error) {
      const code = (error as NodeJS.ErrnoException).code;
      if (code === 'ENOENT' || code === 'ENOTDIR') return undefined;
      return fail('push_vapid_key_unavailable');
    }
    let parsed: unknown;
    try { parsed = JSON.parse(text); } catch { return fail('push_vapid_key_invalid'); }
    if (!validVapidKeys(parsed)) return fail('push_vapid_key_invalid');
    return { publicKey: parsed.publicKey, privateKey: parsed.privateKey };
  };
  return {
    load(create) {
      if (cached) return cached;
      const pub = envPublic?.trim();
      const priv = envPrivate?.trim();
      if (pub || priv) {
        const keys = { publicKey: pub ?? '', privateKey: priv ?? '' };
        if (!validVapidKeys(keys)) return fail('push_vapid_key_invalid');
        return (cached = keys);
      }
      const existing = read();
      if (existing !== undefined) return existing === null ? null : (cached = existing);
      if (!create) return null;
      const keys = generateVapidKeys();
      const temporary = `${filePath}.${process.pid}.${crypto.randomBytes(6).toString('hex')}.tmp`;
      let linked = false;
      try {
        fs.mkdirSync(path.dirname(filePath), { recursive: true });
        const fd = fs.openSync(temporary, 'wx', 0o600);
        try { fs.writeFileSync(fd, `${JSON.stringify(keys)}\n`); fs.fsyncSync(fd); } finally { fs.closeSync(fd); }
        fs.linkSync(temporary, filePath);
        linked = true;
      } catch (error) {
        if ((error as NodeJS.ErrnoException).code !== 'EEXIST') return fail('push_vapid_key_unavailable');
      } finally {
        try { fs.unlinkSync(temporary); } catch { /* 없으면 그대로 */ }
      }
      if (!linked) { const other = read(); return other ? (cached = other) : null; }
      return (cached = keys);
    },
  };
}

/** API 기본 키 출처: 환경 변수 한 쌍 → PUSH_VAPID_KEY_FILE → API 데이터 폴더(USER_DATA_PATH와 같은 폴더)의 push-vapid.json. */
export function defaultVapidSource(warn?: (code: string) => void): VapidSource {
  const dataPath = path.resolve(process.env.USER_DATA_PATH?.trim() || path.join(process.cwd(), 'data', 'users.json'));
  const filePath = path.resolve(process.env.PUSH_VAPID_KEY_FILE?.trim() || path.join(path.dirname(dataPath), 'push-vapid.json'));
  return createVapidSource({ envPublic: process.env.PUSH_VAPID_PUBLIC_KEY, envPrivate: process.env.PUSH_VAPID_PRIVATE_KEY, filePath, warn });
}

/** 서명에 넣는 연락처(푸시 서비스 운영자가 문제를 알릴 곳): https 주소 또는 mailto 주소만. 아니면 null. */
export function normalizeSubject(value: string | null | undefined): string | null {
  const text = value?.trim();
  if (!text || text.length > 320 || /\s/.test(text)) return null;
  if (/^mailto:[^@\s<>]+@[^@\s<>]+\.[^@\s<>]+$/.test(text)) return text;
  try { const url = new URL(text); return url.protocol === 'https:' && url.hostname !== 'localhost' ? text : null; } catch { return null; }
}
