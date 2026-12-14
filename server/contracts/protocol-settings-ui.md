Created: 2026-11-13T22:30:00+09:00
Updated: 2026-12-14T17:41:00+09:00
Author: Claude Code(WebUI builder), 12/14 개정 프로토콜 단계 구성 작업 builder
Status: current — 실험 기능. 판정 의미는 Detector [protocol-rules.md](protocol-rules.md), 저장 형식·검증은 [rule-set.md](rule-set.md) v3·v5 절. **12/14 개정(0절) 구현 포함** — 새 화면 문장은 4.1절 사용자 확인 문구(확정은 사용자)

# 프로토콜 설정(정상 프로토콜) 화면·API 계약

- 범위: 룰 설정 › 프로토콜 설정(목록 → 인터페이스 상세) 화면, 관측 경로 초안 읽기 API, 룰 세트 v3 저장에서 API가 정한 값(본문·스냅샷 상한·경고 문장), 알림 [정상 프로토콜에 추가]·[이상 유지]
- 근거: 사용자 결정 11/13(프로토콜 설정 = 룰 하위 페이지, 인터페이스별 허용 경로 = 채널 순서 전체, 안전 상한만, 처음 보는 경로·인터페이스 = 이상 + 알림, 추가는 그 뒤 판정부터, 룰 세트 안에 저장, LLM은 설명만)
- 구현: 백엔드 `backend/src/ruleset/ruleSetContract.ts`(v3 검증·hash)·`ruleSetStore.ts`·`protocolDrafts.ts`, `backend/src/services/notificationReadModel.ts`(알림), 프론트 `frontend/src/features/detection/rules/protocols/`, `frontend/src/features/notifications/`

## 0. 12/14 개정 — 단계 구성(새 형식) [확정 12/14 사용자 방향 / 세부 제안]

- 판정 단위가 채널 경로에서 **단계 구성**으로 바뀐다(protocol-rules.md 0절). 화면은 새 항목을 **새 형식**(단계·조합·확정 이상)으로만 만들고, 이전 형식(채널 경로) 항목은 "이전 형식" 표시와 [관측 구성으로 바꾸기]로 옮기게 한다
- 저장: 룰 세트 v5(rule-set.md v5 절) — 새 형식 항목, 최상위 `protocolOptions.auxiliarySuffixes`(보조 단계 이름 끝)
- 초안: `GET /api/rule-set/protocol-drafts`가 Trainer `protocolStageDrafts`를 읽는다(2절). `protocolPathDrafts`만 있는 옛 결과는 초안 없음(`not_in_result`, 다시 만들기 필요)
- 알림: 새 형식 판정은 **정상 판정에** `protocolReview` v2를 붙이고, 알림은 (인터페이스, 구성 키) 묶음으로 "확인 필요"·"참고"를 띄운다. 버튼 [정상 프로토콜에 추가]·[이상으로 확정](5.1절). 이전 형식 알림(v1)과 [이상 유지]는 그대로(5절)
- 확인 대기 요약 `GET /api/rule-set/protocol-reviews/summary`(5.2절) — 프로토콜 목록의 "확인 대기" 열·상단 건수
- 이 개정의 화면 문장은 모두 **[사용자 확인 문구]**(4.1절) — PR 본문에 표시하고 사용자가 확정한다

## 1. 저장 — `PUT /api/rule-set`(rule-set.md v3.6) 재사용

- 프로토콜 항목은 룰 세트 스냅샷 `protocolRules[]`에 있다. 별도 저장 경로 없음 — 화면은 현재 상태 전체(`GET /api/rule-set`) + 바꾼 프로토콜 항목을 본문으로 보낸다(전체 상태 치환). 서버 미리보기(`POST /api/rule-set/preview`) → 확인창 → 저장. 충돌 409·검증 422는 코드 그대로 안내, 운영 룰은 그대로
- 본문 상한: 저장(`PUT /api/rule-set`)·미리보기(`POST /api/rule-set/preview`)만 **관리자 확인 뒤** JSON 본문 **2MB**(v3 본문은 프로토콜 경로 전체를 담음), 룰 세트 라우터의 그 밖 경로는 64KB 그대로. 넘으면 413 `request_too_large`. 일반 사용자의 큰 본문은 읽기 전에 403
- 스냅샷 상한(rule-set.md v3.6 "스냅샷 전체 크기 상한은 API·DB가 정한다"): 저장할 스냅샷 JSON UTF-8 **4MiB** 초과 422 `rule_set_snapshot_too_large`(새 코드). DB `snapshot jsonb`는 크기 CHECK 없음
- 경고 문장(`warnings[]`): `relation_handoff_without_precedes` = relation-rules.md 4절 문장 그대로, `protocol_unregistered_without_entries` = "켜진 프로토콜 항목이 없어 등록되지 않은 인터페이스 규칙이 아무것도 판정하지 않습니다."(WebUI 결정). 미리보기의 새 관계 규칙 경고는 `ruleId: null` + `clientRef`
- 첫 항목 저장: 현재 `protocolRules`가 비어 있고 `hard:unregistered-interface`가 꺼져 있으면 상세 화면이 그 규칙 켜기를 **미리 선택**해 같은 저장에 싣는다(사용자가 끌 수 있음, rule-set.md v3.5). 이미 켜져 있으면 선택 칸 없음
- 새 항목 `source` = 초안을 읽었으면 `{jobId, snapshotId, period}`(초안 작업), 경로 `source` = 초안에서 고른 경로 `{kind:"draft", jobId}` / 알림에서 가져온 경로 `{kind:"alert", decisionId}` / 직접 입력 = 없음. 기존 경로·항목의 source는 서버가 저장값 유지(hash 입력 아님)
- 기본값: 새 항목 `severity` = `critical`(protocol-rules.md 4절), `enabled` = true
- **v5(12/14)**: 저장은 그대로 이 `PUT`(rule-set.md v5.3). 화면이 만드는 새 항목은 새 형식 `{id: null, clientRef, interfaceId, stages, compositions, confirmedAnomalies, severity, enabled, source?}`만이다(API는 이전 형식 새 항목도 받지만 화면은 만들지 않는다). 새 항목 `source` = 초안을 읽었으면 `{jobId, snapshotId, period}`, 알림에서 만들면 `{kind: "alert", decisionId}`(항목 `source`만 — 단계·조합에는 출처가 없다). 보조 단계 이름 끝은 본문 최상위 `protocolOptions`로 보낸다(바꿀 때만 — 생략하면 지금 값 유지). 422 코드는 rule-set.md v5.3 표 그대로 안내
- v5 상한 표시: 단계 `N/64`, 조합 `N/64`, 확정 이상 `N/64`, 보조 끝말 `N/16`(각 32자). 상한이면 추가 단추를 끈다. 서버 검증이 최종

## 2. 관측 구성 초안 — `GET /api/rule-set/protocol-drafts[?interfaceId=]`(관리자)

- 원천(12/14): 가장 최근 **성공한** `recommend_relations` 작업 결과(`run_jobs.result_summary`, 규칙 추천과 같은 결과 — rule-candidates-ui.md 2절 정렬)의 끝 키 **`protocolStageDrafts`**(Trainer, [trainer-service.md](trainer-service.md) "프로토콜 단계 구성 초안" 절). 새 표 없음, 결과를 고치지 않는다. 결과에서 이 키만 꺼내 읽는다
- 응답 `state`:
  - `protocol_drafts_unavailable` + `reason`: `no_result`(성공 작업 없음) / `not_in_result`(결과에 `protocolStageDrafts` 키가 없음 — `protocolPathDrafts`만 있는 12/14 전 결과 포함. 화면은 "다시 만들기 필요"). `latestJob`(가장 최근 작업, 상태 무관), `not_in_result`면 `job`. **빈 초안·가짜 초안으로 바꾸지 않고, 옛 `protocolPathDrafts`를 새 모양으로 바꿔 내지도 않는다**
  - `available`: `{state, latestJob, job, snapshotId, sourceId, period{from,until}, version, split, parameters, excludedReasons, transactionIdMissingRows, interfaces[]}`. `version`·`split`·`parameters`·`excludedReasons`·`transactionIdMissingRows`는 Trainer 값 그대로. `interfaces[]` = Trainer 인터페이스 객체에서 `stages`·`compositions`를 뺀 값(나머지 키 그대로) + `listedStages`·`listedCompositions`(그 두 배열의 길이). `interfaceId`를 주면 `interface` = 그 인터페이스의 Trainer 객체 **그대로**(`stages`·`compositions` 포함), 학습 기간에 없으면 `interface: null`(오류 아님)
- 엄격 검사(형식이 다르면 503 `protocol_drafts_invalid`, 해석하지 않음): `version` = 1(아니면 503 `protocol_drafts_version_unsupported`). `parameters`의 `auxiliarySuffixes`(문자열 배열)·`minTransactions`·`rarePercent`·`maxStages`·`maxProcessRows`·`maxOutputStages`·`maxVariants`·`maxAuxiliaryProcessIds`·`maxOutputCompositions`(양의 정수)·`reasonOrder`(문자열 배열 — 다른 키는 보지 않음). 건수는 0 이상 정수, `status` ∈ {`draft`, `insufficient_evidence`}, 사유 키 ⊆ `parameters.reasonOrder`, 인터페이스 `interfaceId` 문자열·중복 없음, `auxiliary{transactions, processIds(문자열 배열, ≤ maxAuxiliaryProcessIds), omittedProcessIds}`, 단계 수 ≤ `maxOutputStages`·단계 `{processId(문자열, 인터페이스 안 중복 없음), dependsOn(null 또는 문자열), adapterType, channelId(문자열), transactions}` + 선택 `variants`(2개 이상 ≤ `maxVariants`, 원소 `{dependsOn, adapterType, channelId, transactions}`)와 `omittedVariants`(`variants`가 있을 때만, 정수), `omittedStages`, 조합 수 ≤ `maxOutputCompositions`·조합 `{processIds(비지 않은 문자열 배열, 조합 안 중복 없음), transactions, ratio(0~1), rare(boolean)}`·같은 `processIds` 집합 두 번 없음, `distinctCompositions`, `omittedCompositions{compositions, transactions}`. 결과 머리 `relationContractVersion`이 다르면 503 `rule_candidate_contract_unsupported`(규칙 추천과 같음)
- 쿼리·권한·오류 형식은 지금 그대로: `interfaceId`만(1~512자). 다른 키 400 `unknown_protocol_draft_filter`, 형식 오류 400 `invalid_interface_id`. 토큰 없음 401, user 403 `admin_required`, 저장소 503 `rule_set_storage_unavailable`
- 자동 채택 없음: 화면은 조합·단계마다 체크(기본 해제) → [선택한 구성 추가] → 저장
- (12/13까지) 같은 경로가 `protocolPathDrafts`(채널 경로 초안)를 읽어 `paths[]`를 냈다. 12/14 개정 뒤 API는 그 키를 읽지 않는다(Trainer가 더 만들지 않음, trainer-service.md)

## 3. 화면 — 탐지 설정 › 룰 설정 › 프로토콜 설정

- 룰 설정 진입 카드 "프로토콜 설정": "인터페이스별 허용 경로 · 정상 프로토콜 N개(켜짐 M개)" + `추천 n건 보기`(규칙 추천 › 실행 흐름 규칙 › 경로, [rule-candidates-ui.md](rule-candidates-ui.md) 8절) + [설정 보기]. 룰 설정 화면 저장은 프로토콜 항목을 현재 값 그대로 싣는다(편집은 이 하위 화면에서만)
- 목록 `/detection/rules/protocols`: 안내 한 줄, "등록되지 않은 인터페이스" 카드(내장 하드룰 `hard:unregistered-interface` 이름·조건은 서버 값, 켜기·위험도 — 바꾸면 바로 확인창 → 저장, 켜졌는데 켜진 항목이 없으면 경고 문장), 정상 프로토콜 목록(현재 운영 버전·등록 수·켜짐 수, 초안 상태 한 줄, [인터페이스 추가], 검색 — 인터페이스 ID 부분 일치·대소문자 무시). 표: 인터페이스 · 허용 경로 수 · 위험도 · 상태(켜짐/꺼짐/미등록) · 학습 기간 관측(경로 N개 · 거래 M건 · 근거 부족). 행 = 등록 항목 + 초안에 있는 미등록 인터페이스. 행 클릭 → 상세(뒤로가기 = 목록)
  - 정상 프로토콜 목록 카드 머리: `추천 n건 보기`(규칙 추천 › 실행 흐름 규칙 › 경로 `?tab=flow#recommend-paths`, 돌아올 곳 = 이 목록, n = [rule-candidates-ui.md](rule-candidates-ui.md) 2-1절 건수 요약 `counts.protocol` — 초안 인터페이스 중 근거 부족이 아니고 아직 등록되지 않은 수, 꺼진 항목도 등록으로 봄) + [인터페이스 추가]. **[후보 작업 요청]은 규칙 추천 화면 한 곳으로 옮겼다**(사용자 11/15 — 같은 확인창·API·문구, 접수되면 규칙 추천 목록·관측 경로 초안·건수 요약을 다시 읽음). 초안 결과 작업과 다른 최근 작업(`latestJob`)은 그대로 초안 상태 줄 옆 `최근 작업 <상태> · <시각> · <작업 id 8자>`(작업 상세 링크, 실패는 `실패 · <코드>`)이고, 대기·실행 중이면 초안을 5초마다 다시 읽는다 → 성공하면 그 결과의 초안이 표에 들어온다(2절 "가장 최근 성공한 작업")
  - 규칙 추천 › 실행 흐름 규칙 › 경로 구역도 같은 초안 요약(인터페이스 · 허용 경로 수 · 상태 · 학습 기간 관측)을 보이고 행 → 이 상세로 온다(뒤로가기 = 그 탭)
- 상세 `/detection/rules/protocols/:interfaceId`(주소의 인터페이스 ID는 `encodeURIComponent`, 값은 원래 문자열 그대로): 운영 버전·등록 여부(내부 규칙 id는 보이지 않음)·[항목 삭제]·[저장](변경 있고 확인 필요 없을 때), 켜기·위험도, 첫 항목이면 미등록 규칙 켬 선택(1절), 허용 경로 표(채널 칩을 화살표로 — 공백이 보이게, 같은 채널 연속은 합치지 않음, 추가 표시·삭제·저장하면 삭제될 경로 줄), [경로 추가](한 줄에 채널 하나, 값 그대로·CR만 뗌, 빈 값·`\N`·중복·64단계 초과는 먼저 막음), 관측 경로 초안(단추를 눌렀을 때만 조회 — 기준 기간·경로를 만든 거래 수·갈라진 거래 수·근거 부족·경로를 만들지 못한 거래 사유별 건수·표시하지 않은 경로 요약, 경로 표 선택 · 경로 · 거래 · 비율 · 표시(드묾 n% 미만·갈라진 거래 N건), 이미 허용된 경로는 "허용됨")
  - 경로 설명(관리자, [protocol-explanation-job.md](protocol-explanation-job.md) 11절 확정 문구): 초안을 읽은 뒤 그 인터페이스가 초안에 있거나 현재 운영 버전에 등록돼 있으면 초안 카드 아래 "LLM 설명" 칸 [경로 설명 보기] → `explain_protocol` 관측 경로 대상(`jobId` = 초안 작업, `ruleSetRevision` = 현재 운영 버전, 편집 중 값은 쓰지 않음). 같은 대상의 기존 작업은 이어서 보이고, 실패 `경로 설명 실패 · <코드>`, LLM 꺼짐 `경로 설명 · generation_service_unavailable`
  - 관측 경로 초안을 읽은 뒤(단추를 누른 뒤) 최근 후보 작업(`latestJob`)이 대기·실행 중이면 초안을 5초마다 다시 읽는다(목록과 같은 진행 중 조회). 다시 읽는 동안 [관측 경로로 초안 만들기]는 잠깐 꺼진다. 단추를 누르기 전에는 읽지 않는다
- 상한 표시: 허용 경로 `N/64`, 64개면 [경로 추가] 꺼짐. 서버 검증이 최종(422 코드 그대로)
- 비율 표기: 규칙 추천 충족률과 같은 한 자리 내림(0·1만 정수)

### 3.1 v5 화면 — 단계 구성(12/14) [제안 — 화면 세부는 WebUI 결정, 문장은 4.1절 사용자 확인 문구]

- 위 3절 목록·상세의 경로 관련 부분은 **이전 형식 항목**에만 남는다. 새 항목과 새 형식 항목은 아래를 따른다. 데스크톱 화면(휴대폰 폭 최적화 없음)
- 룰 설정 진입 카드 "프로토콜 설정": "인터페이스별 단계 구성 · 정상 프로토콜 N개(켜짐 M개)"(N·M은 새·이전 형식 항목을 함께 셈). `추천 n건 보기`·[설정 보기]는 3절 그대로. 3절 첫 줄의 "인터페이스별 허용 경로 · …"는 이전 화면(v≤4) 문장
- 목록 `/detection/rules/protocols`
  - 상단: 안내 문장, **확인 대기 건수**(5.2절 요약 `totals` — "확인 필요 n · 참고 m", 0이면 숨김), "보조 단계 이름 끝" 편집 칸(`protocolOptions.auxiliarySuffixes` 칩 목록 + 추가·삭제, 최대 16개·각 32자, 값 그대로·빈 값·`\N`·중복은 먼저 막음 → 바꾸면 확인창(서버 미리보기 변경 요약 `protocol_options_updated`) → 저장)
  - "등록되지 않은 인터페이스" 카드: 켜기만 보인다. v5에서는 이 규칙이 이상을 내지 않으므로(protocol-rules.md 15절) **위험도 선택은 숨긴다**(저장값은 그대로 실어 보냄). (protocol-rules.md 15절 결정에 기댐 — 사용자가 되돌리면 카드 문장(4.1절)·위험도 칸도 되돌림)
  - 표 열: 인터페이스 · 형식(새 형식 / 이전 형식(채널 경로)) · 단계 수 · 조합 수 · 확정 이상 수 · 위험도 · 상태(켜짐/꺼짐/미등록) · **확인 대기**(그 인터페이스의 요약 `review`·`info` — "확인 필요 n · 참고 m", 없으면 빈칸) · 학습 기간 관측(완결 거래 N · 근거 부족). 이전 형식 행의 단계·조합 칸은 "—"
  - 행 = 등록 항목 + 초안에 있는 미등록 인터페이스 + 요약에 확인 대기가 있는데 항목이 없는 인터페이스(새 인터페이스). 기본 정렬: 확인 대기가 있는 행 먼저, 그다음 인터페이스 ID 순 [제안]
- 상세 `/detection/rules/protocols/:interfaceId` — 새 형식 항목·새 항목
  - 머리: 운영 버전·등록 여부·형식·[항목 삭제]·[저장], 켜기·위험도(확정 이상 T의 위험도), 첫 항목이면 미등록 규칙 켬 선택(1절 그대로)
  - **단계 표**: processId · 앞 단계(시작이면 "시작") · 어댑터 · 채널 · 표시(초안과 정의가 다름 / 초안에 정의가 둘 이상) · [삭제]. [단계 추가](네 값 입력, 값 그대로·CR만 뗌, 빈 값·`\N`·같은 processId·64개 초과는 먼저 막음 — 앞 단계는 "시작" 선택 또는 값). 공백이 보이게 표시
  - **단계 그래프**: 단계를 노드(processId·어댑터·채널), 앞 단계 → 단계를 간선으로 그린 그래프 1개(규칙 추천 화면 `PatternGraphView` 재사용 권장). 앞 단계 값이 등록된 단계에 없으면 끊긴 간선으로 표시(저장은 막지 않음 — 판정은 사슬을 보지 않는다)
  - **조합 표**: 조합마다 processId 칩 · 초안 거래 수·비율·드묾(초안을 읽었을 때) · [삭제]. [조합 추가]는 등록된 단계에서 고른다(1~64개). 단계를 지우면 그 단계를 쓰는 조합을 먼저 알린다(저장 검증 `protocol_composition_invalid`)
  - **확정 이상 목록**: 확정한 구성 키마다 단계 표로 풀어 보인다(표시할 때만 키를 풂 — protocol-rules.md 13절) · [삭제](확정을 거두는 저장). 확정 전용 항목(`stages: []`)은 단계·조합 표 대신 "이상으로 확정한 구성만 있는 항목" 안내
  - **초안 패널**(단추를 눌렀을 때만 조회 — 지금과 같음): 기준 기간 · 완결 거래 · 근거 부족 · 제외 사유별 건수 · 보조 단계(거래 수·이름) · 단계 표(가장 흔한 정의, 정의가 둘 이상이면 `variants`를 펼쳐 고름) · 조합 표(선택 · 조합 · 거래 · 비율 · 드묾, 이미 등록된 조합은 "등록됨"). [선택한 구성 추가] = 고른 조합과 그 조합의 단계(고른 정의)를 편집 상태에 더함 → 저장
  - 미리 반영(알림 [정상 프로토콜에 추가]에서 열림, 5.1절): 바뀐 단계 정의 교체·새 단계 추가·조합 추가를 편집 상태로 보이고 표에 "알림에서 가져옴" 표시. 저장 전에는 운영 룰이 바뀌지 않는다. **행이 빠진 거래의 구성**(5.1절 — 알림 단계 수 < `processCount`)이면 조합은 더하지 않고 그 까닭을 보이며, 그래서 조합이 0개가 되면 조합을 추가해야 저장할 수 있다고 함께 보인다(4.1절). v1 알림에서 열 때 항목이 새 형식이거나 없으면 미리 반영 없이 연다(5절)
  - LLM 경로 설명 칸은 새 형식 항목에서 보이지 않는다(protocol-explanation-job.md — 후속)
- 상세 — **이전 형식 항목**: 지금 화면(허용 경로 표·[경로 추가]) 그대로 + "이전 형식(채널 경로)" 표시(LLM 경로 설명 칸은 두지 않는다 — 관측 경로 초안을 더 만들지 않아 `observed_paths` 접수가 400으로 거절된다, protocol-explanation-job.md 머리말) + **[관측 구성으로 바꾸기]**: 초안을 읽어 같은 id의 새 형식 항목으로 바꾸는 편집 상태를 만든다(기본 선택 = 드묾이 아닌 조합 전부와 그 조합 단계의 가장 흔한 정의, 관리자가 고침). 저장하면 경로는 없어진다(확인창의 변경 요약 `formatChanged`). 그 인터페이스 초안이 없거나 근거 부족이면 단추를 끄고 사유를 보인다
- 비율 표기는 3절과 같다

## 4. 화면 문장(새 문장 — 근거는 결정 11/13·protocol-rules.md·rule-set.md 용어)

- 목록 안내: "인터페이스별 허용 경로(거치는 채널 순서 전체)를 등록합니다. 켜진 항목이 있으면 거래 완료 때 그 인터페이스의 허용 경로에 없는 경로는 이상으로 판정합니다."
- 경고: "켜진 프로토콜 항목이 없어 등록되지 않은 인터페이스 규칙이 아무것도 판정하지 않습니다."
- 첫 항목: "등록되지 않은 인터페이스의 거래도 이상으로 판정(첫 항목 저장 때 함께 켬, 끌 수 있음)"
- 적용 시점: "저장 이후 새 판정부터 적용됩니다. 이미 이상으로 기록된 판정은 다시 판정하지 않습니다."
- 확인 필요: "허용 경로를 1개 이상 등록해 주세요" / "허용 경로는 64개까지입니다"
- 초안: [관측 경로로 초안 만들기], "학습 기간에 관측된 경로를 코드가 집계했습니다. 확인한 경로만 골라 허용 경로에 추가하고 저장합니다.", "학습 기간에 이 인터페이스의 경로가 관측되지 않았습니다.", "관측 경로 초안 없음 · 성공한 규칙 추천 후보 작업 결과가 없습니다", "관측 경로 초안 없음 · 최근 후보 작업 결과에 경로 집계가 없습니다(경로 집계 전 Trainer 결과)"
- 경로 입력: "채널 ID를 한 줄에 하나씩 거치는 순서대로 입력합니다(시작 → … → 끝). 값은 입력한 그대로 저장합니다.", "빈 값·\N인 채널은 저장할 수 없습니다.", "이미 있는 허용 경로입니다.", "경로 하나는 64단계까지입니다."
- 삭제: "<인터페이스> 항목(허용 경로 N개)을 삭제합니다. 다음 확인창에서 저장하면 운영에 반영됩니다."
- 알림에서 연 상세: "알림에서 가져온 경로를 허용 경로에 더했습니다. 저장하면 정상 프로토콜에 추가됩니다(그 뒤 판정부터 적용)."
- 사유 이름(protocol-rules.md 3.4): 학습 분할 경계·이상 라벨 거래·거래 행 없음·거래 행 모호·인터페이스 없음·단계 수 상한 초과·PROCESS_ID 없음·선행 모호·선행 값 없음·시작 단계 모호·선행 사슬 끊김·채널 없음·채널 모호·경로 단계 상한 초과·경로 수 상한 초과
- 관계 규칙(룰 설정 표): "관계 규칙: 표시할 항목이 없습니다." · 규칙 추천 승인: "승인됨 · 현재 룰 세트에 같은 조건의 규칙이 있습니다", "승인하면 룰 세트 새 버전으로 저장되고 되돌리기할 수 있습니다"
- 알림(5절): [이상 유지] 확인창 "<인터페이스> · <경로> 알림을 이상으로 유지합니다. 같은 경로는 다시 알리지 않으며 되돌릴 수 없습니다(모든 관리자에게 적용).", 실패 "이상 유지를 저장하지 못했습니다.", "정상 프로토콜 확인 · 처음 보는 경로|등록되지 않은 인터페이스", "인터페이스 <ID> · 경로 <채널 → …>|경로를 만들 수 없음 · 판정 N건", [정상 프로토콜에 추가]·[이상 유지](결정 11/13 버튼 이름), "이상 유지됨"·"정상 프로토콜에 추가됨"

### 4.1 v5 화면 문장 — 모두 [사용자 확인 문구](12/14, PR 본문에 표시, 확정은 사용자)

- 룰 설정 진입 카드(3.1절): "인터페이스별 단계 구성 · 정상 프로토콜 N개(켜짐 M개)"
- 목록 안내: "인터페이스별 정상 프로토콜(단계 구성)을 등록합니다. 거래 완료 때 등록된 단계 구성과 비교해, 바뀐 단계나 처음 보는 조합이 있으면 확인 요청을 보냅니다. 관리자가 이상으로 확정한 구성만 이상으로 판정합니다."
- 등록되지 않은 인터페이스 카드: "등록되지 않은 인터페이스의 거래가 오면 확인 요청을 보냅니다(이상으로 판정하지 않음)."
- 보조 단계 이름 끝: "이 끝말로 끝나는 단계는 PROCESS_COUNT에 들지 않을 때 비교에서 뺍니다." / "끝말은 16개까지, 각 32자까지입니다."
- 확인 대기: "확인 필요 n · 참고 m"
- 형식: "이전 형식(채널 경로)" / [관측 구성으로 바꾸기] 안내 "관측 초안의 단계 구성으로 이 항목을 바꿉니다. 저장하면 채널 경로는 없어지고 단계 구성으로 비교합니다." / 초안 없음 "이 인터페이스의 관측 구성 초안이 없어 바꿀 수 없습니다."
- 초안: [관측 구성으로 초안 만들기], "학습 기간에 단계 행이 모두 있는 거래(완결 거래)로 단계 정의와 조합을 집계했습니다. 확인한 구성만 골라 추가하고 저장합니다.", "관측 구성 초안 없음 · 최근 후보 작업 결과에 단계 구성 집계가 없습니다(다시 만들기 필요)", "정의가 둘 이상인 단계입니다. 쓸 정의를 고르세요."
- 상한: "단계는 64개까지입니다" / "조합은 64개까지입니다" / "이상으로 확정한 구성은 64개까지입니다" / "이 구성은 너무 길어 이상으로 확정할 수 없습니다"
- 확정 전용 항목: "이상으로 확정한 구성만 있는 항목입니다. 정상 구성을 등록하려면 단계와 조합을 추가하세요."
- 알림 제목: "정상 프로토콜 확인 · 단계 구성 변경 확인 필요" / "정상 프로토콜 확인 · 처음 보는 조합(참고)" / "정상 프로토콜 확인 · 등록되지 않은 인터페이스 확인 필요", 본문 "인터페이스 <ID> · 바뀐 단계 n · 새 단계 m · 판정 N건" / "인터페이스 <ID> · 구성을 만들 수 없음 · <사유> · 판정 N건" / (구성을 만들었지만 비교할 단계가 0개 — `stages: []`·`stagesReason: null`, 모든 단계가 보조 단계로 빠짐) "인터페이스 <ID> · 비교할 단계가 없음(모두 보조 단계) · 판정 N건"(단계가 없는 두 본문도 어느 인터페이스인지 보이도록 앞에 인터페이스를 붙임 — 분석 상세 칸은 칸 설명에 인터페이스가 이미 있어 그대로), 상태 "정상 프로토콜에 추가됨"·"이상으로 확정됨"
- [이상으로 확정] 확인창: 제목·명령 "이상으로 확정", 문장 "<인터페이스>의 이 구성을 이상으로 확정합니다. 저장한 뒤 시작하는 판정부터 같은 구성을 이상으로 판정합니다. 이미 정상으로 기록된 같은 구성의 판정은 다시 판정하지 않습니다." (항목이 없으면 끝에 "이 인터페이스에 이상으로 확정한 구성만 있는 항목을 만듭니다.") (행이 빠진 거래의 구성(5.1절)이면 경고로 더함: "이 구성은 단계 행이 빠진 거래에서 나왔습니다. 확정하면 그 뒤 같은 모양으로 단계 행이 빠진 거래도 이상으로 판정합니다.")
- 알림에서 연 상세: "알림의 구성을 정상 프로토콜에 반영했습니다(바뀐 단계 정의 교체·새 단계·조합 추가). 저장하면 새 버전이 되고, 저장한 뒤 시작하는 판정부터 적용됩니다. 이미 기록된 판정은 다시 판정하지 않습니다." / 행이 빠진 거래의 구성이면 대신 "알림의 단계 정의를 정상 프로토콜에 반영했습니다(바뀐 단계 정의 교체·새 단계). 이 구성은 단계 행이 빠진 거래에서 나와 조합에는 더하지 않았습니다. 저장하면 새 버전이 되고, 저장한 뒤 시작하는 판정부터 적용됩니다. 이미 기록된 판정은 다시 판정하지 않습니다." + 조합이 0개면 "조합을 1개 이상 추가해야 저장할 수 있습니다."
- 새 사유 이름(protocol-rules.md 12절 표): 단계 값 모호(`stage_ambiguous`)·단계 값 없음(`stage_value_absent`)·비교하는 단계가 64개를 넘음(`stages_too_many`)·PROCESS_COUNT 없음(`process_count_absent`)·단계 행 빠짐(`stages_incomplete`)·PROCESS_COUNT보다 단계가 많음(`process_count_mismatch`). 화면 문구에는 계약 용어 "셀 단계"를 쓰지 않는다
- 분석 상세(analysis-ui.md): "구성 변경 확인 필요" / "처음 보는 조합(참고)" / "등록되지 않은 인터페이스 확인 필요", 비교표 열 "단계 · 앞 단계 · 어댑터 · 채널 · 등록된 정의 · 상태(같음/바뀜/새 단계)", 비교할 단계가 0개(`stages: []`·`stagesReason: null`)면 표 대신 "비교할 단계가 없음(모두 보조 단계)"

## 5. 알림 [정상 프로토콜에 추가]·[이상 유지](notifications.md 프로토콜 항목) — 이전 형식(v1)

> 이 절은 `protocolReview` v1 알림(이전 형식 항목·룰 세트 v1~v4의 미등록 인터페이스 T)이다. 그대로 둔다. v2 알림은 5.1절

- 원천: 알림 조회 범위(최근 5,000 이벤트) 안 최종 판정의 `evidence.protocolReview`(protocol-rules.md 5.3 — 프로토콜 방법이 T일 때만 있음). `version` 1, `kind` ∈ {`path_unmatched`, `interface_unregistered`}, `interfaceId` 비지 않은 문자열이 아니면 알림을 만들지 않는다
- 묶음 = (`interfaceId`, `pathKey`) — `routes[]` 중 `matched: false`인 경로마다(pathKey는 Detector 값 그대로, 쪼개 읽지 않음). `interface_unregistered`이고 `routes: []`면 인터페이스 단위 묶음(pathKey 없음). 항목 키 `protocol:` + sha256(`jsonb_build_array(interfaceId, pathKey 또는 '')::text`) 16진 64자
- 알림 시점: 묶음이 조회 범위 안에서 **처음 나온 판정 1번**(사유 `first_seen`). 같은 묶음이 다시 나와도 순번을 바꾸지 않고 판정 수만 는다. 사용자 알림 설정(판정 기준·위험도 하한)과 무관
- **처리 전 묶음의 범위 이동**: 첫 판정이 범위(최근 5,000 이벤트) 밖으로 밀리면 범위 안 가장 이른 판정이 새 순번이 된다 → 처리하지 않은 경로가 계속 나오면 다시 미확인이 된다(의도 — 아직 처리되지 않은 확인 요청). 처리한 묶음은 아래와 같이 다시 알리지 않는다
- **관리자만**: 프로토콜 항목은 관리자 목록·배지에만 있다(명령이 관리자 전용). 일반 사용자 목록·배지·읽음 요청에는 없다
- [정상 프로토콜에 추가](관리자, 처리 전): 그 인터페이스 프로토콜 상세를 **경로를 더한 초안**으로 연다(항목이 없으면 새 항목) → 일반 저장과 같은 확인창·동시 편집 규칙 → 룰 세트 새 버전. 재판정 없음, 그 뒤 판정부터(protocol-rules.md 5.1). 경로 없는 미등록 알림(`routes: []`)은 경로를 더하지 않고 상세만 연다(protocol-rules.md 5.3 [제안]). 알림에서 바로 저장하지 않는 이유: 확인창(변경 요약·꺼지는 이상 규칙 확인·경고)을 룰 설정과 같은 자리에서 보이기 위함
  - **룰 세트 v5(12/14 개정 뒤 API·화면)** [총괄 결정 12/14, protocol-rules.md 20절]: 화면은 새 항목을 새 형식으로만 만든다(3.1절). 그래서 그 인터페이스 항목이 **이전 형식**일 때만 위처럼 경로를 그 항목 `paths`에 더한 편집 상태로 열고, 항목이 **새 형식이거나 없으면** 경로를 더하지 않고(미리 반영 없음) 새 형식 상세만 연다 — 위 "항목이 없으면 새 항목"(경로를 가진 이전 형식 새 항목)은 v5에서 쓰지 않는다
- [이상 유지](관리자, 처리 전): 되돌릴 수 없는 전역 기록이라 **확인창** 뒤에만 요청(제목·명령 "이상 유지", 문장 "<인터페이스> · <경로> 알림을 이상으로 유지합니다. 같은 경로는 다시 알리지 않으며 되돌릴 수 없습니다(모든 관리자에게 적용)." — 경로 없는 알림은 인터페이스만). 확인창은 알림 작은 창 밖에 연다. `POST /api/notifications/protocol-alerts/keep` 본문 `{interfaceId, pathKey | null}`(키 정확히 둘, 값 그대로 — `interfaceId` 1~512자, `pathKey` 비지 않은 문자열 또는 null). 룰 세트·판정은 바꾸지 않는다(판정은 이상 그대로, Detector는 이 기록을 읽지 않음). 지금 조회 범위에 그 묶음이 없으면 404 `protocol_alert_not_found`, 본문 오류 400 `invalid_protocol_keep_request`, user 403 `admin_required`. 기록 = 023 `ops_protocol_alert_keeps`(시스템 전역, 묶음당 1행, 추가만) `kept_through_seq` = 그 묶음의 현재 최대 순번. 두 번째 요청은 처음 기록 유지(`alreadyKept: true`). 누른 관리자에게는 그 항목 읽음. 응답 `{key, keptThroughSeq, keptAt, keptBy, alreadyKept, latestSeq, unreadCount}`
- **다시 알리지 않음**(protocol-rules.md 8절 사용자 결정): 이상 유지 뒤 항목 순번은 `kept_through_seq`를 넘지 않고, 그 순번이 조회 범위 밖(≤ 최대 이벤트 id − 범위)이면 **읽음으로 본다** — 범위 정리 DELETE로 그 항목 읽음 행이 지워져도 같은 묶음이 다시 나와 미확인이 되지 않는다. 목록에는 남고 "이상 유지됨" 표시(다시 보려면 프로토콜 설정에서 확인)
- 추가됨: 현재 룰 세트에 그 인터페이스 항목이 있고 그 경로가 허용 경로에 있으면(경로 없는 알림은 항목이 있으면) `resolution: "added"` — Detector는 옛 판정을 고치지 않으므로 화면이 현재 룰 세트와 대조(protocol-rules.md 5.3 권고)
  - 룰 세트 v5(새 형식 항목이 있을 수 있음, protocol-rules.md 20절): 경로가 있는 알림은 그 인터페이스 항목이 **이전 형식이고 `paths`에 그 경로가 있거나**, 그 인터페이스 항목이 **새 형식이면**(단계 구성으로 등록되어 경로 비교가 없어짐) `added`. 경로 없는 알림(`routes: []`)은 형식과 무관하게 그 인터페이스 항목이 있으면 `added`. 이상 유지(`kept`) 판단은 그대로
- 항목 읽음: 023 `ops_user_protocol_alert_reads`(022 항목 읽음과 같은 규칙 — 022 표의 키 CHECK가 UUID 형식이라 따로 둠). "모두 읽음"은 022 순번 그대로 적용

### 5.1 v2 알림 — 단계 구성 확인 [정상 프로토콜에 추가]·[이상으로 확정] (12/14) [제안]

- 원천: 알림 조회 범위(5절과 같음) 안 **최종** 판정의 `evidence.protocolReview` **version 2**(protocol-rules.md 17절 — 정상 판정에 붙음). 판별(통과하지 않으면 알림을 만들지 않음): 객체, `version` = 2, `kind` ∈ {`stage_changed`, `combination_new`, `interface_new`}, `level`이 `kind`와 맞음(`combination_new`만 `info`, 나머지 `review`), `interfaceId` 비지 않은 문자열, `compositionKey` 비지 않은 문자열 또는 null, `stages` 배열
  - **v1 판별과 따로 둔다**: 지금 `notificationReadModel.ts` `protocolReviewListedSql`(v1만)은 LLM 경로 설명 접수와 함께 쓰므로 v1만 받게 그대로 두고, 알림 목록에는 v1 또는 v2를 받는 판별을 따로 둔다(protocol-explanation-job.md — 설명은 v1만)
  - 후보 좁히기는 지금처럼 038 부분 색인(`protocolReview`가 객체인 판정). v2는 정상 판정에 붙으므로 "이상인 행만 evidence를 푼다"는 최적화(notifications.md 비용 항목)에 기대지 말고 이 색인으로 찾는다
- 묶음 = (`interfaceId`, `compositionKey` 또는 `""`). 항목 키 `protocol:` + sha256(`jsonb_build_array(2, interfaceId, coalesce(compositionKey, ''))::text`) 16진 64자 — 원소 3개라 v1 키(원소 2개)와 겹치지 않는다. 023 읽음 표 키 형식(`^protocol:[0-9a-f]{64}$`)과 맞다
- 항목 필드는 notifications.md `protocol` 항목 v2(`reviewVersion: 2`, v1 항목에는 `reviewVersion: 1`을 더함). 알림 시점(`first_seen`)·처리 전 묶음의 범위 이동·**관리자만**·항목 읽음(023 `ops_user_protocol_alert_reads`)은 5절과 같다. 묶음의 `kind`·`level`·`stages`·`auxiliary`·`processCount`·`stagesReason`·`protocolRuleId`는 묶음의 **가장 최근 판정** review 값
- **행이 빠진 거래의 구성**(protocol-rules.md 20절): 묶음 review의 `processCount`가 있고 `stages` 수 < `processCount`. `stage_changed`·`interface_new`에서만 생긴다(판정 규칙은 그대로). 아래 상태·두 버튼에서 이것만 다르게 다룬다
- 상태 `resolution`(저장하지 않고 읽을 때 현재 룰 세트와 대조, protocol-rules.md 20절): `confirmed`(구성 키가 그 인터페이스 새 형식 항목 `confirmedAnomalies`에 있음) → `added`(모든 review 단계가 같은 정의로 등록되어 있고 `processId` 집합이 조합에 있음 — 행이 빠진 거래의 구성은 조합 조건을 보지 않음 [제안], `stages: []`면 단계가 1개 이상인 새 형식 항목이 있음) → 그 밖 `null`. 처리한 뒤 저장 뒤 시작한 판정에서는 같은 구성에 v2 review가 생기지 않는다(확정 뒤에는 T — 일반 이상 알림, 추가 뒤에는 review 없는 N). 그래서 v1 `kept_through_seq` 같은 저장 기록이 필요 없다. 룰 세트를 되돌려 등록·확정이 빠지면 다시 `null`(처리 전)이 된다(의도). 처리 전 묶음의 범위 이동·읽음은 5절 v1과 같다
- [정상 프로토콜에 추가](관리자, `resolution: null`): 그 인터페이스 프로토콜 상세를 **알림 구성을 미리 반영한 편집 상태**로 연다(3.1절) — `changed` 단계는 관측 정의로 교체, `new` 단계 추가, 셀 단계 `processId` 집합을 조합에 추가(이미 있으면 그대로). 항목이 없으면 새 형식 새 항목, 이전 형식 항목이면 [관측 구성으로 바꾸기]와 같은 형식 변경 편집 상태(경로는 없어짐을 표시). `stages: []` 알림은 미리 반영 없이 상세만 연다. **행이 빠진 거래의 구성이면 단계 정의 교체·추가만 미리 반영하고 조합은 더하지 않는다** — 화면이 그 까닭을 알리고, 조합이 0개가 되는 경우(새 항목·이전 형식 항목을 바꿀 때)에는 조합을 추가해야 저장할 수 있다고 함께 알린다(rule-set.md v5.3 12번, 문장은 4.1절). 저장은 일반 저장과 같은 확인창·동시 편집 규칙 → 새 버전. 재판정 없음
- [이상으로 확정](관리자, `resolution: null`, `compositionKey`가 있고 16384 코드 포인트 이하이며 지금 항목이 이전 형식이 아닐 때만): **확인창**(알림 작은 창 밖, 서버 미리보기 변경 요약 포함 — 문장은 4.1절. 행이 빠진 거래의 구성이면 "확정하면 그 뒤 같은 모양으로 단계 행이 빠진 거래도 이상으로 판정"한다는 경고를 더함 — 확정 이상 비교가 행 빠짐 보류보다 앞이라서, protocol-rules.md 14·20절) 뒤에만 저장한다. 본문 = 지금 상태(`GET /api/rule-set`) + 그 항목 `confirmedAnomalies`에 키 추가(항목이 없으면 확정 전용 새 항목 `{id: null, clientRef, interfaceId, stages: [], compositions: [], confirmedAnomalies: [키], severity: "critical", enabled: true, source: {kind: "alert", decisionId}}`). 409 충돌이면 다시 읽고 다시 묻는다. 별도 API 없음(rule-set.md v5.3). 성공하면 그 묶음은 `confirmed`
- 두 버튼 모두 확인창 뜻: **저장한 뒤 시작하는 판정부터 적용, 이미 정상으로 기록된 같은 구성의 판정은 다시 판정하지 않음**(protocol-rules.md 19절)
- v2 알림에는 [이상 유지]가 없다. `POST /api/notifications/protocol-alerts/keep`은 v1 묶음만 받는다(v2 키면 지금 그대로 404 `protocol_alert_not_found` — 본문 `{interfaceId, pathKey}`로 v1 키를 만들기 때문)
- 바로가기 `/analysis/d/<decisionId>`(가장 최근 판정) — 분석 상세가 비교표를 보인다(analysis-ui.md)

### 5.2 확인 대기 요약 — `GET /api/rule-set/protocol-reviews/summary`(관리자, 12/14) [제안]

- 쓰는 곳: 프로토콜 목록의 "확인 대기" 열·상단 건수(3.1절). 알림 목록 전체를 읽지 않고 인터페이스별 수만 받는다
- 범위: **요청한 관리자의 알림 조회 범위**(최근 5,000 이벤트 ∩ 그 사용자 설정 `windowDays`일, notifications.md)와 같다 — 알림 창에서 보이는 묶음과 같은 수가 나오게
- 대상: 범위 안 v2 묶음(5.1절 판별·묶음 규칙) 중 `resolution`이 `null`인 것. v1 묶음은 세지 않는다
- 응답:

```json
{"observedAt": "2026-12-14T06:00:00.000000Z", "ruleSetRevision": 31,
 "window": {"events": 5000, "days": 7, "fromSeq": "123", "truncated": false},
 "totals": {"interfaces": 2, "review": 3, "info": 1},
 "items": [{"interfaceId": "IF_A", "review": 2, "info": 1, "lastSeenAt": "2026-12-14T05:59:00.000000Z"},
           {"interfaceId": "IF_N", "review": 1, "info": 0, "lastSeenAt": "2026-12-14T05:00:00.000000Z"}]}
```

  - `items[]`: 처리 전 묶음이 1개 이상인 인터페이스. `review`·`info` = 묶음 `level`별 묶음 수, `lastSeenAt` = 그 인터페이스 처리 전 묶음들의 가장 늦은 판정 이벤트 시각(UTC 마이크로초). 정렬: `lastSeenAt` 내림차순, 같으면 `interfaceId` 코드 포인트 순. 쪽 나눔 없음(범위가 5,000 이벤트로 묶여 있음)
  - `totals`: `items` 수와 `review`·`info` 합. `ruleSetRevision` = 상태를 대조한 룰 세트 버전(화면은 자기가 읽은 버전과 다르면 다시 읽는다). `window`는 알림 목록의 `window`와 같은 뜻
- 쿼리 키가 있으면 400 `unknown_protocol_review_filter`. 토큰 없음 401, user 403 `admin_required`, 저장소 오류 503 `rule_set_storage_unavailable`(빈 목록으로 바꾸지 않음)
- 구현: 알림 목록과 같은 판별·묶음·상태 계산 함수를 쓴다(두 곳 숫자가 어긋나지 않게). 새 표·migration 없음

## 6. 배포 순서·미검증

- 배포: DB 020(적용됨) → DB 023·024(재판정 커서)·025(응답 코드 사전, response-codes-ui.md) 적용(모두 새 표만 추가, 기존 코드 영향 없음) → 역할 스크립트 재적용(023·024·025 GRANT를 모두 전제) → **Detector v3**(로더 + 관계·프로토콜·새 내장 판정·재판정, protocol-rules.md 10절) → **API v3 + 이 WebUI**(함께). API v3 저장은 Detector v3 배포 확인 뒤에만(rule-set.md v3.7). 첫 v3 행이 생긴 뒤에는 앞으로만 고친다
- 저장소 안 안전 장치: 백엔드 시험 `backend/tests/detector-hash-v3.test.mjs`가 같은 저장소 Detector의 `rule_set_content_hash(snapshot, 3)`를 Python으로 불러 기준값 (c)·(h)와 이 API가 저장하는 스냅샷 hash를 대조한다. Detector가 v3를 읽지 못하면(또는 Python이 없으면) 실패하고 건너뛰지 않는다 → Detector v3가 같은 브랜치에 들어오기 전에는 이 API 변경의 CI가 실패한다(의도)
- Trainer `protocolPathDrafts`가 없는 옛 결과는 초안 없음 상태로 보인다(정상). 새 후보 작업을 돌리면 초안이 생긴다(목록 화면 [후보 작업 요청], 3절)
- **v5(12/14)**: DB 040 → Detector·Trainer v5 → API v5 + 이 화면(rule-set.md v5.5). API v5 전에 Trainer가 작업 입력 `protocolOptions`를 받아야 한다. 화면과 API는 함께 배포한다(알림 항목 v2 필드·요약 API·초안 모양이 함께 바뀜). v5 안전 장치: 백엔드 시험 `backend/tests/rule-set-v5.test.mjs`가 같은 저장소 Detector의 `rule_set_content_hash(snapshot, 5)`로 기준값 v5-a·v5-b와 저장 스냅샷 hash를 대조(v3·v4와 같은 방식)
- 미검증: 실제 Detector `evidence.protocolReview` 산출물(합성 값으로만 시험), 큰 결과 JSON 읽기 비용(규칙 추천과 같은 한계), `hard:transaction-failed` 코드별 위험도 등록은 룰 설정 › 응답 코드 하위 페이지([response-codes-ui.md](response-codes-ui.md))
