"""시계열 판정 작업(detector.trend_runner, contracts/trend-decision.md) 단위 시험 — DB 없이 가짜 저장소로 본다.

실제 PostgreSQL(잠금·savepoint·ON CONFLICT·CHECK)은 integration_trend_decision.py가 본다.
"""
from __future__ import annotations

import copy
from dataclasses import replace
from datetime import datetime, timedelta, timezone
import json
import hashlib
import os
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, patch
import uuid

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import trend_aggregation as ta
import trend_model
from detector import service, trend_runner as tr
from detector.operational_state import ActiveModel
from detector.trend_bins import BinWindow, rows_as_tuples
from detector.trend_store import Episode

UTC = timezone.utc
T0 = datetime(2026, 11, 30, 8, 0, tzinfo=UTC)
SOURCE = uuid.UUID("11111111-1111-1111-1111-111111111111")
VERSION = uuid.UUID("22222222-2222-2222-2222-222222222222")
OTHER_VERSION = uuid.UUID("33333333-3333-3333-3333-333333333333")
MODEL = ActiveModel(VERSION, "trend-iforest", "trend")
KEY = (str(SOURCE), "FILE", "P1")
KEY2 = (str(SOURCE), "DB", "P2")


def reference(adapter="FILE", process="P1", median=True, expected=10.0):
    return {"adapterType": adapter, "processId": process, "median": [0.0] * 6 if median else None,
            "mad": [1.0] * 6 if median else None, "expectedCountW": expected, "activeBins": 100, "trainingTicks": 100}


class Scorer:
    """점수 가짜. `value`(숫자·예외) 하나를 모든 벡터에 준다. `by_call`이 있으면 호출마다 차례로 쓴다."""

    def __init__(self, value=0.5):
        self.value = value
        self.calls = []

    def __call__(self, ref, vectors):
        self.calls.append(len(vectors))
        value = self.value(len(self.calls), vectors) if callable(self.value) else self.value
        if isinstance(value, BaseException):
            raise value
        return [value] * len(vectors)


def round_model(**changes) -> tr.RoundModel:
    base = dict(mode=tr.MODE_RUN, model=MODEL, revision=7, source_id=SOURCE, lookback=15,
                history_start=T0 - timedelta(hours=3), timezone_name="Asia/Seoul", timezone_assumed=True,
                key_reference={ta.key_id("FILE", "P1"): reference()}, reference={"modelPath": "m", "fitPath": "f"},
                threshold=0.6, direction="higher_is_anomaly", min_traffic=5, result_code="ML_TREND_IFOREST",
                scorer=Scorer())
    base.update(changes)
    return tr.RoundModel(**base)


def row(key=KEY, start=None, persisted=None, *, end=None, status="S", execution=None, revision=1, ident=None):
    start = start or T0 - timedelta(minutes=1)
    end = end if end is not None else start + timedelta(seconds=1)
    return {"id": ident or uuid.uuid4(), "persisted_at": persisted or end + timedelta(seconds=5),
            "execution_id": execution or uuid.uuid4(), "revision_no": revision, "adapter_type": key[1], "process_id": key[2],
            "start_time_raw": start.isoformat(), "end_time_raw": end.isoformat() if end else None, "status": status}


def steady_rows(key=KEY, minutes=20, per_minute=3, until=T0):
    """until 앞 minutes분 동안 분마다 per_minute건(저장 = END + 5초)."""
    return [row(key, until - timedelta(minutes=m) + timedelta(seconds=10 * i))
            for m in range(1, minutes + 1) for i in range(per_minute)]


def window_for(rows, tick, lookback=15):
    """칸 tick − 1까지 닫은 증분 집계(판정 작업과 같은 읽기 순서)."""
    keep = max(lookback, ta.SHORT_WINDOW_BINS)
    window = BinWindow(SOURCE, "Asia/Seoul", keep, tick - keep)
    window.advance(FakeStore(rows=rows), tick - 1)
    return window


class FakeStore:
    """TrendStore와 같은 메서드. 트랜잭션(commit·rollback)·savepoint·ON CONFLICT를 메모리로 흉내 낸다."""

    WRITES = {"close_open_episodes", "expire_open_episodes", "close_episode", "update_episode", "open_episode",
              "insert_decision"}

    def __init__(self, now=T0 + timedelta(minutes=2, seconds=5), rows=(), lock=True, decisions=None, episodes=()):
        self.clock = now
        self.source_rows = list(rows)
        self.lock = lock
        self.decisions = dict(decisions or {})
        self.rule_decisions: dict = {}
        self.references: dict = {}
        self.saved_at: dict = {}
        self.episodes = {item.id: {"episode": item, "status": "open"} for item in episodes}
        self.next_id = 100 + len(self.episodes)
        self.calls: list[str] = []
        self.reads: list[tuple] = []
        self.writes: list[str] = []
        self.commits = 0
        self._committed = self._snapshot()
        self._savepoints: list = []

    def _snapshot(self):
        return copy.deepcopy((self.decisions, self.episodes, self.next_id, self.rule_decisions))

    def _call(self, name):
        self.calls.append(name)
        if name in self.WRITES:
            self.writes.append(name)

    def commit(self):
        self.commits += 1
        self._committed = self._snapshot()
        self._savepoints = []

    def rollback(self):
        self.decisions, self.episodes, self.next_id, self.rule_decisions = copy.deepcopy(self._committed)
        self._savepoints = []

    def try_lock(self):
        self._call("try_lock")
        return self.lock

    def now(self):
        self._call("now")
        return self.clock

    def has_open_episodes(self):
        self._call("has_open_episodes")
        return any(item["status"] == "open" for item in self.episodes.values())

    def _close(self, predicate):
        count = 0
        for item in self.episodes.values():
            if item["status"] == "open" and predicate(item["episode"]):
                item["status"] = "closed"
                count += 1
        return count

    def has_open_rule_episodes(self):
        self._call("has_open_rule_episodes")
        return any(item["status"] == "open" and item["episode"].method_id for item in self.episodes.values())

    def close_rule_episodes(self, keep=()):
        self._call("close_open_episodes")
        keep = set(keep)
        return self._close(lambda e: e.method_id is not None and (e.method_id, e.reference_id) not in keep)

    def expire_rule_episodes(self, rule_id, through):
        self._call("expire_open_episodes")
        return self._close(lambda e: e.method_id == rule_id and e.last_anomalous_tick_at <= through)

    def open_rule_episodes(self, source, rule_id):
        self._call("open_episodes")
        return {item["episode"].key: item["episode"] for item in self.episodes.values()
                if item["status"] == "open" and item["episode"].method_id == rule_id}

    def open_rule_episode(self, key, rule_id, reference_id, severity, revision, lookback, tick_at, score):
        self._call("open_episode")
        if any(item["status"] == "open" and item["episode"].key == key and item["episode"].method_id == rule_id
               for item in self.episodes.values()):
            raise AssertionError("open episode unique violation")
        self.next_id += 1
        self.episodes[self.next_id] = {"episode": Episode(self.next_id, key, None, lookback, tick_at, tick_at, 1, 0, score,
                                                          rule_id, reference_id), "status": "open", "severity": severity}
        return self.next_id

    def last_rule_tick(self, source, rule_id, keys, lower, upper):
        self._call("last_tick")
        keys = set(keys)
        found = [tick for (key, tick, family), value in self.rule_decisions.items()
                 if family == rule_id and key in keys and lower <= tick <= upper]
        return max(found, default=None)

    def revision_saved_at(self, revision):
        self._call("revision_saved_at")
        return self.saved_at.get(revision)

    def rule_reference(self, reference_id):
        self._call("rule_reference")
        return self.references.get(reference_id)

    def close_open_episodes(self, keep=None):
        self._call("close_open_episodes")
        return self._close(lambda e: e.method_id is None and (keep is None or (e.model_version_id, e.lookback_minutes) != keep))

    def expire_open_episodes(self, version, lookback, through):
        self._call("expire_open_episodes")
        return self._close(lambda e: (e.model_version_id, e.lookback_minutes) == (version, lookback)
                           and e.last_anomalous_tick_at <= through)

    def open_episodes(self, source):
        self._call("open_episodes")
        return {item["episode"].key: item["episode"] for item in self.episodes.values()
                if item["status"] == "open" and item["episode"].method_id is None}

    def count_not_ready(self, key, after, before, method_id=None):
        self._call("count_not_ready")
        table = self.decisions if method_id is None else {(k, t): v for (k, t, f), v in self.rule_decisions.items() if f == method_id}
        return sum(1 for (k, tick), value in table.items()
                   if k == key and after < tick < before and value["status"] == "not_ready")

    def close_episode(self, episode_id):
        self._call("close_episode")
        self.episodes[episode_id]["status"] = "closed"

    def update_episode(self, episode):
        self._call("update_episode")
        self.episodes[episode.id]["episode"] = episode

    def open_episode(self, key, method_id, version, lookback, tick_at, score):
        self._call("open_episode")
        if any(item["status"] == "open" and item["episode"].key == key for item in self.episodes.values()):
            raise AssertionError("open episode unique violation")
        self.next_id += 1
        self.episodes[self.next_id] = {"episode": Episode(self.next_id, key, version, lookback, tick_at, tick_at, 1, 0, score),
                                       "status": "open"}
        return self.next_id

    def savepoint(self):
        self._savepoints.append(self._snapshot())

    def rollback_to_savepoint(self):
        self.decisions, self.episodes, self.next_id, self.rule_decisions = copy.deepcopy(self._savepoints.pop())

    def release_savepoint(self):
        self._savepoints.pop()

    def insert_decision(self, value):
        self._call("insert_decision")
        key = ((str(value["source_id"]), value["adapter_type"], value["process_id"]), value["tick_at"])
        if value["method_id"].startswith("soft:"):
            rule_key = (*key, value["method_id"])
            if rule_key in self.rule_decisions:
                return None
            json.dumps(value["evidence"], allow_nan=False)
            self.rule_decisions[rule_key] = dict(value)
            return len(self.rule_decisions) + 10000
        if key in self.decisions:
            return None
        if value["status"] == "succeeded" and value["anomalous"]:
            assert value["episode_id"] is not None and value["code"]
        json.dumps(value["evidence"], allow_nan=False)
        self.decisions[key] = dict(value)
        return len(self.decisions)

    def process_rows(self, source, after, until):
        self._call("process_rows")
        self.reads.append((after, until))
        return iter(rows_as_tuples(sorted((r for r in self.source_rows if after < r["persisted_at"] <= until),
                                          key=lambda r: (r["persisted_at"], r["revision_no"] or 0, str(r["id"])))))

    def earlier_revisions(self, execution, revision, after, until):
        self._call("earlier_revisions")
        return rows_as_tuples(sorted((r for r in self.source_rows if r["execution_id"] == execution
                                      and r["revision_no"] < revision and after < r["persisted_at"] <= until),
                                     key=lambda r: r["revision_no"]))

    def last_tick(self, source, version, lookback, keys, lower, upper):
        self._call("last_tick")
        keys = set(keys)
        found = [tick for (key, tick), value in self.decisions.items()
                 if key in keys and lower <= tick <= upper and value["model_version_id"] == version
                 and value["lookback_minutes"] == lookback]
        return max(found, default=None)

    def open_rows(self):
        return [item["episode"] for item in self.episodes.values() if item["status"] == "open"]


def pinned(trend=(MODEL,), mismatch=(), revision=7):
    return SimpleNamespace(trend_models=tuple(trend), trend_frame_mismatch=tuple(mismatch),
                           revisions=SimpleNamespace(active_model_set_revision=revision))


def runner_for(store, state, model=None):
    runner = tr.TrendRunner(MagicMock(), None, store=store)
    patches = [patch.object(tr, "pin_operational_state", MagicMock(return_value=state))]
    if model is not None:
        patches.append(patch.object(tr, "resolve_model", MagicMock(return_value=model)))
    return runner, patches


def run(store, state, model=None):
    runner, patches = runner_for(store, state, model)
    for item in patches:
        item.start()
    try:
        return runner.run_round()
    finally:
        for item in patches:
            item.stop()


def outcome(key=KEY, *, anomalous=None, status="succeeded", score=0.7, cause=None):
    window = tr.window_evidence(round_model(), ta.bin_of(T0))
    if status != "succeeded":
        return tr.Outcome(key, status, tr.evidence(window), cause=cause or "insufficient_traffic")
    return tr.Outcome(key, status, tr.evidence(window), anomalous=anomalous, score=score, threshold=0.6,
                      direction="higher_is_anomaly", code="ML_TREND_IFOREST" if anomalous else None)


def tick_of(moment):
    return ta.bin_of(moment)


# ---------------------------------------------------------------- 활성 모델 없음·실행 불가(4절)

class NoTrendModelTest(unittest.TestCase):
    def test_empty_set_or_row_only_writes_nothing(self) -> None:
        for trend in ((), ):
            store = FakeStore()
            report = run(store, pinned(trend=trend))
            self.assertEqual(store.writes, [])
            # 활성 상태 고정 1번(패치) + 열린 구간 존재 조회(ML·창 규칙 가족 각 1번)만, 잠금도 잡지 않는다
            self.assertEqual(store.calls, ["has_open_episodes", "has_open_rule_episodes"])
            self.assertEqual((report.status, report.reason, report.ticks), ("idle", "no_trend_model", 0))

    def test_row_only_state_writes_nothing(self) -> None:
        # 행 틀 모델만 있는 활성 집합: 고정 결과의 trend_models가 비어 있다(행 모델은 active_models 쪽)
        store = FakeStore()
        state = pinned(trend=())
        state.active_models = (ActiveModel(OTHER_VERSION, "iforest", "row"),)
        run(store, state)
        self.assertEqual(store.writes, [])
        self.assertEqual(store.calls, ["has_open_episodes", "has_open_rule_episodes"])

    def test_no_model_closes_open_episodes_only(self) -> None:
        episode = Episode(1, KEY, VERSION, 15, T0 - timedelta(minutes=3), T0 - timedelta(minutes=3), 1, 0, 0.9)
        store = FakeStore(episodes=[episode])
        report = run(store, pinned(trend=()))
        self.assertEqual(store.writes, ["close_open_episodes"])
        self.assertEqual(store.open_rows(), [])
        self.assertEqual(store.decisions, {})
        self.assertEqual((report.status, report.closed_episodes), ("closed", 1))

    def test_not_executable_method_closes_only(self) -> None:
        episode = Episode(1, KEY, VERSION, 15, T0, T0, 1, 0, 0.9)
        for model in (ActiveModel(VERSION, "eif", "trend"), ActiveModel(VERSION, "trend-unknown", "trend")):
            store = FakeStore(episodes=[episode])
            report = run(store, pinned(trend=(model,)))
            self.assertEqual((report.reason, store.decisions, store.open_rows()), ("not_executable", {}, []))

    def test_pin_failure_writes_nothing(self) -> None:
        store = FakeStore()
        runner = tr.TrendRunner(MagicMock(), None, store=store)
        with patch.object(tr, "pin_operational_state", MagicMock(side_effect=ValueError("operational_state_unavailable"))):
            report = runner.run_round()
        self.assertEqual((report.status, report.reason, store.calls), ("failed", "pin:operational_state_unavailable", []))


# ---------------------------------------------------------------- tick 범위·따라잡기

class TickRangeTest(unittest.TestCase):
    def test_first_round_starts_at_history_start_minute(self) -> None:
        # 활성화 07:55:30 → 첫 tick 07:56. 지금 08:02:05 → 닫힌 마지막 tick 08:00. 5개.
        store = FakeStore(rows=steady_rows())
        model = round_model(history_start=T0 - timedelta(minutes=4, seconds=30))
        report = run(store, pinned(), model)
        ticks = sorted({tick for (_, tick) in store.decisions})
        self.assertEqual(ticks, [T0 - timedelta(minutes=m) for m in (4, 3, 2, 1, 0)])
        self.assertEqual(report.ticks, 5)
        # 창이 이력 시작보다 앞서므로 모두 insufficient_history/window
        details = {value["evidence"]["notReady"]["detail"] for value in store.decisions.values()}
        self.assertEqual(details, {"window"})

    def test_tick_not_closed_is_not_made(self) -> None:
        store = FakeStore(now=T0 + timedelta(minutes=1, seconds=59), rows=steady_rows())
        run(store, pinned(), round_model(history_start=T0 - timedelta(minutes=2)))
        self.assertEqual(sorted({tick for (_, tick) in store.decisions}), [T0 - timedelta(minutes=2), T0 - timedelta(minutes=1)])

    def test_catch_up_cap_and_per_round_limit(self) -> None:
        # 이력 3시간 전, 판정 없음 → 지금 기준 60 tick 앞(07:01)부터. 회차당 15 tick, 남으면 대기 0.
        store = FakeStore(rows=steady_rows(minutes=90))
        report = run(store, pinned(), round_model())
        ticks = sorted({tick for (_, tick) in store.decisions})
        self.assertEqual(ticks[0], T0 - timedelta(minutes=tr.CATCHUP_TICKS_MAX - 1))
        self.assertEqual(len(ticks), tr.TICKS_PER_ROUND_MAX)
        self.assertEqual(report.wait_seconds, 0.0)
        for _ in range(4):
            report = run(store, pinned(), round_model())
        ticks = sorted({tick for (_, tick) in store.decisions})
        self.assertEqual((len(ticks), ticks[-1]), (tr.CATCHUP_TICKS_MAX, T0))
        self.assertEqual((report.ticks, report.status), (0, "idle"))
        self.assertGreater(report.wait_seconds, 0)

    def test_continues_after_last_made_tick(self) -> None:
        store = FakeStore(rows=steady_rows())
        model = round_model()
        decision = {"status": "succeeded", "model_version_id": VERSION, "lookback_minutes": 15}
        store.decisions = {(KEY, T0 - timedelta(minutes=2)): decision}
        store.commit()
        run(store, pinned(), model)
        self.assertEqual(sorted({tick for (_, tick) in store.decisions}),
                         [T0 - timedelta(minutes=2), T0 - timedelta(minutes=1), T0])

    def test_other_runner_holds_lock(self) -> None:
        # 다른 프로세스가 회차를 쓰는 중(81744 잠금) → 건너뜀, 쓰기 없음
        store = FakeStore(rows=steady_rows(), lock=False)
        report = run(store, pinned(), round_model())
        self.assertEqual((report.status, store.writes, store.decisions), ("skipped", [], {}))


class ProgressTest(unittest.TestCase):
    """판정 행이 0건인 tick도 진행으로 친다(같은 runner = 서비스 스레드). 남은 tick이 없으면 대기 > 0."""

    def rounds(self, store, model, state=None, limit=8):
        runner = tr.TrendRunner(MagicMock(), None, store=store)
        reports = []
        with patch.object(tr, "pin_operational_state", MagicMock(return_value=state or pinned())), \
                patch.object(tr, "resolve_model", MagicMock(return_value=model)):
            for _ in range(limit):
                reports.append(runner.run_round())
                if reports[-1].wait_seconds > 0:
                    break
        return runner, reports

    def test_zero_output_ticks_advance(self) -> None:
        mismatched = ActiveModel(VERSION, "iforest", "trend")
        cases = {
            "failed, empty key table, quiet": (FakeStore(), round_model(mode=tr.MODE_FAILED, failure_code="artifact_invalid",
                                                                       scorer=None, key_reference={})),
            "run, empty key table, sparse": (FakeStore(rows=steady_rows(minutes=3)), round_model(key_reference={})),
            "failed, sparse": (FakeStore(rows=steady_rows(minutes=3)),
                               round_model(mode=tr.MODE_FAILED, failure_code="artifact_invalid", scorer=None, key_reference={})),
            "mismatch, no fit, quiet": (FakeStore(), round_model(mode=tr.MODE_MISMATCH, model=mismatched, scorer=None,
                                                                 key_reference={})),
            "run, quiet source": (FakeStore(), round_model(key_reference={})),
        }
        for name, (store, model) in cases.items():
            with self.subTest(name):
                runner, reports = self.rounds(store, model)
                # 60 tick 따라잡기 = 15 × 4회차, 그 뒤 대기
                self.assertEqual([r.ticks for r in reports], [15, 15, 15, 15], name)
                self.assertEqual([r.wait_seconds for r in reports[:3]], [0.0, 0.0, 0.0])
                self.assertGreater(reports[-1].wait_seconds, 0)
                self.assertEqual(runner.state.next_tick, ta.bin_of(T0) + 1)
                # 서버 시각으로 닫힌 칸(08:00 tick의 마지막 칸 07:59)까지만 닫는다 — 대기 회차도 앞 칸을 미리 닫지 않는다
                self.assertEqual(runner.state.window.finalized_through, ta.bin_of(T0) - 1)
                with patch.object(tr, "pin_operational_state", MagicMock(return_value=pinned())), \
                        patch.object(tr, "resolve_model", MagicMock(return_value=model)):
                    again = runner.run_round()
                self.assertEqual((again.ticks, again.status), (0, "idle"))
                self.assertEqual(runner.state.window.finalized_through, ta.bin_of(T0) - 1)
                self.assertGreater(again.wait_seconds, 0)
        # 관측이 있던 경우는 마지막 tick들에 그 키 행이 남는다(실패 모델도 관측 키에 failed 행)
        store, model = cases["failed, sparse"]
        ticks = sorted({tick for (_, tick) in store.decisions})
        self.assertEqual(ticks[-1], T0)
        self.assertTrue(all(value["status"] == "failed" and value["evidence"]["lastBin"] is not None
                            for value in store.decisions.values()))

    def test_same_runner_reads_incrementally(self) -> None:
        store = FakeStore(rows=steady_rows(minutes=80))
        runner, reports = self.rounds(store, round_model())
        reads = store.reads
        # 첫 읽기 하한 = 첫 칸 시작 − 5분, 이후는 앞 읽기 끝 − 10초부터 칸 닫힘까지
        self.assertEqual(reads[0][0], ta.bin_start(ta.bin_of(T0) - (tr.CATCHUP_TICKS_MAX - 1) - 15) - timedelta(minutes=5))
        for (after, until), (_, previous) in zip(reads[1:], reads):
            self.assertEqual((after, until - previous), (previous - timedelta(seconds=10), timedelta(minutes=1)))
        total = sum(r.rows_read for r in reports)
        self.assertEqual(total, sum(1 for r in store.source_rows if reads[0][0] < r["persisted_at"] <= reads[-1][1]))
        # 닫힌 칸은 keep(=W) 만큼만 남는다
        bins = {index for item in runner.state.window.closed.values() for index in item}
        self.assertEqual(min(bins), ta.bin_of(T0) - 15)

    def test_overlap_catches_late_commit_once(self) -> None:
        store = FakeStore(rows=steady_rows(minutes=80))
        runner, _ = self.rounds(store, round_model())
        window = runner.state.window
        cursor = window.cursor
        # 앞 읽기 끝 5초 전에 저장 시각을 받았지만 읽은 뒤 커밋된 행(겹침 10초 안) + 이미 읽은 행의 재읽기
        store.source_rows.append(row(start=cursor - timedelta(seconds=40), persisted=cursor - timedelta(seconds=5)))
        before = window.rows_read
        window.advance(store, window.finalized_through + 1)
        self.assertEqual(window.rows_read - before, 1 + sum(1 for r in store.source_rows if cursor < r["persisted_at"] <= window.cursor))

    def test_restart_probes_db(self) -> None:
        store = FakeStore(rows=steady_rows(minutes=80))
        _, first = self.rounds(store, round_model())
        made = len(store.decisions)
        _, second = self.rounds(store, round_model())  # 새 runner = 프로세스 재시작
        self.assertEqual([r.ticks for r in second], [0])
        self.assertEqual(len(store.decisions), made)

    def test_capacity_limit_fails_round(self) -> None:
        store = FakeStore(rows=steady_rows(minutes=80))
        runner = tr.TrendRunner(MagicMock(), None, store=store)
        with patch.object(tr, "pin_operational_state", MagicMock(return_value=pinned())), \
                patch.object(tr, "resolve_model", MagicMock(return_value=round_model())), \
                patch("detector.trend_bins.MEMORY_BUDGET_BYTES", 100), \
                patch.object(tr, "BinWindow", lambda *a, **k: BinWindow(*a, memory_budget=100, **k)):
            report = runner.run_round()
        self.assertEqual(report.status, "failed")
        self.assertTrue(report.reason.startswith("trend_capacity_exceeded:"))
        self.assertIsNone(runner.state)
        self.assertEqual(store.decisions, {})


# ---------------------------------------------------------------- 사유·판정선·evidence

class JudgeTickTest(unittest.TestCase):
    def judge(self, model, rows=None, tick=None):
        rows = steady_rows() if rows is None else rows
        tick = tick or ta.bin_of(T0)
        return {item.key: item for item in tr.judge_tick(model, window_for(rows, tick, model.lookback), tick)}

    def test_reason_priority_and_detail(self) -> None:
        table = {ta.key_id("FILE", "P1"): reference(median=False), ta.key_id("DB", "P2"): reference("DB", "P2", expected=1.0)}
        rows = steady_rows() + steady_rows(KEY2, per_minute=0) + steady_rows((str(SOURCE), "NEW", "P9"), per_minute=1)
        # 창이 이력 시작보다 앞서고(window) 기준값도 없으면(reference) → reference가 먼저
        model = round_model(key_reference=table, history_start=T0 - timedelta(minutes=5))
        found = self.judge(model, rows)
        self.assertEqual((found[KEY].cause, found[KEY].evidence["notReady"]), ("insufficient_history", {"detail": "reference"}))
        self.assertEqual((found[KEY2].cause, found[KEY2].evidence["notReady"]), ("insufficient_history", {"detail": "window"}))
        new = found[(str(SOURCE), "NEW", "P9")]
        self.assertEqual((new.status, new.cause, new.evidence["notReady"]), ("not_ready", "new_key", None))
        # 이력 충분: 표 키 0건 + 기대 1 < 5 → insufficient_traffic(키 표에 있고 창 안 행 0건인 키도 판정)
        found = self.judge(round_model(key_reference=table), rows)
        self.assertEqual(found[KEY2].cause, "insufficient_traffic")
        self.assertIsNone(found[KEY2].evidence["bins"])
        self.assertEqual(found[KEY2].evidence["lastBin"]["arrivals"], 0)

    def test_expected_count_keeps_low_traffic_scored(self) -> None:
        table = {ta.key_id("FILE", "P1"): reference(expected=10.0)}
        found = self.judge(round_model(key_reference=table), steady_rows(per_minute=0))
        self.assertEqual(found[KEY].status, "succeeded")  # 창 0건이어도 기대 건수 ≥ 5면 점수(0건 = 확인된 0)

    def test_threshold_boundary_is_inclusive(self) -> None:
        for direction, score, expected in (("higher_is_anomaly", 0.6, True), ("higher_is_anomaly", 0.5999, False),
                                           ("lower_is_anomaly", 0.6, True), ("lower_is_anomaly", 0.6001, False)):
            found = self.judge(round_model(direction=direction, scorer=Scorer(score)))
            item = found[KEY]
            self.assertEqual((item.status, item.anomalous), ("succeeded", expected), (direction, score))
            self.assertEqual(item.code, "ML_TREND_IFOREST" if expected else None)
            self.assertEqual((item.score, item.threshold, item.direction), (score, 0.6, direction))

    def test_evidence_shape(self) -> None:
        late = row(start=T0 - timedelta(minutes=3), persisted=T0 + timedelta(minutes=1))  # 칸 닫힘(07:59) 뒤, watermark 앞
        item = self.judge(round_model(), steady_rows() + [late])[KEY]
        value = item.evidence
        self.assertEqual(list(value), ["schemaVersion", "window", "summary", "bins", "lastBin", "notReady", "features"])
        self.assertEqual(value["window"], {"start": "2026-11-30T07:45:00Z", "end": "2026-11-30T08:00:00Z", "lookbackMinutes": 15,
                                           "binMinutes": 1, "allowedLatenessSec": 120, "watermarkAt": "2026-11-30T08:02:00Z",
                                           "timezone": "Asia/Seoul", "timezoneAssumed": True})
        self.assertEqual(value["summary"], {"binCount": 15, "arrivals": 45, "completions": 45, "lateRows": 1,
                                            "coverageUnknownBins": 0})
        self.assertEqual(item.late_rows, 1)
        self.assertEqual({len(series) for series in value["bins"].values()}, {15})
        self.assertEqual(value["lastBin"]["binStart"], "2026-11-30T07:59:00Z")
        self.assertIs(value["lastBin"]["coverageUnknown"], False)
        self.assertEqual(value["features"]["recipe"], "trend-features-v1")
        self.assertEqual(len(value["features"]["values"]), 12)
        self.assertIsNone(value["notReady"])

    def test_inclusion_uses_each_bin_close(self) -> None:
        # 07:50 칸 행이 07:53:30에 저장 = 그 칸 닫힘(07:53) 뒤 → 칸에 넣지 않고 lateRows 1(watermark 08:02 이하)
        late = row(start=T0 - timedelta(minutes=10), persisted=T0 - timedelta(minutes=6, seconds=30))
        item = self.judge(round_model(), [late] + steady_rows())[KEY]
        self.assertEqual((item.evidence["summary"]["arrivals"], item.late_rows), (45, 1))
        # watermark 뒤 저장 행은 lateRows에도 없다
        after = row(start=T0 - timedelta(minutes=10), persisted=T0 + timedelta(minutes=2, seconds=1))
        self.assertEqual(self.judge(round_model(), [after] + steady_rows())[KEY].late_rows, 0)

    def test_evidence_size_cap(self) -> None:
        with patch.object(tr, "EVIDENCE_SAFE_BYTES", 500):
            item = self.judge(round_model())[KEY]
        self.assertEqual((item.status, item.cause, item.failure_code), ("failed", "failure", "exception"))
        self.assertIsNotNone(item.evidence["summary"])
        self.assertEqual([item.evidence[k] for k in ("bins", "lastBin", "features")], [None, None, None])

    def test_frame_mismatch_rows(self) -> None:
        model = round_model(mode=tr.MODE_MISMATCH, model=ActiveModel(VERSION, "iforest", "trend"), scorer=None)
        found = self.judge(model)
        item = found[KEY]
        self.assertEqual((item.status, item.cause, item.failure_code, item.anomalous), ("failed", "frame_mismatch", None, None))
        self.assertEqual([item.evidence[k] for k in ("summary", "bins", "lastBin", "notReady", "features")], [None] * 5)
        self.assertEqual(item.evidence["window"]["lookbackMinutes"], 15)

    def test_failures(self) -> None:
        found = self.judge(round_model(mode=tr.MODE_FAILED, failure_code="artifact_invalid", scorer=None))
        self.assertEqual((found[KEY].cause, found[KEY].failure_code), ("failure", "artifact_invalid"))
        # 집계 뒤 실패: summary·bins·lastBin 있음, features 없음(7절)
        self.assertEqual(found[KEY].evidence["summary"]["arrivals"], 45)
        self.assertEqual(len(found[KEY].evidence["bins"]["arrivals"]), 15)
        self.assertEqual(found[KEY].evidence["lastBin"]["binStart"], "2026-11-30T07:59:00Z")
        self.assertIsNone(found[KEY].evidence["features"])
        # 실패한 모델도 키 표의 키(창 0건 포함)와 관측 키에 행을 남긴다
        table = {ta.key_id("FILE", "P1"): reference(), ta.key_id("DB", "P2"): reference("DB", "P2")}
        found = self.judge(round_model(mode=tr.MODE_FAILED, failure_code="artifact_invalid", scorer=None, key_reference=table))
        self.assertEqual(set(found), {KEY, KEY2})
        self.assertIsNone(found[KEY2].evidence["bins"])
        # 점수 비유한: 묶음 실패 뒤 하나씩 → 그 키만 invalid_score(features 있음)
        rows = steady_rows() + steady_rows(KEY2)
        table = {ta.key_id("FILE", "P1"): reference(), ta.key_id("DB", "P2"): reference("DB", "P2")}

        def value(call, vectors):
            if len(vectors) > 1 or call == 2:
                return trend_model.TrendScoreInvalid("invalid_model_score")
            return 0.1
        found = self.judge(round_model(key_reference=table, scorer=Scorer(value)), rows)
        self.assertEqual((found[KEY2].status, found[KEY2].failure_code), ("failed", "invalid_score"))
        self.assertIsNotNone(found[KEY2].evidence["features"])
        self.assertEqual(found[KEY].status, "succeeded")
        found = self.judge(round_model(scorer=Scorer(trend_model.TrendArtifactInvalid("invalid_model_artifact"))))
        self.assertEqual((found[KEY].failure_code, found[KEY].evidence["features"]), ("artifact_invalid", None))
        self.assertIsNotNone(found[KEY].evidence["summary"])
        self.assertIsNotNone(found[KEY].evidence["bins"])
        self.assertIsNotNone(found[KEY].evidence["lastBin"])
        found = self.judge(round_model(scorer=Scorer(RuntimeError("boom"))))
        self.assertEqual(found[KEY].failure_code, "exception")
        self.assertIsNotNone(found[KEY].evidence["lastBin"])
        found = self.judge(round_model(scorer=Scorer(float("nan"))))
        self.assertEqual(found[KEY].failure_code, "invalid_score")


# ---------------------------------------------------------------- 구간(8절)·재처리(6절)

class EpisodeTest(unittest.TestCase):
    def write(self, store, tick_at, *outcomes, model=None):
        inserted = tr.write_tick(store, model or round_model(), tick_of(tick_at), outcomes)
        store.commit()
        return inserted

    def decision(self, store, tick_at, key=KEY):
        return store.decisions[(key, tick_at)]

    def test_open_continue_with_gap_ten_and_close_at_eleven(self) -> None:
        store = FakeStore()
        self.write(store, T0, outcome(anomalous=True, score=0.7))
        first = self.decision(store, T0)["episode_id"]
        self.assertIsNotNone(first)
        # 08:01 not_ready(구간 안 미판정), 08:11 T: 틈 10 → 이어짐, not_ready_minutes 1
        self.write(store, T0 + timedelta(minutes=1), outcome(status="not_ready"))
        self.write(store, T0 + timedelta(minutes=11), outcome(anomalous=True, score=0.9))
        self.assertEqual(self.decision(store, T0 + timedelta(minutes=11))["episode_id"], first)
        [episode] = store.open_rows()
        self.assertEqual((episode.anomalous_ticks, episode.not_ready_minutes, episode.max_score,
                          episode.last_anomalous_tick_at), (2, 1, 0.9, T0 + timedelta(minutes=11)))
        # 08:21 정상: 08:21 − 08:11 = 10 → 아직 열림, 08:22 정상: 11 → 닫힘
        self.write(store, T0 + timedelta(minutes=21), outcome(anomalous=False, score=0.1))
        self.assertEqual(len(store.open_rows()), 1)
        self.write(store, T0 + timedelta(minutes=22), outcome(anomalous=False, score=0.1))
        self.assertEqual(store.open_rows(), [])
        self.assertIsNone(self.decision(store, T0 + timedelta(minutes=22))["episode_id"])

    def test_gap_over_ten_closes_and_opens_in_same_tick(self) -> None:
        store = FakeStore()
        self.write(store, T0, outcome(anomalous=True))
        first = self.decision(store, T0)["episode_id"]
        # 따라잡기로 08:01~08:11 tick이 없었음 → 08:12 T: 틈 11 → 앞 구간 닫고 새 구간
        self.write(store, T0 + timedelta(minutes=12), outcome(anomalous=True))
        second = self.decision(store, T0 + timedelta(minutes=12))["episode_id"]
        self.assertNotEqual(first, second)
        self.assertEqual(store.episodes[first]["status"], "closed")
        self.assertEqual([item.id for item in store.open_rows()], [second])

    def test_replay_conflict_leaves_episode_unchanged(self) -> None:
        store = FakeStore()
        self.write(store, T0, outcome(anomalous=True, score=0.7))
        before = copy.deepcopy(store.episodes)
        # 같은 tick을 다시 처리(다른 결과여도): 판정 0행 → 구간 갱신 없음
        self.assertEqual(self.write(store, T0, outcome(anomalous=True, score=0.95)), 0)
        self.assertEqual(store.episodes, before)
        # 열린 구간을 닫았을 tick의 재처리도 되돌린다
        later = T0 + timedelta(minutes=11)
        store.decisions[(KEY, later)] = {"status": "succeeded", "model_version_id": VERSION, "lookback_minutes": 15}
        store.commit()
        self.assertEqual(self.write(store, later, outcome(anomalous=False)), 0)
        self.assertEqual(len(store.open_rows()), 1)

    def test_version_or_window_change_closes_at_round_start(self) -> None:
        old = Episode(1, KEY, OTHER_VERSION, 15, T0 - timedelta(minutes=1), T0 - timedelta(minutes=1), 1, 0, 0.9)
        window = Episode(2, KEY2, VERSION, 30, T0 - timedelta(minutes=1), T0 - timedelta(minutes=1), 1, 0, 0.9)
        store = FakeStore(rows=steady_rows(), episodes=[old, window])
        report = run(store, pinned(), round_model(history_start=T0 - timedelta(minutes=1)))
        self.assertEqual([store.episodes[i]["status"] for i in (1, 2)], ["closed", "closed"])
        self.assertGreaterEqual(report.closed_episodes, 2)

    def test_round_expires_episode_without_tick(self) -> None:
        # 키 표에도 없고 창에도 행이 없는 키의 열린 구간: 끝 정리(마지막 T + 11분 이하)로 닫힌다
        quiet = (str(SOURCE), "GONE", "P0")
        stale = Episode(1, quiet, VERSION, 15, T0 - timedelta(minutes=11), T0 - timedelta(minutes=11), 1, 0, 0.9)
        fresh = Episode(2, KEY2, VERSION, 15, T0 - timedelta(minutes=10), T0 - timedelta(minutes=10), 1, 0, 0.9)
        store = FakeStore(rows=steady_rows(), episodes=[stale, fresh])
        run(store, pinned(), round_model(history_start=T0 - timedelta(minutes=1)))
        self.assertEqual([store.episodes[i]["status"] for i in (1, 2)], ["closed", "open"])

    def test_frame_mismatch_round_writes_failed_rows_and_closes(self) -> None:
        episode = Episode(1, KEY, VERSION, 15, T0 - timedelta(minutes=2), T0 - timedelta(minutes=2), 1, 0, 0.9)
        store = FakeStore(rows=steady_rows(), episodes=[episode])
        mismatched = ActiveModel(VERSION, "iforest", "trend")
        model = round_model(mode=tr.MODE_MISMATCH, model=mismatched, scorer=None, history_start=T0 - timedelta(minutes=1))
        report = run(store, pinned(trend=(mismatched,), mismatch=("ml:iforest",)), model)
        rows = list(store.decisions.values())
        self.assertEqual({(r["status"], r["cause"], r["method_id"], r["frame"]) for r in rows},
                         {("failed", "frame_mismatch", "ml:iforest", "trend")})
        self.assertEqual(store.open_rows(), [])
        self.assertEqual(report.reason, "frame_mismatch")


# ---------------------------------------------------------------- 산출물 해석(resolve_model)

class ResolveModelTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.fit = {"formatVersion": "trend-iforest-v1", "frame": "trend", "methodId": "ml:trend-iforest",
                    "sourceId": str(SOURCE), "binMinutes": 1, "allowedLatenessSec": 120, "lookbackMinutes": 15,
                    "aggregationRuleVersion": ta.AGGREGATION_RULE_VERSION, "featureRecipe": ta.FEATURE_RECIPE,
                    "threshold": {"direction": "higher_is_anomaly", "value": "0.61"}, "minTraffic": 5,
                    "keyReference": {ta.key_id("FILE", "P1"): reference()}}
        self.settings = {"frame": "trend", "windowSpec": {"aggregationKey": "source_adapter_process", "binMinutes": 1,
                                                          "allowedLatenessSec": 120, "featureRecipe": "trend-features-v1",
                                                          "lookbackMinutes": 15}}

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def files(self, fit_hash=None):
        (self.root / "m.joblib").write_bytes(b"model")
        (self.root / "f.json").write_text("{}", encoding="utf-8")
        digest = lambda name: hashlib.sha256((self.root / name).read_bytes()).hexdigest()
        return tr.ModelRow(SOURCE, {}, "trend-iforest", self.settings, "m.joblib", digest("m.joblib"), "f.json",
                           fit_hash or digest("f.json"))

    def resolve(self, row, fit=None, prepare_error=None):
        store = MagicMock()
        store.model_row.return_value = row
        store.history_start.return_value = T0 - timedelta(hours=1)
        method = MagicMock(result_code="ML_TREND_IFOREST")
        method.adapter.prepare.side_effect = prepare_error or (lambda ref: fit if fit is not None else self.fit)
        return tr.resolve_model(store, self.root, MODEL, 7, method, False)

    def test_valid(self) -> None:
        resolved = self.resolve(self.files())
        self.assertEqual((resolved.mode, resolved.lookback, resolved.threshold, resolved.min_traffic),
                         (tr.MODE_RUN, 15, 0.61, 5))
        self.assertTrue(resolved.reference["fitPath"].endswith("f.json"))

    def test_artifact_errors(self) -> None:
        self.assertEqual(self.resolve(self.files(fit_hash="0" * 64)).failure_code, "artifact_invalid")
        prepare = trend_model.TrendArtifactInvalid("model_feature_schema_mismatch")
        self.assertEqual(self.resolve(self.files(), prepare_error=prepare).failure_code, "artifact_invalid")
        self.assertEqual(self.resolve(self.files(), prepare_error=RuntimeError("x")).failure_code, "exception")
        for change in ({"binMinutes": 2}, {"allowedLatenessSec": 60}, {"lookbackMinutes": 120}, {"lookbackMinutes": 30},
                       {"sourceId": str(OTHER_VERSION)}, {"threshold": {"direction": "x", "value": "1"}},
                       {"threshold": {"direction": "higher_is_anomaly", "value": "nan"}}, {"minTraffic": True}):
            resolved = self.resolve(self.files(), fit={**self.fit, **change})
            self.assertEqual((resolved.mode, resolved.failure_code, resolved.lookback),
                             (tr.MODE_FAILED, "artifact_invalid", 15), change)
        self.settings["windowSpec"]["allowedLatenessSec"] = 90
        self.assertEqual(self.resolve(self.files()).failure_code, "artifact_invalid")

    def test_unreadable_lookback_fails_round(self) -> None:
        self.settings = {"frame": "trend"}
        self.assertEqual(self.resolve(self.files(fit_hash="0" * 64)), "trend_lookback_unavailable")

    def test_verified_artifact_path_accepts_json_only_when_asked(self) -> None:
        from detector.artifacts import verified_artifact_path
        row = self.files()
        self.assertIsNone(verified_artifact_path(self.root, "f.json", row.fit_hash))
        self.assertIsNotNone(verified_artifact_path(self.root, "f.json", row.fit_hash, suffixes=(".json",)))
        self.assertIsNotNone(verified_artifact_path(self.root, "m.joblib", row.model_hash))
        self.assertIsNone(verified_artifact_path(self.root, "f.json", "0" * 64, suffixes=(".json",)))


# ---------------------------------------------------------------- 서비스 스위치·루프

class SwitchTest(unittest.TestCase):
    def test_trend_enabled_values(self) -> None:
        self.assertEqual([tr.trend_enabled(v) for v in (None, "true", "1", "false", "0")], [True, True, True, False, False])
        for value in ("", "yes", "TRUE", " 1"):
            with self.assertRaisesRegex(ValueError, "invalid_detector_trend_enabled"):
                tr.trend_enabled(value)

    def _main(self, env):
        started = MagicMock()
        base = {"DATABASE_URL": "postgresql://unit-test", "DETECTOR_DELIVERY_TOKEN": "t" * 32}
        with patch.dict(os.environ, {**base, **env}), patch("dotenv.load_dotenv", lambda *_a, **_k: None), \
                patch.object(service, "serve", MagicMock(return_value=MagicMock())), \
                patch.object(service, "run_workers", lambda *_a, **_k: None), \
                patch.object(service, "configure_capacity", lambda _n: None), \
                patch.object(service, "start_trend_loop", started):
            service.main()
        return started

    def test_service_switch(self) -> None:
        os.environ.pop("DETECTOR_TREND_ENABLED", None)
        started = self._main({})
        started.assert_called_once()
        started.return_value.stop.assert_called_once()
        self._main({"DETECTOR_TREND_ENABLED": "false"}).assert_not_called()
        with self.assertRaisesRegex(ValueError, "invalid_detector_trend_enabled"):
            self._main({"DETECTOR_TREND_ENABLED": "on"})

    def test_loop_survives_round_failure_and_stops(self) -> None:
        lines = []
        conn = MagicMock(closed=False, broken=False)
        loop = tr.TrendLoop("postgresql://unit-test", None, connect=lambda _url: conn, emit=lines.append, initial_delay=0)
        with patch.object(tr.TrendRunner, "run_round", MagicMock(side_effect=RuntimeError("db"))):
            loop.start()
            deadline = datetime.now() + timedelta(seconds=5)
            while not lines and datetime.now() < deadline:
                pass
            loop.stop(timeout=5)
        self.assertFalse(loop.thread.is_alive())
        self.assertEqual(lines[0], {"event": "trend_round", "status": "failed", "reason": "RuntimeError"})



# ---------------------------------------------------------------- 창 변화 규칙(rule-set.md v4, trend-decision.md v2)

import trend_rules as trr
from detector.operational_state import TrendRule
from detector.trend_store import ReferenceRow

RULE_REFERENCE = uuid.UUID("44444444-4444-4444-4444-444444444444")
RULE = TrendRule("soft:trend_robust_z-0000000a", 3.0, "warning", RULE_REFERENCE, 5)


def rule_model(**changes) -> tr.RoundModel:
    base = dict(mode=tr.MODE_RUN, model=None, rule=RULE, revision=12, source_id=SOURCE, lookback=15,
                history_start=T0 - timedelta(minutes=5), timezone_name="Asia/Seoul", timezone_assumed=True,
                key_reference={ta.key_id("FILE", "P1"): reference()}, threshold=RULE.threshold, direction="higher_is_anomaly",
                min_traffic=5, result_code=trr.rule_code(RULE.id))
    base.update(changes)
    return tr.RoundModel(**base)


def rule_document(lookback=15, table=None):
    document = {"formatVersion": trr.FORMAT_VERSION, "kind": trr.KIND, "sourceId": str(SOURCE), "snapshotId": str(uuid.UUID(int=1)),
                "timezone": "Asia/Seoul", "timezoneAssumed": True, **trr.constants(lookback),
                "keyReference": table or {ta.key_id("FILE", "P1"): reference()}, "sourceTimeSplit": None, "recommendation": {}}
    return document


def rule_state(rules=(RULE,), error=None):
    return SimpleNamespace(trend_models=(), trend_frame_mismatch=(), trend_rules=tuple(rules), trend_rules_error=error,
                           revisions=SimpleNamespace(active_model_set_revision=7, rule_set_revision=12))


class TrendRuleTest(unittest.TestCase):
    def judge(self, model, rows, tick=None):
        tick = tick or ta.bin_of(T0)
        return {item.key: item for item in tr.judge_tick(model, window_for(rows, tick, model.lookback), tick)}

    def test_rule_scores_max_abs_z_and_records_exceeded_features(self) -> None:
        # 기준값 중앙값 0·MAD 1 → z = 변환 값(log1p 등), 분당 3건이면 건수 특성 z가 판정선 3을 넘는다
        found = self.judge(rule_model(), steady_rows())[KEY]
        self.assertEqual((found.status, found.anomalous, found.code), ("succeeded", True, "SOFT_TREND_ROBUST_Z_0000000A"))
        z = [found.evidence["features"]["values"][f"{name}_z"] for name in ta.FEATURE_NAMES]
        self.assertAlmostEqual(found.score, max(abs(value) for value in z), places=3)  # evidence z는 round_evidence 값
        rule = found.evidence["rule"]
        self.assertEqual((rule["kind"], rule["threshold"]), ("robust_z", 3.0))
        ranked = sorted((abs(value), -position) for position, value in enumerate(z) if abs(value) >= 3.0)
        self.assertEqual([item["feature"] for item in rule["exceeded"]],
                         [ta.FEATURE_NAMES[-position] for _, position in sorted(ranked, reverse=True)])
        self.assertTrue(all(abs(item["z"]) >= 3.0 for item in rule["exceeded"]))
        self.assertLess(tr.evidence_bytes(found.evidence), tr.EVIDENCE_SAFE_BYTES)
        # 판정선을 높이면 같은 창이 정상(넘은 특성 없음), 이력 시작이 창보다 늦어도 window 사유 없이 점수를 낸다
        calm = self.judge(rule_model(threshold=9.0, history_start=T0), steady_rows())[KEY]
        self.assertEqual((calm.status, calm.anomalous, calm.code, calm.evidence["rule"]["exceeded"]), ("succeeded", False, None, []))

    def test_not_ready_rule_rows_keep_rule_key_null(self) -> None:
        rows = steady_rows((str(SOURCE), "NEW", "P9"), per_minute=1)
        found = self.judge(rule_model(), rows)[(str(SOURCE), "NEW", "P9")]
        self.assertEqual((found.status, found.cause, found.evidence["rule"]), ("not_ready", "new_key", None))

    def test_decision_row_columns_for_rule(self) -> None:
        found = self.judge(rule_model(), steady_rows())[KEY]
        row = tr._decision_row(rule_model(), T0, found, 5)
        self.assertEqual((row["method_id"], row["model_version_id"], row["active_model_set_revision"], row["rule_set_revision"],
                          row["reference_id"], row["frame"]), (RULE.id, None, None, 12, RULE_REFERENCE, "trend"))

    def test_resolve_rule_checks_reference(self) -> None:
        store = FakeStore()
        store.saved_at[5] = T0 - timedelta(days=1)
        document = rule_document()
        store.references[RULE_REFERENCE] = ReferenceRow(SOURCE, None, 15, document, trr.document_sha256(document))
        model = tr.resolve_rule(store, RULE, 12)
        self.assertEqual((model.mode, model.threshold, model.lookback, model.result_code), (tr.MODE_RUN, 3.0, 15, "SOFT_TREND_ROBUST_Z_0000000A"))
        broken = {**document, "madFloor": {**document["madFloor"], "fail_rate_w": 0.5}}
        store.references[RULE_REFERENCE] = ReferenceRow(SOURCE, None, 15, broken, trr.document_sha256(broken))
        model = tr.resolve_rule(store, RULE, 12)
        self.assertEqual((model.mode, model.failure_code), (tr.MODE_FAILED, "artifact_invalid"))
        store.references[RULE_REFERENCE] = ReferenceRow(SOURCE, None, 15, document, "0" * 64)
        self.assertEqual(tr.resolve_rule(store, RULE, 12).mode, tr.MODE_FAILED)
        store.references.clear()
        self.assertEqual(tr.resolve_rule(store, RULE, 12), "trend_rule_reference_unavailable")

    def test_rule_round_runs_without_trend_model_and_keeps_ml_episodes(self) -> None:
        ml_episode = Episode(1, KEY, VERSION, 15, T0 - timedelta(minutes=3), T0 - timedelta(minutes=3), 1, 0, 0.9)
        store = FakeStore(now=T0 + timedelta(minutes=2, seconds=5), rows=steady_rows(until=T0 + timedelta(minutes=1)),
                          episodes=(ml_episode,))
        store.saved_at[5] = T0 - timedelta(minutes=1)
        document = rule_document()
        store.references[RULE_REFERENCE] = ReferenceRow(SOURCE, None, 15, document, trr.document_sha256(document))
        report = run(store, rule_state())
        self.assertEqual(report.reason, "no_trend_model")
        self.assertEqual(report.rules[0]["ruleId"], RULE.id)
        self.assertGreaterEqual(report.rules[0]["ticks"], 1)
        rows = list(store.rule_decisions.values())
        self.assertTrue(rows and all(row["method_id"] == RULE.id and row["model_version_id"] is None for row in rows))
        opened = [item for item in store.episodes.values() if item["episode"].method_id == RULE.id]
        self.assertEqual(len(opened), 1)
        self.assertEqual(opened[0]["severity"], "warning")
        # 시계열 ML 구간은 ML 단계(no_trend_model)가 닫고, 규칙 단계는 ML 구간을 건드리지 않는다
        self.assertEqual(store.episodes[1]["status"], "closed")

    def test_disabled_rule_closes_its_episodes_and_error_writes_nothing(self) -> None:
        rule_episode = Episode(1, KEY, None, 15, T0 - timedelta(minutes=3), T0 - timedelta(minutes=3), 1, 0, 4.0, RULE.id, RULE_REFERENCE)
        store = FakeStore(episodes=(rule_episode,))
        run(store, rule_state(error="invalid_trend_rule:soft:trend_robust_z-0000000a"))
        self.assertEqual(store.episodes[1]["status"], "open")  # 판독 실패 회차는 쓰지 않는다
        report = run(store, rule_state(rules=()))
        self.assertEqual(store.episodes[1]["status"], "closed")
        self.assertEqual(report.closed_episodes, 1)


if __name__ == "__main__":
    unittest.main()
