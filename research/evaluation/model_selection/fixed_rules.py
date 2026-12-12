"""Fixed-rule baselines (shown next to the models, never candidates; protocol `fixedRuleBaselines`).

1. Hard rules as the server runs them: process status, negative duration, success with error, count conservation and
   transaction failed (enabled), unregistered interface off. Every decision is made by the server functions
   (`detector.hard_rules`, `detector.relation_graph.pick_transaction_row`); this module only builds their inputs.
   The transaction-failure rule reads the TRANSACTION response code (`data.read_transaction_rule_input`); only the
   rule's true / false result per transaction is kept — no response code value is stored, logged or returned.
2. The rule-recommendation p95 rule as the product computes its number without the LLM: training rows split 80/20 by
   source time (`rule_v3_capture.split_avoiding_held`), rows of the key's scope (`detector.soft_rules.in_scope`),
   p95 of the elapsed field (`rule_v3_capture.field_value` / `p95`), fewer than the product minimum or a constant
   reference or an empty current side -> no rule for the key (the product's `no_applicable`); the rule is
   "elapsed > p95" serialized with `threshold_values.fixed_threshold` and judged by `detector.soft_rules.evaluate_soft_rule`.
   `threshold_recommendation.recommend()` is not called (it calls the LLM).

Both are fixed rules: they alert as they are, outside the daily budget, so their recall and non-injected alert count
are reported apart ("outside the budget") and never rank against the models.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from types import SimpleNamespace
from typing import Any, Iterable, Mapping, Sequence

import numpy as np
import pandas as pd

from . import _paths

_paths.ensure()
from detector import hard_rules as hr  # noqa: E402
from detector.relation_graph import pick_transaction_row  # noqa: E402
from detector.soft_rules import SCOPE_COLUMNS, evaluate_soft_rule, in_scope, soft_rule_fields  # noqa: E402

HARD_RULE_IDS = (hr.PROCESS_STATUS, hr.NEGATIVE_DURATION, hr.SUCCESS_WITH_ERROR, hr.COUNT_CONSERVATION,
                 hr.TRANSACTION_FAILED)
ROW_RULE_IDS = HARD_RULE_IDS[:4]
SUCCESS_CODES_SOURCE = "detector.hard_rules.TRANSACTION_FAILED_SUCCESS_CODES (server default)"
P95_RULE_ID = "soft:elapsed-p95-0a0b0c0d"


def hard_rule_selection() -> hr.HardRuleSelection:
    """The five hard rules on, unregistered interface off, read through the server's snapshot reader (built-in
    severities; the transaction-failure severity is the server default shape)."""
    items = [{"id": rule_id, "enabled": True} for rule_id in ROW_RULE_IDS]
    items.append({"id": hr.TRANSACTION_FAILED, "enabled": True,
                  "severity": {"byCode": {}, "default": hr._rule(hr.TRANSACTION_FAILED)["severity"]["default"]}})
    items.append({"id": hr.UNREGISTERED_INTERFACE, "enabled": False,
                  "severity": hr._rule(hr.UNREGISTERED_INTERFACE)["severity"]})
    selection = hr.read_hard_rule_snapshot(items)
    if tuple(selection.enabled_ids) != HARD_RULE_IDS:
        raise RuntimeError("hard_rule_selection_unexpected")
    return selection


def _hit(result: Mapping[str, Any]) -> bool:
    return result.get("status") == "succeeded" and result.get("anomalous") is True


# ---------------------------------------------------------------- transaction failed

def _retry(value: Any) -> str | None:
    """The retry number as the server receives it (numeric column text); missing -> None."""
    if value is None or (isinstance(value, float) and not np.isfinite(value)):
        return None
    number = float(value)
    return str(int(number)) if number.is_integer() else repr(number)


def transaction_failures(transactions: pd.DataFrame, selection: hr.HardRuleSelection | None = None
                         ) -> tuple[set, dict]:
    """(transaction IDs the server rule marks failed, counts). `transactions`: transactionId, status, retryCount,
    RESPONSE_CODE (one row per execution). Per transaction ID the representative row is chosen by the server
    (`pick_transaction_row`: executions, no execution-id column in the file -> 0 missing, missing retry numbers, the
    top two by retry number with missing first); the server rule decides. Results are cached on the rule's inputs
    (status, code, ambiguous) — the code is held in memory only and never returned."""
    selection = selection or hard_rule_selection()
    counts = {"transactions": 0, "failed": 0, "ambiguous": 0, "notDecided": 0, "withoutId": 0}
    frame = transactions
    keyed = frame["transactionId"].notna().to_numpy()
    counts["withoutId"] = int((~keyed).sum())
    frame = frame[keyed]
    if not len(frame):
        return set(), counts
    retry = frame["retryCount"].astype("float64")
    order = pd.DataFrame({"tx": frame["transactionId"].astype(str).to_numpy(), "missing": retry.isna().to_numpy(),
                          "retry": retry.fillna(0).to_numpy(), "row": np.arange(len(frame))})
    order = order.sort_values(["tx", "missing", "retry"], ascending=[True, False, False], kind="stable")
    executions = order.groupby("tx", sort=False).size()
    missing = order.groupby("tx", sort=False)["missing"].sum()
    top = order.groupby("tx", sort=False).head(2)
    status = _text(frame["status"])  # text or None (a missing value is None, as the server receives NULL)
    code = _text(frame["RESPONSE_CODE"])
    retry_values = retry.to_numpy()
    tops: dict[str, list] = {}
    for tx, row in zip(top["tx"].to_numpy(), top["row"].to_numpy()):
        tops.setdefault(tx, []).append(row)
    cache: dict = {}
    failed = set()
    for tx, rows in tops.items():
        counts["transactions"] += 1
        top_rows = [{"retryCount": _retry(retry_values[r]), "status": status[r], "responseCode": code[r],
                     "observationId": int(r)} for r in rows]
        row, ambiguous = pick_transaction_row(int(executions[tx]), 0, int(missing[tx]), top_rows)
        if ambiguous:
            counts["ambiguous"] += 1
        key = (None, None, True) if ambiguous or row is None else (row["status"], row["responseCode"], False)
        if key not in cache:
            inputs = SimpleNamespace(transaction_keyed=True, transaction_executions=int(executions[tx]),
                                     transaction_ambiguous=bool(ambiguous),
                                     transaction=None if row is None else dict(row))
            result = hr.evaluate_transaction_failed(inputs, selection)
            cache[key] = ("decided" if result.get("status") == "succeeded" else "not_decided", _hit(result))
        state, hit = cache[key]
        counts["notDecided"] += int(state != "decided")
        if hit:
            failed.add(tx)
    counts["failed"] = len(failed)
    return failed, counts


ID_SAMPLE = 20_000  # transaction IDs kept (in memory only) to check that the file matches the PROCESS rows


def read_transaction_failures(path, days: Iterable[str] | None = None) -> tuple[set, dict, list]:
    """(failed transaction IDs, counts, a fixed-seed sample of the file's transaction IDs). The sample only checks the
    overlap with the PROCESS rows (`check_transactions`); it is never written."""
    from . import data

    frame = data.read_transaction_rule_input(path, days=days)
    try:
        failed, counts = transaction_failures(frame)
        ids = frame["transactionId"].dropna().astype(str).unique()
        if len(ids) > ID_SAMPLE:
            ids = ids[np.random.default_rng(0).choice(len(ids), ID_SAMPLE, replace=False)]
        return failed, counts, list(ids)
    finally:
        del frame


class TransactionInputError(ValueError):
    pass


def check_transactions(counts: Mapping, sample: Sequence[str], process_ids: Iterable) -> dict:
    """A TRANSACTION file was given: stop when it has no transaction of the run's days, or when none of its (sampled)
    transaction IDs is a PROCESS transaction ID (wrong file or wrong days). Returns the overlap counts."""
    if not counts.get("transactions"):
        raise TransactionInputError("transactions_empty: the TRANSACTION file has no transaction on the run's days")
    present = set(pd.Series(list(process_ids), dtype="object").dropna().astype(str))
    overlap = sum(1 for tx in sample if tx in present)
    if overlap == 0:
        raise TransactionInputError("transactions_do_not_match_process: no sampled TRANSACTION id is a PROCESS "
                                    "transaction id (wrong file or wrong days)")
    return {"sampledIds": len(sample), "sampledIdsInProcess": overlap}


def mark_transaction_failed(frame: pd.DataFrame, failed: set | None) -> pd.DataFrame:
    """Adds the `tx_failed` row column (the row's transaction is failed by the server rule); None = not given."""
    ids = frame["transactionId"].astype("object") if "transactionId" in frame else pd.Series(None, index=frame.index)
    frame["tx_failed"] = ids.isin(failed).to_numpy() if failed else np.zeros(len(frame), dtype=bool)
    return frame


# ---------------------------------------------------------------- row hard rules

def _text(values: pd.Series) -> np.ndarray:
    out = values.astype("object").to_numpy()
    return np.array([None if v is None or (isinstance(v, float) and np.isnan(v)) or v is pd.NA else str(v)
                     for v in out], dtype=object)


def _time_text(values: pd.Series) -> np.ndarray:
    times = pd.to_datetime(values)
    text = times.dt.strftime("%Y-%m-%dT%H:%M:%S.%f").astype("object")
    return np.where(times.isna().to_numpy(), None, text.to_numpy())


def _count_text(values: pd.Series) -> np.ndarray:
    numbers = pd.to_numeric(values, errors="coerce").to_numpy(dtype="float64")
    return np.array([None if not np.isfinite(v) else (str(int(v)) if float(v).is_integer() else repr(float(v)))
                     for v in numbers], dtype=object)


def raw_rows(rows: pd.DataFrame) -> dict[str, np.ndarray]:
    """Server raw values (text, like the collected source row) of prepared PROCESS rows, column-wise."""
    def col(name):
        return rows[name] if name in rows else pd.Series(None, index=rows.index, dtype="object")

    return {"status": _text(col("status")), "start_time_raw": _time_text(col("startTime")),
            "end_time_raw": _time_text(col("endTime")), "total_count": _count_text(col("totalCount")),
            "success_count": _count_text(col("successCount")), "error_count": _count_text(col("errorCount")),
            "process_id": _text(col("process") if "process" in rows else col("processId")),
            "adapter_type": _text(col("adapter") if "adapter" in rows else col("adapterType")),
            "process_hub_id": _text(col("processHubId"))}


def _raw_at(raw: Mapping[str, np.ndarray], index: int) -> dict:
    return {key: values[index] for key, values in raw.items()}


def _order_class(start: str | None, end: str | None) -> tuple:
    """What the negative-duration rule reads, reduced to the decision inputs: presence of both times and their order.
    Rows of one class get the same server decision (checked against per-row calls in the tests)."""
    if start is None or end is None:
        return (start is None, end is None, None)
    return (False, False, (start > end) - (start < end))


def row_rule_hits(rows: pd.DataFrame, selection: hr.HardRuleSelection | None = None, *, per_row: bool = False
                  ) -> pd.DataFrame:
    """Per row, the four row hard rules decided by the server functions (bool columns, index = rows.index). The
    server is called once per distinct rule input (status / counts / end presence; for negative duration the
    presence and order of the two times — the times are fixed-format text, so the text order is the time order);
    `per_row` calls it for every row (tests compare the two)."""
    selection = selection or hard_rule_selection()
    raw = raw_rows(rows)
    out = {rule_id: np.zeros(len(rows), dtype=bool) for rule_id in ROW_RULE_IDS}
    caches: dict[str, dict] = {rule_id: {} for rule_id in ROW_RULE_IDS}
    for index in range(len(rows)):
        status, start, end = raw["status"][index], raw["start_time_raw"][index], raw["end_time_raw"][index]
        counts = (raw["total_count"][index], raw["success_count"][index], raw["error_count"][index])
        keys = {hr.PROCESS_STATUS: (status, end is None), hr.NEGATIVE_DURATION: _order_class(start, end),
                hr.SUCCESS_WITH_ERROR: (status, counts[2]), hr.COUNT_CONSERVATION: (status, *counts)}
        row = None
        for rule_id in ROW_RULE_IDS:
            key = keys[rule_id]
            if per_row or key not in caches[rule_id]:
                row = row or _raw_at(raw, index)
                if rule_id == hr.PROCESS_STATUS:
                    result = hr.evaluate_process_status(row, selection)
                elif rule_id == hr.NEGATIVE_DURATION:
                    result = hr.evaluate_negative_duration(row)
                elif rule_id == hr.SUCCESS_WITH_ERROR:
                    result = hr.evaluate_success_with_error(row)
                else:
                    result = hr.evaluate_count_conservation(row)
                caches[rule_id][key] = _hit(result)
            out[rule_id][index] = caches[rule_id][key]
    return pd.DataFrame(out, index=rows.index)


def hard_rule_hits(rows: pd.DataFrame, failed: set | None, selection: hr.HardRuleSelection | None = None
                   ) -> pd.DataFrame:
    """The five hard rules per row: the four row rules plus transaction failed (the row's transaction ID is in
    `failed`; no transaction file -> False and the caller records it), and `any`."""
    out = row_rule_hits(rows, selection)
    ids = rows["transactionId"].astype("object") if "transactionId" in rows else pd.Series(None, index=rows.index)
    out[hr.TRANSACTION_FAILED] = ids.isin(failed).to_numpy() if failed else np.zeros(len(rows), dtype=bool)
    out["any"] = out[list(HARD_RULE_IDS)].any(axis=1)
    return out


# ---------------------------------------------------------------- rule-recommendation p95 rule

@dataclass
class P95Rules:
    """Per target key: the product rule (dict for `evaluate_soft_rule`) or the reason there is none."""
    rules: dict = field(default_factory=dict)
    reasons: dict = field(default_factory=dict)
    info: dict = field(default_factory=dict)

    def rule_for(self, adapter: str, process: str) -> Mapping | None:
        return self.rules.get((adapter, process))


def _scope(adapter: str, process: str) -> dict:
    return {"processId": str(process), "adapterType": str(adapter)}


def fit_p95(train_rows: pd.DataFrame, keys: Iterable[tuple[str, str]], *, source_tz: str | None = None) -> P95Rules:
    """The product's p95 number per key without the LLM. `train_rows`: prepared rows of the training segment (every
    status; the product's own filter keeps S rows). The split runs once on all training rows (as the product splits
    the snapshot once); each key's scope then filters the normalized rows."""
    return fit_elapsed_rules(train_rows, keys, {"p95": None}, source_tz=source_tz)["p95"]


def fit_elapsed_rules(train_rows: pd.DataFrame, keys: Iterable[tuple[str, str]],
                      statistics: Mapping[str, Any], *, source_tz: str | None = None) -> dict[str, P95Rules]:
    """`fit_p95` with other numbers on the same reference values: {name: statistic} where a statistic takes the key's
    valid reference values (Decimal) and returns the threshold number (None = the server p95,
    `rule_v3_capture.p95`). Same split, scope, minimum-N / constant / current-side checks and threshold text as the
    p95 rule; only the number changes. Returns {name: P95Rules} (every rule keeps the id P95_RULE_ID)."""
    import rule_v3_capture as capture
    import threshold_recommendation as recommendation
    from methods.registry import SOFT_RULE_FIELDS_BY_ID
    from threshold_values import fixed_threshold

    field_ = SOFT_RULE_FIELDS_BY_ID["elapsed_ms"]
    # memory: the server's own first step keeps S rows only (`rule_v3_capture.eligible`: status S, no anomaly label),
    # so only S rows and only the columns the split, the scope and the elapsed field read are handed over; after the
    # split each normalized row is reduced at once to (scope, elapsed value). Same result as all rows (tests).
    status = _text(train_rows["status"]) if "status" in train_rows else np.full(len(train_rows), None)
    keep = np.flatnonzero(status == "S")
    part = train_rows.iloc[keep]
    raw = raw_rows(part)
    tx = _text(part["transactionId"]) if "transactionId" in part else np.full(len(part), None)
    names = ("status", "start_time_raw", "end_time_raw", "process_id", "adapter_type", "process_hub_id")
    sample = [(i, {**{n: raw[n][i] for n in names}, "transaction_id": tx[i]}, "train", None) for i in range(len(part))]
    del raw
    split, exclusion = capture.split_avoiding_held(sample, source_tz)
    del sample
    scope_keys = tuple(column for _, column in SCOPE_COLUMNS)
    by_scope_values: dict[str, dict] = {"reference": {}, "current": {}}
    counts = {side: len(split[side]) for side in ("reference", "current")}
    for side in ("reference", "current"):
        rows_side = split[side]
        split[side] = None
        bucket = by_scope_values[side]
        for row in rows_side:
            bucket.setdefault(tuple(row.get(k) for k in scope_keys), []).append(capture.field_value("elapsed_ms", row))
        del rows_side
    info = {"referenceRows": counts["reference"], "currentRows": counts["current"],
            "rowsHandedOver": int(len(keep)), "rowsNotS": int(len(train_rows) - len(keep)),
            # the server's held-window rule: when the training days overlap its held window, one side of
            # it is kept and the rows on the other side are left out (shown, never silent)
            "heldWindowExcludedRows": (exclusion or {}).get("excludedRows", 0),
            "heldWindowExclusion": exclusion,
            "minimumN": recommendation.MINIMUM_N_V3, "quantile": "linear_(n-1)*p (server p95)"}
    outs = {name: P95Rules(info=dict(info)) for name in statistics}
    for adapter, process in sorted(set(keys)):
        rule = {"scope": _scope(adapter, process)}
        sides = {}
        for side in ("reference", "current"):
            values = []
            for scope_values, group in by_scope_values[side].items():
                if in_scope(rule, dict(zip(scope_keys, scope_values))):
                    values.extend(group)
            sides[side] = values
        valid = [v for v in sides["reference"] if v is not None]
        current_n = sum(v is not None for v in sides["current"])
        reason = ("too_few_values" if len(valid) < recommendation.MINIMUM_N_V3 else
                  "constant_reference" if len(set(valid)) == 1 else "no_current_values" if current_n == 0 else None)
        for name, statistic in statistics.items():
            out = outs[name]
            if reason is not None:
                out.reasons[(adapter, process)] = reason
                continue
            value = capture.p95(valid) if statistic is None else statistic(valid)
            out.rules[(adapter, process)] = {
                # one rule id for every number (the server accepts only its own id form; the id never changes a
                # decision)
                "id": P95_RULE_ID, "field": "elapsed_ms",
                "operator": "gt", "unit": field_.unit, "severity": "warning", "enabled": True, "scope": rule["scope"],
                # the recommendation's threshold text, stored in the rule set as a JSON number (as a user applying it
                # saves it)
                "threshold": json.loads(fixed_threshold(value, field_.value_type, field_.display_precision,
                                                        field_.display_precision_mode))}
    for name, out in outs.items():
        if statistics[name] is not None:
            out.info["quantile"] = f"{name} (rule_thresholds statistic; not the server p95)"
        out.info["keysWithRule"] = len(out.rules)
        out.info["keysWithoutRule"] = {reason: sum(1 for r in out.reasons.values() if r == reason)
                                       for reason in sorted(set(out.reasons.values()))}
    return outs


def p95_hits(rows: pd.DataFrame, rules: P95Rules) -> np.ndarray:
    """Per row: the key's p95 rule alerts (server `in_scope` + `evaluate_soft_rule`); keys without a rule never alert."""
    fields = soft_rule_fields()
    raw = raw_rows(rows)
    out = np.zeros(len(rows), dtype=bool)
    adapters = rows["adapter"].astype("object").to_numpy()
    processes = rows["process"].astype("object").to_numpy()
    for index in range(len(rows)):
        rule = rules.rule_for(adapters[index], processes[index])
        if rule is None:
            continue
        row = _raw_at(raw, index)
        if in_scope(rule, row):
            out[index] = _hit(evaluate_soft_rule(rule, fields, row))
    return out


# ---------------------------------------------------------------- scoring on clean data and injection batches

def alert_ticks(rows: pd.DataFrame) -> np.ndarray:
    """The tick a row-level rule decides at: the row's END minute + 1 (START minute + 1 when END is missing)."""
    missing = np.iinfo(np.int64).min
    end = rows["end_bin"].to_numpy(dtype=np.int64)
    start = rows["start_bin"].to_numpy(dtype=np.int64)
    return np.where(end != missing, end, start) + 1


def event_detection(events: pd.DataFrame, alerts: pd.DataFrame, lookback: int) -> pd.DataFrame:
    """Per event: detected (any alert tick of its key in [start + 1, end + W]) and detected by an injected row of the
    event itself alerting inside that same interval (`detectedByInjectedRow`). `alerts`: adapter, process, tick,
    event_id."""
    out = events[["event_id", "cell"]].copy() if "cell" in events else events[["event_id"]].copy()
    by_key = alerts.groupby(["adapter", "process"], sort=False).indices if len(alerts) else {}
    ticks = alerts["tick"].to_numpy(dtype=np.int64) if len(alerts) else np.zeros(0, np.int64)
    owner = alerts["event_id"].astype("object").to_numpy() if len(alerts) else np.zeros(0, object)
    detected, own = [], []
    for event in events.itertuples(index=False):
        rows = by_key.get((event.adapter, event.process))
        if rows is None:
            detected.append(False)
            own.append(False)
            continue
        inside = rows[(ticks[rows] >= int(event.start_bin) + 1) & (ticks[rows] <= int(event.end_bin) + lookback)]
        detected.append(bool(len(inside)))
        # an injected row of the event itself, alerting inside the event's label interval
        own.append(bool((owner[inside] == event.event_id).any()))
    out["detected"] = detected
    out["detectedByInjectedRow"] = own
    return out


BASELINES = ("hardRules", "p95Rule")
EVENT_COLUMNS = ("event_id", "cell", "generator", "type", "design_type", "level", "input", "variant", "claim",
                 "claim_reason", "adapter", "process", "start_bin", "end_bin")


def clean_hits(base, segment: str, failed: set | None, p95: P95Rules | None) -> tuple[pd.DataFrame, pd.DataFrame]:
    """(rows of the segment's target keys — every status, as the product sees them —, per-row hits: the five hard
    rules, `hardRules` = any of them, `p95Rule`), aligned by position."""
    rows = base.segment_rows(segment)
    rows = rows[base.target_row_mask(segment, rows)]
    hits = hard_rule_hits(rows, failed).rename(columns={"any": "hardRules"})
    hits["p95Rule"] = p95_hits(rows, p95) if p95 is not None else np.zeros(len(rows), dtype=bool)
    return rows, hits.reset_index(drop=True)


def _alerts(rows: pd.DataFrame, mask: np.ndarray, event_ids=None) -> pd.DataFrame:
    table = pd.DataFrame({"adapter": rows["adapter"].to_numpy(), "process": rows["process"].to_numpy(),
                          "tick": alert_ticks(rows),
                          "event_id": event_ids if event_ids is not None else np.full(len(rows), None, dtype=object)})
    return table[np.asarray(mask, dtype=bool)]


def clean_summary(base, segment: str, rows: pd.DataFrame, hits: pd.DataFrame) -> dict:
    """Non-injected alerts of each fixed rule on the clean segment (no injection): alerting rows, grouped episodes
    (10-minute gap, as the models), per calendar day and per real scored day, and how many episodes lie wholly
    inside real-failure windows (`excluded`: the hard rules alert on those rows themselves)."""
    from . import windows

    days, scored = base.days(segment), base.scored_days(segment)
    out = {"rows": int(len(rows)), "days": days, "scoredDays": scored,
           "byRule": {rule_id: int(hits[rule_id].sum()) for rule_id in HARD_RULE_IDS}}
    for name in BASELINES:
        alerts = _alerts(rows, hits[name].to_numpy())
        episodes = windows.group_alerts(alerts) if len(alerts) else pd.DataFrame()
        flagged = windows.failure_window_flag(base.frame, alerts, base.lookback) if len(alerts) else np.zeros(0, bool)
        outside = windows.group_alerts(alerts[~flagged]) if len(alerts) and (~flagged).any() else pd.DataFrame()
        out[name] = {"alertRows": int(len(alerts)), "episodes": int(len(episodes)),
                     "episodesPerDay": len(episodes) / days if days else None,
                     "episodesPerScoredDay": len(episodes) / scored if scored else None,
                     "alertRowsInRealFailureWindows": int(flagged.sum()),
                     "episodesOutsideRealFailureWindows": int(len(outside)),
                     "budget": "outside the budget (fixed rule as the product has it)"}
    return out


def score_batches(batches: Sequence, rows: pd.DataFrame, hits: pd.DataFrame, failed: set | None, p95: P95Rules | None,
                  lookback: int) -> tuple[pd.DataFrame, dict]:
    """Per event of every batch: detected by each fixed rule on the rows after injection (`batch_rows`: clean rows of
    the event keys with the batch's removed / changed rows replaced) and detected by an injected row of the event.
    Returns (event table, info)."""
    clean = rows[["uid", "adapter", "process", "start_bin", "end_bin"]].reset_index(drop=True)
    clean = pd.concat([clean, hits[list(BASELINES)]], axis=1)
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
        new_hits = hard_rule_hits(changed, failed).rename(columns={"any": "hardRules"}).reset_index(drop=True)
        new_hits["p95Rule"] = p95_hits(changed, p95) if p95 is not None else np.zeros(len(changed), dtype=bool)
        mine = clean[np.fromiter(((a, p) in keys for a, p in zip(clean["adapter"], clean["process"])), bool, len(clean))]
        gone = set(np.asarray(removed, dtype=np.int64).tolist()) | set(
            pd.to_numeric(changed["uid"], errors="coerce").dropna().astype(np.int64).tolist())
        kept = mine[~mine["uid"].isin(gone).to_numpy()]
        table = batch.events[[c for c in EVENT_COLUMNS if c in batch.events]].copy()
        if "cell" not in table:
            table["cell"] = batch.cell
        for name in BASELINES:
            alerts = pd.concat([_alerts(kept, kept[name].to_numpy()),
                                _alerts(changed, new_hits[name].to_numpy(), changed["event_id"].astype("object").to_numpy())],
                               ignore_index=True)
            found_events = event_detection(batch.events, alerts, lookback)
            table[f"detected_{name}"] = found_events["detected"].to_numpy()
            table[f"detectedByInjectedRow_{name}"] = found_events["detectedByInjectedRow"].to_numpy()
        frames.append(table)
    events = pd.concat(frames, ignore_index=True) if frames else pd.DataFrame()
    return events, info


def cell_summary(events: pd.DataFrame) -> dict:
    """Per cell: events, claim events and the share each fixed rule detected (all events and injected rows only)."""
    out = {}
    if not len(events):
        return out
    for cell, group in events.groupby("cell", sort=True):
        entry = {"events": int(len(group)),
                 "claimEvents": int(group["claim"].astype(bool).sum()) if "claim" in group else None}
        for name in BASELINES:
            detected = group[f"detected_{name}"].astype(bool)
            own = group[f"detectedByInjectedRow_{name}"].astype(bool)
            entry[name] = {"eventRecall": float(detected.mean()),
                           "eventRecallInjectedRowsOnly": float(own.mean()),
                           # of the caught events, the share an injected row of the event itself caught (p95Rule alerts
                           # on about 5% of normal rows by construction, so its eventRecall is inflated)
                           "shareOfCaughtByInjectedRow": float(own[detected].mean()) if detected.any() else None}
        out[cell] = entry
    return out
