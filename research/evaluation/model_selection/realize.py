"""Turn window-level targets into row changes so both frames see the same event (self-implemented step).

Per event bin m (key's rows assigned by START minute for arrivals, END minute for elapsed/completions/failures, as
the server bins them):
1. arrivals: more -> clone normal rows of the same key (nearest in time) and move their START into minute m
   (END keeps the clone's elapsed); fewer -> remove rows starting in m
2. elapsed_p95: multiply elapsed of rows completing in m by target/current p95 (END = START + elapsed x factor);
   when END would leave minute m it stays at the end of m and START moves earlier instead; each row stretched once.
   The target is thus "elapsed of the rows completing in m x factor"; the window value reached is reported
3. completions (arrivals unchanged): fewer -> move END of rows completing in m to after the event end (backlog)
4. fail_rate: more -> set STATUS='F' on rows completing in m. The failed rows are carried over the event's minutes
   (carried rounding): each minute adds (target rate x completions - failed rows already there) to a running sum and
   sets round_half_up(sum) - rows set so far, so the event total = round_half_up(sum of the per-minute increases) and
   a key with few completions per minute still gets its failed rows (a per-minute round would give 0 every minute).
   Fixed order (minute order, seeded row choice): the same seed gives the same rows
Row-level effects (`apply_row_effects`) change chosen rows only: elapsed x factor or success_count x (1 - loss).

Every changed or cloned row carries `event_id`, `origin` ('original'|'clone') and `changed` (fields). Removed rows are
returned separately (row frame cannot score them). `realized_gap` re-aggregates with the server rule and reports the
difference between target and realized bin values.
"""
from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from typing import Mapping, Sequence

import numpy as np
import pandas as pd

from . import windows

TARGET_COLUMNS = ("arrivals", "completions", "fail_rate", "elapsed_p95")
KST = "Asia/Seoul"


def bin_to_kst(index_bin: int) -> pd.Timestamp:
    return pd.Timestamp(int(index_bin) * 60, unit="s", tz="UTC").tz_convert(KST).tz_localize(None)


def _rng(seed: int, event_id: str) -> np.random.Generator:
    digest = hashlib.sha256(f"{seed}|{event_id}".encode()).digest()
    return np.random.default_rng(int.from_bytes(digest[:8], "big"))


@dataclass
class Realized:
    rows: pd.DataFrame
    removed: pd.DataFrame
    log: list[dict] = field(default_factory=list)
    indirect: pd.DataFrame | None = None  # uid, event_id: unlabelled rows whose predecessor was removed or re-timed
    clone_shift: pd.Series | None = None  # clone uid -> START move of the clone against its source row (arrivals pass)


SUCCESSOR_KEY = ["transactionId", "processHubId", "retryCount"]


def indirect_rows(frame: pd.DataFrame, removed: pd.DataFrame) -> pd.DataFrame:
    """Unlabelled rows of the same transaction/hub/retry whose depend_process_id is a removed row's or a re-timed row's
    process_id: their row-input B values (predecessor gap, `no_predecessor`) change although they were not injected.
    Returns uid, event_id (the event of the predecessor) — for exclusion from row-frame scoring."""
    retimed = frame[frame["event_id"].notna() & (frame["origin"] == "original")
                    & frame["changed"].str.contains("endTime|startTime", regex=True)]
    sources = pd.concat([removed, retimed], ignore_index=True)
    if not len(sources) or "dependProcessId" not in frame:
        return pd.DataFrame(columns=["uid", "event_id"])
    left = frame[frame["event_id"].isna() & frame["dependProcessId"].notna()]
    def norm(table, columns):
        return table[columns].astype("object")
    right = norm(sources, SUCCESSOR_KEY + ["processId", "event_id"]).rename(columns={"processId": "dependProcessId"})
    merged = norm(left, SUCCESSOR_KEY + ["dependProcessId"]).assign(uid=left["uid"].to_numpy()).merge(
        right, on=SUCCESSOR_KEY + ["dependProcessId"])
    return merged[["uid", "event_id"]].drop_duplicates("uid").reset_index(drop=True)


def prepare_rows(rows: pd.DataFrame) -> pd.DataFrame:
    """Add helper columns: uid, adapter, process, start_bin, end_bin, event_id, origin, changed."""
    out = rows.copy()
    out["uid"] = out.index.astype("int64")
    out["adapter"] = out["adapterType"].astype("object")
    out["process"] = out["processId"].astype("object")
    out["status"] = out["status"].astype("object")
    out["start_bin"] = windows.epoch_minutes(out["startTime"])
    out["end_bin"] = windows.epoch_minutes(out["endTime"])
    out["event_id"] = None
    out["clone_of"] = pd.Series(pd.NA, index=out.index, dtype="Int64")  # uid of the row a clone copies
    out["origin"] = "original"
    out["changed"] = ""
    return out.reset_index(drop=True)


def _mark(frame: pd.DataFrame, index, event_id: str, change: str) -> None:
    frame.loc[index, "event_id"] = event_id
    frame.loc[index, "changed"] = frame.loc[index, "changed"].map(lambda text: ";".join(sorted(filter(None, {*text.split(";"), change}))))


def _refresh_bins(frame: pd.DataFrame, index) -> None:
    frame.loc[index, "start_bin"] = windows.epoch_minutes(frame.loc[index, "startTime"])
    frame.loc[index, "end_bin"] = windows.epoch_minutes(frame.loc[index, "endTime"])
    frame.loc[index, "elapsed_ms"] = (frame.loc[index, "endTime"] - frame.loc[index, "startTime"]).dt.total_seconds() * 1000


def realize(rows: pd.DataFrame, events: pd.DataFrame, targets: pd.DataFrame, *, seed: int) -> Realized:
    """rows: `prepare_rows` output. events: event_id, adapter, process, start_bin, end_bin (inclusive).
    targets: event_id, bin, and any of TARGET_COLUMNS (NaN = leave as is).
    Channels are applied in passes over the event's bins: arrivals, elapsed, completions, failures.
    An event only touches rows of its own key, so the events of each key run on that key's rows alone (same result,
    much less work than filtering every row of every key per minute bin); clone uids keep one running counter."""
    keys = list(dict.fromkeys(zip(events["adapter"], events["process"])))
    if len(keys) <= 1:
        frame, removed_parts, log, _ = _realize_events(rows, events, targets, seed=seed, next_uid=-1)
    else:
        by_key = rows.groupby(["adapter", "process"], sort=False).indices
        event_keys = list(zip(events["adapter"], events["process"]))
        parts, removed_parts, logs, next_uid = [], [], {}, -1
        for key in keys:
            sub = rows.iloc[by_key.get(key, np.zeros(0, dtype=np.int64))]
            chosen = events[[k == key for k in event_keys]]
            done, gone, log_part, next_uid = _realize_events(sub, chosen, targets, seed=seed, next_uid=next_uid)
            parts.append(done)
            removed_parts += gone
            logs.update({entry["event_id"]: entry for entry in log_part})
        touched = set(keys)
        rest = rows[[k not in touched for k in zip(rows["adapter"], rows["process"])]].copy()
        frame = pd.concat([*parts, rest], ignore_index=True)
        log = [logs[e] for e in events["event_id"] if e in logs]
    removed = pd.concat(removed_parts) if removed_parts else frame.iloc[0:0].copy()
    shift = None
    if "clone_shift" in frame:  # kept apart: the row columns stay as before
        moved = frame["clone_shift"].notna()
        shift = pd.Series(frame.loc[moved, "clone_shift"].to_numpy(), index=frame.loc[moved, "uid"].to_numpy(dtype=np.int64))
        frame = frame.drop(columns="clone_shift")
        removed = removed.drop(columns="clone_shift", errors="ignore")
    frame["injected"] = frame["event_id"].notna()
    frame = frame.reset_index(drop=True)
    return Realized(frame, removed, log, indirect_rows(frame, removed), shift)


def _realize_events(rows: pd.DataFrame, events: pd.DataFrame, targets: pd.DataFrame, *, seed: int, next_uid: int):
    frame = rows.copy()
    removed_parts, log = [], []
    for event in events.itertuples(index=False):
        rng = _rng(seed, event.event_id)
        plan = targets[targets["event_id"] == event.event_id].set_index("bin").sort_index()
        entry = {"event_id": event.event_id, "cloned": 0, "removed": 0, "elapsedScaled": 0, "elapsedStartShifted": 0, "startOutsideBlock": 0,
                 "completionsDelayed": 0, "failuresSet": 0, "failuresExpected": 0.0, "unrealized": []}

        cached: dict = {}

        def key_mask():
            # the key's rows; recomputed only when `frame` is replaced (clones added, rows removed) — string
            # comparisons over every row once per minute bin were the slow part
            if cached.get("frame") is not frame:
                cached["frame"] = frame
                cached["mask"] = (frame["adapter"] == event.adapter) & (frame["process"] == event.process)
            return cached["mask"]

        def wanted(channel):
            if channel not in plan:
                return []
            column = plan[channel]
            return [(int(b), float(v)) for b, v in column.items() if not np.isnan(v)]

        # 1. arrivals (rows by START minute)
        for index_bin, want in wanted("arrivals"):
            in_bin = key_mask() & (frame["start_bin"] == index_bin)
            delta = int(round(want)) - int(in_bin.sum())
            if delta > 0:
                pool = frame[key_mask() & (frame["origin"] == "original") & frame["elapsed_ms"].notna()
                             & (frame["status"] == "S")]  # clones copy normal-status rows only
                if not len(pool):
                    entry["unrealized"].append({"bin": index_bin, "channel": "arrivals", "reason": "no_rows_to_clone"})
                    continue
                distance = (pool["start_bin"] - index_bin).abs().to_numpy()
                nearest = pool.iloc[np.argsort(distance, kind="stable")[:max(delta, 20)]]
                picks = nearest.iloc[rng.integers(0, len(nearest), delta)].copy()
                picks["clone_of"] = picks["uid"].astype("Int64")
                offsets = pd.to_timedelta(rng.integers(0, 60_000, delta), unit="ms")
                duration = picks["endTime"] - picks["startTime"]
                source_start = picks["startTime"]
                picks["startTime"] = bin_to_kst(index_bin) + offsets
                picks["clone_shift"] = picks["startTime"] - source_start  # transaction-unit clones move by the same
                picks["endTime"] = picks["startTime"] + duration
                picks["uid"] = np.arange(next_uid, next_uid - delta, -1)
                next_uid -= delta
                picks["transactionId"] = [f"clone:{event.event_id}:{-u}" for u in picks["uid"]]
                picks["origin"] = "clone"
                picks["event_id"] = event.event_id
                picks["changed"] = "cloned"
                first_free = int(frame.index.max()) + 1 if len(frame) else 0  # labels stay unique after removals
                picks.index = range(first_free, first_free + delta)
                mask = key_mask()
                frame = pd.concat([frame, picks])
                cached.update(frame=frame, mask=pd.concat([mask, pd.Series(True, index=picks.index)]))  # clones: same key
                _refresh_bins(frame, picks.index)
                entry["cloned"] += delta
            elif delta < 0:
                chosen = rng.choice(frame.index[in_bin], size=-delta, replace=False)
                gone = frame.loc[chosen].copy()
                gone["event_id"] = event.event_id
                removed_parts.append(gone)
                mask = key_mask()
                frame = frame.drop(index=chosen)
                cached.update(frame=frame, mask=mask.drop(index=chosen))
                entry["removed"] += -delta
        # 2. elapsed_p95 (rows by END minute, the bin the server puts elapsed in). Each row is stretched once to
        # elapsed x (target / current p95 of the rows completing in that minute): END = START + new elapsed while that
        # stays inside the same END minute; otherwise END is held at the last millisecond of that minute and START is
        # moved earlier by the rest (the row keeps the stretched elapsed and its END minute; its arrival minute may
        # move, which shows in the arrivals gap). Realized window values are reported by `realized_gap`.
        elapsed_targets = wanted("elapsed_p95")
        if elapsed_targets:
            # positions are fixed during this pass (rows keep their END minute; `frame` is not replaced), so the masks
            # are built once; a row stretched for one minute bin is not stretched again
            labels = frame.index
            base_mask = (key_mask() & frame["elapsed_ms"].notna()).to_numpy()
            end_bins = frame["end_bin"].to_numpy(dtype=np.int64)
            free = np.ones(len(frame), dtype=bool)
        for index_bin, want in elapsed_targets:
            positions = base_mask & (end_bins == index_bin) & free
            in_bin = pd.Series(positions, index=labels)
            values = frame.loc[in_bin, "elapsed_ms"].to_numpy(dtype="float64")
            if not len(values):
                entry["unrealized"].append({"bin": index_bin, "channel": "elapsed_p95", "reason": "no_rows"})
                continue
            current_p95 = float(np.quantile(values, .95))
            if current_p95 <= 0:
                entry["unrealized"].append({"bin": index_bin, "channel": "elapsed_p95", "reason": "zero_p95"})
                continue
            factor = want / current_p95
            if factor <= 1:  # only slow-downs are injected; no change, no label
                entry["unrealized"].append({"bin": index_bin, "channel": "elapsed_p95", "reason": "factor_not_above_1"})
                continue
            index = frame.index[in_bin]
            new_elapsed = pd.to_timedelta(np.round(frame.loc[index, "elapsed_ms"] * factor), unit="ms")
            new_end = frame.loc[index, "startTime"] + new_elapsed
            bin_end = bin_to_kst(index_bin + 1) - pd.Timedelta(milliseconds=1)
            outside = new_end > bin_end
            new_end = new_end.where(~outside, bin_end)
            frame.loc[index, "startTime"] = new_end - new_elapsed
            entry["elapsedStartShifted"] += int(outside.sum())
            moved_start = windows.epoch_minutes(frame.loc[index, "startTime"])
            entry["startOutsideBlock"] += int(((moved_start < int(event.start_bin)) & outside.to_numpy()).sum())
            frame.loc[index, "endTime"] = new_end
            _refresh_bins(frame, index)
            _mark(frame, index, event.event_id, "endTime")
            if outside.any():  # START moved earlier: recorded in `changed` too
                _mark(frame, index[outside.to_numpy()], event.event_id, "startTime")
            free &= ~positions
            entry["elapsedScaled"] += len(index)
        # 3. completions decrease (rows by END minute) -> END moved to just after the block (backlog)
        for index_bin, want in wanted("completions"):
            done = key_mask() & (frame["end_bin"] == index_bin)
            delta = int(done.sum()) - int(round(want))
            if delta > 0:
                chosen = rng.choice(frame.index[done], size=delta, replace=False)
                after = bin_to_kst(int(event.end_bin) + 1)
                frame.loc[chosen, "endTime"] = after + pd.to_timedelta(rng.integers(0, 60_000, delta), unit="ms")
                _refresh_bins(frame, chosen)
                _mark(frame, chosen, event.event_id, "endTime")
                entry["completionsDelayed"] += delta
            elif delta < 0:
                entry["unrealized"].append({"bin": index_bin, "channel": "completions", "reason": "increase_not_supported",
                                            "missing": -delta})
        # 4. fail_rate increase (rows by END minute) -> STATUS F, carried rounding over the event (module note 4)
        carried = 0.0
        for index_bin, want in wanted("fail_rate"):
            done = key_mask() & (frame["end_bin"] == index_bin)
            completions = int(done.sum())
            increase = want * completions - int((frame.loc[done, "status"] == "F").sum())
            if increase < 0:
                entry["unrealized"].append({"bin": index_bin, "channel": "fail_rate", "reason": "decrease_not_supported"})
                continue
            carried += increase
            need = int(np.floor(carried + 0.5)) - entry["failuresSet"]
            candidates = frame.index[done & (frame["status"] != "F")]
            if need > 0 and len(candidates):
                chosen = rng.choice(candidates, size=min(need, len(candidates)), replace=False)
                frame.loc[chosen, "status"] = "F"
                _mark(frame, chosen, event.event_id, "status")
                entry["failuresSet"] += len(chosen)
            elif need > 0:
                entry["unrealized"].append({"bin": index_bin, "channel": "fail_rate", "reason": "no_rows_to_fail",
                                            "carried": need})
        entry["failuresExpected"] = float(carried)
        log.append(entry)
    if not frame.index.is_unique:
        raise AssertionError("realize_index_not_unique")
    return frame, removed_parts, log, next_uid


def apply_row_effects(rows: pd.DataFrame, effects: pd.DataFrame, *, seed: int) -> pd.DataFrame:
    """Row-level events. effects: event_id, adapter, process, start_bin, end_bin, kind ('elapsed_factor'|'count_loss'),
    value, max_rows. Chosen rows (by START minute in range) get elapsed x value or success_count x (1 - value)."""
    frame = rows.copy()
    for effect in effects.itertuples(index=False):
        rng = _rng(seed, effect.event_id)
        mask = (frame["adapter"] == effect.adapter) & (frame["process"] == effect.process) & \
            (frame["start_bin"] >= effect.start_bin) & (frame["start_bin"] <= effect.end_bin) & frame["event_id"].isna()
        candidates = frame.index[mask]
        if not len(candidates):
            continue
        chosen = rng.choice(candidates, size=min(int(effect.max_rows), len(candidates)), replace=False)
        if effect.kind == "elapsed_factor":
            elapsed = frame.loc[chosen, "elapsed_ms"] * float(effect.value)
            frame.loc[chosen, "endTime"] = frame.loc[chosen, "startTime"] + pd.to_timedelta(np.round(elapsed), unit="ms")
            _refresh_bins(frame, chosen)
            _mark(frame, chosen, effect.event_id, "endTime")
        elif effect.kind == "count_loss":
            frame.loc[chosen, "successCount"] = np.floor(frame.loc[chosen, "successCount"] * (1 - float(effect.value)))
            _mark(frame, chosen, effect.event_id, "successCount")
        else:
            raise ValueError(f"unknown_row_effect:{effect.kind}")
    frame["injected"] = frame["event_id"].notna()
    return frame


def shift_elapsed(rows: pd.DataFrame, events: pd.DataFrame) -> tuple[pd.DataFrame, list[dict]]:
    """Feature Mismatch on rows (design 3.3): every S row of the event key that STARTS in [start_bin, end_bin] keeps its
    START and counts, and its elapsed moves by `log_shift` (= k x sigma of the key's training log1p elapsed):
    elapsed' = expm1(log1p(elapsed) + log_shift), END = START + elapsed'. Arrivals stay; completions move later, so the
    window frame sees "arrivals unchanged, completions delayed, elapsed up" for the same interval."""
    frame = rows.copy()
    log = []
    for event in events.itertuples(index=False):
        mask = ((frame["adapter"] == event.adapter) & (frame["process"] == event.process)
                & (frame["start_bin"] >= event.start_bin) & (frame["start_bin"] <= event.end_bin)
                & (frame["status"] == "S") & (frame["elapsed_ms"] >= 0) & frame["event_id"].isna())
        index = frame.index[mask.to_numpy()]
        if len(index):
            elapsed = np.expm1(np.log1p(frame.loc[index, "elapsed_ms"].to_numpy(dtype="float64")) + float(event.log_shift))
            frame.loc[index, "endTime"] = frame.loc[index, "startTime"] + pd.to_timedelta(np.round(elapsed), unit="ms")
            _refresh_bins(frame, index)
            _mark(frame, index, event.event_id, "endTime")
        log.append({"event_id": event.event_id, "elapsedShifted": int(len(index))})
    frame["injected"] = frame["event_id"].notna()
    return frame, log


def realized_gap(frame: pd.DataFrame, events: pd.DataFrame, targets: pd.DataFrame) -> pd.DataFrame:
    """Per event and channel: mean absolute difference and max relative difference between target and realized
    bin values (realized = server aggregation of the changed rows)."""
    keys = set(zip(events["adapter"], events["process"]))
    subset = frame[[k in keys for k in zip(frame["adapter"], frame["process"])]]
    bins = windows.bin_table(windows.aggregate_fast(subset)).set_index(["adapter", "process", "bin"])
    records = []
    for event in events.itertuples(index=False):
        plan = targets[targets["event_id"] == event.event_id]
        for channel in TARGET_COLUMNS:
            if channel not in plan or plan[channel].isna().all():
                continue
            wanted = plan.set_index("bin")[channel].dropna()
            index = pd.MultiIndex.from_tuples([(event.adapter, event.process, int(b)) for b in wanted.index])
            source = {"elapsed_p95": "elapsed_p95"}.get(channel, channel)
            got = bins.reindex(index)[source].to_numpy(dtype="float64")
            if channel in ("arrivals", "completions"):
                got = np.nan_to_num(got, nan=0.0)
            want = wanted.to_numpy(dtype="float64")
            with np.errstate(divide="ignore", invalid="ignore"):
                relative = np.abs(got - want) / np.where(np.abs(want) > 0, np.abs(want), np.nan)
            records.append({"event_id": event.event_id, "channel": channel, "bins": len(want),
                            "meanAbsDiff": float(np.nanmean(np.abs(got - want))) if np.isfinite(got - want).any() else None,
                            "medianRelDiff": float(np.nanmedian(relative)) if np.isfinite(relative).any() else None,
                            "maxRelDiff": float(np.nanmax(relative)) if np.isfinite(relative).any() else None,
                            "missingRealized": int(np.isnan(got).sum())})
    return pd.DataFrame(records)


def multiply_elapsed(rows: pd.DataFrame, events: pd.DataFrame, factors: pd.DataFrame) -> Realized:
    """Elapsed multiplied as generated (1-b GutenTAG amplitude on elapsed): each row of the event key whose END falls in
    minute m of the event (the bin the server puts elapsed in) gets elapsed x factor(m), the generator's own multiplier
    for that minute (`factors`: event_id, bin, factor). Same END handling as note 2 of this module (END = START + new
    elapsed while inside the END minute, else END held at the minute's last millisecond and START moved earlier), but no
    matching to a per-minute p95 target: the window value is whatever the multiplied rows give. A factor <= 1 changes
    nothing. rows: `prepare_rows` output of the event keys."""
    frame = rows.copy()
    log = []
    want = factors.set_index(["event_id", "bin"])["factor"] if len(factors) else pd.Series(dtype="float64")
    for event in events.itertuples(index=False):
        entry = {"event_id": event.event_id, "cloned": 0, "removed": 0, "elapsedScaled": 0, "elapsedStartShifted": 0,
                 "startOutsideBlock": 0, "completionsDelayed": 0, "failuresSet": 0, "failuresExpected": 0.0,
                 "unrealized": []}
        key = ((frame["adapter"] == event.adapter) & (frame["process"] == event.process)
               & frame["elapsed_ms"].notna() & (frame["event_id"].isna())).to_numpy()
        end_bins = frame["end_bin"].to_numpy(dtype=np.int64)
        for index_bin in range(int(event.start_bin), int(event.end_bin) + 1):
            factor = float(want.get((event.event_id, index_bin), np.nan))
            positions = key & (end_bins == index_bin)
            if not np.isfinite(factor) or factor <= 1:
                continue
            if not positions.any():
                entry["unrealized"].append({"bin": index_bin, "channel": "elapsed_p95", "reason": "no_rows"})
                continue
            index = frame.index[positions]
            new_elapsed = pd.to_timedelta(np.round(frame.loc[index, "elapsed_ms"] * factor), unit="ms")
            new_end = frame.loc[index, "startTime"] + new_elapsed
            bin_end = bin_to_kst(index_bin + 1) - pd.Timedelta(milliseconds=1)
            outside = new_end > bin_end
            new_end = new_end.where(~outside, bin_end)
            frame.loc[index, "startTime"] = new_end - new_elapsed
            entry["elapsedStartShifted"] += int(outside.sum())
            moved_start = windows.epoch_minutes(frame.loc[index, "startTime"])
            entry["startOutsideBlock"] += int(((moved_start < int(event.start_bin)) & outside.to_numpy()).sum())
            frame.loc[index, "endTime"] = new_end
            _refresh_bins(frame, index)
            _mark(frame, index, event.event_id, "endTime")
            if outside.any():
                _mark(frame, index[outside.to_numpy()], event.event_id, "startTime")
            key = key & ~positions
            entry["elapsedScaled"] += len(index)
        log.append(entry)
    frame["injected"] = frame["event_id"].notna()
    frame = frame.reset_index(drop=True)
    removed = frame.iloc[0:0]
    return Realized(frame, removed, log, indirect_rows(frame, removed))
