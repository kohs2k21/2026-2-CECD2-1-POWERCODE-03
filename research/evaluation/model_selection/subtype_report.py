"""Sub-type table (protocol validity.subTypes) from one or more TUNING validity.json files.

Usage: python -m research.evaluation.model_selection.subtype_report <validity.json> [<validity.json> ...] [--csv out.csv]
A later run of a cell wins (files ordered by createdAt, else file time; argument order does not matter). Report only (validity.subtype_summary).
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Sequence

import pandas as pd

from . import _paths, validity


def ordered(paths: Sequence[Path]) -> list[dict]:
    """The bodies oldest first, so a later run of a cell wins whatever order the files are given in: by `createdAt`
    (written by validity since the sub-type table) and, for a file without it, by the file's modification time. Ties
    keep the given order."""
    items = []
    for index, path in enumerate(paths):
        body = json.loads(Path(path).read_text(encoding="utf-8"))
        made = body.get("createdAt")
        when = pd.Timestamp(made).timestamp() if made else Path(path).stat().st_mtime
        items.append((when, index, body))
    return [body for _, _, body in sorted(items, key=lambda item: (item[0], item[1]))]


def table(paths: Sequence[Path]) -> pd.DataFrame:
    bodies = ordered(paths)
    summary = validity.subtype_summary(validity.merge_subtype_cells(*bodies), _paths.load_protocol())
    return pd.DataFrame([{"subType": key, "category": value["category"], "name": value["name"],
                          "verdict": value["verdict"], "words": value["words"],
                          "passingPublic": "; ".join(value["passingPublic"]),
                          "passingCustom": "; ".join(value["passingCustom"]),
                          "passingWithoutShapeCheck": "; ".join(value["passingWithoutShapeCheck"]),
                          "passingReferenceOnly": "; ".join(value["passingReferenceOnly"]),
                          "passingByConstruction": "; ".join(value["passingByConstruction"]),
                          "notPassing": "; ".join(value["notPassing"]),
                          "attempts": "; ".join(f"{n}=attempt {a}" for n, a in value["attempts"].items())}
                         for key, value in summary.items()])


def main(argv: Sequence[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("files", type=Path, nargs="+")
    parser.add_argument("--csv", type=Path)
    args = parser.parse_args(argv)
    out = table(args.files)
    if args.csv:
        out.to_csv(args.csv, index=False, encoding="utf-8-sig")
    print(out.to_string(index=False))


if __name__ == "__main__":
    main()
