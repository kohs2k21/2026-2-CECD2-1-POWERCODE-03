"""Sub-type table (protocol validity.subTypes) from one or more TUNING validity.json files.

Usage: python -m research.evaluation.model_selection.subtype_report <validity.json> [<validity.json> ...] [--csv out.csv]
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
    cells, source = merged_with_sources(ordered(paths))
    summary = validity.subtype_summary(cells, _paths.load_protocol())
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


def main(argv: Sequence[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("files", type=Path, nargs="+")
    parser.add_argument("--csv", type=Path)
    args = parser.parse_args(argv)
    warnings.simplefilter("always", SubtypeMergeWarning)
    out = table(args.files)
    if args.csv:
        out.to_csv(args.csv, index=False, encoding="utf-8-sig")
    print(out.to_string(index=False))


if __name__ == "__main__":
    main()
