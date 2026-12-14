"""`run_eval --bundle external` and `--bundle rq34` (plan 4, 3.4).

external: every candidate model (+ baselines, + the trend-IF all-keys sensitivity) of each frame on the external unit
sets, once per training scope (`normal_only` main, `unlabeled_all` sensitivity) — FlowBench (row frame, one set per
workflow) from the Hugging Face parquet folder. IoT-SFC (row and window frames, from the folder `iot_sfc reduce` wrote)
was NOT run in this evaluation (the file was not received): it runs only when asked for (`--datasets iot_sfc`).
Results: `runs/external/<dataset>/<frame>/<trainScope>/<group>/<config>.json` (+ scores npz); finished results are
skipped, results made with other settings stop the run (exit 2). Each (dataset, frame, scope, group) has its own folder
and each invocation its own status file, so workflows / scopes can run side by side as separate processes.

rq34: RQ3 and RQ4 from saved results (main evaluation `runs/row|window/<plan>`, its injection cache, the external
results and the external data folders) -> `runs/report/<plan>/rq34.json`.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Mapping, Sequence

from .. import _paths, aggregate, run_eval
from . import common, flowbench, iot_sfc, rcaeval_re2, rq34

RE2_NOTE = ("RCAEval RE2 (Online Boutique cases only): row frame, feature mismatch only, one span = one unit, split by "
            "repetition (1 train / 2 tune / 3 eval), group = fault kind; the 24-minute cases give no window, events or "
            "daily budget, so the same substitutes as FlowBench (normal-unit alert share, unit recall) are used")


def _explicit_split(path: Path | None) -> dict | None:
    return json.loads(Path(path).read_text(encoding="utf-8")) if path else None


DEFAULT_DATASETS = ("flowbench",)  # IoT-SFC and RCAEval RE2 only when asked for
KNOWN_DATASETS = ("flowbench", "iot_sfc", "rcaeval_re2")


class ExternalArgumentError(ValueError):
    """A wrong external-bundle argument (`run_eval` exits with code 2; any other error keeps its traceback)."""


IOT_NOT_RUN = ("IoT-SFC was not run in this evaluation (the file was not received); its code is kept but was checked "
               "on an invented zip only, never on the real zip, so its column and label names are unconfirmed")
METRIC_NOTE = ("the external runs use other metrics than the main evaluation: FlowBench has no time, so the alert share "
               "of normal units and unit (job) recall stand in for grouped alerts per day and event recall / delay; "
               "IoT-SFC window units are in-scope while [t-W, t) holds an attack row, so their unit recall also counts "
               "the W minutes after an attack ends (compare event recall, not unit recall)")


def external_sets(*, flowbench_dir: Path | None, iot_dir: Path | None, iot_splits: Path | None, xp: Mapping,
                  workflows: Sequence[str] | None = None, frames: Sequence[str] = ("row", "window"),
                  train_scopes: Sequence[str] = common.TRAIN_SCOPES, re2_dir: Path | None = None,
                  re2_faults: Sequence[str] | None = None):
    """Yield the external unit sets one by one (per training scope: FlowBench workflows, then IoT-SFC frames, then
    RCAEval RE2 fault kinds). A dataset runs when its folder is given (the caller drops folders of datasets that were
    not asked for). RE2 with no fault kind to run stops (ExternalArgumentError) instead of yielding nothing."""
    reduced = iot_sfc.load_reduced(iot_dir) if iot_dir is not None else None
    re2 = None
    if re2_dir is not None:
        if "row" not in frames:
            raise ExternalArgumentError("rcaeval_re2_row_frame_only: --frames must include row")
        try:
            re2 = rcaeval_re2.groups(re2_dir, xp, re2_faults)
        except (FileNotFoundError, ValueError) as error:
            raise ExternalArgumentError(str(error)) from error
        if not re2[0]:
            raise ExternalArgumentError("rcaeval_re2_no_groups: no fault kind has cases in train, tune and eval")
    for scope in train_scopes:
        if scope not in common.TRAIN_SCOPES:
            raise ExternalArgumentError(f"unknown_train_scope:{scope}")
        if flowbench_dir is not None and "row" in frames:
            for name in flowbench.workflows(flowbench_dir, xp, workflows):
                yield flowbench.build_set(flowbench_dir, name, xp, scope)
        if reduced is not None:
            for xs in iot_sfc.build_sets(reduced, xp, explicit_split=_explicit_split(iot_splits), frames=frames,
                                         train_scope=scope).values():
                yield xs
        if re2 is not None:
            ready, plan, index = re2
            for fault in ready:
                yield rcaeval_re2.build_set(re2_dir, fault, xp, scope, cases=plan["assign"][fault], index=index,
                                            plan_info={"dropped": plan["dropped"]})


def status_name(**selection) -> str:
    """Status file of one invocation (parallel runs never share it): a short hash of what it was asked to run."""
    text = json.dumps({k: (sorted(map(str, v)) if isinstance(v, (list, tuple)) else (str(v) if v is not None else None))
                       for k, v in sorted(selection.items())}, sort_keys=True)
    return f"external_status_{hashlib.sha256(text.encode()).hexdigest()[:12]}.json"


def run_external(*, runs: Path, flowbench_dir: Path | None = None, iot_dir: Path | None = None,
                 iot_splits: Path | None = None, model_names: Sequence[str] | None = None,
                 seeds: Sequence[int] | None = None, threads: int = 2, workflows: Sequence[str] | None = None,
                 frames: Sequence[str] = ("row", "window"), train_scopes: Sequence[str] = common.TRAIN_SCOPES,
                 datasets: Sequence[str] = DEFAULT_DATASETS, dry_run: bool = False, re2_dir: Path | None = None,
                 re2_faults: Sequence[str] | None = None, log=print) -> dict:
    """`datasets` = what to run (default FlowBench only). A folder of a dataset that was not asked for stops the run
    (ExternalArgumentError) instead of being skipped silently; so does RCAEval RE2 asked for without its folder."""
    unknown = sorted(set(datasets) - set(KNOWN_DATASETS))
    if unknown:
        raise ExternalArgumentError(f"unknown_external_dataset:{','.join(unknown)}")
    if iot_dir is not None and "iot_sfc" not in datasets:
        raise ExternalArgumentError("iot_sfc_not_selected: IoT-SFC runs only when asked for (--datasets iot_sfc)")
    if flowbench_dir is not None and "flowbench" not in datasets:
        raise ExternalArgumentError("flowbench_not_selected: --flowbench given without --datasets flowbench")
    if re2_dir is not None and "rcaeval_re2" not in datasets:
        raise ExternalArgumentError("rcaeval_re2_not_selected: --re2 given without --datasets rcaeval_re2")
    if "rcaeval_re2" in datasets and re2_dir is None:
        raise ExternalArgumentError("rcaeval_re2_folder_missing: --datasets rcaeval_re2 needs --re2 <folder>")
    if re2_faults and re2_dir is None:
        raise ExternalArgumentError("rcaeval_re2_faults_without_folder: --re2-faults needs --re2 <folder>")
    root = Path(runs) / "external"
    root.mkdir(parents=True, exist_ok=True)
    selection = dict(flowbench=flowbench_dir, iot=iot_dir, workflows=workflows, frames=frames, scopes=train_scopes,
                     models=model_names, seeds=seeds, datasets=datasets)
    if re2_dir is not None:  # added only when given: FlowBench-only invocations keep their status file name
        selection.update(re2=re2_dir, re2Faults=re2_faults)
    name = status_name(**selection)
    notes = {"datasets": list(datasets), "metrics": METRIC_NOTE}
    if "iot_sfc" not in datasets:
        notes["iotSfc"] = IOT_NOT_RUN
    if "rcaeval_re2" in datasets:
        notes["rcaevalRe2"] = RE2_NOTE
    if flowbench_dir is None and iot_dir is None and re2_dir is None:
        status = {"bundle": "external", "status": "not_available", "notes": notes,
                  "reason": "no external data folder given (--flowbench <Hugging Face folder>; IoT-SFC: --datasets "
                            "iot_sfc --iot-sfc <reduced folder>)"}
        (root / name).write_text(json.dumps(status, indent=1), encoding="utf-8")
        return {**status, "statusFile": name}
    xp = common.load_external_protocol()
    protocol_sha = run_eval.provenance_sha()
    xp_sha = {name: common.external_sha(name) for name in datasets}  # per dataset: other datasets' text never matters
    protocol = _paths.load_protocol()
    seeds = list(seeds or protocol["seeds"])
    prov = run_eval.provenance()
    summary = {"bundle": "external", "notes": notes, "trainScopes": list(train_scopes), "sets": []}
    for xs in external_sets(flowbench_dir=flowbench_dir, iot_dir=iot_dir, iot_splits=iot_splits, xp=xp,
                            workflows=workflows, frames=frames, train_scopes=train_scopes, re2_dir=re2_dir,
                            re2_faults=re2_faults):
        adapters = common.adapters_for(xs.frame, model_names)
        configs = sum(len(a.settings) for a in adapters) * len(seeds)
        entry = {"dataset": xs.dataset, "group": xs.group, "frame": xs.frame, "trainScope": xs.train_scope,
                 "configs": configs,
                 "units": {s: int(len(getattr(xs, s).table)) for s in ("train", "tune", "eval")}}
        if not dry_run:
            entry["counts"] = common.run_set(xs, adapters, seeds, threads=threads, root=root, xp=xp, xp_sha=xp_sha[xs.dataset],
                                             protocol_sha=protocol_sha, prov=prov, log=log)
        summary["sets"].append(entry)
        log(json.dumps(entry))
    failed = sum((s.get("counts") or {}).get("failed", 0) for s in summary["sets"])
    summary["failed"] = failed
    summary["status"] = "dry_run" if dry_run else ("done_with_failures" if failed else "ok")
    (root / name).write_text(json.dumps(summary, indent=1), encoding="utf-8")
    return {**summary, "statusFile": name}


def rq34_report(*, runs: Path, plan: str, cache: Path | None, flowbench_dir: Path | None = None,
                iot_dir: Path | None = None, iot_splits: Path | None = None, burst: Path | None = None,
                seeds: Sequence[int] | None = None, process: Path | None = None, splits: Path | None = None,
                clean_frame=None, re2_dir: Path | None = None, external_dirs: Sequence[Path] | None = None,
                earlier_rq34: Path | None = None) -> dict:
    """`re2_dir` = RCAEval RE2 folder: a reference RQ3 Feature Mismatch source (never decides); its earlier verdict
    is read from `earlier_rq34` (the earlier rq34.json).
    `process` + `splits` (the main evaluation's PROCESS file and split file, read the way `run_eval` reads them) give
    the clean normal rows of the RQ3 Feature Mismatch synthetic sample; without them that sample has no normal side
    (cannot judge). `clean_frame` = an already read PROCESS frame (tests)."""
    protocol = _paths.load_protocol()
    rules = protocol["rqRules"]
    xp = common.load_external_protocol()
    results = aggregate.load_plan(runs, plan)
    # saved external results are reused (never run again); several folders can be read together
    root = [Path(d) for d in external_dirs] if external_dirs else Path(runs) / "external"
    rq4 = rq34.rq4_report(results, root, rules)
    clean_rows = None
    if (process is not None or clean_frame is not None) and splits is not None:
        split = json.loads(Path(splits).read_text(encoding="utf-8"))["plans"][plan]
        clean_rows = rq34.clean_row_loader(process, split, plan, lookback=protocol["windowFrame"]["lookbackMinutes"],
                                           frame=clean_frame)
    synthetic = rq34.synthetic_samples(Path(cache) / plan, seeds, level=rules["rq3"]["level"],
                                       clean_rows=clean_rows) if cache else {}
    reals = {}
    if flowbench_dir is not None:
        reals["flowbench"] = flowbench.rq3_sample(flowbench_dir, flowbench.workflows(flowbench_dir, xp), xp)
    if re2_dir is not None:
        reals["rcaeval_re2"] = rcaeval_re2.rq3_sample(re2_dir, xp)
    if iot_dir is not None:
        reals["iot_sfc"] = iot_sfc.rq3_sample(iot_sfc.load_reduced(iot_dir), xp, explicit_split=_explicit_split(iot_splits))
    customer = rq34.load_burst(burst)
    if customer:
        reals["customer_burst"] = customer
    not_run = [] if iot_dir is not None else ["iot_sfc"]
    return {"plan": plan, "rq3": rq34.rq3_report(synthetic, reals, rules, not_run=not_run,
                                                          earlier=rq34.earlier_verdicts(earlier_rq34)), "rq4": rq4,
            "detectionPattern": rq34.detection_pattern(results, root, rules),
            "externalCheck": rq34.external_check(results, root, rules),
            "rq3Role": "reference: the main RQ3 answer is the internal validity of the synthetic cells (validity G6); "
                       "external data is shown next to it",
            "externalFolders": [str(Path(r).name) for r in (root if isinstance(root, list) else [root])],
            "realSources": sorted(reals), "notRunThisTime": {name: IOT_NOT_RUN for name in not_run},
            "metricNote": METRIC_NOTE,
            "limits": ["RQ3: statistics only — a similar shape does not show the causes are the same",
                       "the customer burst day is an anomaly candidate whose cause is unconfirmed; its keys were chosen "
                       "for a burst multiple >= 2, so it always looks like a spike — a reference source only",
                       "zero_drop and gradual_drift have no external counterpart: cannot judge",
                       "FlowBench (Hugging Face copy) has no time, run or job-type column: row frame only, published split",
                       METRIC_NOTE,
                       "IoT-SFC: flood / DoS only; another team's experiment on this data is not directly comparable "
                       "(it scored every attack, with other inputs)",
                       *([IOT_NOT_RUN] if not_run else [])]}


def rq34_summary(report: Mapping) -> dict:
    keys = ("frame", "dataset", "points", "spearman", "verdict", "reason")
    out = {"rq4": [{k: p.get(k) for k in keys} for p in report["rq4"]["main"]["pairs"]],
           "rq4ReferenceOnly": [{k: p.get(k) for k in keys} for p in report["rq4"]["referenceOnly"]["pairs"]],
           "rq3": {t: (v.get("verdict") or {s: r.get("verdict") for s, r in v.get("sources", {}).items()})
                   for t, v in report["rq3"].items()}}
    return out
