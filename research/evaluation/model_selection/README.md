# ML 모델 선정·RQ1~5 평가 틀 (model_selection)

- 목적: 행 단위 틀·시계열 틀 후보 모델을 같은 자료·같은 채점 규칙으로 비교하는 평가 틀. 모델 어댑터는 `models.py`(모델 하나 = 맨 아래 `register` 한 줄), 실행기는 `run_eval.py`, 모으기는 `aggregate.py`
- 운영 코드와의 관계: `server/`는 이 폴더를 import하지 않음. 이 폴더는 `server/worker`의 순수 함수(`trend_aggregation`, `feature_fit`, `trainer/synthetic_adbench`, `trainer/synthetic_generation`)를 import해 같은 규칙을 씀
- 고객 자료 경로·분할 날짜는 코드·이 문서에 두지 않음. 명령행 `--process`, `--transaction`, `--splits`로 넘기고 분할 파일은 Git 밖에 둠

## 두 실행 환경

| 환경 | 용도 | 구성 |
|---|---|---|
| 주 환경 | 읽기·분할·집계·realize·채점·모델 | Python 3.11, pandas 3, numpy 2, scikit-learn 1.9.1(서버와 같음), torch CPU, pyod, numalogic 0.13.2 `--no-deps`(LSTMAE 모델 클래스만), matplotlib |
| 생성 전용 환경 | Numalogic 주입, ADBench dependency(copulas) | Python 3.11, pandas 2.2, numpy 1.26, scikit-learn 1.5, pyarrow < 21(numpy 1.x 지원판), copulas, numalogic 0.13.2 `--no-deps` |

- 생성 전용 환경이 따로인 이유: Numalogic은 pandas 보기(view)를 제자리에서 고쳐 주입하는데 pandas 3(copy-on-write)에서는 주입이 0건이 됨. copulas VineCopula도 pandas 3에서 실패함
- 두 환경은 파일(parquet·npy)로만 주고받음. 주 환경은 numalogic의 주입기를 쓰지 않음(LSTM AutoEncoder 모델 클래스만 import)

## 실행 순서

1. 측정(집계만): `python -m research.evaluation.model_selection.measure --process <PROCESS.csv> --transaction <TRANSACTION.csv> --splits <splits.json> --output <out.json>`
2. 분할·집계: `data.read_process` → `data.assign_segments` → `windows.aggregate_fast` → `windows.fit_reference`(학습 구간) → `windows.segment_ticks`(튜닝·평가 구간)
3. 사건 계획: `events.plan_events`(점수를 보기 전에 키·위치·유형·난이도 고정). 기본 `balance=cell`: (유형, 난이도) 칸마다 같은 수를 요청, 칸당 최소 `minEventsPerCell`(protocol). 평가 가능 키로 다 못 채운 칸은 채운 수를 `filledPerCell`로 보고
4. 창 목표 만들기: 생성 전용 환경에서 `generators/numalogic_gen.py`(공개 생성기, `--magnitude rescaled|native`) 또는 주 환경의 `generators/local_benchmark.window_event`(교차용 둘째 생성기)
5. 행으로 옮기기: `realize.realize`(건수 증가 = 복제·시각 이동, 감소 = 제거, 처리시간 = END 분 기준으로 고른 행의 배수, 완료 지연, 실패 표시) → `realize.realized_gap`으로 목표와 실제 차이 보고
   - 처리시간: 서버가 처리시간을 END 분에 넣으므로 그 분에 끝나는 행을 늘림. 늘린 END가 그 분을 넘으면 END는 그 분 끝에 두고 START를 앞당김(처리시간·END 분 유지, 도착 분은 바뀔 수 있음 → 건수 차이로 보고)
   - 입력 B는 주입 뒤 행으로 다시 계산(`data.input_b`): 늘린 행 뒤 행의 선행 끝~시작 간격이 바뀜
6. 행 단위 이상: `realize.apply_row_effects`(처리시간 배수, 건수 유실), `generators/adbench.py`(입력 행렬 위 이상 벡터), `local_benchmark.server_profile_inject`(서버 P02·P04). P02 기본은 `variant=relaxed_parent`(서버와 같은 계산식, 부모·의존 행 제약 없이), 서버 원래 방식은 `variant=server`
7. 판정선·채점(본 평가): `evaluate.fit_thresholds`(튜닝 구간 점수로만 판정선) → `evaluate.score_eval`(평가 구간은 고정 판정선으로 채점만). 창 쪽 수집 범위는 주입 전 자료로 계산해 주입 뒤에도 그대로 씀
   - 실제 실패가 낀 창: S가 아닌 행(N·F·P·Z·H)이 걸친 분(시작 분~끝 분, END 없으면 시작 분)이 창 [t−W, t)에 하나라도 드는 (키, tick)은(주입 전 전체 행 사용 — 구간 첫 W분 창에 드는 전날 행 포함) `windows.failure_window_flag`로 표시해 판정선·비주입 경보 수·PR-AUC·경보율에서 뺌(제외 단위 수·그 경보 수는 따로 보고). 외부 자료의 대상 밖 라벨도 같은 `exclude` 인자로 처리
   - 채점 함수: `baselines`(한 줄 규칙, 키별 robust z 최대값) → `metrics`(PR-AUC, 고정 경보율 재현율, F1, 묶음 경보 예산 판정선, 사건 단위 재현율·탐지 지연, 시드 범위)
8. 배선 확인: `python -m research.evaluation.model_selection.pipeline_smoke ... --gen-python <생성 환경 python> --out <runs 폴더>`(모델 없음, 수치는 동작 확인용)
9. 본 평가 실행기: `python -m research.evaluation.model_selection.run_eval --bundle row|window|cross|rq2|speed-row|speed-window|external|rq34|validity --plan main|later --process <PROCESS.csv> --splits <splits.json> --gen-python <생성 환경 python> [--seeds ...] [--models ...] [--inputs A B] [--threads 4] [--inject-only] [--dry-run]`
   - 실행 순서(안마다): ① `--bundle row --inject-only`(시드 5개 주입 묶음만 만듦) → ② `--bundle row`(행 구성) → ③ `--bundle window`(창 구성) → ④ `--bundle speed-row`·`--bundle speed-window`(판정 속도만 따로) → ⑤ `--bundle rq2`·`--bundle cross`(보고). ②·③·④는 한 번에 하나만 돌림: 같이 돌리면 판정 속도 값이 흔들림
   - 보고(`rq2`·`cross`)는 자르지 않고 `runs/report/<안>/<묶음>.json`에 저장, 터미널에는 답 요약만
   - 분할 안(실제 날짜는 Git 밖 `--splits` 파일에만): `main`(기본, 학습·튜닝·평가가 같은 주) | `later`(민감도: 같은 학습, 튜닝은 학습 주의 하루, 평가는 몇 달 뒤). 튜닝 날에 시스템 전체 유입이 0이던 예전 안은 쓰지 않음
   - 날짜 이어 붙이기: 한 구간에 서로 떨어진 날을 넣을 수 있음(분할 파일만 바꿈). 시각은 옮기지 않음 — 날 사이 빈 시간은 읽은 행이 없어 수집 범위 미확인이 되고, 창·채점 단위·주입 사건이 그 시간을 넘지 않음(창이 이음매에 걸리는 학습 날 처음 W분만 빠짐). 날이 한 줄로 이어지지 않는 구간에서는 키마다 tick을 그 키의 활동에 맞춤(`windows.key_tick_ranges`): 읽은 날이 이어진 덩어리마다 키의 첫 활동 분 + W부터 마지막 활동 분 + 1까지만 tick을 둠. 그 덩어리에서 한 번도 돌지 않은 키는 그 날 tick이 없음(없으면 다른 키가 수집 범위를 채워 꺼진 키가 "유입 0 정상"으로 학습·채점됨). 날이 이어진 구간(`main`·`later` 등)은 아무 것도 바뀌지 않음. 남는 한계: 처리시간 수준이 다른 시기를 한 구간에 섞으면 키별 기준(창 기준표·행 입력 B·주입 크기 `placing_segment`)이 두 수준의 섞임으로 맞춰짐 — 튜닝·평가 구간에 다른 시기를 섞으면 주입 크기의 σ가 커짐 이어 붙인 구간에서는 키마다 마지막 활동 뒤 W분의 틱이 빠지므로, 덩어리 끝에서 키가 멈춘 부분이나 그 가까이 놓인 사건은 채점 틱 일부가 빠진다.
   - 구성 하나 = (틀, 분할 안, 입력 A/B 또는 창, 모델, 설정 후보, 시드). 학습 구간으로 맞추고, 튜닝 구간 점수로만 판정선(하루 묶음 경보 6·12·18·24·36·48건 + 비주입 1% 상한, 그리고 고정 1% 경보율), 평가 구간은 채점만
   - 결과: `runs/<bundle>/<안>/<구성>.json`(칸별 PR-AUC·단위 재현율·사건 재현율·실패 창 닿은 사건 뺀 재현율·지연·F1, 판정선, 평가 구간 비주입 경보, 시간·최대 메모리, 시드·패키지 판·커밋·protocol 판), `.eval_events.parquet`·`.tune_events.parquet`(사건별 판정선마다 잡음 여부), `.tune_ticks.parquet`·`.eval_ticks.parquet`(튜닝·평가 사건마다 [시작+1, 끝+W] 안 tick별 최대 점수 — 설정 선택·RQ2 예산 나눔·RQ5·다른 판정선을 나중에 다시 계산)
   - 이어 하기: 끝난 구성(`status: ok`)은 건너뜀. 실패한 구성은 `.failed.json`으로 남기고 다음으로 넘어가며, 다음 실행에서 다시 시도(성공하면 `.failed.json` 지움). 주입 묶음도 실패한 묶음은 다음 실행에서 다시 만들되 최대 3번(`maxBatchAttempts`). 칸 상태(manifest `cells`): `filled`(이미 30건 — 보충 묶음 등 실패는 기록만, 다시 만들지 않음) | `retry`(모자라고 다시 해 볼 묶음이 있음 → 그 칸을 채점하는 구성은 `status: incomplete`·`missingCells`로 저장하고 다음 실행에서 다시 채점) | `missing`(모든 시도를 씀 → 빠진 칸으로 확정, 구성은 `missingCellsFinal`에 적고 끝남) | `short`(실패 없이 모자람, `belowMinEvents`로 보임). 모으기는 `incomplete`도 읽되 표에 `status`·`missingCells` 열로 보임
   - 실행 설정(protocol 해시 — `rqRules`는 모으기 규칙이라 뺌, 분할 안 이름과 그 안의 날짜 내용 해시, 자료 파일 이름·크기 해시, 입력, 칸 목록, 건너뛴 칸, 생성기 목록, 키 제한, 대상 키 규칙, 생성 환경 유무; 처리시간 난이도 방식·학습 범위는 protocol 해시에 들어 있음)을 manifest와 결과(`runSettings`)에 남김. 다른 설정으로 만든 캐시·결과를 만나면 건너뛰지 않고 오류로 멈춤(`injection_cache_settings_differ`, 종료 코드 2). Numalogic·dependency 칸이 있는데 생성 환경이 없으면 칸을 빼지 않고 오류
   - 점수는 모두 float32 값(깨끗한 단위·묶음 단위·사건 tick·판정선이 같은 값). 판정선 비교(점수 ≥ 판정선)는 float64로 함: 판정선을 못 잡은 구성의 "아무것도 안 울림" 판정선은 최고 점수 바로 위 float64 값이라, float32로 비교하면 최고 점수 단위가 경보로 세어짐. 깨끗한 단위 점수(튜닝·평가)를 float32로 `<구성>.clean_scores.npz`에 저장(`unitChecksum`으로 단위 순서 확인) — 나중에 판정선을 다시 정할 때 씀
   - 평가 구간 참고 판정선: 평가 구간 깨끗한 단위 점수로 같은 예산 규칙을 다시 맞춘 판정선(`thresholds.evalCalibrated`, 사건 표 `detected_evalBudget<n>`). 평가 정보를 쓰므로 참고값만
   - 판정 속도: 평가 구간 깨끗한 단위 1,000개 묶음 30개(시드로 고름)의 채점 시간 P50·P95(`timing.perBatch1000`, 단위당 P95 µs)
   - `cross`·`rq2`는 저장된 결과로 계산(`aggregate.bundle_report`)
   - `external`: 같은 모델·설정·시드를 외부 자료(FlowBench·IoT-SFC)에 돌림(아래 "외부 자료" 절). `rq34`: 저장된 본 평가 결과·주입 캐시·외부 결과로 RQ3·RQ4 계산 → `runs/report/<안>/rq34.json`
10. 모으기·그림: `aggregate.load` → `choose_settings`(튜닝 사건만으로 설정 선택) → `cell_table`(칸 id별 시드 평균·최소~최대, 30건 미만 표시) → `rq1`·`rq2`·`generator_cross`·`rq5`·`rq3`·`rq4`·`easy_cells`·`recommend`·`speed_table` → `plot_matrix`(유형×난이도 표 그림, matplotlib). 규칙의 수치는 protocol `rqRules`에서 읽음(아래 표)

## 판정 규칙(protocol `rqRules`, 본 평가 전 사용자 확인 필요)

`aggregate.RULES`가 protocol `rqRules`와 같은 이름 목록인지 시험이 확인함.

| 규칙 | 쉬운 말 한 줄 |
|---|---|
| `settingChoice` | 모델마다 설정은 튜닝 구간 사건만 보고 고름(하루 24건 판정선에서 사건 재현율이 가장 높은 것, 같으면 PR-AUC, 그다음 먼저 등록한 설정) |
| `rowMainInput` | 행 틀 결론(RQ1·RQ2·RQ4)은 입력 B로 냄. 입력 A는 따로 민감도로만 보여 줌 |
| `evalBudget` | 튜닝 날과 평가 날의 경보량이 다르므로, RQ1·RQ2·RQ5·추천에 재현율을 두 가지로 냄: (가) 튜닝 판정선 그대로(주 값), (나) 평가 구간 깨끗한 점수로 하루 24건을 다시 맞춘 판정선(참고값, "평가 구간에서 예산을 맞춤" — 평가 정보를 쓰므로 주 값이 아님). 답은 (가)와 (나)가 같을 때만 그대로, 다르면 "두 판정선 불일치"(`partial_budget_disagreement` — RQ 자체의 "일부"와 다른 글자). 터미널 요약에 (가)·(나) 답을 함께 보임. 표마다 구성별 평가 날 비주입 묶음 경보 수/일을 함께 실음 |
| `rq1` | 중간 난이도에서 처리시간 Spike·점진 드리프트·특징 불일치 유형마다, 시드 범위가 안 겹치고 평균 차이가 0.2 이상이면 그 틀이 이김. 자료 없음·쉬운 시험·시드마다 30건 미만인 유형은 판정에서 빼고 판정한 유형 수를 함께 냄. 두 틀이 각자 이기는 유형이 있으면 "예", 한쪽만이면 "일부", 없으면 "아니오", 판정한 유형이 0개면 "판정 불가". (가)·(나) 두 판정선으로 하고 결론이 다르면 "두 판정선 불일치". 두 틀의 무작위 기준선 값을 옆에 둠 |
| `rq2` | 주 생성기(Numalogic·자체) 중간 난이도 주장 칸에서(구조상 못 보는 칸·고정값 칸·쉬운 시험 칸 제외, P02 등은 생성기 교차에서만) 같은 하루 경보 예산(24건)으로 병렬(행 또는 창)이 각 틀 혼자보다 낫나. 행·창·병렬은 같은 칸만 씀. 예산 나눔(25:75·50:50·75:25)은 튜닝 사건으로 고름. 병렬의 시드 최소가 두 틀 혼자의 시드 최대보다 모두 높으면 "예", 자료가 없으면 "판정 불가". (가)·(나) 결론이 다르면 "두 판정선 불일치". "모든 칸" 민감도 보고에는 쓴 칸 목록(`cells`)이 함께 나옴. 유형별 값도 냄. 무작위 기준선끼리 같은 계산. 민감도 = 모든 칸(구조상 칸·고정값 칸 포함, 한 틀만 채점하는 ADBench 칸은 빠짐)과 하루 48건 예산 |
| `rq3` | 유형마다 합성 이상과 실제 이상을 각자 정상 중앙값 기준으로 비교. 통계 4개(중앙값 배수, 정상 p95 넘는 비율, KS+Wasserstein 한 묶음, 값 하나로 가르는 AUC) 중 3개 이상이 맞으면 "비슷함". 배수·비율·AUC는 양쪽 95% 부트스트랩 구간(2.5~97.5백분위)이 겹치면, KS·W는 합성-실제 거리가 둘 다 실제-실제 부트스트랩 거리의 95백분위 이하이면(거리는 한쪽 방향) 맞음. 실제 자료가 없는 유형은 "판단 못 함". 값은 각자 키(또는 워크플로)의 정상 중앙값으로 나눈 뒤 모음, 표본마다 최대 2만 값(시드 고정 추출). 실제 쪽: Spike = IoT-SFC flood·DoS 구간의 5분 유입 수, 고객 자료의 몰림 날(원인 미확인, 따로 표시), 특징 불일치 = FlowBench 라벨 1의 runtime. 유형의 답은 주 출처의 판정(Spike = IoT-SFC, 특징 불일치 = FlowBench). 고객 몰림 날은 참고 출처로 비교값만 싣고 답을 정하지 않음(원인 미확인 표시). 주 출처가 없으면 "판단 못 함"에 참고값만. 고객 몰림 날 키는 그 시간에 1건 이상 들어오고 몰림 배수(구간 안 값의 중앙값)가 정상 중앙값의 2배 이상인 키만(`customerBurstKeyMinMultiple`) |
| `rq4` | (틀, 외부 자료)마다 모델×설정의 합성 PR-AUC 순위와 외부 PR-AUC 순위가 얼마나 같은지(Spearman). 0.6 이상이고 1등 모델 종류가 같으면 "예", 0.3 미만이면 "아니오", 그 사이는 "일부". 유의성은 주장 안 함. 주 값의 합성 쪽은 외부 자료와 짝인 유형의 주장 칸만(FlowBench → 특징 불일치, IoT-SFC 창 → 건수 Spike 두 칸; (행, IoT-SFC)는 처리시간 Spike 칸만 쓰는 참고값으로 주 값·ρ 중앙값에서 뺌), 외부 쪽은 정상 단위로 학습한 결과(`normal_only`)를 모든 모델이 가진 같은 (워크플로, 시드) 묶음으로만 평균(공통 묶음 없음·한쪽 점수가 모두 같음 → "판단 못 함"). 라벨 안 쓴 외부 결과(`unlabeled_all`)와 모든 주장 칸 평균은 민감도로 나란히 실음. 짝이 없는 (창, FlowBench)·점이 3개 미만인 쌍은 "판단 못 함" |
| `rq5` | 유형 하나를 빼고 나머지로 설정을 골라 뺀 유형에 써 봄. 모든 유형으로 고른 설정 재현율의 0.8배 이상이고 한 줄 규칙보다 높으면 "예". 행 = 입력 B의 ADBench 4가지(local·global·cluster·dependency=특징 불일치, 주장 안 하는 강건성 칸 포함). 창 = 주장 칸 4유형: Spike·Zero-Drop·Gradual Drift는 Numalogic, Feature Mismatch는 자체 처리시간 이동(생성기가 다름을 결과에 표시). 한 줄 규칙은 판정선이 있는 시드만으로 재현율을 내고, 그런 시드가 3개 미만이거나 결과가 없으면 넘을 대상이 없으므로 "판정 불가"(0.8배 조건만 본 값은 `ratioOnly`로 따로). (가)·(나) 결론이 다르면 "두 판정선 불일치". 설정이 하나뿐인 모델·기준선·민감도 구성은 해당 없음 |
| `easyTest` | 한 줄 규칙이 평가 사건 재현율 0.9 이상을 내는 칸은 "시험이 쉬움"으로 표시하고 RQ1·RQ2 판정에서 뺌 |
| `recommendation` | 틀이 볼 수 있는 주장 칸만(행: 구조상 못 보는 칸 제외). 먼저 뺌: 평가 날 비주입 묶음 경보가 예산의 2배(하루 48건)를 넘는 구성, 비용 초과(행: 단위당 P95 50µs 이하이면서 기준 모델의 2배 이하, 창: 기준 모델의 2배 이하) — 뺀 이유를 남김. 기준선을 넘어야 함: 유형별 최저 재현율(유형 안 칸 평균 → 유형 사이 최솟값)이 살아 있는 기준선(규칙·robust z) 중 가장 높은 값보다 0.05 이상 높음. 기준선 평균은 판정선이 있는 시드만으로 내고, 그런 시드가 3개 미만이면 "비교 대상 없음". 남은 기준선이 없으면 추천하지 않음. 추천이 없을 때 상태: 기준선을 넘은 후보가 없으면 `none_baseline_is_not_beaten`, 넘은 후보가 있는데 빠졌으면 그 후보들이 빠진 이유를 모아 경보 초과만 `none_over_alert_budget`, 비용 초과만 `none_over_cost_limit`, 둘 다 `none_over_alert_budget_and_cost`(기준선을 넘고 빠진 모델과 이유는 `excludedAfterBeatingBaseline`). 후보마다 속도 출처(`speedSource`)를 달고, 비용 비교에 따로 잰 값과 본 실행 값이 섞이면 `speedSourcesMixed` 참. 순서: 유형별 최저 재현율, PR-AUC, 비주입 경보 수, 단순한 모델. (나) 값을 옆에 둠 |
| `speed` | 판정 속도 = 깨끗한 평가 단위 1,000개 묶음 30개를 채점한 시간의 P50·P95. 다른 묶음과 동시에 돌리면 값이 흔들리므로 따로 다시 잰 값(`--bundle speed-row|speed-window`)이 있는 구성만 그 값을 쓰고 나머지는 본 실행 값 유지(`speedSource` 열: `measured_alone`|`main_run`) |
| `emptyBins` | 아무것도 바꾸지 못한 사건은 버리고 수를 셈. 일부만 바뀐 사건은 realize 기록으로 보고 |

## 채점 단위 3가지(섞지 않음)

- 행 단위: 행 틀만. 라벨 = realize·행 효과·ADBench가 붙인 주입 표시
- 대상 키(protocol `targetKeys`): 학습 기준값에 중앙값이 있고 기대 유입 `expectedCountW` ≥ 5(서버 `minTraffic`)이면서 그 구간에 행이 1건 이상 있는 키. 이 한 집합이 (가) 창 틀 깨끗한 단위, (나) 사건을 놓는 키(모든 생성기, 튜닝·평가), (다) 행 틀 튜닝·평가의 깨끗한 행(같은 키의 행만)을 정함. 구간마다 뺀 키·tick·행 수와 이유(기대 유입 부족·기준값 없음 / 그 구간 행 없음)를 결과 `cleanUnits`에 남김. 학습: 창 모델은 대상 키의 학습 tick만(`train_scope=target`), 행 모델은 서버처럼 모든 S 행. 민감도로 trend-IF를 서버처럼 모든 키로 학습한 `trend_iforest_allkeys`(운영 설정 1개, 후보 아님 — 추천·최고 모델·RQ4 점에서 뺌)를 함께 돌림
- 창 단위: 시계열 틀만. 서버 `tick_status`를 통과한 대상 키의 (키, 분)만 채점. tick t의 창 [t−W, t)가 사건 구간 [시작, 끝]과 1분 이상 겹치면 주입 창(protocol `windowFrame.injectedWindowLabel`)
- 사건 단위: 두 틀을 견줄 때만. 사건의 키에서 tick이 [시작+1, 끝+W]에 든 경보가 있으면 잡음(tick은 창 끝이라 시작+1이 사건 칸을 처음 담는 tick). 경보는 두 틀 모두 서버 구간 묶음 함수로 묶음(행 경보의 tick = END 분 + 1)
- 주 판정선(`metrics.threshold_for_budget`, protocol `scoring.budgetRule`): 비주입 점수의 서로 다른 값마다 엄격한 쪽에서 느슨한 쪽으로 내려가며, (가) 비주입 묶음 경보가 하루 24건을 넘거나 (나) 비주입 (키, 분) 경보 비율이 1%를 넘는 첫 값의 바로 앞 값을 씀(먼저 걸리는 쪽). 결과의 `stoppedBy`(`episodes`|`share`|`none`)로 어느 쪽이 정했는지 표시. 모델·규칙·무작위 기준선 모두 같은 규칙
- 같은 점수는 한 층(모두 울리거나 모두 안 울림)이라, 가장 높은 점수 층 하나만으로 예산이나 1%를 넘으면 예산 안에서 쓸 판정선이 없음: 결과의 판정선마다 `noUsableThreshold`(참이면 아무것도 울리지 않음), `topTieShare`(비주입 단위 중 최고 점수 층의 비율), `stoppedByCause`(`tie_at_top`|`episodes`|`share`|`none`)를 남김. 이런 기준선은 추천에서 "비교 대상 없음"
- 묶음 수는 판정선에 대해 단조가 아님(경보가 많아지면 구간이 합쳐짐) → 처음 넘는 지점에서 멈추고, 그 아래에서 다시 예산 안으로 들어오는 값은 쓰지 않음

## 입력 세트(행 틀)

- `A`: 운영 6개 변수(총·성공·오류·재시도 건수, 처리시간, 오류 비율), 모두 어댑터 유형별 학습 중앙값을 뺌
- `B`: A + 키(어댑터, PROCESS_ID) 학습 중앙값을 뺀 처리시간 + 선행 PROCESS 끝~이 행 시작 간격(음수 그대로, 선행이 없으면 0) + `no_predecessor`(선행 없음 1/0). 거래 전체 시간 비율은 판정 시점에 알 수 없어 뺌
- `Bx`(Feature Mismatch 주 칸 전용, protocol `rowFrame.inputSets.Bx`): B + `tx_start_offset_ms`(같은 거래·허브·재시도의 PROCESS 행 중 가장 이른 START부터 이 행 START까지, ≥ 0) + `pred_elapsed_ratio`(이 행 처리시간 ÷ 선행 행 처리시간, 선행 없음·0이면 0). 거래 시작은 TRANSACTION 표가 아니라 PROCESS 행에서 잼(파일 하나로 판정 시점에 알 수 있음). 다른 칸은 모두 B 그대로

## 생성기 출처·라이선스

| 생성기 | 출처 | 라이선스 | 이 폴더에서 쓰는 방식 |
|---|---|---|---|
| ADBench `generate_realistic_synthetic` | Minqi824/ADBench 커밋 f7fed68(서버 이식본과 같은 고정) | BSD 2-Clause(고지문 `generators/adbench.py` 머리) | 생성 순서를 그대로 옮겨 이상 부분만 씀. local·global·cluster는 서버 이식본과 같은 값인지 시험으로 확인. **원본 파일과의 동등성 확인됨**(protocol `injection.adbench.equivalence.status = verified`): 커밋 f7fed68dea6901fe9a81ed51b251b1d2456790cd의 `adbench/datasets/data_generator.py`(16,846바이트, Git 밖)의 sha256이 `SOURCE_SHA256`과 같고, 그 파일의 `generate_realistic_synthetic`만 글로 읽어 실행(`adbench.*` import 줄 제외 — `__init__`에서만 씀)한 출력이 지어낸 자료 4모드 × 3경우에서 `_upstream`과 비트 단위로 같음. 다시 확인하는 시험: 생성 환경에서 `ADBENCH_UPSTREAM_FILE=<원본 파일>`을 주고 `test_adbench_transcription_equals_upstream_file`(변수가 없으면 건너뜀). 벡터를 행에 옮기는 단계는 원본에 없어 대상 아님. **Dependency(FM 주 칸)는 벡터 중 처리시간만 행에 옮기고 거래 시작 간격은 행의 원래 값을 그대로 둠**(START 안 옮김, 확정 규칙 — 아래 ADBench 공간) |
| copulas(VineCopula, GaussianKDE) | sdv-dev/Copulas 0.15.0 | BUSL-1.1(설치판 메타데이터 기준) | ADBench dependency에서만 호출. 연구용 생성에만 쓰고 운영에 넣지 않음 |
| GutenTAG 이상 종류(amplitude·platform·mean·variance) | PyPI `timeeval-gutentag` 1.5.0 wheel(`timeeval_gutentag-1.5.0-py3-none-any.whl`, 64,255바이트, sha256 `79de446bf41b4ea1ffef0e0adccabe8a541c934c4b664c7e5194e2be5fb27852`, Git 밖). 옮긴 다섯 파일은 GitHub TimeEval/GutenTAG 커밋 0bf06e6과 바이트가 같음(파일별 sha256 = `generators/gutentag.py` `UPSTREAM_FILES`) | MIT(고지문 `generators/gutentag.py` 머리) | 필요한 네 종류의 공식만 옮김(`generators/gutentag.py`). **원본과 비트 단위로 같음 확인**(protocol `injection.gutentag.equivalence.status = bit_identical`): wheel 안 원본 모듈을 메모리에서 읽어 실행(`custom-input` 기본 파형에 지어낸 계열 한 열, 잡음·offset·variance 0; 다른 기본 파형과 종류 목록만 빈 모듈로 대신함)한 출력이 이식본과 같음. 다시 확인하는 시험: 생성 환경에서 `GUTENTAG_UPSTREAM_WHEEL=<wheel>`을 주고 `test_gutentag_transcription_equals_upstream_wheel`(변수가 없으면 건너뜀). 의존 패키지는 설치하지 않음(scipy·sklearn은 두 환경에 이미 있음). 실제 계열에 놓기·반올림·행으로 옮기기는 원본에 없어 대상 아님 |
| DeepAlign 사례 이상(Rework·Insert·Attribute, BINet과 같은 이상 묶음) | GitHub tnolle/deepalign 커밋 6ecbd64의 `deepalign/generation/anomaly.py`(22,525바이트, sha256 `224c072f6f1e4925056ce1cf2aebbee32d228d4e1dbbcddf459db81e498b088a`)·`attribute_generator.py`(sha256 `304aeb34…b651`), 공개 매개변수는 같은 저장소 `notebooks/2. Dataset Generation.ipynb`(Git 밖에 받아 둠) | GPL-3.0 | **원본 코드를 가져오지 않음**: 정의(사례에 하는 일과 난수 뽑는 순서)와 공개 매개변수만 인용해 `generators/deepalign.py`를 새로 씀. 원본 파일을 메모리에서 실행한 결과와 같은 시드에서 같은 사례가 나오는지 확인하는 시험: `DEEPALIGN_UPSTREAM_DIR=<받은 폴더>`를 주고 `tests/test_deepalign.py` `test_deepalign_definitions_equal_upstream`(변수가 없으면 건너뜀). 4-c 경로 불일치 칸에만 씀 |
| PyGOD `gen_contextual_outlier`(Ding et al. 2019) | GitHub pygod-team/pygod 커밋 8d05a181ca2f4ac61049893351d2b86e86dd67c6의 `pygod/generator/outlier_generator.py`(5,063바이트, sha256 `5d68585454ddb1a84987055c80328d14c1266b01a25b375e21f0d5ebc8760855`, Git 밖) | BSD 2-Clause(고지문 `generators/pygod_ctx.py` 머리) | 바꿔 넣는 규칙만 옮김(`generators/pygod_ctx.py` `substitute`: 이상 노드마다 후보 k개 중 속성 거리가 가장 먼 후보의 속성으로 차례대로 바꿈). 난수는 torch 대신 numpy(같은 구조: 노드마다 순열의 앞 k개). **원본과 같은 값 확인**: 원본 파일을 메모리에서 실행(torch 사용, `torch_geometric.data.Data`·`check_parameter`만 빈 대역)하고 같은 난수를 `substitute`에 넣으면 결과가 같음 — 주 환경에서 `PYGOD_UPSTREAM_FILE=<원본 파일>`을 주고 `tests/test_pygod_ctx.py` `test_pygod_rule_equals_upstream_file`(변수가 없거나 torch가 없으면 건너뜀, 해시 먼저 확인). 노드 = 한 키의 2행 이상 거래 뒤 행, 속성 = 처리시간(시도 6은 (처리시간, 실패 여부) 키 안 표준화 — 표준화는 원본에 없음, `substitute_source`로 같은 원천 행의 결과 묶음을 함께 옮김), 놓기·반올림은 원본에 없어 대상 아님. 원본은 k ≤ 노드 수 − n을 확인하지만, 이식본은 키 노드 수가 k 이하인 사건만 버림(`fewer_nodes_than_candidates`, 사건의 이상 행 n은 키 노드의 작은 일부). 4-b 칸에만 씀 |
| Numalogic `AnomalyGenerator` | numaproj/numalogic 0.13.2 | Apache-2.0 | 고치지 않고 호출. 위치·길이·모양은 Numalogic, 크기는 강도 점에 맞춰 다시 조정(`native_sigma`에 원래 크기 기록). Zero-Drop 주 칸(`zero_drop_global`)은 원래 크기 그대로 0에서 자름 |
| Numalogic `SyntheticTSGenerator.trend()` | numaproj/numalogic 0.13.2 | Apache-2.0 | Gradual Drift 주 칸: 기울기 × 시간을 사건 구간 안에만 더함(구조 변경, 공개 이상 생성기 원형 아님). 기울기는 마지막 분이 강도 점에 닿게 정함 |
| 이 저장소의 이전 벤치마크 생성기 | `research/anomaly_detection/code/evaluation_benchmark/generate.py` | 저장소 코드 | `stable_seed` import, 폭주·중단·점진 악화의 세기·모양 상수를 실제 정상 계열 위 창 목표로 재사용 |
| 서버 ESB 프로필 P02·P04 | `server/worker/trainer/synthetic_generation.py` | 저장소 코드 | import해서 호출(부모 TRANSACTION 행 필요) |

- copulas는 BUSL-1.1이라 연구용 생성에만 쓰고 배포물(`server/`, 이미지)에 넣지 않음
- 사건 표의 `variant`는 칸의 변형(참고·고정값·원래 크기 칸은 사건에도 그대로 남음, Numalogic 조리법의 자체 표시는 `generator_variant`): `original` = 공개 생성기의 유형, `fixed_value` = 실패율 변형(실패율 σ가 하한에 걸려 고정 크기), `structure_change` = 공개 계산을 원형에 없는 방식으로 씀(구간 안 추세), `custom` = 원형에 없는 것(완전 중단)과 이전 벤치마크 방식, ADBench는 공간 이름(`log_space`·`ratio_space`)
- 사건 표의 `magnitude`: `rescaled`(기본, 난이도 σ로 다시 조정) | `native`(Numalogic 원래 크기) | `custom`
- 원문과 다른 점(창 FM 칸, `numalogic/feature_mismatch_window`): 창의 실패율 목표를 행으로 옮길 때 **누적 반올림** — 분마다 (목표 실패율 × 그 분 완료 수 − 이미 있는 실패 행)을 더해 가며 "누적 합의 반올림(0.5는 올림) − 지금까지 만든 실패 행"만큼 F로 바꿈. 사건 전체 실패 행 = 반올림(Σ 분별 증가분), 분 순서·시드가 정해져 있어 같은 시드면 같은 행. 분마다 따로 반올림하면 분당 완료가 적은 키에서 늘 0건이 됐기 때문(구조 변경, `modificationParts.rows`). σ 걸음 크기·사건 길이는 그대로. 사건마다 만든 실패 행 수와 기대값을 사건 표 `failures_set`·`failures_expected`에. 이 칸의 완료 감소 쪽(행 END를 뒤로 미룸)은 Numalogic 완료 목표가 이미 분마다 정수라 같은 반올림 문제가 없어 그대로 둠. 다른 칸의 생성은 바뀌지 않음(실패율 목표를 쓰는 칸이 이것뿐)
- 누적 반올림한 사건 합도 0건이거나 Numalogic이 실패율을 움직이지 않은 사건은 만들지 않고 건너뛴 수를 이유별로 보고

## 난이도(강도 점)

- 강도 "규칙"은 protocol에 고정(σ 단계·배수), 실제 "크기"는 사건을 놓는 구간(튜닝 또는 평가)의 주입 전 정상으로 계산(protocol `difficulty.sizeReference.mode = placing_segment`). 같은 목표를 학습 구간 기준으로 바꾼 값도 사건 표에 남김(`x_median_elapsed_train`·`x_median_train`·`count_median_train`·`target_multiple_train`)
- 강도 점(protocol `difficulty.strengthPoints`): 판정 점 Hard / Medium / Easy(확정 규칙: 2배 이상만 판정) + 곡선 참고 점 `x1_2`·`x1_5`(배수만, σ 단계 없음). 참고 점은 "어느 강도부터 잡히나" 곡선에 기록만 하고 판정·주장에 쓰지 않음(`claim_reason=strength_reference_point`). 건수만 Spike는 Hard가 1.5배라 이것도 참고 점(`belowTwoTimes`; 판정 점은 Medium 2배·Easy 5배, 곡선 점은 `x1_2`·Hard 1.5배). 사건 표에 `strength_rule`(규칙 글), `point_kind`(judge·reference·single), `strength_rank`
- 건수 Spike: 그 키의 "활동한 분(유입 ≥ 1) 유입 수 중앙값"의 1.5 / 2 / 5배(바뀐 분들의 평균 기준; 1.5배는 참고 점, 판정은 2·5배)(키의 활동 분이 30개 미만이면 어댑터 유형 값). 부분 감소 참고 칸은 그 중앙값의 절반
- 처리시간·실패율(건수+처리시간 Spike의 처리시간 성분 포함): 그 키(없으면 어댑터 유형)의 σ로 +2 / 3 / 5σ
- 처리시간 난이도 방식(protocol `difficulty.elapsedDifficulty.mode`): `sigma_or_multiple`(기본, +kσ와 중앙값 2 / 3 / 5배에 닿는 거리 중 큰 쪽 — 모든 사건이 2배 이상) | `sigma`(위 σ 그대로, 고를 수 있음). Numalogic 처리시간 Spike·점진 드리프트, 자체 처리시간 이동에 적용. 사건 표에 실제 σ 거리(`target_sigma`)와 중앙값 배수(`x_median_elapsed`·`x_median`), `elapsed_mode`가 남음. 이전 벤치마크 점진 악화와 서버 P02는 영향 없음
- 생성 전용 환경에는 `--reference-bins`(크기 기준 칸 표: 주입 전 놓는 구간)가 필수(없으면 오류, 시험만 `--allow-segment-reference`), `--record-bins`(학습 구간)는 기록용. 사건 표 `scale_basis`에 key / adapter가 남음
- Zero-Drop 주 칸은 Numalogic 원래 크기(강도 조정 없음), 길이만 3 / 10 / 30분. 0에 닿았는지는 사건마다 `zero_minute_share`로 잼(맞추지 않음)
- Zero-Drop 대체 전환(protocol `validity.fallbackSwitch`): 주 칸(`zero_drop_global`)의 한 점이 G7을 못 넘으면 고쳐 다시 하지 않고(시도 횟수를 쓰지 않음) 같은 점의 대체 칸(완전 중단, "자체" 표시)을 Zero-Drop의 주장 칸으로 씀. 모으기 반영은 따로(아래 결과 파일 절)

## 주입 묶음(모든 모델이 같은 자료를 봄)

- `injection.py`: (분할 안, 시드, 구간)마다 한 번 만들어 `cache/<안>/s<시드>/<구간>/`에 둠. 모든 모델·설정이 같은 묶음을 읽음
- 칸(생성기, 유형, 난이도[, 입력, 변형])은 따로 주입. 묶음 하나는 그 구간 채점 가능 (키, 분)의 1%까지(`ratioOfScorableKeyMinutes`) — 사건 수 상한 = 1% × 채점 가능 분 수 / 사건 길이. 칸마다 30건(`minEventsPerCell`)이 될 때까지 묶음을 늘림. 아무것도 바꾸지 못해 버린 사건 때문에 모자라면 보충 묶음을 최대 3개 더함(`topUpBatches`)
- 묶음마다 깨끗한 구간의 복사본에 사건을 넣고, 바뀐 것만 다시 계산: 바뀐 분 칸이 창에 드는 tick(`windows.changed_bins` → `ticks_after_change`, 수집 범위·첫 활동·기준값은 주입 전 값)과, 바뀐·복제(원본 포함)·지운 행이 든 거래의 행의 입력 A/B(사건이 모두 빠진 키는 넣지 않음). 시험(`test_patch_units_equal_a_full_recompute`)이 구간 전체를 다시 계산한 값과 같음을 확인
- 실제 실패 제외는 두 틀이 같음: 행 단위도 경보 tick(END 분 + 1)의 창이 S 아닌 행에 닿으면 제외
- 거래 단위 주입(protocol `injection.transactionUnit`): Spike 건수 두 칸(`sudden_spike_count`, `sudden_spike_count_elapsed`)과 Zero-Drop 두 칸(`zero_drop_global`, `zero_drop`)은 사건 키 행을 복제·제거할 때 그 행이 속한 거래(TRANSACTION_ID)의 다른 단계 행도 같이 복제(같은 시간 이동, 새 `clone:` 거래 ID, DEPEND_PROCESS_ID 그대로)·제거. 처리시간 늘림과 사건·G3·G7·강도는 사건 키 기준 그대로. 같이 움직인 짝 행(`origin` = `partner`)은 라벨이 없고, 짝 키에서 값이 바뀐 tick·행은 아래 "바뀌었는데 주입 라벨이 아님" 규칙으로 채점에서 빠짐(정상 오경보로 세지 않음). 짝 행이 같은 묶음 다른 사건의 키·구간에 들어가면 manifest `log.transactionUnit.partnerRowsInEventInterval`로 셈
- 라벨: 창 t의 [t−W, t)가 사건 구간과 겹치면 주입. 창 값이 바뀌었는데 주입 라벨이 아니면(예: 완료 지연이 구간 밖 1분으로 번짐) 제외. 행은 주입이 바꾼 행·복제 행이 주입, 선행 행이 바뀌어 값만 달라진 행(입력 B)은 제외
- 아무것도 바꾸지 못한 사건은 버리고 묶음마다 수와 이유를 남김(manifest `dropped`·`droppedByReason`: `generator_no_change` = Numalogic이 사건을 내지 않음, `rows_unchanged` = 행이 바뀌지 않음, `no_row_in_interval`·`no_key_reference` = ADBench, `no_change` = 그 밖). 타당성 G3가 이 수를 그대로 셈(보충 묶음이 채워도 지워지지 않음)
- 자정 회피: 사건의 어느 분도 자정(KST) 뒤 30분(`midnightGuardMinutes`) 안에 들지 않음(매일 그때 유입이 줄어 주입 감소와 섞임)
- 처리시간 0ms 행은 만들지 않음(`zeroElapsedRows`): ADBench는 반올림 1ms 미만 벡터를 버림, 타당성 G2가 "주입이 만든 0ms 행"을 셈(정상 0ms 행의 복제·늘림은 따로 셈)
- 묶음마다 타당성 검사 입력을 같이 남김: `changed_rows.parquet`(바뀐·복제 행의 시각·처리시간·상태, 주입 표시), `removed_uids.npy`, 창 칸은 `event_bins.parquet`(사건 구간 분마다 실제 값, 생성기 목표 `target_<값>`, 주입 전 유입 `arrivals_before`). 실패한 묶음도 manifest `log`에 소비·버린 벡터 수를 남김(G2 버림 비율에 들어감)

### 칸 목록(protocol `injection.cells`, 재설계 대응표)

칸마다 사용자 유형(`userType`), 틀, 역할(`role`), 강도 점, 바꾼 정도(`modification`: original·parameters_only·structure_change·custom, 부분별 `modificationParts`), 원인 카드(`causeCard` → `injection.causeCards`), 공개 출처를 적음. 사건 표에 `role`·`user_type`·`modification`·`cause_card`가 남음.

- 바꾼 정도 표기 규칙(protocol `modificationLevels.rule`): 칸의 바꾼 정도 = 부분 중 가장 많이 바꾼 것. 시간 구간에 놓기, 행 복제·제거는 구조 변경. 그래서 창 목표를 행 복제·제거로 옮기는 Numalogic 칸과 행 시각으로 바꿔 놓는 ADBench 칸은 모두 구조 변경
- 원인 맞음(`causeFit`, 원인 카드마다): `ok` | `weak`(사용자가 정한 짝은 그대로 두되, 원인이 생성된 모양과 일부만 맞음 — `spike_row_global`·`spike_row_local`(건수는 그대로, 처리시간이 양쪽으로 벗어남), `drift_row_cluster`(서서히가 아니라 계단 꼴 끝 상태), `fm_dependency`(원문 원인 열에서는 라우팅 오류만 쓰고 타임아웃·부분 유실은 뺌; "호출 순서가 어긋난 호출"은 원문에 없는 우리 해석 — 카드의 `reading` 칸), `fm_row_local`(양방향, 타임아웃과 약하게만 맞음)). `cells.csv`·`validity.json`에 따라가고, 그 칸의 결론 문장에 함께 적음

- **결론 칸 = 검증한 세부 유형 세는 칸(protocol v14, 사용자 12/12 밤 승인)**: 1-a `gutentag/spike_amplitude`, 1-b `gutentag/elapsed_spike_amplitude`, 2-a `gutentag/zero_drop_platform`, 2-b `gutentag/sharp_drop_platform`, 3-a `numalogic/gradual_drift`(주)·`gutentag/drift_mean_creep`(보조), 3-b `gutentag/throughput_decline_amplitude`가 주·보조 칸. 그 밖의 값 칸(ADBench, 이전 Numalogic 주·보조·대체 칸, 4-a·4-b 칸)은 참고·교차·후보 칸으로 참고 표에만 나오고 판정에 쓰지 않음(칸마다 `roleChange`에 바뀐 내력). 판정 수치(쉬운 시험 0.9, 차이 0.2, 예산 24·48, 경보 상한 2×24, minMargin 0.05, highBaseline 0.95 등)는 v13 그대로. RQ 유형 목록: `rq1.types` = 구조상 행 틀이 못 보는 칸(1-a·2-a·2-b·3-b)을 뺀 1-b·3-a(주)·3-a(보조), `rq2.generators` = numalogic·gutentag, `rq5` 행 = 1-b·3-a, 창 = 6개 세부 유형. 목록의 짝 [생성기, 유형]의 둘째 값은 설계 유형 또는 칸 자신의 유형(2-a·2-b, 3-a·3-b가 설계 유형을 나눠 가지므로 세부 유형 칸은 자기 유형으로 적음, `aggregate.pair_mask`). 추천의 "유형별 최저 재현율"의 유형 = 칸의 세부 유형(`recommendation.typeKey: subType`). 4-c 경로 불일치는 프로토콜(서버 경로 규칙)이 맡는 이상이고 그 규칙으로 100% 탐지 — 값 모델 칸이 아님. 1-a H(1.5배)는 v13 규칙대로 참고 점(주장 안 함). **틀별 판정 범위**(`conclusionCells.frameSubTypes`, 총괄 결정 12/13): 건수형 세부 유형(1-a·2-a·2-b·3-b)은 창 틀로만 판정하고, 행 틀은 처리시간형(1-b·3-a)만 판정 — 건수형 칸은 거래를 통째로 복제·제거해 행 틀이 볼 바뀐 행이 없음(행 ML이 구성상 거의 0), 사용자 11/28 기본 구조(행 틀 + 시계열 틀). 행 틀의 건수형 숫자는 강도 곡선에 참고로 남김(`rowFrameUse = reference`). RQ1(행 쪽 값)·RQ2·RQ5 행·행 추천은 이 목록의 칸만 씀(`aggregate.frame_cells`). 키 기준 비율 처리시간·키별 점수 정규화처럼 모델 입력을 바꾸는 일은 제안으로만 둠
- 참고 칸 원칙(사용자 2026-12-12 밤): 타당성 검사를 통과하지 못했거나 세지 않는 생성기 칸(ADBench Global·Local·Dependency, Numalogic zero_drop_global·partial_drop·causal, platform_low, PyGOD 4-b, DeepAlign rework·attribute, 4-b 칸 전부 등)은 지우거나 숨기지 않고 **참고 칸**으로 남겨 보여 줌. 세부 유형 표와 함께 칸별 표(`subtype_report --cells-csv`)가 칸마다 "셈"/"참고 칸"과 판정에 안 쓰는 이유 한 줄을 냄. 대상에서 뺀 세부 유형(4-b)도 칸은 참고 칸으로 남음(제외는 삭제가 아님)

| 유형 | 칸(생성기/유형) | 틀 | 역할 | 강도 점 | 바꾼 정도 |
|---|---|---|---|---|---|
| Sudden Spike | numalogic/sudden_spike_count(global +, 건수) | 창 | 참고(v14, 이전 주) | x1_2·H(1.5배, 참고)·M·E | 구조 변경(거래 단위 복제) |
| Sudden Spike | numalogic/sudden_spike_count_elapsed(collective +, 건수+처리시간) | 창 | 참고(v14, 이전 주) | x1_2·x1_5·H·M·E | 구조 변경(거래 단위 복제) |
| Sudden Spike | 같은 칸 원래 크기(`native`) | 창 | 참고 | M | 구조 변경(거래 단위 복제) |
| Sudden Spike | adbench/adbench_global_elapsed(로그 처리시간 공간) | 행 | 참고(v14, 이전 주) | 하나 | 구조 변경 |
| Sudden Spike | adbench/adbench_local_elapsed(로그 처리시간 공간) | 행 | 참고(v14, 이전 보조) | 하나 | 구조 변경 |
| Zero-Drop | numalogic/zero_drop_global(global −, 원래 크기, 0에서 자름) | 창 | 참고(v14, 이전 주) | H·M·E(3·10·30분) | 구조 변경(거래 단위 제거) |
| Zero-Drop | numalogic/zero_drop(완전 중단, 자체) | 창 | 참고(v14, 이전 대체) | H·M·E | 자체 |
| Gradual Drift | numalogic/gradual_drift(trend, 구간 안만) | 창 | 주(3-a) | x1_2·x1_5·H·M·E | 구조 변경(공개 원형 아님) |
| Gradual Drift | adbench/adbench_cluster_elapsed(처리시간 ÷ 키 중앙값 공간, 끝 상태) | 행 | 참고(v14, 이전 보조) | 하나 | 구조 변경 |
| Feature Mismatch | adbench/adbench_dependency(입력 Bx, 로그 처리시간 + 거래 시작 간격으로 맞추고 처리시간만 옮김, 2행 이상 거래의 첫 행이 아닌 행만) | 행 | 참고(v14, 이전 주) | 하나 | 구조 변경 |
| Feature Mismatch | adbench/adbench_local(로그 처리시간 + 선행 간격) | 행 | 참고(v14, 이전 보조) | 하나 | 구조 변경 |
| Feature Mismatch | numalogic/feature_mismatch_window(causal) | 창 | 참고(v14, 이전 보조) | M | 구조 변경(행으로 옮김) |
| Sudden Spike | gutentag/spike_amplitude(amplitude, 배수 1.5·2·5, 처음·끝 분은 1배) | 창 | 주(1-a, v14, 이전 교차) | H(1.5배, 참고)·M·E | 구조 변경(거래 단위 복제) |
| Zero-Drop(먹통) | gutentag/zero_drop_platform(platform 0, 3·10·30분) | 창 | 주(2-a, v14, 이전 교차) | H·M·E | 구조 변경(거래 단위 제거) |
| Zero-Drop(급감) | gutentag/sharp_drop_platform(platform = 키 중앙값 × 1/2·1/3·1/5, 10분) | 창 | 주(2-b, v14, 이전 후보) | H·M·E | 구조 변경(거래 단위 제거) |
| Gradual Drift | gutentag/drift_mean_creep(mean, 54분 상승 + 6분 평탄) | 창 | 보조(3-a, v14, 이전 후보) | H·M·E | 구조 변경(행 처리시간 늘림) |
| Sudden Spike(1-b) | gutentag/elapsed_spike_amplitude(1-a amplitude 칸과 같은 종 모양 배수를 사건 구간 행 처리시간에 곱함, 분마다 p95를 목표에 맞추지 않음, 시도 3) | 창 | 주(1-b, v14, 이전 후보) | H·M·E | 구조 변경(행 처리시간 늘림) |
| Sudden Spike(1-b) | numalogic/sudden_spike_count_elapsed_mean(건수+처리시간 칸과 같은 collective, 처리시간 크기를 산술 평균 기준으로 맞춤 — 원형은 로그 공간, 시도 2) | 창 | 후보 | 1.2x·1.5x·H·M·E | 구조 변경(거래 단위 복제) |
| Gradual Drift(3-b) | gutentag/throughput_decline_amplitude(amplitude 배수 1/2·1/3·1/5 + creeping 54/60, 곱하는 감소, 시도 2) | 창 | 주(3-b, v14, 이전 후보) | H·M·E | 구조 변경(거래 단위 제거) |
| Feature Mismatch(4-a) | gutentag/completion_shortfall_platform(완료 열만 platform = 키 학습 완료의 p10·p5·p1, 유입 그대로) | 창 | 후보 | H·M·E | 구조 변경(완료 행 END를 사건 뒤로) |
| Gradual Drift(3-b) | gutentag/throughput_decline_creep(mean 음의 offset, 54분 감소 + 6분 평탄, 끝 = 키 중앙값 × 1/2·1/3·1/5) | 창 | 후보 | H·M·E | 구조 변경(거래 단위 제거) |
| Feature Mismatch | numalogic/feature_mismatch_window_elapsed(causal, 완료·처리시간 p95, 유입 그대로, 방향 고정) | 창 | 후보 | H·M·E | 구조 변경 |
| Feature Mismatch | gutentag/feature_mismatch_variance(variance, 2행 이상 거래의 뒤 행 처리시간) | 행 | 참고(FM 근거로 주장 안 함) | H·M·E | 구조 변경 |
| Feature Mismatch(4-b) | gutentag/feature_mismatch_variance_frontier(같은 variance, 새 잡음 sd = 키 σ × 0.95·1.0·1.05, 시도 3) | 행 | 참고(세지 않음: 행 관계 검사 FM과 평소 범위 검사 GR이 만나는 설정을 판정 날로 고른 확인용 칸) | H·M·E | 구조 변경 |
| Feature Mismatch(4-b) | gutentag/feature_mismatch_platform_low(platform, 2행 이상 거래의 뒤 행 처리시간 = 키 학습 S행 처리시간 p7.5·p5·p2 상수, 시도 4; 점을 고른 과정은 protocol 칸 `pointChoice`) | 행 | 참고(세지 않음: 막는 검사는 통과했지만 정의 적합 미확인 — 처리시간 한 열로 갈림, GR 구성상, 결과 열 변화 없음; `definitionFitUnconfirmed`) | H·M·E | 구조 변경 |
| Feature Mismatch(4-b) | pygod/feature_mismatch_contextual(PyGOD contextual outlier: 2행 이상 거래의 뒤 행마다 같은 키 행 k개를 뽑아 처리시간이 가장 먼 행의 처리시간으로 바꿈, k = 3·4·6, 시도 5; 점을 고른 규칙은 protocol 칸 `pointChoice`) | 행 | 참고(세지 않음: 막는 검사 통과 — 정의 적합 부분 확인, `definitionFitUnconfirmed`) | H·M·E | 구조 변경 |
| Feature Mismatch(4-b) | pygod/feature_mismatch_contextual_result(같은 규칙을 (처리시간, 실패 여부) 벡터에, 결과 묶음 함께 옮김, k = 3·4·6, 시도 6) | 행 | 참고(세지 않음: 막는 검사 통과 — 결과가 바뀐 행 0, `definitionFitUnconfirmed`) | H·M·E | 구조 변경 |
| 경로 불일치(4-c) | deepalign/path_rework(Rework: 2단계 거래 A B → A B A B, 복사본은 같은 거래의 새 행; 학습에 같은 단계 반복 거래가 없어 G7 구성상 1 — 세지 않음) | 거래 | 주(서버 규칙 판정, 가치 모델 평가에서 뺌) | H·M·E(anomaly_p 0.1·0.3·0.5) | 구조 변경 |
| 경로 불일치(4-c) | deepalign/path_insert(Insert: 처음 단계 앞에 없는 단계 하나) | 거래 | 보조(G7 구성상 1 — 정의상 모양으로 셈: GR 통과 + 서버 규칙 걸림 조건) | H·M·E | 구조 변경 |
| 경로 불일치(4-c) | deepalign/path_attribute_channel(Attribute `apply_to_case`: 단계 1~2개의 CHANNEL_ID를 채널 값 전체에서 다시 뽑음, 원래 값이 다시 나올 수 있음) | 거래 | 보조 | H·M·E | 구조 변경 |
| 교차(자체) | custom 처리시간 이동, server_p02, 이전 벤치마크 3가지 | 행·창 | 교차 | H·M·E | 자체 |
| 참고 | numalogic/partial_drop, row_effect/count_loss | 창·행 | 참고 | 하나 | 구조 변경·자체 |

- 역할: 주·보조 = 타당성 통과 시 결론에 씀(보조는 따로 보고), 대체 = 주 칸이 G7을 못 넘은 점에만 씀(위 전환 규칙), 교차 = 교차 확인만("자체" 표시, 결론 칸 아님), 참고 = 보이기만
- ADBench 공간(protocol `injection.adbench.spaces`): 정상은 놓는 구간의 대상 키 S 행(주입 전)으로 맞춤(최대 `fitRows`), 키 기준값(로그 처리시간·처리시간·거래 시작 간격 중앙값, 선행 간격 관측 범위)도 그 구간에서. 벡터를 행 시각으로 바꿈: 처리시간 → END = START + 처리시간, 선행 간격(선행 있는 행만) → START = 선행 END + 값
- 거래 시작 간격 공간(FM 주 칸, 확정 규칙): **2행 이상 거래의 첫 행이 아닌 행**(행 단위, `injection.offset_eligible`; 첫 행은 정의상 간격 0)만 씀 — 맞추는 정상(분포), 키 기준값(`injection.space_reference`), 주입 행이 모두 이 행 집합. 사건은 그런 행이 있는 키에만 놓고, 구간 안에 그런 행이 없으면 그 사건은 `no_row_in_interval`로 빠짐(G3가 셈). 행에는 **Dependency 벡터의 처리시간만** 옮기고(END = START + 처리시간) START는 그대로라 거래 시작 간격·선행 간격은 행의 원래 값(벡터의 간격 값은 쓰지 않음, `columnsKept`). 두 열 중 하나만 다른 열과 따로 뽑아도 결합 분포는 "각 열을 따로 뽑은 것"과 같고, 선행 간격이 그대로라 "있을 수 있는 행" 제약과 부딪히지 않음. 관계가 실제로 깨졌는지는 FM 검사가 봄
- 처리시간을 바꾼 행의 END가 움직이면 같은 흐름의 **다음 행의 선행 간격**이 달라짐: 모든 처리시간 칸(ADBench Global·Local·Dependency, Numalogic 처리시간)과 같이 그 행은 막거나 고치지 않고, 행 입력을 다시 계산하며 선행만 바뀌어 값이 달라진 행은 라벨에서 제외(입력 B)
- 있을 수 있는 행만 씀(protocol `possibleRow`, "제약 안에서 뽑기"): 반올림 처리시간 1ms 이상, 선행 간격이 START를 정하는 공간에서 키의 관측 범위 안(음수 포함). 아니면 그 벡터를 버리고 다음 벡터(이유별 수 `elapsed_not_finite`·`elapsed_below_1ms`·`gap_outside_range`, 칸별 버림 비율 `discardShare`; 재시도 뽑기까지 합친 값 `vectorsConsumedAllDraws`·`vectorsDiscardedAllDraws`). v8의 "음수 간격은 모두 버림"을 바꿈(정상에도 음수 간격이 있음)
- ADBench 이상 벡터는 같은 키 10분 구간의 S 행 중 최대 20행(시드로 고름, `maxRowsPerEvent`; 사건 표 `rows`·`rows_in_interval`·`rows_capped`)에 넣고, 행에서 입력을 다시 계산(칸의 입력만 묶음 단위로 만듦). 행에 넣은 값이 창 집계에도 같이 반영됨
- ADBench 벡터 시드: 칸마다 (시드, 칸)으로 계획된 모든 묶음 몫을 한 번에 뽑고 묶음마다 자기 몫(고정 구간)을 읽음 — 이어 하기로 한 묶음만 다시 만들어도 같은 벡터. 보충 묶음·재시도(벡터 8·20·50배)는 (시드, 칸, 묶음)으로 뽑음
- 건너뛴 칸: v9에는 없음(`skippedCells` 빈 표)
- 사건 창 라벨: 사건과 겹치는 창은 값이 그대로여도 묶음 단위로 넣고 주입 라벨을 붙임
- 창 FM 칸 배치(`injection.failRowPlacement`): 실패율 칸(`numalogic/feature_mismatch_window`)은 "한 걸음(σ 걸음 × 실패율 σ) × 그 키의 분당 완료 수 중앙값 × 열마다 블록 길이(이 칸은 10분 — Numalogic causal은 열마다 그 길이의 블록을 엇갈려 놓음)"(놓는 구간, 주입 전)가 1 이상인 키, 곧 사건 전체에서 기대 실패 행이 1건 이상인 키에만 놓음. 칸의 준비된 키만 보되, 실패율 σ는 생성기와 같은 기준(키 자신, 활성 분이 모자라면 같은 어댑터 합산)으로 구하려고 σ 기준 표는 그 키들의 어댑터 단위로만 좁힘. 자격 있는 키 수는 manifest `placement`에. 그래도 30건이 안 되면 G3에서 실패로 남기고 크기를 키우지 않음. 실패율이 늘 0인 키는 실패율 σ가 바닥값(0.01)
- 주장 표시(`claim`, `claim_reason`): 참고(`fixed_value_or_reference`·`public_generator_native`), 교차(`cross_check_custom`), 대체(`fallback_custom_pending`), 강도 참고 점(`strength_reference_point`), 지연형 중 중앙값 2배 미만(D11, `d11_below_2x`)은 주장에서 뺌. 결론에는 주장 칸 중 타당성 상태가 통과인 칸만 씀(아래 "합성 타당성 검사"). 구조상 행 틀이 못 보는 칸(0건 중단, 건수만 Spike)은 `structural`로 표시하고 RQ1·RQ2에서 뺌

## 합성 타당성 검사(`validity.py`, protocol `validity`)

- 평가는 고객 원본 정상 자료에 합성 사건을 주입한 자료에서, 합성 사건 구간을 사건 단위로 잡는지를 채점한다(원본 자료 + 합성 구간을 합친 자료에서 합성 구간을 잘 잡느냐). 이 절은 그 합성 사건이 그럴듯한지 먼저 보는 단계
- 튜닝 구간 정상에만 주입해 잼(시드 1개). 평가 구간은 고정 설정으로 한 번 만들고 G2·G3·G7을 다시 확인(`--segment eval`, 칸 상태 `recheck_pass`/`reference_cell`은 이 셋으로만 정함). 세부 유형 모양 검사 AB·GR도 평가 구간에서 같은 숫자로 돎(`EVAL_SHAPE_CHECKS`, 2026-12-14 사용자 지시: 튜닝과 같은 칸 — 2-a·2-b AB, 3-b AB 기록만, 4-a·4-b·4-c GR, GR 범위는 학습 구간) — 칸 상태·결론 칸에는 안 들어가고 평가 파일의 `subTypes`(평가 날 세부 유형 표)에만 쓰임. G4·G5·G6·FM 함수는 평가 구간을 받으면 오류(`EvaluationSegmentRefused`)라 평가 값이 설정에 들어가지 않음(FM이 튜닝 전용이라 4-a·4-b 칸은 평가 표에서 세지 않음 — 판정은 `not_made` 그대로, 문구만 "평가 구간에서 세지 않음(FM은 튜닝 전용)", `evalNotCounted`)
- protocol 문구와 코드 차이(2026-12-14): protocol `validity.rule`("re-checked for G2, G3 and G7 only … refuses the other checks")과 `validity.AB.text`("Tuning segment only")는 2026-12-14 지시(평가 날 AB·GR 정식 검사)보다 뒤처진 문구다. protocol 출처 해시(ML 결과와 타당성 결과를 잇는 검사)를 유지하려고 protocol 문구는 고치지 않았다. 둘이 다르면 코드와 이 README를 따른다
- 통과 숫자는 protocol에서 읽고 결과(`thresholds`)에 그대로 남김. 설정을 자동으로 찾는 코드는 없음: 사람이 설정을 고쳐 다시 돌릴 때 `--attempt 2|3`을 주고(최대 2회 재시도) 결과에 시도 번호·남은 재시도가 남음

| 검사 | 재는 값 | 통과 기준 | 막는지 |
|---|---|---|---|
| G1 원인 맞춤 | 칸의 대응 항목·원인 카드 칸이 다 있는지(코드), 카드 내용 대조(사람, `cause_cards.csv`) | 빈 칸 없음 + reviewer 대조 | 막음 |
| G2 있을 수 있는 값 | 끝 < 시작(음수 처리시간은 같은 행이라 합계에 한 번만), 주입이 만든 0ms 행, 키 관측 범위 밖 선행 간격, 분 칸 건수 음수·소수, 실패율 0~1 밖, ADBench 버림 비율(실패한 묶음·재뽑기 포함, 이유별 누적). 보는 범위(`scope`): 주입한 행(바뀐·복제 행)과 그 분 칸만. 주입 행 다음 행의 선행 간격(바뀐 행 뒤 같은 거래 행)이 키 관측 범위 밖인 수는 보고만(`reportOnly.followingRowsGapOutsideKeyRange`, 막지 않음 — 간접 영향 행은 채점에서 빠짐; 묶음마다 따로 세어 더함 — 같은 행이 두 묶음에 있어도 됨; 계산이 실패하면 그 값만 "계산 실패"로 적고 타당성 파일은 그대로 냄) | 있을 수 없는 행 0, 버림 ≤ 10% | 막음 |
| G3 생성 성공 | 칸·시드당 값이 바뀐 사건 수, 주입 0건 = 계획 수 − 남은 수(모든 성공 묶음, 보충 포함, 이유별) + 실패한 묶음의 계획 사건(`batch_failed`) + 주입 전 유입이 없던 Zero-Drop 사건 | ≥ 30, 0 | 막음 |
| G4 강도 기록 | σ 거리·키 중앙값 배수(놓는 구간·학습 기준)·정상 분위 위치, 고정 규칙 미리보기(행: 처리시간 > 어댑터 학습 p99, 행 단위 / 창: 한 줄 규칙 3개, tick 단위)와 같은 키 깨끗한 단위의 바닥값 | — | 표시만 |
| G5 위치 | 주입 값 ÷ 키 정상 중앙값 대 같은 키 정상: KS·Wasserstein(로그), 방향 맞춘 단일 값 AUC, 정상 p99.9 밖 비율 | (생성기, 유형, 변형, 입력) 강도 곡선에서 판정 점끼리만 비교: 앞 판정 점보다 AUC가 0.02(+1e-9) 넘게 줄면 그 곡선의 판정 점 전체 실패. 참고 점은 곡선에 기록만(막지 않음). 한 점 칸·FM 주 칸은 해당 없음 | 막음(줄지 않음만) |
| G6 고객 사례 | Spike = `--burst` 몰림 날 표본(5분 유입 합; 합성도 사건 안 5분 합으로 맞춤), Zero-Drop = 자정 보호 구간(`midnightGuardMinutes`, 자정 뒤 30분) 유입(학습+튜닝), FM = S 아닌 행(F·P·Z) 처리시간(학습+튜닝), Drift = 없음. 양쪽 키 정상 중앙값 기준, `aggregate.rq3_compare`에서 배수를 뺀 3개 → n/3. 비교가 판단 못 함이면 관측 없음. 더한 관측 사례(`--observed-case`, 여러 개)는 칸마다 `G6.extraCases`에 보고만(관측 여부·상태를 바꾸지 않음): 사례가 이름 붙인 유형의 칸하고만 견주고, 유형을 정하지 않은 사례(수준 이동 — 유입이 새 수준에 오래 머묾)는 "견주지 않음(모양 다름)" | — | 표시만(사례 없으면 상태 "통과·관측 근거 없음") |
| G7 유형별 | Spike: 사건별 실현 ÷ 목표 유입(중앙값 0.75~1.25, 90% 이상이 0.5 이상; gutentag amplitude의 목표는 분마다 "배수 × 키 중앙값"이고 종 모양 목표가 아님). 급감(`gutentag/sharp_drop_platform`만, 2026-12-12 사용자 결정): 같은 숫자로 실현 ÷ (분수 × 키 중앙값). Zero-Drop: 주입 전 유입이 있던 분 중 0이 된 비율 ≥ 0.9(`zero_drop_global`·`gutentag/zero_drop_platform`; 전체 분 0건 비율도 기록), 자정 30분 겹침 0. Drift: 시각-처리시간 순위 상관 사건 중앙값 ≥ 0.8, 끝 6분 실현 ÷ 목표 0.75~1.25(끝 6분은 설계에 없던 숫자, 아래 한계 19) | 왼쪽 | 막음(창 주·대체·후보 칸) |
| 프로토콜 부작용 | 주입이 닿은 거래(묶음마다)의 주입 전·뒤 위반: 서버 판정 함수 그대로(`relation_rules.judge_relations` = 선행 단계·필수 단계, `protocol_rules.judge_protocol` = 경로 불일치·경로 못 만듦) + 시각 순서 3가지(뒤 단계 시작 < 앞 단계 끝, 뒤 단계 끝 < 앞 단계 끝, 시작 순서 뒤바뀜). 규칙은 학습 구간에서 Trainer 기준(`candidate_status`)으로 뽑음. 출처별(시각 바꿈·행 지움·복제)로 나눠 셈, 칸당 최대 2000거래 표본. 메시지 인계는 재지 않음(주입이 MESSAGE 행을 바꾸지 않고 읽지도 않음) | — | 보고만(`protocolSideEffect`) |
| FM 주 칸 | 같은 키 정상 (로그 처리시간, 거래 시작 간격) 쌍(간격 열은 `signed_log1p` = 부호 × log(1 + |값|)으로 바꾼 뒤 KDE — 음수 간격도 부호를 지킨 채 같은 눈금, `validity.FM.gapTransform`) 절반으로 2차원 KDE, 밀도 하위 5% 밖 = 관계 밖. 다른 절반이 바닥값. 정상·키 기준값은 주입 행과 같은 행 집합(2행 이상 거래의 첫 행이 아닌 행). 분모 = 모든 주입 행(KDE를 못 맞춘 키·정상 행이 모자란 키의 행은 "관계 안 깨짐"으로 셈). 처리시간이 실제로 바뀐 행 비율(1ms 이상, `elapsedChangedShare`), START가 움직인 행 수(`rowsStartMoved`, 0이어야 함), 첫 행이 아닌 주입 행 수(`rowsNotFirstOfTransaction`), 순위 상관 절댓값 비교, 열별 단일 값 AUC, 다른 쌍(선행 간격·선행 처리시간 비)도 보고 | 관계 밖 비율 ≥ 15%이고 순위 상관이 정상보다 약함 | 막음 |
| FM 창 칸(2026-12-12 사용자 결정) | `numalogic/feature_mismatch_window`·`feature_mismatch_window_elapsed`: 같은 키 정상 활동 분의 (분당 유입, 분당 완료) 절반으로 2차원 KDE, 행 칸과 같은 숫자(하위 5%, 키당 30~2000분). 주입 분 = 생성기가 유입이나 완료를 목표로 잡은 사건 분. KDE를 못 맞춘 키(분 부족, 값이 하나뿐·퍼짐이 0)의 분은 "관계 안 깨짐"으로 세고 그런 키 수를 `keysNotJudged`에 기록 | 관계 밖 비율 ≥ 15%이고 키 중앙 기준 순위 상관이 정상보다 약함 | 막음 |

- 세부 유형(protocol `validity.subTypes`, 2026-12-12 사용자 결정): 4대 분류 안에 1-a 건수 급증, 1-b 처리시간 급증, 2-a 먹통, 2-b 급감, 3-a 처리시간 점진 증가, 3-b 처리량 점진 감소, 4-a 유입·완료 불일치, 4-b 처리시간·결과 불일치, 4-c 경로 불일치(DeepAlign 칸, 아래 4-c 항목). 모든 칸에 `subType`. 공통 G1~G6은 그대로, 세부 유형마다 모양 검사 하나(G7 종류, 4-a·4-b는 FM + GR). 칸을 세부 유형에 붙여도 그 칸의 판정은 그대로(`zero_drop_global`은 2-a 주 칸 미통과로 남음)
- 4-b 대상 제외(protocol `validity.subTypes.types.4-b.excluded`, 사용자 2026-12-12 밤): "대상에서 제외(사용자 12/12) — 이 자료는 실패 행이 하루 1행 수준이라 처리시간·결과 짝 어긋남을 만들기도 검사하기도 어려움". 세부 유형 표의 4-b 판정은 `excluded`(통과·만들지 못함 어느 쪽으로도 세지 않음), 4-b 칸·정의·검사는 그대로 두고 결과는 기록으로 남김(platform_low·PyGOD 칸은 참고 칸, 세지 않음). 대상은 8개(1-a·1-b·2-a·2-b·3-a·3-b·4-a·4-c). 4-b 검사 보강안은 사용자 결정 항목에서 내리고 기록만 남김
- 세부 유형 표: `validity.json`의 `subTypes`, 여러 파일을 합칠 때 `python -m research.evaluation.model_selection.subtype_report <validity.json ...> [--csv out.csv]`(만든 때가 나중인 파일이 같은 칸을 덮음). 판정: 공개 생성기 칸(바꾼 정도가 자체가 아닌 칸)이 모든 판정 점에서 상태 통과 + 모양 검사 통과 → "공개 생성기로 통과", 자체 칸만 → "직접 구현으로만 통과", 없음 → "만들지 못함", protocol에서 대상에서 뺀 세부 유형 → `excluded`(protocol 문구, 칸 목록은 그대로 기록). 모양 검사 없이 통과한 칸(행 칸, GR 전 결과)은 따로 적고 세지 않음. 칸마다 시도 번호(protocol 칸 `attempt`, 없으면 1)를 `attempts`에 남김 — 다시 시도한 칸은 새 칸이고 앞 칸 결과는 그대로. protocol 칸에 `shapeCheckByConstruction: true`가 있으면(생성기가 목표 평균을 맞추고 실현이 분마다 목표를 맞춰 G7이 구성상 1인 칸: `numalogic/sudden_spike_count`, `numalogic/sudden_spike_count_elapsed_mean`) "크기 맞춤으로 통과 — G7은 구성상 1, 실현 확인만 함"(`passingByConstruction`)으로 따로 적고 세지 않음. 4-a·4-b 창 칸은 GR에 떨어지는 분 기록(`landing.recorded`)이 있어야 셈. 여러 파일은 만든 때 순서(`createdAt`, 없으면 파일 시각)로 합쳐 인자 순서와 상관없음. `createdAt`이 없는 파일, protocol 버전이 다른 파일을 섞으면 경고(`SubtypeMergeWarning`). 평가 파일도 받음(평가 날 표: `recheck_pass` + 평가 구간 G7·AB·GR) — 튜닝 파일과 평가 파일을 한 표에 섞으면 오류(`SegmentMixError`), 구간마다 따로 냄. `sources` 열에 칸마다 결과를 가져온 파일. `--cells-csv <파일>`: 칸별 표(세기 점을 합친 칸 하나에 한 줄) — `use`(셈 = 세부 유형 표의 통과 칸 목록에 든 칸 / 참고 칸), `reasonNotUsed`(대상 제외 → 정의 적합 미확인(`definitionFitText`) → G7 구성상 1 → 참고 역할 → 점마다 막힌 검사와 값, 또는 상태는 통과인데 모양 검사가 없거나 미통과), `points`(점별 상태). 결과 파일과 protocol만으로 만들고 판정은 바꾸지 않음
- 4-c 경로 불일치(protocol v13): DeepAlign `apply_to_case`의 Rework·Insert·Attribute를 거래에 놓음(사례 = 한 거래의 PROCESS 행을 START 순으로, 활동 = PROCESS_ID, 사건 속성 = CHANNEL_ID, 새 순서를 DEPEND_PROCESS_ID 사슬로 씀). 사건(한 키의 10분)마다 그 키 행이 구간 안에서 시작하는 거래에 anomaly_p 확률로 적용. 나머지 여섯 종류(SkipSequence·Early·Late·Replace·SkipAndInsert·Skip)는 원본이 3단계(Skip은 5단계) 미만 사례를 그대로 두는데 이 자료 거래는 거의 모두 2단계라 만들지 않음. 칸은 값 칸과 떨어져 있음(protocol 칸 `judgedBy: serverRules`): 검증 묶음만 만들고(`default_cells(server_rule_cells=True)`), 가치 모델 평가 입력(창·행 단위)을 만들지 않으며 주장하지 않음. 막는 검사: G1·G2·G3 + G7 `path_mismatch`(사건마다 적용한 거래 중 구조가 학습에 없던 것이거나 필수 단계가 빠진 거래 비율, 중앙값 0.75 이상·0.5 이상인 사건 0.9 이상) + GR 4-c 부분(바뀐 거래가 닿은 대상 키의 활성 분 값이 학습 p1~p99 안 비율 0.9 이상, 대상 키가 아닌 끼워 넣은 단계는 따로 셈). 보고: `serverRuleDetection`(바뀐 거래에서 서버 규칙 — 선행 단계·필수 단계·경로 불일치 — 이 새로 걸린 비율과 경로를 못 만들어 보류된 비율, 깨끗한 거래 2000건 표본의 같은 값). G7이 구성상 1인 칸(`shapeCheckByConstruction`): Insert(원본이 없는 이름 'Random activity k'을 넣음)와 Rework(학습 거래는 2행 이하이고 같은 단계 반복이 없어 A B A B는 늘 새 구조). Insert만 정의상 모양으로 셈(`byConstructionCounted: GR+serverRules`, 2-a·2-b의 급변 검사 방식과 같은 꼴): 모든 판정 점에서 GR 통과 그리고 바뀐 거래의 서버 규칙 걸림 ≥ 0.9, 깨끗한 표본 걸림 ≤ 0.01(`validity.G7.path_mismatch.countedByConstruction`). 표기 "공개 생성기로 통과 — 정의상 모양, 실현 확인 + GR 확인". Rework는 세지 않음. 한계: 끼워 넣는 단계가 학습에 없는 새 이름이라 이미 있는 다른 단계로 잘못 가는 실제 라우팅 오류보다 쉬운 모양. Attribute: 원본에 두 방법이 있음 — `apply_to_case`는 값 전체에서 다시 뽑아(원래 값이 나올 수 있음) 이것을 씀(주어진 거래에 놓는 방법), `apply_to_path`(원본 자료 생성기가 쓰는 방법)는 평소 뒤따르는 값을 빼고 뽑아 늘 바뀜 — 이 자료(단계마다 채널 1개, 채널 값 2개)에서는 G7이 구성상 1이 됨. `apply_to_case`의 G7 기대값은 1 − 3/8 = 0.625(뽑기 확률로 정해지는 값). 서버는 같은 PROCESS_ID가 재시도 번호 0으로 둘 있는 거래(Rework)를 판정하지 않고 보류함(not_ready) — 실제 자료에는 이런 중복이 없어 보고만 함
- 4-a·4-b 재도전(protocol v12): 처리시간을 키 관계와 상관없이 다시 뽑거나 퍼뜨리는 공개 생성기(ADBench dependency·local, GutenTAG variance)는 퍼짐을 키울수록 FM 관계 밖 비율이 오르고 GR 범위 안 비율이 내려가 두 기준이 맞섬 — `gutentag/feature_mismatch_variance_frontier`로 실제 파이프라인에서 확인(참고 칸). `gutentag/feature_mismatch_platform_low`(처리시간을 키의 평소 범위 안 낮은 분위 상수로 두는 GutenTAG platform)는 막는 검사를 통과하지만 처리시간 한 열만으로 갈리고(FM `columnAuc`) 결과 열은 바뀌지 않아 정의 적합을 보이지 못함 → 참고 칸. protocol 칸에 `definitionFitUnconfirmed: true`가 있는 참고 칸이 통과하면 세부 유형 표의 `passingFitUnconfirmed`에 적고, 세부 유형이 만들지 못함이면 "만들지 못함(정의 적합 미확인 칸 있음, 사용자 판단 대기)"으로 씀. 세부 유형 표는 칸 역할을 결과 파일이 아니라 지금 protocol에서 읽고(`definitionFitUnconfirmed` 칸은 늘 참고), 결과 파일에 적힌 역할이 다르면 `SubtypeRoleWarning`을 내고 `roleChanged`에 적음. 4-b 이름은 처리시간·결과 불일치인데 행 FM 쌍(처리시간, 거래 시작 간격)에 결과 열이 없음(이전 4-b 칸도 같은 쌍). 4-a는 유입과 완료가 같은 행의 시작·끝이고 처리시간이 분보다 훨씬 짧아, 평소 범위 안에서는 분 경계를 넘길 행이 거의 없어 완료만 줄일 수 없음(창 집계 `windows.aggregate_fast`·서버 규칙: 끝 시각이 없는 행도 시작 분의 완료로 셈). 숫자 근거는 연구 기록에 둠. 시도 5(다른 공개 생성기, protocol v13 그대로): `pygod/feature_mismatch_contextual`은 값을 퍼뜨리지 않고 같은 키의 실제 처리시간 중 그 행에서 가장 먼 값으로 바꿔(PyGOD contextual outlier) 값 하나하나는 평소 범위 안이고(GR) 거래 안 자리와의 관계만 깨짐(FM). 처리시간 위치(한쪽 AUC, FM `columnAuc` 약 0.5)로는 갈리지 않음; 양쪽 꼬리 비율은 정상의 2~3.5배(GR 범위 밖 비율), 양쪽 방향 단일 값 검사는 실행에서 재지 않음. k는 튜닝 실행 전에 적은 규칙으로 학습 구간 모의에서 정함(`pointChoice`). 결과 열은 여전히 바뀌지 않음(위 4-b 이름 문제 그대로) → platform_low와 같이 `definitionFitUnconfirmed`(정의 적합 부분 확인, 세지 않음). 시도 6 `pygod/feature_mismatch_contextual_result`: 원형이 속성 벡터를 통째로 바꾸므로 벡터를 (처리시간, 실패 여부 0/1, 키 안 표준화)로 두고 결과 묶음(STATUS·SUCCESS/ERROR/TOTAL_COUNT)을 함께 옮김. 응답 코드는 거래(TRANSACTION) 열이고 범주형이라 쓰지 않음. 옮긴 (처리시간, 결과) 짝은 그 키의 실제 짝이라 짝 자체는 구성상 어긋나지 않고, 판정 쌍에 결과 열이 없어 정의를 판정하지 못함. 튜닝 날 결과가 바뀐 행 0(뒤 행의 F가 구간마다 1행뿐) → 세지 않음(`definitionFitUnconfirmed`). 이 시도들 뒤 4-b는 사용자 결정으로 대상에서 제외(위 4-b 대상 제외 항목) — 시도 1~6 칸과 결과는 기록으로 남김
- GR(4-a·4-b, 막음, 2026-12-12 사용자 승인): 생성기가 바꾼 값이 학습 구간 키별 p1~p99 안에 든 비율 ≥ 0.9(창: 목표가 있는 채널의 분 값, 행: 주입 행 처리시간). **세부 유형이 4-a·4-b인 칸 전부**에 걸림(역할과 상관없이 — 예: 4-b 보조 `adbench/adbench_local`). 학습 값 30개 미만 키의 값은 범위가 없으므로 "범위 밖"으로 셈(막는 쪽, `valuesNoKeyRangeCountedOutside`·`keysNotJudged`), 값이 없는 창 분(NaN)은 빼고 수를 기록(`windowMinutesNoValue`, 비율 `windowMinutesNoValueShare`는 기록만). **늦춘 행이 떨어지는 분**: 창 칸은 사건 구간 밖에서 사건이 바꾼 행이 끝나는 분(늦춘 완료가 떨어지는 사건 끝 + 1분 등, `injection.landing_bins` → 캐시 `landing_bins.parquet`)의 완료 수와 처리시간 p95도 같은 범위로 판정. 사건 구간 값과 **따로** 판정해 둘 다 0.9 이상이어야 통과(`inRangeShare`·`values`는 구간 값만, 떨어지는 분은 `landing.inRangeShare`·`landing.pass`). 이 기록이 없거나 한 칸의 일부 배치에만 있는 창 캐시는 GR 미통과(`landing_minutes_not_recorded`). 처리시간을 늘리며 시작 시각을 앞당겨 사건 앞 분의 유입이 바뀐 것은 `landing.startMoved`에 기록만(판정에 안 넣음), 그 행의 `changed`에 `startTime`. 행 칸은 바뀐 행을 끝나는 곳과 상관없이 행 단위로 보므로 따로 셀 분이 없음. 같은 비율을 놓는 구간의 깨끗한 값으로도 냄(`normalInRangeShare`, 숫자 근거)
- 1-b G7(`G7.sudden_spike_elapsed`, 2026-12-12): `numalogic/sudden_spike_count_elapsed`의 막는 G7은 처리시간 배수 — Spike G7과 같은 단위(창, 생성기가 목표로 잡은 분)·같은 숫자로 사건별 실현 분당 처리시간 p95 평균 ÷ (k × 키 처리시간 p95 중앙값, 사건 열 `g7_target_elapsed`). 건수 부분은 `countPart`로 기록만(1-a 근거). ADBench Global(행)은 강도 배수 k가 없어 적용하지 않음. 목표 분 중 값이 없는 분 수를 기록(`targetedMinutes`·`targetedMinutesNoValue`, 평균에서 빠짐). 시도 2 `numalogic/sudden_spike_count_elapsed_mean`은 처리시간 크기를 건수처럼 산술 평균 기준으로 맞춤(시도 1 칸 결과는 그대로) — G7이 구성상 1이라 세부 유형 표에서 세지 않음. 시도 3 `gutentag/elapsed_spike_amplitude`는 행 처리시간에 종 모양 배수를 실제로 곱한 결과를 재므로 G7이 따로 잼(`realize.multiply_elapsed`)
- AB 급변 검사(`validity.AB`, protocol v11, 2026-12-12 사용자 결정 (나)): 2-a·2-b에서 막음, 3-b는 숫자만 기록(`recordOnly`, `wouldPass`). 사건마다 ① 도달 — 사건 첫 2분 안에 상수 목표 수준인 분이 있음(먹통: 주입 전 유입이 있던 분이 0건, 급감: 실현 ÷ (분수 × 키 중앙값) 0.75~1.25; 생성기의 분별 목표는 쓰지 않음), 도달 사건 비율 ≥ 0.9 ② 첫 구간 변화 비율 — 사건 직전 10분 깨끗한 유입 평균 N에 대해 (N − 첫 2분 평균) ÷ (N − 사건 전체 평균), 사건 중앙값 ≥ 0.75(이상적 계단 1, 길이 L분 직선 감소는 약 3/(L+1): 3-b 약 0.05, 10분 경사 0.27, 4분 이상 경사는 0.75 미만). 같은 비율을 같은 분의 주입 전 값으로도 기록(`earlyShareCounterfactualMedian`). 튜닝 구간 + 평가 구간(평가 날 세부 유형 표용, 칸 상태에는 안 들어감). platform 칸(`gutentag/zero_drop_platform`, `gutentag/sharp_drop_platform`)은 `shapeCheckByConstruction` + `byConstructionCounted: AB` — 모양이 정의상 계단이라 AB까지 통과해야 세고, 표에는 "공개 생성기로 통과 — 정의상 모양, 실현 확인 + 급변 확인"(`passingByDefinition`). 2-a·2-b 칸은 AB 결과가 없으면(그 전 결과) 모양 검사로 치지 않음
- 3-b G7(`G7.gradual_decline`): 3-a와 같은 꼴을 감소 방향으로 — 사건 안 분 순서와 실현 유입의 순위 상관 ≤ −0.8, 끝 6분 평균 ÷ (분수 × 키 중앙값) 0.75~1.25. 기록만: 끝 목표(분수 × 키 중앙값)가 분당 3건 미만인 키·사건 수(`keysEndTargetBelow3PerMinute`·`eventsEndTargetBelow3PerMinute`) — 그런 사건은 끝 배수가 정수 반올림으로 1/3 이상씩 움직여 약한 검사(`endRatioNote`)
- 3-a G7(`G7.gradual_drift`, protocol v10): 끝 배수의 목표를 3-b처럼 상수(k × 키 처리시간 p95 중앙값, 사건 열 `g7_target_elapsed`)로 — `numalogic/gradual_drift`·`gutentag/drift_mean_creep`. 그 열이 없는 교차 칸은 생성기의 분별 목표 그대로(`eventsGeneratorEndTarget`)
- 후보 칸(`candidate`): 주 칸처럼 막는 검사로 상태(`pass`·`pass_no_observation`·`validity_failed`)를 정하지만 결론에는 쓰지 않음(사람이 올려야 씀). GutenTAG 교차·참고 칸은 `reference_cell`이고 `statusIfUsed`(주 칸이었다면의 상태)를 함께 적음
- `--cells <정규식 ...>`: 칸 id에 맞는 칸만 만들고 검사(예: `--cells '^gutentag/' 'numalogic/feature_mismatch_window'`). 없으면 모든 칸(기존 동작). 아무 칸에도 안 맞는 식은 오류. 교차·참고 칸은 `--roles`에도 넣어야 만들어짐
- Numalogic 창 칸의 조리법은 protocol 칸 항목의 `recipe`(columns·direction·sign·length·kind)로 바꿀 수 있음(코드 수정 없이; 생성 환경에 `--recipes`로 넘김)
- 칸 상태: `pass`(막는 검사 모두 통과, 사례 있음) | `pass_no_observation`(통과, 그 칸 값과 같은 종류의 고객 사례 없음 또는 비교 판단 못 함) | `validity_failed`(막는 검사 하나라도 실패 — 남은 재시도 기록) | `reference_cell`(교차·참고·대체 칸, 또는 평가 구간 재확인 실패). 평가 구간 결과는 `recheck_pass` | `reference_cell`(교차·참고·대체 칸은 늘 `reference_cell`)
- `--attempt` 범위(1~3)는 주입을 만들기 전에 확인함
- 같은 시도·같은 설정으로 다시 돌리면 예외로 실패한 묶음만 다시 만듦(`retry_failed`: 칸이 이미 찼거나 묶음 시도 상한에 닿았어도 실패한 묶음은 다시 시도). 설정(protocol 해시·분할·자료·칸 목록 등)이 바뀌었으면 같은 시도 폴더를 쓰지 않고 멈춤(`injection_cache_settings_differ`, 종료 코드 2) — 설정을 고쳤으면 `--attempt`를 올림
- 서버 실행(사용자 승인 뒤, 1단계): `python -m research.evaluation.model_selection.run_eval --bundle validity --plan main --process <PROCESS.csv> --splits <splits.json> --gen-python <생성 환경 python> [--seeds 11] [--attempt 1] [--burst <burst.npz>] [--observed-case <case.npz> ...] [--transactions <TRANSACTION.csv>]` → 같은 명령에 `--segment eval`로 평가 구간 재확인. `--transactions`를 주면 프로토콜 부작용 검사가 인터페이스(필수 단계·경로)까지 봄(없으면 선행 단계·시각 순서만). 관측 사례 만들기: `external.rq34 customer-burst ... --day <날짜> --window <HH:MM-HH:MM> --label <이름> --cause <원인 글> --shape spike|level_shift --compare-type sudden_spike|none [--baseline-days <날짜...>] [--baseline-window <HH:MM-HH:MM>] [--min-multiple <배수>] --out <case.npz>` — 비교 기준 날·시간대를 주면 "전환 전 정상 대비 전환 뒤 배수"가 됨. 날짜는 Git 밖 인자로만. 평가 구간 날은 거절하고, 학습·튜닝 밖 날(분할에서 뺀 날 포함)은 받되 `inSplit: outside`로 표시(`inSplit` = 사례에 쓴 날이 학습·튜닝·밖 어디인지). 칸 역할 기본 = 주·보조·대체(`--roles`로 바꿈), 입력은 B·Bx만 만듦. 주입 캐시 `cache/validity/<안>/a<시도>/s<시드>/<구간>/`

### 타당성 결과 파일(`runs/validity/<안>/<구간>/s<시드>/a<시도>/`, B 작업이 읽는 형식)

- `validity.json`: `version`(validity-v1), `plan`, `segment`, `seed`, `attempt`, `protocolVersion`, **`adbenchEquivalence`**(protocol `injection.adbench.equivalence`를 그대로 옮김 — 지금은 `status: verified`. `unverified`일 때만 ADBench 칸 결론에 "원본과 동등성 미확인"을 함께 적음; 사건 표·결론 표의 `adbenchEquivalence` 열과 주입 묶음 기록 `adbench.equivalence`도 이 값을 따름), `fallbackSwitches` = {`zero_drop`: {`active`, `points`(G7 실패한 주 칸 점), `mainFailedG7`[칸 id], `fallbackCells`[쓰게 된 대체 칸 id]}}, `thresholds`(protocol `validity` 전체), `cells` = {칸 id: {`status`, `blockingFailed`[검사 이름], `role`, `userType`, `generator`, `type`, `point`, `pointKind`, `input`, `variant`, `modification`, `causeCard`, `causeFit`, `attempt`, `retriesLeft`, `events`, 대체 칸만 `statusIfUsed`(주 칸으로 쓸 때의 상태)·`fallbackActive`, `checks` = {`G1`…`G7`, `FM`: 값과 `pass`(true·false·null = 해당 없음)}}}, `strengthCurve`[행], `causeCards`[행], `nonNormalRows`(구간·상태별 건수), `build`(주입 시간·칸 상태), `settings`
- `cells.csv`: 칸마다 한 줄 — `cell, status, role, userType, generator, type, point, pointKind, input, modification, causeFit, statusIfUsed, fallbackActive, events, attempt, retriesLeft, blockingFailed, G1, G2_impossible, G2_discardShare, G2, G3, G3_nothingInjected, G4_preview, G4_floor, G5_auc, G5_outside, G5, G6_overlap, G7, G7_value, FM, FM_relationOut, FM_elapsedChanged, batchesFailed, failRows_min, failRows_median, failRows_weakShare` (마지막 셋은 창 FM 실패율 칸만: 사건별 만든 실패 행 수의 최소·중앙값과 2건 이하 사건 비율, 보고만 — `validity.json` 그 칸의 `failedRows`)
  - 끝 세 열 `PE_unitsJudged, PE_newShare, PE_newServerShare` = 프로토콜 부작용(보고만): 판정한 거래 수, 주입으로 새 위반이 생긴 거래 비율(시각 순서 포함), 서버 규칙 위반만의 비율
- `summary.csv`(UTF-8 BOM, 칸마다 한 줄, 결과 보기 전에 정한 열 — protocol `validity.summaryColumns`): `cell, userType, type, generator, role, point, status`(통과 / 통과(관측 근거 없음) / 미통과 / 참고 / 재확인 통과)`, statusCode, blockingFailed`, 막는 검사마다 "잰 값 / 기준 / 판정"(`G1, G2, G3, G5, G7, FM` — 예 `G7` = "실현 배수 중앙 0.93, … / 0.75~1.25, … / 통과", 그 칸에 없는 검사는 "해당 없음" 또는 빈 칸), 보고 값 `G4_strength`(σ·배수 중앙, 미리보기 / 바닥), `G6_case`(주 사례 겹침 또는 사유), `G6_extraCases`(더한 사례별), `FM_relationOut`, `failedRows`, `protocolSideEffect`(판정 거래, 새 위반 비율, 서버 규칙 비율, 종류별 새 위반 수), `causeFit`. 이 파일만 보고 "이 칸이 왜 그 유형으로 볼 수 있는지"를 읽게 함
- `validity.json`에 더한 것: 칸마다 `protocolSideEffect`(출처 `changed`·`removed`·`clone`별 `before`·`after`·`new` 종류별 거래 수와 비율, 표본 여부), 최상위 `protocolSideEffect`(정의·서버와 다른 점·뽑은 규칙 수), `observedCases`(사례 이름·원인·`inSplit`·모양·견준 유형, 숫자만)
- `strength_curve.csv`: (생성기, 유형, 변형, 입력) × 강도 점 — 규칙 글, σ 거리·배수(놓는 구간·학습)의 중앙값, 정상 분위, 미리보기·바닥값·단위, AUC, 정상 밖 비율, 상태
- `cause_cards.csv`: 칸(생성기, 유형, 변형, 입력)마다 대응 항목, `causeFit`, 원인 카드(`card_fault`·`card_value`·`card_direction`·`card_duration`·`card_size`·`card_reading`)
- B 작업에서 쓰는 법:
  - 튜닝·평가 파일은 칸 id(`cells`의 키, 사건 표 `cell` 열과 같음)로 잇는다. 결론 칸 = 사건 표 `claim`이 참(참고 점·교차·참고·대체 칸은 `claim` 거짓 — 참고 점 칸은 상태가 `pass`여도 `claim`으로 거름)이고, 튜닝 상태가 `pass`·`pass_no_observation`이며, 평가 상태가 `recheck_pass`인 칸. 평가가 `reference_cell`이면 참고 칸으로 내림
  - Zero-Drop 대체 전환은 **튜닝 파일만 읽는다**: 튜닝 `fallbackSwitches.zero_drop.active`면 `fallbackCells`의 대체 칸을 그 점의 주장 칸으로(튜닝 상태는 `statusIfUsed`), 결과에 "자체" 표시. **평가 파일에서는 그 대체 칸의 상태(`statusIfUsed` = 자기 G2·G3·G7 재확인)만 읽는다** — 평가 파일은 전환을 정하지도 옮겨 적지도 않음(`fallbackSwitches.zero_drop.decidedIn = tune`, `fallbackActive` 없음). 평가 값이 결론 칸을 고르지 않게 하려는 것
  - 시도가 여럿이면 가장 큰 `a<시도>` 폴더가 최종. 재시도는 모든 칸을 새 캐시(`cache/validity/<안>/a<시도>/…`)에 다시 만든다(실패 칸만 고르지 않음)
  - `settings.protocolSha256`이 ML 실행 결과의 `runSettings.protocolSha256`과 같아야 같은 protocol로 만든 주입임
  - 칸의 `causeFit`이 `weak`이면 결론 문장에 함께 적음

## 재설계 B: 고정 규칙 기준선·제외·자정·결론 칸·강도 곡선

### 고정 규칙 기준선(`fixed_rules.py`, protocol `fixedRuleBaselines`) — 후보가 아니라 비교 열

- **하드 규칙 5개**(켜진 것: 처리 상태, 음수 처리시간, 성공인데 오류 건수, 건수 보존, 거래 실패; 등록 안 된 인터페이스는 꺼짐): 판정은 서버 함수를 그대로 부름(`detector.hard_rules.evaluate_*`, 거래 실패는 `detector.relation_graph.pick_transaction_row`로 거래마다 실행 행을 고른 뒤 `evaluate_transaction_failed`). 같은 입력은 한 번만 부르고 결과를 나눠 씀(행마다 부른 결과와 같음 — 시험)
- 거래 실패 입력 = TRANSACTION 표의 응답 코드 열(글자 그대로 읽음, `RESPONSE_MESSAGE`는 읽지 않음). 결과에는 거래마다 참·거짓만 남기고 코드 값은 결과·로그 어디에도 내지 않음(시험). 성공 코드 목록 = 서버 기본값 `detector.hard_rules.TRANSACTION_FAILED_SUCCESS_CODES`(결과 `successCodes`에 출처 이름만). 파일 한 행 = 실행 하나(실행 id 열이 없어 빠진 실행 id 0개)
- **규칙 추천 p95 고정 규칙**: 제품의 추천 함수(`recommend()`)는 부르지 않고 그 안에서 쓰는 순수 함수만 씀 — `rule_v3_capture.split_avoiding_held`(학습 구간 행을 기준·현재로 나눔) → 키(PROCESS_ID, 어댑터)마다 `field_value`·`p95` → `threshold_values.fixed_threshold`(제품 표시 자릿수) → 규칙(`처리시간 > p95`, 범위 = 그 키) → `soft_rules.in_scope`·`evaluate_soft_rule`로 행마다 판정. 기준 값 20개 미만·현재 값 없음·기준 값이 모두 같으면 그 키는 규칙 없음(이유별 수를 `p95.keysWithoutRule`에). 메모리: 서버의 첫 단계(`eligible`)가 S 행만 남기므로 S 행과 필요한 열만 넘기고, 나눈 뒤 바로 (범위, 처리시간)으로 줄임 — 모든 행을 넘긴 서버 경로와 같은 판정선(시험). 서버의 보류 창 규칙으로 빠진 행 수는 결과 `p95.heldWindowExcludedRows`(`heldWindowExclusion`에 자세히)
- 경보 tick: 행의 END 분 + 1(END 없으면 START 분 + 1). 사건은 그 키의 [시작+1, 끝+W]에 경보가 있으면 잡음(그 사건의 주입 행이 같은 라벨 구간 안에서 울렸는지도 따로 `detectedByInjectedRow`). 강도 곡선 표의 고정 규칙 열 옆에 "주입 행으로 잡은 비율"(`*_byInjectedRow`)과 깨끗한 평가 구간의 비주입 경보 수(채점 날당·달력 날당)를 함께 실음. p95 규칙은 원리상 정상 행의 약 5%에서 울리므로 "잡음" 비율이 부풀려짐(표 `fixedRuleNote`)
- **예산 밖**: 고정 규칙은 제품처럼 울리는 그대로라 하루 경보 예산을 맞추지 않음. 사건 재현율·비주입 경보 수/일을 "예산 밖" 열로 따로 싣고 모델 순위에 넣지 않음
- 실행: `run_eval --bundle fixed-rules --plan main --process <PROCESS.csv> --transactions <TRANSACTION.csv> --splits <splits.json> --gen-python <생성 환경 python> [--seeds ...]` → `runs/fixed/<안>/s<시드>.json`(+ `.tune_events.parquet`·`.eval_events.parquet`). 주입 캐시는 모델 실행과 같은 것을 씀

### 분석 표(판정에 안 씀) — 규칙 문턱 올리기·같은 경보 수 비교

- **규칙 문턱 올리기**(`rule_thresholds.py`, `run_eval --bundle rule-thresholds`, 인자는 `fixed-rules`와 같음): 규칙 추천 문턱은 **p95와 p99를 늘 나란히** 보임(p95만 보지 않음; 나머지 문턱은 보조). p95 규칙과 같은 나눔·범위·최소 개수·표시 자릿수·서버 판정으로 숫자만 바꿈 — p99·p99.5·p99.9(서버 분위 정의 (n-1)p, Decimal 50자리; p=0.95면 `rule_v3_capture.p95`와 같음), 키 최댓값 × 1·1.2·1.5·2·3(`fixed_rules.fit_elapsed_rules`, `fit_p95`는 그 p95 경우). 평가 구간 비주입 경보(행·묶음, 실제 실패 창 안·밖, 채점 날당)와 칸별 사건 재현율(주장 사건·모든 사건·주입 행) → `runs/rule_thresholds/<안>/summary.json`(수만, 키 이름 없음; 행 기록 없이 건너뛴 주입 묶음 수 `batches.<시드>.batchesWithoutRowRecord`)
- **같은 경보 수 비교**(`budget_compare.py`, `python -m research.evaluation.model_selection.budget_compare --runs <runs> --plan <안> --out <폴더>`): 저장된 창 결과(깨끗한 점수 `.clean_scores.npz`, 사건 tick, `_units`의 `excluded` 열)로 하루 예산 6·12·24·48·96·192에서 판정선을 다시 맞춤(예산 규칙·1% 상한·자정 보호 구간 그대로). 두 방법: `tune` = 튜닝 구간에서 맞춤(배포에서 할 수 있는 방법, 24는 창 주 판정선 guardRefit24와 같음 — `reproducesMain`으로 확인), `eval` = 평가 구간에서 맞춤(평가 정보를 쓰는 참고값, 모델마다 평가 날 경보 수가 같아짐). `alerts_<안>.csv`·`cells_<안>.csv`·`summary_<안>.json`

### 채점 제외·경보 수

- **실제 실패 제외**(`scoring.exclusion`): S가 아닌 행이 걸친 창에 더해, 거래 실패 규칙에 걸린 거래의 행(STATUS가 S여도)도 실제 실패로 봄 — 그 행은 행 틀 채점에서 빠지고, 그 행이 걸친 창은 창 틀 채점에서 빠짐. 제외 표시는 주입 전 깨끗한 자료로 정하므로 **주입한 F 행은 계속 채점함**(시험). 수는 결과 `cleanUnits`·`excludedRowsByTransactionOnly`·`dataInfo.transactionFailure`(거래 실패만으로 빠진 tick 수 `ticksExcludedByTransactionOnly`)
- 행·창 실행은 `--transactions`가 있어야 함(빠른 확인만 `--allow-no-transactions`). 거래 파일을 줬는데 읽은 거래가 0건이거나, 표본으로 뽑은 거래 id(최대 20,000개)가 PROCESS 거래 id와 하나도 겹치지 않으면 멈춤(종료 코드 2, `transactions_empty`·`transactions_do_not_match_process`)
- **채점 날 수**(`scoring.alertsPerDay.scoredDays`) = 그 구간에서 실제로 채점한 벽시계 시간 ÷ 24시간 = 대상 키 중 하나라도 평가 가능한 tick이 있는 서로 다른 분 수 ÷ 1440. 키별로 빠진 tick(실제 실패)은 분모에서 빼지 않음(`Base.scored_days`)
- 하루 경보 수: 채점 날당 값(`episodesPerScoredDay`, 주 값)과 달력 날당 값(`episodesPerDay`, 참고)을 함께 냄. `final.json`의 RQ 옆 경보 수·추천의 경보 상한·창 추천의 기준선 경보 비교는 채점 날당 값(달력 값은 옆에 참고)
- 판정선 예산도 채점 날 기준: 튜닝 구간에서 허용하는 묶음 경보 수 = 하루 예산(24, 민감도 48) × 튜닝 구간 채점 날 수(결과 `thresholds.budgetDays`). 평가 구간 값은 예산·판정선에 들어가지 않음(시험)

### 자정 보호 구간 세 값(`scoring.midnight`)

- 창 틀 구성·예산마다 결과 `midnight`에 세 값: ① 지금 판정선 그대로, ② 같은 판정선에서 자정 뒤 `midnightGuardMinutes`(30분) 안 tick의 경보를 뺌(`guardDrop`), ③ **튜닝 구간** 깨끗한 단위에서 그 tick을 빼고 판정선을 다시 맞춘 뒤 그 tick을 빼고 채점(`guardRefit`, 창 틀 주 값). `episodes`는 평가 구간 수 그대로이고 튜닝 수는 `tuneEpisodes`에 따로. 평가 구간 값은 어느 판정선에도 쓰지 않음(시험: 평가 점수를 바꿔도 ③의 판정선이 같음)
- 사건의 라벨 tick [시작+1, 끝+W] 중 보호 구간에 드는 tick(자정 전 W분 안에 끝나는 사건)은 ②·③에서 채점하지 않고 나머지 라벨 tick으로 판정. 사건은 보호 구간에 놓지 않으므로 늘 라벨 tick이 남음
- 사건 표 열 `detected_guardDrop<예산>`·`detected_guardRefit<예산>`
- ③ 다시 맞춤의 예산과 ②·③의 날당 경보 수는 보호 구간 30분을 뺀 시간이 아니라 그 구간 전체 채점 시간(채점 날 수)으로 나눔 — 하루 경보 허용량이 보호 구간만큼 조금 넉넉해짐
- **틀마다 주 판정선**(`rqRules.models.mainThreshold`): 행 틀 = `budget24`, 창 틀 = ③ `guardRefit24`. RQ1·RQ2·RQ5·추천·쉬운 시험·설정 고르기가 모두 이 판정선을 씀(모으기에서 `main<예산>` 열로 합침). ③ 값이 없는 옛 창 결과(→ `budget`)나 채점 날당 경보 수가 없는 옛 결과(→ 달력 날당)는 모으기를 오류로 멈춤(`old_results_need_fallback`). 옛 결과를 꼭 읽어야 할 때만 `--allow-old-results`로 풀고, 그때 떨어진 구성 수를 `final.json` `fallbacks`와 터미널 요약에 적음. ①·②는 참고 열

### 결론 칸 고르기(`aggregate.conclusion_cells`, `rqRules.conclusionCells`)

- 결론 칸 = 사건 표 `claim` 참 + 튜닝 타당성 상태 `pass`·`pass_no_observation` + 평가 재확인 `recheck_pass`. 칸 id로 잇고, 시도가 여럿이면 가장 큰 `a<시도>`
- Zero-Drop 대체 전환은 튜닝 파일의 `fallbackSwitches`에서만 읽고, 쓰게 된 대체 칸은 `statusIfUsed`(튜닝·평가)로 판단. 평가 파일의 전환 기록은 읽지 않음
- 타당성 결과의 protocol 해시·분할 해시(`splitSha256`)·자료 해시(`dataSha256`)가 ML 결과와 다르면 오류로 멈춤. 튜닝·평가 타당성 시도 번호가 다르거나 키 수 제한이 다르면 경고(`validity.warnings`). 타당성 결과가 없으면 멈추고, `--allow-unverified-validity`를 주면 주장 칸을 "타당성 미확인"으로 표시해 냄 — 한쪽 파일만 있으면 그쪽에서 실패한 칸은 빼고 이유를 표시
- 결론 칸이 아닌 칸(참고 점·교차·참고 칸, 타당성 실패 칸)은 따로 "참고 표"에
- 표마다 `modification`·`modificationParts`·`causeFit`·ADBench 동등성(`unverified` → "원본과 동등성 미확인")·버림 비율·`batchesFailed`를 함께 실음. 있을 수 없는 행 수는 주입한 행에서 센 값. `causeFit: weak` 칸은 결론 문장에 "원인과 모양의 어울림 약함"

### 강도 곡선 표와 판정 점(`aggregate.strength_table`, `rqRules.strengthPoints`)

- 강도 곡선 표의 열(ML·한 줄 규칙·robust z)은 결론 칸이 아닌 칸(참고 점·교차·참고 칸·타당성 실패 칸)에서는 그 칸의 모든 사건으로, 결론 칸에서는 주장 사건으로 셈(표 `eventsRead`). RQ 옆 값과 판정은 늘 주장 사건·결론 칸만. 쉬운 시험은 주장 사건 기준이라 비결론 칸 줄의 `easy`는 빈 값
- 쉬운 시험은 한 함수(`aggregate.easy_cells`)로만 셈: 칸의 주장 사건에서 틀마다 한 줄 규칙(행은 칸의 입력)의 주 판정선 재현율 ≥ 0.9인 틀이 있으면 쉬운 시험. 강도 곡선 표·RQ1·RQ2·추천이 같은 결과를 씀
- M-운영의 PR-AUC 평균(`tunePrAuc`)과 칸별 PR-AUC 표에는 "입력 A로 다시 계산" 칸을 넣지 않음(자기 입력 칸만)
- (생성기, 유형, 변형, 입력)마다 강도 점별 한 줄: 한 줄 규칙, 키별 robust z, 하드 규칙(예산 밖), p95 규칙(예산 밖), M-운영(행 = 입력 A의 IF 나무 128·표본 512, 창 = trend-IF 같은 설정; ADBench 칸은 바뀐 행에서 입력 A를 다시 계산해 채점 — `injection.adbench.recomputeInputA`, 표기 "입력 A로 다시 계산", 값이 없으면 "값 없음(입력이 다름)". 다른 후보·M-대표는 자기 입력 칸만), M-대표(튜닝 사건으로 고른 모델·설정, 행 = 입력 B)의 사건 재현율과 `easyTest`(한 줄 규칙 재현율 0.9 이상)
- RQ1은 유형마다 **쉬운 시험이 아닌 가장 낮은 강도 점**(결론 칸 중)에서 판정. 그런 점이 없으면 "판정 불가"(`no_non_easy_point`). 이 규칙은 결과를 보기 전에 protocol `rqRules.strengthPoints.multiPointRule`에 적어 둠
- RQ2도 RQ1과 같은 판정 점(유형마다 결론 칸 중 쉬운 시험이 아닌 가장 낮은 점)에서. `sensitivityAllCells`는 결론 칸으로 좁히지 않은 민감도. 창 추천의 기준선 비교 규칙(`rqRules.recommendation.highBaseline`)도 결과 전에 고정
- M-운영 열은 강도 곡선 표뿐 아니라 RQ1(유형마다)·RQ2·RQ5·추천 옆에도 실음(`operational`: 틀별 단독 재현율·채점 날당 경보 수). RQ2 옆에는 운영 행 모델과 운영 창 모델을 병렬(OR)로 합친 값도 함께(`rq2.operationalParallel`, 주 비교와 같은 칸·같은 나눔 규칙)
- RQ1 Feature Mismatch 줄은 둘을 나란히: (가) 주 칸 ADBench Dependency(입력 Bx)의 행 틀 값과 "시계열 틀 채점 안 함(행 최대 20개만 바뀌는 칸)", (나) 보조 칸(Numalogic 창 칸)의 두 틀 비교, 표시 "보조 칸 기준". 이 칸은 STATUS F 행을 만들므로 하드 규칙(처리 상태)이 원리상 잡음. RQ1 FM 판정 문장은 보조 칸 기준이라고 적음
- 주 칸 수정 표기: 생성은 공개 원형, 행에 옮기는 법(처리시간만 행에 옮김)은 구조 변경(`modificationParts`에 부분별로)

### 외부 자료(재사용, 다시 돌리지 않음)

- RQ3의 주 답은 합성 칸의 내부 타당성(G6·결론 칸)이고, 외부 자료 비교는 옆에 싣는 참고값("내부 기준 타당성 + 외부 참고", `rqRules.rq3.main`)
- RQ4는 저장된 외부 결과 JSON을 여러 폴더에서 함께 읽어 다시 계산: `--bundle rq34 --external-dirs <폴더1> <폴더2>`(예: FlowBench를 돌린 폴더와 RE2를 돌린 폴더)
- RCAEval RE2의 RQ3는 이전 판정을 이전 `rq34.json`에서 읽어(`--earlier-rq34 <이전 rq34.json>`; 없으면 `earlier_value_missing`) 그대로 두고, 새 합성 표본과는 요약 통계 3개(중앙값 배수, 정상 p95 넘는 비율, 값 하나 AUC)만 견줌. 양쪽 표본 수·사례 수를 `samples`에 적음
- M-대표가 외부 실행 후보에 없으면 "외부 확인 없음"(`externalCheck`)

### 서버 실행 순서(사용자 승인 뒤)

1. 타당성: `run_eval --bundle validity --plan main --process <PROCESS.csv> --splits <splits.json> --gen-python <생성 환경 python> --seeds 11 --attempt 1 --burst <customer_burst.npz>` → 같은 명령 `--segment eval`
2. 타당성 보고: `runs/validity/<안>/<구간>/s11/a<시도>/cells.csv`·`strength_curve.csv`·`cause_cards.csv` 확인(사람, G1 카드 대조)
3. ML: `run_eval --bundle row --inject-only --transactions <TRANSACTION.csv> ...` → `--bundle row --transactions <TRANSACTION.csv> ...` → `--bundle window --transactions <TRANSACTION.csv> ...` → `--bundle fixed-rules --transactions <TRANSACTION.csv> ...` (→ 필요하면 `speed-row`·`speed-window`)
4. 모으기: `run_eval --bundle aggregate --plan main --runs <runs> [--validity <타당성 runs>]` → `runs/report/<안>/final.json`. `--allow-old-results`는 서버 실행에서 쓰지 않음
   - `protocol.json`이 바뀌었으므로 이전에 만든 주입 캐시·타당성·ML 결과는 다시 만들어야 함(설정 해시가 달라 섞이지 않음)
5. 외부: `run_eval --bundle rq34 --plan main --cache <cache> --process <PROCESS.csv> --splits <splits.json> --flowbench <폴더> --re2 <폴더> --earlier-rq34 <이전 rq34.json> --external-dirs <외부 결과 폴더들> [--burst ...]`

## 모델(`models.py`)

| 틀 | 모델 | 설정 후보 3개 | 비고 |
|---|---|---|---|
| 행 | Isolation Forest | 나무 128·표본 512(운영 기본) / 256·1024 / 64·256 | 서버 `ml:iforest`와 같은 생성 인자·RobustScaler. 시험이 서버 `train_iforest`·`score_iforest_batch`와 같은 점수를 확인 |
| 행 | AutoEncoder(PyOD) | 은닉 (16,8) / (32,16) / (64,32), 10 epoch | RobustScaler 뒤 PyOD 표준화 끔(고정 열 0 나누기 방지). 학습 표본 상한 5만 |
| 행 | ECOD | 없음(1개) | PyOD 식, 경험분포는 학습 자료로 고정(점수가 함께 채점한 묶음에 따라 바뀌지 않게). 시험이 PyOD(학습 + 점 1개)와 같음을 확인. 상수 열은 0점. 모델 시드 없음(시드는 학습 표본 추출만 바꿈) |
| 행 | LOF(novelty) | 이웃 10 / 20 / 50 | 기준 표본 8,192행. 모델 시드 없음(시드는 기준 표본 추출만 바꿈) |
| 창 | trend-IF | IF와 같은 3개 | 서버 `ml:trend-iforest`와 같은 생성 인자. 시험이 서버 학습의 fit 입력·숲과 같은 점수를 확인 |
| 창 | AutoEncoder(6개 창 변수) | 행과 같은 3개 | |
| 창 | LSTM AutoEncoder | 임베딩 8 / 16 / 32, 5 epoch | Numalogic 0.13.2 `LSTMAE` 모델 클래스를 순수 torch 반복으로 학습(Lightning Trainer 안 씀). 입력 W×4 키 z 계열 |
| 창 | 예측 잔차 | 과거 5 / 15 / 29분 | HistGradientBoostingRegressor 2개(유입·p95), 잔차 / 학습 잔차 MAD |
| 기준선 | 한 줄 규칙(행·창), 키별 robust z, 무작위(행·창) | — | 무작위는 (키, tick, 행 id)와 시드의 해시라 깨끗한 채점·묶음 채점에서 같은 값 |

- 점수는 모두 "클수록 이상", 유한값이어야 함(`checked_scores`). 한 단위의 점수는 그 단위에만 달림(묶음 효과 없음 — 시험)
- CPU만 씀: torch 장치 cpu, 실이 수는 `--threads`. GPU 쓰지 않음

## 외부 자료(계획 4절, `external/`, 설정 `external_protocol.json`)

- 설정은 protocol 해시 밖 별도 파일(`external_protocol.json`). 외부 결과의 실행 설정에는 자료별 해시가 들어감: 공통 부분(`version`·`training`·`thresholds`·`scoring`) + 그 자료의 `datasets.<자료>` 부분만(`common.external_sha`). 그래서 IoT-SFC 쪽 글자를 고쳐도 FlowBench 결과의 이어 하기는 막히지 않음. 설명용 표(`note`·`structureMap`·`typeMap`·`metricSubstitutes`)는 해시에 들어가지 않음. 본 평가 결과에는 영향 없음
- **이번 평가에서는 FlowBench만 돌림. IoT-SFC는 돌리지 않음**(파일을 받지 못함, 실제 zip으로 확인하지 못함). 코드는 남겨 두었고 `--datasets iot_sfc`를 명시해야만 돎(`--bundle external`의 기본 대상은 FlowBench만). 두 번째 행 틀 외부 자료 RCAEval RE2(아래 절)도 `--datasets rcaeval_re2 --re2 <폴더>`를 줄 때만 돎
- 같은 규칙: 등록된 모든 후보·기준선(+ trend-IF 모든 키 민감도)과 같은 설정·시드. 판정선은 튜닝 구간 점수로만, 평가 구간은 채점만
- 학습 방식 두 가지(결과·보고의 `trainScope`): `normal_only`(주 값, 계획서 4절) = 학습 구간의 정상 라벨 단위로 학습하고 튜닝 구간 정상 단위의 1% 경보율로 판정선(본 평가가 정상 구간으로 학습하고 비주입 단위로 판정선을 잡는 것과 같은 조건), `unlabeled_all`(민감도) = 라벨을 쓰지 않고 모든 학습 단위로 학습하고 제외 아닌 모든 튜닝 단위의 1% 경보율로 판정선. 시간이 있으면 같은 방식의 하루 24건 묶음 예산도 함께 냄. 라벨은 정상 단위를 고르는 데만 쓰고 설정·모델 고르기에는 쓰지 않음
- 행 가운데 맞춤 중앙값도 그 방식이 학습하는 행에서 냄. IoT-SFC 창의 키 기준값(중앙값·MAD·기대 유입)과 계열 크기 맞춤은 두 방식 모두 학습 날 모든 행에서 냄(서버는 라벨이 없으므로)
- 채점: 라벨 1 = 대상 이상, 0 = 정상, 대상 밖·짝 없는 라벨은 제외(PR-AUC·경보율·판정선에서 빠지고 수만 셈). 값: PR-AUC, 판정선별 단위 재현율·정밀도·F1·정상 단위 경보 비율, 시간이 있으면 하루 정상 묶음 경보 수, 사건이 있으면 사건 재현율·지연, 라벨별 재현율
- 대신 쓴 값: FlowBench는 시간이 없어 하루 묶음 경보·사건 재현율·지연을 낼 수 없음 → 정상 단위 경보 비율과 단위 재현율로 대신
- 결과: `runs/external/<자료>/<틀>/<학습 방식>/<묶음>/<구성>.json`(+ `.scores.npz`), 실행마다 상태 파일 `runs/external/external_status_<해시>.json`. 이어 하기·다른 설정 거부 규칙은 본 평가와 같음(종료 코드 2). (자료, 틀, 학습 방식, 묶음)마다 폴더가 달라 워크플로·학습 방식별로 프로세스를 나눠 나란히 돌릴 수 있음(캐시 없음, 원본 parquet은 읽기만)

| ESB(이 틀) | FlowBench(Hugging Face 판) | IoT-SFC | 쓰는 곳 |
|---|---|---|---|
| PROCESS 행(행 단위) | 워크플로 실행의 작업 1개 | conn 행 1개(표본) | 행 틀 단위 |
| 처리시간(END − START) | runtime | duration(초 → ms) | 행 입력, RQ3 지연 통계, 행 규칙 기준선 |
| 그 밖의 행 입력 | queue·wms·post script·stage in·stage out delay | orig·resp bytes, orig·resp pkts | 행 입력만 |
| 어댑터 유형(행 가운데 맞춤 묶음) | 워크플로(워크플로마다 모델 1개) | proto | 행 가운데 맞춤 |
| 키(어댑터, PROCESS_ID) | 짝 없음(작업 종류·시각 없음) | (proto, service) | 창 키 |
| 1분 유입(START 분) | 짝 없음 | ts 분의 conn 수 | 창 유입, RQ3 건수 통계 |
| 완료·처리시간(END 분) | 짝 없음 | ts + duration 분(duration 없으면 ts 분, 처리시간 없음) | 창 완료·처리시간 |
| 실패(STATUS F) | 짝 없음 | conn_state S0·REJ | 창 실패율 |
| S 아닌 행 제외 | 짝 없음 | 대상 밖·짝 없는 공격 라벨 | 제외 표시 |

| 4유형 | FlowBench | IoT-SFC | RQ3 |
|---|---|---|---|
| 건수 Spike(두 칸) | 짝 없음 | flood·DDoS·DoS 라벨 | 판정(IoT-SFC — 이번에는 돌리지 않아 판단 못 함; 고객 몰림 날은 원인 미확인 참고 출처) |
| 특징 불일치 | 라벨 1 = 자원 제한 주입(cpu·hdd 제한으로 일부 작업이 느려짐) | 짝 없음 | 판정(FlowBench runtime) |
| 점진 드리프트 | 일부만: 느려진 뒤 상태만 있고 서서히 오르는 모양은 없음 → 판정에 안 씀 | 짝 없음 | 판단 못 함 |
| 0건 중단 | 짝 없음 | 짝 없음 | 판단 못 함 |
| (유형 밖) | — | Slowloris: 탐지 대상(DoS)이지만 연결 붙잡기라 Spike가 아님 → RQ3에서 뺌. 스캔·무차별 대입·스푸핑·스니핑·변조 패킷·카메라 공격: 대상 밖(제외) | — |

- FlowBench: Hugging Face `cshjin/poseidon`의 `_v2`가 아닌 12개 워크플로 parquet(공개 train/validation/test = 학습/튜닝/평가). 행 1,735,215개(학습 1,214,645 / 튜닝 173,521 / 평가 347,049), 워크플로별 라벨 1 비율 약 16~33%, 빈 값 없음. 카드의 라이선스 표기는 MIT(계획서 기록은 GitHub 판 CC BY 4.0)
- IoT-SFC: Mendeley `10.17632/j9xffc2psb.6`의 `iot_dataset_complete.zip`(898,729,127바이트). 압축을 풀지 않고 zip 안 CSV를 조각으로 읽음: `python -m research.evaluation.model_selection.external.iot_sfc inspect --zip <zip>` → `reduce --zip <zip> --out <폴더>`(분 단위 정확한 건수 + 모든 라벨 균일 5% 표본; 시작 전 크기 추정이 900MB를 넘으면 쓰지 않고 멈춤). 구간은 활동한 날(서울 날짜)의 시간 순 50/20/30%(`--iot-splits`로 바꿀 수 있음)
- 실행: `run_eval --bundle external --flowbench <HF parquet 폴더> [--workflows ...] [--train-scopes normal_only unlabeled_all] [--models ...] [--seeds ...] --threads 2`. IoT-SFC는 `--datasets iot_sfc --iot-sfc <reduce 폴더> [--frames row window]`를 줄 때만(`--datasets`에 없는 자료의 폴더를 주면 종료 코드 2로 멈춤)
- RQ3·RQ4: `run_eval --bundle rq34 --plan main --cache <cache 폴더> --process <PROCESS.csv> --splits <splits.json> --flowbench <HF parquet 폴더> [--burst <고객 몰림 표본 .npz>]`. `--process`·`--splits`는 RQ3 특징 불일치 합성 쪽의 정상 표본용: 사건이 놓인 키의 깨끗한 평가 행(본 평가와 같은 방식 `dataset.load` + 깨끗한 행 단위 — 주입·간접 영향·실제 실패 창 없음)을 그 키들만 읽어 처리시간 비율 숫자만 씀(주입 묶음 파일의 주입 안 된 행은 모두 제외로 표시돼 정상 표본이 될 수 없음). 둘이 없으면 그 유형은 "판단 못 함". 고객 몰림 표본은 따로: `python -m research.evaluation.model_selection.external.rq34 customer-burst --process <PROCESS.csv> --splits <splits.json> --plan main --day <날짜> --window <HH:MM-HH:MM> --out runs/burst/customer_burst.npz`(날짜·시각은 Git 밖 인자로만, 숫자만 저장). 몰림 배수 2배 이상인 키만 골랐으므로 늘 Spike처럼 보임 — 참고 출처로만 씀
- RQ4 (행 틀, IoT-SFC)는 주 값에서 빼고 참고로만 실음(`rqRules.rq4.referenceOnly`): 행 틀은 건수만 바뀐 Spike를 구조상 못 보므로 그 칸(`sudden_spike_count`)을 빼고, flood 행은 연결시간이 짧아지는 쪽이라 방향도 반대. 외부 점수는 모든 모델이 가진 같은 (워크플로, 시드) 묶음으로만 평균(빠진 묶음은 `missingRuns`, 공통 묶음이 없으면 "판단 못 함"). 한쪽 점수가 모두 같아 ρ를 못 구하면 "판단 못 함"

### RCAEval RE2 — Online Boutique(`external/rcaeval_re2.py`, 설정 `datasets.rcaeval_re2`)

- 출처: Hugging Face `phamquiluan/RCAEval`(Zenodo `10.5281/zenodo.14590730`의 parquet 사본)의 RE2 묶음 중 Online Boutique 사례(`re2ob_*`, 90개)만. 라이선스: HF 카드·GitHub MIT(Copyright (c) 2024 Luan Pham), Zenodo CC BY 4.0. 재배포하지 않고 결과만 씀. 인용: Pham, Zhang, Ha, Salim, Zhang, "RCAEval: A Benchmark for Root Cause Analysis of Microservice Systems with Telemetry Data", WWW 2025 Companion, pp. 777–780
- 내려받기: `python -m research.evaluation.model_selection.external.rcaeval_re2 fetch --out <폴더> [--list-only]` — 공개 파일 목록에서 `cases.parquet`·`README.md`와 사례별 `traces.parquet`·`inject_time.txt`만(182개, 약 879MB). 받기 전에 합계를 출력하고 1GB(`fetch.maxBytes`)를 넘으면 아무것도 쓰지 않고 멈춤. LFS 파일은 sha256, 작은 파일은 git blob id로 대조, 맞는 파일은 건너뜀, 실제로 읽은 커밋은 `_fetch_manifest.json`. 표준 라이브러리만, 로그인·토큰·추가 헤더 없음. 받은 파일은 자료로만 읽음(parquet 열, 정수 한 줄)
- 분할 확인: `python -m research.evaluation.model_selection.external.rcaeval_re2 plan --folder <폴더>`
- 틀·유형: **행 틀만**(사례가 약 24분이라 30분 창을 못 만듦), 주장 유형은 **특징 불일치 하나**. Train Ticket 묶음은 쓰지 않음(사례마다 키 구성이 다르고 부모를 못 찾는 단계가 많음)
- 행 단위 = 단계(span) 1건. 키 = (`serviceName`, `operationName`), 어댑터 종류 = `serviceName`, 처리시간 = `duration`/1000(ms; `startTime`·`duration`은 마이크로초). 입력(`X`, 입력 B에 맞춤): 처리시간(서비스 중앙값 기준), 오류(`statusCode`가 0이 아니면 1, 빈 값 0, 서비스 중앙값 기준), 키 기준 처리시간, 앞 단계 간격(같은 거래·같은 부모 아래 시작 순 바로 앞 형제의 끝 → 이 단계 시작, ms), 앞 단계 없음(첫 자식·뿌리 = 1). 건수 열(total·success·error·retry)은 짝이 없어(단계 1건 = 호출 1건, 늘 1·1·0·0) 뺌. `data.predecessor_gap`은 쓰지 않음(한 거래에서 같은 키를 여러 번 불러 짝이 모호해짐). 중앙값은 학습 회차에서만(`normal_only` = 정상 행, `unlabeled_all` = 모든 행)
- 라벨: 이상 = 주입 시각 이후 시작한 원인 서비스 단계 + 그 단계를 부른 바로 위(부모) 단계, 정상 = 주입 시각 전에 끝난 단계, 제외 = 주입 뒤 나머지 단계(간접 영향)와 주입 시각에 걸친 단계
- 분할: 같은 (원인 서비스, 장애)의 반복 회차 1 = 학습, 2 = 튜닝, 3 = 평가(`cases.parquet`의 `repetition`). 회차가 정확히 1·2·3이 아닌 (서비스, 장애)는 통째로 빼고, 색인상 주입 뒤 10분(`minMinutesAfterInject`) 미만인 사례는 뺌(현재 색인: checkoutservice cpu_2·mem_2 두 사례, 둘 다 튜닝 회차) — 뺀 사례는 결과 `dataInfo.droppedCases`에. 평가 회차의 값은 학습·가운데 맞춤·판정선에 쓰지 않음
- 묶음 = 장애 종류 6개(cpu·mem·disk·delay·loss·socket; 원인 서비스 5개를 합침). 시드 고정 표본(`sample`, 해시에 들어감): 학습 30만·튜닝 10만 행(`normal_only`는 정상 행 중에서, `unlabeled_all`은 라벨을 보지 않고 모든 행 중에서 — 튜닝 단위는 제외 없이 모두 판정선에 씀), 평가는 두 방식 같게 정상 10만 + 이상 최대 5만 행(제외 행은 넣지 않고 수만 셈). 뽑은 위치는 행 번호로 되돌림
- 채점·지표: FlowBench와 같음(시간 묶음·사건 없음 → 정상 단위 경보 비율·단위 재현율·PR-AUC). 장애 종류별 값이 묶음별 결과. RQ4 주 값은 6종 전부의 평균, 조사에서 차이가 분명했던 4종(delay·socket·mem·loss)만의 값은 민감도(`rqRules.rq4.groupSensitivity` → `rq34.json`의 `rq4.sensitivityGroups`)
- 실행: `run_eval --bundle external --datasets rcaeval_re2 --re2 <폴더> [--re2-faults delay ...] [--train-scopes ...] --threads 4`. `--datasets rcaeval_re2`에 폴더가 없거나, 폴더에 계획한 사례 파일이 없거나, 돌릴 묶음이 0개면 종료 코드 2로 멈춤
- RQ3: `run_eval --bundle rq34 ... --re2 <폴더>`이면 특징 불일치의 **참고 출처**(주 출처는 FlowBench 그대로, 판정에 영향 없음): 평가 회차의 이상·정상 단계 처리시간 ÷ 같은 장애 종류 학습 회차 정상 단계의 키 중앙값
- RQ4: (행 틀, rcaeval_re2) ↔ 합성 특징 불일치 칸(`rqRules.rq4.typeMatched`), 공통 (묶음, 시드)로만 평균하는 규칙 그대로
- 본 평가와 다른 지표(`rq34.json`의 `metricNote`): FlowBench는 시간이 없어 하루 묶음 경보·사건 재현율 대신 정상 단위 경보 비율·단위(작업) 재현율. IoT-SFC 창 단위는 [t−W, t)에 공격 행이 있으면 대상이라 공격이 끝난 뒤 W분도 맞힌 것으로 셈 → 본 평가와는 사건 재현율로 견줌
- 산출물은 Git 밖: 점수 `.npz`, IoT 줄인 자료 폴더(`iot_reduced/` 등, `reduce_manifest.json`), 고객 몰림 표본(`customer_burst*`, `burst*.json`)은 패키지 `.gitignore`에 들어 있음. 그래도 `runs/` 아래에 두는 것을 권함

## 2단계 난이도: 시간대 변동·연쇄 장애(연구용, protocol.json 변경 없음)

- `variation.py`: 깨끗한 PROCESS 행에 하루 곡선(정점 14시 KST, 최저 2시)을 곱함. 도착 = 거래 단위로 0~k번 남김(복사본 거래 ID `<id>#v<j>`), 처리시간 = 거래 시간 줄 전체를 첫 START 기준으로 늘림(행 순서 유지). 도착·처리시간 정점/최저 비가 1이면 행을 그대로 둠. 고객 학습 날 시간대 모양은 거의 평평해서(`hourly_profile`로 잼) 곡선은 가정임
- `hour_rule.py`: 시간대 기준 robust z(`robust_z_hour`). 서버 robust z와 같은 식이고 중앙값·MAD만 (키, KST 시) 칸별로 학습 틱에서 구함(칸 값 20개 미만이면 키 기준 하나). import할 때만 등록되므로 기본 실행·이전 결과는 그대로
- `cascade.py`: 연쇄 칸 `gutentag/cascade_creep_drop/medium`(3-a `drift_mean_creep` 60분 바로 뒤 2-b `sharp_drop_platform` 10분). 이 프로세스 안에서만 생성기·protocol 사본에 칸을 더함
- `variation_run.py`: 위 셋을 설치한 뒤 `run_eval`·`budget_compare`를 그대로 부름

```
python -m research.evaluation.model_selection.variation_run --count-ratio 10 --elapsed-ratio 2.25 --record <폴더> \
    --cascade --fix-setting lstm_ae=2 run_eval --bundle window --models lstm_ae robust_z robust_z_hour ...
```

## 한계(결과 해석 때 함께 적을 것)

1. Numalogic 크기를 난이도에 맞춰 다시 조정함: 위치·길이·모양은 Numalogic이 정하지만 크기는 원래 크기가 아님(`native_sigma`에 원래 크기; 원래 크기 참고 칸 1개를 함께 돌림)
2. 방향을 고정한 사건 표시: Numalogic이 유형의 뜻과 반대로 움직인 채널은 부호를 뒤집었고 그 사건은 `direction_forced`로 표시
3. 0건·선형 증가는 자체 변형: 0건 중단과 처리시간 선형 증가는 Numalogic에 없는 유형이라 직접 만든 것(`variant=custom`)
4. 사건 구간 밖으로 번짐: START를 앞당긴 행(처리시간)과 완료 지연(완료 감소)은 행이 사건 구간 밖 1분으로 번질 수 있음. realize 기록의 `startOutsideBlock`·`completionsDelayed`를 바꾼 행 수에 대한 비율로 보고. 번진 창은 주입 묶음에서 제외로 표시
5. 복제 행: 건수 증가는 같은 키의 S 행을 복제함. 복제 행은 원본의 선행 간격·선행 없음 값을 물려받아(입력 B) 행 틀에는 원본과 같은 벡터로 보임 — 건수만 바뀐 Spike는 행 틀이 구조상 볼 수 없음
6. 건수 배수는 근사: Numalogic이 정한 모양(분마다 다른 이동 폭)을 유지한 채 평가 구간의 그 분 현재 값에 더하고, 바뀐 분들의 평균이 배수 × 학습 중앙값이 되도록 크기만 맞춤. 그래서 실제 배수는 분마다 다름. 사건 표에는 `realized_multiple`(구간 합 주입 뒤/주입 전, 건수 유형이 아니면 NaN) 열이 늘 있고, 보고서에는 칸별 분포(`aggregate.realized_multiple_by_cell`, 배선 확인 보고의 `realizedMultipleByCell`)를 함께 적음. 아무것도 바뀌지 않은 사건과 학습 구간에 키도 어댑터도 없는 사건은 만들지 않고 건너뛴 수에 셈
7. 간접 영향 행: 행 제거·처리시간 변경은 같은 거래 뒤 행의 선행 간격·선행 없음 값을 바꿈. realize가 이 행 목록(`indirect`: 행 id, 사건 id)을 돌려주고 행 틀 채점에서 제외(수는 보고)
8. 실패 창에 닿은 사건: 사건 채점 구간 [시작+1, 끝+W]에 실제 실패 제외 단위가 있으면 그 사건은 경보 기회가 줄어듦. 재현율을 그 사건을 뺀 값(`eventRecallWithoutTouching`)과 함께 보고. S가 아닌 행 중 END 분이 START 분보다 앞선 행은 작은 분~큰 분 전체를 걸친 것으로 봄(`windows.row_minute_span`)
9. 대상 키 규칙은 운영과 다름: 운영 서버는 기대 유입 0인 키도 그 창 유입이 5건 이상이면 채점함(`server/worker/trend_aggregation.py` `tick_status`: 유입 < 5 이면서 기대 유입 < 5일 때만 준비 안 됨, 524행 근처; 기대 유입 = 학습 tick 유입의 중앙값, `key_reference` 471행 근처; 정규화 `normalize`는 중앙값·MAD 바닥으로 그런 키의 유입 z를 크게 냄). 여기서는 그 키를 평가에서 빼므로 비주입 경보 수가 운영보다 적게 나옴. 서버처럼 모든 키로 학습한 trend-IF 민감도 구성을 함께 보고
10. ADBench 벡터는 실제로 있을 수 있는 행만 남김(v9: 처리시간은 로그 공간에서 뽑고, 1ms 미만·유한하지 않은 처리시간, 선행 간격 열이 있는 공간에서는 키 관측 범위 밖 간격 벡터를 버림; 거래 시작 간격 열은 행에 옮기지 않아 버림 사유가 아님). v8은 음수 간격을 모두 버려 남은 이상이 "느려지는" 쪽으로 치우쳤음; v9에서 버림 비율이 10% 아래로 내려가는지는 타당성 실행 전이라 모름. 칸별 버린 벡터 비율(버린 수 ÷ 소비한 수, `aggregate.discarded_vectors` → `discardedVectorShare`, rq2 보고의 `adbenchDiscarded`)을 칸 표와 함께 적음
11. FlowBench Hugging Face 판에는 실행 id·작업 종류·시각이 없음: 계획의 실행 단위 분할 대신 공개 분할을 쓰고, 창 틀·사건·하루 묶음 예산이 없음. 이상 종류(cpu·hdd 제한)도 나뉘어 있지 않음
12. IoT-SFC는 이번 실행에서 돌리지 않음(파일을 받지 못함). 코드는 지어낸 zip으로만 시험했고 실제 zip으로는 확인하지 못함. 실제 열·라벨 이름은 `inspect`로 확인한 뒤 `external_protocol.json`의 정규식으로 나눔; 짝 없는 라벨은 제외하고 이름별로 셈. 창 처리시간 값은 5% 표본에서 나옴(건수·완료·실패는 정확)
13. RQ3는 통계 모양만 비교함: 모양이 비슷해도 원인이 같다는 뜻은 아님. 고객 몰림 날은 원인이 확인되지 않은 이상 후보
14. 같은 IoT 자료로 한 다른 팀 실험 수치와는 채점 대상(공격 전체 대 flood·DoS)과 입력이 달라 바로 견줄 수 없음
15. 합성 타당성 통과는 "고객 자료 제약 안에서 그럴듯하다"까지임. 원인 카드는 사람이 대조하고, 고객 사례는 어느 것도 확인된 장애가 아님. G6 Spike는 사례(몰림 날 표본의 5분 유입 합)와 합성(사건 안 5분 유입 합)을 같은 5분 단위로 견줌. 다만 사례는 몰림 날 하루의 표본이라 키·날짜 폭이 합성과 다름
16. Gradual Drift 주 칸은 Numalogic의 추세 계산을 구간 안에만 쓴 구조 변경(공개 이상 생성기 원형 아님). Zero-Drop 주 칸(global −)이 0에 닿는지는 실행 전 모름. 유입이 거의 일정한 키(σ ≈ 0)에서는 Numalogic이 아무것도 바꾸지 못해 사건이 0건이 됨(G3가 막음) — 튜닝 G7을 못 넘은 점은 대체 칸(완전 중단)을 "자체" 표시로 씀(전환 규칙, 튜닝 결과에서만 정함)
17. ADBench 이식본과 원본 파일의 동등성은 생성 단계(`generate_realistic_synthetic`)까지만 확인함(지어낸 자료 4모드 × 3경우 비트 단위 일치) — 벡터를 행에 옮기는 단계는 원본에 없는 이 평가의 설계. 입력 Bx의 거래 시작 간격은 PROCESS 행 기준이라, 측정 때 쓴 TRANSACTION 표 시작과 값이 다름
18. 모으기(`aggregate.py`·`rqRules`)는 v9 칸 이름으로 바꿈(RQ1 특징 불일치 = Numalogic `feature_mismatch_window` 보조 칸 — 두 틀이 함께 채점하는 칸; RQ5 행 = 입력 B ADBench 세 설계 유형). ADBench Bx 주 칸(dependency)은 행 틀만 채점하므로 강도 곡선 표에만 나옴. 최종 보고는 `--bundle aggregate`(아래 절)로만 냄
19. G7 Drift의 "끝 6분"(`endMinutes`)은 설계에 없던 숫자(한 분이 끝 값을 정하지 않게 builder가 넣음) — 설계와 다른 점. Zero-Drop의 G5는 강도 축이 세기가 아니라 길이(3·10·30분)라, 긴 중단이 분 단위로 정상에서 더 멀지 않을 수 있어 거짓 실패가 날 수 있음(설계대로 둠)
20. FM 주 칸은 2행 이상 거래의 첫 행이 아닌 행에만 넣으므로, 그런 행이 드문 키·구간에서는 사건이 빠져 G3가 실패할 수 있음. 또 Dependency 벡터 중 처리시간만 행에 옮기고 간격은 원래 값을 두므로(원문과 다른 점), 관계가 깨지는 것은 "처리시간이 그 행의 간격과 따로 뽑힘" 하나뿐 — 깨진 정도는 FM 검사(관계 밖 비율·순위 상관)로만 확인
21. 예외로 실패한 묶음의 계획 사건은 G3 "주입 0건"에 `batch_failed`로 들어감(`cells.csv` `batchesFailed`). 실패한 묶음이 있으면 그 칸은 G3로 막힘
22. 제공 자료에서 실제로 유입이 크게 몰린 구간은 둘뿐이고, 그중 하나는 장애가 아니라 DB 마이그레이션 때문임. 그래서 "확인된 장애와 닮았다"는 근거는 없음. 또 평가에 쓰는 기간 전체가 DB→DB 이관 계열 인터페이스의 트래픽이고, 학습 구간 안에서 분당 유입이 크게 계단처럼 올라 그대로 유지됨 — 주입 크기는 놓는 구간 기준이라 튜닝·평가 사건은 같은 체제의 정상에 맞지만, 학습 자료에는 두 체제가 섞여 있음(그 구간은 빼지 않고 관측 사례로 표시만 함)
23. 프로토콜 부작용 검사는 서버 판정 함수를 그대로 쓰지만 규칙은 저장된 룰 세트가 아니라 이 평가가 학습 구간에서 뽑은 것(서버와 다른 점은 결과 `protocolSideEffect.differencesFromServer`). 서버의 선행 단계 규칙은 시각이 아니라 DEPEND_PROCESS_ID와 앞 단계 행이 있는지만 보므로, 처리시간만 옮기는 칸은 서버 규칙 위반을 만들 수 없고 시각 순서 값으로만 드러남. 복제 행은 원본 거래와 다른 한 행짜리 거래가 되므로(복제 방식의 결과) 선행 단계·필수 단계 위반으로 셈 — 출처 `clone`으로 따로 적음. 서버처럼 거래당 PROCESS 행이 입력 상한(`relation_inputs.PROCESS_LIMIT`)을 넘으면 잘라 판정하고(보류로 나옴) 그런 거래 수를 `truncatedUnits`로 적음. `--keys-limit`로 키를 줄인 빠른 실행에서는 거래의 다른 키 행이 빠져 위반이 실제보다 많게 나올 수 있음(배선 확인용 값)

## 시험

- 주 환경: `python -m pytest research/evaluation/model_selection/tests -m "not generation_env" -rs` (`-rs`: 생성 환경이 없어 실제 주입 RQ5 시험을 건너뛰면 사유가 보임)
- 생성 전용 환경: `<생성 환경 python> -m pytest research/evaluation/model_selection/tests -m generation_env`
- 실제 주입 RQ5 시험은 생성 환경 python을 환경 변수 `MODEL_SELECTION_GEN_PYTHON`으로 받음(없으면 저장소 `.venv/_gen`의 `Scripts/python.exe` 또는 `bin/python`, 그것도 없으면 사유와 함께 건너뜀)
- 고객 자료 없이 작은 지어낸 자료만 씀

## Git 제외

- `runs/`, `cache/`, `*.parquet`, `*.joblib`, `*.npy`, `splits*.json`(이 폴더 `.gitignore`)
