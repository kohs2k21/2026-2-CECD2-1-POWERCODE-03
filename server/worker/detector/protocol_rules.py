"""프로토콜 규칙(`protocolRules[]`) 스냅샷 읽기·판정 — contracts/protocol-rules.md.

두 형식(0절): 한 항목은 둘 중 하나만 가진다.
- 새 형식(우선, 11~19절, `protocol-stages-v1`): 단계 구성 비교. 항목 `stages`·`compositions`·`confirmedAnomalies`.
  구성 만들기는 Trainer 초안과 같은 함수(stage_composition.build_composition)다. 어긋난 구성은 정상 + 확인 필요
  (`evidence.protocolReview` v2)이고, 관리자가 [이상으로 확정]한 구성(`confirmedAnomalies`)만 이상(T)이다.
- 이전 형식(3~5절, `protocol-path-v1`): 채널 경로 비교. 항목 `paths`. 아래 경로·판정 설명은 이 형식이고 바꾸지 않았다.

이전 형식:
- 경로(3.2): 그래프 층 A의 PROCESS 묶음(같은 거래·같은 `process_id`, 재시도는 한 묶음)에서 `DEPEND_PROCESS_ID` 사슬을
  시작 단계(정확히 `NONE`)부터 끝 단계까지 따라간 `channel_id` 원래 값 목록. 연속 같은 채널을 합치지 않고, 갈라지면
  끝 단계마다 경로 1개. 한 단계라도 걸리면 그 거래는 경로 없음(사유 하나 — 3.4 "사유 선택 전체 순서").
  Trainer 초안 집계(`protocolPathDrafts`)와 같은 정의·같은 사유 이름·같은 순서다.
- 판정 자리(5.1): 관계 규칙 `required_step`과 같다 — 거래 행 도착 확정(relation-rules.md 3.4) 뒤, 그 거래에서 가장 늦게
  끝난 PROCESS의 판정. 확정 전은 relationNotes `deferred_to_transaction`.
- 결과는 방법 결과(N·T·방법 결과 보류) 또는 relationNotes 항목(적용 안 함·정보 기록)이다. 한 판정에 프로토콜 방법은
  많아야 1개(그 인터페이스 항목 `hard:proto-<id>` 또는 내장 `hard:unregistered-interface`).
- DB를 읽지 않는 순수 함수다. 입력은 시도 시작 때 읽은 관계 입력(relation_inputs)이다. 첫 판정의 `deferred_to_transaction`은
  재판정 탐색(10절 7단계, recheck_store)이 거래 행 도착 확정 뒤 1회 다시 판정한다.
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from typing import Any, Iterable, Mapping

from detector import stage_composition as sc
from detector.hard_rules import UNREGISTERED_INTERFACE, is_protocol_rule_id
from detector.method_results import SEVERITIES, method_result
from detector.relation_graph import (escape_id_component, graph_trim, graph_value_absent, process_id,
                                     retry_group_ambiguous)
from detector.relation_inputs import RelationInputs
from detector.relation_rules import latest_ended_is_focus, note

PROTOCOL = "protocol"
PROTOCOL_PATH_VERSION = "protocol-path-v1"
PROTOCOL_STAGES_VERSION = "protocol-stages-v1"
UNREGISTERED_VERSION = "unregistered-interface-v1"
UNREGISTERED_VERSION_V5 = "unregistered-interface-v2"  # 룰 세트 v5 판정의 미등록 인터페이스 결과(15절)
PATH_UNMATCHED_CODE = "PROTO_PATH_UNMATCHED"
UNREGISTERED_CODE = "PROTO_INTERFACE_UNREGISTERED"
CONFIRMED_ANOMALY_CODE = "PROTO_STAGES_CONFIRMED_ANOMALY"
REVIEW_VERSION = 1
STAGE_REVIEW_VERSION = 2  # 새 형식 protocolReview(17절)
MAX_PATH_STEPS = 64  # 경로 하나의 단계 수 상한(3.2 8단계)
MAX_ROUTES = 64  # 거래 하나의 경로 수 상한(3.2 8단계)
MAX_STORED_CHANNELS = 64  # 저장 경로 하나의 채널 수 상한(4절)
MAX_STORED_PATHS = 64  # 항목 하나의 허용 경로 수 상한(4절)
MAX_STORED_STAGES = 64  # 새 형식 항목 하나의 단계 수 상한(rule-set.md v5.2)
MAX_STORED_COMPOSITIONS = 64  # 새 형식 항목 하나의 조합 수 상한, 조합 하나의 원소 수 상한도 같은 값
MAX_CONFIRMED = 64  # 새 형식 항목 하나의 확정 이상 수 상한
MAX_CONFIRMED_LENGTH = 16384  # 확정 이상(구성 키) 하나의 길이 상한(코드 포인트)
STAGE_KEYS = frozenset({"processId", "dependsOn", "adapterType", "channelId"})
# 새 형식 review 종류 → level(17절). stage_changed·interface_new = 화면 "확인 필요", combination_new = "참고".
REVIEW_LEVELS = {"stage_changed": "review", "combination_new": "info", "interface_new": "review"}


def unregistered_reviews(hash_version: int | None) -> bool:
    """항목 없음 ∧ `hard:unregistered-interface` 켜짐의 결과를 고르는 유일한 갈래(protocol-rules.md 15절·18절).

    True(룰 세트 hash 버전 ≥ 5): 15절 — 이상이 아니라 N + review v2 `interface_new`(입력 상한만 보류), 이 방법의 모든
    결과 methodVersion `unregistered-interface-v2`. False(v1~v4): 4.1 표 — T `PROTO_INTERFACE_UNREGISTERED` + review v1,
    `unregistered-interface-v1`.
    12/14 사용자 방향에 따른 총괄 결정, 사용자 확인 대기 — 되돌릴 때 이 갈래만 바꾼다(항상 False를 돌려주면 v5에서도
    4.1 표로 돌아간다). 구성 만들기·review 만들기는 이 결정에 따로 기대지 않는다.
    """
    return hash_version is not None and hash_version >= 5


def _unregistered_version(reviews: bool) -> str:
    return UNREGISTERED_VERSION_V5 if reviews else UNREGISTERED_VERSION


def unregistered_method_version(hash_version: int | None) -> str:
    """`hard:unregistered-interface` 방법 결과의 methodVersion. 위 갈래 값 하나로 정한다(내장 목록 값은 v1 그대로, 15절).
    시도의 시간 초과·슬롯 부족 결과(attempt_v04._tasks)가 쓴다 — 판정 결과(judge_protocol)와 같은 갈래 값이다."""
    return _unregistered_version(unregistered_reviews(hash_version))

# 3.4 "사유 선택 전체 순서" 중 판정이 쓰는 부분: 3.1a 사유 → 3.2 사유(graph_truncated가 맨 앞).
# Trainer 사전 제외(cross_split·anomaly_label·no_transaction_row)는 판정에 없다.
INTERFACE_REASONS = ("transaction_row_ambiguous", "interface_absent")
PATH_REASONS = ("graph_truncated", "process_id_missing", "precedes_ambiguous", "depend_process_id_missing",
                "start_ambiguous", "chain_broken", "channel_absent", "channel_ambiguous", "path_too_long",
                "routes_too_many")
REASON_ORDER = INTERFACE_REASONS + PATH_REASONS
# 3.4 표의 판정 cause(기존 닫힌 집합 CAUSES만).
REASON_CAUSES = {"transaction_row_ambiguous": "input_invalid", "interface_absent": "input_missing",
                 "graph_truncated": "capacity", "process_id_missing": "input_missing",
                 "precedes_ambiguous": "input_invalid", "depend_process_id_missing": "input_missing",
                 "start_ambiguous": "input_invalid", "chain_broken": "input_invalid",
                 "channel_absent": "input_missing", "channel_ambiguous": "input_invalid",
                 "path_too_long": "capacity", "routes_too_many": "capacity"}


@dataclass(frozen=True)
class ProtocolRule:
    """검증한 프로토콜 항목 1개(꺼진 항목도 담는다 — 꺼진 항목이 있는 인터페이스는 적용 안 함, 4.1).

    이전 형식은 paths만, 새 형식은 stages·compositions·confirmed_anomalies만 쓴다(paths = None).
    stages: (processId, dependsOn(시작 None), adapterType, channelId) — processId 순.
    """
    id: str
    interface_id: str
    paths: frozenset[tuple[str, ...]] | None
    severity: str
    enabled: bool
    stages: tuple[tuple[str, str | None, str, str], ...] | None = None
    compositions: frozenset[frozenset[str]] = frozenset()
    confirmed_anomalies: frozenset[str] = frozenset()

    @property
    def stage_format(self) -> bool:
        return self.stages is not None

    @property
    def method_version(self) -> str:
        return PROTOCOL_STAGES_VERSION if self.stage_format else PROTOCOL_PATH_VERSION

    def registered(self) -> dict[str, tuple[str | None, str, str]]:
        """새 형식 processId → 등록된 정의 (dependsOn, adapterType, channelId)."""
        return {stage[0]: stage[1:] for stage in self.stages or ()}


def _present_text(value: Any) -> bool:
    return isinstance(value, str) and not graph_value_absent(value)


def _read_stage_entry(item: Mapping[str, Any], invalid: ValueError) -> tuple[tuple, frozenset, frozenset]:
    """rule-set.md v5.2 새 형식 모양·상한·값(저장 검증 v5.3 7~14와 같은 기준). (stages, compositions, confirmed)."""
    stages, compositions, confirmed = (item.get(key) for key in ("stages", "compositions", "confirmedAnomalies"))
    if not isinstance(stages, list) or not isinstance(compositions, list) or not isinstance(confirmed, list) or \
            len(stages) > MAX_STORED_STAGES or len(compositions) > MAX_STORED_COMPOSITIONS or \
            len(confirmed) > MAX_CONFIRMED:
        raise invalid
    read: dict[str, tuple[str | None, str, str]] = {}
    for stage in stages:
        # 시작 단계는 null로만 저장한다. 앞뒤 ASCII 공백류를 뺀 값이 "NONE"인 문자열은 관측의 시작 분류(12절 4)와 같은
        # 뜻이라 등록 정의와 관측이 어긋나 보이게 되므로 무효로 본다.
        if not isinstance(stage, Mapping) or set(stage) != STAGE_KEYS or not all(
                sc.valid_string(stage[key]) for key in ("processId", "adapterType", "channelId")) or \
                not (stage["dependsOn"] is None or (sc.valid_string(stage["dependsOn"]) and
                                                    graph_trim(stage["dependsOn"]) != "NONE")) or \
                stage["processId"] in read:
            raise invalid
        read[stage["processId"]] = (stage["dependsOn"], stage["adapterType"], stage["channelId"])
    combinations: set[frozenset[str]] = set()
    for combination in compositions:
        if not isinstance(combination, list) or not 1 <= len(combination) <= MAX_STORED_COMPOSITIONS or \
                not all(isinstance(value, str) and value in read for value in combination) or \
                len(set(combination)) != len(combination) or frozenset(combination) in combinations:
            raise invalid
        combinations.add(frozenset(combination))
    if not all(isinstance(value, str) and 1 <= len(value) <= MAX_CONFIRMED_LENGTH and sc.storable(value)
               for value in confirmed) or len(set(confirmed)) != len(confirmed):
        raise invalid
    # 빈 항목 규칙: 단계가 있으면 조합도 1개 이상, 단계가 없으면(확정 전용 항목) 조합 없음 ∧ 확정 이상 1개 이상.
    if (stages and not compositions) or (not stages and (compositions or not confirmed)):
        raise invalid
    ordered = tuple((pid, *read[pid]) for pid in sorted(read))
    return ordered, frozenset(combinations), frozenset(confirmed)


def _read_entry(item: Any) -> ProtocolRule:
    """4절·rule-set.md v5.2 모양. 저장 검증(rule-set.md v3·v5 422)을 거치지 않은 값이면 시도 실패 `invalid_protocol_rule:<id>`.

    `paths`·`stages` 중 정확히 하나(둘 다·둘 다 없음은 실패, 16절). 이전 형식 판독은 v3 그대로다.
    """
    rule_id = item.get("id") if isinstance(item, Mapping) else None
    invalid = ValueError(f"invalid_protocol_rule:{rule_id}")
    if not is_protocol_rule_id(rule_id) or type(item.get("enabled")) is not bool or \
            not isinstance(item.get("severity"), str) or item["severity"] not in SEVERITIES or \
            not _present_text(item.get("interfaceId")) or ("paths" in item) == ("stages" in item):
        raise invalid
    if "stages" in item:
        stages, compositions, confirmed = _read_stage_entry(item, invalid)
        return ProtocolRule(rule_id, item["interfaceId"], None, item["severity"], item["enabled"], stages,
                            compositions, confirmed)
    paths = item.get("paths")
    if not isinstance(paths, list) or not 1 <= len(paths) <= MAX_STORED_PATHS:
        raise invalid
    seen: set[tuple[str, ...]] = set()
    for path in paths:
        channels = path.get("channels") if isinstance(path, Mapping) else None
        if not isinstance(channels, list) or not 1 <= len(channels) <= MAX_STORED_CHANNELS or \
                not all(_present_text(channel) for channel in channels) or tuple(channels) in seen:
            raise invalid
        seen.add(tuple(channels))
    return ProtocolRule(rule_id, item["interfaceId"], frozenset(seen), item["severity"], item["enabled"])


def read_protocol_rules(items: Any) -> tuple[ProtocolRule, ...]:
    """v3 스냅샷 protocolRules[]를 저장 순으로 검증한다(꺼진 항목도 검사, 같은 id → duplicate_method_id,
    같은 interfaceId 항목 2개 → 뒤 항목 invalid_protocol_rule)."""
    if not isinstance(items, list):
        raise ValueError("invalid_rule_set_snapshot:protocolRules")
    rules, ids, interfaces = [], set(), set()
    for item in items:
        rule = _read_entry(item)
        if rule.id in ids:
            raise ValueError("duplicate_method_id")
        if rule.interface_id in interfaces:
            raise ValueError(f"invalid_protocol_rule:{rule.id}")
        ids.add(rule.id)
        interfaces.add(rule.interface_id)
        rules.append(rule)
    return tuple(rules)


def read_protocol_options(snapshot: Mapping[str, Any], version: int) -> tuple[str, ...]:
    """보조 끝말(12절 8, rule-set.md v5.2). v1~v4 행이나 키 없는 스냅샷은 기본값. 판독 실패는 시도 실패
    `invalid_rule_set_snapshot:protocolOptions`(v1~v4 행의 키는 check_rule_set_version이 먼저 막는다)."""
    if version < 5 or "protocolOptions" not in snapshot:
        return sc.DEFAULT_AUXILIARY_SUFFIXES
    value = snapshot["protocolOptions"]
    if not isinstance(value, Mapping) or set(value) != {"auxiliarySuffixes"} or \
            not sc.valid_auxiliary_suffixes(value["auxiliarySuffixes"]):
        raise ValueError("invalid_rule_set_snapshot:protocolOptions")
    return tuple(value["auxiliarySuffixes"])


def feature_on(rules: Iterable[ProtocolRule]) -> bool:
    """4.1: 프로토콜 기능 켜짐 = 켜진 항목 1개 이상."""
    return any(rule.enabled for rule in rules)


def path_key(channels: Iterable[str]) -> str:
    """5.3 pathKey: 채널마다 process-graph.md id 이스케이프 뒤 ':'로 잇는다(룰 세트 hash 정렬 키와 같은 함수)."""
    return ":".join(escape_id_component(channel) for channel in channels)


@dataclass(frozen=True)
class Route:
    """경로 하나: 채널 목록과 같은 위치의 단계(`process_id` 원래 값)."""
    channels: tuple[str, ...]
    steps: tuple[str, ...]


_START, _ABSENT = object(), object()


def _depend_class(value: Any) -> Any:
    """3.2 3단계 시도별 분류: 정확히 NONE(ASCII 공백류만 앞뒤에서 뺌) → start, NULL·""·\\N → absent, 그 밖 → 원래 값."""
    if not isinstance(value, str):
        return _ABSENT
    if graph_trim(value) == "NONE":
        return _START
    return _ABSENT if graph_value_absent(value) else value


_CONFLICT = object()


def _same(values: list[Any]) -> Any:
    first = values[0]
    return first if all(value is first or value == first for value in values[1:]) else _CONFLICT


def build_routes(processes: Iterable[Mapping[str, Any]], truncated: bool) -> tuple[str | None, tuple[Route, ...]]:
    """3.2 2~8단계. (사유 | None, 경로들). 사유가 있으면 경로 없음.

    사유 고르기: graph_truncated 먼저 → 단계 번호가 작은 것 → 같은 단계는 3.4 표 순서(모든 묶음을 본 뒤).
    아래 주석의 "n단계"는 protocol-rules.md 3.2 목록 번호다(10절 구현 단계 번호가 아님).
    경로 순서: 시작 단계에서 깊이 우선, 갈래는 process_id 코드 포인트 순(Trainer와 같음).
    """
    if truncated:
        return "graph_truncated", ()
    rows = list(processes)
    grouped: dict[str, list[Mapping[str, Any]]] = defaultdict(list)
    for row in rows:
        if not _present_text(row.get("processId")):
            return "process_id_missing", ()  # 2단계(같은 단계의 precedes_ambiguous보다 앞)
        grouped[row["processId"]].append(row)
    if any(retry_group_ambiguous(attempts) for attempts in grouped.values()):
        return "precedes_ambiguous", ()  # 2단계: 묶음 모호(process-graph.md)
    depends = {pid: _same([_depend_class(row.get("dependsOn")) for row in attempts])
               for pid, attempts in grouped.items()}
    if any(value is _CONFLICT for value in depends.values()):
        return "precedes_ambiguous", ()  # 3단계: 시도마다 분류가 다름
    if any(value is _ABSENT for value in depends.values()):
        return "depend_process_id_missing", ()  # 3단계
    starts = [pid for pid, value in depends.items() if value is _START]
    if len(starts) != 1:
        return "start_ambiguous", ()  # 4단계
    children: dict[str, list[str]] = defaultdict(list)
    for pid, value in depends.items():
        if value is _START:
            continue
        if value == pid or value not in grouped:
            return "chain_broken", ()  # 5단계: 자기 자신·없는 선행(그래프 selfDependency·missing)
        children[value].append(pid)
    reached, stack = set(), [starts[0]]
    while stack:
        pid = stack.pop()
        reached.add(pid)
        stack.extend(children.get(pid, ()))
    if len(reached) != len(grouped):
        return "chain_broken", ()  # 5단계: 시작에서 닿지 않는 묶음(순환 포함)
    channels: dict[str, str] = {}
    mixed = False
    for pid, attempts in grouped.items():
        values = [row.get("channelId") for row in attempts]
        present = [value for value in values if _present_text(value)]
        if not present:
            return "channel_absent", ()  # 6단계(같은 단계의 channel_ambiguous보다 앞 — 모든 묶음을 먼저 본다)
        mixed = mixed or len(present) != len(values) or len(set(present)) > 1
        channels[pid] = present[0]
    if mixed:
        return "channel_ambiguous", ()  # 6단계
    routes: list[list[str]] = []
    pending: list[list[str]] = [[starts[0]]]
    while pending:
        route = pending.pop()
        nexts = sorted(children.get(route[-1], ()))
        if not nexts:
            routes.append(route)
        pending.extend(route + [pid] for pid in reversed(nexts))  # 뒤에서 꺼내므로 역순으로 넣는다
    if any(len(route) > MAX_PATH_STEPS for route in routes):
        return "path_too_long", ()  # 8단계
    if len(routes) > MAX_ROUTES:
        return "routes_too_many", ()  # 8단계
    return None, tuple(Route(tuple(channels[pid] for pid in route), tuple(route)) for route in routes)


@dataclass(frozen=True)
class ProtocolOutcome:
    """판정 1건의 프로토콜 결과. methods는 0개 또는 1개.

    review(evidence.protocolReview): 이전 형식·v1~v4 미등록 인터페이스는 T일 때 v1(5.3), 새 형식·v5 미등록 인터페이스는
    review를 낸 N일 때 v2(17절). 최종 결과와의 대조는 evidence_v4.build_evidence가 한다.
    """
    methods: tuple[tuple[str, dict[str, Any]], ...] = ()
    notes: tuple[dict[str, Any], ...] = ()
    review: dict[str, Any] | None = None
    # 경로를 만들었으면 그 경로들(시험·근거용). 만들지 않았으면 None.
    routes: tuple[Route, ...] | None = field(default=None, compare=False)
    # 새 형식 구성 만들기 결과(시험·근거용). 만들지 않았으면 None.
    composition: sc.Composition | None = field(default=None, compare=False)


def _note(result: str, reason: str | None, rule_id: str | None = None,
          waiting_for: Mapping[str, Any] | None = None) -> ProtocolOutcome:
    return ProtocolOutcome(notes=(note(rule_id, PROTOCOL, result, reason, waiting_for),))


def _hold(method_id: str, version: str, reason: str, causes: Mapping[str, str] = REASON_CAUSES) -> ProtocolOutcome:
    """방법 결과 보류: not_ready, 3.4 표(새 형식은 12절 표) cause + evidence [{reason}](relation-rules.md 5절 모양)."""
    return ProtocolOutcome(methods=((method_id, method_result(method_id, version, "not_ready", None,
                                                              cause=causes[reason],
                                                              evidence=[{"reason": reason}])),))


def _interface(inputs: RelationInputs) -> tuple[str | None, str | None]:
    """3.1a: (인터페이스, 사유). 대표 행 모호면 모든 실행의 값이 같고 있을 때만 그 값."""
    if inputs.transaction_ambiguous:
        if inputs.common_interface_id is None or graph_value_absent(inputs.common_interface_id):
            return None, "transaction_row_ambiguous"
        return inputs.common_interface_id, None
    value = inputs.transaction.get("interfaceId") if inputs.transaction else None
    if not _present_text(value):
        return None, "interface_absent"
    return value, None


def _endpoints(inputs: RelationInputs, routes: tuple[Route, ...]) -> dict[str, Any]:
    """5.3 endpoints — 기록만, 판정에 쓰지 않는다(3.3 (b))."""
    if inputs.transaction_ambiguous or inputs.transaction is None:
        return {"start": None, "end": None, "matchesRoutes": None, "ambiguous": True}
    start, end = (value if _present_text(value) else None
                  for value in (inputs.transaction.get("channelId"), inputs.transaction.get("endChannelId")))
    matches = None if start is None or end is None or not routes else all(
        route.channels[0] == start and route.channels[-1] == end for route in routes)
    return {"start": start, "end": end, "matchesRoutes": matches, "ambiguous": False}


def _decided(method_id: str, version: str, code: str, severity: str, hit: bool, inputs: RelationInputs,
             matched_entry: bool, routes: tuple[Route, ...], matched: list[bool]) -> dict[str, Any]:
    tx = inputs.focus_transaction_id
    return method_result(method_id, version, "succeeded", hit, code=code, severity=severity, evidence=[{
        "interfaceMatched": matched_entry,
        "routes": [{"steps": [process_id(tx, step) for step in route.steps], "matched": ok}
                   for route, ok in zip(routes, matched)]}])


def stage_statuses(entry: ProtocolRule, stages: Iterable[sc.Stage]) -> dict[str, str]:
    """14절 단계 상태(셀 단계마다): 항목에 processId 없음 → new, 정의 (dependsOn, adapterType, channelId) 중 하나라도 다름
    → changed(원래 문자열 정확 비교, dependsOn은 None끼리 같음), 셋 다 같음 → known."""
    registered = entry.registered()
    return {stage.process_id: "new" if stage.process_id not in registered else
            "known" if registered[stage.process_id] == stage.definition else "changed" for stage in stages}


def compare_composition(entry: ProtocolRule, composition: sc.Composition, process_count: int | None
                        ) -> tuple[str, str | None]:
    """14절 비교(위에서부터 처음 맞는 것). 사유 없는 구성만 받는다. (결과, 보류 사유).

    결과: confirmed_anomaly(T) · stage_changed(N + 확인 필요) · hold · combination_new(N + 참고) · normal(N).
    """
    counted = len(composition.stages)
    known = composition.process_ids in entry.compositions
    if composition.key is not None and composition.key in entry.confirmed_anomalies:
        return "confirmed_anomaly", None  # 1: 확정 이상은 행 수와 무관하게 이상
    if any(status != "known" for status in stage_statuses(entry, composition.stages).values()):
        return "stage_changed", None  # 2: (가)가 행 빠짐보다 앞
    if process_count is None and not known:
        return "hold", "process_count_absent"  # 3: 아는 조합과 정확히 같으면 PROCESS_COUNT 없이도 6·7번으로
    if process_count is not None and counted < process_count:
        return "hold", "stages_incomplete"  # 4: 0절 결정 4 — 행 빠짐은 보류
    if process_count is not None and counted > process_count:
        return "hold", "process_count_mismatch"  # 5
    if not known:
        return "combination_new", None  # 6: (나)
    return "normal", None  # 7


def _stage_evidence(inputs: RelationInputs, composition: sc.Composition, *, matched_entry: bool,
                    review: str | None) -> list[dict[str, Any]]:
    """16절 N·T evidence(원소 1개). 단계는 process 노드 id로만, 구성 키만 예외로 남긴다(11.5)."""
    tx = inputs.focus_transaction_id
    return [{"interfaceMatched": matched_entry, "review": review, "compositionKey": composition.key,
             "steps": [process_id(tx, stage.process_id) for stage in composition.stages],
             "auxiliarySteps": [process_id(tx, value) for value in composition.auxiliary]}]


def _stage_review(kind: str, interface: str, rule_id: str | None, inputs: RelationInputs, composition: sc.Composition,
                  statuses: Mapping[str, str], registered: Mapping[str, tuple[str | None, str, str]],
                  process_count: int | None, *, rule_set_revision: int) -> dict[str, Any]:
    """17절 protocolReview v2. 단계 값은 원래 값, processId 코드 포인트 순(구성의 셀 단계 순서 그대로)."""
    stages = []
    for stage in composition.stages:
        item = {"processId": stage.process_id, "dependsOn": stage.depends_on, "adapterType": stage.adapter_type,
                "channelId": stage.channel_id, "status": statuses[stage.process_id]}
        if item["status"] == "changed":
            depends_on, adapter_type, channel_id = registered[stage.process_id]
            item["registered"] = {"dependsOn": depends_on, "adapterType": adapter_type, "channelId": channel_id}
        stages.append(item)
    return {"version": STAGE_REVIEW_VERSION, "kind": kind, "level": REVIEW_LEVELS[kind], "interfaceId": interface,
            "protocolRuleId": rule_id, "ruleSetRevision": rule_set_revision,
            "transactionObservationId": inputs.transaction["observationId"] if inputs.transaction else None,
            "compositionKey": composition.key, "stages": stages, "auxiliary": list(composition.auxiliary),
            "processCount": process_count, "stagesReason": composition.reason}


def _composition(inputs: RelationInputs, suffixes: tuple[str, ...]) -> sc.Composition:
    return sc.build_composition(inputs.processes, truncated=inputs.processes_truncated,
                                process_count=inputs.process_count, auxiliary_suffixes=suffixes)


def _judge_stages(entry: ProtocolRule, interface: str, inputs: RelationInputs, suffixes: tuple[str, ...], *,
                  rule_set_revision: int) -> ProtocolOutcome:
    """켜진 새 형식 항목 판정(12~14·16·17절)."""
    composition = _composition(inputs, suffixes)
    if composition.reason is not None:
        return ProtocolOutcome(methods=_hold(entry.id, PROTOCOL_STAGES_VERSION, composition.reason,
                                             sc.REASON_CAUSES).methods, composition=composition)
    process_count = inputs.process_count
    outcome, hold_reason = compare_composition(entry, composition, process_count)
    if outcome == "hold":
        return ProtocolOutcome(methods=_hold(entry.id, PROTOCOL_STAGES_VERSION, hold_reason,
                                             sc.REASON_CAUSES).methods, composition=composition)
    hit = outcome == "confirmed_anomaly"
    kind = outcome if outcome in REVIEW_LEVELS else None
    result = method_result(entry.id, PROTOCOL_STAGES_VERSION, "succeeded", hit, code=CONFIRMED_ANOMALY_CODE,
                           severity=entry.severity,
                           evidence=_stage_evidence(inputs, composition, matched_entry=True, review=kind))
    review = None if kind is None else _stage_review(
        kind, interface, entry.id, inputs, composition, stage_statuses(entry, composition.stages), entry.registered(),
        process_count, rule_set_revision=rule_set_revision)
    return ProtocolOutcome(methods=((entry.id, result),), review=review, composition=composition)


def _judge_interface_new(interface: str, inputs: RelationInputs, suffixes: tuple[str, ...], version: str, *,
                         rule_set_revision: int) -> ProtocolOutcome:
    """15절: 항목 없음(v5). 입력 상한만 보류, 그 밖은 구성을 만들었든 못 만들었든 N + review v2 interface_new.
    PROCESS_COUNT 비교(14절 3~5번)는 하지 않는다."""
    composition = _composition(inputs, suffixes)
    if composition.reason == "graph_truncated":
        return ProtocolOutcome(methods=_hold(UNREGISTERED_INTERFACE, version, composition.reason).methods,
                               composition=composition)
    result = method_result(UNREGISTERED_INTERFACE, version, "succeeded", False,
                           evidence=_stage_evidence(inputs, composition, matched_entry=False, review="interface_new"))
    statuses = {stage.process_id: "new" for stage in composition.stages}
    review = _stage_review("interface_new", interface, None, inputs, composition, statuses, {}, inputs.process_count,
                           rule_set_revision=rule_set_revision)
    return ProtocolOutcome(methods=((UNREGISTERED_INTERFACE, result),), review=review, composition=composition)


def judge_protocol(rules: tuple[ProtocolRule, ...], unregistered_level: str | None, inputs: RelationInputs, *,
                   rule_set_revision: int, hash_version: int | None = None,
                   auxiliary_suffixes: tuple[str, ...] = sc.DEFAULT_AUXILIARY_SUFFIXES) -> ProtocolOutcome:
    """18절 판정 순서(두 형식). unregistered_level: 켜진 `hard:unregistered-interface`의 위험도(꺼져 있으면 None).

    hash_version: 시도에 고정한 룰 세트 행의 hash 버전(15절 갈래 — unregistered_reviews). auxiliary_suffixes: 그 행의
    `protocolOptions.auxiliarySuffixes`(v1~v4·키 없음은 기본값).
    """
    if not feature_on(rules):
        return ProtocolOutcome()  # 기능 꺼짐: 아래 모든 행보다 먼저, 기록 없음
    if not inputs.transaction_keyed:
        return _note("not_applicable", "transaction_id_missing")  # 3.1a: 평가하지 않음(풀릴 일이 없다)
    if inputs.transaction_executions == 0 or not inputs.transaction_confirmed:
        # 거래 행이 없거나 도착 확정 전: 인터페이스를 아직 모른다(ruleId null). 거래 행 도착 재판정(7단계) 대상.
        return _note("deferred_to_transaction", None, waiting_for={"layer": "T"})
    if not inputs.processes_truncated and not latest_ended_is_focus(inputs):
        return ProtocolOutcome()  # 붙이는 판정이 아님: 기록 없음. 입력 상한이면 붙이는 판정을 정할 수 없어 모든 판정에서 본다
    # 15절 갈래 값 하나: 처음 보는 인터페이스의 결과 갈래와 그 방법 결과의 methodVersion을 함께 정한다.
    reviews_new_interface = unregistered_reviews(hash_version)
    unregistered_version = _unregistered_version(reviews_new_interface)
    interface, reason = _interface(inputs)
    if interface is None:
        if unregistered_level is None:
            return _note("not_applicable", reason)
        return _hold(UNREGISTERED_INTERFACE, unregistered_version, reason)
    entry = next((rule for rule in rules if rule.interface_id == interface), None)
    if entry is not None and not entry.enabled:
        return _note("not_applicable", "protocol_disabled", entry.id)
    if entry is None and unregistered_level is None:
        return ProtocolOutcome()  # 항목 없음 ∧ 미등록 규칙 꺼짐: 적용 안 함, 기록 없음
    if entry is not None and entry.stage_format:
        return _judge_stages(entry, interface, inputs, auxiliary_suffixes, rule_set_revision=rule_set_revision)
    if entry is None and reviews_new_interface:
        return _judge_interface_new(interface, inputs, auxiliary_suffixes, unregistered_version,
                                    rule_set_revision=rule_set_revision)
    # 여기부터 이전 형식 항목(paths) 또는 룰 세트 v1~v4의 미등록 인터페이스(4.1 표·5절) — 바꾸지 않았다.
    routes_reason, routes = build_routes(inputs.processes, inputs.processes_truncated)
    if entry is not None:
        if routes_reason is not None:
            return _hold(entry.id, PROTOCOL_PATH_VERSION, routes_reason)
        matched = [route.channels in entry.paths for route in routes]
        hit = not all(matched)
        result = _decided(entry.id, PROTOCOL_PATH_VERSION, PATH_UNMATCHED_CODE, entry.severity, hit, inputs, True,
                          routes, matched)
        kind, rule_id = "path_unmatched", entry.id
    elif routes_reason == "graph_truncated":
        # 입력 상한: 붙이는 판정을 정할 수 없어 그 거래의 모든 판정에서 평가하므로 T가 아니라 보류로 둔다
        # (켜진 항목·required_step과 같은 규칙, 4.1). 판정마다 이상이 반복되는 것을 막는다.
        return _hold(UNREGISTERED_INTERFACE, unregistered_version, routes_reason)
    else:
        # 미등록 인터페이스: 경로를 만들 수 없어도 T(인터페이스가 처음이라는 사실만으로 이상, 4.1). 입력 상한만 예외.
        matched = [False] * len(routes)
        hit = True
        result = _decided(UNREGISTERED_INTERFACE, unregistered_version, UNREGISTERED_CODE, unregistered_level, True,
                          inputs, False, routes, matched)
        kind, rule_id = "interface_unregistered", None
    review = None
    if hit:
        review = {"version": REVIEW_VERSION, "kind": kind, "interfaceId": interface, "protocolRuleId": rule_id,
                  "ruleSetRevision": rule_set_revision,
                  "transactionObservationId": inputs.transaction["observationId"] if inputs.transaction else None,
                  "routes": [{"channels": list(route.channels), "pathKey": path_key(route.channels), "matched": ok}
                             for route, ok in zip(routes, matched)],
                  "routesReason": routes_reason,
                  "endpoints": _endpoints(inputs, routes)}
    return ProtocolOutcome(methods=((result["methodId"], result),), review=review, routes=routes)
