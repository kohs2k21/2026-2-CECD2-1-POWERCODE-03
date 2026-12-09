Created: 2026-10-09T23:47:02.2964769+09:00
Updated: 2026-11-30T21:00:00+09:00
Author: frontend_operations_builder / #103·#105·운영 설정 하위 7·운영 계측 연결 Claude Code(WebUI builder)
Status: current

# 운영 관측 · 이상 근거 조회 UI 계약

- 범위: `/operations` user/admin 공용 운영 조회(개요 위젯·수집 탭, #103). 관리자 탐지 작업 조회 모델과 별도. 탐지 설정 › 운영 설정·모델 교체(하위 7)의 방법별 운영 상태·활성 집합 API는 아래 두 절
- 연결: `GET /api/operations/*` 읽기 API 6개 백엔드 구현(#103, `backend/src/routes/operationsRoutes.ts`·`services/operationsReadModel.ts`). 아래 이벤트 상세·피드백 API는 미연결
- 인증: 기존 Bearer·401 세션 정리·403 권한 부족; 서버의 사용자 권한 검사 필수
- 권한: `/api/operations/*`는 user/admin 모두 GET만(집계만), 쓰기 경로 없음. 입력 모드 변경은 기존 관리자 전용 `POST /api/inputs/:sourceId/mode`(user 403)
- 데이터: 운영 집계·구성 버전·판정 근거만 허용; 원본 값·BODY·고객 로그·인증값·오류 원문(`last_error`)·입력 설정 원본 반환 제외
- 저장소: 기존 테이블만 조회(이 API는 마이그레이션·스키마를 바꾸지 않는다 — 030·031 표·열은 Collector·Detector 계약). 조회 실패 503 `operations_storage_unavailable`(오류 원문 미노출), 잘못된 요청 400(`invalid_source_id`·`invalid_layer`·`invalid_days`·`unknown_operations_filter`), 없는 원천 404 `source_not_found`
- 화면 오류 제목: 404 `source_not_found` = `<항목> · 원천 없음`, 그 외 404·503 = `<항목> 미연결`, 기타 = 조회 실패
- null 의미: 저장·계측되지 않은 값은 `null`(개요는 키 생략) = 화면 `측정 불가`/`—`. 0은 실제로 센 모집단이 0일 때만. 고정값·추정값·성공 대체 금지
- 조회(공통): 계정별 query key·AbortSignal·세션 변경 지연 응답 제외(`useAccountQuery`); 자동 재시도·포커스/재연결 재조회 없음, 수동 새로고침(`운영 관측 새로고침`). 예외: 수집 현황은 입력 실행 `running`일 때만 5초(`RUNNING_POLL_MS`)

## GET /api/operations/overview

- 허용: user/admin; 읽기 전용, 쿼리 없음. 범위: 전체 원천
- 필수: `observedAt` ISO 시각(DB 시계), `maxAgeMs` 서버 신선도 정책의 양수 ms(현재 60000)
- 선택: `activeConfigurationVersion`, `endToEndLatencyMs`, `queueWaitP95Ms`, `collectorEps`, `cpuPercent`, `memoryPercent`, `diskPercent`, `alertDeliverySuccessPercent`, `activeConfiguration`, `operationalState`
- 수치: 유한·0 이상, Percent 항목 100 이하
- 현재 제공: `collectorEps` = 최근 60초 저장 관측 수/60(전 계층). `queueWaitP95Ms` = 전체 원천 detect 작업 생성 → 첫 시도 시작 최근 1시간 p95(표본 없으면 생략). 알림 전달률은 계측 없음 → 키 생략
- 자원([collector-metrics.md](collector-metrics.md) 4.3, migration 030 표본기): 신선 = `measured_at`이 DB 시계 −180초 ~ +5초. `cpuPercent` = 신선한 최신 `ops_resource_measurements` 행이 `cpu_status='measured'`일 때 `cpu_percent`, `memoryPercent` = 같은 행이 `memory_status='measured'`일 때 `memory_used_bytes/memory_total_bytes×100`, `diskPercent` = `storage_key='database_data'`(`target_kind='filesystem'`) 최신 행이 신선하고 `measured`일 때 `used/(used+available)×100`(`artifacts`로 대신하지 않음, 최신 행이 측정 불가·오래됨이면 이전 measured 행으로 거슬러 가지 않음). 그 밖은 키 생략. 화면: 저장공간 위젯의 CPU·메모리 고리(12/01, 키가 없으면 그 고리만 빈 고리 `—` · `측정 불가`, 개요 조회 실패는 고리 아래 한 줄 `운영 관측` 조회 실패). `diskPercent`·`collectorEps`·`alertDeliverySuccessPercent`는 화면 자리가 없어 API만
- `endToEndLatencyMs`: ESB 로그 발생 → 판정 저장 실측(전체 원천 최근 1시간 `latency_status=measured` 판정의 `source_latency_ms` 중 0 이상만의 중앙값); API 수신 시각 기준 재기산 금지. Detector는 [detection-decision.md](detection-decision.md) 18절 조건(관측 `clock_status` offset·verified_tz·assumed_tz(KST로 해석한 시각) ∧ 출처 `live` ∧ 첫 revision ∧ 재판정 아님 ∧ 원천 시각 있음)일 때만 `measured`로 저장하고 그 밖은 `unavailable`. 음수 표본(원천 시계가 DB 시계보다 앞섬)은 분위수에서 뺀다(개수는 latency `endToEnd.skewCount`). 0 이상 `measured` 판정이 없으면 키 생략 = 화면 단계 흐름 위젯의 `원천 발생 → 판정` 값 `측정 불가`
- `activeConfiguration`: `ops_system_state` 운영 포인터. 없으면 `null`(운영 구성 없음). 객체 `configVersionId`, `sourceId`, `revision`, `changedAt`, `detectionMode`(`configuration_spec.detectionPolicy.mode`), `ruleCount`(`ml_config_rules`), `ruleSeverityCounts`(info/warning/critical), `models[]`(`modelKey`, `adapterName`, 추가 `methodName`·`frame` — 아래 모델 이름표). #94 룰 세트·활성 모델 집합 구현 후 그 기준으로 교체
- `operationalState`: 구성 없이(v04) 운영되는 기준 — `ops_operational_state` 뷰(한 문장 = 한 스냅샷) `ruleSetRevision`, `activeModelSetRevision`, `models[]`(활성 집합 `modelKey` + 추가 `methodName`·`frame`). 뷰 행이 없으면 `null`(확인 불가). 화면(12/01부터): 룰 버전·룰 수는 개요 화면에 보이지 않는다(상태 줄은 연결 상태·최근 관측만). `models[]`는 룰·모델 작동 상태 위젯의 모델 칸 이름에 쓴다(아래 "개요 위젯·배치")
- 모델 이름표(추가 필드, 11/28): `activeConfiguration.models[]`·`operationalState.models[]` 항목에 `methodName`(카탈로그 방법 `displayName` — 알고리즘 이름) · `frame`(`row`|`trend`, 카탈로그 방법 `frame` 그대로). 카탈로그에 없는 키는 둘 다 `null`(지어내지 않음). 기존 키·의미는 그대로이고 추가 키만 늘었다 — 기존 소비자에 영향 없음. 틀 이름 문자열(행 단위 모델 등)은 응답에 넣지 않는다(화면 한 곳 [ui.md](ui.md) 틀 용어)
- 모델 이름(화면, 12/01): 룰·모델 작동 상태 위젯의 모델 칸 이름 = `<틀 이름> · <methodName>`(틀을 모르면 `머신러닝 모델`, `methodName`이 없으면 `modelKey`). 운영 모델이 없으면 모델 칸 없이 규칙 칸만
- `stages` 선택 키: `collector`, `redaction`, `observationQueue`, `detector`, `judgmentStore`
- 단계 선택 필드: `state` healthy/degraded/stopped/unknown, `pendingCount` 0 이상 정수, `oldestWaitMs` 0 이상 ms, `lastProcessedAt` ISO 시각
- 단계 의미: Collector 수집 → 민감 필드 제거 → 관측 저장·ID 큐 등록 → Detector 조회·추론 → 판정 저장
- 현재 출처: collector `lastProcessedAt` = 최신 `data_observations.persisted_at`; observationQueue `pendingCount`·`oldestWaitMs` = `detection_logs` pending 수·최장 대기; detector `pendingCount` = leased(처리 중) 수, `lastProcessedAt` = 최신 detector 계측 시각; judgmentStore `lastProcessedAt` = 최신 `decided_at`. `redaction`(별도 기록 없음)·모든 `state`(건강 판정 근거 없음)는 생략
- 누락: — 확인 불가; 0 대기량은 실제 제공 시에만 0 표시
- 신선도(12/01 정정 — 서버·화면 시계 차이): `observedAt`은 서버(DB 시계)가 응답을 만든 시각이라 화면은 응답을 받은 화면 시각(`receivedAt`)부터 경과를 잰다 — 받은 뒤 `maxAgeMs`가 지나면 오래됨. 시계 차이 `observedAt − receivedAt`는 ±5분까지 정상(PC 시계는 서버와 몇 초~몇 분 어긋나는 것이 보통, 5분은 흔한 시계 어긋남 허용 기준). +5분보다 크면(서버가 크게 앞섬) 확인 불가, −5분보다 작으면(받을 때 이미 5분 넘게 지난 관측 — 캐시·재전송 응답이거나 화면 시계가 크게 빠름) 오래됨. 조회 실패·오래됨에 정상 배지 금지. 파이프라인이 멈춘 것은 `observedAt`이 아니라 단계별 `lastProcessedAt`(단계 흐름 위젯)으로 보인다
- 이전값: 재조회 실패·오래됨 시 최근 관측 시각과 상태를 함께 보존
- 실시간 연결: 운영 현황 화면은 판정 이벤트 연결(SSE)을 쓰지 않는다. 상태 줄의 `서버 연결됨`은 운영 관측 조회 성공 + 관측 신선도 뜻이며 Collector·큐·Detector가 건강하다는 증거가 아니다(아래 "상태 줄")

## GET /api/operations/collection?sourceId=

- 허용: user/admin(입력 모드는 읽기 전용 요약). 수집 탭 카드·개요 `수집 요약` 위젯
- `source`: `id`, `datasetKey`, `displayName`, `ingestionMethod`
- 쿼리: `sourceId`(필수), `hourlyBasis`(선택: `persisted_at` 기본 · `source_event`, 그 밖의 값 400 `unknown_operations_filter`)
- `input`: 입력 전환 미등록 원천이면 `null`. `mode` api/csv/paused, `revision`, `status`(현재 실행 running/paused/completed/failed 또는 null), `updatedAt`, `workerHeartbeatAt`, `csv`(`replayKey`, `recordCount`, `rate` 초당 행, `repeat`, `position`, `total`=recordCount×repeat, `actualRate`) 또는 null, `api`(`pollSeconds`, `lastSuccessAt`, `lastAttemptAt`, `sinceLastSuccessMs`) 또는 null. `lastError`·`error_code`·설정 원본 미포함(관리자는 `/api/inputs`)
  - `api.lastSuccessAt`·`lastAttemptAt` = 현재 실행(`ops_input_controls.run_id`)의 `ops_input_runs.last_success_at`·`last_attempt_at`, 없으면 null. `sinceLastSuccessMs` = DB 시계 − `last_success_at`(ms), 성공 없음 null
  - `csv.actualRate` = 실행 `status='running'`일 때만 이 원천 최근 60초 저장 관측 수/60(행/초, 전 계층, 저장 0이면 0), 그 밖 null. 목표 `rate`와 비교용([collector-metrics.md](collector-metrics.md) 2절)
  - 화면: 와이어프레임 입력 모드 카드에 이 값들의 자리가 없어 표시하지 않는다(API만)
- `layers[]`: T/P/M/B 4행 고정. `storedCount`(누적), `lastMinuteCount`(최근 1분 저장), `lastPersistedAt`, `revisionArrivalCount`(`revision_no>1`), `sourceTimeKnownCount`(`source_log_occurred_at` 있는 관측 수), `lastSourceEventAt`(`max(source_log_occurred_at)`). 해당 계층 관측이 없으면 0·null(전수 집계). BODY 값은 수집하지 않음(B는 참조 행 수만) — 화면 `수집 안 함 · 판정 입력 아님`. 원천 시각 두 값은 화면 자리가 없어 API만
- `hourly`: 기본 `{layer:'T', basis:'persisted_at', items[24]}` 최근 24시간 시간별 T 저장 건수(마지막 = 진행 중인 현재 시간), 저장 시각 기준. `hourlyBasis=source_event`이면 `{layer:'T', basis:'source_log_occurred_at', items[24], timeUnknownCount}` — 칸 = 원천 발생 시각이 그 시간에 드는 T 관측 수(030 부분 인덱스), `timeUnknownCount` = 같은 24시간 창에 저장됐지만 원천 시각이 없는 T 관측 수. CSV 재생은 원천 시각이 과거라 칸이 비는 것이 정상(0 = 실제로 센 0). 화면은 기본(저장 시각)만 부른다
- `history[]`: 최근 입력 실행 10건(`ops_input_runs`) `id`, `createdAt`, `mode` api/csv, `replayKey`, `status`, `lastSuccessAt`, `acceptedCount`. 모드 전환 감사 이력 테이블이 없어 실행 단위 이력

## GET /api/operations/latency?sourceId=

- 허용: user/admin. `window` = `1h`, `stages[]` 순서 고정: `collector`, `persist`, `detectionQueue`, `detector`, `judgmentStore`
- 각 단계: `samples`, `p50Ms`, `p95Ms`, `recentFailures`, `queuePending`(+`oldestWaitMs`). 표본 없으면 분위수 null
- collector·persist: 고객 API 조회 표본(`ops_api_poll_samples.duration_ms`·`db_commit_ms`). CSV 재생은 표본 없음 → null. collector 실패 = `error_code` 있는 표본 수(표본 없으면 null)
- detectionQueue: 대기 = detect 작업 생성 → 첫 시도 시작(`run_jobs`·`run_job_attempts`). 작업의 원천은 입력 manifest `source_id`(v03·v04 공통). `queuePending`·`oldestWaitMs` = 해당 원천 `detection_logs` pending. 원천 범위는 `payload.sourceId`, sourceId 없는 이전 CSV 재생 메시지는 `payload.observationId`의 관측 원천으로 확인(`pg_queue.py` claim 범위와 같은 규칙, 누락 없음)
- detector: `ops_pipeline_measurements(stage='detector')`. 실패 = 1시간 내 failed detect 작업 수(원천은 입력 manifest `source_id`)
- judgmentStore: `ops_pipeline_measurements(stage='judgment_store')`(migration 031). Detector가 첫 판정마다 판정 쓰기 트랜잭션 진입 → COMMIT 완료를 단조 시계로 재서 COMMIT 뒤 1행을 쓴다(재판정 제외, [detection-decision.md](detection-decision.md) 19절). 원천(관측 `source_id`)별 최근 1시간(`measured_at`) `duration_ms` p50·p95·표본 수, 실패 수 null. 031 적용 전·표본 없음은 `samples 0`·분위수 null. 화면 `판정 저장` 줄
- `endToEnd`: `{window:'1h', samples, p50Ms, p95Ms, skewCount, reason}` — 이 원천 관측의 최근 1시간(`decided_at`) `latency_status='measured'` 판정 `source_latency_ms`(부호 있는 원값). 0 이상만 분위수·`samples`, 음수는 `skewCount`(0으로 자르지 않음). `reason`(분위수 null일 때만, 그 밖 null): 음수만 있음 `source_clock_skew` / 표본 없음 `source_time_unavailable`
  - Detector는 [detection-decision.md](detection-decision.md) 18절 조건(`assumed_tz` 포함)이면 판정 행을 `measured`로 저장한다. 화면은 `원천 발생 → 판정: <p50>`만(와이어프레임 문구), p95·`skewCount`·`reason`은 API만
  - 관측 저장 → 판정(DB 시계 내부 구간) 줄은 두지 않는다(사용자 결정 11/15)
  - 비용: 기간 조건(`decided_at`)에 쓸 수 있는 색인은 038 `run_process_decisions_decided_idx`(decided_at, id)다. 038 전에는 판정 표를 훑었고(method-status와 같은 한계), 038 뒤 이 조회가 그 색인을 쓰는지는 확인하지 않음
- `sourceToStored`: 원천 → 저장 지연, [collector-metrics.md](collector-metrics.md) 3.2 그대로 — `{window:'1h', samples, p50Ms, p95Ms, skewCount, excludedCounts:{unparsed, absent, legacyUnknown}, reason}`. 후보 = P·`revision_no=1`·최근 1시간 `persisted_at`·출처 `mode='api'`, 표본 = 후보 중 `ingest_phase='live'` ∧ `clock_status IN (offset, verified_tz, assumed_tz)`의 `persisted_at − source_log_occurred_at`. 0 이상만 분위수, 음수는 `skewCount`. `reason`: 표본 있음 null / 음수만 `source_clock_skew` / live 후보에 원천 시각 없음(`unparsed + absent > 0`) `source_time_unavailable` / 그 밖 `no_live_api_samples`. 화면(사용자 11/15, Q2 "API만"을 대체): 수집 탭 `단계별 지연` 표 끝 행 `원천 → 저장` — p50·p95(null이면 `측정 불가`), 대기·적체·최근 실패 칸 `—`. `samples`·`skewCount`·`excludedCounts`·`reason`은 API만. 키가 없는 응답(예전 API)도 `측정 불가`
- `clockCheck`: 시간대 가정 확인용, [collector-metrics.md](collector-metrics.md) 3.4 — `{window:'1h', assumedTimezone:'Asia/Seoul', sourceClockBasisStatus, sampleCount, p50Ms, p95Ms, negativeRatio}`. 표본 = `sourceToStored` 후보 중 live ∧ `assumed_tz`의 부호 있는 ms(음수 포함 분위수). `sourceClockBasisStatus` = `ops_sources.clock_basis->>'status'`(없으면 null), `negativeRatio` = 음수/`sampleCount`, `sampleCount` 0이면 세 값 null. 지연 지표가 아니며 화면 자리가 없어 API만

## GET /api/operations/source-fields?sourceId=&layer=T|P|M|B

- 허용: user/admin. 최근 저장 관측 최대 1000건(`sampleLimit`) 표본, `sampleSize`
- `fields[]`: `name`, `presentCount`(값 있음), `nullCount`(키 있음·null), `missingCount`(원천 미제공 `missing_fields`). 값 자체 미반환
- `qualityFlags[]`: `flag`(예: `invalid_numeric:<field>`, `execution_identity_unverified`), `count`
- 화면: 필드·지원 여부 = 제공/미제공, 결측·품질 = (null+미제공)/표본 + 해당 필드 품질 표시. BODY는 `수집 안 함 · 판정 입력 아님`

## GET /api/operations/storage

- 허용: user/admin. `measuredAt`, `databaseBytes` = `pg_database_size(current_database())` 실측
- 측정 행: Collector `resources` 표본기([collector-metrics.md](collector-metrics.md) 4.1·4.3)의 `ops_storage_measurements`(`target_kind='filesystem'`). 키마다 최신 행 하나만 보고(`DISTINCT ON (storage_key)`), 신선 = DB 시계 −180초 ~ +5초. 최신 행이 측정 불가·오래됨이면 이전 measured 행으로 거슬러 가지 않는다
- `disks[]`: 키 `database_data`, `artifacts` 순서 2개 고정 `{storageKey, status, filesystemKey, capacityBytes, usedBytes, availableBytes, warningState, reasonCode, measuredAt}`. 행 없음 `status:'unavailable', reasonCode:'not_measured'`(값·`filesystemKey`·`measuredAt` null), 오래됨(미래 포함) `status:'unavailable', reasonCode:'measurement_stale'`(값 null, `filesystemKey`·`measuredAt`은 그 행 값) — 두 사유는 API가 붙이고 `warningState:'unknown'`. 신선한 행은 표본기 값·사유(`mount_not_visible`·`statvfs_failed` 등) 그대로
- `disk`: `disks[]`의 `database_data`가 `measured`일 때 `{storageKey, capacityBytes, usedBytes, availableBytes, warningState, measuredAt}`, 아니면 `null`(`artifacts`로 대신하지 않음) = 화면 `데이터 마운트 · 측정 불가`
- 화면(저장공간 위젯, 12/01): 데이터 마운트 고리 `<used/(used+available)>`(df Use%·개요 `diskPercent`와 같은 분모, 올리면 `사용 · 여유 · 전체 · 측정` = `usedBytes`·`availableBytes`·`capacityBytes`·`measuredAt`)·`PostgreSQL <databaseBytes> · 여유 <availableBytes>`·CPU·메모리 고리(개요 `cpuPercent`·`memoryPercent`, 개요 절). `artifacts`·`warningState`·`reasonCode`는 화면 자리가 없어 API만

## GET /api/operations/decision-trend?days=1..90

- 허용: user/admin. 기본 `days=3`, `days`는 1~90 정수(앞자리 0·소수·범위 밖 400 `invalid_days`, 12/01 상한 14 → 90 — 운영 현황 판정 추이 한 줄판 30일 기본·휠로 넓히기), 시간대 `Asia/Seoul` 판정일
- 비용(12/09, 038): 기간 안 판정(`decided_at`)에서 출발한다 — 관측마다 기간 안 최신 판정 1건, 그 관측들의 실행만 리비전 순위를 매겨 최신 리비전인지 본다(범위·리비전·판정 규칙은 아래 집계 줄과 같음). 이상 신호·미확인 판정은 evidence를 풀지 않고 038 부분 색인 집합으로 센다. 읽는 행은 기간 안 판정 수에 비례한다(기간이 길수록 늘고, 원천 전체 이력과는 무관). 원천은 한 질의에서 live·replay를 함께 센다. 이 트랜잭션만 `work_mem` 64MB
- 전 원천 합산, 운영 구성과 무관(구성 없는 v04 판정 포함). 운영 구성이 없어도 같은 형식. 응답 `timezone`, `from`, `until`, `items[]`
- 집계: 운영 리포트 `operational-v1`(`/api/pipeline/reports/operational`)의 `configVersionId` 생략 경로와 같은 범위·최신 리비전·최신 판정 규칙과 건수 조건(`DECISION_TREND_SQL`, 판정 수·판정 가능·이상만 세고 evidence는 풀지 않음 — 이상 신호·미확인은 038 부분 색인 집합)을 원천마다 한 번 실행(live·replay 범위를 한 질의에서 합산, 입력 범위 미확인 관측 제외)
- `items[]`: 기간의 모든 날(판정 없는 날은 `decisionCount` 0·비율 null). `day` YYYY-MM-DD, `decisionCount`, `anomalySignalRatio` = 이상/판정 가능(분모 0이면 null), `unavailableRatio` = (판정 − 판정 가능)/판정(판정 0이면 null) — 화면 날짜/판정/이상 신호/정상 여부 미확인

## GET /api/operations/method-status?period=1h|24h

- 허용: user/admin(집계만). 기본 `1h`. 400 `invalid_period`·`unknown_operations_filter`, 저장소 실패·요청 전체 DB 시간 10초 초과(문장마다 남은 시간을 `statement_timeout`으로) 503 `operations_storage_unavailable`(부분 결과 없음)
- 대상: 지금 운영 중인 방법만 — 현재 룰 세트의 켜진 이상 규칙(내장 목록 순)·이상 징후 규칙(룰 세트 순) + 활성 모델 집합의 모델(집합 순). 같은 REPEATABLE READ 안에서 읽어 `ruleSetRevision`·`activeModelSetRevision`과 맞음
- 원천: 기간 안(`decided_at`) 판정 행의 `evidence.methodResults[]`(의미 정본 detection-decision.md 11.5·11.6). v4 판정 = `methodResults`가 배열인 행(evidence v4만 이 키를 둔다). 판정 표는 한 문장에서 한 번만 읽고 evidence에서 `methodResults`만 한 번 꺼내 MATERIALIZED로 모든 수를 센다(TOAST 값을 다시 풀지 않게). 모델은 `modelVersionId`가 지금 활성 버전인 결과만 센다(같은 `ml:<key>`의 이전 버전 결과 제외)
- `methods[]`: `methodId`, `category`, `modelVersionId`(모델만), `enabledSince`(규칙은 끊김 없이 켜져 있기 시작한 룰 세트 리비전 저장 시각 — 최근 1000개 리비전까지 거슬러 읽음, 모델은 `activatedAtRevision`의 변경 시각), `runs`, `succeeded`(판단하지 않음 `not_applicable` 포함), `notReady`, `failed`, `anomalous`(true), `timeouts`(`cause=timeout`), `causes[]`(미판정 `cause`별 건수, 많은 순), `lastRunAt`, `elapsedP95Ms`(`elapsedMs` p95 — 시도 기한 기준점부터, 순수 소요 시간 아님). 실행 0이면 수치 0·null
- 전체: `decisionCount`(v4 판정 수), `legacyDecisionCount`(v1·v3 판정 — 방법별 결과가 없어 집계 밖), `failedWithoutDecision {count, byCode[{code,count}]}`(기간 안 끝난 detect 작업 중 판정 행 없이 failed, `error_code` 없으면 `job_failed`), `firstRunWaitMs`(3600000 — 첫 실행 대기 기준, 사용자 11/02 9.8 예시값), `from`·`until`·`period`
- 시계열 모델(활성 집합 항목 `frame='trend'`, 11/30): PROCESS 판정 방법이 아니라 위 원천 대신 035 `run_trend_decisions`에서 센다(trend-decision.md 12.1) — `runs` = (대상 × 1분 tick) 판정 행, `succeeded`·`notReady`·`failed`·`anomalous` = 그 행의 상태·이상, `timeouts` 0, `causes[]` = 미판정 `cause`(실패는 `failure_code`), `lastRunAt` = 최근 `decided_at`, `elapsedP95Ms` = `decided_at − evidence.window.watermarkAt` p95(칸 확정 뒤 판정까지). 그 항목에만 `frame:"trend"`를 붙인다(행 항목·규칙 항목은 키 없음 — 기존 응답 그대로). 활성 시계열 버전이 있을 때만 판정 표를 한 번 더 읽는다(`decided_at` 기간 + `model_version_id`, 색인 없음 — 판정 표를 훑음, 행 수 = 대상 수 × 1,440/일)
- 한계: 기간 조건(`decided_at`)에 쓸 수 있는 색인은 038 `run_process_decisions_decided_idx`(decided_at, id)다. 038 전에는 판정 표를 훑었고(표 크기에 비례), 038 뒤 이 조회가 그 색인을 쓰는지는 확인하지 않음. 방법별 p95 정렬이 디스크로 넘치지 않게 이 트랜잭션만 `work_mem` 64MB. 마이그레이션·스키마 변경 없음

## 운영 설정·모델 교체 화면 — 탐지 설정 하위 7

- 화면: `/detection/operations`(운영 버전 overview, 사용자 9.6), `/detection/operations/replace?step=1|2|3`(모델 교체 3단계). 와이어프레임 #93 `detect-ops`·`cmd-replace`. 판정 정책(`detectionPolicy`)은 표시하지 않음(Q-M10)
- 조회: `GET /api/operational-state`(룰 세트·활성 집합·정책 리비전 한 번에, model-version.md 일관 읽기), `GET /api/rule-set`(규칙 이름·조건), `GET /api/operations/method-status`, `GET /api/active-models/history`, `GET /api/configurations`(교체 후보, `applicationEligibility`), 비교 평가(`evaluationsApi.ts` → `GET /api/comparisons`(+`/:id`), [evaluations-ui.md](evaluations-ui.md)). 11/15 Trainer 추천 계산 전 비교 결과는 교체 추천이 없어 추천 카드는 `모델 교체 추천 미연결 · not_implemented_v1`. 11/15부터 완료 비교는 추천 원소(추천 없음 포함, `decision`)를 저장한다([config-comparison-evaluation.md](config-comparison-evaluation.md) "교체 추천 v1 대응(11/15)" 절). 추천 카드 표시 규칙(교체 추천만, 미연결 조건)은 [evaluations-ui.md](evaluations-ui.md) "운영 설정 교체 추천 카드"
- 배치(사용자 11/30): 카드 밖 맨 위 명령 줄 없음. 화면 맨 위는 위에서부터 결과 안내(모델 교체에서 넘겨받음·운영에서 제외, 있을 때만) → 모델 교체 추천 알림 패널(보일 추천이 있을 때만, 조회 중에는 자리 없음) → 첫 카드 `운영 버전 상태`. 둘 다 없으면 첫 카드가 왼쪽 메뉴 윗선에서 시작한다. 이 카드는 위에서부터 ① 요약 상자(이름 + 값, 둥근 테두리 상자 여러 개: `룰 버전`(값 = 번호, 아래 작게 마지막 변경 · 변경자 · 룰 설정으로 이동) · `이상 규칙` `n/m 켜짐` · `이상 징후 규칙` `n/m 켜짐` · `운영 머신러닝 모델` `n개` · `<기간> 판정` `n건`(옛 형식 판정이 있으면 아래 작게) · `판정 없이 실패` `n건`(아래 작게 `<기간> · 내역 · 방법별 집계와 별도`)) ② 구분선 + `현재 운영 룰` 구역(표) ③ 구분선 + `현재 운영 머신러닝 모델` 구역(제목 줄 오른쪽 `모델 교체`, 표, 모델 없음 문장, 상태 기준 설명은 표 바로 아래 작게 — 작동 상태 조회 전·실패에도 구역 제목과 `모델 교체`는 보인다). 운영 상태·룰을 읽는 중이거나 실패하면 같은 카드 자리에 조회 중·실패 표시, 이전 값이 남아 있는 동안 다시 읽기가 실패하면(운영에서 제외·복원 뒤, 다시 들어왔을 때) 이전 값과 함께 카드 안 맨 위에 같은 실패 표시와 [다시 조회], `모델 교체`는 카드 제목 줄 오른쪽(늘 누를 수 있음)
- 판정 없이 실패 내역: `작업 실패 n`(코드 없음 `job_failed`) · `룰 세트 읽기 실패 n`(`rule_set_*`) · 그 밖 `<코드> n`
- 상태 배지(사용자 9.7·9.8): 실행 0 → `enabledSince`부터 `firstRunWaitMs` 안이면 `적용됨 · 첫 실행 대기`, 지나거나 시각 모름이면 `점검 필요 · 실행 없음` / 미판정(not_ready+failed) 10% 이상 `점검 필요` / 2% 이상 또는 기한 초과 2% 이상 `주의` / 그 밖 `정상`
- 명령: `모델 교체`(3단계, `현재 운영 머신러닝 모델` 구역 제목 줄), `복원`(`모델 교체 이력` 카드 제목 줄 오른쪽, 이력 첫 쪽을 읽기 전엔 비활성. 이전 리비전 중 지금과 다른·모델 있는 집합, 최신순·같은 집합 1번. 후보마다 `현재 X 자리`/`추가 운영`, 그 집합에 같은 종류가 없어 빠지는 지금 운영 모델은 `X → 제외` → `POST /api/active-models/restore`, 확인 체크가 `confirmRetire`를 겸함), 모델 행 `운영에서 제외`(retire, 확인 체크). 결과 안내(모델 교체에서 넘겨받은 결과·운영에서 제외 = 화면 맨 위 추천 패널 위, 복원 = `모델 교체 이력` 카드 바로 위, 사용자 11/30)(적용됨 · 운영 모델 X로 전환됨 / 제외됨, 실패는 와이어프레임 형식 `<서버 코드> · 운영 모델 <현재> 유지`)
- 운영 설정 운영 모델 표(11/28): 틀 2자리 표. 첫 열 `자리 · 모델`(틀 이름 + 알고리즘 이름), 행 단위 모델 → 시계열 모델 순, 운영 모델이 없는 자리는 한 줄 `<틀> 없음 · 운영 중인 <틀>이 없습니다`(그 틀에 학습할 수 있는 알고리즘이 없으면 ` · 학습할 수 있는 알고리즘 없음(<이름> <executableReason 코드>)`). 틀을 모르는 운영 모델은 맨 아래 `틀 미확인`. 카탈로그를 아직 못 읽었으면 자리를 나누지 않는다(빈 자리를 사실처럼 보이지 않게). 표 설명 `틀마다 1개 운영 · 같은 틀이면 교체, 빈 틀이면 추가`([model-version.md](model-version.md) "두 틀 — 활성 집합 규칙" 절). 자리 묶음은 카탈로그 틀 기준. 이미 저장된 집합이 틀당 1개를 어기면(틀 키 없는 과거 스냅샷에 행 틀 모델 2개 등) 두 모델이 같은 자리에 함께 보이고 각 행의 `운영에서 제외`로 정리한다(빼기는 틀 점유 검사를 하지 않는다). 시계열 자리의 운영 모델(카탈로그 틀 또는 활성 집합 항목 `frame`이 `trend`)은 상태·실행 수치 칸을 `—` 한 칸으로 비운다(11/30): `method-status`는 PROCESS 판정 시도에서만 세어 시계열 모델은 늘 실행 0이라 `점검 필요 · 실행 없음`이 잘못 뜨기 때문이다. 이름·버전·적용 시각·`운영에서 제외`는 그대로. 시계열 판정 집계가 오는 서버(그 항목 `frame:"trend"`)면 그 값을 보이고 상태 배지는 판정 실패(`failed`) 비율만 본다(10% 이상 `점검 필요`, 2% 이상 `주의`, 실행 0은 행 단위와 같은 첫 실행 대기·실행 없음 — 사용자 11/30, 미판정은 건수가 적은 대상에서 흔해 기준 밖). 시계열 모델이 있으면 표 아래 상태 기준 설명에 `시계열 모델은 판정 실패 비율만 상태 기준으로 봅니다(미판정은 건수가 적은 대상에서 흔함) · 완료 시각은 칸 확정 뒤 기준`을 붙인다. 그 값이 없는 예전 서버 응답이면 지금처럼 `—`
- 모델 교체: 1 버전 선택(실행 가능·운영 중 아님·`applicationEligibility.eligible`만 선택 가능, `자리` 열 = 버전의 틀 이름(카탈로그 틀, 모르면 `틀 미확인`이고 선택 불가), 운영 변화 = 같은 틀의 운영 버전 → 선택(알고리즘이 달라도) 또는 `추가 운영`) → 2 비교 확인(현재 운영·선택 버전이 모두 측정된 가장 최근 비교, 같은 틀의 운영 모델이 없으면 선택 버전이 측정된 비교. 없으면 다음 단계 막힘 — 비교 평가는 아직 같은 `modelKey`끼리만 접수하므로 다른 알고리즘 교체는 근거 비교가 생기기 전까지 2단계에서 막힌다) → 3 승인(체크)·요청. 같은 틀의 운영 버전(활성 집합 항목 `frame`, 키 없으면 `row`)이 있으면 그 버전을 `expectedActiveVersionId`로 `replace`, 없으면 `apply`. 거절 `active_frame_occupied:<frame>`·`active_frame_empty:<frame>`·`frame_mismatch:<methodId>`는 코드 대신 문장(`이 변경 뒤 <틀>이 2개 이상이 되어 저장하지 않았습니다 · 틀마다 1개만 운영할 수 있습니다` / `운영 중인 <틀>이 없어 교체하지 않았습니다` / `모델 버전에 기록된 틀이 방법 목록의 틀과 달라 운영에 넣지 않았습니다`) + ` · 운영 모델 <현재> 유지`, 운영 설정의 빼기·복원 실패도 같다. 복원 미리보기는 들어오는 버전 하나가 같은 틀의 빠지는 운영 모델 하나를 잇고(`현재 X 자리`) 나머지는 `X → 제외`(서버 복원 변경 목록과 같은 짝짓기). `evaluationId`는 추천 수락이면 그 추천의 `targetEvaluationId`, 아니면 `applicationEligibility.evaluationId`. `expectedRevision`은 조회한 현재 활성 집합 리비전. 선택은 화면 초안(떠나면 지움, 새로고침하면 1단계), 승인 체크는 3단계를 떠나면 초기화. 시계열 버전(카탈로그 틀 `trend`, 11/30): 비교 평가가 없으므로(접수 거절 `comparison_frame_unsupported:trend`) 2단계 이름이 `학습 평가 확인`이고, `시계열 모델은 비교할 운영 모델이 없어 비교 평가를 하지 않습니다. 학습 때 검증 기간에서 판정한 결과로 확인합니다.` + 표(모델·생성·학습 기간·살펴볼 시간 길이·대상 수·판정선·판정한 분 수·판정 실패 수 — 같은 자리 운영 모델이 있으면 나란히, 바뀐 칸 강조). 3단계 평가 근거 `학습 평가 <평가 ID 앞 8자리>`, 승인 문구 `학습 평가 결과를 확인했고 운영 적용을 승인합니다`. 요청은 `apply {evaluationId: applicationEligibility.evaluationId, expectedRevision}`(같은 틀에 운영 모델이 있으면 `replace`), `acceptedRecommendation` 없음. 적용 관문 사유(`applicationEligibility.reason` — 검증 평가 판정 0건이면 `no_eligible_evaluation` 등)는 행 단위와 같이 1단계 행 툴팁, 적용 시 거절(422 `window_lateness_mismatch:ml:<key>` 등)은 지금 실패 안내 그대로(코드)
- 진입: 운영 설정 `모델 교체`, 교체 추천 `수락하고 교체`(state `acceptedRecommendation`), 평가 상세 `이 모델로 교체`·모델 버전 상세 `이 버전으로 교체`(state `targetVersionId`)

### 활성 집합 API 구현에서 정한 값(model-version.md에 코드가 없는 곳)

| 경우 | 값 |
|---|---|
| v1·v2 단일 구성 경로와 같은 주소 | `POST /api/configurations/:id/applications` 본문이 `apply`·`restore` + `expectedActiveVersionId` 키면 기존 v1·v2(`ops_system_state`·`run_applications`) 경로, 그 밖은 활성 집합. 단일 구성 경로와 입력 구성 고정(`POST /api/inputs/:sourceId/mode` `configVersionId`)은 schemaVersion 1·2만 받고 그 밖(v3 포함)은 422 `config_schema_not_supported_yet`으로 거절한다(v3는 활성 집합으로만, [model-version.md](model-version.md) 활성 집합 절). 기존 고정을 유지한 `paused`는 검사하지 않고, `GET /api/inputs` 후보 목록은 schemaVersion 1·2만 싣는다. 운영자 CLI `input select --config`도 같은 규칙이다 |
| 응답 | 200 `{revision, previousRevision, models[], changes[], changedAt, appliesFrom:"next_decision"}`(동기 적용, 작업 행 없음) |
| 근거 기록 | 변경 항목 `changes[].gate`(평가 ID·추천 수락·조작 시점 룰 세트 `{revision, contentHash, contentHashVersion}`·정책 리비전·집합 before/after). 응답·이력에는 `evaluationId`·`acceptedRecommendation`만 |
| 멱등키 | 형식 400 `invalid_idempotency_key`, 같은 키 다른 본문 409 `idempotency_payload_conflict`. 재전송 보장은 프로세스 메모리(룰 세트 저장과 같음), 재시작 뒤는 `expectedRevision`이 막음 |
| 형식 오류 | 400 `invalid_application_request`(키 집합 정확 일치, `note` 500자) |
| gate 실패 | 404 `config_not_found`, 422 `config_schema_not_supported_yet`(schemaVersion이 1·2·3이 아님 — v3는 v04 활성 집합 로더에서 허용), 409 `model_artifacts_not_ready`(모델 행 1개 아님·산출물 행 불일치), 409 `method_not_executable:ml:<key>`(카탈로그), 409 `prepared_detector_reproduction_unverified`, 409 `evaluation_gate_not_met`. 산출물 파일 hash는 API가 볼 수 없어 Detector가 시도마다 검증 |
| 바뀌는 것이 없음 | 409 `active_model_set_unchanged`(같은 버전으로 replace, 지금과 같은 집합으로 restore) |
| restore 대상 | 현재 리비전 이상 422 `invalid_target_revision`, 없음 404 `active_model_set_revision_not_found`. gate는 그 집합의 모든 버전(그대로 남는 버전 포함)에 다시 건다 |
| 이력 목록 | 항목에 `snapshot.models`(그 리비전 집합)도 둔다(복원 선택창), 변경 항목에 `displayName`·`previousDisplayName`(구성 행 값). 400 `unknown_active_model_filter`·`invalid_limit`·`invalid_cursor`·`invalid_revision` |
| 운영 상태 | `GET /api/operational-state` 로그인 사용자, 응답 `ruleSet{revision,contentHash,contentHashVersion,savedAt,savedBy}`·`activeModelSet{revision,models[],changedAt,changedBy,restoredFromRevision}`·`detectionPolicy{revision,policy,isDefault}`·`readAt`. 400 `unknown_operational_state_filter` |
| 저장소 실패 | 503 `active_model_set_storage_unavailable`(`/api/active-models`·`/api/operational-state`). `/api/configurations/:id/applications`는 기존 `configuration_storage_unavailable` |
| 룰 세트 `detection_methods_empty` | 활성 모델 수를 활성 집합으로 센다(이전: `ops_system_state` 단일 구성) |

## 작업 목록·작업 상세 — 탐지 설정 › 운영 설정

- 화면: `/detection/operations/jobs?status=all|running|done|failed&kind=all|train|evaluate|evaluation_set|compare|recommend_thresholds|recommend_relations`(작업 목록), `/detection/operations/jobs/:jobId`(작업 상세). 와이어프레임 #93 운영 설정 `작업`·`detect-job`. 긴 목록이라 운영 설정에는 입구(구분선 `운영과 별도로 실행` + `작업` 카드의 `작업 목록` 버튼)만 둔다
- 목록: 화면 종류 6개(학습·평가·평가 세트·비교 평가·AI 규칙 추천·규칙 추천 — 각 화면 이름과 같음), 상태 탭 `전체·진행 중(대기+실행 중)·완료·실패`, 종류 선택. 최신순 20개씩 `더 보기`. 열 `작업·종류·대상·요청·상태·결과`. 대상 = 작업 입력 한 줄(모델·기간, 평가 세트·모델 수, 룰 버전, 스냅샷), 결과 = 성공 시 결과 화면 링크(학습 → 모델 버전, 평가 → 평가한 모델 버전, 평가 세트 → 평가 결과, 비교 평가 → 평가 상세(상태 무관), AI 규칙 추천 → 규칙 추천 이상 징후 탭 `/detection/rules/candidates?tab=anomaly`(AI 규칙 추천이 있는 곳, 표시 이름 `규칙 추천`), 규칙 추천 → 규칙 추천 목록), 실패·재시도 대기 = 오류 코드 그대로. 읽은 행에 대기·실행 중이 있으면 읽은 쪽 수만큼 5초마다 다시 읽는다
- 상태 배지: 대기 / 재시도 대기(대기 + `errorCode`) / 진행 중 / 완료 / 완료 · 일부 실패(비교 평가 `failedCount>0`, 평가 결과와 같음) / 실패. 그 밖의 상태(blocked)는 코드 그대로
- 상세: 제목 `<종류> 작업 <id 8자리>` + 상태 배지, 실패 `실패 · <코드>`, 재시도 대기 `재시도 대기 · <코드> · 시도 n/m`, 실행 중 진행 막대. `작업 단계` = 접수 → 시도마다 `시도 n · 실행 중|성공|실패 · 시작 · 끝 · 코드` → 대기·재시도 대기(다음 실행 시각) → 완료·실패(저장된 시각·시도 기록만, 기록에 없는 단계는 만들지 않음). 종류별 입력 요약(학습: 모델·학습 기간·입력 변수 세트·요청 파라미터(없으면 `코드 기본값`)·제외 구간 / 평가·평가 세트: 버전·세트·스냅샷·용도 / 비교 평가: 평가 세트·비교 모델·기준 운영 모델 / AI 규칙 추천: 룰 버전·데이터·방식 / 규칙 추천: 스냅샷), `결과 보기 · <대상>`, 실패 뒤 `새 학습`·`새 비교 평가`·`규칙 추천`(AI 규칙 추천·규칙 추천 — AI 규칙 추천은 이상 징후 탭) 등 그 화면으로 가는 링크(같은 입력 재요청 버튼은 없음), 학습·평가 성공은 `결과 요약`, 전체 입력은 `작업 입력 원문`. 대기·실행 중이면 5초마다 다시 읽는다
- 진입: 운영 설정 `작업 목록`, 새 학습 진행 표시·모델 버전 상세 `학습 작업`·평가 상세 `작업`의 작업 ID 링크(복귀 주소 state)

### `GET /api/jobs` 목록 필터·`GET /api/jobs/:id` 시도 기록(WebUI 읽기 확장, 마이그레이션 없음)

| 항목 | 값 |
|---|---|
| 범위 | 기존 그대로: 요청자 본인 작업, 관리자는 전체. 토큰 없음 401 |
| 쿼리 | `kind`(쉼표 목록, 사용자 요청 종류만: `preview`·`train`·`evaluate`·`import_csv`·`evaluation_set`·`compare`·`recommend_relations`·`recommend_rule`·`recommend_feature`·`recommend_methods`·`recommend_thresholds`·`explain`·`explain_protocol`), `status`(쉼표 목록 `queued`·`running`·`succeeded`·`failed`·`blocked`), `limit`(1~100, 기본 50), `cursor`. 다른 키 400 `unknown_job_filter`, 형식·목록 밖·빈 값·중복·같은 키 반복 400 `invalid_job_kind`·`invalid_job_status`·`invalid_limit`·`invalid_cursor` |
| `kind` 필터 범위 | v03 작업만(종류마다 정해진 큐 조건을 함께 걸어 v03 큐 인덱스로 읽는다 — 판정 작업이 많아도 해당 큐만). 지금 쓰기 경로는 모두 v03이고, `contract_version` 없는 옛 모양 행은 `kind` 없이 조회할 때만 나온다. `detect`는 받지 않는다 |
| 정렬·커서 | `created_at DESC, id DESC`. 응답 `{items, pagination: {limit, hasMore, nextCursor}}`. 커서는 불투명 값 — 화면은 직전 응답 `nextCursor`를 그대로 보낸다. 서버는 마지막 항목의 `{at, id}`를 base64url로 발급하며 `at`은 DB 설정과 무관한 UTC 고정 형식(`YYYY-MM-DDTHH:MM:SS.ffffffZ`, 마이크로초 6자리)이다. 해독 실패·발급 형식이 아닌 시각·없는 날짜·uuid 아닌 `id`는 400 `invalid_cursor` |
| 목록 항목 | `id, kind, status, inputSpec, attemptCount, maxAttempts, nextRunAt, errorCode, resultConfigVersionId, createdAt, finishedAt, result`. 결과 원문(`resultSummary`)은 싣지 않는다(규칙 후보 결과는 그래프까지 커서). `result` = 결과가 객체일 때 `{configVersionId, evaluationId, evaluationSetId, comparisonId, itemCount, failedCount}`(결과 값 그대로, 없으면 null), 결과 없음 null. 이전 목록 응답의 `resultSummary`는 쓰는 곳이 없어 뺐다 |
| 상세 | 기존 필드 + `resultConfigVersionId` + `attempts[{attemptNo, status, startedAt, heartbeatAt, finishedAt, errorCode}]`(시도 번호 순, 작업자 이름·lease 값 없음). 없음·볼 수 없음 404 `job_not_found`, 형식 400 `invalid_job_id` |
| 구현 | `backend/src/services/jobReadModel.ts`(라우터 `jobRoutes.ts` GET 두 곳), 통합 시험 `backend/tests/job-list.integration.mjs`, 화면 `frontend/src/features/detection/jobs/`·`pages/JobListPage.tsx` |

## 개요 위젯·배치

빈칸 없는 격자·위젯 크기·위젯별 그림(사용자 11/30 B안, 12/01 승인). 화면 코드 `frontend/src/features/operations/`(`data/widgetLayout.ts` 배치 규칙, `components/OverviewTab.tsx` 격자·편집·상태 줄, `components/OverviewWidgets.tsx` 위젯, `components/OverviewVisuals.tsx` 그림 부품).

### 상태 줄(개요 탭 바로 아래 한 줄)

- `● <연결 상태> · 최근 관측 <MM/DD HH:mm:ss>`(룰 버전·모델 이름은 넣지 않는다, 12/01). 판단 = 운영 관측 조회(`GET /api/operations/overview`) 결과 + 관측 신선도(`observedAt + maxAgeMs`)

| 조건 | 문구 | 점 |
|---|---|---|
| 첫 조회 중 | `서버 연결 확인 중` | 회색 |
| 조회 성공 · 신선(받은 뒤 `maxAgeMs` 안, 시계 차이 ±5분 안) | `서버 연결됨` | 초록 + 맥박(`--animate-status-pulse`, 동작 줄이기면 멈춤) |
| 조회 성공 · 오래됨(받은 뒤 `maxAgeMs` 지남, 또는 받을 때 이미 5분 넘게 지난 관측) | `운영 관측 오래됨` | 노랑 |
| 조회 성공 · 서버 시각이 화면보다 5분 넘게 앞섬 | `운영 상태 확인 불가` | 회색 |
| 조회 실패 · 응답 없음(네트워크 오류만) | `서버 연결 끊김`(원문 오류 문구를 보이지 않는다) | 빨강 |
| 조회 실패 · 그 밖(서버 오류 응답 503 등, 응답 형식 오류) | `운영 관측 조회 실패` | 빨강 |

- 실시간 판정 연결(`decision-stream-hub`)은 구독 커서가 필요해 이 줄의 근거로 쓰지 않는다. `운영 관측 새로고침`은 그대로(아이콘이 조회 중 회전)

### 격자·크기·채우기

- 기준 칸 1x1 = 6열 중 1열 × 한 줄(카드 한 장 높이 248px, 간격 16px). 크기는 `1x1`·`2x1`·`한 줄`(가로 전체) 세 가지, 높이는 늘 한 줄
- 위치는 **읽는 순서 + 크기**로만 정한다: 순서대로 왼쪽→오른쪽으로 채우고 줄 끝에 안 들어가면 다음 줄 처음으로(글자 줄 바꿈, react-grid-layout `wrapCompactor`). 위젯이 열 중간에 떠 있지 않고, 지우거나 옮기면 뒤 위젯이 앞으로 당겨 채운다. 줄 끝에 크기가 안 맞아 남는 칸만 빈칸이다
- 위젯 영역 1000px 이상 6열, 600~1000px 4열(같은 순서·크기로 다시 채움, `한 줄`은 그 폭 전체), 600px 미만·격자 측정 전은 읽는 순서 한 줄 배치(끌기 없음). 격자 자식·배열 순서 = 읽는 순서 = Tab·낭독 순서
- 위젯과 지원 크기: 판정 추이 `1x1 · 2x1 · 한 줄` / 단계 흐름·룰·모델 작동 상태·큐 적체·수집 요약·저장공간 `1x1 · 2x1` / 최근 판정 `2x1` / 이상 신호·정상 여부 미확인 `1x1`(판정 추이 응답의 비율 타일, 이름은 판정 추이 표의 열 이름). 위젯 추가 목록에서 넣을 때 크기: 큐 적체·이상 신호·정상 여부 미확인 `1x1`, 나머지 `2x1`
- 기본 배치(6열·4열 모두 빈칸 없음): [판정 추이 한 줄] / [이상 신호 1 · 큐 적체 1 · 단계 흐름 2 · 최근 판정 2] / [수집 요약 2 · 저장공간 2 · 룰·모델 작동 상태 2]. `정상 여부 미확인`은 목록에 남겨 빈칸 채우기에 쓴다. 기본 배치만 바꾸고 저장된 개인 배치는 그대로 읽는다(아래 저장)

### 편집

- `위젯 편집` → 편집 줄(`위젯 추가`·`기본 배치로 초기화`·`편집 취소`·`배치 저장`). 카드 머리 줄 한 줄(모든 크기 같음): 아이콘·제목(좁으면 말줄임) | 크기 메뉴(지원 크기가 둘 이상일 때, 지금 크기 단추 → `1x1`·`2x1`·`한 줄` 목록) · `‹` 앞으로 · `›` 뒤로. 제거 배지는 왼쪽 위 모서리. 자유 크기 조절 손잡이 없음
- 끌어서 순서 바꾸기(나머지가 실시간으로 당겨 채움), 키보드 대안 앞으로/뒤로·제거(초점 이동 규칙은 이전과 같음). 편집 중 흔들림 각도는 칸 수에 반비례(1x1 0.25° · 2x1 0.12° · 한 줄 0.04°, 카드 끝이 크기와 상관없이 같은 만큼), 끌 때 들림, 동작 줄이기면 멈춤
- 편집 중 빈칸은 점선 칸 + `+`(접근성 이름 `위젯 추가 · <들어갈 수 있는 크기들>`, 예: 3칸 빈칸 `위젯 추가 · 2x1 · 1x1`)로 보인다. 누르면 그 칸에 들어가는 크기를 가진 위젯만 추가 목록에 나오고, 넣으면 그 칸 자리(그 칸 앞 위젯 수 = 순서 위치)에 들어가는 가장 큰 크기로 들어간다. 목록 항목 옆 배지 = 넣을 크기. 목록에서 끌어 격자에 놓으면 놓은 칸 앞 위젯 수 자리
- 격자 전환은 편집 중과 편집을 끝낸 뒤 250ms만(ui.md "움직임"). 편집 중 배치는 화면 초안(`draftStore`, `/operations`) → 탭 이동 유지, 이탈 확인

### 저장(계정별 서버, `PUT /api/me/settings` `widgetLayout`, notifications.md — 서버는 형식만 검사)

- 형식 v3 `{version: 3, items: [{i, x, y, w, h}]}`: 기준 6열로 채운 위치, `w` = 1 · 2 · 6(한 줄), `h` = 1. 4열 화면에서 옮겨도 순서만 읽어 6열 위치로 저장한다. 서버 검사 범위(version 1~99, `i` 영문 소문자 시작, w·h 1~99) 안이라 API·DB 변경 없음
- 읽기 호환: v1(순서 배열) = 그 순서로 위젯별 추가 크기 / v2(6열 · 72px 줄, 2x3 등) = 위치 순서(y, x) 그대로, 가로 칸 수를 지원 크기로 맞춤(6 이상 = `한 줄`을 지원하면 한 줄, 아니면 넘지 않는 가장 큰 크기, 없으면 가장 작은 크기), 높이 한 줄로 다시 채움 / v3 = 검증 후 다시 채움 / 그 밖 = 기본 배치. 모르는 위젯·잘못된 수치·중복은 버린다. 다시 저장하면 v3. 옛 화면이 v3를 읽으면 기본 배치로 보인다(함께 배포)
- 배치를 불러오기 전에는 위젯을 그리지 않고, 불러오지 못하면 기본 배치 + 안내, 편집·저장은 막는다. 저장 실패는 편집 중 배치를 그대로 두고 다시 저장. 옛 브라우저 키(`esb_operations_widgets_<accountId>`)는 서버에 배치가 없을 때 한 번 옮긴다

### 위젯별 내용·상호작용

그림이 주인공, 현재 값은 작은 한 줄. 색으로 뜻을 전하는 그림은 범례를 단다(기존 문구). 막대·고리·점·칸은 Tab으로 닿고 초점·마우스 올림에서 값 툴팁(기존 Tooltip 부품). 위젯 머리 아이콘은 위젯 색(바탕 없음). 그라데이션·보라 없음.

| 위젯 | 크기별 그림 | 올리면 | 누르면 |
|---|---|---|---|
| 판정 추이 | 1x1·2x1: 3일 막대(파랑, 과거 옅게·오늘 진하게), 2x1은 그날 비율 한 줄 / 한 줄: 기본 30일 막대 + 아래 이상 신호 비율 선(노랑, 보이는 구간 최저~최고 눈금, 범위 글자), 범례 | 그날 `판정`·`이상 신호`·`정상 여부 미확인` | 없음(날짜 조건으로 이상 분석 목록을 여는 주소가 없다) |
| 판정 추이 한 줄 기간 | 휠로 7일까지 줄이기·불러온 범위 안에서 넓히기(ui.md "그래프 조작"). 불러온 범위보다 더 넓히기(1.5배씩 더 불러와 `days` 45 → 68 → 90, 90일 상한)는 그래프를 누르거나 Tab으로 초점을 준 뒤의 휠·`−` 키로만(페이지를 내리려던 휠이 조회를 일으키지 않게). 넓히기 조회가 실패하면 마지막으로 받은 기간 그래프를 그대로 두고(오류 화면으로 바꾸지 않고 다시 그리지도 않음) 실패를 한 줄로 알린다. 실패 뒤 휠은 다시 요청하지 않고(페이지 스크롤) `−` 키나 그래프를 다시 누른 뒤의 휠로만 다시 시도한다 — 그 줄은 다음 넓히기 시도·더 긴 기간 성공·기본 구간으로 돌아가기(두 번 누르기·`0`)에서 지운다. 2x1·1x1에서 한 줄로 바꾸면 30일이 도착한 뒤 기본 30일 구간. 두 번 누르거나 `0` = 기본 30일 | | |
| 이상 신호 / 정상 여부 미확인(1x1) | 3일 비율 막대(파랑) + 마지막 날 값 | 날짜 툴팁 | 이상 분석 목록 `category=anomaly` / `category=undetermined` |
| 단계 흐름 | 값 한 줄 `원천 발생 → 판정` + 다섯 단계 점 잇기(정지된 선). 점 = 기록 있음(파랑)·없음(빈 점), 범례 `기록 있음`·`기록 없음`. 시각은 시:분:초(날짜는 툴팁) | 단계 · 날짜까지 붙은 시각 | `수집` → 수집 탭, `저장` → 이상 분석 |
| 최근 판정 | 최근 20건(`/api/pipeline/decisions?limit=20`) 카드 안 스크롤(ScrollArea, 끝에서 휠은 페이지로), 결과 색 점, 범례 `이상 확인`·`선택 경로 정상`·`정상 여부 미확인` — 범례를 누르면 그 결과만 걸러 보기(0건이면 이상 분석 목록과 같은 `검색 또는 분류 조건에 맞는 판정이 없습니다.`) | | 줄 = 판정 상세 `/analysis/d/:id` |
| 룰·모델 작동 상태(이름 12/01 변경) | `켜진 규칙 N개`·`처리 시간 p95`(켜진 규칙 p95 최댓값) + 상태별 비율 막대 + 규칙·모델마다 한 칸(색 = 상태: 정상 초록·주의 노랑·점검 필요 빨강·첫 실행 대기 회색·상태 모름 점선 빈 칸). 범례 = 상태 이름 + 칸 수(`적용됨 · 첫 실행 대기`·`상태 —`는 있을 때만), 누르면 그 상태만 걸러 보기(걸러 보던 상태의 칸이 없어지면 풀림) | 이름(규칙은 룰 세트 이름, 없으면 방법 이름표)·상태(사유)·실행·미판정(시계열은 판정 실패)·처리 시간 p95 | 관리자만 탐지 설정 › 운영 설정 |
| 큐 적체 | 값 한 줄 `판정 큐 대기` + 두 대기 시간(`가장 오래된 대기`·`큐 → Detector p95`)을 같은 눈금 가로 막대(노랑)로 견줌 | 값 | 수집 탭 |
| 수집 요약 | 입력 모드 배지 · `PROCESS 누적`(작게) · 수집 탭 + 시간별 트랜잭션 양(hourly 24시간) 면적 그래프(초록). 휠 확대·축소, 끌어서 구간 선택 → `<첫 칸 시작> ~ <끝 칸의 끝 시각> · N건`(더한 칸과 표기 범위가 같다. 끝 시각이 첫 칸과 다른 날이면 끝에도 월/일. Esc·한 번 누르기·확대·이동으로 해제, 편집 중에는 선택 안 함) | 그 시간 · 건수 | 수집 탭 링크 |
| 저장공간 | 2x1: 고리 셋(데이터 마운트 초록 · CPU 파랑 · 메모리 노랑) + PostgreSQL 줄 / 1x1: 데이터 마운트 고리 하나 | 데이터 마운트 `사용 · 여유 · 전체 · 측정`, CPU·메모리 = 백분율 · 최근 관측 | 없음 |

- 룰·모델 작동 상태가 읽는 값: `GET /api/operations/method-status?period=1h`(user·admin, 운영 설정과 같은 집계·상태 기준 — 규칙·행 단위 모델 = `methodBadge`, 서버 항목이 `frame: "trend"`인 시계열 모델 = `trendMethodBadge`(판정 실패 비율만, 위 method-status 절의 시계열 집계). 시계열 자리 모델인데 서버 항목에 `frame`이 없거나 항목이 없으면 `상태 —`(운영 설정 화면과 같은 처리), 범례에서 `적용됨 · 첫 실행 대기`와 따로 센다) + `GET /api/rule-set`(로그인 사용자 읽기, 하드룰 `displayName`·소프트룰 `name`; 실패하면 방법 이름표 또는 방법 ID) + 개요의 운영 모델(`operationalState.models` 또는 `activeConfiguration.models`, 틀·`methodName`). 조회 이름은 운영 설정 화면과 나눈다(`operations-method-status`·`operations-rule-set`, 새로고침 대상)
- 수집 요약이 읽는 값: 수집 현황 응답의 `input.mode`·P 계층 `storedCount`·`hourly.items`(수집 탭 막대와 같은 값)
- 배치된 위젯만 조회한다. 미제공 집계의 고정값·성공률·미리보기 가짜 운영 상태 금지

## GET /api/anomaly/events/:eventId/detail

- #105: 백엔드 미구현인 이 상세·아래 피드백 API를 부르던 옛 이상 분석 실시간 이벤트 화면을 폐지했다(프론트 호출 없음). 이상 분석은 저장 판정 기준 `analysis-ui.md`로 대체. 아래 두 절은 향후 조사·조치 기록 Issue의 참고 기록

- 허용: user/admin; 별도 읽기 모델, 기존 SSE v1 필수 필드 변경 없음
- 필수: 요청과 일치하는 `eventId`; 다른 이벤트 응답의 상세 표시 금지
- 선택: 한국어 `summary`, 당시 `configurationVersion`, 실제 구성 ID `configurationId`, 실제 평가 ID `evaluationId`
- 선택: `decisionState` complete/partial/unavailable, 업무 `workflowStatus` Open/Resolved
- Rule/ML: 선택 객체 `rule`, `ml`; `execution` completed/partial/unavailable/not-run, 선택 `version`, `reason`
- 근거: `measurements`의 `name`, 선택 `value`, `threshold`, `unit`; 측정값·기준은 유한 숫자 또는 문자열
- 원인 가설: 별도 `hypotheses` 문자열 배열; 사실·정답·확정 원인으로 표시 금지
- 미제공/잘못된 선택 메타데이터: 확인 불가; 없는 Rule/ML 실행·임계값·구성·workflow 추정 금지
- 원본 BODY·거래 스냅샷·민감 필드 반환 제외; 프론트 모델은 명시한 필드만 복사
- 오류: 404/503 근거 미연결, 기타 조회 실패; 수신 SSE 기본 이벤트는 유지, 이전 상세 존재 시 이전값 문구 표시
- 조회: 계정+eventId 전용 key·AbortSignal·세션 지연 응답 제외; 자동 404 폴링 없음
- 관리자 링크: `configurationId` 유무에 따라 `당시 구성 보기` / `운영 구성 목록` 문구로 `/detection/operations`(운영 설정) 이동. 당시 구성 상세 표시는 운영 설정 하위 Issue에서 추가(#100에서 옛 운영 버전 화면 폐지)
- 관리자 링크: 실제 `evaluationId` → `/detection/evaluations/<id>`(평가 상세); 미제공 ID 임의 생성 금지

## 업무 분류와 SSE 선택 메타데이터

- SSE v1 추가 선택 필드: `workflowStatus` Open/Resolved; 원천 `status`와 별도
- 기존 필수 검증·metadata 없는 유효 v1 이벤트 호환 유지
- 잘못된 workflowStatus는 기본 이벤트 수신 유지·workflow 해석 제외
- 목록: 제공된 workflowStatus만 분류; 미제공 시 보류/완료 0건 배지 금지·확인 불가
- 일부 제공: 분류함 제목의 상태 제공 건수 기준·나머지 이벤트 업무 상태 미확인
- 상세 GET workflow는 해당 이벤트에만 표시; 전체 목록 상태로 임의 전파 없음

## POST /api/anomaly/events/:eventId/feedback

- 허용: admin; 기존 서버 인증·관리자 검사 필수, user 쓰기 403
- 가용성: 상세 `capabilities.saveFeedback === true`인 관리자만 제출; 미제공·false·조회 실패 시 저장 비활성
- 요청: `kind` action/suspected-false-positive/insufficient-evidence, `reason` trim 후 1~2000자
- 성공: `eventId` 요청 일치, 실제 저장 `feedbackId`, 실제 `savedAt` 시각 필수
- 실패/미연결: 초안 유지·서버 저장 완료 표시 금지; 비일치/불완전 성공 응답도 미확인 처리
- 저장 의미: 조사·조치 기록; 업무 상태 전환·확정 라벨·학습 입력 승인과 별도
- 초안: `/analysis` 세션 draft의 이벤트별 사유/유형, 일반 사용자 편집 UI 없음
- 보호: 기존 페이지 이탈/새로고침 초안 보호·계정 변경 초기화; 요청 unmount/계정 변경 abort·지연 완료 제외
- 구현 경계: 신규 상세/피드백 API 서버 미연결; 로컬 초안의 서버 저장 성공 가장 없음
