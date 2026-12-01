import type { Pool } from 'pg';
import { safeCode, type Runner } from '../emailAlerts/runner.js';
import { prunePush, sendDuePush, type PushDeps } from './outbox.js';
import { runPushScan } from './scan.js';

/**
 * 푸시 알림 주기 작업(API 프로세스 안, contracts/push-alerts.md "주기 작업" 절). 10초마다: 감지(runPushScan) → 발송(sendDuePush), 하루 한 번 정리(prunePush).
 * 메일 알림 주기 작업과 따로 돈다(잠금 81743, 2). 회차는 겹치지 않는다. 실패는 코드 한 줄만 남긴다(같은 코드가 이어지면 다시 남기지 않음).
 */
export const PUSH_RUNNER_INTERVAL_MS = 10_000;
const PRUNE_EVERY_MS = 24 * 60 * 60_000;

export function startPushAlertRunner({ database, deps, intervalMs = PUSH_RUNNER_INTERVAL_MS, log = (line: string) => console.error(line) }:
  { database: () => Pool; deps: PushDeps; intervalMs?: number; log?: (line: string) => void }): Runner {
  let busy = false;
  let lastPrune = 0;
  let lastError: string | null = null;
  const report = (code: string | null) => {
    if (code === lastError) return;
    log(code === null ? '[push-alerts] tick recovered' : `[push-alerts] tick failed: ${code}`);
    lastError = code;
  };
  const tick = async () => {
    if (busy) return;
    busy = true;
    try {
      const pool = database();
      await runPushScan(pool, deps);
      const sent = await sendDuePush(pool, deps);
      if (Date.now() - lastPrune >= PRUNE_EVERY_MS) { await prunePush(pool); lastPrune = Date.now(); }
      report(sent.configured ? null : 'push_not_configured');
    } catch (error) {
      report(safeCode(error));
    } finally {
      busy = false;
    }
  };
  const timer = setInterval(() => { void tick(); }, intervalMs);
  timer.unref();
  const first = setTimeout(() => { void tick(); }, Math.min(5_000, intervalMs));
  first.unref();
  return { tick, stop: () => { clearInterval(timer); clearTimeout(first); } };
}
