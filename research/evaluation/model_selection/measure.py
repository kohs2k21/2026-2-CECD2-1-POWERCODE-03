"""Aggregate-only measurements before model evaluation: (a) split plans, (b) row-input B feasibility.

Writes one JSON of counts/quantiles (no row values, no message bodies). Paths and split dates come from arguments:

    python -m research.evaluation.model_selection.measure --process <PROCESS.csv> --transaction <TRANSACTION.csv> \
        --splits <splits.json> --output <out.json>

`splits.json` = {"plans": {"<name>": {"train": [...], "tune": [...], "eval": [...], "excluded": [...]}}} (kept outside Git).
"""
from __future__ import annotations

import argparse
import json
import time
from pathlib import Path

import numpy as np
import pandas as pd
from scipy.stats import spearmanr

from . import _paths, data, windows

_paths.ensure()
import trend_aggregation as ta  # noqa: E402

LOOKBACK = ta.DEFAULT_LOOKBACK_MINUTES


def _quantiles(values: pd.Series | np.ndarray) -> dict:
    array = np.asarray(values, dtype="float64")
    array = array[np.isfinite(array)]
    if not len(array):
        return {"n": 0}
    q = np.quantile(array, [0, .5, .95, .99, 1])
    return {"n": int(len(array)), "min": float(q[0]), "median": float(q[1]), "p95": float(q[2]), "p99": float(q[3]),
            "max": float(q[4]), "distinct": int(len(np.unique(array)))}


def _minute_arrays(agg: ta.Aggregation, first: int, until: int):
    """Per key arrays over [first, until): arrivals and activity; plus global activity."""
    size = until - first
    per_key, any_active = {}, np.zeros(size, dtype=bool)
    for key, counts in agg.bins.items():
        arrivals, active = np.zeros(size, dtype=np.int64), np.zeros(size, dtype=bool)
        for index_bin, item in counts.items():
            if first <= index_bin < until:
                arrivals[index_bin - first] += item.arrivals
                active[index_bin - first] |= item.active
        per_key[key] = (arrivals, active)
        any_active |= active
    return per_key, any_active


def _window_sum(values: np.ndarray, lookback: int) -> np.ndarray:
    """out[t] = sum(values[t-W:t]) for t in [W, len]; index t maps to tick = first + t."""
    cumulative = np.concatenate([[0], np.cumsum(values)])
    return cumulative[lookback:] - cumulative[:-lookback]


def measure_plan(frame: pd.DataFrame, agg: ta.Aggregation, plan: dict, lookback: int = LOOKBACK) -> dict:
    split = data.validate_split(plan)
    segment = data.assign_segments(frame, split)
    status_s = frame["status"].astype("object") == "S"
    key = frame["adapterType"].astype("object") + "\u0001" + frame["processId"].astype("object")
    result: dict = {"segments": {}}
    keys_all, keys_s, rows_by_key = {}, {}, {}
    for name in data.SEGMENTS:
        in_seg = (segment == name).to_numpy()
        keys_all[name] = set(key[in_seg].dropna())
        keys_s[name] = set(key[in_seg & status_s.to_numpy()].dropna())
        rows_by_key[name] = key[in_seg & status_s.to_numpy()].value_counts()
        result["segments"][name] = {"days": split[name], "rows": int(in_seg.sum()), "sRows": int((in_seg & status_s).sum()),
                                    "keysAllRows": len(keys_all[name]), "keysSRows": len(keys_s[name])}
    overlap = {}
    for later in ("tune", "eval"):
        common = keys_s[later] & keys_s["train"]
        weighted = rows_by_key[later][rows_by_key[later].index.isin(keys_s["train"])].sum()
        overlap[f"{later}_vs_train"] = {"keys": len(keys_s[later]), "keysAlsoInTrain": len(common),
                                        "keysNotInTrain": len(keys_s[later] - keys_s["train"]),
                                        "sRowShareWithKeyInTrain": float(weighted / max(1, rows_by_key[later].sum()))}
    result["keyOverlap"] = overlap
    # time-series eligibility (server rule: reference needs >= 60 active bins in training; evaluation also >= 60 here)
    ranges = {name: windows.day_bin_range(split[name]) for name in ("train", "tune", "eval") if split[name]}
    first_all = min(r[0] for rs in ranges.values() for r in rs) - lookback
    until_all = max(r[1] for rs in ranges.values() for r in rs)
    per_key, any_active = _minute_arrays(agg, first_all, until_all)
    coverage = ta.training_coverage(agg)

    def active_in(active, name):
        return int(sum(active[a - first_all:b - first_all].sum() for a, b in ranges.get(name, [])))

    eligible, tick_estimate, tick_detail = [], 0, {"coverageOk": 0, "trafficOk": 0}
    eligible_tune = 0
    for k, (arrivals, active) in per_key.items():
        train_active, eval_active = active_in(active, "train"), active_in(active, "eval")
        if train_active < ta.MIN_REFERENCE_ACTIVE_BINS:
            continue
        if "tune" in ranges and active_in(active, "tune") >= ta.MIN_REFERENCE_ACTIVE_BINS:
            eligible_tune += 1
        if eval_active < ta.MIN_REFERENCE_ACTIVE_BINS:
            continue
        eligible.append(k)
        sums = _window_sum(arrivals, lookback)  # sums[i] = window ending at tick first_all + lookback + i

        def ticks_of(name):
            out = []
            for a, b in ranges[name]:
                for tick in range(a + 1, b + 1):
                    if coverage.covers(tick - lookback, tick):
                        out.append(tick)
            return np.asarray(out, dtype=np.int64)

        train_ticks = ticks_of("train")
        expected = float(np.median(sums[train_ticks - first_all - lookback])) if len(train_ticks) else 0.0
        eval_ticks = ticks_of("eval")
        tick_detail["coverageOk"] += len(eval_ticks)
        window_arrivals = sums[eval_ticks - first_all - lookback]
        ok = (window_arrivals >= ta.MIN_TRAFFIC) | (expected >= ta.MIN_TRAFFIC)
        tick_detail["trafficOk"] += int(ok.sum())
        tick_estimate += int(ok.sum())
    result["timeSeries"] = {"lookbackMinutes": lookback, "keysTrainActive60": int(sum(
        active_in(a, "train") >= 60 for _, a in per_key.values())), "keysEvalEligible": len(eligible),
        "keysTuneEligible": eligible_tune,
        "evalTicksEstimate": tick_estimate, "evalTicksDetail": tick_detail,
        "note": "ticks = window fully covered (global-activity coverage) and traffic rule; history rule assumed met"}
    # adapter elapsed medians per segment
    medians = {}
    for name in ("train", "tune", "eval"):
        in_seg = (segment == name) & status_s
        grouped = frame.loc[in_seg, ["adapterType", "elapsed_ms"]].dropna()
        stats = grouped.groupby(grouped["adapterType"].astype("object"))["elapsed_ms"].agg(["median", "size"])
        medians[name] = stats[stats["size"] >= 30]["median"].to_dict()
    ratio = {}
    for adapter in sorted(set().union(*[set(v) for v in medians.values()])):
        values = {name: medians[name][adapter] for name in medians if adapter in medians[name]}
        if len(values) >= 2 and min(values.values()) > 0:
            ratio[adapter] = {"medians": values, "maxOverMin": float(max(values.values()) / min(values.values()))}
    result["adapterElapsedMedian"] = ratio
    return result


def _moves(values: pd.Series, groups: pd.Series) -> dict:
    frame = pd.DataFrame({"v": values, "g": groups.astype("object")}).dropna()
    mad = frame.groupby("g")["v"].agg(lambda s: float(np.median(np.abs(s - np.median(s)))))
    sizes = frame.groupby("g").size()
    big = sizes[sizes >= 30].index
    return {"adaptersWith30Rows": int(len(big)), "adaptersMadPositive": int((mad[big] > 0).sum()),
            "rowsInMadPositiveAdapters": float(sizes[big][mad[big] > 0].sum() / max(1, sizes.sum()))}


def _spearman(a: pd.Series, b: pd.Series) -> float | None:
    both = pd.DataFrame({"a": a, "b": b}).dropna()
    both = both[np.isfinite(both["a"]) & np.isfinite(both["b"])]
    if len(both) < 3:
        return None
    return float(spearmanr(both["a"], both["b"]).statistic)


def measure_input_b(frame: pd.DataFrame, transactions: pd.DataFrame, train_mask: pd.Series) -> dict:
    s_rows = frame["status"].astype("object") == "S"
    elapsed = frame["elapsed_ms"]
    adapters = frame["adapterType"]
    out: dict = {"sRows": int(s_rows.sum())}
    # 1. key-centered elapsed
    centered, info = data.key_centered_elapsed(frame, train_mask & s_rows)
    out["keyCenteredElapsed"] = {"fit": "train segment S rows", **info, "computable": float(centered[s_rows].notna().mean()),
                                 "distribution": _quantiles(centered[s_rows]), "moves": _moves(centered[s_rows], adapters[s_rows]),
                                 "spearmanWithElapsed": _spearman(centered[s_rows], elapsed[s_rows]),
                                 "knownAtDecision": "yes: own END-START minus a training constant"}
    # 2. predecessor gap
    gap, found = data.predecessor_gap(frame)
    has_dep = frame["dependProcessId"].notna()
    out["predecessorGap"] = {"sRowsWithDependId": float((s_rows & has_dep).sum() / max(1, s_rows.sum())),
                             "foundAmongSRowsWithDependId": float(found[s_rows & has_dep].mean()) if (s_rows & has_dep).any() else None,
                             "foundAmongAllSRows": float(found[s_rows].mean()),
                             "negativeShareOfFound": float((gap[s_rows & found] < 0).mean()) if (s_rows & found).any() else None,
                             "distribution": _quantiles(gap[s_rows & found]),
                             "moves": _moves(gap[s_rows & found], adapters[s_rows & found]),
                             "spearmanWithElapsed": _spearman(gap[s_rows & found], elapsed[s_rows & found]),
                             "knownAtDecision": "yes if the predecessor row was already stored: it ended before this row started"}
    # 3. share of transaction total
    total, source = data.transaction_total_ms(frame, transactions)
    share = elapsed / total.where(total > 0)
    ok = s_rows & share.notna() & np.isfinite(share)
    out["transactionShare"] = {"computable": float(ok.sum() / max(1, s_rows.sum())),
                               "sourceCounts": source[s_rows].value_counts().to_dict(),
                               "shareAbove1": float((share[ok] > 1).mean()) if ok.any() else None,
                               "distribution": _quantiles(share[ok]), "moves": _moves(share[ok], adapters[ok]),
                               "spearmanWithElapsed": _spearman(share[ok], elapsed[ok]),
                               "knownAtDecision": "no in general: needs the transaction end (after later processes finish)"}
    # extra candidates
    tx = transactions
    ident = ["transactionId", "processHubId", "retryCount"]
    unique = tx.drop_duplicates(ident, keep=False)
    tx_start = pd.Series(unique["startTime"].to_numpy(),
                         index=pd.MultiIndex.from_arrays([unique[c].astype("object") for c in ident]))
    key = pd.MultiIndex.from_arrays([frame[c].astype("object") for c in ident])
    start = pd.Series(tx_start.reindex(key).to_numpy(), index=frame.index)
    offset = (frame["startTime"] - pd.to_datetime(start)).dt.total_seconds() * 1000
    ok = s_rows & offset.notna()
    out["extra"] = {"startOffsetFromTransactionStart": {
        "computable": float(ok.sum() / max(1, s_rows.sum())), "negativeShare": float((offset[ok] < 0).mean()) if ok.any() else None,
        "distribution": _quantiles(offset[ok]), "moves": _moves(offset[ok], adapters[ok]),
        "spearmanWithElapsed": _spearman(offset[ok], elapsed[ok]),
        "knownAtDecision": "yes: transaction start and own start precede this row's end"}}
    pred_elapsed = _predecessor_elapsed(frame)
    ratio = elapsed / pred_elapsed.where(pred_elapsed > 0)
    ok = s_rows & ratio.notna() & np.isfinite(ratio)
    out["extra"]["elapsedOverPredecessorElapsed"] = {
        "computable": float(ok.sum() / max(1, s_rows.sum())), "distribution": _quantiles(ratio[ok]),
        "moves": _moves(ratio[ok], adapters[ok]), "spearmanWithElapsed": _spearman(ratio[ok], elapsed[ok]),
        "knownAtDecision": "yes if the predecessor row was already stored"}
    return out


def _predecessor_elapsed(frame: pd.DataFrame) -> pd.Series:
    ident = ["transactionId", "processHubId", "retryCount"]
    right = frame[ident + ["processId", "elapsed_ms"]].copy()
    for column in ("transactionId", "processHubId", "processId"):
        right[column] = right[column].astype("object")
    right = right.drop_duplicates(ident + ["processId"], keep=False).rename(columns={"processId": "dependProcessId",
                                                                                     "elapsed_ms": "_pe"})
    left = frame[ident + ["dependProcessId"]].copy()
    for column in ("transactionId", "processHubId", "dependProcessId"):
        left[column] = left[column].astype("object")
    left["_row"] = np.arange(len(frame))
    merged = left.merge(right, on=ident + ["dependProcessId"], how="left").sort_values("_row")
    return pd.Series(merged["_pe"].to_numpy(), index=frame.index)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--process", type=Path, required=True)
    parser.add_argument("--transaction", type=Path)
    parser.add_argument("--splits", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--input-b-plan", help="plan whose train segment fits the key medians for input B")
    args = parser.parse_args()
    plans = json.loads(args.splits.read_text(encoding="utf-8"))["plans"]
    started = time.perf_counter()
    frame = data.read_process(args.process)
    timing = {"readProcessSec": round(time.perf_counter() - started, 1)}
    agg = windows.aggregate_fast(frame)
    timing["aggregateSec"] = round(time.perf_counter() - started, 1)
    report = {"rows": int(len(frame)), "plans": {}}
    for name, plan in plans.items():
        report["plans"][name] = measure_plan(frame, agg, plan)
    timing["plansSec"] = round(time.perf_counter() - started, 1)
    if args.transaction:
        transactions = data.read_transaction(args.transaction)
        timing["readTransactionSec"] = round(time.perf_counter() - started, 1)
        plan_name = args.input_b_plan or next(iter(plans))
        train_mask = data.assign_segments(frame, plans[plan_name]) == "train"
        report["inputB"] = {"plan": plan_name, "transactionRows": int(len(transactions)),
                            "transactionKeyDuplicates": int(transactions.duplicated(
                                ["transactionId", "processHubId", "retryCount"], keep=False).sum()),
                            **measure_input_b(frame, transactions, train_mask)}
    timing["totalSec"] = round(time.perf_counter() - started, 1)
    report["timing"] = timing
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    print(json.dumps(timing))


if __name__ == "__main__":
    main()
