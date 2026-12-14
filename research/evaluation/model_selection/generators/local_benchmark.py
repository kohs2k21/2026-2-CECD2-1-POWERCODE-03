"""Second generator for the cross test (tune on one generator, test on the other).

Window side — mechanics of this repository's earlier benchmark generator
`research/anomaly_detection/code/evaluation_benchmark/generate.py` (`Case.burst`, `Case.stop`, `Case.trend`,
`Case.relation`). Its `Case` class cannot be called on real rows: it builds a synthetic world from a template bundle with
a frozen rule policy and a synthetic history. So its seeding helper is imported and its strength/shape constants are
reused here as window targets on real normal series (same event/target format as `numalogic_gen`):
- time_burst: arrivals x U(2, 5) (hard U(1.2, 2)), length (5, 8, 12) by level, shape pulse / sustained / two_pulses
- input_stop: all arrivals removed for (5, 10, 20) minutes by level
- gradual_degradation: elapsed + p50 x (0.3, 0.6, 1.0) by level over (20, 30, 40) minutes, shape linear / stairs / smooth
- column_relation: row effect — a row of the low-count regime gets the high-count regime's p50 elapsed (row frame)

Row side — server raw-copy profile `esb-process-research-v1` (`server/worker/trainer/synthetic_generation.generate`, imported):
P02 = END + adapter median x (1.5, 2, 3 - 1), P04 = total_count + (1, 2, 3). The server function requires a parent
TRANSACTION row whose time window contains the PROCESS row; rows failing that are reported as ineligible, not forced.
`variant="relaxed_parent"` (P02 default) uses the same formula without that limit and also WITHOUT the server's other
row checks (count contract total = success + error, duplicate/ambiguous time checks): only S rows with both times and a
trained adapter are taken.
"""
from __future__ import annotations

import math
from typing import Mapping, Sequence

import numpy as np
import pandas as pd

from .. import _paths

_paths.ensure()
from evaluation_benchmark.generate import stable_seed  # noqa: E402  (earlier benchmark's seeding rule)

LEVELS = ("hard", "medium", "easy")
LEVEL_INDEX = {"hard": 0, "medium": 1, "easy": 2}
BURST_LENGTH = (5, 8, 12)
STOP_LENGTH = (5, 10, 20)
TREND_LENGTH = (20, 30, 40)
TREND_INCREMENT = (0.3, 0.6, 1.0)
BURST_SHAPES = ("pulse", "sustained", "two_pulses")
TREND_SHAPES = ("linear", "stairs", "smooth")
WINDOW_TYPES = {"time_burst": "sudden_spike_count", "input_stop": "zero_drop", "gradual_degradation": "gradual_drift"}


def _progress(shape: str, fraction: np.ndarray) -> np.ndarray:
    if shape == "stairs":
        return np.minimum(1, np.floor(fraction * 5) / 4)
    if shape == "smooth":
        return fraction * fraction * (3 - 2 * fraction)
    return fraction


def window_event(series: pd.DataFrame, plan: Mapping, *, base_seed: int,
                 reference: pd.DataFrame | None = None) -> tuple[dict, pd.DataFrame]:
    """series: dense per-minute key series (`numalogic_gen.dense_series`). plan: event_id, adapter, process, start_bin,
    scenario (time_burst|input_stop|gradual_degradation), level, index. reference: the key's TRAINING series for the
    elapsed p50 of gradual_degradation (None -> the series itself)."""
    level = LEVEL_INDEX[plan["level"]]
    rng = np.random.default_rng(stable_seed(base_seed, plan["scenario"], plan["event_id"]))
    first_bin = series.attrs["first_bin"]
    start = int(plan["start_bin"]) - first_bin
    target = pd.DataFrame(np.nan, index=range(len(series)), columns=["arrivals", "completions", "fail_rate", "elapsed_p95"])
    event = {"event_id": plan["event_id"], "adapter": plan["adapter"], "process": plan["process"],
             "type": WINDOW_TYPES[plan["scenario"]], "level": plan["level"], "generator": "local_benchmark",
             "variant": "custom", "kind": plan["scenario"], "seed": int(base_seed), "note": ""}
    arrivals = series["arrivals"].to_numpy(dtype="float64")
    if plan["scenario"] == "time_burst":
        length = BURST_LENGTH[level]
        factor = float(rng.uniform(2, 5))
        shape = BURST_SHAPES[int(plan.get("index", 0)) % 3]
        block = np.arange(start, min(start + length, len(series)))
        extra = max(1, int(math.ceil(arrivals[block].sum() * (factor - 1))))
        if shape == "pulse":
            where = start + rng.uniform(0, min(length, 2), extra)
        elif shape == "two_pulses":
            where = start + np.where(np.arange(extra) % 2 == 0, 0, max(0, length - 2)) + rng.uniform(0, min(2, length), extra)
        else:
            where = start + rng.uniform(0, length, extra)
        where = np.minimum(where.astype(int), start + length - 1)
        added = np.bincount(where - start, minlength=length)[:len(block)]
        target.loc[block, "arrivals"] = arrivals[block] + added
        event.update(factor=factor, shape=shape)
    elif plan["scenario"] == "input_stop":
        length = STOP_LENGTH[level]
        block = np.arange(start, min(start + length, len(series)))
        target.loc[block, "arrivals"] = 0.0
    elif plan["scenario"] == "gradual_degradation":
        length = TREND_LENGTH[level]
        shape = TREND_SHAPES[int(plan.get("index", 0)) % 3]
        source = reference if reference is not None and len(reference) else series
        active = source[(source["arrivals"] > 0) | (source["completions"] > 0)]
        p50 = float(np.nanmedian(active["elapsed_p95"].to_numpy(dtype="float64")))  # p50 of per-minute p95 values
        block = np.arange(start, min(start + length, len(series)))
        fraction = np.clip((block - start) / max(1, length - 1), 0, 1)
        current = series["elapsed_p95"].ffill().bfill().to_numpy(dtype="float64")[block]
        target.loc[block, "elapsed_p95"] = current + _progress(shape, fraction) * p50 * TREND_INCREMENT[level]
        event.update(shape=shape, increment_ms=p50 * TREND_INCREMENT[level])
    else:
        raise ValueError(f"unsupported_scenario:{plan['scenario']}")
    event["start_bin"] = int(first_bin + block[0])
    event["end_bin"] = int(first_bin + block[-1])
    rows = target.loc[block].copy()
    rows.insert(0, "bin", first_bin + block)
    rows.insert(0, "event_id", plan["event_id"])
    return event, rows.reset_index(drop=True)


# ---------- row side: server P02/P04 ----------

def _iso(value) -> str | None:
    return None if pd.isna(value) else pd.Timestamp(value).isoformat(timespec="milliseconds")


def _raw(row) -> dict:
    return {"transaction_id": row.transactionId, "process_id": row.processId, "process_hub_id": row.processHubId,
            "depend_process_id": None if pd.isna(row.dependProcessId) else row.dependProcessId,
            "retry_count": None if pd.isna(row.retryCount) else int(row.retryCount), "adapter_type": row.adapterType,
            "channel_id": row.channelId, "status": row.status, "start_time_raw": _iso(row.startTime),
            "end_time_raw": _iso(row.endTime), "total_count": None if pd.isna(row.totalCount) else int(row.totalCount),
            "success_count": None if pd.isna(row.successCount) else int(row.successCount),
            "error_count": None if pd.isna(row.errorCount) else int(row.errorCount)}


P02_VARIANTS = ("relaxed_parent", "server")


def server_profile_inject(train: pd.DataFrame, rows: pd.DataFrame, transactions: pd.DataFrame, *, scenario: str,
                          severity: int, seed: int, target_rows: int, variant: str = "relaxed_parent") -> dict:
    """Server P02/P04 on `rows` (evaluation normal rows with their parent transactions).
    variant='server': the server generator unchanged (P02 rejects a delay that would end after the parent transaction
    or a dependent row; on this data that rejects most rows). variant='relaxed_parent' (default, P02 only): the same
    formula — END += max(1, train median elapsed of the adapter) x (delay multiplier - 1) — without the parent/dependency
    limit and without the server's count-contract and duplicate/time-basis checks; rows are drawn with a seeded
    permutation. P04 always uses the server generator.
    Returns {'changes': DataFrame(uid, field, before, after), 'summary': {...}} — the caller applies the changes."""
    from trainer import synthetic_generation as generation
    from trainer import synthetic_profiles as profiles

    if variant not in P02_VARIANTS:
        raise ValueError("invalid_variant")
    profile = profiles.PROFILES["esb-process-research-v1"]
    fit = generation.fit_generator([{"split": "train", "raw": _raw(r)} for r in train.itertuples(index=False)])
    if scenario == "P02" and variant == "relaxed_parent":
        return _relaxed_delay(rows, fit, profile, severity=severity, seed=seed, target_rows=target_rows)
    ident = ["transactionId", "processHubId", "retryCount"]
    tx = transactions.drop_duplicates(ident, keep=False).copy()
    tx_lookup = {(a, b, None if pd.isna(c) else int(c)): r for (a, b, c), r in
                 zip(zip(tx["transactionId"].astype("object"), tx["processHubId"].astype("object"), tx["retryCount"]),
                     tx.itertuples(index=False))}
    payload, uids = [], []
    for row in rows.itertuples(index=False):
        raw = _raw(row)
        parent = tx_lookup.get((raw["transaction_id"], raw["process_hub_id"], raw["retry_count"]))
        entry = {"rowId": str(row.uid), "split": "test", "raw": raw}
        if parent is not None:
            entry["parent"] = {"rowId": f"tx:{row.uid}", "raw": {
                "transaction_id": parent.transactionId, "process_hub_id": parent.processHubId,
                "retry_count": None if pd.isna(parent.retryCount) else int(parent.retryCount),
                "interface_id": parent.interfaceId, "start_time_raw": _iso(parent.startTime), "end_time_raw": _iso(parent.endTime)}}
        payload.append(entry)
        uids.append(row.uid)
    result = generation.generate(payload, fit, profile, scenario=scenario, severity=severity, seed=seed, target_rows=target_rows)
    changes = pd.DataFrame([{"uid": int(item["rowId"]), "field": item["field"], "before": item["before"], "after": item["after"]}
                            for item in result["changes"]])
    reasons = pd.Series([item["reason"] for item in result["rejects"]]).value_counts().to_dict() if result["rejects"] else {}
    return {"changes": changes, "summary": {"status": result["status"], "reason": result["reason"],
                                            "generated": result.get("generatedCount"), "rejected": result.get("rejectedCount"),
                                            "ineligible": result.get("ineligibleCount"), "rejectReasons": reasons,
                                            "generatorVersion": result["generatorVersion"], "variant": "server"}}


def _relaxed_delay(rows: pd.DataFrame, fit: dict, profile: dict, *, severity: int, seed: int, target_rows: int) -> dict:
    medians = fit["adapterDurationMs"]
    multiplier = profile["delayMultipliers"][severity - 1]
    eligible = rows["startTime"].notna() & rows["endTime"].notna() & (rows["status"].astype("object") == "S") &         rows["adapterType"].astype("object").isin(list(medians))
    candidates = rows.index[eligible.to_numpy()]
    rng = np.random.default_rng(seed)
    selected = rng.permutation(len(candidates))[:target_rows]
    records = []
    for position in selected:
        row = rows.loc[candidates[position]]
        delta = max(1, medians[str(row["adapterType"])]) * (multiplier - 1)
        after = row["endTime"] + pd.Timedelta(milliseconds=delta)
        records.append({"uid": int(row["uid"]), "field": "end_time_raw", "before": _iso(row["endTime"]), "after": _iso(after)})
    return {"changes": pd.DataFrame(records, columns=["uid", "field", "before", "after"]),
            "summary": {"status": "generated" if records else "generation_failed", "reason": None,
                        "generated": len(records), "rejected": 0, "ineligible": int((~eligible).sum()), "rejectReasons": {},
                        "generatorVersion": "relaxed_parent", "variant": "relaxed_parent", "delayMultiplier": multiplier}}


def apply_server_changes(rows: pd.DataFrame, changes: pd.DataFrame, event_id: str) -> pd.DataFrame:
    """Apply server change records to a `realize.prepare_rows` frame (END or total_count) with labels."""
    from .. import realize

    frame = rows.copy()
    if not len(changes):
        return frame
    position = pd.Series(frame.index, index=frame["uid"])
    for change in changes.itertuples(index=False):
        index = position[change.uid]
        if change.field == "end_time_raw":
            frame.loc[index, "endTime"] = pd.Timestamp(change.after).tz_localize(None) if pd.Timestamp(change.after).tzinfo else pd.Timestamp(change.after)
            realize._refresh_bins(frame, [index])
            realize._mark(frame, [index], event_id, "endTime")
        elif change.field == "total_count":
            frame.loc[index, "totalCount"] = float(change.after)
            realize._mark(frame, [index], event_id, "totalCount")
    frame["injected"] = frame["event_id"].notna()
    return frame
