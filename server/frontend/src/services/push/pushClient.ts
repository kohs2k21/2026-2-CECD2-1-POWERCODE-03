import { withBasePath } from "@/lib/basePath";
import { httpClient } from "@/services/api/client";

/**
 * 이 기기의 푸시 알림 켜기·끄기(contracts/push-alerts.md "화면" 절). 브라우저 구독(PushManager)과 서버 기록(`/api/push/*`)을 함께 다룬다.
 * - 서비스 워커는 앱 경로(/dongguk/ 등) 범위로 등록한다. https(또는 localhost)에서만 된다.
 * - 켜기: 알림 권한 → 서비스 워커 → 서버 공개 키로 구독 → 서버에 저장. 서버 저장이 실패하면 브라우저 구독도 되돌린다(켜진 것처럼 보이지 않게).
 * - 끄기·로그아웃: 서버 기록을 먼저 지우고 브라우저 구독을 끈다. 앱을 열 때는 이미 켠 기기의 서버 기록을 지금 계정·지금 서버 키에 맞춘다.
 * 실패를 성공으로 바꾸지 않는다(호출자가 코드로 보인다). 화면 밖(시험·지원하지 않는 브라우저)에서는 아무것도 하지 않는다.
 */
export type PushSupport = "supported" | "insecure" | "ios_needs_install" | "unsupported";
export type PushStatus = { support: PushSupport; permission: NotificationPermission; subscribed: boolean };
export type PushTestResult = { status: "sent" | "failed"; errorCode: string | null; httpStatus: number | null };

export class PushClientError extends Error {
  readonly code: string;
  constructor(code: string) {
    super(code);
    this.name = "PushClientError";
    this.code = code;
  }
}

type PushWindow = Window & { Notification?: typeof Notification; PushManager?: unknown; navigator: Navigator & { standalone?: boolean } };
const pushWindow = (): PushWindow | null => {
  const candidate = (globalThis as { window?: PushWindow }).window;
  return candidate && candidate.navigator ? candidate : null;
};
const workerUrl = () => withBasePath("/sw.js");
const workerScope = () => withBasePath("/");

/** iPhone·iPad(iPadOS는 Mac으로 보이므로 터치 수로 가린다). */
const isIos = (navigator: Navigator) =>
  /iPad|iPhone|iPod/.test(navigator.userAgent ?? "") || (navigator.platform === "MacIntel" && (navigator.maxTouchPoints ?? 0) > 1);
const isStandalone = (target: PushWindow) =>
  target.navigator.standalone === true || (typeof target.matchMedia === "function" && target.matchMedia("(display-mode: standalone)").matches);

export function pushSupport(): PushSupport {
  const target = pushWindow();
  if (!target) return "unsupported";
  if (target.isSecureContext === false) return "insecure";
  if ("serviceWorker" in target.navigator && target.PushManager && target.Notification) return "supported";
  // iOS는 홈 화면에 추가한 앱에서만 푸시를 쓸 수 있다(Safari 탭에는 PushManager가 없다).
  return isIos(target.navigator) && !isStandalone(target) ? "ios_needs_install" : "unsupported";
}

const decodeKey = (value: string) => {
  const base64 = value.replace(/-/g, "+").replace(/_/g, "/").padEnd(Math.ceil(value.length / 4) * 4, "=");
  return Uint8Array.from(atob(base64), (char) => char.charCodeAt(0));
};
const sameKey = (current: ArrayBuffer | null | undefined, wanted: Uint8Array) => {
  if (!current) return false;
  const bytes = new Uint8Array(current);
  return bytes.length === wanted.length && bytes.every((byte, index) => byte === wanted[index]);
};
const bodyOf = (subscription: PushSubscription) => {
  const json = subscription.toJSON();
  return { endpoint: subscription.endpoint, keys: { p256dh: json.keys?.p256dh ?? "", auth: json.keys?.auth ?? "" } };
};

async function currentSubscription(target: PushWindow) {
  const registration = await target.navigator.serviceWorker.getRegistration(workerScope());
  const subscription = (await registration?.pushManager.getSubscription()) ?? null;
  return { registration: registration ?? null, subscription };
}

/** 서버 키로 구독한다. 다른 키로 된 구독이 남아 있으면(서버 키가 바뀜) 끄고 다시 구독한다. */
async function subscribeWith(registration: ServiceWorkerRegistration, publicKey: string) {
  const key = decodeKey(publicKey);
  const existing = await registration.pushManager.getSubscription();
  if (existing && sameKey(existing.options.applicationServerKey, key)) return existing;
  if (existing) await existing.unsubscribe();
  return registration.pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: key });
}

export async function readPushStatus(): Promise<PushStatus> {
  const support = pushSupport();
  const target = pushWindow();
  if (support !== "supported" || !target) return { support, permission: "default", subscribed: false };
  const permission = target.Notification!.permission;
  const { subscription } = await currentSubscription(target);
  return { support, permission, subscribed: permission === "granted" && subscription !== null };
}

export async function enablePush(): Promise<PushStatus> {
  const target = pushWindow();
  if (pushSupport() !== "supported" || !target) throw new PushClientError("push_unsupported");
  // 권한 요청은 누른 동작 안에서 가장 먼저 한다(그 전에 기다림이 있으면 Safari가 거부한다).
  const permission = await target.Notification!.requestPermission();
  if (permission !== "granted") throw new PushClientError(permission === "denied" ? "push_permission_denied" : "push_permission_dismissed");
  const registration = await target.navigator.serviceWorker.register(workerUrl(), { scope: workerScope() });
  await target.navigator.serviceWorker.ready;
  const { publicKey } = await httpClient.get<{ publicKey: string }>("/api/push/public-key");
  const subscription = await subscribeWith(registration, publicKey);
  try {
    await httpClient.put("/api/push/subscription", bodyOf(subscription));
  } catch (error) {
    await subscription.unsubscribe().catch(() => {});
    throw error;
  }
  return readPushStatus();
}

export async function disablePush(): Promise<PushStatus> {
  const target = pushWindow();
  if (pushSupport() === "supported" && target) {
    const { subscription } = await currentSubscription(target);
    if (subscription) {
      await httpClient.delete("/api/push/subscription", { endpoint: subscription.endpoint });
      await subscription.unsubscribe();
    }
  }
  return readPushStatus();
}

/** 앱을 열 때: 이미 켠 기기면 서버 기록을 지금 계정·지금 서버 키에 맞춘다. 켜지 않은 기기는 건드리지 않는다(권한도 묻지 않는다). */
export async function syncPush(): Promise<void> {
  const target = pushWindow();
  if (pushSupport() !== "supported" || !target || target.Notification!.permission !== "granted") return;
  const { registration, subscription } = await currentSubscription(target);
  if (!registration || !subscription) return;
  void registration.update().catch(() => {});
  const { publicKey } = await httpClient.get<{ publicKey: string }>("/api/push/public-key");
  await httpClient.put("/api/push/subscription", bodyOf(await subscribeWith(registration, publicKey)));
}

/** 로그아웃: 그 계정 토큰으로 서버 기록을 지우고 브라우저 구독을 끈다. 실패해도 로그아웃을 막지 않는다(남은 기록은 다음 계정이 켜거나 구독이 없어질 때 정리된다). */
export async function releasePush(token: string): Promise<void> {
  try {
    const target = pushWindow();
    if (pushSupport() !== "supported" || !target) return;
    const { subscription } = await currentSubscription(target);
    if (!subscription) return;
    await httpClient
      .delete("/api/push/subscription", { endpoint: subscription.endpoint }, { includeAuth: false, headers: { Authorization: "Bearer " + token } })
      .catch(() => {});
    await subscription.unsubscribe();
  } catch {
    // 로그아웃은 그대로 진행한다.
  }
}

export async function sendTestPush(): Promise<PushTestResult> {
  const target = pushWindow();
  const subscription = pushSupport() === "supported" && target ? (await currentSubscription(target)).subscription : null;
  if (!subscription) throw new PushClientError("push_not_subscribed");
  return httpClient.post<PushTestResult>("/api/push/test", { endpoint: subscription.endpoint });
}
