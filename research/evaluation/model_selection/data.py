"""PROCESS/TRANSACTION CSV reading, date-list splits and row inputs A (and B helpers).

- Columns are normalized with the alias table of `process_anomaly_pipeline.data` (same rule as its `prepare()`);
  times are parsed with an explicit ISO format instead of `format="mixed"` for speed. RESPONSE_MESSAGE is never read.
- Times without offset are source-local calendar values (KST assumed, same as server `parse_source_time`).
- Input A = the six production fields (`server/contracts/ml-feature-fields.json`) with optional
  `group_centered` by adapter_type, computed vectorised; `tests/test_data_windows.py` checks it against `server/worker/feature_fit`.
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Iterable, Mapping, Sequence

import numpy as np
import pandas as pd

from . import _paths

_paths.ensure()
from process_anomaly_pipeline.data import _ALIASES, _NULL_WORDS  # noqa: E402  (same alias/null rule as prepare())

PROCESS_SOURCE_COLUMNS = ("TRANSACTION_ID", "PROCESS_ID", "DEPEND_PROCESS_ID", "PROCESS_HUB_ID", "ADAPTER_TYPE",
                          "CHANNEL_ID", "STATUS", "START_TIME", "END_TIME", "SUCCESS_COUNT", "ERROR_COUNT",
                          "TOTAL_COUNT", "RETRY_COUNT")
TRANSACTION_SOURCE_COLUMNS = ("TRANSACTION_ID", "INTERFACE_ID", "PROCESS_HUB_ID", "PROCESS_COUNT", "STATUS",
                              "START_TIME", "END_TIME", "PROCESS_TIME", "RETRY_COUNT")
FORBIDDEN_COLUMNS = frozenset({"RESPONSE_MESSAGE"})
TEXT_COLUMNS = ("transactionId", "processId", "dependProcessId", "processHubId", "adapterType", "channelId", "status",
                "interfaceId")
COUNT_COLUMNS = ("successCount", "errorCount", "totalCount", "retryCount", "processCount", "PROCESS_TIME")
ROW_FEATURES_A = ("total_count", "success_count", "error_count", "retry_count", "elapsed_ms", "error_ratio")
ROW_FEATURES_B_ADD = ("elapsed_key_centered", "predecessor_gap_ms", "no_predecessor")
ROW_FEATURES_BX_ADD = ("tx_start_offset_ms", "pred_elapsed_ratio")  # Feature Mismatch main cell only (protocol Bx)
ROW_KINDS = ("A", "B", "Bx")
TX_KEY = ["transactionId", "processHubId", "retryCount"]
SEGMENTS = ("train", "tune", "eval", "excluded")


def _normalize_name(name: str) -> str:
    return _ALIASES.get(re.sub(r"[^a-z0-9]", "", str(name).lower()), str(name))


def _parse_time(series: pd.Series) -> pd.Series:
    text = series.astype("string").str.strip()
    absent = text.isna() | text.str.lower().isin(_NULL_WORDS)
    return pd.to_datetime(text.where(~absent), format="ISO8601", errors="coerce")


def _clean(frame: pd.DataFrame) -> pd.DataFrame:
    frame = frame.rename(columns=_normalize_name)
    for column in frame.columns:
        if column in ("startTime", "endTime"):
            frame[column] = _parse_time(frame[column])
        elif column in COUNT_COLUMNS:
            frame[column] = pd.to_numeric(frame[column], errors="coerce").astype("float64")
        elif column in TEXT_COLUMNS:
            text = frame[column].astype("string").str.strip()
            frame[column] = text.mask(text.str.lower().isin(_NULL_WORDS))
    return frame


def read_csv(path: str | Path, columns: Sequence[str], *, days: Iterable[str] | None = None,
             chunksize: int = 500_000) -> pd.DataFrame:
    """Read only `columns` (never RESPONSE_MESSAGE), chunked. `days` = KST dates 'YYYY-MM-DD' of START_TIME to keep."""
    if FORBIDDEN_COLUMNS & set(columns):
        raise ValueError("forbidden_column_requested")
    keep_days = set(days) if days is not None else None
    parts = []
    for chunk in pd.read_csv(path, usecols=list(columns), dtype="string", chunksize=chunksize, keep_default_na=False):
        if keep_days is not None:
            chunk = chunk[chunk["START_TIME"].str.slice(0, 10).isin(keep_days)]
        parts.append(_clean(chunk))  # index = 0-based data row number in the file (kept across chunks)
    frame = pd.concat(parts, ignore_index=False)
    frame.index.name = "source_row"
    for column in ("adapterType", "status", "processId", "dependProcessId", "processHubId", "channelId", "interfaceId"):
        if column in frame:
            frame[column] = frame[column].astype("category")
    return frame


def read_process(path: str | Path, *, days: Iterable[str] | None = None) -> pd.DataFrame:
    frame = read_csv(path, PROCESS_SOURCE_COLUMNS, days=days)
    frame["elapsed_ms"] = (frame["endTime"] - frame["startTime"]).dt.total_seconds() * 1000
    frame["day"] = frame["startTime"].dt.strftime("%Y-%m-%d")
    return frame


def read_transaction(path: str | Path, *, days: Iterable[str] | None = None) -> pd.DataFrame:
    return read_csv(path, TRANSACTION_SOURCE_COLUMNS, days=days)


# the transaction-failure hard rule's input (`fixed_rules`): the response code is read as the raw text (no trim, no
# null words), the way the server receives it. Its values never leave memory: only the rule's true / false result is kept.
TRANSACTION_RULE_COLUMNS = ("TRANSACTION_ID", "STATUS", "RETRY_COUNT", "START_TIME", "RESPONSE_CODE")


def read_transaction_rule_input(path: str | Path, *, days: Iterable[str] | None = None) -> pd.DataFrame:
    """TRANSACTION rows for the transaction-failure rule: transactionId, status (raw text), retryCount, startTime and
    RESPONSE_CODE (raw text). RESPONSE_MESSAGE stays forbidden (`read_csv`)."""
    frame = read_csv(path, TRANSACTION_RULE_COLUMNS, days=days)
    if "RESPONSE_CODE" not in frame:  # an alias of the response code column: keep one fixed name
        named = [c for c in frame.columns if c.lower().replace("_", "") == "responsecode"]
        frame = frame.rename(columns={named[0]: "RESPONSE_CODE"}) if named else frame
    frame["status"] = frame["status"].astype("object")
    return frame


# ---------- splits ----------

def validate_split(split: Mapping[str, Sequence[str]]) -> dict[str, list[str]]:
    """Split = {train, tune, eval, excluded}: lists of 'YYYY-MM-DD'. A date may appear in one segment only."""
    seen: dict[str, str] = {}
    result = {}
    for name in SEGMENTS:
        values = list(split.get(name, []))
        for day in values:
            if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", day):
                raise ValueError(f"invalid_split_date:{day}")
            if day in seen:
                raise ValueError(f"split_date_in_two_segments:{day}")
            seen[day] = name
        result[name] = values
    if not result["train"] or not result["eval"]:
        raise ValueError("split_requires_train_and_eval")
    return result


def assign_segments(frame: pd.DataFrame, split: Mapping[str, Sequence[str]]) -> pd.Series:
    """Segment per row by START_TIME date: train/tune/eval/excluded, other dates = 'unused', no START = 'no_start'."""
    split = validate_split(split)
    lookup = {day: name for name in SEGMENTS for day in split[name]}
    segment = frame["day"].map(lookup).astype("object")
    segment = segment.where(segment.notna(), "unused")
    segment[frame["startTime"].isna()] = "no_start"
    return segment.astype("category")


# ---------- row input A ----------

def raw_features_a(frame: pd.DataFrame) -> pd.DataFrame:
    """Six production fields per row (server `ml-feature-fields.json`): counts as-is, elapsed = END-START ms
    (negative kept, missing when a time is missing), error_ratio = error/total (missing when total is 0 or missing)."""
    total = frame["totalCount"]
    ratio = frame["errorCount"] / total.where(total != 0)
    return pd.DataFrame({"total_count": frame["totalCount"], "success_count": frame["successCount"],
                         "error_count": frame["errorCount"], "retry_count": frame["retryCount"],
                         "elapsed_ms": frame["elapsed_ms"], "error_ratio": ratio}, index=frame.index)


def fit_group_medians(raw: pd.DataFrame, groups: pd.Series, columns: Sequence[str]) -> dict[str, dict[str, float]]:
    """Train-only adapter_type medians per column (rows with a missing value of that column are skipped, like feature_fit)."""
    medians = {}
    for column in columns:
        values = raw[column]
        valid = values.notna() & np.isfinite(values) & groups.notna()
        medians[column] = values[valid].groupby(groups[valid].astype("object")).median().to_dict()
    return medians


def apply_group_centering(raw: pd.DataFrame, groups: pd.Series, medians: Mapping[str, Mapping[str, float]]) -> pd.DataFrame:
    """value - train median of its adapter_type; unseen adapter -> missing (server `feature_fit.transform`)."""
    out = raw.copy()
    keys = groups.astype("object")
    for column, table in medians.items():
        reference = keys.map(table).astype("float64")
        out[column] = raw[column] - reference
    return out


def input_a(frame: pd.DataFrame, train_mask: pd.Series, centered: Sequence[str] = ROW_FEATURES_A) -> tuple[pd.DataFrame, dict]:
    """Input A matrix (rows with any missing value dropped, as the server skips them) and the fit state."""
    return row_inputs(frame, fit_row_inputs(frame, train_mask, centered), "A")


def fit_row_inputs(frame: pd.DataFrame, train_mask: pd.Series, centered: Sequence[str] = ROW_FEATURES_A) -> dict:
    """Training-only state for inputs A and B: adapter medians per A column, (adapter, process) and adapter medians of
    elapsed. Fit once on the training segment and apply unchanged to tuning/evaluation frames (`row_inputs`)."""
    raw = raw_features_a(frame[train_mask])
    groups = frame.loc[train_mask, "adapterType"]
    elapsed = frame.loc[train_mask, "elapsed_ms"]
    valid = elapsed.notna()
    adapters = frame.loc[train_mask, "adapterType"].astype("object")[valid]
    processes = frame.loc[train_mask, "processId"].astype("object")[valid]
    key_median = elapsed[valid].groupby([adapters, processes]).median()
    return {"centered": list(centered), "groupMedians": fit_group_medians(raw, groups, centered),
            "keyElapsedMedian": {(a, p): float(v) for (a, p), v in key_median.items()},
            "adapterElapsedMedian": elapsed[valid].groupby(adapters).median().astype("float64").to_dict()}


def _key_centered(frame: pd.DataFrame, state: Mapping) -> tuple[pd.Series, dict]:
    keys = list(zip(frame["adapterType"].astype("object"), frame["processId"].astype("object")))
    table = state["keyElapsedMedian"]
    reference = pd.Series([table.get(k, np.nan) for k in keys], index=frame.index, dtype="float64")
    fallback = frame["adapterType"].astype("object").map(state["adapterElapsedMedian"]).astype("float64")
    used_fallback = reference.isna() & fallback.notna()
    reference = reference.fillna(fallback)
    return frame["elapsed_ms"] - reference, {"keys": int(len(table)), "fallbackRows": int(used_fallback.sum())}


def _predecessor_values(frame: pd.DataFrame, removed: pd.DataFrame | None) -> tuple[pd.DataFrame, int]:
    """row_time_values of `frame`; clones (`clone_of`) take their source row's predecessor gap, predecessor elapsed and
    transaction-start offset (their own transaction id is synthetic)."""
    values = row_time_values(frame)
    inherited = 0
    if "clone_of" in frame and frame["clone_of"].notna().any():
        clones = frame["clone_of"].notna()
        sources = frame[~clones]
        if removed is not None and len(removed):
            sources = pd.concat([sources, removed[~removed["uid"].isin(sources["uid"])]], ignore_index=True)
        source_values = row_time_values(sources).set_axis(sources["uid"].to_numpy(), axis=0)
        wanted = frame.loc[clones, "clone_of"].astype("int64").to_numpy()
        taken = source_values.reindex(wanted)
        for column in ("gap", "pred_elapsed", "tx_offset"):
            values.loc[clones, column] = taken[column].to_numpy()
        values.loc[clones, "found"] = taken["found"].fillna(False).astype(bool).to_numpy()
        inherited = int(clones.sum())
    return values, inherited


def row_inputs(frame: pd.DataFrame, state: Mapping, kind: str = "A", *, removed: pd.DataFrame | None = None
               ) -> tuple[pd.DataFrame, dict]:
    """Input A, B or Bx of `frame` with a fixed training state (`fit_row_inputs`). Rows with a missing value are dropped
    (server skips them); index = frame index. For B see `input_b`; Bx = B + transaction-start offset + elapsed ratio to
    the predecessor (protocol rowFrame.inputSets.Bx)."""
    if kind not in ROW_KINDS:
        raise ValueError("invalid_input_kind")
    matrix = apply_group_centering(raw_features_a(frame), frame["adapterType"], state["groupMedians"])[list(ROW_FEATURES_A)]
    complete = matrix.notna().all(axis=1) & np.isfinite(matrix.to_numpy(dtype="float64")).all(axis=1)
    info = {"centered": state["centered"], "groupMedians": state["groupMedians"], "droppedIncomplete": int((~complete).sum())}
    matrix = matrix[complete]
    if kind == "A":
        return matrix, info
    key_centered, key_state = _key_centered(frame, state)
    times, inherited = _predecessor_values(frame, removed)
    found = times["found"].astype(bool)
    extra = pd.DataFrame({"elapsed_key_centered": key_centered, "predecessor_gap_ms": times["gap"].where(found, 0.0),
                          "no_predecessor": (~found).astype("float64")}, index=frame.index)
    if kind == "Bx":
        elapsed = frame["elapsed_ms"].astype("float64")
        before = times["pred_elapsed"].astype("float64")
        with np.errstate(divide="ignore", invalid="ignore"):
            ratio = elapsed / before.where(found & (before > 0))
        extra["tx_start_offset_ms"] = times["tx_offset"].astype("float64")
        extra["pred_elapsed_ratio"] = ratio.where(np.isfinite(ratio), 0.0).fillna(0.0)
    matrix = matrix.join(extra.loc[matrix.index])
    complete_b = matrix.notna().all(axis=1)
    info.update(keyCentered=key_state, droppedIncompleteB=int((~complete_b).sum()), clonesInherited=inherited,
                noPredecessorShare=float(extra.loc[matrix.index, "no_predecessor"].mean()) if len(matrix) else None)
    return matrix[complete_b], info


# ---------- row input B helpers (calculation only; see split-and-inputs measurement for which are kept) ----------

def key_centered_elapsed(frame: pd.DataFrame, train_mask: pd.Series) -> tuple[pd.Series, dict]:
    """elapsed_ms - train median of (adapter_type, process_id); unseen key -> adapter median, else missing."""
    keys = list(zip(frame["adapterType"].astype("object"), frame["processId"].astype("object")))
    key_index = pd.MultiIndex.from_tuples(keys)
    elapsed = frame["elapsed_ms"]
    valid = train_mask & elapsed.notna()
    key_median = elapsed[valid].groupby([frame["adapterType"][valid].astype("object"),
                                         frame["processId"][valid].astype("object")]).median()
    adapter_median = elapsed[valid].groupby(frame["adapterType"][valid].astype("object")).median()
    reference = pd.Series(key_median.reindex(key_index).to_numpy(), index=frame.index)
    fallback = frame["adapterType"].astype("object").map(adapter_median).astype("float64")
    used_fallback = reference.isna() & fallback.notna()
    reference = reference.fillna(fallback)
    return elapsed - reference, {"keys": int(len(key_median)), "fallbackRows": int(used_fallback.sum())}


def predecessor_gap(frame: pd.DataFrame) -> tuple[pd.Series, pd.Series]:
    """Gap (ms) from the end of the predecessor PROCESS (same transaction/hub/retry, process_id == this row's
    depend_process_id) to this row's start. Returns (gap, found). Ambiguous predecessors (more than one row) -> not found."""
    gap, found, _ = predecessor_detail(frame)
    return gap, found


def predecessor_detail(frame: pd.DataFrame) -> tuple[pd.Series, pd.Series, pd.Series]:
    """`predecessor_gap` plus the predecessor's elapsed in ms (NaN when not found)."""
    ident = TX_KEY
    left = frame[ident + ["dependProcessId", "startTime"]].copy()
    left["_row"] = np.arange(len(frame))
    right = frame[ident + ["processId", "endTime", "startTime"]].rename(
        columns={"processId": "dependProcessId", "endTime": "_predEnd", "startTime": "_predStart"})
    for column in ("dependProcessId",):
        left[column] = left[column].astype("object")
        right[column] = right[column].astype("object")
    for column in ("transactionId", "processHubId"):
        left[column] = left[column].astype("object")
        right[column] = right[column].astype("object")
    counts = right.groupby(ident + ["dependProcessId"], dropna=False).size().rename("_n").reset_index()
    right = right.merge(counts, on=ident + ["dependProcessId"])
    right = right[right["_n"] == 1].drop(columns="_n")
    merged = left[left["dependProcessId"].notna()].merge(right, on=ident + ["dependProcessId"], how="left")
    gap = pd.Series(np.nan, index=range(len(frame)), dtype="float64")
    before = pd.Series(np.nan, index=range(len(frame)), dtype="float64")
    found = pd.Series(False, index=range(len(frame)))
    ok = merged["_predEnd"].notna()
    rows = merged.loc[ok, "_row"].to_numpy()
    gap.iloc[rows] = ((merged.loc[ok, "startTime"] - merged.loc[ok, "_predEnd"]).dt.total_seconds() * 1000).to_numpy()
    before.iloc[rows] = ((merged.loc[ok, "_predEnd"] - merged.loc[ok, "_predStart"]).dt.total_seconds() * 1000).to_numpy()
    found.iloc[rows] = True
    gap.index = frame.index
    found.index = frame.index
    before.index = frame.index
    return gap, found, before


def row_time_values(frame: pd.DataFrame) -> pd.DataFrame:
    """Per row: predecessor gap / found / predecessor elapsed (`predecessor_detail`), transaction-start offset
    `tx_offset` = START - earliest START of the same transaction/hub/retry (ms, >= 0) and `tx_rows` = rows of that
    transaction. Index = frame index."""
    gap, found, before = predecessor_detail(frame)
    keys = [frame[c].astype("object") for c in TX_KEY]
    first = frame.groupby(keys, dropna=False, sort=False)["startTime"].transform("min")
    size = frame.groupby(keys, dropna=False, sort=False)["startTime"].transform("size")
    offset = (frame["startTime"] - first).dt.total_seconds() * 1000
    return pd.DataFrame({"gap": gap, "found": found, "pred_elapsed": before, "tx_offset": offset.astype("float64"),
                         "tx_rows": size.astype("int64")}, index=frame.index)


def input_b(frame: pd.DataFrame, train_mask: pd.Series, centered: Sequence[str] = ROW_FEATURES_A, *,
            removed: pd.DataFrame | None = None) -> tuple[pd.DataFrame, dict]:
    """Input B = input A + (1) elapsed minus the train median of its (adapter_type, process_id) key, (2) gap from the
    predecessor's END to this row's START in ms (negative kept as is; 0 when there is none) and (3) `no_predecessor`
    1/0 (no depend id or no unique predecessor row). Whole-transaction share is excluded (not known at decision time).
    Compute it on the frame as scored: after injection, rows whose END or START moved change their successors' gaps,
    so call this again on the injected frame rather than reusing values from before.
    Clones (`clone_of` = uid of the copied row, from `realize`) take the copied row's predecessor gap and
    `no_predecessor` (their own transaction id is synthetic, so they have no predecessor of their own); `removed` = rows
    taken out by the injection, so a clone of a removed row still finds its source. Their elapsed equals the source's
    (same key median) unless the event stretched it, so (1) needs no copying."""
    return row_inputs(frame, fit_row_inputs(frame, train_mask, centered), "B", removed=removed)


def transaction_total_ms(frame: pd.DataFrame, transactions: pd.DataFrame | None) -> tuple[pd.Series, pd.Series]:
    """Whole-transaction time per row: TRANSACTION END-START when one matching transaction row exists, else the
    span min(START)..max(END) of that transaction's PROCESS rows. Returns (total_ms, source) with source in
    {'transaction', 'process_span', 'missing'}."""
    ident = ["transactionId", "processHubId", "retryCount"]
    span = frame.groupby([frame[c].astype("object") for c in ident], dropna=False).agg(
        first=("startTime", "min"), last=("endTime", "max"))
    span_ms = (span["last"] - span["first"]).dt.total_seconds() * 1000
    key = pd.MultiIndex.from_arrays([frame[c].astype("object") for c in ident])
    total = pd.Series(span_ms.reindex(key).to_numpy(), index=frame.index)
    source = pd.Series(np.where(total.notna(), "process_span", "missing"), index=frame.index, dtype="object")
    if transactions is not None and len(transactions):
        tx = transactions.copy()
        tx_ms = (tx["endTime"] - tx["startTime"]).dt.total_seconds() * 1000
        tx_key = pd.MultiIndex.from_arrays([tx[c].astype("object") for c in ident])
        tx_series = pd.Series(tx_ms.to_numpy(), index=tx_key)
        tx_series = tx_series[~tx_series.index.duplicated(keep=False)]
        matched = pd.Series(tx_series.reindex(key).to_numpy(), index=frame.index)
        use = matched.notna()
        total[use] = matched[use]
        source[use] = "transaction"
    return total, source
