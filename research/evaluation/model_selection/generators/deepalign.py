"""Process-mining case anomalies of DeepAlign / BINet (Nolle et al.), for sub-type 4-c path mismatch.

Source (definitions and published parameters only): GitHub tnolle/deepalign, commit
6ecbd641fc825e67ad86afe1b4e28d14b2840512, file `deepalign/generation/anomaly.py` (22,525 bytes, sha256
224c072f6f1e4925056ce1cf2aebbee32d228d4e1dbbcddf459db81e498b088a), classes `ReworkAnomaly`, `InsertAnomaly`,
`AttributeAnomaly` (method `apply_to_case`) and `Anomaly.generate_random_event`; `CategoricalAttributeGenerator.
random_value` of `deepalign/generation/attribute_generator.py` (sha256
304aeb340913076ef9925453fefae2d0eacb57043d65e944d966d244f2f0b651). Published parameters: notebook
`notebooks/2. Dataset Generation.ipynb` (ReworkAnomaly(max_distance=5, max_sequence_size=3), InsertAnomaly(max_inserts=2),
AttributeAnomaly(max_events=3, max_attributes=2), SkipSequenceAnomaly(max_sequence_size=2), EarlyAnomaly /
LateAnomaly(max_distance=5, max_sequence_size=2), anomaly_p = 0.1 .. 0.9). The same anomaly set is BINet's
(tnolle/binet).

Licence: the upstream code is GPL-3.0. No upstream code is copied here: this module is written from the definitions
(what each anomaly does to a case and the order of its random draws, so that a seeded draw gives the same case); the
equivalence test runs the upstream file read from a local download (tests/test_deepalign.py, DEEPALIGN_UPSTREAM_DIR).

A case is a list of events; an event is a dict {"name": activity, "attributes": {name: value}, "source": index of the
original event or None for a new one}. `rs` is a numpy RandomState: upstream draws from the global numpy state with
the same calls (randint, choice), so a RandomState seeded like the global state gives the same results.

Applicability (upstream guards, `apply_to_case` returns the case unchanged as normal below these lengths):
SkipSequence, Early, Late, Replace, SkipAndInsert need at least 3 events, Skip at least 5, Rework and Insert at least 2,
Attribute at least 1 (`MIN_EVENTS`).
"""
from __future__ import annotations

from typing import Mapping, Sequence

import numpy as np

# published parameters (notebook "2. Dataset Generation")
REWORK = {"max_sequence_size": 3, "max_distance": 5}
INSERT = {"max_inserts": 2}
ATTRIBUTE = {"max_events": 3, "max_attributes": 2}
ANOMALY_P_GRID = tuple(round(float(x), 1) for x in np.arange(0.1, 1.0, 0.1))  # anomaly_p = np.arange(0.1, 1.0, 0.1)

# upstream length guards: the smallest case each anomaly changes (below it apply_to_case labels the case normal)
MIN_EVENTS = {"SkipSequence": 3, "Early": 3, "Late": 3, "Replace": 3, "SkipAndInsert": 3, "Skip": 5, "Rework": 2,
              "Insert": 2, "Attribute": 1}


def _clone(event: Mapping) -> dict:
    return {"name": event["name"], "attributes": dict(event["attributes"]), "source": event.get("source")}


def rework(case: Sequence[Mapping], rs: np.random.RandomState, *, max_sequence_size: int = REWORK["max_sequence_size"],
           max_distance: int = REWORK["max_distance"]) -> tuple[list[dict], dict | None]:
    """ReworkAnomaly.apply_to_case: a sequence of `size` events (2 .. max_sequence_size) starting at `start` is copied
    and put back `distance` events (0 .. max_distance) after its end. Returns (events, label); label None = normal."""
    events = [_clone(e) for e in case]
    if len(events) <= 1:
        return events, None
    size = rs.randint(2, min(len(events), max_sequence_size) + 1)
    start = rs.randint(0, len(events) - size + 1)
    distance = rs.randint(0, min(len(events) - (start + size), max_distance) + 1)
    dupes = [{**_clone(e), "copy_of": start + i} for i, e in enumerate(events[start:start + size])]
    at = start + size + distance
    return events[:at] + dupes + events[at:], {"anomaly": "Rework", "size": int(size), "start": int(at)}


def random_event(rs: np.random.RandomState, activities: int, attributes: Sequence[tuple[str, int]]) -> dict:
    """Anomaly.generate_random_event: activity 'Random activity k' (k in 1 .. activities - 1) and, per event attribute
    (name, number of its values), 'Random <name> j' (j in 1 .. values - 1)."""
    name = f"Random activity {rs.randint(1, activities)}"
    values = {attr: f"Random {attr} {rs.randint(1, count)}" for attr, count in attributes}
    return {"name": name, "attributes": values, "source": None}


def insert(case: Sequence[Mapping], rs: np.random.RandomState, *, activities: int,
           attributes: Sequence[tuple[str, int]], max_inserts: int = INSERT["max_inserts"]) -> tuple[list[dict], dict | None]:
    """InsertAnomaly.apply_to_case: 1 .. min(len // 2, max_inserts) random events put at distinct places before the last
    event (places drawn without replacement, then shifted by the events already put in)."""
    events = [_clone(e) for e in case]
    if len(events) < 2:
        return events, None
    count = rs.randint(1, min(int(len(events) / 2), max_inserts) + 1)
    places = sorted(rs.choice(range(len(events) - 1), count, replace=False))
    places = np.asarray(places) + np.arange(len(places))
    for place in places:
        events = events[:place] + [random_event(rs, activities, attributes)] + events[place:]
    return events, {"anomaly": "Insert", "indices": [int(p) for p in places]}


def attribute(case: Sequence[Mapping], rs: np.random.RandomState, *, attributes: Sequence[tuple[str, Sequence[str]]],
              max_events: int = ATTRIBUTE["max_events"], max_attributes: int = ATTRIBUTE["max_attributes"],
              p: Mapping[str, Sequence[float] | None] | None = None) -> tuple[list[dict], dict]:
    """AttributeAnomaly.apply_to_case: 1 .. min(len, max_events) events (without replacement, in order); per event
    1 .. min(len(attributes), max_attributes) of its attributes (sorted draw without replacement) take
    `random_value()` = a draw from that attribute's values (sorted, probabilities `p`, None = uniform). The new value
    may equal the old one (upstream labels the case anomalous all the same). `attributes`: (name, values).
    Upstream's other method, `AttributeAnomaly.apply_to_path` (the one its own log generator uses on likelihood-graph
    walks), draws only values that do not usually follow the activity, so the value always changes; it needs the
    generator's graph, so the case method is the one that applies to given transactions."""
    events = [_clone(e) for e in case]
    names = [name for name, _ in attributes]
    values_of = {name: sorted(str(v) for v in values) for name, values in attributes}
    p = dict(p or {})
    count = rs.randint(1, min(len(events), max_events) + 1)
    chosen = sorted(rs.choice(range(len(events)), count, replace=False))
    index, original, affected = [], [], []
    for event_index in chosen:
        m = rs.randint(1, min(len(attributes), max_attributes) + 1)
        available = [a for a in events[event_index]["attributes"].keys() if a in names]
        if len(available) == 0 or m > len(available):
            continue
        keys = sorted(rs.choice(available, m, replace=False))
        for key in keys:
            index.append(int(event_index))
            original.append(events[event_index]["attributes"][key])
            affected.append(str(key))
            events[event_index]["attributes"][key] = str(rs.choice(values_of[key], p=p.get(key)))
    return events, {"anomaly": "Attribute", "index": index, "attribute": affected, "original": original}


KINDS = {"path_rework": "Rework", "path_insert": "Insert", "path_attribute_channel": "Attribute"}
