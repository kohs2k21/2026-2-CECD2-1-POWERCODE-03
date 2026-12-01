// ESB 알림 서비스 워커(contracts/push-alerts.md "서비스 워커" 절): 푸시를 OS 알림으로 보이고, 알림을 누르면 그 화면을 연다. 캐시·오프라인 없음.
// 주소는 모두 자기 범위(registration.scope, 예: https://aihub.inzent.com/dongguk/) 기준으로 푼다 — 서버가 보낸 url은 앱 경로 뒤 상대 주소다.
const FALLBACK_PATH = "notifications";

self.addEventListener("install", () => { self.skipWaiting(); });
self.addEventListener("activate", (event) => { event.waitUntil(self.clients.claim()); });

self.addEventListener("push", (event) => {
  let data = {};
  try { data = event.data ? event.data.json() : {}; } catch { data = {}; }
  if (typeof data !== "object" || data === null) data = {};
  const scope = self.registration.scope;
  const text = (value) => (typeof value === "string" && value ? value : null);
  const tag = text(data.tag);
  // iOS는 푸시를 받으면 반드시 알림을 보여야 한다(내용을 못 읽어도 기본 문구로 보인다).
  event.waitUntil(self.registration.showNotification(text(data.title) ?? "ESB 알림", {
    body: text(data.body) ?? "새 알림이 있습니다",
    icon: new URL("icons/icon-192.png", scope).href,
    badge: new URL("icons/icon-192.png", scope).href,
    ...(tag ? { tag, renotify: true } : {}),
    data: { url: text(data.url) ?? FALLBACK_PATH },
  }));
});

self.addEventListener("notificationclick", (event) => {
  event.notification.close();
  const scope = self.registration.scope;
  const fallback = new URL(FALLBACK_PATH, scope).href;
  let target = fallback;
  try {
    const url = new URL(String(event.notification.data?.url ?? FALLBACK_PATH), scope).href;
    // 앱 범위 밖 주소는 열지 않는다.
    if (url.startsWith(scope)) target = url;
  } catch { /* fallback */ }
  event.waitUntil((async () => {
    const windows = await self.clients.matchAll({ type: "window", includeUncontrolled: true });
    const open = windows.find((client) => client.url.startsWith(scope));
    if (open) {
      try {
        await open.focus();
        await open.navigate(target);
        return;
      } catch { /* 아래에서 새 창 */ }
    }
    await self.clients.openWindow(target);
  })());
});
