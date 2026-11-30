"""칸 증분 집계(detector.trend_bins)가 공용 모듈(trend_aggregation)과 같은 값을 내는지 — DB 없이 합성 행으로 본다.

- 칸 b 값 = `aggregate_rows(b 닫힘 이하 저장 행, apply_lateness=True)`의 칸 b(키별 유입·완료·실패·처리시간 목록)
- 지연 건수 = `late_rows`, 창 변수 = `window_values`(같은 칸 값에서, 그리고 창 전체를 tick의 watermarkAt으로 한 번에 집계한 값에서)
- 다른 점 1개(계약 쪽이 정본): 닫힌 칸 뒤에 더 높은 리비전이 다른 칸으로 옮겨 기한 안에 저장되면, 창 전체 일괄 집계는 앞 칸 값을
  바꾸고 증분 집계는 바꾸지 않는다
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path
import random
import sys
import unittest
import uuid

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import trend_aggregation as ta
from detector.trend_bins import BinWindow, quantile, rows_as_tuples

import numpy as np

UTC = timezone.utc
KST = timezone(timedelta(hours=9))
SOURCE = "11111111-1111-1111-1111-111111111111"
START = datetime(2026, 11, 30, 6, 0, tzinfo=UTC)
KEYS = [("FILE", "P1"), ("DB", "P2"), ("SVC", "P3")]
LOOKBACK = 15


class Store:
    def __init__(self, rows):
        self.rows = rows

    def process_rows(self, source, after, until):
        return iter(rows_as_tuples(sorted((r for r in self.rows if after < r["persisted_at"] <= until),
                                          key=lambda r: (r["persisted_at"], r["revision_no"] or 0, str(r["id"])))))

    def earlier_revisions(self, execution, revision, after, until):
        return rows_as_tuples(sorted((r for r in self.rows if r["execution_id"] == execution and r["revision_no"] < revision
                                      and after < r["persisted_at"] <= until), key=lambda r: r["revision_no"]))


def make_row(key, start, end, persisted, *, status="S", execution=None, revision=1, naive=False, start_raw=None):
    def text(moment):
        if moment is None:
            return None
        return moment.astimezone(KST).replace(tzinfo=None).isoformat() if naive else moment.isoformat()
    return {"id": uuid.uuid4(), "persisted_at": persisted, "execution_id": execution or uuid.uuid4(), "revision_no": revision,
            "adapter_type": key[0], "process_id": key[1], "start_time_raw": start_raw if start_raw is not None else text(start),
            "end_time_raw": text(end), "status": status}


def synthetic(seed=7, minutes=50):
    """여러 모양을 섞는다: 늦게 저장(칸 닫힘 뒤), END 없음·END<START·시각 해석 실패, 실패 상태, 시간대 없는 원문,
    같은 칸의 리비전 2, 다른 칸으로 옮기되 앞 칸 닫힘 전에 저장된 리비전 2, 늦게 저장돼 무시되는 리비전 2, 실행 id 없는 행."""
    rng = random.Random(seed)
    rows = []
    for minute in range(minutes):
        for key in KEYS:
            for _ in range(rng.randint(0, 6)):
                start = START + timedelta(minutes=minute, seconds=rng.uniform(0, 59))
                shape = rng.random()
                end = start + timedelta(milliseconds=rng.uniform(50, 90000))
                delay = timedelta(seconds=rng.uniform(1, 30))
                if shape < 0.08:
                    delay = timedelta(seconds=rng.uniform(200, 900))  # 칸 닫힘 뒤
                elif shape < 0.12:
                    end = None
                elif shape < 0.15:
                    end = start - timedelta(seconds=3)
                persisted = (end if end is not None and end > start else start) + delay
                row = make_row(key, start, end, persisted, status="F" if rng.random() < 0.1 else "S",
                               naive=rng.random() < 0.3)
                if rng.random() < 0.03:
                    row["start_time_raw"] = "not-a-time"
                if rng.random() < 0.05:
                    row["execution_id"], row["revision_no"] = None, None
                rows.append(row)
                if row["execution_id"] is not None and rng.random() < 0.15:
                    kind = rng.random()
                    if kind < 0.4:  # 같은 칸 리비전 2(값만 바뀜)
                        second = make_row(key, start, start + timedelta(seconds=2), persisted + timedelta(seconds=5),
                                          status="F", execution=row["execution_id"], revision=2)
                    elif kind < 0.7:  # 다음 칸으로 옮김, 앞 칸 닫힘 전에 저장
                        moved = start + timedelta(minutes=1)
                        second = make_row(key, moved, moved + timedelta(seconds=1),
                                          min(persisted, ta.bin_closes_at(ta.bin_of(start))) - timedelta(seconds=1)
                                          if persisted > moved else persisted + timedelta(seconds=1),
                                          execution=row["execution_id"], revision=2)
                        second["persisted_at"] = max(second["persisted_at"], moved + timedelta(seconds=2))
                        if second["persisted_at"] > ta.bin_closes_at(ta.bin_of(start)):
                            continue
                    else:  # 늦게 저장돼 무시되는 리비전 2
                        second = make_row(key, start, start + timedelta(seconds=1), ta.bin_closes_at(ta.bin_of(start)) +
                                          timedelta(seconds=30), execution=row["execution_id"], revision=2)
                    rows.append(second)
    return rows


def batch(rows, watermark):
    return ta.aggregate_rows([r for r in rows if r["persisted_at"] <= watermark], source_id=SOURCE, apply_lateness=True,
                             timezone_name=ta.TIMEZONE)


def same_bin(incremental, counts):
    if counts is None or not counts.active:
        return incremental is None
    return incremental is not None and (incremental.arrivals, incremental.completions, incremental.failures,
                                        [float(v) for v in incremental.elapsed]) == \
        (counts.arrivals, counts.completions, counts.failures, list(counts.elapsed_ms))


class EquivalenceTest(unittest.TestCase):
    def test_bins_late_rows_and_window_values_match_shared_module(self) -> None:
        rows = synthetic()
        store = Store(rows)
        first_bin = ta.bin_of(START)
        window = BinWindow(SOURCE, ta.TIMEZONE, max(LOOKBACK, ta.SHORT_WINDOW_BINS), first_bin)
        checked = {"bins": 0, "ticks": 0, "late": 0}
        for index in range(first_bin, first_bin + 45):
            window.advance(store, index)
            at_close = batch(rows, ta.bin_closes_at(index))
            for key in KEYS:
                full = (SOURCE, *key)
                self.assertTrue(same_bin(window.bin(full, index), at_close.bins.get(full, {}).get(index)), (key, index))
                checked["bins"] += 1
            tick = index + 1
            if tick - LOOKBACK < first_bin:
                continue
            watermark = ta.bin_closes_at(tick - 1)
            whole = batch(rows, watermark)  # 창 전체를 tick의 watermarkAt으로 한 번에
            for key in KEYS:
                full = (SOURCE, *key)
                late = ta.late_rows(whole, full, tick - LOOKBACK, tick, watermark)
                self.assertEqual(window.late_rows(full, tick - LOOKBACK, tick, watermark), late)
                checked["late"] += late
                expected = ta.window_values(ta.KeySeries(whole.bins.get(full, {})), tick, LOOKBACK).values
                self.assertEqual(window.window_values(full, tick, LOOKBACK), expected, (key, tick))
                for offset in range(LOOKBACK):
                    counts = whole.bins.get(full, {}).get(tick - LOOKBACK + offset)
                    self.assertEqual(window.bin_value(full, tick - LOOKBACK + offset), ta.bin_values(counts))
            checked["ticks"] += 1
        self.assertGreater(checked["late"], 0)  # 지연 행이 실제로 섞였는지
        self.assertGreater(checked["ticks"], 20)

    def test_revision_moved_after_bin_closed_keeps_closed_bin(self) -> None:
        """계약 2절(닫힌 칸 값 불변)이 정본. 창 전체 일괄 집계(`aggregate_rows`)는 앞 칸에서 리비전 1을 뺀다."""
        key = KEYS[0]
        execution = uuid.uuid4()
        start = START + timedelta(minutes=1, seconds=10)
        first = make_row(key, start, start + timedelta(seconds=1), start + timedelta(seconds=5), execution=execution)
        moved = START + timedelta(minutes=4, seconds=10)
        second = make_row(key, moved, moved + timedelta(seconds=1), moved + timedelta(seconds=5), execution=execution, revision=2)
        rows = [first, second]
        window = BinWindow(SOURCE, ta.TIMEZONE, 15, ta.bin_of(START))
        window.advance(Store(rows), ta.bin_of(moved))
        full = (SOURCE, *key)
        a, b = ta.bin_of(start), ta.bin_of(moved)
        self.assertEqual((window.bin(full, a).arrivals, window.bin(full, b).arrivals), (1, 1))
        self.assertTrue(same_bin(window.bin(full, a), batch(rows, ta.bin_closes_at(a)).bins[full][a]))
        later = batch(rows, ta.bin_closes_at(b))
        self.assertNotIn(a, later.bins[full])  # 일괄 집계는 닫힌 칸 a를 바꾼다(차이 — 보고 대상)

    def test_revision_replaces_open_bin_contribution(self) -> None:
        key = KEYS[1]
        execution = uuid.uuid4()
        start = START + timedelta(minutes=2, seconds=5)
        rows = [make_row(key, start, start + timedelta(seconds=1), start + timedelta(seconds=3), execution=execution),
                make_row(key, start, start + timedelta(seconds=9), start + timedelta(seconds=20), status="F",
                         execution=execution, revision=2)]
        window = BinWindow(SOURCE, ta.TIMEZONE, 15, ta.bin_of(START))
        window.advance(Store(rows), ta.bin_of(start))
        item = window.bin((SOURCE, *key), ta.bin_of(start))
        self.assertEqual((item.arrivals, item.completions, item.failures, list(item.elapsed)), (1, 1, 1, [9000.0]))

    def test_same_persisted_revisions_in_either_input_order(self) -> None:
        """리비전 1·2가 같은 저장 시각이면 읽는 순서(persisted_at, revision_no, id) 때문에 1이 먼저다. 입력 순서와 무관하게
        공용 모듈과 같은 값이고 예외가 없다(앞 리비전 조회는 이미 더한 행만 되살림)."""
        key = KEYS[0]
        execution = uuid.uuid4()
        start = START + timedelta(minutes=2, seconds=5)
        persisted = start + timedelta(seconds=10)
        other = make_row(key, start, start + timedelta(seconds=4), persisted - timedelta(seconds=1))
        first = make_row(key, start, start + timedelta(seconds=1), persisted, execution=execution)
        second = make_row(key, start, start + timedelta(seconds=2), persisted, execution=execution, revision=2)
        full, index = (SOURCE, *key), ta.bin_of(start)
        expected = batch([other, first, second], ta.bin_closes_at(index)).bins[full][index]
        self.assertEqual((expected.arrivals, expected.completions, expected.elapsed_ms), (2, 2, [2000.0, 4000.0]))
        for rows in ([other, first, second], [other, second, first], [second, first]):
            window = BinWindow(SOURCE, ta.TIMEZONE, 15, ta.bin_of(START))
            window.advance(Store(rows), index)
            self.assertTrue(same_bin(window.bin(full, index), batch(rows, ta.bin_closes_at(index)).bins[full][index]))

    def test_lower_revision_read_later_is_ignored(self) -> None:
        key = KEYS[1]
        execution = uuid.uuid4()
        start = START + timedelta(minutes=2, seconds=5)
        rows = [make_row(key, start, start + timedelta(seconds=1), start + timedelta(seconds=20), execution=execution),
                make_row(key, start, start + timedelta(seconds=7), start + timedelta(seconds=10), execution=execution,
                         revision=2)]
        window = BinWindow(SOURCE, ta.TIMEZONE, 15, ta.bin_of(START))
        window.advance(Store(rows), ta.bin_of(start))
        item = window.bin((SOURCE, *key), ta.bin_of(start))
        self.assertEqual((item.arrivals, item.completions, list(item.elapsed)), (1, 1, [7000.0]))
        self.assertTrue(same_bin(item, batch(rows, ta.bin_closes_at(ta.bin_of(start))).bins[(SOURCE, *key)][ta.bin_of(start)]))

    def test_removing_missing_contribution_is_ignored_with_warning(self) -> None:
        window = BinWindow(SOURCE, ta.TIMEZONE, 15, ta.bin_of(START))
        full = (SOURCE, *KEYS[0])
        index = ta.bin_of(START) + 1
        window._add(full, "completion", index, (False, 1000.0), 1)
        with self.assertLogs("detector.trend_bins", level="WARNING"):
            window._add(full, "completion", index, (False, 2500.0), -1)  # 더하지 않은 값
        with self.assertLogs("detector.trend_bins", level="WARNING"):
            window._add(full, "arrival", index, None, -1)
        item = window.open[index][full]
        self.assertEqual((item.arrivals, item.completions, item.elapsed, window.open_values), (0, 1, [1000.0], 1))

    def test_removing_from_missing_bin_or_key_warns_without_creating_entries(self) -> None:
        window = BinWindow(SOURCE, ta.TIMEZONE, 15, ta.bin_of(START))
        full, other = (SOURCE, *KEYS[0]), (SOURCE, *KEYS[1])
        index = ta.bin_of(START) + 1
        window._add(full, "arrival", index, None, 1)
        for key, target, kind, payload in ((other, index, "arrival", None),            # 칸은 있고 키 항목 없음
                                           (other, index, "completion", (True, 900.0)),
                                           (full, index + 1, "arrival", None),         # 칸 자체가 없음
                                           (full, index + 1, "completion", (False, None))):
            with self.subTest(key=key, bin=target - index, kind=kind):
                with self.assertLogs("detector.trend_bins", level="WARNING") as logs:
                    window._add(key, kind, target, payload, -1)
                self.assertEqual(logs.output, [f"WARNING:detector.trend_bins:trend_bins_missing_contribution kind={kind} bin={target}"])
        self.assertEqual(sorted(window.open), [index])
        self.assertEqual(list(window.open[index]), [full])
        self.assertEqual((window.open[index][full].arrivals, window.open_values), (1, 0))

    def test_late_row_outside_every_future_window_is_dropped(self) -> None:
        key = KEYS[2]
        old = START + timedelta(minutes=1, seconds=5)
        window = BinWindow(SOURCE, ta.TIMEZONE, 5, ta.bin_of(START))
        window.advance(Store([]), ta.bin_of(START) + 20)
        # 21분 전 칸의 행이 지금 저장됨: 다음 tick 창(5칸)보다 앞 → lateRows 기록 없이 버림. 창 안 칸이면 기록
        now = ta.bin_closes_at(ta.bin_of(START) + 21) - timedelta(seconds=1)
        recent = ta.bin_start(ta.bin_of(START) + 18) + timedelta(seconds=3)
        rows = [make_row(key, old, old + timedelta(seconds=1), now),
                make_row(key, recent, recent + timedelta(seconds=1), now)]
        window.advance(Store(rows), ta.bin_of(START) + 21)
        self.assertEqual(window.late[(SOURCE, *key)], [((ta.bin_of(recent),), now.timestamp())])

    def test_window_values_memory_estimate_includes_transient(self) -> None:
        window = BinWindow(SOURCE, ta.TIMEZONE, 15, ta.bin_of(START))
        start = START + timedelta(seconds=5)
        rows = [make_row(KEYS[0], start, start + timedelta(seconds=1 + i), start + timedelta(seconds=30)) for i in range(10)]
        window.advance(Store(rows), ta.bin_of(start))
        self.assertEqual(window.closed_values, 10)
        self.assertEqual(window.memory_estimate(), 10 * 8 + 2 * 10 * 8 + len(window.recent) * 120)

    def test_quantile_matches_shared(self) -> None:
        rng = random.Random(3)
        for size in (1, 2, 3, 10, 101, 1000):
            values = [rng.uniform(0, 1e6) for _ in range(size)]
            for q in (0.5, 0.95):
                self.assertEqual(quantile(np.asarray(values), q), ta.quantile(sorted(values), q))
        self.assertIsNone(quantile(np.empty(0), 0.5))

    def test_future_contribution_is_dropped(self) -> None:
        """원천 시각이 저장 시각보다 5분 넘게 앞서면(시계 차이) 그 칸 기여를 버린다(메모리에 오래 남지 않게)."""
        key = KEYS[2]
        persisted = START + timedelta(minutes=1)
        rows = [make_row(key, persisted + timedelta(minutes=10), persisted + timedelta(minutes=10, seconds=1), persisted)]
        window = BinWindow(SOURCE, ta.TIMEZONE, 15, ta.bin_of(START))
        window.advance(Store(rows), ta.bin_of(START) + 2)
        self.assertEqual(window.open, {})


if __name__ == "__main__":
    unittest.main()
