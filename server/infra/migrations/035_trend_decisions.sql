-- 035: 시계열 판정(이상 ML 시계열 틀, contracts/trend-decision.md). Detector가 쓰고 API가 읽는다. 시계열 알림 읽음 상태는 API만 읽고 쓴다.
-- 새 표 3개·색인만 만들고 022 표 2개에 열 1개씩 더한다. 001~033 표·함수·트리거·enum·권한 정의는 바꾸지 않는다. 새 함수·트리거·enum 없음.
-- 전제: 033 적용 뒤 1회 실행(psql -v ON_ERROR_STOP=1 -f), 기존 표 소유자로 실행. 034와 의존 없음(어느 쪽을 먼저 적용해도 같다).
--   이어서 DBA가 scripts/database-roles.sql 재적용(035 GRANT 블록).
--   enum 변경 없음 → 단일 BEGIN..COMMIT, 중간 오류 시 전체 ROLLBACK. 자동 down migration 없음
--   (되돌리기 = 새 표 3개 DROP + 두 열 DROP COLUMN, 이전 Detector·API는 이 표·열을 읽지 않는다).
--   다시 실행하면 이미 있는 표에서 42P07로 실패해 전체 ROLLBACK(반쪽 적용 없음).
--   잠금: FK 생성이 ops_sources·ml_config_versions·ops_active_model_set_revisions에 짧은 SHARE ROW EXCLUSIVE(019와 같음),
--   022 설정·순번 표에 ACCESS EXCLUSIVE를 잠깐(상수 DEFAULT·NULL 열이라 행 재작성 없음). 작업자를 멈출 필요 없음.
--   기존 API 호환: 기존 설정 행은 include_trend DEFAULT true를 받는다. 이 열을 모르는 이전 API의 INSERT는 DEFAULT를, upsert는 이 열을 건드리지 않아 저장값이 유지된다.
-- 표:
--   run_trend_episodes   시계열 이상 구간. 목록 1행 = 구간 1개 = 알림 1건. Detector가 구간을 열 때 INSERT하고, 열려 있는 동안 갱신(UPDATE)하고, 닫을 때 status=closed.
--                        id = 알림 순번(SSE trend 이벤트). Detector가 쓰기 트랜잭션을 advisory lock(81744,0) 아래에서 하므로 id 순서 = 커밋 순서.
--   run_trend_decisions  (source_id, adapter_type, process_id) × 1분 tick당 1행. INSERT만(런타임 역할에 UPDATE·DELETE 권한 없음, 과거 판정 불변).
--   ops_user_trend_notification_reads  시계열 알림 항목별 읽음(028 ops_user_job_notification_reads와 같은 모양, FK 없음 — API가 정리 DELETE).
-- 022 열:
--   ops_user_notification_settings.include_trend  시계열 알림 켜기(기본 true, 모든 사용자). includeUnrated=true일 때만 보인다(contracts/trend-decision.md 알림 절).
--   ops_user_notification_cursors.trend_read_through  "모두 읽음"의 시계열 알림 경계(opened_at, NULL = 없음).
BEGIN;

-- 1. 시계열 이상 구간. 같은 키에 열린 구간은 최대 1개(partial UNIQUE). opened_at = INSERT 트랜잭션의 clock_timestamp()(알림 시각).
--    first_tick_at·last_anomalous_tick_at = 첫·마지막 이상 tick(원천 시각 기준 칸 경계, UTC). anomalous_ticks = 이상 tick 수,
--    not_ready_minutes = first_tick_at~last_anomalous_tick_at 사이 not_ready tick 수, max_score = 이상 tick 점수 최댓값.
CREATE TABLE run_trend_episodes (
 id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
 source_id uuid NOT NULL REFERENCES ops_sources(id),
 adapter_type text NOT NULL CHECK (adapter_type <> ''),
 process_id text NOT NULL CHECK (process_id <> ''),
 method_id text NOT NULL CHECK (method_id ~ '^ml:trend-[a-z0-9][a-z0-9_-]{0,62}$'),
 model_version_id uuid NOT NULL REFERENCES ml_config_versions(id),
 lookback_minutes integer NOT NULL CHECK (lookback_minutes BETWEEN 1 AND 120),
 opened_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 first_tick_at timestamptz NOT NULL,
 last_anomalous_tick_at timestamptz NOT NULL,
 status text NOT NULL CHECK (status IN ('open','closed')),
 closed_at timestamptz,
 anomalous_ticks integer NOT NULL CHECK (anomalous_ticks >= 1),
 not_ready_minutes integer NOT NULL DEFAULT 0 CHECK (not_ready_minutes >= 0),
 max_score double precision NOT NULL CHECK (max_score > '-Infinity' AND max_score < 'Infinity'),
 CONSTRAINT run_trend_episodes_tick_check CHECK (last_anomalous_tick_at >= first_tick_at
   AND first_tick_at = date_bin('1 minute', first_tick_at, TIMESTAMPTZ '2000-01-01 00:00:00+00')
   AND last_anomalous_tick_at = date_bin('1 minute', last_anomalous_tick_at, TIMESTAMPTZ '2000-01-01 00:00:00+00')),
 CONSTRAINT run_trend_episodes_closed_check CHECK ((status = 'closed') = (closed_at IS NOT NULL) AND (closed_at IS NULL OR closed_at >= opened_at))
);
-- 알림·시계열 이상 목록(최신 먼저, id = 안정 순서)과 키별 목록.
CREATE INDEX run_trend_episodes_recent_idx ON run_trend_episodes(opened_at DESC, id DESC);
CREATE INDEX run_trend_episodes_key_idx ON run_trend_episodes(source_id, adapter_type, process_id, opened_at DESC);
CREATE UNIQUE INDEX run_trend_episodes_open_idx ON run_trend_episodes(source_id, adapter_type, process_id) WHERE status = 'open';

-- 2. tick 판정. 키 × tick_at 유일. 창 = [tick_at − lookback_minutes분, tick_at). 상태별 열 규칙은 CHECK 3개.
--    succeeded: anomalous·score·threshold·direction 있음, cause 없음. not_ready: cause = 사유 4개. failed: cause = frame_mismatch | failure(+ failure_code).
--    code = 카탈로그 resultCode, 이상(anomalous=true)일 때만. episode_id = 그 tick이 속한 구간, 이상 tick일 때만.
CREATE TABLE run_trend_decisions (
 id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
 source_id uuid NOT NULL REFERENCES ops_sources(id),
 adapter_type text NOT NULL CHECK (adapter_type <> ''),
 process_id text NOT NULL CHECK (process_id <> ''),
 tick_at timestamptz NOT NULL CHECK (tick_at = date_bin('1 minute', tick_at, TIMESTAMPTZ '2000-01-01 00:00:00+00')),
 lookback_minutes integer NOT NULL CHECK (lookback_minutes BETWEEN 1 AND 120),
 method_id text NOT NULL CHECK (method_id ~ '^ml:trend-[a-z0-9][a-z0-9_-]{0,62}$'),
 model_version_id uuid NOT NULL REFERENCES ml_config_versions(id),
 frame text NOT NULL CHECK (frame = 'trend'),
 active_model_set_revision bigint NOT NULL REFERENCES ops_active_model_set_revisions(revision),
 status text NOT NULL CHECK (status IN ('succeeded','not_ready','failed')),
 anomalous boolean,
 code text CHECK (code ~ '^ML_[A-Z0-9_]{1,64}$'),
 cause text,
 failure_code text,
 score double precision CHECK (score > '-Infinity' AND score < 'Infinity'),
 threshold double precision CHECK (threshold > '-Infinity' AND threshold < 'Infinity'),
 direction text CHECK (direction IN ('higher_is_anomaly','lower_is_anomaly')),
 episode_id bigint REFERENCES run_trend_episodes(id),
 evidence jsonb NOT NULL CHECK (jsonb_typeof(evidence) = 'object' AND octet_length(evidence::text) <= 16384),
 decided_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 CONSTRAINT run_trend_decisions_key UNIQUE (source_id, adapter_type, process_id, tick_at),
 -- COALESCE(…, false): cause·failure_code가 NULL이면 IN이 NULL이 되고 CHECK는 NULL을 통과시키므로, NULL을 거절로 바꾼다.
 CONSTRAINT run_trend_decisions_result_check CHECK (COALESCE(
   (status = 'succeeded' AND anomalous IS NOT NULL AND cause IS NULL AND failure_code IS NULL
     AND score IS NOT NULL AND threshold IS NOT NULL AND direction IS NOT NULL)
   OR (status = 'not_ready' AND anomalous IS NULL AND failure_code IS NULL AND score IS NULL AND threshold IS NULL AND direction IS NULL
     AND cause IN ('coverage_unknown','new_key','insufficient_history','insufficient_traffic'))
   OR (status = 'failed' AND anomalous IS NULL AND score IS NULL AND threshold IS NULL AND direction IS NULL
     AND ((cause = 'frame_mismatch' AND failure_code IS NULL)
       OR (cause = 'failure' AND failure_code IN ('artifact_invalid','invalid_score','exception')))), false)),
 CONSTRAINT run_trend_decisions_code_anomalous_check CHECK ((code IS NOT NULL) = (anomalous IS TRUE)),
 CONSTRAINT run_trend_decisions_episode_anomalous_check CHECK ((episode_id IS NOT NULL) = (anomalous IS TRUE))
);
-- 구간 상세(구간의 이상 tick). 키·tick 범위 조회(PROCESS 판정 → 속한 칸, 구간의 tick 목록)는 UNIQUE 키 색인을 쓴다.
CREATE INDEX run_trend_decisions_episode_idx ON run_trend_decisions(episode_id) WHERE episode_id IS NOT NULL;

-- 3. 알림 설정: 시계열 알림 켜기.
ALTER TABLE ops_user_notification_settings ADD COLUMN include_trend boolean NOT NULL DEFAULT true;

-- 4. 모두 읽음: 시계열 알림 경계(구간 opened_at 기준, 판정 알림 순번 read_through·작업 jobs_read_through와 같은 요청에서 함께 쓴다).
ALTER TABLE ops_user_notification_cursors ADD COLUMN trend_read_through timestamptz;

-- 5. 시계열 알림 항목별 읽음. episode_id = run_trend_episodes.id(FK 없음: 구간 표를 잠그지 않고, 정리는 API DELETE).
--    그 구간의 opened_at이 read_through 이하이면 읽음.
CREATE TABLE ops_user_trend_notification_reads (
 actor_id text NOT NULL CHECK (actor_id <> '' AND length(actor_id) <= 128),
 episode_id bigint NOT NULL,
 read_through timestamptz NOT NULL,
 read_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 PRIMARY KEY (actor_id, episode_id)
);

COMMIT;
