"""프로토콜 단계 구성 초안(`protocolStageDrafts` v1, recommend_relations 결과 끝 키) 단위 시험.

- 공용 벡터(contracts/protocol-stage-vectors.json)의 구성 만들기 부분을 Trainer 입력(ProcessRow·TransactionRow)으로 정순·역순
- 완결/미완결 거래·사유 순서·보조 단계·정의 variants·조합 정렬·상한·근거 부족·작업 입력 protocolOptions
작은 메모리 fixture만 쓰고 DB·네트워크·고객 데이터 없음. 정의: contracts/trainer-service.md `protocolStageDrafts` 절.
"""
from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal
import itertools
import json
from pathlib import Path
import sys
import unittest
import uuid

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from detector import stage_composition as sc  # noqa: E402
from trainer import protocol_stages as ps  # noqa: E402
from trainer.protocol_stages import ProtocolStageDrafts, transaction_composition, transaction_facts  # noqa: E402
from trainer.relation_candidates import ProcessRow, TransactionRow, TxBundle, build_result, parse_input  # noqa: E402

VECTORS = Path(__file__).resolve().parents[2] / "contracts" / "protocol-stage-vectors.json"
_ids = itertools.count(1)


def P(tx, pid, depend="NONE", adapter="DB.READER", channel="CH_A", *, retry=0, split="train"):
    number = next(_ids)
    return ProcessRow(f"obs-{number:06d}", f"exe-{number:06d}", 1, None, tx, pid, depend, adapter, retry,
                      {"status": "S"}, None, split, channel)


def T(tx, interface="IF_A", count="2", *, retry=0, execution="auto"):
    number = next(_ids)
    return TransactionRow(f"obs-{number:06d}", f"exe-{number:06d}" if execution == "auto" else execution, 1, None, tx,
                          interface, "S", retry, None, None, count)


def two(tx, *, second_adapter="DB.WRITER", extra=()):
    """IF_A_PR001(시작, DB.READER, CH_A) → IF_A_PR002(CH_B)."""
    return [P(tx, "IF_A_PR001"), P(tx, "IF_A_PR002", "IF_A_PR001", second_adapter, "CH_B"), *extra]


def bundle(tx, processes, transactions, reason=None):
    return TxBundle(tx, processes, transactions, [], reason)


def drafts(bundles, suffixes=sc.DEFAULT_AUXILIARY_SUFFIXES):
    acc = ProtocolStageDrafts(suffixes)
    for item in bundles:
        acc.add(item)
    return acc.result()


class SharedVectors(unittest.TestCase):
    """구성 만들기는 Detector와 같은 함수(detector.stage_composition) — Trainer 행 변환까지 포함해 같은 값인지."""

    def test_cases_forward_and_reversed(self):
        document = json.loads(VECTORS.read_text(encoding="utf-8"))
        self.assertEqual(document["draftReasonOrder"], list(ps.INTERFACE_REASONS))
        for case in document["cases"]:
            rows = [P("TX-V", process_id, depend, adapter, channel, retry=retry)
                    for process_id, depend, adapter, channel, retry in case["processes"]]
            if case["truncated"]:
                # Trainer는 행 수로 입력 상한을 정한다(200행 초과 = graph_truncated).
                rows = rows + [P("TX-V", f"FILL{n:03d}") for n in range(ps.MAX_PROCESS_ROWS + 1 - len(rows))]
            _, _, count = transaction_facts([T("TX-V", "IF_V", case["processCount"])])
            expected = case["expected"]
            for order in (rows, rows[::-1]):
                with self.subTest(case=case["name"], reversed=order is not rows):
                    composition = transaction_composition(order, count, case["auxiliarySuffixes"])
                    self.assertEqual((composition.reason, list(composition.auxiliary),
                                      [stage.process_id for stage in composition.stages], composition.key, count,
                                      sc.count_reason(composition, count)),
                                     (expected["reason"], expected["auxiliary"], expected["countedStages"],
                                      expected["compositionKey"], expected["processCountValue"],
                                      expected["draftReason"]))

    def test_retry_count_types_match_detector_text(self):
        # Trainer 재시도 번호는 DB 값(int·Decimal)이고 Detector는 `::text` 문자열이다 — 같은 묶음 판단이어야 한다.
        for retry in (1, Decimal("1"), Decimal("1.0")):
            with self.subTest(retry=repr(retry)):
                rows = [P("T1", "A", retry=retry), P("T1", "A", retry=Decimal("1"))]
                self.assertEqual(transaction_composition(rows, 1, ()).reason, "precedes_ambiguous")
        rows = [P("T1", "A", retry=0), P("T1", "A", retry=Decimal("1.0"))]
        self.assertIsNone(transaction_composition(rows, 1, ()).reason)


class TransactionFacts(unittest.TestCase):
    def test_interface_and_process_count(self):
        self.assertEqual(transaction_facts([]), (None, "no_transaction_row", None))
        self.assertEqual(transaction_facts([T("T1", " \\N ")]), (None, "interface_absent", None))
        self.assertEqual(transaction_facts([T("T1", count="2.0")]), ("IF_A", None, 2))
        self.assertEqual(transaction_facts([T("T1", count="2.5")]), ("IF_A", None, None))
        # 대표 행: 재시도 번호가 가장 큰 실행.
        self.assertEqual(transaction_facts([T("T1", count="3", retry=1), T("T1", count="2", retry=0)]),
                         ("IF_A", None, 3))
        # 모호: 인터페이스가 모두 같으면 그 값, PROCESS_COUNT는 모든 실행 값이 유효하고 같을 때만.
        tied = [T("T1", count="2", retry=1), T("T1", count="2.0", retry=1)]
        self.assertEqual(transaction_facts(tied), ("IF_A", None, 2))
        self.assertEqual(transaction_facts([T("T1", count="2", retry=1), T("T1", count=None, retry=1)]),
                         ("IF_A", None, None))
        self.assertEqual(transaction_facts([T("T1", count="2", retry=1), T("T1", "IF_B", retry=1)]),
                         (None, "transaction_row_ambiguous", None))


class Counting(unittest.TestCase):
    def test_complete_incomplete_and_reason_order(self):
        bundles = [bundle(f"TX-{n}", two(f"TX-{n}"), [T(f"TX-{n}")]) for n in range(3)]
        bundles += [
            bundle("TX-cut", [P("TX-cut", "IF_A_PR001")], [T("TX-cut")]),  # stages_incomplete
            bundle("TX-none", two("TX-none"), [T("TX-none", count=None)]),  # process_count_absent
            bundle("TX-more", two("TX-more"), [T("TX-more", count="1")]),  # process_count_mismatch
            bundle("TX-bad", [P("TX-bad", "IF_A_PR001", None)], [T("TX-bad")]),  # depend_process_id_missing
            bundle("TX-notx", two("TX-notx"), []),  # no_transaction_row
            bundle("TX-amb", two("TX-amb"), [T("TX-amb", retry=1), T("TX-amb", "IF_B", retry=1)]),
            bundle("TX-split", two("TX-split"), [T("TX-split")], "cross_split"),
            bundle(" ", two(" "), []),  # 거래 ID 없음: 행 수
            bundle("TX-empty", [], [T("TX-empty")]),  # train 행 없음: 세지 않음
        ]
        result = drafts(bundles)
        self.assertEqual(result["excludedReasons"], {
            "cross_split": 1, "no_transaction_row": 1, "transaction_row_ambiguous": 1,
            "depend_process_id_missing": 1, "process_count_absent": 1, "stages_incomplete": 1,
            "process_count_mismatch": 1})
        self.assertEqual(list(result["excludedReasons"]), [reason for reason in ps.REASON_ORDER
                                                          if reason in result["excludedReasons"]])
        self.assertEqual(result["transactionIdMissingRows"], 2)
        [interface] = result["interfaces"]
        self.assertEqual((interface["interfaceId"], interface["status"], interface["transactions"],
                          interface["completeTransactions"]), ("IF_A", "insufficient_evidence", 7, 3))
        self.assertEqual(interface["excludedReasons"], {"depend_process_id_missing": 1, "process_count_absent": 1,
                                                        "stages_incomplete": 1, "process_count_mismatch": 1})
        # 단계·조합은 완결 거래로만 센다.
        self.assertEqual(interface["stages"], [
            {"processId": "IF_A_PR001", "dependsOn": None, "adapterType": "DB.READER", "channelId": "CH_A",
             "transactions": 3},
            {"processId": "IF_A_PR002", "dependsOn": "IF_A_PR001", "adapterType": "DB.WRITER", "channelId": "CH_B",
             "transactions": 3}])
        self.assertEqual(interface["compositions"], [{"processIds": ["IF_A_PR001", "IF_A_PR002"], "transactions": 3,
                                                      "ratio": 1.0, "rare": False}])
        self.assertEqual((interface["distinctCompositions"], interface["omittedCompositions"], interface["omittedStages"]),
                         (1, {"compositions": 0, "transactions": 0}, 0))

    def test_auxiliary_and_suffix_input(self):
        stub = lambda tx: P(tx, "IF_A_PR002_STUB", "IF_A_PR002", "STUB", "CH_S")  # noqa: E731
        bundles = [bundle(f"TX-{n}", two(f"TX-{n}", extra=[stub(f"TX-{n}")]), [T(f"TX-{n}")]) for n in range(2)]
        # 전체 단계 수 = PROCESS_COUNT면 보조 후보도 보통 단계.
        bundles.append(bundle("TX-3", two("TX-3", extra=[stub("TX-3")]), [T("TX-3", count="3")]))
        [interface] = drafts(bundles)["interfaces"]
        self.assertEqual(interface["auxiliary"], {"transactions": 2, "processIds": ["IF_A_PR002_STUB"],
                                                  "omittedProcessIds": 0})
        self.assertEqual([(item["processIds"], item["transactions"]) for item in interface["compositions"]],
                         [(["IF_A_PR001", "IF_A_PR002"], 2), (["IF_A_PR001", "IF_A_PR002", "IF_A_PR002_STUB"], 1)])
        # 끝말을 비우면 보조 후보가 없다(셀 단계 3 > PROCESS_COUNT 2 → process_count_mismatch).
        result = drafts(bundles, suffixes=[])
        self.assertEqual((result["parameters"]["auxiliarySuffixes"], result["interfaces"][0]["completeTransactions"],
                          result["excludedReasons"]), ([], 1, {"process_count_mismatch": 2}))
        # parameters에는 입력 값을 그대로(정렬하지 않음) 싣는다.
        self.assertEqual(drafts([], suffixes=["_STUB", "_DEV", "_GW"])["parameters"]["auxiliarySuffixes"],
                         ["_STUB", "_DEV", "_GW"])

    def test_auxiliary_ids_capped(self):
        bundles = []
        for n in range(ps.MAX_AUXILIARY_PROCESS_IDS + 2):
            tx = f"TX-{n:03d}"
            bundles.append(bundle(tx, two(tx, extra=[P(tx, f"AUX{n:03d}_GW", "IF_A_PR001")]), [T(tx)]))
        auxiliary = drafts(bundles)["interfaces"][0]["auxiliary"]
        self.assertEqual((auxiliary["transactions"], len(auxiliary["processIds"]), auxiliary["omittedProcessIds"],
                          auxiliary["processIds"][0]), (66, 64, 2, "AUX000_GW"))

    def test_definition_variants(self):
        bundles = [bundle(f"TX-{n}", two(f"TX-{n}", second_adapter="DB.WRITER" if n < 3 else "DB.UPDATER"),
                          [T(f"TX-{n}")]) for n in range(5)]
        # 동률(2·2)이면 정의 키 코드 포인트 순 첫째(DB.A < DB.B).
        bundles += [bundle(f"TY-{n}", [P(f"TY-{n}", "IF_A_PR001", adapter="DB.B" if n % 2 else "DB.A")],
                           [T(f"TY-{n}", count="1")]) for n in range(4)]
        [interface] = drafts(bundles)["interfaces"]
        first, second = interface["stages"]
        self.assertEqual((first["processId"], first["transactions"], first["adapterType"]),
                         ("IF_A_PR001", 9, "DB.READER"))
        self.assertEqual([(item["adapterType"], item["transactions"]) for item in first["variants"]],
                         [("DB.READER", 5), ("DB.A", 2), ("DB.B", 2)])
        self.assertEqual((second["adapterType"], second["omittedVariants"],
                          [(item["adapterType"], item["transactions"]) for item in second["variants"]]),
                         ("DB.WRITER", 0, [("DB.WRITER", 3), ("DB.UPDATER", 2)]))
        self.assertNotIn("variants", drafts(bundles[:3])["interfaces"][0]["stages"][0])

    def test_variants_capped(self):
        bundles = [bundle(f"TX-{n:02d}", [P(f"TX-{n:02d}", "IF_A_PR001", adapter=f"A{n:02d}")], [T(f"TX-{n:02d}", count="1")])
                   for n in range(ps.MAX_VARIANTS + 3)]
        [stage] = drafts(bundles)["interfaces"][0]["stages"]
        self.assertEqual((len(stage["variants"]), stage["omittedVariants"], stage["adapterType"]), (16, 3, "A00"))

    def test_composition_sort_rare_cap_and_status(self):
        bundles = [bundle(f"TX-{n:03d}", two(f"TX-{n:03d}"), [T(f"TX-{n:03d}")]) for n in range(29)]
        bundles.append(bundle("TY-1", [P("TY-1", "IF_A_PR001-B")], [T("TY-1", count="1")]))
        [interface] = drafts(bundles)["interfaces"]
        self.assertEqual((interface["status"], interface["completeTransactions"]), ("draft", 30))
        self.assertEqual([(item["processIds"], item["transactions"], item["ratio"], item["rare"])
                          for item in interface["compositions"]],
                         [(["IF_A_PR001", "IF_A_PR002"], 29, round(29 / 30, 6), False),
                          (["IF_A_PR001-B"], 1, round(1 / 30, 6), False)])
        self.assertEqual(drafts(bundles[1:])["interfaces"][0]["status"], "insufficient_evidence")
        # 조합 정렬 키 함정: 거래 수가 같으면 "IF_A_PR001-B" 단독 조합이 "IF_A_PR001:IF_A_PR002"보다 앞(`-` < `:`).
        # 원소별 배열 비교면 ["IF_A_PR001", "IF_A_PR002"]가 앞이 된다.
        tied = drafts([bundles[0], bundles[-1]])["interfaces"][0]["compositions"]
        self.assertEqual([item["processIds"] for item in tied], [["IF_A_PR001-B"], ["IF_A_PR001", "IF_A_PR002"]])
        # 정확히 1%는 드묾 아님, 1% 미만은 드묾(정수 비교).
        many = [bundle(f"TZ-{n:03d}", two(f"TZ-{n:03d}"), [T(f"TZ-{n:03d}")]) for n in range(99)]
        edge = drafts(many + [bundle("TR", [P("TR", "IF_A_PR001")], [T("TR", count="1")])])["interfaces"][0]
        self.assertEqual([item["rare"] for item in edge["compositions"]], [False, False])
        rare = drafts(many + [bundle(f"TZ-{n}", two(f"TZ-{n}"), [T(f"TZ-{n}")]) for n in range(99, 101)] +
                      [bundle("TR", [P("TR", "IF_A_PR001")], [T("TR", count="1")])])["interfaces"][0]
        self.assertEqual([item["rare"] for item in rare["compositions"]], [False, True])

    def test_compositions_capped_at_64(self):
        bundles = []
        for n in range(ps.MAX_OUTPUT_COMPOSITIONS + 2):
            tx = f"TX-{n:03d}"
            rows = [P(tx, "S"), P(tx, f"N{n:03d}", "S")]
            bundles.append(bundle(tx, rows, [T(tx)]))
            if n == 0:
                bundles.append(bundle("TX-dup", [P("TX-dup", "S"), P("TX-dup", "N000", "S")], [T("TX-dup")]))
        [interface] = drafts(bundles)["interfaces"]
        self.assertEqual((len(interface["compositions"]), interface["distinctCompositions"],
                          interface["omittedCompositions"]), (64, 66, {"compositions": 2, "transactions": 2}))
        self.assertEqual(interface["compositions"][0], {"processIds": ["N000", "S"], "transactions": 2,
                                                        "ratio": round(2 / 67, 6), "rare": False})

    def test_interfaces_sorted_and_parameters(self):
        bundles = [bundle(f"T-{name}", two(f"T-{name}"), [T(f"T-{name}", name)]) for name in ("IF_B", "IF_A", "IF_Ａ")]
        result = drafts(bundles)
        self.assertEqual([item["interfaceId"] for item in result["interfaces"]], ["IF_A", "IF_B", "IF_Ａ"])
        parameters = result["parameters"]
        self.assertEqual({key: parameters[key] for key in (
            "minTransactions", "rarePercent", "maxStages", "maxProcessRows", "maxOutputStages", "maxVariants",
            "maxAuxiliaryProcessIds", "maxOutputCompositions")}, {
            "minTransactions": 30, "rarePercent": 1, "maxStages": 64, "maxProcessRows": 200, "maxOutputStages": 256,
            "maxVariants": 16, "maxAuxiliaryProcessIds": 64, "maxOutputCompositions": 64})
        self.assertEqual(parameters["reasonOrder"], list(ps.REASON_ORDER))
        self.assertEqual((result["version"], result["experimental"], result["split"]), (1, True, "train"))


class JobInput(unittest.TestCase):
    SNAPSHOT = "11111111-1111-4111-8111-111111111111"

    def test_protocol_options_validation(self):
        self.assertEqual(parse_input({"snapshotId": self.SNAPSHOT})["protocolOptions"],
                         {"auxiliarySuffixes": ["_STUB", "_DEV", "_GW"]})
        self.assertEqual(parse_input({"snapshotId": self.SNAPSHOT, "protocolOptions": {"auxiliarySuffixes": []}})
                         ["protocolOptions"], {"auxiliarySuffixes": []})
        for options in ({}, {"auxiliarySuffixes": ["_X"], "x": 1}, {"auxiliarySuffixes": ["_X", "_X"]},
                        {"auxiliarySuffixes": [""]}, {"auxiliarySuffixes": ["\\N"]}, {"auxiliarySuffixes": ["x" * 33]},
                        {"auxiliarySuffixes": [f"_{n}" for n in range(17)]}, {"auxiliarySuffixes": [1]},
                        {"auxiliarySuffixes": ["_\x00"]}, None, ["_X"]):
            with self.subTest(options=options):
                with self.assertRaisesRegex(ValueError, "^relation_input_invalid$"):
                    parse_input({"snapshotId": self.SNAPSHOT, "protocolOptions": options})

    def test_build_result_last_key_and_options(self):
        processes, transactions = [], []
        for index in range(31):
            tx = f"TX-{index:04d}"
            processes += two(tx, extra=[P(tx, "IF_A_PR003_GW", "IF_A_PR002", "GW", "CH_G")])
            transactions.append(T(tx))
        processes[-1] = P("TX-0030", "IF_A_PR003_GW", "IF_A_PR002", "GW", "CH_G", split="validation")
        loaded = {"sourceId": uuid.uuid4(), "selection": {}, "processes": processes, "transactions": transactions,
                  "messages": []}
        generated = datetime(2026, 12, 14, tzinfo=timezone.utc)
        parsed = parse_input({"snapshotId": str(uuid.uuid4()), "excludeProcessIds": ["IF_A_PR002"]})
        result = build_result(loaded, parsed, job_id="job-1", generated_at=generated)
        self.assertEqual(list(result)[-1], "protocolStageDrafts")
        self.assertNotIn("protocolPathDrafts", result)
        section = result["protocolStageDrafts"]
        self.assertEqual(section["excludedReasons"], {"cross_split": 1})
        [interface] = section["interfaces"]
        # excludeProcessIds(관계 후보 입력)는 초안에 적용하지 않는다 — PR002가 그대로 있다.
        self.assertEqual((interface["status"], interface["completeTransactions"],
                          [item["processId"] for item in interface["stages"]], interface["auxiliary"]["processIds"]),
                         ("draft", 30, ["IF_A_PR001", "IF_A_PR002"], ["IF_A_PR003_GW"]))
        no_suffix = parse_input({"snapshotId": str(uuid.uuid4()), "protocolOptions": {"auxiliarySuffixes": ["_STUB"]}})
        other = build_result(loaded, no_suffix, job_id="job-1", generated_at=generated)["protocolStageDrafts"]
        self.assertEqual((other["parameters"]["auxiliarySuffixes"], other["excludedReasons"]),
                         (["_STUB"], {"cross_split": 1, "process_count_mismatch": 30}))


if __name__ == "__main__":
    unittest.main()
