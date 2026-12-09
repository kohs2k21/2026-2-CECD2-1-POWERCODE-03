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
9. 본 평가 실행기: `python -m research.evaluation.model_selection.run_eval --bundle row|window|cross|rq2|speed-row|speed-window|external --plan main|later --process <PROCESS.csv> --splits <splits.json> --gen-python <생성 환경 python> [--seeds ...] [--models ...] [--inputs A B] [--threads 4] [--inject-only] [--dry-run]`
   - 실행 순서(안마다): ① `--bundle row --inject-only`(시드 5개 주입 묶음만 만듦) → ② `--bundle row`(행 구성) → ③ `--bundle window`(창 구성) → ④ `--bundle speed-row`·`--bundle speed-window`(판정 속도만 따로) → ⑤ `--bundle rq2`·`--bundle cross`(보고). ②·③·④는 한 번에 하나만 돌림: 같이 돌리면 판정 속도 값이 흔들림
   - 보고(`rq2`·`cross`)는 자르지 않고 `runs/report/<안>/<묶음>.json`에 저장, 터미널에는 답 요약만
   - 분할 안(실제 날짜는 Git 밖 `--splits` 파일에만): `main`(기본, 학습·튜닝·평가가 같은 주) | `later`(민감도: 같은 학습, 튜닝은 학습 주의 하루, 평가는 몇 달 뒤). 튜닝 날에 시스템 전체 유입이 0이던 예전 안은 쓰지 않음
   - 구성 하나 = (틀, 분할 안, 입력 A/B 또는 창, 모델, 설정 후보, 시드). 학습 구간으로 맞추고, 튜닝 구간 점수로만 판정선(하루 묶음 경보 6·12·18·24·36·48건 + 비주입 1% 상한, 그리고 고정 1% 경보율), 평가 구간은 채점만
   - 결과: `runs/<bundle>/<안>/<구성>.json`(칸별 PR-AUC·단위 재현율·사건 재현율·실패 창 닿은 사건 뺀 재현율·지연·F1, 판정선, 평가 구간 비주입 경보, 시간·최대 메모리, 시드·패키지 판·커밋·protocol 판), `.eval_events.parquet`·`.tune_events.parquet`(사건별 판정선마다 잡음 여부), `.tune_ticks.parquet`·`.eval_ticks.parquet`(튜닝·평가 사건마다 [시작+1, 끝+W] 안 tick별 최대 점수 — 설정 선택·RQ2 예산 나눔·RQ5·다른 판정선을 나중에 다시 계산)
   - 이어 하기: 끝난 구성(`status: ok`)은 건너뜀. 실패한 구성은 `.failed.json`으로 남기고 다음으로 넘어가며, 다음 실행에서 다시 시도(성공하면 `.failed.json` 지움). 주입 묶음도 실패한 묶음은 다음 실행에서 다시 만들되 최대 3번(`maxBatchAttempts`). 칸 상태(manifest `cells`): `filled`(이미 30건 — 보충 묶음 등 실패는 기록만, 다시 만들지 않음) | `retry`(모자라고 다시 해 볼 묶음이 있음 → 그 칸을 채점하는 구성은 `status: incomplete`·`missingCells`로 저장하고 다음 실행에서 다시 채점) | `missing`(모든 시도를 씀 → 빠진 칸으로 확정, 구성은 `missingCellsFinal`에 적고 끝남) | `short`(실패 없이 모자람, `belowMinEvents`로 보임). 모으기는 `incomplete`도 읽되 표에 `status`·`missingCells` 열로 보임
   - 실행 설정(protocol 해시 — `rqRules`는 모으기 규칙이라 뺌, 분할 안 이름과 그 안의 날짜 내용 해시, 자료 파일 이름·크기 해시, 입력, 칸 목록, 건너뛴 칸, 생성기 목록, 키 제한, 대상 키 규칙, 생성 환경 유무; 처리시간 난이도 방식·학습 범위는 protocol 해시에 들어 있음)을 manifest와 결과(`runSettings`)에 남김. 다른 설정으로 만든 캐시·결과를 만나면 건너뛰지 않고 오류로 멈춤(`injection_cache_settings_differ`, 종료 코드 2). Numalogic·dependency 칸이 있는데 생성 환경이 없으면 칸을 빼지 않고 오류
   - 점수는 모두 float32 값(깨끗한 단위·묶음 단위·사건 tick·판정선이 같은 값). 판정선 비교(점수 ≥ 판정선)는 float64로 함: 판정선을 못 잡은 구성의 "아무것도 안 울림" 판정선은 최고 점수 바로 위 float64 값이라, float32로 비교하면 최고 점수 단위가 경보로 세어짐. 깨끗한 단위 점수(튜닝·평가)를 float32로 `<구성>.clean_scores.npz`에 저장(`unitChecksum`으로 단위 순서 확인) — 나중에 판정선을 다시 정할 때 씀
   - 평가 구간 참고 판정선: 평가 구간 깨끗한 단위 점수로 같은 예산 규칙을 다시 맞춘 판정선(`thresholds.evalCalibrated`, 사건 표 `detected_evalBudget<n>`). 평가 정보를 쓰므로 참고값만
   - 판정 속도: 평가 구간 깨끗한 단위 1,000개 묶음 30개(시드로 고름)의 채점 시간 P50·P95(`timing.perBatch1000`, 단위당 P95 µs)
   - `cross`·`rq2`는 저장된 결과로 계산(`aggregate.bundle_report`), `external`(FlowBench·IoT-SFC)은 자리만 있음 — 자료 내려받기 승인 전이라 `external_status.json`에 상태만 씀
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
| `rq3` | 유형마다 합성 이상과 실제 이상을 각자 정상 중앙값 기준으로 비교. 통계 4개(중앙값 배수, 정상 p95 넘는 비율, KS+Wasserstein 한 묶음, 값 하나로 가르는 AUC) 중 3개 이상이 맞으면 "비슷함". 배수·비율·AUC는 양쪽 95% 부트스트랩 구간(2.5~97.5백분위)이 겹치면, KS·W는 합성-실제 거리가 둘 다 실제-실제 부트스트랩 거리의 95백분위 이하이면(거리는 한쪽 방향) 맞음. 실제 자료가 없는 유형은 "판단 못 함" |
| `rq4` | (틀, 외부 자료)마다 모델×설정의 합성 PR-AUC 순위와 외부 PR-AUC 순위가 얼마나 같은지(Spearman). 0.6 이상이고 1등 모델 종류가 같으면 "예", 0.3 미만이면 "아니오", 그 사이는 "일부". 유의성은 주장 안 함 |
| `rq5` | 유형 하나를 빼고 나머지로 설정을 골라 뺀 유형에 써 봄. 모든 유형으로 고른 설정 재현율의 0.8배 이상이고 한 줄 규칙보다 높으면 "예". 행 = 입력 B의 ADBench 4가지(local·global·cluster·dependency=특징 불일치, 주장 안 하는 강건성 칸 포함). 창 = 주장 칸 4유형: Spike·Zero-Drop·Gradual Drift는 Numalogic, Feature Mismatch는 자체 처리시간 이동(생성기가 다름을 결과에 표시). 한 줄 규칙은 판정선이 있는 시드만으로 재현율을 내고, 그런 시드가 3개 미만이거나 결과가 없으면 넘을 대상이 없으므로 "판정 불가"(0.8배 조건만 본 값은 `ratioOnly`로 따로). (가)·(나) 결론이 다르면 "두 판정선 불일치". 설정이 하나뿐인 모델·기준선·민감도 구성은 해당 없음 |
| `easyTest` | 한 줄 규칙이 평가 사건 재현율 0.9 이상을 내는 칸은 "시험이 쉬움"으로 표시하고 RQ1·RQ2 판정에서 뺌 |
| `recommendation` | 틀이 볼 수 있는 주장 칸만(행: 구조상 못 보는 칸 제외). 먼저 뺌: 평가 날 비주입 묶음 경보가 예산의 2배(하루 48건)를 넘는 구성, 비용 초과(행: 단위당 P95 50µs 이하이면서 기준 모델의 2배 이하, 창: 기준 모델의 2배 이하) — 뺀 이유를 남김. 기준선을 넘어야 함: 유형별 최저 재현율(유형 안 칸 평균 → 유형 사이 최솟값)이 살아 있는 기준선(규칙·robust z) 중 가장 높은 값보다 0.05 이상 높음. 기준선 평균은 판정선이 있는 시드만으로 내고, 그런 시드가 3개 미만이면 "비교 대상 없음". 남은 기준선이 없으면 추천하지 않음. 기준선은 넘었는데 경보 초과로만 빠지면 상태 `none_over_alert_budget`. 순서: 유형별 최저 재현율, PR-AUC, 비주입 경보 수, 단순한 모델. (나) 값을 옆에 둠 |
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

## 생성기 출처·라이선스

| 생성기 | 출처 | 라이선스 | 이 폴더에서 쓰는 방식 |
|---|---|---|---|
| ADBench `generate_realistic_synthetic` | Minqi824/ADBench 커밋 f7fed68(서버 이식본과 같은 고정) | BSD 2-Clause(고지문 `generators/adbench.py` 머리) | 생성 순서를 그대로 옮겨 이상 부분만 씀. local·global·cluster는 서버 이식본과 같은 값인지 시험으로 확인 |
| copulas(VineCopula, GaussianKDE) | sdv-dev/Copulas 0.15.0 | BUSL-1.1(설치판 메타데이터 기준) | ADBench dependency에서만 호출. 연구용 생성에만 쓰고 운영에 넣지 않음 |
| Numalogic `AnomalyGenerator` | numaproj/numalogic 0.13.2 | Apache-2.0 | 고치지 않고 호출. 위치·길이·모양은 Numalogic, 크기는 난이도 σ에 맞춰 다시 조정(`native_sigma`에 원래 크기 기록) |
| 이 저장소의 이전 벤치마크 생성기 | `research/anomaly_detection/code/evaluation_benchmark/generate.py` | 저장소 코드 | `stable_seed` import, 폭주·중단·점진 악화의 세기·모양 상수를 실제 정상 계열 위 창 목표로 재사용 |
| 서버 ESB 프로필 P02·P04 | `server/worker/trainer/synthetic_generation.py` | 저장소 코드 | import해서 호출(부모 TRANSACTION 행 필요) |

- copulas는 BUSL-1.1이라 연구용 생성에만 쓰고 배포물(`server/`, 이미지)에 넣지 않음
- 사건 표의 `variant`는 칸의 변형(참고·고정값·원래 크기 칸은 사건에도 그대로 남음, Numalogic 조리법의 자체 표시는 `generator_variant`): `original` = 공개 생성기의 유형, `fixed_value` = 실패율 변형(실패율 σ가 하한에 걸려 난이도별 고정 크기; 참고 1칸), `custom` = 원형에 없는 것(0건 중단, 처리시간 선형 증가)과 이전 벤치마크 방식
- 사건 표의 `magnitude`: `rescaled`(기본, 난이도 σ로 다시 조정) | `native`(Numalogic 원래 크기) | `custom`
- 실패율 목표가 행 단위로 반올림해 실패 0건이 되거나 Numalogic이 실패율을 움직이지 않은 사건은 만들지 않고 건너뛴 수를 이유별로 보고

## 난이도

- 건수 Spike: 그 키의 학습 구간 "활동한 분(유입 ≥ 1) 유입 수 중앙값"의 1.5 / 2 / 5배(바뀐 분들의 평균 기준)(키의 활동 분이 30개 미만이면 어댑터 유형 값). 부분 감소 참고 칸은 그 중앙값의 절반
- 처리시간·실패율(건수+처리시간 Spike의 처리시간 성분 포함): 학습 구간 그 키(없으면 어댑터 유형)의 σ로 +2 / 3 / 5σ
- 처리시간 난이도 방식(protocol `difficulty.elapsedDifficulty.mode`): `sigma_or_multiple`(기본, +kσ와 중앙값 2 / 3 / 5배에 닿는 거리 중 큰 쪽 — 모든 사건이 2배 이상) | `sigma`(위 σ 그대로, 고를 수 있음). Numalogic 처리시간 Spike·점진 드리프트, 자체 처리시간 이동에 적용. 사건 표에 실제 σ 거리(`target_sigma`)와 중앙값 배수(`x_median_elapsed`·`x_median`), `elapsed_mode`가 남음. 이전 벤치마크 점진 악화와 서버 P02는 영향 없음
- 생성 전용 환경에는 `--reference-bins`(학습 구간 칸 표)가 필수(없으면 오류, 배선 확인만 `--allow-segment-reference`). 기준값이 학습 구간에서 나오고, 사건 표 `scale_basis`에 key / adapter가 남음

## 주입 묶음(모든 모델이 같은 자료를 봄)

- `injection.py`: (분할 안, 시드, 구간)마다 한 번 만들어 `cache/<안>/s<시드>/<구간>/`에 둠. 모든 모델·설정이 같은 묶음을 읽음
- 칸(생성기, 유형, 난이도[, 입력, 변형])은 따로 주입. 묶음 하나는 그 구간 채점 가능 (키, 분)의 1%까지(`ratioOfScorableKeyMinutes`) — 사건 수 상한 = 1% × 채점 가능 분 수 / 사건 길이. 칸마다 30건(`minEventsPerCell`)이 될 때까지 묶음을 늘림. 아무것도 바꾸지 못해 버린 사건 때문에 모자라면 보충 묶음을 최대 3개 더함(`topUpBatches`)
- 묶음마다 깨끗한 구간의 복사본에 사건을 넣고, 바뀐 것만 다시 계산: 바뀐 분 칸이 창에 드는 tick(`windows.changed_bins` → `ticks_after_change`, 수집 범위·첫 활동·기준값은 주입 전 값)과, 바뀐·복제(원본 포함)·지운 행이 든 거래의 행의 입력 A/B(사건이 모두 빠진 키는 넣지 않음). 시험(`test_patch_units_equal_a_full_recompute`)이 구간 전체를 다시 계산한 값과 같음을 확인
- 실제 실패 제외는 두 틀이 같음: 행 단위도 경보 tick(END 분 + 1)의 창이 S 아닌 행에 닿으면 제외
- 라벨: 창 t의 [t−W, t)가 사건 구간과 겹치면 주입. 창 값이 바뀌었는데 주입 라벨이 아니면(예: 완료 지연이 구간 밖 1분으로 번짐) 제외. 행은 주입이 바꾼 행·복제 행이 주입, 선행 행이 바뀌어 값만 달라진 행(입력 B)은 제외
- 아무것도 바꾸지 못한 사건은 버리고 수를 보고(manifest)
- 생성기별 칸: Numalogic(4유형 × 3난이도 + 참고 2칸), 처리시간 이동(`realize.shift_elapsed`, 행 σ, 10분), 이전 벤치마크(폭주·중단·점진 악화 × 3), 서버 P02(relaxed, 1.5·2·3배), 건수 유실(참고), ADBench(local·global·cluster·dependency × 입력)
- ADBench는 정상 자료에서 실제로 움직이는 열(행의 1% 이상이 중앙값과 다름, 0/1 표시 열 제외)에만 주입(`variant=moving_only`). 모든 열을 흔드는 원래 방식은 `variant=fixed_value`로 표시하고 성능 주장에서 뺌
- ADBench 이상 벡터는 같은 키 10분 구간의 S 행 중 최대 20행(시드로 고름, `maxRowsPerEvent`; 사건 표 `rows`·`rows_in_interval`·`rows_capped`)에 넣음. 시간에서 나온 열은 행 시각으로 바꾼 뒤 행에서 입력을 다시 계산: 처리시간 하나(`elapsed_ms` + 어댑터 중앙값)로 END = START + 처리시간을 정해 `elapsed_ms`·`elapsed_key_centered`가 같은 처리시간을 뜻함, 선행 간격은 선행이 있는 행만 START를 옮김(선행 없는 행은 간격 0 유지, 무시한 수 기록), 음수 처리시간이나 선행 있는 행의 음수 간격이 나오는 벡터는 버리고 다음 벡터를 씀(버린 수 기록). 그 밖의 열(입력 A `fixed_value`)은 값으로 넣음. 행에 넣은 값이 창 집계에도 같이 반영됨
- ADBench 벡터 시드: 칸마다 (시드, 칸)으로 계획된 모든 묶음 몫을 한 번에 뽑고 묶음마다 자기 몫(고정 구간)을 읽음 — 이어 하기로 한 묶음만 다시 만들어도 같은 벡터. 보충 묶음·재시도(벡터 8·20·50배)는 (시드, 칸, 묶음)으로 뽑음
- 건너뛴 칸: 입력 A `fixed_value`의 dependency 칸은 copula가 상수 열을 받지 않아 만들지 않음(칸 목록에서 빼고 `injection.skipped_cells`·실행 설정 `skippedCells`에 이유와 함께 남김)
- ADBench 칸은 행 틀 칸: 행 구성은 자기 입력의 칸만, 창 구성은 ADBench 칸을 채점하지 않음. 창 틀 RQ2·생성기 교차는 Numalogic ↔ 이전 벤치마크
- Numalogic 원래 크기 1칸(`numalogic/sudden_spike_count_elapsed/medium/native`): "공개 생성기 원형" 참고 칸, 주장에 쓰지 않음(`claim_reason=public_generator_native`)
- 사건 창 라벨: 사건과 겹치는 창은 값이 그대로여도 묶음 단위로 넣고 주입 라벨을 붙임
- 주장 표시(`claim`): 고정값·참고 칸, ADBench local·global·cluster(강건성만), 지연형 중 학습 중앙값의 2배 미만(D11)은 성능 주장에서 뺌. 구조상 행 틀이 못 보는 칸(0건 중단, 건수만 Spike)은 `structural`로 표시하고 RQ1·RQ2에서 뺌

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
10. ADBench 벡터는 실제로 있을 수 있는 행만 남김(음수 처리시간·선행 있는 행의 음수 간격 벡터를 버리고 다음 벡터를 씀): 남은 이상은 대부분 "느려지는" 쪽. 칸별 버린 벡터 비율(버린 수 ÷ 소비한 수, `aggregate.discarded_vectors` → `discardedVectorShare`, rq2 보고의 `adbenchDiscarded`)을 칸 표와 함께 적음

## 시험

- 주 환경: `python -m pytest research/evaluation/model_selection/tests -m "not generation_env" -rs` (`-rs`: 생성 환경이 없어 실제 주입 RQ5 시험을 건너뛰면 사유가 보임)
- 생성 전용 환경: `<생성 환경 python> -m pytest research/evaluation/model_selection/tests -m generation_env`
- 고객 자료 없이 작은 지어낸 자료만 씀

## Git 제외

- `runs/`, `cache/`, `*.parquet`, `*.joblib`, `*.npy`, `splits*.json`(이 폴더 `.gitignore`)
