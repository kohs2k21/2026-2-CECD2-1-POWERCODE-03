"""시계열 판정의 키 × 1분 칸 증분 집계(contracts/trend-decision.md 2절, 16절).

관측 행은 저장 시각(`persisted_at`) 순으로 한 번만 읽어 자기가 들어갈 칸(유입 = START 분, 완료 = END 분, END가 없거나 해석 실패면
START 분)의 **열린 칸 누적값**에 더하고 행 자체는 버린다. 칸 b는 서버 시각이 b 닫힘(칸 끝 + 120초)에 이르러 그때까지 저장된 행을
모두 읽은 뒤 닫는다(`advance`). 닫힌 칸 값은 다시 바뀌지 않는다(2절 "닫힌 칸 값이 뒤 tick에서 바뀌지 않게").

공용 모듈과의 관계(시험 `tests/test_trend_bins.py`가 고정)
- 칸 값: 칸 b의 값 = `trend_aggregation.aggregate_rows(b 닫힘 이하에 저장된 행, apply_lateness=True)`의 칸 b 값과 같다
  (시각 해석·칸 번호·리비전 선택·지연 판단은 공용 함수 `parse_source_time`·`bin_of` 규칙 그대로)
- 지연 건수: `trend_aggregation.late_rows`와 같다(관측 리비전당 1, `watermarkAt` 이하)
- 창 변수: `trend_aggregation.window_values`와 같은 값(같은 식, 분위수는 같은 순서 통계량 2개를 numpy로 골라 같은 산술로 보간)
- 다른 점(계약 쪽이 정본): 공용 `aggregate_rows`를 창 전체에 한 번에 돌리면, 앞 칸이 닫힌 뒤 그 실행의 더 높은 리비전이 다른 칸으로
  옮겨 기한 안에 저장된 경우 앞 칸 값이 뒤 tick에서 바뀐다. 여기서는 닫힌 칸을 바꾸지 않는다

리비전: 실행(`execution_id`)마다 유입·완료 각각 기한 안 최신 리비전 1개(공용 규칙). 리비전 1만 있는 실행은 상태를 두지 않고,
리비전 2 이상 행이 오면 그 실행의 앞 리비전을 DB에서 한 번 읽어 앞 기여를 열린 칸에서 빼고 바꾼다(운영 자료는 실행당 리비전이
거의 1개라 드묾). 읽는 순서는 (persisted_at, revision_no, id)로 고정한다 — 그래서 앞 리비전 조회(revision_no < r,
persisted_at ≤ 그 행)에 걸리는 행은 모두 이미 읽어 더한 행이다(저장 시각이 같아도 낮은 리비전이 먼저). 낮은 리비전이 나중에
읽히면(저장 시각이 더 늦음) 무시한다. 없는 기여를 빼려 하면(방어) 빼지 않고 경고 로그를 남긴다.

메모리 경계: 열린 칸의 누적값(키 × 열린 칸, 완료 처리시간 값 1개당 파이썬 float 약 40바이트) + 닫힌 칸 W(+5)분(처리시간 값 1개당
numpy 8바이트 — 창 분위수를 정확히 내려면 값이 필요) + 겹침 읽기 id(최근 `READ_OVERLAP_SECONDS`초) + 창 변수 계산의 일시 몫(가장
큰 키의 창 값 × 2 — 창을 한 번 이어 붙이고 반쪽 분위수에 한 번 더 복사). 추정 바이트가 `MEMORY_BUDGET_BYTES`를 넘으면
`TrendCapacityExceeded`(그 회차 실패, 상태 버림). 앞으로 판정할 어떤 tick의 창에도 들지 않는 칸만 가리키는 지연 행은 받을 때 버린다.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
import logging
import math
from typing import Any, Iterable, Mapping

import numpy as np

import trend_aggregation as ta

Key = tuple[str, str, str]
LOGGER = logging.getLogger(__name__)
READ_OVERLAP_SECONDS = 10  # 앞 읽기 끝에서 이만큼 겹쳐 다시 읽는다(저장 시각을 받은 뒤 늦게 커밋된 행, id로 중복 제거)
EARLY_MARGIN_SECONDS = 300  # 원천 시각이 저장 시각보다 이만큼 넘게 앞선(미래) 칸 기여는 버린다(시계 차이 허용 폭)
MEMORY_BUDGET_BYTES = 1_500_000_000  # Detector 컨테이너 4GB 중 시계열 몫(행 판정 작업자 몫을 남김)
PENDING_VALUE_BYTES = 40  # 열린 칸 처리시간 값 1개(list 칸 8 + float 객체 24 + 목록 여유분, 소규모 측정으로 맞춤)
CLOSED_VALUE_BYTES = 8  # 닫힌 칸 처리시간 값 1개(numpy float64)
ID_BYTES = 120  # 겹침 읽기 id 1개(UUID 객체 + dict 칸)


class TrendCapacityExceeded(RuntimeError):
    """증분 집계 메모리 추정이 상한을 넘었다. 메시지 = `trend_capacity_exceeded:<추정 바이트>`."""


@dataclass
class ClosedBin:
    arrivals: int
    completions: int
    failures: int
    elapsed: np.ndarray  # 정렬된 처리시간(ms)
    values: dict[str, Any] | None  # `trend_aggregation.bin_values` 결과(evidence `bins`·`lastBin`). 반올림 실패면 None


class _Open:
    __slots__ = ("arrivals", "completions", "failures", "elapsed")

    def __init__(self) -> None:
        self.arrivals = 0
        self.completions = 0
        self.failures = 0
        self.elapsed: list[float] = []


EMPTY = np.empty(0, dtype=np.float64)


def _text(value: Any) -> str | None:
    return value if isinstance(value, str) and value.strip() not in ("", "\\N") else None


def _revision(value: Any) -> int:
    return int(value) if isinstance(value, int) and not isinstance(value, bool) else 0


def quantile(values: np.ndarray, q: float, *, in_place: bool = False) -> float | None:
    """`trend_aggregation.quantile`과 같은 값: 같은 위치의 순서 통계량 2개를 고르고 같은 식으로 보간한다(정렬 없이 O(n)).
    `in_place=True`면 복사하지 않고 `values` 순서를 바꾼다(더 쓰지 않는 배열에만)."""
    count = len(values)
    if not count:
        return None
    position = (count - 1) * q
    low = math.floor(position)
    high = min(low + 1, count - 1)
    kth = (low, high) if high != low else low
    if in_place:
        values.partition(kth)
        picked = values
    else:
        picked = np.partition(values, kth)
    first, second = float(picked[low]), float(picked[high])
    return float(first + (second - first) * (position - low))


class BinWindow:
    """원본 1개·시간대 1개의 칸 증분 집계. `keep` = 닫힌 칸을 남길 수(창 W와 짧은 창 5칸 중 큰 것)."""

    def __init__(self, source_id: Any, timezone_name: str, keep: int, start_bin: int,
                 memory_budget: int = MEMORY_BUDGET_BYTES) -> None:
        self.source = str(source_id)
        self.timezone_name = timezone_name
        self.keep = keep
        self.finalized_through = start_bin - 1
        self.low = ta.bin_start(start_bin) - timedelta(seconds=EARLY_MARGIN_SECONDS)
        self.cursor: datetime | None = None
        self.open: dict[int, dict[Key, _Open]] = {}
        self.closed: dict[Key, dict[int, ClosedBin]] = {}
        self.late: dict[Key, list[tuple[tuple[int, ...], float]]] = {}
        self.tracked: dict[Any, dict[str, tuple]] = {}
        self.recent: dict[Any, float] = {}
        self.open_values = 0
        self.closed_values = 0
        self.rows_read = 0
        self.memory_budget = memory_budget

    # ---------- 읽기·닫기 ----------

    def advance(self, store: Any, until_bin: int) -> None:
        """칸 `until_bin`까지 닫는다. 칸마다 그 칸 닫힘 시각까지 저장된 행을 읽은 뒤 닫는다(포함 규칙)."""
        for index in range(self.finalized_through + 1, until_bin + 1):
            self._read(store, ta.bin_closes_at(index))
            self._close(index)

    def _read(self, store: Any, upper: datetime) -> None:
        if self.cursor is not None and upper <= self.cursor:
            return
        after = self.low if self.cursor is None else max(self.low, self.cursor - timedelta(seconds=READ_OVERLAP_SECONDS))
        overlap_until = self.cursor.timestamp() if self.cursor is not None else None
        floor = upper.timestamp() - READ_OVERLAP_SECONDS
        previous = self.recent
        self.recent = {}
        for count, row in enumerate(store.process_rows(self.source, after, upper), 1):
            self._ingest(store, row, overlap_until, previous, floor)
            if count % 100_000 == 0:
                self._check_capacity()
        self.cursor = upper
        self._check_capacity()

    def _check_capacity(self) -> None:
        estimate = self.memory_estimate()
        if estimate > self.memory_budget:
            raise TrendCapacityExceeded(f"trend_capacity_exceeded:{estimate}")

    def _contributions(self, row: Mapping[str, Any] | tuple) -> tuple[Key, float, list[tuple[str, int, Any]]] | None:
        """(키, 저장 시각 초, [(종류, 칸, 값)]). 키 없음·두 시각 모두 해석 실패면 None(공용 `rejected`와 같음)."""
        _, persisted, _, _, adapter, process, start_raw, end_raw, status = row
        adapter, process = _text(adapter), _text(process)
        if adapter is None or process is None:
            return None
        start = ta.parse_source_time(start_raw, self.timezone_name)
        end = ta.parse_source_time(end_raw, self.timezone_name)
        if start is None and end is None:
            return None
        elapsed = (end - start).total_seconds() * 1000 if start is not None and end is not None and end >= start else None
        items = []
        if start is not None:
            items.append(("arrival", ta.bin_of(start), None))
        items.append(("completion", ta.bin_of(end if end is not None else start), (status == ta.FAILED_STATUS, elapsed)))
        return (self.source, adapter, process), ta.parse_persisted(persisted).timestamp(), items

    def _ingest(self, store: Any, row: tuple, overlap_until: float | None, seen: Mapping[Any, float], floor: float) -> None:
        identifier, persisted = row[0], row[1]
        stamp = persisted.timestamp()
        if stamp > floor:
            self.recent[identifier] = stamp  # 다음 읽기의 겹침 구간에 들 행만 기억한다
        if overlap_until is not None and stamp <= overlap_until and identifier in seen:
            return  # 겹침 구간에서 이미 읽은 행
        self.rows_read += 1
        parsed = self._contributions(row)
        if parsed is None:
            return
        key, stamp, items = parsed
        late_bins, candidates = [], []
        for kind, index, payload in items:
            if stamp > (index + 1) * 60 + ta.ALLOWED_LATENESS_SEC:
                late_bins.append(index)
            elif index * 60 <= stamp + EARLY_MARGIN_SECONDS:
                candidates.append((kind, index, payload))
        # 앞으로 판정할 tick(> 다음에 닫을 칸)의 창은 칸 finalized_through + 2 − keep부터다. 그보다 앞 칸만 가리키는 지연 행은
        # 어느 tick의 lateRows에도 들지 않으므로(7절 — 창 안 칸에 속하는 행만 셈) 받을 때 버린다.
        if late_bins and max(late_bins) >= self.finalized_through + 2 - self.keep:
            self.late.setdefault(key, []).append((tuple(sorted(set(late_bins))), stamp))
        execution, revision = row[2], _revision(row[3])
        if execution is None or (revision <= 1 and execution not in self.tracked):
            for kind, index, payload in candidates:
                self._add(key, kind, index, payload, 1)
            return
        state = self.tracked.get(execution)
        if state is None:
            state = self._track(store, execution, revision, persisted)
        for kind, index, payload in candidates:
            previous = state.get(kind)
            if previous is not None and previous[0] >= revision:
                continue
            if previous is not None:
                self._add(previous[1], kind, previous[2], previous[3], -1)
            state[kind] = (revision, key, index, payload)
            self._add(key, kind, index, payload, 1)

    def _track(self, store: Any, execution: Any, revision: int, persisted: datetime) -> dict[str, tuple]:
        """리비전 2 이상 행이 처음 온 실행: 앞 리비전(이미 읽은 범위)에서 종류별 기한 안 최신 기여를 되살린다."""
        state: dict[str, tuple] = {}
        for row in store.earlier_revisions(execution, revision, self.low, persisted):
            parsed = self._contributions(row)
            if parsed is None:
                continue
            key, stamp, items = parsed
            order = _revision(row[3])
            for kind, index, payload in items:
                if stamp > (index + 1) * 60 + ta.ALLOWED_LATENESS_SEC or index * 60 > stamp + EARLY_MARGIN_SECONDS:
                    continue
                if kind not in state or state[kind][0] < order:
                    state[kind] = (order, key, index, payload)
        self.tracked[execution] = state
        return state

    def _add(self, key: Key, kind: str, index: int, payload: Any, sign: int) -> None:
        if index <= self.finalized_through:
            return  # 이미 닫힌 칸은 바꾸지 않는다(겹침 읽기로 늦게 보인 행 — 14절 한계)
        if sign < 0:
            item = self.open.get(index, {}).get(key)
            if item is None:
                # 방어: 빼려는 칸·키 항목 자체가 없음(아래 건수 부족과 같은 경우). 빈 항목을 만들지 않고 남긴다.
                LOGGER.warning("trend_bins_missing_contribution kind=%s bin=%s", kind, index)
                return
        else:
            item = self.open.setdefault(index, {}).get(key)
            if item is None:
                item = self.open[index][key] = _Open()
        if kind == "arrival":
            if sign < 0 and item.arrivals <= 0:
                LOGGER.warning("trend_bins_missing_contribution kind=arrival bin=%s", index)
                return
            item.arrivals += sign
            return
        failed, elapsed = payload
        if sign < 0 and (item.completions <= 0 or (failed and item.failures <= 0)
                         or (elapsed is not None and elapsed not in item.elapsed)):
            # 방어: 더하지 않은 기여를 빼려 함(읽기 순서가 계약과 다를 때). 빼지 않고 남긴다.
            LOGGER.warning("trend_bins_missing_contribution kind=completion bin=%s", index)
            return
        item.completions += sign
        item.failures += sign if failed else 0
        if elapsed is not None:
            if sign > 0:
                item.elapsed.append(elapsed)
                self.open_values += 1
            else:
                item.elapsed.remove(elapsed)
                self.open_values -= 1

    def _close(self, index: int) -> None:
        for key, item in self.open.pop(index, {}).items():
            self.open_values -= len(item.elapsed)
            if item.arrivals + item.completions <= 0:
                continue
            item.elapsed.sort()
            counts = ta.BinCounts(item.arrivals, item.completions, item.failures, item.elapsed)
            try:
                values = ta.bin_values(counts)
            except ValueError:
                values = None
            self.closed.setdefault(key, {})[index] = ClosedBin(item.arrivals, item.completions, item.failures,
                                                                np.asarray(item.elapsed, dtype=np.float64), values)
            self.closed_values += len(item.elapsed)
        self.finalized_through = index
        oldest = index + 1 - self.keep
        for key in list(self.closed):
            bins = self.closed[key]
            for old in [b for b in bins if b < oldest]:
                self.closed_values -= len(bins.pop(old).elapsed)
            if not bins:
                del self.closed[key]
        for key in list(self.late):
            kept = [item for item in self.late[key] if item[0][-1] >= oldest]
            if kept:
                self.late[key] = kept
            else:
                del self.late[key]
        self.tracked = {execution: state for execution, state in self.tracked.items()
                        if any(item[2] > index for item in state.values())}

    # ---------- tick 값 ----------

    def keys(self) -> set[Key]:
        return set(self.closed) | {key for bins in self.open.values() for key in bins}

    def observed(self, first: int, tick: int) -> set[Key]:
        """창 [first, tick) 칸에 행이 하나라도 있는 키(1절)."""
        return {key for key, bins in self.closed.items()
                if any(first <= index < tick and item.arrivals + item.completions > 0 for index, item in bins.items())}

    def late_rows(self, key: Key, first: int, until: int, watermark_at: datetime) -> int:
        """`trend_aggregation.late_rows`와 같은 값."""
        limit = watermark_at.timestamp()
        return sum(1 for bins, stamp in self.late.get(key, ())
                   if stamp <= limit and any(first <= index < until for index in bins))

    def bin(self, key: Key, index: int) -> ClosedBin | None:
        return self.closed.get(key, {}).get(index)

    def total(self, key: Key, name: str, first: int, until: int) -> int:
        bins = self.closed.get(key, {})
        return sum(getattr(bins[index], name) for index in range(first, until) if index in bins)

    def bin_value(self, key: Key, index: int) -> dict[str, Any]:
        item = self.bin(key, index)
        if item is None:
            return ta.bin_values(None)
        if item.values is None:
            raise ValueError("evidence_number_invalid")
        return item.values

    def _elapsed_window(self, key: Key, first: int, middle: int, until: int) -> tuple[np.ndarray, int]:
        """(창 [first, until) 처리시간을 칸 순서로 이은 새 배열, 앞쪽 [first, middle) 값 수)."""
        bins = self.closed.get(key, {})
        parts = [bins[index].elapsed for index in range(first, until) if index in bins and len(bins[index].elapsed)]
        split = sum(len(bins[index].elapsed) for index in range(first, middle) if index in bins)
        return (np.concatenate(parts) if parts else EMPTY.copy()), split

    def window_values(self, key: Key, tick: int, lookback: int) -> dict[str, float | None]:
        """`trend_aggregation.window_values(KeySeries(칸), tick, lookback).values`와 같은 값."""
        if isinstance(lookback, bool) or not isinstance(lookback, int) or not 1 <= lookback <= ta.LOOKBACK_MINUTES_MAX:
            raise ValueError("invalid_lookback_minutes")
        first = tick - lookback
        middle = first + lookback // 2
        arrivals = self.total(key, "arrivals", first, tick)
        completions = self.total(key, "completions", first, tick)
        failures = self.total(key, "failures", first, tick)
        # 창을 칸 순서로 한 번만 이어 붙이고 앞·뒤쪽은 그 배열의 view로 본다(반쪽 분위수가 복사 1번, 창 p95는 제자리)
        whole, split = self._elapsed_window(key, first, middle, tick)
        early_p50, late_p50 = quantile(whole[:split], 0.5), quantile(whole[split:], 0.5)
        p95 = quantile(whole, 0.95, in_place=True)
        return {
            "arrivals_w": float(arrivals),
            "arrivals_5": float(self.total(key, "arrivals", tick - ta.SHORT_WINDOW_BINS, tick)),
            "backlog_w": math.log1p(arrivals) - math.log1p(completions),
            "fail_rate_w": failures / completions if completions else None,
            "elapsed_p95_w": p95,
            "elapsed_shift": math.log1p(late_p50) - math.log1p(early_p50) if early_p50 is not None and late_p50 is not None else 0.0,
        }

    def memory_estimate(self) -> int:
        """열린 칸 값 + 닫힌 칸 값 + 겹침 id + 창 변수 계산의 일시 몫(가장 큰 키의 닫힌 값 × 2)."""
        largest = max((sum(len(item.elapsed) for item in bins.values()) for bins in self.closed.values()), default=0)
        return (self.open_values * PENDING_VALUE_BYTES + self.closed_values * CLOSED_VALUE_BYTES
                + len(self.recent) * ID_BYTES + 2 * largest * CLOSED_VALUE_BYTES)


def rows_as_tuples(rows: Iterable[Mapping[str, Any]]) -> list[tuple]:
    """시험용: 행 dict → `TrendStore.process_rows` 튜플 모양."""
    return [(row["id"], row["persisted_at"], row.get("execution_id"), row.get("revision_no"), row["adapter_type"],
             row["process_id"], row["start_time_raw"], row["end_time_raw"], row["status"]) for row in rows]
