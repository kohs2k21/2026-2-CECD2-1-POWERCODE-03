"""Rule-recommendation elapsed rule at stricter thresholds (analysis table next to the p95 rule; never a verdict).

The p95 rule (`fixed_rules.fit_p95`, protocol fixedRuleBaselines.p95Rule) alerts on about 5% of normal rows of each key,
far above the alert cap. This module fits the same per-key rule — same training split, scope, minimum-N / constant /
current-side checks, threshold text and server judgement (`detector.soft_rules.evaluate_soft_rule`) — with a stricter
number per key and reports, per variant, the evaluation-day non-injected alerts (rows and grouped episodes, inside and
outside real-failure windows, per scored day) and the per-cell event recall on the same injection cache as the model
runs (`run_eval --bundle rule-thresholds`, `runs/rule_thresholds/<plan>/summary.json`).

Variants (`VARIANTS`): pXX = the server quantile definition (linear (n-1)p, Decimal precision 50, as
`rule_v3_capture.p95`) at p = XX/100; max*k = the key's largest reference value times k. Only the number changes;
everything else is the p95 rule. The output holds counts and recalls only (no key names, no row values).
"""
from __future__ import annotations

import json
import time
from decimal import Decimal, localcontext
from typing import Callable, Iterable, Mapping, Sequence

import numpy as np
import pandas as pd

from . import fixed_rules, injection, windows

VARIANTS = ("p95", "p99", "p99.5", "p99.9", "max*1", "max*1.2", "max*1.5", "max*2", "max*3")


def quantile(values: Iterable[Decimal | None], p: Decimal | str | float) -> Decimal | None:
    """The server quantile (linear (n-1)p on the sorted values, Decimal precision 50) at any p in [0, 1];
    p = 0.95 gives `rule_v3_capture.p95`."""
    numbers = sorted(v for v in values if v is not None)
    if not numbers:
        return None
    with localcontext() as ctx:
        ctx.prec = 50
        position = Decimal(len(numbers) - 1) * Decimal(str(p))
        lower = int(position)
        upper = min(lower + 1, len(numbers) - 1)
        return numbers[lower] + (numbers[upper] - numbers[lower]) * (position - lower)


def statistic(name: str) -> Callable[[list], Decimal] | None:
    """Threshold number of a variant name: 'p95' -> None (the server p95 itself), 'pXX' -> quantile XX/100,
    'max*k' -> max x k."""
    if name == "p95":
        return None
    if name.startswith("p"):
        p = Decimal(name[1:]) / Decimal(100)
        if not Decimal(0) < p <= Decimal(1):
            raise ValueError(f"bad quantile variant {name!r}")
        return lambda values: quantile(values, p)
    if name.startswith("max*"):
        factor = Decimal(name[4:])
        if factor <= 0:
            raise ValueError(f"bad max variant {name!r}")

        def scaled(values):
            with localcontext() as ctx:
                ctx.prec = 50
                return max(v for v in values if v is not None) * factor
        return scaled
    raise ValueError(f"unknown variant {name!r}")


def fit_variants(train_rows: pd.DataFrame, keys, variants: Sequence[str] = VARIANTS, *,
                 source_tz: str | None = None) -> dict[str, fixed_rules.P95Rules]:
    return fixed_rules.fit_elapsed_rules(train_rows, keys, {name: statistic(name) for name in variants},
                                         source_tz=source_tz)


def threshold_ratios(rules: Mapping[str, fixed_rules.P95Rules], base: str = "p95") -> dict:
    """Per variant: distribution over keys of (variant threshold / p95 threshold) — how much stricter the number is."""
    out = {}
    reference = rules.get(base)
    if reference is None:
        return out
    for name, fitted in rules.items():
        ratios = [float(rule["threshold"]) / float(reference.rules[key]["threshold"])
                  for key, rule in fitted.rules.items()
                  if key in reference.rules and float(reference.rules[key]["threshold"]) > 0]
        if ratios:
            array = np.asarray(ratios)
            out[name] = {"keys": int(len(array)), "min": float(array.min()), "median": float(np.median(array)),
                         "max": float(array.max())}
    return out


def clean_alerts(base, segment: str, rows: pd.DataFrame, mask: np.ndarray) -> dict:
    """Non-injected alerts of one rule on the clean segment: alerting rows and grouped episodes (10-minute gap per key,
    as the models), all and outside real-failure windows (the models leave those units out of their alert count),
    per calendar day and per real scored day."""
    days, scored = base.days(segment), base.scored_days(segment)
    alerts = fixed_rules._alerts(rows, np.asarray(mask, dtype=bool))
    flagged = (windows.failure_window_flag(base.frame, alerts, base.lookback) if len(alerts)
               else np.zeros(0, dtype=bool))
    outside = alerts[~flagged]
    episodes = len(windows.group_alerts(alerts)) if len(alerts) else 0
    episodes_outside = len(windows.group_alerts(outside)) if len(outside) else 0

    def per(value, by):
        return value / by if by else None

    return {"rows": int(len(rows)), "days": days, "scoredDays": scored,
            "alertRows": int(len(alerts)), "alertRowsOutsideRealFailureWindows": int(len(outside)),
            "episodes": int(episodes), "episodesOutsideRealFailureWindows": int(episodes_outside),
            "alertRowsPerScoredDay": per(len(alerts), scored),
            "alertRowsOutsidePerScoredDay": per(len(outside), scored),
            "episodesPerScoredDay": per(episodes, scored),
            "episodesOutsidePerScoredDay": per(episodes_outside, scored),
            "episodesPerCalendarDay": per(episodes, days)}


def score_batches(batches: Sequence, rows: pd.DataFrame, hits: pd.DataFrame, rules: Mapping[str, fixed_rules.P95Rules],
                  lookback: int) -> tuple[pd.DataFrame, dict]:
    """Per event of every batch: detected by each variant on the rows after injection (clean rows of the event keys
    with the batch's removed / changed rows replaced; as `fixed_rules.score_batches`) and detected by an injected row
    of the event itself. Columns detected_<variant> / detectedByInjectedRow_<variant>. Returns (event table, info:
    batches scored and batches left out because they kept no row record, as `fixed_rules.score_batches`)."""
    names = list(rules)
    clean = pd.concat([rows[["uid", "adapter", "process", "start_bin", "end_bin"]].reset_index(drop=True),
                       hits[names].reset_index(drop=True)], axis=1)
    frames, info = [], {"batches": 0, "batchesWithoutRowRecord": 0}
    for batch in batches:
        if not len(batch.events):
            continue
        found = batch.changed_rows()
        if found is None:
            info["batchesWithoutRowRecord"] += 1
            continue
        info["batches"] += 1
        changed, removed = found
        keys = set(zip(batch.events["adapter"], batch.events["process"]))
        changed = changed[np.fromiter(((a, p) in keys for a, p in zip(changed["adapter"], changed["process"])), bool,
                                      len(changed))].reset_index(drop=True)
        mine = clean[np.fromiter(((a, p) in keys for a, p in zip(clean["adapter"], clean["process"])), bool, len(clean))]
        gone = set(np.asarray(removed, dtype=np.int64).tolist()) | set(
            pd.to_numeric(changed["uid"], errors="coerce").dropna().astype(np.int64).tolist())
        kept = mine[~mine["uid"].isin(gone).to_numpy()]
        table = batch.events[[c for c in fixed_rules.EVENT_COLUMNS if c in batch.events]].copy()
        if "cell" not in table:
            table["cell"] = batch.cell
        owners = changed["event_id"].astype("object").to_numpy() if "event_id" in changed else None
        for name in names:
            new_hits = fixed_rules.p95_hits(changed, rules[name]) if len(changed) else np.zeros(0, dtype=bool)
            alerts = pd.concat([fixed_rules._alerts(kept, kept[name].to_numpy()),
                                fixed_rules._alerts(changed, new_hits, owners)], ignore_index=True)
            result = fixed_rules.event_detection(batch.events, alerts, lookback)
            table[f"detected_{name}"] = result["detected"].to_numpy()
            table[f"detectedByInjectedRow_{name}"] = result["detectedByInjectedRow"].to_numpy()
        frames.append(table)
    return (pd.concat(frames, ignore_index=True) if frames else pd.DataFrame()), info


def cell_counts(events: pd.DataFrame, names: Sequence[str]) -> dict:
    """Per cell: events, claim events and, per variant, detected counts (claim events and all events; by an injected
    row of the event on claim events)."""
    out = {}
    if not len(events):
        return out
    claim = events["claim"].astype(bool) if "claim" in events else pd.Series(True, index=events.index)
    for cell, group in events.groupby("cell", sort=True):
        own_claim = claim.loc[group.index]
        entry = {"events": int(len(group)), "claimEvents": int(own_claim.sum())}
        for name in names:
            detected = group[f"detected_{name}"].astype(bool)
            by_row = group[f"detectedByInjectedRow_{name}"].astype(bool)
            entry[name] = {"detectedAll": int(detected.sum()), "detectedClaim": int(detected[own_claim].sum()),
                           "detectedByInjectedRowClaim": int(by_row[own_claim].sum())}
        out[cell] = entry
    return out


def run_rule_thresholds(args, protocol: Mapping, *, variants: Sequence[str] = VARIANTS, log=print) -> dict:
    """`run_eval --bundle rule-thresholds`: the variants on the evaluation segment and the evaluation batches of the
    same injection cache as the model runs (same run settings; built when absent). Writes
    `runs/rule_thresholds/<plan>/summary.json`."""
    from . import dataset, run_eval

    if args.process is None or args.splits is None:
        raise ValueError("rule-thresholds needs --process and --splits")
    if args.transactions is None and not args.allow_no_transactions:
        raise ValueError("rule-thresholds needs --transactions (or --allow-no-transactions for quick checks)")
    seeds = args.seeds or protocol["seeds"]
    split = json.loads(args.splits.read_text(encoding="utf-8"))["plans"][args.plan]
    cells = run_eval.filter_cells(injection.default_cells(protocol, inputs=args.inputs, include=args.generators),
                                  args.cells)
    settings = run_eval.run_settings(run_eval.provenance_sha(), args.plan, args.inputs, cells, args.generators,
                                     args.keys_limit, args.gen_python, split=split, process=args.process,
                                     transactions=args.transactions)
    keys = run_eval._busiest_keys(args.process, split, args.keys_limit) if args.keys_limit else None
    failed, tx_counts = run_eval.transaction_failures(args.transactions, split)
    base = dataset.load(args.process, split, args.plan, lookback=protocol["windowFrame"]["lookbackMinutes"],
                        inputs=args.inputs, keys=keys, tx_failed=failed)
    run_eval.check_transactions(base, tx_counts)
    started = time.perf_counter()
    targets = base.target_keys("tune") | base.target_keys("eval")
    rules = fit_variants(base.segment_rows("train"), targets, variants)
    segment = "eval"
    rows = base.segment_rows(segment)
    rows = rows[base.target_row_mask(segment, rows)]
    hits = pd.DataFrame({name: fixed_rules.p95_hits(rows, rules[name]) for name in variants})
    clean = {name: clean_alerts(base, segment, rows, hits[name].to_numpy()) for name in variants}
    log(json.dumps({"ruleThresholds": "clean scored", "seconds": round(time.perf_counter() - started, 1)}))
    by_seed = run_eval.ensure_injections(base, protocol, args.plan, sorted(set(seeds)), args.gen_python, cells,
                                         args.inputs, args.cache, settings=settings, log=log)
    result = {"plan": args.plan, "segment": segment, "variants": list(variants),
              "runSettings": json.loads(json.dumps(settings, default=injection._json_default)),
              "rules": {name: rules[name].info for name in variants}, "thresholdRatioToP95": threshold_ratios(rules),
              "clean": clean, "seeds": {},
              "note": "analysis next to the p95 rule (fixed rules alert as they are, outside the budget); never a "
                      "verdict. Counts only: no key names or row values"}
    for seed in sorted(set(seeds)):
        events, info = score_batches(by_seed[seed].get(segment, []), rows, hits, rules, base.lookback)
        result["seeds"][str(seed)] = cell_counts(events, list(variants))
        result.setdefault("batches", {})[str(seed)] = info
    result["provenance"] = run_eval.provenance()
    result["seconds"] = round(time.perf_counter() - started, 1)
    out = args.runs / "rule_thresholds" / args.plan
    out.mkdir(parents=True, exist_ok=True)
    (out / "summary.json").write_text(json.dumps(result, ensure_ascii=False, indent=1, default=injection._json_default),
                                      encoding="utf-8")
    return {"out": str(out / "summary.json"), "seconds": result["seconds"],
            "keysWithRule": {name: rules[name].info.get("keysWithRule") for name in variants}}
