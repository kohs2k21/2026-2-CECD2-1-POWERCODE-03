# ML 모델 선정·RQ1~5 평가 틀 (model_selection)

- 목적: 행 단위 틀·시계열 틀 후보 모델을 같은 자료·같은 채점 규칙으로 비교하는 평가 틀. **모델은 들어 있지 않음**(`models.py`의 자리만 있음)
- 운영 코드와의 관계: `server/`는 이 폴더를 import하지 않음. 이 폴더는 `server/worker`의 순수 함수(`trend_aggregation`, `feature_fit`, `trainer/synthetic_adbench`, `trainer/synthetic_generation`)를 import해 같은 규칙을 씀
- 고객 자료 경로·분할 날짜는 코드·이 문서에 두지 않음. 명령행 `--process`, `--transaction`, `--splits`로 넘기고 분할 파일은 Git 밖에 둠

## 두 실행 환경

| 환경 | 용도 | 구성 |
|---|---|---|
| 주 환경 | 읽기·분할·집계·realize·채점·모델 | Python 3.11, pandas 3, numpy 2, scikit-learn 1.9.1(서버와 같음), torch CPU, pyod |
| 생성 전용 환경 | Numalogic 주입, ADBench dependency(copulas) | Python 3.11, pandas 2.2, numpy 1.26, scikit-learn 1.5, pyarrow < 21(numpy 1.x 지원판), copulas, numalogic 0.13.2 `--no-deps` |

- 생성 전용 환경이 따로인 이유: Numalogic은 pandas 보기(view)를 제자리에서 고쳐 주입하는데 pandas 3(copy-on-write)에서는 주입이 0건이 됨. copulas VineCopula도 pandas 3에서 실패함
- 두 환경은 파일(parquet·npy)로만 주고받음. 주 환경은 numalogic을 import하지 않음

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

## 채점 단위 3가지(섞지 않음)

- 행 단위: 행 틀만. 라벨 = realize·행 효과·ADBench가 붙인 주입 표시
- 창 단위: 시계열 틀만. 서버 `tick_status`를 통과한 (키, 분)만 채점. tick t의 창 [t−W, t)가 사건 구간 [시작, 끝]과 1분 이상 겹치면 주입 창(protocol `windowFrame.injectedWindowLabel`)
- 사건 단위: 두 틀을 견줄 때만. 사건의 키에서 tick이 [시작+1, 끝+W]에 든 경보가 있으면 잡음(tick은 창 끝이라 시작+1이 사건 칸을 처음 담는 tick). 경보는 두 틀 모두 서버 구간 묶음 함수로 묶음(행 경보의 tick = END 분 + 1)
- 주 판정선(`metrics.threshold_for_budget`, protocol `scoring.budgetRule`): 비주입 점수의 서로 다른 값마다 엄격한 쪽에서 느슨한 쪽으로 내려가며, (가) 비주입 묶음 경보가 하루 24건을 넘거나 (나) 비주입 (키, 분) 경보 비율이 1%를 넘는 첫 값의 바로 앞 값을 씀(먼저 걸리는 쪽). 결과의 `stoppedBy`(`episodes`|`share`|`none`)로 어느 쪽이 정했는지 표시. 모델·규칙·무작위 기준선 모두 같은 규칙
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
- 사건 표의 `variant`: `original` = 공개 생성기의 유형, `fixed_value` = 실패율 변형(실패율 σ가 하한에 걸려 난이도별 고정 크기; 참고 1칸), `custom` = 원형에 없는 것(0건 중단, 처리시간 선형 증가)과 이전 벤치마크 방식
- 사건 표의 `magnitude`: `rescaled`(기본, 난이도 σ로 다시 조정) | `native`(Numalogic 원래 크기) | `custom`
- 실패율 목표가 행 단위로 반올림해 실패 0건이 되거나 Numalogic이 실패율을 움직이지 않은 사건은 만들지 않고 건너뛴 수를 이유별로 보고

## 난이도

- 건수 Spike: 그 키의 학습 구간 "활동한 분(유입 ≥ 1) 유입 수 중앙값"의 1.5 / 2 / 5배(바뀐 분들의 평균 기준)(키의 활동 분이 30개 미만이면 어댑터 유형 값). 부분 감소 참고 칸은 그 중앙값의 절반
- 처리시간·실패율(건수+처리시간 Spike의 처리시간 성분 포함): 학습 구간 그 키(없으면 어댑터 유형)의 σ로 +2 / 3 / 5σ
- 생성 전용 환경에는 `--reference-bins`(학습 구간 칸 표)가 필수(없으면 오류, 배선 확인만 `--allow-segment-reference`). 기준값이 학습 구간에서 나오고, 사건 표 `scale_basis`에 key / adapter가 남음

## 한계(결과 해석 때 함께 적을 것)

1. Numalogic 크기를 난이도에 맞춰 다시 조정함: 위치·길이·모양은 Numalogic이 정하지만 크기는 원래 크기가 아님(`native_sigma`에 원래 크기, `--magnitude native`로 원래 크기 실행 가능)
2. 방향을 고정한 사건 표시: Numalogic이 유형의 뜻과 반대로 움직인 채널은 부호를 뒤집었고 그 사건은 `direction_forced`로 표시
3. 0건·선형 증가는 자체 변형: 0건 중단과 처리시간 선형 증가는 Numalogic에 없는 유형이라 직접 만든 것(`variant=custom`)
4. 사건 구간 밖으로 번짐: START를 앞당긴 행(처리시간)과 완료 지연(완료 감소)은 행이 사건 구간 밖 1분으로 번질 수 있음. realize 기록의 `startOutsideBlock`·`completionsDelayed`를 바꾼 행 수에 대한 비율로 보고
6. 건수 배수는 근사: Numalogic이 정한 모양(분마다 다른 이동 폭)을 유지한 채 평가 구간의 그 분 현재 값에 더하고, 바뀐 분들의 평균이 배수 × 학습 중앙값이 되도록 크기만 맞춤. 그래서 실제 배수는 분마다 다름. 결과 해석은 사건 표의 `realized_multiple`(구간 합 주입 뒤/주입 전)을 볼 것. 아무것도 바뀌지 않은 사건과 학습 구간에 키도 어댑터도 없는 사건은 만들지 않고 건너뛴 수에 셈
7. 간접 영향 행: 행 제거·처리시간 변경은 같은 거래 뒤 행의 선행 간격·선행 없음 값을 바꿈. realize가 이 행 목록(`indirect`: 행 id, 사건 id)을 돌려주고 행 틀 채점에서 제외(수는 보고)
5. 복제 행: 건수 증가는 같은 키의 S 행을 복제함. 복제 행은 원본의 선행 간격·선행 없음 값을 물려받아(입력 B) 행 틀에는 원본과 같은 벡터로 보임 — 건수만 바뀐 Spike는 행 틀이 구조상 볼 수 없음

## 시험

- 주 환경: `python -m pytest research/evaluation/model_selection/tests -m "not generation_env"`
- 생성 전용 환경: `<생성 환경 python> -m pytest research/evaluation/model_selection/tests -m generation_env`
- 고객 자료 없이 작은 지어낸 자료만 씀

## Git 제외

- `runs/`, `cache/`, `*.parquet`, `*.joblib`, `*.npy`, `splits*.json`(이 폴더 `.gitignore`)
