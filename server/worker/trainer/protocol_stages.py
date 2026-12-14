"""프로토콜 단계 구성 초안 집계 — `recommend_relations` 결과 끝 키 `protocolStageDrafts` version 1(실험 기능).

인터페이스별로 학습 스냅샷 train 분할의 **완결 거래**(구성 만들기 사유 없음 ∧ PROCESS_COUNT 유효 ∧ 셀 단계 수 =
PROCESS_COUNT)에서 단계 정의·조합·보조 단계를 센다. 화면이 관리자 확인·저장용 초안으로 쓴다. 판정은 Detector 몫이고
여기서는 집계만 한다(자동 채택 없음). 정의는 contracts/trainer-service.md `protocolStageDrafts` 절.

- 구성 만들기(protocol-rules.md 11~13절)는 Detector 판정과 **같은 함수**(detector.stage_composition)를 그대로 쓴다.
  공용 벡터 contracts/protocol-stage-vectors.json으로 두 쪽을 함께 시험한다
- 거래 하나에 사유 하나(REASON_ORDER 순서로 처음 걸리는 것). 집계 대상·대표 거래 행·인터페이스 정하기는 이전 경로 초안
  (`trainer/protocol_paths.py`, 옛 결과 정의)과 같다
- 거래 원본은 보관하지 않고 인터페이스별 카운터만 남긴다
"""
from __future__ import annotations

from collections import Counter, defaultdict
from typing import Any, Mapping, Sequence

from detector import stage_composition as sc
from trainer.relation_candidates import (MIN_APPLICABLE, ProcessRow, TransactionRow, TxBundle, graph_value_absent,
                                         select_transaction_row)

DRAFT_VERSION = 1
MAX_PROCESS_ROWS = 200  # 거래당 PROCESS(실행마다 최신 리비전) 상한, 넘으면 graph_truncated(Detector 관계 입력과 같음)
RARE_PERCENT = 1  # 조합 거래 수 × 100 < 이 값 × 완결 거래면 rare(표시만)
MAX_OUTPUT_STAGES = 256  # 인터페이스별 출력 단계 수, 나머지는 omittedStages
MAX_VARIANTS = 16  # 단계별 출력 정의 수, 나머지는 omittedVariants
MAX_AUXILIARY_PROCESS_IDS = 64  # 인터페이스별 출력 보조 processId 수, 나머지는 omittedProcessIds
MAX_OUTPUT_COMPOSITIONS = 64  # 인터페이스별 출력 조합 수(룰 세트 항목당 조합 상한과 같음)

# 1. 사전 제외(관계 후보와 같은 train_bundle 제외 + 거래 행이 있는 거래만) 2. 인터페이스 정하기(protocol-rules.md 3.1a) —
# 둘 다 인터페이스를 모르므로 최상위 excludedReasons에만 센다. 3. 구성 만들기 4. PROCESS_COUNT 대조 — 인터페이스별로도 센다.
PRE_INTERFACE_REASONS = ("cross_split", "anomaly_label", "no_transaction_row",
                         "transaction_row_ambiguous", "interface_absent")
INTERFACE_REASONS = sc.BUILD_REASONS + sc.COUNT_REASONS
REASON_ORDER = PRE_INTERFACE_REASONS + INTERFACE_REASONS
DEFINITION = ("protocol-rules.md 11-13 (shared function detector.stage_composition.build_composition): stage = one "
              "processId group with (dependsOn, adapterType, channelId) raw values; auxiliary candidates (processId "
              "ends with an auxiliarySuffixes entry) are counted stages only when the total stage count equals "
              "PROCESS_COUNT")
COUNTING_RULE = ("transactions with a TRANSACTION row only, latest revision per execution, train split PROCESS rows "
                 "(excludeProcessIds is not applied). Stages, compositions and auxiliary are counted from complete "
                 "transactions only (no build reason, valid PROCESS_COUNT, counted stages = PROCESS_COUNT). One reason "
                 "per excluded transaction, first in reasonOrder")
SELECTION_POLICY = ("no automatic adoption: the most common definition per processId is listed (ties by definition "
                    "key), other definitions in variants; status insufficient_evidence when completeTransactions < "
                    "minTransactions (display only)")


def transaction_facts(rows: Sequence[TransactionRow]) -> tuple[str | None, str | None, int | None]:
    """protocol-rules.md 3.1a·11절: (인터페이스, 제외 사유, 유효한 PROCESS_COUNT).

    대표 행은 관계 후보와 같은 `select_transaction_row`. 모호하면 후보 행 전부의 interface_id가 같은 값이고 없음이 아닐 때만
    그 인터페이스(하나라도 없음이거나 서로 다르면 transaction_row_ambiguous)이고, PROCESS_COUNT도 모든 실행 값이 유효하고
    같을 때만 그 값이다(Detector relation_inputs와 같은 규칙).
    """
    if not rows:
        return None, "no_transaction_row", None
    chosen, ambiguous = select_transaction_row(rows)
    if ambiguous:
        values = {row.interface_id for row in rows}
        value = next(iter(values))
        if len(values) == 1 and not graph_value_absent(value):
            return value, None, sc.process_count_from_executions(row.process_count for row in rows)
        return None, "transaction_row_ambiguous", None
    if graph_value_absent(chosen.interface_id):
        return None, "interface_absent", None
    return chosen.interface_id, None, sc.parse_process_count(chosen.process_count)


def composition_rows(processes: Sequence[ProcessRow]) -> list[dict[str, Any]]:
    """Trainer PROCESS 행 → 공용 구성 만들기 입력. 재시도 번호는 Detector(SQL `::text`)와 같은 문자열로 넘긴다."""
    return [{"processId": row.process_id, "dependsOn": row.depend_process_id, "adapterType": row.adapter_type,
             "channelId": row.channel_id, "retryCount": None if row.retry_count is None else str(row.retry_count)}
            for row in processes]


def transaction_composition(processes: Sequence[ProcessRow], process_count: int | None,
                            auxiliary_suffixes: Sequence[str]) -> sc.Composition:
    return sc.build_composition(composition_rows(processes), truncated=len(processes) > MAX_PROCESS_ROWS,
                                process_count=process_count, auxiliary_suffixes=auxiliary_suffixes)


def _ordered_reasons(counter: Mapping[str, int], order: Sequence[str]) -> dict[str, int]:
    return {reason: counter[reason] for reason in order if counter.get(reason)}


class _InterfaceStages:
    """인터페이스 1개의 카운터. 정의 카운터는 processId → 정의(dependsOn, adapterType, channelId) → 완결 거래 수."""
    __slots__ = ("transactions", "complete", "excluded", "auxiliary_transactions", "auxiliary_ids", "definitions",
                 "combinations")

    def __init__(self) -> None:
        self.transactions = 0
        self.complete = 0
        self.excluded: Counter[str] = Counter()
        self.auxiliary_transactions = 0
        self.auxiliary_ids: set[str] = set()
        self.definitions: dict[str, Counter[tuple[str | None, str, str]]] = defaultdict(Counter)
        self.combinations: Counter[tuple[str, ...]] = Counter()

    def add(self, composition: sc.Composition, process_count: int | None) -> str | None:
        self.transactions += 1
        reason = sc.count_reason(composition, process_count)
        if reason is not None:
            self.excluded[reason] += 1
            return reason
        self.complete += 1
        if composition.auxiliary:
            self.auxiliary_transactions += 1
            self.auxiliary_ids.update(composition.auxiliary)
        for stage in composition.stages:
            self.definitions[stage.process_id][stage.definition] += 1
        self.combinations[tuple(stage.process_id for stage in composition.stages)] += 1  # 셀 단계는 processId 순
        return None

    def result(self, interface_id: str) -> dict[str, Any]:
        stages = []
        for process_id, definitions in self.definitions.items():
            ordered = sorted(definitions.items(), key=lambda item: (-item[1], sc.definition_key(*item[0])))
            (depends_on, adapter_type, channel_id), _ = ordered[0]
            item: dict[str, Any] = {"processId": process_id, "dependsOn": depends_on, "adapterType": adapter_type,
                                    "channelId": channel_id, "transactions": sum(definitions.values())}
            if len(ordered) > 1:
                item["variants"] = [{"dependsOn": definition[0], "adapterType": definition[1],
                                     "channelId": definition[2], "transactions": count}
                                    for definition, count in ordered[:MAX_VARIANTS]]
                item["omittedVariants"] = len(ordered) - len(item["variants"])
            stages.append(item)
        stages.sort(key=lambda item: (-item["transactions"], item["processId"]))
        combinations = sorted(self.combinations.items(),
                              key=lambda item: (-item[1], sc.combination_sort_key(item[0])))
        listed, omitted = combinations[:MAX_OUTPUT_COMPOSITIONS], combinations[MAX_OUTPUT_COMPOSITIONS:]
        auxiliary = sorted(self.auxiliary_ids)
        return {"interfaceId": interface_id,
                "status": "insufficient_evidence" if self.complete < MIN_APPLICABLE else "draft",
                "transactions": self.transactions, "completeTransactions": self.complete,
                "excludedReasons": _ordered_reasons(self.excluded, INTERFACE_REASONS),
                "auxiliary": {"transactions": self.auxiliary_transactions,
                              "processIds": auxiliary[:MAX_AUXILIARY_PROCESS_IDS],
                              "omittedProcessIds": max(0, len(auxiliary) - MAX_AUXILIARY_PROCESS_IDS)},
                "stages": stages[:MAX_OUTPUT_STAGES],
                "omittedStages": max(0, len(stages) - MAX_OUTPUT_STAGES),
                "compositions": [{"processIds": list(process_ids), "transactions": count,
                                  "ratio": round(count / self.complete, 6),
                                  "rare": count * 100 < RARE_PERCENT * self.complete}
                                 for process_ids, count in listed],
                "distinctCompositions": len(combinations),
                "omittedCompositions": {"compositions": len(omitted),
                                        "transactions": sum(count for _, count in omitted)}}


class ProtocolStageDrafts:
    """거래 묶음(TxBundle, 실행마다 최신 리비전, train PROCESS 행)을 1건씩 받아 인터페이스별 카운터만 유지한다.

    auxiliary_suffixes: 작업 입력 `protocolOptions.auxiliarySuffixes`(없으면 기본값). parameters에는 입력 값 그대로 싣는다.
    """

    def __init__(self, auxiliary_suffixes: Sequence[str] = sc.DEFAULT_AUXILIARY_SUFFIXES) -> None:
        self.auxiliary_suffixes = list(auxiliary_suffixes)
        self.excluded: Counter[str] = Counter()  # 거래 단위
        self.transaction_id_missing_rows = 0  # 행 단위(거래로 묶이지 않음)
        self.interfaces: dict[str, _InterfaceStages] = {}

    def add(self, bundle: TxBundle) -> None:
        if not bundle.processes:
            return  # train PROCESS 행이 없는 묶음(거래 행만·다른 분할만)은 학습 기간 관측이 아니다
        if graph_value_absent(bundle.key):
            self.transaction_id_missing_rows += len(bundle.processes)
            return
        if bundle.excluded_reason is not None:
            self.excluded[bundle.excluded_reason] += 1
            return
        interface_id, reason, process_count = transaction_facts(bundle.transactions)
        if interface_id is None:
            self.excluded[reason] += 1
            return
        composition = transaction_composition(bundle.processes, process_count, self.auxiliary_suffixes)
        state = self.interfaces.get(interface_id)
        if state is None:
            state = self.interfaces[interface_id] = _InterfaceStages()
        reason = state.add(composition, process_count)
        if reason is not None:
            self.excluded[reason] += 1

    def result(self) -> dict[str, Any]:
        return {"version": DRAFT_VERSION, "experimental": True, "split": "train",
                "parameters": {"auxiliarySuffixes": list(self.auxiliary_suffixes), "minTransactions": MIN_APPLICABLE,
                               "rarePercent": RARE_PERCENT, "maxStages": sc.MAX_STAGES,
                               "maxProcessRows": MAX_PROCESS_ROWS, "maxOutputStages": MAX_OUTPUT_STAGES,
                               "maxVariants": MAX_VARIANTS, "maxAuxiliaryProcessIds": MAX_AUXILIARY_PROCESS_IDS,
                               "maxOutputCompositions": MAX_OUTPUT_COMPOSITIONS, "reasonOrder": list(REASON_ORDER),
                               "definition": DEFINITION, "countingRule": COUNTING_RULE,
                               "selectionPolicy": SELECTION_POLICY},
                "interfaces": [self.interfaces[key].result(key) for key in sorted(self.interfaces)],
                "excludedReasons": _ordered_reasons(self.excluded, REASON_ORDER),
                "transactionIdMissingRows": self.transaction_id_missing_rows}
