-- 034: 시계열 틀 모델 버전의 피처셋 없음 허용(contracts/model-version.md "시계열 모델" 절, method-catalog.md `ml:trend-iforest`).
-- 왜: 시계열 모델(`training_settings.frame = 'trend'`)은 피처셋을 쓰지 않고 1분 칸 집계(server/worker/trend_aggregation.py)로 학습한다.
--   002 ml_config_models.feature_set_id NOT NULL이라 그 버전 행을 저장할 수 없다. 뜻 없는 피처셋 id를 넣는 대안은 쓰지 않는다.
-- 바꾸는 것: 002 ml_config_models 한 표만.
--   ① feature_set_id NOT NULL 해제(FK는 그대로 — 값이 있으면 ml_feature_sets를 가리킨다)
--   ② 이름 있는 CHECK ml_config_models_feature_set_frame_check: feature_set_id가 NULL이면 training_settings->>'frame'이 'trend'여야 한다
--      (행 틀·frame 없는 과거 행은 계속 피처셋 필수). frame 키가 없으면 ->>가 NULL이라 '= 'trend''는 NULL(CHECK 통과)이 되므로
--      IS NOT DISTINCT FROM으로 쓴다(키 없음·'row'·다른 값 모두 false → 거절)
--   001~033 표·열·함수·트리거·enum·인덱스·권한은 바꾸지 않는다. 새 표 없음 → scripts/database-roles.sql 변경 없음(trainer INSERT는 002 GRANT 그대로).
--   ml_artifacts.feature_set_id는 002부터 NULL 허용이라 바꾸지 않는다(시계열 산출물은 NULL로 등록).
-- 전제: 033까지 적용 뒤 1회 실행(psql -v ON_ERROR_STOP=1 -f), 002 표 소유자로 실행. 자동 down migration 없음.
-- 문장 1개(031과 같음): ALTER TABLE 한 문장의 동작은 함께 성공하거나 함께 실패하므로 BEGIN..COMMIT이 필요 없다(반쪽 적용 없음).
--   재실행: 같은 이름 CHECK를 지우고 같은 정의로 다시 만들며 NOT NULL 해제는 이미 해제돼 있어도 오류가 아니다(결과 같음).
-- 잠금: 문장이 끝날 때까지 ml_config_models에 ACCESS EXCLUSIVE. 새 CHECK 검증이 표 heap을 읽는다(모델 버전 수만큼 — 학습 1회 = 1행이라 작다).
--   그동안 Trainer 학습 저장·API 버전 조회·Detector 활성 모델 적재가 잠깐 기다린다. 기존 행은 모두 feature_set_id가 있어 검증에 실패할 수 없다.
-- 배포 순서: 034 → Trainer(시계열 학습) → API. 034 전에 새 Trainer가 시계열 학습을 저장하면 그 작업만 23502로 실패(재시도 뒤 failed)하고
--   행 학습은 영향 없다. 이전 Trainer·API는 034 뒤에도 그대로 동작한다(피처셋 있는 행만 쓰고 읽음).
-- 되돌림: feature_set_id가 NULL인 행이 생기기 전에만 CHECK를 지우고 NOT NULL을 다시 걸 수 있다(생긴 뒤에는 그 시계열 버전을 지워야 하므로 되돌리지 않는다).
ALTER TABLE ml_config_models
 ALTER COLUMN feature_set_id DROP NOT NULL,
 DROP CONSTRAINT IF EXISTS ml_config_models_feature_set_frame_check,
 ADD CONSTRAINT ml_config_models_feature_set_frame_check CHECK (feature_set_id IS NOT NULL OR training_settings->>'frame' IS NOT DISTINCT FROM 'trend');
