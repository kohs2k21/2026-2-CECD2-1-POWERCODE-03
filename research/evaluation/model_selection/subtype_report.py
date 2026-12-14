"""Sub-type table (protocol validity.subTypes) from one or more validity.json files of ONE segment: tuning (the
verdict), or evaluation (the re-check: recheck_pass statuses and the shape checks run there, G7 / AB / GR; FM is
tuning-only). Files of different segments are refused (SegmentMixError): a tuning and an evaluation result of the same
cell must not overwrite each other.

Usage: python -m research.evaluation.model_selection.subtype_report <validity.json> [<validity.json> ...] [--csv out.csv]
       [--cells-csv cells.csv]
`--cells-csv`: one row per cell (strength points merged): counted or a reference cell, and for a reference cell one
line on why it is not used for the verdict (user 2026-12-12: cells that fail or are not counted stay visible as
reference cells, never removed). Built from the result files and the protocol only; the verdicts are unchanged.
A later run of a cell wins (files ordered by createdAt, else file time; argument order does not matter). Warns
(SubtypeMergeWarning) when a file has no createdAt (its file time is used) and when the files carry different protocol
versions (results judged by different rules are being mixed). The `sources` column says which file each cell's
points came from. Report only (validity.subtype_summary).
"""
from __future__ import annotations

import argparse
import json
import warnings
from pathlib import Path
from typing import Sequence

import pandas as pd

from . import _paths, validity


class SubtypeMergeWarning(UserWarning):
    """A merge of validity files that may mix runs: no createdAt, or different protocol versions."""


class SegmentMixError(ValueError):
    """Validity files of different segments (tune and eval) were given to one table."""


def ordered(paths: Sequence[Path]) -> list[tuple[str, dict]]:
    """(label, body) oldest first, so a later run of a cell wins whatever order the files are given in: by `createdAt`
    (written by validity since the sub-type table) and, for a file without it, by the file's modification time (with a
    warning). Ties keep the given order. Warns when the files' protocol versions differ."""
    items = []
    for index, path in enumerate(paths):
        body = json.loads(Path(path).read_text(encoding="utf-8"))
        made = body.get("createdAt")
        if not made:
            warnings.warn(f"{path}: no createdAt, ordered by its file time", SubtypeMergeWarning, stacklevel=2)
        when = pd.Timestamp(made).timestamp() if made else Path(path).stat().st_mtime
        items.append((when, index, str(path), body))
    segments = sorted({str(body.get("segment")) for _, _, _, body in items})
    if len(segments) > 1:
        raise SegmentMixError(f"validity files of different segments ({', '.join(segments)}): one table per segment "
                              "('None' = an older file without a segment field: give it alone or with files of its "
                              "own segment after checking which segment it is)")
    versions: dict[str, list[str]] = {}
    for _, _, label, body in items:
        versions.setdefault(str(body.get("protocolVersion")), []).append(label)
    if len(versions) > 1:
        detail = "; ".join(f"{version}: {', '.join(labels)}" for version, labels in sorted(versions.items()))
        warnings.warn(f"protocol versions differ (results judged by different rules are mixed): {detail}",
                      SubtypeMergeWarning, stacklevel=2)
    return [(label, body) for _, _, label, body in sorted(items, key=lambda item: (item[0], item[1]))]


def merged_with_sources(items: Sequence[tuple[str, dict]]) -> tuple[dict, dict]:
    """Cells of the bodies (later wins per cell id) and, per cell id, the file its result came from."""
    cells, source = {}, {}
    for label, body in items:
        for cell_id, cell in body["cells"].items():
            cells[cell_id] = cell
            source[cell_id] = label
    return cells, source


def table(paths: Sequence[Path]) -> pd.DataFrame:
    items = ordered(paths)
    cells, source = merged_with_sources(items)
    summary = validity.subtype_summary(cells, _paths.load_protocol())
    if items and items[0][1].get("segment") == "eval":  # one segment per table (`ordered`): the evaluation words
        summary = validity.eval_subtype_words(summary)
    files_of: dict[str, list[str]] = {}
    for cell_id, label in source.items():
        names = files_of.setdefault(validity.subtype_cell_name(cell_id), [])
        if label not in names:
            names.append(label)
    rows = []
    for key, value in summary.items():
        names = sorted(value["attempts"])
        rows.append({"subType": key, "category": value["category"], "name": value["name"],
                     "verdict": value["verdict"], "words": value["words"],
                     "passingPublic": "; ".join(value["passingPublic"]),
                     "passingCustom": "; ".join(value["passingCustom"]),
                     "passingWithoutShapeCheck": "; ".join(value["passingWithoutShapeCheck"]),
                     "passingReferenceOnly": "; ".join(value["passingReferenceOnly"]),
                     "passingByConstruction": "; ".join(value["passingByConstruction"]),
                     "passingByDefinition": "; ".join(value.get("passingByDefinition", [])),
                     "passingFitUnconfirmed": "; ".join(f"{n}: {t}" for n, t in value.get("passingFitUnconfirmed", {}).items()),
                     "notPassing": "; ".join(value["notPassing"]),
                     # result-file role differs from the protocol role (the protocol role was used)
                     "roleChanged": "; ".join(f"{n}: {r[0]} -> {r[1]}" for n, r in value.get("roleChanged", {}).items()),
                     "attempts": "; ".join(f"{n}=attempt {a}" for n, a in value["attempts"].items()),
                     # which result file each cell's points came from (a cell can draw points from several files)
                     "sources": "; ".join(f"{n} <- {', '.join(files_of.get(n, []))}" for n in names)})
    return pd.DataFrame(rows)


POINT_LETTER = {"hard": "H", "medium": "M", "easy": "E", "single": "하나", "half": "절반"}


def _num(value) -> str:
    if value is None:
        return "?"
    if isinstance(value, bool):
        return "통과" if value else "미통과"
    return f"{float(value):.3g}"


def check_value(name: str, check: dict) -> str:
    """The number a reader needs for one check (the value its line is drawn on)."""
    if name == "G7":
        if check.get("applies") is False:
            return "없음(행 칸)"
        for key in ("realizedOverTargetMedian", "zeroMinuteShare", "medianShare"):
            if key in check:
                return _num(check[key])
        if "spearmanEventMedian" in check:
            return f"순위상관 {_num(check['spearmanEventMedian'])}·끝 배수 {_num(check.get('endRatioEventMedian'))}"
        return check.get("reason") or _num(check.get("pass"))
    if name == "FM":
        # row FM: values per pair (the first is the judged pair); window FM: values at the top level
        pairs = check.get("pairs") or {}
        src = next(iter(pairs.values())) if pairs else check
        text = f"관계 밖 {_num(src.get('relationOutShare'))}"
        if check.get("rankCorrelationWeaker") is False:
            # FM also needs the rank correlation to weaken: a share above the line can still fail on it
            text += (f"(순위 상관이 약해지지 않음: 주입 {_num(src.get('spearmanInjected'))}·"
                     f"정상 {_num(src.get('spearmanNormal'))})")
        return text
    if name == "GR":
        landing = check.get("landing") or {}
        if landing.get("pass") is False or (landing.get("recorded") is False and check.get("pass") is False):
            # a window cell: the interval values and the landing minutes are judged apart
            return (f"구간 {_num(check.get('inRangeShare'))}·떨어지는 분 {_num(landing.get('inRangeShare'))}"
                    if landing.get("inRangeShare") is not None else f"{_num(check.get('inRangeShare'))}(떨어지는 분 기록 없음)")
        return _num(check.get("inRangeShare"))
    if name == "AB":
        return f"도달 {_num(check.get('reachShare'))}·변화 {_num(check.get('earlyShareEventMedian'))}"
    if name == "G3":
        return f"{check.get('events', '?')}/{check.get('planned', '?')}"
    if name == "G5":
        return f"AUC {_num(check.get('singleValueAuc'))}"
    if name == "G2":
        return f"불가능 {check.get('impossibleTotal', '?')}·버림 {_num(check.get('discardShare'))}"
    return _num(check.get("pass"))


def _shape_names(sub: str, frame: str | None) -> tuple[str, ...]:
    if sub in validity.PATH_SUBTYPES:
        return ("G7", "GR")
    if sub in validity.RANGE_SUBTYPES:
        return ("FM", "GR")
    return ("G7", "AB") if sub in validity.ABRUPT_SUBTYPES else ("G7",)


def cell_table(paths: Sequence[Path]) -> pd.DataFrame:
    """One row per cell (points merged): sub-type, generator, protocol role, counted (the cell is one of the sub-type's
    passing cells in `validity.subtype_summary`) or reference, and why a reference cell is not used for the verdict.
    Reasons, in order: sub-type excluded (protocol), fit to the definition not shown (definitionFitText), G7 1 by
    construction (shapeCheckByConstruction), reference role, then per judged point the blocking checks that failed
    (with values) or, for a point whose status passes, the shape check that did not run or pass. Report only."""
    protocol = _paths.load_protocol()
    cells, _ = merged_with_sources(ordered(paths))
    summary = validity.subtype_summary(cells, protocol)
    types = protocol["validity"]["subTypes"]["types"]
    entries = {(e["generator"], e["type"]): e for e in protocol["injection"]["cells"]}
    groups: dict[str, list] = {}
    for cell_id, cell in cells.items():
        entry = entries.get((cell.get("generator"), cell.get("type"))) or {}
        sub = cell.get("subType") or entry.get("subType")
        if not sub or cell.get("pointKind") == "reference":
            continue
        groups.setdefault(validity.subtype_cell_name(cell_id), []).append((cell_id, {**cell, "subType": sub}, entry))
    rows = []
    for name, items in sorted(groups.items(), key=lambda kv: (kv[1][0][1]["subType"], kv[0])):
        sub = items[0][1]["subType"]
        entry = items[0][2]
        role = validity.subtype_cell_role(items[0][1], protocol)
        value = summary.get(sub, {})
        counted = (value.get("verdict") != validity.EXCLUDED
                   and name in set(value.get("passingPublic", [])) | set(value.get("passingCustom", [])))
        reasons = []
        if not counted:
            if types.get(sub, {}).get("excluded"):
                reasons.append("세부 유형 대상에서 제외(사용자 12/12)")
            if entry.get("definitionFitUnconfirmed"):
                reasons.append("정의 적합 미확인(protocol 문구는 definitionFitText 열)")
            if entry.get("shapeCheckByConstruction") and not entry.get("byConstructionCounted"):
                reasons.append("G7 구성상 1(크기 맞춤), 실현 확인만")
            if role == "reference" and not entry.get("definitionFitUnconfirmed"):
                reasons.append("참고 역할(protocol 역할 reference)")
            per_point = []
            for cell_id, cell, _ in sorted(items, key=lambda item: item[0]):
                point = POINT_LETTER.get(cell.get("point") or cell_id.split("/")[2], cell.get("point") or "")
                checks = cell.get("checks") or {}
                failed = [n for n in cell.get("blockingFailed") or []]
                if failed:
                    per_point.append(f"{point}: " + ", ".join(f"{n} {check_value(n, checks.get(n) or {})}" for n in failed))
                    continue
                if not validity._cell_passes(cell):
                    per_point.append(f"{point}: 상태 {cell.get('status')}")
                    continue
                missing = [n for n in _shape_names(sub, cell.get("frame") or entry.get("frame"))
                           if (checks.get(n) or {}).get("pass") is not True]
                if missing:
                    per_point.append(f"{point}: 모양 검사 " + ", ".join(
                        f"{n} {check_value(n, checks[n]) if n in checks else '없음'}" for n in missing))
            if per_point:
                reasons.append("; ".join(per_point))
            if not reasons:
                reasons.append("통과했지만 세는 칸 목록에 없음(같은 세부 유형의 다른 판정 규칙, 세부 유형 표 참고)")
        rows.append({"subType": sub, "cell": name, "generator": items[0][1].get("generator"), "role": role,
                     "use": "셈" if counted else "참고 칸", "reasonNotUsed": " / ".join(reasons),
                     "definitionFitText": entry.get("definitionFitText", "") if entry.get("definitionFitUnconfirmed") else "",
                     "points": ", ".join(sorted(POINT_LETTER.get(c.get("point"), c.get("point") or "?") + "=" + str(
                         c.get("status")) for _, c, _ in items))})
    return pd.DataFrame(rows)


def main(argv: Sequence[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("files", type=Path, nargs="+")
    parser.add_argument("--csv", type=Path)
    parser.add_argument("--cells-csv", type=Path, help="per-cell table: counted or reference cell, and why not used")
    args = parser.parse_args(argv)
    warnings.simplefilter("always", SubtypeMergeWarning)
    out = table(args.files)
    if args.csv:
        out.to_csv(args.csv, index=False, encoding="utf-8-sig")
    print(out.to_string(index=False))
    if args.cells_csv:
        cell_table(args.files).to_csv(args.cells_csv, index=False, encoding="utf-8-sig")


if __name__ == "__main__":
    main()
