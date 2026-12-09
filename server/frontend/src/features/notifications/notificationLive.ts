import type { NotificationItem, NotificationList, UnreadCount } from "./notificationsApi";

export const NOTIFICATION_REFRESH_MS = 10_000;
export const NOTIFICATION_RESUME_MS = 250;
export type NotificationConnection = "connecting" | "connected" | "reconnecting" | "offline" | "paused";
export type NotificationBanner = { riskRaised: boolean };
export type NotificationLiveState = {
  connection: NotificationConnection;
  lastCheckedAt: number | null;
  refreshing: boolean;
  refreshFailed: boolean;
  banner: NotificationBanner | null;
};
export const initialNotificationLiveState = (): NotificationLiveState => ({
  connection: "connecting", lastCheckedAt: null, refreshing: false, refreshFailed: false, banner: null,
});

type Subscription = {
  after: string;
  onEvent(event: unknown, id: string): void;
  /** 새 시계열 이상 구간 신호(순번 없음). */
  onTrend?(event: unknown): void;
  onOpen(): void;
  onDisconnect(error: string | null): void;
};
type TimerHandle = ReturnType<typeof setTimeout> | number;
export type RefreshMode = "full" | "reconcile";
type Options = {
  after: string;
  read(signal: AbortSignal): Promise<NotificationList>;
  /**
   * 조회 성공 뒤 배지·목록 맞추기. full = 배지·목록 전체 다시 조회(새 판정 이벤트·복귀·수동 확인·작업 완료).
   * reconcile = 이 응답과 경계·미확인 수가 다른 배지·목록만 다시 조회(첫 기준 조회·설정 변경 뒤·화면 이동).
   */
  invalidate(snapshot: NotificationList, mode: RefreshMode): void;
  /** 화면 이동으로 시작한 조회가 실패했을 때(기준이 이미 있을 때만, 조회 한 번에 한 번): 비교할 기준이 없으므로 배지·목록을 다시 조회한다. */
  navigationFailed?(): void;
  subscribe(subscriber: Subscription): () => void;
  publish(state: NotificationLiveState): void;
  current(): boolean;
  visible(): boolean;
  online(): boolean;
  now?: () => number;
  setTimer?: (call: () => void, delay: number) => TimerHandle;
  clearTimer?: (timer: TimerHandle) => void;
};

type Boundary = { seq: bigint; jobAt: string | null; trendAt?: string | null; settings: string };
const boundaryOf = (snapshot: NotificationList): Boundary => ({
  seq: BigInt(snapshot.latestSeq), jobAt: snapshot.latestJobAt, trendAt: snapshot.latestTrendAt, settings: JSON.stringify(snapshot.settings),
});

/** 초기 이력·설정 변경·근거 추가는 새 알림으로 표시하지 않는다. 개수 대신 서버 알림 경계를 비교한다. */
export const isNewNotification = (item: NotificationItem, previous: Boundary) => {
  if (!item.unread) return false;
  if (item.type === "job") return previous.jobAt === null || item.notifiedAt > previous.jobAt;
  // 시계열 항목: 판정 순번이 아니라 구간 열린 시각으로 판단(작업 항목과 같은 방식).
  if (item.type === "trend") return previous.trendAt === null || previous.trendAt === undefined || item.notifiedAt > previous.trendAt;
  if (BigInt(item.seq) <= previous.seq) return false;
  if (item.type === "protocol") return item.protocol.resolution === null;
  return item.reason === "opened" || item.reason === "risk_raised";
};

type UnreadState = Pick<UnreadCount, "latestSeq" | "latestJobAt" | "latestTrendAt" | "unreadCount">;
/**
 * 배지·목록 응답이 기준 목록 응답과 같은 상태인지: 최신 순번·작업·시계열 경계와 미확인 수(배지·목록 모두 서버가 같은 계산으로 낸다).
 * 같으면 그 사이 새 알림·읽음 변화가 없으므로 그 배지·목록을 다시 조회하지 않는다.
 */
export const sameUnreadState = (cached: UnreadState | undefined, list: UnreadState) =>
  cached !== undefined && cached.latestSeq === list.latestSeq && cached.latestJobAt === list.latestJobAt &&
  cached.latestTrendAt === list.latestTrendAt && cached.unreadCount === list.unreadCount;

/** 기존 SSE를 재사용하고 초기·복귀·이벤트 때만 조회한다. 숨김·오프라인·이전 계정의 응답은 채택하지 않는다. */
export function createNotificationMonitor(options: Options) {
  const now = options.now ?? Date.now;
  const setTimer: NonNullable<Options["setTimer"]> = options.setTimer ?? ((call, delay) => setTimeout(call, delay));
  const clearTimer: NonNullable<Options["clearTimer"]> = options.clearTimer ?? ((handle) => clearTimeout(handle));
  let state = initialNotificationLiveState();
  let stopped = false;
  let cursor = options.after;
  let boundary: Boundary | null = null;
  let unsubscribe: (() => void) | undefined;
  let streamGeneration = 0;
  let hasOpened = false;
  let timer: TimerHandle | undefined;
  let due = Infinity;
  let request: AbortController | null = null;
  let pending = false;
  // 전체 다시 조회를 원한 요청(이벤트·복귀·수동 확인)이 아직 반영되지 않았는지. 맞추기(reconcile) 요청은 이 값을 바꾸지 않는다.
  let wantFull = false;
  // 화면 이동(reconcile())이 요청했고 아직 조회로 반영되지 않았는지. 실패하면 그 이동에서 배지·목록을 다시 조회한다.
  let wantNavigation = false;
  const valid = () => !stopped && options.current();
  const active = () => valid() && options.online() && options.visible();
  const update = (patch: Partial<NotificationLiveState>) => {
    if (!valid()) return;
    state = { ...state, ...patch };
    options.publish(state);
  };
  const cancelTimer = () => {
    if (timer !== undefined) clearTimer(timer);
    timer = undefined;
    due = Infinity;
  };
  const cancelRead = () => {
    const old = request;
    request = null;
    old?.abort();
  };
  const schedule = (delay: number, full = true) => {
    if (!active()) return;
    if (full) wantFull = true;
    if (timer !== undefined && due <= now() + delay) return;
    cancelTimer();
    due = now() + delay;
    timer = setTimer(() => {
      timer = undefined;
      due = Infinity;
      refresh("reconcile");
    }, delay);
  };
  const refresh = (requested: RefreshMode = "full") => {
    if (requested === "full") wantFull = true;
    if (!active()) { pending = true; return; }
    cancelTimer();
    if (request) { pending = true; return; }
    pending = false;
    const full = wantFull;
    wantFull = false;
    const navigation = wantNavigation;
    wantNavigation = false;
    const controller = new AbortController();
    request = controller;
    update({ refreshing: true });
    const accepted = () => active() && request === controller && !controller.signal.aborted;
    void Promise.resolve().then(() => {
      if (!accepted()) return null;
      return options.read(controller.signal);
    }).then((snapshot) => {
      if (!snapshot || !accepted()) return;
      const next = boundaryOf(snapshot);
      // 이전 응답으로 경계가 되돌아가 같은 알림이 다시 표시되지 않게 한다.
      if (boundary && next.seq < boundary.seq) throw new Error("notification_snapshot_behind");
      const policyChanged = boundary !== null && next.settings !== boundary.settings;
      // 첫 조회(기준 잡기)는 방금 받은 배지·목록과 비교만 한다. 맞추기 조회라도 설정이 바뀐 것을 발견하면 전체를 다시 조회한다.
      const mode: RefreshMode = boundary !== null && (full || policyChanged) ? "full" : "reconcile";
      const candidates = boundary && !policyChanged
        ? snapshot.items.filter((item) => isNewNotification(item, boundary!)) : [];
      boundary = next;
      const banner = candidates.length ? {
        riskRaised: candidates.some((item) => item.type !== "job" && item.type !== "protocol" && item.reason === "risk_raised"),
      } : policyChanged || snapshot.unreadCount === 0 ? null : state.banner;
      update({ lastCheckedAt: now(), refreshFailed: false, banner });
      options.invalidate(snapshot, mode);
    }).catch(() => {
      // 전체 다시 조회가 실패하면 그 뜻을 남겨 다음 조회(이동·복귀·이벤트)가 전체로 간다.
      if (full) wantFull = true;
      if (navigation && boundary !== null && accepted()) options.navigationFailed?.();
      // 외부 오류 원문·접속 주소를 표시하지 않는다. 실패해도 마지막 성공 시각은 유지한다.
      if (accepted()) update({ refreshFailed: true });
    }).finally(() => {
      if (request !== controller) return;
      request = null;
      update({ refreshing: false });
      if (pending && active()) schedule(NOTIFICATION_RESUME_MS, false);
    });
  };
  const detach = () => {
    streamGeneration += 1;
    const stop = unsubscribe;
    unsubscribe = undefined;
    stop?.();
  };
  const attach = () => {
    if (!active() || unsubscribe) return;
    update({ connection: "connecting" });
    const generation = ++streamGeneration;
    const live = () => active() && generation === streamGeneration;
    unsubscribe = options.subscribe({
      after: cursor,
      onEvent: (_event, id) => {
        if (!live()) return;
        if (BigInt(id) > BigInt(cursor)) cursor = id;
        schedule(NOTIFICATION_REFRESH_MS);
      },
      // 새 시계열 구간: 판정 이벤트처럼 모아 보지 않고 곧 다시 읽는다(드묾).
      onTrend: () => {
        if (live()) schedule(NOTIFICATION_RESUME_MS);
      },
      onOpen: () => {
        if (!live()) return;
        update({ connection: "connected" });
        if (hasOpened) schedule(NOTIFICATION_RESUME_MS);
        hasOpened = true;
      },
      onDisconnect: () => {
        if (live()) update({ connection: "reconnecting" });
      },
    });
  };
  const resume = () => {
    if (!valid()) return;
    if (!options.online() || !options.visible()) {
      cancelTimer();
      cancelRead();
      detach();
      pending = true;
      update({ connection: options.online() ? "paused" : "offline", refreshing: false });
      return;
    }
    attach();
    schedule(NOTIFICATION_RESUME_MS);
  };
  return {
    start() { resume(); },
    resume,
    /** 전체 다시 조회(수동 확인·작업 완료). */
    refresh: () => refresh("full"),
    /** 화면 이동: 기준 목록 한 번 읽고 다른 배지·목록만 다시 조회. */
    reconcile: () => {
      wantNavigation = true;
      refresh("reconcile");
    },
    /** 설정 변경 후 새 목록을 조용히 기준으로 고정하고, 과거 이력을 다시 알리지 않는다. */
    reset() {
      boundary = null;
      cancelRead();
      update({ banner: null, refreshing: false });
      refresh();
    },
    dismiss() { update({ banner: null }); },
    stop() {
      stopped = true;
      cancelTimer();
      cancelRead();
      detach();
    },
  };
}

export type NotificationMonitor = ReturnType<typeof createNotificationMonitor>;
