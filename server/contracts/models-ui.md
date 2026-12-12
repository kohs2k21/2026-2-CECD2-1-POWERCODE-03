Created: 2026-11-05T15:00:00+09:00
Updated: 2026-12-13T18:00:00+09:00
Author: #128 Claude Code(WebUI builder)
Status: current

# 머신러닝 모델 화면·모델 버전 조회 구현 계약

- 범위: `/detection/models`·`/detection/models/:versionId` 관리자 화면(#128, 상위 #101 하위 5). 화면 기준 와이어프레임 #93 `section[data-view="detect-models"]`·`detect-model`. 요청·응답 정본은 [model-version.md](model-version.md) 조회 절, [trainer-service.md](trainer-service.md), [method-catalog.md](method-catalog.md)
- 제외: 활성화·교체·복원(하위 7), 비교 평가 요청(평가 결과 화면 [evaluations-ui.md](evaluations-ui.md)), 입력 변수 AI 추천
- 연결: 조회 `backend/src/services/configurationReadModel.ts`, 거래량 `services/volumeReport.ts`, 카탈로그 `ruleset/methodCatalog.ts`(`contracts/method-catalog.json`을 읽기만 함), 입력 변수 세트 등록 `routes/featureSetRoutes.ts`·`routes/featureSetContract.ts`(`contracts/ml-feature-fields.json`을 읽기만 함), 화면 `frontend/src/features/detection/models/`
- 판단 없음: 화면·API는 조회·요청·표시만 한다. 실행 가능 여부·선정·학습은 카탈로그·Trainer 소관
- 용어: '모델 버전'은 그대로 쓴다. 판정 정책은 화면에 없다

## 화면 구성(위에서 아래)

| 영역 | 내용 |
|---|---|
| 틀 구역 2개 | 행 단위 모델 → 시계열 모델(아래 틀 절). 구역마다 머리(`현재 운영: <알고리즘> · <버전>` 또는 `현재 운영: 없음`, `알고리즘 n개 · 학습 가능 m개 · <이름>(연구 중)…`, 학습할 수 있는 알고리즘이 없으면 `새 학습 불가 · <이름> <executableReason 코드>`) + 머리 오른쪽 [새 학습] + 그 틀의 버전 목록(높이 고정 자체 스크롤, 운영 중인 버전 맨 위). 열: 버전·모델·상태·운영·입력 변수·학습 파라미터·판정선·최근 평가·생성(`modelSummary`, 값이 없으면 `없음`). 시계열 구역은 입력 변수·학습 파라미터 대신 `살펴볼 시간`(`modelSummary.window.lookbackMinutes` → `<n>분`)·`대상 수`(`window.keyCount` → `<n>개`)(11/30). 파라미터는 고정 값을 뺀 `키=값`, 판정선은 넷째 자리까지(원값은 상세). 예전의 탭(현재 운영 버전/전체 버전)은 없고 현재 운영은 구역 머리 줄이 대신한다. 조회는 두 구역이 같이 쓴다: 현재 운영 = `active=true`, 목록 = 전체 버전 최신순 커서. 다음 쪽 읽기 `더 보기`는 화면에 하나(틀 구역들 아래, 접근 이름 `버전 목록 더 보기`)이고 읽은 쪽은 모든 구역에 함께 반영된다. 목록이 비면 `<틀>의 학습된 버전이 없습니다.`(다음 쪽이 남아 있으면 빈 문구 없이 `더 보기`만). 카탈로그에 없는 키의 버전이 있으면(현재 운영 또는 목록) 틀 구역 아래 `틀 미확인` 묶음(머리 `현재 운영: …|없음`과 그 버전 목록, [새 학습]·알고리즘 줄 없음, 목차 밖)에 둔다 — 어느 구역에도 안 보이는 버전이 없게. [새 학습]은 `?frame=<틀>&step=1#models-train`(목차 `새 학습`과 같은 해시 이동 — 같은 주소를 다시 눌러도, 목차로 다른 영역에 갔다 와도 새 학습 영역으로 간다). 룰 전용 구성(`modelKey` null)은 모델 버전이 아니라 표시하지 않는다. 카탈로그 조회 실패면 틀을 정할 수 없어 머리·목록을 그리지 않고 실패를 그대로 보인다 |
| 새 학습 | 같은 화면 아래, 머리글 버튼 없음. 틀은 주소 `frame`(틀 구역의 [새 학습], 없으면 행 단위 모델). 영역 첫 줄 `학습할 틀: <틀> · <틀 설명> · <다른 틀>로 바꾸기`(링크, 다른 주소값 유지). 그 틀에 학습할 수 있는 알고리즘이 없으면 단계 대신 `<틀>은 지금 학습할 수 없습니다 · …` + 알고리즘마다 `<이름> · <executableReason 코드>`. `step=1|2|3`(이전·다음과 단계 표시는 Link push. 단계 표시는 갈 수 있는 단계만 링크이고 앞 단계가 끝나지 않은 단계는 비활성, 다른 주소값은 유지). 앞 단계가 끝나지 않은 주소는 가까운 유효 단계로 replace. `step`이 주소에 있으면 영역으로 스크롤. 시계열 틀은 단계가 `기간 → 살펴볼 시간 길이 → 확인·요청`(아래 "시계열 학습" 절) |
| 학습 작업 | 접수되면 주소에 `job=<작업 ID>`를 두고 영역 맨 위에 상태를 표시(새로고침해도 이어짐). 대기·실행 중만 5초 조회 |
| 버전 상세 | 모델·상태·운영·방법 버전·학습 작업 / 학습 기간·건수·선정 정책·제외 구간 / 입력 변수 / 학습 파라미터 / 산출물(파일 ID·hash·판정선 — 값 다음에 학습 점수 `p95`·`p99`를 나란히, 그 밖의 기록은 키 그대로) / 평가 이력(이 버전이 들어간 비교 평가, [evaluations-ui.md](evaluations-ui.md) 화면 절). 머리 오른쪽 `이 버전으로 교체`(운영 설정 하위 7): 실행 가능·운영 중 아님·`applicationEligibility.eligible`일 때만 눌리고 모델 교체 2단계로 간다([operations-ui.md](operations-ui.md) 운영 설정·모델 교체 절). 그 옆 `+ 새 비교 평가`(와이어프레임 문구): 실행 가능·운영 중 아님일 때만 눌리고 평가 결과 새 비교 평가 1단계(`/detection/evaluations?step=1`)로 가며 이 버전을 비교 모델로 미리 고른다(모델 교체 화면과 같은 state `compareVersionId` → 비교 평가 초안, 세트가 없으면 세트 양식을 연다 — [evaluations-ui.md](evaluations-ui.md) 모델 교체 2단계 줄과 같은 흐름). 시계열 버전(카탈로그 틀 `trend`)은 `입력 변수` 카드 대신 `살펴볼 시간 창`(`modelSummary.window`의 살펴볼 시간 길이·칸 크기·대상 수 + 방법 목록 `inputRequirements.window`의 정해진 값)·`학습 평가`(`latestEvaluation`의 `populationCount`·`scoredCount`·`unavailableCount` → `대상 분 수`·`판정한 분 수`·`판정 실패 수`, 그리고 `운영 적용` = `가능` 또는 `applicationEligibility.reason` 코드), 평가 이력 카드 없음. `+ 새 비교 평가`는 비활성이고 옆에 `시계열 버전은 비교 평가를 하지 않습니다`(툴팁 = `latestComparison.reason`, 예 `comparison_frame_unsupported:trend`) |

- 화면 머리글에는 '새 학습' 버튼, 교체·비교 평가 버튼 없음(새 학습은 각 틀 구역 머리의 [새 학습])(버전 상세 머리의 `이 버전으로 교체`·`+ 새 비교 평가`는 위 표 버전 상세 줄)

## 틀(행 단위 모델 / 시계열 모델)

- 사용자 결정(11/28): 이상 탐지 ML의 기본 구조는 행 단위 모델 1개 + 시계열 모델 1개. 이 화면은 두 틀을 구역으로 나눠 보인다. 운영(활성 집합)은 틀당 1개 — 규칙은 [model-version.md](model-version.md) "두 틀 — 활성 집합 규칙" 절, 운영 설정·모델 교체 화면은 [operations-ui.md](operations-ui.md)
- 틀 판단: 방법 카탈로그(v3) 방법 항목의 `frame`(`row` = 행 단위 모델, `trend` = 시계열 모델)만. `frame`이 없는 방법은 틀 미확인으로 두고 `inputRequirements.unit` 등 다른 값으로 짐작하지 않는다. `executable.window`는 예전 시간창 경로 표시용이라 쓰지 않는다. 버전의 틀은 그 버전 `modelKey`의 카탈로그 방법 틀, 카탈로그에 없는 키는 어느 구역에도 넣지 않는다
- 학습 가능 판단: 방법 하나가 학습 가능한가를 화면 공용 함수 하나(`modelFrames.ts` `methodTrainable` — 그 방법 틀의 실행 표시: 행 단위 `executable.process`, 시계열 `executable.trend`)로 정하고, 구역의 `학습 가능 m개`·[새 학습]·틀 학습 가능(`frameTrainable` = 그 틀에 학습 가능한 방법이 있는가)·3단계 선택 가능·기본 선택이 모두 이것을 쓴다. 학습 불가 사유는 시계열 방법이면 `executableReason.trend`, 없으면 `executableReason.process`, 그것도 없으면 상태. 지금 카탈로그의 시계열 틀은 `ml:trend-iforest`(학습 가능)·`ml:eif`(연구 중)
- 틀 이름: 카탈로그 `frames.<frame>.displayName`(지금 `행 단위 모델`·`시계열 모델`). 카탈로그를 읽지 않는 자리(목차·판정 분석·운영 현황 위젯)와 카탈로그에 이름이 없을 때는 화면 한 곳(`modelFrames.ts`)의 같은 기본 이름. 그 밖의 틀 문구도 그 파일에 둔다
- 틀별 추천(`frames.<frame>.recommendedMethodId`): null이면 아무것도 표시하지 않는다(추천 배지를 만들지 않음). 값이 있을 때의 표시는 후속
- 추천 표시(배지 `추천`)는 카탈로그에 추천 정보가 생긴 뒤에 둔다(지금은 없음)
- 학습 요청 본문: 행 단위는 그대로(`modelKey`만 보낸다 — 틀은 카탈로그로 정해진다). 시계열은 아래 "시계열 학습" 절

## 시계열 학습(11/30, 사용자 승인 시안)

- 단계: `기간`(행 단위와 같은 1단계 — 학습 기간·제외 구간) → `살펴볼 시간 길이` → `확인·요청`. 입력 변수(피처셋) 단계와 모델·파라미터 입력은 없다. 기간이 정해지면 3단계까지 갈 수 있다(2단계에 기본값이 있음)
- 값의 출처: 고를 수 있는 시간 길이·기본값·정해진 값(묶는 기준 `groupBy`, 칸 크기 `binMinutes`, 늦게 온 기록 기다림 `allowedLatenessSec`, 보는 값 `inputRequirements.fields`)은 방법 목록 그 방법의 `inputRequirements.window`·`fields`에서만 읽는다(화면에 숫자를 두지 않음). 창 규격이 없거나 모자라면 `방법 목록에 창 규격이 없어 시계열 학습을 열 수 없습니다`를 보이고 단계를 열지 않는다
- 2단계: 허용 시간 길이마다 선택지 하나(기본값에 `기본` 배지) + 점선 상자 `정해진 값`(읽기 전용 값 목록). 3단계: 기간·살펴볼 시간 길이·모델(`<표시 이름> · <methodId>`)·학습 파라미터(`기본값 그대로` + 카탈로그 `defaults`, 읽기 전용) + 정해진 값 + 준비 검사(기간·제외 구간 지원·실행 가능한 모델)
- 요청: `POST /api/jobs` `{kind:"train", sourceId, from, until, modelKey, windowSpec:{lookbackMinutes}, timeBasis?, excludedIntervals?}` — `featureSetId`·`parameters`를 보내지 않는다(서버가 카탈로그 기본값으로 채움, [model-version.md](model-version.md) "시계열 모델" 절). 고르지 않았으면 카탈로그 기본값을 보낸다. 서버 거절(400 `invalid_job_request`, 422 `method_not_executable:<methodId>` 등)과 학습 작업 표시는 행 단위와 같다(코드 그대로)
- 초안: 행 단위와 같은 새 학습 초안 하나에 `lookbackMinutes`(고르지 않으면 없음)를 더한다. 행 단위 요청·초안 지문은 바뀌지 않는다
- 화면 문구는 한 파일(`features/trend/trendLabels.ts`)에 둔다. 모델에 딸린 값(알고리즘 이름·설명·사유 코드)은 서버 값

## 와이어프레임에서 뺀 항목

| 위치 | 항목 | 이유 |
|---|---|---|
| 1단계 | 데이터셋 이름·업무 범위 | 학습 요청에 대응하는 키가 없음 |
| 1단계 | 출처 선택 | 고객사 하나당 시스템 하나(사용자 11/05). 첫 출처를 쓴다 |
| 2단계 | 입력 변수 검색·필터·상세·원본·파생·전처리 열 | 고를 수 있는 필드가 6개(`ml-feature-fields-v1`)라 검색·필터를 두지 않는다. 필드 참고(`note`, 결측 행 학습 제외)는 화면 문구 승인 전이라 표시하지 않는다 |
| 2단계 | 분석 단위 선택·집계 간격 | 학습은 PROCESS만 지원. 표시만 한다 |
| 2단계 | AI 추천 | #128 범위 밖 |
| 3단계 | 버전 이름·전처리 선택 | 학습 요청에 키가 없음 |
| 3단계 | 다른 모델 파라미터 목록 | 선택한 모델만 표시(사용자 11/05) |
| 상세 | 자동 비교 평가 | 자동 비교 작업 접수 경로(queues.md 자동 비교 평가)가 없다 |

## 새 학습 단계

1. **기간**: 조회 시작·종료(최대 366일, 한국 시각 날짜) → `조회` → 거래량 막대. 단위는 표시 범위로 정한다(100일 초과 월, 3일 초과 일, 4시간 초과 시간, 그 이하 분, 최소 30분). 휠 확대·축소, Shift+휠·가로 스크롤 이동, `전체 보기`. 표시 범위가 멈추면 그 단위로 재조회한다. 제외 구간은 드래그, 막대 두 번 클릭, `제외 구간 정확히 입력`이 같은 목록을 쓴다. 겹치거나 맞닿으면 합치고 최대 32개. 목록에서 눌러 입력칸으로 수정, 삭제
2. **입력 변수**: 학습 요청이 `featureSetId` 하나를 받으므로 세트 하나를 고른다. 위 `입력 변수 선택` 표는 필드 목록(`GET /api/jobs/feature-sets/fields`, 열: 선택·변수명·키·단위)이고, `전체 선택`·`전체 해제`·`선택 변수 N개`, `선택한 변수로 세트 등록`으로 `POST /api/jobs/feature-sets`를 보낸다(필드는 목록 순서). 응답을 받으면 세트 목록을 다시 읽고 받은 `id`를 고른다(`새 세트 <id 8자리> 선택`, 재사용이면 `같은 조합의 기존 세트 <id 8자리> 선택`). 실패는 `세트 등록 실패 · <code>`이고 선택은 바뀌지 않는다. 아래 `입력 변수 세트` 표는 등록된 세트(`GET /api/jobs/feature-sets`)이고 거기서 바로 골라도 된다. `supported=false`는 선택 불가, `reason` 코드를 그대로 표시
3. **모델·파라미터**: `methodCatalog.methods[]` 중 그 틀의 것만 표시(틀 절), `executable.process=false`는 선택 불가. 파라미터 표는 선택한 모델만 `parameterSchema`·`defaults`로 만든다(`const`는 고정, 범위는 minimum·maximum, 사용자 11/05). `enum`은 목록에서 고른다 — 행 IF `판정선 기준`은 `학습 내부 P99`(기본)·`하루 경보 예산`이고, `하루 경보 예산`을 고를 때만 `parameterSchema.allOf` 조건부 키 `alertBudgetPerDay`(기본 24, 1~1440) 입력칸이 생긴다(12/13). 입력값은 모델별로 따로 보관하고 요청에는 선택한 모델의 값만 보낸다. 이름·뜻·모델 설명은 카탈로그에 없어 와이어프레임 값을 화면 표로 둔다(없는 키는 키 그대로). `준비 검사`: 기간·입력 변수·`inputRequirements.maxFeatures`·파라미터 범위·제외 구간 지원 여부(`capabilities.training.excludedIntervals`, 미지원이면 서버 코드 그대로 `확인 필요 · 제외 구간: config_schema_not_supported_yet`), 위반이면 `학습 요청` 비활성

- 요약의 `학습에 쓰는 건수`는 거래량 집계의 구간 밖 상태 S 건수이고 train 분할은 그중 약 70%다(trainer-service.md 선정 정책 v2의 사전 미리보기). 정확한 검사는 접수·실행 시. 제외 구간이 있는데 미지원이면 건수 대신 같은 코드를 표시한다. 구간 건수를 모르면(조회 중·실패) `제외`·`학습에 쓰는 건수`는 `—`다
- 초안: `draftStore`(경로별). 접수한 작업 ID와 함께 작업 성공 전까지 보관한다(나갔다 돌아오면 초안과 작업 상태가 이어진다). 앱 안 이동 확인은 접수 뒤 고친 내용이 있을 때만 뜬다(접수한 내용 그대로면 값이 보관되어 잃지 않는다). 새로고침·창 닫기·로그아웃은 메모리 초안이 사라지므로 기존 확인이 그대로 뜬다. 성공하면 접수한 내용 그대로인 초안은 비우고, 접수 뒤 고친 초안은 남기며, 결과 표시는 주소 `job`으로 남긴다. 실패면 같은 초안으로 다시 요청할 수 있다
- 표시할 작업: 초안의 작업이 주소 `job`보다 먼저다(브라우저 뒤로 가기로 옛 주소가 돌아와도 진행 중인 작업을 놓치지 않는다). 초안에 작업이 있으면 공유받은 `job` 주소도 초안의 작업으로 표시한다
- 요청 응답 전에 화면을 떠나면 끌고 오지 않는다. 주소의 `job`은 초안의 작업을 따라 지금 보이는 화면이 옮긴다(옛 `job` 주소로 돌아와도 초안의 작업으로 바뀐다)
- 요청 막음: 작업이 대기·실행 중이거나 상태를 알 수 없으면(조회 전·조회 실패) `학습 요청` 비활성. 없는 작업(404)·잘못된 ID(400)는 막지 않는다
- 초안의 저장소는 `draftStore` 하나다(화면 인스턴스가 따로 들지 않는다). 응답이 어느 인스턴스에 오든 지금 보이는 화면에 바로 반영된다
- 멱등키: `job-idempotency`로 만들어 초안(`requestKey`)에 둔다. 같은 내용은 같은 키이고, 응답을 받아도 지우지 않는다. 그래서 응답을 놓친 화면이 다시 눌러도 서버가 같은 작업을 돌려준다. 새 키는 초안의 작업(그 키로 접수한 작업)이 실패 확정이거나 내용이 바뀐 경우이고, 주소에만 있는 옛 작업의 실패는 판단에 쓰지 않는다. 화면이 초안의 작업 성공을 보면 그 작업을 접수한 키만 지운다. 끝난 작업의 키는 남을 수 있고(새로고침 등으로 초안이 없을 때), 다음 같은 내용 요청의 재전송에서 교체된다. 키를 내용으로 찾아 지우지 않는다(같은 내용의 새 요청 키까지 지워 중복 학습이 된다)
- 같은 키로 끝난 작업이 돌아오는 경우: `POST /api/jobs`는 같은 키면 끝난 작업도 200으로 돌려준다. 접수 응답이 이미 `succeeded`면 새 학습이 아니므로 그 키를 버리고 새 키로 한 번만 다시 보낸다(안내 문구 없음). 따라서 서버가 접수했는데 응답을 잃은 사이 작업이 성공까지 끝나면 같은 내용이 한 번 더 실행될 수 있다
- 요청 실패 코드는 초안에 둔다(응답을 받은 화면과 지금 화면이 달라도 표시). 다시 요청하면 지운다
- 응답은 `requestKey`가 같은 초안에만 적는다. 버린 초안이나 그 뒤 새로 쓴 초안에는 적히지 않는다

## 학습 요청 본문 — 모델 버전(v3) 학습

```json
{"kind": "train", "sourceId": "<첫 출처>", "from": "<UTC>", "until": "<UTC>", "featureSetId": "<세트>", "modelKey": "iforest",
 "parameters": {"n_estimators": 256, "max_samples": 512, "random_state": 42},
 "excludedIntervals": [{"from": "<UTC>", "until": "<UTC>"}]}
```

- 화면은 모델 버전(v3) 학습 요청만 보낸다([model-version.md](model-version.md) 생성 경로 (A)). `modelKey`가 v3 키라 항상 v3로 접수되고, 성공 결과는 schemaVersion 3 구성(= 모델 버전)이다(`features/detection/models/trainDraft.ts` `trainRequest`)
- `modelKey`: 선택한 모델(`methodId`의 접두 뒤). `parameters`: 조정 가능한 키만 보낸다(고르는 값은 문자열, 나머지는 숫자). 고정 값·조건이 맞지 않는 조건부 키는 보내지 않고 워커가 기본값으로 채운다
- `detectionPolicy`·`ruleVersionIds`: 보내지 않는다. 종합 판정 정책은 운영 설정 전역 값, 룰은 룰 세트가 판정 시점에 적용한다(화면에 없음, 사용자 11/02)
- `timeBasis`: `capabilities.snapshot.timeBasis`가 `persisted_at`이면 키 생략, 다른 값이면 그 값을 보낸다
- `excludedIntervals`: 구간이 있을 때만 UTC `{from, until}`로 보낸다. `reasonCode`·`note`는 화면 입력이 없어 보내지 않고 서버가 `other`·`null`로 싣는다. `capabilities.training.excludedIntervals=true`(`trainerContract.ts` `TRAINING_EXCLUSION_SUPPORTED`)이고, API는 형식 검사(400 `excluded_interval_out_of_range`·`excluded_interval_overlap`·`invalid_job_request`, [trainer-service.md](trainer-service.md) `excludedIntervals` 행) 뒤 접수하며, 워커가 선정 정책 v2로 적용한다(trainer-service.md 선정 정책 v2 절). 값이 false로 돌아가면 접수는 422 `config_schema_not_supported_yet`, 화면은 준비 검사에서 막는다
- API 판별(`backend/src/routes/jobRoutes.ts`): 기간 지정 train에 `modelKey`·`parameters`·`excludedIntervals`·`timeBasis` 중 하나라도 있으면 v3 요청이다. 여기에 `detectionPolicy`가 있으면 400 `invalid_detection_policy`, `ruleVersionIds`가 있으면 400 `invalid_job_request`. v3 키가 없는 요청은 지금처럼 `detectionPolicy` 필수(없으면 400 `detection_policy_required`)이고 v1·v2 구성 경로로 간다. v3 요청의 `input_spec`에는 `modelKey`를 항상 싣는다(생략이면 `iforest` — `timeBasis=persisted_at`·`parameters: null`은 남기지 않으므로 워커가 v3로 판별할 키를 남긴다). `evaluationSetId`는 아직 접수하지 않는다(400 `invalid_job_request`)

## 학습 결과 표시

- 버전 상세 `학습 기간` 카드: `제외 구간 N구간`은 `trainingSelection.excludedIntervalCount`, 구간 목록은 `models[].trainingSettings.excludedIntervals`(시각 ~ 시각 · 메모). `선정 정책`은 `trainingSelection.policyVersion` 그대로(구간 키가 있던 학습은 `train-success-excluded-v2`)
- `excludedByIntervalCount`·`excludedTimeUnknownCount`·`excludedIntervalsHash` 등 선정 정책 v2의 다른 필드는 표시 자리·문구가 없어 표시하지 않는다(응답에는 있음)
- 학습 작업 실패 `train_rows_insufficient_after_exclusion`(구간을 뺀 뒤 학습 행이 `minTrainRows` 미만)은 다른 실패와 같이 `실패 · <코드>`로 보인다. 실패 요약의 `trainingSelection`은 표시하지 않는다

## 지금 서버가 지원하지 않는 것

| 항목 | 현재 동작 | 풀리는 조건 |
|---|---|---|
| 학습 기간 ESB 시각 기준 | Trainer 스냅샷은 `persisted_at`만 지원(`capabilities.snapshot.timeBasis`). `timeBasis=esb_occurred_at`은 422 `config_schema_not_supported_yet`. 화면 거래량 그래프는 학습이 실제로 쓰는 기준으로 조회·표시한다(`거래량 · 저장 시각 기준`). 값이 `esb_occurred_at`로 바뀌면 그래프 문구·조회·요청이 함께 바뀌고 `timeBasis`가 `input_spec`에 실린다 | Trainer `timeBasis` 지원 뒤 `snapshot.timeBasis` |
| 버전 이름 | 학습 요청에 이름 키가 없어 입력칸을 두지 않는다. 목록은 ID 앞 8자리 + `displayName`(있을 때) | 요청 계약 |

## 입력 변수 세트 등록 API

규칙(정의·정규 JSON·hash·lock·재사용·버전 번호·고정 열 값·검사 순서)은 Trainer가 정한 [trainer-service.md](trainer-service.md) "입력 변수 세트 등록 규칙(operator_defined)"과 시험 벡터 [feature-set-hash-vectors.json](feature-set-hash-vectors.json)이 정본이다. 여기는 API 모양과 API가 정한 값만 둔다.

- `GET /api/jobs/feature-sets/fields`(로그인): `{version, maxFields, fields: [{key, displayName, unit, note}]}`. [ml-feature-fields.json](ml-feature-fields.json)에서 식을 뺀 값이고 순서도 같다. `displayName`·`unit`은 방법 카탈로그 `softRuleFields`와 같은 값이다(시험이 대조). 파일이 없거나 형식이 다르거나 식이 train 접수 검사를 통과하지 못하면 API가 시작하지 않는다
- `POST /api/jobs/feature-sets {"fields": ["<key>", ...]}`(관리자): 새 세트 201, 같은 hash 세트가 있으면 200. 응답 `{id, contentHash, featureNames, reused}`(`featureNames` = 목록 순서로 정렬한 키)
- 거절: 비관리자 403 `admin_required` → 본문이 객체가 아니거나 `fields` 밖 키 400 `invalid_job_request` → ① 400 `invalid_feature_count`(`fields` 없음 포함) → ② 422 `unknown_feature_field` → ③ 400 `duplicate_feature_field`. 개수·중복은 형식 오류라 400, 목록 밖 키는 지원하지 않는 값이라 422(`POST /api/jobs` `unsupported_model`과 같은 기준). 저장소 오류 503 `job_storage_unavailable`
- 저장: 한 거래에서 `pg_advisory_xact_lock(81732,1)` → 같은 hash 세트(가장 이른 `created_at`) 재사용 → 없으면 세트·변수 버전·멤버 INSERT. `created_by_actor_id`는 요청 관리자 ID. API 역할은 세 표에 SELECT·INSERT만 쓴다(`infra/scripts/database-roles.sql`)
- 학습 기간·출처와 무관한 전역 카탈로그 등록이다(`GET /api/jobs/feature-sets`의 `scope=global_registered_catalog`와 같다)

## 후속

- 제외 구간 건수 기준: 구간 비교는 학습 `timeBasis`와 같은 시각 열이다(trainer-service.md `excludedIntervals`, 11/15 사용자 결정 — 이전의 '항상 ESB 시각'을 대체). 화면의 구간별 건수도 그래프와 같은 `timeBasis`로 조회하므로 학습과 같은 기준이다(현행 `persisted_at`). `esb_occurred_at` 지원 뒤에는 학습·구간·건수가 함께 그 열로 바뀐다

## 구현에서 정한 값(계약에 코드가 없는 곳)

- 입력 변수 세트 등록: 위 절의 상태 코드(201·200·400·422·403·503)와 `invalid_job_request`(본문 모양) 검사

| 경우 | 값 |
|---|---|
| `GET /api/configurations` 알 수 없는 쿼리 | 400 `unknown_configuration_filter` |
| 달력에 없는 커서 시각 | 400 `invalid_cursor` |
| 형식 오류 | 400 `invalid_source_id`·`invalid_limit`·`invalid_cursor`·`invalid_created_from`·`invalid_model_key`·`invalid_executable`·`invalid_active` |
| 기본 `limit` | 50 |
| `GET /api/pipeline/reports/volume` 형식 오류 | 400 `unknown_report_filter`·`invalid_sourceId`·`invalid_report_period`·`invalid_report_bucket`·`invalid_report_time_basis`·`invalid_report_timezone`. `bucket`·`timeBasis` 필수, `timezone` 기본 `Asia/Seoul`, 없는 원천 404 `source_not_found`, 관리자 전용. 10초 초과는 503 `pipeline_storage_unavailable`(부분 결과 없음) |
| 일광절약 시간대 | 버킷은 실제 시각 축으로 만든다. 전환일 시간 버킷은 23·25개이고 겹치는 시각은 서로 다른 버킷이다 |
| ESB 기준에서 시각 없는 행 | 저장 시각이 기간 안이면 `timeUnknownCount`로만 센다 |
| `statusCounts.other` | S·F·P·N 외 전부(Z·H·미정 포함) |
| `active`·`activeSince` | 활성 집합의 값만(`activeSince` = 포함된 리비전·시각). 활성 집합 저장 경로(하위 7) 구현 뒤에는 v1·v2 운영의 `ops_system_state.active_config_version_id`를 운영 중으로 보지 않는다(교체·복원 기준과 같게) |
| `latestComparison` | 그 버전이 작업 입력 `configVersionIds`(기준 운영 버전 포함)에 있는 가장 최근(접수순) 비교 작업, 없으면 null. `status`·`completedAt`은 `GET /api/comparisons`와 같은 규칙(묶음이 있으면 그 상태·완료 시각, 없으면 작업 상태·종료 시각). `auto` = 작업 멱등키가 `auto-compare:`로 시작(queues.md 자동 비교 평가 키 형식, 지금은 그 경로가 없어 항상 false). `recommendation` = 저장된 `replacementRecommendations` 중 이 버전 `modelKey` 항목 + 조회 때 파생한 `state`, 추천이 없으면(v1 `not_implemented_v1`) null. 화면은 아직 쓰지 않는다 |
| 카탈로그에 없는 모델 키 | `status: "unknown"`, `executable` 전부 false, `executableReason: "method_not_in_catalog"` |
| 모델 없는 구성 | `modelKey` null, `executable` false |
| `method_not_executable` 판단 | 카탈로그 `executable.process`(워커는 어댑터 존재까지 본다. 카탈로그 시험이 둘을 맞춘다) |
| prepared 학습 | 모델은 IF 고정, 그 외 키는 카탈로그 검증 뒤 422 `unsupported_model` |
