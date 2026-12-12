-- Apply separately as DBA; bind login roles with GRANT <role> TO <login>.
-- Passwords and existing owners are not changed. Runtime login roles must not be superusers.
DO $$ BEGIN
 IF NOT EXISTS(SELECT FROM pg_roles WHERE rolname='powercode_api') THEN CREATE ROLE powercode_api NOLOGIN; END IF;
 IF NOT EXISTS(SELECT FROM pg_roles WHERE rolname='powercode_collector') THEN CREATE ROLE powercode_collector NOLOGIN; END IF;
 IF NOT EXISTS(SELECT FROM pg_roles WHERE rolname='powercode_detector') THEN CREATE ROLE powercode_detector NOLOGIN; END IF;
 IF NOT EXISTS(SELECT FROM pg_roles WHERE rolname='powercode_trainer') THEN CREATE ROLE powercode_trainer NOLOGIN; END IF;
 IF NOT EXISTS(SELECT FROM pg_roles WHERE rolname='powercode_llm') THEN CREATE ROLE powercode_llm NOLOGIN; END IF;
END $$;
GRANT USAGE ON SCHEMA public,powercode_queue TO powercode_api,powercode_collector,powercode_detector,powercode_trainer,powercode_llm;
GRANT SELECT ON ops_sources,data_observations,data_executions,data_processes,data_transactions,data_messages,
 data_label_evidence,data_snapshots,data_snapshot_members,ml_feature_versions,ml_feature_sets,ml_feature_set_members,
 ml_rule_versions,ml_config_versions,ml_config_models,ml_config_rules,ml_artifacts,
 run_jobs,run_job_attempts,run_job_snapshots,run_process_decisions,run_input_manifests,run_llm_results,
 run_evaluations,run_applications,ops_system_state,run_decision_events
 TO powercode_api,powercode_collector,powercode_detector,powercode_trainer,powercode_llm;
GRANT SELECT ON data_feature_materializations,ops_pipeline_measurements,ops_feature_drift_measurements,ops_storage_measurements,
 ops_window_monitors,run_window_decisions,ops_api_poll_state,ops_api_catalog TO powercode_api;
GRANT INSERT,UPDATE ON run_jobs TO powercode_api,powercode_detector,powercode_trainer,powercode_llm;
GRANT INSERT,UPDATE ON run_job_attempts TO powercode_detector,powercode_trainer,powercode_llm;
GRANT INSERT ON run_jobs,run_input_manifests TO powercode_collector;
GRANT INSERT ON ml_rule_versions,data_label_evidence TO powercode_api;
GRANT INSERT,UPDATE ON run_applications,ops_system_state TO powercode_api,powercode_detector;
GRANT SELECT,INSERT,UPDATE ON ops_sources,data_executions,data_observations,data_processes,data_transactions,data_messages,
 ops_collection_checkpoints,ops_api_poll_state TO powercode_collector;
GRANT SELECT,INSERT ON ops_api_catalog TO powercode_collector;
GRANT SELECT,INSERT ON data_feature_materializations TO powercode_detector,powercode_trainer,powercode_llm;
GRANT INSERT ON ops_pipeline_measurements,run_process_decisions,run_decision_events TO powercode_detector;
GRANT USAGE ON SEQUENCE run_decision_events_id_seq TO powercode_detector;
GRANT INSERT ON run_input_manifests TO powercode_detector;
-- FOR SHARE in the manifest validator requires UPDATE privilege on a column.
GRANT UPDATE(id) ON data_observations TO powercode_detector;
GRANT UPDATE(observation_id) ON data_processes,data_transactions,data_messages TO powercode_detector;
GRANT INSERT,UPDATE ON data_snapshots TO powercode_trainer,powercode_llm;
GRANT INSERT,UPDATE ON data_snapshot_members TO powercode_trainer,powercode_llm;
GRANT INSERT ON run_job_snapshots TO powercode_trainer,powercode_llm;
GRANT INSERT ON ml_feature_versions,ml_feature_sets,ml_feature_set_members TO powercode_llm;
GRANT INSERT ON ml_artifacts,ml_config_versions,ml_config_models,ml_config_rules,run_evaluations TO powercode_trainer;
GRANT INSERT ON run_llm_results TO powercode_llm;
GRANT SELECT,INSERT,UPDATE ON powercode_queue.detection_logs TO powercode_collector,powercode_detector;
GRANT SELECT,UPDATE ON powercode_queue.feature_observations TO powercode_detector;
GRANT INSERT ON powercode_queue.training_jobs,powercode_queue.llm_recommendation_jobs,powercode_queue.llm_explanation_jobs TO powercode_api;
GRANT SELECT,UPDATE ON powercode_queue.training_jobs TO powercode_trainer,powercode_llm;
GRANT SELECT,UPDATE ON powercode_queue.llm_recommendation_jobs,powercode_queue.llm_explanation_jobs TO powercode_llm;
GRANT SELECT ON powercode_queue.feature_observations,powercode_queue.detection_logs,powercode_queue.training_jobs,
 powercode_queue.llm_recommendation_jobs,powercode_queue.llm_explanation_jobs TO powercode_api;
-- BODY value columns have no runtime role grants. Optional monitor/window jobs use their own DBA-provided role.

GRANT SELECT,INSERT ON data_api_snapshots,ops_api_poll_samples TO powercode_collector;
GRANT SELECT ON data_api_snapshots,ops_api_poll_samples TO powercode_api;

-- 009: shared API/CSV input. Body grants expose only reference/collection metadata.
GRANT SELECT ON ops_input_controls,ops_input_runs,data_input_replays,data_input_replay_rows,data_input_origins
 TO powercode_api,powercode_collector,powercode_detector;
GRANT INSERT,UPDATE ON ops_input_controls,ops_input_runs TO powercode_api,powercode_collector;
GRANT INSERT,UPDATE ON data_input_replays TO powercode_collector;
GRANT INSERT ON data_input_replay_rows,data_input_origins TO powercode_collector;
GRANT INSERT(observation_id,source_id,message_id,collection_status,field_states,representation,access_policy_version,retention_policy_version)
 ON data_message_bodies TO powercode_collector;
GRANT SELECT(observation_id) ON data_message_bodies TO powercode_collector,powercode_detector;

-- 010: isolated prepared CSV metadata. Detector/collector have no access.
GRANT SELECT,INSERT ON data_prepared_datasets TO powercode_api;
GRANT SELECT,UPDATE ON data_prepared_datasets TO powercode_trainer;
GRANT INSERT ON ml_feature_versions,ml_feature_sets,ml_feature_set_members TO powercode_trainer;
-- Operator-defined feature set registration (models-ui.md step 2, trainer-service.md registration rules): the API
-- inserts sets/versions/members with SELECT,INSERT only under pg_advisory_xact_lock(81732,1). Rows stay immutable (004 trigger).
GRANT INSERT ON ml_feature_versions,ml_feature_sets,ml_feature_set_members TO powercode_api;

-- 011: evaluation sets and configuration comparisons. API registers queued sets; Trainer completes sets/comparisons.
GRANT SELECT,INSERT ON data_evaluation_sets TO powercode_api;
GRANT SELECT,UPDATE ON data_evaluation_sets TO powercode_trainer;
-- LLM workers also reconcile dead training-queue jobs; the 011 job-failure trigger then fails the queued set.
GRANT SELECT(job_id,status),UPDATE(status,error_code) ON data_evaluation_sets TO powercode_llm;
-- #81: the same reconcile fails dead import_csv jobs; the 010 job-failure trigger (caller rights) reads
-- created_job_id/status/validation_result and sets status/validation_result on the queued prepared dataset.
GRANT SELECT(created_job_id,status,validation_result),UPDATE(status,validation_result) ON data_prepared_datasets TO powercode_llm;
GRANT SELECT ON run_config_comparisons,run_config_comparison_items TO powercode_api,powercode_trainer;
GRANT INSERT ON run_config_comparisons,run_config_comparison_items TO powercode_trainer;

-- 012: Detector interim decision records. Detector writes first_anomaly/evidence_added (caller rights);
-- superseded/no_final and their events are written by owner-defined SECURITY DEFINER triggers, so roles that
-- fail detect jobs need no extra grant. Event ids are identity columns (no sequence grant needed).
-- The #78-Q11 decision guard reads run_decision_interims with caller rights (Detector SELECT below).
GRANT SELECT ON run_decision_interims TO powercode_api,powercode_collector,powercode_detector,powercode_trainer,powercode_llm;
GRANT INSERT ON run_decision_interims TO powercode_detector;
-- 014: analysis workflow state history, investigation/action records, per-user read marks (API only).
-- Append-only history/records: API gets SELECT,INSERT only. Records are not labels or training input:
-- Trainer, LLM, Detector and Collector have no access.
GRANT SELECT,INSERT ON run_decision_workflow_events,run_decision_feedback TO powercode_api;
GRANT SELECT,INSERT,UPDATE(read_at) ON run_decision_reads TO powercode_api;
-- 015: operational revision history (rule set, active model set, detection policy). Append-only: API saves with
-- SELECT,INSERT under pg_advisory_xact_lock(81739,0), Detector and Trainer read. Collector has no access; LLM reads the rule set table only (027 below).
-- ops_operational_state is security_invoker, so its readers also need SELECT on the three tables.
GRANT SELECT,INSERT ON ops_rule_set_revisions,ops_active_model_set_revisions,ops_detection_policy_revisions TO powercode_api;
GRANT SELECT ON ops_rule_set_revisions,ops_active_model_set_revisions,ops_detection_policy_revisions TO powercode_detector,powercode_trainer;
-- 027 explain_protocol: LLM compares observed/alert paths with a rule set revision's protocolRules[] (read only).
-- Rule set history only: no active model set, detection policy or ops_operational_state for LLM.
GRANT SELECT ON ops_rule_set_revisions TO powercode_llm;
GRANT SELECT ON ops_operational_state TO powercode_api,powercode_detector,powercode_trainer;
-- 019: cross-transaction incident grouping. Append-only (immutable triggers): Detector writes with
-- SELECT,INSERT under pg_try_advisory_xact_lock(81741,0), API reads. Trainer, LLM and Collector have no access.
-- Detector already reads run_process_decisions, data_observations, data_processes and run_decision_events above.
GRANT SELECT,INSERT ON run_incident_runs,run_incidents,run_incident_members,run_incident_events TO powercode_detector;
GRANT USAGE ON SEQUENCE run_incident_events_id_seq TO powercode_detector;
GRANT SELECT ON run_incident_runs,run_incidents,run_incident_members,run_incident_events TO powercode_api;
-- 022: per-user settings and notification read state (WebUI). API only: settings and layouts are replaced in place,
-- read marks are pruned by the API (DELETE). Notification items are derived at read time, so no other role needs access.
GRANT SELECT,INSERT,UPDATE ON ops_user_notification_settings,ops_user_widget_layouts,ops_user_notification_cursors TO powercode_api;
GRANT SELECT,INSERT,UPDATE,DELETE ON ops_user_notification_reads TO powercode_api;
-- 023: protocol alert actions (WebUI). API only: [keep anomaly] records are insert-only (no UPDATE/DELETE),
-- protocol alert read marks follow the 022 read-mark rules (pruned by the API). Detector does not read either table.
GRANT SELECT,INSERT ON ops_protocol_alert_keeps TO powercode_api;
GRANT SELECT,INSERT,UPDATE,DELETE ON ops_user_protocol_alert_reads TO powercode_api;
-- 028: job notification read marks (WebUI, train/compare job finished). API only, same rules as the 022 read marks
-- (pruned by the API). The 022 settings/cursor column additions are covered by the table-level 022 grants above.
-- The API already reads run_jobs (job list). No other role reads it.
GRANT SELECT,INSERT,UPDATE,DELETE ON ops_user_job_notification_reads TO powercode_api;
-- 024 [제안]: relation recheck search runs (cursor). Append-only: Detector writes with SELECT,INSERT under
-- pg_try_advisory_xact_lock(81742,0). No other role reads it.
GRANT SELECT,INSERT ON run_recheck_runs TO powercode_detector;
GRANT USAGE ON SEQUENCE run_recheck_runs_seq_seq TO powercode_detector;
-- 025: response code dictionary (WebUI rule settings, analysis cause line). API only: dictionary rows are inserted by the
-- import tool (which runs under the API role) and edited in place (no DELETE); the message change log is insert-only.
-- Per-code severity lives in the rule set (hard:transaction-failed), so Detector does not read either table.
GRANT SELECT,INSERT,UPDATE ON ops_response_codes TO powercode_api;
GRANT SELECT,INSERT ON ops_response_code_changes TO powercode_api;
-- 030: Collector operations metrics (contracts/collector-metrics.md). The resources sampler service connects with the
-- collector role (same session owner, no new login to provision): it appends resource/disk samples and prunes its own
-- old rows (DELETE, no UPDATE). The API reads both tables (ops_storage_measurements SELECT is granted above).
-- data_input_origins.ingest_phase and data_observations source time columns are covered by the 009/002 table grants.
GRANT SELECT,INSERT,DELETE ON ops_resource_measurements,ops_storage_measurements TO powercode_collector;
GRANT SELECT ON ops_resource_measurements TO powercode_api;
-- 033: email alerts (contracts/email-alerts.md). API only: admin settings and the scan cursor are replaced in place,
-- alert targets/deliveries are written by the API runner and pruned by it (DELETE). The API already reads
-- run_decision_events, run_process_decisions, data_executions, data_processes and the 019 incident tables. No other role reads them.
GRANT SELECT,INSERT,UPDATE,DELETE ON ops_email_alert_settings,ops_email_alert_cursor,ops_email_alerts,ops_email_alert_incidents,ops_email_deliveries TO powercode_api;
-- 035: trend decisions (contracts/trend-decision.md). Detector appends tick results (INSERT only: past results never change)
-- and opens/updates/closes episodes under pg_try_advisory_xact_lock(81744,0); the API reads both. Trend notification read marks
-- follow the 028 read-mark rules (API only, pruned by the API). The 022 settings/cursor columns are covered by the 022 grants above.
GRANT SELECT,INSERT ON run_trend_decisions TO powercode_detector;
GRANT SELECT,INSERT,UPDATE ON run_trend_episodes TO powercode_detector;
GRANT USAGE ON SEQUENCE run_trend_decisions_id_seq,run_trend_episodes_id_seq TO powercode_detector;
GRANT SELECT ON run_trend_decisions,run_trend_episodes TO powercode_api;
GRANT SELECT,INSERT,UPDATE,DELETE ON ops_user_trend_notification_reads TO powercode_api;
-- 037: web push alerts (contracts/push-alerts.md). API only: device subscriptions are upserted/removed by the signed-in account,
-- the scan cursor is replaced in place, alert targets/deliveries are written by the API runner and pruned by it (DELETE).
-- The runner reads the 022 per-account risk floor (ops_user_notification_settings SELECT is granted above). No other role reads them.
GRANT SELECT,INSERT,UPDATE,DELETE ON ops_push_subscriptions,ops_push_alert_cursor,ops_push_alerts,ops_push_alert_incidents,ops_push_deliveries TO powercode_api;
-- 039: trend rules (contracts/rule-set.md v4, contracts/trend-decision.md v2). Trainer appends window-rule references
-- (job trend_rule_reference, immutable rows); Detector reads them to score rules and writes rule rows into the 035 trend tables
-- (grants above cover the new columns); the API reads references for the rule editor and checks referenceId on save.
GRANT SELECT,INSERT ON ops_trend_rule_references TO powercode_trainer;
GRANT SELECT ON ops_trend_rule_references TO powercode_detector,powercode_api;
-- #78-Q10 defense in depth: no session temp tables through PUBLIC in the database this script runs in
-- (runtime code uses none). The database owner, superusers and explicit TEMP grantees keep TEMP.
DO $$ BEGIN
 EXECUTE format('REVOKE TEMPORARY ON DATABASE %I FROM PUBLIC', current_database());
END $$;
