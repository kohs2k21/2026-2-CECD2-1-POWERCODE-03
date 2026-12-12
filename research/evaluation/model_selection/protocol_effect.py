"""Protocol / relation side effect of an injection (protocol validity.protocolSideEffect): a REPORT value, never a pass
condition, a status or a cell choice.

Question: when a generator moves a row's processing time or gap (ADBench, Feature Mismatch, Spike clones, Zero-Drop
removals), does it break the order, the required steps or the protocol path of the transaction the row belongs to?

- Rules are mined from the TRAINING segment, the way the server Trainer would see that period (closest method, see
  `DIFFERENCES`): precedes (successor step -> its predecessor step, per adapter type), required_step (steps present in
  every transaction of an interface) with the Trainer's own `candidate_status` thresholds, and the observed protocol
  paths per interface from the server's `build_routes` (at most `MAX_STORED_PATHS`, the most frequent).
- Judging calls the server detector functions as they are: `relation_rules.judge_relations` (precedes, required_step),
  `protocol_rules.judge_protocol` (path unmatched / route not built) on `relation_inputs.RelationInputs` built from the
  rows, in the final state (transaction row arrived). Message handoff is not judged: the injection never changes MESSAGE
  rows and the evaluation does not read the MESSAGE table (recorded as not measured).
- Time order is counted beside the server rules, because the server's precedes rule reads DEPEND_PROCESS_ID and the
  predecessor row's presence, not the times: per (predecessor, successor) pair of a transaction — successor START before
  the predecessor END (`startBeforePredecessorEnd`, the predecessor gap below 0), successor END before the predecessor
  END (`endBeforePredecessorEnd`) and successor START before the predecessor START (`startOrderSwapped`).
- A unit = one transaction in one batch (each batch is its own injection). Before = its clean rows, after = clean rows
  with that batch's changed rows replaced and removed rows dropped. A clone (Spike row copy) becomes its own
  transaction (`clone:` ID) that did not exist before: its after-flags are counted under source `clone`. For the
  transaction-unit cells (protocol injection.transactionUnit) the clone transaction holds a copy of every step of its
  source transaction, and a removed transaction has no rows after (nothing to flag).
- At most `maxUnitsPerCell` units per cell are judged (seeded sample); the touched total is recorded.
Aggregate numbers only: no row, key, transaction ID or date leaves this module.
"""
from __future__ import annotations

import datetime as dt
from dataclasses import dataclass, field
from typing import Mapping, Sequence

import numpy as np
import pandas as pd

from . import _paths

_paths.ensure()
from detector.protocol_rules import MAX_STORED_PATHS, PATH_UNMATCHED_CODE, build_routes, judge_protocol, \
    read_protocol_rules  # noqa: E402
from detector.relation_inputs import PROCESS_LIMIT, RelationInputs  # noqa: E402
from detector.relation_rules import PRECEDES, REQUIRED_STEP, judge_relations, read_relation_rules  # noqa: E402
from trainer.relation_candidates import candidate_status  # noqa: E402

SEED = 7
SEVERITY = "warning"
SERVER_KINDS = ("precedes", "requiredStep", "protocolPath", "protocolRouteNotBuilt")
RULE_KINDS = ("precedes", "requiredStep", "protocolPath")  # a rule fires (protocolRouteNotBuilt is a hold, not_ready)
TIME_KINDS = ("startBeforePredecessorEnd", "endBeforePredecessorEnd", "startOrderSwapped")
KINDS = SERVER_KINDS + TIME_KINDS
SOURCES = ("changed", "removed", "clone")
DIFFERENCES = (
    "rules are mined here from the training rows with the Trainer's thresholds (candidate_status), not taken from a "
    "stored rule set; precedes candidates are counted per (successor step, adapter type) over the whole training "
    "segment, not per interface",
    "protocol paths: every observed path of the interface (rare paths included), the most frequent MAX_STORED_PATHS kept",
    "DEPEND_PROCESS_ID empty in the loaded rows is passed as NONE (start step): the loader maps the null words to empty",
    "one row per (transaction, step) and retry count 0 are assumed (each row is its own execution, revision 1)",
    "message handoff not judged (MESSAGE rows unchanged by the injection and not read)",
    "a transaction with more PROCESS rows than relation_inputs.PROCESS_LIMIT is cut to the first PROCESS_LIMIT rows "
    "(start-time order) with processes_truncated, as the server reads it; counted in truncatedUnits",
)


@dataclass
class Rules:
    relation: tuple
    protocol: tuple
    interface_of: dict  # transaction ID -> interface ID (empty without a TRANSACTION file)
    info: dict = field(default_factory=dict)


# ---------------------------------------------------------------- rows

def _text(value) -> str | None:
    if value is None or (isinstance(value, float) and np.isnan(value)) or value is pd.NA:
        return None
    text = str(value)
    return text if text else None


def _raw_time(value) -> str | None:
    if value is None or pd.isna(value):
        return None
    return pd.Timestamp(value).strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]


def tx_rows(rows: pd.DataFrame) -> pd.DataFrame:
    """The columns the judgement reads, as plain objects: uid, tx, pid, dep (NONE for an empty predecessor), channel,
    adapter, start, end."""
    dep = rows["dependProcessId"].astype("object") if "dependProcessId" in rows else pd.Series(None, index=rows.index)
    return pd.DataFrame({"uid": rows["uid"].to_numpy(dtype=np.int64),
                         "tx": rows["transactionId"].astype("object").to_numpy(),
                         "pid": rows["process"].astype("object").to_numpy(),
                         "dep": [_text(v) or "NONE" for v in dep],
                         "channel": rows["channelId"].astype("object").to_numpy() if "channelId" in rows else None,
                         "adapter": rows["adapter"].astype("object").to_numpy(),
                         "start": pd.to_datetime(rows["startTime"]).to_numpy(),
                         "end": pd.to_datetime(rows["endTime"]).to_numpy()}, index=rows.index)


def _process_dicts(table: pd.DataFrame) -> list[dict]:
    out = []
    for row in table.itertuples(index=False):
        obs = f"r{row.uid}"
        out.append({"observationId": obs, "executionId": obs, "revisionNo": "1", "transactionId": _text(row.tx),
                    "transactionObservationId": None, "processId": _text(row.pid), "dependsOn": row.dep,
                    "status": None, "responseCode": None, "totalCount": None, "retryCount": "0",
                    "channelId": _text(row.channel), "adapterType": _text(row.adapter), "focus": False,
                    "startTimeRaw": _raw_time(row.start), "endTimeRaw": _raw_time(row.end)})
    out.sort(key=lambda r: (r["startTimeRaw"] is None, r["startTimeRaw"] or "", r["processId"] or "", r["observationId"]))
    return out


# ---------------------------------------------------------------- mining (training segment)

SEP_FIELD, SEP_ROW = "\x1f", "\x1e"


def _signatures(t: pd.DataFrame) -> pd.Series:
    """tx -> structure signature (sorted 'step|predecessor|channel' texts): `build_routes` reads nothing else, so it runs
    once per distinct signature instead of once per transaction."""
    key = (t["pid"].astype(str) + SEP_FIELD + t["dep"].astype(str) + SEP_FIELD
           + t["channel"].map(lambda v: _text(v) or "").astype(str))
    frame = pd.DataFrame({"tx": t["tx"].to_numpy(), "key": key.to_numpy()}).sort_values(["tx", "key"])
    return frame.groupby("tx", sort=False)["key"].agg(SEP_ROW.join)


def mine_rules(train: pd.DataFrame, interface_of: Mapping | None = None) -> Rules:
    """Rules of the training rows (`tx_rows` format). `interface_of`: transaction ID -> interface ID; without it only
    precedes is mined (required_step and protocol paths need the interface)."""
    interface_of = dict(interface_of or {})
    t = train[train["tx"].notna().to_numpy() & train["pid"].notna().to_numpy()]
    present = set(zip(t["tx"], t["pid"]))
    has_pred = np.fromiter(((tx, dep) in present for tx, dep in zip(t["tx"], t["dep"])), bool, len(t))
    applicable = t.groupby(["pid", "adapter"]).size()
    satisfied = t[has_pred & (t["dep"] != "NONE").to_numpy()].groupby(["pid", "adapter", "dep"]).size()
    items, n = [], 0
    for (pid, adapter, dep), count in satisfied.items():
        if dep == pid or candidate_status(int(applicable[(pid, adapter)]), int(count)) != "candidate":
            continue
        items.append({"id": f"hard:rel-{n:08x}", "kind": PRECEDES, "enabled": True, "severity": SEVERITY,
                      "from": {"processId": dep}, "to": {"processId": pid}, "scope": {"adapterType": adapter}})
        n += 1
    precedes_n = n
    protocol_items, paths_info = [], {"interfaces": 0, "pathsObserved": 0, "pathsKept": 0, "routeNotBuiltTx": 0}
    required_n = 0
    if interface_of:
        iface = t["tx"].map(interface_of)
        t = t.assign(iface=iface.to_numpy())
        t = t[t["iface"].notna().to_numpy()]
        tx_per_iface = t.groupby("iface")["tx"].nunique()
        steps = t.groupby(["iface", "pid"])["tx"].nunique()
        for (interface, pid), count in steps.items():
            if candidate_status(int(tx_per_iface[interface]), int(count)) == "candidate":
                items.append({"id": f"hard:rel-{n:08x}", "kind": REQUIRED_STEP, "enabled": True, "severity": SEVERITY,
                              "from": {"processId": pid}, "scope": {"interfaceId": interface}})
                n += 1
                required_n += 1
        signatures = _signatures(t)
        sig_iface = pd.DataFrame({"sig": signatures.to_numpy(), "iface": [interface_of[tx] for tx in signatures.index]})
        counts = sig_iface.groupby(["iface", "sig"]).size()
        per_iface: dict = {}
        for (interface, sig), count in counts.items():
            processes = [{"processId": p, "dependsOn": d, "channelId": c or None, "retryCount": "0",
                          "observationId": str(i)}
                         for i, (p, d, c) in enumerate(part.split(SEP_FIELD) for part in sig.split(SEP_ROW))]
            reason, routes = build_routes(processes, False)
            if reason is not None:
                paths_info["routeNotBuiltTx"] += int(count)
                continue
            bucket = per_iface.setdefault(interface, {})
            for route in routes:
                bucket[route.channels] = bucket.get(route.channels, 0) + int(count)
        for k, (interface, bucket) in enumerate(sorted(per_iface.items())):
            ranked = sorted(bucket.items(), key=lambda item: (-item[1], item[0]))[:MAX_STORED_PATHS]
            paths_info["interfaces"] += 1
            paths_info["pathsObserved"] += len(bucket)
            paths_info["pathsKept"] += len(ranked)
            protocol_items.append({"id": f"hard:proto-{k:08x}", "interfaceId": interface, "enabled": True,
                                   "severity": SEVERITY, "paths": [{"channels": list(ch)} for ch, _ in ranked]})
    info = {"trainRows": int(len(train)), "precedesRules": precedes_n, "requiredStepRules": required_n,
            "protocolInterfaces": paths_info["interfaces"], "protocolPathsObserved": paths_info["pathsObserved"],
            "protocolPathsKept": paths_info["pathsKept"], "trainTxRouteNotBuilt": paths_info["routeNotBuiltTx"],
            "interfaceKnown": bool(interface_of)}
    return Rules(read_relation_rules(items), read_protocol_rules(protocol_items), interface_of, info)


# ---------------------------------------------------------------- judging one transaction

def time_flags(table: pd.DataFrame) -> dict[str, bool]:
    """Time order of (predecessor, successor) pairs inside one transaction (rows in `tx_rows` format)."""
    flags = dict.fromkeys(TIME_KINDS, False)
    by_pid = {}
    for row in table.itertuples(index=False):
        by_pid.setdefault(row.pid, []).append(row)
    for row in table.itertuples(index=False):
        for pred in by_pid.get(row.dep, ()) if row.dep != "NONE" else ():
            if pd.isna(row.start) or pd.isna(pred.end):
                continue
            flags["startBeforePredecessorEnd"] |= bool(row.start < pred.end)
            flags["endBeforePredecessorEnd"] |= bool(not pd.isna(row.end) and row.end < pred.end)
            flags["startOrderSwapped"] |= bool(not pd.isna(pred.start) and row.start < pred.start)
    return flags


def server_flags(table: pd.DataFrame, interface: str | None, rules: Rules) -> dict[str, bool]:
    """Server rule results of one transaction in its final state (transaction row arrived), every row as the judged
    observation in turn: any precedes / required_step hit, protocol path unmatched, protocol route not built (held)."""
    flags = dict.fromkeys(SERVER_KINDS, False)
    processes = _process_dicts(table)
    if not processes:
        return flags
    truncated = len(processes) > PROCESS_LIMIT  # the server reads at most PROCESS_LIMIT rows (relation_inputs)
    processes = processes[:PROCESS_LIMIT]
    tx = processes[0]["transactionId"]
    transaction = {"observationId": "T", "revisionNo": "1", "retryCount": "0", "transactionId": tx,
                   "interfaceId": interface, "channelId": None, "endChannelId": None, "status": None,
                   "responseCode": None}
    for index, focus in enumerate(processes):
        rows = tuple({**row, "focus": i == index} for i, row in enumerate(processes))
        inputs = RelationInputs(read_at=dt.datetime(2000, 1, 1, tzinfo=dt.timezone.utc), source_id="research",
                                focus_observation_id=focus["observationId"], focus_transaction_id=tx,
                                transaction_executions=1, transaction=transaction, transaction_ambiguous=False,
                                transaction_confirmed=True, processes=rows, messages=(), processes_truncated=truncated,
                                messages_truncated=False, common_interface_id=interface)
        raw = {"process_id": focus["processId"], "depend_process_id": focus["dependsOn"],
               "adapter_type": focus["adapterType"]}
        if rules.relation:
            methods, _ = judge_relations(rules.relation, inputs, raw)
            for rule_id, result in methods:
                if result["anomalous"] is True:
                    kind = "precedes" if result["code"] == "REL_PRECEDES" else \
                        "requiredStep" if result["code"] == "REL_REQUIRED_STEP" else None
                    if kind:
                        flags[kind] = True
        if rules.protocol and interface is not None:
            outcome = judge_protocol(rules.protocol, None, inputs, rule_set_revision=0)
            for _, result in outcome.methods:
                if result["anomalous"] is True and result["code"] == PATH_UNMATCHED_CODE:
                    flags["protocolPath"] = True
                elif result["status"] == "not_ready":
                    flags["protocolRouteNotBuilt"] = True
    return flags


def judge(table: pd.DataFrame, interface: str | None, rules: Rules) -> dict[str, bool]:
    return {**server_flags(table, interface, rules), **time_flags(table)}


# ---------------------------------------------------------------- one cell

def units_of(changed: pd.DataFrame, removed: pd.DataFrame, clean: pd.DataFrame) -> pd.DataFrame:
    """(batch, tx, source) units touched by a cell. `changed`: changed / cloned rows with `batch`; `removed`: uid +
    batch; `clean`: the segment's rows in `tx_rows` format indexed by uid."""
    parts = []
    if len(changed):
        path = _path_added(changed)
        clone = (changed["clone_of"].notna().to_numpy() if "clone_of" in changed else np.zeros(len(changed), bool)) & ~path
        moved = changed[~clone & ~path]
        if len(moved):
            tx = clean["tx"].reindex(moved["uid"].to_numpy()).to_numpy()
            parts.append(pd.DataFrame({"batch": moved["batch"].to_numpy(), "tx": tx, "source": "changed"}))
        added = changed[path]
        if len(added):  # a 4-c row added inside its own transaction: the transaction is changed, not a new one
            parts.append(pd.DataFrame({"batch": added["batch"].to_numpy(),
                                       "tx": added["transactionId"].astype("object").to_numpy(), "source": "changed"}))
        clones = changed[clone]
        if len(clones):
            parts.append(pd.DataFrame({"batch": clones["batch"].to_numpy(), "tx": clones["transactionId"].astype("object").to_numpy(),
                                       "source": "clone"}))
    if len(removed):
        tx = clean["tx"].reindex(removed["uid"].to_numpy()).to_numpy()
        parts.append(pd.DataFrame({"batch": removed["batch"].to_numpy(), "tx": tx, "source": "removed"}))
    if not parts:
        return pd.DataFrame(columns=["batch", "tx", "source"])
    units = pd.concat(parts, ignore_index=True)
    units = units[units["tx"].notna().to_numpy()]
    # one unit per (batch, tx): a transaction both changed and with a removed row is counted as removed
    order = units["source"].map({"removed": 0, "clone": 1, "changed": 2})
    return units.assign(_o=order.to_numpy()).sort_values(["batch", "tx", "_o"]).drop_duplicates(["batch", "tx"]) \
        .drop(columns="_o").reset_index(drop=True)


PATH_ORIGIN = "path"  # injection.PATH_ORIGIN: a row a 4-c path anomaly added to its transaction


def _path_added(changed: pd.DataFrame) -> np.ndarray:
    return (changed["origin"].astype("object") == PATH_ORIGIN).to_numpy() if "origin" in changed \
        else np.zeros(len(changed), bool)


def after_rows(before: pd.DataFrame, mine: pd.DataFrame, tx, gone: set) -> pd.DataFrame:
    """One transaction after a batch (`tx_rows` format): its clean rows (`before`) without the removed ones, the changed
    rows' times (and, for 4-c path cells, CHANNEL_ID and DEPEND_PROCESS_ID) put in, and the rows a 4-c anomaly added to
    it appended. `mine`: the batch's changed rows."""
    after = before[~before["uid"].isin(gone).to_numpy()].copy()
    if not len(mine):
        return after
    path = _path_added(mine)
    clone = mine["clone_of"].notna().to_numpy() if "clone_of" in mine else np.zeros(len(mine), bool)
    moved = mine[mine["uid"].isin(after["uid"]).to_numpy() & ~clone & ~path]
    if len(moved):
        new = moved.set_index("uid")
        position = after["uid"].to_numpy()
        hit = np.isin(position, new.index.to_numpy())
        after.loc[hit, "start"] = pd.to_datetime(new.loc[position[hit], "startTime"]).to_numpy()
        after.loc[hit, "end"] = pd.to_datetime(new.loc[position[hit], "endTime"]).to_numpy()
        if "channelId" in new:
            after.loc[hit, "channel"] = new.loc[position[hit], "channelId"].astype("object").to_numpy()
        if "dependProcessId" in new:
            after.loc[hit, "dep"] = [_text(v) or "NONE" for v in new.loc[position[hit], "dependProcessId"]]
    added = mine[path & (mine["transactionId"].astype("object").to_numpy() == tx)]
    if len(added):
        table = tx_rows(added)
        table.index = table["uid"].to_numpy()
        after = pd.concat([after, table])
    return after


def cell_effect(changed: pd.DataFrame, removed: pd.DataFrame, clean: pd.DataFrame, tx_index: Mapping,
                rules: Rules, *, max_units: int, seed: int = SEED) -> dict:
    """The `protocolSideEffect` block of one cell. `tx_index`: tx -> clean uids of that transaction."""
    units = units_of(changed, removed, clean)
    touched = int(len(units))
    by_source_touched = units["source"].value_counts().to_dict() if touched else {}
    if touched > max_units:
        units = units.iloc[np.sort(np.random.default_rng(seed).choice(touched, max_units, replace=False))]
    counts = {source: {"units": 0, "before": dict.fromkeys(KINDS, 0), "after": dict.fromkeys(KINDS, 0),
                       "new": dict.fromkeys(KINDS, 0), "unitsWithNew": 0, "unitsWithNewServer": 0,
                       "unitsWithNewRule": 0} for source in SOURCES}
    changed_by_batch = {b: g for b, g in changed.groupby("batch")} if len(changed) else {}
    removed_by_batch = {b: set(g["uid"].tolist()) for b, g in removed.groupby("batch")} if len(removed) else {}
    truncated_units = 0
    for unit in units.itertuples(index=False):
        mine = changed_by_batch.get(unit.batch, changed.iloc[0:0])
        if unit.source == "clone":
            rows = mine[mine["transactionId"].astype("object").to_numpy() == unit.tx]
            originals = clean.reindex(rows["clone_of"].astype("int64").to_numpy())
            after = originals.assign(uid=rows["uid"].to_numpy(), tx=unit.tx, start=pd.to_datetime(rows["startTime"]).to_numpy(),
                                     end=pd.to_datetime(rows["endTime"]).to_numpy())
            original_tx = originals["tx"].iloc[0] if len(originals) else None
            interface = rules.interface_of.get(original_tx) if original_tx is not None else None
            before_flags = dict.fromkeys(KINDS, False)  # the transaction did not exist before
        else:
            before = clean.loc[tx_index.get(unit.tx, [])]
            after = after_rows(before, mine, unit.tx, removed_by_batch.get(unit.batch, set()))
            interface = rules.interface_of.get(unit.tx)
            before_flags = judge(before, interface, rules)
        after_flags = judge(after, interface, rules)
        slot = counts[unit.source]
        slot["units"] += 1
        truncated_units += int(len(after) > PROCESS_LIMIT or (unit.source != "clone" and len(before) > PROCESS_LIMIT))
        new_any = new_server = new_rule = False
        for kind in KINDS:
            slot["before"][kind] += int(before_flags[kind])
            slot["after"][kind] += int(after_flags[kind])
            new = after_flags[kind] and not before_flags[kind]
            slot["new"][kind] += int(new)
            new_any |= new
            new_server |= new and kind in SERVER_KINDS
            new_rule |= new and kind in RULE_KINDS
        slot["unitsWithNew"] += int(new_any)
        slot["unitsWithNewServer"] += int(new_server)
        slot["unitsWithNewRule"] += int(new_rule)
    judged = sum(slot["units"] for slot in counts.values())
    with_new = sum(slot["unitsWithNew"] for slot in counts.values())
    with_new_server = sum(slot["unitsWithNewServer"] for slot in counts.values())
    for slot in counts.values():
        slot["newShare"] = (slot["unitsWithNew"] / slot["units"]) if slot["units"] else None
    return {"unitsTouched": touched, "unitsTouchedBySource": {k: int(v) for k, v in by_source_touched.items()},
            "unitsJudged": judged, "sampled": touched > max_units, "maxUnitsPerCell": int(max_units),
            "unitsWithNewViolation": with_new, "newViolationShare": (with_new / judged) if judged else None,
            "unitsWithNewServerViolation": with_new_server,
            "newServerViolationShare": (with_new_server / judged) if judged else None,
            "bySource": counts, "messageHandoff": "not_measured", "truncatedUnits": truncated_units,
            "processLimit": PROCESS_LIMIT}


def transaction_index(clean: pd.DataFrame) -> dict:
    """tx -> clean uids (index labels of `clean`)."""
    present = clean[clean["tx"].notna().to_numpy()]
    return {tx: present.index[positions] for tx, positions in present.groupby("tx", sort=False).indices.items()}


def read_interfaces(path, days: Sequence[str]) -> dict:
    """transaction ID -> interface ID of the given days from a TRANSACTION file (two columns; RESPONSE_MESSAGE never
    read)."""
    from . import data

    frame = data.read_csv(path, ("TRANSACTION_ID", "INTERFACE_ID", "START_TIME"), days=days)
    frame = frame[frame["transactionId"].notna().to_numpy() & frame["interfaceId"].notna().to_numpy()]
    return dict(zip(frame["transactionId"].astype("object"), frame["interfaceId"].astype("object")))


def definition(rules: Rules | None = None) -> dict:
    return {"role": "report value: never blocking, never a status or a cell choice", "rulesFrom": "training segment",
            "serverFunctions": ["detector.relation_rules.judge_relations", "detector.protocol_rules.judge_protocol",
                                "detector.protocol_rules.build_routes", "trainer.relation_candidates.candidate_status"],
            "kinds": {"server": list(SERVER_KINDS), "time": list(TIME_KINDS)}, "sources": list(SOURCES),
            "differencesFromServer": list(DIFFERENCES), **({"rules": rules.info} if rules else {})}


def segment_clean(rows: pd.DataFrame) -> pd.DataFrame:
    """`tx_rows` of a segment indexed by uid (the column stays)."""
    table = tx_rows(rows)
    table.index = table["uid"].to_numpy()
    return table


# ---------------------------------------------------------------- 4-c path mismatch: shape check inputs and baseline

REQUIRED_STEP_SHARE = 0.99  # protocol validity.G7.path_mismatch.requiredStepShare


def training_paths(train: pd.DataFrame, interface_of: Mapping | None = None,
                   required_share: float = REQUIRED_STEP_SHARE) -> dict:
    """Every step structure seen in the TRAINING rows (`tx_rows` format): the set of transaction signatures (sorted
    'step|predecessor|channel', every observed one, rare ones included, no top-K cut) and, with the interfaces, per
    interface the steps present in at least `required_share` of its training transactions. Independent of the server
    rule mining (`mine_rules`): no Trainer threshold, no stored-path limit."""
    t = train[train["tx"].notna().to_numpy() & train["pid"].notna().to_numpy()]
    signatures = set(_signatures(t).tolist())
    required: dict = {}
    if interface_of:
        iface = t["tx"].map(dict(interface_of))
        t = t.assign(iface=iface.to_numpy())
        t = t[t["iface"].notna().to_numpy()]
        per_iface = t.groupby("iface")["tx"].nunique()
        steps = t.groupby(["iface", "pid"])["tx"].nunique()
        for (interface, pid), count in steps.items():
            if count >= required_share * per_iface[interface]:
                required.setdefault(interface, set()).add(pid)
    return {"signatures": signatures, "required": required, "requiredShare": float(required_share),
            "trainSignatures": int(len(signatures)), "interfacesWithRequired": int(len(required))}


def path_unusual(after: pd.DataFrame, interface: str | None, paths: Mapping) -> dict:
    """Is one transaction's step structure unusual? `novel` = its signature was never seen in training; `missing` =
    a step required for its interface (training share >= requiredShare) is absent (None without the interface)."""
    if not len(after):
        return {"unusual": False, "novel": False, "missing": None}
    signature = _signatures(after.assign(tx="x")).iloc[0]
    novel = signature not in paths["signatures"]
    missing = None
    if interface is not None and interface in paths["required"]:
        missing = bool(paths["required"][interface] - set(after["pid"].astype(str)))
    return {"unusual": bool(novel or missing), "novel": bool(novel), "missing": missing}


def path_shape(changed: pd.DataFrame, removed: pd.DataFrame, clean: pd.DataFrame, tx_index: Mapping, paths: Mapping,
               interface_of: Mapping | None = None) -> pd.DataFrame:
    """Per changed transaction of a 4-c cell (batch, event, tx): the shape check (`path_unusual`) on its rows after the
    batch (`after_rows`). Every changed transaction is judged (no sample)."""
    columns = ["batch", "event_id", "tx", "unusual", "novel", "missing"]
    units = units_of(changed, removed, clean)
    if not len(units):
        return pd.DataFrame(columns=columns)
    interface_of = dict(interface_of or {})
    by_batch = {b: g for b, g in changed.groupby("batch")} if len(changed) else {}
    gone_by_batch = {b: set(g["uid"].tolist()) for b, g in removed.groupby("batch")} if len(removed) else {}
    out = []
    for unit in units.itertuples(index=False):
        mine = by_batch.get(unit.batch, changed.iloc[0:0])
        of_tx = mine[(mine["transactionId"].astype("object").to_numpy() == unit.tx)] if "transactionId" in mine else mine
        event = of_tx["event_id"].dropna().iloc[0] if len(of_tx) and of_tx["event_id"].notna().any() else None
        before = clean.loc[tx_index.get(unit.tx, [])]
        after = after_rows(before, mine, unit.tx, gone_by_batch.get(unit.batch, set()))
        out.append({"batch": unit.batch, "event_id": event, "tx": unit.tx,
                    **path_unusual(after, interface_of.get(unit.tx), paths)})
    return pd.DataFrame(out, columns=columns)


def clean_baseline(clean: pd.DataFrame, tx_index: Mapping, rules: Rules, paths: Mapping | None = None, *,
                   sample: int = 2000, seed: int = SEED) -> dict:
    """False-positive floor on the segment's CLEAN transactions (no injection): a seeded sample of `sample`
    transactions judged by the same server rules (`judge`) and, with `paths`, the 4-c shape check."""
    txs = list(tx_index)
    if not txs:
        return {"sampled": 0}
    pick = np.sort(np.random.default_rng(seed).choice(len(txs), min(sample, len(txs)), replace=False))
    counts = dict.fromkeys(KINDS, 0)
    any_server = any_rule = unusual = 0
    for i in pick:
        tx = txs[i]
        table = clean.loc[tx_index[tx]]
        interface = rules.interface_of.get(tx)
        flags = judge(table, interface, rules)
        for kind, value in flags.items():
            counts[kind] += int(value)
        any_server += int(any(flags[k] for k in SERVER_KINDS))
        any_rule += int(any(flags[k] for k in RULE_KINDS))
        if paths is not None:
            unusual += int(path_unusual(table, interface, paths)["unusual"])
    n = int(len(pick))
    return {"sampled": n, "transactions": int(len(txs)), "seed": int(seed), "byKind": counts,
            "anyServerViolation": any_server, "anyServerViolationShare": any_server / n,
            "anyRuleFired": any_rule, "anyRuleFiredShare": any_rule / n,
            **({"shapeUnusual": unusual, "shapeUnusualShare": unusual / n} if paths is not None else {})}
