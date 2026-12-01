import { RISK_LABEL, clip, count, criteriaText, oneLine, suppressedLines, type DeliveryPayload } from '../emailAlerts/template.js';

/**
 * 푸시 알림 문구(contracts/push-alerts.md "알림 내용" 절). 메일 제목 형식을 그대로 쓴다(사용자 12/01): 첫 줄 = 메일 제목에서 `[ESB 알림]`을 뺀 것.
 * 넣는 사실: 위험도, 기준(종류·값), 사유(새 사건·위험도 상승), 묶인 판정·거래 수, 발송 제한으로 생략된 수. 넣지 않는 것: 원문 로그·BODY, 거래 ID, 오류 원문.
 * url은 앱 경로 뒤 상대 주소다 — 서비스 워커가 자기 범위(/dongguk/ 등) 기준으로 푼다(서버는 앱이 놓인 주소를 몰라도 된다).
 * tag가 같은 알림은 기기에서 앞 알림을 바꾼다(같은 사건의 위험도 상승이 새 사건 알림 위에 쌓이지 않음).
 */
export type PushNotification = { title: string; body: string; tag: string; url: string };
export const PUSH_TITLE = 'ESB 알림';
const TEST_BODY = '푸시 알림 시험입니다.';

export function renderPush(payload: DeliveryPayload, alertId: string | null): PushNotification {
  if (payload.type === 'test') return { title: PUSH_TITLE, body: TEST_BODY, tag: 'esb-test', url: 'notifications' };
  const risk = RISK_LABEL[payload.riskLevel];
  const raised = payload.reason === 'risk_raised';
  if (payload.type === 'incident') {
    const sizes = [payload.decisions !== null ? `묶인 판정 ${count(payload.decisions)}건` : null, payload.transactions !== null ? `거래 ${count(payload.transactions)}건` : null]
      .filter(Boolean);
    return {
      title: PUSH_TITLE,
      body: [`${risk} · 사건 · ${clip(criteriaText(payload.criteria), 80)}${raised ? ' · 위험도 상승' : ''}`, [raised ? '위험도 상승' : '새 사건', ...sizes].join(' · '),
        ...suppressedLines(payload.suppressed)].join('\n'),
      tag: `esb-${alertId ?? payload.incidentId}`,
      url: `analysis/incidents/${encodeURIComponent(payload.incidentId)}`,
    };
  }
  const process = payload.processId ? clip(oneLine(payload.processId), 80) : null;
  return {
    title: PUSH_TITLE,
    body: [`${risk} · 판정${process ? ` · 프로세스 ${process}` : ''}${raised ? ' · 위험도 상승' : ''}`,
      [raised ? '위험도 상승' : '새 판정', ...(payload.grade ? [`결과: ${payload.grade === 'anomaly_sign' ? '이상 징후' : '이상'}`] : [])].join(' · '),
      ...suppressedLines(payload.suppressed)].join('\n'),
    tag: `esb-${alertId ?? payload.decisionId}`,
    url: `analysis/d/${encodeURIComponent(payload.decisionId)}`,
  };
}
