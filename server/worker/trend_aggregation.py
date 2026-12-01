"""시계열 틀(`frame=trend`) 공용 집계·창 변수·tick 상태·구간 묶음 — 순수 함수(DB·research 의존 없음).

학습(Trainer `ml:trend-iforest`)과 시계열 판정(Detector)이 **같은 함수**로 같은 값을 만든다. 정본 계약은
`server/contracts/trend-decision.md`(Detector 소유, 상수·칸·사유·구간 규칙)이고 이 모듈과 다르면 계약을 따른다.
규칙 이름·버전은 `AGGREGATION_RULE_VERSION`(칸·닫힘·사유·묶음)·`FEATURE_RECIPE`(창 변수)이고, 규칙을 바꾸면 이름을 올린다.
시험 벡터는 `server/contracts/trend-aggregation-vectors.json`(`tests/test_trend_aggregation.py`가 실행).

1. 키·칸
   - 키 = (source, adapter_type, process_id). 칸 = 원천 시각 1분. 칸 경계는 UTC 분 경계(시간대 오프셋이 분 단위라 같은 경계)라
     칸 번호는 **UTC epoch 분**(정수, `bin_of`)으로 쓴다
   - 원천 시각 해석(`parse_source_time`): ISO 8601 문자열. 오프셋이 있으면 그대로, 없으면 호출자가 준 시간대
     (`source_timezone(clock_basis)` — 원본 `clock_basis.status='verified'`면 그 `timezone`, 아니면 가정 `Asia/Seoul`).
     빈 값·`\\N`·해석 실패·범위 넘침은 None. 시간대 이름이 빈 문자열·잘못된 이름이면 오프셋 없는 원문은 None
   - 유입 = START_TIME이 든 칸에 1건. START_TIME이 없으면 유입에 세지 않는다
   - 완료 = END_TIME이 든 칸(END_TIME이 없거나 해석 실패면 START_TIME이 든 칸)에 1건. 실패 = 완료 중 STATUS=`F`
   - 처리시간 = END−START(ms). 둘 중 하나가 없거나 END<START면 처리시간에서만 빼고 유입·완료 수에는 센다
   - 건수는 **PROCESS 행 수**다. TOTAL_COUNT·ERROR_COUNT는 어댑터마다 단위가 달라 쓰지 않는다
   - 키가 없는 행(adapter_type·process_id가 빈 값)과 두 시각을 모두 못 읽는 행은 칸에 넣지 않고 사유별로 센다(`rejected`)
2. 칸 닫힘(지연) — **판정은 켜고(`apply_lateness=True`), 학습·Trainer 평가 일괄 경로는 끈다(`False`)**
   - 켠 경우: 칸 닫힘 시각 = 칸 끝 + `ALLOWED_LATENESS_SEC`(120초). 행의 저장 시각(`data_observations.persisted_at`)이 그 칸의 닫힘
     시각보다 늦으면 그 칸 값에 넣지 않는다. 저장 시각이 None인 행은 닫힘 전으로 본다
   - 끈 경우: 저장 시각을 보지 않고 모두 칸에 넣는다(지연 0). 과거 자료는 재생·재구축으로 나중에 일괄 저장되어
     `persisted_at`이 원천 시각보다 훨씬 늦으므로, 학습에 닫힘 규칙을 걸면 거의 모든 행이 빠지기 때문이다
   - 같은 실행(`execution_id`)의 리비전이 여럿이면 유입·완료 각각 **닫힘 전에 저장된 것 중 최신 리비전**(`revision_no`, 같으면
     입력 순서 뒤) 1개만 센다(끈 경우 = 전체 중 최신). `execution_id`가 없는 행은 행마다 따로
   - 지연 도착(`late_rows`, evidence `summary.lateRows`): 창 안 칸에 속하는 관측 리비전 중 그 칸 닫힘 시각보다 늦고 `watermarkAt`
     이하에 저장된 것의 수. 세는 단위는 관측 리비전 1개(START·END 칸 중 하나라도 늦어 빠졌으면 1건, 둘 다 빠져도 1건)
   - 칸 값(`bin_values`, evidence `bins`·`lastBin`용): `arrivals`·`completions`·`elapsedMedianMs`·`elapsedP95Ms`(그 칸 처리시간
     p50·p95, 값이 없으면 null)·`failures`·`failureRatio`(실패/완료, 완료 0이면 null). 숫자는 `round_evidence`
3. tick·창
   - tick t(정수 칸 번호) = **창 끝**(그 칸은 포함하지 않음). 창 = 칸 [t−W, t), W = `lookbackMinutes`(학습 허용 15·30·60,
     `LOOKBACK_MINUTES_MAX` 60 — 넘으면 거절)
   - 짧은 창 = 마지막 5칸 [t−5, t). 처리시간 이동의 앞쪽 = 앞 ⌊W/2⌋칸, 뒤쪽 = 뒤 ⌈W/2⌉칸
4. 창 변수 `trend-features-v1`(순서 고정 `FEATURE_NAMES`)
   - `arrivals_w` = 창 유입 수, `arrivals_5` = 짧은 창 유입 수
   - `backlog_w` = log1p(창 유입) − log1p(창 완료)
   - `fail_rate_w` = 창 실패 / 창 완료. 완료 0건이면 None
   - `elapsed_p95_w` = 창 처리시간 p95(ms). 처리시간 값이 없으면 None
   - `elapsed_shift` = log1p(뒤쪽 p50) − log1p(앞쪽 p50). 한쪽이라도 처리시간 값이 없으면 0
   - 분위수는 선형 보간(numpy 기본 `linear`, 값 n개를 정렬해 위치 (n−1)·q)
5. 변환·키별 정규화
   - 변환(`transform`): `LOG_FEATURES`(arrivals_w·arrivals_5·elapsed_p95_w)는 log1p, 나머지는 그대로. None은 None
   - 키별 z(`normalize`) = (x − 중앙값) / max(1.4826 × MAD, 바닥값), [−10, 10]으로 자름. 바닥값 `MAD_FLOOR`
     (건수류 0.1, 비율 0.01, 처리시간류 0.05). x가 None이거나 그 변수의 중앙값이 None이면 z = 0(중립)
   - 키 기준값(`key_reference`): 학습 fit tick의 변환값으로 변수별 중앙값·MAD를 구한다. None 값은 중앙값·MAD 계산에서 뺀다
     (변수의 값이 하나도 없으면 그 변수 중앙값·MAD = None). `expectedCountW` = fit tick `arrivals_w`(원래 건수) 중앙값.
     활동 칸(유입 또는 완료 ≥ 1) 수가 `MIN_REFERENCE_ACTIVE_BINS`(60) 미만이면 그 키는 `median`·`mad` = None
6. tick 상태(`tick_status` → `NotReady(cause, detail)` 또는 None = 점수 냄. 앞에서부터 처음 맞는 사유. `frame_mismatch`·`failure`는
   호출자 몫이라 이 모듈 밖이고 그 둘이 먼저다)
   1. `coverage_unknown`: 창 W칸 중 수집 범위를 확인하지 못한 칸이 있음(0으로 바꾸지 않음). tick은 만들되 not_ready로 둔다.
      범위는 호출자가 `Coverage(start, end, unconfirmed_bins)`로 넘긴다(범위 밖 칸·`unconfirmed_bins` 칸 = 미확인).
      학습·평가는 이 tick을 점수 계산에서 뺀다
   2. `new_key`: 기준값 표(`keyReference`)에 없는 키
   3. `insufficient_history`: 세부 `detail` = `reference`(표에는 있으나 `median`이 None) / `window`(창 시작 < 이력 시작).
      둘 다 맞으면 `reference`. 이력 시작은 호출자가 준다 — 판정 = 그 시계열 모델 버전이 활성 집합에 들어간 리비전의 적용 시각,
      Trainer 학습 = 그 키의 첫 활동 칸, Trainer 검증 평가 = 모은 전체 시계열의 첫 활동 칸(Trainer는 스냅샷 멤버 전부를 모아 원천 시각 tick 순으로 몫을 나눈다 — model-version.md "시계열 모델" 절)
   4. `insufficient_traffic`: 창 `arrivals_w` < `minTraffic` 이고 키 `expectedCountW` < `minTraffic`(`expectedCountW`가 없으면 미만)
7. 구간 묶음(`advance_interval`·`group_intervals`)
   - tick 결과: `anomaly`(T) / `normal` / `not_ready` / `failed`. 틈 = (다음 T − 앞 T)/1분 − 1(사이의 normal·not_ready·failed tick과
     tick이 만들어지지 않은 분도 틈으로 센다)
   - 새 T: 틈 ≤ `EPISODE_GAP_MINUTES`(10)면 앞 구간에 잇고, 넘으면 앞 구간을 닫고 새 구간을 연다
   - T가 아닌 tick `t`: `t − 마지막 T ≥ 11`(= 틈 상한 + 1)이면 그 tick에서 닫는다. 끝 tick(`group_intervals(end_tick=)`)도 같은 규칙
   - 활성 모델 버전·W가 바뀌면 그 회차 처음에 열린 구간을 닫는다(`advance_interval(..., version_changed=True)` 또는 `close_interval`)
   - 구간 = (첫 T tick, 마지막 T tick, 닫힘 여부, T 수, not_ready 분 = 첫 T와 마지막 T 사이 not_ready tick 수)
8. 판정 근거(`evidence_features`·`round_evidence`): `features = {recipe, aggregationRuleVersion, values}`. `values` = 변수 이름 → 값
   (원래 단위 6개 + 키별 z `<이름>_z` 6개 = 12개, 상한 `FEATURE_VALUES_MAX` 64). 값이 없는 변수는 null. evidence 숫자는
   소수 넷째 자리 반올림, JSON 표기 13자를 넘으면 자릿수를 줄이고 그래도 넘거나 절댓값 1e13 이상인 실수는 거절(evidence 상한 `EVIDENCE_MAX_BYTES` 16,384의 전제)
"""
from __future__ import annotations

import json
import math
from bisect import bisect_left
from dataclasses import dataclass, field, replace
from datetime import datetime, timezone
from typing import Any, Iterable, Mapping, Sequence
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

AGGREGATION_RULE_VERSION = "trend-aggregation-v1"
FEATURE_RECIPE = "trend-features-v1"
AGGREGATION_KEY = "source_adapter_process"
TIMEZONE = "Asia/Seoul"  # 원본 clock_basis가 verified가 아닐 때의 가정 시간대
BIN_MINUTES = 1
ALLOWED_LATENESS_SEC = 120
LOOKBACK_CHOICES = (15, 30, 60)  # 학습 요청 허용값(model-version.md)
LOOKBACK_MINUTES_MAX = 60  # 계약 상한(Detector DB CHECK 1~60)
EPISODE_GAP_MINUTES = 10
MIN_TRAFFIC = 5
EVIDENCE_MAX_BYTES = 16384
FEATURE_VALUES_MAX = 64
EVIDENCE_NUMBER_DIGITS = 4
EVIDENCE_NUMBER_MAX_CHARS = 13
EVIDENCE_NUMBER_ABS_MAX = 1e13
DEFAULT_LOOKBACK_MINUTES = 30
SHORT_WINDOW_BINS = 5
FEATURE_NAMES = ("arrivals_w", "arrivals_5", "backlog_w", "fail_rate_w", "elapsed_p95_w", "elapsed_shift")
LOG_FEATURES = frozenset({"arrivals_w", "arrivals_5", "elapsed_p95_w"})
MAD_SCALE = 1.4826
MAD_FLOOR = {"arrivals_w": 0.1, "arrivals_5": 0.1, "backlog_w": 0.1, "fail_rate_w": 0.01,
             "elapsed_p95_w": 0.05, "elapsed_shift": 0.05}
Z_CLIP = 10.0
MIN_REFERENCE_ACTIVE_BINS = 60
FAILED_STATUS = "F"

COVERAGE_UNKNOWN = "coverage_unknown"
NEW_KEY = "new_key"
INSUFFICIENT_HISTORY = "insufficient_history"
INSUFFICIENT_TRAFFIC = "insufficient_traffic"
NOT_READY_REASONS = (COVERAGE_UNKNOWN, NEW_KEY, INSUFFICIENT_HISTORY, INSUFFICIENT_TRAFFIC)
HISTORY_DETAIL_WINDOW = "window"
HISTORY_DETAIL_REFERENCE = "reference"
TICK_ANOMALY = "anomaly"
TICK_NORMAL = "normal"
TICK_NOT_READY = "not_ready"
TICK_FAILED = "failed"
TICK_STATUSES = (TICK_ANOMALY, TICK_NORMAL, TICK_NOT_READY, TICK_FAILED)
REJECT_KEY_MISSING = "key_missing"
REJECT_TIME_UNPARSEABLE = "time_unparseable"

Key = tuple[str, str, str]


# ---------- 시각·칸 ----------

def _zone(name: str | None) -> ZoneInfo | None:
    if not name:
        return None
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError, OSError, TypeError):
        return None


def source_timezone(clock_basis: Any) -> tuple[str, bool]:
    """원본 `clock_basis` → (시간대 이름, 가정 여부). verified면 그 `timezone`(없으면 빈 문자열 = 오프셋 없는 원문 해석 불가), 아니면 Asia/Seoul 가정."""
    basis = clock_basis if isinstance(clock_basis, Mapping) else {}
    if basis.get("status") != "verified":
        return TIMEZONE, True
    zone = basis.get("timezone")
    return (zone if isinstance(zone, str) else ""), False


def parse_source_time(value: Any, timezone_name: str | None = TIMEZONE) -> datetime | None:
    """원천 시각 → UTC aware datetime. 오프셋 없는 값은 `timezone_name`. 빈 값·`\\N`·해석 실패는 None."""
    if isinstance(value, datetime):
        moment = value
    elif isinstance(value, str) and value.strip() not in ("", "\\N"):
        try:
            moment = datetime.fromisoformat(value.strip())
        except ValueError:
            return None
    else:
        return None
    if moment.tzinfo is None or moment.utcoffset() is None:
        zone = _zone(timezone_name)
        if zone is None:
            return None
        moment = moment.replace(tzinfo=zone)
    try:
        return moment.astimezone(timezone.utc)
    except (OverflowError, ValueError):
        return None


def parse_persisted(value: Any) -> datetime | None:
    """서버 저장 시각(aware datetime 또는 오프셋 있는 ISO 문자열). 없으면 None(닫힘 전으로 본다)."""
    if value is None:
        return None
    moment = datetime.fromisoformat(value) if isinstance(value, str) else value
    if not isinstance(moment, datetime) or moment.tzinfo is None or moment.utcoffset() is None:
        raise ValueError("persisted_at_requires_offset")
    return moment.astimezone(timezone.utc)


def bin_of(moment: datetime) -> int:
    """칸 번호 = UTC epoch 분(내림)."""
    return math.floor(moment.timestamp() / 60)


def bin_start(bin_index: int) -> datetime:
    return datetime.fromtimestamp(bin_index * 60, tz=timezone.utc)


def bin_closes_at(bin_index: int, lateness_sec: int = ALLOWED_LATENESS_SEC) -> datetime:
    """칸 닫힘 시각 = 칸 끝 + lateness. 창 마지막 칸(tick t − 1)의 닫힘 시각 = evidence `watermarkAt`."""
    return datetime.fromtimestamp((bin_index + 1) * 60 + lateness_sec, tz=timezone.utc)


def bin_label(bin_index: int, timezone_name: str = TIMEZONE) -> str:
    """사람이 읽는 칸(또는 tick) 시각 — 기본 Asia/Seoul ISO 8601."""
    return bin_start(bin_index).astimezone(_zone(timezone_name) or timezone.utc).isoformat()


def key_id(adapter_type: str, process_id: str) -> str:
    """산출물 `keyReference`의 키 문자열(source는 모델 1개 = source 1개라 넣지 않는다)."""
    return json.dumps([adapter_type, process_id], ensure_ascii=False, separators=(",", ":"))


# ---------- 칸 집계 ----------

@dataclass
class BinCounts:
    arrivals: int = 0
    completions: int = 0
    failures: int = 0
    elapsed_ms: list[float] = field(default_factory=list)

    @property
    def active(self) -> bool:
        return self.arrivals + self.completions > 0


@dataclass(frozen=True)
class LateObservation:
    """닫힘 시각보다 늦게 저장돼 빠진 관측 리비전 1개. `bins` = 빠진 칸(유입·완료 칸 중 늦은 것)."""
    key: Key
    bins: tuple[int, ...]
    persisted_at: datetime


@dataclass
class Aggregation:
    bins: dict[Key, dict[int, BinCounts]]
    rejected: dict[str, int]
    row_count: int
    late: list[LateObservation] = field(default_factory=list)

    def active_bins(self) -> set[int]:
        return {index for counts in self.bins.values() for index, item in counts.items() if item.active}


def _text(value: Any) -> str | None:
    return value if isinstance(value, str) and value.strip() not in ("", "\\N") else None


def aggregate_rows(rows: Iterable[Mapping[str, Any]], *, source_id: str, apply_lateness: bool,
                   lateness_sec: int = ALLOWED_LATENESS_SEC, timezone_name: str | None = TIMEZONE) -> Aggregation:
    """PROCESS 행 → 키 × 1분 칸 집계(모듈 docstring 1·2).

    행 키: `adapter_type`, `process_id`, `start_time_raw`, `end_time_raw`, `status`, 선택 `persisted_at`·`execution_id`·`revision_no`.
    `apply_lateness`: 판정 True(칸 닫힘 시각 검사), 학습·Trainer 평가 일괄 경로 False(전부 포함, 지연 0). 기본값을 두지 않는다.
    `timezone_name`: 오프셋 없는 원천 시각에 붙일 시간대(`source_timezone(clock_basis)[0]`).
    """
    rejected: dict[str, int] = {}
    chosen: dict[tuple[Any, str], tuple[tuple[int, int], tuple]] = {}
    late: list[LateObservation] = []
    count = 0
    for index, row in enumerate(rows):
        count += 1
        adapter, process = _text(row.get("adapter_type")), _text(row.get("process_id"))
        if adapter is None or process is None:
            rejected[REJECT_KEY_MISSING] = rejected.get(REJECT_KEY_MISSING, 0) + 1
            continue
        start = parse_source_time(row.get("start_time_raw"), timezone_name)
        end = parse_source_time(row.get("end_time_raw"), timezone_name)
        if start is None and end is None:
            rejected[REJECT_TIME_UNPARSEABLE] = rejected.get(REJECT_TIME_UNPARSEABLE, 0) + 1
            continue
        key: Key = (str(source_id), adapter, process)
        persisted = parse_persisted(row.get("persisted_at")) if apply_lateness else None
        identity = ("execution", str(row["execution_id"])) if row.get("execution_id") is not None else ("row", index)
        revision = row.get("revision_no")
        order = (int(revision) if isinstance(revision, int) and not isinstance(revision, bool) else 0, index)
        elapsed = (end - start).total_seconds() * 1000 if start is not None and end is not None and end >= start else None
        contributions = []
        if start is not None:
            contributions.append(("arrival", bin_of(start), None))
        contributions.append(("completion", bin_of(end if end is not None else start),
                              (row.get("status") == FAILED_STATUS, elapsed)))
        late_bins = []
        for kind, index_bin, payload in contributions:
            if persisted is not None and persisted.timestamp() > (index_bin + 1) * 60 + lateness_sec:
                late_bins.append(index_bin)
                continue
            group = (identity, kind)
            previous = chosen.get(group)
            if previous is None or order > previous[0]:
                chosen[group] = (order, (key, index_bin, payload))
        if late_bins:
            late.append(LateObservation(key, tuple(sorted(set(late_bins))), persisted))
    bins: dict[Key, dict[int, BinCounts]] = {}
    for (_, kind), (_, (key, index_bin, payload)) in chosen.items():
        item = bins.setdefault(key, {}).setdefault(index_bin, BinCounts())
        if kind == "arrival":
            item.arrivals += 1
        else:
            item.completions += 1
            failed, elapsed = payload
            item.failures += 1 if failed else 0
            if elapsed is not None:
                item.elapsed_ms.append(elapsed)
    for counts in bins.values():
        for item in counts.values():
            item.elapsed_ms.sort()
    return Aggregation(bins, rejected, count, late)


def late_rows(aggregation: Aggregation, key: Key, first: int, until: int, watermark_at: datetime) -> int:
    """evidence `summary.lateRows`: 칸 [first, until)에 늦게 저장돼 빠진 관측 리비전 중 `watermark_at` 이하에 저장된 것의 수(리비전당 1)."""
    return sum(1 for item in aggregation.late
               if item.key == key and item.persisted_at <= watermark_at and any(first <= b < until for b in item.bins))


def round_evidence(value: Any) -> Any:
    """evidence 숫자 반올림: None 그대로, 정수 그대로, 실수는 소수 넷째 자리. JSON 표기가 13자를 넘으면 자릿수를 줄이고
    그래도 넘거나 유한하지 않으면 ValueError(`evidence_number_invalid`)."""
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError("evidence_number_invalid")
    if isinstance(value, int):
        if len(json.dumps(value)) > EVIDENCE_NUMBER_MAX_CHARS:
            raise ValueError("evidence_number_invalid")
        return value
    # 절댓값 1e13 이상은 PostgreSQL jsonb 숫자 표기가 17자를 넘을 수 있어 거절한다(evidence 크기 전제).
    if not math.isfinite(value) or abs(value) >= EVIDENCE_NUMBER_ABS_MAX:
        raise ValueError("evidence_number_invalid")
    for digits in range(EVIDENCE_NUMBER_DIGITS, -1, -1):
        rounded = round(float(value), digits) + 0.0  # -0.0 → 0.0
        if len(json.dumps(rounded)) <= EVIDENCE_NUMBER_MAX_CHARS:
            return rounded
    raise ValueError("evidence_number_invalid")


def bin_values(item: BinCounts | None) -> dict[str, Any]:
    """칸 하나의 값(evidence `bins`·`lastBin`용, trend-decision.md 7절 이름). 처리시간은 그 칸 값만의 p50·p95(ms)."""
    item = item if item is not None else BinCounts()
    return {"arrivals": item.arrivals, "completions": item.completions,
            "elapsedMedianMs": round_evidence(quantile(item.elapsed_ms, 0.5)),
            "elapsedP95Ms": round_evidence(quantile(item.elapsed_ms, 0.95)),
            "failures": item.failures,
            "failureRatio": round_evidence(item.failures / item.completions) if item.completions else None}


# ---------- 수집 범위 ----------

class Coverage:
    """수집 범위를 확인한 칸 [start, end) 중 `unknown` 칸을 뺀 것. 범위 밖 칸은 모두 미확인이다.

    판정 쪽은 수집 범위 근거에서(최소판은 모든 칸 확인 — trend-decision.md 2절), 학습 쪽은 대용 규칙(`training_coverage`)으로 만든다.
    """

    def __init__(self, start: int, end: int, unknown: Iterable[int] = ()):
        # unknown = 호출자가 범위 미확인으로 표시한 칸(unconfirmed_bins).
        self.start, self.end = int(start), int(end)
        self.unknown = sorted({int(item) for item in unknown if self.start <= item < self.end})

    def covers(self, first: int, until: int) -> bool:
        """칸 [first, until)이 모두 확인됐는가."""
        if first < self.start or until > self.end or first >= until:
            return False
        position = bisect_left(self.unknown, first)
        return position == len(self.unknown) or self.unknown[position] >= until

    def to_dict(self) -> dict[str, Any]:
        return {"start": self.start, "end": self.end, "unknown": list(self.unknown)}


def training_coverage(aggregation: Aggregation, *, excluded: Iterable[tuple[datetime, datetime]] = ()) -> Coverage:
    """학습·Trainer 평가 쪽 대용 수집 범위(스냅샷에 수집 범위 이력이 없음). 원천 시각만 본다(저장 시각은 재생 자료에서 뜻이 없음).

    - 범위: 받은 행(Trainer는 스냅샷 멤버 전부)의 첫 활동 칸 다음 칸 ~ 마지막 활동 칸 앞 칸. 양 끝 칸은 자료 경계에서 잘렸을 수 있어 미확인으로 둔다
    - 모든 키가 0건인 칸(전체 공백)은 미확인
    - 학습 제외 구간과 겹치는 칸은 미확인(구간 시각을 원천 시각 분 축에 그대로 놓는다)
    """
    active = aggregation.active_bins()
    if not active:
        return Coverage(0, 0)
    first, end = min(active) + 1, max(active)
    unknown = {index for index in range(first, max(first, end)) if index not in active}
    for start_at, until_at in excluded:
        unknown.update(range(bin_of(start_at), math.ceil(until_at.timestamp() / 60)))
    return Coverage(first, max(first, end), unknown)


# ---------- 창 변수 ----------

def quantile(sorted_values: Sequence[float], q: float) -> float | None:
    """선형 보간 분위수(numpy `linear`). 정렬된 값만 받는다. 값이 없으면 None."""
    if not sorted_values:
        return None
    position = (len(sorted_values) - 1) * q
    low = math.floor(position)
    high = min(low + 1, len(sorted_values) - 1)
    return float(sorted_values[low] + (sorted_values[high] - sorted_values[low]) * (position - low))


def median(values: Sequence[float]) -> float | None:
    return quantile(sorted(values), 0.5)


class KeySeries:
    """한 키의 칸 집계를 창 계산용으로 묶는다(건수는 누적합으로 O(1))."""

    def __init__(self, counts: Mapping[int, BinCounts]):
        self.counts = counts
        self.first_active = min((index for index, item in counts.items() if item.active), default=None)
        indices = sorted(counts)
        self._indices = indices
        self._cumulative = {"arrivals": [0], "completions": [0], "failures": [0], "elapsed": [0], "active": [0]}
        for index in indices:
            item = counts[index]
            for name, value in (("arrivals", item.arrivals), ("completions", item.completions), ("failures", item.failures),
                                ("elapsed", len(item.elapsed_ms)), ("active", int(item.active))):
                self._cumulative[name].append(self._cumulative[name][-1] + value)

    def total(self, name: str, first: int, until: int) -> int:
        """칸 [first, until)의 합."""
        values = self._cumulative[name]
        return values[bisect_left(self._indices, until)] - values[bisect_left(self._indices, first)]

    def elapsed_halves(self, first: int, middle: int, until: int) -> tuple[list[float], list[float]]:
        """창 [first, until)을 한 번만 훑어 처리시간을 앞쪽 [first, middle)·뒤쪽 [middle, until)으로 나눠 정렬해 돌려준다."""
        if not self.total("elapsed", first, until):
            return [], []
        early: list[float] = []
        late: list[float] = []
        for index in self._indices[bisect_left(self._indices, first):bisect_left(self._indices, until)]:
            (early if index < middle else late).extend(self.counts[index].elapsed_ms)
        early.sort()
        late.sort()
        return early, late


@dataclass(frozen=True)
class WindowValues:
    """tick 하나의 창 변수(원래 단위)와 보조 값."""
    values: dict[str, float | None]
    completions: int


def window_values(series: KeySeries, tick: int, lookback: int) -> WindowValues:
    if isinstance(lookback, bool) or not isinstance(lookback, int) or not 1 <= lookback <= LOOKBACK_MINUTES_MAX:
        raise ValueError("invalid_lookback_minutes")
    first = tick - lookback
    arrivals = series.total("arrivals", first, tick)
    completions = series.total("completions", first, tick)
    failures = series.total("failures", first, tick)
    early, late_half = series.elapsed_halves(first, first + lookback // 2, tick)
    early_p50, late_p50 = quantile(early, 0.5), quantile(late_half, 0.5)
    whole = sorted(early + late_half)  # 정렬된 두 묶음의 병합(선형)
    values: dict[str, float | None] = {
        "arrivals_w": float(arrivals),
        "arrivals_5": float(series.total("arrivals", tick - SHORT_WINDOW_BINS, tick)),
        "backlog_w": math.log1p(arrivals) - math.log1p(completions),
        "fail_rate_w": failures / completions if completions else None,
        "elapsed_p95_w": quantile(whole, 0.95),
        "elapsed_shift": math.log1p(late_p50) - math.log1p(early_p50) if early_p50 is not None and late_p50 is not None else 0.0,
    }
    return WindowValues(values, completions)


def transform(values: Mapping[str, float | None]) -> dict[str, float | None]:
    return {name: (math.log1p(values[name]) if name in LOG_FEATURES and values[name] is not None else values[name])
            for name in FEATURE_NAMES}


def key_reference(adapter_type: str, process_id: str, transformed: Sequence[Mapping[str, float | None]],
                  arrivals_w: Sequence[float], active_bins: int) -> dict[str, Any]:
    """키 기준값 표 항목(모듈 docstring 5). `transformed`·`arrivals_w`는 그 키의 fit tick 값."""
    eligible = active_bins >= MIN_REFERENCE_ACTIVE_BINS and bool(transformed)
    medians: list[float | None] = []
    mads: list[float | None] = []
    for name in FEATURE_NAMES:
        observed = [row[name] for row in transformed if row[name] is not None]
        center = median(observed)
        medians.append(center)
        mads.append(median([abs(value - center) for value in observed]) if center is not None else None)
    return {"adapterType": adapter_type, "processId": process_id,
            "median": medians if eligible else None, "mad": mads if eligible else None,
            "expectedCountW": median(arrivals_w) if eligible else None,
            "activeBins": int(active_bins), "trainingTicks": len(transformed)}


def normalize(transformed: Mapping[str, float | None], reference: Mapping[str, Any]) -> list[float]:
    """키별 z 벡터(`FEATURE_NAMES` 순서). 기준값이 없는 변수·값이 None인 변수는 0."""
    medians, mads = reference.get("median"), reference.get("mad")
    vector = []
    for position, name in enumerate(FEATURE_NAMES):
        value = transformed[name]
        center = medians[position] if medians else None
        if value is None or center is None:
            vector.append(0.0)
            continue
        spread = mads[position] if mads and mads[position] is not None else 0.0
        z = (value - center) / max(MAD_SCALE * spread, MAD_FLOOR[name])
        vector.append(max(-Z_CLIP, min(Z_CLIP, z)))
    return vector


def evidence_features(values: Mapping[str, float | None], z: Sequence[float] | None = None) -> dict[str, Any]:
    """판정 근거 `features` 형식: `{recipe, aggregationRuleVersion, values}`(값은 `round_evidence`). z가 있으면 `<이름>_z`도 싣는다."""
    entries: dict[str, Any] = {name: round_evidence(values[name]) for name in FEATURE_NAMES}
    if z is not None:
        if len(z) != len(FEATURE_NAMES):
            raise ValueError("feature_schema_mismatch")
        entries.update({f"{name}_z": round_evidence(float(value)) for name, value in zip(FEATURE_NAMES, z)})
    if len(entries) > FEATURE_VALUES_MAX:
        raise ValueError("evidence_features_too_many")
    return {"recipe": FEATURE_RECIPE, "aggregationRuleVersion": AGGREGATION_RULE_VERSION, "values": entries}


# ---------- tick 상태 ----------

@dataclass(frozen=True)
class NotReady:
    """not_ready 사유. `detail`은 `insufficient_history`일 때만 `window`|`reference`(evidence `notReady.detail`)."""
    cause: str
    detail: str | None = None


def tick_status(*, covered: bool, reference: Mapping[str, Any] | None, history_ok: bool,
                arrivals_w: float, min_traffic: float = MIN_TRAFFIC) -> NotReady | None:
    """not_ready 사유(우선순위 순) 또는 None(점수 냄). 모듈 docstring 6. `history_ok` = 창 시작 ≥ 이력 시작."""
    if not covered:
        return NotReady(COVERAGE_UNKNOWN)
    if reference is None:
        return NotReady(NEW_KEY)
    if reference.get("median") is None:
        return NotReady(INSUFFICIENT_HISTORY, HISTORY_DETAIL_REFERENCE)
    if not history_ok:
        return NotReady(INSUFFICIENT_HISTORY, HISTORY_DETAIL_WINDOW)
    expected = reference.get("expectedCountW")
    if arrivals_w < min_traffic and (expected is None or expected < min_traffic):
        return NotReady(INSUFFICIENT_TRAFFIC)
    return None


# ---------- 구간 묶음 ----------

@dataclass(frozen=True)
class TrendInterval:
    first_tick: int
    last_anomaly_tick: int
    closed: bool
    anomaly_count: int
    not_ready_minutes: int


@dataclass(frozen=True)
class OpenInterval:
    """열린 구간 상태. `pending_not_ready` = 마지막 T 뒤에 본 not_ready tick 수(다음 T가 오면 구간에 더한다)."""
    first_tick: int
    last_anomaly_tick: int
    anomaly_count: int
    not_ready_minutes: int
    pending_not_ready: int = 0

    def interval(self, closed: bool) -> TrendInterval:
        return TrendInterval(self.first_tick, self.last_anomaly_tick, closed, self.anomaly_count, self.not_ready_minutes)


def interval_gap(last_anomaly_tick: int, tick: int) -> int:
    """틈(분) = (tick − 마지막 T)/1분 − 1. tick이 만들어지지 않은 분도 센다."""
    return tick - last_anomaly_tick - 1


def _expired(state: OpenInterval, tick: int, gap_minutes: int) -> bool:
    """T가 아닌 tick(또는 끝 tick)에서 닫을 때인가: tick − 마지막 T ≥ 틈 상한 + 1."""
    return tick - state.last_anomaly_tick >= gap_minutes + 1


def close_interval(state: OpenInterval | None) -> TrendInterval | None:
    """열린 구간을 지금 닫는다(활성 모델 버전·W 변경, 모델 없음 등). 없으면 None."""
    return None if state is None else state.interval(True)


def advance_interval(state: OpenInterval | None, tick: int, status: str, gap_minutes: int = EPISODE_GAP_MINUTES,
                     *, version_changed: bool = False) -> tuple[OpenInterval | None, TrendInterval | None]:
    """증분 묶음: (열린 구간 상태, 새 tick) → (갱신된 상태, 이번에 닫힌 구간 또는 None). tick은 키마다 시각 순으로 넣는다.

    `version_changed=True`(이 회차에 활성 모델 버전·W가 바뀜)면 열린 구간을 먼저 닫고 새 tick부터 다시 묶는다.
    """
    if status not in TICK_STATUSES:
        raise ValueError("invalid_tick_status")
    closed = None
    if state is not None:
        if tick <= state.last_anomaly_tick:
            raise ValueError("tick_out_of_order")
        if version_changed or (interval_gap(state.last_anomaly_tick, tick) > gap_minutes if status == TICK_ANOMALY
                               else _expired(state, tick, gap_minutes)):
            closed, state = state.interval(True), None
    if status == TICK_ANOMALY:
        if state is None:
            return OpenInterval(tick, tick, 1, 0), closed
        return replace(state, last_anomaly_tick=tick, anomaly_count=state.anomaly_count + 1,
                       not_ready_minutes=state.not_ready_minutes + state.pending_not_ready, pending_not_ready=0), closed
    if status == TICK_NOT_READY and state is not None:
        return replace(state, pending_not_ready=state.pending_not_ready + 1), closed
    return state, closed


def group_intervals(ticks: Iterable[tuple[int, str]], *, gap_minutes: int = EPISODE_GAP_MINUTES,
                    end_tick: int | None = None) -> list[TrendInterval]:
    """한 키의 (tick, 상태) 열 → 구간 목록. 끝에 열린 구간은 `end_tick` − 마지막 T ≥ 11이면 닫고, 아니면 열린 채 둔다."""
    state: OpenInterval | None = None
    found: list[TrendInterval] = []
    for tick, status in sorted(ticks):
        state, closed = advance_interval(state, tick, status, gap_minutes)
        if closed is not None:
            found.append(closed)
    if state is not None:
        found.append(state.interval(end_tick is not None and _expired(state, end_tick, gap_minutes)))
    return found
