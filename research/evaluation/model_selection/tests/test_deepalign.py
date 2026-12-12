"""4-c path mismatch: DeepAlign case anomalies (generators/deepalign.py), their mapping onto transactions
(injection.realize_path), the server-rule judging inputs (protocol_effect) and the 4-c checks (validity)."""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from research.evaluation.model_selection import _paths, injection, protocol_effect, validity, windows
from research.evaluation.model_selection.generators import deepalign


def _case(n=2):
    return [{"name": f"S{i}", "attributes": {"channel": f"C{i}"}, "source": i} for i in range(n)]


def test_published_parameters_and_guards():
    assert deepalign.REWORK == {"max_sequence_size": 3, "max_distance": 5}
    assert deepalign.INSERT == {"max_inserts": 2}
    assert deepalign.ATTRIBUTE == {"max_events": 3, "max_attributes": 2}
    assert deepalign.ANOMALY_P_GRID[0] == 0.1 and deepalign.ANOMALY_P_GRID[-1] == 0.9
    assert injection.PATH_ANOMALY_P == {"hard": 0.1, "medium": 0.3, "easy": 0.5}
    assert set(injection.PATH_ANOMALY_P.values()) <= set(deepalign.ANOMALY_P_GRID)
    # the anomalies this data's 2-step transactions can take (upstream length guards)
    assert {k for k, v in deepalign.MIN_EVENTS.items() if v <= 2} == {"Rework", "Insert", "Attribute"}


def test_rework_on_two_steps_repeats_both():
    events, label = deepalign.rework(_case(), np.random.RandomState(0))
    assert [e["name"] for e in events] == ["S0", "S1", "S0", "S1"]
    assert [e.get("copy_of") for e in events] == [None, None, 0, 1]
    assert label == {"anomaly": "Rework", "size": 2, "start": 2}
    assert deepalign.rework(_case(1), np.random.RandomState(0))[1] is None  # one event: normal


def test_insert_on_two_steps_puts_one_random_step_first():
    """On a 2-event case upstream draws 1 insert (min(len // 2, max_inserts) = 1) at the only place, 0."""
    events, label = deepalign.insert(_case(), np.random.RandomState(3), activities=12, attributes=[("channel", 2)])
    assert [e["source"] for e in events] == [None, 0, 1]
    assert events[0]["name"].startswith("Random activity ")
    assert events[0]["attributes"]["channel"] == "Random channel 1"  # randint(1, 2) is always 1
    assert label["indices"] == [0]


def test_attribute_may_draw_the_old_value():
    """Over many seeds on 2 channel values about 3/8 of the cases keep every channel (1 event changed half the time,
    2 events: 1/4 keep both)."""
    same = 0
    for seed in range(4000):
        events, label = deepalign.attribute(_case(), np.random.RandomState(seed), attributes=[("channel", ["C0", "C1"])])
        same += [e["attributes"]["channel"] for e in events] == ["C0", "C1"]
        assert label["attribute"] and set(label["attribute"]) == {"channel"}
    assert same / 4000 == pytest.approx(3 / 8, abs=0.03)


def _case_of(rows):
    return [{"name": str(r.process), "attributes": {"channel": str(r.channelId)}, "source": i}
            for i, r in enumerate(rows.itertuples(index=False))]


def _tx_rows(start="2025-12-28 10:00:05"):
    t0 = pd.Timestamp(start)
    rows = pd.DataFrame({
        "uid": [10, 11], "transactionId": ["T1", "T1"], "process": ["A", "B"], "processId": ["A", "B"],
        "adapter": ["x", "y"], "adapterType": ["x", "y"], "channelId": ["C0", "C1"],
        "dependProcessId": pd.Series([None, "A"], dtype="object"), "status": ["S", "S"],
        "startTime": [t0, t0 + pd.Timedelta(milliseconds=300)],
        "endTime": [t0 + pd.Timedelta(milliseconds=200), t0 + pd.Timedelta(milliseconds=700)],
        "event_id": pd.Series([None, None], dtype="object"), "clone_of": pd.Series([pd.NA, pd.NA], dtype="Int64"),
        "origin": ["original", "original"], "changed": ["", ""]})
    rows["start_bin"] = windows.epoch_minutes(rows["startTime"])
    rows["end_bin"] = windows.epoch_minutes(rows["endTime"])
    rows["elapsed_ms"] = (rows["endTime"] - rows["startTime"]).dt.total_seconds() * 1000
    return rows


def test_path_rows_rework_adds_copies_after_the_last_step():
    rows = _tx_rows()
    new_case = deepalign.rework(_case_of(rows), np.random.RandomState(0))[0]
    changed, added, next_uid = injection.path_rows(rows, new_case, -1)
    assert not len(changed) and list(added["uid"]) == [-1, -2] and next_uid == -3
    assert list(added["clone_of"]) == [10, 11] and set(added["origin"]) == {injection.PATH_ORIGIN}
    assert list(added["transactionId"]) == ["T1", "T1"]
    assert list(added["dependProcessId"]) == ["B", "A"]  # the chain follows the new order A B A B
    assert added["startTime"].iloc[0] == rows["endTime"].iloc[1]  # the block starts at the END of B
    assert added["startTime"].iloc[1] - added["startTime"].iloc[0] == pd.Timedelta(milliseconds=300)  # gap kept


def test_path_rows_insert_rewires_the_first_step_and_ends_at_its_start():
    rows = _tx_rows()
    new_case = deepalign.insert(_case_of(rows), np.random.RandomState(3), activities=12, attributes=[("channel", 2)])[0]
    changed, added, _ = injection.path_rows(rows, new_case, -1)
    assert list(changed["uid"]) == [10] and changed["dependProcessId"].iloc[0] == new_case[0]["name"]
    assert changed["changed"].iloc[0] == "dependProcessId"
    assert added["endTime"].iloc[0] == rows["startTime"].iloc[0]  # the insert ends where A starts
    assert (added["endTime"] - added["startTime"]).iloc[0] == pd.Timedelta(milliseconds=200)  # A's elapsed
    assert pd.isna(added["dependProcessId"].iloc[0]) and added["process"].iloc[0] == new_case[0]["name"]
    assert added["channelId"].iloc[0] == "Random channel 1" and added["adapter"].iloc[0] == "x"  # the next event's


def test_path_rows_attribute_changes_only_the_channel():
    rows = _tx_rows()
    new_case = _case_of(rows)
    new_case[1] = {**new_case[1], "attributes": {"channel": "C0"}}
    changed, added, _ = injection.path_rows(rows, new_case, -1)
    assert not len(added) and list(changed["uid"]) == [11] and changed["channelId"].iloc[0] == "C0"
    assert changed["changed"].iloc[0] == "channelId"
    assert not len(injection.path_rows(rows, _case_of(rows), -1)[0])  # same channels: nothing changed
    # a changed row of the OTHER step (not the event key) is kept with its event when the batch is saved
    assert changed["origin"].iloc[0] == injection.PATH_CHANGED
    events = pd.DataFrame({"event_id": ["e"], "adapter": ["x"], "process": ["A"]})
    assert injection._of_event_keys(changed.assign(event_id="e"), {("x", "A")}, events).tolist() == [True]


def test_server_rule_cells_are_kept_apart_from_value_cells():
    protocol = _paths.load_protocol()
    plain = {c.generator for c in injection.default_cells(protocol)}
    asked = [c for c in injection.default_cells(protocol, server_rule_cells=True) if c.generator == "deepalign"]
    assert "deepalign" not in plain and {c.type for c in asked} == set(deepalign.KINDS)
    entry = injection.cell_entry(asked[0], protocol)
    assert injection.claim_flags(asked[0], None, entry) == (False, "server_rule_cell")
    assert injection.Cell("deepalign", "path_rework", "hard").length == injection.FEATURE_MISMATCH_LENGTH
    insert = [e for e in protocol["injection"]["cells"] if e["type"] == "path_insert"][0]
    assert insert.get("shapeCheckByConstruction") is True  # random names: G7 1 by construction
    assert insert.get("byConstructionCounted") == "GR+serverRules"  # counted only with GR and the server rules
    rework = [e for e in protocol["injection"]["cells"] if e["type"] == "path_rework"][0]
    assert rework.get("shapeCheckByConstruction") is True and not rework.get("byConstructionCounted")
    g7 = protocol["validity"]["G7"]["path_mismatch"]
    assert (g7["minMedianShare"], g7["atLeast"], g7["minShareAtLeast"]) == (0.75, 0.5, 0.9)
    assert protocol["validity"]["GR"]["pathSubTypes"] == ["4-c"]


def _clean_tx(tx, channels=("C0", "C1"), steps=("A", "B"), start="2025-12-28 10:00:05"):
    rows = _tx_rows(start).assign(transactionId=tx, channelId=list(channels), process=list(steps),
                                  processId=list(steps))
    rows["dependProcessId"] = [None, steps[0]]
    return rows


def test_after_rows_and_path_unusual_read_channel_dependency_and_added_rows():
    train = pd.concat([_clean_tx(f"t{i}").assign(uid=[2 * i, 2 * i + 1]) for i in range(5)], ignore_index=True)
    paths = protocol_effect.training_paths(protocol_effect.tx_rows(train), {f"t{i}": "I" for i in range(5)})
    assert paths["trainSignatures"] == 1 and paths["required"] == {"I": {"A", "B"}}
    clean = protocol_effect.segment_clean(_clean_tx("T1"))
    before = clean.loc[protocol_effect.transaction_index(clean)["T1"]]
    assert not protocol_effect.path_unusual(before, "I", paths)["unusual"]
    moved = _clean_tx("T1").iloc[[1]].assign(channelId="C0", event_id="e", batch="b")
    after = protocol_effect.after_rows(before, moved, "T1", set())
    assert protocol_effect.path_unusual(after, "I", paths) == {"unusual": True, "novel": True, "missing": False}
    copies = _clean_tx("T1").assign(uid=[-1, -2], origin=injection.PATH_ORIGIN, clone_of=[10, 11], event_id="e",
                                    batch="b", dependProcessId=["B", "A"])
    after = protocol_effect.after_rows(before, copies, "T1", set())
    assert len(after) == 4 and protocol_effect.path_unusual(after, "I", paths)["novel"]
    units = protocol_effect.units_of(copies, pd.DataFrame(columns=["uid", "batch"]), clean)
    assert list(units["source"]) == ["changed"] and list(units["tx"]) == ["T1"]  # not a clone transaction


def test_g7_path_counts_applied_transactions():
    events = pd.DataFrame({"event_id": ["e1", "e2"], "tx_applied": [4, 4], "tx_changed": [4, 2]})
    shape = pd.DataFrame({"batch": "b", "event_id": ["e1"] * 4 + ["e2"] * 2, "tx": list("abcdef"),
                          "unusual": [True] * 6, "novel": [True] * 6, "missing": [False] * 6})
    data = validity.CellData(injection.Cell("deepalign", "path_attribute_channel", "hard"), {}, events, pd.DataFrame(),
                             np.zeros(0), pd.DataFrame(), pd.DataFrame(), {})
    rule = {"minMedianShare": 0.75, "atLeast": 0.5, "minShareAtLeast": 0.9}
    out = validity.check_g7_path(data, rule, shape)
    assert out["medianShare"] == pytest.approx(0.75) and out["medianShareOfChanged"] == pytest.approx(1.0)
    assert out["pass"] is True
    events.loc[1, "tx_applied"] = 8  # e2: 2 of 8 applied -> 0.25: median 0.625
    out = validity.check_g7_path(data, rule, shape)
    assert out["medianShare"] == pytest.approx(0.625) and out["pass"] is False
    assert validity.check_g7_path(data, rule, None)["pass"] is False


def test_subtype_4c_needs_g7_and_gr():
    ok = {"G7": {"applies": True, "pass": True}, "GR": {"applies": True, "pass": True}}
    assert validity._shape_checked({"subType": "4-c", "checks": ok})
    assert not validity._shape_checked({"subType": "4-c", "checks": {**ok, "GR": {"applies": True, "pass": False}}})
    assert not validity._shape_checked({"subType": "4-c", "checks": {"G7": ok["G7"]}})


def _path_cell(kind, level, *, g7=True, gr=True, detected=1.0, clean=0.0, status=None):
    passing = g7 and gr
    return {"generator": "deepalign", "type": kind, "level": level, "variant": "original", "frame": "transaction",
            "status": status or ("pass_no_observation" if passing else "validity_failed"), "pointKind": "judge",
            "modification": "structure_change", "role": "main" if kind == "path_rework" else "aux",
            "checks": {"G7": {"applies": True, "pass": g7}, "GR": {"applies": True, "pass": gr}},
            "serverRuleDetection": {"detectedShare": detected, "cleanBaseline": {"anyRuleFiredShare": clean}}}


def _path_cells(**insert):
    cells = {}
    for level in ("hard", "medium", "easy"):
        cells[f"deepalign/path_insert/{level}"] = _path_cell("path_insert", level, **insert)
        cells[f"deepalign/path_rework/{level}"] = _path_cell("path_rework", level, gr=False, detected=0.0)
        cells[f"deepalign/path_attribute_channel/{level}"] = _path_cell("path_attribute_channel", level, g7=False)
    return cells


def test_4c_insert_counts_by_definition_with_gr_and_server_rules():
    """Coordinator decision 12/12: Insert (G7 1 by construction) counts like 2-a / 2-b (user decision (나)) when GR
    passes and the server rules fire on >= 0.9 of its changed transactions with a clean floor <= 0.01. Rework (also by
    construction) is blocked by GR and never counted; Attribute fails G7."""
    protocol = _paths.load_protocol()
    out = validity.subtype_summary(_path_cells(), protocol)["4-c"]
    assert out["verdict"] == validity.PUBLIC_PASS and out["words"] == validity.BY_DEFINITION_PATH_WORDS
    assert out["passingPublic"] == ["deepalign/path_insert"] and out["passingByDefinition"] == ["deepalign/path_insert"]
    assert out["passingByConstruction"] == []  # Rework fails GR: not even listed as a by-construction pass
    assert set(out["notPassing"]) == {"deepalign/path_rework", "deepalign/path_attribute_channel"}
    # the server-rule gate: too few changed transactions caught, or a noisy clean floor, or no record -> not counted
    for bad in ({"detected": 0.89}, {"clean": 0.02}, {"detected": None}):
        got = validity.subtype_summary(_path_cells(**bad), protocol)["4-c"]
        assert got["verdict"] == validity.NOT_MADE and got["passingPublic"] == [], bad
    got = validity.subtype_summary(_path_cells(gr=False), protocol)["4-c"]
    assert got["verdict"] == validity.NOT_MADE
    # Rework passing GR some day is listed by construction, never counted
    cells = _path_cells(detected=0.0)
    for level in ("hard", "medium", "easy"):
        cells[f"deepalign/path_rework/{level}"] = _path_cell("path_rework", level)
    got = validity.subtype_summary(cells, protocol)["4-c"]
    assert got["verdict"] == validity.NOT_MADE and got["passingByConstruction"] == ["deepalign/path_rework"]


def test_counted_by_construction_matches_the_sub_type_check():
    """Every protocol cell counted as shape by definition names the extra check its sub-type's `_shape_checked` uses:
    AB for the abrupt sub-types (2-a / 2-b), GR plus the server rules for the path sub-type (4-c); no other sub-type
    has a counted by-construction cell, and a counted cell is always marked by construction."""
    expected = {**{sub: "AB" for sub in validity.ABRUPT_SUBTYPES},
                **{sub: "GR+serverRules" for sub in validity.PATH_SUBTYPES}}
    counted = [e for e in _paths.load_protocol()["injection"]["cells"] if e.get("byConstructionCounted")]
    assert counted
    for entry in counted:
        assert entry.get("shapeCheckByConstruction") is True, entry["type"]
        assert expected.get(entry.get("subType")) == entry["byConstructionCounted"], (entry["type"], entry.get("subType"))


def test_deepalign_definitions_equal_upstream():
    """The upstream files (kept outside Git; folder in DEEPALIGN_UPSTREAM_DIR, pinned hashes) run in memory —
    `anomaly.py` with its `Case` / `Event` / `Class` imports and `attribute_generator.py` — give the same cases as the
    module for Rework, Insert and Attribute (`apply_to_case`), seeded alike, on cases of 1..6 events; and the guarded
    kinds leave a 2-event case normal."""
    import hashlib
    import os
    import sys
    import types
    from pathlib import Path

    folder = os.environ.get("DEEPALIGN_UPSTREAM_DIR")
    if not folder or not Path(folder).is_dir():
        pytest.skip("DEEPALIGN_UPSTREAM_DIR not set (upstream files not present)")
    folder = Path(folder)
    pinned = {"anomaly.py": "224c072f6f1e4925056ce1cf2aebbee32d228d4e1dbbcddf459db81e498b088a",
              "attribute_generator.py": "304aeb340913076ef9925453fefae2d0eacb57043d65e944d966d244f2f0b651",
              "enums.py": "e2bb995a1a3e27a806cf442045aee965aaffa8a68c0cd4e08e44c3d540625fd0",
              "case.py": "2c4d089fcd38222e427fa4e04b369d50ab07aaa7175519c555b4e0b628c33704",
              "event.py": "6a18c95a2dafa943666e77d38f24fb5fe59fcbe810ae05827552c8e6fe2b4913"}  # every file run below
    for name, digest in pinned.items():
        assert hashlib.sha256((folder / name).read_bytes()).hexdigest() == digest, name
    saved = {k: v for k, v in sys.modules.items() if k == "deepalign" or k.startswith("deepalign.")}
    for k in saved:
        del sys.modules[k]

    def module(name, file=None, package=False):
        mod = types.ModuleType(name)
        mod.__package__ = name if package else name.rpartition(".")[0]
        if package:
            mod.__path__ = []
        sys.modules[name] = mod
        if file is not None:
            mod.__file__ = str(folder / file)
            exec(compile((folder / file).read_text(encoding="utf-8"), mod.__file__, "exec"), mod.__dict__)
        return mod

    try:
        module("deepalign", package=True)
        module("deepalign.enums", "enums.py")
        module("deepalign.processmining", package=True)
        event_mod = module("deepalign.processmining.event", "event.py")
        case_mod = module("deepalign.processmining.case", "case.py")
        anomaly = module("deepalign.generation.anomaly", "anomaly.py")
        attrs = module("deepalign.generation.attribute_generator", "attribute_generator.py")
        Event, Case = event_mod.Event, case_mod.Case

        def upstream_case(n):
            return Case(id="c", events=[Event(name=f"S{i}", channel=f"C{i % 2}") for i in range(n)])

        def as_list(case):
            return [(e.name, dict(e.attributes)) for e in case.events]

        def mine(events):
            return [(e["name"], dict(e["attributes"])) for e in events]

        channels = ["C0", "C1"]
        for n in range(1, 7):
            for seed in range(60):
                base = [{"name": f"S{i}", "attributes": {"channel": f"C{i % 2}"}, "source": i} for i in range(n)]
                np.random.seed(seed)
                up = anomaly.ReworkAnomaly(max_distance=5, max_sequence_size=3).apply_to_case(upstream_case(n))
                assert as_list(up) == mine(deepalign.rework(base, np.random.RandomState(seed))[0]), ("rework", n, seed)
                generator = anomaly.InsertAnomaly(max_inserts=2)
                generator.activities = list(range(12))
                generator.attributes = [attrs.CategoricalAttributeGenerator("channel", values=list(channels))]
                np.random.seed(seed)
                up = generator.apply_to_case(upstream_case(n))
                got = deepalign.insert(base, np.random.RandomState(seed), activities=12, attributes=[("channel", 2)])[0]
                assert as_list(up) == mine(got), ("insert", n, seed)
                generator = anomaly.AttributeAnomaly(max_events=3, max_attributes=2)
                generator.attributes = [attrs.CategoricalAttributeGenerator("channel", values=list(channels))]
                np.random.seed(seed)
                up = generator.apply_to_case(upstream_case(n))
                got = deepalign.attribute(base, np.random.RandomState(seed), attributes=[("channel", channels)])[0]
                assert as_list(up) == mine(got), ("attribute", n, seed)
        for kind in ("SkipSequence", "Early", "Late", "Replace", "SkipAndInsert", "Skip"):
            cls = getattr(anomaly, f"{kind}Anomaly")()
            np.random.seed(0)
            out = cls.apply_to_case(upstream_case(2))
            assert out.attributes["label"] == "normal" and len(out.events) == 2, kind
            assert deepalign.MIN_EVENTS[kind] > 2
    finally:
        for k in [k for k in sys.modules if k == "deepalign" or k.startswith("deepalign.")]:
            del sys.modules[k]
        sys.modules.update(saved)
