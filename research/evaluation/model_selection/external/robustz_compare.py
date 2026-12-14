"""Robust z vs ML on external labelled data at the same alert budget (analysis only; no verdict, no protocol change).

Question: on a domain less regular than the customer ESB data, does the per-key robust z rule break (alert flood or
recall collapse) where an ML model holds up?

FlowBench (row frame only, no time column):
- robust z (row form, NOT the same as the server): only the normalisation constants of the server key z
  (`trend_aggregation.normalize`: (x - median) / max(1.4826 MAD, floor), clipped to +-10; score = max |z| like
  `baselines.robust_z_max`) applied to the six job columns as raw seconds, one reference per workflow (= the row
  centering group), median / MAD from the training rows labelled normal. The server first applies `transform`
  (log1p of the count features and `elapsed_p95_w`, `trend_aggregation.LOG_FEATURES`) and its floors are in those
  transformed units (log1p 0.05 = about 5% relative); this row form applies NO log1p and uses an absolute 1 ms floor
  (`ROW_Z_FLOOR`). Its results describe the untransformed form only. A runtime-only variant is reported next to it.
- robust z, log form (`robust_z_log`, added 12/14): the server transform applied to the six duration columns - seconds ->
  milliseconds (the unit of `elapsed_p95_w`), log1p, floor 0.05 (`MAD_FLOOR["elapsed_p95_w"]`), then the same median /
  MAD / clip / max |z|. A negative duration -> NaN (z = 0). `robust_z_log_s` = log1p of seconds (reference only).
  FlowBench has no time, so the window form cannot exist.
- fixed p95 / p99 runtime rules (training normal runtime quantile of the workflow, linear (n-1)p like the server p95):
  they fire as they are (no budget). Under a budget their ranking equals `row_rule` (runtime / a per-workflow constant).
- ML: the saved scores of the external run (`runs/external/flowbench/row/<scope>/<workflow>/*.scores.npz`), the setting
  the synthetic evaluation picked (`PICKED`), seeds averaged. Unit order check: the PR-AUC of the saved scores with the
  labels rebuilt here must equal the saved result's PR-AUC. `row_rule` (runtime / training p99) is recomputed (its
  scores were not kept).
- budget = alert share of the tuning units labelled normal (no time, so no grouped alerts per day); the threshold is
  fitted on the tuning segment (`metrics.threshold_at_rate`, ties move up) and scored on the evaluation segment.
  An "eval-matched" threshold (same share on the evaluation normal units) is a reference that uses evaluation data.

    python -I <runner> flowbench --data <hf folder> --runs <runs/external> --out <folder>
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Mapping, Sequence

import numpy as np
import pandas as pd

from .. import metrics
from . import common, flowbench

MAD_SCALE = 1.4826
Z_CLIP = 10.0
ROW_Z_FLOOR = 1e-3  # seconds (1 ms); FlowBench columns are seconds
# log form (added 12/14): the server `trend_aggregation.transform` puts log1p on the count features and on
# `elapsed_p95_w` (milliseconds), with the floor 0.05 in log units (`MAD_FLOOR`). All six FlowBench columns are durations
# in seconds: the log form converts them to milliseconds (the server unit), takes log1p and uses the elapsed floor 0.05.
# A seconds variant (log1p of seconds, same floor) is kept as a reference only (the condition of the earlier ad-hoc check).
LOG_UNIT_SCALE = 1000.0  # seconds -> milliseconds
LOG_Z_FLOOR = 0.05  # = server MAD_FLOOR["elapsed_p95_w"] (log1p units)
BUDGETS = (0.005, 0.01, 0.02, 0.05, 0.10)
FIXED_QUANTILES = {"p95": 0.95, "p99": 0.99}
FIXED_Z_CUTS = (3.0, 10.0)  # reference fixed cuts of robust z: |z| >= 3, and >= 10 = at the clip (saturated)
PICKED = {  # setting the synthetic evaluation picked (detection pattern of the earlier report)
    "iforest": "max_samples=1024,n_estimators=256",
    "autoencoder": "epoch_num=10,hidden_neuron_list=32x16",
    "ecod": "default",
    "lof": "n_neighbors=50",
}
SEEDS = (11, 23, 37, 41, 53)


def robust_reference(values: np.ndarray, floor: float = ROW_Z_FLOOR) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Per column median, MAD and the divisor max(1.4826 MAD, floor) of `values` (rows x columns, NaN ignored)."""
    median = np.nanmedian(values, axis=0)
    mad = np.nanmedian(np.abs(values - median), axis=0)
    # an all-NaN column gets median 0 / MAD 0 here (then z = value / floor); the server instead sets median None -> z = 0
    median = np.nan_to_num(median, nan=0.0)
    mad = np.nan_to_num(mad, nan=0.0)
    return median, mad, np.maximum(MAD_SCALE * mad, floor)


def robust_z(values: np.ndarray, median: np.ndarray, divisor: np.ndarray, *, clip: float | None = Z_CLIP) -> np.ndarray:
    """max |z| over the columns; NaN values count as the median (z = 0), like the row input's NaN fill."""
    z = (np.nan_to_num(values - median, nan=0.0)) / divisor
    if clip is not None:
        z = np.clip(z, -clip, clip)
    return np.abs(z).max(axis=1)


def log_values(values: np.ndarray, scale: float = LOG_UNIT_SCALE) -> tuple[np.ndarray, int]:
    """log1p(scale * x) like the server transform; a negative duration is invalid there -> NaN (z = 0, like a None value).
    Returns the transformed values and the number of negative values set to NaN."""
    values = np.asarray(values, dtype="float64")
    negative = values < 0
    out = np.log1p(np.where(negative, np.nan, values) * scale)
    return out, int(negative.sum())


def at_budget(tune_normal: np.ndarray, rate: float) -> float:
    return metrics.threshold_at_rate(tune_normal, rate)


def score_eval(label: np.ndarray, scores: np.ndarray, threshold: float) -> dict:
    alert = metrics.at_or_above(scores, threshold)
    positive, normal = label == 1, label == 0
    tp, fp = int((alert & positive).sum()), int((alert & normal).sum())
    return {"recall": float(alert[positive].mean()) if positive.any() else None,
            "precision": tp / (tp + fp) if tp + fp else None,
            "normalShare": float(alert[normal].mean()) if normal.any() else None,
            "alerts": int(alert.sum())}


def compare_scores(tune_label: np.ndarray, tune_scores: np.ndarray, eval_label: np.ndarray, eval_scores: np.ndarray,
                   budgets: Sequence[float] = BUDGETS) -> list[dict]:
    """Per budget: tuning-fitted threshold (deployment way) and the eval-matched reference."""
    out = []
    tune_normal = tune_scores[tune_label == 0]
    eval_normal = eval_scores[eval_label == 0]
    for rate in budgets:
        fitted = at_budget(tune_normal, rate)
        matched = at_budget(eval_normal, rate)
        tie = float(np.mean(tune_normal >= np.max(tune_normal))) if len(tune_normal) else 0.0
        row = {"budget": rate, "threshold": fitted, **{f"tune_{k}": v for k, v in score_eval(eval_label, eval_scores, fitted).items()},
               **{f"matched_{k}": v for k, v in score_eval(eval_label, eval_scores, matched).items()},
               "topTieShareTuneNormal": tie}
        out.append(row)
    return out


def _saved(folder: Path, model: str, setting: str, seed: int | None) -> dict | None:
    suffix = f"__s{seed}" if seed is not None else ""
    path = folder / f"row__X__{model}__{setting}{suffix}.scores.npz"
    if not path.exists():
        return None
    with np.load(path) as data:
        return {k: data[k].astype("float64") for k in data.files}


def workflow_traits(frames: Mapping[str, pd.DataFrame], columns: Sequence[str], elapsed: str) -> dict:
    """Irregularity of one workflow (training normal rows unless said): what can break a median / MAD reference."""
    train = frames["train"]
    normal = train[train["label"].astype("float64") == 0]
    values = normal[list(columns)].astype("float64").to_numpy()
    median, mad, _ = robust_reference(values)
    runtime = normal[elapsed].astype("float64").dropna().to_numpy()
    rt_med = float(np.median(runtime)) if len(runtime) else float("nan")
    rt_mad = float(np.median(np.abs(runtime - rt_med))) if len(runtime) else float("nan")
    q = np.quantile(runtime, [0.05, 0.5, 0.95, 0.99]) if len(runtime) else [np.nan] * 4
    ev = frames["eval"]
    ev_normal = ev.loc[ev["label"].astype("float64") == 0, elapsed].astype("float64").dropna()
    ev_anom = ev.loc[ev["label"].astype("float64") == 1, elapsed].astype("float64").dropna()
    p95 = float(np.quantile(runtime, 0.95)) if len(runtime) else float("nan")
    # bimodality proxy: share of normal runtimes farther than 10 robust units from the median
    far = float(np.mean(np.abs(runtime - rt_med) > 10 * max(MAD_SCALE * rt_mad, ROW_Z_FLOOR))) if len(runtime) else float("nan")
    zero_mad = [c for c, m in zip(columns, mad) if m == 0]
    return {"trainNormalRows": int(len(normal)), "zeroMadColumns": zero_mad, "zeroMadCount": len(zero_mad),
            "runtimeMedian": rt_med, "runtimeRobustCv": (MAD_SCALE * rt_mad / rt_med) if rt_med else None,
            "runtimeP99OverMedian": float(q[3] / rt_med) if rt_med else None,
            "runtimeP95OverP5": float(q[2] / q[0]) if q[0] else None,
            "normalFarShare10z": far,
            "evalNormalMedianOverTrain": float(ev_normal.median() / rt_med) if rt_med and len(ev_normal) else None,
            "anomalyMedianOverNormal": float(ev_anom.median() / rt_med) if rt_med and len(ev_anom) else None,
            "anomalyWithinNormalP95": float((ev_anom <= p95).mean()) if len(ev_anom) else None,
            "positiveShareEval": float((ev["label"].astype("float64") == 1).mean())}


def flowbench_compare(data: Path, runs: Path, *, scope: str = "normal_only", workflows: Sequence[str] | None = None,
                      log=print) -> dict:
    xp = common.load_external_protocol()
    settings = xp["datasets"]["flowbench"]
    columns, elapsed = settings["columns"], settings["elapsedColumn"]
    rows, traits, checks = [], {}, {}
    for name in flowbench.workflows(data, xp, workflows):
        frames = flowbench.read_workflow(data, name, xp)
        xs = flowbench.build_set(data, name, xp, scope)
        tables = {s: getattr(xs, s).table for s in ("tune", "eval")}
        label = {s: tables[s]["label"].to_numpy(dtype=int) for s in tables}
        if any(getattr(xs, s).table["excluded"].any() for s in ("tune", "eval")):
            raise ValueError(f"flowbench_excluded_units:{name}")
        train = frames["train"]
        fit = train[train["label"].astype("float64") == 0] if scope == "normal_only" else train
        fit_values = fit[list(columns)].astype("float64").to_numpy()
        median, mad, divisor = robust_reference(fit_values)
        rt_index = list(columns).index(elapsed)
        raw = {s: frames[s][list(columns)].astype("float64").to_numpy() for s in ("tune", "eval")}
        scores: dict[str, dict[str, np.ndarray]] = {}
        scores["robust_z"] = {s: robust_z(raw[s], median, divisor) for s in raw}
        scores["robust_z_noclip"] = {s: robust_z(raw[s], median, divisor, clip=None) for s in raw}
        scores["robust_z_runtime"] = {s: robust_z(raw[s][:, [rt_index]], median[[rt_index]], divisor[[rt_index]])
                                      for s in raw}
        # log form (server transform): log1p of milliseconds, floor 0.05; seconds variant as reference
        negatives = {}
        for tag, scale in (("log", LOG_UNIT_SCALE), ("log_s", 1.0)):
            fit_log, negatives[f"fit_{tag}"] = log_values(fit_values, scale)
            l_median, _, l_divisor = robust_reference(fit_log, floor=LOG_Z_FLOOR)
            logged = {}
            for s in raw:
                logged[s], negatives[f"{s}_{tag}"] = log_values(raw[s], scale)
            scores[f"robust_z_{tag}"] = {s: robust_z(logged[s], l_median, l_divisor) for s in raw}
            scores[f"robust_z_{tag}_runtime"] = {s: robust_z(logged[s][:, [rt_index]], l_median[[rt_index]],
                                                             l_divisor[[rt_index]]) for s in raw}
        runtime_fit = fit[elapsed].astype("float64").dropna().to_numpy()
        quant = {k: float(np.quantile(runtime_fit, q)) for k, q in FIXED_QUANTILES.items()}
        runtime = {s: np.nan_to_num(raw[s][:, rt_index], nan=-np.inf) for s in raw}
        folder = Path(runs) / "flowbench" / "row" / scope / name
        # the row_rule baseline scores were not kept: its score is runtime / (training p99 of the workflow)
        p99 = quant["p99"]
        scores["row_rule"] = {s: np.nan_to_num(raw[s][:, rt_index], nan=0.0) / p99 if p99 > 0 else np.zeros(len(raw[s]))
                              for s in raw}
        for model, setting in PICKED.items():
            for seed in SEEDS:
                item = _saved(folder, model, setting, seed)
                if item is None:
                    continue
                for s in ("tune", "eval"):
                    if len(item[s]) != len(label[s]):
                        raise ValueError(f"unit_count_mismatch:{name}:{model}:{seed}:{s}")
                # unit order check: the PR-AUC of the saved scores with these labels = the saved result's PR-AUC
                saved = json.loads((folder / f"row__X__{model}__{setting}__s{seed}.json").read_text(encoding="utf-8"))
                diff = abs(metrics.pr_auc(label["eval"], item["eval"]) - saved["eval"]["prAuc"])
                checks[f"{name}:{model}:{seed}"] = diff
                if diff > 1e-9:
                    raise ValueError(f"unit_order_mismatch:{name}:{model}:{seed}:{diff}")
                scores[f"{model}#{seed}"] = item
        traits[name] = workflow_traits(frames, columns, elapsed)
        traits[name]["zeroMadColumnsFit"] = [c for c, m in zip(columns, mad) if m == 0]
        traits[name]["negativeValuesToNaN"] = negatives
        for model, part in scores.items():
            base = model.split("#")[0]
            seed_index = int(model.split("#")[1]) if "#" in model else None
            pr = metrics.pr_auc(label["eval"], part["eval"])
            for item in compare_scores(label["tune"], part["tune"], label["eval"], part["eval"]):
                rows.append({"workflow": name, "model": base, "seedIndex": seed_index, "prAuc": pr, **item})
        # fixed rules (no budget; tune_* columns = evaluation segment at the fixed cut, like the budget rows)
        fixed = [(f"fixed_{rule}", runtime, value, False) for rule, value in quant.items()]
        fixed += [(f"fixed_{z}_ge{cut:g}", scores[z], cut, True)
                  for z in ("robust_z", "robust_z_runtime", "robust_z_log", "robust_z_log_runtime", "robust_z_log_s",
                            "robust_z_log_s_runtime")
                  for cut in FIXED_Z_CUTS]
        for rule, values, cut, inclusive in fixed:
            alert_eval = values["eval"] >= cut if inclusive else values["eval"] > cut
            alert_tune = values["tune"] >= cut if inclusive else values["tune"] > cut
            pos, neg = label["eval"] == 1, label["eval"] == 0
            tp, fp = int((alert_eval & pos).sum()), int((alert_eval & neg).sum())
            rows.append({"workflow": name, "model": rule, "seedIndex": None, "prAuc": None, "budget": None,
                         "threshold": cut, "tune_recall": float(alert_eval[pos].mean()),
                         "tune_precision": tp / (tp + fp) if tp + fp else None,
                         "tune_normalShare": float(alert_eval[neg].mean()), "tune_alerts": int(alert_eval.sum()),
                         "tuneSegmentNormalShare": float(alert_tune[label["tune"] == 0].mean())})
        log(json.dumps({"workflow": name, "models": sorted({m.split('#')[0] for m in scores}),
                        "zeroMad": traits[name]["zeroMadColumnsFit"]}))
    return {"scope": scope, "rows": rows, "traits": traits, "orderCheckMaxRelDiff": max(v for v in checks.values() if v is not None),
            "settings": {"budgets": list(BUDGETS), "picked": PICKED, "seeds": list(SEEDS), "rowZFloor": ROW_Z_FLOOR,
                         "zClip": Z_CLIP, "fixedQuantiles": FIXED_QUANTILES, "logUnitScale": LOG_UNIT_SCALE,
                         "logZFloor": LOG_Z_FLOOR,
                         "fixedZCuts": list(FIXED_Z_CUTS)}}


def main(argv: Sequence[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    fb = sub.add_parser("flowbench")
    fb.add_argument("--data", type=Path, required=True)
    fb.add_argument("--runs", type=Path, required=True, help="the saved runs/external folder")
    fb.add_argument("--out", type=Path, required=True)
    fb.add_argument("--scope", default="normal_only", choices=common.TRAIN_SCOPES)
    fb.add_argument("--workflows", nargs="*")
    args = parser.parse_args(argv)
    result = flowbench_compare(args.data, args.runs, scope=args.scope, workflows=args.workflows)
    args.out.mkdir(parents=True, exist_ok=True)
    pd.DataFrame(result.pop("rows")).to_csv(args.out / f"flowbench_{args.scope}_rows.csv", index=False)
    (args.out / f"flowbench_{args.scope}_info.json").write_text(json.dumps(result, indent=1, default=str), encoding="utf-8")


if __name__ == "__main__":
    main()
