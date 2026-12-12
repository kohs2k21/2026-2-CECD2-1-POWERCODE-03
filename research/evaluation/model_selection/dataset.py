"""Clean (pre-injection) data of one split plan: rows, 1-minute aggregation, window ticks, row inputs A/B.

Everything that is fitted (adapter/key medians of row inputs, key window references, sequence references, elapsed
scales for difficulty) comes from the TRAINING segment only. Tuning and evaluation units are only transformed.

Loaded days = train + tune + eval + "context" days (the day before each tune/eval day when it is not an excluded day):
context rows only feed the first W minutes' windows and the real-failure flags; they are never scored.
"""
from __future__ import annotations

import datetime as dt
import time
from dataclasses import dataclass, field
from typing import Mapping, Sequence

import numpy as np
import pandas as pd

from . import _paths, data, difficulty, realize, windows

_paths.ensure()
import trend_aggregation as ta  # noqa: E402

SCORED_SEGMENTS = ("train", "tune", "eval")
MIN_EXPECTED_ARRIVALS_W = ta.MIN_TRAFFIC  # protocol targetKeys.minExpectedArrivalsW (a test checks they agree)


def context_days(split: Mapping[str, Sequence[str]]) -> list[str]:
    loaded = set(split["train"]) | set(split["tune"]) | set(split["eval"])
    excluded = set(split.get("excluded", []))
    out = []
    for day in sorted(set(split["tune"]) | set(split["eval"])):
        before = (dt.date.fromisoformat(day) - dt.timedelta(days=1)).isoformat()
        if before not in loaded and before not in excluded and before not in out:
            out.append(before)
    return out


@dataclass
class Base:
    plan: str
    split: dict
    lookback: int
    frame: pd.DataFrame  # all loaded rows, prepared (uid, adapter, process, start_bin, end_bin, ...), column `segment`
    aggregation: ta.Aggregation
    coverage: ta.Coverage
    reference: windows.Reference
    sequence_reference: dict
    ranges: dict[str, list[tuple[int, int]]]
    ticks: dict[str, pd.DataFrame]  # per segment: every candidate tick (not_ready, raw values, z, excluded)
    bins: dict[str, pd.DataFrame]  # per segment: bin table of that segment's rows only (generator input)
    row_state: dict
    row_units: dict[tuple[str, str], tuple[pd.DataFrame, pd.DataFrame]] = field(default_factory=dict)
    elapsed_scales: dict = field(default_factory=dict)
    key_ranges: dict = field(default_factory=dict)  # per concatenated segment: `windows.key_tick_ranges` (others: absent)
    timing: dict = field(default_factory=dict)
    info: dict = field(default_factory=dict)
    _cache: dict = field(default_factory=dict, repr=False)

    def days(self, segment: str) -> int:
        return len(self.split[segment])

    def segment_rows(self, segment: str) -> pd.DataFrame:
        """Rows of one segment (cached: the same frame object is handed to every batch; callers copy before changing)."""
        if ("rows", segment) not in self._cache:
            self._cache[("rows", segment)] = self.frame[(self.frame["segment"] == segment).to_numpy()]
        return self._cache[("rows", segment)]

    def ready_ticks(self, segment: str) -> pd.DataFrame:
        ticks = self.ticks[segment]
        return ticks[ticks["not_ready"].isna()].reset_index(drop=True)

    def reference_keys(self) -> set:
        """Keys the evaluation may use (protocol `targetKeys`): the training reference has a median AND the training
        expected window arrivals `expectedCountW` >= `MIN_EXPECTED_ARRIVALS_W` (= the server's `minTraffic`). An
        evaluation rule, not the server's: the server still scores a key with expectedCountW 0 whenever its window has
        >= minTraffic arrivals (`server/worker/trend_aggregation.py` `tick_status`)."""
        if "referenceKeys" not in self._cache:
            keys = set()
            for entry in self.reference.table.values():
                expected = entry.get("expectedCountW")
                if entry.get("median") is not None and expected is not None and expected >= MIN_EXPECTED_ARRIVALS_W:
                    keys.add((entry["adapterType"], entry["processId"]))
            self._cache["referenceKeys"] = keys
        return self._cache["referenceKeys"]

    def target_keys(self, segment: str) -> set:
        """The one key set of a segment (protocol `targetKeys`): reference keys (`reference_keys`) with at least one row
        in the segment. It decides the clean window units, the keys events are placed on, and the clean row units (rows
        of these keys only), so both frames see the same keys, events and daily budget."""
        if ("targetKeys", segment) not in self._cache:
            self._cache[("targetKeys", segment)] = self.reference_keys() & self.segment_keys(segment)
        return self._cache[("targetKeys", segment)]

    def evaluable_ticks(self, segment: str) -> pd.DataFrame:
        """Ready ticks of the segment's target keys (`target_keys`; training: reference keys). Left-out keys and ticks
        are counted by reason in `evaluable_info`."""
        if ("evaluable", segment) not in self._cache:
            ready = self.ready_ticks(segment)
            pairs = list(zip(ready["adapter"], ready["process"]))
            reference, present = self.reference_keys(), self.segment_keys(segment)
            low = np.fromiter((k not in reference for k in pairs), bool, len(ready))
            no_rows = np.fromiter((k not in present for k in pairs), bool, len(ready))
            keep = ~low & ~no_rows
            self._cache[("evaluable", segment)] = ready[keep].reset_index(drop=True)
            key = lambda mask: int(ready.loc[mask, ["adapter", "process"]].drop_duplicates().shape[0])
            self._cache[("evaluableInfo", segment)] = {
                "readyTicks": int(len(ready)), "evaluableTicks": int(keep.sum()), "ticksLeftOut": int((~keep).sum()),
                "readyKeys": key(np.ones(len(ready), bool)), "targetKeys": key(keep),
                "keysLowExpectedOrNoReference": key(low), "ticksLowExpectedOrNoReference": int(low.sum()),
                "keysWithoutRows": key(no_rows & ~low), "ticksWithoutRows": int((no_rows & ~low).sum())}
        return self._cache[("evaluable", segment)]

    def scored_days(self, segment: str) -> float:
        """Real scored time of a segment in days: distinct minutes with at least one evaluable tick (target keys, ready)
        / 1440. The calendar value is `days` (a segment day with data on part of the day counts as 1 there)."""
        ticks = self.evaluable_ticks(segment)
        return float(ticks["tick"].nunique()) / 1440.0 if len(ticks) else 0.0

    def evaluable_info(self, segment: str) -> dict:
        self.evaluable_ticks(segment)
        return dict(self._cache[("evaluableInfo", segment)])

    def segment_keys(self, segment: str) -> set:
        """(adapter, process) keys with at least one row in the segment."""
        rows = self.segment_rows(segment)
        return set(zip(rows["adapter"], rows["process"]))

    def target_row_mask(self, segment: str, meta: pd.DataFrame) -> np.ndarray:
        keys = self.target_keys(segment)
        return np.fromiter(((a, p) in keys for a, p in zip(meta["adapter"], meta["process"])), bool, len(meta))

    def segment_scales(self, segment: str) -> dict:
        """`elapsed_scales` of the segment's own S rows before injection (protocol difficulty.sizeReference
        'placing_segment': the size of an event is computed against the normal it is placed in)."""
        if ("scales", segment) not in self._cache:
            rows = self.segment_rows(segment)
            self._cache[("scales", segment)] = elapsed_scales(rows[(rows["status"] == "S").to_numpy()])
        return self._cache[("scales", segment)]

    def time_values(self, segment: str) -> pd.DataFrame:
        """`data.row_time_values` of the segment's rows before injection (index = frame index)."""
        if ("timeValues", segment) not in self._cache:
            self._cache[("timeValues", segment)] = data.row_time_values(self.segment_rows(segment))
        return self._cache[("timeValues", segment)]

    def row_reference(self, segment: str, *, offset_rows: bool = False) -> dict:
        """Per key (adapter fallback) of the segment's S rows before injection: medians of log elapsed (ms, floor 1),
        elapsed and transaction-start offset, and the observed [min, max] of predecessor gap (rows with a predecessor)
        and offset (rows of transactions with >= 2 rows). Used by the ADBench spaces and the possible-row check.
        `offset_rows`: only later rows of transactions of >= 2 rows (offset > 0; the Feature Mismatch main cell's rows)."""
        key = ("rowReference", segment, bool(offset_rows))
        if key not in self._cache:
            rows, times = self.segment_rows(segment), self.time_values(segment)
            if offset_rows:
                keep = ((times["tx_rows"].fillna(1).to_numpy() >= 2)
                        & (times["tx_offset"].fillna(0).to_numpy(dtype="float64") > 0))
                rows, times = rows[keep], times[keep]
            self._cache[key] = row_reference(rows, times)
        return self._cache[key]


def row_meta(frame: pd.DataFrame, matrix: pd.DataFrame) -> pd.DataFrame:
    rows = frame.loc[matrix.index]
    return pd.DataFrame({"uid": rows["uid"].to_numpy(dtype=np.int64), "adapter": rows["adapter"].to_numpy(),
                         "process": rows["process"].to_numpy(), "end_bin": rows["end_bin"].to_numpy(dtype=np.int64),
                         "tick": rows["end_bin"].to_numpy(dtype=np.int64) + 1,
                         "elapsed_raw": rows["elapsed_ms"].to_numpy(dtype="float64"),
                         "status": rows["status"].astype("object").to_numpy()})


def scored_rows(frame: pd.DataFrame) -> pd.DataFrame:
    """Rows the row frame scores: STATUS=S, plus rows an injection labelled (a fail-rate injection may set F)."""
    status = frame["status"].astype("object")
    keep = (status == "S").to_numpy().copy()
    if "injected" in frame:
        keep |= frame["injected"].fillna(False).to_numpy(dtype=bool)
    return frame[keep]


def build_row_units(frame: pd.DataFrame, state: Mapping, kind: str, removed: pd.DataFrame | None = None
                    ) -> tuple[pd.DataFrame, pd.DataFrame]:
    """(matrix indexed by uid, meta aligned) for the scored rows of `frame`."""
    rows = scored_rows(frame)
    matrix, _ = data.row_inputs(rows, state, kind, removed=removed)
    meta = row_meta(rows, matrix)
    matrix = matrix.set_axis(meta["uid"].to_numpy(), axis=0)
    return matrix, meta


def elapsed_scales(train_rows: pd.DataFrame) -> dict:
    """Per key the log1p elapsed scale of training S rows (key, else adapter_type when the key has < 30 rows) —
    used by the row-level elapsed shift (Feature Mismatch) and D11 multiples."""
    values = train_rows[["adapter", "process", "elapsed_ms"]].dropna()
    values = values[values["elapsed_ms"] >= 0]
    values = values.assign(v=np.log1p(values["elapsed_ms"].to_numpy(dtype="float64")))

    def table(columns):
        center = values.groupby(columns)["v"].median().rename("c")
        joined = values.join(center, on=columns)
        mad = (joined["v"] - joined["c"]).abs().groupby([joined[c] for c in columns]).median()
        size = values.groupby(columns).size()
        return center, mad, size

    key_center, key_mad, key_size = table(["adapter", "process"])
    adapter_center, adapter_mad, adapter_size = table(["adapter"])
    out = {"key": {}, "adapter": {}}
    for adapter in adapter_center.index:
        raw = difficulty.MAD_SCALE * float(adapter_mad[adapter])
        out["adapter"][adapter] = difficulty.Scale(float(adapter_center[adapter]), max(raw, difficulty.SIGMA_FLOOR), raw,
                                                   "adapter", int(adapter_size[adapter]))
    for key in key_center.index:
        if key_size[key] < difficulty.MIN_VALUES_FOR_KEY:
            continue
        raw = difficulty.MAD_SCALE * float(key_mad[key])
        out["key"][key] = difficulty.Scale(float(key_center[key]), max(raw, difficulty.SIGMA_FLOOR), raw, "key",
                                           int(key_size[key]))
    return out


def scale_for(scales: Mapping, adapter: str, process: str) -> difficulty.Scale | None:
    return scales["key"].get((adapter, process)) or scales["adapter"].get(adapter)


def row_reference(rows: pd.DataFrame, times: pd.DataFrame) -> dict:
    """See `Base.row_reference`. Returns {"key": {(adapter, process): entry}, "adapter": {adapter: entry}}; an entry
    holds logMedian, median, offsetMedian, gapRange, n."""
    keep = (rows["status"] == "S").to_numpy() & rows["elapsed_ms"].notna().to_numpy() & (rows["elapsed_ms"] >= 0).to_numpy()
    table = pd.DataFrame({"adapter": rows["adapter"].to_numpy(), "process": rows["process"].to_numpy(),
                          "elapsed": rows["elapsed_ms"].to_numpy(dtype="float64"),
                          "gap": times["gap"].where(times["found"].astype(bool)).to_numpy(dtype="float64"),
                          "offset": times["tx_offset"].where(times["tx_rows"] >= 2).to_numpy(dtype="float64")})[keep]
    table["log"] = np.log(np.maximum(table["elapsed"].to_numpy(), 1.0))

    def entries(columns):
        out = {}
        for key, group in table.groupby(columns, sort=False):
            key = key if len(columns) > 1 else (key[0] if isinstance(key, tuple) else key)
            gap, offset = group["gap"].dropna(), group["offset"].dropna()
            out[key] = {"logMedian": float(group["log"].median()), "median": float(group["elapsed"].median()),
                        "offsetMedian": float(offset.median()) if len(offset) else 0.0,
                        "gapRange": (float(gap.min()), float(gap.max())) if len(gap) else None,
                        "n": int(len(group))}
        return out

    return {"key": entries(["adapter", "process"]), "adapter": entries(["adapter"])}


def reference_for(reference: Mapping, adapter: str, process: str, min_rows: int = difficulty.MIN_VALUES_FOR_KEY) -> dict | None:
    """Key entry of `row_reference` when it has >= min_rows rows, else the adapter entry (marked basis)."""
    entry = reference["key"].get((adapter, process))
    if entry is not None and entry["n"] >= min_rows:
        return {**entry, "basis": "key"}
    fallback = reference["adapter"].get(adapter)
    return {**fallback, "basis": "adapter"} if fallback is not None else None


def load(process_csv, split: Mapping[str, Sequence[str]], plan: str, *, lookback: int = 30, inputs: Sequence[str] = ("A", "B"),
         keys: Sequence[tuple[str, str]] | None = None, frame: pd.DataFrame | None = None,
         tx_failed: set | None = None) -> Base:
    """Build the clean base. `keys` (optional) keeps only those (adapter, process) keys — for quick checks and timing.
    `frame` (optional) = an already read PROCESS frame (tests). `tx_failed` = transaction IDs the transaction-failure
    hard rule marks failed (`fixed_rules.transaction_failures`): their rows are real failures like non-S rows (row
    column `tx_failed`; the windows they touch and the rows themselves leave scoring). None = not given (recorded)."""
    started = time.perf_counter()
    timing = {}
    split = data.validate_split(split)
    context = context_days(split)
    own = frame is None
    if frame is None:
        frame = data.read_process(process_csv, days=split["train"] + split["tune"] + split["eval"] + context)
    timing["read"] = round(time.perf_counter() - started, 1)
    if tx_failed is not None:
        from . import fixed_rules

        frame = fixed_rules.mark_transaction_failed(frame if own else frame.copy(), tx_failed)
    segment = data.assign_segments(frame, split).astype("object")
    segment[frame["day"].isin(context).to_numpy()] = "context"
    if keys is not None:
        wanted = set(keys)
        inside = np.fromiter((k in wanted for k in zip(frame["adapterType"].astype("object"),
                                                     frame["processId"].astype("object"))), bool, len(frame))
        frame, segment = frame[inside], segment[inside]
    prepared = realize.prepare_rows(frame)  # uid = source row number
    prepared["segment"] = segment.to_numpy()
    agg = windows.aggregate_fast(frame)
    coverage = ta.training_coverage(agg)
    timing["aggregate"] = round(time.perf_counter() - started, 1)
    ranges = {name: windows.day_bin_range(split[name]) for name in SCORED_SEGMENTS}
    # date concatenation: a segment whose days are not one run of consecutive days gets per-key tick ranges (a key's
    # switched-off days and the minutes before / after its activity in each run are not scored); other segments unchanged
    loaded = frame["day"].dropna().unique().tolist()  # days with rows actually read (= segments + context days)
    key_ranges = {name: windows.key_tick_ranges(agg, split[name], loaded, lookback)
                  for name in SCORED_SEGMENTS if windows.is_concatenated(split[name])}
    reference = windows.fit_reference(agg, coverage, ranges["train"], lookback, key_ranges=key_ranges.get("train"))
    ticks = {}
    exclusion = {}
    for name in SCORED_SEGMENTS:
        table = windows.segment_ticks(agg, coverage, reference, ranges[name], key_ranges=key_ranges.get(name))
        table["excluded"] = windows.failure_window_flag(frame, table, lookback) if name != "train" else False
        if name != "train":
            by_status = windows.failure_window_flag(frame, table, lookback, reasons=("status",))
            exclusion[name] = {"ticksExcluded": int(table["excluded"].sum()),
                               "ticksExcludedByTransactionOnly": int((table["excluded"].to_numpy() & ~by_status).sum())}
        ticks[name] = table
    timing["ticks"] = round(time.perf_counter() - started, 1)
    bins = {name: windows.bin_table(windows.aggregate_fast(frame[(segment == name).to_numpy()])) for name in SCORED_SEGMENTS}
    train_bins_all = windows.bin_table(agg)
    sequence_reference = windows.sequence_reference(train_bins_all, ranges["train"])
    is_train = (prepared["segment"] == "train").to_numpy()
    train_s = prepared[is_train & (prepared["status"] == "S").to_numpy()]
    row_state = data.fit_row_inputs(train_s, pd.Series(True, index=train_s.index))
    base = Base(plan, split, lookback, prepared, agg, coverage, reference, sequence_reference, ranges, ticks, bins, row_state,
                elapsed_scales=elapsed_scales(train_s), key_ranges=key_ranges)
    for name in SCORED_SEGMENTS:
        rows = prepared[(prepared["segment"] == name).to_numpy()]
        for kind in inputs:
            base.row_units[(name, kind)] = build_row_units(rows, row_state, kind)
    timing["rowInputs"] = round(time.perf_counter() - started, 1)
    base.timing = timing
    base.info = {"rows": int(len(prepared)), "rowsBySegment": prepared["segment"].value_counts().to_dict(),
                 "contextDays": len(context), "keys": int(len(agg.bins)),
                 "ticks": {n: {"all": int(len(t)), "ready": int(t["not_ready"].isna().sum()),
                               "excludedReady": int((t["not_ready"].isna() & t["excluded"]).sum())} for n, t in ticks.items()},
                 "rowUnits": {f"{n}/{k}": int(len(m)) for (n, k), (m, _) in base.row_units.items()},
                 "endBeforeStartNonNormal": windows.end_before_start_minute(frame),
                 "transactionFailure": {"given": tx_failed is not None,
                                        "rows": int(prepared["tx_failed"].sum()) if "tx_failed" in prepared else 0,
                                        "sRows": int((prepared["tx_failed"].to_numpy(dtype=bool)
                                                      & (prepared["status"] == "S").to_numpy()).sum())
                                        if "tx_failed" in prepared else 0,
                                        "windowTicks": exclusion},
                 "evaluable": {n: base.evaluable_info(n) for n in ("tune", "eval")}}
    if key_ranges:  # recorded only for concatenated plans (other plans' info is unchanged)
        base.info["concatenated"] = {n: {"runs": len(windows.day_runs(split[n])), "keysWithTicks": len(key_ranges[n])}
                                     for n in key_ranges}
    return base
