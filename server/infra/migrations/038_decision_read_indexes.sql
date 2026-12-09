-- 038: 화면 조회(판정 추이·이상 분석 목록·알림)용 판정 표 색인 4개. 표·열·제약·트리거·함수·enum·권한은 바꾸지 않는다. 계약(API 요청·응답) 변경 없음.
-- 왜: 세 조회가 판정마다 evidence(TOAST 압축 JSON, 판정당 수 KB)를 풀어 이상 여부·등급·위험도를 꺼냈다. 시간이 전체 판정 수에 비례했다
--   (운영 판정 19만 건에서 판정 추이 약 3초, 이상 분석 목록 약 3초, 관리자 알림 약 0.7초 — 알림은 프로토콜 검토 판별이 판정 전체의 evidence를 풂).
--   이상 신호 판정·정상 여부 미확인 판정·프로토콜 검토 판정은 전체의 일부라 그 판정만 담는 부분 색인을 두면 조회가 evidence 없이 집합을 얻는다.
--   판정 추이는 기간 안 판정에서 출발하도록 판정 시각 색인을 쓴다(기간을 줄이면 읽는 행도 준다).
-- 색인:
--   run_process_decisions_decided_idx          (decided_at, id) 전체. 판정 추이의 기간 범위 읽기
--   run_process_decisions_signal_yes_idx       (decided_at, id) WHERE 이상 신호 = status<>unavailable ∧ evidence.anomalous=true
--   run_process_decisions_signal_unknown_idx   (decided_at, id) WHERE 정상 여부 미확인 = 이상 신호도 아니고 (complete ∧ anomalous=false)도 아님(null-safe 여집합)
--   run_process_decisions_protocol_review_idx  (id) WHERE evidence.protocolReview가 객체
--   부분 색인 술어는 backend/src/services/decisionSignal.ts 식과 같은 식이다(조회 조건에 같은 식이 있어야 PostgreSQL이 그 색인을 쓴다).
--   식을 바꾸려면 새 색인을 만들고 이 색인을 지운다(backend/tests/read-model-parity.integration.mjs가 술어와 조회 계획을 확인).
--   이상 신호·미확인·정상(나머지)은 판정 전체를 겹침 없이 나눈다: 정상 = 두 부분 색인 어디에도 없는 판정.
-- 쓰는 조회: operationalReport.ts DECISION_TREND_SQL(네 색인 중 앞 셋), analysisReadModel.ts 목록(이상 신호·미확인), notificationReadModel.ts
--   알림 이벤트(이상 신호·미확인, (decided_at, id) 등호)·프로토콜 알림(프로토콜 검토). 이전 API는 이 색인을 쓰지 않아도 그대로 동작한다.
-- 쓰기 비용: 판정 INSERT마다 decided 색인 1건 + 세 술어 계산(넣는 행의 evidence는 아직 메모리에 있어 TOAST를 다시 읽지 않음), 술어가 참인 부분 색인만 1건.
-- 전제: 037 적용 뒤 한 번 실행(psql -v ON_ERROR_STOP=1 -f), 표 소유자로 실행. 새 표 없음 → scripts/database-roles.sql 변경 없음.
--   자동 down migration 없음. 되돌리기(이전 API는 이 색인을 모른다 — API를 먼저 이전 이미지로 돌린 뒤):
--   DROP INDEX run_process_decisions_decided_idx, run_process_decisions_signal_yes_idx, run_process_decisions_signal_unknown_idx,
--     run_process_decisions_protocol_review_idx;
-- 배포 순서: 038 → API. 새 API는 038 없이도 같은 값을 돌려주지만 부분 색인이 없으면 판정 전체의 evidence를 집합마다 다시 풀어 이전보다 느리다.
-- 일반 CREATE INDEX + 단일 BEGIN..COMMIT(018·036과 같은 근거): 실패하면 아무것도 남지 않고 같은 파일을 다시 실행하면 된다.
--   CONCURRENTLY는 트랜잭션 안에서 쓸 수 없고, 실패·취소 때 INVALID 색인이 남는다.
-- 잠금: COMMIT까지 run_process_decisions에 SHARE. 읽기(API 조회)는 막지 않고, 판정 INSERT·published_at UPDATE는 기다렸다가 진행된다(거부되지 않음).
--   열린 쓰기 트랜잭션이 있으면 생성이 먼저 그 COMMIT을 기다린다. 시간 = 표 heap 1회(decided) + 부분 색인 3개가 판정마다 evidence를 한 번씩 푸는 시간.
--   운영 규모(판정 19만 건) 시간은 적용 전에 같은 크기 복사본에서 잰다(이 파일 작성 시점 미측정). 판정 입력이 없는 시간에 적용한다.
-- 재실행: 성공 뒤 다시 실행하면 첫 문장이 42P07로 멈추고 전체 ROLLBACK(아무것도 바뀌지 않음). IF NOT EXISTS를 쓰지 않는 근거: 같은 이름의 다른 정의를 조용히 넘기지 않게 한다.
BEGIN;
CREATE INDEX run_process_decisions_decided_idx ON run_process_decisions(decided_at,id);
CREATE INDEX run_process_decisions_signal_yes_idx ON run_process_decisions(decided_at,id)
 WHERE status<>'unavailable' AND evidence->'anomalous'='true'::jsonb;
CREATE INDEX run_process_decisions_signal_unknown_idx ON run_process_decisions(decided_at,id)
 WHERE (status<>'unavailable' AND evidence->'anomalous'='true'::jsonb) IS NOT TRUE
   AND (status='complete' AND evidence->'anomalous'='false'::jsonb) IS NOT TRUE;
CREATE INDEX run_process_decisions_protocol_review_idx ON run_process_decisions(id)
 WHERE jsonb_typeof(evidence->'protocolReview')='object';
COMMIT;
