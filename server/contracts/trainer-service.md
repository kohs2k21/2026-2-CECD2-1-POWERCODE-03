Created: 2026-10-17T01:49:42+09:00
Updated: 2026-12-14T16:50:00+09:00
Author: Claude Code (Trainer 세션 builder)
Status: current

# Trainer 서비스 계약 v1

- 계약 버전: `trainer-service-v1`; 기존 `/api/jobs` 요청·상태·결과 필드 유지
- 실행: API → PostgreSQL training queue → Trainer → 불변 후보/평가 → API 조회
- 외부 완성 가공 CSV·합성 주입 CSV: [prepared-csv-v1](prepared-csv-import.md)의 관리자 반입·model_input·snapshotId 계약 적용; SQL/SQLite·raw 모델 호환 추정·운영 적용 제외
- 학습 성공: 후보 생성만; 활성 버전 변경은 기존 관리자 승인·Detector 적용 경로
- 실행 상태: queued/running/succeeded/failed; 자동 재시도는 같은 job, 최대 3회·attempt 이력
- 폐지 종류 `recommend_feature`·`recommend_rule`: 남은 작업은 워커가 실행 없이 `failed`·`job_kind_abolished`로 끝냄(재시도 없음, [llm-recommendation-job.md](llm-recommendation-job.md))
- terminal failed 재실행: 새 idempotency key로 명시적 새 요청; 같은 key·같은 본문은 기존 job 반환, 다른 본문은 409
- Web 멱등키: sessionStorage 정상 시 새로고침 후 재사용, 저장 실패 시 현재 페이지의 메모리에서만 유지; 저장 실패 후 새로고침한 경우 작업 이력 확인 후 재실행 여부 결정
- 현행 갱신(Issue #128, 11/05): API가 카탈로그를 읽어 `methodCatalog`·`models`를 노출하고 `modelKey`·`parameters`를 접수 단계에서 검증한다(요청·발견 API 절). `esb_occurred_at`은 워커 지원 전이라 접수하지 않는다. `excludedIntervals`는 워커가 모델 버전(v3) 학습에 적용하고(아래 선정 정책 v2 절), API는 `TRAINING_EXCLUSION_SUPPORTED=true`로 v3 train 요청에서 접수한다(학습 범위 항목, [models-ui.md](models-ui.md))
- 현행 갱신(Issue #116, 11/04 — #111 병합 반영): 워커의 카탈로그 기준 `modelKey`·`parameters` 검증과 오류 코드(요청·발견 API 절), `sr*` 셀 영구 `not_applicable`/`sr_removed`(완료 결과 절), `training_settings` 확장(학습·전처리 절). API 쪽 선차단 전환·`parameters` 전달은 API 구현 단계 몫 [제안]

## 요청·발견 API

- `GET /api/jobs/capabilities`: `contractVersion`, `methodCatalog`(`contracts/method-catalog.json` 전체, #128), `models[{key,displayName,supported}]`(`methods[]`에서 파생, `supported` = 그 방법 틀의 실행 가능 키 — 행 `executable.process`, 시계열 `executable.trend`(11/30)), `evaluationFamilies`, `fittedFeatures`(12/13부터 `ratio` = `{operation:"group_ratio", groupBy:["P.adapter_type","P.process_id"], fallbackGroupBy:"P.adapter_type", minDenominator:"1", unknownKey:"adapter_fallback"}` — 아래 학습·전처리 절 `group_ratio`), `snapshot`, `training.excludedIntervals`(학습 제외 구간 접수 가능 여부, #128 추가. 지금 true)
- 모델 — API 현행(`jobRoutes.ts`, #128): 접수 단계에서 워커와 같은 카탈로그·같은 코드로 검증한다 — 카탈로그에 없는 키 422 `unsupported_model`, 실행 불가 422 `method_not_executable:<methodId>`, `parameterSchema` 위반 422 `method_parameters_invalid:<methodId>`. `parameters`는 `input_spec`으로 그대로 전달하고 `null`·생략은 키를 남기지 않는다. `modelKey` 생략 시 기존 IF
- 모델 — 워커 현행 [#111 구현]: `trainer/runner.py`가 큐의 `input_spec`을 `methods.registry.resolve_training_method`로 카탈로그 기준 재검증 — 카탈로그에 없는 `modelKey` → `unsupported_model`, 등록됐지만 그 틀에서 실행 불가(행 `executable.process=false`, 시계열 `executable.trend=false`) → `method_not_executable:<methodId>`, `parameters`가 카탈로그 `parameterSchema` 위반 → `method_parameters_invalid:<methodId>`(작업 `failed`의 `errorCode`, 형식 `코드` 또는 `코드:식별자`). `modelKey`·`parameters` 생략은 IF 기본값(확정 파라미터는 `training_settings.parameters`에 기록)
- 요청 형식 — API 현행: 기간 지정 train에 v3 키(`modelKey`·`parameters`·`excludedIntervals`·`timeBasis`)가 하나라도 있으면 모델 버전(v3) 학습 요청이고, `detectionPolicy` 키가 있으면 400 `invalid_detection_policy`, `ruleVersionIds` 키가 있으면 400 `invalid_job_request`([model-version.md](model-version.md) 생성 경로 (A)). `input_spec`에 `modelKey`를 항상 싣는다(생략이면 `iforest`). v3 키가 없는 요청은 지금처럼 `detectionPolicy` 필수(400 `detection_policy_required`)이고 v1·v2 구성 경로로 간다. 화면은 v3 요청만 보낸다
- 학습 범위 — API 현행: `timeBasis`는 `persisted_at`만 접수하고(키 생략과 같음) `esb_occurred_at`은 422 `config_schema_not_supported_yet`. `excludedIntervals`는 형식 검사(아래 `excludedIntervals[]` 행의 400 코드, 형식 위반·`null`은 `invalid_job_request`) 뒤 UTC·`reasonCode` 기본 `other`·`note` 기본 `null`로 `input_spec`에 싣는다(`TRAINING_EXCLUSION_SUPPORTED=true`; false로 돌리면 형식 검사 뒤 422 `config_schema_not_supported_yet`). `excludedIntervals`는 v3 키라 v1·v2 구성 경로로 들어가지 않는다. 워커는 `esb_occurred_at`을 아직 적용하지 않고, `excludedIntervals`는 모델 버전(v3) 학습만 적용한다 — v1·v2 구성 경로(`detectionPolicy`가 있는 요청)는 워커도 `config_schema_not_supported_yet`으로 끝낸다(무시해서 제외되지 않은 채 성공하지 않게)([models-ui.md](models-ui.md))
- `rule_only`: v1 형식에 한함. `modelKey`·`parameters`는 v3 키라 `rule_only` 정책과 함께 오면 API는 400 `invalid_detection_policy`로 거절한다. 워커(큐에 직접 들어온 입력)는 지금처럼 `modelKey` 지정 시 `model_not_selected`, 잘못된 `parameters`는 카탈로그 검증이 먼저라 `method_parameters_invalid:<methodId>`(#111 동작)
- `GET /api/jobs/feature-sets?sourceId=<uuid>`: `scope=global_registered_catalog`, sourceId, hasMore, items
- items: `{id, contentHash, featureNames: string[], supported: boolean, reason: string|null}`; 등록된 공통 피처 카탈로그, 출처별 데이터 존재·학습 가능성 보장 아님
- train 접수 시 피처 이름·연산·깊이·타입/단위·requires_fit 검사; 미지원 정의 422, rule_only의 fit 필요 피처 422
- 목록 최대 200개·최신순; hasMore=true이면 잘린 목록. 등록은 아래 입력 변수 세트 등록 규칙 절
- `POST /api/jobs`: 기존 train/evaluate 필드·권한·멱등키 유지, train에 optional modelKey 추가
- `GET /api/jobs`, `GET /api/jobs/:id`: 기존 attemptCount + maxAttempts/nextRunAt; 재시도 중 errorCode와 terminal failed 구분. 목록 필터(`kind`·`status`)·커서·목록 `result` 연결 값·상세 `attempts`는 [operations-ui.md](operations-ui.md) 작업 목록·작업 상세 절(WebUI 읽기 확장)

## 입력 변수 세트 등록 규칙(operator_defined)

화면이 필드를 골라 세트를 만드는 경로다. 옛 등록 경로(LLM `recommend_feature`)는 폐지됐다. Trainer가 규칙과 시험 벡터를 정하고, API(`server/backend/`)가 같은 행을 직접 INSERT한다(WebUI 세션 구현).

- 고를 수 있는 필드: [ml-feature-fields.json](ml-feature-fields.json) `fields[]`(`ml-feature-fields-v2`, 12/13, 목록 순서 고정). 계수 4종은 `{"op":"field","field":"P.<key>"}`, `error_ratio`는 소프트룰 등록 필드와 같은 AST의 `derived`(`provenance={"source":"ml-feature-fields-v1","field":<key>}` — v1에서 그대로 남은 필드는 provenance도 v1이라 식·세트 hash가 v1과 같다). 처리 시간은 v1 `elapsed_ms`(절대 ms) 대신 **`elapsed_key_ratio`**(처리 시간 ÷ 같은 키의 학습 중앙값, 아래 학습·전처리 절 `group_ratio`) — 식은 `group_ratio`이고 `value`는 소프트룰 `elapsed_ms`와 같은 AST의 `derived`(`provenance.source="ml-feature-fields-v2"`). 변수 이름 = 필드 키. `elapsed_key_ratio`만 `requires_fit=true`, 나머지는 false. 이미 등록된 v1 세트(`elapsed_ms` 포함)는 그대로 읽고 학습할 수 있다(목록에서만 빠짐)
- 요청: 필드 키 1–32개. 검사 순서는 ① 목록이 아니거나 개수 밖(0·33개 이상) `invalid_feature_count` → ② 문자열이 아니거나 목록 밖 키 `unknown_feature_field` → ③ 중복 `duplicate_feature_field`(예: `["x","x"]`는 `unknown_feature_field`). 요청 순서는 무관하고 정의는 목록 순서로 정렬한다
- `ml-feature-fields.json`의 `unit`·`label`은 화면 표시용이다. DB 열 값은 아래 규칙(계수 4종은 `output_type='decimal'`, `output_unit=NULL`)과 벡터를 따른다
- 결측: 값이 없는 변수(END_TIME 없음 → `elapsed_ms`·`elapsed_key_ratio`, TOTAL_COUNT 0 → `error_ratio`)는 0으로 채우지 않는다. 결측 변수가 하나라도 있는 행은 학습하지 않는다(`model_adapters.train_iforest`). 평가(evaluate·compare 항목)에서는 그 모델의 입력 변수를 행 자신의 값만으로 계산할 수 없는 행(0 나누기·열 없음·해석 불가)을 평가 전에 제외하고 `excludedCount`·`excludedReasons {model_inputs_undefined: n}`로 센다(미판정 `unavailableCount`와 별개; 학습에 없던 fit 그룹은 제외가 아니라 미판정) — 정의·불변식·전 행 제외 규칙은 [config-comparison-evaluation.md](config-comparison-evaluation.md) "평가 제외 행" 절
- 정규 JSON: `json.dumps(value, sort_keys=True, separators=(",", ":"))`. 키 사전순, 공백 없음, ASCII 밖은 `\uXXXX`(목록 값은 ASCII만이라 이스케이프 차이 없음)
- 세트 hash: `sha256_hex(utf8("operator_defined:" + 정규JSON(정의 배열)))`. `model_generated`만 접두가 없어 같은 정의라도 hash가 다르다
- 변수 버전 hash: `sha256_hex(utf8(정규JSON(expression)))`, 종류 접두 없음
- 중복 방지: 한 거래 안에서 `pg_advisory_xact_lock(81732, 1)`을 먼저 잡고, 같은 `content_hash` 세트가 있으면 그 id를 돌려준다(`ml_feature_sets.content_hash`에 UNIQUE가 없어 이 lock이 중복을 막는다)
- 새 세트: `schema_version='numeric-process-v2'`, `transform_version='safe-dsl-v2'`, `output_schema`=정렬 뒤 이름 배열, `created_by_actor_id`=요청 관리자, `created_at=clock_timestamp()`(같은 hash가 여럿이면 `created_at`이 가장 이른 세트를 돌려준다). 새 변수 버전 행도 같은 `created_by_actor_id`
- 변수 버전: 이름·식 hash·종류(`operator_defined`)가 같은 버전이 있으면 재사용(가장 낮은 version), 없으면 종류와 무관하게 이름별 `max(version)+1`. 열 값 `display_name`=이름, `output_type`=`expression.outputType`(없으면 `decimal`), `output_unit`=`expression.unit`(없으면 NULL), `value_policy={"missing":"null","zeroDivision":"null"}`, `availability_spec={"layer":"P","asOf":"observation"}`, `requires_fit`=식이 fit 연산(`group_median`·`group_centered`·`group_ratio`)이면 true
- 멤버: 전부 `model_input=true`, `output_position` 0..n-1, `output_name`=이름, `transform_settings={}`
- 시험 벡터: [feature-set-hash-vectors.json](feature-set-hash-vectors.json)(사례별 요청·정렬된 정의·정규 JSON·세트 hash·멤버 열, 거절 요청). 생성은 `python -m trainer.feature_fields --write`, 대조는 `--check`와 `tests/test_ml_feature_fields.py`, DB 등록 대조는 `tests/integration_feature_set_registration.py`
- API 몫(WebUI 세션): `POST /api/jobs/feature-sets {"fields":[...]}` → `{id, contentHash, featureNames, reused}`. 위 규칙대로 직접 INSERT하고 벡터와 같은 값을 내야 한다. 벡터 4건의 정의는 train 접수 검사(`featureSetCapability`)를 통과한다

## 완료 결과

- `resultSummary.serviceContractVersion`: `trainer-service-v1`
- `dataContract`: sourceId/snapshotId/snapshotHash/schemaVersion/selectionSpec/splitSpec/featureSetId/featureSetHash/ruleVersionIds
- `modelManifest`: modelKey/modelArtifactId/modelHash/fitArtifactId/fitHash/featureSetId/featureNames/definitionsHash/thresholdSpec; Rule 전용은 null
- 운영 상태 [#132 구현]: schemaVersion 3 구성의 train·evaluate 결과에만 `activeModelSetRevision`(정수)·`detectionPolicy {revision, policy, fixedAt: "attempt_start"}`을 추가. v1·v2 구성의 결과는 그대로이고 이때 리비전을 읽지 않음. 기록 위치·실패 코드는 [model-version.md](model-version.md) 판독 규칙 절
- `evaluationEnvelope`: rule_ml/synthetic/execution_cost/operational 4개 항목, [JSON Schema](trainer-evaluation-envelope.schema.json)
- 각 항목: status(measured/unavailable/not_applicable/failed), reason, metrics, metricVersion, optional details(출처·측정 조건)
- measured의 metrics: 지표명→`{value,unit,numerator,denominator,coverage,reason}`; 미산출 값 null+reason, coverage 0~1 또는 null
- 비율 지표 분자/분모 명시; 시간·용량 등 비율 아닌 값의 numerator/denominator는 null. 분모 0은 value=null, reason 필수
- `rule_ml`: `rule-ml-comparison-v1`; 동일 snapshot의 PROCESS 관측 revision·구성·선택 경로 기준 실제 상태 HR와 ML 비교. metrics의 hrBoth/hrRuleOnly/hrMlOnly/hrNeither는 비율, numerator=셀 건수, denominator=양쪽 succeeded+boolean인 비교 가능 건수, coverage=비교 가능/전체. hrTotal/hrComparable/hrMissing은 건수
- 무라벨 일치도는 정확도·오탐률 아님. 경로 skipped/실패/기한 초과/미정 상태는 비교 분모 제외. `details`에 sourceId/snapshotId/configVersionId/purpose/선택 경로/상태 Rule 정책·offline_snapshot 범위 고정
- `sr*` 셀(키 집합 유지) [#111 구현]: 통계 SR 폐기(#94)로 **영구 `not_applicable`/`sr_removed`** — `srBoth`/`srRuleOnly`/`srMlOnly`/`srNeither` value=null·reason=`sr_removed`, `srTotal`·`srMissing`=전체 건수(total), `srComparable`=0, `details.srStatus=not_applicable`·`details.srReason=sr_removed`. SR 프로토타입(#75)은 research 전용이며 서버 런타임에 연결하지 않음; 기존 사용자 Rule·HR 결과를 SR로 대체 금지
- `execution_cost`: `execution-cost-v1`; metrics의 totalMs/preprocessMs/trainMs/evaluationMs/inferenceMs/ruleMs/itemP50Ms/itemP95Ms/batchP50Ms/batchP95Ms/queueWaitMs(ms), throughput(rows/s), processRssBytes(bytes). 해당 실행에서 관측하지 않은 단계 null+not_observed
- 시간은 monotonic 실측. item 분위수는 실제 평가 행/Detector 1행 샘플, batch 분위수는 해당 작업의 배치 1회(totalMs) 분포이며 sampleCount 명시. throughput=전체 대상 행/totalMs; 처리 성공 건수와 별도
- 메모리는 완료 시점 현재 워커 프로세스 RSS 1회 샘플, 컨테이너 peak 아님. 지원하지 않는 OS/관측 실패 null. queueWaitMs는 DB 시계 기준 enqueue→attempt 시작(재시도 대기 포함). 큐 적체는 운영 API 별도
- `details`: batchSize/concurrency/warmCold(mixed_unclassified)/samplingPeriod(per_batch_completion)/memoryScope(process_current_rss_sample)/resourceLimits(not_observed)/clock/표본 수. 실제 준비 상태·컨테이너 제한을 추정값으로 대체하지 않음
- `synthetic`: 선택 `syntheticEvaluation` 요청의 실제 생성·고정 모델 평가 결과; 미요청은 unavailable/not_implemented 유지. 프로필 등록·요청·결과·재현 규약은 [합성 평가 계약](synthetic-evaluation.md)
- `operational`: unavailable/operational_report_separate_time_scoped; 운영 실적은 source/config/기간/보고 시간대를 명시한 별도 API에서 조회. 과거 오프라인 결과에 현재 실적을 덮어쓰지 않음
- ESB 발생→판정 지연은 추론 시간과 별도. 신뢰할 발생 시각·시계 정합성 미확인 시 esbLatencyMs=null/source_clock_unverified
- 기존 라벨 평가는 metrics/reasonCodes/evaluationId로 유지. evaluate 결과·평가 행 `metrics`에 `excludedCount`·`excludedReasons` 추가(11/14), `populationCount`·`scoredCount`·`unavailableCount`와 평가 행 세 열은 제외 뒤 값(`populationCount + excludedCount` = 분할 행 수). 새 selected-paths-v3의 applicability는 선택 경로 기술적 완전성만 반영(평가한 전 행 complete; 전 행 제외면 `unmeasured` + `all_rows_excluded`); 정답 라벨 부족은 정보성 사유·정의 불가 precision/recall/falsePositiveRate=null. 성능 점수 자동 합격·승인 없음, validation 전체 선택 경로 성공 및 파일/hash/모델·fit·스키마 검사 유지. 과거 v2 결과 재해석·재작성 없음
- 기존 결과 변경 금지; 이전 작업은 새 확장 필드가 없을 수 있음
- 결과 공개 조건: 후보/평가 저장과 job 성공·queue ack를 같은 DB 트랜잭션으로 확정

## 학습·전처리

- snapshot 기준 시각: `persisted_at`; 기간·cutoff 안 P 관측 중 execution별 최신 revision 1개만 멤버(`revision_no`·`persisted_at`·`id` 내림차순, Backend 보고 규칙과 동일; `selection_spec.revisionRule=latest-per-execution-v1`). 최소 행·그룹 검사는 선택 후 기준. 멤버를 같은 시각 블록으로 묶어 시간순 70/15/15
- 연구 startTime 분할과 별도 규약; train 내부 모델 fit/판정선 보정 기존 방식 유지
- 새 fit 연산: group_median / group_centered; groupBy=`P.adapter_type`, value=기존 허용 숫자 표현식
- 예: `{"name":"adapter_total_centered","expression":{"op":"group_centered","groupBy":"P.adapter_type","value":{"op":"field","field":"P.total_count"}}}`
- fit 연산 `group_ratio` [12/13]: `{"op":"group_ratio","groupBy":["P.adapter_type","P.process_id"],"fallbackGroupBy":"P.adapter_type","minDenominator":"1","value":<허용 숫자 표현식>}` — `groupBy`·`fallbackGroupBy`·`minDenominator`는 이 값 그대로만 받는다(Python `feature_runtime.GROUP_RATIO_FIXED` = API `trainerFeatureValidation.GROUP_RATIO_FIXED`, 다른 값·키 추가·중첩 fit 연산은 거부). 값 = `value` ÷ max(키 중앙값, 1). 키 = (ADAPTER_TYPE, PROCESS_ID), 상태 안 키 문자열은 JSON 배열 `["<adapter>","<process>"]`. 학습에 없던 키는 같은 어댑터의 학습 중앙값(그 어댑터의 모든 학습 행 — PROCESS_ID가 빈 행 포함)으로 나누고 근거 `adapter_fallback`. 어댑터도 학습에 없거나, `value`·ADAPTER_TYPE·PROCESS_ID가 비면 결측(판정 안 함). 중앙값이 1보다 작으면(0·음수) 1로 나눈다
- DB feature_version.requires_fit=true 필수; 연산/플래그 불일치·다른 fit 연산 거부
- 신규 학습 기본 `train-success-only-v1`: snapshot train 중 status=S, 명시적 anomaly 라벨 제외. F/P/N/미정/결측은 모델·fit 통계 입력에서 모두 제외. S는 학습 후보이며 정상 정답 보장 아님
- trainingSelection: policyVersion/split/populationCount/selectedCount/excludedCount/excludedExplicitAnomalyCount/statusCounts/normalGroundTruth=false; config·resultSummary·fit 참조에 저장, API 과거 버전별 그대로 조회. rule_only는 선정 정보만 기록하고 모델 fit 미실행
- snapshot membership와 validation/test는 필터링하지 않음. 평가 F/P/N/미정 상태 보존, S-only 학습 필터 재사용 금지
- 중앙값: 그룹별 유한 관측값; 결측 그룹/처음 보는 그룹은 missing, 전체 중앙값 자동 대체 없음(`group_ratio`의 새 키 → 어댑터 중앙값만 예외). 평가에서는 그룹 열이 비어 있는 행만 `model_inputs_undefined`로 제외되고(`group_ratio`는 ADAPTER_TYPE·PROCESS_ID 중 하나라도 비면 제외), 처음 보는 그룹 행은 제외하지 않고 미판정(`unavailableCount`, 항목 `unmeasured`)으로 남음
- fit 상태: 기존 fit.joblib에 정의 hash·그룹 통계·train snapshot 참조와 함께 저장; 모델 hash와 동일 수준 검증. 상태 버전은 정의에 `group_ratio`가 없으면 `adapter-group-median-v1`(이전과 바이트까지 같음), 있으면 `group-median-v2` — v2의 `group_ratio` 항목은 `groups`(키 중앙값)·`fallbackGroups`(어댑터 중앙값)·`referenceCounts`·`fallbackReferenceCounts`·`minDenominator`. 판독(`feature_fit.validate_state`)은 둘 다 받고 정의와 버전이 맞지 않으면 거부. 학습 키나 어댑터 통계가 하나도 없으면 학습 실패 `fitted_feature_reference_empty`
- 근거 기록 [12/13]: Detector v04 ML 결과(성공)에 새 키로 어댑터 중앙값을 쓴 변수가 있으면 `methodResults[].evidence[]`에 `{"featureBasis": {"<변수 이름>": "adapter_fallback"}}` 한 항목을 남긴다(키 중앙값을 쓴 변수는 적지 않음). `scoreDetail` 형식은 그대로([detection-decision.md](detection-decision.md) 6절)
- Trainer/Detector: 같은 정의 순서·fit 상태·transform 함수 재사용
- 모델별 fit 계산값을 observation+featureSet만 키인 전역 materialization에 저장하지 않음
- fit 연산 지원 경로: 불변 PROCESS 입력→Detector 직접 계산. 구형 feature queue/materialize_set은 fit 상태가 없으므로 명시적 거부 유지
- Rule 전용 후보는 fit 필요 피처 미지원; ML/병렬 후보의 Rule은 같은 검증된 fit으로 계산 가능
- 파일 이동 후 DB 확정 전 실패: 후보/성공 결과 미공개, attempt별 파일 경로 격리; 미등록 파일은 자동 재사용/활성화하지 않음
- 기존 피처 계산·IF 파일 형식 호환 유지; 지원하지 않는 정의는 성공 대체 없음
- 판정선 정책 `train-alert-budget-v1` 실패 `alert_budget_unreachable` [12/13]: 재시도 없는 종료 실패. `result_summary` = `{snapshotId, splitCounts, methodId, alertBudget:{stoppedBy, alertBudgetPerDay, calibrationMinutes, calibrationEpisodeLimit, topScoreEpisodes, topScoreUnits, calibrationUnitCount, maxAlertShare}}`(뜻은 [model-version.md](model-version.md) "판정선 정책" 절)
- 학습 후보 `ml_config_models.training_settings` [#111 구현]: 기존 키(`snapshotId`·`split`·`featureNames`·`definitionsHash`·`splitVersion`·`thresholdPolicy`·`trainingSelection`) 유지 + `methodId`·`methodVersion`·`parameters`(확정 파라미터 = 카탈로그 기본값 + 요청 값) 추가. configuration_spec schemaVersion 1·2 틀은 그대로, 마이그레이션 없음([model-version.md](model-version.md) 불변성·저장소 절). prepared 경로(`trainer/prepared_training.py`)는 아직 미반영 — 후속에서 맞춤. schemaVersion 3 행은 `timeBasis`·`trainingPeriod`도 저장하고 `trainingSelection.trainingPeriod`를 구성·결과에 남김. 요청에 `excludedIntervals` 키가 있던 v3 행은 `excludedIntervals`(아래 선정 정책 v2 절)도 저장. fit 참조에는 fit 필요 피처가 있을 때만 남음(그 밖에는 fit 참조 자체가 없음) [#132]

## 규칙 관계 추천 후보 작업 — `recommend_relations`(실험 기능)

- 접수: API `POST /api/rule-set/candidates/jobs`(관리자, [rule-candidates-ui.md](rule-candidates-ui.md) 6절)만 만든다. `run_jobs` v03 training 모양(`queue='training'`·user producer·`requester_role='admin'`·`llm_spec` NULL), 큐 payload `{schemaVersion: 1, jobId, enqueuedAt}`. DB는 migration 021(`job_kind` 값·`run_jobs_v03_contract` training 분기)
- 꺼내기: `trainer/runner.py` training claim 목록(`job_kinds`)에 포함, 관리자 전용 목록(`_claim_job`)에도 포함 — `requester_role`이 admin이 아니면 시도를 만들지 않고 큐 메시지를 실패 처리(`job_role_not_authorized`, 큐 사유 `job_claim_failed`)
- 입력 `input_spec`(`trainer/relation_candidates.py` `parse_input`): `snapshotId`(UUID, 필수), `sourceId`(UUID, 선택 — API는 스냅샷의 원천을 넣음), `excludeProcessIds`(문자열 목록, 중복 없음, 선택), `handoffMismatchSuffixPatterns`(Python 정규식 목록, 최대 10개·각 100자·중복 없음·컴파일 가능, 선택 — 생략 시 기본 `-0[0-9]\Z` 1개), `protocolOptions`(12/14, 선택 — 아래 `protocolStageDrafts` 절), `kind`. 그 밖의 키나 형식 위반은 `relation_input_invalid`
- 스냅샷 조건: `data_snapshots.status = ready`이고 `schema_version = process-v1`이어야 한다(아니면 `relation_snapshot_not_ready`). 입력 `sourceId`가 스냅샷 원천과 다르면 `snapshot_conditions_mismatch`. 스냅샷 train 분할 PROCESS 멤버가 0건이면 `recommendation_input_empty`
- 실행: 읽기 전용 REPEATABLE READ 트랜잭션 하나에서 서버 커서로 PROCESS·TRANSACTION·MESSAGE를 거래 키 순으로 2회 읽는다(실행마다 최신 리비전). 행이 거래 키 순서를 어기면 `relation_stream_order_violation`
- 출력: 결과 JSON(`run_jobs.result_summary`, `relationContractVersion = relation-candidates-experimental-2`, `experimental: true`)만 남긴다. 새 표·후보 행·룰 세트 변경 없음 — 승인은 룰 세트 저장 경로(관리자)에서 따로 한다
- 처리 시간 후보 `thresholdCandidates[]`: 같은 단계에 adapter별 묶음이 있으면 adapter 없는 묶음 `{processId}`는 `rejected`(`scope_overlaps_adapter_groups`) — Detector에서 그 adapter 행까지 덮으므로. 항목 모양은 [rule-candidates-ui.md](rule-candidates-ui.md) 4절
- 결과 끝 키 `protocolStageDrafts`(12/14, 아래 절)가 프로토콜 초안이다. **`protocolPathDrafts`는 더 만들지 않는다**(12/14 — 옛 작업 결과에만 남아 있고 API·화면은 옛 결과를 "다시 만들기 필요"로 안내, protocol-settings-ui.md 2절). 아래 한 항목은 옛 결과를 읽을 때의 정의다. 결과 머리 `relationContractVersion`(`relation-candidates-experimental-2`)은 바꾸지 않는다(후보 형식은 그대로)
- (옛 결과) 끝 키 `protocolPathDrafts`(실험): 인터페이스별 train 분할 관측 채널 경로 초안(경로마다 거래 수·비율·`rare`·`fromBranching`·예시 참조 ≤ 5, 인터페이스 경로 거래 30 미만 `insufficient_evidence`, 자동 채택 없음), 인터페이스별 출력 경로 ≤ 64(거래 수 내림차순, 나머지는 `omittedPaths {paths, transactions}` — 경로별 거래 수 합이라 갈래 거래는 중복될 수 있음, 비율·상태는 자르기 전 기준), 거래 단위 제외 사유별 건수(`excludedReasons`)·행 단위 `transactionIdMissingRows`·`endpoint_mismatch` 정보 건수. 경로 정의·사유·상한은 Detector `protocol-rules.md` 3·9절(`trainer/protocol_paths.py`)
- 거래 행 선택이 모호한(TRANSACTION 실행 재시도 번호 동률 등) 거래는 작업 오류가 아니라 후보별 `undetermined` 사유 `transaction_row_ambiguous`로 센다

### 프로토콜 단계 구성 초안 `protocolStageDrafts` version 1 (12/14, 실험)

- 정의: [protocol-rules.md](protocol-rules.md) 11절(입력·`PROCESS_COUNT`)·12절(구성 만들기)·13절(조합 정렬 키는 rule-set.md v5.4). Detector 판정과 같은 정의(공용 함수 권장)·같은 공용 벡터([protocol-stage-vectors.json](protocol-stage-vectors.json) — `reason`·`auxiliary`·`countedStages`·`compositionKey`·`processCountValue`·`draftReason`)로 시험한다. 자동 채택 없음(관리자가 고르고 룰 세트에 저장)
- 작업 입력 `protocolOptions`: `{auxiliarySuffixes: [문자열…]}`. **API가 규칙 후보 작업을 만들 때 현재 룰 세트(최대 버전)의 `protocolOptions`를 그대로 넣는다**(행에 없으면 기본값을 정렬한 `["_DEV", "_GW", "_STUB"]`, rule-set.md v5.2). 요청 본문 키가 아니라 서버가 정하는 값이라 `request_hash`에 넣지 않는다(`sourceId`와 같음 — 같은 `Idempotency-Key` 재요청은 그 사이 끝말이 바뀌어도 같은 작업). Trainer 검사: rule-set.md v5.2 `protocolOptions` 규칙과 같음(객체 키가 정확히 `{auxiliarySuffixes}`, 문자열 0~16개, 각 1~32 코드 포인트·없음 값(`graph_value_absent`) 아님·storable·중복 없음, 순서는 보지 않음) — 어기면 `relation_input_invalid`. **키가 없으면 기본값 `["_STUB", "_DEV", "_GW"]`**(옛 작업·옛 API). 배포는 Trainer가 API v5보다 먼저(rule-set.md v5.5)
- 집계 대상: `protocolPathDrafts`와 같다 — TRANSACTION 행이 있는 거래, 실행마다 최신 리비전, train 분할 PROCESS 행. `excludeProcessIds`는 적용하지 않는다(Detector는 모든 PROCESS 행으로 판정). 거래 행에서 `process_count`를 더 읽는다(`TransactionRow`, protocol-rules.md 11절 — 대표 행 모호면 모든 실행 값이 유효하고 같을 때만)
- 거래 하나에 사유 하나, 아래 순서로 처음 걸리는 것(`parameters.reasonOrder`):
  1. 사전 제외: `cross_split` → `anomaly_label` → `no_transaction_row`
  2. 인터페이스 정하기(protocol-rules.md 3.1a): `transaction_row_ambiguous` → `interface_absent` — 인터페이스를 모르므로 최상위 `excludedReasons`에만 센다
  3. 구성 만들기(protocol-rules.md 12절 순서): `graph_truncated` → `process_id_missing` → `precedes_ambiguous` → `depend_process_id_missing` → `stage_ambiguous` → `stage_value_absent` → `stages_too_many`
  4. `PROCESS_COUNT` 대조: `process_count_absent`(유효한 값 없음) → `stages_incomplete`(셀 단계 수 < 값) → `process_count_mismatch`(셀 단계 수 > 값)
  - `transaction_id_missing`은 행 단위라 이 순서에 들지 않는다(`transactionIdMissingRows`, 지금과 같음)
- **완결 거래** = 위 사유가 하나도 없는 거래 = 구성 만들기 사유 없음 ∧ `PROCESS_COUNT` 유효 ∧ 셀 단계 수 = `PROCESS_COUNT`. 단계 정의·조합·보조 단계 집계는 완결 거래로만 한다. (Detector는 `PROCESS_COUNT`가 없어도 아는 조합이면 정상이지만, 초안은 행이 다 있다고 확인된 거래만 쓴다)
- 결과 모양:

```json
{"version": 1, "experimental": true, "split": "train",
 "parameters": {"auxiliarySuffixes": ["_DEV", "_GW", "_STUB"], "minTransactions": 30, "rarePercent": 1,
                "maxStages": 64, "maxProcessRows": 200, "maxOutputStages": 256, "maxVariants": 16,
                "maxAuxiliaryProcessIds": 64, "maxOutputCompositions": 64, "reasonOrder": ["cross_split", "…"]},
 "interfaces": [
   {"interfaceId": "IF_A", "status": "draft", "transactions": 120, "completeTransactions": 100,
    "excludedReasons": {"process_count_absent": 5, "stages_incomplete": 15},
    "auxiliary": {"transactions": 4, "processIds": ["IF_A_STUB"], "omittedProcessIds": 0},
    "stages": [
      {"processId": "IF_A_PR001", "dependsOn": null, "adapterType": "DB.READER", "channelId": "CH_A", "transactions": 100},
      {"processId": "IF_A_PR002", "dependsOn": "IF_A_PR001", "adapterType": "DB.UPDATER", "channelId": "CH_B", "transactions": 100,
       "variants": [{"dependsOn": "IF_A_PR001", "adapterType": "DB.UPDATER", "channelId": "CH_B", "transactions": 70},
                    {"dependsOn": "IF_A_PR001", "adapterType": "DB.WRITER", "channelId": "CH_B", "transactions": 30}],
       "omittedVariants": 0}],
    "omittedStages": 0,
    "compositions": [{"processIds": ["IF_A_PR001", "IF_A_PR002"], "transactions": 100, "ratio": 1.0, "rare": false}],
    "distinctCompositions": 1,
    "omittedCompositions": {"compositions": 0, "transactions": 0}}],
 "excludedReasons": {"no_transaction_row": 3, "process_count_absent": 5, "stages_incomplete": 15},
 "transactionIdMissingRows": 0}
```

| 키 | 값 |
|---|---|
| `parameters` | 위 키 전부(값은 이 절의 상수와 작업 입력 끝말 — 입력 값 그대로). 설명 문자열 키를 더 둘 수 있고 API는 위 키만 본다 |
| `interfaces[]` | 인터페이스가 정해진 거래가 1건 이상인 인터페이스, `interfaceId` 코드 포인트 순 |
| `status` | 완결 거래 < `minTransactions`(30, 관계 후보 `MIN_APPLICABLE`과 같은 값)이면 `insufficient_evidence`, 아니면 `draft`(표시용) |
| `transactions` | 인터페이스가 정해진 거래 수 = 완결 거래 + 이 인터페이스 `excludedReasons` 합 |
| `excludedReasons`(인터페이스) | 3·4번 사유별 거래 수. 건수가 있는 사유만, `reasonOrder` 순 |
| `auxiliary` | 완결 거래 중 보조 후보를 뺀 거래 수 `transactions`, 뺀 `processId` 고유 목록 `processIds`(코드 포인트 순 앞 `maxAuxiliaryProcessIds`개), 나머지 수 `omittedProcessIds` |
| `stages[]` | 완결 거래의 셀 단계 `processId`마다 하나. `transactions` = 그 `processId`를 셀 단계로 가진 완결 거래 수. 정의(`dependsOn`·`adapterType`·`channelId`, `dependsOn` 시작 = `null`) = 그 거래들에서 **가장 흔한 정의**, 거래 수가 같으면 **정의 키**의 코드 포인트 순 첫째. 정의 키 = `dependsOn`(시작은 `""`)·`adapterType`·`channelId`를 구성 키와 같은 방식(`%`→`%25`, `:`→`%3A`, `\|`→`%7C`)으로 바꿔 `:`로 이은 문자열. 정렬: `transactions` 내림차순, 같으면 `processId` 코드 포인트 순. 앞 `maxOutputStages`개, 나머지 수 `omittedStages` |
| `stages[].variants` | 그 `processId`의 정의가 **둘 이상일 때만 있는 키**. 정의별 `{dependsOn, adapterType, channelId, transactions}`, 거래 수 내림차순·같으면 정의 키 코드 포인트 순, 앞 `maxVariants`개. 같이 `omittedVariants`(나머지 정의 수)를 둔다. 화면은 "정의가 바뀐 단계"로 보이고 관리자가 고른다 |
| `compositions[]` | 완결 거래의 셀 단계 `processId` 집합별 `{processIds(코드 포인트 순), transactions, ratio, rare}`. `ratio` = 거래 수 / 완결 거래(소수 6자리 반올림), `rare` = 거래 수 × 100 < `rarePercent` × 완결 거래(정수 비교 — 정확히 1%는 드묾 아님). 정렬: 거래 수 내림차순, 같으면 조합 정렬 키(rule-set.md v5.4 — 원소를 `%`→`%25`, `:`→`%3A`로 바꿔 `:`로 이음) 코드 포인트 순. 앞 `maxOutputCompositions`개(룰 세트 항목당 조합 상한과 같음) |
| `distinctCompositions`·`omittedCompositions` | 자르기 전 조합 수, 잘린 조합 수와 그 거래 수 합 `{compositions, transactions}`. `ratio`·`rare`·`status`는 자르기 전 기준 |
| `excludedReasons`(최상위) | 1~4번 모든 사유의 거래 수(인터페이스 합 + 1·2번), `reasonOrder` 순 |
| `transactionIdMissingRows` | 지금과 같음(행 단위) |

- 원천 값: 단계 정의 값(`processId`·어댑터·채널·앞 단계)은 룰 세트에 저장할 값이라 원래 문자열 그대로 싣는다(잘라내지 않음). 예시 거래 참조는 두지 않는다
- 크기: 인터페이스마다 단계 ≤ 256, 정의 ≤ 16, 조합 ≤ 64. API는 결과 JSON에서 이 키만 꺼내 읽는다(protocol-settings-ui.md 2절)
- 오류: 위 코드는 모두 `ValueError` → 재시도 없이 작업 `failed`(`errorCode`). 그 밖의 예외는 기존 학습 작업과 같이 시도 한도(3회) 안에서 재시도

## 창 변화 규칙 기준 학습 작업 — `trend_rule_reference`(12/13)

- 접수: API `POST /api/rule-set/trend-references/jobs`(관리자, [rule-set.md](rule-set.md) v4.4)만 만든다. `run_jobs` v03 training 모양(`recommend_relations`와 같음), 큐 payload `{schemaVersion: 1, jobId, enqueuedAt}`. DB는 migration 039(`job_kind` 값·`run_jobs_v03_contract` training 분기·결과 표 `ops_trend_rule_references`)
- 꺼내기: training claim 목록(`job_kinds`)과 관리자 전용 목록에 포함(`requester_role=admin`만)
- 입력 `input_spec`(`trainer/trend_rule_reference.py` `parse_input`): `{kind, snapshotId, sourceId, lookbackMinutes(15·30·60), alertBudgetPerDay(1~48 정수)}` 정확히. 그 밖은 `invalid_job_input`. 스냅샷 `ready`·`process-v1`이 아니면 `trend_rule_snapshot_not_ready`, 원천이 다르면 `snapshot_conditions_mismatch`
- 실행: 시계열 학습(`trend_training`)과 같은 스냅샷 행 읽기·원천 시각 70/15/15 분할·후보 tick 표본(`trend_model.candidate_ticks`·`source_time_split`·`_key_reference_table`)을 그대로 쓴다. 학습 몫 앞 80% = 키 기준값(중앙값·MAD), 뒤 20% = 튜닝(판정선 추천), 검증+시험 몫 = 같은 판정선의 하루 경보 묶음. 공용 계산 `server/worker/trend_rules.py`(판정과 같은 함수)
- 출력: `ops_trend_rule_references` 1행(document 형식 `trend-rule-reference-v1`, SHA-256 = 정규 JSON 기준)을 작업 성공과 같은 트랜잭션에. `resultSummary = {kind, referenceId, sourceId, snapshotId, lookbackMinutes, recommendation, counts}`. 같은 작업 재시도는 job_id 유일 행을 다시 쓴다
- 추천 `recommendation`: `{policy: "trend-rule-alert-budget-v1", alertBudgetPerDay, maxAlertShare: 0.01, threshold(없으면 null = 추천값 없음), stoppedBy, tuning{ticks, days, episodes, episodesPerDay, alertShare}, heldOut{ticks, days, episodes, episodesPerDay}, percentiles[p95, p99 — 각 value·tuningEpisodesPerDay·heldOutEpisodesPerDay], saturation{ticksAtClip, share, byFeature{<특성>: {atClip, madZero}}}}`. `saturation`은 z가 ±10에 붙은 tick 수와 MAD 0 특성 때문에 붙은 수(숫자만, 조치 없음 — 결정 12/13 A안)
- 실패: 튜닝 tick 500 미만 → `insufficient_trend_rule_ticks`(재시도 없음, `result_summary` = 건수 요약). 그 밖의 `ValueError`는 다른 학습 작업과 같다. 제외 구간은 받지 않는다(후속)

## 평가 세트·모델 버전 비교 작업 — `evaluation_set`·`compare`(v1, 11/13)

- 요청·input_spec·결과 형식·실패 코드: [config-comparison-evaluation.md](config-comparison-evaluation.md) "v1 구현 범위(11/13)". DB는 migration 011 그대로
- 꺼내기: training 큐. `trainer/runner.py` claim 목록(`job_kinds`)과 관리자 전용 목록(`_claim_job`)에 포함, `requester_role=admin`만(v03 작업만 허용은 011 DB 제약)
- `evaluation_set` 완료: 세트 `ready`와 작업 성공을 한 트랜잭션에. `resultSummary = {evaluationSetId, evaluationSetContractVersion:"evaluation-set-v1", sourceId, snapshotId, purpose, status, contentHash, synthetic:null, generation}`. 작업이 실패하면 011 트리거가 세트를 같은 `error_code`로 `failed` 처리
- `compare` 완료: 항목 평가 행(`run_evaluations`, `comparison_id`·`evaluation_set_id`)·비교 묶음·항목·작업 결과를 한 트랜잭션에 기록. `replacementRecommendations[]`(11/15, 원소 0..1개)는 저장 트랜잭션 전 작업 메모리의 행별 ML 판정·라벨로 1회 계산(`trainer/replacement_recommendation.py`, config-comparison-evaluation.md "교체 추천 v1 대응(11/15)" 절), `replacementRecommendationsReason`은 null. 11/15 이전 결과는 null(`not_implemented_v1`) 그대로. 전 항목 실패면 작업 `failed`(`comparison_all_items_failed`)이고 `result_summary`에 같은 요약을 남김
- 항목 평가는 evaluate와 같은 핵심(`_version_context`·`_measure_version`)을 씀. v1·v2는 구성 정책·룰, v3는 접수 고정 운영 정책으로 평가하고, 고정 룰 세트 리비전은 적용하지 않고 hash 일치만 확인
- 11/14 추가: 항목 `counts.excludedCount`·`excludedReasons`(모델 입력 미정의 행 평가 전 제외), 성공 항목 `executionCost`(`cost_family` 그대로), `categoryResults.ml`의 `predictedAnomalyCount`·`predictedAnomalyRate`·`scoreQuantiles`, 최상위 `pairwiseAgreement`(성공 항목 쌍별 ML 판정 일치, 교집합 행 기준, 정확도 아님). 정의·null 규칙·확정 표시 이름은 config-comparison-evaluation.md "평가 제외 행·무라벨 지표·버전 간 판정 일치(11/14)" 절
- 오류: 작업 수준 코드는 `ValueError` → 재시도 없이 `failed`. 항목 수준 코드는 그 항목만 `failed`이고 작업은 계속

## 책임·범위

- Trainer: 학습/기존 평가·후보/불변 결과 저장
- Detector: 해시 검증된 동일 모델·fit 추론, 준비 후 승인된 버전만 적용
- API: 입력 검증·작업 접수·상태/결과 조회
- 신규 후보 statusRulePolicy: `{version:"process-status-hr-v1",sourceId,mapping:{S:"no_hit",F:"critical",P:"warning",N:"warning"}}`; source·버전·매핑 엄격 검증. F 위험/P·N 주의, P/N만으로 먹통·실패 확정 금지. 미정 상태는 unavailable
- 등록 사용자 Rule과 상태 HR 결과 별도 보존; 기존 Rule 또는 HR을 SR로 별칭 처리하지 않음(v1·v2 구성 현행 서술 — 룰 세트·모델 버전 분리 뒤의 대응은 아래 #94 변경 제안 절). 병렬/rule_only/ml_only 선택 모드·기한·수동 승인 보존. 신규 기본 정책은 새 후보에 고정하며 기존 구성·이력 자동 변경 없음
- Detector evidence schemaVersion=3: 기존 rules/models에 checkers.hr/sr/ml(status/anomalous/evidence), telemetry(위 실행 비용 가족), statusRulePolicy, observation(id/revisionNo/inputAsOf) 추가. 판정·계측·성공 job/queue ack 동일 트랜잭션, lease 소유권 상실 시 공개 차단. v3 모델 버전·v2 정책(`k:{hard,soft,ml}`)의 판정 기록은 evidence v4(detection-decision.md(#92) 11절) — 이 행의 v3 evidence 서술은 v1·v2 구성에 한함
- 운영 지표 수집: Detector/API; 최초 후보 적용 전 운영 실적 없는 상태 허용
- 운영·비용·후보 보고 API와 UTC/시간대·revision 중복 규약: [Backend 보고 계약](../backend/README.md)
- 배포 경계: server 내부 모듈만; research 런타임 import 금지

## 변경 제안 — Issue #94 (룰·모델 분리, 학습 제외 구간; 위 현행 서술은 #94에서 수정하지 않음 — #111 병합분만 #116에서 현행 절에 반영)

Created: 2026-11-02T18:00:00+09:00 / Updated: 2026-11-15T12:00:00+09:00 / Author: Claude Code (Trainer 세션 builder) / Status: draft(이 절만 — "선정 정책 v2" 소절은 워커 구현 반영, 구간 비교 시각은 11/15 사용자 결정으로 학습 `timeBasis` 열)

- 근거: 사용자 11/02 결정(학습 제외 구간, ESB 발생 시각 기준, 일별 거래량 그래프 위 구간 선택, 9.4 그래프 단위 월→일→시간→분), 10/28 전체 기획 보완안의 학습 흐름 Q-B1~B3(총괄 기록), #74 변경 제안 표 승계. 코드 변경 없음(계약만)
- 2차 개정(11/02 9.4·WebUI 대조): v3 train 요청에서 `detectionPolicy` 제거(운영 설정 전역 값, [model-version.md](model-version.md)); 거래량 집계 `bucket ∈ {month, day, hour, minute}`와 단위별 범위 상한; `excludedIntervals[].reasonCode` 선택(기본 `other`); `trainingSelection.trainingPeriod` 추가

### 요청 확장 — `POST /api/jobs kind=train` [제안]

```json
{
  "kind": "train",
  "sourceId": "<source UUID>",
  "from": "2026-10-01T00:00:00+09:00",
  "until": "2026-11-01T00:00:00+09:00",
  "timeBasis": "esb_occurred_at",
  "modelKey": "iforest",
  "parameters": null,
  "featureSetId": "<feature set UUID>",
  "excludedIntervals": [
    {"from": "2026-10-03T02:00:00+09:00", "until": "2026-10-03T06:30:00+09:00", "reasonCode": "known_incident", "note": "DB 장애"},
    {"from": "2026-10-20T22:00:00+09:00", "until": "2026-10-21T01:00:00+09:00", "note": null}
  ],
  "evaluationSetId": null
}
```

| 키 | 규칙 |
|---|---|
| `timeBasis` | `persisted_at`(현행, 키 생략 시 기본 — 기존 요청 호환) / `esb_occurred_at`(`data_observations.source_log_occurred_at`). snapshot 기간 자르기 `[from, until)`의 기준(10/28 Q-B2 ★A "둘 다 선택"). 새 학습 화면은 거래량 그래프가 ESB 발생 시각 기준이므로 `esb_occurred_at`를 보냄 |
| `excludedIntervals[]` | 0..32개. 각 `{from, until, reasonCode?, note?}`: ISO 8601(오프셋 필수), `from < until`, `[from, until)`가 요청 기간 안(밖이면 400 `excluded_interval_out_of_range`), 서로 겹치면 400 `excluded_interval_overlap`(서버 병합 없음 — **화면이 드래그 결과를 먼저 병합해 보낸 뒤** 보여 준 구간과 저장 구간이 같아야 함, WebUI 11/02). `reasonCode`는 **선택**, 생략 시 서버가 `other`로 저장; 값 ∈ `known_incident` / `maintenance` / `collection_anomaly` / `value_spike` / `other`. `note` ≤ 200자 선택. 구간 비교는 **학습 `timeBasis`와 같은 시각 열**(현행 `persisted_at`; `esb_occurred_at` 지원 뒤에는 그 열 `source_log_occurred_at`) [확정 11/15 사용자 결정 — 11/02 Q7 "항상 ESB 발생 시각"을 대체. `source_log_occurred_at`은 migration 030 뒤 새 관측부터 채워지고(원천 시각을 못 읽으면 NULL) 그 전 관측은 NULL로 남아(보정 없음, [collector-metrics.md](collector-metrics.md) 1.1) 그 기준만으로는 기존 기간의 구간 판단이 불가능] |
| `evaluationSetId` | 선택. 학습 성공 뒤 자동 비교 평가(상대 = 같은 `modelKey`의 활성 버전)에 쓸 세트([config-comparison-evaluation.md](config-comparison-evaluation.md) 자동 비교 절). null이면 기본 세트 규칙 |
| `modelKey`·`parameters` | #74 변경 제안 승계: 카탈로그 `ml:*` 키·`method_not_executable`·`parameters` 스키마 검증. 키 전부 생략(v3 키 없음) 시 현행 v1·v2 경로 |
| (없음) `detectionPolicy` | **v3 요청에 없음**(2차 개정): 종합 판정 정책은 운영 설정 전역 값([model-version.md](model-version.md) 운영 설정 절)이며 모델 버전·학습 작업에 묶이지 않음. v3 키가 있는 요청에 `detectionPolicy`가 있으면 400 `invalid_detection_policy`. v1 형식 요청(`{mode, deadlineMs, combination}` 필수)은 현행 그대로 |
| (없음) `ruleVersionIds` | v3 요청에는 없음. 룰은 룰 세트([rule-set.md](rule-set.md))가 판정 시점에 적용 |

### 선정 정책 v2 — `train-success-excluded-v2` [구현 — 모델 버전(v3) 학습, `trainer/selection.py`]

- 조건: snapshot **train 분할** ∧ `status = S` ∧ 명시 anomaly 라벨 아님(현행 `train-success-only-v1`) ∧ **행의 구간 비교 시각이 모든 제외 구간 `[from, until)` 밖**. 구간 비교 시각 = 학습 `timeBasis`와 같은 열(`intervalTimeBasis`, 11/15 사용자 결정; 현행 `persisted_at` = `data_observations.persisted_at`, 스냅샷 기간 자르기와 같은 열). 제외 구간이 1개 이상인데 시각이 없는 행은 "구간 판단 불가"로 학습에서 빼고 `excludedTimeUnknownCount`에 집계(`persisted_at`은 NOT NULL이라 현행 0). 판단 함수는 `exclusion_reason`(구 가칭 `is_training_eligible`) 하나
- 적용 범위: `is_model_version_request`(v3 키가 있고 `detectionPolicy`가 없음)인 기간 지정 학습만. `detectionPolicy`가 있는 요청(v1·v2 구성 경로, `rule_only` 포함)에 `excludedIntervals`가 있으면 워커가 `config_schema_not_supported_yet`으로 끝냄(v1·v2 읽기 투영은 `excludedIntervalCount`를 0으로 고정하므로 기록할 자리가 없음). prepared 학습(`snapshotId`만, [prepared-csv-import.md](prepared-csv-import.md))은 허용 키 밖이라 `prepared_invalid_job_input`(기존 코드)
- 워커 쪽 방어 검사: API가 400으로 거른 형식(0..32개, 오프셋 있는 ISO 8601, `from < until`, 요청 기간 안 — 기간은 밀리초로 잘라 비교, 겹침 없음·맞닿음 허용, `reasonCode` 허용 값, `note` ≤ 200자 또는 null, 키는 `from`·`until`·`reasonCode`·`note`만)이 큐에서 다시 틀리면 `invalid_job_input` 하나로 끝냄(API 코드 재사용 안 함). 구간 경계는 API 정규화와 같이 밀리초 정밀도만 받음. `excludedIntervals: null`도 `invalid_job_input`
- `policyVersion` 기록: 요청에 `excludedIntervals` 키가 있으면(빈 배열 포함) v2, 없으면 v1. 빈 배열 v2는 v1과 같은 행을 고르지만 v2 필드(`excludedIntervalsHash` = 빈 목록 hash)가 남음. **키가 없는 요청의 결과는 지금과 같음**(v2 필드 없음)
- **validation/test 분할에는 적용하지 않음**(현행 원칙 유지, 10/28 5.2). 제외 구간을 평가 정답(이상 라벨)으로 바꾸지 않음. snapshot 멤버십·분할도 바꾸지 않음
- 적용 지점: 모델 fit·판정선 보정(어댑터 입력 = 선정 행)·fit 연산(`group_median`·`group_centered` 통계 = 선정 행) 모두 같은 선정 결과. 합성 기준선 **두 경로**(ADBench `select_training`, ESB `fit_generator`)는 평가 대상 모델의 `training_settings`(`trainingSelection.policyVersion`이 v2일 때 `excludedIntervals`·`trainingPeriod`·`intervalTimeBasis`)로 같은 조건을 되살려 같은 판단 함수로 기준 행을 거름. 저장 구간의 hash가 `excludedIntervalsHash`와 다르면 `synthetic_training_selection_invalid`. `reference_reason`의 S 검사는 그대로(ESB는 판단 함수로 먼저 거른 행에 `fit_generator`를 적용)
- 최소 행: v2이고 선정 행 수(`selectedCount`)가 카탈로그 `inputRequirements.minTrainRows`(IF 600) 미만이면 fit 전에 작업 `failed` + `train_rows_insufficient_after_exclusion`(재시도 없음). `result_summary`에 실패 요약 `{snapshotId, splitCounts, methodId, minTrainRows, trainingSelection(v2 필드·trainingPeriod 포함)}`. snapshot 최소 행·그룹·블록(`worker/VALIDATION.md:145`)은 제외 전 멤버 기준이라 영향 없음. v1은 이 검사를 하지 않음(어댑터의 완전 행 검사 그대로). 사전 미리보기는 거래량 집계 API(아래)의 구간 밖 S 건수 합으로 근사(train 분할 비율 70%는 화면이 안내)
- `trainingSelection` 확장(config·resultSummary·fit 참조·`training_settings`에 같은 값, 기존 키 유지): `policyVersion`, `timeBasis`(학습 기준), `intervalTimeBasis`(구간 비교에 실제로 쓴 열 이름, 현행 `timeBasis`와 같음), `excludedIntervalCount`, `excludedByIntervalCount`, `excludedTimeUnknownCount`, `excludedIntervalsHash`, **`trainingPeriod {from, until, timeBasis}`**(요청 기간 그대로 — 모델 버전 목록·상세 응답에 노출되어 수식 추천 "운영 모델 학습 시작 ~ 현재"의 입력이 됨, [llm-recommendation-job.md](llm-recommendation-job.md)). 제외 건수는 서로 겹치지 않음: `excludedCount` = S 아닌 행 + `excludedExplicitAnomalyCount` + `excludedTimeUnknownCount` + `excludedByIntervalCount`(S·라벨 정상 행만 구간 검사)
- `excludedIntervalsHash`: 구간을 UTC `YYYY-MM-DDTHH:MM:SS.mmmZ`(API `toISOString()`과 같은 고정 길이)로 바꾸고 `from` 순으로 정렬한 `[{"from","until"}]`을 `json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)`의 UTF-8 바이트로 SHA-256 hex(소문자 64자). 빈 목록은 `[]`의 hash. 시험 벡터는 `worker/tests/test_training_selection.py`
- 구간 목록 자체는 `run_jobs.input_spec`·`ml_config_models.training_settings.excludedIntervals`(`[{from, until, reasonCode, note}]`, 위 UTC 형식·from 순, `reasonCode` 생략은 `other`, `note` 생략은 null)에 저장([model-version.md](model-version.md), 상세 응답 `models[].trainingSettings`로 노출). configuration_spec에는 hash만. v3 내용 hash(`contentHashVersion: 2`)는 `trainingSelection`을 넣지 않지만 학습마다 artifact ID가 달라 다른 구간의 학습은 다른 hash가 됨
- 학습 선정 개체(10/28 Q-B1 ★b `data_training_selections`)는 **이번 범위에서 보류**: 제외 구간은 train 요청에 포함(a′). snapshot 단독 생성(Q-B3 A/B)이 결정되면 `trainingSelectionId` 참조로 승격하고 평가 세트도 같은 개체를 참조 — 결정 질문 Q-T1

### 거래량 집계 API — #128 구현(구현에서 정한 값은 [models-ui.md](models-ui.md)), DB 인덱스는 아래 DB 요구

- `GET /api/pipeline/reports/volume?sourceId=<uuid>&from=<ISO>&until=<ISO>&bucket=month|day|hour|minute&timeBasis=esb_occurred_at|persisted_at&timezone=Asia/Seoul`
- 응답: `{sourceId, timeBasis, bucket, timezone, from, until, totalCount, timeUnknownCount, buckets: [{bucketStart, processCount, statusCounts: {S, F, P, N, other}}]}`. 빈 버킷은 0으로 채움(그래프 연속), `bucketStart`는 `timezone` 기준 경계(월은 1일 00:00, 일은 00:00, 시·분은 정각)를 UTC ISO로
- 기준: PROCESS 관측(`data_processes` ⋈ `data_observations`), `timeBasis=esb_occurred_at`이면 `source_log_occurred_at`(null은 `timeUnknownCount`로 분리, 버킷에 넣지 않음). revision 중복은 Backend 보고 규칙(execution별 최신 revision 1개)과 동일 — snapshot 멤버 규칙과 일치. UTC/시간대 규약은 [Backend 보고 계약](../backend/README.md)
- 단위·한도 [확정 11/02 9.4 "월 → 일 → 시간 → 분"; 상한은 제안, WebUI 11/02 대조값]: `month` 범위 제한 없음 / `day` ≤ 3년(1096일) / `hour` ≤ 92일 / `minute` ≤ 7일 — 초과 400 `volume_range_too_large` + `{bucket, maxDays}`. 화면 확대·축소(마우스 휠, 주식 차트처럼)는 보이는 범위에 맞는 단위로 **재조회**(범위가 그 단위 상한 안이면 더 작은 단위 허용). 한 응답의 버킷 수 상한은 단위 상한에서 파생(minute 7일 = 10,080개)
- DB 요구: `data_observations(source_id, source_log_occurred_at)` 인덱스 — migration 030의 부분 인덱스 `data_observations_source_occurred_idx`(`WHERE source_log_occurred_at IS NOT NULL`, [collector-metrics.md](collector-metrics.md) 1.2)로 충족. `source_log_occurred_at >= $1` 같은 조건은 `IS NOT NULL`을 함의해 이 인덱스를 쓰고, 시각 없는 행(`timeUnknownCount`)은 인덱스 밖이다. 재생(CSV) 데이터는 `persisted_at`이 재생 시각이라 ESB 시각 기준이 의미 있음(10/28 5.1)
- 용도: 새 학습 "기간 단계"(조회 범위 → [조회] → 일별 그래프 → 드래그/두 번 클릭으로 제외 구간 N개). 그래프는 선택 보조일 뿐, 제외 구간 자동 확정 없음

### capabilities·완료 결과 — #74 변경 제안 승계(모델 단위)

| 현재 문구 | 제안 |
|---|---|
| `models[{key,displayName,supported}]` | 유지 + `methodCatalog`([method-catalog.md](method-catalog.md) v2, `supported` = 그 방법 틀의 실행 가능 키(행 `executable.process`, 시계열 `executable.trend` — 11/30)) — #128 반영(현행 절) |
| "모델: `iforest`만 지원; … 422 `unsupported_model`" | 카탈로그 `ml:*` 중 그 틀에서 실행 가능한 것만 허용(행 `executable.process=true`, 시계열 `executable.trend=true` — 11/30), 그 외 422 `method_not_executable:<methodId>`; `unsupported_model`은 카탈로그에 없는 키로 축소 — 워커 #111, API #128 반영(현행 절) |
| "`rule_only`: modelKey 생략 필수" | v1 요청에 한함. v3는 룰 전용 학습 없음(룰은 학습 대상 아님) |
| `modelManifest` 단일 | **단일 유지**(변경 없음 — 모델 1개 = 버전 1개, [model-version.md](model-version.md) Q-M1 확정 11/02). `modelManifests[]`는 도입하지 않음 |
| `rule_ml` 가족 `hrBoth/hrRuleOnly/…`·`sr*` 셀 | `hr`은 "룰(hard+soft 조합 결과)"로 읽고 이름은 유지(기존 결과 변경 금지). `sr*` 셀은 영구 `not_applicable/sr_removed`(SR 폐기 — #111 반영 완료, 현행 절 `sr*` 항목과 동일) — 새 metricVersion에서 제거 검토 |
| "병렬/rule_only/ml_only 선택 모드·기한·수동 승인 보존" | v1 구성에 한함; v3는 활성 모델 집합 리비전 + 룰 세트 리비전 + 운영 설정 `detectionPolicy` 리비전(세 가지, evidence v4 `activeModelSetRevision`·`ruleSetRevision`·`detectionPolicyRevision`) 보존 |
| "기존 Rule 또는 HR을 SR로 별칭 처리하지 않음" | 유지하되 SR 폐기 뒤에는 "등록 Rule(`rule:*`)·상태 HR(`hr:*`) 결과를 `hard:*`/`soft:*`로 **자동 번역하지 않음**(v1·v2 행은 읽기 투영만, [model-version.md](model-version.md) 조회 절)"으로 보완 |
| `kind=compare` 결과 | `replacementRecommendations[]`(modelKey별, 같은 종류끼리만)는 `replacement-recommendation-v1`로 완료 시 1회 계산·불변(v1 구현 11/15 — 위 비교 작업 절); `resultSummary.ruleSet{revision, contentHash}`·`detectionPolicy{revision, policy}`·`activeModelSetRevision` 기록 |

### PostgreSQL 세션이 찾은 계약 누락 3건 — 명시(10/21 인수인계 4절)

1. `run_jobs_v03_contract` CHECK(`004_erd_v03_contracts.sql:71-87`, `011:13-32`에서 재정의): kind별 queue·producer·role 조합을 **열거**하므로 새 kind는 반드시 분기에 추가. 이 계약이 요구하는 추가: `recommend_thresholds` → `llm_recommendation` 분기([llm-recommendation-job.md](llm-recommendation-job.md)). train 요청 확장 키(`excludedIntervals`·`timeBasis`)는 `input_spec` jsonb 안이라 CHECK 무관. **자동 비교 평가**가 시스템이 접수하는 `compare`는 현행 분기(`producer_kind='user'`·`requester_role='admin'`)를 만족하도록 **학습 요청 관리자를 승계**해 접수(분기 확장 없음)
2. `erd_v03_validate_job`의 llm_spec 필수 kind 목록(`004:213` → `011:60`)·LLM 완료 시 `run_llm_results` 필수 목록(`004:227` → `011:76-77`)·`run_llm_results_kind_check`(`004:112` → `011:36-37`)·`run_llm_results_check`(`004:120-121` → `011:39-41`): `recommend_thresholds` 추가 필요. `recommend_methods`는 011에 이미 있고 보류 상태여도 유지
3. `ml_config_versions` 불변 트리거: `004_feature_pipeline.sql:84-96` `pipeline_immutable`로 **이미 존재** → #74 "선택: 불변 트리거 추가"는 불필요. 룰 세트 이력 테이블([rule-set.md](rule-set.md))은 **새로** 불변 트리거 필요

### 결정 질문

| # | 질문 | 제안 |
|---|---|---|
| Q-T1 | 제외 구간 고정 위치: train 요청 포함(a′, 이번) vs 불변 학습 선정 개체(10/28 ★b) | a′로 시작, snapshot 단독 생성(Q-B3) 결정 시 b로 승격 |
| Q-T2 | `timeBasis` 기본값 `persisted_at`(호환) 유지 | 유지, 새 화면은 명시 전송 |
| Q-T3 | 제외 구간 상한 32·사유 코드 5종(`reasonCode` 선택, 기본 `other`) | 제안값 |
| Q-T4 | 거래량 집계 단위별 상한(month 무제한 / day 3년 / hour 92일 / minute 7일) | WebUI 대조 제안값. DB 응답 시간 측정 뒤 조정 |
