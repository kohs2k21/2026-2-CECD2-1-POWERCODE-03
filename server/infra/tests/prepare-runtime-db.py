"""Fresh local/CI QA databases only. Never drop or migrate an existing database."""
from pathlib import Path
import os
from urllib.parse import urlsplit,urlunsplit
import psycopg
from psycopg import sql

root=Path(__file__).resolve().parents[1]/'migrations'
# 027(explain_protocol)·028(작업 알림)·029(확인 결과)·030(Collector 운영 계측)·031(판정 저장 소요 단계)·032(조사·조치 기록 정정)·033(메일 알림)·034(시계열 모델 피처셋 없음)은 아래 files 목록 끝(dev의 026) 뒤에 적용한다. 목록 끝 줄과 겹치지 않게 따로 둔다.
later=('027_explain_protocol.sql','028_job_notifications.sql','029_feedback_outcome.sql','030_collector_metrics.sql',
       '031_judgment_store_measurement.sql','032_feedback_correction.sql','033_email_alerts.sql',
       '034_trend_model_feature_set_optional.sql')
later+=('035_trend_decisions.sql',)  # 035(시계열 판정)는 034와 의존 없음, 다른 줄과 겹치지 않게 따로 둔다
later+=('036_trend_decision_time_index.sql',)  # 036(시계열 판정 시각 색인)은 035 뒤, 다른 줄과 겹치지 않게 따로 둔다
later+=('037_push_alerts.sql',)  # 037(웹 푸시 알림)은 새 표만, 다른 줄과 겹치지 않게 따로 둔다
later+=('038_decision_read_indexes.sql',)  # 038(판정 표 조회 색인)은 색인만, 다른 줄과 겹치지 않게 따로 둔다
later+=('039_trend_rules.sql',)  # 039(창 변화 규칙)는 038 뒤, 다른 줄과 겹치지 않게 따로 둔다
later+=('040_rule_set_hash_v5.sql',)  # 040(룰 세트 hash v5 허용)은 039 뒤, 다른 줄과 겹치지 않게 따로 둔다
files=('001_postgres_queues.sql','002_core_erd.sql','003_erd_v03_enums.sql','004_erd_v03_contracts.sql',
       '003_rule_versions_immutable.sql','004_feature_pipeline.sql','005_research_runtime.sql',
       '006_service_transition.sql','007_api_collection_metrics.sql','008_demo_replay.sql','009_switchable_inputs.sql',
       '010_prepared_csv_import.sql','011_config_comparison_recommendation.sql','012_decision_interims.sql',
       '013_legacy_function_search_path.sql','014_analysis_workflow.sql','015_rule_set_revisions.sql','016_detect_v04_contract.sql',
       '017_recommend_thresholds.sql','018_decision_observation_index.sql',
       '019_incidents.sql','020_rule_set_hash_v3.sql','021_recommend_relations.sql','022_user_settings_notifications.sql',
       '023_protocol_alert_actions.sql','024_relation_recheck_runs.sql','025_response_codes.sql',
       '026_notification_window_days.sql')
def migration_names():
    """적용 순서 그대로의 migration 파일 이름(files + later). 다른 시험(worker integration_*)이 이 목록을 그대로 쓴다.

    이 파일을 모듈로 읽어도(importlib) DB에 접속하지 않는다. DB 준비는 직접 실행할 때만(main).
    """
    return list(files+later)

def main():
    url=os.environ['RUNTIME_TEST_ADMIN_URL']
    parsed=urlsplit(url)
    if parsed.hostname not in ('localhost','127.0.0.1') or parsed.path!='/postgres':
        raise SystemExit('only a local postgres admin URL is permitted')
    with psycopg.connect(url,autocommit=True) as admin:
        for name in ('qa_research_pipeline','qa_pipeline','qa_trainer_service','qa_metrics_service','qa_synthetic_service','qa_prepared_csv_service','qa_operations_service','qa_rule_set_service','qa_rule_set_models','qa_active_models_service','qa_analysis_service','qa_analysis_trend_service','qa_detection_decision','qa_notifications_service','qa_feature_sets_service','qa_response_codes_service','qa_email_alerts_service','qa_push_alerts_service','qa_read_parity_service'):
            # Existing QA databases fail here; no DROP or existing-schema changes.
            admin.execute(sql.SQL('CREATE DATABASE {}').format(sql.Identifier(name)))
            database_url=urlunsplit(parsed._replace(path='/'+name))
            with psycopg.connect(database_url,autocommit=True) as conn:
                for file in migration_names():
                    conn.execute((root/file).read_text(encoding='utf-8'))
            print(f'prepared fresh {name}')

if __name__=='__main__':
    main()
