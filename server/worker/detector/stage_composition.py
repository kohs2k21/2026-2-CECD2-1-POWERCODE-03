"""프로토콜 새 형식(단계 구성, `protocol-stages-v1`) 구성 만들기 — contracts/protocol-rules.md 11~13절.

Detector 판정(protocol_rules)과 Trainer 초안 집계(trainer/protocol_stages)가 **이 함수를 그대로 함께 쓴다**(12절 "글자 그대로
공유"). 공용 시험 벡터 contracts/protocol-stage-vectors.json으로 두 쪽을 함께 확인한다.

- 입력은 한 거래의 PROCESS 행(실행마다 최신 리비전) 매핑 목록이다. 쓰는 키: `processId`·`dependsOn`·`adapterType`·
  `channelId`·`retryCount`(값은 원래 문자열 또는 None, 숫자 열은 SQL `::text`와 같은 문자열). Trainer는 행을 이 모양으로
  바꿔 넘긴다.
- 사슬(시작 단계 수·끊김·순환)은 보지 않는다(12절). 순서가 필요 없는 집합 비교라 행 순서는 결과에 영향이 없다.
- DB를 읽지 않는 순수 함수다.
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
import re
from typing import Any, Iterable, Mapping, Sequence

from detector.relation_graph import escape_id_component, graph_trim, graph_value_absent, retry_group_ambiguous

# 룰 세트 `protocolOptions.auxiliarySuffixes` 기본값(rule-set.md v5.2). v1~v4 행·키 없는 스냅샷·옛 작업 입력이 쓴다.
DEFAULT_AUXILIARY_SUFFIXES = ("_STUB", "_DEV", "_GW")
MAX_STAGES = 64  # 셀 단계 상한(12절 9), 넘으면 stages_too_many
MAX_PROCESS_COUNT = 2147483647  # 유효한 PROCESS_COUNT 상한(11절)

# 12절 6 "사유 고르기" 전체 순서. stages_too_many는 2~5 사유가 없을 때만 생기므로 항상 마지막이다.
BUILD_REASONS = ("graph_truncated", "process_id_missing", "precedes_ambiguous", "depend_process_id_missing",
                 "stage_ambiguous", "stage_value_absent", "stages_too_many")
# 14절 3~5번(판정 보류)·Trainer 초안 4번(PROCESS_COUNT 대조) 사유, 이 순서.
COUNT_REASONS = ("process_count_absent", "stages_incomplete", "process_count_mismatch")
# 12절 표의 판정 cause(기존 닫힌 집합 CAUSES만, 새 cause 없음).
REASON_CAUSES = {"graph_truncated": "capacity", "process_id_missing": "input_missing",
                 "precedes_ambiguous": "input_invalid", "depend_process_id_missing": "input_missing",
                 "stage_ambiguous": "input_invalid", "stage_value_absent": "input_missing",
                 "stages_too_many": "capacity", "process_count_absent": "input_missing",
                 "stages_incomplete": "input_missing", "process_count_mismatch": "input_invalid"}

# 11절: `::text` 문자열이 이 모양(ASCII 숫자, trim 없음)이고 소수 부분이 모두 0, 정수 값이 1~MAX_PROCESS_COUNT.
_PROCESS_COUNT_TEXT = re.compile(r"[0-9]+(?:\.[0-9]+)?")


def parse_process_count(text: Any) -> int | None:
    """11절 유효한 PROCESS_COUNT → 정수, 아니면 None(NULL·0·음수·2.5·NaN·Infinity·숫자 아님 모두 없음)."""
    if not isinstance(text, str) or _PROCESS_COUNT_TEXT.fullmatch(text) is None:
        return None
    whole, _, fraction = text.partition(".")
    digits = whole.lstrip("0")
    # 자릿수로 먼저 거른다(아주 긴 숫자 문자열을 int로 바꾸지 않는다 — 상한이 10자리).
    if fraction.strip("0") or len(digits) > len(str(MAX_PROCESS_COUNT)):
        return None
    value = int(digits or "0")
    return value if 1 <= value <= MAX_PROCESS_COUNT else None


def process_count_from_executions(texts: Iterable[Any]) -> int | None:
    """11절 대표 행이 모호할 때: 후보 실행 모두의 값이 유효하고 같은 정수일 때만 그 값(하나라도 없음이면 없음)."""
    values = {parse_process_count(text) for text in texts}
    if len(values) != 1:
        return None
    return next(iter(values))


MAX_STRING_LENGTH = 512  # rule-set.md v3.6 문자열 공통 규칙 길이(코드 포인트)
MAX_AUXILIARY_SUFFIXES = 16  # rule-set.md v5.2 protocolOptions.auxiliarySuffixes 개수 상한
MAX_SUFFIX_LENGTH = 32  # 끝말 하나의 길이 상한(코드 포인트)


def storable(value: str) -> bool:
    """rule-set.md v3.6 storable: NUL·짝 없는 서로게이트가 없다(Python str 길이 = 코드 포인트 수)."""
    return "\x00" not in value and not any(0xD800 <= ord(char) <= 0xDFFF for char in value)


def valid_string(value: Any, max_length: int = MAX_STRING_LENGTH) -> bool:
    """rule-set.md v3.6 문자열 공통 규칙: 원래 값 그대로(trim 없음), 없음 값(`graph_value_absent`) 아님, 1~max 코드 포인트,
    storable."""
    return isinstance(value, str) and not graph_value_absent(value) and 1 <= len(value) <= max_length and \
        storable(value)


def valid_auxiliary_suffixes(values: Any) -> bool:
    """rule-set.md v5.2 `protocolOptions.auxiliarySuffixes`: 문자열 0~16개, 각각 문자열 공통 규칙(길이만 1~32), 중복 없음.
    순서는 보지 않는다. Detector 스냅샷 판독과 Trainer 작업 입력 검사가 같은 함수를 쓴다."""
    return isinstance(values, list) and len(values) <= MAX_AUXILIARY_SUFFIXES and \
        all(valid_string(value, MAX_SUFFIX_LENGTH) for value in values) and len(set(values)) == len(values)


def escape_key_component(value: str) -> str:
    """13절 구성 키 성분: `%` → `%25` 다음 `:` → `%3A` 다음 `|` → `%7C`(process-graph.md id 이스케이프에 `|`만 더함)."""
    return escape_id_component(value).replace("|", "%7C")


@dataclass(frozen=True)
class Stage:
    """단계 정의(12절 7). 값은 원래 문자열, depends_on은 시작 단계면 None."""
    process_id: str
    depends_on: str | None
    adapter_type: str
    channel_id: str

    @property
    def definition(self) -> tuple[str | None, str, str]:
        return self.depends_on, self.adapter_type, self.channel_id

    def key_part(self) -> str:
        """구성 키의 단계 문자열(13절): 네 성분을 바꿔 `:`로 잇는다. 시작 단계 앞 단계는 빈 문자열."""
        return ":".join(escape_key_component(value) for value in
                        (self.process_id, self.depends_on or "", self.adapter_type, self.channel_id))


def definition_key(depends_on: str | None, adapter_type: str, channel_id: str) -> str:
    """Trainer 초안 정의 키(trainer-service.md `stages[]`): 앞 단계(시작 ""), 어댑터, 채널을 구성 키와 같이 바꿔 `:`로 잇는다."""
    return ":".join(escape_key_component(value) for value in (depends_on or "", adapter_type, channel_id))


def composition_key(stages: Iterable[Stage]) -> str | None:
    """13절 구성 키: 단계 문자열을 코드 포인트 순(이스케이프한 문자열, Python str 비교)으로 정렬해 `|`로 잇는다. 0개면 None."""
    parts = sorted(stage.key_part() for stage in stages)
    return "|".join(parts) if parts else None


def combination_sort_key(process_ids: Iterable[str]) -> str:
    """rule-set.md v5.4 조합 정렬 키: 정렬한 원소마다 `%` → `%25` 다음 `:` → `%3A`로 바꿔 `:`로 잇는다(`|`는 바꾸지 않음)."""
    return ":".join(escape_id_component(value) for value in sorted(process_ids))


@dataclass(frozen=True)
class Composition:
    """구성 만들기 결과. reason이 있으면 구성 없음(stages·auxiliary 모두 빈 값).

    stages: 셀 단계(processId 코드 포인트 순). auxiliary: 보조 후보로 비교에서 뺀 processId(코드 포인트 순).
    """
    reason: str | None
    stages: tuple[Stage, ...] = ()
    auxiliary: tuple[str, ...] = ()

    @property
    def key(self) -> str | None:
        return None if self.reason is not None else composition_key(self.stages)

    @property
    def process_ids(self) -> frozenset[str]:
        return frozenset(stage.process_id for stage in self.stages)


_START, _ABSENT = object(), object()


def _depend_class(value: Any) -> Any:
    """12절 4: ASCII 공백·탭·CR·LF만 앞뒤에서 뺀 값이 정확히 NONE → 시작, NULL·""·\\N → 없음, 그 밖 → 원래 값(trim 없음)."""
    if not isinstance(value, str):
        return _ABSENT
    if graph_trim(value) == "NONE":
        return _START
    return _ABSENT if graph_value_absent(value) else value


def _stage_value(value: Any) -> Any:
    """12절 4 어댑터·채널: 없음(`graph_value_absent`)이면 없음, 아니면 원래 값(trim 없음)."""
    return value if isinstance(value, str) and not graph_value_absent(value) else _ABSENT


def is_auxiliary(process_id: str, suffixes: Sequence[str]) -> bool:
    """12절 8 보조 후보: processId 원래 값이 끝말 중 하나로 끝난다(대소문자 구분, 코드 포인트 단위 정확한 끝 일치, trim 없음)."""
    return any(process_id.endswith(suffix) for suffix in suffixes if suffix)


def build_composition(rows: Iterable[Mapping[str, Any]], *, truncated: bool, process_count: int | None,
                      auxiliary_suffixes: Sequence[str]) -> Composition:
    """12절 1~10. process_count는 11절로 정한 유효한 값(없으면 None), auxiliary_suffixes는 끝말 목록(순서 무관).

    2~5는 모든 행·모든 묶음을 다 본 뒤 BUILD_REASONS 순서에서 가장 앞선 사유 하나를 고른다(묶음·단계 번호와 무관).
    보조 후보도 2~5 검사를 받는다(끝말 설정·PROCESS_COUNT에 따라 사유가 달라지지 않게).
    """
    if truncated:
        return Composition("graph_truncated")  # 1: 아래를 보지 않는다
    reasons: set[str] = set()
    grouped: dict[str, list[Mapping[str, Any]]] = defaultdict(list)
    for row in rows:
        value = row.get("processId")
        if not isinstance(value, str) or graph_value_absent(value):
            reasons.add("process_id_missing")  # 2
            continue
        grouped[value].append(row)
    stages: list[Stage] = []
    for process_id, attempts in grouped.items():
        if retry_group_ambiguous(attempts):
            reasons.add("precedes_ambiguous")  # 3: 그래프 층 A와 같은 함수
            continue
        values = {(_depend_class(row.get("dependsOn")), _stage_value(row.get("adapterType")),
                   _stage_value(row.get("channelId"))) for row in attempts}
        if len(values) > 1:
            reasons.add("stage_ambiguous")  # 4: 없음끼리는 같은 값(_ABSENT 하나)
            continue
        depends, adapter, channel = next(iter(values))
        missing = [reason for reason, absent in (("depend_process_id_missing", depends is _ABSENT),
                                                 ("stage_value_absent", adapter is _ABSENT or channel is _ABSENT))
                   if absent]  # 5: 시도들이 같은 묶음만 그 값으로 본다
        reasons.update(missing)
        if not missing:
            stages.append(Stage(process_id, None if depends is _START else depends, adapter, channel))
    if reasons:
        return Composition(next(reason for reason in BUILD_REASONS if reason in reasons))  # 6
    if process_count is not None and len(stages) == process_count:
        counted, auxiliary = stages, []  # 8: 전체 단계 수 = PROCESS_COUNT → 보조 후보도 보통 단계
    else:
        counted = [stage for stage in stages if not is_auxiliary(stage.process_id, auxiliary_suffixes)]
        auxiliary = [stage.process_id for stage in stages if is_auxiliary(stage.process_id, auxiliary_suffixes)]
    if len(counted) > MAX_STAGES:
        return Composition("stages_too_many")  # 9: 보조 후보로 뺀 단계는 세지 않는다
    return Composition(None, tuple(sorted(counted, key=lambda stage: stage.process_id)), tuple(sorted(auxiliary)))


def count_reason(composition: Composition, process_count: int | None) -> str | None:
    """Trainer 초안 완결 여부(trainer-service.md `protocolStageDrafts` 3·4번 사유): 구성 만들기 사유 → PROCESS_COUNT 대조.

    None = 완결 거래(구성 만들기 사유 없음 ∧ PROCESS_COUNT 유효 ∧ 셀 단계 수 = PROCESS_COUNT).
    """
    if composition.reason is not None:
        return composition.reason
    if process_count is None:
        return "process_count_absent"
    if len(composition.stages) < process_count:
        return "stages_incomplete"
    if len(composition.stages) > process_count:
        return "process_count_mismatch"
    return None
