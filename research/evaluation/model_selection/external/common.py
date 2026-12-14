"""Shared pieces of the external-data runs (plan 4): label classes, unit sets, the threshold rules and one configuration.

Same rules as the main evaluation where the data allows (`external_protocol.json`):
- the same model adapters (`models.REGISTRY`, every candidate + baseline of the frame), the same settings and seeds
- two training scopes (`trainScope`, both reported): `normal_only` (main, plan 4 — the model fits the training units
  labelled normal and the main threshold is the 1% alert rate over the tuning units labelled normal, as the main
  evaluation fits normal data and sets thresholds on non-injected units) and `unlabeled_all` (sensitivity — labels not
  used: every training unit, threshold over every non-excluded tuning unit). Labels only pick normal units; they never
  choose settings or models. Thresholds come from the TUNING segment only; the evaluation segment is only scored
- with time the 24/day grouped budget of the same scope is reported next to the main 1% rate
- unit label 1 = in-scope anomaly, 0 = normal; out-of-scope / unmapped labels are excluded (protocol
  `scoring.exclusion.outOfScopeLabels`) from PR-AUC, alert rates and threshold search
- resume: a finished result (`status: ok`) with the same run settings is skipped; other settings stop the run
"""
from __future__ import annotations

import hashlib
import json
import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Mapping, Sequence

import numpy as np
import pandas as pd

from .. import _paths, metrics, models, run_eval

EXTERNAL_PROTOCOL = _paths.PACKAGE_DIR / "external_protocol.json"
NORMAL, IN_SCOPE, OUT_OF_SCOPE, UNMAPPED = "normal", "in_scope", "out_of_scope", "unmapped"
LABEL_CLASSES = (NORMAL, IN_SCOPE, OUT_OF_SCOPE, UNMAPPED)
EXTERNAL_INPUT = "X"  # the configuration id's input part: the dataset's own columns, not ESB input A / B
TRAIN_SCOPES = ("normal_only", "unlabeled_all")  # main first
MAIN_SCOPE = TRAIN_SCOPES[0]
MAIN_THRESHOLD = {"normal_only": "normalRate1pct", "unlabeled_all": "rate1pct"}


def load_external_protocol(path: str | Path | None = None) -> dict:
    return json.loads(Path(path or EXTERNAL_PROTOCOL).read_text(encoding="utf-8"))


HASHED_COMMON = ("version", "training", "thresholds", "scoring")  # the shared settings the runs read


def external_sha(dataset: str, path: str | Path | None = None) -> str:
    """Hash of the settings one dataset's runs depend on (canonical JSON): the shared sections (`HASHED_COMMON`) and
    that dataset's own block `datasets.<dataset>` only — editing another dataset's block (or the descriptive tables
    `note`, `structureMap`, `typeMap`, `metricSubstitutes`) never blocks resuming this dataset's runs."""
    content = load_external_protocol(path)
    if dataset not in content["datasets"]:
        raise ValueError(f"unknown_external_dataset:{dataset}")
    part = {"common": {k: content.get(k) for k in HASHED_COMMON}, "dataset": dataset,
            "settings": content["datasets"][dataset]}
    return hashlib.sha256(json.dumps(part, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()


# ---------------------------------------------------------------- labels

@dataclass(frozen=True)
class LabelRule:
    pattern: re.Pattern
    label_class: str
    design_type: str | None
    name: str | None


def label_rules(entries: Sequence[Mapping]) -> list[LabelRule]:
    rules = []
    for entry in entries:
        if entry["class"] not in LABEL_CLASSES:
            raise ValueError(f"invalid_label_class:{entry['class']}")
        rules.append(LabelRule(re.compile(entry["pattern"]), entry["class"], entry.get("designType"), entry.get("name")))
    return rules


def classify_label(value: Any, rules: Sequence[LabelRule]) -> tuple[str, str | None, str]:
    """(class, design type, label name) of one raw label value; the first matching rule wins, no match = unmapped."""
    text = "" if value is None or (isinstance(value, float) and np.isnan(value)) else str(value)
    for rule in rules:
        if rule.pattern.search(text):
            return rule.label_class, rule.design_type, rule.name or text.strip()
    return UNMAPPED, None, text.strip()


def classify_labels(values: pd.Series, rules: Sequence[LabelRule], cache: dict | None = None) -> pd.DataFrame:
    """Vectorised `classify_label` (one regex pass per distinct value). Columns label_class, design_type, label_name."""
    cache = {} if cache is None else cache
    raw = values.astype("object")
    for value in pd.unique(raw):
        if value not in cache:
            cache[value] = classify_label(value, rules)
    mapped = [cache[v] for v in raw]
    return pd.DataFrame(mapped, columns=["label_class", "design_type", "label_name"], index=values.index)


# ---------------------------------------------------------------- unit sets

@dataclass
class Segment:
    """Units of one segment. `inputs` = model input per adapter input kind ('row' | 'features' | 'sequence');
    `table` = adapter, process, tick (-1 without time), uid, label (1 in-scope / 0 normal), excluded, category;
    `meta` = what the baselines read (row: adapter, process, tick, uid, elapsed_raw; window: the tick table)."""
    inputs: dict[str, np.ndarray]
    table: pd.DataFrame
    meta: pd.DataFrame
    extra: dict = field(default_factory=dict)

    def units(self, kind: str) -> run_eval.Units:
        return run_eval.Units(self.table, self.inputs[kind], self.meta, self.extra)


@dataclass
class ExternalSet:
    dataset: str
    group: str
    frame: str  # 'row' | 'window'
    train: Segment
    tune: Segment
    eval: Segment
    days: dict[str, float | None]  # per segment; None = the data has no time (no grouped budget, no events)
    lookback: int
    events: dict[str, pd.DataFrame]
    identity: dict
    info: dict = field(default_factory=dict)
    train_all_keys: Segment | None = None  # window: every key's ready training ticks (trend_iforest_allkeys)
    train_scope: str = MAIN_SCOPE  # 'normal_only' | 'unlabeled_all'

    @property
    def has_time(self) -> bool:
        return self.days.get("tune") is not None


def train_inputs(xs: ExternalSet, adapter: models.ModelAdapter, seed: int) -> models.Inputs:
    """Training units, seeded sample when the model caps them — as `run_eval.train_inputs`. `normal_only`: the units
    labelled normal (not excluded); `unlabeled_all`: every unit (labels not read)."""
    segment = xs.train_all_keys if adapter.train_scope == "all_keys" and xs.train_all_keys is not None else xs.train
    X = segment.inputs[adapter.input]
    rows = np.arange(len(X))
    if xs.train_scope == "normal_only":
        table = segment.table
        rows = rows[(table["label"].to_numpy() == 0) & ~table["excluded"].to_numpy(dtype=bool)]
    elif xs.train_scope != "unlabeled_all":
        raise ValueError(f"unknown_train_scope:{xs.train_scope}")
    if adapter.train_cap and len(rows) > adapter.train_cap:
        # the draw gives positions in `rows`, not row numbers: map them back (unlabeled_all: rows = 0..n-1, unchanged)
        picked = np.sort(np.random.default_rng(seed).choice(len(rows), size=adapter.train_cap, replace=False))
        rows = rows[picked]
    return models.Inputs(X[rows], segment.meta.iloc[rows].reset_index(drop=True), segment.extra)


# ---------------------------------------------------------------- events

def minute_intervals(minutes: pd.DataFrame, gap_minutes: int) -> pd.DataFrame:
    """(adapter, process, bin) flagged minutes -> per key intervals [start_bin, end_bin]; a minute joins the previous
    interval when the gap (distance - 1) <= `gap_minutes` (server grouping rule)."""
    columns = ["adapter", "process", "start_bin", "end_bin", "minutes"]
    if not len(minutes):
        return pd.DataFrame(columns=columns)
    frame = minutes[["adapter", "process", "bin"]].drop_duplicates().sort_values(["adapter", "process", "bin"])
    records = []
    for (adapter, process), group in frame.groupby(["adapter", "process"], sort=True):
        bins = group["bin"].to_numpy(dtype=np.int64)
        breaks = np.flatnonzero(np.diff(bins) - 1 > gap_minutes) + 1
        for part in np.split(bins, breaks):
            records.append((adapter, process, int(part[0]), int(part[-1]), int(len(part))))
    return pd.DataFrame(records, columns=columns)


# ---------------------------------------------------------------- thresholds and scoring

def _budget_name(prefix: str, value: float) -> str:
    return f"{prefix}{int(value)}"


def fit_thresholds(tune: pd.DataFrame, days: float | None, xp: Mapping, train_scope: str = MAIN_SCOPE) -> dict:
    """Thresholds from the TUNING units (`tune` = table + score). Label-aware (`normal*`, main of `normal_only`): only
    units labelled normal; label-blind (main of `unlabeled_all`): every non-excluded unit counts as a possible alert.
    Both are reported; `main` marks the one of the training scope. Grouped budgets only with time."""
    rule = xp["thresholds"]
    rate, budget, gap = rule["alertRate"], rule["budgetPerDay"], rule["groupingGapMinutes"]
    excluded = tune["excluded"].to_numpy(dtype=bool)
    normal = tune["label"].to_numpy() == 0
    scores = tune["score"].to_numpy(dtype="float64")
    out = {"rate1pct": {"threshold": metrics.threshold_at_rate(scores[~excluded], rate), "labels": "blind"},
           "normalRate1pct": {"threshold": metrics.threshold_at_rate(scores[~excluded & normal], rate),
                              "labels": "used to pick normal units"}}
    if days is not None:
        columns = ["adapter", "process", "tick", "score", "excluded"]
        for name, injected, labels in ((_budget_name("budget", budget), np.zeros(len(tune), bool), "blind"),
                                       (_budget_name("normalBudget", budget), ~normal, "used to pick normal units")):
            units = tune[columns].assign(injected=injected)
            fitted = metrics.thresholds_for_budgets(units, [budget], days, max_alert_share=rate, gap_minutes=gap)[budget]
            fitted.update(run_eval.threshold_diagnosis(units, fitted))
            out[name] = {**fitted, "labels": labels}
    main = MAIN_THRESHOLD[train_scope]
    for name, entry in out.items():
        entry["main"] = name == main
    return out


def evaluate_segment(units: pd.DataFrame, thresholds: Mapping[str, Mapping], days: float | None, events: pd.DataFrame | None,
                     lookback: int) -> dict:
    """Scores of one segment (`units` = table + score) at fixed thresholds: PR-AUC, unit recall / precision / F1, alert
    share of normal units, grouped normal-unit alerts per day (time only), event recall / delay (events only), unit
    recall per in-scope label."""
    label = units["label"].to_numpy(dtype=int)
    excluded = units["excluded"].to_numpy(dtype=bool)
    scores = units["score"].to_numpy(dtype="float64")
    kept = ~excluded
    positives = kept & (label == 1)
    normal = kept & (label == 0)
    out = {"units": int(len(units)), "positiveUnits": int(positives.sum()), "normalUnits": int(normal.sum()),
           "excludedUnits": int(excluded.sum()), "prAuc": metrics.pr_auc(label, scores, exclude=excluded)}
    categories = units.loc[positives, "category"].astype("object") if "category" in units else pd.Series(dtype="object")
    for name, entry in thresholds.items():
        threshold = entry["threshold"]
        alerting = metrics.at_or_above(scores, threshold)
        f1 = metrics.f1_at_threshold(label, scores, threshold, exclude=excluded)
        item = {"threshold": threshold, "unitRecall": f1["recall"], "precision": f1["precision"], "f1": f1["f1"],
                "alertShareNormal": float(alerting[normal].mean()) if normal.any() else None,
                "unitRecallByLabel": {str(k): float(v) for k, v in
                                      pd.Series(alerting[positives], index=categories.index).groupby(categories).mean().items()}
                if positives.any() else {}}
        if days:
            table = units[["adapter", "process", "tick", "score", "excluded"]].assign(injected=label == 1)
            item["normalEpisodesPerDay"] = metrics.count_non_injected_episodes(table, threshold) / days
        if events is not None and len(events):
            ticks = run_eval.event_ticks(events, units[["adapter", "process", "tick", "score", "excluded"]], lookback)
            found = run_eval.detect(events, ticks, threshold)
            item.update({"events": int(len(found)), "eventRecall": float(found["detected"].mean()),
                         "medianDelay": float(found["delay_minutes"].median()) if found["detected"].any() else None,
                         "eventsTouchingExcluded": int(found["touching_excluded"].sum())})
        out[name] = item
    return out


@dataclass(frozen=True)
class ExternalConfig:
    dataset: str
    group: str
    frame: str
    model: str
    setting: str
    seed: int
    train_scope: str = MAIN_SCOPE

    @property
    def id(self) -> str:
        return f"{self.frame}__{EXTERNAL_INPUT}__{self.model}__{self.setting}__s{self.seed}"


def result_dir(root: Path, dataset: str, frame: str, group: str, train_scope: str = MAIN_SCOPE) -> Path:
    """One folder per (dataset, frame, training scope, group): parallel runs of different workflows / scopes never
    write the same file."""
    return Path(root) / dataset / frame / train_scope / group


def run_settings(xs: ExternalSet, xp_sha: str, protocol_sha: str) -> dict:
    """What an external result depends on besides model / setting / seed (resume refuses other settings)."""
    return {"externalSha256": xp_sha, "protocolSha256": protocol_sha, "dataset": xs.dataset, "group": xs.group,
            "frame": xs.frame, "trainScope": xs.train_scope, "identity": xs.identity, "split": xs.info.get("split")}


def run_config(xs: ExternalSet, adapter: models.ModelAdapter, setting: Mapping, seed: int, *, threads: int, xp: Mapping,
               out_dir: Path, settings: Mapping, prov: Mapping) -> dict:
    config = ExternalConfig(xs.dataset, xs.group, xs.frame, adapter.name, models.setting_id(setting), int(seed),
                            xs.train_scope)
    started = time.perf_counter()
    timing = {}
    with run_eval.PeakMemory() as memory:
        train = train_inputs(xs, adapter, seed)
        model = adapter.fit(train, setting, seed, threads)
        timing["fitSec"] = round(time.perf_counter() - started, 2)
        timing["trainUnits"] = int(len(train.X))
        point = time.perf_counter()
        scores = {name: run_eval.score_units(adapter, model, segment.units(adapter.input))
                  for name, segment in (("tune", xs.tune), ("eval", xs.eval))}
        timing["scoreSec"] = round(time.perf_counter() - point, 2)
        tables = {"tune": xs.tune.table.assign(score=scores["tune"]), "eval": xs.eval.table.assign(score=scores["eval"])}
        thresholds = fit_thresholds(tables["tune"], xs.days.get("tune"), xp, xs.train_scope)
        evaluated = {name: evaluate_segment(tables[name], thresholds, xs.days.get(name), xs.events.get(name), xs.lookback)
                     for name in ("tune", "eval")}
        timing["perBatch1000"] = run_eval.batch_speed(adapter, model, xs.eval.units(adapter.input), seed)
    timing["totalSec"] = round(time.perf_counter() - started, 2)
    result = {"config": {**config.__dict__, "trainScope": xs.train_scope, "id": config.id, "input": EXTERNAL_INPUT,
                         "settingValues": dict(setting),
                         "library": adapter.library, "baseline": adapter.baseline, "sensitivity": adapter.sensitivity,
                         "seeded": adapter.seeded, "trainCap": adapter.train_cap},
              "thresholds": {"segment": "tune", "main": MAIN_THRESHOLD[xs.train_scope], "values": thresholds},
              "tune": evaluated["tune"], "eval": evaluated["eval"], "days": xs.days, "timing": timing,
              "memory": memory.report(), "provenance": dict(prov), "threads": threads, "runSettings": dict(settings),
              "dataInfo": xs.info, "status": "ok"}
    out_dir.mkdir(parents=True, exist_ok=True)
    stem = out_dir / config.id
    np.savez(stem.with_suffix(".scores.npz"), tune=scores["tune"], eval=scores["eval"])
    stem.with_suffix(".json").write_text(json.dumps(result, ensure_ascii=False, indent=1, default=_json_default),
                                         encoding="utf-8")
    failed = out_dir / f"{config.id}.failed.json"
    if failed.exists():
        failed.unlink()
    return result


def _json_default(value):
    if isinstance(value, (np.integer,)):
        return int(value)
    if isinstance(value, (np.floating,)):
        return float(value)
    if isinstance(value, (np.bool_,)):
        return bool(value)
    if isinstance(value, np.ndarray):
        return value.tolist()
    return str(value)


def adapters_for(frame: str, names: Sequence[str] | None = None) -> list[models.ModelAdapter]:
    """Every candidate, baseline and sensitivity configuration of the frame (registry order)."""
    return [a for a in models.REGISTRY.values() if a.frame == frame and (not names or a.name in names)]


def run_set(xs: ExternalSet, adapters: Sequence[models.ModelAdapter], seeds: Sequence[int], *, threads: int, root: Path,
            xp: Mapping, xp_sha: str, protocol_sha: str, prov: Mapping, log=print) -> dict:
    """Every (model, setting, seed) of one external unit set; finished results are skipped (resume)."""
    out_dir = result_dir(root, xs.dataset, xs.frame, xs.group, xs.train_scope)
    settings = run_settings(xs, xp_sha, protocol_sha)
    counts = {"done": 0, "skipped": 0, "failed": 0}
    for adapter in adapters:
        for setting in adapter.settings:
            for seed in seeds:
                config = ExternalConfig(xs.dataset, xs.group, xs.frame, adapter.name, models.setting_id(setting), int(seed),
                                        xs.train_scope)
                if run_eval._done(out_dir / f"{config.id}.json", settings):  # raises SettingsMismatch on other settings
                    counts["skipped"] += 1
                    continue
                try:
                    result = run_config(xs, adapter, setting, int(seed), threads=threads, xp=xp, out_dir=out_dir,
                                        settings=settings, prov=prov)
                    counts["done"] += 1
                    log(json.dumps({"config": f"{xs.dataset}/{xs.train_scope}/{xs.group}/{config.id}", "prAuc": result["eval"]["prAuc"],
                                    "totalSec": result["timing"]["totalSec"]}))
                except Exception as error:  # recorded; the next configuration goes on (retried on the next run)
                    out_dir.mkdir(parents=True, exist_ok=True)
                    (out_dir / f"{config.id}.failed.json").write_text(
                        json.dumps({"config": config.id, "error": repr(error)[:2000]}), encoding="utf-8")
                    counts["failed"] += 1
                    log(json.dumps({"config": f"{xs.dataset}/{xs.train_scope}/{xs.group}/{config.id}", "error": repr(error)[:300]}))
    return counts


def load_results(root, dataset: str, frame: str, train_scope: str | None = None) -> pd.DataFrame:
    """One row per finished external configuration (all groups; one training scope or both): ids, `trainScope`,
    PR-AUC and the values at the scope's main threshold. `root` = one external result folder or several (saved results
    of earlier runs, e.g. FlowBench in one folder and RCAEval RE2 in another, read again without re-running)."""
    if isinstance(root, (list, tuple)):
        parts = [load_results(item, dataset, frame, train_scope) for item in root]
        parts = [part for part in parts if len(part)]
        return pd.concat(parts, ignore_index=True) if parts else pd.DataFrame()
    records = []
    for path in sorted(Path(root).glob(f"{dataset}/{frame}/{train_scope or '*'}/*/*.json")):
        if path.name.endswith(".failed.json"):
            continue
        result = json.loads(path.read_text(encoding="utf-8"))
        if result.get("status") != "ok":
            continue
        config = result["config"]
        main = result["eval"].get(result["thresholds"]["main"], {})
        records.append({"dataset": dataset, "frame": frame, "trainScope": config.get("trainScope", MAIN_SCOPE),
                        "group": config["group"], "model": config["model"],
                        "setting": config["setting"], "seed": config["seed"], "baseline": bool(config["baseline"]),
                        "sensitivity": bool(config.get("sensitivity", False)), "prAuc": result["eval"]["prAuc"],
                        "unitRecall": main.get("unitRecall"), "f1": main.get("f1"), "eventRecall": main.get("eventRecall"),
                        "alertShareNormal": main.get("alertShareNormal"),
                        "p95UsPerUnit": (result["timing"].get("perBatch1000") or {}).get("p95UsPerUnit")})
    return pd.DataFrame(records)
