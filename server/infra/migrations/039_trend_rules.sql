-- 039: 창 변화 규칙(robust z) — 이상 징후 규칙(SR)의 창 규칙 종류(contracts/rule-set.md v4, contracts/trend-decision.md v2).
-- 왜: 시계열 창 특성 6개의 키별 robust z를 규칙처럼 쓴다. 규칙은 룰 세트 `trendRules[]`에 두고(content_hash_version 4),
--   키별 기준값(중앙값·MAD)과 판정선 추천은 Trainer 작업 trend_rule_reference가 만들어 새 표 ops_trend_rule_references에 1행으로 남긴다.
--   판정 결과는 시계열 ML과 같은 두 표(run_trend_decisions·run_trend_episodes)에 method_id = 규칙 id로 함께 쓴다.
-- 바꾸는 것(표시한 곳만):
--   ① ops_rule_set_revisions.content_hash_version CHECK (1,2,3) → (1,2,3,4) (020 방식)
--   ② 새 표 ops_trend_rule_references(불변, 004 erd_v03_immutable 트리거 재사용)
--   ③ job_kind 값 trend_rule_reference, run_jobs_v03_contract(027본)의 legacy 금지 목록과 training 분기에 값 추가
--   ④ run_trend_decisions·run_trend_episodes: method_family 생성 열(ML = 'ml', 규칙 = 규칙 id), rule_set_revision·reference_id 열(+ 구간 severity),
--      model_version_id·active_model_set_revision NULL 허용 + 종류별 CHECK, method_id·code CHECK 확장,
--      유일 키 run_trend_decisions_key = (키, tick_at, method_family), 열린 구간 부분 UNIQUE = (키, method_family)
--      → ML 행은 지금과 같이 키 × tick 1행·키당 열린 구간 1개(모델 버전이 바뀌어도 같은 'ml' 가족), 규칙은 규칙마다 따로.
-- 전제: 001~038 적용 뒤 1회 실행(psql -v ON_ERROR_STOP=1 -f), 기존 표·함수 소유자로 실행. 이어서 DBA가 scripts/database-roles.sql 재적용(039 GRANT 블록).
-- enum 커밋 분리(021·027 방식): 새 값은 트랜잭션 밖에서 먼저 커밋하고, 이 파일 안에서는 kind::text 비교로만 쓴다.
--   BEGIN..COMMIT 중간 오류면 구조 변경은 전체 ROLLBACK되고 enum 값만 남는다. 이 파일을 다시 실행하면 된다(아래 재실행 참고).
-- 재실행: enum은 IF NOT EXISTS. 그 밖은 이미 적용된 상태에서 다시 실행하면 새 표 생성(42P07)에서 멈추고 전체 ROLLBACK(반쪽 적용 없음).
-- 잠금(COMMIT까지): run_jobs·ops_rule_set_revisions·run_trend_decisions·run_trend_episodes에 ACCESS EXCLUSIVE.
--   STORED 생성 열 추가는 두 시계열 표를 다시 쓴다(행 수에 비례). 작업자(Detector·Trainer·API)를 멈추고 적용한다(017·021·027과 같음).
-- NOT VALID를 쓰지 않는 근거: 새 CHECK는 이전보다 넓기만 하고 기존 행(모두 ML 행)은 ML 분기를 그대로 만족한다.
-- 자동 down migration 없음. 되돌리기는 규칙 행(method_id LIKE 'soft:%')이 하나도 없을 때만: 새 열·표·CHECK를 지우고 035 정의로 다시 만든다. enum 값은 지울 수 없다.
ALTER TYPE job_kind ADD VALUE IF NOT EXISTS 'trend_rule_reference';
BEGIN;

-- 1. 룰 세트 hash 버전 4(trendRules 포함 정규 객체, rule-set.md v4).
ALTER TABLE ops_rule_set_revisions
 DROP CONSTRAINT ops_rule_set_revisions_content_hash_version_check,
 ADD CONSTRAINT ops_rule_set_revisions_content_hash_version_check CHECK (content_hash_version IN (1,2,3,4));

-- 2. 창 규칙 기준값. 작업 1건 = 1행, 바꾸지 않는다(재학습 = 새 행). document = 형식 trend-rule-reference-v1(키별 기준값 표·상수·추천 결과),
--    document_sha256 = document 정규 JSON(sort_keys, 구분자 ",",":", UTF-8)의 SHA-256. Detector가 읽을 때 다시 계산해 비교한다.
CREATE TABLE ops_trend_rule_references (
 id uuid PRIMARY KEY,
 source_id uuid NOT NULL REFERENCES ops_sources(id),
 job_id uuid NOT NULL UNIQUE REFERENCES run_jobs(id),
 snapshot_id uuid NOT NULL REFERENCES data_snapshots(id),
 lookback_minutes integer NOT NULL CHECK (lookback_minutes IN (15,30,60)),
 format_version text NOT NULL CHECK (format_version = 'trend-rule-reference-v1'),
 document jsonb NOT NULL CHECK (jsonb_typeof(document) = 'object'),
 document_sha256 text NOT NULL CHECK (document_sha256 ~ '^[0-9a-f]{64}$'),
 created_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
CREATE INDEX ops_trend_rule_references_recent_idx ON ops_trend_rule_references(created_at DESC, id DESC);
CREATE TRIGGER trend_rule_reference_immutable BEFORE UPDATE OR DELETE ON ops_trend_rule_references
 FOR EACH ROW EXECUTE FUNCTION erd_v03_immutable();

-- 3. run_jobs. 027본에서 바뀐 곳: legacy 금지 목록과 training 분기에 'trend_rule_reference'. 나머지 분기는 그대로다.
ALTER TABLE run_jobs DROP CONSTRAINT run_jobs_v03_contract;
ALTER TABLE run_jobs ADD CONSTRAINT run_jobs_v03_contract CHECK ((
 (contract_version IS NULL AND kind NOT IN ('detect','recommend_feature','explain')
  AND kind::text NOT IN ('import_csv','evaluation_set','compare','recommend_methods','recommend_thresholds','recommend_relations','explain_protocol','trend_rule_reference')
  AND requested_by_actor_id IS NOT NULL AND requester_role IS NOT NULL
  AND queue IS NULL AND producer_kind IS NULL AND producer_key IS NULL
  AND input_manifest_id IS NULL AND input_decision_id IS NULL AND llm_spec IS NULL)
 OR (contract_version IS NOT NULL AND contract_version = 'v03' AND queue IS NOT NULL
  AND producer_kind IS NOT NULL AND producer_key IS NOT NULL AND idempotency_key IS NOT NULL
  AND ((kind = 'detect' AND queue = 'detection' AND producer_kind = 'system'
    AND requested_by_actor_id IS NULL AND requester_role IS NULL
    AND input_manifest_id IS NOT NULL AND input_config_version_id IS NOT NULL AND input_decision_id IS NULL AND llm_spec IS NULL)
   OR ((kind IN ('preview','train','evaluate') OR kind::text IN ('import_csv','evaluation_set','compare','recommend_relations','trend_rule_reference')) AND queue = 'training' AND producer_kind = 'user'
    AND requested_by_actor_id IS NOT NULL AND requester_role = 'admin' AND input_manifest_id IS NULL AND input_decision_id IS NULL AND llm_spec IS NULL)
   OR ((kind IN ('recommend_rule','recommend_feature') OR kind::text IN ('recommend_methods','recommend_thresholds')) AND queue = 'llm_recommendation' AND producer_kind = 'user'
    AND requested_by_actor_id IS NOT NULL AND requester_role = 'admin' AND input_manifest_id IS NULL AND input_decision_id IS NULL AND llm_spec IS NOT NULL)
   OR (kind = 'explain' AND queue = 'llm_explanation' AND producer_kind = 'user'
    AND requested_by_actor_id IS NOT NULL AND requester_role IN ('user','admin')
    AND input_decision_id IS NOT NULL AND input_manifest_id IS NULL AND llm_spec IS NOT NULL)
   OR (kind::text = 'explain_protocol' AND queue = 'llm_explanation' AND producer_kind = 'user'
    AND requested_by_actor_id IS NOT NULL AND requester_role = 'admin'
    AND input_manifest_id IS NULL AND input_config_version_id IS NULL AND llm_spec IS NOT NULL)))
 OR (contract_version IS NOT NULL AND contract_version = 'v04' AND kind = 'detect' AND queue = 'detection' AND producer_kind = 'system'
  AND producer_key IS NOT NULL AND idempotency_key IS NOT NULL
  AND requested_by_actor_id IS NULL AND requester_role IS NULL
  AND input_manifest_id IS NOT NULL AND input_config_version_id IS NULL AND input_decision_id IS NULL AND llm_spec IS NULL)
) IS TRUE);

-- 4. 시계열 이상 구간: 규칙 구간(method_id = soft:<규칙 키>, 모델 버전 없음, 기준값·룰 세트 버전·열 때의 위험도).
ALTER TABLE run_trend_episodes
 ADD COLUMN method_family text GENERATED ALWAYS AS (CASE WHEN method_id LIKE 'ml:%' THEN 'ml' ELSE method_id END) STORED,
 ADD COLUMN rule_set_revision bigint REFERENCES ops_rule_set_revisions(revision),
 ADD COLUMN reference_id uuid REFERENCES ops_trend_rule_references(id),
 ADD COLUMN severity text,
 ALTER COLUMN model_version_id DROP NOT NULL,
 DROP CONSTRAINT run_trend_episodes_method_id_check,
 ADD CONSTRAINT run_trend_episodes_method_id_check CHECK (method_id ~ '^(ml|soft):[a-z0-9][a-z0-9_-]{0,62}$'),
 ADD CONSTRAINT run_trend_episodes_kind_check CHECK (COALESCE(
   (method_id LIKE 'ml:%' AND model_version_id IS NOT NULL AND rule_set_revision IS NULL AND reference_id IS NULL AND severity IS NULL)
   OR (method_id LIKE 'soft:%' AND model_version_id IS NULL AND rule_set_revision IS NOT NULL AND reference_id IS NOT NULL
     AND severity IN ('info','warning','critical')), false));
DROP INDEX run_trend_episodes_open_idx;
CREATE UNIQUE INDEX run_trend_episodes_open_idx ON run_trend_episodes(source_id, adapter_type, process_id, method_family) WHERE status = 'open';

-- 5. tick 판정: 규칙 행(모델 버전·활성 집합 없음, 룰 세트 버전·기준값 있음, code SOFT_*). 유일 키 = 키 × tick × 방법 가족.
ALTER TABLE run_trend_decisions
 ADD COLUMN method_family text GENERATED ALWAYS AS (CASE WHEN method_id LIKE 'ml:%' THEN 'ml' ELSE method_id END) STORED,
 ADD COLUMN rule_set_revision bigint REFERENCES ops_rule_set_revisions(revision),
 ADD COLUMN reference_id uuid REFERENCES ops_trend_rule_references(id),
 ALTER COLUMN model_version_id DROP NOT NULL,
 ALTER COLUMN active_model_set_revision DROP NOT NULL,
 DROP CONSTRAINT run_trend_decisions_method_id_check,
 ADD CONSTRAINT run_trend_decisions_method_id_check CHECK (method_id ~ '^(ml|soft):[a-z0-9][a-z0-9_-]{0,62}$'),
 DROP CONSTRAINT run_trend_decisions_code_check,
 ADD CONSTRAINT run_trend_decisions_code_check CHECK (code ~ '^(ML|SOFT)_[A-Z0-9_]{1,64}$'),
 ADD CONSTRAINT run_trend_decisions_kind_check CHECK (COALESCE(
   (method_id LIKE 'ml:%' AND model_version_id IS NOT NULL AND active_model_set_revision IS NOT NULL
     AND rule_set_revision IS NULL AND reference_id IS NULL AND (code IS NULL OR code LIKE 'ML\_%'))
   OR (method_id LIKE 'soft:%' AND model_version_id IS NULL AND active_model_set_revision IS NULL
     AND rule_set_revision IS NOT NULL AND reference_id IS NOT NULL AND (code IS NULL OR code LIKE 'SOFT\_%')
     AND cause IS DISTINCT FROM 'frame_mismatch'), false)),
 DROP CONSTRAINT run_trend_decisions_key,
 ADD CONSTRAINT run_trend_decisions_key UNIQUE (source_id, adapter_type, process_id, tick_at, method_family);

COMMIT;
