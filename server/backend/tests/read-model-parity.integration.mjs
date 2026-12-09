// 화면 조회 3종(판정 추이·이상 분석 목록·알림)의 이전 SQL과 새 SQL(038 부분 색인을 쓰는 형태)이 같은 DB 상태에서 같은 결과를 내는지 행 단위로 비교한다.
// 로컬 새 QA DB(qa_read_parity*)에 001~038이 적용돼 있어야 한다. 실행 전 `npm run build`.
// 기준(이전 방식) 질의: 알림 이벤트 CTE는 이전 본문을 이 파일에 고정한다. 판정 추이·목록은 이전 질의의 조립 방식(범위별 2회 합·단일 질의)을 이 파일에 두고,
// 그 재료(SCOPED_OBSERVATIONS·ITEMS_CTE 등)는 운영 모듈의 현재 값을 쓴다 — 이 변경에서 그 재료는 바뀌지 않았고, 나중에 재료가 바뀌어도
// 새 경로(DECISION_TREND_SQL·LIST_ITEMS_CTE)가 같은 규칙을 따르는지 계속 대조하기 위함(재료 자체의 회귀는 각 기능 시험이 본다).
// 경계값: evidence 모양(배열·문자열·빈 객체·JSON null·anomalous null/문자열 "true"/키 없음), 상태별 anomalous(unavailable+true, partial+true/false),
// 관측 하나에 판정 여러 건·구성 필터, 실행 하나에 리비전 여러 건(최신 리비전 판정 없음·리비전마다 범위 다름), live/replay/unknown 범위,
// KST 날짜 경계(자정 직전·자정), 기간 끝 뒤 저장 관측, 작업(중간 기록·교체·실패·대기), 처리 상태·확인 결과·열람, 사건, 프로토콜 검토, 관리자·일반 사용자.
// 마지막으로 038 부분 색인이 새 조회 계획에 쓰이는지(seqscan 끔) 확인한다.
import assert from 'node:assert/strict';
import crypto from 'node:crypto';
import pg from 'pg';
import { fixtureWriters, seedAnalysisFixture, seedAnalysisV04Fixture } from './analysis-fixture.mjs';

const url = process.env.PIPELINE_TEST_DATABASE_URL;
if (!url) throw new Error('PIPELINE_TEST_DATABASE_URL is required');
const parsed = new URL(url);
if (!['localhost', '127.0.0.1'].includes(parsed.hostname) || !/^\/qa_read_parity[a-z_0-9]*$/.test(parsed.pathname)) {
  throw new Error('Only a local qa_read_parity database is permitted');
}
const { ANALYSIS_LIST_REFERENCE_PARTS: L, ANALYSIS_CATEGORIES, ANALYSIS_SIGNALS, ANALYSIS_COMPLETENESS, ANALYSIS_BASES, isAdminCategory, readDecisionList } =
  await import('../dist/services/analysisReadModel.js');
const { SCOPED_OBSERVATIONS, DECISION_TREND_SQL } = await import('../dist/services/operationalReport.js');
const { readNotifications, readUnreadCount, decodeCursor, NOTIFICATION_EVENTS_CTE } = await import('../dist/services/notificationReadModel.js');
const { readDecisionTrend, TREND_TIMEZONE } = await import('../dist/services/operationsReadModel.js');
const { DEFAULT_NOTIFICATION_SETTINGS } = await import('../dist/services/userSettings.js');
const { decisionProtocolReviewSql } = await import('../dist/services/decisionSignal.js');

const pool = new pg.Pool({ connectionString: url, max: 4 });
const id = () => crypto.randomUUID();
const sha = (value) => crypto.createHash('sha256').update(value).digest('hex');
const swapOnce = (text, from, to) => {
  assert.equal(text.split(from).length, 2, `query part not found exactly once: ${from.slice(0, 40)}`);
  return text.replace(from, () => to);
};

// ---- 기준(이전 방식) SQL ----------------------------------------------------------------------------------------------------------
/** 이전 판정 추이(범위 1개, $6 = live|replay): 최신 리비전 관측의 최신 판정에서 evidence를 풀어 센다. */
const LEGACY_TREND_SQL = swapOnce(swapOnce(SCOPED_OBSERVATIONS,
  ` SELECT o.*,d.id AS decision_id,d.status AS decision_status,d.rule_status,d.ml_status,d.evidence,d.decided_at,
 d.source_latency_ms,d.latency_status
`, ` SELECT o.*,d.id AS decision_id,d.status AS decision_status,d.anomalous,d.decided_at
`),
'  SELECT d.* FROM run_process_decisions d ', "  SELECT d.id,d.status,d.decided_at,d.evidence->'anomalous' AS anomalous FROM run_process_decisions d ")
  + `SELECT (decided_at AT TIME ZONE $5)::date::text AS day,count(*)::integer AS total,
 count(*) FILTER(WHERE decision_status<>'unavailable' AND
   (anomalous='true'::jsonb OR (decision_status='complete' AND anomalous='false'::jsonb)))::integer AS decidable,
 count(*) FILTER(WHERE decision_status<>'unavailable' AND anomalous='true'::jsonb)::integer AS alarms
 FROM cohort GROUP BY 1`;

/** 이전 알림 이벤트 CTE(ev·x·r): 판정마다 evidence를 풀어 이상 여부·신호를 정한다. */
const RATED = (risk) => `coalesce(${risk}->>'status'='rated' AND ${risk}->>'level' IN ('critical','warning','info'),false)`;
const LEGACY_EVENTS_CTE = `ev AS (
  SELECT e.id AS seq,e.event_kind AS kind,e.created_at,d.id AS decision_id,coalesce(d.job_id,i.job_id) AS job_id,d.status::text AS status,
    CASE WHEN e.event_kind='final' THEN d.evidence WHEN e.event_kind IN ('first_anomaly','evidence_added') THEN i.payload END AS snap
  FROM top JOIN run_decision_events e ON e.id>top.lo
  LEFT JOIN run_process_decisions d ON e.event_kind='final' AND d.id=e.decision_id
  LEFT JOIN run_decision_interims i ON e.event_kind<>'final' AND i.id=e.interim_id
  WHERE (e.event_kind='final' AND d.id IS NOT NULL) OR (e.event_kind<>'final' AND i.id IS NOT NULL)
), x AS (
  SELECT ev.seq,ev.kind,ev.created_at,ev.decision_id,ev.job_id,ev.status,f.anomalous,
    CASE WHEN f."schemaVersion"='4'::jsonb AND jsonb_typeof(f.composite)='object' THEN f.composite END AS composite
  FROM ev CROSS JOIN LATERAL jsonb_to_record(coalesce(
    jsonb_path_query_first(ev.snap,'strict $ ? (@.type() == "object")','{}',true),'{}')) AS f(anomalous jsonb,"schemaVersion" jsonb,composite jsonb)
), r AS (
  SELECT x.seq,x.kind,x.created_at,x.decision_id,x.job_id,x.status,
    coalesce('job:'||x.job_id::text,'decision:'||x.decision_id::text) AS item_key,
    CASE WHEN x.kind='final' THEN coalesce(x.status<>'unavailable' AND x.anomalous='true'::jsonb,false)
      ELSE x.kind IN ('first_anomaly','evidence_added') END AS anomaly,
    CASE WHEN x.kind<>'final' THEN NULL WHEN x.status<>'unavailable' AND x.anomalous='true'::jsonb THEN 'yes'
      WHEN x.status='complete' AND x.anomalous='false'::jsonb THEN 'no' ELSE 'unknown' END AS final_signal,
    CASE WHEN x.composite->>'grade' IN ('anomaly','anomaly_sign','normal','undetermined') THEN x.composite->>'grade' END AS grade,
    CASE WHEN ${RATED("x.composite->'risk'")} THEN x.composite->'risk'->>'level' END AS risk_level,
    (NOT ${RATED("x.composite->'risk'")} OR CASE WHEN jsonb_typeof(x.composite->'risk'->'unratedMethods')='array'
      THEN jsonb_array_length(x.composite->'risk'->'unratedMethods')>0 ELSE false END) AS has_unrated
  FROM x
)`;
let legacySwaps = 0;
/** 알림 질의의 이벤트 CTE만 이전 본문으로 바꿔 보내는 연결(나머지 SQL·인자는 같다). */
/** 프로토콜 CTE에 새로 붙인 038 술어 조건(이전 본문에는 없음). 이전 본문 = 이 조건을 뺀 글자. */
const PROTOCOL_ADDED = ` AND ${decisionProtocolReviewSql('d')} AND (jsonb_typeof(d.evidence->'protocolReview')`;
const PROTOCOL_LEGACY = ` AND (jsonb_typeof(d.evidence->'protocolReview')`;
const legacyNotificationDb = { query: (text, values) => {
  if (text.includes(NOTIFICATION_EVENTS_CTE)) {
    legacySwaps += 1;
    return pool.query(swapOnce(swapOnce(text, NOTIFICATION_EVENTS_CTE, LEGACY_EVENTS_CTE), PROTOCOL_ADDED, PROTOCOL_LEGACY), values);
  }
  return pool.query(text, values);
} };

/** 이전 목록 질의(한 질의: 건수·페이지 항목 JSON). 결과는 새 함수의 causes·mlModels 덧붙이기 전 값과 비교한다. */
async function legacyReadDecisionList(filter, actorId, admin) {
  const conditions = [L.CATEGORY_SQL[filter.category]];
  const values = [];
  let searchCte = '';
  if (filter.q) {
    values.push(filter.q.toLowerCase());
    const p = `$${values.length}`;
    conditions.push(`(${['i.id::text', 'i.job_id::text', 'i.transaction_id', 'i.process_id']
      .map((field) => `strpos(lower(${field}),${p})>0`).join(' OR ')} OR ${L.SEARCH_INTERFACE_SQL('i', p)})`);
    searchCte = `, ${L.SEARCH_INTERFACE_CTE(p)}`;
  }
  if (filter.signal) conditions.push(L.SIGNAL_SQL[filter.signal]);
  if (filter.completeness) { values.push(filter.completeness); conditions.push(`status=$${values.length}`); }
  if (filter.basis) conditions.push(L.BASIS_SQL(filter.basis));
  values.push(actorId);
  const actor = `$${values.length}`;
  values.push(filter.pageSize, (filter.page - 1) * filter.pageSize);
  const direction = filter.sort === 'oldest' ? 'ASC' : 'DESC';
  const counts = ANALYSIS_CATEGORIES.filter((key) => admin || !isAdminCategory(key))
    .map((key) => `'${key}',count(*) FILTER (WHERE ${L.CATEGORY_SQL[key]})::integer`).join(',');
  const { rows: [row] } = await pool.query(`WITH ${L.ITEMS_CTE}${searchCte}, filtered AS (SELECT * FROM items i WHERE ${conditions.join(' AND ')})
    SELECT (SELECT jsonb_build_object(${counts}) FROM items) AS counts,
      (SELECT count(*)::integer FROM filtered) AS total,
      (SELECT to_char(max(decided_at) AT TIME ZONE 'UTC','YYYY-MM-DD"T"HH24:MI:SS.US"Z"') FROM items) AS "latestDecidedAt",
      (SELECT coalesce(max(id),0)::text FROM run_decision_events) AS "latestEventId",
      (SELECT coalesce(jsonb_agg(item ORDER BY n),'[]'::jsonb) FROM (
         SELECT ${L.ITEM_JSON('f')} || jsonb_build_object('unread',${L.UNREAD_SQL(actor)}) AS item,
                row_number() OVER (ORDER BY occurred_at ${direction},id ${direction}) AS n
           FROM (SELECT * FROM filtered ORDER BY occurred_at ${direction},id ${direction}
                 LIMIT $${values.length - 1} OFFSET $${values.length}) f) page) AS items`, values);
  return {
    counts: Object.fromEntries(ANALYSIS_CATEGORIES.map((key) => [key, row.counts[key] ?? null])), total: row.total, page: filter.page, pageSize: filter.pageSize,
    latestDecidedAt: row.latestDecidedAt ?? null, latestEventId: row.latestEventId, items: row.items,
  };
}

try {
  assert.equal(Number((await pool.query('SELECT count(*) AS n FROM run_decision_events')).rows[0].n), 0, 'use a new qa_read_parity database');
  const indexes = (await pool.query(`SELECT indexname FROM pg_indexes WHERE tablename='run_process_decisions' AND indexname IN
    ('run_process_decisions_decided_idx','run_process_decisions_signal_yes_idx','run_process_decisions_signal_unknown_idx','run_process_decisions_protocol_review_idx')
    ORDER BY 1`)).rows.map((row) => row.indexname);
  assert.equal(indexes.length, 4, `038 indexes present: ${indexes}`);

  // 1) 시험 데이터: 이상 분석 시험 기본 데이터(이전 형식·v4·작업) + 아래 경계값.
  const fixture = await seedAnalysisFixture(pool, { legacy: 6 });
  await seedAnalysisV04Fixture(pool, { sourceId: fixture.sourceId });
  const S = fixture.sourceId, C = fixture.configId, C2 = id();
  const actor = 'parity-user', other = 'parity-admin';
  const client = await pool.connect();
  const out = { decisions: {}, jobs: {} };
  let T0;
  try {
    await client.query('BEGIN');
    await client.query(`INSERT INTO ml_config_versions(id,source_id,configuration_spec,explanation_spec,content_hash,created_by_actor_id,created_at)
      VALUES($1,$2,'{}','{}',$3,'parity',clock_timestamp())`, [C2, S, sha(C2)]);
    const replay = id(), apiRun = id(), csvRun = id();
    await client.query(`INSERT INTO data_input_replays(id,source_id,replay_key,status,manifest_hash) VALUES($1,$2,'parity','ready','h')`, [replay, S]);
    await client.query(`INSERT INTO ops_input_runs(id,source_id,mode,replay_id,settings,status) VALUES($1,$2,'api',NULL,'{}','running'),($3,$2,'csv',$4,'{}','running')`,
      [apiRun, S, csvRun, replay]);
    const origin = (observation, mode) => client.query(`INSERT INTO data_input_origins(observation_id,run_id,mode,namespace) VALUES($1,$2,$3,'parity')`,
      [observation, mode === 'api' ? apiRun : csvRun, mode]);
    ({ rows: [{ t0: T0 }] } = await client.query(`SELECT (date_trunc('day',clock_timestamp() AT TIME ZONE $1) AT TIME ZONE $1) AS t0`, [TREND_TIMEZONE]));
    const w = fixtureWriters(client, S, C, out);
    let serial = 0;
    /** PROCESS 관측 1건(실행 지정 가능, 저장 시각 지정). */
    const observe = async (execution, revision, persistedAt) => {
      serial += 1;
      const observation = id();
      if (!execution) {
        execution = id();
        await client.query(`INSERT INTO data_executions(id,source_id,layer,execution_key,key_parts,key_contract_version,first_observed_at)
          VALUES($1,$2,'P',$3,'{}','v1',clock_timestamp())`, [execution, S, `parity-${execution}`]);
      }
      await client.query(`INSERT INTO data_observations(id,source_id,layer,execution_id,revision_no,dedup_key,content_hash,
          api_received_at,persisted_at,clock_status,parsed_times,allowed_values,quality_flags,missing_fields)
        VALUES($1,$2,'P',$3,$4,$5,$6,$7,$7,'unknown','{}','{}','[]','[]')`, [observation, S, execution, revision, `P:${observation}`, sha(observation), persistedAt]);
      await client.query(`INSERT INTO data_processes(observation_id,transaction_id,process_id,channel_id,status,response_code)
        VALUES($1,$2,'PX1','CH-01','S','0000')`, [observation, `TX-parity-${serial}`]);
      return { obs: observation, execution };
    };
    /** 작업 없는 판정 1건(판정 시각·구성 지정). */
    const decide = async (target, status, evidence, decidedAt, config = C, decisionId = id()) => {
      await client.query(`INSERT INTO run_process_decisions(id,execution_id,process_observation_id,config_version_id,input_manifest_hash,status,rule_status,ml_status,
          anomaly_score,evidence,decided_at,latency_status) VALUES($1,$2,$3,$4,$5,$6,'succeeded','succeeded',0.42,$7::jsonb,$8,'unavailable')`,
      [decisionId, target.execution, target.obs, config, sha(decisionId), status, JSON.stringify(evidence), decidedAt]);
      return decisionId;
    };
    const ago = (minutes) => new Date(Date.now() - minutes * 60_000).toISOString();
    const v4 = (anomalous, level = 'warning', grade = 'anomaly') => ({ schemaVersion: 4, anomalous,
      composite: { status: 'complete', anomalous, grade: anomalous ? grade : 'normal', basisMethods: ['hard:process-status'],
        risk: anomalous ? { policy: 'risk-max-v1', status: level ? 'rated' : 'unrated', level, determinedBy: [], unratedMethods: level ? [] : ['ml:iforest'] }
          : { policy: 'risk-max-v1', status: 'not_applicable', level: null, determinedBy: [], unratedMethods: [] } } });

    // evidence 모양·상태 경계(각자 실행·관측, live 범위).
    const shapes = [
      ['evArray', 'complete', []], ['evString', 'complete', 'x'], ['evEmpty', 'complete', {}], ['evJsonNull', 'complete', null],
      ['evNullKey', 'complete', { anomalous: null }], ['evStrTrue', 'complete', { anomalous: 'true' }], ['evNumber', 'complete', { anomalous: 1 }],
      ['evUnavailTrue', 'unavailable', { anomalous: true }], ['evUnavailFalse', 'unavailable', { anomalous: false }],
      ['evPartialTrue', 'partial', v4(true, 'critical')], ['evPartialFalse', 'partial', { anomalous: false }],
      ['evCompleteTrue', 'complete', v4(true, null, 'anomaly_sign')], ['evCompleteFalse', 'complete', v4(false)],
      ['evArrayTrue', 'complete', [{ anomalous: true }]],
      ['evNum', 'complete', 5], ['evBool', 'complete', true], ['evStrFalse', 'complete', { anomalous: 'false' }],
      // 정상(anomalous=false)인데 저장 등급·위험도가 이상처럼 보이는 값: 정상으로 세고 등급·위험도는 쓰지 않아야 한다.
      ['evNormalCritical', 'complete', { ...v4(false), composite: { ...v4(false).composite, grade: 'anomaly_sign',
        risk: { policy: 'risk-max-v1', status: 'rated', level: 'critical', determinedBy: ['hard:process-status'], unratedMethods: [] } } }],
    ];
    const T = {};
    for (const [index, [name, status, evidence]] of shapes.entries()) {
      T[name] = await observe(null, 1, ago(120 + index));
      T[name].decision = await decide(T[name], status, evidence, ago(60 + index));
      await origin(T[name].obs, index % 3 === 2 ? 'csv' : 'api');
    }
    // 관측 하나에 판정 여러 건: 나중 판정이 이상 신호 → 정상(이전 판정은 집계·알림에서 대체됨), 이전 판정만 다른 구성.
    await decide(T.evPartialTrue, 'complete', v4(false), ago(30));
    await decide(T.evCompleteFalse, 'complete', v4(true, 'info'), ago(29));
    await decide(T.evArray, 'complete', v4(true, 'critical'), ago(28), C2);
    // 같은 관측·같은 판정 시각 판정 2건(구성 다름) — 순서는 id로 갈린다. id를 고정해 큰 id(이상)가 최신, 작은 id(정상)가 아님을 매번 가른다.
    const tie = ago(25);
    await decide(T.evBool, 'complete', v4(false), tie, C2, '7f000000-0000-4000-8000-000000000001');
    await decide(T.evBool, 'complete', v4(true, 'warning'), tie, C, '7f000000-0000-4000-8000-000000000002');
    // 옛 리비전 판정만 기간 안·최신 리비전 판정은 기간 밖(뒤 / 앞).
    const oldIn = await observe(null, 1, ago(200));
    await origin(oldIn.obs, 'api');
    await decide(oldIn, 'complete', v4(true, 'critical'), ago(100));
    const newLater = await observe(oldIn.execution, 2, ago(150));
    await origin(newLater.obs, 'api');
    await decide(newLater, 'complete', v4(false), ago(5));
    const oldIn2 = await observe(null, 1, ago(200));
    await origin(oldIn2.obs, 'csv');
    await decide(oldIn2, 'complete', v4(true, 'info'), ago(30));
    const newEarlier = await observe(oldIn2.execution, 2, ago(190));
    await origin(newEarlier.obs, 'csv');
    await decide(newEarlier, 'partial', { anomalous: false }, ago(180));
    // 최신 리비전은 범위 미확인(origin 없음), 옛 리비전은 live → live 순위에서는 옛 리비전이 최신.
    const liveOld = await observe(null, 1, ago(90));
    await origin(liveOld.obs, 'api');
    await decide(liveOld, 'complete', v4(true, 'warning'), ago(45));
    await decide(await observe(liveOld.execution, 2, ago(80)), 'complete', v4(false), ago(44));
    // 실행 하나에 리비전 여러 건: 최신 리비전에 판정(이상) / 최신 리비전에 판정 없음 / 리비전마다 범위가 다름(api → csv).
    const r2 = await observe(T.evStrTrue.execution, 2, ago(50));
    await origin(r2.obs, 'api');
    const r2Decision = await decide(r2, 'complete', v4(true, 'warning'), ago(20));
    await origin((await observe(T.evEmpty.execution, 2, ago(50))).obs, 'api');
    const r3 = await observe(T.evUnavailTrue.execution, 2, ago(50));
    await origin(r3.obs, 'csv');
    await decide(r3, 'complete', v4(true, 'critical'), ago(19));
    // 범위 없는 관측(unknown)·리비전 2가 기간 끝 뒤 저장(기간을 짧게 잡은 비교에서 리비전 1이 최신).
    const unknownScope = await observe(null, 1, ago(48));
    await decide(unknownScope, 'complete', v4(true), ago(18));
    // KST 날짜 경계: 자정 1µs 전·자정 정각·하루 전 자정, 각각 이상 / 정상 / 미확인.
    for (const [offset, status, evidence, mode] of [["-interval '1 microsecond'", 'complete', v4(true, 'warning'), 'api'], ["+interval '0'", 'complete', v4(false), 'api'],
      ["-interval '1 day'", 'partial', { anomalous: false }, 'csv'], ["-interval '1 day'-interval '1 microsecond'", 'complete', v4(true, 'critical'), 'csv']]) {
      const at = (await client.query(`SELECT ($1::timestamptz${offset}) AS at`, [T0])).rows[0].at;
      const target = await observe(null, 1, new Date(T0.getTime() - 3 * 86_400_000).toISOString());
      await origin(target.obs, mode);
      await decide(target, status, evidence, at.toISOString());
    }
    // 작업 판정(알림·목록): 중간 기록 → 최종 이상 / 중간 기록 → 최종 정상 / 중간 기록 뒤 실패.
    for (const [name, final] of [['jobYes', v4(true, 'critical')], ['jobNo', v4(false)], ['jobFail', null]]) {
      const job = await w.detectJob(name, 15);
      await origin(job.obs, 'api');
      const att = await w.attempt(job, 1);
      await w.interim(job, att, 'first_anomaly', v4(true, 'warning'));
      if (final) await w.jobDecision(job, att, 'complete', final); else await w.failJob(job, att);
    }
    // 처리 상태·확인 결과·열람.
    const target = fixture.decisions.anomaly.id;
    await client.query(`INSERT INTO run_decision_workflow_events(id,decision_id,seq,from_state,to_state,actor_id) VALUES($1,$3,1,'detected','open',$4),($2,$3,2,'open','resolved',$4)`,
      [id(), id(), target, other]);
    await client.query(`INSERT INTO run_decision_feedback(id,decision_id,kind,reason,actor_id,outcome) VALUES($1,$2,'action','parity','parity-admin','actual-anomaly')`, [id(), target]);
    await client.query(`INSERT INTO run_decision_workflow_events(id,decision_id,seq,from_state,to_state,actor_id) VALUES($1,$2,1,'detected','open',$3)`,
      [id(), T.evPartialTrue.decision, other]);
    await client.query('INSERT INTO run_decision_reads(decision_id,actor_id) VALUES($1,$2),($3,$2)', [target, actor, T.evCompleteTrue.decision]);
    // 확인 결과 normal·undetermined(처리 완료).
    for (const [decisionId, outcome] of [[T.evCompleteTrue.decision, 'normal'], [r2Decision, 'undetermined']]) {
      await client.query(`INSERT INTO run_decision_workflow_events(id,decision_id,seq,from_state,to_state,actor_id) VALUES($1,$3,1,'detected','open',$4),($2,$3,2,'open','resolved',$4)`,
        [id(), id(), decisionId, other]);
      await client.query(`INSERT INTO run_decision_feedback(id,decision_id,kind,reason,actor_id,outcome) VALUES($1,$2,'action','parity',$3,$4)`, [id(), decisionId, other, outcome]);
    }
    // 작업 알림(관리자): training 큐 train 성공·compare 실패.
    for (const [kind, status] of [['train', 'succeeded'], ['compare', 'failed']]) {
      const jobId = id(), attemptId = id();
      await client.query(`INSERT INTO run_jobs(id,kind,status,requested_by_actor_id,requester_role,idempotency_key,request_hash,input_spec,max_attempts,attempt_count,
          next_run_at,created_at,contract_version,queue,producer_kind,producer_key)
        VALUES($1,$2::text::job_kind,'queued',$3,'admin',$4,$5,$6::jsonb,3,0,clock_timestamp(),clock_timestamp(),'v03','training','user',$3)`,
      [jobId, kind, other, id(), id(), JSON.stringify({ kind })]);
      await client.query(`INSERT INTO run_job_attempts(id,job_id,attempt_no,status,worker_id,lease_token,lease_until,started_at)
        VALUES($1,$2,1,'running','parity',$3,clock_timestamp()+interval '10 minutes',clock_timestamp())`, [attemptId, jobId, id()]);
      await client.query(`UPDATE run_jobs SET status='running',attempt_count=1,current_attempt_id=$2 WHERE id=$1`, [jobId, attemptId]);
      await client.query(`UPDATE run_jobs SET status=$2::text::job_status,error_code=$3,finished_at=clock_timestamp()-interval '12 minutes' WHERE id=$1`,
        [jobId, status, status === 'failed' ? 'comparison_all_items_failed' : null]);
      await client.query(`UPDATE run_job_attempts SET status=$2::text::attempt_status,finished_at=clock_timestamp() WHERE id=$1`, [attemptId, status]);
    }
    // 시계열 알림: 열린 구간 1개.
    const trendVersion = id();
    await client.query(`INSERT INTO ml_config_versions(id,source_id,configuration_spec,explanation_spec,content_hash,created_by_actor_id,created_at)
      VALUES($1,$2,'{}','{}',$3,'parity',clock_timestamp())`, [trendVersion, S, sha(trendVersion)]);
    await client.query(`INSERT INTO run_trend_episodes(source_id,adapter_type,process_id,method_id,model_version_id,lookback_minutes,opened_at,
        first_tick_at,last_anomalous_tick_at,status,closed_at,anomalous_ticks,max_score)
      VALUES($1,'FILE','P20','ml:trend-iforest',$2,3,date_trunc('minute',clock_timestamp())-interval '20 minutes'+interval '125 seconds',
        date_trunc('minute',clock_timestamp())-interval '20 minutes',date_trunc('minute',clock_timestamp())-interval '20 minutes','open',NULL,1,0.7)`, [S, trendVersion]);
    // 사건 1개(구성원 2건)·프로토콜 검토 판정 2건(형식 맞음·버전 다름).
    const incident = id(), run = id();
    await client.query(`INSERT INTO run_incidents(id,source_id,criteria,criteria_version,group_key,time_basis,opened_at,added_by_run)
      VALUES($1,$2,'{"gapSeconds":300}','incident-gap-v1','response_code:E500','decided_at',clock_timestamp()-interval '10 minutes',$3)`, [incident, S, run]);
    await client.query(`INSERT INTO run_incident_members(decision_id,incident_id,occurred_at,occurred_basis,added_by_run)
      VALUES($1,$3,clock_timestamp(),'decided_at',$4),($2,$3,clock_timestamp(),'decided_at',$4)`, [T.evCompleteTrue.decision, T.evStrTrue.decision, incident, run]);
    await client.query(`INSERT INTO run_incident_runs(id,source_id,criteria_version,cursor_from,cursor_to,added_members,opened_incidents,merged_incidents,started_at)
      VALUES($1,$2,'incident-gap-v1',0,0,2,1,0,clock_timestamp())`, [run, S]);
    const review = (version) => ({ version, kind: 'interface_unregistered', interfaceId: 'IF_PARITY', protocolRuleId: null, ruleSetRevision: 1,
      transactionObservationId: id(), routes: [], routesReason: 'chain_broken', endpoints: { start: null, end: null, matchesRoutes: null, ambiguous: false } });
    for (const version of [1, 2]) {
      const p = await observe(null, 1, ago(9));
      await decide(p, 'complete', { ...v4(version === 1, 'warning'), protocolReview: review(version) }, ago(8));
    }
    // protocolReview가 객체가 아닌 판정(null·배열): 038 술어 밖, 프로토콜 항목 없음.
    for (const protocolReview of [null, [review(1)]]) {
      const p = await observe(null, 1, ago(9));
      await decide(p, 'complete', { ...v4(true, 'warning'), protocolReview }, ago(7.5));
    }
    await client.query('COMMIT');
  } catch (error) {
    await client.query('ROLLBACK');
    throw error;
  } finally { client.release(); }
  let readItems = [], readThrough = null;
  // 알림 읽음: 사용자 모두 읽음 경계 = 이벤트 중간, 항목별 읽음 2건(경계 뒤 판정) → 보기 unread·all이 달라진다.
  {
    const { rows: [{ mid, top }] } = await pool.query('SELECT (max(id)/2)::bigint AS mid, max(id) AS top FROM run_decision_events');
    await pool.query('INSERT INTO ops_user_notification_cursors(actor_id,read_through) VALUES($1,$2),($3,$4)', [actor, mid, other, Number(mid) + 3]);
    // 읽음 행은 실제 알림 항목(경계 뒤 이상 신호 판정, 사건 구성원 아님)을 가리킨다.
    const { rows: late } = await pool.query(`SELECT e.id, e.decision_id FROM run_decision_events e JOIN run_process_decisions d ON d.id=e.decision_id
      WHERE e.id>$1 AND e.event_kind='final' AND d.job_id IS NULL AND d.status<>'unavailable' AND d.evidence->'anomalous'='true'::jsonb
        AND NOT EXISTS (SELECT 1 FROM run_incident_members m WHERE m.decision_id=d.id) ORDER BY e.id DESC LIMIT 2`, [Number(mid) + 3]);
    assert.equal(late.length, 2, 'two anomalous decisions after the read boundary');
    readItems = late.map((row) => ({ key: `decision:${row.decision_id}`, seq: String(row.id) }));
    readThrough = String(mid);
    for (const row of late) {
      for (const who of [actor, other]) {
        await pool.query('INSERT INTO ops_user_notification_reads(actor_id,item_key,read_seq) VALUES($1,$2,$3)', [who, `decision:${row.decision_id}`, row.id]);
      }
    }
    assert.ok(Number(top) > Number(mid) + 5, 'events after the read boundary');
  }
  await pool.query('ANALYZE');
  const signals = (await pool.query(`SELECT
      count(*) FILTER (WHERE status<>'unavailable' AND evidence->'anomalous'='true'::jsonb)::int AS yes,
      count(*) FILTER (WHERE status='complete' AND evidence->'anomalous'='false'::jsonb)::int AS no,
      count(*)::int AS total FROM run_process_decisions`)).rows[0];
  assert.ok(signals.yes > 5 && signals.no > 5 && signals.total - signals.yes - signals.no > 5, `fixture covers yes/no/unknown: ${JSON.stringify(signals)}`);

  // 2) 판정 추이: 이전(범위별 2회 합) vs 새(1회) — 기간·구성 필터 조합. 같은 스냅샷에서 비교.
  const trendLegacy = async (db, params) => {
    const byDay = new Map();
    for (const scope of ['live', 'replay']) {
      for (const row of (await db.query(LEGACY_TREND_SQL, [...params, scope])).rows) {
        const day = byDay.get(row.day) ?? { day: row.day, total: 0, decidable: 0, alarms: 0 };
        day.total += row.total; day.decidable += row.decidable; day.alarms += row.alarms;
        byDay.set(row.day, day);
      }
    }
    return [...byDay.values()].sort((a, b) => a.day.localeCompare(b.day));
  };
  const day = 86_400_000, now = new Date();
  const windows = [
    ['30d', new Date(T0.getTime() - 29 * day), now], ['3d', new Date(T0.getTime() - 2 * day), now], ['today', T0, now],
    ['yesterday', new Date(T0.getTime() - day), T0], ['before-midnight', new Date(T0.getTime() - day), new Date(T0.getTime() + 1)],
    ['last-40m', new Date(now.getTime() - 40 * 60_000), now], ['until-55m', new Date(T0.getTime() - 2 * day), new Date(now.getTime() - 55 * 60_000)],
  ];
  let trendRows = 0;
  const tx = await pool.connect();
  try {
    await tx.query('BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY');
    for (const [name, from, until] of windows) {
      for (const config of [null, C, C2]) {
        const params = [S, config, from.toISOString(), until.toISOString(), TREND_TIMEZONE];
        const expected = await trendLegacy(tx, params);
        const actual = (await tx.query(DECISION_TREND_SQL, params)).rows.sort((a, b) => a.day.localeCompare(b.day));
        assert.deepEqual(actual, expected, `trend ${name} config=${config}`);
        trendRows += expected.reduce((sum, row) => sum + row.total, 0);
      }
    }
    await tx.query('COMMIT');
  } finally { tx.release(); }
  assert.ok(trendRows > 20, `trend windows count decisions: ${trendRows}`);
  // readDecisionTrend(원천 전체 합·기간 계산): 이전 SQL로 같은 기간을 센 값과 같다.
  const trend = await readDecisionTrend(pool, 30);
  const legacyTrend = await trendLegacy(pool, [S, null, trend.from, trend.until, TREND_TIMEZONE]);
  for (const item of trend.items) {
    const expected = legacyTrend.find((row) => row.day === item.day) ?? { total: 0, decidable: 0, alarms: 0 };
    assert.deepEqual([item.decisionCount, item.anomalySignalRatio, item.unavailableRatio],
      [expected.total, expected.decidable ? expected.alarms / expected.decidable : null, expected.total ? (expected.total - expected.decidable) / expected.total : null],
      `readDecisionTrend ${item.day}`);
  }

  // 3) 이상 분석 목록: 분류 전체 × 정렬·페이지, 신호·완성도·근거·검색어 조건. 관리자·일반 사용자.
  const strip = (result) => ({ ...result, observedAt: undefined, items: result.items.map(({ causes, mlModels, ...item }) => item) });
  const filters = [];
  for (const category of ANALYSIS_CATEGORIES) {
    filters.push({ category, sort: 'newest', page: 1, pageSize: 20 }, { category, sort: 'oldest', page: 2, pageSize: 5 });
  }
  for (const signal of ANALYSIS_SIGNALS) filters.push({ category: 'all', signal, sort: 'newest', page: 1, pageSize: 20 });
  for (const completeness of ANALYSIS_COMPLETENESS) filters.push({ category: 'all', completeness, sort: 'newest', page: 1, pageSize: 20 });
  for (const basis of ANALYSIS_BASES) filters.push({ category: 'all', basis, sort: 'oldest', page: 1, pageSize: 20 });
  for (const q of ['tx-parity', 'IF-ORD-2', 'p0', fixture.decisions.anomaly.id.slice(0, 8), 'zz-none']) {
    filters.push({ category: 'all', q, sort: 'newest', page: 1, pageSize: 10 }, { category: 'risk_all', q, sort: 'newest', page: 1, pageSize: 10 });
  }
  filters.push({ category: 'all', sort: 'newest', page: 99, pageSize: 20 });
  let listItems = 0;
  for (const raw of filters) {
    const filter = { q: '', signal: null, completeness: null, basis: null, ...raw };
    for (const [who, admin] of [[actor, false], [other, true]]) {
      if (!admin && isAdminCategory(filter.category)) continue;
      const expected = await legacyReadDecisionList(filter, who, admin);
      const actual = strip(await readDecisionList(pool, filter, who, admin));
      assert.deepEqual(actual, { ...expected, observedAt: undefined }, `list ${JSON.stringify(raw)} admin=${admin}`);
      listItems += expected.items.length;
    }
  }
  assert.ok(listItems > 100, `list comparisons cover items: ${listItems}`);

  // 4) 알림·미확인 수: 이벤트 CTE만 이전 본문으로 바꾼 같은 질의와 비교. 설정·범위·보기·쪽 넘김·관리자(프로토콜·작업·시계열 포함).
  const fixedNow = () => new Date('2026-01-01T00:00:00.000Z');
  const settingsList = [DEFAULT_NOTIFICATION_SETTINGS,
    { ...DEFAULT_NOTIFICATION_SETTINGS, decisionBasis: 'final_any' }, { ...DEFAULT_NOTIFICATION_SETTINGS, decisionBasis: 'final_complete' },
    { ...DEFAULT_NOTIFICATION_SETTINGS, minRiskLevel: 'warning', includeUnrated: false }, { ...DEFAULT_NOTIFICATION_SETTINGS, minRiskLevel: 'critical' }];
  let notificationItems = 0;
  const seenTypes = new Set(), totals = new Map();
  for (const settings of settingsList) {
    for (const [who, flags] of [[actor, {}], [other, { protocol: true, jobs: true, trend: true }]]) {
      for (const windowEvents of [5000, 7]) {
        for (const view of ['all', 'unread']) {
          let cursor = null;
          for (let pageNo = 0; pageNo < 20; pageNo += 1) {
            const options = { view, limit: 4, cursor, windowEvents, ...flags };
            const before = legacySwaps;
            const expected = await readNotifications(legacyNotificationDb, who, settings, options, fixedNow);
            assert.equal(legacySwaps, before + 1, 'legacy events CTE swapped in');
            const actual = await readNotifications(pool, who, settings, options, fixedNow);
            assert.deepEqual(actual, expected, `notifications ${JSON.stringify({ settings, who, windowEvents, view, pageNo })}`);
            notificationItems += expected.items.length;
            for (const item of expected.items) seenTypes.add(item.type);
            if (pageNo === 0) totals.set(`${JSON.stringify(settings)}|${who}|${windowEvents}|${view}`, expected.total);
            if (!expected.nextCursor) break;
            cursor = decodeCursor(expected.nextCursor);
          }
          const args = [who, settings, windowEvents, Boolean(flags.protocol), Boolean(flags.jobs), Boolean(flags.trend)];
          assert.deepEqual(await readUnreadCount(pool, ...args), await readUnreadCount(legacyNotificationDb, ...args), `unread ${who} ${windowEvents}`);
        }
      }
    }
  }
  assert.ok(notificationItems > 50, `notification comparisons cover items: ${notificationItems}`);
  for (const type of ['decision', 'incident', 'protocol', 'job', 'trend']) assert.ok(seenTypes.has(type), `notification type ${type} compared`);
  assert.ok([...totals].some(([key, total]) => key.endsWith('|all') && totals.get(key.replace(/\|all$/, '|unread')) < total),
    'read rows and cursor make unread differ from all');
  // 읽음 행 자체의 효과: 경계(read_through) 뒤 항목 가운데 읽음 행이 있는 항목이 all에는 있고 unread에는 없다.
  {
    const options = { limit: 50, cursor: null };
    const all = await readNotifications(pool, actor, DEFAULT_NOTIFICATION_SETTINGS, { ...options, view: 'all' }, fixedNow);
    const unread = await readNotifications(pool, actor, DEFAULT_NOTIFICATION_SETTINGS, { ...options, view: 'unread' }, fixedNow);
    assert.equal(all.readThrough, readThrough);
    for (const read of readItems) {
      const shown = all.items.find((item) => item.key === read.key);
      assert.ok(shown && BigInt(shown.seq) > BigInt(readThrough) && shown.unread === false, `read row hides ${read.key} from unread (all: ${JSON.stringify(shown)})`);
      assert.ok(!unread.items.some((item) => item.key === read.key), `${read.key} not in unread view`);
    }
  }

  // 5) 038 부분 색인이 새 조회 계획에 쓰인다(작은 시험 표라 seqscan만 끈다 — 운영 크기 계획은 별도 측정).
  const plan = async (sql, params) => {
    const c = await pool.connect();
    try {
      await c.query('BEGIN');
      await c.query('SET LOCAL enable_seqscan = off');
      const text = (await c.query(`EXPLAIN ${sql}`, params)).rows.map((row) => row['QUERY PLAN']).join('\n');
      await c.query('ROLLBACK');
      return text;
    } finally { c.release(); }
  };
  const trendPlan = await plan(DECISION_TREND_SQL, [S, null, windows[0][1].toISOString(), now.toISOString(), TREND_TIMEZONE]);
  for (const name of ['signal_yes_idx', 'signal_unknown_idx']) assert.match(trendPlan, new RegExp(`run_process_decisions_${name}`), `trend plan uses ${name}\n${trendPlan}`);
  let captured = [];
  const capture = { query: (text, values) => { captured.push([text, values]); return pool.query(text, values); } };
  await readNotifications(capture, other, DEFAULT_NOTIFICATION_SETTINGS, { view: 'all', limit: 20, cursor: null, protocol: true, jobs: true, trend: true }, fixedNow);
  const notificationPlan = await plan(...captured[0]);
  for (const name of ['signal_yes_idx', 'signal_unknown_idx', 'protocol_review_idx']) {
    assert.match(notificationPlan, new RegExp(`run_process_decisions_${name}`), `notification plan uses ${name}`);
  }
  captured = [];
  const captureClient = { connect: async () => {
    const c = await pool.connect();
    return { query: (text, values) => { captured.push([text, values]); return c.query(text, values); }, release: () => c.release() };
  } };
  await readDecisionList(captureClient, { category: 'risk_all', q: '', signal: null, completeness: null, basis: null, sort: 'newest', page: 1, pageSize: 10 }, other, true);
  const listPlan = await plan(...captured.find(([text]) => text.includes('grouped AS')));
  for (const name of ['signal_yes_idx', 'signal_unknown_idx']) assert.match(listPlan, new RegExp(`run_process_decisions_${name}`), `list plan uses ${name}`);
  console.log(JSON.stringify({ ok: true, trendWindows: windows.length * 3, trendRows, listFilters: filters.length, listItems, notificationItems, signals }));
} finally {
  await pool.end();
}
