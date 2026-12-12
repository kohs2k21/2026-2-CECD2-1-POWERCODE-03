Created: 2026-11-30T17:24:23+09:00
Updated: 2026-12-13T21:00:00+09:00
Author: Claude Code (Detector 세션 builder)
Status: draft — 계약·DB(migration 035·036)·Detector 판정 작업 구현, API·화면은 후속 구현

# 시계열 판정 계약 v1 (이상 ML 시계열 틀)

- 계약 버전: `trend-decision-v2`(12/13 — v1 + 17절 창 변화 규칙. v1 행·응답은 그대로 유효하고 v2는 더하기만 한다). 정의 대상: 시계열 틀(`frame=trend`) 모델의 판정 단위(키 × 1분 tick)·칸 규칙·판정 결과·근거(evidence)·이상 구간 묶음·PROCESS 판정과의 읽기 연결·등급·알림 `trend`·저장 표(migration 035)
- 소유: Detector. 공통 계약이므로 바꿀 때는 Trainer·API·WebUI 조율이 필요하다
- 관련 계약: 틀·방법 id·결과 코드는 [method-catalog.md](method-catalog.md) "틀·결과 코드·틀별 추천" 절, 활성 집합 틀당 1개·고정 시 불일치는 [model-version.md](model-version.md) "두 틀 — 활성 집합 규칙" 절, 시계열 모델 버전 산출물(창 설정·키 기준값·판정선)과 `executable.trend`는 model-version.md·method-catalog.md(Trainer 변경), PROCESS 판정 구조·등급·위험도는 [detection-decision.md](detection-decision.md), 원천 시각 해석은 [incidents.md](incidents.md) 3절, 작업 알림 방식은 [notifications.md](notifications.md) "작업 알림" 절
- 범위: 틀마다 모델 1개로 시나리오대로 동작하는 최소판. 뒤로 미룬 것은 15절
- 표기
  - **[확정 11/30 — 구현 전]**: 계약은 확정. API·화면 코드는 후속 구현 변경에서 적용
  - **[확정 11/30 — 구현: 판정 작업]**: Detector 판정 작업(`worker/detector/trend_runner.py`·`trend_store.py`, 16절)이 적용함. 같은 절의 API·화면 몫은 후속
  - **[구현 — migration 035]**: DB 표·제약·권한은 이 계약과 함께 들어감(`infra/migrations/035_trend_decisions.sql`, `infra/scripts/database-roles.sql` 035 블록). 판정 시각 색인은 `infra/migrations/036_trend_decision_time_index.sql`(6절)
  - **[제안]**: 판정 작업 구현에서 세부를 정하고 이 계약을 고친다

## 1. 판정 단위 [확정 11/30 — 구현: 판정 작업]

- 키 = (`source_id`, `adapter_type`, `process_id`). PROCESS 행의 `data_processes.adapter_type`·`process_id` 원문 문자열 그대로(빈 문자열·없음인 행은 어느 칸에도 넣지 않음)
- tick = 1분. tick `t`(UTC 분 경계, `tick_at`)의 창 = **`[t − W분, t)`**, W = `lookback_minutes` = 활성 시계열 모델 버전 산출물의 창 길이(`windowSpec.lookbackMinutes`). 이 계약판은 W 1~60만 다룬다(Trainer 후보 15·30·60이 모두 들어감, evidence 크기 상한 때문 — 7절)
- (키, `tick_at`)당 판정 1행(`run_trend_decisions`, 6절). 판정 주기 = tick마다 1회
- 원본: 시계열 판정은 활성 시계열 모델 버전의 원본(`ml_config_versions.source_id`) 하나만 본다(고객당 원본 1개)
- 판정 대상 키(tick마다): 모델 버전 산출물 키 표에 있는 그 원본의 키 ∪ 창 안 칸에 행이 하나라도 있는 키. 키 표에 있고 창 안 행이 0건인 키도 판정한다(0건 = 확인된 0, 2절)

## 2. 칸(bin) [확정 11/30 — 구현: 판정 작업]

- 칸 = 1분, **원천 시각** 기준. 완료 지표(완료 건수·처리시간·실패)는 `END_TIME`의 분, 유입 건수는 `START_TIME`의 분에 넣는다. `END_TIME`이 없거나 해석에 실패하면 완료 지표도 `START_TIME`의 분에 넣는다(11절 연결 칸 `b`의 정의 — END, 없으면 START — 와 같음). 그런 행은 처리시간을 계산할 수 없어 중앙값·p95에서만 빠진다
- 원천 시각 해석·시간대는 [incidents.md](incidents.md) 3절과 같다: 오프셋 있는 원문은 그 오프셋, 시간대 없는 원문은 원본 `clock_basis.status='verified'`이면 그 `timezone`, 아니면 가정 시간대 `Asia/Seoul`. 범위 넘침은 해석 실패. `decided_at`으로 대체하지 않는다(판정 시각은 칸이 아님). 칸 경계는 UTC 분 경계(시간대 오프셋이 분 단위라 같은 경계)
- 칸 닫힘: **서버 시각**으로 칸 끝 + `allowedLatenessSec`(120초)가 지나면 닫힌다
- 포함 규칙(판정 작업이 언제 돌든 결과가 같게): 칸에는 관측 수신 시각 **`data_observations.persisted_at` ≤ 그 칸의 닫힘 시각(칸 끝 + `allowedLatenessSec`)**인 행만 넣는다. 실행(`execution_id`)당 1건, 그 조건을 만족하는 리비전 중 최신. 창 마지막 칸의 닫힘 시각 = `evidence.window.watermarkAt`이므로 창 안 모든 행은 `persisted_at ≤ watermarkAt`이고, 마지막 칸은 정확히 `persisted_at ≤ watermarkAt`이다(앞 칸은 각자 더 이른 닫힘 시각 — 닫힌 칸 값이 뒤 tick에서 바뀌지 않게)
- 학습 쪽은 다르다: Trainer 학습 일괄 경로는 공용 칸 배정 함수를 **닫힘 검사를 끄고** 부른다(모든 행을 넣고 지연 도착 0). 과거 자료는 재생·재구축으로 `persisted_at`이 원천 시각보다 훨씬 늦기 때문이다. 그래서 운영 판정은 늦은 행이 빠진 만큼 학습 때보다 건수가 적게 잡힐 수 있고, 그 차이 중 일부는 `summary.lateRows`로 드러난다(`watermarkAt` 뒤에 저장된 행은 드러나지 않음). 정본은 [model-version.md](model-version.md)(Trainer 변경)이고 이 문서는 참조만 한다
- 지연 도착: 칸이 닫힌 뒤 저장된 행은 그 칸에 넣지 않고 **지연 도착 건수**로만 센다. 이미 저장한 과거 판정은 바꾸지 않는다(재판정 없음)
- 수집 범위 미확인 칸: 그 칸 닫힘 시각까지 원본 입력이 멈추지 않고 돌았음을 확인하지 못한 칸. 값을 0으로 바꾸지 않는다(확인된 0건만 0)
  - **최소판 기본 동작**: 수집 범위를 확인할 근거(표·판단 방법)가 정해지기 전까지 판정 작업은 모든 칸을 확인된 칸으로 보고(0건은 0) `coverage_unknown`을 내지 않는다. 근거가 정해지면 이 절을 고치고 그때 사유를 켠다. 사유 값 목록·DB CHECK에는 그대로 남긴다
  - 한계: 그동안은 수집이 멈춘 구간의 0건이 확인된 0으로 보여 정상(또는 건수 급감 이상)으로 판정될 수 있다
- 칸 값(키 × 칸): 유입 건수, 완료 건수, 처리시간(`END_TIME − START_TIME`, ms) 중앙값·p95, 실패 건수(완료 행 중 상태 `F`), 실패 비율(실패 / 완료, 완료 0이면 없음). 처리시간을 계산할 수 없는 완료 행은 중앙값·p95에서만 뺀다
- tick 만들기: tick `t`는 창의 마지막 칸(`[t − 1분, t)`)이 닫힌 뒤, 곧 서버 시각 ≥ `t + allowedLatenessSec`일 때 계산한다. 판정 작업은 마지막으로 만든 tick 다음부터 닫힌 tick까지 차례로 만든다. 시계열 모델을 활성화한 뒤 처음 닫힌 tick부터 시작한다(활성화 전 tick은 만들지 않음 — 첫 tick = 이력 시작 뒤 첫 분 경계). 멈췄다 다시 시작할 때의 따라잡기 상한·건너뛴 tick 처리는 16절

### 2.1 공용 모듈·상수

- 칸 배정·칸 닫힘·지연 건수·`not_ready` 사유·피처·구간 묶음의 **순수 함수**는 공용 모듈 `server/worker/trend_aggregation.py`(Trainer 변경이 초안을 쓰고 Detector가 소유, DB 입출력 없음 — Trainer는 기간 일괄, Detector는 증분으로 호출)에 두고, 두 호출이 같은 결과를 내는지는 시험 벡터 `server/contracts/trend-aggregation-vectors.json`으로 고정한다. 시험 벡터는 닫힘 검사를 켠 경우(운영 판정)와 끈 경우(학습 일괄)를 모두 다룬다. 이 계약과 모듈이 다르면 이 계약이 정본이며 모듈·벡터를 고친다
- 상수(이 계약이 정본, 바꾸면 계약 변경)

| 이름 | 값 | 뜻 |
|---|---|---|
| `BIN_MINUTES` | 1 | 칸 길이·tick 간격(분) |
| `ALLOWED_LATENESS_SEC` | 120 | 칸 닫힘 = 칸 끝 + 이 초(서버 시각). 모델 버전 `windowSpec.allowedLatenessSec`와 다르면 활성화 거절(`window_lateness_mismatch:<methodId>`, model-version.md — Trainer 변경) |
| `LOOKBACK_MINUTES_MAX` | 60 | 이 계약판의 W 상한(DB CHECK 1~60, 두 표 모두) |
| `EPISODE_GAP_MINUTES` | 10 | 구간 묶음 틈 상한(8절) |
| `MIN_TRAFFIC` | 1차 값 5 | `insufficient_traffic` 기준. 판정은 모델 버전 산출물 `fit.json` `minTraffic` 값을 따른다(1차 값 5, 이 계약은 그 값을 고정하지 않음) |
| `EVIDENCE_MAX_BYTES` | 16,384 | evidence 직렬화 상한(DB CHECK, 7절) |
| `FEATURE_VALUES_MAX` | 64 | evidence 피처 값 개수 상한 |

## 3. 판정 결과 [확정 11/30 — 구현: 판정 작업]

- `status`: `succeeded`(점수 계산) / `not_ready`(데이터 부족으로 판정 불가) / `failed`(판정 불가 — 틀 불일치·계산 실패)
- `anomalous`: `succeeded`일 때만 `true` / `false`. 판정선: `direction=higher_is_anomaly`이면 `score ≥ threshold`일 때 `true`(`lower_is_anomaly`이면 `score ≤ threshold`). `threshold`는 산출물 `fit.json`의 `threshold.value`(Decimal 문자열)를 읽은 값. 그 밖은 없음(NULL). 화면 "이상 징후" = `anomalous=true`(9절)
- `code`: `anomalous=true`일 때만, 방법의 카탈로그 `resultCode`(예 `ml:trend-iforest` → `ML_TREND_IFOREST`)
- `score`·`threshold`·`direction`: `succeeded`일 때만. 이름은 PROCESS 판정 ML `scoreDetail`과 같다(`direction` = `higher_is_anomaly`|`lower_is_anomaly`)
- `cause`(값 목록 확정)

| status | cause | 뜻 |
|---|---|---|
| `not_ready` | `coverage_unknown` | 창 W칸 중 수집 범위 미확인 칸이 있음(최소판은 내지 않음 — 2절) |
| `not_ready` | `new_key` | 모델 버전 산출물 키 표에 없는 키(학습에서 보지 못함). 그 모델 버전으로는 계속 `new_key`이고 재학습으로 키 기준값이 생기면 점수 |
| `not_ready` | `insufficient_history` | 세부 `evidence.notReady.detail`: `window` = 창이 이력 시작보다 앞섬(`tick_at − W분 <` 이력 시작) / `reference` = 키 표에는 있으나 키 기준값 median이 null(학습 기간 활동 칸 미달). 둘 다 맞으면 `reference`. 이력 시작 = 그 시계열 모델 버전이 활성 집합에 들어간 리비전의 적용 시각 = 스냅샷 항목 `activatedAtRevision` 리비전의 `ops_active_model_set_revisions.changed_at`(운영 수집 범위 확인이 시작된 시점, 판정 작업 재시작과 무관) |
| `not_ready` | `insufficient_traffic` | 창 유입 `arrivals_w`(창 W분 PROCESS 행 수, 유입 칸 합) < `minTraffic`(산출물 값, 2.1절) **이고** 키 기대 건수 `expectedCountW`(산출물 키 표) < `minTraffic`. `expectedCountW`가 없으면 미만으로 본다 |
| `failed` | `frame_mismatch` | 고정 시 시계열 틀 항목의 스냅샷 `frame` ≠ 카탈로그 `frame`(10절) |
| `failed` | `failure` | 계산 실패. 세부 `failure_code`: `artifact_invalid`(산출물 없음·해시·형식·버전 불일치) · `invalid_score`(점수가 유한하지 않음) · `exception`(그 밖) |

- 우선순위: `frame_mismatch` → `failure` → `coverage_unknown` → `new_key` → `insufficient_history` → `insufficient_traffic` → 점수. 앞 조건이 맞으면 뒤는 보지 않는다
- `failure_code`는 `cause=failure`일 때만. 목록은 PROCESS 판정 `failureCode`(detection-decision.md 11.6) 중 시계열에 맞는 것만 쓴다(`invalid_rule_definition`·`invalid_threshold`는 룰 전용이라 없음)
- `not_ready`·`failed`를 정상으로 바꾸지 않는다(PROCESS 판정과 같은 원칙)

## 4. 실행 가능·판정 행이 없는 경우 [확정 11/30 — 구현: 판정 작업]

- 시계열 틀에 활성 모델이 없거나, 그 방법이 실행 가능하지 않으면(카탈로그 `executable.trend`가 true가 되기 전, 또는 판정 작업이 없음) **판정 행을 만들지 않는다**. 화면 시계열 자리 = "판정 준비 중". `executable.trend`는 Trainer 변경(method-catalog.md)이 추가한다
- 판정 행이 없는 회차에도 판정 작업은 **남은 열린 구간을 닫는 일만은 한다**
  - 실행할 시계열 모델이 없거나(운영에서 빠짐) 실행할 수 없으면, 모든 키의 열린 구간을 모두 닫는다
  - 활성 시계열 버전이나 W가 바뀌었으면, 그 회차 모델(버전·W)과 다른 열린 구간을 모두 닫는다(8절)
- 판정 작업: 16절. 시계열 모델이 없거나 실행할 수 없는 회차는 열린 구간 존재 조회 1번만 하고, 열린 구간이 없으면 판정·구간 표에 쓰는 것이 0건이다(잠금도 잡지 않음)

## 5. 활성 집합 고정 [확정 11/30 — 구현: 판정 작업]

- 판정 작업은 회차마다 운영 상태(`ops_operational_state`)를 한 번 읽어 활성 집합 리비전을 고정하고, 스냅샷의 시계열 틀 항목(`frame`, 없으면 `row`로 읽으므로 시계열 항목은 `frame='trend'`인 것)을 그 회차의 모델로 쓴다. 판정 행 `active_model_set_revision` = 그 리비전, `model_version_id` = 그 항목의 `configVersionId`, `method_id` = `ml:<modelKey>`
- 회차 안의 tick은 모두 같은 리비전을 쓴다. 행 틀(PROCESS 판정)과는 따로 고정한다(서로 기다리지 않음)

## 6. 표 `run_trend_decisions` [구현 — migration 035·036]

| 열 | 형식 | 규칙 |
|---|---|---|
| `id` | bigint identity PK | |
| `source_id` | uuid NOT NULL → `ops_sources` | |
| `adapter_type`, `process_id` | text NOT NULL, 빈 문자열 금지 | 키(1절) |
| `tick_at` | timestamptz NOT NULL | UTC 분 경계(CHECK). 창 끝(포함 안 함) |
| `lookback_minutes` | integer NOT NULL, 1~60 | W |
| `method_id` | text NOT NULL | `ml:<key>` 형식(CHECK `^ml:[a-z0-9][a-z0-9_-]{0,62}$`). 보통 `ml:trend-<algo>`이다. 틀 접두를 DB에서 강제하지 않는 이유는 `frame_mismatch` 행(카탈로그상 다른 틀 방법, 예 `ml:iforest` — 10절)과 방어용이다. 접두 없는 시계열 방법 `ml:eif`는 실행 불가라 판정 행을 만들지 않는다(4절) |
| `model_version_id` | uuid NOT NULL → `ml_config_versions` | |
| `frame` | text NOT NULL = `'trend'` | 스냅샷 항목의 `frame`(카탈로그 값이 아님 — 시계열 틀 항목이라 늘 `trend`) |
| `active_model_set_revision` | bigint NOT NULL → `ops_active_model_set_revisions` | 5절 |
| `status` | text NOT NULL | 3절 |
| `anomalous` | boolean | `succeeded`일 때만 NOT NULL |
| `code` | text | `anomalous=true` ⇔ NOT NULL, `^ML_[A-Z0-9_]{1,64}$` |
| `cause` | text | 3절 표, `succeeded`면 NULL |
| `failure_code` | text | `cause='failure'` ⇔ NOT NULL |
| `score`, `threshold` | double precision | `succeeded` ⇔ NOT NULL, 유한 |
| `direction` | text | `succeeded` ⇔ NOT NULL |
| `episode_id` | bigint → `run_trend_episodes` | `anomalous=true` ⇔ NOT NULL(이상 tick만) |
| `evidence` | jsonb NOT NULL | 객체, 직렬화 16,384바이트 이하(7절) |
| `decided_at` | timestamptz NOT NULL DEFAULT `clock_timestamp()` | 서버 시각 |

- v2(17절, migration 039): `method_id`에 창 변화 규칙 id(`soft:…`)도 들어가고, 생성 열 `method_family`(`ml:*` = `'ml'`, 그 밖 = `method_id`)와 `rule_set_revision`·`reference_id` 열이 더해졌다. 아래 유일 키는 `(…, tick_at, method_family)`가 됐다 — ML 행은 지금과 같이 키 × tick 1행이다
- 유일: `(source_id, adapter_type, process_id, tick_at)`. 같은 tick을 다시 처리해도 `INSERT … ON CONFLICT DO NOTHING`으로 첫 결과를 남긴다(과거 판정 불변). 판정 INSERT가 `RETURNING`으로 행을 돌려준 경우(실제로 들어간 경우)에만 그 tick으로 구간을 열거나 갱신한다(`anomalous_ticks`·`max_score`·`last_anomalous_tick_at`·`not_ready_minutes`). 0행이면 구간을 건드리지 않는다. 그래서 **그 tick으로 하는 모든 구간 닫기(8절 (a))·열기·갱신과 판정 INSERT**를 savepoint 하나로 묶고, 판정 INSERT가 0행이면 그 savepoint로 되돌린다(앞 구간을 닫은 동작까지 함께 되돌림). 런타임 역할에는 INSERT만 있다(UPDATE·DELETE 없음)
- 색인: 유일 키(키·tick 범위 조회 — PROCESS 판정 연결·구간의 tick 목록), `episode_id`(부분 색인), `(model_version_id, decided_at)`(036 — API 운영 상태 집계, 모델 버전 + 최근 1시간·24시간, 12.1절)

## 7. evidence `trend-evidence-v1` [확정 11/30 — 구현: 판정 작업, 키 이름 확정]

- camelCase. WebUI·API가 키 이름 그대로 쓴다. 시각은 ISO 8601 UTC(`Z`) 문자열, 숫자는 유한 값(반올림 자릿수는 공용 모듈)

- 예시(W=3으로 줄임, 피처 이름·값은 예시, 레시피·집계 규칙 버전은 1차 값 `trend-features-v1`·`trend-aggregation-v1`). 둘째 칸 미확인·`coverageUnknownBins: 1`은 형식 예시 — 최소판에서는 나오지 않음(2절)

```json
{
  "schemaVersion": "trend-evidence-v1",
  "window": {"start": "2026-11-30T07:57:00Z", "end": "2026-11-30T08:00:00Z", "lookbackMinutes": 3, "binMinutes": 1,
             "allowedLatenessSec": 120, "watermarkAt": "2026-11-30T08:02:00Z", "timezone": "Asia/Seoul", "timezoneAssumed": true},
  "summary": {"binCount": 3, "arrivals": 27, "completions": 26, "lateRows": 2, "coverageUnknownBins": 1},
  "bins": {"arrivals": [14, null, 13], "completions": [12, null, 14], "elapsedMedianMs": [120.5, null, 118.0],
           "elapsedP95Ms": [480.0, null, 455.5], "failures": [0, null, 1], "failureRatio": [0.0, null, 0.0714]},
  "lastBin": {"binStart": "2026-11-30T07:59:00Z", "arrivals": 13, "completions": 14, "elapsedMedianMs": 118.0, "elapsedP95Ms": 455.5,
              "failures": 1, "failureRatio": 0.0714, "coverageUnknown": false},
  "notReady": null,
  "features": {"recipe": "trend-features-v1", "aggregationRuleVersion": "trend-aggregation-v1", "values": {"arrivalsSlope": 0.42, "elapsedP95Ratio": 1.7}}
}
```

| 키 | 뜻 |
|---|---|
| `schemaVersion` | `trend-evidence-v1` |
| `window.start`·`window.end` | 창 `[start, end)`. `end` = `tick_at`, `start` = `tick_at − lookbackMinutes분` |
| `window.lookbackMinutes`·`window.binMinutes`·`window.allowedLatenessSec` | 이 판정에 쓴 W·칸 길이·지연 허용 초 |
| **`window.watermarkAt`** | **칸 확정 시각** = 창 마지막 칸의 닫힘 시각 = `tick_at + allowedLatenessSec`(서버 시각 기준). 이 시각보다 늦게 저장된 행은 그 칸에 들어가지 않았다. API가 "늦게 도착" 판단에 쓴다(11절) |
| `window.timezone`·`window.timezoneAssumed` | 시간대 없는 원문에 붙인 시간대와 가정 여부(원본 `clock_basis`가 verified면 false) |
| `summary.binCount` | 창 칸 수(= `lookbackMinutes`) |
| `summary.arrivals`·`summary.completions` | 창 안 유입·완료 건수 합(미확인 칸 제외) |
| `summary.lateRows` | 지연 도착 건수: 창 안 칸에 속하는 행 중 그 칸 닫힘 시각보다 늦고 `watermarkAt` 이하에 저장된 행 수(결정적 — 판정 작업이 언제 돌았는지와 무관). 세는 단위는 관측 리비전 1개: START·END 칸 중 하나라도 늦게 도착해 빠졌으면 1건(두 칸 모두 빠져도 1건) |
| `summary.coverageUnknownBins` | 수집 범위 미확인 칸 수 |
| `bins.*` | 칸 값 배열. 길이 = `binCount`, `i`번째 = 칸 `[start + i분, start + (i+1)분)`. `arrivals`·`completions`·`elapsedMedianMs`·`elapsedP95Ms`·`failures`·`failureRatio`. 미확인 칸은 그 자리 값이 모두 `null`(그래서 `arrivals[i] = null` ⇔ 미확인). 처리시간이 없으면 `elapsedMedianMs`·`elapsedP95Ms` `null`, 완료 0이면 `failureRatio` `null` |
| **`lastBin`** | 창 마지막 칸(`[tick_at − 1분, tick_at)`)의 값 객체: `binStart`(칸 시작 시각), `arrivals`, `completions`, `elapsedMedianMs`, `elapsedP95Ms`, `failures`, `failureRatio`, `coverageUnknown`(boolean). 값 규칙은 `bins`의 마지막 자리와 같다(미확인 칸이면 `coverageUnknown=true`, 나머지 값 `null`). `bins`가 `null`인 0건 창에서도 있다(`arrivals`·`completions`·`failures` 0) |
| `notReady` | `{detail}` 객체 또는 `null`. `insufficient_history`일 때만 `{"detail": "window"}` 또는 `{"detail": "reference"}`(3절), 그 밖은 `null` |
| `features.recipe` | 피처 레시피 이름(버전 포함, 모델 버전 `windowSpec.featureRecipe`, 예 `trend-features-v1`) |
| `features.aggregationRuleVersion` | 칸 집계 규칙 버전(모델 버전 산출물 값) |
| `features.values` | 피처 이름 → 값(유한 숫자 또는 `null`), 최대 64개. 정규화 기준값(키 중앙값·척도)은 복사하지 않는다(모델 버전 id로 찾음) |

- 처리시간 이름: 기존 계약·피처 필드의 처리시간 이름(`elapsed_ms`, 방법 결과 `elapsedMs`)을 따라 `elapsed*`로 고정한다(`bins`·`lastBin` 같은 이름)
- `lastBin` 용도: API가 구간 그래프를 그릴 때 구간 tick 행마다 `lastBin`만 뽑아 시간순으로 잇고, 구간 시작 전 W분은 첫 tick의 `bins`로 채운다(행마다 `bins` 전체를 읽지 않아도 됨)
- 있음/없음
  - `window`·`schemaVersion`: 항상
  - `summary`·`bins`·`lastBin`: 칸을 모은 판정(모든 `succeeded`·`not_ready`, 집계 뒤 실패한 `failure`). `frame_mismatch`와 집계 전 실패는 `null`. 창 안 행이 0건이고 미확인 칸이 없으면 `bins`는 `null`(값이 모두 0 — `summary`로 그린다. 희소 키 행 크기를 줄이기 위함)
  - `features`: 피처를 계산한 판정(`succeeded`, `invalid_score`). 그 밖 `null`
  - `notReady`: `insufficient_history`일 때만 `{detail}` 객체. 그 밖(다른 `not_ready` 사유 포함) `null`
  - 위 7개 키(`schemaVersion`·`window`·`summary`·`bins`·`lastBin`·`notReady`·`features`)는 항상 싣고 없는 값은 `null`이다
- 크기 상한: DB 기준 **`octet_length(evidence::text)` ≤ 16,384**(jsonb를 문자열로 바꾼 UTF-8 바이트 수, DB CHECK). jsonb 문자열은 `", "`·`": "` 구분자가 붙는다. 어림(구분자 포함): `bins` 6열 × 60칸 × (값 13자 + 구분자 2) ≈ 5.4KB + `features` 64개 × (이름 64자 + 따옴표·구분자 6 + 값 약 18자) ≈ 5.6KB + `window`·`summary`·`lastBin`·`notReady`·레시피 이름 약 1.1KB ≈ 12.1KB. 최악의 경우(W=60, 모든 칸 값 13자, 피처 64개·이름 64자, 레시피 이름 64자, `notReady` 객체 포함)를 PostgreSQL 17에서 잰 값은 **12,094바이트**, 상한 대비 여유 4,290바이트(약 26%). 칸 값 13자 이하는 공용 모듈의 반올림 함수가 보장한다(전제). W=120이면 같은 조건에서 상한을 넘는다(그래서 W 상한 60)
- 판정 작업은 쓰기 전에 같은 방식(jsonb 문자열 표기 기준 바이트 수)으로 재고, 숫자 표기 차이에 대비해 여유를 둔다. 넘으면 `failed`/`failure`/`exception`(`bins`·`lastBin`·`features` `null`)으로 남긴다
- 기여도(피처별 영향)는 없음(뒤로 미룸). 키를 더할 때는 새 키로 더하고 기존 키 뜻은 바꾸지 않는다

## 8. 이상 구간 묶음 [확정 11/30 — 구현: 판정 작업]

- 같은 키(+ 같은 모델 버전·W)의 이상 tick(`anomalous=true`, 이하 T)을 구간 1개로 묶는다. 시계열 이상 목록 1행 = 구간 1개 = 알림 1건
- 틈 = 앞 T tick과 다음 T tick 사이의 분 수(`(다음 − 앞)/1분 − 1`). 사이의 정상(N) tick, `not_ready`·`failed` tick, **tick이 만들어지지 않은 분도 틈에 센다**
  - 틈 ≤ `EPISODE_GAP_MINUTES`(10)이면 앞 구간에 이어 붙인다
  - 마지막 T 뒤로 T 없이 10분을 넘기면(T가 아닌 tick `t`에서 `t − 마지막 T ≥ 11분`) 닫는다. 닫은 뒤의 T는 새 구간을 연다
  - 경계 예: 10:00 T → 10:11 T면 틈 10분 = 이어짐. 10:00 T → 10:11 tick이 T 아님 = 닫힘
- 구간 안의 `not_ready` 분은 따로 센다(`not_ready_minutes` = 첫 T ~ 마지막 T 사이 `not_ready` tick 수). 화면·평가가 "모름이 섞인 구간"을 구분한다
- **연구 평가 코드와 다르다**: 연구 장기 추세 평가의 구간 묶음은 두 양성 사이에 판정 불가 tick이 하나라도 있으면 끊는다. 여기서는 끊지 않는다. 수집이 듬성듬성하면 같은 이상이 여러 구간으로 쪼개져 알림과 "하루 오탐 알림 수"가 부풀기 때문이다. 이 규칙은 새 시계열 틀에만 쓰고 연구 평가 코드는 바꾸지 않는다
- 닫는 경우를 밝혀 둔다
  - (a) 따라잡기: 판정 작업이 멈췄다 다시 시작해 tick을 건너뛰면 "T가 아닌 tick으로 닫기"가 일어나지 않은 채 구간이 열려 있을 수 있다. 다음 T tick이 왔을 때 틈이 10분을 넘으면 **같은 트랜잭션에서 앞 구간을 먼저 닫은 뒤 새 구간을 연다**(키당 열린 구간 1개 부분 UNIQUE 때문에 이 순서). 앞 구간의 `closed_at`은 `clock_timestamp()`로 쓴다
  - (b) 모델 변경: 활성 시계열 버전 교체·운영에서 빼기·실행 불가·W 변경이면 열린 구간은 이어 붙이지 않는다. 판정 작업은 회차 처음에 그 회차 모델과 다른 열린 구간을 닫은 뒤 tick을 처리하고, 활성 모델이 없는 회차도 닫기만은 한다(4절)
- 시각: 구간의 `opened_at`(DEFAULT)·`closed_at`은 모두 **`clock_timestamp()`**로 쓴다. `closed_at`에 `now()`(트랜잭션 시작 시각)를 쓰면 한 트랜잭션이 여러 tick을 처리할 때 그 트랜잭션 안에서 연 구간을 닫는 순간 `closed_at < opened_at`이 되어 `run_trend_episodes_closed_check`에 걸린다
- 키 일치: 구간의 키 3개(`source_id`·`adapter_type`·`process_id`)와 그 구간을 가리키는 판정 행(`episode_id`)의 키는 같아야 한다. DB에서는 강제하지 않고 판정 작업이 보장한다
- 구간을 열 때: 같은 트랜잭션에서 구간 행을 INSERT한 뒤 그 id로 판정 행을 INSERT한다. 열려 있는 동안 T마다 `last_anomalous_tick_at`·`anomalous_ticks`·`max_score`(·사이 `not_ready_minutes`)를 갱신하고, 닫을 때 `status='closed'`·`closed_at`을 쓴다

### 8.1 표 `run_trend_episodes` [구현 — migration 035]

| 열 | 형식 | 규칙 |
|---|---|---|
| `id` | bigint identity PK | 단조 증가, SSE `trend` 순번(12절) |
| `source_id`, `adapter_type`, `process_id` | 키 | 판정 표와 같음 |
| `method_id`, `model_version_id`, `lookback_minutes` | 구간을 연 모델 | 판정 표와 같은 CHECK·FK |
| `opened_at` | timestamptz NOT NULL DEFAULT `clock_timestamp()` | INSERT 트랜잭션의 서버 시각 = 알림 시각 |
| `first_tick_at`, `last_anomalous_tick_at` | timestamptz NOT NULL | 첫·마지막 T tick(분 경계, 처음 ≤ 마지막) |
| `status` | `open`\|`closed` | 키당 열린 구간 최대 1개(부분 UNIQUE) |
| `closed_at` | timestamptz | `closed` ⇔ NOT NULL, ≥ `opened_at` |
| `anomalous_ticks` | integer ≥ 1 | T tick 수 |
| `not_ready_minutes` | integer ≥ 0, 기본 0 | 구간 안 `not_ready` 분 |
| `max_score` | double precision NOT NULL, 유한 | T tick 점수 최댓값 |

- 색인: `(opened_at DESC, id DESC)`(알림·목록), `(source_id, adapter_type, process_id, opened_at DESC)`(키별), 열린 구간 부분 UNIQUE
- v2(17절, migration 039): `method_family`·`rule_set_revision`·`reference_id`·`severity` 열, `model_version_id` NULL 허용(규칙 구간). 열린 구간 부분 UNIQUE = `(키, method_family)` — ML 가족 1개 + 규칙마다 1개

## 9. 등급·위험도 [확정 11/30 — 구현 전]

- 시계열 T = **이상 징후**(ML, detection-decision.md 8절의 `anomaly_sign`과 같은 화면 등급). 위험도는 ML 규칙대로 단계 없음(`riskLevel=null`, detection-decision.md 6절). N = 정상, `not_ready`·`failed` = 미판정
- PROCESS 판정 상세의 "당시 운영 머신러닝 모델"(`mlModels`, analysis-ui.md)에는 `frame=row` 모델만 보인다. 그 판정 시점 활성 집합 스냅샷에 시계열 항목이 있어도 그 판정에 쓰이지 않았다(시계열 결과는 11절 연결 자리에서만 보임)
- PROCESS 판정의 `composite`·`k`·등급·위험도는 시계열 결과로 바뀌지 않는다. 시계열 모델은 PROCESS 판정 방법이 아니다(`n_ml` = 행 틀 모델 수, detection-decision.md 6절)
- 사건(층 C) 구성원은 PROCESS 판정만이다(incidents.md). 사건과 시계열 구간의 연결은 뒤로 미룬다

## 10. 고정 시 frame 불일치(시계열 쪽) [확정 11/30 — 구현: 판정 작업]

- model-version.md "두 틀 — 활성 집합 규칙" 절의 "고정 시 불일치" 중 `trend` 쪽 기록 형식을 이 절이 정한다. 시계열 틀 항목의 스냅샷 `frame`과 Detector 이미지의 카탈로그 `frame`이 다르면 그 회차의 **모든 판정 대상 키·tick을 `status=failed`, `cause=frame_mismatch`로 저장**한다(결과·점수·코드·구간 없음, evidence는 `window`만). 행 판정(PROCESS)은 계속한다
- 불일치 항목을 다른 틀로 옮겨 실행하지 않는다. `lookback_minutes`는 버전 행 `training_settings.windowSpec.lookbackMinutes`에서 읽고, 그것도 읽지 못하면 판정 행 없이 회차를 실패로 남긴다(경고 로그)
- 카탈로그에 없는 방법은 다르다: 행 판정과 같이 실행 불가로 보고 판정 행을 만들지 않는다(4절)

## 11. PROCESS 판정과의 연결 — 읽을 때만 [확정 11/30 — 구현 전]

- 저장 연결은 없다(판정 행·evidence에 서로의 id를 넣지 않음). API가 읽을 때 찾는다
- 연결 대상: PROCESS 판정 관측의 원천 `END_TIME`(없거나 해석 실패면 `START_TIME`)을 2절 규칙으로 해석해 분으로 자른 값을 `b`라 하면, 같은 키의 **`tick_at = b + 1분`** 행(그 행이 속한 칸을 처음 포함한 tick). 그 행에 `episode_id`가 있으면 구간도 함께 보인다
- 화면 상태 4개
  - `구간 판정 전`: 연결할 판정 행이 아직 없음(칸이 안 닫혔거나 tick 전). 시계열 활성 모델이 없거나 실행 불가면 같은 자리를 "판정 준비 중"으로 보인다(4절)
  - `정상`: `succeeded` ∧ `anomalous=false`
  - `이상 징후`: `anomalous=true`
  - `미판정(사유)`: `not_ready`·`failed`, 사유 = `cause`(`failure`면 `failure_code`). 원천 시각을 둘 다 읽지 못한 행은 연결할 칸이 없어 이 상태로 보인다(사유 "원천 시각 없음")
- 포함 판단: PROCESS 행 하나가 연결 tick(`b + 1분`)에 들어갔는지는 그 판정 관측의 `data_observations.persisted_at` ≤ 연결 tick의 `evidence.window.watermarkAt`으로 판단한다(연결 칸이 창 마지막 칸이라 2절 포함 규칙과 같다). 넘으면 "늦게 도착해 시계열 판정에 포함되지 않음"을 함께 보인다(상태는 그 tick 결과 그대로)
- 이 자리는 PROCESS 판정의 결과·등급·위험도를 바꾸지 않는다고 함께 표시한다
- 조회 비용: 판정 1건당 유일 키 색인 1회 조회

## 12. 알림 `trend` [확정 11/30 — 구현 전]

- 원천: 작업 알림(notifications.md "작업 알림" 절, 028)과 같은 방식 — 판정 이벤트(`run_decision_events`) 밖의 원천을 읽을 때 만든다. 구간 1개 = 알림 1건
  - 항목 키 `trend:<run_trend_episodes.id>`, 알림 시각 `notifiedAt` = `opened_at`, 사유 `reason` = `opened`(구간이 커지거나 닫혀도 다시 알리지 않음)
  - 미확인 = `opened_at` > max(시계열 모두 읽음 경계 `trend_read_through`, 그 구간 읽음 `read_through`). 모두 읽음은 응답의 `latestTrendAt`(대상 중 가장 늦은 `opened_at`)을 `trendThrough`로 보낸다(작업 알림 `latestJobAt`·`jobsThrough`와 같은 규칙). 항목 읽음 저장값 = 그 구간 `opened_at`
- 보이는 조건: 위험도가 없으므로 "단계 없음" 항목 — 사용자 설정 `includeUnrated=true` ∧ `include_trend=true`(기본 true)일 때만. `minRiskLevel`과 무관. **관리자 전용이 아니며 모든 사용자에게 보인다**. 메일 알림 대상이 아니다
- 쓰기: 알림을 위해 Detector가 따로 쓰는 것은 없다 — 구간을 열 때의 `run_trend_episodes` INSERT가 알림 원천이다(알림 항목 표 없음, 구간 갱신·닫기는 알림을 만들지 않음). 판정 작업은 쓰기 트랜잭션을 `pg_try_advisory_xact_lock(81744, 0)` 아래에서 하므로 구간 id 순서 = 커밋 순서
- 실시간: API가 구간 표를 id 순으로 읽고(id 커서, 방어로 `opened_at`을 조금 겹쳐 다시 읽음) SSE `trend` 이벤트 `{episodeId, sourceId, adapterType, processId, openedAt}`를 보낸다
- 저장(migration 035, API만): `ops_user_notification_settings.include_trend`, `ops_user_notification_cursors.trend_read_through`, `ops_user_trend_notification_reads(actor_id, episode_id, read_through, read_at)`
- API 응답 모양(항목 필드·정렬 순번·`unreadByType.trend`·SSE를 싣는 연결·설정 화면)과 notifications.md 개정은 WebUI 변경이 맡는다

### 12.1 운영 상태 지표 [확정 11/30 — 구현 전]

- 실행 단위: (키 × tick) 판정 행 1개(`run_trend_decisions` 1행)
- 완료 시각 p95: 판정 행의 `decided_at − evidence.window.watermarkAt`의 p95(칸 확정 뒤 판정이 저장되기까지 걸린 시간)
- 주의·점검 기준: `status='failed'`만 세는 것을 권고한다. `not_ready`(미판정)는 희소 키·새 키에서 흔한 정상 상태라 기준에 넣지 않는다. 화면의 기준값·문구 결정은 WebUI·사용자 몫
- 집계: API가 `run_trend_decisions`에서 직접 센다(별도 집계 표·Detector 쓰기 없음). 모델 버전 + `decided_at` 범위 조건은 색인 `(model_version_id, decided_at)`(6절, migration 036)을 쓴다

## 13. 권한·저장 [구현 — migration 035]

- `powercode_detector`: `run_trend_decisions` SELECT·INSERT, `run_trend_episodes` SELECT·INSERT·UPDATE, 두 identity 시퀀스 USAGE
- `powercode_api`: 두 표 SELECT, `ops_user_trend_notification_reads` SELECT·INSERT·UPDATE·DELETE(정리 DELETE). 022 두 열은 022 표 단위 권한
- Collector·Trainer·LLM 권한 없음. 적용 절차는 `infra/database/README.md` 035 절

## 14. 한계

- 칸 닫힘 직전에 저장 시각을 받고 판정 작업이 읽은 뒤 커밋된 행은 그 칸에 빠지고 지연 건수에도 잡히지 않을 수 있다(작업 알림 종료 시각과 같은 종류의 한계, 드묾). 판정 작업은 칸 b 닫힘 시각 + 2초에 (앞 읽기 끝 − 10초, b 닫힘 시각]을 읽은 뒤 곧바로 칸 b를 닫는다(16절). 그래서 칸 b에 들어갈 행은 저장 시각이 b 닫힘 이하여도 그 읽기 뒤에(대략 b 닫힘 + 2초 뒤) 커밋되면 b에서 빠진다. 다음 읽기의 10초 겹침이 다시 살리는 것은 그때 아직 열린 칸(b + 1 이후)에 들어갈 기여뿐이다
- 같은 실행의 리비전이 칸 닫힘 뒤 다른 칸으로 옮겨 기한 안에 저장되면, 판정 작업은 이미 닫힌 앞 칸 값을 바꾸지 않는다(2절). 공용 `aggregate_rows`를 창 전체에 한 번에 돌리는 계산(시험·재계산)은 앞 칸에서 그 기여를 빼므로 이 경우만 값이 다르다. 저장 시각이 더 늦은데 리비전 번호가 더 낮은 행도 같은 실행의 기여로 바꾸지 않는다(드묾). 같은 저장 시각의 리비전은 낮은 번호부터 읽는다(16절)
- 관측 읽기(서버 쪽 커서)는 커서를 연 시점의 스냅샷을 보고, 앞 리비전 조회는 READ COMMITTED의 별도 문장이라 새 스냅샷을 쓴다. 그래서 같은 실행의 낮은 리비전이 높은 리비전보다 늦게 커밋돼 커서를 연 뒤에 보이면, 더하지 않은 그 기여를 빼려 한다(16절 리비전 단서). 같은 칸·키에 빼려는 것과 같은 기여(유입 1건, 또는 같은 처리시간·실패 여부의 완료)가 없으면 방어 처리로 빼지 않고 경고 로그만 남겨 값이 맞는다. 있으면 다른 행의 기여가 1건 빠진다(드묾)
- (키, tick)마다 savepoint 1개를 쓰므로 키가 64개를 넘는 tick은 한 트랜잭션 안의 subtransaction이 64개를 넘는다(PostgreSQL 세션 캐시 초과 — 같은 트랜잭션을 보는 다른 세션의 가시성 검사가 느려질 수 있음). 키가 많아지면 묶음 단위 savepoint로 바꾼다
- 늦게 도착 판단은 PROCESS 판정 관측(리비전)의 저장 시각 기준이다. 같은 실행의 앞 리비전이 기한 안에 저장됐으면 칸에는 앞 리비전 값으로 들어가 있을 수 있다
- `END_TIME`이 START와 다른 분인 행이 START 칸은 닫혔고 END 칸은 아직 닫히기 전에 저장되면, 완료 지표(END 칸)에는 들어가고 유입(START 칸)에서는 빠진다(지연 도착으로만 셈, 드묾). END가 없거나 해석할 수 없는 행은 두 지표가 같은 START 칸이라 생기지 않는다
- `coverage_unknown` 최소판 미사용 동안 수집이 멈춘 구간의 0건은 확인된 0으로 보인다(2절)
- `new_key`는 재학습 전까지 풀리지 않는다(새 키·희소 키는 0건 중단을 잡지 못함)
- 판정 행 수 = 판정 대상 키 수 × 1,440/일. 보존 기간·정리는 아직 없다(15절)

## 15. 뒤로 미룸

- 희소 키 기준값(adapter_type 묶음 참조)과 사유 `reference_unavailable`
- 판정선 예산 곡선(하루 오탐 알림 수 기준 판정선), 적용 관문 세부 수치
- 정교한 구간 묶음 규칙(`not_ready` 간격 처리 등)
- 메일 알림(`trend`), 사건(층 C)과 구간 연결
- 기여도(피처별 영향), 분 단위 집계 표(집계 읽기가 느리면), 판정 행 보존 기간·정리, W 60분 초과(evidence 형식을 바꿔야 함)

## 16. 판정 작업 [구현 — Detector]

- 위치: `worker/detector/trend_runner.py`(회차·판정·evidence·구간 단계), `worker/detector/trend_bins.py`(칸 증분 집계), `worker/detector/trend_store.py`(SQL). 공용 집계 `worker/trend_aggregation.py`·점수 `worker/trend_model.py`는 import만 한다
- 실행: Detector 서비스(`detector.service`) 프로세스 안의 스레드 1개. compose 환경변수 `DETECTOR_TREND_ENABLED`(기본 켬, `infra/DOCKER_DEPLOYMENT.md`). 회차 예외는 로그 한 줄로 남기고 다음 회차에 새 연결·새 상태로 다시 시도한다(연속 실패면 대기를 2배씩, 최대 300초). 행 판정 작업자에 영향 없음
- 회차 하나만: 쓰기 트랜잭션은 모두 `pg_try_advisory_xact_lock(81744, 0)`을 먼저 잡고, 못 잡으면 그 회차를 쓰기 없이 건너뛴다. Detector 프로세스·컨테이너가 여럿이어도 쓰는 회차는 한 번에 하나다
- 회차 순서
  1. 운영 상태 고정(5절, `pin_operational_state` — 행 판정과 같은 검사). 고정에 실패하면 쓰기 없이 회차 실패
  2. 시계열 항목 없음·카탈로그에 없음·`executable.trend=false` → 4절(열린 구간 존재 조회 1번, 있으면 잠금 아래 닫기만). 시계열 항목 2개 이상(저장 검증을 거치지 않은 집합) → 쓰기 없이 회차 실패
  3. 버전 행·산출물 확인: 이력 시작(3절), W(버전 행 `training_settings.windowSpec.lookbackMinutes`), 산출물 2개 경로·SHA-256(DB 값, `detector/artifacts.verified_artifact_path`, fit은 `.json`). 방어 검사 — `fit.json`·`windowSpec`의 칸 1분·120초·W 1~60·두 W 같음, 집계 규칙·레시피 이름이 공용 모듈과 같음, `sourceId`·`methodId`가 버전과 같음, 판정선 유한·방향 2종, `minTraffic` 유한 수. 어긋나면 `failure`/`artifact_invalid`, 적재 중 그 밖 오류는 `failure`/`exception`. 버전·이력 시작·W를 읽지 못하면 판정 행 없이 회차 실패(경고 로그)
  4. 첫 트랜잭션: 잠금 → 8절 (b) 정리(그 모델과 다른 열린 구간 닫기, `frame_mismatch` 회차는 실행 불가와 같이 열린 구간을 모두 닫음) → 커서 맞추기. 그 뒤 tick마다 트랜잭션 1개: (잠금) → 칸 `tick − 1`까지 닫기 → 키별 판정 → (키, tick)마다 savepoint(구간 단계 + 판정 INSERT, 0행이면 되돌림) → 끝 정리(그 모델의 열린 구간 중 마지막 T ≤ tick − 11분 닫기 — tick이 없는 키 포함) → COMMIT
- 판정 대상 키(1절): 키 표 ∪ 창 안 관측 키. 실패 회차(`failure`)도 같다 — 키 표는 `fit.json` hash가 맞고 읽을 수 있으면 그 표(방어 검사에서 실패했어도 읽은 표), 못 읽으면 빈 표(관측 키만). `frame_mismatch` 회차도 같은 방식으로 키 표를 읽는다
- 진행(다음 tick): 모델(버전·W·원본·시간대)마다 메모리 커서를 두고 tick을 하나 처리할 때마다 하나 올린다. 판정 행이 0건인 tick(대상 키 0개 — 조용한 원본, 키 표 없는 실패 회차)도 진행이다. 새 프로세스·모델 변경·커서가 따라잡기 범위 밖이면 커서 = 범위 시작에서 상태를 새로 만들고, 범위 시작까지 칸을 채운 뒤 DB의 마지막 tick(판정 대상 키 = 키 표 ∪ 관측 키마다 유일 키 색인 1번 탐색)이 커서 이상이면 그 다음으로 옮긴다. 기존 상태도 회차마다 같은 탐색으로 다른 프로세스가 앞서 만든 tick을 건너뛴다. 범위 = [max(이력 시작 뒤 첫 분 경계, 닫힌 마지막 tick − 59), 닫힌 마지막 tick], 닫힌 마지막 tick = ⌊(서버 시각 − 120초) / 1분⌋(회차 처음 한 번). 키 표가 없고 관측도 없던 tick은 DB에 흔적이 없어 새 프로세스가 범위 시작부터 다시 돈다(판정 행이 없으므로 결과 같음)
- 따라잡기 상한 60 tick(1시간): 멈췄다 다시 시작하면 그보다 앞 tick은 만들지 않는다(만들지 않은 분은 구간 틈에 셈 — 8절, PROCESS 판정 연결은 "구간 판정 전"으로 남음). 이유: 다시 시작한 첫 회차의 관측 읽기를 W + 1시간(최대 2시간) 안에 두고, 한 시간보다 오래된 이상을 지금 시각(`opened_at`)의 새 알림으로 내지 않으며, 포함 규칙이 결정적이라 그 안의 tick은 늦게 만들어도 결과가 같기 때문. 회차당 15 tick까지 만든다
- 회차 간격: 남은 tick이 있으면 곧바로 다음 회차(운영 상태를 다시 고정), 없으면 다음 tick의 닫힘 시각(tick + 120초) + 2초에 맞춰 기다린다(1~60초). 잠금을 잃은 회차는 보통 간격. 2초는 칸 닫힘 직전 저장 시각을 받은 관측의 커밋을 기다리는 여유(14절)
- 칸 증분 집계(`trend_bins.BinWindow`)
  - 읽기: `data_observations`(층 `P`) ⋈ `data_processes`의 필요한 열 9개(관측 id·`persisted_at`·`execution_id`·`revision_no`·키·두 원천 시각·상태)만, `source_id` = 버전 원본, `persisted_at` 범위(색인 `data_observations_source_persisted_idx`(source_id, persisted_at) 범위 + `data_processes` 기본 키), (persisted_at, revision_no, id) 순, 서버 쪽 커서로 5,000행씩. 칸 b를 닫기 전에 (앞 읽기 끝 − 10초, b 닫힘 시각]을 읽고(겹친 행은 관측 id로 한 번만), 첫 읽기는 첫 칸 시작 − 5분부터
  - 행은 자기 칸(유입 = START 분, 완료 = END 분, END 없음·해석 실패면 START 분)의 열린 칸 누적값(건수, 완료 처리시간 값)에 더하고 버린다. 칸 닫힘 뒤 저장된 기여는 그 칸에 넣지 않고 지연 건수로만 센다(관측 리비전당 1). 앞으로 판정할 어떤 tick의 창에도 들지 않는 칸만 가리키는 지연 행은 어느 `lateRows`에도 들지 않으므로(7절) 받을 때 버린다. 원천 시각이 저장 시각보다 5분 넘게 앞선(미래) 칸 기여는 버린다(시계 차이 허용 폭, 메모리에 오래 남지 않게)
  - 칸 b는 b 닫힘 시각까지 읽은 뒤 한 번 닫아 키별 칸 값(`trend_aggregation.bin_values`)과 정렬된 처리시간(numpy)으로 남기고, 창 W칸(짧은 창 5칸 이상)만 둔다. 닫힌 칸 값은 바꾸지 않는다
  - 리비전: 실행마다 유입·완료 각각 기한 안 최신 리비전 1개(공용 규칙). 리비전 2 이상 행이 오면 그 실행의 앞 리비전을 DB에서 읽어(유일 키 (execution_id, revision_no) 색인, 서버 쪽 커서를 읽는 중에 같은 연결로 조회) 열린 칸의 앞 기여를 빼고 바꾼다. 읽는 순서 때문에 그 조회에 걸리는 앞 리비전은 모두 이미 읽어 더한 행이다. 단, 관측 읽기는 서버 쪽 커서를 연 시점의 스냅샷 기준이고 앞 리비전 조회는 READ COMMITTED의 별도 문장이라 새 스냅샷을 쓰므로, 커서를 연 뒤 커밋된 낮은 리비전은 예외다(아직 더하지 않은 행이 조회에 걸림 — 14절 한계). 없는 기여를 빼려 하면(방어 — 칸·키 항목이 없을 때 포함) 빼지 않고 경고 로그(`trend_bins_missing_contribution`)를 남긴다
  - 공용 모듈과 같은 값: 칸 b 값 = `aggregate_rows(b 닫힘 이하 저장 행, apply_lateness=True)`의 칸 b, 지연 건수 = `late_rows`, 창 변수 = `window_values`(분위수는 같은 순서 통계량 2개를 numpy로 골라 같은 식으로 보간). 다른 점은 14절 둘째 줄 1개. 시험 `worker/tests/test_trend_bins.py`
  - 메모리·CPU 경계: 메모리 = 열린 칸(약 2~3분)의 완료 처리시간 값(1개 약 40바이트) + 닫힌 W칸의 처리시간 값(1개 8바이트) + 겹침 읽기 id(10초분) + 창 변수 계산의 일시 몫(가장 큰 키의 창 처리시간 값 × 2 — 창을 한 번 이어 붙이고 반쪽 분위수에 한 번 더 복사, 창 p95는 제자리). 추정이 1.5GB(Detector 컨테이너 4GB 중 시계열 몫)를 넘으면 그 회차를 `failed`(`trend_capacity_exceeded:<추정 바이트>`)로 로그에 남기고 상태를 버린다(판정 행 없음). 행 1건은 읽을 때 한 번만 처리한다(소규모 측정 행당 약 5.5µs, DB 읽기 제외). tick마다 키별 창 변수는 닫힌 칸 값으로 계산(처리시간 값 1개당 약 24ns)
- evidence: 집계 뒤 실패(`failure` — 산출물 오류·`exception`·`invalid_score`·쓰기 대체 행)는 `summary`·`bins`·`lastBin`을 싣는다(`invalid_score`는 `features`도). 크기 초과는 `summary`만. 크기는 파이썬 `json.dumps`(구분자 `", "`·`": "`, UTF-8) 바이트 수가 16,384 − 1,024를 넘는지로 잰다
- 점수: 그 tick의 점수 낼 키를 한 번에 매긴다. 비유한 점수로 묶음이 실패하면 하나씩 다시 매겨 그 키만 `invalid_score`
- 로그(회차마다 한 줄, JSON): `{"event":"trend_round","status","reason","keys","ticks","decisions","lateRows","closedEpisodes","rowsRead","elapsedMs"}` — 키 수(tick당 최대), tick 수, 저장한 판정 수, `lateRows` 합, 읽은 행 수, 소요 ms
- 시험: 단위 `worker/tests/test_trend_runner.py`(가짜 저장소)·`worker/tests/test_trend_bins.py`(공용 모듈과 같은 값), DB `worker/tests/integration_trend_decision.py`(migration 034·035 적용 DB)

## 17. 창 변화 규칙(robust z) [v2 12/13 — 구현: migration 039·판정 작업·API]

룰 세트 v4의 `trendRules[]`([rule-set.md](rule-set.md) v4 절) — 이상 징후 규칙(SR)의 창 규칙 종류. 시계열 ML과 같은 키·tick·칸·창 특성(`trend-features-v1` 6개)·evidence를 쓰고, 점수만 다르다.

### 17.1 점수·판정

- z = 시계열 학습과 같은 공용 계산(`trend_aggregation.window_values` → `transform`(log1p) → `normalize`(1.4826 × MAD, `MAD_FLOOR`, ±10 자름)). 키 기준값(중앙값·MAD)은 규칙의 `referenceId` 행(`ops_trend_rule_references.document.keyReference`)
- 점수 = 최대 |z|(6개), 판정 `score ≥ threshold`(규칙 저장값), `direction = higher_is_anomaly`. 결과 코드 `SOFT_<규칙 id에서 'soft:' 뺀 대문자, '-'→'_'>`(예 `SOFT_TREND_ROBUST_Z_3F9A2C1D`)
- 사유(3절)는 같다. 다만 `insufficient_history`의 `window` 세부는 쓰지 않는다 — 규칙의 이력 시작(17.3)이 첫 판정 tick을 정하고, 창이 그보다 앞서도 관측 행은 있으므로 그대로 점수를 낸다. `reference`(키 표에 없음·기준값 null)·`new_key`·`insufficient_traffic`(문서 `minTraffic`)은 같다
- 기준값 문서가 형식·상수(공용 모듈 값)·SHA-256 검사를 통과하지 못하면 그 규칙의 대상 키를 `failed`·`failure_code = artifact_invalid`로 남긴다(4절과 같은 방식). 기준값 행이나 이력 시작 리비전을 읽지 못하면 그 규칙만 쓰기 없이 건너뛴다(회차 보고 `rules[].reason`)

### 17.2 판정 행·구간 행(migration 039)

| 열 | ML 행 | 규칙 행 |
|---|---|---|
| `method_id` | `ml:<key>` | 규칙 id(`^soft:…`) |
| `method_family`(생성) | `'ml'` | 규칙 id |
| `model_version_id`·`active_model_set_revision` | NOT NULL | NULL |
| `rule_set_revision` | NULL | 그 회차가 고정한 룰 세트 리비전(NOT NULL) |
| `reference_id` | NULL | 규칙의 기준값 행(NOT NULL) |
| `code` | `ML_…` | `SOFT_…` |
| `cause = frame_mismatch` | 가능 | 없음 |

- CHECK `run_trend_decisions_kind_check`·`run_trend_episodes_kind_check`가 위 표를 강제한다. 구간 행의 `severity` = 규칙 위험도(구간을 열 때 값, ML 구간 NULL)
- 유일 키 `(키, tick_at, method_family)`: 같은 키·tick에 ML 행 1개 + 규칙마다 1개. 열린 구간 부분 UNIQUE `(키, method_family)`
- evidence(7절)에 키 **`rule`**이 더해진다(규칙 행만, 7개 키 그대로 + 1): `{kind: "robust_z", maxAbsZ, threshold, exceeded: [{feature, z}]}` — `exceeded` = |z| ≥ 판정선인 특성, |z| 내림차순(같으면 특성 순서). 점수를 내지 못한 행은 `rule: null`

### 17.3 판정 작업(16절에 더함)

- 회차 = ML 단계(지금과 같음, ML 가족만 다룸) → 규칙 단계. 규칙 단계는 고정한 룰 세트의 켜진 `trendRules`마다 따로 상태(창·커서)를 두고 같은 잠금·tick 단위 savepoint로 쓴다. ML 모델이 없어도 규칙 단계는 돈다
- 이력 시작 = 규칙 `createdAtRevision` 리비전의 `saved_at`. 커서는 규칙 가족의 마지막 tick(없으면 이력 시작), 따라잡기 상한 60은 같다
- 규칙이 꺼지거나 지워지거나 `referenceId`가 바뀌면 그 규칙(또는 옛 기준값)의 열린 구간을 닫는다(쓰기 없음 회차에서도). 창 규칙 판독 실패(`trend_rules_error`)면 그 회차 규칙 단계는 쓰기 없이 끝난다. 행 판정(PROCESS)은 창 규칙을 쓰지 않는다
- 방법 수·`k`(detection-decision.md 6절)와 PROCESS 판정 결과·등급은 바뀌지 않는다(9절과 같음)

### 17.4 읽기(API)

- 구간 목록·상세: 항목에 `ruleSetRevision`·`referenceId`·`severity`, `methodName` = 그 구간을 연 리비전 스냅샷의 규칙 이름(ML = 카탈로그 이름). 상세 tick은 같은 방법 가족·같은 모델 버전·같은 기준값의 행만. tick에 `ruleSetRevision`·`referenceId`·`evidence.rule`
- PROCESS 판정 연결(11절): `tick`·`episode`는 ML 가족 행만 그대로, 더해서 `rules[]` = 같은 키·tick의 규칙 행(규칙 id 순, `{methodName, tick, episode}`)
- 알림 `trend`(12절): 규칙 구간도 같은 원천·같은 조건(위험도로 거르지 않음 — 시계열 알림은 `minRiskLevel`과 무관). SSE도 같다
- 운영 상태 시계열 집계(12.1절)는 모델 버전으로 거르므로 규칙 행을 세지 않는다

### 17.5 권한(039)

- `ops_trend_rule_references`: Trainer SELECT·INSERT, Detector·API SELECT. 두 판정 표 권한은 035 그대로

## 이력

- 2026-12-13(v2): 17절 신설 — 창 변화 규칙(robust z, 룰 세트 v4) 판정·저장(migration 039 생성 열 `method_family`·종류별 CHECK·유일 키 교체)·evidence `rule`·판정 작업 규칙 단계·API 읽기(`rules[]`)·알림. 6절·8.1절에 v2 한 줄

- 2026-11-30(후속 정리): migration 036 판정 시각 색인 `(model_version_id, decided_at)`(6절·12.1절), 16절 리비전 문장에 커서 스냅샷 단서와 14절 한계 한 줄, 칸·키 항목 자체가 없을 때도 빼기 경고 로그
- 2026-11-30(재검토 권고 반영): 같은 저장 시각 리비전은 낮은 번호부터 읽고 없는 기여 빼기는 경고만, 창 밖 칸만 가리키는 지연 행은 받을 때 버림, 메모리 추정에 창 변수 일시 몫, 14절 겹침 다시 읽기 문장(방금 닫힌 칸에 들 행은 읽은 뒤 커밋되면 빠짐)
- 2026-11-30(판정 작업 검토 반영): 16절 칸 증분 집계(행을 한 번만 처리, 메모리 경계·상한), 진행 커서(판정 행 0건 tick도 진행), 실패 회차 대상 키·evidence(`summary`·`bins`·`lastBin`), 14절 한계 3줄(겹침 읽기 10초, 닫힌 칸 뒤 리비전, 키 64개 초과 savepoint)
- 2026-11-30(판정 작업 구현): 16절 신설(판정 작업 위치·회차 하나만·따라잡기 상한 60·회차당 15·관측 증분 읽기·로그), 1·2·3·4·5·7·8·10절 표기 "구현: 판정 작업", `notReady.detail` 둘 다면 `reference`, evidence `notReady` 있음/없음, `minTraffic` = 산출물 값(1차 값 5), `method_id` 접두 미강제 이유, `frame` = 스냅샷 frame, 학습 쪽 늦은 행 문장
- 2026-11-30(PR 대조 반영): `method_id` CHECK를 `ml:<key>` 형식으로 넓힘(시계열 방법 `ml:eif`·`frame_mismatch` 행), END 없는 행의 완료 칸 = START 분, `insufficient_history` 이력 시작(활성화 리비전 `changed_at`)·세부 `notReady.detail`, 판정선 `score ≥ threshold`, `insufficient_traffic` 두 조건, 구간·판정 키 일치는 작업이 보장, 예시 값 1차 값으로, savepoint 범위·`lateRows` 문장·시험 벡터·반올림 전제
- 2026-11-30(재검토 반영): W 상한 120 → 60(migration 035 두 표 CHECK, 크기 실측 12,057바이트), 구간 시각 `clock_timestamp()` 고정·tick 단위 savepoint, 4절 닫기 문장, 예시 표시, `lateRows` 단위(관측 리비전), 학습 쪽 닫힘 검사 끔 참조
- 2026-11-30(검토 반영): `lastBin` 추가, 처리시간 이름 `elapsed*`로 고정, 포함 규칙(`persisted_at` ≤ 칸 닫힘 시각, 마지막 칸 = `watermarkAt`)·`coverage_unknown` 최소판 미사용·구간 닫기 두 경우·`ON CONFLICT` 0행이면 구간 갱신 없음·evidence 크기 재는 방식·운영 상태 지표·`mlModels` 원칙·한계 2줄
- 2026-11-30: 초안(사용자 11/30 "디텍터/트레이너 구현" 지시, 틀마다 모델 1개 최소판). 판정 단위·칸·결과·evidence 키·구간 묶음·PROCESS 연결·알림 `trend` 확정, migration 035(두 표·알림 표 1개·022 열 2개)·역할 스크립트 반영. 판정 작업은 후속 구현
