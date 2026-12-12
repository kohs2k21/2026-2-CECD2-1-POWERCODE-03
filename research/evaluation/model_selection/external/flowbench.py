"""FlowBench (Hugging Face `cshjin/poseidon`) -> row-frame unit sets, one per workflow.

The Hugging Face copy stores each job as one sentence ('wms delay is 5.0 queue delay is 1.0 runtime is 265.0 ...') plus a
0/1 label, split into train / validation / test parquet files per workflow (`<folder>/<workflow>/<split>-*.parquet`).
There is no run id, job type or time column, so only the row frame exists here: no windows, no events, no grouped
daily budget, and the published split is used (plan 4 wanted a run-level split; not possible with this copy).

Mapping (`external_protocol.json` datasets.flowbench): label 1 = resource-limit injection -> design type
feature_mismatch (in scope), label 0 = normal. Inputs: the six numeric columns, NaN -> training median, centered by the
training median (one group = the workflow; the same centering as row input A), RobustScaler inside each model.
"""
from __future__ import annotations

import hashlib
import re
from pathlib import Path
from typing import Mapping, Sequence

import numpy as np
import pandas as pd

from . import common

SEGMENTS = ("train", "tune", "eval")


def _pattern(column: str) -> re.Pattern:
    words = column.split("_")
    # 'stage_in_delay' is written 'stage in delay' (or with underscores in other copies); the value is the next token
    return re.compile(r"(?:^|\s)" + r"[\s_]".join(map(re.escape, words)) + r"\s+is\s+(\S+)")


def parse_text(texts: pd.Series, columns: Sequence[str]) -> pd.DataFrame:
    """Sentences -> numeric columns ('nan' and missing fields -> NaN)."""
    text = texts.astype("object").fillna("")
    out = {}
    for column in columns:
        extracted = text.str.extract(_pattern(column), expand=False)
        out[column] = pd.to_numeric(extracted, errors="coerce")
    return pd.DataFrame(out, index=texts.index)


def split_files(folder: Path, workflow: str, split: str) -> list[Path]:
    return sorted((Path(folder) / workflow).glob(f"{split}-*.parquet"))


def read_workflow(folder: Path, workflow: str, xp: Mapping) -> dict[str, pd.DataFrame]:
    """{train|tune|eval: frame with the numeric columns + label} from the published splits."""
    settings = xp["datasets"]["flowbench"]
    out = {}
    for segment in SEGMENTS:
        files = split_files(folder, workflow, settings["splits"][segment])
        if not files:
            raise FileNotFoundError(f"flowbench_split_missing:{workflow}/{settings['splits'][segment]}")
        raw = pd.concat([pd.read_parquet(f, columns=["text", "label"]) for f in files], ignore_index=True)
        frame = parse_text(raw["text"], settings["columns"])
        frame["label"] = pd.to_numeric(raw["label"], errors="coerce").astype("Int64")
        out[segment] = frame
    return out


def identity(folder: Path, workflow: str, xp: Mapping) -> dict:
    """Cheap data identity of one workflow: file names and sizes (resume refuses other data)."""
    settings = xp["datasets"]["flowbench"]
    files = [f for s in SEGMENTS for f in split_files(folder, workflow, settings["splits"][s])]
    text = "|".join(f"{f.parent.name}/{f.name}:{f.stat().st_size}" for f in files)
    return {"files": len(files), "sha256": hashlib.sha256(text.encode()).hexdigest()}


def _segment(frame: pd.DataFrame, workflow: str, medians: pd.Series, columns: Sequence[str], elapsed: str,
             labels: Mapping, offset: int) -> common.Segment:
    values = frame[list(columns)].astype("float64")
    filled = values.fillna(medians)
    centered = (filled - medians).to_numpy(dtype="float64")
    label_value = frame["label"].astype("float64").to_numpy()
    classes = [labels.get(str(int(v)), {}).get("class", common.UNMAPPED) if np.isfinite(v) else common.UNMAPPED
               for v in label_value]
    names = [labels.get(str(int(v)), {}).get("name", common.NORMAL) if np.isfinite(v) else "missing" for v in label_value]
    classes = np.asarray(classes, dtype=object)
    n = len(frame)
    table = pd.DataFrame({"adapter": workflow, "process": workflow, "tick": np.full(n, -1, dtype=np.int64),
                          "uid": np.arange(offset, offset + n, dtype=np.int64),
                          "label": (classes == common.IN_SCOPE).astype(np.int8),
                          "excluded": np.isin(classes, [common.OUT_OF_SCOPE, common.UNMAPPED]),
                          "category": names})
    meta = table[["adapter", "process", "tick", "uid"]].assign(end_bin=-1,
                                                               elapsed_raw=values[elapsed].to_numpy(dtype="float64"),
                                                               status="S")
    return common.Segment({"row": centered}, table, meta)


def build_set(folder: Path, workflow: str, xp: Mapping, train_scope: str = common.MAIN_SCOPE) -> common.ExternalSet:
    """Row units of one workflow. The centering medians (and NaN fill) come from the training rows the scope fits:
    label-0 rows (`normal_only`) or every row (`unlabeled_all`)."""
    settings = xp["datasets"]["flowbench"]
    columns, elapsed = settings["columns"], settings["elapsedColumn"]
    frames = read_workflow(folder, workflow, xp)
    fit_rows = frames["train"]
    if train_scope == "normal_only":
        fit_rows = fit_rows[fit_rows["label"].astype("float64") == 0]
    medians = fit_rows[list(columns)].astype("float64").median()
    medians = medians.fillna(0.0)  # a column with no value at all in training
    segments, offset = {}, 0
    for segment in SEGMENTS:
        segments[segment] = _segment(frames[segment], workflow, medians, columns, elapsed, settings["labels"], offset)
        offset += len(frames[segment])
    info = {"workflow": workflow, "split": dict(settings["splits"]),
            "rows": {s: int(len(frames[s])) for s in SEGMENTS},
            "labelShare": {s: float(frames[s]["label"].astype("float64").mean()) for s in SEGMENTS},
            "missingValues": {s: int(frames[s][list(columns)].isna().sum().sum()) for s in SEGMENTS},
            "trainScope": train_scope, "trainRowsFit": int(len(fit_rows))}
    return common.ExternalSet("flowbench", workflow, "row", segments["train"], segments["tune"], segments["eval"],
                              {s: None for s in SEGMENTS}, 0, {}, identity(folder, workflow, xp), info,
                              train_scope=train_scope)


def workflows(folder: Path, xp: Mapping, wanted: Sequence[str] | None = None) -> list[str]:
    """Configured workflows that have all three split files under `folder` (and in `wanted` when given)."""
    settings = xp["datasets"]["flowbench"]
    out = []
    for name in settings["workflows"]:
        if wanted and name not in wanted:
            continue
        if all(split_files(folder, name, settings["splits"][s]) for s in SEGMENTS):
            out.append(name)
    return out


def rq3_sample(folder: Path, names: Sequence[str], xp: Mapping) -> dict:
    """RQ3 delay sample (feature_mismatch): evaluation-split runtime of label-1 jobs and of label-0 jobs, each divided by
    the workflow's TRAINING normal median runtime (workflows pooled after that). Labels are used here: RQ3 compares
    anomaly distributions, it fits nothing."""
    settings = xp["datasets"]["flowbench"]
    elapsed = settings["elapsedColumn"]
    anomaly, normal, used = [], [], []
    for name in names:
        frames = read_workflow(folder, name, xp)
        train = frames["train"]
        base = float(train.loc[train["label"] == 0, elapsed].median())
        if not np.isfinite(base) or base <= 0:
            continue
        test = frames["eval"]
        anomaly.append(test.loc[test["label"] == 1, elapsed].dropna().to_numpy(dtype="float64") / base)
        normal.append(test.loc[test["label"] == 0, elapsed].dropna().to_numpy(dtype="float64") / base)
        used.append(name)
    return {"feature_mismatch": {"anomaly": np.concatenate(anomaly) if anomaly else np.zeros(0),
                                 "normal": np.concatenate(normal) if normal else np.zeros(0),
                                 "info": {"source": "flowbench", "statistic": f"{elapsed} / workflow training normal median",
                                          "workflows": used}}}
