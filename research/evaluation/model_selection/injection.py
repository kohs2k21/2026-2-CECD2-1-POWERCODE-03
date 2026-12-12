"""Injection batches: made once per (split plan, seed, segment) and read by every model, so all models see the same
injected data.

- A cell = (generator, type, level[, input, variant]). Cells are injected SEPARATELY (design 3.3): each batch holds
  events of one cell only, and one batch adds at most `ratioOfScorableKeyMinutes` (1%) of the segment's scorable
  (key, minute) units; a cell gets as many batches as it needs to reach `minEventsPerCell` (30) events
- A batch is an independent copy of the segment: realize the events on the rows of the event keys, then recompute
  only what can change — window ticks whose window touches a changed minute bin, and row inputs of changed rows and
  of rows whose predecessor changed. The batch stores these "patch" units; everything else is the clean segment
- Window labels: tick t is injected when its window [t-W, t) overlaps the event interval (protocol); a tick whose
  window changed but that is not labelled is `excluded` (touched). Row labels: rows the injection changed or cloned;
  rows changed only through their predecessor (input B) are `excluded` (indirect)
- Event positions are drawn from the segment's ready ticks before any model runs, never in the first
  `midnightGuardMinutes` after midnight
- The cells are the protocol catalog (`injection.cells`): generator, type, user type, role (main / aux / fallback /
  cross / reference), strength points, modification degree and cause card per cell
- A batch also keeps what the validity check reads: the changed rows (`changed_rows.parquet`, `removed_uids.npy`) and,
  for window cells, the realized vs target per-minute values of the event intervals (`event_bins.parquet`) and the
  minutes outside an interval where its changed rows land (`landing_bins.parquet`, validity GR)
"""
from __future__ import annotations

import hashlib
import json
import math
import subprocess
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence

import numpy as np
import pandas as pd

from . import _paths, dataset, difficulty, events, realize, windows
from .generators import adbench, deepalign, gutentag, local_benchmark, numalogic_gen, pygod_ctx

_paths.ensure()
import trend_aggregation as ta  # noqa: E402

LEVELS = ("hard", "medium", "easy")
WINDOW_TYPES = ("sudden_spike_count", "sudden_spike_count_elapsed", "zero_drop_global", "zero_drop", "gradual_drift")
DELAY_TYPES = frozenset({"sudden_spike_count_elapsed", "gradual_drift", "feature_mismatch_elapsed", "p02_delay",
                         "gradual_degradation", "drift_mean_creep", "feature_mismatch_window_elapsed",
                         "sudden_spike_count_elapsed_mean", "elapsed_spike_amplitude"})
STRUCTURAL_TYPES = frozenset({"zero_drop", "zero_drop_global", "sudden_spike_count", "input_stop", "time_burst",
                              "spike_amplitude", "zero_drop_platform", "sharp_drop_platform",
                              "throughput_decline_creep", "throughput_decline_amplitude"})  # row frame sees nothing
LOCAL_SCENARIOS = {"time_burst": "sudden_spike_count", "input_stop": "zero_drop", "gradual_degradation": "gradual_drift"}
# generator-specific type -> the design type it stands for (cross-generator comparisons, RQ tables)
DESIGN_TYPES = {**LOCAL_SCENARIOS, "feature_mismatch_elapsed": "feature_mismatch", "p02_delay": "feature_mismatch",
                "adbench_dependency": "feature_mismatch", "adbench_local": "feature_mismatch",
                "adbench_global_elapsed": "sudden_spike_count_elapsed",
                "adbench_local_elapsed": "sudden_spike_count_elapsed", "adbench_cluster_elapsed": "gradual_drift",
                "zero_drop_global": "zero_drop",
                # GutenTAG candidates (type-generator mapping) and the FM window candidate
                "spike_amplitude": "sudden_spike_count", "zero_drop_platform": "zero_drop",
                "sharp_drop_platform": "zero_drop", "drift_mean_creep": "gradual_drift",
                "throughput_decline_creep": "gradual_drift", "throughput_decline_amplitude": "gradual_drift",
                "completion_shortfall_platform": "feature_mismatch_window",
                "feature_mismatch_window_elapsed": "feature_mismatch_window",
                "sudden_spike_count_elapsed_mean": "sudden_spike_count_elapsed",
                "elapsed_spike_amplitude": "sudden_spike_count_elapsed",
                "feature_mismatch_variance": "feature_mismatch", "feature_mismatch_variance_frontier": "feature_mismatch",
                "feature_mismatch_contextual": "feature_mismatch", pygod_ctx.RESULT_TYPE: "feature_mismatch",
                "feature_mismatch_platform_low": "feature_mismatch",
                # 4-c path mismatch (DeepAlign case anomalies, judged by the server relation rules)
                **{kind: "path_mismatch" for kind in deepalign.KINDS}}
ROLES = ("main", "aux", "fallback", "cross", "reference", "candidate")  # protocol injection.roles
CONCLUSION_ROLES = frozenset({"main", "aux"})
# roles whose validity status is decided by the blocking checks (a candidate: checked like a main cell, never a
# conclusion cell until a person promotes it — protocol injection.roles.candidate)
STATUS_ROLES = CONCLUSION_ROLES | {"candidate"}
MODIFICATIONS = ("original", "parameters_only", "structure_change", "custom")  # protocol injection.modificationLevels
FEATURE_MISMATCH_LENGTH = 10
DELAY_MIN_MULTIPLE_FOR_CLAIMS = 2.0  # protocol injection.delayMinMultipleForClaims (D11; a test checks they agree)
MAX_BATCH_ATTEMPTS = 3  # protocol injection.maxBatchAttempts: a batch failing this many runs makes its cell a final gap
P02_SEVERITY = {"hard": 1, "medium": 2, "easy": 3}  # server profile delay multipliers 1.5 / 2 / 3


@dataclass(frozen=True)
class Cell:
    generator: str  # numalogic | local_benchmark | custom | adbench | server_p02 | row_effect
    type: str
    level: str
    input: str | None = None  # adbench only: the row input the anomaly vectors live in
    variant: str = "original"

    @property
    def id(self) -> str:
        parts = [self.generator, self.type, self.level]
        if self.input:
            parts += [self.input, self.variant]
        elif self.variant == "native":
            parts.append("native")
        return "/".join(parts)

    @property
    def length(self) -> int:
        if self.generator in ("custom", "adbench", "server_p02", "row_effect", "deepalign", "pygod"):
            return FEATURE_MISMATCH_LENGTH
        if self.generator == "gutentag":
            return gutentag.event_length(self.type, self.level)
        return events.event_length(self.type, self.level)


_PROTOCOL: dict = {}


def _default_protocol() -> Mapping:
    if "protocol" not in _PROTOCOL:
        _PROTOCOL["protocol"] = _paths.load_protocol()
    return _PROTOCOL["protocol"]


def catalog(protocol: Mapping | None = None) -> list[dict]:
    """The cell catalog (protocol injection.cells)."""
    return list((protocol or _default_protocol())["injection"]["cells"])


def cell_entry(cell: Cell, protocol: Mapping | None = None) -> dict | None:
    """Catalog entry of a cell: same generator, type and input, the cell's variant first; a cell built with another
    variant label matches the type's only non-native entry. None = not in the catalog."""
    entries = [e for e in catalog(protocol) if e["generator"] == cell.generator and e["type"] == cell.type
               and (e.get("input") or None) == (cell.input or None)]
    exact = [e for e in entries if e["variant"] == cell.variant]
    if exact:
        return exact[0]
    if cell.variant == "native":
        return None
    rest = [e for e in entries if e["variant"] != "native"]
    return rest[0] if len(rest) == 1 else None


def server_rule_entry(entry: Mapping | None) -> bool:
    """A catalog cell judged by the server relation rules (protocol cell judgedBy 'serverRules', sub-type 4-c): kept
    apart from the value cells — built only by the validity bundle, never scored by the value models, never claimed."""
    return bool(entry) and entry.get("judgedBy") == "serverRules"


def default_cells(protocol: Mapping, *, inputs: Sequence[str] = ("A", "B", "Bx"), include: Sequence[str] | None = None,
                  roles: Sequence[str] | None = None, server_rule_cells: bool = False) -> list[Cell]:
    """Every catalog cell x strength point. `inputs`: row inputs built in the run (an ADBench cell needs its own);
    `include`: generator names to keep; `roles`: roles to keep (None = all); `server_rule_cells`: also the cells judged
    by the server relation rules (`server_rule_entry`; only the validity bundle asks for them)."""
    cells = []
    for entry in catalog(protocol):
        if roles is not None and entry["role"] not in set(roles):
            continue
        if server_rule_entry(entry) and not server_rule_cells:
            continue
        if entry.get("input") and entry["input"] not in set(inputs):
            continue
        cells += [Cell(entry["generator"], entry["type"], level, entry.get("input"), entry["variant"])
                  for level in entry["points"]]
    if include is not None:
        cells = [c for c in cells if c.generator in set(include)]
    return cells


CELL_ONLY_INPUTS = frozenset({"Bx"})  # row inputs used only by the cells that live in them (protocol rowInputs)


def skipped_cells(inputs: Sequence[str] = ("A", "B", "Bx"), protocol: Mapping | None = None) -> dict[str, str]:
    """Design cells that are not built, with the reason (protocol injection.adbench.skippedCells; none in v9)."""
    return dict((protocol or _default_protocol())["injection"]["adbench"].get("skippedCells", {}))


def claim_flags(cell: Cell, x_median: float | None, entry: Mapping | None = None) -> tuple[bool, str]:
    """(may enter conclusions, reason) from the cell's catalog role and strength point. Conclusions use only the claimed
    cells whose validity status passed (validity.py). Structural cells stay claimable here — RQ1/RQ2 drop them in
    `aggregate` (they are still valid inside one frame)."""
    entry = entry if entry is not None else cell_entry(cell)
    if entry is None:
        return False, "not_in_catalog"
    if server_rule_entry(entry):
        return False, "server_rule_cell"
    role = entry["role"]
    if role == "reference":
        return False, "public_generator_native" if cell.variant == "native" else "fixed_value_or_reference"
    if role == "cross":
        return False, "cross_check_custom"
    if role == "fallback":
        return False, "fallback_custom_pending"
    if role == "candidate":
        return False, "candidate_not_promoted"
    if difficulty.is_reference_point(cell.level, cell.type):
        return False, "strength_reference_point"
    if cell.type in DELAY_TYPES and (x_median is None or not math.isfinite(x_median)
                                     or x_median < DELAY_MIN_MULTIPLE_FOR_CLAIMS):
        return False, "d11_below_2x"
    return True, ""


def recipe_overrides(protocol: Mapping) -> dict:
    """{type: recipe override} of the Numalogic catalog cells that carry a `recipe` (protocol injection.cells[].recipe)."""
    return {e["type"]: dict(e["recipe"]) for e in catalog(protocol) if e["generator"] == "numalogic" and e.get("recipe")}


def size_reference(protocol: Mapping) -> str:
    """Segment the size of an event is computed against (protocol difficulty.sizeReference.mode)."""
    return protocol.get("difficulty", {}).get("sizeReference", {}).get("mode", "placing_segment")


def size_scales(base: dataset.Base, segment: str, protocol: Mapping) -> tuple[dict, dict]:
    """(scales the size uses, scales it is also recorded against) for row elapsed."""
    if size_reference(protocol) == "training":
        return base.elapsed_scales, base.segment_scales(segment)
    return base.segment_scales(segment), base.elapsed_scales


def placeable_ticks(base: dataset.Base, segment: str) -> pd.DataFrame:
    """Ticks events can be placed on: the segment's evaluable ticks (`Base.evaluable_ticks`, the same rule as the clean
    window units)."""
    return base.evaluable_ticks(segment)


def elapsed_mode(protocol: Mapping) -> str:
    """Elapsed difficulty mode of the run (protocol `difficulty.elapsedDifficulty.mode`; the user picks it)."""
    return protocol.get("difficulty", {}).get("elapsedDifficulty", {}).get("mode", "sigma")


def _seed(*parts: Any) -> int:
    return int.from_bytes(hashlib.sha256("|".join(map(str, parts)).encode()).digest()[:4], "big")


def plan_batches(ready: pd.DataFrame, cell: Cell, *, seed: int, ratio: float, per_cell: int, guard: int,
                 midnight_guard: int = 0) -> list[pd.DataFrame]:
    """Event plans of one cell: per batch at most ratio x scorable units / event length events, enough batches for
    `per_cell` events in total (spread evenly over the batches)."""
    cap = batch_cap(ready, cell, ratio)
    count = max(1, math.ceil(per_cell / cap))
    each = math.ceil(per_cell / count)
    return [plan_one(ready, cell, seed=seed, batch=batch, count=each, cap=cap, guard=guard, midnight_guard=midnight_guard)
            for batch in range(count)]


def batch_cap(ready: pd.DataFrame, cell: Cell, ratio: float) -> int:
    scorable = int(ready["not_ready"].isna().sum())
    return max(1, int(round(ratio * scorable / cell.length)))


def plan_one(ready: pd.DataFrame, cell: Cell, *, seed: int, batch: int, count: int, cap: int, guard: int,
             midnight_guard: int = 0) -> pd.DataFrame:
    plan = events.plan_events(ready, [(cell.type, cell.level)], ratio=0.0, seed=_seed(seed, cell.id, batch), guard=guard,
                              min_per_cell=min(count, cap), midnight_guard=midnight_guard,
                              lengths={(cell.type, cell.level): cell.length})
    plan["event_id"] = [f"{e}-{_seed(cell.id, batch) % 10_000:04d}" for e in plan["event_id"]]
    plan["magnitude"] = "native" if cell.variant == "native" else "rescaled"
    plan.attrs.update(batch=batch, cap=cap, requested=min(count, cap))
    return plan


# ---------------------------------------------------------------- realization per generator

_KEY_INDEX: dict[int, tuple[pd.DataFrame, dict]] = {}
_UID_INDEX: dict[int, tuple[pd.DataFrame, pd.Index, pd.Series]] = {}


def _key_rows(rows: pd.DataFrame, keys: Iterable[tuple[str, str]]) -> pd.DataFrame:
    """Rows of the given (adapter, process) keys, in their original order. The per-key row index of a frame is built
    once and reused (the segment frames are shared by every batch)."""
    entry = _KEY_INDEX.get(id(rows))
    if entry is None or entry[0] is not rows:
        if len(_KEY_INDEX) >= 8:
            _KEY_INDEX.clear()
        entry = (rows, rows.groupby(["adapter", "process"], sort=False).indices)
        _KEY_INDEX[id(rows)] = entry
    parts = [entry[1][k] for k in set(keys) if k in entry[1]]
    return rows.iloc[np.sort(np.concatenate(parts))] if parts else rows.iloc[0:0]


@dataclass
class Realization:
    events: pd.DataFrame  # one row per kept event with cell metadata
    rows: pd.DataFrame  # realized rows of the event keys (prepared format)
    removed: pd.DataFrame
    overrides: dict[str, pd.DataFrame] = field(default_factory=dict)  # input -> uid-indexed feature values (adbench)
    log: dict = field(default_factory=dict)
    bins: pd.DataFrame | None = None  # window cells: realized vs target per minute of each event interval
    # window cells: per event, the minutes OUTSIDE its interval where its changed rows end (delayed completions land
    # at end_bin + 1), with the key's realized values there (`landing_bins`; validity GR)
    landing: pd.DataFrame | None = None


def _changed(entry: Mapping) -> bool:
    return any(entry.get(k, 0) for k in ("cloned", "removed", "elapsedScaled", "completionsDelayed", "failuresSet"))


PARTNER = "partner"  # `origin` of a row cloned or removed only because its transaction was (transaction unit)
PATH_ORIGIN = "path"  # `origin` of a row a 4-c path anomaly added to a transaction (rework copy, inserted step)
PATH_CHANGED = "path_changed"  # `origin` of an existing row a 4-c path anomaly changed (channel, step chain)


def transaction_unit_types(protocol: Mapping | None) -> frozenset:
    """Cell types whose clones / removals are made per transaction (protocol injection.transactionUnit: `types` of the
    window generators in `generators`; an older protocol names one `generator`)."""
    rule = ((protocol or {}).get("injection") or {}).get("transactionUnit") or {}
    generators = set(rule.get("generators") or [rule.get("generator", "numalogic")])
    return frozenset(rule.get("types", ())) if generators & {"numalogic", "gutentag"} else frozenset()


def _uid_positions(rows: pd.DataFrame) -> tuple[pd.Index, pd.Series]:
    """(uid index, transaction IDs as objects) of a segment frame, built once (the frame is shared by every batch)."""
    entry = _UID_INDEX.get(id(rows))
    if entry is None or entry[0] is not rows:
        if len(_UID_INDEX) >= 8:
            _UID_INDEX.clear()
        entry = (rows, pd.Index(rows["uid"].to_numpy(dtype=np.int64)), rows["transactionId"].astype("object"))
        _UID_INDEX[id(rows)] = entry
    return entry[1], entry[2]


def spread_to_transactions(rows: pd.DataFrame, done: realize.Realized, event_table: pd.DataFrame,
                           lookback: int = 0) -> dict:
    """Transaction unit (protocol injection.transactionUnit): every other row of the transaction of a cloned or removed
    row is cloned or removed with it, so a clone is a whole copy of its source transaction and a stop leaves no step
    without its predecessor. `rows`: the segment's rows (clean); `done`: `realize.realize` on the event keys (changed in
    place). A partner clone copies the clean row, moves START and END by its event clone's START move (gaps between
    the steps and DEPEND_PROCESS_ID kept), takes the clone's `clone:` transaction ID and `clone_of` = its source uid; a
    partner removal drops the clean row (and its realized version when it is a row of an event key). Partner rows carry
    the event's `event_id` and `origin` = 'partner': they are not labelled injected (the event, its G7 and its interval
    stay on the event key), the frames exclude what they change (touched, not labelled). Returns counts for the log;
    A row of the clone's own (adapter, process) key in the source transaction (a retry, a second call) is never cloned,
    whatever its status: the event key gets the generator's clones only. Removals take the whole transaction.
    `partnerRowsInEventInterval` = partner rows that land on an event key of the batch inside that event's labelled
    ticks [start_bin + 1, end_bin + lookback] (their START or END minute + 1 there)."""
    info = {"partnerClones": 0, "partnerRemoved": 0, "partnerKeys": 0, "partnerRowsInEventInterval": 0,
            "eventsWithPartnerRows": 0}
    if "transactionId" not in rows or not len(rows):
        return info
    frame, removed = done.rows, done.removed
    positions, tx_all = _uid_positions(rows)
    clone = frame["origin"].eq("clone").to_numpy() if "origin" in frame else np.zeros(len(frame), bool)
    clones = frame[clone]
    parts, gone_parts = [], []
    if len(clones):
        found = positions.get_indexer(clones["clone_of"].astype("int64").to_numpy())
        source_tx = tx_all.to_numpy()[np.where(found >= 0, found, 0)]
        source_tx = np.where(found >= 0, source_tx, None)
        shift = (done.clone_shift if done.clone_shift is not None else pd.Series(dtype="timedelta64[ns]"))
        pairs = pd.DataFrame({"source_tx": source_tx, "source_uid": clones["clone_of"].astype("int64").to_numpy(),
                              "clone_tx": clones["transactionId"].astype("object").to_numpy(),
                              "clone_event": clones["event_id"].to_numpy(),
                              "clone_adapter": clones["adapter"].astype("object").to_numpy(),
                              "clone_process": clones["process"].astype("object").to_numpy(),
                              "shift": shift.reindex(clones["uid"].to_numpy(dtype=np.int64)).to_numpy()})
        pairs = pairs[pd.notna(pairs["source_tx"]).to_numpy() & pd.notna(pairs["shift"]).to_numpy()]
        if len(pairs):
            members = rows[tx_all.isin(set(pairs["source_tx"])).to_numpy()]
            joined = pairs.merge(members.assign(source_tx=members["transactionId"].astype("object").to_numpy()),
                                 on="source_tx")
            other_key = ((joined["adapter"].astype("object").to_numpy() != joined["clone_adapter"].to_numpy())
                         | (joined["process"].astype("object").to_numpy() != joined["clone_process"].to_numpy()))
            joined = joined[other_key]  # never the event key itself (the source row included)
            if len(joined):
                new = joined[list(rows.columns)].copy()
                shift_values = pd.to_timedelta(joined["shift"].to_numpy())
                new["startTime"] = new["startTime"] + shift_values
                new["endTime"] = new["endTime"] + shift_values
                new["start_bin"] = windows.epoch_minutes(new["startTime"])
                new["end_bin"] = windows.epoch_minutes(new["endTime"])
                new["clone_of"] = pd.array(joined["uid"].to_numpy(dtype=np.int64), dtype="Int64")
                new["transactionId"] = joined["clone_tx"].to_numpy()
                new["event_id"] = joined["clone_event"].to_numpy()
                new["origin"], new["changed"], new["injected"] = PARTNER, "cloned", False
                low = min(int(frame["uid"].min()) if len(frame) else 0, 0)
                new["uid"] = np.arange(low - 1, low - 1 - len(new), -1, dtype=np.int64)
                parts.append(new)
    if len(removed) and "transactionId" in removed:
        by_tx = removed[removed["transactionId"].notna().to_numpy()].drop_duplicates("transactionId")
        if len(by_tx):
            owner = dict(zip(by_tx["transactionId"].astype("object"), by_tx["event_id"]))
            already = set(removed["uid"].to_numpy(dtype=np.int64).tolist())
            members = rows[tx_all.isin(set(owner)).to_numpy()]
            members = members[~members["uid"].isin(already).to_numpy()]
            if len(members):
                gone = members.copy()
                gone["event_id"] = gone["transactionId"].astype("object").map(owner).to_numpy()
                gone["origin"] = PARTNER
                gone_parts.append(gone)
    if not parts and not gone_parts:
        return info
    if gone_parts:
        gone = pd.concat(gone_parts)
        frame = frame[~frame["uid"].isin(gone["uid"]).to_numpy()]
        removed = pd.concat([removed, gone[[c for c in gone.columns if c in removed.columns or not len(removed)]]])
        info["partnerRemoved"] = int(len(gone))
    if parts:
        new = pd.concat(parts, ignore_index=True)
        first_free = int(frame.index.max()) + 1 if len(frame) else 0
        new.index = range(first_free, first_free + len(new))
        frame = pd.concat([frame, new[[c for c in frame.columns if c in new.columns]]])
        info["partnerClones"] = int(len(new))
    partner_rows = pd.concat([*parts, *gone_parts], ignore_index=True)
    info["partnerKeys"] = int(partner_rows[["adapter", "process"]].drop_duplicates().shape[0])
    inside = np.zeros(len(partner_rows), dtype=bool)
    hit_events = set()
    for event in event_table.itertuples(index=False):
        on_key = ((partner_rows["adapter"] == event.adapter) & (partner_rows["process"] == event.process)).to_numpy()
        hit = np.zeros(len(partner_rows), dtype=bool)
        for column in ("start_bin", "end_bin"):  # a row counts in the tick after its minute (labelled range)
            tick = partner_rows[column].to_numpy(dtype=np.int64) + 1
            hit |= on_key & (tick >= int(event.start_bin) + 1) & (tick <= int(event.end_bin) + int(lookback))
        inside |= hit
        if hit.any():
            hit_events.add(event.event_id)
    info["partnerRowsInEventInterval"] = int(inside.sum())
    info["eventsWithPartnerRows"] = int(partner_rows["event_id"].nunique())
    info["eventsHitByPartnerRows"] = len(hit_events)
    done.rows = frame.reset_index(drop=True)
    done.removed = removed
    return info


def realize_window_targets(rows: pd.DataFrame, event_table: pd.DataFrame, targets: pd.DataFrame, seed: int,
                           *, transaction_unit: bool = False, lookback: int = 0) -> Realization:
    subset = _key_rows(rows, zip(event_table["adapter"], event_table["process"]))
    done = realize.realize(subset, event_table, targets, seed=seed)
    unit_info = spread_to_transactions(rows, done, event_table, lookback) if transaction_unit else None
    changed = {e["event_id"] for e in done.log if _changed(e)}
    gap = realize.realized_gap(done.rows, event_table, targets) if len(event_table) else pd.DataFrame()
    log = {"realize": done.log, "unrealizedEvents": sorted(set(event_table["event_id"]) - changed),
           "gap": gap.to_dict("records") if len(gap) else []}
    if unit_info is not None:
        log["transactionUnit"] = unit_info
    kept = event_table[event_table["event_id"].isin(changed)].reset_index(drop=True)
    if "fail_rate" in targets and targets["fail_rate"].notna().any() and len(kept):
        # fail-rate events: failed rows made (carried rounding) next to the expected count (realize note 4)
        by_event = {e["event_id"]: e for e in done.log}
        kept = kept.assign(failures_set=[int(by_event[e]["failuresSet"]) for e in kept["event_id"]],
                           failures_expected=[float(by_event[e]["failuresExpected"]) for e in kept["event_id"]])
    return Realization(kept, done.rows, done.removed, log=log, bins=event_bins(done.rows, kept, targets, clean=subset),
                       landing=landing_bins(done.rows, kept, clean=subset))


EVENT_BIN_CHANNELS = ("arrivals", "completions", "fail_rate", "elapsed_p95")


def event_bins(frame: pd.DataFrame, event_table: pd.DataFrame, targets: pd.DataFrame,
               clean: pd.DataFrame | None = None) -> pd.DataFrame:
    """Per event and minute of its interval [start_bin, end_bin]: realized values (server aggregation of the realized
    rows of the key; a minute without rows has 0 counts), the generator's target (`target_<channel>`, NaN = channel
    not targeted) and `arrivals_before` (the same minute before the injection, from `clean`; NaN without it)."""
    columns = ["event_id", "bin", *EVENT_BIN_CHANNELS, *(f"target_{c}" for c in EVENT_BIN_CHANNELS), "arrivals_before"]
    if not len(event_table) or not len(frame):
        return pd.DataFrame(columns=columns)
    keys = set(zip(event_table["adapter"], event_table["process"]))
    subset = frame[np.fromiter(((a, p) in keys for a, p in zip(frame["adapter"], frame["process"])), bool, len(frame))]
    source = subset if "adapterType" in subset else _as_source(subset)
    table = windows.bin_table(windows.aggregate_fast(source)).set_index(["adapter", "process", "bin"])
    before = None
    if clean is not None and len(clean):
        part = clean[np.fromiter(((a, p) in keys for a, p in zip(clean["adapter"], clean["process"])), bool, len(clean))]
        part = part if "adapterType" in part else _as_source(part)
        before = windows.bin_table(windows.aggregate_fast(part)).set_index(["adapter", "process", "bin"])["arrivals"] \
            if len(part) else None
    planned = targets.set_index(["event_id", "bin"]) if len(targets) else None
    parts = []
    for event in event_table.itertuples(index=False):
        minutes = np.arange(int(event.start_bin), int(event.end_bin) + 1, dtype=np.int64)
        index = pd.MultiIndex.from_arrays([[event.adapter] * len(minutes), [event.process] * len(minutes), minutes])
        got = table.reindex(index)
        part = pd.DataFrame({"event_id": event.event_id, "bin": minutes})
        for channel in EVENT_BIN_CHANNELS:
            values = got[channel].to_numpy(dtype="float64")
            part[channel] = np.nan_to_num(values, nan=0.0) if channel in ("arrivals", "completions") else values
            wanted = np.full(len(minutes), np.nan)
            if planned is not None and channel in planned:
                want_index = pd.MultiIndex.from_arrays([[event.event_id] * len(minutes), minutes])
                wanted = planned[channel].reindex(want_index).to_numpy(dtype="float64")
            part[f"target_{channel}"] = wanted
        part["arrivals_before"] = (np.nan_to_num(before.reindex(index).to_numpy(dtype="float64"), nan=0.0)
                                   if before is not None else np.nan)
        parts.append(part)
    return pd.concat(parts, ignore_index=True)[columns]


LANDING_COLUMNS = ["event_id", "bin", "kind", *EVENT_BIN_CHANNELS, "rows_landed", "arrivals_before", "completions_before",
                   "elapsed_p95_before"]
LANDING_END, LANDING_START = "end_landing", "start_moved"


def landing_bins(frame: pd.DataFrame, event_table: pd.DataFrame, clean: pd.DataFrame | None = None) -> pd.DataFrame:
    """Per event, minutes OUTSIDE its interval [start_bin, end_bin] touched by rows the event changed:
    - kind `end_landing`: where changed rows now END (realize note 3: a delayed completion lands at end_bin + 1; any
      other minute a changed row of the event ends in is taken too), with end_bin + 1 always among them once a row
      landed outside. validity GR judges completions and elapsed p95 here (apart from the interval values)
    - kind `start_moved`: where rows whose START was moved earlier (elapsed stretched past its END minute, `changed`
      holds startTime) now START before the interval: their arrivals change there. Recorded only (never judged)
    Values: the key's realized channels there (server aggregation of the realized rows, as `event_bins`),
    `rows_landed` (changed rows of the event ending / starting in the minute) and the same minute's arrivals /
    completions / elapsed p95 before the injection (from `clean`). An event with nothing outside has no row here."""
    if not len(event_table) or not len(frame) or "event_id" not in frame:
        return pd.DataFrame(columns=LANDING_COLUMNS)
    changed = frame[frame["event_id"].notna()]
    nat = np.iinfo(np.int64).min
    wanted = []
    for event in event_table.itertuples(index=False):
        mine = changed[(changed["event_id"] == event.event_id).to_numpy()]
        ends = np.asarray(windows.epoch_minutes(mine["endTime"]) if len(mine) else np.zeros(0, np.int64), dtype=np.int64)
        ends = ends[ends != nat]  # NaT end: no minute
        outside = ends[(ends < int(event.start_bin)) | (ends > int(event.end_bin))]
        if len(outside):
            minutes, counts = np.unique(np.append(outside, int(event.end_bin) + 1), return_counts=True)
            counts = counts - (minutes == int(event.end_bin) + 1)  # the appended end_bin + 1 is not a landed row
            wanted += [(event.event_id, event.adapter, event.process, int(m), int(c), LANDING_END)
                       for m, c in zip(minutes, counts)]
        moved = mine[mine["changed"].astype(str).str.contains("startTime")] if "changed" in mine else mine.iloc[0:0]
        starts = np.asarray(windows.epoch_minutes(moved["startTime"]) if len(moved) else np.zeros(0, np.int64),
                            dtype=np.int64)
        starts = starts[(starts != nat) & (starts < int(event.start_bin))]
        if len(starts):
            minutes, counts = np.unique(starts, return_counts=True)
            wanted += [(event.event_id, event.adapter, event.process, int(m), int(c), LANDING_START)
                       for m, c in zip(minutes, counts)]
    if not wanted:
        return pd.DataFrame(columns=LANDING_COLUMNS)
    keys = {(w[1], w[2]) for w in wanted}

    def table_of(rows):
        part = rows[np.fromiter(((a, p) in keys for a, p in zip(rows["adapter"], rows["process"])), bool, len(rows))]
        part = part if "adapterType" in part else _as_source(part)
        return windows.bin_table(windows.aggregate_fast(part)).set_index(["adapter", "process", "bin"]) if len(part) \
            else None
    after = table_of(frame)
    before = table_of(clean) if clean is not None and len(clean) else None
    index = pd.MultiIndex.from_tuples([(w[1], w[2], w[3]) for w in wanted])
    out = pd.DataFrame({"event_id": [w[0] for w in wanted], "bin": [w[3] for w in wanted], "kind": [w[5] for w in wanted],
                        "rows_landed": [w[4] for w in wanted]})
    for channel in EVENT_BIN_CHANNELS:
        values = after[channel].reindex(index).to_numpy(dtype="float64") if after is not None else np.full(len(out), np.nan)
        out[channel] = np.nan_to_num(values, nan=0.0) if channel in ("arrivals", "completions") else values
    for channel in ("arrivals", "completions", "elapsed_p95"):
        values = (before[channel].reindex(index).to_numpy(dtype="float64") if before is not None
                  else np.full(len(out), np.nan))
        out[f"{channel}_before"] = np.nan_to_num(values, nan=0.0) if channel != "elapsed_p95" else values
    return out[LANDING_COLUMNS]


def realize_feature_mismatch(rows: pd.DataFrame, plan: pd.DataFrame, scales: Mapping, level: str,
                             elapsed_mode: str = "sigma", record_scales: Mapping | None = None) -> Realization:
    records = []
    for item in plan.itertuples(index=False):
        scale = dataset.scale_for(scales, item.adapter, item.process)
        if scale is None:
            continue
        steps = difficulty.elapsed_steps(scale, level, elapsed_mode)
        if not math.isfinite(steps):
            continue
        other = dataset.scale_for(record_scales, item.adapter, item.process) if record_scales else None
        median = float(np.expm1(other.center)) if other is not None else 0.0
        records.append({"event_id": item.event_id, "adapter": item.adapter, "process": item.process,
                        "start_bin": int(item.start_bin), "end_bin": int(item.start_bin) + FEATURE_MISMATCH_LENGTH - 1,
                        "log_shift": steps * scale.sigma, "x_median": difficulty.multiple_of_median(scale, steps),
                        "x_median_train": float(np.expm1(scale.center + steps * scale.sigma) / median) if median > 0 else np.nan,
                        "scale_basis": scale.basis, "target_sigma": steps,
                        "strength_rule": difficulty.strength_rule(level, "elapsed", elapsed_mode)})
    table = pd.DataFrame(records)
    if not len(table):
        return Realization(table, rows.iloc[0:0], rows.iloc[0:0])
    subset = _key_rows(rows, zip(table["adapter"], table["process"]))
    changed, log = realize.shift_elapsed(subset, table)
    kept = {entry["event_id"] for entry in log if entry["elapsedShifted"]}
    return Realization(table[table["event_id"].isin(kept)].reset_index(drop=True), changed, rows.iloc[0:0],
                       log={"shift": log})


def realize_row_effect(rows: pd.DataFrame, plan: pd.DataFrame, loss: float) -> Realization:
    table = plan.assign(end_bin=plan["start_bin"] + FEATURE_MISMATCH_LENGTH - 1, kind="count_loss", value=loss,
                        max_rows=10 ** 9)
    subset = _key_rows(rows, zip(table["adapter"], table["process"]))
    subset = subset[subset["status"] == "S"]
    changed = realize.apply_row_effects(subset, table, seed=0)
    kept = set(changed.loc[changed["injected"], "event_id"])
    return Realization(table[table["event_id"].isin(kept)].reset_index(drop=True), changed, rows.iloc[0:0])


def realize_p02(rows: pd.DataFrame, plan: pd.DataFrame, fit: Mapping, level: str, seed: int) -> Realization:
    from trainer import synthetic_profiles as profiles

    profile = profiles.PROFILES["esb-process-research-v1"]
    subset = _key_rows(rows, zip(plan["adapter"], plan["process"]))
    frame = subset.copy()
    records, summary = [], []
    for item in plan.itertuples(index=False):
        end = int(item.start_bin) + FEATURE_MISMATCH_LENGTH - 1
        inside = frame[(frame["adapter"] == item.adapter) & (frame["process"] == item.process)
                       & (frame["start_bin"] >= item.start_bin) & (frame["start_bin"] <= end) & frame["event_id"].isna()]
        out = local_benchmark._relaxed_delay(inside, fit, profile, severity=P02_SEVERITY[level], seed=seed,
                                             target_rows=len(inside))
        if len(out["changes"]):
            frame = local_benchmark.apply_server_changes(frame, out["changes"], item.event_id)
            multiplier = out["summary"]["delayMultiplier"]
            records.append({"event_id": item.event_id, "adapter": item.adapter, "process": item.process,
                            "start_bin": int(item.start_bin), "end_bin": end, "x_median": float(multiplier),
                            "delay_multiplier": float(multiplier)})
        summary.append(out["summary"])
    frame["injected"] = frame["event_id"].notna()
    return Realization(pd.DataFrame(records), frame, rows.iloc[0:0], log={"p02": summary})


ADBENCH_MAX_ROWS_PER_EVENT = 20
ADBENCH_VECTOR_MARGIN = 3  # vectors drawn per needed row: vectors that cannot be a real row are discarded (counted)
ADBENCH_RETRY_FACTORS = (8, 20, 50)  # larger draws when more were discarded (up to 50 vectors per row, then the batch fails)
TIME_COLUMNS = ("elapsed_ms", "elapsed_key_centered", "predecessor_gap_ms", "no_predecessor",
                "tx_start_offset_ms", "pred_elapsed_ratio")
# protocol injection.adbench.spaces: the columns ADBench fits and draws, each turned back into row times
ADBENCH_SPACES = {"log_elapsed": ("log_elapsed",), "elapsed_ratio": ("elapsed_ratio",),
                  "log_elapsed_gap": ("log_elapsed", "gap"), "log_elapsed_offset": ("log_elapsed", "tx_offset")}
MIN_ELAPSED_MS = 1  # protocol injection.zeroElapsedRows: no 0 ms row is ever built
DISCARD_REASONS = ("elapsed_not_finite", "elapsed_below_1ms", "gap_outside_range")
# spaces whose rows must be a later row of a transaction of >= 2 rows (the offset is 0 by definition for the first row):
# the fit rows, the key reference and the injected rows are all that row set
OFFSET_SPACES = frozenset({"log_elapsed_offset"})
FM_SPACE = "log_elapsed_offset"  # the Feature Mismatch main cell (adbench_dependency, input Bx)
# space columns that are fitted and drawn but never written back to the row (the row keeps its own value): the offset
# of the Feature Mismatch main cell — only the elapsed of the Dependency vector is placed, START stays (decided rule)
KEPT_COLUMNS = frozenset({"tx_offset"})


class NotEnoughVectors(ValueError):
    """Every vector of a draw was used before each row found a possible one; carries the draw's counts."""

    def __init__(self, counts: Mapping, consumed: int):
        super().__init__("not_enough_anomalies")
        self.counts, self.consumed = dict(counts), int(consumed)


class BatchFailed(RuntimeError):
    """A batch that could not be built; `log` keeps what it consumed (ADBench discards count toward G2)."""

    def __init__(self, message: str, log: Mapping):
        super().__init__(message)
        self.log = dict(log)


def offset_eligible(rows: pd.DataFrame, times: pd.DataFrame) -> np.ndarray:
    """Rows of a transaction of >= 2 rows that are not its earliest row (offset > 0): the rows the Feature Mismatch
    main cell (offset space) injects into. `times` = `Base.time_values` aligned with `rows`."""
    part = times.loc[rows.index]
    return ((part["tx_rows"].fillna(1).to_numpy() >= 2)
            & (part["tx_offset"].fillna(0).to_numpy(dtype="float64") > 0))


def space_reference(base: dataset.Base, segment: str, space: str | None) -> dict:
    """Key reference of a space: offset spaces use only their own row set (`offset_eligible`), others every S row."""
    return base.row_reference(segment, offset_rows=space in OFFSET_SPACES)


def _row_references(rows: pd.DataFrame, reference: Mapping) -> pd.DataFrame:
    """Per row: key (else adapter) reference values of `dataset.row_reference` (NaN when neither exists)."""
    keys = list(zip(rows["adapter"], rows["process"]))
    lookup = {key: dataset.reference_for(reference, *key) for key in set(keys)}
    fields = ("logMedian", "median", "offsetMedian")
    values = {f: [(lookup[k] or {}).get(f, np.nan) for k in keys] for f in fields}
    return pd.DataFrame(values, index=rows.index, dtype="float64")


def space_values(rows: pd.DataFrame, times: pd.DataFrame, reference: Mapping, space: str) -> pd.DataFrame:
    """Space columns of `rows` (index = rows index; NaN where a column is undefined for the row):
    log_elapsed = ln(max(elapsed, 1 ms)) - key log median; elapsed_ratio = elapsed / key median; gap = predecessor gap
    (rows with a predecessor); tx_offset = transaction-start offset - key median offset (transactions of >= 2 rows)."""
    if space not in ADBENCH_SPACES:
        raise ValueError(f"unknown_adbench_space:{space}")
    refs = _row_references(rows, reference)
    elapsed = rows["elapsed_ms"].astype("float64")
    out = pd.DataFrame(index=rows.index)
    for column in ADBENCH_SPACES[space]:
        if column == "log_elapsed":
            out[column] = np.log(np.maximum(elapsed, 1.0)) - refs["logMedian"]
        elif column == "elapsed_ratio":
            out[column] = elapsed / refs["median"].where(refs["median"] > 0)
        elif column == "gap":
            out[column] = times["gap"].where(times["found"].astype(bool))
        elif column == "tx_offset":
            out[column] = times["tx_offset"].where(times["tx_rows"] >= 2) - refs["offsetMedian"]
    return out


def adbench_space(base: dataset.Base, segment: str, space: str) -> pd.DataFrame:
    """Fit matrix of a space: S rows of the segment's target keys before injection, every column defined (uid index).
    The normal the anomalies are drawn from is the normal of the segment they are placed in (protocol
    injection.adbench.fitRowsFrom). Offset spaces fit only later rows of transactions of >= 2 rows, against the
    key reference of that same row set (`space_reference`)."""
    key = ("adbenchSpace", segment, space)
    if key not in base._cache:
        rows = base.segment_rows(segment)
        targets = base.target_keys(segment)
        keep = (rows["status"] == "S").to_numpy() & np.fromiter(
            ((a, p) in targets for a, p in zip(rows["adapter"], rows["process"])), bool, len(rows))
        if space in OFFSET_SPACES:
            keep &= offset_eligible(rows, base.time_values(segment))
        values = space_values(rows[keep], base.time_values(segment)[keep], space_reference(base, segment, space), space)
        values.index = rows.loc[keep, "uid"].to_numpy(dtype=np.int64)
        base._cache[key] = values.replace([np.inf, -np.inf], np.nan).dropna()
    return base._cache[key]


def adbench_rows(rows: pd.DataFrame, plan: pd.DataFrame, matrix: pd.DataFrame,
                 max_rows: int = ADBENCH_MAX_ROWS_PER_EVENT, *, times: pd.DataFrame | None = None,
                 space: str | None = None) -> list[tuple[str, np.ndarray]]:
    """Rows of each ADBench interval event (key, [start, start + 10)): scored S rows of the key that START in the
    interval and have a feature vector, at most `max_rows` of them (seeded by the event id; a busy key has thousands of
    rows in 10 minutes and the copula sampler slows down with the count). Returns [(event_id, uids)]; the number of
    rows in the interval before the cap is in `adbench_rows.last_counts` (event_id -> count). Offset spaces
    (`OFFSET_SPACES`, needs `times`) keep only later rows of transactions of >= 2 rows (`offset_eligible`)."""
    out, counts = [], {}
    subset = _key_rows(rows, zip(plan["adapter"], plan["process"]))
    subset = subset[(subset["status"] == "S").to_numpy() & subset["uid"].isin(matrix.index).to_numpy()]
    if space in OFFSET_SPACES:
        if times is None:
            raise ValueError("offset_space_needs_times")
        subset = subset[offset_eligible(subset, times)]
    for item in plan.itertuples(index=False):
        end = int(item.start_bin) + FEATURE_MISMATCH_LENGTH - 1
        mask = ((subset["adapter"] == item.adapter) & (subset["process"] == item.process)
                & (subset["start_bin"] >= item.start_bin) & (subset["start_bin"] <= end))
        uids = subset.loc[mask.to_numpy(), "uid"].to_numpy(dtype=np.int64)
        counts[item.event_id] = int(len(uids))
        if len(uids) > max_rows:
            uids = np.sort(np.random.default_rng(_seed(item.event_id)).choice(uids, size=max_rows, replace=False))
        out.append((item.event_id, uids))
    adbench_rows.last_counts = counts
    return out


def place_adbench(rows: pd.DataFrame, plan: pd.DataFrame, matrix: pd.DataFrame, anomalies: np.ndarray, space: str,
                  reference: Mapping, times: pd.DataFrame) -> Realization:
    """ADBench vectors as an interval event (same key, 10 minutes): each scored S row of the interval takes one vector
    of the space (`ADBENCH_SPACES`) turned back into row times; the row inputs are then recomputed from the rows (the
    same path as every other injection), so both frames see the same, possible row.

    - log_elapsed / elapsed_ratio: elapsed = exp(v + key log median) / v x key median; END = START + elapsed
    - gap (a row with a predecessor): START = predecessor END + v (END keeps the elapsed); a row without one keeps its
      START (counted `gapIgnoredNoPredecessor`)
    - tx_offset (`KEPT_COLUMNS`): fitted and drawn with the elapsed, never written back — the row (a later row of a
      transaction of >= 2 rows, `offset_eligible`) keeps its START and so its offset; only END = START + elapsed moves.
      Drawing one of the two columns independently of the row's own other value gives the same joint law as drawing
      both columns apart, and the predecessor gap stays as it was
    - a changed END moves the predecessor gap of the FOLLOWING row of the same process chain; that row is not checked or
      constrained here (as for every elapsed cell): the row inputs are recomputed and a row whose values changed only
      through its predecessor is excluded from the labels (input B)
    - possible row (protocol injection.adbench.possibleRow): elapsed >= 1 ms after rounding, predecessor gap inside the
      key's observed range when the gap drives START. Otherwise the vector is discarded (counted
      by reason) and the next one is used; `anomalies` must hold enough vectors (else ValueError not_enough_anomalies)
    `matrix`: the cell input's clean row units (which rows are scored); `reference` / `times`: `Base.row_reference` /
    `Base.time_values` of the placing segment before injection."""
    columns = ADBENCH_SPACES[space]
    position = {name: i for i, name in enumerate(columns)}
    per_event = adbench_rows(rows, plan, matrix, times=times, space=space)
    in_interval = dict(adbench_rows.last_counts)
    dropped = {}
    subset = _key_rows(rows, zip(plan["adapter"], plan["process"])).copy()
    by_uid = pd.Series(subset.index, index=subset["uid"].to_numpy())
    time_by_uid = times.loc[subset.index].set_axis(subset["uid"].to_numpy(), axis=0)
    records, cursor = [], 0
    counts = {"vectorsDiscarded": 0, **{reason: 0 for reason in DISCARD_REASONS}, "gapIgnoredNoPredecessor": 0,
              "rowsRetimed": 0, "rowsStartMoved": 0}
    for (event_id, uids), item in zip(per_event, plan.itertuples(index=False)):
        if not len(uids):
            dropped[event_id] = "no_row_in_interval"
            continue
        ref = dataset.reference_for(reference, item.adapter, item.process)
        if ref is None:
            dropped[event_id] = "no_key_reference"
            continue
        placed, moved = [], []
        for uid in uids:
            index = by_uid[uid]
            start = subset.at[index, "startTime"]
            info = time_by_uid.loc[uid]
            has_predecessor = bool(info["found"])
            while True:
                if cursor >= len(anomalies):
                    raise NotEnoughVectors(counts, cursor)
                vector = anomalies[cursor]
                cursor += 1
                elapsed = float(subset.at[index, "elapsed_ms"])
                if "log_elapsed" in position:
                    elapsed = float(np.exp(float(vector[position["log_elapsed"]]) + ref["logMedian"]))
                elif "elapsed_ratio" in position:
                    elapsed = float(vector[position["elapsed_ratio"]]) * ref["median"]
                reason = None
                if not np.isfinite(elapsed):
                    reason = "elapsed_not_finite"
                elif round(elapsed) < MIN_ELAPSED_MS:
                    reason = "elapsed_below_1ms"
                new_start = start
                if reason is None and "gap" in position:
                    if has_predecessor:
                        gap = float(vector[position["gap"]])
                        low, high = ref["gapRange"] or (np.nan, np.nan)
                        if not (np.isfinite(gap) and low <= gap <= high):
                            reason = "gap_outside_range"
                        else:
                            new_start = start + pd.to_timedelta(round(gap - float(info["gap"])), unit="ms")
                    else:
                        counts["gapIgnoredNoPredecessor"] += 1
                if reason is not None:
                    counts["vectorsDiscarded"] += 1
                    counts[reason] += 1
                    continue
                break
            subset.at[index, "startTime"] = new_start
            subset.at[index, "endTime"] = new_start + pd.to_timedelta(round(elapsed), unit="ms")
            counts["rowsRetimed"] += 1
            if new_start != start:
                moved.append(index)
                counts["rowsStartMoved"] += 1
            placed.append(index)
        if not placed:
            continue
        index = np.asarray(placed)
        realize._refresh_bins(subset, index)
        realize._mark(subset, index, event_id, "endTime")
        if moved:
            realize._mark(subset, np.asarray(moved), event_id, "startTime")
        records.append({"event_id": event_id, "adapter": item.adapter, "process": item.process,
                        "start_bin": int(item.start_bin), "end_bin": int(item.start_bin) + FEATURE_MISMATCH_LENGTH - 1,
                        "rows": int(len(placed)), "rows_in_interval": in_interval.get(event_id, int(len(uids))),
                        "rows_capped": in_interval.get(event_id, 0) > ADBENCH_MAX_ROWS_PER_EVENT,
                        "max_rows_per_event": ADBENCH_MAX_ROWS_PER_EVENT, "space": space,
                        "reference_basis": ref["basis"]})
    subset["injected"] = subset["event_id"].notna()
    table = pd.DataFrame(records)
    used = cursor
    return Realization(table, subset, rows.iloc[0:0], overrides={},
                       log={"rowsPlaced": int(counts["rowsRetimed"]), "vectorsUsed": used, **counts,
                            "discardShare": counts["vectorsDiscarded"] / used if used else 0.0,
                            "space": space, "spaceColumns": list(columns), "droppedEvents": dropped,
                            "columnsKept": [c for c in columns if c in KEPT_COLUMNS],
                            "recomputedFromRows": [c for c in TIME_COLUMNS if c in matrix.columns]})


# ---------------------------------------------------------------- patch units

@dataclass
class Patch:
    window: pd.DataFrame  # ticks recomputed for the batch: not_ready, values, z, injected, excluded
    sequences: np.ndarray  # (len(window ready), W, 4)
    window_removed: pd.DataFrame  # (adapter, process, tick) clean units this batch replaces or removes
    rows: dict[str, pd.DataFrame]  # input -> uid-indexed features + meta (injected, excluded)
    rows_removed: dict[str, np.ndarray]  # input -> clean uids this batch replaces or removes
    info: dict = field(default_factory=dict)


def _label_ticks(table: pd.DataFrame, event_table: pd.DataFrame, lookback: int) -> np.ndarray:
    injected = np.zeros(len(table), dtype=bool)
    if not len(table) or not len(event_table):
        return injected
    by_key = table.groupby(["adapter", "process"]).indices
    ticks = table["tick"].to_numpy(dtype=np.int64)
    for event in event_table.itertuples(index=False):
        rows = by_key.get((event.adapter, event.process))
        if rows is None:
            continue
        inside = (ticks[rows] > int(event.start_bin)) & (ticks[rows] - lookback <= int(event.end_bin))
        injected[rows[inside]] = True
    return injected


def window_patch(base: dataset.Base, segment: str, realized: Realization) -> tuple[pd.DataFrame, np.ndarray, pd.DataFrame]:
    lookback = base.lookback
    keys = set(zip(realized.events["adapter"], realized.events["process"])) if len(realized.events) else set()
    if keys:  # transaction unit: keys of partner rows too (their ticks are recomputed; changed ones are excluded)
        for part in (realized.rows, realized.removed):
            if len(part) and "origin" in part:
                partner = part[(part["origin"] == PARTNER).to_numpy()]
                keys |= set(zip(partner["adapter"], partner["process"]))
    if not keys:
        empty = pd.DataFrame(columns=["adapter", "process", "tick"])
        return empty, np.zeros((0, lookback, 4), np.float32), empty
    frame = _key_rows(base.frame, keys)
    # minutes any changed row touches, before or after the change (clones and removed rows included); every bin of
    # [low - W - 1, high + W + 1] is complete when all rows starting or ending there are kept, which covers each window
    # of the ticks the change can reach
    changed = realized.rows[realized.rows["event_id"].notna()]
    originals = frame[frame["uid"].isin(changed["uid"]).to_numpy()]
    spans = [part[column].to_numpy(dtype=np.int64) for part in (changed, originals, realized.removed)
             if len(part) for column in ("start_bin", "end_bin")]
    # event intervals too: their labelled ticks are patch units (below), so their windows must be complete
    spans += [np.arange(int(a), int(b) + 1, dtype=np.int64)
              for a, b in zip(realized.events["start_bin"], realized.events["end_bin"])]
    values = np.concatenate(spans) if spans else np.zeros(0, np.int64)
    values = values[values != np.iinfo(np.int64).min]
    if not len(values):
        empty = pd.DataFrame(columns=["adapter", "process", "tick"])
        return empty, np.zeros((0, lookback, 4), np.float32), empty
    # touched minutes grouped into separate stretches (a tuning segment can span weeks between its days)
    values = np.unique(values)
    breaks = np.flatnonzero(np.diff(values) > 2 * lookback + 2)
    stretches = [(int(a) - lookback - 1, int(b) + lookback + 1)
                 for a, b in zip(np.r_[values[0], values[breaks + 1]], np.r_[values[breaks], values[-1]])]
    lows = np.array([a for a, _ in stretches], dtype=np.int64)
    highs = np.array([b for _, b in stretches], dtype=np.int64)

    def inside(column):
        position = np.searchsorted(lows, column, side="right") - 1
        clipped = np.clip(position, 0, len(lows) - 1)
        return (position >= 0) & (column <= highs[clipped])

    def near(table):
        return table[inside(table["start_bin"].to_numpy(dtype=np.int64)) | inside(table["end_bin"].to_numpy(dtype=np.int64))]
    clean = near(frame)
    replaced = clean["uid"].isin(realized.rows["uid"]) | (clean["uid"].isin(realized.removed["uid"])
                                                           if len(realized.removed) else False)
    columns = [c for c in clean.columns if c in realized.rows.columns]
    injected_rows = pd.concat([clean.loc[~np.asarray(replaced), columns], near(realized.rows)[columns]], ignore_index=True)
    before = windows.aggregate_fast(_as_source(clean))
    after = windows.aggregate_fast(_as_source(injected_rows))
    changed = windows.changed_bins(before, after)
    wanted = {key: {t for b in bins for t in range(b + 1, b + lookback + 1)} for key, bins in changed.items()}
    # ticks labelled injected by the protocol (window overlaps the event) are patch units even when their values did
    # not change (e.g. the first minutes of a ramp): they are positives of the batch, not clean negatives
    for event in realized.events.itertuples(index=False):
        wanted.setdefault((event.adapter, event.process), set()).update(
            range(int(event.start_bin) + 1, int(event.end_bin) + lookback + 1))
    wanted = {key: sorted(ticks) for key, ticks in wanted.items()}
    if "firstActive" not in base._cache:
        base._cache["firstActive"] = {(k[1], k[2]): s.first_active for k, s in windows.series_by_key(base.aggregation).items()}
    first = base._cache["firstActive"]
    table = windows.ticks_after_change(after, first, base.coverage, base.reference, base.ranges[segment], wanted,
                                       key_ranges=base.key_ranges.get(segment))
    removed = pd.DataFrame([(a, p, t) for (a, p), ts in wanted.items() for t in ts], columns=["adapter", "process", "tick"])
    if not len(table):
        return table.assign(injected=False, excluded=False), np.zeros((0, lookback, 4), np.float32), removed
    table["injected"] = _label_ticks(table, realized.events, lookback)
    clean_ticks = base.ticks[segment].set_index(["adapter", "process", "tick"])
    index = pd.MultiIndex.from_arrays([table["adapter"], table["process"], table["tick"]])
    real_failure = clean_ticks["excluded"].reindex(index).fillna(False).to_numpy(dtype=bool)
    before_z = clean_ticks[[f"{n}_z" for n in ta.FEATURE_NAMES]].reindex(index).to_numpy(dtype="float64")
    after_z = table[[f"{n}_z" for n in ta.FEATURE_NAMES]].to_numpy(dtype="float64")
    same = np.isclose(before_z, after_z, equal_nan=True).all(axis=1)
    table["changed"] = ~same
    # touched but not labelled (e.g. a delayed completion one minute past the interval): neither normal nor injected
    table["excluded"] = real_failure | (~table["injected"].to_numpy() & ~same)
    table = table[table["not_ready"].isna()].reset_index(drop=True)
    sequences = windows.sequence_matrix(windows.bin_table(after), table, base.sequence_reference, lookback)
    return table, sequences, removed


def _as_source(rows: pd.DataFrame) -> pd.DataFrame:
    out = rows.copy()
    out["adapterType"] = out["adapter"]
    out["processId"] = out["process"]
    return out


def local_rows(base: dataset.Base, segment: str, realized: Realization) -> tuple[pd.DataFrame, np.ndarray]:
    """The segment's rows whose row inputs can differ after the injection: every row of a transaction (transaction,
    hub, retry) that holds a changed, cloned or removed row, plus the transaction of each cloned row's original (a
    clone inherits its original's predecessor values). Row inputs are per-row functions of the row, its predecessor in
    the same transaction and fitted training constants, so every other row keeps its clean value exactly. The realized
    versions replace the clean ones. Returns (rows to recompute, clean uids they stand for)."""
    segment_rows = base.segment_rows(segment)
    changed = realized.rows[realized.rows["event_id"].notna()]
    touched = pd.concat([changed, realized.removed], ignore_index=True) if len(realized.removed) else changed
    columns = [c for c in realize.SUCCESSOR_KEY if c in segment_rows.columns]
    if not columns or not len(touched):
        local = segment_rows[segment_rows["uid"].isin(touched["uid"]).to_numpy()] if len(touched) else segment_rows.iloc[0:0]
    else:
        originals = (segment_rows[segment_rows["uid"].isin(changed["clone_of"].dropna().astype("int64")).to_numpy()]
                     if "clone_of" in changed else segment_rows.iloc[0:0])
        sources = pd.concat([touched[columns], originals[columns]], ignore_index=True).astype("object")
        wanted = pd.MultiIndex.from_frame(sources).unique()
        if ("txIndex", segment) not in base._cache:  # built once per segment
            base._cache[("txIndex", segment)] = pd.MultiIndex.from_frame(segment_rows[columns].astype("object"))
        local = segment_rows[base._cache[("txIndex", segment)].isin(wanted)]
    realized_part = realized.rows[(realized.rows["event_id"].notna() | realized.rows["uid"].isin(local["uid"])).to_numpy()]
    replaced = local["uid"].isin(realized.rows["uid"]) | (
        local["uid"].isin(realized.removed["uid"]) if len(realized.removed) else False)
    shared = list(local.columns.intersection(realized.rows.columns))
    full = pd.concat([local.loc[~np.asarray(replaced), shared], realized_part[shared]], ignore_index=True)
    # partner rows (transaction unit) are not labelled: row_patch excludes them (touched, not injected)
    partner = (full["origin"] == PARTNER).to_numpy() if "origin" in full else np.zeros(len(full), bool)
    full["injected"] = full["event_id"].notna().to_numpy() & ~partner
    return full, local["uid"].to_numpy(dtype=np.int64)


def row_patch(base: dataset.Base, segment: str, realized: Realization, kind: str, indirect: pd.DataFrame,
              full: pd.DataFrame, clean_uids: np.ndarray) -> tuple[pd.DataFrame, np.ndarray, dict]:
    """Row units of input `kind` that differ from the clean segment (computed on `local_rows`), with labels and
    exclusions."""
    clean_matrix, _ = base.row_units[(segment, kind)]
    if not len(realized.events):
        return pd.DataFrame(), np.zeros(0, np.int64), {}
    clean_local = clean_matrix.index.intersection(pd.Index(clean_uids))
    matrix, meta = dataset.build_row_units(full, base.row_state, kind,
                                           removed=realized.removed if len(realized.removed) else None)
    meta = meta.set_index("uid")
    common = matrix.index.intersection(clean_local)
    differs = pd.Series(True, index=matrix.index)
    differs.loc[common] = ~np.isclose(matrix.loc[common].to_numpy(), clean_matrix.loc[common].to_numpy(), equal_nan=True).all(axis=1)
    injected_uids = full.loc[full["injected"], "uid"].to_numpy()
    override = realized.overrides.get("_")
    if override is not None and len(override):
        use = override.index.intersection(matrix.index)
        matrix.loc[use, list(override.columns)] = override.loc[use].to_numpy()
        differs.loc[use] = True
    is_injected = matrix.index.isin(injected_uids)
    patch = matrix[differs.to_numpy() | is_injected].copy()
    patch_meta = meta.loc[patch.index]
    indirect_uids = indirect["uid"].to_numpy() if len(indirect) else np.zeros(0, np.int64)
    patch["injected"] = patch.index.isin(injected_uids)
    patch = patch.join(patch_meta[["adapter", "process", "end_bin", "tick", "elapsed_raw", "status"]])
    real_failure = windows.failure_window_flag(base.frame, patch[["adapter", "process", "tick"]], base.lookback)
    patch["excluded"] = patch.index.isin(indirect_uids) | ~patch["injected"].to_numpy() | real_failure
    gone = np.setdiff1d(clean_local.to_numpy(), matrix.index.to_numpy())  # removed or no longer scorable
    removed_uids = np.union1d(gone, patch.index.intersection(clean_local).to_numpy())
    info = {"localRows": int(len(full)), "patchRows": int(len(patch)), "injectedRows": int(patch["injected"].sum()),
            "excludedRows": int(patch["excluded"].sum()), "goneRows": int(len(gone))}
    return patch, removed_uids.astype(np.int64), info


# ---------------------------------------------------------------- batch builder

@dataclass
class BuildContext:
    base: dataset.Base
    protocol: Mapping
    out: Path
    gen_python: Path | None
    seed: int
    segment: str
    inputs: Sequence[str] = ("A", "B")
    p02_fit: Mapping | None = None
    pools: dict = field(default_factory=dict)  # ADBench: one generator call per cell, sliced by batch
    settings: Mapping | None = None  # what the batches depend on (resume refuses a cache made with other settings)
    # validity re-run (same attempt, same settings): every failed batch is tried again, also when the cell already holds
    # minEventsPerCell events or the batch used maxBatchAttempts; finished and top-up batches are kept. The main
    # evaluation cache keeps the default (results scored on it must not change under them).
    retry_failed: bool = False


def _gen_run(context: BuildContext, args: list[str]) -> subprocess.CompletedProcess:
    if context.gen_python is None:
        raise RuntimeError("generation_env_python_required")
    command = [str(context.gen_python), "-m", *args]
    return subprocess.run(command, cwd=_paths.REPO, capture_output=True, text=True, check=False)


def numalogic_targets(context: BuildContext, plans: pd.DataFrame, work: Path) -> tuple[pd.DataFrame, pd.DataFrame, dict]:
    work.mkdir(parents=True, exist_ok=True)
    base = context.base
    base.bins[context.segment].to_parquet(work / "segment_bins.parquet", index=False)
    base.bins["train"].to_parquet(work / "train_bins.parquet", index=False)
    # protocol difficulty.sizeReference: the size is computed against the placing segment (before injection) and also
    # recorded against training, or the other way round
    sized, recorded = ("train_bins", "segment_bins") if size_reference(context.protocol) == "training" \
        else ("segment_bins", "train_bins")
    columns = ["event_id", "adapter", "process", "start_bin", "type", "level", "seed"]
    table = plans[columns].copy()
    table["magnitude"] = plans["magnitude"] if "magnitude" in plans else "rescaled"
    table.to_parquet(work / "plan.parquet", index=False)
    recipes = work / "recipes.json"
    recipes.write_text(json.dumps(recipe_overrides(context.protocol)), encoding="utf-8")
    done = _gen_run(context, ["research.evaluation.model_selection.generators.numalogic_gen", "--recipes", str(recipes),
                              "--bins",
                              str(work / "segment_bins.parquet"), "--plan", str(work / "plan.parquet"), "--out-target",
                              str(work / "target.parquet"), "--out-events", str(work / "events.parquet"),
                              "--reference-bins", str(work / f"{sized}.parquet"),
                              "--record-bins", str(work / f"{recorded}.parquet"),
                              "--elapsed-difficulty", elapsed_mode(context.protocol)])
    if done.returncode != 0:
        raise RuntimeError("numalogic_gen failed: " + done.stderr[-2000:])
    summary = json.loads(done.stdout.strip().splitlines()[-1])
    return pd.read_parquet(work / "events.parquet"), pd.read_parquet(work / "target.parquet"), summary


def adbench_anomalies(context: BuildContext, matrix: np.ndarray, count: int, mode: str, seed: int,
                      columns: Sequence[int] | None, work: Path) -> dict:
    """`count` anomaly vectors of `mode` fitted on `matrix` (the space matrix of the placing segment)."""
    fit_rows = context.protocol["injection"]["adbench"]["fitRows"]
    if mode != "dependency":
        return adbench.generate_anomalies(matrix, count, mode=mode, seed=seed, fit_rows=fit_rows, columns=columns)
    work.mkdir(parents=True, exist_ok=True)
    np.save(work / "reference.npy", matrix)
    args = ["research.evaluation.model_selection.generators.adbench", "--reference", str(work / "reference.npy"),
            "--count", str(count), "--mode", mode, "--seed", str(seed), "--fit-rows", str(fit_rows),
            "--output", str(work / "dependency")]
    if columns is not None:
        args += ["--columns", ",".join(map(str, columns))]
    done = _gen_run(context, args)
    if done.returncode != 0:
        raise RuntimeError("adbench dependency failed: " + (done.stderr.strip().splitlines() or [""])[-1][:300])
    meta = json.loads((work / "dependency.json").read_text(encoding="utf-8"))
    return {**meta, "anomalies": np.load(work / "dependency.npy")}


def _event_frame(cell: Cell, batch: int, table: pd.DataFrame) -> pd.DataFrame:
    out = table.copy()
    out["cell"] = cell.id
    out["batch"] = batch
    out["generator"] = cell.generator
    out["type"] = cell.type
    out["level"] = cell.level
    out["input"] = cell.input
    out["design_type"] = DESIGN_TYPES.get(cell.type, cell.type)
    entry = cell_entry(cell)
    out["user_type"] = entry["userType"] if entry else None
    out["role"] = entry["role"] if entry else None
    out["modification"] = entry["modification"] if entry else None
    out["cause_card"] = entry["causeCard"] if entry else None
    out["point_kind"] = difficulty.point_kind(cell.level, cell.type)
    out["strength_rank"] = difficulty.strength_rank(cell.level)
    if "strength_rule" not in out:
        out["strength_rule"] = (f"ADBench {cell.type.removeprefix('adbench_')} (no strength knob)"
                                if cell.generator == "adbench" else None)
    for column in ("realized_multiple", "x_median_elapsed"):  # always present (NaN when not a count / delay event)
        if column not in out:
            out[column] = np.nan
    # the event's variant is the CELL's variant (reference / fixed_value / native cells stay marked as such); a Numalogic
    # recipe's own label (original / custom) is kept apart in generator_variant
    if "variant" in out and cell.generator == "numalogic":
        out["generator_variant"] = out["variant"]
    if "variant" not in out or cell.generator != "numalogic" or cell.variant != "original":
        out["variant"] = cell.variant
    if cell.type in DELAY_TYPES:
        out["elapsed_mode"] = out["elapsed_mode"] if "elapsed_mode" in out else None
    if cell.type == "gradual_degradation":  # earlier benchmark: + p50 x (0.3, 0.6, 1.0) -> about 1.3 / 1.6 / 2.0 x
        out["x_median"] = 1.0 + local_benchmark.TREND_INCREMENT[local_benchmark.LEVEL_INDEX[cell.level]]
    x_median = out["x_median_elapsed"].astype("float64")
    if "x_median" in out:
        x_median = x_median.fillna(out["x_median"].astype("float64"))
    flags = [claim_flags(cell, None if pd.isna(x) else float(x), entry) for x in x_median]
    out["claim"] = [f[0] for f in flags]
    out["claim_reason"] = [f[1] for f in flags]
    out["structural"] = cell.type in STRUCTURAL_TYPES
    return out


def _p02_fit(context: BuildContext) -> Mapping:
    """Server `fit_generator` on a seeded sample of training rows (adapter elapsed medians); a full pass over every
    training row in Python would take minutes."""
    if context.p02_fit is None:
        from trainer import synthetic_generation as generation

        train = context.base.segment_rows("train")
        train = train[(train["status"] == "S").to_numpy()]
        sample = train.iloc[np.sort(np.random.default_rng(17).choice(len(train), size=min(50_000, len(train)), replace=False))]
        raw = sample.assign(adapterType=sample["adapter"], processId=sample["process"])
        context.p02_fit = generation.fit_generator([{"split": "train", "raw": local_benchmark._raw(r)}
                                                    for r in raw.itertuples(index=False)])
    return context.p02_fit


def build(context: BuildContext, cells: Sequence[Cell], *, log=print) -> dict:
    """Make every batch of `cells` for (plan, seed, segment) under `context.out`; batches already present are kept."""
    base, protocol, segment = context.base, context.protocol, context.segment
    injection = protocol["injection"]
    numalogic_gen.set_recipe_overrides(recipe_overrides(protocol))  # lengths and the generation-env call use them
    ready = placeable_ticks(base, segment)
    out = context.out
    out.mkdir(parents=True, exist_ok=True)
    manifest_path = out / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8")) if manifest_path.exists() else {"batches": {}}
    settings = json.loads(json.dumps(dict(context.settings or {}), default=_json_default))
    if manifest_path.exists() and manifest.get("settings") != settings:
        raise RuntimeError(f"injection_cache_settings_differ: {out} was built with other settings "
                           f"(stored {manifest.get('settings')!r}, now {settings!r}); use another --cache folder")
    manifest["settings"] = settings
    if context.gen_python is None and any(c.generator == "numalogic" or c.type == "adbench_dependency" for c in cells):
        raise RuntimeError("generation_env_python_required: Numalogic / ADBench dependency cells need --gen-python")
    midnight = int(injection.get("midnightGuardMinutes", 0))
    rows = base.segment_rows(segment)
    placement: dict = {}
    readies = {cell: _ready_for(cell, ready, rows, base, segment, protocol, placement) for cell in cells}
    if placement:
        manifest["placement"] = placement
    plans = {cell: plan_batches(readies[cell], cell, seed=context.seed, ratio=injection["ratioOfScorableKeyMinutes"],
                                per_cell=injection["minEventsPerCell"], guard=injection["guardMinutes"],
                                midnight_guard=midnight) for cell in cells}
    # Numalogic: one generation-env call for every numalogic batch of this (plan, seed, segment)
    numa_cells = [c for c in cells if c.generator == "numalogic"]
    numa_events = numa_targets = None
    pending_numa = [(c, b) for c in numa_cells for b in range(len(plans[c])) if not _ok(manifest, _batch_id(c, b))]
    if pending_numa:
        combined = pd.concat([plans[c][b] for c, b in pending_numa], ignore_index=True)
        started = time.perf_counter()
        numa_events, numa_targets, summary = numalogic_targets(context, combined, out / "_numalogic")
        manifest["numalogic"] = {"seconds": round(time.perf_counter() - started, 1), **summary}
    for cell in cells:  # ADBench: one generator call per cell; each PLANNED batch owns a fixed slice of the draw
        if cell.generator != "adbench" or cell.id in context.pools:
            continue
        if all(_ok(manifest, _batch_id(cell, b)) for b in range(len(plans[cell]))):
            continue
        matrix, _ = base.row_units[(segment, cell.input)]
        entry = cell_entry(cell, protocol) or {}
        times = base.time_values(segment)
        sizes = [ADBENCH_VECTOR_MARGIN * sum(len(u) for _, u in adbench_rows(rows, plan, matrix, times=times,
                                                                             space=entry.get("space")))
                 for plan in plans[cell]]
        total = int(sum(sizes))
        reference = adbench_space(base, segment, entry.get("space", "")).to_numpy(dtype="float64") \
            if entry.get("space") in ADBENCH_SPACES else None
        mode = entry.get("mode", cell.type.removeprefix("adbench_"))
        columns = None
        if not total or reference is None:
            continue  # the per-batch path records the reason
        try:
            # the draw covers every planned batch (not only the pending ones) with a seed of (seed, cell): a batch reads
            # the same vectors whether it is built in one run or after a resume
            context.pools[cell.id] = {"generated": adbench_anomalies(context, reference, total, mode,
                                                                     _seed(context.seed, cell.id), columns,
                                                                     out / "_work" / cell.id.replace("/", "__")),
                                      "offsets": np.r_[0, np.cumsum(sizes)].astype(int).tolist()}
        except Exception as error:
            log(f"[inject] {cell.id} pool failed: {error!r}")
    per_cell, top_ups = injection["minEventsPerCell"], injection.get("topUpBatches", 3)
    attempts_max = int(injection.get("maxBatchAttempts", MAX_BATCH_ATTEMPTS))

    def failed(batch_id: str, cell: Cell, error: Exception, plan: pd.DataFrame) -> None:
        # the planned events of a failed batch injected nothing: G3 counts them (reason batch_failed)
        before = manifest["batches"].get(batch_id, {}).get("attempts", 0)
        manifest["batches"][batch_id] = {"cell": cell.id, "status": "failed", "error": repr(error)[:300],
                                         "attempts": int(before) + 1, "topUp": batch >= len(plans[cell]),
                                         "planned": int(len(plan)), "log": dict(getattr(error, "log", {}) or {})}

    for cell in cells:
        batch = -1
        while True:
            batch += 1
            batch_id = _batch_id(cell, batch)
            if _ok(manifest, batch_id):  # finished batches are kept; failed ones are tried again
                continue
            entry = manifest["batches"].get(batch_id)
            if entry is not None and entry.get("status") == "failed":
                # a failed batch is not tried again once the cell already holds minEventsPerCell events (the cache, and
                # every result scored on it, then stays as it is) or after maxBatchAttempts runs (final gap)
                if not context.retry_failed and (_cell_events(manifest, cell) >= per_cell
                                                 or entry.get("attempts", 1) >= attempts_max):
                    if batch >= len(plans[cell]) + top_ups:
                        break
                    continue
            cell_events, cell_targets = numa_events, numa_targets
            if batch < len(plans[cell]):
                plan = plans[cell][batch]
            else:  # top-up: events that changed nothing were dropped, so the cell can be short of `per_cell`
                done = sum(e.get("events", 0) for e in manifest["batches"].values()
                           if e["cell"] == cell.id and e.get("status") == "ok")
                if done >= per_cell or batch >= len(plans[cell]) + top_ups:
                    break
                cap = plans[cell][0].attrs["cap"]
                planned = sum(e.get("planned", 0) for e in manifest["batches"].values()
                              if e["cell"] == cell.id and e.get("status") == "ok")
                kept = done / planned if planned else 1.0  # share of planned events that changed something so far
                plan = plan_one(readies[cell], cell, seed=context.seed, batch=batch,
                                count=math.ceil(1.2 * (per_cell - done) / max(kept, 0.05)), cap=cap,
                                guard=injection["guardMinutes"], midnight_guard=midnight)
                if not len(plan):
                    break
                if cell.generator == "numalogic":
                    try:
                        cell_events, cell_targets, _ = numalogic_targets(context, plan, out / "_numalogic" / batch_id)
                    except Exception as error:
                        failed(batch_id, cell, error, plan)
                        continue
            started = time.perf_counter()
            try:
                realized = _realize(context, cell, plan, rows, cell_events, cell_targets, out / "_work" / batch_id,
                                    batch=batch)
            except Exception as error:  # a generator failure is recorded for the cell, other cells go on
                failed(batch_id, cell, error, plan)
                log(f"[inject] {batch_id} failed: {error!r}")
                continue
            event_table = _event_frame(cell, batch, realized.events) if len(realized.events) else pd.DataFrame()
            realized.events = event_table
            dropped = dropped_events(plan, event_table, realized.log)
            patch = _patch(context, realized)
            _save(out / batch_id, event_table, patch, realized)
            manifest["batches"][batch_id] = {"cell": cell.id, "status": "ok", "planned": int(len(plan)),
                                             "topUp": batch >= len(plans[cell]),
                                             "events": int(len(event_table)), "cap": plan.attrs.get("cap"),
                                             "dropped": int(sum(dropped.values())), "droppedByReason": dropped,
                                             "seconds": round(time.perf_counter() - started, 2), **patch.info,
                                             "log": _short_log(realized.log)}
            manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=1, default=_json_default), encoding="utf-8")
            log(f"[inject] {segment} seed {context.seed} {batch_id}: {len(event_table)} events, "
                f"{manifest['batches'][batch_id]['seconds']} s")
    manifest["cells"] = cell_states(manifest, cells, per_cell, attempts_max)
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=1, default=_json_default), encoding="utf-8")
    return manifest


def fail_row_keys(base: dataset.Base, segment: str, protocol: Mapping, level: str, *, cell_type: str,
                  keys_in: Iterable[tuple[str, str]] | None = None) -> tuple[set, dict]:
    """protocol injection.failRowPlacement: keys where the fail-rate step of the strength point can make at least the
    minimum failed rows over a whole event (step = sigma steps x the key's fail-rate sigma of the size reference
    bins, `numalogic_gen.reference_basis` as the generator computes it; x the key's median completions per active
    minute of the placing segment; x the recipe's block length per column — Numalogic causal puts a block of that
    length on each column, staggered —; all before injection). `keys_in` (the cell's ready keys) narrows the placing
    bins to those keys and the size reference bins only to their ADAPTERS: a key with too few active minutes takes its
    sigma from its adapter pooled (as the generator does), so the answer for those keys is the same as without
    `keys_in`. Returns (keys, counts)."""
    rule = protocol["injection"].get("failRowPlacement") or {}
    minimum = float(rule.get("minExpectedFailRowsPerEvent", 0.0))
    steps = difficulty.SIGMA_STEPS.get(level)
    minutes = numalogic_gen.recipe_length(numalogic_gen.recipe_of(cell_type), level)
    sized = base.bins["train"] if size_reference(protocol) == "training" else base.bins[segment]
    placing = base.bins[segment]
    wanted = set(keys_in) if keys_in is not None else None
    if wanted is not None:
        placing = placing[np.fromiter(((a, p) in wanted for a, p in zip(placing["adapter"], placing["process"])),
                                      bool, len(placing))]
        adapters = {a for a, _ in wanted}  # adapter level: the pooled sigma of a quiet key stays the generator's
        sized = sized[sized["adapter"].isin(adapters).to_numpy()]
    active = placing[placing["completions"] > 0]
    completions = active.groupby(["adapter", "process"])["completions"].median().to_dict()
    keys, expected = set(), {}
    for key, median in completions.items():
        scale = numalogic_gen.reference_basis(sized, *key)["scales"].get("fail_rate")
        if scale is None or steps is None:
            continue
        value = float(steps * scale.sigma * median * minutes)
        expected[key] = value
        if value >= minimum:
            keys.add(key)
    return keys, {"rule": "sigma steps x fail-rate sigma x median completions per active minute x block length per "
                          "column >= minimum (expected failed rows per event)",
                  "minimum": minimum, "sigmaSteps": steps, "blockMinutesPerColumn": minutes,
                  "keysLookedAt": len(wanted) if wanted is not None else None,
                  "keysWithCompletions": len(completions), "keysQualifying": len(keys),
                  "expectedFailRowsPerEventMedian": float(np.median(list(expected.values()))) if expected else None}


def _ready_for(cell: Cell, ready: pd.DataFrame, rows: pd.DataFrame, base: dataset.Base, segment: str,
               protocol: Mapping, placement: dict | None = None) -> pd.DataFrame:
    """Ticks an event of the cell may be placed at: offset-space cells only on keys that have later rows of
    multi-row transactions (`offset_eligible`) in the segment; fail-rate cells (protocol
    injection.failRowPlacement) only on keys whose fail-rate step can make a failed row over the event."""
    if cell.type in (protocol["injection"].get("failRowPlacement") or {}).get("types", []):
        ready_keys = set(zip(ready["adapter"], ready["process"]))
        keys, info = fail_row_keys(base, segment, protocol, cell.level, cell_type=cell.type, keys_in=ready_keys)
        kept = ready[np.fromiter(((a, p) in keys for a, p in zip(ready["adapter"], ready["process"])), bool, len(ready))]
        if placement is not None:
            placement[cell.id] = {**info, "readyKeys": int(ready[["adapter", "process"]].drop_duplicates().shape[0]),
                                  "readyKeysKept": int(kept[["adapter", "process"]].drop_duplicates().shape[0])}
        return kept
    entry = cell_entry(cell, protocol) or {}
    # the GutenTAG variance reference cell changes the same row set as the FM main cell (later rows of multi-row
    # transactions): placed only on keys that have such rows, like the offset spaces
    if entry.get("space") not in OFFSET_SPACES and cell.type not in gutentag.ROW_ELAPSED_TYPES | pygod_ctx.TYPES:
        return ready
    keep = (rows["status"] == "S").to_numpy() & offset_eligible(rows, base.time_values(segment))
    keys = set(zip(rows.loc[keep, "adapter"], rows.loc[keep, "process"]))
    return ready[np.fromiter(((a, p) in keys for a, p in zip(ready["adapter"], ready["process"])), bool, len(ready))]


def dropped_events(plan: pd.DataFrame, event_table: pd.DataFrame, log: Mapping) -> dict[str, int]:
    """Planned events of a batch that did not survive (planned - kept), counted by reason: generator_no_change
    (Numalogic left the event out), rows_unchanged (realize changed no row), no_row_in_interval / no_key_reference
    (ADBench), no_change (other generators)."""
    kept = set(event_table["event_id"]) if len(event_table) else set()
    named = dict(log.get("droppedEvents", {}) or {})
    unrealized = set(log.get("unrealizedEvents", []) or [])
    out: dict[str, int] = {}
    for event_id in plan["event_id"]:
        if event_id in kept:
            continue
        reason = named.get(event_id) or ("rows_unchanged" if event_id in unrealized else "no_change")
        out[reason] = out.get(reason, 0) + 1
    return out


def _cell_events(manifest: Mapping, cell: Cell) -> int:
    return int(sum(e.get("events", 0) for e in manifest["batches"].values()
                   if e["cell"] == cell.id and e.get("status") == "ok"))


def cell_states(manifest: Mapping, cells: Sequence[Cell], per_cell: int, attempts_max: int = MAX_BATCH_ATTEMPTS) -> dict:
    """Per cell after a build: `filled` (>= per_cell events; failed batches, top-up or not, are recorded but change
    nothing), `retry` (short and a failed batch has attempts left: results scored now are 'incomplete'), `missing` (short
    and every failed batch used its attempts: a final gap, the run ends) or `short` (no failure, fewer events: reported
    by belowMinEvents)."""
    out = {}
    for cell in cells:
        entries = [e for e in manifest["batches"].values() if e["cell"] == cell.id]
        events = _cell_events(manifest, cell)
        failures = [e for e in entries if e.get("status") != "ok"]
        if events >= per_cell:
            state = "filled"
        elif any(e.get("attempts", 1) < attempts_max for e in failures):
            state = "retry"
        elif failures:
            state = "missing"
        else:
            state = "short"
        out[cell.id] = {"state": state, "events": events, "failedBatches": len(failures)}
    return out


def _ok(manifest: Mapping, batch_id: str) -> bool:
    return manifest["batches"].get(batch_id, {}).get("status") == "ok"


def _json_default(value):
    if isinstance(value, (np.integer,)):
        return int(value)
    if isinstance(value, (np.floating,)):
        return float(value)
    if isinstance(value, np.ndarray):
        return value.tolist()
    return str(value)


def _short_log(log: Mapping) -> dict:
    out = {}
    for key, value in log.items():
        if key == "realize":
            out["unrealizedBins"] = int(sum(len(e["unrealized"]) for e in value))
            out["startOutsideBlock"] = int(sum(e["startOutsideBlock"] for e in value))
            out["completionsDelayed"] = int(sum(e["completionsDelayed"] for e in value))
            out["changedRows"] = int(sum(e["elapsedScaled"] + e["cloned"] + e["failuresSet"] for e in value))
        elif key == "gap":
            gap = pd.DataFrame(value)
            out["gapMedianRelDiff"] = gap.groupby("channel")["medianRelDiff"].median().to_dict() if len(gap) else {}
        elif key in ("unrealizedEvents",):
            out[key] = len(value)
        elif key == "droppedEvents":
            out["droppedEvents"] = len(value)
        elif key in ("rowsPlaced", "vectorsUsed", "vectorsDiscarded", *DISCARD_REASONS, "discardShare",
                     "gapIgnoredNoPredecessor", "rowsRetimed", "rowsStartMoved", "space", "columnsKept",
                     "spaceColumns", "adbench", "vectorDraws", "vectorsConsumedAllDraws", "vectorsDiscardedAllDraws",
                     "transactionUnit"):
            out[key] = value
    return out


def _batch_id(cell: Cell, batch: int) -> str:
    return cell.id.replace("/", "__") + f"__b{batch}"


def _realize(context: BuildContext, cell: Cell, plan: pd.DataFrame, rows: pd.DataFrame, numa_events, numa_targets,
             work: Path, *, batch: int = 0) -> Realization:
    base = context.base
    if not len(plan):
        return Realization(pd.DataFrame(), rows.iloc[0:0], rows.iloc[0:0])
    if cell.generator == "numalogic":
        ids = set(plan["event_id"])
        table = numa_events[numa_events["event_id"].isin(ids)] if numa_events is not None and len(numa_events) else pd.DataFrame()
        missing = {e: "generator_no_change" for e in ids - set(table["event_id"] if len(table) else [])}
        if not len(table):
            return Realization(pd.DataFrame(), rows.iloc[0:0], rows.iloc[0:0], log={"generated": 0, "droppedEvents": missing})
        targets = numa_targets[numa_targets["event_id"].isin(ids)]
        out = realize_window_targets(rows, table.reset_index(drop=True), targets, context.seed,
                                     transaction_unit=cell.type in transaction_unit_types(context.protocol),
                                     lookback=base.lookback)
        out.log["droppedEvents"] = missing
        return out
    if cell.generator == "local_benchmark":
        tables, targets = [], []
        segment_bins = base.bins[context.segment]
        present = set(zip(segment_bins["adapter"], segment_bins["process"]))
        for index, item in enumerate(plan.to_dict("records")):
            if (item["adapter"], item["process"]) not in present:
                continue  # no rows of the key in the segment: nothing to change
            series = numalogic_gen.dense_series(segment_bins, item["adapter"], item["process"],
                                                span=(int(segment_bins["bin"].min()), int(segment_bins["bin"].max())))
            train = base.bins["train"]
            reference = None
            if ((train["adapter"] == item["adapter"]) & (train["process"] == item["process"])).any():
                reference = numalogic_gen.dense_series(train, item["adapter"], item["process"])
            event, target = local_benchmark.window_event(series, {**item, "scenario": cell.type, "index": index},
                                                         base_seed=context.seed, reference=reference)
            tables.append(event)
            targets.append(target)
        if not tables:
            return Realization(pd.DataFrame(), rows.iloc[0:0], rows.iloc[0:0])
        return realize_window_targets(rows, pd.DataFrame(tables), pd.concat(targets, ignore_index=True), context.seed)
    if cell.generator == "custom":
        sized, recorded = size_scales(base, context.segment, context.protocol)
        out = realize_feature_mismatch(rows, plan, sized, cell.level, elapsed_mode(context.protocol), recorded)
        if len(out.events):
            out.events["elapsed_mode"] = elapsed_mode(context.protocol)
        return out
    if cell.generator == "row_effect":
        return realize_row_effect(rows, plan, difficulty.COUNT_LOSS[cell.level])
    if cell.generator == "server_p02":
        return realize_p02(rows, plan, _p02_fit(context), cell.level, context.seed)
    if cell.generator == "adbench":
        return _realize_adbench(context, cell, plan, rows, work, batch)
    if cell.generator == "gutentag":
        if cell.type == "elapsed_spike_amplitude":
            return realize_gutentag_elapsed(context, cell, plan, rows)
        if cell.type in gutentag.WINDOW_TYPES:
            return realize_gutentag_window(context, cell, plan, rows)
        if cell.type == "feature_mismatch_platform_low":
            return realize_platform_elapsed(context, cell, plan, rows)
        return realize_variance(context, cell, plan, rows)
    if cell.generator == "deepalign":
        return realize_path(context, cell, plan, rows)
    if cell.generator == "pygod":
        return realize_contextual(context, cell, plan, rows)
    raise ValueError(f"unknown_generator:{cell.generator}")


def gutentag_window_targets(context: BuildContext, plan: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame, dict]:
    """GutenTAG window events of `plan` (main environment: numpy only): (events, targets, dropped event -> reason).
    Same series, size reference and record reference as the Numalogic path (`numalogic_targets`)."""
    base, segment = context.base, context.segment
    bins = base.bins[segment]
    sized, recorded = (base.bins["train"], bins) if size_reference(context.protocol) == "training" \
        else (bins, base.bins["train"])
    span = (int(bins["bin"].min()), int(bins["bin"].max())) if len(bins) else None
    present = set(zip(bins["adapter"], bins["process"]))
    cache: dict = {}
    events_out, targets, dropped = [], [], {}
    for item in plan.to_dict("records"):
        key = (item["adapter"], item["process"])
        if key not in present:
            dropped[item["event_id"]] = "no_rows_in_segment"
            continue
        if key not in cache:
            cache[key] = (numalogic_gen.dense_series(bins, *key, span=span), numalogic_gen.reference_basis(sized, *key),
                          numalogic_gen.reference_basis(recorded, *key))
        series, basis, record = cache[key]
        if item["type"] == "completion_shortfall_platform":
            basis = {**basis, "completionsQuantiles": completion_quantiles(base.bins["train"], *key)}
        if basis["basis"] == "none":
            dropped[item["event_id"]] = "no_training_reference"
            continue
        event, target = gutentag.make_window_event(series, item, basis, elapsed_mode(context.protocol), record)
        if not event["changed"]:
            dropped[item["event_id"]] = "generator_no_change"
            continue
        events_out.append(event)
        targets.append(target)
    empty = pd.DataFrame(columns=["event_id", "bin", *numalogic_gen.CHANNELS])
    return (pd.DataFrame(events_out), pd.concat(targets, ignore_index=True) if targets else empty, dropped)


def completion_quantiles(train_bins: pd.DataFrame, adapter: str, process: str) -> dict:
    """4-a strength: per point the quantile (gutentag.COMPLETION_QUANTILES) of the key's TRAINING completions per active
    minute — the same segment and active-minute set as the GR range, so the platform stays inside the usual range.
    Fewer than MIN_VALUES_FOR_KEY active minutes: no value (the event is left out, generator_no_change)."""
    key = train_bins[(train_bins["adapter"] == adapter).to_numpy() & (train_bins["process"] == process).to_numpy()]
    key = key[(key["arrivals"] > 0).to_numpy() | (key["completions"] > 0).to_numpy()]
    if len(key) < difficulty.MIN_VALUES_FOR_KEY:
        return {}
    values = key["completions"].to_numpy(dtype="float64")
    return {level: float(np.quantile(values, q)) for level, q in gutentag.COMPLETION_QUANTILES.items()}


def realize_gutentag_window(context: BuildContext, cell: Cell, plan: pd.DataFrame, rows: pd.DataFrame) -> Realization:
    table, targets, dropped = gutentag_window_targets(context, plan)
    if not len(table):
        return Realization(pd.DataFrame(), rows.iloc[0:0], rows.iloc[0:0], log={"generated": 0, "droppedEvents": dropped})
    out = realize_window_targets(rows, table.reset_index(drop=True), targets, context.seed,
                                 transaction_unit=cell.type in transaction_unit_types(context.protocol),
                                 lookback=context.base.lookback)
    out.log["droppedEvents"] = dropped
    return out


def realize_gutentag_elapsed(context: BuildContext, cell: Cell, plan: pd.DataFrame, rows: pd.DataFrame) -> Realization:
    """1-b attempt 3 (GutenTAG amplitude on elapsed): the rows completing in each event minute are multiplied by the
    generator's bell factor of that minute (`realize.multiply_elapsed`); the event bins show what the multiplied rows
    give, so G7 (mean realized p95 / k x key median) measures the shape instead of reading back a matched target."""
    table, targets, dropped = gutentag_window_targets(context, plan)
    if not len(table):
        return Realization(pd.DataFrame(), rows.iloc[0:0], rows.iloc[0:0], log={"generated": 0, "droppedEvents": dropped})
    table = table.reset_index(drop=True)
    subset = _key_rows(rows, zip(table["adapter"], table["process"]))
    done = realize.multiply_elapsed(subset, table, targets[["event_id", "bin", "factor"]])
    changed = {e["event_id"] for e in done.log if _changed(e)}
    kept = table[table["event_id"].isin(changed)].reset_index(drop=True)
    channel_targets = targets.drop(columns="factor")
    log = {"realize": done.log, "unrealizedEvents": sorted(set(table["event_id"]) - changed), "droppedEvents": dropped,
           "realization": "rows multiplied by the bell factor (no per-minute p95 matching)"}
    return Realization(kept, done.rows, done.removed, log=log,
                       bins=event_bins(done.rows, kept, channel_targets, clean=subset),
                       landing=landing_bins(done.rows, kept, clean=subset))


VARIANCE_MAX_DRAWS_PER_ROW = 50  # constrained draw (possible rows only), as the ADBench retry limit


def offset_log_scales(base: dataset.Base, segment: str) -> dict:
    """Per key (adapter pooled when the key has fewer than MIN_VALUES_FOR_KEY rows): median and robust sigma
    (1.4826 MAD, floor SIGMA_FLOOR) of ln(max(elapsed, 1 ms)) over the S rows that are later rows of multi-row
    transactions (`offset_eligible`) in the placing segment before injection — the row set the FM checks use."""
    key = ("offsetLogScales", segment)
    if key not in base._cache:
        rows, times = base.segment_rows(segment), base.time_values(segment)
        keep = ((rows["status"] == "S").to_numpy() & rows["elapsed_ms"].notna().to_numpy()
                & (rows["elapsed_ms"] >= 0).to_numpy() & offset_eligible(rows, times))
        table = pd.DataFrame({"adapter": rows.loc[keep, "adapter"].to_numpy(), "process": rows.loc[keep, "process"].to_numpy(),
                              "v": np.log(np.maximum(rows.loc[keep, "elapsed_ms"].to_numpy(dtype="float64"), 1.0))})

        def entries(columns):
            out = {}
            for name, group in table.groupby(columns, sort=False):
                values = group["v"].to_numpy()
                center = float(np.median(values))
                sigma = max(difficulty.MAD_SCALE * float(np.median(np.abs(values - center))), difficulty.SIGMA_FLOOR)
                name = tuple(name) if isinstance(name, tuple) else (name,)
                out[name if len(columns) > 1 else name[0]] = {"center": center, "sigma": sigma, "n": int(len(values))}
            return out
        base._cache[key] = {"key": entries(["adapter", "process"]), "adapter": entries(["adapter"])}
    return base._cache[key]


def _offset_scale_for(scales: Mapping, adapter: str, process: str) -> dict | None:
    entry = scales["key"].get((adapter, process))
    if entry is not None and entry["n"] >= difficulty.MIN_VALUES_FOR_KEY:
        return {**entry, "basis": "key"}
    fallback = scales["adapter"].get(adapter)
    return {**fallback, "basis": "adapter"} if fallback is not None else None


def realize_variance(context: BuildContext, cell: Cell, plan: pd.DataFrame, rows: pd.DataFrame) -> Realization:
    """GutenTAG variance on rows (`gutentag.variance_log_values`): every S row of the event key that STARTS in the
    10-minute interval and is a later row of a multi-row transaction (`offset_eligible`, the FM row set) keeps its START
    and takes elapsed = exp(key log median + noise), noise ~ the upstream variance noise with variance = k x key sigma
    (k = `gutentag.variance_steps` of the point: sigma steps, or the frontier probe settings). END = START + elapsed. A draw below 1 ms after rounding is discarded and the next one
    used (constrained draw, counted like ADBench discards: G2 discard share)."""
    base, segment = context.base, context.segment
    times = base.time_values(segment)
    scales = offset_log_scales(base, segment)
    steps = gutentag.variance_steps(cell.type, cell.level)
    subset = _key_rows(rows, zip(plan["adapter"], plan["process"])).copy()
    eligible = ((subset["status"] == "S").to_numpy() & subset["elapsed_ms"].notna().to_numpy()
                & (subset["elapsed_ms"] >= 0).to_numpy() & offset_eligible(subset, times))
    records, dropped = [], {}
    counts = {"vectorsUsed": 0, "vectorsDiscarded": 0, **{reason: 0 for reason in DISCARD_REASONS}}
    for item in plan.itertuples(index=False):
        end = int(item.start_bin) + FEATURE_MISMATCH_LENGTH - 1
        mask = (eligible & (subset["adapter"] == item.adapter).to_numpy() & (subset["process"] == item.process).to_numpy()
                & (subset["start_bin"] >= item.start_bin).to_numpy() & (subset["start_bin"] <= end).to_numpy()
                & subset["event_id"].isna().to_numpy())
        index = subset.index[mask]
        if not len(index):
            dropped[item.event_id] = "no_row_in_interval"
            continue
        scale = _offset_scale_for(scales, item.adapter, item.process)
        if scale is None:
            dropped[item.event_id] = "no_key_reference"
            continue
        rng = np.random.default_rng(_seed(context.seed, cell.id, item.event_id))
        values: list[float] = []
        drawn = 0
        while len(values) < len(index):
            if drawn >= VARIANCE_MAX_DRAWS_PER_ROW * len(index):
                raise BatchFailed("variance_draws_mostly_impossible", {"vectorsConsumedAllDraws": counts["vectorsUsed"] + drawn,
                                                                        "vectorsDiscardedAllDraws": counts["vectorsDiscarded"]})
            for value in gutentag.variance_log_values(rng, len(index), scale["center"], scale["sigma"], steps):
                drawn += 1
                elapsed = float(np.exp(value))
                if not np.isfinite(elapsed):
                    counts["vectorsDiscarded"] += 1
                    counts["elapsed_not_finite"] += 1
                    continue
                if round(elapsed) < MIN_ELAPSED_MS:
                    counts["vectorsDiscarded"] += 1
                    counts["elapsed_below_1ms"] += 1
                    continue
                values.append(elapsed)
                if len(values) == len(index):
                    break
        counts["vectorsUsed"] += drawn
        subset.loc[index, "endTime"] = subset.loc[index, "startTime"] + pd.to_timedelta(np.round(values), unit="ms")
        realize._refresh_bins(subset, index)
        realize._mark(subset, index, item.event_id, "endTime")
        records.append({"event_id": item.event_id, "adapter": item.adapter, "process": item.process,
                        "start_bin": int(item.start_bin), "end_bin": end, "rows": int(len(index)),
                        "target_sigma": steps, "reference_basis": scale["basis"],
                        "upstream_parameter": float(steps * scale["sigma"]),
                        "strength_rule": gutentag.strength_rule(cell.type, cell.level)})
    subset["injected"] = subset["event_id"].notna()
    used = counts["vectorsUsed"]
    log = {**counts, "vectorsConsumedAllDraws": used, "vectorsDiscardedAllDraws": counts["vectorsDiscarded"],
           "discardShare": counts["vectorsDiscarded"] / used if used else 0.0, "droppedEvents": dropped,
           "rowsPlaced": int(sum(r["rows"] for r in records))}
    return Realization(pd.DataFrame(records), subset, rows.iloc[0:0], log=log)


def training_elapsed_quantile(base: dataset.Base, adapter: str, process: str, q: float) -> float | None:
    """The key's TRAINING S-row elapsed quantile q (the same rows and quantile rule as the GR row range,
    `validity._key_ranges`); None below MIN_VALUES_FOR_KEY rows."""
    if "trainElapsedSorted" not in base._cache:
        train = base.segment_rows("train")
        keep = (train["status"] == "S").to_numpy() & train["elapsed_ms"].notna().to_numpy()
        table = pd.DataFrame({"adapter": train.loc[keep, "adapter"].to_numpy(), "process": train.loc[keep, "process"].to_numpy(),
                              "v": train.loc[keep, "elapsed_ms"].to_numpy(dtype="float64")})
        base._cache["trainElapsedSorted"] = {k: np.sort(g["v"].to_numpy()) for k, g in table.groupby(["adapter", "process"])}
    values = base._cache["trainElapsedSorted"].get((adapter, process))
    if values is None or len(values) < difficulty.MIN_VALUES_FOR_KEY:
        return None
    return float(np.quantile(values, q))


def realize_platform_elapsed(context: BuildContext, cell: Cell, plan: pd.DataFrame, rows: pd.DataFrame) -> Realization:
    """GutenTAG platform on rows (4-b attempt 4): every S row of the event key that STARTS in the 10-minute interval
    and is a later row of a multi-row transaction (`offset_eligible`, the FM row set, as `realize_variance`) keeps its
    START and takes elapsed = the platform value = the key's training S-row elapsed quantile q of the point
    (`gutentag.PLATFORM_LOW_Q`), whole milliseconds (at least MIN_ELAPSED_MS). END = START + elapsed."""
    base, segment = context.base, context.segment
    times = base.time_values(segment)
    q = gutentag.PLATFORM_LOW_Q[cell.level]
    subset = _key_rows(rows, zip(plan["adapter"], plan["process"])).copy()
    eligible = ((subset["status"] == "S").to_numpy() & subset["elapsed_ms"].notna().to_numpy()
                & (subset["elapsed_ms"] >= 0).to_numpy() & offset_eligible(subset, times))
    records, dropped = [], {}
    for item in plan.itertuples(index=False):
        end = int(item.start_bin) + FEATURE_MISMATCH_LENGTH - 1
        mask = (eligible & (subset["adapter"] == item.adapter).to_numpy() & (subset["process"] == item.process).to_numpy()
                & (subset["start_bin"] >= item.start_bin).to_numpy() & (subset["start_bin"] <= end).to_numpy()
                & subset["event_id"].isna().to_numpy())
        index = subset.index[mask]
        if not len(index):
            dropped[item.event_id] = "no_row_in_interval"
            continue
        level = training_elapsed_quantile(base, item.adapter, item.process, q)
        if level is None:
            dropped[item.event_id] = "no_key_reference"
            continue
        value = max(float(np.round(level)), float(MIN_ELAPSED_MS))
        values = gutentag.platform(len(index), value)  # upstream AnomalyPlatform.generate: the constant
        subset.loc[index, "endTime"] = subset.loc[index, "startTime"] + pd.to_timedelta(values, unit="ms")
        realize._refresh_bins(subset, index)
        realize._mark(subset, index, item.event_id, "endTime")
        records.append({"event_id": item.event_id, "adapter": item.adapter, "process": item.process,
                        "start_bin": int(item.start_bin), "end_bin": end, "rows": int(len(index)),
                        "target_quantile": q, "reference_basis": "key_training", "upstream_parameter": value,
                        "strength_rule": gutentag.strength_rule(cell.type, cell.level)})
    subset["injected"] = subset["event_id"].notna()
    log = {"vectorsUsed": int(sum(r["rows"] for r in records)), "vectorsDiscarded": 0,
           **{reason: 0 for reason in DISCARD_REASONS}, "vectorsConsumedAllDraws": int(sum(r["rows"] for r in records)),
           "vectorsDiscardedAllDraws": 0, "discardShare": 0.0, "droppedEvents": dropped,
           "rowsPlaced": int(sum(r["rows"] for r in records))}
    return Realization(pd.DataFrame(records), subset, rows.iloc[0:0], log=log)


def realize_contextual(context: BuildContext, cell: Cell, plan: pd.DataFrame, rows: pd.DataFrame) -> Realization:
    """PyGOD contextual outliers on rows (4-b, `pygod_ctx`): the nodes = every eligible row of the event key in the
    placing segment (S row, later row of a multi-row transaction: the FM row set, as `realize_variance`), attribute =
    elapsed (END - START, so an earlier event of the batch on the key is seen, as upstream's in-place loop). The rows
    STARTING in the event's 10-minute interval are the outlier nodes; each takes the elapsed of the farthest of k
    candidate nodes (`pygod_ctx.substitute`, k = `pygod_ctx.K_POINTS` of the point). START kept, END = START + the
    new elapsed (whole ms, at least MIN_ELAPSED_MS).
    The (elapsed, result) cell (`pygod_ctx.RESULT_TYPE`): nodes are the S AND F rows of that set, the attribute vector
    is (elapsed, failed 0/1) standardized over the key's nodes (`pygod_ctx.standardize`), and the row takes the source
    row's elapsed and result block (`pygod_ctx.RESULT_COLUMNS`) together (`pygod_ctx.substitute_source`)."""
    base, segment = context.base, context.segment
    times = base.time_values(segment)
    k = pygod_ctx.K_POINTS[cell.level]
    with_result = cell.type == pygod_ctx.RESULT_TYPE
    subset = _key_rows(rows, zip(plan["adapter"], plan["process"])).copy()
    statuses = ["S", "F"] if with_result else ["S"]
    eligible = (subset["status"].isin(statuses).to_numpy() & subset["elapsed_ms"].notna().to_numpy()
                & (subset["elapsed_ms"] >= 0).to_numpy() & offset_eligible(subset, times))
    records, dropped = [], {}
    for item in plan.itertuples(index=False):
        end = int(item.start_bin) + FEATURE_MISMATCH_LENGTH - 1
        of_key = eligible & (subset["adapter"] == item.adapter).to_numpy() & (subset["process"] == item.process).to_numpy()
        nodes = subset.index[of_key]
        in_interval = ((subset.loc[nodes, "start_bin"] >= item.start_bin).to_numpy()
                       & (subset.loc[nodes, "start_bin"] <= end).to_numpy() & subset.loc[nodes, "event_id"].isna().to_numpy())
        positions = np.flatnonzero(in_interval)
        if not len(positions):
            dropped[item.event_id] = "no_row_in_interval"
            continue
        if len(nodes) <= k:
            dropped[item.event_id] = "fewer_nodes_than_candidates"
            continue
        x = (subset.loc[nodes, "endTime"] - subset.loc[nodes, "startTime"]).dt.total_seconds().to_numpy() * 1000.0
        rng = np.random.default_rng(_seed(context.seed, cell.id, item.event_id))
        candidates = pygod_ctx.draw_candidates(rng, len(nodes), len(positions), k)
        status_moved = np.zeros(len(positions), bool)
        moved_columns: dict[str, np.ndarray] = {}
        if with_result:
            failed = (subset.loc[nodes, "status"] == "F").to_numpy(dtype="float64")
            source = pygod_ctx.substitute_source(pygod_ctx.standardize(np.column_stack([x, failed])), positions,
                                                 candidates)[positions]
            new = x[source]
            index = nodes[positions]
            from_rows = nodes[source]
            for column in pygod_ctx.RESULT_COLUMNS:  # the whole result block moves; each column that differs is marked
                if column in subset:
                    new_values = subset.loc[from_rows, column].to_numpy()
                    before, after = pd.Series(subset.loc[index, column].to_numpy()), pd.Series(new_values)
                    same = (before.eq(after).fillna(False) | (before.isna() & after.isna())).to_numpy(dtype=bool)
                    moved_columns[column] = ~same
                    subset.loc[index, column] = new_values
            status_moved = moved_columns.get("status", status_moved)
        else:
            new = pygod_ctx.substitute(x, positions, candidates)[positions]
            index = nodes[positions]
        values = np.maximum(np.round(new), float(MIN_ELAPSED_MS))
        subset.loc[index, "endTime"] = subset.loc[index, "startTime"] + pd.to_timedelta(values, unit="ms")
        realize._refresh_bins(subset, index)
        realize._mark(subset, index, item.event_id, "endTime")
        for column, moved in moved_columns.items():
            if moved.any():
                realize._mark(subset, index[moved], item.event_id, column)
        records.append({"event_id": item.event_id, "adapter": item.adapter, "process": item.process,
                        "start_bin": int(item.start_bin), "end_bin": end, "rows": int(len(index)),
                        "candidates_k": k, "nodes": int(len(nodes)), "reference_basis": "key_placing_segment_rows",
                        "upstream_parameter": float(k), "rows_unchanged": int((values == np.round(x[positions])).sum()),
                        "rows_status_changed": int(status_moved.sum()),
                        "rows_result_block_changed": int(np.logical_or.reduce([*moved_columns.values(), np.zeros(len(positions), bool)]).sum()),
                        "strength_rule": pygod_ctx.strength_rule(cell.level, cell.type)})
    subset["injected"] = subset["event_id"].notna()
    placed = int(sum(r["rows"] for r in records))
    log = {"vectorsUsed": placed, "vectorsDiscarded": 0, **{reason: 0 for reason in DISCARD_REASONS},
           "vectorsConsumedAllDraws": placed, "vectorsDiscardedAllDraws": 0, "discardShare": 0.0,
           "droppedEvents": dropped, "rowsPlaced": placed}
    return Realization(pd.DataFrame(records), subset, rows.iloc[0:0], log=log)


# ---------------------------------------------------------------- 4-c path mismatch (DeepAlign case anomalies)

PATH_ANOMALY_P = {"hard": 0.1, "medium": 0.3, "easy": 0.5}  # upstream anomaly_p grid values (deepalign.ANOMALY_P_GRID)
PATH_ATTRIBUTE = "channel"  # the event attribute the anomalies read / change: CHANNEL_ID (the server path)


def path_reference(base: dataset.Base) -> dict:
    """What the DeepAlign anomalies need from the TRAINING rows (cached): the number of activities (distinct PROCESS_ID,
    `generate_random_event` draws 'Random activity k' with k < it) and the channel values (sorted distinct CHANNEL_ID,
    the attribute's values for `random_value`, uniform as the attribute generator's default p=None)."""
    if "pathReference" not in base._cache:
        train = base.segment_rows("train")
        channels = sorted({str(v) for v in train["channelId"].dropna().astype(str) if v})
        base._cache["pathReference"] = {"activities": int(train["process"].nunique()), "channels": channels}
    return base._cache["pathReference"]


def _tx_members(base: dataset.Base, segment: str, rows: pd.DataFrame) -> dict:
    key = ("txMembers", segment)
    if key not in base._cache:
        present = rows[rows["transactionId"].notna().to_numpy()]
        base._cache[key] = {tx: present.index[positions] for tx, positions in
                            present.groupby("transactionId", sort=False).indices.items()}
    return base._cache[key]


def _apply_path_kind(cell_type: str, case: list[dict], rs: np.random.RandomState, reference: Mapping) -> list[dict]:
    kind = deepalign.KINDS[cell_type]
    if kind == "Rework":
        return deepalign.rework(case, rs)[0]
    if kind == "Insert":
        return deepalign.insert(case, rs, activities=reference["activities"],
                                attributes=[(PATH_ATTRIBUTE, len(reference["channels"]))])[0]
    return deepalign.attribute(case, rs, attributes=[(PATH_ATTRIBUTE, reference["channels"])])[0]


def _start_dep(value) -> bool:
    return value is None or (isinstance(value, float) and math.isnan(value)) or value is pd.NA or \
        (isinstance(value, str) and value.strip() in ("", "NONE"))


def path_rows(tx_rows: pd.DataFrame, new_case: Sequence[Mapping], next_uid: int) -> tuple[pd.DataFrame, pd.DataFrame, int]:
    """Rows of one transaction after a DeepAlign case anomaly. `tx_rows`: its rows in case order (START, PROCESS_ID,
    uid); `new_case`: the anomaly's events (`source` = position in `tx_rows`, None for an inserted event, `copy_of` for
    a reworked copy). Mapping (protocol injection.deepalign.mapping):
    - the step chain follows the new order: the first event's DEPEND_PROCESS_ID is empty (start step, NONE), every next
      event depends on the event before it (every 2-row training transaction has this chain);
    - CHANNEL_ID = the event's channel attribute;
    - a reworked copy copies its source row (new uid, `clone_of` = source uid, same TRANSACTION_ID); a block of copies
      is put right after the event before it (shift = that event's END - the block's first source START, gaps inside
      the block kept);
    - an inserted event is a new row (PROCESS_ID and CHANNEL_ID as drawn by upstream, the other columns of the event
      after it, else the one before): it ends at the START of the event after it with that event's elapsed (>= 1 ms).
    Returns (changed existing rows, added rows, next free uid)."""
    events_list = list(new_case)
    deps = [None] + [e["name"] for e in events_list[:-1]]
    changed, added = [], []
    rows_by_pos = {i: tx_rows.iloc[i] for i in range(len(tx_rows))}
    out_rows: list[pd.Series | None] = [None] * len(events_list)
    for i, event in enumerate(events_list):
        source = event.get("source")
        if source is not None and "copy_of" not in event:
            row = rows_by_pos[source].copy()
            change = []
            new_channel = event["attributes"].get(PATH_ATTRIBUTE)
            if new_channel is not None and str(new_channel) != str(row["channelId"]):
                row["channelId"] = new_channel
                change.append("channelId")
            old_dep = row["dependProcessId"]
            if not ((deps[i] is None and _start_dep(old_dep)) or (deps[i] is not None and str(old_dep) == deps[i])):
                row["dependProcessId"] = deps[i]
                change.append("dependProcessId")
            out_rows[i] = row
            if change:
                row["changed"] = ";".join(sorted(filter(None, {*str(row["changed"]).split(";"), *change})))
                row["origin"] = PATH_CHANGED  # kept with its event whatever key it belongs to (`_of_event_keys`)
                changed.append(i)
            continue
        if source is not None:  # reworked copy
            row = rows_by_pos[source].copy()
            row["clone_of"] = int(row["uid"])
            row["changed"] = "path_rework"
        else:  # inserted event
            neighbour = next((events_list[j] for j in range(i + 1, len(events_list))
                              if events_list[j].get("source") is not None), None) or \
                next(e for e in reversed(events_list[:i]) if e.get("source") is not None)
            row = rows_by_pos[neighbour["source"]].copy()
            row["processId"] = row["process"] = event["name"]
            row["clone_of"] = pd.NA
            row["changed"] = "path_insert"
        row["channelId"] = event["attributes"].get(PATH_ATTRIBUTE, row["channelId"])
        row["dependProcessId"] = deps[i]
        row["uid"] = next_uid
        next_uid -= 1
        row["origin"] = PATH_ORIGIN
        out_rows[i] = row
        added.append(i)
    # times of added rows: reworked blocks forward, inserted events backward from the event after them
    i = 0
    while i < len(events_list):
        if i in added and "copy_of" in events_list[i]:
            j = i
            while j + 1 < len(events_list) and (j + 1) in added and "copy_of" in events_list[j + 1]:
                j += 1
            previous_end = out_rows[i - 1]["endTime"]
            shift = previous_end - out_rows[i]["startTime"]
            for k in range(i, j + 1):
                out_rows[k]["startTime"] = out_rows[k]["startTime"] + shift
                out_rows[k]["endTime"] = out_rows[k]["endTime"] + shift
            i = j + 1
            continue
        i += 1
    for i in reversed(range(len(events_list))):
        if i in added and "copy_of" not in events_list[i]:
            if i + 1 < len(events_list):
                after = out_rows[i + 1]
                elapsed = max(pd.Timedelta(after["endTime"] - after["startTime"]), pd.Timedelta(milliseconds=MIN_ELAPSED_MS))
                out_rows[i]["endTime"] = after["startTime"]
                out_rows[i]["startTime"] = after["startTime"] - elapsed
            else:
                before = out_rows[i - 1]
                elapsed = max(pd.Timedelta(before["endTime"] - before["startTime"]), pd.Timedelta(milliseconds=MIN_ELAPSED_MS))
                out_rows[i]["startTime"] = before["endTime"]
                out_rows[i]["endTime"] = before["endTime"] + elapsed
    def table(positions: list[int]) -> pd.DataFrame:
        if not positions:
            return tx_rows.iloc[0:0].copy()
        out = pd.DataFrame([out_rows[i] for i in positions], columns=tx_rows.columns).reset_index(drop=True)
        for column in tx_rows.columns:  # back to the segment frame's dtypes (rows were handled one by one); a
            # categorical text column becomes object: an inserted step or a new chain value is not one of its categories
            dtype = tx_rows[column].dtype
            try:
                out[column] = out[column].astype(object if isinstance(dtype, pd.CategoricalDtype) else dtype)
            except (TypeError, ValueError):
                pass
        return out
    return table(changed), table(added), next_uid


def realize_path(context: BuildContext, cell: Cell, plan: pd.DataFrame, rows: pd.DataFrame) -> Realization:
    """4-c path mismatch (DeepAlign `apply_to_case`, `generators.deepalign`): per event (10 minutes on the event key),
    every transaction with a row of the key STARTING in the interval, not taken by an earlier event of the batch, gets
    the anomaly with probability anomaly_p of the point (`PATH_ANOMALY_P`; upstream generate: uniform(0, 1) <=
    anomaly_p), in START order, one seeded RandomState per event. A case = the transaction's rows in START order,
    activity = PROCESS_ID, event attribute = CHANNEL_ID (`path_rows` maps the result back). A transaction the anomaly
    leaves as it was (Attribute may draw the old value) is applied but unchanged (counted, `tx_noop`); an event with no
    changed transaction is left out (generator_no_change / no_transaction_applied / no_transaction_in_interval)."""
    base, segment = context.base, context.segment
    reference = path_reference(base)
    members = _tx_members(base, segment, rows)
    p = PATH_ANOMALY_P[cell.level]
    keyed = _key_rows(rows, zip(plan["adapter"], plan["process"]))
    used: set = set()
    records, dropped, changed_parts, added_parts = [], {}, [], []
    next_uid = -1
    for item in plan.itertuples(index=False):
        end = int(item.start_bin) + FEATURE_MISMATCH_LENGTH - 1
        mine = keyed[(keyed["adapter"] == item.adapter).to_numpy() & (keyed["process"] == item.process).to_numpy()
                     & (keyed["start_bin"] >= item.start_bin).to_numpy() & (keyed["start_bin"] <= end).to_numpy()
                     & keyed["transactionId"].notna().to_numpy()]
        txs = list(dict.fromkeys(mine.sort_values(["startTime", "uid"])["transactionId"].tolist()))
        txs = [tx for tx in txs if tx not in used and tx in members]
        rs = np.random.RandomState(_seed(context.seed, cell.id, item.event_id) % (2 ** 32))
        applied = noop = 0
        event_changed, event_added = [], []
        for tx in txs:
            if not rs.uniform(0, 1) <= p:
                continue
            applied += 1
            used.add(tx)
            tx_rows = rows.loc[members[tx]].sort_values(["startTime", "process", "uid"])
            case = [{"name": str(r.process), "attributes": {PATH_ATTRIBUTE: None if pd.isna(r.channelId) else str(r.channelId)},
                     "source": i} for i, r in enumerate(tx_rows.itertuples(index=False))]
            new_case = _apply_path_kind(cell.type, case, rs, reference)
            changed_rows, added_rows, next_uid = path_rows(tx_rows, new_case, next_uid)
            if not len(changed_rows) and not len(added_rows):
                noop += 1
                continue
            event_changed.append(changed_rows)
            event_added.append(added_rows)
        if not event_changed:
            dropped[item.event_id] = ("generator_no_change" if applied else
                                      "no_transaction_applied" if txs else "no_transaction_in_interval")
            continue
        for part in (*event_changed, *event_added):
            if len(part):
                part["event_id"] = item.event_id
        changed_parts += [c for c in event_changed if len(c)]
        added_parts += [a for a in event_added if len(a)]
        records.append({"event_id": item.event_id, "adapter": item.adapter, "process": item.process,
                        "start_bin": int(item.start_bin), "end_bin": end, "tx_in_interval": int(len(txs)),
                        "tx_applied": int(applied), "tx_changed": int(len(event_changed)), "tx_noop": int(noop),
                        "rows_changed": int(sum(len(c) for c in event_changed)),
                        "rows_added": int(sum(len(a) for a in event_added)), "anomaly_p": p,
                        "upstream_anomaly": deepalign.KINDS[cell.type],
                        "strength_rule": f"DeepAlign {deepalign.KINDS[cell.type]}Anomaly, anomaly_p {p} of the key's "
                                         "transactions in the interval"})
    parts = [*changed_parts, *added_parts]
    frame = pd.concat(parts, ignore_index=True) if parts else rows.iloc[0:0].copy()
    if len(frame):
        realize._refresh_bins(frame, frame.index)
        frame["injected"] = True
    events_table = pd.DataFrame(records)
    log = {"serverRuleCell": True, "droppedEvents": dropped, "rowsPlaced": int(len(frame)),
           "txApplied": int(sum(r["tx_applied"] for r in records)), "txChanged": int(sum(r["tx_changed"] for r in records)),
           "txNoop": int(sum(r["tx_noop"] for r in records))}
    bins = path_value_bins(base, segment, rows, events_table, frame) if len(records) else None
    return Realization(events_table, frame, rows.iloc[0:0], log=log, bins=bins)


PATH_BIN_CHANNELS = ("arrivals", "completions", "fail_rate", "elapsed_p95")


def path_value_bins(base: dataset.Base, segment: str, rows: pd.DataFrame, event_table: pd.DataFrame,
                    frame: pd.DataFrame) -> pd.DataFrame:
    """Per event, the values of every key its changed transactions touch, at every minute of the interval and every
    minute a changed or added row starts or ends in: realized (server aggregation of the key's rows with the changed
    rows replaced and the added rows put in) and before (clean). `target_key` = a key of the segment's target set (the
    keys the value models score); validity GR (4-c) judges those."""
    targets = base.target_keys(segment)
    wanted = []
    for event in event_table.itertuples(index=False):
        mine = frame[(frame["event_id"] == event.event_id).to_numpy()]
        keys = set(zip(mine["adapter"], mine["process"]))
        txs = set(mine["transactionId"].dropna())
        minutes = set(range(int(event.start_bin), int(event.end_bin) + 1))
        minutes |= set(mine["start_bin"].astype("int64")) | set(mine["end_bin"].astype("int64"))
        # keys of the unchanged rows of the same transactions (their values move when a row is added beside them)
        for tx in txs:
            members = _tx_members(base, segment, rows).get(tx)
            if members is not None:
                keys |= set(zip(rows.loc[members, "adapter"], rows.loc[members, "process"]))
        wanted += [(event.event_id, a, p_, m) for (a, p_) in keys for m in sorted(minutes)]
    if not wanted:
        return pd.DataFrame()
    keys = {(w[1], w[2]) for w in wanted}
    clean = _key_rows(rows, keys)
    replaced = clean[~clean["uid"].isin(frame["uid"]).to_numpy()]
    realized_rows = pd.concat([replaced, frame[[c for c in replaced.columns if c in frame.columns]]], ignore_index=True)
    after = windows.bin_table(windows.aggregate_fast(_as_source(realized_rows))).set_index(["adapter", "process", "bin"])
    before = windows.bin_table(windows.aggregate_fast(_as_source(clean))).set_index(["adapter", "process", "bin"])
    index = pd.MultiIndex.from_tuples([(w[1], w[2], w[3]) for w in wanted])
    out = pd.DataFrame({"event_id": [w[0] for w in wanted], "adapter": [w[1] for w in wanted],
                        "process": [w[2] for w in wanted], "bin": [w[3] for w in wanted],
                        "target_key": [(w[1], w[2]) in targets for w in wanted]})
    for channel in PATH_BIN_CHANNELS:
        for name, table in ((channel, after), (f"{channel}_before", before)):
            values = table[channel].reindex(index).to_numpy(dtype="float64") if channel in table else np.full(len(out), np.nan)
            out[name] = np.nan_to_num(values, nan=0.0) if channel in ("arrivals", "completions") else values
    return out


def _realize_adbench(context: BuildContext, cell: Cell, plan: pd.DataFrame, rows: pd.DataFrame, work: Path,
                     batch: int) -> Realization:
    base, segment = context.base, context.segment
    entry = cell_entry(cell, context.protocol)
    if entry is None or entry.get("space") not in ADBENCH_SPACES:
        raise ValueError(f"adbench_cell_without_space:{cell.id}")
    space, mode = entry["space"], entry["mode"]
    matrix, _ = base.row_units[(segment, cell.input)]
    reference = adbench_space(base, segment, space).to_numpy(dtype="float64")
    row_reference, times = space_reference(base, segment, space), base.time_values(segment)
    count = sum(len(u) for _, u in adbench_rows(rows, plan, matrix, times=times, space=space))
    if not count:
        return Realization(pd.DataFrame(), rows.iloc[0:0], rows.iloc[0:0],
                           log={"droppedEvents": {e: "no_row_in_interval" for e in plan["event_id"]}})
    need = ADBENCH_VECTOR_MARGIN * count
    pool = context.pools.get(cell.id)
    offsets = pool["offsets"] if pool else None
    if pool is not None and batch + 1 < len(offsets) and offsets[batch + 1] - offsets[batch] >= need:
        generated = pool["generated"]  # the planned batch's own slice of the cell draw
        vectors = generated["anomalies"][offsets[batch]:offsets[batch + 1]]
    else:  # top-up batch or no cell draw: its own draw, seeded by the batch
        generated = adbench_anomalies(context, reference, need, mode, _seed(context.seed, cell.id, "batch", batch),
                                      None, work)
        vectors = generated["anomalies"]
    consumed = discarded = 0
    reasons = {reason: 0 for reason in DISCARD_REASONS}

    def add_failed(error: NotEnoughVectors) -> None:
        nonlocal consumed, discarded
        consumed += error.consumed
        discarded += int(error.counts.get("vectorsDiscarded", 0))
        for reason in DISCARD_REASONS:
            reasons[reason] += int(error.counts.get(reason, 0))

    try:
        realized = place_adbench(rows, plan, matrix, vectors, space, row_reference, times)
        realized.log["vectorDraws"] = ADBENCH_VECTOR_MARGIN
    except NotEnoughVectors as error:  # more vectors discarded than the margin allows: fresh, larger draws (seeded by batch)
        add_failed(error)
        realized = None
        for factor in ADBENCH_RETRY_FACTORS:
            generated = adbench_anomalies(context, reference, factor * count, mode,
                                          _seed(context.seed, cell.id, "retry", batch, factor), None, work)
            try:
                realized = place_adbench(rows, plan, matrix, generated["anomalies"], space, row_reference, times)
                break
            except NotEnoughVectors as again:
                add_failed(again)
        if realized is None:
            raise BatchFailed(f"adbench_vectors_mostly_impossible: fewer than {count} of "
                              f"{ADBENCH_RETRY_FACTORS[-1] * count} vectors are possible rows",
                              {"vectorsConsumedAllDraws": int(consumed), "vectorsDiscardedAllDraws": int(discarded),
                               **reasons})
        realized.log["vectorDraws"] = factor
    # discard share and reasons over every draw of the batch (a failed draw is fully consumed)
    realized.log["vectorsConsumedAllDraws"] = int(consumed + realized.log["vectorsUsed"])
    realized.log["vectorsDiscardedAllDraws"] = int(discarded + realized.log["vectorsDiscarded"])
    for reason in DISCARD_REASONS:
        realized.log[reason] = int(realized.log.get(reason, 0)) + reasons[reason]
    realized.overrides = {cell.input: pd.DataFrame()}  # the patch is built for the cell's own input only
    realized.log["adbench"] = {"space": space, "mode": mode, "fitRows": generated.get("fitRows"),
                               "variant": generated.get("variant"),
                               "equivalence": (context.protocol["injection"]["adbench"].get("equivalence") or {}).get(
                                   "status", "unverified")}
    return realized


def _patch(context: BuildContext, realized: Realization) -> Patch:
    base, segment = context.base, context.segment
    if len(realized.events) and realized.log.get("serverRuleCell"):
        # 4-c path cells are judged by the server relation rules, never by the value models: no window / row units
        empty = pd.DataFrame(columns=["adapter", "process", "tick"])
        return Patch(empty, np.zeros((0, base.lookback, 4), np.float32), empty, {}, {}, {"serverRuleCell": True})
    if not len(realized.events):
        empty = pd.DataFrame(columns=["adapter", "process", "tick"])
        return Patch(empty, np.zeros((0, base.lookback, 4), np.float32), empty, {}, {}, {"empty": True})
    # generators hand back every row of every planned key; keys whose events were all dropped (nothing changed) are
    # clean and must not enter the patch (their rows would look new against the event keys' clean units)
    keys = set(zip(realized.events["adapter"], realized.events["process"]))
    def of_kept_keys(table):
        if not len(table):
            return table
        return table[_of_event_keys(table, keys, realized.events)]
    realized = Realization(realized.events, of_kept_keys(realized.rows), of_kept_keys(realized.removed),
                           realized.overrides, realized.log)
    full, clean_uids = local_rows(base, segment, realized)
    indirect = realize.indirect_rows(full, realized.removed if len(realized.removed) else full.iloc[0:0])
    window, sequences, window_removed = window_patch(base, segment, realized)
    row_tables, row_removed, info = {}, {}, {"indirectRows": int(len(indirect)),
                                            "windowPatchTicks": int(len(window)),
                                            "windowInjectedTicks": int(window["injected"].sum()) if len(window) else 0}
    overrides = dict(realized.overrides)
    recompute_a = bool(context.protocol["injection"].get("adbench", {}).get("recomputeInputA", False))
    for kind in context.inputs:
        if (realized.events["input"].notna().any() and kind not in overrides):
            if not (recompute_a and kind == "A"):
                continue  # ADBench vectors exist for one input only
            # protocol injection.adbench.recomputeInputA: input A rows recomputed from the changed rows (no vector
            # override) so the operating configuration M-운영 can score the ADBench cells too (입력 A로 다시 계산)
            local = Realization(realized.events, realized.rows, realized.removed, {})
            table, gone, detail = row_patch(base, segment, local, kind, indirect, full, clean_uids)
            row_tables[kind], row_removed[kind] = table, gone
            info[f"rows{kind}"] = {**detail, "recomputedFromChangedRows": True}
            continue
        if kind in CELL_ONLY_INPUTS and not (realized.events["input"].astype("object") == kind).any():
            continue  # Bx is the Feature Mismatch main cell's input only: no Bx rows for other cells
        local = Realization(realized.events, realized.rows, realized.removed, {"_": overrides[kind]} if kind in overrides else {})
        table, gone, detail = row_patch(base, segment, local, kind, indirect, full, clean_uids)
        row_tables[kind], row_removed[kind] = table, gone
        info[f"rows{kind}"] = detail
    return Patch(window, sequences, window_removed, row_tables, row_removed, info)


def _of_event_keys(table: pd.DataFrame, keys: set, event_table: pd.DataFrame) -> np.ndarray:
    """Rows of the event keys, plus partner rows (transaction unit) of the kept events."""
    keep = np.fromiter(((a, p) in keys for a, p in zip(table["adapter"], table["process"])), bool, len(table))
    if "origin" in table and len(event_table):
        keep |= (table["origin"].isin((PARTNER, PATH_ORIGIN, PATH_CHANGED)).to_numpy()
                 & table["event_id"].isin(set(event_table["event_id"])).to_numpy())
    return keep


CHANGED_ROW_COLUMNS = ("uid", "adapter", "process", "startTime", "endTime", "elapsed_ms", "status", "start_bin",
                       "end_bin", "event_id", "clone_of", "changed",
                       # the fixed-rule baselines judge the rows after injection (`fixed_rules`): the hard rules read the
                       # counts, the transaction-failure rule and the p95 scope read the IDs
                       "transactionId", "processHubId", "totalCount", "successCount", "errorCount",
                       # 4-c path cells: the server relation rules read the step chain and the channel
                       "processId", "adapterType", "channelId", "dependProcessId", "origin")


def _save(directory: Path, event_table: pd.DataFrame, patch: Patch, realized: Realization | None = None) -> None:
    directory.mkdir(parents=True, exist_ok=True)
    if realized is not None and len(event_table):  # validity inputs (validity.py)
        keys = set(zip(event_table["adapter"], event_table["process"]))
        changed = realized.rows[realized.rows["event_id"].notna()] if "event_id" in realized.rows else realized.rows.iloc[0:0]
        if len(changed):
            changed = changed[_of_event_keys(changed, keys, event_table)]
        changed[[c for c in CHANGED_ROW_COLUMNS if c in changed.columns]].to_parquet(directory / "changed_rows.parquet",
                                                                                     index=False)
        removed = realized.removed["uid"].to_numpy(dtype=np.int64) if len(realized.removed) else np.zeros(0, np.int64)
        np.save(directory / "removed_uids.npy", removed)
        if realized.bins is not None:
            realized.bins.to_parquet(directory / "event_bins.parquet", index=False)
        if realized.landing is not None:
            realized.landing.to_parquet(directory / "landing_bins.parquet", index=False)
    event_table.to_parquet(directory / "events.parquet", index=False)
    patch.window.to_parquet(directory / "window.parquet", index=False)
    np.save(directory / "sequences.npy", patch.sequences)
    patch.window_removed.to_parquet(directory / "window_removed.parquet", index=False)
    for kind, table in patch.rows.items():
        table.rename_axis("uid").reset_index().to_parquet(directory / f"rows_{kind}.parquet", index=False)
        np.save(directory / f"rows_{kind}_removed.npy", patch.rows_removed[kind])


@dataclass
class Batch:
    id: str
    cell: str
    events: pd.DataFrame
    window: pd.DataFrame
    sequences: np.ndarray
    window_removed: pd.DataFrame
    rows: dict[str, pd.DataFrame]
    rows_removed: dict[str, np.ndarray]
    folder: Path | None = None  # the batch folder (changed_rows.parquet / removed_uids.npy: `fixed_rules`)

    def changed_rows(self) -> tuple[pd.DataFrame, np.ndarray] | None:
        """(rows the injection changed or added, removed uids), or None when the batch kept no row record."""
        if self.folder is None or not (self.folder / "changed_rows.parquet").exists():
            return None
        removed = self.folder / "removed_uids.npy"
        return (pd.read_parquet(self.folder / "changed_rows.parquet"),
                np.load(removed) if removed.exists() else np.zeros(0, np.int64))


def load_batches(directory: Path) -> list[Batch]:
    manifest = json.loads((directory / "manifest.json").read_text(encoding="utf-8"))
    out = []
    for batch_id, entry in sorted(manifest["batches"].items()):
        folder = directory / batch_id
        if entry.get("status") != "ok" or not (folder / "events.parquet").exists():
            continue
        rows, removed = {}, {}
        for path in folder.glob("rows_*.parquet"):
            kind = path.stem.split("_")[1]
            rows[kind] = pd.read_parquet(path).set_index("uid")
            removed[kind] = np.load(folder / f"rows_{kind}_removed.npy")
        out.append(Batch(batch_id, entry["cell"], pd.read_parquet(folder / "events.parquet"),
                         pd.read_parquet(folder / "window.parquet"), np.load(folder / "sequences.npy"),
                         pd.read_parquet(folder / "window_removed.parquet"), rows, removed, folder))
    return out
