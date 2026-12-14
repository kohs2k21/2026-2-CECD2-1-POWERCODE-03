/**
 * 최종 판정(run_process_decisions)의 이상 신호 판별식 — 038 부분 색인의 술어와 같은 식이다.
 * PostgreSQL은 조회 조건에 색인 술어와 같은 식이 있을 때만 부분 색인을 쓴다. 식을 바꾸면 038 색인을 새로 만들어야 한다
 * (read-model-parity 통합 시험이 두 식이 같은지·조회가 색인을 쓸 수 있는지 확인한다).
 *
 * 이상 신호(analysis-ui signal, 운영 리포트 operational-v1과 같은 규칙):
 * - yes = status<>unavailable ∧ evidence.anomalous=true
 * - no = status=complete ∧ evidence.anomalous=false
 * - unknown = 그 밖(부분+false·판정불가·anomalous 없음/null/다른 값·evidence가 객체가 아님). yes·no의 null-safe 여집합이라 세 집합이 판정 전체를 나눈다
 * evidence가 객체가 아니면 `->`가 NULL이라 yes·no 어느 쪽도 아니다(목록이 객체 아닌 evidence를 빈 객체로 보는 것과 같은 결과).
 * `d` = run_process_decisions 별칭.
 */
export const decisionSignalYesSql = (d: string) =>
  `${d}.status<>'unavailable' AND ${d}.evidence->'anomalous'='true'::jsonb`;
export const decisionSignalUnknownSql = (d: string) =>
  `(${d}.status<>'unavailable' AND ${d}.evidence->'anomalous'='true'::jsonb) IS NOT TRUE`
  + ` AND (${d}.status='complete' AND ${d}.evidence->'anomalous'='false'::jsonb) IS NOT TRUE`;
/**
 * 프로토콜 검토가 있는 판정(038 부분 색인 술어). 알림 목록의 protocolReview 판별(notificationReadModel protocolReviewAlertSql — v1·v2,
 * 설명 접수용 protocolReviewListedSql — v1만)의 첫 조건과 같은 식이라, 그 판별을 쓰는 조회는 이 색인에 든 판정만 읽는다.
 * v2 review(12/14)는 정상 판정에 붙으므로 이상 신호 색인이 아니라 이 색인으로 찾는다(protocol-settings-ui.md 5.1절).
 */
export const decisionProtocolReviewSql = (d: string) => `jsonb_typeof(${d}.evidence->'protocolReview')='object'`;
