Created: 2026-10-21T00:00:00+09:00
Updated: 2026-11-30T18:00:00+09:00
Author: Claude Code (Trainer 세션 builder)
Status: draft

# 모델 버전 비교 평가 계약 v1 (초안, Issue #94 — #74 개정)

- 변경 요약(#94): 비교 평가·교체 추천을 **모델 버전 단위로 축소**(룰 세트는 비교 대상 아님 — 버전이 없음, 11/02 Q1). 비교 작업은 접수 시점 **룰 세트 리비전을 고정**해 모든 항목에 같은 룰을 적용(룰 차이가 결과에 섞이지 않음). `categoryResults`·`detectionPolicy`는 `hard/soft/ml`로, `detection-config-version.md` 참조는 [model-version.md](model-version.md)로. 10/21 **자동 비교 평가(§4.8)** 절 신설. PRD R1~R17은 모델 단위에 그대로 적용(아래 표). #74 본문의 "구성"·"구성 버전"은 모두 "모델 버전"으로 읽음(이 개정에서 치환 완료, 코드 현행 설명의 "구성"만 남김)
- 2차 개정(사용자 11/02 9.4 "교체 추천은 같은 종류 모델끼리"): 비교 자체(≤8)는 모델 종류 무관하게 허용하되 **교체 추천은 `modelKey`별로 산출**(`replacementRecommendations[]`), 기준선 = 같은 `modelKey`의 활성 버전(활성 집합 [model-version.md](model-version.md) — 모델 1개 = 버전 계열·활성 집합 0..N, 사용자 11/02 확정 Q-M1). stale 기준은 활성 집합 리비전. `detectionPolicy`는 운영 설정 전역 값이 되어 비교 작업이 접수 시점 정책 리비전을 룰 세트와 함께 고정
- 3차 개정(사용자 11/28 결정 — 이상 ML 두 틀): 비교·교체 추천 단위를 `modelKey`에서 **틀(`frame`)**로. 같은 틀 안 다른 알고리즘 비교 허용, `comparison_model_key_mixed` → `comparison_frame_mixed`, 추천은 틀마다 0..1건, stale 기준 = 그 틀의 활성 변경. 정본은 "두 틀 단위 비교" 절이며 **[확정 11/28 — 구현 전]**(코드는 아직 v1 구현 범위 절의 `modelKey` 규칙). 표기 [확정 11/28 — 구현 전] = 계약은 확정, `trainer/comparison.py`·API 접수 검사는 후속 구현 변경에서 적용
- 계약 버전: `config-comparison-v1`(비교 작업), `evaluation-set-v1`(평가 세트). 근거 코드 origin/dev `7f24e03`(#74 인용 행 번호는 `872f540` 기준, 코드 변경 없음)
- 상위 결정: WebUI 화면 흐름 4절(하나의 불변 평가 세트 위 다중 모델 버전 비교, 현재 운영 버전 항상 포함, 종합 + 모델별·방법별 + 4종 가족·applicability), 플러그형 설계 방향 3절(모델별 개별 결과 + 구성 종합, 하나로 합산 금지), Q-C=A(세트가 지정한 스냅샷 train 분할 기준 생성·고정)
- 상태: 초안 — 사용자 결정 반영 완료(10/21 일괄, 설계 방향 4.7절), 구현은 #74 후속 구현 Issue 분할안(총괄 기록) 참조. 표기: **[확정]** 사용자 확정·코드 사실 / **충돌** 현행 코드·계약과 어긋나 구현 Issue에서 바꿀 항목(결정은 끝남). **결정 번호 표기**(#106 정정): 이 문서의 `D4-1`·`D13` 같은 D번호는 **10/21 Detector 종합 판정 조합 규칙 결정 번호**(detection-decision.md(#92) 7.3이 '10/21 결정 D4-1'로 인용하는 체계)이며 "(10/21 결정 Dn)"으로 적는다 — #92 17.2의 Detector 결정 D1~D13과 **다른 번호 체계**
- 범위: 평가 세트 엔티티(생성·고정·조회), 비교 작업(요청·검증·상태·결과), 적용 gate와의 관계, 기존 [합성 평가 계약](synthetic-evaluation.md) 변경 제안
- 제외: 종합 판정 조합 규칙(Detector 계약 — 비교 결과의 `composite`는 Detector 순수 함수 호출 결과를 집계만 함), 자동 교체·자동 승인, WebUI 화면, 새 합성 생성기 설계(기존 ESB P02~P04·ADBench 프로필만 재사용)
- 기존 규약 유지: 4종 평가 가족 봉투([JSON Schema](trainer-evaluation-envelope.schema.json))·measurement 규약·"미측정은 null+사유". `synthetic-evaluation.md`의 "합성만으로 운영 적용 검증 대체 금지"는 **[확정 10/21]** "평가 세트 비교 + 사람 수락"으로 대체 — 변경 제안 표 참조

## 두 틀 단위 비교 [확정 11/28 — 구현 전]

- 근거: 사용자 11/28 결정(이상 ML 두 틀 — 틀 고정, 틀 안에서 알고리즘만 교체). 틀(`frame`, `row`|`trend`)은 [method-catalog.md](method-catalog.md) "틀·결과 코드·틀별 추천" 절, 활성 집합 틀당 1개는 [model-version.md](model-version.md) "두 틀 — 활성 집합 규칙" 절. 이 절은 아래 v1 구현 범위 절과 초안 절의 **`modelKey` 단위 비교·추천 규칙을 대체**한다. 구현 전까지 `trainer/comparison.py`·API 접수 검사는 v1 구현 범위 절(작업당 `modelKey` 1종) 그대로 동작한다
- 버전의 틀: 버전 행 `ml_config_models.training_settings.frame`(없으면 `row`) — model-version.md와 같은 읽기
- 비교 단위 = **틀**. 작업당 틀 1종. **같은 틀 안 다른 알고리즘 비교를 허용**한다(예 행 단위 IF 버전 vs LOF 버전)
- 접수 검증: 후보 전부 같은 틀이 아니면 400 **`comparison_frame_mixed`**(`comparison_model_key_mixed`를 대신함). 실행(Trainer)도 `baselines` 2개 이상이거나 실행 중 다른 틀을 발견하면 작업 실패 `comparison_frame_mixed`
- 기준선: 그 틀의 활성 버전(0..1 — 활성 집합이 틀당 1개). 기준선 버전의 `modelKey`는 후보와 다를 수 있다. 작업의 틀은 `input_spec.frame`에 남긴다. `baselines[].modelKey`·`items[].modelKey`는 그대로(그 버전의 `modelKey`)
- 교체 추천: **틀마다 0..1건**(작업당 틀 1종이라 `replacementRecommendations[]` 원소 0..1개). 원소에 `frame`을 더하고, 원소 `modelKey`는 v1의 키 선택 그대로(기준선 버전의 `modelKey`, 기준선이 없으면 첫 항목). 후보 자격 ⓪ "같은 `modelKey`"는 "같은 틀"로 바뀐다. `active_missing` = 그 틀에 활성 버전 없음. 1차 지표·순서·추천 없음 사유는 그대로
- stale: **그 틀의 활성 변경**(그 틀의 현재 활성 버전 ≠ 추천의 `baselineConfigVersionId`, 빼기로 비게 된 경우 포함) 또는 평가 세트/데이터 변경. 다른 틀의 활성화·빼기만으로는 stale이 아니다
- 자동 비교 평가 상대 = 같은 틀의 활성 버전
- 행 틀 항목의 종합(`composite`)은 지금처럼 항목 모델 1개 + 고정 룰 세트(PROCESS 판정 방법은 행 틀 모델뿐)
- 시계열 틀 [확정 11/28 — 구현됨 11/30: API `comparisonEvaluation.ts` 접수 거절, 워커 `trainer/comparison.py` 같은 코드로 작업 종료(실행 가능한 시계열 방법만), 버전 응답 `latestComparison.status = "skipped"`]: 시계열(`frame=trend`) 버전은 **비교 접수에서 거절**한다 — 후보나 자동 포함 기준선에 시계열 버전이 있으면 400 `comparison_frame_unsupported:trend`(같은 절 `comparison_frame_mixed`와 같은 접수 검증 400). 학습 뒤 자동 비교도 **생략**한다(자동 비교 절 — 접수했다가 모든 항목이 `method_not_executable`로 실패해 `comparison_all_items_failed`로 끝나지 않게 함). 시계열 비교의 평가 단위·지표가 정해지는 후속 계약에서 이 거절을 푼다
- 저장된 값의 틀 [확정 11/28 — 구현 전]: 틀 키가 없는 과거 비교 결과(`run_config_comparisons`의 `input_spec`·`summary`, 추천 원소)는 **`frame` 없음 = `row`**로 읽는다(활성 집합 스냅샷 규칙과 같음 — 11/28 전 비교는 모두 행 단위 IF)

## v1 구현 범위(11/13) — 이 절이 아래 초안보다 우선

- 상태: Trainer 구현(`trainer/comparison.py`, 공유 평가 핵심 `trainer/runner.py` `_version_context`·`_measure_version`), API·화면은 WebUI 세션. 저장은 migration 011 그대로(새 migration 없음). 아래 초안 절은 v1 이후 목표로 남김
- 구현: 합성 없는 세트만, **작업당 modelKey 1종**(기준선 0..1개), 모델 버전 schemaVersion **1·2·3**(운영 버전은 v1·v2 — 화면 학습이 v1을 만듦), `replacementRecommendations[]`(11/15, 원소 0..1개 — 아래 "교체 추천 v1 대응(11/15)" 절)와 조회 시 파생 `recommendationState`(API). 11/15 이전 결과는 `replacementRecommendations: null`·`replacementRecommendationsReason: "not_implemented_v1"` 그대로(다시 계산하지 않음)
- 미구현: 합성 세트(`synthetic` 요청·산출물 `evaluation-sets/...json`), 한 작업의 여러 modelKey·`baselines[]` 2개 이상, `methodResults[]`·`categoryResults.hard/soft`·`evaluationEnvelope`, `comparison-methods-v1` 지표 버전, 조회 시 파생 필드 `ruleSetCurrent`, §4.8 자동 비교 평가

### 평가 세트 생성(`kind=evaluation_set`)

- API `POST /api/evaluation-sets {sourceId, snapshotId, purpose: "validation"|"test", displayName, synthetic: null}` — `synthetic`이 null이 아니면 400 `synthetic_set_unsupported`. 한 트랜잭션: `run_jobs(kind='evaluation_set', contract_version='v03', queue='training', producer_kind='user', requester_role='admin', input_snapshot_id=snapshotId)` + `data_evaluation_sets(status='queued', job_id)` + 큐 메시지 `{schemaVersion:1, jobId, enqueuedAt}`
- `input_spec = {kind:"evaluation_set", evaluationSetId, sourceId, snapshotId, purpose}`(import_csv의 `preparedDatasetId`처럼 대상 행 id + 대조 값). Trainer는 `(evaluationSetId, job_id)`로 세트 행을 찾고 나머지 셋이 행과 다르면 실패
- 작업 실패 코드: `evaluation_set_not_queued` / `evaluation_set_contract_mismatch` / `synthetic_set_unsupported` / `prepared_not_comparable` / `evaluation_set_snapshot_unavailable`(스냅샷이 ready·`process-v1`·같은 source 아님) / `evaluation_set_empty`(그 분할 행 0). 작업 실패 시 011 트리거가 세트를 같은 `error_code`로 `failed`
- 성공: 세트 `ready`·`generation`·`content_hash`·`ready_at` 갱신과 작업 성공을 한 트랜잭션(lease 확인). `artifact_relative_path` NULL(산출물 없음)
- `generation = {version:"evaluation-set-v1", rowCount, originalRowCount(=rowCount), syntheticRowCount:0, truthCount(anomaly 라벨 수), normalLabelCount, unlabeledCount, memberHash, contentHashBasis, labelSource:"manual_snapshot_evidence"}`. 라벨 = 스냅샷 멤버 `label_evidence.label`(evaluate와 같은 읽기, `normal`/`anomaly` 외는 라벨 없음)
- `contentHash` = SHA-256(정규 JSON — 키 정렬·구분자 `,` `:`·UTF-8 — `{basis:"observation_execution_revision_content_label_v1", snapshotId, purpose, rows}`), `rows` = observationId 오름차순 `[observationId, executionId, revisionNo, 관측 content_hash, label|null]`. `memberHash` = 같은 순서 observationId 목록만의 SHA-256
- 작업 `resultSummary = {evaluationSetId, evaluationSetContractVersion, sourceId, snapshotId, purpose, status:"ready", contentHash, synthetic:null, generation}`

### 비교 접수(`kind=compare`, API)

- `POST /api/jobs {kind:"compare", sourceId, evaluationSetId, configVersionIds:[...]}` 검증(400): UUID·중복, 세트 `ready`·같은 source, 버전 존재·같은 source·schemaVersion 1/2/3·`ml_config_models` **정확히 1행**(아니면 `comparison_config_not_comparable`), modelKey = `ml_config_models.model_key`, 후보 전부 같은 modelKey(아니면 `comparison_model_key_mixed`; [확정 11/28 — 구현 전] 같은 틀, 아니면 `comparison_frame_mixed` — "두 틀 단위 비교" 절), 활성 포함 ≤8(`comparison_too_many_configs`), 빈 목록(`comparison_configs_required`)
- 활성 자동 포함: `ops_operational_state.active_models`에서 그 modelKey 항목. `input_spec = {kind:"compare", sourceId, evaluationSetId, configVersionIds(활성 포함·중복 없음·정렬), baselines:[{modelKey, configVersionId}](0..1, 활성 없으면 []), activeModelSetRevision, ruleSetRevision, ruleSetContentHash, detectionPolicyRevision, detectionPolicy}`. 리비전·정책은 같은 뷰 한 번 읽기 값 그대로(정책 리비전 0이면 `detectionPolicy: null` — Trainer가 내장 기본 정책으로 읽음)

### 실행(Trainer)

- 작업 실패(재시도 없음): `invalid_job_input`, `comparison_configs_required`, `comparison_too_many_configs`, `comparison_model_key_mixed`(baselines 2개 이상 또는 실행 중 다른 modelKey 발견; [확정 11/28 — 구현 전] `comparison_frame_mixed`, 다른 틀 발견), `detection_policy_unavailable`·`invalid_detection_policy`·`unsupported_detection_policy`(고정 정책 판독, `operational_state._check_policy`), `evaluation_set_not_ready`, `evaluation_set_source_mismatch`, `synthetic_set_unsupported`, `rule_set_revision_mismatch`, `evaluation_set_changed`(세트 행 재계산 hash 불일치), 기준선 버전 자체가 `config_not_found`·`config_source_mismatch`(기준선 열을 채울 수 없음), `comparison_all_items_failed`
- 순서: 활성 먼저, 후보는 UUID 문자열 정렬. 항목마다 evaluate와 같은 핵심(`_version_context`·`_measure_version`)으로 세트 행 전체를 평가. **v1·v2는 구성에 저장된 정책·룰 그대로**(evaluate v1·v2와 같음), **v3는 접수 고정 `detectionPolicy.deadlineMs`로 ML만**(시도 시작 판독 아님, 예열 포함). 재학습·운영 변경 없음
- 룰 세트: 고정 리비전은 항목 ML 평가·`applicability`에는 **적용하지 않고**(v3는 ML만, v1·v2는 구성 룰) 항목 **`composite`에만 적용**(Detector v04 판정 경로, 항목 모델 1개, 아래 "종합(`composite`) v1"). 작업 시작 때 Detector 판독(`operational_state.read_rule_set_snapshot` — 리비전 행 없음·저장 hash/hash 버전 불일치·그 행 hash 버전 규칙(v3 포함)으로 다시 계산한 hash 불일치·버전별 구조 검사)으로 확인하고 실패하면 작업 실패 `rule_set_revision_mismatch`. 항목 ML 결과는 룰과 무관하므로 `rule_set_stale` 판정은 두지 않음
- 항목 실패(그 항목만 `failed`, 나머지 계속; 검사 순서 = 표 순서)

| 코드 | 조건 |
|---|---|
| `config_not_found` | 버전 행 없음(항목 표는 FK라 `summary.items`에만 남김) |
| `config_source_mismatch` | 다른 source |
| `comparison_config_not_comparable` | `ml_config_models` ≠ 1행 또는 판독 불가 schemaVersion |
| `prepared_not_comparable` | prepared 계보(구성 키 또는 학습 스냅샷 `prepared-features-v1`) |
| `method_not_executable:ml:<modelKey>` | 카탈로그에 없거나 `executable.process=false` |
| `evaluation_failed:training_snapshot_unavailable` | 학습 스냅샷을 찾지 못해 겹침 검사 불가 |
| `training_evaluation_overlap` | 학습 스냅샷 train과 세트 행이 observation 또는 execution 단위로 겹침(`synthetic_execution.py:183-193`과 같은 규칙, SQL 1문장) |
| `evaluation_failed:<code>` | 평가 중 `ValueError` 코드(예 `model_unavailable`) |

- 저장(한 트랜잭션, lease 상실 시 공개 없음): `run_config_comparisons`(전부 실패여도 `status='failed'`로 기록, `baseline_config_version_id` = 기준선 또는 NULL, `active_revision`, `summary`) → 성공 항목마다 `run_evaluations`(`comparison_id`·`evaluation_set_id`, 스냅샷·purpose = 세트, `evaluation_spec_version='selected-paths-v3'`, `evaluation_spec` = evaluate 형식 + `evaluationSetId`·`evaluationSetContentHash`) → `run_config_comparison_items` → 작업 성공(`result_summary` = 같은 summary), 전부 실패면 작업 `failed` + `result_summary` = 같은 summary
- 평가 행 의미는 evaluate 행과 같음(`applicability='valid'` = 평가한 전 행 complete, 평가 제외 행은 아래 "평가 제외 행" 절). `purpose=validation` 세트의 행은 기존 적용 gate 조건을 그대로 만족할 수 있음

### `resultSummary` v1

```json
{"serviceContractVersion": "trainer-service-v1", "comparisonContractVersion": "config-comparison-v1", "comparisonId": "<UUID>",
 "evaluationSet": {"id": "<UUID>", "contentHash": "…", "purpose": "validation", "rowCount": 300, "originalRowCount": 300, "syntheticRowCount": 0, "synthetic": false},
 "baselines": [{"modelKey": "iforest", "configVersionId": "<UUID>"}], "activeModelSetRevision": 4,
 "ruleSet": {"revision": 1, "contentHash": "…", "fixedAt": "accepted"},
 "detectionPolicy": {"revision": 1, "policy": {"version": 2, "policyKey": "category-k-of-n-or-v1", "k": {"hard": 1, "soft": 1, "ml": 1}, "deadlineMs": 2500}, "fixedAt": "accepted"},
 "manualApprovalRequired": true, "replacementRecommendations": ["<아래 교체 추천 v1 대응 절의 원소>"], "replacementRecommendationsReason": null,
 "itemCount": 2, "succeededCount": 1, "failedCount": 1,
 "items": [
  {"configVersionId": "<UUID>", "modelKey": "iforest", "role": "active", "status": "succeeded", "errorCode": null, "evaluationId": "<UUID>",
   "metricVersion": "selected-paths-v3", "evaluationPolicy": {"source": "configuration", "detectionPolicy": {"mode": "ml_only", "deadlineMs": 30000, "combination": "selected_path", "legacy": false}, "ruleCount": 0},
   "applicability": "valid", "reasonCodes": ["labels_unavailable"],
   "counts": {"populationCount": 299, "scoredCount": 299, "unavailableCount": 0, "unlabeledCount": 227,
              "excludedCount": 1, "excludedReasons": {"model_inputs_undefined": 1}},
   "categoryResults": {"ml": {"measurementStatus": "measured", "methodCount": 1, "confusion": {"tp": 12, "fp": 5, "tn": 55, "fn": 0}, "unavailableCount": 0,
     "completeOnly": {"recall": {"value": 1.0, "numerator": 12, "denominator": 12, "reason": null},
                      "precision": {"value": 0.706, "numerator": 12, "denominator": 17, "reason": null},
                      "falsePositiveRate": {"value": 0.083, "numerator": 5, "denominator": 60, "reason": null}},
     "decidable": {"basis": "decidable", "recall": {"value": 1.0, "numerator": 12, "denominator": 12, "reason": null},
                   "precision": {"value": 0.706, "numerator": 12, "denominator": 17, "reason": null},
                   "falsePositiveRate": {"value": 0.083, "numerator": 5, "denominator": 60, "reason": null},
                   "unavailableCount": 0, "biasNote": "single_method_equals_complete_only"},
     "predictedAnomalyCount": 34,
     "predictedAnomalyRate": {"value": 0.114, "unit": "ratio", "numerator": 34, "denominator": 299, "coverage": 1.0, "reason": null},
     "scoreQuantiles": {"p50": 0.518, "p95": 0.565, "p99": 0.565, "count": 299, "reason": null}}},
   "composite": {"metricVersion": "comparison-composite-v1", "ruleSetRevision": 1, "detectionPolicyRevision": 1, "populationCount": 299,
     "labelCounts": {"anomalyLabelCount": 12, "normalLabelCount": 60, "unlabeledCount": 227}, "relationInputs": "not_used",
     "completeOnly": {"basis": "complete_only", "confusion": {"tp": 12, "fp": 6, "tn": 50, "fn": 0},
       "recall": {"value": 1.0, "unit": "ratio", "numerator": 12, "denominator": 12, "coverage": 1.0, "reason": null},
       "precision": {"value": 0.667, "unit": "ratio", "numerator": 12, "denominator": 18, "coverage": null, "reason": null},
       "falsePositiveRate": {"value": 0.107, "unit": "ratio", "numerator": 6, "denominator": 56, "coverage": 0.933, "reason": null},
       "coverage": 0.95, "unavailableCount": 15, "hitCount": 39},
     "decidable": {"basis": "decidable", "confusion": {"tp": 12, "fp": 7, "tn": 50, "fn": 0},
       "recall": {"value": 1.0, "unit": "ratio", "numerator": 12, "denominator": 12, "coverage": 1.0, "reason": null},
       "precision": {"value": 0.632, "unit": "ratio", "numerator": 12, "denominator": 19, "coverage": null, "reason": null},
       "falsePositiveRate": {"value": 0.123, "unit": "ratio", "numerator": 7, "denominator": 57, "coverage": 0.95, "reason": null},
       "coverage": 0.97, "unavailableCount": 9, "hitCount": 45, "biasNote": "partial_true_included_none_excluded"}},
   "executionCost": {"status": "measured", "reason": null, "metricVersion": "execution-cost-v1",
     "metrics": {"itemP50Ms": {"value": 15.0, "unit": "ms", "numerator": null, "denominator": null, "coverage": null, "reason": null},
                 "itemP95Ms": {"value": 16.0, "unit": "ms", "numerator": null, "denominator": null, "coverage": null, "reason": null}, "…": "…"},
     "details": {"batchSize": 299, "itemSampleCount": 299, "scope": "offline_snapshot", "…": "…"}}},
  {"configVersionId": "<UUID>", "modelKey": "iforest", "role": "candidate", "status": "failed", "errorCode": "training_evaluation_overlap", "evaluationId": null}],
 "pairwiseAgreement": []}
```

- 성공 항목이 2개 이상일 때 `pairwiseAgreement` 원소 예:

```json
{"a": "<기준선 UUID>", "b": "<후보 UUID>", "comparableCount": 299, "both": 34, "aOnly": 0, "bOnly": 0, "neither": 265,
 "agreementRate": {"value": 1.0, "unit": "ratio", "numerator": 299, "denominator": 299, "coverage": 0.997, "reason": null},
 "interpretation": "checker_agreement_not_accuracy"}
```

- `evaluationPolicy`: 그 항목 평가에 실제 쓴 정책(`source: "accepted"` = v3, 접수 고정 운영 정책 / `"configuration"` = v1·v2 구성 정책). 최상위 `detectionPolicy`는 접수 고정 기록이며 v1·v2 항목에는 적용되지 않음
- 항목 `applicability`·`counts`·`reasonCodes`는 evaluate와 같은 종합 경로 기준이라 v1·v2 `parallel` 구성은 룰 경로(구성 룰·상태 HR)를 포함하고 v3는 ML만이다. 버전끼리는 `categoryResults.ml`로 같은 기준을 비교하고 화면은 `evaluationPolicy`를 함께 보여 준다
- `categoryResults.ml` = ML 경로 결과 기준(평가 행 `metrics.model`과 같은 집계 — 라벨 행 중 행 결과 `ml.anomalous`가 있는 행만 혼동행렬에 셈; `unavailableCount` = 모집단 − ML succeeded 행). null 규칙: 세트에 normal 라벨이 없으면 `fp`·`tn`·`precision`·`falsePositiveRate`는 0이 아니라 null + `verified_normal_labels_unavailable`, anomaly 라벨이 없으면 `tp`·`fn`·`recall`·`precision` null + `verified_anomaly_labels_unavailable`. 분모 0은 `value: null` + `no_predicted_anomalies`·`no_scored_anomaly_rows`·`no_scored_normal_rows`. ML 경로 미선택(구성 `rule_only`) `measurementStatus: "skipped"`, ML 성공 행 0 `"unavailable"`(`ml_results_unavailable`)
- 평가 행 `metrics`는 evaluate와 같은 `selected-paths-v3` 형식 그대로(위 null 규칙은 summary에만 적용, 기존 결과 재해석 없음). 11/14부터 `excludedCount`·`excludedReasons` 두 키가 추가됨(아래 절)

### 평가 제외 행·무라벨 지표·버전 간 판정 일치(11/14) [확정 — 사용자·WebUI 합의]

배경: 서버 비교 시험(validation 세트 7,101행)에서 PROCESS 3행(상태 F)이 `TOTAL_COUNT 0` → `error_ratio` 0 나누기 → 모델 입력 결측 → ML `not_ready model_features_unavailable` → 두 항목 모두 `unmeasured`(`selected_paths_unavailable`)였다. 학습 선택(`train-success-only-v1`)은 S 행만 써서 이 경우를 보지 못한다. 런타임 실패가 아니라 그 행에서 모델 입력이 정의되지 않는 것이므로 미판정과 분리해 센다.

**평가 제외 행** (`trainer/runner.py` `_inputs_undefined_check`·`_measure_version`, 비교 항목과 단독 evaluate 모두)

- 대상: 항목 구성에 모델이 1개 있고 ML 경로가 선택된 경우(`rule_only`·모델 없음 구성은 제외 없음). 모델 입력 변수를 **그 행 자신의 값만으로** 계산할 수 없는 행을 **평가 전에** 뺀다 — 0으로 나누기, 열 없음·숫자 해석 불가, 시각 해석 불가
- 판정 방법: 행 수준 식에 `feature_runtime.calculate_features`(Detector와 같은 계산)를 적용해 결측이 하나라도 나오면 제외. 행 수준 식 = fit 없는 정의는 식 그대로, `group_centered`는 안쪽 `value` 식. fit 정의(`group_median`·`group_centered`)는 그룹 열 `P.adapter_type`이 비어 있으면 제외(`feature_fit._group`). `group_median`은 변환 때 행 값을 쓰지 않으므로 안쪽 식은 보지 않는다. fit 상태(학습 그룹 목록)·산출물은 보지 않는다
- **학습에 없던 fit 그룹은 제외가 아니다**: `adapter_type` 값은 있으나 학습 fit에 없는 그룹(처음 보는 그룹)은 데이터 결손이 아니라 모델 적용 범위 밖이다. 그 행은 모집단에 남아 종전처럼 미판정(ML `not_ready` `model_features_unavailable` → `unavailableCount`, `selected_paths_unavailable`)이 되고 항목은 `unmeasured`다 — 새 그룹이 많은 validation 세트가 적용 gate를 `valid`로 통과하지 못하게 하려는 것(Trainer 총괄 결정 11/14)
- 행 전체 제외: 제외 행은 `compute`를 부르지 않으며(합성 평가 기준 판정용 계산만 예외, 집계 미포함) 모집단·완료·미판정·라벨 없음·혼동행렬·점수·`ruleMlComparison`·행 처리 시간 표본·`batchSize`(=`throughput`의 행 수) 어디에도 세지 않는다. 단 `totalMs`(따라서 `throughput`·`batchP50Ms`)는 작업 시작부터 잰 시간이라 전 행의 제외 판정 계산 시간을 포함한다. `parallel` 구성에서도 룰 경로까지 함께 빠진다
- 제외가 아닌 것(종전처럼 `unavailableCount`·`applicability: "unmeasured"`): 기한 초과(`deadline_exceeded`)·`worker_busy`·계산 예외(`component_failed`)·산출물 경로/hash·임계값 문제·변수 이름 목록 불일치·학습에 없던 fit 그룹. 행 수준 계산 자체가 예외(decimal `Overflow` 등 모든 예외)를 내면 그 행을 제외하지 않고 실행 경로에 맡긴다 — compute에서 `component_failed` 미판정
- 사유 코드(v1은 하나): `model_inputs_undefined`
- 항목·평가 결과 키: `counts.excludedCount`(정수), `counts.excludedReasons`(`{"model_inputs_undefined": n}`, 0이면 `{}`). 단독 evaluate 작업 `resultSummary`에는 `populationCount` 옆 최상위 키로 같은 두 키가 들어간다
- 불변식: `populationCount + excludedCount` = 입력 행 수(비교 = 평가 세트 `rowCount`, evaluate = 스냅샷 그 분할 행 수). `populationCount` = 실제로 평가한 행 수, `scoredCount + unavailableCount = populationCount`
- 저장: `run_evaluations.population_count`·`scored_count`·`unavailable_count`는 제외 뒤 값, `metrics` JSON에 `excludedCount`·`excludedReasons`. migration 없음, DB CHECK(`scored + unavailable ≤ population`) 그대로 성립
- `applicability` 규칙 불변: 평가한 전 행이 complete면 `valid`. 단 **평가한 행이 0이면(전 행 제외) `valid`가 아니라 `unmeasured`** + 사유 `all_rows_excluded`(그때 `populationCount`·`scoredCount`·`unavailableCount` 모두 0, `insufficient_labeled_population`도 붙음). 적용 gate SQL(`applicability='valid' AND purpose='validation' AND scored_count>0 AND unavailable_count=0`)은 바꾸지 않음 — 제외 행이 있어도 평가한 행이 전부 complete면 gate를 통과할 수 있고, 제외 수는 `metrics.excludedCount`로 남는다
- 항목 간: 항목(버전)마다 변수 정의가 달라 제외 행이 다를 수 있다. 버전끼리 행 단위로 맞대는 값은 아래 `pairwiseAgreement`처럼 교집합만 쓴다

**기존 화면 값 "제외 행: 완료 기준 n행"과의 관계** (WebUI 요청으로 명시)

- 기존 값은 `categoryResults.ml.unavailableCount` = `populationCount` − ML succeeded 행 수(평가 상세 ML 칸)이고, 새 `counts.excludedCount`와 **다른 양이다. 합치지 않는다**
- 이 변경 뒤 `ml.unavailableCount`는 평가한 행 중 ML이 성공하지 못한 행(런타임 실패)만, `excludedCount`는 입력 미정의로 평가 전에 뺀 행만 센다. ML 판정이 없는 행 전체 = `excludedCount + ml.unavailableCount`
- 서버 사례(7,101행)에 적용하면 `excludedCount` 3, `ml.unavailableCount` 0, `populationCount` 7,098
- 화면: 두 값을 서로 다른 두 줄로 보인다. 기존 라벨 "제외 행"은 런타임 실패 뜻에 맞게 **"판정 실패 행"**으로 바꾼다 [확정 — 사용자 승인 2026-11-14]

**`categoryResults.ml` 무라벨 지표** (`trainer/comparison.py` `unlabeled_measures`)

- 기준 행 = 평가한 행 중 ML `status=succeeded`이고 `anomalous`가 bool인 행
- `predictedAnomalyCount`: 그 행 중 `anomalous=true` 수(정수)
- `predictedAnomalyRate`: measurement `{value, unit:"ratio", numerator=predictedAnomalyCount, denominator=기준 행 수, coverage=기준 행 수/populationCount, reason}`; 분모 0이면 `value: null` + `no_scored_rows`
- `scoreQuantiles`: `{p50, p95, p99, count, reason}` — 기준 행의 ML 점수에 `telemetry.percentile`(오름차순 정렬 뒤 위치 (n−1)·q의 선형 보간, numpy 기본 `linear`과 같은 정의). `count` 0이면 세 값 null + `no_scored_rows`
- 분기별 null 규칙: `measurementStatus: "skipped"`(ML 경로 미선택) → `predictedAnomalyCount: null`, `predictedAnomalyRate.value: null` + `ml_path_not_selected`, `scoreQuantiles` 세 값 null·`count: 0` + `ml_path_not_selected`. `"unavailable"`(ML 성공 0행, 전 행 제외 포함) → 같은 모양에 사유 `ml_results_unavailable`
- 라벨과 무관한 값이다 — 이상 판정 비율은 정확도·오탐률이 아니다

**항목 `executionCost`**

- 성공 항목에만: `_measure_version`의 `cost_family` 결과(`execution-cost-v1`, [trainer-service.md](trainer-service.md) `execution_cost` 정의) 그대로. 실패 항목에는 키가 없다. 행 수·행 처리 시간 표본은 평가한 행 기준(`batchSize`·`itemSampleCount` = `populationCount`, 제외 행·예열 행 미포함). `totalMs`는 제외 판정 계산 시간을 포함하므로 `throughput` = 평가한 행 수 / (제외 판정 포함 totalMs)
- `run_evaluations.metrics`에는 넣지 않는다(evaluate 평가 행과 형식을 맞춤; evaluate의 실행 비용은 종전처럼 작업 결과 `executionCost`·`evaluationEnvelope.execution_cost`에만)

**최상위 `pairwiseAgreement`** (`trainer/comparison.py` `pairwise_agreement`)

- 목록. 성공 항목이 2개 미만이면 `[]`(전 항목 실패 묶음 포함)
- 쌍 순서: 항목 순서(기준선 먼저, 나머지 UUID 문자열 순)에서 앞 항목이 `a`, 뒤 항목이 `b`인 모든 쌍(성공 항목 k개 → k(k−1)/2개)
- 비교 가능 행 = 두 항목 모두 ML succeeded + bool 판정인 행(observation id 교집합). 항목마다 제외·미판정 행이 달라도 같은 행끼리만 센다
- 필드: `a`, `b`(configVersionId 문자열), `comparableCount`, `both`(둘 다 이상), `aOnly`, `bOnly`, `neither`(둘 다 정상), `agreementRate` measurement(`numerator = both + neither`, `denominator = comparableCount`, `coverage = comparableCount / 평가 세트 rowCount`, 0이면 `value: null` + `no_comparable_rows`), `interpretation: "checker_agreement_not_accuracy"`
- 행별 판정은 작업 메모리에만 두고 저장하지 않는다(DB 쓰기 없음, ≤ 8항목 × 세트 행 수)

**화면 표시 이름** [확정 — 사용자 승인 2026-11-14, WebUI 경유]

| 키 | 표시 이름 |
|---|---|
| `excludedCount` | 평가 제외 행 |
| `excludedReasons.model_inputs_undefined` | 입력 변수 계산 불가(예: 처리 건수 0) |
| `executionCost.metrics.itemP50Ms` / `itemP95Ms` | 행당 처리 시간 중앙값 / 행당 처리 시간 P95 |
| `predictedAnomalyCount` / `predictedAnomalyRate` | 이상 판정 건수 / 이상 판정 비율 |
| `scoreQuantiles.p50` / `p95` / `p99` | 이상 점수 중앙값 / 95분위 / 99분위 |
| `pairwiseAgreement` | 버전 간 판정 일치 |
| `both` / `aOnly` / `bOnly` / `neither` | 둘 다 이상 / {A 이름}만 이상 / {B 이름}만 이상 / 둘 다 정상 |
| `agreementRate` | 판정 일치율 |
| `interpretation` 안내문 | 정확도가 아니라 두 버전의 판정이 얼마나 같은지입니다 |
| `categoryResults.ml.unavailableCount`(기존 "제외 행") | 판정 실패 행 |

- 기존 "제외 행"(= `ml.unavailableCount`) 라벨은 "판정 실패 행"으로 바꾼다(사용자 승인 2026-11-14, 위 표에 포함). "평가 제외 행"과 두 줄로 구분한다

### 종합(`composite`) v1 (11/15) [확정 — WebUI·Detector 합의]

항목 `composite`는 "그 모델 버전을 지금 룰 세트와 함께 운영했다면 종합 판정이 어땠는가"의 참고 값이다(`composite_reference_only`, 추천 근거 아님). 구현: `trainer/comparison_composite.py`, `trainer/comparison.py` `item_composite`.

- 대상: 비교 작업의 **성공 항목마다**. 단독 evaluate에는 없다. 실패 항목·이 절 이전 결과에는 키가 없다
- 입력(모든 항목 같은 룰·정책, v1·v2·v3 항목 모두): 항목 ML 평가와 **같은 평가 대상 행**(평가 제외 행을 뺀 뒤 — 제외 행은 종합에서도 세지 않는다) × 접수 고정 룰 세트 리비전 × 접수 고정 정책(`detectionPolicy`) × **그 항목 모델 1개**(활성 집합의 다른 모델은 넣지 않는다). 항목 `applicability`·`counts`·`evaluationPolicy`·`executionCost`는 지금처럼 항목 평가 경로 기준이다
- 계산: 행마다 Detector v04 판정 경로를 그대로 부른다 — `operational_state.pin_fixed_state`(고정 값으로 운영 뷰 판독과 같은 검사), `attempt_v04.load_models`, 관계 입력이 필요한 판정만 `relation_inputs.read_relation_inputs` → `relation_plan.plan_relations`, `attempt_v04.judge_row`(방법 실행·기한 처리·`decision.decide`; DB 쓰기·중간 판정 기록 없음), 행마다 운영 v04 `build_evidence`와 같은 최종 판정 확인 `evidence_v4.check_final(decide의 methodResults, 고정 하드룰 선택, relation_plan의 hard_ids)`([detection-decision.md](detection-decision.md) 4절). 기한 = 고정 정책 `deadlineMs`, 각 행 판정 시작부터. 보류·적용 안 함(`held`·`deferred_to_transaction`·`transaction_pending`)과 슬롯 부족(`capacity`)·시간 초과는 운영과 같은 결과다. Trainer는 행별 종합 `status`·`anomalous`와 라벨로 칸만 센다(판정 로직 재구현 없음). 행별 판정은 작업 메모리에만 둔다
- 관계 입력 `relationInputs`: `"not_used"`(관계 입력이 필요한 판정 0행) / `"read_at_comparison_run"`(관계 규칙·`hard:transaction-failed`·프로토콜 기능이 켜져 있어 1행 이상에서 같은 거래의 행을 읽음). readAt = 그 행을 읽을 때의 DB `clock_timestamp()`(비교 실행 시점, 시도 시작 판독과 같은 규칙). 거래 행 도착 확정 = 그 거래의 모든 실행(최신 리비전) `persisted_at ≤ readAt − 30s`. 거래·메시지 행은 세트 content hash 밖이라 같은 세트를 다시 비교해도 같은 값을 보장하지 않는다
- 두 기준(결과 절 Q7 C 확정과 같음, 항상 병기): `completeOnly` = 종합 `status = complete`(모든 방법 succeeded) 행, `decidable` = 종합 `anomalous`가 null이 아닌 행(partial이어도 T면 포함, None만 뺌). 두 기준의 키는 같다: `basis`, `confusion{tp,fp,tn,fn}`, `recall`·`precision`·`falsePositiveRate`(measurement `{value, unit:"ratio", numerator, denominator, coverage, reason}`), `coverage`, `unavailableCount`, `hitCount`(라벨 무관 종합 T 행 수). `decidable`에만 `biasNote: "partial_true_included_none_excluded"`
- 비율: `recall` = tp/(tp+fn), `coverage` = (tp+fn)/`anomalyLabelCount` / `precision` = tp/(tp+fp), `coverage` null / `falsePositiveRate` = fp/(fp+tn), `coverage` = (fp+tn)/`normalLabelCount`. null 규칙은 `categoryResults.ml`과 같다: normal 라벨 0 → `fp`·`tn`·`precision`·`falsePositiveRate` null + `verified_normal_labels_unavailable`, anomaly 라벨 0 → `tp`·`fn`·`recall` null + `verified_anomaly_labels_unavailable`(`precision`은 normal 사유가 먼저). 분모 0 → `value: null` + `no_scored_anomaly_rows`·`no_predicted_anomalies`·`no_scored_normal_rows`
- 불변식: `composite.populationCount` = 항목 `counts.populationCount`(따라서 + `counts.excludedCount` = 세트 `rowCount`) / `labelCounts` 세 값의 합 = `populationCount` / 각 기준 `coverage` = (`populationCount` − `unavailableCount`) / `populationCount` / complete ⊆ decidable(`decidable.unavailableCount ≤ completeOnly.unavailableCount`, `decidable.hitCount ≥ completeOnly.hitCount`). `composite.completeOnly.unavailableCount`는 항목 `counts.unavailableCount`(항목 평가 경로)와 다른 양이다
- `composite: null` + 항목 `reasonCodes` 끝에 `composite_unavailable:<code>`(항목은 `succeeded` 그대로, ML 단독 결과·평가 행 불변, `run_evaluations.reason_codes`에는 넣지 않음): `policy_k_exceeds_single_model`(고정 정책 `k.ml` > 1 — 결과 절 정책 k > n 규칙, 먼저 본다) / `all_rows_excluded`(평가 대상 0행) / 종합 준비·행 판정에서 Detector가 낸 코드(예 `load_models`의 `model_unavailable`·`config_source_mismatch`·`unsupported_config_schema`(schemaVersion 1·3만 판독, [model-version.md](model-version.md)), `pin_fixed_state`의 `combination_k_out_of_range:hard`·`detection_policy_unavailable`, 관계 입력의 `relation_focus_unavailable`, 행별 최종 판정 확인 `check_final`의 `final_decision_has_pending_method`·`hard_rule_selection_mismatch` — 한 행이라도 실패하면 운영에서 그 시도 판정이 남지 않으므로 항목 종합 전체를 null로 두고 집계에 섞지 않는다). 코드 형식이 아닌 문구면 `composite_preparation_failed`. ValueError가 아닌 예외(DB 연결·권한 오류 등)는 종합 null로 바꾸지 않는다 — 비교 작업 시도 전체가 실패하고(`job_processing_failed`, 결과 미공개) Trainer 작업 재시도 규칙대로 다시 실행된다
- 행마다 모델 산출물·변수가 맞지 않는 경우(`artifact_invalid`·`feature_unavailable` 등)는 준비 실패가 아니라 그 행의 ML 방법 결과다(운영과 같음 — 그 행은 partial/unavailable). v3 항목은 그 전에 항목 평가 예열에서 항목 실패가 된다
- 룰 세트 스냅샷 판독 실패는 종합 null이 아니라 작업 시작 때 작업 실패 `rule_set_revision_mismatch`(실행 절)
- 저장: `summary.items[].composite`(작업 `result_summary`·`run_config_comparisons.summary`)와 `categoryResults.ml.decidable`만. `run_evaluations.metrics`·migration 변경 없음
- 실행 시간: 항목·행마다 판정을 한 번 더 한다(ML 채점 포함, 룰 과제는 행당 ms 미만) → 비교 작업 전체가 약 1.6~2배(추정). 비교는 사람이 요청하는 비동기 작업이라 실행 시간 증가를 받아들임(사용자 결정). 관계 입력이 필요한 판정은 행마다 SQL 최대 4문장이 더해진다. 항목 `executionCost`는 항목 평가 경로만 잰 값 그대로다(종합 시간 미포함)
- 느린 모델 [Detector 권고]: ML 과제가 행 기한(고정 정책 `deadlineMs`, 기본 3000ms)을 넘겨도 그 스레드는 끝날 때까지 ML 슬롯(프로세스당 2개, `detector/policy.py` `_SLOTS`·`_POOLS`, `method_runner.execute_methods`)을 잡고 있다. 비교는 행을 연속으로 판정하므로 행 판정이 기한을 넘기는 모델에서는 다음 행들의 ML 과제가 슬롯을 얻지 못해 `capacity`로 연쇄되고 미판정이 늘 수 있다. 이것은 운영과 같은 결과로 두며 `completeOnly`·`decidable`의 `unavailableCount`(와 `coverage`)로 드러난다
- 미룸(이번 범위 밖 — 행마다 방법 수 n이 바뀔 때 skipped 행 집계 규칙이 아직 없음): `categoryResults.hard/soft`, `methodResults[]`, `evaluationEnvelope`(룰·모델 교차표 `rule_ml`)

### 교체 추천 v1 대응(11/15) [확정 — 사용자 11/15 결정 8건 추천안]

결과 절 `replacementRecommendations[]` 규칙(`replacement-recommendation-v1`)을 v1 입력에 맞춰 구현한 범위다. 구현: `trainer/replacement_recommendation.py`(순수 함수), `trainer/comparison.py` `execute_compare`(저장 트랜잭션 전 1회 계산). 저장 위치는 `summary.replacementRecommendations`(작업 `result_summary`·`run_config_comparisons.summary`), `replacementRecommendationsReason: null`. migration 없음. 전 항목 실패 묶음에도 같은 계산값을 남긴다

- 원소: 작업의 modelKey 1종(기준선 modelKey, 없으면 첫 항목 modelKey)에 1개([확정 11/28 — 구현 전] 작업의 틀 1종에 1개 — "두 틀 단위 비교" 절). 모든 항목이 키를 알 수 없는 실패(`config_not_found`·`comparison_config_not_comparable`)면 `[]`. v1은 작업당 modelKey 1종이라 키를 알 수 없는 실패 후보도 그 원소의 후보로 센다. 다른 modelKey로 실패한 후보(예 `method_not_executable:ml:eif`)는 R18대로 그 원소의 후보 목록에서 빠지므로, 그 후보뿐이면 `no_candidates`·`not_applicable`
- 입력: 그 비교 작업이 메모리에 가진 항목 결과·행별 ML 판정(`pairwiseAgreement`와 같은 정의 — ML succeeded + bool 판정 행)·세트 행 라벨, 비교 대상 버전 행의 불변 값(`createdAt`·`configuration_spec.displayName`), 접수 고정 정책 `deadlineMs`, 세트 `purpose`. 다른 작업·운영 상태는 읽지 않는다
- R16 해석: "활성·후보 양쪽 complete인 행"을 v1에서는 "그 항목의 ML 결과가 succeeded이고 판정이 bool인 행"으로 읽는다(근거 지표가 모델 단독 `ml` 경로뿐, Q-E4)
- 추천 없음 사유 순서: 결과 절 9종 순서 그대로. `active_results_unavailable` = 활성 ML 판정 행 0(`measurementStatus` `unavailable`·`skipped` 포함). 후보 때문에 비는 교집합은 이 사유가 아니라 후보 자격 제외 `common_rows_empty`이므로 `no_candidates`·`all_candidates_failed`·`all_candidates_ineligible`이 가려지지 않는다
- 후보 자격(항목 순서, 첫 실패를 `candidates[].excludedReason`): `item_failed:<errorCode>` → `not_executable`(카탈로그 방어) → `applicability_<value>` → `evaluation_set_not_validation`(세트 `purpose`가 `validation`이 아님 — 적용 gate가 받지 않음) → `common_rows_empty`. `operational_ineligible`은 v1에서 항목 실패 `prepared_not_comparable`로 먼저 걸려 나오지 않는다. 자격 통과 0이면 `all_candidates_ineligible`
- 공통 교집합 `C`: 활성 판정 행에서 시작해 자격 후보를 항목 순서(UUID 문자열 순)대로 넣는다. 넣으면 `C`가 비는 후보는 넣지 않고 `common_rows_empty`. 원소의 `comparedRowCount = |C|`, `comparedLabelCounts` = `C`의 anomaly·normal 라벨 수이고 활성·모든 비교 후보의 지표를 `C` 위에서 다시 센다(따라서 `basis[]` 값은 항목 `categoryResults.ml.completeOnly`와 다를 수 있다). 뒤 후보가 `C`를 줄이면 앞 후보의 지표도 바뀐다
- 1차 지표 `P`(원소 공통): `ml.completeOnly.recall`(anomaly 라벨 < `minLabeledAnomalyCount` 10이면 제외), `ml.completeOnly.precision`·`ml.completeOnly.falsePositiveRate`(normal 라벨 < `minLabeledNormalCount` 10이면 제외). 라벨 0은 기존 null 규칙 사유(`verified_anomaly_labels_unavailable`·`verified_normal_labels_unavailable`), 미달은 `insufficient_denominator`, 활성이나 비교 후보 하나라도 precision 분모가 0이면 `no_predicted_anomalies`로 원소 전체에서 뺀다. 합성 지표는 v1에 없다(`excludedMetrics`에도 넣지 않음)
- 무라벨 세트: 앞 단계에 걸리지 않으면 항상 `basis_metrics_unavailable`. 판정 일치·이상 판정 건수는 판단에 쓰지 않는다
- 다수 후보 사전식: 각 단계는 남은 후보 모두 값이 있을 때만 비교한다(4단계 시나리오 최솟값은 v1 입력이 없어 동등). 6단계까지 같으면 항목 순서 앞쪽, 뒤 후보는 `lostAt` 6
- 비용: 후보 `itemP95Ms` ≤ min(max(`latencyFloorMs`, 활성 × `latencyP95RelativeLimit`), `detectionPolicy.policy.deadlineMs` × `latencyDeadlineRatio`). 후보 값 null은 허용(`checks.costLimit = "unmeasured"`). 활성 값과 정책 기한이 둘 다 없어 한도를 정할 수 없을 때도 통과로 적지 않고 `checks.costLimit = "unmeasured"`·`costs[].outcome = "unmeasured"`·`limit: null`(추천은 허용)
- `basis[]`·`checks`·`costs[]`·`references[]`는 선택된 대상 기준이고 추천이 없으면 `[]`·null(후보별 결과는 `candidates[].excludedReason`). v1 `references[]` = `composite.completeOnly.recall`·`composite.decidable.recall`(`composite_reference_only`, 두 항목에 `composite`가 있을 때)
- 추가 키 `decision`(사유 코드에서 결정적으로 정하는 분류, 규칙 버전에 묶임): `recommend_replace`(추천 있음) / `keep_current`(`no_candidate_better_than_active`·`cost_limit_exceeded`) / `insufficient_evidence`(`active_item_failed`·`active_results_unavailable`·`all_candidates_failed`·`all_candidates_ineligible`·`basis_metrics_unavailable`) / `not_applicable`(`active_missing`·`no_candidates`). 목록 API `recommendations[]`에도 같은 값(추천 계산 전 결과는 null)
- 추가 키 `unlabeledEvidence`: `{interpretation: "checker_agreement_not_accuracy", pairs: [...]}` — 교집합에 들어간 자격 후보마다 1쌍 `{baseline, candidate, comparableCount, both, baselineOnly, candidateOnly, neither}`(= `pairwiseAgreement`의 활성·후보 쌍 `a`·`b`·`aOnly`·`bOnly`) + `hitCount`(`composite.completeOnly.hitCount`)·`predictedAnomalyCount`·`excludedCount`·`mlUnavailableCount`(`categoryResults.ml.unavailableCount`)·`itemP95Ms` 각각 `{baseline, candidate}`. 이미 계산된 값 복사뿐이며 판단에 쓰지 않는다
- 후보 `outcome` 추가 값 `eligible_not_compared`: 자격은 통과했으나 원소 단계(활성 단계 또는 `basis_metrics_unavailable`)에서 비교가 멈춘 후보
- `thresholds`에 `minLabeledNormalCount` 추가(사용값 기록). `summary`·추천 없음 문구는 결과 절 규칙(R13)과 기획 3절 문구 그대로이며 `{errorCode}`는 활성 항목 `errorCode`. R13 틀의 지표 구절은 엄격 우위 행만 "{numerator}/{denominator}({value 소수 3자리})"로 적고(지표 이름 `모델 재현율`·`모델 정밀도`·`모델 오탐률`), 낮을수록 좋은 오탐률은 `<`로 적는다. 지연 구절은 한도와 비교한 경우(`costs[].outcome = "within_limit"`)에만 넣는다. 대상 이름 뒤 조사는 이름 끝 글자를 한국어로 읽어 받침이 있으면 "이", 없으면 "가"(숫자 0·1·3·6·7·8 → 이, 2·4·5·9 → 가 / 라틴 문자 l·m·n·r → 이, 그 밖(16진 a~f 포함) → 가, 대소문자 무관 / 한글은 종성 유무 / 그 밖의 글자 → "이(가)", WebUI 승인 11/15). 예 "Isolation Forest 버전 3222f100이"·"Isolation Forest 버전 3222f105가"

**`categoryResults.ml.decidable`**

- `{basis: "decidable", recall, precision, falsePositiveRate, unavailableCount, biasNote: "single_method_equals_complete_only"}` — 비율 모양은 `completeOnly`와 같다(`{value, numerator, denominator, reason}`)
- ML 방법은 1개이고 succeeded가 아니면 `anomalous`가 null이므로 판정 가능 행 = 완료 행 → 값은 `completeOnly`와 같고 `unavailableCount` = `ml.unavailableCount`. `measurementStatus: "skipped"`면 `decidable: null`, `"unavailable"`이면 `completeOnly`와 같은 사유(`ml_results_unavailable`)

## 평가 세트 `evaluation-set-v1`

- 정의: source 1개·스냅샷 1개·분할(purpose) 1개 위에 **선택적으로** 합성 행을 1회 생성해 **고정**한 불변 평가 모집단. 모델 버전과 무관하게 만들어지며 여러 모델 버전이 같은 세트로 평가됨 [확정 Q-C=A]
- 생성 기준: 합성 생성 통계(ESB P02/P03 어댑터 기준선·ADBench `fitScope: snapshot_train_only_max_1000`)는 **세트가 지정한 스냅샷의 train 분할**에서 계산. 평가 대상 모델 버전의 학습 스냅샷은 참조하지 않음 — **충돌**: 현행은 평가 요청 모델 버전의 학습 스냅샷 train(`synthetic_execution.py:181-182`, `synthetic-evaluation.md` "P02/P03: train 전용 어댑터 기준선", "생성 통계는 train만")
- 합성 없는 세트(원본 분할만)도 허용 [확정 10/21]: `synthetic: null`. 이 세트의 모델 버전별 평가 행은 현행 원본 평가와 같은 의미(gate 증거 가능)
- prepared 스냅샷(`prepared-features-v1`)은 세트로 쓸 수 없음 [확정 10/21](`prepared_not_comparable`; 운영 적용 차단 계보 유지)
- 상한: 합성 요청 상한은 현행 그대로(seed 0~2147483647, repetitions 1~5, targetRows 1~100, 시나리오 1~4·반복×항목 ≤20, cohort 2000행·학습 참조 10000행·산출물 64 MiB — `synthetic_profiles.py:52-56`, `synthetic-evaluation.md` 평가 요청 절). 세트 개수 상한 없음·삭제 없음 [확정 10/21] Q-L=A

### 생성 — `POST /api/evaluation-sets` [신규, 관리자, 비동기]

```json
{
  "sourceId": "<source UUID>",
  "snapshotId": "<ready snapshot UUID>",
  "purpose": "validation",
  "displayName": "검증 세트 10/21 — P04 sev1 ×2",
  "synthetic": {
    "profileId": "esb-process-research-v1", "profileVersion": "1",
    "scenarios": [{"scenario": "P04", "severity": 1}],
    "seed": 42, "repetitions": 2, "targetRows": 10
  }
}
```

- 헤더 `Idempotency-Key` 선택(기존 규약). 응답 `201 {id, jobId, status: "queued"}`; 같은 관리자·키·같은 본문 200, 다른 본문 409 `idempotency_payload_conflict`
- 작업: `run_jobs(kind='evaluation_set', queue='training')` [확정 10/21] 새 `job_kind` 값. Trainer worker가 claim(`trainer/runner.py:860` `job_kinds`, 11/13 v1에서 추가)
- 서버 고정 binding(`syntheticProfileBinding`)은 현행대로 서버가 채움, 클라이언트 주입 거부
- 상태 `queued → ready | failed`. 생성 거부·미지원·전부 미생성은 `failed` + 사유(현행 "전부 미생성은 작업 실패" 유지). 일부 시나리오만 생성된 세트는 `ready`이되 `generation.trialStatuses`에 거부·실패 수 명시
- 산출물: `ARTIFACT_ROOT/evaluation-sets/<setId>/<content SHA>.json` [확정 10/21](현행 `evaluations/<job UUID>/<sha>.json`과 같은 저장기 `synthetic_storage.store` 재사용, 디렉터리만 추가). 내용: 원본 행 식별자 목록 hash·합성 행(주입 전후 raw 복사본 또는 수치 행)·정답(`label=1` 주입 행)·프로필·seed·세트 스냅샷 train 통계 참조 hash. 임시 파일 격리·완성 후 원자 이동·동일 내용 재시도 hash 재사용(현행 규약)
- 합성 행 정답·원본 라벨 출처: `labelSource` = 원본 `manual_snapshot_evidence` + 합성 `synthetic_injection`. 비주입 원본·S를 정상 정답으로 만들지 않음(현행 유지) → 정상 정답 없는 Precision/FPR은 null+사유

### 조회

- `GET /api/evaluation-sets?sourceId=&limit=&cursor=`: `{items: [{id, sourceId, snapshotId, purpose, displayName, status, synthetic, generation: {rowCount, originalRowCount, syntheticRowCount, truthCount, contentHash, artifactRef}, createdAt, readyAt}], pagination}`
- `GET /api/evaluation-sets/:id`: 위 항목 + `jobId`, `errorCode`, `syntheticProfileBinding`, `generation.trialStatuses`, `generation.unsupportedScenarios`
- 원문 행·파일 경로는 응답하지 않음(현행 prepared 규약과 동일)

### 저장 — 새 테이블 [확정 10/21] `data_evaluation_sets`

- `id uuid PK, job_id uuid UNIQUE → run_jobs, source_id, snapshot_id → data_snapshots, purpose split_role, display_name text, synthetic_request jsonb|null, synthetic_profile_binding jsonb|null, generation jsonb, content_hash text, artifact_relative_path text|null, status text CHECK(queued|ready|failed), error_code text|null, created_by_actor_id, created_at, ready_at`
- 불변(ready 후 UPDATE 금지 트리거 [확정 10/21]). `content_hash`는 산출물 파일 hash와 같음
- 기존 WebUI DEV fixture 타입 `EvaluationSet{id, revision, immutable, snapshotId, splitManifestId, specId, purpose, scenarios[]}`(옛 `frontend/src/features/detection/data/evaluationTypes.ts`, #100에서 삭제)와 이름은 맞추되 `splitManifestId`·`specId`·`revision`은 서버 대응물 없음(WebUI 세션 통지)

## 비교 작업 `config-comparison-v1`

### 요청 — `POST /api/jobs kind=compare` [신규, 관리자]

```json
{
  "kind": "compare",
  "sourceId": "<source UUID>",
  "evaluationSetId": "<evaluation set UUID>",
  "configVersionIds": ["<config UUID>", "<config UUID>"]
}
```

- 기존 `/api/jobs` 권한·멱등키·재시도(최대 3회)·상태(queued/running/succeeded/failed) 그대로. 큐 `training`, Trainer worker claim [확정 10/21]
- **현재 운영 모델 버전 자동 포함** [확정, 9.4로 기준 전환]: 접수 시 활성 집합을 읽어 **요청 후보들의 `modelKey`마다 같은 `modelKey`의 활성 버전**을 `role: "active"` 항목으로 추가(요청에 넣지 않음; [확정 11/28 — 구현 전] 후보들의 **틀**의 활성 버전 — "두 틀 단위 비교" 절). 그 `modelKey`에 활성 버전이 없으면 그 `modelKey`의 기준선 없음(`baselines[]`에 항목 없음); 활성 집합이 비어 있으면 `baselines: []` [확정 10/21 활성 없음 허용]. 활성 버전이 `configVersionIds`에도 있으면 1개로 합침. 모델 종류가 다른 후보를 한 작업에 섞어도 됨(결과 표는 함께 보되 추천은 종류별)
- 상한 [확정 10/21] Q-L=A: 활성 포함 총 **≤ 8**, 초과 400 `comparison_too_many_configs`. 빈 목록(활성도 없음) 400 `comparison_configs_required`
- 검증(접수 시): UUID 형식·중복, 세트 `status=ready`·같은 source, 각 모델 버전 같은 source·존재·schemaVersion 3. 실행 가능 여부·겹침은 **항목별로** 기록하고 작업 전체는 접수(아래 항목 상태)
- `input_spec = {kind:'compare', sourceId, evaluationSetId, configVersionIds(활성 포함·정렬), baselines: [{modelKey, configVersionId}], activeModelSetRevision, ruleSetRevision, ruleSetContentHash, detectionPolicyRevision, detectionPolicy}`; 큐 payload `{schemaVersion: 1, jobId, enqueuedAt}` 그대로

### 실행 — 모델 버전별 평가

- Trainer가 모델 버전마다 현행 `_evaluate`와 같은 경로(`load_context` → 행마다 `compute`, 11/13 v1 분리 후 `trainer/runner.py:563-698` `_version_context`·`_measure_version`, evaluate는 `:727-786`)로 평가하되 모집단은 **세트의 고정 행**(원본 분할 행 + 합성 행). 모델·fit 재학습 없음, 운영 모델 버전 변경 없음. **활성 항목(들)을 항상 먼저 평가**(콜드 스타트 비용을 활성이 부담, `warmCold=mixed_unclassified` 보정; 활성이 여러 `modelKey`면 활성 집합 순서) [확정 10/21 R12]
- 항목 실패 사유(해당 모델 버전만 `failed`, 나머지 계속) [확정 10/21] Q-F=A

| 사유 코드 | 조건 |
|---|---|
| `method_not_executable:<methodId>` | 활성 방법이 저장 뒤 카탈로그 변경으로 사후 실행 불가가 됨 — 어댑터 소실(10/21 결정 D13 B 방어 경로 — #92 Detector 결정 D13과 다른 번호). 저장 시에는 이미 거부되므로 드묾 |
| `training_evaluation_overlap` | 그 모델 버전의 활성 ML 후보 학습 train과 세트 행이 observation 또는 execution 단위로 겹침(현행 `synthetic_execution.py:183-193` 검사 재사용) |
| `prepared_not_comparable` | 구성이 prepared 계보(`operationalEligibility.eligible=false`) |
| `config_source_mismatch` / `config_not_found` | 접수 뒤 삭제·불일치 |
| `evaluation_failed:<code>` | 평가 중 예외(현행 `ValueError` 코드 전달) |

- 모든 항목이 `failed`면 작업 `failed`(`comparison_all_items_failed`). 일부 성공이면 작업 `succeeded`이고 항목 상태 병기(빈 성공 대체 없음)
- 결과 공개: 항목별 `run_evaluations` 행 + 비교 묶음 + job 성공·queue ack를 **같은 트랜잭션**으로 확정(현행 규약). lease 상실 시 공개 차단

### 결과 — `GET /api/jobs/:id` `resultSummary`

```json
{
  "serviceContractVersion": "trainer-service-v1",
  "comparisonContractVersion": "config-comparison-v1",
  "comparisonId": "<comparison UUID>",
  "evaluationSet": {"id": "<set UUID>", "contentHash": "…", "purpose": "validation", "rowCount": 1200,
                    "originalRowCount": 1180, "syntheticRowCount": 20, "synthetic": true},
  "baselines": [{"modelKey": "iforest", "configVersionId": "<active config UUID>", "role": "active"}],
  "activeModelSetRevision": 12,
  "ruleSet": {"revision": 13, "contentHash": "9c40…", "fixedAt": "accepted"},
  "detectionPolicy": {"revision": 2, "policy": {"version": 2, "policyKey": "category-k-of-n-or-v1", "k": {"hard": 1, "soft": 1, "ml": 1}, "deadlineMs": 3000}, "fixedAt": "accepted"},
  "manualApprovalRequired": true,
  "replacementRecommendations": [{
    "modelKey": "iforest",
    "ruleVersion": "replacement-recommendation-v1",
    "comparisonId": "<comparison UUID>", "comparisonJobId": "<job UUID>", "evaluationSetId": "<set UUID>",
    "baselineConfigVersionId": "<active config UUID>", "baselineEvaluationId": "<run_evaluations UUID>", "baselineActiveRevision": 12,
    "targetVersionId": "<config B UUID>", "targetEvaluationId": "<run_evaluations UUID>",
    "summary": "실험 7이 현재 운영 V4보다 모델 재현율 12/18(0.667) > 9/18(0.500), P04 sev1 모델 탐지율 12/18 > 10/18, 지연 P95 41ms(한도 내)",
    "reason": "better_than_active_on_all_basis_metrics",
    "noRecommendationReason": null,
    "comparedRowCount": 1188,
    "comparedLabelCounts": {"anomalyLabelCount": 18, "normalLabelCount": 0},
    "basis": [
      {"metric": "ml.completeOnly.recall", "family": "ml", "direction": "higher_is_better",
       "target": {"value": 0.667, "numerator": 12, "denominator": 18},
       "baseline": {"value": 0.5, "numerator": 9, "denominator": 18},
       "outcome": "better", "comparedTo": "<active config UUID>"},
      {"metric": "synthetic.scenario.P04.sev1.mlDetectionRate", "family": "synthetic", "direction": "higher_is_better",
       "target": {"value": 0.667, "numerator": 12, "denominator": 18},
       "baseline": {"value": 0.556, "numerator": 10, "denominator": 18},
       "outcome": "better", "comparedTo": "<active config UUID>"}
    ],
    "excludedMetrics": [
      {"metric": "ml.completeOnly.precision", "reason": "verified_normal_labels_unavailable"},
      {"metric": "ml.completeOnly.falsePositiveRate", "reason": "verified_normal_labels_unavailable"}
    ],
    "checks": {"itemStatus": "succeeded", "executable": true, "methodUnavailableCount": 0, "applicability": "valid", "costLimit": "passed"},
    "costs": [
      {"metric": "execution_cost.itemP95Ms", "target": 41.2, "baseline": 37.9, "limit": 75.8,
       "limitRule": "max(latencyFloorMs, baseline*latencyP95RelativeLimit) and deadlineMs*latencyDeadlineRatio", "outcome": "within_limit"}
    ],
    "candidates": [
      {"configVersionId": "<config B UUID>", "modelKey": "iforest", "outcome": "selected", "excludedReason": null, "lostAt": null}
    ],
    "references": [
      {"metric": "composite.completeOnly.recall", "target": 0.667, "baseline": 0.556, "note": "composite_reference_only"},
      {"metric": "rule_ml.hrBoth", "target": 0.12, "baseline": 0.10, "note": "checker_agreement_not_accuracy"},
      {"metric": "execution_cost.processRssBytes", "target": 412000000, "baseline": 409000000, "note": "shared_worker_process_sample"}
    ],
    "thresholds": {"minLabeledAnomalyCount": 10, "minScenarioDenominator": 10, "ratioEpsilon": 0.0,
                   "latencyP95RelativeLimit": 2.0, "latencyFloorMs": 50, "latencyDeadlineRatio": 0.5,
                   "costUnmeasuredPolicy": "allow", "staleAcceptPolicy": "reject",
                   "tieBreak": ["recall_tp", "fpr_fp", "precision", "scenario_min", "itemP95Ms", "created_at_asc"]},
    "generatedAt": "<UTC>"
  },
  {"modelKey": "eif", "ruleVersion": "replacement-recommendation-v1", "comparisonId": "<comparison UUID>", "comparisonJobId": "<job UUID>", "evaluationSetId": "<set UUID>",
   "baselineConfigVersionId": null, "baselineEvaluationId": null, "baselineActiveRevision": 12,
   "targetVersionId": null, "targetEvaluationId": null, "summary": "EIF 계열은 현재 운영 중인 버전이 없어 추천하지 않습니다",
   "reason": null, "noRecommendationReason": "active_missing", "comparedRowCount": null, "comparedLabelCounts": null,
   "basis": [], "excludedMetrics": [], "checks": null, "costs": [], "references": [],
   "candidates": [{"configVersionId": "<config C UUID>", "modelKey": "eif", "outcome": "excluded", "excludedReason": "item_failed:method_not_executable:ml:eif", "lostAt": null}],
   "thresholds": "<iforest 항목과 동일, 생략>", "generatedAt": "<UTC>"}],
  "items": [
    {"configVersionId": "<active config UUID>", "modelKey": "iforest", "role": "active", "status": "succeeded", "errorCode": null,
     "evaluationId": "<run_evaluations UUID>", "metricVersion": "comparison-methods-v1",
     "applicability": "unmeasured", "reasonCodes": ["selected_paths_unavailable", "synthetic_set_evaluation"],
     "counts": {"populationCount": 1200, "scoredCount": 1188, "unavailableCount": 12, "unlabeledCount": 1180},
     "composite": {
       "metricVersion": "comparison-composite-v1", "ruleSetRevision": 13, "detectionPolicyRevision": 2, "populationCount": 1200,
       "labelCounts": {"anomalyLabelCount": 20, "normalLabelCount": 0, "unlabeledCount": 1180}, "relationInputs": "not_used",
       "completeOnly": {"basis": "complete_only", "confusion": {"tp": 10, "fp": null, "tn": null, "fn": 8},
                        "precision": {"value": null, "unit": "ratio", "numerator": null, "denominator": null, "coverage": null, "reason": "verified_normal_labels_unavailable"},
                        "recall": {"value": 0.556, "unit": "ratio", "numerator": 10, "denominator": 18, "coverage": 0.9, "reason": null},
                        "falsePositiveRate": {"value": null, "unit": "ratio", "numerator": null, "denominator": null, "coverage": null, "reason": "verified_normal_labels_unavailable"},
                        "coverage": 0.99, "unavailableCount": 12, "hitCount": 31},
       "decidable": {"basis": "decidable", "confusion": {"tp": 11, "fp": null, "tn": null, "fn": 8},
                     "precision": {"value": null, "unit": "ratio", "numerator": null, "denominator": null, "coverage": null, "reason": "verified_normal_labels_unavailable"},
                     "recall": {"value": 0.579, "unit": "ratio", "numerator": 11, "denominator": 19, "coverage": 0.95, "reason": null},
                     "falsePositiveRate": {"value": null, "unit": "ratio", "numerator": null, "denominator": null, "coverage": null, "reason": "verified_normal_labels_unavailable"},
                     "coverage": 0.995, "unavailableCount": 6, "hitCount": 37,
                     "biasNote": "partial_true_included_none_excluded"}},
     "categoryResults": {
       "hard": {"measurementStatus": "measured", "ruleCount": 2, "confusion": {"tp": 7, "fp": null, "tn": null, "fn": 13}, "unavailableCount": 0},
       "soft": {"measurementStatus": "measured", "ruleCount": 1, "confusion": {"tp": 2, "fp": null, "tn": null, "fn": 18}, "unavailableCount": 0},
       "ml": {"measurementStatus": "measured", "methodCount": 1, "confusion": {"tp": 9, "fp": null, "tn": null, "fn": 9}, "unavailableCount": 12,
              "completeOnly": {"recall": {"value": 0.5, "numerator": 9, "denominator": 18}, "precision": {"value": null, "reason": "verified_normal_labels_unavailable"}, "falsePositiveRate": {"value": null, "reason": "verified_normal_labels_unavailable"}}}},
     "methodResults": [
       {"methodId": "hard:process-status", "category": "hard", "measurementStatus": "measured",
        "confusion": {"tp": 7, "fp": null, "tn": null, "fn": 13}, "hitCount": 7, "unavailableCount": 0, "unavailableReasons": {},
        "resultCounts": {"hit": 7, "no_hit": 1193, "unavailable": 0, "not_applicable": 0}},
       {"methodId": "hard:negative-duration", "category": "hard", "measurementStatus": "measured",
        "confusion": {"tp": 0, "fp": null, "tn": null, "fn": 20}, "hitCount": 0, "unavailableCount": 0, "unavailableReasons": {},
        "resultCounts": {"hit": 0, "no_hit": 1050, "unavailable": 0, "not_applicable": 150}, "notApplicableReasons": {"end_time_absent": 150}},
       {"methodId": "soft:elapsed_ms-3f9a2c1d", "category": "soft", "measurementStatus": "measured", "confusion": {"tp": 2, "fp": null, "tn": null, "fn": 18}, "hitCount": 2,
        "unavailableCount": 0, "resultCounts": {"hit": 2, "no_hit": 1048, "unavailable": 0, "not_applicable": 150}},
       {"methodId": "ml:iforest", "category": "ml", "methodVersion": "process-iforest-v1", "measurementStatus": "measured",
        "confusion": {"tp": 9, "fp": null, "tn": null, "fn": 9}, "scoreMin": 0.31, "scoreMax": 0.92,
        "completeOnly": {"recall": {"value": 0.5, "numerator": 9, "denominator": 18}, "precision": {"value": null, "reason": "verified_normal_labels_unavailable"}, "falsePositiveRate": {"value": null, "reason": "verified_normal_labels_unavailable"}},
        "threshold": {"direction": "higher_is_anomaly", "value": "0.61", "quantile": 0.99},
        "unavailableCount": 12, "unavailableReasons": {"model_features_unavailable": 12}}],
     "evaluationEnvelope": {"rule_ml": {}, "synthetic": {}, "execution_cost": {}, "operational": {}}},
    {"configVersionId": "<config B UUID>", "modelKey": "iforest", "role": "candidate", "status": "succeeded", "errorCode": null,
     "evaluationId": "<run_evaluations UUID>", "metricVersion": "comparison-methods-v1",
     "applicability": "valid", "reasonCodes": ["synthetic_set_evaluation"],
     "counts": {"populationCount": 1200, "scoredCount": 1200, "unavailableCount": 0, "unlabeledCount": 1180},
     "composite": {
       "metricVersion": "comparison-composite-v1", "ruleSetRevision": 13, "detectionPolicyRevision": 2, "populationCount": 1200,
       "labelCounts": {"anomalyLabelCount": 20, "normalLabelCount": 0, "unlabeledCount": 1180}, "relationInputs": "not_used",
       "completeOnly": {"basis": "complete_only", "confusion": {"tp": 13, "fp": null, "tn": null, "fn": 7},
                        "precision": {"value": null, "unit": "ratio", "numerator": null, "denominator": null, "coverage": null, "reason": "verified_normal_labels_unavailable"},
                        "recall": {"value": 0.65, "unit": "ratio", "numerator": 13, "denominator": 20, "coverage": 1, "reason": null},
                        "falsePositiveRate": {"value": null, "unit": "ratio", "numerator": null, "denominator": null, "coverage": null, "reason": "verified_normal_labels_unavailable"},
                        "coverage": 1, "unavailableCount": 0, "hitCount": 29},
       "decidable": {"basis": "decidable", "confusion": {"tp": 13, "fp": null, "tn": null, "fn": 7},
                     "precision": {"value": null, "unit": "ratio", "numerator": null, "denominator": null, "coverage": null, "reason": "verified_normal_labels_unavailable"},
                     "recall": {"value": 0.65, "unit": "ratio", "numerator": 13, "denominator": 20, "coverage": 1, "reason": null},
                     "falsePositiveRate": {"value": null, "unit": "ratio", "numerator": null, "denominator": null, "coverage": null, "reason": "verified_normal_labels_unavailable"},
                     "coverage": 1, "unavailableCount": 0, "hitCount": 29,
                     "biasNote": "partial_true_included_none_excluded"}},
     "categoryResults": "<active 항목과 같은 형식, 생략>",
     "methodResults": "<active 항목과 같은 형식, 생략>",
     "evaluationEnvelope": {"rule_ml": {}, "synthetic": {}, "execution_cost": {}, "operational": {}}},
    {"configVersionId": "<config C UUID>", "modelKey": "eif", "role": "candidate", "status": "failed",
     "errorCode": "method_not_executable:ml:eif", "evaluationId": null}
  ]
}
```

- 예시 JSON의 `"<…생략>"`·`"<… UUID>"`는 **자리표시 문자열**이며 이 문서의 예시 JSON은 schema 검증 대상이 아님(구문 parse만 확인). 예시 수치 정합: active 항목 라벨 20행 중 ML이 unavailable인 라벨 행 2 → `ml` 혼동행렬 tp 9 + fn 9 = 18 = `composite.completeOnly` 분모(complete 행만), `hard`·`soft`는 unavailable 0이라 분모 20
- 혼동행렬 칸별 null 규칙(WebUI 검토 의견 8): `fp`·`tn`은 `normal` 라벨 행에서만 세므로(`trainer/runner.py:606-609, 654-663`) `labelCounts.normalLabelCount=0`이면 `fp`·`tn`은 0이 아니라 **null**, `precision`·`falsePositiveRate`도 null+`verified_normal_labels_unavailable`. 같은 식으로 `anomalyLabelCount=0`이면 `tp`·`fn`·`recall` null. **충돌**: 현행 `classification_metrics`(`runner.py:611-616`)는 fp=0으로 두고 `precision=tp/tp`를 계산하므로 `comparison-methods-v1`은 이 null 규칙을 새로 적용(기존 `selected-paths-v3` 결과 재해석 없음). `hitCount`는 라벨 무관 hit 수
- `composite`: Detector 순수 함수(종합 판정)의 행별 결과를 집계만 함. **정책 k > n 규칙** [확정 Detector 11/02 Q-E6]: 접수 시 고정한 운영 설정 `k.ml`이 항목의 ML 방법 수 n_ml(= 1)보다 크면 그 항목의 `composite`를 **생략**(`composite: null`)하고 항목 `reasonCodes`에 `composite_unavailable:policy_k_exceeds_single_model`을 기록 — 비교 계산에서 `k`를 조용히 바꾸지 않음(Q-M8과 일관). 1차 구현에서는 정책 저장이 `k` 모두 1을 강제하므로(#92 U4 확정 11/03, [model-version.md](model-version.md) 운영 설정 절) 이 분기는 발동하지 않으며 U4 완화 시를 위한 규칙. `composite`는 참고 표시라 추천 판단에 영향 없음. `completeOnly`(현행 기준, `trainer/runner.py:662-663`)와 `decidable`(None만 제외) **병기** — 예시 active 항목: 라벨 20행 중 complete 18행(tp 10·fn 8), partial+True 1행(decidable에서 tp 11), partial+None 1행(둘 다 제외). **[확정 Q7 C, 10/21]** `completeOnly`·`decidable` 두 기준을 각각 `coverage`(분모/전체)·`unavailableCount`와 함께 **항상 병기**(생략 분기 없음). 편향 방향은 `biasNote`로 표기. `completeOnly.hitCount` = 라벨 무관 종합 판정 true 행 수(세트 경보율·경보/일 추정 참고용) [확정 10/21 R11]
- `categoryResults{hard,soft,ml}`: 대분류 결과(Detector 1단계 결과, detection-decision.md(#92)) 기준 혼동행렬. `hard`·`soft`는 고정된 룰 세트 리비전의 켜진 룰 수(`ruleCount`), `ml`은 그 모델 버전의 방법 수(`methodCount`, 항상 1 — 비교 항목은 모델 버전 1개씩이며 활성 집합 전체를 재현하지 않음). 켜진 룰 0개·방법 0개는 `measurementStatus: skipped`. **`hard`·`soft` 결과는 모든 항목에서 동일 입력·동일 룰이므로 항목 간 차이는 `ml`과 조합(`composite`)에서만 생김**. U(정상 여부 미확인, 대분류 결과 None) 행의 집계 기준은 composite와 같은 Q7 C: `completeOnly`(대분류 방법 전부 succeeded인 행만)·`decidable`(대분류 결과 None만 제외, T는 partial이어도 포함) 두 기준을 병기하고 각각 `coverage`·`unavailableCount`를 붙임
- v1 운영 모델 버전과 v3 후보를 같은 세트로 비교할 때 Detector 행동 변경 2(방법 단위 실행 후 등록 Rule 예외가 상태 HR 이상을 지우지 않음, 10/21 결정 D4-1 — #92 Detector 결정 D4와 다른 번호)로 드물게 v1·v3의 `composite`가 같은 입력에서 달라질 수 있음 — 차이는 `items[].metricVersion`·`detectionPolicy`(v2)로 구분하고 결과를 재해석하지 않음
- `methodResults[]`: 켜진 하드룰·소프트룰(고정 리비전)·활성 ML 방법마다 1개, 방법별 결과 형식(detection-decision.md(#92) evidence v4)의 상태 집계. 행의 `category`(`hard`/`soft`/`ml`)는 evidence v4 `methodResults[]` 필드명과 맞춤(#92 11.5). **비활성 방법·꺼진 룰은 배열에 넣지 않음**(#92 11.5)이므로 `measurementStatus`는 `measured` / `unavailable`만(`skipped` 없음 — 대분류 단위 skipped는 `categoryResults`에만). **룰 결과 값 집계 `resultCounts`**(hard·soft 행): evidence v4 `rules[].result` 값 목록 **`hit` / `no_hit` / `unavailable` / `not_applicable`**(Detector #92 11/02) 그대로 4칸을 셈 — **4칸 합 = 그 방법이 시도한 행 수 = 항목 `counts.populationCount`**(라벨 유무 무관, 예시 1200). **`not_applicable`은 정상(no hit, N)으로 집계** — 혼동행렬에서 `no_hit`과 같은 칸(예 `hard:negative-duration`의 END_TIME 없음 `end_time_absent`, 소프트룰 `elapsed_ms`의 END_TIME 누락 null — 둘 다 "이상 아님"), `unavailable`만 분모에서 빠짐. 사유별 건수는 `notApplicableReasons`(hard, Detector reason 값)·`unavailableReasons`. `measurementStatus`는 **집계 측정 상태**이며 evidence v4 `methodResults[].status` enum(`succeeded/not_ready/failed` — v4에 `skipped` 없음, #92 11.5)과 다른 필드(이름 충돌 방지, Detector 의견 9). 실행 불가 방법이 활성인 모델 버전은 항목 자체가 `failed`(실행 절 사유 표)이므로 성공 항목의 `methodResults`에 `method_not_executable` 결과는 생기지 않음(예시 2번째 항목). 라벨 있는 행만 혼동행렬, `unavailableReasons`는 사유별 건수. ML `score` 척도는 방법마다 다르므로 비교·합산하지 않음(표시만)
- `evaluationEnvelope`: 모델 버전별 4가족 봉투 그대로. `synthetic`은 세트 합성 행 기준 측정(`synthetic-process-metrics-v1` 재사용, 모델 버전별 분모 동일) — 봉투 내부는 `evaluate`와 같은 `details.trials[]{scenario, severity, repetition, status, metrics{hr,sr,ml,combined{injectedCount, detectedCount, unjudgedCount, detectionRate}}}` 형식 유지(키 `hr`·`sr`는 현행 `synthetic-process-metrics-v1`의 이름이며 기존 결과 변경 금지 원칙으로 그대로 둠 — `hr` = 룰(hard+soft) 조합 결과 — **원천은 evidence v4 `categoryResults.hard`·`categoryResults.soft`**(detection-decision.md(#92) 11.4, 각 대분류의 1단계 결과)이며 두 대분류 결과를 #92 7.3 2단계와 같은 규칙(활성 대분류만: 하나라도 T → T, 모두 N → N, 그 외 미판정; `skipped` 대분류는 제외, 둘 다 `skipped`면 null + 사유)으로 묶은 값, `sr`는 SR 폐기로 항상 null+사유; 새 metricVersion에서 `hard/soft` 개명 검토, `synthetic_execution.py:111-112`; 추천 규칙 (b)의 시나리오별 탐지율 입력 전제), `rule_ml`은 세트 원본 행 교차표(`rule-ml-comparison-v1` — 룰 쪽 축(`hr*` 셀)의 원천도 같은 `categoryResults.hard`·`soft`), `execution_cost`는 모델 버전별 실측, `operational`은 `unavailable/operational_report_separate_time_scoped`. ESB와 ADBench 분모 합산 금지 유지
- 묶음 수준 지표 요약은 두지 않음(모델 버전별 봉투를 하나로 합치지 않음) [확정 3절]. 순위 표시 없음, `manualApprovalRequired: true`
- `replacementRecommendations[]` [확정 — 사용자 10/21, 설계 방향 4.4절·WebUI 화면흐름 2.4절; 9.4 "같은 종류끼리"로 modelKey별 분할]: **교체는 시스템 '추천'만 자동, 운영 변경은 사람 '수락'으로만. 자동 교체 금지**. 비교 작업마다 **작업에 등장한 `modelKey`마다 추천 1건(또는 없음)**([확정 11/28 — 구현 전] 틀마다 0..1건 — "두 틀 단위 비교" 절)을 계산해 배열로 결과에 포함(활성·후보 항목의 `modelKey` 합집합, `modelKey` 사전순). 이전 초안의 단일 `replacementRecommendation` 객체는 이 배열로 대체(저장된 운영 결과 없음). 아래 규칙은 **배열 원소 1개(= `modelKey` 1개) 안에서** 적용되며 "활성"은 그 `modelKey`의 활성 버전, "후보"는 그 `modelKey`의 후보만
  - 규칙 버전 `replacement-recommendation-v1` **[확정 10/21 — 사용자 "A~C 추천안대로", 설계 방향 4.7절; 10/21 운영 버전 교체 추천 규칙 기획 R1~R17 전부 추천값 채택]**. 입력은 비교 작업 1건의 결과와 그 작업이 메모리에 가진 행별 ML 판정·행 라벨, 비교 대상 버전 행의 불변 값(`createdAt`·`displayName`)만(다른 작업·운영 상태 조회 없음 — 읽는 값이 모두 불변이라 재현 가능, 사용자 11/15). 비교 전에 **활성·후보 양쪽 모두 complete인 행의 교집합**으로 라벨·주입 분모를 다시 세고(R16) `comparedRowCount`·`comparedLabelCounts`에 기록 — 활성 모델 버전이 세트 일부 행에서 unavailable이어도 추천 가능
  - (a) 후보 자격(순서대로 첫 실패 사유를 `candidates[].excludedReason`에 기록): ⓪ 후보의 `modelKey`가 이 원소의 `modelKey`와 같음([확정 11/28 — 구현 전] 후보의 틀이 이 원소의 틀과 같음; **다른 `modelKey`는 이 원소의 `candidates[]`에 넣지 않음** — 종류가 다른 모델끼리는 추천하지 않음, 9.4 R18) ① 항목 `status=succeeded`(`item_failed:<errorCode>`) ② 버전 `executable=true`(`not_executable`, 사후 어댑터 소실 방어) ③ 교집합 행 밖에서도 모든 `methodResults[].unavailableCount=0`은 요구하지 않음 — 교집합 행에서만 비교(R16) ④ `applicability=valid`(`applicability_<value>`) ⑤ `operationalEligibility.eligible=true`(`operational_ineligible`). 활성 항목은 `status=succeeded`여야 함(`active_item_failed`)
  - (b) 1차 지표 — **모델 단위 지표만** [확정 Detector 11/02 Q-E4]: 해당 `modelKey` 방법 결과(`methodResults[ml:<modelKey>]` = `categoryResults.ml`, 버전당 ML 1개) 기준. 비교 집합 `P` = 활성·후보 모두 `value≠null`인 것: `ml.completeOnly.recall`(분모 동일 → 분자 `tp` 정수 비교), `ml.completeOnly.precision`(비율 비교, `ratioEpsilon` 안이면 동등), `ml.completeOnly.falsePositiveRate`(분자 `fp` 정수 비교), `synthetic.scenario.<scenario>.sev<severity>.mlDetectionRate`(봉투 `details.trials[].metrics.ml`의 같은 (scenario, severity) 모든 repetition 합산 Σdetected/Σinjected, 분자 정수 비교, 합산 분모 < `minScenarioDenominator`면 제외 `insufficient_denominator`, `status≠generated` trial은 양쪽 제외) [확정 R1·R2, 입력을 모델 단위로 전환]. **`composite`(종합 판정) 지표는 추천 근거가 아니라 `references[]` 참고 표시만**(`composite_reference_only`) — 룰 세트·정책·다른 종류 모델이 섞인 결과라 모델 교체의 효과를 분리하지 못하기 때문. anomaly 라벨 < `minLabeledAnomalyCount`면 recall 제외(R3). 한쪽이라도 null인 지표는 `excludedMetrics[]`에 `{metric, reason}`로 기록. **지배 규칙**: `P` 전부 같거나 우위 + 하나 이상 엄격 우위 → "활성보다 나음"; 하나라도 열위 `worse_on:<metric>`, 전부 동등 `equal_to_active`. 합산 점수·가중 평균은 만들지 않음(설계 방향 3절)
  - (c) 2차 — 실행 비용 한도(우위 요구 아님, 초과만 금지): 후보 `execution_cost.itemP95Ms` ≤ max(`latencyFloorMs`, 활성 × `latencyP95RelativeLimit`) **이고** ≤ 접수 시 고정한 운영 설정 `detectionPolicy.deadlineMs` × `latencyDeadlineRatio`(R5; 정책이 전역 값이 되어 모델 버전별 값이 아님). 활성 값 null이면 절대 한도만; 후보 값 null이면 `checks.costLimit="unmeasured"`로 기록하고 추천 허용(R6, `costUnmeasuredPolicy=allow`). `processRssBytes`·학습 시간은 한도 없이 참고(`references[]`, R7 — 비교 작업은 한 워커가 순차 평가하므로 RSS가 모델 버전 귀속 값이 아님). 초과 후보 `cost_limit_exceeded:itemP95Ms`
  - (d) 참고 지표는 `references[]`에만: `composite.completeOnly.*`·`composite.decidable`(`composite_reference_only`), `rule_ml` 4셀(`checker_agreement_not_accuracy`), `methodResults[].hitCount`, `categoryResults.hard/soft` 혼동행렬, `execution_cost.{totalMs, throughput, processRssBytes}`. 운영 보고(`/api/pipeline/reports/operational`)는 결과에 복사하지 않고 화면이 별도 호출
  - (e) 다수 후보 선택 — 사전식 6단계(R8, `thresholds.tieBreak`): 1 recall 분자 `tp` 큰 쪽 → 2 `fp` 작은 쪽(정의 시) → 3 precision 큰 쪽(정의 시, `ratioEpsilon` 밖) → 4 시나리오 탐지율 **최솟값** 큰 쪽 → 5 `itemP95Ms` 작은 쪽(둘 다 측정 시) → 6 `createdAt` **빠른** 쪽. 후보끼리 지배 관계는 요구하지 않음. 선택되지 않은 적격 후보는 `candidates[].outcome=eligible_not_selected`·`lostAt`(1..6)
  - 추천 없음(`targetVersionId=null`) 사유 9종, 먼저 걸리는 순서(R15 화면 문구는 기획 문서 3절): `active_missing`(그 `modelKey`의 활성 버전 없음 — 활성 집합이 비었거나 다른 종류만 운영 중; 첫 활성화는 사람이 직접 `apply`) → `active_item_failed` → `active_results_unavailable`(활성 판정 행 0 — 사용자 11/15 개정. 후보 때문에 비는 교집합은 후보 자격 제외 `common_rows_empty`) → `no_candidates` → `all_candidates_failed` → `all_candidates_ineligible` → `basis_metrics_unavailable`(`P` 공집합) → `no_candidate_better_than_active` → `cost_limit_exceeded`. 추천 없음이어도 `candidates[]`는 항상 채움
  - 필드: 기존 `targetVersionId, basis[], checks, reason, noRecommendationReason, generatedAt` 유지 + `modelKey, ruleVersion, comparisonId, comparisonJobId, evaluationSetId, baselineConfigVersionId, baselineEvaluationId, baselineActiveRevision(활성 집합 리비전), targetEvaluationId, summary, comparedRowCount, comparedLabelCounts, excludedMetrics[], costs[], candidates[](각 `modelKey` 포함), references[], thresholds` 추가. **기존 필드 형태 변경**(R17 [확정]): `basis[].target`·`baseline`은 스칼라 → `{value, numerator, denominator}` 객체, 행에 `family`·`direction`·`outcome` 추가(호환 원칙의 예외로 사용자 확정; 이 초안 안에서만 바뀐 것이며 운영 결과는 아직 없음). `basis[].metric` 키 형식 `ml.completeOnly.<name>`(= 해당 `modelKey` 방법 결과) / `synthetic.scenario.<s>.sev<n>.mlDetectionRate` / `execution_cost.<name>`; `references[].metric`에만 `composite.<basis>.<name>` / `rule_ml.<name>` / `synthetic.scenario.<s>.sev<n>.combinedDetectionRate`
  - `summary`는 **서버(Trainer)가 한글 1줄 생성**(R13): "{대상 displayName}이/가 현재 운영 {활성 displayName}보다 "(조사 규칙은 "교체 추천 v1 대응(11/15)" 절) + basis 행마다 "{지표 한글명} {target} > {baseline}" + ", 지연 P95 {ms}ms(한도 내)"; 추천 없음이면 사유 문구. `displayName`이 없는 버전(v1·v2)은 "<카탈로그 모델 이름> 버전 <id 앞 8자>"(예 "Isolation Forest 버전 3222f105", 화면 버전 식별자와 같음 — 사용자 11/15). "리비전"·"r<번호>" 표기는 쓰지 않는다. 임계값(`thresholds`)은 **Trainer 설정**(환경변수 `TRAINER_RECOMMENDATION_*` 또는 설정 모듈 상수, R14)이며 사용값을 결과에 기록. 기본값: `minLabeledAnomalyCount 10`, `minScenarioDenominator 10`, `ratioEpsilon 0.0`, `latencyP95RelativeLimit 2.0`, `latencyFloorMs 50`, `latencyDeadlineRatio 0.5`, `costUnmeasuredPolicy allow`, `staleAcceptPolicy reject`(R3~R6 [확정])
  - 계산 시점·불변: Trainer가 모든 항목 평가 직후, 항목 `run_evaluations` 행·비교 묶음·job 성공·queue ack와 **같은 트랜잭션**에서 1회 계산해 `run_config_comparisons.summary`에 저장. API는 저장값 반환(재계산 없음). 카탈로그·임계가 뒤에 바뀌어도 과거 추천은 다시 쓰지 않음(`thresholds`·`ruleVersion`을 결과에 박는 이유); `executable`만 수락 시점에 gate가 다시 검사
  - stale(R9 [확정], 범위는 **같은 `modelKey`의 활성 변경 + 평가 세트/데이터 변경**으로 확정([확정 11/28 — 구현 전] 같은 **틀**의 활성 변경 — "두 틀 단위 비교" 절) — Detector 11/02 Q-E4; 추천 근거가 모델 단위 지표뿐이라 다른 종류 모델의 활성 변경은 추천 유효성에 영향 없음): 저장값은 그대로 두고 조회 시 파생 필드 `recommendationState` — `applied`(`targetVersionId`가 현재 활성 집합에 포함) / `current`(그 `modelKey`의 현재 활성 버전 == `baselineConfigVersionId` **이고** 평가 세트 `status=ready`) / `stale`(그 외 — 같은 `modelKey`가 다른 버전으로 교체·빼기됨(활성 없음 포함), 또는 평가 세트가 `ready`가 아님; 다른 `modelKey`의 활성화·빼기만으로는 stale **아님**) / `none`(`targetVersionId` null). `baselineActiveRevision`은 기록용(판정에 쓰지 않음). stale 상태의 수락 요청은 400 `accepted_recommendation_stale`(R10 [확정])
  - 추천 ⊂ gate: 자격 조건은 gate 중 결과만으로 확인 가능한 부분. 추천이 있어도 gate가 거부할 수 있고(산출물 hash 불일치·수락 시점 실행 불가), gate를 통과하는 버전이 추천되지 않을 수도 있음(열위·비용 초과) — 둘 다 정상
  - 수락 경로: 사람이 [수락하고 교체 요청] → `POST /api/configurations/{targetVersionId}/applications` `{operation:"replace", evaluationId: targetEvaluationId, expectedRevision: <화면이 조회한 현재 활성 집합 revision — baselineActiveRevision이 아님(다른 modelKey 변경으로 올라 있어도 추천은 유효)>, expectedActiveVersionId: baselineConfigVersionId, acceptedRecommendation:{comparisonJobId, modelKey, targetVersionId}}`([model-version](model-version.md) 활성 집합 절 — 같은 `modelKey`의 활성 버전과 교환; [확정 11/28 — 구현 전] 같은 **틀**의 활성 버전과 교환). 추천을 따르지 않는 교체·추천 없음 상태의 교체·활성화(`apply`)·빼기(`retire`)는 `acceptedRecommendation` 없이 기존 요청 그대로 허용. 실패 시 현행대로 활성 집합 유지
- 같은 세트 위 모델 버전별 행은 `run_evaluations.evaluation_spec_hash`가 같으므로 기존 비교 인덱스 `(snapshot_id, evaluation_spec_hash, purpose)`(`002_core_erd.sql:183`)로 조회 가능

### 조회 API

- `GET /api/comparisons?sourceId=&evaluationSetId=&modelKey=&limit=&cursor=` [확정 10/21 N7, 9.4로 형식 전환]: `{items: [{comparisonId, jobId, evaluationSetId, baselines: [{modelKey, configVersionId}], activeModelSetRevision, status, itemCount, succeededCount, failedCount, completedAt, recommendations: [{modelKey, targetVersionId, state}]}], pagination}`
- `GET /api/comparisons/:id`: 위 `resultSummary` 전체(완료 전에는 `status`·접수 항목만) + 파생 필드 `replacementRecommendations[].recommendationState`(`current|applied|stale|none`, 조회 시 현재 활성 집합과 비교해 계산, 저장하지 않음)
- 모델 버전 목록 `latestComparison`([model-version](model-version.md) 조회 절)은 이 테이블에서 계산하며 그 버전의 `modelKey`에 해당하는 `recommendation: {modelKey, targetVersionId, state}` 요약 포함

### 저장 — 마이그레이션 [확정 10/21]

| 변경 | 내용 |
|---|---|
| `job_kind` enum | `evaluation_set`, `compare` 추가(`schema.dbml:21-30`) |
| `run_evaluations` | `comparison_id uuid NULL → run_config_comparisons`, `evaluation_set_id uuid NULL → data_evaluation_sets` 열 추가. **충돌**: `job_id UNIQUE`(`002:172`)는 비교 작업 1개가 구성 N개 행을 만들면 위반 → `UNIQUE(job_id)` → `UNIQUE(job_id, config_version_id)`로 완화 **[확정 10/21 N6, 설계 방향 4.7절]**(대안이던 자식 `evaluate` 작업 + `run_jobs.parent_job_id`는 채택하지 않음). 마이그레이션 DDL은 PostgreSQL 세션 |
| `run_config_comparisons` | `id PK, job_id UNIQUE, evaluation_set_id, source_id, baselines jsonb([{modelKey, configVersionId}]; #74의 baseline_config_version_id 단일 열은 쓰지 않음), active_model_set_revision bigint, rule_set_revision bigint, detection_policy_revision bigint, status, summary jsonb, completed_at`. `summary`에 `replacementRecommendations[]`(`replacement-recommendation-v1`, modelKey별) 포함 — 항목 평가 행과 같은 트랜잭션에서 1회 저장·불변, stale은 저장하지 않고 조회 시 파생 |
| `run_config_comparison_items` | `comparison_id, config_version_id, model_key text, role CHECK(active|candidate), status CHECK(succeeded|failed), error_code, evaluation_id NULL → run_evaluations; PK (comparison_id, config_version_id)` |
| `data_evaluation_sets` | 위 세트 절 |
| 004 결과 검증 트리거 | `kind='evaluate'`에만 걸린 조건이 있으면 `compare`에 확장(`004_erd_v03_contracts.sql:223-228` 확인 범위에는 evaluate 전용 조건 없음, detect·LLM만) |

- 기존 `evaluate` 작업·`run_evaluations` 행·`metrics` 형식은 변경 없음(새 열은 NULL)

## 적용 gate와의 관계 [확정 — 사용자 10/21, 설계 방향 4.4절]

- 최종 관문은 **사람의 수락**. gate는 **기술 무결성만** 검사: 버전 `executable=true`(실행 불가 방법 없음), 산출물 경로·hash 검증(`applications.prepare_config`), 평가 행의 `scored_count>0 AND unavailable_count=0`(모든 행 complete·방법 결과 unavailable 0), prepared 계보 아님
- "원본 validation 평가 필수"는 **"평가 세트 비교(합성 행 포함 허용) + 사람 수락"으로 대체** [확정]. 적용 요청 `evaluationId`에는 비교 작업이 만든 모델 버전별 `run_evaluations` 행(세트 `purpose=validation`)을 허용하며, 세트에 합성 행이 있어도 기술 무결성을 만족하면 `applicability='valid'`
  - **충돌(구현 Issue)**: 현행은 합성 평가를 `applicability='unmeasured'`·`synthetic_not_operational_validation`으로 강제(`trainer/runner.py:764-766`). `comparison-methods-v1`에서는 합성 행 포함 여부를 `reasonCodes`에 `synthetic_set_evaluation`(정보성)으로만 남기고 applicability는 기술 무결성으로 판단. 기존 `evaluate`(`synthetic-method-v1`) 결과는 재해석하지 않음
  - `synthetic-evaluation.md` "합성 측정 완료만으로 운영 적용의 원본 validation 검증을 대체하지 않음"은 변경 제안 표에 [확정 근거] 표기(아래)
- gate 조건 SQL(`configRoutes.ts:90-99`, `applications.py:102-109`)은 형식상 불변(`purpose='validation' AND applicability='valid' AND scored_count>0 AND unavailable_count=0`); 바뀌는 것은 Trainer가 비교 행의 applicability를 정하는 규칙과 `executable` 검사 추가
- `purpose=test` 세트의 행은 gate 증거로 쓰지 않음(현행 유지). 기존 `evaluate` 원본 validation 행도 계속 유효
- 자동 교체 금지. 추천(`replacementRecommendations[]`)은 화면 표시·수락 입력일 뿐 적용을 일으키지 않음

## `synthetic-evaluation.md` 변경 제안(수정하지 않음, 문장 목록)

| 위치 | 현재 문장 | 제안 |
|---|---|---|
| 범위·의미 1항 | "기존 `POST /api/jobs`의 `kind=evaluate` 선택 확장" | "`kind=evaluate` 선택 확장 **및** `kind=evaluation_set`(세트 생성)·`kind=compare`(세트 위 모델 버전 비교)의 합성 행 생성 규약" 추가 |
| 범위·의미 2항 | "기존 IF·피처 순서·train 전용 fit·임계값 고정; 합성 평가 중 모델/fit 재학습·운영 모델 버전 변경 없음" | "IF"를 "활성 ML 방법 0..N"으로 일반화, 나머지 유지 |
| 지원 프로필 표 아래 "P02/P03: train 전용 어댑터 기준선…" | 기준선 출처 미명시(현행 구현은 평가 구성의 학습 스냅샷) | "기준선은 **평가 세트가 지정한 스냅샷의 train 분할**에서 계산(세트 생성 시 1회)" 명시 |
| 평가 요청 절 "현재 실행 상한: 평가 cohort 2000행…" | 작업당 상한 | 세트당 상한으로 같은 값 적용, 비교 작업은 세트 행 수를 그대로 사용(재생성 없음) 추가 |
| 평가 요청 절 "snapshot 분할·회원/원본 행·선정 정책 불변; 생성 통계는 train만, 변형은 선택 validation/test 복사본만" | 구성 학습 스냅샷 기준 | "생성 통계는 **세트 스냅샷** train만" 으로 명시 |
| 결과·재현 절 "합성 산출물은 `evaluations/<job UUID>/<content SHA>.json`" | 작업별 저장 | "세트 산출물은 `evaluation-sets/<setId>/<content SHA>.json`, 작업별 평가 산출물은 기존 경로" 추가 |
| 결과·재현 절 "SR 실제 미연결은 null+사유" | SR 자리 고정 | #94: 통계 SR 폐기 — `sr*` 셀은 `not_applicable/sr_removed`, 룰 결과는 `hard`·`soft`로 표기, 실행 불가 ML 방법은 `method_not_executable` |
| 결과·재현 절 마지막 "합성 측정 완료만으로 운영 적용의 원본 validation 검증을 대체하지 않음" | 합성 평가는 gate 불통 | **[확정 근거: 사용자 10/21, 설계 방향 4.4절]** "평가 세트 비교(합성 행 포함 허용)의 기술 무결성 검사 + 사람 수락이 운영 적용 관문이며, 자동 교체는 금지"로 교체. `runner.py:764-766` 강제 unmeasured는 `evaluate` 경로에만 남김 |
| 제외 절 "최종 시나리오/모델 선정" | 유지 | "비교 결과의 자동 순위·자동 선정" 추가; "교체 추천(`replacementRecommendations[]`, modelKey별)은 선정이 아니라 수락 대기 제안" 보완 |

- `trainer-service.md` 영향: 완료 결과 절에 `kind=compare`의 `resultSummary` 형식 링크 추가("`replacementRecommendations[]`(modelKey별)은 `replacement-recommendation-v1` 규칙으로 완료 시 1회 계산·불변" 포함), `queues.md` Trainer 행에 `evaluation_set`·`compare` 추가

## 룰 세트와의 관계 [제안, #94]

- 비교 대상은 **모델 버전만**([model-version.md](model-version.md)). 룰 세트([rule-set.md](rule-set.md))는 버전이 없으므로 비교·교체·복원 대상이 아님 [확정 11/02 Q1]
- 비교 작업은 **접수 시점의 룰 세트 리비전과 운영 설정(`detectionPolicy`) 리비전을 고정**(`input_spec.ruleSetRevision`·`ruleSetContentHash`·`detectionPolicyRevision`·`detectionPolicy`)하고 모든 항목을 그 룰·정책으로 평가. 실행 중 룰·정책이 바뀌어도 작업은 접수 시점 스냅샷(`GET /api/rule-set/history/:revision`·`GET /api/detection-policy/history/:revision`)을 사용. 결과 `resultSummary.ruleSet = {revision, contentHash, fixedAt: "accepted"}`·`resultSummary.detectionPolicy = {revision, policy, fixedAt: "accepted"}`. 항목의 `composite`는 그 모델 버전 1개 + 고정 룰 세트 + 고정 정책으로 계산(활성 집합의 다른 종류 모델은 넣지 않음 — "모델 교체가 종합 판정에 주는 차이"를 종류 안에서 봄)
- 효과: `categoryResults.hard`·`soft`·`methodResults[]`의 룰 행은 모든 항목에서 같은 값 → 항목 간 차이는 ML 결과와 조합(`composite`)에서만. 추천 규칙(아래 R 표)은 그대로 적용되며 "모델 교체가 종합 판정에 주는 차이"를 비교하는 의미가 됨
- 조회 시 파생 `ruleSetCurrent: boolean`(현재 룰 리비전 == 고정 리비전)·`detectionPolicyCurrent: boolean`. **false여도 `recommendationState`는 stale로 바꾸지 않음**(모델 간 상대 우위는 룰·정책 변경과 대체로 독립). 화면은 "비교 당시 룰 r13·정책 r2, 현재 r15·r3" 안내만 — 결정 질문 Q-E1
- 평가 세트 생성(`evaluation_set`)은 룰과 무관(모집단·합성 정답만)

## PRD R1~R17 — 모델 단위 적용 여부 [제안, #94]

10/21 운영 버전 교체 추천 규칙 기획(R1~R17 전부 채택, R16은 대안). 기획의 "구성 버전"을 "모델 버전"으로 읽으면 규칙·임계·사유 코드 전부 유효.

| 항목 | 유지/삭제 | 비고 |
|---|---|---|
| R1 시나리오·심각도별 탐지율 1차 지표(**ML 탐지율** `mlDetectionRate`), R2 지배 규칙·분자 정수 비교(**`ml.completeOnly.*`** 입력), R3 최소 표본, R4 `ratioEpsilon`, R5 지연 한도, R6 비용 미측정 허용, R7 RSS·학습 시간 참고, R8 사전식 6단계, R9 stale(**같은 `modelKey` 활성 변경·평가 세트 변경**), R10 stale 수락 400, R11 `hitCount`, R12 활성 첫 평가, R13 서버 한글 summary, R14 Trainer 설정 임계, R15 사유 9종 문구, R16 교집합 분모, R17 `basis[]` 객체화 | **유지** | 모델 버전 단위로 그대로. R1·R2 입력을 composite → 모델 단위 지표로, R9 범위를 같은 `modelKey`로 전환(Detector 11/02 Q-E4) |
| **R18(신규, 사용자 11/02 9.4)** 교체 추천은 **같은 `modelKey`끼리만** — 기준선 = 같은 `modelKey`의 활성 버전, 후보도 같은 `modelKey`만, 추천은 `modelKey`별 1건([확정 11/28 — 구현 전] `modelKey` 대신 **틀** — "두 틀 단위 비교" 절) | **추가** | 비교 작업 자체는 종류 혼합 허용(≤8). 같은 `modelKey` 활성 버전이 없으면 그 종류는 `active_missing` |
| 사유 코드·예시의 `method_not_executable:sr:ewma` | 유지(예시만 `ml:eif`로) | SR 폐기로 실행 불가 사례는 ML 어댑터 소실뿐 |
| `references[]`의 `rule_ml` 4셀·`categoryResults` 혼동행렬 | 유지 | `rule_ml`의 "rule"은 hard+soft 조합 결과로 읽음(기존 metricVersion 이름 유지; `hr*` 셀의 원천은 evidence v4 `categoryResults.hard`·`categoryResults.soft`), `categoryResults`는 `hard/soft/ml` |
| 활성 모델 버전 없음(`active_missing`) | 유지, `modelKey` 단위로 | 그 종류의 활성 버전이 없으면(룰만 운영 중이거나 다른 종류만 운영 중) 추천 없음·후보 표만. 첫 활성화(`apply`)는 사람이 직접 선택 |
| 삭제 항목 | **없음** | 룰 세트 관련 추천 규칙은 원래 없었음 |

## 자동 비교 평가 — 10/21 §4.8 [제안, #94]

- 트리거: **새 모델 버전 생성 성공** — train 작업 성공(`createdFrom.kind=train`; 조합 저장 경로는 없음 — [model-version.md](model-version.md) Q-M5 확정). `duplicateOf`가 있는 저장(200)·버전 `executable=false`·`operationalEligibility.eligible=false`(prepared)는 생략하고 사유 기록
- 접수 주체·시점: API가 생성 결과 확정 **뒤** 별도 트랜잭션으로 `POST /api/jobs kind=compare`와 같은 경로로 접수(요청 관리자 승계 — `run_jobs_v03_contract` 분기 유지, [queues.md](queues.md) 변경 제안 절). `input_spec.auto = true`, `Idempotency-Key = auto-compare:<configVersionId>:<evaluationSetId>`(중복 실행 방지; 같은 버전·같은 세트는 1회)
- 비교 대상: 새 버전 + **같은 `modelKey`의 현재 활성 버전**(자동 포함 규칙 그대로, 9.4; [확정 11/28 — 구현 전] 같은 틀의 활성 버전). 그 종류의 활성이 없으면 새 버전만(추천 없음 `active_missing`, 결과 표는 제공). 다른 종류의 활성 버전은 자동 비교에 넣지 않음(사람이 수동 비교로 섞을 수 있음). [확정 11/28 — 구현 전] 새 버전이 시계열(`frame=trend`)이면 자동 비교를 접수하지 않고 `latestComparison: {auto: true, status: "skipped", reason: "comparison_frame_unsupported:trend"}`로 남긴다("두 틀 단위 비교" 절)
- 기본 평가 세트 선택 순서(같은 `modelKey` 계열을 같은 세트로 이어 보도록 조정): ① 학습 요청의 `evaluationSetId` ② source의 기본 세트(`ops_sources` 설정 가칭 `default_evaluation_set_id`, 관리자가 세트 목록에서 [기본으로 지정]) ③ **같은 `modelKey` 활성 버전의 최근 비교(`latestComparison`)가 쓴 세트**(`status=ready`; [확정 11/28 — 구현 전] 같은 **틀**의 활성 버전) ④ 같은 snapshot·`purpose=validation`·`status=ready`인 가장 최근 세트 ⑤ 없으면 **생략** + `latestComparison: {auto: true, status: "skipped", reason: "no_default_evaluation_set"}` (세트를 자동 생성하지 않음 — 합성 생성은 사람의 선택)
- 겹침: 새 버전의 학습 train이 세트 행과 겹치면 그 항목만 `training_evaluation_overlap`(현행 규칙). 세트 ④ 선택 시 같은 snapshot이면 분할이 서로소라 구조적으로 안 겹침(10/28 5.4); ③은 다른 snapshot일 수 있어 겹침 검사가 실제로 걸릴 수 있음
- 표시: 모델 버전 목록 `latestComparison.auto`, 작업 목록 `kind=compare`·`auto` 필터. 완료 알림·배지는 WebUI(`notifications.md`) — 자동 교체는 여전히 없음, 추천 계산은 수동 비교와 동일
- 실패: 접수 실패는 생성 결과에 영향 없음(`failed_to_enqueue` 표시, 사람이 [+ 새 비교 평가]로 재시도). 실행 실패는 일반 compare와 동일
- 수동 경로 [+ 새 비교 평가]는 그대로 유지 [확정 10/21]

## 확정 요약·남은 의존

- 확정(11/02): 비교·추천은 모델 버전 단위, 룰 세트 리비전 고정·결과 기록, 자동 비교 평가 신설(세부는 제안), 9.4 교체 추천은 같은 종류(modelKey)끼리
- 확정(사용자 11/28, 이상 ML 두 틀 — 구현 전): 비교·추천 단위 = 틀, 같은 틀 안 다른 알고리즘 비교 허용, `comparison_frame_mixed`, 추천 틀마다 0..1건, stale = 그 틀의 활성 변경, 자동 비교 상대 = 같은 틀의 활성 버전("두 틀 단위 비교" 절)
- 확정(사용자 11/02 Q-M1 귀결, [model-version.md](model-version.md)): 기준선 `baselines[]`(modelKey별)·`replacementRecommendations[]`·`items[].modelKey`·stale 기준 활성 집합 리비전·정책 리비전 고정·자동 비교 상대 = 같은 modelKey 활성·세트 선택 ③ 추가
- 결정 질문: Q-E1 룰·정책 리비전 변경 시 추천 stale 처리(제안: stale 아님, 안내만) / Q-E2 기본 세트 선택 순서 ②③④·세트 없을 때 생략 / Q-E3 자동 접수 멱등키 형식 / **Q-E4 확정(Detector 11/02)**: 추천 근거는 모델 단위 지표만(composite는 참고), stale 범위 = 같은 `modelKey` 활성 변경 + 평가 세트/데이터 변경(다른 `modelKey` 변경은 stale 아님) / **Q-E5** `replacementRecommendations[]` 배열(modelKey별) vs 단일 객체 + `modelKey` 필터(제안: 배열 — 한 작업에 종류가 섞일 수 있음) / **Q-E6 확정(Detector 11/02)**: 비교 항목은 모델 버전 1개(n_ml = 1)인데 접수 시 고정한 운영 설정이 `k.ml ≥ 2`면 Detector 규칙(Q-M8, k > n은 fail-closed)대로는 `composite`를 계산할 수 없음 → **(ii) 채택**: 그 항목의 `composite`를 생략하고 사유 코드 `composite_unavailable:policy_k_exceeds_single_model` 기재(`composite`는 참고 표시라 추천 판단 영향 없음, Q-M8 "k 의미를 조용히 바꾸지 않음"과 일관). (i) 비교 계산에서만 `k.ml`=1 고정 + `policyAdjusted: true` 표시는 **대안으로 강등**(예시 JSON에 키 추가 없음). U4 적용 상태(정책 저장 시 k 모두 1, #92 확정 11/03)에서는 `k.ml ≥ 2`가 저장되지 않아 이 분기는 발동하지 않음(U4 완화 시 규칙)
- 확정(10/21, 설계 방향 4.4~4.7절): Q-C 세트 생성 기준 A·합성 없는 세트 허용(N5) / Q-E 기술 무결성 gate + 세트 비교 + 사람 수락, 자동 교체 금지 / Q-F 겹침 항목 failed / Q-L 모델 버전 ≤8·세트 불변 / N5 활성 없음 비교 허용·prepared 금지 / N6 `run_evaluations` UNIQUE 완화 / N7 kind·경로 이름 / N15 `comparison-methods-v1` / Detector Q7 C 병기 / 교체 추천 규칙 R1~R17(`replacement-recommendation-v1`)
- 남은 의존(결정 아님): Detector 조합 순수 함수·evidence v4 계약(`composite`·`categoryResults`·`methodResults` 최종 필드), v2 `detectionPolicy` 필드 세부(Detector 계약 Issue). 마이그레이션 DDL 문구는 PostgreSQL 세션
