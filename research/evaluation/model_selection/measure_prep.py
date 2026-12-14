"""Light preparation measurements before the main evaluation (aggregates only; no rows printed). Writes one JSON file.

    python -m research.evaluation.model_selection.measure_prep --process <PROCESS.csv> --splits <splits.json> \
        --plan main --parts cells thresholds models inject --out <json> [--gen-python <python>] [--threads 4]

Parts:
- `cells`: per segment and cell the events that can be placed in batches (target 30), the batches needed, and for delay
  cells the keys / placed events at >= 2x the median (D11) under each elapsed difficulty mode (dry run, per-key multiples
  only), and the evaluable keys / ticks left out per segment; count of non-S rows whose END minute is before START
- `thresholds`: wall time of `thresholds_for_budgets` (all budgets) and one `threshold_for_budget` at the real unit
  counts of the tuning segment (row units and window ticks) with stand-in random scores (timing only)
- `models`: fit and score times of every registered model with its first setting and one seed on the real training
  units (capped as in the harness) and a slice of real evaluation units. TIMING ONLY: no labels are used, nothing here
  is a performance number
- `baselines`: no injection; window_rule and robust_z on the evaluable clean ticks: tuning stoppedBy and alert counts
  (do the baselines still alert once keys without rows are left out)
- `regime`: no injection; zero-arrival / +-10 z shares per segment, day and key group (training expected window
  arrivals), and whether window baselines, trend-IF and row IF (production settings) stay inside the 24/day budget on
  the evaluation clean units with the tuning threshold (all keys, and keys with expected arrivals >= 5 only)
- `inject`: wall time and disk size of a few injection batches per generator (one seed, evaluation segment)
"""
from __future__ import annotations

import argparse
import json
import shutil
import time
from pathlib import Path

import numpy as np
import pandas as pd

from . import _paths, dataset, difficulty, injection, metrics, models, run_eval
from .generators import numalogic_gen


def _elapsed_scale(base: dataset.Base, cell: injection.Cell, key: tuple[str, str], basis_cache: dict):
    if cell.type == "feature_mismatch_elapsed":
        return dataset.scale_for(base.elapsed_scales, *key)
    if key not in basis_cache:
        basis_cache[key] = numalogic_gen.reference_basis(base.bins["train"], *key)
    return basis_cache[key]["scales"].get("elapsed_p95")


def _x_median(base: dataset.Base, cell: injection.Cell, key: tuple[str, str], basis_cache: dict,
              mode: str = "sigma") -> tuple[float | None, float | None]:
    """(multiple of the key median, sigma distance) an event of this cell reaches on this key under `mode`."""
    if cell.type == "p02_delay":
        return {"hard": 1.5, "medium": 2.0, "easy": 3.0}[cell.level], None
    if cell.type == "gradual_degradation":
        return 1.0 + {"hard": 0.3, "medium": 0.6, "easy": 1.0}[cell.level], None
    scale = _elapsed_scale(base, cell, key, basis_cache)
    if scale is None:
        return None, None
    steps = difficulty.elapsed_steps(scale, cell.level, mode)
    return difficulty.multiple_of_median(scale, steps), steps


def part_cells(base: dataset.Base, protocol: dict) -> dict:
    injection_rules = protocol["injection"]
    cells = {c.id: c for c in injection.default_cells(protocol)}
    unique = {}
    for cell in cells.values():  # adbench input/variant copies place the same events
        unique.setdefault((cell.generator, cell.type, cell.level), cell)
    out = {"endBeforeStartNonNormal": windows_count(base, True), "endBeforeStartAllRows": windows_count(base, False)}
    basis_cache: dict = {}
    for segment in ("tune", "eval"):
        all_ready = base.ready_ticks(segment)
        ready = injection.placeable_ticks(base, segment)
        keys = sorted(set(zip(ready["adapter"], ready["process"])))
        records = []
        for cell in unique.values():
            plans = injection.plan_batches(ready, cell, seed=11, ratio=injection_rules["ratioOfScorableKeyMinutes"],
                                           per_cell=injection_rules["minEventsPerCell"], guard=injection_rules["guardMinutes"])
            placed = pd.concat(plans, ignore_index=True)
            record = {"generator": cell.generator, "type": cell.type, "level": cell.level, "length": cell.length,
                      "capPerBatch": plans[0].attrs["cap"], "batches": len(plans), "placed": int(len(placed)),
                      "keysUsed": int(placed[["adapter", "process"]].drop_duplicates().shape[0]) if len(placed) else 0}
            if cell.type in injection.DELAY_TYPES:
                for mode in difficulty.ELAPSED_MODES:  # dry run: per-key multiples only, nothing is injected
                    found = {key: _x_median(base, cell, key, basis_cache, mode) for key in keys}
                    multiple = {key: v[0] for key, v in found.items()}
                    passing = {key for key, value in multiple.items() if value is not None and value >= 2.0}
                    values = [v for v in multiple.values() if v is not None]
                    sigmas = [v[1] for v in found.values() if v[1] is not None]
                    item = {"keysWithScale": int(sum(v is not None for v in multiple.values())),
                            "keysAtLeast2x": len(passing),
                            "placedAtLeast2x": int(sum((a, p) in passing for a, p in zip(placed["adapter"], placed["process"]))),
                            "xMedianKeyQuantiles": [round(float(q), 2) for q in np.quantile(values, [.1, .5, .9])] if values else None,
                            "sigmaKeyQuantiles": [round(float(q), 2) for q in np.quantile(sigmas, [.1, .5, .9])] if sigmas else None}
                    if sigmas:
                        item["keysWhereMultipleDecides"] = int(sum(s > difficulty.SIGMA_STEPS[cell.level] + 1e-9 for s in sigmas))
                    record[mode] = item
                record.update({k: record["sigma"][k] for k in ("keysAtLeast2x", "keysWithScale", "placedAtLeast2x",
                                                                "xMedianKeyQuantiles")})
            records.append(record)
        out[segment] = {"readyTicks": int(len(all_ready)), "readyKeys": int(all_ready[["adapter", "process"]].drop_duplicates().shape[0]),
                        "placeableTicks": int(len(ready)), "placeableKeys": len(keys),
                        "scorableKeyMinutes": int(len(ready)), "evaluable": base.evaluable_info(segment), "cells": records}
    return out


def windows_count(base: dataset.Base, non_normal: bool) -> int:
    from . import windows

    return windows.end_before_start_minute(base.frame, non_normal_only=non_normal)


def part_thresholds(base: dataset.Base, protocol: dict) -> dict:
    budgets = protocol["scoring"]["thresholdBudgetsPerDay"]
    out = {}
    rng = np.random.default_rng(0)
    for label, units in (("rowA", base.row_units[("tune", "A")][1]), ("window", base.ready_ticks("tune"))):
        table = units[["adapter", "process", "tick"]].assign(score=rng.random(len(units)), injected=False)
        started = time.perf_counter()
        many = metrics.thresholds_for_budgets(table, budgets, base.days("tune"), max_alert_share=0.01)
        middle = time.perf_counter()
        metrics.threshold_for_budget(table, 24, base.days("tune"), max_alert_share=0.01)
        out[label] = {"units": int(len(table)), "allBudgetsSec": round(middle - started, 2),
                      "oneBudgetSec": round(time.perf_counter() - middle, 2),
                      "stoppedBy": {str(k): v["stoppedBy"] for k, v in many.items()}}
    return out


def part_models(base: dataset.Base, threads: int, slice_units: int) -> dict:
    source = run_eval.UnitSource(base)
    out = {}
    for name, adapter in models.REGISTRY.items():
        kind = "A" if adapter.frame == "row" else None
        started = time.perf_counter()
        with run_eval.PeakMemory() as memory:
            train = run_eval.train_inputs(source, adapter, kind, 11)
            prepared = time.perf_counter()
            model = adapter.fit(train, adapter.settings[0], 11, threads)
            fitted = time.perf_counter()
            units = source.row("eval", kind) if adapter.frame == "row" else source.window("eval", adapter.input == "sequence")
            rows = np.arange(min(slice_units, len(units.X)))
            part = run_eval.Units(units.table.iloc[rows], units.X[rows], units.meta.iloc[rows].reset_index(drop=True), units.extra)
            scoring = time.perf_counter()
            run_eval.score_units(adapter, model, part)
            done = time.perf_counter()
        out[name] = {"frame": adapter.frame, "setting": models.setting_id(adapter.settings[0]), "trainUnits": int(len(train.X)),
                     "prepareSec": round(prepared - started, 2), "fitSec": round(fitted - prepared, 2),
                     "scoredUnits": int(len(rows)), "scoreSec": round(done - scoring, 3),
                     "scorePerMillionSec": round((done - scoring) / max(1, len(rows)) * 1e6, 1),
                     "evalUnits": int(len(units.X)), "memory": memory.report(), "note": "timing only"}
    return out


def part_baselines(base: dataset.Base, protocol: dict) -> dict:
    """No injection: window baselines on the evaluable clean ticks. Tuning thresholds (stoppedBy) and clean alert
    counts per budget on tuning and evaluation. Checks the baselines still alert after keys without rows are left out."""
    source = run_eval.UnitSource(base)
    budgets = protocol["scoring"]["thresholdBudgetsPerDay"]
    out = {"evaluable": {s: base.evaluable_info(s) for s in ("tune", "eval")}}
    for name in ("window_rule", "robust_z"):
        adapter = models.REGISTRY[name]
        model = adapter.fit(run_eval.train_inputs(source, adapter, None, 11), adapter.settings[0], 11, 1)
        item = {}
        for segment in ("tune", "eval"):
            units = source.window(segment, False)
            scores = run_eval.score_units(adapter, model, units)
            table = units.table[["adapter", "process", "tick"]].assign(score=scores, injected=False)
            if segment == "tune":
                found = metrics.thresholds_for_budgets(table, budgets, base.days("tune"), max_alert_share=0.01)
                thresholds = {b: v["threshold"] for b, v in found.items()}
                item["tune"] = {str(b): {"stoppedBy": v["stoppedBy"], "episodes": v["episodes"], "threshold": v["threshold"]}
                                for b, v in found.items()}
            alerts = {}
            for b, threshold in thresholds.items():
                hit = table[metrics.at_or_above(table["score"].to_numpy(), threshold)]
                alerts[str(b)] = {"alertTicks": int(len(hit)),
                                  "alertKeys": int(hit[["adapter", "process"]].drop_duplicates().shape[0])}
            item[segment + "Alerts"] = alerts
            item[segment + "Units"] = int(len(table))
            item[segment + "ScoreQuantiles"] = [float(q) for q in np.nanquantile(scores, [.5, .9, .99, .999])]
        out[name] = item
    return out


def _day_index(ticks: pd.Series) -> np.ndarray:
    """1-based day of the segment for each tick (KST calendar day of the window end); no dates are reported."""
    day = (ticks.to_numpy(dtype=np.int64) + 9 * 60) // 1440
    order = {value: i + 1 for i, value in enumerate(np.unique(day))}
    return np.array([order[v] for v in day])


def _saturation(ticks: pd.DataFrame) -> dict:
    z = ticks[run_eval.Z_COLUMNS].to_numpy(dtype="float64")
    arrivals = ticks["arrivals_w_z"].to_numpy(dtype="float64")
    return {"ticks": int(len(ticks)),
            "arrivalsZeroShare": round(float((ticks["arrivals_w"].to_numpy() == 0).mean()), 4) if len(ticks) else None,
            "arrivalsZMinus10Share": round(float((arrivals <= -9.999).mean()), 4) if len(ticks) else None,
            "arrivalsZPlus10Share": round(float((arrivals >= 9.999).mean()), 4) if len(ticks) else None,
            "anyZAt10Share": round(float((np.abs(z) >= 9.999).any(axis=1).mean()), 4) if len(ticks) else None}


def _key_groups(base: dataset.Base) -> dict:
    """(adapter, process) -> group of the training expected window arrivals (`expectedCountW`)."""
    out = {}
    for entry in base.reference.table.values():
        expected = entry.get("expectedCountW")
        group = "none" if expected is None else "zero" if expected == 0 else "below5" if expected < 5 else "atLeast5"
        out[(entry["adapterType"], entry["processId"])] = group
    return out


def _budget_check(tune: pd.DataFrame, evaluation: pd.DataFrame, days: dict, scoring: dict, budget: float = 24) -> dict:
    found = metrics.thresholds_for_budgets(tune, [budget], days["tune"], max_alert_share=scoring["budgetRule"]["maxAlertShare"],
                                           gap_minutes=scoring["groupingGapMinutes"])[budget]
    threshold = found["threshold"]
    tune_normal = tune[~tune["excluded"].to_numpy(dtype=bool)]
    eval_normal = evaluation[~evaluation["excluded"].to_numpy(dtype=bool)]
    hit = eval_normal[metrics.at_or_above(eval_normal["score"].to_numpy(), threshold)]
    return {"tune": {"units": int(len(tune_normal)), "stoppedBy": found["stoppedBy"], "episodes": int(found["episodes"]),
                     "episodesPerDay": round(found["episodes"] / days["tune"], 2),
                     "alertShare": round(float(metrics.at_or_above(tune_normal["score"].to_numpy(), threshold).mean()), 5) if len(tune_normal) else None,
                     "topScoreShare": round(float((tune_normal["score"].to_numpy() >= tune_normal["score"].max()).mean()), 4)
                     if len(tune_normal) else None},
            "eval": {"units": int(len(eval_normal)),
                     "episodesPerDay": round(metrics.count_non_injected_episodes(evaluation, threshold) / days["eval"], 2),
                     "alertShare": round(float(len(hit) / len(eval_normal)), 5) if len(eval_normal) else None,
                     "alertKeys": int(hit[["adapter", "process"]].drop_duplicates().shape[0]),
                     "keys": int(eval_normal[["adapter", "process"]].drop_duplicates().shape[0])}}


def part_regime(base: dataset.Base, protocol: dict, threads: int) -> dict:
    """No injection. (1) per segment and day: zero-arrival windows and z values stuck at +-10 on the evaluable clean
    ticks; (2) keys by training expected window arrivals and their share of clean ticks; (3) window baselines and
    trend-IF (production setting): tuning threshold at 24/day + 1% cap applied to the evaluation clean ticks, all keys
    and keys with expected arrivals >= 5 only; (4) the same for the row IF (production setting, input B)."""
    groups = _key_groups(base)
    scoring = protocol["scoring"]
    days = {s: base.days(s) for s in ("tune", "eval")}
    out = {"days": days, "segments": {}, "keyGroups": {}}
    segment_ticks = {"train": base.ready_ticks("train"), "tune": base.evaluable_ticks("tune"), "eval": base.evaluable_ticks("eval")}
    for segment, ticks in segment_ticks.items():
        item = {"all": _saturation(ticks)}
        index = _day_index(ticks["tick"])
        item["byDay"] = {f"day{d}": _saturation(ticks[index == d]) for d in np.unique(index)}
        group = np.array([groups.get((a, p), "noReference") for a, p in zip(ticks["adapter"], ticks["process"])])
        item["byKeyGroup"] = {g: {**_saturation(ticks[group == g]), "tickShare": round(float((group == g).mean()), 4),
                                  "keys": int(ticks.loc[group == g, ["adapter", "process"]].drop_duplicates().shape[0])}
                              for g in np.unique(group)}
        out["segments"][segment] = item
    counts: dict = {}
    for group in groups.values():
        counts[group] = counts.get(group, 0) + 1
    out["keyGroups"] = counts
    source = run_eval.UnitSource(base)
    checks = {}
    for name in ("window_rule", "robust_z", "trend_iforest", "iforest"):
        adapter = models.REGISTRY[name]
        kind = "B" if adapter.frame == "row" else None
        started = time.perf_counter()
        model = adapter.fit(run_eval.train_inputs(source, adapter, kind, 11), adapter.settings[0], 11, threads)
        tables = {}
        for segment in ("tune", "eval"):
            units = source.row(segment, kind) if adapter.frame == "row" else source.window(segment, False)
            tables[segment] = units.table.assign(score=run_eval.score_units(adapter, model, units))
        entry = {"setting": models.setting_id(adapter.settings[0]), "allKeys": _budget_check(tables["tune"], tables["eval"], days, scoring)}
        keep = {s: np.array([groups.get((a, p)) == "atLeast5" for a, p in zip(t["adapter"], t["process"])])
                for s, t in tables.items()}
        entry["expectedAtLeast5"] = _budget_check(tables["tune"][keep["tune"]], tables["eval"][keep["eval"]], days, scoring)
        entry["sec"] = round(time.perf_counter() - started, 1)
        checks[name] = entry
    out["budgetChecks"] = checks
    return out


SURVIVAL_MODELS = ("trend_iforest", "window_autoencoder", "lstm_ae", "forecast_residual", "window_rule", "robust_z",
                   "trend_iforest_allkeys", "iforest", "autoencoder", "ecod", "lof", "row_rule", "row_random")


def part_survival(base: dataset.Base, protocol: dict, threads: int, out_path: Path | None = None,
                  report: dict | None = None) -> dict:
    """No injection, target keys (window ticks / row rows of the target keys), production setting, seed 11: does a
    candidate or baseline keep a usable threshold at 24/day + 1% on tuning, and what does it give on evaluation.
    Writes after every model so a stopped run keeps what finished."""
    scoring = protocol["scoring"]
    days = {s: base.days(s) for s in ("tune", "eval")}
    source = run_eval.UnitSource(base)
    out = {"days": days, "cleanUnits": {s: {"window": base.evaluable_info(s), "row": source.row_info(s, "B")}
                                        for s in ("tune", "eval")}, "models": {}}
    for name in SURVIVAL_MODELS:
        adapter = models.REGISTRY.get(name)
        if adapter is None:
            out["models"][name] = {"error": "not_registered"}
            continue
        kind = "B" if adapter.frame == "row" else None
        started = time.perf_counter()
        model = adapter.fit(run_eval.train_inputs(source, adapter, kind, 11), adapter.settings[0], 11, threads)
        fitted = time.perf_counter()
        tables = {}
        for segment in ("tune", "eval"):
            units = source.row(segment, kind) if adapter.frame == "row" else source.window(segment, adapter.input == "sequence")
            tables[segment] = units.table.assign(score=run_eval.score_units(adapter, model, units))
        entry = {"frame": adapter.frame, "setting": models.setting_id(adapter.settings[0]),
                 **_budget_check(tables["tune"], tables["eval"], days, scoring)}
        found = metrics.thresholds_for_budgets(tables["tune"], [24], days["tune"],
                                               max_alert_share=scoring["budgetRule"]["maxAlertShare"],
                                               gap_minutes=scoring["groupingGapMinutes"])[24]
        entry["tune"].update(run_eval.threshold_diagnosis(tables["tune"], found))
        entry["fitSec"], entry["sec"] = round(fitted - started, 1), round(time.perf_counter() - started, 1)
        out["models"][name] = entry
        if out_path is not None and report is not None:
            report["survival"] = out
            out_path.write_text(json.dumps(report, ensure_ascii=False, indent=1, default=injection._json_default),
                                encoding="utf-8")
    return out


MEASURE_INPUTS = ("A", "B", "Bx")  # v9: Bx for the Feature Mismatch main cell


def _size(path: Path) -> int:
    return sum(f.stat().st_size for f in path.rglob("*") if f.is_file())


def part_inject(base: dataset.Base, protocol: dict, gen_python: Path | None, work: Path, per_cell: int) -> dict:
    """A few batches per generator on the evaluation segment (seed 11). Numalogic runs one generation-env call."""
    chosen = [injection.Cell("numalogic", "gradual_drift", "medium", variant="structure_change"),
              injection.Cell("numalogic", "sudden_spike_count", "medium"),
              injection.Cell("custom", "feature_mismatch_elapsed", "medium", variant="custom"),
              injection.Cell("local_benchmark", "time_burst", "medium", variant="custom"),
              injection.Cell("local_benchmark", "gradual_degradation", "medium", variant="custom"),
              injection.Cell("server_p02", "p02_delay", "medium", variant="relaxed_parent"),
              injection.Cell("row_effect", "count_loss", "medium", variant="fixed_value"),
              injection.Cell("adbench", "adbench_global_elapsed", "single", "B", "log_space"),
              injection.Cell("adbench", "adbench_dependency", "single", "Bx", "log_space")]  # protocol v9 cells
    if gen_python is None:
        chosen = [c for c in chosen if c.generator != "numalogic" and c.type != "adbench_dependency"]
    shutil.rmtree(work, ignore_errors=True)
    context = injection.BuildContext(base, protocol, work, gen_python, 11, "eval", inputs=MEASURE_INPUTS)
    original = injection.plan_batches

    def limited(*args, **kwargs):  # time only the first batches of each cell
        return original(*args, **kwargs)[:per_cell]

    injection.plan_batches = limited
    started = time.perf_counter()
    try:
        manifest = injection.build(context, chosen, log=lambda *a: None)
    finally:
        injection.plan_batches = original
    total = time.perf_counter() - started
    per = {}
    for batch_id, entry in manifest["batches"].items():
        item = per.setdefault(entry["cell"], {"batches": 0, "events": 0, "seconds": 0.0, "bytes": 0, "errors": []})
        item["batches"] += 1
        item["events"] += entry.get("events", 0)
        item["seconds"] += entry.get("seconds", 0.0)
        if entry["status"] != "ok":
            item["errors"].append(entry.get("error", "")[:200])
        folder = work / batch_id
        if folder.exists():
            item["bytes"] += _size(folder)
    for item in per.values():
        item["secondsPerBatch"] = round(item["seconds"] / max(1, item["batches"]), 2)
        item["bytesPerBatch"] = int(item["bytes"] / max(1, item["batches"]))
    return {"totalSec": round(total, 1), "numalogicCall": manifest.get("numalogic", {}).get("seconds"),
            "cells": per, "cacheBytes": _size(work)}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--process", type=Path, required=True)
    parser.add_argument("--splits", type=Path, required=True)
    parser.add_argument("--plan", default="main")
    parser.add_argument("--parts", nargs="+", default=["cells", "thresholds"])
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--gen-python", type=Path)
    parser.add_argument("--threads", type=int, default=4)
    parser.add_argument("--slice-units", type=int, default=50_000)
    parser.add_argument("--inject-batches", type=int, default=2)
    parser.add_argument("--work", type=Path, default=_paths.PACKAGE_DIR / "cache" / "measure")
    args = parser.parse_args()
    protocol = _paths.load_protocol()
    split = json.loads(args.splits.read_text(encoding="utf-8"))["plans"][args.plan]
    report = {"plan": args.plan, "parts": args.parts}
    started = time.perf_counter()
    with run_eval.PeakMemory() as memory:
        base = dataset.load(args.process, split, args.plan, lookback=protocol["windowFrame"]["lookbackMinutes"],
                            inputs=MEASURE_INPUTS)
    report["load"] = {"sec": round(time.perf_counter() - started, 1), "timing": base.timing, "memory": memory.report(),
                      "info": base.info}
    for part in args.parts:
        began = time.perf_counter()
        if part == "cells":
            report["cells"] = part_cells(base, protocol)
        elif part == "thresholds":
            report["thresholds"] = part_thresholds(base, protocol)
        elif part == "survival":
            report["survival"] = part_survival(base, protocol, args.threads, args.out, report)
        elif part == "regime":
            report["regime"] = part_regime(base, protocol, args.threads)
        elif part == "baselines":
            report["baselines"] = part_baselines(base, protocol)
        elif part == "models":
            report["models"] = part_models(base, args.threads, args.slice_units)
        elif part == "inject":
            report["inject"] = part_inject(base, protocol, args.gen_python, args.work, args.inject_batches)
        report.setdefault("partSec", {})[part] = round(time.perf_counter() - began, 1)
        args.out.write_text(json.dumps(report, ensure_ascii=False, indent=1, default=injection._json_default), encoding="utf-8")
    report["provenance"] = run_eval.provenance()
    args.out.write_text(json.dumps(report, ensure_ascii=False, indent=1, default=injection._json_default), encoding="utf-8")
    print(json.dumps({"out": str(args.out), "sec": round(time.perf_counter() - started, 1)}))


if __name__ == "__main__":
    main()
