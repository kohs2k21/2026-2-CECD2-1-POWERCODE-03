"""Window models at the same alert count (analysis table; never a verdict, the RQ rules are untouched).

From saved window results (`runs/window/<plan>/<config>.json` + `.clean_scores.npz` + `.eval_ticks.parquet` +
`.eval_events.parquet` + `_units/{tune,eval}_window.parquet` with the `excluded` column) the thresholds are fitted
again for other daily budgets with the protocol's budget rule (`metrics.thresholds_for_budgets`: grouped non-injected
alerts, 10-minute gap, 1% non-injected share cap, budget x scored days) and the window frame's midnight rule (guard
ticks left out, as `run_eval.midnight_values` ③ guardRefit). Two ways per budget:

- `tune`: thresholds fitted on the TUNING clean units (the protocol way, what a deployment can do); the evaluation-day
  alerts then differ between models. At budget 24 this is the window main threshold guardRefit24 (checked against the
  saved result: `reproducesMain`).
- `eval`: thresholds fitted on the EVALUATION clean units to the budget (protocol evalBudgetReference: uses evaluation
  information, reference only) — every model then has (at most) the same evaluation-day alert count, so recalls are
  compared at equal alerts.

Output (counts only, no key names): `alerts.csv` (per configuration x way x budget: threshold, evaluation-day episodes
and alerting key-minutes per scored day, stoppedBy) and `cells.csv` (per configuration x way x budget x cell: events,
claim events, detected claim / all events). `summarize` turns them into the tables of the report.

    python -m research.evaluation.model_selection.budget_compare --runs <runs> --plan main_b --out <folder>
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Mapping, Sequence

import numpy as np
import pandas as pd

from . import _paths, metrics, run_eval

BUDGETS = (6, 12, 24, 48, 96, 192)
WAYS = ("tune", "eval")


def _units(folder: Path, segment: str, checksum: str | None) -> pd.DataFrame:
    path = folder / f"{segment}_window.parquet"
    table = pd.read_parquet(path)
    if "excluded" not in table:
        raise ValueError(f"{path.name}: no 'excluded' column (written by an older run_eval)")
    if checksum is not None and str(table["checksum"].iloc[0]) != checksum:
        raise ValueError(f"{path.name}: unit checksum differs from the result's")
    return table[["adapter", "process", "tick", "excluded"]].assign(injected=False)


def compare_config(path: Path, units_dir: Path, protocol: Mapping, budgets: Sequence[float] = BUDGETS
                   ) -> tuple[list[dict], list[dict]]:
    """(alert records, cell records) of one saved window configuration."""
    result = json.loads(path.read_text(encoding="utf-8"))
    config = result["config"]
    stem = path.with_suffix("")
    scores = np.load(stem.with_suffix(".clean_scores.npz"))
    checksums = result["evalClean"].get("unitChecksum", {})
    units = {segment: _units(units_dir, segment, checksums.get(segment)).assign(
        score=scores[segment].astype("float64")) for segment in ("tune", "eval")}
    scoring = protocol["scoring"]
    guard = int(protocol["injection"].get("midnightGuardMinutes", 0))
    cap, gap = scoring["budgetRule"]["maxAlertShare"], scoring["groupingGapMinutes"]
    days = {"tune": float(result["thresholds"]["budgetDays"]), "eval": float(result["days"]["evalScored"])}
    masks = {segment: table["excluded"].to_numpy(dtype=bool) | run_eval.in_midnight_guard(table["tick"], guard)
             for segment, table in units.items()}
    fitted = {way: metrics.thresholds_for_budgets(units[way], list(budgets), days[way], max_alert_share=cap,
                                                  gap_minutes=gap, exclude=masks[way]) for way in WAYS}
    events = pd.read_parquet(stem.with_suffix(".eval_events.parquet"))
    ticks = pd.read_parquet(stem.with_suffix(".eval_ticks.parquet"))
    ticks = ticks[~run_eval.in_midnight_guard(ticks["tick"], guard)]
    claim = events["claim"].astype(bool).to_numpy() if "claim" in events else np.ones(len(events), dtype=bool)
    evaluation = units["eval"]
    kept = ~masks["eval"]
    main = (result.get("midnight", {}).get("budgets", {}).get("budget24") or {}).get("guardRefit") or {}
    ident = {"model": config["model"], "setting": config["setting"], "seed": int(config["seed"]),
             "baseline": bool(config.get("baseline"))}
    alert_rows, cell_rows = [], []
    for way in WAYS:
        for budget in budgets:
            entry = fitted[way][budget]
            threshold = entry["threshold"]
            episodes = metrics.count_non_injected_episodes(evaluation, threshold, exclude=masks["eval"])
            minutes = int((metrics.at_or_above(evaluation["score"].to_numpy(), threshold) & kept).sum())
            found = run_eval.detect(events, ticks, threshold)["detected"].to_numpy(dtype=bool)
            record = {**ident, "way": way, "budget": budget, "threshold": threshold, "evalEpisodes": episodes,
                      "evalEpisodesPerScoredDay": episodes / days["eval"] if days["eval"] else None,
                      "evalAlertMinutes": minutes,
                      "evalAlertMinutesPerScoredDay": minutes / days["eval"] if days["eval"] else None,
                      "fitEpisodes": entry["episodes"], "stoppedBy": entry["stoppedBy"],
                      "alertShareNonInjected": entry["alertShareNonInjected"],
                      "noUsableThreshold": bool(threshold > units[way].loc[~masks[way], "score"].max())
                      if (~masks[way]).any() else True,
                      "evalScoredDays": days["eval"]}
            if way == "tune" and budget == 24 and main:
                saved = events.get("detected_guardRefit24")
                record["reproducesMain"] = bool(
                    np.isclose(threshold, float(main["threshold"])) and episodes == int(main["episodes"])
                    and (saved is None or np.array_equal(found, saved.to_numpy(dtype=bool))))
            alert_rows.append(record)
            table = pd.DataFrame({"cell": events["cell"].to_numpy(), "claim": claim, "detected": found})
            for cell, group in table.groupby("cell", sort=True):
                cell_rows.append({**ident, "way": way, "budget": budget, "cell": cell, "events": int(len(group)),
                                  "claimEvents": int(group["claim"].sum()),
                                  "detectedClaim": int((group["detected"] & group["claim"]).sum()),
                                  "detectedAll": int(group["detected"].sum())})
    return alert_rows, cell_rows


def run(runs: Path, plan: str, out: Path, budgets: Sequence[float] = BUDGETS, models: Sequence[str] | None = None) -> dict:
    protocol = _paths.load_protocol()
    folder = runs / "window" / plan
    alert_rows, cell_rows, failed = [], [], []
    for path in sorted(folder.glob("window__*.json")):
        if path.name.endswith(".failed.json"):
            continue
        model = path.name.split("__")[2]
        if models and model not in models:
            continue
        try:
            alerts, cells = compare_config(path, folder / "_units", protocol, budgets)
        except (OSError, ValueError, KeyError) as error:
            failed.append({"config": path.stem, "error": repr(error)[:300]})
            continue
        alert_rows += alerts
        cell_rows += cells
    out.mkdir(parents=True, exist_ok=True)
    pd.DataFrame(alert_rows).assign(plan=plan).to_csv(out / f"alerts_{plan}.csv", index=False)
    pd.DataFrame(cell_rows).assign(plan=plan).to_csv(out / f"cells_{plan}.csv", index=False)
    reproduces = [r.get("reproducesMain") for r in alert_rows if "reproducesMain" in r]
    summary = {"plan": plan, "configs": len({(r["model"], r["setting"], r["seed"]) for r in alert_rows}),
               "failed": failed, "reproducesMain": {"true": sum(bool(v) for v in reproduces),
                                                    "false": sum(not v for v in reproduces)},
               "budgets": list(budgets)}
    (out / f"summary_{plan}.json").write_text(json.dumps(summary, indent=1), encoding="utf-8")
    return summary


# ---------------------------------------------------------------- tables (run anywhere on the CSV files)

def recall_table(cells: pd.DataFrame, chosen: Mapping[str, str], cell_types: Mapping[str, str],
                 conclusion: Sequence[str], *, events: str = "claim") -> pd.DataFrame:
    """Per (model, way, budget): recall per sub-type (mean over the sub-type's cells of the seed-mean cell recall) and
    the lowest sub-type value over `conclusion` cells — the recommendation's 'lowest per-type recall' form. `chosen`:
    model -> setting (the tuning-chosen setting)."""
    column, total = ("detectedClaim", "claimEvents") if events == "claim" else ("detectedAll", "events")
    part = cells[cells["cell"].isin(conclusion) & cells.apply(lambda r: chosen.get(r["model"]) == r["setting"], axis=1)]
    part = part.assign(recall=part[column] / part[total].where(part[total] > 0))
    per_cell = part.groupby(["model", "way", "budget", "cell"])["recall"].mean().reset_index()
    per_cell["subType"] = per_cell["cell"].map(cell_types)
    per_type = per_cell.groupby(["model", "way", "budget", "subType"])["recall"].mean().unstack("subType")
    per_type["lowest"] = per_type.min(axis=1)
    return per_type.reset_index()


def alert_table(alerts: pd.DataFrame, chosen: Mapping[str, str]) -> pd.DataFrame:
    """Per (model, way, budget): seed-mean evaluation-day episodes and alerting key-minutes per scored day."""
    part = alerts[alerts.apply(lambda r: chosen.get(r["model"]) == r["setting"], axis=1)]
    return part.groupby(["model", "way", "budget"]).agg(
        episodesPerScoredDay=("evalEpisodesPerScoredDay", "mean"),
        alertMinutesPerScoredDay=("evalAlertMinutesPerScoredDay", "mean"),
        stoppedByShare=("stoppedBy", lambda s: float((s == "share").mean())),
        seeds=("seed", "nunique")).reset_index()


def main(argv: Sequence[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--runs", type=Path, required=True)
    parser.add_argument("--plan", required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--budgets", type=float, nargs="*", default=list(BUDGETS))
    parser.add_argument("--models", nargs="*")
    args = parser.parse_args(argv)
    budgets = [int(b) if float(b).is_integer() else b for b in args.budgets]
    print(json.dumps(run(args.runs, args.plan, args.out, budgets, args.models)))


if __name__ == "__main__":
    main()
