# Detector 판정 구조 계약 (초안, Issue #92)

- 계약 버전: `detection-decision-v1`. 정의 대상: 방법 분류(하드룰(화면: 이상 규칙)·소프트룰(화면: 이상 징후 규칙)·ML(화면: 머신러닝 모델))와 식별자, `detectionPolicy` v2, 조합 규칙, 판정 등급(이상·이상 징후), 위험도, 룰 세트 리비전 기록, evidence `schemaVersion` 4, 중간 판정 기록
- 소유: Detector. 공통 계약이므로 바꿀 때는 사용자 결정과 Trainer·API·WebUI 조율이 필요하다
- 근거 코드: origin/dev `768d92f`(#94 병합 `935e5eb` 포함). 코드 행 번호(file:line)는 이 커밋 기준이며, 인용한 코드 파일은 `7f24e03`(이전 기준)과 `768d92f` 사이에 바뀌지 않아 행 번호가 같다. 현행 계약은 행 번호 대신 dev 기준 문서·절·필드 이름으로 가리킨다. #94 병합으로 사라진 #74 초안 문장은 "#94 병합 전 판본(`7f24e03`)"과 절 이름으로 표기한다
- 상태: 초안. 사용자 결정 질문 U1~U12는 **11/03 사용자가 모두 추천안으로 확정**했다(17.1 결정 결과). 확정 결정은 1절 요약 표에 날짜·출처와 함께 적었다. D1~D25는 Detector가 정하는 기술 항목(사용자 결정 아님, 17.2)이며 이견이 없으면 구현 기준이다
- 표기
  - **[확정 MM/DD]**: 사용자 결정. 출처는 요약 표에 적는다
  - **[확정 11/03 Un]**: 11/03 사용자 답변("추천대로")으로 확정된 17.1 결정 Un
  - **[코드]**: 현재 코드 사실(file:line)
  - **[제안 Dn]**: Detector가 정하는 기술 항목(Detector 결정, 사용자 결정 아님). 17.2에 정보로 제공하며 이견이 없으면 이대로 진행
  - **[#94]**: Trainer Issue #94(룰·모델 분리 계약)가 정하는 항목. 이 문서는 참조만 한다
  - **[확정 11/28 C31]**: 사용자 11/28 결정(이상 ML 두 틀)으로 바뀐 규칙. 고정·행 경로·결과 코드는 Detector에, 활성 집합·룰 세트 저장 검사(틀당 1개·`frame_mismatch`·행 틀 모델 수)는 API에 구현됐다(#257, 이전 표기 '— 구현 전'은 11/30에 뗌). 시계열 판정은 [trend-decision.md](trend-decision.md)(판정 작업은 구현 전)
  - **[#112 정정 11/04]**: #112 구현 확인 정정 11/04 사용자 승인. 구현 중 확인한 어긋남을 고친 항목이며 새 결정 번호(C·U)는 아니다. 기술 항목의 정정은 해당 Dn 행에 '#112 구현 확인 반영 11/04'로 적는다(Detector 결정)
- 범위 밖
  - 룰 세트 저장 형식(리비전 번호·내용 해시·리비전별 스냅샷), 소프트룰 등록 필드 목록·수정 제약, 모델 버전·교체·비교 [#94]
  - 방법 카탈로그 항목·스키마 [#94]
  - 알림 묶음, 사용자별 알림 필터 저장·평가(WebUI·API)
  - ML 위험도 정책 연구(보류)

## 1. 확정 결정 요약

| # | 결정 | 날짜·출처 |
|---|---|---|
| C1 | 탐지 대분류는 **룰(하드룰·소프트룰)과 ML 모델**로 분리(하드룰·소프트룰·ML 세 갈래) | 11/02 사용자 탐지 구조 개편 지시 |
| C2 | 통계 SR(R00~R23)·PROCESS SR 프로토타입은 새 구성·화면·카탈로그에서 제외(연구 기록 보존) | 11/02 사용자 답변 Q5 |
| C3 | (1.1 A1 참조 — 식별자 형식은 11/02 세션 합의였고 11/03 U1로 사용자 확정) | — |
| C4 | 하드룰 = 내장 목록 + 켜기·끄기만. 조건·위험도는 읽기 전용. 끄기는 허용하되 경고 + 확인 체크 필수(R1) | 11/02 사용자 답변 Q3, 0단계 R1 |
| C5 | 소프트룰 = 등록 필드 선택 + 조건(≥ > ≤ <) + 임계값·단위 + 위험도(참고·주의·위험 중 사용자 선택, R4). 대상 필드는 변경 불가(R2) | 11/02 사용자 답변 Q4, 0단계 R2·R4 |
| C6 | 룰 설정은 버전 관리 없이 [저장] 즉시 운영 적용. 조건: **판정마다 그 시점 룰 세트 리비전 기록, 진행 중 판정은 시작 시점 룰 고정, DB에 룰 변경 이력 저장**. (리비전마다 룰 전체 상태 스냅샷을 저장하는 것은 확정이 아니라 WebUI 설계안의 전제 — 아래 출처) | 확정분: 11/02 사용자 답변(룰 설정 버전 없음), 0단계 "저장 = 즉시 운영 적용"과 Detector 필수 조건(리비전 기록·시작 시점 고정·DB 룰 변경 이력) 승인 / 전제(확정 아님): "리비전별 룰 상태 스냅샷"은 R3 '이 상태로 되돌리기'를 위한 WebUI 설계안의 전제 |
| C7 | 판정 표현: 하드룰 = **이상**, 소프트룰·ML = **이상 징후**. 이상 분석에서 구분 표시 | 11/02 사용자 정의 표·답변 |
| C8 | 조합 규칙 4.0: 대분류마다 n개 중 k개 이상 이상이면 이상(기본 k=1), 대분류끼리는 OR, 정상은 활성 방법이 모두 성공했을 때만, 방법 0개·k>n 구성 거부, 완료/부분/판정불가는 방법 단위로 계산. 기존 구성 결과 불변, 행동 변경 1·2 포함 | 10/21 사용자 Q1 A(종합 판정 조합 규칙) |
| C9 | 조합 정책은 같은 키 `detectionPolicy`의 v2 객체, 새 구성은 mode 입력 없이 활성 방법 목록 기준(mode는 파생 표시값) | 10/21 사용자 Q5 A·키 이름 확정 |
| C10 | v1·v2 형식 키를 한 객체에 섞으면 400 `invalid_detection_policy` | #74 계약 초안의 [확정 10/21] N16 기록(#94 병합 전 판본 `detection-config-version.md` "(A) 학습" 절, dev에서는 `model-version.md` "(A) 학습" 절 `[유지 #74 N16]`). 10/21 결정 기록에는 결정 D6 참조만 있음 |
| C11 | 점진 판정 = S2(최종본은 판정 행 1건, 중간 기록은 별도 append) + F1(첫 이상부터 기록) + L1(모든 방법 종료 또는 기한 도달 시 최종, 기한 뒤 결과 버림) + 재시도 대체 시점 (ii) + 실패 3경로 "최종 없음". 용어 '중간 판정 기록'(`interim`) | 10/21 사용자 Q3-2, 용어 10/21 확정 |
| C12 | 계측(#66)·종합 판정·방법별 결과·중간 판정 기록 형식은 **evidence 한 버전(v4)·한 계약** | 10/21 사용자 Q8 A |
| C13 | LLM 설명은 요청 시·최종 판정만. 알림은 첫 이상에서 보내고 근거가 늘면 갱신, 대체·최종 실패 때만 드물게 철회. '정상 여부 미확인'은 별도 표시 | 10/21 사용자 Q6 A |
| C14 | 위험도 = 대응 우선순위(알림 피로 방지), 3단계 위험·주의·참고. 같은 시도 안에서 같거나 올라가기만, 근거는 계속 추가. 위험도 = 근거 방법 단계 중 최고값(합산·대분류 겹침 승급 없음) | 10/22 사용자 Q-R1·Q-R2·Q-R3 |
| C15 | 단계가 정의된 방법은 그 단계를 바로 적용, 단계 미정의 방법(ML) 단독 이상은 '위험도 미정'. Rule severity critical·warning·info → 위험·주의·참고 그대로. 단계표는 시스템 내장 목록(버전), 판정마다 버전 기록, 시도 시작 시 고정 | 10/22 사용자 Q-R4·Q-R4-1·Q-R4-2·Q-R5 |
| C16 | ML 점수는 방법별 원점수·판정선·'판정선 대비'만 표시, 모델 간 비교·위험도 반영 없음(추후 변경 가능) | 10/22 사용자 Q-S1 A |
| C17 | 위험도 축은 유지하고 기준은 Detector가 재정의하며 **세부는 바뀔 수 있음**. 하드룰 이상 = 기본 '위험', 소프트룰 = 규칙에 정한 단계, ML = 위험도 미정 | 축 유지·Detector 재정의·"세부는 바뀔 수 있음": 11/02 사용자 답변 Q6 / 하드룰 기본 '위험': 11/02 0단계 화면 구성 승인("제안대로") / 소프트룰 단계: 11/02 R4 / ML 위험도 미정: 10/22 Q-R4-1 |
| C18 | 화면 표시 이름: 하드룰 = **이상 규칙**, 소프트룰 = **이상 징후 규칙**, ML = **머신러닝 모델**. 판정 결과 표시는 '이상 / 이상 징후' 그대로. 이 문서 본문의 '하드룰·소프트룰·ML'은 개발 용어 | 11/02 사용자 확정(WebUI 화면 용어) |
| C19 | 이상 규칙(하드룰)에서 '종료 시각(EndTime) 누락'은 제외 — EndTime이 찍히지 않는 정상 트랜잭션 유형이 있어 이상이 아님 | 11/02 사용자 결정(화면 흐름 결정 기록 9.4) |
| C20 | 모델 운영 단위: 모델마다 따로 버전 관리 — 모델 1개 = 버전 계열, 운영은 활성 집합 0..N, 같은 `modelKey`는 활성 집합에 1개 | 11/02 사용자 결정(화면 흐름 결정 기록 9.6, Q-M1) |
| C21 | 결정 질문 U1~U12를 모두 추천안대로 확정(확정 내용은 17.1 결정 결과 표) | 11/03 사용자 답변("추천대로") |
| C22 | 이상 규칙 화면 문구 승인: 상태 규칙 "상태가 S가 아님" / "STATUS ≠ S", 시각 역전 "시작 시각이 종료 시각보다 늦음" / "START_TIME > END_TIME (종료 시각이 없으면 판단하지 않음)"(4.3 `displayName` / `conditionText`). 상태 P·N 위험도는 '주의' 유지(F만 '위험', U2와 같음). N 단계는 11/04 C26이 대체 | 11/02 사용자 결정(화면 흐름 결정 기록 9.7) |
| C23 | 판정 정책(`detectionPolicy`)은 화면에 노출하지 않음 — 편집·읽기 전용 표시 모두 없음, 판정 상세의 '기준 k' 열도 제거 | 11/02 사용자 결정(화면 흐름 결정 기록 9.6 Q-M10·9.8) |
| C24 | 시간 초과 판정 행의 처리 시간은 측정값(`elapsedMs`) 그대로 표시(기한값을 짐작할 수 있는 점은 감수) | 11/03 사용자 결정(화면 흐름 결정 기록 9.9) |
| C25 | 이상 규칙에 건수 규칙 2개 추가: 상태 S인데 오류 건수가 있음, 최종 상태에서 건수 합계가 맞지 않음. U3 "하나씩 추가"의 후속 결정. 이름·버전·`conditionText`는 D17, `displayName` 문구도 사용자 확정(4.3) | 11/04 사용자 결정 |
| C26 | `hard:process-status`의 상태 코드 뜻 확정: S 성공, F 실패, P 처리중, N 미처리, H 부분성공, Z 데이터없음. F는 위험, P·Z는 주의. N이고 END_TIME이 값 없음이면 이상이 아니다. S·F·P·N·H·Z 밖의 값은 미판정, 상태 없음은 U3(나) 유지. H·N '참고'는 사용자의 "널널하게 봐도 된다"(잠깐 찍혔다가 S나 F로 바뀜)를 총괄이 해석한 기본값이며 사용자가 화면에서 바꿀 수 있다(C27). U2·C22의 N '주의'와 U3(나)의 H·Z 미판정을 대체 | 11/04 사용자 결정(H·N 단계는 그 해석) |
| C27 | `hard:process-status`의 코드별 위험도는 사용자가 룰 세트에서 설정한다. C4의 '위험도 읽기 전용'을 이 규칙에 한해 대체하며, 다른 하드룰의 조건·위험도는 내장 고정 | 11/04 사용자 결정 |
| C28 | v04 전환은 환경 변수 `DETECT_JOB_CONTRACT`를 유지한다. API·WebUI 대응, `queues.md` 조율, migration 016 적용이 끝난 뒤 한 번에 전환한다 | 11/05 사용자 결정 |
| C29 | 활성 모델과 관측의 source가 다르면 그 모델은 `not_configured` 미판정으로 둔다. 다중 출처 운영을 하게 되면 다시 정한다 | 11/05 사용자 결정 |
| C30 | source 불일치 경고 화면은 개발하지 않는다. 고객사 하나당 시스템 하나라 운영 출처는 하나이고, API·CSV 입력 전환은 같은 source를 쓴다 | 11/05 사용자 결정 |
| C31 | 이상 ML은 **두 틀** — 행 단위(`row`, PROCESS 판정 1행)·시계열(`trend`, 분 단위 집계 창). 틀은 카탈로그 방법 `frame`(`inputRequirements.unit`에서 1:1, 불변), 활성 집합은 틀당 최대 1. PROCESS 판정의 ML 방법은 **행 틀 모델만**: `n_ml` = 행 틀 모델 수, "탐지 방법 0개" = 행 판정 방법 0개. ML 결과 코드 = 카탈로그 `resultCode`(`ML_<KEY 대문자, -는 _>`, 예외 `ml:iforest` = `IF_ANOMALY`). 시계열 판정(단위·알림)은 [trend-decision.md](trend-decision.md) | 11/28 사용자 결정(이상 ML 두 틀, Detector·Trainer 권고안 승인) |

- C28의 선행 조건 중 `queues.md` 조율은 #112에서 끝났다(16절). API·WebUI 대응(#125)과 migration 016 적용도 끝나 11/13 Compose 기본값을 `v04`로 바꿨다(`compose.yaml`·`compose.demo.yaml`). 코드 기본(`jobs.py`, 환경 변수 없음)은 `v03` 그대로

### 1.1 세션 합의 → 사용자 확정(11/03 U1)

| # | 합의 | 날짜·출처 |
|---|---|---|
| A1 | 방법 식별자 `hard:<key>` / `soft:<key>` / `ml:<key>`. 과거 `hr:process-status`·`rule:<key>`·`sr:*`는 과거 판정 읽기용 호환 매핑만 | 11/02 Detector·Trainer 세션 합의(#92 착수 지시) → **11/03 사용자 확정(U1)** |
| A2 | 계산용 대분류 키 `hard` / `soft` / `ml`(`detectionPolicy.k`, `categoryResults`, `methodResults[].category`) | 같음 → **11/03 사용자 확정(U1)** |

## 2. 용어

| 용어 | 뜻 |
|---|---|
| 방법 | 판정 1건에서 결과 1개를 내는 단위. 하드룰 1개, 소프트룰 1개, ML 모델 1개 |
| 대분류 | `hard` / `soft` / `ml`(키 이름 [확정 11/03 U1], 1.1 A2). 화면 표시 이름은 이상 규칙(hard) / 이상 징후 규칙(soft) / 머신러닝 모델(ml) [확정 11/02 C18]. 화면의 '룰'은 hard + soft |
| 방법 결과 기호 | T 이상(`succeeded` ∧ `anomalous=true`, 또는 미완료여도 확인된 이상) / N 정상 확인(`succeeded` ∧ `anomalous=false`) / U 미판정(`not_ready`·`failed`) / 비활성(끈 방법, 계산 제외) |
| 판정 status | `complete` 완료 / `partial` 부분 / `unavailable` 판정불가(DB enum 그대로) |
| 종합 `anomalous` | `true` 이상 / `false` 정상 / `null` 정상 여부 미확인 |
| 판정 등급(`grade`) | `anomaly` 이상 / `anomaly_sign` 이상 징후 / `normal` 정상 / `undetermined` 정상 여부 미확인 |
| 위험도 | `critical` 위험 / `warning` 주의 / `info` 참고. 이상일 때만 의미 |
| 시도(attempt) | detect 작업의 한 번 실행(`run_job_attempts`). 작업은 최대 3회 시도 [코드 `detector/jobs.py:69`] |
| 룰 세트 리비전 | 하드룰 켜기·끄기 + `hard:process-status`의 코드별 단계 + 소프트룰 정의 전체 상태의 저장 번호(정수)와 내용 해시. 형식은 [#94] |

## 3. 방법 분류·식별자

### 3.1 식별자 [확정 11/03 U1 — 11/02 세션 합의 A1 승인]

- 형식 `<category>:<key>`. category ∈ `hard` / `soft` / `ml`. key 정규식은 #74 확정값(10/21) `^[a-z][a-z0-9_-]{1,63}$`(dev 기준 `rule-set.md` 식별자 절·`model-version.md` 방법 식별자 절)를 따른다
- 한 판정 안에서 식별자는 유일하다(같은 방법은 1개)
- `hard:<key>`: Detector가 정의한 내장 하드룰(4절). key는 Detector가 정한다
- `soft:<key>`: 운영 룰 세트에 등록된 소프트룰(5절). key 부여 규칙은 [#94 `rule-set.md` 식별자 절]: 서버 생성 `soft:<fieldId>-<8 hex>`(예 `soft:elapsed_ms-3f9a2c1d`, fieldId에 하이픈 없음), 생성 후 불변
- 하드룰 key는 kebab-case로 정하고 `-<8 hex>`로 끝나지 않게 한다 → evidence `rules[].ruleKey`(접두 없음)에서 소프트룰 key와 겹치지 않음 [제안 D9]
- 룰 세트 v3(hash 버전 3) 추가 형식 [rule-set.md v3.4, relation-rules.md 2절, protocol-rules.md 4절]: 승인 저장 때 API가 만드는 하드룰 `hard:rel-<8 hex>`(관계 규칙 `relationRules[]`의 판정 kind 셋)·`hard:proto-<8 hex>`(프로토콜 항목 `protocolRules[]`). 소문자 hex 정확히 8자, 전체 일치로만 판별(`hard_rules.py` `is_relation_rule_id`·`is_protocol_rule_id`). `-<8 hex>`로 끝나지만 v3 투영 `rules[]`·`ruleSeverities`에 넣지 않으므로(11.4) D9의 `ruleKey` 충돌은 생기지 않는다. 내장 목록 밖 그 밖의 `hard:*`는 여전히 `hard_rule_unknown:<id>`(시도 실패)
- `ml:<key>`: ML 모델 방법. 현재 실행 가능은 `ml:iforest`뿐 [코드 `computation.py:35-36`]
  - 틀 [확정 11/28 C31]: 행 단위 `ml:<algo>`(기존 id 그대로), 시계열 `ml:trend-<algo>`. 틀은 카탈로그 방법 `frame`(method-catalog.md "틀·결과 코드·틀별 추천" 절). 이 문서의 PROCESS 판정 `methodResults[]` ML 항목은 행 틀 모델뿐이며, 시계열 틀 모델은 PROCESS 판정 방법이 아니다
- 통계 SR(`sr:*`)은 새 정책에서 쓰지 않는다 [확정 11/02 C2]. `sr:*`는 룰 세트·모델 버전 저장 검증에서 거부한다(오류 코드는 [#94]: 모델 버전 `methods[]`는 `ml:*`만 허용 — 422 `method_kind_not_allowed:<id>`(`model-version.md` 방법 식별자 절). 카탈로그 밖 키의 422 `method_unknown:<id>`는 같은 문서 "(B) 조합 저장" 절에만 있으나 이 절은 폐기(확정 11/02 Q-M1·Q-M5, 기록용). 룰 세트는 422 `hard_rule_unknown:<id>`·`soft_rule_unknown:<id>`(`rule-set.md` "저장 — `PUT /api/rule-set`" 절 검증 표)). Detector가 실행 중 `sr:*`를 만나면 판정 행 없이 시도 실패(fail-closed) [제안 D12]

### 3.2 과거 판정 읽기용 호환 매핑 [확정 11/03 U1·U6]

- 과거 판정·구성은 **다시 계산하지도 고쳐 쓰지도 않는다**. 아래 매핑은 화면·집계가 과거 evidence v3를 읽을 때 대분류를 붙이는 용도로만 쓴다

| 과거 표기 | 저장 위치 | 새 대분류 | 비고 |
|---|---|---|---|
| `hr:process-status`, evidence `rules[ruleKey=process-status]`, `checkers.hr` | 상태 HR(`status_rule.py:2`) | `hard` → `hard:process-status` | 과거 판정의 `methodVersion`은 `process-status-hr-v1` 그대로(v2 정책 판정은 `process-status-hr-v2`, 4.3) |
| `rule:<rule_key>`, evidence `rules[]`의 등록 Rule 항목 | `ml_config_rules`(`computation.py:38-41`) | `soft` | 10/21에는 HR 소속이었으나 11/02 임계값 규칙 = 소프트룰로 재분류. #94는 임계값형만 소프트룰 의미로 봄(`rule-set.md` 식별자 절 호환 매핑 표의 `rule:<rule_key>` 행) → 비임계값 Rule(문자 eq/ne/in, all/any 묶음)도 과거 판정에서는 '이상 징후 규칙(과거 등록 Rule)'으로 표시만 하고 새 룰 세트로 옮기지 않음 [확정 11/03 U6] |
| `sr:*`, `checkers.sr`의 `not_ready/sr_experiment_pending` | `computation.py:147` | 대응 없음 | 실행된 SR 방법은 없었음. 자리 표시일 뿐이라 대분류 결과에 넣지 않음 |
| `ml:iforest`, evidence `models[{modelKey:"iforest"}]`, `checkers.ml` | `computation.py:140-141` | `ml` → `ml:iforest` | |
| `hr:<연구 8종>`(#94 병합 전 판본 `method-catalog.md` v1의 연구 HR 8종 행. dev `method-catalog.md` 대분류·식별자 절 호환 표에서는 "카탈로그 제거") | 연구 코드만 | 하드룰 후보(4.2) | 실행된 적 없음 |

- 과거 판정의 등급(`grade`)·위험도: 저장값이 없으므로 **`grade=null`**. 위험도는 이상 판정(`anomalous=true`)만 **`unrated`**, 정상·미확인 판정은 **`not_applicable`**(9.1 정의와 같음). 재계산 없음 [확정 11/03 U6]

## 4. 하드룰(화면: 이상 규칙) 내장 목록

### 4.1 원칙 [확정 11/02 C4·C17]

- 시스템 내장 목록만 존재(룰 세트 v3의 관계 규칙 `hard:rel-*`·프로토콜 항목 `hard:proto-*`는 예외 — 사용자가 승인·저장한 규칙이고 의미는 relation-rules.md·protocol-rules.md가 정한다, 4.4). 내장 규칙은 사용자가 추가·수정할 수 없고 **켜기·끄기**와 `hard:process-status`의 코드별 위험도 설정(C27)만 가능(기본 모두 켬 — DB 016의 r1이 새 규칙 2개를 켠 상태를 전제로 하며, r0만 있으면 그 2개는 꺼짐). 켜기·끄기 상태는 룰 세트에 저장 [#94]. 리비전 스냅샷에 없는 내장 규칙은 꺼짐으로 실행한다(10절 D14)
- 끄기는 허용하되 화면 경고와 저장 확인 체크가 필수(R1). 서버 저장 검증은 [#94]
- 조건·위험도는 읽기 전용이며 Detector가 정의한다. 하드룰 위험도 기본값은 '위험'. 예외: `hard:process-status`의 코드별 위험도는 사용자가 룰 세트에서 설정한다(10절) [확정 11/04 사용자]
- 하드룰 하나라도 T면 판정 등급은 '이상'(8절)
- 하드룰은 결정적 규칙이다. 입력값이 없거나 해석할 수 없으면 T도 N도 아닌 U(`not_ready`) [제안 D6]. 예외: `hard:negative-duration`의 END_TIME 없음은 U가 아니라 N(4.2, C19·D1), `hard:success-with-error`·`hard:count-conservation`은 상태가 대상 밖이면 건수를 보지 않고 N(4.2, D15). 해석 불가도 `not_ready`(cause `input_invalid`)인 이유: 하드룰은 원천 로그 값 그대로를 검사하므로 형식이 깨진 값은 "판정 입력이 갖춰지지 않음"이다. 소프트룰 비숫자가 `failed`(cause `input_invalid`)인 것은 등록 필드(숫자형으로 등록된 값)의 타입 계약 위반이기 때문이다(5.2)
- '값 없음'의 기준 [#112 정정 11/04]: 키가 없거나 null인 값과 빈 문자열·공백만 있는 문자열·`\N`(앞뒤 공백 제외)을 모두 값 없음으로 본다. 하드룰 입력(`status`, `START_TIME`, `END_TIME`, 건수 필드)과 소프트룰 원천 열(5.2)에 같은 기준을 쓴다. `\N`은 CSV의 NULL 표기로, 수집 경로에 따라(`collector/replay_csv.py`) 문자열로 남는다. `NULL`·`None`·`NaN` 같은 단어 문자열은 값 없음이 아니다 → 값이 있는 것으로 보아 해석 불가·정의 밖으로 처리한다

### 4.2 목록 — 구현분·사용자 예시·후보

| methodId | 조건(T) | 위험도 | 입력 없음·해석 불가 | 상태 |
|---|---|---|---|---|
| `hard:process-status` | PROCESS `status`가 S가 아님: F, P, Z [확정 11/04 사용자]. H와 END_TIME이 있는 N의 T 판정은 C26의 '참고' 해석값에서 나온다. **예외: N이고 END_TIME이 값 없음이면 이상이 아니다** [확정 11/04 사용자]. N으로 매핑하고 `succeeded`, `anomalous=false`, evidence `result: "not_applicable"`, `reason: "end_time_absent"`로 기록한다 [제안 D16]. END_TIME이 있는 N만 T | 기본 F = 위험, P·Z = 주의 [확정 11/04 사용자]. H·N = 참고(C26의 해석값). 코드별 단계는 사용자가 룰 세트에서 설정(C27, 10절) | `status`가 S·F·P·N·H·Z 밖이면 U [확정 11/04 사용자], 없으면 U [확정 11/03 U3(나)]. 원인 코드 대응(없음 → `input_missing`, 정의 밖 → `input_invalid`)은 [제안 D6] | 구현, v04 작업 실행 경로에 연결 [코드 `detector/hard_rules.py`, `methodVersion=process-status-hr-v2`는 D16]. v1·legacy 판정은 `status_rule.py`의 v1 그대로 |
| `hard:negative-duration` | 시작 시각이 종료 시각보다 늦음(`START_TIME > END_TIME`, 사용자 예시 "StartTime > EndTime", 필드명은 `derived_expression.py:11`) | 위험 | 판정 순서 [제안 D1]: ① **END_TIME 없음 → 조건을 평가하지 않고 N**(START_TIME 유무와 무관 — 둘 다 없어도 N) ② START_TIME 없음 → U ③ 값이 있으나 해석 불가 → U ④ 비교. ① 세부: (`succeeded`, `anomalous=false`, evidence `result: "not_applicable"`, `reason: "end_time_absent"`) — "EndTime 없음 = 이상 아님" [확정 11/02 C19], N으로 매핑 [제안 D1]. U로 두면 EndTime 없는 정상 트랜잭션이 하드 대분류를 영구히 미판정(partial)으로 만들어 '정상'이 될 수 없음. ② START_TIME 없음은 U(`input_missing`), ③ 해석 불가는 U(`input_invalid`) [제안 D1] | **1차 목록 [확정 11/03 U3(가)]**(사용자 예시 11/02), 구현, v04 작업 실행 경로에 연결 [제안 D1] |
| `hard:success-with-error` | 상태 S인데 `error_count > 0` | 위험 | 판단 순서 [제안 D15]: ① 상태 없음 → U(`input_missing`) ② 상태가 S·F·P·N·H·Z 밖 → U(`input_invalid`) ③ S 아님 → N ④ `error_count` 값 없음 → U(`input_missing`) ⑤ 비숫자·비유한 → U(`input_invalid`) ⑥ 비교 | **1차 목록 [확정 11/04 사용자]**(C25, U3 "하나씩 추가"의 후속 결정), 구현, v04 작업 실행 경로에 연결 |
| `hard:count-conservation` | 최종 상태 S·F에서 `total_count ≠ success_count + error_count` | 위험 | 판단 순서 [제안 D15]: ① 상태 없음 → U(`input_missing`) ② 상태가 S·F·P·N·H·Z 밖 → U(`input_invalid`) ③ S·F 아님 → N ④ 세 건수 중 값 없음 → U(`input_missing`) ⑤ 비숫자·비유한 → U(`input_invalid`) ⑥ 비교 | **1차 목록 [확정 11/04 사용자]**(C25, U3 "하나씩 추가"의 후속 결정), 구현, v04 작업 실행 경로에 연결 |
| `hard:transaction-failed` | 판정 PROCESS의 거래 행(같은 원본·같은 거래 ID, 재시도 번호 최대 실행)이 STATUS `F` + 응답 코드가 `0000`·`S`·없음이 아님 [확정 11/12 사용자] | 응답 코드별 `{byCode, default}`, 기본 `default` 주의(연결 실패 계열 = 위험은 코드 목록 후속) | 거래 행 없음 → 방법 결과가 아니라 relationNotes 수집 미완료 보류(`transaction_pending`, n 밖, 4.4·11.4). 거래 ID 없음·STATUS 없음 → U(`input_missing`), 대표 행 모호 → U(`input_invalid`) | 룰 세트 v3 전용(v1·v2 행에 있으면 시도 실패), 구현 — 정의는 relation-rules.md 7절 |
| `hard:unregistered-interface` | 프로토콜 기능(켜진 `protocolRules[]` 항목 1개 이상)이 켜진 판정에서 거래 행의 인터페이스에 프로토콜 항목이 없음 | 단일 문자열, 기본 위험 | 기능 꺼짐·붙이는 판정 아님·거래 행 도착 확정 전 → 기록 없음 또는 relationNotes(n 밖). 경로를 만들 수 없는 사유 → U(protocol-rules.md 3.4) | 룰 세트 v3 전용, 구현 — 정의는 protocol-rules.md 4.1 |
| `hard:invalid-count-domain` | 건수·재시도 수가 음수 또는 정수 아님 | 위험 | 모든 건수 없으면 U | 후보 — 1차 목록 밖 [확정 11/03 U3] |
| `hard:final-missing-end` | 최종 상태인데 종료 시각 없음 | — | — | **제외 [확정 11/02 C19]** — EndTime이 찍히지 않는 정상 트랜잭션 유형이 있어 이상이 아님 |

- 1차 목록 밖 후보는 실데이터 발생 빈도를 확인한 뒤 하나씩 추가한다 [확정 11/03 U3]. 추가하려면 4.3 정의 행과 새 `methodVersion`이 필요하다. `hard:success-with-error`·`hard:count-conservation`은 이 절차의 후속 결정으로 1차 목록에 들어왔다 [확정 11/04 사용자 C25]. 건수 필드 의미는 미검증인 채 사용자가 추가를 결정했다. 프로세스 원천 실측에서 상태 S·F 행의 건수 결측은 없었다
- 건수 규칙 공통 [제안 D15]: 판단 순서는 표대로 상태를 먼저 본다. 상태가 대상 밖이면 조건이 거짓이므로 건수를 보지 않고 N이다(`not_applicable` 아님). 건수는 Decimal로 정확히 비교하며 허용 오차는 없고, 정확히 더할 수 없는 값은 해석 불가로 둔다. 필요한 건수 중 값 없음이 하나라도 있으면 비숫자가 함께 있어도 `input_missing`이다. 정수 여부와 음수는 이 규칙들이 보지 않는다(후보 `hard:invalid-count-domain`의 몫이며, 그 후보는 아직 1차 목록 밖)
- `hard:process-status` 표시 문구 [제안 D16]: `displayName`·`conditionText`는 코드를 나열하지 않고 "상태가 S가 아님" / "STATUS ≠ S"를 유지한다. END_TIME 없는 N 예외는 이 절의 표가 정본이다
- `hard:invalid-status` 제거 [제안 D16]: 상태 코드가 S·F·P·N·H·Z로 확정됐고 그 밖의 값(C26)과 상태 없음(U3(나) 유지)은 `hard:process-status`의 U로 남기므로 별도 규칙이 필요 없다

- 후보의 출처: 연구 규칙 `research/anomaly_detection/code/process_anomaly_pipeline/rules.py:6-17`(설명), `:36-55`(계산), 카탈로그 연구 HR 8종(#94 병합 전 판본 `method-catalog.md` v1, 3.2 표). 연구 `status_failed`는 `hard:process-status`의 F와 같아 따로 두지 않는다. 연구 `missing_sql_required`(PK·NOT NULL 컬럼 결측)는 행 하나로 판정할 수는 있으나 원천 SQL 스키마의 PK·NOT NULL 기준을 서버 관측 필드에 대응시킨 근거가 없어 후보에서 보류한다(수집기는 결측 필드를 `missing_fields` 열에 따로 남김, `collector/storage.py:138`). 연구 `invalid_input` 중 복합 PK 충돌은 여러 행을 비교해야 해 행 하나로 판정할 수 없으므로 제외하고, 나머지(미정의 상태값·해석 오류)는 각 규칙의 U 처리로 다룬다
- 입력 근거 [코드]: PROCESS 관측의 `allowed_values`에 `start_time_raw`·`end_time_raw`(문자열)와 건수 4개가 있다(`collector/storage.py:21-23`, `:30`). 그러나 Rule DSL 원천 필드에는 시각 필드가 없다(`detector/rules.py:9-11`) → `hard:negative-duration`은 Rule DSL이 아닌 **내장 구현**이다(`detector/hard_rules.py`, #112)
- 상태 규칙의 단계: F `critical`, P·Z `warning`은 [확정 11/04 사용자]. H·N `info`는 사용자의 "널널하게 봐도 된다"를 총괄이 해석한 기본값이며 사용자가 화면에서 바꿀 수 있다(C26·C27). END_TIME 없는 N을 빼고 모두 이상으로 판정한다. 계약 문구 "P/N만으로 먹통·실패 확정 금지"(`trainer-service.md` "책임·범위" 절 statusRulePolicy 항목)는 유지한다. v1·legacy 판정은 기존 매핑(`status_rule.py:7`) 그대로다

### 4.3 하드룰 방법 결과의 고정값

- 하드룰 정의 형식 [제안 D13] — Detector 내장 목록 항목 1개 = `{id, methodVersion, displayName, conditionText, severity}`(`displayName`·`conditionText`는 화면 표시용 한글 문자열). #94 `rule-set.md` `hardRules[]`의 `displayName`·`conditionText`는 이 값의 읽기 전용 투영이다. `severity`도 읽기 전용 투영이지만 `hard:process-status`의 v2 항목만은 사용자 설정 실행 입력이다(C27, 판별은 10절 D14)
  - `severity`는 기본이 **단일 문자열**(`critical` / `warning` / `info`)
  - 결과 코드별로 단계가 다르면 **`{"byCode": {<결과 코드>: <단계>, …}}`** 객체. 키는 그 규칙이 낼 수 있는 결과 코드 전부여야 하고, T 결과의 `riskLevel` = `byCode[code]`(`hard:process-status`는 룰 세트 v2 항목 값, 10절)
  - 결과 코드는 `"PROCESS_STATUS_" + <status 값>`, 즉 `PROCESS_STATUS_F`·`PROCESS_STATUS_P`·`PROCESS_STATUS_N`·`PROCESS_STATUS_H`·`PROCESS_STATUS_Z`

| id | methodVersion | displayName | conditionText | severity | 상태 |
|---|---|---|---|---|---|
| `hard:process-status` | `process-status-hr-v2`(D16) | 상태가 S가 아님 | STATUS ≠ S | `{"byCode": {"PROCESS_STATUS_F": "critical", "PROCESS_STATUS_P": "warning", "PROCESS_STATUS_N": "info", "PROCESS_STATUS_H": "info", "PROCESS_STATUS_Z": "warning"}}` | 구현, v04 작업 실행 경로에 연결. 코드 집합과 N 조건이 바뀌어 v2 [제안 D16]. 값은 기본값이며(H·N은 C26의 해석값) 코드별 단계는 룰 세트 v2 항목 값(10절) |
| `hard:negative-duration` | `negative-duration-v1`(이름은 D13) | 시작 시각이 종료 시각보다 늦음 | START_TIME > END_TIME (종료 시각이 없으면 판단하지 않음) | `"critical"` | 1차 목록 [확정 11/03 U3], 구현, v04 작업 실행 경로에 연결 |
| `hard:success-with-error` | `success-with-error-v1` | 성공 상태이나 오류 건수가 기록됨 | STATUS = S, ERROR_COUNT > 0 | `"critical"` | 1차 목록 [확정 11/04 사용자], 구현, v04 작업 실행 경로에 연결. 결과 코드 `HARD_SUCCESS_WITH_ERROR`. 이름·코드·`conditionText`는 [제안 D17], `displayName`은 [확정 11/04 사용자] |
| `hard:count-conservation` | `count-conservation-v1` | 건수 합계 불일치 | TOTAL_COUNT ≠ SUCCESS_COUNT + ERROR_COUNT | `"critical"` | 1차 목록 [확정 11/04 사용자], 구현, v04 작업 실행 경로에 연결. 결과 코드 `HARD_COUNT_CONSERVATION`. 이름·코드·`conditionText`는 [제안 D17], `displayName`은 [확정 11/04 사용자] |

- `displayName`·`conditionText` 문구는 위 표 값 그대로다. 앞 두 행은 [확정 11/02 사용자 화면 문구 승인(화면 흐름 결정 기록 9.7), C22], 뒤 두 행의 `displayName`은 [확정 11/04 사용자], `conditionText`는 [제안 D17]. Detector 구현이 같은 값을 둔다. 정의 형식(`{id, methodVersion, displayName, conditionText, severity}`)은 [제안 D13]
- #94 `rule-set.md` "룰 세트 상태" 절 예시도 앞 두 행의 표시 문구는 같은 값(정본은 이 표)

- `methodVersion`이 조건과 기본 위험도를 고정한다. 조건이나 기본 위험도를 바꾸면 새 `methodVersion`을 만들고 과거 판정은 기록된 버전 그대로 둔다. `hard:process-status`의 코드별 위험도를 사용자가 룰 세트에서 바꾸는 것은 새 `methodVersion`이 아니며 판정의 룰 세트 리비전과 `statusRulePolicy.mapping`으로 추적한다 [제안 D16]
- 하드룰 `code`(결과 코드): `hard:process-status`는 `PROCESS_STATUS_<F|P|N|H|Z>`. 새 하드룰은 `HARD_<KEY 대문자, -는 _>`(예 `HARD_NEGATIVE_DURATION`) [확정 11/03 U10]
- 룰 세트 v3 내장 2개(목록 4 → 6, rule-set.md v3.5 — 목록 추가는 API v3 배포와 함께) [제안 — 정의 relation-rules.md 7.2·protocol-rules.md 4.1]
  - `hard:transaction-failed`: `transaction-failed-v1`, "거래 실패" / "거래 STATUS = F, 응답 코드가 0000·S·없음이 아님", severity `{"byCode": {}, "default": "warning"}`(키는 거래 행 응답 코드, T의 `riskLevel` = `byCode[응답 코드]`, 없으면 `default`), 결과 코드 `HARD_TRANSACTION_FAILED`
  - `hard:unregistered-interface`: `unregistered-interface-v1`, "등록되지 않은 인터페이스" / "프로토콜 설정에 없는 인터페이스의 거래(켜진 프로토콜 항목이 1개 이상일 때만)", severity `"critical"`, 결과 코드 `PROTO_INTERFACE_UNREGISTERED`(위 `HARD_<KEY>` 규칙의 예외 — 프로토콜 코드 계열, protocol-rules.md 5.2)
  - 두 규칙은 스냅샷에 없으면 꺼짐, v1·v2 행에 있으면 시도 실패 `relation_rules_require_v3`(relation-rules.md 8절)
  - 룰 세트 v5(12/14, rule-set.md v5 절)의 `hard:unregistered-interface`: 처음 보는 인터페이스를 T가 아니라 N + 확인 필요(`evidence.protocolReview` v2 `interface_new`)로 낸다 — [총괄 결정 12/14, 사용자 확인 대기], protocol-rules.md 15절. 룰 세트 v5 판정의 이 방법 결과는 `methodVersion` `unregistered-interface-v2`(보류 포함), v1~v4 판정은 `unregistered-interface-v1` 그대로. 결과 갈래(N + review v2 / T + review v1)와 방법 버전 이름은 **같은 한 갈래 값**(시도에 고정한 룰 세트 hash 버전 ≥ 5인지)에서 함께 정한다(protocol-rules.md 15·18절). 내장 목록의 `methodVersion`은 `unregistered-interface-v1`로 둔다(저장된 하드룰 항목 대조 `hard_rule_version_unknown`과 API 저장 위험도 읽기가 목록 값에 기대므로). v5에서 이 방법은 T를 내지 않아 `severity`는 판정에 쓰이지 않는다

### 4.4 룰 세트 v3 하드룰 — 관계 규칙·프로토콜 규칙 [제안 — 정본 relation-rules.md·protocol-rules.md]

| methodId | methodVersion | 결과 코드(T) | 위험도 | 정의 |
|---|---|---|---|---|
| `hard:rel-<8 hex>`(kind `precedes`) | `relation-precedes-v1` | `REL_PRECEDES` | 규칙 `severity` | relation-rules.md 3.1 |
| `hard:rel-<8 hex>`(kind `message_handoff`) | `relation-message_handoff-v1` | `REL_MESSAGE_HANDOFF` | 규칙 `severity` | relation-rules.md 3.1 |
| `hard:rel-<8 hex>`(kind `required_step`) | `relation-required_step-v1` | `REL_REQUIRED_STEP` | 규칙 `severity` | relation-rules.md 3.1 |
| `hard:proto-<8 hex>`(이전 형식 항목 `paths`) | `protocol-path-v1` | `PROTO_PATH_UNMATCHED` | 항목 `severity` | protocol-rules.md 5.2 |
| `hard:proto-<8 hex>`(새 형식 항목 `stages`, 룰 세트 v5, 12/14) | `protocol-stages-v1` | `PROTO_STAGES_CONFIRMED_ANOMALY`(관리자가 [이상으로 확정]한 구성만 T. 처음 보는 구성은 N + `protocolReview` v2) | 항목 `severity` | protocol-rules.md 14·16절 |
| `hard:unregistered-interface`(룰 세트 v5, 12/14) | `unregistered-interface-v2` | 없음(T를 내지 않음 — N + `protocolReview` v2 `interface_new`, 입력 상한·없음 값·인터페이스 모름은 보류) | — | protocol-rules.md 15절 [총괄 결정 12/14, 사용자 확인 대기] |

- `allowed_branch` kind는 정보 표시만(방법이 아니라 relationNotes). 판정 kind 셋과 프로토콜 항목은 하드 대분류에 들고 T면 등급 '이상'(8절)
- 거래 행이 와야 판정할 수 있는 결과(수집 미완료 보류·적용 안 함·`deferred_to_transaction`)는 방법 결과가 아니라 evidence `relationNotes`에 두고 n에 넣지 않는다(relation-rules.md 3.3·5절). 그 밖의 보류(데이터 문제·입력 상한)는 방법 결과 `not_ready` + 기존 cause(11.6) + `evidence: [{reason}]`
- 거래 행 도착(도착 확정, 최소 지연 30초) 뒤 보류 판정은 Detector 재판정 탐색이 1회 다시 판정한다(새 판정 행 추가, relation-rules.md 6절)
- 판정마다 과제로 만든 하드룰 = 켜진 내장 규칙(조건부 2개는 그 판정에서 평가한 때만) + 그 판정에서 고른 관계·프로토콜 규칙. evidence 대조(`hard_rule_selection_mismatch`)도 이 집합을 쓴다(relation-rules.md 9절)
- 최종 판정 확인 = `evidence_v4.check_final(methodResults, hardRules, evaluatedHardIds)`: ① 미도착 방법(`cause=pending`)이 있으면 `final_decision_has_pending_method` ② 위 하드룰 대조가 어긋나면 `hard_rule_selection_mismatch`(이 순서, `ValueError`). 운영 v04 시도(`build_evidence`)와 설정 비교 평가가 같은 함수를 쓴다

## 5. 소프트룰(화면: 이상 징후 규칙) 실행 의미

### 5.1 정의 [확정 11/02 C5]

| 필드 | 뜻 | 비고 |
|---|---|---|
| `id` | `soft:<fieldId>-<8 hex>`(예 `soft:elapsed_ms-3f9a2c1d`). 판정 안 `methodId`로 그대로 씀(3.1) | 서버(API)가 생성, 생성 후 불변 [#94 `rule-set.md` 식별자 절] |
| `field` | 등록 필드 1개, 값은 #94 `fieldId`(예 `elapsed_ms` 처리 시간, `retry_count` 재시도 수) | 등록 필드 목록·단위·원천(`P.<숫자 필드>` 또는 `F.<파생변수>`) 대응은 [#94]. 생성 후 변경 불가(R2) |
| `operator` | 저장값 `gte` / `gt` / `lte` / `lt` [#94 enum]. 화면 표기 `≥` / `>` / `≤` / `<`와 순서대로 대응 | Rule DSL 숫자 비교 연산자와 같은 값(`rules.py:39-48`) |
| `threshold` | 룰 세트 스냅샷과 저장 API(GET/PUT)는 **JSON number**. Detector는 시도에 고정한 스냅샷의 number를 읽어 #94 변환 규칙으로 **고정소수 문자열**로 바꾼 뒤 Rule DSL 숫자 비교에 넘기고(비교는 `Decimal(str(value))`, `rules.py:42`), evidence `methodResults[].condition.threshold`에도 같은 문자열로 기록한다. 변환 규칙(지수 표기 금지 등)은 #94 `rule-set.md`의 `softRules[].threshold` 필드 정의와 "리비전 형식" 절의 `threshold` 변환 규칙을 따름 | NaN·무한대·변환 불가 값은 저장 단계에서 422 [룰 세트 편집 제약 — #94와 합의, D10] |
| `unit` | 임계값 단위 | 등록 필드의 단위와 같아야 함. 실행 중 단위 변환 없음 [#94와 합의해 결정, D10] |
| `severity` | `info` / `warning` / `critical` [#94 enum] | 사용자 선택(R4). 위험도로 그대로 대응: critical → 위험, warning → 주의, info → 참고 [확정 10/22 Q-R4-2], 9절 |
| `name`, `enabled` | 표시 이름, 켜기·끄기 | 수정 가능 범위는 [#94] |

### 5.2 실행

- **기존 Rule DSL 엔진을 재사용**한다: 소프트룰 1개 = DSL 단일 비교 `{field, operator, value: threshold}`(`rules.py:28-48`, 숫자 비교 경로). 새 비교 엔진을 만들지 않는다
- **방법 단위 실행**: 소프트룰마다 결과를 따로 낸다. 한 규칙의 오류가 다른 규칙이나 하드룰 결과를 지우지 않는다(10/21 행동 변경 2)
- 결과 규칙

| 입력 상태 | status | anomalous | cause |
|---|---|---|---|
| 값이 있고 숫자, 조건 충족 | `succeeded` | `true` | — |
| 값이 있고 숫자, 조건 불충족 | `succeeded` | `false` | — |
| 원천 열 누락으로 값이 null이고 #94 카탈로그 `softRuleFields[].sourceMissingPolicy`가 그 열을 `not_applicable`로 정함(예 `elapsed_ms`의 END_TIME 누락) | `succeeded` | `false` | — (evidence `result: "not_applicable"`, `reason: "<원천 열 소문자>_absent"` 예 `end_time_absent`) — 조건을 평가하지 않음. "END_TIME 누락 = 이상 아님" [확정 11/02 C19], N 매핑 [제안 D4]. 우선순위: 이 행이 다른 결측 행보다 먼저 — `not_applicable` 정책 열(END_TIME)이 없으면 다른 열(START_TIME)이 함께 없어도 N |
| 값 없음(그 밖의 원천 필드 결측·파생변수 결측, 정책이 `unavailable`이거나 없음) | `not_ready` | `null` | `input_missing` |
| 파생변수 계산 자체 실패(피처 변환 오류, 파생 필드의 원천 값이 있으나 비숫자이거나 시각으로 해석할 수 없음, 0 나눗셈) | `not_ready` | `null` | `feature_unavailable` [제안 D4, #112 구현 확인 반영 11/04] |
| `column` 필드의 값이 숫자가 아니거나 유한하지 않음 | `failed` | `null` | `input_invalid` [제안 D4] |
| 규칙 정의 자체가 잘못됨(알 수 없는 필드 등) | `failed` | `null` | `failure`, failureCode `invalid_rule_definition` |
| 임계값이 잘못됨(number가 아님, 유한하지 않음, 고정소수 변환 실패, 정수 필드에 소수) | `failed` | `null` | `failure`, failureCode `invalid_threshold` [제안 D6, #112 구현 확인 반영 11/04] |

- 위 표의 '누락'·'값 없음'은 4.1의 값 없음 기준을 따른다 [#112 정정 11/04]: 소프트룰이 쓰는 원천 열 값이 null이거나 빈 문자열·공백만 있는 문자열·`\N`이면 값 없음이다. `column` 필드와 파생 필드의 원천 열, `not_applicable` 판단에 모두 적용한다. `NULL`·`None`·`NaN` 같은 단어 문자열은 값이 있는 것으로 본다(`column` 필드는 비숫자 행, 파생 필드는 계산 실패 행)
- **결측·비숫자를 정상으로 바꾸지 않는다**(위 `not_applicable` 행만 예외 — 사용자 결정으로 "이상 아님"이 정해진 누락). U인 소프트룰이 하나라도 있으면 그 판정은 정상(`false`)이 될 수 없다(7.3). U로 두면 END_TIME이 없는 정상 트랜잭션마다 소프트 대분류가 미판정이 되어 '정상'이 될 수 없으므로 하드룰 `hard:negative-duration`(4.2)과 같은 방식으로 N에 둔다
- 현행 차이 [코드]: 지금은 등록 Rule 묶음 전체가 한 콜백이다. 결측 1개면 묶음 전체 `not_ready`(`rules.py:79`), 비숫자는 `ValueError("invalid_rule_numeric")`(`rules.py:41-46`)로 rule 경로 전체가 `failed`(`policy.py:48-52`)가 되어 같은 경로의 상태 HR 결과까지 사라진다
- 처리시간 같은 시간 차는 원천 필드가 아니라 `datetime_diff` 파생변수(`derived_expression.py:11-12`)로 등록돼야 한다 [#94 등록 필드 목록]
- 소프트룰 `code`: `SOFT_<KEY 대문자, -는 _>` [확정 11/03 U10]

## 6. ML(화면: 머신러닝 모델) 방법 결과

- 방법마다 결과 1개. v04 작업은 활성 집합의 모델마다 방법 1개로 실행한다(`detector/attempt_v04.py`, #112). 실행 어댑터는 `ml:iforest`뿐이고 그 밖의 모델은 `not_executable`이다. v03 작업은 구성당 IF 1개 그대로다 [코드 `computation.py`]
- 운영 단위 [확정 11/02 C20]: 모델 하나 = 버전 계열 하나, 운영 = **활성 집합 0..N개**(활성화·운영에서 빼기·교체·복원, 활성 집합 리비전 이력 — #94 `model-version.md` "활성 집합 — 활성화·운영에서 빼기·교체·복원" 절). 같은 `modelKey`의 버전은 활성 집합 안에 동시에 1개까지만(위반 저장은 #94 422 `active_model_key_duplicate:<modelKey>`) → `ml:<modelKey>`가 판정 안에서 유일. n_ml = 활성 집합의 모델 수, ML 순서 = 활성 집합 순서(활성화 순서)
  - 두 틀 [확정 11/28 C31 — 고정·행 경로는 Detector, 틀 점유 저장 검사는 API 구현]: 활성 집합은 **틀당 최대 1**(합계 최대 2, `model-version.md` "두 틀 — 활성 집합 규칙" 절). **n_ml = 행 틀 활성 모델 수**(0 또는 1)이고 ML 방법 결과는 행 틀 모델 1개까지다. 시계열 틀 모델은 실행 검사·모델 읽기·행 과제·비교 평가 종합에 넣지 않는다. 고정 시 스냅샷 `frame`(없으면 `row`) ≠ 카탈로그 `frame`인 행 틀 항목(행 틀 여부는 스냅샷 `frame` 기준)이 있으면 판정 행 없이 시도 실패(원인 `frame_mismatch`, 룰 판정도 멈춤). 시계열 틀 항목의 불일치는 행 판정을 멈추지 않는다(기록 형식은 [trend-decision.md](trend-decision.md) 10절 — 시계열 판정 작업 구현 전까지는 고정 상태 보관·경고 로그만). Detector 코드: `detector/operational_state.py` `_split_frames`(고정 때 분리·비교), `PinnedState.active_models` = 행 틀 모델, `trend_models` = 시계열 틀 모델(보관만)
- 결과 규칙: 점수가 판정선 방향으로 넘으면 T(`computation.py:139`), 입력·산출물·판정선이 없으면 U(`not_ready`), 계산 오류는 U(`failed`)
- 미판정 원인: 산출물 파일이 없으면 `not_ready`/`not_configured`, 파일은 있는데 해시·변수 정의가 맞지 않으면 `failed`/`failure`/`artifact_invalid`다. 모델을 읽지 못하면 `not_configured`이고 사유를 `evidence[].reason`에 남긴다. 활성 모델과 관측의 source가 달라도 같다 [확정 11/05 C29, 형식 D21]. ML 입력 결측·변환 실패는 `feature_unavailable`이다 [D22]
- `scoreDetail` [확정 10/22 C16, 필드 이름 확정 11/03 U10]: `{raw, threshold, direction, thresholdPolicy, normalized}`
  - `raw`: 원점수(IF는 `-score_samples`, 높을수록 이상)
  - `threshold`·`direction`·`thresholdPolicy`: 구성의 `threshold_spec`(`model_adapters.py:143-144`)과 정책 이름(`training_settings.thresholdPolicy` — 행 IF는 `train-internal-p99-v1` 또는 12/13 추가 `train-alert-budget-v1`, [model-version.md](model-version.md) "판정선 정책" 절)
  - `normalized`: `{kind: "threshold_ratio", value: raw / threshold}`(`lower_is_anomaly`면 `threshold / raw`). 분모가 0 이하이거나 의미 없는 척도면 `null`
  - 모델 간 정렬·합산·대표값에 쓰지 않는다
- 변수 근거 [12/13 추가, 기존 형식에 항목만 더함]: 행 IF 입력에 `group_ratio` 변수(예 `elapsed_key_ratio`)가 있고 그 행의 키가 학습에 없어 같은 어댑터의 학습 중앙값으로 나눈 경우, 성공한 ML 결과의 `evidence[]`에 `{"featureBasis": {"<변수 이름>": "adapter_fallback"}}` 한 항목을 남긴다(키 중앙값을 쓴 변수는 적지 않으므로 평소에는 `evidence`가 비어 있다). v04 경로(`attempt_v04._run_model`)만 남기고 v03 경로는 그대로. 규칙은 [trainer-service.md](trainer-service.md) 학습·전처리 절 `group_ratio`
- 결과 코드 [확정 11/28 C31]: T인 ML 방법 결과의 `code` = 카탈로그 방법 항목의 **`resultCode`**. 값은 레지스트리가 기계 규칙 **`ML_<modelKey 대문자, -는 _>`**로 만든다(`ml:lof` → `ML_LOF`, 소프트룰 `SOFT_<KEY>`와 같은 꼴). 예외는 **`ml:iforest` = `IF_ANOMALY` 하나**(과거 판정 행·화면·집계 호환). 결과 코드는 카탈로그 전체에서 유일하고 생성 시험이 고정한다(method-catalog.md "틀·결과 코드·틀별 추천" 절). 이 규칙으로 "IF 외 ML 결과 코드는 둘째 모델 추가 전에 정한다"(이전 후속 메모)를 닫는다. Detector 행 경로(`attempt_v04._run_model`)는 카탈로그 방법 항목(`methods.registry`)의 `resultCode`를 읽는다(IF 결과 `IF_ANOMALY` 불변)
- 위험도: ML은 단계 정의가 없다 [확정 10/22 Q-R4-1·11/02 C17]. T인 ML 결과는 `riskLevel=null`, `riskLevelReason="level_undefined"`, N·U 결과는 둘 다 `null`(9.1 채움 규칙 [제안 D9])
- `modelVersionId`: 사용한 모델 버전 참조. 모델 버전 식별 형식은 [#94]

### 6.1 ML 기여도 `methodResults[ml].attribution` — `baseline-shapley-v1` [확정 11/24 사용자 방향 승인, 결정 A1~A4]

- 무엇: ML 방법이 이상(T)으로 판정한 행에서, 학습 기준값 대비 각 변수(묶음)가 원점수를 이상 쪽으로 민 양(정확 Shapley). 저장값만으로 화면·설명이 문장을 만든다. **기여도는 모델이 점수를 매긴 방식에 대한 분석이며 실제 장애 원인이 아니다**
- 계산 위치·시점 [코드 `detector/attribution.py`, `attempt_v04.prepare_attempt`]
  - `judge_row` 뒤·`heartbeat.lost` 확인 뒤, `_telemetry`·`build_evidence` 앞. 단건·묶음 저장 공통. 비교 평가(`judge_row`만 쓰는 경로)와 v03(`computation.compute`)은 계산하지 않는다
  - **방법 기한(`deadlineMs`) 밖**, 호출 스레드에서 실행. 방법 `elapsedMs`·`composite.firstAnomalyElapsedMs`·중간 판정 기록 payload는 바뀌지 않는다(payload에는 `attribution`이 없음)
  - **판정 불변**: `status`·`anomalous`·`score`·`scoreDetail`·`categoryResults`·`composite`·판정 행 열을 바꾸지 않는다. 계산·무결성 확인·직렬화 확인을 한 보호 구간에서 하고 모든 예외는 `attribution.status=failed`로 흡수(시도 계속)
  - 입력: `_run_model`이 기한 안에서 검증한 모델 참조를 측정값 `reference`로 더하고(채택 규칙은 `features`와 같음 — 기한 초과면 함께 버림), 기여도는 그 참조·변수값·context만 쓴다. 새 DB 읽기·새 산출물·산출물 hash 재계산 없음
  - 소요는 `attribution.computeMs`에만 기록(telemetry durations 키 추가 없음). `totalMs`·detector 단계 측정·원천 → 판정 지연(18절)에는 그대로 포함된다
- 계산 방법
  1. 기준값 m = fit 산출물 RobustScaler `center_`(변수 단위) = `train_iforest`의 fit 분할(라벨 anomaly·결측 행 제외 → 분할 시드로 섞음 → 판정선 보정 행 제외) 열별 중앙값. `baselineKind: "train_median_robust_scaler_center"`
  2. 참가자 g개(아래 묶음 규칙). 연합 S마다 S의 변수는 실제값 x, 나머지는 m인 벡터. 행 순서 = 비트마스크 오름차순(비트 i = 참가자 i). 2^g행을 **한 번에** 같은 scaler·forest로 점수(`-score_samples`) → v(S)
  3. 방향 정규화: s = 점수(`higher_is_anomaly`) 또는 −점수(`lower_is_anomaly`), 판정선도 같게. φ_i = Σ_{S∌i} |S|!(g−|S|−1)!/g! · (s(S∪{i}) − s(S)), 합은 마스크 오름차순 `math.fsum`, 가중치는 정수 계승 → float 1회 나눗셈
  4. 무결성(둘 다 통과해야 `succeeded`): ① 재현 — |v(전체) − 방법 결과 `score`| ≤ tol, 아니면 `score_not_reproduced` ② 효율성 — |Σφ − (s(전체) − s(∅))| ≤ tol, 아니면 `efficiency_mismatch`. tol = max(1e-9, 1e-9·|score|)
  5. 반사실: 이미 계산한 v(전체 − 상위 k개)를 다시 쓴다(추가 점수 계산 없음). 판정선 비교는 `ml_method_result`와 같은 식(방향 포함)
  - 모델 어댑터 조건(`model_adapters.md`): 기준값 벡터·종류(`attribution_baseline`)와 행렬 점수 함수(`score_iforest_batch`). scaler 변환 뒤 기준값은 0벡터라 연합을 변환 공간에서 만들어도 같다(시험으로 확인)
- 참가자 묶음 `source-field-union-v1` [결정 A4: 식 기준 묶음만]
  - ① 원천 키 표기 `P.<관측 키>`: `field`는 그 키, `derived` 열 `TOTAL_COUNT` → `P.total_count`, `START_TIME`·`END_TIME` → `P.start_time_raw`·`P.end_time_raw`(`derived_expression.FIELDS`)
  - ② 원천 집합: `field` → {그 키}. `derived` → AST의 **모든 `column` 잎**(연산자 종류와 무관), `literal`은 원천 없음. `add`·`subtract`·`ratio` → 양쪽 합집합. `group_centered` → `value`의 원천, `group_median` → 원천 없음. 그룹 키(`groupBy`)는 값이 아니라 조건이라 **원천이 아니다**
  - ③ 원천 집합이 겹치는 변수끼리 union-find로 한 참가자. 원천이 빈 변수는 단독
  - ④ 참가자 순서 = 구성원 중 가장 앞 `featureNames` 위치, 구성원도 `featureNames` 순. `playerId` = 단독이면 변수 이름, 묶음이면 `group:<첫 구성원 이름>`
  - 같은 정의 = 같은 묶음(결정적). 묶으면 정의상 함께 움직이는 값을 따로 바꾸는 벡터가 줄지만 묶음 안 구성원별 몫은 나누지 않는다(화면이 구성원별 실제값 대 기준값을 함께 보임). 묶음 기준값(열별 중앙값 조합)이 서로 맞는 값이라는 보장은 없다. 데이터 의미로만 엮인 변수(예 성공 수와 전체 수의 합 관계)는 묶지 않는다
- 저장 형식 — ML 방법 결과 항목의 추가 키 `attribution`(**모든 ML 결과에 둠**, 결정 A1). 기존 키 의미·값 불변, `schemaVersion` 4 유지

| 키 | 형식 | 뜻 |
|---|---|---|
| `version` | `"baseline-shapley-v1"` | 계산 방법 버전 |
| `status` | `succeeded` / `skipped` / `failed` | |
| `reason` | 문자열 | `skipped`일 때만: `not_anomalous`(succeeded·N) · `method_unresolved`(not_ready·failed) · `too_many_players`(참가자 > 12, 결정 A2) · `baseline_unavailable`(학습 중앙값 없음) |
| `failureCode` | 문자열 | `failed`일 때만: `reference_unavailable` · `score_not_reproduced` · `efficiency_mismatch` · `invalid_score` · `non_finite_value` · `size_exceeded` · `exception`. 방법 `failureCode`(11.6)와 별개 목록 |
| `baselineKind` | `"train_median_robust_scaler_center"` | 기준값 종류 |
| `grouping` | `"source-field-union-v1"` | 묶음 규칙 |
| `scoreActual`, `scoreBaseline` | number | v(전체) = f(x), v(∅) = f(m)(원래 방향) |
| `threshold`, `direction` | 문자열, 문자열 | `scoreDetail` 복사 |
| `baselineWarning` | bool | f(m)도 판정선을 넘음(비율 해석 주의) |
| `efficiencyError` | number | Σφ − (s(x) − s(m)) |
| `players[]` | 배열(≤ 12) | `{playerId, features[], actual{이름: 문자열}, baseline{이름: number}, scaleIsUnit{이름: bool}, phi, share, thresholdGapShare}` |
| `players[].actual` | 객체 | 변수값 문자열(`calculate_features`/`transform`이 낸 Decimal 표기, 지수 표기 가능) |
| `players[].baseline` | 객체 | 구성원별 `center_` 값 |
| `players[].scaleIsUnit` | 객체 | 구성원별 RobustScaler `scale_ == 1.0`(IQR 0이라 1로 둔 경우 포함). 화면 `평소 값과 다름` 규칙용 |
| `players[].phi` | number | s 기준 기여(이상 쪽 양수) |
| `players[].share` | number 또는 `null` | φ / (s(x) − s(m)). 분모 ≤ tol이면 `null`. 음수 φ가 있으면 다른 참가자의 share 합이 1을 넘을 수 있음 |
| `players[].thresholdGapShare` | number 또는 `null` | φ / (s(판정선) − s(m)). 분모 ≤ tol이면 `null`(기준값이 판정선을 넘는 경우 포함) |
| `topK[]` | `playerId` 배열(0~3) | φ > tol인 참가자, (−φ, 참가자 순서) 정렬 |
| `counterfactual[]` | 배열(= `topK` 길이) | k번째 = `{replaced: topK[:k], scoreAfter, warningAfterReplacement}` |
| `clearedAtK` | 정수 또는 `null` | `warningAfterReplacement=false`가 처음 되는 k |
| `pins` | 객체 | 추적용 기록(비교 검사 아님): `{modelArtifactHash, fitArtifactHash, featureNamesHash}` = 기한 안에서 검증한 산출물 `content_hash` 2개와 `featureNames` JSON(구분자 `,`·`:`) SHA-256 |
| `computeMs` | number | 측정값(결정성 비교 제외) |

- `skipped` = `{version, status, reason}`만. `failed` = `{version, status, failureCode, computeMs}`만. 키 없음 = 이 기능 이전 판정(화면 `기여도 미계산`)
- 숫자: 점수·φ·비율·기준값·`computeMs`는 JSON number(반올림 없이 float 그대로), 판정선·실제값은 문자열
- 직렬화(판정 불변 보장): 보호 구간 안에서 모든 값을 Python 기본형(유한한 `float`, numpy 값 금지)으로 바꾸고 `json.dumps(attribution, allow_nan=False, ensure_ascii=False, separators=(',',':'))`의 UTF-8 바이트가 **16,384B** 이하일 때만 붙인다. NaN·Infinity면 `non_finite_value`, 초과면 `size_exceeded`. 판정 행 evidence 직렬화(보호 구간 밖)에서 jsonb 거절로 판정을 잃지 않게 하려는 것이다
- 상한: 참가자 g ≤ 12(연합 4,096행), 변수 수가 아니라 묶은 뒤 참가자 수 기준. 최악 크기는 변수 32개·참가자 12개에서 약 13KB, 6변수(참가자 4개)에서 약 2.2KB
- 결정성: 같은 산출물 + 같은 변수 정의 + 같은 실제값 → `computeMs`를 뺀 정규 JSON(`sort_keys=True`, 구분자 `,`·`:`)이 바이트 단위로 같다(jsonb는 키 순서를 바꾸므로 정규 JSON으로 비교)
- 결측: ML은 변수 하나라도 없으면 이미 `not_ready`/`feature_unavailable`이라 `method_unresolved`다
- 표시 규칙(판독 쪽 — 화면 `analysis-ui.md`, 설명 `explanation.py`가 저장값만으로 문장을 만든다)
  - 화면 용어 `머신러닝 모델`·`원점수`·`판정선`·`기여도`, 기준값은 `학습 데이터 중앙값`. 방향 낱말은 `direction`으로 고른다(`higher_is_anomaly` 올린/낮아져, `lower_is_anomaly` 내린/높아져)
  - 반올림: 원점수·판정선은 소수 셋째 자리. 단 셋째 자리에서 원점수 또는 반사실 점수가 판정선과 같은 글자가 되면 같은 글자가 아니게 될 때까지 자릿수를 늘린다(최대 여섯째 자리). 비율은 정수 %(half-up)
  - 양수 기여 참가자가 하나뿐(`topK` 길이 1)이면 `… 변수는 {top1}뿐입니다.`로 쓰고 `100%` 비율 문장을 만들지 않는다
  - 음수 φ가 있으면 그 변수는 원점수를 정상 쪽으로 움직였다고 쓰고, 그래서 다른 변수 비율 합이 100%를 넘을 수 있다고 밝힌다(보정하지 않음)
  - 음수·동률 판단 기준: tol은 무결성 확인·`topK`와 같은 값으로, tol = max(1e-9, 1e-9·|score|)이고 score는 같은 ML 방법 결과의 `score`다(재현 확인으로 `scoreActual`과 tol 안에서 같다). φ < −tol이면 음수, |φ| ≤ tol이면 0(기여 없음), 두 φ의 차가 tol 이하이면 동률로 본다. 동률이어도 순서는 새로 정하지 않고 저장된 `topK`·`players[]` 순서를 따른다
  - 이름표(`evidence-template-v2`부터 — v3·v4 그대로, 한국어(원본 열 이름) 병기): total_count `처리량(TOTAL_COUNT)`, success_count `성공 건수(SUCCESS_COUNT)`, error_count `오류 건수(ERROR_COUNT)`, retry_count `재시도 횟수(RETRY_COUNT)`, error_ratio `오류 비율`, elapsed_ms `처리 시간`(ms). 한 줄 요약은 괄호 없이 한국어만(`처리량`·`성공 건수`·`오류 건수`·`재시도 횟수`). 처리 상태 코드는 `코드(뜻)`(`S(성공)`·`F(실패)`·`P(처리중)`·`N(미처리)`·`H(부분성공)`·`Z(데이터없음)`, 목록 밖 코드는 코드만). 앞의 건수 계열 4개는 단위가 확인되지 않아 값이 함께 나오는 곳(반사실·묶음 괄호·표)에서만 `단위 미확인`을 원본 열 이름 괄호 안에 붙이고(`오류 건수(ERROR_COUNT, 단위 미확인)`, 괄호를 겹치지 않음) 요약 문장은 이름만 쓴다(AI 판정 근거 요약 표는 덧말 대신 칸 툴팁, analysis-ui.md). 이름 안의 `건수` 낱말은 쓰고(v2에서 금지어 `건` 해제), 숫자 뒤 단위 `건`(`3건`)·`총 건수`·`오류율`·`재시도 수` 낱말은 쓰지 않는다. 이름표 목록 관리는 백엔드 문장 틀 `evidenceSummaryTemplates.ts`
  - 이름표·상태 표기·방법 이름을 바꾸면 다듬기 확인 워커 `worker/evidence_polish.py`의 `LABELS`(가림 이름표)도 같이 맞추고 `evidence-polish` 버전을 올린다(안 맞추면 바뀐 이름이 라틴 식별자로 가려져 확인 결과가 달라진다)
  - `scaleIsUnit=true` 구성원은 기준값 숫자를 쓰지 않는다: 요약 `{이름} 평소 값과 다름 {share}%`, 표·묶음 괄호는 실제값 그대로 두고 `중앙값 {baseline}` 자리에 `평소 값과 다름`, 반사실은 단독 참가자면 `{top1}만 학습 데이터 중앙값으로 바꾸면 …`(`({baseline})` 생략), 묶음이면 `true`인 구성원만 `평소 값과 다름`. 키 없는 기록은 미적용
  - 예(설명용 수치, 참가자 3개·`scaleIsUnit` 모두 false): `머신러닝 모델 원점수(값 0.710, 판정선 0.620)를 이상 쪽으로 올린 변수는 오류 건수(ERROR_COUNT) 56%, 처리 시간 39%, 처리량(TOTAL_COUNT) 5% 순입니다.` / `오류 건수(ERROR_COUNT, 단위 미확인)만 학습 데이터 중앙값(0)으로 바꾸면 원점수가 판정선보다 낮아져(값 0.510) 머신러닝 모델 기준으로는 이상으로 보지 않았을 것입니다.` — 이 수치(φ 0.175·0.120·0.015, 반사실 0.51)는 단위 시험 `test_ml_attribution`의 계산 예시와 같다
  - 묶음은 구성원별 실제값 대 기준값을 함께 보이고 `같은 원천 값을 쓰는 변수라 한 묶음으로 계산했습니다.`를 붙인다. `baselineWarning`이면 비율 해석 주의 문장을 붙인다
  - 한계 문장(항상): `기여도는 모델이 점수를 매긴 방식에 대한 분석이며 실제 장애 원인이 아닙니다. 원인은 원본 로그로 확인하세요.`
  - 상태: 키 없음 `기여도 미계산` · `skipped` `기여도 계산 안 함` · `failed` `기여도 계산 실패`. 판정 상세 ML 행에만 보인다(결정 A3, 목록 화면 제외)

## 7. `detectionPolicy` v2와 조합 규칙

### 7.1 형태 [객체 형태 확정 10/21 C9, `k`의 대분류 키 확정 11/03 U1]

```json
{"version": 2, "policyKey": "category-k-of-n-or-v1", "k": {"hard": 1, "soft": 1, "ml": 1}, "deadlineMs": 3000}
```

| 키 | 규칙 |
|---|---|
| `version` | 정수 2 |
| `policyKey` | 내장 정책 이름. 현재 1개: `category-k-of-n-or-v1`(7.3 규칙) [이름 확정 11/03 U10] |
| `k` | 정확히 `hard`·`soft`·`ml` 세 키, 값은 정수 |
| `deadlineMs` | 정수 100~30000. 기존 v1 `deadlineMs` 규칙 승계(`policy.py:33`) |

- 이전 계약 초안의 `k: {hr, sr, ml}`(#94 병합 전 판본의 #74 초안 — `detection-config-version.md` configuration_spec v3 예시·`detectionPolicy` 행·(B) 조합 저장 예시, `config-comparison-evaluation.md` 결과 예시)는 이 형태로 대체한다. #94 병합으로 dev 계약의 예시는 모두 `{hard, soft, ml}`이다. v2 객체는 아직 코드·DB 어디에도 저장된 적이 없다(검색 결과 계약 문서에만 존재)
- 저장 위치 [확정 11/03 U11 — #94 Q-M2 확정의 귀결]: **운영 설정 전역 값**(모델 버전 spec이 아님, 모델 단위(C20)와 무관), 버전 없이 저장 즉시 적용하고 리비전 이력을 남김. 저장된 행이 없는 상태가 **리비전 0 = 내장 기본 정책** `{"version": 2, "policyKey": "category-k-of-n-or-v1", "k": {"hard": 1, "soft": 1, "ml": 1}, "deadlineMs": 3000}`(시드 없음), 첫 저장이 리비전 1. 저장 형식·리비전·조회·저장 API(`GET/PUT /api/detection-policy`)는 [#94 `model-version.md` "운영 설정 — `detectionPolicy` 전역 값" 절]. 화면에는 노출하지 않는다(C23)
- Detector는 그 판정에 쓴 정책 객체를 evidence `detectionPolicy`에 그대로 복사하고, 정책 리비전을 `detectionPolicyRevision`(정수, 기본 정책이면 0)에 기록한다 [제안 D11, U11]

### 7.2 v1·v2 구분 [확정 10/21 C9·C10, `version: 1` 처리는 확정 11/03 U12]

- **운영 설정에는 v2만 저장한다** [#94 `model-version.md` 운영 설정 절·U11 귀결]: 운영 설정 `detectionPolicy`(7.1, `PUT /api/detection-policy`)에 저장할 수 있는 값은 `version: 2` 객체뿐이다. 키 없음(legacy)·v1 형식(`{mode, deadlineMs, combination}`)·`version: 1`은 운영 설정 저장에서 400 `invalid_detection_policy`(7.4 첫 행 — 키 집합이 `{version, policyKey, k, deadlineMs}`가 아님). 아래 표의 legacy·v1 해석은 schemaVersion 1·2 구성 spec 판독과 v1 형식 train 요청에만 쓴다

| `detectionPolicy` 값(v1·v2 구성 spec, v1 형식 train 요청, 운영 설정) | 해석 |
|---|---|
| 키 없음 | legacy: `parallel / 3000 / any_anomaly`로 읽음(`policy.py:26-29`). schemaVersion 1·2 구성에만 허용(운영 설정에서는 400) |
| `version` 키 없음 | v1: 키 집합이 정확히 `{mode, deadlineMs, combination}`(`policy.py:30-37`). schemaVersion 1·2 구성·v1 형식 train 요청에만 허용(운영 설정에서는 400) |
| `version: 1` | 400 `invalid_detection_policy` — v1은 `version` 키가 없을 때만 인정 [확정 11/03 U12]. `version`은 v2 키라 C10 혼용 금지와도 맞고, 현행 `policy.py:30`도 키 집합 불일치로 거부 |
| `version: 2` | v2: 7.1 형태 |
| v1 키(`mode`·`combination`)와 v2 키(`version`·`policyKey`·`k`) 혼용 | 400 `invalid_detection_policy` |
| 그 밖의 `version` 값 | 400 `invalid_detection_policy`(7.4) |
| configuration_spec **schemaVersion 3**(모델 버전) | spec에 `detectionPolicy` 키가 **없어야 함** — 있으면 400 `invalid_configuration_request`(#94 `model-version.md` "configuration_spec schemaVersion 3" 절). v2 정책은 운영 설정에서 읽음(7.1, U11). v3 train 요청에 `detectionPolicy`가 있으면 400 `invalid_detection_policy`(같은 문서 "(A) 학습" 절) |

- "`version`이 없거나 1이면 v1" 문장은 10/21 결정 기록에는 없고 #74 계약 초안(#94 병합 전 판본 `detection-config-version.md` configuration_spec v3 표의 `detectionPolicy` 행)의 [확정 10/21] 표기 안에만 있었다. 이 문장은 `{"version": 1, "mode": …}` 입력에서 혼용 금지(C10)와 충돌한다 → "`version` 키 없음"만 v1로 정리 [확정 11/03 U12]. #94는 같은 내용을 dev `model-version.md` "configuration_spec schemaVersion 3" 절의 `detectionPolicy` 행에 반영했다(그 행의 "#92 U12 결정 대기" 표기는 #106에서 해소, 16절)

- v1·legacy 판정은 현행 계산(`policy.py:74-80`) 그대로 둔다. 이 문서의 v2 규칙은 v2 정책 판정에만 적용한다
- 판독기 fail-closed: v2를 모르는 판독기는 조용히 기본값으로 읽지 말고 실패해야 한다. 현행 worker는 키 집합 불일치로 자동 실패(`policy.py:30-31`)하지만 TS는 `detectionPolicy?.mode ?? 'parallel'`로 조용히 오해석한다(`configRoutes.ts:107`) → 15절 충돌

### 7.3 조합 규칙 `category-k-of-n-or-v1` [확정 10/21 C8. 대분류 분리는 11/02 C1, 키 이름은 11/03 U1]

- 입력: 활성 방법마다 T/N/U. 비활성 방법은 계산에서 제외
- 1단계 — 대분류 c(활성 방법 n_c개, 기준 k_c)
  - n_c = 0 → 대분류 비활성(`skipped`), 2단계에서 제외
  - T 수 ≥ k_c → T
  - 그 외 대분류 방법이 **모두 succeeded** → N
  - 그 외 → U
- 2단계 — 종합(활성 대분류만): 하나라도 T → `anomalous=true` / 모두 N → `false` / 그 외 `null`
- 정상(`false`)은 활성 방법이 **모두 succeeded**일 때만. "남은 방법이 모두 T여도 k에 못 미침" 같은 조기 정상은 쓰지 않는다
- k_c = 1이면 1단계는 Kleene OR과 같다
- 판정 status(방법 단위) [확정 10/21 결정 D4-1]
  - `complete`: 활성 방법 전부 succeeded
  - `partial`: complete 아님, 그리고 succeeded 방법 또는 종합 `anomalous=true`가 있음
  - `unavailable`: 그 외
- 대분류 status 매핑 [제안 D2 — 10/21 결정 D4-3 파생 제안]: 방법 0개 → `skipped` / 전부 succeeded → `succeeded` / failed 1개 이상 → `failed` / 그 외 → `not_ready`
- 파생 `requestedMode` [확정 10/21 결정 D7 규칙, 대분류 이름 교체]: 활성 ML 0개 → `rule_only` / 활성 hard·soft 0개 → `ml_only` / 그 외 `parallel`. 저장 입력이 아니라 표시값

### 7.4 검증 [규칙 확정 10/21 C8, 코드 이름 확정 11/03 U10]

| 검사 | 오류 |
|---|---|
| 객체가 아님, 키 집합 ≠ `{version, policyKey, k, deadlineMs}`, `version ≠ 2`, `deadlineMs` 범위 밖, `k` 키 집합 ≠ `{hard, soft, ml}`, `k` 값이 정수 아님 | 400 `invalid_detection_policy` |
| `policyKey`가 내장 목록에 없음 | 422 `unsupported_detection_policy` |
| 활성 방법 0개(n_hard + n_soft + n_ml = 0; [확정 11/28 C31] n_ml은 행 틀 모델 수 — 6절) | 422 `detection_methods_empty` |
| 1차 구현 [확정 11/03 U4]: 정책 저장에서 `k.hard`·`k.soft`·`k.ml` 중 하나라도 1이 아님 — 그 대분류의 현재 n과 무관하게(n = 0인 대분류 포함) 세 값 모두 검사 | 422 `combination_k_out_of_range:<category>` |
| 활성 대분류(n_c ≥ 1)에서 k_c < 1 또는 k_c > n_c | 422 `combination_k_out_of_range:<category>` |

- **n = 0 대분류의 k 처리**(U4 적용 상태)
  - 정책 저장: U4의 "모두 1" 검사는 n과 무관하게 세 값 전부에 적용한다. n = 0인 대분류도 k = 1이어야 저장된다. 그래야 나중에 룰 세트 저장이나 활성화로 그 대분류가 켜져도 k > n이 생기지 않는다
  - k > n 검사(표 마지막 행)와 판정 계산(7.3): n_c = 0인 대분류(비활성)의 k_c는 **검사하지 않고 무시**한다(그 대분류는 `skipped`). U4의 "n = 0인 대분류의 k는 무시"는 이 뜻이다. #94 Q-M8의 "`n_ml = 0`이면 `k.ml` 값과 무관하게 허용"도 k > n 검사에 대한 문장이며, U4 적용 상태에서는 그보다 앞서 "모두 1" 검사가 걸린다. `model-version.md`의 해당 문구는 #106에서 이 뜻으로 정정됐다(16절)

- 검증 위치 [규칙 확정 10/21 C8, 검증 위치는 #94와 합의 11/02]
  - `detection_methods_empty`: **저장 경로와 관계없이** 저장 결과 상태가 "켜진 하드룰 0 + 켜진 소프트룰 0 + 활성 모델 0"이 되면 거절한다([확정 11/28 C31] "활성 모델 0" = **행 틀** 활성 모델 0, 곧 행 판정 방법 0개. 시계열 모델만 있고 켜진 룰이 0개여도 거절). 대상 경로는 룰 세트 저장(되돌리기 포함), 모델 운영에서 빼기(`retire`), 활성 집합 교체(`replace`)·복원(`restore`) [#94 `rule-set.md` 저장 절 검증 표, `model-version.md` 활성 집합 절 공통 검사]
  - k > n은 **min(k, n)으로 바꿔 평가하지 않는다**(사용자가 정한 k의 의미가 조용히 바뀌므로)
  - **1차 구현 [확정 11/03 U4]**: 정책 저장에서 k가 모두 1이 아니면 422(위 표). 그러면 룰 세트 저장·retire·활성 집합 변경으로는 k > n이 생길 수 없다(k = 1 ≤ n, 또는 n = 0이면 비활성). 이 경로들은 `detection_methods_empty`만 검사하면 된다
  - **U4를 나중에 완화해 k ≥ 2를 허용할 때만**(사용자 재결정 필요) 저장 시 양방향 검증이 필요하다
    - 정책 저장: `k.<대분류>` > 그 대분류의 현재 n이고 n ≥ 1이면 거절(`combination_k_out_of_range:<category>`)
    - 룰 세트 저장·활성 집합 변경: 저장 결과 n이 k 미만이 되면 거절(n = 0이 되는 경우는 제외 — 비활성). 활성 집합 쪽(`k.ml`)은 #94 Q-M8에 이미 있고, 룰 세트 쪽(`k.hard`·`k.soft`)은 그때 #94에 요청(16절 조건부 요청)
  - **교차 저장 직렬화** [저장 구현 소유는 #94 계약·API, Detector 요구]: `detection_methods_empty`(룰 세트 + 활성 집합)와 k > n(정책 + 룰 세트·활성 집합)은 저장소 두 곳 이상을 함께 보는 검사다. 룰 세트 저장·활성 집합 변경·정책 저장이 겹치면 각자는 통과해도 합친 결과가 위반일 수 있다(예: 마지막 켜진 룰을 끄는 저장과 마지막 활성 모델을 빼는 `retire`가 동시에 통과). 따라서 세 저장은 하나의 잠금으로 직렬화해, 뒤 저장이 앞 저장의 확정 결과를 읽고 검사해야 한다. 잠금 방식(공통 advisory lock, 운영 상태 행 `FOR UPDATE` 등)과 구현은 #94·API 소유다. 아래 실행 시점 fail-closed는 직렬화가 빠졌을 때의 마지막 방어다
  - 실행 시점(Detector 시도 시작): 고정한 세 리비전(룰 세트·활성 집합·정책)으로 n_c를 다시 센다
    - 활성 방법이 0개(n_hard + n_soft + n_ml = 0)면 판정 행 없이 **시도 실패**(fail-closed). 빈 판정이나 정상 판정으로 대신하지 않는다
    - n_c ≥ 1인데 k_c < 1이거나 k_c > n_c면 판정 행 없이 시도 실패(fail-closed, 저장 경합 방어. k_c < 1은 [#112 정정 11/04])
    - n_c = 0이면 그 대분류는 `skipped`
    - 어느 경우에도 정상을 가장하지 않는다. 시도 실패 뒤에는 작업 재시도(2절 '시도', 최대 3회)를 따르고, 모든 시도가 실패하면 작업이 판정 없이 실패한다(지표에서는 `run_jobs` failed로 따로 셈, 11.6)

## 8. 판정 등급 — 이상 / 이상 징후 [확정 11/02 C7, 키 이름 확정 11/03 U10]

| 조건(v2 정책, 같은 시점의 결과) | `grade` | 화면 |
|---|---|---|
| `categoryResults.hard`가 T | `anomaly` | 이상 |
| 종합 `anomalous=true`이고 hard가 T 아님(soft·ml만 T) | `anomaly_sign` | 이상 징후 |
| 종합 `anomalous=false` | `normal` | 정상 |
| 종합 `anomalous=null` | `undetermined` | 정상 여부 미확인 |

- k.hard = 1(U4)이면 "하드룰 T가 하나라도 있으면 이상"과 같다
- hard가 U여도 soft·ml이 T면 `anomaly_sign`이다(hard U가 이상 징후를 막지 않음) [확정 11/03 U8]
- 같은 시도 안에서 등급은 `anomaly_sign` → `anomaly`로만 바뀔 수 있다(T 방법이 늘기만 하므로). `anomaly`가 `anomaly_sign`으로 내려가는 일은 없다
- 등급과 status는 별개 축이다: 예 `partial` + `anomaly`(상태 F, ML 기한 초과)
- 등급과 위험도는 별개 축이다: 예 위험 단계 소프트룰만 T면 `anomaly_sign` + 위험. 화면은 둘을 함께 보여야 한다
- 등급은 Detector가 계산해 저장하고 API·WebUI·알림은 저장값만 쓴다(재계산 없음) [제안 D7]

## 9. 위험도

### 9.1 규칙 [확정 10/22 C14·C15, 11/02 C17]

- 이상(`anomalous=true`)일 때만 단계가 있다 [확정 10/22]. 정상·미확인 판정은 `not_applicable`(단계 `null`) [확정 11/03 U9① — 10/22 제안분]
- 근거 방법 = **T인 대분류 안의 T 방법**. k 미달 대분류의 T 방법은 근거가 아니다 [확정 11/03 U9② — 10/22 제안분]
- 방법별 단계(`riskLevel`)

| 대분류 | `riskLevel` |
|---|---|
| hard | 4.3 하드룰 정의의 `severity`. `byCode`면 `byCode[code]`(T 결과의 결과 코드). 기본 위험. `hard:process-status`는 시도에 고정한 룰 세트의 v2 항목 값을 쓴다(사용자 설정 [확정 11/04 사용자], v2 판별 [제안 D14]). v1 항목과 `methodVersion`이 없는 항목은 내장 기본값, v2 항목의 값 누락은 시도 실패다(10절) |
| soft | 그 규칙의 `severity`(사용자 선택, 5.1 대응) |
| ml | `null`(T일 때 `riskLevelReason="level_undefined"`) |

- 채움 규칙 [제안 D9]: `riskLevel`은 방법 결과가 T일 때만 채운다. N·U 방법은 대분류와 상관없이 `riskLevel=null`, `riskLevelReason=null`. T인데 단계 정의가 없으면(ML) `riskLevel=null`, `riskLevelReason="level_undefined"`

- 종합 `level` = 근거 방법 `riskLevel` 중 최고값(critical > warning > info). 합산·가중·대분류 겹침 승급 없음
- 근거 중 단계 있는 방법이 없으면 `status=unrated`(위험도 미정) [확정 10/22 Q-R4-1]. 일부만 있으면 `level`은 하한이고 단계 없는 근거는 `unratedMethods`에 나열 [확정 11/03 U9③ — 10/22 제안분]
- 같은 시도 안에서 위험도는 같거나 올라가기만 한다. 전제: 단계표 버전과 룰 세트 리비전(소프트룰 `severity`, `hard:process-status`의 코드별 단계 포함)을 **시도 시작 시 고정**(10절)

### 9.2 단계표

- 10/22 확정 구조(내장 목록 버전, 판정마다 기록)를 그대로 쓰고 대분류만 바꾼 새 버전 `method-defined-v2` [이름 확정 11/03 U10]: hard = 하드룰 정의 단계. 단 `hard:process-status`는 룰 세트 v2 항목 값([확정 11/04 사용자], 판별은 D14)이고, v1 항목과 `methodVersion`이 없는 항목은 내장 기본값, v2 항목의 값 누락은 시도 실패다. soft = 규칙 `severity`, ml = 정의 없음
- 계산 정책 이름 `risk-max-v1` [확정 11/03 U10]
- 단계표나 하드룰 내장 단계가 바뀌면 새 버전으로 새 판정부터 적용. 과거 판정은 기록된 버전 그대로. 룰 세트의 코드별 단계가 바뀌면 새 룰 세트 리비전으로 새 시도부터 적용

## 10. 룰 세트 리비전 고정 [확정 11/02 C6]

- 리비전 형식(정수 리비전 + 내용 해시, 리비전마다 룰 전체 스냅샷)과 저장 테이블은 [#94]가 정한다. 이 문서는 evidence 필드와 Detector 동작만 정한다
- 시도 시작 시 **(룰 세트 `revision`·`contentHash`, 활성 집합 리비전, 정책 리비전)을 한 번에 일관되게 읽어 고정**한다 [확정 11/03 U5·U11]. #94는 이를 운영 상태 조회 응답 한 건(`GET /api/operational-state`, 가칭)으로 제공한다(#94 `model-version.md` 활성 집합 절의 "일관 읽기 요구사항"). Detector는 뷰 `ops_operational_state` 한 문장으로 읽는다(`detector/operational_state.py`, #112). v03 작업은 작업 생성 때 고정한 구성을 그대로 쓴다(15절 K16)
- Detector는 **시도 시작 시** 운영 룰 세트의 현재 리비전 1개를 읽고, 그 시도의 모든 하드룰 켜기·끄기, `hard:process-status`의 코드별 단계, 소프트룰 정의·단계를 그 리비전에서 가져온다
- 시도 도중 룰이 저장돼도 그 시도는 시작 리비전을 끝까지 쓴다 [확정 11/02 C6]
- 다음 시도(재시도)는 그 시도 시작 시점의 리비전을 새로 읽는다 [확정 11/03 U5 — C6의 해석, 시도 단위]. 채택하지 않은 대안(기록용): 작업 단위 고정(첫 시도의 리비전을 재시도도 사용) — 리비전을 불변 작업 입력·큐 payload에 고정해야 해 계약 변경이 필요했음
- 판정 행 evidence와 중간 판정 기록 payload에 **매번** 기록

| 필드 | 형식 |
|---|---|
| `ruleSetRevision` | 정수. 단조 증가하는 리비전 번호 [#94] |
| `ruleSetHash` | 문자열. 룰 세트 내용의 SHA-256 `contentHash`를 그대로 복사 — **소문자 16진수 64자, 접두 없음**(`sha256:` 같은 접두 금지) [#94 `rule-set.md` 리비전 형식 절] |

- 운영 룰 세트를 읽지 못하거나 리비전·해시가 서로 맞지 않으면 시도 실패(fail-closed). 빈 룰 세트로 대신하지 않는다. Detector는 그 리비전의 스냅샷을 다시 읽어 `rule_set_content_hash_version`의 규칙으로 hash를 재계산해 대조한다(#112)
- 정책 값은 리비전 0이면 없어야 하고 리비전 1 이상이면 있어야 한다. 어긋나면 시도 실패다 [D23]
- 하드룰 스냅샷 해석 [제안 D14]: Detector는 스냅샷 `hardRules[]`의 `id`·`enabled`를 실행 입력으로 쓰고, 조건·`methodVersion`은 내장 목록(4.3)을 쓴다. 내장 목록에 있는데 스냅샷에 없는 규칙은 꺼짐으로 실행한다(방법 목록에 넣지 않고 n에 세지 않음). 규칙을 추가할 때마다 시스템 리비전을 만들 필요가 없고, 새 규칙이 말없이 켜지지 않으며, 사용자가 켜면 새 리비전으로 추적된다. 스냅샷 `id`가 내장 목록에 없거나 `enabled`가 bool이 아니면 저장 검증을 거치지 않은 비정상이므로 시도 실패다. 스냅샷에 같은 `id`가 두 번 나와도 시도 실패다
- `hard:process-status`의 코드별 단계: 사용자 설정 자체는 [확정 11/04 사용자](C27). 판별과 형식은 [제안 D14]다. 스냅샷 항목의 `methodVersion`이 `process-status-hr-v2`일 때만 `severity.byCode`를 사용자 설정으로 인정한다. v2 항목은 5코드가 모두 있어야 하고 값은 `critical`·`warning`·`info`다. 코드 누락, 모르는 코드 키, 잘못된 단계, 형식 오류는 그 규칙이 꺼져 있어도 시도 실패다. `process-status-hr-v1` 항목과 `methodVersion`이 없는 항목(`methodVersion: null`은 키 없음과 같다)의 `severity`는 그때 내장값의 투영이므로 값과 형식을 보지 않고 내장 기본값(4.3)을 쓴다(예 `015_rule_set_revisions.sql`의 r0). 그 밖의 `methodVersion`은 시도 실패다. 다른 하드룰의 스냅샷 `severity`·`methodVersion` 등 정의 값은 무시한다
- v1·legacy 정책 판정(룰이 구성 버전 `ml_config_rules`에 묶임, `computation.py:38-41`)에는 이 필드가 없다

## 11. evidence `schemaVersion` 4

### 11.1 적용 범위 [제안 D5]

- v2 정책 판정만 v4로 기록한다. v1·legacy 정책 판정은 현행 v3(`detector/runner.py`) 그대로 기록한다. 경로는 작업의 `contract_version`이 정한다: v04 작업 = v2 정책·evidence v4, v03 작업 = v1·legacy·evidence v3(#112)
- v3 키는 v4에서도 유지하고(추가만), 값의 의미도 바꾸지 않는다

### 11.2 예시 — 상태 S, 시작 ≤ 종료(`START_TIME > END_TIME` 아님), 건수 합계 일치, 소프트룰 1개 T(주의), IF 1개 N (r12 켜진 규칙 기준: #94 `rule-set.md` "룰 세트 상태" 절 예시의 r12는 내장 하드룰 4개를 모두 켠 상태)

```json
{
  "schemaVersion": 4,
  "rules": [
    {"ruleKey": "process-status", "version": "process-status-hr-v2", "sourceId": "<source UUID>",
     "observedStatus": "S", "result": "no_hit", "severity": null, "reason": null},
    {"ruleKey": "negative-duration", "version": "negative-duration-v1", "result": "no_hit"},
    {"ruleKey": "success-with-error", "version": "success-with-error-v1", "result": "no_hit"},
    {"ruleKey": "count-conservation", "version": "count-conservation-v1", "result": "no_hit"},
    {"ruleKey": "elapsed_ms-3f9a2c1d", "version": 12, "result": "hit"}
  ],
  "models": [{"modelKey": "iforest", "anomalous": false}],
  "checkers": {
    "hr": {"status": "succeeded", "anomalous": false, "evidence": ["<rules[0]과 같은 객체>"]},
    "sr": {"status": "skipped", "anomalous": null, "evidence": []},
    "ml": {"status": "succeeded", "anomalous": false, "evidence": [{"modelKey": "iforest", "anomalous": false}]}
  },
  "anomalous": true,
  "requestedMode": "parallel",
  "actualPaths": ["rule", "ml"],
  "detectionPolicy": {"version": 2, "policyKey": "category-k-of-n-or-v1", "k": {"hard": 1, "soft": 1, "ml": 1}, "deadlineMs": 3000},
  "detectionPolicyRevision": 0,
  "activeModelSetRevision": 3,
  "ruleSeverities": ["warning"],
  "ruleSetRevision": 12,
  "ruleSetHash": "<소문자 hex 64자>",
  "methodResults": [
    {"methodId": "hard:process-status", "category": "hard", "methodVersion": "process-status-hr-v2",
     "status": "succeeded", "anomalous": false, "code": null, "severity": null,
     "riskLevel": null, "riskLevelReason": null, "cause": null, "failureCode": null, "elapsedMs": 9.1,
     "evidence": [{"observedStatus": "S", "result": "no_hit"}]},
    {"methodId": "hard:negative-duration", "category": "hard", "methodVersion": "negative-duration-v1",
     "status": "succeeded", "anomalous": false, "code": null, "severity": null,
     "riskLevel": null, "riskLevelReason": null, "cause": null, "failureCode": null, "elapsedMs": 9.2,
     "evidence": [{"result": "no_hit"}]},
    {"methodId": "hard:success-with-error", "category": "hard", "methodVersion": "success-with-error-v1",
     "status": "succeeded", "anomalous": false, "code": null, "severity": null,
     "riskLevel": null, "riskLevelReason": null, "cause": null, "failureCode": null, "elapsedMs": 9.2,
     "evidence": [{"result": "no_hit"}]},
    {"methodId": "hard:count-conservation", "category": "hard", "methodVersion": "count-conservation-v1",
     "status": "succeeded", "anomalous": false, "code": null, "severity": null,
     "riskLevel": null, "riskLevelReason": null, "cause": null, "failureCode": null, "elapsedMs": 9.2,
     "evidence": [{"result": "no_hit"}]},
    {"methodId": "soft:elapsed_ms-3f9a2c1d", "category": "soft", "methodVersion": "soft-threshold-v1",
     "status": "succeeded", "anomalous": true, "code": "SOFT_ELAPSED_MS_3F9A2C1D", "severity": "warning",
     "riskLevel": "warning", "riskLevelReason": null, "cause": null, "failureCode": null, "elapsedMs": 9.3,
     "condition": {"field": "elapsed_ms", "operator": "gt", "threshold": "5000", "unit": "ms"},
     "observedValue": "8120", "evidence": []},
    {"methodId": "ml:iforest", "category": "ml", "methodVersion": "process-iforest-v1", "modelVersionId": "<#94 모델 버전 ID>",
     "status": "succeeded", "anomalous": false, "code": null, "severity": null,
     "riskLevel": null, "riskLevelReason": null, "cause": null, "failureCode": null, "elapsedMs": 21.7,
     "score": 0.53,
     "scoreDetail": {"raw": 0.53, "threshold": "0.61", "direction": "higher_is_anomaly",
                     "thresholdPolicy": "train-internal-p99-v1",
                     "normalized": {"kind": "threshold_ratio", "value": 0.869}},
     "attribution": {"version": "baseline-shapley-v1", "status": "skipped", "reason": "not_anomalous"},
     "evidence": []}
  ],
  "categoryResults": {
    "hard": {"n": 4, "k": 1, "result": "normal", "status": "succeeded", "anomalous": false},
    "soft": {"n": 1, "k": 1, "result": "anomalous", "status": "succeeded", "anomalous": true},
    "ml": {"n": 1, "k": 1, "result": "normal", "status": "succeeded", "anomalous": false}
  },
  "composite": {
    "policy": {"version": 2, "policyKey": "category-k-of-n-or-v1", "k": {"hard": 1, "soft": 1, "ml": 1}},
    "status": "complete",
    "anomalous": true,
    "grade": "anomaly_sign",
    "basisMethods": ["soft:elapsed_ms-3f9a2c1d"],
    "firstAnomalyElapsedMs": 9.3,
    "risk": {"policy": "risk-max-v1", "levelTable": "method-defined-v2", "status": "rated",
             "level": "warning", "determinedBy": ["soft:elapsed_ms-3f9a2c1d"], "unratedMethods": []}
  },
  "outcomes": {"classificationVersion": "detector-outcomes-v1"},
  "telemetry": {"...": "현행 그대로"},
  "statusRulePolicy": {"version": "process-status-hr-v2", "sourceId": "<source UUID>",
                       "mapping": {"S": "no_hit", "F": "critical", "P": "warning", "N": "info", "H": "info", "Z": "warning"}},
  "observation": {"id": "<UUID>", "revisionNo": 1, "inputAsOf": "<UTC>"},
  "inputManifestHash": "<hash>"
}
```

- 예시의 `elapsedMs`는 기한 기준점(`runner.py:29`, 작업 claim·DB 읽기 이전)부터 재므로 수 ms 이상이 정상이다. `firstAnomalyElapsedMs`(9.3)는 종합을 처음 이상으로 만든 소프트룰의 `elapsedMs`와 같다
- 예시의 `scoreDetail.normalized.value`(0.869)는 읽기 쉽게 반올림해 적은 표시다. 실제 기록값은 6절 식의 계산값 그대로이며 반올림하지 않는다 [#112 정정 11/04]

### 11.3 v3에서 유지하는 키 — 의미 불변

| 키 | v4 값 | 근거 |
|---|---|---|
| `rules` | 켜진 하드룰 전부 + 소프트룰을 `methodResults` 순서로. 하드룰·소프트룰 항목 `result` ∈ `hit` / `no_hit` / `unavailable` / `not_applicable`(조건 평가 생략 — 예 `hard:negative-duration`의 END_TIME 없음, END_TIME 없는 상태 N, 소프트룰 `elapsed_ms`의 END_TIME 누락. v3에 없던 값이며 집계에서는 정상(N)으로 셈). 상태 규칙은 현행 형태(`status_rule.py:24-27`), 다른 하드룰(예 `negative-duration`)은 `{ruleKey: <key>, version: <methodVersion>, result}`, 소프트룰은 `{ruleKey: <key>, version: ruleSetRevision, result}` [이름 확정 11/03 U10, 하드룰 포함 여부 제안 D9]. `reason` 키 적용 범위는 표 아래 | LLM 설명이 저장 evidence를 고정 근거로 씀(`pipeline.md` "판정·SSE·설명" 절 설명 문단). 설명 입력 키는 `rules`·`models`(10/21 결정 R8) |
| `models` | `{modelKey, anomalous}` 형태 유지, 활성 ML마다 1개 | 같음 |
| `checkers.hr` | **상태 규칙(`hard:process-status`)만** — v3 의미 그대로. 상태 규칙을 끈 경우 `{status: "skipped", anomalous: null, evidence: []}`(v3는 같은 경우 rule 경로가 돌면 `not_ready` + `status_policy_unavailable`(`status_rule.py:11-12`), 돌지 않으면 rule 경로 상태 + `status_rule_result_unavailable`(`computation.py:144-146`)) [제안 D2] | 교차표·운영 보고(`operationalReport.ts:110-118`)가 이 키를 읽음 |
| `checkers.sr` | v2에서는 항상 `skipped`(SR 없음) | 운영 보고의 `sr_experiment_pending` 집계(`operationalReport.ts:110`)는 v3 행에서만 늘어남 |
| `checkers.ml` | ML 대분류 결과(`categoryResults.ml`과 같은 status·anomalous) | |
| `anomalous` | `composite.anomalous`와 같은 값 | |
| `requestedMode` | 7.3 파생값 | 계측 concurrency(`runner.py:86`) |
| `actualPaths` | `rule`: hard·soft 중 succeeded 방법이 있음 / `ml`: succeeded ML이 있음 [확정 11/03 U10] | |
| `detectionPolicy` | 시도 시작 시 읽은 v2 객체 그대로 | |
| `ruleSeverities` | T인 소프트룰·하드룰의 `severity`를 `methodResults` 순서로 | v3는 Rule 키와 짝이 없는 hit 순서 목록(`computation.py:99-100`) — 방법별 값은 `methodResults[].severity` |
| `statusRulePolicy` | `hard:process-status`가 켜져 있으면 그 판정에 쓴 정책 객체 `{version: process-status-hr-v2, sourceId, mapping}`, 꺼져 있으면 `null`. `mapping`은 시도에 고정한 코드별 단계이고 S는 `no_hit`다. END_TIME 없는 N 예외는 `mapping`에 나타나지 않는다 [제안 D16] | 판독 호환 |
| `telemetry`, `observation`, `inputManifestHash`, `demo`, `input` | 그대로 | `runner.py:90-101` |

- **`rules[].reason` 키 적용 범위** [키 이름·값 확정 11/03 U10]
  - 상태 규칙 항목(`ruleKey: process-status`): v3 형태 그대로 `reason` 키를 항상 두며 의미도 v3 그대로다(`null` 또는 `status_unknown`, `status_rule.py:27`). END_TIME 없는 상태 N은 이상이 아니며(C26) `result: not_applicable`, `severity: null`, `reason: end_time_absent`로 기록한다 [제안 D16]. 기한 초과처럼 상태를 읽기 전에 끝나면 `observedStatus: null`, `result: unavailable`, `severity: null`, `reason: status_unknown`으로 기록한다 [제안 D9, #112 구현 확인 반영 11/04]
  - 그 밖의 하드룰 항목과 소프트룰 항목: `result: not_applicable`일 때**만** `reason`을 둔다. 값은 `end_time_absent`(하드룰 `hard:negative-duration`) 또는 `<원천 열 소문자>_absent`(소프트룰, 5.2). `hit`·`no_hit`·`unavailable`이면 `reason` 키를 두지 않는다(미판정 원인은 `methodResults[].cause`, 11.6)
  - 같은 `reason` 값을 그 방법의 `methodResults[].evidence`에도 둔다
  - #94 비교 평가 `notApplicableReasons`는 `result: not_applicable` 항목의 `reason`만 집계한다. 상태 규칙의 `status_unknown`은 대상이 아니다

### 11.4 새 키

| 키 | 뜻 | 상태 |
|---|---|---|
| `ruleSetRevision`, `ruleSetHash` | 10절 | 기록 의무 [확정 11/02 C6], 이름 [확정 11/03 U10] |
| `detectionPolicyRevision`, `activeModelSetRevision` | 정수. 시도에 고정한 정책 리비전(0 = 내장 기본 정책, 7.1)과 활성 집합 리비전(#94). 정책 값 자체는 `detectionPolicy`에 복사 | [제안 D11, U11] |
| `methodResults[]` | 활성 방법마다 1개. 순서: 하드룰(내장 목록 순 → 관계 규칙 `hard:rel-*` 저장 순 → 프로토콜 `hard:proto-*` 저장 순, 4.4) → 소프트룰(룰 세트 순, v3 `scope`가 판정 PROCESS와 맞는 것만) → ML(활성 집합 순서). 비활성 방법·이 판정에서 고르지 않은 관계·프로토콜 규칙은 넣지 않음 | 방법별 결과 포함 [확정 10/21 Q8], 필드 [확정 11/03 U10] |
| `categoryResults.{hard,soft,ml}` | `{n, k, result, status, anomalous}`, `result` ∈ `anomalous`·`normal`·`undetermined`·`skipped`. `k`는 판정 기록용이며 화면에 표시하지 않음(C23) | 결과값 [확정 10/21 C8], status 매핑 [제안 D2] |
| `composite` | `policy`, `status`, `anomalous`, `grade`, `basisMethods`, `firstAnomalyElapsedMs`, `risk` | 계산 규칙 [확정 10/21 C8 조합·11/02 C7 등급·10/22 C14 위험도], 형태 [확정 11/03 U10] |
| `composite.policy` | 그 판정의 조합 계산에 쓴 정책의 조합 부분 `{version, policyKey, k}`. 값은 evidence `detectionPolicy`에서 `deadlineMs`만 뺀 것과 **정확히 같아야** 한다(기한은 조합 규칙이 아니라 실행 기한이며 전체 값은 `detectionPolicy`에 있음). Detector는 두 값을 시도에 고정한 같은 정책 객체에서 만든다. 중간 판정 기록 payload(13.3)도 같은 규칙. 화면에 표시하지 않음(C23) | 형태 [확정 11/03 U10], 정의 [제안 D9] |
| `composite.firstAnomalyElapsedMs` | 같은 시도에서 종합 `anomalous`가 처음 `true`가 된 시점(기한 기준점 `runner.py:29`부터 ms) = 그 순간 도착해 종합을 이상으로 만든 방법의 `elapsedMs`. 이상이 아니면 `null` | [제안 D9] |
| `composite.risk.determinedBy` | `status=rated`일 때 근거 방법 중 `riskLevel`이 종합 `level`과 같은 방법들의 `methodId`(`methodResults` 순서). `unrated`·`not_applicable`이면 `[]`. 단계 없는 근거는 `unratedMethods`에 둔다 | [제안 D9, #112 구현 확인 반영 11/04] |
| 최상위 `elapsedMs`(중간 판정 기록 payload만) | 스냅샷을 만든 시점(기한 기준점부터 ms). 11.5의 방법별 `methodResults[].elapsedMs`와 다른 키다. 판정 행 evidence에는 두지 않음(최종 소요는 `telemetry`) | [제안 D5] |
| `outcomes` | `{classificationVersion}`. 방법별 원인은 `methodResults[].cause`에 둠(중복 저장 안 함) | 계측 포함 [확정 10/21 Q8], 배치 [제안 D6] |
| `relationInputs` | 룰 세트 v3. 관계 입력을 읽은 판정만(관계 규칙·`hard:transaction-failed`가 선택됐거나 프로토콜 기능이 켜짐). `{readAt, transaction, processes:[{observationId, revisionNo}], messages:[…], truncated, messagesTruncated}`, `transaction` = null 또는 `{executions, ambiguous, arrivalConfirmed, observationId, revisionNo}`. 관측 참조만, 원천 값 없음 | [제안] relation-rules.md 3.2 |
| `relationNotes` | 룰 세트 v3. `relationInputs`가 있는 판정에 항상(없으면 `[]`). 항목 `{ruleId, kind, result, reason, waitingFor}` — 수집 미완료 보류(`held`)·적용 안 함(`not_applicable`)·정보 기록(`deferred_to_transaction`·`observed`·`not_in_pattern`). 방법 결과가 아니라 종합·n에 영향 없음. 순서 내장 → 관계 → 프로토콜 | [확정 11/12 사용자 — 수집 미완료 보류만 예외로 이 키], 모양 [제안] relation-rules.md 5절 |
| `protocolReview` | 룰 세트 v3. `version` 1: 그 판정의 프로토콜 방법(이전 형식 `hard:proto-*`·v1~v4 `hard:unregistered-interface`)이 최종 결과 T일 때만. 알림 근거(채널 경로·pathKey·끝점 등). `version` 2(룰 세트 v5, 12/14): 새 형식 `hard:proto-*` 또는 v5 `hard:unregistered-interface`가 확인 필요·참고 review를 내고 최종 결과가 `succeeded`·`anomalous: false`일 때만(정상 판정에 붙는 알림 근거 — 종류 `stage_changed`·`combination_new`·`interface_new`, 구성 키·단계·보조 단계·`PROCESS_COUNT`). 한 판정에 많아야 하나 | [제안] protocol-rules.md 5.3(v1)·17절(v2) |
| `relationRecheck` | 재판정 판정만. `{recheckedDecisionId, transactionObservationId}`(다시 판정한 첫 판정, 도착을 확정한 거래 행). 재판정 판정은 다시 재판정 대상이 되지 않음(1회) | [제안] relation-rules.md 6.4·6.5 |
| v3 투영 `rules[]`·`ruleSeverities`(11.3) | `hard:rel-*`·`hard:proto-*`·`hard:unregistered-interface`는 넣지 않음(v3 판독기가 모르는 방법, 근거는 `methodResults`). `hard:transaction-failed`는 내장 규칙으로 들어감 | [제안] relation-rules.md 9절·protocol-rules.md 5.2 |

### 11.5 `methodResults[]` 항목 [필드 확정 11/03 U10]

| 필드 | 형식 | 비고 |
|---|---|---|
| `methodId` | `<category>:<key>` | 3.1 |
| `category` | `hard` / `soft` / `ml` | `methodId` 접두와 같음 |
| `methodVersion` | 문자열 | 하드룰은 4.3, 소프트룰은 `soft-threshold-v1`, ML은 산출물 형식 버전 |
| `status` | `succeeded` / `not_ready` / `failed` | 비활성은 배열에 없음 |
| `anomalous` | `true` / `false` / `null` | |
| `code` | 문자열 또는 `null` | T일 때만. 4.3·5.2 |
| `severity` | 방법이 낸 사실값(`critical`/`warning`/`info`) 또는 `null` | T일 때만 |
| `riskLevel`, `riskLevelReason` | 9.1 | |
| `cause` | 11.6 원인 코드, succeeded면 `null` | |
| `failureCode` | `cause=failure`일 때 세부 코드(11.6), 그 외 `null`. `failed` + `input_invalid`(5.2)도 `null` | [제안 D6, #112 구현 확인 반영 11/04] |
| `elapsedMs` | 기한 기준점(`runner.py:29` `started`)부터 이 방법의 상태가 정해진 시점까지 ms(측정값). 결과(`succeeded`)·실패(`failed`)·미판정(`not_ready`) 모두 그 상태가 정해진 시점을 기록한다. **기한 초과(`cause=timeout`)도 기한 도달을 판정한 시점의 측정값을 그대로 기록**한다(값이 `deadlineMs` 근처가 됨). `null`은 중간 판정 기록에서 아직 결과가 오지 않은 방법(`cause=pending`)뿐 | #66 계측. 기록 규칙 [제안 D9]. 시간 초과 판정 행의 처리 시간은 이 측정값을 그대로 표시 [확정 11/03 사용자(화면 흐름 결정 기록 9.9), C24] — 기한값을 짐작할 수 있는 점은 사용자가 감수 |
| `evidence` | 요약 객체 배열 | 원천 값 전체를 복사하지 않음 |
| `condition`, `observedValue` | 소프트룰만. 시도에서 쓴 정의와 관측값(문자열) | |
| `modelVersionId`, `score`, `scoreDetail` | ML만. 6절 | |
| `attribution` | ML만. 객체(6.1) | 모든 ML 결과에 둔다(이상 T만 계산, 그 밖은 `skipped`). 키가 없으면 이 기능 이전 판정 [확정 11/24 결정 A1] |

### 11.6 원인 분류 `detector-outcomes-v1` [제안 D6 — #66 계측 계획 흡수, 원인 코드 이름 확정 11/03 U10]

| `cause` | 뜻 |
|---|---|
| `input_missing` | 입력값 없음(상태 없음, 필드 결측) |
| `input_invalid` | 입력값 형식 오류(비숫자, 정의 밖 상태) |
| `feature_unavailable` | 파생변수 계산 실패 |
| `not_configured` | 산출물·판정선 등 실행 준비물 없음 |
| `not_executable` | 실행 코드 없음(사후 어댑터 소실 방어 경로) |
| `timeout` | 기한 초과(`deadline_exceeded`) |
| `capacity` | 실행 슬롯 부족(`worker_busy`). 룰 세트 v3 관계·프로토콜 판정에서는 입력 상한 초과(PROCESS 200·MESSAGE 500 등, 세부 사유 `evidence[].reason` = `graph_truncated`·`path_too_long`·`routes_too_many`)까지 넓힘 — 다시 해도 같은 결과라 슬롯 부족(일시적)과 뜻이 다르며 세부 사유로만 구분 [제안, relation-rules.md 5절] |
| `failure` | 계산 중 오류 |
| `pending` | 중간 판정 기록에서 아직 결과가 오지 않음. **최종 판정에는 쓰지 않음** |

- `failureCode` 허용 목록: `invalid_rule_definition`, `invalid_threshold`, `invalid_score`, `artifact_invalid`, `exception`(그 외) [제안 D6]
- 룰 세트 v3 방법 결과 보류는 **새 cause를 만들지 않고** 위 닫힌 집합 + `evidence: [{"reason": "<세부 사유>"}]`로 남긴다: `input_missing`(`transaction_id_missing`·`depend_process_id_missing`·`message_id_missing`·`transaction_status_missing`·`interface_absent` 등), `input_invalid`(`transaction_row_ambiguous`·`precedes_ambiguous`·`message_link_ambiguous`·`chain_broken` 등), `capacity`(`graph_truncated` 등). 사유 목록 정본은 relation-rules.md 5절 표·protocol-rules.md 3.4
- 룰 세트 v5(12/14, rule-set.md v5 절·protocol-rules.md 12절): 프로토콜 새 형식 보류 사유 — `input_missing`(`stage_value_absent`·`process_count_absent`·`stages_incomplete`), `input_invalid`(`stage_ambiguous`·`process_count_mismatch`), `capacity`(`stages_too_many`). 새 cause는 없다. 시도 실패 코드 추가: v1~v4 행의 새 형식 항목·`protocolOptions` 키 `protocol_stages_require_v5`, `protocolOptions` 판독 실패 `invalid_rule_set_snapshot:protocolOptions`(새 형식 항목 판독 실패는 기존 `invalid_protocol_rule:<id>`)
- 룰 세트 v4(12/13, rule-set.md v4 절): 창 변화 규칙 `trendRules[]`는 PROCESS 행 판정 방법이 아니다(방법 결과·n·k·등급에 들지 않음, 판정은 trend-decision.md 17절). 행 판정 경로의 시도 실패는 v1~v3 행에 `trendRules` 키가 있을 때 `trend_rules_require_v4` 하나뿐이고, 창 규칙 항목 판독 실패는 행 판정을 멈추지 않는다
- 시도 실패 코드(판정 행 없음, `run_jobs` 실패 문자열) — 룰 세트 v3 추가분 [제안 — 정본 protocol-rules.md 10절 1단계·relation-rules.md 3.4·6.5]: 저장 검증을 거치지 않은 스냅샷 `relation_rule_kind_unknown:<id>`·`invalid_relation_rule:<id>`·`invalid_protocol_rule:<id>`·`invalid_soft_rule_scope:<id>`·`hard_rule_version_unknown:<id>`·`invalid_hard_rule_severity:<id>`·`invalid_rule_set_snapshot:<relationRules|protocolRules>`, v1·v2 행의 v3 전용 요소 `relation_rules_require_v3`·`protocol_rules_require_v3`, 저장소·그래프 불변 조건 위반 `relation_focus_unavailable`·`relation_graph_inconsistent`·`relation_transaction_columns_mismatch`, 재판정 참조 이상 `relation_recheck_reference_invalid`. 방어용(정상 경로에 없음) `rule_set_v3_unsupported:<id>`(판정 계획에 실행기 없는 하드룰)·`relation_inputs_required`·`transaction_failed_without_transaction_row`. 기존 `hard_rule_unknown:<id>`·`duplicate_method_id`·`rule_set_hash_mismatch`·`hard_rule_selection_mismatch`는 v3 행에도 그대로
- 지표 정의(방법·대분류·종합 공통, 최종 판정 행 기준): 시도 A = 활성, 결정 D = `anomalous`가 boolean, 이상 H = `true`, 미판정 U = `null`. 판정 미생성은 `run_jobs` failed로 따로 센다 [제안 D6]

### 11.7 크기 상한 [룰 세트 편집 제약 포함 — #94와 합의, D10]

- 소프트룰 최대 32개(#94와 일치, 현행 등록 Rule 상한 `jobRoutes.ts:108`과 같음 — 확대는 두 세션 합의. 룰 세트 v3에서 **상향 확정 11/12 사용자**, 값은 Detector 성능 확인 뒤 — relation-rules.md 4절), 하드룰은 내장 목록 수(v1·v2 4개, v3 6개) + 룰 세트 v3의 관계 규칙·프로토콜 항목(항목 수 상한은 API 저장 검증, rule-set.md v3.6 — 한 판정의 프로토콜 방법은 많아야 1개), ML은 [#94] 동시 운영 상한
- `methodResults[].evidence`는 요약만 둔다
- `methodResults[ml].attribution`: 참가자 ≤ 12(넘으면 `skipped`/`too_many_players`), 직렬화 크기 ≤ 16,384B(넘으면 `failed`/`size_exceeded`) — 6.1

## 12. 판정 행 열 매핑 (`run_process_decisions`, 열 추가 없음)

| 열 | v2 정책 값 | 상태 |
|---|---|---|
| `status` | 7.3 판정 status | [확정 10/21] |
| `rule_status` | hard + soft 방법 전체에 7.3 대분류 status 매핑 적용 | [제안 D2] |
| `ml_status` | ML 방법 전체에 같은 매핑 | [제안 D2] |
| `decision_code` | 첫 근거 방법(T인 대분류 안의 T 방법, 9.1·`composite.basisMethods`)의 `code`. 순서: `hard:process-status` → 다른 하드룰(내장 목록 순) → 소프트룰(룰 세트 순) → ML(활성 집합 순서, IF는 `IF_ANOMALY`; [확정 11/28 C31] 행 틀 모델, 코드는 카탈로그 `resultCode` — 6절). 근거 방법이 없으면 `null` — k 미달 대분류의 T는 코드로 남기지 않는다 | [제안 D3], 근거 방법 기준은 [#112 정정 11/04] — 현행 v1 순서(상태 HR → 첫 hit Rule → `IF_ANOMALY`, `runner.py:102`)와 같은 방향 |
| `anomaly_score` | 활성 ML이 정확히 1개일 때만 그 원점수, 아니면 `null`([확정 11/28 C31] 행 틀 활성 모델 = n_ml 기준) | [제안 D3] — 현행 IF 점수 1개(`runner.py:124`) |
| `evidence` | 11절 v4 | |

- 판정 행은 불변이다(`004_erd_v03_contracts.sql:131-137`). 작업당 1행(`004:94` `job_id UNIQUE`)
- 지연 열(`source_log_occurred_at`·`source_latency_ms`·`latency_status`)은 18절
- IF 외 ML의 `decision_code`: 6절 결과 코드 규칙(카탈로그 `resultCode`)으로 정함 [확정 11/28 C31]

## 13. 중간 판정 기록 — 정본

`pipeline.md` '판정·SSE·설명' 절은 이 절을 참조한다. 의미는 기존 계약과 012 migration을 그대로 옮긴 것이다 [확정 10/21 C11].

### 13.1 규칙

- 기록 시점: 완료 시각(기한) 전, 현재 시도가 lease를 가진 동안, **종합 결과가 처음 이상일 때(`first_anomaly`)와 이상 근거가 늘 때(`evidence_added`)만**
- 완료 시각을 넘긴 결과는 채택하지 않고 DB를 쓰지 않는다(중간 판정 기록 포함)
- 이상 근거가 없으면 최종까지 기록이 없다(화면은 작업 상태로 '판정 중' 표시)
- 최종 판정은 작업당 1건(판정 행)이며 활성 방법(v1은 선택 경로)이 모두 끝나거나 완료 시각에 도달한 시점의 결과다. 같은 시도의 최종 판정이 그 시도의 기록을 닫는다. 판정 행 뒤에는 중간 기록을 쓸 수 없다
- 이전 시도의 기록은 새 시도가 첫 이상 또는 최종을 기록하는 트랜잭션에서 '대체됨'(`superseded`)으로, 작업이 판정 없이 실패하면 '최종 없음'(`no_final`)으로 닫힌다. 둘 다 DB 트리거가 기록한다
- 중간 판정 기록은 최종 판정을 대신하지 않으며 설명·운영 보고·평가 대상이 아니다
- 같은 시도 안에서 종합 `anomalous=true`는 철회되지 않고 근거·등급·위험도는 같거나 올라가기만 한다. 철회는 대체됨·최종 없음 때만(드묾)

### 13.2 DB 근거 [코드 `012_decision_interims.sql`]

| 규칙 | 위치 |
|---|---|
| 표 `run_decision_interims`, kind 4값 `first_anomaly`·`evidence_added`·`superseded`·`no_final` | `:25-50`(kind `:30`) |
| 시도당 첫 이상 1건, 닫힘 1건 | `:52-53` |
| 첫 이상·근거 추가는 현재 시도·유효 lease만, 판정 행 뒤 금지, 근거 추가는 첫 이상 뒤에만 | `:67-78` |
| 대체됨 자동 기록(새 시도 첫 이상 또는 판정 행 INSERT와 같은 트랜잭션) | `:120-145` |
| 최종 없음 자동 기록(detect 작업 failed 전환과 같은 트랜잭션, 열린 기록이 있는 시도만) | `:149-174` |
| 이벤트 `run_decision_events.event_kind` 5값, 같은 순번 | `:178-205` |
| 최종 없음 뒤 판정 행 거부 | `:214-223` |
| `payload`는 JSON object만 강제, 내용은 Detector evidence 계약 | `:24`, `:35` |

### 13.3 payload 형식 [제안 D5]

- `evidence_version` 열 값: `detector-evidence-v4`
- `payload`(첫 이상·근거 추가만. 대체됨·최종 없음은 `{}`) = 그 시점 **전체 스냅샷**(차이분 아님). 아래 예시는 상태 F가 먼저 도착한 시점이며 `methodResults`·`categoryResults`·`risk`는 자리표시로 줄였다

```json
{"schemaVersion": 4, "ruleSetRevision": 12, "ruleSetHash": "<소문자 hex 64자>",
 "detectionPolicy": {"version": 2, "policyKey": "category-k-of-n-or-v1", "k": {"hard": 1, "soft": 1, "ml": 1}, "deadlineMs": 3000},
 "detectionPolicyRevision": 0,
 "activeModelSetRevision": 3,
 "methodResults": ["<도착한 결과 + 미도착 방법은 status not_ready, cause pending, elapsedMs null>"],
 "categoryResults": {"...": "11.4 형식(r12: hard n=4)"},
 "composite": {"policy": {"version": 2, "policyKey": "category-k-of-n-or-v1", "k": {"hard": 1, "soft": 1, "ml": 1}},
               "status": "partial", "anomalous": true, "grade": "anomaly", "basisMethods": ["hard:process-status"],
               "firstAnomalyElapsedMs": 9.1, "risk": {"...": "11.2 형식"}},
 "elapsedMs": 9.4}
```

- "근거가 늘었다"의 정의: `composite.basisMethods` 집합이 커질 때만 `evidence_added`를 쓴다. 등급·위험도는 근거가 늘 때만 바뀌므로 새 kind가 필요 없다 [제안 D5]
- 최종 트랜잭션에서 마지막 근거 추가를 따로 쓰지 않는다(판정 행 evidence가 최종)

## 14. 진리표 — v2 정책, 최종 판정(8행만 `k.ml=2` — U4 확정으로 1차 구현에서는 저장할 수 없는 값이며 규칙 설명용, 나머지는 모든 k=1)

| # | 상황 | hard | soft | ml | status | anomalous | grade | 위험도 | v1 현행과 차이 |
|---|---|---|---|---|---|---|---|---|---|
| 1 | 하드룰만, 상태 S | N | — | — | complete | false | normal | — | 같음 |
| 2 | 하드룰만, 켜진 하드룰이 모두 U(상태 규칙만 켜고 상태 없음, 또는 상태 없음 + END_TIME 있음 + START_TIME 없음) | U | — | — | unavailable | null | undetermined | — | 같음(v1의 하드룰은 상태 규칙뿐) |
| 2b | 기본 구성, 상태 없음 + 시각 규칙 N(시작 ≤ 종료 또는 END_TIME 없음) | U | — | — | **partial** | null | undetermined | — | v1은 unavailable(시각 규칙이 없음). 시각 규칙이 succeeded라 7.3에 따라 partial |
| 3 | 상태 F + IF 기한 초과 | T | — | U | partial | true | anomaly | 위험 | 같음 |
| 4 | 상태 P + IF N | T | — | N | complete | true | anomaly | 주의(U2) | 같음 |
| 5 | 상태 S + 소프트 T(주의) + IF N | N | T | N | complete | true | anomaly_sign | 주의 | 등급만 새로 생김 |
| 6 | 상태 S + 소프트 T(위험) + IF T | N | T | T | complete | true | anomaly_sign | 위험(하한, `unratedMethods=[ml:iforest]`) | 같음 |
| 7 | 상태 S + ML 3개 T·N·N | N | — | T | complete | true | anomaly_sign | 미정 | 다중 ML 없음 |
| 8 | 7과 같고 k.ml=2 | N | — | N | complete | false | normal | — | 다중 ML 없음 |
| 9 | 상태 S + ML 3개 N·U·N | N | — | U | partial | null | undetermined | — | 다중 ML 없음 |
| 10 | 상태 S + 소프트 T·U(결측) + IF N | N | T | N | partial | true | anomaly_sign | 소프트 단계 | 같음 |
| 11 | 상태 S + 소프트 N·U(결측), ML 없음 | N | U | — | **partial** | null | undetermined | — | v1은 unavailable(행동 변경 1) |
| 12 | 상태 F + 소프트 1개 비숫자, ML 없음 | T | U | — | **partial** | **true** | anomaly | 위험 | v1은 rule 경로 failed로 unavailable/null(행동 변경 2) |
| 13 | 상태 없음 + 소프트 T | U | T | — | partial | true | anomaly_sign | 소프트 단계 | 같음 |
| 14 | 하드·소프트 모두 끔, IF T | — | — | T | complete | true | anomaly_sign | 미정 | 같음(ml_only) |
| 15 | 상태 S + `START_TIME > END_TIME`(`hard:negative-duration`, U3) | T | — | — | complete | true | anomaly | 위험 | 새 규칙 |
| 16 | 상태 S + END_TIME 없음(`hard:negative-duration` → N, `not_applicable`) | N | — | — | complete | false | normal | — | 새 규칙(EndTime 없음은 이상 아님, C19) |
| 17 | 활성 방법 0개 / 활성 대분류 k < 1 또는 k > n | — | — | — | 판정 행 없음(저장 거부, 시도 시작 시 fail-closed) | — | — | — | 해당 없음 |
| 18 | 상태 S + `error_count > 0` | T | — | — | complete | true | anomaly | 위험 | 새 규칙 |
| 19 | 상태 S + 건수 합계 불일치 | T | — | — | complete | true | anomaly | 위험 | 새 규칙 |
| 20 | 상태 S + 건수 없음, 시각 정상 | U | — | — | **partial** | null | undetermined | — | v1은 complete/false(건수 규칙이 없음) |
| 21 | 상태 P + 건수 없음 | T | — | — | complete | true | anomaly | 주의 | 같음(건수 규칙은 대상 밖이라 N) |
| 22 | 상태 N + END_TIME 없음 | N | — | — | complete | **false** | normal | — | v1은 이상(주의) |
| 23 | 상태 N + END_TIME 있음 | T | — | — | complete | true | anomaly | 참고 | v1은 주의 |
| 24 | 상태 H | T | — | — | complete | true | anomaly | 참고 | v1은 미판정 |
| 25 | 상태 Z | T | — | — | complete | true | anomaly | 주의 | v1은 미판정 |

- 2행·2b행·17행의 k < 1은 [#112 정정 11/04]. 7.3 규칙은 바뀌지 않았고 표가 7.3을 정확히 옮기도록 조건만 좁혔다
- 18·19행의 규칙은 [확정 11/04 사용자 C25], 22행의 이상 아님과 25행의 이상·주의는 [확정 11/04 사용자 C26]이다. 23·24행의 이상 판정과 '참고'는 C26의 해석값에서 나온다. 20·21행의 U·N은 건수 규칙의 판단 순서 [제안 D15]에서 나온다. '기본 구성'은 내장 하드룰 4개가 모두 켜진 상태이며 DB 016의 r1 이후를 전제로 한다(r0만 있으면 새 규칙 2개는 꺼짐, 10절 D14). 표의 '상태 S'·'상태 F' 행은 건수 규칙이 켜져 있으면 건수가 맞는 입력을 전제로 한다(20행이 건수 없는 경우)
- 7·9행은 조합 규칙 설명용이며 현재 구현으로는 나올 수 없다. 실행 어댑터가 `ml:iforest`뿐이라 그 밖의 모델은 `not_executable`이다. 어댑터가 늘어도 ML 슬롯이 2개라 슬롯을 못 잡은 모델은 `capacity`로 미판정이 되므로 모델 3개의 결과가 모두 나온다고 보장할 수 없다(D20)

## 15. 현행 코드와의 충돌 — #92 시점 기록

- 표는 #92 작성 때의 코드 기준이다. v03 작업은 표의 현행 동작을 유지한다
- #112 해소 현황(v04 작업 경로, Detector 쪽): K1~K8·K10·K11·K16·K17은 해소했다
- K9는 일부만 해소했다. 활성 집합의 모델마다 방법 결과를 내지만 실행 어댑터는 IF뿐이고, ML 슬롯이 2개라 슬롯을 못 잡은 모델은 `capacity`로 미판정이 된다(D20). 14절 7·9행의 ML 3개 판정은 현재 구현으로 나올 수 없다
- K12도 일부만 해소했다. v04 판정·계측은 활성 방법 목록으로 판단하지만 `applications.py`는 아직 `Policy.mode`로 분기하고, 활성 집합 모델을 미리 준비·검사하는 코드는 없다. 모델 문제는 시도 중 그 모델의 미판정으로 드러난다
- K13·K14·K15(Trainer 평가의 `compute` 공유)는 남아 있다

| # | 현행 [코드] | 이 계약 | 해소 Issue(가칭) |
|---|---|---|---|
| K1 | `parse_policy`가 `detectionPolicy` 키 집합을 `{mode, deadlineMs, combination}`과 정확히 비교, v2는 `detection_policy_required` 예외(`policy.py:25-37`) | v2 파서 분기(7.2). v1·legacy 분기는 schemaVersion 1·2에만 | Detector 판정 구조 구현(조합 순수 함수·evidence v4) |
| K2 | 실행 단위가 경로 2개(`rule`·`ml`), 경로별 풀·슬롯(`policy.py:10-11`, `:40-80`) | 방법 단위 실행·결과(5.2, 행동 변경 2) | 같음 |
| K3 | `checkers.{hr,sr,ml}`, SR은 항상 `not_ready/sr_experiment_pending`(`computation.py:144-147`, `runner.py:88-89`) | `checkers` 키·의미 유지, v2 SR은 `skipped`, 대분류 결과는 `categoryResults.{hard,soft,ml}`(11.3) | 같음 |
| K4 | evidence `schemaVersion: 3`, 방법별 결과·리비전 없음(`runner.py:90-97`) | v4(11절) | 같음 |
| K5 | 등록 Rule을 구성 버전에서 읽음(`ml_config_rules`, `computation.py:38-41`), 구성은 작업 생성 때 고정(`runner.py:62-68`) | 소프트룰·하드룰 켜기는 운영 룰 세트에서 **시도 시작 시** 읽고 리비전 기록(10절) | 룰 세트 로더(Detector) + DB 저장 Issue [#94 후속] |
| K6 | 상태 HR은 `statusRulePolicy` 유무로 켬(`computation.py:24-28`) | 하드룰 켜기·끄기는 룰 세트 상태 | 같음 |
| K7 | Rule 비숫자 입력은 예외로 경로 전체 failed(`rules.py:41-46`, `policy.py:48-52`) | 그 소프트룰만 `failed`/`input_invalid`(5.2) | 소프트룰 실행 Issue |
| K8 | Rule DSL 원천 필드에 시각 필드 없음(`rules.py:9-11`) | `hard:negative-duration`은 내장 구현(4.2) | 하드룰 내장 목록 확장 Issue |
| K9 | ML 1개·IF만(`computation.py:35-36`, `:65-66`, `:114-115`), evidence `models`에 점수 없음(`:140-141`) | ML 방법마다 결과·`scoreDetail`(6절) | 판정 구조 구현 + 모델 다중 운영 Issue [#94 후속] |
| K10 | 방법별 severity 짝 없음(`computation.py:99-100`), `ruleSeverities` 순서 목록(`runner.py:97`) | `methodResults[].severity`·`riskLevel` | 판정 구조 구현 |
| K11 | `decision_code` = rule 경로 코드 또는 `IF_ANOMALY`(`runner.py:102`), `anomaly_score` = IF 점수 1개(`runner.py:124`) | 12절 순서·ML 1개일 때만 점수 | 판정 구조 구현 |
| K12 | 적용 준비·계측이 `Policy.mode`로 분기(`applications.py:46-49`, `runner.py:86`) | v2는 활성 방법 목록으로 판단, mode는 파생값 | 판정 구조 구현·v2 로더 |
| K13 | TS가 `detectionPolicy.mode ?? 'parallel'`로 조용히 기본값(`configRoutes.ts:107`), 목록이 `->>'mode'` 표시(`inputRoutes.ts:22`), 요청 타입이 v1 고정(`jobRoutes.ts:35`, `:94-102`) | `version` 분기, v2 모르는 판독기는 fail-closed | API 판독 분기 Issue |
| K14 | 운영 보고가 `checkers.sr` pending 수와 `checkers.hr`↔`checkers.ml` 교차표를 셈(`operationalReport.ts:110-118`), `failed` = `rule_status` 또는 `ml_status`가 failed(`operationalReport.ts:97`). Trainer 교차표는 SR 성공 행이 없으면 `sr_experiment_pending` 사유를 냄(`trainer/metrics.py:35-42`) | **수정 필요**: ① v2 행은 `checkers.sr=skipped`여도 `trainer/metrics.py:35-42`가 계속 `sr_experiment_pending`을 냄 → v2 행은 SR 비활성 사유로 구분 ② `rule_status`를 D2 매핑(hard+soft 중 failed 1개 이상 → failed)으로 쓰면 소프트룰 1개 실패만으로 운영 보고 `failed`(`operationalReport.ts:94-97`)가 늘어남(v1은 rule 경로 전체 예외일 때만) → 지표 정의를 문서화하거나 새 지표 버전 ③ 하드·소프트·ML 집계는 `categoryResults` 기반 새 지표 버전 | 계측 집계 Issue(Trainer·API 조율) |
| K15 | 평가가 Detector와 같은 `compute`를 호출(`trainer/runner.py:499`) | 같은 순수 함수 공유 유지(방법별·대분류·종합) | 판정 구조 구현 + Trainer 평가 |
| K16 | 모델 구성은 **작업 생성 때** 고정: detect 작업 INSERT가 `input_config_version_id`를 넣고(`jobs.py:66-71`), 실행 시 그 값을 읽으며(`runner.py:62-68`), 판정 행 `config_version_id`는 작업 고정 구성과 같아야 함(`004_erd_v03_contracts.sql:245`) | 시도 시작 시 (룰 세트 리비전·hash, 활성 집합 리비전, 정책 리비전)을 함께 읽어 고정(10절, 확정 11/03 U5 — 시도 단위). 활성 집합은 모델 0..N개라 판정 1건이 구성 버전 1개에 묶이지 않음 | U5(시도 단위)에 따른 DB(004:245 트리거·작업 입력·판정 행 `config_version_id` 의미)·Detector 로더 Issue [#94 후속] |
| K17 | 룰만으로 판정하는 경로가 없음: 현행 detect 작업은 `input_config_version_id`가 필수인 구성 ID로 만들어지고(`jobs.py:66-71`), 옛 경로는 구성이 없으면 `active_config_unavailable`(`runner.py:35-37`) | 활성 집합이 비어도(모델 0개) 룰만으로 판정 가능해야 함. 정책은 운영 설정 전역 값(없으면 리비전 0 기본 정책, 7.1 — U11) | DB 작업 입력(`input_config_version_id` 필수 해소)·판정 행 `config_version_id` 처리 + Detector 로더 Issue [#94 후속] |

## 16. 다른 계약과의 정합 — Trainer #94 반영 요청

대조 기준: dev `f959b24`(11/05, #106·#109·#110·#111·#116·#119·#121·#124·#125·#129 포함). #92는 #94 소유 문서를 수정하지 않는다. #94 문서는 행 번호 대신 문서 이름과 절·필드 이름으로 가리킨다.

- **남은 요청: 없음**(dev `f959b24`에서 다시 확인). 6ff10b5·d8937f9·fa8c390·673463d의 구조 변경(Q-M1 확정 표기·조합 저장 폐기 포함, 활성 집합 0..N, `detectionPolicy` 운영 설정 전역 값, 일관 읽기 3요소, evidence `activeModelSetRevision`·`detectionPolicyRevision`, `detection_methods_empty` 모든 저장 경로(룰 세트 저장·`retire`·`replace`·`restore`), k > n 규칙(min 보정 금지, n = 0 무시 — 7.4), `resultCounts`의 `not_applicable` 정상 집계, 소프트룰 `sourceMissingPolicy`)은 이 문서 5.2·6·7.1·7.4·10·11절과 같은 뜻이다
- 해소됨(기록): 다음 요청은 #106으로 dev에 반영됐다 — 정정 요청 1건(`model-version.md`의 `k.ml`·`n_ml` 정합과 Q-M8, U4 반영), `rule-set.md` `softRules[].field` 문구, '결정 대기' 표기 6종(U1·U2·U3·U12)
- 해소됨(기록): C27 후속 요청은 dev에 반영됐다 — `rule-set.md`의 `hard:process-status` 위험도 편집(v2 항목, 5코드 전부), hash v2(`contentHashVersion: 2`), 스냅샷에 없는 내장 규칙의 꺼짐 처리(#116), DB 016의 r1(#119), 룰 세트 저장 API(#109)
- 해소됨(기록): `queues.md` 요청은 #112에서 반영했다 — detection 메시지 참조(v04 작업은 `configVersionId` 없음), 작업 생성 문단, 변경 제안 절 detection 행. 문서 전체의 소유 세션 표시는 없고, 동작을 바꾼 Issue가 함께 고쳐 왔다는 DB 세션 회신(11/05)에 따라 #112에서 고쳤다. 변경 제안 절은 #94 Trainer 작성분이라 Trainer 세션에 통지했다
- 남은 표기(요청 아님): `rule-set.md` 리비전 형식 절의 "[합의 11/02 — 사용자 확인 필요 (b)]"는 #94 자체 질문이며 U1~U12에 포함되지 않는다. 이 문서는 그 상태를 바꾸지 않는다
- 조건부 요청 — **현재 발동하지 않음**: U4가 11/03 추천안(k 모두 1)으로 확정되어 조건(k ≥ 2 허용)이 성립하지 않는다. 나중에 사용자가 U4를 완화할 때만 `rule-set.md` "저장 — `PUT /api/rule-set`" 절 검증 표에 "저장 결과 켜진 하드룰·소프트룰 수가 `k.hard`·`k.soft` 미만이 되면 422 `combination_k_out_of_range:<category>`(0이 되는 경우 제외)" 추가를 요청한다(7.4). dev 검증 표에는 이 행이 없고, 지금은 없는 것이 맞다
- 확인(요청 아님)
  - #94 Q-M10 확정(판정 정책 화면 미노출, API는 운영 담당용)과 11/02 사용자 결정(화면 흐름 결정 기록 9.8, 판정 상세 '기준 k' 열 제거)은 이 문서의 판정 의미에 영향이 없다. evidence의 `detectionPolicy`·`composite.policy`·`categoryResults.*.k`는 판정 재구성용 기록이며 화면에 표시하지 않는다(C23)
  - 운영 설정 저장 값: `model-version.md` 운영 설정 절은 값 형식을 "Detector 소유 v2 객체"로 두고 400 `invalid_detection_policy`(형태·혼용·`version: 1`)를 적는다. 이 문서 7.2 "운영 설정에는 v2만 저장"과 같은 뜻이다
  - #94의 `categoryResults` 대분류 단위 `skipped`(켜진 룰·방법 0개)는 이 문서 11.4 `result: skipped`·7.3 매핑(방법 0개 → `skipped`)과 같다. 비교 평가의 `measurementStatus: skipped`는 #94 집계 필드라 충돌 없음
  - #94 비교 평가는 하드룰 행에만 `notApplicableReasons`를 두지만, 이 문서는 소프트룰 `not_applicable`에도 reason(`<열>_absent`)을 기록한다(5.2, 11.3 `reason` 적용 범위). 집계 칸을 늘릴지는 #94 판단
  - `hardRules[]` 표시 문구: #94 `rule-set.md` "룰 세트 상태" 절 예시의 `displayName`·`conditionText` 두 행은 이 문서 4.3 표와 글자까지 같고, 11/02 사용자 승인(화면 흐름 결정 기록 9.7, C22) 문구와도 같다. #94는 "정본은 #92 4.3"으로 표기함
  - 모델 운영 단위(#94 Q-M1)는 11/02 사용자 결정으로 확정(C20) — 이 문서 6절과 #94 본문이 같다
  - 시간 초과 처리 시간(11/03 화면 흐름 결정 기록 9.9, C24): `methodResults[].elapsedMs`의 기록 규칙(11.5)만 정한다. 운영 상태 집계·표시 API는 #94가 아니라 API·WebUI 계약 범위다

## 17. 결정

### 17.1 사용자 결정 결과(U1~U12) — 11/03 모두 추천안으로 확정

11/03 사용자가 U1~U12 전부에 "추천대로"라고 답했다. 아래는 확정된 내용이다. 각 항목의 본문 반영 위치에는 [확정 11/03 Un]으로 표기했다.

| # | 결정 주제 | 확정 내용 | 반영 위치 |
|---|---|---|---|
| U1 | 계약·코드 식별자(화면 이름은 C18로 이미 확정) | 1.1 세션 합의 A1·A2 승인. 방법 식별자 `hard:<key>` / `soft:<key>` / `ml:<key>`, 계산용 대분류 키 `hard` / `soft` / `ml`(`detectionPolicy.k` 등). 과거 `hr:`·`rule:`·`sr:` 식별자는 과거 판정 읽기용 매핑만. 근거: 11/02 결정(룰 하드·소프트 / ML 분리)을 이름에 옮긴 것이고, 이전 `{hr, sr, ml}` 형태는 코드·DB에 저장된 적이 없어 이전 비용이 없음 | 1.1, 2, 3.1, 3.2, 7.1, 7.3 |
| U2 | `hard:process-status`의 P·N 위험도 | 10/22 확정값 유지: F = 위험, P·N = 주의. "하드룰 기본 위험"은 규칙이 따로 정하지 않을 때의 기본값이고, P·N은 "먹통·실패 확정 금지" 계약(`trainer-service.md` "책임·범위" 절)이 있음. 등급은 둘 다 '이상'. 11/02 사용자 결정(화면 흐름 결정 기록 9.7)과도 같음. N 단계는 11/04 C26이 대체 | 4.2, 4.3, 14 |
| U3 | 하드룰 1차 목록과 정의 밖 상태값 | (가) 1차 목록 = `hard:process-status` + `hard:negative-duration` (나) S·F·P·N 밖 상태값(H·Z 등)과 결측은 지금처럼 미판정. 나머지 후보(`hard:success-with-error`·`hard:count-conservation`·`hard:invalid-count-domain`·`hard:invalid-status`)는 실데이터 발생 빈도를 확인한 뒤 하나씩(건수 필드 의미 미검증). `hard:final-missing-end`는 11/02 결정으로 제외(C19). 11/04 C25·C26이 일부를 이어받음(후보 2개 추가, H·Z 코드 확정). `hard:invalid-status` 제거는 D16 | 4.2, 4.3, 14 |
| U4 | k 고정 | 1차 구현은 정책 저장 시 `k.hard`·`k.soft`·`k.ml`이 모두 1이어야 함(아니면 422). n = 0인 대분류의 k는 판정 계산·k > n 검사에서 무시(비활성). 근거: 룰 세트·활성 집합이 버전 없이 바뀌어도 k = 1이면 k > n이 생기지 않아 저장 검증이 `detection_methods_empty` 하나로 줄고, "하드룰 T 하나 = 이상" 정의와 맞음. k ≥ 2는 다중 ML 평가 근거가 생기면 다시 질문(그때 양방향 저장 검증 추가) | 7.4, 8 |
| U5 | 시도 시작 고정 범위 | 시도 단위: 룰 세트 리비전·활성 집합·정책 리비전을 시도마다 그 시도 시작 시점에 한 번에 새로 읽음(#94 운영 상태 조회 응답 한 건과 같음). 근거: 이전 시도 중간 기록은 '대체됨'으로 닫히고 판정마다 세 리비전이 기록돼 추적 가능. 작업 단위 고정은 세 리비전을 불변 작업 입력·큐 payload에 넣어야 함. 판정 행 구성 일치 트리거(`004:245`)·작업 입력 변경이 필요(15절 K16) | 10, 15 K16 |
| U6 | 과거 판정(evidence v3 이하) 표시 | 등급 없음(null), 이상 판정만 위험도 '미정', 정상·미확인 판정은 위험도 '해당 없음', 과거 등록 Rule 결과(임계값형·비임계값 Rule — 문자 비교·묶음 조건 포함)는 '이상 징후 규칙(과거 등록 Rule)'으로 표시만. 과거 판정 재계산·재작성 없음(10/21 확정) | 3.2 |
| U7 | `pipeline.md` "API 작업" 절 train 항목의 severity 문장 | "단일 severity 합산 규칙을 임의로 만들지 않는다" → "위험도는 판정 구조 계약의 위험도 정책(근거 방법 단계 중 최고값)으로만 계산하고, 점수·방법 수를 합산한 단일 severity를 만들지 않는다"로 교체(10/22 최고값 결정과 같은 뜻) | `pipeline.md` 반영 완료(11/03) |
| U8 | 하드룰 미판정 + 소프트룰·ML만 이상 | '이상 징후'로 표시. 같은 시도에서 하드룰 결과가 나중에 이상으로 오면 '이상'으로 올라감. 미판정 하드룰 때문에 확인된 이상 징후를 숨기지 않음 | 8 |
| U9 | 위험도 세부 3개(10/22 제안분) | ① 정상·미확인 판정은 위험도 '해당 없음' ② k 미달 대분류의 이상 방법은 위험도 근거에서 제외 ③ 근거 일부만 단계가 있으면 그 최고값을 하한으로 쓰고 단계 없는 근거(ML)를 함께 표시 | 9.1 |
| U10 | 이름·형식 일괄 | 검증 오류 코드(7.4), 정책 키 `category-k-of-n-or-v1`, evidence 필드 이름(`ruleSetRevision`·`ruleSetHash`·`methodResults`·`categoryResults`·`basisMethods`·`cause`·`failureCode` 등, 11.3~11.6), 원인 코드 이름(11.6), `not_applicable` 사유 키 `reason`과 값(`end_time_absent`, `<열>_absent`), 등급 키 `anomaly`/`anomaly_sign`/`normal`/`undetermined`, 결과 코드 형식 `HARD_<KEY>`·`SOFT_<KEY>`, `risk-max-v1`·`method-defined-v2`·`threshold_ratio`. 판정 화면 문구(이상·이상 징후·정상·정상 여부 미확인)는 WebUI가 사용자 승인 후 사용, 방법 표시 이름은 C18 | 4.3, 5.2, 6, 7.1, 7.4, 8, 9.2, 11 |
| U11 | `detectionPolicy` 저장 위치 | **#94 Q-M2 확정의 귀결**: 운영 설정 전역 값(버전 없이 즉시 적용, 리비전 이력, 미저장이면 리비전 0 = 내장 기본 정책). 이전 대안(`k.hard`·`k.soft`·`deadlineMs`는 룰 세트, `k.ml`은 모델 버전)은 C20으로 `k.ml`을 둘 버전이 없어져 #94 Q-M2에서 폐기됨. 근거: k가 모두 1로 고정되면(U4) 나눠 둘 실익이 작고, 정책이 한 객체·한 리비전 체계로 남아 판정마다 `detectionPolicyRevision` 하나로 추적됨 | 7.1, 7.2, 10, 11.4, 15 K17 |
| U12 | v1 정책 판별 형식 | `detectionPolicy`에 `version` 키가 없을 때만 v1로 읽고 `version: 1`은 400 `invalid_detection_policy`. #74 계약 초안(#94 병합 전 판본)에 [확정 10/21]로 적힌 "`version`이 없거나 1이면 v1"을 바꿈(10/21 결정 기록에는 없는 문장이며 v1·v2 키 혼용 금지와 충돌). 현행 `policy.py:30`도 이 입력을 거부, #94 `model-version.md` `detectionPolicy` 행도 같은 안 | 7.2 |

### 17.2 Detector 결정 — 정보 제공(이견이 없으면 이대로 진행)

| # | 내용 | 근거·비고 |
|---|---|---|
| D1 | `hard:negative-duration`: 허용 오차 0ms(`START_TIME > END_TIME`이면 이상), 시각은 PROCESS 관측 `allowed_values`의 `start_time_raw`·`end_time_raw`를 처리 시간(`datetime_diff`, `derived_expression.py`)과 같은 방식으로 해석한다 — 수집기는 `parsed_times`에 시각 값을 두지 않아(030 이전 `{}`, 이후 해석 근거만 — [collector-metrics.md](collector-metrics.md) 1.1) 쓸 수 없음(#112 구현 확인 반영 11/04). 원천 시각은 시간대 없는 `YYYY-MM-DD HH:MM:SS[.소수]` 문자열이고, 같은 행의 두 시각은 같은 기준으로 비교한다. 값 없음은 빈 문자열 또는 `\N`이다. 판정 순서: ① END_TIME 없음 → N(`not_applicable`, `end_time_absent`, START_TIME도 없어도 N) — 이상 아님은 확정 C19, N 매핑은 이 제안(U면 정상 판정이 막힘). ② START_TIME 없음 → 미판정(`input_missing`) ③ 값이 있으나 해석 불가 → 미판정(`input_invalid`) ④ 비교 | 연구 기본 허용 오차 0ms(`research/anomaly_detection/code/process_anomaly_pipeline/config.py:33`) |
| D2 | `checkers.*`는 v3 의미 유지(`checkers.hr` = 상태 규칙만, 끄면 `skipped`; v2 `checkers.sr` = `skipped`), 대분류 결과는 `categoryResults`. 대분류 status 매핑과 `rule_status`(hard+soft)·`ml_status`는 7.3 매핑 | 운영 보고·교차표 소비처 키 유지. 단 집계 영향은 15절 K14 |
| D3 | `decision_code`는 첫 근거 방법의 코드([#112 정정 11/04]), 순서 hard(상태 규칙 우선) → soft → ml, `anomaly_score`는 활성 ML이 1개일 때만 | 현행 v1 순서와 같은 방향(`runner.py:102`, `:124`) |
| D4 | 소프트룰 입력: 결측 = `not_ready` + `input_missing`, 비숫자·비유한 = `failed` + `input_invalid`(파생 필드의 원천 비숫자·시각 해석 불가는 `not_ready` + `feature_unavailable`, #112 구현 확인 반영 11/04). 둘 다 미판정이며 정상으로 바꾸지 않음. 예외: 카탈로그 `sourceMissingPolicy = not_applicable`인 원천 열 누락(예 `elapsed_ms`의 END_TIME)은 N(`not_applicable`, `<열>_absent`) | `pipeline.md` "판정·SSE·설명" 절 첫 문단("미완료 상태를 정상으로 바꾸지 않고") 원칙, 11/02 C19, #94 `method-catalog.md` `sourceMissingPolicy` |
| D5 | evidence v4는 v2 정책 판정에만(v1·legacy는 v3 유지). 중간 판정 기록 payload = 전체 스냅샷, `evidence_version=detector-evidence-v4`, 근거 증가 = `basisMethods` 집합 확대, payload `elapsedMs` = 스냅샷 시점 | 012 `payload`는 object만 강제(`012_decision_interims.sql:35`) |
| D6 | 방법별 원인은 `methodResults[].cause` 한 곳에만 둠. `failureCode` 목록·지표 정의(11.6). 상태 규칙 `status_unknown`은 값 없음 → `input_missing`, 정의 밖 값 → `input_invalid`로 대응. 하드룰 해석 불가는 `not_ready`, 소프트룰 비숫자는 `failed`(둘 다 `input_invalid`, 4.1 이유). `failureCode`는 `cause=failure`일 때만, 소프트룰 임계값 오류는 `invalid_threshold`(#112 구현 확인 반영 11/04) | 현행 코드는 `reason: status_unknown` 하나(`status_rule.py:27`) |
| D7 | 등급·위험도는 Detector가 계산·저장하고 API·WebUI·알림은 저장값만 사용 | `pipeline.md` "판정·SSE·설명" 절 판정 조회 문단 "API는 risk를 재계산해 확정 판정을 덮어쓰지 않는다"와 같은 방향 |
| D8 | (사용자 결정 U12로 이동 — 다른 계약의 10/21 확정 문구를 바꾸는 항목, 11/03 확정) | — |
| D9 | `riskLevel`은 방법 결과가 T일 때만 채움(ML T는 `null` + `level_undefined`, N·U는 둘 다 `null`). `rules[]`에 켜진 하드룰을 모두 v3 형태로 포함하고, 하드룰 key는 `-<8 hex>`로 끝나지 않게 정해 소프트룰 key와 구분. `firstAnomalyElapsedMs` = 종합을 처음 이상으로 만든 방법의 `elapsedMs`. `methodResults[].elapsedMs`는 상태가 정해진 시점의 측정값이며 기한 초과도 측정값 그대로(`null`은 중간 기록의 `pending`뿐, 11.5). `composite.policy` = evidence `detectionPolicy`에서 `deadlineMs`를 뺀 값(11.4). `composite.risk.determinedBy`(11.4)와 상태 규칙의 기한 초과 기록(11.3)은 #112 구현 확인 반영 11/04 | 11.2 예시와 일치. 기한 초과 측정값 표시는 11/03 사용자 결정(화면 흐름 결정 기록 9.9, C24) |
| D10 | **#94와 합의해 결정**: 소프트룰 임계값 형식(저장·API는 JSON number, hash 계산·Detector 전달·evidence 기록 때만 고정소수 문자열로 변환·지수 표기 금지, 5.1)·단위 변환 없음, 소프트룰 최대 32개(#94와 일치, 확대는 두 세션 합의), evidence 크기 상한 | 룰 세트 편집 제약은 #94 소유 |
| D11 | evidence에 리비전 필드 2개: `detectionPolicyRevision`(정수, 0 = 내장 기본 정책)·`activeModelSetRevision`(정수). 정책 값은 `detectionPolicy`에 복사(U11) | 판정 1건에서 그때의 정책·활성 집합을 재구성(10/21 R6 추적성). 리비전 번호 체계는 [#94] |
| D12 | `sr:*` 방법을 실행 중 만나면(저장 검증을 거치지 않은 예외 상황) 판정 행 없이 시도 실패(fail-closed). 저장 단계 거부와 오류 코드는 [#94] | 11/02 C2(통계 SR 제외) |
| D13 | 하드룰 정의 형식: `{id, methodVersion, displayName, conditionText, severity}`, `severity`는 단일 문자열 또는 결과 코드별 `{"byCode": {...}}`(4.3). `hard:process-status`의 기본값은 C26(F `critical`, P·Z `warning`, H·N `info`). `hard:negative-duration`의 `methodVersion` 이름 `negative-duration-v1`. **`displayName`·`conditionText` 화면 문구는 11/02 사용자 승인(화면 흐름 결정 기록 9.7)으로 확정**(C22, 4.3 표 값 그대로) | #94 `rule-set.md` `hardRules[]` 필드가 이 형식을 따름. 형식·이름은 Detector 결정, 문구는 사용자 확정 |
| D14 | 룰 세트 스냅샷 해석: `hardRules[]`는 `id`·`enabled`를 실행 입력으로 읽고 조건·`methodVersion`은 내장 목록을 쓴다. 스냅샷에 없는 내장 규칙은 꺼짐, 미지 `id`, 중복 `id`, bool 아닌 `enabled`는 시도 실패. `hard:process-status`는 항목의 `methodVersion`이 v2일 때만 `severity.byCode`를 사용자 설정으로 인정하고 5코드 전부를 요구하며, v1 항목·키 없음(`null` 포함)은 값을 무시하고 내장 기본값, 그 밖의 버전은 시도 실패(10절) | 꺼짐으로 두면 규칙 추가마다 시스템 리비전 migration이 필요 없고 배포 순서가 어긋나도 판정이 멈추지 않으며, 새 규칙이 말없이 켜지지 않음. v1 항목의 `severity`는 사용자가 정한 값이 아니라 저장 당시 내장값의 투영(015 r0의 N `warning`)이라 사용자 설정으로 읽으면 안 됨 |
| D15 | 건수 규칙은 상태를 먼저 보고, 건수는 Decimal로 정확히 비교한다. 정수 여부와 음수는 보지 않으며 대상 밖 상태는 N이다(4.2). `hard:count-conservation`의 대상 S·F는 총괄 결정이고 H는 일시 상태라 제외한다. 14절 20행의 U와 21행의 N은 이 순서에서 나온다 | 정수·음수 검사는 후보 `hard:invalid-count-domain`의 범위. 수집기도 건수를 정수로 강제하지 않음(`collector/storage.py` `_typed_values`) |
| D16 | `hard:process-status` 구현 세부: 코드 집합과 N 조건이 바뀌어 `process-status-hr-v2`로 올림. 표시 문구는 코드를 나열하지 않고 유지. 후보 `hard:invalid-status` 제거. END_TIME 없는 N은 `not_applicable`·`end_time_absent`로 기록. 사용자 단계 변경은 새 `methodVersion`이 아니라 룰 세트 리비전과 `statusRulePolicy.mapping`으로 추적하며 `mapping`은 시도에 고정한 코드별 단계(S는 `no_hit`) | C26·C27의 구현 형식. 사용자 결정이 아님 |
| D17 | 건수 규칙 2개의 이름·버전·코드·문구: `hard:success-with-error`(`success-with-error-v1`, `HARD_SUCCESS_WITH_ERROR`, "성공 상태이나 오류 건수가 기록됨", "STATUS = S, ERROR_COUNT > 0"), `hard:count-conservation`(`count-conservation-v1`, `HARD_COUNT_CONSERVATION`, "건수 합계 불일치", "TOTAL_COUNT ≠ SUCCESS_COUNT + ERROR_COUNT") | C25의 구현 형식. `displayName`은 사용자 확정 11/04, `conditionText`는 Detector 제안 |
| D18 | v04 선택 규칙(`detector/jobs.py` `detect_contract`): 설정이 `v03`이면 v03이다. 설정이 `v04`이면 호출자나 입력 제어가 고정한 구성이 없거나 활성 구성과 같을 때 v04이고, 그 밖의 구성을 고정한 입력(input-validation·데모)은 v03이다 | Detector 결정. 설정 유지는 C28. v04는 구성을 쓰지 않으므로 승인 구성이 아닌 구성을 시험하는 입력은 v04로 옮길 수 없음 |
| D19 | 같은 manifest의 v03·v04 작업은 합쳐 하나다(v03 작업끼리는 구성마다 따로 있을 수 있다). 다른 버전 작업이 있으면 새로 만들지 않고 그 작업을 재사용한다. 그 작업이 failed여도 재사용하며 다시 판정하지 않는다 | Detector 결정. `run_jobs` 고유 조건은 버전별이라 코드가 막음. failed 재처리는 별도 운영 판단 |
| D20 | 룰(하드·소프트)은 판정마다 슬롯 1개에서 차례로 실행하고, 모델은 모델마다 슬롯 1개를 잡는다(`detector/method_runner.py`, `policy.py` `_SLOTS`). 룰·ML 슬롯 수는 프로세스의 동시 판정 수다: Detector 서비스(`runner.run_workers`)는 작업자 수 + 1(직접 전달 몫, 기본 `DETECTOR_WORKERS` 4 → 5, `policy.configure_capacity`), 그 밖의 프로세스(Trainer 비교 평가, 단일 `runner.run()`)는 2다. 슬롯을 못 잡으면 `capacity`다 | Detector 결정. 룰은 최대 36개로 짧아 방법마다 슬롯을 잡으면 정상 입력도 `capacity`가 됨. 슬롯이 동시 판정 수보다 적으면 겹친 판정의 룰 레인 전체가 `capacity`가 되므로 둘을 맞춤(다중 작업자 11/22). 동시 판정 1건에 모델 슬롯 1개 비율이라 활성 모델 2개 이상이 모든 판정에서 겹치면 일부가 `capacity`일 수 있음 — 활성 모델 3개 이상은 둘째 실행 어댑터 추가 전에 다시 정함 |
| D21 | 모델 버전을 읽지 못하면 그 모델만 `not_configured`이고 `evidence[].reason`에 사유(예 `config_source_mismatch`)를 남긴다. 다른 방법 결과는 지우지 않는다 | Detector 결정. source 불일치를 미판정으로 두는 것은 C29 |
| D22 | ML 입력 결측·변환 실패는 `not_ready`/`feature_unavailable`이다 | Detector 결정. 11.6 원인 분류 적용 |
| D23 | 정책 리비전이 0인데 정책 값이 있거나 리비전이 1 이상인데 값이 없으면 시도 실패다 | Detector 결정. 정상 저장 경로로는 생기지 않는 상태라 기본 정책으로 대신하지 않음 |
| D24 | v04 시도가 값 오류(`ValueError`)로 실패하면 그 코드(앞 100자)를 `run_jobs.error_code`·시도·큐 `last_error`·최종 없음 `reason_code`에 남긴다. 그 밖의 예외는 `detection_processing_failed`이고 v03은 기존 코드 그대로다 | Detector 결정. fail-closed 원인을 운영에서 구분하기 위함 |
| D25 | 옛 메시지 복구(작업 없는 큐 메시지)를 v04로 바꿀 때 그 관측의 판정이 구성과 무관하게 하나라도 있으면 작업을 만들지 않는다. 메시지의 입력 hash는 v03과 같게 대조하고, 구성 없이 hash만 있으면 거부한다 | Detector 결정. v04 판정은 구성에 묶이지 않음 |

## 18. 원천 발생 → 판정 지연 열 [합의 Collector·WebUI 11/15 — collector-metrics.md 3.3, `assumed_tz` 포함은 사용자 결정 11/15]

- 대상: `run_process_decisions`의 기존 열 `source_log_occurred_at`·`source_latency_ms`·`latency_status`(002, 열 추가·migration 없음). 002 CHECK `(latency_status='unavailable' AND source_latency_ms IS NULL) OR (latency_status='measured' AND source_latency_ms IS NOT NULL)` 안에서 쓴다
- 기록 경로: v04 판정 INSERT(`detector/attempt_v04.py` `run_attempt`). v03 경로(`detector/runner.py`)는 기존대로 늘 `unavailable`
- `measured` 조건 — 모두 참일 때만(`detector/source_latency.py` `source_latency_measurable`)
  1. 판정 PROCESS 관측 `data_observations.clock_status IN ('offset','verified_tz','assumed_tz')`. `unparsed`·`absent`·030 이전 `unknown`은 거짓(원천 시각 없음)
     - `clock_status`는 Collector가 정한 값을 그대로 쓴다. Detector는 관측 행의 값을 읽기만 하고 원문·`ops_sources.clock_basis`로 다시 판정하지 않는다
     - `assumed_tz` = 시간대 표기 없는 원천 시각을 KST(+09:00)로 해석한 시각. ESB 원천 시각과 서버가 모두 KST로 확인됐으므로(사용자 11/15) 지연 표본에 넣고 화면에 따로 표시하지 않는다(사용자 결정 11/15: `assumed_tz` 표본 포함·화면 표시 없음). Collector가 값 체계를 바꾸기 전에 저장된 `assumed_tz` 행도 그대로 들어간다
  2. 그 관측의 출처 `data_input_origins.ingest_phase = 'live'`(출처 PK `observation_id` = 관측 `id`). `initial`·`replay`, 030 이전 출처(NULL), 출처 행 없음(옛 CSV 재생·시연·측정 경로)은 거짓
  3. 관측 `revision_no = 1`. 2 이상·NULL은 거짓
  4. 재판정 시도가 아님(`recheck_reference`가 None — evidence `relationRecheck` 없음, relation-rules.md 6.4). 재판정 판정은 늘 `unavailable`이라 같은 관측이 지연 집계에 두 번 들어가지 않는다
  5. 관측 `source_log_occurred_at IS NOT NULL`
- 값(조건 참)
  - `source_log_occurred_at` = 관측 값 그대로 복사(Detector가 원문을 다시 해석하지 않음)
  - `source_latency_ms` = `decided_at − source_log_occurred_at`(ms, numeric, 부호 있는 원값). `decided_at`과 같은 `clock_timestamp()` 한 번으로 INSERT 안에서 계산한다(DB 시계만, Detector 프로세스 시계와 섞지 않음)
  - 음수(원천 시계가 DB 시계보다 앞섬)도 그대로 `measured`로 저장한다. 0으로 자르거나 버리지 않는다
- 조건 거짓: `latency_status='unavailable'`, `source_latency_ms` NULL, `source_log_occurred_at` NULL. 관측에 원천 시각이 있어도 판정 행에는 복사하지 않는다(판정 행에 원천 시각 있음 ⇔ `measured`). 지연 표본이 아닌 판정(첫 조회 `initial`·CSV 재생·재판정 등)의 원천 시각이 판정 쪽에서 지연 표본처럼 읽히지 않게 하려는 것이고, 관측 값은 관측 행에서 읽는다. CHECK는 이 열을 묶지 않으므로 DB 제약이 아닌 Detector 규칙이다
- 읽기 비용: 관측 원천 시각·출처 입력 구간은 큐 메시지의 관측을 읽는 기존 쿼리(`detector/input_reader.py`, 출처는 PK LEFT JOIN)에서 함께 읽는다. 판정마다 따로 조회하지 않는다
- 집계(API·WebUI 몫, 이 절은 정의만): 원천별 최근 1시간 `measured` 판정의 `source_latency_ms`. 음수 표본은 분위수에서 빼고 `skewCount`로 센다. 0 이상 표본 없이 음수만 있으면 분위수 null + `reason:'source_clock_skew'`(collector-metrics.md 3.2와 같은 규칙)
- collector-metrics.md 3.2 `sourceToStored`와 모집단이 같다(P·첫 revision·live·같은 근거). 두 지연의 차이가 판정 대기·처리 시간이다
- 쓰지 않는 열: `decision_committed_at`(커밋 시각은 그 트랜잭션 안에서 알 수 없고 판정 행은 불변이라 뒤에 채울 수 없음 — `004_erd_v03_contracts.sql` `decision_v03_immutable`)
- `ops_pipeline_measurements`(stage `detector`)에는 지연 상태 열이 없고 Detector 처리 소요(프로세스 단조 시계)만 기록한다. 이 절로 바뀌지 않는다. 판정 저장 소요는 19절
- 화면: 관측 저장 → 판정(DB 시계 내부 구간)은 따로 표시하지 않는다(사용자 결정 11/15: 관측 저장 → 판정 줄 없음). 분위수·음수 표본 처리(`skewCount`·`source_clock_skew`) 등 집계는 WebUI(API) 몫이고 Detector 변경은 없다(사용자 결정 11/15: 음수 표본 처리는 API 집계에서)

## 19. 판정 저장 소요 측정 행 [확정 사용자 결정 11/15: migration을 더해 Detector가 COMMIT까지 잰다 — migration 031]

- 대상: `ops_pipeline_measurements` stage `judgment_store`(031이 stage CHECK에 추가, `config_version_id` NULL 허용 단계를 `detector`·`judgment_store`로). 판정 행에 두지 않는 이유는 18절 "쓰지 않는 열"과 같다(커밋 시각은 트랜잭션 안에서 알 수 없고 판정 행은 불변)
- 기록 경로: v04 판정. 한 건 저장은 `detector/attempt_v04.py` `save_attempt`(`run_attempt`의 저장 단계) → `record_judgment_store`, 여러 건 묶음 저장(다중 작업자 `DETECTOR_BATCH_SIZE` ≥ 2)은 `save_batch` → `record_judgment_stores`. v03 경로(`detector/runner.py`)는 쓰지 않는다
- 저장 단위: 한 건 저장은 판정 1건 = 판정 쓰기 트랜잭션 1개. 묶음 저장은 작업자가 한 번에 임대한 메시지 중 v04 첫 판정 여러 건(2건 이상, 임대 순서) = 트랜잭션 1개·COMMIT 1번. 재판정 시도·v03·옛 메시지 복구는 늘 한 건 저장이다. 묶음이 실패하면(소유권 확인 행 없음·ack 0행·DB 오류 등) 묶음 전체를 ROLLBACK하고 각 건을 한 건 저장으로 다시 저장한다
- 구간: 판정 쓰기 트랜잭션 진입 직전(`with conn.transaction()` 앞) → 그 트랜잭션 COMMIT이 돌아온 직후. 묶음 저장이면 묶음 트랜잭션의 같은 구간이고, 묶음 안 판정마다 이 묶음 값을 그대로 기록한다(판정 하나의 몫으로 나누지 않음). 묶음 실패 뒤 한 건 저장으로 다시 저장한 판정은 그 한 건 저장의 구간이다(되돌린 묶음 시간은 넣지 않음)
- 포함(실제 순서, Detector 저장 문장 `detector/finish.py`, pipeline 묶음으로 보냄)
  - 한 건 저장: 소유권 잠금 확인(`lock_training_ownership`, 작업·시도·큐 행 `FOR UPDATE`) → 변수 캐시 INSERT → `finish_detect_success`(pipeline 한 묶음·Sync 1번): detector 측정 행 INSERT → 판정 INSERT(검증·이벤트 트리거, 전역 advisory lock 81736 대기 포함) → 시도·작업 완료 → 큐 ack → COMMIT
  - 묶음 저장: `finish_detect_batch`(pipeline 두 묶음·Sync 2번): 모든 건의 소유권 잠금 확인 → 모든 건의 변수 캐시 INSERT → 모든 건의 detector 측정 행 INSERT → Sync 뒤 소유권 결과 확인(하나라도 없으면 판정 INSERT 전에 묶음 실패, 잠금 81736 전) → 건마다 판정 INSERT → 시도·작업 완료 → 큐 ack(임대 순서, 판정 이벤트 순번도 이 순서) → Sync 뒤 ack 결과 확인 → COMMIT 1번. 건마다의 문장 순서는 한 건 저장과 같다
- 묶음 크기 기록: 묶음 저장한 판정의 evidence `telemetry.details.judgmentStoreBatchSize`(정수, 그 트랜잭션의 판정 수 ≥ 2). evidence `telemetry`와 같은 객체인 작업 `result_summary.executionCost.details`에도 같은 값이 있다. 한 건 저장한 판정(묶음 실패 뒤 다시 저장한 판정 포함)에는 키가 없다(없음 = 한 건 저장). `telemetry.details.batchSize`(`throughput` 행 수, 판정은 늘 1)와 다른 값이다. `ops_pipeline_measurements`에는 열을 더하지 않는다(migration 없음). 같은 묶음의 `judgment_store` 행은 `duration_ms`가 같다
- 시계: Detector 프로세스 단조 시계(`time.monotonic()`, ms). `detector` 단계와 같은 시계이고 DB 시계와 섞지 않는다
- 표본 단위: 첫 판정 1건 = 1행. 재판정 시도(`recheck_reference`가 None 아님)는 쓰지 않는다 — `detector` 측정 행과 같은 규칙(relation-rules.md 6.4)이라 두 단계의 관측 모집단이 같다. revision 번호로는 거르지 않는다(`detector` 행과 같음)
- 행: `id` 새 uuid, `observation_id` = 판정한 PROCESS 관측, `stage='judgment_store'`, `config_version_id` NULL, `duration_ms` = 위 구간, `measured_at` DB 기본값(`clock_timestamp()`). `detector` 행과 같은 열 목록이다
- 쓰기: 판정 COMMIT **뒤** 별도 짧은 트랜잭션에서 1행 INSERT(`SET LOCAL synchronous_commit = off` — 측정 표본은 장애 때 잃어도 되고, 판정마다 WAL flush 대기를 하나 더 만들지 않는다). 묶음 저장이면 판정 수만큼의 행(판정마다 1행)을 같은 방식의 트랜잭션 하나·문장 하나로 넣는다
- 실패: 측정 INSERT가 DB 오류로 실패하면 경고 로그만 남기고 표본을 버린다. 판정·작업은 이미 커밋됐으므로 시도 실패로 바꾸지 않는다(031 적용 전 새 Detector가 돌아도 판정은 멈추지 않는다). DB 오류가 아닌 예외는 숨기지 않는다
- 집계(API·WebUI 몫, 이 절은 정의만): 원천별 최근 1시간 p50·p95·표본 수(latency API `judgmentStore`, 원천은 관측 `source_id`). 표본 없으면 분위수 null. 실패 수는 null(저장 실패는 시도 실패로 `detector` 행 실패 수에 이미 잡힌다)
- 보존: `ops_pipeline_measurements`에는 보존 정책이 없다. 첫 판정마다 측정 행이 1개 → 2개로 는다(보존 정책은 이번 범위 밖, 남은 위험)

## 이력

- 2026-12-14: 프로토콜 단계 구성(룰 세트 v5, protocol-rules.md 0·11~21절) 반영 — 4.3 `hard:unregistered-interface` v5 갈래(`unregistered-interface-v2`, 처음 보는 인터페이스 = N + 확인 필요, [총괄 결정 12/14, 사용자 확인 대기]), 4.4 새 형식 행(`protocol-stages-v1`·`PROTO_STAGES_CONFIRMED_ANOMALY`), 11.4 `protocolReview` v2(정상 판정에 붙는 알림 근거), 11.6 새 보류 사유·시도 실패 코드 `protocol_stages_require_v5`·`invalid_rule_set_snapshot:protocolOptions`. 판정 등급·조합 규칙·evidence `schemaVersion` 4는 그대로
- 2026-11-30: C31 행·6절 두 틀·7.4 저장 검사의 [구현 전] 표기를 뗌 — API 활성 집합 저장(`activeModelSet.ts`)이 틀당 1개·`frame_mismatch`·`active_frame_occupied`·`active_frame_empty`를, "탐지 방법 0개"(활성 집합 변경·룰 세트 저장, `ruleSetStore.ts` `activeModelCount`)가 행 틀 모델 수를 쓴다(#257). 시계열 판정 계약 [trend-decision.md](trend-decision.md) 연결(C31 행·6절 시계열 틀 불일치 기록 형식)
- 2026-11-28(Detector 구현): 3.1 틀·6절 두 틀(고정·행 경로)·결과 코드·12절 `decision_code`·`anomaly_score`의 [구현 전] 표기를 뗌 — 운영 상태 고정이 스냅샷 `frame`(없으면 `row`)으로 행·시계열 틀을 나누고 행 틀 불일치는 `frame_mismatch` 시도 실패, 행 경로(실행 검사·모델 읽기·행 과제·비교 평가 종합·n_ml)는 행 틀 모델만, ML 결과 코드는 카탈로그 `resultCode`. C31 행·7.4 저장 검사(API 몫)는 [구현 전] 그대로
- 2026-11-28: 사용자 11/28 결정(이상 ML 두 틀) 반영 — C31 추가, 3.1 시계열 id `ml:trend-<algo>`, 6절 n_ml = 행 틀 모델 수·결과 코드 규칙(`resultCode`, `ML_<KEY>`, 예외 `IF_ANOMALY`)으로 "둘째 모델 추가 전에 정한다" 메모 닫음, 7.4 방법 0개 = 행 판정 방법 0개, 12절 `decision_code`·`anomaly_score` 정합. 표기 [구현 전]. 시계열 판정 계약은 넣지 않음(후속)
- 2026-11-25: 6.1 ML 기여도 `methodResults[ml].attribution`(`baseline-shapley-v1`, 사용자 방향 승인 11/24·결정 A1~A4) 추가 — 계산 위치(`prepare_attempt`, 기한 밖, 판정 불변), 정확 Shapley·재현·효율성 확인, 묶음 규칙 `source-field-union-v1`, 저장 형식(`scaleIsUnit` 포함)·`skipped`/`failed` 코드·직렬화·크기 상한, 표시 규칙. 11.2 예시·11.5·11.7에 한 줄씩. 추가 키만이며 `schemaVersion` 4·판정 행 열·migration·큐 payload 변경 없음
- 2026-11-22: 19절 묶음 저장(사용자 승인 S3, 결정 D2): 다중 작업자가 v04 첫 판정 여러 건을 트랜잭션 1개로 저장할 때 판정마다의 `judgment_store` 값 = 묶음 저장 소요, 묶음 크기는 evidence `telemetry.details.judgmentStoreBatchSize`, 묶음 실패 뒤 한 건 저장 규칙. "포함"을 실제 순서(detector 측정 행 INSERT가 판정 INSERT 앞, Detector 저장 문장 `detector/finish.py`)로 정정. 다른 계약·migration·API 변경 없음
- 2026-11-15: 18절 측정 조건에 `assumed_tz`(KST로 해석한 시각) 포함(사용자 결정), `clock_status`는 Collector 값을 그대로 쓴다는 문장, 음수 표본 처리·관측 저장 → 판정 줄의 몫 정리(사용자 결정). 19절 판정 저장 소요 측정 행 추가(사용자 결정: migration + Detector가 COMMIT까지 측정, migration 031, 첫 판정만, COMMIT 뒤 별도 트랜잭션, 실패 무시)
- 2026-11-15: 18절 원천 발생 → 판정 지연 열 추가(Collector·WebUI 합의 조건, v04 판정 INSERT에서 measured 기록, 음수 원값 저장, 재판정·v03 제외), 12절에 참조 한 줄
- 2026-11-13: 룰 세트 v3 판정(protocol-rules.md 10절 1~7단계) 반영 — 3.1 `hard:rel-*`·`hard:proto-*` 형식, 4.1·4.2·4.3 내장 하드룰 4 → 6(`hard:transaction-failed`·`hard:unregistered-interface`, 목록 추가는 API v3 배포와 함께), 4.4 관계·프로토콜 하드룰(방법 버전·결과 코드), 11.4 `methodResults` 순서·`relationInputs`·`relationNotes`·`protocolReview`·`relationRecheck`·v3 투영 제외, 11.6 `capacity` 뜻 확장·세부 사유·새 시도 실패 코드, 11.7 상한. 모두 [제안](사용자 확정분은 표기 그대로)
- 2026-11-05: `queues.md` v04 메시지 계약 반영에 맞춰 16절 대조 기준 `f959b24`·남은 요청 없음으로 정리, C28 선행 조건 중 조율 완료를 별도 문장으로 표기, D19에 v03 구성별 작업 명시
- 2026-11-05: #112 재검토 2차 반영 — 상태 표기를 D1~D25로, 14절·15절 K9의 `capacity` 표현을 슬롯을 못 잡은 경우로 정정
- 2026-11-05: #112 재검토 반영 — 사용자 결정 C28~C30. Detector 결정 D18~D25. 6절 산출물 없음과 변조 구분, 15절 해소 현황을 K9·K12 실제 수준으로 낮춤, 14절 7·9행 구현 불가 명시, 16절 대조 기준 `1e70da8`·남은 요청 `queues.md` 1건
- 2026-11-05: #112 2차 — dev 병합(016·#111) 뒤 정리. 11.2 예시를 내장 하드룰 4개 기준으로 정정, 2차 구현으로 바뀐 사실 반영(4.2·4.3 구현 상태, 6절 다중 ML 실행, 10절 뷰 읽기·hash 재계산, 11.1 경로 판별, 15절 머리말, 16절 `queues.md`). 11/04 이력 표현 정리(사용자 결정은 `displayName`만)
- 2026-11-04: 사용자 결정 반영 — 새 하드룰 `displayName` 확정(`hard:success-with-error` "성공 상태이나 오류 건수가 기록됨", `hard:count-conservation` "건수 합계 불일치", 4.3·D17). `conditionText`는 사용자 결정이 아니며 [제안 D17] 그대로다. 같은 날 표기 정리(사용자 결정 아님) — C26·4.2의 상태 없음을 U3(나) 유지로, 4.3의 코드별 단계를 룰 세트 v2 항목 값으로 통일
- 2026-11-04: #112 재검토 반영 — 16절 대조 기준을 dev `a87de60`으로 갱신하고 #106에서 해소된 요청을 정리해 남은 요청을 C27 후속 1건으로, 9절 hard 단계를 D14와 맞춤(v1 항목·키 없음은 내장 기본값, v2 항목의 값 누락은 시도 실패), H와 END_TIME 있는 N의 T 판정을 C26 해석값 파생으로 표기, '기본 구성'의 DB 016 r1 전제, `count-conservation` 대상의 결정 주체, `methodVersion: null`·중복 `id` 처리 명시
- 2026-11-04: #112 검토 FAIL 반영 — 저장된 v1 `severity`를 사용자 설정으로 읽지 않도록 10절·4.3 정정(D14 판별 규칙, v2 항목은 5코드 필수), 11/04 항목을 사용자 결정(C25~C27)과 Detector 결정(D14~D17)으로 분리, H·N '참고'가 해석값임을 명시, '구현됨'을 실행 경로 미연결로 정정, `rule-set.md` 낡은 권고 정리·C27 후속 요청 추가
- 2026-11-04: 사용자 결정 반영 — 건수 규칙 2개 추가(C25, 14절 18·19행), 상태 코드 뜻·F·P·Z 단계·END_TIME 없는 N 이상 아님·정의 밖 값 미판정(C26, 14절 22~25행), 코드별 위험도 사용자 설정(C27, 4.1·4.3·9.1·9.2·10). Detector 결정 — 스냅샷 해석(D14), 건수 규칙 공통(D15, 14절 20·21행), `process-status-hr-v2`·`hard:invalid-status` 제거·표시 문구·기록 형식(D16), 새 규칙 이름·문구(D17). 구현 정정 보완 — 14절 2행 END_TIME 있음, 4.1 단어 문자열 조건 삭제, 11.2는 r12 켜진 규칙 기준임을 명시
- 2026-11-04: #112 구현 확인 정정. 사용자 승인분 — 14절 2행 조건을 '켜진 하드룰이 모두 U'로 좁히고 기본 구성 2b행 추가(7.3 불변, 현행 `compute` 실행으로 2행 '같음' 재확인), 12절 `decision_code`를 첫 근거 방법으로, 7.4 실행 시점·14절 17행에 k < 1, 4.1·5.2 값 없음 기준(빈 문자열·공백·`\N`, 단어 문자열은 값 없음 아님), 11.2 `normalized.value` 반올림 표시. Detector 결정 반영 — D1 입력을 `allowed_values` 시각 필드로(`parsed_times`는 항상 비어 있음), 5.2 임계값 오류 행과 파생 필드 계산 실패 범위(D4·D6), 11.4 `determinedBy` 정의(D9), 11.5 `failureCode` 조건(D6), 11.3 상태 규칙 기한 초과 기록(D9). 후속 메모 — 6·12절 IF 외 ML 결과 코드
- 2026-11-03: 사용자 결정 반영 — U1~U12 모두 추천안으로 확정(C21), 본문 "[제안 Un]"·"[합의 — 사용자 확인 필요]"를 [확정 11/03 Un]으로, 1.1 A1·A2 확정(U1), U11은 #94 Q-M2 확정의 귀결로 표기, 17.1을 결정 결과 표로, `pipeline.md` "API 작업" 절 severity 문장 교체(U7). 11/02 사용자 결정(화면 흐름 결정 기록 9.7) 이상 규칙 화면 문구 확정(C22, 4.3·D13)·P·N '주의' 유지, 판정 정책 화면 미노출(C23, 화면 흐름 결정 기록 9.6·9.8), 11/03 사용자 결정(화면 흐름 결정 기록 9.9) 기한 초과 `elapsedMs` 측정값 기록·표시(C24, 11.5). 9차 reviewer 비차단 권고 반영 — 7.4 n = 0 대분류 k 처리(U4 적용 시 정책 저장은 세 값 모두 검사, k > n·계산에서는 무시), 실행 시 활성 방법 0개 시도 실패, 교차 저장 직렬화(#94·API 소유), 7.2 운영 설정은 v2만, 11.3 `reason` 적용 범위, C19·C20 출처 표기, `composite.policy` 정의(11.4). Trainer 교차 검토 경미 지적 반영 — 7.4 검증 경로에 `restore`, 5.1 `id` 행, 현행 계약 인용을 dev 기준 절·필드 이름으로(#94 병합 전 문장은 판본 표기). dev 병합(#94 `935e5eb` 포함) 후 16절을 병합본 기준으로 재확인 — 남은 요청 없음 유지, 조건부 요청은 U4 확정으로 미발동, 비차단 권고 유지, #94 문서의 낡은 '결정 대기' 표기 후속 정정 권고 추가. 10차 검토 권고 5건 반영 — 17.1 추천 근거 복원(U3·U4·U5·U11), 비공개 결정 기록 절 번호를 '화면 흐름 결정 기록 9.x'로 통일, 16절 `model-version.md` k.ml 문구를 정정 요청으로 격상(S4), 7.2 출처, 11.4 최상위 `elapsedMs` 구분
- 2026-11-02: 8차 최종 검토 FAIL 반영 — 7.4 k·n 규칙 재작성(n=0 대분류 k 무시, U4 승인 시 정책 저장 k 모두 1 강제, 완화 시에만 양방향 검증·룰 세트 쪽 #94 조건부 요청, 실행 시 n≥1·k>n fail-closed / n=0 skipped), 7.2 열 제목·v3 spec 행, 16절 기준 673463d·Q-M10 무영향·비차단 권고, `not_applicable` 선택 키 `reason`, END_TIME 없음 우선 판정 순서(4.2·5.2·D1), U11 대안을 #94 폐기안으로·추천안 표기 통일, U11 추천안 전제 표기
- 2026-11-02: #94 fa8c390(최종본) 대조 — 16절 기준 변경, 4.3·16절 표시 문구를 "#94 예시도 같은 값(정본은 이 표)"으로, `sr:*` 근거의 (B) 조합 저장 절 상태를 폐기로. `git diff d8937f9 fa8c390`에서 #92와 모순 없음
- 2026-11-02: 사용자 11/02 Q-M1 확정 반영 — C20 추가, 6절 운영 단위 [확정 11/02], 대안(묶음) 문장 삭제, 16절 확인 항목 갱신. 정책 저장 위치(U11·#94 Q-M2)는 결정 대기 유지
- 2026-11-02: #94 d8937f9 최종 대조 — 16절 기준 변경(남은 요청 없음), 임시 표기를 #94 실제 절 이름으로(`model-version.md` 활성 집합 절·운영 설정 절·일관 읽기 요구사항), 모델 단위는 #94에서도 사용자 결정 대기(Q-M1)로 정정, `sr:*` 거부 코드 근거 갱신((B) 절 보류), `active_model_key_duplicate` 인용, 소프트룰 `sourceMissingPolicy = not_applicable` → N(5.2·D4), 11.3 `result` 값 목록을 소프트룰까지
- 2026-11-02: 7.4 검증 위치 #94와 합의 반영 — `detection_methods_empty`는 모든 저장 경로(룰 세트·retire·활성 집합 교체·제거), k > n은 min 평가 금지·저장 시 양방향 검증(n=0 제외)·실행 시 fail-closed, U4 승인 시 의미 정리
- 2026-11-02: #94 구조 변경(11/02 화면 흐름 결정 기록 9.4 결정, 두 세션 합의) 반영 — 모델 운영 단위 = 활성 집합 0..N(`ml:<modelKey>` 유일, 순서 = 활성 집합 순서), `detectionPolicy` = 운영 설정 전역 값(리비전 0 = 내장 기본), evidence `detectionPolicySource` → `detectionPolicyRevision`·`activeModelSetRevision`(D11), 시도 시작 일관 읽기 3종(U5), K16·K17 재작성, U11 근거 정리
- 2026-11-02: 사용자 11/02 결정(EndTime 미기록 정상 유형) 반영 — C19 추가, `hard:final-missing-end` 제외, `hard:negative-duration`의 END_TIME 없음 → N(`not_applicable`, D1), 11.3 `rules[].result`에 `not_applicable`, U3 후보 목록, 진리표 16행 추가
- 2026-11-02: 6차 재검토 FAIL 반영 — 11.2 예시를 r12 상태(하드룰 2개)와 맞춤(`hard:negative-duration` 결과 추가, `categoryResults.hard.n=2`), 13.3 payload에 `detectionPolicySource`·`composite.policy`, 진리표 15행·D1 표현 통일
- 2026-11-02: 5차 재검토 FAIL 반영 — `hard:negative-duration` 표시 문구를 #94 고정본과 일치(`START_TIME > END_TIME`), D10 임계값 형식, 7.4 룰 세트 저장 검증을 U4 조건부로, 예시 리비전 r12, 일관 읽기 참조 절 이름, 하드룰 `not_ready`·소프트룰 `failed` 이유(D6), #94 병합 전 행 표기, C10 출처
- 2026-11-02: 4차 재검토 FAIL 반영 — #94 인용을 행 번호 대신 문서·절·필드 이름으로, 16절을 #94 e21cabe 기준(남은 요청 없음, `categoryResults` skipped 확인만), `threshold`는 스냅샷 number·evidence 고정소수 문자열, 4.3 표시 문구·U2 대안의 새 `methodVersion`, 9.1 hard 참조, C6 확정분·전제 분리, U12 출처, U6 비임계값 Rule 표시
- 2026-11-02: 3차 재검토 FAIL 반영 — 16절을 #94 1edacbe 기준으로 다시 씀(남은 요청은 `hardRules[].severity` 형식 1건 + 경미 2건), 하드룰 정의 형식(D13, `byCode`), #94 오류 코드 정확화, C6 출처, U12 분리(v1 판별), 비임계값 과거 Rule 표시, 소프트룰 `threshold` 전달 형식
- 2026-11-02: 재검토 FAIL 반영 — `sr:*` 거부 위치·코드(#94), U2 참조, #94 형식 맞춤(소프트룰 id `soft:<fieldId>-<8 hex>`·`elapsed_ms`, `ruleSetHash` 소문자 hex 64자, 상한 32 일치), 모델 버전 시도 시작 고정(U5)·충돌 K16·K17, #94 요청 2건, 10/21 결정 번호 표기, U4 분리·U11 신설, v1 판별을 U10으로, `sr:*` 실행 중 방어 D12, 예시 elapsedMs, 연구 규칙 제외 사유 분리, C6 출처
- 2026-11-02: reviewer FAIL 반영 — 세션 합의(식별자·대분류 키)를 [합의]로 분리, 화면 용어(이상 규칙·이상 징후 규칙·머신러닝 모델) C18 확정 반영, v1 판별 모순 해소(`version` 키 없음만 v1), 인용 행 정정, 과거 판정 위험도, C17 출처 분리, 10/22 제안분 표기, evidence 예시·채움 규칙, `checkers.hr` 꺼짐·`rules[]` 하드룰, 재시도 리비전 질문, K14 영향, 결정 질문을 사용자 10문항(U1~U10) + Detector 결정 표(D1~D11)로 정리
- 2026-11-02: 초안 작성(Issue #92). 11/02 탐지 구조 개편·10/21 조합 규칙·10/22 위험도 틀 결정을 하드·소프트·ML 구조로 묶음. #66 계측 계획을 evidence v4에 흡수
