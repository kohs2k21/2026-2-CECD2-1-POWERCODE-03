"""Collect `run_eval` results into the tables behind RQ1-RQ5, the cost table and the type x level matrix figure.

Every rule here is the protocol `rqRules` entry of the same name (`RULES` maps each entry to its function; a test checks
the two lists are the same). The numbers (levels, minimum differences, ratios) are read from `rqRules`, not written
here. Summary (plan 3.4/3.5, proposed until the user confirms):
- setting choice and "best model per frame" use TUNING events only (event recall at the frame's main threshold —
  row budget24, window ③ guardRefit24 — over claim events)
- row main input = B for RQ1/RQ2/RQ4 (A is a separate sensitivity result)
- every evaluation number is the mean over seeds with the seed min-max range
- RQ1/RQ2 leave out structural cells (zero drop, count-only spikes) and "easy test" cells
"""
from __future__ import annotations

import json
import warnings
from pathlib import Path
from typing import Callable, Mapping, Sequence

import numpy as np
import pandas as pd

from . import _paths, injection, metrics, models

# rqRules.models.mainThreshold: every verdict uses the frame's main threshold — row = the tuning budget threshold
# (budget<b>), window = ③ guardRefit<b> (scoring.midnight). `ensure_main` writes them as one set of columns
# (`detected_main<b>`, `threshold_main<b>`, `noUsable_main<b>`, `evalEpisodesPerDay_main<b>`,
# `evalEpisodesPerScoredDay_main<b>`); a window result without ③ falls back to budget<b> and says so (`mainSource`)
MAIN = "main24"
MAIN_PREFIX = "main"
ALERTS_MAIN = f"evalEpisodesPerScoredDay_{MAIN}"  # scoring.alertsPerDay: per real scored day (main)
ALERTS_CALENDAR = f"evalEpisodesPerDay_{MAIN}"  # per calendar day (reference, the earlier value)
DEFAULT_MAIN_LABEL = {"row": "budget", "window": "guardRefit"}
STRUCTURAL_DESIGN = ("zero_drop", "sudden_spike_count")
# v9 catalog: the main cell generator per design type both frames score (feature mismatch: the window aux cell is the
# one both frames see; the main cell is ADBench Dependency in row input Bx, row frame only)
MAIN_GENERATORS = {"sudden_spike_count": "numalogic", "sudden_spike_count_elapsed": "numalogic", "zero_drop": "numalogic",
                   "gradual_drift": "numalogic", "feature_mismatch": "adbench", "feature_mismatch_window": "numalogic"}
CELL_COLUMNS = ["generator", "type", "design_type", "level", "cell_input", "variant"]
REFERENCE = "evalBudget24"  # rqRules.evalBudget: thresholds re-fitted on evaluation clean units (reference value only)


BUDGET_DISAGREEMENT = "partial_budget_disagreement"


def combine_answers(main: str | None, reference: str | None) -> str | None:
    """rqRules.evalBudget: an RQ answer stands only when the tuning-threshold answer and the evaluation-budget reference
    agree; when they differ it is `partial_budget_disagreement` (kept apart from an RQ's own 'partial'). No main answer
    -> cannot_judge; no reference answer -> the main answer as it is."""
    if main in (None, "cannot_judge"):
        return "cannot_judge"
    if reference in (None, "cannot_judge"):
        return main
    return main if main == reference else BUDGET_DISAGREEMENT


# ---------------------------------------------------------------- the frame's main threshold

def main_labels(rules: Mapping | None = None) -> dict:
    """{frame: threshold family} from rqRules.models.mainThreshold ('budget24' -> 'budget', 'guardRefit24' ->
    'guardRefit')."""
    spec = ((rules or {}).get("models") or {}).get("mainThreshold") or {}
    out = dict(DEFAULT_MAIN_LABEL)
    for frame, name in spec.items():
        out[frame] = str(name).rstrip("0123456789")
    return out


def _budget_sizes(configs: pd.DataFrame) -> list[int]:
    return sorted({int(c.removeprefix("threshold_budget")) for c in configs.columns
                   if c.startswith("threshold_budget") and c.removeprefix("threshold_budget").isdigit()})


def ensure_main(results: dict, rules: Mapping | None = None) -> dict:
    """Adds the main-threshold columns (in place, once): per configuration the frame's family (`main_labels`) when the
    result has it, else budget<b> (`mainSource` says which). Events get `detected_main<b>` from their configuration's
    family. Calendar and scored-day alerts both kept (`evalEpisodesPerDay_main<b>` reference,
    `evalEpisodesPerScoredDay_main<b>` main)."""
    configs = results.get("configs")
    if configs is None or not len(configs):
        return results
    labels = main_labels(rules if rules is not None else _paths.load_protocol().get("rqRules"))
    sizes = _budget_sizes(configs)
    if not sizes:
        return results
    if f"threshold_{MAIN_PREFIX}{sizes[0]}" not in configs:
        configs = configs.copy()
        family = configs["frame"].map(labels).fillna("budget").to_numpy()

        def value(i, name):
            if name not in configs:
                return np.nan
            item = configs.at[i, name]
            return np.nan if item is None else item

        def missing(item):
            return item is None or (isinstance(item, float) and np.isnan(item))

        source = {}
        for b in sizes:
            # the family's own threshold when the result has it, else the budget threshold (old result / row frame)
            use = np.array([label if label != "budget" and not missing(value(i, f"threshold_{label}{b}")) else "budget"
                            for i, label in zip(configs.index, family)], dtype=object)
            if b == 24 or not source:
                source = dict(zip(configs["id"], use))
            for kind in ("threshold", "noUsable", "evalEpisodesPerDay", "evalEpisodesPerScoredDay"):
                values = [value(i, f"{kind}_{label}{b}") for i, label in zip(configs.index, use)]
                if kind == "noUsable":  # not recorded -> a usable threshold (as before)
                    values = [False if missing(v) else bool(v) for v in values]
                configs[f"{kind}_{MAIN_PREFIX}{b}"] = values
        configs["mainSource"] = configs["id"].map(source)
        results["configs"] = configs
    source = results["configs"].set_index("id")["mainSource"]
    for segment in ("tune", "eval"):
        events = results.get(segment)
        if events is None or not len(events) or f"detected_{MAIN_PREFIX}{sizes[0]}" in events:
            continue
        events = events.copy()
        family = events["config"].map(source).fillna("budget").to_numpy()
        for b in sizes:
            budget = (events[f"detected_budget{b}"].to_numpy() if f"detected_budget{b}" in events
                      else np.zeros(len(events), dtype=bool))
            values = budget.astype(bool)
            for label in set(family) - {"budget"}:
                column = f"detected_{label}{b}"
                if column in events:
                    mask = (family == label) & events[column].notna().to_numpy()
                    values = np.where(mask, events[column].fillna(False).astype(bool).to_numpy(), values)
            events[f"detected_{MAIN_PREFIX}{b}"] = values
        results[segment] = events
    return results


def frame_main_note(results: dict) -> dict:
    """Which threshold each frame's verdicts used (rqRules.models.mainThreshold), with the configurations that fell
    back to budget24 because their result has no ③ value."""
    configs = results.get("configs")
    if configs is None or not len(configs) or "mainSource" not in configs:
        return {}
    out = {}
    for frame, group in configs.groupby("frame"):
        counts = group["mainSource"].value_counts().to_dict()
        out[frame] = {"sources": {str(k): int(v) for k, v in counts.items()}}
    return out


def fallback_counts(results: dict, rules: Mapping | None = None) -> dict:
    """Configurations whose main value had to fall back (old results): the frame's family threshold missing (window
    without ③ -> budget, `mainSource`), the scored-day alerts missing (-> calendar days, `_alerts_of`)."""
    ensure_main(results, rules)
    configs = results.get("configs")
    if configs is None or not len(configs):
        return {"mainThresholdFellBack": 0, "scoredDayAlertsMissing": 0}
    labels = main_labels(rules)
    wanted = configs["frame"].map(labels).fillna("budget")
    fell = int((configs["mainSource"].fillna("budget") != wanted).sum()) if "mainSource" in configs else 0
    scored = (pd.to_numeric(configs[ALERTS_MAIN], errors="coerce") if ALERTS_MAIN in configs
              else pd.Series(np.nan, index=configs.index))
    return {"mainThresholdFellBack": fell, "scoredDayAlertsMissing": int(scored.isna().sum())}


# ---------------------------------------------------------------- loading

def load(run_dir: Path) -> dict:
    """run_dir = runs/<bundle>/<plan>. Returns configs (one row per config), tune/eval event tables (with config id) and
    the per-cell evaluation PR-AUC table."""
    configs, tune, evaluation, cell_auc = [], [], [], []
    for path in sorted(Path(run_dir).glob("*.json")):
        if path.name.endswith(".failed.json") or path.name.startswith("external"):
            continue
        result = json.loads(path.read_text(encoding="utf-8"))
        if result.get("status") not in ("ok", "incomplete"):
            continue
        config = result["config"]
        row = {k: config[k] for k in ("id", "bundle", "plan", "frame", "input", "model", "setting", "seed", "baseline")}
        row["status"] = result["status"]
        row["missingCells"] = ",".join(result.get("missingCells", []))
        row["sensitivity"] = bool(getattr(models.REGISTRY.get(config["model"]), "sensitivity", False))
        for name, entry in result["thresholds"]["budgets"].items():
            row[f"noUsable_{name}"] = bool(entry.get("noUsableThreshold", False))
        row.update({f"threshold_{k}": v["threshold"] for k, v in result["thresholds"]["budgets"].items()})
        calibrated = result["thresholds"].get("evalCalibrated", {}).get("budgets", {})
        for name, entry in calibrated.items():
            ref = f"eval{name[0].upper()}{name[1:]}"
            row[f"threshold_{ref}"] = entry["threshold"]
            row[f"noUsable_{ref}"] = bool(entry.get("noUsableThreshold", False))
        row["missingCellsFinal"] = ",".join(result.get("missingCellsFinal", []))
        row["threshold_rate1pct"] = result["thresholds"]["rate1pct"]
        row.update({f"evalEpisodesPerDay_{k}": v["episodesPerDay"] for k, v in result["evalClean"]["observed"].items()})
        row.update({f"evalEpisodesPerScoredDay_{k}": v.get("episodesPerScoredDay")
                    for k, v in result["evalClean"]["observed"].items()})
        for name, entry in (result.get("midnight") or {}).get("budgets", {}).items():
            size = name.removeprefix("budget")
            for label in ("guardDrop", "guardRefit"):
                if label in entry:
                    row[f"threshold_{label}{size}"] = entry[label]["threshold"]
                    row[f"noUsable_{label}{size}"] = bool(entry[label].get("noUsableThreshold", False))
                    row[f"evalEpisodesPerDay_{label}{size}"] = entry[label]["episodesPerDay"]
                    row[f"evalEpisodesPerScoredDay_{label}{size}"] = entry[label]["episodesPerScoredDay"]
        settings = result.get("runSettings") or {}
        row["protocolSha256"] = settings.get("protocolSha256")
        row["splitSha256"], row["dataSha256"] = settings.get("splitSha256"), settings.get("dataSha256")
        row["keysLimit"] = settings.get("keysLimit")
        row["operational"] = bool((result.get("operational") or {}).get("isOperational", False))
        speed = result["timing"].get("perBatch1000") or {}
        row.update({"fitSec": result["timing"].get("fitSec"), "totalSec": result["timing"].get("totalSec"),
                    "peakMiB": result["memory"].get("peakMiB"), "p50Ms": speed.get("p50Ms"), "p95Ms": speed.get("p95Ms"),
                    "p95UsPerUnit": speed.get("p95UsPerUnit")})
        # recomputed input A cells (M-운영 on ADBench, "입력 A로 다시 계산") stay out of the PR-AUC values: the
        # configuration is compared on its own input's cells only
        row["tunePrAuc"] = np.nanmean([c["prAuc"] for c in result["tune"].values()
                                       if c.get("prAuc") is not None and not c.get("recomputedInput")] or [np.nan])
        configs.append(row)
        for cell, entry in result["eval"].items():
            if entry.get("recomputedInput"):
                continue
            cell_auc.append({"config": config["id"], "cell": cell, "prAuc": entry.get("prAuc"), "events": entry.get("events")})
        for segment, bucket in (("tune", tune), ("eval", evaluation)):
            file = path.with_suffix(f".{segment}_events.parquet")
            if file.exists():
                bucket.append(pd.read_parquet(file).assign(config=config["id"]))
    return {"configs": pd.DataFrame(configs), "tune": pd.concat(tune, ignore_index=True) if tune else pd.DataFrame(),
            "eval": pd.concat(evaluation, ignore_index=True) if evaluation else pd.DataFrame(),
            "cellPrAuc": pd.DataFrame(cell_auc), "dir": Path(run_dir)}


def _claim(events: pd.DataFrame) -> pd.DataFrame:
    return events[events["claim"].astype(bool)] if "claim" in events else events


def _select(events: pd.DataFrame, *, claim_only: bool = True, generators: Sequence[str] | None = None,
            types: Sequence[str] | None = None, exclude_types: Sequence[str] = (), levels: Sequence[str] | None = None,
            non_structural: bool = False, cells_out: Sequence[str] = (), variants_out: Sequence[str] = (),
            reasons_out: Sequence[str] = (), cell_inputs: Sequence[str] | None = None,
            pairs: Sequence[tuple[str, str]] | None = None, cells_in: Sequence[str] | None = None) -> pd.DataFrame:
    if not len(events):
        return events
    if "recomputed_input" in events:
        # M-운영's ADBench events on recomputed input A: only the M-운영 columns (`_model_recall`) read them; every
        # other comparison keeps "a configuration scores the cells of its own input"
        events = events[events["recomputed_input"].isna()]
    if claim_only:
        events = _claim(events)
    if generators is not None:
        events = events[events["generator"].isin(generators)]
    if types is not None:
        events = events[events["design_type"].isin(types)]
    if exclude_types:
        events = events[~events["design_type"].isin(exclude_types)]
    if levels is not None:
        events = events[events["level"].isin(levels)]
    if non_structural and "structural" in events:
        events = events[~events["structural"].astype(bool)]
    if len(cells_out):
        events = events[~events["cell"].isin(cells_out)]
    if cell_inputs is not None:
        column = "cell_input" if "cell_input" in events else "input"
        if column in events:  # None in the list keeps the cells without a row input (window cells the row frame scores)
            keep = events[column].isin([c for c in cell_inputs if c is not None])
            events = events[keep | events[column].isna()] if None in cell_inputs else events[keep]
    if len(variants_out) and "variant" in events:
        events = events[~events["variant"].isin(variants_out)]
    if len(reasons_out) and "claim_reason" in events:
        events = events[~events["claim_reason"].isin(reasons_out)]
    if pairs is not None:  # (generator, design type or the cell's own type) pairs
        events = events[pair_mask(events, pairs)]
    if cells_in is not None:
        events = events[events["cell"].isin(list(cells_in))]
    return events


def _own_types(table: pd.DataFrame) -> pd.Series:
    """The cell's own (catalog) type: the `type` column, else the second part of the cell id."""
    if "type" in table and table["type"].notna().all():
        return table["type"]
    return table["cell"].astype(str).str.split("/").str[1]


def pair_mask(table: pd.DataFrame, pairs: Sequence) -> np.ndarray:
    """Rows of `table` (events, cell table or strength curve) matching the [generator, type] pairs of an rqRules type
    list (rq1.types, rq5.rowTypes / windowTypes). The second item is a design type (v9-v13 lists) or the cell's own
    type (v14 sub-type lists: 2-a zero_drop_platform and 2-b sharp_drop_platform share the design type zero_drop, 3-a
    drift_mean_creep and 3-b throughput_decline_amplitude share gradual_drift, so a sub-type names its own type)."""
    wanted = {tuple(p) for p in pairs}
    if not len(table) or not wanted:
        return np.zeros(len(table), bool)
    generators = table["generator"].to_numpy()
    designs = (table["design_type"] if "design_type" in table
               else _own_types(table).map(lambda t: injection.DESIGN_TYPES.get(t, t))).to_numpy()
    own = _own_types(table).to_numpy()
    return np.array([(g, d) in wanted or (g, t) in wanted for g, d, t in zip(generators, designs, own)], dtype=bool)


# ---------------------------------------------------------------- setting and model choice (tuning only) — rqRules.settingChoice

def tune_score(results: dict, *, threshold: str = MAIN, **selection) -> pd.DataFrame:
    """Per config: tuning event recall at `threshold` over the selected events (claim events by default)."""
    ensure_main(results)
    events = _select(results["tune"], **selection)
    score = events.groupby("config")[f"detected_{threshold}"].mean().rename("tuneRecall") if len(events) else \
        pd.Series(dtype="float64", name="tuneRecall")
    return results["configs"].join(score, on="id")


def choose_settings(results: dict, **selection) -> pd.DataFrame:
    """Per (frame, input, model): the setting with the best seed-mean tuning recall (ties: tuning PR-AUC, then the first
    registered setting). Returns one row per (frame, input, model)."""
    table = tune_score(results, **selection)
    order = {name: {models.setting_id(s): i for i, s in enumerate(adapter.settings)} for name, adapter in models.REGISTRY.items()}
    summary = table.groupby(["frame", "input", "model", "setting"]).agg(tuneRecall=("tuneRecall", "mean"),
                                                                        tunePrAuc=("tunePrAuc", "mean")).reset_index()
    summary["order"] = [order.get(m, {}).get(s, 99) for m, s in zip(summary["model"], summary["setting"])]
    summary = summary.sort_values(["frame", "input", "model", "tuneRecall", "tunePrAuc", "order"],
                                  ascending=[True, True, True, False, False, True], na_position="last")
    return summary.groupby(["frame", "input", "model"], as_index=False).first()


def main_inputs(rules: Mapping) -> dict:
    """rqRules.rowMainInput: the row input used for RQ1/RQ2/RQ4 verdicts (window = 'W')."""
    return {"row": rules["rowMainInput"]["input"], "window": "W"}


def best_models(results: dict, *, input_by_frame: Mapping[str, str] | None = None, **selection) -> dict:
    """Best candidate (non-baseline) per frame by tuning recall with its chosen setting -> {frame: (model, setting)}."""
    chosen = choose_settings(results, **selection)
    baseline = {name for name, a in models.REGISTRY.items() if a.baseline or a.sensitivity}
    chosen = chosen[~chosen["model"].isin(baseline)]
    out = {}
    for frame, group in chosen.groupby("frame"):
        if input_by_frame and frame in input_by_frame:
            group = group[group["input"] == input_by_frame[frame]]
        if not len(group):
            continue
        top = group.sort_values(["tuneRecall", "tunePrAuc"], ascending=False, na_position="last").iloc[0]
        out[frame] = {"model": top["model"], "setting": top["setting"], "input": top["input"],
                      "tuneRecall": float(top["tuneRecall"]) if pd.notna(top["tuneRecall"]) else None}
    return out


def _configs_of(results: dict, frame: str, model: str, setting: str, kind: str) -> pd.DataFrame:
    table = results["configs"]
    return table[(table["frame"] == frame) & (table["model"] == model) & (table["setting"] == setting) & (table["input"] == kind)]


def _chosen_entry(chosen: pd.DataFrame, frame: str, model: str, kind: str) -> dict | None:
    hit = chosen[(chosen["frame"] == frame) & (chosen["model"] == model) & (chosen["input"] == kind)]
    return None if not len(hit) else {"model": model, "setting": hit.iloc[0]["setting"], "input": kind}


# ---------------------------------------------------------------- evaluation tables

def seed_summary(values: pd.Series) -> dict:
    array = values.dropna().to_numpy(dtype="float64")
    if not len(array):
        return {"mean": None, "min": None, "max": None, "seeds": 0}
    return {"mean": float(array.mean()), "min": float(array.min()), "max": float(array.max()), "seeds": int(len(array))}


def cell_table(results: dict, chosen: pd.DataFrame, *, threshold: str = MAIN, claim_only: bool = True,
               min_events: int | None = None, **selection) -> pd.DataFrame:
    """Evaluation event recall per (frame, input, model, CELL) for the chosen setting of each model: seed mean and
    min-max. A cell id keeps generator, type, level, the row input of an ADBench cell and its variant apart (two cells
    are never pooled). `belowMinEvents` marks cells with fewer events per seed than the protocol minimum."""
    ensure_main(results)
    events = results["eval"]
    if not len(events):
        return pd.DataFrame()
    events = _select(events, claim_only=claim_only, **selection)
    if not len(events) or f"detected_{threshold}" not in events:  # e.g. no evaluation-budget reference column
        return pd.DataFrame()
    if "structural" not in events:
        events = events.assign(structural=False)
    for column in CELL_COLUMNS:
        if column not in events:
            events = events.assign(**{column: None})
    configs = results["configs"].merge(chosen[["frame", "input", "model", "setting"]], on=["frame", "input", "model", "setting"])
    events = events.merge(configs[["id", "frame", "input", "model", "setting", "seed"]], left_on="config", right_on="id")
    keys = ["frame", "input", "model", "cell"]
    per_seed = events.groupby(keys + ["seed"]).agg(recall=(f"detected_{threshold}", "mean"),
                                                    events=("event_id", "size")).reset_index()
    attributes = events.groupby("cell")[CELL_COLUMNS + ["structural"]].first()
    minimum = min_events if min_events is not None else _paths.load_protocol()["injection"]["minEventsPerCell"]
    records = []
    for key, group in per_seed.groupby(keys):
        record = dict(zip(keys, key))
        record.update({c: attributes.loc[record["cell"], c] for c in CELL_COLUMNS + ["structural"]})
        record.update({f"recall_{k}": v for k, v in seed_summary(group["recall"]).items()})
        record["eventsPerSeed"] = float(group["events"].mean())
        record["belowMinEvents"] = bool(group["events"].min() < minimum)
        records.append(record)
    table = pd.DataFrame(records)
    if len(table):  # the catalog sub-type of the cell (rqRules.recommendation.typeKey)
        table["subType"] = table["cell"].map(cell_sub_type)
    if "realized_multiple" in events and len(table):
        multiple = events.groupby(keys)["realized_multiple"].median()
        table = table.join(multiple.rename("realizedMultipleMedian"), on=keys)
    return table


def cell_sub_type(cell_id: str) -> str | None:
    """The catalog sub-type (protocol injection.cells[].subType) of a cell id; None when the catalog has none."""
    return (injection.cell_entry(injection_cell(str(cell_id))) or {}).get("subType")


def frame_sub_types(rules: Mapping | None, frame: str) -> list | None:
    """rqRules.conclusionCells.frameSubTypes[frame]: the sub-types a frame judges (v14, coordinator 12/13: the count
    sub-types 1-a / 2-a / 2-b / 3-b by the window frame only, the row frame judges 1-b / 3-a); None = no such rule
    (every conclusion cell, older protocols)."""
    spec = ((rules or {}).get("conclusionCells") or {}).get("frameSubTypes")
    return list(spec[frame]) if isinstance(spec, Mapping) and frame in spec else None


def frame_cells(cells: Sequence[str], rules: Mapping | None, frame: str) -> list:
    """The cells of `cells` the frame judges (frame_sub_types); every cell when the protocol has no such rule."""
    allowed = frame_sub_types(rules, frame)
    return list(cells) if allowed is None else [c for c in cells if cell_sub_type(c) in allowed]


def realized_multiple_by_cell(events: pd.DataFrame) -> pd.DataFrame:
    """Distribution of `realized_multiple` per cell (count types): review advice 3/4 — busy minutes get small changes."""
    if "realized_multiple" not in events:
        return pd.DataFrame()
    unique = events.drop_duplicates("event_id")
    unique = unique[unique["realized_multiple"].notna()]
    return unique.groupby(["cell", "generator", "design_type", "level"])["realized_multiple"].describe(
        percentiles=[.1, .5, .9]).reset_index()


# ---------------------------------------------------------------- easy tests — rqRules.easyTest

def easy_cells(results: dict, rules: Mapping, *, cells_in: Sequence[str] | None = None) -> pd.DataFrame:
    """The one easy-test computation (final report, strength-curve table and every RQ): a cell is an easy test when a
    frame's one-line rule reaches seed-mean evaluation event recall >= ruleRecall over the cell's CLAIM events at the
    frame's main threshold (row budget24 on the cell's own input, window ③ guardRefit24). `cells_in`: the cells
    looked at (default: every evaluated cell)."""
    ensure_main(results, rules)
    rule = rules["easyTest"]
    events = results.get("eval")
    cells = list(cells_in) if cells_in is not None else (
        sorted(events["cell"].unique()) if events is not None and len(events) else [])
    kinds = main_inputs(rules)
    records = []
    for frame, model in rule["rules"].items():
        recall = family_recall(results, frame, model, None, kinds[frame], cells)
        for cell in cells:
            value = recall.get(cell, np.nan)
            if pd.isna(value):
                continue
            records.append({"frame": frame, "cell": cell, "ruleRecall": float(value),
                            "easy": bool(value >= rule["ruleRecall"])})
    return pd.DataFrame(records, columns=["frame", "cell", "ruleRecall", "easy"])


def _easy_set(results: dict, rules: Mapping, *, cells_in: Sequence[str] | None = None) -> set:
    table = easy_cells(results, rules, cells_in=cells_in)
    return set(table.loc[table["easy"].astype(bool), "cell"]) if len(table) else set()


# ---------------------------------------------------------------- RQ1 — rqRules.rq1

def _alerts_of(configs: pd.DataFrame, *, calendar: bool = False) -> float | None:
    """Seed mean of the non-injected grouped alerts per day at the frame's main threshold: per real scored day
    (scoring.alertsPerDay, main) or per calendar day (`calendar`, reference). A result without the scored-day value
    falls back to the calendar value."""
    if not len(configs):
        return None
    for column in ((ALERTS_CALENDAR,) if calendar else (ALERTS_MAIN, ALERTS_CALENDAR)):
        if column in configs:
            values = pd.to_numeric(configs[column], errors="coerce")
            if values.notna().any():
                return float(values.mean())
    return None


def alerts_per_day(results: dict, entries: Mapping[str, Mapping | None], *, calendar: bool = False) -> dict:
    """Evaluation-day non-injected grouped alerts per day (seed mean) of the chosen configurations at the frame's main
    threshold: per real scored day (main; `calendar` = per calendar day, reference) — shown next to every RQ table."""
    ensure_main(results)
    out = {}
    for label, item in entries.items():
        if not item:
            continue
        configs = _configs_of(results, item.get("frame", label), item["model"], item["setting"], item["input"])
        out[label] = _alerts_of(configs, calendar=calendar)
    return out


def _rq1_pairs(rule: Mapping) -> dict[str, list[tuple[str, str]]]:
    """rqRules.rq1.types: {design type: [[generator, design type of the cell], ...]} (v9); a plain list of design types
    (older protocols) takes MAIN_GENERATORS."""
    types = rule["types"]
    if isinstance(types, Mapping):
        return {design: [tuple(p) for p in pairs] for design, pairs in types.items()}
    return {design: [(MAIN_GENERATORS[design], design)] for design in types}


def _rq1_once(results: dict, rule: Mapping, best: Mapping, random: Mapping, easy: set, threshold: str, *,
              levels: Mapping[str, str | None] | None = None, cells_in: Sequence[str] | None = None,
              frame_rules: Mapping | None = None) -> dict:
    """`levels`: per design type the strength point judged (rqRules.strengthPoints: the lowest non-easy point; None =
    no such point -> not judged); default rule["level"]. `cells_in`: conclusion cells only."""
    chosen = choose_settings(results)
    table = cell_table(results, chosen, threshold=threshold, cells_in=cells_in)
    out, verdicts = [], []
    for design, pairs in _rq1_pairs(rule).items():
        level = (levels or {}).get(design, rule.get("level")) if levels is not None else rule.get("level")
        values, baseline = {}, {}
        for frame in ("row", "window"):
            for target, item in ((values, best[frame]), (baseline, random[frame])):
                if item is None:
                    target[frame] = None
                    continue
                hit = table[(table["frame"] == frame) & (table["model"] == item["model"]) & (table["input"] == item["input"])
                            & (table["level"] == level) & pair_mask(table, pairs)] \
                    if len(table) and level is not None else table.iloc[0:0] if len(table) else table
                target[frame] = hit.iloc[0].to_dict() if len(hit) else None
            if values[frame] and not frame_cells([values[frame]["cell"]], frame_rules, frame):
                values[frame] = None  # rqRules.conclusionCells.frameSubTypes: not a cell this frame judges
        cells = {v["cell"] for v in values.values() if v}
        verdict = "no_data"
        if cells & easy:
            verdict = "easy_test"
        elif any(v and v.get("belowMinEvents") for v in values.values()):
            verdict = "below_min_events"
        elif values["row"] and values["window"]:
            r, w = values["row"], values["window"]
            difference = r["recall_mean"] - w["recall_mean"]
            separated = r["recall_min"] > w["recall_max"] or w["recall_min"] > r["recall_max"]
            verdict = ("row" if difference > 0 else "window") if separated and abs(difference) >= rule["minDifference"] else "tie"
        if level is None:
            verdict = "no_non_easy_point"
        verdicts.append(verdict)
        out.append({"design_type": design, "level": level, "row": values["row"], "window": values["window"],
                    "random": baseline, "winner": verdict})
    judged = [v for v in verdicts if v in ("row", "window", "tie")]  # no_data / easy_test / below_min_events: not judged
    if not judged:
        answer = "cannot_judge"
    else:
        answer = "yes" if "row" in judged and "window" in judged else "partial" if ("row" in judged or "window" in judged) else "no"
    return {"types": out, "answer": answer, "judgedTypes": len(judged), "typesAsked": len(verdicts)}


def rq1(results: dict, rules: Mapping, *, input_by_frame: Mapping[str, str] | None = None,
        levels: Mapping[str, str | None] | None = None, cells_in: Sequence[str] | None = None,
        easy: set | None = None) -> dict:
    """Row best vs window best on the same events, per non-structural design type at the rule's level. A frame wins a
    type when the seed ranges do not overlap and the mean difference >= minDifference. Random baselines next to it;
    easy-test cells are listed and left out of the verdict. Done twice: at the tuning threshold (main) and at the
    evaluation-budget threshold (reference, rqRules.evalBudget); the answer is yes / no only when both agree."""
    rule = rules["rq1"]
    inputs = dict(input_by_frame or main_inputs(rules))
    best = best_models(results, input_by_frame=inputs)
    if "row" not in best or "window" not in best:
        return {"status": "missing_frame", "best": best, "answer": "cannot_judge"}
    chosen = choose_settings(results)
    easy = _easy_set(results, rules) if easy is None else set(easy)
    random = {"row": _chosen_entry(chosen, "row", "row_random", inputs["row"]),
              "window": _chosen_entry(chosen, "window", "window_random", "W")}
    main = _rq1_once(results, rule, best, random, easy, MAIN, levels=levels, cells_in=cells_in, frame_rules=rules)
    reference = _rq1_once(results, rule, best, random, easy, REFERENCE, levels=levels, cells_in=cells_in,
                          frame_rules=rules)
    alerts = alerts_per_day(results, {"row": {**best["row"], "frame": "row"}, "window": {**best["window"], "frame": "window"},
                                      "rowRandom": random["row"] and {**random["row"], "frame": "row"},
                                      "windowRandom": random["window"] and {**random["window"], "frame": "window"}})
    calendar = alerts_per_day(results, {"row": {**best["row"], "frame": "row"},
                                        "window": {**best["window"], "frame": "window"}}, calendar=True)
    return {"best": best, "inputs": inputs, "types": main["types"], "answerTuneThreshold": main["answer"],
            "judgedTypes": main["judgedTypes"], "typesAsked": main["typesAsked"],
            "threshold": "frame main threshold (rqRules.models.mainThreshold: row budget24, window guardRefit24)",
            "evalBudget": {"note": "reference: thresholds fitted on evaluation clean units", **reference},
            "answer": combine_answers(main["answer"], reference["answer"]), "evalAlertsPerDay": alerts,
            "evalAlertsPerCalendarDay": calendar,
            "alertsBasis": "per real scored day (24 h of wall-clock minutes with an evaluable tick); calendar days as reference",
            "structuralLeftOut": list(STRUCTURAL_DESIGN), "easyTestCells": sorted(easy)}


# ---------------------------------------------------------------- RQ2 (parallel) — rqRules.rq2

def _ticks(results: dict, config_id: str) -> pd.DataFrame:
    file = results["dir"] / f"{config_id}.eval_ticks.parquet"
    return pd.read_parquet(file) if file.exists() else pd.DataFrame(columns=["event_id", "tick", "score", "excluded"])


def parallel_detection(events: pd.DataFrame, row_ticks: pd.DataFrame, window_ticks: pd.DataFrame,
                       row_threshold: float, window_threshold: float) -> pd.DataFrame:
    """Per event: detected by either frame (row alert OR window alert inside [start + 1, end + W]); delay = earliest."""
    def first(ticks, threshold):
        hit = ticks[metrics.at_or_above(ticks["score"].to_numpy(), threshold)]
        return hit.groupby("event_id")["tick"].min()

    row_first, window_first = first(row_ticks, row_threshold), first(window_ticks, window_threshold)
    out = events[["event_id", "start_bin"]].drop_duplicates("event_id").copy()
    out["row_first"] = out["event_id"].map(row_first)
    out["window_first"] = out["event_id"].map(window_first)
    out["first"] = out[["row_first", "window_first"]].min(axis=1)
    out["detected"] = out["first"].notna()
    out["delay_minutes"] = out["first"] - out["start_bin"]
    return out


def _guard_dropped(ticks: pd.DataFrame) -> pd.DataFrame:
    """Window event ticks without the midnight guard ticks (scoring.midnight ③: the window main threshold)."""
    from . import events as event_rules

    guard = int(_paths.load_protocol()["injection"].get("midnightGuardMinutes", 0))
    if not len(ticks) or guard <= 0:
        return ticks
    return ticks[event_rules.minute_of_day_kst(ticks["tick"].to_numpy(dtype=np.int64)) >= guard]


def _parallel(results: dict, pair: Mapping[str, Mapping], rule: Mapping, selection: Mapping, *,
              total: int | None = None, prefix: str = MAIN_PREFIX) -> dict:
    """Split chosen on tuning events, then parallel vs alone on evaluation events for one (row, window) model pair.
    Also per design type (seed means). `total` = daily budget (default rule totalBudget). `prefix` = 'main' (the
    frame's main threshold: row budget<b>, window ③ guardRefit<b> — `ensure_main`; the window's midnight guard ticks
    are then not scored) or 'evalBudget' (thresholds re-fitted on evaluation clean units, reference); the split is
    chosen on tuning events either way. Row, window and parallel use the SAME cells: the cells both configurations scored
    (a cell only one frame scores, e.g. ADBench, drops out)."""
    ensure_main(results)
    total, splits = total or rule["totalBudget"], rule["splits"]
    configs = {f: _configs_of(results, f, pair[f]["model"], pair[f]["setting"], pair[f]["input"]) for f in ("row", "window")}
    seeds = sorted(set(configs["row"]["seed"]) & set(configs["window"]["seed"]))
    evaluation = _select(results["eval"], **selection)
    tune = _select(results["tune"], **selection)
    if len(evaluation):
        common = set(evaluation.loc[evaluation["config"].isin(configs["row"]["id"]), "cell"]) & set(
            evaluation.loc[evaluation["config"].isin(configs["window"]["id"]), "cell"])
        evaluation = evaluation[evaluation["cell"].isin(common)]
        tune = tune[tune["cell"].isin(common)] if len(tune) else tune
    choice = []
    for share_row, share_window in splits:
        budget_row = f"{MAIN_PREFIX}{int(total * share_row / 100)}"
        budget_window = f"{MAIN_PREFIX}{int(total * share_window / 100)}"
        recalls = []
        for seed in seeds:
            row_id = configs["row"][configs["row"]["seed"] == seed]["id"].iloc[0]
            window_id = configs["window"][configs["window"]["seed"] == seed]["id"].iloc[0]
            if not len(tune):
                continue
            r = tune[tune["config"] == row_id].set_index("event_id")[f"detected_{budget_row}"]
            w = tune[tune["config"] == window_id].set_index("event_id")[f"detected_{budget_window}"]
            common_events = r.index.intersection(w.index)
            recalls.append(float((r.loc[common_events] | w.loc[common_events]).mean()) if len(common_events) else np.nan)
        choice.append({"split": [share_row, share_window],
                       "tuneRecall": float(np.nanmean(recalls)) if recalls and not np.isnan(recalls).all() else None})
    picked = max(choice, key=lambda c: -1 if c["tuneRecall"] is None else c["tuneRecall"])
    share_row, share_window = picked["split"]
    per_seed, by_type = [], []
    for seed in seeds if len(evaluation) else []:
        row_config = configs["row"][configs["row"]["seed"] == seed].iloc[0]
        window_config = configs["window"][configs["window"]["seed"] == seed].iloc[0]
        events = evaluation[evaluation["config"] == row_config["id"]]
        alone = f"detected_{prefix}{total}"
        if not len(events) or alone not in events:
            continue
        window_ticks = _ticks(results, window_config["id"])
        if prefix == MAIN_PREFIX and window_config.get("mainSource") == "guardRefit":
            window_ticks = _guard_dropped(window_ticks)  # ③: guard ticks are not scored
        parallel = parallel_detection(events, _ticks(results, row_config["id"]), window_ticks,
                                      row_config[f"threshold_{prefix}{int(total * share_row / 100)}"],
                                      window_config[f"threshold_{prefix}{int(total * share_window / 100)}"])
        row_alone = events.set_index("event_id")[alone]
        window_alone = evaluation[evaluation["config"] == window_config["id"]].set_index("event_id")[alone]
        per_seed.append({"seed": seed, "parallel": float(parallel["detected"].mean()), "row": float(row_alone.mean()),
                         "window": float(window_alone.reindex(row_alone.index).astype(float).mean()),
                         "parallelMedianDelay": float(parallel["delay_minutes"].median()) if parallel["detected"].any() else None})
        kinds = events.drop_duplicates("event_id").set_index("event_id")["design_type"]
        both = pd.DataFrame({"design_type": kinds, "parallel": parallel.set_index("event_id")["detected"].reindex(kinds.index),
                             "row": row_alone.reindex(kinds.index), "window": window_alone.reindex(kinds.index)})
        for design, group in both.groupby("design_type"):
            by_type.append({"seed": seed, "design_type": design, "events": int(len(group)),
                            **{c: float(group[c].astype(float).mean()) for c in ("parallel", "row", "window")}})
    frame = pd.DataFrame(per_seed)
    types = pd.DataFrame(by_type)
    per_type = (types.groupby("design_type")[["parallel", "row", "window", "events"]].mean().reset_index().to_dict("records")
                if len(types) else [])
    summary = {name: seed_summary(frame[name]) for name in ("parallel", "row", "window")} if len(frame) else {}
    answer = "cannot_judge"
    if summary:
        p, r, w = summary["parallel"], summary["row"], summary["window"]
        answer = "yes" if p["min"] > max(r["max"], w["max"]) else "no"
    return {"pair": dict(pair), "thresholds": prefix, "budgetPerDay": total, "splitChoice": choice,
            "split": picked["split"], "cells": sorted(evaluation["cell"].unique()) if len(evaluation) else [],
            "perSeed": per_seed, "summary": summary, "perType": per_type, "answer": answer}


def _parallel_both(results: dict, pair: Mapping[str, Mapping], rule: Mapping, selection: Mapping, *,
                   total: int | None = None) -> dict:
    """Main (tuning thresholds) and reference (evaluation-budget thresholds); answer = combine_answers."""
    main = _parallel(results, pair, rule, selection, total=total)
    reference = _parallel(results, pair, rule, selection, total=total, prefix="evalBudget")
    return {**main, "answerTuneThreshold": main["answer"], "evalBudget": reference,
            "answer": combine_answers(main["answer"], reference["answer"])}


def rq2(results: dict, rules: Mapping, protocol: Mapping | None = None, *,
        input_by_frame: Mapping[str, str] | None = None, cells_in: Sequence[str] | None = None,
        easy: set | None = None, judged_cells: Sequence[str] | None = None) -> dict:
    """Parallel (row OR window) vs each frame alone at the same daily budget, on the main generators' claim cells at
    the judged points (`judged_cells`: the same points as RQ1, rqRules.strengthPoints.multiPointRule; without them the
    older single-level rule rq2.level) without structural and easy-test cells; the same for the two random baselines
    and for the operating pair M-운영 (`operationalParallel`: the operating row and window configurations OR-ed
    together). Sensitivities: every cell (design
    3.4: structural and fixed-value cells included, same cells for row, window and parallel) and 48/day. Each at the
    tuning thresholds and the evaluation-budget reference; no data -> cannot_judge."""
    rule = rules["rq2"]
    inputs = dict(input_by_frame or main_inputs(rules))
    best = best_models(results, input_by_frame=inputs)
    if "row" not in best or "window" not in best:
        return {"status": "missing_frame", "best": best, "answer": "cannot_judge"}
    chosen = choose_settings(results)
    easy = sorted(_easy_set(results, rules) if easy is None else easy)
    if judged_cells is not None:
        # rqRules.strengthPoints.multiPointRule: the same points as RQ1 — per type the lowest non-easy conclusion point
        main = {"claim_only": True, "non_structural": True, "cells_out": easy, "generators": rule["generators"],
                "cells_in": list(judged_cells)}
        level = "judged points (lowest non-easy conclusion point per type, as RQ1)"
    else:
        main = {"claim_only": True, "non_structural": True, "levels": [rule["level"]], "cells_out": easy,
                "generators": rule["generators"], **({"cells_in": list(cells_in)} if cells_in is not None else {})}
        level = rule["level"]
    out = {"best": best, "inputs": inputs, "level": level, "generators": rule["generators"], "easyTestCells": easy,
           "main": _parallel_both(results, best, rule, main)}
    out["answer"] = out["main"]["answer"]
    random = {"row": _chosen_entry(chosen, "row", "row_random", inputs["row"]),
              "window": _chosen_entry(chosen, "window", "window_random", "W")}
    out["random"] = _parallel_both(results, random, rule, main) if random["row"] and random["window"] else None
    operational = (rules.get("models") or {}).get("operational") or {}
    if {"row", "window"} <= set(operational):
        pair = {f: {"model": operational[f]["model"], "setting": operational[f]["setting"],
                    "input": operational[f]["input"]} for f in ("row", "window")}
        found = {f: _configs_of(results, f, pair[f]["model"], pair[f]["setting"], pair[f]["input"]) for f in pair}
        out["operationalParallel"] = ({**_parallel_both(results, pair, rule, main), "pair": pair,
                                       "note": "M-운영: the operating row and window configurations OR-ed together, "
                                               "same cells and split rule as the main comparison"}
                                      if all(len(v) for v in found.values()) else None)
    out["sensitivityAllCells"] = {**_parallel_both(results, best, rule, {"claim_only": False}),
                                  "note": "sensitivity NOT narrowed to the conclusion cells: every cell both frames "
                                          "scored (claim or not, failed validity included)"}
    out["sensitivityBudget48"] = _parallel_both(results, best, rule, main, total=rule["sensitivityBudget"])
    out["evalAlertsPerDay"] = alerts_per_day(results, {"row": {**best["row"], "frame": "row"},
                                                       "window": {**best["window"], "frame": "window"}})
    out["evalAlertsPerCalendarDay"] = alerts_per_day(results, {"row": {**best["row"], "frame": "row"},
                                                               "window": {**best["window"], "frame": "window"}},
                                                     calendar=True)
    return out


# ---------------------------------------------------------------- generator cross, RQ5 — rqRules.rq5

def generator_cross(results: dict, pairs: Sequence[tuple[str, str]], frame: str, kind: str) -> pd.DataFrame:
    """Setting chosen on tuning events of generator A, scored on evaluation events of generator B (same design types)."""
    records = []
    for tuned_on, tested_on in pairs:
        chosen = choose_settings(results, generators=[tuned_on])
        chosen = chosen[(chosen["frame"] == frame) & (chosen["input"] == kind)]
        table = cell_table(results, chosen)
        if not len(table):
            continue
        table = table[(table["generator"] == tested_on) & (table["frame"] == frame)]
        for row in table.to_dict("records"):
            records.append({"tunedOn": tuned_on, "testedOn": tested_on, **row})
    return pd.DataFrame(records)


def _pairs(groups: Mapping[str, Sequence]) -> dict[str, list[tuple[str, str]]]:
    return {label: [tuple(p) for p in pairs] for label, pairs in groups.items()}


def rq5(results: dict, rules: Mapping, *, frame: str, kind: str, groups: Mapping[str, Sequence], rule_model: str,
        selection: Mapping | None = None) -> pd.DataFrame:
    """Leave-one-type-out: setting chosen on tuning events of the other types; held-out type recall vs (a) the recall with
    the setting chosen on all types (>= ratio x) and (b) the one-line rule's recall. A type = a list of (generator,
    design_type) pairs (`groups`, protocol rq5.rowTypes / windowTypes), so the window's Feature Mismatch can come from
    another generator than its other types (recorded in `generators`). `selection` narrows the events further. Each
    recall at the tuning threshold (main) and the evaluation-budget threshold (reference); verdict = yes / no only when
    both agree, else partial. Models with one setting, baselines and sensitivity configurations: n/a."""
    ratio = rules["rq5"]["ratio"]
    selection = dict(selection or {})
    selection.setdefault("claim_only", False)
    groups = _pairs(groups)
    every = [p for pairs in groups.values() for p in pairs]
    records = []
    for held_out, held_pairs in groups.items():
        others = [p for label, pairs in groups.items() if label != held_out for p in pairs]
        chosen_out = choose_settings(results, pairs=others, **selection)
        chosen_all = choose_settings(results, pairs=every, **selection)
        tables = {(which, threshold): cell_table(results, chosen, threshold=threshold, pairs=held_pairs, **selection)
                  for which, chosen in (("out", chosen_out), ("all", chosen_all)) for threshold in (MAIN, REFERENCE)}
        if not len(tables[("out", MAIN)]):
            continue

        def recall(table, model):
            hit = table[(table["frame"] == frame) & (table["input"] == kind) & (table["model"] == model)] if len(table) else table
            return float(hit["recall_mean"].mean()) if len(hit) and hit["recall_mean"].notna().any() else None

        def verdict_of(adapter, loo, full, rule):
            if adapter is None or adapter.baseline or adapter.sensitivity or len(adapter.settings) == 1:
                return "n/a"
            if loo is None or full is None:
                return "no_data"
            if rule is None:  # no rule result or the rule's threshold is dead: nothing to beat (as in recommend)
                return "cannot_judge"
            return "yes" if loo >= ratio * full and loo > rule else "no"

        # the one-line rule counts only over its seeds with a usable threshold, and only with >= minLiveSeeds of them
        rule_recall = {}
        for threshold in (MAIN, REFERENCE):
            rule_chosen = chosen_all[(chosen_all["frame"] == frame) & (chosen_all["input"] == kind)
                                     & (chosen_all["model"] == rule_model)]
            live = live_baselines(results, rule_chosen, frame, kind, rules["recommendation"]["minLiveSeeds"], threshold)
            if rule_model not in live:
                rule_recall[threshold] = None
                continue
            subset = {**results, "configs": results["configs"][results["configs"]["id"].isin(live[rule_model])]}
            rule_recall[threshold] = recall(cell_table(subset, rule_chosen, threshold=threshold, pairs=held_pairs,
                                                       **selection), rule_model)
        own = tables[("out", MAIN)]
        for model in own[(own["frame"] == frame) & (own["input"] == kind)]["model"].unique():
            adapter = models.REGISTRY.get(model)
            values = {threshold: (recall(tables[("out", threshold)], model), recall(tables[("all", threshold)], model),
                                  rule_recall[threshold]) for threshold in (MAIN, REFERENCE)}
            main, reference = verdict_of(adapter, *values[MAIN]), verdict_of(adapter, *values[REFERENCE])
            verdict = (main if main in ("n/a", "no_data", "cannot_judge") or reference in ("n/a", "no_data")
                       else combine_answers(main, reference))
            records.append({"frame": frame, "input": kind, "heldOut": held_out,
                            "generators": ",".join(sorted({g for g, _ in held_pairs})), "model": model,
                            "recallLeaveOut": values[MAIN][0], "recallAllTypes": values[MAIN][1], "ruleRecall": values[MAIN][2],
                            "verdictTuneThreshold": main,
                            "ratioOnly": ("yes" if values[MAIN][0] >= ratio * values[MAIN][1] else "no")
                            if main == "cannot_judge" else None,
                            "evalBudget": {"recallLeaveOut": values[REFERENCE][0], "recallAllTypes": values[REFERENCE][1],
                                           "ruleRecall": values[REFERENCE][2], "verdict": reference},
                            "verdict": verdict})
    return pd.DataFrame(records)


def rq5_tables(results: dict, rules: Mapping, *, cells_in: Sequence[str] | None = None,
               frame_rules: Mapping | None = None) -> dict:
    """RQ5 for both frames as the protocol says (rqRules.rq5): row = ADBench types of the main row input (not-claimed
    robustness cells included), window = Spike / Zero-Drop / Gradual Drift / Feature Mismatch (Numalogic claim cells;
    Feature Mismatch = the Numalogic window cell, rq5.windowTypes)."""
    rule = rules["rq5"]
    kind = main_inputs(rules)["row"]
    def extra(frame):  # `frame_rules`: only the cells the frame judges (rqRules.conclusionCells.frameSubTypes)
        if cells_in is None:
            return {}
        return {"cells_in": frame_cells(cells_in, frame_rules, frame) if frame_rules is not None else list(cells_in)}

    # row: the cells of the main row input; v14 sub-type cells are window cells without a row input (None), which
    # every row input scores
    row = rq5(results, rules, frame="row", kind=kind, groups=rule["rowTypes"], rule_model="row_rule",
              selection={"claim_only": cells_in is not None, "cell_inputs": [kind, None], **extra("row")})
    window = rq5(results, rules, frame="window", kind="W", groups=rule["windowTypes"], rule_model="window_rule",
                 selection={"claim_only": True, **extra("window")})
    return {"row": row.to_dict("records"), "window": window.to_dict("records")}


# ---------------------------------------------------------------- RQ3 — rqRules.rq3

def _single_value_auc(anomaly: np.ndarray, normal: np.ndarray) -> float:
    from scipy.stats import rankdata

    ranks = rankdata(np.r_[normal, anomaly])
    n_a, n_n = len(anomaly), len(normal)
    return float((ranks[n_n:].sum() - n_a * (n_a + 1) / 2) / (n_a * n_n))


def _point_stats(anomaly: np.ndarray, normal: np.ndarray) -> dict:
    median = float(np.median(normal))
    return {"medianMultiple": float(np.median(anomaly) / median) if median > 0 else np.nan,
            "shareAboveNormalP95": float(np.mean(anomaly > np.percentile(normal, 95))),
            "singleValueAuc": _single_value_auc(anomaly, normal)}


def rq3_compare(synthetic_anomaly: Sequence[float], synthetic_normal: Sequence[float], real_anomaly: Sequence[float],
                real_normal: Sequence[float], rules: Mapping, *, seed: int = 0) -> dict:
    """One type: synthetic vs real anomalies, each relative to its own normal. Statistics 1/2/4 agree when their
    two-sided `interval` bootstrap intervals (95%: 2.5th-97.5th percentile) overlap; KS + Wasserstein (one statistic)
    agrees when both synthetic-vs-real distances of the ratio-to-normal-median samples are at or below the `interval`
    percentile (95th) of the real-vs-real bootstrap distances (one-sided: a distance has no lower side)."""
    from scipy.stats import ks_2samp, wasserstein_distance

    rule = rules["rq3"]
    rng = np.random.default_rng(seed)
    data = {name: np.asarray(values, dtype="float64") for name, values in
            (("sa", synthetic_anomaly), ("sn", synthetic_normal), ("ra", real_anomaly), ("rn", real_normal))}
    data = {k: v[np.isfinite(v)] for k, v in data.items()}
    if min(len(v) for v in data.values()) < 2:
        return {"verdict": "cannot_judge", "reason": "too_few_values"}
    low, high = (1 - rule["interval"]) / 2 * 100, (1 + rule["interval"]) / 2 * 100

    def boot(anomaly, normal):
        values = [_point_stats(rng.choice(anomaly, len(anomaly)), rng.choice(normal, len(normal)))
                  for _ in range(rule["bootstrap"])]
        frame = pd.DataFrame(values)
        return {c: (float(np.nanpercentile(frame[c], low)), float(np.nanpercentile(frame[c], high))) for c in frame}

    synthetic, real = boot(data["sa"], data["sn"]), boot(data["ra"], data["rn"])
    stats = {}
    for name in ("medianMultiple", "shareAboveNormalP95", "singleValueAuc"):
        a, b = synthetic[name], real[name]
        stats[name] = {"synthetic": a, "real": b, "agree": bool(a[0] <= b[1] and b[0] <= a[1])}
    s_ratio = data["sa"] / np.median(data["sn"]) if np.median(data["sn"]) > 0 else data["sa"]
    r_ratio = data["ra"] / np.median(data["rn"]) if np.median(data["rn"]) > 0 else data["ra"]
    null_ks, null_w = [], []
    for _ in range(rule["bootstrap"]):
        one, two = rng.choice(r_ratio, len(r_ratio)), rng.choice(r_ratio, len(r_ratio))
        null_ks.append(ks_2samp(one, two).statistic)
        null_w.append(wasserstein_distance(one, two))
    ks, w = float(ks_2samp(s_ratio, r_ratio).statistic), float(wasserstein_distance(s_ratio, r_ratio))
    one_sided = rule["interval"] * 100
    limit_ks, limit_w = float(np.percentile(null_ks, one_sided)), float(np.percentile(null_w, one_sided))
    stats["ksWasserstein"] = {"ks": ks, "ksLimit": limit_ks, "wasserstein": w, "wassersteinLimit": limit_w,
                              "agree": bool(ks <= limit_ks and w <= limit_w)}
    agreeing = sum(v["agree"] for v in stats.values())
    return {"statistics": stats, "agreeing": int(agreeing),
            "verdict": "similar" if agreeing >= rule["minAgreeing"] else "not_similar",
            "limit": "the statistics have a similar shape; this does not show the causes of the anomalies are the same"}


def rq3(samples: Mapping[str, Mapping | None], rules: Mapping) -> dict:
    """samples = {type: {"synthetic_anomaly", "synthetic_normal", "real_anomaly", "real_normal"} or None}; a type
    without real data is 'cannot_judge'. The samples per real source come from `external.rq34` (`run_eval --bundle
    rq34`)."""
    out = {}
    for name, item in samples.items():
        if not item or item.get("real_anomaly") is None or not len(item["real_anomaly"]):
            out[name] = {"verdict": "cannot_judge", "reason": "no_real_counterpart"}
            continue
        out[name] = rq3_compare(item["synthetic_anomaly"], item["synthetic_normal"], item["real_anomaly"],
                                item["real_normal"], rules)
    return out


# ---------------------------------------------------------------- RQ4 — rqRules.rq4

def rank_agreement(synthetic: Mapping[str, float], external: Mapping[str, float]) -> dict:
    """Spearman and Kendall over the shared points (model x setting), and whether the top model kind matches."""
    from scipy.stats import kendalltau, spearmanr

    common = sorted(set(synthetic) & set(external))
    if len(common) < 3:
        return {"points": len(common), "spearman": None, "kendall": None, "sameTop": None}
    a = [synthetic[k] for k in common]
    b = [external[k] for k in common]
    top = lambda d: max(common, key=lambda k: d[k]).split("__")[0]
    with warnings.catch_warnings():  # all-equal scores give NaN (rq4: cannot judge), not a warning
        warnings.simplefilter("ignore")
        rho, tau = float(spearmanr(a, b).statistic), float(kendalltau(a, b).statistic)
    return {"points": len(common), "spearman": rho, "kendall": tau, "sameTop": top(synthetic) == top(external)}


def synthetic_rank_points(results: dict, frame: str, kind: str, *, design_types: Sequence[str] | None = None) -> dict:
    """RQ4 points of the synthetic side: model__setting -> mean evaluation PR-AUC over claim cells and seeds
    (candidates only). `design_types` keeps only the claim cells of those design types (rqRules.rq4.typeMatched: the
    types an external dataset maps to)."""
    configs = results["configs"]
    if not len(configs):
        return {}
    configs = configs[(configs["frame"] == frame) & (configs["input"] == kind) & ~configs["baseline"].astype(bool)]
    if "sensitivity" in configs:
        configs = configs[~configs["sensitivity"].astype(bool)]
    claimed = _claim(results["eval"]) if len(results["eval"]) else results["eval"]
    if design_types is not None and len(claimed):
        claimed = claimed[claimed["design_type"].isin(list(design_types))]
    claim_cells = set(claimed["cell"]) if len(claimed) else set()
    table = results.get("cellPrAuc", pd.DataFrame())
    if not len(table) or not len(configs):
        return {}
    table = table[table["cell"].isin(claim_cells)].merge(configs[["id", "model", "setting"]], left_on="config", right_on="id")
    values = table.groupby(["model", "setting"])["prAuc"].mean()
    return {f"{m}__{s}": float(v) for (m, s), v in values.items() if pd.notna(v)}


def rq4(points: Mapping[tuple[str, str], tuple[Mapping[str, float], Mapping[str, float]]], rules: Mapping) -> dict:
    """points = {(frame, dataset): (synthetic points, external points)}. Verdict per pair and the median rho."""
    rule = rules["rq4"]
    pairs, rhos = [], []
    for (frame, dataset), (synthetic, external) in points.items():
        found = rank_agreement(synthetic, external)
        rho = found["spearman"]
        reason = None
        if rho is not None and not np.isfinite(rho):  # one side's scores are all equal: no ranking to compare
            found = {**found, "spearman": None, "kendall": None}
            rho, reason = None, "constant_scores"
        if rho is None:
            verdict = "cannot_judge"
            reason = reason or ("too_few_points" if found["points"] < 3 else None)
        elif rho >= rule["rhoYes"] and found["sameTop"]:
            verdict = "yes"
        elif rho < rule["rhoNo"]:
            verdict = "no"
        else:
            verdict = "partial"
        if rho is not None:
            rhos.append(rho)
        pairs.append({"frame": frame, "dataset": dataset, **found, "verdict": verdict, "reason": reason})
    return {"pairs": pairs, "medianSpearman": float(np.median(rhos)) if rhos else None}


# ---------------------------------------------------------------- cost and recommendation — rqRules.speed / recommendation

def speed_table(results: dict) -> pd.DataFrame:
    """Cost table: per (frame, input, model, setting) the seed means of fit time, decision time P50/P95 per batch and
    per unit, peak memory."""
    configs = results["configs"]
    columns = [c for c in ("fitSec", "p50Ms", "p95Ms", "p95UsPerUnit", "peakMiB") if c in configs]
    table = configs.groupby(["frame", "input", "model", "setting"])[columns].mean().reset_index()
    if "speedSource" in configs:
        table = table.join(configs.groupby(["frame", "input", "model", "setting"])["speedSource"].first(),
                           on=["frame", "input", "model", "setting"])
    return table


def discarded_vectors(cache: Path | None) -> pd.DataFrame:
    """Per ADBench cell over every seed and segment of an injection cache (`cache/<plan>`): vectors consumed (placed +
    discarded; the manifest's `vectorsUsed` is the cursor, so it already holds the discarded ones), vectors discarded
    (could not be a real row) and the discarded share = discarded / consumed. Goes next to the cell table (README
    limit: kept anomalies lean to slower rows)."""
    records = []
    for manifest in sorted(Path(cache).glob("s*/*/manifest.json")) if cache else []:
        for entry in json.loads(manifest.read_text(encoding="utf-8"))["batches"].values():
            log = entry.get("log", {})
            if "vectorsUsed" in log:
                records.append({"cell": entry["cell"], "vectorsConsumed": log["vectorsUsed"],
                                "vectorsDiscarded": log.get("vectorsDiscarded", 0), "rowsPlaced": log.get("rowsPlaced", 0)})
    columns = ["cell", "vectorsConsumed", "vectorsDiscarded", "rowsPlaced", "discardedVectorShare"]
    if not records:
        return pd.DataFrame(columns=columns)
    table = pd.DataFrame(records).groupby("cell")[columns[1:4]].sum().reset_index()
    consumed = table["vectorsConsumed"]
    table["discardedVectorShare"] = np.where(consumed > 0, table["vectorsDiscarded"] / consumed.where(consumed > 0, 1), np.nan)
    return table[columns]


def lowest_type_recall(table: pd.DataFrame, key: str = "design_type") -> tuple[float | None, dict]:
    """rqRules.recommendation "lowest per-type recall": mean over the cells of one type, then the minimum over types.
    A type = `key` (rqRules.recommendation.typeKey: v14 'subType' = the catalog sub-type; default the design type; a
    cell without a sub-type keeps its design type). Returns (lowest, {type: mean})."""
    if not len(table):
        return None, {}
    if key != "design_type" and key in table:
        table = table.assign(**{key: table[key].fillna(table["design_type"])})
    elif key != "design_type":
        key = "design_type"
    per_type = table.groupby(key)["recall_mean"].mean().dropna()
    return (float(per_type.min()) if len(per_type) else None), {k: float(v) for k, v in per_type.items()}


def live_baselines(results: dict, chosen: pd.DataFrame, frame: str, kind: str, min_seeds: int,
                   threshold: str = MAIN) -> dict[str, list[str]]:
    """Comparison baselines (rules, robust z; random ones never) -> config ids of their LIVE seeds (a usable threshold
    at `threshold`). A baseline with fewer than `min_seeds` live seeds is left out ('no comparison target')."""
    ensure_main(results)
    out = {}
    column = f"noUsable_{threshold}"
    for model in chosen["model"]:
        adapter = models.REGISTRY.get(model)
        if adapter is None or not adapter.baseline or model.endswith("_random"):
            continue
        setting = chosen[chosen["model"] == model].iloc[0]["setting"]
        own = _configs_of(results, frame, model, setting, kind)
        live = own[~own[column].astype(bool)] if column in own else own
        if len(live) >= min_seeds:
            out[model] = list(live["id"])
    return out


def recommend(results: dict, rules: Mapping, frame: str, *, threshold: str = MAIN, alerts: str | None = None,
              cells_in: Sequence[str] | None = None) -> dict:
    """Recommendation of one frame (rqRules.recommendation) over the claim cells the frame can see (row: structural
    cells left out). Out first: configurations whose evaluation-day non-injected grouped alerts exceed
    maxEvalAlertsFactor x the budget (seed mean), and cost over the limit. A candidate must beat the baselines: its
    lowest per-type recall (mean over a type's cells, minimum over types) >= the highest lowest per-type recall of the
    live baselines + minMargin. A baseline is averaged over its live seeds only (usable threshold); fewer than
    minLiveSeeds live seeds -> 'no comparison target'; no live baseline -> no recommendation (`no_comparison_baseline`).
    Order: lowest per-type recall, PR-AUC, fewer non-injected alerts per day, simpler model. Every value also at the
    evaluation-budget threshold (reference)."""
    ensure_main(results, rules)
    rule = rules["recommendation"]
    type_key = rule.get("typeKey", "design_type")
    kind = main_inputs(rules)[frame]
    chosen = choose_settings(results)
    chosen = chosen[(chosen["frame"] == frame) & (chosen["input"] == kind)]
    selection = {"non_structural": frame == "row", **({"cells_in": cells_in} if cells_in is not None else {})}
    table = cell_table(results, chosen, threshold=threshold, **selection)
    reference_table = cell_table(results, chosen, threshold=REFERENCE, **selection)
    speed = speed_table(results)
    # scoring.alertsPerDay: the cap and the high-baseline comparison use alerts per real scored day (calendar = reference)
    alert_column = alerts or ALERTS_MAIN
    if not len(table):
        return {"frame": frame, "recommended": None, "status": "no_data"}
    live = live_baselines(results, chosen, frame, kind, rule["minLiveSeeds"])
    dead = sorted(m for m in chosen["model"] if models.REGISTRY.get(m) and models.REGISTRY[m].baseline
                  and not m.endswith("_random") and m not in live)
    baseline_values = {}
    for model, ids in live.items():
        subset = {**results, "configs": results["configs"][results["configs"]["id"].isin(ids)]}
        own = cell_table(subset, chosen[chosen["model"] == model], threshold=threshold, **selection)
        baseline_values[model] = lowest_type_recall(own[own["model"] == model] if len(own) else own, type_key)[0]
    bar = max((v for v in baseline_values.values() if v is not None), default=None)
    # rqRules.recommendation.highBaseline (fixed before any result): when the best live baseline of the frame is already
    # above aboveRecall, "+ minMargin" cannot be met; a candidate then needs recall >= that baseline's AND non-injected
    # alerts per day <= that baseline's
    high = rule.get("highBaseline") or {}
    top = max(((m, v) for m, v in baseline_values.items() if v is not None), key=lambda item: item[1], default=None)
    high_mode = bool(top and frame in high.get("frames", []) and top[1] > high.get("aboveRecall", 2.0))
    top_alerts = None
    if top is not None:
        top_configs = results["configs"][results["configs"]["id"].isin(live[top[0]])]
        top_alerts = (float(top_configs[alert_column].mean()) if alerts else _alerts_of(top_configs)) \
            if len(top_configs) else None

    def speed_row(model):
        item = chosen[chosen["model"] == model]
        if not len(item):
            return None
        hit = speed[(speed["frame"] == frame) & (speed["input"] == kind) & (speed["model"] == model)
                    & (speed["setting"] == item.iloc[0]["setting"])]
        return hit.iloc[0] if len(hit) else None

    def p95(model):
        hit = speed_row(model)
        if hit is None or "p95UsPerUnit" not in hit or pd.isna(hit["p95UsPerUnit"]):
            return None
        return float(hit["p95UsPerUnit"])

    def source(model):
        """Where the decision speed came from (rqRules.speed): measured alone or inside the main run (default when the
        speed bundle was never run)."""
        hit = speed_row(model)
        if hit is None or p95(model) is None:
            return None
        value = hit.get("speedSource") if "speedSource" in hit else None
        return value if isinstance(value, str) else "main_run"

    alerts_given = alerts is not None
    reference = p95(rule["reference"][frame])
    reference_source = source(rule["reference"][frame])
    order = list(models.REGISTRY)
    alert_cap = rule["maxEvalAlertsFactor"] * rules["rq2"]["totalBudget"]
    candidates = []
    for model in chosen["model"]:
        adapter = models.REGISTRY.get(model)
        if adapter is None or adapter.baseline or adapter.sensitivity:
            continue
        own = table[table["model"] == model]
        cost = p95(model)
        cost_ok = None
        if cost is not None:
            cost_ok = (reference is None or cost <= rule["maxVsReference"] * reference) and (
                frame != "row" or cost <= rule["rowMaxUsPerUnit"])
        lowest, per_type = lowest_type_recall(own, type_key)
        lowest_ref, _ = lowest_type_recall(reference_table[reference_table["model"] == model] if len(reference_table)
                                           else reference_table, type_key)
        setting = chosen[chosen["model"] == model].iloc[0]["setting"]
        own_configs = _configs_of(results, frame, model, setting, kind)
        alerts = ((float(own_configs[alert_column].mean()) if alert_column in own_configs else None) if alerts_given
                  else _alerts_of(own_configs)) if len(own_configs) else None
        alerts_calendar = _alerts_of(own_configs, calendar=True)
        if high_mode:
            beats = None if lowest is None else bool(lowest >= bar - 1e-12 and alerts is not None
                                                      and top_alerts is not None and alerts <= top_alerts + 1e-12)
        else:
            beats = None if bar is None or lowest is None else bool(lowest >= bar + rule["minMargin"] - 1e-12)
        auc = results.get("cellPrAuc", pd.DataFrame())
        auc = auc[auc["config"].isin(own_configs["id"]) & auc["cell"].isin(own["cell"])]["prAuc"].mean() if len(auc) else np.nan
        reasons = []
        if alerts is not None and alerts > alert_cap:
            reasons.append("eval_alerts_over_cap")
        if cost_ok is False:
            reasons.append("cost_over_limit")
        if beats is False:
            reasons.append("baseline_not_beaten")
        candidates.append({"model": model, "setting": setting, "p95UsPerUnit": cost, "speedSource": source(model),
                           "costOk": cost_ok,
                           "lowestTypeRecall": lowest, "typeRecall": per_type, "lowestTypeRecallEvalBudget": lowest_ref,
                           "prAuc": None if pd.isna(auc) else float(auc), "evalAlertsPerDay": alerts,
                           "evalAlertsPerCalendarDay": alerts_calendar,
                           "beatsBaseline": beats, "excludedBecause": reasons, "order": order.index(model)})
    # speed sources (rqRules.speed): the cost comparison mixes values measured alone and inside the main runs when the
    # candidates with a cost and the reference model do not share one source
    sources = {c["speedSource"] for c in candidates if c["speedSource"] is not None}
    if reference_source is not None:
        sources.add(reference_source)
    out = {"frame": frame, "input": kind, "candidates": candidates, "referenceP95UsPerUnit": reference,
           "referenceSpeedSource": reference_source, "speedSources": sorted(sources),
           "speedSourcesMixed": len(sources) > 1,
           "baselineLowestTypeRecall": baseline_values, "baselineBar": bar, "deadBaselines": dead,
           "threshold": threshold, "alertsColumn": alert_column,
           "rule": "highBaseline" if high_mode else "minMargin", "highBaselineAlertsPerDay": top_alerts if high_mode else None,
           "liveBaselines": sorted(live), "evalAlertCap": alert_cap}
    if bar is None:
        return {**out, "recommended": None, "status": "no_comparison_baseline"}
    eligible = [c for c in candidates if not c["excludedBecause"] and c["beatsBaseline"] is True]
    eligible.sort(key=lambda c: (-c["lowestTypeRecall"], -(c["prAuc"] if c["prAuc"] is not None else -1),
                                 c["evalAlertsPerDay"] if c["evalAlertsPerDay"] is not None else np.inf, c["order"]))
    out["excludedAfterBeatingBaseline"] = {c["model"]: c["excludedBecause"] for c in candidates
                                           if c["beatsBaseline"] is True and c["excludedBecause"]}
    return {**out, "recommended": eligible[0]["model"] if eligible else None,
            "status": "ok" if eligible else recommendation_status(candidates)}


NOT_RECOMMENDED = {  # reasons of the candidates that beat the baselines -> status (rqRules.recommendation)
    frozenset({"eval_alerts_over_cap"}): "none_over_alert_budget",
    frozenset({"cost_over_limit"}): "none_over_cost_limit",
    frozenset({"eval_alerts_over_cap", "cost_over_limit"}): "none_over_alert_budget_and_cost",
}


def recommendation_status(candidates: Sequence[Mapping]) -> str:
    """Status when nothing is recommended: no candidate beat the baselines -> `none_baseline_is_not_beaten`; otherwise
    the reasons that left out the candidates that DID beat them (union over those candidates): alerts only ->
    `none_over_alert_budget`, cost only -> `none_over_cost_limit`, both (one candidate with both, or one with each) ->
    `none_over_alert_budget_and_cost`."""
    beaten = [c for c in candidates if c.get("beatsBaseline") is True]
    if not beaten:
        return "none_baseline_is_not_beaten"
    reasons = frozenset(r for c in beaten for r in c.get("excludedBecause", ()) if r != "baseline_not_beaten")
    return NOT_RECOMMENDED.get(reasons, "none_baseline_is_not_beaten")


def apply_speed(results: dict, speed_dir: Path | None) -> dict:
    """Use the decision speeds measured alone (`run_eval --bundle speed-row|speed-window`) when they exist: the mean
    per (frame, input, model, setting) replaces the values measured inside the main runs."""
    files = sorted(Path(speed_dir).glob("*.json")) if speed_dir and Path(speed_dir).exists() else []
    if not files:
        return results
    records = []
    for file in files:
        item = json.loads(file.read_text(encoding="utf-8"))
        config, timing = item["config"], item["perBatch1000"]
        records.append({k: config[k] for k in ("frame", "input", "model", "setting")} |
                       {k: timing.get(k) for k in ("p50Ms", "p95Ms", "p95UsPerUnit")})
    keys = ["frame", "input", "model", "setting"]
    columns = ["p50Ms", "p95Ms", "p95UsPerUnit"]
    speeds = pd.DataFrame(records).groupby(keys)[columns].mean().reset_index()
    configs = results["configs"].merge(speeds.rename(columns={c: f"{c}_alone" for c in columns}), on=keys, how="left")
    alone = configs["p95UsPerUnit_alone"].notna()
    for column in columns:  # only configurations measured alone change; the others keep the main-run values
        if column not in configs:
            configs[column] = np.nan
        configs[column] = configs[column].where(~alone, configs[f"{column}_alone"])
    configs["speedSource"] = np.where(alone, "measured_alone", "main_run")
    return {**results, "configs": configs.drop(columns=[f"{c}_alone" for c in columns])}


def report_summary(report: Mapping) -> dict:
    """Short terminal summary of a bundle report (answers only)."""
    out = {}
    for key in ("rq1", "rq2", "rq1InputA"):
        item = report.get(key)
        if isinstance(item, Mapping):
            main = item.get("answerTuneThreshold", item.get("main", {}).get("answerTuneThreshold")
                            if isinstance(item.get("main"), Mapping) else None)
            reference = (item.get("evalBudget") or (item.get("main") or {}).get("evalBudget") or {}).get("answer")
            out[key] = {"answer": item.get("answer"), "tuneThreshold": main, "evalBudget": reference}
    if isinstance(report.get("recommendation"), Mapping):
        out["recommended"] = {f: r.get("recommended") for f, r in report["recommendation"].items()}
    for key in ("window", "row"):
        if isinstance(report.get(key), list):
            out[f"{key}CrossRows"] = len(report[key])
    return out


# ---------------------------------------------------------------- rules registry (protocol rqRules <-> code)

RULES: dict[str, Callable | str] = {
    "settingChoice": choose_settings,
    "rowMainInput": main_inputs,
    "rq1": rq1,
    "rq2": rq2,
    "rq3": rq3,
    "rq4": rq4,
    "rq5": rq5_tables,
    "easyTest": easy_cells,
    "recommendation": recommend,
    "evalBudget": combine_answers,
    "speed": "run_eval.batch_speed",
    "emptyBins": "injection.build (events that change nothing are dropped and counted)",
    "conclusionCells": "aggregate.conclusion_cells",
    "models": "aggregate.strength_table (M-운영 / M-대표 columns)",
    "strengthPoints": "aggregate.strength_table / judged_points",
}


# ---------------------------------------------------------------- figure

def plot_matrix(table: pd.DataFrame, path: Path, *, title: str = "") -> Path:
    """Type x level matrix of evaluation event recall (seed mean; min-max under it). `table` = `cell_table` rows of one
    model/generator set."""
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    levels = [l for l in ("hard", "medium", "easy") if l in set(table["level"])]
    types = list(dict.fromkeys(table["design_type"]))
    grid = np.full((len(types), len(levels)), np.nan)
    labels = [["" for _ in levels] for _ in types]
    for row in table.itertuples(index=False):
        if row.level not in levels:
            continue
        i, j = types.index(row.design_type), levels.index(row.level)
        grid[i, j] = row.recall_mean
        labels[i][j] = f"{row.recall_mean:.2f}\n[{row.recall_min:.2f}-{row.recall_max:.2f}]"
    figure, axis = plt.subplots(figsize=(1.8 * len(levels) + 2.5, 0.8 * len(types) + 1.5))
    image = axis.imshow(grid, vmin=0, vmax=1, cmap="Blues")
    axis.set_xticks(range(len(levels)), levels)
    axis.set_yticks(range(len(types)), types)
    for i in range(len(types)):
        for j in range(len(levels)):
            value = grid[i, j]
            axis.text(j, i, labels[i][j], ha="center", va="center", fontsize=8,
                      color="white" if np.isfinite(value) and value > 0.6 else "black")
    axis.set_title(title or "event recall (seed mean, min-max)")
    figure.colorbar(image, ax=axis, fraction=0.046)
    figure.tight_layout()
    path.parent.mkdir(parents=True, exist_ok=True)
    figure.savefig(path, dpi=120)
    plt.close(figure)
    return path


def _plan_frames(runs: Path, plan: str) -> dict:
    """{frame: load(runs/<frame>/<plan>)} for the frames that have a result folder."""
    results = {}
    for frame in ("row", "window"):
        folder = Path(runs) / frame / plan
        if folder.exists():
            results[frame] = load(folder)
    return results


def _merge_frames(results: Mapping, runs: Path, plan: str) -> dict:
    merged = {key: pd.concat([r[key] for r in results.values()], ignore_index=True)
              for key in ("configs", "tune", "eval", "cellPrAuc")}
    merged["dir"] = _MultiDir([Path(runs) / f / plan for f in results])
    return apply_speed(merged, Path(runs) / "speed" / plan)


def load_plan(runs: Path, plan: str) -> dict | None:
    """Row and window results of one plan merged (`runs/<frame>/<plan>`), speeds measured alone applied — the same
    dict `bundle_report` works on; None when there is no result folder."""
    results = _plan_frames(runs, plan)
    return _merge_frames(results, runs, plan) if results else None


def bundle_report(bundle: str, runs: Path, plan: str, cache: Path | None = None) -> dict:
    protocol = _paths.load_protocol()
    rules = protocol["rqRules"]
    results = _plan_frames(runs, plan)
    if not results:
        return {"status": "no_results"}
    merged = _merge_frames(results, runs, plan)
    if bundle == "rq2":
        return {"rq1": rq1(merged, rules), "rq2": rq2(merged, rules, protocol),
                "rq1InputA": rq1(merged, rules, input_by_frame={"row": rules["rowMainInput"]["sensitivity"], "window": "W"}),
                "recommendation": {f: recommend(merged, rules, f) for f in results},
                "rq5": rq5_tables(merged, rules),
                "adbenchDiscarded": discarded_vectors(Path(cache) / plan if cache else None).to_dict("records"),
                "cost": speed_table(merged).to_dict("records")}
    pairs_window = [("numalogic", "local_benchmark"), ("local_benchmark", "numalogic")]
    pairs_row = [("adbench", "server_p02"), ("server_p02", "adbench")]
    kind = rules["rowMainInput"]["input"]
    return {"window": generator_cross(merged, pairs_window, "window", "W").to_dict("records"),
            "row": generator_cross(merged, pairs_row, "row", kind).to_dict("records")}


class _MultiDir:
    """Looks a file up in several run folders (row and window results live apart)."""

    def __init__(self, folders: Sequence[Path]):
        self.folders = list(folders)

    def __truediv__(self, name: str) -> Path:
        for folder in self.folders:
            if (folder / name).exists():
                return folder / name
        return self.folders[0] / name


# ---------------------------------------------------------------- final report: conclusion cells, strength curve, RQs
# (rqRules.conclusionCells / strengthPoints / models; README "결론 칸과 강도 곡선")

class AggregateError(RuntimeError):
    """The final report cannot be made as asked (missing or mismatching validity results)."""


PASS_TUNE = ("pass", "pass_no_observation")
PASS_EVAL = ("recheck_pass",)


def _latest_validity(runs: Path, plan: str, segment: str) -> tuple[dict | None, str | None]:
    """The validity.json of the highest attempt of the one seed folder of a segment; (None, reason) when absent."""
    root = Path(runs) / "validity" / plan / segment
    seeds = sorted(p for p in root.glob("s*") if p.is_dir()) if root.exists() else []
    if not seeds:
        return None, "no_validity_folder"
    if len(seeds) > 1:
        raise AggregateError(f"validity_several_seeds:{segment}:{[p.name for p in seeds]}")
    attempts = sorted((p for p in seeds[0].glob("a*") if (p / "validity.json").exists()),
                      key=lambda p: int(p.name[1:]) if p.name[1:].isdigit() else -1)
    if not attempts:
        return None, "no_validity_json"
    return json.loads((attempts[-1] / "validity.json").read_text(encoding="utf-8")), None


def ml_protocol_sha(results: dict) -> str | None:
    values = set(results["configs"]["protocolSha256"].dropna()) if "protocolSha256" in results["configs"] else set()
    if len(values) > 1:
        raise AggregateError("ml_results_mixed_protocol_hashes")
    return next(iter(values), None)


def check_validity_hash(sha: str | None, tune: Mapping | None, evaluation: Mapping | None) -> None:
    """The validity results must come from the same protocol settings as the ML results (`run_eval.provenance_sha`,
    `settings.protocolSha256` / `runSettings.protocolSha256`); otherwise the report stops."""
    for name, item in (("tune", tune), ("eval", evaluation)):
        if item is None:
            continue
        stored = (item.get("settings") or {}).get("protocolSha256")
        if sha is None or stored != sha:
            raise AggregateError(f"protocol_hash_mismatch:{name}: validity results and ML results were made with "
                                 "different protocol settings (or a hash is missing)")


def check_validity_settings(results: dict, tune: Mapping | None, evaluation: Mapping | None) -> list[str]:
    """Besides the protocol hash: the validity results and the ML results must use the same split and data file
    (`splitSha256`, `dataSha256` as recorded; a value missing on one side is not compared) -> AggregateError otherwise.
    Returns warnings: tuning and evaluation validity attempts differ, key limits differ."""
    configs = results["configs"]
    out = []
    for key in ("splitSha256", "dataSha256"):
        ml = set(configs[key].dropna()) if key in configs else set()
        if len(ml) > 1:
            raise AggregateError(f"ml_results_mixed_{key}")
        for name, item in (("tune", tune), ("eval", evaluation)):
            stored = ((item or {}).get("settings") or {}).get(key)
            if item is not None and stored is not None and ml and stored not in ml:
                raise AggregateError(f"{key}_mismatch:{name}: validity and ML results were made on another "
                                     f"{'split' if key == 'splitSha256' else 'data file'}")
    if tune is not None and evaluation is not None and tune.get("attempt") != evaluation.get("attempt"):
        out.append(f"validity attempts differ: tune a{tune.get('attempt')}, eval a{evaluation.get('attempt')}")
    limits = set(configs["keysLimit"].dropna()) if "keysLimit" in configs else set()
    for name, item in (("tune", tune), ("eval", evaluation)):
        stored = ((item or {}).get("settings") or {}).get("keysLimit")
        if item is not None and (stored is not None or limits) and {stored} != (limits or {None}):
            out.append(f"key limit differs: validity {name} {stored}, ML {sorted(limits) or None}")
    return out


def conclusion_cells(results: dict, tune: Mapping | None, evaluation: Mapping | None, *,
                     allow_unverified: bool = False) -> pd.DataFrame:
    """One row per cell seen in the ML evaluation events, joined by cell id with the tuning and evaluation validity
    results (rqRules.conclusionCells):
    - main / aux cell: conclusion = events-table claim AND tuning status pass / pass_no_observation AND evaluation status
      recheck_pass
    - fallback cell (zero-drop full stop): only when the TUNING validity.json `fallbackSwitches` lists it, with its own
      tuning `statusIfUsed` pass / pass_no_observation and evaluation `statusIfUsed` recheck_pass (the evaluation file
      never decides the switch)
    - failed, reference and cross cells are kept as rows with `conclusion` False and `group` 'reference' (the
      separate reference table)
    Without validity results: AggregateError, or with `allow_unverified` every claim cell is a conclusion cell marked
    validity 'unverified' (shown as 타당성 미확인; never silently)."""
    events = results["eval"]
    if not len(events):
        return pd.DataFrame()
    claim = events.groupby("cell")["claim"].apply(lambda s: bool(s.astype(bool).any())) if "claim" in events \
        else pd.Series(True, index=events["cell"].unique())
    reason = events.groupby("cell")["claim_reason"].first() if "claim_reason" in events else pd.Series(dtype=object)
    unverified = tune is None or evaluation is None
    if unverified and not allow_unverified:
        raise AggregateError("validity_results_missing: run --bundle validity (tune and eval) first, or "
                             "--allow-unverified-validity to mark every cell 'unverified'")
    tune_cells = (tune or {}).get("cells", {})
    eval_cells = (evaluation or {}).get("cells", {})
    switches = (tune or {}).get("fallbackSwitches", {})
    active = {c for entry in switches.values() if isinstance(entry, Mapping) for c in entry.get("fallbackCells", [])}
    equivalence = ((tune or {}).get("adbenchEquivalence") or {}).get("status")
    rows = []
    for cell in sorted(claim.index):
        t, e = tune_cells.get(cell, {}), eval_cells.get(cell, {})
        entry = injection.cell_entry(injection_cell(cell)) or {}
        role = t.get("role") or entry.get("role")
        record = {"cell": cell, "role": role, "claim": bool(claim[cell]), "claimReason": reason.get(cell),
                  "tuneStatus": t.get("status"), "evalStatus": e.get("status"), "fallbackActive": cell in active,
                  "userType": t.get("userType"), "point": t.get("point"), "modification": t.get("modification"),
                  "modificationParts": json.dumps(entry.get("modificationParts") or {}, ensure_ascii=False),
                  "causeFit": t.get("causeFit"),
                  "causeFitNote": "원인과 모양의 어울림 약함" if t.get("causeFit") == "weak" else None,
                  "adbenchEquivalence": equivalence if str(cell).startswith("adbench/") else None,
                  "discardShare": (t.get("checks", {}).get("G2") or {}).get("discardShare"),
                  "batchesFailed": (t.get("checks", {}).get("G3") or {}).get("batchesFailed"),
                  "impossibleRowsOnInjectedRows": (t.get("checks", {}).get("G2") or {}).get("impossibleTotal"),
                  "validity": "unverified" if unverified else "checked"}
        if unverified:
            # one validity file present: its failures still count (a failed cell is left out, shown as such)
            if t and role != "fallback" and t.get("status") not in PASS_TUNE:
                ok, why = False, f"tune:{t.get('status')}"
            elif e and role != "fallback" and e.get("status") not in PASS_EVAL:
                ok, why = False, f"eval:{e.get('status')}"
            else:
                ok, why = record["claim"], "validity_unverified"
        elif role == "fallback":
            ok = (cell in active and t.get("statusIfUsed") in PASS_TUNE and e.get("statusIfUsed") in PASS_EVAL)
            why = "fallback_used" if ok else ("fallback_not_switched" if cell not in active else "fallback_status")
        elif role in injection.CONCLUSION_ROLES:
            if not record["claim"]:
                ok, why = False, f"not_claim:{record['claimReason']}"
            elif not t:
                ok, why = False, "tune_validity_missing"
            elif t.get("status") not in PASS_TUNE:
                ok, why = False, f"tune:{t.get('status')}"
            elif not e:
                ok, why = False, "eval_validity_missing"
            elif e.get("status") not in PASS_EVAL:
                ok, why = False, f"eval:{e.get('status')}"
            else:
                ok, why = True, "passed"
        else:
            ok, why = False, f"role:{role}"
        record.update({"conclusion": bool(ok), "why": why, "group": "conclusion" if ok else "reference"})
        rows.append(record)
    # cells the validity check built but no ML event table has (no event left, e.g. G3 failed with 0 events): kept in
    # the reference table so they are never silently dropped
    for cell in sorted(set(tune_cells) - set(claim.index)):
        t, e = tune_cells[cell], eval_cells.get(cell, {})
        rows.append({"cell": cell, "role": t.get("role"), "claim": False, "claimReason": None,
                     "tuneStatus": t.get("status"), "evalStatus": e.get("status"), "fallbackActive": cell in active,
                     "userType": t.get("userType"), "point": t.get("point"), "modification": t.get("modification"),
                     "causeFit": t.get("causeFit"), "validity": "checked", "conclusion": False,
                     "why": "no_ml_events", "group": "reference"})
    return pd.DataFrame(rows)


def injection_cell(cell_id: str) -> injection.Cell:
    parts = cell_id.split("/")
    if len(parts) >= 5:
        return injection.Cell(parts[0], parts[1], parts[2], parts[3], parts[4])
    if len(parts) == 4:
        return injection.Cell(parts[0], parts[1], parts[2], None, parts[3])
    return injection.Cell(parts[0], parts[1], parts[2])


def with_fallback_claims(results: dict, cells: pd.DataFrame) -> dict:
    """Events of the fallback cells in use count as claim events (their catalog claim is pending until switched)."""
    used = set(cells.loc[cells["fallbackActive"].astype(bool) & cells["conclusion"].astype(bool), "cell"]) \
        if len(cells) else set()
    if not used:
        return results
    out = dict(results)
    for segment in ("tune", "eval"):
        table = results[segment]
        if len(table) and "claim" in table:
            table = table.copy()
            table.loc[table["cell"].isin(used), "claim"] = True
            out[segment] = table
    return out


def load_fixed(runs: Path, plan: str) -> pd.DataFrame:
    """Fixed-rule baselines' evaluation events (`run_eval --bundle fixed-rules`) with the seed."""
    folder = Path(runs) / "fixed" / plan
    frames = [pd.read_parquet(path).assign(seed=int(path.name.split(".")[0][1:]))
              for path in sorted(folder.glob("s*.eval_events.parquet"))] if folder.exists() else []
    return pd.concat(frames, ignore_index=True) if frames else pd.DataFrame()


def fixed_alerts(runs: Path, plan: str) -> dict:
    """Fixed rules' non-injected grouped alerts on the clean evaluation segment (seed mean): per real scored day (main)
    and per calendar day (reference)."""
    folder = Path(runs) / "fixed" / plan
    values: dict = {}
    for path in sorted(folder.glob("s*.json")) if folder.exists() else []:
        clean = (json.loads(path.read_text(encoding="utf-8")).get("clean") or {}).get("eval") or {}
        for name in ("hardRules", "p95Rule"):
            entry = clean.get(name) or {}
            for key in ("episodesPerScoredDay", "episodesPerDay"):
                if entry.get(key) is not None:
                    values.setdefault((name, key), []).append(float(entry[key]))
    return {name: {key: float(np.mean(values[(name, key)])) if (name, key) in values else None
                   for key in ("episodesPerScoredDay", "episodesPerDay")} for name in ("hardRules", "p95Rule")}


def _model_recall(results: dict, frame: str, model: str, setting: str | None, kind: str, threshold: str = MAIN, *,
                  cells_in: Sequence[str] | None = None, claim_only: bool = True) -> pd.Series:
    """Per cell: seed-mean evaluation event recall of one configuration family at the frame's main threshold, over the
    claim events (`claim_only`, every RQ value) or every event of the cell (the strength-curve rows of cells that are
    not conclusion cells: reference points, cross-check and reference cells have no claim events). Recomputed input A
    events (M-운영 on ADBench cells) are read here."""
    ensure_main(results)
    configs = results["configs"]
    mask = (configs["frame"] == frame) & (configs["model"] == model) & (configs["input"] == kind)
    if setting is not None:
        mask &= configs["setting"] == setting
    ids = set(configs.loc[mask, "id"])
    events = _claim(results["eval"]) if claim_only else results["eval"]
    events = events[events["config"].isin(ids)] if len(events) else events
    if cells_in is not None and len(events):
        events = events[events["cell"].isin(list(cells_in))]
    column = f"detected_{threshold}"
    if not len(events) or column not in events:
        return pd.Series(dtype="float64")
    seeds = configs.set_index("id")["seed"]
    events = events.assign(seed=events["config"].map(seeds))
    return events.groupby(["cell", "seed"])[column].mean().groupby("cell").mean()


def _cell_kind(cell: str, frame: str, default: str) -> str:
    """The row input a cell id names (generator/type/point/input/variant), else `default`."""
    parts = cell.split("/")
    return parts[3] if frame == "row" and len(parts) > 4 else default


def family_recall(results: dict, frame: str, model: str, setting: str | None, kind_default: str,
                  cells: Sequence[str], *, own_input: bool = True, all_events_cells: Sequence[str] = ()) -> dict:
    """{cell: seed-mean evaluation event recall} of one configuration family at the main threshold: on the cell's own
    input (`own_input`, row cells name it) or always `kind_default`; claim events, except the cells in
    `all_events_cells` (every event)."""
    everything = set(all_events_cells)
    cache: dict = {}
    out = {}
    for cell in cells:
        kind = _cell_kind(cell, frame, kind_default) if own_input else kind_default
        claim = cell not in everything
        if (kind, claim) not in cache:
            cache[(kind, claim)] = _model_recall(results, frame, model, setting, kind, MAIN, claim_only=claim)
        out[cell] = cache[(kind, claim)].get(cell, np.nan)
    return out


def strength_table(results: dict, cells: pd.DataFrame, fixed: pd.DataFrame, rules: Mapping,
                   fixed_clean: Mapping | None = None) -> pd.DataFrame:
    """rqRules.strengthPoints: per cell (= one strength point of a generator / type / variant / input) the seed means of
    the one-line rule, robust z, hard rules, rule-recommendation p95 rule, M-운영 and M-대표, per frame at its main
    threshold (rqRules.models.mainThreshold), plus the easy-test flag of the point."""
    spec = rules["models"]
    ensure_main(results, rules)
    kinds = main_inputs(rules)
    best = best_models(results, input_by_frame=kinds)
    chosen = choose_settings(results)
    columns = {}
    # the rows of cells that are not conclusion cells (reference points, cross-check / reference cells, failed
    # validity) show every event of the cell; conclusion cells and every RQ value use claim events only
    not_conclusion = list(cells.loc[~cells["conclusion"].astype(bool), "cell"]) if len(cells) else []

    def add(name, frame, model, setting, kind_default, *, own_input=True):
        columns[name] = family_recall(results, frame, model, setting, kind_default, list(cells["cell"]),
                                      own_input=own_input, all_events_cells=not_conclusion)

    for frame, model in rules["easyTest"]["rules"].items():
        add(f"oneLineRule_{frame}", frame, model, None, kinds[frame])
    add("robustZ_window", "window", "robust_z", None, "W")
    op = spec["operational"]
    for frame, item in op.items():
        add(f"Mop_{frame}", frame, item["model"], item["setting"], item["input"], own_input=False)
    for frame, item in best.items():
        add(f"Mrep_{frame}", frame, item["model"], item["setting"], kinds[frame])
    table = cells[["cell", "group", "conclusion", "role", "userType", "point", "causeFit"]].copy()
    for name, values in columns.items():
        table[name] = table["cell"].map(values)
    adbench = table["cell"].str.startswith("adbench/")
    table["Mop_row_basis"] = np.where(adbench & table["Mop_row"].notna(), "입력 A로 다시 계산",
                                      np.where(adbench, "값 없음(입력이 다름)", ""))
    for name in ("hardRules", "p95Rule"):
        column = f"detected_{name}"
        own = f"detectedByInjectedRow_{name}"
        if len(fixed) and column in fixed:
            per = fixed.groupby(["cell", "seed"])[column].mean().groupby("cell").mean()
            table[name] = table["cell"].map(per)
            if own in fixed:  # share of the events caught by an injected row of the event itself
                table[f"{name}_byInjectedRow"] = table["cell"].map(
                    fixed.groupby(["cell", "seed"])[own].mean().groupby("cell").mean())
        else:
            table[name] = np.nan
        if f"{name}_byInjectedRow" not in table:
            table[f"{name}_byInjectedRow"] = np.nan
        alerts = (fixed_clean or {}).get(name) or {}
        table[f"{name}_alertsPerScoredDay"] = alerts.get("episodesPerScoredDay")
        table[f"{name}_alertsPerCalendarDay"] = alerts.get("episodesPerDay")
    table["fixedRuleNote"] = ("fixed rules: outside the budget; p95Rule alerts on about 5% of normal rows by "
                              "construction, so its 'detected' share is inflated — read *_byInjectedRow next to it")
    table["eventsRead"] = np.where(table["cell"].isin(not_conclusion), "all events (not a conclusion cell)",
                                   "claim events")
    easy = _easy_set(results, rules, cells_in=list(table["cell"]))  # the one easy-test computation
    # easy is judged on claim events; the rows of non-conclusion cells show every event, so their easy stays empty
    table["easy"] = pd.Series(np.where(table["cell"].isin(not_conclusion), None, table["cell"].isin(easy)),
                              index=table.index, dtype="object")
    parts = table["cell"].str.split("/")
    table["generator"], table["type"] = parts.str[0], parts.str[1]
    table["variantInput"] = parts.str[3:].str.join("/")
    table["rank"] = table["point"].fillna(parts.str[2]).map(lambda p: difficulty_rank(p))
    for frame in ("row", "window"):  # rqRules.conclusionCells.frameSubTypes: is this a cell the frame judges
        judged = set(frame_cells([c for c, ok in zip(table["cell"], table["conclusion"].astype(bool)) if ok], rules, frame))
        table[f"{frame}FrameUse"] = np.where(table["cell"].isin(judged), "verdict", "reference")
    table["mRepresentative"] = json.dumps({f: f"{v['model']} {v['setting']} {v['input']}" for f, v in best.items()})
    return table.sort_values(["generator", "type", "variantInput", "rank"]).reset_index(drop=True)


def difficulty_rank(point: str) -> int:
    from . import difficulty

    return difficulty.strength_rank(point)


def judged_points(table: pd.DataFrame, rules: Mapping) -> dict:
    """rqRules.strengthPoints.multiPointRule: per RQ1 design type, the non-easy conclusion points with their values,
    and the point RQ1 judges = the lowest non-easy strength point (None when every point is easy or none passed)."""
    out = {}
    for design, pairs in _rq1_pairs(rules["rq1"]).items():
        matches = pair_mask(table.drop(columns=["design_type"], errors="ignore"), pairs)
        mine = table[matches & table["conclusion"].astype(bool).to_numpy()]
        easy_flag = mine["easy"].eq(True)
        points = mine[~easy_flag].sort_values("rank")
        judged = points.iloc[0]["rank"] if len(points) else None
        out[design] = {"nonEasyPoints": points.drop(columns=["mRepresentative"], errors="ignore").to_dict("records"),
                       "easyPoints": sorted(mine.loc[easy_flag, "cell"]),
                       "judgedPoint": points.iloc[0]["cell"].split("/")[2] if len(points) else None,
                       "judgedCells": sorted(points.loc[points["rank"] == judged, "cell"]) if len(points) else []}
    return out


def operational_values(results: dict, rules: Mapping, cells: Sequence[str]) -> dict:
    """rqRules.models: the M-운영 column next to a table — per frame the operating configuration's seed-mean event
    recall over `cells` (mean of the cells' values; the row frame reads ADBench cells on recomputed input A) and its
    non-injected alerts per real scored day (calendar day as reference)."""
    out = {}
    for frame, item in rules["models"]["operational"].items():
        series = _model_recall(results, frame, item["model"], item["setting"], item["input"], cells_in=list(cells))
        configs = _configs_of(results, frame, item["model"], item["setting"], item["input"])
        out[frame] = {"model": item["model"], "setting": item["setting"], "input": item["input"],
                      "recallByCell": {k: float(v) for k, v in series.dropna().items()},
                      "recall": float(series.mean()) if series.notna().any() else None,
                      "alertsPerScoredDay": _alerts_of(configs), "alertsPerCalendarDay": _alerts_of(configs, calendar=True),
                      "note": "M-운영 (operating configuration); ADBench cells of the row frame on input A recomputed "
                              "from the changed rows (입력 A로 다시 계산)" if frame == "row" else "M-운영"}
    return out


def _rq1_with_operational(rq: dict, results: dict, rules: Mapping, points: Mapping, table: pd.DataFrame) -> dict:
    """RQ1 types with the M-운영 column; the Feature Mismatch line shows (a) the main cell (ADBench Dependency, input
    Bx: row frame only) and (b) the aux cell both frames score (Numalogic window cell) — its verdict is the aux cell's.
    `featureMismatchSentence` only when RQ1 has a feature_mismatch type."""
    for entry in rq.get("types", []):
        design = entry["design_type"]
        cells = (points.get(design) or {}).get("judgedCells") or [v["cell"] for v in (entry.get("row"), entry.get("window"))
                                                                   if v]
        entry["operational"] = operational_values(results, rules, cells)
        if design != "feature_mismatch":
            continue
        main = table[table["type"] == "adbench_dependency"] if len(table) else table
        entry["basis"] = "보조 칸 기준"
        entry["auxCellNote"] = ("보조 칸(Numalogic 창 칸) — 두 틀 비교. 이 칸은 STATUS F 행을 만들어 하드룰(처리 상태)이 "
                                "원리상 잡는다")
        entry["mainCell"] = {
            "rows": main[[c for c in ("cell", "conclusion", "eventsRead", "group", "Mrep_row", "Mop_row", "Mop_row_basis",
                                      "oneLineRule_row", "hardRules", "p95Rule") if c in main]].to_dict("records")
            if len(main) else [],
            "windowFrame": f"시계열 틀 채점 안 함(행 최대 {injection.ADBENCH_MAX_ROWS_PER_EVENT}개만 바뀌는 칸)",
            "note": "주 칸(ADBench Dependency, 입력 Bx): 행 틀 값만"}
    # the sentence only when RQ1 has a feature_mismatch type (v9-v13; v14 sub-type lists have none), as
    # conclusion_sentences
    if "feature_mismatch" in _rq1_pairs(rules["rq1"]):
        rq["featureMismatchSentence"] = "RQ1의 Feature Mismatch 판정은 보조 칸(Numalogic 창 칸) 기준"
    return rq


def final_report(runs: Path, plan: str, *, validity_runs: Path | None = None, allow_unverified: bool = False,
                 allow_old_results: bool = False) -> dict:
    protocol = _paths.load_protocol()
    rules = protocol["rqRules"]
    results = load_plan(runs, plan)
    if results is None:
        raise AggregateError("no_ml_results")
    tune, tune_reason = _latest_validity(validity_runs or runs, plan, "tune")
    evaluation, eval_reason = _latest_validity(validity_runs or runs, plan, "eval")
    sha = ml_protocol_sha(results)
    check_validity_hash(sha, tune, evaluation)
    settings_warnings = check_validity_settings(results, tune, evaluation)
    cells = conclusion_cells(results, tune, evaluation, allow_unverified=allow_unverified)
    results = with_fallback_claims(results, cells)
    ensure_main(results, rules)
    fallbacks = fallback_counts(results, rules)
    if any(fallbacks.values()) and not allow_old_results:
        # a window result without ③ or a result without scored-day alerts would silently change the verdict basis
        raise AggregateError(f"old_results_need_fallback:{json.dumps(fallbacks)} (rerun, or --allow-old-results)")
    fixed = load_fixed(runs, plan)
    fixed_clean = fixed_alerts(runs, plan)
    table = strength_table(results, cells, fixed, rules, fixed_clean)
    conclusion = list(cells.loc[cells["conclusion"].astype(bool), "cell"]) if len(cells) else []
    easy = set(table.loc[table["easy"].eq(True), "cell"])
    points = judged_points(table, rules)
    levels = {design: entry["judgedPoint"] for design, entry in points.items()}
    judged_cells = sorted({c for entry in points.values() for c in entry.get("judgedCells", [])})
    # RQ2 needs both frames: only cells both frames judge (rqRules.conclusionCells.frameSubTypes)
    judged_cells = [c for c in frame_cells(judged_cells, rules, "row") if c in frame_cells(judged_cells, rules, "window")]
    recommend_cells = [c for c in conclusion if c not in easy]
    report = {
        "plan": plan, "protocolSha256": sha,
        "validity": {"tune": tune_reason or "ok", "eval": eval_reason or "ok",
                     "unverified": bool(len(cells) and (cells["validity"] == "unverified").any()),
                     "tuneAttempt": (tune or {}).get("attempt"), "evalAttempt": (evaluation or {}).get("attempt"),
                     "adbenchEquivalence": (tune or {}).get("adbenchEquivalence"),
                     "warnings": settings_warnings,
                     "note": "impossible-row counts (G2) are counted on the injected rows"},
        "fallbacks": {**fallbacks, "allowed": allow_old_results,
                      "note": "configurations read with a fallback (old results, --allow-old-results): main threshold "
                              "-> budget24, alerts per scored day -> per calendar day"},
        "thresholds": {"rule": "row frame: budget24; window frame: ③ guardRefit24 (rqRules.models.mainThreshold); "
                               "① current and ② guardDrop are reference columns",
                       "sources": frame_main_note(results),
                       "alertsPerDay": "per real scored day (24 h of wall-clock minutes with an evaluable tick, "
                                       "scoring.alertsPerDay); per calendar day next to it as reference"},
        "cells": cells.to_dict("records"),
        "conclusionCells": conclusion,
        "referenceTable": cells[~cells["conclusion"].astype(bool)].to_dict("records") if len(cells) else [],
        "strengthCurve": table.to_dict("records"),
        "judgedPoints": points,
        "rq1": _rq1_with_operational(rq1(results, rules, levels=levels, cells_in=conclusion, easy=easy), results,
                                     rules, points, table),
        "rq2": {**rq2(results, rules, protocol, cells_in=conclusion, easy=easy, judged_cells=judged_cells),
                "operational": operational_values(results, rules, judged_cells)},
        "rq5": {**rq5_tables(results, rules, cells_in=conclusion, frame_rules=rules),
                "operational": operational_values(results, rules, conclusion)},
        "frameSubTypes": {"row": frame_sub_types(rules, "row"), "window": frame_sub_types(rules, "window"),
                          "note": "the sub-types each frame judges (rqRules.conclusionCells.frameSubTypes); row-frame "
                                  "values of the other cells are shown as reference only (strengthCurve rowFrameUse)"},
        "recommendation": {"row": recommend(results, rules, "row", cells_in=frame_cells(recommend_cells, rules, "row")),
                           "window": recommend(results, rules, "window",
                                               cells_in=frame_cells(recommend_cells, rules, "window")),
                           "operational": operational_values(results, rules, recommend_cells)},
        "fixedRules": {"note": "outside the budget: fixed rules alert as they are; never ranked against the models",
                       "seeds": sorted(fixed["seed"].unique().tolist()) if len(fixed) else [],
                       "cleanAlerts": fixed_clean},
        "sentences": conclusion_sentences(cells, rules),
    }
    return report


def conclusion_sentences(cells: pd.DataFrame, rules: Mapping | None = None) -> list[str]:
    """Plain notes attached to the conclusion cells (rqRules.conclusionCells.sentenceNotes). The Feature Mismatch note
    only when RQ1 has a feature_mismatch type (v9-v13; v14 sub-type lists have none)."""
    out = []
    if rules is None or "feature_mismatch" in _rq1_pairs(rules["rq1"]):
        out.append("RQ1의 Feature Mismatch 판정은 보조 칸(Numalogic 창 칸) 기준")
    for row in cells.to_dict("records") if len(cells) else []:
        if row.get("conclusion") and row.get("causeFit") == "weak":
            out.append(f"{row['cell']}: 원인과 모양의 어울림 약함")
        if row.get("conclusion") and row.get("validity") == "unverified":
            out.append(f"{row['cell']}: 타당성 미확인")
    return out


def final_summary(report: Mapping) -> dict:
    return {"conclusionCells": len(report.get("conclusionCells", [])),
            "fallbacks": {k: v for k, v in (report.get("fallbacks") or {}).items() if k != "note"},
            "validity": {k: report["validity"].get(k) for k in ("tune", "eval", "unverified")},
            "rq1": report.get("rq1", {}).get("answer"), "rq2": report.get("rq2", {}).get("answer"),
            "recommendation": {f: (v or {}).get("recommended") for f, v in report.get("recommendation", {}).items()},
            "judgedPoints": {k: v.get("judgedPoint") for k, v in report.get("judgedPoints", {}).items()}}
