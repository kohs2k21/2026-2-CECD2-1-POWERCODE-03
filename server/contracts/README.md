# Runtime contracts

Reserved for versioned request, response, event, and worker contracts shared by deployable server components. Keep definitions dependency-light and independent of `research/` experiments.

- `auth.md` defines login (including the failed-attempt limit), Bearer `/me`, and disabled registration responses.
- `anomaly.md` defines authenticated risk evaluation, admin ingest, and SSE events.
- `queues.md`는 PostgreSQL 변수·탐지·학습 큐의 전달 계약을 정의한다.
- `rules.md`는 버전별 Rule 초안 CRUD와 파생변수 참조 규칙을 정의한다.
- `model_adapters.md`는 추후 제공할 변수 생성·Rule 추천·IF 모델의 연결 함수를 정의한다.
- `collector-metrics.md`는 Collector 운영 계측 — 관측 원천 발생 시각 열 채우기(`clock_status`·`parsed_times` 값 목록)·원천 시간대 지정 CLI(`clock-basis`)·입력 구간(`ingest_phase`)·원천 → 저장 지연(`sourceToStored`·`clockCheck`)·시스템 자원 표본기(`ops_resource_measurements`, migration 030)와 WebUI가 `/api/operations/*`에 넣을 집계 SQL을 정의한다.
- `operations-ui.md`는 운영 현황(`/operations`) 읽기 API(`/api/operations/*`)·위젯 배치와 이상 근거 상세·피드백 UI 경계를 정의한다.
- `analysis-ui.md`는 이상 분석(`/analysis`, `/analysis/d/:decisionId`) 판정 목록·상세·중간 판정 기록·Process Flow 읽기 API와 처리 상태·읽음·조사·조치 기록(확인 결과 포함) 쓰기 API(`/api/analysis/*`, 014 표·029 열), 판정 결과별·위험도별·분류함 분류 매핑(저장 등급·위험도만), 실시간 반영(중간 판정 이벤트 포함)·설명 요청 화면 규칙을 정의한다(#105).
- `process-graph.md`는 실행 그래프 응답 형식 `{graph, nodes, edges}`(층 A 거래 내부 구현 `GET /api/analysis/decisions/:id/graph`, 층 B·C 어휘 예약)·고정 어휘·id 규칙·검증 상태를 정의한다(실험 기능). `process-graph-id-vectors.json`은 id·없음 판정 공용 시험 벡터다.
- `relation-rules.md`는 거래 내부 관계 규칙·`hard:transaction-failed`·거래 행 도착 재판정·룰 세트 hash v3의 Detector 판정 설계, `protocol-rules.md`는 인터페이스별 허용 경로(프로토콜 규칙) 판정·알림 근거와 룰 세트 v3 판정 구현 계획을 정의한다(실험 기능, Detector 판정·재판정 구현 — 재판정 커서는 DB 024 [제안]). `protocol-path-vectors.json`은 프로토콜 경로 만들기(Detector·Trainer 공용) 시험 벡터다.
- `email-alerts.md`는 메일 알림(관리자 설정 API `/api/email-alerts/*`, 감지 = 알림 패널과 같은 사건 흐름·위험도 판단 + 사건 묶음 경계 대기, 중복 방지·시간당 제한·재시도·확인 불가, SMTP 값 검사·연결 대상 보호, 비밀번호 쓰기 전용·AES-256-GCM·키 출처, 메일 문구, migration 033, 설정 › 연동 관리 메일 알림 카드)을 정의한다(사용자 11/21).
- `push-alerts.md`는 웹 푸시 알림(계정별 기기 구독 API `/api/push/*`, 허용된 푸시 서비스 주소만, 서명 키(VAPID) 출처, 감지 = 메일 알림과 같은 사건 흐름 판단 + 계정별 위험도 하한, 계정별 시간당 제한·재시도·만료, 알림 문구, 서비스 워커, migration 037, 설정 › 알림 설정 푸시 알림 카드)을 정의한다(사용자 12/01).
- `incidents-ui.md`는 사건 보기(층 C) 읽기 API `GET /api/analysis/incidents`·`/:id`·`/:id/members`의 읽기 순서(병합 → 이어짐)·거래 기준 건수·해제 계산·오류 code와 화면 용어를 정의한다(실험 기능).
- `rule-candidates-ui.md`는 규칙 추천(층 B 관계 규칙·처리 시간 후보 검토) 읽기 API `GET /api/rule-set/candidates`·`/:candidateId`, 후보 작업 요청 `POST /api/rule-set/candidates/jobs`, 승인(룰 세트 hash v3 저장, 승인됨 판단)과 화면 용어를 정의한다(실험 기능).
- `protocol-settings-ui.md`는 룰 설정 › 프로토콜 설정(정상 프로토콜 = 인터페이스별 허용 경로) 화면·관측 경로 초안 읽기 API `GET /api/rule-set/protocol-drafts`·룰 세트 v3 저장 본문 상한·경고 문장·알림 [정상 프로토콜에 추가]·[이상 유지] 처리 기록을 정의한다(실험 기능, 판정 의미는 Detector `protocol-rules.md`).
- `response-codes-ui.md`는 룰 설정 › 응답 코드(목록 → 코드 상세) 화면, 응답 코드 사전(migration 025)·읽기·메시지 편집 API `/api/response-codes`, 코드별 위험도 = 룰 세트 `hard:transaction-failed` `byCode` 저장(새 저장소 없음)·위험도 바뀐 버전, 사전 가져오기 도구, 이상 분석 항목 응답 코드 메시지를 정의한다(사전 값은 DB에만, 저장소에 없음).
- `rules-ui.md`는 룰 설정(`/detection/rules`) 화면 구성·저장·되돌리기·수식 추천 화면 규칙과 룰 세트 API 구현에서 정한 값, 화면 표시 용어(버전과 숫자)를 정의한다(#109).
- `evaluations-ui.md`는 평가 결과(`/detection/evaluations`) 화면과 평가 세트·비교 평가 접수·조회 API(`/api/evaluation-sets`, `/api/comparisons`, `POST /api/jobs kind=compare`)에서 WebUI가 정한 값을 정의한다(정본은 `config-comparison-evaluation.md` v1 구현 범위).
- `models-ui.md`는 머신러닝 모델(`/detection/models`) 버전 목록·상세·새 학습 화면 규칙, 지금 서버가 지원하지 않는 항목, 모델 버전 조회·거래량 집계 API 구현에서 정한 값을 정의한다.
- `pipeline.md`는 저장, 기간 학습, 승인, 실시간 탐지의 현재 구현 경계를 정리한다.
- `protocol-explanation-job.md`는 프로토콜 경로 설명 LLM 작업(`explain_protocol`: 관측 경로·프로토콜 알림 대상, 사실 `protocol-explain-facts-v1`·별칭·프롬프트 v4·점검, 결과 `protocol-explanation-v1`, 실패 코드, `llm_explanation` 큐, migration 027, API 쪽 변경점)을 정의한다(migration 027·역할 GRANT·관리자 권한·접수 검증은 확정 11/14 사용자, 요청·결과 형식은 승인 대상, 화면 문구는 후보). `protocol-explanation-job.example.json`은 API·워커 시험 공용 접수 예시다.
- `detection-decision.md`는 Detector 판정 구조(하드룰·소프트룰·ML 분류와 식별자, `detectionPolicy` v2 조합 규칙, 이상/이상 징후 등급, 위험도, 룰 세트 리비전 기록, evidence v4, 중간 판정 기록)를 정의한다 (#92 초안, Detector 소유 — 사용자 결정 U1~U12 11/03 반영).
- `trend-decision.md`는 이상 ML 시계열 틀의 판정(키 (원본, adapter_type, process_id) × 1분 tick, 원천 시각 칸·120초 닫힘·지연 도착, `succeeded`|`not_ready`|`failed`와 사유 목록, evidence `trend-evidence-v1` 키, 이상 구간 묶음(틈 10분), PROCESS 판정과의 읽기 연결, 등급 이상 징후·위험도 없음, 알림 `trend`)과 저장 표(migration 035 `run_trend_decisions`·`run_trend_episodes`·시계열 알림 읽음)를 정의한다(Detector 소유, 판정 작업은 후속 구현). 순수 함수는 공용 모듈 `worker/trend_aggregation.py`, 시험 벡터는 `trend-aggregation-vectors.json`(둘 다 Trainer 변경에서 추가).
- `rule-set.md`는 룰 세트(하드룰 켜기/끄기 + 소프트룰 등록 필드·조건·임계값·위험도)의 현재 상태·저장 즉시 적용·리비전(정수 + 내용 hash)·스냅샷 이력·되돌리기(모든 이력 항목, 삭제된 규칙 재생성 허용)·동시 편집 409를 정의한다 (#94 초안, 룰은 버전 관리 없음; #116 정정 — 하드룰 내장 목록 4개 중 `hard:process-status`만 위험도 편집, 하드룰 `severity`를 포함하는 `contentHashVersion` 2, 스냅샷에 없는 내장 규칙은 꺼짐).
- `model-version.md`는 `ml:*` 1개를 담는 불변 모델 버전(configuration_spec v3 재정의, 모델 1개 = 버전 계열)·목록, 활성 모델 집합(0..N, 활성화·운영에서 빼기·교체·복원·리비전 이력), 운영 설정 `detectionPolicy` 전역 값(리비전, r0 = 내장 기본), 판정 시 일관 읽기 3요소를 정의한다 (#94 초안, #74 `detection-config-v1` 대체; 단위는 사용자 11/02 확정 — 모델 1개 = 버전 계열·같은 modelKey 1개).
- `detection-config-version.md`는 #74 묶음 구성 계약이 위 두 계약으로 분리되었음을 안내하는 호환 문서다 (#94).
- `method-catalog.md`·`method-catalog.schema.json`은 대분류 hard/soft/ml 식별자 체계, ML 방법 카탈로그(`ml:*`), 소프트룰 등록 필드 목록(`softRuleFields[]`, 단위·타입·원천 식·원천 열 누락 정책 `sourceMissingPolicy` — END_TIME 누락은 이상 아님·표시 자릿수 모드)을 정의한다 (#94 v2 초안, 통계 SR 삭제).
- `config-comparison-evaluation.md`는 불변 평가 세트와 세트 위 다중 모델 버전 비교 작업·결과·교체 추천(같은 `modelKey`끼리, `replacementRecommendations[]`)·자동 비교 평가·적용 gate 관계를 정의한다 (#94 초안, 모델 단위로 축소, 룰 세트·정책 리비전 고정).
- `llm-recommendation-job.md`는 소프트룰 임계값 추천 — LLM 일괄 작업(`recommend_thresholds`, 저장된 리비전의 켜진 소프트룰 대상, 10차부터 Trainer 처리 시간 후보와 적용 범위(scope)별 p95 — 워커 구현, API·화면은 후속 PR)과 LLM 없는 수식 추천 API(기준 기간: 운영 모델 학습 시작~현재 / 최근 1·3개월 / 직접 지정) — 의 입력 범위·결과 JSON·실패 구분과 생성 서비스 가용성(`GET /api/llm/status`, 꺼지면 LLM 작업 접수 503)을 정의한다 (#94 초안, `recommend_rule` 폐지·`recommend_methods` 보류). `llm-recommendation-job.example.json`은 API 시험과 워커 시험이 함께 읽는 접수 예시, `threshold-values.example.json`은 워커 `threshold` 출력과 룰 세트 저장 검증을 잇는 값 예시다 (#121). 12차부터 설명 작업 새 형식(AI 근거 요약 다듬기, `explain` `summary-sentences-v1`·생성 종류 `polish_explanation`)의 입력·확인 규칙·결과·실패 표도 담고, `evidence-polish-check-vectors.json`은 그 확인 규칙의 공용 시험 벡터(통과·실패·기대 대체)다.
- 종합 판정(`detectionPolicy` v2 `k:{hard,soft,ml}`의 의미·조합 규칙·이상/이상 징후·evidence v4·하드룰 내장 목록·소프트룰 실행 의미론)은 Detector 소유 `detection-decision.md`(#92)가 정의한다. 정책 값의 저장 위치·리비전은 `model-version.md` 운영 설정 절.
