Created: 2026-11-13T15:40:00+09:00
Updated: 2026-12-14T17:41:00+09:00
Author: Claude Code — Detector 세션(builder), 12/14 개정 프로토콜 단계 구성 작업 builder
Status: draft — 실험 기능 설계. **12/14 개정: 새 형식(단계 구성, 0·11~21절)이 우선**, 이전 형식(채널 경로, 3~6절)은 계속 읽고 판정. 이전 형식 구현 상태는 10절

# 프로토콜 규칙(정상 프로토콜) Detector 설계 초안 (실험 기능)

- 범위: 룰 설정 › 프로토콜 설정에 저장하는 인터페이스별 정상 프로토콜(`protocolRules[]`)의 판정 의미. **새 형식**(단계 구성 `stages`, 방법 버전 `protocol-stages-v1`) — 구성 만들기·비교·처음 보는 인터페이스·알림 근거 v2·알림 묶음(0·11~21절). **이전 형식**(채널 경로 `paths`, 방법 버전 `protocol-path-v1`) — 경로 정의, 미등록 인터페이스 처리, 알림 근거 v1, 룰 세트 hash v3 포함 방식(3~6절). 그리고 룰 세트 v3 판정 전체(관계 규칙·`hard:transaction-failed`·프로토콜 규칙·재판정)의 Detector 구현 계획(10절)
- 별도 문서로 둔 이유: [relation-rules.md](relation-rules.md)는 이미 단계 단위 규칙(kind 4종)·재판정·hash v3를 한 문서에 담아 길다. 프로토콜 규칙은 저장 단위(인터페이스 1개 = 항목 1개)·화면·알림이 따로라 새 문서로 두고, **판정 자리·입력 읽기·재판정·보류 기록 형식은 relation-rules.md 절을 그대로 참조**한다. relation-rules.md에는 교차 참조만 더한다
- 소유: Detector(판정·보류 사유·evidence). 룰 세트 저장·검증은 API([rule-set.md](rule-set.md)), 화면·알림 버튼은 WebUI, 관측 경로 초안 집계는 Trainer, CHECK·hash 저장 형식은 DB. 그래프 어휘·없음 판정은 [process-graph.md](process-graph.md)
- 근거 코드: `5aaa813`(origin/dev). 이 문서가 인용한 Detector 파일은 relation-rules.md 기준 커밋 `e038b5e`와 같다. 짧은 파일명은 `server/worker/detector/` 아래
- 표기: **[확정 11/13 사용자]**·**[확정 12/14 사용자]** 사용자 결정 / **[총괄 결정 12/14]** 사용자 결정에서 나온 세부를 총괄이 정함 / **[총괄 결정 12/14, 사용자 확인 대기]** 사용자 확인 전이라 되돌릴 수 있게 둔 것 / **[제안]** 이 문서가 고른 값 / **[확인 필요]** 데이터로 확인할 사실

## 0. 12/14 개정 — 단계 구성 비교 (새 형식이 우선)

- 사용자 결정 [확정 12/14 사용자]
  1. 비교 단위를 채널 순서에서 **단계 구성**으로 바꾼다. 구성 = 거래의 PROCESS 단계 집합 {(`process_id`, `depend_process_id`, `adapter_type`, `channel_id`)}. 11/13 결정 "경로 = 거치는 채널 순서"(1절)를 바꾼다
  2. 어긋남을 두 단계로 나눈다. (가) 아는 단계의 앞 단계·어댑터·채널이 바뀌었거나 그 인터페이스에 없던 단계가 있음 / (나) 아는 단계들의 조합만 처음 봄(약하게, 참고)
  3. 보조 행(`PROCESS_COUNT`에 들어가지 않는 행)은 비교에서 뺀다. 이름 끝(`_STUB`·`_DEV`·`_GW`)은 코드에 박지 않고 룰 세트 설정 `protocolOptions.auxiliarySuffixes`로 둔다
  4. 행이 빠진 거래(셀 단계 수 < `PROCESS_COUNT`)는 프로토콜 이상이 아니라 보류다. 실패는 기존 하드룰 몫
  5. 구성이 어긋나도 바로 이상으로 확정하지 않는다. 판정은 정상 + "구성 변경 확인 필요" 알림 → 관리자가 [정상 프로토콜에 추가](새 버전) 또는 [이상으로 확정](그 뒤 같은 구성은 이상)
- 총괄 결정 12/14(위 결정의 세부): 룰 세트 hash v5 + DB 040(rule-set.md v5 절) / 확인 전 구성은 판정 정상 + 확인 필요 표시(보류로 두지 않음 — 보류면 하드 대분류가 판단 불가가 되어 새 구성 거래가 모두 판단 불가가 된다) / [이상으로 확정]은 룰 세트 `confirmedAnomalies`에 저장(DB 023 처리 기록 방식이 아님) / LLM 경로 설명은 이전 형식만, 새 형식은 후속
- **[총괄 결정 12/14, 사용자 확인 대기]** 룰 세트 v5에서 처음 보는 인터페이스도 이상이 아니라 정상 + 확인 필요(15절). 11/13 결정 "처음 보는 인터페이스 = 이상"을 바꾸므로 사용자 확인 전까지 되돌릴 수 있게 판정 함수의 한 갈래에서만 정한다
- 두 형식 — 한 항목은 둘 중 하나만 가진다(rule-set.md v5.2)

| | 새 형식(우선) | 이전 형식 |
|---|---|---|
| 항목 키 | `stages`·`compositions`·`confirmedAnomalies` | `paths` |
| 방법 버전 | `protocol-stages-v1` | `protocol-path-v1` |
| 정의·판정 | 11~19절 | 3~5절 |
| 이상(T) | 관리자가 확정한 구성만 — `PROTO_STAGES_CONFIRMED_ANOMALY` | 허용 경로에 없는 경로 — `PROTO_PATH_UNMATCHED` |
| 처음 보는 구성 | 정상 + 확인 필요·참고 | 이상 |
| 알림 근거 | `protocolReview` v2(정상 판정에, 17절) | `protocolReview` v1(T에, 5.3) |
| 저장할 수 있는 룰 세트 | v5 | v3~v5 |

- **새 형식이 우선이다.** 화면은 새 항목을 새 형식으로만 만들고, 판정 정의를 고칠 때는 새 형식 절을 기준으로 한다. 이전 형식은 지우지 않고 **계속 읽고 판정한다**: v1~v4 버전 되돌리기, v5 룰 세트에 남은 이전 형식 항목(관리자가 [관측 구성으로 바꾸기] 전), 이미 기록된 판정·알림을 읽기 위해서다. 자동 변환은 없다(채널 목록에서 단계를 되살릴 수 없다)
- 두 형식이 같은 것: 판정 자리·도착 확정·붙이는 판정·재판정(5.1), 인터페이스 정하기(3.1a), 기능 켜짐 정의(4.1 — 켜진 항목은 두 형식 모두 센다), 4.1 표의 기능 꺼짐·거래 행 없음·꺼진 항목·없음 값·인터페이스 모름 행, relationNotes 모양(5.4), 한 판정에 프로토콜 방법 많아야 1개
- 근거: 고객 제공 데이터 분석(12/13). PROCESS 행의 99.999%가 `<인터페이스>_PR<번호>` 모양이고, `PROCESS_ID` 614개 중 607개는 (어댑터, 채널, 앞 단계)가 하나뿐이었다(나머지 7개도 한 인터페이스 안에서만 바뀜) → `processId`로 단계를 특정하고 단계 정의를 비교할 수 있다. 같은 분석에서 채널 순서 비교는 행이 빠진 거래·보조 행 때문의 이상·보류가 많았고, 채널은 그대로인 채 어댑터만 바뀐 실제 정의 변경을 잡지 못했다
- 읽는 순서: 새 형식 구현은 0절 → 11~21절. 이전 절은 11~21절이 "5.1과 같다"처럼 가리킬 때 읽는다

## 1. 사용자 결정 [확정 11/13 사용자]

> 12/14 개정으로 바뀐 결정이 있다(0절). 아래는 11/13 결정 원문이고, 바뀐 줄에 표시했다.

- 화면: 룰 설정 하위 "프로토콜 설정"(목록 → 상세). [관측 경로로 초안 만들기]는 코드가 학습 기간 경로를 집계하고 사용자가 확인·저장
- 단위: **인터페이스별 허용 경로**(여러 개 가능). 경로 = 거치는 채널 순서 전체(시작 → … → 끝). 깊이를 3으로 묶지 않고 **안전 상한만** 두며 넉넉하게 — **12/14 바뀜**: 새 형식의 단위는 단계 구성(0절 결정 1). 채널 경로는 이전 형식
- 판정: **거래 완료 때 그 인터페이스 허용 경로에 없으면 이상**. 판정 자리는 관계 규칙과 같다(거래 행 도착 재판정) — **12/14 바뀜**: 새 형식은 관리자가 [이상으로 확정]한 구성만 이상, 처음 보는 구성은 정상 + 확인 필요(0절 결정 5). 판정 자리는 그대로
- 처음 보는 경로·인터페이스: **이상 + 알림** [정상 프로토콜에 추가] [이상 유지]. 추가는 **그 뒤 판정부터** 적용, 이미 이상인 판정은 재판정하지 않음 — **12/14 바뀜**: 새 형식의 처음 보는 구성은 정상 + 확인 필요 알림 [정상 프로토콜에 추가] [이상으로 확정](0절 결정 5). 룰 세트 v5의 처음 보는 인터페이스도 정상 + 확인 필요([총괄 결정 12/14, 사용자 확인 대기], 15절). "그 뒤 판정부터, 재판정 없음"은 그대로
- 저장: 룰 세트 안(버전·되돌리기 함께) → Detector 룰 세트 hash v3 판정 구현이 선행
- LLM은 설명만. 경로 집계는 코드가 한다

## 2. 열 확인 — 경로를 만드는 입력 (코드 근거)

| 열 | 표 | 형식 | 근거 |
|---|---|---|---|
| `interface_id` | `data_transactions` | text, NULL 허용 | `server/infra/migrations/002_core_erd.sql:54` |
| `start_channel_id`·`end_channel_id` | `data_transactions` | text, NULL 허용 | `002_core_erd.sql:54` |
| `retry_count` | `data_transactions` | numeric, NULL 허용 | `002_core_erd.sql:57` |
| `channel_id` | `data_processes` | text, NULL 허용 | `002_core_erd.sql:64` |
| `process_id`·`depend_process_id`·`transaction_id`·`retry_count` | `data_processes` | text/numeric, NULL 허용 | `002_core_erd.sql:63-66` |
| `process_channel_id` | `data_messages` | text, NULL 허용 | `002_core_erd.sql:72` |
| `execution_id`·`revision_no`·`parsed_times`·`persisted_at` | `data_observations` | 실행·리비전은 함께 NULL 가능 | `002_core_erd.sql:36-49` |

- **`data_processes`에는 `interface_id`가 없다**(`002_core_erd.sql:60-67`, 수집 P 투영 `server/worker/collector/storage.py:21-23`). 인터페이스 키는 거래 행 `data_transactions.interface_id`뿐이다 → 프로토콜 판정은 거래 행이 있어야 한다
- **PROCESS 순서를 나타내는 열이 로그 행에는 없다**. `processOrder`는 인터페이스 설정 목록 투영(`server/worker/collector/api_runner.py:32`)에만 있고 그 결과는 `ops_api_catalog.configuration` jsonb(인터페이스·설정 리비전 단위, `server/infra/migrations/006_service_transition.sql:7-13`)에 저장된다. 거래·실행 단위가 아니고 `data_processes`에도 없다(`storage.py:21-23`) → 거래별 순서 근거로 쓰지 않는다
- 수집 경로: CSV 헤더는 `CHANNEL_ID`·`START_CHANNEL_ID` 같은 원천 이름을 snake_case로 바꿔 허용 목록에 맞춘다(`server/worker/collector/replay_csv.py:72-90`, `input_contract.py:10,20`). 값은 대체로 원래 문자열 그대로 저장되지만(`storage.py` `_typed_values`) 운영 입력 경로는 정확히 `\N`인 값을 NULL로 바꾼다(`input_contract.py:20`). 다른 경로(`replay_csv.py`)는 `\N` 문자열이 남을 수 있어, 판정은 두 경우를 모두 `graph_value_absent`로 "없음"으로 본다
- 순서 후보 비교
  - `DEPEND_PROCESS_ID` 사슬(그래프 `precedes`, `process-graph.md` precedes 절): 같은 거래 안 문자열 일치라 **결정적**이고, 화면 그래프·관계 규칙(relation-rules.md 3.1)과 같은 기준이다 → **채택** [제안]
  - 시작·종료 시각: 원문 문자열 + 관측 `parsed_times`(`002_core_erd.sql:43`). 동률·시계 상태(`clock_status`)·결측이 있어 순서가 흔들릴 수 있다 → 쓰지 않음(동률 가르기 용도로도 쓰지 않음 — 사슬에는 동률이 없다)
  - `process_id` 끝 번호(`<인터페이스>_PRnnn`): 형식 가정이 확인 전(relation-rules.md 10절 "processId만으로 단계 특정") → 쓰지 않음
  - MESSAGE_ID 인계(`hands_off`): 메시지가 없는 단계가 있을 수 있고 수집 미완료 보류가 생긴다 → 경로 순서에 쓰지 않음
- 화면과의 차이: 그래프 process 노드 attrs에는 `channelId`가 없다(`server/backend/src/services/processGraph.ts:212-217`). 거래 노드 `channelId`는 `start_channel_id`다(`processGraph.ts:148-150`, `server/backend/src/services/analysisReadModel.ts:384`). 화면이 같은 경로를 그리려면 WebUI가 process 노드에 `channelId`를 더해야 한다(9절)
- 그래프와 시작 단계 차이: 그래프는 `DEPEND_PROCESS_ID`의 NULL·`""`·`\N`·`NONE`을 모두 시작 단계로 그린다(`processGraph.ts:172-173`). 판정은 relation-rules.md 3.1 "키 값이 없을 때"와 같이 **정확히 `NONE`만 시작 단계**, NULL·`""`·`\N`은 데이터 문제로 본다

## 3. 경로 정의 — 이전 형식(`paths`, `protocol-path-v1`) [제안 — Trainer 초안 집계와 같은 정의]

> 이전 형식 절. 새 형식의 입력·구성 만들기는 11·12절. 3.1(입력)·3.1a(인터페이스 정하기)·3.4의 Trainer 사전 제외·3.1a 사유는 새 형식도 같이 쓴다. Trainer는 12/14 개정 뒤 `protocolPathDrafts`를 더 만들지 않는다(trainer-service.md) — 이 절의 Trainer 문장은 옛 결과를 읽을 때의 정의다

판정과 Trainer 초안(`protocolPathDrafts`)은 아래 정의를 **글자 그대로** 공유한다.

### 3.1 입력

- 거래 = 같은 원본·같은 `transaction_id` 원래 문자열. 행 선택은 relation-rules.md 3.2와 **같다**(실행마다 최신 리비전 1건, 판정 PROCESS 자신의 실행은 판정에 쓴 관측 `focus`, 상한 PROCESS 200). 관계 규칙·그래프 층 A와 입력이 같아진다
- Trainer 집계 기준: 거래 단위로 **실행마다 최신 리비전**(판정이 없으므로 `focus` 없음). PROCESS 실행마다 리비전이 1건이면 판정 입력과 같고, 리비전이 여러 건인 거래에서만 판정(`focus`)과 다를 수 있다 — 알려진 차이로 둔다
- 상한도 Trainer와 같다: 거래당 PROCESS(실행마다 최신 리비전으로 줄인 뒤) 200건 초과 → `graph_truncated`. Trainer도 같은 200건 기준으로 제외한다
- 거래 행 = relation-rules.md 7.2의 대표 행 후보(실행마다 최신 리비전). 인터페이스는 3.1a로 정한다. Trainer는 학습 스냅샷 안에서 같은 규칙
- 단계 = process-graph.md 층 A의 PROCESS 묶음(같은 거래·같은 `process_id`, 재시도는 한 묶음)

### 3.1a 인터페이스 정하기 (경로를 만들기 전)

- 판정 관측 `transaction_id` 없음(`graph_value_absent`): 거래 행을 찾을 수 없으므로 **프로토콜을 평가하지 않는다**. 방법 결과 없음, 기능이 켜져 있으면 relationNotes `{kind: "protocol", result: "not_applicable", reason: "transaction_id_missing"}`만 남긴다(`deferred_to_transaction`도 남기지 않음 — 풀릴 일이 없다). Trainer는 제외
- 대표 행 후보 1건, 또는 relation-rules.md 7.2로 대표가 정해짐 → 그 행 `interface_id`. 없음 값이면 `interface_absent`(4.1 표)
- 대표 행이 **모호**(7.2 `transaction_row_ambiguous`): 후보 행들의 `interface_id`가 **모두 같고 값이 있으면 그 값**으로 방법을 고르고 경로 판정을 계속한다(경로는 PROCESS 행으로 만들므로 거래 행 모호와 무관). 이때 `endpoints`는 시작·끝을 null, `ambiguous: true`로 둔다(5.3). 값이 서로 다르거나 하나라도 없음이면 인터페이스를 정할 수 없다 → 4.1 표 "인터페이스 모름" 행. Trainer도 같은 규칙(값이 모두 같으면 집계, 아니면 `transaction_row_ambiguous`로 제외)

### 3.2 만드는 순서

1. 3.1a에서 인터페이스가 정해진 거래만 아래 순서로 PROCESS 묶음에서 경로를 만든다(미등록 인터페이스도 알림용으로 만든다)
2. 묶음마다: `process_id` 없음 → `process_id_missing`. 묶음이 모호(process-graph.md "모호") → `precedes_ambiguous`. 묶음 하나가 모호해도 **그 거래의 경로 전체를 버린다**(의도 — 순서·채널을 하나로 정할 수 없는 단계가 있으면 어느 경로든 틀릴 수 있다)
3. 묶음마다 선행 값: 시도마다 먼저 **분류**한다 — ASCII 공백·탭·CR·LF만 앞뒤에서 뺀 값이 정확히 `NONE` → `start`, NULL이거나 같은 방식으로 뺀 값이 `""`·`\N` → `absent`, 그 밖 → 원래 값. 분류 결과가 시도마다 다르면(`start`·`absent`·값이 섞이거나 값이 서로 다름) → `precedes_ambiguous`. 그래프도 시도별 값을 먼저 정규화한 뒤 서로 다른지 본다(`processGraph.ts:173`) — 같은 방식이고, 차이는 그래프가 `start`·`absent`를 한 값(null)으로 합친다는 것뿐이다. 하나로 정해진 분류가 `start` → 시작 단계, `absent` → `depend_process_id_missing`, 값 → 원래 값 그대로 같은 거래의 `process_id`와 비교
4. 시작 단계 묶음이 **정확히 1개**가 아니면(0개·2개 이상) → `start_ambiguous`
5. 선행 값이 가리키는 묶음이 없음(그래프 `missing`), 자기 자신(`selfDependency`), 또는 시작 단계에서 사슬로 닿지 않는 묶음이 있음(순환 포함) → `chain_broken`. 각 묶음의 선행은 하나뿐이라 시작 단계에서 닿는 부분은 항상 나무(tree)이고, 순환은 닿지 않는 부분에만 생긴다 → 순환은 따로 사유를 두지 않고 `chain_broken`에 포함
6. 묶음마다 채널: 시도들의 `channel_id` 원래 값이 모두 없음(`graph_value_absent`) → `channel_absent`. 값 있는 시도와 없는 시도가 섞이거나 값이 서로 다름 → `channel_ambiguous`. 아니면 그 값(원래 값, trim 없음)
7. **경로(route)** = 시작 단계에서 각 끝 단계(후행 없는 묶음)까지 사슬을 따라간 채널 목록. 갈라지지 않으면 경로 1개, 갈라지면(그래프 `branch`) 끝 단계 수만큼
8. 상한: 경로 하나의 단계 수 > **64** → `path_too_long`. 경로 수 > **64** → `routes_too_many`. PROCESS 입력 상한 초과(relation-rules.md 3.2 `relationInputs.truncated`) → `graph_truncated`

- 2~8 중 하나라도 걸리면 그 거래는 **경로 없음**(일부 경로만 쓰지 않는다). 사유가 여럿이면 하나만 쓴다. 고르는 규칙(결정적, Trainer 사유 건수도 같은 규칙): ① `graph_truncated`가 있으면 그것(입력이 잘렸으면 다른 판단을 믿을 수 없다) ② 아니면 단계 번호가 가장 작은 단계의 사유 ③ 같은 단계에서 사유가 여럿이면(다른 묶음끼리 포함) 3.4 표에 적은 순서가 앞선 것. Trainer 사전 제외·3.1a 사유까지 포함한 전체 순서는 3.4 표 아래 "사유 선택 전체 순서". 예: 2단계 `process_id_missing` > `precedes_ambiguous`, 3단계 `precedes_ambiguous` > `depend_process_id_missing`, 6단계 `channel_absent` > `channel_ambiguous`, 8단계 `path_too_long` > `routes_too_many`
- 단일 PROCESS 거래는 채널 1개 경로

### 3.3 Trainer 질문 (a)~(d) 결정 [제안]

| 질문 | 결정 | 근거 |
|---|---|---|
| (a) 연달아 나온 같은 채널을 합칠지 | **합치지 않는다**(Trainer 안 그대로) | 경로 위치가 단계와 1:1로 맞아 근거·알림에서 어느 단계가 다른지 가리킬 수 있다. 같은 채널에 단계가 하나 더 끼는 변화도 잡는다. 합친 표시는 화면이 할 수 있지만 합친 값에서 원래 단계를 되살릴 수는 없다 |
| (b) 거래 행 `start_channel_id`·`end_channel_id`와 경로가 맞지 않을 때 | **판정에 쓰지 않는다.** 근거 기록만(`protocolReview.endpoints`, 5.3) | 두 열은 값 2개뿐이라 갈라진 경로를 나타내지 못하고, 단계 채널과 같은 체계의 값인지 확인 전이다 [확인 필요]. 이상으로 보면 확인 안 된 의미로 대량 오탐이 날 수 있다. Trainer는 `endpoint_mismatch` 건수만 정보로 센다(제외 사유 아님). 데이터로 항상 맞는다고 확인되면 다음 버전에서 검사로 올릴지 정한다 |
| (c) 갈라진 경로 | **경로마다 판정**: 각 경로가 허용 경로 중 하나와 같아야 정상, 하나라도 없으면 이상 | 사용자 예시 "A → {B, C}에서 A→C가 의도하지 않은 경로"를 그대로 잡는다. 보류로 두면 이 예시를 못 잡는다. **Trainer는 `branching`을 제외 사유에서 빼고** 갈라진 거래의 각 경로를 경로별 관측 1건으로 센다(갈라진 거래에서 나온 건수는 따로 `fromBranching`으로 표시 권고). 빼면 첫날부터 갈라진 거래가 모두 이상이 된다 |
| (d) 저장 형식 | **채널 목록**(`channels: [..]`). 단계(`process_id`) 목록은 저장하지 않음 | 사용자 단위가 채널(시스템 → 시스템)이다. 단계 목록은 관계 규칙(`precedes`)의 몫이고 같은 것을 두 번 규정하게 된다. 단계 id는 근거(`steps`, 5.2)에만 남긴다 |

- 상한: Trainer의 `path_too_long` 16단계 → **64단계**로 맞춘다(사용자 "더 깊게"). 64는 PROCESS 입력 상한 200 안에서 근거·알림 크기를 막는 값이다 [제안]
- 시작 단계: Trainer 안의 "DEPEND 없음 또는 `NONE`"은 판정과 다르다 → **정확히 `NONE`만** 시작 단계, NULL·`""`·`\N`은 `depend_process_id_missing`(위 3단계)

### 3.4 사유 어휘 — 판정 보류와 Trainer 초안 제외가 같은 이름

| 사유 | 판정 cause(5.4) | Trainer 초안 |
|---|---|---|
| `transaction_id_missing` | 보류 아님 — 평가하지 않음(3.1a, relationNotes만). **Trainer 제외 전용** | 제외(건수만) |
| `transaction_row_ambiguous` | 인터페이스를 정할 수 없을 때만 `hard:unregistered-interface`의 `input_invalid`(4.1) | 인터페이스를 정할 수 없을 때만 제외 |
| `interface_absent` | `hard:unregistered-interface`의 `input_missing`(4.1) | 제외 |
| `process_id_missing` | `input_missing` | 제외 |
| `precedes_ambiguous` | `input_invalid` | 제외 |
| `depend_process_id_missing` | `input_missing` | 제외 |
| `start_ambiguous` | `input_invalid` | 제외(Trainer 안 이름 유지) |
| `chain_broken` | `input_invalid` | 제외(Trainer 안 이름 유지, 순환 포함) |
| `channel_absent` | `input_missing` | 제외(Trainer 안 이름 유지) |
| `channel_ambiguous` | `input_invalid` | 제외 |
| `path_too_long` | `capacity` | 제외(상한 64) |
| `routes_too_many` | `capacity` | 제외(상한 64) |
| `graph_truncated` | `capacity` | 제외 |
| (정보) `endpoint_mismatch` | 판정에 쓰지 않음 | 건수만, 제외 아님 |
| (삭제) `branching` | — | Trainer 안에서 뺀다((c)) |
| `cross_split` | **Trainer 집계 전용**(판정 영향 없음) | 제외 — 학습 분할 경계에 걸린 거래(스냅샷에 train 밖 행이 있음) |
| `anomaly_label` | **Trainer 집계 전용**(판정 영향 없음) | 제외 — train 행에 명시 이상 라벨이 있는 거래 |
| `no_transaction_row` | **Trainer 집계 전용**(판정 영향 없음) | 제외 — TRANSACTION 행이 없는 거래(집계 대상 조건). 판정 쪽 `deferred_to_transaction`(거래 행이 아직 없어 평가를 미룬다는 보류 기록, 5.1)과는 다른 것 — 판정은 거래 행이 오면 다시 평가하지만 초안 집계는 그 거래를 세지 않을 뿐이다 |

- **사유 선택 전체 순서** [제안 — Trainer PR #149 구현 `server/worker/trainer/protocol_paths.py` `REASON_ORDER = PRE_INTERFACE_REASONS + PATH_REASONS`와 같음]. 한 거래에는 사유 하나만 센다
  1. 거래 단위 사전 제외(**Trainer 집계 전용**, 3.1a·3.2보다 먼저): `cross_split` → `anomaly_label` → `no_transaction_row`. 3.2의 ①~③ 규칙에는 들어가지 않는다
  2. 3.1a 사유: `transaction_row_ambiguous` → `interface_absent`. 인터페이스를 모르는 상태라 Trainer는 **전체 건수에만** 센다(인터페이스별 건수 없음)
  3. 3.2 사유(3.2 고르는 규칙 ①~③): `graph_truncated` → `process_id_missing` → `precedes_ambiguous` → `depend_process_id_missing` → `start_ambiguous` → `chain_broken` → `channel_absent` → `channel_ambiguous` → `path_too_long` → `routes_too_many`. 단계 번호 순과 3.4 표 순서가 이 목록에서 어긋나지 않는다(`precedes_ambiguous`는 2·3단계 모두에서 나오지만 2단계 `process_id_missing`과 3단계 `depend_process_id_missing` 사이에 있다)
  - `transaction_id_missing`은 거래로 묶이지 않는 **행 단위**라 이 순서에 들지 않는다(Trainer `transactionIdMissingRows`, 9절). 판정 쪽 `transaction_id_missing`은 3.1a의 첫 항목이라 **모든 사유보다 먼저 "평가 안 함"**이다(보류 사유가 아님)
  - 판정(Detector)은 1을 쓰지 않고 2·3만 같은 순서로 쓴다
- `transaction_row_ambiguous`·`precedes_ambiguous`·`depend_process_id_missing`·`graph_truncated`는 relation-rules.md 5절과 같은 이름·같은 cause. `transaction_id_missing`은 이름만 같고 프로토콜에서는 보류가 아니다(3.1a). 새 cause는 만들지 않는다
- Trainer 집계 대상: TRANSACTION 행이 있는 거래만, 실행마다 최신 리비전(Trainer 안 그대로) — 판정이 거래 행 도착 뒤에만 평가하는 것과 같다

## 4. 룰 세트 스냅샷 `protocolRules[]` — 이전 형식 항목 [제안]

> 이전 형식 항목 모양. 새 형식 항목(`stages`·`compositions`·`confirmedAnomalies`)과 룰 세트 설정 `protocolOptions`는 rule-set.md v5.2. `id`·`interfaceId`·`severity`·`enabled`·`source` 규칙과 4.1(미등록 인터페이스 표)은 두 형식 공통이고, 룰 세트 v5의 "항목 없음 ∧ 미등록 규칙 켜짐" 행만 15절로 바뀐다

```json
{"id": "hard:proto-5c1e9a07", "interfaceId": "IF_A",
 "paths": [{"channels": ["CH_A", "CH_B"], "source": {"kind": "draft", "jobId": "…"}},
           {"channels": ["CH_A", "CH_C", "CH_B"], "source": {"kind": "alert", "decisionId": "…"}}],
 "severity": "critical", "enabled": true,
 "source": {"jobId": "…", "snapshotId": "…", "period": {"from": "…", "to": "…"}}}
```

| 필드 | 규칙 |
|---|---|
| `id` | `hard:proto-<소문자 hex 8자리>`(`^hard:proto-[0-9a-f]{8}$`). API가 항목을 처음 만들 때 생성(소프트룰과 같은 `crypto.randomBytes(4)`, `server/backend/src/ruleset/ruleSetStore.ts:108`), 이후 불변, 되돌리기는 스냅샷 id 그대로 재생성. `hard:rel-*`과 같은 방식. 현 `METHOD_ID` 정규식(`method_results.py:16`)을 만족. 내장 하드룰 key는 `rel-`·`proto-`로 시작하지 않는다(접두 예약) |
| `interfaceId` | 판정 키(필수). 거래 대표 행 `interface_id`와 **원래 값 정확 일치**. 없음 값 저장 422. 같은 `interfaceId` 항목 2개 저장 422(인터페이스당 항목 1개) |
| `paths[].channels` | 채널 원래 값 문자열 배열, 길이 1~64. 원소가 없음 값(`graph_value_absent`)이면 422. 같은 경로 중복 422. 항목당 경로 1~64개 |
| `paths[].source` | 출처(초안 작업·알림 판정 id). **hash 입력 아님** |
| `severity` | `critical`·`warning`·`info`, 기본 `critical`(하드룰 기본 위험도 = 위험, detection-decision.md 4.1). T일 때 `riskLevel` |
| `enabled` | `false` = 그 인터페이스는 검사하지 않음(적용 안 함, 미등록 이상도 아님) — 사용자가 인터페이스별로 끌 수 있는 길 |
| `source` | 항목 출처. hash 입력 아님 |

- 저장 상한 [제안, API와 확정]: 항목 500개, 스냅샷 JSON 전체 크기 상한은 API·DB가 정함
- 같은 규칙의 기준: `interfaceId`가 같으면 같은 항목. 경로 추가는 그 항목의 `paths`에 더하는 저장(새 리비전). 알림에서 추가할 때 항목이 없으면 새 항목 생성

### 4.1 미등록 인터페이스 — 내장 하드룰 `hard:unregistered-interface` [제안]

- 사용자 결정 "처음 보는 인터페이스 = 이상 + 알림"을 방법 결과로 남길 id가 필요해 **내장 하드룰**로 둔다. `hardRules[]`의 `{id, enabled, severity}`(단일 문자열, 기본 `critical`). 스냅샷에 없으면 꺼짐(rule-set.md 원칙) → 프로토콜 설정 첫 저장 때 WebUI가 켠 상태로 보내는 것을 권고
- **API 변경 필요**: 지금 위험도를 편집할 수 있는 내장 하드룰은 `hard:process-status`뿐이다(rule-set.md 4차 정정). `hard:unregistered-interface`의 `severity`(단일 문자열) 편집을 API가 허용해야 한다(프로토콜 항목 `severity`와 같은 화면에서 고침)
- **프로토콜 기능 켜짐** = `protocolRules`에 `enabled: true` 항목이 1개 이상. 꺼져 있으면(`protocolRules` 없음·빈 배열·모두 꺼짐) 프로토콜 판정 전체를 하지 않는다 — `hard:unregistered-interface`가 켜져 있어도 **모든 거래를 이상으로 만들지 않는다**
- 구분

| 인터페이스(3.1a) | 결과 |
|---|---|
| (먼저 봄) 기능 꺼짐 | 아래 모든 행보다 먼저: 프로토콜 판정을 하지 않음, 기록 없음 |
| 거래 행 아직 없음 ∧ 기능 켜짐 ∧ 판정 관측 `transaction_id` 있음 | 5.1 relationNotes `deferred_to_transaction`(인터페이스를 아직 모름) |
| 켜진 항목 있음 | 그 항목으로 경로 판정(5절) — 방법 `hard:proto-<id>` |
| 꺼진 항목 있음 ∧ 기능 켜짐 | 적용 안 함(relationNotes `not_applicable` / `protocol_disabled`) |
| 항목 없음 ∧ 기능 켜짐 ∧ `hard:unregistered-interface` 켜짐 | (룰 세트 v5는 15절 — **12/14 바뀜**, [총괄 결정 12/14, 사용자 확인 대기]) **T** `PROTO_INTERFACE_UNREGISTERED` + 알림 근거(경로를 만들 수 없어도 T — 인터페이스가 처음이라는 사실만으로 이상). **예외: PROCESS 입력 상한 초과(`graph_truncated`)** → T가 아니라 `hard:unregistered-interface` 보류 `capacity` + `graph_truncated`(붙이는 판정을 정할 수 없어 그 거래의 모든 판정에서 평가하므로 판정마다 이상이 반복되지 않게 — 켜진 항목·`required_step`과 같은 규칙) |
| 항목 없음 ∧ (기능 꺼짐 또는 미등록 규칙 꺼짐) | 적용 안 함, 기록 없음 |
| 없음 값(대표 행 `interface_id` 없음) ∧ 기능 켜짐 | 미등록 규칙 켜짐 → `hard:unregistered-interface` 보류 `input_missing` + `interface_absent`. 미등록 규칙 꺼짐 → relationNotes `not_applicable` / `interface_absent` |
| 인터페이스 모름(대표 행 모호 ∧ 후보 `interface_id`가 서로 다르거나 없음 포함) ∧ 기능 켜짐 | 미등록 규칙 켜짐 → `hard:unregistered-interface` 보류 `input_invalid` + `transaction_row_ambiguous`. 미등록 규칙 꺼짐 → relationNotes `not_applicable` / `transaction_row_ambiguous` |
| 평가 안 함(판정 관측 `transaction_id` 없음) ∧ 기능 켜짐 | 방법 결과 없음, relationNotes `not_applicable` / `transaction_id_missing`(3.1a) |

- 미등록 규칙의 기본값(스냅샷에 없을 때·프로토콜 설정 첫 저장 때)은 **켜짐을 추천**하며, 확정은 rule-set.md v3 절(10절 0단계)에서 한다. 초안: rule-set.md v3.5 — "스냅샷에 없음 = 꺼짐" 원칙은 그대로 두고, WebUI가 첫 프로토콜 항목 저장 때 켬으로 미리 선택

- 저장 경고 [제안]: 기능이 꺼진 채 `hard:unregistered-interface`만 켜면 저장은 허용하고 `warnings[]`에 `protocol_unregistered_without_entries`(relation-rules.md 4절 `warnings` 위치와 같음)
- `detection_methods_empty` 검사(relation-rules.md 4절)에서 `hard:proto-*`·`hard:unregistered-interface`는 **세지 않는다**(거래 행 도착 때만 평가되어 첫 판정에서는 거의 항상 빠진다 — `hard:transaction-failed`와 같은 이유)

## 5. 판정 — 이전 형식(`paths`, `protocol-path-v1`)

> 5.1(자리·시점·재판정)·5.4(보류·기록)는 두 형식 공통이다. 5.2(판정 규칙)·5.3(`protocolReview` v1)은 이전 형식 항목과 룰 세트 v1~v4의 미등록 인터페이스에만 쓴다. 새 형식은 14~17절

### 5.1 자리·시점 — 관계 규칙 `required_step`과 같은 자리 [확정 11/13 사용자: 같은 판정 자리 / 세부 제안]

- 평가는 **거래 행이 있을 때만**: 첫 판정 시도 시작 때 이미 있거나, 거래 행 도착 재판정 때(relation-rules.md 3.1 `required_step`·6절과 같음)
- "거래 행이 있음"은 relation-rules.md 3.4의 **도착 확정**(실행 1건 이상, 모든 실행의 `persisted_at` ≤ 판정 읽기 시각 − 30초, DB 시계, 상수 `TRANSACTION_SETTLE_SECONDS`)이다. 확정 전에는 경로를 만들지 않고 아래 `deferred_to_transaction`으로 남긴다 — CSV 재생은 거래 행을 PROCESS보다 먼저 커밋하므로 거래 행만 보고 경로를 만들면 뒤 단계가 빠진 경로로 오탐한다(10절 한계). 그 결과 CSV 재생의 첫 판정은 거의 항상 `deferred_to_transaction`이고 프로토콜은 사실상 7단계 재판정에서 판정된다(relation-rules.md 3.4)
- 붙이는 판정 = 그 거래에서 가장 늦게 끝난 PROCESS의 판정(relation-rules.md 3.1 "붙이는 판정" 규칙 그대로). 다른 판정에서는 적용 안 함(기록 없음)
- 첫 판정 때 거래 행이 아직 없고 기능이 켜져 있으며 판정 관측 `transaction_id`가 있으면(없으면 3.1a — 평가하지 않음): relationNotes `{ruleId: null, kind: "protocol", result: "deferred_to_transaction", reason: null, waitingFor: {layer: "T"}}`(인터페이스를 아직 모르므로 `ruleId` null). n에 넣지 않는다
- 입력: relation-rules.md 3.2의 관계 입력 읽기를 그대로 쓴다. 읽는 조건에 "**프로토콜 기능 켜짐**"을 더하고, PROCESS 행 읽기에 `channel_id`를 더한다. 판정 PROCESS 실행은 관계 규칙과 같이 `focus` 관측(3.1). 새 조회는 없다
- 재판정: relation-rules.md 6.2 사전 검사에 **⑤ 프로토콜**을 더한다 — 다시 평가한 결과가 N이 아니면(T 또는 방법 결과 보류) 대상. ⑤는 원 판정에 고정된 룰 세트가 아니라 **사전 검사 시점의 현재 룰 세트**로 계산한다(재판정 시도도 현재 룰 세트를 고정하므로 같은 기준으로 거른다). 6.1 탐색이 찾는 `deferred_to_transaction` 판정에 `kind: "protocol"`도 포함. 그 밖의 재판정 규칙(1회, manifest `process-input-v2-recheck`, 잠금 81742, 30초·24시간)은 그대로
- 룰 세트 고정: 재판정 시도도 **시작 때 룰 세트를 다시 고정**한다(relation-rules.md 6.3). 그래서 사용자가 경로를 추가한 뒤 도착한 거래 행은 새 규칙으로 판정되고, 이미 이상으로 기록된 판정은 바뀌지 않는다 — 사용자 결정 "그 뒤 판정부터, 재판정 없음"과 맞다. 추가 저장이 재판정을 일으키지 않는다
- 다른 계기로 재판정될 때도 같다: 관계 규칙·`hard:transaction-failed` 때문에 재판정되는 시도도 그 시도 시작 때의 현재 룰 세트를 따른다. 그 사이 사용자가 경로를 추가했다면 그 관측의 최신 판정은 프로토콜 N이 될 수 있다(옛 판정 행은 이상 그대로 남음, append-only). 사용자 결정 "그 뒤 판정부터"의 결과로 받아들인다
- 24시간 안에 거래 행이 오지 않으면 평가하지 않는다(보류로 끝). 한계: 그 거래의 경로 이상은 기록되지 않는다

### 5.2 판정 규칙 [제안]

- 켜진 항목: 3.2로 경로를 만든다
  - 경로 없음(사유) → 방법 결과 보류 `not_ready`, cause는 3.4 표, `evidence: [{"reason": "<사유>"}]`
  - 모든 경로가 `paths[].channels` 중 하나와 **배열이 정확히 같음**(길이·순서·원래 문자열) → N
  - 하나라도 없음 → **T**
- 방법 결과: `methodVersion` = `protocol-path-v1`, T 코드 `PROTO_PATH_UNMATCHED`, `severity`·`riskLevel` = 항목 `severity`. 미등록: `methodVersion` = `unregistered-interface-v1`, 코드 `PROTO_INTERFACE_UNREGISTERED`, 위험도 = `hardRules` 항목 `severity`
- `methodResults[].evidence` = `[{"interfaceMatched": true|false, "routes": [{"steps": ["<process 노드 id>", …], "matched": true|false}]}]` — 단계는 process-graph.md 노드 id(원천 값 복사 없음, detection-decision.md 11.5). 채널 값은 알림에 필요하므로 5.3에만 둔다
- 한 판정에 프로토콜 방법은 **많아야 1개**(그 인터페이스 항목 또는 미등록 규칙) → n 부풀림 없음
- 순서: `methodResults`에서 내장 하드룰(내장 목록 순, `hard:unregistered-interface` 포함) → `relationRules[]` 저장 순 → `protocolRules[]` 저장 순. `_rank`(`decision.py:46-53`) 변경은 relation-rules.md 9절과 함께
- 하드룰 대조 집합(`_check_hard_rules`, `evidence_v4.py:50-57`): `hard:unregistered-interface`는 켜져 있어도 **그 판정에서 과제로 평가한 때만** 넣는다. 붙이는 판정이 아님·거래 행 없음(`deferred_to_transaction`)·기능 꺼짐·항목 있음(`hard:proto-*`가 평가됨)·평가 안 함이면 뺀다. `hard:proto-*`도 평가한 판정에서만 넣는다. relation-rules.md 9절 `evidence_v4.py` 행(`hard:transaction-failed` 보류 제외)과 같은 방식
- v3 투영 `rules[]`·`ruleSeverities`(`evidence_v4.py` `_rule_entry`·`build_evidence`): `hard:proto-*`·`hard:unregistered-interface`는 **넣지 않는다**(relation-rules.md 9절 `hard:rel-*`과 같음). 영향도 같다 — LLM 설명 입력 `savedEvidence.rules`에 빠지고 `decisionCode`만 `PROTO_*`가 된다. 근거는 `methodResults`·`protocolReview`에 있다
- 관계 규칙과 함께: 같은 판정에서 둘 다 평가되고 둘 다 hard다. 단계 누락은 `precedes` 규칙이 T, 프로토콜은 `chain_broken` 보류로 겹쳐 나올 수 있다(의도 — 프로토콜은 경로를 만들 수 없을 때 이상을 짐작하지 않는다). 관계 규칙이 없으면 보류가 hard 대분류를 판단 불가로 만들어 드러난다(`decision.py:73-74`)

### 5.3 알림 근거 `evidence.protocolReview` [제안 — WebUI·API가 읽는 필드]

- 프로토콜 방법이 **T일 때만** 판정 evidence 최상위에 둔다(N·보류·적용 안 함이면 키 없음). 기준은 **최종 `methodResults`**의 그 방법(항목 `hard:proto-<id>`, 미등록이면 `hard:unregistered-interface`)이 `anomalous: true`인지다 — 입력 평가가 T였어도 시간 초과·규칙 슬롯 부족으로 결과가 `not_ready`이면 키를 두지 않는다. 알림 목록은 최신 판정(018 순서) 중 이 키가 있는 판정에서 만든다

```json
{"version": 1, "kind": "path_unmatched",
 "interfaceId": "IF_A", "protocolRuleId": "hard:proto-5c1e9a07",
 "ruleSetRevision": 15, "transactionObservationId": "…",
 "routes": [{"channels": ["CH_A", "CH_C"], "pathKey": "CH_A:CH_C", "matched": false},
            {"channels": ["CH_A", "CH_B"], "pathKey": "CH_A:CH_B", "matched": true}],
 "routesReason": null,
 "endpoints": {"start": "CH_A", "end": "CH_B", "matchesRoutes": false, "ambiguous": false}}
```

| 키 | 뜻 |
|---|---|
| `kind` | `path_unmatched`(항목 있음, 경로 불일치) / `interface_unregistered`(항목 없음) |
| `protocolRuleId` | `interface_unregistered`이면 null |
| `routes` | 3.2 경로 전부. `path_unmatched`는 경로를 모두 만들었을 때만 나므로 항상 채워진다. `interface_unregistered`는 경로를 만들 수 없어도 T이므로 그때 `[]` + `routesReason` = 3.2 2~8단계 사유(입력 상한 `graph_truncated`는 4.1 표 예외로 보류라 이 키가 생기지 않는다) |
| `pathKey` | 채널마다 process-graph.md id 이스케이프(`%` → `%25` 다음 `:` → `%3A`) 뒤 `:`로 이음. 알림 묶음 키 = (`interfaceId`, `pathKey`). 쪼개 읽지 않는다(원값은 `channels`) |
| `endpoints` | `{start, end, matchesRoutes, ambiguous}`. 거래 대표 행 `start_channel_id`·`end_channel_id` 원래 값(없음이면 null)과 "모든 경로의 첫 채널 = start ∧ 마지막 채널 = end" 여부. `start`·`end` 중 하나라도 null이거나 `routes`가 `[]`이면 `matchesRoutes: null`(비교하지 않음). 대표 행이 모호하면(3.1a) `start`·`end`·`matchesRoutes` 모두 null, `ambiguous: true`(아니면 false). **판정에 쓰지 않음**(3.3 (b)) |

- 버튼 의미(WebUI·API 소유)
  - [정상 프로토콜에 추가]: `matched: false`인 경로(사용자가 고름)를 그 인터페이스 항목 `paths`에 더하는 룰 세트 저장(항목이 없으면 새 항목). 일반 저장과 같은 확인·동시 편집 규칙. 재판정 없음(5.1). **룰 세트 v5에서는 항목이 이전 형식일 때만 이렇게 하고, 항목이 새 형식이거나 없으면 경로를 더하지 않고 새 형식 상세만 연다**(20절 끝 항목. 아래 `routes: []` 알림의 "새 항목 만들기"와 "추가됨" 판단도 v5에서는 20절을 따른다)
  - `routes: []` 알림(미등록 인터페이스인데 경로를 만들 수 없음): 더할 경로가 없으므로 이 버튼으로 경로를 저장하지 않는다. [제안] 버튼 대신 그 인터페이스의 프로토콜 설정 상세(새 항목 만들기)로 이동시키고, 저장 검증은 4절 그대로(경로 1개 이상 필요). [이상 유지]는 그대로 쓸 수 있다. 화면 문구는 WebUI 결정
  - [이상 유지]: 룰 세트를 바꾸지 않는다. 판정은 그대로 이상. 처리 기록 위치(분석 화면 처리 상태 014 표 재사용 등)는 WebUI·API 결정. Detector는 이 기록을 읽지 않는다
- 이미 추가된 경로를 가진 옛 알림: WebUI가 현재 룰 세트와 대조해 "추가됨"으로 보이는 것을 권고(Detector는 옛 판정을 고치지 않음)

### 5.4 보류·기록 요약

- 방법 결과 보류: **판정 cause가 있는** 3.4 사유(Trainer 집계 전용·`transaction_id_missing`·정보 항목 제외) → `not_ready`, `anomalous: null`, cause는 기존 `CAUSES`(`method_results.py:12-13`)만, `evidence: [{"reason": …}]`. relation-rules.md 5절 모양 그대로
- relationNotes(방법 결과 아님): `deferred_to_transaction`, `not_applicable`(사유 `protocol_disabled`·`transaction_id_missing`·`interface_absent`·`transaction_row_ambiguous`, 4.1 표). `kind: "protocol"`
- `capacity` 뜻 확장(입력 상한 포함)은 relation-rules.md 5절과 같이 detection-decision.md 11.6에 함께 반영

## 6. 룰 세트 hash v3 포함 — 이전 형식 [제안]

> 새 형식 항목·`protocolOptions`의 hash 포함은 rule-set.md v5.4(hash v5). 이전 형식 항목은 v5에서도 이 절의 모양 그대로다

- relation-rules.md 8절 정규 객체에 `protocolRules`를 더한다: `{"hardRules": […], "softRules": […], "relationRules": […], "protocolRules": […]}`(없으면 `[]`). v3는 이 결정 때 API·Detector 어디에서도 저장·판정하지 않았으므로(API `CONTENT_HASH_VERSION = 2`, `server/backend/src/ruleset/ruleSetContract.ts:11`. Detector는 그 뒤 10절 1단계로 v3 행을 읽고 미구현 요소가 켜져 있으면 시도 실패) **같은 v3에 함께 넣었다** — v4를 따로 만들지 않음
- `protocolRules` 항목: `{id, interfaceId, paths, severity, enabled}`, 배열은 id 사전순. `paths` = 채널 배열들의 배열, **`pathKey`의 유니코드 코드 포인트 순**으로 정렬(Python `str` 비교와 같음 — JS는 UTF-16 단위 비교를 쓰지 말 것). 경로의 `source`·항목 `source` 제외
- `hardRules`에 `hard:unregistered-interface`가 `{id, enabled, severity}`로 들어간다(내장 규칙 공통)
- v1·v2 행 스냅샷에 `protocolRules`가 있으면 Detector는 시도 실패(`relation_rules_require_v3`와 같은 처리, 코드 `protocol_rules_require_v3`)
- DB: 스냅샷은 jsonb라 새 열·CHECK가 필요 없다. 버전 3 CHECK는 migration 020이 이미 허용(`server/infra/migrations/020_rule_set_hash_v3.sql`). 배포 순서도 020 주석 그대로: DB 020 → Detector v3 → API v3
- 시험 기준값(v3 정규 객체·SHA-256)은 [rule-set.md](rule-set.md) v3.8(경로 정렬 함정 (e)·(g) 포함). `byCode`는 정규 객체에서 배열(rule-set.md v3.3)

## 7. 위험·한계

- 미등록 인터페이스 이상(**룰 세트 v1~v4 판정 — 이전 동작**): 프로토콜 기능을 켠 뒤 초안에 없던 인터페이스는 모두 이상이 된다(11/13 사용자 결정의 결과). 룰 세트 v5 판정에서는 이상이 아니라 정상 + 확인 필요다(15절, [총괄 결정 12/14, 사용자 확인 대기]). 어느 쪽이든 초안 만들기가 학습 기간에 관측된 모든 인터페이스를 담아야 첫 저장 직후 이상(v5는 확인 요청)이 몰리지 않는다(Trainer·WebUI)
- 판정 단위가 PROCESS라 PROCESS 행이 없는 거래는 잡히지 않는다(relation-rules.md 7.1과 같음)
- 붙이는 판정(가장 늦게 끝난 PROCESS)에 v04 판정이 없으면 기록되지 않는다(relation-rules.md 6.1 한계와 같음)
- 같은 경로가 여러 거래에서 나오면 판정마다 근거가 생긴다 → 알림 묶음은 WebUI가 (`interfaceId`, `pathKey`)로
- 시작·끝 채널(`endpoints`) 의미 미확인 [확인 필요](데이터 접근 세션) — 3.3 (b)

## 8. 사용자 결정

> [이상 유지]는 이전 형식 알림(`protocolReview` v1)에만 있다. 새 형식 알림(v2)은 [이상으로 확정](20절)

| 질문 | 결정 |
|---|---|
| [이상 유지]를 누른 경로가 다시 나오면 알림을 또 띄울지 | **[확정 11/13 사용자]** 판정은 이상, 같은 (인터페이스, 경로) 알림은 다시 띄우지 않음. 기록(어떤 경로를 이상 유지했는지)은 API·WebUI 몫 — Detector는 읽지 않는다(5.3) |

- 그 밖의 항목은 이 문서의 [제안]대로 진행한다

## 9. 다른 세션 요청 — 이전 형식(11/13, 처리됨)

> 새 형식의 영역별 할 일은 21절

| 세션 | 요청 |
|---|---|
| Trainer | `protocolPathDrafts`를 3절 정의로 집계: 연속 채널 합치지 않음, 갈라진 거래는 경로별로 셈(`branching` 제외 삭제, `fromBranching` 표시), 상한 64, 사유 이름 3.4, 시작 단계는 정확히 `NONE`, `endpoint_mismatch`는 정보 건수. 출력 형식: 인터페이스별 경로를 **거래 수 내림차순, 같으면 pathKey 코드 포인트 오름차순**으로 정렬해 앞 **64개**(4절 항목당 경로 저장 상한)만 내고, 나머지는 `omittedPaths: {paths, transactions}`(잘린 경로 수, 잘린 경로들의 거래 수 합 — 갈라진 거래는 여러 번 셀 수 있음)로 요약한다. `ratio`·`rare`·`status`·`distinctPaths`는 **자르기 전 전체 경로** 기준으로 계산한다. `transaction_id_missing`은 거래가 아니라 행 단위라 별도 키 `transactionIdMissingRows`(건수)로 낸다 |
| API | v3 저장(6절), `protocolRules` 검증(4절 422·상한), id 생성, `hard:unregistered-interface` 내장 목록, 경고 `protocol_unregistered_without_entries`, 알림 버튼용 경로 추가 저장 |
| WebUI | 프로토콜 설정 화면, `evidence.protocolReview` 알림·버튼, 그래프 process 노드 `channelId` 추가(같은 경로를 그리기 위해 — process-graph.md 개정은 WebUI 몫), 8절 질문 전달 |
| DB | 프로토콜 전용 새 표 없음. 재판정 커서는 Detector 제안 migration 024 `run_recheck_runs`(relation-rules.md 6.5·10절) 확정 요청 |
| 데이터 접근 | 단계 채널과 거래 행 시작·끝 채널 관계 확인(3.3 (b)) |

## 10. Detector 구현 계획 — 룰 세트 v3 판정 전체 [제안]

선행 조건: DB 020 적용, v04 판정 경로(`DETECT_JOB_CONTRACT=v04`, relation-rules.md 10절). 각 단계는 앞 단계 위에서 시험이 통과한 뒤 다음으로 간다. 시험은 단계마다 새 단위 시험 + 기존 Detector 시험 1회, DB 시험은 D 드라이브 임시 클러스터.

| 순서 | 내용 | 파일 | 시험 | 의존 |
|---|---|---|---|---|
| 0 | **rule-set.md v3 절 확정**(정규 객체 — relation-rules.md 8절·이 문서 6절, 저장 검증·422 코드, 미등록 규칙 기본값(켜짐 추천)·severity 편집, 시험 기준값). API v3 구현 전에 먼저 | `server/contracts/rule-set.md` | API·Detector가 같은 기준값으로 단위 시험 고정 | API 합의(필수 선행) |
| 1 | hash v3: 정규 객체(`scope`·`relationRules`·`protocolRules`·`{byCode, default}`), v1·v2에 새 키 있으면 거부, 스냅샷 검증(fail-closed). `byCode` 객체를 `[[code, level]]` 코드 포인트 순 배열로 바꾼 뒤 hash(모든 하드룰 — 현 `_canonical_hard_rule`(`operational_state.py:38-40`)은 저장값을 그대로 넣으므로 v3에서 수정 필요, rule-set.md v3.3) | `operational_state.py`(`_canonical_hard_rule`·`rule_set_content_hash`·`_soft_rules`·`PinnedState`·`pin_operational_state`) | 단위: v1·v2 기준값 불변, v3 기준값 = rule-set.md v3.8 (c)~(h), 잘못된 형식 거부. 통합: 020 적용 DB에 v3 행 넣고 고정 | API v3 기준값 합의 |
| 2 | 그래프 층 A Python 구현(묶음·모호·`precedes`·`hands_off`·`missing`) + 관계 입력 읽기(relation-rules.md 3.2, `channel_id` 포함) → `relationInputs` | 신규 `relation_graph.py`·`relation_inputs.py` | 공용 벡터 `process-graph-id-vectors.json`, 작은 거래 고정 데이터 | WebUI 벡터 추가분(묶음·모호 예시) |
| 3 | 내장 하드룰 `hard:transaction-failed`(7절)·`hard:unregistered-interface`(4.1) | `hard_rules.py`(`HARD_RULES`·`read_hard_rule_snapshot`·`HardRuleSelection`), `method-catalog.json`·`methods/registry.py` | 단위: 거래 행 0·1·여러 실행, 응답 코드 제외 목록, 위험도 `{byCode, default}` | API 내장 목록 |
| 4 | 판정 조립: 과제 사전 분류(relation-rules.md 3.3), `_rank`(내장 → relation 저장 순 → protocol 저장 순), 대조 집합, relationNotes·`protocolReview` 기록 | `attempt_v04.py`(`_tasks`·`run_attempt`), `decision.py`(`_rank`), `evidence_v4.py`(`_check_hard_rules`·`build_evidence`) | 단위: 방법 순서·n, 중간/최종 n 일치 | — |
| 5 | 관계 규칙 판정 kind 3종 + soft `scope` 선택 | 신규 `relation_rules.py`, `attempt_v04.py` | 단위: relation-rules.md 3.1·5절 표 행마다 1건 | Trainer 후보 형식 |
| 6 | 프로토콜 판정(3절 경로, 5절 판정, 4.1 미등록) | 신규 `protocol_rules.py` | 단위: 3.4 사유마다 1건, 갈라짐 2경로(하나 불일치 → T), 기능 꺼짐 → 기록 없음, 미등록 → T | Trainer 같은 정의 — 공용 시험 벡터 [protocol-path-vectors.json](protocol-path-vectors.json)(Trainer 시험도 읽기 권고) |
| 7 | 재판정: 탐색 주기 작업(거래 관측 커서·판정 이벤트 커서, 잠금 81742), 사전 검사 ①~⑤, `process-input-v2-recheck` 작업 생성, `readiness.relation` 검사 | 신규 `recheck_job.py`, `jobs.py`(재판정 작업 생성), `runner.py`(`relationRecheck` 기록·실행 위치) | 통합(임시 DB): 거래 행 도착 → 30초 뒤 1회, 두 번째 삽입 무시, 24시간 밖 제외 | DB 커서 저장 위치 |
| 8 | 나머지 계약 반영: detection-decision.md(4.1·4.2·11.4·11.6·11.7)·queues.md(rule-set.md는 0단계) | `server/contracts/` | 문서 검토 | 각 세션 합의 |

- 배포: Detector v3(1~7)는 API v3 저장보다 먼저. 1만 먼저 배포해도 v3 행을 읽을 수 있지만 관계·프로토콜 판정이 없으면 v3 행의 새 규칙은 시도 실패로 막아야 한다(조용히 무시 금지) — 1단계에서 "v3 행에 아직 구현 안 된 kind가 있으면 시도 실패"를 넣고 5·6단계에서 푼다
  - 1단계 실패 코드(시도 실패 사유, `run_jobs` 실패 문자열) [제안 — Detector 1단계 구현 `server/worker/detector/operational_state.py` `check_rule_set_version`·`hard_rules.py` `read_hard_rule_snapshot`]: 1단계에서 v3 행의 켜진 관계 규칙·`scope` 있는 소프트룰·프로토콜 항목을 `rule_set_v3_unsupported:<id>`로 막았고, 5단계(관계 규칙·scope 소프트룰)와 6단계(프로토콜 항목)가 판정을 갖춰 모두 풀었다. 새 내장 하드룰 2개도 판정을 갖췄다(`hard:transaction-failed` 3단계, `hard:unregistered-interface` 6단계). 프로토콜 항목 저장값 이상 → `invalid_protocol_rule:<id>`(꺼져 있어도, 아래 "6단계 구현 세부"). 판정 계획에 실행기가 없는 하드룰이 들어오면 같은 코드로 시도 실패(`hard_rules.py` `hard_rule_runners`, 방어). v1·v2 행의 v3 전용 요소 → `protocol_rules_require_v3`(`protocolRules` 키) / `relation_rules_require_v3`(`relationRules` 키·소프트룰 `scope` 키·새 내장 하드룰). v3 항목의 `enabled`가 boolean이 아니거나 배열이 아님 → `invalid_rule_set_snapshot:<relationRules|protocolRules>`. hash 불일치는 기존 `rule_set_hash_mismatch`. 저장소·그래프 불변 조건 위반(`relation_focus_unavailable`·`relation_graph_inconsistent`·`relation_transaction_columns_mismatch`)도 시도 실패(relation-rules.md 3.4). 6단계 뒤 "구현 안 됨" 때문의 시도 실패는 남지 않았다
- **구현 상태**(Detector — 1~7단계 구현, 8단계 계약 반영)
  - 2단계: 층 A Python 구현 `server/worker/detector/relation_graph.py`(TS `processGraph.ts`와 같은 노드·간선 — 공용 id·없음 벡터와 TS 출력 저장본 `server/worker/tests/fixtures/relation-graph-cases.json` 24사례로 확인), 관계 입력 읽기 `relation_inputs.py`(relation-rules.md 3.2, `channel_id`·`adapter_type`·`process_hub_id` 포함). WebUI 벡터 추가분(묶음·모호 예시)은 아직 없어 Detector 시험 사례로 대신한다
  - 3단계: `hard:transaction-failed` 판정(`hard_rules.py` `evaluate_transaction_failed`, relation-rules.md 7.2). `hard:unregistered-interface`는 내장 목록·위험도 읽기 — 평가(4.1 표의 기능 켜짐 행)는 6단계
  - 4단계: 과제 사전 분류 `relation_plan.py`(거래 행 없음 → relationNotes `transaction_pending`, 미등록 규칙 → 기능 꺼짐이라 기록 없음), `_rank`(내장 → `hard:rel-*` → `hard:proto-*`, 같은 순위는 저장 순), 대조 집합(`evidence_v4.py` `_check_hard_rules` — 이 판정에서 과제로 만든 하드룰), evidence `relationInputs`·`relationNotes`(관계 입력을 읽은 판정만). `protocolReview`는 6단계
  - 5단계: 관계 규칙 판정 `server/worker/detector/relation_rules.py`(relation-rules.md 2·3·5절), 소프트룰 scope 선택 `soft_rules.py` `in_scope`(4절). 켜진 관계 규칙·scope 있는 소프트룰은 이제 판정한다(`rule_set_v3_unsupported` 해제). 구현 세부는 relation-rules.md 3.4
  - 6단계: 프로토콜 판정 `server/worker/detector/protocol_rules.py`(3·4.1·5절). 켜진 프로토콜 항목은 이제 판정한다(`rule_set_v3_unsupported` 해제 — 이 코드는 판정 계획에 실행기가 없는 하드룰이 들어올 때의 방어로만 남는다). 구현 세부는 아래 "6단계 구현 세부"
  - 7단계: 재판정 탐색 주기 작업 `server/worker/detector/recheck_job.py`(별도 프로세스, Compose `recheck` profile `relation-recheck`, 잠금 81742), 사전 검사 ①~⑤(현재 룰 세트), `process-input-v2-recheck` 작업 생성(`jobs.py` `enqueue_recheck`), 재판정 시도의 `readiness.relation` 검사(`attempt_v04.py` `recheck_reference`, 어긋나면 시도 실패 `relation_recheck_reference_invalid`). 커서는 migration 024 `run_recheck_runs`(DB 세션 확정 전 [제안]). 구현 세부는 relation-rules.md 6.5. 남은 시도 실패 코드는 모두 저장소 이상(저장 검증을 거치지 않은 스냅샷·불변 조건 위반)이고 "구현 안 됨" 때문의 시도 실패는 없다
  - 배포 전제(남은 것): DB 024 적용 → Detector(1~7단계)·`recheck` 서비스 → API v3 저장(rule-set.md v3.7). 024가 없으면 `recheck`는 회차마다 실패하고(판정에는 영향 없음) 보류가 첫 판정에 남는다
  - 8단계(계약 반영): detection-decision.md 3.1(새 방법 id 형식)·4.1~4.4(내장 4 → 6, 관계·프로토콜 하드룰의 방법 버전·결과 코드)·11.4(`relationInputs`·`relationNotes`·`protocolReview`·`relationRecheck`, `methodResults` 순서, v3 투영 제외)·11.6(`capacity` 뜻 확장·세부 사유·새 시도 실패 코드)·11.7(상한), queues.md(재판정 작업), method-catalog.md(내장 목록 6개 — 목록 추가는 API v3 배포와 함께), rule-set.md·relation-rules.md의 낡은 구현 상태 문구. 모두 [제안](각 세션 합의 대기)
- **6단계 구현 세부** [제안 — `server/worker/detector/protocol_rules.py`]
  - 스냅샷 검증(시도 실패, 꺼진 항목도 검사): id 형식·`enabled`·`severity`·`interfaceId`(없음 값 금지)·`paths`(1~64개, 경로마다 `channels` 1~64개, 원소는 없음 값이 아닌 문자열, 같은 항목 안 같은 경로 금지) 위반 → `invalid_protocol_rule:<id>`. 같은 `interfaceId` 항목 2개 → 뒤 항목 id로 `invalid_protocol_rule:<id>`. 같은 id → `duplicate_method_id`. 항목 수 상한 500은 API 저장 검증만 본다. 켜진 항목은 시도 시작 방법 수(`ensure_executable`)에 들어간다
  - 경로 만들기 `build_routes`: 3.2 그대로(Trainer `server/worker/trainer/protocol_paths.py` `transaction_routes`와 같은 정의). 묶음 모호 판단은 그래프 층 A와 같은 함수(`relation_graph.py` `retry_group_ambiguous`). 갈래 순서는 시작 단계에서 깊이 우선, 갈래는 `process_id` 코드 포인트 순. 공용 시험 벡터 [protocol-path-vectors.json](protocol-path-vectors.json)(합성 값 29사례, 기대값은 손으로 적음) — Detector 단위 시험이 읽고, Trainer 구현에도 같은 결과임을 확인했다(입력 순서를 뒤집어도 같음)
  - 판정 순서(4.1 표): 기능 꺼짐 → 기록 없음 / 판정 관측 `transaction_id` 없음 → relationNotes `not_applicable` / `transaction_id_missing` / 거래 행 없음·도착 확정 전 → `deferred_to_transaction` / 붙이는 판정이 아님 → 기록 없음 / 인터페이스(3.1a) → 항목·미등록 규칙 순. **입력 상한(`relationInputs.truncated`)이면 붙이는 판정을 정할 수 없어 그 거래의 모든 판정에서 평가한다**(relation-rules.md 3.4 `required_step`의 `graph_truncated`와 같은 방식 — 켜진 항목과 미등록 인터페이스 모두 `capacity` + `graph_truncated` 보류, 4.1 표 예외)
  - 대표 행 모호(3.1a)의 "후보 행들의 `interface_id`가 모두 같음"은 관계 입력의 거래 행 조회가 함께 센다(`relation_inputs.py` `_TRANSACTIONS` — 없음 값 실행 수와 `COLLATE "C"` 최소·최대, 기록은 `RelationInputs.common_interface_id`, evidence에는 남기지 않음)
  - `protocolReview`는 판정 계획이 아니라 최종 결과로 넣는다(`evidence_v4.py` `build_evidence` — 그 방법이 최종 `methodResults`에서 T일 때만)
  - 방법 결과 evidence: N·T `[{interfaceMatched, routes: [{steps, matched}]}]`(`steps`는 process 노드 id), 미등록 T는 `interfaceMatched: false`·모든 경로 `matched: false`(경로를 만들 수 없으면 `routes: []`), 보류 `[{reason}]`. `protocolReview`는 T일 때만, 키는 5.3 그대로(`ruleSetRevision` = 시도에 고정한 룰 세트 리비전, `transactionObservationId` = 대표 행, 모호면 null)
  - 하드룰 대조(`evidence_v4.py` `_check_hard_rules`): 프로토콜 방법은 판정마다 많아야 1개, `hard:proto-*`는 시도에 고정한 켜진 항목이어야 하고, T의 위험도는 항목 `severity`(미등록은 `hardRules` 항목 `severity`)와 같아야 한다. 어긋나면 `hard_rule_selection_mismatch`
  - relationNotes 순서: 내장(`hard:transaction-failed`) → 관계 규칙 → 프로토콜
- 한계(CSV 재생 순서): CSV 재생 수집 경로는 거래 행을 PROCESS보다 먼저 커밋한다(`server/worker/collector/input_store.py` 정렬 `('T','P','M','B')`, `input_runner.py` tick마다 1행, P 커밋 즉시 detect 작업) — 거래 행이 있다는 것만으로 3.1 구조 전제("그 거래의 PROCESS가 다 기록됨")를 쓰면 뒤 PROCESS가 아직 없는 첫 판정에서 `required_step`·`precedes` 오탐이 난다. 그래서 "거래 행 도착"을 **도착 확정**(최소 지연 30초)으로 정의한다(3.4). 남는 오탐 조건은 행 사이 간격이 아니라 **그 거래의 TRANSACTION 행 커밋부터 마지막 PROCESS 커밋까지 누적 시간(≈ PROCESS 수 ÷ 재생 속도) > 30초**다 — CSV 재생은 거래마다 T → P → M 순으로 1행씩 커밋하므로(`server/worker/collector/input_store.py:41,47` 정렬, 속도 0.1~10000행/초·기본 10, `input_store.py:85-86`) 그 거래의 k번째 PROCESS 판정은 T 커밋 뒤 약 k ÷ 속도 초에 입력을 읽고, 이 값이 30초를 넘는데 뒤 PROCESS가 아직 커밋 전이면 도착 확정 상태에서 단계가 빠진 입력을 본다(예: 1행/초에서 PROCESS 31개 이상, 0.1행/초에서 4개 이상). 그래서 느린 재생·PROCESS가 많은 거래에서는 오탐이 날 수 있고, 근본 해결은 Collector 재생 순서 변경(PROCESS·MESSAGE 뒤 TRANSACTION)이다(Collector 세션 몫). 5단계 관계 규칙·6단계 프로토콜·7단계 재판정이 같은 도착 확정 정의(relation-rules.md 3.4)를 쓴다
  - 갱신(Collector #159): CSV 재생은 이제 같은 거래 묶음에서 T를 P·M·B 뒤에 커밋한다(`input_store.py` 그룹 안 순서 P→M→B→T). 새 replay-key로 준비한 재생에서는 이 한계가 생기지 않고, 이전 순서로 이미 준비된 재생에만 남는다. 30초 도착 확정은 이전 순서 재생·같은 거래 ID 재시도 T·API 수집 poll 경계 때문에 그대로 둔다.
- 성능 확인(relation-rules.md 4절 상한 상향 전제): 관계 입력 읽기 시간이 시도 기한(`deadlineMs` 기본 3000, `policy.py:15`) 안에 드는지 작은 측정 1회

## 11. 새 형식 — 입력 [확정 12/14 사용자 방향 / 세부 제안]

- 관계 입력(3.1, relation-rules.md 3.2)을 그대로 쓴다: 같은 원본·같은 `transaction_id` 원래 문자열, 실행마다 최신 리비전 1건(판정 PROCESS 자신의 실행은 판정에 쓴 `focus` 관측), PROCESS 상한 200건(넘으면 12절 `graph_truncated`). Trainer는 학습 스냅샷 안에서 같은 규칙(3.1의 Trainer 집계 기준과 같음). 새 조회는 없다
- PROCESS 행에서 쓰는 열: `process_id`·`depend_process_id`·`adapter_type`·`channel_id`·`retry_count`(지금 관계 입력 `relation_inputs.py`에 모두 있음)
- 거래 행에서 **`process_count`를 더 읽는다**(`data_transactions.process_count`, numeric, NULL 허용 — DB 002). 값은 SQL `::text` 문자열로 받는다. 거래 행 `start_channel_id`·`end_channel_id`는 새 형식에서 쓰지 않는다
  - 대표 행이 정해지면(relation-rules.md 7.2, 후보 1건 포함) 그 행의 값
  - 대표 행이 모호하고 인터페이스는 정해진 경우(3.1a): 후보 실행 **모두의 값이 유효하고 같은 정수**일 때만 그 값, 하나라도 없음이거나 서로 다르면 없음(3.1a 인터페이스 정하기와 같은 방식)
- **유효한 `PROCESS_COUNT`**: `::text` 문자열이 `^[0-9]+(\.[0-9]+)?$`(ASCII, trim 없음)에 맞고, 소수 부분이 있으면 모두 `0`이며, 정수 값이 1 이상 2147483647 이하. 그 밖(NULL·`0`·음수·`2.5`·`NaN`·`Infinity`·숫자 아닌 값)은 모두 **없음**. 예: `"2"`·`"2.0"`·`"2.000"` → 2, `"0"`·`"2.5"`·`"abc"`·NULL → 없음. 공용 벡터 `processCountValues`(값 하나)·`processCountFromExecutions`(모호한 대표 행의 실행 값들)로 시험한다
  - 구현 메모 [제안]: Detector 거래 행 조회(`relation_inputs.py` `_TRANSACTIONS`)는 앞 2행 + 창 집계만 읽으므로, 모호한 경우를 위해 "유효하지 않은 실행 수"와 유효한 값의 최소·최대를 창 집계로 더 읽는 방식을 권한다(유효하지 않음 0건 ∧ 최소 = 최대 → 그 값). SQL에서 판단해도 위 문자열 규칙과 결과가 같아야 한다(PostgreSQL numeric은 `'NaN' = 'NaN'`이 참이므로 따로 거른다). Trainer는 `TransactionRow`에 같은 값을 더하고 같은 함수로 정한다
- **무엇과 비교하나 [확인 필요]**: 12·14절은 `PROCESS_COUNT`를 **단계 묶음 수**(같은 `process_id`의 재시도 시도들을 하나로 센 수)와 비교한다. `PROCESS_COUNT`가 재시도 행까지 세는 값인지는 데이터로 확인하지 못했다 — 고객 제공 데이터(12/13 분석)의 `RETRY_COUNT`가 모두 0이라 재시도 행이 없었다. 재시도 행까지 센 값으로 확인되면 재시도가 있는 거래는 단계 묶음 수 < `PROCESS_COUNT`가 되어 `stages_incomplete` 보류로 빠지므로 그때 비교 기준을 다시 정한다

## 12. 새 형식 — 구성 만들기 [제안 — Trainer 초안·Detector 판정이 글자 그대로 공유]

1. **입력 상한**: PROCESS가 상한을 넘었으면(Detector `relationInputs.truncated`, Trainer는 실행마다 최신 리비전으로 줄인 뒤 200건 초과) → `graph_truncated`. 아래를 보지 않는다
2. **묶음**: `process_id` 원래 값이 같은 행 = 한 단계(재시도 시도들은 한 묶음 — process-graph.md 층 A 묶음과 같음, 원래 값 비교·trim 없음). `process_id`가 없음(`graph_value_absent`)인 행 → `process_id_missing`
3. **묶음 모호**: 그래프 층 A와 같은 함수(`relation_graph.py` `retry_group_ambiguous` — 시도가 2건 이상인데 재시도 번호 없는 시도가 있거나 같은 번호가 두 번) → `precedes_ambiguous`. 재시도 번호는 문자열이 아니라 **수로 읽어** 비교한다(`relation_graph.py` `retry_number` — 유한한 수만, 아니면 번호 없음). 그래서 같은 묶음의 `"1"`과 `"1.0"`은 같은 번호 두 번이라 모호다(공용 벡터 `precedes_ambiguous_retry_1_and_1_0`)
4. **시도마다 단계 값 세 개**
   - 앞 단계 분류: ASCII 공백·탭·CR·LF만 앞뒤에서 뺀 값이 정확히 `NONE`(대소문자 구분) → 시작, NULL이거나 뺀 값이 `""`·`\N` → 없음, 그 밖 → 원래 값(trim 없음)
   - 어댑터: `adapter_type`이 없음(`graph_value_absent`)이면 없음, 아니면 원래 값(trim 없음)
   - 채널: `channel_id`도 어댑터와 같은 방식
   - 한 묶음 안 시도들의 (앞 단계 분류, 어댑터, 채널)이 하나라도 다르면 → `stage_ambiguous`. 없음끼리는 같은 값으로 본다(`""`과 `\N`은 둘 다 없음)
5. **값 없음**: 시도들이 같은 묶음만 그 값으로 본다. 앞 단계가 없음 → `depend_process_id_missing`, 어댑터 또는 채널이 없음 → `stage_value_absent`(시도끼리 다른 묶음은 4의 `stage_ambiguous`만 남는다)
6. **사유 고르기**: 2~5를 **모든 행·모든 묶음에 다 본 뒤** 사유가 하나라도 있으면 그 거래는 구성 없음(일부 단계만 쓰지 않는다). 사유가 여럿이면 아래 순서에서 가장 앞선 것 하나 — 묶음·단계 번호와 무관: `graph_truncated` → `process_id_missing` → `precedes_ambiguous` → `depend_process_id_missing` → `stage_ambiguous` → `stage_value_absent` → `stages_too_many`
7. **단계 정의**: 묶음마다 `{processId, dependsOn, adapterType, channelId}`. `processId`·어댑터·채널은 원래 값, `dependsOn`은 시작이면 `null`, 아니면 원래 값
8. **보조 후보**: `processId` 원래 값이 `auxiliarySuffixes`의 어느 끝말로 끝나는 단계(대소문자 구분, 코드 포인트 단위 정확한 끝 일치, trim 없음). 끝말 목록은 판정이면 시도에 고정한 룰 세트의 `protocolOptions.auxiliarySuffixes`(v1~v4 행이나 키가 없으면 기본값 `["_STUB", "_DEV", "_GW"]`, rule-set.md v5.2), Trainer면 작업 입력 값(trainer-service.md)
   - 유효한 `PROCESS_COUNT`(11절)가 있고 **전체 단계 수(보조 후보 포함) = `PROCESS_COUNT`** → 보조 후보도 보통 단계로 센다(그 값에 들어간 행이므로). 뺀 단계 없음
   - 그 밖(`PROCESS_COUNT` 없음, 또는 수가 다름) → 보조 후보를 모두 비교에서 뺀다. 뺀 `processId` 목록(코드 포인트 순)을 근거에 남긴다(16·17절 `auxiliary`)
   - **보조 후보도 2~5 검사를 받는다**(보조 행의 값 문제도 사유가 된다) [제안]. 이유: 사유가 끝말 설정과 `PROCESS_COUNT`에 따라 달라지지 않게 — 같은 거래가 보조 후보를 셀 때와 뺄 때 다른 사유를 내지 않는다
9. **셀 단계** = 8에서 빼지 않은 단계. 셀 단계가 **64개 초과** → `stages_too_many`(보조 후보로 뺀 단계는 세지 않는다). 사유 고르기는 6과 같은 순서(이 사유는 2~5 사유가 없을 때만 생기므로 항상 마지막)
10. 셀 단계가 0개(모든 단계가 보조 후보로 빠짐)면 사유는 없고 구성 키는 `null`이다 — 14절 3·4번에서 보류로 끝난다

- **사슬(시작 단계 수, 끊김, 순환)은 보지 않는다.** 구성 비교에는 순서가 필요 없다. 그래서 이전 형식의 `start_ambiguous`·`chain_broken`·`channel_absent`·`channel_ambiguous`·`path_too_long`·`routes_too_many`는 새 형식에 없다 — 보조 행 때문의 `start_ambiguous`, 행 빠짐 때문의 `chain_broken`이 사라진다
- 이전 형식과 다른 점: 시도끼리 앞 단계 분류가 다르면 이전 형식(3.2 3단계)은 `precedes_ambiguous`, 새 형식은 `stage_ambiguous`다(앞 단계도 단계 정의의 한 값이므로). 새 형식의 `precedes_ambiguous`는 묶음 모호(3)에만 쓴다
- 사유 어휘 — 판정 보류와 Trainer 초안 제외가 같은 이름. 새 cause는 만들지 않는다

| 사유 | 생기는 곳 | 판정 cause | Trainer 초안 |
|---|---|---|---|
| `graph_truncated` | 구성 만들기 1 | `capacity` | 제외 |
| `process_id_missing` | 구성 만들기 2 | `input_missing` | 제외 |
| `precedes_ambiguous` | 구성 만들기 3 | `input_invalid` | 제외 |
| `depend_process_id_missing` | 구성 만들기 5 | `input_missing` | 제외 |
| `stage_ambiguous` (새) | 구성 만들기 4 | `input_invalid` | 제외 |
| `stage_value_absent` (새) | 구성 만들기 5 | `input_missing` | 제외 |
| `stages_too_many` (새) | 구성 만들기 9 | `capacity` | 제외 |
| `process_count_absent` (새) | 비교 14절 3번 | `input_missing` | 제외(완결 아님) |
| `stages_incomplete` (새) | 비교 14절 4번 | `input_missing` | 제외(완결 아님) |
| `process_count_mismatch` (새) | 비교 14절 5번 | `input_invalid` | 제외(완결 아님) |

- 3.4의 Trainer 사전 제외(`cross_split`·`anomaly_label`·`no_transaction_row`)·3.1a 사유(`transaction_row_ambiguous`·`interface_absent`)·`transaction_id_missing`(행 단위)은 새 형식도 같다. Trainer 초안의 사유 전체 순서와 완결 거래 정의는 trainer-service.md `protocolStageDrafts`
- 공용 시험 벡터: [protocol-stage-vectors.json](protocol-stage-vectors.json)(합성 값 66사례, 기대값은 손으로 적음). Detector는 구성 만들기·비교 전부를, Trainer는 구성 만들기(`reason`·`auxiliary`·`countedStages`·`compositionKey`)와 완결 여부(`draftReason`)를 이 파일로 시험한다. 입력 행 순서를 뒤집어도 결과가 같아야 한다

## 13. 새 형식 — 구성 키 `compositionKey`

- 셀 단계마다 네 성분: `processId`, `dependsOn`(시작이면 빈 문자열 `""`), `adapterType`, `channelId` — 모두 원래 값
- 성분마다 `%` → `%25` 다음 `:` → `%3A` 다음 `|` → `%7C`로 바꾼다(이 순서 — `%`가 먼저. process-graph.md id 이스케이프에 `|`만 더한 것)
- 바꾼 성분 넷을 `:`로 이어 단계 문자열을 만들고, 단계 문자열들을 **유니코드 코드 포인트 순**으로 정렬해 `|`로 잇는다. 정렬은 이스케이프한 문자열로 한다(Python `str` 비교. JS는 `compareCodePoints` 같은 코드 포인트 비교 — 기본 `sort()`·`localeCompare` 금지)
- 셀 단계가 0개면 `null`(12절 10)
- 예: `IF_A_PR001::DB.READER:CH_A|IF_A_PR002:IF_A_PR001:DB.WRITER:CH_B`
- 정렬은 **단계 문자열 전체**로 한다(`processId`만으로 정렬하지 않는다). 둘은 다를 수 있다: `processId` `IF_P`와 `IF_P-1`은 `processId` 순이면 `IF_P`가 먼저지만, 단계 문자열은 `IF_P:…`와 `IF_P-1:…`이라 `-`(0x2D) < `:`(0x3A)로 `IF_P-1`이 먼저다(공용 벡터 `composition_key_sorted_by_whole_stage_string`). `steps`·`stages`·`countedStages`처럼 `processId` 순으로 적는 목록과 구성 키 안 단계 순서가 다를 수 있다
- 같은 구성이면 같은 키다(행 순서·재시도 수와 무관, 보조 후보로 뺀 단계는 키에 없다). 판정·비교·알림 묶음은 키 문자열을 그대로 쓰고 쪼개 읽지 않는다 — 단계별 원래 값은 `protocolReview.stages`(17절). 화면이 확정 이상 목록을 **보일 때만** 풀 수 있다: `|`로 단계, `:`로 성분을 나눈 뒤 성분마다 `%7C` → `|`, `%3A` → `:`, `%25` → `%` 순으로 되돌린다(이스케이프 덕분에 나누는 자리가 하나로 정해진다)
- 쓰는 곳: 알림 묶음 키(20절), 룰 세트 `confirmedAnomalies` 값(rule-set.md v5.2), 방법 결과 evidence(16절), `protocolReview`(17절)

## 14. 새 형식 — 비교 [확정 12/14 사용자 방향 / 표 순서는 총괄 확인]

- 대상: 켜진 새 형식 항목 E(그 인터페이스 항목)
- 구성 만들기 사유가 있으면: 방법 결과 보류 `not_ready`, cause는 12절 표, `evidence: [{"reason": "<사유>"}]`. 아래 비교를 하지 않는다
- **단계 상태**(셀 단계마다)
  - `new`: E의 `stages`에 그 `processId`가 없다
  - `changed`: 있는데 (`dependsOn`, `adapterType`, `channelId`) 중 하나라도 다르다(원래 문자열 정확 비교, `dependsOn`은 `null`끼리 같음)
  - `known`: 셋 다 같다
- **비교** — 위에서부터 처음 맞는 것 하나

| 순서 | 조건 | 결과 | 기록 |
|---|---|---|---|
| 1 | 구성 키가 E의 `confirmedAnomalies`에 있음(문자열 정확 일치) | **T**, 위험도 = E의 `severity` | 코드 `PROTO_STAGES_CONFIRMED_ANOMALY` |
| 2 | 셀 단계 중 `new` 또는 `changed`가 있음 | **N** + 확인 필요 (가) | review `stage_changed`, level `review` |
| 3 | `PROCESS_COUNT` 없음 ∧ 셀 단계 `processId` 집합이 E의 `compositions` 어느 조합과도 같지 않음 | 보류 | `process_count_absent`(`input_missing`) |
| 4 | `PROCESS_COUNT` 있음 ∧ 셀 단계 수 < `PROCESS_COUNT` | 보류 | `stages_incomplete`(`input_missing`) — 0절 결정 4 |
| 5 | `PROCESS_COUNT` 있음 ∧ 셀 단계 수 > `PROCESS_COUNT` | 보류 | `process_count_mismatch`(`input_invalid`) |
| 6 | 셀 단계 `processId` 집합이 E의 `compositions`에 없음 | **N** + 참고 (나) | review `combination_new`, level `info` |
| 7 | 그 밖 | **N** | review 없음 |

- 3번의 "구성이 아는 조합과 정확히 같다" = 2번을 통과했고(모든 셀 단계가 `known`) 셀 단계 `processId` 집합이 `compositions` 중 하나와 같음(집합 비교). 이때는 `PROCESS_COUNT`가 없어도 6·7번으로 가 N이다
- `PROCESS_COUNT`가 없으면 4·5번은 보지 않는다. 셀 단계가 0개면 2번에 걸리지 않고 3번(없음) 또는 4번(있음)에서 보류로 끝난다
- (가)가 행 빠짐(4번)보다 앞: 남은 행에 바뀐 단계가 있으면 그 사실이 근거이므로 확인 대상으로 둔다. 확정 이상(1번)은 그보다도 앞이다(확정한 구성은 행 수와 무관하게 이상)
- 확정 전용 항목(`stages: []`·`compositions: []`·`confirmedAnomalies` 1개 이상 — 새 인터페이스를 [이상으로 확정]해 만든 항목, rule-set.md v5.2): 확정한 구성과 같으면 1번 T, 아니면 모든 셀 단계가 `new`라 2번(셀 단계 0개면 3·4번 보류)
- 보조 행이 붙어 빠진 거래(12절 8)는 셀 단계로만 비교하므로 셀 단계가 아는 조합이고 수가 맞으면 7번 N이다

## 15. 새 형식 — 처음 보는 인터페이스, 룰 세트 v5 [총괄 결정 12/14, 사용자 확인 대기]

- 이 절은 0절 결정 5("구성이 어긋나도 바로 이상으로 확정하지 않는다")를 처음 보는 인터페이스에도 적용한 **12/14 사용자 방향에 따른 총괄 결정이고, 사용자 확인 대기**다. 11/13 결정 "처음 보는 인터페이스 = 이상 + 알림"(1절·4.1)을 바꾼다
- **되돌릴 수 있게 구현은 판정 함수의 한 갈래에서만 정한다**: Detector는 "항목 없음 ∧ `hard:unregistered-interface` 켜짐"의 결과를 고르는 곳 한 군데에서, 시도에 고정한 룰 세트의 hash 버전이 5 이상이면 이 절, 4 이하면 4.1 표를 쓴다. **결과 갈래(N + review `interface_new` / T `PROTO_INTERFACE_UNREGISTERED` + review v1)와 방법 버전 이름(`unregistered-interface-v2` / `unregistered-interface-v1`)은 이 한 갈래 값(hash 버전 ≥ 5인지) 하나에서 함께 정한다** — 둘을 따로 판단하지 않는다. 4.1 표의 없음 값·인터페이스 모름·입력 상한 보류의 방법 버전도 같은 값으로 고른다. 그래서 되돌릴 때 이 값을 정하는 곳 하나만 고치면 결과와 방법 버전이 함께 바뀐다. 구성 만들기·review 만들기·알림은 `interface_new`를 review 종류 하나로만 다루고 이 결정에 따로 기대지 않는다. 사용자가 되돌리면 그 갈래만 지워 v5에서도 4.1 표(T `PROTO_INTERFACE_UNREGISTERED`, review v1)로 돌아간다. 판정 결과는 이렇게 한 갈래에서만 정해지지만, 화면은 이 결정을 문장·칸으로 설명하므로(protocol-settings-ui.md — "등록되지 않은 인터페이스" 카드 문장 "이상으로 판정하지 않음" 4.1절, 그 카드의 위험도 칸 숨김 3.1절, 첫 항목 저장 때 미등록 규칙 켬 선택(3.1절 상세 머리)의 "확인 요청" 문장) 되돌릴 때 그 화면 문장·위험도 칸도 함께 바꾼다
- 대상: 기능 켜짐(4.1) ∧ 인터페이스가 정해짐(3.1a) ∧ 그 인터페이스 항목 없음(두 형식 모두) ∧ `hard:unregistered-interface` 켜짐 ∧ 룰 세트 hash 버전 ≥ 5

| 경우 | 결과 |
|---|---|
| PROCESS 입력 상한 초과(`graph_truncated`) | 보류 `capacity` + `graph_truncated` — 지금과 같다(4.1 표 예외: 붙이는 판정을 정할 수 없어 그 거래의 모든 판정에서 평가하므로) |
| 그 밖(구성을 만들었든 못 만들었든) | **N** + review `interface_new`, level `review`. 구성을 만들었으면 `stages` = 셀 단계(모두 `new`), `compositionKey` = 구성 키. 못 만들었으면 `stages: []`·`compositionKey: null`·`stagesReason` = 12절 사유. `PROCESS_COUNT` 비교(14절 3~5번)는 하지 않는다(비교할 항목이 없다) |

- 방법은 `hard:unregistered-interface`, 결과의 `methodVersion` = **`unregistered-interface-v2`** — 룰 세트 v5 판정에서 이 방법이 내는 결과 전부(위 두 행과 4.1 표의 없음 값·인터페이스 모름 보류 행 포함). 룰 세트 v1~v4 판정은 지금 그대로 `unregistered-interface-v1`(4.1 표). 어느 이름을 쓸지는 위 한 갈래 값으로 정한다(결과 갈래와 같은 값)
- 내장 하드룰 목록(`hard_rules.py` `HARD_RULES`, API `hardRuleCatalog.ts`)의 `methodVersion`은 **`unregistered-interface-v1` 그대로 둔다**. 이유: 저장된 하드룰 항목의 `methodVersion`이 목록 값과 다르면 Detector는 `hard_rule_version_unknown`으로 시도를 실패시키고, API는 목록 값과 같을 때만 저장된 위험도를 읽는다 — 목록 값을 바꾸면 v1~v4 행 판정이 실패하거나 저장 위험도가 기본값으로 돌아간다. 방법 결과의 `methodVersion`만 룰 세트 버전에 따라 고른다
- 위험도: v5에서 이 방법은 T를 내지 않으므로 `hardRules`의 `hard:unregistered-interface` `severity`는 판정에 쓰이지 않는다. 값은 hash 호환을 위해 그대로 저장하고 화면은 숨긴다(protocol-settings-ui.md 3.1절)

## 16. 새 형식 — 방법 결과·evidence [제안]

| 경우 | 방법 id | `methodVersion` | `status`·`anomalous` | `code`·위험도 | `cause` | `evidence` |
|---|---|---|---|---|---|---|
| 확정 이상(14절 1번) | `hard:proto-<id>` | `protocol-stages-v1` | `succeeded`·`true` | `PROTO_STAGES_CONFIRMED_ANOMALY`, `severity`·`riskLevel` = 항목 `severity` | `null` | 아래 모양 |
| (가)·(나)·7번 | 같음 | 같음 | `succeeded`·`false` | `null` | `null` | 아래 모양 |
| 보류(12절 사유, 14절 3~5번) | 같음 | 같음 | `not_ready`·`null` | `null` | 12절 표 | `[{"reason": "<사유>"}]` |
| v5 처음 보는 인터페이스(15절) | `hard:unregistered-interface` | `unregistered-interface-v2` | `succeeded`·`false` | `null` | `null` | 아래 모양 |
| v5 미등록 보류(입력 상한·없음 값·인터페이스 모름) | 같음 | 같음 | `not_ready`·`null` | `null` | 4.1 표와 같음 | `[{"reason": "<사유>"}]` |

- N·T `evidence`(배열 원소 1개):

```json
[{"interfaceMatched": true, "review": "stage_changed",
  "compositionKey": "IF_A_PR001::DB.READER:CH_A|IF_A_PR002:IF_A_PR001:DB.UPDATER:CH_B",
  "steps": ["process:TX1:IF_A_PR001", "process:TX1:IF_A_PR002"], "auxiliarySteps": ["process:TX1:IF_A_STUB"]}]
```

| 키 | 값 |
|---|---|
| `interfaceMatched` | 새 형식 항목으로 판정하면 `true`, v5 처음 보는 인터페이스면 `false` |
| `review` | `stage_changed`·`combination_new`·`interface_new`, review가 없으면(확정 이상 T·7번 N) `null` |
| `compositionKey` | 13절 구성 키. 구성을 못 만들었거나 셀 단계가 0개면 `null` |
| `steps` | 셀 단계의 process 노드 id(process-graph.md `process:<거래>:<processId>`), `processId` 코드 포인트 순. 구성을 못 만들었으면 `[]` |
| `auxiliarySteps` | 보조 후보로 뺀 단계의 process 노드 id, 같은 순서. 없으면 `[]` |

- 원천 값 복사(detection-decision.md 11.5 "원천 값 전체를 복사하지 않음"): 단계는 노드 id로만 남긴다(5.2와 같은 방식). `compositionKey`만 예외로 둔다 — 확정 이상 대조에 쓴 식별자이고, T에는 `protocolReview`가 없어 어느 구성이 확정 이상과 맞았는지 남길 곳이 여기뿐이다. 단계별 원래 값은 `protocolReview`(17절)에만 둔다
- 한 판정에 프로토콜 방법은 많아야 1개. `methodResults` 순서(내장 → `hard:rel-*` → `hard:proto-*`)·하드룰 대조 집합·v3 투영 제외는 5.2와 같다. 하드룰 대조의 위험도 비교는 T일 때만이라 review가 있는 N은 위험도를 대조하지 않는다
- 스냅샷 판독(시도 실패, 꺼진 항목도 검사 — 10절 "6단계 구현 세부"와 같은 원칙): 새 형식 항목이 rule-set.md v5.2 모양·상한·값 검사를 어기거나 `paths`·`stages`가 둘 다 있거나 둘 다 없으면 `invalid_protocol_rule:<id>`. 값 검사에는 **저장 단계 `dependsOn`이 앞뒤 ASCII 공백·탭·CR·LF를 뺀 값이 `NONE`인 문자열이면 무효**도 든다(시작 단계는 `null`로만 저장한다. 관측의 `NONE`은 12절 4에서 시작으로 분류되어 `null`과 비교되므로, `NONE` 문자열로 저장된 단계는 어떤 거래와도 같지 않아 늘 `changed`가 된다 — API도 저장 때 422, rule-set.md v5.3). `protocolOptions` 판독 실패 → `invalid_rule_set_snapshot:protocolOptions`. v1~v4 행에 새 형식 항목 또는 `protocolOptions` 키가 있으면 → `protocol_stages_require_v5`(rule-set.md v5.5)

## 17. 새 형식 — 알림 근거 `evidence.protocolReview` v2 [제안 — API·WebUI가 읽는 필드]

- **둘 때**: 그 판정에서 평가한 프로토콜 방법이 review(`stage_changed`·`combination_new`·`interface_new`)를 냈고, **최종 `methodResults`**의 그 방법(새 형식 항목 `hard:proto-<id>` 또는 v5 `hard:unregistered-interface`)이 `succeeded`·`anomalous: false`일 때만 판정 evidence 최상위에 둔다. 시간 초과·규칙 슬롯 부족 등으로 최종 결과가 `not_ready`·`failed`가 되면 키를 두지 않는다. 확정 이상 T·7번 N·보류에는 두지 않는다 — **확정 이상 T는 일반 이상 판정으로 알림·이상 분석에 간다**
- 이전 형식 항목(룰 세트 v3~v5)과 룰 세트 v1~v4 미등록 인터페이스 T는 지금 그대로 v1(5.3). 한 판정에 `protocolReview`는 많아야 하나
- `protocolReview`는 판정 계획이 아니라 최종 결과로 넣는다(`evidence_v4.py` `build_evidence`, 10절과 같은 위치)

```json
{"version": 2, "kind": "stage_changed", "level": "review",
 "interfaceId": "IF_A", "protocolRuleId": "hard:proto-5c1e9a07", "ruleSetRevision": 21,
 "transactionObservationId": "…",
 "compositionKey": "IF_A_PR001::DB.READER:CH_A|IF_A_PR002:IF_A_PR001:DB.UPDATER:CH_B",
 "stages": [{"processId": "IF_A_PR001", "dependsOn": null, "adapterType": "DB.READER", "channelId": "CH_A", "status": "known"},
            {"processId": "IF_A_PR002", "dependsOn": "IF_A_PR001", "adapterType": "DB.UPDATER", "channelId": "CH_B",
             "status": "changed", "registered": {"dependsOn": "IF_A_PR001", "adapterType": "DB.WRITER", "channelId": "CH_B"}}],
 "auxiliary": ["IF_A_STUB"], "processCount": 2, "stagesReason": null}
```

| 키 | 값 |
|---|---|
| `version` | `2` |
| `kind` | `stage_changed`(14절 2번) / `combination_new`(14절 6번) / `interface_new`(15절) |
| `level` | `review`(`stage_changed`·`interface_new` — 화면 "확인 필요") / `info`(`combination_new` — 화면 "참고") |
| `interfaceId` | 3.1a로 정한 인터페이스 원래 값 |
| `protocolRuleId` | 판정한 새 형식 항목 id. `interface_new`면 `null` |
| `ruleSetRevision` | 시도에 고정한 룰 세트 리비전(정수) |
| `transactionObservationId` | 대표 거래 행 관측 id, 대표 행이 모호하면 `null`(5.3과 같음) |
| `compositionKey` | 13절 구성 키. `interface_new`에서 구성을 못 만들었거나 셀 단계가 0개면 `null` |
| `stages` | 셀 단계 `[{processId, dependsOn, adapterType, channelId, status, registered?}]`, `processId` 코드 포인트 순. 값은 원래 값(`dependsOn` 시작 = `null`). `status` `known`·`changed`·`new`(14절, `interface_new`는 모두 `new`). `registered`는 `status`가 `changed`일 때만 있는 키: 항목에 등록된 정의 `{dependsOn, adapterType, channelId}`. 구성을 못 만들었으면 `[]` |
| `auxiliary` | 보조 후보로 뺀 `processId` 원래 값, 코드 포인트 순. 없으면 `[]` |
| `processCount` | 11절의 유효한 `PROCESS_COUNT` 정수, 없음이면 `null` |
| `stagesReason` | 구성을 못 만든 사유(12절 — `interface_new`에서만 생긴다. `graph_truncated`는 보류라 오지 않는다), 아니면 `null`. `interface_new`에서 셀 단계가 0개(모든 단계가 보조 후보로 빠짐, 12절 10)면 사유가 없으므로 `stages: []`·`compositionKey: null`·`stagesReason: null`이다 — 화면은 이 경우를 사유 대신 "비교할 단계가 없음(모두 보조 단계)"으로 보인다(protocol-settings-ui.md 4.1절) |

- 크기: 셀 단계 ≤ 64, `auxiliary` ≤ 입력 상한 200. 값은 원천 그대로(자르지 않음)
- 읽는 곳: 알림(notifications.md, protocol-settings-ui.md 5.1절), 확인 대기 요약(protocol-settings-ui.md 5.2절), 분석 상세(analysis-ui.md). 형식이 다르면 알림을 만들지 않는다(v1과 같은 원칙). LLM 경로 설명(protocol-explanation-job.md)은 v2를 받지 않는다(후속)

## 18. 판정 순서 전체 (두 형식, 의사코드)

판정 하나, 시도 시작 때 고정한 룰 세트 R. 이 순서의 앞부분(기능 꺼짐 ~ 인터페이스 정하기)은 지금(4.1 표, 10절 "6단계 구현 세부")과 같다.

```text
if R에 켜진 프로토콜 항목이 없음(두 형식 모두 셈):      기록 없음                                    # 4.1 기능 꺼짐
if 판정 관측 transaction_id 없음:                         relationNotes not_applicable / transaction_id_missing
if 거래 행 도착 확정 전:                                   relationNotes deferred_to_transaction       # 5.1
if 붙이는 판정이 아님 and not 입력 상한 초과:              기록 없음                                    # 5.1, 10절
v5갈래 = (R의 hash 버전 >= 5)                              # 15절의 한 갈래 값 — 아래 미등록 결과 갈래와 방법 버전 이름을 모두 이 값 하나로 정한다
미등록버전 = v5갈래이면 unregistered-interface-v2, 아니면 unregistered-interface-v1
인터페이스 = 3.1a
if 인터페이스가 없음 값 / 모름:                            4.1 표 행(미등록 규칙 켜짐이면 hard:unregistered-interface 보류, methodVersion = 미등록버전)
E = R.protocolRules에서 interfaceId가 같은 항목
if E 있음 and not E.enabled:                               relationNotes not_applicable / protocol_disabled
if E 있음 and E에 paths:                                   이전 형식 판정(3.2·5.2, protocol-path-v1, T면 protocolReview v1)
if E 있음 and E에 stages:                                  새 형식 판정(아래, protocol-stages-v1)
# 여기부터 E 없음
if hard:unregistered-interface 꺼짐:                       기록 없음
if not v5갈래:                                             4.1 표(입력 상한이면 보류 capacity, 아니면 T PROTO_INTERFACE_UNREGISTERED + review v1), methodVersion = 미등록버전
15절 갈래(v5갈래): 입력 상한이면 보류 capacity / 아니면 N + review v2 interface_new, methodVersion = 미등록버전
                                                           # [총괄 결정 12/14, 사용자 확인 대기] — 되돌릴 때 v5갈래를 정하는 한 줄만 고친다

새 형식 판정(E):
  사유, 보조, 셀 = 구성 만들기(PROCESS 행, R.protocolOptions.auxiliarySuffixes, PROCESS_COUNT)    # 12절
  if 사유:                                                 보류(cause 12절 표), evidence [{reason}]
  키 = 구성 키(셀)                                         # 13절
  상태 = 셀 단계마다 new / changed / known                 # 14절
  if 키 in E.confirmedAnomalies:                           T PROTO_STAGES_CONFIRMED_ANOMALY, 위험도 E.severity
  if 상태에 new 또는 changed:                              N + review v2 stage_changed(level review)
  if PROCESS_COUNT 없음 and 셀 processId 집합 not in E.compositions:   보류 process_count_absent
  if PROCESS_COUNT 있음 and 셀 수 < PROCESS_COUNT:         보류 stages_incomplete
  if PROCESS_COUNT 있음 and 셀 수 > PROCESS_COUNT:         보류 process_count_mismatch
  if 셀 processId 집합 not in E.compositions:              N + review v2 combination_new(level info)
  N
```

- `protocolReview`는 위에서 review를 낸 방법이 최종 `methodResults`에서도 `succeeded`·`anomalous: false`일 때만 둔다(17절)
- 미등록 인터페이스의 결과 갈래(N + review v2 / T + review v1)와 방법 버전 이름(`unregistered-interface-v2` / `-v1`)은 같은 `v5갈래` 값에서 나온다(15절). 두 곳에서 hash 버전을 따로 보지 않는다

## 19. 새 형식 — 판정 자리·재판정·적용 시점

- 판정 자리·시점·입력·도착 확정·붙이는 판정·`deferred_to_transaction`·재판정 탐색·룰 세트 고정은 **5.1과 같다**(두 형식 공통). 새 형식이라고 새 조회·새 재판정 계기를 만들지 않는다. 거래 행 조회에 `process_count`만 더한다(11절)
- 재판정 사전 검사 ⑤(5.1) 그대로: "다시 평가한 결과가 N이 아니면(T 또는 방법 결과 보류) 대상". **review가 있는 N도 N이므로 재판정을 일으키지 않는다.** 새 형식 보류(`stages_incomplete` 등)는 지금 보류와 같이 대상이 될 수 있다
- **적용 시점**: 룰 세트 저장([정상 프로토콜에 추가]·[이상으로 확정]·보조 끝말 변경 포함) 뒤 **시작하는 판정 시도부터** 적용한다(시도 시작 때 룰 세트 고정, 지금과 같음). 저장은 재판정을 일으키지 않는다
- **[이상으로 확정] 전에 나온 같은 구성의 판정은 정상으로 남는다.** 이미 기록된 판정은 다시 판정하지 않는다(판정 행은 추가만 된다). 그 판정들의 알림 묶음은 읽을 때 현재 룰 세트와 대조해 "이상으로 확정됨"으로 보인다(20절). [정상 프로토콜에 추가]도 같다 — 이미 기록된 판정·review는 그대로이고 묶음만 "정상 프로토콜에 추가됨"으로 보인다
- 다른 계기(관계 규칙·`hard:transaction-failed`)로 재판정되는 시도는 그 시도 시작 때의 현재 룰 세트를 따른다(5.1 끝 항목과 같음). 그래서 확정 뒤에 재판정된 관측의 최신 판정은 T일 수 있다(옛 판정 행은 N 그대로)

## 20. 새 형식 — 알림 묶음·버튼 [확정 12/14 사용자 방향 / 세부 제안 — API·화면은 protocol-settings-ui.md 5.1·5.2절]

- 묶음 키 = (`interfaceId`, `compositionKey` 또는 `""`). 같은 구성이 반복되면 묶음 하나의 판정 수·처음·마지막 판정만 는다. v2 묶음과 v1 묶음(`interfaceId`, `pathKey`)은 섞지 않는다(항목 키 식이 다르다)
- 표시 등급: `level` `review` = "확인 필요", `info` = "참고". 묶음의 `kind`·`level`·단계 값은 묶음 안 **가장 최근 판정**의 review로 정한다(룰 세트가 바뀌면 같은 구성이 다른 kind를 낼 수 있다)
- **행이 빠진 거래의 구성**(아래 "행 빠짐 구성"): review `processCount`가 있고 review `stages` 수(셀 단계 수) < `processCount`인 묶음 [총괄 결정 12/14]. 판정 규칙(14절 순서)은 바꾸지 않는다 — 이런 review는 14절 2번(`stage_changed` — (가)가 4번 행 빠짐 보류보다 앞)과 15절(`interface_new` — `PROCESS_COUNT`를 비교하지 않음)에서만 생긴다(`combination_new`는 4번을 지난 뒤라 생기지 않는다). 이 구성은 행이 빠진 거래의 일부라 정상 조합으로 등록하지 않는다. 아래 상태·버튼 규칙에서 이것만 다르다
- **묶음 상태 `resolution`**: 저장하지 않고 **읽을 때 현재 룰 세트(최대 버전)와 대조**해 계산한다(위에서부터 처음 맞는 것). 항목의 켜짐 여부는 보지 않는다
  1. `confirmed`: 그 인터페이스 항목이 새 형식이고 `compositionKey`가 그 항목 `confirmedAnomalies`에 있음
  2. `added`: 그 인터페이스 항목이 새 형식이고, review `stages`의 모든 단계가 항목 `stages`에 같은 `processId`·같은 (`dependsOn`, `adapterType`, `channelId`)로 있고, 그 `processId` 집합이 항목 `compositions`에 있음. **행 빠짐 구성은 조합 조건을 보지 않는다**(모든 단계가 같은 정의로 등록돼 있으면 `added`) [제안 — 아래 [정상 프로토콜에 추가]가 조합을 더하지 않고, 등록 뒤 같은 모양 거래는 14절 4번 보류라 review가 다시 나지 않으므로]. review `stages`가 `[]`(구성을 못 만듦·셀 단계 0개)이면 그 인터페이스에 단계가 1개 이상인 새 형식 항목이 있을 때 `added` [제안 — 비교할 구성이 없어 "인터페이스가 등록됨"으로 본다]
  3. 그 밖 `null`(처리 전)
- 버튼(관리자, `resolution: null`일 때)
  - [정상 프로토콜에 추가]: 그 인터페이스 프로토콜 상세를 **알림 구성을 미리 반영한 상태**로 연다 — `changed` 단계는 정의를 관측 값으로 바꾸고, `new` 단계는 더하고, 셀 단계 `processId` 집합을 조합에 더한다(항목이 없으면 새 형식 새 항목). 관리자가 확인창 뒤 저장 → 새 버전. 지금 항목이 이전 형식이면 [관측 구성으로 바꾸기]처럼 같은 id의 새 형식 항목으로 바꾸는 미리 반영이다(경로는 없어진다 — 확인창에 표시). `stages`가 `[]`인 알림은 미리 반영 없이 상세만 연다
    - 행 빠짐 구성: 단계 정의 교체(`changed`)·추가(`new`)만 미리 반영하고 **조합은 더하지 않는다**. 화면은 조합을 더하지 않은 까닭을 알린다(protocol-settings-ui.md 4.1절 [사용자 확인 문구]). 새 항목이거나 이전 형식 항목을 바꾸는 경우처럼 조합이 0개가 되면 그대로는 저장되지 않으므로(rule-set.md v5.3 12번 — 단계가 1개 이상이면 조합 1개 이상) 조합을 추가해야 저장할 수 있다는 것도 함께 알린다
  - [이상으로 확정]: 확인창 뒤 룰 세트 저장으로 그 항목 `confirmedAnomalies`에 `compositionKey`를 더한다 → 새 버전. 항목이 없으면(새 인터페이스) 확정 전용 항목(`stages: []`·`compositions: []`·`confirmedAnomalies: [키]`·`severity: "critical"`·`enabled: true`)을 만든다. `compositionKey`가 `null`이거나 지금 항목이 이전 형식이면 이 버튼을 두지 않는다(더할 곳·확정할 구성이 없다). 키가 저장 상한(rule-set.md v5.2, 16384 코드 포인트)을 넘으면 저장이 422가 되므로 화면이 먼저 막는다
    - 행 빠짐 구성: 확인창에 "행이 빠진 거래의 구성이라, 확정하면 그 뒤 같은 모양으로 행이 빠진 거래가 이상으로 판정된다"는 경고를 더한다(14절 1번 확정 이상이 4번 행 빠짐 보류보다 앞이기 때문. 문장은 protocol-settings-ui.md 4.1절 [사용자 확인 문구])
  - 두 버튼 모두 확인창 뜻: 저장 뒤 시작하는 판정부터 적용되고, 이미 정상으로 기록된 같은 구성 판정은 다시 판정하지 않는다(19절). 문구는 protocol-settings-ui.md 4.1절 [사용자 확인 문구]
- 확인 대기 요약(protocol-settings-ui.md 5.2절): 알림 조회 범위 안 v2 묶음 중 `resolution`이 `null`인 것을 인터페이스별 `level` 수로 센다 — 프로토콜 목록의 "확인 대기" 열
- 이전 형식 알림(v1)의 [이상 유지]·DB 023은 그대로다(5.3·8절). v2 알림에는 [이상 유지]가 없다
- **룰 세트 v5에서 v1 알림**(이전 형식 항목의 `path_unmatched`, 룰 세트 v1~v4 판정 때 나온 `interface_unregistered`) [총괄 결정 12/14 — API·화면은 protocol-settings-ui.md 5절]: 룰 세트 v5의 API·화면은 새 항목을 새 형식으로만 만들므로(0절) 5.3의 "항목이 없으면 새 항목"(경로를 가진 이전 형식 새 항목)은 v1~v4 화면의 동작이고, v5에서는 아래와 같다
  - [정상 프로토콜에 추가]: 그 인터페이스 항목이 **이전 형식**이면 지금처럼 경로를 그 항목 `paths`에 더한 편집 상태로 연다. 항목이 **새 형식이거나 없으면** 미리 반영 없이 새 형식 상세만 연다(경로를 더하지 않는다 — 채널 경로는 단계 구성에 더할 수 없다)
  - `resolution` `added`: 경로가 있는 알림은 그 인터페이스 항목이 이전 형식이고 `paths`에 그 경로가 있음 **또는** 그 인터페이스 항목이 새 형식임(단계 구성으로 등록되어 그 경로 비교가 없어짐). 경로 없는 알림(`routes: []`)은 형식과 무관하게 그 인터페이스 항목이 있으면 `added`. `kept`(DB 023 이상 유지 기록)는 그대로
- 알림 시점(`first_seen`)·관리자 전용·범위 이동·읽음은 v1 알림과 같다(protocol-settings-ui.md 5절)

## 21. 새 형식 — 영역별 할 일·시험 [제안]

| 영역 | 할 일 | 계약 |
|---|---|---|
| DB | migration 040: `ops_rule_set_revisions.content_hash_version` CHECK `(1,2,3,4,5)`. 새 표 없음 | rule-set.md v5.5 |
| Detector | `relation_inputs.py` `process_count`(11절), `protocol_rules.py` 새 형식 판독·구성 만들기·비교·15절 갈래·review v2, `operational_state.py` hash v5·`protocolOptions`·`protocol_stages_require_v5`, `evidence_v4.py` review v2 | 11~19절, rule-set.md v5 |
| Trainer | `process_count` 읽기, 새 초안 `protocolStageDrafts`(새 파일 권장), `parse_input`에 `protocolOptions`, `protocolPathDrafts` 중단 | trainer-service.md, 12절 |
| API | `ruleSetContract.ts` v5 저장 검증·422·변경 요약·hash, `ruleCandidates.ts` 작업 입력 `protocolOptions`, `protocolDrafts.ts` 새 초안, `notificationReadModel.ts` v2 묶음·상태, 확인 대기 요약 API | rule-set.md v5, protocol-settings-ui.md, notifications.md |
| WebUI | 프로토콜 목록(확인 대기 열·보조 끝말 편집)·상세(단계 표·그래프·조합·확정 이상·초안·[관측 구성으로 바꾸기]), 알림 버튼 2개, 분석 상세 표시 | protocol-settings-ui.md, analysis-ui.md |

- 시험: 공용 벡터 [protocol-stage-vectors.json](protocol-stage-vectors.json)(12~15절, Detector 전부·Trainer 구성 만들기와 완결 여부), hash 기준값 v5-a·v5-b(rule-set.md v5.6 — Python `worker/tests/test_rule_set_v5.py`·Node `backend/tests/rule-set-v5.test.mjs`)
- 합성 벡터의 탐지는 정의대로 만든 사례라 맞는 것이 당연하다. 실제 효과(행 빠짐 이상·보류가 보류로, 보조 행 때문의 보류가 정상으로 바뀌는지)는 고객 데이터 전후 비교로 따로 확인한다
