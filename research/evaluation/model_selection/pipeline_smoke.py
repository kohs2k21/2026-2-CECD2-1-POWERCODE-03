"""End-to-end wiring check without models: read -> split -> aggregate -> plan -> inject (Numalogic in the generation env,
local benchmark, ADBench, server P02/P04) -> realize -> rule/z baselines -> metrics. Numbers are for checking that the
pipeline runs, not results.

    python -m research.evaluation.model_selection.pipeline_smoke --process <PROCESS.csv> --transaction <TRANSACTION.csv> \
        --splits <splits.json> --plan <name> --top-keys 2 --gen-python <generation venv python> --out <runs dir>
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from pathlib import Path

import numpy as np
import pandas as pd

from . import _paths, baselines, data, events, metrics, realize, windows
from .generators import adbench, local_benchmark

_paths.ensure()
import trend_aggregation as ta  # noqa: E402

MAIN_CELLS = [(t, l) for t in ("sudden_spike_count", "sudden_spike_count_elapsed", "zero_drop", "gradual_drift")
              for l in ("hard", "medium", "easy")]
REFERENCE_CELLS = [("feature_mismatch_window", "medium")]  # fail-rate fixed-value variant, reference only
WINDOW_CELLS = MAIN_CELLS + REFERENCE_CELLS


def _ticks_labels(ticks: pd.DataFrame, event_table: pd.DataFrame, lookback: int) -> np.ndarray:
    injected = np.zeros(len(ticks), dtype=bool)
    for event in event_table.itertuples(index=False):
        mask = (ticks["adapter"] == event.adapter) & (ticks["process"] == event.process) & \
            (ticks["tick"] - lookback <= event.end_bin) & (ticks["tick"] > event.start_bin)
        injected |= mask.to_numpy()
    return injected


def _window_scores(agg, coverage, reference, ranges, rules, event_table, lookback):
    ticks = windows.segment_ticks(agg, coverage, reference, ranges)
    ready = ticks[ticks["not_ready"].isna()].reset_index(drop=True)
    ready["injected"] = _ticks_labels(ready, event_table, lookback)
    rule = rules.scores(ready)
    ready["score_rule"] = rule["rule_any"].to_numpy()
    ready["score_z"] = baselines.robust_z_max(ready)
    return ticks, ready


def _event_frame(event_table: pd.DataFrame) -> pd.DataFrame:
    return event_table.rename(columns={"start_bin": "start_tick", "end_bin": "end_tick"})


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--process", type=Path, required=True)
    parser.add_argument("--transaction", type=Path, required=True)
    parser.add_argument("--splits", type=Path, required=True)
    parser.add_argument("--plan", required=True)
    parser.add_argument("--top-keys", type=int, default=2)
    parser.add_argument("--gen-python", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--seed", type=int, default=11)
    parser.add_argument("--magnitude", choices=("rescaled", "native"), default="rescaled")
    args = parser.parse_args()
    started = time.perf_counter()
    timing = {}
    protocol = _paths.load_protocol()
    lookback = protocol["windowFrame"]["lookbackMinutes"]
    plan = json.loads(args.splits.read_text(encoding="utf-8"))["plans"][args.plan]
    split = data.validate_split(plan)
    days = split["train"] + split["tune"] + split["eval"]
    frame = data.read_process(args.process, days=days)
    timing["read"] = round(time.perf_counter() - started, 1)
    segment = data.assign_segments(frame, split)
    s_eval = frame[(segment == "eval") & (frame["status"].astype("object") == "S")]
    top = s_eval.groupby([s_eval["adapterType"].astype("object"), s_eval["processId"].astype("object")]).size()
    keys = list(top.sort_values(ascending=False).index[:args.top_keys])
    in_keys = pd.Series([k in set(keys) for k in zip(frame["adapterType"].astype("object"), frame["processId"].astype("object"))],
                        index=frame.index)
    frame, segment = frame[in_keys], segment[in_keys]
    report = {"note": "pipeline check only — not results", "plan": args.plan, "keys": len(keys), "rows": int(len(frame)),
              "rowsBySegment": segment.value_counts().to_dict()}
    agg = windows.aggregate_fast(frame)
    coverage = ta.training_coverage(agg)
    train_ranges, eval_ranges = windows.day_bin_range(split["train"]), windows.day_bin_range(split["eval"])
    reference = windows.fit_reference(agg, coverage, train_ranges, lookback)
    train_ticks = windows.segment_ticks(agg, coverage, reference, train_ranges)
    eval_ticks = windows.segment_ticks(agg, coverage, reference, eval_ranges)
    report["ticks"] = {"train": int(len(train_ticks)), "trainReady": int(train_ticks["not_ready"].isna().sum()),
                       "eval": int(len(eval_ticks)), "evalReady": int(eval_ticks["not_ready"].isna().sum())}
    timing["aggregate"] = round(time.perf_counter() - started, 1)
    # ---- plan + Numalogic (generation env, files only) ----
    work = args.out
    work.mkdir(parents=True, exist_ok=True)
    eval_mask = (segment == "eval").to_numpy()
    eval_bins = windows.bin_table(windows.aggregate_fast(frame[eval_mask]))
    train_bins = windows.bin_table(windows.aggregate_fast(frame[(segment == "train").to_numpy()]))
    train_bins.to_parquet(work / "train_bins.parquet", index=False)
    plan_table = events.plan_events(eval_ticks, WINDOW_CELLS, ratio=protocol["injection"]["ratioOfScorableKeyMinutes"],
                                    seed=args.seed, guard=protocol["injection"]["guardMinutes"],
                                    balance=protocol["injection"]["balance"],
                                    min_per_cell=protocol["injection"]["minEventsPerCell"])
    report["plan"] = events.plan_summary(plan_table)
    eval_bins.to_parquet(work / "eval_bins.parquet", index=False)
    plan_table.to_parquet(work / "plan.parquet", index=False)
    command = [str(args.gen_python), "-m", "research.evaluation.model_selection.generators.numalogic_gen",
               "--bins", str(work / "eval_bins.parquet"), "--plan", str(work / "plan.parquet"),
               "--out-target", str(work / "target.parquet"), "--out-events", str(work / "events.parquet"),
               "--magnitude", args.magnitude, "--reference-bins", str(work / "train_bins.parquet")]
    completed = subprocess.run(command, cwd=_paths.REPO, capture_output=True, text=True, check=False)
    if completed.returncode != 0:
        raise RuntimeError("numalogic_gen failed: " + completed.stderr[-2000:])
    report["numalogicRun"] = json.loads(completed.stdout.strip().splitlines()[-1])
    timing["numalogic"] = round(time.perf_counter() - started, 1)
    event_table = pd.read_parquet(work / "events.parquet")
    targets = pd.read_parquet(work / "target.parquet")
    report["events"] = {"byVariant": event_table["variant"].value_counts().to_dict(),
                        "byMagnitude": event_table["magnitude"].value_counts().to_dict(),
                        "scaleBasis": event_table["scale_basis"].value_counts().to_dict(),
                        "directionForced": int(event_table["direction_forced"].fillna(False).sum()),
                        "notes": event_table["note"].replace("", np.nan).dropna().value_counts().to_dict(),
                        "nativeSigma": metrics.seed_range(event_table["native_sigma"])}
    # count cells: the planned multiple is the target, the realized multiple can be smaller in busy minutes (review 3/4)
    multiple = event_table.dropna(subset=["realized_multiple"])
    report["events"]["realizedMultipleByCell"] = (
        multiple.groupby(["type", "level"])["realized_multiple"].describe(percentiles=[.1, .5, .9]).round(3)
        .reset_index().to_dict("records") if len(multiple) else [])
    # ---- realize on evaluation rows ----
    rows = realize.prepare_rows(frame[eval_mask])
    realized = realize.realize(rows, event_table, targets, seed=args.seed)
    gap = realize.realized_gap(realized.rows, event_table, targets)
    gap = gap.merge(event_table[["event_id", "type"]], on="event_id")
    report["realize"] = {"cloned": int(sum(e["cloned"] for e in realized.log)), "removed": int(len(realized.removed)),
                         "elapsedScaled": int(sum(e["elapsedScaled"] for e in realized.log)),
                         "elapsedStartShifted": int(sum(e["elapsedStartShifted"] for e in realized.log)),
                         "startOutsideBlock": int(sum(e["startOutsideBlock"] for e in realized.log)),
                         "completionsDelayed": int(sum(e["completionsDelayed"] for e in realized.log)),
                         "failuresSet": int(sum(e["failuresSet"] for e in realized.log)),
                         "unrealizedBins": int(sum(len(e["unrealized"]) for e in realized.log)),
                         "unrealizedReasons": pd.Series([u["reason"] for e in realized.log for u in e["unrealized"]],
                                                        dtype="object").value_counts().to_dict(),
                         "gapByTypeChannel": gap.groupby(["type", "channel"]).agg(
                             events=("event_id", "nunique"), medianRelDiff=("medianRelDiff", "median"),
                             maxRelDiff=("maxRelDiff", "max"), missingRealizedBins=("missingRealized", "sum"),
                             meanAbsDiff=("meanAbsDiff", "mean")).reset_index().to_dict("records")}
    timing["realize"] = round(time.perf_counter() - started, 1)
    # ---- window frame after injection: rules and z baselines ----
    rebuilt = pd.concat([frame[~eval_mask], realized.rows[frame.columns.intersection(realized.rows.columns)]], ignore_index=True)
    agg_after = windows.aggregate_fast(rebuilt)
    # coverage stays the one computed BEFORE injection (a zero drop must not turn minutes into unknown coverage)
    rules = baselines.WindowRules.fit(train_ticks, reference.table)
    _, ready = _window_scores(agg_after, coverage, reference, eval_ranges, rules, event_table, lookback)
    # real failures: windows touching a non-S row (all rows before injection, previous day included) are excluded
    ready["excluded"] = windows.failure_window_flag(frame, ready, lookback)
    days_eval = len(split["eval"])
    window_report = {"thresholdSegment": "eval — wiring check only; the main evaluation fits thresholds on the tuning "
                                         "segment (evaluate.fit_thresholds) and scores eval with them (evaluate.score_eval)",
                     "units": int(len(ready)), "injectedUnits": int(ready["injected"].sum()),
                     "excludedUnits": int(ready["excluded"].sum()),
                     "excludedInjectedUnits": int((ready["excluded"] & ready["injected"]).sum())}
    budget_rule = protocol["scoring"]["budgetRule"]

    def budgeted(units):
        found = metrics.threshold_for_budget(units, per_day=budget_rule["episodesPerDay"], days=days_eval,
                                             max_alert_share=budget_rule["maxAlertShare"],
                                             gap_minutes=protocol["scoring"]["groupingGapMinutes"])
        scored = metrics.event_recall(_event_frame(event_table), metrics.alerts_at(units, found["threshold"]), lookback)
        return found, scored

    keep = ("episodes", "episodesPerDay", "alertShareNonInjected", "stoppedBy", "episodeBudgetBinding", "excludedUnits")
    for name in ("score_rule", "score_z"):
        units = ready.rename(columns={name: "score"})[["adapter", "process", "tick", "score", "injected", "excluded"]]
        found, scored = budgeted(units)
        window_report[name] = {"prAuc": metrics.pr_auc(ready["injected"].astype(int), units["score"], ready["excluded"]),
                               "recallAt1pct": metrics.recall_at_rate(ready["injected"].astype(int), units["score"], 0.01,
                                                                      ready["excluded"])["recall"],
                               "budget": {k: found[k] for k in keep},
                               "excludedAlerts": metrics.excluded_alerts(units, found["threshold"])["excludedAlerts"],
                               "eventRecallOverall": float(scored["detected"].mean()) if len(scored) else None,
                               "eventRecall": metrics.summarize_events(scored, ["type"]).to_dict("records")}
    window_report["random"] = {}
    for seed in protocol["seeds"]:
        rnd = ready.assign(score=metrics.random_scores(len(ready), seed))[["adapter", "process", "tick", "score", "injected",
                                                                           "excluded"]]
        found, scored = budgeted(rnd)
        window_report["random"][str(seed)] = {"eventRecall": float(scored["detected"].mean()) if len(scored) else None,
                                              **{k: found[k] for k in keep}}
    report["windowFrame"] = window_report
    timing["window"] = round(time.perf_counter() - started, 1)
    # ---- row frame: rule on rows after injection (S rows and injected rows) ----
    train_rows = frame[(segment == "train").to_numpy() & (frame["status"].astype("object") == "S").to_numpy()]
    row_rule = baselines.RowRule.fit(train_rows["adapterType"], train_rows["elapsed_ms"])
    scored_rows = realized.rows[realized.rows["elapsed_ms"].notna()].copy()
    scored_rows = scored_rows[(scored_rows["status"] == "S") | scored_rows["injected"]]
    scored_rows["score"] = row_rule.score(scored_rows["adapterType"], scored_rows["elapsed_ms"])
    labels = scored_rows["injected"].astype(int)
    # rows only touched indirectly (predecessor removed or re-timed) are neither normal nor injected: excluded
    row_excluded = scored_rows["uid"].isin(realized.indirect["uid"]).to_numpy()
    units = metrics.row_units(scored_rows[~row_excluded], scored_rows["score"][~row_excluded])
    budget = metrics.threshold_for_budget(units, per_day=budget_rule["episodesPerDay"], days=days_eval,
                                          max_alert_share=budget_rule["maxAlertShare"])
    row_alerts = metrics.row_alert_ticks(scored_rows, scored_rows["score"], budget["threshold"])
    row_events = metrics.event_recall(_event_frame(event_table), row_alerts, lookback)
    report["rowFrame"] = {"rows": int(len(scored_rows)), "injectedRows": int(labels.sum()),
                          "indirectRows": int(len(realized.indirect)), "excludedRows": int(row_excluded.sum()),
                          "prAuc": metrics.pr_auc(labels, scored_rows["score"], row_excluded),
                          "recallAt1pct": metrics.recall_at_rate(labels, scored_rows["score"], 0.01, row_excluded)["recall"],
                          "ruleFires": int((scored_rows["score"] > 1).sum()),
                          "budget": {k: budget[k] for k in keep},
                          "eventRecall": metrics.summarize_events(row_events, ["type"]).to_dict("records")}
    # input B on the frame as scored (after injection) vs before: successors of stretched rows get new gaps
    train_part = frame[~eval_mask]
    before_b, _ = data.input_b(frame, pd.Series((segment == "train").to_numpy(), index=frame.index))
    carried = [*frame.columns, "uid", "clone_of"]
    combined = pd.concat([train_part.assign(uid=train_part.index.astype("int64"), clone_of=pd.NA),
                          realized.rows[carried]], ignore_index=True)
    combined["clone_of"] = combined["clone_of"].astype("Int64")
    combined_train = pd.Series(np.r_[(segment[~eval_mask] == "train").to_numpy(), np.zeros(len(realized.rows), bool)],
                               index=combined.index)
    after_b, after_state = data.input_b(combined, combined_train, removed=realized.removed)
    uid_after = pd.Series(np.r_[np.full(len(train_part), -10**12), realized.rows["uid"].to_numpy()], index=combined.index)
    gaps_after = pd.Series(after_b["predecessor_gap_ms"].to_numpy(), index=uid_after.loc[after_b.index].to_numpy())
    eval_uid = pd.Series(frame.index, index=frame.index)[eval_mask]
    gaps_before = before_b["predecessor_gap_ms"].reindex(eval_uid.index)
    gaps_before.index = eval_uid.to_numpy()
    common = gaps_before.dropna().index.intersection(gaps_after.index)
    report["inputB"] = {"columns": list(after_b.columns), "rows": int(len(after_b)),
                        "noPredecessorShare": after_state["noPredecessorShare"],
                        "clonesInherited": after_state["clonesInherited"],
                        "evalRowsGapChangedByInjection": int((gaps_before.loc[common] != gaps_after.loc[common]).sum()),
                        "negativeGapShare": float((after_b["predecessor_gap_ms"] < 0).mean())}
    timing["row"] = round(time.perf_counter() - started, 1)
    # ---- ADBench on input A (anomaly vectors only) ----
    s_mask = (frame["status"].astype("object") == "S")
    matrix, state = data.input_a(frame[s_mask], (segment[s_mask] == "train"))
    eval_matrix = matrix[(segment[s_mask].loc[matrix.index] == "eval").to_numpy()].to_numpy(dtype="float64")
    adbench_report = {"inputA": {"rows": int(len(matrix)), "evalRows": int(len(eval_matrix)),
                                 "variableColumnsInEval": int((np.ptp(eval_matrix, axis=0) > 1e-12).sum())}}
    fit_rows = protocol["injection"]["adbench"]["fitRows"]
    for mode in ("local", "global", "cluster"):
        out = adbench.generate_anomalies(eval_matrix, 50, mode=mode, seed=args.seed, fit_rows=fit_rows)
        adbench_report[mode] = {"anomalies": int(len(out["anomalies"])), "variableColumns": out["variableColumns"],
                                "elapsedCenteredMedian": float(np.median(out["anomalies"][:, 4]))}
    np.save(work / "adbench_reference.npy", eval_matrix)
    command = [str(args.gen_python), "-m", "research.evaluation.model_selection.generators.adbench", "--reference",
               str(work / "adbench_reference.npy"), "--count", "50", "--mode", "dependency", "--seed", str(args.seed),
               "--fit-rows", str(fit_rows), "--output", str(work / "adbench_dependency")]
    dep_started = time.perf_counter()
    completed = subprocess.run(command, cwd=_paths.REPO, capture_output=True, text=True, check=False)
    adbench_report["dependency"] = {"returncode": completed.returncode, "seconds": round(time.perf_counter() - dep_started, 1)}
    if completed.returncode == 0:
        anomalies = np.load(work / "adbench_dependency.npy")
        adbench_report["dependency"].update(anomalies=int(len(anomalies)), finite=bool(np.isfinite(anomalies).all()))
    else:
        adbench_report["dependency"]["error"] = completed.stderr.strip().splitlines()[-1][:300] if completed.stderr else ""
    report["adbench"] = adbench_report
    timing["adbench"] = round(time.perf_counter() - started, 1)
    # ---- local benchmark: window events + server P02/P04 ----
    from .generators import numalogic_gen

    local_events = []
    for index, scenario in enumerate(("time_burst", "input_stop", "gradual_degradation")):
        item = plan_table.iloc[index]
        series = numalogic_gen.dense_series(eval_bins, item["adapter"], item["process"])
        event, target = local_benchmark.window_event(series, {"event_id": f"L{index}", "adapter": item["adapter"],
                                                              "process": item["process"], "start_bin": item["start_bin"],
                                                              "scenario": scenario, "level": "medium", "index": index},
                                                     base_seed=args.seed,
                                                     reference=numalogic_gen.dense_series(train_bins, item["adapter"], item["process"]))
        local_events.append({"scenario": scenario, "type": event["type"], "bins": int(len(target))})
    transactions = data.read_transaction(args.transaction, days=split["eval"])
    profile_report = {}
    eval_rows = realize.prepare_rows(frame[eval_mask & s_mask.to_numpy()])
    for label, scenario, variant in (("P02", "P02", "relaxed_parent"), ("P02_server", "P02", "server"), ("P04", "P04", "server")):
        out = local_benchmark.server_profile_inject(train_rows, eval_rows.iloc[:3000], transactions, scenario=scenario,
                                                    severity=2, seed=args.seed, target_rows=50, variant=variant)
        profile_report[label] = out["summary"]
    report["localBenchmark"] = {"windowEvents": local_events, "serverProfiles": profile_report}
    timing["total"] = round(time.perf_counter() - started, 1)
    report["timing"] = timing
    (work / "smoke_report.json").write_text(json.dumps(report, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, default=str))


if __name__ == "__main__":
    main()
