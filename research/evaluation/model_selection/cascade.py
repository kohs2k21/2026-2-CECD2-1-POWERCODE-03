"""Stage 2 cascade cell (research only, installed by `variation_run --cascade`; protocol.json is not changed).

`gutentag/cascade_creep_drop/medium`: on one key, the 3-a cell `drift_mean_creep` (GutenTAG mean + creeping on the
elapsed p95 series, 60 minutes) runs first, and the 2-b cell `sharp_drop_platform` (GutenTAG platform on arrivals,
10 minutes) follows right after it (from minute 60). Both parts are the existing generators with the same point, so
nothing new is invented about either shape; only their order in time is new. The event is one event of 70 minutes;
the drop start is `start_bin + CREEP_MINUTES` (recorded per event, column `drop_start_bin`).

What `install` changes, in this process only:
- generators.gutentag: TYPES / WINDOW_TYPES get the cascade type; `make_window_event` builds it from the two parts
- the protocol dict handed out by `_paths.load_protocol` (and the injection module's cached copy): one catalog entry
  (role "main", sub-type "cascade", point medium) and the cascade type in transactionUnit.types (the drop removes
  whole transactions like the 2-b cell). The protocol hash of results (`run_eval.provenance_sha`) reads the file and
  stays the file's hash; the cascade runs live in their own folders
"""
from __future__ import annotations

import copy

from . import _paths, injection
from .generators import gutentag

CASCADE_TYPE = "cascade_creep_drop"
CREEP, DROP = "drift_mean_creep", "sharp_drop_platform"
CREEP_MINUTES = int(gutentag.TYPES[CREEP]["length"])
LENGTH = CREEP_MINUTES + int(gutentag.TYPES[DROP]["length"])
CELL_ID = f"gutentag/{CASCADE_TYPE}/medium"


def make_cascade_event(series, plan, basis, elapsed_mode="sigma", record=None, *, _make=None):
    make = _make or gutentag.make_window_event
    first, first_target = make(series, {**plan, "type": CREEP}, basis, elapsed_mode, record)
    second, second_target = make(series, {**plan, "type": DROP, "start_bin": int(plan["start_bin"]) + CREEP_MINUTES},
                                 basis, elapsed_mode, record)
    target = first_target.set_index("bin").combine_first(second_target.set_index("bin")).reset_index()
    target["event_id"] = plan["event_id"]
    target = target[["event_id", "bin", *[c for c in first_target.columns if c not in ("event_id", "bin")]]]
    event = {**first, "type": CASCADE_TYPE, "columns": "elapsed_p95+arrivals",
             "changed": bool(first["changed"] and second["changed"]),
             "end_bin": int(second["end_bin"]), "drop_start_bin": int(plan["start_bin"]) + CREEP_MINUTES,
             "g7_target_arrivals": second["g7_target_arrivals"], "target_multiple": second["target_multiple"],
             "zero_minute_share": second["zero_minute_share"], "capped_minutes": second["capped_minutes"],
             "note": f"creep:{first['note']}|drop:{second['note']}"}
    return event, target


def patched_protocol(protocol: dict) -> dict:
    out = copy.deepcopy(protocol)
    cells = out["injection"]["cells"]
    if not any(e["type"] == CASCADE_TYPE for e in cells):
        creep = next(e for e in cells if e["generator"] == "gutentag" and e["type"] == CREEP)
        cells.append({**{k: v for k, v in creep.items() if k not in ("roleChange",)}, "type": CASCADE_TYPE,
                      "userType": "cascade", "subType": "cascade", "role": "main", "points": ["medium"],
                      "causeCard": CREEP, "note": "stage 2 research cell: 3-a creep then 2-b drop (cascade.py)"})
    rule = out["injection"].setdefault("transactionUnit", {})
    rule["types"] = sorted(set(rule.get("types", [])) | {CASCADE_TYPE})
    return out


def install() -> None:
    if CASCADE_TYPE in gutentag.TYPES:
        return
    gutentag.TYPES[CASCADE_TYPE] = {"kind": "mean+platform", "channel": "elapsed_p95+arrivals", "frame": "window",
                                    "length": LENGTH}
    gutentag.WINDOW_TYPES = frozenset(gutentag.WINDOW_TYPES | {CASCADE_TYPE})
    original_make = gutentag.make_window_event

    def make_window_event(series, plan, basis, elapsed_mode="sigma", record=None):
        if plan["type"] == CASCADE_TYPE:
            return make_cascade_event(series, plan, basis, elapsed_mode, record, _make=original_make)
        return original_make(series, plan, basis, elapsed_mode, record)

    gutentag.make_window_event = make_window_event
    original_load = _paths.load_protocol

    def load_protocol(path=None):
        return patched_protocol(original_load(path))

    _paths.load_protocol = load_protocol
    injection._PROTOCOL.pop("protocol", None)
