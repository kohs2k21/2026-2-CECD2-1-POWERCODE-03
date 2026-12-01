-- 037: 웹 푸시 알림(계정별 기기 구독·알림 기록·발송 기록, contracts/push-alerts.md). API만 읽고 쓴다.
-- 새 표 5개만 만든다. 001~036 표·함수·트리거·enum·권한 정의는 바꾸지 않는다. 새 함수·트리거·시퀀스·enum 없음.
-- 전제: 036 적용 뒤 1회 실행(psql -v ON_ERROR_STOP=1 -f), 기존 표 소유자로 실행. 이어서 DBA가 scripts/database-roles.sql 재적용(새 표 GRANT 1줄).
--   enum 변경 없음 → 단일 BEGIN..COMMIT, 중간 오류 시 전체 ROLLBACK. 자동 down migration 없음(되돌리기 = 새 표 5개 DROP, 이전 API는 이 표를 읽지 않는다).
--   잠금: FK는 새 표끼리만 있어 기존 표(run_incidents·run_decision_events 등)를 잠그지 않는다. 작업자를 멈출 필요 없음.
--   다시 실행하면 이미 있는 표에서 실패해 전체 ROLLBACK(반쪽 적용 없음).
-- 판정·사건은 읽기만 한다: 알림 대상은 API 주기 작업이 메일 알림(033)과 같은 읽기(run_decision_events·판정·사건)로 정한다(push-alerts.md "감지" 절).
--   주기 작업 직렬화 = pg_try_advisory_xact_lock(81743, 2)(infra/database/README.md advisory lock 분류). 메일 알림(81743, 0·1)과 따로 돈다.
-- 비밀: 구독의 p256dh·auth는 그 기기로 보내는 내용을 암호화하는 값이다(RFC 8291). 서버 서명 키(VAPID)는 DB에 두지 않는다(API 데이터 폴더, push-alerts.md "서명 키" 절).
-- 표:
--   ops_push_subscriptions   계정이 켠 기기 1대 = 1행. endpoint(푸시 서비스 주소)는 기기마다 하나라 UNIQUE.
--   ops_push_alert_cursor    주기 작업 처리 경계 1행(id=1): 이 판정 이벤트 순번까지 판단을 마쳤다.
--   ops_push_alerts          알림 대상 1건(사건 흐름) = 1행. 알린 위험 단계(notified_rank)까지 판단했다. 033 ops_email_alerts와 같은 모양.
--   ops_push_alert_incidents 사건 → 알림 대상. 흐름 머리가 바뀌어도 같은 흐름을 새 사건으로 다시 보내지 않게 한다.
--   ops_push_deliveries      발송 1건(알림 대상·위험 단계·기기) = 1행. 시험 발송도 여기 남는다(alert_id NULL).
BEGIN;

-- 1. 기기 구독. 형식 검사(허용된 푸시 서비스 호스트·키 길이)는 API가 한다. DB는 https와 길이만 막는다.
--    actor_id = 인증 계정 id(022 사용자별 설정과 같은 문자열). 같은 기기에서 다른 계정으로 켜면 그 행의 계정을 바꾼다(UPDATE).
CREATE TABLE ops_push_subscriptions (
 id uuid PRIMARY KEY,
 actor_id text NOT NULL CHECK (actor_id <> '' AND length(actor_id) <= 128),
 endpoint text NOT NULL CHECK (endpoint ~ '^https://[^/?#]+/' AND length(endpoint) <= 2048),
 p256dh text NOT NULL CHECK (p256dh ~ '^[A-Za-z0-9_-]{87}$'),
 auth text NOT NULL CHECK (auth ~ '^[A-Za-z0-9_-]{22}$'),
 created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 updated_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 last_sent_at timestamptz,
 CONSTRAINT ops_push_subscriptions_endpoint_unique UNIQUE (endpoint)
);
CREATE INDEX ops_push_subscriptions_actor_idx ON ops_push_subscriptions(actor_id);

-- 2. 처리 경계(1행). processed_through_seq = run_decision_events.id(006·012 identity, id 순서 = 커밋 순서).
CREATE TABLE ops_push_alert_cursor (
 id smallint PRIMARY KEY CHECK (id = 1),
 processed_through_seq bigint NOT NULL CHECK (processed_through_seq >= 0),
 armed_at timestamptz NOT NULL,
 last_tick_at timestamptz
);

-- 3. 알림 대상(033 ops_email_alerts와 같은 열 — API가 같은 판단 코드를 쓴다). 지금은 사건 흐름만 만든다(alert_key 'incident:<흐름 id>').
--    notified_rank = 판단한 가장 높은 위험 단계(1 참고, 2 주의, 3 위험). 더 높은 단계가 오면 위험도 상승으로 한 번 더 알린다.
CREATE TABLE ops_push_alerts (
 id uuid PRIMARY KEY,
 alert_key text NOT NULL CHECK (alert_key ~ '^(incident|job|decision):[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$'),
 kind text NOT NULL CHECK (kind IN ('incident','decision')),
 first_seq bigint NOT NULL CHECK (first_seq > 0),
 last_seq bigint NOT NULL,
 notified_rank smallint NOT NULL CHECK (notified_rank BETWEEN 1 AND 3),
 created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 updated_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 CONSTRAINT ops_push_alerts_key_unique UNIQUE (alert_key),
 CONSTRAINT ops_push_alerts_kind_key_match CHECK ((kind = 'incident') = (alert_key LIKE 'incident:%')),
 CONSTRAINT ops_push_alerts_seq_check CHECK (last_seq >= first_seq)
);

-- 4. 사건 → 알림 대상(run_incidents FK 없음: 019 표를 잠그지 않는다). 알림 대상을 지우면(30일 정리) 함께 지워진다.
CREATE TABLE ops_push_alert_incidents (
 incident_id uuid PRIMARY KEY,
 alert_id uuid NOT NULL REFERENCES ops_push_alerts(id) ON DELETE CASCADE,
 added_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
CREATE INDEX ops_push_alert_incidents_alert_idx ON ops_push_alert_incidents(alert_id);

-- 5. 발송. UNIQUE(alert_id, risk_rank, subscription_id): 같은 알림 대상의 같은 위험 단계는 한 기기에 한 번만 대기열에 들어간다(재시작·동시 실행에도).
--    alert_id NULL = 시험 발송 또는 정리로 지워진 알림 대상(UNIQUE 대상 아님). 구독을 지우면(끄기·만료) 그 기기의 발송 행도 함께 지워진다.
--    status: queued 대기 → sending 보내는 중(lease_until까지) → sent 보냄 | retrying 다시 시도 대기 | failed 실패 | suppressed 발송 제한으로 생략.
--    payload = 알림에 넣을 사실 스냅숏(대기열에 넣을 때 고정, 원문 로그·비밀 없음). http_status = 푸시 서비스 응답 번호.
CREATE TABLE ops_push_deliveries (
 id uuid PRIMARY KEY,
 alert_id uuid REFERENCES ops_push_alerts(id) ON DELETE SET NULL,
 subscription_id uuid NOT NULL REFERENCES ops_push_subscriptions(id) ON DELETE CASCADE,
 actor_id text NOT NULL CHECK (actor_id <> '' AND length(actor_id) <= 128),
 kind text NOT NULL CHECK (kind IN ('incident','decision','test')),
 reason text NOT NULL CHECK (reason IN ('opened','risk_raised','test')),
 risk_rank smallint CHECK (risk_rank BETWEEN 1 AND 3),
 trigger_seq bigint CHECK (trigger_seq > 0),
 payload jsonb NOT NULL CHECK (jsonb_typeof(payload) = 'object' AND octet_length(payload::text) <= 8192),
 status text NOT NULL CHECK (status IN ('queued','sending','sent','retrying','failed','suppressed')),
 attempts smallint NOT NULL DEFAULT 0 CHECK (attempts BETWEEN 0 AND 4),
 next_attempt_at timestamptz,
 lease_until timestamptz,
 error_code text CHECK (error_code ~ '^[a-z][a-z0-9_]{0,63}$'),
 http_status smallint CHECK (http_status BETWEEN 100 AND 599),
 created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 sent_at timestamptz,
 finished_at timestamptz,
 CONSTRAINT ops_push_deliveries_once_key UNIQUE (alert_id, risk_rank, subscription_id),
 CONSTRAINT ops_push_deliveries_test_check CHECK ((kind = 'test') = (reason = 'test') AND (kind = 'test' OR (risk_rank IS NOT NULL AND trigger_seq IS NOT NULL))),
 CONSTRAINT ops_push_deliveries_state_check CHECK ((status <> 'sending' OR lease_until IS NOT NULL)
   AND (status NOT IN ('queued','retrying') OR next_attempt_at IS NOT NULL)
   AND (status <> 'sent' OR sent_at IS NOT NULL))
);
-- 보낼 차례(주기 작업), 멈춘 발송 찾기, 계정별 최근 발송(시간당 발송 수·처음 알림 판단·시험 발송 간격), 구독 삭제 cascade.
CREATE INDEX ops_push_deliveries_due_idx ON ops_push_deliveries(next_attempt_at) WHERE status IN ('queued','retrying');
CREATE INDEX ops_push_deliveries_lease_idx ON ops_push_deliveries(lease_until) WHERE status = 'sending';
CREATE INDEX ops_push_deliveries_actor_idx ON ops_push_deliveries(actor_id, created_at DESC);
CREATE INDEX ops_push_deliveries_subscription_idx ON ops_push_deliveries(subscription_id);

COMMIT;
