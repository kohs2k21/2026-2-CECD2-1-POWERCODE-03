/** 새 판정 이벤트 뒤 목록 다시 조회까지의 기다림: 한 번 오는 이벤트는 이만큼 뒤에 반영한다(연달아 오는 이벤트는 한 번으로 묶는다). */
export const LIVE_REFRESH_MS = 2_000;
/** 이벤트가 계속 오는 동안 다시 조회 시작 사이의 최소 간격(목록 조회가 무거워 겹치지 않게). */
export const LIVE_MIN_INTERVAL_MS = 5_000;
/** 정한 때에 직전 조회가 아직 진행 중이면 새로 시작하지 않고 이 간격으로 다시 확인한다. */
export const LIVE_BUSY_RECHECK_MS = 500;
/** 진행 중 조회를 기다리는 상한: 목록 조회는 운영 측정 약 3초라 그 5배를 넘으면 멈춘 것으로 보고 이전처럼 무효화해 다시 시작한다. */
export const LIVE_BUSY_MAX_WAIT_MS = 15_000;

type TimerHandle = ReturnType<typeof setTimeout> | number;
type Options = {
  /** 다시 조회(목록·상세 무효화). */
  run(): void;
  /** 목록 조회가 진행 중인지. 진행 중이면 끝날 때까지 새로 시작하지 않는다. */
  busy(): boolean;
  now?: () => number;
  setTimer?: (call: () => void, delay: number) => TimerHandle;
  clearTimer?: (timer: TimerHandle) => void;
};

/**
 * 판정 이벤트 → 목록 다시 조회 일정. 주기 조회는 없고 이벤트가 있을 때만 돈다.
 * - 예약이 없을 때 온 이벤트: max(2초, 직전 시작 + 5초 − 지금) 뒤에 한 번. 예약이 있는 동안 온 이벤트는 그 예약에 묶인다
 * - 정한 때에 목록 조회가 진행 중이면 시작하지 않고 0.5초마다 다시 확인한다(끝난 뒤 한 번, 진행 중 조회를 취소하지 않는다).
 *   15초를 넘게 기다리면 그대로 다시 조회한다(멈춘 조회 때문에 새 판정이 영영 반영되지 않는 일을 막음)
 * - 다시 조회 시작 뒤 온 이벤트는 다음 예약으로 넘어가므로 새 판정이 빠지지 않는다
 */
export function createLiveRefresh(options: Options) {
  const now = options.now ?? Date.now;
  const setTimer: NonNullable<Options["setTimer"]> = options.setTimer ?? ((call, delay) => setTimeout(call, delay));
  const clearTimer: NonNullable<Options["clearTimer"]> = options.clearTimer ?? ((handle) => clearTimeout(handle));
  let timer: TimerHandle | undefined;
  let lastStart = -Infinity;
  let waitingSince: number | null = null;
  let stopped = false;
  const fire = () => {
    timer = undefined;
    if (stopped) return;
    if (options.busy()) {
      waitingSince ??= now();
      const waited = now() - waitingSince;
      // 시계가 뒤로 간 경우(waited < 0)도 기다림을 끝낸다.
      if (waited >= 0 && waited < LIVE_BUSY_MAX_WAIT_MS) {
        timer = setTimer(fire, LIVE_BUSY_RECHECK_MS);
        return;
      }
    }
    waitingSince = null;
    lastStart = now();
    options.run();
  };
  return {
    event() {
      if (stopped || timer !== undefined) return;
      // 상한 5초: 시스템 시계가 뒤로 가도 예약이 5초보다 늦어지지 않는다.
      timer = setTimer(fire, Math.min(LIVE_MIN_INTERVAL_MS, Math.max(LIVE_REFRESH_MS, lastStart + LIVE_MIN_INTERVAL_MS - now())));
    },
    stop() {
      stopped = true;
      if (timer !== undefined) clearTimer(timer);
      timer = undefined;
    },
  };
}
